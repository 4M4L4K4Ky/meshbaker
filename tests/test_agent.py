"""Tests del agente de creacion (prompt -> codigo -> render -> correccion)."""

import json
from pathlib import Path

import pytest

from meshbaker.blender_runner import BlenderResult
from meshbaker.config import AppConfig, BlenderSettings, OutputSettings, Profile
from meshbaker.llm_client import LLMClient
from meshbaker.pipeline import Pipeline

SPEC_CAJA = {
    "object_name": "Caja",
    "kind": "functional",
    "summary": "Caja sencilla",
    "units": "mm",
    "dimensions_mm": {"x": 100, "y": 60, "z": 8},
    "wall_thickness_mm": None,
    "features": [],
}

SPEC_DRAGON = {
    "object_name": "Dragon",
    "kind": "organic",
    "summary": "Dragon sentado",
    "units": "mm",
    "dimensions_mm": {"x": 40, "y": 40, "z": 90},
    "wall_thickness_mm": None,
    "features": [],
}


def _config(tmp_path) -> AppConfig:
    return AppConfig(
        default_profile="test",
        profiles={
            "test": Profile(
                base_url="http://127.0.0.1:11434/v1",
                api_key="ollama",
                vision_model="vision",
                code_model="code",
                unload_between_phases=False,
            )
        },
        blender=BlenderSettings(render_preview=True),
        output=OutputSettings(root=str(tmp_path / "outputs")),
    )


class FakeClient:
    def __init__(self, spec, reviews=None):
        self.spec = spec
        self.reviews = list(reviews or [])
        self.code_calls = []
        self.review_calls = 0

    def create_spec(self, prompt):
        return json.dumps(self.spec)

    def generate_code(self, spec, brief, feedback=None, previous_code=None, critique=None):
        self.code_calls.append({"feedback": feedback, "critique": critique})
        return "```python\nimport bpy\n```"

    @staticmethod
    def extract_code(text):
        return LLMClient.extract_code(text)

    def review_render(self, image, prompt, spec):
        self.review_calls += 1
        return json.dumps(self.reviews.pop(0))

    def unload(self, model):
        pass


def _fake_run(source, workdir, blender, timeout_s=120, render_preview=True, resolution=(800, 600)):
    workdir.mkdir(parents=True, exist_ok=True)
    stl = workdir / "piece.stl"
    stl.write_bytes(b"solid test\nendsolid test\n")
    preview = workdir / "preview.png"
    preview.write_bytes(b"png")
    report = {"status": "ok", "volume_mm3": 1234.5}
    (workdir / "report.json").write_text(json.dumps(report), encoding="utf-8")
    return BlenderResult(
        returncode=0,
        stdout="",
        stderr="",
        script_path=workdir / "run.py",
        report=report,
        stl=stl,
        preview=preview,
    )


@pytest.fixture
def pipeline(tmp_path, monkeypatch):
    monkeypatch.setattr("meshbaker.pipeline.find_blender", lambda *_: ["blender"])
    monkeypatch.setattr("meshbaker.pipeline.run_script", _fake_run)
    return Pipeline(_config(tmp_path))


def test_caja_simple_usa_geometria_determinista(pipeline, tmp_path):
    client = FakeClient(SPEC_CAJA)
    pipeline._client = client
    result = pipeline.generate_from_prompt("una caja de 100x60x8", rounds=3)

    assert result.ok
    assert result.mode == "agent"
    assert result.rounds == 1
    assert client.code_calls == []  # no se llama al LLM de codigo
    assert result.stl == result.job_dir / "piece.stl"
    assert (result.job_dir / "agent.json").exists()
    data = json.loads((result.job_dir / "agent.json").read_text(encoding="utf-8"))
    assert data["parametric"] is True
    assert data["rounds"] == 1


def test_dragon_se_corrige_tras_revision(pipeline):
    client = FakeClient(
        SPEC_DRAGON,
        reviews=[
            {"match": 4, "problems": ["faltan alas"], "fix": "anade alas laterales"},
            {"match": 9, "problems": [], "fix": ""},
        ],
    )
    pipeline._client = client
    result = pipeline.generate_from_prompt("un dragon de 90 mm", rounds=3)

    assert result.ok
    assert result.rounds == 2
    assert result.review["match"] == 9
    assert len(client.code_calls) == 2
    assert client.code_calls[0]["critique"] is None
    assert "anade alas" in client.code_calls[1]["critique"]
    assert (result.job_dir / "round1" / "piece.stl").exists()
    assert (result.job_dir / "round2" / "piece.stl").exists()
    # La mejor ronda se copia al directorio del trabajo (editor y descargas).
    assert result.stl == result.job_dir / "piece.stl"


def test_revision_buena_no_repite(pipeline):
    client = FakeClient(
        SPEC_DRAGON, reviews=[{"match": 9, "problems": [], "fix": ""}]
    )
    pipeline._client = client
    result = pipeline.generate_from_prompt("un dragon", rounds=3)

    assert result.rounds == 1
    assert len(client.code_calls) == 1


def test_prompt_vacio_falla(pipeline):
    with pytest.raises(ValueError, match="vacio"):
        pipeline.generate_from_prompt("   ")


def test_sin_dimensiones_pide_estimacion(pipeline):
    class SinMedidas(FakeClient):
        def __init__(self):
            super().__init__(SPEC_CAJA)
            self.calls = 0

        def create_spec(self, prompt):
            self.calls += 1
            if self.calls == 1:
                return json.dumps({"object_name": "Caja", "features": []})
            return json.dumps(SPEC_CAJA)

    client = SinMedidas()
    pipeline._client = client
    result = pipeline.generate_from_prompt("una caja", rounds=1)
    assert result.ok
    assert client.calls == 2


def test_create_spec_y_review_usan_el_modelo_de_vision():
    calls = []
    profile = _config(Path("/tmp")).profiles["test"]
    client = LLMClient(profile)

    def fake_chat(model, messages, json_mode=False):
        calls.append({"model": model, "json": json_mode, "messages": messages})
        return '{"ok": true}'

    client._chat = fake_chat
    client.create_spec("una caja")
    assert calls[-1]["model"] == "vision"
    assert calls[-1]["json"] is True
    assert "una caja" in calls[-1]["messages"][1]["content"]

    image = Path("/tmp/opencode/review.png")
    image.write_bytes(b"png")
    client.review_render(image, "un dragon", "{}")
    assert calls[-1]["model"] == "vision"
    assert calls[-1]["json"] is True
    assert isinstance(calls[-1]["messages"][1]["content"], list)
