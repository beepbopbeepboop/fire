"""Regression test for FORMAL_free_function_mut_one_field_struct_store_dropped.

A free function (or existential-method clone) whose first parameter is a `mut`/`out`
parameter of a one-field struct must hand the receiver back by reference, the same
way a method of that struct does. Before the fix the store was computed and
dropped, so the caller kept the old value.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
TMP = os.path.join(HERE, ".tmp")
os.makedirs(TMP, exist_ok=True)


def _build_run(src, name, backend=None):
    src_path = os.path.join(TMP, name + ".mojo")
    out_path = os.path.join(TMP, name)
    with open(src_path, "w") as f:
        f.write(src)
    argv = [sys.executable, FIRE, "build", "--formal", "--no-prove"]
    if backend:
        argv.append(f"--backend={backend}")
    argv += ["-o", out_path, src_path]
    r = subprocess.run(argv, cwd=HERE, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, timeout=300)
    assert r.returncode == 0, f"build failed ({backend or 'arm64'}): {r.stderr[-500:]}"
    assert os.path.isfile(out_path), f"no image at {out_path}"
    run = subprocess.run([out_path], cwd=HERE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, timeout=60)
    assert run.returncode == 0, f"run failed: {run.stderr[-300:]}"
    return run.stdout


SAME_MODULE_SRC = """\
struct H:
    var _value: UInt64
    def __init__(out self):
        self._value = 1
    def m(mut self, v: Int):
        self._value += 100

def bump(mut self: H, v: Int):
    self._value += 40

def bump2(mut h: H):
    h._value += 7

def main():
    var h = H()
    h.m(0)
    print(h._value)
    bump(h, 0)
    print(h._value)
    bump2(h)
    print(h._value)
"""


def test_free_function_mut_one_field_same_module():
    out = _build_run(SAME_MODULE_SRC, "ff_mut_one_field_same")
    assert out.strip().split() == ["101", "141", "148"], repr(out)


def test_free_function_mut_one_field_cross_module():
    # module
    mod_src = """\
struct Cell:
    var _value: Int

    def __init__(out self):
        self._value = 10

def bump(mut h: Cell, k: Int):
    h._value = h._value + k
"""
    main_src = """\
from xmod_ff import Cell, bump

def main():
    var c = Cell()
    c._value = 10
    bump(c, 5)
    print(c._value)
"""
    mod_path = os.path.join(TMP, "xmod_ff.mojo")
    with open(mod_path, "w") as f:
        f.write(mod_src)
    # build the dylib-ish module by importing: fire.py build of main handles it
    main_path = os.path.join(TMP, "ff_cross_main.mojo")
    with open(main_path, "w") as f:
        f.write(main_src)
    # Place xmod_ff.mojo where main can import it (same dir as main, on search path)
    import shutil
    # fire.py resolves imports relative to source dir / cwd; copy to HERE/.tmp is fine
    # but module search needs the file discoverable. Use PYTHONPATH-ish: cwd=TMP.
    argv = [sys.executable, FIRE, "build", "--formal", "--no-prove",
            "-o", os.path.join(TMP, "ff_cross_main"), main_path]
    r = subprocess.run(argv, cwd=TMP, stdout=subprocess.PIPE,
                       stderr=subprocess.PIPE, text=True, timeout=300)
    assert r.returncode == 0, f"build failed: {r.stderr[-500:]}"
    run = subprocess.run([os.path.join(TMP, "ff_cross_main")], cwd=TMP,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60)
    assert run.returncode == 0, f"run failed: {run.stderr[-300:]}"
    assert run.stdout.strip() == "15", repr(run.stdout)
