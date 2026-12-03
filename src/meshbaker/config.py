"""Carga y validacion de configuracion."""

from __future__ import annotations

import os
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO_ROOT / "config.yaml"


class Profile(BaseModel):
    """Perfil de inferencia (local u cloud)."""

    base_url: str
    api_key: str | None = None
    api_key_env: str | None = None
    vision_model: str
    code_model: str
    vision_num_ctx: int = 16384
    code_num_ctx: int = 16384
    temperature: float = 0.0
    max_tokens: int = 4096
    max_retries: int = Field(default=3, ge=1, le=6)
    timeout_s: int = 600
    unload_between_phases: bool = True

    @field_validator("base_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @property
    def is_local_ollama(self) -> bool:
        return "11434" in self.base_url or "ollama" in self.base_url

    def resolve_api_key(self) -> str:
        if self.api_key_env:
            key = os.getenv(self.api_key_env)
            if key:
                return key
        if self.api_key:
            return self.api_key
        # Ollama acepta cualquier cadena; el SDK exige una no vacia.
        if self.is_local_ollama:
            return "ollama"
        raise RuntimeError(
            f"Falta la clave API. Define {self.api_key_env or 'api_key'} en el entorno."
        )


class BlenderSettings(BaseModel):
    executable: str = ""
    timeout_s: int = Field(default=120, ge=10, le=900)
    render_preview: bool = True
    preview_resolution: tuple[int, int] = (800, 600)


class OutputSettings(BaseModel):
    root: str = "outputs"

    def path(self) -> Path:
        root = Path(self.root).expanduser()
        return root if root.is_absolute() else REPO_ROOT / root


class AppConfig(BaseModel):
    default_profile: str = "local_12gb"
    profiles: dict[str, Profile]
    blender: BlenderSettings = BlenderSettings()
    output: OutputSettings = OutputSettings()

    @field_validator("profiles")
    @classmethod
    def _non_empty(cls, value: dict[str, Profile]) -> dict[str, Profile]:
        if not value:
            raise ValueError("config.yaml no define ningun perfil")
        return value

    def profile(self, name: str | None = None) -> Profile:
        selected = name or os.getenv("MESHBAKER_PROFILE") or self.default_profile
        if selected not in self.profiles:
            available = ", ".join(sorted(self.profiles))
            raise KeyError(f"Perfil '{selected}' no existe. Disponibles: {available}")
        profile = self.profiles[selected]
        # Override de URL para Ollama via entorno.
        if profile.is_local_ollama and os.getenv("OLLAMA_BASE_URL"):
            profile = profile.model_copy(
                update={"base_url": os.environ["OLLAMA_BASE_URL"].rstrip("/")}
            )
        return profile


def load_config(path: str | Path | None = None) -> AppConfig:
    """Lee config.yaml (o la ruta indicada) y valida el resultado."""
    config_path = Path(path) if path else Path(os.getenv("MESHBAKER_CONFIG", DEFAULT_CONFIG))
    if not config_path.exists():
        raise FileNotFoundError(f"No existe la configuracion: {config_path}")
    data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    config = AppConfig.model_validate(data)
    config.profile()  # falla pronto si el perfil por defecto no existe
    return config
