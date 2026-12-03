import pytest

from meshbaker.builder import build_script
from meshbaker.spec import (
    brief_from_spec,
    build_spec,
    holes_from_spec,
    is_parametric,
    validate_spec,
)


def _placa(**extra):
    return build_spec(
        "Placa",
        100,
        60,
        8,
        holes=[{"x": 20, "y": 30, "diameter": 6}, {"x": 80, "y": 30, "diameter": 6}],
        **extra,
    )


def test_build_spec_basica():
    spec = _placa()
    assert spec["units"] == "mm"
    assert spec["dimensions_mm"] == {"x": 100.0, "y": 60.0, "z": 8.0}
    assert len(spec["features"]) == 2
    hole = spec["features"][0]
    assert hole["type"] == "hole"
    assert hole["through"] is True
    assert hole["position_mm"] == [20.0, 30.0, 4.0]
    assert hole["size_mm"]["diameter"] == 6.0


def test_build_spec_rechaza_agujero_fuera():
    with pytest.raises(ValueError, match="fuera de la pieza"):
        build_spec("x", 100, 60, 8, holes=[{"x": 120, "y": 30, "diameter": 6}])


def test_build_spec_rechaza_agujero_en_el_borde():
    with pytest.raises(ValueError, match="toca el borde"):
        build_spec("x", 100, 60, 8, holes=[{"x": 3, "y": 30, "diameter": 6}])


def test_build_spec_rechaza_dimension_cero():
    with pytest.raises(ValueError, match="debe ser >="):
        build_spec("x", 0, 60, 8)


def test_validate_spec_sin_dimensiones():
    with pytest.raises(ValueError, match="dimensions_mm"):
        validate_spec({"features": []})


def test_is_parametric_verdadero():
    assert is_parametric(_placa())


def test_is_parametric_falso_con_otra_feature():
    spec = _placa()
    spec["features"].append({"type": "fillet", "radius_mm": 3})
    assert not is_parametric(spec)


def test_is_parametric_falso_con_taladro_lateral():
    spec = _placa()
    spec["features"][0]["axis"] = "x"
    assert not is_parametric(spec)


def test_holes_from_spec_ignora_ciegos():
    spec = _placa()
    spec["features"][0]["through"] = False
    holes = holes_from_spec(spec)
    assert len(holes) == 1
    assert holes[0]["x"] == 80.0


def test_brief_menciona_taladros():
    brief = brief_from_spec(_placa())
    assert "100 x 60 x 8 mm" in brief
    assert "6 mm" in brief


def test_build_script_genera_booleanos():
    script = build_script(_placa())
    assert "create_cone" in script
    assert script.count("boolean_difference(base, cutter)") == 2
    assert "bmesh.ops.translate(bm, vec=(20, 30, 4)" in script


def test_build_script_rechaza_no_parametrica():
    spec = _placa()
    spec["features"].append({"type": "fillet", "radius_mm": 3})
    with pytest.raises(ValueError, match="no es parametrica"):
        build_script(spec)
