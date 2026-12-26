#!/usr/bin/env python3
"""An operation on a struct is its own method's, or it is refused by name.

A struct's value is one word on the formal path, the address of a frame or the
one field, and every machine operation has an answer for a word. `b + c` added
two addresses, `if b:` asked whether an address is zero, and both exited 0.
`formal/operators.py` rewrites each operation into the call it stands for.

A Python program's expected output is what CPython prints for it. Each program
is built with its classes in the file and with them in an imported module, on
both architectures.

    python3 test_formal_operators.py [case ...]
"""

import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

from exec_budget import BudgetExceeded, run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 600

ONE = """class S:
    def __init__(self, a: int):
        self.a = a
"""
TWO = """class S:
    def __init__(self, a: int):
        self.b = 7
        self.a = a
"""
MOJO_ONE = """struct S:
    var a: Int
    def __init__(out self, a: Int):
        self.a = a
"""
MOJO_TWO = """struct S:
    var b: Int
    var a: Int
    def __init__(out self, a: Int):
        self.b = 7
        self.a = a
"""

BOOL = "    def __bool__(self) -> bool:\n        return self.a == 0\n"
LEN = "    def __len__(self) -> int:\n        return self.a - 3\n"
TRUTH = """    x = S(0)
    y = S(3)
    print(1 if x else 0, 1 if y else 0, 1 if not x else 0, 1 if not y else 0)
    n = 0
    while x:
        n += 1
        x = S(n)
    print(n, x.a)
    if y and n:
        print(1)
    elif y or n:
        print(2)
    print(bool(y), bool(S(0)))
"""


def binary(names):
    return "".join(
        f"    def __{n}__(self, o: int) -> int:\n"
        f"        return self.a * 100 + o + {i}\n" for i, n in enumerate(names))


# (name, the class's methods, the body of main); run with one field and two.
PYTHON = [
    ("bool", BOOL, TRUTH),
    ("len", LEN, TRUTH.replace("S(0)", "S(4)").replace("n = 0", "n = 2")
     + "    print(len(x), len(S(9)))\n"),
    ("bool_before_len", BOOL + LEN, TRUTH),
    ("binary", binary(("add", "sub", "mul", "truediv", "floordiv", "mod", "pow",
                       "matmul", "and", "or", "xor", "lshift", "rshift")),
     "    x = S(4)\n    print(x + 3, x - 3, x * 3, x / 3, x // 3, x % 3)\n"
     "    print(x ** 3, x @ 3, x & 3, x | 3, x ^ 3, x << 3, x >> 3)\n"),
    ("reflected", binary(("radd", "rsub", "rmul", "rmod", "rand", "rlshift")),
     "    x = S(4)\n    print(3 + x, 3 - x, 3 * x, 3 % x, 3 & x, 3 << x)\n"),
    ("struct_operand",
     "    def __add__(self, o: S) -> S:\n"
     "        return S(self.a + o.a * 2)\n",
     "    x = S(4)\n    y = S(3)\n    x = x + y\n    p: int = x.a\n    print(p)\n"
     "    x += y\n    q: int = x.a\n    print(q)\n"),
    ("unary", "    def __neg__(self) -> int:\n        return self.a * 100\n"
     "    def __pos__(self) -> int:\n        return self.a + 5\n"
     "    def __invert__(self) -> int:\n        return 3 - self.a\n"
     "    def __abs__(self) -> int:\n        return self.a + 8\n",
     "    x = S(4)\n    print(-x, +x, ~x, abs(x))\n"),
    ("compare", "".join(
        f"    def __{n}__(self, o: S) -> bool:\n"
        f"        return self.a % 10 {op} o.a % 7\n" for n, op in (
            ("lt", "<"), ("le", "<="), ("gt", ">"), ("ge", ">="), ("eq", "=="))),
     "    x = S(4)\n    y = S(11)\n    z = S(8)\n"
     "    print(x < y, x <= y, x > y, x >= y, x == y, x != y)\n"
     "    print(x < z, x <= z, x > z, x >= z, x == z, x != z)\n"
     "    print(1 if z < x < y else 0)\n"),
    ("items", "    def __getitem__(self, i: int) -> int:\n"
     "        return self.a * 10 + i\n"
     "    def __contains__(self, k: int) -> bool:\n"
     "        return self.a < k\n",
     "    x = S(4)\n    print(x[2], x[0])\n"
     "    print(5 in x, 3 in x, 3 not in x)\n"),
    ("number", "    def __int__(self) -> int:\n        return self.a + 50\n",
     "    x = S(4)\n    print(int(x))\n"),
    ("parameter", BOOL + binary(("add",)),
     "    print(ask(S(0)), ask(S(5)), plus(S(4)))\n",
     "def ask(x: S) -> int:\n    if x:\n        return 1\n    return 0\n\n\n"
     "def plus(x: S) -> int:\n    return x + 3\n\n\n"),
    ("undeclared_parameter", BOOL + binary(("add",)),
     "    print(ask(S(0)), ask(S(5)), plus(S(4)))\n",
     "def ask(x):\n    if x:\n        return 1\n    return 0\n\n\n"
     "def plus(x):\n    return x + 3\n\n\n"),
]

TWO_ADD = ["    def __add__(self, o: Self) -> Self:\n"
           "        return S(self.a + o.a)\n",
           "    def __add__(self, o: Int) -> Self:\n"
           "        return S(self.a * 10 + o)\n",
           "    def __lt__(self, o: Self) -> Bool:\n"
           "        return self.a % 5 < o.a\n",
           "    def __lt__(self, o: Int) -> Bool:\n        return self.a < o\n",
           "    def __iadd__(mut self, o: Self):\n        self.a += o.a\n",
           "    def __iadd__(mut self, o: Int):\n        self.a += o\n"]
TWO_ADD_MAIN = """    var x = S(9)
    var y = S(5)
    var z = x + y
    var w = x + 5
    print(z.a, w.a, 1 if x < y else 0, 1 if x < 5 else 0)
    x += y
    x += 3
    print(x.a)
"""
# (name, methods, main, expected); run with one field and two.
MOJO = [
    ("overloaded", "".join(TWO_ADD), TWO_ADD_MAIN, "14 95 1 0\n17"),
    ("overloaded_reversed", "".join(reversed(TWO_ADD)), TWO_ADD_MAIN,
     "14 95 1 0\n17"),
    ("bool", BOOL.replace("bool:", "Bool:"),
     "    var x = S(0)\n    var y = S(3)\n"
     "    print(1 if x else 0, 1 if not x else 0, 1 if y else 0)\n"
     "    while y:\n        print(9)\n    if x and not y:\n        print(5)\n",
     "1 0 0\n5"),
    ("operators", "    def __add__(self, o: Self) -> Int:\n"
     "        return self.a * 100 + o.a\n"
     "    def __rsub__(self, o: Int) -> Int:\n        return o * 100 + self.a\n"
     "    def __lt__(self, o: Self) -> Bool:\n        return self.a % 10 < o.a\n"
     "    def __neg__(self) -> Int:\n        return self.a + 1\n"
     "    def __getitem__(self, i: Int) -> Int:\n        return self.a * 10 + i\n",
     "    var x = S(11)\n    var y = S(4)\n"
     "    print(x + y, 3 - x, 1 if x < y else 0, 1 if y < x else 0, -x, x[2])\n",
     "1104 311 1 1 12 112"),
    ("in_place", "    def __iadd__(mut self, o: Int):\n"
     "        self.a = self.a * 10 + o\n"
     "    def __setitem__(mut self, i: Int, v: Int):\n"
     "        self.a = i * 100 + v\n",
     "    var x = S(4)\n    x += 3\n    print(x.a)\n    x[2] = 7\n"
     "    print(x.a)\n", "43\n207"),
]

# Two structs that answer with different methods; a name, a parameter or a list
# can hold either. The first program of each pair is the one that built before
# and was right by luck: the address and the method agreed.
EITHER = """class Q:
    def __init__(self, n):
{pad}        self.n = n
    def __len__(self):
        return self.n
    def __add__(self, o):
        return self.n + o
    def __lt__(self, o):
        return self.n < o


class R:
    def __init__(self, n):
{pad}        self.n = n
    def __bool__(self):
        return self.n > 3
    def __add__(self, o):
        return self.n * 100 + o
    def __lt__(self, o):
        return self.n < o - 5


class T:
    def __init__(self, n):
{pad}        self.n = n


"""
PICK = """LIMIT = 5
STEPS = [1, 2]


def helper(z):
    return z + LIMIT


def pick(x, d):
    if x:
        return 1
    return d


def deep(y, d):
    return pick(y, d)


def plain(x):
    if x:
        return 3
    return 4


def named(x, d):
    if not x:
        return helper(d) + len(STEPS)
    return d


def add(a, b):
    return a + b


def less(a, b):
    return a < b


"""
BRANCH = """def either(c, v):
    if c > 0:
        x = Q(v)
    else:
        x = R(v)
"""
# (name, functions beside the program, the program)
CHOSEN = [
    ("bound_through_global", "G = None\n\n\ndef put(c, n):\n    global G\n"
     "    if c:\n        G = Q(n)\n    else:\n        G = R(n)\n"
     "    return 0\n\n\ndef asked():\n    if G:\n        return 1\n"
     "    return 0\n\n\n",
     "print(asked())\nfor c, n in ((1, 3), (1, 0), (0, 9), (0, 1)):\n"
     "    put(c, n)\n    print(asked(), 1 if G else 0)\n"),
    ("bound_by_unpacking", "def turned(c):\n    x, y = Q(0), R(9)\n"
     "    if c > 0:\n        x, y = y, x\n    if x:\n        return x + 2\n"
     "    return 1 if y else 0\n\n\n",
     "print(turned(1), turned(0))\n"),
    ("given_to_a_function", PICK,
     "print(pick(R(9), 7), pick(R(1), 7), pick(Q(3), 7), pick(Q(0), 7))\n"
     "print(pick(4, 7), pick(0, 7), plain(T(0)), pick(d=7, x=R(1)))\n"
     "print(deep(R(9), 7), deep(R(1), 7), deep(Q(0), 7), deep(5, 7))\n"
     "print(named(R(9), 7), named(R(1), 7), named(Q(0), 7))\n"
     "print(add(Q(3), 4), add(R(9), 4), add(1, 2))\n"
     "print(less(Q(3), 4), less(R(3), 4), less(R(3), 9))\n"),
    ("bound_on_two_paths", BRANCH + "    if x:\n        return 1\n"
     "    return 0\n\n\n",
     "print(either(1, 3), either(1, 0), either(0, 9), either(0, 1))\n"),
    ("operated_on_from_two_paths", BRANCH
     + "    print(x + 2, x < 7, bool(x), 5 if not x else 6)\n"
     "    if x and c < 9:\n        return x.n\n    return 0\n\n\n",
     "print(either(1, 3), either(1, 0), either(0, 9), either(0, 1))\n"),
    ("chosen_by_an_expression", "def either(c, v):\n"
     "    x = Q(v) if c > 0 else R(v)\n    y = x\n    z = y or R(9)\n"
     "    return (1 if y else 0) + (10 if z else 0) + "
     "(100 if (Q(v) if c else R(v)) else 0)\n\n\n",
     "print(either(1, 3), either(1, 0), either(0, 9), either(0, 1))\n"),
    ("changed_in_a_loop", "def count(k, v):\n    x = Q(1)\n    n = 0\n"
     "    while x and n < k:\n        n += 1\n        if n == 2:\n"
     "            x = R(v)\n    return n\n\n\n",
     "print(count(4, 9), count(4, 1))\n"),
    ("handed_on", PICK + "def ask(x, d=3):\n    return d if x else -d\n\n\n"
     + BRANCH + "    return ask(x) + ask(x, 10) + pick(x, 500)\n\n\n",
     "print(either(1, 3), either(1, 0), either(0, 9), either(0, 1))\n"),
    ("in_a_list", "def many(xs):\n    n = 0\n    for x in xs:\n"
     "        n = n * 10 + (1 if x else 2)\n    return n\n\n\n"
     "def grown(v):\n    xs = [Q(v)]\n    xs.append(R(v))\n"
     "    q = R(v)\n    n = 5 if q else 6\n    for x in xs:\n"
     "        n = n * 10 + (1 if x else 2)\n"
     "    return n * 100 + len([1 for x in xs if x]) "
     "+ (10 if xs[1] else 20)\n\n\n",
     "print(many([Q(0), R(9), R(1), Q(3)]), grown(9), grown(1), grown(0))\n"),
]
# A frame and None are not one result on this path, so these have one field.
CHOSEN_WORDS = [
    ("returned", "def make(c, v):\n    if c == 0:\n        return None\n"
     "    if c == 1:\n        return Q(v)\n    return R(v)\n\n\n"
     "def ask(c, v):\n    x = make(c, v)\n    if x:\n        return 1\n"
     "    return 0\n\n\n",
     "print(ask(0, 9), ask(1, 0), ask(1, 2), ask(2, 2), ask(2, 9))\n"
     "print(1 if make(1, 1) else 0, 1 if make(2, 1) else 0)\n"),
    ("none_or_the_value_zero", "class S:\n    def __init__(self, a):\n"
     "        self.a = a\n\n    def __bool__(self):\n"
     "        return self.a == 0\n\n\n"
     "def make(n):\n    if n:\n        return S(n - 1)\n    return None\n\n\n",
     "print([1 if make(n) else 0 for n in range(1)][0])\nx = make(0)\n"
     "y = make(1)\nz = make(2)\n"
     "print(1 if x else 0, 1 if y else 0, 1 if z else 0)\n"),
    ("none_or_an_object", "def make(n):\n    if n:\n        return T(n - 1)\n"
     "    return None\n\n\ndef ask(x=None):\n    if x:\n        return 1\n"
     "    return 0\n\n\n",
     "x = make(1)\nprint(1 if x else 0, 1 if make(0) else 0, ask(T(0)), "
     "ask(), ask(None))\n"),
    ("a_number_too", "def reused(c):\n    x = R(9)\n    if x:\n"
     "        c += 10\n    for x in [1, 2]:\n        if x:\n"
     "            c += x\n    return c\n\n\n", "print(reused(1))\n"),
]

NO_METHOD = "is an operation on `S`, which has no "
# (name, file name, source, what the refusal says)
REFUSED = [
    ("no_method", "p.py", TWO + "def main():\n    x = S(4)\n"
     "    print(x + 3)\nmain()\n", NO_METHOD + "`__add__`"),
    ("no_reflected_method", "p.py", ONE + "def main():\n    x = S(4)\n"
     "    print(3 * x)\nmain()\n", NO_METHOD + "`__mul__`"),
    ("no_unary_method", "p.mojo", MOJO_TWO + "def main():\n"
     "    var x = S(4)\n    print(-x)\n", NO_METHOD + "`__neg__`"),
    ("overloaded_for_two_numbers", "p.mojo", MOJO_TWO
     + "    def __add__(self, o: Int) -> Int:\n        return self.a + o\n"
     "    def __add__(self, o: Float64) -> Int:\n        return self.a * 2\n"
     "def main():\n    var x = S(4)\n    print(x + 3)\n",
     "`S` declares several `__add__`"),
]

LIB_UNTYPED = ("def ask(x):\n    if x:\n        return 1\n    return 0\n")
LEFT_OUT = MOJO_TWO + """    def __bool__(self) -> Bool:
        return Bool(__mlir_op.`pop.nonesuch`(self.a))
    def __add__(self, o: Self) -> Int:
        return __mlir_op.`pop.nonesuch`(self.a)
"""


#: A struct whose truth is not its field's, given to a library's function.
GIVEN = '''class R:
    def __init__(self, n):
{pad}        self.n = n

    def __bool__(self):
        return self.n > 3

    def __lt__(self, o):
        return self.n < o


'''
COUNTS = '''SEEN = 0


def ask(x):
    global SEEN
    SEEN += 1
    return SEEN if x else 0


def more():
    global SEEN
    SEEN += 10
    return SEEN


def seen():
    return SEEN
'''
#: A second module that counts in the first one.
SECOND = '''from lib_seen import ask, more, seen


def again(n):
    more()
    return ask(n)


def seen_there():
    return seen()
'''
ASKED = ("from lib_seen import ask, put\n\n\n{R}for n in (9, 1, 5):\n"
         "    print(ask(R(n)), put())\n")
#: `(name, lib_seen.py, p.py)`: a function of a library that uses its module's
#: variables, given a struct. There is one variable, whoever asks.
VARIABLES = (
    ("counts", COUNTS, "from lib_seen import ask, more, seen\n\n\n{R}"
     "print(ask(R(9)), ask(R(1)), ask(R(9)))\nprint(more(), ask(R(5)), seen())\n"
     "r = R(2)\nprint(ask(r), ask(4), ask(0), seen())\n"),
    ("counts_for_two_modules", COUNTS,
     "from lib_seen import ask, more, seen\nfrom lib_two import again, seen_there"
     "\n\n\n{R}print(ask(R(9)), again(1), ask(R(1)), again(0), ask(R(9)))\n"
     "print(seen(), seen_there(), more(), seen_there())\n"),
    ("counts_in_a_function", COUNTS,
     "from lib_seen import ask, seen\n\n\n{R}def total(n):\n    t = 0\n"
     "    for i in range(n):\n        t = t * 10 + ask(R(i))\n    return t\n\n\n"
     "print(total(7), seen())\n"),
    ("struct_in_the_library", COUNTS + "\n\n" + GIVEN.replace("{pad}", ""),
     "from lib_seen import R, ask, seen\n\n\n"
     "print(ask(R(9)), ask(R(1)), seen())\n"),
    ("string", "NAME = \"a\"\n\n\ndef ask(x) -> str:\n    global NAME\n"
     "    if x:\n        NAME = \"long\"\n    else:\n        NAME = \"b\"\n"
     "    return NAME\n\n\ndef put():\n    global NAME\n    n = len(NAME)\n"
     "    NAME = \"other\"\n    return n\n", ASKED),
    ("list", "XS = [1, 2]\n\n\ndef ask(x):\n    global XS\n    if x:\n"
     "        XS = [7, 8, 9]\n    return XS[1] + len(XS)\n\n\ndef put():\n"
     "    XS[1] = XS[1] + 20\n    return XS[1]\n", ASKED),
    ("dict", "D = {\"a\": 1}\n\n\ndef ask(x):\n    return D[\"a\"] if x else 0\n"
     "\n\ndef put():\n    D[\"a\"] = D[\"a\"] + 5\n    return D[\"a\"]\n", ASKED),
    ("float", "T = 1.5\n\n\ndef ask(x):\n    global T\n    if x:\n"
     "        T = 3.5\n    return 1 if T > 2.0 else 0\n\n\ndef put():\n"
     "    global T\n    n = 1 if T > 3.0 else 0\n    T = 0.5\n    return n\n", ASKED),
    # The answer to a comparison is found by the caller.
    ("compared", "D = {\"a\": 1}\n\n\ndef ask(x):\n    if x < 4 or not x:\n"
     "        return D[\"a\"]\n    return 0\n\n\ndef put():\n"
     "    D[\"a\"] = D[\"a\"] + 5\n    return D[\"a\"]\n", ASKED),
    # What it is compared with is the function's own.
    ("compared_with_a_local", "D = {\"a\": 1}\n\n\ndef ask(x):\n    lim = 4\n"
     "    return D[\"a\"] if x < lim else 0\n\n\ndef put():\n"
     "    D[\"a\"] = D[\"a\"] + 5\n    return D[\"a\"]\n", ASKED),
    ("compared_both_ways", "D = {\"a\": 1}\n\n\ndef ask(x, n=5):\n"
     "    lim = n * 10\n    if x is None:\n        return 7\n"
     "    return D[\"a\"] if x < lim and x else 0\n\n\ndef put():\n"
     "    D[\"a\"] = D[\"a\"] + 5\n    return D[\"a\"]\n", ASKED),
    ("compared_or_none", "D = {\"a\": 1}\n\n\ndef ask(x):\n"
     "    return D[\"a\"] if x and x < 50 else 0\n",
     "import lib_seen\n\n\n{R}def maybe(n):\n    if n > 2:\n        return R(n)\n"
     "    return None\n\n\nprint(lib_seen.ask(maybe(9)), lib_seen.ask(maybe(1)),"
     "\n      lib_seen.ask(maybe(3)), lib_seen.ask(x=maybe(90)))\n"),
    # What the method names is in its own file, and no library changes it.
    ("method_with_a_helper", "D = {\"a\": 1}\n\n\ndef ask(x):\n"
     "    return D[\"a\"] if x else 0\n",
     "from lib_seen import ask\n\nLIMIT = 3\n\n\ndef big(n):\n"
     "    return n > LIMIT\n\n\nclass R:\n    def __init__(self, n):\n"
     "        self.n = n\n\n    def __bool__(self):\n        return big(self.n)\n"
     "\n\nprint(ask(R(9)), ask(R(1)))\nLIMIT = 20\nprint(ask(R(9)), ask(R(22)))\n"),
    ("struct_changed_by_the_next_argument", "D = {\"a\": 1}\n\n\n"
     "def ask(x, k):\n    return D[\"a\"] * 10 + k if x else k\n",
     "from lib_seen import ask\n\n\nclass R:\n    def __init__(self, n):\n"
     "        self.n = n\n        self.m = 0\n\n    def more(self):\n"
     "        self.n = self.n + 5\n        return 3\n\n    def __bool__(self):\n"
     "        return self.n > 3\n\n\nr = R(1)\nprint(ask(r, r.more()), ask(r, 2))\n"),
    # The method does more than answer, so it is asked where the test is: the
    # body is compiled here and reaches the variable by calls.
    ("reached_from_a_copy", "SEEN = 0\n\n\ndef ask(x):\n    global SEEN\n"
     "    lim = SEEN + 5\n    SEEN += 1\n    return SEEN if x < lim and x else 0"
     "\n\n\ndef put():\n    global SEEN\n    SEEN += 10\n    return SEEN\n",
     ASKED),
    ("method_that_prints", COUNTS,
     "from lib_seen import ask, seen\n\n\n{R}class P:\n"
     "    def __init__(self, n):\n        self.n = n\n\n"
     "    def __bool__(self):\n        print(\"asked\")\n"
     "        return self.n > 3\n\n\nprint(ask(P(9)), ask(P(1)), seen())\n"),
)


_PRINTS = "        print(\"asked\")\n        return self.n > 3"
#: A dict of a library with string keys, and a `__bool__` that is asked where
#: the dict is looked in, so that both are in one image with other strings.
STRING_KEYS = [
    ("a_dict_of_strings_and_a_method_that_prints", '{"ab": 1, "cd": 2}',
     _PRINTS),
    ("a_dict_of_strings_and_a_method_that_divides", '{"a" + "b": 4, "cd": 5}',
     "        return 4 // self.n < 1"),
    ("a_dict_of_strings_and_a_method_that_loops", '{"ab": 4, "cd": 5}',
     "        t = 0\n        for i in range(3):\n            t += self.n\n"
     "        return t > 9"),
    ("a_dict_of_strings_and_numbers", '{"ab": 4, "cd": 5, 3: 6}', _PRINTS),
    # A copied function reaches a module dict with a literal tuple key too.
    ("a_dict_of_strings_and_tuples", '{"ab": 4, "cd": 5, (1, 2): 6}',
     _PRINTS),
    # A key that is not an int or string literal, or a tuple of them, has no
    # getter: the copy cannot carry the dict and the untyped parameter is
    # refused where its truth is asked.
    ("refused_a_dict_of_strings_and_none_key",
     '{"ab": 4, "cd": 5, None: 6}', _PRINTS),
]


def by_cpython(files, name) -> str:
    with tempfile.TemporaryDirectory() as folder:
        for file, text in files.items():
            with open(os.path.join(folder, file), "w") as f:
                f.write(text)
        return subprocess.run([sys.executable, name], cwd=folder, check=True,
                              capture_output=True, text=True).stdout


def build(arch, folder, name, first=False):
    """`first`: the build that reads the kinds from the source, alone."""
    out, source = os.path.join(folder, "p." + arch), os.path.join(folder, name)
    r = subprocess.run(
        [sys.executable, "-m", "formal.first_build", arch, out, source]
        if first else
        [sys.executable, FIRE, "build", "--formal", "--no-prove",
         "--backend=" + arch, "-o", out, source],
        capture_output=True, text=True, cwd=HERE, timeout=BUILD_TIMEOUT)
    return out, r


def runs_first(arch, folder, name, want):
    """`runs`, of the build that reads the kinds from the source: a program with
    imports, one with proofs and a `.mojo` file have no other."""
    return runs(arch, folder, name, want, first=True)


def runs(arch, folder, name, want, first=False):
    out, r = build(arch, folder, name, first)
    if r.returncode:
        return "did not build: " + (r.stderr or r.stdout).strip()[-400:]
    ran = run_captured([out])
    if ran.returncode or ran.stdout.strip() != want.strip():
        return (f"printed {ran.stdout.strip()!r}, exit {ran.returncode}, "
                f"want {want.strip()!r}")
    return None


def refused(arch, folder, name, want):
    out, r = build(arch, folder, name)
    if not r.returncode and name.endswith(".py"):
        # Built with values that carry their kind: then it stops as CPython
        # does, and the refusal is the first build's.
        ran = run_captured([out])
        by = run_captured([sys.executable, os.path.join(folder, name)])
        if (ran.returncode, ran.stdout) != (by.returncode, by.stdout) \
                or ran.stderr.splitlines()[-1:] != by.stderr.splitlines()[-1:]:
            return (f"built, and exits {ran.returncode} with {ran.stderr!r}; "
                    f"want a refusal or {by.stderr[-200:]!r}")
        out, r = build(arch, folder, name, first=True)
    if not r.returncode:
        return "built; want a refusal"
    text = r.stderr + r.stdout
    return None if want in text else "refused for another reason: " \
        + text.strip()[-400:]


def cases():
    """(name, {file: text}, the file to build, check, expected)"""
    for name, methods, main, *more in PYTHON:
        for fields, head in (("one", ONE), ("two", TWO)):
            before = "".join(more)
            lib = "from __future__ import annotations\n\n\n" \
                + head + methods + "\n\n"
            body = before + "def main():\n" + main + "\n\nmain()\n"
            want = subprocess.run([sys.executable, "-c", lib + body],
                                  capture_output=True, text=True, check=True)
            yield (f"py_{name}_{fields}", {"p.py": lib + body}, "p.py", runs,
                   want.stdout)
            yield (f"py_{name}_{fields}_imported",
                   {"lib_ops.py": lib, "p.py": "from lib_ops import S\n\n\n"
                    + body}, "p.py", runs, want.stdout)
    for name, methods, main, want in MOJO:
        for fields, head in (("one", MOJO_ONE), ("two", MOJO_TWO)):
            body = "def main():\n" + main
            yield (f"mojo_{name}_{fields}", {"p.mojo": head + methods + body},
                   "p.mojo", runs, want)
            yield (f"mojo_{name}_{fields}_imported",
                   {"lib_ops.mojo": head + methods,
                    "p.mojo": "from lib_ops import S\n" + body},
                   "p.mojo", runs, want)
    for name, file, text, want in REFUSED:
        yield "refused_" + name, {file: text}, file, refused, want
    for method, use in (("bool", "1 if x else 0"), ("bool", "1 if not x else 0"),
                        ("add", "x + x")):
        yield (f"refused_left_out_{method}_{'not' if 'not' in use else 'plain'}",
               {"lib_ops.mojo": LEFT_OUT, "p.mojo": "from lib_ops import S\n"
                "def main():\n    var x = S(4)\n    print(" + use + ")\n"},
               "p.mojo", refused, f"`S___{method}__` is used here")
    for name, beside, text, fields in (
            *((*c, f) for c in CHOSEN for f in (1, 2)),
            *((*c, 1) for c in CHOSEN_WORDS)):
        structs = EITHER.replace(
            "{pad}", "" if fields == 1 else "        self.b = 7\n")
        want = subprocess.run([sys.executable, "-c", structs + beside + text],
                              capture_output=True, text=True, check=True).stdout
        names = [line[4:line.index("(")] for line in beside.splitlines()
                 if line.startswith("def ")]
        yield (f"chosen_{name}_{fields}", {"p.py": structs + beside + text},
               "p.py", runs, want)
        # The structs elsewhere, then the functions given them elsewhere.
        yield (f"chosen_{name}_{fields}_structs_imported",
               {"lib_ops.py": structs, "p.py": "from lib_ops import Q, R, T\n\n\n"
                + beside + text}, "p.py", runs, want)
        if beside.startswith(PICK):
            yield (f"chosen_{name}_{fields}_function_imported",
                   {"lib_ops.py": PICK, "p.py": "from lib_ops import "
                    + ", ".join(names[1:7]) + "\n\n\n" + structs
                    + beside[len(PICK):] + text}, "p.py", runs, want)
    # Names unpacked from a returned tuple display are the structs themselves:
    # the typed first build has no other type for them, so `if x:` asks R's
    # method and does not keep the word's own truth.
    yield ("unpacked_from_a_returned_tuple", {
        "p.py": EITHER.replace("{pad}", "")
        + "def pair():\n    return R(1), R(9)\n\n\n"
        "x, y = pair()\nprint(1 if x else 0, 1 if y else 0)\n"},
        "p.py", runs_first, "0 1\n")
    yield ("a_library_chooses", {
        "lib_ops.py": EITHER.replace("{pad}", "") + PICK + BRANCH
        + "    return pick(x, 5) * 100 + pick(R(v), 7)\n",
        "p.py": "from lib_ops import either\n\n\n"
        "print(either(1, 3), either(1, 0), either(0, 9), either(0, 1))\n"},
        "p.py", runs, "107 507 101 507")
    yield ("none_given_to_a_library", {
        "lib_ops.py": "class S:\n    def __init__(self, a: int):\n"
        "        self.a = a\n\n\ndef ask(x: S = None) -> int:\n    if x:\n"
        "        return 1\n    return 0\n",
        "p.py": "from lib_ops import S, ask\n\n\n"
        "print(ask(None), ask(S(0)), ask(S(2)), ask())\n"},
        "p.py", runs, "0 1 1 0")
    for name, library, text in VARIABLES:
        # `return R(n) or None` with two fields is refused wherever it is.
        for fields in (1, 2) if "return None" not in text \
                and "{R}" in text else (1,):
            files = {"lib_seen.py": library, "p.py": text.replace(
                "{R}", GIVEN.replace("{pad}", "" if fields == 1
                                     else "        self.b = 7\n"))}
            if "lib_two" in text:
                files["lib_two.py"] = SECOND
            yield (f"variable_{name}_{fields}", files, "p.py", runs,
                   by_cpython(files, "p.py"))
    for name, table, method in STRING_KEYS:
        files = {"lib_seen.py": f"D = {table}\n\n\ndef ask(x):\n"
                 "    if x:\n        return D[\"ab\"]\n    return D[\"cd\"]\n",
                 "p.py": "from lib_seen import ask\n\n\n" + GIVEN.replace(
                     "{pad}", "").replace("        return self.n > 3", method)
                 + "print(ask(R(9)), ask(R(1)), ask(1), ask(0))\n"}
        if name.startswith("refused"):
            yield (name, files, "p.py", refused,
                   "without knowing the type of its parameter `x`")
        else:
            yield (name, files, "p.py", runs, by_cpython(files, "p.py"))
    yield ("a_word_given_to_an_undeclared_parameter",
           {"lib_ops.py": LIB_UNTYPED, "p.py": "from lib_ops import ask\n\n"
            + ONE + "    def __bool__(self) -> bool:\n        return self.a != 0\n"
            "def main():\n    print(ask(S(0)), ask(S(4)), ask(3))\nmain()\n"},
           "p.py", runs, "0 1 1")


def run_case(case, arch, tmp):
    name, files, target, check, want = case
    folder = os.path.join(tmp, f"{name}.{arch}")
    os.makedirs(folder)
    for file, text in files.items():
        with open(os.path.join(folder, file), "w") as f:
            f.write(text)
    try:
        return check(arch, folder, target, want)
    except (BudgetExceeded, subprocess.TimeoutExpired) as e:
        return str(e)


def main(todo, title):
    todo = list(todo)
    wanted = set(sys.argv[1:])
    unknown = wanted - {c[0] for c in todo}
    if unknown:
        print(f"unknown case(s): {sorted(unknown)}", file=sys.stderr)
        return 2
    bare = wall_run_lines(__file__)
    failed = 0
    if bare:
        failed += 1
        print(f"  FAIL  every_run_is_cpu_bounded: {bare}")
    todo = [(c, a) for c in todo if not wanted or c[0] in wanted
            for a in ("arm64", "x86_64")]
    with tempfile.TemporaryDirectory() as tmp, \
            ThreadPoolExecutor(4) as pool:
        for (case, arch), why in zip(todo, pool.map(
                lambda t: run_case(*t, tmp), todo)):
            if why:
                failed += 1
                print(f"  FAIL  {case[0]} [{arch}]: {why}")
    print(f"{title}: PASS={len(todo) - failed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(cases(), "formal operators"))
