import textwrap

import pytest

from meshbaker.config import AppConfig, load_config


def test_carga_minima(tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        textwrap.dedent(
            """
            default_profile: local
            profiles:
              local:
                base_url: http://127.0.0.1:11434/v1
                api_key: ollama
                vision_model: qwen3-vl:8b-instruct
                code_model: qwen3.5:9b
            """
        ),
        encoding="utf-8",
    )
    config = load_config(config_file)
    assert isinstance(config, AppConfig)
    profile = config.profile()
    assert profile.is_local_ollama
    assert profile.resolve_api_key() == "ollama"
    assert profile.max_retries == 3


def test_perfil_desconocido(tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "default_profile: a\nprofiles:\n  a:\n    base_url: http://x/v1\n    vision_model: v\n    code_model: c\n",
        encoding="utf-8",
    )
    config = load_config(config_file)
    with pytest.raises(KeyError):
        config.profile("no-existe")


def test_cloud_sin_clave(monkeypatch, tmp_path):
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        textwrap.dedent(
            """
            default_profile: cloud
            profiles:
              cloud:
                base_url: https://api.openai.com/v1
                api_key_env: MB_TEST_KEY
                vision_model: v
                code_model: c
            """
        ),
        encoding="utf-8",
    )
    monkeypatch.delenv("MB_TEST_KEY", raising=False)
    config = load_config(config_file)
    with pytest.raises(RuntimeError):
        config.profile("cloud").resolve_api_key()
