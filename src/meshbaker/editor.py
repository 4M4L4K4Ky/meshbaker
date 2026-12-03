"""Sesiones del editor 3D: servir el STL y validar la malla editada."""

from __future__ import annotations

import json
import re
import secrets
import shutil
import time
from pathlib import Path

from .blender_runner import run_script
from .figure import build_import_script

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
MAX_STL_BYTES = 80 * 1024 * 1024
MIN_STL_BYTES = 84


def create_session(root: Path, stl_path: str | Path, name: str = "input.stl") -> str:
    session_root = Path(root)
    session_root.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(16)
    session = session_root / token
    session.mkdir(parents=True, exist_ok=True)
    shutil.copy2(stl_path, session / name)
    return token


def session_dir(root: Path, token: str) -> Path:
    if not TOKEN_RE.fullmatch(token):
        raise ValueError("Token invalido")
    session_root = Path(root).resolve()
    session = (session_root / token).resolve()
    if session.parent != session_root or not session.is_dir():
        raise ValueError("Sesion inexistente")
    return session


def _spec() -> dict:
    # El validador calcula bbox y volumen; no hay features que comprobar.
    return {
        "object_name": "Pieza editada",
        "summary": "Malla editada en el visor de MeshBaker.",
        "units": "mm",
        "dimensions_mm": {},
        "wall_thickness_mm": None,
        "features": [],
        "tolerances_mm": {"general": 0.1, "holes": 0.05},
        "print_orientation": "Z arriba",
        "assumptions": [],
    }


def validate(
    root: Path,
    token: str,
    stl_bytes: bytes,
    blender: list[str],
    timeout_s: int,
    resolution: tuple[int, int],
) -> dict:
    session = session_dir(root, token)
    if not stl_bytes or len(stl_bytes) < MIN_STL_BYTES:
        return {"ok": False, "errors": ["El STL esta vacio o truncado"]}
    if len(stl_bytes) > MAX_STL_BYTES:
        return {"ok": False, "errors": ["El STL supera 80 MB"]}

    edited = session / "edited.stl"
    edited.write_bytes(stl_bytes)
    (session / "spec.json").write_text(
        json.dumps(_spec(), ensure_ascii=False, indent=2), encoding="utf-8"
    )

    result = run_script(
        build_import_script(edited),
        session,
        blender,
        timeout_s=timeout_s,
        render_preview=True,
        resolution=resolution,
    )
    report = result.report or {}
    stamp = int(time.time())
    objects = report.get("objects") or [{}]
    first = objects[0] if objects else {}
    return {
        "ok": result.ok,
        "status": report.get("status"),
        "errors": report.get("errors") or ([] if result.ok else ["Blender no devolvio informe"]),
        "volume_mm3": report.get("volume_mm3"),
        "bbox_min": report.get("bbox_min"),
        "bbox_max": report.get("bbox_max"),
        "vertices": first.get("vertices"),
        "faces": first.get("faces"),
        "non_manifold_edges": first.get("non_manifold_edges"),
        "preview": (
            f"/meshbaker/editor/{token}/preview.png?t={stamp}"
            if result.preview
            else None
        ),
        "stl": (
            f"/meshbaker/editor/{token}/piece.stl?t={stamp}" if result.stl else None
        ),
    }
