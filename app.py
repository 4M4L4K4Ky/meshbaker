#!/usr/bin/env python3
"""Lanzador de la interfaz web de MeshBaker.

Equivale a `meshbaker ui`: arranca el panel, abre el navegador y se queda
vivo hasta que pulses "Detener y cerrar" o Ctrl+C.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from meshbaker.ui import launch  # noqa: E402

if __name__ == "__main__":
    launch()
