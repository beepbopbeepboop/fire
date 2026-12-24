"""`heapq`, `bisect`, `time`, `json`, `re`, `abc` and the rest of `functools`
and `collections` in a program in object words (`formal/python_library.py`,
`python_json.py`, `python_re.py`, `python_classes.py`).

The texts of the modules are run by CPython first, next to the modules they
stand for, on thousands of random arguments: what they return, raise and do to
a list, and the comparisons they make. Then programs are built for both
architectures and compared with CPython: what they print, how they end and the
last line of their error text."""

import bisect
import heapq
import json
import os
import random
import re
import sys
import tempfile
import warnings

from formal import python_json, python_library, python_modules, python_re
from test_formal_object_libraries import built, ended

PROGRAMS = {
    "a_property_with_a_setter": {
        "p.py": r'''class T:
    def __init__(self, c):
        self._c = c
    @property
    def c(self):
        return self._c
    @c.setter
    def c(self, v):
        if v < 0:
            raise ValueError("neg")
        self._c = v
    @c.deleter
    def c(self):
        self._c = None
t = T(3)
t.c = 5
t.c += 2
print(t.c, [t, 1][1])
try:
    t.c = -1
except ValueError as e:
    print(e)
del t.c
print(t.c)
''',
    },
    "abstract_classes": {
        "p.py": r'''from abc import ABC, abstractmethod
import abc
from collections.abc import Iterator
class Shape(ABC):
    kind = "shape"
    def __init__(self, name):
        self.name = name
    @abstractmethod
    def area(self) -> float:
        """The area."""
    @property
    @abstractmethod
    def sides(self):
        ...
    def show(self):
        return f"{self.name}: {self.area():.2f} {self.sides}"
class Square(Shape):
    def __init__(self, a):
        super().__init__("square")
        self.a = a
    def area(self):
        return self.a * self.a
    @property
    def sides(self):
        return 4
class Half(Shape):
    sides = 2
class Meta(metaclass=abc.ABCMeta):
    @abc.abstractmethod
    def one(self):
        return 1
class Two(Meta):
    def one(self):
        return super().one() + 1
class Plain:
    @abstractmethod
    def f(self):
        return "plain"
print(Square(3).show(), isinstance(Square(1), Shape), issubclass(Square, Shape))
for c in (Shape, Half, Meta, Two, Plain, lambda x: Half("x")):
    try:
        o = c("x") if c is Shape or c is Half else c() if c is Meta or c is Two or c is Plain else c(1)
        print(type(o).__name__, o.one() if isinstance(o, Two) else o.f())
    except TypeError as e:
        print(type(e).__name__, e)
def gen(n) -> Iterator[int]:
    yield from range(n)
print(list(gen(3)), Shape.kind)
try:
    Meta(1)
except TypeError as e:
    print(e)
Half("q")
''',
    },
    "orders_and_cached_properties": {
        "p.py": r'''import functools
from functools import total_ordering, cached_property
@total_ordering
class V:
    def __init__(self, *n):
        self.n = n
    def __eq__(self, o):
        if not isinstance(o, V):
            return NotImplemented
        return self.n == o.n
    def __lt__(self, o):
        if not isinstance(o, V):
            return NotImplemented
        return self.n < o.n
    def __repr__(self):
        return "V" + ".".join(map(str, self.n))
@functools.total_ordering
class W:
    def __init__(self, n): self.n = n
    def __eq__(self, o): return self.n == o.n
    def __ge__(self, o): return self.n >= o.n
class G(V):
    def __gt__(self, o): return "gt"
class L:
    def __le__(self, o): return True
@total_ordering
class M(L):
    pass
vs = [V(1, 2), V(1), V(3), V(1, 2, 0)]
print(sorted(vs), max(vs), min(vs))
for a in vs:
    for b in vs:
        print(a < b, a <= b, a > b, a >= b, a == b, end=" ")
print()
for a in (1, 2, 3):
    print(W(a) < W(2), W(a) <= W(2), W(a) > W(2), W(a) >= W(2))
print(G(1) > G(2), G(1) >= G(2), G(1) < G(2))
m = M()
print(m < m, m <= m, m > m, m >= m)
class C:
    count = 0
    def __init__(self, r): self.r = r
    @cached_property
    def area(self):
        C.count += 1
        print("computing")
        return self.r ** 2
    @functools.cached_property
    def bad(self):
        raise ValueError("no")
class D(C):
    @cached_property
    def area(self):
        return super().area + 1
c = C(4)
print(c.area, c.area, C.count)
c.area = 9
print(c.area)
del c.area
print(c.area, hasattr(c, "area"), getattr(c, "area", 0))
try:
    c.bad
except ValueError as e:
    print(e)
d = D(2)
print(d.area, d.area, C(3).area)
try:
    del C(1).area
except AttributeError as e:
    print(e)
try:
    V(1) >= 3
except TypeError as e:
    print(e)
V(1) > "a"
''',
    },
    "named_tuples_with_computed_fields": {
        "p.py": r'''from collections import namedtuple
import collections
FIELDS = ["name", "dept", "salary"]
Emp = namedtuple("Employee", FIELDS)
AXES = "xyz"
P = collections.namedtuple("P", list(AXES))
Q = namedtuple("Q", [f"c{i}" for i in range(3)], defaults=(None,) * 3)
R = namedtuple("R", " ".join(FIELDS[i] for i in (0, 2)), rename=True)
S = namedtuple("S", "a def a _b c", rename=True)
T = namedtuple("T", FIELDS + ["extra"], defaults=[[]])
class U(namedtuple("Base", FIELDS + ["u"])):
    def show(self):
        return self.name * 2
e = Emp("ann", "ops", 10)
print(e, Emp.__name__, e.salary, len(FIELDS))
for f in FIELDS:
    print(f, getattr(e, "name"))
print(P(1, 2, 3), Q(), Q(1), R("n", 2), S(1, 2, 3, 4, 5), S._fields)
t = T(1, 2, 3)
t.extra.append(5)
print(T(1, 2, 3), T._field_defaults, U("k", 1, 2, 3).show(), U("k", 1, 2, 3))
print(e._replace(salary=3), e._asdict(), e == ("ann", "ops", 10))
Emp("a")
''',
    },
    "heaps_and_bisection": {
        "p.py": r'''import heapq
from heapq import heappush, heappop, merge
import bisect
from bisect import insort
h = []
for x in [5, 3, 8, 1, 9, 2]:
    heappush(h, x)
print(h, heappop(h), h)
heapq.heapify(h)
print(heapq.heappushpop(h, 0), heapq.heapreplace(h, 7), h)
g = {"a": [("b", 1), ("c", 4)], "b": [("c", 2), ("d", 5)], "c": [("d", 1)], "d": []}
def dijkstra(g, s):
    dist = {s: 0}
    pq = [(0, s)]
    while pq:
        d, u = heappop(pq)
        if d > dist.get(u, float("inf")):
            continue
        for v, w in g[u]:
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return dist
print(dijkstra(g, "a"))
print(heapq.nlargest(2, [3, 1, 4, 1, 5]), heapq.nsmallest(2, ["bb", "a", "ccc"], key=len))
print(list(merge([1, 4], [2, 3], (0, 9))), list(merge([4, 1], [3, 2], reverse=True)))
xs = [1, 3, 5]
insort(xs, 4)
print(xs, bisect.bisect_left(xs, 3), bisect.bisect(xs, 3), bisect.bisect_right([(1, "a"), (2, "b")], 1, key=lambda t: t[0]))
print("FDCBA"[bisect.bisect([60, 70, 80, 90], 77)])
for f in (lambda: heappop([]), lambda: heappush([1], "a"), lambda: heappush((1,), 2), lambda: bisect.bisect([1], 2, -1), lambda: bisect.bisect([1], "a")):
    try:
        f()
    except Exception as e:
        print(type(e).__name__, e)
m = []
heapq.heappush_max(m, 3); heapq.heappush_max(m, 5)
print(heapq.heappop_max(m), m)
heappop([])
''',
    },
    "chain_maps": {
        "p.py": r'''from collections import ChainMap, Counter, defaultdict, OrderedDict
import collections
base = {"color": "red", "user": "guest"}
c = ChainMap({}, base)
print(c, c["color"], len(c), "user" in c, list(c), c.get("zz"), c.get("zz", 3), bool(c), bool(ChainMap()))
c["user"] = "ann"
d = c.new_child({"color": "blue"})
print(d, d["color"], d.parents, d.maps[1], base)
print(dict(d), sorted(d.items()), list(d.keys()), list(d.values()))
print(d.keys(), d.values(), d.items())
for k in d:
    print(k, d[k])
def f(**kw):
    return kw
print(f(**d), {**d, "x": 1}, d == dict(d), d == c, isinstance(d, dict))
d.update(z=9)
print(d.pop("z"), d.setdefault("color", 1), d.setdefault("q", 2), d)
print(ChainMap({"ab": 1}) | {"c": 2}, {"c": 2} | ChainMap({"ab": 1}))
e = c.copy()
e["k"] = 1
print(e, c, ChainMap(defaultdict(int), base)["nope"])
class Deep(ChainMap):
    def __setitem__(self, key, value):
        for m in self.maps:
            if key in m:
                m[key] = value
                return
        self.maps[0][key] = value
    def __missing__(self, key):
        return "none"
p = Deep({"a": 1}, {"b": 2})
p["b"] = 5
print(p, p["zz"], p.maps)
class Own:
    def keys(self):
        return ["ab", "cd"]
    def __getitem__(self, k):
        return k * 2
print(dict(Own()), f(**Own()))
for g in (lambda: c["none"], lambda: c.pop("none"), lambda: ChainMap().popitem()):
    try:
        g()
    except KeyError as x:
        print(x, x.args)
del c["none"]
''',
    },
    "clocks": {
        "p.py": r'''import time
from time import perf_counter, sleep
a = perf_counter()
sleep(0.05)
b = perf_counter()
print(0.05 <= b - a < 5, type(a), type(time.time_ns()), 1.6e9 < time.time() < 1e10)
print(time.time_ns() // 10 ** 9 - int(time.time()) in (0, 1, -1), time.monotonic() >= b, time.process_time() < 100)
print(f"{0 * (time.time() - a):.1f}", time.monotonic_ns() > 0)
def timed(fn):
    def run(*args):
        t = time.perf_counter()
        r = fn(*args)
        d = time.perf_counter() - t
        print(fn.__name__, d >= 0)
        return r
    return run
@timed
def work(n):
    return sum(i * i for i in range(n))
print(work(1000))
for x in (-1, "a", float("nan"), 1e30):
    try:
        time.sleep(x)
    except Exception as e:
        print(type(e).__name__, e)
''',
    },
    "json": {
        "p.py": r'''import json
from json import JSONDecodeError
from collections import OrderedDict, Counter, namedtuple
data = {"name": "Ann \u00e9", "n": [1, 2.5, None, True, False, -3], "in": {"a": [], "b": {}}, 1: 2, "t": (1, "x\ty")}
s = json.dumps(data)
print(s)
print(json.dumps(data, indent=2))
print(json.dumps(data, indent=2, ensure_ascii=False, separators=(",", ": ")))
print(json.dumps({"b": 1, "a": [3]}, sort_keys=True, separators=(",", ":")))
back = json.loads(s)
print(back, back["n"][1] + 1, type(back["n"][0]))
print(json.loads(' {"x": "a\\u00e9\\ud83d\\ude00\\n", "y": [1e3, -0, -0.5E-2]} '))
P = namedtuple("P", "x y")
print(json.dumps([P(1, 2), Counter("aab"), OrderedDict(z=1)]))
class C:
    def __init__(self, v):
        self.v = v
print(json.dumps([C(3), {1, 2} and 4], default=lambda o: {"v": o.v}))
print(json.loads("[1, 2.5]", parse_float=str, parse_int=lambda t: t + "!"))
print(json.loads('{"a": {"b": 1}}', object_hook=lambda d: sorted(d.items())), json.loads('{"a": 1, "a": 2}', object_pairs_hook=list))
print(json.loads(b'{"k": "v"}'), json.loads("NaN"), json.loads('"plain"'))
for t in ("", "{", "[1,]", '{"a" 1}', '{"a":1,}', "[1 2]", '"abc', "nul", "1 2", '["a\nb"]', "{'a': 1}"):
    try:
        print(json.loads(t))
    except json.JSONDecodeError as e:
        print(e, e.msg, e.pos, e.lineno, e.colno)
for v in ({1, 2}, {(1, 2): 3}, C, [C(1)]):
    try:
        json.dumps(v)
    except TypeError as e:
        print(e)
try:
    json.loads("[")
except ValueError as e:
    print(type(e), type(e).__name__, isinstance(e, JSONDecodeError))
c = []
c.append(c)
try:
    json.dumps(c)
except ValueError as e:
    print(e)
json.loads('{"a": tru}')
''',
    },
    "regular_expressions": {
        "p.py": r'''import re
text = "The year 1999 and 2024; call 555-1234 or 555-9876."
print(re.findall(r"\d{4}", text), re.search(r"(\d+)-(\d+)", text).groups())
m = re.match(r"(?P<first>\w+) (?P<second>\w+)", text)
print(m, m.group("first"), m["second"], m.groupdict(), m.span(2), m.start(), m.end("second"), m.lastgroup)
print(re.sub(r"(\d+)-(\d+)", r"\2-\1", text))
print(re.sub(r"\b[a-z]", lambda m: m.group().upper(), "hello big world"))
print(re.split(r"[,;\s]+", "a, b;c  d"), re.split(r"(-)", "1-2-3", maxsplit=1))
pat = re.compile(r"""
    (?P<num>\d+(?:\.\d*)?)   # number
  | (?P<name>[A-Za-z_]\w*)
  | (?P<op>[-+*/()=])
  | (?P<skip>\s+)
""", re.VERBOSE)
def tokens(s):
    for m in pat.finditer(s):
        if m.lastgroup != "skip":
            yield m.lastgroup, m.group()
print(list(tokens("x1 = 3.14 * (y + 42)")))
pos = 0
s = "ab12cd"
word = re.compile("[a-z]+|[0-9]+")
while pos < len(s):
    m = word.match(s, pos)
    print(m.group(), m.pos, end=";")
    pos = m.end()
print()
print(re.compile("a+", re.I | re.M), re.I, re.I | re.S, re.compile("A", re.I).findall("aAb"), pat.groups, sorted(pat.groupindex.items()))
if re.fullmatch(r"[\w.]+@[\w.]+\.\w+", "me.you@site.org"):
    print("mail")
print(re.match("x", "abc"), bool(re.search("c$", "abc")), re.subn("a", "b", "banana", count=2), re.escape("a.b*c"))
print(re.findall(r"(\w)(\w)?", "abc de"), re.findall("(?i)B", "abB"), re.findall(r"^\w+", "ab\ncd", re.MULTILINE), re.findall(r"a.c", "a\nc", flags=re.DOTALL))
print(re.sub("(a)(b)?", r"[\1\2]", "abaa"), re.match(r"(a)|b", "b").groups("none"), re.sub(r"\s+", " ", "  many   spaces ").strip())
print(re.search(r"<(\w+)>.*?</\1>", "x <b>bold</b> <i>it</i>").group(), re.findall(r"(?<=\$)\d+", "$5 and $17"), re.findall(r"\b(?!no)\w+", "yes no maybe"))
print(re.findall(r"\w+", "caf\u00e9 \u00fcber"), re.search("\u00e9", "caf\u00e9").span())
for p in ("(", "a**", "[a", "*a", "(?P<1>a)", "a{3,1}", "\\q", ")"):
    try:
        re.compile(p)
    except re.error as e:
        print(e, e.pos, type(e).__name__)
try:
    m.group(5)
except IndexError as e:
    print(e)
try:
    re.match("a", None)
except TypeError as e:
    print(e)
print(re.compile("a") is re.compile("a"), re.compile("a") == re.compile("a"))
def f(m: re.Match) -> str:
    return m.expand(r"\g<1>!")
print(f(re.match("(a)", "abc")))
re.compile("(ab")
''',
    },
    "modules_of_its_own": {
        "p.py": r'''import json
import shapes
from shapes import Shape, Circle, Version, Item
from store import Store, NAMES, parse
import re as regex
s = Store()
s.put(3, "c"); s.put(1, "a"); s.put(2, "b")
print(s.pop(), s.pop(), len(s))
print(Circle(2).area(), Version(1, 2) < Version(1, 3), Version(2, 0) >= Version(1, 9), Item("x", 2, 3))
try:
    Shape()
except TypeError as e:
    print(e)
print(parse("a=1;b=22"), regex.sub("a+", "-", "baab"), NAMES)
print(json.dumps(parse("k=v")), shapes.Item._fields)
c = Circle(3)
print(c.big, c.big)
c.r = 1
print(c.area())
try:
    s.load("{bad")
except ValueError as e:
    print(type(e).__name__, e)
try:
    s.load("[1")
except json.JSONDecodeError as e:
    print("json", e.pos)
Shape()
''',
        "shapes.py": r'''from abc import ABC, abstractmethod
from collections import namedtuple
from functools import total_ordering, cached_property
FIELDS = ("name", "count")
Item = namedtuple("Item", FIELDS + ("price",))
class Shape(ABC):
    @abstractmethod
    def area(self):
        ...
class Circle(Shape):
    def __init__(self, r):
        self._r = r
    @property
    def r(self):
        return self._r
    @r.setter
    def r(self, value):
        self._r = value
    def area(self):
        return round(3.14159 * self.r ** 2, 2)
    @cached_property
    def big(self):
        print("asked")
        return self.r > 2
@total_ordering
class Version:
    def __init__(self, a, b):
        self.key = (a, b)
    def __eq__(self, other):
        return self.key == other.key
    def __lt__(self, other):
        return self.key < other.key
''',
        "store.py": r'''import heapq, bisect, json, re
from time import perf_counter
NAMES = sorted(["b", "a"])
bisect.insort(NAMES, "ab")
_PAIR = re.compile(r"(\w+)=(\w+)")
class Store:
    def __init__(self):
        self.heap = []
        self.t = perf_counter()
    def put(self, k, v):
        heapq.heappush(self.heap, (k, v))
    def pop(self):
        return heapq.heappop(self.heap)[1]
    def __len__(self):
        return len(self.heap)
    def load(self, text):
        return json.loads(text)
def parse(text):
    return {m[1]: m[2] for m in _PAIR.finditer(text)}
''',
    },
}
#: What stops the program by name when it runs, with the end of the message.
STOPPED = {
    "a pattern of bytes": "import re\nre.compile(b'a')\n",
    "a condition on the group it is in":
        "import re\nre.compile('((?(1)a|b))')\n",
    "json.dumps with an encoder class":
        "import json\nclass E:\n    pass\njson.dumps([1], cls=E)\n",
}


class Stop(Exception):
    pass


def _stop(why):
    raise Stop(why)


def text_of(source, **given):
    """The names a module's text defines, run by CPython."""
    names = dict(given)
    head = [s for s in source.split("\n") if "= _Missing()" not in s]
    exec("\n".join(head), names)
    names["_none"] = object()
    return names


def said(function):
    try:
        return repr(function())
    except Stop:
        return None
    except RecursionError:
        return "too deep"
    except Exception as e:
        return f"{type(e).__name__}: {e} " + repr([
            getattr(e, a, None) for a in ("msg", "pos", "lineno", "colno")])


class Ordered:
    """A number that keeps what it was compared with."""
    log: list = []

    def __init__(self, key, name):
        self.key, self.name = key, name

    def __lt__(self, other):
        Ordered.log.append((self.key, self.name, other.key, other.name))
        return self.key < other.key

    def __repr__(self):
        return f"{self.key}{self.name}"


def _called(function, args):
    Ordered.log = []
    args = [list(a) if isinstance(a, list) else a for a in args]
    return said(lambda: function(*args)), repr(args), Ordered.log


def orders(pick):
    """`(what, wrong)` of `heapq` and `bisect`."""
    heaps = text_of(python_library.HEAPQ)
    places = text_of(python_library.BISECT)
    for _ in range(3000):
        some = [Ordered(pick.randrange(8), i) for i in range(pick.randrange(12))]
        x = Ordered(pick.randrange(8), 99)
        for end in ("", "_max"):
            heap = list(some)
            getattr(heapq, "heapify" + end)(heap)
            for name, args in (("heapify", [some]), ("heappop", [heap]),
                               ("heappush", [heap, x]),
                               ("heappushpop", [heap, x]),
                               ("heapreplace", [heap, x])):
                yield (name + end, args), _called(
                    getattr(heapq, name + end), args), _called(
                        heaps[name + end], args)
        line = sorted(some, key=lambda o: o.key)
        for name in ("bisect", "bisect_left", "bisect_right", "insort",
                     "insort_left", "insort_right"):
            args = [line, x] + pick.choice(
                [[], [1], [0, 3], [2, -1], [-1], [0, None]])
            yield (name, args), _called(getattr(bisect, name), args), \
                _called(places[name], args)
        rows = [sorted((pick.randrange(9), i, k) for k in range(
            pick.randrange(4))) for i in range(pick.randrange(4))]
        for more in ({}, {"key": lambda t: t[0]},
                     {"key": lambda t: -t[0], "reverse": True}):
            yield ("merge", rows, more), list(heapq.merge(*rows, **more)), \
                list(heaps["merge"](*rows, **more))
        n, few = pick.randrange(-2, 9), [
            (pick.randrange(5), k) for k in range(pick.randrange(7))]
        for name in ("nlargest", "nsmallest"):
            yield (name, n, few), getattr(heapq, name)(
                n, few, key=lambda t: t[0]), heaps[name](
                    n, few, key=lambda t: t[0])


JSON = ["{", "}", "[", "]", ",", ":", '"a"', '"b"', "1", "-", "0", ".5", "e3",
        "E-2", "null", "true", "fals", "NaN", "-Infinity", " ", "\n", '"',
        "\\", "\\u", "00e9", "\\ud83d", "\\ude00", "\\ud83dx", "\\n", "\\q",
        "\t", "\u00e9", "12", '"k":']


def _value(pick, depth=0):
    kind = pick.randrange(11 if depth < 4 else 7)
    if kind < 7:
        return [pick.randrange(-99, 99), pick.uniform(-1e6, 1e6), None,
                pick.random() < .5, "".join(pick.choice(
                    'ab"\\\n\t\u00e9\x7f\x01\U0001f600/ ') for _ in range(
                        pick.randrange(6))),
                pick.choice([1e16, 1e-7, float("inf"), -0.0, 1e300]),
                {1} if pick.random() < .05 else 3][kind]
    inside = [_value(pick, depth + 1) for _ in range(pick.randrange(4))]
    if kind < 9:
        return inside if kind == 7 else tuple(inside)
    keys = "abcde" if kind == 9 else ["a", "\u00e9", 1, 2, 1.5, None, True,
                                      (1,) if pick.random() < .1 else "z"]
    return {pick.choice(keys): v for v in inside}


def texts(pick):
    """The same of `json`."""
    own = text_of(python_json.SOURCE, _stop=_stop)
    options = {"indent": (0, 2, "\t", 1), "separators": (
        (",", ":"), ("; ", " = ")), "sort_keys": (0, 1),
        "ensure_ascii": (0, 1), "allow_nan": (1, 0), "skipkeys": (0, 1),
        "default": (repr, lambda o: [1, {}], lambda o: o)}
    for _ in range(8000):
        value = _value(pick)
        given = {k: pick.choice(v) for k, v in options.items()
                 if pick.random() < .3}
        yield ("dumps", value, given), said(
            lambda: json.dumps(value, **given)), said(
                lambda: own["dumps"](value, **given))
        text = "".join(pick.choice(JSON) for _ in range(pick.randrange(1, 9)))
        if pick.random() < .4:
            text = said(lambda: json.dumps(value))[1:-1]
            at = pick.randrange(len(text) + 1)
            text = text[:at] + pick.choice(JSON) + text[at + pick.randrange(3):]
        yield ("loads", text), said(lambda: json.loads(text)), said(
            lambda: own["loads"](text))


class _Patterns:
    """Random regular expressions."""

    def __init__(self, pick):
        self.pick = pick

    def one(self, depth=0) -> str:
        return "|".join(self.items(depth) for _ in range(
            self.pick.choice([1, 1, 1, 2, 3])))

    def items(self, depth) -> str:
        pick, out = self.pick, ""
        for _ in range(pick.choice([0, 1, 1, 2, 2, 3])):
            out += self.item(depth)
            if pick.random() < .35:
                out += pick.choice(["*", "+", "?", "{2}", "{1,2}", "{,2}",
                                    "{1,}", "{0}", "{2,3}"]) \
                    + pick.choice(["", "", "", "?", "+"])
        return out

    def item(self, depth) -> str:
        pick = self.pick
        kind = pick.randrange(24)
        if kind < 8 or depth > 3:
            return pick.choice("abc")
        if kind < 13:
            return pick.choice([
                ["."], [r"\d", r"\w", r"\s", r"\W", r"\D", r"\S"],
                ["[ab]", "[^a]", "[a-c]", r"[\d_-]", r"[^\w ]", "[]a]", "[a-]",
                 r"[\x61-b]"],
                ["^", "$", r"\b", r"\B", r"\A", r"\Z", r"\z"],
                [r"\1", r"\2", "(?P=n)", "(?P=m)"]][kind - 8])
        opened = pick.choice(["("] * 6 + [
            "(?:", "(?P<n>", "(?P<m>", "(?=", "(?!", "(?<=", "(?<!", "(?>",
            "(?i:", "(?s:", "(?m-i:", "(?a:", "(?x: ", "(?(1)"])
        return opened + self.one(depth + 1) + ")"

    def spoiled(self, text) -> str:
        at = self.pick.randrange(len(text) + 1)
        return text[:at] + self.pick.choice([
            "(", ")", "[", "]", "{", "}", "*", "?", "\\", "|", "(?", "(?P<",
            "(?P<a", "x{2,1}", "{3", "(?i)", "\\8", "\\q", "\\x4", "\\u12",
            "\\400", "\\07", "-", "(?#", "\n", "#", " ", "(?P>", "(?<",
            "(?z)", "(?i-i:", "(?-a:", "(?au)", "\\141", "(?(", "(?(0)"]
        ) + text[at + self.pick.randrange(2):]


def _shown(m):
    return m and (m.span(), m.groups(), m.groupdict(), m.lastindex,
                  m.lastgroup, m.pos, m.endpos, repr(m),
                  [m.span(i) for i in range(m.re.groups + 1)])


def patterns(pick):
    """The same of `re`."""
    own = text_of(python_re.SOURCE, _stop=_stop)
    made = _Patterns(pick)
    for _ in range(12000):
        p = made.one()
        if pick.random() < .2:
            p = made.spoiled(p)
        s = "".join(pick.choice("aabbcAB1_ \n") for _ in range(
            pick.randrange(9)))
        flags = pick.choice([0, 0, 0, 2, 8, 16, 64, 256, 258, 10])
        want = said(lambda: re.compile(p, flags))
        yield (p, flags), want, said(lambda: own["compile"](p, flags))
        if not want.startswith("re.compile") or said(
                lambda: own["compile"](p, flags)) is None:
            continue
        theirs, ours = re.compile(p, flags), own["compile"](p, flags)
        at, end = pick.choice([0, 0, 1, 3]), pick.choice([99, 99, 4])
        template = pick.choice(["x", "<\\g<0>>", "\\1-", "\\g<n>", "[\\2]",
                                "\\\\n\\n", "\\q", "\\g<9>", "\\101", "\\g<"])
        n = pick.randrange(4)
        for ask in (lambda c: _shown(c.match(s, at, end)),
                    lambda c: _shown(c.search(s, at, end)),
                    lambda c: _shown(c.fullmatch(s)), lambda c: c.findall(s),
                    lambda c: [_shown(m) for m in c.finditer(s)],
                    lambda c: c.split(s, n), lambda c: c.subn(template, s, n),
                    lambda c: (c.flags, c.groups, c.groupindex, c.pattern)):
            yield (p, flags, s, template, n), said(lambda: ask(theirs)), \
                said(lambda: ask(ours))


def shadowed() -> list:
    """The variables of functions of a module that have a name of the module:
    `python_modules._statement` would take one for the other."""
    import ast
    out = []
    for module, text in python_modules.SOURCES.items():
        names = {*python_modules._defined(module),
                 *python_modules.NATIVE.get(module, ())}
        for f in ast.walk(ast.parse(text)):
            if isinstance(f, ast.FunctionDef):
                own = {a.arg for a in ast.walk(f) if isinstance(a, ast.arg)}
                out += [f"{module}.{f.name}: {n.id}" for n in ast.walk(f)
                        if isinstance(n, ast.Name) and n.id in names - own
                        and isinstance(n.ctx, ast.Store)]
    return out


def main():
    count, failed = 0, []

    def check(name, wrong):
        nonlocal count
        count += 1
        print(f"{'FAIL' if wrong else 'PASS'}: {name}"
              + (f": {wrong}" if wrong else ""), flush=True)
        if wrong:
            failed.append(name)

    warnings.simplefilter("ignore")
    check("no variable has the name of a function", ", ".join(shadowed()))
    for cases in (orders, texts, patterns):
        asked, stopped, wrong = 0, 0, []
        for what, want, got in cases(random.Random(5)):
            asked += 1
            stopped += got is None
            if got is not None and got != want:
                wrong.append(f"{what}: {got}, want {want}")
        check(f"the text of {cases.__name__}, {asked} cases",
              " // ".join(wrong[:3]) if wrong or stopped * 20 > asked else None)
    for name, files in PROGRAMS.items():
        with tempfile.TemporaryDirectory() as folder:
            for file, text in files.items():
                with open(os.path.join(folder, file), "w") as f:
                    f.write(text)
            want = ended([sys.executable, "p.py"], folder)
            for arch in ("arm64", "x86_64"):
                image, why = built(folder, arch)
                got = ended([image], folder) if image else why[-600:]
                check(f"{name} {arch}",
                      None if got == want else f"{got}, want {want}")
    for name, text in STOPPED.items():
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "p.py"), "w") as f:
                f.write(text)
            image, why = built(folder, "arm64")
            got = ended([image], folder) if image else (0, "", [why[-600:]])
            check(f"{name} stops", None if got[0] == 1 and got[2] == [
                f"{name} is not lowered on this path"] else got)
    print(f"\n{count - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
