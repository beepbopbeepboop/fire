#!/usr/bin/env python3
"""Regression: a dataclass field left out of the constructor call takes its default.

`D(1).y` for `y: float = 2.5` printed 0.0, and with the class in another file and each module
its own object every default was 0 whatever its type. Each program below is compared with
CPython in three builds: one file, two files compiled one at a time (in either order), and,
for the rows of `WHOLE`, the whole program at once and the ordinary `fire.py build` of two files.

Run: python3 test_codegen_dataclass_defaults.py
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import mojo.middle.cross_module as cross_module
from build_config import find_gcc
from build_stdlib_dylib import compile_module_to_c
from test_codegen_imported_method_none_return import (
    RUNTIME_C, RUNTIME_DIR, link_mode_output, run_per_file)
from test_gir_spread_static_literal_args import compile_two_files

HEAD = 'from dataclasses import dataclass, field, InitVar\nfrom typing import Optional\n\n'

# name -> (class definitions, body of main())
ROWS = {
    'scalars': ('''@dataclass
class D:
    x: int
    i: int = 7
    n: int = -3
    f: float = 2.5
    g: float = -0.25
    t: bool = True
    u: bool = False
    s: str = "hi"
''', '''d = D(1)
print(d.x, d.i, d.n, d.f, d.g, d.t, d.u, d.s)
e = D(1, 2, f=4.5, s="yo")
print(e.x, e.i, e.n, e.f, e.g, e.t, e.u, e.s)
e = D(x=5, t=False, g=1.5)
print(e.x, e.i, e.n, e.f, e.g, e.t, e.u, e.s)'''),
    'no_arguments': ('''@dataclass
class D:
    a: int = 7
    b: float = 1.5
    c: str = "z"
''', 'd = D()\nprint(d.a, d.b, d.c)'),
    'none': ('''@dataclass
class D:
    x: int
    i: int | None = None
    o: object = None
    s: str | None = None
''', '''d = D(1)
print(d.i, d.o, d.s)
print(d.i is None, d.o is None, d.s is None, d.i == None)
print("T" if d.i else "F", not d.i)
e = D(1, 0, 5, "a")
print(e.i is None, e.i, e.o, e.s is None, e.s)
e = D(1, None)
print(e.i is None, e.i)
d.i = 4
print(d.i is None, d.i)
f = D(d.i)
print(f.x)'''),
    'float_or_none': ('''@dataclass
class D:
    x: int
    f: float | None = None
    g: Optional[float] = 2.5
    n: int | float = 1
''', '''d = D(1)
print(d.f, d.f is None, d.g, d.n, "T" if d.f else "F")
e = D(1, 2.5, None, 3.5)
print(e.f, e.f is None, e.g, e.g is None, e.n, e.f + 1)
e.f = None
e.n = 4
print(e.f, e.f is None, e.n, e.n / 2)
e.f = 7.25
print(e.f, e.f * 2, "%s" % e.f)'''),
    'field_call': ('''@dataclass
class D:
    x: int
    y: int = field(default=7)
    z: float = field(default=2.5)
    l: list = field(default_factory=list)
    m: dict = field(default_factory=dict)
''', '''d = D(1)
print(d.y, d.z, d.l, d.m)
d.l.append(3)
print(d.l, D(2).l)
e = D(1, 2, 0.5)
print(e.y, e.z, len(e.l))'''),
    'init_false': ('''@dataclass
class D:
    x: int
    y: int = field(default=7, init=False)
    z: int = 3
''', 'd = D(1, 2)\nprint(d.x, d.y, d.z)'),
    'post_init': ('''@dataclass
class R:
    w: int
    h: int = 2
    area: int = 0
    def __post_init__(self):
        if self.w < 0:
            raise ValueError("neg")
        self.area = self.w * self.h

@dataclass
class S(R):
    n: str = "s"

@dataclass
class T(S):
    twice: int = 0
    def __post_init__(self):
        super().__post_init__()
        self.twice = self.area * 2
''', '''print(R(3).area, R(3, 4).area, R(w=5, h=6).area)
print(S(2, 3).area, S(2).n, T(2, 5).twice, T(1).area)
try:
    R(-1)
except ValueError as e:
    print("err", e)'''),
    # `__post_init__` taking an `InitVar`: one signature authority reads the
    # real parameter list (InitVar included) for the definition, the call site
    # and the cross-module constructor builder alike.
    'post_init_initvar': ('''@dataclass
class D:
    x: int
    scale: InitVar[int] = 2
    y: int = 0

    def __post_init__(self, scale):
        self.y = self.x * scale
''', '''print(D(3).y, D(3, 4).y, D(3, scale=5).y, D(x=4, y=1).y)
print(D(3) == D(3, 2), D(3) == D(3, 9))'''),
    # The factory is looked up where the class is written, and called only for an omitted field.
    'factories': ('''made = []
def mk():
    made.append(1)
    return [len(made)]

def txt():
    return "ab"

class C:
    def __init__(self):
        self.z = 5

@dataclass
class D:
    x: int
    l: list = field(default_factory=mk)
    s: str = field(default_factory=txt)
    c: C = field(default_factory=C)
    k: list = field(default_factory=lambda: [0] * 3)
    m: dict = field(default_factory=lambda: {"a": 1})
''', '''mk = 3
d = D(mk)
print(d.x, d.l, d.s, d.c.z, d.k, d.m)
d.l.append(9)
print(d.l, D(2, [8]).l, D(2, s="q").s, D(2).l)'''),
    'inherited': ('''@dataclass
class B:
    x: int
    y: int = 7
    f: float = 2.5

@dataclass
class D(B):
    z: int = 9
    y: int = 8
''', '''d = D(1)
print(d.x, d.y, d.f, d.z)
e = D(1, z=5)
print(e.x, e.y, e.f, e.z)
b = B(3)
print(b.x, b.y, b.f)'''),
    # The value the class statement saw, whatever the class attribute is set to later.
    'rebound': ('''@dataclass
class D:
    x: int
    y: int = 7
''', 'D.y = 9\nprint(D(1).y)'),
    # `D(copy.i)` stores the None of another field in a field annotated `int`.
    'none_copied': ('''@dataclass
class D:
    x: int
    y: int | None = None
''', 'd = D(1)\ne = D(d.y)\nprint(e.x is None)'),
}

WHOLE = ('scalars', 'float_or_none', 'post_init', 'post_init_initvar', 'factories')


def cpython(td: str, src: str) -> str:
    path = os.path.join(td, 'want.py')
    with open(path, 'w') as f:
        f.write(src)
    return subprocess.run([sys.executable, path], capture_output=True, text=True, check=True).stdout


def one_file(name: str) -> str:
    classes, body = ROWS[name]
    main = 'def main():\n' + ''.join(f'    {ln}\n' for ln in body.splitlines()) + '\nmain()\n'
    return HEAD + classes + '\n' + main


def two_files(name: str) -> dict:
    classes, body = ROWS[name]
    imported = ', '.join(ln.split()[1].split('(')[0].rstrip(':')
                         for ln in classes.splitlines() if ln.startswith('class '))
    main = 'def main():\n' + ''.join(f'    {ln}\n' for ln in body.splitlines()) + '\nmain()\n'
    return {'helper': HEAD + classes, 'main': f'from helper import {imported}\n\n{main}'}


def same_c_in_either_order(td: str, files: dict) -> bool:
    sources = [(os.path.join(td, m + '.py'), src) for m, src in files.items()]
    for path, src in sources:
        with open(path, 'w') as f:
            f.write(src)
    made = []
    for order in (sources, sources[::-1]):
        cross_module.reset()
        cross_module.publish_sources(order)
        snap = cross_module.snapshot()
        texts = {}
        for path, src in order:
            cross_module.install(snap)
            texts[path] = compile_module_to_c(src, path, os.path.basename(path)[:-3])
        made.append(texts)
    return made[0] == made[1]


def main() -> int:
    failed = 0

    def report(ok: bool, what: str) -> None:
        nonlocal failed
        failed += not ok
        print(('PASS ' if ok else 'FAIL ') + what)

    with tempfile.TemporaryDirectory(prefix='dc_defaults_') as td:
        runtime_obj = os.path.join(td, 'fire_runtime.o')
        subprocess.run([find_gcc(), f'-I{RUNTIME_DIR}', '-c', RUNTIME_C, '-o', runtime_obj],
                       check=True)
        for name in ROWS:
            want = cpython(td, one_file(name))
            builds = {'one file': {'main': one_file(name)}, 'two files': two_files(name)}
            for how, files in builds.items():
                case_dir = os.path.join(td, f'{name} {how}'.replace(' ', '_'))
                os.makedirs(case_dir)
                try:
                    run_per_file(name, files, want, case_dir, runtime_obj)
                    report(True, f'{name}: {how}')
                except AssertionError as err:
                    report(False, f'{name}: {how}\n{str(err)[:600]}')
            order_dir = os.path.join(td, 'order_' + name)
            os.makedirs(order_dir)
            report(same_c_in_either_order(order_dir, files), name + ': same C in either order')
        for name in WHOLE:
            want = cpython(td, one_file(name))
            report(compile_two_files('', one_file(name)) == want, name + ': whole program')
            case_dir = os.path.join(td, 'link_' + name)
            os.makedirs(case_dir)
            report(link_mode_output(two_files(name), case_dir) == want, name + ': link mode')
    print(f'{failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
