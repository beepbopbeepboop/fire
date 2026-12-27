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

# A character of a string is held as its byte (`formal/text_items.py`).
TEXTS = '''WORDS = ["ab", "cd"]


def digit(c):
    return c >= "0" and c <= "9"


def total(s):
    n = 0
    i = 0
    while i < len(s):
        if digit(s[i]):
            n = n * 10 + int(s[i])
        i += 1
    return n


def last(s):
    return s[-1]


def kinds(s):
    for i in range(len(s)):
        c = s[i]
        if c.isdigit():
            print("digit", c)
        elif c.isalpha():
            print("letter", c, c.isupper(), ord(c) - ord("A"))
        elif c.isspace():
            print("space")
        if "a" <= c <= "z" or c in "B9":
            print(f"[{c}|{c:>3}|{s[i]:<2}]")
'''
TEXTS_USE = '''print(total("a12b3"), last("hey"), last("ab") == "b")
kinds("a B9 ")
print(WORDS[0][1], "hey"[0], WORDS[1][-2])
'''
PAST = '''def at(s, i):
    return s[i]


print(at("hey", {}))
'''

# Naming `bytes` anywhere in a unit used to keep every character of a string
# an integer, because the inference told a `bytes` from a `str` only for the
# whole unit. The two are told apart per value now, so a character stays text
# beside a literal of bytes, and a byte of the `bytes` is still the integer
# its word is.
BYTES_BESIDE = '''s = "hello"
B = b"xy"
print(s[0], s[-1], B[0], B[1])
print(s[0] + s[1], len(s), len(B))
'''
#: A `bytes` the inference answers from a call: its element is the integer
#: CPython's, and `decode` answers the text again.
ENCODED = '''def code(t):
    return t.encode()

print(code("hey")[0], "hey".encode()[1], code("hi").decode())
'''

#: What a library's parameter is given where the caller gives nothing.
DEFAULTS = {
    "left_out": ('''def f(x, r=0.5, n=2):
    print(r, n)
    return x * r + n
def g(x):
    return f(x) + f(x, 2) + f(x, 1.5, n=0.5)
''', '''import glib
print(glib.f(3))
print(glib.f(3, n=1))
print(glib.g(1.5))
'''),
    "left_out_of_an_object": ('''class C:
    def __init__(self, r=0.5, n=2):
        self.r = r
        self.n = n
    def m(self, k=1.5):
        return self.r * k + self.n
''', '''from glib import C
c = C()
print(c.r, c.n, c.m(), c.m(2))
d = C(2, 1.5)
print(d.r, d.n, d.m(), d.m(2))
'''),
    "of_a_constant": ('''STEP = 3
W = "w"
R = -1.5
LATE = 1
def f(x, k=STEP, w=W, r=R):
    print(w, r)
    return x + k
class C:
    def __init__(self, n=STEP):
        self.n = n
''', '''from glib import f, C
print(f(1), f(1, 2))
print(f(2, w="z", r=2.0))
'''),
    "compared_with_a_default": ('''def f(x, r=0.5):
    if x > r:
        return 1
    return 2
''', '''from glib import f
print(f(3))
print(f(3, 9.25))
print(f(0.25))
'''),
    "an_int_or_a_float": ('''def f(x, r=2):
    return x * r
''', '''from glib import f
print(f(3))
print(f(3, 0.25))
print(f(3, 2))
'''),
}
#: One name that holds an int here and a float there.
BOTH = {
    "compared": '''def f(x, r):
    if x > r:
        return 1
    return 2
print(f(3, 0.5))
print(f(0.25, 0.5))
''',
    "printed": '''def f(x):
    print(x)
    return x
f(1)
f(2.5)
print(f(3), f(0.5))
''',
    "clamped": '''def f(x, lo=0, hi=1):
    if x < lo:
        return lo
    if x > hi:
        return hi
    return x
print(f(0.5), f(2), f(-1), f(3.5, 1, 3.25))
''',
    "equal": '''def f(x, r=2):
    if x == r:
        return "same"
    return "other"
print(f(2), f(2.0), f(2, 2.0), f(2.5))
''',
    "times": '''def f(x, r=2):
    return x * r
print(f(3, 0.25), f(3))
''',
}


def stops(arch, folder, file, _want):
    """The program ends with an error before it prints anything."""
    out = O.runs(arch, folder, file, "nothing")
    return None if out and "exit 1" in out else out or "it printed nothing"


def stops_first(arch, folder, file, _want):
    """`stops`, of the build that reads the kinds from the source."""
    out, r = O.build(arch, folder, file, first=True)
    if r.returncode:
        return "did not build: " + (r.stderr or r.stdout).strip()[-400:]
    ran = O.run_captured([out])
    if ran.returncode and not ran.stdout.strip():
        return None
    return (f"printed {ran.stdout.strip()!r}, exit {ran.returncode}; "
            f"want a stop with nothing printed")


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
    text = {"p.py": TEXTS + "\n\n" + TEXTS_USE}
    yield "characters", text, "p.py", O.runs, O.by_cpython(text, "p.py")
    back = {"lib_back.py": "def same(s):\n    return s\n\n\n"
            "def one(a, b):\n    return b if a is None else a\n",
            "p.py": "from lib_back import one, same\n\nprint(same(\"hey\"), "
            "same(3), same(True), same(None))\nx = same(\"ab\")\n"
            "print(x, one(None, \"c\"), f\"{same('q')}\")\n"}
    yield "an_argument_handed_back", back, "p.py", O.runs, O.by_cpython(
        back, "p.py")
    picked = {"lib_back.py": "def pick(a, b):\n    return a if b else 4\n",
              "p.py": 'from lib_back import pick\n'
                      'print(pick("x", 1), pick("y", 0))\n'}
    yield "a_library_picks_by_a_literal_argument", picked, "p.py", \
        O.runs_first, O.by_cpython(picked, "p.py")
    noneint = {"lib_back.py": "def pick(n):\n    return None if n else 0\n",
               "p.py": "from lib_back import pick\nn = 0\n"
                       "print(pick(n))\n"}
    yield "a_library_answer_that_is_none_or_an_int", noneint, "p.py", \
        stops_first, None
    byte = {"p.py": "def f(b, s):\n    print(b[1], s[2] == s[0])\n\n\n"
            "f(b\"hey\", \"aba\")\n"}
    yield "an_element_of_bytes", byte, "p.py", O.runs, O.by_cpython(
        byte, "p.py")
    beside = {"p.py": BYTES_BESIDE}
    yield "characters_beside_bytes", beside, "p.py", O.runs, O.by_cpython(
        beside, "p.py")
    encoded = {"p.py": ENCODED}
    yield "bytes_from_encode", encoded, "p.py", O.runs, O.by_cpython(
        encoded, "p.py")
    for i in (3, -4):
        yield (f"past_the_end_{'after' if i > 0 else 'before'}",
               {"p.py": PAST.format(i)}, "p.py", stops, None)
    for name, (lib, text) in DEFAULTS.items():
        files = {"glib.py": lib, "p.py": text}
        yield "default_" + name, files, "p.py", O.runs, O.by_cpython(
            files, "p.py")
    for name, text in BOTH.items():
        files = {"p.py": text}
        yield "int_and_float_" + name, files, "p.py", O.runs_first, O.by_cpython(
            files, "p.py")
    stored_zero = {"p.py": "d = {1: 0}\n\n\ndef f(k):\n"
                           "    v = d[k] if k in d else None\n"
                           "    if v is None:\n        return 1\n"
                           "    return 0\nprint(f(1), f(2))\n"}
    yield "a_stored_zero_is_not_none", stored_zero, "p.py", O.runs_first, \
        O.by_cpython(stored_zero, "p.py")
    whole = {"lib_kinds.py": LIB,
             "p.py": "from lib_kinds import names\nprint(names())\n"}
    yield "a_library_s_container", whole, "p.py", O.runs, O.by_cpython(
        whole, "p.py")
    ordered = {"p.py": "print({3, 1})\ns = {9, -4, 100, 33, 1, 9}\nprint(s)\n"
               "for x in s:\n    print(x)\n"}
    yield "a_set_in_its_order", ordered, "p.py", O.runs, O.by_cpython(
        ordered, "p.py")


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal printed kinds"))
