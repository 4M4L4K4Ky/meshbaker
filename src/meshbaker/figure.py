"""Figura 3D desde una foto con TripoSR.

Modo opcional: requiere `uv sync --extra figure` (torch CPU, rembg, etc.) y
descarga el checkpoint oficial de Stability AI la primera vez. Corre en CPU
en 1-3 minutos segun la maquina.
"""

from __future__ import annotations

import io
import math
import os
import sys
import tarfile
import types
import urllib.request
from pathlib import Path
from typing import Any, Callable

TRIPOSR_COMMIT = "107cefdc244c39106fa830359024f6a2f1c78871"
TRIPOSR_URL = (
    f"https://github.com/VAST-AI-Research/TripoSR/archive/{TRIPOSR_COMMIT}.tar.gz"
)
MODEL_REPO = "stabilityai/TripoSR"
CACHE_DIR = Path(
    os.getenv("MESHBAKER_CACHE", str(Path.home() / ".cache" / "meshbaker"))
)
Progress = Callable[[str], None]

_MODEL: tuple[Any, str] | None = None
_REMBG = None


def install_hint() -> str:
    return (
        "El modo figura necesita el extra opcional:\n"
        "  uv sync --extra figure\n"
        "Descarga ~2 GB (torch CPU) y luego ~1,5 GB del modelo."
    )


def available() -> bool:
    try:
        import rembg  # noqa: F401
        import skimage  # noqa: F401
        import torch  # noqa: F401
        import transformers  # noqa: F401
        import trimesh  # noqa: F401
    except Exception:  # noqa: BLE001
        return False
    return True


def _shim_torchmcubes() -> None:
    """TripoSR importa torchmcubes (compilado). Usamos skimage en su lugar."""
    if "torchmcubes" in sys.modules:
        return
    import torch
    from skimage import measure

    def marching_cubes(level, thresh):
        volume = level.detach().cpu().numpy().astype("float32")
        verts, faces, _normals, _values = measure.marching_cubes(
            volume, level=float(thresh)
        )
        return (
            torch.from_numpy(verts.copy()).float(),
            torch.from_numpy(faces.copy()).long(),
        )

    module = types.ModuleType("torchmcubes")
    module.marching_cubes = marching_cubes
    sys.modules["torchmcubes"] = module


def _ensure_repo() -> Path:
    target = CACHE_DIR / "triposr"
    if (target / "tsr" / "system.py").exists():
        return target

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(TRIPOSR_URL, timeout=180) as response:
        data = response.read()
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        archive.extractall(CACHE_DIR, filter="data")
    extracted = CACHE_DIR / f"TripoSR-{TRIPOSR_COMMIT}"
    if extracted.exists() and not target.exists():
        extracted.rename(target)
    if not (target / "tsr" / "system.py").exists():
        raise RuntimeError("No se pudo preparar el codigo de TripoSR")
    return target


def _load_model() -> tuple[Any, str]:
    global _MODEL
    if _MODEL is not None:
        return _MODEL

    import torch
    from tsr.system import TSR

    device = "cuda" if torch.cuda.is_available() else "cpu"
    model = TSR.from_pretrained(
        MODEL_REPO, config_name="config.yaml", weight_name="model.ckpt"
    )
    model.renderer.set_chunk_size(8192)
    model.to(device)
    model.eval()
    _MODEL = (model, device)
    return _MODEL


def _rembg_session():
    global _REMBG
    if _REMBG is None:
        from rembg import new_session

        _REMBG = new_session("u2net")
    return _REMBG


def _clean_mesh(mesh):
    """Deja la malla mas grande, cerrada y con normales coherentes."""
    import trimesh

    if mesh is None or len(mesh.faces) == 0:
        raise RuntimeError("TripoSR no genero ninguna malla")

    parts = mesh.split(only_watertight=False)
    if len(parts) > 1:
        mesh = max(parts, key=lambda item: len(item.faces))

    mesh = mesh.copy()
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    mesh.merge_vertices()
    mesh.fix_normals()

    if not mesh.is_watertight:
        trimesh.repair.fill_holes(mesh)
        mesh.fix_normals()

    if not mesh.is_watertight:
        # Ultimo recurso: remallado por voxeles, que siempre cierra el solido.
        pitch = float(max(mesh.extents)) / 160.0
        try:
            mesh = mesh.voxelized(pitch=pitch).fill().marching_cubes
            mesh.fix_normals()
        except Exception:  # noqa: BLE001 - si falla, se valida igualmente
            pass
    return mesh


def generate_mesh(
    image: str | Path,
    out_dir: str | Path,
    height_mm: float = 80.0,
    remove_bg: bool = True,
    resolution: int = 256,
    progress: Progress | None = None,
) -> dict:
    """Reconstruye la figura y devuelve el STL crudo y sus datos."""
    if not available():
        raise RuntimeError(install_hint())

    say = progress or (lambda message: None)
    repo = _ensure_repo()
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    _shim_torchmcubes()

    import numpy as np
    import torch
    from PIL import Image

    say("Cargando TripoSR (la primera vez descarga ~1,5 GB)...")
    model, device = _load_model()

    say("Preparando la imagen...")
    image_pil = Image.open(image).convert("RGBA")
    if remove_bg:
        from tsr.utils import remove_background

        image_pil = remove_background(image_pil, _rembg_session())
    from tsr.utils import resize_foreground

    image_pil = resize_foreground(image_pil, 0.85)
    array = np.array(image_pil).astype(np.float32) / 255.0
    array = array[:, :, :3] * array[:, :, 3:4] + (1 - array[:, :, 3:4]) * 0.5
    prepared = Image.fromarray((array * 255.0).astype(np.uint8))

    say(f"Reconstruyendo en {device.upper()} (1-3 min)...")
    with torch.no_grad():
        scene_codes = model([prepared], device=device)
        mesh = model.extract_mesh(
            scene_codes, has_vertex_color=False, resolution=resolution
        )[0]

    say("Limpiando y cerrando la malla...")
    mesh = _clean_mesh(mesh)

    scale = float(height_mm) / float(max(mesh.extents))
    mesh.apply_scale(scale)
    # TripoSR trabaja con Y arriba; el STL final va con Z arriba.
    from trimesh.transformations import rotation_matrix

    mesh.apply_transform(rotation_matrix(math.radians(90), [1, 0, 0]))
    mesh.apply_translation(-mesh.bounds[0])

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stl_path = out_dir / "figure_raw.stl"
    mesh.export(stl_path)

    dims = [float(value) for value in mesh.extents]
    return {
        "stl": stl_path,
        "dimensions_mm": dims,
        "volume_mm3": float(mesh.volume),
        "watertight": bool(mesh.is_watertight),
        "vertices": int(len(mesh.vertices)),
        "faces": int(len(mesh.faces)),
        "device": device,
    }


def build_import_script(stl_path: str | Path) -> str:
    """Script bpy que importa la malla; el validador hace el resto."""
    return f'''\
import bpy

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

bpy.ops.wm.stl_import(filepath={str(stl_path)!r})
meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
if not meshes:
    raise RuntimeError("No se pudo importar el STL de la figura")
for obj in meshes:
    obj.name = "MB_figure"
'''
