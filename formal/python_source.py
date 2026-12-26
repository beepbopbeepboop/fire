"""What Python's own parser says of a program that the tree of this one leaves
out, for `formal/python_objects.py`.

`completed` puts it into the tree: the cause of a `raise`, the methods the
decorator `dataclass` writes and the members of an `Enum`. `kept_whole` is whether nothing else is lost."""

import ast
import builtins

import fire_compiler as F

from formal import model as M

#: What a `raise … from …` calls with both; no name of a program is spelled so.
CAUSED = "raise from"
#: What a dataclass's `__init__` has for a field nobody gave, whose default is
#: made for each instance.
_UNSET = "_DataclassFieldNotGiven"
#: What it calls when it has set the fields.
POST_INIT = "__post_init__"
_DATACLASS_KEYWORDS = {"order"}
#: Modules whose names only say something to a reader or a type checker, as
#: long as they are not used as values.
_SAID_ONLY = ("typing", "__future__", "collections.abc")


class Declined(Exception):
    """Not compiled by `formal/python_objects.py`; the text says what."""


def parsed(source) -> list:
    return F.Parser(F.py_tokenize(source)).parse_module()


def written_out(tree, source) -> str:
    """The text of `tree`, which was made of `source`, with the comments of it
    that say which module a name is from (`formal/object_modules.py`)."""
    return "".join(line + "\n" for line in source.splitlines()
                   if line.startswith("#: ")) + ast.unparse(tree) + "\n"


def kept_whole(tree) -> bool:
    """Whether the parser of this tree keeps the class bodies, the parameters
    and the handlers of the program `tree`."""
    body = (ast.Assign, ast.AnnAssign, ast.FunctionDef, ast.Pass)
    by_position, named, splats = set(), set(), False
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and not all(
                isinstance(s, body) or isinstance(s, ast.Expr)
                and isinstance(s.value, ast.Constant) for s in node.body):
            return False
        if isinstance(node, ast.arguments):
            by_position.update(a.arg for a in node.posonlyargs)
        if isinstance(node, ast.Call):
            named.update(k.arg for k in node.keywords)
        if isinstance(node, ast.TryStar):
            return False
        # A handler's class is left out if it is no name.
        if isinstance(node, ast.ExceptHandler) and not all(
                isinstance(t, ast.Name) or isinstance(t, ast.Attribute)
                and isinstance(t.value, ast.Name) for t in (
                    node.type.elts if isinstance(node.type, ast.Tuple)
                    else [node.type] if node.type else [])):
            return False
    # The `/` of a parameter list is left out. It is only seen by a call that
    # has one of the names before it, and `**` may have any.
    return not by_position or not (named & by_position or None in named)


def completed(source) -> tuple:
    """The statements of `source`, with what is left out of them, and what does
    to an expression in a string what was done to those."""
    from formal import object_modules, python_modules       # lazy — cycle
    tree, stmts = ast.parse(source), parsed(source)
    _with_causes(stmts, tree, source)
    stmts = _with_dataclasses(stmts, tree, source)
    stmts = _with_enums(stmts, tree, source, object_modules.identities(source))
    _without_annotations(stmts)
    return python_modules.inlined(stmts, tree)


def is_said_only(node) -> bool:
    """Whether the import `node` is of names `completed` found no use of."""
    modules = [node.module, *(m for m, _alias in getattr(node, "extra", ())
                              or ())]
    return all(m in _SAID_ONLY for m in modules) and not node.lazy \
        and not getattr(node, "wildcard", False)


def _without_annotations(stmts):
    """Decline a program that uses a name of `typing` for more than saying what
    kind something has."""
    said = set()
    for n in M.iter_nodes(stmts):
        if isinstance(n, F.FromImportStmt) and is_said_only(n):
            said.update(alias or name for name, alias in n.names)
        elif isinstance(n, F.ImportStmt):
            said.update(alias or module for module, alias in (
                (n.module, n.alias), *(n.extra or ()))
                if module in _SAID_ONLY)
    said_as_value = said & {n.name for n in M.iter_nodes(stmts)
                            if isinstance(n, F.IdentExpr)}
    if said_as_value or said & set(vars(builtins)):
        raise Declined("a name of `typing` used as a value")


# ── raise … from … ──


def _with_causes(stmts, tree, source):
    causes = {}
    for n in ast.walk(tree):
        if isinstance(n, ast.Raise) and n.cause is not None and not (
                isinstance(n.cause, ast.Constant) and n.cause.value is None):
            if n.lineno in causes:
                raise Declined("two causes in one line")
            causes[n.lineno] = n.cause
    if not causes:
        return
    for s in list(M.iter_nodes(stmts)):
        if isinstance(s, F.RaiseStmt) and s.line in causes:
            cause = causes.pop(s.line)
            # On the line it is on, so that what is said of it is right.
            held = parsed("\n" * (cause.lineno - 1) + "("
                          + ast.get_source_segment(source, cause) + "\n)\n")
            s.value = F.CallExpr(func=F.IdentExpr(name=CAUSED), args=[
                s.value, held[0].value], kwargs=[], line=s.line)
    if causes:
        raise Declined("a cause whose `raise` is not found")


# ── dataclasses ──


class _Field:
    def __init__(self, name, default=None, factory=None):
        self.name, self.default, self.factory = name, default, factory

    def optional(self) -> bool:
        return self.default is not None or self.factory is not None


def _with_dataclasses(stmts, tree, source) -> list:
    """`stmts` with the methods `@dataclass` writes in the classes that have
    it."""
    imports = [s for s in stmts if isinstance(s, F.FromImportStmt)
               and s.module == "dataclasses"]
    if not imports:
        return stmts
    names = [n for s in imports for n in s.names]
    if any(alias or name not in ("dataclass", "field")
           for name, alias in names) \
            or any(s.wildcard or s.lazy for s in imports) \
            or _UNSET in source:
        raise Declined("this import of dataclasses")
    nodes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    fields, hooked, needs_unset = {}, set(), False
    for st in stmts:
        if not isinstance(st, F.StructDef):
            continue
        node = nodes.get(st.name)
        own = {m.name for m in st.methods
               if not getattr(m, "_synthesized", False)}
        bases = [str(b) for b in st.bases]
        if POST_INIT in own or hooked & set(bases):
            hooked.add(st.name)
        inherited = {k: f for b in bases for k, f in fields.get(b, {}).items()}
        if not st.decorators:
            if inherited:
                fields[st.name] = inherited
            continue
        order = _dataclass_order(node)
        held = {**inherited, **_fields(node)}
        if len(bases) > 1 or fields.get(st.name) is not None:
            raise Declined("a dataclass of this shape")
        fields[st.name] = held
        seen = False
        for f in held.values():
            if seen and not f.optional():
                raise Declined("a field without a default after one with one")
            seen = seen or f.optional()
            needs_unset = needs_unset or f.factory is not None
        text = _methods(held, order, st.name in hooked)
        made = parsed(f"class {st.name}:\n{text}")[0]
        st.methods.extend(m for m in made.methods if m.name not in own
                          and not getattr(m, "_synthesized", False))
        st.decorators = []
        st.fields = [f for f in st.fields if not _is_field_call(
            getattr(f, "value", None)) or _kept_default(f)]
    out = [s for s in stmts if s not in imports]
    if needs_unset:
        out = parsed(f"class {_UNSET}:\n    pass\n") + out
    if any(isinstance(n, F.IdentExpr) and n.name in ("dataclass", "field")
           for n in M.iter_nodes(out)):
        raise Declined("a use of dataclasses")
    return out


def _is_field_call(value) -> bool:
    return isinstance(value, F.CallExpr) \
        and getattr(value.func, "name", None) == "field"


def _kept_default(f) -> bool:
    """Leave the `default` of `field(…)` as the class's own attribute."""
    given = dict(f.value.kwargs)
    f.value = given.get("default")
    return f.value is not None


def _dataclass_order(node) -> bool:
    """Whether the class is ordered; declines every other decorator."""
    if node is None or len(node.decorator_list) != 1 or node.keywords:
        raise Declined("a class decorator")
    d = node.decorator_list[0]
    given = {}
    if isinstance(d, ast.Call):
        given = {k.arg: k.value for k in d.keywords}
        if d.args or not given.keys() <= _DATACLASS_KEYWORDS or not all(
                isinstance(v, ast.Constant) for v in given.values()):
            raise Declined("this call of dataclass")
        d = d.func
    if not isinstance(d, ast.Name) or d.id != "dataclass":
        raise Declined("a class decorator")
    return "order" in given and bool(given["order"].value)


def _is_literal(node) -> bool:
    """Whether evaluating `node` twice gives what evaluating it once does."""
    if isinstance(node, ast.UnaryOp):
        node = node.operand
        return isinstance(node, ast.Constant)
    if isinstance(node, ast.Tuple):
        return all(map(_is_literal, node.elts))
    return isinstance(node, ast.Constant)


def _fields(node) -> dict:
    out = {}
    for s in node.body:
        if not isinstance(s, ast.AnnAssign):
            continue
        if not isinstance(s.target, ast.Name) or s.target.id in out \
                or s.target.id.startswith("__"):
            raise Declined("a dataclass field of this shape")
        said = ast.unparse(s.annotation)
        if any(w in said for w in ("ClassVar", "InitVar", "KW_ONLY")):
            raise Declined("a dataclass field of this kind")
        name, value = s.target.id, s.value
        factory = None
        if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) \
                and value.func.id == "field":
            given = {k.arg: k.value for k in value.keywords}
            if value.args or len(given) > 1 \
                    or not given.keys() <= {"default", "default_factory"}:
                raise Declined("this call of field")
            value, factory = given.get("default"), given.get("default_factory")
        if value is not None and not _is_literal(value) \
                or factory is not None and not isinstance(factory, ast.Name):
            raise Declined("the default of a dataclass field")
        out[name] = _Field(name, value, factory)
    return out


def _methods(fields, order, hooked) -> str:
    """The text of the methods, as CPython's `dataclasses` has them."""
    params, body = ["self"], []
    for f in fields.values():
        if f.factory is not None:
            made = f.factory.id
            if made in fields or made == "self":
                raise Declined("a default_factory named as a field is")
            params.append(f"{f.name}={_UNSET}")
            body.append(f"self.{f.name} = {made}() if {f.name} is {_UNSET} "
                        f"else {f.name}")
            continue
        params.append(f.name if f.default is None
                      else f"{f.name}={ast.unparse(f.default)}")
        body.append(f"self.{f.name} = {f.name}")
    if hooked:
        body.append(f"self.{POST_INIT}()")
    names = list(fields)
    shown = ", ".join(f"{n}={{self.{n}!r}}" for n in names)
    both = " and ".join(f"self.{n} == other.{n}" for n in names) or "True"
    out = [("__init__", ", ".join(params), body or ["pass"]),
           ("__repr__", "self", [
               f'return self.__class__.__name__ + f"({shown})"']),
           ("__eq__", "self, other", [
               "if self is other:", "    return True",
               "if other.__class__ is self.__class__:", f"    return {both}",
               "return NotImplemented"])]
    if order:
        mine, theirs = ("(" + "".join(f"{w}.{n}, " for n in names) + ")"
                        for w in ("self", "other"))
        out += [(name, "self, other", [
            "if other.__class__ is self.__class__:",
            f"    return {mine} {op} {theirs}", "return NotImplemented"])
            for name, op in (("__lt__", "<"), ("__le__", "<="),
                             ("__gt__", ">"), ("__ge__", ">="))]
    return "".join(f"    def {name}({given}):\n"
                   + "".join(f"        {line}\n" for line in lines)
                   for name, given, lines in out)


# ── enumerations ──

#: The builtins that go through an enumeration as through a tuple of it.
_GO_THROUGH = ("list", "tuple", "len", "sorted", "enumerate", "zip", "map",
               "filter", "reversed", "iter", "any", "all", "max", "min", "sum",
               "set")
#: What of a class would say that an enumeration has a class of its own.
_NOT_OF_ENUMS = {"__init__", "__new__", "__format__", "__call__", "__eq__",
                 "__hash__", "__bool__", "__getattribute__", "name", "value"}
#: The class the ones that are integers are made from. An operator that is not
#: one of numbers is `*`, which repeats.
_INTEGERS = "_IntegerEnumeration"
_OF_NUMBERS = (("add", "+"), ("sub", "-"), ("truediv", "/"),
               ("floordiv", "//"), ("mod", "%"), ("pow", "**"),
               ("lshift", "<<"), ("rshift", ">>"), ("and", "&"), ("or", "|"),
               ("xor", "^"))
_INTEGER_CLASS = f"""class {_INTEGERS}:
    def __index__(self):
        return self.value
    def __int__(self):
        return self.value
    def __float__(self):
        return float(self.value)
    def __bool__(self):
        return self.value != 0
    def __hash__(self):
        return hash(self.value)
    def __str__(self):
        return str(self.value)
    def __format__(self, spec):
        return format(self.value, spec)
    def __neg__(self):
        return -self.value
    def __pos__(self):
        return self.value
    def __invert__(self):
        return ~self.value
    def __abs__(self):
        return abs(self.value)
    def __mul__(self, other):
        return self.value * other
    def __rmul__(self, other):
        return other * self.value
    def __eq__(self, other):
        if isinstance(other, {_INTEGERS}):
            return self.value == other.value
        return self.value == other
""" + "".join(f"""    def __{name}__(self, other):
        if isinstance(other, {_INTEGERS}):
            other = other.value
        if not isinstance(other, (int, float)):
            return NotImplemented
        return self.value {op} other
""" for name, op in (*_OF_NUMBERS, ("lt", "<"), ("le", "<="), ("gt", ">"),
                     ("ge", ">="))) + "".join(
    f"""    def __r{name}__(self, other):
        if not isinstance(other, (int, float)):
            return NotImplemented
        return other {op} self.value
""" for name, op in _OF_NUMBERS)


def _with_enums(stmts, tree, source, identities) -> list:
    """`stmts` with a class whose attributes are its own instances for each
    `Enum`, and a tuple of them where the class is gone through."""
    called = _names_of_enum(tree)
    if not called:
        return stmts
    if _INTEGERS in source:
        raise Declined("a name of this module's")
    nodes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    members, out, integers = {}, [], False
    for s in stmts:
        if not _imports_more_than(s, "enum"):
            continue
        out.append(s)
        # Not in `nodes`: one `_with_dataclasses` has made.
        base = _enum_base(nodes[s.name], called) \
            if isinstance(s, F.StructDef) and s.name in nodes else None
        if base is None:
            continue
        held = members[s.name] = _members(nodes[s.name], called)
        if base == "IntEnum":
            if any(type(v) is not int for v in held.values()):
                raise Declined("an IntEnum of something else")
            if not integers:
                out[-1:-1] = parsed(_INTEGER_CLASS)
            integers = True
        s.fields, s.decorators = [], []
        s.bases = [_INTEGERS] if base == "IntEnum" else []
        s.base_qualifiers = []             # it has another base than written
        cls, *more = parsed(_enum_class(
            s.name, held, base == "IntEnum",
            identities.get(s.name, (None, s.name))[1]))
        own = {m.name for m in s.methods}
        s.methods.extend(m for m in cls.methods if m.name not in own)
        more[-4].target = F.IdentExpr(name=f"enum.{s.name}")
        for f in more[-3:]:
            f.name += "." + s.name
        for n in M.iter_nodes(more[-3:]):
            if isinstance(n, F.IdentExpr) and n.name == "_members":
                n.name = f"enum.{s.name}"
        out += more
    whole = {id(c) for n in tree.body if isinstance(n, ast.ClassDef)
             and n.name in members for b in (*n.bases, *n.decorator_list,
                                             *n.body) for c in ast.walk(b)}
    if any(isinstance(n, ast.Name) and id(n) not in whole
           and n.id in {c.split(".")[0] for c in called}
           for n in ast.walk(tree)):
        raise Declined("a use of the module `enum`")
    _uses_of_enums(tree, members, integers)
    return _through_enums(out, members)


def _names_of_enum(tree) -> dict:
    """`{how the program says it: name in the module enum}`."""
    out = {}
    for s in tree.body:
        if isinstance(s, ast.ImportFrom) and s.module == "enum":
            out.update({a.asname or a.name: a.name for a in s.names})
        elif isinstance(s, ast.Import):
            out.update({f"{a.asname or a.name}.{name}": name for a in s.names
                        if a.name == "enum" for name in (
                            "Enum", "IntEnum", "auto", "unique")})
    if not set(out.values()) <= {"Enum", "IntEnum", "auto", "unique"}:
        raise Declined("this import of enum")
    return out


def _imports_more_than(s, module) -> bool:
    """Whether `s` is left when `module` is not imported; takes it out."""
    if isinstance(s, F.FromImportStmt):
        return s.module != module
    if isinstance(s, F.ImportStmt):
        left = [m for m in ((s.module, s.alias), *(s.extra or ()))
                if m[0] != module]
        if left:
            (s.module, s.alias), *s.extra = left
        return bool(left)
    return True


def _enum_base(node, called):
    bases = [called.get(ast.unparse(b)) for b in node.bases]
    if not any(bases):
        return None
    if len(bases) != 1 or bases[0] not in ("Enum", "IntEnum") \
            or node.keywords or any(called.get(ast.unparse(d)) != "unique"
                                    for d in node.decorator_list):
        raise Declined("an enumeration of this shape")
    return bases[0]


def _members(node, called) -> dict:
    """`{name: value}` of the enumeration `node`. A name for a value that has
    one already has that member's `_Alias`."""
    out = {}
    for s in node.body:
        if isinstance(s, ast.FunctionDef):
            if s.name in _NOT_OF_ENUMS or any(
                    getattr(d, "id", "") not in ("property", "staticmethod")
                    for d in s.decorator_list):
                raise Declined("this method of an enumeration")
        elif isinstance(s, ast.Assign):
            if len(s.targets) != 1 or not isinstance(s.targets[0], ast.Name) \
                    or s.targets[0].id.startswith("_") \
                    or s.targets[0].id in (*out, *_NOT_OF_ENUMS):
                raise Declined("this member of an enumeration")
            values = [v for v in out.values() if not isinstance(v, _Alias)]
            if isinstance(s.value, ast.Call) and not s.value.args \
                    and called.get(ast.unparse(s.value.func)) == "auto":
                if any(type(v) is not int for v in values):
                    raise Declined("auto() after a member that is no integer")
                value = max(values, default=0) + 1
            elif _is_literal(s.value):
                value = ast.literal_eval(s.value)
            else:
                raise Declined("the value of a member of an enumeration")
            same = [k for k, v in out.items() if v == value]
            if same and node.decorator_list:
                raise Declined("an enumeration that is not unique")
            out[s.targets[0].id] = _Alias(same[0]) if same else value
        elif not isinstance(s, (ast.Expr, ast.Pass)):
            raise Declined("an enumeration of this shape")
    if not out or {s.name for s in node.body
                   if isinstance(s, ast.FunctionDef)} & set(out):
        raise Declined("an enumeration of this shape")
    return out


class _Alias:
    def __init__(self, name):
        self.name = name


def _enum_class(name, members, integers, shown) -> str:
    """`shown` is what Python calls the class `name`."""
    made = "".join(
        f"{name}.{m} = {name}.{v.name}\n" if isinstance(v, _Alias)
        else f"{name}.{m} = {name}({m!r}, {v!r})\n"
        for m, v in members.items())
    held = "".join(f"{name}.{m}, " for m, v in members.items()
                   if not isinstance(v, _Alias))
    others = "".join(f"    if name == {m!r}:\n        return {name}.{m}\n"
                     for m, v in members.items() if isinstance(v, _Alias))
    text = "" if integers else f"""    def __str__(self):
        return "{shown}." + self.name
    def __format__(self, spec):
        return format(str(self), spec)
"""
    return f"""class {name}:
    def __init__(self, name, value):
        self.name = name
        self.value = value
    def __repr__(self):
        return f"<{shown}.{{self.name}}: {{self.value!r}}>"
{text}{made}_members = ({held})
def by_value(value):
    for m in _members:
        if m.value == value:
            return m
    raise ValueError(f"{{value!r}} is not a valid {shown}")
def is_in(value):
    for m in _members:
        if m is value or m.value == value:
            return True
    return False
def by_name(name):
    for m in _members:
        if m.name == name:
            return m
{others}    raise KeyError(name)
"""


def _uses_of_enums(tree, members, integers):
    """Decline a program that asks more of the class than `_through_enums`
    answers, or asks what class a member's class is."""
    about = {id(n.value): n for n in ast.walk(tree)
             if isinstance(n, ast.Attribute)}
    shown = {id(m) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr)
             for m in ast.walk(n)}
    called = {id(n.func): n for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr == "__class__" \
                or isinstance(n, ast.Name) and n.id == "type":
            whole = called.get(id(n), n)
            if getattr(about.get(id(whole)), "attr", "") != "__name__":
                raise Declined("the class of a member of an enumeration")
        if isinstance(n, ast.ClassDef) and any(
                getattr(b, "id", "") in members for b in n.bases):
            raise Declined("a class of an enumeration")
        if integers and isinstance(n, ast.Call) and getattr(
                n.func, "id", "") in ("isinstance", "issubclass") and any(
                isinstance(m, ast.Name) and m.id in ("int", "object")
                for m in ast.walk(n)):
            raise Declined("whether a member is an integer")
    for n in _of_the_module(tree, set(members)):
        use = about.get(id(n))
        if use is None and id(n) in shown \
                or not isinstance(n.ctx, ast.Load) \
                or use is not None and (use.attr not in members[n.id]
                                        or not isinstance(use.ctx, ast.Load)):
            raise Declined("this use of an enumeration")


def _of_the_module(node, names):
    """The `Name` nodes under `node` that are the module's `names`, and not a
    function's own."""
    if isinstance(node, ast.Name) and node.id in names:
        yield node
    if isinstance(node, (ast.FunctionDef, ast.Lambda)):
        a = node.args
        for x in (*getattr(node, "decorator_list", ()), *a.defaults,
                  *(d for d in a.kw_defaults if d is not None)):
            yield from _of_the_module(x, names)
        names = names - _own_names(node)
        for x in node.body if isinstance(node.body, list) else [node.body]:
            yield from _of_the_module(x, names)
        return
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp,
                         ast.GeneratorExp)) and names & {
            t.id for g in node.generators for t in ast.walk(g.target)
            if isinstance(t, ast.Name)}:
        raise Declined("a comprehension that hides an enumeration")
    for x in ast.iter_child_nodes(node):
        yield from _of_the_module(x, names)


def _own_names(fn) -> set:
    """What the function `fn` binds for itself."""
    a = fn.args
    out = {x.arg for x in (*a.posonlyargs, *a.args, *a.kwonlyargs,
                           *filter(None, (a.vararg, a.kwarg)))}
    shared = set()
    todo = list(fn.body) if isinstance(fn.body, list) else [fn.body]
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            out.add(n.id)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            shared.update(n.names)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            out.add(n.name)
        elif isinstance(n, (ast.FunctionDef, ast.ClassDef)):
            out.add(n.name)
            continue
        elif isinstance(n, (ast.Lambda, ast.ListComp, ast.SetComp,
                            ast.DictComp, ast.GeneratorExp)):
            continue
        todo += ast.iter_child_nodes(n)
    return out - shared


def _bound_in(fn) -> set:
    """What the function node `fn` binds for itself, as `_own_names`."""
    from formal.python_objects import _Lift          # lazy — cycle
    out, shared = set(_Lift._binds(fn)) - {getattr(fn, "name", None)}, set()
    if isinstance(fn, F.LambdaExpr):
        out.update(p[0].lstrip("*") for p in fn.params or [])
    todo = list(fn.body) if isinstance(fn.body, list) else [fn.body]
    while todo:
        n = todo.pop()
        if isinstance(n, (list, tuple)):
            todo += n
        elif hasattr(n, "__dataclass_fields__"):
            if isinstance(n, (F.GlobalStmt, F.NonlocalStmt)):
                shared.update(n.names)
            elif isinstance(n, (F.FunctionDef, F.StructDef)):
                out.add(n.name)
                continue
            elif isinstance(n, (F.LambdaExpr, F.Comprehension)):
                continue
            else:
                out.update(_Lift._binds(n))
            todo += [getattr(n, key) for key in n.__dataclass_fields__]
    return out - shared


def _through_enums(node, members):
    """`node` with each enumeration that is gone through, called or
    subscripted spelled as what does that."""
    def held(x):
        return isinstance(x, F.IdentExpr) and x.name in members

    def through(x):
        return F.IdentExpr(name=f"enum.{x.name}") if held(x) \
            else _through_enums(x, members)
    if isinstance(node, (list, tuple)):
        return type(node)(_through_enums(x, members) for x in node)
    if isinstance(node, dict):
        return {k: _through_enums(v, members) for k, v in node.items()}
    if not hasattr(node, "__dataclass_fields__"):
        return node
    if held(node):
        raise Declined("an enumeration as a value")
    if isinstance(node, (F.FunctionDef, F.LambdaExpr)):
        own = _bound_in(node)
        for key in ("param_defaults", "decorators", "params"):
            if hasattr(node, key):
                setattr(node, key, _through_enums(getattr(node, key), members))
        node.body = _through_enums(node.body, {
            k: v for k, v in members.items() if k not in own})
        return node
    if isinstance(node, F.MemberExpr) and held(node.obj):
        return node
    if isinstance(node, F.SubscriptExpr) and held(node.obj):
        return F.CallExpr(
            func=F.IdentExpr(name=f"by_name.{node.obj.name}"),
            args=[_through_enums(node.index, members)], kwargs=[],
            line=node.line, col=node.col)
    if isinstance(node, F.CallExpr):
        name = getattr(node.func, "name", None)
        if held(node.func):
            if len(node.args) != 1 and not node.kwargs:
                return node                         # what makes the members
            node.func = F.IdentExpr(name=f"by_value.{name}")
        elif name == "isinstance" and len(node.args) == 2 \
                and held(node.args[1]):
            node.args = [_through_enums(node.args[0], members), node.args[1]]
            return node
        elif name in _GO_THROUGH:
            node.args = [through(a) for a in node.args]
    elif isinstance(node, F.BinaryOp) and node.op in ("in", "not in"):
        if held(node.right):
            found = F.CallExpr(
                func=F.IdentExpr(name=f"is_in.{node.right.name}"),
                args=[_through_enums(node.left, members)], kwargs=[],
                line=node.line, col=node.col)
            return found if node.op == "in" else F.UnaryOp(
                op="not", operand=found, line=node.line, col=node.col)
    elif isinstance(node, (F.ForStmt, F.Generator)):
        node.iterable = through(node.iterable)
    for key in node.__dataclass_fields__:
        value = getattr(node, key)
        if isinstance(value, (list, tuple, dict)) \
                or hasattr(value, "__dataclass_fields__"):
            setattr(node, key, _through_enums(value, members))
    return node
