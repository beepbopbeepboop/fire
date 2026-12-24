"""Static `*` spread expansion for call argument lists: a leaf module.

`f(*[a, b])` and `f(*(a, b))` have a compile-time arity and are exactly the
argument list `f(a, b)`. This module holds the one implementation of that
expansion.

It is a LEAF on purpose. Its only imports are the AST node classes and
`_as_str` from `fire_compiler`. The callers that need it at THEIR top level
(`cross_module.py`, `infra_infer.py`) sit on an import cycle through
`calls_shared.py` -> `funcs_shared.py` -> `cross_module.py`, so importing the
helper from `calls_shared` would fail with a partially-initialised module
whenever one of them is entered first. Keeping the helper here, with no
middle-tier imports, removes that edge. `calls_shared` re-imports the name so
every existing `from mojo.middle.calls_shared import expand_static_star_call_args`
keeps working; it is still one definition.
"""
from __future__ import annotations

from fire_compiler import UnaryOp, ListExpr, TupleExpr, _as_str


def _static_star_elements(node):
    """The element NODES a `*` spread of a list/tuple LITERAL contributes, or
    None when the operand's arity is not a compile-time fact here.

    A literal that itself contains a `*` element (`f(*[1, *xs])`) is
    equivalent to writing `f(1, *xs)`; the nested spread is returned as an
    element and flattened recursively by the caller."""
    if not isinstance(node, UnaryOp) or _as_str(node.op) != '*':
        return None
    _op = node.operand
    if not isinstance(_op, (ListExpr, TupleExpr)):
        return None
    return getattr(_op, 'elements', None)


def expand_static_star_call_args(args: list) -> list:
    """`args` with every statically sized `*` spread replaced in place by its
    element NODES (`f(*[1, *[2, 3]])` becomes `[1, 2, 3]`). A spread whose
    arity is a runtime fact is returned as-is. Returns `args` itself when
    nothing expanded.

    The one implementation of the expansion: the container-method lowerings
    (`emit_methods._method_call_args`) call it, because a method callee takes
    a path the free-function entry points do not cover and would otherwise
    lower the spread NODE as a single argument (`"-".join(*[["a", "b"]])`,
    `xs.append(*[2])`)."""
    out = []
    _changed = False
    for a in args:
        els = _static_star_elements(a)
        if els is None:
            out.append(a)
            continue
        _changed = True
        for el in expand_static_star_call_args(els):
            out.append(el)
    return out if _changed else args
