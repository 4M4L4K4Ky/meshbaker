"""Especificaciones: construccion, validacion y modo parametrico.

El formulario de la UI no habla con el LLM: construye una spec con
`build_spec` y, si la pieza es una caja con taladros pasantes, el pipeline
genera la geometria de forma determinista sin pedir codigo al modelo.
"""

from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

MIN_MM = 0.1


def _num(value: Any, field: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} debe ser un numero") from None
    if not math.isfinite(number):
        raise ValueError(f"{field} debe ser finito")
    return number


def build_spec(
    object_name: str,
    x: Any,
    y: Any,
    z: Any,
    holes: Iterable[Mapping[str, Any]] = (),
    wall_thickness: Any | None = None,
    summary: str | None = None,
) -> dict:
    """Crea una spec valida a partir de los campos del formulario."""
    dims = {"x": _num(x, "X"), "y": _num(y, "Y"), "z": _num(z, "Z")}
    for axis, value in dims.items():
        if value < MIN_MM:
            raise ValueError(f"La dimension {axis.upper()} debe ser >= {MIN_MM} mm")

    features: list[dict] = []
    for index, hole in enumerate(holes, start=1):
        hx = _num(hole.get("x"), f"agujero {index}: X")
        hy = _num(hole.get("y"), f"agujero {index}: Y")
        diameter = _num(hole.get("diameter"), f"agujero {index}: diametro")
        if diameter < MIN_MM:
            raise ValueError(f"El diametro del agujero {index} debe ser >= {MIN_MM} mm")
        if not (0 <= hx <= dims["x"] and 0 <= hy <= dims["y"]):
            raise ValueError(
                f"El agujero {index} en ({hx:g}, {hy:g}) queda fuera de la pieza "
                f"{dims['x']:g}x{dims['y']:g} mm"
            )
        radius = diameter / 2
        if (
            hx - radius <= 0
            or hx + radius >= dims["x"]
            or hy - radius <= 0
            or hy + radius >= dims["y"]
        ):
            raise ValueError(
                f"El agujero {index} toca el borde de la pieza; alejalo al menos "
                f"{radius:g} mm"
            )
        features.append(
            {
                "type": "hole",
                "description": f"Orificio pasante de {diameter:g} mm",
                "position_mm": [round(hx, 3), round(hy, 3), round(dims["z"] / 2, 3)],
                "size_mm": {"diameter": round(diameter, 3)},
                "through": True,
                "axis": "z",
            }
        )

    wall = None
    if wall_thickness not in (None, ""):
        wall = _num(wall_thickness, "pared")
        if wall < MIN_MM:
            raise ValueError(f"La pared debe ser >= {MIN_MM} mm")

    name = (object_name or "").strip() or "Pieza"
    if summary is None:
        summary = (
            f"Pieza de {dims['x']:g}x{dims['y']:g}x{dims['z']:g} mm "
            f"con {len(features)} taladro(s) pasante(s)."
        )

    return {
        "object_name": name,
        "summary": summary,
        "units": "mm",
        "dimensions_mm": {axis: round(value, 3) for axis, value in dims.items()},
        "wall_thickness_mm": wall,
        "features": features,
        "tolerances_mm": {"general": 0.1, "holes": 0.05},
        "print_orientation": "Placa plana sobre la mesa (Z arriba)",
        "assumptions": [],
    }


def validate_spec(spec: Mapping[str, Any]) -> dict:
    """Comprueba lo minimo que necesita el pipeline y devuelve la spec."""
    if not isinstance(spec, Mapping):
        raise ValueError("La especificacion debe ser un objeto JSON")
    dims = spec.get("dimensions_mm")
    if not isinstance(dims, Mapping):
        raise ValueError("La especificacion no define dimensions_mm")
    for axis in ("x", "y", "z"):
        value = _num(dims.get(axis), f"dimension {axis.upper()}")
        if value < MIN_MM:
            raise ValueError(f"La dimension {axis.upper()} debe ser >= {MIN_MM} mm")
    features = spec.get("features") or []
    if not isinstance(features, list):
        raise ValueError("features debe ser una lista")
    return dict(spec)


def holes_from_spec(spec: Mapping[str, Any]) -> list[dict]:
    """Extrae los taladros pasantes verticales de una spec."""
    holes = []
    for feature in spec.get("features") or []:
        if feature.get("type") != "hole" or not feature.get("through"):
            continue
        position = feature.get("position_mm") or [0, 0, 0]
        diameter = (feature.get("size_mm") or {}).get("diameter")
        if diameter is None:
            continue
        holes.append(
            {
                "x": float(position[0]),
                "y": float(position[1]),
                "diameter": float(diameter),
            }
        )
    return holes


def is_parametric(spec: Mapping[str, Any]) -> bool:
    """True si la pieza es una caja con taladros pasantes en Z.

    Solo esas piezas se pueden construir sin LLM. Cualquier otra forma
    (chaflan, ranura, pared, taladro lateral...) vuelve al codegen.
    """
    try:
        dims = spec.get("dimensions_mm") or {}
        if any(float(dims.get(axis, 0)) < MIN_MM for axis in ("x", "y", "z")):
            return False
        for feature in spec.get("features") or []:
            if feature.get("type") != "hole" or not feature.get("through"):
                return False
            if str(feature.get("axis", "z")).lower() != "z":
                return False
            diameter = (feature.get("size_mm") or {}).get("diameter")
            if diameter is None or float(diameter) < MIN_MM:
                return False
            position = feature.get("position_mm") or []
            if len(position) < 2:
                return False
            if not math.isfinite(float(position[0])):
                return False
            if not math.isfinite(float(position[1])):
                return False
    except (TypeError, ValueError):
        return False
    return True


def brief_from_spec(spec: Mapping[str, Any]) -> str:
    """Texto legible que se pasa al codegen cuando hace falta el LLM."""
    dims = spec.get("dimensions_mm") or {}
    parts = [
        f"{spec.get('object_name', 'Pieza')}: "
        f"{float(dims.get('x', 0)):g} x {float(dims.get('y', 0)):g} x "
        f"{float(dims.get('z', 0)):g} mm."
    ]
    for index, hole in enumerate(holes_from_spec(spec), start=1):
        parts.append(
            f"Taladro {index} pasante de {hole['diameter']:g} mm en "
            f"({hole['x']:g}, {hole['y']:g}) mm desde la esquina minima."
        )
    return " ".join(parts)
