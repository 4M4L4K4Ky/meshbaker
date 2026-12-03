import pytest

from meshbaker.meshops import funko_plan, validate_ops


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


def test_plan_funko_es_valido():
    plan = validate_ops(funko_plan())
    assert len(plan["operations"]) == 2
    assert plan["operations"][0]["width_factor"] < 1
    assert plan["operations"][1]["width_factor"] > 1
