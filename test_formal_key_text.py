#!/usr/bin/env python3
"""Equal strings are one key, wherever each was made.

A string is the address of its bytes on the formal path, and a key was found by
its word: `d["a" + "b"]` missed the `"ab"` the program had stored, and so did a
key another library made. `formal/key_text.py` finds which keys are text, and
both backends compare those by their bytes.

The expected output is what CPython prints for the same program.

    python3 test_formal_key_text.py [case ...]
"""

import sys

import test_formal_operators as O

MADE = '''from lib_key import made, same, table, Box


def mk(a, b):
    return a + b


def pick(n):
    if n:
        return "ab"
    return "zq"


'''
LIB = '''KEYS = {"ab": 1, "cd": 2}
EITHER = {"ab": 5, 3: 6, "it's\\n": 7}


def made(a: str, b: str) -> str:
    return a + b


def same(s: str) -> str:
    return s


def table(k: str):
    if k in KEYS:
        return KEYS[k]
    return 0


def left_out(n):              # not in the library, but read with it
    pick = lambda s: 1 if s in KEYS else 0
    return pick("ab") + n


def unstated(k):
    if k in KEYS:
        return KEYS[k]
    return 0


def handed_on(k):
    return unstated(k)


def either(k):
    return 1 if k in EITHER else 0


def given(d, k):
    return 1 if k in d else 0


def set_eq(a, b):
    return 1 if a == b else 0


def set_le(a, b):
    return 1 if a <= b else 0


def set_lt(a, b):
    return 1 if a < b else 0


def set_ge(a, b):
    return 1 if a >= b else 0


def set_gt(a, b):
    return 1 if a > b else 0


class Box:
    def __init__(self):
        self.d = {"ab": 8, "cd": 9}
        self.n = 1

    def has(self, k):
        return 1 if k in self.d else 0
'''

#: Strings with the text of "ab" and of "zq".
AB = ('"ab"', 'mk("a", "b")', "pick(1)", 'made("a", "b")', 'same(mk("a", "b"))',
      '"  ab".lstrip()')
ZQ = ('"zq"', 'mk("z", "q")', "pick(0)", 'made("z", "q")', 'same(mk("z", "q"))',
      '"  zq".lstrip()')

# (name, the body of a function; K is a string "ab" and M one no display holds)
BODIES = [
    ("look", """d = {"ab": 1, "cd": 2}
print(d[K], K in d, M in d, K not in d, M not in d)
print(K in ["ab", "cd"], M in ["ab", "cd"], K in ("cd", "ab"))
e = {"abc": 1, "a": 2, "": 3, "ab": 4}
print(e[K], e[""], len(e))"""),
    ("store", """d = {"ab": 1, "cd": 2}
d[K] = 7
print(len(d), d["ab"])
d[K] += 5
print(len(d), d["ab"], d["cd"])
d[M] = 9
d[M] = 10
print(len(d), d[M])
del d[K]
print(len(d), "ab" in d, "cd" in d, M in d)"""),
    ("display", """d = {"ab": 1, K: 2, "cd": 3}
print(len(d), d["ab"], d["cd"])
e = {K: 1, "cd": 3, K: 2, "cd": 4}
print(len(e), e["ab"], e["cd"])
f = {w: 1 for w in ["ab", K, "cd"]}
print(len(f), K in f)
s = {"ab", K, "cd"}
print(len(s), "ab" in s)
t = {w for w in ["ab", K, "cd"]}
print(len(t))"""),
    ("sets", """s = {"ab", "cd"}
print(K in s, M in s)
s.add(K)
print(len(s))
s.add(M)
print(len(s), M in s)
a = {"ab", "cd"}
b = {K, "ef"}
c = a | b
print(len(c))
c = a & b
print(len(c), "ab" in c)
c = a - b
print(len(c), "cd" in c)
c = a ^ b
print(len(c), "ab" in c)"""),
    ("count", """d = {"ab": 0}
for w in ["ab", K, "ab", K]:
    d[w] = d[w] + 1
print(len(d), d["ab"])
e = {K: 5, "cd": 6}
t = 0
for k in {"ab": 1, "cd": 2}:
    t = t * 10 + e[k]
print(t)"""),
    # A number is no address: these held both and must never read one as text.
    ("mixed", """d = {1: 10, "ab": 20, 5000000000: 30, -5: 40}
print(d[K], d[1], d[5000000000], d[-5], M in d, 2 in d)
d[K] = 5
d[3] = 6
d[M] = 7
d[M] = 8
print(len(d), d["ab"], d[3], d[M], d[1])
e = {1: 1, K: 2, "ab": 3}
print(len(e), e["ab"], e[1])
s = {1, "ab"}
s.add(K)
s.add(M)
print(len(s), M in s, 1 in s, 3 in s)
print(K in [1, "ab", 2], M in [1, "ab", 2], 1 in [1, "ab"])"""),
    ("none", """d = {None: 1, "ab": 2}
k = None
print(k in d, d[K], M in d)
e = {"ab": 2}
print(k in e, len({None: 1, K: 2, "ab": 3}))"""),
    ("tuple", """d = {("ab", 1): 5, (M, 2): 6}
x = d[(K, 1)] + 0
y = d[("zq", 2)] + 0 if (M, 2) in d else 0
print(x, (K, 2) in d)"""),
    ("numbers", """d = {5: 1, 6: 2}
print(K in d, 5 in d, d[6])
n = 5
d[n] = 4
print(len(d), d[5])"""),
]

PROGRAMS = {
    # The library does not say that `k` is a string.
    "an_unstated_parameter": """import lib_key
from lib_key import unstated, handed_on, either, given, Box


def mk(a, b):
    return a + b


print(unstated("ab"), unstated(mk("a", "b")), unstated(mk("z", "q")), unstated(5))
print(unstated(k=mk("c", "d")), handed_on(mk("a", "b")), lib_key.unstated("cd"))
print(either("ab"), either(mk("a", "b")), either(3), either(4), either("zq"))
print(either(mk("it's", "\\n")), given({"ab": 1}, "ab"), given({"ab": 1}, "zq"))
print(given({5: 1, 6: 2}, 5))
b = Box()
print(b.has("ab"), b.has("zq"))
""",
    "an_escape": """D = {"it's\\n": 2, 'q"r': 3, "b\\\\n": 4}


def get(k: str):
    return D[k]


def mk(a, b):
    return a + b


print(get("it's\\n"), get(mk('q"', "r")), D["b\\\\n"], get(mk("it's", "\\n")))
""",
    # One function that is given both kinds of dict, and both kinds of key.
    "a_parameter": MADE + """def has(d, k):
    return k in d


def get(d, k):
    return d[k]


def put(d, k, v):
    d[k] = v


def has_either(d, k):
    return k in d


def run():
    d = {"ab": 1, "cd": 2}
    put(d, mk("a", "b"), 9)
    print(len(d), d["ab"], get(d, made("c", "d")), has(d, mk("z", "q")))
    print(has_either({5: 1, 5000000000: 2}, 5), has_either({5: 1}, 6))
    print(has_either(d, mk("a", "b")), has_either(k=mk("z", "q"), d=d))


run()
""",
    "a_module_variable": MADE + """D = {"ab": 1, "cd": 2}
S = {"ab", "cd"}
E = {"ab": 1, "ab": 2}
F = {"ab", "ab", "cd"}
K = mk("a", "b")


def get(k):
    if k in D:
        return D[k]
    return 0


def put(k):
    D[k] = 6


print(get(K), get(mk("z", "q")), K in S, D[K], len(E), E["ab"], len(F))
put(made("a", "b"))
print(len(D), D["ab"])
""",
    "a_field": MADE + """class One:
    def __init__(self):
        self.d = {"ab": 1, "cd": 2}

    def get(self, k):
        return self.d[k]


class Two:
    def __init__(self):
        self.d = {"ab": 3, "cd": 4}
        self.n = 1

    def has(self, k):
        return k in self.d


o = One()
print(o.get(mk("a", "b")), o.get(made("c", "d")))
t = Two()
print(t.has(mk("a", "b")), t.has(mk("z", "q")))
""",
    "another_library": MADE + """b = Box()
k = mk("a", "b")
print(table("ab"), table(k), table(mk("z", "q")))
print("ab" in b.d, k in b.d, "zq" in b.d)
""",
    "a_library_compares_containers": """from lib_key import (
    set_eq, set_le, set_lt, set_ge, set_gt)


def mk(a, b):
    return a + b


a = {"ab"}
b = {mk("a", "b")}
c = {mk("a", "b"), "cd"}
print(set_eq(a, a), set_eq(a, b), set_eq(b, a), set_eq(a, c))
print(set_le(a, b), set_le(a, c), set_le(c, a))
print(set_lt(a, c), set_lt(a, a), set_gt(c, a), set_ge(a, a))
print(set_eq({1, 2}, {2, 1}), set_le({1}, {1, 2}), set_lt({1}, {1}))
""",
}


def cases():
    for name, body in BODIES:
        for i, (k, m) in enumerate(zip(AB, ZQ)):
            text = MADE + "def run():\n" + "".join(
                f"    {line}\n" for line in
                body.replace("K", k).replace("M", m).split("\n")) + "\n\nrun()\n"
            yield case(f"{name}_{i}", text)
    for name, text in PROGRAMS.items():
        yield case(name, text)


def case(name, text):
    files = {"lib_key.py": LIB, "p.py": text}
    return name, files, "p.py", O.runs, O.by_cpython(files, "p.py")


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal key text"))
