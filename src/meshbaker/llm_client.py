"""Cliente unico para Ollama local y APIs compatibles con OpenAI."""

from __future__ import annotations

import base64
import io
import json
import mimetypes
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from openai import OpenAI

from .config import Profile

PROMPTS_DIR = Path(__file__).parent / "prompts"
FENCE_RE = re.compile(r"```(?:python|py)?\s*\n?(.*?)```", re.DOTALL)
MAX_IMAGE_SIDE = 1280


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
        """Reduce la imagen antes de enviarla: menos tokens y mas estable."""
        try:
            from PIL import Image

            with Image.open(image) as opened:
                opened.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.LANCZOS)
                if opened.mode in ("RGBA", "LA", "P"):
                    rgba = opened.convert("RGBA")
                    background = Image.new("RGB", rgba.size, (255, 255, 255))
                    background.paste(rgba, mask=rgba.split()[-1])
                    prepared = background
                else:
                    prepared = opened.convert("RGB")
                buffer = io.BytesIO()
                prepared.save(buffer, format="JPEG", quality=88, optimize=True)
            payload = base64.b64encode(buffer.getvalue()).decode("ascii")
            return {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{payload}"},
            }
        except Exception:  # noqa: BLE001 - si algo falla, se envia el original
            mime = mimetypes.guess_type(image.name)[0] or "image/png"
            payload = base64.b64encode(image.read_bytes()).decode("ascii")
            return {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{payload}"},
            }

    def _chat(self, model: str, messages: list[dict], json_mode: bool = False) -> str:
        # Ollama local: API nativa. Permite desactivar el "thinking" (qwen3.5
        # se queda minutos razonando) y aplicar un timeout de reloj real.
        if self.profile.is_local_ollama:
            return self._chat_ollama(model, messages, json_mode)
        return self._chat_openai(model, messages, json_mode)

    @staticmethod
    def _ollama_messages(messages: list[dict]) -> list[dict]:
        """Convierte el formato OpenAI (texto + image_url) al de Ollama."""
        prepared: list[dict] = []
        for message in messages:
            content = message.get("content")
            images: list[str] = []
            if isinstance(content, list):
                texts = []
                for part in content:
                    if part.get("type") == "text":
                        texts.append(part.get("text", ""))
                    elif part.get("type") == "image_url":
                        url = (part.get("image_url") or {}).get("url", "")
                        if url.startswith("data:") and "," in url:
                            images.append(url.split(",", 1)[1])
                content = "\n".join(texts)
            item = {
                "role": message.get("role", "user"),
                "content": content or "",
            }
            if images:
                item["images"] = images
            prepared.append(item)
        return prepared

    def _chat_ollama(self, model: str, messages: list[dict], json_mode: bool) -> str:
        base = self.profile.base_url.removesuffix("/v1").rstrip("/")
        body: dict = {
            "model": model,
            "messages": self._ollama_messages(messages),
            "stream": False,
            "think": False,
            "options": {
                "temperature": self.profile.temperature,
                "num_predict": self.profile.max_tokens,
            },
        }
        if json_mode:
            body["format"] = "json"

        def call(payload: dict) -> dict:
            request = urllib.request.Request(
                f"{base}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(
                request, timeout=self.profile.timeout_s
            ) as response:
                return json.loads(response.read().decode("utf-8"))

        try:
            try:
                data = call(body)
            except urllib.error.HTTPError as exc:
                # Ollama antiguo sin soporte de "think": reintenta sin el.
                if exc.code != 400:
                    raise
                body.pop("think", None)
                data = call(body)
        except Exception as exc:  # noqa: BLE001 - se convierte en error legible
            raise RuntimeError(
                f"{model} no respondio en {self.profile.timeout_s}s: {exc}"
            ) from exc

        content = ((data.get("message") or {}).get("content") or "").strip()
        if not content:
            raise RuntimeError(f"{model} devolvio una respuesta vacia")
        return content

    def _chat_openai(self, model: str, messages: list[dict], json_mode: bool = False) -> str:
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

    def create_spec(self, prompt: str) -> str:
        """Especificacion a partir de texto, sin imagen de referencia."""
        system = self._load_prompt("create_spec.md")
        user = f"Peticion del usuario:\n{prompt.strip()}"
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        return self._chat(self.profile.vision_model, messages, json_mode=True)

    def review_render(self, image: Path, prompt: str, spec: str) -> str:
        """Compara el render con la peticion y devuelve un JSON de critica."""
        system = self._load_prompt("render_review.md")
        user_text = (
            f"Peticion original del usuario:\n{prompt.strip()}\n\n"
            f"Especificacion usada:\n{spec.strip()[:4000]}"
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
        critique: str | None = None,
    ) -> str:
        system = self._load_prompt("bpy_codegen.md")
        parts = [
            "Especificacion de la pieza:",
            spec.strip(),
            "",
            "Instrucciones del usuario:",
            brief.strip(),
        ]
        if previous_code and (feedback or critique):
            parts += [
                "",
                "Script anterior (fallo):",
                "```python",
                previous_code.strip(),
                "```",
            ]
        if feedback:
            parts += [
                "",
                "Error devuelto por Blender:",
                feedback.strip()[:6000],
            ]
        if critique:
            parts += [
                "",
                "Revision visual del render anterior:",
                critique.strip()[:4000],
            ]
        if feedback or critique:
            parts += ["", "Corrige lo indicado y devuelve el script completo."]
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

    # --------------------------------------------------------------- edicion
    def plan_edits(self, prompt: str, size_mm: list[float]) -> str:
        """Traduce una peticion en lenguaje natural a operaciones JSON."""
        system = self._load_prompt("mesh_edit.md")
        width, height, depth = (float(value) for value in size_mm[:3])
        user = (
            f"Tamano actual: {width:.1f} mm de ancho, {height:.1f} mm de alto, "
            f"{depth:.1f} mm de fondo.\n"
            f"Peticion del usuario:\n{prompt}"
        )
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        # El modelo de vision es instruct (sin cadena de pensamiento) y ya
        # suele estar cargado: responde en segundos. El de codigo piensa
        # demasiado para esta tarea.
        return self._chat(self.profile.vision_model, messages, json_mode=True)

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
