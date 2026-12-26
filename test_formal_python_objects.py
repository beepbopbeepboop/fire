#!/usr/bin/env python3
"""Programs the formal backend compiles with values that say what they are
(`formal/python_objects.py`), against CPython on both architectures.

    python3 test_formal_python_objects.py [-v] [case ...]

A program here is refused by the typed path and built by the second one. Four
things are asked: that it prints what CPython prints; that a program CPython
stops, stops with the same exception; that what is not lowered is refused with
the FIRST refusal, and by its name; and that a program the typed path builds
never reaches the second one.
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import COMPILE_TIMEOUT_S, run_captured                        # noqa: E402

ARCHES = ("arm64", "x86_64")

# Scopes, calls, classes, loops, unpacking, comprehensions, formatting.
LANGUAGE = r'''import_free = "scopes, calls and classes"


def order(tag, value):
    print("eval", tag)
    return value


def many(a, b=2, *rest, c=3, d):
    return (a, b, rest, c, d)


def outer():
    n = 0

    def bump(by=1):
        nonlocal n
        n += by
        return n
    return bump


def counters():
    fs = []
    for i in range(3):
        fs.append(lambda: i)
    gs = [lambda i=i: i for i in range(3)]
    hs = [lambda: j for j in range(3)]
    return [f() for f in fs], [g() for g in gs], [h() for h in hs]


total = 0


def add_total(x):
    global total
    total += x
    return total


def deco(tag):
    def wrap(f):
        def inner(*args):
            return tag + ":" + str(f(*args))
        return inner
    return wrap


@deco("A")
@deco("B")
def base(x, y=1):
    return x * y


class Animal:
    kind = "animal"
    count = 0

    def __init__(self, name, legs=4):
        self.name = name
        self.legs = legs
        Animal.count += 1

    def speak(self):
        return self.name + " makes a noise"

    @property
    def shout(self):
        return self.name.upper() + "!"

    @staticmethod
    def add(a, b):
        return a + b

    @classmethod
    def make(cls, *names):
        return [cls(n) for n in names]

    def __repr__(self):
        return f"{type(self).__name__}({self.name!r}, {self.legs})"


class Dog(Animal):
    kind = "dog"

    def __init__(self, name):
        super().__init__(name, legs=3 + 1)
        self.__secret = [name]

    def speak(self):
        return super().speak() + " (woof)"

    def secret(self):
        return self.__secret

    def __str__(self):
        return "Dog " + self.name


def loops():
    out = []
    for i in range(6):
        if i == 1:
            continue
        if i == 4:
            break
        out.append(i)
    else:
        out.append("never")
    for x in []:
        pass
    else:
        out.append("empty")
    n = 3
    while n:
        n -= 1
        if n == 1:
            continue
    else:
        out.append("done")
    while True:
        n += 1
        for k in range(3):
            if k == n:
                break
        else:
            break
    out.append(n)
    return out


def unpack():
    a, b = 1, 2
    a, b = b, a
    (c, d), *e = [(3, 4), 5, 6]
    *f, g = "xyz"
    h = i = [0]
    h.append(1)
    j, [k, *l] = "a", ("b",)
    xs = [0, 1, 2, 3, 4]
    xs[1:3] = "pq"
    xs[-1] += 10
    n = 0
    n, xs[n] = 2, "first"
    del xs[1]
    return a, b, c, d, e, f, g, h is i, i, j, k, l, xs, n


def main():
    print(many(order("a", 1), d=order("d", 4)))
    print(many(1, 5, 6, 7, d=8, c=9), many(d=1, a=2))
    f = outer()
    g = outer()
    print(f(), f(), f(10), g(), f(by=5))
    print(counters())
    print(add_total(3), add_total(4), total)
    print(base(3), base("ab", 2))
    a = Animal("cat")
    d = Dog("rex")
    print(a, d, [a, d], a.speak(), d.speak(), d.secret(), d.shout)
    print(Animal.count, d.count, Dog.kind, a.kind, Animal.add(1, 2), d.add("x", "y"))
    print(Dog.make("p", "q"), isinstance(d, Animal), isinstance(a, Dog), issubclass(Dog, Animal))
    print(type(d) is Dog, type(d) == Animal, type(a).__name__, d.name, d == d, d == a, d != a)
    m = d.speak
    print(m(), Animal.speak(d), callable(m), callable(3))
    d.extra = 5
    d.kind = "own"
    print(d.extra, d.kind, Dog.kind)
    del d.kind
    print(d.kind)
    a.legs += 2
    print(a.legs)
    print(loops())
    print(unpack())
    x = order("l", 0) or order("r", []) or order("s", "last")
    y = order(1, 1) < order(2, 2) < order(3, 0) < order(4, 9)
    print(x, y, 1 < 2 < 3, 3 > 2 > 2, 1 == 1.0 == True)
    print([order("list", 1), order("list", 2)][order("index", 0)])
    if (z := order("w", 5)) > 3:
        print(z)
    print([y for x in range(4) if x % 2 for y in range(x)], [[i * j for i in range(3)] for j in range(2)])
    print([(z := i) for i in range(3)], z)
    print(sum(i * i for i in range(5)), any(x > 3 for x in [1, 5]), all(x for x in []))
    print(list(map(lambda x, y: x + y, [1, 2], [3, 4, 5])), list(filter(None, [0, 1, "", "a"])))
    print(list(zip([1, 2, 3], "ab")), list(enumerate("ab", 5)), list(reversed([1, 2, 3])))
    print(sorted(["b", "A", "c"], key=str.lower, reverse=True), sorted([(2, "a"), (1, "b"), (2, "A")]))
    it = iter([1, 2])
    print(next(it), next(it), next(it, "end"))
    s = "hello world"
    print(s.split(), s.replace("o", "0", 1), s.find("w"), s[::-1], s.partition(" "), "-".join(["a", "b"]))
    print("%s is %d and %.2f %r" % ("x", 3, 2.5, "q"), "{:>5}|{:<5}|{:^5}".format(1, "a", 2.5))
    print("{0} {1} {0}".format("a", "b"), "{x}-{y:03d}".format(x=1, y=7))
    print(1, 2, sep="", end="!\n")
    print()
    print("", end="")
    print(*[1, 2], sep=",")
    w = 6
    print(f"{s!r:>15}|{w:0{w}d}|{w * 1.5:.{2}f}|{{}}")
    assert w == 6, "no"
    t = ()
    t += (1,)
    ll = kk = [1]
    ll += [2]
    ll *= 2
    print(t, kk)
    q = [3, 1, 2]
    q.sort(reverse=True)
    q.insert(1, 9)
    print(q, q.pop(), q.pop(0), q, q.index(9), q.count(2))
    print(None is None, None == 0, [] == [], (1, 2) < (1, 3), [1] + [2], "a" * 3, [0] * 2)
    print(max([1, 5, 3]), min("b", "a"), max([], default=None), max(["aa", "b"], key=len), sum([[1], [2]], []))


main()
'''

# Values whose kind changes at run time, closures, recursion, text, numbers.
VALUES = r'''def say(x):
    print("say", x)
    return x


def pick(flag):
    if flag:
        v = "text"
    else:
        v = 0
    return v


def rec(n):
    return [n] + rec(n - 1) if n > 0 else []


def even(n):
    return True if n == 0 else odd(n - 1)


def odd(n):
    return False if n == 0 else even(n - 1)


def grow(x, acc=[]):
    acc.append(x)
    return acc


def swap(xs, i, j):
    xs[i], xs[j] = xs[j], xs[i]


def closure_loop():
    out = []
    for name in ("a", "b"):
        def show(suffix=name):
            return name + suffix
        out.append(show)
    return [f() for f in out]


def deep_closure(a):
    def one(b):
        def two(c):
            nonlocal a
            a += b * c
            return a
        return two
    return one


def compose(*fs):
    def run(x):
        for f in reversed(fs):
            x = f(x)
        return x
    return run


class Node:
    def __init__(self, value, next=None):
        self.value = value
        self.next = next


class Stack:
    limit = 3

    def __init__(self):
        self.items = []

    def push(self, x):
        if len(self.items) >= self.limit:
            return False
        self.items.append(x)
        return self

    def pop(self):
        return self.items.pop() if self.items else None

    def index(self, x):
        return "own index " + str(x)

    @property
    def size(self):
        return len(self.items)



class Base:
    def run(self):
        return self.step(1)

    def step(self, n):
        return ("base", n)


class Mid(Base):
    pass


class Leaf(Mid):
    def step(self, n):
        return ("leaf", super().step(n + 1))


def main():
    print(pick(True), pick(False), pick(""), rec(4), even(10), odd(7))
    print(grow(1), grow(2), grow(3, []), grow(4))
    xs = [1, "two", None, 4.0, (5,), [6]]
    swap(xs, 0, -1)
    print(xs, len(xs), xs[1:4], xs[-2][0])
    print(closure_loop())
    f = deep_closure(1)(2)
    print(f(3), f(4))
    print(compose(str, lambda x: x + 1, abs)(-5) + "!")
    print(sorted([3, 1, 2], reverse=say(True), key=say(None)))
    print(max(say(1), say(2)), max([1, 2], key=lambda x: -x), min([(2, "b"), (1, "z")]))
    n = Node(1, Node("two", Node(None)))
    while n:
        print(n.value, end=" ")
        n = n.next
    print()
    s = Stack()
    print(s.push(1).push("b").push([1]).push(4), s.size, s.pop(), s.pop(), s.pop(), s.pop(), s.index(3))
    print([1, 2].index(2), "abc".index("c"))
    print(Leaf().run(), Mid().run(), isinstance(Leaf(), Base))
    a = b = c = 0
    a, (b, c) = 1, (2, 3)
    print(a, b, c)
    i = 0
    while i < 10:
        i += 1
        if i % 2:
            continue
        if i > 6:
            break
        print(i, end=",")
    print("|", i)
    x = 5
    print("big" if x > 3 else "small", x if x > 10 else None, not x, not not x)
    print(0 or "default", None or 0, 1 and "yes", "" and 1)
    print(7 // 2, -7 // 2, 7 % -3, -7 % 3, 7.5 // 2, -7.5 % 2, 2 ** 10, 7 / 2, 1 / 3, 10 / 5)
    print(1e16, 1e15, 123456789.123, 1e-4, 1e-5, 0.1 + 0.2, 1.0, -0.0, 3.14159, 100.0)
    print(int("42") + int(3.9) + int(-3.9), float("2.5"), str(1.0), int("ff", 16), int("-0b11", 0), bool("0"))
    print(repr("it's"), repr('a"b'), repr('\'"'), repr("a\nb\t\\"), "a\\b", 'tab\tq')
    print("abc" < "abd", "Z" < "a", "" < "a", "abc" == "abc", "a" in "abc", "" in "abc", "x" not in "abc")
    print("a,b,,c".split(","), "  x  y ".split(), "x".split(","), "a b c d".split(" ", 2), "a b c".rsplit(" ", 1))
    print("abc".center(9, "*"), "7".zfill(3), "-7".zfill(4), "ab".ljust(4) + "|", "ab".rjust(4), "Hello".swapcase())
    print("hello world".title(), "hELLO".capitalize(), "a1".isalnum(), "12".isdigit(), "".isdigit(), "aB".isupper())
    print("banana".count("an"), "banana".rfind("an"), "banana".startswith("ba"), "banana".endswith(("x", "na")))
    print("xxabxx".strip("x"), "abc".lstrip("ba"), " a ".rstrip() + "|", "a\nb\n".splitlines(), "a\nb".splitlines(True))
    print([str(i) for i in range(3)], ", ".join(str(i) for i in range(3)), "".join(reversed("abc")))
    print(list("abc"), tuple("ab"), list(range(3)), tuple([1, 2]), list((1, 2)), range(3), list(range(5, 0, -2)))
    print([1, 2] == [1, 2], [1, 2] < [1, 3], (1, "a") == (1, "a"), [1] == (1,), 1 == "1", None == False)
    print(bin(5), hex(255), oct(8), bin(-5), chr(65), ord("a"), abs(-3), abs(-2.5), round(2.5), round(3.14159, 2))
    print(divmod(7, 2), divmod(-7, 2), pow(2, 5), pow(3, 4, 5), 5 & 3, 5 | 3, 5 ^ 3, ~5, 1 << 4, -16 >> 2)
    print(True + True, True * 3, sum([True, False, True]), True == 1, -True)
    print(type(1), type("a"), type(None), type([]), type(1.5), type(True), type((1,)), type(main).__name__, type(len).__name__)
    print(str(None) + str(True), [None, True, 1.5, "s"], (None,), print("inner"))
    del xs[0], xs[-1]
    print(xs)


main()
'''

# Identity, laziness, class variables, numbers near 2 ** 63, slices.
MORE = r'''"""a docstring"""


def say(x):
    print("say", x)
    return x


class Bag:
    """also"""
    names = ["a"]
    total: int = 0
    unset: int

    def __init__(self, *xs):
        self.xs = list(xs)
        self.run = lambda y: y * 2
        self.title = "bag"

    def each(self, f):
        return [f(x) for x in self.xs]

    def __hidden(self):
        return "hidden"

    def show(self):
        return self.__hidden() + self.title

    def upper(self):
        return "own upper"

    @classmethod
    def named(cls):
        return cls.__name__, cls.total

    @staticmethod
    def twice(f):
        return lambda x: f(f(x))


class Empty(Bag):
    total = 5

    def __init__(self):
        pass


def shadow(list, str="s"):
    len = 3
    return list, str, len


def early(x):
    for i in x:
        if i > 1:
            return i
    return "none found"


def nested_default(a, b=[0], *, k="k"):
    b[0] += a
    return b, k


def gen_count(n):
    return sum(1 for _ in range(n))


def main():
    s, t = "a", "a"
    print(None is None, True is True, [] is [], s is s, type(1) is int, type(s) is str)
    xs = [1, 2, 3]
    for x in xs:
        if len(xs) < 6:
            xs.append(x * 10)
    print(xs)
    b = Bag(1, 2)
    print(b.run(4), b.each(b.run), b.show(), b.upper(), "x".upper(), Bag.names is b.names, Bag.named())
    b.names.append("b")
    b.total += 3
    print(Bag.names, Bag.total, b.total, Empty().total, Empty.named(), Bag.twice(lambda v: v + 1)(0))
    print(shadow([1]), shadow(1, str=2))
    print(early([0, 1, 5, 7]), early([]))
    print(nested_default(1), nested_default(2, k=0), nested_default(3, [5]))
    lazy = map(say, [1, 2])
    print("before")
    print(next(lazy))
    print(any(say(v) for v in [0, 3, 4]), all(say(v) for v in [1, 0, 2]))
    pairs = zip(xs, map(str, xs))
    print(next(pairs), list(pairs)[0], list(pairs))
    g = (v * v for v in xs if v % 2)
    print(next(g), list(g), list(g), gen_count(7))
    h = [[0] * 2 for _ in range(2)]
    h[0][1] = 5
    h[1][0] += 1
    print(h, h[0][1], [row[::-1] for row in h])
    m = [[0]] * 2
    m[0].append(1)
    print(m, m[0] is m[1])
    big = 4611686018427387904
    print(big, big - 1 + big, -big - big, big // 3, big % 1000, big > 1.0, float(big), -(big - 1))
    print(2 ** 62, 10 ** 18, 3 ** 39, 123456789 * 987654321, 1 << 62, big >> 60, big & -big, big ^ 1, ~big)
    print(0.1 * 3, 1 / 3, 2 / 3, 1e100, 1.5e-10, 5e-324, 1.7976931348623157e308, 123456789012345680.0, 0.30000000000000004)
    print(f"{1234567.891:,.2f} {1234567:,} {255:#x} {255:08b} {0.5:.0%} {'ab':*^6} {-5:+} {5:+} {3.0} {1e20}")
    print(f"{xs[0]} {b.title!r} {[1, 'a']} {(1,)} {None} {True:>5} {True:d} {'q':<3}|{2.5:6.1f}|{say('in')}")
    print("a" "b", 'x' * 0 == "", "%s" % [1, 2], "%s %s" % (1, (2,)), "%-6s|%6.2f|%03d" % ("ab", 3.14159, 7))
    for i, (p, q) in enumerate([(1, 2), (3, 4)]):
        print(i, p, q, sep="-")
    for c in "ab":
        print(c, ord(c), end=";")
    print()
    i = 10
    print([i for i in range(3)], i, [(lambda: i)() for i in range(2)])
    print((lambda *a, k=1: (a, k))(1, 2), (lambda x, y=2: x + y)(1), (lambda: None)())
    v = [3, 1, 2]
    v.sort(key=lambda e: -e)
    w = v.copy()
    w.extend("ab")
    w += (7,)
    v[len(v):] = [9]
    print(v, w, w[1:-1:2], v.reverse(), v, [1, 2, 3][-1], (1, 2) + (3,), 2 in v)
    w[1:2] = []
    w[:0] = [None, None]
    del w[0], w[-1]
    print(w, w.remove("a"), w, w.clear(), w)
    print(1 if [] else 2, [] or "e", () and 1, not "", not [0], bool([]) + 1)
    print(isinstance(True, int), isinstance(1, bool), isinstance("a", (int, str)), isinstance(b, Bag), isinstance(None, type(None)))
    print(str([1.0, "x"]), repr("x"), [repr("x")], str("x"), "x=" + repr(1.5), str((1, "a")), len(str(12345)))
    print(sorted([True, 0, 2.5, -1]), max(1, 2.5, True), min(3, 2.0), max("ab", "b"), sum([0.1] * 3), sum([1, 2.5]))
    print(round(1.005, 2), round(-0.5), round(1.5), round(12345, -2), int("  12 "), int("1_000"), float(" 1e3 "), int(True))
    print(all([]), any([]), list(range(10, 0, -3)), range(2, 8)[1:3], len(range(0, 10, 3)), 5 in range(0, 10, 5), range(3) == range(0, 3))


print(__name__)
if __name__ == "__main__":
    main()
'''

# What an f-string's fields bind, call and capture.
FIELDS = r'''def main():
    x = 1
    print(x + int(f"{(x := 5)}"), x, f"{[y for y in range(3)]} {(lambda v: v + x)(1)} {'a':>{x}}|")
    print(f"{x!=5} {x != 1!r:>6} {x!=4=} {'a!=b'!r}")
    k = 2
    print([f"{i}{k}" for i in range(2)], [(i, f"{(lambda: i)()}") for i in range(2)])
    fs = [lambda n=n: f"{n}/{k}" for n in range(2)]
    k = 9
    print([f() for f in fs])

    def inner():
        return f"{k}{x!r}"
    k = 10
    print(inner())


def twice(v, by=2):
    return v * by


r = f"{twice(4)}"
print(r)


def late():
    return "late " + r


print(late(), [late() for _ in range(2)][1])
main()
'''

# Every value here is read out of a list, so that no kind is known.
TABLE = r'''
def main():
    V = [None, True, False, 0, 1, -7, 250, 0.0, -0.0, 2.5, -3.75, 1e16,
         float("inf"), float("nan"), "", "abc", "12", [], [3, 1, 2], (),
         (1, "a"), range(5, 0, -2)]
    N = [v for v in V if isinstance(v, (int, float))]
    for a in N:
        row = []
        for b in N:
            row.append((a + b, a - b, a == b, a < b, a >= b))
            if b:
                row.append((a // b, a % b, a / b, divmod(a, b)))
        print(repr(a), row)
        print(-a, abs(a), not a, str(a), bool(a), f"{a:>8}|{a:<+8.2f}|{a:e}|{a:g}|{a:%}|{a:,}")
        print("%s %r %5.1f %g" % (a, a, a, a))
    for i in range(14, 20):
        for j in range(-4, 4):
            print(V[i][j:], V[i][:j], V[i][::j or 1], V[i] * j, end=" ")
        print(len(V[i]), sorted(V[i]), list(V[i]), V[i] == V[14], "" if V[i] else "empty")
    for v in [v for v in V if v == v]:
        print(repr(v), type(v), isinstance(v, (int, str)), [v] == [v], v in V, V.count(v) > 0)
    print([2.0 ** -1, 0.0 ** 2, (-0.0) ** 3, (-2.0) ** 3, 4.0 ** -2, float("inf") ** -1])
    print(V[-1][1], V[-1][::-1], V[-1][1:], len(V[-1]), V[-1].index(3), 4 in V[-1])


main()
'''

# Too deep for frames of the size the typed path reserves.
# The C library's `pow`, over CPython's special cases.
POWERS = r'''xs = [10.0, 0.5, 3.0, 1.1, 0.0, -2.0, 1e300, 1e-300, -0.0, 7.25]
ys = [-2, 0.5, 3, -1.5, 100, 2.5, 0, -3, 1]
print(10 ** -2, 2 ** 0.5, 2.0 ** -1074, 9 ** 0.5, (-8) ** 3.0, (-2.0) ** -3)
for x in xs:
    for y in ys:
        if x == 0 and y < 0 or x < 0 and y != int(y) or x > 1e200 and y > 1 or x < 1e-200 and x > 0 and y < -1:
            continue
        print(x, y, x ** y, pow(x, y))
inf = float("inf")
print(inf ** 2, inf ** -1, (-inf) ** 3, (-inf) ** 0.5, 0.5 ** inf, (-1.0) ** inf, 1.0 ** float("nan"))
z = 1.5
z **= 7
print(z, round(1.05 ** 10 * 1000, 2))
def area(r):
    return 3.14159 * r ** 2.5
print(area(2.0))
'''

# Dicts, sets in the order CPython's table gives, and `**`.
HASHED = r'''def main():
    d = {"a": 1, "b": [1, 2], 3: None}
    print(d, len(d), d["a"], d.get("z"), d.get("z", 5), "a" in d, 4 in d)
    d["c"] = 2.5
    d["a"] += 10
    del d[3]
    for k in d:
        print(k, d[k])
    for k, v in d.items():
        print(k, v)
    print(list(d), sorted(d), list(d.values()), d.keys(), d.items())
    print(d.pop("b"), d.pop("zz", "none"), d)
    print({k: v * 2 for k, v in d.items()}, {i % 3 for i in range(10)})
    s = {5, 1, 9, 33, 17}
    print(s, 5 in s, len(s))
    s.add(100); s.discard(5)
    print(sorted(s), s)
    print({1, 2} | {3}, {1, 2} & {2, 3}, {1, 2, 3} - {2}, {1, 2} ^ {2, 5}, frozenset([3, 1]))
    print(set(), dict(), {}, dict(a=1, b=2), dict([(1, 2), (3, 4)]))
    e = {**d, "x": 1}
    print(e, e == d, d == dict(d), {1: 2} != {1: 3})
    m = {}
    for w in "a b a c b a".split():
        m[w] = m.get(w, 0) + 1
    print(m, max(m, key=m.get), sorted(m.items(), key=lambda kv: (-kv[1], kv[0])))
main()
def f(*a, **k):
    print(a, k)
    return len(a) + len(k)
f(1, x=2, y="s")
f(*[1, 2], **{"q": 1}, z=3)
def g(a, b=2, *, c=3, **o):
    print(a, b, c, o)
g(1, c=5, d=6)
g(**{"a": 1, "e": 2})
print("%(a)s-%(b)03d" % {"a": 1, "b": 7})

class Bag:
    def __init__(self, *items, **named):
        self.items = {"kept": list(items)}
        self.items.update(named)
        self.count = len(self.items)
    def get(self, key, default="nothing"):
        return self.items.get(key, default)
class Sub(Bag):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.values = tuple(sorted(self.items))
b = Sub(1, 2, colour="red", size=3)
print(b.get("colour"), b.get("shape"), b.count, b.values, b.items)

def memo(n, seen={}):
    if n in seen:
        return seen[n]
    seen[n] = n if n < 2 else memo(n - 1) + memo(n - 2)
    return seen[n]
print(memo(60))

def tables():
    big = {}
    for i in range(3000):
        big[i * 7919 % 10007] = i
    for i in range(0, 10007, 2):
        big.pop(i, None)
    print(len(big), sum(big), sum(big.values()), list(big)[:5], big.popitem())
    grid = {(x, y): x * y for x in range(3) for y in range(3) if x != y}
    print(grid, grid[2, 1], (0, 0) in grid)
    nested = {"a": {"b": [1, {"c": {2}}]}}
    nested["a"]["b"][1]["c"].add(3)
    print(nested)
    same = {1: "int", 1.0: "float", True: "bool", 0: "zero", -0.0: "minus"}
    print(same, same[1], {1, 1.0, True})
    groups = {}
    for w in ["ab", "b", "cd", "e", "fgh"]:
        groups.setdefault(len(w), []).append(w)
    print(groups, dict(sorted(groups.items(), reverse=True)))
    first, *rest = {"x": 1, "y": 2, "z": 3}
    print(first, rest, *{"p": 1}, sep="-")
    a = {1, 2}
    alias = a
    a |= {3}
    a -= {1}
    a ^= {9, 2}
    a &= {3, 9, 4}
    print(alias, a is alias, a == {9, 3}, a <= {3, 9, 5}, a > {3}, a.isdisjoint([1]))
    one = {"k": 1}
    two = one
    one |= [("m", 2)]
    print(two, one | {"k": 5}, list(reversed(one)), one.keys() & {"k"}, one.items() >= {("k", 1)})
    left = set(range(20))
    for i in range(0, 20, 3):
        left.discard(i)
    print(left, left.pop(), left, left ^ set(range(15, 25)), frozenset(left) - {1, 2})
    print(set("hello") == {"h", "e", "l", "o"}, sorted({"b", "a"}), {frozenset([1]), frozenset([1])})
    get = one.get
    print(get("k"), get("none", 0), list(map(one.get, ["m", "q"])), type(one), type({1}).__name__)
    print(isinstance(one, dict), isinstance({1}, (list, set)), bool({}), bool({0}), not set())
tables()
'''

# What is done in place with small integers, and where that ends.
SMALL = r'''
def same(x):
    return x
def ops(a, b):
    r = [a + b, a - b, a * b, a & b, a | b, a ^ b, a < b, a <= b, a > b, a >= b, a == b, a != b]
    if b != 0:
        r += [a // b, a % b]
    return r
def aug(a, b):
    x = a
    x += b
    x *= 3
    x -= b
    x //= 7
    x %= 5
    return x
H = 1 << 48
V = [0, 1, -1, 7, -7, 255, H - 1, H, H + 1, 2 * H - 1, 2 * H, 1 - 2 * H, -2 * H, (1 << 31) - 1, 1 << 31, -(1 << 31), 3037000499, 1 << 40]
for a in V:
    for b in V:
        if abs(a) < 1 << 30 or abs(b) < 1 << 29:
            print(a, b, ops(a, b), aug(a, b))
for a in [1, 2.5, True, -3, 0.0, 1 << 50]:
    for b in [2, 0.5, False, -1.5]:
        print(a + b, a - b, a * b, a < b, a == b, a >= b)
for i in range(5, 0, -2):
    print(i)
for i in range(2 * H - 2, 2 * H + 2):
    print(i, i + 1, -i - 1)
for i in range(0):
    print(i)
else:
    print("else")
print([i * j for i in range(4) for j in range(i, 9, 3) if i != j])
xs = [1, 2, 3]
for x in xs:
    if x < 4 and len(xs) < 9:
        xs.append(x * 10)
print(xs, xs[-1], xs[True], same("a"))
xs[0] = xs[2]
xs[-2] = 5
print(xs)
'''

# The methods of a class that an operation calls.
OPERATORS = r'''
class V:
    def __init__(self, x, y):
        self.x = x
        self.y = y
    def __repr__(self):
        return f"V({self.x}, {self.y})"
    def __add__(self, o):
        if not isinstance(o, V):
            return NotImplemented
        return V(self.x + o.x, self.y + o.y)
    def __sub__(self, o):
        return V(self.x - o.x, self.y - o.y)
    def __mul__(self, k):
        if isinstance(k, V):
            return self.x * k.x + self.y * k.y
        return V(self.x * k, self.y * k)
    def __rmul__(self, k):
        return V(k * self.x, k * self.y)
    def __radd__(self, o):
        return self if o == 0 else NotImplemented
    def __truediv__(self, k):
        return V(self.x / k, self.y / k)
    def __floordiv__(self, k):
        return V(self.x // k, self.y // k)
    def __mod__(self, k):
        return V(self.x % k, self.y % k)
    def __pow__(self, k):
        return self.x ** k + self.y ** k
    def __matmul__(self, o):
        return ("mat", self.x, o)
    def __and__(self, o):
        return "and"
    def __ror__(self, o):
        return ("ror", o)
    def __xor__(self, o):
        return "xor"
    def __lshift__(self, o):
        return ("<<", o)
    def __rshift__(self, o):
        return (">>", o)
    def __neg__(self):
        return V(-self.x, -self.y)
    def __pos__(self):
        return self
    def __invert__(self):
        return V(self.y, self.x)
    def __abs__(self):
        return (self.x ** 2 + self.y ** 2) ** 0.5
    def __eq__(self, o):
        return isinstance(o, V) and self.x == o.x and self.y == o.y
    def __hash__(self):
        return hash((self.x, self.y))
    def __bool__(self):
        return bool(self.x or self.y)
    def __iter__(self):
        return iter((self.x, self.y))
    def __len__(self):
        return 2
    def __getitem__(self, i):
        return (self.x, self.y)[i]
    def __call__(self, *a, k=1, **kw):
        return (self.x, a, k, kw)
    def __contains__(self, v):
        return v == self.x or v == self.y
    def __int__(self):
        return self.x
    def __float__(self):
        return self.x + 0.5
    def __round__(self, n=None):
        return ("round", n)
    def __format__(self, spec):
        return f"<{spec}|{self.x}>"
    def __reversed__(self):
        return iter([self.y, self.x])
a = V(3, 4)
b = V(1, 2)
print(a + b, a - b, a * 2, 2 * a, a * b, a / 2, a // 2, a % 2, a ** 2, a @ 7, a & 1, 5 | a, a ^ b, a << 1, a >> 2)
print(-a, +a, ~a, abs(a), a == b, a == V(3, 4), a != b, a != V(3, 4), a == 3, 3 != a)
print(bool(V(0, 0)), not a, "yes" if b else "no", len(a), a[0], a[-1], a[0:1], a[::-1], 4 in a, 9 in a, 9 not in a)
print(a(), a(1, 2), a(5, k=2, z=3), a(*[1, 2], **{"q": 1}), int(a), float(a), round(a), round(a, 2))
print(f"{a:>5}", f"{a}", format(a, "x"), str(a), list(reversed(a)), list(a), [*a], sum([a, b]), sum([a, b], V(1, 1)))
x, y = a
print(x, y, {a: 1}[V(3, 4)], len({a, b, V(1, 2)}), a in [b, V(3, 4)], [b, a].index(V(3, 4)), callable(a), dict([a]))
a += b
print(a)
a *= 3
print(a, sorted([3, 1], key=lambda v: -v))
def f(v):
    if v:
        return "t"
    return "f"
print(f(a), f(V(0, 0)), f([]), f(1))
print(a.__add__(b), a.__len__(), a.__eq__(b), V.__mul__(a, 2))
class M:
    def __init__(self):
        self.d = {}
        self.log = []
    def __getitem__(self, k):
        if isinstance(k, slice):
            return ("slice", k.start, k.stop, k.step, [0, 1, 2, 3, 4][k], k)
        if isinstance(k, tuple):
            return len(k)
        return self.d[k]
    def __setitem__(self, k, v):
        self.d[str(k)] = v
    def __delitem__(self, k):
        del self.d[k]
    def __iadd__(self, o):
        self.log.append(o)
        return self
    def __len__(self):
        return len(self.d)
m = M()
m["a"] = 1
m["b"] = 5
m["b"] += 2
m[1:3] = "s"
n = m
m += 4
m += "x"
print(m.d, m.log, m is n, m["b"], m[1:3], m[::2], m[1, 2], len(m), bool(M()), bool(m))
del m["a"]
print(m.d)
class O:
    def __init__(self, n):
        self.n = n
    def __lt__(self, o):
        return self.n < o.n
    def __le__(self, o):
        return self.n <= o.n
    def __repr__(self):
        return f"O{self.n}"
class P(O):
    def __gt__(self, o):
        return "P.gt"
    def __eq__(self, o):
        return "eq"
    def __ne__(self, o):
        return []
print(sorted([O(3), O(1), O(2)]), min(O(3), O(1)), max([O(3), O(1)]), O(1) < O(2), O(1) > O(2), O(1) >= O(2))
print(O(1) < P(2), P(1) > O(3), P(1) == 1, P(1) != 1, 1 == P(1), O(1) == P(1), O(1) == O(1), P(1) in [2], O(1) < O(2) < O(3))
if P(1) != 1:
    print("truthy")
else:
    print("falsy")
i = 0
while O(i) < O(3):
    i += 1
print(i, NotImplemented, range(3, 9, 2).stop, slice(3), slice(1, 2) == slice(1, 2), "hello"[slice(1, 3)])
class R:
    def __radd__(self, o):
        return ("radd", o)
    def __rsub__(self, o):
        return ("rsub", o)
print(1 + R(), "a" + R(), [1] + R(), 2.5 - R(), None + R())
z = [1]
z += R()
print(z)
'''
OPERATORS_INHERITED = r'''
class E:
    def __init__(self, v):
        self.v = v
    def __eq__(self, o):
        return self.v == o.v
class S(E):
    def __str__(self):
        return "S" + str(self.v)
    def __format__(self, s):
        return s + "!"
print(E(1) == E(1), E(1) != E(1), [E(1)] == [E(1)], E(2) in [E(1), E(2)], (E(1), 2) == (E(1), 2), S(1) == E(1))
print(f"{S(2)} {S(2):a} {S(2)!s} {S(2)!s:>4}", "{} {:q}".format(S(3), S(3)), "%s" % S(4))
class Stack:
    def __init__(self, *items):
        self._items = list(items)
    def __len__(self):
        return len(self._items)
    def __iter__(self):
        return iter(self._items)
    def __contains__(self, x):
        return x in self._items
    def __getitem__(self, i):
        return self._items[i]
    def __bool__(self):
        return len(self._items) > 0
s = Stack(1, 2, 3)
print(len(s), list(s), 2 in s, s[-1], s[0:2], sum(s), max(s), [x * 2 for x in s], sorted(s, reverse=True), tuple(s), set(s), any(s))
for i, x in enumerate(s):
    print(i, x)
print(list(zip(s, "abc")), dict(zip("ab", s)), " ".join(map(str, s)))
while not Stack():
    print("empty")
    break
class Card:
    order = "23456789TJQKA"
    def __init__(self, r):
        self.r = r
    def __lt__(self, o):
        return Card.order.index(self.r) < Card.order.index(o.r)
    def __gt__(self, o):
        return o < self
    def __hash__(self):
        return ord(self.r)
    def __eq__(self, o):
        if isinstance(o, str):
            return self.r == o
        return self.r == o.r
    def __repr__(self):
        return self.r
cs = [Card(c) for c in "K3AT2"]
print(sorted(cs), max(cs), min(cs), sorted(cs, reverse=True), {Card("3"): 1}[Card("3")], Card("4") == "4", len({Card("5"), Card("5")}))
class Poly:
    def __init__(self, *c):
        self.c = c
    def __call__(self, x):
        t = 0
        for k in self.c:
            t = t * x + k
        return t
p = Poly(1, 2, 3)
print(p(2), p(0.5), list(map(p, [0, 1])), sorted([3, 1, 2], key=Poly(-1, 0)))
class Base:
    def __add__(self, o):
        return "base"
    def __len__(self):
        return 3
class Derived(Base):
    def __add__(self, o):
        return "derived+" + super().__add__(o)
    def __radd__(self, o):
        return "r"
print(Derived() + 1, Base() + Derived(), 1 + Derived(), len(Derived()), Derived() + Derived())
'''

# `try`, `with`, `raise`, and the classes of exceptions.
EXCEPTIONS = r'''
def f(x):
    try:
        if x == 0:
            raise ValueError("zero")
        if x == 1:
            return 10 // 0
        if x == 2:
            return [1][5]
        r = "ok" + str(x)
    except ValueError as e:
        r = "V " + str(e)
    except (ZeroDivisionError, IndexError) as e:
        return type(e).__name__, repr(e), e.args
    else:
        r += " else"
    finally:
        print("fin", x)
    return r
for i in range(4):
    print(f(i))
class MyErr(Exception):
    pass
class Sub(MyErr):
    def __init__(self, a, b):
        super().__init__(a, b)
        self.a = a
    def __str__(self):
        return f"Sub<{self.a}>"
def g():
    for i in range(6):
        try:
            if i == 1:
                continue
            if i == 4:
                break
            if i == 3:
                raise Sub(i, "b")
            print("body", i)
        except MyErr as e:
            print("caught", e, repr(e), e.args, e.a, isinstance(e, Exception))
        finally:
            print("finally", i)
    else:
        print("never")
    return i
print(g())
def h():
    try:
        return "try"
    finally:
        print("h fin")
print(h())
def k():
    try:
        try:
            raise KeyError("k")
        except KeyError as e:
            print("inner", e)
            raise
        finally:
            print("inner fin")
    except LookupError as e:
        print("outer", repr(e))
        try:
            raise RuntimeError("second")
        except RuntimeError as e2:
            print(e2)
    try:
        print(e)
    except UnboundLocalError as u:
        print(u)
k()
try:
    {}["x"]
except KeyError as e:
    print(e, e.args)
try:
    int("zz")
except ValueError as e:
    print(e)
try:
    print(e)
except NameError as n:
    print(n)
class CM:
    def __init__(self, n, eat):
        self.n = n
        self.eat = eat
    def __enter__(self):
        print("enter", self.n)
        return self.n
    def __exit__(self, t, v, tb):
        print("exit", self.n, t, v, tb is None)
        return self.eat
with CM(1, False) as a, CM(2, True) as b:
    print(a, b)
    raise MyErr("in with")
def w():
    for i in range(3):
        with CM(i, False):
            if i == 1:
                return "ret"
            continue
print(w())
def out():
    raise Sub(7, 8)
out()
'''
HANDLERS = r'''
# names and handlers
def a():
    e = 5
    try:
        try:
            1 // 0
        except ZeroDivisionError as e:
            raise ValueError("v")
    except ValueError as v:
        try:
            print(e)
        except UnboundLocalError:
            print("e is gone")
    e = 6
    try:
        try:
            pass
        except ZeroDivisionError as e:
            raise ValueError("v")
        raise KeyError(1)
    except KeyError as v:
        print("still", e)
a()
def b():
    for i in range(3):
        try:
            raise ValueError(i)
        except ValueError as x:
            if i == 1:
                break
    try:
        print(x)
    except NameError as n:
        print(type(n).__name__, n)
b()
def c(n):
    while True:
        try:
            try:
                n += 1
                if n % 2:
                    continue
                if n > 6:
                    return n
                raise IndexError(n)
            finally:
                print("f", n, end=" ")
        except IndexError as e:
            print("ix", e, end=" ")
            continue
        else:
            print("no")
print(c(0))
def counter():
    n = 0
    def inc():
        nonlocal n
        try:
            n += 1
            if n == 2:
                raise RuntimeError("two")
        except RuntimeError as e:
            return "err " + str(e)
        return n
    return inc
f = counter()
print(f(), f(), f())
total = 0
def g():
    global total
    try:
        total += 1
        int("q")
    except ValueError:
        total += 10
g(); g()
print(total)
def rec(n):
    if n == 0:
        raise LookupError("deep")
    try:
        rec(n - 1)
    except KeyError:
        print("no")
    finally:
        print(n, end=";")
try:
    rec(4)
except LookupError as e:
    print(e)
def nested():
    try:
        try:
            raise KeyError("a")
        except KeyError:
            try:
                raise ValueError("b")
            except ValueError as e:
                print("v", e)
            raise
    except KeyError as e:
        print("k", e)
nested()
def comp():
    try:
        xs = [10 // x for x in [1, 2, 0]]
    except ZeroDivisionError:
        xs = [y for y in range(3)]
    return xs, [lambda: 1 for _ in xs][0]()
print(comp())
class Res:
    log = []
    def __init__(self, n):
        self.n = n
    def __enter__(self):
        Res.log.append("+" + self.n)
        return self
    def __exit__(self, t, v, tb):
        Res.log.append("-" + self.n + (t.__name__ if t else ""))
        return t is KeyError
def use():
    with Res("a") as r, Res("b"):
        print(r.n)
        {}["zz"]
    print("after")
    with Res("c"):
        return "from with"
print(use(), Res.log)
class Base(Exception):
    code = 1
    def __init__(self, msg="base", **extra):
        super().__init__(msg)
        self.extra = extra
class Child(Base):
    code = 2
    def __repr__(self):
        return "Child!"
try:
    raise Child("c", k=3)
except (KeyError, Base) as e:
    print(e.code, e.extra, str(e), repr(e), [e], e.args, f"{e} {e!r}")
print(repr(Child()), str(Base()), Base("x") == Base("x"), isinstance(Child(), Exception), issubclass(Child, Base), Child.__name__, ValueError, Child)
ERRORS = (ValueError, TypeError)
for bad in ["x", None, "7"]:
    try:
        print(int(bad))
    except ERRORS as e:
        print(type(e) is ValueError, type(e))
def validate(age):
    if age < 0:
        raise ValueError(f"neg {age}")
    return age
for q in (5, -1):
    try:
        r = validate(q)
    except ValueError as err:
        print("Error:", err)
    else:
        print("ok", r)
    finally:
        print("done")
try:
    assert 1 == 2, "math"
except AssertionError as e:
    print("assert", e)
class It:
    def __init__(self, n):
        self.i = 0
        self.n = n
    def __iter__(self):
        return self
    def __next__(self):
        if self.i >= self.n:
            raise StopIteration
        self.i += 1
        return self.i
print(list(It(3)), [x * 2 for x in It(2)], sum(It(4)), 2 in It(3), max(It(5)), next(It(1)), next(It(0), "dflt"), list(zip(It(2), "ab")), [*It(2)], dict(enumerate(It(2))))
for x in It(3):
    for y in It(2):
        print(x, y, end=" ")
print()
it = It(1)
next(it)
try:
    next(it)
except StopIteration as e:
    print("stop", e.value)
class Sq:
    def __len__(self):
        return 3
    def __getitem__(self, i):
        if i >= 3:
            raise IndexError
        return i * i
print(list(Sq()), 4 in Sq(), [a for a in Sq()], sorted(Sq(), reverse=True))
x1, *y1 = It(4)
print(x1, y1)
raise SystemExit(4)
'''
GENERATORS = r'''
def count(n):
    i = 0
    while i < n:
        yield i
        i += 1
    return "end"
print(list(count(3)), sum(count(5)), [x * x for x in count(4)])
g = count(2)
print(next(g), next(g))
try:
    next(g)
except StopIteration as e:
    print("stop", e.value)
print(next(g, "dflt"))
def fib():
    a, b = 0, 1
    while True:
        yield a
        a, b = b, a + b
for x in fib():
    if x > 50:
        break
    print(x, end=" ")
print()
def echo():
    got = None
    while True:
        got = yield got
        if got is None:
            return
        print("got", got)
e = echo()
next(e)
print(e.send(1), e.send("a"))
def outer(n):
    yield "start"
    r = yield from count(n)
    yield r
    yield from [10, 20]
    for a in range(2):
        for b in "xy":
            if a and b == "x":
                continue
            yield a, b
        else:
            yield "else"
    yield from (i * 2 for i in range(2))
print(list(outer(2)))
def guard(xs):
    for x in xs:
        try:
            yield 10 // x
        except ZeroDivisionError as err:
            yield str(err)
        except ValueError as v:
            print("thrown in", v)
            yield "v"
        else:
            yield "ok"
        finally:
            print("fin", x)
    yield "done"
print(list(guard([5, 0, 2])))
gg = guard([1, 2])
print(next(gg), gg.throw(ValueError("hey")), next(gg))
gg.close()
print(list(gg))
class Tree:
    def __init__(self, v, l=None, r=None):
        self.v = v
        self.l = l
        self.r = r
    def __iter__(self):
        if self.l:
            yield from self.l
        yield self.v
        if self.r:
            yield from self.r
print(list(Tree(2, Tree(1), Tree(3))), 3 in Tree(2, None, Tree(3)))
def avg():
    total = n = 0
    r = None
    while True:
        total += yield r
        n += 1
        r = total / n
a = avg()
next(a)
print(a.send(10), a.send(20), a.send(3))
def lazy():
    print("running")
    yield 1
    print("more")
z = lazy()
print("made")
for q in z:
    print(q)
def bad():
    yield 1
    raise KeyError("k")
try:
    for q in bad():
        print(q)
except KeyError as k:
    print("K", k)
def stopit():
    yield 1
    raise StopIteration
try:
    list(stopit())
except RuntimeError as r:
    print(r)
def cond(x):
    if x == 1:
        yield "one"
    elif x == 2:
        yield "two"
        yield "two2"
    else:
        yield "other"
    yield "after"
print([list(cond(i)) for i in range(4)])
def mapper(f, *xs, scale=1):
    for x in xs:
        yield f(x) * scale
print(list(mapper(lambda v: v + 1, 1, 2, 3, scale=2)))
def zipper(a, b):
    ia, ib = iter(a), iter(b)
    while True:
        try:
            yield next(ia), next(ib)
        except StopIteration:
            return
print(list(zipper([1, 2, 3], "ab")), dict(zipper("ab", [1, 2])))
def closing():
    try:
        yield 1
        yield 2
    finally:
        print("closed")
c = closing()
print(next(c))
print(c.close())
try:
    e2 = echo()
    e2.send(5)
except TypeError as t:
    print(t)
def take(n, it):
    out = []
    for x in it:
        if len(out) == n:
            return out
        out.append(x)
    return out
print(take(5, fib()), max(count(4)), sorted(count(3), reverse=True), tuple(count(2)), ",".join(str(x) for x in count(3)))
def recv():
    items = []
    while len(items) < 3:
        items.append((yield len(items)))
    return items
r = recv()
next(r)
r.send("a")
r.send("b")
try:
    r.send("c")
except StopIteration as s:
    print(s.value)
class Ctx:
    def __enter__(self):
        return 5
    def __exit__(self, *a):
        print("exit", a[0])
def withgen():
    with Ctx() as v:
        yield v
        yield v + 1
print(list(withgen()))
print(next(count(0)))
'''
GENERATOR_STEPS = r'''
def a():
    for i in range(3):
        for j in range(5):
            if j == 2:
                break
            if i == 1:
                continue
            yield i, j
        else:
            yield "never"
        yield "row", i
    else:
        yield "for else"
    n = 0
    while n < 2:
        n += 1
        yield n
    else:
        yield "while else"
print(list(a()))
def perms(xs):
    if len(xs) <= 1:
        yield xs
        return
    for i in range(len(xs)):
        for rest in perms(xs[:i] + xs[i + 1:]):
            yield [xs[i]] + rest
print(list(perms([1, 2, 3])))
def flat(x):
    for e in x:
        if isinstance(e, list):
            yield from flat(e)
        else:
            yield e
print(list(flat([1, [2, [3, [4]], 5], []])))
def deleg():
    try:
        r = yield from inner()
        print("r", r)
    except KeyError as e:
        print("outer caught", e)
        yield "after"
def inner():
    try:
        x = yield 1
        print("x", x)
        yield 2
    except ValueError as e:
        print("inner caught", e)
        yield "recovered"
    return "ret"
d = deleg()
print(next(d), d.send("hi"), d.throw(ValueError("ve")), next(d, "end"))
d = deleg()
next(d)
print(d.throw(KeyError("ke")), list(d))
def nested_try():
    try:
        try:
            yield 1
            raise IndexError("i")
        finally:
            yield "in finally"
    except IndexError as e:
        yield str(e)
    try:
        yield "x"
    finally:
        yield "y"
print(list(nested_try()))
def loops():
    for i in range(4):
        try:
            if i == 1:
                continue
            if i == 3:
                break
            yield i
        finally:
            yield "f%d" % i
    yield "end"
print(list(loops()))
def early(n):
    for i in range(n):
        try:
            if i == 2:
                return "early"
            yield i
        except TypeError:
            pass
    return "late"
def show(n):
    r = yield from early(n)
    yield r
print(list(show(2)), list(show(5)))
def closures():
    fs = []
    for i in range(3):
        fs.append(lambda: i)
        yield fs[-1]()
    yield [f() for f in fs]
print(list(closures()))
def ignoring():
    while True:
        try:
            yield 1
        except GeneratorExit:
            print("ge")
            return
g = ignoring()
next(g)
g.close()
def stubborn():
    try:
        yield 1
    except GeneratorExit:
        yield 2
g = stubborn()
next(g)
try:
    g.close()
except RuntimeError as e:
    print(e)
def me():
    try:
        next(it)
    except ValueError as e:
        yield str(e)
it = me()
print(list(it))
class Repo:
    def __init__(self):
        self.items = {"a": 1, "b": 2}
    def pairs(self, k=1):
        for key, v in self.items.items():
            yield key, v * k
    @staticmethod
    def st(n):
        yield n
    def __iter__(self):
        return iter(self.items)
r = Repo()
print(dict(r.pairs(3)), list(r), list(Repo.st(4)), [k for k, _ in r.pairs()])
def cond():
    while (x := (yield "ask")) != "stop":
        print("x is", x)
    y = [(yield "a"), (yield "b")]
    print(y)
    z = (yield "c") or "dflt"
    print(z)
    print("got", (yield "d"))
c = cond()
next(c)
for v in [1, 2, "stop", "A", "B", 0, "D"]:
    print(c.send(v) if v != "D" else next(c, "over"))
def pipeline():
    nums = (n for n in range(10))
    ev = (n for n in nums if n % 2 == 0)
    for n in ev:
        yield n * n
total = 0
for p in pipeline():
    total += p
print(total)
def globalgen():
    global total
    for _ in range(3):
        total += 1
        yield total
print(list(globalgen()), total)
def win(xs, n):
    buf = []
    for x in xs:
        buf.append(x)
        if len(buf) == n:
            yield tuple(buf)
            buf.pop(0)
for w in win(range(5), 3):
    print(w, end=" ")
print()
def dflt(x, *args, y=2, **kw):
    yield x
    yield args
    yield y
    yield sorted(kw.items())
print(list(dflt(1, 5, 6, z=3)), list(dflt(1)))
m, *n = dflt(1)
print(m, n, all(count > 0 for count in [1, 2]), any(x == 2 for x in early(5)))
def uncaught():
    yield 1
    int("bad")
for u in uncaught():
    print(u)
'''
# What CPython says when each of these is run, with `str(e)` and `e.args`.
MESSAGE_CLASSES = r'''
def f3(a, b, c=1, *, d): pass
def f2(a, b): pass
def f0(): pass
def fd(a=1): pass
def fk(*, d): pass
class A:
    y = 5
    def m(self): pass
    @property
    def p(self): return 1
class B:
    def __init__(self, x): pass
class N:
    def __init__(self): return 1
class P0:
    @property
    def v(self): return self.nope
class E1(Exception): pass
class E2(ValueError):
    def __init__(self, n):
        self.n = n
class E3(E1):
    def __init__(self, m, k=1):
        super().__init__(m)
        self.k = k
class E4(LookupError):
    def __init__(self, m="dflt"):
        Exception.__init__(self, "E4 " + m)
    def __str__(self): return "<" + super().__str__() + ">"
'''
MESSAGES = [
    'min([])',
    'max(())',
    'min(iter([]), key=len)',
    "ord('ab')",
    'ord(1)',
    'a,b=1,2,3',
    'a,b=[1]',
    'a,*b=[]',
    'a,b=(i for i in range(5))',
    'a,b=iter([1,2,3])',
    'a,b=1',
    'a,b={1:2}',
    'a,b=range(5)',
    'f3()',
    'f3(1)',
    'f3(1,2,3,4,5)',
    'f2(1)',
    'f2()',
    'f2(1,2,3)',
    'f2(1,2,3,b=3)',
    'f0(1)',
    'f0(1,2)',
    'f2(1,a=2)',
    'fd(1,2)',
    'fd(1,2,3)',
    'fk()',
    'fk(1)',
    'fk(1,2,d=3)',
    'A().m(1)',
    'B()',
    'B(1,2)',
    'A(1)',
    '(lambda x:x)()',
    "int('x')",
    "int('')",
    "int('1',99)",
    "int('z',10)",
    "int('12x', 16)",
    "float('x')",
    "float('')",
    '[].pop()',
    '[1][5]',
    '(1,)[5]',
    "'a'[5]",
    "{}['a']",
    '{1}.remove(2)',
    "{1}.remove('b')",
    'set().pop()',
    '{}.popitem()',
    '{}.pop((1,2))',
    '1/0',
    '1//0',
    '1%0',
    '1.0/0',
    '1.0//0',
    '1.0%0',
    'divmod(1,0)',
    'divmod(1.0,0)',
    '0**-1',
    '0.0**-1',
    '[].remove(1)',
    '[].index(1)',
    '(1,).index(2)',
    "'a'.index('b')",
    "'a'.rindex('b')",
    'range(3)[5]',
    'range(0,1,0)',
    "1+'a'",
    "'a'+1",
    '[1]+(1,)',
    '(1,)+[1]',
    "'a'<1",
    '[1]<[None]',
    'None.x',
    '(1).foo',
    'A().x',
    'A.x',
    'A.y.z',
    'int([])',
    'iter(1)',
    'for x in 1: pass',
    'for x in None: pass',
    'next([])',
    'next(iter([]))',
    'next(5)',
    '{[]:1}',
    '{[1]}',
    '{}[[]]',
    '{1:2}.get([])',
    '[] in {1:2}',
    '[] in {1}',
    'hash([])',
    'hash({})',
    "'a'*'b'",
    "'a'*2.0",
    '[1]*[2]',
    "-'a'",
    '~1.5',
    '+[]',
    'len(1)',
    '(1)()',
    'A()()',
    "'a'['b']",
    "'a'[1.5]",
    "[1]['a']",
    "(1,)['a']",
    '1[0]',
    'None[0]',
    'A()[0]',
    'f0[1]',
    'chr(-1)',
    "'%s %s'%1",
    "'%s'%(1,2)",
    "'%s %s %s'%(1,2)",
    "'%(a)s' % 5",
    "'%(a)s' % {}",
    "format('a','d')",
    "format(1,'s')",
    "format(1.5,'d')",
    "format(1.5,'x')",
    "format('a','+')",
    "format(1,'.3d')",
    "format('a',',')",
    "format(True,'s')",
    "format([], 'd')",
    "format(A(), '5')",
    "'{:d}'.format('a')",
    "sorted([1,'a'])",
    '[None, 1].sort()',
    "max(1, 'a')",
    "sum(['a'])",
    'sum(1)',
    'sum([[1]])',
    "sum(['a'], '')",
    "' '.join([1])",
    "' '.join(['a', None])",
    "' '.join(1)",
    '1<<-1',
    '1>>-1',
    "round('a')",
    "round(1.5, 'a')",
    "abs('a')",
    'int(None)',
    'float([])',
    'float(None)',
    "int(float('nan'))",
    "int(float('inf'))",
    "[1,2].insert('a',1)",
    "[1].pop('a')",
    '[1,2].pop(5)',
    '[].pop(0)',
    'assert 0',
    'assert 0, (1,2)',
    'assert 0, "msg"',
    'A().q',
    '1 in 1',
    "1 in 'a'",
    '1 in A()',
    '[].x',
    '[].append(1).x',
    '[0][0:1:0]',
    "[0]['a':]",
    "'abc'.split('')",
    "'abc'.partition('')",
    "'abc'.ljust('a')",
    "'abc'.ljust(5, 'ab')",
    "'abc'.zfill('b')",
    "'abc'.nothing()",
    '[].nothing()',
    '{}.nothing()',
    'A().nothing()',
    'A.nothing()',
    'del [][0]',
    "del {}['a']",
    'del (1,)[0]',
    "del 'a'[0]",
    'del l5[9]',
    'l5[9]=1',
    "l5['a']=1",
    'l5[0:1]=3',
    '(1,)[0]=1',
    "'a'[0]=1",
    'None[0]=1',
    'A()[0]=1',
    'del A()[0]',
    'pow(2,3,0)',
    "pow('a',2)",
    "2**'a'",
    'print(1, sep=1)',
    'print(1, end=2)',
    'N()',
    'enumerate(1)',
    'zip(1)',
    'zip([1], 2)',
    'list(map(1,[1]))',
    'list(filter(1,[1]))',
    '2.5 & 1',
    '2.5 | True',
    "'a' - 'b'",
    "'a' / 2",
    '{} + {}',
    '{1} + {2}',
    '[1] - [2]',
    'None + 1',
    '1 + None',
    "1 // 'a'",
    "1 % 'a'",
    '5 % None',
    'l5 += 1',
    'l5 += None',
    "x5 += 'a'",
    's5 += 1',
    'x5 -= []',
    'x5 *= None',
    'list(1)',
    'tuple(1)',
    'dict([1])',
    'dict([(1,2,3)])',
    "dict(['ab', 'c'])",
    'set(1)',
    '{1}.update(1)',
    '{}.update([1])',
    '{}.update([(1,2,3)])',
    '[].extend(1)',
    'isinstance(1,2)',
    'isinstance(1,(2,))',
    'issubclass(1,int)',
    'issubclass(int,1)',
    'raise 1',
    'raise int',
    'raise A()',
    'raise A',
    'raise ValueError',
    'raise ValueError(1, 2)',
    "raise ValueError([1, 'a'])",
    'raise KeyError',
    'raise KeyError(1, 2)',
    "raise KeyError('a')",
    'raise StopIteration(3)',
    'raise NotImplementedError("x")',
    'raise OSError("disk")',
    'raise SystemExit(3)',
    'raise KeyboardInterrupt',
    'raise GeneratorExit',
    'raise E1("a")',
    'raise E1',
    'raise E2(5)',
    'raise E2',
    'raise E3("x", k=3)',
    'raise E4("m")',
    'raise E4',
    'E1("a").foo',
    'E1("a").value',
    'ValueError.foo',
    'f2(*[1])',
    'f2(*[1,2,3])',
    'f2(**5)',
    "f2(1, **{'a': 1})",
    'f2(**{1: 2})',
    'reversed(1)',
    'reversed({1})',
    "chr('a')",
    'chr(1.5)',
    "range('a')",
    'range(1.5)',
    "bin('a')",
    'hex(1.5)',
    'sorted(1)',
    'sorted([1], key=1)',
    'any(1)',
    'all(None)',
    'min(1)',
    'max(None)',
    'min(1, 2, key=3)',
    "divmod('a', 1)",
    'f"{1:q}"',
    'f"{1:s}"',
    'f"{\'a\':d}"',
    'int("1_")',
    'int("9" * 5, 8)',
    '"abc"[slice(0, \'a\')]',
    'A() < A()',
    'A() < 1',
    'A() + 1',
    '1 + A()',
    '-A()',
    'int(A())',
    'float(A())',
    'len(A())',
    'iter(A())',
    'next(A())',
    'A() @ A()',
    '1 @ 2',
    'P0().v',
    '[1, 2] < 3',
    '{1} < 3',
    '{} < {}',
    "(1, 'a') < (1, 2)",
    'None < None',
    "True < 'a'",
    "1.5 >= 'a'",
    '1 is not None and 1 < None',
    "[1, 'a', None].index('b')",
    "sum([1, 'a'])",
    'sum([1.5, None])',
    "sum('ab')",
    "{}.pop('a')",
    '"a b".split(maxsplit=\'a\')',
]


def messages() -> str:
    """One program that catches what every line of `MESSAGES` raises."""
    out = [MESSAGE_CLASSES]
    for i, s in enumerate(MESSAGES):
        out.append(f"""def c{i}():
    l5, x5, s5 = [1, 2], 1, "a"
    try:
        {s}
    except BaseException as e:
        print({i}, type(e).__name__, str(e), e.args)
    else:
        print({i}, "fine")
c{i}()
""")
    return "".join(out)


# One place, values of several kinds: the first build has one word for them,
# and took `"a" + "b"` for a sum of numbers.
MIXED = [
    ("argument", """\
def g(a, b):
    return a + b
print(g(1, 2))
print(g("a", "b"))
print(g([1], [2]), g(1.5, 2))
"""),
    ("result", """\
def g(n):
    if n == 0:
        return ""
    if n == 1:
        return 0
    if n == 2:
        return False
for i in range(4):
    r = g(i)
    print(r, not r, r is None)
"""),
    ("rebound", """\
def m():
    x = [1, 2]
    print(x != [1, 2], x)
    x = "3"
    print(x * 2)
    x = 0
    print(x != [1, 2], x)
m()
"""),
    ("elements", """\
def m():
    xs = ["3", True, 2.5, [1, 2], None, []]
    for x in xs:
        print(x, "yes" if x else "no", x is None)
m()
"""),
    ("appended", """\
def m():
    xs = []
    xs.append([1, 2])
    xs.append("3")
    for x in xs:
        for e in x:
            print(e)
m()
"""),
    ("defaults", """\
def f(n, x=None):
    print(f"<{x}>", x is None, not x)
f(1)
f(2, x=0)
f(3, False)
f(4, "")
f(5, x=2.5)
"""),
    ("attribute", """\
class A:
    def __init__(self):
        self.v = None
a = A()
print(a.v)
a.v = True
print(a.v)
a.v = "text"
print(a.v + "!")
"""),
    ("attribute_number", """\
class A:
    def __init__(self):
        self.v = 2.5
a = A()
print(a.v + a.v)
a.v = 7
print(a.v + a.v)
"""),
    ("captured", """\
def o():
    x = (1, 2)
    def i():
        print(x * 2)
    i()
    x = "3"
    i()
o()
"""),
    ("module_name", """\
G = ""
def s():
    global G
    G = (1, 2)
def m():
    print(len(G))
m()
s()
m()
"""),
    ("keys", """\
d = {"a": 3, "b": 7}
for k in d:
    print(f"<{k}>", d[k])
def f(d):
    for e in d:
        print(e, -d[e])
f({1: 2.5, 2: 1.5})
"""),
    ("int_or_float", """\
def same(x):
    return x
def total(x):
    t = 0
    for i in range(3):
        t += x
    return t
def pick(n):
    if n > 2:
        return 1.5
    return 2
print((lambda a, b: a * b)(1.5, 2), same(1), same(2.5), total(1), total(2.5), pick(1), pick(3))
"""),
    ("arms", """\
def m(n):
    x = 3 if n else 2.5
    print(x, x * 2)
    if n:
        y = [1, 2]
    else:
        y = []
    print(y == [], y != [1, 2])
m(0)
m(1)
"""),
    ("lost_kind", """\
f = lambda x: x
y = f("3")
print(y + y, not f([]), not f([1]))
def o():
    x = "ab"
    def i():
        print(f"<{x}>", "yes" if x else "no")
    i()
    x = ""
    i()
o()
G = 3
def s():
    global G
    G = 7
def m():
    print(str(G))
m()
s()
m()
"""),
    ("truth_value", """\
def m():
    xs = [False, True]
    print(f"<{xs[0]}>", str(xs[1]), xs[0] is None)
    y = 7
    print(f"{y}")
    y = 7.0
    print(f"{y}")
m()
"""),
]
# Right in the first build, whose word is enough for them.
ONE_KIND = [
    "def g(a, b):\n    return a + b\nprint(g(1, 2), g(3, 4))\n",
    # A program that mixes the two has a word for either.
    "t = 0\nfor i in range(3):\n    t = t + i * 0.5\nprint(t)\n",
    "xs = [1, 2, 3]\nfor x in xs:\n    print(x)\nprint(len(xs))\n",
    "s = 'ab'\nn = 0\nwhile n < 3:\n    n += 1\nprint(s, n, n == 3)\n",
]

DEEP = """\
def down(n):
    return [n] if n == 0 else down(n - 1)
print(down(900))
"""

NO_PRINT = """\
def fact(n):
    return 1 if n < 2 else n * fact(n - 1)
names = "a b".split()
print(names, fact(5))
"""

# What an operator method answers wrongly, whose message it is when nobody has
# one, and where CPython asks an object for its length.
OPERATOR_ANSWERS = r'''
def show(f):
    try:
        print(f())
    except Exception as e:
        print(type(e).__name__, e)
class Bad:
    def __int__(self): return 1.5
    def __float__(self): return 4
    def __bool__(self): return 1
    def __len__(self): return -1
    def __str__(self): return 1
    def __repr__(self): return 2
    def __format__(self, s): return 3
    def __iter__(self): return [1]
    def __add__(self, o): return NotImplemented
    def __radd__(self, o): return NotImplemented
    def __rmul__(self, o): return NotImplemented
    def __ne__(self, o): return NotImplemented
b = Bad()
show(lambda: int(b)); show(lambda: float(b)); show(lambda: bool(b)); show(lambda: len(b))
show(lambda: str(b)); show(lambda: repr(b)); show(lambda: f"{b}"); show(lambda: "%s" % b)
show(lambda: iter(b)); show(lambda: 1 in b); show(lambda: list(b)); show(lambda: sum(b))
show(lambda: "s" + b); show(lambda: [1] + b); show(lambda: b + "s"); show(lambda: 1 + b)
show(lambda: "s" * b); show(lambda: b * "s"); show(lambda: [1] * b); show(lambda: b * 2)
print(b != b, b != 1)
def aug(k, x, y):
    if k == 0: x += y
    elif k == 1: x *= y
    else: x %= y
    return x
for k in range(3):
    show(lambda: aug(k, "s", b)); show(lambda: aug(k, b, "s")); show(lambda: aug(k, [1], b)); show(lambda: aug(k, 1, b))
class Loud:
    def __len__(self): print("len", end=" "); return 2
    def __iter__(self): print("iter", end=" "); return iter([1, 2])
k = Loud()
show(lambda: list(k)); show(lambda: tuple(k)); show(lambda: sorted(k)); show(lambda: set(k)); show(lambda: [x for x in k])
class Mapped:
    def __getitem__(self, i): return [7, 8][i]
    def __contains__(self, x): return "yes"
    def __mod__(self, o): return "mod"
    def __rmod__(self, o): return "rmod"
m = Mapped()
show(lambda: "s" % m); show(lambda: m % 1); show(lambda: 1 % m); show(lambda: 9 in m); show(lambda: list(m))
'''

# The first build lowers this one.
OPERATOR_METHOD = '''\
class A:
    def __add__(self, o):
        return 'sum'
print(A() + A(), sorted([2, 1]))
'''

# Text outside ASCII and U+0000: counted, cut and asked about by character.
UNICODE = r'''
s = "héllo wörld ß 日本 😀 é"
print(s, len(s), s[1], s[-1], s[1:4], s[::-1], s[::2], [c for c in s[:3]], repr(s), ascii(s), [s])
print(s.upper(), s.lower(), s.title(), s.capitalize(), s.swapcase(), s.casefold())
print(s.find("ö"), s.rfind("é"), s.index("日"), s.count("é"), s.count(""), s.split(), s.split("ö"), s.rsplit(" ", 2))
print(s.replace("é", "e"), s.replace("", "-"), s.startswith("hé"), s.endswith("é"), "é" in s, "x" in s, s.partition("ß"), s.strip("hé"))
print("é".center(7, "·") + "|", "é".ljust(4) + "|", "é".rjust(4, "→"), "é".zfill(4), f"{'é':>5}|{'日':·^5}|{'日本語':.2}|", "%5s|%-5s|%.1s|%c%c" % ("é", "ü", "日本", "é", 233))
print(ord("é"), ord("😀"), chr(233), chr(128512), chr(0) == "\0", [chr(0), "\x7f", "\x80", "\xa0", "\u200b", "\ud800", "\U0010ffff"], len("\0a"), "a\0b")
print(sorted("éaZz日"), max("éa"), "é" < "z", "é" > "z", "\0" < "a", {"é": 1}["é"], hash("é") == hash("é"))
print("é".isalpha(), "٣".isdigit(), "²".isdigit(), "²".isdecimal(), "½".isnumeric(), "é1".isalnum(), "\u2003".isspace(), "Ǆ".istitle(), "ǅ".istitle(), "é".isidentifier(), "1é".isidentifier(), "Éa".istitle(), "\u200b".isprintable(), "é".isascii(), "".isascii(), "É".isupper(), "é".islower())
print(int("٣٤"), float("٣.٥"), int("\u2003 12 "), "ΑΣ ΣΑΣ Σ ΑΣ.".lower(), "ŉ".upper(), "ﬁ".title(), "İ".lower() == "i̇", "ǆ".title())
print("a\u2028b\x85c\r\nd".splitlines(), "\u2003 a \u3000b".split(), "a\u3000".strip() == "a", "é\tb".expandtabs(4), list(reversed("aé")), "é" * 3, "é" + "è", "-é-".join(["日", "本"]))
print(f"{s!a} {s!r:.6} {'é'!a:>8}|", "{!a} {:é>4} {:c}".format("é", 1, 233), "%a" % "é", f"{0x65e5:c}")
for i, c in enumerate("aé日"): print(i, c, end=" ")
a, b = "é日"
print(a, b, "\N{GREEK SMALL LETTER ALPHA}", 'é"\'')
for bad in ("日本", "é"):
    try: int(bad)
    except ValueError as e: print(e)
try: ord("éé")
except TypeError as e: print(e)
try: {}["é"]
except KeyError as e: print(e)
s = "x\ud800\\ud800\udfffy\U0000d900"
print(len(s), ascii(s), repr(s), [ord(c) for c in s], f"{s!r}\udc80".isascii())
print(len(r"\ud800"), "é\\", "\\\xe9", '\x00\x01'.isprintable(), "a\0b\0".split("\0"), "a\0b" == "a", {"a\0": 1})
xs = ["é", "e", "\0", "", "\x01", "ÿ", "Ā", "\uffff", "\U00010000", "\ue000"]
print(sorted(xs), min(xs), "\0\0" < "\0\x01", "a" * 3 + "\0")
print(set("éé"), {"é": [1, "日"]}, ("é",), {"日"} | {"日"}, "ß" in {"ß"}, "éa"[0] is not None)
class Name:
    def __init__(self, n):
        self.n = n
    def __repr__(self):
        return f"Näme({self.n!r})"
    def __str__(self):
        return "ü" + self.n
    def __format__(self, s):
        return s + "→" + self.n
def g(s):
    for c in s:
        yield c * 2
n = Name("é日")
print(n, [n], f"{n} {n:é} {n!r:>12}|", "%s %r" % (n, n), list(g("éa")), "".join(g("日")))
def fun(x="dé", *, k="ké"):
    "docé"
    return x + k
print(fun(), fun("a", k="日"), len("naïve café"), "naïve café".title(), "straße".upper(), "ÀÉ".swapcase(), "ﬀ".capitalize())
text = "the quick brown fox — über alles “quoted” … €5"
print(text.split(), {w: len(w) for w in text.split()}, max(text), text.encode if False else 1)
print(text.count("—"), text.find("€", 5, -1), text.find("€", 5), text.rfind("e", 0, 30), text[10:20], text[-6:-1], text[30:2:-3], text.replace("—", "-", 1))
for w in ("ǅabc", "ᾳ", "ΐ", "ŉa", "ß", "ﬃ", "Σ", "ΑΣ", "AΣ'", "Σ'Σ", "a\u0301Σ", "İI", "ı", "ſ", "K", "Å", "ⓐ", "Ⅷ", "ↀ", "Ꭰ", "ა", "Ა", "𐐀", "𞤢"):
    print(ascii(w), ascii(w.upper()), ascii(w.lower()), ascii(w.title()), ascii(w.capitalize()), ascii(w.swapcase()), ascii(w.casefold()), w.isupper(), w.islower(), w.istitle(), w.isalpha(), w.isidentifier(), w.isprintable(), w.isalnum(), w.isnumeric())
for c in ("\xa0", "\u1680", "\u200b", "\ufeff", "\x85", "\x1c", "\u2029", "\xad", "\u0378", "\ue000", "٠", "①", "五", "๑", "𝟘", "_", "·", "゛", "℮", "ª"):
    print(ascii(c), repr(c), c.isspace(), c.isprintable(), c.isdigit(), c.isdecimal(), c.isnumeric(), c.isalpha(), c.isidentifier(), ("a" + c).isidentifier(), c.isalnum(), len(c.split()), len(("a" + c + "b").splitlines()))
for t in ("๑๒", "𝟘𝟙", "①", "1_٢", "-٣", "٣e٢", "\u2003-5\xa0", "五", "é"):
    for f in (int, float):
        try: print(f(t))
        except ValueError as e: print(type(e).__name__, e)
print("e\tü\tx\n\té".expandtabs(), "é日".encode if False else 2, "%c" % 0x1F600, "%5.2s|" % "日本語", f"{'日本語':*<6.2}", f"{'x':é^5}", format("é", ">3"), format("é", ""))
for s in ("  a b  ", "a  b c ", "", "  ", "abc", " x"):
    for n in (-1, 0, 1, 2, 5): print(s.split(None, n), s.rsplit(None, n), s.split(maxsplit=n))
'''

BYTES = r'''
b = b"xy\x00\xff'\n"
print(b, len(b), b[0], b[-3], b[1:4], b[::-1], list(b), [b], repr(b), str(b), f"{b} {b!r}", "%s" % b)
print(b"a" + b"b", b"ab" * 3, 2 * b"z", b"a" == b"a", b"a" == "a", b"a" < b"b", b"" or "empty", bool(b""), 120 in b, b"y\x00" in b, 5 in b)
print({b"k": 1}[b"k"], b"k" in {b"k"}, hash(b"a") == hash(b"a"), type(b), isinstance(b, bytes), sorted([b"b", b"a\xff", b"a"]), max(b), sum(b"ab"))
print(b"a,b,,c".split(b","), b" a  b ".split(), b"a\x1cb \x85c".split(), b",".join([b"a", b"b"]), b"abcabc".find(b"c"), b"abc".index(b"b"), b"aXbX".replace(b"X", b"--"), b"\xe9a".upper(), b"  x ".strip(), b"xax".strip(b"x"), b"ab".startswith(b"a"), b"ab".endswith((b"z", b"b")), b"a-b-c".partition(b"-"), b"a".center(5, b"*"), b"7".zfill(3), b"a\0b\0".split(b"\0"), b"aab".count(b"a"), b"ab".removeprefix(b"a"), b"Ab c".title(), b"12".isdigit(), b"\xe9".isalpha())
print("é日😀".encode(), "abc".encode("ascii"), "é".encode("latin-1"), "é".encode(encoding="UTF_8"), b"\xc3\xa9".decode(), b"\xe9".decode("latin1"), b"a\0b".decode() == "a\0b", bytes(3), bytes([1, 2, 255]), bytes("é", "utf-8"), bytes(), bytes(b"q"), b"\x01\xab".hex(), r"\n".encode(), rb"\n", b'"', b'\'"')
print(int(b"12"), float(b" 1.5 "), ord(b"a"), b"%d".isalpha(), tuple(b"ab"), dict(zip(b"ab", "cd")), *b"hi", set(b"aa"), list(reversed(b"ab")), list(enumerate(b"a")))
x, y = b"pq"
b2 = b"1"
b2 += b"2"
b2 *= 2
print(x, y, b2, bytes(range(5)), b"a" is not None, any(b"\0"), [c + 1 for c in b"ab"])
def show(f):
    try: print(f())
    except Exception as e: print(type(e).__name__, e)
for f in (lambda: b"a" + "b", lambda: "a" + b"b", lambda: b"a" * b"b", lambda: b"a"[5], lambda: b"a"["x"], lambda: "a" in b"a", lambda: 300 in b"a", lambda: b"a" < "a", lambda: bytes("a"), lambda: bytes(-1), lambda: bytes([256]), lambda: bytes(1.5), lambda: int(b"zz"), lambda: ord(b"ab"), lambda: b",".join(["a"]), lambda: b",".join([b"a", 1]), lambda: b"a" + 1, lambda: format(b"a", ">3"), lambda: b"abc".index(b"z"), lambda: b"a".split(b""), lambda: b"a" - 1, lambda: "b" + 1): show(f)
try: b"\xff".decode()
except UnicodeDecodeError: print("bad")
try: "é".encode("ascii")
except ValueError: print("bad too")
print(b"abc".index(b"b"), b"\101\0\12a\x41\377", b"a\
b", "xbx".rindex("x"))
'''

# A clause after a body on the line of its header.
ONE_LINE = r'''
class E(Exception): pass
def f(n):
    try: raise E
    except E: print("e")
    try: x = 1
    except E: print("no")
    else: print("else", x)
    finally: print("fin")
    try: n / 0
    except ZeroDivisionError: pass
    finally: print("f2"); print("f3")
for i in [1]: pass
else: print("for else")
for i in [1]: break
else: print("no")
while False: pass
else: print("while else")
if f(1): pass
elif 0: pass
else: pass
print("end")
'''

# The module `sys`, print to a file, `**` to a builtin, fields with parts.
NAMED = r'''
import sys
import sys as system
class P:
    def __init__(self): self.x = 1.5
def f(**k): return list(k.items())
def g(*a, **k): return a, k
d = {"m": 5, "n": None}
print(f(**d, o=[]), f(o=[], **d), f(z=(1), **{"a": 1}, y={}, **{}), g(1, *[2], q=[], **d, r=""), f(
    b=[],
    **d, a={"k": 1}))
print("{first} {last!r:>5} {0} {m}".format(7, **{"first": "Jo", "last": "Li"}, m=3), "{0[0]} {0[1]} {1[k]} {2.x} {3.real} {3.imag} {4.real}".format(["zero", "one"], {"k": 2}, P(), 5, True))
print(dict(d, z=1), dict(**d), dict([("a", 1)], **d, b=[]), dict(a=1, **d))
opts = {"sep": "-", "end": "!\n"}
print(1, 2, **opts)
print(*[1, 2], **opts, flush=True)
print("x", file=sys.stderr)
print("é", 1, sep="|", file=system.stdout)
print("n", file=None)
print(sys.stdout.write("wrote\n"), sys.maxsize, (5).real, (2.5).imag, (True).numerator, (7).denominator, sys.stdout is sys.stdout)
sys.stdout.flush()
print("a", **{"file": sys.stderr})
try: print("{a} {b}".format(**{"a": 1}))
except KeyError as e: print("KeyError", e)
try: dict(1, **d)
except TypeError as e: print(e)
def main(n):
    if n: sys.exit(n)
    sys.exit()
try: main(3)
except SystemExit as e: print("exit", e.code)
main("bye é")
'''

# `is` of numbers and strings, as the words of the first build have it.
IDENTITY = r'''
def same(x):
    return x
print(same(1), same(2.5), same("a"), same(True), same(None))
def j(a, b):
    return a + b
x = "ab"
y = j("a", "b")
print(x is y, x is "ab", y is y, j("", "q") is "q")
a = 1000
b = a
print(a is b, a is a, a is 1001, 5 is 5, j(4, 1) is 5)
f = 2.5
g = f
print(f is g, f is not g, f is 3.5)
t = (1, 2)
v = t
xs = [t, 1]
print(t is v, xs[0] is t, [1] is [1], xs is xs, chr(65) is "A", None is None)
r = range(3)
q = r
print(r is q, xs.append is xs, type(1) is int, type("") is str)
'''

# Imports nothing is done with, a "/" in a parameter list, causes.
SAID_ONLY = r'''
from __future__ import annotations
from typing import Any, List, Optional
import typing
import sys
sys.setrecursionlimit(5000)
def same(x: Any) -> Optional[int]:
    return x
print(same(1), same(2.5), same("a"), same(True), same(None))
def g(a, b=2, /, c=3, *, d=4):
    return [a, b, c, d]
print(g(1), g(1, 5), g(1, 2, 7, d="x"), g(1, c=9))
xs: List[int] = [1]
def e(n, *names, **kw):
    return n, names, kw
print(e(1, 2, k=3))
try:
    g()
except TypeError as err:
    print(err)
try:
    try:
        1 / 0
    except ZeroDivisionError as z:
        raise ValueError("bad") from KeyError("why")
except ValueError as v:
    print(v, repr(v))
def cause(n):
    print("cause", n)
    return OSError(n)
try:
    raise ValueError(1) from cause(2)
except ValueError as v:
    print(v)
try:
    raise ValueError(1) from 5
except TypeError as v:
    print(v)
try:
    raise ValueError(1) from KeyError
except ValueError as v:
    print(v)
'''

# What the decorator `dataclass` writes.
DATACLASSES = r'''
from dataclasses import dataclass, field
@dataclass
class P:
    x: int
    y: int = 2
    name: str = "n"
    def total(self):
        return self.x + self.y
@dataclass(order=True)
class Q:
    a: object
    b: float = -1.5
@dataclass
class Bag:
    """doc"""
    label: str
    items: list = field(default_factory=list)
    best: P = None
    size: int = field(default=7)
    count = 3
    def __post_init__(self):
        self.n = len(self.items)
@dataclass
class R3(P):
    z: tuple = (1, "a")
    y: int = 9
@dataclass()
class Own:
    v: int
    def __repr__(self):
        return "Own!" + str(self.v)
    def __eq__(self, other):
        return True
@dataclass
class Empty:
    pass
class Sub(P):
    pass
def same(x):
    return x
print(same(1), same(2.5), same("a"), same(True), same(None))
p = P(1)
print(p, p.total(), P(1, 3, "q"), P(y=4, x="s"))
print(P(1) == P(1), P(1) == P(1, 3), P(1) != P(1), P(1) == 5, P.y, P.name)
print(Q(1) < Q(2), Q(1, 2.0) >= Q(1, 1), sorted([Q(3), Q(1), Q(2)]), max(Q("a"), Q("b")))
b = Bag("one")
c = Bag("two", [1, "x"], p)
b.items.append(5)
print(b, c, b.n, c.n, Bag("three").items, Bag.size, Bag.count)
print(R3(1), R3(1, 2, "m", ()), R3(1) == P(1), Sub(5), Sub(5) == P(5))
print(Own(3), Own(3) == 7, [Own(1)], Empty(), Empty() == Empty())
try:
    P()
except TypeError as e:
    print(e)
try:
    print({P(1): 1})
except TypeError as e:
    print("unhashable")
try:
    Q(1) < 3
except TypeError as e:
    print(e)
p.x = 10
print(p, isinstance(p, P), f"{p} {p!r:>40}")
'''

# `math`, `operator`, `functools` and `string`.
MODULES = r'''
import math
import operator as op
from functools import reduce, lru_cache, cache, partial, wraps, cmp_to_key
from math import sqrt, pi as PI
import string, sys
def same(x):
    return x
print(same(1), same(2.5), same("a"), same(True), same(None))
def show(f, *a):
    try:
        print(f(*a), end=" ")
    except Exception as e:
        print(type(e).__name__, e, end=" ")
print(math.pi, math.e, math.tau, math.inf, -math.inf, math.nan, PI, f"{math.pi:.3f} {sqrt(2)}")
xs = [0, 1, -1, 2, 0.5, -0.5, 1.5, 1e15, -3.7, True, math.inf, -math.inf, math.nan, "s"]
for f in (math.sqrt, math.fabs, math.floor, math.ceil, math.trunc, math.log, math.log2, math.log10, math.atan, math.tanh, math.isnan, math.isinf, math.isfinite, math.degrees, math.radians, math.cbrt):
    for x in xs:
        show(f, x)
    print()
for f in (math.asin, math.acos, math.acosh, math.atanh, math.log1p, math.exp, math.sinh, math.cosh, math.sin, math.cos, math.tan):
    for x in (0, 1, -1, 2, 1e4, math.inf):
        show(f, x)
    print()
for a, b in ((12, 18), (0, 5), (-4, 6), (7, 0), (2.0, 1), (1, 3), (5, 2)):
    show(math.gcd, a, b); show(math.lcm, a, b); show(math.comb, a, b); show(math.perm, a, b)
    show(math.fmod, a, b); show(math.atan2, a, b); show(math.copysign, a, -b); show(math.pow, a, b)
    show(math.isclose, a, b); show(math.log, abs(a), abs(b))
    print()
print(math.gcd(), math.lcm(), math.gcd(12, 18, 27), math.lcm(2, 3, 4), math.comb(60, 30), math.perm(5), math.factorial(20), math.prod([1, 2.5, 4]), math.prod([2, 3], start=5))
for n in (0, 1, 15, 16, 17, 10 ** 18, 999999999999999999, -1):
    show(math.isqrt, n)
show(math.factorial, -1); show(math.factorial, 2.0); show(math.pow, 0, -1); show(math.pow, -8, 1 / 3); show(math.pow, 10, 400)
print(math.isclose(1.0, 1.0 + 1e-10), math.isclose(1, 1.1, rel_tol=0.2), math.isclose(0, 1e-9, abs_tol=1e-8))
print(op.add(1, 2), op.add("a", "b"), op.itemgetter(1)([5, 6]), op.itemgetter(0, 2)("abc"), op.not_([]), op.contains([1], 1), list(map(op.mul, [1, 2], [3, 4])))
print(sorted([(1, "b"), (2, "a")], key=op.itemgetter(1)), op.truth(3), op.neg(4), op.mod(-7, 3), op.xor(5, 1))
print(reduce(lambda a, b: a + b, [1, 2, 3]), reduce(op.mul, [2, 3], 10), reduce(op.add, [], "e"))
show(reduce, op.add, [])
print()
calls = []
@lru_cache(maxsize=None)
def fib(n):
    calls.append(n)
    return n if n < 2 else fib(n - 1) + fib(n - 2)
print(fib(30), len(calls), fib.__name__)
@lru_cache(maxsize=2)
def two(n, m=0):
    calls.append((n, m))
    return n
calls.clear()
two(1); two(2); two(1); two(3); two(2); two(1, m=0); two(True); two(1.0)
print(calls)
@cache
def c(x): return [x]
print(c(1) is c(1), c("a"))
@lru_cache
def e(x): return x * 2
print(e("z"), e(4))
def traced(f):
    @wraps(f)
    def inner(*a, **k):
        print("call", f.__name__, a, k)
        return f(*a, **k)
    return inner
@traced
def add(a, b=1): return a + b
print(add(2), add(2, b=5), add.__name__)
p = partial(add, 10)
print(p(), p(3), partial(add, b=2)(5))
print(sorted([3, 1, 2], key=cmp_to_key(lambda a, b: b - a)), max([1, 5, 2], key=cmp_to_key(lambda a, b: a - b)))
print(string.ascii_lowercase, string.digits, repr(string.punctuation), string.hexdigits, repr(string.whitespace))
print(sys.maxsize)
'''

# `itertools` and `copy`.
ITERATORS = r'''
import itertools
from itertools import chain, islice, count, product, permutations, combinations as comb, groupby
import copy
from copy import deepcopy
def same(x):
    return x
print(same(1), same(2.5), same("a"), same(True), same(None))
print(list(chain([1], "ab", (2.5,))), list(islice(count(5), 3)), list(islice("abcdef", 1, None, 2)), list(islice([1, 2, 3], 0)))
print(list(product([1, 2], "ab")), list(product([0, 1], repeat=2)), list(product()), list(product([], [1])))
print(list(permutations([1, 2, 3])), list(permutations("abc", 2)), list(permutations([1], 2)))
print(list(comb([1, 2, 3, 4], 2)), list(comb("ab", 0)), list(comb("ab", 3)), list(itertools.combinations_with_replacement("ab", 2)))
for k, g in groupby("aabbbca"):
    print(k, list(g), end=" ")
print([(k, len(list(g))) for k, g in groupby([1, 3, 2, 4, 5], key=lambda x: x % 2)])
gs = [(k, g) for k, g in groupby([1, 1, 2])]
print([(k, list(g)) for k, g in gs])
print(list(itertools.accumulate([1, 2, 3])), list(itertools.accumulate([1, 2, 3], lambda a, b: a * b, initial=10)), list(itertools.accumulate([])))
print(list(itertools.takewhile(lambda x: x < 3, [1, 2, 3, 1])), list(itertools.dropwhile(lambda x: x < 3, [1, 2, 3, 1])), list(itertools.filterfalse(None, [0, 1, "", 2])))
print(list(itertools.starmap(pow, [(2, 3), (3, 2)])), list(itertools.compress("abc", [1, 0, 1])), list(itertools.pairwise([1, 2, 3])), list(itertools.pairwise([1])))
print(list(itertools.zip_longest([1, 2, 3], "a", fillvalue="-")), list(itertools.zip_longest([1], [2, 3])), list(itertools.repeat("x", 3)))
c = itertools.cycle([1, "b"])
print([next(c) for i in range(5)], next(itertools.repeat(7)), next(itertools.count(0.5, 0.25)))
it = iter([1, 2, 3, 4, 5])
print(list(islice(it, 2)), list(it))
try:
    islice([1], -1)
except ValueError as e:
    print(e)
class Node:
    def __init__(self, v, next=None):
        self.v = v
        self.next = next
a = [1, [2, "x"], {"k": [3]}, (4, [5]), (6, 7), {8}, frozenset([9])]
b = copy.copy(a)
d = deepcopy(a)
a[1].append("new")
a[2]["k"].append(None)
a[3][1].append(1)
a.append(0)
print(a, b, d, d[4] is a[4], b[1] is a[1], d[3] is a[3])
n = Node(1, Node([2]))
n.next.next = n
m = copy.copy(n)
o = deepcopy(n)
n.next.v.append(5)
n.v = 3
print(m.v, m.next is n.next, o.v, o.next.v, o.next.next is o, isinstance(o, Node))
loop = [1]
loop.append(loop)
l2 = deepcopy(loop)
print(l2[1] is l2, copy.copy("s"), deepcopy(3), copy.copy({1: 2}), deepcopy((1, "a")))
shared = [1]
q = deepcopy([shared, shared])
print(q[0] is q[1], q[0] is shared)
'''

# An `Enum`: its members, going through it, and asking it for one.
ENUMERATION = r'''
from enum import Enum, auto
class Color(Enum):
    RED = 1
    GREEN = "g"
    BLUE = 2.5
    def pretty(self):
        return self.name.lower() + "=" + str(self.value)
class Step(Enum):
    ONE = auto()
    TWO = auto()
    TEN = 10
    MORE = auto()
class Op(Enum):
    ADD = "+"
    def __str__(self):
        return "op " + self.value
def same(x):
    return x
print(same(1), same(2.5), same("a"), same(True), same(None))
print(Color.RED, repr(Color.RED), Color.RED.name, Color.RED.value, Color.BLUE.pretty(), [Color.GREEN])
print(Color.RED == Color.RED, Color.RED is Color.RED, Color.RED != Color.GREEN, Color.RED == 1)
for c in Color:
    print(c.name, c.value, end="; ")
print([s.value for s in Step], len(Step), list(Step)[1])
print(Color(1), Color("g") is Color.GREEN, Color["BLUE"], same(Color.RED))
d = {Color.RED: "r", Step.ONE: 1}
print(d[Color.RED], Color.GREEN in d, d)
print(f"{Color.RED} {Op.ADD} {Op.ADD!r} {Color.RED:>12}|", isinstance(Color.RED, Color), type(Color.RED).__name__)
try:
    Color(9)
except ValueError as e:
    print(e)
try:
    Color["ZZ"]
except KeyError as e:
    print("KeyError", e)
try:
    Color.RED < Color.GREEN
except TypeError as e:
    print(e)
print(Color.RED in Color, Color.RED in [Color.GREEN, Color.RED], (Color.RED or 0) is Color.RED, bool(Color.RED))
def which(c):
    if c is Color.RED:
        return "red!"
    return c.value
print(which(Color.RED), which(Color.GREEN), sorted(Color, key=lambda c: str(c.value)))
'''

# What an operation answers with the object it was given, and what with a new one.
IDENTITIES = r'''
def same(x): return x
print(same(1), same(2.5), same("a"), same(True), same(None))
def f(p, q):
    a = 1000
    b = a
    c = a + 1 - 1
    d = 1000
    e = p + 0
    n = 1024 + p - p
    print(a is b, a is c, a is d, e is p, a is not c, c is c, p is p, n is 1024, a is 1001, n + 1 - 1 is n)
    x = 2.5
    y = x * 1
    z = x
    print(x is y, x is z, x is 2.5, y is not x, x is 5 / 2, len("ab") is 2)
    w = float("nan")
    v = w
    print(w is w, w is v, w == w)
f(5000, 7)
def words(s, t, b):
    print(str(s) is s, s[:] is s, s + "" is s, "" + s is s, s * 1 is s, s.strip() is s, s.replace("z", "y") is s, "".join([s]) is s, f"{s}" is s, "%s" % s is s, "{}".format(s) is s)
    print(s.lstrip("x") is s, s.split("x")[0] is s, s.center(3) is s, s.ljust(1) is s, s.zfill(2) is s, format(s, "") is s, s.removeprefix("q") is s, s.expandtabs() is s, s.partition("x")[0] is s, s.rstrip() is s, s.rjust(2) is s, s.removesuffix("q") is s)
    print(s.lower() is s, s.upper() is s, s[1:3] is s, s.title() is s, repr(s) is s, min(s, s) is s, s.capitalize() is s, s.splitlines()[0] is s, s.split(" ")[1] is "w", s[0:7] is s, f"{s!s}" is s, f"{s:>3}" is s, s.rsplit("x")[0] is s, s.rpartition("x")[2] is s, s.split()[0] is s)
    print(tuple(t) is t, t[:] is t, t + () is t, () + t is t, t * 1 is t, (*t,) is t, tuple(list(t)) is t, () is tuple([]), t[1:1] is ())
    print(bytes(b) is b, b[:] is b, b + b"" is b, b.strip() is b, b"".join([b]) is b, b.lower() is b, b * 1 is b, b.replace(b"z", b"") is b, b.split(b"x")[0] is b, b"a" is bytes([97]))
    u = s
    k = s + "!"
    print(u is s, k is s + "!", s is "hello w", "a" + "b" is "ab", s[0] is "h", "é" is chr(233), "日" is chr(0x65e5), [s][0] is s, {"k": s}["k"] is s)
words("hello w", (1, 2, "z"), b"abc")
i = 300
j = i
while i < 303:
    i += 1
print(i is j, i is 303 or i == 303, int("70000") is int("70000"), same is same, [] is [], None is None)
'''

# Aliases, hidden names, `IntEnum`, and `__index__`.
INTEGER_ENUMERATION = r'''
import enum
from enum import Enum, IntEnum, auto, unique
class C(Enum):
    A = 1
    B = "x"
    ALSO = 1
class Old(enum.Enum):
    ONE = enum.auto()
    TWO = enum.auto()
@unique
class Num(IntEnum):
    ZERO = 0
    LOW = 1
    HIGH = 10
    def twice(self): return self * 2
def same(x): return x
print(same(1), same(2.5), same("a"), same(True), same(None))
def f(C): return C
def g():
    C = [5]
    return C, len(C)
def h(n):
    return [c.value for c in C if c is not n], (lambda C: C + 1)(4)
print(f(3), g(), h(C.A), C.ALSO, C.ALSO is C.A, C["ALSO"], [c.name for c in C], len(C), C(1), 1 in C, "zz" in C, C.A in C)
print(Old.ONE, Old.TWO.value, list(Old))
print(Num.LOW, repr(Num.LOW), [Num.HIGH], Num.LOW + 1, 1 + Num.LOW, Num.HIGH - Num.LOW, Num.HIGH / 4, Num.HIGH // 3, -Num.HIGH, Num.HIGH % 3, Num.HIGH.twice(), 2 ** Num.HIGH, Num.HIGH * 1.5)
print(Num.LOW == 1, 1 == Num.LOW, Num.LOW == Num.HIGH, Num.LOW < Num.HIGH, Num.LOW >= 1, 5 < Num.HIGH, Num.LOW != 1, Num.LOW == "a", bool(Num.ZERO), not Num.LOW, max(Num), sorted([Num.HIGH, 5, Num.LOW]), sum(Num), sum([Num.LOW, 2]))
xs = ["a", "b", "c"]
print(xs[Num.LOW], xs[:Num.LOW], xs * Num.LOW, "%d %s %r %05.1f %x" % (Num.HIGH, Num.HIGH, Num.LOW, Num.HIGH, Num.HIGH), f"{Num.HIGH} {Num.HIGH:>5} {Num.HIGH!r} {Num.HIGH:03d}", str(Num.HIGH), int(Num.HIGH), float(Num.LOW), list(range(Num.LOW, 3)), {Num.LOW: "one"}[1], {1: "one"}[Num.LOW], Num(10), Num["LOW"], Num.LOW & 3, Num.HIGH | 1, 1 << Num.LOW, hash(Num.LOW) == hash(1), chr(Num.HIGH + 60), hex(Num.HIGH), abs(Num.LOW), divmod(7, 2), Num.HIGH.name, Num.HIGH.value, Num.LOW is Num.LOW, Num.LOW in (1, 2), Num.LOW in {1})
for bad in (lambda: Num.LOW + "a", lambda: Num(77), lambda: C("q"), lambda: Num.LOW < "a", lambda: xs[C.A]):
    try: print(bad())
    except (TypeError, ValueError) as e: print(type(e).__name__, e)
class I:
    def __index__(self): return 3
i = I()
print([1, 2, 3, 4][i], "abcdef"[:i], [0] * i, i * "ab", "%d|%x" % (i, i), chr(i) == "\x03", range(i), hex(i), round(2.34567, i), bytes(i), "a".center(i, "-"), int(i), {3: 1}.get(i), float(i))
'''

# `os`, `os.path` and `open`.
FILES_AND_PATHS = r'''
import os
import os.path as p
from os import path, getcwd
from os.path import join, basename
def same(x): return x
print(same(1), same(2.5), same("a"), same(True), same(None))
for a in ("a/b.c", "/x//y/", "", "/", "a", ".b", "a/..b", "x.tar.gz", "//a", "a/./b/../../c", "/../a", "..", "a/"):
    print(os.path.split(a), p.basename(a), path.dirname(a), os.path.splitext(a), os.path.normpath(a), os.path.isabs(a), join("d", a), join(a, "e", "f"))
print(os.path.exists("/etc"), os.path.isdir("/etc"), os.path.isfile("/etc/hosts"), os.path.exists("/nope"), os.path.isfile("/etc"), os.path.islink("/etc"), os.path.lexists("/nope"))
print(os.getcwd() == getcwd(), len(os.getcwd()) > 1, os.path.abspath("x") == join(os.getcwd(), "x"), os.path.relpath("/a/b/c", "/a/d"), os.sep, repr(os.linesep), os.name, os.curdir)
print(os.getenv("NO_SUCH_THING"), os.getenv("NO_SUCH_THING", "d"), os.getenv("HOME") is not None, os.getpid() > 1)
print(os.path.commonprefix(["abc", "abd"]), basename("q/r"))
here = "pdir_for_a_test"
if not os.path.exists(here):
    os.mkdir(here)
try: os.mkdir(here)
except FileExistsError as e: print(e, e.errno, e.strerror, e.filename, e.args, repr(e))
name = join(here, "f.txt")
with open(name, "w") as f:
    print(f.write("one\ntwo\n"), f.writable(), f.closed)
    print("three", 3, file=f)
    print("x", "y", sep="-", end="", file=f)
print(f.closed, os.path.getsize(name))
with open(name) as f:
    for line in f: print(repr(line))
with open(name, encoding="utf-8") as f:
    print(repr(f.readline()), f.read(3), repr(f.read()), repr(f.read()))
print(open(name).read().split(), open(name).readlines(), [l.strip() for l in open(name, "r")])
with open(name, "a") as f: f.writelines(["\n", "é€\n"])
print(open(name).read()[-5:], open(name, "rb").read()[-6:], len(open(name, "rb").read()))
with open(name, "wb") as f: f.write(b"ab\r\ncd\re")
print(repr(open(name).read()), open(name, "rb").readlines())
try: open("/nonexistent")
except FileNotFoundError as e: print(e, e.errno, e.filename, e.args, repr(e), isinstance(e, OSError))
try: open("/etc")
except OSError as e: print(type(e).__name__, e)
try: open(name, "q")
except ValueError as e: print(e)
f = open(name)
f.close()
try: f.read()
except ValueError as e: print(e)
try:
    with open(name, "w") as g: g.write(5)
except TypeError as e: print(e)
os.rename(name, name + "2")
os.remove(name + "2")
try: os.remove(name)
except OSError as e: print(e)
os.rmdir(here)
print(os.path.exists(here))
import os
print(os.path.exists("u"), os.path.basename("é/日本"), os.path.splitext("é.ü"))
print(os.getcwd() == os.path.abspath("."), os.path.isdir("dé"))
with open("dé.txt", "w") as f: f.write("ñ\n")
with open("dé.txt") as f: print(f.read())
os.remove("dé.txt")
'''

# The arguments of an `OSError`, and an `open` that is not reached.
SYSTEM_ERRORS = r'''
def same(x): return x
print(same(1), same(2.5), same("a"), same(True), same(None))
class Mine(OSError): pass
for e in (OSError("x"), OSError(), FileNotFoundError(2, "gone"), PermissionError(13, "no", "f"), FileNotFoundError(5), Mine("m"), TimeoutError(60, "slow", None)):
    print(e, repr(e), e.args, e.errno, e.strerror, e.filename, len(e.args))
def g():
    print(open("/nope"))
def unused():
    return open("x", "r+")
'''

# Not mixed: the first build answered 1 and an address.
PATHS_ALONE = r'''
import os
print(os.path.join("a", "b"), os.path.basename("a/b"), os.path.exists("/etc"))
'''

# Integers past 64 bits.
BIG_INTEGERS = r'''
def same(x): return x
print(same(1), same(2.5), same("a"))
a = 99999999999999999999
print(a, -a, a + 1, a - a, a * a, a // 7, a % 7, -a // 7, -a % 7, a // -7, a % -7, divmod(a * a, a + 3))
x = 1
for i in range(1, 40): x = x * i
print(x, x // (x // 5), 2 ** 100, (-3) ** 77, 1 << 90, (1 << 90) >> 88, -(1 << 90) >> 3)
print(hash(a), hash(-a), a == 1e20, a < 1e20, a > 1e19, float(a), a / 3, 1 / a, a / a, int(1e30), int("123456789012345678901234567890"), hex(a), bin(a), oct(-a))
print(f"{a:,} {a:_x} {a:>30} {a:+d} {a:e}", "%d %x" % (a, -a), a & 0xffffffffffffffffffff, -a & 0xffff, a | 1, a ^ -1, ~a)
print(9223372036854775807 + 1, -9223372036854775808, -9223372036854775808 - 1, 9223372036854775808 - 1, -(-9223372036854775808))
print(pow(3, 1000, 10**20), pow(7, -1, 10**18 + 9), {2**70: 1}[2**70], len(str(3 ** 5000)), a.bit_length(), round(a, -3), sum([a, a]), max(a, 5), sorted([a, 1, -a]))
'''


# Ranges past 64 bits, and the methods of an integer.
BIG_RANGES_AND_BYTES = r'''
def same(x): return x
print(same(1), same(2.5), same("a"))
B = 2 ** 100
r = range(B)
print(r, r[0], r[-1], r[B - 1], len(range(B, B + 5)), bool(r), bool(range(B, B)), range(B, B + 9, 2)[1], range(5, B, B // 3))
def show(f):
    try: return f()
    except (OverflowError, IndexError, ValueError, TypeError) as e: return type(e).__name__ + ": " + str(e)
print(show(lambda: len(r)), show(lambda: r[B]), show(lambda: list(r)), show(lambda: chr(B)), show(lambda: [1][B]), show(lambda: range(B, "a")), show(lambda: range(1, B, 0)))
print(list(range(B, B + 3)), list(reversed(range(B, B + 3))), list(range(B, B - 9, -4)), list(range(2**63 - 2, 2**63 + 2)), list(range(-2**63, -2**63 + 2)), [x for x in range(-2**64, -2**64 + 3)])
for i in range(B, B + 4, 3): print(i)
for i in range(10**20):
    if i > 2: break
    print(i)
for i, j in zip(range(B, B * 2, B // 2), "ab"): print(i, j)
print(B in r, B - 1 in r, -1 in r, 5 in r, B in range(10), B + 2 in range(B, B * 2, 2), range(B) == range(B), range(B, B) == range(0), r.start, r.stop, r.step, range(B, B + 5).index(B + 3), range(3, 30, 4).index(11), range(3, 30, 4).count(11), range(B, B + 5).count(B + 5), "abc"[:B], [1, 2, 3][-B:B], range(10)[B:], sum(range(B, B + 3)), max(range(B, B + 3)), -2**63 in range(-2**63, 2**63 - 1), len(range(-2**62, 2**61)))
print((255).to_bytes(2, "big"), (B + 1).to_bytes(16, "little"), int.from_bytes(b"\x01\x02", "big"), int.from_bytes((B * 3).to_bytes(20, "big"), "big") == B * 3, (-B).to_bytes(14, "little", signed=True), int.from_bytes((-B).to_bytes(14, "little", signed=True), "little", signed=True) == -B, (B - 1).bit_count(), (-7).bit_count(), (5).conjugate(), B.as_integer_ratio(), show(lambda: (256).to_bytes(1, "big")), show(lambda: (-1).to_bytes(1, "big")), show(lambda: (200).to_bytes(1, "big", signed=True)), (5).to_bytes(), int.from_bytes([1, 0]), (0).to_bytes(0, "big"), show(lambda: (5).to_bytes(2, "middle")), B.numerator, B.denominator, (7).real, (7).imag, (2.5).as_integer_ratio(), (1e-300).as_integer_ratio()[1].bit_length(), (1e300).as_integer_ratio()[1], (2.5).real, True.numerator)
'''

# `math`, limits and errors of big integers.
BIG_MATHEMATICS = r'''
import math
from math import comb, factorial, gcd, isqrt
def same(x): return x
print(same(1), same(2.5), same("a"))
B = 10 ** 50
def show(f):
    try: return f()
    except (OverflowError, ValueError, TypeError, ZeroDivisionError) as e: return type(e).__name__ + ": " + str(e)
print(factorial(50), factorial(0), len(str(factorial(1000))), comb(200, 100), math.perm(60, 30), gcd(B, 6 ** 80), math.lcm(B, 7 ** 30), isqrt(B), isqrt(B - 1), isqrt(2 ** 200 - 1), isqrt(10 ** 401), isqrt(17), isqrt(0), isqrt(2**63), isqrt(2**64 - 1), isqrt(3037000500**2 - 1))
print(math.prod(range(1, 30)), math.sqrt(B), math.floor(1e25), math.ceil(-1e25), math.trunc(1e25), math.pow(B, 2), show(lambda: math.sqrt(10 ** 400)), show(lambda: math.exp(B)), math.log(10 ** 400), math.log2(2 ** 2000), math.log10(10 ** 500), math.log(B), math.log(10 ** 400, 10), show(lambda: math.log(-B ** 9)))
print(show(lambda: float(10 ** 400)), show(lambda: 10 ** 400 / 3), show(lambda: 10 ** 400 * 1.0), 10 ** 400 / 10 ** 399, 10 ** 400 // 10 ** 398, 10 ** 400 == 1e300, 10 ** 400 > float("inf"), show(lambda: int(float("inf"))), show(lambda: B // 0), show(lambda: B % 0), show(lambda: 1 << -1), show(lambda: B >> -1), show(lambda: pow(B, 2, 0)), show(lambda: pow(4, -1, 6)))
print(show(lambda: len(str(10 ** 4299))), show(lambda: str(10 ** 4300)), show(lambda: int("1" * 4300) % 97), show(lambda: int("1" * 4301)), show(lambda: int("12x" + "1" * 30)), len(hex(10 ** 5000)), show(lambda: f"{10 ** 4300}"), show(lambda: "%d" % 10 ** 4300), show(lambda: int("f" * 5000, 16) % 97), show(lambda: int("1_" * 20 + "1")), show(lambda: int("1__" * 20 + "1")), int("z" * 40, 36), show(lambda: int("9" * 25, 8)))
print(math.isclose(B, B + 1), B.is_integer(), abs(-B), sum([B, 1, 2.5]), divmod(-B, 7), divmod(B, -B), min(B, -B, 1.5), sorted([B, -B, 0, 1e60, -1e60, B + 1]), B in [1, B], [B].index(10 ** 50), len({B, B + 1, 10 ** 50}), {1e22: "f"}[10 ** 22], hash(10 ** 22) == hash(1e22), -B % 10 ** 9, isinstance(B, int), type(B), bool(B), B and 1, not B)
fib = [0, 1]
for i in range(300): fib.append(fib[-1] + fib[-2])
print(fib[-1], fib[100], sum(int(c) for c in str(2 ** 1000)))
x = 1
for i in range(70): x *= 7; x += i; x -= 1
x //= 3; x |= 1; x ^= B; x <<= 5; x >>= 3; x &= ~(1 << 60); x %= B; x **= 2
print(x)
def f(n): return 1 if n < 2 else n * f(n - 1)
print(f(60), f"{B:e} {B:.3f} {B:g} {B:%} {2**70:#x} {2**70:,}", str(B)[::-1][:5], repr(B), [B], (B,), {B: B})
print(1 if B else 0, "%s %r %i" % (B, B, B), "{:>60}".format(B), "{0:,}".format(B), round(B, -48), round(1.5 * B), int(-1.5e30), 7 * B // B, B * True, True + B, B - False, complex if False else 0)
'''

# Big integers where a word is asked for: hashes, starts, steps, operators.
BIG_WORDS = r'''
def same(x): return x
print(same(1), same(2.5), same("a"))
class H:
    def __init__(self, a, b): self.a, self.b = a, b
    def __hash__(self): return hash((self.a, self.b)) * 1000003 ^ hash("k") * 0
    def __eq__(self, o): return self.a == o.a and self.b == o.b
print(len({H(1, 2), H(1, 2), H(2, 1)}), hash(H(1, 2)) == hash(hash((1, 2)) * 1000003))
print(list(enumerate("ab", 10 ** 20)), list(enumerate("ab")), list(enumerate("ab", 2 ** 49 - 2)), [1, 2, 3, 4][::10 ** 20], [1, 2, 3][::-10 ** 20], "abc"[-10 ** 20::2])
try: print([1] * 10 ** 20)
except OverflowError as e: print(type(e).__name__)
class V:
    def __init__(self, n): self.n = n
    def __mul__(self, o): return V(self.n * o)
    def __rmul__(self, o): return V(o * self.n)
    def __lt__(self, o): return self.n < o
    def __index__(self): return self.n
print((V(10 ** 30) * 3).n, (10 ** 30 * V(2)).n, V(3) < 10 ** 30, 10 ** 30 > V(3), hex(V(2 ** 70)))
def digits(n, b):
    out = []
    while n: n, r = divmod(n, b); out.append(r)
    return out[::-1]
print(digits(3 ** 90, 7))
def h(s):
    x = 14695981039346656037
    for c in s: x = ((x ^ ord(c)) * 1099511628211) & 0xFFFFFFFFFFFFFFFF
    return x
print(h("hello"), h("hello") >> 33, h("world") % 1000)
def lcg(s): return (s * 6364136223846793005 + 1442695040888963407) % 2 ** 64
s = 1
for _ in range(5): s = lcg(s); print(s, s / 2 ** 64)
def inv(a, m): return pow(a, m - 2, m)
print(inv(12345, 2 ** 61 - 1), inv(3, 2 ** 127 - 1))
'''

# Not mixed: seen to leave 64 bits when it is followed.
BIG_LOOPS = r'''
def fact(n):
    r = 1
    for i in range(2, n + 1):
        r *= i
    return r


def fib(n):
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a


print(fact(30))
print(fib(150))
'''

# Not mixed: literals past 64 bits, and a mask.
BIG_LITERALS = r'''
x = 99999999999999999999
print(x, x % 10, x // 3)
print(-9223372036854775808, 9223372036854775808)


def low(n):
    return n & 0xFFFFFFFFFFFFFFFF


print(low(5), low(2 ** 63 - 1), low(-1))
'''

# `match`: every kind of pattern.
MATCH_STATEMENT = r'''
import enum
class Color(enum.Enum):
    RED = 1
    BLUE = 2
class P:
    __match_args__ = ("x", "y")
    def __init__(self, x, y): self.x, self.y = x, y
def f(v):
    match v:
        case 1 | 2: return "small"
        case -3 | 2.5: return "neg"
        case "a" "b": return "ab"
        case None: return "none"
        case True: return "true"
        case []: return "empty"
        case [x]: return ("one", x)
        case [1, y, *rest]: return ("list1", y, rest)
        case (a, [b, c]): return ("nest", a, b, c)
        case [*_, 9]: return "ends 9"
        case [first, *_]: return ("first", first)
        case {"k": 5, "z": z, **more}: return ("dict", z, more)
        case {"k": w}: return ("k", w)
        case {}: return "map"
        case P(0, y=yy): return ("P0", yy)
        case P(x=1) as p: return ("P1", p.y)
        case P(a, b) if a > b: return ("gt", a, b)
        case P(): return "P"
        case int(n) if n > 100: return ("big", n)
        case int() | float() as num: return ("num", num)
        case str(s): return ("str", s)
        case Color.RED: return "red"
        case Color(): return "color"
        case bytes(): return "bytes"
        case _: return "other"
for v in (1, 2, -3, 2.5, "ab", None, True, False, [], [7], [1, 2, 3, 4], (4, [5, 6]), [3, 9], [3, 4, 5], {"k": 5, "z": 1, "q": 2}, {"k": 3}, {"j": 3}, P(0, 1), P(1, 5), P(5, 3), P(5, 9), 500, 50, 1.5, "xyz", Color.RED, Color.BLUE, b"ab", {1}, range(3), 1.0):
    print(f(v))
'''

# `match` with dataclasses, guards, nesting, loops and generators.
MATCH_CLASSES = r'''
from dataclasses import dataclass
def same(x): return x
print(same(1), same(2.5), same("a"))
@dataclass
class Point:
    x: int
    y: int = 0
@dataclass
class Point3(Point):
    z: int = 9
@dataclass
class Line:
    a: Point
    b: Point
class Op:
    __match_args__ = ("name",)
    def __init__(self, name): self.name = name
class Sub(Op): pass
LIMITS = {"lo": 1}
def g(v):
    match v:
        case Point3(x, y, z): return f"3d {x} {y} {z}"
        case Point(0, 0): return "origin"
        case Point(x, y) if x == y: return f"diag {x}"
        case Point(x=xx): return f"pt {xx}"
        case Line(Point(a, b), Point(c, d) as end): return f"line {a} {b} {c} {d} {end}"
        case Sub("neg" | "not" as n): return "unary " + n
        case Op(n): return "op " + n
        case ("add", l, r) | ["plus", l, r]: return g(l) , g(r)
        case ("neg" | "not") as op, x: return op, x
        case {"type": "circle", "r": (int() | float()) as r}: return "circle", r
        case {"items": [first, *others], **kw}: return first, others, kw
        case [[a, b], *_, [c]]: return a, b, c
        case str() as s if len(s) > 3: return "long", s
        case "x" | "y": return "xy"
        case 0 | 1.0: return "bit"
        case bool(): return "bool"
        case int(n): return "int", n
        case tuple(): return "tuple", len(v)
        case list(l): return l, "list"
        case float(): return "float"
        case None: return
    return "none matched"
class Node:
    def __init__(self, kind, kids): self.kind, self.kids = kind, kids
def depth(n):
    match n:
        case Node(kind="leaf"): return 1
        case Node(kids=[]): return 0
        case Node(kids=ks):
            best = 0
            for k in ks:
                match depth(k):
                    case 0: continue
                    case 7: break
                    case d if d > best: best = d
            return best + 1
for v in (Point(0, 0), Point(3, 3), Point(3), Point3(1, 2), Line(Point(1, 2), Point(3)), Sub("neg"), Sub("zz"), Op("p"), ("add", 1, ["plus", "x", 5]), ("not", 4), {"type": "circle", "r": 2.5}, {"type": "circle", "r": "q"}, {"items": (1, 2, 3), "k": 4}, [[1, 2], [3]], [[1, 2], 5, [3]], "abcd", "x", "q", 0, 1, True, 12, (), (1,), [1, 2, 3, 4], 2.0, None, {}, {1, 2}, b"zz"):
    print(g(v))
print(depth(Node("a", [Node("leaf", []), Node("b", [Node("leaf", [])]), Node("c", [])])))
total = 0
for cmd in "go north", "go", "take key lamp", "quit now", "":
    match cmd.split():
        case ["go", ("north" | "south") as where]: print("going", where); total += 1
        case ["go"]: print("where?")
        case ["take", *things]:
            for t in things: print("took", t)
        case [word, *_] if word != "": print("no", word)
        case _: print("empty")
print(total, where, things)
x = 5
match x:
    case y: print("got", y)
match (1, 2):
    case (1, z) if z > 5: print("no")
    case (1, z): print("yes", z)
print(z)
try:
    match Point(1, 2):
        case Point(q, w) if q / 0: pass
except ZeroDivisionError as e: print(e, q, w)
def gen(v):
    match v:
        case [a, *r]:
            yield a
            yield from gen(r)
        case int(): yield v
print(list(gen([1, 2, 3])), [t for t in gen(4)])
def early(v):
    global seen
    match v:
        case [seen, _]: return True
    return False
print(early([7, 8]), seen, early(3))
match = 3
print(match)
'''

# `os.environ`, and a sequence repeated too often.
ENVIRONMENT = r'''
import os
from os import environ
def same(x): return x
print(same(1), same(2.5), same("a"))
print(os.environ.get("NO_SUCH_THING"), os.environ.get("NO_SUCH_THING", 5), "HOME" in os.environ, "NO_SUCH_THING" in environ, os.environ["HOME"] == os.getenv("HOME"))
try: os.environ["NO_SUCH_THING"]
except KeyError as e: print("KeyError", e)
os.environ["A_NEW_ONE"] = "é1"
print(os.environ["A_NEW_ONE"], os.getenv("A_NEW_ONE"), environ.setdefault("A_NEW_ONE", "2"))
for f in (lambda: "a" * 10 ** 30, lambda: [1] * 10 ** 30, lambda: 10 ** 30 * (1,), lambda: b"a" * -10 ** 30):
    try: print(len(f()))
    except OverflowError as e: print(e)
'''

# Integers past 64 bits in the containers of `collections`, and `match` on a namedtuple.
BIG_IN_COLLECTIONS = r'''
from collections import Counter, deque, namedtuple, defaultdict, OrderedDict
import random
def same(x): return x
print(same(1), same(2.5), same("a"))
P = namedtuple("P", "x y")
B = 10 ** 30
p = P(B, -B)
print(p, p.x + p.y, p == (B, -B), hash(p) == hash((B, -B)), p._replace(x=1))
c = Counter([B, B, 1, 2 ** 70]); c[B] += B; print(c[B], c.most_common(1), sum(c.values()), c.total())
d = deque([B], maxlen=2); d.append(2 ** 64); d.append(3); print(d, 2 ** 64 in d)
dd = defaultdict(int); dd["a"] += B; dd[B] -= B; print(dd, OrderedDict([(B, 1)]))
random.seed(5); print(random.random(), random.randint(1, 6), random.choice([B, 2]))
def m(v):
    match v:
        case (1, y): return "one", y
        case [x, y] if x == B: return "big", y
        case 1000000000000000000000000000000: return "lit"
        case int(): return "int"
print(m(p), m(P(1, 2)), m(B), m(B + 1), m(d))
'''

# `random` past 62 bits.
BIG_RANDOM = r'''
import random
def same(x): return x
print(same(1), same(2.5), same("a"))
def t(f):
    try: print(f())
    except (ValueError, OverflowError, TypeError) as e: print(type(e).__name__, e)
random.seed(7)
t(lambda: random.getrandbits(100))
t(lambda: random.randrange(10 ** 30))
t(lambda: random.randint(-10 ** 25, 10 ** 25))
t(lambda: random.randint(1, 2 ** 64))
random.seed(10 ** 30); t(lambda: random.random())
'''

# The parts of a number asked for by a format, and `is` in a comprehension.
NUMBERS_PARTS = r'''
def same(x): return x
print(same(1), same(2.5), same("a"))
print("{o.real}".format(o=5), "{0.real} {0.imag}".format(2.5))
print("{o.real} {o.numerator}".format(o=10**30))
xs = [1, 2, None]
print(any(x is xs[1] for x in xs), [x is None or x is xs[0] for x in xs], (lambda a, b: a is b)(xs, xs))
'''

# Enumerations and derived classes in a program that imports a module.
ENUMERATIONS_BESIDE_MODULES = r'''
import os, math
import random
from enum import IntEnum, Enum
def same(x): return x
print(same(1), same(2.5), same("a"))
class C(IntEnum):
    RED = 1
    BLUE = 2
class D(Enum):
    X = 1
class Low(Exception): pass
class Lower(Low): pass
print(C.RED + 1, C.BLUE, C(2).name, sorted([C.BLUE, C.RED]), C.RED < 2, {C.RED: 1}[1], f"{C.RED}", repr(C.RED), D.X, os.sep, math.isqrt(9))
try: raise Lower("x")
except Low as e: print(repr(e))
'''

# Integers past 64 bits and `match` beside `json`, `heapq`, `bisect`, `re`, `functools` and `abc`.
BIG_IN_LIBRARIES = r'''
import json, heapq, bisect, re, functools, math
from collections import ChainMap, namedtuple
from abc import ABC, abstractmethod
def same(x): return x
print(same(1), same(2.5), same("a"))
B = 10 ** 30
print(json.dumps({"a": B, "b": [-B, 2 ** 64, 1.5, 0.1], "c": None}), json.loads("[123456789012345678901234567890, -5, 18446744073709551616, 1e400, 1.7976931348623157e308]"))
print(json.loads(json.dumps(B)) == B, json.dumps({B: 1}), json.dumps([B, 2], indent=2))
h = [B, 3, -B, 2 ** 63, 2.5]
heapq.heapify(h); heapq.heappush(h, B - 1); print([heapq.heappop(h) for _ in range(len(h))])
print(heapq.nlargest(2, [1, B, B + 1, 1e30]), heapq.nsmallest(2, [B, -B, 0]), list(heapq.merge([1, B], [2, 2 ** 70])))
xs = [-B, 0, 2 ** 62, 2 ** 64, B]
print(bisect.bisect(xs, 2 ** 64), bisect.bisect_left(xs, 2 ** 64), bisect.bisect(xs, 1e30), bisect.bisect(xs, B - 1)); bisect.insort(xs, 2 ** 65); print(xs)
@functools.total_ordering
class V:
    def __init__(self, n): self.n = n
    def __eq__(self, o): return self.n == o.n
    def __lt__(self, o): return self.n < o.n
print(V(B) > V(1), V(B) >= V(B), V(-B) <= V(B), max(V(B), V(B + 1)).n)
print(f"{B:,} {B:x} {B!r:>35} {B:e} {-B:_d} {B/3} {0.1+0.2} {1e22} {1e23} {float(B)} {2**64/3!r}")
print(functools.reduce(lambda a, b: a * b, range(1, 30)), ChainMap({"a": B}, {"b": 1})["a"])
@functools.lru_cache(maxsize=None)
def fact(n): return n * fact(n - 1) if n else 1
print(fact(40))
class Shape(ABC):
    @abstractmethod
    def area(self): ...
class Sq(Shape):
    def __init__(self, s): self.s = s
    def area(self): return self.s ** 2
P = namedtuple("P", "x y")
def tell(v):
    match v:
        case {"kind": "sq", "s": int(s)}: return Sq(s).area()
        case [int(a), *rest]: return a, json.dumps(rest)
        case str(t) if (m := re.fullmatch(r"(\d+)-(\w+)", t)): return int(m[1]) * B, m.group(2)
        case Sq(s=s): return "sq", s
        case (x, y) if isinstance(v, P): return "P"
        case float(f): return f"{f}"
        case None: return "null"
for t in ('{"kind": "sq", "s": 1000000000000000000000}', "[7, 1, 2.50]", '"12-ab"', '"zz"', "1e16", "null", "0.1"): print(tell(json.loads(t)))
print(tell(Sq(B)), re.sub(r"\d+", lambda m: str(int(m[0]) ** 9), "x 1234 y 9"), [int(x) for x in re.findall(r"\d+", "1 99999999999999999999 3")])
try: Shape()
except TypeError as e: print(e)
print(5e-324, 1.7976931348623157e308, 123456789.123456789, 1e15, 1e16, float(2 ** 53 + 1), B * 1.0, round(2.675, 2), B % 7, 2 ** 0.5)
'''

# A class in a function is made anew by each call and sees its variables.
CLASSES_IN_FUNCTIONS = r'''
def make(n):
    class P:
        kind = n
        def __init__(self, x):
            self.x = x
        def add(self, y):
            return self.x + y + n
        def me(self):
            return P
        def __repr__(self):
            return f"P({self.x})"
    class Q(P):
        def __init__(self, x, y):
            super().__init__(x)
            self.y = y
        def add(self, y):
            return super().add(y) * 2 + self.y
    return P, Q
P1, Q1 = make(10)
P2, Q2 = make(20)
print(P1(1).add(2), Q1(1, 5).add(2), P2(1).add(2), Q2(1, 5).add(2))
print(P1(3), Q2(3, 4), P1.kind, Q2.kind, isinstance(Q1(1, 2), P1), isinstance(Q1(1, 2), P2), P1 is P2)
print(P1, Q2.__name__, Q2.__qualname__, P1.add.__qualname__, P1(1).me() is P1)
def f():
    class E(Exception):
        pass
    try:
        raise E("inner")
    except E as e:
        print("got", e, type(e).__name__, repr(e))
    return E
E = f()
try:
    raise E("again")
except Exception as e:
    print(e, isinstance(e, E))
def counter():
    count = 0
    class C:
        def bump(self):
            nonlocal count
            count += 1
            return count
    return C()
c = counter()
print(c.bump(), c.bump(), counter().bump())
def plug(Base):
    class Plug(Base):
        def hello(self):
            return "plug " + super().hello()
    return Plug
class H:
    def hello(self):
        return "H"
print(plug(H)().hello(), plug(plug(H))().hello())
class Outer:
    def build(self):
        me = self
        class Inner:
            def __init__(self):
                self.owner = me
            def __eq__(self, o):
                return self.owner is o.owner
        return Inner()
o = Outer()
print(o.build().owner is o, o.build() == o.build(), o.build().__class__ is o.build().__class__)
def many():
    out = []
    for i in range(3):
        class K:
            v = i
            def get(self):
                return self.v, i
        out.append(K())
    return [k.get() for k in out]
print(many())
def g():
    class S:
        def __iter__(self):
            yield 1
            yield 2
        @staticmethod
        def st(a):
            return a + 1
        @classmethod
        def cl(cls):
            return cls.__name__
        @property
        def pr(self):
            return 9
    yield S
    yield list(S())
    yield S.st(1), S.cl(), S().pr
for x in g():
    print(x if isinstance(x, (list, tuple)) else x.__name__)
f2 = plug(H)
'''

# Classes in loops, handlers, generators and methods, and what they are called.
CLASSES_IN_BLOCKS = r'''
class Dup:
    def who(self):
        return "module"
def f(flag, dflt=3):
    if flag:
        class Dup:
            def __init__(self, v=dflt * 2):
                self.__v = v
            def who(self):
                return "inner", self.__v, [self.__v + i + dflt for i in range(2)]
            def deep(self):
                def g(x):
                    def h():
                        return self.__v, x, dflt, Dup.__name__
                    return h()
                return g(1), (lambda q: q + dflt)(2)
    else:
        Dup = globals_dup
    return Dup()
globals_dup = Dup
print(f(True).who(), f(False).who(), Dup().who(), f(True).deep())
def tries():
    try:
        class T(ValueError):
            def __init__(self, m):
                super().__init__("T:" + m)
        raise T("x")
    except ValueError as e:
        print(type(e).__name__, e)
        class After:
            e2 = str(e)
            def get(self):
                return self.e2, n
        n = 4
        r = After().get()
    finally:
        class Fin:
            z = 1
    print(r, Fin.z)
    with Ctx() as c:
        class W:
            def m(self):
                return c, dir2
        dir2 = "d"
        print(W().m())
class Ctx:
    def __enter__(self):
        return "ctx"
    def __exit__(self, *a):
        return False
tries()
def gen(n):
    for i in range(n):
        class G:
            def __init__(self):
                self.i = i
            def val(self):
                return self.i, i
        got = yield G()
        if got:
            class H(G):
                def val(self):
                    return ("H",) + G.val(self)
            yield H()
g = gen(3)
a = next(g)
print(a.val())
b = g.send(True)
print(b.val(), a.val(), type(b).__name__, isinstance(b, type(a)))
print([x.val() for x in g])
def glob():
    global Made
    class Made:
        t = 5
        def me(self):
            return Made
glob()
print(Made.t, Made().me() is Made, Made.__qualname__, Made)
class Outer:
    limit = 3
    def items(self):
        outer = self
        class It:
            def __init__(self):
                self.n = 0
            def __iter__(self):
                return self
            def __next__(self):
                if self.n >= outer.limit:
                    raise StopIteration
                self.n += 1
                return self.n
        return It()
print(list(Outer().items()), sum(Outer().items()))
def tree():
    class Node:
        def __init__(self, v, *kids):
            self.v, self.kids = v, kids
        def walk(self):
            yield self.v
            for k in self.kids:
                yield from k.walk()
        def copy(self):
            return Node(self.v, *[k.copy() for k in self.kids])
    class Leaf(Node):
        def __init__(self, v):
            super().__init__(v)
        def copy(self):
            return Leaf(self.v)
    t = Node(1, Leaf(2), Node(3, Leaf(4)))
    return list(t.walk()), list(t.copy().walk()), isinstance(t.kids[0], Node)
print(tree())
def deco(cls):
    class Wrapped(cls):
        def who(self):
            return "w(" + str(super().who()) + ")"
    Wrapped.__name__
    return Wrapped
print(deco(deco(Dup))().who())
class Meta1:
    def run(self):
        class Impl(Mix, Dup):
            pass
        return Impl().who(), Impl().mix()
class Mix:
    def mix(self):
        return "mix"
print(Meta1().run())
def recur(k):
    class R:
        def get(self):
            return k
    if k == 0:
        return [R]
    return recur(k - 1) + [R]
rs = recur(3)
print([r().get() for r in rs], rs[0] is rs[1], isinstance(rs[0](), rs[1]))
def private():
    class _A:
        def __hid(self):
            return "hid"
        def show(self):
            return self.__hid()
    return _A().show()
print(private())
def ann():
    class A:
        x: int = 4
        y: "str"
        """doc"""
        def f(self): pass
    return A.x, A().f()
print(ann())
def f():
    global g, K
    def g():
        class In: pass
        return In
    class K:
        def m(self): pass
f()
print(g.__qualname__, g().__qualname__, K.m.__qualname__, K)
'''

# The order of the bases, by CPython's `__mro__`, and `super()` in it.
SEVERAL_BASES = r'''
class A:
    x = "A"
    def hi(self):
        return "A"
    def both(self):
        return "A.both"
class B(A):
    def hi(self):
        return "B>" + super().hi()
class C(A):
    x = "C"
    def hi(self):
        return "C>" + super().hi()
    def both(self):
        return "C.both"
class D(B, C):
    def hi(self):
        return "D>" + super().hi()
class E(D):
    def hi(self):
        return "E>" + super().hi()
print(D().hi(), D().x, D().both(), E().hi(), E().x, B().hi())
print(isinstance(D(), A), isinstance(E(), C), issubclass(D, C), issubclass(C, B), isinstance(C(), D), isinstance(E(), (B, int)))
class JsonMixin:
    def dump(self):
        return "{" + ", ".join(f"{k}={v}" for k, v in self.pairs()) + "}"
class EqMixin:
    def __eq__(self, o):
        return self.keys() == o.keys()
    def __lt__(self, o):
        return len(self.keys()) < len(o.keys())
class Rec(JsonMixin, EqMixin):
    def __init__(self, a, b):
        self.a = a
        self.b = b
    def keys(self):
        return ["a", "b"]
    def pairs(self):
        return [("a", self.a), ("b", self.b)]
r = Rec(1, 2)
print(r.dump(), r == Rec(3, 4), r < r, r != Rec(1, 2))
try:
    hash(r)
except TypeError as e:
    print(e)
class Base:
    def __init__(self, **kw):
        self.rest = sorted(kw)
        print("Base", self.rest)
class M1(Base):
    def __init__(self, a=1, **kw):
        print("M1", a)
        super().__init__(**kw)
        self.a = a
class M2(Base):
    def __init__(self, b=2, **kw):
        print("M2", b)
        super().__init__(**kw)
        self.b = b
class M(M1, M2):
    def __init__(self, **kw):
        super().__init__(**kw)
m = M(a=5, b=6, z=0)
print(m.a, m.b, m.rest)
class AppError(Exception):
    pass
class NotFound(AppError, KeyError):
    pass
class Bad(AppError, ValueError):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code
for kind in (NotFound("k"), Bad(3, "bad")):
    for t in (KeyError, ValueError, LookupError, AppError, Exception):
        try:
            raise kind
        except t as e:
            print(t.__name__, "takes", type(e).__name__, e, repr(e), e.args)
        except Exception as e:
            print("not", t.__name__)
class Log:
    def __init__(self, *a):
        print("Log init", a)
        self.log = a
    def __str__(self):
        return "Log str"
class E1(Log, Exception):
    pass
class E2(Exception, Log):
    pass
print(E1("q").log, str(E1("q")), str(E2("q")), hasattr(E2("q"), "log"), repr(E2("q")), E1("q").args)
def bad(k):
    if k == 0:
        class X(A, B):
            pass
    elif k == 1:
        class X(A, A):
            pass
    elif k == 2:
        class X(B, C, A):
            pass
    else:
        class X(C, B):
            pass
    return X
for k in range(4):
    try:
        print(bad(k)().hi())
    except TypeError as e:
        print(str(e).replace("\n", " "))
class Count:
    total = 0
    def __init__(self):
        Count.total += 1
        super().__init__()
class Named:
    def __init__(self):
        self.name = "n"
        super().__init__()
class Both(Count, Named):
    pass
print(Both().name, Count.total, Both.total)
class S1:
    @staticmethod
    def s():
        return "s1"
    @classmethod
    def c(cls):
        return "S1 " + cls.__name__
    @property
    def p(self):
        return "p1"
class S2:
    @classmethod
    def c(cls):
        return "S2 " + cls.__name__
    @property
    def q(self):
        return "q2"
    def __len__(self):
        return 7
    def __iter__(self):
        return iter([1, 2])
class S(S1, S2):
    @classmethod
    def c(cls):
        return "S " + super().c()
print(S.s(), S.c(), S().c(), S().p, S().q, len(S()), list(S()), bool(S()))
class W(A, object):
    pass
print(W().hi())
'''

# An abstract method that a base before it, or behind it, has.
ABSTRACT_OF_SEVERAL = r'''
from abc import ABC, abstractmethod
from functools import total_ordering
class Shape(ABC):
    @abstractmethod
    def area(self): ...
    @abstractmethod
    def name(self): ...
class Impl:
    def area(self):
        return 4
class Named:
    def name(self):
        return "nm"
class Sq(Impl, Named, Shape):
    pass
class Half(Shape, Impl, Named):
    pass
class One(Impl, Shape):
    pass
print(Sq().area(), Sq().name(), isinstance(Sq(), Shape))
for k in (Half, One, Shape):
    try:
        k()
        print("made")
    except TypeError as e:
        print(e)
def local():
    class Animal(ABC):
        @abstractmethod
        def noise(self): ...
        def twice(self):
            return self.noise() * 2
    class Dog(Animal):
        def noise(self):
            return "wuf"
    class Fish(Animal):
        pass
    print(Dog().twice())
    try:
        Fish()
    except TypeError as e:
        print(e)
    @total_ordering
    class V:
        def __init__(self, v):
            self.v = v
        def __eq__(self, o):
            return self.v == o.v
        def __lt__(self, o):
            return self.v < o.v
    print(V(1) <= V(1), V(3) > V(2), max([V(1), V(9), V(4)], key=lambda v: v.v).v, sorted([V(3), V(1)])[0].v)
local()
def other():
    class Animal:
        pass
    class Dog(Animal):
        pass
    return Dog()
print(type(other()).__name__)
'''

# A class of a library's and one of the program.
LIBRARY_AND_MIXIN = r'''
import collections
class Mixin:
    def top(self):
        return self.most_common(1)
class MyC(Mixin, collections.Counter):
    pass
class MyD(collections.OrderedDict, Mixin):
    pass
c = MyC("abca")
print(c.top(), c["a"], len(c), sorted(c), isinstance(c, dict), c == {"a": 2, "b": 1, "c": 1})
d = MyD(a=1)
d["b"] = 2
print(list(d.items()), isinstance(d, Mixin), isinstance(d, collections.OrderedDict))
from collections import namedtuple
Pt = namedtuple("Pt", "x y")
class Mx:
    def norm(self):
        return self.x + self.y
class Q(Pt, Mx):
    pass
class R(Mx, Pt):
    def __repr__(self):
        return "R" + str(self.norm())
q = Q(1, 2)
print(q, q.norm(), tuple(q), R(3, 4), q == (1, 2), q._replace(x=5))
'''

MIXED += [("identity", IDENTITY),
          ("said_only", SAID_ONLY),
          ("data_classes", DATACLASSES),
          ("modules", MODULES),
          ("iterators", ITERATORS),
          ("enumeration", ENUMERATION),
          ("identities", IDENTITIES),
          ("integer_enumeration", INTEGER_ENUMERATION),
          ("files_and_paths", FILES_AND_PATHS),
          ("system_errors", SYSTEM_ERRORS),
          ("big_integers", BIG_INTEGERS),
          ("big_ranges_and_bytes", BIG_RANGES_AND_BYTES),
          ("big_mathematics", BIG_MATHEMATICS),
          ("big_words", BIG_WORDS),
          ("match_statement", MATCH_STATEMENT),
          ("match_classes", MATCH_CLASSES),
          ("environment", ENVIRONMENT),
          ("big_in_collections", BIG_IN_COLLECTIONS),
          ("big_random", BIG_RANDOM),
          ("numbers_parts", NUMBERS_PARTS),
          ("enumerations_beside_modules", ENUMERATIONS_BESIDE_MODULES),
          ("big_in_libraries", BIG_IN_LIBRARIES),
          ("classes_in_functions", CLASSES_IN_FUNCTIONS),
          ("classes_in_blocks", CLASSES_IN_BLOCKS),
          ("several_bases", SEVERAL_BASES),
          ("abstract_of_several", ABSTRACT_OF_SEVERAL)]
PROGRAMS = [("powers", POWERS), ("small_integers", SMALL),
            ("operators", OPERATORS), ("messages", messages()),
            ("operators_inherited", OPERATORS_INHERITED),
            ("operator_answers", OPERATOR_ANSWERS), ("unicode", UNICODE),
            ("bytes", BYTES), ("one_line", ONE_LINE), ("hashed", HASHED),
            ("language", LANGUAGE), ("values", VALUES), ("more", MORE),
            ("fields", FIELDS), ("table", TABLE),
            ("deep_recursion", DEEP), ("module_level", NO_PRINT),
            ("operator_method", OPERATOR_METHOD),
            ("paths_alone", PATHS_ALONE),
            ("big_loops", BIG_LOOPS),
            ("big_literals", BIG_LITERALS),
            ("library_and_mixin", LIBRARY_AND_MIXIN)]

BYTES_SPLITLINES = [
    ("bytes_splitlines", r'''
for b in (b"a\nb\r\nc\rd", b"a\nb\n", b"", b"\n", b"one line", b"\r\n",
          b"a\rb\nc\r\nd\n", b"a\x0bb\x0cc", b"a\x1cb\x1dc\x1ed", b"a\x85b"):
    print(b.splitlines(), b.splitlines(True), b.splitlines(False), b.splitlines(1))
'''),
]

MATH_SUMPROD = [
    ("math_sumprod", r'''
import math
def show(f):
    try: return f()
    except (OverflowError, ValueError, TypeError, ZeroDivisionError) as e: return type(e).__name__ + ": " + str(e)
print(math.sumprod([1, 2, 3], [4, 5, 6]))
print(math.sumprod([], []))
print(math.sumprod([1.5, 2.5], [3, 4]))
print(show(lambda: math.sumprod([1, 2], [3])))
'''),
]

MATH_GAMMA_LGAMMA = [
    ("math_gamma_lgamma", r'''
import math
def show(f):
    try: return f()
    except (OverflowError, ValueError, TypeError, ZeroDivisionError) as e: return type(e).__name__ + ": " + str(e)
for x in [0.0, -0.0, 1.0, 2.0, 3.0, 5.0, 10.0, -1.0, -2.0, -3.0,
          float("inf"), float("-inf"), float("nan")]:
    print("gamma", repr(x), show(lambda x=x: math.gamma(x)))
for x in [0.0, -0.0, 1.0, 2.0, -1.0, -2.0, float("inf"), float("-inf"), float("nan")]:
    print("lgamma", repr(x), show(lambda x=x: math.lgamma(x)))
print(show(lambda: math.gamma(172.0)))
print(show(lambda: math.lgamma(1e308)))
'''),
]

# A list a slice is removed from or put into, a step and all: the typed path
# lowers neither a step nor a removal, so the object words build these, and the
# last of them is of several kinds in one place, which they build first
# (`formal/mixed_kinds.py`). Before they took a slice, the last one was
# refused by them and answered by the first build, which reads a word of one
# kind for another's.
SLICES = [
    ("slice_removed", """\
xs = [1, 2, 3, 4, 5]
del xs[1:3]
print(xs)
del xs[::2]
print(xs)
del xs[-2:]
print(xs)
del xs[10:20]
print(xs)
del xs[3:1]
print(xs)
"""),
    ("slice_replaced", """\
xs = [1, 2, 3, 4]
xs[::2] = [9, 8]
print(xs)
xs[::-1] = [1, 2, 3, 4]
print(xs)
xs[1:3:2] = [7]
print(xs)
xs[::1] = [5, 6, 7, 8]
print(xs)
xs = [1, 2, 3, 4, 5]
xs[4:0:-1] = [9, 8, 7, 6]
print(xs)
xs = [1, 2, 3]
xs[::2] = (9, 8)
print(xs)
xs = [1, 2, 3, 4]
xs[::2] = "ab"
print(xs)
xs = [1, 2, 3]
xs[::2] = iter([9, 8])
print(xs)
"""),
    ("slice_methods", """\
class Box:
    def __init__(self):
        self.xs = [1, 2, 3, 4, 5]
    def __setitem__(self, k, v):
        print("set", k.start, k.stop, k.step)
    def __delitem__(self, k):
        print("del", k.start, k.stop, k.step)
b = Box()
b[1:3] = [9]
del b[::2]
del b[-1:]
class Keep:
    def __init__(self):
        self.keep = []
    def __delitem__(self, k):
        self.keep.append((k.start, k.stop, k.step))
d = Keep()
del d[1:3]
del d[::2]
print(d.keep)
"""),
    ("slice_of_several_kinds", """\
def g(a, b):
    return a + b
print(g(1, 2))
print(g("a", "b"))
xs = [1, 2, 3, 4, 5]
del xs[1:3]
del xs[::2]
xs[::2] = [9]
print(xs, g(1.5, 2.5))
"""),
]

# Each of these stops with the exception CPython raises for it.
SLICE_STOPS = [
    "xs = [1, 2, 3, 4, 5]\nxs[::2] = [9]\nprint(xs)",
    "xs = [1, 2, 3]\nxs[::0] = [1]\nprint(xs)",
    "xs = [1, 2, 3]\nxs[::2] = 5\nprint(xs)",
    "xs = [1, 2, 3]\ndel xs[::0]\nprint(xs)",
    "xs = 'abc'\ndel xs[0:1]\nprint(xs)",
    "xs = (1, 2)\ndel xs[0:1]\nprint(xs)",
    "xs = b'ab'\ndel xs[0:1]\nprint(xs)",
    # Of several kinds in one place, so that the object words build it on both
    # architectures: the typed path of x86_64 lowered `del` of a slice of a
    # range as a list deletion and answered `[1, 2]` instead of stopping;
    # the typed path now refuses a non-list del base.
    "def g(a, b):\n    return a + b\nprint(g(1, 2))\nprint(g(\"a\", \"b\"))\n"
    "xs = range(3)\ndel xs[0:1]\nprint(xs)",
    "xs = {1: 'a'}\ndel xs[1:2]\nprint(xs)",
]

# One statement each, after a first line of output: the exception named last on
# stderr and the exit status are CPython's.
STOPS = [
    "x + 'a'", "xs[5]", "xs['a']", "x[0]", "x.missing", "None + 1", "x()",
    "len(x)", "int('zz')", "x // 0", "2.5 % 0", "xs.index(9)", "xs.remove(9)",
    "[].pop()", "'a' < 1", "[1] < ['a']", "sum(['a'])", "f(1)", "f(1, 2, 3)",
    "f(1, c=2)", "f(1, a=2)", "max([])", "'abc'.index('z')",
    "'%d' % 'a'", "'%d %d' % 1", "'a' * 'b'", "t[0]()", "ord('ab')",
    "{}['a']", "{[1]: 2}", "{1, []}", "set([[1]])", "{}.popitem()",
    "set().pop()", "{1}.remove(2)", "f(1, **{'a': 2})", "f(**{'a': 1})",
    "f(1, **{'zz': 2})", "dict([1])", "{1: 2} < {3: 4}", "{1}[0]",
    "'%(a)s' % 5", "{1} | [2]", "[1].items()", "{1: 2}.add(3)",
    "{1: 2}.pop(3)", "dict(1)", "reversed({1})", "f(1, **[2])",
    "2.0 ** 5000", "0.0 ** -1", "0 ** -2",
    "next(iter([]))", "chr(-1)", "'-'.join([1])", "f'{\'a\':d}'",
]
STOP = """\
def f(a, b):
    return a + b
def g():
    x = 5
    xs = [1, "two"]
    t = (1, 2)
    print("start", xs)
    print(%s)
g()
"""
STATEMENTS = [
    "d = {1: 2}\nfor k in d: d[k + 1] = 3",
    "s = {1, 2}\nfor k in s: s.add(k + 7)", "del {}[1]", "{1}[0] = 2",
    "print('a', 'b', sep=len('c'))", "print('a', end=len('c'))",
    "a, b = [1, 2, 3]", "a, b, c = [1, 2]", "a, b = 5", "(1, 2)[0] = 3",
    "raise ValueError('why ' + str(3))", "raise KeyError", "assert 1 == 2",
    "assert [], 'text'", "del [1][4]", "for i in 5: pass",
    "if [1]:\n    print(late)\n    late = 1",
]

# One statement each after the same line of output, and the whole of the last
# line is CPython's: it has an integer past 64 bits in it, or the name of a class
# of a function.
LAST_LINES = [
    "class E(Exception): pass\nraise E(10 ** 30, 0.1)",
    "raise ValueError(f'{-10 ** 40} is too large')", "{10 ** 30: 1}[10 ** 31]",
    "float(10 ** 400)", "raise KeyError(2 ** 64)",
    "import json\nmatch json.loads('[1, 2]'):\n"
    "    case [a, b]: raise ValueError(a + 2 ** 70, b / 3)",
    "def f():\n    class E(Exception): pass\n    return E\nraise f()('last')",
]
LAST_LINE = """\
def same(x): return x
print(same(1), same(2.5), same("a"), 10 ** 30)
"""

# `before` is not bound yet when the default is evaluated.
TOO_EARLY = """\
def first(x=before()):
    return x
def before():
    return 1
print(sorted([first()]))
"""

# Built by neither, and the reason given is the typed path's own.
BUILT_WITHOUT = {"try"}      # by the typed path, on x86_64
# The same, of a method an operation calls.
METHOD_STOPS = [
    "class A:\n    def __len__(self): return -1\nlen(A())",
    "class A:\n    def __len__(self): return 'a'\nlen(A())",
    "class A:\n    def __bool__(self): return 1\nif A(): print([1])",
    "class A:\n    def __eq__(self, o): return True\n{A(): 1}",
    "class A:\n    def __hash__(self): return 'a'\n{A()}",
    "class A:\n    def __add__(self, o): return NotImplemented\nA() + 1",
    "class A:\n    def __add__(self, o): return 1\n1 + A()",
    "class A:\n    def __lt__(self, o): return 1\nA() <= A()",
    "class A:\n    def __iter__(self): return [1]\nfor x in A(): pass",
    "class A:\n    def __add__(self, o): return 1\nfor x in A(): pass",
    "class A:\n    def __int__(self): return 'a'\nint(A())",
    "class A:\n    def __str__(self): return 1\nstr(A())",
    "class A:\n    def __getitem__(self, i): return [1][i]\nA()[3]",
    "class A:\n    def __len__(self): return 1\nA()[0]",
    "class A:\n    def __len__(self): return 1\nA()()",
    "if NotImplemented: pass",
]

# The exception is CPython's and can be caught; its text is not known to be,
# and a program that asks for it stops and says so.
INEXACT = ["f(1, 2, c=3)", "'%d' % 'a'", "'a'.upper(1)", "'a'.split(5)"]
# CPython closes this generator as soon as the loop drops it.
GENERATOR_LEFT = """\
def g():
    try:
        yield 1
        yield 2
    finally:
        print("cleanup")
for x in g():
    print(x)
    break
print("after")
"""
REFUSED = [
    ("get_attribute", "class A:\n    def __getattr__(self, n):\n"
     "        return 'sum'\nprint(A().b, sorted([2, 1]))\n"),
    ("yield_order", "def g(xs):\n    print(xs.pop() + (yield 1), [2])\n"
     "print(list(g([1, 'a'])))\n"),
    ("class_pattern_in_a_function", "def f(x):\n    class P:\n        a = 1\n"
     "    match x:\n        case P(a=1):\n            return [1, 'a']\n"
     "print(f(1))\n"),
    ("super_of_a_class_in_a_loop", "def f():\n    out = [1, 'a']\n"
     "    for i in out:\n        class K:\n            def __init__(self):\n"
     "                super().__init__()\n        out = [K(), 'a']\n"
     "    return out\nprint(len(f()))\n"),
]


def build(src, out, arch, *more):
    done = subprocess.run([sys.executable, os.path.join(HERE, "fire.py"),
                           "build", "--formal", f"--backend={arch}", *more,
                           "-o", out, src],
                          capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    return done.returncode, done.stdout + done.stderr


def stopped_by(text):
    """The name of the exception it ends with. CPython adds lines of its own
    to some, as after `dict([1])`."""
    names = re.findall(r"^([\w.]+)(?::.*)?$", text, re.M)
    return names[-1] if names else ""


def last_line(text):
    return (text.splitlines() or [""])[-1]


def against_cpython(name, source, d, stops=False, said=stopped_by):
    src = os.path.join(d, name + ".py")
    with open(src, "w") as f:
        f.write(source)
    want = run_captured([sys.executable, src])
    if bool(want.returncode) != stops:
        return f"CPython exits {want.returncode}: {want.stderr[-300:]}"
    for arch in ARCHES:
        here = os.path.join(d, arch)
        os.makedirs(here, exist_ok=True)
        out = os.path.join(here, name)
        rc, text = build(src, out, arch, "--no-prove")
        if rc:
            return f"[{arch}] refused: {text.strip()[-300:]}"
        got = run_captured([out])
        if (got.returncode, got.stdout) != (want.returncode, want.stdout):
            for a, b in zip(got.stdout.splitlines() + ["(end)"],
                            want.stdout.splitlines()):
                if a != b:
                    return f"[{arch}] {a[:300]!r}, CPython {b[:300]!r}"
            return (f"[{arch}] exit {got.returncode}, CPython "
                    f"{want.returncode}: {got.stderr[-300:]}")
        if stops and said(got.stderr) != said(want.stderr):
            return (f"[{arch}] {got.stderr[-200:]!r}, CPython "
                    f"{said(want.stderr)}")
    return ""


def inexact(expr) -> str:
    return ("def f(a, b): return [a, 'b']\nfor text in (False, True):\n"
            f"    try:\n        print({expr})\n    except TypeError as e:\n"
            "        print('caught')\n        if text: print(e)\n")


def stopped_unanswered(name, source, said, why, d):
    """The program prints `said` and then stops, with `why` as the reason."""
    src = os.path.join(d, name + ".py")
    with open(src, "w") as f:
        f.write(source)
    for arch in ARCHES:
        here = os.path.join(d, arch)
        os.makedirs(here, exist_ok=True)
        out = os.path.join(here, name)
        rc, text = build(src, out, arch, "--no-prove")
        if rc:
            return f"[{arch}] refused: {text.strip()[-300:]}"
        got = run_captured([out])
        if got.stdout != said or got.returncode != 1 \
                or why not in got.stderr:
            return f"[{arch}] {got.returncode} {got.stdout!r} {got.stderr!r}"
    return ""


def refused(name, source, d):
    """Refused by the typed path's own words, whether or not it was retried."""
    from formal import python_objects as PO
    if PO.lowered(source) is not None:
        return "the second lowering takes it"
    src = os.path.join(d, name + ".py")
    with open(src, "w") as f:
        f.write(source)
    for arch in ARCHES:
        rc, text = build(src, src + "." + arch, arch, "--no-prove")
        if name not in BUILT_WITHOUT and rc == 0 or "Traceback" in text or not text.strip():
            return f"[{arch}] exit {rc}: {text[-300:]}"
    return ""


def proofs_are_not_claimed(d):
    """With proofs asked for, a program only this lowering builds is refused."""
    src = os.path.join(d, "proved.py")
    with open(src, "w") as f:
        f.write(NO_PRINT)
    for arch in ARCHES:
        rc, text = build(src, src + "." + arch, arch)
        if rc == 0:
            return f"[{arch}] built with proofs: {text[-300:]}"
    return ""


def an_elf_image_names_libm(d):
    """`pow` is in a library of its own on Linux, which an image that calls it
    has to name, and one that does not call it does not."""
    from formal import build as B
    from formal import elf
    for name, source, wanted in (("pw", POWERS, True),
                                 ("plain", "print(1.5 + 2)\n", False)):
        src = os.path.join(d, f"elf_{name}.py")
        with open(src, "w") as f:
            f.write(source)
        B.compile_formal(src, output=src + ".elf", prove=False, check=False,
                         arch="x86_64", fmt="elf")
        with open(src + ".elf", "rb") as f:
            needed = elf.dt_needed_names(f.read())
        if (elf.LIBM in needed) != wanted or elf.DEFAULT_LIBC not in needed:
            return f"{name}: {needed}"
    return ""


def mixed_kinds_go_first(_d):
    """The programs of `MIXED` are not tried in the words that got them wrong,
    unless there are proofs or nothing else compiles them."""
    from formal import build as B
    from formal import python_objects as PO
    for name, source in MIXED:
        if not PO._goes_first(source):
            return f"{name} is one kind"
    for source in ONE_KIND:
        if PO._goes_first(source):
            return f"several kinds: {source}"
    src, seen = os.path.join(_d, "goes_first.py"), []
    with open(src, "w") as f:
        f.write(MIXED[0][1])

    def once(path, output=None, **kw):
        seen.append(path == src)
        if path != src and kw.get("fail"):
            raise B.FormalBuildError("not in these words")
        return {"path": output}
    run = PO.retrying_with_objects(once)
    run(src, "x", prove=False)
    run(src, "x", prove=True)
    run(src, "x", prove=False, fail=True)
    return "" if seen == [False, True, False, True] else f"{seen}"


def only_a_second_try(_d):
    """A build that succeeds is never repeated, and neither is one that has to
    prove; a refusal the lowering cannot answer is raised as it was."""
    from formal import build as B
    from formal import python_objects as PO
    seen = []

    def once(path, output=None, **kw):
        seen.append(path)
        if kw.get("fail"):
            raise B.FormalBuildError("the first refusal")
        return {"path": output}
    run = PO.retrying_with_objects(once)
    run(__file__, "x", prove=False)
    if len(seen) != 1:
        return "a build that succeeded was repeated"
    for kw in ({"prove": True}, {"prove": False, "link_dylibs": ["x"]},
               {"prove": False}):
        try:
            run(__file__, "x", fail=True, **kw)
            return f"no refusal for {kw}"
        except B.FormalBuildError as e:
            if str(e) != "the first refusal":
                return str(e)
    return "" if len(seen) == 4 else f"{len(seen)} builds"


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("cases", nargs="*")
    args = ap.parse_args()
    cases = [(n, lambda d, n=n, s=s: against_cpython(n, s, d))
             for n, s in (PROGRAMS + MIXED + SLICES + BYTES_SPLITLINES
                          + MATH_SUMPROD + MATH_GAMMA_LGAMMA)]
    for i, e in enumerate(STOPS):
        cases.append((f"stop_{i}", lambda d, i=i, e=e: against_cpython(
            f"stop_{i}", STOP % e, d, stops=True)))
    for i, s in enumerate(SLICE_STOPS):
        cases.append((f"slice_stop_{i}", lambda d, i=i, s=s: against_cpython(
            f"slice_stop_{i}", s, d, stops=True)))
    for i, s in enumerate(STATEMENTS):
        body = STOP.replace("print(%s)", s.replace("\n", "\n    "))
        cases.append((f"statement_{i}", lambda d, i=i, b=body:
                      against_cpython(f"statement_{i}", b, d, stops=True)))
    for i, body in enumerate(METHOD_STOPS):
        cases.append((f"method_stop_{i}", lambda d, i=i, b=body:
                      against_cpython(f"method_stop_{i}",
                                      "print([1, 'a'])\n" + b + "\n", d,
                                      stops=True)))
    cases += [(f"last_line_{i}", lambda d, i=i, b=b: against_cpython(
        f"last_line_{i}", LAST_LINE + b + "\n", d, stops=True, said=last_line))
              for i, b in enumerate(LAST_LINES)]
    cases += [(n, lambda d, n=n, b=b: against_cpython(n, b, d, stops=True))
              for n, b in (("exceptions", EXCEPTIONS), ("handlers", HANDLERS),
                           ("generators", GENERATORS), ("named", NAMED),
                           ("generator_steps", GENERATOR_STEPS))]
    cases += [(f"inexact_{i}", lambda d, i=i, s=s: stopped_unanswered(
        f"inexact_{i}", inexact(s), "caught\ncaught\n",
        "is not CPython's on this path", d)) for i, s in enumerate(INEXACT)]
    cases.append(("generator_left", lambda d: stopped_unanswered(
        "generator_left", GENERATOR_LEFT, "1\nafter\n",
        "a generator that is left inside a `try`", d)))
    cases.append(("too_early", lambda d: against_cpython(
        "too_early", TOO_EARLY, d, stops=True)))
    cases += [("refused_" + n, lambda d, n=n, s=s: refused(n, s, d))
              for n, s in REFUSED]
    cases += [(f.__name__, f) for f in (proofs_are_not_claimed,
                                        an_elf_image_names_libm,
                                        mixed_kinds_go_first,
                                        only_a_second_try)]
    if args.cases:
        cases = [c for c in cases if c[0] in args.cases]
    failed = 0
    with tempfile.TemporaryDirectory() as d, ThreadPoolExecutor(4) as pool:
        for (name, _f), why in zip(cases, pool.map(lambda c: c[1](d), cases)):
            failed += bool(why)
            if why or args.verbose:
                print(f"  {'FAIL' if why else 'PASS'}  {name}: {why}")
    print(f"python_objects: PASS={len(cases) - failed} FAIL={failed}")
    return 1 if failed or not cases else 0


if __name__ == "__main__":
    sys.exit(main())
