#!/usr/bin/env python3
"""Interfaz web (Gradio) de MeshBaker."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import gradio as gr

sys.path.insert(0, str(Path(__file__).parent / "src"))

from meshbaker.config import load_config  # noqa: E402
from meshbaker.pipeline import Pipeline  # noqa: E402

CONFIG = load_config()
PROFILES = list(CONFIG.profiles)


def generate(image_path, prompt, profile_name, progress=gr.Progress()):
    if not image_path:
        raise gr.Error("Sube una imagen de referencia.")
    if not prompt or not prompt.strip():
        raise gr.Error("Escribe las medidas y directrices.")

    def on_progress(message: str) -> None:
        progress(0.5, desc=message)

    pipeline = Pipeline(CONFIG, profile_name, progress=on_progress)
    try:
        result = pipeline.generate(image_path, prompt)
    except Exception as exc:  # noqa: BLE001
        raise gr.Error(str(exc)) from exc

    spec = json.dumps(result.spec, ensure_ascii=False, indent=2) if result.spec else ""
    report = json.dumps(result.report, ensure_ascii=False, indent=2) if result.report else ""
    code = result.script_path.read_text(encoding="utf-8") if result.script_path.exists() else ""
    report_path = result.job_dir / "report.json"
    files = [p for p in (result.stl, result.script_path, result.spec_path,
                         report_path if report_path.exists() else None) if p]

    if not result.ok:
        raise gr.Error(f"No se pudo generar el STL tras {result.attempts} intentos.\n{result.error}")

    return (
        str(result.stl),
        str(result.preview) if result.preview else None,
        code,
        spec,
        report,
        [str(path) for path in files],
    )


with gr.Blocks(title="MeshBaker") as demo:
    gr.Markdown(
        "# MeshBaker\n"
        "Foto + prompt → STL imprimible. La pieza se genera como código `bpy`, "
        "se ejecuta en Blender headless y se valida antes de exportar."
    )
    with gr.Row():
        with gr.Column(scale=4):
            image = gr.Image(type="filepath", label="Imagen de referencia")
            prompt = gr.Textbox(
                label="Medidas y directrices",
                lines=5,
                placeholder="Soporte de pared 80x40x15 mm, dos tornillos M4, pared 3 mm...",
            )
            profile = gr.Dropdown(PROFILES, value=CONFIG.default_profile, label="Perfil")
            run_button = gr.Button("Generar STL", variant="primary")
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

    run_button.click(
        generate,
        inputs=[image, prompt, profile],
        outputs=[model, preview, code, spec, report, files],
    )

if __name__ == "__main__":
    demo.queue().launch(server_name="127.0.0.1", server_port=7860, show_error=True)
