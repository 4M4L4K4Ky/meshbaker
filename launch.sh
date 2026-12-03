#!/usr/bin/env bash
# Lanza el panel de MeshBaker y lo abre en el navegador.
# Detenlo con el boton "Detener y cerrar" o con Ctrl+C.
set -euo pipefail

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
cd "$(dirname "$(readlink -f "$0")")"

exec uv run meshbaker ui "$@"
