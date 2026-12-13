#!/usr/bin/env python3
"""`self = <value>` in a constructor writes THROUGH `out self`, it does not
rebind the C parameter.

Mojo's `self` is a reference to the object the caller owns, so a whole-value
reinitialization inside a constructor (`self = ...`) must copy the value's
contents into the caller's storage. The ordinary local-assignment path
emitted `self = <new struct>;` — a parameter rebind — so the caller's object
kept its zeroed defaults. Three shapes were measured on master (2026-12-09)
answering `0` where real Mojo answers `7`:

  1. a construction: `self = A()` inside another constructor;
  2. a copy constructor: `self = copy` with `copy: Self` a parameter;
  3. a local of the receiver's own type: `var t = P(); ...; self = t` —
     the stdlib spelling (`std/utils/index.mojo:231`). An older base also
     typed that local `int64_t` (a VarDecl gap); master's VarDecl declares
     it `P *`, so all three shapes are one fix in the receiver-store arm.

Each program is compiled to C (single TU), linked against the runtime and
RUN: the assertion is on stdout, not on a grep of the C — a rebind produces
plausible-looking C either way. A fourth pin checks the guard's OTHER side:
a Python-family class's plain-`self` `__init__` keeps its ordinary rebind.

Run (compilation is a full stdlib-inline elaboration; one shape at a time
keeps each run inside the memory-slot time limit):

    python3 tools/memslot.py --gb 8 --label self-assign -- \\
        python3 test_self_assign_in_init.py [construction|copy-ctor|local|all]
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402
RUNTIME = os.path.join(HERE, 'runtime')
TMP = os.path.join(HERE, '.tmp')

# 1. A construction RHS. Real Mojo: `7`. The rebind bug: `0`.
CONSTRUCTION_SRC = '''struct A:
    var a: Int
    def __init__(out self):
        self.a = 5
    def __init__(out self, v: Int):
        self = A()
        self.a = v

def main():
    var x = A(7)
    print(x.a)
'''

# 2. A copy constructor (`copy: Self`). Real Mojo: `7`. The rebind bug: `0`.
COPY_CTOR_SRC = '''struct P:
    var a: Int

    def __init__(out self, a: Int):
        self.a = a

    def __init__(out self, copy: Self):
        self = copy

def main():
    var p = P(7)
    var q = P(p)
    print(q.a)
'''

# 3. A local of the receiver's own type (the std/utils/index.mojo:231
# shape). Real Mojo: `7`. The rebind bug: `0`.
LOCAL_SRC = '''struct P:
    var a: Int
    def __init__(out self):
        self.a = 0
    def __init__(out self, copy: Int):
        var t = P()
        t.a = copy
        self = t

def main():
    var p = P(7)
    print(p.a)
'''

_CACHED = {}


def _compile_program(src, name):
    """`src`'s C plus the real `main` entry point the library path omits
    (`compile_module_to_c` emits `_<module>_main`; a program build wraps
    it). Cached per module: each compile is a full stdlib-inline
    elaboration."""
    if name in _CACHED:
        return _CACHED[name]
    os.makedirs(TMP, exist_ok=True)
    import build_stdlib_dylib
    c = build_stdlib_dylib.compile_module_to_c(
        src, os.path.join(TMP, name + '.mojo'), name, linkable=False)
    _CACHED[name] = c + f'\nint main(void) {{ _{name}_main(); return 0; }}\n'
    return _CACHED[name]


def _run_program(c, name):
    """Compile, link against the runtime, RUN, and return stdout."""
    import build_config
    c_file = os.path.join(TMP, name + '.c')
    exe = os.path.join(TMP, name + '.exe')
    with open(c_file, 'w') as f:
        f.write(c)
    r = subprocess.run(
        [build_config.find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
         c_file, os.path.join(RUNTIME, 'fire_runtime.c')],
        capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
    assert r.returncode == 0, (
        'gcc/link rejected the generated C:\n' + r.stderr[-3000:])
    p = run_captured([exe],  text=True)
    assert p.returncode == 0, (p.returncode, p.stderr[-2000:])
    return p.stdout


def _ctor_body(c, param_re):
    """The body of the constructor whose signature matches `param_re`
    (everything from the module name through the parameter list, WITHOUT
    the closing paren), as one string."""
    m = re.search(r'void \S*' + param_re + r'\)\n\{(.*?)\n\}', c, re.S)
    assert m, 'no constructor with parameters matching ' + param_re
    return m.group(1)


def _assert_no_rebind(body, what):
    # A rebind is a statement line `self = <value>;`. The pointee copy
    # writes through a temp that HOLDS the self pointer (`*_tN = *_tM;`),
    # which is what the receiver-store arm emits.
    assert not re.search(r'^\s+self = ', body, re.M), (
        f'{what}: the constructor still rebinds the C parameter:\n{body}')
    assert re.search(r'\*\w+ = \*\w+;', body), (
        f'{what}: no whole-value copy through the receiver:\n{body}')


def test_construction_self_assign_writes_through():
    c = _compile_program(CONSTRUCTION_SRC, 'selfassign_construction')
    body = _ctor_body(c, r'A___init___\w* \(A \* self, int64_t v')
    _assert_no_rebind(body, 'construction')
    out = _run_program(c, 'selfassign_construction')
    assert out == '7\n', f'compiled stdout {out!r} != real Mojo 7'


def test_copy_ctor_self_assign_writes_through():
    c = _compile_program(COPY_CTOR_SRC, 'selfassign_copy_ctor')
    body = _ctor_body(c, r'P___init___\w* \(P \* self, P \* copy')
    _assert_no_rebind(body, 'copy ctor')
    out = _run_program(c, 'selfassign_copy_ctor')
    assert out == '7\n', f'compiled stdout {out!r} != real Mojo 7'


def test_local_of_receiver_type_self_assign_writes_through():
    c = _compile_program(LOCAL_SRC, 'selfassign_local')
    body = _ctor_body(c, r'P___init___\w* \(P \* self, int64_t copy')
    _assert_no_rebind(body, 'local of receiver type')
    out = _run_program(c, 'selfassign_local')
    assert out == '7\n', f'compiled stdout {out!r} != real Mojo 7'


# A Python-family class's `__init__(self, ...)` has a PLAIN self (no `out`
# convention): there `self = ...` is an ordinary local rebinding — real
# Python rebinds the name and the caller's object is untouched — so the
# receiver-store arm must NOT fire. (Measured 2026-12-09: a first version
# of the arm gated only on `__init__` + a pointer-typed self and flipped
# this shape to a pointee copy.) C-level pin only: the program below
# recurses by construction (`self = Foo()` inside `Foo.__init__` — real
# Python answers RecursionError to it), so there is no stdout to compare.
PYCLASS_SRC = '''class Foo:
    var a: Int
    def __init__(self, v: Int):
        self = Foo()
        self.a = v

def main():
    var f = Foo(7)
    print(f.a)
'''


def test_python_family_self_rebind_is_unchanged():
    c = _compile_program(PYCLASS_SRC, 'selfassign_pyclass')
    body = _ctor_body(c, r'Foo___init__\S* \(Foo \* self, int64_t v')
    assert re.search(r'^\s+self = ', body, re.M), (
        'the Python-family rebind was turned into a pointee copy:\n' + body)
    assert not re.search(r'\*\w+ = \*\w+;', body), (
        'the Python-family ctor gained a whole-value copy:\n' + body)


if __name__ == '__main__':
    which = sys.argv[1] if len(sys.argv) > 1 else 'all'
    if which in ('construction', 'all'):
        test_construction_self_assign_writes_through()
    if which in ('copy-ctor', 'all'):
        test_copy_ctor_self_assign_writes_through()
    if which in ('local', 'all'):
        test_local_of_receiver_type_self_assign_writes_through()
    if which in ('pyclass', 'all'):
        test_python_family_self_rebind_is_unchanged()
    print('PASS: self = <value> in a constructor writes through out self')
