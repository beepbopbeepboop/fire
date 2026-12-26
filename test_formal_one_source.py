"""A Python program with imports, compiled as one file (`formal/one_source.py`),
and programs whose classes have methods that Python asks.

Each program is checked twice: the one file is run by CPython and has to print
what the modules print, and the program is built for both architectures and has
to print it too."""

import os
import subprocess
import sys
import tempfile

from formal import one_source as ONE
import test_formal_operators as O

_R = '''class R:
    def __init__(self, n):
        self.n = n

    def __bool__(self):
        print("asked", self.n)
        return self.n > 3


'''

#: `{name: {file: text}}`; `p.py` is the program.
PROGRAMS = {
    "an_object_a_library_keeps": {
        "lib.py": "LAST = None\n\n\ndef ask(x):\n    global LAST\n"
                  "    LAST = x\n    if x:\n        return 1\n    return 0\n\n\n"
                  "def kept():\n    return 1 if LAST else 0\n",
        "p.py": "from lib import ask, kept\n\n\n" + _R +
                "print(ask(R(9)), kept())\nprint(ask(R(1)), kept())\n"},
    "a_library_gives_another_its_object": {
        "lib.py": "SEEN = 0\n\n\ndef ask(x):\n    global SEEN\n    SEEN += 1\n"
                  "    return SEEN if x else 0\n",
        "two.py": "from lib import ask\n\n\nclass S:\n"
                  "    def __init__(self, n):\n        self.n = n\n\n"
                  "    def __bool__(self):\n        return self.n == 2\n\n\n"
                  "def tell():\n    return ask(S(2)) + ask(S(3))\n",
        "p.py": "import lib\nfrom two import tell\n\nprint(tell(), lib.SEEN)\n"},
    "a_default_that_is_a_lambda": {
        "lib.py": "STEP = 3\n\n\ndef f(x, g=lambda k: k + STEP):\n"
                  "    return g(x)\n",
        "p.py": "from lib import f\n\nprint(f(1), f(1, lambda q: q * 9))\n"},
    "one_name_in_two_modules": {
        "lib.py": "N = 1\n\n\ndef step(x):\n    return x + N\n\n\n"
                  "def up():\n    global N\n    N += 10\n    return N\n",
        "two.py": "N = 100\n\n\ndef step(x):\n    return x * N\n",
        "p.py": "import lib\nimport two\nfrom lib import N, step, up\n\n"
                "print(step(1), two.step(2), N, lib.N, two.N)\n"
                "up()\nprint(step(1), N, lib.N)\n\n\n"
                "def put(N):\n    lib.N = N\n    return lib.step(5)\n\n\n"
                "print(put(50), N, lib.N, up())\n"},
    "a_name_another_scope_has": {
        "lib.py": "def low(xs):\n    m = xs[0]\n    for x in xs:\n"
                  "        if x < m:\n            m = x\n    return m\n\n\n"
                  "def len(x):\n    return 77\n",
        "p.py": "from lib import low as least, len as size\n\n\n"
                "def f(low):\n    return least([low, 4]) + len([low])\n\n\n"
                "print(f(9), f(2), size(0), [low for low in range(3)],\n"
                "      (lambda low: least([low, 1]))(5))\n"},
    "modules_that_import_each_other": {
        "lib.py": '''import two
N = 1


def f(k):
    return two.g(k - 1) + N if k > 0 else 0
''',
        "two.py": '''import lib
M = 2


def g(k):
    return lib.f(k - 1) + M if k > 0 else 100
''',
        "p.py": '''import lib

print(lib.N, lib.two.M, lib.f(5), lib.f(4))
''',
    },
    "a_name_taken_before_it_changes": {
        "lib.py": '''print('lib starts')
N = 1
import two
N = 5
print('lib ends', N, two.g())
''',
        "two.py": '''print('two starts')
from lib import N
import lib
print(lib.N)


def g():
    return N, lib.N


print('two ends')
''',
        "p.py": '''import lib
import two
print(two.N, lib.N, two.g())
''',
    },
    "a_module_in_a_package_in_a_package": {
        "a/__init__.py": '''print('a')
X = 1
''',
        "a/b/__init__.py": '''print('a.b')
from .. import X
from .c import deep
''',
        "a/b/c.py": '''print('a.b.c', __name__)
from a import X as Y


def deep():
    return Y + 1
''',
        "p.py": '''import a.b as c
import a.b.c as d
import a.b.c
print(c.deep(), d.deep(), a.b.c.Y, a.X, c.X)
from a import b
print(b.deep() + b.c.Y)
''',
    },
    "two_stars_and_all": {
        "lib.py": '''__all__ = ['f', '_h', 'V']
V = 3
W = 4


def f():
    return V


def _h():
    return W
''',
        "two.py": '''_p = 1
q = 2
from lib import *


def V2():
    return V * q + _p
''',
        "p.py": '''W = 'mine'
from lib import *
from two import *
print(f(), _h(), V, W, q, V2())
V = 9
print(V, f())
''',
    },
    "two_libraries_with_the_same_names": {
        "lib.py": '''class K:
    n = 1

    def go(self):
        return 'lib', self.n


state = []


def put(x):
    state.append(x)
    return len(state)
''',
        "two.py": '''class K:
    n = 2

    def go(self):
        return 'two', self.n


state = {}


def put(x):
    state[x] = 1
    return len(state)
''',
        "p.py": '''import lib, two
from lib import K, put
from two import K as K2, put as put2


class K3(K, ):
    n = 7


print(K().go(), K2().go(), K3().go(), put(1), put(1), put2(1), put2(1))
print(lib.state, two.state, isinstance(K3(), lib.K), isinstance(K2(), K))
''',
    },
    "a_library_that_binds_an_imported_name": {
        "lib.py": '''from low import limit, get, set_to


def both():
    return limit, get()


def own(n):
    global limit
    limit = n
''',
        "low.py": '''limit = 3


def get():
    return limit


def set_to(n):
    global limit
    limit = n
''',
        "p.py": '''import lib
import low
from lib import limit
print(lib.both(), limit)
lib.own(10)
print(lib.both(), limit, low.limit)
low.set_to(20)
print(lib.both(), limit, low.limit)
low.limit += 5
print(lib.both(), low.get())
lib.get = lambda: 'other'
print(lib.both(), low.get())
''',
    },
    "a_module_runs_once": {
        "one.py": '''print('one')
import three
''',
        "three.py": '''print('three', __name__)
COUNT = [0]
COUNT[0] += 1
''',
        "two.py": '''print('two')
import three
import one
''',
        "p.py": '''print('p')
import two
print('mid')
import one, three
from three import COUNT
print(three.COUNT, COUNT is one.three.COUNT)
''',
    },
    "a_package_whose_parts_import_it": {
        "pk/__init__.py": '''from . import shapes
from .shapes import Sq
from .util import area
''',
        "pk/shapes.py": '''from . import util


class Sq:
    def __init__(self, n):
        self.n = n

    def area(self):
        return util.area(self)
''',
        "pk/util.py": '''import pk


def area(s):
    if isinstance(s, pk.Sq):
        return s.n * s.n
    return 0
''',
        "p.py": '''import pk
print(pk.Sq(4).area(), pk.area(3), pk.shapes.Sq is pk.Sq, pk.util.pk.area(pk.Sq(2)))
''',
    },
    "an_imported_name_bound_again": {
        "lib.py": '''x = 1


def f():
    return x
''',
        "p.py": '''from lib import x, f
x = x + 1
print(x, f())


def g(lib):
    return lib + 1


print(g(2))
import lib
lib.x = 40
print(x, f(), lib.x)
for x in range(3):
    pass
print(x, f())
''',
    },
    "a_parameter_with_the_name_of_a_function": {
        "lib.py": '''import two


def helper():
    return 'lib'


def go():
    return helper() + two.helper() + two.go(helper)
''',
        "two.py": '''def helper():
    return 'two'


def go(helper):
    return helper()
''',
        "p.py": '''import lib


def helper():
    return 'p'


print(lib.go())
''',
    },
    "a_cycle_that_begins_in_the_middle": {
        "lib.py": '''import two


def f():
    return two.K
''',
        "two.py": '''K = 3
import lib


def late():
    return lib.f()
''',
        "p.py": '''import lib
print(lib.f(), lib.two.late())
''',
    },
    "one_name_from_two_modules": {
        "one.py": '''def f():
    return "a"
''',
        "two.py": '''def f():
    return 2
''',
        "p.py": '''from one import f
print(f())
from two import f
print(f())


def g():
    return f()


from one import *
print(g())
''',
    },
    "the_program_imported_by_its_library": {
        "lib.py": '''import p
X = 1
''',
        "p.py": '''print("p", __name__)
import lib
Y = 2
if __name__ == "__main__":
    print(lib.X, lib.p.Y, Y)
''',
    },
    "a_package": {
        "pk/__init__.py": "from . import a\nfrom .a import f as g\n"
                          "import pk.b as bb\n\nV = a.N + bb.M\n",
        "pk/a.py": "N = 1\n\n\ndef f(x):\n    return x + N\n",
        "pk/b.py": "from pk.a import N, f\nfrom . import a\n\nM = 10\n\n\n"
                   "def up():\n    global M\n    M += 1\n    a.N += 100\n"
                   "    return f(M) + N\n",
        "p.py": "import pk\nimport pk.b\nfrom pk import g, V\n"
                "from pk.b import M, up\n\nN = 7\n"
                "print(g(1), V, M, up(), pk.b.M, pk.a.N, M, N)\n"},
    "statements_in_the_order_of_the_imports": {
        "lib.py": "print('lib', __name__)\nfrom two import T\n\nL = T + 1\n"
                  "if __name__ == '__main__':\n    print('never')\n",
        "two.py": "print('two')\nT = 5\n",
        "p.py": "print('first')\nimport lib\nimport two\n\n"
                "if __name__ == '__main__':\n    print(lib.L, two.T)\n"},
    "a_star": {
        "lib.py": "__all__ = ['f', 'G']\nG = [1, 2]\n_h = 4\n\n\n"
                  "def f():\n    G.append(_h)\n    return len(G)\n",
        "p.py": "from lib import *\n\nprint(f(), f(), G)\n"},
    "containers_of_a_module": {
        "lib.py": "D = {'a': 1, 'b': 2}\nL = [3, 1]\nS = {1, 2}\n\n\n"
                  "def take(k):\n    return D.pop(k, None)\n\n\n"
                  "def grow(n):\n    L.extend([n, n + 1])\n    L.sort()\n"
                  "    S.discard(1)\n    S.update([n])\n"
                  "    D.setdefault('z', n)\n    return len(L) + len(S)\n\n\n"
                  "def merged(a, b):\n    return a | b\n\n\n"
                  "def joined(a, b):\n    return a + b\n",
        "p.py": "import lib\n\nprint(lib.take('a'), lib.take('a'), lib.D)\n"
                "print(lib.grow(8), lib.L, sorted(lib.S), lib.D)\n"
                "print(lib.merged({1: 2}, {1: 3, 4: 5}))\n"
                "print(lib.joined([1], ['x']), lib.joined((1,), (2.5,)))\n"},
    "a_field_of_what_a_library_is_given": {
        "lib.py": "def name(p):\n    return p.first + '!' + str(p.n)\n",
        "p.py": "from lib import name\n\n\nclass P:\n"
                "    def __init__(self, first, n):\n"
                "        self.first = first\n        self.n = n\n\n\n"
                "print(name(P('ab', 3)), name(P('c', 1.5)))\n"},
    "more_than_a_block_holds": {
        "lib.py": "ALL = {}\nSEEN = []\n\n\ndef put(k, v):\n    ALL[k] = v\n"
                  "    SEEN.append(k)\n\n\ndef fill(n):\n    out = []\n"
                  "    for i in range(n):\n        out.append(i * 2)\n"
                  "    return out\n\n\ndef squares(n):\n"
                  "    return [i * i for i in range(n)]\n\n\n"
                  "def joined(a, b):\n    return a + b\n\n\n"
                  "def rest(xs):\n    return xs[1:]\n\n\ndef deep(n):\n"
                  "    if n == 0:\n        return []\n"
                  "    return [n] + deep(n - 1)\n",
        "p.py": "from lib import put, fill, squares, joined, rest, deep\n"
                "import lib\n\nfor i in range(600):\n    put(i, i + 1)\n"
                "print(len(lib.ALL), len(lib.SEEN), lib.ALL[599])\n"
                "xs = fill(1000)\nprint(len(xs), xs[999], sum(squares(700)))\n"
                "print(len(joined(xs, xs)), len(rest(xs)), len(deep(500)))\n"},
}

#: What a library compiled alone reads as another kind's word.
PROGRAMS.update({name: {"glib.py": lib, "p.py": text}
                 for name, (lib, text) in {
    "a_string_or_a_number": ('''def pick(a, b):
    return a if b else 4
''', '''from glib import pick
print(pick('x', 1), pick('x', 0))
'''),
    "a_string_with_a_module_variable": ('''WORDS = ['a']
def use(s):
    return s + WORDS[0]
''', '''from glib import use
print(use('b'))
'''),
    "a_star_and_kinds": ('''def f(a):
    return a
def g(a):
    return a / 2
''', '''from glib import *
print(f('b'), g(3))
'''),
    "lists_or_numbers_compared": ('''def f(a, b):
    return a == b
''', '''from glib import f
print(f([1], [1]), f(1, 1), f('a' + 'b', 'ab'))
'''),
    "a_truth_or_a_number": ('''def f(a):
    return a > 3 or a
''', '''from glib import f
print(f(5), f(2))
'''),
    "none_or_a_number": ('''def f(a):
    if a > 3:
        return a
    return None
''', '''from glib import f
print(f(5), f(2))
'''),
    "a_stored_zero_is_not_none": ('''D = {1: 0}
def f(k):
    v = D[k] if k in D else None
    if v is None:
        return 'no'
    return 'yes'
''', '''from glib import f
print(f(1), f(2))
'''),
    "values_of_every_kind": ('''def show(x):
    return str(x)
def same(x):
    return x
''', '''from glib import show, same
print(show(1), show('a'), show(1.5), same(True), same([1, 'a']), same(None))
'''),
}.items()})

#: What one file would not be the same program as.
#: And what is said to be in the way.
WHY = {
    "a_module_as_a_value": "the module `lib` is used as a value (p.py, line 3)",
    "an_import_in_a_function": "not at the top level of its module (p.py, line 2)",
    "a_name_that_is_not_there_yet": "`lib.N` is read before its module",
    "an_import_that_is_not_there_yet": "no module `lib.N` in the program",
    "a_name_the_module_lacks": "the module `lib` has no `M` (p.py, line 4)",
}
DECLINED = {
    "a_module_as_a_value": {
        "lib.py": "N = 1\n", "p.py": "import lib\n\nprint(getattr(lib, 'N'))\n"},
    "an_import_in_a_function": {
        "lib.py": "print('late')\n",
        "p.py": "def f():\n    import lib\n\n\nprint('early')\nf()\n"},
    "a_name_that_is_not_there_yet": {
        "lib.py": "import two\nN = 1\n",
        "two.py": "import lib\nM = lib.N\n", "p.py": "import lib\n\nprint(1)\n"},
    "an_import_that_is_not_there_yet": {
        "lib.py": "import two\nN = 1\n",
        "two.py": "from lib import N\n", "p.py": "import lib\n\nprint(1)\n"},
    "a_name_the_module_lacks": {
        "lib.py": "N = 1\n",
        "p.py": "import lib\n\ntry:\n    print(lib.M)\n"
                "except AttributeError:\n    print('none')\n"},
}

#: Programs whose operators ask a class.
METHODS = {
    "variables_named_as_functions": {"p.py": '''class K:
    def __init__(self, n):
        self.n = n


class J:
    def __init__(self, n):
        self.n = n + 100


def h(a):
    return a + 1


def h2(a):
    return a * 10


def make(K):
    return K(1).n


def loop():
    t = 0
    for h in (h2, h2):
        t += h(3)
    return t


def rec(h, n):
    if n == 0:
        return h(1)
    return rec(h, n - 1)


class C:
    def go(self, h):
        return h(5)


def re(h):
    x = h(1)
    h = h2
    return x + h(1)


def kw(a, h=h2):
    return h(a)


print(loop(), rec(h2, 2), C().go(h2), re(h), kw(2), kw(2, h=h), kw(2, h))
print(make(J), make(K))
'''},
    "operators_of_a_class": {"p.py": '''class V:
    def __init__(self, x, y):
        self.x = x
        self.y = y
    def __add__(self, o):
        if not isinstance(o, V):
            return NotImplemented
        return V(self.x + o.x, self.y + o.y)
    def __radd__(self, o):
        return self if o == 0 else NotImplemented
    def __mul__(self, k):
        return V(self.x * k, self.y * k)
    def __rmul__(self, k):
        return self * k
    def __neg__(self):
        return V(-self.x, -self.y)
    def __eq__(self, o):
        return isinstance(o, V) and self.x == o.x and self.y == o.y
    def __lt__(self, o):
        return self.x < o.x
    def __getitem__(self, i):
        return self.x if i == 0 else self.y
    def __setitem__(self, i, v):
        if i == 0:
            self.x = v
        else:
            self.y = v
    def __len__(self):
        return 2
    def __contains__(self, v):
        return v == self.x or v == self.y
    def __bool__(self):
        return self.x != 0
    def __repr__(self):
        return "V(" + str(self.x) + ", " + str(self.y) + ")"


a, b = V(1, 2), V(3, 4.5)
print(a + b, a * 3, 3 * b, -a, sum([a, b]), sum([1, 2.5]))
print(a == V(1, 2), a != b, a == 3, [a, "x"] == [V(1, 2), "x"], a in [b, V(1, 2)])
a[1] += 5
a[0] = 9
print(a, a[0], len(a), 9 in a, 4 not in a, len([1]), [7, 8][1])
print(sorted([a, b, V(2, 0)]), min(a, b), max([a, b]), sorted([3, 1], reverse=True))
z = V(0, 1)
print(z or "empty", b and "full", not z, bool(z), any([z, 0]), all([a, b]), 1 if z else 2)
xs = [a, V(4, 4), b]
xs.sort(key=lambda v: v[0])
print(xs, 1 < 2 < 3, "a" + "b", [x for x in xs if x], {1: [a]} == {1: [V(9, 7)]})
t = "s"
t += "t"
l = m = [1]
l += [2]
w = a
w += b
print(t, m, w, a)
while z:
    print("no")
'''},
    "a_class_of_a_library": {"glib.py": '''class Money:
    def __init__(self, n):
        self.n = n

    def __add__(self, o):
        return Money(self.n + o.n)

    def __eq__(self, o):
        return self.n == o.n

    def __str__(self):
        return "$" + str(self.n)


ALL = []


def total(xs):
    t = Money(0)
    for x in xs:
        t = t + x
        ALL.append(x)
    return t


def find(x):
    return x in ALL
''',
                             "p.py": '''from glib import Money, total, find
import glib
print(total([Money(i) for i in range(300)]), find(Money(7)), find(Money(-1)), len(glib.ALL))
print(Money(1) == Money(1), "a" + "b")
'''},
}

#: Objects the first build loses sight of, whose method it would not ask.
_ASKED = '''class R:
    def __init__(self, n):
        self.b = 7
        self.n = n
    def __bool__(self):
        return self.n > 3
    def __lt__(self, o):
        return self.n < o


'''
METHODS.update({name: {"p.py": _ASKED + text} for name, text in {
    "objects_out_of_a_tuple": '''def pair():
    return R(1), R(9)
x, y = pair()
print(1 if x else 0, 1 if y else 0, x < 5)
''',
    "objects_out_of_nested_tuples": '''def three():
    return (R(1), R(9)), R(2)
(a, b), c = three()
if a:
    print('a')
if b:
    print('b')
print(not c, b < 5)
''',
    "objects_out_of_a_star": '''def many():
    return [R(1), R(9), R(2)]
x, *rest = many()
print(bool(x), [1 if r else 0 for r in rest])
''',
    "an_object_or_a_number": '''def f(k):
    if k:
        v = R(1)
    else:
        v = 5
    return 1 if v else 0
print(f(True), f(False))
''',
    "objects_added_to_a_list": '''xs = [1]
xs += [R(1)]
ys = xs
ys.append(R(9))
print([1 if x else 0 for x in xs])
''',
    "an_object_in_a_module_variable": '''LAST = None
def put(x):
    global LAST
    LAST = x
put(R(1))
if LAST:
    print('yes')
else:
    print('no')
''',
    "an_object_in_a_field": '''class H:
    def __init__(self, r):
        self.r = r
h = H(R(1))
print(1 if h.r else 0)
h.r = 7
print(1 if h.r else 0)
''',
    "an_object_in_a_dict": '''d = {'a': R(1), 'b': 5}
for k in d:
    if d[k]:
        print(k)
''',
    "a_call_and_an_index": '''class A:
    def __call__(self):
        return 1
    def __eq__(self, o):
        return True
    def _bool(self):
        return 2
print(A()(), [1].index(A()), A()._bool())
''',
}.items()})

#: What Python says of a name: the module it is of, and what it is there. The
#: one file run by CPython would say something else, so only the image is run;
#: the last line of its error text has to be CPython's too.
IDENTITIES = {
    "what_a_module_says_of_itself": {
        'lib.py': r'''"""Doc of
    lib.

      more
"""
v = 1
me = __name__
where = __file__
said = __doc__
import pk.sub
def f(): return __name__, __doc__ is said
''',
        'p.py': r'''"""main doc"""
import lib, pk.sub, lib as l2
import pk.sub as s
from pk import sub
print(lib.__name__, lib.__doc__, lib.said == lib.__doc__, lib.f())
print(lib.__file__, lib.where == lib.__file__, pk.__file__, s.__name__, pk.sub.__doc__, pk.__doc__)
print(l2 is lib, s is pk.sub, sub is not s, lib == pk, pk != lib, s.n, __doc__, __file__)
if lib is l2: print("same")
if lib.__name__ == "lib": print("lib it is")
''',
        'pk/__init__.py': '"p"\n',
        'pk/sub.py': 'import lib\nn = lib.__name__\nx = 5\n',
    },
    "classes_that_python_writes_for_a_library": {
        "lib.py": r'''from dataclasses import dataclass, field
from enum import Enum
import math


class Color(Enum):
    RED = 1
    BLUE = 2


@dataclass
class Pt:
    x: int
    tags: list = field(default_factory=list)


class Base:
    def __init__(self, n):
        self.__n = n

    def get(self):
        return self.__n


class Kid(Base):
    def __init__(self, n):
        super().__init__(n + 1)


def area(r, *, k=2):
    return math.pi * r ** k


def bad(a, b):
    return a + b
''',
        "p.py": r'''import lib
from lib import Pt as Point, Color, area, bad


class Kid:
    pass


class Base:
    def get(self):
        return "main"


def bad2(a):
    return a


print(Point(1), Point(1) == Point(1), Point(1).tags, Point.__name__, Point.__module__)
print(Color.RED, Color.RED.value, lib.Color.BLUE.name)
print(lib.Kid(4).get(), Base().get(), [lib.Kid], Kid, lib.Kid.__name__)
print(area(2), area(2, k=3))
for f in (lambda: bad(1), lambda: bad(1, "a"), lambda: area(), lambda: lib.Kid(), lambda: Kid(3), lambda: Kid() + 1, lambda: lib.Kid(1) + 1, lambda: lib.Kid(1).nope, lambda: lib.Base.nope):
    try:
        print(f())
    except Exception as e:
        print(e)
bad(1, None)
''',
    },
    "two_enumerations_of_one_name": {
        "lib.py": r'''from enum import Enum


class C(Enum):
    A = 1
    B = 2
''',
        "p.py": r'''import lib
from enum import Enum


class C(Enum):
    A = 5


print(lib.C.A, C.A, repr(lib.C.B), [C.A], list(lib.C))
try:
    lib.C(9)
except ValueError as e:
    print(e)
''',
    },
    "an_error_of_a_library_with_a_text": {
        "shapes.py": r'''class ShapeError(ValueError):
    def __init__(self, what, n):
        super().__init__(f"{what}: {n}")
        self.n = n


class Shape:
    kinds = []

    def area(self):
        raise NotImplementedError(self.__class__.__name__)


def check(n):
    if n < 0:
        raise ShapeError("negative", n)
    return n
''',
        "p.py": r'''from shapes import Shape, ShapeError, check


class Sq(Shape):
    def __init__(self, n):
        self.n = check(n)

    def area(self):
        return self.n ** 2


class Odd(Shape):
    pass


print([Sq(3).area(), isinstance(Sq(1), Shape), issubclass(ShapeError, ValueError)])
try:
    Odd().area()
except NotImplementedError as e:
    print("missing", e)
try:
    Sq(-1)
except ValueError as e:
    print(repr(e), e.n, type(e))
Sq(-2)
''',
    },
    "a_library_that_ends_the_program": {
        "lib.py": r'''import sys


class Quit(SystemExit):
    pass


def out(s):
    sys.stdout.write(s + "\n")


def leave(n):
    raise Quit(n)
''',
        "p.py": r'''import lib
lib.out("a")
try:
    lib.leave(1)
except lib.Quit as e:
    print(e.code, type(e))
lib.leave(4)
''',
    },
    "names_of_classes_and_functions": {
        "pack/__init__.py": "from .inner import Same, f\n\n\n"
                            "class Bad(ValueError):\n    pass\n",
        "pack/inner.py": '''class Same:
    def go(self):
        return "inner"

    @classmethod
    def c(cls):
        return cls.__name__


def f():
    def g():
        return 1
    return g
''',
        "p.py": '''import pack
from pack.inner import Same as Other


class Same:
    def go(self):
        return "main"


def f():
    return 0


print(Same, Other, pack.Same is Other, repr(Other())[:18], repr(Same())[:15])
print(Other.go.__qualname__, Other.go.__module__, Same().go.__qualname__)
print(pack.f.__name__, pack.f().__qualname__, pack.f().__module__)
print(f.__module__, f.__name__, Other.c(), {Other: 1}, [Same], Other().__module__)
print(int.__module__, ValueError.__qualname__, len.__module__)
try:
    raise pack.Bad("a")
except ValueError as e:
    print(repr(e), type(e), e.__class__.__module__, type(e).__qualname__)
raise pack.Bad("b", 2)
'''},
    "the_name_of_a_library_and_its_error": {
        "lib.py": "class Err(Exception):\n    pass\n\n\n"
                  "def f(x):\n    if x > 2:\n        raise Err('too big')\n"
                  "    return x\n\n\nprint(__name__)\n"
                  "if __name__ == '__main__':\n    print('no')\n",
        "p.py": "from lib import f\n\nprint(__name__, f(1))\nf(5)\n"},
    "an_object_shown_by_default": {
        "lib.py": "class X:\n    pass\n",
        "p.py": "from lib import X\n\nprint(str(X())[:14], X)\n"},
}

#: Containers whose length the source bounds: the first build has the room.
FITS = {
    "a_short_loop": "out = []\nfor i in range(5):\n    out.append(i)\n"
                    "print(len(out))\n",
    "known_through_a_call": "def f(xs):\n    return [x * 2 for x in xs]\n\n\n"
                            "print(len(f([1, 2, 3])))\n",
}


def written(folder, files):
    for name, text in files.items():
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text)
    return os.path.join(folder, "p.py")


def run(path):
    r = subprocess.run([sys.executable, os.path.basename(path)],
                       cwd=os.path.dirname(path), capture_output=True,
                       text=True)
    return r.returncode, r.stdout, r.stderr


def fits(text):
    import fire_compiler as F
    from formal import outgrows, true_division as TD
    stmts = F.Parser(F.py_tokenize(text)).parse_module()
    return outgrows._Lengths(stmts, TD.Whole(stmts, "p.py").unit()).fits()


def main():
    failed = []

    def check(name, wrong):
        print(f"{'FAIL' if wrong else 'PASS'}: {name}"
              + (f": {wrong}" if wrong else ""), flush=True)
        if wrong:
            failed.append(name)

    count = 0
    for name, files in {**PROGRAMS, **METHODS}.items():
        with tempfile.TemporaryDirectory() as folder:
            path = written(folder, files)
            code, want, err = run(path)
            assert code == 0, (name, err)
            text = ONE._OneFile(path).text
            if text is None:
                got = (code, want, err) if len(files) == 1 else "declined"
            else:
                one = os.path.join(folder, "one_file.py")
                with open(one, "w") as f:
                    f.write(text)
                got = run(one)
            count += 1
            check(f"{name}: the one file",
                  None if got == (0, want, "") else f"{got}, want {want!r}")
            for arch in ("arm64", "x86_64"):
                count += 1
                check(f"{name} {arch}", O.runs(arch, folder, "p.py", want))
    for name, files in IDENTITIES.items():
        with tempfile.TemporaryDirectory() as folder:
            # `__file__` says where it is when no link is in the way.
            folder = os.path.realpath(folder)
            code, want, err = run(written(folder, files))
            for arch in ("arm64", "x86_64"):
                count += 1
                image = os.path.join(folder, arch)
                built = subprocess.run(
                    [sys.executable, "fire.py", "build", "--formal",
                     "--no-prove", f"--backend={arch}", "-o", image,
                     os.path.join(folder, "p.py")],
                    capture_output=True, text=True)
                if built.returncode:
                    check(f"{name} {arch}", built.stdout + built.stderr)
                    continue
                r = subprocess.run([image], capture_output=True, text=True)
                got = r.returncode, r.stdout, r.stderr.splitlines()[-1:]
                right = code, want, err.splitlines()[-1:]
                check(f"{name} {arch}", None if got == right
                      else f"{got}, want {right}")
    for name, files in DECLINED.items():
        with tempfile.TemporaryDirectory() as folder:
            one = ONE._OneFile(written(folder, files))
            count += 1
            check(f"{name} is not one file", one.text or (
                None if WHY[name] in one.why else one.why))
    for name, text in FITS.items():
        count += 1
        check(f"{name} fits", None if fits(text) else "it does not")
    print(f"\n{count - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
