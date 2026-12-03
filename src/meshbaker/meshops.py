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
        raise ValueError("El plan no contiene operaciones")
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
        else:
            raise ValueError(f"Operacion no permitida: {kind!r}")

    summary = str(data.get("summary") or "").strip()[:240]
    return {"summary": summary, "operations": clean}


def funko_plan() -> dict:
    """Preset: cabeza grande y cuerpo estrecho."""
    return {
        "summary": "Estilo funko: cabeza grande y cuerpo mas estrecho.",
        "operations": [
            {
                "op": "scale_region",
                "height_from": 0.0,
                "height_to": 0.55,
                "width_factor": 0.78,
                "height_factor": 1.0,
            },
            {
                "op": "scale_region",
                "height_from": 0.55,
                "height_to": 1.0,
                "width_factor": 1.38,
                "height_factor": 1.0,
            },
        ],
    }
