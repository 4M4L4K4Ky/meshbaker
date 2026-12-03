"""Interfaz de linea de comandos."""

from __future__ import annotations

import argparse
import json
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


def cmd_generate(args: argparse.Namespace) -> int:
    config = load_config(args.config)
    pipeline = Pipeline(config, args.profile, progress=lambda msg: print(msg, flush=True))
    result = pipeline.generate(args.image, args.prompt, out_dir=args.out,
                               render_preview=not args.no_preview)
    print()
    print(f"Trabajo: {result.job_dir}")
    print(f"Intentos: {result.attempts}")
    if result.ok:
        print(f"STL:     {result.stl}")
        print(f"Preview: {result.preview}")
        print(f"Script:  {result.script_path}")
        print(f"Spec:    {result.spec_path}")
        return 0
    print("Fallo la generacion.", file=sys.stderr)
    print(result.error, file=sys.stderr)
    return 1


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
