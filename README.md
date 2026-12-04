# MeshBaker

**Foto + prompt → STL imprimible, con Blender.**

MeshBaker convierte una imagen de referencia y unas medidas en un `.stl`
manifold listo para laminar.

Hay varios caminos:

- **Formulario (recomendado).** Das medidas y taladros a mano y la geometría
  se construye con un generador determinista. Sin LLM, sin sorpresas: la misma
  spec produce siempre el mismo STL.
- **Prompt.** Describes la pieza y un agente la construye: escribe el script de
  Blender, lo ejecuta, mira el render y se corrige. Si detecta una caja o placa
  con taladros verticales, usa el generador determinista.
- **Foto.** Un VLM extrae una especificación de la imagen y un LLM escribe un
  script de `bpy`/`bmesh`. Blender lo ejecuta en headless con validación y
  bucle de autocorrección.
- **Relieve.** Una foto se convierte en un relieve o litofanía: cada píxel es
  una altura y el resultado es un sólido cerrado. Sin LLM.
- **Figura 3D.** TripoSR reconstruye una malla desde una foto. Es aproximada
  y decorativa, no dimensional. Requiere el extra `figure`.
- **Editor 3D.** Carga cualquier STL y retoca la superficie con un pincel;
  al guardar, Blender valida y exporta.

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

# Opcional: modo figura 3D (TripoSR). ~2 GB de dependencias.
uv sync --extra figure
```

Sin el extra, todo funciona salvo la pestaña de figura 3D: el resto no
importa torch ni descarga modelos.

## Windows

1. Python 3.12 y `uv` (`winget install astral-sh.uv`).
2. `uv sync` y, para figuras 3D, `uv sync --extra figure`.
3. Blender 4.2+ instalado; si no está en el PATH, define `BLENDER_EXECUTABLE`
   con la ruta a `blender.exe`.
4. Ollama solo si vas a usar el relleno del formulario por foto o el codegen
   LLM. Para mecánica, relieve, figura 3D y editor no hace falta.
5. Arranca con `launch.bat`.

TripoSR funciona en CPU en Windows, sin GPU. La primera figura descarga
~1,5 GB del checkpoint y ~176 MB del modelo de fondo.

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

# Figura 3D desde una foto (TripoSR, CPU, 1-3 min)
uv run meshbaker figure -i foto.png -s 80 -o outputs/figura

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

## Crear con IA

La pestaña **Crear con IA** construye una pieza solo con texto. Es un agente,
no una sola llamada:

1. El modelo interpreta la petición y escribe una especificación (medidas,
   función, notas de diseño).
2. Genera un script de Blender, lo ejecuta y valida la malla.
3. **Mira el render** con el modelo de visión y lo compara con lo pedido.
4. Si no cumple, vuelve a escribir el script con la crítica y repite.

Cada ronda vive en `roundN/` dentro del trabajo y al final se copia la mejor.
El ajuste **Rondas de autocorrección** (1-4) controla cuántas veces puede
repetir. El estado muestra la nota de la revisión visual y los defectos que
quedan.

Si la petición es una caja o una placa con taladros verticales, ventanas
rectangulares en una cara y esquinas redondeadas, el agente usa el constructor
determinista: mismas cotas, sin depender del modelo. Para ello la
especificación debe incluir la ventana como
`{"type": "window", "face": "left", ...}` con su posición y tamaño, y el
redondeo como `{"type": "fillet", "radius_mm": 5}`. El constructor resta la
ventana y redondea las aristas verticales. Las formas orgánicas sí pasan por
el modelo de código.

Límites honestos: tarda entre 1 y 4 minutos por ronda según el modelo local;
las figuras orgánicas son aproximadas y no dimensionales; y no entiende
mecanismos complejos (bisagras, roscas, ensambles) salvo que se los describas
con mucho detalle. Revisa siempre el STL en el laminador antes de imprimir.

## Figuras y relieves

La pestaña **Figuras y relieves** convierte una foto en un relieve o litofanía:
se reduce a 220 px de lado, cada píxel se vuelve una altura y el sólido se
cierra con base y paredes. Sale manifold, con preview y el mismo informe de
malla.

Parámetros: ancho en mm (el alto se calcula con la proporción de la foto),
grosor de base, altura del relieve e inversión de claros y oscuros.

Esto es un relieve, no una figura 3D.

### Figura 3D (TripoSR)

Con el extra `figure`, la misma pestaña reconstruye una malla desde una foto
con TripoSR:

```bash
uv sync --extra figure
uv run meshbaker figure -i foto.png -s 80
```

La primera ejecución descarga ~1,5 GB del checkpoint oficial
`stabilityai/TripoSR` y el modelo de fondo `u2net` (~176 MB). Corre en CPU:
1-3 min por figura. El resultado se valida y exporta igual que el resto.

Aviso importante: reconstruye **una sola vista**. La cara oculta se la inventa
y las medidas no son fiables. Sirve para decoración, no para piezas que tengan
que encajar. Hunyuan3D o TRELLIS dan mejor calidad, pero necesitan GPU.

## Editor 3D

La pestaña **Editor 3D** carga un STL (el último generado o uno tuyo) y permite
retocarlo de tres formas:

- **Pincel**: **Tirar** saca material, **Empujar** lo mete. Radio y fuerza en
  milímetros.
- **Cambio por texto**: escribe «haz la cabeza más pequeña», «piernas más
  cortas», «estilo funko» o «que se imprima más rápido». El modelo local
  traduce la frase a operaciones de escalado, movimiento u orientación por
  franjas de altura (0 = pies, 1 = cabeza) y el navegador las aplica. No genera
  geometría nueva: son transformaciones deterministas, validadas antes de
  aplicarse.
- **Velocidad de impresión**: «que se imprima más rápido» gira la pieza para
  que su dimensión menor quede vertical. El HUD muestra la altura y las capas
  estimadas a 0,2 mm; la forma no cambia. También acepta «reduce la altura»,
  que sí cambia el tamaño.

Deshacer con Ctrl+Z, volver al original, y **Guardar y validar**: la malla
vuelve al servidor, Blender la valida y devuelve el STL definitivo y el
preview.

Es un editor de detalle y proporciones, no un modelador semántico: no entiende
«ponle una capa» ni cambia la topología. Para esculpir en serio, Blender sigue
siendo mejor herramienta.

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
    ├── ui.py              # panel Gradio (pestañas mecánica / relieve / editor)
    ├── spec.py            # spec del formulario, validación y modo paramétrico
    ├── builder.py         # geometría determinista (caja + taladros)
    ├── relief.py          # relieve/litofanía desde imagen
    ├── figure.py          # figura 3D con TripoSR (extra figure)
    ├── editor.py          # sesiones del editor y validación de lo editado
    ├── static/            # editor three.js y assets
    ├── llm_client.py      # cliente OpenAI-compatible
    ├── blender_runner.py  # detección y ejecución headless
    ├── security.py        # saneado AST
    ├── pipeline.py        # orquestación + reintentos
    ├── prompts/
    └── templates/validator_footer.py
```

## Licencia

MIT.
