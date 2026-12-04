"""Especificaciones: construccion, validacion y modo parametrico.

El formulario de la UI no habla con el LLM: construye una spec con
`build_spec` y, si la pieza es una caja con taladros pasantes, el pipeline
genera la geometria de forma determinista sin pedir codigo al modelo.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable, Mapping

MIN_MM = 0.1

DIMENSION_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)",
    re.IGNORECASE,
)
WALL_RE = re.compile(r"pared\s*(?:de\s*)?(\d+(?:[.,]\d+)?)\s*mm", re.IGNORECASE)
HOLE_DIAM_RE = re.compile(
    r"(?:agujeros?|taladros?|perforaciones?)[^.\n]{0,40}?"
    r"(?:de\s*)?(?:Ø|ø|di[aá]metro\s*)?(\d+(?:[.,]\d+)?)\s*mm",
    re.IGNORECASE,
)
SCREW_RE = re.compile(r"\bM(\d+(?:[.,]\d+)?)\b")
COUNT_RE = re.compile(
    r"\b(un|una|dos|tres|cuatro|cinco|seis|\d+)\s+"
    r"(?:agujeros?|taladros?|tornillos?|perforaciones?)\b",
    re.IGNORECASE,
)
COUNT_WORDS = {
    "un": 1,
    "una": 1,
    "dos": 2,
    "tres": 3,
    "cuatro": 4,
    "cinco": 5,
    "seis": 6,
}


def _to_float(text: str) -> float:
    return float(text.replace(",", "."))


def parse_brief(text: str) -> dict:
    """Extrae cotas explicitas del texto del usuario.

    El texto manda sobre la imagen, asi que estas medidas se aplican al
    formulario aunque la vision devuelva otra cosa.
    """
    result: dict[str, Any] = {}
    match = DIMENSION_RE.search(text)
    if match:
        result["dimensions"] = {
            "x": _to_float(match.group(1)),
            "y": _to_float(match.group(2)),
            "z": _to_float(match.group(3)),
        }

    match = WALL_RE.search(text)
    if match:
        result["wall"] = _to_float(match.group(1))

    match = HOLE_DIAM_RE.search(text) or SCREW_RE.search(text)
    if match:
        result["hole_diameter"] = _to_float(match.group(1))

    match = COUNT_RE.search(text)
    if match:
        token = match.group(1).lower()
        count = COUNT_WORDS.get(token)
        if count is None and token.isdigit():
            count = int(token)
        if count:
            result["hole_count"] = count

    lowered = text.lower()
    if re.search(r"\bpasantes?\b", lowered):
        result["through"] = True
    elif re.search(r"\bciegos?\b", lowered):
        result["through"] = False
    if "huec" in lowered:
        result["hollow_hint"] = True
    return result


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

        through = hole.get("through", True)
        through = True if through is None else bool(through)
        depth = None
        if not through:
            raw_depth = hole.get("depth")
            depth = (
                dims["z"] / 2
                if raw_depth in (None, "")
                else _num(raw_depth, f"agujero {index}: fondo")
            )
            if depth < MIN_MM:
                raise ValueError(
                    f"El fondo del agujero {index} debe ser >= {MIN_MM} mm"
                )
            if depth >= dims["z"]:
                through = True
                depth = None

        if through:
            description = f"Orificio pasante de {diameter:g} mm"
            size = {"diameter": round(diameter, 3)}
            z_position = dims["z"] / 2
        else:
            description = (
                f"Orificio ciego de {diameter:g} mm con {depth:g} mm de fondo"
            )
            size = {"diameter": round(diameter, 3), "depth": round(depth, 3)}
            z_position = dims["z"]

        features.append(
            {
                "type": "hole",
                "description": description,
                "position_mm": [round(hx, 3), round(hy, 3), round(z_position, 3)],
                "size_mm": size,
                "through": through,
                "axis": "z",
            }
        )

    wall = None
    if wall_thickness not in (None, ""):
        wall = _num(wall_thickness, "pared")
        if wall < MIN_MM:
            raise ValueError(f"La pared debe ser >= {MIN_MM} mm")
        if wall > min(dims["x"], dims["y"]) / 2 - MIN_MM:
            raise ValueError("La pared es demasiado gruesa para esta pieza")
        if wall > dims["z"] - MIN_MM:
            raise ValueError(
                "La pared debe ser menor que Z; si no, no queda hueco en la caja"
            )

    name = (object_name or "").strip() or "Pieza"
    if summary is None:
        summary = (
            f"Pieza de {dims['x']:g}x{dims['y']:g}x{dims['z']:g} mm "
            f"con {len(features)} taladro(s) pasante(s)."
        )
        if wall:
            summary = (
                f"Caja hueca de {dims['x']:g}x{dims['y']:g}x{dims['z']:g} mm, "
                f"pared de {wall:g} mm y abierta por arriba."
            )

    if wall:
        features.append(
            {
                "type": "shell",
                "description": f"Caja hueca abierta por arriba, pared de {wall:g} mm",
                "wall_mm": round(wall, 3),
                "open_top": True,
            }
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
    """Extrae los taladros verticales de una spec (pasantes o ciegos)."""
    holes = []
    for feature in spec.get("features") or []:
        if feature.get("type") != "hole":
            continue
        position = feature.get("position_mm") or [0, 0, 0]
        size = feature.get("size_mm") or {}
        diameter = size.get("diameter")
        if diameter is None:
            continue
        through = bool(feature.get("through"))
        holes.append(
            {
                "x": float(position[0]),
                "y": float(position[1]),
                "diameter": float(diameter),
                "through": through,
                "depth": None if through else size.get("depth"),
            }
        )
    return holes


WINDOW_FACES = ("left", "right", "front", "back", "top", "bottom")


def windows_from_spec(spec: Mapping[str, Any]) -> list[dict]:
    """Ventanas rectangulares en una cara de la caja.

    `position_mm` es la esquina minima sobre la cara: (Y, Z) en left/right,
    (X, Z) en front/back y (X, Y) en top/bottom. `width` corre en el primer
    eje de la cara y `height` en el segundo.
    """
    dims = spec.get("dimensions_mm") or {}
    try:
        float(dims.get("x"))
        float(dims.get("y"))
        float(dims.get("z"))
    except (TypeError, ValueError):
        return []

    windows = []
    for feature in spec.get("features") or []:
        if feature.get("type") != "window":
            continue
        face = str(feature.get("face") or "").lower()
        if face not in WINDOW_FACES:
            continue
        position = feature.get("position_mm") or []
        size = feature.get("size_mm") or {}
        try:
            if len(position) >= 3:
                px, py, pz = (
                    float(position[0]),
                    float(position[1]),
                    float(position[2]),
                )
                if face in ("left", "right"):
                    u, v = py, pz
                elif face in ("front", "back"):
                    u, v = px, pz
                else:
                    u, v = px, py
            else:
                u = float(position[0])
                v = float(position[1])
            width = float(size.get("width"))
            height = float(size.get("height"))
        except (TypeError, ValueError, IndexError):
            continue
        through = bool(feature.get("through", True))
        depth = None
        if not through:
            raw = size.get("depth", feature.get("depth_mm"))
            try:
                depth = float(raw)
            except (TypeError, ValueError):
                continue
            if depth < MIN_MM:
                continue
        windows.append(
            {
                "face": face,
                "u": u,
                "v": v,
                "width": width,
                "height": height,
                "through": through,
                "depth": depth,
            }
        )
    return windows


def fillet_radius(spec: Mapping[str, Any]) -> float:
    """Radio de redondeo de las aristas verticales (0 si no hay)."""
    for feature in spec.get("features") or []:
        if feature.get("type") != "fillet":
            continue
        size = feature.get("size_mm") or {}
        raw = feature.get("radius_mm", feature.get("radius", size.get("value")))
        try:
            radius = float(raw)
        except (TypeError, ValueError):
            continue
        if radius >= MIN_MM:
            return radius
    return 0.0


def shell_wall(spec: Mapping[str, Any]) -> float | None:
    """Grosor de pared si la spec declara una caja hueca."""
    default = spec.get("wall_thickness_mm")
    for feature in spec.get("features") or []:
        if feature.get("type") == "shell":
            value = feature.get("wall_mm")
            if value is None:
                value = default
            if value is not None:
                return float(value)
    return None


def is_parametric(spec: Mapping[str, Any]) -> bool:
    """True si la pieza es una caja (maciza o hueca) con taladros en Z.

    Solo esas piezas se pueden construir sin LLM. Cualquier otra forma
    (chaflan, ranura, pared, taladro lateral...) vuelve al codegen.
    """
    try:
        dims = spec.get("dimensions_mm") or {}
        if any(float(dims.get(axis, 0)) < MIN_MM for axis in ("x", "y", "z")):
            return False
        shells = 0
        for feature in spec.get("features") or []:
            kind = feature.get("type")
            if kind == "shell":
                shells += 1
                wall = feature.get("wall_mm")
                if wall is None:
                    wall = spec.get("wall_thickness_mm")
                if wall is None or float(wall) < MIN_MM:
                    return False
                if not feature.get("open_top", True):
                    return False
                continue
            if kind == "fillet":
                size = feature.get("size_mm") or {}
                raw = feature.get("radius_mm", feature.get("radius", size.get("value")))
                try:
                    radius = float(raw)
                except (TypeError, ValueError):
                    return False
                if radius < MIN_MM:
                    return False
                continue
            if kind == "window":
                face = str(feature.get("face") or "").lower()
                if face not in WINDOW_FACES:
                    return False
                position = feature.get("position_mm") or []
                size = feature.get("size_mm") or {}
                if len(position) < 2:
                    return False
                try:
                    if not (
                        math.isfinite(float(position[0]))
                        and math.isfinite(float(position[1]))
                    ):
                        return False
                    width = float(size.get("width"))
                    height = float(size.get("height"))
                except (TypeError, ValueError):
                    return False
                if width < MIN_MM or height < MIN_MM:
                    return False
                if not feature.get("through", True):
                    depth = size.get("depth", feature.get("depth_mm"))
                    if depth is None or float(depth) < MIN_MM:
                        return False
                continue
            if kind != "hole":
                return False
            if not feature.get("through"):
                depth = (feature.get("size_mm") or {}).get("depth")
                if depth is None or float(depth) < MIN_MM:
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
        if shells > 1:
            return False
    except (TypeError, ValueError):
        return False
    return True


FORM_PARAM_TYPES = {"hole", "shell"}
FREEFORM_HINTS = ("forma libre", "organica", "orgánica", "decorativa", "figura")


def form_values(spec: Mapping[str, Any]) -> dict:
    """Traduce una spec de vision a los campos del formulario.

    Devuelve tambien un aviso cuando la pieza no se puede representar como
    caja con taladros (coche, figura, pieza con ranuras...).
    """
    dims = spec.get("dimensions_mm") or {}
    features = spec.get("features") or []
    kinds = [str(feature.get("type")) for feature in features]
    summary = str(spec.get("summary") or "")
    notes = " ".join(str(item) for item in (spec.get("assumptions") or [])).lower()
    freeform = any(word in notes for word in FREEFORM_HINTS)
    representable = not freeform and all(kind in FORM_PARAM_TYPES for kind in kinds)

    wall = spec.get("wall_thickness_mm")
    try:
        wall = float(wall) if wall is not None else None
    except (TypeError, ValueError):
        wall = None

    holes: list[list[float]] = []
    if representable:
        for feature in features:
            if feature.get("type") != "hole":
                continue
            position = feature.get("position_mm") or [0, 0, 0]
            size = feature.get("size_mm") or {}
            diameter = size.get("diameter")
            if diameter is None:
                continue
            through = bool(feature.get("through"))
            holes.append(
                [
                    float(position[0]),
                    float(position[1]),
                    float(diameter),
                    through,
                    None if through else size.get("depth"),
                ]
            )
        if wall is None and ("shell" in kinds or "huec" in summary.lower()):
            wall = 2.0
    else:
        wall = None

    warning = None
    if not representable:
        detected = ", ".join(sorted(set(kinds))) or "forma libre"
        warning = (
            f"⚠️ **La imagen no es una pieza paramétrica** ({detected}). "
            "El formulario solo construye cajas con taladros: si generas ahora "
            "saldrá la caja envolvente. Para figuras orgánicas hace falta un "
            "pipeline de imagen-a-malla, no CAD."
        )

    return {
        "object_name": spec.get("object_name") or "Pieza",
        "x": dims.get("x"),
        "y": dims.get("y"),
        "z": dims.get("z"),
        "wall": wall,
        "hollow": wall is not None,
        "holes": holes,
        "warning": warning,
        "summary": summary,
    }


def brief_from_spec(spec: Mapping[str, Any]) -> str:
    """Texto legible que se pasa al codegen cuando hace falta el LLM."""
    dims = spec.get("dimensions_mm") or {}
    parts = [
        f"{spec.get('object_name', 'Pieza')}: "
        f"{float(dims.get('x', 0)):g} x {float(dims.get('y', 0)):g} x "
        f"{float(dims.get('z', 0)):g} mm."
    ]
    for index, hole in enumerate(holes_from_spec(spec), start=1):
        if hole["through"]:
            parts.append(
                f"Taladro {index} pasante de {hole['diameter']:g} mm en "
                f"({hole['x']:g}, {hole['y']:g}) mm desde la esquina minima."
            )
        else:
            parts.append(
                f"Taladro {index} ciego de {hole['diameter']:g} mm y "
                f"{float(hole['depth']):g} mm de fondo en "
                f"({hole['x']:g}, {hole['y']:g}) mm desde la esquina minima."
            )
    wall = shell_wall(spec)
    if wall:
        parts.append(f"Caja hueca con pared de {wall:g} mm, abierta por arriba.")
    return " ".join(parts)
