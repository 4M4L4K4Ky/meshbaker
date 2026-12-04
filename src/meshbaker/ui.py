"""Interfaz web (Gradio) de MeshBaker.

Pestanas:
- Piezas mecanicas: formulario determinista (caja, hueca, taladros).
- Figuras y relieves: foto -> relieve/litofania o figura TripoSR.
- Crear con IA: prompt -> agente que escribe, ejecuta y revisa la pieza.
- Editor 3D: retoque de un STL con pincel o por texto.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
import webbrowser
from pathlib import Path

import gradio as gr
import pandas as pd
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import editor as editor_mod
from .blender_runner import find_blender
from .config import load_config
from .pipeline import Pipeline
from .spec import build_spec, form_values, parse_brief

CONFIG = load_config()
PROFILES = list(CONFIG.profiles)
MAX_HOLES = 6
HOLE_COLUMNS = ["X (mm)", "Y (mm)", "Ø (mm)", "Pasante", "Fondo (mm)"]
EMPTY_HOLES = pd.DataFrame(
    [[None, None, None, False, None] for _ in range(MAX_HOLES)], columns=HOLE_COLUMNS
)
EDITOR_ROOT = CONFIG.output.path() / "editor"
MODE_LABELS = {
    "parametric": "paramétrica (sin LLM)",
    "relief": "relieve (sin LLM)",
    "figure": "figura 3D (TripoSR)",
    "agent": "agente IA",
    "llm": "codegen LLM",
}


def _blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return False


def _holes_from_table(table) -> list[dict]:
    if table is None:
        return []
    rows = table.itertuples(index=False, name=None) if hasattr(table, "itertuples") else table
    holes = []
    for row in rows:
        x, y, diameter = row[0], row[1], row[2]
        if _blank(x) or _blank(y) or _blank(diameter):
            continue
        through = row[3] if len(row) > 3 else True
        through = True if _blank(through) else bool(through)
        depth = row[4] if len(row) > 4 else None
        holes.append(
            {
                "x": x,
                "y": y,
                "diameter": diameter,
                "through": through,
                "depth": None if through or _blank(depth) else depth,
            }
        )
    return holes


def _holes_to_table(holes: list[list]) -> pd.DataFrame:
    rows = [list(row) + [None] * (len(HOLE_COLUMNS) - len(row)) for row in holes]
    rows = [row[: len(HOLE_COLUMNS)] for row in rows[:MAX_HOLES]]
    rows += [[None] * len(HOLE_COLUMNS) for _ in range(MAX_HOLES - len(rows))]
    return pd.DataFrame(rows, columns=HOLE_COLUMNS)


def _spec_summary(spec: dict) -> str:
    assumptions = spec.get("assumptions") or []
    text = f"**{spec.get('object_name', 'Pieza')}** — {spec.get('summary', '')}"
    if assumptions:
        text += "\n\n" + "\n".join(f"- {item}" for item in assumptions)
    return text


def prefill(image_path, brief, profile_name):
    if not image_path:
        raise gr.Error("Sube una imagen de referencia.")
    if not brief or not brief.strip():
        raise gr.Error("Describe la pieza para que la vision sepa que mirar.")

    pipeline = Pipeline(CONFIG, profile_name)
    try:
        spec = pipeline.analyze(image_path, brief)
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc

    values = form_values(spec)
    parsed = parse_brief(brief)
    taken = []
    if "dimensions" in parsed:
        dims = parsed["dimensions"]
        values["x"] = dims["x"]
        values["y"] = dims["y"]
        values["z"] = dims["z"]
        taken.append(f"{dims['x']:g}×{dims['y']:g}×{dims['z']:g} mm")
    if "wall" in parsed:
        values["wall"] = parsed["wall"]
        values["hollow"] = True
        taken.append(f"pared {parsed['wall']:g} mm")
    elif parsed.get("hollow_hint") and not values["hollow"]:
        values["wall"] = 2.0
        values["hollow"] = True
    if "hole_diameter" in parsed:
        diameter = parsed["hole_diameter"]
        through = parsed.get("through", False)
        if values["holes"]:
            for row in values["holes"]:
                row[2] = diameter
                if "through" in parsed:
                    row[3] = through
        elif parsed.get("hole_count"):
            values["holes"] = [
                [None, None, diameter, through, None]
                for _ in range(min(parsed["hole_count"], MAX_HOLES))
            ]
        taken.append(f"Ø{diameter:g} mm")

    status = _spec_summary(spec)
    if values["warning"]:
        status = values["warning"]
    elif values["hollow"] and values["wall"] == 2.0:
        status += "\n\nSe propone una pared de 2 mm; ajústala si hace falta."
    if taken:
        status += "\n\n**Tomado del texto:** " + ", ".join(taken) + "."

    return (
        values["object_name"],
        values["x"],
        values["y"],
        values["z"],
        "Hueca" if values["hollow"] else "Maciza",
        values["wall"],
        _holes_to_table(values["holes"]),
        status,
    )


def _result_outputs(result):
    report = json.dumps(result.report, ensure_ascii=False, indent=2) if result.report else ""
    spec_json = json.dumps(result.spec, ensure_ascii=False, indent=2) if result.spec else ""
    files = [p for p in (result.stl, result.script_path, result.spec_path) if p]
    agent = result.job_dir / "agent.json"
    if agent.exists():
        files.append(agent)
    status = (
        f"Listo en {result.attempts} intento(s) · {MODE_LABELS.get(result.mode, result.mode)} · "
        f"volumen {result.report.get('volume_mm3', '?')} mm³"
    )
    return report, spec_json, [str(path) for path in files], status


def generate(name, x, y, z, shape, wall, table, profile_name, progress=gr.Progress()):
    hollow = str(shape or "").startswith("Hueca")
    if hollow and wall in (None, ""):
        raise gr.Error("Para una caja hueca indica el grosor de pared.")
    try:
        spec = build_spec(
            name,
            x,
            y,
            z,
            holes=_holes_from_table(table),
            wall_thickness=wall if hollow else None,
        )
    except ValueError as exc:
        raise gr.Error(str(exc)) from exc

    def on_progress(message: str) -> None:
        progress(0.5, desc=message)

    pipeline = Pipeline(CONFIG, profile_name, progress=on_progress)
    try:
        result = pipeline.generate_from_spec(spec)
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc

    if not result.ok:
        raise gr.Error(
            f"No se pudo generar el STL tras {result.attempts} intentos.\n{result.error}"
        )

    code = result.script_path.read_text(encoding="utf-8") if result.script_path.exists() else ""
    report, spec_json, files, status = _result_outputs(result)
    return (
        str(result.stl),
        str(result.preview) if result.preview else None,
        code,
        spec_json,
        report,
        files,
        status,
        str(result.stl),
    )


def generate_relief(image_path, width, base, relief, invert, progress=gr.Progress()):
    if not image_path:
        raise gr.Error("Sube una foto.")

    def on_progress(message: str) -> None:
        progress(0.5, desc=message)

    pipeline = Pipeline(CONFIG, progress=on_progress)
    try:
        result = pipeline.generate_relief(
            image_path, width, base_mm=base, relief_mm=relief, invert=invert
        )
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc

    if not result.ok:
        raise gr.Error(
            f"No se pudo generar el relieve tras {result.attempts} intentos.\n{result.error}"
        )

    code = result.script_path.read_text(encoding="utf-8") if result.script_path.exists() else ""
    report, spec_json, files, status = _result_outputs(result)
    dims = (result.spec or {}).get("dimensions_mm") or {}
    status += f" · {dims.get('x', '?')}×{dims.get('y', '?')}×{dims.get('z', '?')} mm"
    return (
        str(result.stl),
        str(result.preview) if result.preview else None,
        code,
        spec_json,
        report,
        files,
        status,
        str(result.stl),
    )


def generate_figure(image_path, height, remove_bg, resolution, progress=gr.Progress()):
    if not image_path:
        raise gr.Error("Sube una foto.")

    from .figure import available, install_hint

    if not available():
        raise gr.Error(install_hint())

    def on_progress(message: str) -> None:
        progress(0.5, desc=message)

    pipeline = Pipeline(CONFIG, progress=on_progress)
    try:
        result = pipeline.generate_figure(
            image_path,
            height_mm=height,
            remove_bg=bool(remove_bg),
            resolution=int(resolution),
        )
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc

    if not result.ok:
        raise gr.Error(
            f"No se pudo validar la figura tras {result.attempts} intentos.\n{result.error}"
        )

    code = result.script_path.read_text(encoding="utf-8") if result.script_path.exists() else ""
    report, spec_json, files, status = _result_outputs(result)
    return (
        str(result.stl),
        str(result.preview) if result.preview else None,
        code,
        spec_json,
        report,
        files,
        "Figura 3D · " + status,
        str(result.stl),
    )


def create_with_ai(prompt, rounds, profile_name, progress=gr.Progress()):
    """Agente de creacion: prompt -> codigo -> Blender -> revision visual."""
    if not prompt or not prompt.strip():
        raise gr.Error("Describe lo que quieres crear.")

    def on_progress(message: str) -> None:
        progress(0.5, desc=message)

    pipeline = Pipeline(CONFIG, profile_name, progress=on_progress)
    try:
        result = pipeline.generate_from_prompt(prompt, rounds=int(rounds))
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc

    if not result.ok:
        raise gr.Error(
            f"El agente no consiguio un STL valido en {result.rounds} ronda(s).\n"
            f"{result.error}"
        )

    code = result.script_path.read_text(encoding="utf-8") if result.script_path.exists() else ""
    report, spec_json, files, status = _result_outputs(result)
    review = result.review or {}
    extra = f" · {result.rounds} ronda(s)"
    if review:
        extra += f" · revision visual {review.get('match', '?')}/10"
    problems = [str(item) for item in review.get("problems") or []]
    if problems:
        extra += "\n\n**A revisar:** " + "; ".join(problems[:4])
    return (
        str(result.stl),
        str(result.preview) if result.preview else None,
        code,
        spec_json,
        report,
        files,
        status + extra,
        str(result.stl),
    )


def editor_frame(token: str) -> str:
    return (
        '<iframe src="/meshbaker-static/editor.html?mesh='
        + token
        + '" style="width:100%;height:680px;border:0;border-radius:12px;'
        'background:#16161d" allow="fullscreen"></iframe>'
    )


def open_editor(stl_file, last_stl):
    path = stl_file or last_stl
    if not path:
        raise gr.Error("Sube un STL o genera una pieza primero.")
    if not str(path).lower().endswith(".stl"):
        raise gr.Error("El archivo tiene que ser .stl")
    try:
        token = editor_mod.create_session(EDITOR_ROOT, path)
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc
    return editor_frame(token)


def shutdown():
    """Apaga el servidor y cierra el proceso lanzador."""
    def _stop() -> None:
        time.sleep(0.4)
        os._exit(0)

    threading.Thread(target=_stop, daemon=True).start()
    return "Cerrando MeshBaker. Puedes cerrar esta pestaña."


with gr.Blocks(title="MeshBaker") as demo:
    with gr.Row():
        with gr.Column(scale=9):
            gr.Markdown("# MeshBaker\n*Piezas mecánicas, relieves, figuras, creación por prompt y editor.*")
        with gr.Column(scale=1, min_width=170):
            stop_button = gr.Button("Detener y cerrar", variant="stop")
            stop_status = gr.Markdown()

    last_stl = gr.State(None)

    with gr.Tabs():
        with gr.Tab("Piezas mecánicas"):
            gr.Markdown(
                "Medidas + taladros → STL. Las placas y cajas con taladros se "
                "generan de forma **determinista**, sin LLM. La foto solo rellena "
                "el formulario."
            )
            with gr.Row():
                with gr.Column(scale=4):
                    with gr.Accordion("1. Referencia (opcional)", open=True):
                        image = gr.Image(type="filepath", label="Imagen de referencia")
                        brief = gr.Textbox(
                            label="Qué es y qué medidas tiene",
                            lines=3,
                            placeholder="Soporte de pared 80x40x15 mm, dos tornillos M4...",
                        )
                        prefill_button = gr.Button("Rellenar formulario desde la imagen")
                        prefill_status = gr.Markdown()

                    gr.Markdown("### 2. Medidas (mm)")
                    with gr.Row():
                        name = gr.Textbox(label="Nombre", value="Pieza", scale=2)
                        x = gr.Number(label="X", value=100, minimum=0.1)
                        y = gr.Number(label="Y", value=60, minimum=0.1)
                        z = gr.Number(label="Z", value=8, minimum=0.1)
                    with gr.Row():
                        shape = gr.Radio(
                            ["Maciza", "Hueca (abierta por arriba)"],
                            value="Maciza",
                            label="Tipo",
                            scale=2,
                        )
                        wall = gr.Number(
                            label="Pared (mm)",
                            value=2.0,
                            minimum=0.1,
                            info="Grosor de pared cuando el tipo es Hueca.",
                        )

                    gr.Markdown(
                        "### 3. Taladros\n"
                        "Posiciones medidas desde la esquina mínima. Marca "
                        "**Pasante** si el taladro atraviesa la pieza; si no, "
                        "indica el **Fondo** desde la cara superior. Deja vacías "
                        "las filas que no uses."
                    )
                    holes = gr.Dataframe(
                        headers=HOLE_COLUMNS,
                        datatype=["number", "number", "number", "bool", "number"],
                        value=EMPTY_HOLES,
                        interactive=True,
                        type="pandas",
                        label="X, Y, diámetro, si atraviesa y fondo del agujero",
                    )

                    profile = gr.Dropdown(
                        PROFILES, value=CONFIG.default_profile, label="Perfil"
                    )
                    run_button = gr.Button("Generar STL", variant="primary")
                    status = gr.Markdown()

                with gr.Column(scale=5):
                    model = gr.Model3D(
                        label="Visor 3D", clear_color=(0.09, 0.09, 0.11, 1.0)
                    )
                    preview = gr.Image(label="Preview", interactive=False)
                    files = gr.File(label="Descargas", file_count="multiple")
                    with gr.Accordion("Código generado", open=False):
                        code = gr.Code(language="python", label="script.py")
                    with gr.Accordion("Especificación", open=False):
                        spec = gr.Code(language="json", label="spec.json")
                    with gr.Accordion("Informe de malla", open=False):
                        report = gr.Code(language="json", label="report.json")

        with gr.Tab("Figuras y relieves"):
            gr.Markdown(
                "Convierte una foto en un **relieve o litofanía** imprimible: "
                "las zonas claras quedan más altas y las oscuras más bajas. "
                "También sirve como base para siluetas y placas decorativas."
            )
            with gr.Row():
                with gr.Column(scale=4):
                    relief_image = gr.Image(type="filepath", label="Foto")
                    relief_width = gr.Number(
                        label="Ancho (mm)", value=120, minimum=5
                    )
                    relief_base = gr.Number(
                        label="Base (mm)", value=2.0, minimum=0.4
                    )
                    relief_height = gr.Number(
                        label="Altura del relieve (mm)", value=4.0, minimum=0.4
                    )
                    relief_invert = gr.Checkbox(
                        label="Invertir claros y oscuros", value=False
                    )
                    relief_button = gr.Button("Generar relieve", variant="primary")
                    relief_status = gr.Markdown()

                with gr.Column(scale=5):
                    relief_model = gr.Model3D(
                        label="Visor 3D", clear_color=(0.09, 0.09, 0.11, 1.0)
                    )
                    relief_preview = gr.Image(label="Preview", interactive=False)
                    relief_files = gr.File(label="Descargas", file_count="multiple")
                    with gr.Accordion("Código generado", open=False):
                        relief_code = gr.Code(language="python", label="script.py")
                    with gr.Accordion("Especificación", open=False):
                        relief_spec = gr.Code(language="json", label="spec.json")
                    with gr.Accordion("Informe de malla", open=False):
                        relief_report = gr.Code(language="json", label="report.json")

            with gr.Accordion(
                "Figura 3D desde foto (TripoSR · 1-3 min · CPU)", open=False
            ):
                gr.Markdown(
                    "Reconstruye una figura desde una sola foto. La cara oculta "
                    "es inventada: vale para decoración, no para piezas que "
                    "tengan que encajar. La primera vez descarga ~1,5 GB."
                )
                with gr.Row():
                    figure_image = gr.Image(type="filepath", label="Foto")
                    with gr.Column():
                        figure_height = gr.Number(
                            label="Tamaño máximo (mm)",
                            value=80,
                            minimum=5,
                            info="La dimensión mayor de la figura.",
                        )
                        figure_remove_bg = gr.Checkbox(
                            label="Quitar el fondo", value=True
                        )
                        figure_resolution = gr.Slider(
                            128, 320, value=256, step=32, label="Resolución de malla"
                        )
                        figure_button = gr.Button(
                            "Generar figura 3D", variant="primary"
                        )
                figure_status = gr.Markdown()
                with gr.Row():
                    figure_model = gr.Model3D(
                        label="Visor 3D", clear_color=(0.09, 0.09, 0.11, 1.0)
                    )
                    figure_preview = gr.Image(label="Preview", interactive=False)
                figure_files = gr.File(label="Descargas", file_count="multiple")
                with gr.Accordion("Código generado", open=False):
                    figure_code = gr.Code(language="python", label="script.py")
                with gr.Accordion("Especificación", open=False):
                    figure_spec = gr.Code(language="json", label="spec.json")
                with gr.Accordion("Informe de malla", open=False):
                    figure_report = gr.Code(language="json", label="report.json")

        with gr.Tab("Crear con IA"):
            gr.Markdown(
                "Describe la pieza y el **agente** la construye: interpreta la "
                "petición, escribe el script de Blender, lo ejecuta y **mira el "
                "render** para corregirse en la siguiente ronda. Si detecta "
                "cotas exactas y geometría simple (caja, taladros, ventanas "
                "en una cara y esquinas redondeadas), usa el constructor "
                "determinista."
            )
            with gr.Row():
                with gr.Column(scale=4):
                    create_prompt = gr.Textbox(
                        label="Qué quieres crear",
                        lines=6,
                        placeholder=(
                            "Soporte de pared para el mando de la PS5, 85x50 mm, "
                            "dos tornillos M4 arriba y el mando encajado en "
                            "diagonal."
                        ),
                    )
                    gr.Examples(
                        examples=[
                            [
                                "Soporte de pared para el mando de la PS5, "
                                "85x50 mm, dos tornillos M4 arriba y el mando "
                                "encajado en diagonal."
                            ],
                            [
                                "Caja organizadora de 120x80x40 mm con pared de "
                                "2 mm, abierta por arriba y dos divisiones "
                                "internas."
                            ],
                            [
                                "Llavero con forma de cabeza de gato, 40 mm de "
                                "alto, con un agujero de 4 mm para la anilla."
                            ],
                            [
                                "Dragón pequeño sentado, 90 mm de alto, estilo "
                                "juguete, sin piezas sueltas."
                            ],
                        ],
                        inputs=create_prompt,
                        label="Ejemplos",
                    )
                    create_rounds = gr.Slider(
                        1,
                        4,
                        value=3,
                        step=1,
                        label="Rondas de autocorrección",
                        info="Cada ronda ejecuta Blender y revisa el render.",
                    )
                    create_profile = gr.Dropdown(
                        PROFILES, value=CONFIG.default_profile, label="Perfil"
                    )
                    create_button = gr.Button("Crear pieza", variant="primary")
                    create_status = gr.Markdown()

                with gr.Column(scale=5):
                    create_model = gr.Model3D(
                        label="Visor 3D", clear_color=(0.09, 0.09, 0.11, 1.0)
                    )
                    create_preview = gr.Image(label="Preview", interactive=False)
                    create_files = gr.File(label="Descargas", file_count="multiple")
                    with gr.Accordion("Código generado", open=False):
                        create_code = gr.Code(language="python", label="script.py")
                    with gr.Accordion("Especificación", open=False):
                        create_spec = gr.Code(language="json", label="spec.json")
                    with gr.Accordion("Informe de malla", open=False):
                        create_report = gr.Code(language="json", label="report.json")

        with gr.Tab("Editor 3D"):
            gr.Markdown(
                "Carga un STL y retoca la superficie con el pincel: **Tirar** "
                "saca material, **Empujar** lo mete. Al guardar, Blender valida "
                "la malla y exporta el STL definitivo."
            )
            with gr.Row():
                editor_file = gr.File(
                    label="Archivo STL", file_types=[".stl"], type="filepath"
                )
                editor_last = gr.Button("Editar el último STL generado")
            editor_html = gr.HTML(
                "<div style='height:680px;display:flex;align-items:center;"
                "justify-content:center;color:#9a9aae;border:1px dashed #3a3a4d;"
                "border-radius:12px'>Sube un STL, o genera una pieza y pulsa "
                "«Editar el último STL generado».</div>"
            )
            editor_file.upload(
                open_editor, inputs=[editor_file, last_stl], outputs=editor_html
            )
            editor_last.click(
                open_editor, inputs=[editor_file, last_stl], outputs=editor_html
            )

    prefill_button.click(
        prefill,
        inputs=[image, brief, profile],
        outputs=[name, x, y, z, shape, wall, holes, prefill_status],
    )
    run_button.click(
        generate,
        inputs=[name, x, y, z, shape, wall, holes, profile],
        outputs=[model, preview, code, spec, report, files, status, last_stl],
    )
    relief_button.click(
        generate_relief,
        inputs=[relief_image, relief_width, relief_base, relief_height, relief_invert],
        outputs=[
            relief_model,
            relief_preview,
            relief_code,
            relief_spec,
            relief_report,
            relief_files,
            relief_status,
            last_stl,
        ],
    )
    figure_button.click(
        generate_figure,
        inputs=[figure_image, figure_height, figure_remove_bg, figure_resolution],
        outputs=[
            figure_model,
            figure_preview,
            figure_code,
            figure_spec,
            figure_report,
            figure_files,
            figure_status,
            last_stl,
        ],
    )
    create_button.click(
        create_with_ai,
        inputs=[create_prompt, create_rounds, create_profile],
        outputs=[
            create_model,
            create_preview,
            create_code,
            create_spec,
            create_report,
            create_files,
            create_status,
            last_stl,
        ],
    )
    stop_button.click(shutdown, outputs=stop_status)


# queue() recrea la app: hay que llamarlo antes de montar estaticos y rutas.
demo.queue()

STATIC_DIR = Path(__file__).parent / "static"
demo.app.mount(
    "/meshbaker-static", StaticFiles(directory=str(STATIC_DIR)), name="meshbaker-static"
)
BLENDER = find_blender(CONFIG.blender.executable)
ALLOWED_FILES = {"piece.stl", "preview.png", "edited.stl", "spec.json", "report.json"}


@demo.app.get("/meshbaker/editor/{token}/input.stl")
def _editor_input(token: str):
    try:
        session = editor_mod.session_dir(EDITOR_ROOT, token)
    except ValueError:
        return JSONResponse({"error": "sesion invalida"}, status_code=404)
    return FileResponse(session / "input.stl", media_type="model/stl")


@demo.app.get("/meshbaker/editor/{token}/{name}")
def _editor_file(token: str, name: str):
    if name not in ALLOWED_FILES:
        return JSONResponse({"error": "no permitido"}, status_code=404)
    try:
        session = editor_mod.session_dir(EDITOR_ROOT, token)
    except ValueError:
        return JSONResponse({"error": "sesion invalida"}, status_code=404)
    path = session / name
    if not path.exists():
        return JSONResponse({"error": "no existe"}, status_code=404)
    media = {
        "stl": "model/stl",
        "png": "image/png",
        "json": "application/json",
    }.get(path.suffix.lstrip("."), "application/octet-stream")
    return FileResponse(path, media_type=media)


@demo.app.post("/meshbaker/editor/{token}/plan")
async def _editor_plan(token: str, request: Request):
    try:
        editor_mod.session_dir(EDITOR_ROOT, token)
    except ValueError:
        return JSONResponse({"ok": False, "error": "sesion invalida"}, status_code=404)

    payload = await request.json()
    prompt = str(payload.get("prompt") or "")[:500].strip()
    size_mm = payload.get("size_mm") or [100.0, 100.0, 100.0]
    if not prompt:
        return JSONResponse(
            {"ok": False, "error": "Escribe la modificacion"}, status_code=400
        )

    def _plan() -> dict:
        return Pipeline(CONFIG).plan_edit(prompt, size_mm)

    try:
        plan = await run_in_threadpool(_plan)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, **plan})


@demo.app.post("/meshbaker/editor/{token}/save")
async def _editor_save(token: str, request: Request):
    body = await request.body()
    try:
        result = await run_in_threadpool(
            editor_mod.validate,
            EDITOR_ROOT,
            token,
            body,
            BLENDER,
            CONFIG.blender.timeout_s,
            CONFIG.blender.preview_resolution,
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "errors": [str(exc)]}, status_code=404)
    return JSONResponse(result)


def launch(port: int = 7860, open_browser: bool = True) -> None:
    """Arranca el panel y lo mantiene vivo hasta que se pare desde la UI o Ctrl+C."""
    demo.launch(
        server_name="127.0.0.1",
        server_port=port,
        show_error=True,
        prevent_thread_lock=True,
        _app=demo.app,
    )
    url = f"http://127.0.0.1:{port}/"
    if open_browser:
        webbrowser.open(url)
    print(f"MeshBaker en {url}")
    print("Detenlo desde el panel o con Ctrl+C.")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nCerrando...")
