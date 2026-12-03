import pytest

from meshbaker.editor import create_session, session_dir, validate


def _session(tmp_path):
    stl = tmp_path / "pieza.stl"
    stl.write_bytes(b"\0" * 84)
    root = tmp_path / "editor"
    token = create_session(root, stl)
    return root, token


def test_create_session_copia_el_stl(tmp_path):
    root, token = _session(tmp_path)
    session = session_dir(root, token)
    assert (session / "input.stl").read_bytes() == b"\0" * 84
    assert session.parent == root.resolve()


def test_token_con_travesia_se_rechaza(tmp_path):
    with pytest.raises(ValueError):
        session_dir(tmp_path, "../../etc")


def test_token_inexistente(tmp_path):
    with pytest.raises(ValueError):
        session_dir(tmp_path, "A" * 24)


def test_validate_rechaza_stl_vacio(tmp_path):
    root, token = _session(tmp_path)
    result = validate(root, token, b"", ["blender"], 10, (100, 100))
    assert result["ok"] is False
    assert "vacio" in result["errors"][0]
