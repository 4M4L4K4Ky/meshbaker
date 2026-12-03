"""Deteccion de Blender y ejecucion headless con validacion inyectada."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

TEMPLATES = Path(__file__).parent / "templates"
FOOTER = TEMPLATES / "validator_footer.py"

WINDOWS_GLOBS = (
    r"C:\Program Files\Blender Foundation\Blender *\blender.exe",
    r"C:\Program Files (x86)\Blender Foundation\Blender *\blender.exe",
)

LINUX_CANDIDATES = (
    "/usr/bin/blender",
    "/usr/local/bin/blender",
    "/snap/bin/blender",
    "/opt/blender/blender",
    "/var/lib/flatpak/exports/bin/org.blender.Blender",
)


@dataclass
class BlenderResult:
    returncode: int
    stdout: str
    stderr: str
    script_path: Path
    report: dict | None = None
    stl: Path | None = None
    preview: Path | None = None
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return (
            self.returncode == 0
            and self.report is not None
            and self.report.get("status") == "ok"
            and self.stl is not None
        )

    @property
    def feedback(self) -> str:
        """Texto que se devuelve al LLM para el bucle de correccion."""
        chunks = []
        if self.timed_out:
            chunks.append("Blender agoto el tiempo limite. Simplifica la geometria.")
        if self.report and self.report.get("errors"):
            chunks.append("Errores de validacion:\n- " + "\n- ".join(self.report["errors"]))
        if self.stderr.strip():
            chunks.append("stderr:\n" + self.stderr.strip()[-4000:])
        if not chunks:
            chunks.append("Blender termino con codigo %s sin diagnostico." % self.returncode)
        return "\n\n".join(chunks)


def _flatpak_blender() -> list[str] | None:
    if not shutil.which("flatpak"):
        return None
    try:
        result = subprocess.run(
            ["flatpak", "info", "org.blender.Blender"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode == 0:
        return ["flatpak", "run", "org.blender.Blender"]
    return None


def find_blender(explicit: str = "") -> list[str]:
    """Devuelve el comando para lanzar Blender."""
    candidate = explicit or os.getenv("BLENDER_EXECUTABLE", "")
    if candidate:
        path = Path(candidate).expanduser()
        if path.exists():
            return [str(path)]
        raise FileNotFoundError(f"BLENDER_EXECUTABLE no existe: {candidate}")

    found = shutil.which("blender")
    if found:
        return [found]

    for path in LINUX_CANDIDATES:
        if Path(path).exists():
            return [path]

    if sys.platform.startswith("win"):
        import glob

        for pattern in WINDOWS_GLOBS:
            matches = sorted(glob.glob(pattern), reverse=True)
            if matches:
                return [matches[0]]

    flatpak = _flatpak_blender()
    if flatpak:
        return flatpak

    raise FileNotFoundError(
        "No se encontro Blender. Instala Blender 4.2+ o define BLENDER_EXECUTABLE."
    )


def blender_version(command: list[str]) -> str:
    result = subprocess.run(
        command + ["--version"], capture_output=True, text=True, timeout=30
    )
    first = (result.stdout or result.stderr).strip().splitlines()
    return first[0] if first else "desconocida"


def run_script(
    source: str,
    workdir: Path,
    blender: list[str],
    timeout_s: int = 120,
    render_preview: bool = True,
    resolution: tuple[int, int] = (800, 600),
) -> BlenderResult:
    """Ejecuta el script + validador en Blender headless."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    run_dir = workdir / ".work"
    run_dir.mkdir(parents=True, exist_ok=True)
    script_path = run_dir / "run.py"
    script_path.write_text(source.rstrip() + "\n\n" + FOOTER.read_text(encoding="utf-8"),
                           encoding="utf-8")

    env = os.environ.copy()
    env["MESHBAKER_OUT_DIR"] = str(workdir)
    env["MESHBAKER_RENDER"] = "1" if render_preview else "0"
    env["MESHBAKER_RES_X"] = str(resolution[0])
    env["MESHBAKER_RES_Y"] = str(resolution[1])

    command = blender + ["-b", "--factory-startup", "--python", str(script_path)]
    timed_out = False
    try:
        proc = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_s,
            env=env,
            cwd=str(workdir),
        )
        returncode, stdout, stderr = proc.returncode, proc.stdout, proc.stderr
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        returncode = -1
        stdout = exc.stdout or ""
        stderr = (exc.stderr or "") + "\nTimeout tras %ss" % timeout_s
        if isinstance(stdout, bytes):
            stdout = stdout.decode("utf-8", "replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode("utf-8", "replace")

    report_path = workdir / "report.json"
    report = None
    if report_path.exists():
        try:
            report = json.loads(report_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            report = None

    stl_path = workdir / "piece.stl"
    preview_path = workdir / "preview.png"
    return BlenderResult(
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
        script_path=script_path,
        report=report,
        stl=stl_path if stl_path.exists() else None,
        preview=preview_path if preview_path.exists() else None,
        timed_out=timed_out,
    )
