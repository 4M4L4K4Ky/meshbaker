"""Saneado AST del codigo generado por el LLM.

Blender ejecuta Python con los permisos del usuario. Antes de lanzarlo se
rechaza cualquier import o llamada que permita salir del sandbox logico.
"""

from __future__ import annotations

import ast

ALLOWED_IMPORTS = {
    "bpy",
    "bmesh",
    "math",
    "mathutils",
    "random",
    "statistics",
    "itertools",
    "functools",
    "collections",
    "dataclasses",
    "typing",
}

FORBIDDEN_NAMES = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "input",
    "breakpoint",
    "globals",
    "locals",
    "vars",
    "getattr",
    "setattr",
    "delattr",
    "memoryview",
}

FORBIDDEN_ATTRS = {
    "system",
    "popen",
    "spawn",
    "spawnl",
    "spawnv",
    "fork",
    "kill",
    "remove",
    "unlink",
    "rmdir",
    "rmtree",
    "urlopen",
    "socket",
    "connect",
    "write_text",
    "write_bytes",
}


class SecurityError(ValueError):
    """El script generado contiene construcciones no permitidas."""

    def __init__(self, findings: list[str]):
        self.findings = findings
        super().__init__("Script rechazado:\n- " + "\n- ".join(findings))


def _root_module(name: str) -> str:
    return name.split(".", 1)[0]


def audit_script(source: str) -> list[str]:
    """Devuelve la lista de problemas encontrados (vacia = seguro)."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [f"SyntaxError linea {exc.lineno}: {exc.msg}"]

    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _root_module(alias.name) not in ALLOWED_IMPORTS:
                    findings.append(f"import no permitido: {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                findings.append("imports relativos no permitidos")
            elif _root_module(module) not in ALLOWED_IMPORTS:
                findings.append(f"from-import no permitido: {module}")
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in FORBIDDEN_NAMES:
                findings.append(f"llamada no permitida: {func.id}()")
            elif isinstance(func, ast.Attribute) and func.attr in FORBIDDEN_ATTRS:
                findings.append(f"metodo no permitido: .{func.attr}()")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__"):
                findings.append(f"atributo dunder no permitido: {node.attr}")
        elif isinstance(node, ast.Name) and node.id == "__builtins__":
            findings.append("acceso a __builtins__ no permitido")

    return findings


def assert_safe(source: str) -> None:
    findings = audit_script(source)
    if findings:
        raise SecurityError(findings)
