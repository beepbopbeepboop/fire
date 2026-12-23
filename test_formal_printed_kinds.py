#!/usr/bin/env python3
"""`print` writes what CPython writes for a word that does not say what it is
(`formal/printed_kinds.py`, `formal/true_division.py`'s `answer`).

A bool is the word 0 or 1 and a string an address. The expected output is what
CPython prints for the same program.

    python3 test_formal_printed_kinds.py [case ...]
"""

import sys

import test_formal_operators as O

LIB = '''W = ["a", "", "b"]
FLAG = False


def text(i):
    return W[i]


def maybe(i):
    if i > 1:
        return W[i]
    return None


def yes(i):
    return i > 1


def turned(x):
    global FLAG
    FLAG = not FLAG
    if x < 50:
        return FLAG
    return False


def fall(i):
    if i > 1:
        return True


def nothing(i):
    x = i


def noneint(i):
    if i > 1:
        return 0
    return None


def names():
    return ["x", "yy"]


def flags():
    return [True, False]


def nums():
    return [3, 4]


def pairs():
    return {"k": "v"}


class C:
    def __init__(self, n):
        self.n = n
        self.name = "nm"
        self.on = True

    def big(self):
        return self.n > 3

    def label(self):
        return "lab"
'''

HERE = '''print(text(0), text(2), yes(2), yes(0))
print(maybe(0), maybe(2))
print(turned(1), turned(1), turned(70))
print(nothing(1), noneint(2) + 0)
print(fall(2))
for x in names():
    print(x)
for x in flags():
    print(x)
for x in nums():
    print(x)
print(names()[1], nums()[0], flags()[1], pairs()["k"])
print(len(names()), len(pairs()))
c = C(5)
print(c.big(), c.label(), c.n, c.name, c.on)


def held(i):
    a = text(i)
    b = yes(i)
    none = maybe(0)
    print(a, b, none, a + "z", f"{a}-{b}")
    return b


print(held(2), held(0))
print(text(0) if yes(2) else "n", yes(2) and yes(0), not yes(0))
print(text(0) == "a", text(1) == "", len(text(0)))
if text(1):
    print("not empty")
d = {"a": True, "b": False}
print(d["a"], d["b"])
'''
NAMES = "from lib_kinds import text, maybe, yes, turned, fall, nothing, " \
        "noneint, names, flags, nums, pairs, C\n"

# One name, bound to one kind after another.
FLOW = '''x = 1
print(x)
x = "a"
print(x)
x = True
print(x)
if x:
    x = "t"
else:
    x = "f"
print(x)
for x in [1, 2]:
    print(x)
for x in ["p", "q"]:
    print(x)
print([x for x in [4, 5]][0])
def f(n):
    y = n > 1
    print(y)
    y = "s"
    while n > 0:
        print(y)
        y = "u"
        n = n - 1
    z = None
    print(z)
    z = "w"
    print(z)
    return y
print(f(2))
def g(n):
    y = 5
    try:
        y = 7
        print(y)
    finally:
        print(y)
    y = y > 6
    print(y)
    return y
print(g(1))
''' + '''def h(c):
    y = "a"
    if c:
        y = 3
    print(1)
    y = "b"
    return y


print(h(1))
'''

# A call that answers None is still made.
MADE = '''from lib_log import log


def own(n):
    print(n, "own")


print(own(1))
print(log(2))
x = log(3)
print(x)
print("a", own(4), 5)
'''


# A module variable that is always a float, in the module and out of it.
FLOATS = '''R = 0.5
LOW = -0.5
K = 2 * 3
XS = [-0.5, 1.5]


def ask(x):
    global R
    R += 1.25
    if x < 50:
        return R
    return 0.0


def turn(n):
    global R, K, LOW
    for i in range(n):
        if i == 0:
            R += 1.0
        elif i == 1:
            R *= 3
        else:
            R /= 4
    K += 1
    LOW = LOW - 1
    return R


def rate():
    return R
'''
FLOATS_USE = '''print(ask(9), ask(70), rate())
print(turn(3), rate(), ask(1) + 1.0)
'''


def cases():
    files = {"lib_kinds.py": LIB, "p.py": NAMES + HERE}
    yield "of_a_library", files, "p.py", O.runs, O.by_cpython(files, "p.py")
    one = {"p.py": LIB + HERE.replace("noneint(2) + 0", "0")}
    yield "of_one_file", one, "p.py", O.runs, O.by_cpython(one, "p.py")
    flow = {"p.py": FLOW}
    yield "one_name_twice", flow, "p.py", O.runs, O.by_cpython(flow, "p.py")
    made = {"lib_log.py": "def log(n):\n    print(n)\n", "p.py": MADE}
    yield "a_call_is_made", made, "p.py", O.runs, O.by_cpython(made, "p.py")
    uses = {"lib_rate.py": FLOATS,
            "p.py": "from lib_rate import ask, turn, rate\n" + FLOATS_USE}
    yield "float_variable", uses, "p.py", O.runs, O.by_cpython(uses, "p.py")
    own = {"p.py": FLOATS + "\n\nR += 1.0\nprint(R * 2.0, K, LOW, XS[0])\n"
           + FLOATS_USE + "print(R, K, LOW)\n"}
    yield "own_float_variable", own, "p.py", O.runs, O.by_cpython(own, "p.py")
    yield ("refused_a_container_with_no_known_brackets", {
        "lib_kinds.py": LIB,
        "p.py": "from lib_kinds import names\nprint(names())\n"},
        "p.py", O.refused, "print() of a CallExpr is refused")


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal printed kinds"))
