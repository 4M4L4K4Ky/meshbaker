import base64
import io

from PIL import Image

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
