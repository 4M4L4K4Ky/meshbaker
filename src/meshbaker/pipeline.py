"""Orquestacion: vision -> codigo -> Blender -> reintentos."""

from __future__ import annotations

import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from .blender_runner import BlenderResult, find_blender, run_script
from .builder import build_script
from .config import AppConfig
from .llm_client import LLMClient
from .security import SecurityError, assert_safe
from .spec import brief_from_spec, is_parametric, validate_spec

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
Progress = Callable[[str], None]


@dataclass
class GenerationResult:
    job_dir: Path
    ok: bool
    attempts: int
    spec_path: Path
    script_path: Path
    stl: Path | None = None
    preview: Path | None = None
    report: dict | None = None
    error: str | None = None
    spec: dict | None = None
    mode: str = "llm"
    review: dict | None = None
    rounds: int = 1

    @property
    def parametric(self) -> bool:
        return self.mode == "parametric"


def _slug(text: str, limit: int = 40) -> str:
    normalized = unicodedata.normalize("NFKD", text)
    ascii_text = normalized.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return (slug[:limit].rstrip("-") or "pieza")


def _extract_json(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        if not match:
            raise ValueError("El modelo de vision no devolvio JSON")
        return json.loads(match.group(0))


class Pipeline:
    def __init__(
        self,
        config: AppConfig,
        profile_name: str | None = None,
        progress: Progress | None = None,
    ):
        self.config = config
        self.profile = config.profile(profile_name)
        self._client: LLMClient | None = None
        self.blender = find_blender(config.blender.executable)
        self._log = progress or (lambda message: None)

    @property
    def client(self) -> LLMClient:
        """Se crea solo si hace falta: relieve y parametrico no usan LLM."""
        if self._client is None:
            self._client = LLMClient(self.profile)
        return self._client

    def _say(self, message: str) -> None:
        self._log(message)

    # ------------------------------------------------------------------ API

    def analyze(self, image: str | Path, brief: str) -> dict:
        """Fase de vision: devuelve la spec sin generar geometria."""
        image_path = self._check_image(image)
        if not brief.strip():
            raise ValueError("El prompt no puede estar vacio")
        self._say("Vision: extrayendo especificacion...")
        spec = _extract_json(self.client.extract_spec(image_path, brief))
        return spec

    def generate(
        self,
        image: str | Path,
        brief: str,
        out_dir: str | Path | None = None,
        render_preview: bool | None = None,
    ) -> GenerationResult:
        """Pipeline completo desde una foto: vision + codegen."""
        image_path = self._check_image(image)
        if not brief.strip():
            raise ValueError("El prompt no puede estar vacio")

        job_dir = self._job_dir(out_dir, brief)
        shutil.copy2(image_path, job_dir / f"input{image_path.suffix.lower()}")

        self._say("1/3 Vision: extrayendo especificacion...")
        spec_text = self.client.extract_spec(image_path, brief)
        spec = _extract_json(spec_text)

        if self.profile.unload_between_phases:
            self.client.unload(self.profile.vision_model)

        self._say("2/3 Codigo: generando script bpy con %s..." % self.profile.code_model)
        code = self.client.extract_code(self.client.generate_code(spec_text, brief))
        return self._run(
            spec, spec_text, brief, job_dir, code, render_preview, mode="llm"
        )

    def generate_from_spec(
        self,
        spec: dict,
        brief: str | None = None,
        out_dir: str | Path | None = None,
        render_preview: bool | None = None,
        deterministic: bool = True,
    ) -> GenerationResult:
        """Genera desde una spec ya conocida (formulario o JSON).

        Si la pieza es una caja con taladros pasantes, la geometria se
        construye sin LLM. En cualquier otro caso se llama al codegen.
        """
        spec = validate_spec(spec)
        text = brief.strip() if brief else brief_from_spec(spec)
        job_dir = self._job_dir(out_dir, text)
        spec_text = json.dumps(spec, ensure_ascii=False, indent=2)

        parametric = deterministic and is_parametric(spec)
        if parametric:
            self._say("2/3 Codigo: geometria parametrica (sin LLM)...")
            code = build_script(spec)
        else:
            self._unload_vision()
            self._say(
                "2/3 Codigo: generando script bpy con %s..." % self.profile.code_model
            )
            code = self.client.extract_code(self.client.generate_code(spec_text, text))
        return self._run(
            spec,
            spec_text,
            text,
            job_dir,
            code,
            render_preview,
            mode="parametric" if parametric else "llm",
        )

    def generate_from_prompt(
        self,
        prompt: str,
        out_dir: str | Path | None = None,
        rounds: int = 3,
        render_preview: bool | None = None,
    ) -> GenerationResult:
        """Agente: texto -> especificacion -> codigo -> Blender -> revision visual.

        Repite la generacion cuando la vision del render detecta que la pieza
        no cumple la peticion. Cada ronda vive en su propia carpeta y al final
        se copia la mejor al directorio del trabajo.
        """
        text = (prompt or "").strip()
        if not text:
            raise ValueError("El prompt no puede estar vacio")
        rounds = max(1, min(int(rounds), 4))
        job_dir = self._job_dir(out_dir, text)
        (job_dir / "prompt.txt").write_text(text + "\n", encoding="utf-8")

        self._say("1/4 Agente: interpretando la peticion...")
        raw_spec = _extract_json(self.client.create_spec(text))
        try:
            spec = validate_spec(raw_spec)
        except ValueError:
            self._say("    Faltan dimensiones; pidiendo una estimacion...")
            raw_spec = _extract_json(
                self.client.create_spec(
                    text
                    + "\n\nFaltan dimensions_mm: estima un tamano imprimible coherente."
                )
            )
            spec = validate_spec(raw_spec)
        spec_text = json.dumps(spec, ensure_ascii=False, indent=2)
        organic = str(spec.get("kind") or "").lower() == "organic"
        parametric = not organic and is_parametric(spec)

        best: GenerationResult | None = None
        best_score = -1
        last: GenerationResult | None = None
        history: list[dict] = []
        previous_code: str | None = None
        critique: str | None = None

        for round_no in range(1, rounds + 1):
            round_dir = job_dir / f"round{round_no}"
            round_dir.mkdir(parents=True, exist_ok=True)
            if parametric:
                self._say("2/4 Codigo: geometria parametrica (sin LLM)...")
                code = build_script(spec)
            else:
                self._unload_vision()
                self._say(
                    "2/4 Codigo: escribiendo el script (ronda %d/%d)..."
                    % (round_no, rounds)
                )
                code = self.client.extract_code(
                    self.client.generate_code(
                        spec_text,
                        text,
                        critique=critique,
                        previous_code=previous_code,
                    )
                )

            result = self._run(
                spec,
                spec_text,
                text,
                round_dir,
                code,
                render_preview,
                mode="agent",
                max_attempts=2,
            )
            result.rounds = round_no
            last = result
            if not result.ok:
                history.append({"round": round_no, "ok": False, "error": result.error})
                break

            score = 10
            review: dict | None = None
            if not parametric and rounds > 1 and result.preview:
                self._unload_code()
                self._say(
                    "3/4 Revision: mirando el render (ronda %d/%d)..."
                    % (round_no, rounds)
                )
                try:
                    review = _extract_json(
                        self.client.review_render(result.preview, text, spec_text)
                    )
                    score = int(float(review.get("match", 10)))
                    problems = [str(item) for item in review.get("problems") or []]
                    self._say(
                        "    Revision visual: %d/10%s"
                        % (score, (" · " + "; ".join(problems)) if problems else "")
                    )
                except Exception as exc:  # noqa: BLE001 - la revision es opcional
                    self._say(f"    No se pudo revisar el render: {exc}")
            result.review = review
            history.append(
                {
                    "round": round_no,
                    "ok": True,
                    "score": score,
                    "problems": (review or {}).get("problems") or [],
                }
            )

            if score > best_score:
                best, best_score = result, score
            if parametric or score >= 8 or not review or not review.get("fix"):
                break

            previous_code = code
            critique = str(review.get("fix") or "").strip()
            problems = [str(item) for item in review.get("problems") or []]
            if problems:
                critique += "\nProblemas detectados:\n- " + "\n- ".join(problems)

        chosen = best or last
        if chosen is None:  # pragma: no cover - rounds >= 1 siempre deja uno
            raise RuntimeError("El agente no produjo ninguna ronda")
        if best is not None:
            chosen = self._promote(job_dir, best)

        (job_dir / "agent.json").write_text(
            json.dumps(
                {
                    "prompt": text,
                    "rounds": chosen.rounds,
                    "parametric": parametric,
                    "score": best_score,
                    "review": chosen.review,
                    "history": history,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self._say(
            "4/4 Listo: %s" % ("pieza valida" if chosen.ok else "sin STL valido")
        )
        return chosen

    def generate_relief(
        self,
        image: str | Path,
        width_mm: float,
        base_mm: float = 2.0,
        relief_mm: float = 3.0,
        invert: bool = False,
        out_dir: str | Path | None = None,
        render_preview: bool | None = None,
    ) -> GenerationResult:
        """Genera un relieve/litofania desde una foto, sin LLM."""
        from .relief import build_relief_script, prepare_heightmap, relief_spec

        image_path = self._check_image(image)
        width = float(width_mm)
        base = float(base_mm)
        relief = float(relief_mm)
        if width <= 0:
            raise ValueError("El ancho debe ser mayor que 0")
        if base <= 0:
            raise ValueError("La base debe ser mayor que 0")
        if relief <= 0:
            raise ValueError("El relieve debe ser mayor que 0")

        job_dir = self._job_dir(out_dir, f"relieve-{image_path.stem}")
        shutil.copy2(image_path, job_dir / f"input{image_path.suffix.lower()}")
        heightmap = job_dir / "heightmap.png"
        src_w, src_h = prepare_heightmap(image_path, heightmap)
        height_mm = width * src_h / src_w

        spec = relief_spec(width, height_mm, base, relief)
        spec_text = json.dumps(spec, ensure_ascii=False, indent=2)
        brief = spec["summary"]

        self._say("2/3 Codigo: construyendo relieve desde la imagen...")
        code = build_relief_script(heightmap, width, base, relief, invert)
        return self._run(
            spec,
            spec_text,
            brief,
            job_dir,
            code,
            render_preview,
            mode="relief",
        )

    def generate_figure(
        self,
        image: str | Path,
        height_mm: float = 80.0,
        remove_bg: bool = True,
        resolution: int = 256,
        out_dir: str | Path | None = None,
        render_preview: bool | None = None,
    ) -> GenerationResult:
        """Reconstruye una figura desde una foto con TripoSR (extra figure)."""
        from .figure import build_import_script, generate_mesh

        image_path = self._check_image(image)
        height = float(height_mm)
        if height <= 0:
            raise ValueError("El alto debe ser mayor que 0")

        job_dir = self._job_dir(out_dir, f"figura-{image_path.stem}")
        shutil.copy2(image_path, job_dir / f"input{image_path.suffix.lower()}")

        self._say("2/3 Figura: reconstruyendo con TripoSR...")
        info = generate_mesh(
            image_path,
            job_dir,
            height_mm=height,
            remove_bg=remove_bg,
            resolution=resolution,
            progress=self._say,
        )

        x, y, z = info["dimensions_mm"]
        spec = {
            "object_name": "Figura",
            "summary": (
                f"Figura reconstruida con TripoSR: {x:.1f}x{y:.1f}x{z:.1f} mm."
            ),
            "units": "mm",
            "dimensions_mm": {
                "x": round(x, 3),
                "y": round(y, 3),
                "z": round(z, 3),
            },
            "wall_thickness_mm": None,
            "features": [],
            "tolerances_mm": {"general": 0.1, "holes": 0.05},
            "print_orientation": "La que genero el modelo",
            "assumptions": [
                "Reconstruccion aproximada desde una sola foto; la cara oculta "
                "es inventada y no es dimensional."
            ],
        }
        spec_text = json.dumps(spec, ensure_ascii=False, indent=2)
        self._say("3/3 Validando y exportando la figura...")
        code = build_import_script(info["stl"])
        return self._run(
            spec,
            spec_text,
            spec["summary"],
            job_dir,
            code,
            render_preview,
            mode="figure",
        )

    # ------------------------------------------------------------- internos

    def plan_edit(self, prompt: str, size_mm: list[float]) -> dict:
        """Traduce una peticion de edicion a operaciones validadas."""
        from .meshops import validate_ops

        if not prompt or not prompt.strip():
            raise ValueError("La peticion no puede estar vacia")
        sizes = [float(value) for value in size_mm[:3]]
        if len(sizes) != 3:
            raise ValueError("Faltan las dimensiones de la pieza")
        raw = self.client.plan_edits(prompt.strip(), sizes)
        return validate_ops(_extract_json(raw))

    def _unload_vision(self) -> None:
        """Libera la VRAM de vision antes de cargar el modelo de codigo."""
        if self.profile.unload_between_phases:
            self.client.unload(self.profile.vision_model)

    def _unload_code(self) -> None:
        """Libera la VRAM del modelo de codigo antes de volver a la vision."""
        if self.profile.unload_between_phases:
            self.client.unload(self.profile.code_model)

    def _promote(self, job_dir: Path, result: GenerationResult) -> GenerationResult:
        """Copia la mejor ronda al directorio del trabajo (rutas del editor)."""
        for name in ("piece.stl", "preview.png", "report.json", "script.py", "spec.json"):
            source = result.job_dir / name
            if source.exists():
                shutil.copy2(source, job_dir / name)
        result.job_dir = job_dir
        result.stl = job_dir / "piece.stl" if (job_dir / "piece.stl").exists() else None
        result.preview = (
            job_dir / "preview.png" if (job_dir / "preview.png").exists() else None
        )
        result.spec_path = job_dir / "spec.json"
        result.script_path = job_dir / "script.py"
        return result

    def _check_image(self, image: str | Path) -> Path:
        image_path = Path(image).expanduser().resolve()
        if not image_path.exists():
            raise FileNotFoundError(f"No existe la imagen: {image_path}")
        if image_path.suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError(f"Formato no soportado: {image_path.suffix}")
        return image_path

    def _job_dir(self, out_dir: str | Path | None, brief: str) -> Path:
        job_dir = (
            Path(out_dir).expanduser().resolve() if out_dir else self._new_job_dir(brief)
        )
        job_dir.mkdir(parents=True, exist_ok=True)
        return job_dir

    def _run(
        self,
        spec: dict,
        spec_text: str,
        brief: str,
        job_dir: Path,
        code: str,
        render_preview: bool | None,
        mode: str = "llm",
        max_attempts: int | None = None,
    ) -> GenerationResult:
        spec_path = job_dir / "spec.json"
        spec_path.write_text(
            json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        preview = (
            self.config.blender.render_preview if render_preview is None else render_preview
        )
        result: BlenderResult | None = None
        feedback: str | None = None
        attempts = 0
        max_retries = max_attempts or self.profile.max_retries

        for attempt in range(1, max_retries + 1):
            attempts = attempt
            try:
                assert_safe(code)
            except SecurityError as exc:
                feedback = "El script fue rechazado por el auditor de seguridad:\n" + str(exc)
                detail = "; ".join(exc.findings[:3])
                self._say(
                    "3/3 Intento %d/%d: rechazado por seguridad (%s)"
                    % (attempt, max_retries, detail)
                )
            else:
                self._say(
                    "3/3 Intento %d/%d: ejecutando Blender..." % (attempt, max_retries)
                )
                result = run_script(
                    code,
                    job_dir,
                    self.blender,
                    timeout_s=self.config.blender.timeout_s,
                    render_preview=preview,
                    resolution=self.config.blender.preview_resolution,
                )
                if result.ok:
                    break
                feedback = result.feedback

            if attempt < max_retries:
                self._say("    Corrigiendo con el error devuelto al modelo...")
                code = self.client.extract_code(
                    self.client.generate_code(
                        spec_text, brief, feedback=feedback, previous_code=code
                    )
                )

        script_path = job_dir / "script.py"
        script_path.write_text(code, encoding="utf-8")

        ok = bool(result and result.ok)
        error = None if ok else (feedback or "No se genero un STL valido")
        return GenerationResult(
            job_dir=job_dir,
            ok=ok,
            attempts=attempts,
            spec_path=spec_path,
            script_path=script_path,
            stl=result.stl if result else None,
            preview=result.preview if result else None,
            report=result.report if result else None,
            error=error,
            spec=spec,
            mode=mode,
        )

    def _new_job_dir(self, brief: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return self.config.output.path() / f"{stamp}-{_slug(brief)}"
