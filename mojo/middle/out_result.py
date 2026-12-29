"""A pointer-typed `out` result, lowered to an ordinary pointer return.

`def f(out result: Pointer[T, ...])` hands the caller a pointer RESULT, not an
object to fill: the body assigns the pointer and the caller uses the value.
Lowered here to `def f() -> Pointer[T, ...]` whose `result = e` statements are
`return e`, so the definer, its importers and every call site agree on one
shape (no out parameter, so no overload suffix to hash).

Applied in place to a parsed module's top-level statements; idempotent (a
lowered function has no out parameter left). A function this does not handle
(two out parameters, the name read in an expression, a method) is left alone.
The one other shape handled is `_lower_built_out_result`'s.
"""
import dataclasses

from fire_compiler import (AssignStmt, CallExpr, FunctionDef, IdentExpr,
                          Parser, ReturnStmt, py_tokenize)

_POINTER_HEADS = ('Pointer[', 'UnsafePointer[')


def _is_pointer_annotation(t) -> bool:
    return isinstance(t, str) and t.strip().startswith(_POINTER_HEADS)


def _reads_name(node, name: str) -> bool:
    """True when NAME is read anywhere in NODE other than as a plain assignment target."""
    if isinstance(node, IdentExpr):
        return str(node.name) == name
    if isinstance(node, AssignStmt) and isinstance(node.target, IdentExpr) \
            and str(node.target.name) == name:
        return _reads_name(node.value, name)
    if isinstance(node, list):
        return any(_reads_name(x, name) for x in node)
    if isinstance(node, tuple):
        return any(_reads_name(x, name) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_reads_name(getattr(node, f.name), name) for f in dataclasses.fields(node))
    return False


def _to_returns(stmts, name: str):
    """Rewrite `name = e` to `return e` in a statement list, in place."""
    for i, st in enumerate(stmts):
        if isinstance(st, AssignStmt) and isinstance(st.target, IdentExpr) \
                and str(st.target.name) == name:
            stmts[i] = ReturnStmt(value=st.value, line=getattr(st, 'line', 0),
                                  col=getattr(st, 'col', 0))
        elif isinstance(st, list):
            _to_returns(st, name)
        elif dataclasses.is_dataclass(st) and not isinstance(st, type):
            for f in dataclasses.fields(st):
                v = getattr(st, f.name)
                if isinstance(v, list):
                    _to_returns(v, name)
                elif dataclasses.is_dataclass(v) and not isinstance(v, type):
                    _to_returns([v], name)


def _pointee(annotation: str) -> str:
    """`Pointer[T, ...]` / `UnsafePointer[T]` -> `T` (text, no origin/space args)."""
    inner = annotation.split('[', 1)[1].rsplit(']', 1)[0]
    return inner.split(',', 1)[0].strip()


def _spelled_as(call, annotation: str):
    """`Box(x)` built into an `r: Box[Int]` is `Box[Int](x)`: the annotation
    names the instance, which the arguments alone may not."""
    if not (isinstance(call, CallExpr) and isinstance(call.func, IdentExpr)
            and str(call.func.name) == annotation.split('[', 1)[0].strip()):
        return call
    spelled = Parser(py_tokenize(annotation)).parse_module()[0].value
    return dataclasses.replace(call, func=spelled)


def _lower_built_out_result(fs, i: int, name: str, annotation: str) -> None:
    """`def f(out r: Box[T], ...)` whose body builds the object in its last
    statement (`r = Box(...)`) and names `r` nowhere else is
    `def f(...)` returning that value -- the stdlib's `_make_node`. No return
    annotation is written: `Box[T]` maps to a bare word, while the body's
    value is the struct pointer the defining unit infers and reports to its
    callers (monomorphize.defined_return_ctype).

    Only a PARAMETRIC annotation: a plain struct name is the caller-allocates
    shape (emit_calls._lower_out_param_call)."""
    body = fs.body
    if not body:
        return
    last = body[-1]
    if not (isinstance(last, AssignStmt) and isinstance(last.target, IdentExpr)
            and str(last.target.name) == name):
        return
    if _reads_name(last.value, name) or any(_mentions_name(st, name) for st in body[:-1]):
        return
    body[-1] = ReturnStmt(value=_spelled_as(last.value, annotation), line=getattr(last, 'line', 0),
                          col=getattr(last, 'col', 0))
    _drop_out_param(fs, i, name, None)


def _mentions_name(node, name: str) -> bool:
    """True when NAME is read or assigned anywhere in NODE."""
    if isinstance(node, IdentExpr):
        return str(node.name) == name
    if isinstance(node, (list, tuple)):
        return any(_mentions_name(x, name) for x in node)
    if dataclasses.is_dataclass(node) and not isinstance(node, type):
        return any(_mentions_name(getattr(node, f.name), name) for f in dataclasses.fields(node))
    return False


def _drop_out_param(fs, i: int, name: str, return_type) -> None:
    fs.params = [p for j, p in enumerate(fs.params) if j != i]
    fs.param_convs = {k: v for k, v in (fs.param_convs or {}).items() if k != name}
    fs.return_type = return_type
    # The walk memo caches each node's walk: a rewritten function must be dropped
    # from it, or a later walk sees the pre-rewrite body.
    from mojo.middle.exprtypes import _walk_ast_invalidate
    _walk_ast_invalidate(fs)


def lower_pointer_out_results(stmts) -> None:
    # A struct value and a pointer to one are the same C pointer here, so a
    # pointee that is a plain struct defined in this module is returned AS that
    # struct: the importer then resolves the name and registers its layout, which
    # a `Pointer[T]` annotation does not trigger. Non-struct pointees keep the
    # pointer annotation.
    _structs = {str(st.name) for st in stmts or []
                if type(st).__name__ == 'StructDef' and not getattr(st, 'bracket_params', None)}
    for fs in stmts or []:
        if not isinstance(fs, FunctionDef) or fs.return_type:
            continue
        convs = fs.param_convs or {}
        outs = [(i, p) for i, p in enumerate(fs.params or [])
                if convs.get(str(p[0])) == 'out']
        if len(outs) != 1:
            continue
        i, (pname, ptype) = outs[0]
        name = str(pname)
        if not _is_pointer_annotation(ptype):
            if isinstance(ptype, str) and '[' in ptype:
                _lower_built_out_result(fs, i, name, ptype)
            continue
        if _reads_name(fs.body, name):
            continue
        _inner = _pointee(ptype)
        _to_returns(fs.body, name)
        _drop_out_param(fs, i, name, _inner if _inner in _structs else ptype)
