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

# (name, methods, main, expected); run with one field and two.
MOJO = [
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

NO_METHOD = "is an operation on `S`, which has no "
# (name, file name, source, what the refusal says)
REFUSED = [
    ("no_method", "p.py", TWO + "def main():\n    x = S(4)\n"
     "    print(x + 3)\nmain()\n", NO_METHOD + "`__add__`"),
    ("no_reflected_method", "p.py", ONE + "def main():\n    x = S(4)\n"
     "    print(3 * x)\nmain()\n", NO_METHOD + "`__mul__`"),
    ("no_unary_method", "p.mojo", MOJO_TWO + "def main():\n"
     "    var x = S(4)\n    print(-x)\n", NO_METHOD + "`__neg__`"),
    ("two_answers", "p.py", TWO + BOOL + TWO.replace("S:", "T:")
     + BOOL.replace("==", "!=")
     + "def ask(x):\n    return 1 if x else 0\n"
     "def main():\n    print(ask(S(0)), ask(T(0)))\nmain()\n",
     "which `__bool__` answers it depends on the path taken"),
    ("overloaded", "p.mojo", MOJO_TWO
     + "    def __add__(self, o: Int) -> Int:\n        return self.a + o\n"
     "    def __add__(self, o: Self) -> Int:\n        return self.a * o.a\n"
     "def main():\n    var x = S(4)\n    print(x + 3)\n",
     "`S` declares several `__add__`"),
    ("none_or_the_value_zero", "p.py", ONE + BOOL
     + "def pick(n: int) -> S:\n    if n:\n        return S(0)\n"
     "    return None\ndef main():\n    x = pick(0)\n"
     "    print(1 if x else 0)\nmain()\n", "the value can be None"),
]

LIB_UNTYPED = ("def ask(x):\n    if x:\n        return 1\n    return 0\n")
LEFT_OUT = MOJO_TWO + """    def __bool__(self) -> Bool:
        return Bool(__mlir_op.`pop.nonesuch`(self.a))
    def __add__(self, o: Self) -> Int:
        return __mlir_op.`pop.nonesuch`(self.a)
"""


def build(arch, folder, name):
    out = os.path.join(folder, "p." + arch)
    r = subprocess.run(
        [sys.executable, FIRE, "build", "--formal", "--no-prove",
         "--backend=" + arch, "-o", out, os.path.join(folder, name)],
        capture_output=True, text=True, cwd=HERE, timeout=BUILD_TIMEOUT)
    return out, r


def runs(arch, folder, name, want):
    out, r = build(arch, folder, name)
    if r.returncode:
        return "did not build: " + (r.stderr or r.stdout).strip()[-400:]
    ran = run_captured([out])
    if ran.returncode or ran.stdout.strip() != want.strip():
        return (f"printed {ran.stdout.strip()!r}, exit {ran.returncode}, "
                f"want {want.strip()!r}")
    return None


def refused(arch, folder, name, want):
    out, r = build(arch, folder, name)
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
    yield ("refused_given_to_an_undeclared_parameter",
           {"lib_ops.py": LIB_UNTYPED, "p.py": "from lib_ops import ask\n\n"
            + TWO + BOOL + "def main():\n    print(ask(S(0)))\nmain()\n"},
           "p.py", refused, "without knowing the type of its parameter `x`")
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


def main():
    todo = list(cases())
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
    print(f"formal operators: PASS={len(todo) - failed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
