import pytest

from meshbaker.meshops import validate_ops


def test_valida_plan_simple():
    plan = validate_ops(
        {
            "summary": "Cabeza mas pequena",
            "operations": [
                {
                    "op": "scale_region",
                    "height_from": 0.55,
                    "height_to": 1.0,
                    "width_factor": 0.8,
                }
            ],
        }
    )
    assert plan["summary"] == "Cabeza mas pequena"
    operation = plan["operations"][0]
    assert operation["height_from"] == 0.55
    assert operation["width_factor"] == 0.8
    assert operation["height_factor"] == 1.0


def test_limita_factores_fuera_de_rango():
    plan = validate_ops(
        {
            "operations": [
                {
                    "op": "scale_region",
                    "height_from": 0.55,
                    "height_to": 1.0,
                    "width_factor": 9.0,
                }
            ]
        }
    )
    assert plan["operations"][0]["width_factor"] == 2.5


def test_rechaza_operacion_desconocida():
    with pytest.raises(ValueError, match="no permitida"):
        validate_ops({"operations": [{"op": "delete_everything"}]})


def test_rechaza_demasiadas_operaciones():
    operation = {
        "op": "scale_region",
        "height_from": 0.0,
        "height_to": 0.5,
        "width_factor": 1.0,
    }
    with pytest.raises(ValueError, match="Demasiadas"):
        validate_ops({"operations": [operation] * 4})


def test_rechaza_desplazamiento_cero():
    with pytest.raises(ValueError, match="cero"):
        validate_ops(
            {
                "operations": [
                    {
                        "op": "translate_region",
                        "height_from": 0.5,
                        "height_to": 1.0,
                        "up_shift_mm": 0,
                    }
                ]
            }
        )


def test_valida_straighten():
    plan = validate_ops(
        {
            "operations": [
                {
                    "op": "straighten",
                    "height_from": 0,
                    "height_to": 1,
                    "reference": "min",
                    "strength": 0,
                }
            ]
        }
    )
    operation = plan["operations"][0]
    assert operation["reference"] == "min"
    assert operation["strength"] == 0.2


def test_straighten_reference_desconocida_cae_en_max():
    plan = validate_ops(
        {
            "operations": [
                {
                    "op": "straighten",
                    "height_from": 0,
                    "height_to": 1,
                    "reference": "inventada",
                }
            ]
        }
    )
    assert plan["operations"][0]["reference"] == "max"


def test_valida_rotate_min_height():
    plan = validate_ops({"operations": [{"op": "rotate_min_height"}]})
    assert plan["operations"][0] == {"op": "rotate_min_height"}


def test_valida_scale_height():
    plan = validate_ops(
        {"operations": [{"op": "scale_height", "factor": 0.7}]}
    )
    assert plan["operations"][0]["factor"] == 0.7


def test_scale_height_sin_reduccion_falla():
    with pytest.raises(ValueError, match="no reduce"):
        validate_ops({"operations": [{"op": "scale_height", "factor": 1.0}]})
