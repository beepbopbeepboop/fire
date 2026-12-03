"""The one way a module's source becomes the statement list the backend compiles.

Tokenize, parse, rewrite, in that order, with the filename attached for
`file:line:col:` diagnostics. Every site that turns an imported module's file
into statements calls this (bugs/GIR_type_solver.md, step 2), so the whole-closure
type solver and the compile of an import see the same tree.

A leaf module: it imports only `fire_compiler` and `ast_rewriter`, so the backend
(`mojo/backend_gimple/emit_resolve.py`) and the middle tier (`funcs_shared.py`) can
both import it without a cycle.
"""
from __future__ import annotations

import ast_rewriter
from fire_compiler import Parser, py_tokenize


def parse_module_source(source: str, path: str) -> list:
    """The rewritten statements of `source`, the text of the file at `path`.

    `desugar_enums` runs here for the same reason the entry pipeline runs it
    (`gimple_codegen._run_pipeline`): a plain `class X(Enum)` must be lowered
    to its member globals + `X__members` before anything walks the tree. This
    function is the only path an IMPORTED module's source takes, so skipping
    the desugar there left the class a `StructDef` with literal class
    attributes, and a module-level `for k in X` / `(k.value, {k}) for k in X`
    iterated the class AS A VALUE — the struct type id word — and raised
    `TypeError: object is not iterable` at module init (measured on
    `Tools/c-analyzer/c_parser/info.py`'s `KIND._GROUPS.update(...)`).
    The order matches the entry pipeline: desugar, then rewrite.
    """
    stmts = Parser(py_tokenize(source)).with_filename(path).parse_module()
    return ast_rewriter.rewrite(ast_rewriter.desugar_enums(stmts))


def parse_module_file(path: str) -> list:
    """The rewritten statements of the module file at `path`."""
    with open(path, 'r') as f:
        source = f.read()
    return parse_module_source(source, path)
