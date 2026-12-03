from PIL import Image

from meshbaker.relief import build_relief_script, prepare_heightmap, relief_spec


def test_prepare_heightmap_reduce_y_conserva_aspecto(tmp_path):
    source = tmp_path / "foto.png"
    Image.new("L", (800, 400), 128).save(source)
    out = tmp_path / "heightmap.png"

    width, height = prepare_heightmap(source, out, max_side=100)

    assert max(width, height) <= 100
    assert width / height == 2.0
    with Image.open(out) as result:
        assert result.mode == "L"
        assert result.size == (width, height)


def test_relief_spec_dimensiones():
    spec = relief_spec(120, 80, 2, 4)
    assert spec["dimensions_mm"] == {"x": 120, "y": 80, "z": 6}
    assert spec["features"] == []


def test_build_relief_script_contiene_parametros(tmp_path):
    script = build_relief_script(tmp_path / "heightmap.png", 120, 2, 4, invert=True)
    assert "Non-Color" in script
    assert "WIDTH_MM = 120" in script
    assert "RELIEF_MM = 4" in script
    assert "INVERT = True" in script
    assert "heightmap.png" in script
