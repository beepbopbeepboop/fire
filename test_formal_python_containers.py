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
