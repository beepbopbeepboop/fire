"""The one way a module's source becomes the statement list the backend compiles.

Tokenize, parse, rewrite, in that order, with the filename attached for
`file:line:col:` diagnostics. Every site that turns an imported module's file
into statements calls this (bugs/focus/GIR_type_solver.md, step 2), so the whole-closure
type solver and the compile of an import see the same tree.

A leaf module: it imports only `fire_compiler` and `ast_rewriter`, so the backend
(`mojo/backend_gimple/emit_resolve.py`) and the middle tier (`funcs_shared.py`) can
both import it without a cycle.
"""
from __future__ import annotations

import ast_rewriter
from fire_compiler import Parser, py_tokenize
from fire_compiler import desugar_namedtuples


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

    `desugar_namedtuples` joins them for exactly the same reason, measured on
    the other side: the entry pipeline lowers a module-level
    `Name = namedtuple("Name", [fields])` into the static class `emit_calls`
    can construct, but the IMPORTED path never ran that pass, so the
    `namedtuple(...)` call survived into the body and `emit_calls` refused it
    ("cannot compile namedtuple(...) here"). That is how `statistics`,
    `selectors` and `urllib.parse` were uncompilable AS IMPORTS while
    compiling as entries — the shared `namedtuple(...)` wall the contextlib
    closure reported (bug:COMPILE_FAIL_collections___init__). It is safe to
    run in both pipelines: it rewrites `Name = namedtuple(...)` into a class
    and finds nothing to do on a second pass.
    """
    stmts = Parser(py_tokenize(source)).with_filename(path).parse_module()
    # The namedtuple desugar refuses a shape it cannot lower (a splat call, a
    # repeated field, two literal kinds for one field). That refusal is the
    # COMPILER's answer for a module it compiles, but `parse_module_source` is
    # also the whole-closure type solver's parse entry (`funcs_shared.
    # ClosureLoader.resolve` -> `parse_module_file`), and the solver only
    # SUMMARIZES modules it may never compile. Letting a refusal escape there
    # turned one unlowerable namedtuple in an unrelated module into a fatal
    # build error (measured: `platform.py`'s `IOSVersionInfo(*result)` took the
    # whole pprint build down before this). So the pass runs on a COPY: on
    # refusal the module keeps its original statements and its
    # `namedtuple(...)` call, which `emit_calls` refuses by name if and only
    # if that module is compiled -- the same per-module `# ERROR` every other
    # unlowerable shape gets.
    _nt_work = list(stmts)
    try:
        stmts = desugar_namedtuples(_nt_work)
    except RuntimeError:
        # Drop the partial name record so a caller reading it cannot see
        # classes from a module whose text was left un-desugared.
        desugar_namedtuples([])
    return ast_rewriter.rewrite(ast_rewriter.desugar_enums(stmts))


def parse_module_file(path: str) -> list:
    """The rewritten statements of the module file at `path`."""
    with open(path, 'r') as f:
        source = f.read()
    return parse_module_source(source, path)
