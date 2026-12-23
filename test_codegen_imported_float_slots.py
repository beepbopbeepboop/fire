#!/usr/bin/env python3
"""Regression: a float that crosses files keeps its value in the per-file compile.

When each module of a Python project is its own object, the importer sees only extern
declarations. `Box(1.5).get()` from another file printed `1`: the definer typed the
unannotated parameter, the field and the return as integer words, and nothing told either
side otherwise. The build's pre-pass now proves which slots only ever hold floats
(`cross_module.publish_number_slots`) and both sides read that one answer.

Every program is built the way `build_stdlib_dylib.build` builds a module set (shared
harness: `test_codegen_imported_method_none_return.run_per_file`), run, and compared with
CPython. Then the evidence and each module's C must not depend on the order of the
sources or on what the process compiled before.

Run: python3 test_codegen_imported_float_slots.py
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc  # noqa: E402
from build_stdlib_dylib import compile_module_to_c  # noqa: E402
import mojo.middle.cross_module as cross_module  # noqa: E402
from test_codegen_imported_method_none_return import (  # noqa: E402
    RUNTIME_C, RUNTIME_DIR, link_mode_output, run_per_file)
from test_gir_spread_static_literal_args import compile_two_files  # noqa: E402

BOX = '''\
class Box:
    def __init__(self, w):
        self.w = w
    def get(self):
        return self.w
'''

# name -> ({module: source}, expected stdout)
CASES = {
    'field_through_method': ({'helper': BOX, 'main': '''\
from helper import Box

def main():
    b = Box(1.5)
    print(b.get(), b.get() * 2)
    print(b.w + 1)
    b.w = 2.25
    print(b.get(), b.w)

main()
'''}, '1.5 3.0\n2.5\n2.25 2.25\n'),
    # Several fields of different kinds: the importer does not know the layout, so the
    # object has to be allocated by its definer.
    'mixed_fields_and_module_alias': ({'helper': '''\
class V:
    def __init__(self, a, n, s, b):
        self.a = a
        self.n = n
        self.s = s
        self.b = b
    def total(self):
        return self.a + self.b
''', 'main': '''\
import helper

def use(v):
    print(v.a, v.n, v.s, v.b)
    print(v.a + v.b, v.n + 1, v.a / v.b, v.a < v.b)
    v.a = 7.5
    print(v.total())

use(helper.V(1.5, 3, "x", 2.5))
'''}, '1.5 3 x 2.5\n4.0 4 0.6 True\n10.0\n'),
    # The same allocation with no float in sight: it wrote past the object.
    'int_fields': ({'helper': '''\
class P:
    def __init__(self, a, b):
        self.a = a
        self.b = b
    def s(self):
        return self.a + self.b
''', 'main': '''\
from helper import P
ps = [P(i, i + 1) for i in range(4)]
for p in ps:
    print(p.a, p.b, p.s())
'''}, '0 1 1\n1 2 3\n2 3 5\n3 4 7\n'),
    'functions': ({'helper': '''\
def same(x):
    return x
def lit():
    return 1.5
def div(a, b):
    return a / b
def show(x):
    print(x)
''', 'main': '''\
from helper import same, lit, div, show
print(same(1.5), lit(), lit() + 1)
print(div(3, 2), div(4, 2))
show(2.5)
'''}, '1.5 1.5 2.5\n1.5 2.0\n2.5\n'),
    'init_expression_setter_property': ({'helper': '''\
class R:
    def __init__(self, r):
        self.r = r * 2.0
        self.v = 0.0
    def set(self, x):
        self.v = x
    @property
    def area(self):
        return 3.0 * self.r
''', 'main': '''\
from helper import R
r = R(1.5)
print(r.r, r.area)
r.set(2.25)
print(r.v)
'''}, '3.0 9.0\n2.25\n'),
    'tuple_store': ({'helper': '''\
class Q:
    def __init__(self, x, y):
        self.x, self.y = x, y
    def n2(self):
        return self.x * self.x + self.y * self.y
''', 'main': '''\
from helper import Q
q = Q(1.5, 2.0)
print(q.x, q.y, q.n2())
'''}, '1.5 2.0 6.25\n'),
    'inherited_in_the_definer': ({'helper': BOX + '''\
class Sub(Box):
    def dbl(self):
        return self.w * 2
''', 'main': '''\
from helper import Sub
b = Sub(1.5)
print(b.get(), b.w, b.dbl())
'''}, '1.5 1.5 3.0\n'),
    # A third file handles the object without knowing its class.
    'erased_receiver': ({'helper': '''\
class A:
    def __init__(self):
        self.v = 0.5
    def put(self, x):
        self.v = x
    def read(self):
        return self.v
''', 'mid': '''\
def upd(a, x):
    a.put(x)
    a.v = a.v + 0.25
    return a.read()
''', 'main': '''\
from helper import A
from mid import upd
a = A()
print(upd(a, 2.5))
print(a.v)
'''}, '2.75\n2.75\n'),
    'containers': ({'helper': '''\
def lst():
    return [1.5, 2.5]
def tup(x):
    return (x, 1)
def dct():
    return {"a": 1.5}
''', 'main': '''\
from helper import lst, tup, dct
x = lst()
print(x, x[0], x[1] + 1)
t = tup(1.5)
print(t, t[0])
d = dct()
print(d, d["a"])
'''}, "[1.5, 2.5] 1.5 3.5\n(1.5, 1) 1.5\n{'a': 1.5} 1.5\n"),
}


SHAPE = '''\
class Shape:
    def __init__(self, w, h=1.0):
        self.w = w
        self.h = h

    def area(self):
        return self.w * self.h

    def scale(self, k):
        self.w = self.w * k
        return self


class Sq(Shape):
    def __init__(self, w):
        super().__init__(w, w)
'''

# Slots that hold an int at one time and a float at another: name -> (definitions, main).
# Built from one file and from two; the answer is CPython's.
NUMBER_ROWS = {
    'inherited_method_result': ('''\
class Base:
    def __init__(self, w):
        self.w = w
    def get(self):
        return self.w * 2
''', '''\
class Mine(Base):
    def twice(self):
        return self.get() * 2
class Own(Base):
    def __init__(self, w):
        super().__init__(w)
    def twice(self):
        return self.get() * 2
print(Mine(0.5).twice(), Mine(3).twice(), Own(0.5).twice(), Own(3).twice(), Base(1.25).get())
'''),
    'super_passes_a_float': ('''\
class B:
    def __init__(self, w):
        self.w = w
    def get(self):
        return self.w
class S(B):
    def __init__(self, w):
        super().__init__(w)
''', 'print(S(1.5).get(), S(2).get(), B(2.5).get())\n'),
    'int_and_float_constructed': (SHAPE, '''\
print(Shape(2.5).area(), Sq(1.5).area(), Shape(3, 4).area())
print(Sq(2.0).scale(1.5).area())
d = {"a": Shape(1.5), "b": Shape(2.5, 2.0)}
for k in d:
    print(k, d[k].area())
'''),
    'reads_of_a_field': (SHAPE, '''\
for s in [Shape(2.5), Shape(3), Shape(2, 4)]:
    print(s.w, s.w + 1, -s.w, s.w * 2, s.w / 2, s.w > 2, [s.w, 1], (s.w, 0.5))
    print(f"{s.w} {s.w:.2f}", str(s.w), "%s" % s.w, int(s.w), float(s.w), round(s.w), abs(s.w))
'''),
    'stores_of_a_field': ('''\
class Acc:
    def __init__(self):
        self.t = 0
    def add(self, v):
        self.t += v
        return self.t
''', '''\
a = Acc()
print(a.t, a.add(2), a.add(0.5), a.t)
a.t = 7
print(a.t)
a.t = 1.25
print(a.t, a.add(1))
'''),
    'params_and_returns': ('''\
def twice(x):
    return x * 2
def half(a, n):
    return a / n if n else 0
def other(x):
    y = x
    if x > 2:
        y = 0.5
    return y
''', 'print(twice(1.5), twice(3), half(3, 2), half(3, 0), other(1), other(3))\n'),
    'methods_loops_annotations': ('''\
class O:
    def __init__(self, w: int | float):
        self.w = w
    def m(self, a, b):
        return a + b
def h(x):
    return x
def ann(x: int | float) -> int | float:
    return x
''', '''\
o = O(2.5)
print(o.w, O(1).w, o.m(1.5, 2.5), o.m(3, 4), h(1.5), ann(3), ann(3.5))
for i in range(2):
    print(h(i))
'''),
    'number_beside_other_kinds': (SHAPE, '''\
for s in [Shape(1), Shape(2.5)]:
    print([True, s.w, 0.5], [None, s.w], (s.w, "a"), ["b", s.w, 2], (s.w, False))
'''),
}


def two_files_of(defs: str, main: str) -> dict:
    names = ', '.join(ln.split()[1].split('(')[0].rstrip(':') for ln in defs.splitlines()
                      if ln.startswith(('class ', 'def ')))
    return {'helper': defs, 'main': f'from helper import {names}\n{main}'}


def test_number_slots_whole_program(td: str) -> int:
    failed = 0
    for name, (defs, main) in NUMBER_ROWS.items():
        path = os.path.join(td, 'want.py')
        with open(path, 'w') as f:
            f.write(defs + main)
        want = subprocess.run([sys.executable, path], capture_output=True, text=True,
                              check=True).stdout
        two = two_files_of(defs, main)
        for how, got in (('one file', compile_two_files('', defs + main)),
                         ('two files', compile_two_files(defs, two['main'].replace('from helper', 'from xdefn')))):
            failed += got != want
            print(('PASS ' if got == want else 'FAIL ') + f'{name}: whole program, {how}')
            if got != want:
                print(f'  want {want!r}\n  got  {got!r}')
    return failed


def test_number_slots_per_file(td: str) -> int:
    runtime_obj = _runtime_object(td)
    failed = 0
    for name, (defs, main) in NUMBER_ROWS.items():
        for how, files in (('one file', {'main': defs + main}),
                           ('two files', two_files_of(defs, main))):
            case_dir = os.path.join(td, f'{name}_{how}'.replace(' ', '_'))
            os.mkdir(case_dir)
            path = os.path.join(case_dir, 'want.py')
            with open(path, 'w') as f:
                f.write(defs + main)
            want = subprocess.run([sys.executable, path], capture_output=True, text=True,
                                  check=True).stdout
            try:
                run_per_file(name, files, want, case_dir, runtime_obj)
            except AssertionError as e:
                failed += 1
                print(f'FAIL {name}: per file, {how}: {str(e)[:600]}')
            else:
                print(f'PASS {name}: per file, {how}')
    return failed


def test_number_slots_link_mode(td: str) -> int:
    """The same two files through the ordinary `fire.py build`: an object per file."""
    failed = 0
    for name, (defs, main) in NUMBER_ROWS.items():
        case_dir = os.path.join(td, f'{name}_link')
        os.mkdir(case_dir)
        got = link_mode_output(two_files_of(defs, main), case_dir)
        want = subprocess.run([sys.executable, 'main.py'], cwd=case_dir, capture_output=True,
                              text=True, check=True).stdout
        failed += got != want
        print(('PASS ' if got == want else 'FAIL ') + f'{name}: link mode, two files')
        if got != want:
            print(f'  want {want!r}\n  got  {got[-600:]!r}')
    return failed


def _runtime_object(td: str) -> str:
    obj = os.path.join(td, 'fire_runtime.o')
    subprocess.run([find_gcc(), f'-I{RUNTIME_DIR}', '-c', RUNTIME_C, '-o', obj], check=True)
    return obj


def test_programs_match_cpython(td: str) -> int:
    runtime_obj = _runtime_object(td)
    failed = 0
    for name, (files, want) in CASES.items():
        case_dir = os.path.join(td, name)
        os.mkdir(case_dir)
        try:
            run_per_file(name, files, want, case_dir, runtime_obj)
        except AssertionError as e:
            failed += 1
            print(f'FAIL {name}: {str(e)[:600]}')
        else:
            print(f'PASS {name}')
    return failed


def test_evidence_and_c_do_not_depend_on_order(td: str) -> int:
    failed = 0
    programs = {name: files for name, (files, _want) in CASES.items()}
    for name, (defs, main) in NUMBER_ROWS.items():
        programs[name] = two_files_of(defs, main)
    for name, files in programs.items():
        sources = [(os.path.join(td, name, module + '.py'), src)
                   for module, src in files.items()]
        texts, evidence = [], []
        for order in (sources, sources[::-1]):
            cross_module.reset()
            cross_module.publish_sources(order)
            snap = cross_module.snapshot()
            evidence.append([cross_module.evidence_text(snap, m) for m in files])
            made = {}
            for path, src in order:
                cross_module.install(snap)
                module = os.path.basename(path)[:-3]
                made[module] = compile_module_to_c(src, path, module)
            texts.append(made)
        ok = texts[0] == texts[1] and evidence[0] == evidence[1]
        failed += not ok
        print(('PASS ' if ok else 'FAIL ') + name + ': same C and key in either order')
    return failed


def test_importer_evidence_is_in_the_definers_key(td: str) -> int:
    path = os.path.join(td, 'field_through_method', 'helper.py')
    main = os.path.join(td, 'field_through_method', 'main.py')
    keys = []
    for arg in ('1.5', '7'):
        cross_module.reset()
        cross_module.publish_sources(
            [(path, BOX), (main, f'from helper import Box\nprint(Box({arg}).get())\n')])
        keys.append(cross_module.evidence_text(cross_module.snapshot(), 'helper'))
    ok = keys[0] != keys[1]
    print(('PASS ' if ok else 'FAIL ') + 'the importer decides the definer\'s cache key')
    return not ok


def main() -> int:
    with tempfile.TemporaryDirectory(prefix='float_slots_') as td:
        failed = test_programs_match_cpython(td)
        failed += test_evidence_and_c_do_not_depend_on_order(td)
        failed += test_importer_evidence_is_in_the_definers_key(td)
        failed += test_number_slots_whole_program(td)
        failed += test_number_slots_per_file(td)
        failed += test_number_slots_link_mode(td)
    print(f'{failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
