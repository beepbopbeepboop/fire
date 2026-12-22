"""STy to C (bugs/focus/GIR_type_solver.md, 2.4): the one place a solved source type becomes a C type.

This is the only mapping from the solver's lattice to a spelling. It takes the
backend's `gen` only for `_resolve_type`, which knows a struct's emitted C name.
When GIR stage 4 (one type vocabulary) lands, this returns a `mojo.ir.types.Type`
instead of a string; that changes this file only.
"""
from __future__ import annotations

from mojo.tsolve import sty


def ret_ctype(gen, t: sty.STy) -> str:
    """The C return type of a solved source type `t`."""
    k = t.kind
    if k == 'bot' or k == 'none':
        return 'void'
    if k == 'bool':
        return '_Bool'
    if k == 'float':
        return 'double'
    if k == 'str':
        return 'char *'
    if k == 'list' or k == 'tuple':
        return 'MojoList *'
    if k == 'dict':
        return 'MojoDict *'
    if k == 'set':
        return 'MojoSet *'
    if k == 'struct':
        return gen._resolve_type(t.name)
    # int, func and dyn all lower to the boxed word.
    return 'int64_t'


def none_ret_ctype(shape: str):
    """The C return type of a solved `none` answer, given the `FnSummary.none_shape`
    its return sites allow, or None when the answer is not claimed.

    `none` is a source type, not a C one: the backend emits `void` for a function
    that never produces a value and the boxed word for one whose `return` produces
    Python's `None`, and the two are not interchangeable (`_return_disagreement`
    calls `void` against a value a `conflict`, and `_is_boxable_ctype('void')` is
    False, so the backend never adopts `void`). The summarizer records which shape
    the arms allow (`FnSummary.note_return_shape`); an undecided shape claims
    nothing, and the backend's own measurement stands."""
    if shape == 'word':
        return 'int64_t'
    if shape == 'void':
        return 'void'
    return None


def value_ctype(gen, t: sty.STy) -> str:
    """The C type of a solved parameter, field or local, or '' when the solver claims nothing.

    A return may be `void`; a stored value may not, so `bot` (no value ever reaches the
    variable: no call site, no store) and `none` (only `None` reaches it, which the backend
    spells as a pointer or as the boxed word by its own rule) are NOT claimed. Every other
    kind lowers exactly as `ret_ctype` lowers it, so the two stay one table: `dyn`, `int` and
    `func` are the boxed word (a claim of `int64_t` the backend may refine, never contradict)."""
    k = t.kind
    if k == 'bot' or k == 'none':
        return ''
    return ret_ctype(gen, t)
