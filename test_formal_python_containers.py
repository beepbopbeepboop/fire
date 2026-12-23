#!/usr/bin/env python3
"""Containers of Python programs, as CPython has them
(`formal/spelled_out.py`, `formal/dict_walks.py`, `formal/list_methods.py`).

The expected output is what CPython prints for the same program.

    python3 test_formal_python_containers.py [case ...]
"""

import sys

import test_formal_operators as O

PROGRAMS = {
    "enumerate": '''XS = ["a", "b", "c"]
for i, x in enumerate(XS):
    if i == 1:
        continue
    print(i, x)
print(i, x)


def f(xs):
    n = 0
    for i, x in enumerate(xs, 1):
        for j, y in enumerate(xs):
            n += x * y * i * j
        i = 100
    else:
        n += 1
    return n


print(f([1, 2, 3]))
for i, (a, b) in enumerate([(1, 2), (3, 4)]):
    print(i, a, b)
''',
    "own_enumerate": '''def enumerate(xs):
    return [(7, 8)]


for a, b in enumerate([1]):
    print(a, b)
''',
    "dict_views": '''d = {"a": 1, "b": 2}
for k, v in d.items():
    print(k, v)
for v in d.values():
    print(v + 1)
for k in d.keys():
    print(k)


def f(e):
    n = 0
    for k, v in e.items():
        e[k] = v + 1
        n += v
    return n


def key_of(e, value):
    for k, v in e.items():
        if v == value:
            return k
    return ""


print(f(d), d["a"], key_of(d, 3), key_of(d, 9) == "")
''',
    "get": '''def mk(a, b):
    return a + b


d = {"ab": 1, "b": 2}
print(d.get(mk("a", "b"), 9), d.get("q", 9), d.get("b", 0) + 1)
e = {"x": "y"}
print(e.get("x"), e.get("z"), e.get("z") is None, e.get("w", "no"))
xs = {1: [1, 2], 3: [4]}
for k in [1, 3, 5]:
    v = xs.get(k)
    if v is not None:
        print(k, len(v), v[0])
fs = {1: 2.5}
print(fs.get(1, 0.0) * 2, fs.get(2, 0.5), {1: True}.get(5, False))


def count(words):
    seen = {}
    for w in words:
        seen[w] = seen.get(w, 0) + 1
    return seen


r = count(["a", "b", "a"])
print(r["a"], r["b"], r.get("c", 0))
''',
    "own_get": '''class C:
    def __init__(self):
        self.n = 3

    def get(self, k, o):
        return self.n + k + o


c = C()
print(c.get(1, 2))
''',
    "undeclared_dict": '''def value(d, k):
    return d[k]


def total(d):
    n = 0
    for k in d:
        n += d[k]
    return n + len(d)


print(value({1: 5, 7: 8}, 7), total({1: 2, 3: 4}), total({7: 1}))
''',
    "many_keys": '''def squares(n):
    a = {}
    b = {}
    for i in range(n):
        a[i] = i * i
        b[i * 3] = i
    return a[n - 1] + len(a) + b[6]


def drop(d, ks):
    for k in ks:
        del d[k]
    return len(d)


print(squares(100), squares(3))
print(drop({1: 2, 3: 4, 5: 6}, [1, 5]))
''',
    "computed_elements": '''def g(n):
    return n + 1


def first():
    return xs[0] + len(xs)


n = 3
xs = [g(1), n, n + 1]
d = {"a": g(4)}
s = {g(1), 5}
ys = [xs, [g(5)]]
print(xs[0], xs[2], d["a"], len(s), 2 in s, first())
print(ys[0][0], len(ys), ys[1][0])
for y in ys:
    print(len(y))
''',
    "append_and_pop": '''XS = []
NAMES = ["a"]


def fill(n):
    for i in range(n):
        XS.append(i * 2)


def drain(xs):
    while xs:
        print(xs.pop(), len(xs))


fill(500)
print(len(XS), XS[499], XS[-1], XS.pop(), len(XS), XS.pop(0), XS[0])
NAMES.append("b" + "c")
print(NAMES[1], len(NAMES), NAMES.pop(), len(NAMES))
drain([1, 2, 3])


def reset():
    global XS
    XS = [7]
    XS.append(8)


reset()
XS.append(1)
print(XS.pop(1), XS[1], len(XS))
''',
    "walk_of_strings": '''NAMES = {"ab": 1, "c": 2}
for name in NAMES:
    print(name, len(name), name == "c")
''',
    "any_and_all": '''print(any([0, 0]), all([1, 2]), any(x > 2 for x in [1, 5]), max([-5, -3]))
''',
    "zip_and_reversed": '''for a, b in zip([1, 2, 3], ["x", "y"]):
    print(a, b)
for x in reversed([1, 2, 3]):
    print(x)
''',
    "max_and_min_of_a_parameter": '''def f(xs):
    m = max(xs)
    return m, min(xs)
a, b = f([3, 9, 4])
print(a, b)
''',
    "sum_of_two": '''def f(xs):
    return 1, sum(xs), sum(xs, 10)
a, b, c = f([3, 9, 4])
print(a, b, c)
''',
    "folds_of_views": '''d = {"k": 2, "j": 7}
print(max(d.values()), sum(d.values()), max([v for k, v in d.items()]))
for k in d.keys():
    print(k)
print(",".join(d), ",".join(d.keys()))
''',
    "comprehensions_over_views": '''def f(d, xs, s):
    a = [k + 1 for k in d.keys()]
    b = [v * 2 for v in d.values() if v > 1]
    c = [i * x for i, x in enumerate(xs) if i]
    e = [x + y for x, y in zip(xs, a)]
    g = [x for x in reversed(xs)]
    h = [c.upper() for c in s if c != "a"]
    print(a[0], b[0], c[1], e[1])
    print(len(e), g[0], h[1], sum(b))
    print("".join([c for c in s if c > "a"]), "".join(c + "." for c in s))
f({1: 2, 3: 1}, [5, 6, 7], "banana")
x = {k: v for k, v in {"a": 1}.items()} if 0 else 3
print(x)
''',
    "comprehensions_over_zip": '''names = ["ab", "c"]
ages = [3, 4]
d = {n: a for n, a in zip(names, ages)}
print(d["c"], len(d))
inv = {v: k for k, v in d.items()}
print(inv[3], [n for n in names][0], [n + "!" for n in names][1])
''',
    "equal_lists": '''a = [3, 1, 2]
print(a == [3, 1, 2], a != [3, 1], a == [3, 1, 4], [1] == [1], (1, 2) == (1, 2))
if a == [3, 1, 2]:
    print("y")
b = ["x", "yy"]
b2 = ["x", "y" + "y"]
print(b == b2, b != b2, b == ["x", "z"])
''',
    "equal_dicts": '''def f(a, b):
    return a == b
print(f([1, 2], [1, 2]), f([1], [2]))
d = {"a": 1, "b": 2}
e = {"b": 2, "a": 1}
print(d == e, d != e, d == {"a": 1})
assert [1, 2] == [1, 2]
print([i * 2 for i in range(3)] == [0, 2, 4])
''',
    "a_range_to_a_choice": '''xs = [5, 6, 7]
a = [1, 2]
n = (len(xs) if len(xs) < len(a) else len(a))
print(n)
m = 2
e = [7 for i in range(m if m < 3 else 3)]
print(len(e))
e = [7 for i in range(5 if m < 3 else 3)]
print(len(e))
e = [7 for i in range(len(xs))]
print(len(e))
''',
    "ranges_with_steps": '''m = 3
s = -1
print(len([i for i in range(m, 0, s)]), [i for i in range(m, 0, s)][1], len([i for i in range(m, 9, 0 - s * 2)]), len([i for i in range(m, 1)]))
''',
    "join_of_numbers": '''print(", ".join([str(i) for i in range(4)]))
''',
    "own_sum": '''def sum(xs):
    return 5


print(sum([1, 2]))
''',
    "a_list_a_loop_fills": '''def f(n):
    xs = []
    for i in range(n):
        if i % 2:
            xs.append(i)
    print(len(xs), xs[3])


f(20)
''',
    "max_of_several": '''xs = [1, 2, 3]
def s(x):
    print(x)
    return x
print(max(xs[0], 2), min(s(4), s(2), s(3)), max(xs[1], 2) + 1, max("ab", "b" + "c"))
''',
}

LIBRARY = {
    "lib_kept.py": '''def g(n):
    return n + 1


XS = [g(1), 5]
LOG = [10]
D = {"a": 7, "b": 2}


def ask():
    return XS[0] + len(XS) + D["a"]


def log(n):
    LOG.append(n)
    return len(LOG)


def last():
    return LOG.pop()


def label(n):
    for i, x in enumerate(XS):
        if x == n:
            return i
    return D.get("b", -1) + D.get("z", 40)
''',
    "p.py": '''from lib_kept import ask, label, last, log

print(ask(), log(1), log(2), last(), last(), log(3))
print(label(5), label(9))
''',
}

MIXED = {
    "lib_log.py": '''LOG = ["start"]


def last(line):
    LOG.append(line)
    return LOG.pop()
''',
    "p.py": "from lib_log import last\n\nprint(last(\"one\"))\n",
}

STOPS = {
    "a_changed_dict": '''def f(d, e):
    for k in e:
        d[k + 10] = 1


d = {1: 2}
f(d, d)
''',
    "max_of_nothing": "def f(xs):\n    return max(xs)\n\n\nprint(f([]))\n",
    "pop_of_nothing": "xs = [1]\nxs.pop()\nxs.pop()\n",
}


def stops(arch, folder, file, _want):
    """The program ends with an error, as it does in CPython."""
    out = O.runs(arch, folder, file, "nothing")
    return None if out and "exit 1" in out else out or "it ran to its end"


def cases():
    for name, text in PROGRAMS.items():
        files = {"p.py": text}
        yield name, files, "p.py", O.runs, O.by_cpython(files, "p.py")
    yield "a_library", LIBRARY, "p.py", O.runs, O.by_cpython(LIBRARY, "p.py")
    yield ("refused_text_among_what_an_importer_gives", MIXED, "p.py",
           O.refused, "`LOG.append(...)`")
    for name, text in STOPS.items():
        yield name, {"p.py": text}, "p.py", stops, None


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal python containers"))
