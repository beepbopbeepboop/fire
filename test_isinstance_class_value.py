#!/usr/bin/env python3
"""`isinstance(x, cls)` where `cls` is a value: a parameter, a variable, an
attribute, a tuple of types in one, `type(y)`, a union.

The lowering took the second argument by its spelling, so the name of a variable
was no known class and the answer was False, with exit 0 and no message. Every
program here is compiled, linked with the runtime and compared with CPython: its
output, its exit status and the last line of an uncaught exception.

Run:  python3 test_isinstance_class_value.py
"""
import os
import re
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

from gimple_codegen import compile_to_gimple  # noqa: E402
from build_config import find_gcc  # noqa: E402
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402

_RUNTIME = os.path.join(_HERE, 'runtime')

#: What `import helpm` finds beside each program.
_MODULE = '''\
class Base:
    pass
class Derived(Base):
    pass
KIND = Base
def pick(n):
    return Derived if n else Base
'''

_VARIABLES = r'''
class A:
    pass
class B(A):
    pass
class Lone:
    pass
def is_a(x, cls):
    return isinstance(x, cls)
def both(x, cls):
    if isinstance(x, cls):
        return x
    return None
def main():
    print(is_a(A(), A), is_a(B(), A), is_a(A(), B), is_a(3, int), is_a(3, A), is_a(A(), int))
    K = A
    print(isinstance(B(), K), isinstance(4, K), isinstance("a", K))
    for c in [B, A, Lone]:
        print(isinstance(B(), c), isinstance(Lone(), c))
    vals = [0, 1, -5, True, False, 2.5, "s", "", None, [1], (1,), {"a": 1}, {1}, b"x", A(), B()]
    for t in (int, bool, float, str, list, tuple, dict, set, bytes, object):
        print([isinstance(v, t) for v in vals])
        print([is_a(v, t) for v in vals])
    print(is_a(0, int), is_a(True, int), is_a(True, bool), is_a(1, bool), is_a(0, bool), is_a(None, int), is_a(None, str), is_a(2.5, float), is_a("", str), is_a([], list), is_a((), tuple), is_a({}, dict), is_a(set(), set), is_a(b"", bytes))
    pair = (int, str)
    print(isinstance(3, pair), isinstance("a", pair), isinstance(2.5, pair), is_a(A(), (B, (int, A))), is_a(B(), (int, Lone)), is_a(1, ()))
    print(is_a(int, type), is_a(A, type), is_a(3, type))
    print(isinstance(3, (K, int)), isinstance(B(), (K, int)), isinstance(3.5, (K, int)))
    n = 3
    s = "text"
    f = 1.5
    t = int
    u = float
    print(isinstance(n, t), isinstance(s, t), isinstance(f, t), isinstance(f, u), isinstance(n > 1, t), both(5, t), both("q", t), both("q", str))
main()
'''

_OPERANDS = r'''
import helpm
from helpm import Base, KIND, pick
class A:
    pass
class B(A):
    def same(self, o):
        return isinstance(o, type(self))
class Reg:
    def __init__(self, cls, name):
        self.cls = cls
        self.name = name
    def takes(self, x):
        return isinstance(x, self.cls)
regs = [Reg(int, "int"), Reg(str, "str"), Reg(A, "A"), Reg((float, list), "fl")]
def which(x):
    return [r.name for r in regs if r.takes(x)]
Number = (int, float)
Maybe = A
def num(x):
    return isinstance(x, Number)
def count(xs, kind):
    n = 0
    for x in xs:
        if isinstance(x, kind):
            n += 1
    return n
def flat(xs, stop):
    out = []
    for x in xs:
        if isinstance(x, list) and not isinstance(x, stop):
            out.extend(flat(x, stop))
        else:
            out.append(x)
    return out
def make(cls):
    def check(x):
        return isinstance(x, cls)
    return check
def alt(x, other=str):
    return isinstance(x, (int, other))
def un(x):
    return isinstance(x, int | None), isinstance(x, A | str)
print(which(3), which("s"), which(B()), which([1]), which(2.5), which(None))
print(num(1), num(2.5), num("a"), num(None), num(True))
print(count([1, "a", 2, None, 2.5, A(), B()], int), count([1, "a", A(), B()], A), count(["a", "b"], str), count([1.5, 2], float))
print(flat([1, [2, [3, 4]], 5], str), flat([1, [2]], list))
print(make(A)(B()), make(int)("a"), make(str)("a"))
print(alt(1), alt("a"), alt("a", float), alt(2.5, float))
print(un(3), un(None), un("a"), un(B()))
print(B().same(B()), B().same(A()), isinstance(3, type(4)), isinstance("a", type(4)), isinstance(B(), type(A())))
print(isinstance(helpm.Derived(), KIND), isinstance(pick(1)(), Base), isinstance(helpm.Derived(), helpm.KIND), isinstance(helpm.Derived(), Base), isinstance(A(), KIND))
print(isinstance(A(), Maybe), isinstance(3, Maybe))
kinds = {"i": int, "s": str}
for k in kinds:
    print(k, isinstance(1, kinds[k]), isinstance("a", kinds[k]))
print(type(1.5) == float, type(True) is bool, type([]) == list)
F = float
G = bool
L = list
print(type(1.5) == F, type(True) == G, type([]) == L, type(1) == F)
def bad(x, cls):
    try:
        return isinstance(x, cls)
    except TypeError as e:
        return str(e)
print(bad(1, "int"), bad(1, [int]), bad(1, (int, "x")), bad("a", (int, "x")), bad(1, None))
isinstance(1, "text" + str(2))
'''

_MODULES = r'''
import helpm as hm
from helpm import Derived as Dd, Base as Bb
import collections.abc
import types
class C:
    KIND = int
    def t(self, x):
        return isinstance(x, self.KIND), isinstance(x, C.KIND)
try:
    from helpm import Derived
except ImportError:
    Derived = None
class Box:
    pass
b = Box()
b.k = Bb
print(isinstance(Dd(), Bb), isinstance(Dd(), Dd), isinstance(Bb(), Dd), isinstance(Dd(), hm.Base), isinstance(Dd(), hm.KIND), isinstance(3, hm.KIND))
print(C().t(3), C().t("a"), isinstance(Dd(), b.k), isinstance(Derived(), Bb), isinstance(Dd(), Derived), isinstance(Bb(), Derived))
def outer():
    K = Bb
    def inner(v):
        return isinstance(v, K)
    print(inner(Dd()), inner(4), [isinstance(q, K) for q in (Dd(), 1)])
outer()
for cls, v in ((int, 1), (str, "a"), (Bb, Dd()), (float, 1)):
    print(isinstance(v, cls))
print([str(x) for x in [1, "a", None, 2.0] if not isinstance(x, (str, type(None)))])
print(isinstance(int, type), isinstance(Bb, type), isinstance(Bb(), type), isinstance(outer, type), isinstance(None, type(None)), isinstance(0, type(None)))
'''

_CLASS_ATTRIBUTES = r'''
class C:
    KIND = int
    def t(self, x):
        return isinstance(x, self.KIND)
    def u(self, x):
        return isinstance(x, C.KIND)
c = C()
print(c.t(3), c.t("a"), c.u(3), c.u("a"))
def f(x):
    return isinstance(x, (int, str)), isinstance(x, list)
print(f(3), f([1]))
class D(C):
    KIND = (int, C)
    ERR = ValueError
    BASE = C
print(isinstance(1, D.KIND), isinstance("a", D.KIND), isinstance(D(), D.KIND), isinstance(D(), D.BASE), isinstance(3, D().BASE), D().t(4), D().t(c), D().t("q"))
print(C.KIND, D.BASE == C, D.ERR is ValueError, C.KIND("12") + 1)
'''

_DEFAULTS = r'''
class A:
    pass
def dflt(x, other=str, base=A, err=ValueError, b=bytes, n=None):
    print(other, base == A, err is ValueError, b, n)
    return isinstance(x, other), isinstance(x, base), isinstance(x, b)
class M:
    def m(self, x, k=int):
        return isinstance(x, k)
print(dflt("a"))
print(dflt(A()))
print(M().m(3), M().m("a"), M().m("a", str))
'''

_ALIASES = r'''
class A:
    pass
Maybe = A
print(isinstance(A(), Maybe), isinstance(3, Maybe))
def f(x):
    return isinstance(x, Maybe)
print(f(A()), f(2))
'''

_LARGE_INTEGERS = r'''
def ck(x, t):
    return isinstance(x, t)
big = 1 << 40
vals = [big, -big, 4294967296, 65537, 70000, 123456789012]
for v in vals:
    print(ck(v, int), ck(v, str), ck(v, list), isinstance(v, (str, int)))
    t = int
    print(isinstance(v, t), isinstance(v + 1, t), isinstance(v * 1.0, t))
print(ck(10 ** 25, int), ck(-(2 ** 63), int), ck(2 ** 62, int))
d = {"a": 1, 2: "b"}
for k, v in d.items():
    for t in (int, str):
        print(ck(k, t), ck(v, t), isinstance(k, t), isinstance(v, t))
'''

_UNIONS = r'''
T = int | str
print(isinstance(1, T), isinstance(2.5, T))
O = int | None
class A:
    pass
W = A | O | str if False else A | None | str
def g(x):
    U = float | A
    return isinstance(x, U), isinstance(x, O), isinstance(x, W)
print(g(1), g(None), g(A()), g("a"), g(1.5))
a = 5
b = 3
print(a | b, a | 8, {1} | {2})
'''

_EXCEPTIONS = r'''
class MyErr(ValueError):
    pass

def named():
    try:
        raise KeyError("k")
    except Exception as e:
        print(isinstance(e, KeyError), isinstance(e, LookupError), isinstance(e, Exception), isinstance(e, ValueError))
        print(type(e) is KeyError, type(e) == KeyError, type(e) is ValueError, type(e) == str, type(e).__name__)
        cls = KeyError
        print(isinstance(e, cls), isinstance(e, (ValueError, KeyError)), isinstance(e, type(e)))

def value():
    x = ValueError("q")
    print(isinstance(x, ValueError), isinstance(x, Exception), isinstance(x, LookupError))
    print(type(x) is ValueError, type(x) == str, type(x).__name__, str(x), x)
    try:
        raise x
    except RuntimeError:
        print("wrong")
    except ValueError as e:
        print("caught", isinstance(e, ValueError), type(e) is ValueError, str(e))

def derived():
    try:
        raise MyErr("m")
    except ValueError as e:
        print(isinstance(e, MyErr), isinstance(e, ValueError), isinstance(e, Exception), type(e) is MyErr)
    x = MyErr("n")
    print(isinstance(x, MyErr), isinstance(x, ValueError), type(x) is MyErr, str(x))
    try:
        raise x
    except MyErr as e:
        print("caught", isinstance(e, MyErr), type(e) is MyErr, str(e))

named()
value()
derived()
'''

PROGRAMS = [('variables', _VARIABLES),
            ('operands', _OPERANDS),
            ('modules', _MODULES),
            ('class_attributes', _CLASS_ATTRIBUTES),
            ('defaults', _DEFAULTS),
            ('aliases', _ALIASES),
            ('large_integers', _LARGE_INTEGERS),
            ('unions', _UNIONS),
            ('exceptions', _EXCEPTIONS)]


def _last_error(text):
    """The last line of a traceback; the runtime adds the frames of the C stack."""
    said = re.findall(r'^(?:Unhandled exception: )?(\w*Error\b.*)$', text, re.M)
    return said[-1] if said else ''


def _against_cpython(name, source, runtime, td):
    path = os.path.join(td, name + '.py')
    with open(path, 'w') as fh:
        fh.write(source)
    want = run_captured([sys.executable, path], cwd=td)
    c_src = compile_to_gimple(source, do_imports=True, filename=path)
    exe = os.path.join(td, name)
    with open(exe + '.c', 'w') as fh:
        fh.write(c_src)
    cc = subprocess.run(
        [find_gcc(), '-w', '-fgimple', f'-I{_RUNTIME}', '-o', exe, exe + '.c',
         runtime, '-lm'], capture_output=True, text=True,
        timeout=COMPILE_TIMEOUT_S)
    if cc.returncode:
        return cc.stderr[-2000:]
    got = run_captured([exe])
    for a, b in zip(got.stdout.splitlines() + ['(end)'],
                    want.stdout.splitlines() + ['(end)']):
        if a != b:
            return f'{a!r}, CPython {b!r}'
    if got.returncode != want.returncode:
        return f'exit {got.returncode}, CPython {want.returncode}: {got.stderr[-500:]}'
    if _last_error(got.stderr) != _last_error(want.stderr):
        return f'{got.stderr[-500:]!r}, CPython {_last_error(want.stderr)!r}'
    return ''


def main():
    failed = 0
    old = os.getcwd()
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as td:
        with open(os.path.join(td, 'helpm.py'), 'w') as fh:
            fh.write(_MODULE)
        runtime = os.path.join(td, 'runtime.o')
        subprocess.run([find_gcc(), '-w', '-c', f'-I{_RUNTIME}', '-o', runtime,
                        os.path.join(_RUNTIME, 'fire_runtime.c')], check=True,
                       timeout=COMPILE_TIMEOUT_S)
        os.chdir(td)      # the search for a sibling module starts here
        try:
            for name, source in PROGRAMS:
                why = _against_cpython(name, source, runtime, td)
                failed += bool(why)
                print(f"{'FAIL' if why else 'PASS'}  {name}" + (f': {why}' if why else ''))
        finally:
            os.chdir(old)
    print(f'{len(PROGRAMS) - failed} passed, {failed} failed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
