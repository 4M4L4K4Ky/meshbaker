"""Generador determinista de piezas parametricas.

Caja con taladros pasantes en Z. No usa LLM: la misma spec produce siempre
el mismo script y, por tanto, el mismo STL. El script resultante se ejecuta
igual que los generados por el modelo, con el validador inyectado.
"""

from __future__ import annotations

from typing import Any, Mapping

from .spec import (
    fillet_radius,
    holes_from_spec,
    is_parametric,
    shell_wall,
    windows_from_spec,
)

SEGMENTS = 48
CLEARANCE_MM = 2.0

_HEADER = '''\
import bpy
import bmesh


def clear_scene():
    for obj in list(bpy.data.objects):
        if obj.type == "MESH":
            bpy.data.objects.remove(obj, do_unlink=True)


def mesh_from_bmesh(name, bm):
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    obj = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def boolean_difference(target, cutter):
    mod = target.modifiers.new("cut", "BOOLEAN")
    mod.operation = "DIFFERENCE"
    mod.solver = "EXACT"
    mod.object = cutter
    bpy.context.view_layer.objects.active = target
    bpy.ops.object.modifier_apply(modifier=mod.name)
    bpy.data.objects.remove(cutter, do_unlink=True)


def bevel_vertical(bm, radius, segments=6):
    """Redondea las aristas verticales (las que corren en Z)."""
    if radius <= 0:
        return
    edges = [
        edge
        for edge in bm.edges
        if abs(edge.verts[0].co.z - edge.verts[1].co.z) > 1e-6
    ]
    if edges:
        bmesh.ops.bevel(
            bm,
            geom=edges,
            offset=radius,
            offset_type="OFFSET",
            segments=segments,
            profile=0.5,
            affect="EDGES",
        )


clear_scene()
'''


def _f(value: float) -> str:
    """Numero como literal Python sin ceros sobrantes."""
    text = f"{float(value):.4f}".rstrip("0").rstrip(".")
    return text or "0"


def build_script(spec: Mapping[str, Any]) -> str:
    """Devuelve el script bpy de una pieza parametrica."""
    if not is_parametric(spec):
        raise ValueError("La especificacion no es parametrica: usa el codegen")

    dims = spec["dimensions_mm"]
    x = float(dims["x"])
    y = float(dims["y"])
    z = float(dims["z"])
    depth = z + 2 * CLEARANCE_MM

    lines = [_HEADER]
    lines.append("SIZE = (%s, %s, %s)" % (_f(x), _f(y), _f(z)))
    lines.append("")
    lines.append("# Base: cubo unitario escalado y trasladado al primer octante.")
    lines.append("bm = bmesh.new()")
    lines.append("bmesh.ops.create_cube(bm, size=1.0)")
    lines.append("bmesh.ops.scale(bm, vec=SIZE, verts=bm.verts)")
    lines.append(
        "bmesh.ops.translate(bm, vec=(SIZE[0] / 2.0, SIZE[1] / 2.0, SIZE[2] / 2.0),"
        " verts=bm.verts)"
    )
    radius = fillet_radius(spec)
    if radius > 0:
        lines.append("# Redondeo de las aristas verticales: radio %.3f mm" % radius)
        lines.append("bevel_vertical(bm, %s)" % _f(radius))
    lines.append('base = mesh_from_bmesh("MB_base", bm)')
    lines.append("")

    wall = shell_wall(spec)
    if wall:
        inner_x = x - 2 * wall
        inner_y = y - 2 * wall
        # El cortador sobresale por arriba para dejar la caja abierta.
        inner_z = z - wall + CLEARANCE_MM
        center_z = wall + inner_z / 2.0
        lines.append(
            "# Vaciado: pared %.3f mm, abierto por arriba" % wall
        )
        lines.append("bm = bmesh.new()")
        lines.append("bmesh.ops.create_cube(bm, size=1.0)")
        lines.append(
            "bmesh.ops.scale(bm, vec=(%s, %s, %s), verts=bm.verts)"
            % (_f(inner_x), _f(inner_y), _f(inner_z))
        )
        lines.append(
            "bmesh.ops.translate(bm, vec=(%s, %s, %s), verts=bm.verts)"
            % (_f(x / 2.0), _f(y / 2.0), _f(center_z))
        )
        lines.append('cutter = mesh_from_bmesh("MB_cavity", bm)')
        lines.append("boolean_difference(base, cutter)")
        lines.append("")

    for index, hole in enumerate(holes_from_spec(spec), start=1):
        radius = hole["diameter"] / 2.0
        if hole["through"]:
            cut_depth = z + 2 * CLEARANCE_MM
            cut_center_z = z / 2.0
            kind = "pasante"
        else:
            blind = float(hole["depth"])
            cut_depth = blind + CLEARANCE_MM
            cut_center_z = z - blind / 2.0 + CLEARANCE_MM / 2.0
            kind = "ciego de %s mm" % _f(blind)
        lines.append(
            "# Taladro %d %s: %.3f mm en (%.3f, %.3f)"
            % (index, kind, hole["diameter"], hole["x"], hole["y"])
        )
        lines.append("bm = bmesh.new()")
        lines.append("bmesh.ops.create_cone(")
        lines.append("    bm, cap_ends=True, cap_tris=False, segments=%d," % SEGMENTS)
        lines.append(
            "    radius1=%s, radius2=%s, depth=%s,"
            % (_f(radius), _f(radius), _f(cut_depth))
        )
        lines.append(")")
        lines.append(
            "bmesh.ops.translate(bm, vec=(%s, %s, %s), verts=bm.verts)"
            % (_f(hole["x"]), _f(hole["y"]), _f(cut_center_z))
        )
        lines.append('cutter = mesh_from_bmesh("MB_hole_%d", bm)' % index)
        lines.append("boolean_difference(base, cutter)")
        lines.append("")

    for index, window in enumerate(windows_from_spec(spec), start=1):
        face = window["face"]
        u, v = window["u"], window["v"]
        width, height = window["width"], window["height"]
        through = window["through"]
        depth = window["depth"]
        if face in ("left", "right"):
            if through:
                span = (wall + 2 * CLEARANCE_MM) if wall else (x + 2 * CLEARANCE_MM)
                x0 = -CLEARANCE_MM if face == "left" else x - span + CLEARANCE_MM
                dx = span
            else:
                x0 = 0.0 if face == "left" else x - depth
                dx = depth
            y0, z0, dy, dz = u, v, width, height
        elif face in ("front", "back"):
            if through:
                span = (wall + 2 * CLEARANCE_MM) if wall else (y + 2 * CLEARANCE_MM)
                y0 = -CLEARANCE_MM if face == "front" else y - span + CLEARANCE_MM
                dy = span
            else:
                y0 = 0.0 if face == "front" else y - depth
                dy = depth
            x0, z0, dx, dz = u, v, width, height
        else:  # top / bottom
            if through:
                span = (wall + 2 * CLEARANCE_MM) if wall else (z + 2 * CLEARANCE_MM)
                z0 = -CLEARANCE_MM if face == "bottom" else z - span + CLEARANCE_MM
                dz = span
            else:
                z0 = 0.0 if face == "bottom" else z - depth
                dz = depth
            x0, y0, dx, dy = u, v, width, height
        kind = "pasante" if through else "ciega de %s mm" % _f(depth)
        lines.append(
            "# Ventana %d en cara %s, %s: %.3f x %.3f mm en (%.3f, %.3f)"
            % (index, face, kind, width, height, u, v)
        )
        lines.append("bm = bmesh.new()")
        lines.append("bmesh.ops.create_cube(bm, size=1.0)")
        lines.append(
            "bmesh.ops.scale(bm, vec=(%s, %s, %s), verts=bm.verts)"
            % (_f(dx), _f(dy), _f(dz))
        )
        lines.append(
            "bmesh.ops.translate(bm, vec=(%s, %s, %s), verts=bm.verts)"
            % (_f(x0 + dx / 2.0), _f(y0 + dy / 2.0), _f(z0 + dz / 2.0))
        )
        lines.append('cutter = mesh_from_bmesh("MB_window_%d", bm)' % index)
        lines.append("boolean_difference(base, cutter)")
        lines.append("")

    lines.append("bpy.context.view_layer.update()")
    return "\n".join(lines)
