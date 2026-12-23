"""What `abc` and `functools` do to a class of a program in object words.

`expanded` writes it into the source, before anything else reads it, as the
functions of CPython do it to the class: the operators `total_ordering` adds
are methods, a `cached_property` has a decorator `formal/object_modules.py`
knows, and a class with abstract methods has a variable (`ABSTRACT`) with the
end of the message that making an instance of it is answered with, which a
class that has them all sets to None again. The names it does not know of these
modules leave the import where it was, and the program is declined for it."""

import ast

from formal.python_source import Declined

ABSTRACT, CACHED = "_abstract_methods_of_abc", "_cached_property_of_functools"

#: What `total_ordering` makes of the one that is there: `not` in front of what
#: it says or nothing, and what goes on behind it.
_OF = {
    "__lt__": (("__gt__", "not", "and self != other"),
               ("__le__", "", "or self == other"), ("__ge__", "not", "")),
    "__le__": (("__ge__", "not", "or self == other"),
               ("__lt__", "", "and self != other"), ("__gt__", "not", "")),
    "__gt__": (("__lt__", "not", "and self != other"),
               ("__ge__", "", "or self == other"), ("__le__", "not", "")),
    "__ge__": (("__le__", "not", "or self == other"),
               ("__gt__", "", "and self != other"), ("__lt__", "not", "")),
}


class _Names:
    """What the program calls the names of a library."""

    def __init__(self, tree):
        self.modules, self.names = {}, {}
        for s in ast.walk(tree):
            if isinstance(s, ast.Import):
                self.modules.update({a.asname or a.name: a.name
                                     for a in s.names})
            elif isinstance(s, ast.ImportFrom) and not s.level:
                self.names.update({a.asname or a.name: (s.module, a.name)
                                   for a in s.names})

    def of(self, node):
        """`module.name` for a name of a library, None for anything else."""
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            module = self.modules.get(node.value.id)
            return module and f"{module}.{node.attr}"
        if isinstance(node, ast.Name) and node.id in self.names:
            return ".".join(map(str, self.names[node.id]))
        return None


def _binds(cls) -> set:
    """The names the body of `cls` gives a value."""
    out = set()
    for s in cls.body:
        if isinstance(s, (ast.FunctionDef, ast.ClassDef)):
            out.add(s.name)
        elif isinstance(s, ast.Assign):
            out.update(n.id for t in s.targets for n in ast.walk(t)
                       if isinstance(n, ast.Name))
        elif isinstance(s, ast.AnnAssign) and s.value is not None:
            out.add(getattr(s.target, "id", None))
    return out


def _operators(cls, held) -> list:
    """The methods `total_ordering` adds to `cls`, which has `held`."""
    roots = [n for n in ("__lt__", "__le__", "__gt__", "__ge__") if n in held]
    if not roots:
        raise Declined("a class that `total_ordering` finds no operation in")
    text = "".join(f"""def {name}(self, other):
    found = self.{roots[0]}(other)
    if found is NotImplemented:
        return found
    return {no} found {more}
""" for name, no, more in _OF[roots[0]] if name not in held)
    return ast.parse(text).body


class _Classes:
    def __init__(self, tree):
        self.names = _Names(tree)
        self.changed = False
        #: Of each class: every name it or one it is made from binds, the names
        #: of its abstract methods, and whether `abc` looks after it.
        self.known: dict = {}

    def _without(self, nodes, *names) -> list:
        kept = [n for n in nodes if self.names.of(n) not in names]
        self.changed |= len(kept) != len(nodes)
        return kept

    def add(self, cls):
        """Change `cls` to what it is after its decorators and its metaclass."""
        of, bases = self.names.of, cls.bases
        looked_after = any(of(b) == "abc.ABC" for b in bases) or any(
            k.arg == "metaclass" and of(k.value) == "abc.ABCMeta"
            for k in cls.keywords)
        cls.bases = self._without(bases, "abc.ABC")
        cls.keywords = [k for k in cls.keywords if not (
            k.arg == "metaclass" and of(k.value) == "abc.ABCMeta")]
        held, abstract, inherited = set(), set(), ""
        for b in cls.bases:
            names, of_base, after = self.known.get(
                getattr(b, "id", None), (set(), set(), False))
            held |= names
            abstract |= of_base
            looked_after |= after
        inherited = bool(abstract)
        own = _binds(cls)
        for s in cls.body:
            if isinstance(s, ast.FunctionDef):
                self._method(s, abstract, own)
        abstract -= own - {s.name for s in cls.body if getattr(
            s, "is_abstract", False)}
        decorators = [of(d.func if isinstance(d, ast.Call) else d)
                      for d in cls.decorator_list]
        if "functools.total_ordering" in decorators:
            if decorators[0] != "functools.total_ordering" or any(
                    isinstance(d, ast.Call) and any(k.arg == "order"
                                                    for k in d.keywords)
                    for d in cls.decorator_list):
                raise Declined("`total_ordering` behind another decorator")
            cls.decorator_list = self._without(cls.decorator_list,
                                               "functools.total_ordering")
            added = _operators(cls, held | own)
            cls.body += added
            own |= {f.name for f in added}
        self.known[cls.name] = (held | own, abstract, looked_after)
        if not looked_after or not (abstract or inherited):
            return
        if "dataclasses.dataclass" in decorators and abstract & {
                "__init__", "__repr__", "__eq__", "__hash__"}:
            raise Declined("an abstract method a dataclass has")
        said = f"{'s' if len(abstract) > 1 else ''} " + ", ".join(
            f"'{n}'" for n in sorted(abstract)) if abstract else None
        cls.body += ast.parse(f"{ABSTRACT} = {said!r}").body
        self.changed = True

    def _method(self, fn, abstract, own):
        kept = self._without(fn.decorator_list, "abc.abstractmethod")
        if len(kept) != len(fn.decorator_list):
            fn.decorator_list = kept
            fn.is_abstract = True
            abstract.add(fn.name)
        if [self.names.of(d) for d in kept] == ["functools.cached_property"]:
            fn.decorator_list = [ast.Name(CACHED, ast.Load())]
            self.changed = True


def expanded(source) -> str:
    """`source` with what these names do to its classes written out; the same
    text if it has none."""
    if not any(word in source for word in (
            "abc", "total_ordering", "cached_property")):
        return source
    tree = ast.parse(source)
    classes = _Classes(tree)
    for s in tree.body:
        if isinstance(s, ast.ClassDef):
            classes.add(s)
    if not classes.changed and "abc" not in classes.names.modules.values() \
            and not any(m in ("abc", "functools")
                        for m, _name in classes.names.names.values()):
        return source
    _forget(tree, classes.names)
    comments = "".join(line + "\n" for line in source.splitlines()
                       if line.startswith("#: "))
    return comments + ast.unparse(tree) + "\n"


def _forget(tree, names):
    """Take the imports out that nothing uses any more."""
    used = {names.of(n) for n in ast.walk(tree)} - {None}
    for s in tree.body:
        if isinstance(s, ast.ImportFrom) and s.module in ("abc", "functools") \
                and not s.level:
            s.names = [a for a in s.names if f"{s.module}.{a.name}" in used
                       or s.module == "functools" and a.name not in (
                           "total_ordering", "cached_property")]
        elif isinstance(s, ast.Import):
            s.names = [a for a in s.names if a.name != "abc" or any(
                u.startswith("abc.") for u in used)]
    tree.body = [s for s in tree.body if getattr(s, "names", True)]
