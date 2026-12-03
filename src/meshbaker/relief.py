"""Relieve y litofania a partir de una imagen.

No usa LLM: la imagen se reduce a una altura por pixel y se extruye como un
solido cerrado (superficie + base + paredes). El resultado es determinista.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

MAX_SIDE = 220


def _f(value: float) -> str:
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text or "0"


def prepare_heightmap(
    image: str | Path,
    out_path: str | Path,
    max_side: int = MAX_SIDE,
    autocontrast: bool = True,
) -> tuple[int, int]:
    """Convierte la imagen en un PNG en gris pequeno y devuelve su tamano."""
    from PIL import Image, ImageOps

    with Image.open(image) as opened:
        gray = opened.convert("L")
        if autocontrast:
            gray = ImageOps.autocontrast(gray, cutoff=1)
        gray.thumbnail((max_side, max_side), Image.LANCZOS)
        gray.save(out_path, format="PNG")
        return gray.size


def build_relief_script(
    heightmap: str | Path,
    width_mm: float,
    base_mm: float,
    relief_mm: float,
    invert: bool = False,
) -> str:
    """Script bpy que construye el relieve como malla cerrada."""
    return f'''\
import bpy
import bmesh

IMAGE = {str(heightmap)!r}
WIDTH_MM = {_f(width_mm)}
BASE_MM = {_f(base_mm)}
RELIEF_MM = {_f(relief_mm)}
INVERT = {bool(invert)!r}

img = bpy.data.images.load(IMAGE)
# Los valores crudos del PNG (sin conversion sRGB) son una altura mas fiel.
img.colorspace_settings.name = "Non-Color"
cols, rows = img.size
if cols < 2 or rows < 2:
    raise RuntimeError("La imagen es demasiado pequena")
height_mm = WIDTH_MM * rows / cols
pixels = list(img.pixels)


def value_at(i, j):
    index = (j * cols + i) * 4
    value = (pixels[index] + pixels[index + 1] + pixels[index + 2]) / 3.0
    return 1.0 - value if INVERT else value


bm = bmesh.new()
top = []
bottom = []
for j in range(rows):
    y = height_mm * j / (rows - 1)
    for i in range(cols):
        x = WIDTH_MM * i / (cols - 1)
        z = BASE_MM + RELIEF_MM * value_at(i, j)
        top.append(bm.verts.new((x, y, z)))
        bottom.append(bm.verts.new((x, y, 0.0)))
bm.verts.ensure_lookup_table()


def idx(i, j):
    return j * cols + i


for j in range(rows - 1):
    for i in range(cols - 1):
        a, b = idx(i, j), idx(i + 1, j)
        c, d = idx(i + 1, j + 1), idx(i, j + 1)
        bm.faces.new((top[a], top[b], top[c], top[d]))
        bm.faces.new((bottom[d], bottom[c], bottom[b], bottom[a]))

for j in range(rows - 1):
    a, b = idx(0, j), idx(0, j + 1)
    bm.faces.new((bottom[a], bottom[b], top[b], top[a]))
    a, b = idx(cols - 1, j), idx(cols - 1, j + 1)
    bm.faces.new((bottom[b], bottom[a], top[a], top[b]))

for i in range(cols - 1):
    a, b = idx(i, 0), idx(i + 1, 0)
    bm.faces.new((bottom[b], bottom[a], top[a], top[b]))
    a, b = idx(i, rows - 1), idx(i + 1, rows - 1)
    bm.faces.new((bottom[a], bottom[b], top[b], top[a]))

me = bpy.data.meshes.new("MB_relief")
bm.to_mesh(me)
bm.free()
me.update()
obj = bpy.data.objects.new("MB_relief", me)
bpy.context.scene.collection.objects.link(obj)
'''


def relief_spec(
    width_mm: float, height_mm: float, base_mm: float, relief_mm: float
) -> dict[str, Any]:
    return {
        "object_name": "Relieve",
        "summary": (
            f"Relieve de {width_mm:g}x{height_mm:g} mm con base de {base_mm:g} mm "
            f"y {relief_mm:g} mm de altura."
        ),
        "units": "mm",
        "dimensions_mm": {
            "x": round(width_mm, 3),
            "y": round(height_mm, 3),
            "z": round(base_mm + relief_mm, 3),
        },
        "wall_thickness_mm": None,
        "features": [],
        "tolerances_mm": {"general": 0.1, "holes": 0.05},
        "print_orientation": "Plano sobre la mesa, relieve hacia arriba",
        "assumptions": [],
    }
