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
    # equal_dicts' shape with a number call beside the list ones: the lists are
    # compared by their elements in the copy made for them, and the numbers by
    # their words in the function the number calls keep
    # (formal/true_division.py's copies_for_kinds).
    "list_equality_mixed_kinds": '''def f(a, b):
    return a == b
print(f([1], [1]), f([1], [2]), f(1, 1), f(1, 2))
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
    "sorted_and_list": '''xs = [3, 1, 2]
ys = list(xs)
ys[0] = 9
print(xs[0], ys[0], len(ys))
for x in sorted(xs):
    print(x)
zs = sorted(xs)
print(zs[0], zs[2], xs[0])
''',
    "sets_made_and_combined": '''s = set([1, 2, 2, 3])
print(len(s), 2 in s)
t = {2, 3, 4}
print(len(s.union(t)), len(s.intersection(t)), len(s.difference(t)))
''',
    "dict_copies": '''d = {"b": 1, "a": 2}
e = dict(d)
e["b"] = 5
print(d["b"], e["b"])
for k in sorted(d):
    print(k, d[k])
for k in sorted(d.keys()):
    print(k)
print(",".join(sorted(d)), list(range(4))[2], len(list(d.values())))
w = "hello"
print("".join(sorted(w)), len(set(w)), list(w)[1])
''',
    "sorted_in_a_function": '''def f(xs):
    ys = sorted(xs)
    return ys[0]
print(f([5, 4, 6]), f([2, 1]))
s = [2, 1]
s = sorted(s)
print(s[0])
print(sorted([2, 1]))
print(list(range(3)))
''',
    "sets_of_a_module": '''s = {1, 2}
t = {2, 3, 4}
print(len(s | t), len(s & t), len(s - t), len(s ^ t))
def f(a, b):
    c = a | b
    return len(c), 3 in c
x, y = f(s, t)
print(x, y)
''',
    "sets_of_strings": '''def mk(a, b):
    return a + b
s = {"ab", "cd"}
t = {mk("a", "b"), "ef"}
print(len(s | t), len(s.intersection(t)), "ef" in (s | t))
def f():
    s = {"ab", "cd"}
    t = {mk("a", "b"), "ef"}
    u = s | t
    print(len(u), len(s & t))
    for x in s - t:
        print(x)
f()
k = 6
print(k | 1, k & 3, k - 1)
''',
    "shown_in_a_function": '''def f(xs):
    print(xs)
    print(len(xs), xs)
f([1, 2])
f([])
''',
    "shown_strings": '''xs = []
for i in range(3):
    xs.append(i)
print(xs)
def g():
    ys = []
    for i in range(3):
        ys.append("a" + str(i))
    print(ys, len(ys))
g()
''',
    "shown_by_str": '''a, b = [1, 2], (3, 4)
print(a, b)
print(f"{a} {b}", str(a))
m = f"{a}"
print(m)
''',
    "shown_displays": r'''xs = ["a", "it's", 'q"\'', "\n\t\\", "\x01"]
print(xs, xs[0])
d = {"k": [1, 2], "j": []}
print(d)
print({"a": 1, "b": 2}, {1: "x"}, (1,), (1, "a", True, None), [True, False], [], ())
print([[1, 2], [3]], [("a", 1)])
t = (1, 2)
print(t, (5,), str(t) + "!")
b = [x > 1 for x in [1, 2]]
print(b)
''',
    "shown_results": '''def f():
    return [1, 2]
r = f()
print(r)
print(r)
print(sorted([3, 2]))
s = "hey"
print(list(s), sorted(s))
print([c for c in s], [s[0]], (s[1],))
print(repr([1]), f"{[1, 2]} x")
''',
    "shown_nested": '''m = [[0, 0, 0] for _ in range(2)]
m[1][2] = 5
print(m)
t = [(i, i * i) for i in range(3)]
for a, b in t:
    print(a, b)
print(t)
print(sum(x for r in m for x in r))
''',
    "shown_dicts": '''d = {"b": 1, "a": 2}
print(d, sorted(d), max(d.values()))
for k, v in d.items():
    print(k, v)
print(sorted(d.values()), list(d))
''',
    "lists_added": '''a = [1, 2]
b = [3]
c = a + b
print(c, len(a + b))
def f(x, y):
    z = x + y
    return z[2]
print(f(a, b))
d = a * 2
print(d)
''',
    "slices": '''xs = [1, 2, 3, 4]
print(xs[1:3], xs[:2], xs[-2:], xs[::-1])
def f(q):
    return sum(q[1:])
print(f(xs))
s = "hello"
print(s[1:3], s[:2], s[::-1])
''',
    "a_list_a_function_makes": '''def fib(n):
    a, b = 0, 1
    out = []
    while a < n:
        out.append(a)
        a, b = b, a + b
    return out
print(fib(50))
print(sum(fib(50)))
''',
    "a_sum_where_a_container_is_walked": '''def f(n):
    return [n, 2]
k = 3
for x in f(k + 1):
    print(x)
print(4 in f(k + 1), [y for y in f(k + 1)])
''',
    "an_index_where_a_container_is_walked": '''def main():
    m = [[1, 2], [3, 4]]
    i = 0
    for y in m[i + 1]:
        print(y)
    print(4 in m[i + 1], [y for y in m[i + 1]][0])
main()
''',
    "a_slice_where_a_container_is_walked": '''def main():
    m = [1, 2, 3, 4]
    i = 0
    for y in m[i + 1:i + 3]:
        print(y)
main()
''',
    "choices_walked": '''def main():
    m = [1, 2, 3, 4]
    i = 0
    for y in [i + 1, i + 5]:
        print(y)
    for y in (m if i + 1 else [1]):
        print(y)
    print(2 in [i + 2])
main()
''',
    "a_range_to_a_sum": '''m = 2
print(len([i for i in range(m + 1)]))
for i in [j * 2 for j in range(1, m + 3)]:
    print(i)
''',
    "rows_a_loop_makes": '''def f(n):
    out = []
    for i in range(n):
        row = []
        for j in range(2):
            row.append(i * 10 + j)
        out.append(row)
    for r in out:
        print(r[0], r[1])
f(3)
''',
    "displays_a_loop_puts_away": '''def f(n):
    out = []
    for i in range(n):
        out.append([i, i + 1])
    for r in out:
        print(r[0], r[1])
f(3)
''',
    "rows_in_a_dict": '''def f():
    out = {}
    for i in range(3):
        row = [i, 7]
        out[i] = row
    return out
x = f()
print(x[0][0], x[2][0])
''',
    "rows_of_the_module": '''out = []
for i in range(3):
    row = [i, 7]
    out.append(row)
print(out[0][0], out[2][0])
''',
    "rows_a_function_makes": '''def mk(i):
    return [i]
out = []
for i in range(3):
    out.append(mk(i))
print(out)
''',
    "results_read_after_calls": '''def mk(i):
    return [i, i + 1]
def litter(n):
    a = [n, n, n, n]
    return a[0]
def main():
    p = mk(3)
    q = mk(5)
    k = litter(7)
    print(p, q, k, p[0] + q[1])
    r = [mk(9), mk(8)]
    litter(1)
    print(r)
main()
''',
    "primes": '''def is_prime(n):
    if n < 2:
        return False
    i = 2
    while i * i <= n:
        if n % i == 0:
            return False
        i += 1
    return True
primes = [n for n in range(30) if is_prime(n)]
print(primes)
print(f"{len(primes)} primes, last {primes[-1]}")
''',
    "products": '''def matmul(a, b):
    out = []
    for i in range(len(a)):
        row = []
        for j in range(len(b[0])):
            t = 0
            for k in range(len(b)):
                t += a[i][k] * b[k][j]
            row.append(t)
        out.append(row)
    return out
print(matmul([[1, 2], [3, 4]], [[5, 6], [7, 8]]))
''',
    "averages": '''data = {"x": [1, 2, 3], "y": [4, 5]}
for name, vals in data.items():
    avg = sum(vals) / len(vals)
    print(name, avg, max(vals))
total = 0
for v in data.values():
    total += sum(v)
print("total", total)
''',
    "a_key_a_function_makes": '''def f(text):
    return text.lower()
c = {f("Ab"): 1}
for k in sorted(c):
    print(k)
''',
    "a_loop_and_then_the_end": '''def f(n):
    out = []
    for i in range(n):
        row = []
        for j in range(2):
            row.append(i * 10 + j)
        out.append(row)
    print(7)
f(3)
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

#: What has no room in the build that reads the kinds from the source.
OUTGROWN = {
    "a_thousand_appended": '''out = []
for i in range(1000):
    out.append(i)
print(out[999], len(out))
print(out == [1])
print(sorted(out)[0], str(out)[:5])
''',
    "a_long_comprehension": '''def f(n):
    return [i * 2 for i in range(n)]
x = f(500)
print(x[499], sorted(x)[1])
print(x)
''',
    "a_large_dict": '''d = {}
for i in range(700):
    d[i] = i * i
print(d)
print(len(d), sum(d.values()))
''',
    "found_primes": '''def primes(n):
    out = []
    for i in range(2, n):
        for p in out:
            if i % p == 0:
                break
        else:
            out.append(i)
    return out
print(primes(3000))
''',
    "nine_hundred_calls_deep": '''def down(n):
    x = [n, 1]
    return 0 if n == 0 else down(n - 1) + x[1]
print(down(900))
''',
}


def cases():
    for name, text in PROGRAMS.items():
        files = {"p.py": text}
        yield name, files, "p.py", O.runs_first, O.by_cpython(files, "p.py")
    for name, text in OUTGROWN.items():
        files = {"p.py": text}
        yield name, files, "p.py", O.runs, O.by_cpython(files, "p.py")
    yield "a_library", LIBRARY, "p.py", O.runs, O.by_cpython(LIBRARY, "p.py")
    yield ("refused_text_among_what_an_importer_gives", MIXED, "p.py",
           O.refused, "`LOG.append(...)`")
    for name, text in STOPS.items():
        yield name, {"p.py": text}, "p.py", stops, None


if __name__ == "__main__":
    sys.exit(O.main(cases(), "formal python containers"))
