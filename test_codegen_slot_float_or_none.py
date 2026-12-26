#!/usr/bin/env python3
"""Pin tests for the parts of `CODEGEN_slot_float_or_none`.

Each part of the split doc has one self-contained command:

    python3 test_codegen_slot_float_or_none.py part1   # float beside None (unannotated)
    python3 test_codegen_slot_float_or_none.py part2   # operator-method parameters
    ... part7                                         # bool joined with numbers

A part's command compiles the doc's measured program(s), runs the binary, and compares
stdout and exit code with CPython on the same source. Run under `tools/memslot.py --gb 8`.

Run: python3 tools/memslot.py --gb 8 --label slot-fn -- \\
     python3 test_codegen_slot_float_or_none.py part1
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402
from test_gir_spread_static_literal_args import compile_two_files  # noqa: E402
from test_codegen_imported_method_none_return import run_per_file  # noqa: E402
from test_codegen_imported_float_slots import _runtime_object  # noqa: E402


def _cpython_src(src: str) -> str:
    r = subprocess.run([sys.executable, '-c', src], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _cpython_files(files: dict, td: str) -> str:
    for stem, text in files.items():
        with open(os.path.join(td, stem + '.py'), 'w') as f:
            f.write(text)
    env = dict(os.environ)
    env['PYTHONPATH'] = td + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    r = subprocess.run([sys.executable, os.path.join(td, 'main.py')], cwd=td,
                       capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0, r.stderr
    return r.stdout


def _run_inline(name: str, src: str) -> bool:
    want = _cpython_src(src)
    try:
        exe = compile_mojo_to_gimple_exe(src, filename=name + '.py')
        r = subprocess.run([exe], capture_output=True, text=True, timeout=60)
    except Exception as e:  # noqa: BLE001 - report any compile failure as a failed case
        print(f'FAIL {name}: {type(e).__name__}: {str(e)[:600]}')
        return False
    ok = r.returncode == 0 and r.stdout == want
    print(('PASS ' if ok else 'FAIL ') + name)
    if not ok:
        print(f'  want {want!r}\n  got  rc={r.returncode} {r.stdout!r}')
    return ok


def _run_two_files(td: str, name: str, files: dict, rt: str) -> bool:
    case_dir = os.path.join(td, name)
    os.mkdir(case_dir)
    want = _cpython_files(files, case_dir)
    ok = True
    try:
        got = compile_two_files(files['helper'],
                                files['main'].replace('from helper', 'from xdefn'))
        if got != want:
            ok = False
            print(f'FAIL {name}: whole program: want {want!r} got {got!r}')
        else:
            print(f'PASS {name}: whole program')
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f'FAIL {name}: whole program: {type(e).__name__}: {str(e)[:600]}')
    per_dir = os.path.join(case_dir, 'per_file')
    os.mkdir(per_dir)
    try:
        run_per_file(name, files, want, per_dir, rt)
        print(f'PASS {name}: per file')
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f'FAIL {name}: per file: {str(e)[:600]}')
    return ok


# ── part 1: a float beside None, not annotated ─────────────────────────────

PART1_ROWS = {
    'method_set': ({
        'helper': '''\
class C:
    def __init__(self):
        self.v = None
    def set(self, x):
        self.v = x
''',
        'main': '''\
from helper import C
a = C()
a.set(1.5)
print(a.v)
'''}),
    'int_beside_none': ({
        'helper': '''\
class C:
    def __init__(self):
        self.n = None
''',
        'main': '''\
from helper import C
a = C()
a.n = 3
print(a.n)
'''}),
    'outside_attr': ({
        'helper': '''\
class C:
    def __init__(self):
        self.n = None
''',
        'main': '''\
from helper import C
a = C()
a.n = 2.5
print(a.n)
'''}),
    'returns_none': ({
        'helper': '''\
def r(x):
    if x:
        return 2.5
    return None
''',
        'main': '''\
from helper import r
print(r(3), r(0))
'''}),
    'default_none': ({
        'helper': '''\
class A:
    def __init__(self, v=None):
        self.v = v
''',
        'main': '''\
from helper import A
print(A().v, A(1.5).v, A(3).v)
'''}),
}


def part1(td: str) -> bool:
    rt = _runtime_object(td)
    ok = True
    for name, files in PART1_ROWS.items():
        ok = _run_two_files(td, name, files, rt) and ok
    return ok


# ── parts 2-7: slots the solve leaves open ─────────────────────────────────

PART_SRC = {
'part2': '''\
class V:
    def __init__(self, x):
        self.x = x
    def __add__(self, o):
        return V(self.x + o.x)
    def __mul__(self, k):
        return V(self.x * k)
a = V(1.5)
b = V(2)
print((a + b).x, (a * 2).x, (a * 0.5).x)
''',
'part3': '''\
class C:
    def show(self):
        def tw(x):
            return x * 2
        print(tw(3), tw(1.5), tw(2))
C().show()
''',
'part4': '''\
class T:
    def __init__(self, c):
        self._c = c
    @property
    def c(self):
        return self._c
    @c.setter
    def c(self, v):
        self._c = v
t = T(1)
print(t.c)
t.c = 2.5
print(t.c)
t.c = 3
print(t.c)
''',
'part5': '''\
class C:
    def get(self):
        return self.n
c = C()
c.n = 2.5
print(c.get())
c.n = 3
print(c.get())
''',
'part6': '''\
class A:
    def get(self):
        return 1
class B(A):
    def get(self):
        return 1.5
o = A()
print(o.get())
o = B()
print(o.get())
''',
'part7_field': '''\
class C:
    def __init__(self):
        self.n = 0.5
c = C()
print(c.n)
c.n = True
print(c.n)
c.n = 3
print(c.n)
c.n = 1.5
print(c.n)
''',
}

PART7_PARAM = {
    'helper': '''\
def f(x):
    print(x)
''',
    'main': '''\
from helper import f
f(True)
f(2)
f(1.5)
''',
}


def part7(td: str) -> bool:
    ok = _run_inline('bool_field', PART_SRC['part7_field'])
    case_dir = os.path.join(td, 'bool_param')
    os.mkdir(case_dir)
    want = _cpython_files(PART7_PARAM, case_dir)
    try:
        run_per_file('bool_param', PART7_PARAM, want, case_dir, _runtime_object(td))
        print('PASS bool_param: per file')
    except Exception as e:  # noqa: BLE001
        ok = False
        print(f'FAIL bool_param: per file: {str(e)[:600]}')
    return ok


PARTS = {
    'part1': part1,
    'part2': lambda td: _run_inline('operator_methods', PART_SRC['part2']),
    'part3': lambda td: _run_inline('local_function', PART_SRC['part3']),
    'part4': lambda td: _run_inline('property_setter', PART_SRC['part4']),
    'part5': lambda td: _run_inline('external_attribute', PART_SRC['part5']),
    'part6': lambda td: _run_inline('overridden_method', PART_SRC['part6']),
    'part7': part7,
}


def main() -> int:
    names = sys.argv[1:] or list(PARTS)
    failed = 0
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, '.tmp')) as td:
        for name in names:
            if name not in PARTS:
                print(f'unknown part {name!r}; choose from {", ".join(PARTS)}')
                return 2
            if not PARTS[name](td):
                failed += 1
    print(f'{len(names) - failed} passed, {failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    raise SystemExit(main())
