import json
import math

import pytest
from PIL import Image

from meshbaker.blender_runner import find_blender, run_script
from meshbaker.builder import build_script
from meshbaker.relief import build_relief_script, prepare_heightmap, relief_spec
from meshbaker.spec import build_spec

pytestmark = pytest.mark.blender

CUBE_SCRIPT = """
import bpy
import bmesh

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

bm = bmesh.new()
bmesh.ops.create_cube(bm, size=10.0)
bmesh.ops.translate(bm, vec=(5.0, 5.0, 5.0), verts=bm.verts)
me = bpy.data.meshes.new("MB_cube")
bm.to_mesh(me)
bm.free()
me.update()
obj = bpy.data.objects.new("MB_cube", me)
bpy.context.scene.collection.objects.link(obj)
"""

PLANE_SCRIPT = """
import bpy
import bmesh

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

bm = bmesh.new()
bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=10.0)
me = bpy.data.meshes.new("MB_plane")
bm.to_mesh(me)
bm.free()
me.update()
obj = bpy.data.objects.new("MB_plane", me)
bpy.context.scene.collection.objects.link(obj)
"""


def _blender_or_skip():
    try:
        return find_blender()
    except FileNotFoundError:
        pytest.skip("Blender no instalado")


def test_cubo_genera_stl(tmp_path):
    blender = _blender_or_skip()
    result = run_script(CUBE_SCRIPT, tmp_path, blender, timeout_s=120, render_preview=False)
    assert result.ok, result.feedback
    assert result.stl and result.stl.exists()
    assert result.report["status"] == "ok"
    assert result.report["objects"][0]["non_manifold_edges"] == 0
    assert result.report["volume_mm3"] == pytest.approx(1000.0, rel=0.01)


def test_malla_abierta_falla(tmp_path):
    blender = _blender_or_skip()
    result = run_script(PLANE_SCRIPT, tmp_path, blender, timeout_s=120, render_preview=False)
    assert not result.ok
    assert result.report["status"] == "invalid_mesh"


def test_script_vacio_no_exporta_el_cubo_por_defecto(tmp_path):
    blender = _blender_or_skip()
    result = run_script("import bpy\n", tmp_path, blender, timeout_s=120, render_preview=False)
    assert not result.ok
    assert result.report["status"] == "no_mesh"
    assert not result.stl


def test_pieza_centrada_se_normaliza(tmp_path):
    blender = _blender_or_skip()
    centered = CUBE_SCRIPT.replace(
        "bmesh.ops.translate(bm, vec=(5.0, 5.0, 5.0), verts=bm.verts)",
        "pass",
    )
    result = run_script(centered, tmp_path, blender, timeout_s=120, render_preview=False)
    assert result.ok, result.feedback
    assert result.report["bbox_min"] == [0.0, 0.0, 0.0]


def test_agujero_declarado_ausente_falla(tmp_path):
    blender = _blender_or_skip()
    (tmp_path / "spec.json").write_text(
        '{"dimensions_mm": {"x": 10, "y": 10, "z": 10},'
        ' "features": [{"type": "hole", "through": true,'
        ' "position_mm": [5, 5, 5], "size_mm": {"diameter": 3}}]}',
        encoding="utf-8",
    )
    result = run_script(CUBE_SCRIPT, tmp_path, blender, timeout_s=120, render_preview=False)
    assert not result.ok
    assert result.report["status"] == "invalid_features"
    assert result.report["features"][0]["ok"] is False


def test_parametrizado_placa_con_dos_taladros(tmp_path):
    blender = _blender_or_skip()
    spec = build_spec(
        "Placa",
        100,
        60,
        8,
        holes=[{"x": 20, "y": 30, "diameter": 6}, {"x": 80, "y": 30, "diameter": 6}],
    )
    (tmp_path / "spec.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    result = run_script(
        build_script(spec), tmp_path, blender, timeout_s=120, render_preview=False
    )
    assert result.ok, result.feedback
    assert result.report["status"] == "ok"
    assert all(item["ok"] for item in result.report["features"])
    ideal = 100 * 60 * 8 - 2 * math.pi * 3**2 * 8
    assert result.report["volume_mm3"] == pytest.approx(ideal, abs=5.0)


def test_parametrizado_caja_hueca(tmp_path):
    blender = _blender_or_skip()
    spec = build_spec("Caja", 100, 60, 20, wall_thickness=2)
    (tmp_path / "spec.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    result = run_script(
        build_script(spec), tmp_path, blender, timeout_s=120, render_preview=False
    )
    assert result.ok, result.feedback
    ideal = 100 * 60 * 20 - 96 * 56 * 18
    assert result.report["volume_mm3"] == pytest.approx(ideal, abs=5.0)
    shell = [item for item in result.report["features"] if item["type"] == "shell"][0]
    assert shell["ok"], shell


def test_parametrizado_agujero_ciego(tmp_path):
    blender = _blender_or_skip()
    spec = build_spec(
        "Placa",
        100,
        60,
        8,
        holes=[{"x": 50, "y": 30, "diameter": 6, "through": False, "depth": 4}],
    )
    (tmp_path / "spec.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    result = run_script(
        build_script(spec), tmp_path, blender, timeout_s=120, render_preview=False
    )
    assert result.ok, result.feedback
    ideal = 100 * 60 * 8 - math.pi * 3**2 * 4
    assert result.report["volume_mm3"] == pytest.approx(ideal, abs=5.0)
    hole = result.report["features"][0]
    assert hole["ok"], hole
    assert hole["through"] is False
    assert hole["bottom_z"] == pytest.approx(4.0, abs=0.2)


def test_parametrizado_relieve(tmp_path):
    blender = _blender_or_skip()
    source = tmp_path / "foto.png"
    image = Image.new("L", (32, 24))
    image.putdata([int(255 * (y / 23)) for y in range(24) for _ in range(32)])
    image.save(source)

    heightmap = tmp_path / "heightmap.png"
    prepare_heightmap(source, heightmap, max_side=32)
    spec = relief_spec(40.0, 30.0, 2.0, 3.0)
    (tmp_path / "spec.json").write_text(
        json.dumps(spec, ensure_ascii=False), encoding="utf-8"
    )
    result = run_script(
        build_relief_script(heightmap, 40.0, 2.0, 3.0),
        tmp_path,
        blender,
        timeout_s=120,
        render_preview=False,
    )
    assert result.ok, result.feedback
    assert result.report["status"] == "ok"
    assert result.report["objects"][0]["non_manifold_edges"] == 0
    area = 40.0 * 30.0
    assert result.report["volume_mm3"] > area * 2.0
    assert result.report["volume_mm3"] < area * 5.0


def test_parametrizado_caja_con_ventana(tmp_path):
    blender = _blender_or_skip()
    spec = {
        "object_name": "Caja con ventana",
        "dimensions_mm": {"x": 120, "y": 90, "z": 75},
        "features": [
            {"type": "shell", "wall_mm": 2.5, "open_top": True},
            {
                "type": "window",
                "face": "left",
                "position_mm": [15, 8],
                "size_mm": {"width": 56.9, "height": 60.1},
                "through": True,
            },
        ],
    }
    result = run_script(
        build_script(spec), tmp_path, blender, timeout_s=120, render_preview=False
    )
    assert result.ok, result.feedback
    # Caja hueca (101.312 mm3) menos la ventana de 56.9 x 60.1 x 2.5 mm.
    assert result.report["volume_mm3"] == pytest.approx(92763.0, rel=0.02)
    assert result.report["bbox_max"] == pytest.approx([120.0, 90.0, 75.0], abs=0.01)


def test_parametrizado_caja_con_redondeo(tmp_path):
    blender = _blender_or_skip()
    spec = {
        "object_name": "Caja con ventana redondeada",
        "dimensions_mm": {"x": 120, "y": 90, "z": 75},
        "features": [
            {"type": "shell", "wall_mm": 2.5, "open_top": True},
            {"type": "fillet", "radius_mm": 5},
            {
                "type": "window",
                "face": "left",
                "position_mm": [0, 15, 8],
                "size_mm": {"width": 56.9, "height": 60.1},
                "through": True,
            },
        ],
    }
    result = run_script(
        build_script(spec), tmp_path, blender, timeout_s=120, render_preview=False
    )
    assert result.ok, result.feedback
    # Caja hueca con aristas verticales redondeadas y la ventana restada.
    assert result.report["volume_mm3"] == pytest.approx(91087.0, rel=0.01)
    assert result.report["bbox_max"] == pytest.approx([120.0, 90.0, 75.0], abs=0.01)
