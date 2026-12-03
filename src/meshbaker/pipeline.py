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
    parametric: bool = False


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
        self.client = LLMClient(self.profile)
        self.blender = find_blender(config.blender.executable)
        self._log = progress or (lambda message: None)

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
        return self._run(spec, spec_text, brief, job_dir, code, render_preview, False)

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
        return self._run(spec, spec_text, text, job_dir, code, render_preview, parametric)

    # ------------------------------------------------------------- internos

    def _unload_vision(self) -> None:
        """Libera la VRAM de vision antes de cargar el modelo de codigo."""
        if self.profile.unload_between_phases:
            self.client.unload(self.profile.vision_model)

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
        parametric: bool,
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
        max_retries = self.profile.max_retries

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
            parametric=parametric,
        )

    def _new_job_dir(self, brief: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return self.config.output.path() / f"{stamp}-{_slug(brief)}"
