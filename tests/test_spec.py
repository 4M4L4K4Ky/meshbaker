import pytest

from meshbaker.builder import build_script
from meshbaker.spec import (
    brief_from_spec,
    build_spec,
    fillet_radius,
    form_values,
    holes_from_spec,
    is_parametric,
    parse_brief,
    validate_spec,
    windows_from_spec,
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
    spec["features"].append({"type": "rib", "size_mm": {"value": 3}})
    assert not is_parametric(spec)


def test_is_parametric_falso_con_taladro_lateral():
    spec = _placa()
    spec["features"][0]["axis"] = "x"
    assert not is_parametric(spec)


def test_holes_from_spec_incluye_ciegos():
    spec = _placa()
    spec["features"][0]["through"] = False
    spec["features"][0]["size_mm"]["depth"] = 3
    holes = holes_from_spec(spec)
    assert len(holes) == 2
    assert holes[0]["through"] is False
    assert holes[0]["depth"] == 3
    assert holes[1]["through"] is True


def test_build_spec_agujero_ciego():
    spec = build_spec(
        "Placa",
        100,
        60,
        8,
        holes=[{"x": 20, "y": 30, "diameter": 6, "through": False, "depth": 4}],
    )
    hole = spec["features"][0]
    assert hole["through"] is False
    assert hole["size_mm"]["depth"] == 4.0
    assert is_parametric(spec)


def test_build_spec_ciego_sin_fondo_usa_mitad():
    spec = build_spec(
        "Placa", 100, 60, 8, holes=[{"x": 20, "y": 30, "diameter": 6, "through": False}]
    )
    assert spec["features"][0]["size_mm"]["depth"] == 4.0


def test_build_spec_ciego_mas_fondo_que_z_es_pasante():
    spec = build_spec(
        "Placa",
        100,
        60,
        8,
        holes=[{"x": 20, "y": 30, "diameter": 6, "through": False, "depth": 8}],
    )
    assert spec["features"][0]["through"] is True


def test_build_script_ciego():
    spec = build_spec(
        "Placa",
        100,
        60,
        8,
        holes=[{"x": 20, "y": 30, "diameter": 6, "through": False, "depth": 3}],
    )
    script = build_script(spec)
    assert "depth=5," in script
    assert "(20, 30, 7.5)" in script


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
    spec["features"].append({"type": "rib", "size_mm": {"value": 3}})
    with pytest.raises(ValueError, match="no es parametrica"):
        build_script(spec)


def test_build_spec_hueca():
    spec = build_spec("Caja", 100, 60, 20, wall_thickness=2)
    shell = [item for item in spec["features"] if item["type"] == "shell"][0]
    assert shell["wall_mm"] == 2.0
    assert shell["open_top"] is True
    assert spec["wall_thickness_mm"] == 2.0
    assert is_parametric(spec)


def test_build_spec_rechaza_pared_mayor_que_z():
    with pytest.raises(ValueError, match="menor que Z"):
        build_spec("Caja", 100, 60, 2, wall_thickness=2)


def test_build_spec_rechaza_pared_excesiva():
    with pytest.raises(ValueError, match="demasiado gruesa"):
        build_spec("Caja", 10, 60, 20, wall_thickness=6)


def test_build_script_hueca():
    script = build_script(build_spec("Caja", 100, 60, 20, wall_thickness=2))
    assert "MB_cavity" in script
    assert script.count("boolean_difference(base, cutter)") == 1


def test_shell_cerrada_no_es_parametrica():
    spec = build_spec("Caja", 100, 60, 20, wall_thickness=2)
    spec["features"][-1]["open_top"] = False
    assert not is_parametric(spec)


def _caja_con_ventana():
    return {
        "object_name": "Caja",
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


def test_ventana_pasante_es_parametrica():
    spec = _caja_con_ventana()
    assert is_parametric(spec)
    windows = windows_from_spec(spec)
    assert len(windows) == 1
    assert windows[0]["face"] == "left"
    assert windows[0]["u"] == 15
    assert windows[0]["width"] == 56.9
    assert windows[0]["through"] is True


def test_ventana_ciega_necesita_profundidad():
    spec = _caja_con_ventana()
    spec["features"][1]["through"] = False
    assert not is_parametric(spec)
    spec["features"][1]["depth_mm"] = 2.0
    assert is_parametric(spec)
    assert windows_from_spec(spec)[0]["depth"] == 2.0


def test_ventana_cara_desconocida_no_es_parametrica():
    spec = _caja_con_ventana()
    spec["features"][1]["face"] = "arriba"
    assert not is_parametric(spec)


def test_build_script_ventana():
    script = build_script(_caja_con_ventana())
    assert "MB_window_1" in script
    assert "Ventana 1 en cara left" in script


def test_redondeo_anade_bevel_vertical():
    spec = _caja_con_ventana()
    spec["features"].append({"type": "fillet", "radius_mm": 5})
    assert fillet_radius(spec) == 5
    assert is_parametric(spec)
    script = build_script(spec)
    assert "bevel_vertical(bm, 5)" in script


def test_sin_redondeo_no_anade_bevel():
    script = build_script(_caja_con_ventana())
    assert "Redondeo de las aristas verticales" not in script
    assert fillet_radius(_caja_con_ventana()) == 0


def test_form_values_caja_hueca():
    spec = {
        "object_name": "caja",
        "summary": "Caja rectangular para almacenamiento",
        "dimensions_mm": {"x": 80, "y": 40, "z": 15},
        "wall_thickness_mm": 1.2,
        "features": [],
        "assumptions": [],
    }
    values = form_values(spec)
    assert values["hollow"] is True
    assert values["wall"] == 1.2
    assert values["warning"] is None


def test_form_values_hueca_por_resumen():
    spec = {
        "object_name": "caja",
        "summary": "Caja hueca para almacenamiento",
        "dimensions_mm": {"x": 80, "y": 40, "z": 15},
        "wall_thickness_mm": None,
        "features": [],
        "assumptions": [],
    }
    values = form_values(spec)
    assert values["wall"] == 2.0
    assert values["hollow"] is True


def test_form_values_coche_no_representable():
    spec = {
        "object_name": "coche",
        "summary": "Modelo a escala de un coche deportivo",
        "dimensions_mm": {"x": 80, "y": 40, "z": 20},
        "wall_thickness_mm": 1.2,
        "features": [{"type": "wheel"}, {"type": "other"}],
        "assumptions": ["Es una forma libre decorativa"],
    }
    values = form_values(spec)
    assert values["wall"] is None
    assert values["holes"] == []
    assert values["warning"]
    assert "no es una pieza paramétrica" in values["warning"]


def test_parse_brief_cotas_completas():
    parsed = parse_brief(
        "Soporte 100x60x8 mm con dos agujeros pasantes de 6 mm y pared 2 mm"
    )
    assert parsed["dimensions"] == {"x": 100.0, "y": 60.0, "z": 8.0}
    assert parsed["wall"] == 2.0
    assert parsed["hole_diameter"] == 6.0
    assert parsed["hole_count"] == 2
    assert parsed["through"] is True


def test_parse_brief_m4():
    parsed = parse_brief("soporte para mando, 80x40x15 mm, dos tornillos M4")
    assert parsed["hole_diameter"] == 4.0
    assert parsed["hole_count"] == 2
    assert "through" not in parsed


def test_parse_brief_decimal_con_coma():
    parsed = parse_brief("caja 80x40x15 mm, pared 1,2 mm")
    assert parsed["wall"] == 1.2


def test_parse_brief_sin_cotas():
    assert parse_brief("una pieza bonita") == {}


def test_ventana_posicion_absoluta_en_tres_ejes():
    spec = _caja_con_ventana()
    spec["features"][1]["position_mm"] = [0, 15, 8]
    windows = windows_from_spec(spec)
    assert windows[0]["u"] == 15
    assert windows[0]["v"] == 8
