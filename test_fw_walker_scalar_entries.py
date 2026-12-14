#!/usr/bin/env python3
"""Regression test for the fw census walkers' scalar entries
(mojo/backend_gimple/emit_exprs.py).

`_fwg_children` filters scalar FIELD values (strings, line/col ints, a
FloatLiteral's float) out of the child lists the census walkers recurse
over (776a762fc, the measured self-host `mojo_is_tuple` segfault on
`n % 10` / `n // 10`). But the walkers also recurse over the ELEMENTS of
list/tuple fields, and those can be scalars: a GlobalStmt's `names` is a
list of str, a FunctionDef's params are (name, type) tuples of str. A
scalar element therefore still reached each walker's
`isinstance(node, (list, tuple))` prologue -- the compiled-binary crash
locus, where the node's slot is inferred `MojoList *` from its body-list
caller. Each walker now stops scalar entries at its entry via
`_fwg_is_scalar` (`type(...) is` identity, deref-safe on a raw word).

At reference level a scalar entry was already a no-op in every walker,
so these tests pin the SEMANTICS the guard must preserve (decls still
collected past a GlobalStmt, a bare name still escapes, patterns still
collect) plus the classification itself; the compiled-binary verdict is
`test_gir_selfhost_worklist_part9_funcs32` under SELFHOST_OUT.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fire_compiler import Parser, py_tokenize
from mojo.backend_gimple.emit_exprs import (
    _fwg_children,
    _fwg_is_scalar,
    _fwg_pattern_names,
    _fwg_walk,
    _fwl_cand_escape,
    _fwl_collect,
)


def _func_body(src):
    mod = Parser(py_tokenize(src)).parse_module()
    for stmt in mod:
        if type(stmt).__name__ == 'FunctionDef':
            return stmt.body
    raise AssertionError('no FunctionDef in %r' % (src,))


def test_scalar_classification():
    for value in (10, 'name', 1.5, True, False, b'xy'):
        assert _fwg_is_scalar(value), value
    mod = Parser(py_tokenize("def f(n):\n    return n % 10\n")).parse_module()
    fn = mod[0]
    assert not _fwg_is_scalar(fn)
    assert not _fwg_is_scalar(fn.body)
    assert not _fwg_is_scalar(None)  # callers filter None before the guard
    # A BinaryOp's children are its operand NODES only: no op string, no
    # line/col ints (the 776a762fc filter), on the divmod shapes.
    body = fn.body
    binop = body[0].value
    children = _fwg_children(binop)
    assert [type(c).__name__ for c in children] == ['IdentExpr', 'IntLiteral'], children


def test_collect_past_global_stmt_and_bytes_literal():
    # GlobalStmt.names (list of str) and the bytes StringLiteral sit inside
    # the body the census collects from; the decls after them are recorded.
    body = _func_body(
        "def f(n):\n"
        "    global g\n"
        "    acc = n % 10\n"
        "    b = b'xy'\n"
        "    return acc\n")
    decls, comptimes, listdecls = {}, [], {}
    _fwl_collect(body, decls, comptimes, 0, listdecls)
    assert 'acc' in decls and 'b' in decls, decls
    # Scalar entries directly: no-ops, recorded nowhere.
    decls2, comptimes2, listdecls2 = {}, [], {}
    _fwl_collect('g', decls2, comptimes2, 0, listdecls2)
    _fwl_collect(10, decls2, comptimes2, 0, listdecls2)
    _fwl_collect([b'xy', 1.5, True], decls2, comptimes2, 0, listdecls2)
    assert decls2 == {} and comptimes2 == [] and listdecls2 == {}, decls2


def test_walk_and_escape_past_scalar_elements():
    body = _func_body(
        "def f(n):\n"
        "    global g\n"
        "    acc = n // 10\n"
        "    return acc\n")
    bad = [False]
    # No write site binds 'zzz'; the walk descends through the GlobalStmt's
    # names list (str elements) without marking or raising.
    _fwg_walk(body, None, 'zzz', set(), {}, bad, 0, True, set())
    assert bad == [False], bad
    assert _fwl_cand_escape('zzz', 'zzz') is False
    assert _fwl_cand_escape(10, 'zzz') is False
    ident = body[2].value
    assert type(ident).__name__ == 'IdentExpr'
    assert _fwl_cand_escape([ident], 'acc') is True
    out = []
    _fwg_pattern_names(['zzz', 10, b'xy'], out)
    assert out == [], out


def test_bare_name_still_escapes_and_collects():
    # The control: the guard must not swallow real nodes.
    body = _func_body("def f(n):\n    acc = n % 10\n    return acc\n")
    ident = body[1].value
    assert type(ident).__name__ == 'IdentExpr'
    assert _fwl_cand_escape(ident, 'acc') is True
    out = []
    _fwg_pattern_names([ident, 'zzz'], out)
    assert out == ['acc'], out


if __name__ == '__main__':
    test_scalar_classification()
    test_collect_past_global_stmt_and_bytes_literal()
    test_walk_and_escape_past_scalar_elements()
    test_bare_name_still_escapes_and_collects()
    print('ok')
