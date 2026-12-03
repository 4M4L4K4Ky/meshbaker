# =============================================================================
# MeshBaker - validador y exportador inyectado automaticamente.
# Se ejecuta SIEMPRE despues del script generado por el LLM.
# No forma parte del codigo generado: puede importar os/sys con seguridad.
# =============================================================================
import bpy
import bmesh
import json
import math
import os
import sys
from mathutils import Vector

OUT_DIR = os.environ.get("MESHBAKER_OUT_DIR", "")
STL_PATH = os.path.join(OUT_DIR, "piece.stl")
PREVIEW_PATH = os.path.join(OUT_DIR, "preview.png")
REPORT_PATH = os.path.join(OUT_DIR, "report.json")
SPEC_PATH = os.path.join(OUT_DIR, "spec.json")
RENDER_PREVIEW = os.environ.get("MESHBAKER_RENDER", "1") == "1"
RES_X = int(os.environ.get("MESHBAKER_RES_X", "800"))
RES_Y = int(os.environ.get("MESHBAKER_RES_Y", "600"))


def write_report(status, errors, objects=None, **extra):
    payload = {"status": status, "errors": list(errors), "objects": objects or []}
    payload.update(extra)
    if REPORT_PATH:
        try:
            with open(REPORT_PATH, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
        except OSError:
            pass
    return payload


def fail(status, message, code=3, objects=None, **extra):
    write_report(status, [message], objects, **extra)
    print("MESHBAKER_FAIL: " + message, file=sys.stderr)
    sys.exit(code)


def to_object_mode():
    active = bpy.context.view_layer.objects.active
    if active is not None and active.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")


def apply_modifiers(objects):
    for obj in objects:
        bpy.context.view_layer.objects.active = obj
        for modifier in list(obj.modifiers):
            try:
                bpy.ops.object.modifier_apply(modifier=modifier.name)
            except Exception:
                obj.modifiers.remove(modifier)


def render_preview(objects):
    corners = []
    for obj in objects:
        for corner in obj.bound_box:
            corners.append(obj.matrix_world @ Vector(corner))
    if not corners:
        return None
    minimum = Vector((min(c[i] for c in corners) for i in range(3)))
    maximum = Vector((max(c[i] for c in corners) for i in range(3)))
    center = (minimum + maximum) / 2.0
    max_dim = max(maximum - minimum)
    distance = max(max_dim * 2.4, 20.0)

    camera_data = bpy.data.cameras.new("MB_Camera")
    camera_data.lens = 50
    camera_data.clip_end = distance * 6.0
    camera = bpy.data.objects.new("MB_Camera", camera_data)
    bpy.context.scene.collection.objects.link(camera)
    direction = Vector((1.0, -1.35, 0.9)).normalized()
    camera.location = center + direction * distance
    camera.rotation_euler = (center - camera.location).to_track_quat("-Z", "Y").to_euler()

    scene = bpy.context.scene
    scene.camera = camera
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "SINGLE"
    scene.display.shading.single_color = (0.75, 0.76, 0.78)
    scene.display.shading.show_cavity = True
    scene.display.shading.cavity_type = "BOTH"
    scene.display.shading.background_type = "VIEWPORT"
    scene.display.shading.background_color = (0.09, 0.09, 0.11)
    scene.render.resolution_x = RES_X
    scene.render.resolution_y = RES_Y
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = PREVIEW_PATH
    scene.render.film_transparent = False
    try:
        bpy.ops.render.render(write_still=True)
    except Exception as exc:
        print("MESHBAKER_WARN: preview fallo: %s" % exc, file=sys.stderr)
        return None
    return PREVIEW_PATH if os.path.exists(PREVIEW_PATH) else None


def check_features():
    """Comprueba con rayos que los agujeros pasantes de spec.json existen."""
    if not os.path.exists(SPEC_PATH):
        return []
    try:
        with open(SPEC_PATH, encoding="utf-8") as handle:
            spec = json.load(handle)
    except (OSError, ValueError):
        return []

    meshes = [obj for obj in bpy.context.scene.objects if obj.type == "MESH"]
    results = []
    for feature in spec.get("features") or []:
        if feature.get("type") != "hole" or not feature.get("through"):
            continue
        position = feature.get("position_mm") or [0, 0, 0]
        try:
            x, y = float(position[0]), float(position[1])
        except (TypeError, ValueError, IndexError):
            continue

        blocked = False
        for obj in meshes:
            inverse = obj.matrix_world.inverted()
            origin = inverse @ Vector((x, y, -1.0))
            direction = (inverse.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
            try:
                hit = obj.ray_cast(origin, direction, distance=10000.0)[0]
            except Exception:
                continue
            if hit:
                blocked = True
                break

        results.append(
            {
                "type": "hole",
                "position_mm": [x, y],
                "diameter_mm": (feature.get("size_mm") or {}).get("diameter"),
                "ok": not blocked,
                "reason": "" if not blocked else "hay material en el centro del agujero",
            }
        )
    return results


try:
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 0.001
    scene.unit_settings.length_unit = "MILLIMETERS"

    to_object_mode()
    meshes = [obj for obj in scene.objects if obj.type == "MESH"]
    if not meshes:
        fail("no_mesh", "El script no creo ningun objeto de malla", code=2)

    for obj in meshes:
        obj.hide_set(False)
        obj.hide_viewport = False
        obj.hide_render = False
        if obj.data.users > 1:
            obj.data = obj.data.copy()

    apply_modifiers(meshes)

    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)

    corners = []
    for obj in meshes:
        for corner in obj.bound_box:
            corners.append(obj.matrix_world @ Vector(corner))
    bbox_min = [min(c[i] for c in corners) for i in range(3)]
    bbox_max = [max(c[i] for c in corners) for i in range(3)]

    # Normaliza la pieza al primer octante: las posiciones de spec.json se
    # miden desde la esquina minima (0,0,0).
    if any(abs(value) > 1e-6 for value in bbox_min):
        offset = Vector((-bbox_min[0], -bbox_min[1], -bbox_min[2]))
        for obj in meshes:
            obj.location += offset
        bpy.context.view_layer.update()
        corners = []
        for obj in meshes:
            for corner in obj.bound_box:
                corners.append(obj.matrix_world @ Vector(corner))
        bbox_min = [min(c[i] for c in corners) for i in range(3)]
        bbox_max = [max(c[i] for c in corners) for i in range(3)]
    bbox_min = [round(value, 3) for value in bbox_min]
    bbox_max = [round(value, 3) for value in bbox_max]

    objects_report = []
    critical = []
    total_volume = 0.0
    for obj in meshes:
        mesh = obj.data
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-6)
        bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
        bm.normal_update()

        non_manifold = sum(1 for edge in bm.edges if not edge.is_manifold)
        boundary = sum(1 for edge in bm.edges if edge.is_boundary)
        degenerate = sum(1 for face in bm.faces if face.calc_area() < 1e-12)
        volume = abs(bm.calc_volume(signed=True)) if bm.faces else 0.0
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()

        dims = tuple(round(value, 3) for value in obj.dimensions)
        entry = {
            "name": obj.name,
            "vertices": len(mesh.vertices),
            "faces": len(mesh.polygons),
            "dimensions_mm": {"x": dims[0], "y": dims[1], "z": dims[2]},
            "volume_mm3": round(volume, 3),
            "non_manifold_edges": non_manifold,
            "boundary_edges": boundary,
            "degenerate_faces": degenerate,
        }
        objects_report.append(entry)
        total_volume += volume

        if non_manifold > 0:
            critical.append("%s: %d aristas non-manifold" % (obj.name, non_manifold))
        if boundary > 0:
            critical.append("%s: %d aristas de borde (malla abierta)" % (obj.name, boundary))
        if volume <= 1e-6:
            critical.append("%s: volumen nulo o negativo" % obj.name)
        if degenerate > 0:
            critical.append("%s: %d caras degeneradas" % (obj.name, degenerate))

    if critical:
        fail("invalid_mesh", "; ".join(critical), code=3, objects=objects_report,
             bbox_min=bbox_min, bbox_max=bbox_max)

    feature_checks = check_features()
    failed_features = [item for item in feature_checks if not item["ok"]]
    if failed_features:
        detail = "; ".join(
            "agujero declarado en %s: %s" % (item["position_mm"], item["reason"])
            for item in failed_features
        )
        fail("invalid_features", detail, code=3, objects=objects_report,
             bbox_min=bbox_min, bbox_max=bbox_max, features=feature_checks)

    bpy.ops.object.select_all(action="DESELECT")
    for obj in meshes:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    try:
        bpy.ops.wm.stl_export(
            filepath=STL_PATH,
            export_selected_objects=True,
            apply_modifiers=True,
        )
    except Exception as exc:
        fail("export_failed", "No se pudo exportar el STL: %s" % exc, code=4,
             objects=objects_report)

    if not os.path.exists(STL_PATH) or os.path.getsize(STL_PATH) == 0:
        fail("export_failed", "El STL no se genero o esta vacio", code=4,
             objects=objects_report)

    preview = render_preview(meshes) if RENDER_PREVIEW else None
    write_report(
        "ok",
        [],
        objects_report,
        stl=STL_PATH,
        preview=preview,
        volume_mm3=round(total_volume, 3),
        bbox_min=bbox_min,
        bbox_max=bbox_max,
        features=feature_checks,
    )
    print("MESHBAKER_OK: " + STL_PATH)
    sys.exit(0)
except SystemExit:
    raise
except Exception as exc:
    import traceback

    traceback.print_exc()
    write_report("error", [str(exc)], objects=locals().get("objects_report"))
    sys.exit(5)
