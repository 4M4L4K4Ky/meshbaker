import pytest

from meshbaker.security import SecurityError, assert_safe, audit_script


def test_script_valido():
    source = """
import bpy
import bmesh
import math

bm = bmesh.new()
bmesh.ops.create_cube(bm, size=10.0)
me = bpy.data.meshes.new("MB_cube")
bm.to_mesh(me)
bm.free()
obj = bpy.data.objects.new("MB_cube", me)
bpy.context.scene.collection.objects.link(obj)
"""
    assert audit_script(source) == []
    assert_safe(source)


def test_import_peligroso():
    findings = audit_script("import os\nos.system('id')")
    assert any("os" in finding for finding in findings)
    assert any("system" in finding for finding in findings)
    with pytest.raises(SecurityError):
        assert_safe("import subprocess")


def test_open_y_eval():
    assert audit_script("open('/etc/passwd')")
    assert audit_script("eval('1+1')")
    assert audit_script("__import__('os')")


def test_atributos_dunder():
    assert audit_script("x = (1).__class__")


def test_limpieza_bpy_permitida():
    source = """
import bpy

for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)
"""
    assert audit_script(source) == []


def test_sintaxis_invalida():
    findings = audit_script("def roto(:\n    pass")
    assert findings and "SyntaxError" in findings[0]
