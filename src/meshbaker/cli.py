"""Interfaz de linea de comandos."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from pathlib import Path

from . import __version__
from .blender_runner import blender_version, find_blender
from .config import load_config
from .pipeline import Pipeline


def _check_ollama(profile) -> list[str]:
    if not profile.is_local_ollama:
        return []
    base = profile.base_url.removesuffix("/v1").rstrip("/")
    try:
        with urllib.request.urlopen(f"{base}/api/tags", timeout=10) as response:
            tags = json.loads(response.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return [f"Ollama no responde en {base}: {exc}"]

    names = {model.get("name", "") for model in tags.get("models", [])}
    problems = []
    for role, model in (("vision", profile.vision_model), ("codigo", profile.code_model)):
        if model in names or any(name.startswith(model + ":") for name in names):
            print(f"  [ok] modelo {role}: {model}")
        else:
            problems.append(f"Falta el modelo {role}: ollama pull {model}")
    return problems


def cmd_doctor(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    profile = config.profile(args.profile)
    print(f"MeshBaker {__version__}")
    print(f"Perfil: {args.profile or config.default_profile}")
    print(f"  endpoint: {profile.base_url}")
    print(f"  vision:   {profile.vision_model} (ctx {profile.vision_num_ctx})")
    print(f"  codigo:   {profile.code_model} (ctx {profile.code_num_ctx})")

    problems: list[str] = []
    try:
        blender = find_blender(config.blender.executable)
        print(f"Blender: {' '.join(blender)}")
        print(f"  version: {blender_version(blender)}")
    except Exception as exc:  # noqa: BLE001
        problems.append(str(exc))

    problems.extend(_check_ollama(profile))

    if problems:
        print("\nProblemas:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("\nTodo listo.")
    return 0


def _print_result(result) -> int:
    print()
    print(f"Trabajo: {result.job_dir}")
    print(f"Intentos: {result.attempts}")
    if result.ok:
        labels = {
            "parametric": "parametrico (sin LLM)",
            "relief": "relieve (sin LLM)",
            "figure": "figura 3D (TripoSR)",
            "llm": "codegen LLM",
        }
        print(f"Modo:    {labels.get(result.mode, result.mode)}")
        print(f"STL:     {result.stl}")
        print(f"Preview: {result.preview}")
        print(f"Script:  {result.script_path}")
        print(f"Spec:    {result.spec_path}")
        return 0
    print("Fallo la generacion.", file=sys.stderr)
    print(result.error, file=sys.stderr)
    return 1


def cmd_generate(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    pipeline = Pipeline(config, args.profile, progress=lambda msg: print(msg, flush=True))
    result = pipeline.generate(args.image, args.prompt, out_dir=args.out,
                               render_preview=not args.no_preview)
    return _print_result(result)


def cmd_build(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    pipeline = Pipeline(config, args.profile, progress=lambda msg: print(msg, flush=True))
    result = pipeline.generate_from_spec(
        spec,
        brief=args.prompt,
        out_dir=args.out,
        render_preview=not args.no_preview,
        deterministic=not args.llm,
    )
    return _print_result(result)


def cmd_relief(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    pipeline = Pipeline(config, args.profile, progress=lambda msg: print(msg, flush=True))
    result = pipeline.generate_relief(
        args.image,
        args.width,
        base_mm=args.base,
        relief_mm=args.relief,
        invert=args.invert,
        out_dir=args.out,
        render_preview=not args.no_preview,
    )
    return _print_result(result)


def cmd_figure(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    pipeline = Pipeline(config, args.profile, progress=lambda msg: print(msg, flush=True))
    result = pipeline.generate_figure(
        args.image,
        height_mm=args.size,
        remove_bg=not args.no_remove_bg,
        resolution=args.resolution,
        out_dir=args.out,
        render_preview=not args.no_preview,
    )
    return _print_result(result)


def cmd_ui(args: argparse.Namespace) -> int:
    if args.config:
        os.environ["MESHBAKER_CONFIG"] = str(Path(args.config).expanduser())
    from .ui import launch

    try:
        launch(port=args.port, open_browser=not args.no_browser)
    except OSError as exc:
        print(
            f"No se pudo abrir el panel en el puerto {args.port}: {exc}\n"
            f"Prueba con: meshbaker ui --port {args.port + 1}",
            file=sys.stderr,
        )
        return 1
    return 0


def cmd_install_desktop(args: argparse.Namespace) -> int:
    repo = Path(__file__).resolve().parents[2]
    launcher = repo / "launch.sh"
    icon = repo / "docs" / "icon.png"
    target = Path.home() / ".local" / "share" / "applications" / "meshbaker.desktop"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=MeshBaker\n"
        "Comment=Generador de STL desde formulario y foto\n"
        f"Exec={launcher}\n"
        f"Path={repo}\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Graphics;3DGraphics;\n",
        encoding="utf-8",
    )
    target.chmod(0o755)
    print(f"Acceso creado: {target}")
    print("Busca MeshBaker en el menu de aplicaciones.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="meshbaker",
        description="Foto + prompt -> STL imprimible con Blender.",
    )
    parser.add_argument("--version", action="version", version=f"meshbaker {__version__}")
    parser.add_argument("--config", help="ruta a config.yaml")
    parser.add_argument("--profile", help="perfil de config.yaml")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="comprueba Blender, Ollama y modelos")
    doctor.set_defaults(func=cmd_doctor)

    generate = sub.add_parser("generate", help="genera un STL")
    generate.add_argument("-i", "--image", required=True, type=Path)
    generate.add_argument("-p", "--prompt", required=True)
    generate.add_argument("-o", "--out", type=Path, help="directorio de salida")
    generate.add_argument("--no-preview", action="store_true", help="omite el render")
    generate.set_defaults(func=cmd_generate)

    build = sub.add_parser("build", help="genera un STL desde una spec.json")
    build.add_argument("-s", "--spec", required=True, type=Path)
    build.add_argument("-p", "--prompt", help="texto extra para el codegen")
    build.add_argument("-o", "--out", type=Path, help="directorio de salida")
    build.add_argument("--no-preview", action="store_true", help="omite el render")
    build.add_argument(
        "--llm", action="store_true", help="usa codegen aunque la pieza sea parametrica"
    )
    build.set_defaults(func=cmd_build)

    relief = sub.add_parser("relief", help="genera un relieve o litofania desde una foto")
    relief.add_argument("-i", "--image", required=True, type=Path)
    relief.add_argument("-w", "--width", type=float, default=120.0, help="ancho en mm")
    relief.add_argument("--base", type=float, default=2.0, help="base en mm")
    relief.add_argument("--relief", type=float, default=3.0, help="altura del relieve en mm")
    relief.add_argument("--invert", action="store_true", help="invierte claros y oscuros")
    relief.add_argument("-o", "--out", type=Path, help="directorio de salida")
    relief.add_argument("--no-preview", action="store_true", help="omite el render")
    relief.set_defaults(func=cmd_relief)

    figure = sub.add_parser(
        "figure", help="reconstruye una figura 3D desde una foto (TripoSR)"
    )
    figure.add_argument("-i", "--image", required=True, type=Path)
    figure.add_argument(
        "-s", "--size", type=float, default=80.0, help="tamano maximo en mm"
    )
    figure.add_argument(
        "--resolution", type=int, default=256, help="resolucion de la malla"
    )
    figure.add_argument(
        "--no-remove-bg", action="store_true", help="no quita el fondo de la foto"
    )
    figure.add_argument("-o", "--out", type=Path, help="directorio de salida")
    figure.add_argument("--no-preview", action="store_true", help="omite el render")
    figure.set_defaults(func=cmd_figure)

    ui = sub.add_parser("ui", help="abre el panel en el navegador")
    ui.add_argument("--port", type=int, default=7860, help="puerto local (7860)")
    ui.add_argument("--no-browser", action="store_true", help="no abre el navegador")
    ui.set_defaults(func=cmd_ui)

    desktop = sub.add_parser(
        "install-desktop", help="crea el acceso del menu de aplicaciones (Linux)"
    )
    desktop.set_defaults(func=cmd_install_desktop)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\nCancelado.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"Error: {exc}", file=sys.stderr)
        return 1
