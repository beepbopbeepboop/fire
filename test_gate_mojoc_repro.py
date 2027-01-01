#!/usr/bin/env python3
"""Repro for bugs/gate-mojoc-part1.md (mojoc whole-program build hangs).

Root cause: synthesize_writable_defaults() appended methods to a struct and
then called _walk_ast_invalidate(st), which walks up the entire parent chain
and drops every ancestor's walk memo (including the module stmt list). The
next walk rebuilds the whole module memo from scratch. In a large
whole-program build (fire.py build fire.py) this repeated drop-and-rebuild of
module-level memos compounds into catastrophic re-walks and the build hangs
until it hits the time/memory limit.

The fix keeps the invalidation correct (the mutated struct's own stale memo
must be dropped so later walks see the synthesized methods) but does not
destroy the enclosing stmt-list memo: it refreshes the stmt list in place.

Run: python3 test_gate_mojoc_repro.py
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fire_compiler import Parser, py_tokenize
from mojo.middle.writable_defaults import synthesize_writable_defaults
from mojo.middle.exprtypes import _walk_ast, _walk_ast_reset, _WALK_AST_MEMO, _nid


def main():
    src = '''
struct P(Writable):
    var x: Int
    def __init__(out self, x: Int):
        self.x = x

struct Q(Writable):
    var name: String
    def __init__(out self, name: String):
        self.name = name
'''
    stmts = Parser(py_tokenize(src)).parse_module()
    _walk_ast_reset()

    # Populate the memo for the module stmt list (the normal compilation path
    # walks the module before synthesis).
    _walk_ast(stmts)
    stmt_key = _nid(stmts)
    assert stmt_key in _WALK_AST_MEMO, 'stmt list memo should be populated'

    synthesize_writable_defaults(stmts)

    # The root-cause property: synthesis must not destroy the enclosing stmt
    # list's memo. Dropping it forces a full module re-walk on every subsequent
    # access; in a whole-program self-host build this compounds into the hang.
    memo_survived = stmt_key in _WALK_AST_MEMO

    # Correctness: a walk still sees the newly synthesized methods.
    after = _walk_ast(stmts)
    names = [str(n.name) for n in after if hasattr(n, 'name')]
    assert 'write_to' in names, 'synthesized write_to must be visible after walk'
    assert 'write_repr_to' in names, 'synthesized write_repr_to must be visible after walk'

    assert memo_survived, (
        'synthesize_writable_defaults destroyed the enclosing stmt-list memo; '
        'this causes catastrophic re-walks in whole-program builds (mojoc hang)')

    print('PASS test_gate_mojoc_repro')


if __name__ == '__main__':
    main()
