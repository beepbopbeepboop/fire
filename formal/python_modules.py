"""Modules of Python's library a program of `formal/python_objects.py` can
import, as the Python they are.

`SOURCES` is the text of each; `inlined` puts what a program uses of them in
front of it, each name spelled `module.name`, which no name of a program is. A
name that starts with `_` and is not defined in a text is a function of the
runtime (`NATIVE`). A name that is not here leaves the program as it was."""

import ast
import builtins
import functools
import math
import re
import string

import fire_compiler as F

from formal import model as M
from formal import (python_collections, python_json, python_library,
                    python_numbers, python_re)
from formal import python_files as PF
from formal.python_source import Declined, parsed

SOURCES = {
    "math": f"""
pi = {math.pi!r}
e = {math.e!r}
tau = {math.tau!r}
inf = float("inf")
nan = float("nan")
def floor(x):
    n = int(_real(x))
    return n - 1 if n > x else n
def ceil(x):
    n = int(_real(x))
    return n + 1 if n < x else n
def fabs(x):
    return abs(_double(x))
def isnan(x):
    x = _double(x)
    return x != x
def isinf(x):
    x = _double(x)
    return x == inf or x == -inf
def isfinite(x):
    x = _double(x)
    return x - x == 0.0
def degrees(x):
    return _double(x) * (180.0 / pi)
def radians(x):
    return _double(x) * (pi / 180.0)
def isclose(a, b, *, rel_tol=1e-09, abs_tol=0.0):
    a, b = _double(a), _double(b)
    if rel_tol < 0.0 or abs_tol < 0.0:
        raise ValueError("tolerances must be non-negative")
    if a == b:
        return True
    if isinf(a) or isinf(b):
        return False
    diff = abs(b - a)
    return diff <= abs(rel_tol * b) or diff <= abs(rel_tol * a) or diff <= abs_tol
def log(x, *base):
    if not base:
        return _ln(x)
    return _ln(x) / _ln(base[0])
def gcd(*integers):
    out = 0
    for n in integers:
        n = abs(_index(n))
        while n:
            out, n = n, out % n
    return out
def lcm(*integers):
    out = 1
    for n in integers:
        n = abs(_index(n))
        out = out // gcd(out, n) * n if out and n else 0
    return out
def factorial(n):
    n = _index(n)
    if n < 0:
        raise ValueError("factorial() not defined for negative values")
    out = 1
    for i in range(2, n + 1):
        out = out * i
    return out
def isqrt(n):
    n = _index(n)
    if n < 0:
        raise ValueError("isqrt() argument must be nonnegative")
    if n == 0:
        return 0
    root = 1 << (n.bit_length() + 1) // 2
    while True:
        lower = (root + n // root) // 2
        if lower >= root:
            return root
        root = lower
def comb(n, k):
    n, k = _index(n), _index(k)
    if n < 0:
        raise ValueError("n must be a non-negative integer")
    if k < 0:
        raise ValueError("k must be a non-negative integer")
    if k > n:
        return 0
    out = 1
    for i in range(1, min(k, n - k) + 1):
        shared = gcd(out, i)
        out = out // shared * ((n - min(k, n - k) + i) // (i // shared))
    return out
def perm(n, k=None):
    if k is None:
        return factorial(n)
    n, k = _index(n), _index(k)
    if n < 0:
        raise ValueError("n must be a non-negative integer")
    if k < 0:
        raise ValueError("k must be a non-negative integer")
    out = 1
    for i in range(k if k <= n else 0):
        out = out * (n - i)
    return out if k <= n else 0
def prod(iterable, *, start=1):
    for x in iterable:
        start = start * x
    return start
def sumprod(p, q):
    it = iter(q)
    total = 0
    for x in p:
        try:
            y = next(it)
        except StopIteration:
            raise ValueError("Inputs are not the same length")
        total = total + x * y
    try:
        next(it)
        raise ValueError("Inputs are not the same length")
    except StopIteration:
        pass
    return total
""" + python_numbers.MATH,
    "random": python_numbers.RANDOM,
    "operator": "".join(
        f"def {name}(a, b):\n    return a {op} b\n" for name, op in (
            ("add", "+"), ("sub", "-"), ("mul", "*"), ("truediv", "/"),
            ("floordiv", "//"), ("mod", "%"), ("pow", "**"), ("and_", "&"),
            ("or_", "|"), ("xor", "^"), ("lshift", "<<"), ("rshift", ">>"),
            ("eq", "=="), ("ne", "!="), ("lt", "<"), ("le", "<="),
            ("gt", ">"), ("ge", ">="), ("matmul", "@"))) + """
def neg(a):
    return -a
def pos(a):
    return +a
def invert(a):
    return ~a
def not_(a):
    return not a
def truth(a):
    return True if a else False
def contains(a, b):
    return b in a
def getitem(a, b):
    return a[b]
def setitem(a, b, c):
    a[b] = c
def delitem(a, b):
    del a[b]
def itemgetter(item, *items):
    if not items:
        return lambda obj: obj[item]
    return lambda obj: tuple([obj[i] for i in (item, *items)])
""",
    "functools": """
_none = _Missing()
class _Missing:
    pass
def reduce(function, iterable, *initial):
    it = iter(iterable)
    if initial:
        value = initial[0]
    else:
        value = next(it, _none)
        if value is _none:
            raise TypeError("reduce() of empty iterable with no initial value")
    for x in it:
        value = function(value, x)
    return value
def partial(func, *args, **keywords):
    def newfunc(*fargs, **fkeywords):
        return func(*args, *fargs, **{**keywords, **fkeywords})
    return newfunc
def wraps(wrapped):
    return lambda wrapper: _named(wrapper, wrapped)
def _key_of(args, kwds):
    if kwds:
        return (args, tuple(kwds.items()))
    if len(args) == 1 and (type(args[0]) is int or type(args[0]) is str):
        return args[0]
    return (args,)
def _cached(function, maxsize):
    held = {}
    def cached(*args, **kwds):
        key = _key_of(args, kwds)
        value = held.get(key, _none)
        if value is not _none:
            if maxsize is not None:
                del held[key]
                held[key] = value
            return value
        value = function(*args, **kwds)
        if maxsize is None or maxsize > 0:
            if key in held:
                return value
            if maxsize is not None and len(held) >= maxsize:
                del held[next(iter(held))]
            held[key] = value
        return value
    return _named(cached, function)
def cache(user_function):
    return _cached(user_function, None)
def lru_cache(maxsize=128):
    if callable(maxsize):
        return _cached(maxsize, 128)
    return lambda function: _cached(function, maxsize)
class _Key:
    def __init__(self, obj, compare):
        self.obj = obj
        self.compare = compare
    def __lt__(self, other):
        return self.compare(self.obj, other.obj) < 0
def cmp_to_key(mycmp):
    return lambda obj: _Key(obj, mycmp)
""",
    "itertools": """
_none = _Missing()
class _Missing:
    pass
def chain(*iterables):
    for it in iterables:
        for x in it:
            yield x
def count(start=0, step=1):
    while True:
        yield start
        start = start + step
def cycle(iterable):
    saved = []
    for x in iterable:
        yield x
        saved.append(x)
    while saved:
        for x in saved:
            yield x
def _repeated(object):
    while True:
        yield object
def _repeated_so_often(object, times):
    for i in range(times):
        yield object
def repeat(object, *times):
    if times:
        return _repeated_so_often(object, times[0])
    return _repeated(object)
def _sliced(it, start, stop, step):
    at = 0
    while stop is None or start < stop:
        while at < start:
            if next(it, _none) is _none:
                return
            at = at + 1
        x = next(it, _none)
        if x is _none:
            return
        at = at + 1
        yield x
        start = start + step
    while stop is not None and at < stop:
        if next(it, _none) is _none:
            return
        at = at + 1
def islice(iterable, start, *more):
    if not more:
        start, more = None, (start,)
    stop = more[0]
    step = more[1] if len(more) > 1 else None
    for name, n in (("Stop argument", stop), ("Indices", start)):
        if n is not None and (type(n) is not int or n < 0):
            raise ValueError(name + " for islice() must be None or an integer: 0 <= x <= sys.maxsize.")
    if step is not None and (type(step) is not int or step < 1):
        raise ValueError("Step for islice() must be a positive integer or None.")
    return _sliced(iter(iterable), 0 if start is None else start, stop, 1 if step is None else step)
def accumulate(iterable, func=None, *, initial=None):
    it = iter(iterable)
    total = initial
    if initial is None:
        total = next(it, _none)
        if total is _none:
            return
    yield total
    for x in it:
        total = total + x if func is None else func(total, x)
        yield total
def takewhile(predicate, iterable):
    for x in iterable:
        if not predicate(x):
            break
        yield x
def dropwhile(predicate, iterable):
    dropping = True
    for x in iterable:
        if dropping and predicate(x):
            continue
        dropping = False
        yield x
def filterfalse(predicate, iterable):
    for x in iterable:
        if not (x if predicate is None else predicate(x)):
            yield x
def starmap(function, iterable):
    for args in iterable:
        yield function(*args)
def compress(data, selectors):
    for x, chosen in zip(data, selectors):
        if chosen:
            yield x
def _from_iterable(iterable):
    for it in iterable:
        for x in it:
            yield x
def batched(iterable, n, *, strict=False):
    if n < 1:
        raise ValueError("n must be at least one")
    return _batches(iter(iterable), n, strict)
def _batches(it, n, strict):
    batch = []
    for x in it:
        batch.append(x)
        if len(batch) == n:
            yield tuple(batch)
            batch = []
    if batch:
        if strict:
            raise ValueError("batched(): incomplete batch")
        yield tuple(batch)
def _teed(it, held, at):
    while True:
        if at == len(held):
            x = next(it, _none)
            if x is _none:
                return
            held.append(x)
        yield held[at]
        at = at + 1
def tee(iterable, n=2):
    if n < 0:
        raise ValueError("n must be >= 0")
    it, held = iter(iterable), []
    return tuple([_teed(it, held, 0) for i in range(n)])
def pairwise(iterable):
    before = _none
    for x in iterable:
        if before is not _none:
            yield (before, x)
        before = x
def zip_longest(*iterables, fillvalue=None):
    its = [iter(it) for it in iterables]
    left = len(its)
    while left:
        row = []
        for i in range(len(its)):
            x = _none if its[i] is None else next(its[i], _none)
            if x is _none:
                if its[i] is not None:
                    its[i] = None
                    left = left - 1
                    if left == 0:
                        return
                x = fillvalue
            row.append(x)
        yield tuple(row)
def product(*iterables, repeat=1):
    pools = [tuple(it) for it in iterables] * repeat
    at = [0] * len(pools)
    for pool in pools:
        if not pool:
            return
    while True:
        yield tuple([pools[i][at[i]] for i in range(len(pools))])
        i = len(pools) - 1
        while i >= 0 and at[i] == len(pools[i]) - 1:
            at[i] = 0
            i = i - 1
        if i < 0:
            return
        at[i] = at[i] + 1
def _chosen(pool, places, r, ordered, again):
    n = len(pool)
    if len(places) == r:
        yield tuple([pool[i] for i in places])
        return
    first = 0 if ordered or not places else places[-1] if again else places[-1] + 1
    for i in range(first, n):
        if ordered and i in places:
            continue
        for found in _chosen(pool, [*places, i], r, ordered, again):
            yield found
def permutations(iterable, r=None):
    pool = tuple(iterable)
    if r is not None and r < 0:
        raise ValueError("r must be non-negative")
    return _chosen(pool, [], len(pool) if r is None else r, True, False)
def combinations(iterable, r):
    if r < 0:
        raise ValueError("r must be non-negative")
    return _chosen(tuple(iterable), [], r, False, False)
def combinations_with_replacement(iterable, r):
    if r < 0:
        raise ValueError("r must be non-negative")
    return _chosen(tuple(iterable), [], r, False, True)
def groupby(iterable, key=None):
    it = iter(iterable)
    state = [next(it, _none), None, 0]
    if state[0] is _none:
        return
    state[1] = state[0] if key is None else key(state[0])
    def grouper(wanted, turn):
        while state[0] is not _none and state[2] == turn and state[1] == wanted:
            x = state[0]
            state[0] = next(it, _none)
            if state[0] is not _none:
                state[1] = state[0] if key is None else key(state[0])
            yield x
    while state[0] is not _none:
        now, turn = state[1], state[2]
        yield (now, grouper(now, turn))
        while state[0] is not _none and state[1] == now:
            state[0] = next(it, _none)
            if state[0] is not _none:
                state[1] = state[0] if key is None else key(state[0])
        state[2] = turn + 1
""",
    "collections": python_collections.SOURCE,
    "copy": "",
    "heapq": python_library.HEAPQ,
    "bisect": python_library.BISECT,
    "time": python_library.TIME,
    "json": python_json.SOURCE,
    "re": python_re.SOURCE,
    "string": "".join(f"{name} = {getattr(string, name)!r}\n" for name in (
        "ascii_letters", "ascii_lowercase", "ascii_uppercase", "digits",
        "hexdigits", "octdigits", "punctuation", "printable", "whitespace"))
    + """
def capwords(s, sep=None):
    return (sep or " ").join([word.capitalize() for word in s.split(sep)])
""",
}
SOURCES.update(PF.SOURCES)
#: The functions of the C library `math` has as they are, by their name there.
LIBM = ("sqrt", "exp", "sin", "cos", "tan", "asin", "acos", "atan", "sinh",
        "cosh", "tanh", "asinh", "acosh", "atanh", "log2", "log10", "log1p",
        "expm1", "cbrt", "log", "exp2", "erf", "erfc")
#: `{module: {name: (function of the runtime, number of arguments)}}`.
NATIVE = {
    "math": {**{n: ("math_" + n, 1) for n in LIBM if n != "log"},
             "_ln": ("math_log", 1),
             "atan2": ("math_atan2", 2), "fmod": ("math_fmod", 2),
             "copysign": ("math_copysign", 2), "pow": ("math_pow", 2),
             "trunc": ("math_trunc", 1), "_real": ("real_number", 1),
             "_double": ("real_double", 1), "_index": ("whole_number", 1),
             "gamma": ("math_gamma", 1), "lgamma": ("math_lgamma", 1),
             **python_numbers.NATIVE_MATH},
    "random": python_numbers.NATIVE_RANDOM,
    "time": python_library.NATIVE_TIME,
    "json": {"_stop": ("stopped", 1)},
    "re": {"_stop": ("stopped", 1)},
    "functools": {"_named": ("named_as", 2)},
    "copy": {"copy": ("copied", 1), "deepcopy": ("deep_copied", 1)},
    **PF.NATIVE,
}
#: What CPython has in another module than the one it is imported from.
HOMES = {"json.JSONDecodeError": "json.decoder",
         **{f"collections.{n}": "collections.abc"
            for n in ("KeysView", "ValuesView", "ItemsView")}}
#: What this module's functions do not have and CPython's do.
_LACKING = {"functools": {"cache_info", "cache_clear", "cache_parameters",
                          "__wrapped__", "func", "keywords", "typed",
                          "assigned", "updated"}}
#: An attribute of a name of a module, and the name it is here.
_PARTS = {("itertools", "chain", "from_iterable"): "_from_iterable"}


@functools.lru_cache(maxsize=None)
def _defined(module) -> tuple:
    """`{name: node}` of what the text of `module` defines, in its order."""
    return tuple((s.target.name if isinstance(s, F.AssignStmt) else s.name)
                 for s in parsed(SOURCES[module]))


def _exists(module, name) -> bool:
    return name in _defined(module) or name in NATIVE.get(module, ())


#: `os.path`, by the name of the module it is.
_INSIDE = {("os", "path"): "posixpath"}


def _aliases(tree) -> dict:
    """`{name in the program: (module, name in it or None)}`."""
    out = {}
    for s in tree.body:
        if isinstance(s, ast.Import):
            for a in s.names:
                module, _dot, part = a.name.partition(".")
                if a.name in SOURCES:
                    out[a.asname or a.name] = a.name, None
                elif (module, part) in _INSIDE:
                    out[a.asname or module] = (
                        _INSIDE[module, part] if a.asname else module, None)
        elif isinstance(s, ast.ImportFrom) and not s.level:
            module = _INSIDE.get(tuple((s.module or "").split(".")), s.module)
            if module in SOURCES:
                out.update({a.asname or a.name: (
                    _INSIDE[module, a.name], None)
                    if (module, a.name) in _INSIDE else (module, a.name)
                    for a in s.names})
    if _reads(tree, PF.BUILTIN):
        out.update({name: at for name, at in PF.BUILTIN.items()
                    if name not in _bound(tree) and name not in out})
    return out


def _reads(tree, names) -> bool:
    return any(isinstance(n, ast.Name) and n.id in names
               for n in ast.walk(tree))


def _module_of(node, aliases):
    """The module of `SOURCES` the expression `node` is in a program, or
    None. `os.path` is one."""
    if isinstance(node, (ast.Name, F.IdentExpr)):
        module, name = aliases.get(getattr(node, "id", None) or getattr(
            node, "name", None), (None, ""))
        return module if name is None else None
    if isinstance(node, ast.Attribute):
        return _INSIDE.get((_module_of(node.value, aliases), node.attr))
    if isinstance(node, F.MemberExpr):
        return _INSIDE.get((_module_of(node.obj, aliases), node.member))
    return None


def _bound(tree, inside=True) -> list:
    """The names the program binds itself, only those of the module if not
    `inside`."""
    out, todo = [], [tree]
    while todo:
        n = todo.pop()
        if not inside and isinstance(n, (ast.Lambda, ast.GeneratorExp,
                                         ast.ListComp, ast.SetComp,
                                         ast.DictComp, ast.arguments)):
            continue
        if inside or not isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            todo += ast.iter_child_nodes(n)
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            out.append(n.id)
        elif isinstance(n, ast.arg):
            out.append(n.arg)
        elif isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.ExceptHandler)):
            out.append(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            out += n.names
    return out


def inlined(stmts, tree) -> tuple:
    """`stmts` with what they use of `SOURCES` in front, and the function that
    does the same to a name in an expression parsed later."""
    aliases = _aliases(tree)
    if not aliases:
        return stmts, lambda node: node
    bound = set(_bound(tree))
    if bound & set(aliases):
        raise Declined("a name of a module bound again")
    if any(name is not None and (name.startswith("_")
                                 or not _exists(module, name))
           for module, name in aliases.values()):
        raise Declined("a name of a module that is not known here")
    for module, lacking in _LACKING.items():
        if any(module == m for m, _name in aliases.values()) and any(
                isinstance(n, ast.Attribute) and n.attr in lacking
                or isinstance(n, ast.keyword) and n.arg in lacking
                for n in ast.walk(tree)):
            raise Declined(f"a part of {module}")

    def renamed(node):
        return _renamed(node, aliases)
    stmts = [renamed(s) for s in stmts if not _is_inlined(s)]
    used, todo = [], sorted(_dotted(tree, aliases))
    while todo:
        module, name = todo.pop()
        if (module, name) in used or name in NATIVE.get(module, ()):
            continue
        used.append((module, name))
        todo += [(module, n.partition(".")[2])
                 for n in _names(_statement(module, name))]
    made = [_statement(module, name) for module in SOURCES
            for name in _in_order(module) if (module, name) in used]
    read = {n.name for n in M.iter_nodes(made) if isinstance(n, F.IdentExpr)}
    if read & set(vars(builtins)) & set(_bound(tree, inside=False)):
        raise Declined("a builtin bound again that a module uses")
    return made + stmts, renamed


def _names(node):
    """The names of a module's that `node` reads, those of the classes it is
    made from too."""
    for n in M.iter_nodes([node]):
        names = [n.name] if isinstance(n, F.IdentExpr) else map(
            str, n.bases) if isinstance(n, F.StructDef) else (
                [n.exc_type] if isinstance(n.exc_type, str)
                else n.exc_type or ()) if isinstance(n, F.ExceptHandler) else ()
        yield from (x for x in names if "." in x)


def _is_inlined(s) -> bool:
    if isinstance(s, F.FromImportStmt):
        return s.module in SOURCES or tuple(s.module.split(".")) in _INSIDE
    if not isinstance(s, F.ImportStmt):
        return False
    left = [m for m in ((s.module, s.alias), *(s.extra or ()))
            if m[0] not in SOURCES and tuple(m[0].split(".")) not in _INSIDE]
    if left:
        (s.module, s.alias), *s.extra = left
    return not left


def _in_order(module) -> list:
    """What the text defines, with the classes in front: a variable is made of
    one."""
    names = _defined(module)
    return sorted(names, key=lambda n: (n[:2].strip("_")[:1].isupper()
                                        and n.startswith("_")) is False)


def _statement(module, name):
    """The statement that defines `name`, its names spelled with the module."""
    node = parsed(SOURCES[module])[_defined(module).index(name)]
    known = {n: (module, n) for n in (*_defined(module),
                                      *NATIVE.get(module, ()))}
    own = {p[0].lstrip("*") for n in M.iter_nodes([node])
           for p in getattr(n, "params", None) or ()}
    node = _renamed(node, {n: at for n, at in known.items() if n not in own})
    if isinstance(node, F.AssignStmt):
        node.target = F.IdentExpr(name=f"{module}.{name}")
    else:
        node.name = f"{module}.{name}"
    return node


def _dotted(tree, aliases) -> set:
    """The `(module, name)` pairs the program reads."""
    out, parts, names = set(), set(), {}
    for n in ast.walk(tree):
        module = _module_of(n.value, aliases) \
            if isinstance(n, ast.Attribute) else None
        if module is not None:
            parts.add(id(n.value))
            if (module, n.attr) in _INSIDE:
                parts.add(id(n))
                if not any(getattr(m, "value", None) is n
                           and isinstance(m, ast.Attribute)
                           for m in ast.walk(tree)):
                    raise Declined("a module as a value")
                continue
            if n.attr.startswith("_") or not _exists(module, n.attr):
                raise Declined(f"{module}.{n.attr}")
            out.add((module, n.attr))
            names[id(n)] = module, n.attr
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id in aliases and id(n) not in parts:
            if aliases[n.id][1] is None:
                raise Declined("a module as a value")
            out.add(aliases[n.id])
            names[id(n)] = aliases[n.id]
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and id(n.value) in names:
            module, name = names[id(n.value)]
            if (module, name, n.attr) in _PARTS:
                out.add((module, _PARTS[module, name, n.attr]))
    if any(module == "random" for module, _name in out) \
            and not {("random", "seed"), ("random", "Random")} & out:
        raise Declined("random numbers without a seed")
    return out


def _base_renamed(base, aliases) -> str:
    module, _dot, name = base.rpartition(".")
    if not module and aliases.get(name, (0, None))[1] is not None:
        return ".".join(aliases[name])
    if module and aliases.get(module, (0, 0))[1] is None:
        return f"{aliases[module][0]}.{name}"
    return name


def _class_renamed(name, aliases) -> str:
    """The class an `except` names, spelled `module.name` if it is one of
    `aliases`."""
    renamed = _base_renamed(name, aliases)
    if "." in name and "." not in renamed:
        raise Declined("a handler of an attribute that is no module's")
    return renamed


def _renamed(node, aliases):
    """`node` with the names of `aliases` spelled `module.name`."""
    if isinstance(node, (list, tuple)):
        return type(node)(_renamed(x, aliases) for x in node)
    if isinstance(node, dict):
        return {k: _renamed(v, aliases) for k, v in node.items()}
    if not hasattr(node, "__dataclass_fields__"):
        return node
    if isinstance(node, F.IdentExpr):
        module, name = aliases.get(node.name, (None, None))
        if name is not None:
            node.name = f"{module}.{name}"
        return node
    if isinstance(node, F.ExceptHandler) and node.exc_type:
        of = node.exc_type
        node.exc_type = _class_renamed(of, aliases) if isinstance(of, str) \
            else [_class_renamed(t, aliases) for t in of]
    if isinstance(node, F.StructDef) and node.bases:
        node.bases = [_base_renamed(str(b), aliases) for b in
                      (node.base_qualifiers or node.bases)]
    module = _module_of(node.obj, aliases) \
        if isinstance(node, F.MemberExpr) else None
    if module is not None:
        return F.IdentExpr(name=f"{module}.{node.member}", line=node.line,
                           col=node.col)
    for key in node.__dataclass_fields__:
        value = getattr(node, key)
        if key == "decorators" and value:
            value = [_renamed(parsed(d + "\n")[0].value, aliases)
                     if isinstance(d, str) and re.fullmatch(r"[\w.]+", d)
                     and d.split(".")[0] in aliases else d for d in value]
        if isinstance(value, (list, tuple, dict)) \
                or hasattr(value, "__dataclass_fields__"):
            setattr(node, key, _renamed(value, aliases))
    if isinstance(node, F.MemberExpr) and isinstance(node.obj, F.IdentExpr):
        part = _PARTS.get((*node.obj.name.split("."), node.member))
        if part is not None:
            return F.IdentExpr(name=node.obj.name.split(".")[0] + "." + part,
                               line=node.line, col=node.col)
    return node
