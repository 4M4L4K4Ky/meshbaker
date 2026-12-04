import base64
import io
import json

from PIL import Image

from meshbaker.config import Profile
from meshbaker.llm_client import LLMClient


def test_image_part_reduce_imagen_grande(tmp_path):
    path = tmp_path / "grande.png"
    Image.new("RGB", (3000, 2000), "white").save(path)

    part = LLMClient._image_part(path)

    assert part["type"] == "image_url"
    url = part["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    raw = base64.b64decode(url.split(",", 1)[1])
    assert len(raw) < 900_000
    with Image.open(io.BytesIO(raw)) as reduced:
        assert max(reduced.size) <= 1280


def test_image_part_acepta_transparencia(tmp_path):
    path = tmp_path / "alpha.png"
    Image.new("RGBA", (200, 200), (255, 0, 0, 128)).save(path)

    part = LLMClient._image_part(path)

    assert part["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_ollama_messages_convierte_texto_e_imagen():
    messages = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "que es esto"},
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64,QUJD"},
                },
            ],
        }
    ]
    prepared = LLMClient._ollama_messages(messages)
    assert prepared == [
        {"role": "user", "content": "que es esto", "images": ["QUJD"]}
    ]


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode("utf-8")


def test_chat_ollama_desactiva_thinking(monkeypatch):
    profile = Profile(
        base_url="http://127.0.0.1:11434/v1",
        api_key="ollama",
        vision_model="vision",
        code_model="code",
        timeout_s=5,
    )
    client = LLMClient(profile)
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        captured["body"] = json.loads(request.data.decode("utf-8"))
        return FakeResponse({"message": {"content": "hola"}})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    result = client._chat("code", [{"role": "user", "content": "hi"}], json_mode=True)

    assert result == "hola"
    assert captured["url"].endswith("/api/chat")
    assert captured["timeout"] == 5
    assert captured["body"]["think"] is False
    assert captured["body"]["format"] == "json"
    assert captured["body"]["options"]["num_predict"] == profile.max_tokens
