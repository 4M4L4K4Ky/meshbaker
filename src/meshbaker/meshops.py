"""Operaciones de edicion de malla en lenguaje natural.

El LLM no toca la geometria: traduce la frase a una lista corta de
operaciones con numeros. Estas se validan aqui y el navegador las aplica.
"""

from __future__ import annotations

from typing import Any, Mapping

MAX_OPS = 3


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _number(value: Any, default: float, low: float, high: float, field: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        parsed = default
    if parsed != parsed:  # NaN
        parsed = default
    return _clamp(parsed, low, high)


def validate_ops(data: Mapping[str, Any]) -> dict:
    """Valida y normaliza el plan devuelto por el modelo."""
    if not isinstance(data, Mapping):
        raise ValueError("El plan no es un objeto JSON")
    operations = data.get("operations")
    if not isinstance(operations, list) or not operations:
        raise ValueError(
            "El modelo no encontro un cambio de forma en la peticion. "
            "Prueba con algo como 'laterales rectos' o 'cabeza mas pequena'."
        )
    if len(operations) > MAX_OPS:
        raise ValueError(f"Demasiadas operaciones (maximo {MAX_OPS})")

    clean: list[dict] = []
    for index, operation in enumerate(operations, start=1):
        if not isinstance(operation, Mapping):
            raise ValueError(f"La operacion {index} no es un objeto")
        kind = operation.get("op")

        if kind == "scale_region":
            start = _number(operation.get("height_from"), 0.0, 0.0, 0.95, "height_from")
            end = _number(operation.get("height_to"), 1.0, 0.05, 1.0, "height_to")
            if end - start < 0.05:
                raise ValueError(f"La region {index} es demasiado pequena")
            clean.append(
                {
                    "op": "scale_region",
                    "height_from": round(start, 3),
                    "height_to": round(end, 3),
                    "width_factor": round(
                        _number(
                            operation.get("width_factor"), 1.0, 0.4, 2.5, "width_factor"
                        ),
                        3,
                    ),
                    "height_factor": round(
                        _number(
                            operation.get("height_factor"), 1.0, 0.5, 2.0, "height_factor"
                        ),
                        3,
                    ),
                }
            )
        elif kind == "translate_region":
            start = _number(operation.get("height_from"), 0.0, 0.0, 0.95, "height_from")
            end = _number(operation.get("height_to"), 1.0, 0.05, 1.0, "height_to")
            if end - start < 0.05:
                raise ValueError(f"La region {index} es demasiado pequena")
            shift = _number(
                operation.get("up_shift_mm"), 0.0, -60.0, 60.0, "up_shift_mm"
            )
            if abs(shift) < 0.05:
                raise ValueError(f"El desplazamiento {index} es cero")
            clean.append(
                {
                    "op": "translate_region",
                    "height_from": round(start, 3),
                    "height_to": round(end, 3),
                    "up_shift_mm": round(shift, 3),
                }
            )
        elif kind == "straighten":
            start = _number(operation.get("height_from"), 0.0, 0.0, 0.95, "height_from")
            end = _number(operation.get("height_to"), 1.0, 0.05, 1.0, "height_to")
            if end - start < 0.05:
                raise ValueError(f"La region {index} es demasiado pequena")
            reference = str(operation.get("reference") or "max").lower()
            if reference not in {"max", "median", "min"}:
                reference = "max"
            clean.append(
                {
                    "op": "straighten",
                    "height_from": round(start, 3),
                    "height_to": round(end, 3),
                    "reference_from": round(
                        _number(
                            operation.get("reference_from"),
                            0.75,
                            0.0,
                            1.0,
                            "reference_from",
                        ),
                        3,
                    ),
                    "reference_to": round(
                        _number(
                            operation.get("reference_to"), 1.0, 0.0, 1.0, "reference_to"
                        ),
                        3,
                    ),
                    "reference": reference,
                    "strength": round(
                        _number(operation.get("strength"), 1.0, 0.2, 1.0, "strength"),
                        3,
                    ),
                }
            )
        elif kind == "rotate_min_height":
            clean.append({"op": "rotate_min_height"})
        elif kind == "scale_height":
            factor = _number(operation.get("factor"), 1.0, 0.5, 1.0, "factor")
            if factor >= 0.999:
                raise ValueError(f"La escala {index} no reduce la altura")
            clean.append({"op": "scale_height", "factor": round(factor, 3)})
        else:
            raise ValueError(f"Operacion no permitida: {kind!r}")

    summary = str(data.get("summary") or "").strip()[:240]
    return {"summary": summary, "operations": clean}
