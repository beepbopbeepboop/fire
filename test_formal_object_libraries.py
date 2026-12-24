"""Programs that import `collections`, `math`, `random`, `itertools`, `string`
or `functools`, built for both architectures and compared with CPython: what
they print, how they end and the last line of their error text."""

import os
import subprocess
import sys
import tempfile

PROGRAMS = {
    "a_field_that_is_not_set": {
        "p.py": r'''from collections import namedtuple
import typing
P=namedtuple("P","x y"); p=P(1,2)
class Q(typing.NamedTuple):
    a:int
    b:int=3
def t(f):
    try: f()
    except Exception as e: print(type(e).__name__, e)
def s1(): p.x=3
def s2(): p.z=3
def s3(): del p.x
def s4(): Q(1).a=3
def s5(): Q(1).z=3
def s6(): p[0]=1
def s7(): del p.z
def s8(): p.count=1
def s9(): p._fields=1
def sa(): p.z
def sb(): del p[0]
def sc(): p.x+=1
class R(P): pass
r=R(1,2)
def sd(): r.x=3
def se(): r.z=3; print(r.z)
for f in (s1,s2,s3,s4,s5,s6,s7,s8,s9,sa,sb,sc,sd,se): t(f)
''',
    },
    "a_property_that_is_not_set": {
        "p.py": r'''class A:
    @property
    def x(self): return 1
    def m(self): pass
class B(A): pass
def t(f):
    try: f()
    except Exception as e: print(type(e).__name__, e)
def s1(): A().x=1
def s2(): B().x=1
def s3(): del A().x
def s4(): del A().z
def s5(): del A.z
def s6(): del A().m
def sf(): raise ValueError
def sg():
    try: sf()
    except ValueError as e: e.z=1; print(e.z)
def sh(): t.z=1; print(t.z)
def sj(): setattr(A(),"x",1)
def sk(): A().x+=1
for f in (s1,s2,s3,s4,s5,s6,sg,sh,sj,sk): t(f)
''',
    },
    "what_errors_say": {
        "p.py": r'''from collections import deque, defaultdict, Counter, OrderedDict, namedtuple
import math
import functools

P = namedtuple("P", "x y")


def s(f):
    try:
        print(repr(f()))
    except Exception as e:
        print(type(e).__name__, e)


class A:
    def __init__(self):
        self.q = deque()


for f in (lambda: deque() + 1, lambda: deque() < 3, lambda: deque() - 1, lambda: defaultdict(int) + 1, lambda: Counter() + 1, lambda: OrderedDict() - 1, lambda: P(1, 2) + 1, lambda: P(1, 2) - 1, lambda: P(1, 2) < 3, lambda: len(deque([1])) + len(P(1, 2)), lambda: deque().foo, lambda: "a" + deque(), lambda: math.floor("x"), lambda: deque()(), lambda: sum(deque([1, 2])), lambda: sorted(deque([2, 1])), lambda: max(P(1, 2)), lambda: [1] + deque(), lambda: Counter("aab") == {"a": 2, "b": 1}, lambda: Counter("aab") != {"a": 2}, lambda: isinstance(deque(), list), lambda: isinstance(P(1, 2), (list, tuple)), lambda: isinstance({}, OrderedDict), lambda: bool(deque()), lambda: "%s" % deque([1]), lambda: "%s-%s" % P(1, 2), lambda: str(OrderedDict(a=[1])), lambda: [*deque("ab")], lambda: list(zip(deque("ab"), P(1, 2))), lambda: functools.reduce(lambda a, b: a + b, deque([1, 2]))):
    s(f)
a, b = A(), A()
a.q.append(1)
print(len(b.q), a.q, deque(maxlen=2), deque("abc", 2))
d = defaultdict(set)
d["x"].add(1)
print(d, dict(d) == {"x": {1}}, d == {"x": {1}}, list(d), [k for k in d], {k: len(v) for k, v in d.items()})
del d["x"]
print(d, not d, d.default_factory)
print({1: "a"} | OrderedDict({2: "b"}), sum(Counter(a=2, b=3).values()), [c for c, _ in Counter("zzyx").most_common()])
raise KeyError(P(1, 2))
''',
    },
    "containers_of_collections": {
        "p.py": r'''from collections import Counter, defaultdict, OrderedDict, deque


def s(f):
    try:
        print(repr(f()))
    except Exception as e:
        print(type(e).__name__, e)


d = deque([1, 2, 3], maxlen=3)
d.append(4)
d.appendleft(0)
print(d, len(d), list(d), list(reversed(d)), d[0], d[-1], d.maxlen)
q = deque(range(40))
for i in range(35):
    q.popleft()
    q.append(i)
print(q)
for i in range(20):
    q.appendleft(i)
    q.pop()
q.rotate(3)
print(q)
q.rotate(-5)
print(q)
q.reverse()
print(q, q.count(2), q.index(3))
q.insert(2, 'x')
q.insert(-1, 'y')
q.remove('x')
print(q, q == q.copy(), q + deque([1]), deque([1, 2]) * 2, deque([1, 2]) < deque([1, 3]))
q *= 2
q += [9]
del q[2]
q[1] = 'z'
print(q, 'z' in q, 'w' in q)
d = deque([1, 2, 3], maxlen=3)
for f in (lambda: deque().pop(), lambda: deque().popleft(), lambda: d[9], lambda: d.remove(9), lambda: d.index(9), lambda: d.insert(1, 5), lambda: deque([1], -1), lambda: deque([1], "a"), lambda: d + [1], lambda: d == [1, 2, 3], lambda: d["a"], lambda: defaultdict(3), lambda: defaultdict(int)["x"], lambda: defaultdict()["x"], lambda: OrderedDict(a=1).items(), lambda: OrderedDict(a=1).move_to_end("z"), lambda: OrderedDict().popitem(), lambda: OrderedDict(a=1).values(), lambda: 5 in Counter(), lambda: Counter.fromkeys([1]), lambda: type(d), lambda: Counter, lambda: d.__class__.__name__, lambda: defaultdict(int, a=1) | {'b': 2}, lambda: {'b': 2} | defaultdict(int, a=1)):
    s(f)


def f():
    q = deque([1, 2])
    for x in q:
        q.append(1)


s(f)
c = Counter("abracadabra")
e = Counter(a=1, b=5, z=-2)
print(c, e, c + e, c - e, c | e, c & e, +e, -e, c == e, c <= e, c >= e, c < c, Counter(a=1) == Counter(a=1, b=0), c.most_common(2), list(c.elements()), c.total(), c['q'], 'q' in c)
c.subtract("aab")
c.update({'q': 4})
c.update(b=3)
del c['nope']
print(c)
c += e
print(c)
c -= e
print(c)
c |= e
print(c)
c &= e
print(c)
print(Counter({1: 'a', 2: 3}), Counter(), Counter([1, 1.0, True]))
o = OrderedDict([('a', 1), ('b', 2), ('c', 3)])
o.move_to_end('a')
o.move_to_end('c', last=False)
print(o, o.popitem(), o.popitem(last=False), OrderedDict.fromkeys('xyx', 0), OrderedDict(a=1, b=2) == OrderedDict(b=2, a=1), OrderedDict(), list(o.keys()))
dd = defaultdict(list)
dd['a'].append(1)
dd['b']
print(dd, dd.get('zz'), dd.copy(), dd.pop('zz', 5), sorted(dd.items()))
''',
    },
    "counters_and_default_dicts": {
        "p.py": r'''import collections
import copy
from collections import Counter, defaultdict, OrderedDict

words = "the cat and the dog and the bird".split()
c = collections.Counter(words)
print(c.most_common(), isinstance(c, dict), isinstance(c, Counter), issubclass(Counter, dict), type(c) is dict)
print(dict(c), {**c, "x": 1}, c == {"the": 3, "cat": 1, "and": 2, "dog": 1, "bird": 1}, {"a": 1} == Counter(a=1), {"a": 1} == OrderedDict(a=1))


def kw(**k):
    return sorted(k.items())


print(kw(**c), "%(the)s %(and)d" % c, len(c), bool(Counter()), sum(c.values()), max(c, key=c.get), sorted(c, key=lambda w: (-c[w], w)))
g = defaultdict(list)
for w in words:
    g[len(w)].append(w)
print(g, g[3], sorted(g), dict(g))
n = defaultdict(int)
for w in words:
    n[w] += 1
print(sorted(n.items(), key=lambda kv: (-kv[1], kv[0])))
t = defaultdict(lambda: defaultdict(int))
t["a"]["b"] += 2
print(t["a"]["b"], len(t), "z" in t, t.get("z"))
for k, v in g.items():
    print(k, len(v), end=";")
print()
a = copy.copy(g)
a[3].append("shared")
a[9] = []
b = copy.deepcopy(g)
b[3].append("own")
print(len(a), len(g), g[3][-1], b[3][-1])


class Bag(Counter):
    def top(self):
        return self.most_common(1)[0][0]


bag = Bag("mississippi")
print(bag.top(), bag, isinstance(bag, dict), bag + bag, bag.copy())
s = {"b": 1}
s.update(c)
print(s, sorted(c), list(c.items())[0], c.pop("cat"), c.setdefault("new", 7), c)
try:
    c.pop("zzz")
except KeyError as e:
    print("KeyError", e)
try:
    defaultdict(None)["k"]
except KeyError as e:
    print("KeyError", e)
c.clear()
print(c, not c)
''',
    },
    "named_tuples": {
        "p.py": r'''from collections import namedtuple
import collections as co
from typing import NamedTuple

P = namedtuple("P", "x y", defaults=[3])
Q = co.namedtuple("Q", ["a", "b"])
p = P(1)


class V(namedtuple("V", "x, y")):
    def norm(self):
        return self.x * self.x + self.y * self.y

    def __add__(self, o):
        return V(self.x + o.x, self.y + o.y)


class Emp(NamedTuple):
    name: str
    age: int = 30

    def old(self):
        return self.age > 40


def s(f):
    try:
        print(repr(f()))
    except Exception as e:
        print(type(e).__name__, e)


def none():
    return P()


for f in (lambda: p, lambda: p._asdict(), lambda: p._replace(x=4), lambda: p._replace(z=4), lambda: P._fields, lambda: P._field_defaults, lambda: P._make([1, 2]), lambda: P._make([1]), none, lambda: P(1, 2, 3), lambda: p + (1,), lambda: (1,) + p, lambda: p * 2, lambda: p[5], lambda: p.z, lambda: P, lambda: p == (1, 3), lambda: (1, 3) == p, lambda: p < (1, 4), lambda: p[0:1], lambda: p.count(1), lambda: p.index(3), lambda: "%s %s" % p, lambda: P.__name__, lambda: type(p).__name__, lambda: P(1, y=[2]), lambda: P(x="a")):
    s(f)
x, y = p
print(x, y, *p, len(p), list(p), tuple(p), isinstance(p, tuple), 3 in p, {p: 1}[(1, 3)], {(1, 3): 5}[p], hash(p) == hash((1, 3)))
v = V(3, 4) + V(1, 1)
print(v, v.norm(), V(1, 2) == (1, 2), sorted([Q(2, 1), Q(1, 5), Q(1, 2)]), max(Q(1, 2), Q(0, 9), key=lambda q: q.b))
print(Emp("Al"), Emp("Bo", 50).old(), Emp("Cy").age, Emp._fields, Emp(age=1, name="D"))
for i, (a, b) in enumerate([Q(1, 2), Q(3, 4)]):
    print(i, a, b)
print(f"{p} {p.x:>4} {p!r}", str(p), {"k": p}, p != (1, 3), p is p)
P(1, 2, 3, 4)
''',
    },
    "a_named_tuple_of_a_library": {
        "lib.py": r'''from collections import defaultdict, namedtuple

Edge = namedtuple("Edge", "a b w")


def graph(edges):
    g = defaultdict(list)
    for e in edges:
        g[e.a].append(e)
    return g
''',
        "p.py": r'''from collections import deque
import lib
from lib import Edge

g = lib.graph([Edge("a", "b", 1), Edge("b", "c", 2), Edge("a", "c", 9)])
q = deque(["a"])
seen = {"a"}
while q:
    n = q.popleft()
    print(n, end=" ")
    for e in g[n]:
        if e.b not in seen:
            seen.add(e.b)
            q.append(e.b)
print(g, lib.Edge, Edge.__module__)
''',
    },
    "a_cache_and_a_queue": {
        "p.py": r'''from collections import deque, OrderedDict


class LRU:
    def __init__(self, n):
        self.n = n
        self.d = OrderedDict()

    def get(self, k):
        if k not in self.d:
            return -1
        self.d.move_to_end(k)
        return self.d[k]

    def put(self, k, v):
        self.d[k] = v
        self.d.move_to_end(k)
        if len(self.d) > self.n:
            self.d.popitem(last=False)


c = LRU(3)
for i in range(30):
    c.put(i % 5, i)
    c.get(i % 3)
print(c.d)
q = deque()
t = 0
for i in range(200000):
    q.append(i)
    if len(q) > 100:
        t += q.popleft()
print(t, len(q))
''',
    },
    "numbers_of_math": {
        "p.py": r'''import math
import math as m
from math import hypot, inf


def s(f, *a):
    try:
        print(repr(f(*a)), end=" ")
    except Exception as e:
        print(type(e).__name__, e, end=" ")


V = [0.0, -0.0, 1.5, -2.25, 1e308, 5e-324, 3, True, 1e16, 123456.789, inf, -inf, 2.0 ** -1030]
for x in V:
    for f in (m.modf, m.frexp, m.signbit, m.ulp, m.erf, m.erfc, m.exp2, m.sqrt, m.log):
        s(f, x)
    s(m.ldexp, x, 3)
    s(m.ldexp, x, -1070)
    print()
    for y in V:
        for f in (m.hypot, m.nextafter, m.remainder, m.fmax, m.fmin, m.fmod, m.pow, m.copysign):
            s(f, x, y)
    print()
print(m.fsum([.1] * 10), m.fsum([1e100, 1.0, -1e100]), m.fsum([]), m.dist((1, 2), (4, 6)), m.dist([1.1, 2.2, 3.3], [0, 0, 0]), hypot(), hypot(3), hypot(1.1, 2.2, 3.3, 4.4), m.fma(2, 3, 4))
s(m.fsum, [inf, -inf])
s(m.fsum, [1e308, 1e308])
s(m.fsum, "a")
s(m.dist, [1], [1, 2])
s(m.fma, 1e308, 10, 0)
s(m.ldexp, 1.0, 5000)
s(m.sqrt, -1)
s(m.sqrt, "x")
print(math.nan, math.gcd(12, 18), math.isqrt(99), math.comb(10, 3), math.pi)
f = math.sqrt
print(f(2.0), list(map(math.floor, [1.5, -1.5])), sorted([3, -4, 1], key=math.fabs))
''',
    },
    "random_numbers_from_a_seed": {
        "p.py": r'''import random
from random import Random, choice

for s in (0, 1, 42, -7, 2 ** 40 + 3):
    random.seed(s)
    print(random.random(), random.randint(1, 6), [random.randrange(100) for i in range(8)], random.uniform(1, 2))
    xs = list(range(12))
    random.shuffle(xs)
    print(xs, random.sample(xs, 4), random.sample(range(1000), 5), random.choices("abc", k=4), random.choices([1, 2, 3], weights=[1, 0, 5], k=6), choice("xyz"))
    print(random.gauss(0, 1), random.gauss(0, 1), random.normalvariate(), random.expovariate(3), random.triangular(1, 9, 2), random.getrandbits(40))
r = Random(5)
q = Random(5)
print([r.random() for i in range(3)] == [q.random() for i in range(3)], r.randint(1, 10), r.randrange(10, 0, -3))
t = 0.0
for i in range(100000):
    t += r.random()
print(t)
for f in (lambda: r.choice([]), lambda: r.randint(3, 1), lambda: r.randrange(0), lambda: r.sample([1], 2), lambda: r.sample({1, 2}, 1), lambda: r.randrange(1, 9, 0)):
    try:
        print(f())
    except Exception as e:
        print(type(e).__name__, e)
''',
    },
    "iterators_and_strings": {
        "p.py": r'''import itertools
import string
from itertools import chain, tee, batched, count, islice
from functools import reduce, partial

print(list(chain.from_iterable([[1], [2, 3]])), list(itertools.chain.from_iterable("ab")), list(chain([1], "a")), list(batched("abcde", 2)))
a, b = tee([1, 2, 3])
print(next(a), next(a), list(b), list(a), list(islice(count(3, 2), 4)))
print(string.capwords("hello big  world"), string.ascii_lowercase[:3], string.digits)
print(reduce(lambda x, y: x * y, range(1, 6)), partial(pow, 2)(5))
try:
    list(batched("abc", 2, strict=True))
except ValueError as e:
    print(e)
for k, g in itertools.groupby("aabbb"):
    print(k, len(list(g)), end=" ")
print(list(itertools.zip_longest([1, 2], "a", fillvalue="-")), len(list(itertools.permutations(range(4)))))
''',
    },
}

#: What is not lowered is refused when the program is built.
REFUSED = {
    "random_numbers_without_a_seed":
        "import random\n\nprint(random.choices('abc', k=2))\n",
    "a_named_tuple_with_fields_of_a_run":
        "from collections import namedtuple\n\ndef fields():\n"
        "    return ['a', 'b']\nP = namedtuple('P', fields())\n"
        "print(P(1, 2))\n",
}


def ended(command, folder):
    r = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    return r.returncode, r.stdout, r.stderr.splitlines()[-1:]


def built(folder, arch):
    """The image of `p.py` in `folder`, or None and what the build said."""
    image = os.path.join(folder, arch)
    r = subprocess.run(
        [sys.executable, "fire.py", "build", "--formal", "--no-prove",
         f"--backend={arch}", "-o", image, os.path.join(folder, "p.py")],
        capture_output=True, text=True)
    return (image if r.returncode == 0 else None), r.stdout + r.stderr


def main():
    count, failed = 0, []

    def check(name, wrong):
        print(f"{'FAIL' if wrong else 'PASS'}: {name}"
              + (f": {wrong}" if wrong else ""), flush=True)
        if wrong:
            failed.append(name)

    for name, files in {**PROGRAMS, **REFUSED}.items():
        files = files if isinstance(files, dict) else {"p.py": files}
        with tempfile.TemporaryDirectory() as folder:
            for file, text in files.items():
                with open(os.path.join(folder, file), "w") as f:
                    f.write(text)
            for arch in ("arm64", "x86_64"):
                count += 1
                image, said = built(folder, arch)
                if name in REFUSED:
                    check(f"{name} is refused {arch}",
                          "it was built" if image else None)
                    continue
                if image is None:
                    check(f"{name} {arch}", said[-600:])
                    continue
                want = ended([sys.executable, "p.py"], folder)
                got = ended([image], folder)
                check(f"{name} {arch}",
                      None if got == want else f"{got}, want {want}")
    print(f"\n{count - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
