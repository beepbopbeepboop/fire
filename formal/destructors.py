"""ASAP destructor calls for a local of a struct that declares `__del__`.

Mojo ends a value after its LAST USE, not at the end of its scope: with

    var d = D(3)
    print(d.a)
    print(7)

the output is `3`, `9` (the destructor), `7`. A formal build used to never call
`__del__` at all, so the destructor's effect was simply missing and the program
exited 0. This pass places the call, and it places it by writing the SAME
statement the author would have written, `d.__del__()`, into the block after the
last use. That statement is lowered by the existing method-call machinery like
any other, so there is one lowering for an explicit destructor call and an
implicit one, and this module only decides WHERE the call goes.

WHAT IS DECIDED HERE, and why each rule is a refusal rather than a guess:

* A local is a candidate when its declared type (or its constructor call) names
  a struct of THIS module that declares `__del__`. An imported struct is not a
  candidate yet: its destructor can be left out of its library
  (`formal/uncompiled.py`), so the implicit call needs that resolved first.
* The local is handled only if every mention of it after its declaration is a
  READ THROUGH ATTRIBUTE ACCESS (`d.a`, `d.method()`). A bare mention is a value
  use: a move (`d^`), an assignment into or out of it, a call argument that the
  callee may take ownership of, or a closure capture. Each of those can make the
  value's end point something other than the last textual use, so the candidate
  is left alone. A method that consumes its receiver (`owned`/`var`/`deinit`
  self) is the same kind of use and is refused the same way.
* The call goes after the top-level statement holding the last use. That
  statement must be a simple one, and the last use must be one whose value ends
  when the statement does (`_statement_end_is_exact` has the measurements). A
  last use inside a compound statement (`if`, `for`, `with`, ...), or inside a
  temporary expression that ends before the statement does, would need the call
  placed mid-statement or inside a block, which this pass does not do, so it is
  refused rather than placed late.
* No `return`, `raise`, or `break`/`continue` that leaves the enclosing block may
  sit between the declaration and the call: the destructor would be skipped by
  the early exit. (A `break`/`continue` that stays inside a loop nested in that
  range is fine.)
* Several locals ending at the same statement are destroyed in reverse order of
  declaration, which `tools/mojo run` confirms for two borrowed arguments of one
  `print`.
* A `.py` source is not handled here at all. CPython keeps a local alive until
  the frame ends, which is a different rule from Mojo's, and it belongs to its
  own change.

`insert_destructor_calls` returns the candidates it refused, with the reason, so
a caller can say what was left alone instead of leaving it silent.
"""
import dataclasses

import fire_compiler as F

DESTRUCTOR = "__del__"

# Self conventions that take the receiver away from the caller. A call through
# one of these ends the value at the call, not at the last attribute read.
_CONSUMING_SELF = frozenset({"owned", "var", "deinit"})

# Refusal reasons, named so a caller and a test can tell them apart.
BARE_USE = "bare-use"
CONSUMING_METHOD = "consuming-method"
COMPOUND_LAST_USE = "compound-last-use"
MID_STATEMENT_END = "mid-statement-end"
EARLY_EXIT = "early-exit"


def destructible_structs(structs) -> dict:
    """`{struct name: frozenset of consuming method names}` for every struct in
    `structs` that declares `__del__`.

    A struct without `__del__` is not a key, so a caller that asks `name in
    result` is asking the one question this pass needs: does a value of this
    type have a destructor to run?
    """
    out = {}
    for st in structs:
        methods = list(getattr(st, "methods", None) or [])
        if not any(getattr(m, "name", None) == DESTRUCTOR for m in methods):
            continue
        consuming = frozenset(
            m.name for m in methods
            if (getattr(m, "param_convs", None) or {}).get("self")
            in _CONSUMING_SELF)
        out[st.name] = consuming
    return out


def _declared_struct(decl, destructible):
    """The struct name a `VarDecl` gives its local, or None.

    Two spellings carry the type: an annotation (`var d: D = ...`) and a
    constructor call (`var d = D(...)`). Both name the struct directly; anything
    else (a call to a function that returns a `D`) is not a candidate.
    """
    ann = decl.type_ann
    if ann is not None:
        name = ann if isinstance(ann, str) else getattr(ann, "name", None)
        if name in destructible:
            return name
    value = decl.value
    if isinstance(value, F.CallExpr) and isinstance(value.func, F.IdentExpr):
        if value.func.name in destructible:
            return value.func.name
    return None


def _walk(node):
    """Every AST node under `node`, including `node` itself."""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
            continue
        if not dataclasses.is_dataclass(cur) or isinstance(cur, type):
            continue
        yield cur
        for f in dataclasses.fields(cur):
            stack.append(getattr(cur, f.name))


def _mentions(node, name):
    """True if `name` occurs anywhere under `node`."""
    return any(isinstance(n, F.IdentExpr) and n.name == name for n in _walk(node))


def _has_bare_use(node, name):
    """True if `name` is used under `node` other than as the object of an
    attribute access (`name.attr`), which is the only read this pass accepts."""
    if isinstance(node, (list, tuple)):
        return any(_has_bare_use(x, name) for x in node)
    if not dataclasses.is_dataclass(node) or isinstance(node, type):
        return False
    if isinstance(node, F.MemberExpr) and isinstance(node.obj, F.IdentExpr) \
            and node.obj.name == name:
        return False
    if isinstance(node, F.IdentExpr) and node.name == name:
        return True
    return any(_has_bare_use(getattr(node, f.name), name)
               for f in dataclasses.fields(node))


def _consuming_call(node, name, consuming):
    """True if `node` calls a consuming method on the local `name` itself
    (`name.m()` with `m` in `consuming`), not on some other object's `m`."""
    for n in _walk(node):
        if isinstance(n, F.CallExpr) and isinstance(n.func, F.MemberExpr) \
                and n.func.member in consuming \
                and isinstance(n.func.obj, F.IdentExpr) \
                and n.func.obj.name == name:
            return True
    return False


def _has_early_exit(stmts):
    """True if `stmts` contain a `return`/`raise`, or a `break`/`continue` that
    would leave the block they are in (one not nested in a loop of its own)."""
    def visit(node, in_loop):
        if isinstance(node, (list, tuple)):
            return any(visit(x, in_loop) for x in node)
        if not dataclasses.is_dataclass(node) or isinstance(node, type):
            return False
        if isinstance(node, (F.ReturnStmt, F.RaiseStmt)):
            return True
        if isinstance(node, (F.BreakStmt, F.ContinueStmt)) and not in_loop:
            return True
        loop = in_loop or isinstance(node, (F.WhileStmt, F.ForStmt))
        return any(visit(getattr(node, f.name), loop)
                   for f in dataclasses.fields(node))
    return visit(stmts, False)


_SIMPLE = (F.ExprStmt, F.AssignStmt, F.AugAssignStmt, F.VarDecl, F.PassStmt)


def _destructor_call(name, line, col):
    """`name.__del__()` as the statement the author would have written."""
    return F.ExprStmt(
        value=F.CallExpr(func=F.MemberExpr(obj=F.IdentExpr(name=name, line=line,
                                                           col=col),
                                           member=DESTRUCTOR,
                                           line=line, col=col),
                         args=[], line=line, col=col),
        line=line, col=col)


def _member_uses(node, name):
    """Every `name.attr` MemberExpr under `node`, the only shape `_has_bare_use`
    lets through."""
    return [n for n in _walk(node)
            if isinstance(n, F.MemberExpr) and isinstance(n.obj, F.IdentExpr)
            and n.obj.name == name]


def _statement_end_is_exact(stmt, name):
    """True if the value of `name` really ends when `stmt` ends, so the call may
    go after it.

    Mojo ends a value at its last use, and a use is only a statement's END when
    the value is borrowed into a call that runs last in the statement. Measured
    against `tools/mojo run`:

        print(d.a)          -> 3, then __del__  (d.a is borrowed into print)
        print(x.a + y.a)    -> __del__ x, __del__ y, then 3  (a temporary ends
                               the value before the call runs)
        print(q.get())      -> __del__, then 60  (same, through a method call)

    So a use counts as the statement's end only when it is the receiver or a
    direct positional argument of the statement's own top-level call, or when
    the statement is a plain assignment or declaration with no call in it. Any
    other use (a use inside a nested expression, or beside a call that runs
    after it) ends mid-statement, which this pass cannot place, so it refuses.
    """
    if isinstance(stmt, F.ExprStmt) and isinstance(stmt.value, F.CallExpr):
        top = stmt.value
        exact = {id(a) for a in top.args if isinstance(a, F.MemberExpr)}
        if isinstance(top.func, F.MemberExpr):
            exact.add(id(top.func))
        return all(id(m) in exact for m in _member_uses(stmt, name))
    if isinstance(stmt, (F.AssignStmt, F.AugAssignStmt, F.VarDecl, F.PassStmt)):
        return not any(isinstance(n, F.CallExpr) for n in _walk(stmt))
    return False


def _plan(stmts, i, name, consuming):
    """Where the call for the local declared at `stmts[i]` goes, as an index `k`
    such that the call follows `stmts[k]`; or `(None, reason)` if refused."""
    k = i
    for j in range(i + 1, len(stmts)):
        if _mentions(stmts[j], name):
            k = j
    for j in range(i + 1, k + 1):
        if _has_bare_use(stmts[j], name):
            return None, BARE_USE
        if _consuming_call(stmts[j], name, consuming):
            return None, CONSUMING_METHOD
    if not isinstance(stmts[k], _SIMPLE):
        return None, COMPOUND_LAST_USE
    if k > i and not _statement_end_is_exact(stmts[k], name):
        return None, MID_STATEMENT_END
    if _has_early_exit(stmts[i + 1:k + 1]):
        return None, EARLY_EXIT
    return k, None


def _block(stmts, destructible, refused, enabled):
    """Place the calls for one statement list, and recurse into the blocks it
    holds. Returns the (possibly new) list."""
    # Nested blocks first, on the statements as written, so their own
    # declarations are settled before this block's indices are computed.
    for s in stmts:
        for attr in ("then_body", "body", "else_body", "finally_body"):
            if hasattr(s, attr) and isinstance(getattr(s, attr), list):
                setattr(s, attr, _block(getattr(s, attr), destructible,
                                        refused, enabled))
        if isinstance(s, F.IfStmt):
            # `elifs` is a list of `(condition, body)` pairs.
            # (`then_body`/`else_body` are handled by the loop above.)
            s.elifs = [(c, _block(b, destructible, refused, enabled))
                       if isinstance(b, list) else (c, b)
                       for c, b in (s.elifs or [])]

    if not enabled:
        return stmts
    # `after[k]` is the locals whose call goes after stmts[k], in declaration
    # order; they are emitted in reverse below.
    after = {}
    for i, s in enumerate(stmts):
        if not isinstance(s, F.VarDecl):
            continue
        cls = _declared_struct(s, destructible)
        if cls is None:
            continue
        k, reason = _plan(stmts, i, s.name, destructible[cls])
        if k is None:
            refused.append((s.name, cls, reason))
            continue
        after.setdefault(k, []).append((s.name, s.line, s.col))
    if not after:
        return stmts
    out = []
    for i, s in enumerate(stmts):
        out.append(s)
        for name, line, col in reversed(after.get(i, [])):
            out.append(_destructor_call(name, line, col))
    return out


def insert_destructor_calls(body, destructible, enabled=True):
    """Insert the `__del__` calls into a function body, in place.

    `body` is the function's statement list; nested blocks are changed through
    the statements that hold them. Returns the refused candidates as
    `(local, struct, reason)` triples, so a caller can report what was left
    alone. `enabled=False` is the `.py` source case, which is not handled here.
    """
    refused = []
    if not destructible:
        return refused
    body[:] = _block(body, destructible, refused, enabled)
    return refused
