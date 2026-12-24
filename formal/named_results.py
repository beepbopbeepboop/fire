"""Mojo's named result, `def f(a: Int, out r: T)`, as an ordinary return value.

`r` is not a parameter. The caller writes `f(1)` and is handed `r`; the body
fills it and a bare `return` (or falling off the end) hands it back. Both
emitters, the manifest and every importer read a signature as "parameters, then
a return type", so the declaration is put in that form where a source is parsed,
once, before anything reads it:

    def f(a: Int) -> T:
        var r: T
        ...
        return r

A body whose only mention of `r` is a closing `r = e` becomes `return e`.

A constructor's `out self` is not a named result and is left alone.

The stdlib also names types through a result: `type_of(result)` is the declared
type, and `std/memory/memory.mojo::_malloc` goes on to
`type_of(result).T._mlir_type`, the bare address inside an
`Optional[Pointer[…]]`. An address is never 0, so `None` is the word 0
(`model.optional_none_word`) and the two types are one representation. That is
why the source may reinterpret one as the other, and why a local alias of the
bare type can be read as the `Optional` here.
"""

import copy
import dataclasses
import re

import fire_compiler as F

from formal import model as M


def _type_expression(text: str):
    """The expression `text` spells as a type, or None."""
    try:
        parsed = F.Parser(F.py_tokenize(f"x = {text}\n")).parse_module()
    except (SyntaxError, RuntimeError):
        return None
    if len(parsed) == 1 and isinstance(parsed[0], F.AssignStmt):
        return parsed[0].value
    return None


def _rewrite(node, answer):
    """Replace every node under `node` that `answer(node)` has a node for.

    Mutates in place and returns what `node` itself becomes. A replacement is
    not descended into, so `answer` stops the walk by returning `node`."""
    if isinstance(node, list):
        node[:] = [_rewrite(item, answer) for item in node]
        return node
    if isinstance(node, tuple):
        return tuple(_rewrite(item, answer) for item in node)
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return node
    new = answer(node)
    if new is not None:
        return new
    for f in dataclasses.fields(node):
        value = getattr(node, f.name)
        if isinstance(value, (list, tuple)) or dataclasses.is_dataclass(value):
            setattr(node, f.name, _rewrite(value, answer))
    return node


def _same_type(a, b) -> bool:
    """Whether two parsed types are written alike, positions aside."""
    if type(a) is not type(b):
        return False
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(map(_same_type, a, b))
    if dataclasses.is_dataclass(a):
        return all(_same_type(getattr(a, f.name), getattr(b, f.name))
                   for f in dataclasses.fields(a)
                   if f.name not in ("line", "col"))
    return a == b


def _is_type_of(node, name: str) -> bool:
    return (isinstance(node, F.CallExpr) and not node.kwargs
            and isinstance(node.func, F.IdentExpr)
            and node.func.name == "type_of" and len(node.args) == 1
            and isinstance(node.args[0], F.IdentExpr)
            and node.args[0].name == name)


def _mentions(body, name: str) -> int:
    return sum(isinstance(n, F.IdentExpr) and n.name == name
               for n in M.iter_nodes(body))


def _returns_name(stmts: list, name: str) -> None:
    """Every bare `return` of this body hands back `name`."""
    def answer(node):
        if isinstance(node, (F.FunctionDef, F.LambdaExpr, F.StructDef)):
            return node
        if isinstance(node, F.ReturnStmt) and node.value is None:
            node.value = F.IdentExpr(name=name, line=node.line, col=node.col)
            return node
        return None
    _rewrite(stmts, answer)


def _is_stub(body: list) -> bool:
    """A declaration without a body: `...`, `pass` or a docstring alone."""
    return all(isinstance(s, F.PassStmt) or (
        isinstance(s, F.ExprStmt)
        and type(s.value).__name__ in ("StringLiteral", "EllipsisLiteral"))
        for s in body)


def _lower_named_result(fn) -> None:
    convs = fn.param_convs or {}
    outs = [p for p in fn.params or ()
            if convs.get(p[0]) == "out" and p[0] != "self"]
    if len(outs) != 1 or fn.return_type or fn.is_generator:
        return
    name, ann = outs[0]
    if not isinstance(ann, str) or not ann.strip():
        return
    ann = ann.strip()
    fn.params = [p for p in fn.params if p[0] != name]
    fn.param_convs = {k: v for k, v in convs.items() if k != name}
    if name in (fn.kwonly or ()):
        fn.kwonly = [k for k in fn.kwonly if k != name]
    fn.return_type = ann
    body = fn.body
    if not body or _is_stub(body):
        return
    if _type_expression(ann) is not None:
        _rewrite(body, lambda node: _type_expression(ann)
                 if _is_type_of(node, name) else None)
        spelled = re.compile(rf"\btype_of\(\s*{re.escape(name)}\s*\)")
        for node in M.iter_nodes(body):
            if isinstance(node, F.VarDecl) and isinstance(node.type_ann, str):
                node.type_ann = spelled.sub(lambda _m: ann, node.type_ann)
    last = body[-1]
    at = {"line": getattr(last, "line", 0), "col": getattr(last, "col", 0)}
    if isinstance(last, F.AssignStmt) and isinstance(last.target, F.IdentExpr) \
            and last.target.name == name and _mentions(body, name) == 1 \
            and not any(isinstance(n, F.ReturnStmt)
                        for n in M.iter_nodes(body)):
        body[-1] = F.ReturnStmt(value=last.value, **at)
        return
    _returns_name(body, name)
    if not isinstance(last, (F.ReturnStmt, F.RaiseStmt)):
        body.append(F.ReturnStmt(value=F.IdentExpr(name=name, **at), **at))
    body.insert(0, F.VarDecl(name=name, type_ann=ann, value=None,
                             line=fn.line, col=fn.col))


def _optional_address_type(node):
    """`(X, its text)` for `X.T._mlir_type`, `X` an optional pointer type, or
    None. The text is None when `X` does not say what it points at.

    The text keeps the first argument only: what is pointed at. The others are
    an origin and an address space, which no word here carries."""
    if not (isinstance(node, F.MemberExpr) and node.member == "_mlir_type"
            and isinstance(node.obj, F.MemberExpr) and node.obj.member == "T"
            and isinstance(node.obj.obj, F.SubscriptExpr)
            and isinstance(node.obj.obj.obj, F.IdentExpr)):
        return None
    optional = node.obj.obj
    base = optional.obj.name
    first = optional.index
    if isinstance(first, F.TupleExpr) and first.elements:
        first = first.elements[0]
    if base == "Optional":
        if not (isinstance(first, F.SubscriptExpr)
                and isinstance(first.obj, F.IdentExpr)
                and first.obj.name in M.POINTER_TYPE_CTORS):
            return None
    elif base != "OptionalPointer":
        return None
    text = M.type_expr_text(first)
    return optional, None if text is None else f"{base}[{text}]"


def _bitcast_source(node):
    """`(x, T)` for `Pointer(to=x).unsafe_bitcast[T]()[]`, else None."""
    if not (isinstance(node, F.SubscriptExpr)
            and isinstance(node.index, F.IntLiteral) and node.index.value == 0
            and isinstance(node.obj, F.CallExpr)
            and not node.obj.args and not node.obj.kwargs
            and isinstance(node.obj.func, F.SubscriptExpr)
            and isinstance(node.obj.func.obj, F.MemberExpr)
            and node.obj.func.obj.member == "unsafe_bitcast"):
        return None
    made = node.obj.func.obj.obj
    if not (isinstance(made, F.CallExpr) and isinstance(made.func, F.IdentExpr)
            and made.func.name == "Pointer" and not made.args
            and len(made.kwargs) == 1 and made.kwargs[0][0] == "to"
            and isinstance(made.kwargs[0][1], F.IdentExpr)):
        return None
    return made.kwargs[0][1], node.obj.func.index


def _lower_optional_address_aliases(fn) -> None:
    """`comptime A = <Optional pointer>.T._mlir_type`, and the bit-cast between
    the two, over names whose types this function declares."""
    if not any(isinstance(n, F.MemberExpr) and n.member == "_mlir_type"
               for n in M.iter_nodes(fn.body)):
        return
    declared = {}
    for name, ann in fn.params or ():
        written = _type_expression(ann) if isinstance(ann, str) else None
        if written is not None:
            declared[name] = written
            _rewrite(fn.body, lambda node: copy.deepcopy(written)
                     if _is_type_of(node, name) else None)
    typed = [n for n in M.iter_nodes(fn.body) if isinstance(n, F.VarDecl)]
    aliases = {}
    for stmt in M.iter_nodes(fn.body):
        if isinstance(stmt, F.ComptimeVarStmt):
            optional = _optional_address_type(stmt.value)
            if optional is not None and (optional[1] is not None or not any(
                    n.type_ann == stmt.target for n in typed)):
                aliases[stmt.target] = optional
    if not aliases:
        return
    for node in typed:
        if node.type_ann in aliases:
            declared[node.name], node.type_ann = aliases[node.type_ann]

    def bare(written):
        return aliases[written.name][0] if isinstance(written, F.IdentExpr) \
            and written.name in aliases else written

    def answer(node):
        if isinstance(node, F.ComptimeVarStmt) and node.target in aliases:
            return F.PassStmt(line=node.line, col=node.col)
        cast = _bitcast_source(node)
        if cast is not None and cast[0].name in declared \
                and _same_type(declared[cast[0].name], bare(cast[1])):
            return cast[0]
        if isinstance(node, F.IdentExpr) and node.name in aliases:
            return copy.deepcopy(aliases[node.name][0])
        return None
    _rewrite(fn.body, answer)


_LITERALS = (F.IntLiteral, F.FloatLiteral, F.StringLiteral, F.BoolLiteral,
             F.NoneLiteral)
_PLAIN = (F.AssignStmt, F.AugAssignStmt, F.MultiAssignStmt, F.VarDecl)


def _state_defaults(stmts: list) -> None:
    """`def f(x, k=STEP)`, with `STEP` the literal it is given above.

    A caller fills a default in, and the caller may be another module, where
    `STEP` is no name of its own."""
    asked = [(at, fn, name, value.name) for at, fn in enumerate(stmts)
             if isinstance(fn, F.FunctionDef)
             for name, value in (fn.param_defaults or {}).items()
             if isinstance(value, F.IdentExpr)]
    if not asked:
        return
    rebound = {name for node in M.iter_nodes(stmts)
               if isinstance(node, F.GlobalStmt) for name in node.names}
    for at, fn, param, name in asked:
        given = [(i, s) for i, s in enumerate(stmts)
                 if isinstance(s, _PLAIN) and name in M.stmt_bound_names([s])]
        if len(given) != 1 or name in rebound or given[0][0] > at:
            continue
        value = getattr(given[0][1], "value", None)
        number = value.operand if isinstance(value, F.UnaryOp) \
            and value.op == "-" else value
        if not isinstance(given[0][1], F.AssignStmt) \
                or not isinstance(given[0][1].target, F.IdentExpr) \
                or not isinstance(number, _LITERALS) \
                or any(getattr(s, "name", None) == name
                       or not isinstance(s, (*_PLAIN, F.FunctionDef,
                                             F.StructDef, F.ExprStmt))
                       and repr(name) in repr(s) for s in stmts):
            continue
        fn.param_defaults[param] = copy.deepcopy(value)


def _name_default_lambdas(stmts: list) -> None:
    """`def f(x, g=lambda k: k + 1)`, with the lambda a function of the module.

    It is made where the `def` stands, once, and a caller that leaves `g` out
    needs a function it can name. In place."""
    taken = None
    out = []
    for s in stmts:
        for fn in M.struct_methods(s) if isinstance(s, F.StructDef) else (
                [s] if isinstance(s, F.FunctionDef) else []):
            for param, value in list((fn.param_defaults or {}).items()):
                if not isinstance(value, F.LambdaExpr) \
                        or isinstance(value.body, list):
                    continue
                if isinstance(s, F.StructDef) and M.free_names_in_lambda(
                        value) & {getattr(x, "name", None) for x in s.fields}:
                    continue            # a name of the class body
                if taken is None:
                    taken = {n.name for n in M.iter_nodes(stmts)
                             if isinstance(n, (F.IdentExpr, F.FunctionDef,
                                               F.StructDef))}
                name = f"{fn.name.strip('_')}_{param}_default"
                while name in taken:
                    name += "_"
                taken.add(name)
                made = F.Parser(F.py_tokenize("def f():\n    return 0\n")) \
                    .parse_module()[0]
                given = list(getattr(value, "param_types", None) or ())
                made.name, made.line, made.col = name, value.line, value.col
                for i, (p, default) in enumerate(value.params or ()):
                    made.params.append((p, given[i] if i < len(given)
                                        else None))
                    if default is not None:
                        made.param_has_default[p] = True
                        made.param_defaults[p] = default
                made.body[0].value = value.body
                made.body[0].line, made.body[0].col = value.line, value.col
                out.append(made)
                fn.param_defaults[param] = F.IdentExpr(
                    name=name, line=value.line, col=value.col)
        out.append(s)
    stmts[:] = out


def lower_named_results(stmts: list) -> list:
    """`stmts`, with every named result an ordinary return. In place."""
    _state_defaults(stmts)
    _name_default_lambdas(stmts)
    for node in list(M.iter_nodes(stmts)):
        if isinstance(node, F.FunctionDef):
            _lower_named_result(node)
            _lower_optional_address_aliases(node)
    return stmts
