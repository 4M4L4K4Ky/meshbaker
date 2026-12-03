# MeshBaker

**Foto + prompt → STL imprimible, con Blender.**

MeshBaker convierte una imagen de referencia y unas medidas en un `.stl`
manifold listo para laminar.

Hay dos caminos:

- **Formulario (recomendado).** Das medidas y taladros a mano y la geometría
  se construye con un generador determinista. Sin LLM, sin sorpresas: la misma
  spec produce siempre el mismo STL.
- **Foto.** Un VLM extrae una especificación de la imagen y un LLM escribe un
  script de `bpy`/`bmesh`. Blender lo ejecuta en headless con validación y
  bucle de autocorrección.
- **Relieve.** Una foto se convierte en un relieve o litofanía: cada píxel es
  una altura y el resultado es un sólido cerrado. Sin LLM.

En la UI la foto no genera directamente: rellena el formulario para que lo
revises antes de construir.

```
formulario ──► spec.json ──► geometría paramétrica ─────────┐
                                                           ▼
imagen + prompt ──► VLM → spec.json ──► LLM → script bpy ──► Blender headless
                                                           │
                                        valida malla ◄─────┘
                                             │
                                error/no manifold ──► reintento (máx. 3)
                                             ▼
                    piece.stl + preview.png + script.py + report.json
```

## Ejemplo

| Referencia | Resultado |
|---|---|
| ![](docs/example_input.png) | ![](docs/example_output.png) |

Placa de 100×60×8 mm con dos taladros pasantes de 6 mm en `(20, 30)` y
`(80, 30)`. Modo paramétrico: 1 intento, sin LLM, 47 548 mm³ y 0 aristas no
manifold.

## Requisitos

- Python 3.11+
- Blender 4.2+ (`bpy.ops.wm.stl_export`)
- Ollama para el modo local, o una API compatible con OpenAI para el modo cloud

## Instalación

```bash
git clone https://github.com/4M4L4K4Ky/meshbaker.git
cd meshbaker
uv sync
cp .env.example .env
```

## Modelos locales recomendados (12 GB VRAM)

| Fase | Modelo | Tamaño Q4 |
|---|---|---|
| Visión | `qwen3-vl:8b-instruct` | 6,2 GB |
| Código | `qwen3.5:9b` | 6,6 GB |

```bash
ollama pull qwen3-vl:8b-instruct
ollama pull qwen3.5:9b
```

Ollama ignora `num_ctx` en el endpoint `/v1`. Para fijar el contexto, crea
variantes con un Modelfile:

```bash
cat > /tmp/Modelfile <<'EOF'
FROM qwen3-vl:8b-instruct
PARAMETER num_ctx 16384
EOF
ollama create qwen3-vl:8b-instruct-16k -f /tmp/Modelfile

cat > /tmp/Modelfile <<'EOF'
FROM qwen3.5:9b
PARAMETER num_ctx 16384
EOF
ollama create qwen3.5:9b-16k -f /tmp/Modelfile
```

Y apunta `config.yaml` a `qwen3-vl:8b-instruct-16k` y `qwen3.5:9b-16k`.

## Uso

```bash
# Comprobar entorno, Blender y modelos
uv run meshbaker doctor

# Pieza paramétrica desde una spec.json (sin LLM)
uv run meshbaker build -s spec.json -o outputs/soporte

# Desde una foto (visión + codegen)
uv run meshbaker generate \
  -i foto.png \
  -p "soporte de pared para mando, 80x40x15 mm, dos tornillos M4" \
  -o outputs/soporte

# Relieve o litofanía desde una foto (sin LLM)
uv run meshbaker relief -i foto.png -w 120 -o outputs/relieve

# Interfaz web
uv run python app.py

# Panel con lanzador: abre el navegador y se detiene desde el propio panel
./launch.sh

# Equivalente, sin abrir navegador
uv run meshbaker ui --no-browser

# Acceso en el menu de aplicaciones (Linux)
uv run meshbaker install-desktop
```

En el panel, el botón **Detener y cerrar** apaga el servidor y termina el
proceso. En Windows el lanzador es `launch.bat` (requiere Python, `uv` y,
para el modo local, Ollama).

En la UI: rellena medidas y taladros y pulsa **Generar STL**. Si además subes
una foto, **Rellenar formulario desde la imagen** propone valores que puedes
corregir antes de generar. Los taladros se miden desde la esquina mínima de la
pieza.

Salidas por trabajo:

```
outputs/<job>/
├── piece.stl      # listo para el slicer
├── preview.png    # render Workbench
├── script.py      # código bpy editable
├── spec.json      # especificación extraída de la imagen
└── report.json    # auditoría de malla
```

## Figuras y relieves

La pestaña **Figuras y relieves** convierte una foto en un relieve o litofanía:
se reduce a 220 px de lado, cada píxel se vuelve una altura y el sólido se
cierra con base y paredes. Sale manifold, con preview y el mismo informe de
malla.

Parámetros: ancho en mm (el alto se calcula con la proporción de la foto),
grosor de base, altura del relieve e inversión de claros y oscuros.

Esto es un relieve, no una figura 3D. Para convertir la foto de un coche o una
figurita en una malla orgánica hace falta un modelo de imagen-a-3D (TripoSR,
Hunyuan3D, TRELLIS): otro pipeline, varios GB de dependencias, lento en CPU y
con malla que hay que reparar antes de imprimir. No está incluido.

## Convención de coordenadas

La pieza se coloca en el primer octante: su esquina mínima en `(0,0,0)` y
creciendo en `+X/+Y/+Z`. Las posiciones de `spec.json` se miden desde esa
esquina, así que un agujero en `[30, 20]` está a 30 mm del borde X y 20 mm del
borde Y. El validador traslada la pieza al origen si el modelo la centró.

Además, por cada agujero pasante declarado en `spec.json` se lanza un rayo
vertical por su centro: si encuentra material, el agujero no existe o está
desplazado y la pieza se devuelve al modelo con el error exacto.

## Seguridad

El script generado se analiza con `ast` antes de ejecutarse y se le prohíbe
importar `os`, `subprocess`, `socket`, `requests`, `shutil`, etc., además de
`open`, `exec`, `eval` y atributos dunder. Blender corre con
`--factory-startup`, timeout estricto y un directorio de salida aislado.

Esto reduce el riesgo, no lo elimina: ejecuta el proyecto en un contenedor o
usuario sin privilegios si vas a procesar imágenes de terceros.

## Estructura

```
meshbaker/
├── app.py                 # lanzador del panel
├── launch.sh              # lanzador Linux (abre el navegador)
├── launch.bat             # lanzador Windows
├── cli.py                 # CLI
├── config.yaml            # perfiles local_12gb / api_cloud
└── src/meshbaker/
    ├── config.py          # carga y validación (Pydantic)
    ├── ui.py              # panel Gradio (pestañas mecánica / relieve)
    ├── spec.py            # spec del formulario, validación y modo paramétrico
    ├── builder.py         # geometría determinista (caja + taladros)
    ├── relief.py          # relieve/litofanía desde imagen
    ├── llm_client.py      # cliente OpenAI-compatible
    ├── blender_runner.py  # detección y ejecución headless
    ├── security.py        # saneado AST
    ├── pipeline.py        # orquestación + reintentos
    ├── prompts/
    └── templates/validator_footer.py
```

## Licencia

MIT.
