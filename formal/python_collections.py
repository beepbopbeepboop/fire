"""`collections` for a program in object words.

`SOURCE` is the module as the Python it is, for `formal/python_modules.py`. The
dicts of it hold a dict and a named tuple holds a tuple, in the attribute
`HELD`; the class variable `BASE` says which, and the runtime takes the one for
the other where only the built-in will do (`P_held`, `formal/object_modules.py`).

`expanded` writes each `namedtuple` of a program out as the class it makes."""

import ast
import keyword

HELD, BASE = "_held_of_collections", "_base_of_collections"

SOURCE = '''
class _Dict:
    BASE = dict
    def __len__(self):
        return len(self.HELD)
    def __contains__(self, key):
        return key in self.HELD
    def __iter__(self):
        return iter(self.HELD)
    def __reversed__(self):
        return reversed(self.HELD)
    def __getitem__(self, key):
        return self.HELD[key]
    def __setitem__(self, key, value):
        self.HELD[key] = value
    def __delitem__(self, key):
        del self.HELD[key]
    def __eq__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        return self.HELD == dict(other)
    def __or__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        out = self.copy()
        out.update(other)
        return out
    def __ror__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        out = self.copy()
        out.clear()
        out.update(other)
        out.update(self)
        return out
    def __ior__(self, other):
        self.update(other)
        return self
    def keys(self):
        return self.HELD.keys()
    def values(self):
        return self.HELD.values()
    def items(self):
        return self.HELD.items()
    def get(self, key, default=None, /):
        return self.HELD.get(key, default)
    def pop(self, key, /, *default):
        return self.HELD.pop(key, *default)
    def popitem(self):
        return self.HELD.popitem()
    def setdefault(self, key, default=None, /):
        return self.HELD.setdefault(key, default)
    def clear(self):
        self.HELD.clear()
    def update(self, *args, **kwds):
        self.HELD.update(*args, **kwds)
class defaultdict(_Dict):
    def __init__(self, default_factory=None, /, *args, **kwargs):
        if default_factory is not None and not callable(default_factory):
            raise TypeError("first argument must be callable or None")
        self.default_factory = default_factory
        self.HELD = dict(*args, **kwargs)
    def __getitem__(self, key):
        if key in self.HELD:
            return self.HELD[key]
        if self.default_factory is None:
            raise KeyError(key)
        self.HELD[key] = value = self.default_factory()
        return value
    def copy(self):
        return self.__class__(self.default_factory, self.HELD)
    def __repr__(self):
        return f"{self.__class__.__name__}({self.default_factory!r}, {self.HELD!r})"
class OrderedDict(_Dict):
    def __init__(self, *args, **kwds):
        self.HELD = dict(*args, **kwds)
    @classmethod
    def fromkeys(cls, iterable, value=None):
        self = cls()
        for key in iterable:
            self.HELD[key] = value
        return self
    def move_to_end(self, key, last=True):
        value = self.HELD.pop(key)
        if last:
            self.HELD[key] = value
            return
        items = list(self.HELD.items())
        self.HELD.clear()
        self.HELD[key] = value
        self.HELD.update(items)
    def popitem(self, last=True):
        if not self.HELD:
            raise KeyError("dictionary is empty")
        key = next(reversed(self.HELD)) if last else next(iter(self.HELD))
        return key, self.HELD.pop(key)
    def keys(self):
        return odict_keys(self.HELD.keys())
    def values(self):
        return odict_values(self.HELD.values())
    def items(self):
        return odict_items(self.HELD.items())
    def copy(self):
        return self.__class__(self.HELD)
    def __eq__(self, other):
        if not isinstance(other, dict):
            return NotImplemented
        if isinstance(other, OrderedDict) and list(self.HELD) != list(other):
            return False
        return self.HELD == dict(other)
    def __repr__(self):
        if not self.HELD:
            return self.__class__.__name__ + "()"
        return f"{self.__class__.__name__}({self.HELD!r})"
class _View:
    def __init__(self, held):
        self.held = held
    def __len__(self):
        return len(self.held)
    def __iter__(self):
        return iter(self.held)
    def __reversed__(self):
        return reversed(self.held)
    def __contains__(self, x):
        return x in self.held
    def __repr__(self):
        return f"{self.__class__.__name__}({list(self.held)!r})"
class _SetView(_View):
    def __eq__(self, other):
        return self.held == _viewed(other)
    def __and__(self, other):
        return self.held & _viewed(other)
    def __rand__(self, other):
        return other & self.held
    def __or__(self, other):
        return self.held | _viewed(other)
    def __ror__(self, other):
        return other | self.held
    def __sub__(self, other):
        return self.held - _viewed(other)
    def __rsub__(self, other):
        return other - self.held
    def __xor__(self, other):
        return self.held ^ _viewed(other)
    def __rxor__(self, other):
        return other ^ self.held
class odict_keys(_SetView):
    pass
class odict_values(_View):
    pass
class odict_items(_SetView):
    pass
def _viewed(x):
    return x.held if isinstance(x, _View) else x
def _count_of(item):
    return item[1]
class Counter(_Dict):
    def __init__(self, iterable=None, /, **kwds):
        self.HELD = {}
        self.update(iterable, **kwds)
    def __getitem__(self, key):
        return self.HELD.get(key, 0)
    def __delitem__(self, key):
        if key in self.HELD:
            del self.HELD[key]
    def total(self):
        return sum(self.HELD.values())
    def most_common(self, n=None):
        ordered = sorted(self.HELD.items(), key=_count_of, reverse=True)
        return ordered if n is None else ordered[:max(n, 0)]
    def elements(self):
        for elem, count in self.HELD.items():
            for i in range(count):
                yield elem
    @classmethod
    def fromkeys(cls, iterable, v=None):
        raise NotImplementedError("Counter.fromkeys() is undefined.  Use Counter(iterable) instead.")
    def update(self, iterable=None, /, **kwds):
        held = self.HELD
        if isinstance(iterable, dict):
            if held:
                for elem, count in iterable.items():
                    held[elem] = count + held.get(elem, 0)
            else:
                held.update(iterable)
        elif iterable is not None:
            for elem in iterable:
                held[elem] = held.get(elem, 0) + 1
        if kwds:
            self.update(kwds)
    def subtract(self, iterable=None, /, **kwds):
        held = self.HELD
        if isinstance(iterable, dict):
            for elem, count in iterable.items():
                held[elem] = held.get(elem, 0) - count
        elif iterable is not None:
            for elem in iterable:
                held[elem] = held.get(elem, 0) - 1
        if kwds:
            self.subtract(kwds)
    def copy(self):
        return self.__class__(self)
    def __repr__(self):
        if not self.HELD:
            return self.__class__.__name__ + "()"
        try:
            d = dict(self.most_common())
        except TypeError:
            d = self.HELD
        return f"{self.__class__.__name__}({d!r})"
    def _all(self, other, holds):
        return all([holds(self[e], other[e]) for c in (self, other) for e in c.HELD])
    def __eq__(self, other):
        if not isinstance(other, Counter):
            return self.HELD == dict(other) if isinstance(other, dict) else NotImplemented
        return self._all(other, lambda a, b: a == b)
    def __le__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._all(other, lambda a, b: a <= b)
    def __lt__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self <= other and self != other
    def __ge__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._all(other, lambda a, b: a >= b)
    def __gt__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self >= other and self != other
    def _with(self, other, count_of):
        result = Counter()
        for elem in self.HELD:
            count = count_of(self[elem], other[elem])
            if count > 0:
                result.HELD[elem] = count
        for elem in other.HELD:
            if elem not in self.HELD:
                count = count_of(0, other[elem])
                if count > 0:
                    result.HELD[elem] = count
        return result
    def __add__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._with(other, lambda a, b: a + b)
    def __sub__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._with(other, lambda a, b: a - b)
    def __or__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._with(other, lambda a, b: b if a < b else a)
    def __and__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._with(other, lambda a, b: a if a < b else b)
    def __xor__(self, other):
        if not isinstance(other, Counter):
            return NotImplemented
        return self._with(other, lambda a, b: abs(a - b))
    def __pos__(self):
        return self._with(Counter(), lambda a, b: a)
    def __neg__(self):
        return self._with(Counter(), lambda a, b: 0 - a)
    def _positive(self):
        for elem in [e for e, count in self.HELD.items() if not count > 0]:
            del self.HELD[elem]
        return self
    def __iadd__(self, other):
        for elem, count in other.items():
            self[elem] += count
        return self._positive()
    def __isub__(self, other):
        for elem, count in other.items():
            self[elem] -= count
        return self._positive()
    def __ior__(self, other):
        for elem, count in other.items():
            if count > self[elem]:
                self[elem] = count
        return self._positive()
    def __iand__(self, other):
        for elem, count in self.items():
            if other[elem] < count:
                self[elem] = other[elem]
        return self._positive()
    def __ixor__(self, other):
        for elem, count in other.items():
            self[elem] = abs(self[elem] - count)
        return self._positive()
class deque:
    def __init__(self, iterable=(), maxlen=None):
        if maxlen is not None:
            if not isinstance(maxlen, int):
                raise TypeError("an integer is required")
            if maxlen < 0:
                raise ValueError("maxlen must be non-negative")
        self.HELD = []
        self._first = 0
        self._changes = 0
        self._limit = maxlen
        self.extend(iterable)
    @property
    def maxlen(self):
        return self._limit
    def __len__(self):
        return len(self.HELD) - self._first
    def append(self, x):
        self._changes += 1
        self.HELD.append(x)
        if self._limit is not None and len(self) > self._limit:
            self._drop()
    def _drop(self):
        held, first = self.HELD, self._first
        x = held[first]
        held[first] = None
        self._first = first + 1
        if first > 16 and first * 2 > len(held):
            self.HELD = held[first + 1:]
            self._first = 0
        return x
    def appendleft(self, x):
        if self._limit == 0:
            return
        self._changes += 1
        if not self._first:
            room = len(self.HELD) + 8
            self.HELD = [None] * room + self.HELD
            self._first = room
        self._first -= 1
        self.HELD[self._first] = x
        if self._limit is not None and len(self) > self._limit:
            self.HELD.pop()
    def pop(self):
        if len(self.HELD) == self._first:
            raise IndexError("pop from an empty deque")
        self._changes += 1
        return self.HELD.pop()
    def popleft(self):
        if len(self.HELD) == self._first:
            raise IndexError("pop from an empty deque")
        self._changes += 1
        return self._drop()
    def extend(self, iterable):
        for x in list(iterable) if iterable is self else iterable:
            self.append(x)
    def extendleft(self, iterable):
        for x in list(iterable) if iterable is self else iterable:
            self.appendleft(x)
    def _list(self):
        return self.HELD[self._first:]
    def _become(self, items):
        self._changes += 1
        self.HELD = items
        self._first = 0
    def clear(self):
        self._become([])
    def copy(self):
        return self.__class__(self._list(), self._limit)
    def rotate(self, n=1):
        items = self._list()
        if len(items) > 1:
            n = n % len(items)
            self._become(items[len(items) - n:] + items[:len(items) - n])
    def reverse(self):
        self._become(self._list()[::-1])
    def count(self, x):
        return self._list().count(x)
    def index(self, x, start=0, *stop):
        try:
            return self._list().index(x, start, *stop)
        except ValueError:
            raise ValueError("deque.index(x): x not in deque") from None
    def insert(self, i, x):
        if self._limit is not None and len(self) >= self._limit:
            raise IndexError("deque already at its maximum size")
        items = self._list()
        items.insert(i, x)
        self._become(items)
    def remove(self, x):
        items = self._list()
        if x not in items:
            raise ValueError("deque.remove(x): x not in deque")
        items.remove(x)
        self._become(items)
    def _at(self, i):
        if not isinstance(i, int):
            raise TypeError(f"sequence index must be integer, not {type(i).__name__!r}")
        n = len(self)
        if i < 0:
            i += n
        if i < 0 or i >= n:
            raise IndexError("deque index out of range")
        return self._first + i
    def __getitem__(self, i):
        return self.HELD[self._at(i)]
    def __setitem__(self, i, x):
        self.HELD[self._at(i)] = x
    def __delitem__(self, i):
        i = self._at(i)
        self._changes += 1
        del self.HELD[i]
    def __contains__(self, x):
        return x in self._list()
    def __iter__(self):
        changes, i = self._changes, 0
        while i < len(self):
            yield self.HELD[self._first + i]
            if changes != self._changes:
                raise RuntimeError("deque mutated during iteration")
            i += 1
    def __reversed__(self):
        changes, i = self._changes, len(self) - 1
        while i >= 0:
            yield self.HELD[self._first + i]
            if changes != self._changes:
                raise RuntimeError("deque mutated during iteration")
            i -= 1
    def __eq__(self, other):
        if not isinstance(other, deque):
            return NotImplemented
        return self._list() == other._list()
    def __lt__(self, other):
        if not isinstance(other, deque):
            return NotImplemented
        return self._list() < other._list()
    def __le__(self, other):
        if not isinstance(other, deque):
            return NotImplemented
        return self._list() <= other._list()
    def __gt__(self, other):
        if not isinstance(other, deque):
            return NotImplemented
        return self._list() > other._list()
    def __ge__(self, other):
        if not isinstance(other, deque):
            return NotImplemented
        return self._list() >= other._list()
    def __add__(self, other):
        if not isinstance(other, deque):
            raise TypeError(f'can only concatenate deque (not "{type(other).__name__}") to deque')
        out = self.copy()
        out.extend(other)
        return out
    def __iadd__(self, other):
        self.extend(other)
        return self
    def __mul__(self, n):
        return self.__class__(self._list() * n, self._limit)
    def __rmul__(self, n):
        return self * n
    def __imul__(self, n):
        self._become((self * n)._list())
        return self
    def __repr__(self):
        limit = "" if self._limit is None else f", maxlen={self._limit}"
        return f"{self.__class__.__name__}({self._list()!r}{limit})"
'''.replace("HELD", HELD).replace("BASE", BASE)

_TUPLE = '''
class NAME:
    BASE = tuple
    _fields = FIELDS
    _field_defaults = {DEFAULTS}
    def __init__(self, PARAMETERS):
        self.HELD = (VALUES)
    @classmethod
    def _make(cls, iterable):
        values = tuple(iterable)
        if len(values) != COUNT:
            raise TypeError(f"Expected COUNT arguments, got {len(values)}")
        return cls(*values)
    def _replace(self, **kwds):
        values = [kwds.pop(name, value) for name, value in zip(FIELDS, self.HELD)]
        if kwds:
            raise TypeError(f"Got unexpected field names: {list(kwds)!r}")
        made = self.__class__
        return made(*values)
    def _asdict(self):
        return dict(zip(FIELDS, self.HELD))
    def __repr__(self):
        return self.__class__.__name__ + f"(SHOWN)"
    def __len__(self):
        return COUNT
    def __iter__(self):
        return iter(self.HELD)
    def __reversed__(self):
        return reversed(self.HELD)
    def __getitem__(self, i):
        return self.HELD[i]
    def __contains__(self, x):
        return x in self.HELD
    def __hash__(self):
        return hash(self.HELD)
    def __add__(self, other):
        return self.HELD + (tuple(other) if isinstance(other, tuple) else other)
    def __radd__(self, other):
        return tuple(other) + self.HELD if isinstance(other, tuple) else NotImplemented
    def __mul__(self, n):
        return self.HELD * n
    def __rmul__(self, n):
        return self.HELD * n
    def count(self, x):
        return self.HELD.count(x)
    def index(self, x, *more):
        return self.HELD.index(x, *more)
'''.replace("HELD", HELD).replace("BASE", BASE) + "".join(f'''
    def __{name}__(self, other):
        return self.{HELD} {op} tuple(other) if isinstance(other, tuple) else NotImplemented
''' for name, op in (("eq", "=="), ("lt", "<"), ("le", "<="), ("gt", ">"),
                     ("ge", ">=")))


class Unknown(Exception):
    """A named tuple whose fields the source does not say."""


def _class(name, fields, defaults) -> list:
    """The class of a tuple with these fields; `{field: default expression}`."""
    if not all(f.isidentifier() and not keyword.iskeyword(f)
               and not f.startswith("_") for f in fields) \
            or len(set(fields)) != len(fields) \
            or set(fields) & {"count", "index", "self"} \
            or list(defaults) != fields[len(fields) - len(defaults):]:
        raise Unknown
    text = _TUPLE.replace("NAME", name, 1)
    for old, new in (
            ("FIELDS", repr(tuple(fields))), ("COUNT", str(len(fields))),
            ("DEFAULTS", ", ".join(f"{f!r}: {ast.unparse(v)}"
                                   for f, v in defaults.items())),
            ("PARAMETERS", ", ".join(
                f + (f"={ast.unparse(defaults[f])}" if f in defaults else "")
                for f in fields)),
            ("VALUES", "".join(f + ", " for f in fields)),
            ("SHOWN", ", ".join(f"{f}={{self.{HELD}[{i}]!r}}"
                                for i, f in enumerate(fields)))):
        text = text.replace(old, new)
    return ast.parse(text + "".join(
        f"    @property\n    def {f}(self):\n        return self.{HELD}[{i}]\n"
        for i, f in enumerate(fields))).body


class _Names:
    """What the program calls `namedtuple` and `typing.NamedTuple`."""

    def __init__(self, tree):
        self.modules, self.names = {}, {}
        for s in ast.walk(tree):
            if isinstance(s, ast.Import):
                self.modules.update({a.asname or a.name: a.name
                                     for a in s.names})
            elif isinstance(s, ast.ImportFrom) and not s.level:
                self.names.update({a.asname or a.name: (s.module, a.name)
                                   for a in s.names})

    def is_made(self, node, module, name) -> bool:
        if isinstance(node, ast.Attribute):
            return node.attr == name and self.modules.get(
                getattr(node.value, "id", None)) == module
        return isinstance(node, ast.Name) \
            and self.names.get(node.id) == (module, name)

    def fields(self, node):
        """`(type name, fields, defaults)` of a call of `namedtuple`, None for
        another expression."""
        if not isinstance(node, ast.Call) or not self.is_made(
                node.func, "collections", "namedtuple"):
            return None
        kwargs = {k.arg: k.value for k in node.keywords}
        given = dict(zip(("typename", "field_names"), node.args))
        given.update(kwargs)
        defaults = given.pop("defaults", None)
        if len(node.args) > 2 or set(given) != {"typename", "field_names"}:
            raise Unknown
        try:
            name, fields = (ast.literal_eval(given[k])
                            for k in ("typename", "field_names"))
        except ValueError:
            raise Unknown from None
        if isinstance(fields, str):
            fields = fields.replace(",", " ").split()
        fields = list(fields)
        if defaults is None:
            return name, fields, {}
        if not isinstance(defaults, (ast.List, ast.Tuple)) or any(
                not isinstance(v, ast.Constant) for v in defaults.elts) \
                or len(defaults.elts) > len(fields):
            raise Unknown
        return name, fields, dict(zip(
            fields[len(fields) - len(defaults.elts):], defaults.elts))


def expanded(source) -> str:
    """`source` with each named tuple written out; the same text if it has
    none. `Unknown` for one that cannot be."""
    if "namedtuple" not in source and "NamedTuple" not in source:
        return source
    tree = ast.parse(source)
    names, out = _Names(tree), []
    for s in tree.body:
        if isinstance(s, ast.Assign) and len(s.targets) == 1 \
                and isinstance(s.targets[0], ast.Name):
            made = names.fields(s.value)
            if made is not None:
                if made[0] != s.targets[0].id:
                    raise Unknown
                out += _class(*made)
                continue
        if isinstance(s, ast.ClassDef) and len(s.bases) == 1:
            made = names.fields(s.bases[0])
            if made is not None:
                base = f"_{s.name}_fields"
                out += _class(base, *made[1:])
                s.bases = [ast.Name(base, ast.Load())]
            elif names.is_made(s.bases[0], "typing", "NamedTuple"):
                fields = [f for f in s.body if isinstance(f, ast.AnnAssign)]
                if s.decorator_list or s.keywords:
                    raise Unknown
                cls, = _class(s.name, [f.target.id for f in fields],
                              {f.target.id: f.value for f in fields if f.value})
                rest = [f for f in s.body if f not in fields]
                own = {f.name for f in rest if isinstance(f, ast.FunctionDef)}
                if own & {"__init__", "__new__"}:
                    raise Unknown
                cls.body = [f for f in cls.body
                            if getattr(f, "name", None) not in own] + rest
                s = cls
        out.append(s)
    tree.body = out
    for s in out:                       # nothing else of either is known
        if isinstance(s, ast.ImportFrom):
            s.names = [a for a in s.names if (s.module, a.name) not in (
                ("collections", "namedtuple"), ("typing", "NamedTuple"))]
    tree.body = [s for s in out if getattr(s, "names", True)]
    if any(names.is_made(n, *of) for n in ast.walk(tree) for of in (
            ("collections", "namedtuple"), ("typing", "NamedTuple"))):
        raise Unknown
    comments = "".join(line + "\n" for line in source.splitlines()
                       if line.startswith("#: "))
    return comments + ast.unparse(tree) + "\n"
