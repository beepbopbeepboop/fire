#!/usr/bin/env python3
"""Regression: `module_gen`'s returned-literal `None` test goes through the
one predicate, `is_none_literal_expr`.

Split from bugs/focus/GIR_selfhost_worklist-part4-part3-part3.md (its part 1).
`mojo/middle/exprtypes.is_none_literal_expr` is the ONE literal-`None`
predicate (d6c9a9042 routed emit_exprs/emit_infra/resolve_shared through it),
but `mojo/backend_gimple/module_gen.py` was missed: three raw
`TypeLattice.is_none_type(<node>.name)` reads remained on the returned-literal
kinds path -- `_list_literal_slot_kinds` (the long-form slot spelling),
`_returns_kinds_valued` (the heterogeneous test), and the generator-API
return scan. On the self-hosted compiled path `<node>.name` is an int64_t
handle that only reads as its text through the backend's static `str` view
(`fire_compiler._as_str` in `exprtypes`), so the raw read compares the handle
with 'None' and answers False: a `None` slot is spelled 'int' instead of
'none', and `return [None, 2]` is not even recognized as mixed-kind.

This test models the compiled path the way
`test_gir_selfhost_worklist_part4_part3_part3.py` models `_bool_valued`: it
installs a normalizing stand-in for `_as_str` in `module_gen` and in
`exprtypes`, hands the real `_list_literal_slot_kinds` /
`_returns_kinds_valued` an erased-name `IdentExpr`, and asserts
['none', 'int'] / True. That half FAILS on the unfixed tree. It then runs
the reference controls on the real identity views, and AST-walks
`module_gen.py` for any surviving raw node-name `is_none_type` read.

No build, no SELFHOST_OUT, no gcc: it imports the modules and calls the two
functions on hand-built AST nodes. The end-to-end compiled verdict is part
3's (`SELFHOST_OUT=<built dir> python3
test_gir_selfhost_worklist_part4_part3.py`).

Run: python3 test_gir_selfhost_worklist_part4_part3_part3_part1.py
"""
import ast
import contextlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from fire_compiler import IdentExpr, IntLiteral, ListExpr, NoneLiteral  # noqa: E402
from mojo.backend_gimple import module_gen  # noqa: E402
from mojo.middle import exprtypes  # noqa: E402

FAILURES: list = []


def check(label: str, got, want) -> None:
    if got != want:
        FAILURES.append(f"{label}: got {got!r}, want {want!r}")


class _Gen:
    """Minimal stand-in for GimpleGen: only `_quick_type`, the fallthrough
    every element no arm claims lands on (the part3_part3 model's shape)."""

    def _quick_type(self, node):
        return 'int64_t'


class _Erased:
    """A name the compiled backend erased to an int64 handle: it only reads
    as its text through the backend's static str view."""

    __slots__ = ('text',)

    def __init__(self, text: str):
        self.text = text


def _compiled_str_view(v):
    """The compiled backend's static str view: an erased handle normalizes
    to its text; a value already in text form passes through."""
    if isinstance(v, _Erased):
        return v.text
    return v


@contextlib.contextmanager
def _compiled_path_views():
    """Install the normalizing view in both modules that touch the key:
    `module_gen._as_str` (the kinds paths' own reads) and `exprtypes._as_str`
    (the shared predicate's bare-name arm) are separate module bindings of
    the same function."""
    saved = (exprtypes._as_str, module_gen._as_str)
    exprtypes._as_str = _compiled_str_view
    module_gen._as_str = _compiled_str_view
    try:
        yield
    finally:
        exprtypes._as_str, module_gen._as_str = saved


def _literal(first):
    return ListExpr([first, IntLiteral(2)])


def _raw_name_reads(path):
    """Lines in `path` where `is_none_type` is fed a raw node `.name` read
    (`is_none_type(<expr>.name)` or `is_none_type(getattr(<expr>, 'name',
    ...))`). A `_as_str(<expr>.name)` argument is a Call, not an Attribute,
    and is the predicate's own spelled-out form, so it is not flagged."""
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), path)
    hits = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (isinstance(func, ast.Attribute) and func.attr == 'is_none_type'):
            continue
        if not node.args:
            continue
        arg = node.args[0]
        raw = isinstance(arg, ast.Attribute) and arg.attr == 'name'
        if isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) \
                and arg.func.id == 'getattr' and len(arg.args) >= 2 \
                and isinstance(arg.args[1], ast.Constant) \
                and arg.args[1].value == 'name':
            raw = True
        if raw:
            hits.append(node.lineno)
    return hits


def main() -> int:
    gen = _Gen()

    # The compiled-path model: an erased 'None' name. Before the fix the raw
    # handle read answers False ('int' slot / not heterogeneous); through
    # the one predicate both answers flip to the reference ones.
    with _compiled_path_views():
        erased_none = _literal(IdentExpr(_Erased('None')))
        check("compiled: _list_literal_slot_kinds spells the None slot 'none'",
              module_gen._list_literal_slot_kinds(gen, erased_none),
              ['none', 'int'])
        check("compiled: _returns_kinds_valued sees [None, 2] as mixed-kind",
              module_gen._returns_kinds_valued(gen, erased_none), True)
        check("compiled: predicate accepts the erased None",
              exprtypes.is_none_literal_expr(IdentExpr(_Erased('None'))), True)

    # Reference controls: the real identity views, unchanged by the fix.
    plain_none = _literal(IdentExpr('None'))
    check("reference: plain 'None' slot kinds",
          module_gen._list_literal_slot_kinds(gen, plain_none),
          ['none', 'int'])
    check("reference: plain 'None' is mixed-kind",
          module_gen._returns_kinds_valued(gen, plain_none), True)
    not_none = _literal(IdentExpr('x'))
    check("reference: 'x' slot kinds stay 'int'",
          module_gen._list_literal_slot_kinds(gen, not_none),
          ['int', 'int'])
    check("reference: 'x' is not mixed-kind",
          module_gen._returns_kinds_valued(gen, not_none), False)
    none_literal = _literal(NoneLiteral())
    check("reference: NoneLiteral slot kinds",
          module_gen._list_literal_slot_kinds(gen, none_literal),
          ['none', 'int'])
    check("reference: NoneLiteral is mixed-kind",
          module_gen._returns_kinds_valued(gen, none_literal), True)

    # The three sites read through the one predicate: no raw node-name
    # is_none_type read survives in module_gen.py.
    hits = _raw_name_reads(os.path.join(
        HERE, 'mojo', 'backend_gimple', 'module_gen.py'))
    check("module_gen.py has no raw node-name is_none_type read "
          "(offending lines)", hits, [])

    if FAILURES:
        for f in FAILURES:
            print("FAIL:", f)
        return 1
    print("PASS: returned-literal None slots read through "
          "is_none_literal_expr (compiled-path model flips; "
          "reference path unchanged)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
