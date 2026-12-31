"""The `mut`-parameter copy-out fact: which `mut` parameters a function body
ASSIGNS (rebinds), so the compiled path can copy the new value back to the
caller.

Real Mojo's `mut` parameters are REFERENCES: an assignment in the callee is
visible in the caller. This codegen passes a `mut` parameter whose C value is
the thing itself BY VALUE, so a rebind in the callee (`n += 1`, `s += "y"`,
`xs = [9]`, `w.write("x")`) lands on the callee's local and the caller never
sees it -- CODEGEN_mut_value_params_are_passed_by_value.md (deleted). Container and
struct MUTATION already reaches the caller (`xs.append(..)`, `c.n += 1`: the
value is a shared pointer); only REBINDING the name needs the copy-out.

This module states that fact once, so the definition side and the call side of
any lowering cannot disagree. The lowering that landed with it is return-based
-- a rebind becomes a returned value the caller assigns back (see the section
comment below); the bug doc's out-slot copy-out stays open for the shapes that
lowering does not cover:

    assigned_mut_params(node) -> set of `mut` parameter names the body rebinds

The three rebind forms, all of which assign the parameter NAME:
  * `p = expr`             (AssignStmt with an IdentExpr target)
  * `p += expr` / `p ..=`  (AugAssignStmt with an IdentExpr target)
  * `p.write(expr)` / `p.write_string(expr)` on a String-typed `p` -- the
    codegen's string-writer arm (emit_methods._lmc_string_writer) rewrites it
    to `p = p + str(expr)`, i.e. an AssignStmt reassigning the receiver.

`self` is excluded: a method receiver is a struct pointer (mutation reaches the
caller) and `self = ...` inside `__init__` is the whole-value reinit the
AssignStmt lowering already handles -- not a value copy-out.

Nested `def`/`lambda` bodies are a SEPARATE scope and are not walked: a
closure that captures a `mut` name by reference is the `{mut}`-capture
mechanism (emit_infra._plan_mut_captured_params), not this fact, and counting
a nested scope's binding here would mint a slot the outer body never writes.
"""
import dataclasses

from fire_compiler import (AssignStmt, CallExpr, ExprStmt, FunctionDef,
                           IdentExpr, ReturnStmt, _ann_absent, _as_str)

# The method names the codegen's string-writer arm treats as "append to the
# String receiver" (emit_methods._lmc_string_writer: `write` / `write_string`).
_STRING_WRITER_METHODS = ('write', 'write_string')

# Type annotations that make a parameter a String in this codegen (`char *`),
# so `p.write(..)` rebinds it. `String`/`str` are the spellings; a bare
# `String[...]`/parameterised form is not a plain String receiver.
_STRING_ANN = ('String', 'str')


def _is_string_annotation(ann) -> bool:
    """True for a plain `String`/`str` type annotation (the string-writer
    receiver test). Anything else -- a container, a struct, an absent
    annotation -- is not."""
    if not isinstance(ann, str):
        return False
    return _as_str(ann).strip() in _STRING_ANN


def _mut_param_names(node):
    """(mut_names, string_mut_names) for a FunctionDef: the set of `mut`
    parameter names (excluding `self`), and the subset annotated String/str.
    `inout` canonicalises to `mut` in the parser, so `== 'mut'` covers it."""
    convs = getattr(node, 'param_convs', None) or {}
    mut_names = set()
    string_names = set()
    for p in (getattr(node, 'params', None) or []):
        if isinstance(p, (tuple, list)):
            pn = _as_str(p[0])
            ann = p[1] if len(p) > 1 else None
        else:
            pn = _as_str(p)
            ann = None
        if not pn or pn == 'self':
            continue
        # `*args`/`**kwargs` are packed slots, not value parameters.
        if pn.startswith('*') or pn.startswith('**'):
            continue
        if _as_str(convs.get(pn)) == 'mut':
            mut_names.add(pn)
            if _is_string_annotation(ann):
                string_names.add(pn)
    return mut_names, string_names


def _walk_own_scope(root):
    """Yield every node in the tree rooted at `root`, but do NOT descend into a
    nested FunctionDef / LambdaExpr body (a separate scope -- see the module
    docstring). The nested def/lambda node itself is yielded (so callers can
    see it exists) but its fields are not walked."""
    stack = [root]
    while stack:
        cur = stack.pop()
        if isinstance(cur, (list, tuple)):
            stack.extend(cur)
            continue
        if dataclasses.is_dataclass(cur) and not isinstance(cur, type):
            tname = type(cur).__name__
            yield cur
            if tname in ('FunctionDef', 'LambdaExpr'):
                # Separate scope: do not walk into its body/captures.
                continue
            for f in dataclasses.fields(cur):
                stack.append(getattr(cur, f.name, None))
        # Non-dataclass, non-container leaves (literals, strings) carry nothing.


def assigned_mut_params(node) -> frozenset:
    """The set of `mut` parameter names that FunctionDef `node`'s own body
    REBINDS (assigns), by any of the three forms in the module docstring.
    Empty when the function has no `mut` parameter or rebinds none of them.

    Stateless and cheap (one walk of a function body); safe to call from both
    the definition side and every call site."""
    mut_names, string_names = _mut_param_names(node)
    if not mut_names:
        return frozenset()
    assigned = set()
    for sub in _walk_own_scope(getattr(node, 'body', None) or []):
        tname = type(sub).__name__
        if tname == 'AssignStmt' or tname == 'AugAssignStmt':
            tgt = getattr(sub, 'target', None)
            if tgt is not None and type(tgt).__name__ == 'IdentExpr':
                pn = _as_str(getattr(tgt, 'name', ''))
                if pn in mut_names:
                    assigned.add(pn)
        elif tname == 'CallExpr':
            # `p.write(..)` / `p.write_string(..)` on a String-typed `mut` p:
            # the string-writer arm rebinds the receiver.
            func = getattr(sub, 'func', None)
            if func is not None and type(func).__name__ == 'MemberExpr':
                member = _as_str(getattr(func, 'member', ''))
                if member in _STRING_WRITER_METHODS:
                    obj = getattr(func, 'obj', None)
                    if obj is not None and type(obj).__name__ == 'IdentExpr':
                        pn = _as_str(getattr(obj, 'name', ''))
                        if pn in string_names:
                            assigned.add(pn)
    return frozenset(assigned)


# ── The lowering: a rebind becomes a returned value ────────────────────────
#
# `assigned_mut_params` above is the FACT; this is one way to ACT on it. The
# doc's original plan was a copy-out through a hidden per-signature out slot,
# but that slot has to be written by the callee and read back by the caller
# OUTSIDE the codegen's ownership-aware assignment path, and a String/List the
# callee rebinds to is a freshly-allocated heap object whose lifetime the
# caller's cleanup stack then does not own -- a plain `arg = slot` read-back
# double-frees or leaks it. Routing the new value through the function's
# RETURN instead uses the ordinary call-result assignment, which already
# transfers ownership correctly (the shape `test_mut_value_params.py`
# exercises end-to-end), so it is the safe lowering for the container/string
# cases.
#
# Scope (deliberately narrow -- everything else keeps today's behavior):
#   * a VOID function (no return annotation) whose own body rebinds EXACTLY
#     ONE `mut` value parameter and contains no explicit `return`;
#   * the parameter's annotation is a plain value type (Int/String/List/...).
# The function gains `return <param>` and that annotation as its return type;
# the `mut` convention is dropped (the parameter is by value either way). Each
# statement-position direct call to it with a single local IdentExpr argument
# and no kwargs/spread becomes `arg = f(arg)`.
#
# Idempotent: a lowered function now has a return annotation, so the void gate
# declines it on a second pass.

_VALUE_TYPE_BASES = frozenset({
    'Int', 'String', 'str', 'List', 'list', 'Dict', 'dict', 'Set', 'set',
    'Bool', 'bool', 'Float', 'float',
})


def _is_value_type(ann) -> bool:
    """True for a plain value-type annotation (`Int`, `String`, `List[Int]`,
    ...). The base name before any `[` is what the codegen's type map keys on;
    a non-string (an untyped parameter, an AST annotation) is not."""
    if not isinstance(ann, str):
        return False
    base = _as_str(ann).strip().split('[', 1)[0].strip()
    return base in _VALUE_TYPE_BASES


def _param_annotation(st, pname):
    """The declared type annotation of parameter `pname`, or None."""
    for p in (getattr(st, 'params', None) or []):
        if isinstance(p, (tuple, list)) and len(p) >= 1 and str(p[0]) == pname:
            return p[1] if len(p) > 1 else None
    return None


def _body_has_return(body) -> bool:
    """True when the function's OWN body (not a nested def) has any `return`
    statement. A function that already returns is left alone: its return value
    is taken, so it cannot also return the rebound parameter."""
    for sub in _walk_own_scope(body or []):
        if type(sub).__name__ == 'ReturnStmt':
            return True
    return False


def _lower_one_mut_return(st):
    """Lower FunctionDef `st` if it qualifies (see the section comment); answer
    the rebound parameter name, else None."""
    assigned = assigned_mut_params(st)
    if len(assigned) != 1:
        return None
    pname = next(iter(assigned))
    if not _ann_absent(st.return_type):
        return None
    if _body_has_return(st.body):
        return None
    ann = _param_annotation(st, pname)
    if not _is_value_type(ann):
        return None
    st.body.append(ReturnStmt(value=IdentExpr(pname), line=0, col=0))
    st.return_type = ann
    convs = dict(st.param_convs or {})
    convs[pname] = None
    st.param_convs = convs
    return pname


def _rewritable_call(val, lowered):
    """`val` is an ExprStmt's value. When it is a direct call to a lowered
    function with exactly one positional IdentExpr argument and no kwargs,
    answer the `arg = f(arg)` AssignStmt that copies the returned value back;
    else None."""
    if not isinstance(val, CallExpr) or not isinstance(val.func, IdentExpr):
        return None
    if str(val.func.name) not in lowered:
        return None
    args = val.args or []
    if len(args) != 1 or not isinstance(args[0], IdentExpr):
        return None
    if getattr(val, 'kwargs', None):
        return None
    return AssignStmt(target=args[0], value=val,
                      line=getattr(val, 'line', 0), col=getattr(val, 'col', 0))


def _rewrite_all(node, lowered):
    """Rewrite every rewritable statement-position call in the tree rooted at
    `node`, in place. ExprStmts only occur in statement lists, so recursing
    through every list and dataclass field and replacing an ExprStmt when its
    value qualifies reaches call sites at any nesting (module level, function
    bodies, if/while/for/try blocks) without touching expressions."""
    if isinstance(node, list):
        for i, item in enumerate(node):
            if isinstance(item, ExprStmt):
                new = _rewritable_call(item.value, lowered)
                if new is not None:
                    node[i] = new
            _rewrite_all(item, lowered)
    elif dataclasses.is_dataclass(node) and not isinstance(node, type):
        for f in dataclasses.fields(node):
            _rewrite_all(getattr(node, f.name, None), lowered)


def lower_mut_value_param_returns(stmts) -> None:
    """Make a `mut` value parameter's rebind reach the caller for the void-
    mutator shape (see the section comment above). Applied in place to a parsed
    module's top-level statements; idempotent. Functions/call sites that do not
    match the narrow shape are left untouched."""
    if not stmts:
        return
    # Only uniquely-named top-level functions are lowered: an overloaded name
    # makes the call-site rewrite ambiguous -- `f(x)` may bind to the overload
    # that was NOT lowered (still void), and `x = f(x)` would then store a
    # void/None word or the wrong overload's result. Rare, cheap to exclude.
    _name_count = {}
    for st in stmts:
        if isinstance(st, FunctionDef):
            _nm = str(st.name)
            _name_count[_nm] = _name_count.get(_nm, 0) + 1
    lowered = set()
    for st in stmts:
        if isinstance(st, FunctionDef) and _name_count.get(str(st.name)) == 1:
            pname = _lower_one_mut_return(st)
            if pname is not None:
                lowered.add(str(st.name))
    if lowered:
        _rewrite_all(stmts, lowered)
