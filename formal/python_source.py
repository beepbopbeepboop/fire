"""What Python's own parser says of a program that the tree of this one leaves
out, for `formal/python_objects.py`.

`completed` puts it into the tree: the cause of a `raise`, and the methods the
decorator `dataclass` writes. `kept_whole` is whether nothing else is lost."""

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
_SAID_ONLY = ("typing", "__future__")


class Declined(Exception):
    """Not compiled by `formal/python_objects.py`; the text says what."""


def parsed(source) -> list:
    return F.Parser(F.py_tokenize(source)).parse_module()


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
                isinstance(t, ast.Name) for t in (
                    node.type.elts if isinstance(node.type, ast.Tuple)
                    else [node.type] if node.type else [])):
            return False
    # The `/` of a parameter list is left out. It is only seen by a call that
    # has one of the names before it, and `**` may have any.
    return not by_position or not (named & by_position or None in named)


def completed(source) -> tuple:
    """The statements of `source`, with what is left out of them, and what does
    to an expression in a string what was done to those."""
    from formal import python_modules                # lazy — cycle
    tree, stmts = ast.parse(source), parsed(source)
    _with_causes(stmts, tree, source)
    stmts = _with_dataclasses(stmts, tree, source)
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
