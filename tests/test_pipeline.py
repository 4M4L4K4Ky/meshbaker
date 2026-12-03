import pytest

from meshbaker.llm_client import LLMClient
from meshbaker.pipeline import _extract_json, _slug


def test_slug_acentos():
    assert _slug("Soporte de pared para mando") == "soporte-de-pared-para-mando"
    assert _slug("Pieza ñandú / 3D") == "pieza-nandu-3d"


def test_extract_json_con_texto():
    payload = _extract_json('Claro:\n{"object_name": "caja", "units": "mm"}')
    assert payload["object_name"] == "caja"


def test_extract_json_invalido():
    with pytest.raises(ValueError):
        _extract_json("sin json")


def test_extract_code_fence():
    text = "Aqui tienes:\n```python\nimport bpy\nprint(1)\n```\n"
    code = LLMClient.extract_code(text)
    assert code == "import bpy\nprint(1)\n"


def test_extract_code_plano():
    code = LLMClient.extract_code("import bpy\n")
    assert code == "import bpy\n"
