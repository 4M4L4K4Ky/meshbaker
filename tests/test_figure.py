from meshbaker.figure import build_import_script, install_hint


def test_import_script_limpia_la_escena(tmp_path):
    path = tmp_path / "figura.stl"
    script = build_import_script(path)
    assert "bpy.data.objects.remove" in script
    assert "bpy.ops.wm.stl_import" in script
    assert str(path) in script
    assert "MB_figure" in script


def test_install_hint_menciona_el_extra():
    assert "uv sync --extra figure" in install_hint()
