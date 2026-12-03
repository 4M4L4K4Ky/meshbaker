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
from .config import AppConfig
from .llm_client import LLMClient
from .security import SecurityError, assert_safe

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

    def generate(
        self,
        image: str | Path,
        brief: str,
        out_dir: str | Path | None = None,
        render_preview: bool | None = None,
    ) -> GenerationResult:
        image_path = Path(image).expanduser().resolve()
        if not image_path.exists():
            raise FileNotFoundError(f"No existe la imagen: {image_path}")
        if image_path.suffix.lower() not in IMAGE_SUFFIXES:
            raise ValueError(f"Formato no soportado: {image_path.suffix}")
        if not brief.strip():
            raise ValueError("El prompt no puede estar vacio")

        job_dir = Path(out_dir).expanduser().resolve() if out_dir else self._new_job_dir(brief)
        job_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(image_path, job_dir / f"input{image_path.suffix.lower()}")

        self._say("1/3 Vision: extrayendo especificacion...")
        spec_text = self.client.extract_spec(image_path, brief)
        spec = _extract_json(spec_text)
        spec_path = job_dir / "spec.json"
        spec_path.write_text(
            json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8"
        )

        if self.profile.unload_between_phases:
            self.client.unload(self.profile.vision_model)

        self._say("2/3 Codigo: generando script bpy con %s..." % self.profile.code_model)
        code_response = self.client.generate_code(spec_text, brief)
        code = self.client.extract_code(code_response)

        preview = (
            self.config.blender.render_preview if render_preview is None else render_preview
        )
        result: BlenderResult | None = None
        feedback: str | None = None
        attempts = 0

        for attempt in range(1, self.profile.max_retries + 1):
            attempts = attempt
            try:
                assert_safe(code)
            except SecurityError as exc:
                feedback = "El script fue rechazado por el auditor de seguridad:\n" + str(exc)
                detail = "; ".join(exc.findings[:3])
                self._say(
                    "3/3 Intento %d/%d: rechazado por seguridad (%s)"
                    % (attempt, self.profile.max_retries, detail)
                )
            else:
                self._say("3/3 Intento %d/%d: ejecutando Blender..." % (attempt, self.profile.max_retries))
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

            if attempt < self.profile.max_retries:
                self._say("    Corrigiendo con el error devuelto al modelo...")
                code_response = self.client.generate_code(
                    spec_text, brief, feedback=feedback, previous_code=code
                )
                code = self.client.extract_code(code_response)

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
        )

    def _new_job_dir(self, brief: str) -> Path:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        return self.config.output.path() / f"{stamp}-{_slug(brief)}"
