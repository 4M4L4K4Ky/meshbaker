#!/usr/bin/env python3
"""Interfaz web (Gradio) de MeshBaker.

Dos caminos:
- Formulario: medidas + taladros -> geometria determinista, sin LLM.
- Foto: la vision rellena el formulario y el usuario lo revisa.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import gradio as gr
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent / "src"))

from meshbaker.config import load_config  # noqa: E402
from meshbaker.pipeline import Pipeline  # noqa: E402
from meshbaker.spec import build_spec  # noqa: E402

CONFIG = load_config()
PROFILES = list(CONFIG.profiles)
MAX_HOLES = 6
HOLE_COLUMNS = ["X (mm)", "Y (mm)", "Ø (mm)", "Pasante"]
EMPTY_HOLES = pd.DataFrame(
    [[None, None, None, True] for _ in range(MAX_HOLES)], columns=HOLE_COLUMNS
)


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
        holes.append({"x": x, "y": y, "diameter": diameter})
    return holes


def _holes_to_table(holes: list[list]) -> pd.DataFrame:
    rows = [list(row) for row in holes[:MAX_HOLES]]
    rows += [[None, None, None, True] for _ in range(MAX_HOLES - len(rows))]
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

    dims = spec.get("dimensions_mm") or {}
    holes = []
    for feature in spec.get("features") or []:
        if feature.get("type") != "hole":
            continue
        position = feature.get("position_mm") or [0, 0, 0]
        diameter = (feature.get("size_mm") or {}).get("diameter")
        if diameter is None:
            continue
        holes.append([position[0], position[1], diameter, True])

    return (
        spec.get("object_name", "Pieza"),
        dims.get("x"),
        dims.get("y"),
        dims.get("z"),
        spec.get("wall_thickness_mm"),
        _holes_to_table(holes),
        _spec_summary(spec),
    )


def generate(name, x, y, z, wall, table, profile_name, progress=gr.Progress()):
    try:
        spec = build_spec(
            name, x, y, z, holes=_holes_from_table(table), wall_thickness=wall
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

    report = json.dumps(result.report, ensure_ascii=False, indent=2) if result.report else ""
    code = result.script_path.read_text(encoding="utf-8") if result.script_path.exists() else ""
    files = [p for p in (result.stl, result.script_path, result.spec_path) if p]
    mode = "paramétrica (sin LLM)" if result.parametric else "codegen LLM"
    status = (
        f"Listo en {result.attempts} intento(s) · geometría {mode} · "
        f"volumen {result.report.get('volume_mm3', '?')} mm³"
    )
    return (
        str(result.stl),
        str(result.preview) if result.preview else None,
        code,
        json.dumps(spec, ensure_ascii=False, indent=2),
        report,
        [str(path) for path in files],
        status,
    )


with gr.Blocks(title="MeshBaker") as demo:
    gr.Markdown(
        "# MeshBaker\n"
        "Medidas + taladros → STL imprimible. Las piezas de placa con taladros "
        "se generan de forma **determinista**, sin LLM. La foto solo sirve para "
        "rellenar el formulario."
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
                wall = gr.Number(label="Pared", value=None, minimum=0.1)

            gr.Markdown(
                "### 3. Taladros pasantes\n"
                "Posiciones medidas desde la esquina mínima. Deja vacías las filas "
                "que no uses."
            )
            holes = gr.Dataframe(
                headers=HOLE_COLUMNS,
                datatype=["number", "number", "number", "bool"],
                value=EMPTY_HOLES,
                interactive=True,
                type="pandas",
                label="X, Y, diámetro y si atraviesa la pieza",
            )

            profile = gr.Dropdown(PROFILES, value=CONFIG.default_profile, label="Perfil")
            run_button = gr.Button("Generar STL", variant="primary")
            status = gr.Markdown()

        with gr.Column(scale=5):
            model = gr.Model3D(label="Visor 3D", clear_color=(0.09, 0.09, 0.11, 1.0))
            preview = gr.Image(label="Preview", interactive=False)
            files = gr.File(label="Descargas", file_count="multiple")
            with gr.Accordion("Código generado", open=False):
                code = gr.Code(language="python", label="script.py")
            with gr.Accordion("Especificación", open=False):
                spec = gr.Code(language="json", label="spec.json")
            with gr.Accordion("Informe de malla", open=False):
                report = gr.Code(language="json", label="report.json")

    prefill_button.click(
        prefill,
        inputs=[image, brief, profile],
        outputs=[name, x, y, z, wall, holes, prefill_status],
    )
    run_button.click(
        generate,
        inputs=[name, x, y, z, wall, holes, profile],
        outputs=[model, preview, code, spec, report, files, status],
    )

if __name__ == "__main__":
    demo.queue().launch(server_name="127.0.0.1", server_port=7860, show_error=True)
