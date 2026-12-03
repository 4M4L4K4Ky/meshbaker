"""Cliente unico para Ollama local y APIs compatibles con OpenAI."""

from __future__ import annotations

import base64
import json
import mimetypes
import re
import time
import urllib.request
from pathlib import Path

from openai import OpenAI

from .config import Profile

PROMPTS_DIR = Path(__file__).parent / "prompts"
FENCE_RE = re.compile(r"```(?:python|py)?\s*\n?(.*?)```", re.DOTALL)


class LLMClient:
    def __init__(self, profile: Profile):
        self.profile = profile
        self.client = OpenAI(
            base_url=profile.base_url,
            api_key=profile.resolve_api_key(),
            timeout=profile.timeout_s,
            max_retries=0,
        )

    # ------------------------------------------------------------------ utils
    @staticmethod
    def _load_prompt(name: str) -> str:
        return (PROMPTS_DIR / name).read_text(encoding="utf-8")

    @staticmethod
    def _image_part(image: Path) -> dict:
        mime = mimetypes.guess_type(image.name)[0] or "image/png"
        payload = base64.b64encode(image.read_bytes()).decode("ascii")
        return {
            "type": "image_url",
            "image_url": {"url": f"data:{mime};base64,{payload}"},
        }

    def _chat(self, model: str, messages: list[dict], json_mode: bool = False) -> str:
        kwargs: dict = {
            "model": model,
            "messages": messages,
            "temperature": self.profile.temperature,
            "max_tokens": self.profile.max_tokens,
            "stream": True,
        }
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            stream = self.client.chat.completions.create(**kwargs)
        except Exception as exc:  # noqa: BLE001 - fallback por compatibilidad
            if not json_mode or "response_format" not in str(exc).lower():
                raise
            kwargs.pop("response_format", None)
            stream = self.client.chat.completions.create(**kwargs)

        # Deadline de reloj real: si el modelo entra en bucle, se corta.
        deadline = time.monotonic() + self.profile.timeout_s
        parts: list[str] = []
        try:
            for chunk in stream:
                if time.monotonic() > deadline:
                    raise TimeoutError(
                        f"{model} supero el limite de {self.profile.timeout_s}s "
                        "generando la respuesta"
                    )
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta and delta.content:
                    parts.append(delta.content)
        finally:
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        return "".join(parts).strip()

    # --------------------------------------------------------------- vision
    def extract_spec(self, image: Path, brief: str) -> str:
        """Devuelve el JSON de especificacion como texto."""
        system = self._load_prompt("vision_spec.md")
        user_text = (
            "Analiza la imagen y genera la especificacion JSON.\n\n"
            f"Instrucciones del usuario:\n{brief}"
        )
        messages = [
            {"role": "system", "content": system},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": user_text},
                    self._image_part(image),
                ],
            },
        ]
        return self._chat(self.profile.vision_model, messages, json_mode=True)

    # --------------------------------------------------------------- codigo
    def generate_code(
        self,
        spec: str,
        brief: str,
        feedback: str | None = None,
        previous_code: str | None = None,
    ) -> str:
        system = self._load_prompt("bpy_codegen.md")
        parts = [
            "Especificacion extraida de la imagen:",
            spec.strip(),
            "",
            "Instrucciones del usuario:",
            brief.strip(),
        ]
        if previous_code and feedback:
            parts += [
                "",
                "Script anterior (fallo):",
                "```python",
                previous_code.strip(),
                "```",
                "",
                "Error devuelto por Blender:",
                feedback.strip()[:6000],
                "",
                "Corrige el error y devuelve el script completo.",
            ]
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": "\n".join(parts)},
        ]
        return self._chat(self.profile.code_model, messages)

    @staticmethod
    def extract_code(text: str) -> str:
        match = FENCE_RE.search(text)
        code = match.group(1) if match else text
        return code.strip() + "\n"

    # --------------------------------------------------------------- ollama
    def unload(self, model: str) -> None:
        """Libera VRAM en Ollama (keep_alive=0). Ignora errores."""
        if not self.profile.is_local_ollama:
            return
        base = self.profile.base_url.removesuffix("/v1").rstrip("/")
        body = json.dumps({"model": model, "keep_alive": 0}).encode("utf-8")
        request = urllib.request.Request(
            f"{base}/api/generate",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            urllib.request.urlopen(request, timeout=15).read()
        except Exception:  # noqa: BLE001 - best effort
            pass
