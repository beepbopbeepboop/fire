#!/usr/bin/env python3
"""The ORACLE's own regression suite: `myinterpreter.py` vs CPython.

Why this file exists
--------------------
`fire.py run` (the interpreter) is this project's documented oracle for "the
compiled path is wrong". Every other parity test in the tree compares the two
ENGINES against each other, which cannot catch a bug they share — and a
shared wrong answer is exactly what an interpreter bug produces. `deco`'s
`cls` binding a first ARGUMENT instead of the class, and `@deco` being
parsed and then never applied at all, were both invisible that way for as
long as they existed: the compiled path was wrong in the same direction, or
(in the decorator case) also ignored the decorator, so the diff was clean.

So this suite closes the loop: each program below is written in the subset of
syntax that is valid Mojo AND valid Python, run through BOTH
`python3 fire.py run` and `python3 <file>`, and required to produce identical
stdout AND an identical exit code. `main()` is called explicitly at the end
because CPython needs it and `fire.py run` synthesises the entry point.

Only shapes the compiled path does not support belong here. A shape BOTH
engines handle belongs in `test_runtime_diff.py`, which additionally proves
the compiled path agrees — a strictly stronger assertion, and putting it here
would throw that away.
"""
import os
import re
import subprocess
import sys
import tempfile
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
MOJO = os.path.join(HERE, 'fire.py')
TIMEOUT = 120

# name -> source, or name -> {stem: source} for a case that needs SIBLING
# MODULES. Both spellings are the same promise: valid Mojo AND valid Python,
# `main()` appended by the runner, so the program defines `main` and does not
# call it itself. A dict case is written out under BOTH extensions for every
# stem (`i_lib` becomes `i_lib.py` and `i_lib.mojo`) and the program is the
# stem `prog` — one text, two engines, and `import i_lib` resolves to
# `i_lib.py` under CPython and to `i_lib.mojo` under `fire.py run`, which is
# the only reason the dict form can exist at all. The sources are therefore
# annotation-free: `def f(v):` is a Mojo parameter list and a Python one.
CORPUS = {
    # What `from` names is the cause, what is being handled is the context.
    'raise_from_and_the_context': """
        class E(Exception):
            pass
        class V(ValueError):
            def __init__(self, code):
                super().__init__(code)
                self.code = code
        def low():
            raise ValueError("low")
        def mid(kind):
            try:
                low()
            except ValueError as e:
                if kind == 0:
                    raise E("mid") from e
                if kind == 1:
                    raise RuntimeError("real") from e
                if kind == 2:
                    raise E("none") from None
                if kind == 3:
                    raise E("plain")
                if kind == 4:
                    raise KeyError("k") from V(7)
                if kind == 5:
                    raise E("cls") from KeyError
                if kind == 6:
                    raise E from V(3)
                if kind == 7:
                    raise RuntimeError("ctx")
        def main():
            for kind in range(8):
                try:
                    mid(kind)
                except Exception as x:
                    c = x.__cause__
                    print(kind, type(x).__name__, x, "|", c is None, type(c).__name__, str(c), isinstance(c, ValueError), x.__suppress_context__)
                    print(x.__context__ is None, type(x.__context__).__name__, str(x.__context__))
            try:
                try:
                    mid(0)
                except E as x:
                    raise V(1) from x
            except V as y:
                print(y.code, y.__cause__, y.__cause__.__cause__, y.__cause__.__cause__.__cause__)
                chain = []
                while y is not None:
                    chain.append(type(y).__name__)
                    y = y.__cause__
                print(chain)
            a = E("a")
            print(a.__cause__, a.__context__, a.__suppress_context__)
            a.__cause__ = ValueError("set")
            print(a.__cause__, a.__suppress_context__)
            try:
                raise ValueError("x") from 5
            except TypeError as t:
                print(t)
            try:
                raise E("x") from "s"
            except TypeError as t:
                print(t)
    """,
    # The directory of the program is the first that is searched.
    'python_modules_beside_the_program': {
        'prog': """
            import sys, os
            import helper
            import helpers.deep
            from helper import Thing, greet
            from helpers.deep import f

            def main():
                print(helper.N, helper.Thing(3).twice(), Thing(4).twice(), greet("a"), greet())
                print(f(), helpers.deep.V, helper.deep.V, helper.__name__)
                print(sys.path[0] == os.path.dirname(os.path.realpath(sys.argv[0])))
                try:
                    import not_there
                except ImportError as e:
                    print(e)
        """,
        'helper.py': """
            import sub_helper
            from helpers import deep
            N = 7
            class Thing:
                def __init__(self, n):
                    self.n = n
                def twice(self):
                    return self.n * 2 + sub_helper.K
            def greet(name="x"):
                return "hi " + name
        """,
        'sub_helper.py': """
            K = 100
        """,
        'helpers/__init__.py': """
            from . import deep
        """,
        'helpers/deep.py': """
            V = "deep"
            def f():
                return V
        """,
    },
    # A program class derived from a Python class keeps the host class in its
    # real MRO: its methods are found, its attributes are initialized, and
    # `super()` reaches the host method. Before the fix the program class was
    # a MojoClass with the host base discarded (except for exceptions and
    # keyword-argument classes), so `Template.substitute` was not found.
    'host_class_inheritance': '''
from string import Template

class T(Template):
    def __init__(self, text, tag="t"):
        super().__init__(text)
        self.tag = tag

    def substitute(self, **kw):
        return "<" + super().substitute(**kw) + ">"

    @classmethod
    def make(cls, text):
        return cls(text, "made")

    @staticmethod
    def tag_name():
        return "T"

class U(T):
    def substitute(self, **kw):
        return "[" + super().substitute(**kw) + "]"

def main():
    t = T("a $x")
    u = U("b $y")
    print(t.substitute(x=1), t.tag, isinstance(t, Template), isinstance(t, T), type(t) is T)
    print(u.substitute(y=2), u.tag, T.make("c $z").substitute(z=3), T.tag_name())
''',
    # The same when the base class is Python code in a `.py` module beside
    # the program rather than a standard-library class.
    'a_class_inherits_from_a_module_class': {
        'host_lib.py': '''
            class Base:
                label = "base"
                def __init__(self, n):
                    self.n = n
                def describe(self):
                    return self.label + ":" + str(self.n)
                def twice(self):
                    return self.describe() + "|" + self.describe()
        ''',
        'prog': '''
            from host_lib import Base

            class Child(Base):
                label = "child"

                def describe(self):
                    return "(" + super().describe() + ")"

            def main():
                c = Child(4)
                print(c.describe(), c.twice(), isinstance(c, Base), isinstance(c, Child), Child.label)
        ''',
    },
    # `super().__init__` in an exception class, `raise` of a class, `finally`.
    'exceptions_of_a_program': '''
class AppErr(Exception):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
class Sub(AppErr):
    pass
def work(n):
    if n == 0: raise Sub(7, "zero")
    if n == 1: raise KeyError("k")
    if n == 2: return [1, 2][5]
    if n == 3: return 1 / 0
    if n == 4: return int("x1")
    return n * 1.5
def run(n):
    try:
        r = work(n)
    except AppErr as e:
        return ("app", e.code, str(e), type(e).__name__)
    except (KeyError, IndexError) as e:
        return ("look", repr(e))
    except ArithmeticError as e:
        return ("arith", str(e))
    else:
        return ("ok", r)
    finally:
        print("fin", n)
    return None
for i in range(6):
    try:
        print(run(i))
    except ValueError as e:
        print("outer", e)
def nest():
    for i in range(3):
        try:
            if i == 1: continue
            if i == 2: return "ret"
            print("body", i)
        finally:
            print("cleanup", i)
print(nest())
class Ctx:
    def __init__(self, n): self.n = n
    def __enter__(self): print("in", self.n); return self
    def __exit__(self, t, v, tb):
        print("out", self.n, t is None); return self.n == 1
with Ctx(1) as c, Ctx(2):
    print(c.n); raise ValueError("eaten")
print("end")
def main():
    print("end")
''',
    # The value a generator returns, and an object whose `__iter__` is one.
    'generators_and_trees': '''
def count(n):
    i = 0
    while i < n:
        got = yield i
        if got is not None: print("got", got)
        i += 1
    return "fin"
def outer():
    r = yield from count(2)
    print("r", r)
    yield 2.5
    yield "s"
print(list(outer()))
g = count(3); print(next(g), g.send("a"), g.send(1.5))
try: next(g)
except StopIteration as e: print("stop", e.value)
print(next(g, "dflt"))
def fib():
    a, b = 0, 1
    while True:
        yield a
        a, b = b, a + b
out = []
for x in fib():
    if x > 50: break
    out.append(x)
print(out, sum(x * x for x in out), {k: v for k, v in zip("ab", fib())})
class Tree:
    def __init__(self, v, l=None, r=None): self.v, self.l, self.r = v, l, r
    def __iter__(self):
        if self.l: yield from self.l
        yield self.v
        if self.r: yield from self.r
print(list(Tree(2, Tree(1), Tree(3.5))), sorted(Tree(2, Tree(9)), reverse=True))
def main():
    print("end")
''',
    # NotImplemented, reflected operators and the messages of the refusals.
    'operators_of_a_class': '''
class V:
    def __init__(self, x, y): self.x = x; self.y = y
    def __add__(self, o): return V(self.x + o.x, self.y + o.y) if isinstance(o, V) else NotImplemented
    def __mul__(self, k): return V(self.x * k, self.y * k)
    __rmul__ = __mul__
    def __eq__(self, o): return isinstance(o, V) and (self.x, self.y) == (o.x, o.y)
    def __hash__(self): return hash((self.x, self.y))
    def __repr__(self): return f"V({self.x!r}, {self.y})"
    def __bool__(self): return self.x != 0
    def __lt__(self, o): return self.x < o.x
    def __getitem__(self, i): return (self.x, self.y)[i]
    def __len__(self): return 2
    def __contains__(self, v): return v == self.x
    def __neg__(self): return V(-self.x, -self.y)
    def __call__(self, z=1): return self.x + z
a = V(1, 2.5); b = V("p", 3)
print(a + a, 2 * a, a * 3, -a, a == V(1, 2.5), a != b, bool(V(0, 1)), a[1], len(b), "p" in b, a(), a(4.5))
print({a: 1}[V(1, 2.5)], sorted([V(3, 0), V(1, 0)]), [*a], max(V(1, 1), V(2, 2)))
try: a + 1
except TypeError as e: print(e)
try: a - a
except TypeError as e: print(e)
c = a; c += V(1, 1); print(c, a)
def main():
    print("end")
''',
    # `else`, tuples of classes, a bare `raise` after another exception, `close`.
    'handlers_and_reraising': '''
class Base(Exception):
    def __init__(self, msg="def"):
        super().__init__(msg, 1)
        self.msg = msg
    def __str__(self): return "Base:" + self.msg
class Bad(Base, KeyError):
    pass
class K(KeyError): pass
class Empty(Exception):
    code = 5
def attempt(f):
    try: f()
    except (K, Bad) as e: return "KB", type(e).__name__, str(e), repr(e)
    except Base as e: return "base", str(e), e.args
    except Exception as e: return "ex", type(e).__name__, str(e), e.args
    else: return "fine"
def r(x): raise x
for x in (K("a"), Bad("b"), Base(), Base, Empty, Empty("q"), ValueError, ValueError("v"), KeyError("k"), OSError(2, "gone")):
    print(attempt(lambda: r(x)))
print(attempt(lambda: 0), Empty("z").code, Empty.code)
def outer():
    try:
        try: raise K("one")
        except K:
            try: raise Base("two")
            except Base as b: print("mid", b)
            raise
    except LookupError as e: print("again", e.args, type(e).__name__)
    finally: print("f1")
outer()
def exits():
    try: raise SystemExit(3)
    except SystemExit as e: return e.code
print(exits())
def swallow():
    try: raise KeyboardInterrupt
    except Exception: return "ex"
    except BaseException as e: return type(e).__name__
print(swallow())
def ret():
    try: return "body"
    except: return "caught"
    else: return "else"
    finally: print("fin")
print(ret())
for i in range(3):
    try:
        if i == 1: continue
    except ValueError: pass
    else: print("else", i)
def gen():
    try: yield 1; yield 2
    except ValueError as e: yield "v" + str(e)
    except Exception: yield "no"
    finally: print("closed")
g = gen(); next(g); print(g.throw(ValueError("x"))); g.close()
g = gen(); next(g); g.close()
ERRS = (K, ValueError)
try: raise ValueError("tuple")
except ERRS as e: print(e)
try:
    try: {}["m"]
    except KeyError as e: raise Base("from") from e
except Base as e: print(e)
assert isinstance(K("a"), KeyError) and not isinstance(K("a"), ValueError)
class E2(Exception): pass
try:
    try: raise E2("lost")
    finally: raise K("wins")
except Exception as e: print(repr(e))
def main():
    print("end")
''',
    # The order of several bases, `super()`, iteration and truth of an object.
    'inheritance_and_protocols': '''
class O:
    def hi(self): return "O"
    k = 1
class A(O):
    def hi(self): return "A" + super().hi()
class B(O):
    def hi(self): return "B" + super().hi()
    k = 2
class D(A, B):
    def hi(self): return "D" + super().hi()
print(D().hi(), D.k, D().k, [c.__name__ for c in D.__mro__[:4]])
class M:
    @classmethod
    def make(cls): return cls()
    @staticmethod
    def s(x): return x + 1
class N(M):
    @classmethod
    def make(cls):
        r = super().make()
        r.tag = "n"
        return r
print(type(N.make()).__name__, N.make().tag, N().s(2), N.s(3))
class R:
    def __init__(self, n): self.n = n
    def __radd__(self, o): return ("radd", o)
    def __rsub__(self, o): return ("rsub", o)
    def __lt__(self, o): return self.n < o.n
    def __iadd__(self, o): self.n += o; return self
    def __contains__(self, v): return v == self.n
    def __getitem__(self, i):
        if i >= 3: raise IndexError(i)
        return i * self.n
class S(R):
    def __radd__(self, o): return "S first"
class T(R):
    def __add__(self, o): return "T add"
class U(T):
    def __radd__(self, o): return "U radd"
print(1 + R(2), 2.5 - R(1), T(1) + R(1), T(1) + U(1), R(1) + S(1), U(1) + T(1))
r = q = R(4); r += 3; print(r is q, q.n, 7 in r, 8 not in r, list(r), sum(x for x in r), [*r], max(R(1), R(5)).n)
x, y, z = r; print(x, y, z, sorted([R(3), R(1)])[0].n, 7 in [R(7).n])
for bad in (lambda: R(1) * 2, lambda: 2 * R(1), lambda: R(1) <= R(2), lambda: R(1) <= 3, lambda: -R(1), lambda: R(1) - 1, lambda: len(R(1))):
    try: print(bad())
    except TypeError as e: print(e)
class Empty:
    def __len__(self): return 0
class No:
    def __bool__(self): return False
class Plain: pass
print(bool(Empty()), bool(No()), bool(Plain()), "t" if Plain() else "f", not Empty(), Empty() or 5)
print(hasattr(Plain(), "__len__"), hasattr(Empty(), "__len__"), hasattr(Plain(), "x"), hasattr(R(1), "n"))
for bad in (lambda: list(Plain()), lambda: 1 in Plain(), lambda: [*Plain()]):
    try: bad()
    except TypeError as e: print("TypeError")
print(issubclass(D, O), issubclass(O, D), issubclass(int, O), issubclass(D, (int, B)), issubclass(bool, int))
print(isinstance(D(), O), isinstance(D(), (int, B)), isinstance([], list), type(3) is int, type("a" + "b") is str, type(D()) is D, type(D()) == A)
class Chain:
    def __iter__(self):
        yield 1
        r = yield from Inner()
        yield r
class Inner:
    def __iter__(self):
        yield "i"
        return "ret"
print(list(Chain()), tuple(Chain()), dict(zip(Chain(), "abc")), ",".join(str(v) for v in Chain()))
class Cnt:
    def __init__(self, n): self.n = n
    def __iter__(self): return self
    def __next__(self):
        if self.n == 0: raise StopIteration("done")
        self.n -= 1
        return self.n
c = Cnt(2); print(next(c), next(c), next(c, "d"), list(Cnt(3)))
try: next(c)
except StopIteration as e: print(e.value, e.args, repr(e))
def g(): yield 1
i = g(); next(i)
try: next(i)
except StopIteration as e: print(e.value, e.args)
def main():
    print("end")
''',
    # `args`, `str` and `repr` of a class derived from an exception.
    'exception_arguments': '''
class E(ValueError): pass
class F(E):
    def __str__(self): return "F!"
try: raise E("x", 1)
except ValueError as e: print(e, repr(e), e.args, type(e).__name__, isinstance(e, ValueError))
try: raise F
except E as e: print(e, repr(e), e.args)
try: raise E("q")
except TypeError: print("no")
except (KeyError, E) as e: print("tuple", e)
def g():
    try: raise E("a")
    finally:
        try: raise F("b")
        except F as f: print("inner", f.args)
try: g()
except E as e: print("outer", type(e).__name__, e.args)
class N(Exception):
    def __init__(self, n): self.n = n
class Old(Exception):
    def __init__(self, m): Exception.__init__(self, m, 2); self.m = m
try: raise Old("o")
except Old as e: print(e, e.m, e.args)
try: raise N(3)
except N as e: print(e.n, e.args, str(e), repr(e))
def main():
    print("end")
''',
    # An `except`, `else` or `finally` after a body on the line before it.
    'one_line_try': '''
class E(Exception): pass
def f(n):
    try: raise E()
    except E: print("e")
    try: x = 1
    except E: print("no")
    finally: print("fin")
    try: n / 0
    except ZeroDivisionError: pass
    finally: print("f2"); print("f3")
def main():
    if f(1): pass
    elif 0: pass
    else: pass
    print("end")

main()
''',
    # Octal digits are an escape in bytes too, and a line end after a backslash
    # is none of them: both were kept as they are written.
    'bytes_escapes': r'''
def main():
    print(b"\101\0\12a\x41\377", len(b"a\
b"))
''',
    # A body on the line of its header is every statement of that line: what
    # followed an expression statement ran after the loop, or not at all.
    'one_line_bodies': '''
class A:
    def f(self, x): print("f", x); return x + 1

def g(x): print("g"); y = x * 2; return y

def main():
    print(A().f(1), g(4))
    for i in range(2): print(i); print("in")
    n = 0
    while True: n += 1; print("w"); break
    if n: print("a"); print("b")
    if not n: print("never"); print("nor this")
    elif n > 5: print("no"); print("no")
    else: print("c"); print("d")
    try: n = 5; raise ValueError("v")
    except ValueError as e: print("caught", e); n += 1
    else: print("no"); n = 0
    finally: print("fin"); n += 1
    for i in range(2): n += i
    else: print("done", n)
    print("end")

main()
''',
    # A loop's `else` runs unless the loop was left by `break`; the interpreter
    # never ran one.
    'loop_else': '''
def main():
    n = 0
    while n < 2:
        n += 1
    else:
        print("while else", n)
    for i in range(3):
        if i == 1:
            break
    else:
        print("not this")
    for i in []:
        pass
    else:
        print("empty")
    for i in range(3):
        for j in range(2):
            if j == 0:
                continue
            print(i, j)
        else:
            print("inner else")
            if i == 1:
                break
    else:
        print("nor this")
    for i in range(2):
        for j in range(2):
            if j == i:
                break
        else:
            return "no"
    else:
        return "returned"

print(main())
''',
    # A `try`'s `else` runs when the body raised nothing, and `raise` of a
    # user's class instantiates it before raising, as `raise E()` does. The
    # interpreter dropped the `else` body entirely, and handed a MojoClass to
    # the handler matcher where an instance is needed, so `except E` missed it.
    'try_else_and_raised_class': '''
class E(Exception):
    pass


def f():
    try:
        raise E
    except E:
        print("caught class")


def g():
    try:
        pass
    except ValueError:
        print("no")
    else:
        print("try else")
    try:
        raise ValueError("v")
    except ValueError:
        print("handled")
    else:
        print("no else")
    try:
        try:
            pass
        except ValueError:
            print("not the else's handler")
        else:
            raise ValueError("from else")
    except ValueError:
        print("outer caught the else's raise")
    print("after")


def main():
    f()
    g()
    print("end")

main()
''',
    # `@classmethod` binds the CLASS. The interpreter had no classmethod
    # support at all: `Paths.who()` returned the raw unbound function, so the
    # call bound the first real ARGUMENT to `cls` — `Paths.gen(5)` made
    # `cls == 5` and `cls.tag` raised "'int' object has no attribute 'tag'".
    # The compiled path passes a receiver correctly, so the two engines
    # disagreed here and the interpreter was the wrong one.
    "classmethod_binds_the_class": '''\
class Paths:
    tag = 7

    @classmethod
    def who(cls):
        return cls.tag

    @classmethod
    def gen(cls, n):
        yield cls.tag
        yield n

def main():
    print(Paths.who())
    print(Paths().who())
    for v in Paths.gen(5):
        print(v)
''',
    # A function value answers its source name as `__name__`, and an
    # explicit assignment over it (the `functools.wraps` shape) sticks.
    # The interpreter refused the read outright (`'MojoFunction' object
    # has no attribute '__name__'`); the compiled path already answered
    # the noted source name, so the two engines disagreed and CPython is
    # the one they both claim to match.
    # `__qualname__` (the same source name at top level) refused the
    # same way, and `__doc__` answered the `MojoFunction` HOST class's
    # docstring instead of CPython's None for a docstring-less function
    # -- both fixed with `__name__`'s arm (round 9 of the GPU offload
    # validation lane, whose kernel code reads all three).
    "function_name_attribute": '''\
def deco(f):
    def wrapper(x):
        return f(x) + 1
    wrapper.__name__ = f.__name__
    wrapper.__qualname__ = f.__qualname__
    return wrapper

@deco
def base(x):
    return x * 2

def plain(x):
    return x + 1

def main():
    print(base.__name__)
    print(plain.__name__)
    print(base(10))
    f = plain
    f.__name__ = "renamed"
    print(f.__name__)
    print(getattr(plain, "__name__"))
    print(plain.__qualname__)
    print(base.__qualname__)
    print(plain.__doc__)
    print(getattr(plain, "__qualname__"))
    print(getattr(plain, "__doc__", "MISS"))
    f.__qualname__ = "renamed_qual"
    f.__doc__ = "docs"
    print(f.__qualname__)
    print(f.__doc__)
''',
    # An inherited classmethod rebinds `cls` to the SUBCLASS, and a
    # classmethod generator delegating with `yield from cls.<sibling>` is the
    # exact shape `Lib/importlib/resources/readers.py` needs
    # (`_candidate_paths` doing `yield from cls._resolve_zip_path(...)`).
    "classmethod_inheritance_and_delegation": '''\
class Base:
    tag = "base"

    @staticmethod
    def suffix(p):
        yield p + "!"
        yield p + "?"

class Child(Base):
    tag = "child"

    @classmethod
    def gen(cls, n):
        yield cls.tag
        yield from Base.suffix(str(n))

def main():
    print(Base.tag)
    print(Child.tag)
    for v in Child.gen(1):
        print(v)
''',
    # A plain `@decorator` is `f = deco(f)`, applied BOTTOM-UP. The
    # interpreter parsed `FunctionDef.decorators` and then never read it, so
    # every decorated function was registered raw. Silently wrong, not a
    # refusal: the program ran and returned the undecorated result.
    #
    # Stacked (`@a` over `@b`) and parameterised (`@tag("A")`, which is
    # `tag("A")(f)` — TWO evaluations, not one) are the two spellings a
    # first implementation gets wrong, so both are here.
    "decorators_applied_bottom_up": '''\
def wrap(f):
    def inner(x):
        return f(x) * 2
    return inner

def tag(name):
    def apply(f):
        def inner(x):
            return name + ":" + str(f(x))
        return inner
    return apply

@wrap
def dbl(x):
    return 21

@tag("A")
def one(x):
    return 1

@tag("B")
@wrap
def two(x):
    return 5

def main():
    print(dbl(3))
    print(one(3))
    print(two(3))
''',
    # A decorator on a METHOD, and on a `@staticmethod` method: the receiver
    # binding is keyed by NAME, so replacing the method value must not
    # disturb it.
    "decorators_on_methods": '''\
def deco(f):
    def inner(self, x):
        return f(self, x) * 10
    return inner

def sdeco(f):
    def inner(x):
        return f(x) + 100
    return inner

class C:
    @deco
    def m(self, x):
        return x + 1

    @staticmethod
    @sdeco
    def s(x):
        return x + 2

def main():
    c = C()
    print(c.m(1))
    print(C.s(1))
''',
    # A decorator reached through an imported MODULE (`@d_lib.twice`) is an
    # attribute of the module binding, not a variable whose name has a dot in
    # it. The parser stores the spelling as the single string "d_lib.twice",
    # and the interpreter evaluated that string as a bare `IdentExpr`, so it
    # raised `name 'd_lib.twice' is not defined` — on the engine that is the
    # documented oracle. The compiled path applies the decorator (the
    # `from d_lib import twice` spelling was fixed there; the dotted spelling
    # is `test_gimple.py`'s
    # `decorator_from_an_imported_module_is_applied_at_runtime`), so before
    # this case the two engines disagreed and CPython was on the compiled
    # side.
    "decorator_reached_through_an_imported_module": {
        'd_lib': '''\
def twice(f):
    def wrap(x):
        return f(x) * 2
    return wrap

def scale(k):
    def apply(f):
        def wrap(x):
            return f(x) * k
        return wrap
    return apply
''',
        'prog': '''\
import d_lib

@d_lib.twice
def step(x):
    return x + 1

@d_lib.scale(3)
def tripled(x):
    return x + 1

def main():
    print(step(7))
    print(tripled(7))
''',
    },
    # Compile-time-only decorator names must NOT be applied as runtime
    # decorators: `@staticmethod` selects a binding rule, it is not a
    # function to call. Applying it would be a NameError at class-definition
    # time.
    "compile_time_decorators_are_not_applied": '''\
class K:
    @staticmethod
    def s(x):
        return x + 1

    @classmethod
    def c(cls, x):
        return x + 2

def main():
    print(K.s(1))
    print(K.c(1))
    print(K().s(1))
''',
    # `.get()` on a `dict | dict`: the oracle was already right here (Python
    # dicts), but it is in this file because the COMPILED path lost the value
    # type and silently returned the stored pointer's bits — and this case is
    # what a reader consults to see which engine is expected to be right.
    "dict_union_get": '''\
def main():
    a = {"A": "1"}
    b = {"B": "2"}
    m = a | b
    print(m.get("A"))
    print(m.get("B"))
    print((a | b).get("B"))
    print(m.get("A", "dflt"))
''',
    # A USER-DEFINED function handed to a builtin as a CALLBACK. The
    # interpreter's `MojoFunction.__call__` demanded the interpreter as a
    # first POSITIONAL argument, so every caller had to volunteer it —
    # `Interpreter.invoke` does, and a builtin cannot. `sorted([1,2,3],
    # key=lambda a: -a)` therefore ran `_invoke` with the callee's first real
    # ARGUMENT in the interpreter's slot and died with
    # "AttributeError: 'int' object has no attribute 'scope'". `sorted(key=k)`
    # with a `def`, `min`/`max(key=)` (which additionally IGNORED the key
    # entirely), `map(f, xs)`, a `list.sort(key=)`, a generic
    # `f(*args)`, and a `__call__`-on-the-instance callback are all here
    # because they are all the same hole reached from a different direction.
    "user_function_as_a_builtin_callback": '''\
class Callable:
    def __init__(self, n):
        self.n = n

    def __call__(self, a):
        return a + self.n


def by_neg(a):
    return -a


def main():
    print(sorted([1, 2, 3], key=lambda a: -a))
    print(sorted([1, 2, 3], key=by_neg))
    print(sorted([3, 1, 2], key=abs))
    print(min([3, 1, 2], key=lambda a: -a))
    print(max([3, 1, 2], key=lambda a: -a))
    print(min([3, 1, 2]))
    print(max([3, 1, 2]))
    print(list(map(lambda a: a + 1, [1, 2])))
    xs = ["bb", "a", "ccc"]
    xs.sort(key=len)
    print(xs)
    var = lambda *a: len(a)
    print(var(1, 2))
    kw = lambda **k: len(k)
    print(kw(a=1, b=2))
    print(sorted([1, 2, 3], key=Callable(10)))
''',
    # A list/set/dict comprehension is its OWN SCOPE in Python 3: its `for`
    # target binds nothing in the enclosing body, so the trailing `G` in
    # `shadowed` is still the module's 5 and the answer is 6.
    # `eval_Comprehension` evaluated those in the CURRENT scope — its own
    # docstring called it a "known minor fidelity gap" — so this printed 3,
    # and it was the only engine that did: both formal images print 6
    # (`test_formal_globals.py`), which is the direction that matters, because
    # the interpreter is the engine every other parity test treats as the
    # reference.
    #
    # This is in the ORACLE and not in `test_runtime_diff.py` on purpose. The
    # compiled path had the same defect by a different mechanism — it allocated
    # the comprehension's target as a plain local of the enclosing function, so
    # that local shadowed the module global for the rest of the body, and it
    # printed 3 too — which is why an engine-vs-engine case would have sat red
    # here. That half is fixed now (`_compr_bind_target` asks
    # `module_shared.bare_global_read_plan`, the decision `_lower_IdentExpr`
    # makes, whether the target name is already bound) and the compiled spelling
    # is `test_runtime_diff.py`'s
    # `comprehension_target_does_not_shadow_a_module_constant`. This case stays
    # in the oracle anyway: a third opinion is what catches a bug both engines
    # share, and that is not a property of when the case was written.
    #
    # The last arm is the control in the direction that matters: a plain `for`
    # loop's target DOES bind in the enclosing scope (Python has no loop
    # scope), so `execute_ForStmt`'s simplification is correct and must not be
    # "fixed" along with the comprehension.
    "a_comprehension_does_not_shadow_a_module_constant": '''\
G = 5

def shadowed(rows):
    out = [G for G in rows]
    return G + out[0]

def shadowed_set(rows):
    out = {k for k in rows}
    return len(out)

def shadowed_dict(rows):
    out = {k: k for k in rows}
    return len(out)

def shadowed_local():
    t = "outer"
    lst = [t for t in ["c", "d"]]
    return t + str(lst)

def loop_target_still_binds():
    m = 3
    acc = []
    for m in [1, 2]:
        acc = acc + [m]
    return acc + [m]

def main():
    print(shadowed([1, 2]))
    print(shadowed_set([1, 2, 2]))
    print(shadowed_dict(["a"]))
    print(shadowed_local())
    print(loop_target_still_binds())
''',
    # A module object is a LIVE VIEW of the module's scope, and it used to be a
    # `SimpleNamespace` SNAPSHOT of it taken when the module body finished. So a
    # name the module's own code assigns had two homes: `i_lib.get_it()` read
    # the live scope and answered 9, while `i_lib.G` read the copy and answered
    # the value from before `setg` ran — two reads of one module disagreeing
    # inside one program, with no error and no diagnostic, and `G = v` looking
    # like it had done nothing. CPython answers 9 and 9.
    #
    # This is the shape `test_runtime_diff.py` structurally CANNOT see, which is
    # why it is here: that suite compares the two ENGINES, and the compiled
    # path had this bug too (a module global a module writes was published as
    # a constant, `FORMAL_module_state_no_storage.md (deleted)` §(2)) — so a
    # diff between them was clean while both were wrong. This case is the third
    # opinion.
    #
    # The last two lines are the directions that had no home at all: an
    # assignment THROUGH the module object (`i_lib.G = 21`, CPython's rule) used
    # to create a fourth home — an attribute on the snapshot that no function
    # ever read — and `hasattr` on a name the module does not have must still be
    # a `False` and not an auto-stubbed 0.
    "module_object_is_a_live_view_of_the_module_scope": {
        'i_lib': '''\
G = 5

def setg(v):
    global G
    G = v

def get_it():
    global G
    return G
''',
        'prog': '''\
import i_lib

def main():
    print(i_lib.get_it())
    i_lib.setg(9)
    print(i_lib.get_it())
    print(i_lib.G)
    i_lib.G = 21
    print(i_lib.get_it())
    print(hasattr(i_lib, "nope"))
''',
    },

    # A SEQUENCE target unpacks a `str` item, and iterating a DICT hands the
    # target a KEY — which is a `str`. So `for k, *vs in {"abc": 1}` prints
    # `a ['b', 'c']` in CPython and the interpreter printed `abc []`: it
    # exempted `str` from the unpack and bound the whole key to `k` with an
    # empty remainder. A wrong answer on the shape this project's OWN dict
    # iteration produces, and a silent one — exit 0 and a plausible line.
    #
    # The rows are the shapes the same exemption was wrong for, measured against
    # CPython 3.14: `for k, v in {"ab": 1}` binds `a b` there and used to bind
    # `k` alone and leave `v` undefined, so the program died later with
    # `NameError: v` at the USE SITE rather than at the statement that failed to
    # bind it. The comprehension is here because it reaches the same binder
    # through a different call site, and `for k in {"abc": 1}` is the CONTROL: a
    # single name does NOT unpack, which is CPython's rule and the one an
    # unconditional `list(value)` would break. `x, y = "ab"` is the same rule on
    # the ASSIGNMENT side, which reaches the same two helpers.
    "a_sequence_target_unpacks_a_string_item": '''\
def main():
    for k, *vs in {"abc": 1}:
        print(k, vs)
    for k, v in {"ab": 1}:
        print(k, v)
    for k in {"abc": 1}:
        print(k)
    for (a,) in {"a": 1}:
        print(a)
    print([(k, vs) for k, *vs in {"abc": 1}])
    print([(k, v) for k, v in {"ab": 1}])
    x, y = "ab"
    print(x, y)
    for k, *vs in [[1, 2, 3]]:
        print(k, vs)
''',
    # The named escapes `\uXXXX`/`\UXXXXXXXX`/`\N{…}` and a multi-digit octal
    # run: the shared decoder (`fire_compiler.decode_c_escapes`) left all four
    # verbatim, so `len("\u00e9")` was 6 where CPython makes 1. CPython is the
    # oracle outright — this is plain Python, no Mojo-only syntax. Spelled RAW
    # so the test file's own parser does not pre-decode the corpus source.
    "named_escapes_and_octal_decode": r'''
def main():
    print(len("\u00e9"), len("\U0001F600"), len("\N{LATIN SMALL LETTER E WITH ACUTE}"))
    print(len("\101"), "\101", "\0" == "\x00")
    print("a\u00e9b")
''',
    # A user struct with `__iter__`/`__next__` is an iterator to BOTH
    # `next(c)` and `for x in c`. The interpreter's `next` builtin is
    # CPython's, which looks `__next__` up on the TYPE, and MojoInstance only
    # forwards attribute reads, so `next(c)` raised "'MojoInstance' object is
    # not an iterator" and `for x in c` fell through to `__getitem__` and died
    # with KeyError: 0. The exhaustion signal is `raise StopIteration`, a
    # bare exception CLASS, which the interpreter used to stash as a Mojo
    # value instead of raising. The factory case pins that the receiver's
    # value is the same whether it came from a constructor or a call.
    "user_iterator_struct_next_and_for": '''\
class Counter:
    def __init__(self, start, stop):
        self.i = start
        self.stop = stop

    def __iter__(self):
        return self

    def __next__(self):
        if self.i >= self.stop:
            raise StopIteration
        v = self.i
        self.i = v + 1
        return v

def make(a, b):
    return Counter(a, b)

def main():
    c = Counter(5, 8)
    print(next(c))
    print(next(c))
    print(next(Counter(9, 10)))
    print(next(make(1, 1), "done"))
    for x in Counter(1, 4):
        print(x)
    print([x * 2 for x in Counter(1, 4)])
    print(list(Counter(1, 4)))
    print(tuple(Counter(1, 4)))
    print(sum(Counter(1, 4)))
    print(sorted(Counter(1, 4), reverse=True))
    print(list(enumerate(Counter(1, 4))))
    print(list(zip(Counter(1, 4), Counter(5, 9))))
    print(max(Counter(1, 4)), min(Counter(1, 4)))
    print(any(Counter(0, 3)), all(Counter(1, 4)))
    print(max(3, 7))
    print(list(map(lambda x: x * 10, Counter(1, 4))))
    print(list(filter(lambda x: x > 1, Counter(1, 4))))
    try:
        list(reversed(Counter(1, 4)))
    except TypeError as e:
        print(e)
''',
    
    # A class's own `__str__` / `__repr__` must be called by `str()`, `print()`
    # and `repr()`. The interpreter's MojoInstance only consulted Mojo's
    # `write_to` / `write_repr_to`, so these printed `<Item instance>`.
    # CPython's `str()` prefers `__str__`, then falls back to `__repr__`.
    "python_str_and_repr_dunders_are_called": '''\
class Item:
    def __init__(self, n):
        self.n = n

    def __str__(self):
        return "I" + str(self.n)

    def __repr__(self):
        return "Item(" + str(self.n) + ")"

class OnlyRepr:
    def __init__(self, n):
        self.n = n

    def __repr__(self):
        return "R" + str(self.n)

def main():
    print(str(Item(1)))
    print(Item(1))
    print(repr(Item(2)))
    print(str(OnlyRepr(3)))
    print(repr(OnlyRepr(4)))
''',
    # INTEGER OVERFLOW rows — the interpreter int64-wrap divergence, fixed
    # 2026-12-06 (pinned by test_runtime_diff's `int_overflow_unbounded`
    # row): the interpreter used to WRAP `+ - * ** & | ^ <<` (and unary
    # `- ~`) to signed int64 — `2 ** 100` printed 0, `3 ** 40` printed the
    # wrapped residue, `1 << 63` printed INT64_MIN — while `//`, `%` and
    # `>>` beside them stayed bare Python. Integer arithmetic is unbounded
    # here (CPython semantics); these rows pin the interpreter against the
    # oracle. They live HERE rather than in test_runtime_diff because the
    # COMPILED path used to be wrong on the shift and INT64_MIN//-1 rows —
    # that gap landed 2026-12-06 (kind-dispatched shift helpers + the
    # -1-divisor guards), and the same shapes now also run three-engine in
    # test_runtime_diff's int_overflow_unbounded. The `~(2 ** 40)` row
    # stays interpreter-only: it was parked here while the compiled path
    # was wrong on `~` of a bignum (fixed 2026-12-07, f0556ffb3 — the
    # kind-dispatched helpers; the compiled path answers `~(2 ** 40)` and
    # `~(2 ** 100)` exactly now, and the three-engine int_overflow_unbounded
    # row already pins the `~` family). Per this file's
    # own guidance, a shape the compiled path does not (yet) handle belongs
    # here; promote rows to runtime_diff as those bugs land. The `+ - * **`
    # rows, where both engines were already right, are pinned there instead
    # (int_overflow_unbounded).
    "int_overflow_unbounded_shifts_and_div_m1": '''\
def main():
    print(1 << 63)
    print(1 << 64)
    print((-9223372036854775807 - 1) // -1)
    print((-9223372036854775807 - 1) % -1)
    print(2 ** 100)
    print(3 ** 40)
    x = 1
    for _ in range(40):
        x = x * 3
    print(x)
    print(-(2 ** 63))
    print(~(2 ** 40))
''',
    # `index` on a MISS raises ValueError in CPython; the compiled path used to
    # answer -1 with exit 0; the fix is mojo_index_or_raise.
    # The interpreter always raised, so this is the case where the two engines
    # disagreed and the compiled one was wrong. `find` keeps answering -1 in
    # the same program, so the split between the two is pinned too.
    "index_miss_raises_and_find_answers_minus_one": '''\
def main():
    lst = [1, 2, 3]
    try:
        print(lst.index(9))
    except ValueError:
        print("list miss raised")
    s = "abc"
    try:
        print(s.index("z"))
    except ValueError:
        print("str miss raised")
    print(s.find("z"))
    print(lst.index(2))
''',
    # `rindex` on a MISS raises ValueError in CPython, as `index` does; the
    # compiled path answered -1 (it shared rfind's helper). `rfind` keeps -1.
    "rindex_miss_raises_and_rfind_answers_minus_one": '''\
def main():
    s = "abcabc"
    try:
        print(s.rindex("z"))
    except ValueError:
        print("str rindex miss raised")
    print(s.rfind("z"))
    print(s.rindex("b"))
''',
    # A condition that STARTS with a variable named `case` is an ordinary
    # condition, not Mojo's `if case <pattern> = <value>:` form: `_parse_if_cond`
    # took the name alone as the discriminator and expected ASSIGN after the
    # pattern, so every `if case...:` below was refused at its colon with
    # "Expected ASSIGN got COLON" (step-22 verdicts chunk b, rows 12-16 --
    # five test drivers, each dead at its first `if case...:`). The form is
    # now told apart by a depth-0 `=` before the header's colon; the genuine
    # pattern form is pinned in INTERPRETER_ONLY below.
    "case_named_variable_in_conditions": '''\
class Case:
    oracle = ("value", 1)
    refusal = ""
    _raises = None
    n = 0


def main():
    case = Case()
    if case.oracle[0] != "value":
        print("skip")
    elif case.oracle[0] == "value":
        print("keep")
    if case.refusal:
        print("refused")
    else:
        print("clear")
    if case._raises is not None:
        print("raises")
    else:
        print("no raises")
    while case.n < 2:
        case.n = case.n + 1
    print(case.n)
    d = {"result": "str"}
    if d.get("result") == "ptr":
        print("ptr")
    elif d.get("result") in ("str", "ptr"):
        print("in")
    case = ""
    if case == "":
        print("empty")
''',
    # A `*args` pack is a TUPLE in CPython (`()` / `(1, 2)` / `(9,)`), and
    # the interpreter bound it to a plain list (`[]` / `[1, 2]` / `[9]`):
    # repr used brackets, the one-element case had no trailing comma, and
    # equality against a tuple literal / the sequence protocol came from a
    # different type. The compiled path already marks the pack as a tuple
    # (`mojo_mark_as_tuple`), so the interpreter was the odd engine out.
    # Exercises the operations the corpus can express on the pack: len,
    # repr via print, indexing, iteration, and equality with a literal tuple.
    "varargs_pack_is_a_tuple": '''\
def f(*extra):
    print(len(extra), extra)
    print(extra == (1, 2))
    print(extra == (9,))
    if len(extra) > 0:
        print(extra[0])

def total(*nums):
    s = 0
    for n in nums:
        s = s + n
    return s

def main():
    f()
    f(1, 2)
    f(9)
    print(total())
    print(total(1, 2, 3))
''',
}

# Shapes CPython CANNOT EXPRESS, so the corpus above cannot hold them: a
# bracketed parameter list is Mojo syntax, and `python3 prog.py` is a
# SyntaxError on it. Each program below is run through the interpreter
# ALONE and asserted against its declared semantics (`main()` is still
# appended by the runner, so the programs define it and do not call it).
#
# These are the interpreter's own regressions — bugs/CODEGEN_interpreter_
# evaluates_a_keyword_bracket_call_as_a_subscript.md being the one that
# added the table. The compiled path is deliberately NOT asserted on the
# same programs: it drops a bracketed call to a function with no RUNTIME
# parameters to a literal 0 on every pipeline
# (CODEGEN_bracket_call_to_a_runtime_paramless_function_is_a_zero, fixed),
# so a two-engine diff here would be pinning the wrong answer on one side.
#
# name -> (source, expected stdout).
INTERPRETER_ONLY = {
    # A keyword bracket is a CALL's parameter binding, not a subscript. The
    # parser keeps `f[T=Int, y=5]`'s elements in SubscriptExpr.attrs and
    # leaves `index` as the empty-subscript placeholder IntLiteral(0), and
    # the interpreter used to evaluate that placeholder — binding the
    # callee's FIRST comptime parameter to 0 and dropping the rest, so this
    # printed 0 instead of 5.
    "keyword_bracket_binds_comptime_params_by_name": ('''\
def f[T, y=0, *, linux=0]():
    return y

def main():
    print(f[T=Int, y=5]())
''', '5\n'),
    # A parameter the bracket does not supply comes from its DECLARED
    # default (`y=0`), which is why the same program answers 0 rather than
    # None here. Both the keyword and the bare-positional spellings.
    "comptime_param_default_applies_when_the_bracket_omits_it": ('''\
def f[T, y=0, *, linux=0]():
    return y

def main():
    print(f[T=Int]())
    print(f[3, 9]())
''', '0\n9\n'),
    # A bracket that MIXES a keyword and a positional element, with the
    # positional parameter sitting BETWEEN the two keywords: `std/sys/
    # info.mojo`'s platform_map, whose flags std/io/file.mojo ORs into the
    # open(2) call.
    "mixed_keyword_and_positional_bracket_fills_in_order": ('''\
def platform_map[T: DType, operation, *, linux=0, macos=0]():
    print(operation, linux, macos)

def main():
    platform_map[T=Int, "O_APPEND", linux=1024, macos=8]()
''', 'O_APPEND 1024 8\n'),
    # The same binding on a METHOD, where the receiver has to survive it —
    # `Dict.mojo`/`counter.mojo`'s `self.body[f_key=show_k]()`. The bracket
    # used to answer the bound method itself (`BoundMethod.__getitem__`),
    # so every bracketed argument was dropped and the body's `f_key` was
    # None.
    "method_keyword_bracket_binds_comptime_params": ('''\
def show(k):
    print("show", k)

class P:
    def __init__(self, k):
        self.k = k

    def body[f_key](self):
        f_key(self.k)

    def go(self):
        self.body[f_key=show]()

def main():
    P(3).go()
''', 'show 3\n'),
    # A positional bracket on a bound method binds its comptime parameter by
    # position, the way `f[3]()` does for a free function. The bracket used to
    # answer the bound method itself (`BoundMethod.__getitem__`), so every
    # positional bracket item was dropped and the body read None.
    "method_positional_bracket_binds_comptime_params": ('''\
class P:
    def f[x: Int](self) -> Int:
        return x

    def go(self) -> Int:
        return self.f[3]()

def main():
    print(P().go())
''', '3\n'),
    # An unbindable comptime parameter is an honest error naming it. The
    # bracket is the only place such a parameter's value can come from, so
    # binding None (which is what an unbindable one used to do) is a wrong
    # answer rather than a default. The refusal is the modular compiler's
    # `failed to infer parameter 'U' of 'h'` diagnostic (no Python class name
    # in it), which is why `check_interp_only` names this want in
    # REFUSAL_WANTS rather than reading an exception class off it.
    "unbindable_comptime_parameter_is_refused_by_name": ('''\
def h[T, U]():
    return 1

def main():
    print(h[T=Int]())
''', 'failed to infer parameter'),
    # A call that does not supply a REQUIRED parameter is an arity error, and
    # it used to be a body run with that parameter bound to `None`: the
    # interpreter's own error here was `unsupported operand type(s) for +:
    # 'int' and 'NoneType'`, raised from inside `add`'s body, one call away
    # from the mistake. CPython raises `add() missing 1 required positional
    # argument: 'b'` for the identical text, which is why the interpreter's
    # wording is CPython's (see `MojoFunction._invoke`).
    #
    # There is no bracket in this program on purpose: the bracket was never
    # the defect. It is how the defect was FOUND
    # (`add[2, 5](x)` on a non-generic `add`), and the two cases below are
    # the two halves of it — this one is the root cause, the next is the
    # bracket on top.
    "missing_required_argument_is_an_arity_error": ('''\
def add(a: Int, b: Int) -> Int:
    return a + b

def main():
    print(add(10))
''', 'TypeError'),
    # A specialization item with no declared comptime parameter to bind it is
    # refused rather than dropped. `dict(zip(comptime_params, values))` stops
    # at the shorter side, so both items were discarded, the call went on as
    # `add(x)`, and the root cause above produced the `NoneType` crash. A
    # specialization is a type-level claim, so an item the declaration cannot
    # hold is a program whose own signature refutes it — and CPython refuses
    # the same subscript outright ('function' object is not subscriptable).
    "a_bracket_item_with_no_parameter_to_bind_is_refused": ('''\
def add(a: Int, b: Int) -> Int:
    return a + b

def main():
    print(add[2, 5](10))
''', 'TypeError: add[...] supplies 2 specialization argument'),
    # A sequence target's ARITY is checked, and both refusals are CPython's
    # wording INCLUDING the part that reads like an oversight: a `str` item
    # says `(expected 1)` with no count and a sequence item says
    # `(expected 1, got 2)`. Both measured on CPython 3.14, and the interpreter
    # now reproduces both — it reproduced NEITHER before, because `zip`
    # truncated to the shorter side, so `for a, b in [(1, 2, 3)]` printed `1 2`
    # and `for a, b in [(1,)]` bound `a` and left `b` UNBOUND, dying at the USE
    # SITE with `NameError: b`.
    #
    # These four are here rather than in `CORPUS` because a program CPython
    # raises on exits non-zero there and `check` requires the reference to run,
    # which is the whole reason the value half of this rule is over there.
    # `[(1, 2, 3)]` into two targets: a SEQUENCE item, so the count is in the
    # message. It used to print `1 2` — a wrong answer, exit 0.
    "a_sequence_target_with_too_many_values_is_refused": ('''\
def main():
    for a, b in [(1, 2, 3)]:
        print(a, b)
''', 'ValueError: too many values to unpack (expected 2, got 3)'),
    # The same arity error with ONE target, where the old reading bound `a` to
    # `1` and looped, printing a line per element of the item.
    "a_one_slot_target_over_two_values_is_refused": ('''\
def main():
    for (a,) in [(1, 2)]:
        print(a)
''', 'ValueError: too many values to unpack (expected 1, got 2)'),
    # A `str` item, and CPython omits the count for one: measured the same day,
    # `for a, b in {"abc": 1}` is `(expected 2)` while `for (a,) in [(1, 2)]` is
    # `(expected 1, got 2)`. The `str` arm of the binder is what hands a dict KEY
    # to the target, so this is the arity error for the same shape as the case
    # above it, and the "not enough" arm of the same rule always carries the
    # count (`for a, b in "ab"` is `expected 2, got 1`).
    "a_sequence_target_over_a_string_key_states_no_count": ('''\
def main():
    for k, v in {"abc": 1}:
        print(k, v)
''', 'ValueError: too many values to unpack (expected 2)'),
    # A non-iterable item, which used to be wrapped in a one-element list and so
    # printed `1 2`, `2 2`, `3 2` — three wrong answers out of one loop.
    "a_sequence_target_over_a_scalar_is_refused": ('''\
def main():
    for a, b in [1, 2, 3]:
        print(a, b)
''', 'TypeError: cannot unpack non-iterable int object'),
    # …and the refusal must not fire on a bracket that DOES fit, including
    # through a function VALUE, which is the shape
    # `std/algorithm/backend/tile.mojo`'s `workgroup_function[size](x, y)`
    # reaches the interpreter by: a builtin holding the callable invokes it
    # directly, so this is the same binding with no call site to lean on.
    "a_bracket_that_fits_still_binds_through_a_function_value": ('''\
def widen[x: Int](a: Int, b: Int) -> Int:
    return a * 100 + b + x

def call_it(f, a: Int, b: Int) -> Int:
    return f(a, b)

def main():
    print(widen[3](5, 7))
    print(call_it(widen[3], 5, 7))
''', '510\n510\n'),
    # Python 3.15 adds `frozendict` as a builtin immutable mapping type.
    # The interpreter must expose it and preserve CPython's behavior/repr.
    # (The empty one repr's as `frozendict()` on 3.15.2 -- the old
    # `frozendict({})` snapshot predates the host frozendict.)
    "frozendict_builtin_basic": ('''\
def main():
    d = frozendict({"b": 2, "a": 1})
    print(len(d))
    print(d["a"])
    print(d.get("c", 9))
    print("a" in d)
    print("z" in d)
    print(list(d))
    print(list(d.keys()))
    print(list(d.values()))
    print(list(d.items()))
    e = frozendict(a=3)
    print(e["a"])
    print(frozendict())
    print(frozendict(d))
    print(d == frozendict({"b": 2, "a": 1}))
''', '2\n1\n9\nTrue\nFalse\n[\'b\', \'a\']\n[\'b\', \'a\']\n[2, 1]\n[(\'b\', 2), (\'a\', 1)]\n3\nfrozendict()\nfrozendict({\'b\': 2, \'a\': 1})\nTrue\n'),
    # `==`, `!=`, `in` and set membership ignored a struct's own `__eq__`/
    # `__hash__` (Python identity fell through), and a `@dataclass` had no
    # synthesized value equality at all: two equal Tokens were two set members,
    # and `x in s` answered False. Both now follow CPython's rules.
    "dataclass_eq_and_set_membership": ('''\
from dataclasses import dataclass


@dataclass(slots=True, frozen=True)
class Token:
    kind: str
    text: str
    begin: tuple[int, int]


@dataclass
class Box:
    value: int


class Pair:
    first: int
    second: int

    def __init__(self, first: int, second: int):
        self.first = first
        self.second = second

    def __eq__(self, other):
        return self.first == other.first

    def __hash__(self):
        return hash(self.first)


def main():
    a = Token("I", "foo", (1, 2))
    b = Token("I", "bar", (2, 2))
    c = Token("I", "foo", (1, 2))
    print(a == c, a == b, a != b, a != c)
    calls = {a}
    print(b in calls, c in calls)
    print(c in [b, a])
    print(hash(a) == hash(c))
    x = Box(3)
    print(x == Box(3), x == Box(4), x == 3)
    try:
        print(hash(x))
    except TypeError:
        print("unhashable")
    p = Pair(1, 9)
    q = Pair(1, 5)
    print(p == q, p in {q})
    print(p != Pair(2, 9))
''', 'True False True False\nFalse True\nTrue\nTrue\nTrue False False\nunhashable\nTrue True\nTrue\n'),
    # The genuine `if case <pattern> = <value>:` form still parses as a
    # MatchCaseIf after the discriminator stopped keying on the name `case`
    # alone (see `case_named_variable_in_conditions` in CORPUS): a `_`
    # pattern matches any value, so the then-body runs. CPython cannot
    # express the form at all, hence this table.
    "match_case_if_wildcard_still_parses": ('''\
def main():
    x = 3
    if case _ = x:
        print("matched")
    else:
        print("no")
''', 'matched\n'),
}


def _run(argv, cwd):
    try:
        r = subprocess.run(argv, capture_output=True, text=True,
                           errors='replace', timeout=TIMEOUT, cwd=cwd)
    except subprocess.TimeoutExpired:
        return None, 'TIMEOUT', f'timed out after {TIMEOUT}s'
    return r.stdout, r.returncode, r.stderr


def check(name, source):
    """Run one program through both engines; return (ok, detail).

    `source` is either the program's text or a `{stem: text}` dict of a
    program plus its imported siblings. `prog` is the program either way. A
    name that ends in `.py` is a module the interpreter has only as Python.
    """
    files = {'prog': source} if isinstance(source, str) else dict(source)
    with tempfile.TemporaryDirectory(prefix='mojo_oracle_') as wd:
        for stem, text in files.items():
            if stem.endswith('.py'):
                os.makedirs(os.path.dirname(os.path.join(wd, stem)), exist_ok=True)
                with open(os.path.join(wd, stem), 'w') as f:
                    f.write(text)
                continue
            # Only the PROGRAM gets the appended `main()` call: a library that
            # defines no `main` must not grow one, and one that does would have
            # its entry point invoked by the sibling-module loader.
            body = text
            if stem == 'prog' and not text.rstrip().endswith('main()'):
                body = text + '\nmain()\n'
            # The SAME text is both the Mojo source and the Python source: the
            # whole point is that this subset means the same thing to both.
            with open(os.path.join(wd, stem + '.py'), 'w') as f:
                f.write(body)
            with open(os.path.join(wd, stem + '.mojo'), 'w') as f:
                f.write(body)
        path = os.path.join(wd, 'prog.py')
        cpy_out, cpy_rc, cpy_err = _run([sys.executable, path], wd)
        mojo_out, mojo_rc, mojo_err = _run(
            [sys.executable, MOJO, 'run', os.path.join(wd, 'prog.mojo')], HERE)
    if cpy_out is None or mojo_out is None:
        return False, f'{"cpython" if cpy_out is None else "interp"} timed out'
    if cpy_rc != 0:
        # The reference itself must run; if it does not, the program is wrong.
        return False, f'CPython exited {cpy_rc}: {cpy_err.strip()[:400]}'
    if mojo_rc != cpy_rc:
        first = (mojo_err.strip().splitlines() or [''])[-1]
        return False, (f'exit codes differ: cpython={cpy_rc} interp={mojo_rc}'
                       + (f'; interpreter said: {first[:300]}' if first else ''))
    if mojo_out != cpy_out:
        la, lb = cpy_out.splitlines(), (mojo_out or '').splitlines()
        for i in range(max(len(la), len(lb))):
            x = la[i] if i < len(la) else '<missing>'
            y = lb[i] if i < len(lb) else '<missing>'
            if x != y:
                return False, f'stdout line {i + 1}: cpython={x!r} interp={y!r}'
        return False, 'stdout differs'
    return True, 'stdout + exit identical to CPython'


def check_interp_only(name, source, want):
    """Run one CPython-impossible program through the interpreter alone and
    require `want` to appear in its combined stdout+stderr, with either a
    zero exit (a value) or a non-zero one (the named refusal). `want` is a
    substring rather than the whole stream because the refusal case's
    traceback text is not this file's to pin."""
    # A `want` that names a refusal without naming a Python exception class:
    # the interpreter renders these as modular diagnostics (`error: failed to
    # infer parameter ...`), which carry no class name at all. The list is
    # checked with the `^[A-Za-z]*Error` pattern below so both spellings of
    # "this program must be refused" take the same assertion.
    refusal_wants = ('failed to infer parameter',)
    with tempfile.TemporaryDirectory(prefix='mojo_oracle_') as wd:
        body = textwrap.dedent(source)
        if not body.rstrip().endswith('main()'):
            body = body + '\nmain()\n'
        path = os.path.join(wd, 'prog.py')
        with open(path, 'w') as f:
            f.write(body)
        out, rc, err = _run([sys.executable, MOJO, 'run', path], HERE)
    if out is None:
        return False, 'interpreter timed out'
    both = out + (err or '')
    # A NAMED refusal, whatever its class. This was a `TypeError` test and the
    # next shape that needed it was a `ValueError`, which is why the test is a
    # name pattern rather than a class: the assertion is about the interpreter
    # NAMING what went wrong, not about which exception family this path
    # happens to use. `want` is still CPython's own wording — the comment above
    # each refusal records the measurement it was taken from.
    if re.match(r'^[A-Za-z]*Error', want) or want in refusal_wants:
        if rc == 0:
            return False, f'expected a refusal, got exit 0 printing {out!r}'
        if want not in both:
            return False, f'expected {want!r} in the output, got {both.strip()[-300:]!r}'
        return True, f'refused with {want} (exit {rc})'
    if rc != 0:
        return False, f'exited {rc}: {(err or "").strip()[-300:]}'
    if want not in out:
        return False, f'expected {want!r} in stdout, got {out!r}'
    return True, f'stdout contains {want!r}'


def main():
    print('=' * 68)
    print('INTERPRETER ORACLE — myinterpreter vs CPython')
    print('=' * 68)
    npass = nfail = 0
    for name, source in CORPUS.items():
        if isinstance(source, str):
            source = textwrap.dedent(source)
        else:
            source = {stem: textwrap.dedent(text)
                      for stem, text in source.items()}
        ok, detail = check(name, source)
        print(f'{"PASS" if ok else "FAIL"}  {name}: {detail}')
        if ok:
            npass += 1
        else:
            nfail += 1
    print()
    print('-' * 68)
    print('INTERPRETER ONLY — shapes CPython cannot express (no diff available)')
    print('-' * 68)
    for name, (source, want) in INTERPRETER_ONLY.items():
        ok, detail = check_interp_only(name, source, want)
        print(f'{"PASS" if ok else "FAIL"}  {name}: {detail}')
        if ok:
            npass += 1
        else:
            nfail += 1
    print()
    print(f'Results: {npass} passed, {nfail} failed')
    sys.exit(0 if nfail == 0 else 1)


if __name__ == '__main__':
    main()
