@echo off
rem Lanza el panel de MeshBaker en Windows.
cd /d "%~dp0"
uv run meshbaker ui %*
