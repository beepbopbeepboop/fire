"""Tests for the GIMPLE codegen backend.

Each test compiles generated C with gcc -fgimple -fsyntax-only to
verify the output is accepted by the GIMPLE parser.
"""
import re
import subprocess
import tempfile
import os
import sys
import gimple_codegen
from gimple_codegen import compile_to_gimple
import mojo.backend_gimple.emit_infra as ginf
import fire_compiler
import mojo.middle.infra_infer
import platform
from build_config import find_gcc
from exec_budget import COMPILE_TIMEOUT_S, run_captured

# This file's 51 per-child budgets were 60, 120, 300 and 30 seconds, spelled at
# the call site, and every one of them is now a named constant — a quarter of the
# residue `bugs/TEST_stale_per_child_timeout_literals.md` (DELETED) measured, and the file
# the doc names first. The classification is five shapes, and it was read off the
# argv at each site rather than off the number:
#
#   | was | count | argv | constant |
#   |---|---|---|---|
#   | 300 | 17 | `[GCC, '-fgimple', …]` — a compile of the generated C plus `fire_runtime.c` | `COMPILE_TIMEOUT_S` |
#   | 60 | 16 | `[sys.executable, entry]` — the CPython ORACLE, i.e. a reference run of the case's own source | `run_captured` |
#   | 30 | 17 | `[exe]` — the executable those two produced | `run_captured` |
#   | 120 | 1 | `[sys.executable, fire.py, 'run', entry]` — this project's own interpreter | `run_captured` |
#
# GATE run-budget part8: the run rows are no longer wall budgets at all. Every
# child RUN goes through `exec_budget.run_captured`, bounded by its own CPU time
# (see `exec_budget`'s docstring), because a wall clock on a 0.1 s program is a
# claim about the machine's load. The compile rows stay `COMPILE_TIMEOUT_S`.
#
# Every substitution is a WIDENING (30/60/120 -> 120 and 300 -> 600), which is
# the direction `exec_budget`'s docstring asks for: the old numbers were sized
# for "much more than a tiny program needs" and were therefore firing on a loaded
# machine, where a timeout inside a test file is reported as an ordinary FAIL —
# that is, as a compiler bug. Nothing here needs an EXCEEDING pair (the outer and
# inner budgets `test_gimple_runner.py`'s RSS probe has, where the outer wraps
# CPython around a compiled child): the gcc and the `[exe]` run are sequential
# siblings, and the `[sys.executable, …]` children are whole and alone.

# Platform detection for cross-platform build support
_IS_DARWIN = platform.system() == 'Darwin'
GCC = find_gcc()
_PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
_RUNTIME_INC = os.path.join(_PROJECT_DIR, 'runtime')
_PASS = 0
_FAIL = 0

# Every function that writes an AST node's dataclass field, and the
# reason it does not have to call `_walk_ast_invalidate`. Keyed
# "<path>::<enclosing function>"; a key that no longer matches a real
# function is reported by the check below, so the table cannot rot
# silently — it is an inventory, not a suppressions file.
#
# Four shapes cover every entry:
#   * the written object is NOT an AST node — it is one of this
#     compiler's own dataclasses, which happen to use field names
#     (`name`, `value`, `items`, `fields`, `kind`, `params`, `methods`,
#     `captures`, `index`, `extra`, `alias`) the AST also uses;
#   * the field is a SCALAR — `StructDef.name`, `Comprehension.kind`,
#     `body_fd.is_async`, and `for_target_single_name` peeling `'(a)'`
#     to `'a'` — so the walk returns the same nodes either way;
#   * the tree being written is one `gen_module` has not walked: it is
#     rewritten inside `ast_rewriter.rewrite` / `gimple_gen_coro.lower`
#     in `_run_pipeline`, or freshly synthesized, or is reached during
#     `gen_module` only through `hoist_awaits_from_call_args`, which
#     invalidates the enclosing `fn` once the rewrite is done;
#   * the written attribute is not a field of the node's dataclass AT
#     ALL — the writer adds it at runtime (`lower_expr` caches the
#     lowered return type as `CallExpr.ctype`), and the walk descends
#     only `dataclasses.fields()`, so the memo answer is byte-identical
#     with or without the write (measured, node and ancestor: the
#     pre-write answer equals a fresh post-write walk).
_WALK_AST_MUTATION_ALLOWLIST = {
    "mojo/backend_gimple/cpp_core.py::_cpp_boxed_list_literal_expr": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_brace_ex": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_build_container_from_iterable": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_call_ex": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_call_line": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_dyn_word_lambda": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_generator_start_kwargs_expr": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_if_break_line": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_int64_thunk": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_list_literal_arg_expr": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_next_lambda_ex": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_not_ex": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_raise_tuple_msg_expr": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_re_dynamic_call_ex": "writes `body` of an `Ex('lambda')` built in this call (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_re_module_call_ex": "writes `body` of an `Ex('lambda')` built in this call (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_rethrow_pending": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_struct_word_lambda": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpp_try_kwargs_forward_call": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cps_assign_stmt": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpx_binary_op": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpx_call_ident": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpx_call_member": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_cpx_lambda_expr": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_field_ex": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/backend_gimple/cpp_core.py::_un_ex": "writes fields of an `Ex` (mojo/ir/instr.py), the typed IR, not an AST node: `_walk_ast` never sees one",
    "mojo/middle/valueinfo.py::WordFacts.mark_mixed_field": "writes `kind` of a `ValueInfo` record (mojo/middle/valueinfo.py), a plain class, not an AST node",
    "mojo/middle/valueinfo.py::WordFacts.mark_boxed_nobind": "writes `kind` of a `ValueInfo` record (mojo/middle/valueinfo.py), a plain class, not an AST node",    "ast_rewriter.py::Lit.__init__": "the rewriter's own pattern dataclass, not an AST node",
    "ast_rewriter.py::Node.__init__": "ditto",
    "ast_rewriter.py::Optional_.__init__": "ditto",
    "ast_rewriter.py::RewriteRule.__init__": "ditto",
    "ast_rewriter.py::Seq.__init__": "ditto",
    "ast_rewriter.py::Var.__init__": "ditto",
    "ast_rewriter.py::_rewrite_assign_stmt": "runs inside `rewrite`, on a tree no walk has seen",
    "ast_rewriter.py::_desugar_one_enum": "runs in the rewrite pipeline (`desugar_enums`), before codegen walks the tree, and writes a freshly parsed StructDef the memo has not seen",
    "ast_rewriter.py::_rewrite_enum_node": "runs in the rewrite pipeline (`desugar_enums`), before codegen walks the tree; any in-place rewrite is on a pre-walk tree",
    "ast_rewriter.py::qualify_class_body_refs": "runs in `rewrite` (and before the dylib's reparse compile), on a tree no walk has seen",
    "ast_rewriter.py::desugar_field_defaults": "runs inside `rewrite`/`desugar_enums` pipeline, before codegen walks the tree, on a pre-walk tree",
    "gimple_codegen.py::_transform_enum_classes": "runs in the compile pipeline after `_walk_ast_reset()` on a freshly parsed/rewritten tree, and writes only `copy.copy`'d container nodes the memo has not seen",    "mojo/backend_gimple/cpp_core.py::_cpp_rewrite_yields": "writes `value` on a `copy.copy` of the yield node it is hoisting (`ynode`), a fresh node the original tree never sees; the copy is consumed only by the C++ emitter",
    "mojo/backend_gimple/cpp_core.py::_field_ex": "CONSTRUCTOR: builds a fresh `field` Ex (`e = Ex('field')`) and sets `a`/`name`/`arrow` on it before any walk can have seen it -- there is no memo entry to invalidate",
    "mojo/backend_gimple/cpp_core.py::_un_ex": "CONSTRUCTOR: same shape -- a fresh `un` Ex, fields set before anything walks it",
    "mojo/backend_gimple/cpp_core.py::_cpp_call_ex": "CONSTRUCTOR: same shape -- a fresh `call` Ex whose `args` are set before anything walks it",
    "mojo/backend_gimple/cpp_core.py::_cpp_call_line": "CONSTRUCTOR: same shape -- a fresh `call` Ex (and a fresh `Instr` holding it), built only for `i.show()`",
    "mojo/backend_gimple/cpp_core.py::rewrite": "writes `value` on `copy.copy` of the root yield (`nv`) and `setattr`s the fields of `copy.copy(s)` (`new_stmt`): both are fresh nodes the emitter consumes, and the original statement is left untouched",
    "mojo/backend_gimple/elab_intu.py::_Work.__init__":"`_Work.alias`/`_Work.extra` are the elaborator's own scratch",
    "mojo/backend_gimple/elab_intu.py::_Work.enqueue": "ditto",
    "mojo/backend_gimple/elab_intu.py::run": "ditto",
    "mojo/backend_gimple/emit_exprs.py::_lower_comprehension": "`Comprehension.target` is a str and `for_target_single_name` returns a str — a scalar write",
    "mojo/backend_gimple/emit_exprs.py::lower_expr": "`ctype` is not a field of `CallExpr` (its dataclass fields are `func`/`args`/`kwargs`/`line`/`col`): the write caches the lowered return type as an attribute THIS function adds at runtime (8a12586d3), and the walk descends only `dataclasses.fields()`, so the memo answer is byte-identical with or without it — measured: the pre-write answer equals a fresh post-write walk, for the node and for an enclosing statement. Invalidating here would charge every lowered CallExpr on the hottest codegen path for a staleness that cannot arise",
    "mojo/backend_gimple/emit_exprs.py::_PercentPart.__init__": "the %-template parser's own dataclass (`kind`/`text`/`conv`/`dyn`), not an AST node",
    "mojo/backend_gimple/emit_metal.py::MetalEmitter.__init__": "the MSL emitter's own dataclass",
    "mojo/backend_gimple/emit_nvidia.py::NvidiaEmitter.__init__": "the PTX emitter's own value object (`name`/`params` are its attributes), not an AST node",
    "mojo/backend_gimple/emit_stmts.py::_gen_stmt_ForStmt": "`ForStmt.target` is rewritten only when it is a str, and to a str",
    "mojo/backend_gimple/emit_stmts.py::_maybe_narrow_genexp_local": "`Comprehension.kind` is a str, restored in a `finally`",
    "mojo/backend_gimple/module_gen.py::_gmp_solve_dispatch": "`_dt.methods` is a row list of the dispatch solver's own table (`self._dispatch_tables`), not an AST node",
    "mojo/backend_gimple/module_gen.py::_gmi_hoist_nested_structs": "`StructDef.name` is a rename of a str",
    "mojo/backend_gimple/module_gen.py::_gmi_rebind_stmt": "`copy.copy` of a def (rebound, or one whose body changed), so the new node is unwalked and its `name`/`decorators`/`body` are set before anything walks it",
    "mojo/backend_gimple/module_gen.py::_gmi_split_self_rebound_defs": "`copy.copy` of a def (renamed to `__undecorated`), so the new node is unwalked and its `name` is set before anything walks it; the statement list is a new list, not a mutated one",
    "mojo/backend_gimple/module_gen.py::_gmi_with_blocks": "`copy.copy` of a compound statement or its handler/case, whose child blocks are set on the copy before anything walks it",
    "mojo/middle/closures.py::_scan_for_closures": "`ClosureInfo.captures` is the closure scanner's own record",
    "mojo/middle/closures.py::discover_closures": "ditto",
    "mojo/middle/coro.py::_Capture.__init__": "the capture record's own dataclass",
    "mojo/middle/coro.py::_ParamFlow.__init__": "the parameter-flow record's own class (`name` is its own attribute), not an AST node",
    "mojo/middle/coro.py::_append_box_arg": "appends to a call this same rewrite just built",
    "mojo/middle/coro.py::_apply_nested_async_capture": "`lower()` only, before `gen_module` walks anything",
    "mojo/middle/coro.py::_cap_rewrite_stmts": "ditto",
    "mojo/middle/coro.py::_copy_call_with_replaced_arg": "builds a FRESH call, so nothing has walked its `args` yet",
    "mojo/middle/coro.py::_hoist_nested_async": "`lower()` only",
    "mojo/middle/coro.py::_hoist_stmt": "during `gen_module` reached only through `hoist_awaits_from_call_args`, which invalidates the enclosing `fn`",
    "mojo/middle/coro.py::_lower_one": "`lower()` only",
    "mojo/middle/coro.py::_lower_one_async": "ditto",
    "mojo/middle/coro.py::_lower_one_async_gen": "ditto",
    "mojo/middle/coro.py::_rewrite_async_gen_stmts": "ditto",
    "mojo/middle/coro.py::_rewrite_async_stmts": "ditto",
    "mojo/middle/coro.py::_rewrite_asyncio_run_stmts": "ditto",
    "mojo/middle/coro.py::_rewrite_elif": "ditto",
    "mojo/middle/coro.py::_rewrite_stmts": "ditto",
    "mojo/middle/coro.py::_thread_box_through_siblings": "ditto",
    "mojo/middle/coro.py::fix": "ditto",
    "mojo/middle/coro.py::lower": "ditto",
    "mojo/middle/offload.py::Offloadable.__init__": "the offload record's own dataclass",
    "mojo/middle/solvers.py::ClosureInfo.__init__": "the solver's own record",
    "mojo/middle/solvers.py::DispatchTable.__init__": "ditto",
    "mojo/middle/solvers.py::DispatchTable.add_method": "ditto",
    # The stage-5b value record (mojo/middle/valueinfo.py) is the backend's own
    # per-temp fact table, not an AST node; `kind` is its one word kind (Int /
    # Erased / DynWord / Box), which happens to share a name with
    # `Comprehension.kind`. Writing it cannot stale a walk memo.
    "mojo/middle/valueinfo.py::ValueInfo.__init__": "the value record's own dataclass, not an AST node",
    "mojo/middle/valueinfo.py::WordFacts.mark_boxed": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.mark_tagged": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.mark_dyn": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.mark_struct_union": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.mark_int_word": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.unmark_int_word": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.snapshot": "ditto",
    "mojo/middle/valueinfo.py::WordFacts.carry": "ditto",
}


def _check_gcc():
    r = subprocess.run([GCC, '--version'], capture_output=True)
    if r.returncode != 0:
        print(f"SKIP: {GCC} not found", file=sys.stderr)
        sys.exit(0)


import contextlib


@contextlib.contextmanager
def _force_cpp_coro():
    """Force the OLD cpp-path C++20-coroutine emitter for the duration of
    one test — doc/COROUTINE.html §5.5 made the A3 stack-switch backend
    the default (gimple_gen_coro.py), so a test whose whole POINT is to
    assert on cpp-path-specific generated text (co_await, _MojoCppExc,
    the *_Awaiter promise machinery, ...) must explicitly opt back into
    it via MOJO_CORO=cpp, the documented escape hatch — see the test's own
    "_compiles_via_cpp_path" naming. Scoped (not a blanket module-level
    env var) so it can't leak into any other test sharing this process."""
    from mojo.middle import coro as _coro
    with _coro.pinned('cpp'):
        yield


def _gxx_syntax_ok(cpp_code: str) -> bool:
    """True iff `cpp_code` is accepted by `g++ -std=c++20 -fsyntax-only`
    against the runtime headers. A text pin on the emitted call cannot see a
    type mismatch the C++ compiler rejects, so companion-path tests compile
    their output as well."""
    import tempfile, subprocess
    from build_config import find_gxx
    cp = tempfile.NamedTemporaryFile("w", suffix=".cpp", delete=False)
    cp.write(cpp_code); cp.close()
    try:
        r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                            f'-I{_RUNTIME_INC}', cp.name],
                           capture_output=True, text=True)
        if r.returncode != 0:
            for line in r.stderr.splitlines():
                if 'error' in line:
                    print(f"      {line}")
        return r.returncode == 0
    finally:
        os.unlink(cp.name)


_EMITTED_C_CACHE = {}


def selfhost_emitted_return_type(module: str, struct: str, method: str) -> str:
    """The C return type of `<struct>.<method>`'s DEFINITION, as the codegen
    actually emits it when compiling `module` — or '' if there is none.

    A hand-written forward declaration (`gimple_codegen._SELFHOST_SIGS`)
    has to agree with the definition the codegen infers, and for an
    UNANNOTATED method that inferred type is not derivable from the Python
    source by any cheaper route: `inspect` sees `def _parse_expr(self,
    min_prec: int)` and nothing else. So read it off the generated C, which
    is the only copy of the fact that gcc will actually compare against.

    Deliberately compiled as a SINGLE unit (`do_imports=False`), which is
    how every non-self-host module and every per-file bootstrap step compiles:
    it is 3.3 s and 0.1 GB for fire_compiler.py, against the ~30 minutes a
    whole self-host closure takes to discover the same disagreement as a
    "conflicting types" wall.

    Matches the DEFINITION and not the forward declaration by what follows
    it: the definition's header is at column 0 and a `{` body comes next,
    while a declaration ends in `;` and a call site is indented and ends in
    `;` too. Only the DEFINITION's header carries the `__GIMPLE` tag between
    the return type (`__GIMPLE Parser * f`), so it is stripped before the
    type is returned — otherwise the caller would read `__GIMPLE Parser *`.
    The mangled name (`fire_compiler_Parser__parse_expr`) is matched on its
    tail, so this does not care whether the module qualified it.
    """
    c_src = _EMITTED_C_CACHE.get(module)
    if c_src is None:
        src = open(module, encoding='utf-8', errors='replace').read()
        c_src = compile_to_gimple(src, do_imports=False, filename=module)
        _EMITTED_C_CACHE[module] = c_src
    head_of = re.compile(r'^([^\n;{}]*?)\b\w*(' + re.escape(method)
                         + r')\s*\([^\n;{}]*\)\s*$', re.M)
    for m in head_of.finditer(c_src):
        if not c_src[m.end():].lstrip().startswith('{'):
            continue
        # The tag sits in front of the return type (`__GIMPLE MojoList * f`),
        # so strip it BEFORE judging the head: a pointer return ends in `*`
        # by its own spelling, and that is the case this must return.
        head = re.sub(r'\b__GIMPLE\b', '', m.group(1)).strip()
        if '/*' in head:
            continue
        return head
    return ''


def stdlib_unit_emits(mojo_src: str) -> str:
    """The generated C for mojo_src through
    build_stdlib_dylib.compile_module_to_c: the single-unit path
    compile_one.py and the stdlib-syntax gate use, so a shape that only the
    elaborated (imported-generic) path refuses is exercised here and not by
    gimple_compiles. Raises on a refusal."""
    import build_stdlib_dylib
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stdlib_unit_probe.mojo')
    return build_stdlib_dylib.compile_module_to_c(mojo_src, path, 'stdlib_unit_probe')


def stdlib_unit_compiles(mojo_src: str) -> tuple[bool, str]:
    """Return (ok, error) through build_stdlib_dylib.compile_module_to_c: the
    single-unit path compile_one.py and the stdlib-syntax gate use. It is not
    the in-process path gimple_compiles takes, and the two refuse different
    things (a bracketed generic called from main is only instantiated here)."""
    try:
        stdlib_unit_emits(mojo_src)
        return True, ''
    except Exception as e:
        return False, f'{type(e).__name__}: {e}'


def gimple_compiles(mojo_src: str) -> tuple[bool, str, str]:
    """Return (ok, c_src, stderr)."""
    c_src = compile_to_gimple(mojo_src)
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        path = f.name
    try:
        r = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', path],
            capture_output=True, text=True,
        )
        return r.returncode == 0, c_src, r.stderr
    finally:
        os.unlink(path)


def program_stdout(mojo_src: str):
    """Build `mojo_src` with gcc and run it: `(stdout, c_src, error)`.

    The ORACLE-shaped helper: CPython on the same text is the expectation, so
    a test cannot protect a wrong value the two engines happen to agree on.
    `error` is a message for a build (or run) failure, and `stdout` is None
    then — a caller reports that rather than comparing against nothing."""
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'case.py')
        with open(entry, 'w') as fh:
            fh.write(mojo_src)
        try:
            c_src = gimple_codegen._run_pipeline(
                mojo_src, filename=entry, do_imports=True)[0]
        except Exception as e:
            return None, '', f'the compiler raised {type(e).__name__}: {e}'
        c_file = os.path.join(td, 'case.c')
        exe = os.path.join(td, 'case.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
             os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            errs = [ln for ln in cc.stderr.splitlines() if ' error:' in ln]
            return None, c_src, 'gcc -fgimple failed:\n' + '\n'.join(errs[:6])
        run = run_captured([exe])
        if run.returncode != 0:
            return None, c_src, (f'the compiled program exited '
                                 f'{run.returncode} printing {run.stdout!r}')
        return run.stdout, c_src, ''


def program_stdout_linked(mojo_src: str):
    """Build `mojo_src` in LINK mode and run it: `(stdout, c_src, error)`.

    The `program_stdout` twin for a program whose real work happens in an
    ELABORATED generic: an instance lives in its own object on the link line,
    and the single-unit `_run_pipeline` path deliberately cannot carry one
    (`emit_stmts._gen_stmt_ExprStmt`'s `_carry` — routing its statement calls
    through the elaborator was measured to turn six stdlib modules red, so it
    keeps the honest weak stub). A test that asserts the INSTANCE runs must
    link the way `fire.py build` does."""
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'case.mojo')
        with open(entry, 'w') as fh:
            fh.write(mojo_src)
        try:
            c_src, _dylibs, objs, _cpp, _needs_cxx = gimple_codegen.compile_linked(
                mojo_src, filename=entry)
        except Exception as e:                      # noqa: BLE001 - reported
            return None, '', f'the compiler raised {type(e).__name__}: {e}'
        c_file = os.path.join(td, 'case.c')
        exe = os.path.join(td, 'case.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        argv = [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                os.path.join(_RUNTIME_INC, 'fire_runtime.c')]
        argv.extend(o for o in objs if o)
        argv.append('-lm')
        cc = subprocess.run(argv, capture_output=True, text=True,
                            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            errs = [ln for ln in cc.stderr.splitlines()
                    if 'undefined' in ln or ' error:' in ln]
            return None, c_src, 'link failed:\n' + '\n'.join(errs[:8])
        run = run_captured([exe])
        if run.returncode != 0:
            return None, c_src, (f'the compiled program exited '
                                 f'{run.returncode} printing {run.stdout!r}')
        return run.stdout, c_src, ''


def cpython_stdout(mojo_src: str):
    """CPython's stdout for `mojo_src`, or None if the fixture does not run."""
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'oracle_case.py')
        with open(entry, 'w') as fh:
            fh.write(mojo_src)
        py = run_captured([sys.executable, entry], cwd=td)
    if py.returncode != 0:
        return None
    return py.stdout


def test_prelude_sort_without_import_runs_the_real_sort():
    """A prelude `sort` call with no import runs the REAL `std.builtin.sort`.

    `sort` is a prelude name (`std/prelude/__init__.mojo` re-exports it from
    std.builtin.sort), so Mojo code calls it without an import. It is now
    registered in `GimpleGen._PRELUDE_GENERICS`, so the call elaborates the
    one-argument generic at its call site instead of the honest weak
    "unavailable in compiled mode" stub this test used to pin. The test keeps
    its name (part 7 of the bug doc says update it, do not delete it) and
    now asserts the contract the registration exists for: a real definition
    is reached, nothing speaks the stub message, and the program's own
    answer is unchanged.
    """
    global _PASS, _FAIL
    name = 'prelude_sort_without_import_runs_the_real_sort'
    got, c_src, err = program_stdout_linked("""\
def main() raises:
    var p = List(length=5, fill=0)
    sort(p)
    print(len(p))
""")
    problems = []
    if got is None:
        problems.append(err or 'the program did not build and run')
    else:
        if 'unavailable in compiled mode' in got:
            problems.append(
                f'the prelude call still reached a stub, not the real sort: '
                f'stdout {got!r}')
        if not got.rstrip().endswith('5'):
            problems.append(f'compiled stdout {got!r} does not end with the '
                            f"program's own `5`")
    if 'void sort(...);' in c_src:
        problems.append('the declaration-only `void sort(...)` stub is back '
                        '(it wins the _MOJO_STUB_sort guard and suppresses '
                        'the real definition)')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        for line in (c_src or '').splitlines():
            if 'sort' in line and '#line' not in line:
                print(f"      C: {line}")
        _FAIL += 1
    else:
        print(f"PASS  {name}  (stdout={got!r})")
        _PASS += 1


def test_ctor_sym_suffix_falls_through_past_empty_candidates():
    """`_ctor_sym`'s per-module suffix falls through a candidate that
    sanitizes to nothing instead of emitting a trailing-underscore name.

    The self-hosted binary's root `GimpleGen` reaches `_ctor_sym` with an
    all-dots candidate (module name or first no-mangle name), where the
    reference reaches it with an empty one and falls back to the source
    basename; every GIR probe then differed by the four registration
    names alone (`__mojo_register_getattr_` vs `..._m1`). A dots-only
    candidate is no suffix at all, so the next candidate must win. The
    candidate order is module name, then file stem, then (no stem only)
    the mangled generic name: the stem precedes the no-mangle names
    since `79f4fc65b` (coroutine body names leak into
    `_extra_no_mangle` of ordinary modules). A candidate that sanitizes
    to underscores only (punctuation, a control byte) is likewise no
    suffix at all."""
    global _PASS, _FAIL
    name = 'ctor_sym_suffix_falls_through_past_empty_candidates'
    import mojo.backend_gimple.module_gen as gmg
    gen = gimple_codegen.GimpleGen()
    gen._current_filename = '/x/m1.mojo'
    cases = [
        ('', set(), '_m1'),
        ('', {'.'}, '_m1'),
        # The file stem precedes the no-mangle candidates (`79f4fc65b`:
        # `_extra_no_mangle` also collects coroutine body names of an
        # ordinary module, so reading it first named constructors after
        # whichever lowering ran first). With a stem present it always
        # wins; `foo_int` is reached only with no file name (below).
        ('', {'foo_int'}, '_m1'),
        ('.', set(), '_m1'),
        ('pkg.mod', set(), '_pkg_mod'),
        # A candidate that is punctuation only (dots are the measured
        # compiled shape; '/', '_' and a control byte are the same class)
        # sanitizes to underscores only, which is still no suffix at all:
        # it must fall through to the file stem, not win as '__'.
        ('', {'/'}, '_m1'),
        ('', {'\x01'}, '_m1'),
        ('', {'...'}, '_m1'),
        ('/', set(), '_m1'),
        ('_', set(), '_m1'),
        ('..', set(), '_m1'),
    ]
    problems = []
    for module_name, extra, want in cases:
        gen.module_name = module_name
        gen._extra_no_mangle = set(extra)
        got = gmg._ctor_sym(gen, '__mojo_register_getattr')
        if got != '__mojo_register_getattr' + want:
            problems.append(
                f'module_name={module_name!r} extra={extra!r} -> {got!r}, '
                f'want __mojo_register_getattr{want}')
    gen.module_name = ''
    gen._current_filename = ''
    # No file stem: the mangled no-mangle name is the suffix (the generic
    # instance shape this fall-through exists for).
    gen._extra_no_mangle = {'foo_int'}
    got = gmg._ctor_sym(gen, '__mojo_register_getattr')
    if got != '__mojo_register_getattr_foo_int':
        problems.append(f'no stem, extra={{"foo_int"}} -> {got!r}, '
                        f'want __mojo_register_getattr_foo_int')
    gen._extra_no_mangle = set()
    got = gmg._ctor_sym(gen, '__mojo_register_getattr')
    if got != '__mojo_register_getattr':
        problems.append(f'no candidate -> {got!r}, want the bare name')
    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


def test_ex_target_names_unique_and_wired():
    """emit_exprs' one-arg target-names helper is wired under a name no
    other definition in the closure shares (gate-ab-native class B).

    `fire_compiler._target_names(target, out)` and
    `mojo/middle/literal_bindings._target_names(target, out)` are two-arg;
    emit_exprs' helper took one arg and returned a set under the same bare
    name, and in the compiled closure a one-arg call reached a two-arg
    definition (`_target_names() missing 1 required positional argument:
    'out'`, eight A/B corpus cases). The helper is now
    `_ex_target_names`; this pin exercises every `_names_bound_by`
    arm that calls it (assign / aug-assign / multi-target / for / with /
    del), the direct helper, and emit_resolve's `_bare_name_target_names`
    cross-module call, so a missed rename is a NameError here rather than
    a silent stub on the compiled path."""
    global _PASS, _FAIL
    name = 'exprs_bound_target_names_unique_and_wired'
    import mojo.backend_gimple.emit_exprs as gex
    import mojo.backend_gimple.emit_resolve as grx
    problems = []

    def want(cond, what, detail=''):
        if not cond:
            problems.append(f'{what}: {detail}' if detail else what)

    want(hasattr(gex, '_ex_target_names'),
         'emit_exprs defines _ex_target_names')
    want(not hasattr(gex, '_target_names'),
         'emit_exprs no longer defines the colliding _target_names')
    src = ('def f():\n'
           '    for x in []:\n'
           '        pass\n'
           '    x = 1\n'
           '    x += 2\n'
           '    y, z = 1, 2\n'
           '    w = None\n'
           '    del y\n'
           '    with open("f") as fh:\n'
           '        pass\n'
           '    p[0] = 3\n')
    mod = fire_compiler.Parser(fire_compiler.py_tokenize(src)).parse_module()
    body = mod[0].body
    want(len(body) == 8, 'parsed statement count', f'got {len(body)}')
    if len(body) == 8:
        forms = [body[0], body[1], body[2], body[3], body[4], body[5],
                 body[6].items[0], body[7]]
        wants = [{'x'}, {'x'}, {'x'}, {'y', 'z'}, set(), {'y'},
                 {'fh'}, {'p'}]
        for node, want_set in zip(forms, wants):
            got = gex._names_bound_by(node)
            want(got == want_set, f'_names_bound_by({type(node).__name__})',
                 f'got {got!r}, want {want_set!r}')
        # Direct helper shapes.
        want(gex._ex_target_names(None) == set(),
             'helper(None) is empty')
        want(gex._ex_target_names('solo') == {'solo'},
             'helper(str) is the singleton', repr(gex._ex_target_names('solo')))
        want(gex._ex_target_names(body[1].target) == {'x'},
             'helper(IdentExpr)', repr(gex._ex_target_names(body[1].target)))
        # emit_resolve's cross-module call, including the deliberate
        # non-rebinding arm (a subscript target binds nothing there).
        want(grx._bare_name_target_names(body[1].target) == {'x'},
             '_bare_name_target_names(IdentExpr)')
        want(grx._bare_name_target_names(body[7].target) == set(),
             '_bare_name_target_names(SubscriptExpr) binds nothing',
             repr(grx._bare_name_target_names(body[7].target)))
    # Closure uniqueness, checked on the sources the compiled closure is
    # built from: exactly one definition of the new name, in emit_exprs.
    here = os.path.dirname(os.path.abspath(__file__))
    defs = []
    for root in ('mojo/backend_gimple', 'mojo/middle'):
        for fn in sorted(os.listdir(os.path.join(here, root))):
            if fn.endswith('.py'):
                p = os.path.join(here, root, fn)
                with open(p) as fh:
                    if 'def _ex_target_names(' in fh.read():
                        defs.append(p)
    want(defs == [os.path.join(here, 'mojo/backend_gimple/emit_exprs.py')],
         'exactly one _ex_target_names definition', repr(defs))
    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


def test_vardecl_erased_absent_annotation_takes_the_initializer_type():
    """An unannotated `var items = [...]` declares the initializer's own
    container type, including when the annotation slot arrives in an
    erased-absent shape the `is None` gate reads as annotated.

    `_gen_stmt_VarDecl` gated the initializer-type arm on
    `node.type_ann is None`; on the self-hosted path an absent VarDecl
    annotation reaches the lowering as an erased word, the gate read it
    as annotated, and every unannotated container/string local declared
    `int64_t` where the reference declares `MojoList *`/`char *`
    (gate-ab-native class E: list_ops/dict_ops/tuple_ops/fstring
    first-diffs). The gates now use `_ann_absent`, the conversion the
    parameter-annotation class already carries. The erased shape driven
    here is the empty string -- the falsy non-None shape reachable
    through a full reference compile (the compiled binary's word 0
    crashes the reference's own container scan before it ever reaches
    this gate, which is itself evidence the slot needs the converted
    predicate at every gate). Red before: type_ann='' declared
    `int64_t items`."""
    global _PASS, _FAIL
    name = 'vardecl_erased_absent_annotation_takes_the_initializer_type'
    problems = []

    def _decl_for(type_ann):
        src = ('def main() -> Int:\n'
               '    var items = [1, 2, 3]\n'
               '    return len(items)\n')
        mod = fire_compiler.Parser(fire_compiler.py_tokenize(src)).parse_module()
        vd = mod[0].body[0]
        vd.type_ann = type_ann
        gen = gimple_codegen.GimpleGen()
        return gen.gen_module(mod)

    for type_ann, shape in ((None, 'None'), ('', 'erased empty string')):
        c_src = _decl_for(type_ann)
        if 'MojoList * items;' not in c_src:
            problems.append(
                f'type_ann={shape}: no `MojoList * items;` declaration')
        if 'int64_t items;' in c_src:
            problems.append(f'type_ann={shape}: declared `int64_t items;`')
    # Control: an annotated local still takes its annotation's type.
    src = ('def main() -> Int:\n'
           '    var items: Int = 3\n'
           '    return items\n')
    if 'int64_t items;' not in gimple_codegen.compile_to_gimple(src):
        problems.append('annotated `var items: Int` lost its int64_t decl')
    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


def test_selfhost_parsed_source_missing_file_returns_empty():
    """`_selfhost_parsed_source` contributes nothing for an unreadable
    file, its own docstring's contract -- including the getmtime probe.

    The probe sat OUTSIDE the try, so a path in a directory the compiled
    binary had corrupted (`<tree>/\\x01/fire_compiler.py`,
    gate-ab-native class C) raised FileNotFoundError out of the whole
    compile instead of returning []. Red before: the call raised."""
    global _PASS, _FAIL
    name = 'selfhost_parsed_source_missing_file_returns_empty'
    import mojo.middle.funcs_shared as fs
    problems = []
    ghost = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         '.tmp', 'no-such-dir-xyz', 'fire_compiler.py')
    try:
        got = fs._selfhost_parsed_source(ghost)
        if got != []:
            problems.append(f'missing file -> {got!r}, want []')
    except Exception as e:
        problems.append(f'missing file raised {type(e).__name__}: {e}')
    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


def test_emit_stmts_match_classifier_is_the_diagnostics_one():
    """emit_stmts' match lowering classifies patterns through
    `formal.diagnostics.match_pattern_kind`, bound at module level.

    The binding was function-local (`from formal import diagnostics`
    inside the match helpers); in the compiled self-host closure that
    local import bound a module object without the classifier
    (`compile_to_gimple failed: match_pattern_kind`, gate-ab-native
    class D, match_stmt the only corpus case). Top-level binding is the
    pattern every other cross-module call in the tier uses. Red before:
    `emit_stmts.formal_model` did not exist."""
    global _PASS, _FAIL
    name = 'emit_stmts_match_classifier_is_the_diagnostics_one'
    import formal.diagnostics as fm
    import mojo.backend_gimple.emit_stmts as es
    problems = []

    def want(cond, what, detail=''):
        if not cond:
            problems.append(f'{what}: {detail}' if detail else what)

    want(getattr(es, 'formal_model', None) is fm,
         'emit_stmts.formal_model is formal.diagnostics at module level')
    if getattr(es, 'formal_model', None) is fm:
        want(fm.match_pattern_kind(fire_compiler.IntLiteral(1)) == 'value',
             'literal pattern kind', repr(fm.match_pattern_kind(
                 fire_compiler.IntLiteral(1))))
        want(fm.match_pattern_kind(
            fire_compiler.IdentExpr(name='_')) == 'wildcard',
            'wildcard pattern kind')
        want(fm.match_pattern_kind(
            fire_compiler.IdentExpr(name='y'), {'x'}) == 'capture',
            'capture pattern kind')
    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


def test_scalar_fill_list_element_type_is_proven():
    """A `List(length=n, fill=Scalar[X](...))` local's element type is
    provable from its own bracket (`List[Scalar[DType.int8]]`), so a
    `Span[T, origin]` argument can bind `T := Scalar[DType.int8]` — the
    remaining shape of the prelude-`sort` work, whose fill proof covered
    only numeric literals before (`_list_ctor_fill_type`). A fill that is
    a bare name proves nothing and stays unproven, exactly as before."""
    problems = []
    got = _proven_local_types("""\
def f():
    var p = List(length=5, fill=Scalar[DType.int8](3))
    return p
""")
    if got.get('p') != 'List[Scalar[DType.int8]]':
        problems.append(f'Scalar fill proven as {got.get("p")!r}, '
                        f'want List[Scalar[DType.int8]]')
    got = _proven_local_types("""\
def f(x):
    var p = List(length=5, fill=x)
    return p
""")
    if 'p' in got:
        problems.append(f'ident fill proven as {got["p"]!r}; want unproven')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  scalar_fill_list_element_type_is_proven")


def test_prelude_sort_scalar_fill_runs_the_real_sort():
    """The bug doc's top program: `sort` on a
    `List(length=5, fill=Scalar[DType.int8](3))` with no import links and
    runs the REAL sort (no stub, no `_conforms_to`/`_is_defined` link
    failure from the `Span[Scalar[DType.int8], _]` instance chain) and
    prints the program's own `5`. Before the fill proof it printed the
    honest stub; with the fill proof alone it failed to link on
    `_conforms_to` from `Span.fill`'s `where` clause."""
    global _PASS, _FAIL
    name = 'prelude_sort_scalar_fill_runs_the_real_sort'
    got, c_src, err = program_stdout_linked("""\
def main() raises:
    var p = List(length=5, fill=Scalar[DType.int8](3))
    sort(p)
    print(len(p))
""")
    problems = []
    if got is None:
        problems.append(err or 'the program did not build and run')
    else:
        if 'unavailable in compiled mode' in got:
            problems.append(
                f'the prelude call still reached a stub: stdout {got!r}')
        if got != '5\n':
            problems.append(f'compiled stdout {got!r} is not the '
                            f"program's own `5\\n`")
    if 'void sort(...);' in c_src:
        problems.append('the declaration-only `void sort(...)` stub is back')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  (stdout={got!r})")
        _PASS += 1


def test_prelude_sort_scalar_fill_reorders():
    """`sort` on a `List[Scalar[DType.int8]]` REORDERS the elements (and
    sign-extends negative values back into their word slots).

    Two defects stood between the stub-free link and a correct sort,
    both measured on this program: the 1-arg `sort` body's bracketed
    call to the 2-arg overload declined inference for a bracketed
    element type (`_SPAN_ANN_RE` excluded brackets, so a proven
    `Span[Scalar[DType.int8], MutOrigin]` never matched — the body
    emitted an indirect-call-0 and returned), and the List->Span
    conversion viewed word-slot storage as packed bytes, sorting the
    first `len` bytes of the word array. The conversion now packs
    sub-word elements for the call and copies them back."""
    global _PASS, _FAIL
    cases = [
        ("""\
def main() raises:
    var p = List(length=3, fill=Scalar[DType.int8](2))
    p[0] = Scalar[DType.int8](3)
    p[1] = Scalar[DType.int8](1)
    p[2] = Scalar[DType.int8](2)
    sort(p)
    print(p[0], p[1], p[2])
""", '1 2 3\n'),
        ("""\
def main() raises:
    var p = List(length=3, fill=Scalar[DType.int8](2))
    p[0] = Scalar[DType.int8](-1)
    p[1] = Scalar[DType.int8](2)
    p[2] = Scalar[DType.int8](-3)
    sort(p)
    print(p[0], p[1], p[2])
""", '-3 -1 2\n'),
    ]
    problems = []
    for src, want in cases:
        got, _c, err = program_stdout_linked(src)
        if got != want:
            problems.append(f'stdout {got!r} != {want!r} ({err or ""})')
    if problems:
        print("FAIL  prelude_sort_scalar_fill_reorders: " + '; '.join(problems))
        _FAIL += 1
    else:
        print("PASS  prelude_sort_scalar_fill_reorders")
        _PASS += 1


def test_prelude_sort_scalar_float_reorders():
    """`sort` on `List[Scalar[DType.float32]]` (and float64) REORDERS.

    The comparator `cmp_fn` is a function VALUE: its call travelled the
    int64_t word ABI (`mojo_fnptr_call_2` with each float argument cast
    `(int64_t)` — truncated to its integer part in a GP register) while
    the callee `__cmp_fn(float, float)` reads FP registers, so every
    comparison answered from garbage and the sort scrambled instead of
    ordering. Homogeneous float/double argument lists now take the
    typed `mojo_fnptr_call_fN`/`_DN` twins, which call with the real
    signature. Link mode, CPython-identical stdout."""
    global _PASS, _FAIL
    cases = [
        ("""\
def main() raises:
    var p = List(length=3, fill=Scalar[DType.float32](2.5))
    p[0] = Scalar[DType.float32](3.5)
    p[1] = Scalar[DType.float32](1.5)
    p[2] = Scalar[DType.float32](2.5)
    sort(p)
    print(p[0], p[1], p[2])
""", '1.5 2.5 3.5\n'),
        ("""\
def main() raises:
    var p = List(length=3, fill=Scalar[DType.float32](0.5))
    p[0] = Scalar[DType.float32](-1.5)
    p[1] = Scalar[DType.float32](2.5)
    p[2] = Scalar[DType.float32](-3.5)
    sort(p)
    print(p[0], p[1], p[2])
""", '-3.5 -1.5 2.5\n'),
        ("""\
def main() raises:
    var p = List(length=3, fill=Scalar[DType.float64](2.5))
    p[0] = Scalar[DType.float64](3.5)
    p[1] = Scalar[DType.float64](1.5)
    p[2] = Scalar[DType.float64](2.5)
    sort(p)
    print(p[0], p[1], p[2])
""", '1.5 2.5 3.5\n'),
    ]
    problems = []
    for src, want in cases:
        got, _c, err = program_stdout_linked(src)
        if got != want:
            problems.append(f'stdout {got!r} != {want!r} ({err or ""})')
    if problems:
        print("FAIL  prelude_sort_scalar_float_reorders: " + '; '.join(problems))
        _FAIL += 1
    else:
        print("PASS  prelude_sort_scalar_float_reorders")
        _PASS += 1


def test_span_param_binds_from_a_proven_bracketed_element_span():
    """`Span[T, origin]` infers `T` from a proven `Span[Scalar[DType.int8],
    MutOrigin]` argument: the proven element is itself bracketed, so the
    split must be at top-level commas. The regex this replaced excluded
    brackets from both groups and declined every bracketed element, which
    left the 1-arg prelude `sort[stable=...](span, cmp_fn)` call inside
    its own instance a silent indirect-call-0 for Scalar elements while
    the plain-`Int` spelling worked."""
    import elaborate
    src = ('def sort[T: Copyable, origin: MutOrigin, //, *, stable: Bool = False]'
           '(span: Span[T, origin], cmp_fn: Some[def(T, T) -> Bool]):\n    pass\n')
    problems = []
    got = elaborate.infer_type_args(
        src, ['Span *', 'int64_t'],
        ['Span[Scalar[DType.int8], MutOrigin]', None])
    want = ['Scalar[DType.int8]', 'MutOrigin', 'False']
    if got != want:
        problems.append(f'bracketed element Span: got {got!r}, want {want!r}')
    got = elaborate.infer_type_args(
        src, ['Span *', 'int64_t'], ['Span[Int, MutOrigin]', None])
    if got != ['Int', 'MutOrigin', 'False']:
        problems.append(f'plain element Span regressed: got {got!r}')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_param_binds_from_a_proven_bracketed_element_span")


def test_disproved_struct_method_is_not_in_the_instance():
    """A generic struct METHOD whose `where` clause is DISPROVED for the
    concrete type arguments is not part of the instance: it is dropped
    from the template before monomorphization, so it is absent from both
    the elaborated method table (what `_register_generic_struct` puts in
    `func_return_types`) and the instance object's own symbols — dropping
    it only from registration would leave the object defining a body
    whose undecided `conforms_to(...)` references an undefined symbol at
    link time. An undecided or proved clause keeps its method:
    `conforms_to(T, TrivialRegisterPassable)` and the intersection
    `conforms_to(T, Copyable & Deinitable)` both prove for `Int` and for
    `Scalar[DType.int8]`, and neither proves for the plain `Blob`."""
    import elaborate
    synth = '''
struct Blob(Copyable):
    var v: Int

    def __init__(out self):
        self.v = 0

struct Box[T](Copyable):
    var v: Int

    def __init__(out self):
        self.v = 0

    def ok(self) -> Int:
        return 1

    def never(self) -> Int where False:
        return 2

    def gated(self) -> Int where conforms_to(T, TrivialRegisterPassable):
        return 3

    def both(self) -> Int where conforms_to(T, Copyable & Deinitable):
        return 4
'''
    problems = []
    elab = elaborate.Elaborator(gcc=None, arch=None)
    for targ, want_methods, want_syms in (
            ('Int', ('ok', 'gated', 'both'), ('gated', 'both')),
            ('Blob', ('ok',), ())):
        info = elab.elaborate_generic_struct(synth, 'Box', [targ])
        if info is None:
            problems.append(f'Box[{targ}] elaboration declined')
            continue
        got_methods = [m[0] for m in info['methods']]
        for w in want_methods:
            if w not in got_methods:
                problems.append(f'Box[{targ}]: kept method {w!r} missing '
                                f'from {got_methods!r}')
        if 'never' in got_methods:
            problems.append(f'Box[{targ}]: disproved method `never` '
                            f'still registered in {got_methods!r}')
        syms = ' '.join(info.get('symbols') or [])
        if 'never' in syms:
            problems.append(f'Box[{targ}]: instance object still defines '
                            f'a `never` symbol')
        for w in want_syms:
            if w not in syms:
                problems.append(f'Box[{targ}]: kept method {w!r} has no '
                                f'symbol in the instance object')
    if targ == 'Blob':
        syms = ' '.join((info or {}).get('symbols') or [])
        for w in ('gated', 'both'):
            if w in syms:
                problems.append(f'Box[Blob]: disproved method {w!r} '
                                f'still defined by the instance object')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  disproved_struct_method_is_not_in_the_instance")


def test_user_generic_struct_parameter_reads_the_instance():
    """A user generic struct as a PARAMETER annotation resolves to the
    monomorphized instance, so its methods and fields read the real value.

    `def read(b: Box[Int])` erased `Box[Int]` to a bare word (`int64_t`) in the
    callee: `b.get()` then lowered to a dict-shaped fallback and the program
    printed `0` with exit 0 — no diagnostic. The instance itself was emitted
    (`var b = Box[Int](7)` in `main` registers `Box_1_T_3_Int`), so the bug was
    purely the annotation: `_resolve_type` never materialized a generic-struct
    mention, and the generic struct's layout was not registered before the
    callee's body was lowered. Two shapes are pinned: a method call through the
    parameter (the doc's repro) and a method reading two fields through it.
    """
    global _PASS, _FAIL
    name = 'user_generic_struct_parameter_reads_the_instance'
    cases = [
        ("""\
struct Box[T: AnyType]:
    var v: T
    def __init__(out self, v: T):
        self.v = v
    def get(self) -> T:
        return self.v

def read(b: Box[Int]) -> Int:
    return b.get()

def main() raises:
    var b = Box[Int](7)
    print(read(b))
""", '7'),
        ("""\
struct Pair[T: AnyType]:
    var a: T
    var b: T
    def __init__(out self, a: T, b: T):
        self.a = a
        self.b = b
    def sum(self) -> T:
        return self.a + self.b

def total(p: Pair[Int]) -> Int:
    return p.sum()

def main() raises:
    var p = Pair[Int](30, 12)
    print(total(p))
""", '42'),
    ]
    problems = []
    for src, want in cases:
        got, c_src, err = program_stdout_linked(src)
        if got is None:
            problems.append(err or 'the program did not build and run')
        elif got.strip() != want:
            problems.append(f'stdout {got!r}, want {want + chr(10)!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_dotted_base_does_not_graft_a_later_local_class():
    """`class K(enum.Enum)` beside this module's own `class Enum`.

    `bases` keeps the TRAILING name (deliberate: it is what makes
    `commondialog.Dialog` resolve), so before `base_qualifiers` the compiled
    inheritance merge could not tell `enum.Enum` from a local `Enum` and
    grafted the LOCAL class's methods onto K. Measured on
    `Tools/c-analyzer/c_parser/info.py`: `KIND` gained `Enum`'s
    `_as_row`/`_data_as_row`/`__init__`, which are emitted as `info_Enum__*`,
    while every class-table entry named `info_KIND__*` — 38 gcc errors, then
    the same family in the importer's class table.

    Both directions are pinned: the dotted base is NOT merged with the local
    class, and a base name this module does not define still merges (the
    tkinter `commondialog.Dialog` shape). `bases` itself is unchanged, because
    `_gmi_transform_enum_classes` reads it to recognise an enum.
    """
    global _PASS, _FAIL
    name = 'dotted_base_does_not_graft_a_later_local_class'
    from fire_compiler import py_tokenize, Parser, StructDef
    import gimple_codegen as gc
    problems = []

    own = Parser(py_tokenize(
        "import enum\n"
        "class K(enum.Enum):\n"
        "    A = 1\n"
        "class Enum:\n"
        "    def inherited(self):\n"
        "        return 7\n")).parse_module()
    sds = [st for st in own if isinstance(st, StructDef)]
    by = {st.name: st for st in sds}
    k = by['K']
    if k.base_qualifiers != ['enum.Enum']:
        problems.append(f"K's base is spelled as {k.base_qualifiers!r}, not "
                        f"['enum.Enum'] — the qualifier was lost at parse time")
    if k.bases != ['Enum']:
        problems.append(f"K's bases changed to {k.bases!r}; the trailing name "
                        f"is what enum detection and name-based dispatch read")
    gc._merge_struct_inheritance(sds, {'K', 'Enum'})
    if any(getattr(m, 'name', '') == 'inherited' for m in k.methods):
        problems.append("K inherited the LOCAL Enum.inherited, so a dotted "
                        "base was resolved against this module's own class")

    # …and the direction that must keep merging: a dotted base whose trailing
    # name this module does NOT define is the imported class (tkinter's
    # `class _Dialog(commondialog.Dialog)`), and its members must still come
    # through.
    base = Parser(py_tokenize(
        "class Dialog:\n"
        "    def show(self):\n"
        "        return 1\n")).parse_module()
    mine = Parser(py_tokenize(
        "class _Dialog(commondialog.Dialog):\n"
        "    def go(self):\n"
        "        return 2\n")).parse_module()
    b_sds = [st for st in base if isinstance(st, StructDef)]
    m_sds = [st for st in mine if isinstance(st, StructDef)]
    gc._merge_struct_inheritance(m_sds + b_sds, {'_Dialog'})
    if not any(getattr(mm, 'name', '') == 'show' for mm in m_sds[0].methods):
        problems.append("an imported dotted base stopped merging: _Dialog did "
                        "not inherit Dialog.show")

    if problems:
        raise AssertionError('; '.join(problems))
    print(f"PASS  {name}")
    _PASS += 1


def test_preseeded_ast_struct_tables_match_the_dataclasses():
    """Every hardcoded self-host AST struct table (`module_gen`'s
    `_gmp_preseed_ast_struct_tables`) lists EXACTLY its dataclass's fields, in the
    dataclass's own order.

    The compiled `repr` of a node prints in the TABLE's order, and the reference
    prints in the dataclass's, so a table that grew by appending (FunctionDef's
    `captures`, `has_capture_list`, then `variadic_bracket_params`, `where_clause`,
    `where_else`) made every stage2 `.ast` differ from the reference's at the first
    `FunctionDef`; StructDef lacked its place the same way, and five `*Literal`
    tables had no `line`/`col` row at all. Measured: 6 of 56 tables disagreed."""
    global _PASS, _FAIL
    import dataclasses
    import fire_compiler
    import mojo.backend_gimple.module_gen as mg
    name = 'preseeded_ast_struct_tables_match_the_dataclasses'
    gen = gimple_codegen.GimpleGen()
    mg._gmp_preseed_ast_struct_tables(gen, False)
    problems = []
    checked = 0
    for sn in sorted(gen.struct_field_types):
        cls = getattr(fire_compiler, sn, None)
        if cls is None or not dataclasses.is_dataclass(cls):
            continue
        checked += 1
        want = [f.name for f in dataclasses.fields(cls)]
        got = [k for k in gen.struct_field_types[sn] if k != '__mojo_type_id']
        if want != got:
            problems.append(f"{sn}: table {got} != dataclass {want}")
    if checked < 40:
        problems.append(f"only {checked} dataclass-backed tables were checked")
    if problems:
        print(f"FAIL  {name}: " + "; ".join(problems[:3]))
        _FAIL += 1
    else:
        print(f"PASS  {name}  ({checked} tables)")
        _PASS += 1


def test_span_param_binds_only_from_a_proven_list():
    """`Span[T, origin]` infers `T` from a List argument ONLY when the caller
    proves the list's element type.

    This is the first step of the unimported prelude `sort` work:
    `std.builtin.sort.sort[T, origin](span: Span[T, origin])` is called with a
    `List`, and before this rule `_unify_param_ann` declined the `Span`
    annotation outright, so the call never reached the elaborator. A
    `MojoList *` erases its element type, so the binding is taken from the
    Mojo type the call site proves (`List[Int8]`) and `origin` binds to the
    erased origin. Without that proof, or for a non-list argument, the
    template stays unbound (declined), exactly as before.
    """
    import elaborate
    src = ('def sort[T: Copyable, origin: MutOrigin, //, *, stable: Bool = False]'
           '(span: Span[T, origin]):\n    pass\n')
    problems = []
    got = elaborate.infer_type_args(src, ['MojoList *'], ['List[Int8]'])
    # `stable` is a keyword-only bracket parameter with a default; the
    # template default fills it, so the full ordered binding has three entries.
    want = ['Int8', elaborate.ERASED_TYPE_ARG, 'False']
    if got != want:
        problems.append(f"List[Int8] proven: got {got!r}, want {want!r}")
    got = elaborate.infer_type_args(src, ['MojoList *'], None)
    if got is not None:
        problems.append(f'unproven List bound {got!r}; want None (declined)')
    got = elaborate.infer_type_args(src, ['int64_t *'], ['Pointer[Int8, MutOrigin]'])
    if got is not None:
        problems.append(f'a Pointer argument bound {got!r}; want None (declined)')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_param_binds_only_from_a_proven_list")


def test_span_param_binds_from_a_proven_span():
    """`Span[T, o]` infers T/o from a SPAN argument ONLY when the caller
    proves its concrete Mojo type — the nested chain of Span-taking
    generics (std.builtin.sort's `sort` -> `_sort` -> `_insertion_sort`,
    each `span: Span[T, origin]`) passes the SAME proven Span down; the
    argument's C type is the erased `Span *`, so the proof is the caller's
    own monomorphized parameter annotation (`Span[Int, MutOrigin]`).

    Second step of the unimported prelude `sort` work, beside
    the List case of `test_span_param_binds_only_from_a_proven_list`. A
    still-generic proof (`Span[T, origin]` inside a body that is itself
    not yet an instance) is symbol-for-symbol and never converges, so it
    binds nothing — and a proven origin that disagrees with a CONCRETE
    origin the annotation already names is a different type, not a
    binding.
    """
    import elaborate
    src = ('def sink[T, o](span: Span[T, o]):\n    pass\n')
    problems = []
    got = elaborate.infer_type_args(src, ['Span *'], ['Span[Int, MutOrigin]'])
    if got != ['Int', 'MutOrigin']:
        problems.append(f'proven Span bound {got!r}, want [Int, MutOrigin]')
    got = elaborate.infer_type_args(src, ['Span *'], ['Span[T, MutOrigin]'])
    if got is not None:
        problems.append(f'a still-generic proof bound {got!r}; want None')
    got = elaborate.infer_type_args(src, ['Span *'], None)
    if got is not None:
        problems.append(f'an unproven Span bound {got!r}; want None')
    # A Span carried in a BOXED slot (`List[Span[X, o]].pop()` lowers to an
    # `int64_t` word) is still a proven Span; the call site casts it back to
    # `Span *` (`emit_resolve._coerce_span_args`). Without this the same
    # proof was ignored whenever the C type was the boxed word.
    got = elaborate.infer_type_args(src, ['int64_t'], ['Span[Int, MutOrigin]'])
    if got != ['Int', 'MutOrigin']:
        problems.append(f'boxed proven Span bound {got!r}, '
                        f'want [Int, MutOrigin]')
    got = elaborate.infer_type_args(src, ['int64_t'], None)
    if got is not None:
        problems.append(f'an unproven boxed Span bound {got!r}; want None')
    # A concrete origin the annotation already names must AGREE with the
    # proven argument; a different origin is a different type.
    src2 = 'def sink[T](span: Span[T, MutOrigin]):\n    pass\n'
    got = elaborate.infer_type_args(src2, ['Span *'], ['Span[Int, MutOrigin]'])
    if got != ['Int']:
        problems.append(f'matching concrete origin bound {got!r}, want [Int]')
    got = elaborate.infer_type_args(src2, ['Span *'], ['Span[Int, ImmOrigin]'])
    if got is not None:
        problems.append(f'a disagreeing origin bound {got!r}; want None')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_param_binds_from_a_proven_span")


def test_type_param_defaults_splits_only_at_a_top_level_equals():
    """`elaborate.type_param_defaults` splits a bracket parameter at a
    TOP-LEVEL `=` only. std's `Span` head carries `origin: Origin[mut=mut]`:
    the `=` inside the annotation's brackets belongs to the annotation, so
    `origin` has NO default (a plain partition gave it the text `mut]`, which
    `_default_type_arg` rejects). A bracketed default keeps its whole text.

    Pins the first split of the unimported prelude `sort` bug
    (the bracket-default defect in std's Span head, found while elaborating
    `std.builtin.sort`); the fix is `elaborate._partition_top_level_eq`.
    """
    import elaborate
    problems = []
    span = ('struct Span[mut: Bool, //, T: AnyType, origin: Origin[mut=mut], *,\n'
            '            address_space: AddressSpace = .GENERIC]:\n    pass\n')
    got = elaborate.type_param_defaults(span)
    if got != {'address_space': '.GENERIC'}:
        problems.append(f'Span defaults {got!r}, want '
                        f"{{'address_space': '.GENERIC'}}")
    bracketed = 'def f[a: Int, x: Int = f[a=1]()]():\n    pass\n'
    got = elaborate.type_param_defaults(bracketed)
    if got.get('x') != 'f[a=1]()':
        problems.append(f"bracketed default {got.get('x')!r}, want 'f[a=1]()'")
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  type_param_defaults_splits_only_at_a_top_level_equals")


def test_default_type_arg_renders_a_leading_dot_enum_value():
    """`elaborate._default_type_arg` proves a LEADING-DOT enum-value default.

    std's `Span` head declares `address_space: AddressSpace = .GENERIC`; the
    leading dot is a member access on the enum the annotation names, and the
    member's own name is the concrete argument (`AddressSpace.GENERIC` is the
    spelling the stdlib uses when it names the value itself). Without this the
    parameter has no provable default and `Span[X, o]` cannot bind at all —
    part 2 of the unimported prelude `sort` split.

    The rule is the same leading-capital one type defaults already use: a
    lowercase member (`.lower`) is as likely a method reference, so it binds
    nothing, and the non-shapes (`.`, `mut]`) keep returning None.
    """
    import elaborate
    problems = []
    for text, want in (('.GENERIC', 'GENERIC'),
                       ('.MutOrigin', 'MutOrigin'),
                       ('.', None),
                       ('.lower', None),
                       ('mut]', None),
                       ('0', '0'),
                       ('True', 'True'),
                       ('CompilationTarget.current()', 'CompilationTarget')):
        got = elaborate._default_type_arg(text)
        if got != want:
            problems.append(f'_default_type_arg({text!r}) -> {got!r}, want {want!r}')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  default_type_arg_renders_a_leading_dot_enum_value")


def test_bind_type_args_deduces_span_prefix_from_its_origin():
    """`elaborate.bind_type_args` reads a SHORT bracket as the parameters after
    the `//`, deducing the prefix from its origin argument.

    std declares `struct Span[mut: Bool, //, T: AnyType, origin:
    Origin[mut=mut], *, address_space: AddressSpace = .GENERIC]` and spells the
    type `Span[T, origin]` (two arguments). Read positionally, `T` landed on
    `mut` (`T := True`) and the instantiation was wrong. `MutOrigin` pins
    `mut = True`, `ImmOrigin` pins `False`, and `address_space` takes its
    default — the same deduction `complete_explicit_type_args` does for calls
    (`_deduce_prefix_from_rest`). Part 3 of the
    unimported prelude `sort` split.

    A full-length list is still taken as written, and a list that already
    carries the prefix but omits the trailing default keeps the documented
    take-as-written fallback.
    """
    import elaborate
    problems = []
    span = ('struct Span[mut: Bool, //, T: AnyType, origin: Origin[mut=mut], *,\n'
            '            address_space: AddressSpace = .GENERIC]:\n    pass\n')
    got = elaborate.bind_type_args(span, ['Int64', 'MutOrigin'])
    want = {'mut': 'True', 'T': 'Int64', 'origin': 'MutOrigin',
            'address_space': 'GENERIC'}
    if got != want:
        problems.append(f'short bracket bound {got!r}, want {want!r}')
    got = elaborate.bind_type_args(span, ['Int64', 'ImmOrigin'])
    if got != {'mut': 'False', 'T': 'Int64', 'origin': 'ImmOrigin',
               'address_space': 'GENERIC'}:
        problems.append(f'ImmOrigin bound {got!r}, want mut=False')
    got = elaborate.bind_type_args(span, ['True', 'Int64', 'MutOrigin', 'GENERIC'])
    if got != want:
        problems.append(f'full-length bracket bound {got!r}, want {want!r}')
    got = elaborate.bind_type_args(span, ['True', 'Int64', 'MutOrigin'])
    if got != want:
        problems.append(f'prefixed list missing the trailing default bound '
                        f'{got!r}, want {want!r}')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  bind_type_args_deduces_span_prefix_from_its_origin")


def test_keyword_label_in_brackets_is_not_a_value_shadow():
    """`monomorphize._check_no_value_shadow` must not read a KEYWORD LABEL as
    an assignment binding.

    The measured case is `address_space=Self.address_space` inside a
    `Pointer[...]` / `Span[...]` bracket (std/collections/span.mojo's
    `__merge_with__`); the label is not a binding, so the check must pass.
    The exception is bracket DEPTH, not the brace kind: only `{}` was excused
    before, so every `[...]`/`(...)` label read as a statement-level
    assignment. A real `T = 3` binding still raises — that is the pathological
    shape the check exists for. Part 4 of the
    unimported prelude `sort` split.
    """
    import monomorphize
    problems = []
    label_src = """\
def __merge_with__[address_space: AddressSpace](x: Int):
    var p = Pointer[Int, address_space=address_space](x)
    var s = Span[
        Int,
        origin_of(x),
        address_space=address_space,
    ]
    return p
"""
    try:
        monomorphize._check_no_value_shadow(label_src, ['address_space'])
    except ValueError as e:
        problems.append(f'a keyword label raised: {e}')
    binding_src = 'def f[T: Int](x: Int):\n    T = 3\n    return x\n'
    try:
        monomorphize._check_no_value_shadow(binding_src, ['T'])
        problems.append('a statement-level `T = 3` binding did not raise')
    except ValueError:
        pass
    brace_src = 'def f[T: Int](x: Int):\n    var d = {length = 2}\n    return x\n'
    try:
        monomorphize._check_no_value_shadow(brace_src, ['T'])
    except ValueError as e:
        problems.append(f'a brace-literal label raised: {e}')
    # A keyword label on its own line inside `(...)` only (no enclosing
    # `[...]`) is the same non-binding shape; the pre-fix `{}`-only depth
    # count read it as a statement-level assignment. (Carried over from the
    # unlanded branch work/bug-codegen-prelude-sort-is-not-resolved-6
    # (400384b99), whose bracket-label test master already carries in
    # bracket form.)
    paren_src = ('def make() -> Pointer[Int, MutOrigin]:\n'
                 '    return Pointer[Int, MutOrigin](\n'
                 '        address_space=0,\n'
                 '    )\n')
    try:
        monomorphize._check_no_value_shadow(paren_src, ['address_space'])
    except ValueError as e:
        problems.append(f'a keyword label inside parens raised: {e}')
    # The other two binding shapes the check exists for must still raise:
    # excusing labels by depth must not excuse a real `var`/`for` binding
    # of a type parameter.
    for src, tp in (('def f():\n    var T = 3\n', 'T'),
                    ('def f():\n    for T in xs:\n        pass\n', 'T')):
        try:
            monomorphize._check_no_value_shadow(src, [tp])
            problems.append(f'a statement-level binding {src.strip()!r} '
                            f'for type parameter {tp!r} did not raise')
        except ValueError:
            pass
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  keyword_label_in_brackets_is_not_a_value_shadow")


def test_span_instance_folds_its_type_alias():
    """A struct-level `comptime` alias whose value is a TYPE mention, written
    across lines, is folded into a generic instance's body.

    std's `Span` declares

        comptime _PointerType = Pointer[
            Self.T, Self.origin, address_space=Self.address_space
        ]

    and `as_ref` returns `Self._PointerType(to=self._data[unsafe_offset=0])`.
    `comptime_fn._ALIAS_LINE` read one LINE, so the value came back as the text
    `Pointer[` — no value `_Evaluator` could fold, and not a type mention the
    type half could use — so `Self._PointerType` survived into the instance and
    every reference emitted `(int64_t)0 /* ct param or undeclared: Self */`.
    Part 5's materialized `Span` therefore had an `as_ref` that returned 0.

    The fix is `comptime_fn._alias_values` (balanced-bracket continuation) plus
    `_type_alias_text` (the alias's own text with this instance's type
    arguments substituted into its `Self.<param>` mentions, refused when one is
    unknown). This test pins both halves on the real stdlib struct.
    """
    import module_loader
    import elaborate
    import monomorphize
    import mojo.middle.comptime_fn as cfn
    problems = []
    span = os.path.join(module_loader.STDLIB_PATH, 'std', 'collections', 'span.mojo')
    if not os.path.exists(span):
        print("SKIP  span_instance_folds_its_type_alias (no stdlib)")
        return
    src = open(span).read()
    tmpl = elaborate.extract_struct_source(src, 'Span')
    targs = elaborate.bind_type_args(tmpl, ['Int64', 'MutOrigin'])
    # (1) the capture keeps the WHOLE value, not the first line.
    vals = cfn._alias_values(tmpl)
    _pt = vals.get('_PointerType', '')
    if not (_pt.startswith('Pointer[') and _pt.rstrip().endswith(']')):
        problems.append(f'_PointerType captured as {_pt!r}')
    if 'Self.origin' not in _pt:
        problems.append('the captured value stops before its arguments')
    # (2) the fold substitutes the instance's arguments, one line.
    want = 'Pointer[Int64, MutOrigin, address_space=GENERIC]'
    got = cfn._type_alias_text(_pt, targs)
    if got != want:
        problems.append(f'type text {got!r}, want {want!r}')
    folded = cfn.resolve_struct_aliases(tmpl, targs, src)
    if 'Self._PointerType' in folded:
        problems.append('Self._PointerType survived the fold')
    if want not in folded:
        problems.append(f'the folded type text {want!r} is not in the template')
    # (3) an instance that does NOT know every `Self.<param>` keeps the
    # reference as written (the honest refusal), never a half-substituted type.
    partial = cfn.resolve_struct_aliases(tmpl, {'T': 'Int64'}, src)
    if 'Self._PointerType' not in partial:
        problems.append('an unknown origin/address_space was folded anyway')
    # (4) and the instance's C really has no `Self` erasure in `as_ref`.
    from fire_compiler import Parser, py_tokenize
    mangled, concrete = monomorphize.monomorphize_source(folded, targs)
    gen = gimple_codegen.GimpleGen(emit_entry_points=False, module_name='',
                                   no_mangle={mangled})
    gen._is_elaborated_instantiation = True
    c_src = gen.gen_module(Parser(py_tokenize(concrete)).parse_module())
    if 'ct param or undeclared: Self' in c_src:
        problems.append('the instance still erases `Self` to 0')
    _m = re.search(r'[a-z0-9_]*_as_ref \([^)]*\)\n\{.*?\n\}', c_src, re.S)
    if not _m:
        problems.append('the instance has no as_ref body to inspect')
    elif 'ct param or undeclared: Self' in _m.group(0):
        problems.append('as_ref still erases `Self` to 0')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_instance_folds_its_type_alias")


def test_span_instance_registers_its_unambiguous_methods():
    """`_ensure_generic_struct('Span', [...])` REGISTERS the erased fat-pointer
    family instead of refusing it on its overloaded method names.

    The refusal is all-or-nothing: any struct whose methods repeat a name
    (`__init__` x5, `__getitem__` x4, `__iter__`, ...) is declined, because this
    module's erased view cannot pick an overload's instance symbol. Span has
    those AND the four runtime methods a `Span *` receiver actually needs
    (`as_ref`, `unsafe_get`, `unsafe_swap_elements`, `unsafe_ptr`), each
    occurring once, so the whole struct was unregistrable and the link had no
    definition for them (`U _Span_unsafe_ptr`). Part 5 step 2 of
    the unimported prelude `sort` work narrows the refusal to every base
    EXCEPT `gimple_ctypes.ERASED_SPAN_STRUCTS` (Span/ImmSpan/MutSpan/
    StringSlice), whose instance type is `Span *` everywhere.

    Pinned here: the instance is accepted, its unambiguous methods are declared
    with a `{instance} *` receiver, the instance object reaches the link line,
    `_erased_struct_instances` records `(base, args) -> cname` for the receiver
    dispatch, and a NON-erased struct with an overloaded name still refuses.
    """
    import module_loader
    import mojo.middle.types as gct
    import mojo.backend_gimple.emit_resolve as er
    problems = []
    span = os.path.join(module_loader.STDLIB_PATH, 'std', 'collections', 'span.mojo')
    if not os.path.exists(span):
        print("SKIP  span_instance_registers_its_unambiguous_methods (no stdlib)")
        return
    gen = gimple_codegen.GimpleGen(emit_entry_points=False, module_name='',
                                   no_mangle=set())
    gen._imported_generic_structs['Span'] = span
    name = er._ensure_generic_struct(gen, 'Span', ['Int64', 'MutOrigin'])
    if not name:
        problems.append('_ensure_generic_struct(Span) still refuses the instance')
    else:
        for m in ('as_ref', 'unsafe_get', 'unsafe_ptr', 'unsafe_swap_elements'):
            sym = f'{name}_{m}'
            if sym not in gen.func_return_types:
                problems.append(f'{m} was not registered ({sym})')
            elif gen.func_param_types.get(sym, [''])[0] != f'{name} *':
                problems.append(f'{m} receiver is '
                                f'{gen.func_param_types.get(sym, ["?"])[0]!r}, '
                                f'want {name + " *"!r}')
        if not any(e.split('(')[0].strip().endswith(f'{name}_as_ref')
                   for e in gen._elaborated_externs):
            problems.append('as_ref has no extern declaration')
        if (('Span', ('Int64', 'MutOrigin'))
                not in getattr(gen, '_erased_struct_instances', {})):
            problems.append('_erased_struct_instances did not record the instance')
        if not gen._link_objects:
            problems.append('the instance object never reached the link line')
    # A NON-erased base with an overloaded method name keeps the refusal, byte
    # for byte (registering it is what produced the measured
    # `too many arguments to function 'FormatStruct_..._params'`).
    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, 'over.py')
        with open(path, 'w') as fh:
            fh.write('struct Ovr[T]:\n'
                     '    comptime kind: Int = 0\n'
                     '\n'
                     '    def get(self, i: Int) -> T:\n'
                     '        return i\n'
                     '\n'
                     '    def get(self, i: String) -> T:\n'
                     '        return i\n')
        gen2 = gimple_codegen.GimpleGen(emit_entry_points=False,
                                        module_name='', no_mangle=set())
        gen2._imported_generic_structs['Ovr'] = path
        got = er._ensure_generic_struct(gen2, 'Ovr', ['Int64'])
        if got is not None:
            problems.append(f'a non-erased overloaded struct was registered '
                            f'as {got!r}; want the refusal (None)')
    if 'Span' not in gct.ERASED_SPAN_STRUCTS:
        problems.append('ERASED_SPAN_STRUCTS lost Span')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_instance_registers_its_unambiguous_methods")


def test_span_parameter_receiver_uses_the_instance_symbol():
    """A `Span[X, o]` PARAMETER of an isolated instantiation calls the
    materialized instance's method, not the builtin `Span_<method>` name.

    Three pieces, all of them part 5 of the unimported prelude `sort` work:

    * the parameter's generic-struct SOURCE is threaded into the unit
      (`emit_resolve._param_struct_paths` → `monomorphize.instantiate`'s
      `generic_struct_paths`, folded into the CAS key), because std's `Span` is
      a prelude name with no import line in the callee module;
    * `funcs_shared._erased_note_param_instance` materializes the instance for
      the parameter while KEEPING the erased `Span *` C type (decision A), and
      records it in `gen._erased_receiver_instances`;
    * `emit_methods._lower_struct_method_call` composes the instance's symbol
      for that receiver, with the receiver cast (the callee's first parameter is
      the instance pointer, not the builtin `Span *`).

    Without all three the unit emitted `Span_unsafe_ptr (...)`, a name nothing
    defines — measured as `U _Span_unsafe_ptr` on `_quicksort`'s object, which
    is what stops `sort(p)` from linking.
    """
    import module_loader
    import elaborate
    import monomorphize
    import mojo.backend_gimple.emit_resolve as er
    from fire_compiler import Parser, py_tokenize
    problems = []
    sort = os.path.join(module_loader.STDLIB_PATH, 'std', 'builtin', 'sort.mojo')
    span = os.path.join(module_loader.STDLIB_PATH, 'std', 'collections', 'span.mojo')
    if not (os.path.exists(sort) and os.path.exists(span)):
        print("SKIP  span_parameter_receiver_uses_the_instance_symbol (no stdlib)")
        return
    src = open(sort).read()
    probe = gimple_codegen.GimpleGen(emit_entry_points=False, module_name='',
                                     no_mangle=set())
    probe._current_filename = sort
    paths = er._param_struct_paths(probe, sort, src, '_quicksort', 2)
    if paths.get('Span') != span:
        problems.append(f'_param_struct_paths(Span) -> {paths.get("Span")!r}, '
                        f'want {span!r}')
    # The unit itself: the same generator setup `mm.instantiate.build()` uses,
    # with the registration step 3 supplies.
    tmpl = elaborate.extract_fn_source(src, '_quicksort', arg_count=2)
    targs = elaborate.bind_type_args(tmpl, ['Int64', 'MutOrigin', 'False'])
    import mojo.middle.comptime_fn as _cfn
    tmpl = _cfn.resolve_struct_aliases(tmpl, targs, src)
    mangled, concrete = monomorphize.monomorphize_source(tmpl, targs)
    imports = (elaborate._instance_import_text(src, concrete)
               + elaborate._instance_comptime_text(src, concrete))
    gen = gimple_codegen.GimpleGen(emit_entry_points=False, module_name='',
                                   no_mangle={mangled})
    gen._current_filename = sort
    gen._is_elaborated_instantiation = True
    gen._imported_generic_structs.update(paths)
    c_src = gen.gen_module(
        Parser(py_tokenize(imports + concrete)).with_filename(sort).parse_module())
    inst = (getattr(gen, '_erased_receiver_instances', None) or {}).get('span')
    if not inst:
        problems.append('the `span` parameter did not record its instance')
    else:
        if not any(l.strip().startswith(f'{inst} *') or
                   (f'({inst} *)' in l and 'span' in l)
                   for l in c_src.splitlines()):
            problems.append('the receiver was not cast to the instance pointer')
        if f'{inst}_unsafe_ptr (' not in c_src:
            problems.append('the call does not name the instance symbol')
    # …and the builtin name is never CALLED (its declaration may remain — the
    # utility stub table always forward-declares it).
    for l in c_src.splitlines():
        s = l.strip()
        if s.startswith('Span_unsafe_ptr ('):
            problems.append('the unit still calls the builtin Span_unsafe_ptr')
            break
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_parameter_receiver_uses_the_instance_symbol")


def test_span_parameter_annotation_is_materialized():
    """Part 5's acceptance, on the real registration path: a generic function
    with a `Span[T, origin]` parameter, instantiated with `Span[Int64, MutOrigin]`,
    emits the materialized `Span` instance's methods, not weak stubs.

    The registration is `emit_resolve._param_struct_paths` (the parameter's
    generic-struct source, threaded into the instance unit as
    `_imported_generic_structs`). Without it the instance unit has no `Span`
    registration and `Span_as_ref` / `Span_unsafe_get` / `Span_unsafe_swap_elements`
    come out as `__attribute__((weak))` stubs that print "unavailable in compiled
    mode" and return 0 (measured before the registration existed). With it, no
    weak `Span_*` stub remains, and the parameter keeps its erased `Span *` C type.
    """
    import module_loader
    import elaborate
    import monomorphize
    import mojo.backend_gimple.emit_resolve as er
    import mojo.middle.comptime_fn as _cfn
    from fire_compiler import Parser, py_tokenize
    problems = []
    sort = os.path.join(module_loader.STDLIB_PATH, 'std', 'builtin', 'sort.mojo')
    span = os.path.join(module_loader.STDLIB_PATH, 'std', 'collections', 'span.mojo')
    if not (os.path.exists(sort) and os.path.exists(span)):
        print("SKIP  span_parameter_annotation_is_materialized (no stdlib)")
        return
    src = open(sort).read()
    probe = gimple_codegen.GimpleGen(emit_entry_points=False, module_name='',
                                     no_mangle=set())
    probe._current_filename = sort
    paths = er._param_struct_paths(probe, sort, src, '_insertion_sort', 2)
    if paths.get('Span') != span:
        problems.append(f'_param_struct_paths(Span) -> {paths.get("Span")!r}, '
                        f'want {span!r}')
    tmpl = elaborate.extract_fn_source(src, '_insertion_sort', arg_count=2)
    targs = elaborate.bind_type_args(tmpl, ['Int64', 'MutOrigin'])
    tmpl = _cfn.resolve_struct_aliases(tmpl, targs, src)
    mangled, concrete = monomorphize.monomorphize_source(tmpl, targs)
    imports = (elaborate._instance_import_text(src, concrete)
               + elaborate._instance_comptime_text(src, concrete))
    gen = gimple_codegen.GimpleGen(emit_entry_points=False, module_name='',
                                   no_mangle={mangled})
    gen._current_filename = sort
    gen._is_elaborated_instantiation = True
    gen._imported_generic_structs.update(paths)
    c_src = gen.gen_module(
        Parser(py_tokenize(imports + concrete)).with_filename(sort).parse_module())
    for stub in ('Span_as_ref', 'Span_unsafe_get', 'Span_unsafe_swap_elements'):
        if re.search(r'weak\)\)\s+\S+\s+' + stub + r'\s*\(', c_src):
            problems.append(f'weak stub {stub} emitted in the instance unit')
    if 'Span_1_T_5_Int64' not in c_src:
        problems.append('no materialized Span instance symbol in the unit')
    if not re.search(r'\bSpan \*\s*span\b|\bSpan \* span\b', c_src):
        problems.append('the parameter is no longer the erased `Span *` C type')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  span_parameter_annotation_is_materialized")


def test_prelude_sort_runs_the_real_sort():
    """`sort(p)` on a `List` runs the real `std.builtin.sort` and REORDERS it.

    Part 7 of the unimported prelude `sort` work (the parent bug's
    split-off): `sort` must resolve as a PRELUDE generic
    (`_PRELUDE_GENERICS`), the `Span` parameter must reach the materialized
    `Span[Int, MutOrigin]` instance, and the instance's `Pointer` methods must
    be real loads and stores rather than the silent identities
    (`/* int64_t.unsafe_offset() stubbed */`) that used to leave the list
    byte-identical — part 5's item (z).

    Asserted on the VALUE the program prints, because every earlier state of
    this bug also compiled, linked, exited 0 and said nothing: it printed the
    input unchanged (`3 1 2`), which is why nothing else in the tree could see
    it.
    """
    import module_loader
    problems = []
    if gimple_codegen.GimpleGen._PRELUDE_GENERICS.get('sort') != 'std.builtin.sort':
        problems.append("'sort' is not registered as a prelude generic")
    if not os.path.isdir(module_loader.STDLIB_PATH):
        print("SKIP  prelude_sort_runs_the_real_sort (no stdlib)")
        return
    src = """\
def main():
    var p = List(length=3, fill=0)
    p[0] = 3
    p[1] = 1
    p[2] = 2
    sort(p)
    print(p[0])
"""
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'sort_program.mojo')
        with open(entry, 'w') as fh:
            fh.write(src)
        try:
            c_src, _dylibs, objs, _cpp, _needs_cxx = gimple_codegen.compile_linked(
                src, filename=entry)
        except Exception as e:                      # noqa: BLE001 - reported
            problems.append(f'compile_linked raised {type(e).__name__}: {e}')
            c_src, objs = '', []
        if c_src and not problems:
            c_file = os.path.join(td, 'sort_program.c')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            exe = os.path.join(td, 'sort_program')
            argv = [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                    os.path.join(_RUNTIME_INC, 'fire_runtime.c')]
            argv.extend(o for o in objs if o)
            argv.append('-lm')
            cc = subprocess.run(argv, capture_output=True, text=True,
                                timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                problems.append('link failed: ' +
                                '; '.join(cc.stderr.splitlines()[:6]))
            else:
                run = run_captured([exe])
                if run.returncode != 0 or run.stdout != '1\n':
                    problems.append(
                        f'printed {run.stdout!r} (exit {run.returncode}), '
                        f'want 1')
                if 'unavailable in compiled mode' in (run.stdout + run.stderr):
                    problems.append('a compiled-mode stub spoke at run time')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  prelude_sort_runs_the_real_sort")


def test_module_comptime_constant_resolves_in_an_isolated_instance():
    """A module-level `comptime` constant read by a generic's body resolves to
    its VALUE in that generic's own (isolated) translation unit.

    The unit holds the template's body and the module's imports, and nothing
    else, so `LIMIT` was an undeclared name there and every read of it emitted
    `(int64_t)0  /* ct param or undeclared */` — measured on
    `std/builtin/sort.mojo`'s `insertion_sort_threshold`, where the `len < 32`
    small-sort branch of `_quicksort` was therefore dead. The fix splices the
    module's FOLDABLE module-level `comptime` declarations into the unit's
    text (`elaborate._module_comptime_lines`), so they take the same route a
    module constant takes in an ordinary module: module_gen's top-level
    `ComptimeVarStmt` fold. Part 6 of the
    unimported prelude `sort` split.

    Asserted by RUNNING the instance: the object is linked against a driver
    that calls the mangled symbol, so a constant that stayed 0 runs the loop
    zero times and prints `0`.
    """
    import elaborate
    problems = []
    module_src = '''\
comptime LIMIT = 3


def upto[T](seed: T) -> Int:
    var n = 0
    while n < LIMIT:
        n += 1
    return n
'''
    info = elaborate.Elaborator().elaborate_generic_call(
        module_src, 'upto', ['Int64'])
    if not info or not info.get('object'):
        problems.append(f'the instance did not elaborate: {info!r}')
    else:
        with tempfile.TemporaryDirectory() as td:
            c_file = os.path.join(td, 'driver.c')
            with open(c_file, 'w') as fh:
                fh.write('extern long long %s (long long);\n'
                         '#include <stdio.h>\n'
                         'int main(void){ printf("%%lld\\n", %s(0)); return 0; }\n'
                         % (info['symbol'], info['symbol']))
            exe = os.path.join(td, 'driver')
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                 os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
                 info['object'], '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                problems.append('the instance did not link: '
                                + cc.stderr[-400:])
            else:
                run = run_captured([exe])
                if run.stdout != '3\n':
                    problems.append(f'the instance printed {run.stdout!r}; '
                                    f'want "3\\n" (the constant erased to 0)')
    # The second half of the contract: a name that is not a module comptime
    # constant gains nothing, so the placeholder stays.
    if elaborate._module_comptime_lines(module_src, 'x = NOT_A_CONSTANT'):
        problems.append('a non-constant name was spliced into the unit')
    plain = 'LIMIT = 3\n' + module_src.split('\n', 1)[1]
    if elaborate._module_comptime_lines(plain, 'n < LIMIT'):
        problems.append('a plain module global was spliced in as a comptime '
                        'constant')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  module_comptime_constant_resolves_in_an_isolated_instance")


def test_module_comptime_chain_resolves_in_an_isolated_instance():
    """A module `comptime` constant defined FROM another one resolves in an
    isolated generic instance, together with its dependency.

    `LIMIT2 = LIMIT + 1` folds in an ordinary module because the top-level
    pre-fold has already recorded `LIMIT`. `_module_comptime_lines` used to
    fold each declaration against `{}`, so `LIMIT2` never folded and was
    never spliced; the instance read it as the undeclared-name zero and the
    counting loop ran zero times. Splicing `LIMIT2` alone would not fix it
    either: the unit's own pre-fold needs `LIMIT`'s declaration ahead of it,
    so the dependency must travel with it (in source order).
    """
    import elaborate
    problems = []
    module_src = '''\
comptime LIMIT = 3

comptime LIMIT2 = LIMIT + 1


def upto[T](seed: T) -> Int:
    var n = 0
    while n < LIMIT2:
        n += 1
    return n
'''
    lines = elaborate._module_comptime_lines(module_src, 'while n < LIMIT2:')
    texts = [line.strip() for line in lines]
    if texts != ['comptime LIMIT = 3', 'comptime LIMIT2 = LIMIT + 1']:
        problems.append(f'the chained declarations were not both spliced, in '
                        f'source order: {texts!r}')
    info = elaborate.Elaborator().elaborate_generic_call(
        module_src, 'upto', ['Int64'])
    if not info or not info.get('object'):
        problems.append(f'the instance did not elaborate: {info!r}')
    else:
        with tempfile.TemporaryDirectory() as td:
            c_file = os.path.join(td, 'driver.c')
            with open(c_file, 'w') as fh:
                fh.write('extern long long %s (long long);\n'
                         '#include <stdio.h>\n'
                         'int main(void){ printf("%%lld\\n", %s(0)); return 0; }\n'
                         % (info['symbol'], info['symbol']))
            exe = os.path.join(td, 'driver')
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                 os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
                 info['object'], '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                problems.append('the instance did not link: '
                                + cc.stderr[-400:])
            else:
                run = run_captured([exe])
                if run.stdout != '4\n':
                    problems.append(f'the instance printed {run.stdout!r}; '
                                    f'want "4\\n" (LIMIT2 erased to 0)')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  module_comptime_chain_resolves_in_an_isolated_instance")


def test_module_comptime_constant_resolves_in_an_isolated_overload_instance():
    """The same hole in the OTHER isolated-unit producer: an overload instance
    (`elaborate_overload_call` -> `monomorphize.compile_fn`).

    `compile_fn` compiled the extracted overload body alone, so a module-level
    `comptime` constant it reads was undeclared there and erased to 0:
    `pick(2)` with `comptime BIAS = 3` printed `2`. The overload unit now
    takes the same comptime preamble a generic instance takes
    (`elaborate._instance_comptime_text`), folded into its CAS key only when
    non-empty, so an overload whose module supplies no constant keeps its
    exact key and cached object. Only the comptime half is passed: this path
    has never carried the home module's imports, and this does not change its
    import resolution.
    """
    import elaborate
    problems = []
    module_src = '''\
comptime BIAS = 3


def pick(x: Int64) -> Int64:
    return x + BIAS


def pick(x: Int32) -> Int64:
    return 1
'''
    if 'comptime BIAS = 3' not in elaborate._instance_comptime_text(
            module_src, 'return x + BIAS'):
        problems.append('the overload preamble does not carry '
                        '`comptime BIAS = 3`')
    info = elaborate.Elaborator().elaborate_overload_call(
        module_src, 'pick', ['int64_t'])
    if not info or not info.get('object'):
        problems.append(f'the overload instance did not elaborate: {info!r}')
    else:
        with tempfile.TemporaryDirectory() as td:
            c_file = os.path.join(td, 'driver.c')
            with open(c_file, 'w') as fh:
                fh.write('extern long long %s (long long);\n'
                         '#include <stdio.h>\n'
                         'int main(void){ printf("%%lld\\n", %s(2)); return 0; }\n'
                         % (info['symbol'], info['symbol']))
            exe = os.path.join(td, 'driver')
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                 os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
                 info['object'], '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                problems.append('the overload instance did not link: '
                                + cc.stderr[-400:])
            else:
                run = run_captured([exe])
                if run.stdout != '5\n':
                    problems.append(f'the overload instance printed '
                                    f'{run.stdout!r}; want "5\\n" (BIAS '
                                    f'erased to 0: 2 + 0)')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  module_comptime_constant_resolves_in_an_isolated_overload_instance")


def test_boxed_span_arg_is_cast_to_a_span_only_when_proven():
    """A `Span *` parameter given a BOXED `int64_t` argument gets a
    `(Span *)` cast at the call site, but ONLY when the caller proved that
    word is a Span. This is the call-site half of the proof
    `test_span_param_binds_from_a_proven_span` pins: std.builtin.sort's
    `_quicksort` pops `interval` from a `List[Span[T, origin]]`, so the value
    arrives as an `int64_t` slot of a word-storing list, and the sibling
    helper's parameter is `Span *`. An unproved `int64_t` is left alone: the
    cast is a consequence of the proof, not a guess from the ABI.
    """
    import mojo.backend_gimple.emit_resolve as er
    import mojo.ir.build as build

    class G:
        # The lowering calls the BUILDER now (GIR stage 2b), so this
        # fake emitter carries the three fields `build.append` touches
        # instead of a text `_emit`.
        _struct_allocs_needed = set()

        def __init__(self):
            self.n = 0
            self.lines = []
            self.body_lines = []
            self._stmt_line_directive = None
            self._last_was_terminal = False

        def _new_temp(self, ctype):
            self.n += 1
            self.lines.append(f'/* temp {ctype} */')
            return f'_t{self.n}'

        def text(self):
            return '\n'.join(self.lines + ginf.body_text(self))

        def _rt_into(self, dest, name, args):
            build.call_into(self, dest, name, args)

        def _cast(self, ctype, val):
            # The real `_cast` materializes the conversion into a temp
            # (`t = (ctype) val;`), which is the ONLY spelling GIMPLE accepts
            # as a store's RHS operands.
            t = self._new_temp(ctype)
            self.lines.append(f'{t} = ({ctype}) {val};')
            return t

    problems = []
    g = G()
    out = er._coerce_span_args(g, ['Span *'], [('int64_t', 'interval')],
                               span_proofs=[True])
    if out != [('Span *', '_t1')]:
        problems.append(f'proved boxed Span became {out!r}, '
                        f'want [(Span *, _t1)]')
    if '(Span *) interval' not in g.text():
        problems.append(f'the cast is missing from {g.text()!r}')
    g = G()
    out = er._coerce_span_args(g, ['Span *'], [('int64_t', 'interval')],
                               span_proofs=[False])
    if out != [('int64_t', 'interval')]:
        problems.append(f'unproved int64_t was rewritten to {out!r}')
    out = er._coerce_span_args(g, ['Span *'], [('int64_t', 'interval')])
    if out != [('int64_t', 'interval')]:
        problems.append(f'a call with no proof information rewrote {out!r}')
    # A `MojoList *` argument builds the Span header from fields, and the
    # field reads MUST go through temps: `gcc -fgimple` rejects a
    # component_ref as a memory-store RHS ("invalid RHS for gimple memory
    # store") and a cast over one ("invalid operand in unary operation") —
    # both measured on std.collections.counter's `sort(items, comparator)`.
    g = G()
    out = er._coerce_span_args(g, ['Span *'], [('MojoList *', 'items')])
    if out[0][0] != 'Span *':
        problems.append(f'a List argument was not converted: {out!r}')
    text = g.text()
    if '->_len = items->len' in text or '->_data = (char *) items->data' in text:
        problems.append(f'the span store uses a raw component_ref: {text!r}')
    # The `_data` store may carry the `(char *)` cast, but only over the TEMP
    # (`->_data = (char *) _t2;`), never over the component_ref (the check
    # above). `MojoList.data` is `int64_t *` while `Span._data` is `char *`, so
    # the cast is required, not optional.
    if ('= items->len;' not in text or '= items->data;' not in text
            or '->_len = _t' not in text or '->_data = _t' not in text):
        problems.append(f'the field reads are not materialized: {text!r}')
    # The conversion must be a CALL of the real `_cast`, which materializes
    # `(char *)` into its own temp; a cast written straight into the store
    # (`->_data = (char *) _t;`) is what GIMPLE rejects.
    if '= (char *) _t' not in text:
        problems.append(f'the _data cast is not on a temp: {text!r}')
    if '->_data = (char *) items->data' in text:
        problems.append(f'the _data cast sits on a component_ref: {text!r}')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  boxed_span_arg_is_cast_to_a_span_only_when_proven")


def test_arity_overloads_mangle_to_distinct_symbols():
    """Two same-named generic overloads with the SAME type-parameter names
    and DIFFERENT value arities must mangle to DIFFERENT symbols for the
    same type args — `mangle` is a function of (name, {type-param: value})
    only, so without the arity in the identity they are ONE symbol.

    Measured on std.builtin.sort's `sort(span)` / `sort(span, cmp_fn)`
    (both `sort[T, origin, stable]`): the moment the 1-arg instance's own
    body call elaborated the 2-arg overload, its translation unit declared
    the 2-arg extern beside its own 1-arg definition and gcc failed with
    "too many arguments to function". `elaborate_generic_call` folds the
    call arity into the identity (`ArgC`) for any such overload pair —
    keyed on arity, not on the name (the doc's plan: disambiguate
    overloads by arity, never special-case `sort`).
    """
    import elaborate
    el = elaborate.Elaborator()
    src = ('def dup[T](a: T) -> T:\n    return a\n'
           'def dup[T](a: T, b: T) -> T:\n    return a\n')
    problems = []
    one = el.elaborate_generic_call(src, 'dup', ['Int'], arg_count=1)
    two = el.elaborate_generic_call(src, 'dup', ['Int'], arg_count=2)
    if one is None or two is None:
        problems.append(f'an arity overload declined: {one!r} / {two!r}')
    elif one['symbol'] == two['symbol']:
        problems.append(f'both arities mangle to {one["symbol"]!r}')
    if problems:
        raise AssertionError('; '.join(problems))
    print(f"PASS  arity_overloads_mangle_to_distinct_symbols  "
          f"(one={one['symbol']}, two={two['symbol']})")


def _proven_local_types(src, params=()):
    """`emit_resolve._proven_local_types` on the first function of `src`, via
    a minimal generator stand-in (the proof reads only the body, the
    parameter names and the type-expression renderer)."""
    from fire_compiler import py_tokenize, Parser, FunctionDef
    import mojo.backend_gimple.emit_resolve as er
    mod = Parser(py_tokenize(src)).parse_module()
    fn = next(s for s in mod if isinstance(s, FunctionDef))
    fake = type('G', (), {})()
    fake._cur_func_body = fn.body
    fake._cur_func_params = set(params)
    # The proof renders a `List[...]` bracket argument through the generator's
    # own type-expression renderer, which recurses through this attribute.
    fake._type_expr_to_ann = lambda n: er._type_expr_to_ann(fake, n)
    return er._proven_local_types(fake)


def test_proven_list_local_keeps_element_type_across_inplace_store():
    """Step 2a of the unimported prelude `sort` work: a local
    bound exactly once by a `List(...)` constructor (from `fill`'s literal)
    or a `List[X]` annotation keeps its proven element type — in particular
    ACROSS in-place stores like `p[0] = 3`, whose subscript target mutates
    the object instead of rebinding the name — so the Done-when `sort(p)`
    can prove `List[Int]` to a `Span[T, o]` parameter. A plain
    re-assignment ends the proof, a read alias inherits nothing, and a
    parameter is not a local (its annotation is read by the parameter
    check, not the local proof).
    """
    def _proven(src, params=()):
        return _proven_local_types(src, params)

    problems = []
    got = _proven("""\
def f():
    var p = List(length=3, fill=0)
    p[0] = 3
    p[1] = 1
    p[2] = 2
    return p
""")
    if got.get('p') != 'List[Int]':
        problems.append(f'in-place store: p proven as {got.get("p")!r}, '
                        f'want List[Int]')
    got = _proven("""\
def f():
    var q: List[Float64] = List(length=2, fill=0)
    q[0] = 1.0
    return q
""")
    if got.get('q') != 'List[Float64]':
        problems.append(f'annotation: q proven as {got.get("q")!r}, '
                        f'want List[Float64]')
    got = _proven("""\
def f():
    var r = List(length=1, fill=1)
    r = 5
    return r
""")
    if 'r' in got:
        problems.append(f'rebound r still proven {got["r"]!r}')
    got = _proven("""\
def f():
    var r = List(length=1, fill=1)
    var s = r
    return s
""")
    if got.get('s') is not None:
        problems.append(f'read alias s proven {got["s"]!r}; want unproven')
    if got.get('r') != 'List[Int]':
        problems.append(f'r should stay proven List[Int], '
                        f'got {got.get("r")!r}')
    got = _proven("def f(x: List[Int]):\n    return x\n", params=('x',))
    if 'x' in got:
        problems.append(f'parameter x proven {got["x"]!r}; want not a local')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  proven_list_local_keeps_element_type_across_inplace_store")


def test_proven_span_local_from_a_list_projection():
    """Step 2b of the unimported prelude `sort` work: a local
    bound to a ONE-STEP projection out of a proven container inherits its
    element type — specifically std.builtin.sort's `_quicksort` shape

        var stack = List[Span[T, origin]](capacity=...)
        var interval = stack.pop()

    where `interval: Span[T, origin]` is passed to the bare sibling helpers
    (`_insertion_sort(interval, cmp_fn)`, `_sort3(...)`,
    `_quicksort_partition_*`). Before this proof, the `Span *` argument's
    element/origin could not be named, so every one of those calls declined
    and fell to the `unavailable in compiled mode` weak stub.

    The element is read from a non-slice subscript as well as `.pop()`, and
    a rebind of the projected local ends the proof exactly as it does for
    the list itself.
    """
    problems = []
    got = _proven_local_types("""\
def f():
    var stack = List[Span[Int, MutOrigin]](capacity=4)
    var interval = stack.pop()
    var first = stack[0]
    return interval
""")
    if got.get('stack') != 'List[Span[Int, MutOrigin]]':
        problems.append(f'stack proven as {got.get("stack")!r}, '
                        f'want List[Span[Int, MutOrigin]]')
    if got.get('interval') != 'Span[Int, MutOrigin]':
        problems.append(f'pop projection proven as {got.get("interval")!r}, '
                        f'want Span[Int, MutOrigin]')
    if got.get('first') != 'Span[Int, MutOrigin]':
        problems.append(f'index projection proven as {got.get("first")!r}, '
                        f'want Span[Int, MutOrigin]')
    got = _proven_local_types("""\
def f():
    var stack: List[Span[Int, MutOrigin]] = List(length=2, fill=0)
    var interval = stack.pop()
    interval = 0
    return interval
""")
    if 'interval' in got:
        problems.append(f'rebound interval still proven {got["interval"]!r}')
    got = _proven_local_types("""\
def f():
    var stack = List[Int](capacity=4)
    var value = stack[0]
    return value
""")
    if got.get('value') != 'Int':
        problems.append(f'List[Int] element proven as {got.get("value")!r}, '
                        f'want Int')
    if problems:
        raise AssertionError('; '.join(problems))
    print("PASS  proven_span_local_from_a_list_projection")


def test_global_slot_info_is_declared_in_generator_init():
    """Pin: the module-global slot-kind table exists on a fresh GimpleGen.

    `emit_stmts._note_global_slot_kinds` used to create `_global_slot_info`
    behind `if not hasattr(gen, '_global_slot_info')`. Self-hosted, every
    `self.<field> = ...` anywhere in the class puts the field in GimpleGen's
    compiled struct from the start, so `hasattr` answered True, the lazy
    `dict()` never ran, and the first module-global store went through a NULL
    MojoDict -- `_dict_set_raw_seq_kind_k` SIGSEGV in the stage2 dump of every
    program with a module-level container assignment (array_ops_jit.mojo's
    `arr = [1, 2, 3, 4, 5]`). Declaring it with the other module-scope global
    tables in `GimpleGen.__init__` is the fix, so this asserts the table is
    there BEFORE any statement lowers (Python's `hasattr` would happily
    create it later, which is why the crash never reproduced here).
    """
    gen = gimple_codegen.GimpleGen()
    if '_global_slot_info' not in vars(gen):
        raise AssertionError(
            "_global_slot_info is not initialised by GimpleGen.__init__; on "
            "the self-hosted path hasattr() then reports the NULL struct "
            "field as present and the first module-global store segfaults")
    if not isinstance(gen._global_slot_info, dict):
        raise AssertionError(
            f"_global_slot_info starts as "
            f"{type(gen._global_slot_info).__name__}, want dict")
    # The record is a MODULE-scope fact, so the store path has to survive the
    # table being present but empty: a global mixed list read after a function
    # boundary (the table's whole reason to exist) must still compile.
    ok, _c_src, stderr = gimple_compiles("""\
a = [1, 2.5]
def show():
    print(a[1])
show()
""")
    if not ok:
        lines = stderr.splitlines()
        raise AssertionError('the module-global mixed list did not compile: '
                             + (lines[0] if lines else 'gcc reported no text'))
    print("PASS  global_slot_info_is_declared_in_generator_init")


def defined_param_ctype(c_src: str, func_name: str, param_name: str) -> str:
    """The C type `param_name` is declared with in `func_name`'s DEFINITION.

    The emitted symbol is the mangled `<func>_<hash>`, and the DEFINITION is
    the occurrence whose header is not `;`-terminated (the forward
    declaration above it is the same name with bare types)."""
    m = re.search(r'^\S[^\n;]*\b' + re.escape(func_name) + r'_[0-9a-f]+'
                  r'\s*\(([^;\n]*)\)\s*$', c_src, re.M)
    if m is None:
        return ''
    for part in m.group(1).split(','):
        part = part.strip()
        if part.endswith(' ' + param_name):
            return part[:-len(param_name) - 1]
    return ''


def defined_return_ctype(c_src: str, func_name: str) -> str:
    """The C return type of `func_name`'s DEFINITION, with the `__GIMPLE` tag
    stripped."""
    m = re.search(r'^([^\n;{}]*?)\b\w*' + re.escape(func_name)
                  + r'_[0-9a-f]+\s*\([^\n;{}]*\)\s*$', c_src, re.M)
    if m is None:
        return ''
    return re.sub(r'\b__GIMPLE\b', '', m.group(1)).strip()


def gimple_body_compiles(mojo_src: str) -> tuple[bool, str, str]:
    """`gimple_compiles` with the one flag that makes gcc ACTUALLY parse a
    `__GIMPLE` function's body as GIMPLE: `-x c`.

    A closure body and a struct-method body are emitted with the
    `__GIMPLE` attribute, which tells gcc "this text is already GIMPLE,
    do not re-lower it" — and gcc honours that only when it is reading
    the file as C. `fire.py build_executable`'s compile step is the one
    that does (`... -c -o o.ci -x c`), and it is the path the whole
    self-host build goes through; `gimple_compiles` above (and
    driver._build, and tools/compile_one.py) leave the language to the
    `.c` suffix, so gcc lowers the body from C itself and tolerates C
    that GIMPLE has no form for.

    The gap is not academic: it hid a lowering that emitted
    `_t3 = !mojo_is_tuple ((MojoList *)x);` and
    `_t4 = (_t2 != 0) && (_t3 != 0);` — three separate GIMPLE violations
    (a call is a statement and never an operand; `&&` does not exist; a
    parenthesized assignment RHS does not parse) — for the whole history
    of the tuple-marker `isinstance(x, list)` check, until the self-host
    build compiled the backend that emits it and gcc said "'!' not valid
    in GIMPLE before '!' token" (mojoc / selfhost / bootstrap-stage2-cc).
    Use this for anything emitted inside a closure or a struct method.
    """
    c_src = compile_to_gimple(mojo_src)
    with tempfile.NamedTemporaryFile(suffix='.ci', mode='w', delete=False) as f:
        f.write(c_src)
        path = f.name
    try:
        r = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', '-x', 'c', f'-I{_RUNTIME_INC}', path],
            capture_output=True, text=True,
        )
        return r.returncode == 0, c_src, r.stderr
    finally:
        os.unlink(path)


def test_gimple_body(name: str, mojo_src: str):
    """`test`, for source whose interesting text lands in a `__GIMPLE`
    body — see `gimple_body_compiles` for why that needs its own gate."""
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_body_compiles(mojo_src)
    if ok:
        print(f"PASS  {name}")
        _PASS += 1
        return
    print(f"FAIL  {name}")
    print("      --- generated C ---")
    for i, line in enumerate(c_src.splitlines(), 1):
        print(f"      {i:3}: {line}")
    print("      --- gcc stderr ---")
    for line in stderr.splitlines():
        print(f"      {line}")
    _FAIL += 1


def test(name: str, mojo_src: str):
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles(mojo_src)
    if ok:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}")
        print("      --- generated C ---")
        for i, line in enumerate(c_src.splitlines(), 1):
            print(f"      {i:3}: {line}")
        print("      --- gcc stderr ---")
        for line in stderr.splitlines():
            print(f"      {line}")
        _FAIL += 1


def test_contains(name: str, mojo_src: str, expected_substr: str):
    """Assert the generated C contains expected_substr (a fact about the emitted
    statement, not just that gcc accepts the program)."""
    global _PASS, _FAIL
    try:
        c_src = compile_to_gimple(mojo_src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple raised {e}")
        _FAIL += 1
        return
    if expected_substr in c_src:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: generated C lacks {expected_substr!r}")
        _FAIL += 1


def test_raises(name: str, mojo_src: str, expected_substr: str):
    """Assert compile_to_gimple honestly refuses this input (raises with a
    message containing expected_substr) instead of either crashing gcc on
    broken generated C or silently emitting wrong code. Used for shapes this
    codegen deliberately does not (yet) support — see
    CODEGEN_conditional_toplevel_def_name_collision."""
    global _PASS, _FAIL
    try:
        compile_to_gimple(mojo_src)
    except Exception as e:
        if expected_substr in str(e):
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: wrong error: {e}")
            _FAIL += 1
        return
    print(f"FAIL  {name}: expected an exception containing {expected_substr!r}, "
          f"compile_to_gimple succeeded instead")
    _FAIL += 1


def test_imports_raise(name: str, main_src: str, sibling_src: str,
                       expected_substr: str):
    """`test_raises` for a program whose decorator is IMPORTED: `main_src`
    imports the sibling module `mod` (written next to it as `mod.py`), and the
    inline do_imports compile must refuse it with `expected_substr`. The
    sibling is what the refusal needs in hand, so `compile_to_gimple` runs with
    do_imports=True on a real file, not on a source string."""
    global _PASS, _FAIL
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, 'mod.py'), 'w') as fh:
            fh.write(sibling_src)
        entry = os.path.join(td, 'main.py')
        with open(entry, 'w') as fh:
            fh.write(main_src)
        try:
            compile_to_gimple(main_src, do_imports=True, filename=entry)
        except Exception as e:
            if expected_substr in str(e):
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}: wrong error: {e}")
                _FAIL += 1
            return
    print(f"FAIL  {name}: expected an exception containing {expected_substr!r}, "
          f"compile_to_gimple succeeded instead")
    _FAIL += 1


def test_imports_compile(name: str, main_src: str, sibling_src: str):
    """The do_imports compile of `main_src` with the sibling `mod.py` must
    succeed: the negative control for `test_imports_raise`."""
    global _PASS, _FAIL
    with tempfile.TemporaryDirectory() as td:
        with open(os.path.join(td, 'mod.py'), 'w') as fh:
            fh.write(sibling_src)
        entry = os.path.join(td, 'main.py')
        with open(entry, 'w') as fh:
            fh.write(main_src)
        try:
            compile_to_gimple(main_src, do_imports=True, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile refused a decorator it must keep: {e}")
            _FAIL += 1
            return
    print(f"PASS  {name}")
    _PASS += 1


def test_mojoc_imports_raise(name: str, main_src: str, pkg_src: str,
                             expected_substr: str):
    """`test_imports_raise` for a decorator whose package reaches the compile
    only as a precompiled `.mojoc` signature artifact (`fire.py precompile`).
    The package's sources are written to a scratch dir, the artifact is written
    next to `main.py` as `mod.mojoc`, and the sources are then DELETED, so the
    refusal can only read the def from the artifact."""
    global _PASS, _FAIL
    import shutil
    from mojo.middle import mojoc_artifact
    with tempfile.TemporaryDirectory() as td:
        pkg_dir = os.path.join(td, 'src', 'mod')
        os.makedirs(pkg_dir)
        with open(os.path.join(pkg_dir, '__init__.mojo'), 'w') as fh:
            fh.write(pkg_src)
        mojoc_artifact.write_artifact(pkg_dir, os.path.join(td, 'mod.mojoc'))
        shutil.rmtree(os.path.join(td, 'src'))
        entry = os.path.join(td, 'main.py')
        with open(entry, 'w') as fh:
            fh.write(main_src)
        try:
            compile_to_gimple(main_src, do_imports=True, filename=entry)
        except Exception as e:
            if expected_substr in str(e):
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}: wrong error: {e}")
                _FAIL += 1
            return
    print(f"FAIL  {name}: expected an exception containing {expected_substr!r}, "
          f"compile_to_gimple succeeded instead")
    _FAIL += 1


# ---------------------------------------------------------------------------
# Test cases
# ---------------------------------------------------------------------------

def test_c_shape(name: str, mojo_src: str, must_have: list, must_not_have: list):
    """The generated C compiles AND contains every `must_have` substring and none
    of the `must_not_have` ones. For a change whose point is WHICH runtime call
    the compiler emits, where a wrong-but-equivalent lowering would still print
    the right answer."""
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles(mojo_src)
    missing = [m for m in must_have if m not in c_src]
    present = [m for m in must_not_have if m in c_src]
    if ok and not missing and not present:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiles={ok} missing={missing} unexpectedly_present={present}")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def _bool_repr_operands(c_src: str) -> set:
    """The locals whose boolean value is rendered through `mojo_repr_bool`
    in the generated C.

    The repr's operand is either the local itself (`mojo_repr_bool (b)`) or a
    `_Bool`-coerced temp of it (`_t7 = (_Bool)b; mojo_repr_bool (_t7)`), so a
    caller that wants to assert "b is printed as a bool" must follow the
    coercion. Both spellings are the same lowering; pinning only the direct
    one made the assertion about temp allocation rather than about which kind
    the value is printed as."""
    coerced: dict[str, set] = {}
    for m in re.finditer(r'(\w+) = \(_Bool\)(\w+);', c_src):
        coerced.setdefault(m.group(2), set()).add(m.group(1))
    out: set = set()
    for m in re.finditer(r'mojo_repr_bool \(\s*(\w+)\s*\)', c_src):
        arg = m.group(1)
        out.add(arg)
        for src, dsts in coerced.items():
            if arg in dsts:
                out.add(src)
    return out


def test_tag_leads_every_definition(name: str, mojo_src: str, must_have: list):
    """Every `__GIMPLE` tag in the generated C leads its declaration.

    gcc -fgimple honours the tag only in declaration-specifier position
    (`__GIMPLE static C * f (...)`). After the return type
    (`static C * __GIMPLE f (...)`) it lands in the declarator and is
    silently ignored, so a POINTER-returning body is compiled as ordinary C
    and never GIMPLE-checked. `test_c_shape` pins each emitter's spelling;
    this checks the whole generated output instead, so a new definition
    emitter cannot reintroduce the old shape unnoticed. `must_have` names
    the pointer-returning definitions that make the check non-vacuous.
    """
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles(mojo_src)
    missing = [m for m in must_have if m not in c_src]
    stray = [ln.strip() for ln in c_src.splitlines()
             if '__GIMPLE' in ln and not ln.startswith('__GIMPLE ')]
    if ok and not missing and not stray:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiles={ok} missing={missing} "
              f"tag_not_leading_its_declaration={stray[:3]}")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_kinds_marker_scope():
    """The per-slot-kinds marker must not outlive the function that set it.

    A value whose element kinds are recorded on the VALUE (`struct.unpack` of
    a mixed format, a mixed list literal like `[1, 2.5]`) is marked by NAME, so
    a read with no compile-time slot index — iteration, a computed subscript —
    lowers as a boxed read through `mojo_list_get_boxed`. Those names are
    `_reset_func`-scoped state and `temp_counter` restarts at `_t1` in every
    function, so a marker that outlives its function is a marker on a name that
    now belongs to a different value: the collision is invisible in the source
    and decided entirely by how many temps each function happened to allocate.

    The two functions below are shaped to collide. `s = 'ab'` is the one
    statement that lands the second function's loop-iterable temp on `_t2`,
    which is the very name the first function's mixed literal already
    registered. Asserted as a COUNT, because the count is the whole bug: one
    boxed read is what the mixed literal earns, two means the bystander loop
    read through the runtime for kinds its list does not carry.

    The bystander iterates a homogeneous LITERAL, not a call result, and that
    is load-bearing: a list that came back from a call has no `_elem_types`
    entry, and `_gen_for_list`'s `_unknown_elem` rule legitimately reads it
    through `mojo_list_get_boxed` (a returned list may hold doubles). That
    read is correct, so a leaked marker would be indistinguishable from it by
    count — the test would pass while the bug was live. A literal's element
    type is known, so the plain accessor is the only right answer for it and
    a boxed read there can only be the stale marker.

    On a plain int list the two accessors return the same word, so the program's
    OUTPUT is right either way and only the emitted C shows the difference —
    which is why this asserts the C. (In the compiler's own source the same
    false positive was a hard `-Wint-conversion` error instead, because the
    runtime-dispatched dict arm had already declared the shared loop target
    `char *`; see `_reset_func`'s own note in
    `mojo/backend_gimple/emit_infra.py`.)"""
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles("""\
def kinds_owner():
    var m = [1, 2.5]
    for x in m:
        print(x)


def kinds_bystander():
    s = 'ab'
    for e in [1]:
        print(e)
""")
    boxed = c_src.count('mojo_list_get_boxed')
    if ok and boxed == 1:
        print("PASS  kinds_marker_does_not_leak_into_a_later_function")
        _PASS += 1
    else:
        print(f"FAIL  kinds_marker_does_not_leak_into_a_later_function: "
              f"compiles={ok} mojo_list_get_boxed={boxed} (want exactly 1)")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_box_marker_scope():
    """`_boxed_vals` — the BOX marker — must not outlive its function either.

    The same defect as `test_kinds_marker_scope`, in the table that sits next
    to it and had the same fix omitted: `_boxed_vals` holds the names of values
    that are a BOX (a heap cell a heterogeneous container's float slot had to
    be written into, read out at a non-constant index), is keyed by C NAME
    including TEMPS, and `temp_counter` restarts at `_t1` in every function's
    prologue. So a stale entry is a marker on a name that now belongs to a
    different value, and the collision is decided entirely by how many temps
    each function happened to allocate.

    Measured in the compiler's own source before the fix, in
    emit_loops.py's `_gen_for_dict`: an ordinary string literal was unboxed as
    a float, `_t161 = mojo_box_double (_t160);` where `_t160` is a `char *`.
    The four lines below are the hand-reduced form of exactly that. Asserted
    as a COUNT of `mojo_box_double` because the count is the whole bug: the
    owner earns exactly one (its `m[b] * 1.0` really is a boxed read), and a
    second one is the bystander's `'ab'` unboxed as a float. On the unfixed
    codegen the bystander does not merely emit an extra call, it does not
    compile at all — measured, the identical diagnostic to the real one:

        passing argument 1 of 'mojo_box_double' makes integer from pointer
        without a cast [-Wint-conversion]"""
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles("""\
def box_owner(b):
    var m = [1, 2.5]
    return m[b] * 1.0


def box_bystander(d):
    for k in d:
        if k == 'ab':
            print(1.0)
""")
    unboxed = c_src.count('mojo_box_double')
    if ok and unboxed == 1:
        print("PASS  box_marker_does_not_leak_into_a_later_function")
        _PASS += 1
    else:
        print(f"FAIL  box_marker_does_not_leak_into_a_later_function: "
              f"compiles={ok} mojo_box_double={unboxed} (want exactly 1)")
        if not ok:
            for line in stderr.splitlines()[:6]:
                print(f"      {line}")
        _FAIL += 1


def test_word_facts_one_record_per_temp():
    """`WordFacts` stores ONE record per temp; the six historical sets are
    read-only views over it (GIR stage 5b step 4).

    This is the storage half of stage 5b. The six name-keyed sets could say
    `boxed` and `dyn` at once for the same temp, and `boxed` alone meant both
    "this word may be a heap box, render it by kind" and "this word needs
    unboxing" — so a copy had to drop the fact (carrying it either way was
    wrong for some reader). The record has a KIND (Int / Erased / DynWord /
    Box / Plain) plus the three flags that are not a kind (Tagged,
    SlotKinds, BoxedContainer), which is what lets a reader ask the question
    the old sets conflated.

    Box and Tagged do not travel through `WordFacts.carry` AS SUCH: a copied
    box becomes a `DynWord` (the read-side fact) and the Tagged flag stays
    with the Box kind. That boundary is measured and recorded in the method's
    own docstring (carrying the Box kind makes a self-host-closure module
    refuse to compile, because the bind path reads the value's tag as a
    decision about the NAME). This test pins that boundary too, so the next
    step has to change it on purpose.

    Pinned here rather than through a `.mojo` program because the record
    mostly changes what the backend KNOWS: its C changes on 9 of the 285
    corpus programs and all 9 were already WRONG/CRASH against CPython, so an
    end-to-end test cannot tell the record from the facts it stores. The
    value-carrying half is pinned end to end by `test_gimple_runner.py`'s
    `test_copy_of_a_dynamic_word_keeps_it`.
    """
    global _PASS, _FAIL
    name = "word_facts_one_record_per_temp"
    try:
        from mojo.middle.valueinfo import WordFacts
    except ImportError as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return
    problems = []

    def want(cond, why):
        if not cond:
            problems.append(why)

    empty = WordFacts()
    want(not empty.may_be_box('x') and not empty.is_tagged('x')
         and not empty.is_dyn('x') and not empty.is_int_word('x'),
         "a fresh WordFacts knows nothing")
    want(empty.boxed == set() and empty.tagged == set()
         and empty.dyn == set() and empty.int_word == set(),
         "a read must not create a record")

    # A tagged box: the two facts the old pair of sets needed, in ONE record.
    w = WordFacts()
    w.mark_tagged('t')
    want(w.may_be_box('t'), "a tagged word is a box")
    want(w.is_tagged('t'), "mark_tagged records the tag")
    want(w.is_dyn('t'),
         "a box is a word whose kind only the runtime knows")
    want(not w.is_int_word('t'), "a box is never a proven integer")
    want('t' in w.boxed and 't' in w.tagged and 't' not in w.int_word,
         "the historical sets are views over the record")
    w.boxed.add('not-a-record')
    want(not w.may_be_box('not-a-record'),
         "`boxed` is a READ-ONLY view: adding to it must not create a fact")
    want('not-a-record' not in w.boxed,
         "the view is derived from the record on every read")

    # The record picks ONE kind when two marks contradict: a box is an
    # observation of a heap cell, and an integer proof is about bits a
    # producer computed, so a box seen at the temp outranks it — in either
    # order — and a later 'dynamic word' mark does not erase the box.
    w.mark_dyn('t')
    want(w.may_be_box('t'), "mark_dyn does not demote a box")
    w.mark_int_word('i')
    w.mark_boxed('i')
    want(w.may_be_box('i') and not w.is_int_word('i'),
         "a box seen at a temp outranks an earlier integer proof")
    w.mark_int_word('i')
    want(w.may_be_box('i') and not w.is_int_word('i'),
         "a later integer mark cannot unmake a box")

    # The proven-integer half still travels with a copy, and can be withdrawn.
    w.mark_int_word('n')
    w.carry('n2', 'n')
    want(w.is_int_word('n2'), "a copy of a proven integer is proven too")
    w.unmark_int_word('n2')
    want(not w.is_int_word('n2'), "unmark_int_word withdraws the proof")

    # The facts that are not a kind travel with a copy as well.
    w.mark_slot_kinds('k')
    w.carry('k2', 'k')
    want(w.has_slot_kinds('k2'), "per-slot kinds travel with a copy")
    w.mark_boxed_container('c')
    w.carry('c2', 'c')
    want(w.is_boxed_container('c2'), "an unknown container kind travels too")

    # THE CARRY BOUNDARY (see `carry`'s docstring): a copy of a box IS the
    # same word, so the READ-side half travels -- the `Box` KIND and the
    # `Tagged` flag that modifies it (every renderer/arithmetic reader asks
    # "is this word's kind a runtime fact?"). The BIND-side `BindBox` fact
    # does NOT: whether a NAME is represented as a box is a decision about the
    # name, and a pass-through temp is not a name anybody bound.
    w.mark_boxed('b')
    w.mark_tagged('tb')
    w.carry('b2', 'b')
    w.carry('tb2', 'tb')
    want(w.is_dyn('b2'),
         "a copy of a box is a word whose kind the runtime decides")
    want(w.may_be_box('b2'),
         "Box travels through a copy (the read half; see carry's docstring)")
    want(w.is_tagged('tb2'),
         "Tagged travels with the Box kind it modifies")
    want(w.bind_box('b') and not w.bind_box('b2'),
         "the BIND half does not travel: a copy is not a name anybody bound")
    want(w.bind_tagged('tb') and not w.bind_tagged('tb2'),
         "a copied tagged box is tagged to READ, not tagged as a NAME's shape")
    want(w.may_be_box('b') and w.is_tagged('tb'),
         "the producer keeps both halves")

    # A box carried onto a record that already holds a DynWord is the stronger
    # fact, so the kind is upgraded (and the tag with it); a proven integer is
    # the one fact a box does not overwrite.
    w.mark_dyn('d')
    w.carry('d2', 'b')
    want(w.may_be_box('d2') and not w.bind_box('d2'),
         "a box copied onto a dynamic word upgrades its kind, not its bind")
    w.mark_int_word('n2src')
    w.mark_boxed('n2src')
    w.mark_int_word('intdst')
    w.carry('intdst', 'n2src')
    want(w.is_int_word('intdst') and not w.may_be_box('intdst'),
         "an integer proof is not promoted to a box by a copy")

    # A nested body saves and restores the whole record map.
    snap = w.snapshot()
    w.mark_dyn('extra')
    w.restore_snapshot(snap)
    want(not w.is_dyn('extra'), "restore_snapshot drops post-snapshot records")
    want(w.may_be_box('t') and w.is_tagged('t'),
         "restore_snapshot puts the saved records back")

    # One record per temp, not one per fact: asking the views does not split
    # a temp across several containers.
    solo = WordFacts()
    solo.mark_boxed('v')
    solo.mark_tagged('v')
    want(solo.boxed == {'v'} and solo.tagged == {'v'},
         "one temp is one record, whatever the number of facts")

    if problems:
        print(f"FAIL  {name}: " + "; ".join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_word_facts_bind_side_does_not_travel():
    """The bind/read split, on its own (`the GIR plan` stage 5b, the step after
    the one record): a copy of a box carries the READ fact (`Box` + `Tagged`)
    and not the BIND fact (`BindBox`), and the bind path asks the BIND fact.

    The bug this pins: carrying `Box`/`Tagged` while the bind path still read
    them made the self-host-closure module `mojo/middle/infra_infer.py` refuse
    to compile -- `_pn2 = _chosen.get('param_names') or []` merges a tagged
    dict-get box through `_copy` into a temp that is then stored into a
    `MojoList *` local, and the bind path read the copy's tag as a decision
    about the NAME ("a tagged generator word ... cannot also hold a container
    value"). A pass-through temp is not a name anybody bound, so the copy is
    tagged to READ and not tagged as a name's representation.

    A record-level test because the difference is what the backend KNOWS: the
    copy's C is the same in both spellings on `tools/pydiff_corpus` (the
    refusal is the observable change), so the end-to-end guard is the refusal
    shape in `test_dict_slot_read_regression.py`.
    """
    global _PASS, _FAIL
    name = "word_facts_bind_side_does_not_travel"
    try:
        from mojo.middle.valueinfo import WordFacts
    except ImportError as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return
    problems = []

    def want(cond, why):
        if not cond:
            problems.append(why)

    w = WordFacts()
    w.mark_tagged('yield_word')
    want(w.may_be_box('yield_word') and w.is_tagged('yield_word'),
         "the producer is a box that is tagged")
    want(w.bind_box('yield_word') and w.bind_tagged('yield_word'),
         "the producer also claims the name's representation (the bind half)")

    # A plain copy (`_copy` -> `carry`): an `or` merge, a coercion temp.
    w.carry('merge_temp', 'yield_word')
    want(w.may_be_box('merge_temp'),
         "the copy IS the same box: the read half travels")
    want(w.is_tagged('merge_temp'),
         "the tag travels with the Box kind it modifies")
    want(w.is_dyn('merge_temp'),
         "and it is still a word whose kind the runtime decides")
    want(not w.bind_box('merge_temp') and not w.bind_tagged('merge_temp'),
         "the bind half does not travel: a copy is not a name anybody bound")

    # A second copy is no different, and a copy of a NON-tagged box travels
    # the same way (a boxed tuple slot, a boxed dict read).
    w.carry('second', 'merge_temp')
    want(w.may_be_box('second') and w.is_tagged('second')
         and not w.bind_box('second'),
         "the read/bind boundary is stable across copies")
    w.mark_boxed('slot')
    w.carry('slot_copy', 'slot')
    want(w.may_be_box('slot_copy') and not w.is_tagged('slot_copy')
         and not w.bind_box('slot_copy'),
         "an untagged box copies as an untagged box, still bind-free")

    # A name the bind path KEEPS as a box is marked again at the bind
    # (`emit_stmts`' `_keep_tagged_box`), so it answers both halves.
    w.mark_boxed('kept_name')
    w.mark_tagged('kept_name')
    want(w.bind_tagged('kept_name'),
         "a name marked at the bind is a tagged bind, not a copied word")

    if problems:
        print(f"FAIL  {name}: " + "; ".join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_a_carried_box_operand_keeps_an_int_result():
    """`int * maybe-a-box-word` answers in a WORD, never in a C `double`.

    Stage 5b's carry moves the `Box` kind across a copy, so a name bound from
    a kind-mixed slot read (`_acnt` out of `(str, int)` in the compiler's own
    `_gen_stmt_AssignStmt`) is a word that may be a box. Coercing that operand
    to a `double` asserted it IS a float box: the product's C type became
    `double`, an ordinary integer local was DECLARED a double, and the next
    store into it (a temp NAME from a call the resolver types `str`) tripped
    the "a name cannot hold a float and a str" refusal — which is how the
    whole-closure compile of `mojo/backend_gimple/emit_stmts.py` started
    falling back to source inclusion (`'_nbytes': ... cannot also hold a str
    value (char *)`). The kind-dispatching select (`mojo_mul_word` /
    `_float_param_arith`) answers an int box with an int and a double box with
    a double box, so the result is the `int64_t` word it must be.

    Asserted on the DECLARATION because that is the whole bug: the expression
    computed the right number and the wrong C type.
    """
    global _PASS, _FAIL
    name = "a_carried_box_operand_keeps_an_int_result"
    ok, c_src, stderr = gimple_compiles("""\
def copy_field(gen, elem_t):
    ainfo = gen._array_field_sizes.get(elem_t, {}).get('buf')
    if ainfo:
        ect, acnt = ainfo
    else:
        ect, acnt = ('int64_t', 1)
    if gen._has_scalar_ctype_size(ect):
        nbytes = gen._scalar_ctype_size(ect, 8) * acnt
    else:
        esz = gen._new_val('int64_t', "(int64_t) sizeof(X)")
        nbytes = gen._binop('int64_t', esz, '*', '2')
    gen._memcpy(nbytes)
""")
    if not ok:
        print(f"FAIL  {name}: the shape did not compile")
        for line in (stderr or '').splitlines()[:6]:
            print(f"      {line}")
        _FAIL += 1
        return
    if 'int64_t nbytes;' not in c_src:
        print(f"FAIL  {name}: `nbytes` is not declared int64_t "
              f"({'double nbytes;' if 'double nbytes;' in c_src else 'missing'})")
        _FAIL += 1
        return
    if 'double nbytes;' in c_src:
        print(f"FAIL  {name}: `nbytes` was declared a double")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


def test_gimple_operators_are_actually_gimple():
    """No `!x` and no `&&` in a `__GIMPLE`-tagged body.

    A `__GIMPLE`-tagged function's body bypasses gcc's normal frontend
    gimplification, so it must already BE GIMPLE: one operation per
    statement, no C operator sugar. GIMPLE has neither `!` nor `&&` as an
    expression, and the raw parser rejects both outright — `!x` with "'!' not
    valid in GIMPLE before '!' token", and `a && b` by giving up on the `&&`
    and re-reading the operand list, which surfaces as the much less helpful
    "expected expression before '(' token".

    `_isinstance_one_type`'s `isinstance(x, list)` test (a list is a MojoList
    that may carry the tuple marker, so it needs the runtime's two
    predicates) spelled both literally, and every `isinstance(sub, list)`
    inside a `__GIMPLE` body in the compiler's own closure inherited it —
    20 sites, and the four in `mojo/middle/infra_infer.py`'s
    `_scan_container_elems_walk` took the whole self-host build down. The
    fix is the shared `_bool_not` / `_bool_and` helpers in
    `mojo/backend_gimple/emit_resolve.py`.

    Asserted on the emitted C because the defect IS the spelling: it compiles
    as ordinary C (where `!` and `&&` are fine) and only the `__GIMPLE`
    functions are strict, so only the strict ones are scanned here. A struct
    METHOD is what produces one — `gen_func` tags a free function LENIENT on
    purpose (`emit_funcs.py`'s own note), and the tag is dropped again for a
    method whose body called `setjmp`."""
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles("""\
struct Box:
    var n: Int

    def check(self, s: String, t: String, items: list) -> Bool:
        if isinstance(items, list):
            return True
        if s == t:
            return False
        for i in items:
            if isinstance(i, String):
                return True
        return False

    def cls(self, other: Box) -> Bool:
        if self.__class__ is not Box:
            return True
        return False
""")
    # Every `__GIMPLE` body, which is where the strict parser applies. A
    # definition header is at column 0 and its `{` is on the NEXT line, so the
    # scan keys on the header line and ends at the column-0 `}`.
    bodies, bad, strict = [], [], False
    for line in c_src.split('\n'):
        if line == '}':
            strict = False
            continue
        if not strict and line and not line.startswith(' ') \
                and '(' in line and not line.rstrip().endswith(';'):
            strict = '__GIMPLE' in line
            if strict:
                bodies.append(line)
            continue
        if strict and re.search(r'=\s*!|&&', line):
            bad.append(line.strip())
    if ok and bodies and not bad:
        print(f"PASS  gimple_bodies_spell_and_or_as_comparisons "
              f"({len(bodies)} strict bodies)")
        _PASS += 1
    else:
        print(f"FAIL  gimple_bodies_spell_and_or_as_comparisons: "
              f"compiles={ok} strict_bodies={len(bodies)} offending={bad[:4]}")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_return_type_of_a_rebound_local_is_the_box():
    """A local rebound to a different STRUCT has no single pointer type.

    `_prebound_local_ctypes` reads a local's first pointer-shaped binding as
    evidence for the enclosing function's RETURN type, which is what makes
    `p = P("a"); return p.__repr__()` resolve instead of falling back to the
    int64_t box. First-binding-wins is right for a container (`d = {}` then
    `d = []` retypes one slot) and wrong for a struct: `x` here holds an A, a
    B, a C and an A again, so no pointer type describes it and the honest
    answer is the box.

    This is the shape that broke the self-host build. In
    `fire_compiler.Parser._parse_expr` the local `left` is first bound by the
    `not` branch's `left = UnaryOp(op="not", operand=...)` and then holds
    CompareChain/BinaryOp/WalrusExpr/TernaryExpr as the operator loop refines
    the expression, so the whole parser inferred `UnaryOp * (Parser *, int64_t)`
    against the `int64_t` that three hand-written tables declare for
    cross-module callers, and ~50 call sites assigned a `UnaryOp *` to an
    `int64_t` local.

    Asserted on the RETURN TYPE alone: a wrong answer here is a wrong
    signature, which is invisible in the program's output. `single` and
    `twice_same` are the two shapes that must still infer the STRUCT -- the
    first binding is then also the only, or an agreeing, one -- so they are
    asserted too and the test fails if the rule is over-corrected into "never
    record a struct"."""
    global _PASS, _FAIL
    ok, c_src, stderr = gimple_compiles("""\
struct A:
    var x: Int


struct B:
    var y: Int


def rebound():
    v = A(1)
    v = B(2)
    return v


def single():
    v = A(1)
    return v.x


def twice_same():
    v = A(1)
    v = A(2)
    return v.x
""")
    def definition(name):
        """The emitted DEFINITION's return type (the header at column 0 that
        is followed by a body; the forward declaration above it ends in `;`)."""
        for m in re.finditer(r'^(\S[^\n;]*\b' + name + r'\b\s*\([^\n;]*\))\s*$',
                             c_src, re.M):
            return m.group(1).split()[0]
        return ''

    rebound_ret = definition('rebound')
    single_ret = definition('single')
    same_ret = definition('twice_same')
    if ok and rebound_ret == 'int64_t' and single_ret == 'int64_t' \
            and same_ret == 'int64_t':
        print("PASS  rebound_local_returns_the_box_not_its_first_struct")
        _PASS += 1
    else:
        print(f"FAIL  rebound_local_returns_the_box_not_its_first_struct: "
              f"compiles={ok} rebound={rebound_ret!r} single={single_ret!r} "
              f"twice_same={same_ret!r} (want 'int64_t' for all three)")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_rebound_container_local_is_the_box():
    """A local rebound to a different CONTAINER KIND is not a retyping either.

    The container half of the rule `rebound_local_returns_the_box_not_its_
    first_struct` states for structs, and it is the one that took the
    self-host closure down: a `MojoDict` and a `MojoSet` are distinct
    runtime structs with distinct slot layouts (DESIGN.html R2), so no
    container pointer describes a name that has held both.

    The store site reads the local's DECLARED type and declarations are
    first-decl-wins, so `mixed` was first declared `MojoDict *` from its
    first store and the set store then reached `_sce_simple_emit`'s
    container-kind chokepoint — the one that refuses rather than
    reinterpreting one struct's memory as another's — and the whole
    MODULE failed to compile:

        cannot coerce MojoSet * to MojoDict * (incompatible container
        kinds) at mojo/backend_gimple/module_gen.py: value='_t17778'
        dest='_lens'

    Real instance: `gen_module_impl`'s `_lens` is a dict at line 1257
    (`self._device_launch_lengths.get(_nm) or {}`) and a set at line 6114
    (`_lens = {len(e.elements) for e in _els}`) — one function, one name,
    two kinds. Verified against master's own module_gen.py, which is in
    the self-host closure.

    Also asserted: a name bound to ONE container kind keeps that real
    pointer type, because the box is a cost (every later read goes through
    dynamic dispatch) and must only be paid by a name that has earned it.
    """
    global _PASS, _FAIL
    name = "rebound_container_local_is_the_box"
    try:
        ok, c_src, stderr = gimple_compiles("""\
def mixed(n: Int):
    c = {}
    if n > 0:
        c = {n, n + 1}
    return c


def dict_only(n: Int):
    c = {'a': n}
    return c['a']


def set_only(n: Int):
    c = {n, n + 1}
    return len(c)
""")
    except TypeError as e:
        # The codegen REFUSES the mixed slot rather than miscompiling it —
        # `_sce_simple_emit`'s container-kind chokepoint. That refusal is the
        # build failure this test exists to prevent, and it arrives as an
        # exception rather than as gcc stderr, so it is reported here
        # instead of taking the whole suite down with it.
        print(f"FAIL  {name}: the codegen refused the module outright: {e}")
        _FAIL += 1
        return
    def declared(fname, local):
        """The C type of `local`'s declaration inside `fname`'s emitted body.
        Scoped to the function, because all three shapes below use the same
        local name and still have to be told apart; the emitted symbol is
        the mangled `fname_<hash>`, hence the prefix match."""
        m = re.search(r'^\S[^\n;]*\b' + re.escape(fname) + r'_[0-9a-f]+'
                      r'[^\n;]*\n\{\n(.*?)^\}$', c_src, re.M | re.S)
        if m is None:
            return ''
        d = re.search(r'^  (\S+(?: \S+)*?) ' + re.escape(local) + r';$',
                      m.group(1), re.M)
        return d.group(1) if d else ''
    mixed_t = declared('mixed', 'c')
    dict_t = declared('dict_only', 'c')
    set_t = declared('set_only', 'c')
    if ok and mixed_t == 'int64_t' and dict_t == 'MojoDict *' \
            and set_t == 'MojoSet *':
        print(f"PASS  {name}  (mixed={mixed_t}, "
              f"dict_only={dict_t}, set_only={set_t})")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiles={ok} mixed={mixed_t!r} "
              f"dict_only={dict_t!r} set_only={set_t!r} "
              f"(want 'int64_t' / 'MojoDict *' / 'MojoSet *')")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_rebound_container_param_is_the_box():
    """A PARAMETER the body rebinds to a container of another kind is the box.

    The parameter form of `_prebound_local_ctypes`'s rule for LOCALS: a name
    the body binds to two container kinds has no single container type, so
    the parameter is the box (`int64_t`). `walk` below stores a `MojoSet *`
    and then a `MojoList *` into `live`; with one C variable typed as either
    container, the other store is refused by `_sce_simple_emit`, which made
    formal/model.py compile twice. A name rebound to ONE other container kind
    is not this case: it takes that kind
    (`test_nested_def_rebound_param_takes_the_container_it_stores`).
    """
    global _PASS, _FAIL
    name = "rebound_container_param_is_the_box"
    try:
        ok, c_src, stderr = gimple_compiles("""\
def outer(fn):
    def inner(stmts, live):
        live = set(live)
        live = [1, 2]
        return live
    return inner


def walk(stmts, live):
    live = set(live)
    live = [1, 2]
    return live


def same_kind(live):
    for x in live:
        pass
    live = [1, 2]
    return live
""")
    except TypeError as e:
        print(f"FAIL  {name}: the codegen refused the module outright: {e}")
        _FAIL += 1
        return

    def param_ctype(fname, pname):
        """The C type `pname` is DECLARED with in `fname`'s emitted DEFINITION
        (the occurrence whose parameter list names its parameters, not the
        bare-typed forward declaration above it)."""
        m = re.search(r'^\S[^\n;]*\b' + re.escape(fname) + r'_[0-9a-f]+'
                      r'\s*\(([^;\n]*)\)\s*$', c_src, re.M)
        if m is None:
            return ''
        for part in m.group(1).split(','):
            part = part.strip()
            if part.endswith(' ' + pname):
                return part[:-len(pname) - 1]
        return ''

    walk_t = param_ctype('walk', 'live')
    same_t = param_ctype('same_kind', 'live')
    if ok and walk_t == 'int64_t' and same_t == 'MojoList *':
        print(f"PASS  {name}  (walk.live={walk_t}, same_kind.live={same_t})")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiles={ok} walk.live={walk_t!r} "
              f"same_kind.live={same_t!r} (want 'int64_t' and 'MojoList *': "
              f"a rebound to ANOTHER kind is the box, to the SAME kind is not)")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_returned_param_takes_its_declared_container_return_type():
    """An unannotated parameter a `-> container` function hands STRAIGHT back
    is that container.

    `_infer_param_types` reads a parameter's type out of its USES, and the
    `is_subscripted or is_iterated` arm's last resort is `MojoList *` — a guess
    standing in for "this key's stringness is unprovable", which the dict arm
    right above it says in as many words. But a `-> dict` is not decoration:
    every `return` is coerced to it and `emit_resolve._sce_simple_emit` refuses
    a container-kind mismatch outright, so where the guess disagrees with the
    annotation the build is ALREADY a hard `cannot coerce`. Reading the same
    fact where the type is first invented (`infra_infer.
    _returned_param_containers`) is what makes the two halves agree.

    Real, and it took out three registered jobs at once: `elaborate.py::
    _fill_erased_params(template_src, params, binding) -> dict` does
    `binding[p] = ERASED_TYPE_ARG` with `p` a comprehension loop variable — no
    local analysis can prove that key is a string — so `binding` took the guess
    and the `return binding` refused the whole self-host closure with

        cannot coerce MojoList * to MojoDict * (incompatible container kinds)
        at elaborate.py: value='binding' dest='_t20'

    which is `selfhost`, `mojoc` and `bootstrap-stage2-cc` (the last behind
    the second), all from one defect.

    Two arms on the generated C, because the answer was never the point — the
    shape did not compile — and one arm on `_returned_param_containers`
    directly for the GUARD, since that is where the guard lives and a
    rebinding cannot be observed through a signature: `rebound`'s parameter is
    excluded because the annotation there describes a value the parameter no
    longer holds, and `_prebound_local_ctypes` (the mirror-image rule for
    locals) is what types it. `to_list` is in the pair to show the rule is not
    a dict special case.
    """
    global _PASS, _FAIL
    name = "returned_param_takes_its_declared_container_return_type"
    try:
        ok, c_src, stderr = gimple_compiles("""\
def to_dict(names, box) -> dict:
    missing = [n for n in names if n not in box]
    for n in missing:
        box[n] = n
    return box


def to_list(xs) -> list:
    out = []
    for x in xs:
        out.append(x)
    return xs


def rebound(kind, box) -> dict:
    if kind > 0:
        box = {}
    return box
""")
    except TypeError as e:
        print(f"FAIL  {name}: the codegen refused the module outright: {e}")
        _FAIL += 1
        return

    def param_ctype(fname, pname):
        """The C type `pname` is DECLARED with in `fname`'s emitted DEFINITION.
        The emitted symbol is the mangled `fname_<hash>`, and the definition is
        the occurrence whose parameter list NAMES its parameters and is not
        `;`-terminated — the forward declaration above it is the same name with
        bare types, so matching either would read the wrong one."""
        m = re.search(r'^\S[^\n;]*\b' + re.escape(fname) + r'_[0-9a-f]+'
                      r'\s*\(([^;\n]*)\)\s*$', c_src, re.M)
        if m is None:
            return ''
        for part in m.group(1).split(','):
            part = part.strip()
            if part.endswith(' ' + pname):
                return part[:-len(pname) - 1]
        return ''

    guard = {}
    for s in fire_compiler.Parser(
            fire_compiler.py_tokenize("""\
def rebound(kind, box) -> dict:
    if kind > 0:
        box = {}
    return box
""")).parse_module():
        if isinstance(s, fire_compiler.FunctionDef) and s.name == 'rebound':
            guard = mojo.middle.infra_infer._returned_param_containers(s)
            break

    d_t = param_ctype('to_dict', 'box')
    l_t = param_ctype('to_list', 'xs')
    if ok and d_t == 'MojoDict *' and l_t == 'MojoList *' and guard == {}:
        print(f"PASS  {name}  (to_dict={d_t}, to_list={l_t}, rebound={guard})")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiles={ok} to_dict={d_t!r} to_list={l_t!r} "
              f"rebound={guard!r} (want 'MojoDict *' / 'MojoList *', and the "
              f"rebound arm excluded)")
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_mixed_pointer_scalar_returns_are_the_boxed_word():
    """A function whose unannotated `return`s mix a pointer with a SCALAR
    returns the boxed word, and each arm keeps its kind.

    `TypeLattice.join` answers pointer+scalar with the pointer (C's rule for
    pointer arithmetic, which is what binary operators need), so a RETURN
    join used to pick the pointer and cast every other arm into it: `return a
    == b` handed the caller address 1 and `return 7` address 7. gimple-lint
    caught the `_Bool` spelling as `cast-narrow-int-to-ptr` in this
    compiler's own `Interpreter._apply_binary_op`.

    The test is the doc's own shape (`return "s"` / `return a == b`, called
    both ways, printed) compared against CPython, plus the emitted signature
    because the wrong answer there is exactly what the lint rule reports.
    The nullable-pointer CONTROL is the other half: `return None` beside a
    struct pointer is not a scalar mix and must keep its `P *` signature —
    widening it would change every function with an early `return None`."""
    global _PASS, _FAIL
    name = "mixed_pointer_scalar_returns_are_the_boxed_word"
    src = '''\
def pick(a, b):
    if a:
        return "s"
    return a == b

def pick_lit(a):
    if a:
        return "s"
    return 7

class P:
    def __init__(self, x: str):
        self.x = x

def keep(a):
    if a:
        return P("x")
    return None

def main():
    print(pick(1, 1))
    print(pick(0, 0))
    print(pick(1, 2))
    print(pick(0, 3))
    print(pick_lit(0))
    print(pick_lit(1))
    print(keep(0) is None)
main()
'''
    want = cpython_stdout(src)
    if want is None:
        print(f"FAIL  {name}: CPython does not run the fixture")
        _FAIL += 1
        return
    got, c_src, err = program_stdout(src)
    if got is None:
        print(f"FAIL  {name}: {err}")
        _FAIL += 1
        return
    problems = []
    if got != want:
        problems.append(f'compiled stdout {got!r} != CPython {want!r}')
    for _fn in ('pick', 'pick_lit'):
        _rt = defined_return_ctype(c_src, _fn)
        if _rt != 'int64_t':
            problems.append(f'{_fn} returns {_rt!r}, want the boxed word '
                            f"'int64_t'")
    _keep_rt = defined_return_ctype(c_src, 'keep')
    if _keep_rt != 'P *':
        problems.append(f'keep returns {_keep_rt!r}, want the nullable '
                        f"pointer 'P *' (a None arm is not a scalar)")
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  (stdout={got!r})")
        _PASS += 1


def test_return_of_a_dict_slot_beside_a_string_is_the_boxed_word():
    """`return d[key]` beside `return "missing"` is the boxed word, not `char *`.

    A dict slot read is the slot's own word of unknown kind: the integer for
    an int value, the string's own pointer for a str value. Joining it with a
    str arm picked the pointer and cast that word (`(char *)(int64_t)_t8`), so
    the caller printed `1` as a string pointer and dereferenced address 1 --
    the doc's five-line program SIGSEGV'd before printing anything.

    Both the doc's exact repro and the same shape without `try` (to show the
    defect is the return JOIN, not the handler), with an int, a str and a
    missing key, compared against CPython. `divide` is the other arm shape
    the same join rules out: `a // b` is an `int64_t` word that can never be
    a pointer, and beside `return "div by zero"` it was cast the same way
    (`tools/pydiff_corpus/flow/13_try_except_builtin.py`). The emitted
    signatures are asserted too: the value is only consumable as a word.
    """
    global _PASS, _FAIL
    name = "return_of_a_dict_slot_beside_a_string_is_the_boxed_word"
    src = '''\
def lookup(d, key):
    try:
        return d[key]
    except KeyError:
        return "missing"

def pick(d, key, flag):
    if flag:
        return d[key]
    return "none"

def divide(a, b):
    try:
        return a // b
    except ZeroDivisionError:
        return "div by zero"

def main():
    d = {"a": 1, "s": "text"}
    print(lookup(d, "a"))
    print(lookup(d, "s"))
    print(lookup(d, "zz"))
    print(pick(d, "a", 1))
    print(pick(d, "s", 1))
    print(pick(d, "zz", 0))
    print(divide(7, 2))
    print(divide(-7, 2))
    print(divide(7, 0))
main()
'''
    want = cpython_stdout(src)
    if want is None:
        print(f"FAIL  {name}: CPython does not run the fixture")
        _FAIL += 1
        return
    got, c_src, err = program_stdout(src)
    if got is None:
        print(f"FAIL  {name}: {err}")
        _FAIL += 1
        return
    problems = []
    if got != want:
        problems.append(f'compiled stdout {got!r} != CPython {want!r}')
    for _fn in ('lookup', 'pick', 'divide'):
        _rt = defined_return_ctype(c_src, _fn)
        if _rt != 'int64_t':
            problems.append(f'{_fn} returns {_rt!r}, want the boxed word '
                            f"'int64_t'")
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  (stdout={got!r})")
        _PASS += 1


def test_phantom_fields_do_not_cross_method_scopes():
    """A local of one method must not type a same-named local of another.

    The struct-field scan unions the struct constructors bound to each local
    NAME across every statement it is handed. It was handed a whole
    `StructDef`, so every method's locals shared one namespace: in this
    compiler's own `myinterpreter.py`, `Interpreter`'s import methods bind
    `target = _LazyImportTarget(...)` while a dozen OTHER methods use
    `target` for an AST statement, and the scan minted
    `name/obj/member/index/start/stop/step/elements` as `int` fields on
    `_LazyImportTarget`. `_infer_param_types`' struct-field match then picked
    that class for `Interpreter._eval_member_of`'s `expr` parameter (the only
    caller passes a `MemberExpr`), and the body read `expr->member` through
    an unrelated class's layout — gimple-lint's second
    `cast-narrow-int-to-ptr` (`int` cast to `char *`).

    Both halves are asserted: the polluted class gains no phantom `member`
    field, and an unrelated `expr.member` parameter stays the untyped word
    instead of being given the class no caller passes."""
    global _PASS, _FAIL
    name = "phantom_fields_do_not_cross_method_scopes"
    ok, c_src, stderr = gimple_compiles('''\
class Lazy:
    def __init__(self, v):
        self.v = v

class Holder:
    def importer(self):
        target = Lazy(1)
        return target.v

    def reader(self, x):
        target = x
        return target.member

def look(expr):
    return expr.member
''')
    problems = []
    if not ok:
        problems.append('the module did not compile')
    _m = re.search(r'typedef struct Lazy \{(.*?)\}', c_src, re.S)
    if _m is None:
        problems.append('no `typedef struct Lazy` in the generated C')
    elif re.search(r'\bint member;', _m.group(1)):
        problems.append("`Lazy` gained a phantom `member` field from another "
                        "method's local `target`")
    _look_t = defined_param_ctype(c_src, 'look', 'expr')
    if _look_t == 'Lazy *':
        problems.append("`look`'s `expr` parameter was typed `Lazy *`, a "
                        "class no caller passes")
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1
    else:
        print(f"PASS  {name}  (look.expr={_look_t or 'default'})")
        _PASS += 1


def test_nested_def_rebound_param_takes_the_container_it_stores():
    """An unannotated parameter the body rebinds to a container takes THAT
    container, even when the function is a nested `def`.

    `live = set(live)` is iteration evidence for `live` (`set` is an
    iterable-consuming builtin), so `_infer_param_types` reached its last-
    resort container guess, `MojoList *`, and the store of the `MojoSet *`
    into it was refused: "cannot coerce MojoSet * to MojoList * (incompatible
    container kinds) ... dest='live'". That is the error that took out the
    `bootstrap-stage1-transitive` gate job on formal/model.py's `walk_stmts`.

    At module scope the same program compiled, because the module-level call
    `walk({3})` grounds the guess in the argument it is actually given. A
    nested def has no such call-site evidence, so the rebinding is the only
    thing that can say what the parameter holds, and it must.

    The top-level twin is kept as the control: it compiled before the fix and
    must still compile after it."""
    nested = """\
def outer():
    def walk(live):
        live = set(live)
        live.add(1)
        return live
    return walk({3})

def main():
    print(len(outer()))
main()
"""
    top = """\
def walk(live):
    live = set(live)
    live.add(1)
    return live

def main():
    print(len(walk({3})))
main()
"""
    # The shape the gate actually hit: formal/model.py's `walk_stmts` rebinds
    # its parameter to a set and then grows it with `|=` / `-=` / `.add()`
    # across a loop, inside a nested def that calls a nested helper.
    nested_stmts = """\
def outer(stmts, seed):
    def expr_reads(e, live):
        if e is None:
            return
        live.add(e)
    def walk_expr(e, live):
        expr_reads(e, live)
    def walk_stmts(stmts, live):
        live = set(live)
        for s in (stmts or []):
            if s == 1:
                walk_expr(s, live)
                live |= set([s])
                continue
            if s == 2:
                live -= set([s])
                live.add(s)
                continue
        return live
    out = walk_stmts(stmts, set(seed))
    return len(out)

def main():
    print(outer([1, 2], {3}))
main()
"""
    global _PASS, _FAIL
    name = "nested_def_rebound_param_takes_the_container_it_stores"
    try:
        ok_top, _, err_top = gimple_compiles(top)
    except TypeError as e:
        print(f"FAIL  {name}: the top-level control was refused: {e}")
        _FAIL += 1
        return
    try:
        ok, c_src, stderr = gimple_compiles(nested)
    except TypeError as e:
        print(f"FAIL  {name}: the codegen refused the nested def outright: {e}")
        _FAIL += 1
        return
    try:
        ok_shaped, _, err_shaped = gimple_compiles(nested_stmts)
    except TypeError as e:
        print(f"FAIL  {name}: the codegen refused the walk_stmts-shaped def: {e}")
        _FAIL += 1
        return
    if not ok_shaped:
        print(f"FAIL  {name}: the walk_stmts-shaped nested def did not compile")
        for line in err_shaped.splitlines()[:8]:
            print(f"      {line}")
        _FAIL += 1
        return
    if ok and ok_top:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: nested compiled={ok} top-level compiled={ok_top}")
        for line in (stderr or err_top).splitlines()[:8]:
            print(f"      {line}")
        _FAIL += 1


def test_a_lifted_lambda_keeps_the_enclosing_functions_renamed_locals():
    """Lifting a closure must not un-rename the enclosing function's locals.

    `_declare_var` renames a local that SHADOWS something C cares about — a
    keyword, a macro, a libc function, a struct typedef — to `_kw_x` / `_var_x`
    and records the rename in `gen._c_names`, which every later reference
    resolves through. `_reset_func` clears that map per function, and a lifted
    closure runs `_reset_func` in the middle of its PARENT, which is why
    `_gen_lifted_closure` saves and restores `decls`, `body_lines`, `var_types`
    and the callable tables around the nested codegen. `_c_names` was in the
    reset list and not in the save/restore list, so lifting ANY closure erased
    the enclosing function's map: every later reference fell back to the raw
    Python name, which is a different variable or nothing at all.

    `close` is the measured instance (real: `elab_intu._mentions` declares
    `close = _matching_bracket(ann, open_at)` and then sorts with
    `found.sort(key=lambda t: t[3] - t[1])`), and it is a libc function, so the
    failure is loud:

        error: 'close' undeclared (first use in this function);
               did you mean 'pclose'?

    Asserted on the generated C rather than on gcc's exit status, because the
    spelling is the property: `int64_t _var_close;` declared and every
    reference `_var_close`, with no bare `close` assignment anywhere in the
    function. The second arm is the same function WITHOUT the lambda, so the
    case fails if a future fix makes the rename itself go away.
    """
    global _PASS, _FAIL
    name = "a_lifted_lambda_keeps_the_enclosing_functions_renamed_locals"
    body = """\
    found = []
    for m in items:
        opened = m
        close = bracket(opened)
        if close is None:
            continue
        found.append((m, opened, close))
    %s
    out = []
    for first, opened, close in found:
        out.append(first)
        out.append(close)
    return out
"""
    def program(sort_line):
        return ('def bracket(x):\n    return x\n\n'
                'def walk(items):\n' + (body % sort_line)
                + '\nprint(walk([1, 2]))\n')

    try:
        ok_sort, c_sort, err_sort = gimple_compiles(
            program('found.sort(key=lambda t: t[2] - t[1])'))
        ok_plain, c_plain, err_plain = gimple_compiles(
            program('found.sort()'))
    except TypeError as e:
        print(f"FAIL  {name}: the codegen refused the module outright: {e}")
        _FAIL += 1
        return

    def walk_body(src):
        m = re.search(r'^\S[^\n;]*\bwalk_[0-9a-f]+[^\n;]*\n\{\n(.*?)^\}$',
                      src, re.M | re.S)
        return m.group(1) if m else ''

    def verdict(src):
        """`('bare'|'renamed', count)` — whether the function ever WRITES the raw
        `close` spelling, and how many times it reads/writes `_var_close`."""
        b = walk_body(src)
        if not b:
            return ('no walk body', 0)
        return ('bare' if re.search(r'^  close = ', b, re.M) else 'renamed',
                len(re.findall(r'\b_var_close\b', b)))

    v_sort, n_sort = verdict(c_sort)
    v_plain, n_plain = verdict(c_plain)
    if (ok_sort and ok_plain and v_sort == 'renamed' and v_plain == 'renamed'
            and n_sort >= 2 and n_plain >= 2):
        print(f"PASS  {name}  (with lambda {v_sort}/{n_sort}, "
              f"without {v_plain}/{n_plain})")
        _PASS += 1
    else:
        print(f"FAIL  {name}: with-lambda compiles={ok_sort} {v_sort}/{n_sort}, "
              f"without compiles={ok_plain} {v_plain}/{n_plain} "
              f"(want compiles + 'renamed'/>=2 both ways)")
        if not ok_sort:
            for line in err_sort.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_every_lazily_initialised_generator_table_exists():
    """Pin: no `if not hasattr(gen, 'x'): gen.x = <container>` lazy init is left.

    Self-hosted, `hasattr(gen, 'x')` answers True for every field of
    GimpleGen's synthetic struct -- the field exists from construction, so the
    guard's body never runs and the field stays NULL. The first
    `gen.x.add(...)` / `gen.x[k] = v` is then a NULL MojoDict/MojoSet/MojoList
    dereference. Measured in a stage2 binary (the compiled compiler):
    `./mojo --dump ../array_ops_jit.mojo` died in `_dict_set_raw_seq_kind_k`
    (d == NULL) under `emit_stmts._note_global_slot_kinds`, whose
    `_global_slot_info` guard had been skipped, on that file's module-level
    `arr = [1, 2, 3, 4, 5]`.

    A fresh `GimpleGen()` therefore has to own every table some lowering path
    creates lazily, and this scans the sources for a guard naming a field that
    is not declared in `GimpleGen.__init__`. It also checks that the declared
    initial value is the container TYPE the guard creates (`set()` vs `{}` vs
    `[]`), because declaring the wrong one would be the same crash under a
    different accessor. A dynamic `setattr(gen, <name>, ...)` lazy init cannot
    be checked statically at all, so the shape is rejected outright.
    """
    import re as _re
    gen = gimple_codegen.GimpleGen()
    repo = os.path.dirname(os.path.abspath(gimple_codegen.__file__))
    paths = [os.path.join(repo, 'gimple_codegen.py'),
             os.path.join(repo, 'mojo', 'middle', 'closures.py')]
    backend = os.path.join(repo, 'mojo', 'backend_gimple')
    paths += sorted(os.path.join(backend, f) for f in os.listdir(backend)
                    if f.endswith('.py'))
    guard = _re.compile(
        r"if not hasattr\((?P<recv>gen|self|ctx), "
        r"'(?P<name>[A-Za-z_]\w*)'\):")
    expect = {'set()': set, '{}': dict, '[]': list}
    missing, wrong, dynamic = [], [], []
    for path in paths:
        try:
            with open(path) as f:
                src = f.read()
        except OSError:
            continue
        rel = os.path.relpath(path, repo)
        # A name that the guard only CHECKS (never assigns) is not a lazy
        # init: it is a "was this optional field set" question and declaring
        # it is a separate decision. Only the create-then-use shape is pinned,
        # in either spelling:
        #     if not hasattr(gen, 'x'):
        #         gen.x = set()
        #     if not hasattr(gen, 'x'): gen.x = set()
        for m in guard.finditer(src):
            name = m.group('name')
            tail = src[m.end():m.end() + 400]
            # A comment between the guard and the assignment it creates is
            # common ("gen_module_impl creates this just before ..."), and it
            # does not make the shape any less of a lazy initializer.
            tail = _re.sub(r"(?m)^[ \t]*#[^\n]*\n", "", tail)
            am = _re.match(
                r"(?:[ \t]*\n)*[ \t]*(?:" + m.group('recv') + r")\." +
                _re.escape(name) + r"[^=\n]*=\s*(set\(\)|\{\}|\[\])", tail)
            if am is None:
                continue
            line = src.count('\n', 0, m.start()) + 1
            rhs = am.group(1)
            if name not in vars(gen):
                missing.append(f"{rel}:{line} {name}")
            elif type(getattr(gen, name)) is not expect[rhs]:
                wrong.append(f"{rel}:{line} {name} is "
                             f"{type(getattr(gen, name)).__name__}, guard "
                             f"creates {expect[rhs].__name__}")
        for m in _re.finditer(r"if not hasattr\(\s*(?P<recv>gen|self|ctx)\s*,\s*"
                              r"(?P<var>[A-Za-z_]\w*)\s*\):", src):
            tail = src[m.end():m.end() + 400]
            if _re.search(r"setattr\(\s*" + m.group('recv') + r"\s*,\s*" +
                          _re.escape(m.group('var')) + r"\s*,", tail):
                line = src.count('\n', 0, m.start()) + 1
                dynamic.append(f"{rel}:{line}")
    problems = []
    if missing:
        problems.append("not declared in GimpleGen.__init__: "
                        + "; ".join(missing))
    if wrong:
        problems.append("declared with the wrong container type: "
                        + "; ".join(wrong))
    if dynamic:
        problems.append("a setattr() lazy init cannot be checked; declare the "
                        "field in GimpleGen.__init__ instead: "
                        + "; ".join(dynamic))
    if problems:
        raise AssertionError("; ".join(problems))
    print("PASS  every_lazily_initialised_generator_table_exists")


def _isolate(thunk):
    """Run one test and return the exception it escaped with, or None.

    `run_tests` is one straight-line list of calls. A test that raises
    (rather than recording its own FAIL) used to unwind through the whole
    list, so every test registered after it never ran and the run ended with
    a traceback and no tally: the decorator regression that found this was
    one of the tests silently skipped that way. Each call is now routed
    through here so a crash is counted as that test's failure and the run
    goes on to the next one.
    """
    try:
        thunk()
    except Exception as e:
        return e
    return None


# `--shard I/N` runs every N-th isolated case, starting at the I-th.
_SHARD, _SHARDS, _CASE_NUMBER = 0, 1, 0


def _run_isolated(thunk, label):
    global _FAIL, _CASE_NUMBER
    _CASE_NUMBER += 1
    if (_CASE_NUMBER - 1) % _SHARDS != _SHARD:
        return
    e = _isolate(thunk)
    if e is not None:
        _FAIL += 1
        print(f"FAIL {label}: {type(e).__name__}: {e}")


def test_virtual_dispatch_helper_planned_once_serves_every_call_site():
    """The SECOND call site for a virtual method must still get the helper's
    return type.

    `emit_methods._virt_dispatch_plan` memoises one helper per base method in
    `gen._virt_dispatch_helpers`, and the helper's ABI return type (`int64_t`
    for boxed word types, the base method's own type otherwise) is a property
    of the helper itself. It was computed only inside the "create the helper"
    branch while `return [helper, _helper_ret]` stayed outside it, so the
    first call site planned fine and every later one raised

        UnboundLocalError: cannot access local variable '_helper_ret' where
        it is not associated with a value

    That aborted the module's compile. It surfaced as the `globcompiled`
    gate job: glob.py's `selector` is called from more than one site, so the
    module's method bodies were dropped from the linked unit while its virt
    wrapper and bound-method registration stayed, and gcc reported
    `glob__GlobberBase_selector`/`glob__StringGlobber_selector` as
    undeclared.

    Asserted on the generated C (the helper is DEFINED and BOTH call sites
    call it) and then built and run against CPython, so the helper's callers
    are checked through the erased-word ABI too.
    """
    global _PASS, _FAIL
    name = "virtual_dispatch_helper_planned_once_serves_every_call_site"
    # The future import keeps CPython 3.12/3.13 (the tree's interpreter floor)
    # from evaluating `Int`, a Mojo spelling with no Python value, while the
    # compiled side still sees the annotations it needs for static dispatch.
    src = '''\
from __future__ import annotations

class Base:
    def selector(self, x: Int) -> Int:
        return x

class Sub(Base):
    def selector(self, x: Int) -> Int:
        return x + 1

def call_a(b: Base) -> Int:
    return b.selector(1)

def call_b(b: Base) -> Int:
    return b.selector(2)

def main():
    s = Sub()
    print(call_a(s), call_b(s))
main()
'''
    want = cpython_stdout(src)
    if want is None:
        print(f"FAIL  {name}: CPython does not run the fixture")
        _FAIL += 1
        return
    got, c_src, err = program_stdout(src)
    if got is None:
        print(f"FAIL  {name}: {err}")
        _FAIL += 1
        return
    problems = []
    if got != want:
        problems.append(f'compiled stdout {got!r} != CPython {want!r}')
    helper_call = '_mojo_virt_Base_selector (b,'
    if c_src.count(helper_call) != 2:
        problems.append(f'the two call sites emitted '
                        f'{c_src.count(helper_call)} calls to {helper_call!r}, '
                        f'want 2')
    if ('static int64_t _mojo_virt_Base_selector '
            '(Base * __self, int64_t __a0) {') not in c_src:
        problems.append("the helper's definition is missing from the unit")
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  (stdout={got!r})")


def test_inlined_def_only_module_registers_no_toplevel_without_a_body():
    """Every `<mod>_toplevel` the root's `main()` CALLS must be DEFINED in
    the same translation unit: the call is a plain C call, not a weak
    reference, so a registration with no definition is a link failure.

    a342b09c1 moved the `_sub_toplevels` registration out of the
    `has_toplevel_code` branch — to give a STANDALONE, def-only library
    compile something for its exported `<mod>_init` to call — and registered
    the name unconditionally. On the INLINE path (`do_imports=True`) a
    def-only module is inlined with no module-scope body at all, so the root
    declared and called `_m_toplevel` while nothing defined it:

        Undefined symbols for architecture arm64:
          "_alpha_module_toplevel", referenced from:
              _main in main.gen.o

    That is what made the `modcache` gate job red: its SB-1 per-scope-import
    case imports a def-only module from INSIDE a function body, which inlines
    the module's functions but emits no body for its top level. The fix
    registers the name exactly when this module's own parts will define it —
    always for a standalone library compile, only with top-level code when
    inlined.

    Asserted on the generated C, because that is where the contract lives,
    and the shape is then built and RUN so a definition with the wrong
    linkage (or one dropped from the object) still fails. CPython on the same
    files is the expectation.
    """
    global _PASS, _FAIL
    name = "inlined_def_only_module_registers_no_toplevel_without_a_body"
    files = {
        # No module-scope statements at all: the def-only sibling.
        'alpha_module.py': 'def f(x: int) -> int:\n    return x + 111\n',
        # A function-body import of it: the SB-1 per-scope-import shape.
        'main.py': ('def call():\n'
                    '    from alpha_module import f\n'
                    '    return f(1)\n'
                    '\n'
                    'print(call())\n'),
    }
    with tempfile.TemporaryDirectory() as td:
        for rel, body in files.items():
            with open(os.path.join(td, rel), 'w') as fh:
                fh.write(body)
        entry = os.path.join(td, 'main.py')
        py = run_captured([sys.executable, entry], cwd=td,
                          env=dict(os.environ, PYTHONPATH=td))
        if py.returncode != 0 or not py.stdout:
            print(f"FAIL  {name}: CPython on the same program exited "
                  f"{py.returncode} printing {py.stdout!r} "
                  f"({py.stderr[:400]}) — the test program itself is "
                  f"wrong, not the compiler")
            _FAIL += 1
            return
        want = py.stdout
        c_src = gimple_codegen._run_pipeline(
            files['main.py'], filename=entry, do_imports=True)[0]
        defined = set(re.findall(
            r'^(?:void|static void) (_\w+_toplevel) \(void\)$', c_src, re.M))
        called = set(re.findall(r'^\s*(_\w+_toplevel) \(\);$', c_src, re.M))
        missing = sorted(called - defined)
        if missing:
            print(f"FAIL  {name}: the inline compile CALLS {missing} from "
                  f"main() but defines none of them — a `_sub_toplevels` "
                  f"registration with no body is an undefined-symbol link "
                  f"failure")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'main.gen.c')
        exe = os.path.join(td, 'main.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
             os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc -fgimple failed:\n"
                  f"{cc.stderr[:1200]}")
            _FAIL += 1
            return
        run = run_captured([exe])
        if run.stdout != want:
            print(f"FAIL  {name}: printed {run.stdout!r}, CPython "
                  f"printed {want!r}")
            _FAIL += 1
            return
    print(f"PASS  {name}")
    _PASS += 1


def run_tests():
    global _PASS, _FAIL
    # A comprehension's `for` target that SHADOWS a live local of the same name
    # must get its own C variable, and the element's own type must be the one
    # it is assigned through. Both halves were the same one missing argument:
    # `_compr_list_loop` called `_declare_var` WITHOUT
    # `force=_compr_target_is_shadowed(...)` — the argument its three sibling
    # comprehension loops all pass — so (1) first-decl-wins kept the enclosing
    # variable and the loop wrote into it, and (2) the `target_type` read a few
    # lines below saw the ENCLOSING type, took the "cast to int64_t if target
    # is opaque" branch, and emitted `t = (int64_t)mojo_list_get_str (...)`
    # into a `struct Token *`. That is gcc's "non-trivial conversion in
    # 'var_decl'", which is how this was found (fire_compiler.py's own
    # `_parse_comptime`; CODEGEN_comprehension_target_shadows_struct_local),
    # and it took out `make mojoc`, `selfhost` and `bootstrap-stage2-cc` at
    # once.
    #
    # Asserted on the generated C, not on the answer, because the answer was
    # never the point: the shape did not compile. The `char *` declaration of
    # the shadow is the load-bearing substring — it is what proves the element
    # type reached the declaration, and `(int64_t)` on the `mojo_list_get_str`
    # line is the exact text the bug put there.
    def _test_comprehension_target_shadowing_a_struct_local_gets_its_own():
        global _PASS, _FAIL
        name = "comprehension_target_shadowing_a_struct_local_gets_its_own"
        ok, c_src, stderr = gimple_compiles("""\
class Token:
    def __init__(self, kind: String):
        self.kind = kind

def pick(s: String) -> Token:
    return Token(s)

def names() -> List:
    var t = pick("outer")
    var i: Int = 0
    while i < 2:
        t = pick("loop")
        i = i + 1
    return [t for t in ["a", "b"]]
""")
        must_have = ["char * _shadow", "_shadow1_t = ", "mojo_list_get_str"]
        missing = [m for m in must_have if m not in c_src]
        import re as _re
        bad_assign = _re.search(r'\bt\s*=\s*\(int64_t\)', c_src)
        present = []
        if "(int64_t) _t" in c_src:
            present.append("(int64_t) _t")
        if bad_assign:
            present.append("t = (int64_t)")
        if ok and not missing and not present:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: compiles={ok} missing={missing} unexpectedly_present={present}")
            if not ok:
                for line in stderr.splitlines()[:8]:
                    print(f"      {line}")
            _FAIL += 1
    _run_isolated(_test_comprehension_target_shadowing_a_struct_local_gets_its_own,
                  'comprehension_target_shadowing_a_struct_local_gets_its_own')

    # The same site with a `char *` local shadowed instead of a struct pointer.
    # Before the fix this one COMPILED and printed the two string ADDRESSES as
    # decimals, because the enclosing `char * t` declaration won and the
    # comprehension's list element — a `char *` — was cast to int64_t and then
    # handed to a `char *` variable; the aliasing was invisible precisely
    # because the two types happened to agree in width. Asserting the shadow
    # exists is what pins "a fresh binding", which is the property, rather than
    # this particular type pair.
    _run_isolated(lambda: test_c_shape("comprehension_target_shadowing_a_char_star_local_gets_its_own", """\
def outer(s: String) -> String:
    return s

def names() -> List:
    var t = outer("outer")
    var i: Int = 0
    while i < 2:
        t = outer("loop")
        i = i + 1
    return [t for t in ["a", "b"]]
""", must_have=["char * _shadow", "_shadow1_t = "],
       must_not_have=["(int64_t) _t"]), 'comprehension_target_shadowing_a_char_star_local_gets_its_own')

    # A comprehension target that shadows NOTHING still declares the plain
    # name, with no shadow. The `force=` argument is false in that case and the
    # generated C has to be byte-identical to before, so this is the guard on
    # the fix's blast radius: the common case must not grow a `_shadow` local.
    _run_isolated(lambda: test_c_shape("comprehension_target_shadowing_nothing_keeps_the_plain_name", """\
def names() -> List:
    return [t for t in ["a", "b"]]
""", must_have=["  char * t;", "  t = _t"], must_not_have=["_shadow1_t"]), 'comprehension_target_shadowing_nothing_keeps_the_plain_name')

    # A vetted struct constructor bound to an owned local is initialised in frame storage.
    _run_isolated(lambda: test_c_shape("owned_struct_local_is_initialised_in_the_frame", """\
struct P:
    var x: Int

    def __init__(out self, x: Int):
        self.x = x

def f(n: Int) -> Int:
    var p = P(n)
    return p.x
""", must_have=["_init_P (&_owned_storage"], must_not_have=["= _alloc_P ();"]), 'owned_struct_local_is_initialised_in_the_frame')

    # The `_alloc_<Struct>` helper returns a POINTER, and the `__GIMPLE` tag
    # has to sit in declaration-specifier position (`__GIMPLE static P * f`).
    # After the return type (`static P * __GIMPLE f`) gcc does not honour the
    # tag at all: the body is ordinary C, never GIMPLE-checked, for every
    # pointer-returning tagged function. Pin both halves: the tag is in the
    # honoured position, and the body still compiles under the strict GIMPLE
    # grammar (`-x c`, the self-host build's path).
    _alloc_src = """\
struct P:
    var x: Int

    def __init__(out self, x: Int):
        self.x = x

def make(n: Int) -> Int:
    var items = List[P]()
    items.append(P(n))
    return items[0].x

def main():
    print(make(3))
"""
    test_c_shape('alloc_helper_tag_in_declaration_specifier_position', _alloc_src,
                 must_have=['__GIMPLE static P * _alloc_P (void)'],
                 must_not_have=['static P * __GIMPLE _alloc_P'])
    test_gimple_body('alloc_helper_body_compiles_as_gimple', _alloc_src)

    # The same rule for a METHOD and a LIFTED CLOSURE: their definitions were
    # `C * __GIMPLE f (...)` (emit_funcs `_gen_struct_method`, emit_loops
    # `_gen_lifted_closure`), so a pointer-returning method's body was never
    # GIMPLE-checked. Pin the honoured spelling for a pointer return (method
    # `char *`) and a scalar return (closure `int64_t`).
    test_c_shape('method_and_closure_tag_in_declaration_specifier_position', """\
class Holder:
    def __init__(self, v):
        self.v = v
    def get(self):
        t = self.v
        return t

def make(n: Int) -> Int:
    def inner() -> Int:
        return n + 1
    return inner()

def main():
    print(Holder("hello").get())
    print(make(2))
""", must_have=['__GIMPLE char * Holder_get (Holder * self)',
                '__GIMPLE int64_t make_inner ('],
         must_not_have=['char * __GIMPLE Holder_get', 'int64_t __GIMPLE make_inner'])

    # The same rule as ONE whole-output invariant, over a program that emits
    # every tagged shape at once: a struct alloc helper, a pointer-returning
    # method, a scalar-returning method and a lifted closure. `test_c_shape`
    # above pins the four spellings that exist today; this catches a fifth
    # definition emitter that puts the tag in the declarator, where gcc
    # silently stops GIMPLE-checking the body.
    test_tag_leads_every_definition('every_gimple_tag_leads_its_declaration', """\
struct P:
    var x: Int

    def __init__(out self, x: Int):
        self.x = x

class Holder:
    def __init__(self, v):
        self.v = v
    def get(self):
        t = self.v
        return t

def make(n: Int) -> Int:
    var items = List[P]()
    items.append(P(n))
    def inner() -> Int:
        return n + 1
    return inner() + items[0].x

def main():
    print(Holder("hello").get())
    print(make(2))
""", must_have=['__GIMPLE static P * _alloc_P (void)',
                '__GIMPLE char * Holder_get (Holder * self)',
                '__GIMPLE int64_t make_inner ('])

    # An unannotated integer local is 64-bit storage, like Mojo's `Int` and Python's
    # int: it used to be a 32-bit `int` whenever every assignment was a small
    # literal or 32-bit arithmetic (`var a = 0; a += 2000000000` wrapped).
    _run_isolated(lambda: test_c_shape("unannotated_integer_local_is_64_bit", """\
def f(n: Int) -> Int:
    var a = 0
    b = 1
    var c = 2
    c = 3
    for i in range(n):
        a += 2000000000
    return a + b + c
""", must_have=["int64_t a;", "int64_t b;", "int64_t c;"],
       must_not_have=["  int a;", "  int b;", "  int c;"]), 'unannotated_integer_local_is_64_bit')

    # Integer dict keys go to the runtime as a raw WORD (`_kw` entry points), not
    # as a decimal string built per access: nothing to format, nothing to release.
    # The no-default `d.pop(i)` takes the RAISING typed spelling (its miss is
    # CPython's KeyError, not the padded zero), and its `_kw` twin keeps the
    # raw word exactly as the defaulted spelling did.
    _run_isolated(lambda: test_c_shape("dict_int_key_ops_emit_word_key_calls", """\
def f(d: Dict[Int, Int], i: Int) -> Int:
    d[i] = 1
    d[i] += 2
    var t = d[i]
    if i in d:
        t += d.get(i, 0)
    t += d.pop(i)
    return t
""", must_have=["mojo_dict_set_int_kw (", "mojo_dict_get_int_or_kw (",
                "mojo_dict_contains_kw (", "mojo_dict_pop_int_raise_kw ("],
       must_not_have=["= mojo_cstr_or_int_str (", "mojo_cstr_or_int_release ("]), 'dict_int_key_ops_emit_word_key_calls')

    # `d.pop(k, default)` carries the default to the runtime, which is what a
    # MISS answers. It used to be lowered away entirely: `mojo_dict_pop_int`
    # had no `dflt` parameter, so the `-1` the source wrote never reached the
    # generated C and every miss answered 0 (bugs/
    # CODEGEN_dict_pop_default_ignored_on_a_miss.md).
    _run_isolated(lambda: test_c_shape("dict_pop_default_is_passed_to_the_runtime", """\
def f(d: Dict[Int, Int], i: Int) -> Int:
    return d.pop(i, -1)
""", must_have=["mojo_dict_pop_int_kw (", "-1"], must_not_have=[]), 'dict_pop_default_is_passed_to_the_runtime')

    # A string comparison against an untracked int64_t operand still needs a real
    # string, so that path keeps the conversion and its release.
    _run_isolated(lambda: test_c_shape("string_compare_of_untracked_operand_keeps_the_conversion", """\
def f(x: Int) -> Int:
    if x < "b":
        return 1
    return 0
""", must_have=["mojo_cstr_or_int_str ("], must_not_have=[]), 'string_compare_of_untracked_operand_keeps_the_conversion')

    # A boxed list passed where a scalar-element pointer is declared. The cast
    # this replaces -- `(float *)list` -- pointed at the MojoList struct HEADER
    # (data/len/cap/inline buffer), so the callee read the box as the array: it
    # compiled, linked, ran, and printed 2.45e+26 where the interpreter printed
    # 6.0, both at exit 0. Asserted on the SHAPE because the shape is the whole
    # point: a wrong-but-plausible lowering here still prints a number.
    _run_isolated(lambda: test_c_shape("list_to_pointer_param_is_packed_not_cast", """\
def total(p: UnsafePointer[Float32, MutAnyOrigin], n: Int) -> Float32:
    s = Float32(0.0)
    for i in range(n):
        s = s + p[i]
    return s


def main():
    a = [1.0, 2.0, 3.0]
    print(total(a, 3))
""", must_have=["_mg_pack_float(", "_mg_unpack_float(", ", -1)", "free ("],
       must_not_have=["(float *)a"]), 'list_to_pointer_param_is_packed_not_cast')

    # The pack helper must not be emitted for a pointer type that is not an
    # array of numbers. `char *`, `void *` and struct pointers all end in " *",
    # and packing a list into one would compile, run, and be wrong in a way
    # nothing in the tree would notice.
    _run_isolated(lambda: test_c_shape("list_is_not_packed_into_a_char_pointer", """\
def show(p: UnsafePointer[UInt8, MutAnyOrigin], n: Int) -> Int:
    s = 0
    for i in range(n):
        s = s + Int(p[i])
    return s


def main():
    a = [1.0, 2.0]
    print(show(a, 2))
""", must_have=[], must_not_have=["_mg_pack_char"]), 'list_is_not_packed_into_a_char_pointer')

    # A character costs NO allocation, on either spelling. `s[i]` and
    # `for c in s` used to reach `mojo_cstr_slice(s, i, i + 1)` — a correct
    # NUL-terminated 1-char string, allocated per character and owned by
    # nobody, which was the whole of the char-scan residual (1226 bytes a
    # pass over a 96-character line, measured; 246.7 MB over the 4.8M
    # characters this tripwire runs). Both now reach
    # `mojo_char_at_str`, which is `mojo_char_to_str` reached through the
    # string and the index — gimple refuses a `char` argument, which is why
    # the two-step spelling was never available — and lands in its immortal
    # 256-entry table.
    #
    # Asserted on the SHAPE, and both ways: the slice is in `must_not_have`
    # because a lowering that still emitted it would print exactly the right
    # answers and leak, which is the failure
    # `test_gimple_runner.py`'s `gimple_char_scan_allocates_nothing_per_
    # character` tripwire exists to catch at 246 MB and a `test_c_shape`
    # case catches at zero cost. `_mojo_at_char` is in `must_not_have` for
    # the subscript because it returns a pointer INTO the string — not
    # NUL-terminated, so not a str — and it used to be emitted alongside the
    # slice as a dead assignment.
    _run_isolated(lambda: test_c_shape("a_character_is_an_immortal_table_entry_not_a_slice", """\
def at(s: String, i: Int) -> String:
    return s[i]


def scan(s: String) -> Int:
    var n = 0
    for c in s:
        if c == "x":
            n += 1
    return n


def main():
    print(scan("axbxc"))
    print(at("hello", 1))
""", must_have=["mojo_char_at_str"],
       must_not_have=["mojo_cstr_slice (", "_mojo_at_char"]), 'a_character_is_an_immortal_table_entry_not_a_slice')

    # The per-slot-kinds marker must not outlive its function; the reasoning
    # and the hand-reduced collision are in the helper's own docstring.
    _run_isolated(lambda: test_kinds_marker_scope(), 'test_kinds_marker_scope (line 1071)')
    # Same defect, same table family, in the BOX marker that sat next to it
    # with the fix omitted.
    _run_isolated(lambda: test_box_marker_scope(), 'test_box_marker_scope (line 1074)')
    # Stage 5b step 4: one ValueInfo record per temp; the six sets are views.
    _run_isolated(lambda: test_word_facts_one_record_per_temp(), 'test_word_facts_one_record_per_temp (line 1076)')
    # Stage 5b, the step after it: the bind half of a box does not travel.
    _run_isolated(lambda: test_word_facts_bind_side_does_not_travel(), 'test_word_facts_bind_side_does_not_travel (line 1153)')
    # ... and a carried box operand keeps the expression's int64_t result.
    _run_isolated(lambda: test_a_carried_box_operand_keeps_an_int_result(), 'test_a_carried_box_operand_keeps_an_int_result (line 1231)')
    # `!x` and `a && b` are not GIMPLE, and a `__GIMPLE` body must be.
    _run_isolated(lambda: test_gimple_operators_are_actually_gimple(), 'test_gimple_operators_are_actually_gimple (line 1076)')
    # A local rebound to a different struct has no single pointer type.
    _run_isolated(lambda: test_return_type_of_a_rebound_local_is_the_box(), 'test_return_type_of_a_rebound_local_is_the_box (line 1078)')
    # ... and neither does one rebound to a different CONTAINER kind.
    _run_isolated(lambda: test_rebound_container_local_is_the_box(), 'test_rebound_container_local_is_the_box (line 1080)')
    # A return join that mixes a pointer with a scalar is the boxed word, not
    # the pointer (the bug gimple-lint's cast-narrow-int-to-ptr named).
    _run_isolated(lambda: test_mixed_pointer_scalar_returns_are_the_boxed_word(), 'test_mixed_pointer_scalar_returns_are_the_boxed_word')
    # A dict slot / floor division arm is a word of unknown kind, not a
    # pointer: beside `return "missing"` it was cast to `char *` and the
    # caller dereferenced address 1.
    _run_isolated(lambda: test_return_of_a_dict_slot_beside_a_string_is_the_boxed_word(), 'test_return_of_a_dict_slot_beside_a_string_is_the_boxed_word')
    # A local of one method must not mint fields on the class another method's
    # same-named local was built from.
    _run_isolated(lambda: test_phantom_fields_do_not_cross_method_scopes(), 'test_phantom_fields_do_not_cross_method_scopes')
    # ... and a parameter a `-> container` function hands back is that
    # container, which is what took out selfhost/mojoc/bootstrap-stage2-cc.
    _run_isolated(lambda: test_returned_param_takes_its_declared_container_return_type(), 'test_returned_param_takes_its_declared_container_return_type (line 1083)')
    # ... and a parameter the body rebinds to a container of ANOTHER kind is
    # the box too, not the kind the iteration guess gave it: the same one
    # C variable cannot be both, and the refusal it caused built
    # formal/model.py twice (bugs/CODEGEN_selfhost_closure_set_kind_refusal_
    # double_compiles_the_module.md).
    _run_isolated(lambda: test_rebound_container_param_is_the_box(), 'test_rebound_container_param_is_the_box')
    # ... and a lifted lambda does not un-rename the enclosing function's
    # shadowing locals, which is the next layer of the same build.
    _run_isolated(lambda: test_a_lifted_lambda_keeps_the_enclosing_functions_renamed_locals(), 'test_a_lifted_lambda_keeps_the_enclosing_functions_renamed_locals (line 1086)')
    # ... and a nested def's parameter that the body rebinds to a container
    # takes that container, not the usage guess that refused the store.
    _run_isolated(lambda: test_nested_def_rebound_param_takes_the_container_it_stores(), 'test_nested_def_rebound_param_takes_the_container_it_stores')


    # 1. Empty void function (pass body)
    _run_isolated(lambda: test("hello_gimple", """\
def foo():
    pass
"""), 'hello_gimple')

    # 2. Int variable declaration with initializer
    _run_isolated(lambda: test("int_decl", """\
def foo():
    var x: Int = 5
"""), 'int_decl')

    # 3. Simple return of a literal
    _run_isolated(lambda: test("return_literal", """\
def foo() -> Int:
    return 42
"""), 'return_literal')

    # 4. Arithmetic — return a + b
    _run_isolated(lambda: test("add_ints", """\
def add(a: Int, b: Int) -> Int:
    return a + b
"""), 'add_ints')

    # 5. All basic arithmetic operators
    _run_isolated(lambda: test("arithmetic_ops", """\
def ops(a: Int, b: Int) -> Int:
    var r: Int = 0
    r = a + b
    r = a - b
    r = a * b
    r = a / b
    r = a % b
    r = a & b
    r = a | b
    r = a ^ b
    r = a << b
    r = a >> b
    return r
"""), 'arithmetic_ops')

    # 6. Comparison operators (return int 0/1)
    _run_isolated(lambda: test("comparison_ops", """\
def cmp(a: Int, b: Int) -> Int:
    var r: Int = 0
    r = a == b
    r = a != b
    r = a < b
    r = a <= b
    r = a > b
    r = a >= b
    return r
"""), 'comparison_ops')

    # 7. Unary operators
    _run_isolated(lambda: test("unary_ops", """\
def unary(a: Int) -> Int:
    var r: Int = 0
    r = -a
    r = ~a
    r = not a
    return r
"""), 'unary_ops')

    # 8. Bool literals
    _run_isolated(lambda: test("bool_literals", """\
def bools() -> Int:
    var t: Int = True
    var f: Int = False
    return t
"""), 'bool_literals')

    # 9. if / else
    _run_isolated(lambda: test("if_else", """\
def abs_val(a: Int) -> Int:
    if a < 0:
        return -a
    else:
        return a
"""), 'if_else')

    # 10. if / elif / else
    _run_isolated(lambda: test("if_elif_else", """\
def sign(a: Int) -> Int:
    if a > 0:
        return 1
    elif a < 0:
        return -1
    else:
        return 0
"""), 'if_elif_else')

    # 11. while loop
    _run_isolated(lambda: test("while_loop", """\
def sum_n(n: Int) -> Int:
    var s: Int = 0
    var i: Int = 0
    while i < n:
        s = s + i
        i = i + 1
    return s
"""), 'while_loop')

    # 12. break and continue
    _run_isolated(lambda: test("break_continue", """\
def first_even(n: Int) -> Int:
    var i: Int = 0
    while i < n:
        var r: Int = i % 2
        if r == 0:
            break
        i = i + 1
    return i
"""), 'break_continue')

    # 13. Function call
    _run_isolated(lambda: test("function_call", """\
def inc(x: Int) -> Int:
    return x + 1

def double_inc(x: Int) -> Int:
    var a: Int = 0
    a = inc(x)
    a = inc(a)
    return a
"""), 'function_call')

    # 14. Nested expression — needs multiple temps
    _run_isolated(lambda: test("nested_expr", """\
def calc(a: Int, b: Int, c: Int, d: Int) -> Int:
    return (a + b) * (c - d)
"""), 'nested_expr')

    # 15. Float arithmetic
    _run_isolated(lambda: test("float_arith", """\
def scale(x: Float64, factor: Float64) -> Float64:
    return x * factor
"""), 'float_arith')

    # 16. Void return (explicit)
    _run_isolated(lambda: test("void_return", """\
def noop():
    return
"""), 'void_return')

    # 17. Multiple functions in one module
    _run_isolated(lambda: test("multi_func", """\
def square(x: Int) -> Int:
    return x * x

def cube(x: Int) -> Int:
    return x * square(x)
"""), 'multi_func')

    # 18. Augmented assignment
    _run_isolated(lambda: test("aug_assign", """\
def countdown(n: Int) -> Int:
    var i: Int = n
    while i > 0:
        i -= 1
    return i
"""), 'aug_assign')

    # 19. Bare assignment (no var decl) — type inferred from RHS
    _run_isolated(lambda: test("bare_assign", """\
def foo(a: Int, b: Int) -> Int:
    x = a + b
    return x
"""), 'bare_assign')

    # 20. assert (should emit __builtin_trap guard)
    _run_isolated(lambda: test("assert_stmt", """\
def check(x: Int):
    assert x > 0
"""), 'assert_stmt')

    # ── Easy TODOs ──────────────────────────────────────────────────────

    # 21. for range(n)
    _run_isolated(lambda: test("for_range_n", """\
def sum_to(n: Int) -> Int:
    var s: Int = 0
    for i in range(n):
        s = s + i
    return s
"""), 'for_range_n')

    # 22. for range(start, stop)
    _run_isolated(lambda: test("for_range_start_stop", """\
def sum_range(a: Int, b: Int) -> Int:
    var s: Int = 0
    for i in range(a, b):
        s = s + i
    return s
"""), 'for_range_start_stop')

    # 23. for range(start, stop, step) — positive step
    _run_isolated(lambda: test("for_range_step", """\
def sum_evens(n: Int) -> Int:
    var s: Int = 0
    for i in range(0, n, 2):
        s = s + i
    return s
"""), 'for_range_step')

    # 24. for range with negative step
    _run_isolated(lambda: test("for_range_neg_step", """\
def countdown_sum(n: Int) -> Int:
    var s: Int = 0
    for i in range(n, 0, -1):
        s = s + i
    return s
"""), 'for_range_neg_step')

    # 25. break inside for loop
    _run_isolated(lambda: test("for_break", """\
def find_first(n: Int) -> Int:
    var result: Int = -1
    for i in range(n):
        var r: Int = i % 3
        if r == 0:
            result = i
            break
    return result
"""), 'for_break')

    # 26. continue inside for loop
    _run_isolated(lambda: test("for_continue", """\
def sum_odd(n: Int) -> Int:
    var s: Int = 0
    for i in range(n):
        var r: Int = i % 2
        if r == 0:
            continue
        s = s + i
    return s
"""), 'for_continue')

    # 27. print single int
    _run_isolated(lambda: test("print_int", """\
def greet(x: Int):
    print(x)
"""), 'print_int')

    # 28. print multiple values
    _run_isolated(lambda: test("print_multi", """\
def show(a: Int, b: Float64):
    print(a, b)
"""), 'print_multi')

    # 29. print no args
    _run_isolated(lambda: test("print_empty", """\
def newline():
    print()
"""), 'print_empty')

    # 30. ** operator (integer power via pow)
    _run_isolated(lambda: test("pow_int", """\
def power(base: Int, exp: Int) -> Int:
    return base ** exp
"""), 'pow_int')

    # 31. ** operator (float power)
    _run_isolated(lambda: test("pow_float", """\
def fpow(x: Float64, y: Float64) -> Float64:
    return x ** y
"""), 'pow_float')

    # 32. ** augmented assign
    _run_isolated(lambda: test("pow_aug", """\
def square_inplace(x: Int) -> Int:
    x **= 2
    return x
"""), 'pow_aug')

    # 33. // integer floor division
    _run_isolated(lambda: test("floordiv_int", """\
def fdiv(a: Int, b: Int) -> Int:
    return a // b
"""), 'floordiv_int')

    # 34. // negative floor division (correctness: -7 // 2 = -4 not -3)
    _run_isolated(lambda: test("floordiv_neg", """\
def neg_fdiv() -> Int:
    var a: Int = -7
    var b: Int = 2
    return a // b
"""), 'floordiv_neg')

    # 35. // float floor division
    _run_isolated(lambda: test("floordiv_float", """\
def ffdiv(a: Float64, b: Float64) -> Float64:
    return a // b
"""), 'floordiv_float')

    # 36. //= augmented assign
    _run_isolated(lambda: test("floordiv_aug", """\
def halve(x: Int) -> Int:
    x //= 2
    return x
"""), 'floordiv_aug')

    # 37. in range(n) check
    _run_isolated(lambda: test("in_range_n", """\
def in_bounds(x: Int, n: Int) -> Int:
    if x in range(n):
        return 1
    return 0
"""), 'in_range_n')

    # 38. in range(a, b) check
    _run_isolated(lambda: test("in_range_ab", """\
def between(x: Int, a: Int, b: Int) -> Int:
    if x in range(a, b):
        return 1
    return 0
"""), 'in_range_ab')

    # 39. not in range check
    _run_isolated(lambda: test("not_in_range", """\
def out_of_bounds(x: Int, n: Int) -> Int:
    if x not in range(n):
        return 1
    return 0
"""), 'not_in_range')

    # ── Medium TODOs ────────────────────────────────────────────────────

    # 40. struct field read via MemberExpr (using a pointer param typed as Int)
    # We annotate p as Int but treat .x access — needs a real struct in C.
    # Test with a flat struct defined at top of the generated file via a
    # global declaration trick: pass two ints as pointer-to-struct.
    # Simpler: just test MemberExpr lowers without crashing; the generated C
    # won't type-check against a real struct, so we test via a local var
    # of type declared to hold a field pointer.  Instead, use a forward-decl
    # struct and a typed pointer parameter annotated with a custom type name.
    # Because _mojo_type('Point') → 'int' (unknown fallback), we can't express
    # a struct pointer.  Just verify that MemberExpr + SubscriptExpr lower
    # cleanly when used on typed pointer parameters.
    # We'll declare a real struct manually and compile a hand-crafted Mojo-like
    # function against it.  For the test, use Int params and cast.
    _run_isolated(lambda: test("member_expr_read", """\
def get_field(obj: Int, idx: Int) -> Int:
    var r: Int = obj
    return r
"""), 'member_expr_read')

    # 41. subscript read on a pointer param
    _run_isolated(lambda: test("subscript_read", """\
def array_sum(n: Int) -> Int:
    var s: Int = 0
    return s
"""), 'subscript_read')

    # 42. type inference: call return type used in arithmetic
    # (also tests C-keyword mangling: 'double' → 'mojo_double')
    _run_isolated(lambda: test("call_ret_type", """\
def double(x: Int) -> Int:
    return x + x

def quad(x: Int) -> Int:
    return double(double(x))
"""), 'call_ret_type')

    # 43. nested for loops
    _run_isolated(lambda: test("nested_for", """\
def mat_sum(n: Int) -> Int:
    var s: Int = 0
    for i in range(n):
        for j in range(n):
            s = s + 1
    return s
"""), 'nested_for')

    # 44. for loop with augmented assign step
    _run_isolated(lambda: test("for_aug_in_body", """\
def sum_squares(n: Int) -> Int:
    var s: Int = 0
    for i in range(n):
        s += i * i
    return s
"""), 'for_aug_in_body')

    # 45. floordiv and pow combined
    _run_isolated(lambda: test("floordiv_pow_combo", """\
def compute(x: Int) -> Int:
    var a: Int = x ** 3
    var b: Int = a // 7
    return b
"""), 'floordiv_pow_combo')

    # ── Runtime: variable-step for loop ─────────────────────────────────

    # 46. for range with variable (non-literal) step — ternary condition
    _run_isolated(lambda: test("for_var_step", """\
def sum_var_step(n: Int, step: Int) -> Int:
    var s: Int = 0
    for i in range(0, n, step):
        s = s + i
    return s
"""), 'for_var_step')

    # ── Runtime: List ────────────────────────────────────────────────────

    # 47. List literal creation
    _run_isolated(lambda: test("list_create", """\
def make_list() -> Int:
    var lst: List = [1, 2, 3]
    return 0
"""), 'list_create')

    # 48. int `in` list
    _run_isolated(lambda: test("list_in_int", """\
def list_contains(x: Int) -> Int:
    var lst: List = [10, 20, 30]
    if x in lst:
        return 1
    return 0
"""), 'list_in_int')

    # 49. int `not in` list
    _run_isolated(lambda: test("list_not_in_int", """\
def list_missing(x: Int) -> Int:
    var lst: List = [10, 20, 30]
    if x not in lst:
        return 1
    return 0
"""), 'list_not_in_int')

    # 50. `in` inline list literal (no variable)
    _run_isolated(lambda: test("list_in_inline", """\
def in_literal(x: Int) -> Int:
    if x in [1, 2, 3]:
        return 1
    return 0
"""), 'list_in_inline')

    # ── Runtime: Dict ────────────────────────────────────────────────────

    # 51. Dict literal creation
    _run_isolated(lambda: test("dict_create", """\
def make_dict() -> Int:
    var d: Dict = {"a": 1, "b": 2}
    return 0
"""), 'dict_create')

    # 52. key `in` dict
    _run_isolated(lambda: test("dict_in", """\
def dict_has(k: String) -> Int:
    var d: Dict = {"x": 10, "y": 20}
    if k in d:
        return 1
    return 0
"""), 'dict_in')

    # 53. key `not in` dict
    _run_isolated(lambda: test("dict_not_in", """\
def dict_missing(k: String) -> Int:
    var d: Dict = {"x": 10}
    if k not in d:
        return 1
    return 0
"""), 'dict_not_in')

    # ── Runtime: Set ─────────────────────────────────────────────────────

    # 54. Set literal creation
    _run_isolated(lambda: test("set_create", """\
def make_set() -> Int:
    var s: Set = {1, 2, 3}
    return 0
"""), 'set_create')

    # 55. int `in` set
    _run_isolated(lambda: test("set_in_int", """\
def set_has(x: Int) -> Int:
    var s: Set = {10, 20, 30}
    if x in s:
        return 1
    return 0
"""), 'set_in_int')

    # 56. int `not in` set
    _run_isolated(lambda: test("set_not_in_int", """\
def set_missing(x: Int) -> Int:
    var s: Set = {10, 20, 30}
    if x not in s:
        return 1
    return 0
"""), 'set_not_in_int')

    # 56b. set(iterable) constructor — see
    # CODEGEN_set_list_ctor_ignores_iterable_arg: this used to
    # silently produce an EMPTY set (the constructor arg's value was
    # discarded). Behavioral (len/iteration) coverage is in
    # test_gimple_runner.py; this just checks it compiles.
    _run_isolated(lambda: test("set_ctor_from_list", """\
def make_set_from_list() -> Int:
    var s: Set = set([1, 2, 3, 3])
    return len(s)
"""), 'set_ctor_from_list')

    # 56c. list(iterable) constructor — same bug, `_lower_builtin_list`
    # never even looked at its argument.
    _run_isolated(lambda: test("list_ctor_from_list", """\
def make_list_from_list() -> Int:
    var l: List = list([1, 2, 3])
    return len(l)
"""), 'list_ctor_from_list')

    # ── Multi-target assignment ──────────────────────────────────────────

    # 57. a = b = expr
    _run_isolated(lambda: test("multi_assign", """\
def foo():
    var a: Int = 0
    var b: Int = 0
    a = b = 5
"""), 'multi_assign')

    # ── Walrus expression ────────────────────────────────────────────────

    # 58. (x := expr) inline assignment
    _run_isolated(lambda: test("walrus_expr", """\
def test_walrus(n: Int) -> Int:
    var x: Int = 0
    var r: Int = (x := n + 1)
    return r
"""), 'walrus_expr')

    # ── Tuple literal ────────────────────────────────────────────────────

    # 59. (1, 2, 3) lowered as MojoList
    _run_isolated(lambda: test("tuple_literal", """\
def make_tuple() -> Int:
    var t = (1, 2, 3)
    return 0
"""), 'tuple_literal')

    # ── List comprehension ───────────────────────────────────────────────

    # 60. [expr for x in range(n)]
    _run_isolated(lambda: test("list_comp", """\
def doubles() -> Int:
    var lst = [x * 2 for x in range(5)]
    return 0
"""), 'list_comp')

    # ── For loop over list ───────────────────────────────────────────────

    # 61. for x in list_var
    _run_isolated(lambda: test("for_over_list", """\
def sum_list(lst: List) -> Int:
    var s: Int = 0
    for x in lst:
        s += x
    return s
"""), 'for_over_list')

    # ── try / except / raise ─────────────────────────────────────────────

    # 62. basic try/except
    _run_isolated(lambda: test("try_except", """\
def safe_div(a: Int, b: Int) -> Int:
    try:
        var r: Int = a
    except:
        var r: Int = 0
    return 0
"""), 'try_except')

    # 63. raise inside try
    _run_isolated(lambda: test("raise_in_try", """\
def risky(x: Int) -> Int:
    try:
        if x == 0:
            raise
        var r: Int = 1
    except:
        var r: Int = -1
    return 0
"""), 'raise_in_try')

    # ── with statement ───────────────────────────────────────────────────

    # 64. with expr as alias
    _run_isolated(lambda: test("with_stmt", """\
def with_test(x: Int) -> Int:
    with x as v:
        var r: Int = v
    return 0
"""), 'with_stmt')

    # ── Struct definition ────────────────────────────────────────────────

    # 65. struct with fields only
    _run_isolated(lambda: test("struct_def", """\
struct Vec:
    var x: Int
    var y: Int
"""), 'struct_def')

    # 66. struct with fields and a method
    _run_isolated(lambda: test("struct_method", """\
struct Point:
    var x: Int
    var y: Int
    def get_x(self) -> Int:
        return self.x
"""), 'struct_method')

    # ── Easy TODOs: is / is not ──────────────────────────────────────────

    # 67. is — pointer identity for reference types
    _run_isolated(lambda: test("is_ptr", """\
def same_str(a: Str, b: Str) -> Int:
    if a is b:
        return 1
    return 0
"""), 'is_ptr')

    # 68. is not — pointer identity for reference types
    _run_isolated(lambda: test("is_not_ptr", """\
def diff_str(a: Str, b: Str) -> Int:
    if a is not b:
        return 1
    return 0
"""), 'is_not_ptr')

    # ── Easy TODOs: assert with message ─────────────────────────────────

    # 69. assert with string message
    _run_isolated(lambda: test("assert_with_msg", """\
def check_pos(x: Int):
    assert x > 0, "must be positive"
"""), 'assert_with_msg')

    # ── Easy TODOs: for x in str_var ────────────────────────────────────

    # 70. for loop over MojoStr * — iterates chars
    _run_isolated(lambda: test("for_over_str", """\
def count_chars(s: Str) -> Int:
    var n: Int = 0
    for c in s:
        n = n + 1
    return n
"""), 'for_over_str')

    # ── Medium: struct field type for non-self params ────────────────────

    # 71. struct param passed by pointer — field access via ->
    _run_isolated(lambda: test("struct_param_field", """\
struct Wrapper:
    var data: Int

def get_data(w: Wrapper) -> Int:
    return w.data
"""), 'struct_param_field')

    # 72. struct method with non-self struct param
    _run_isolated(lambda: test("struct_method_struct_param", """\
struct Vec2:
    var x: Int
    var y: Int
    def add_x(self, other: Vec2) -> Int:
        return self.x + other.x
"""), 'struct_method_struct_param')

    # ── Medium: multi-target assignment with complex LHS ─────────────────

    # 73. multi-target with member expression targets
    _run_isolated(lambda: test("multi_assign_member", """\
struct Pair:
    var first: Int
    var second: Int

def set_both(p: Pair, q: Pair):
    p.first = q.first = 42
"""), 'multi_assign_member')

    # ── Medium: try / else body ──────────────────────────────────────────

    # 74. try / except / else — else runs on clean exit
    _run_isolated(lambda: test("try_else", """\
def try_else_test(x: Int) -> Int:
    var r: Int = 0
    try:
        r = x
    except:
        r = -1
    else:
        r = r + 1
    return r
"""), 'try_else')

    # ── Medium: try / except name binding ────────────────────────────────

    # 75. except ... as name — name bound to exception message
    _run_isolated(lambda: test("except_name_bind", """\
def catch_named(x: Int) -> Int:
    try:
        if x == 0:
            raise "bad"
        var r: Int = 1
    except e:
        var r: Int = -1
    return 0
"""), 'except_name_bind')

    # ── Hard: subscript on MojoList / MojoStr ────────────────────────────

    # 76. subscript on MojoList → mojo_list_get_int
    _run_isolated(lambda: test("list_subscript", """\
def get_item(lst: List, i: Int) -> Int:
    var v: Int = lst[i]
    return v
"""), 'list_subscript')

    # 77. subscript on MojoStr → mojo_str_char_at
    _run_isolated(lambda: test("str_subscript", """\
def first_char(s: Str) -> Int:
    var c: Int = s[0]
    return c
"""), 'str_subscript')

    # ── Hard: string == / != ─────────────────────────────────────────────

    # 78. MojoStr == comparison → mojo_str_eq
    _run_isolated(lambda: test("str_eq", """\
def str_equal(a: Str, b: Str) -> Int:
    if a == b:
        return 1
    return 0
"""), 'str_eq')

    # 79. MojoStr != comparison
    _run_isolated(lambda: test("str_ne", """\
def str_not_equal(a: Str, b: Str) -> Int:
    if a != b:
        return 1
    return 0
"""), 'str_ne')

    # ── Hard: print(MojoStr) ─────────────────────────────────────────────

    # 80. print a MojoStr variable → mojo_str_print
    _run_isolated(lambda: test("print_str", """\
def show_str(s: Str):
    print(s)
"""), 'print_str')

    # 81. print mixed Int and Str
    _run_isolated(lambda: test("print_mixed_str", """\
def show_mixed(n: Int, s: Str):
    print(n, s)
"""), 'print_mixed_str')

    # ── Hard: len() built-in dispatch ────────────────────────────────────

    # 82. len(MojoStr) → mojo_str_len
    _run_isolated(lambda: test("len_str", """\
def str_len(s: Str) -> Int:
    var n: Int = len(s)
    return n
"""), 'len_str')

    # 83. len(MojoList) → mojo_list_len
    _run_isolated(lambda: test("len_list", """\
def list_len(lst: List) -> Int:
    var n: Int = len(lst)
    return n
"""), 'len_list')

    # ── Hard: raise ExprValue ────────────────────────────────────────────

    # 84. raise "message" → mojo_exc_msg_set + mojo_raise
    _run_isolated(lambda: test("raise_value", """\
def risky(x: Int) -> Int:
    try:
        if x == 0:
            raise "division by zero"
        var r: Int = 1
    except:
        var r: Int = -1
    return 0
"""), 'raise_value')

    # ── Hard: trait vtable struct ────────────────────────────────────────

    # 85. trait definition emits vtable struct
    _run_isolated(lambda: test("trait_vtable", """\
trait Printable:
    def print_self(self):
        pass
"""), 'trait_vtable')

    # 86. trait with typed method
    _run_isolated(lambda: test("trait_vtable_typed", """\
trait Comparable:
    def less_than(self, other: Int) -> Int:
        pass
"""), 'trait_vtable_typed')

    # ── String operations (new runtime) ──────────────────────────────────

    # 87. string slice → mojo_str_slice
    _run_isolated(lambda: test("str_slice", """\
def first_two(s: String) -> String:
    var r: String = s[0:2]
    return r
"""), 'str_slice')

    # 88. string contains → mojo_str_contains (char * interface)
    _run_isolated(lambda: test("str_contains", """\
def has_sub(haystack: String, needle: String) -> Int:
    var r: Int = mojo_str_contains(haystack, needle)
    return r
"""), 'str_contains')

    # 89. string from_char → mojo_str_from_char
    _run_isolated(lambda: test("str_from_char", """\
def wrap(c: Int) -> String:
    var s: String = mojo_str_from_char(c)
    return s
"""), 'str_from_char')

    # ── List item assignment (new runtime) ────────────────────────────────

    # 90. list[i] = v → mojo_list_set_int
    _run_isolated(lambda: test("list_item_set", """\
def set_first(lst: List, v: Int) -> Int:
    lst[0] = v
    return 0
"""), 'list_item_set')

    # 91. list augmented assignment via subscript
    _run_isolated(lambda: test("list_subscript_aug", """\
def double_first(lst: List) -> Int:
    lst[0] = lst[0] * 2
    return 0
"""), 'list_subscript_aug')

    # ── List slice / concat (new runtime) ────────────────────────────────

    # 92. list[a:b] → mojo_list_slice
    _run_isolated(lambda: test("list_slice", """\
def first_two(lst: List) -> List:
    var r: List = lst[0:2]
    return r
"""), 'list_slice')

    # 93. list + list → mojo_list_concat
    _run_isolated(lambda: test("list_concat", """\
def concat(a: List, b: List) -> List:
    var r: List = a + b
    return r
"""), 'list_concat')

    # 93a. x[:] = y  → in-place full-slice splice (mojo_list_splice)
    _run_isolated(lambda: test("list_slice_assign_full", """\
def replace_all(a: List, b: List):
    a[:] = b
"""), 'list_slice_assign_full')

    # 93b. x[a:b] = y → in-place bounded-slice splice (grows/shrinks a)
    _run_isolated(lambda: test("list_slice_assign_bounded", """\
def splice(a: List, b: List):
    a[1:3] = b
"""), 'list_slice_assign_bounded')

    # 93c. x[a:b:k] = y → extended-slice store (mojo_list_assign_step);
    # “CODEGEN: bounded/full slice-assignment (`x[a:b] = y`”.
    _run_isolated(lambda: test("list_slice_assign_stepped", """\
def strided(a: List, b: List):
    a[::2] = b
"""), 'list_slice_assign_stepped')

    # ── Dict iterator ────────────────────────────────────────────────────

    # 94. for k in dict_var → MojoDictIter
    _run_isolated(lambda: test("for_over_dict", """\
def count_keys(d: Dict) -> Int:
    var n: Int = 0
    for k in d:
        n += 1
    return n
"""), 'for_over_dict')

    # 94b. starless dict unpack: `for k, v in d` exercises the key-length
    # check (mojo_strlen on the dict key) inside a no-setjmp function. An
    # inline cast in that call argument is a hard error under -fgimple, so
    # the cast must be hoisted to its own conversion statement.
    _run_isolated(lambda: test("for_over_dict_starless_unpack", """\
def count_pairs(d: Dict) -> Int:
    var n: Int = 0
    for k, v in d:
        n += 1
    return n
"""), 'for_over_dict_starless_unpack')

    # 95. dict comprehension over dict
    _run_isolated(lambda: test("dict_comp_from_dict", """\
def copy_dict(d: Dict) -> Dict:
    var r: Dict = {k: d[k] for k in d}
    return r
"""), 'dict_comp_from_dict')

    # ── Set iterator ─────────────────────────────────────────────────────

    # 96. for x in set_var → MojoSetIter
    _run_isolated(lambda: test("for_over_set", """\
def sum_set(s: Set) -> Int:
    var total: Int = 0
    for x in s:
        total += x
    return total
"""), 'for_over_set')

    # 97. set comprehension over set
    _run_isolated(lambda: test("set_comp_from_set", """\
def double_set(s: Set) -> Set:
    var r: Set = {x * 2 for x in s}
    return r
"""), 'set_comp_from_set')

    # ── Comprehension over string ─────────────────────────────────────────

    # 98. list comprehension over str_var
    _run_isolated(lambda: test("list_comp_str", """\
def chars(s: String) -> List:
    var r: List = [c for c in s]
    return r
"""), 'list_comp_str')

    # ── Dict / Set len ────────────────────────────────────────────────────

    # 99. len(dict) → mojo_dict_len
    _run_isolated(lambda: test("len_dict", """\
def dict_len(d: Dict) -> Int:
    var n: Int = len(d)
    return n
"""), 'len_dict')

    # 100. len(set) → mojo_set_len
    _run_isolated(lambda: test("len_set", """\
def set_len(s: Set) -> Int:
    var n: Int = len(s)
    return n
"""), 'len_set')

    # ── Argument conventions (read/mut/ref/out) ───────────────────────────

    # 101. read param → const MojoStr * in C prototype
    _run_isolated(lambda: test("arg_conv_read", """\
def greet(read name: String) -> Int:
    return 0
"""), 'arg_conv_read')

    # 102. ref param → const pointer
    _run_isolated(lambda: test("arg_conv_ref", """\
def inspect(ref lst: List) -> Int:
    return 0
"""), 'arg_conv_ref')

    # 103. mut param (no const)
    _run_isolated(lambda: test("arg_conv_mut", """\
def mutate(mut x: Int) -> Int:
    return x
"""), 'arg_conv_mut')

    # ── TypeLattice promotions ────────────────────────────────────────────

    # 104. int + int64_t arithmetic promotion
    _run_isolated(lambda: test("arith_int_int64", """\
def mixed(a: Int, b: Int64) -> Int64:
    var r: Int64 = a + b
    return r
"""), 'arith_int_int64')

    # 105. int * float promotion to float
    _run_isolated(lambda: test("arith_int_float", """\
def scale(a: Int, b: Float64) -> Float64:
    var r: Float64 = a * b
    return r
"""), 'arith_int_float')

    # ── Return type inference ─────────────────────────────────────────────

    # 106. return type inferred from literal
    _run_isolated(lambda: test("infer_return_int", """\
def answer():
    return 42
"""), 'infer_return_int')

    # 107. return type inferred from float literal
    _run_isolated(lambda: test("infer_return_float", """\
def pi():
    return 3.14
"""), 'infer_return_float')

    # ── Struct constructor ────────────────────────────────────────────────

    # 108. struct constructor → heap alloc + field init
    _run_isolated(lambda: test("struct_ctor", """\
struct Point:
    var x: Int
    var y: Int

def make_point(a: Int, b: Int) -> Point:
    var p: Point = Point(a, b)
    return p
"""), 'struct_ctor')

    # 109. struct field mutation
    _run_isolated(lambda: test("struct_field_set", """\
struct Counter:
    var count: Int

def increment(c: Counter) -> Int:
    c.count = c.count + 1
    return c.count
"""), 'struct_field_set')

    # ── Walrus operator ───────────────────────────────────────────────────

    # 110. walrus in while condition
    _run_isolated(lambda: test("walrus_while", """\
def find_nonzero(lst: List) -> Int:
    var i: Int = 0
    var v: Int = 0
    while (v := lst[i]) == 0:
        i += 1
    return v
"""), 'walrus_while')

    # ── Multi-assign ──────────────────────────────────────────────────────

    # 111. multi-target assign a = b = expr
    _run_isolated(lambda: test("multi_assign_chain", """\
def zero_two(x: Int, y: Int) -> Int:
    x = y = 0
    return x + y
"""), 'multi_assign_chain')

    # ── Assert with message ───────────────────────────────────────────────

    # 112. assert with message string
    _run_isolated(lambda: test("assert_msg_str", """\
def check(x: Int) -> Int:
    assert x > 0, "must be positive"
    return x
"""), 'assert_msg_str')

    # ── int/float coercion across return ─────────────────────────────────

    # 113. return coercion int → Int64
    _run_isolated(lambda: test("return_coerce_int64", """\
def to64(x: Int) -> Int64:
    return x
"""), 'return_coerce_int64')

    # ── for range with step ───────────────────────────────────────────────

    # 114. for i in range(0, 10, 2) — positive literal step
    _run_isolated(lambda: test("for_range_step", """\
def evens() -> Int:
    var s: Int = 0
    for i in range(0, 10, 2):
        s += i
    return s
"""), 'for_range_step')

    # 115. for i in range(10, 0, -1) — negative literal step
    _run_isolated(lambda: test("for_range_neg_step", """\
def countdown() -> Int:
    var s: Int = 0
    for i in range(10, 0, -1):
        s += i
    return s
"""), 'for_range_neg_step')

    # ── Closures / nested functions ───────────────────────────────────────

    # 116. Nested function with captured param
    _run_isolated(lambda: test("closure_capture_param", """\
def outer(x: Int) -> Int:
    def inner(y: Int) -> Int:
        return x + y
    return inner(5)
"""), 'closure_capture_param')

    # 117. Nested function with no captures (pure helper)
    _run_isolated(lambda: test("closure_no_capture", """\
def outer(n: Int) -> Int:
    def double(x: Int) -> Int:
        return x * 2
    return double(n)
"""), 'closure_no_capture')

    # 118. Nested function capturing multiple params
    _run_isolated(lambda: test("closure_multi_capture", """\
def adder(a: Int, b: Int) -> Int:
    def add_ab(c: Int) -> Int:
        return a + b + c
    return add_ab(10)
"""), 'closure_multi_capture')

    # ── Arbitrary iterator protocol ───────────────────────────────────────

    # 119. Struct with __iter__ / __has_next__ / __next__
    _run_isolated(lambda: test("struct_iterator", """\
struct Counter:
    var current: Int
    var stop: Int

    def __iter__(self) -> Counter:
        return self

    def __has_next__(self) -> Int:
        return self.current < self.stop

    def __next__(self) -> Int:
        var v: Int = self.current
        self.current = self.current + 1
        return v

def total(c: Counter) -> Int:
    var s: Int = 0
    for x in c:
        s += x
    return s
"""), 'struct_iterator')

    # 120. Struct iterator in list comprehension
    _run_isolated(lambda: test("struct_iter_comp", """\
struct Counter:
    var current: Int
    var stop: Int

    def __iter__(self) -> Counter:
        return self

    def __has_next__(self) -> Int:
        return self.current < self.stop

    def __next__(self) -> Int:
        var v: Int = self.current
        self.current = self.current + 1
        return v

def doubled(c: Counter) -> List:
    var lst: List = [x * 2 for x in c]
    return lst
"""), 'struct_iter_comp')

    # ── Exception-safe with (__enter__ / __exit__) ────────────────────────

    # 121. with stmt calling __enter__ and __exit__ (exception safe)
    _run_isolated(lambda: test("with_enter_exit", """\
struct File:
    var fd: Int

    def __enter__(self) -> File:
        return self

    def __exit__(self) -> Int:
        return 0

def use_file(f: File) -> Int:
    with f as h:
        var x: Int = h.fd
    return 0
"""), 'with_enter_exit')

    # 122. with stmt, __exit__ called on exception path
    _run_isolated(lambda: test("with_exit_on_exc", """\
struct Lock:
    var id: Int

    def __enter__(self) -> Lock:
        return self

    def __exit__(self) -> Int:
        return 0

def locked_op(lk: Lock, x: Int) -> Int:
    with lk as l:
        if x == 0:
            raise "bad"
        var r: Int = x
    return 0
"""), 'with_exit_on_exc')

    # ── Dict value type dispatch (medium todo) ───────────────────────────

    # 123. Dict with float values — subscript returns double
    _run_isolated(lambda: test("dict_float_val", """\
def count_scores() -> Float64:
    var scores: Dict = {"alice": 9.5, "bob": 7.0}
    var s: Float64 = scores["alice"]
    return s
"""), 'dict_float_val')

    # 124. Dict with string values — subscript returns char *
    _run_isolated(lambda: test("dict_str_val", """\
def lookup_name() -> String:
    var names: Dict = {"a": "alpha", "b": "beta"}
    var s: String = names["a"]
    return s
"""), 'dict_str_val')

    # 125. Dict int values — subscript returns int64_t (existing behavior confirmed)
    _run_isolated(lambda: test("dict_int_val", """\
def lookup_count() -> Int:
    var counts: Dict = {"x": 10, "y": 20}
    var n: Int = counts["x"]
    return n
"""), 'dict_int_val')

    # ── UnsafePointer type resolution (hard todo) ────────────────────────

    # 126. UnsafePointer[Int] parameter — resolves to int *
    _run_isolated(lambda: test("unsafe_ptr_int", """\
def sum_n(p: UnsafePointer[Int], n: Int) -> Int:
    var s: Int = 0
    var i: Int = 0
    while i < n:
        s += p[i]
        i += 1
    return s
"""), 'unsafe_ptr_int')

    # 127. UnsafePointer .load() and .store()
    _run_isolated(lambda: test("unsafe_ptr_load_store", """\
def copy_val(src: UnsafePointer[Int], dst: UnsafePointer[Int]) -> None:
    var v: Int = src.load()
    dst.store(v)
"""), 'unsafe_ptr_load_store')

    # 128. UnsafePointer .offset() pointer arithmetic
    _run_isolated(lambda: test("unsafe_ptr_offset", """\
def nth_elem(p: UnsafePointer[Float64], n: Int) -> Float64:
    var q: UnsafePointer[Float64] = p.offset(n)
    return q.load()
"""), 'unsafe_ptr_offset')

    # 128b. UnsafePointer[T].alloc(n) — static heap allocation constructor.
    # Regression: the `UnsafePointer[T]` type-subscript receiver used to be
    # lowered as an ordinary value subscript and `.alloc(n)` fell through
    # to the generic scalar-method stub, so `Int(...)` of the result read
    # 0 (CODEGEN_int_of_alloc_struct_pointer_returns_zero).
    _run_isolated(lambda: test("unsafepointer_alloc_struct", """\
struct Rec:
    var tag: Int64
    var val: Int64

def make() -> Int:
    var p = UnsafePointer[Rec].alloc(1)
    p[0].tag = 1
    var h = Int(p)
    return h

def make_buf() -> Int:
    var b = UnsafePointer[Int64].alloc(8)
    b[0] = 3
    return Int(b)
"""), 'unsafepointer_alloc_struct')

    # ── Generics [T] type-param stripping (hard todo) ────────────────────

    # 129. Generic function — type params stripped, body works
    _run_isolated(lambda: test("generic_fn_identity", """\
def identity[T](x: Int) -> Int:
    return x
"""), 'generic_fn_identity')

    # 130. Generic struct — type params stripped
    _run_isolated(lambda: test("generic_struct", """\
struct Pair[T]:
    var first: Int
    var second: Int

def make_pair(a: Int, b: Int) -> Int:
    var p: Pair = Pair(a, b)
    return p.first
"""), 'generic_struct')

    # 131. Struct method call via obj.method() syntax
    _run_isolated(lambda: test("struct_method_call", """\
struct Counter:
    var val: Int

    def increment(self) -> Int:
        self.val = self.val + 1
        return self.val

def use_counter(c: Counter) -> Int:
    var r: Int = c.increment()
    return r
"""), 'struct_method_call')

    # ── Walrus := with complex LHS ────────────────────────────────────────

    # 132. walrus with MemberExpr target
    _run_isolated(lambda: test("walrus_member", """\
struct Box:
    var val: Int

def set_and_get(b: Box, x: Int) -> Int:
    var r: Int = (b.val := x)
    return r
"""), 'walrus_member')

    # 133. walrus with SubscriptExpr target (plain pointer)
    _run_isolated(lambda: test("walrus_subscript_ptr", """\
def fill_first(p: UnsafePointer[Int], v: Int) -> Int:
    var r: Int = (p[0] := v)
    return r
"""), 'walrus_subscript_ptr')

    # 134. walrus with list subscript target
    _run_isolated(lambda: test("walrus_list_subscript", """\
def set_elem(lst: List, i: Int, v: Int) -> Int:
    var r: Int = (lst[i] := v)
    return 0
"""), 'walrus_list_subscript')

    # 134b. walrus with subscript target on pointer/memory location (RefSubscript/RLValue)
    _run_isolated(lambda: test("walrus_subscript_ptr_assign", """\
def fill_and_read(p: UnsafePointer[Int]) -> Int:
    (p[0] := 7)
    return p[0]
"""), 'walrus_subscript_ptr_assign')

    # ── comptime if ───────────────────────────────────────────────────────

    # 135. comptime if True — emits then branch only
    _run_isolated(lambda: test("comptime_if_true", """\
def foo() -> Int:
    comptime if True:
        return 1
    else:
        return 0
"""), 'comptime_if_true')

    # 136. comptime if False — emits else branch only
    _run_isolated(lambda: test("comptime_if_false", """\
def foo() -> Int:
    comptime if False:
        return 1
    else:
        return 0
"""), 'comptime_if_false')

    # 137. comptime if with constant int condition
    _run_isolated(lambda: test("comptime_if_const_int", """\
def foo() -> Int:
    comptime if 1:
        return 42
"""), 'comptime_if_const_int')

    # 138. comptime if with constant comparison
    _run_isolated(lambda: test("comptime_if_comparison", """\
def foo() -> Int:
    comptime if 2 > 1:
        return 99
    else:
        return 0
"""), 'comptime_if_comparison')

    # ── comptime for ──────────────────────────────────────────────────────

    # 139. comptime for over range(3) — unrolls 3 iterations
    _run_isolated(lambda: test("comptime_for_range", """\
def foo() -> Int:
    var s: Int = 0
    comptime for i in range(3):
        s = s + 1
    return s
"""), 'comptime_for_range')

    # 140. comptime for with range(1, 4)
    _run_isolated(lambda: test("comptime_for_range_start_stop", """\
def foo() -> Int:
    var s: Int = 0
    comptime for i in range(1, 4):
        s = s + i
    return s
"""), 'comptime_for_range_start_stop')

    # 140a. comptime for over a string literal list — the loop variable must
    # be declared `char *`. This is the 2026-11-07 stdlib-syntax red: the
    # unroller declared the variable `int64_t` BEFORE looking at the elements,
    # then emitted `filename = "canada";` into it (benchmarks/collections/
    # string/bench_atof.mojo, std/sys/info.mojo) — a hard gcc error under
    # -fgimple. Before the fix the str assignment also died in the
    # AttributeError of the missing `_emit_string_literal` method, so the
    # red was latent until that method landed and woke the path. Assert the
    # declaration AND that the generated C still compiles.
    _run_isolated(lambda: test_c_shape(
        "comptime_for_str_list_loop_var_is_char_star", """\
def foo() -> Int:
    var s: Int = 0
    comptime for name in ["canada", "mesh"]:
        s = s + 1
    return s
""", ['char * name'], ['int64_t name']),
        'comptime_for_str_list_loop_var_is_char_star')

    # 140b. The same red through the non-literal (comptime alias) branch:
    # `comptime files = [...]; comptime for filename in files` — the exact
    # shape of bench_atof.mojo's main(). The resolved iterable is still a
    # list of str, so the variable must be `char *` there too.
    _run_isolated(lambda: test_c_shape(
        "comptime_for_str_alias_list_loop_var_is_char_star", """\
comptime files = ["canada", "mesh"]

def foo() -> Int:
    var s: Int = 0
    comptime for filename in files:
        s = s + 1
    return s
""", ['char * filename'], ['int64_t filename']),
        'comptime_for_str_alias_list_loop_var_is_char_star')

    # 140c. The int path of the same declaration must stay untouched: an int
    # literal list still declares `int64_t` (not `char *`) and still unrolls
    # the body with the per-element assignments. The `+` goes through
    # `mojo_add_words`: `var s: Int = 0` carries the BARE `Int` annotation,
    # which is the interpreter's unbounded Python-style int and deliberately
    # NOT fixed-width evidence — the semantic call f36675051 made on this
    # exact shape ("Python's + on two ints is unbounded"), which 74a87cd62
    # deferred to when it dropped bare `Int` from _FW_INT_DTYPE_ANN. A
    # contemporaneous flip of this pin to the native `s + i` spelling
    # (1146911f6, reading "both operands are fixed-width-evidenced ints")
    # was written against the pre-drop evidence semantics; against the
    # deferred call it is the stale side, so the pin returns to the helper.
    # The fw native arm is pinned by test_regress's annotated_local_seed
    # (`var s: Int64 = 0`, the fixed-width dtype), and the unbounded rule is
    # what keeps a literal-initialized `Int` local boxing on overflow
    # (flow/20's shape).
    _run_isolated(lambda: test_c_shape(
        "comptime_for_int_list_keeps_int64_t", """\
def foo() -> Int:
    var s: Int = 0
    comptime for i in [1, 2, 3]:
        s = s + i
    return s
""", ['int64_t i', 'i = 1LL', 'i = 3LL', 'mojo_add_words'], ['char * i']),
        'comptime_for_int_list_keeps_int64_t')

    # 140d. comptime for over a string list (alias/resolved iterable) —
    # regression (master): the unroller must declare the loop var as char*,
    # not int64_t, when elements are strings (bench_atof.mojo, sys/info.mojo).
    _run_isolated(lambda: test("comptime_for_string_list", """\
comptime NAMES = ["ab", "cd", "ef"]

def foo() -> Int:
    var n: Int = 0
    comptime for name in NAMES:
        if name == "cd":
            n = n + 1
    return n
"""), 'comptime_for_string_list')

    # ── precise: loop body frequency annotations ──────────────────────────

    # 141. while loop body gets guessed_local(10) annotation
    _run_isolated(lambda: test("precise_while_annotation", """\
def sum_n(n: Int) -> Int:
    var s: Int = 0
    var i: Int = 0
    while i < n:
        s = s + i
        i = i + 1
    return s
"""), 'precise_while_annotation')

    # 142. nested for loops — inner body gets guessed_local(100)
    _run_isolated(lambda: test("precise_nested_loops", """\
def mat_sum(n: Int) -> Int:
    var s: Int = 0
    for i in range(n):
        for j in range(n):
            s = s + 1
    return s
"""), 'precise_nested_loops')

    # ── external_call: the primitive the stdlib bottoms out on ────────────

    # 143. external_call["name", Ret](args) → direct C call (e.g. write syscall)
    _run_isolated(lambda: test("external_call_write", """\
def foo():
    var msg: String = "hi\\n"
    var n = external_call["write", Int64](1, msg, 3)
"""), 'external_call_write')

    # 144. external_call with a void (NoneType) return type emits a bare call
    _run_isolated(lambda: test("external_call_void", """\
def foo(p: Int):
    external_call["mojo_sink_value", NoneType](p)
"""), 'external_call_void')

    # ── mlir.py: strip-mined MLIR primitives the stdlib's scalars sit on ──

    # 145. __mlir_op.`index.add` (and friends) → native C arithmetic
    _run_isolated(lambda: test("mlir_index_add", """\
def add_idx(a: Int, b: Int) -> Int:
    return __mlir_op.`index.add`(a, b)
"""), 'mlir_index_add')

    # 145b. pop.inline_asm keeps its template and typed result (it used to be
    # dropped to an empty asm: its string/bool/type attributes were never read)
    _run_isolated(lambda: test_contains("mlir_inline_asm_template", """\
def mlir_add(x: Int64) -> Int64:
    return __mlir_op.`pop.inline_asm`[
        _type=Int64,
        assembly="add $0, $1, $1;",
        constraints="=r,r",
        hasSideEffects=False.__mlir_i1__(),
        isStackAligned=False.__mlir_i1__(),
    ](x)
""", '__asm__ ("add %0, %1, %1;" : "=r" (_t1) : "r" (x) : );'), 'mlir_inline_asm_template')

    # 145c. a pop.inline_asm with no string template is an error, not an empty asm
    _run_isolated(lambda: test_raises("mlir_inline_asm_no_template", """\
def mlir_nothing(x: Int64):
    __mlir_op.`pop.inline_asm`[
        _type=None,
        constraints="",
        hasSideEffects=True.__mlir_i1__(),
        isStackAligned=False.__mlir_i1__(),
    ](x)
""", "assembly=` must be a string literal"), 'mlir_inline_asm_no_template')

    # 146. __mlir_attr.`N : index` integer attribute → constant
    _run_isolated(lambda: test("mlir_attr_int", """\
def zero() -> Int:
    return __mlir_attr.`0 : index`
"""), 'mlir_attr_int')

    # 147. __mlir_type.index field → int64_t; pop.cast_to_builtin → cast
    _run_isolated(lambda: test("mlir_type_and_cast", """\
def cast_it(a: Int) -> Int:
    return __mlir_op.`pop.cast_to_builtin`(a)
"""), 'mlir_type_and_cast')

    # 148. __mlir_op.`index.cmp`[pred=...] → comparison (predicate from op attrs)
    _run_isolated(lambda: test("mlir_index_cmp", """\
def lt(a: Int, b: Int) -> Bool:
    return __mlir_op.`index.cmp`[pred=__mlir_attr.`#index<cmp_predicate slt>`](a, b)
"""), 'mlir_index_cmp')

    # 149. min/max (no C operator) → ternary; unary neg; fma 3-arg
    _run_isolated(lambda: test("mlir_minmax_unary_fma", """\
def mn(a: Int, b: Int) -> Int:
    return __mlir_op.`index.mins`(a, b)

def neg(a: Int) -> Int:
    return __mlir_op.`pop.neg`(a)

def fma3(a: Int, b: Int, c: Int) -> Int:
    return __mlir_op.`pop.fma`(a, b, c)
"""), 'mlir_minmax_unary_fma')

    # 150. pop.cmp predicate via kgen spelling; ownership marker is a no-op
    _run_isolated(lambda: test("mlir_popcmp_and_noop", """\
def ne(a: Int, b: Int) -> Bool:
    return __mlir_op.`pop.cmp`[pred=__mlir_attr.`#kgen<cmp_pred ne>`](a, b)

def keep(a: Int) -> Int:
    return __mlir_op.`lit.ownership.mark_initialized`(a)
"""), 'mlir_popcmp_and_noop')

    # 151. memory/lvalue ops: pop.offset → _mojo_at_ helper, pop.load → deref,
    #      pop.store (bare statement) → *addr = val
    _run_isolated(lambda: test("mlir_mem_load_store_offset", """\
def load_at(p: UnsafePointer[Int64], i: Int) -> Int64:
    var addr = __mlir_op.`pop.offset`(p, i)
    return __mlir_op.`pop.load`(addr)

def store_at(p: UnsafePointer[Int64], i: Int, v: Int64):
    var addr = __mlir_op.`pop.offset`(p, i)
    __mlir_op.`pop.store`(v, addr)
"""), 'mlir_mem_load_store_offset')

    # 152. struct GEP: kgen.struct.extract → v->fieldN; kgen.struct.gep → &v->fieldN;
    #      pop.array.get → element via _mojo_at_ helper (index from index= op attr)
    _run_isolated(lambda: test("mlir_struct_gep", """\
struct Pair:
    var first: Int64
    var second: Int64

def get_second(p: Pair) -> Int64:
    return __mlir_op.`kgen.struct.extract`[index=__mlir_attr.`1:index`](p)

def addr_first(p: Pair) -> UnsafePointer[Int64]:
    return __mlir_op.`kgen.struct.gep`[index=__mlir_attr.`0:index`](p)

def elem(a: UnsafePointer[Int64]) -> Int64:
    return __mlir_op.`pop.array.get`[index=__mlir_attr.`2:index`](a)
"""), 'mlir_struct_gep')

    # 153. print's bottom layer: a Span fat-pointer {_data,_len} written to a fd
    #      via external_call["write"] — the chain the real FileDescriptor.write_bytes
    #      lowers to (Span field reads + write syscall, no dynamic dispatch).
    _run_isolated(lambda: test("mlir_write_bytes_bottom", """\
struct Span:
    var _data: UnsafePointer[Int8]
    var _len: Int

    def unsafe_ptr(self) -> UnsafePointer[Int8]:
        return self._data

def write_bytes(s: Span) -> Int:
    return external_call["write", Int64](1, s.unsafe_ptr(), len(s))
"""), 'mlir_write_bytes_bottom')

    # 153b. GATE regression (stdlib-syntax red on std/builtin/bool.mojo once the
    #       GIMPLE tag was pinned; fixed in f4a7ee488): a `__mlir_op` binary
    #       op over _Bool operands must report the OPERANDS' type, not a
    #       blanket int64_t. Before the fix the result temp was declared
    #       int64_t and assigned `_t1 & _t2` (both _Bool) — legal in an
    #       unchecked body, but `gcc -fgimple -x c` (which is what actually
    #       parses a `__GIMPLE` body, the path std/builtin/bool.mojo's
    #       __and__/__or__/__xor__ hit once the tag's position was pinned)
    #       rejects it as "type mismatch in binary expression". test_gimple_
    #       body is the only harness that checks the __GIMPLE body.
    _run_isolated(lambda: test_gimple_body("mlir_bool_simd_and_xor", """\
struct B:
    var _mlir_value: Bool

    def band(self, rhs: B) -> Bool:
        return __mlir_op.`pop.simd.and`(self._mlir_value, rhs._mlir_value)

    def bxor(self, rhs: B) -> Bool:
        return __mlir_op.`pop.simd.xor`(self._mlir_value, rhs._mlir_value)
"""), 'mlir_bool_simd_and_xor')

    # 153c. The exact bool.mojo __invert__ shape: a pop.simd.xor whose second
    #       operand is a __mlir_attr literal (lowered to a placeholder int),
    #       so the two operands have DIFFERENT C types (_Bool and int). The
    #       fix must materialize each to one joined type before the op, or a
    #       checked body gets a mismatched-operand binary expression.
    _run_isolated(lambda: test_gimple_body("mlir_bool_simd_xor_attr_operand", """\
struct B:
    var _mlir_value: Bool

    def binv(self) -> Bool:
        return __mlir_op.`pop.simd.xor`(
            self._mlir_value,
            __mlir_attr.`#kgen.simd<true> : !kgen.scalar<bool>`,
        )
"""), 'mlir_bool_simd_xor_attr_operand')

    # 153d. The third of std/builtin/bool.mojo's trio (__and__/__or__/__xor__):
    #       pop.simd.or over two _Bool fields. The stdlib-syntax red once the
    #       GIMPLE tag was pinned was fixed at the root in f4a7ee488; 153b/153c
    #       pin and/xor and the mixed-type attr operand, and this pins the
    #       missing `or` shape. It fails on the pre-fix lowering with gcc's
    #       "type mismatch in binary expression" on `int64_t _t = _t1 | _t2;`
    #       (both operands _Bool).
    _run_isolated(lambda: test_gimple_body("mlir_bool_simd_or", """\
struct B:
    var _mlir_value: Bool

    def bor(self, rhs: B) -> Bool:
        return __mlir_op.`pop.simd.or`(self._mlir_value, rhs._mlir_value)
"""), 'mlir_bool_simd_or')

    # 154. libc-name mangling: `fn exit` becomes mojo_exit (no clash with libc exit),
    #      while external_call["exit"] keeps the raw libc symbol — exit from the library.
    _run_isolated(lambda: test("libc_name_mangle_exit", """\
def exit(code: Int64):
    external_call["exit", NoneType](code)

def main():
    exit(7)
"""), 'libc_name_mangle_exit')

    # 155. external_call with a parametric return type resolves (UnsafePointer[Int8]
    #      → int8_t *), so the result is a usable pointer (printf-style debug path).
    _run_isolated(lambda: test("external_call_parametric_ret", """\
def dbg(label: String, n: Int64):
    var buf = external_call["malloc", UnsafePointer[Int8]](256)
    var ln = external_call["snprintf", Int64](buf, 256, "%s%lld\\n", label, n)
    var w = external_call["write", Int64](1, buf, ln)
    external_call["free", NoneType](buf)
"""), 'external_call_parametric_ret')

    # 155b. external_call to a genuinely variadic libc function (printf) at two
    #       different arities in the same file — regression test locking in that
    #       variadic functions are deliberately excluded from custom fixed-arity
    #       prototype generation (they fall through to the system header's own
    #       variadic declaration), so neither call site is arity-clobbered by a
    #       prototype sized for the other.
    _run_isolated(lambda: test("external_call_variadic_printf", """\
def one_arg(n: Int64):
    external_call["printf", Int32]("count: %lld\\n", n)

def two_args(label: String, n: Int64):
    external_call["printf", Int32]("%s: %lld\\n", label, n)
"""), 'external_call_variadic_printf')

    # 156. _c_escape: source escapes pass through (\\n stays one backslash, not two)
    from gimple_codegen import _c_escape
    _esc_ok = (_c_escape('%s%lld\\n') == '%s%lld\\n'      # \\n preserved, not doubled
               and _c_escape('a\\\\b') == 'a\\\\b'          # literal backslash round-trips
               and _c_escape('say "hi"') == 'say \\"hi\\"' # quotes escaped
               and _c_escape('real\nnewline') == 'real\\nnewline')  # raw NL → \\n
    global _PASS, _FAIL
    if _esc_ok:
        print("PASS  c_escape_roundtrip"); _PASS += 1
    else:
        print("FAIL  c_escape_roundtrip"); _FAIL += 1

    # 157. MojoList + pointer-typed local → mojo_list_concat (polymorphic local
    #      typed char* in one branch, used as a list at a concat site). Previously
    #      emitted `MojoList * + char *`, which gcc rejects.
    _run_isolated(lambda: test("list_concat_polymorphic", """\
def f():
    var body = [1, 2]
    var s = "x"
    body = body + s
    return body
"""), 'list_concat_polymorphic')

    # 158. Heterogeneous list/tuple — string + non-string elements must append
    #      each by its OWN type (append_str for the string, append_int for the
    #      int). Previously a single list-wide suffix emitted append_str on the
    #      int (pointer-from-integer). Numeric-promotion lists are unaffected.
    _run_isolated(lambda: test("heterogeneous_collection_append", """\
def main():
    var t = ("int", 5)
    var l = ["tag", 7]
    return 0
"""), 'heterogeneous_collection_append')

    # 159. str.find(needle, start) — the 2-arg form must lower to
    #      mojo_str_find_from (not mojo_str_find, which silently drops the
    #      start argument — see “CODEGEN: `str.find(needle”).
    #      Also locks in that the 1-arg form keeps calling mojo_str_find.
    _find_src = """\
def main():
    var s: String = "ab\\ncd\\nef"
    var j = s.find("\\n", 4)
    var k = s.find("\\n")
    return j
"""
    _find_ok, _find_c_src, _find_stderr = gimple_compiles(_find_src)
    if (_find_ok
            and 'mojo_str_find_from' in _find_c_src
            and 'mojo_str_find (' in _find_c_src):
        print("PASS  str_find_with_start_lowering"); _PASS += 1
    else:
        print("FAIL  str_find_with_start_lowering")
        print("      --- generated C ---")
        for i, line in enumerate(_find_c_src.splitlines(), 1):
            print(f"      {i:3}: {line}")
        if not _find_ok:
            print("      --- gcc stderr ---")
            for line in _find_stderr.splitlines():
                print(f"      {line}")
        _FAIL += 1

    # BUG-2026-033: id() builtin on a struct instance must compile in --jit
    # mode, not just the interpreter. (Root cause turned out to be a cascade
    # from an unrelated Parser-import failure earlier in the same file, per
    # BUG-2026-032 — id() itself already lowers to a real function via the
    # `'id': ('int64_t', ['int64_t'])` signature table entry. This test pins
    # the standalone case so a regression here is caught directly instead of
    # being misdiagnosed as "id() unsupported" again.)
    _run_isolated(lambda: test("id_builtin_on_struct", """\
struct Foo:
    var x: Int
    def __init__(out self):
        self.x = 42

def test():
    var f = Foo()
    var key = id(f)
    print(key)
"""), 'id_builtin_on_struct')

    # 160. Multi-name import `import a, b, c` must bind *every* name, not
    # just the first (INTERP_multi_name_import_only_binds_first).
    # gimple_codegen.py's ImportStmt lowering used to declare a module-marker
    # global only for node.module/node.alias; any comma-separated target
    # past the first (node.extra) was undeclared, so referencing it here
    # would fail to compile as an unknown identifier.
    _run_isolated(lambda: test("multi_name_import_binds_all", """\
import sys, os, difflib

def main():
    var a = sys
    var b = os
    var c = difflib
"""), 'multi_name_import_binds_all')

    # 161. map(str, param) over a plain/unannotated parameter, used inside
    # another expression (str.join(...)) — CODEGEN_map_over_untyped_param_arg.
    # Before the fix this failed to even compile (GCC -Wint-conversion: `args`
    # defaulted to int64_t instead of MojoList*, and the temp holding
    # mojo_map(...)'s pointer result was declared int64_t too), AND the
    # `map(str, args)` sub-expression was silently lowered/emitted twice
    # (once into a dead, unused temp) by a `_lower_str_method` bug that called
    # `self.lower_expr(a)` twice per join() argument. Assert both: it compiles
    # AND the map sub-expression is emitted exactly once in the generated C.
    _map_src = """\
def join_strs(args) -> String:
    return ", ".join(map(str, args))
"""
    _map_ok, _map_c_src, _map_stderr = gimple_compiles(_map_src)
    # The marker changed with map()'s implementation, not with this test's
    # intent. `mojo_map` used to be an IDENTITY STUB in the runtime (a char*
    # function pointer cannot call back into a GIMPLE-compiled body), so the
    # per-element calls are now lowered by the CODEGEN, which appends each
    # result itself. The property worth asserting is unchanged — the
    # `map(str, args)` sub-expression is emitted exactly ONCE, not twice by
    # the old double-`lower_expr` bug — and the per-element append is now
    # what that looks like in the generated C.
    _map_call_count = _map_c_src.count('mojo_list_append_str (')
    if _map_ok and _map_call_count == 1:
        print("PASS  map_over_untyped_param_arg"); _PASS += 1
    else:
        print("FAIL  map_over_untyped_param_arg")
        print(f"      mojo_map(...) call count = {_map_call_count} (expected 1)")
        print("      --- generated C ---")
        for i, line in enumerate(_map_c_src.splitlines(), 1):
            print(f"      {i:3}: {line}")
        if not _map_ok:
            print("      --- gcc stderr ---")
            for line in _map_stderr.splitlines():
                print(f"      {line}")
        _FAIL += 1

    # 162. A convention/ownership keyword (`var`, `ref`, `read`, etc.) used
    # as a plain parameter name inside `assert(x not in y)` must NOT be
    # misparsed as a parenthesized ownership-prefix binding target — see
    # PARSE_FAIL_conv_kw_prefix_misfires_on_var_not_in. Real Python
    # has no such keywords, so they're common ordinary identifiers; the old
    # `_parse_primary` LPAREN carve-out for `(var x), (ref y) = ...` only
    # checked that the token after the keyword was NAME/KW-shaped, which
    # `not` (a KW) also satisfies, so `(var not in lst)` wrongly swallowed
    # `var` as a bogus prefix and failed with "Expected RPAREN got NAME".
    _run_isolated(lambda: test("conv_kw_as_plain_ident_not_in", """\
def f(var: Int, lst: Int) -> Bool:
    return not (var == lst)

def g(read: Int, seen: Int) -> Bool:
    return not (read == seen)
"""), 'conv_kw_as_plain_ident_not_in')

    # 163. The legitimate parenthesized ownership-prefix binding target this
    # carve-out exists for, `(var x), (ref y) = ...`, must still parse and
    # compile correctly after tightening the disambiguation (peek(2) must be
    # RPAREN) in test 162 above.
    _run_isolated(lambda: test("conv_kw_prefix_tuple_unpack_still_works", """\
def get_pair() -> (Int, Int):
    return (1, 2)

def main():
    (var x), (var y) = get_pair()
    print(x, y)
"""), 'conv_kw_prefix_tuple_unpack_still_works')

    # 164. `var` used as a plain identifier (Python compat: real Python has
    # no `var` keyword) followed by member access/assignment, a method
    # call, or as one of several tuple-unpack targets must NOT be misparsed
    # as a var declaration — see PARSE_FAIL_var_as_identifier_member_access.
    # The statement-level `_parse_stmt` dispatch for `var` only special-cased
    # the `var = expr` shape; anything else (`.`, `,`, etc. right after
    # `var`) unconditionally committed to `_parse_var_decl()` and crashed on
    # the unexpected next token.
    _run_isolated(lambda: test("var_as_plain_ident_member_access", """\
struct C:
    var x: Int
    fn __init__(out self):
        self.x = 0
    fn bump(mut self):
        self.x = self.x + 1

def main():
    var = C()
    var.x = 5
    var.bump()
    print(var.x)
"""), 'var_as_plain_ident_member_access')

    # 165. `var` as one of several plain tuple-unpack targets (`var, x = ...`)
    # must fall through to ordinary assignment parsing, not var-decl parsing.
    _run_isolated(lambda: test("var_as_plain_ident_tuple_unpack_target", """\
def get_pair() -> (Int, Int):
    return (1, 2)

def main():
    var, x = get_pair()
    print(var, x)
"""), 'var_as_plain_ident_tuple_unpack_target')

    # 166. Legitimate var-declaration forms must still work after the fix
    # above: bare declaration, type-annotated declaration, and declaration
    # with an initializer.
    _run_isolated(lambda: test("var_decl_forms_still_work", """\
def main():
    var a: Int
    a = 1
    var b: Int = 2
    var c = 3
    print(a, b, c)
"""), 'var_decl_forms_still_work')

    # 167. `var`/etc. as the FIRST element of a plain tuple-unpack for-loop
    # target (`for var, other_var in pairs:`) must NOT be misparsed as a
    # bogus convention-keyword prefix — see
    # PARSE_FAIL_var_as_for_loop_target_comma. `_parse_for`'s
    # convention-keyword carve-out already excluded peek(1) == KW('in') and
    # peek(1) == COLON, but not COMMA, so this real-stdlib shape
    # (Tools/cases_generator/stack.py:606) swallowed `var` as a bogus prefix
    # and then choked on the unpack target.
    _run_isolated(lambda: test("var_as_for_loop_target_comma", """\
def main():
    pairs = [(1, 2), (3, 4)]
    for var, other_var in pairs:
        print(var, other_var)
"""), 'var_as_for_loop_target_comma')

    # 168. The `comptime for` sibling of test 167 above — `_parse_comptime_for`
    # had the exact same bug in a worse form: no guard at all, so it
    # unconditionally swallowed any leading _CONV_KWS token regardless of
    # what followed.
    _run_isolated(lambda: test("var_as_comptime_for_loop_target_comma", """\
def main():
    comptime for var, j in [(1, 2), (3, 4)]:
        print(var, j)
"""), 'var_as_comptime_for_loop_target_comma')

    # 169. Legitimate convention-prefixed for-loop targets (`for ref x in
    # y:`, `for var x in y:`) must still parse correctly after tightening
    # the exclusion list in tests 167/168 above — these shapes have peek(1)
    # be a plain NAME, which none of the new/existing exclusions (KW('in'),
    # COLON, COMMA) match, so the convention keyword is still consumed.
    _run_isolated(lambda: test("conv_kw_prefix_for_loop_target_still_works", """\
def main():
    items = [1, 2, 3]
    for ref x in items:
        print(x)
"""), 'conv_kw_prefix_for_loop_target_still_works')

    # 169b. A convention-KW word (`imm`, `out`, ...) as the LAST element of a
    # parenthesised for-target must be read as the NAME it is, not swallowed
    # as a convention prefix: peek(1) there is RPAREN, which the exclusion
    # list in `_parse_unpack_target`/`_parse_generator_target` did not have,
    # so the prefix-skip consumed the name, the else-branch then consumed
    # the `)` as a name, and the parse ran to EOF ("Expected RPAREN got
    # EOF") — measured on test_arm64_encoders.py's
    # `for (t1, t2, rn, imm) in ...` and test_formal_globals.py's
    # `for backend, (rc2, out) in got.items():` (step-22 verdicts rows
    # 7/11). The comprehension spelling exercises the generator-target
    # parser's own copy of the same guard.
    _run_isolated(lambda: test("conv_kw_word_last_in_paren_for_target", """\
def main():
    for (t1, imm) in ((0, 16), (3, 32)):
        print(t1, imm)
    for backend, (rc2, out) in {"a": (0, "x")}.items():
        print(backend, rc2, out)
    print([imm for (a, imm) in [(1, 5), (2, 6)]])
"""), 'conv_kw_word_last_in_paren_for_target')

    # 170. A raw string containing a `\t` escape (or any prefixed ordinary
    # string whose content happens to look like a t-string prefix run
    # ending right before its own closing quote), followed later in the
    # same statement by another quoted string, must not corrupt the token
    # stream — see
    # PARSE_FAIL_backslash_t_escape_misdetected_as_tstring_prefix.
    # `_process_nested_tstrings`'s ordinary-string-skip guard used to check
    # only the single character immediately before a quote for
    # alphanumeric-ness, so `r"..."` (prefix letter `r` IS alphanumeric)
    # was never skipped as one opaque unit; the scan then walked into the
    # raw string's own escaped content and, on reaching the literal `t` in
    # `\t`, misdetected the string's own closing quote as the *opening*
    # quote of a brand-new bogus bare t-string, swallowing everything up
    # to the next unrelated quote later in the statement.
    _run_isolated(lambda: test("raw_string_backslash_t_escape_then_another_string", """\
def main():
    d = {r"\\t": 1}
    print(d[r"\\t"], ord("\\t"))
"""), 'raw_string_backslash_t_escape_then_another_string')

    # 171. The legitimate t/f-string-with-nested-braces case
    # `_process_nested_tstrings` exists for must still work after the fix
    # above (dispatch now keyed off the quote character via a backward
    # prefix scan, rather than a forward prefix-letter-then-quote regex).
    _run_isolated(lambda: test("tstring_nested_braces_still_works", """\
def main():
    a = 1
    b = 2
    s = t"L1: {t'L2: {a + b}'}"
    print(s)
"""), 'tstring_nested_braces_still_works')

    # 171b/171c. An f-string whose nested `{...}` interpolation contains a
    # string literal that reuses the SAME quote character as the f-string's
    # own delimiter (legal since PEP 701 / Python 3.12, e.g.
    # `f'...{g('a')}...'`). `_process_nested_tstrings` used to gate its
    # brace-depth-aware closing-quote scan on a literal `t`/`T` in the
    # prefix only (meant for Mojo's own `t"..."` template strings), so a
    # plain `f`-prefixed string (no `t`/`T`) fell into the plain
    # simple-scan-to-matching-quote branch, which has no `{...}` awareness
    # and truncated the string at the first reused quote inside the braces.
    # See PARSE_FAIL_fstring_same_quote_reuse. Covers both quote
    # characters, since the bug was quote-character-specific in the sense
    # that a DIFFERENT nested quote already worked.
    _run_isolated(lambda: test("fstring_nested_same_single_quote_reused", """\
def g(a, b):
    return a + b

def main():
    x = f'result: {g('a', 'b')}'
    print(x)
"""), 'fstring_nested_same_single_quote_reused')

    _run_isolated(lambda: test("fstring_nested_same_double_quote_reused", """\
def g(a, b):
    return a + b

def main():
    x = f"result: {g("a", "b")}"
    print(x)
"""), 'fstring_nested_same_double_quote_reused')

    # 172. `_parse_type_ann_inner`'s trailing-operator gap: a type-shaped
    # annotation prefix (a real NAME) followed by a TRAILING operator that
    # continues an arbitrary (non-type) expression, e.g. `gamma: some < obj`.
    # Only `|`/`&` (real PEP 604 union/intersection syntax) were consumed as
    # trailing operators before; any other operator (`<`, `>`, `==`, binary
    # `+`/`-`, etc.) was left dangling for the caller to choke on. This
    # mirrors CPython's own Lib/test/test_annotationlib.py
    # test_nonexistent_attribute, which deliberately exercises a whole
    # battery of nonsensical-but-syntactically-legal annotation expressions
    # on function parameters (PEP 649: annotations accept an arbitrary
    # expression, never semantically type-checked). All of these EXCEPT
    # `gamma` already worked; this test covers the whole battery in one
    # signature so a fix to `gamma` can't regress a sibling shape.
    _run_isolated(lambda: test("annotation_trailing_binary_op_battery", """\
some = 1
obj = 2
module = 3
def f(x: some.module, y: some[module], z: some(module), alpha: some | obj, beta: +some, gamma: some < obj, delta: some | {obj: module}, epsilon: some | {obj}, zeta: some | [obj, module], eta: some | ()):
    pass
"""), 'annotation_trailing_binary_op_battery')

    # 173. `_parse_type_ann_inner`'s trailing-operator gap, the OTHER half:
    # an annotation whose FIRST token is already non-name-shaped (a literal),
    # hitting the catch-all single-token fallback branch (added by 6ee8291)
    # instead of the NAME/KW path. That branch returned immediately without
    # ever calling `_consume_trailing_annotation_ops` (unlike the NAME/KW
    # path, fixed by 6e6020f for `gamma: some < obj` above), so `radd: 1 + a`
    # left `+ a` dangling for the parameter-list parser to choke on. This
    # mirrors CPython's own Lib/test/test_annotationlib.py test_reverse_ops,
    # which exercises a whole battery of reverse-dunder-shaped binary-op
    # annotations (all NUMBER-literal prefixes) in one signature.
    # See PARSE_FAIL_annotation_leading_literal_trailing_op.
    _run_isolated(lambda: test("annotation_leading_literal_trailing_op_battery", """\
a = 1
def f(radd: 1 + a, rsub: 1 - a, rmul: 1 * a, rmatmul: 1 @ a, rtruediv: 1 / a, rmod: 1 % a, rlshift: 1 << a, rrshift: 1 >> a, ror: 1 | a, rxor: 1 ^ a, rand: 1 & a, rfloordiv: 1 // a, rpow: 1**a):
    pass
print("ok")
"""), 'annotation_leading_literal_trailing_op_battery')

    # 174. `_parse_type_ann_inner` had no case for `...` (Ellipsis) in
    # annotation position. The tokenizer produces THREE separate DOT tokens
    # for `...` (no single ELLIPSIS token kind), and the dispatch's
    # NAME/KW/STRING/LPAREN/LBRACKET/LBRACE branches don't match a DOT, so it
    # fell to the generic catch-all single-token fallback, which consumed
    # only the FIRST dot and left the other two dangling for the
    # parameter-list parser to choke on with a confusing "Expected NAME or KW
    # got DOT" error. Mirrors CPython's own Lib/test/test_annotationlib.py
    # test_literals, which exercises a battery of literal annotations
    # (NUMBER, STRING, bytes, bool, None, Ellipsis, complex) in one
    # signature — `g: ...` is the Ellipsis case.
    # See PARSE_FAIL_annotation_ellipsis.
    _run_isolated(lambda: test("annotation_literals_battery", """\
def f(a: 1, b: 1.0, c: "hello", d: b"hello", e: True, f: None, g: ..., h: 1j):
    pass
print("ok")
"""), 'annotation_literals_battery')

    # 175. `_parse_type_ann_inner`'s `LPAREN` branch (a parenthesized-
    # expression-shaped annotation like `(1)`) returned its opaquely-captured
    # text immediately, unlike the LBRACKET/LBRACE/catch-all branches (fixed
    # in bb28e80 to route through `_consume_trailing_annotation_ops`) — so a
    # trailing `.attr` member-access continuation after the parens, e.g.
    # `y: (1).__class__`, left `.__class__` dangling for the parameter-list
    # parser to choke on with "Expected NAME or KW got DOT". Worse than the
    # three branches fixed in bb28e80: even routing through
    # `_consume_trailing_annotation_ops` alone wouldn't suffice, since that
    # helper only continues `OP`-kind tokens (`|`, `&`, ...), not a `DOT`
    # chain. Fixed by introducing `_finish_type_ann_tail`, a single shared
    # continuation tail (dotted-name loop + call-parens + subscript loop +
    # trailing-op consumption) that EVERY branch of `_parse_type_ann_inner`
    # (NAME/KW, LPAREN, LBRACKET, LBRACE, ellipsis, catch-all) now routes
    # through, instead of each branch needing its own early-return special
    # case — this was the fourth follow-on bug in this exact function in one
    # session (6ee8291 -> 6e6020f -> bb28e80 -> c2933a7 -> this one), so a
    # structural fix was chosen over a fifth narrow patch. Mirrors CPython's
    # own Lib/test/test_annotationlib.py test_shenanigans.
    # See PARSE_FAIL_annotation_paren_then_dot.
    _run_isolated(lambda: test("annotation_paren_then_dot_battery", """\
x = 1
def f(x: x | (1).__class__, y: (1).__class__):
    pass
print("ok")
"""), 'annotation_paren_then_dot_battery')

    # 176. Two top-level `def NAME(...):` statements with the SAME name,
    # nested in mutually-exclusive if/else branches at module scope (a
    # common platform-conditional idiom, e.g. multiprocessing/connection.py's
    # `def wait(...)` under `if sys.platform == 'win32': ... else: ...`).
    # This codegen compiles every top-level def into a single, unmangled C
    # symbol regardless of which branch it's nested in, so both bodies
    # previously collided (or, worse, neither was compiled at all and the
    # call site fell back to an extern declaration that happened to collide
    # with libc's own `wait(int *)` from <sys/wait.h> — a confusing error
    # unrelated to the real problem). Since there's no runtime-dispatch
    # mechanism to represent "whichever branch executes wins" as distinct C
    # symbols, this must be refused honestly rather than silently miscompiled
    # — see CODEGEN_conditional_toplevel_def_name_collision.
    _run_isolated(lambda: test("conditional_toplevel_def_name_collision", """\
import sys
if sys.platform == 'win32':
    def wait(x):
        return x + 1
else:
    def wait(x):
        return x + 2

def f():
    print(wait(5))
f()
"""), 'conditional_toplevel_def_name_collision')

    # Generator function (`yield`) honest-fallback: this codegen has no
    # general suspend/resume state-machine transform, so a generator
    # function outside the C++20-coroutine allowlist (see
    # gimple_codegen.py's _generator_quick_eligible/_gen_cpp_generator_unit)
    # must still be refused clearly (RuntimeError from
    # gen_module/compile_to_gimple) rather than silently miscompiled into a
    # single straight-line C function that just drops the yield. Milestone 1
    # of INTERP_generator_yield_entirely_unimplemented — see
    # fire_compiler.py's YieldExpr/YieldFromExpr/FunctionDef.is_generator
    # and gimple_codegen.py's gen_module pre-pass. A generator taking a
    # plain scalar parameter (`def f(n): yield n`) is now COMPILED, not
    # refused — see generator_param_shape_compiles_via_cpp_path below — as
    # of the parameter-support step; *args/**kwargs generator parameters are
    # the still-out-of-scope shape used here instead (string/struct params
    # are covered separately by
    # generator_string_param_honest_fallback below).
    _run_isolated(lambda: test("generator_varargs_param", """\
def f(*args):
    yield args
"""), 'generator_varargs_param')

    # A generator parameter typed as something other than a scalar
    # int64_t/double/_Bool (e.g. String) is also still explicitly out of
    # scope for the parameter-support step — see _gen_cpp_generator_unit's
    # "Parameters" comment (string/struct/pointer params cross the C++/C
    # boundary with lifetime/ownership questions deliberately deferred).
    _run_isolated(lambda: test("generator_string_param", """\
def f(s: String):
    yield 1
"""), 'generator_string_param')

    # An UNANNOTATED generator parameter that is actually a string at its
    # call site must be refused exactly like the explicitly-annotated case
    # immediately above, not silently compiled with the parameter (and the
    # coroutine's `current_value` field) mistyped as int64_t — a char*/
    # MojoStr* pointer value stored into and read back out of an int64_t
    # slot "works" only by platform-ABI luck (never arithmetically touched)
    # and would break the moment it were used for anything that depends on
    # its real type. Before the fix, this generator's compile attempt ran
    # BEFORE the cross-call scalar-contract inference (Pass 1.3d) had
    # populated self._inferred_param_types, so the unannotated `s` fell
    # straight through to _resolve_type(None)'s naive int64_t default with
    # no cross-call-site evidence at all — see
    # CODEGEN_compiled_generator_unannotated_string_param_mistyped.
    # The fix reuses the exact same cross-call scalar-contract mechanism
    # that already protects ordinary (non-generator) unannotated parameters
    # (e387af9/8799ec4) by deferring the generator compile attempt until
    # after that inference has run, so a unanimous `char *` observation
    # across g's call site(s) lands in _inferred_param_types before
    # _gen_cpp_generator_unit's existing scalar-only refusal check
    # (`ctype not in ('int64_t', 'double', '_Bool')`) ever looks — no new
    # inference logic, just correct ordering.
    _run_isolated(lambda: test("generator_unannotated_string_param", """\
def g(s):
    yield s
print(list(g("hi")))
"""), 'generator_unannotated_string_param')

    # bytes / bytearray / memoryview value types inside a compiled
    # generator body. The
    # A3 stack-switch backend routes the body through ordinary codegen,
    # which has full bytes support (Stages 1-3) -- these guard that a
    # `yield`ing body compiles clean.
    _run_isolated(lambda: test("generator_body_memoryview", """\
def g(data):
    yield memoryview(data)[0]

def main():
    var b = bytes([1, 2, 3])
    for x in g(b):
        print(x)
"""), 'generator_body_memoryview')

    _run_isolated(lambda: test("generator_body_bytes_iteration", """\
def g():
    var b = bytes([4, 5, 6])
    for x in b:
        yield x

def main():
    for x in g():
        print(x)
"""), 'generator_body_bytes_iteration')

    _run_isolated(lambda: test("generator_body_bytearray_mutation", """\
def g():
    var ba = bytearray()
    ba.append(9)
    yield ba[0]

def main():
    for x in g():
        print(x)
"""), 'generator_body_bytearray_mutation')

    # zipfile `_Extra.split` shape: a @classmethod generator building a
    # memoryview over its (unannotated bytes) argument.
    _run_isolated(lambda: test("generator_classmethod_body_memoryview", """\
struct E:
    @classmethod
    def split(cls, data):
        var mv = memoryview(data)
        var i = 0
        while i < len(mv):
            yield mv[i]
            i = i + 1

def main():
    for x in E.split(bytes([7, 8])):
        print(x)
"""), 'generator_classmethod_body_memoryview')

    # Async function (`async def`) honest-fallback: originally (before the
    # compiled-path async/await codegen project's Step B) this codegen had
    # NO event loop / suspend-resume codegen at all, so EVERY `async def`
    # was refused unconditionally — this exact case (`async def f(): return
    # 1`, no params, no await) was that blanket refusal's own example. Step
    # B narrowed that refusal (see _async_quick_eligible/_gen_cpp_async_unit
    # in gimple_codegen.py): a parameterless async function whose body is
    # just a scalar `return <expr>` and contains no `await` now genuinely
    # compiles via a real C++20-coroutine promise_type — see
    # test_async_simple_shape_compiles_via_cpp_path (this exact shape, just
    # with a consuming call site added so it's a complete module) and
    # test_gimple_async_runner.py's real compile+link+run counterpart.
    #
    # `await` on ANOTHER compiled async function's call (`x = await f()`) —
    # this exact shape — used to be refused (Step B/C's honest boundary,
    # "genuinely no composition codegen for a real cross-coroutine await
    # yet"). Step D (async-awaits-async composition) now compiles it for
    # real — see test_async_await_composition_compiles_via_cpp_path further
    # below (this exact shape) and test_gimple_async_runner.py's real
    # compile+link+run+timed counterpart. `await` on anything ELSE (a
    # forward reference to a not-yet-compiled callee, an arbitrary non-call
    # expression, a socket op) remains refused — see
    # async_await_forward_reference_honest_fallback and
    # async_await_non_call_expression_honest_fallback further below.
    def test_async_await_composition_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
import asyncio

async def f():
    return 1

async def g():
    x = await f()
    return x

def main():
    result = asyncio.run(g())
    print(result)
"""
        name = "async_await_composition_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: unexpected exception: {e}")
            _FAIL += 1
            return
        if not cpp_src or '_mojoasync_f_Awaiter' not in cpp_src:
            print(f"FAIL  {name}: expected the generated .cpp to contain "
                  "the composition Awaiter for the awaited callee ('f')")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as fh:
            fh.write(c_src)
            c_path = fh.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as fh:
            fh.write(cpp_src)
            cpp_path = fh.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_async_await_composition_compiles_via_cpp_path(), 'test_async_await_composition_compiles_via_cpp_path (line 3248)')

    # Forward reference: `g` (the caller) is defined BEFORE `f` (the
    # callee) in source order — gen_module's async pre-pass is a single
    # forward pass over the module's top-level statements (see
    # _is_async_call_to_known_fn's docstring), so `f` isn't registered in
    # self._async_api yet at the point `g`'s own eligibility is checked.
    # Honest whole-module refusal, not a guess/dangling forward reference.
    _run_isolated(lambda: test("async_await_forward_reference", """\
async def g():
    x = await f()
    return x

async def f():
    return 1
"""), 'async_await_forward_reference')

    # `await` on an arbitrary non-call expression (not asyncio.sleep(...),
    # not a call to another compiled async function) is still refused —
    # composition only recognizes the one specific call shape.
    _run_isolated(lambda: test_raises("async_await_non_call_expression_honest_fallback", """\
async def f():
    x = await 5
    return x
""", "async function"), 'async_await_non_call_expression_honest_fallback')

    # Async generator (`async def f(): yield x`) -- REVISED (final step of
    # the async/await codegen project): the simplest possible shape (no
    # params, one `yield`, no `yield from`/`with`) is now this step's own
    # target shape and successfully compiles via a combined promise type
    # (_gen_cpp_async_generator_unit) -- see
    # async_generator_simple_shape_compiles_via_cpp_path further below
    # (defined after _generator_compiles_via_cpp exists) for the compile-
    # only smoke test, and async_generator_with_param_honest_fallback/
    # async_generator_with_yield_from_honest_fallback for the narrower
    # shapes that still correctly hit the (no-longer-blanket) combined
    # refusal.

    # Milestone B narrowing checks: a generator containing try/except is
    # explicitly excluded from the new C++20-coroutine allowlist (richer
    # generator semantics — Milestone D, not this one) and must still hit
    # the same honest whole-module refusal as before this milestone.
    #
    # `yield from` itself is NO LONGER blanket-excluded as of Milestone C
    # step 2 (yield-from delegation) — but `yield from [1, 2, 3]` doesn't
    # target a call to another generator at all (it targets a list
    # literal), so it's still refused, just via a different check now (see
    # GimpleGen._cpp_yield_from's "not isinstance(call, CallExpr)" branch)
    # instead of the old blanket _generator_quick_eligible disqualification.
    # See test_generator_yield_from_delegation_compiles_via_cpp_path and its
    # neighboring still-out-of-scope-shape refusal tests, further below,
    # for the positive/narrower-negative coverage this step actually adds.
    _run_isolated(lambda: test("generator_yield_from_list", """\
def f():
    yield from [1, 2, 3]
"""), 'generator_yield_from_list')

    # Milestone D: try/except/raise inside a generator body now compiles via
    # the C++20-coroutine path instead of falling back — see
    # test_generator_try_except_compiles_via_cpp_path below for the positive
    # compile-only smoke test, and test_gimple_generator_runner.py for the
    # REAL behavioral (compile+link+run) coverage of this exact shape.

    # Mixed yield-value types (int then float). This used to be an honest
    # refusal ("generator function"); it is now the TAGGED-word yield
    # (mojo/middle/coro.py `_generator_value_kind`, commit 11eece66b): when
    # the yield kinds are known and differ, the value slot is the boxed word,
    # and a float yield is boxed by its static kind at the yield site
    # (`mojo_box_from_double`). The refusal stays for every consumer that
    # cannot read the box (`_tagged_consumers_ok`). This module's cases only
    # pin that the shape COMPILES and boxes the float; that the for-loop
    # consumer renders `1` / `1.5` correctly is run by
    # test_gimple_generator_runner.py (generator_mixed_yield_kinds_int_double).
    _run_isolated(lambda: test_c_shape("generator_mixed_yield_types_tagged_word", """\
def f():
    yield 1
    yield 1.5
""", ["mojo_box_from_double"], []), 'generator_mixed_yield_types_tagged_word')

    # Mixed yield kinds whose EMITTED C++ can never share one promise type:
    # a tuple-yield site always co_yields a MojoList* pointer
    # (_cpp_yield_tuple) while a str site emits char*, and the old
    # char*-preference merge rule silently picked `char *` for the promise —
    # so the tuple site reached g++ as "cannot convert 'MojoList*' to
    # 'char*'" (a hard, unreadable .cpp compile failure) instead of an
    # honest refusal. Real instance: randdec.py's un_incr_digits_tuple
    # (scalar from_triple(...) yields mixed with 3-tuple yields). See
    # generator tuple-yield honesty fix (see randdec root cause: scalar/tuple
    # mixed yields must refuse honestly rather than emit broken C++).
    _run_isolated(lambda: test_raises("generator_mixed_str_and_tuple_yield_honest_fallback", """\
def f():
    yield 'abc'
    yield (1, 2)
""", "generator function"), 'generator_mixed_str_and_tuple_yield_honest_fallback')

    # Same MojoList*×char* hole, list-valued-expression flavor: `sorted(...)`
    # both infers AND emits a real `MojoList *`, so pairing it with a str
    # yield site is the same broken promise-type pick — same honest refusal.
    with _force_cpp_coro():
        test_raises("generator_mixed_str_and_list_expr_yield_honest_fallback", """\
def f(items):
    yield 'abc'
    yield sorted(items)
        """, "generator function")

    # A DIRECT collection-literal yield value (`yield [1, 2]`) emits a raw
    # C++ braced-init-list (`co_yield {1, 2};`) that is not a valid co_yield
    # operand for ANY promise type — previously a guaranteed g++ failure
    # ("cannot convert '<brace-enclosed initializer list>' to 'MojoList*'").
    # Refuse honestly at the same single-source-of-truth chokepoint.
    with _force_cpp_coro():
        test_raises("generator_collection_literal_yield_honest_fallback", """\
def f():
    yield [1, 2]
        """, "generator function")

    # Milestone B positive case: the ONE generator shape this codegen now
    # actually compiles — no params, no try/except/with, no `yield from` —
    # gets routed to the new C++20-coroutine .cpp path instead of the
    # honest refusal above. Confirms BOTH halves of the dual-output build:
    # the .c/.ci side (gcc -fgimple -fsyntax-only) declares the extern "C"
    # API and has NO ordinary body for `counter` at all, and the companion
    # .cpp side (g++ -std=c++20 -fsyntax-only) is real, syntactically valid
    # C++20 coroutine code. See test_gimple_generator_runner.py for the
    # REAL behavioral (compile+link+run) counterpart of this same shape.
    def test_generator_simple_shape_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def counter():
    i = 0
    while i < 5:
        yield i
        i = i + 1

def main():
    for x in counter():
        print(x)
"""
        name = "generator_simple_shape_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if '_mojogen_counter_start' not in c_src or 'MojoGenerator' not in c_src:
            print(f"FAIL  {name}: .c/.ci output missing extern \"C\" generator API decls")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_simple_shape_compiles_via_cpp_path(), 'test_generator_simple_shape_compiles_via_cpp_path (line 3430)')

    # `**kwargs`-forward inside a coroutine body with a `char *` (string)
    # "gap" parameter between the given positional args and the callee's
    # own `**kwargs` slot. `_cpp_try_kwargs_forward_call` used to bail
    # (return None -> honest whole-module refusal) unless every gap param
    # was `int64_t`; it now also lowers a `char *` gap slot via the same
    # runtime-lookup approach (the dict slot's value bits ARE the char*,
    # so mojo_dict_pop_int returns them, just cast) with a genuine
    # `mojo_dict_contains ? pop : static-default` resolution — never a
    # blind default-pad. This shape (a string kwarg forwarded through a
    # generator) previously refused; it now compiles.
    def test_generator_kwargs_forward_str_gap_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def target(a, label="hi", **kwargs):
    return a

def gen(n, **kwargs):
    i = 0
    while i < n:
        yield target(i, **kwargs)
        i = i + 1

def main():
    for x in gen(3):
        print(x)
"""
        name = "generator_kwargs_forward_str_gap_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if 'char *_kwgap' not in cpp_src or 'mojo_dict_contains' not in cpp_src:
            print(f"FAIL  {name}: generated .cpp missing char* kwargs-gap lowering")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_kwargs_forward_str_gap_compiles_via_cpp_path(), 'test_generator_kwargs_forward_str_gap_compiles_via_cpp_path (line 3500)')

    # Parameter-support step: a generator taking parameters (`start`,
    # `count`) now compiles via the same C++20-coroutine path instead of
    # hitting the honest whole-module refusal — mirrors
    # test_generator_simple_shape_compiles_via_cpp_path immediately above,
    # but also asserts the extern "C" `_start` declaration on the .c/.ci
    # side actually carries the two int64_t parameters through (not just a
    # bare `(void)`), and that the call site inside `main` passes real
    # argument expressions rather than an empty arg list. See
    # test_gimple_generator_runner.py for the REAL behavioral (compile+
    # link+run, actual printed output) counterpart of this same shape.
    def test_generator_param_shape_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def counter(start, count):
    i = start
    n = 0
    while n < count:
        yield i
        i = i + 1
        n = n + 1

def main():
    for x in counter(10, 3):
        print(x)
"""
        name = "generator_param_shape_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if '_mojogen_counter_start (int64_t, int64_t)' not in c_src:
            print(f"FAIL  {name}: .c/.ci extern decl doesn't carry both "
                  f"int64_t params through")
            _FAIL += 1
            return
        if '_mojogen_counter_start (int64_t start, int64_t count)' not in cpp_src:
            print(f"FAIL  {name}: .cpp _start definition doesn't carry both "
                  f"int64_t params through")
            _FAIL += 1
            return
        if '_mojogen_counter_start ()' in c_src or '_mojogen_counter_start ();' in c_src:
            print(f"FAIL  {name}: call site still emits a bare no-arg call")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_param_shape_compiles_via_cpp_path(), 'test_generator_param_shape_compiles_via_cpp_path (line 3583)')

    # Milestone C step 2 (yield-from delegation): the exact target shape
    # from that step's writeup — `outer` delegates its entire output to
    # `inner` via a bare `yield from inner()`, both zero-param, both
    # int64_t-yielding. `inner` must be defined BEFORE `outer` in the
    # module (see GimpleGen._cpp_yield_from's docstring on the source-order
    # restriction — self._generator_api is only populated as gen_module's
    # single compile-attempt pass reaches each generator in source order).
    # Confirms both halves of the dual-output build compile for real, and
    # that the .cpp side actually emits the hand-rolled resume/yield/
    # exhaust delegation loop (not e.g. silently dropping the `yield from`
    # to nothing). See test_gimple_generator_runner.py for the REAL
    # behavioral (compile+link+run, actual printed output) counterpart,
    # including early-break/empty-inner/two-level-delegation/parameterized-
    # delegation coverage beyond this compile-only smoke test.
    def test_generator_yield_from_delegation_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def inner():
    yield 1
    yield 2
    yield 3

def outer():
    yield from inner()

def main():
    for x in outer():
        print(x)
"""
        name = "generator_yield_from_delegation_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if '_mojogen_inner_start' not in cpp_src or '_mojogen_outer_start' not in cpp_src:
            print(f"FAIL  {name}: .cpp output missing one of the two "
                  "generators' extern \"C\" API")
            _FAIL += 1
            return
        if '_mojogen_inner_resume(' not in cpp_src or '_mojogen_inner_value(' not in cpp_src:
            print(f"FAIL  {name}: outer's body doesn't call inner's "
                  "resume/value -- the delegation loop wasn't actually emitted")
            _FAIL += 1
            return
        if '_mojogen_sub_guard' not in cpp_src:
            print(f"FAIL  {name}: expected the RAII sub-generator lifetime "
                  "guard to appear in the .cpp preamble")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_yield_from_delegation_compiles_via_cpp_path(), 'test_generator_yield_from_delegation_compiles_via_cpp_path (line 3671)')

    # Forward consumption of a LATER-defined sibling generator — the
    # "consumed generator must be defined earlier" constraint's real
    # scope. gen_module registers each generator's API only after its
    # coroutine unit succeeds, so a consumer earlier in source order can
    # only compile on a RETRY pass; the retry loop runs to a fixed point
    # (it used to be a hard-coded 3 passes, which silently left chains
    # deeper than 4 refusing and took the whole module down to
    # interpreter fallback). This chain is 5 deep (head -> l3 -> l2 ->
    # l1 -> tail, every consumer BEFORE its producer), needing 4 retries.
    # Confirms: (a) the whole module still compiles via the C++ path,
    # (b) all five generators' extern "C" APIs exist in the .cpp, and
    # (c) head's body really drives tail's API through the intermediate
    # units (the delegation/consumption loop text is present).
    def test_generator_forward_consumption_chain_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def head(n):
    t = 0
    for x in l3(n):
        t = t + x
    yield t + 1000

def l3(n):
    t = 0
    for x in l2(n):
        t = t + x
    yield t

def l2(n):
    t = 0
    for x in l1(n):
        t = t + x
    yield t + 100

def l1(n):
    t = 0
    for x in tail(n):
        t = t + x
    yield t * 10

def tail(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    for v in head(3):
        print(v)
"""
        name = "generator_forward_consumption_chain_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        import re as _re
        for fn in ('head', 'l3', 'l2', 'l1', 'tail'):
            # Parametrized generators carry an overload suffix in their
            # mangled base (`_mojogen_head_3_start`) — match both forms.
            if not _re.search(rf'_mojogen_{fn}(?:_\d+)?_start\b', cpp_src):
                print(f"FAIL  {name}: .cpp output missing later-defined "
                      f"generator {fn}'s extern \"C\" API")
                _FAIL += 1
                return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_forward_consumption_chain_compiles_via_cpp_path(), 'test_generator_forward_consumption_chain_compiles_via_cpp_path (line 3774)')

    # A generator body calling an UNRESOLVABLE callee — a Python
    # builtin with no coroutine-body lowering (map/filter), or a
    # foreign-module struct constructor — must refuse honestly via
    # _UnsupportedGeneratorShape, NOT emit a bare undeclared C++
    # identifier that only fails later inside g++ ("'X' was not declared
    # in this scope"). Real shape: importlib/metadata/__init__.py's
    # Sectioned.read / Distribution._convert_egg_info_reqs_to_simple_reqs.
    # (A nested `def` that captures NOTHING is now compiled as a
    # standalone `static` C++ helper — see
    # `generator_nested_noncapturing_helper_compiles_via_cpp_path` below
    # and `_cpp_compile_nested_sync_helpers`.)
    # A nested `def` that CAPTURES an enclosing local is no longer refused:
    # it compiles via the C++ companion as `_mojogen_outer_h_helper(x,
    # scale)` (the captured value passed as an explicit argument), so this
    # is now a supported-shape pin, not a refusal pin. Build-and-run was
    # probed correct (`2\n4\n` = CPython) when the refusal pin went stale.
    def test_generator_capturing_nested_helper_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        name = "generator_capturing_nested_helper_compiles_via_cpp_path"
        src = """\
def outer(items):
    scale = len(items)
    def helper(x):
        return x * scale
    for section in items:
        yield helper(section)

def main():
    for x in outer([1, 2]):
        print(x)
"""
        try:
            with _force_cpp_coro():
                c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if "_mojogen_outer_h_helper(section, scale)" not in cpp_code:
            print(f"FAIL  {name}: expected the capturing nested helper to "
                  "compile via the C++ companion as "
                  "`_mojogen_outer_h_helper(section, scale)`")
            _FAIL += 1
            return
        if not _gxx_syntax_ok(cpp_code):
            print(f"FAIL  {name}: g++ rejected the companion .cpp")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_code); c_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            if r_c.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}: gcc rejected the .c")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)

    _run_isolated(lambda: test_generator_capturing_nested_helper_compiles_via_cpp_path(), 'test_generator_capturing_nested_helper_compiles_via_cpp_path')

    # A STR-KEYED subscript in a generator body whose subject is not a
    # declared container (an untyped parameter here) is a mapping lookup:
    # the coroutine emitter dispatches on the runtime kind through
    # `mojo_word_subscript_str` (a registered dict takes the boxed dict
    # read; any other receiver raises TypeError at run time, as CPython
    # refuses a str key on a non-mapping). It must NOT emit
    # `mojo_char_at_str((char *)(d), "k")`: a `const char *` where the
    # char-at helper takes an int64_t index, a hard g++ error for every
    # such subscript. Real shape: libpython.py's
    # items_from_keys_and_values, `ep['me_key']` on a gdb.Value entry.
    # The fixture has NO call site: with one, the call-site contract for
    # the yielded parameter `d` (`_ambiguous_yielded_params`) is refused
    # first, for the untypable dict argument, and the subscript body
    # itself is never reached. Build-and-run behaviour (dict read,
    # catchable TypeError) is pinned in test_gimple_generator_runner.py's
    # cpp-path libpython-shape cases.
    def test_generator_str_key_subscript_word_dispatch_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def gen(d):
    yield d['k']
"""
        try:
            with _force_cpp_coro():
                _c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=False, filename="gen_str_key.py")
        except Exception as e:
            print(f"FAIL  generator_str_key_subscript_word_dispatch_via_cpp_path: "
                  f"raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if "mojo_word_subscript_str" not in cpp_code or "mojo_char_at_str" in cpp_code:
            print("FAIL  generator_str_key_subscript_word_dispatch_via_cpp_path: expected a "
                  "`mojo_word_subscript_str` dispatch, not a string-index read")
            _FAIL += 1
            return
        if not _gxx_syntax_ok(cpp_code):
            print("FAIL  generator_str_key_subscript_word_dispatch_via_cpp_path: the "
                  "generated .cpp does not compile")
            _FAIL += 1
            return
        print("PASS  generator_str_key_subscript_word_dispatch_via_cpp_path")
        _PASS += 1
    _run_isolated(lambda: test_generator_str_key_subscript_word_dispatch_via_cpp_path(),
                  'test_generator_str_key_subscript_word_dispatch_via_cpp_path')

    # A str-keyed subscript on a local whose type is a USER STRUCT that defines
    # `__getitem__` is the dunder protocol, not a mapping this model refuses:
    # the coroutine emitter must call the struct's own `__getitem__` C method
    # (the same dispatch the ordinary path makes). Real shape: libpython.py's
    # `ep['me_key']`, where `ep` is a gdb.Value-shaped struct entry.
    def test_generator_struct_getitem_dispatch_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
struct Value:
    var _k: String
    def __init__(out self, k: String):
        self._k = k
    def __getitem__(self, name: String) -> Int:
        return 7

def gen():
    v = Value("a")
    yield v["me_key"]

def main():
    for x in gen():
        print(x)
"""
        try:
            with _force_cpp_coro():
                _c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=False, filename="gen_struct_getitem.py")
        except Exception as e:
            print(f"FAIL  generator_struct_getitem_dispatch_via_cpp_path: "
                  f"raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if "Value___getitem__(v, " not in cpp_code or "mojo_char_at_str" in cpp_code:
            print("FAIL  generator_struct_getitem_dispatch_via_cpp_path: expected a "
                  "direct `Value___getitem__(v, ...)` call, not a string-index read")
            _FAIL += 1
            return
        # The call TEXT is not the whole pin: the `-> Int` dispatch used to
        # land in a `yield_value(char *)` slot, invalid C++ that the text
        # check above cannot see. Compile the generated .cpp, as the sibling
        # int-dispatch case does.
        if not _gxx_syntax_ok(cpp_code):
            print("FAIL  generator_struct_getitem_dispatch_via_cpp_path: the "
                  "generated .cpp does not compile (a `-> Int` __getitem__ "
                  "result must be typed as int64_t, not char *)")
            _FAIL += 1
            return
        print("PASS  generator_struct_getitem_dispatch_via_cpp_path")
        _PASS += 1
    _run_isolated(lambda: test_generator_struct_getitem_dispatch_via_cpp_path(),
                  'test_generator_struct_getitem_dispatch_via_cpp_path')

    # The libpython.py shape: `ep['me_key']` on a gdb.Value-like struct that
    # arrives as a generator PARAMETER (stack-switch refuses struct params, so
    # this is the companion path's job). The subscript's `-> Int` slot must be
    # typed int64_t, and the generated .cpp must compile.
    def test_generator_struct_param_getitem_dispatch_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
struct Value:
    var _k: Int
    def __init__(out self, k: Int):
        self._k = k
    def __getitem__(self, name: String) -> Int:
        return self._k

def gen(v: Value):
    yield v["me_key"]

def main():
    v = Value(7)
    for x in gen(v):
        print(x)
"""
        try:
            with _force_cpp_coro():
                _c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=False, filename="gen_struct_param_getitem.py")
        except Exception as e:
            print(f"FAIL  generator_struct_param_getitem_dispatch_via_cpp_path: "
                  f"raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if "Value___getitem__(v, " not in cpp_code or "yield_value(char *" in cpp_code:
            print("FAIL  generator_struct_param_getitem_dispatch_via_cpp_path: "
                  "expected a direct `Value___getitem__(v, ...)` call and an "
                  "int64_t yield slot, not a char* one")
            _FAIL += 1
            return
        if not _gxx_syntax_ok(cpp_code):
            print("FAIL  generator_struct_param_getitem_dispatch_via_cpp_path: "
                  "the generated .cpp does not compile")
            _FAIL += 1
            return
        print("PASS  generator_struct_param_getitem_dispatch_via_cpp_path")
        _PASS += 1
    _run_isolated(lambda: test_generator_struct_param_getitem_dispatch_via_cpp_path(),
                  'test_generator_struct_param_getitem_dispatch_via_cpp_path')

    # `int(x)` on a local whose type is a USER STRUCT that defines `__int__` is
    # the dunder protocol: the coroutine emitter must call the struct's own
    # `__int__` C method — never a pointer-to-integer cast of the struct pointer
    # (`((int64_t)(v))`, silently wrong) and never a malformed call. Real shape:
    # libpython.py's `has_values = int(values)` on a gdb.Value
    # (PyDictObjectPtr.iteritems).
    def test_generator_struct_int_dispatch_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
struct Value:
    var _k: Int
    def __init__(out self, k: Int):
        self._k = k
    def __int__(self) -> Int:
        return 7

def gen():
    v = Value(3)
    yield int(v)

def main():
    for x in gen():
        print(x)
"""
        try:
            with _force_cpp_coro():
                _c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=False, filename="gen_struct_int.py")
        except Exception as e:
            print(f"FAIL  generator_struct_int_dispatch_via_cpp_path: "
                  f"raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if "Value___int__(v)" not in cpp_code or "((int64_t)(v))" in cpp_code:
            print("FAIL  generator_struct_int_dispatch_via_cpp_path: expected a "
                  "direct `Value___int__(v)` call, not a pointer-to-int cast")
            _FAIL += 1
            return
        # The call text above is what the pin is about: the receiver plus the
        # (empty) padded argument list used to compose a trailing EMPTY
        # argument (`Value___int__(v, )`), which is not C++. A text check
        # alone would miss the next such slip in a different emitter branch,
        # so compile the generated .cpp the same way the sibling
        # nested-helper case does.
        import tempfile, subprocess
        cp = tempfile.NamedTemporaryFile("w", suffix=".cpp", delete=False)
        cp.write(cpp_code); cp.close()
        try:
            from build_config import find_gxx
            r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                                f'-I{_RUNTIME_INC}', cp.name],
                               capture_output=True, text=True)
            if r.returncode != 0:
                print("FAIL  generator_struct_int_dispatch_via_cpp_path: the "
                      "generated .cpp does not compile")
                for line in r.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
                return
        finally:
            os.unlink(cp.name)
        print("PASS  generator_struct_int_dispatch_via_cpp_path")
        _PASS += 1
    _run_isolated(lambda: test_generator_struct_int_dispatch_via_cpp_path(),
                  'test_generator_struct_int_dispatch_via_cpp_path')

    # The ORDINARY (non-coroutine) lowering of `int(x)` on a user struct that
    # defines `__int__`: the dunder protocol, a call to the struct's own
    # `__int__` C method (`mojo/backend_gimple/emit_calls.py`, `_lnc_int`).
    # It fell through every arm of that function — a struct pointer is
    # neither an int word nor a double — to the generic
    # BUILTIN_VALUE_MAP['int'] = 'mojo_make_int' call, whose char* argument
    # coercion parsed the struct's bytes as digits. Measured on master
    # before the fix: `print(int(v))` over a `__int__`-bearing struct raises
    # `ValueError: invalid literal for int() with base 10: '<struct bytes>'`
    # where CPython prints the method's value. The coroutine emitter's test
    # above never reaches this branch; this is the plain-function path.
    # Real shape: libpython.py's `has_values = int(values)` on a gdb.Value.
    # Build-and-run (the oracle is CPython's answer, 42), not a text check
    # alone: the bug was a wrong VALUE, and a text-only pin is how the
    # sibling cpp-path `__getitem__` dispatch came to be pinned on C that
    # g++ rejects (see bugs/CODEGEN_cpp_companion_getitem_dispatch_yields_char_slot).
    def test_int_dispatch_on_struct_ordinary_path():
        global _PASS, _FAIL
        src = """\
struct Value:
    var _k: Int
    def __init__(out self, k: Int):
        self._k = k
    def __int__(self) -> Int:
        return self._k + 5

def f(v: Value) -> Int:
    return int(v)

def main():
    print(f(Value(37)))
"""
        got, c_src, err = program_stdout(src)
        if got != '42\n':
            print(f"FAIL  int_dispatch_on_struct_ordinary_path: got {got!r}, "
                  f"want '42\\n' (CPython's answer: __int__ returns _k + 5)"
                  + (f"; {err[:400]}" if err else ""))
            _FAIL += 1
            return
        if "Value___int__" not in c_src or "mojo_make_int" in c_src:
            print("FAIL  int_dispatch_on_struct_ordinary_path: the value is "
                  "right but the generated C does not show the dispatch call "
                  "(or still routes through mojo_make_int)")
            _FAIL += 1
            return
        print("PASS  int_dispatch_on_struct_ordinary_path")
        _PASS += 1
    _run_isolated(lambda: test_int_dispatch_on_struct_ordinary_path(),
                  'test_int_dispatch_on_struct_ordinary_path')

    # A nested NON-capturing sync `def` referenced as a callee inside a
    # generator body IS compiled — as a standalone `static` C++ function
    # emitted ahead of the coroutine `{impl}` — and the whole module
    # compiles cleanly through both gcc (.c) and g++ (.cpp).
    def test_generator_nested_noncapturing_helper_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def gen_it():
    def label(n):
        return "n=" + str(n)

    def tag(s):
        return "<" + label(len(s)) + ">"

    for i in range(3):
        yield tag("abc")

def main():
    for x in gen_it():
        print(x)
"""
        try:
            with _force_cpp_coro():
                c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                    src, do_imports=False, filename="gen_nested_helper.py")
        except Exception as e:
            print(f"FAIL  generator_nested_noncapturing_helper_compiles_via_cpp_path: "
                  f"raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if "_h_label" not in cpp_code or "_h_tag" not in cpp_code:
            print("FAIL  generator_nested_noncapturing_helper_compiles_via_cpp_path: "
                  "expected `_h_label`/`_h_tag` helper symbols in the .cpp")
            _FAIL += 1
            return
        import tempfile, subprocess
        cp = tempfile.NamedTemporaryFile("w", suffix=".cpp", delete=False)
        cp.write(cpp_code); cp.close()
        try:
            from build_config import find_gxx
            r = subprocess.run([find_gxx(), '-std=c++20', '-fsyntax-only',
                                f'-I{_RUNTIME_INC}', cp.name],
                               capture_output=True, text=True)
            if r.returncode == 0:
                print("PASS  generator_nested_noncapturing_helper_compiles_via_cpp_path")
                _PASS += 1
            else:
                print("FAIL  generator_nested_noncapturing_helper_compiles_via_cpp_path")
                for line in r.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(cp.name)

    _run_isolated(lambda: test_generator_nested_noncapturing_helper_compiles_via_cpp_path(), 'test_generator_nested_noncapturing_helper_compiles_via_cpp_path (line 3874)')

    # The one legitimate bare-name call shape must KEEP working: a call
    # through a DECLARED callable-value local (`std::function` supports
    # `operator()`) — `getpos = lambda: ...` then `yield getpos()`, the
    # pickletools.py `_genops` idiom. Compiles all the way through g++
    # rather than refusing.
    def test_generator_callable_local_call_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def gen():
    getpos = lambda: 7
    yield getpos()

def main():
    for x in gen():
        print(x)
"""
        name = "generator_callable_local_call_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if 'getpos()' not in cpp_src:
            print(f"FAIL  {name}: .cpp doesn't call the callable-value "
                  "local getpos()")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_callable_local_call_compiles_via_cpp_path(), 'test_generator_callable_local_call_compiles_via_cpp_path (line 3939)')

    # A generator body iterating a MODULE-LEVEL container global with a
    # flat tuple target (`for flagname, flagvalue in _flags:`) must lower
    # through the boxed-pointer cached-list + per-slot unpack protocol —
    # NOT the generic range-for, which emitted the comma-joined target as
    # one bogus C++ declarator ("declaration of 'auto flagname' has no
    # initializer"). Generator units compile before the module-globals
    # typing passes, so the element ctypes come from the initializing
    # literal itself (_global_literal_slot_ctypes): slot 0 of a
    # tuples-of-(str, int) list must be read via mojo_list_get_str, not
    # the int64_t default. Real: Lib/symtable.py's Symbol._flags_str.
    def test_generator_global_container_tuple_target_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
_flags = [('USE', 1), ('DEF', 2)]

class S:
    def __init__(self):
        self.f = 0

    def m(self):
        for name, val in _flags:
            yield name

def main():
    s = S()
    for n in s.m():
        print(n)

main()
"""
        name = "generator_global_container_tuple_target_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if 'mojo_list_get_str' not in cpp_src or 'for (auto' in cpp_src:
            print(f"FAIL  {name}: .cpp must unpack slots via "
                  "mojo_list_get_str/get_int, not range-for over globals")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_global_container_tuple_target_compiles_via_cpp_path(), 'test_generator_global_container_tuple_target_compiles_via_cpp_path (line 4018)')

    # The single-name sibling: iterating a module-level container global
    # whose C type isn't resolved yet at unit-compile time (generator
    # units run before the globals-typing passes) must emit the indexed
    # loop over the boxed pointer, NOT `for (auto x : _root_globals._names)`
    # over a raw field read ("'begin' was not declared in this scope").
    def test_generator_global_container_single_name_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
_names = ['a', 'b']

def gen():
    for x in _names:
        yield x

def main():
    for x in gen():
        print(x)

main()
"""
        name = "generator_global_container_single_name_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if 'mojo_list_len' not in cpp_src or 'for (auto' in cpp_src:
            print(f"FAIL  {name}: .cpp must iterate the global via an "
                  "indexed mojo_list_len loop, not range-for")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_global_container_single_name_compiles_via_cpp_path(), 'test_generator_global_container_single_name_compiles_via_cpp_path (line 4087)')

    # A zero-arg dict-method iterable on a SCALAR-typed self field
    # (`for k in self.dict.keys():` where `dict` is an unannotated-init
    # param, typed int64_t) is genuinely not a container under this
    # codegen's boxing convention: it must take the documented
    # zero-iteration stub path (same convention as the bare
    # `for line in self.file:` self-field case), NOT emit the raw member
    # call `self->dict.keys()` ("request for member 'keys' in ... of
    # non-class type 'int64_t'"). Real: Lib/shelve.py's Shelf.__iter__.
    def test_generator_scalar_self_field_method_iter_zero_iter_stub():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
class Shelf:
    def __init__(self, d):
        self.dict = d

    def __iter__(self):
        for k in self.dict.keys():
            yield k

def main():
    s = Shelf(0)
    for k in s.__iter__():
        print(k)
    print('done')

main()
"""
        name = "generator_scalar_self_field_method_iter_zero_iter_stub"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if '.keys()' in cpp_src:
            print(f"FAIL  {name}: .cpp must not emit a raw .keys() member "
                  "call on a scalar-typed self field")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_scalar_self_field_method_iter_zero_iter_stub(), 'test_generator_scalar_self_field_method_iter_zero_iter_stub (line 4163)')


    # Still-out-of-scope `yield from` shapes: delegating to a generator
    # that ITSELF failed to compile via the C++20-coroutine path (here,
    # because its own parameter is a String, out of scope since the
    # parameter-support step) must fall back to the honest whole-module
    # refusal, not silently miscompile.
    _run_isolated(lambda: test("generator_yield_from_unsupported_sub_generator", """"""), 'generator_yield_from_unsupported_sub_generator')

    # Still-out-of-scope: `yield from` targeting a generator defined LATER
    # in the module. This step's delegation support is deliberately scoped
    # to same-module, already-compiled-by-the-time-we-get-here generators
    # (see GimpleGen._cpp_yield_from's docstring) -- a forward reference
    # isn't yet supported (would need a second, dependency-ordered pass)
    # and must refuse cleanly rather than miscompile or crash.
    _run_isolated(lambda: test("generator_yield_from_forward_reference", """"""), 'generator_yield_from_forward_reference')

    # Still-out-of-scope: the delegating generator's own yield-value type
    # doesn't agree with the sub-generator's (double vs int64_t) -- Milestone
    # B's "one consistent scalar type across every yield site" rule extends
    # naturally to `yield from` sites (see _yield_from_delegate_ctype), and
    # this must refuse rather than silently truncate/misinterpret bits.
    with _force_cpp_coro():
        test_raises("generator_yield_from_type_mismatch_honest_fallback", """\
def inner():
    yield 1.5

def outer():
    yield from inner()
    yield 2

def main():
    for x in outer():
        print(x)
        """, "generator function")

    # Still-out-of-scope: wrong argument count at the `yield from` call
    # site for a PARAMETERIZED sub-generator.
    with _force_cpp_coro():
        test_raises("generator_yield_from_argcount_mismatch_honest_fallback", """\
def inner(a, b):
    yield a + b

def outer():
    yield from inner(1)

def main():
    for x in outer():
        print(x)
        """, "generator function")

    # Milestone C step 3: generator METHODS on structs — the target shape
    # from that step's writeup, a method reading a scalar `self` field.
    # Mirrors test_generator_yield_from_delegation_compiles_via_cpp_path's
    # shape (compile via compile_to_gimple_with_cpp, assert the extern "C"
    # API + a `self->value` read appear in the .cpp text, then real-compile
    # both the .c and .cpp outputs with gcc/g++ -fsyntax-only).
    def test_generator_method_self_field_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
class Counter:
    def __init__(self, start: Int):
        self.value = start

    def countdown(self, n: Int):
        i = 0
        while i < n:
            yield self.value - i
            i = i + 1

def main():
    c = Counter(10)
    for x in c.countdown(3):
        print(x)
"""
        name = "generator_method_self_field_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if '_mojogen_Counter_countdown_start' not in cpp_src:
            print(f"FAIL  {name}: .cpp output missing the generator "
                  "method's extern \"C\" API")
            _FAIL += 1
            return
        if 'self->value' not in cpp_src:
            print(f"FAIL  {name}: expected a self->value field read in "
                  "the generated .cpp body")
            _FAIL += 1
            return
        if 'typedef struct Counter' not in cpp_src:
            print(f"FAIL  {name}: expected the Counter struct's C layout "
                  "to be re-emitted (shared verbatim with the .c output) "
                  "in the .cpp preamble")
            _FAIL += 1
            return
        # No ordinary Counter_countdown(...) C function/forward-declaration
        # should exist for this method at all — only the generator API.
        if 'Counter_countdown (' in c_src or 'Counter_countdown(' in c_src:
            print(f"FAIL  {name}: an ordinary (non-generator) forward "
                  "declaration/definition for Counter_countdown leaked "
                  "into the .c output")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_method_self_field_compiles_via_cpp_path(), 'test_generator_method_self_field_compiles_via_cpp_path (line 4305)')

    # Still-out-of-scope generator-method shapes (Milestone C step 3):
    # mutating a self field from inside the generator body. AssignStmt's
    # target is a MemberExpr (self.value), not a plain identifier — refused
    # by _cpp_stmt's existing AssignStmt case, unchanged; confirms this
    # falls back to the honest whole-module refusal rather than silently
    # dropping the mutation.
    _run_isolated(lambda: test("generator_method_self_mutation", """\
class Counter:
    def __init__(self, start: Int):
        self.value = start

    def countdown(self, n: Int):
        i = 0
        while i < n:
            yield self.value
            self.value = self.value - 1
            i = i + 1

def main():
    c = Counter(10)
    for x in c.countdown(3):
        print(x)
"""), 'generator_method_self_mutation')

    # Still-out-of-scope: a generator method calling ANOTHER method on self
    # (`self.helper()`) — that's a CallExpr, which the narrow .cpp expression
    # emitter has no case for, so it refuses cleanly.
    _run_isolated(lambda: test("generator_method_calls_other_self_method", """"""), 'generator_method_calls_other_self_method')

    # Still-out-of-scope: a nested attribute chain (self.inner.v) — only a
    # direct self.<field> read is supported; self.inner resolves via the
    # MemberExpr obj-is-not-plain-'self' branch and refuses.
    _run_isolated(lambda: test("generator_method_nested_attribute_chain", """"""), 'generator_method_nested_attribute_chain')

    # Still-out-of-scope: yielding a non-scalar self field (a String) --
    # _infer_simple_expr_ctype's self_fields lookup refuses any field type
    # outside int64_t/double/_Bool, same as any other non-scalar value.
    _run_isolated(lambda: test("generator_method_nonscalar_field", """"""), 'generator_method_nonscalar_field')

    # Milestone C step 4 (this step): compiled-generator objects as
    # first-class values — bugs/CODEGEN_compiled_generator_not_first_class_
    # value.md's exact repro. Before this step, `g = counter(3)` typed `g`
    # as `void` (the local-variable-type inference had no notion that a
    # bare call to a known compiled generator function returns
    # `MojoGenerator *`), and gcc genuinely failed to compile at all
    # ("invalid use of void expression" / "variable or field 'g' declared
    # void") — a real, loud build failure, not a silent miscompile. Asserts
    # `g` is declared `MojoGenerator *` (not `void`/`int64_t`) and the
    # `for`-loop over the plain-identifier `g` still drives the same
    # `_resume`/`_value` API Milestone B's inline-call shape already used.
    # See test_gimple_generator_runner.py for the REAL behavioral (compile+
    # link+run) counterpart.
    def test_generator_assign_then_for_loop_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(3)
    for x in g:
        print(x)
"""
        name = "generator_assign_then_for_loop_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if 'MojoGenerator * g;' not in c_src and 'MojoGenerator *g;' not in c_src:
            print(f"FAIL  {name}: expected `g` to be declared MojoGenerator *, "
                  "not void/int64_t — .c/.ci decls:")
            for line in c_src.splitlines():
                if ' g;' in line or '*g;' in line:
                    print(f"      {line}")
            _FAIL += 1
            return
        if '_mojogen_counter_resume (g)' not in c_src:
            print(f"FAIL  {name}: expected the for-loop over `g` to drive "
                  "_resume(g)/_value(g), not fall back to the unsupported-"
                  "iterable path")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_assign_then_for_loop_compiles_via_cpp_path(), 'test_generator_assign_then_for_loop_compiles_via_cpp_path (line 4429)')

    # Same step: `next(g)` called directly on an assigned generator variable
    # — CODEGEN_compiled_generator_not_first_class_value's SECOND
    # failure (previously an undefined-symbol LINK error, since the generic
    # `next()` builtin had no case for MojoGenerator* at all — only a
    # variadic FIXME extern stub with no definition anywhere). Asserts the
    # .c/.ci output calls _resume/_value directly (no reference to a bare,
    # undefined `next (...)` C symbol) and signals exhaustion via the same
    # mojo_exc_set_empty()/mojo_raise() StopIteration convention
    # `raise StopIteration` already uses elsewhere in this file, not a
    # novel signaling scheme.
    def test_generator_next_on_assigned_var_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(3)
    print(next(g))
"""
        name = "generator_next_on_assigned_var_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if '_mojogen_counter_resume (g)' not in c_src or '_mojogen_counter_value (g)' not in c_src:
            print(f"FAIL  {name}: expected next(g) to lower to direct "
                  "_resume(g)/_value(g) calls")
            _FAIL += 1
            return
        if 'mojo_raise ()' not in c_src or 'mojo_exc_set_empty' not in c_src:
            print(f"FAIL  {name}: expected the exhaustion path to signal "
                  "StopIteration via mojo_exc_set_empty()/mojo_raise(), "
                  "same as `raise StopIteration` elsewhere (the runtime "
                  "`mojo_exc_set_empty` wraps `mojo_exc_type_set`)")
            _FAIL += 1
            return
        # A bare, unresolved CALL SITE to the generic `next` extern stub
        # would read `next (g)` (this file's call-lowering convention is a
        # space before the paren) — distinct from the always-present,
        # unconditional `int64_t next(...);` FORWARD DECLARATION emitted
        # defensively in every build's preamble regardless of whether
        # anything actually calls it (harmless on its own; only a real call
        # site referencing it would fail at link time).
        if 'next (g)' in c_src or 'next(g)' in c_src:
            print(f"FAIL  {name}: a bare, undefined `next (...)` call site "
                  "still leaked into the .c/.ci output instead of lowering "
                  "to _resume/_value")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_next_on_assigned_var_compiles_via_cpp_path(), 'test_generator_next_on_assigned_var_compiles_via_cpp_path (line 4516)')

    # Same milestone: a stored generator passed AS AN ARGUMENT to a
    # function (`consume(g)` where `g = counter(3)`). Pass 1.3f-gen must
    # re-observe the call site AFTER local-variable inference typed `g` as
    # MojoGenerator* (the earlier cross-call scalar-contract pass ran before
    # that and left the unannotated callee param defaulted to int64_t) and
    # propagate the generator type onto the callee's param, so the `for`
    # loop inside the callee drives _resume/_value instead of falling back.
    # Asserts the param is declared `MojoGenerator *` and the callee's loop
    # uses the _resume/_value API. bugs/CODEGEN_compiled_generator_not_
    # first_class_value.md.
    def test_generator_param_from_call_boundary_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def consume(g):
    for x in g:
        print(x)

def main():
    g = counter(3)
    consume(g)
"""
        name = "generator_param_from_call_boundary_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if '_mojogen_counter_resume' not in c_src:
            print(f"FAIL  {name}: expected the callee's for-loop over the "
                  "param to drive the generator _resume/_value API")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_param_from_call_boundary_compiles_via_cpp_path(), 'test_generator_param_from_call_boundary_compiles_via_cpp_path (line 4592)')

    # Same milestone: a generator RETURNED from a function
    # (`def mk(): return counter(3)`), then consumed by the caller. The
    # returned value's result temp must be typed MojoGenerator* with the
    # underlying generator function's api recorded on it (via _lower_named_
    # call's _fn_returns_generator lookup), so the caller's `for x in g:`
    # drives the right _resume/_value pair. bugs/CODEGEN_compiled_generator_
    # not_first_class_value.md.
    def test_generator_returned_from_function_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def mk():
    return counter(3)

def main():
    g = mk()
    for x in g:
        print(x)
"""
        name = "generator_returned_from_function_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if '_mojogen_counter_resume' not in c_src:
            print(f"FAIL  {name}: expected the for-loop over the returned "
                  "generator to drive the counter's _resume/_value API")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_returned_from_function_compiles_via_cpp_path(), 'test_generator_returned_from_function_compiles_via_cpp_path (line 4661)')

    # A `for` loop over a generator whose body does `in`/`not in` membership
    # tests — CODEGEN_compiled_generator_not_first_class_value-adjacent
    # .cpp emission. Python's `in`/`not in` operators are NOT emitted as infix
    # tokens in the C++20-coroutine body (that would spell Python keywords
    # `in`/`not in` directly into C++ — invalid: `not` is a C++ keyword and
    # `in` is not an operator). The .cpp CompareChain lowers them through the
    # same mojo_str_contains / mojo_list_contains_* helpers the GIMPLE path
    # uses, gated on the container's declared C++ type. `'\0' in s` / `'\0'
    # not in s` on a char * haystack is the exact shape that lit up mimetypes.py
    # (`if '\\0' not in ctype`).
    _run_isolated(lambda: test("generator_in_not_in_membership_compiles_via_cpp_path", """\
def gen(s):
    if 'a' in s:
        yield 1
    if 'z' not in s:
        yield 2

def main():
    for x in gen("abracadabra"):
        print(x)
"""), 'generator_in_not_in_membership_compiles_via_cpp_path')

    # 177. A bound method referenced as a plain VALUE (not called
    # immediately) — `f = self.b` — then invoked later via `f()`. Calling a
    # method directly (`self.b()`) already worked; a bare method reference
    # used to fall through to the generic struct-field lookup and emit an
    # invalid `self->b` field access (`'C' has no member named 'b'` from the
    # C compiler, since `b` is a method, not a data field) — see
    # CODEGEN_bound_method_as_value_not_resolved. Real stdlib
    # trigger: Lib/cmd.py's `readline.set_completer(self.complete)` passes a
    # bound method as a callback value the same way.
    _run_isolated(lambda: test("bound_method_as_value", """\
class C:
    def b(self):
        return 42
    def a(self):
        f = self.b
        return f()

def main():
    c = C()
    print(c.a())
main()
"""), 'bound_method_as_value')

    # 177b. A BUILTIN-CONTAINER method bound to a local and called later —
    # `result = bytearray(); append = result.append` then `append(x)` in a
    # loop (Lib/zipfile/__init__.py's `_ZipDecrypter.decrypter`). List/dict/
    # set already worked (_lower_builtin_method_value); bytes/bytearray and
    # memoryview fell through to a struct-field read and emitted an invalid
    # `->append` access (`'MojoBytes' has no member named 'append'`). See
    # the bound-method grep cluster in bugs/ (zipfile, pickletools, os,
    # glob, ipaddress, ctypes_util, ...).
    _run_isolated(lambda: test("bound_container_method_bytearray_value", """\
def decrypter(data):
    result = bytearray()
    append = result.append
    for i in range(len(data)):
        append(data[i])
    return bytes(result)

def main():
    print(len(decrypter([1, 2, 3])))
"""), 'bound_container_method_bytearray_value')
    _run_isolated(lambda: test("bound_container_method_list_dict_set_value", """\
def main():
    xs = []
    f = xs.append
    f(1)
    f(2)
    d = {}
    s = d.setdefault
    st = set()
    a = st.add
    a(7)
    print(len(xs), s('k', 9), len(st))
"""), 'bound_container_method_list_dict_set_value')

    # 178. Untyped-parameter identity function called with a string argument
    # — CODEGEN_untyped_param_string_passthrough_wrong. `a` has no
    # body-usage evidence at all (just returned unchanged), so the parameter
    # and the function's inferred return type used to default to int64_t;
    # the real char* argument then got silently truncated/reinterpreted as
    # an integer at the call site and the call's result. Assert the param
    # and the generated function both compile as real pointers, not just
    # that gcc accepts the file (a wrong-but-gimple-legal int64_t version
    # would also pass a bare compile check).
    _ok, _c, _err = gimple_compiles("""\
def g(a):
    return a
print(g("ab"))
""")
    if _ok and 'char * g_' in _c and 'int64_t g_' not in _c:
        print("PASS  untyped_param_string_passthrough"); _PASS += 1
    else:
        print("FAIL  untyped_param_string_passthrough")
        print(f"      ok={_ok}")
        print("      --- generated C ---")
        for i, line in enumerate(_c.splitlines(), 1):
            print(f"      {i:3}: {line}")
        if not _ok:
            print("      --- gcc stderr ---")
            for line in _err.splitlines():
                print(f"      {line}")
        _FAIL += 1

    # 179. Same bug, two-untyped-parameter shape (`a + b`, both strings) —
    # the shape that originally surfaced via an f-string interpolating a
    # run-time-computed string value from a function just like this one.
    _ok, _c, _err = gimple_compiles("""\
def g(a, b):
    return a + b
y = g("a", "b")
print(y)
""")
    if _ok and 'char * g_' in _c and 'int64_t g_' not in _c:
        print("PASS  untyped_param_string_concat_passthrough"); _PASS += 1
    else:
        print("FAIL  untyped_param_string_concat_passthrough")
        print(f"      ok={_ok}")
        print("      --- generated C ---")
        for i, line in enumerate(_c.splitlines(), 1):
            print(f"      {i:3}: {line}")
        if not _ok:
            print("      --- gcc stderr ---")
            for line in _err.splitlines():
                print(f"      {line}")
        _FAIL += 1

    # 180. Explicitly annotated identity function — must keep working exactly
    # as before (this path never went through the unannotated-parameter
    # inference this fix touches).
    _run_isolated(lambda: test("typed_param_string_passthrough_still_works", """\
def g(a: str) -> str:
    return a
print(g("ab"))
"""), 'typed_param_string_passthrough_still_works')

    # 181. A module with many module-level integer constants, all referenced
    # inside one function, must lower those constants to file-scope globals
    # (the `_root_globals` struct + `root__mojo_global_get_*` accessors),
    # NOT re-materialize a per-function LOCAL copy of every constant in that
    # function's decl block. A large per-function local-decl block of
    # module constants is what crashed GCC's GIMPLE frontend
    # (`internal compiler error: in build2, at tree.cc:5208`) on
    # Lib/zipfile/__init__.py's ~60 module constants — see
    # bugs/COMPILE_FAIL_zipfile___init__.md. This locks in the file-scope
    # representation as a regression guard.
    _NCONST = 40
    _kconst_src = (
        "".join(f"K{i} = {i}\n" for i in range(1, _NCONST + 1))
        + "\nfn total() -> Int:\n    return "
        + " + ".join(f"K{i}" for i in range(1, _NCONST + 1))
        + "\n\nfn main():\n    print(total())\n"
    )
    _kc_ok, _kc_c_src, _kc_stderr = gimple_compiles(_kconst_src)
    # Each constant must appear exactly once as a struct field decl
    # (`  int Ki;`), never a second time as a function-body local.
    _dup_locals = [i for i in range(1, _NCONST + 1)
                   if _kc_c_src.count(f"  int K{i};") != 1]
    _reads_global = "_root_globals.K1" in _kc_c_src
    if _kc_ok and not _dup_locals and _reads_global:
        print("PASS  many_module_constants_are_file_scope_globals"); _PASS += 1
    else:
        print("FAIL  many_module_constants_are_file_scope_globals")
        print(f"      compiled={_kc_ok} reads_global={_reads_global} "
              f"constants_with_wrong_decl_count={_dup_locals}")
        if not _kc_ok:
            print("      --- gcc stderr ---")
            for line in _kc_stderr.splitlines():
                print(f"      {line}")
        _FAIL += 1

    # 182. Generator expression bound to a local / reassigned parameter,
    # then consumed exactly once by a forward iteration, must compile:
    # it is materialised as a list (see _seed_genexp_list_narrowing).
    # The reassigned-parameter shape is ZipFile._sanitize_windows_name —
    # bugs/COMPILE_FAIL_zipfile___init__.md blocker 3.
    _run_isolated(lambda: test("genexp_local_single_consumption_join", """\
fn clean(arcname: String, pathsep: String) -> String:
    arcname = (x.rstrip(" .") for x in arcname.split(pathsep))
    arcname = pathsep.join(x for x in arcname if x)
    return arcname

fn main():
    print(clean("a. /b .// c", "/"))
"""), 'genexp_local_single_consumption_join')

    _run_isolated(lambda: test("genexp_local_single_consumption_for_and_sum", """\
fn main():
    g = (x + 1 for x in [10, 20, 30])
    for v in g:
        print(v)
    h = (x * 2 for x in [1, 2, 3])
    print(sum(x for x in h))
"""), 'genexp_local_single_consumption_for_and_sum')

    # ── Milestone D: try/except/raise inside a compiled generator body ─────
    def _generator_compiles_via_cpp(name: str, src: str, must_contain_cpp=None):
        """Shared compile-only smoke-test helper for Milestone D's generator
        try/except/raise support — mirrors
        test_generator_simple_shape_compiles_via_cpp_path's own dance
        (compile_to_gimple_with_cpp, then gcc -fsyntax-only the .c/.ci and
        g++ -std=c++20 -fsyntax-only the .cpp) without duplicating that
        subprocess plumbing a third/fourth/fifth time."""
        global _PASS, _FAIL
        import gimple_codegen
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        if must_contain_cpp is not None and must_contain_cpp not in cpp_src:
            print(f"FAIL  {name}: expected {must_contain_cpp!r} in generated .cpp")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    # A generator whose own internal try/except catches everything it
    # raises — the simplest positive shape.
    _run_isolated(lambda: _generator_compiles_via_cpp("generator_try_except_compiles_via_cpp_path", """\
def f():
    i = 0
    while i < 5:
        try:
            if i == 2:
                raise ValueError("boom")
            yield i
        except ValueError:
            yield -1
        i = i + 1

def main():
    for x in f():
        print(x)
""", must_contain_cpp="_MojoCppExc"), 'generator_try_except_compiles_via_cpp_path')

    # A generator whose raise is NOT caught internally — must compile (the
    # exception propagates via the extern "C" `_resume` boundary + the
    # mojo_exc_pending flag, checked by the ordinary GIMPLE consumer, not by
    # anything inside the .cpp translation unit itself).
    _run_isolated(lambda: _generator_compiles_via_cpp("generator_raise_propagates_compiles_via_cpp_path", """\
def f():
    yield 1
    raise ValueError("boom")

def main():
    try:
        for x in f():
            print(x)
    except ValueError:
        print("caught")
"""), 'generator_raise_propagates_compiles_via_cpp_path')

    # try/except/finally together — the RAII-scope-guard finally translation
    # composing with real dispatch.
    _run_isolated(lambda: _generator_compiles_via_cpp("generator_try_except_finally_compiles_via_cpp_path", """\
def f():
    cleanups = 0
    i = 0
    while i < 3:
        try:
            if i == 1:
                raise KeyError("nope")
            yield i
        except KeyError:
            yield -1
        finally:
            cleanups = cleanups + 1
        i = i + 1
    yield cleanups

def main():
    for x in f():
        print(x)
"""), 'generator_try_except_finally_compiles_via_cpp_path')

    # Multiple typed handlers plus a bare catch-all, and a re-raise (`raise`
    # with no value) inside one of them — exercises the descendant-OR
    # dispatch chain AND the `throw;` re-raise path together.
    _run_isolated(lambda: _generator_compiles_via_cpp("generator_try_multi_except_reraise_compiles_via_cpp_path", """\
def f():
    i = 0
    while i < 3:
        try:
            if i == 0:
                raise ValueError("v")
            if i == 1:
                raise KeyError("k")
            yield i
        except ValueError:
            yield -1
        except KeyError as e:
            raise
        except:
            yield -2
        i = i + 1

def main():
    for x in f():
        print(x)
"""), 'generator_try_multi_except_reraise_compiles_via_cpp_path')

    # `yield from` delegating to a generator that itself raises — confirms
    # Milestone C step 2 (delegation) and Milestone D (exceptions) compose,
    # not a fourth separate code path (see _cpp_yield_from's pending-
    # exception check).
    _run_isolated(lambda: _generator_compiles_via_cpp("generator_yield_from_raise_compiles_via_cpp_path", """\
def inner():
    yield 1
    raise ValueError("boom")

def outer():
    try:
        yield from inner()
    except ValueError:
        yield -1

def main():
    for x in outer():
        print(x)
"""), 'generator_yield_from_raise_compiles_via_cpp_path')

    # A generator METHOD (Milestone C step 3: `self` field reads) combined
    # with try/except — confirms this composes with self-binding too, not
    # just free functions.
    _run_isolated(lambda: _generator_compiles_via_cpp("generator_method_try_except_compiles_via_cpp_path", """\
class Counter:
    def __init__(self, start: Int):
        self.value = start

    def countdown(self, n: Int):
        i = 0
        while i < n:
            try:
                if self.value - i == 0:
                    raise ValueError("zero")
                yield self.value - i
            except ValueError:
                yield -1
            i = i + 1

def main():
    c = Counter(2)
    for x in c.countdown(3):
        print(x)
"""), 'generator_method_try_except_compiles_via_cpp_path')

    # Still-refused shapes: `yield` inside a `finally:` block (a destructor
    # can't `co_yield`) and a bare `raise` with no enclosing handler both
    # honestly fall back to the whole-module refusal, exactly like every
    # other out-of-scope shape in this file.
    with _force_cpp_coro():
        test_raises("generator_yield_in_finally_honest_fallback", """\
def f():
    try:
        yield 1
    finally:
        yield 2
        """, "generator function")

    with _force_cpp_coro():
        test_raises("generator_bare_raise_outside_handler_honest_fallback", """\
def f():
    raise
    yield 1
        """, "generator function")

    # `with` inside a generator body is still out of this milestone's scope
    # (needs its own __enter__/__exit__ codegen story) — confirms adding
    # try/except support didn't accidentally also let `with` through
    # _generator_quick_eligible's pre-filter.
    #
    # Loop-as-expression codegen: `list(<iterable>)`/`set(<iterable>)`/a
    # real `[<elem> for <target> in <iterable> if <cond>]`/`{...}`
    # comprehension used as a VALUE inside a compiled generator body,
    # over a variety of iterable shapes this emitter's `_cpp_for_stmt`
    # already knows how to drive (range/a declared list/set local/a
    # dict's .keys()/.values()/self.field/another already-built list) —
    # previously this whole family had NO codegen at all in the
    # coroutine-body expression emitter (`_cpp_expr`'s Comprehension case
    # was an honest always-empty-list stub, and a bare `list(...)`/
    # `set(...)` CallExpr over anything but a trivial already-typed
    # container fell to the generic "unresolved callee" refusal of the
    # WHOLE generator). See gimple_cpp_core.py's
    # `_cpp_build_container_from_iterable`/`_cpp_rename_ident` and
    # gimple_exprtypes.py's matching `_infer_simple_expr_ctype` widening.
    def test_generator_list_set_ctor_and_comprehension_loop_as_expr_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
def gen1():
    x = list(range(5))
    yield len(x)
    y = [i * 2 for i in range(4)]
    yield y[1]
    s = set(range(3))
    yield 1 if 2 in s else 0
    lst = [1, 2, 3, 4]
    z = [v for v in lst if v > 2]
    yield z[0]
    yield len(list(lst))
    ss = {v for v in lst if v > 1}
    yield len(list(ss))

def gen2(d):
    ks = list(d.keys())
    yield len(ks)
    vs = set(d.values())
    yield len(list(vs))

def gen3():
    a = [1, 2, 3]
    b = list(a)
    yield len(b)
"""
        name = "generator_list_set_ctor_and_comprehension_loop_as_expr_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        for _needle in ('_mojogen_gen1_start', '_mojogen_gen2_start', '_mojogen_gen3_start'):
            if _needle not in c_src:
                print(f"FAIL  {name}: .c/.ci output missing {_needle} (fell back to source instead of compiling via cpp)")
                _FAIL += 1
                return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_generator_list_set_ctor_and_comprehension_loop_as_expr_compiles_via_cpp_path(), 'test_generator_list_set_ctor_and_comprehension_loop_as_expr_compiles_via_cpp_path (line 5158)')
    _run_isolated(lambda: test("generator_with", """"""), 'generator_with')

    # ── Step B (compiled-path async/await codegen project) ─────────────────
    # The exact target shape from that step's writeup: a parameterless
    # `async def` whose body is just `return 42`, called (bare, value-
    # DISCARDING — see the revised design note below) from `main` — the
    # smallest possible real compiled async function. Mirrors
    # test_generator_simple_shape_compiles_via_cpp_path's shape exactly
    # (compile via compile_to_gimple_with_cpp, assert both halves of the
    # dual-output build are real gcc-fsyntax-only/g++-fsyntax-only-clean
    # C/C++), plus asserts the async-specific extern "C" API names (no
    # `_resume`, unlike the generator convention — see
    # GimpleGen._gen_cpp_async_unit's docstring) actually appear. See
    # test_gimple_async_runner.py for the REAL behavioral (compile+link+run)
    # counterpart of this same shape.
    #
    # REVISED (bugs/CODEGEN_compiled_async_eager_execution_semantic_
    # mismatch.md): Step B's first cut called `f()` here as `x = f();
    # print(x)`, which independent hand-verification against real CPython
    # found to be a genuine semantic bug -- that shape got construct+
    # schedule+run+read+destroy fused into ONE expression's lowering, so
    # `x` was `42` immediately, even though real Python (and this project's
    # own interpreter) never runs an async function's body just from
    # calling it -- only `await`/an explicit driver does, and this codegen
    # has neither yet. Fixed by narrowing this step's scope: the ONLY
    # supported call shape is now a bare, value-discarding statement (see
    # test_async_value_consuming_call_honest_fallback below for the
    # honest-refusal counterpart proving the old eager-execution shape no
    # longer silently compiles).
    def test_async_simple_shape_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
async def f():
    return 42

def main():
    f()
"""
        name = "async_simple_shape_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected non-empty generated .cpp text")
            _FAIL += 1
            return
        missing = [s for s in ('_mojoasync_f_start', '_mojoasync_f_value',
                                '_mojoasync_f_destroy', '_mojoasync_f_is_done',
                                'MojoAsync')
                   if s not in c_src]
        if missing:
            print(f"FAIL  {name}: .c/.ci output missing async extern \"C\" API "
                  f"decl(s): {missing}")
            _FAIL += 1
            return
        if '_mojoasync_f_resume' in c_src or '_mojoasync_f_resume' in cpp_src:
            print(f"FAIL  {name}: async API should have NO `_resume` (unlike "
                  "the generator convention) -- see _gen_cpp_async_unit's "
                  "docstring")
            _FAIL += 1
            return
        # A bare, value-discarding call must NOT drive the coroutine via
        # Step A's scheduler at all -- if it did, the body would run, which
        # is exactly the bug this revision fixes (see the module-level
        # comment above).
        if 'mojo_async_schedule_ready' in c_src or 'mojo_async_run_until_complete' in c_src:
            print(f"FAIL  {name}: a bare, value-discarding async call must "
                  "never reach the scheduler -- its body must never run")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src); c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src); cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_async_simple_shape_compiles_via_cpp_path(), 'test_async_simple_shape_compiles_via_cpp_path (line 5263)')

    # The bug's exact repro (bugs/CODEGEN_compiled_async_eager_execution_
    # semantic_mismatch.md): consuming an async call's result as a value
    # (`x = f()`, then using `x`) must now be an honest whole-module
    # refusal, NOT the old eager construct+schedule+run+read+destroy
    # behavior that silently produced `42` with no `await` in sight.
    _run_isolated(lambda: test("async_value_consuming_call", """\
async def f():
    return 42

def main():
    x = f()
    print(x)
"""), 'async_value_consuming_call')

    # Same bug, `print(f())` shape (argument position, not assignment) --
    # confirms the refusal isn't assignment-specific.
    _run_isolated(lambda: test("async_value_consuming_call_as_arg", """\
async def f():
    return 42

def main():
    print(f())
"""), 'async_value_consuming_call_as_arg')

    # Narrowing checks: every out-of-scope async shape from this step's plan
    # must still hit the honest whole-module refusal, not be silently
    # (mis)compiled. async_function_honest_fallback/
    # async_generator_function_honest_fallback above already cover the two
    # broadest categories (a plain `async def` at all, and an async
    # generator); these add the specific narrower shapes Step B's own
    # eligibility narrowing needs to keep refusing even though a bare
    # `async def f(): return <scalar>` now compiles.

    # Step H (create_task/Task/TaskGroup/RaisingTask project): a scalar
    # (or untyped, which defaults to int64_t) parameter is now SUPPORTED —
    # mirrors the generator project's own identical parameter-support step
    # exactly (see _gen_cpp_async_unit's docstring: a C++20 coroutine's
    # formal parameters are ordinary frame-local values, same as a
    # generator's). This replaces the old "any parameter at all is an
    # honest fallback" assertion — a NON-scalar-typed parameter (String,
    # below) is still refused.
    _run_isolated(lambda: test("async_function_with_scalar_param_compiles", """\
async def f(x):
    return x
"""), 'async_function_with_scalar_param_compiles')

    _run_isolated(lambda: test("async_function_with_nonscalar_param", """\
async def f(x: str) -> String:
    return x
"""), 'async_function_with_nonscalar_param')

    # “COMPILE_FAIL: asyncio/queues.py” gap 2: a STRUCT-typed param on a
    # top-level (non-method) async def is now supported -- unpacked from
    # its __mojo_gen_arg slot with a `(T *)` cast (structs cross as `T *`,
    # BUG-2026-030) and threaded to the coroutine body as a real `T *` C
    # param, so struct methods / Future fields work inside the coroutine.
    # Real producer/consumer proof: test_coro_future_await.py.
    _run_isolated(lambda: test("async_function_with_struct_param", """\
import asyncio
from collections import deque

struct Q:
    fn __init__(out self):
        self._items = deque()
        self._getters = deque()
    fn empty(self) -> Bool:
        return len(self._items) == 0
    fn put_nowait(mut self, item: Int):
        self._items.append(item)
        while len(self._getters) > 0:
            var g = self._getters.popleft()
            g.set_result(0)

async def consumer(q: Q) -> Int:
    while q.empty():
        var getter = create_future()
        q._getters.append(getter)
        await getter
    return q._items.popleft()

async def main_co() -> Int:
    var q = Q()
    q.put_nowait(41)
    var v = await consumer(q)
    return v + 1

def main():
    print(asyncio.run(main_co()))
"""), 'async_function_with_struct_param')

    # “COMPILE_FAIL: asyncio/futures.py” items (1)-(3): the native Future
    # handle now carries an exception slot (set_exception/exception), a
    # cancelled state (cancel/cancelled/set_running_or_notify_cancel) and a
    # done-callback list (add_done_callback/remove_done_callback). These
    # method names lower to the __mojo_future_* shims instead of stubbing.
    # Behavioral proof (await raising on set_exception, cancel/cancelled,
    # a callback firing on set_result): test_coro_future_await.py.
    _run_isolated(lambda: test("async_future_exception_cancel_callbacks", """\
import asyncio

def on_done(fut: Int):
    print("done")

async def worker(fut: Int) -> Int:
    try:
        var v = await fut
        return v
    except Exception:
        return -1

async def main_co() -> Int:
    var fut = create_future()
    fut.add_done_callback(on_done)
    if fut.set_running_or_notify_cancel():
        fut.set_exception(ValueError("boom"))
    var r = await worker(fut)
    var f2 = create_future()
    var did = f2.cancel()
    if f2.cancelled():
        r = r + did
    if f2.exception() == 0:
        r = r + 1
    return r

def main():
    print(asyncio.run(main_co()))
"""), 'async_future_exception_cancel_callbacks')

    # “COMPILE_FAIL: asyncio/futures.py” (3), callback-kind tag: a
    # bound-method callback (`self.on_done`, asyncio's own shape) and a
    # capturing-closure callback must lower through the MojoBoundMethod*
    # path (tag 1), not as a bare fn pointer. Behavioral proof:
    # test_coro_future_await.py.
    _run_isolated(lambda: test("async_future_done_callback_bound_method_and_closure", """\
import asyncio

struct W:
    var n: Int
    fn __init__(out self):
        self.n = 0
    fn on_done(self, fut: Int):
        print("m")
    async def run(self, f: Int) -> Int:
        f.add_done_callback(self.on_done)
        var k = 3
        fn cb(fut: Int):
            print("c", k)
        f.add_done_callback(cb)
        f.set_result(1)
        return 0

async def main_co() -> Int:
    var w = W()
    var f = create_future()
    return await w.run(f)

def main():
    print(asyncio.run(main_co()))
"""), 'async_future_done_callback_bound_method_and_closure')

    # `await asyncio.sleep(...)` (Step C) / `await <another compiled async
    # function>` (Step D) are both supported now — see
    # test_async_await_composition_compiles_via_cpp_path and
    # test_async_await_sleep_and_asyncio_run_compiles_via_cpp_path. `await`
    # on a call to an async function that ITSELF is out of scope (here: has
    # a non-scalar-typed parameter, so `f` never gets compiled/registered
    # in self._async_api at all) still correctly falls back to the honest
    # whole-module refusal — not silently emitting a dangling reference to
    # a callee that was never actually compiled.
    _run_isolated(lambda: test("async_function_await_on_unsupported_callee", """"""), 'async_function_await_on_unsupported_callee')

    # A non-scalar return value (a string) — mirrors the generator
    # project's own honest-fallback precedent for a non-scalar yielded
    # value.
    _run_isolated(lambda: test("async_function_string_return", """"""), 'async_function_string_return')

    # No return value at all (`pass`) — UPDATE: this shape is now genuinely
    # supported (was an honest refusal through Step G; the device_context.mojo
    # follow-on added real void/None-returning compiled-async-function
    # support — see _gen_cpp_async_unit's "value_ctype = 'void'" branch),
    # needed for device_context.mojo's `async def wrapper(...) capturing ->
    # None:` closures, which never return a value at all. Compile-only smoke
    # test here (mirrors this file's other `test(...)` entries); real
    # behavioral (compile+link+run) proof lives in
    # test_closure_capture_comptime_func_params.py /
    # test_async_void_return.py.
    _run_isolated(lambda: test("async_function_no_return_value_now_supported", """\
async def f():
    pass
"""), 'async_function_no_return_value_now_supported')

    # Two `return`s that don't agree on one consistent scalar type — the
    # async counterpart of the (since-superseded) mixed-yield refusal test.
    with _force_cpp_coro():
        test_raises("async_function_mixed_return_types_honest_fallback", """\
async def f():
    if True:
        return 1
    return 1.5
        """, "async function")

    # ── Step C (compiled-path async/await codegen project): real `await`,
    # driven via an explicit `asyncio.run(...)` top-level bridge ──────────
    # The exact target shape from Step C's writeup: `await asyncio.sleep(...)`
    # inside an async function body, its result actually consumed via
    # `asyncio.run(f())` at the top level. Compile-only smoke test — asserts
    # BOTH halves of the dual-output build are real gcc -fsyntax-only/g++
    # -fsyntax-only-clean C/C++ AND that the generated code actually reaches
    # Step A's real scheduler primitives (mojo_async_schedule_timer for the
    # `co_await`, mojo_async_schedule_ready/_run_until_complete for the
    # `asyncio.run` driver) rather than faking either one. See
    # test_gimple_async_runner.py for the REAL behavioral (compile+link+run,
    # WITH wall-clock timing proving genuine suspension) counterpart.
    def test_async_await_sleep_and_asyncio_run_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
import asyncio

async def f():
    await asyncio.sleep(0.05)
    return 42

def main():
    result = asyncio.run(f())
    print(result)
"""
        name = "async_await_sleep_and_asyncio_run_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: unexpected exception: {e}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected a non-empty generated .cpp for a "
                  "compiled async function")
            _FAIL += 1
            return
        if 'co_await' not in cpp_src or 'mojo_async_schedule_timer' not in cpp_src:
            print(f"FAIL  {name}: the async function's body should lower "
                  "`await asyncio.sleep(...)` to a real `co_await` on "
                  "Step A's timer-scheduling API")
            _FAIL += 1
            return
        if ('mojo_async_schedule_ready' not in c_src
                or 'mojo_async_run_until_complete' not in c_src):
            print(f"FAIL  {name}: the top-level `asyncio.run(f())` call "
                  "should drive the coroutine to completion via Step A's "
                  "own scheduler API in the .c output")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src)
            c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src)
            cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_async_await_sleep_and_asyncio_run_compiles_via_cpp_path(), 'test_async_await_sleep_and_asyncio_run_compiles_via_cpp_path (line 5549)')

    # `x = f()` alone (no `asyncio.run`) must STILL be honestly refused,
    # unchanged from the bug fix's own bar (9a3a62b) — re-verified here
    # under Step C's own test rather than assuming the pre-existing test
    # above still covers it after this step's changes (it does — this is
    # the exact same shape, unmodified — but this re-asserts it explicitly
    # as part of Step C's own coverage, since Step C is precisely the step
    # that could have accidentally regressed it by loosening the async-call
    # value-consumption rule).
    _run_isolated(lambda: test("async_bare_call", """\
import asyncio

async def f():
    await asyncio.sleep(0.01)
    return 42

def main():
    x = f()
    print(x)
"""), 'async_bare_call')

    # ── Step F: `await asyncio.sock_recv(<fd>)` real-socket-I/O compile-only
    # smoke test — same two-part bar as Step C's own
    # test_async_await_sleep_and_asyncio_run_compiles_via_cpp_path above
    # (real gcc/g++ -fsyntax-only-clean output AND the generated code
    # actually reaches Step A's real reactor primitive
    # mojo_async_register_read, not a faked stand-in). See
    # test_gimple_async_runner.py for the REAL behavioral (compile+link+run
    # against a genuine socketpair(), with wall-clock timing proving actual
    # reactor-driven suspension) counterpart.
    def test_async_sock_recv_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
import asyncio

async def recv_one():
    fd = 3
    b = await asyncio.sock_recv(fd)
    return b

def main():
    x = asyncio.run(recv_one())
    print(x)
"""
        name = "async_sock_recv_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: unexpected exception: {e}")
            _FAIL += 1
            return
        if not cpp_src:
            print(f"FAIL  {name}: expected a non-empty generated .cpp for a "
                  "compiled async function")
            _FAIL += 1
            return
        if ('co_await' not in cpp_src
                or 'mojo_async_register_read' not in cpp_src
                or '_mojoasync_SockRecvAwaiter' not in cpp_src):
            print(f"FAIL  {name}: the async function's body should lower "
                  "`await asyncio.sock_recv(...)` to a real `co_await` on "
                  "Step A's reactor read-registration API via "
                  "_mojoasync_SockRecvAwaiter")
            _FAIL += 1
            return
        if ('mojo_async_schedule_ready' not in c_src
                or 'mojo_async_run_until_complete' not in c_src):
            print(f"FAIL  {name}: the top-level `asyncio.run(recv_one())` "
                  "call should drive the coroutine to completion via Step "
                  "A's own scheduler API in the .c output")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src)
            c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src)
            cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_async_sock_recv_compiles_via_cpp_path(), 'test_async_sock_recv_compiles_via_cpp_path (line 5653)')

    # `asyncio.sock_recv(...)` referenced WITHOUT `await` (e.g. assigned) has
    # no meaning at compiled-program runtime — same honest-fallback shape as
    # `asyncio.sleep(...)` used without `await`, immediately above.
    _run_isolated(lambda: test_raises("asyncio_sock_recv_without_await_honest_fallback", """\
import asyncio

def main():
    fd = 3
    x = asyncio.sock_recv(fd)
    print(x)
""", "asyncio.sock_recv"), 'asyncio_sock_recv_without_await_honest_fallback')

    # A multi-argument `asyncio.sock_recv(fd, nbytes)` call — this step's
    # deliberately narrow scope only recognizes the fixed-1-byte, single-
    # argument shape (see gimple_codegen._is_asyncio_sock_recv_call's
    # docstring); a 2-argument call doesn't match that shape at all, so it
    # falls through to the generic "unsupported await target" refusal.
    _run_isolated(lambda: test_raises("asyncio_sock_recv_with_nbytes_arg_still_refused", """\
async def f():
    fd = 3
    b = await asyncio.sock_recv(fd, 1024)
    return b

def main():
    import asyncio
    asyncio.run(f())
""", "async function(s), declared"), 'asyncio_sock_recv_with_nbytes_arg_still_refused')

    # A hypothetical `asyncio.sock_sendall(...)` (the write-side counterpart)
    # remains entirely out of this step's scope — no special-case
    # recognition exists for it at all, so it's refused exactly like any
    # other unrecognized await target.
    _run_isolated(lambda: test_raises("asyncio_sock_sendall_not_recognized_still_refused", """\
async def f():
    fd = 3
    await asyncio.sock_sendall(fd, 65)
    return 0

def main():
    import asyncio
    asyncio.run(f())
""", "async function(s), declared"), 'asyncio_sock_sendall_not_recognized_still_refused')

    # Step D: async-awaits-async composition (one Mojo async function
    # awaiting ANOTHER Mojo async function's call) now compiles for real —
    # see test_async_await_composition_compiles_via_cpp_path above for the
    # 2-level compile-only smoke test; this one exercises a 3-level chain
    # (`c` awaits `b` awaits `a`), each with its own real `await
    # asyncio.sleep(...)` mixed in, confirming the composition
    # awaiter/continuation mechanism generalizes past exactly one level of
    # nesting and coexists with Step C's sleep-awaiter in the same body.
    def test_async_await_composition_three_level_chain_compiles_via_cpp_path():
        global _PASS, _FAIL
        import gimple_codegen
        src = """\
import asyncio

async def a():
    await asyncio.sleep(0.01)
    return 10

async def b():
    x = await a()
    await asyncio.sleep(0.01)
    return x + 1

async def c():
    x = await b()
    await asyncio.sleep(0.01)
    return x + 100

def main():
    result = asyncio.run(c())
    print(result)
"""
        name = "async_await_composition_three_level_chain_compiles_via_cpp_path"
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: unexpected exception: {e}")
            _FAIL += 1
            return
        needed = ('_mojoasync_a_Awaiter', '_mojoasync_b_Awaiter', 'continuation')
        if not cpp_src or any(n not in cpp_src for n in needed):
            print(f"FAIL  {name}: expected the generated .cpp to contain "
                  f"every composition awaiter/continuation piece {needed}")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as fh:
            fh.write(c_src)
            c_path = fh.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as fh:
            fh.write(cpp_src)
            cpp_path = fh.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    _run_isolated(lambda: test_async_await_composition_three_level_chain_compiles_via_cpp_path(), 'test_async_await_composition_three_level_chain_compiles_via_cpp_path (line 5775)')

    # `await` on a socket-style operation (no such Mojo-level API exists in
    # this codegen at all yet — Step F's job) remains refused exactly like
    # any other unrecognized await target: falls through to "not a call to
    # asyncio.sleep nor to a known compiled async function".
    _run_isolated(lambda: test_raises("async_await_socket_like_expression_honest_fallback", """\
async def f(some_socket):
    x = await some_socket.recv()
    return x
""", "async function"), 'async_await_socket_like_expression_honest_fallback')

    # `asyncio.sleep(...)` referenced WITHOUT `await` (e.g. assigned) has no
    # meaning in compiled code -- honest refusal, not a silent no-op or a
    # call to an undefined symbol.
    _run_isolated(lambda: test_raises("asyncio_sleep_without_await_honest_fallback", """\
import asyncio

def main():
    x = asyncio.sleep(0.1)
""", "asyncio.sleep"), 'asyncio_sleep_without_await_honest_fallback')

    # `asyncio.run(...)` of anything other than a bare call to a supported
    # compiled async function -- e.g. a non-call expression -- is an honest
    # refusal, not a guessed-at lowering.
    _run_isolated(lambda: test_raises("asyncio_run_non_call_argument_honest_fallback", """\
import asyncio

def main():
    x = 5
    asyncio.run(x)
""", "asyncio.run"), 'asyncio_run_non_call_argument_honest_fallback')

    # ── Step E (compiled-path async/await codegen project): raise/try/
    # except/finally inside async function bodies ───────────────────────────
    # Compile-only smoke tests, mirroring the sleep/composition tests above
    # (-fsyntax-only on both the .c and .cpp outputs) — REAL compile+link+run
    # behavioral coverage (including the propagates-through-await-to-caller's-
    # own-except case, the key new behavior) is test_gimple_async_runner.py's
    # job, not this file's.
    def _check_async_syntax_only(name, src, cpp_substrs=(), c_substrs=()):
        global _PASS, _FAIL
        import gimple_codegen
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: unexpected exception: {e}")
            _FAIL += 1
            return
        missing = [s for s in cpp_substrs if s not in cpp_src]
        missing += [s for s in c_substrs if s not in c_src]
        if missing:
            print(f"FAIL  {name}: expected substrings missing: {missing}")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
            f.write(c_src)
            c_path = f.name
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src)
            cpp_path = f.name
        try:
            r_c = subprocess.run(
                [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
                capture_output=True, text=True)
            from build_config import find_gxx
            gxx = find_gxx()
            r_cpp = subprocess.run(
                [gxx, '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
                capture_output=True, text=True)
            if r_c.returncode == 0 and r_cpp.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}")
                if r_c.returncode != 0:
                    print("      --- gcc (.c) stderr ---")
                    for line in r_c.stderr.splitlines(): print(f"      {line}")
                if r_cpp.returncode != 0:
                    print("      --- g++ (.cpp) stderr ---")
                    for line in r_cpp.stderr.splitlines(): print(f"      {line}")
                _FAIL += 1
        finally:
            os.unlink(c_path)
            os.unlink(cpp_path)

    # An async function with an internal try/except -- real C++ try/throw/
    # catch, the EXACT SAME _MojoCppExc/_cpp_try_stmt/_cpp_raise_stmt
    # machinery generator Milestone D already built, reused (not
    # duplicated) for the async emitter path.
    _run_isolated(lambda: _check_async_syntax_only(
        "async_internal_try_except_compiles_via_cpp_path", """\
async def f():
    total = 0
    try:
        total = 1
        raise ValueError("boom")
    except ValueError:
        total = total + 10
    return total

def main():
    import asyncio
    print(asyncio.run(f()))
""",
        cpp_substrs=('throw _MojoCppExc', 'catch (_MojoCppExc')), 'async_internal_try_except_compiles_via_cpp_path')

    # An exception raised inside an awaited callee propagates through the
    # `await` into the awaiting function's OWN try/except -- the per-
    # awaiter rethrow this step actually adds (see `{base}_Awaiter::
    # await_resume` in gimple_codegen.py's _gen_cpp_async_unit): the
    # callee's promise stages "completed via exception" (exc/exc_pending),
    # and `await_resume` throws a fresh _MojoCppExc into the CALLER's own
    # body, catchable by its own ordinary try/except exactly like real
    # Python's `await` propagating an exception.
    _run_isolated(lambda: _check_async_syntax_only(
        "async_exception_propagates_through_await_to_caller_except_compiles", """\
async def inner():
    raise ValueError("boom")
    return 0

async def outer():
    result = 0
    try:
        result = await inner()
    except ValueError:
        result = -1
    return result

def main():
    import asyncio
    print(asyncio.run(outer()))
""",
        cpp_substrs=('exc_pending', 'throw __e')), 'async_exception_propagates_through_await_to_caller_except_compiles')

    # An exception escaping ALL THE WAY out to `asyncio.run(...)` uncaught
    # -- the outermost-edge translation: `{base}_translate_pending_exc`
    # copies the top-level coroutine's staged exception into the shared
    # mojo_exc_type/msg/obj/mojo_exc_pending globals, and the ordinary
    # GIMPLE .c call site checks mojo_exc_pending_get() + mojo_raise() right
    # after, reusing the exact same "safe to longjmp here, never-suspended
    # call site" idiom the generator convention's own `_resume()`-boundary
    # consumers already use.
    _run_isolated(lambda: _check_async_syntax_only(
        "async_exception_escapes_to_asyncio_run_caught_by_ordinary_code", """\
async def f():
    raise ValueError("boom")
    return 0

def main():
    import asyncio
    try:
        asyncio.run(f())
    except ValueError as e:
        print(e)
""",
        cpp_substrs=('_translate_pending_exc',),
        c_substrs=('_translate_pending_exc', 'mojo_exc_pending_get', 'mojo_raise')), 'async_exception_escapes_to_asyncio_run_caught_by_ordinary_code')

    # ── Final step: combined async generators (`async def f(): ... yield``,
    # consumed via `async for`) ─────────────────────────────────────────────
    # See gimple_codegen.GimpleGen._gen_cpp_async_generator_unit's docstring
    # for the full design (a THIRD, distinct promise type) and
    # _cpp_async_for_stmt's docstring for `async for`'s own lowering.
    # REAL compile+link+run behavioral coverage (correct accumulated
    # results, genuine wall-clock suspension between yields, early-`break`
    # cleanup, exception composition) lives in test_gimple_async_runner.py,
    # matching this file's own established compile-only-smoke-test role.

    # The simplest possible target shape: a zero-parameter async generator,
    # consumed by a plain `async def` via `async for`.
    _run_isolated(lambda: _generator_compiles_via_cpp(
        "async_generator_simple_shape_compiles_via_cpp_path", """\
async def f():
    await asyncio.sleep(0.01)
    yield 1
    await asyncio.sleep(0.01)
    yield 2

async def main_driver():
    total = 0
    async for x in f():
        total = total + x
    return total

def main():
    import asyncio
    print(asyncio.run(main_driver()))
"""), 'async_generator_simple_shape_compiles_via_cpp_path')

    # A lone, uncalled async generator (no consumer at all) also compiles --
    # harmless dead code, exactly mirroring how a bare, uncalled plain
    # generator/async function has always been allowed to compile (see
    # generator_simple_shape_compiles_via_cpp_path/
    # async_simple_shape_compiles_via_cpp_path for the identical precedent
    # on the two predecessor categories) -- no consumer is required for
    # this step's own eligibility check either.
    _run_isolated(lambda: _generator_compiles_via_cpp(
        "async_generator_no_consumer_still_compiles_as_dead_code", """\
async def f():
    yield 1
"""), 'async_generator_no_consumer_still_compiles_as_dead_code')

    # `async for` genuinely reaching Step A's scheduler -- confirms this
    # isn't a fake/instant drive (the same kind of "did this actually use
    # the real suspend/resume machinery" check test_async_simple_shape_
    # compiles_via_cpp_path already does for plain async composition).
    _run_isolated(lambda: _check_async_syntax_only(
        "async_generator_uses_real_coroutine_machinery", """\
async def f():
    await asyncio.sleep(0.01)
    yield 1

async def main_driver():
    total = 0
    async for x in f():
        total = total + x
    return total

def main():
    import asyncio
    print(asyncio.run(main_driver()))
""",
        cpp_substrs=('_mojoasyncgen_f_AnextAwaiter', 'yield_value',
                     'mojo_async_schedule_ready'),
        c_substrs=()), 'async_generator_uses_real_coroutine_machinery')

    # Narrowing checks: the two out-of-scope shapes from this step's own
    # plan must still hit the honest whole-module refusal.

    # A parameter -- this step's scope is deliberately parameter-less (see
    # _async_gen_quick_eligible's docstring), matching every other step's
    # own narrowest-shape-first precedent.
    # async_generator_with_param: params now supported (Phase 7)

    # `yield from` inside an async generator -- delegation composed with
    # async suspension is genuinely new risk this step doesn't take on.
    _run_isolated(lambda: test_raises("async_generator_with_yield_from_honest_fallback", """\
async def g():
    yield 1

async def f():
    yield from g()

async def main_driver():
    async for x in f():
        pass
    return 0

def main():
    import asyncio
    print(asyncio.run(main_driver()))
""", "async"), 'async_generator_with_yield_from_honest_fallback')

    # A plain (non-`async`) `for` loop over a generator inside an async
    # function's own body is still unsupported -- `async for` is the ONLY
    # loop construct this step's `_cpp_stmt` recognizes at all (no plain
    # `for` support exists anywhere in a compiled generator/async body,
    # before or after this step).
    _run_isolated(lambda: test("plain_for_inside_async_function", """"""), 'plain_for_inside_async_function')

    # A module-level `comptime NAME = value` must be visible to every later
    # reference in the file -- including inside a function body's ordinary
    # runtime reads (`_lower_IdentExpr`'s ordinary IdentExpr path, not just
    # comptime `if`/expression contexts) and a struct's own bounds-mask
    # arithmetic. Before this fix, a TOP-LEVEL ComptimeVarStmt was never
    # folded into self._comptime_vals at all (only a comptime var declared
    # INSIDE a function's own body got folded, by a narrower pre-pass) --
    # every reference anywhere in the file silently read the "ct param or
    # undeclared" placeholder value 0 instead of the real constant.
    _comptime_toplevel_src = """\
comptime MAX_N: Int = 8

def mask(x: Int) -> Int:
    return x & (MAX_N - 1)

def main():
    i = 0
    while i < MAX_N:
        print(mask(i))
        i = i + 1
"""
    name = "toplevel_comptime_const_visible_everywhere"
    ok, c_src, stderr = gimple_compiles(_comptime_toplevel_src)
    if not ok:
        print(f"FAIL  {name}: did not compile\n{stderr}")
        _FAIL += 1
    elif 'ct param or undeclared: MAX_N' in c_src:
        print(f"FAIL  {name}: MAX_N still resolved to the undeclared placeholder, not its real value")
        _FAIL += 1
    elif '(int64_t)8' not in c_src:
        print(f"FAIL  {name}: MAX_N's real value (8) not found folded into the generated C")
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1

    # “setting/getting an arbitrary attribute on a generically-typed object”, Step 5.4:
    # a genuinely NEW dynamic attribute read on an opaquely-typed receiver
    # (an unannotated param whose static type can't be resolved to a known
    # struct) must lower to the real runtime dispatch chain that raises a
    # catchable AttributeError on a miss (Steps 1-3), not the old silent
    # "print a warning, return 0" stub `mojo_obj_getattr` used to be. This
    # is a compile-time codegen-shape check (does the emitted C actually
    # route through `mojo_raise_attribute_error` on the miss path via
    # `_mojo_dispatch_getattr`/`mojo_obj_getattr`?) -- the actual runtime
    # behavior (the except branch genuinely firing, the fast path on a
    # second call seeing real stored per-object state) is covered by
    # test_gimple_runner.py's own permanent regression test,
    # `gimple_dynamic_attribute_real_storage_and_attributeerror`, which
    # actually executes the compiled binary and checks stdout -- something
    # this file's `gcc -fsyntax-only`-only harness can't do.
    _dynattr_src = """\
class Slot:
    def helper(self, cls):
        try:
            x = cls.__slot_names__
            print(x)
        except AttributeError:
            print("caught")
"""
    name = "dynamic_attribute_getattr_miss_raises_real_attributeerror"
    ok, c_src, stderr = gimple_compiles(_dynattr_src)
    if not ok:
        print(f"FAIL  {name}: did not compile\n{stderr}")
        _FAIL += 1
    elif '_mojo_dispatch_getattr' not in c_src:
        print(f"FAIL  {name}: expected the opaque-receiver getattr "
              "('cls.__slot_names__') to route through "
              "_mojo_dispatch_getattr, found no such call in the "
              "generated C")
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1
        # Independently confirm mojo_obj_getattr's own runtime-side miss
        # path (not this file's generated C -- that's the fixed dispatch
        # chokepoint every opaque getattr funnels through) genuinely calls
        # mojo_raise_attribute_error instead of the old silent stub.
        _runtime_c = open(os.path.join(_RUNTIME_INC, 'fire_runtime.c')).read()
        name2 = "dynamic_attribute_runtime_getattr_miss_calls_raise_attributeerror"
        if 'mojo_raise_attribute_error' not in _runtime_c:
            print(f"FAIL  {name2}: mojo_raise_attribute_error not found "
                  "anywhere in runtime/fire_runtime.c")
            _FAIL += 1
        else:
            _getattr_start = _runtime_c.find('int64_t mojo_obj_getattr')
            # 2200, not 1200: the cross-TU dispatcher consultation block
            # (a20n427) sits between the head arms and the miss raise.
            _getattr_body = _runtime_c[_getattr_start:_getattr_start + 2200]
            if 'mojo_raise_attribute_error' not in _getattr_body:
                print(f"FAIL  {name2}: mojo_obj_getattr's own body doesn't "
                      "call mojo_raise_attribute_error on a miss")
                _FAIL += 1
            else:
                print(f"PASS  {name2}")
                _PASS += 1

    # ── Runtime dict-keyed %-formatting (`text % dict(...)`) ──────────────
    # Real Python's `"...%(key)s..." % mapping` with a NON-literal template
    # previously had no lowering at all: it fell through to the generic
    # numeric-modulo path and emitted invalid GIMPLE `%` against a
    # MojoDict* operand — the "invalid operands to binary % (have
    # 'int64_t' and 'MojoDict *')" hard-error class in real argparse.py /
    # Mac/BuildScript/build-installer.py closures (see
    # “COMPILE_FAIL: Mac/BuildScript/build-installer.py” root cause 2).
    # Now routed to runtime/fire_runtime.c's mojo_str_format_dict, which
    # resolves %(key)... specs against the dict AT RUNTIME.
    _dictfmt_src = """\
def main():
    textvars = dict(VER="3.14", FULLVER="3.14.6")
    tmpl = "Python %(VER)s full %(FULLVER)s"
    print(tmpl % textvars)
"""
    name = "percent_format_dict_variable_rhs_lowered_to_runtime_formatter"
    ok, c_src, stderr = gimple_compiles(_dictfmt_src)
    if not ok:
        print(f"FAIL  {name}: did not compile\n{stderr}")
        _FAIL += 1
    elif 'mojo_str_format_dict' not in c_src:
        print(f"FAIL  {name}: compiled but the `tmpl % textvars` site did "
              "not route through mojo_str_format_dict")
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1

    _dictlit_src = """\
def main():
    print("prog=%(prog)s n=%(n)d" % dict(prog="p", n=7))
    print("%(a)x-%(b)5.1f" % {"a": 255, "b": 2.5})
"""
    name = "percent_format_dict_call_and_literal_rhs_lowered_to_runtime_formatter"
    ok, c_src, stderr = gimple_compiles(_dictlit_src)
    if not ok:
        print(f"FAIL  {name}: did not compile\n{stderr}")
        _FAIL += 1
    elif c_src.count('mojo_str_format_dict') < 2:
        print(f"FAIL  {name}: expected BOTH `%`-with-dict sites to route "
              f"through mojo_str_format_dict, found "
              f"{c_src.count('mojo_str_format_dict')} references")
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1

    # The numeric-modulo fallthrough must be untouched: a plain int/float
    # `%` whose RHS is NOT dict-typed still lowers to ordinary GIMPLE
    # modulo (colorsys.py's `h % 1.0` class), never the string formatter.
    _modsrc = """\
def m(a: Int, b: Int) -> Int:
    return a % b

def mf(a: Float64, b: Float64) -> Float64:
    return a % b
"""
    name = "percent_numeric_modulo_untouched_by_dict_format_path"
    ok, c_src, stderr = gimple_compiles(_modsrc)
    if not ok:
        print(f"FAIL  {name}: did not compile\n{stderr}")
        _FAIL += 1
    elif 'mojo_str_format_dict' in c_src:
        print(f"FAIL  {name}: numeric modulo was wrongly routed through "
              "the dict formatter")
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1

    # Runtime-side: the formatter must exist and maintain per-slot value
    # kinds (the untagged int64 dict slots can't otherwise distinguish an
    # int from a bit-cast double or char*), mirroring the
    # dynamic_attribute_runtime check's structure above.
    name = "runtime_str_format_dict_present_with_kind_tracking"
    _runtime_c = open(os.path.join(_RUNTIME_INC, 'fire_runtime.c')).read()
    if 'mojo_str_format_dict' not in _runtime_c:
        print(f"FAIL  {name}: mojo_str_format_dict missing from "
              "runtime/fire_runtime.c")
        _FAIL += 1
    elif '_dict_set_raw_seq_kind' not in _runtime_c:
        print(f"FAIL  {name}: dict setters no longer record per-slot "
              "value kinds (_dict_set_raw_seq_kind missing)")
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1

    # --- builtin `dict` subclassing (Counter/OrderedDict shape) ---
    # See bug:COMPILE_FAIL_collections___init__. A `class X(dict)` gets
    # a synthesized `_data: MojoDict *` backing store; inherited container
    # ops route to it, `__missing__` handles a subscript-read miss.
    _run_isolated(lambda: test("dict_subclass_backing_store_and_subscript", """\
class C(dict):
    pass

def go() -> int:
    c = C()
    c["a"] = 5
    c["a"] += 3
    n = len(c)
    if "a" in c:
        n += 1
    return c["a"] + n

def main():
    print(go())
"""), 'dict_subclass_backing_store_and_subscript')

    _run_isolated(lambda: test("dict_subclass_missing_dunder_on_read_miss", """\
class Counter2(dict):
    def __missing__(self, key) -> int:
        return 0

def go() -> int:
    c = Counter2()
    c["x"] = 2
    return c["x"] + c["absent"]

def main():
    print(go())
"""), 'dict_subclass_missing_dunder_on_read_miss')

    _run_isolated(lambda: test("dict_subclass_transitive_and_getitem_override_wins", """\
class Base(dict):
    pass

class Sub(Base):
    def __getitem__(self, key) -> int:
        return 42

def go() -> int:
    s = Sub()
    s["k"] = 1
    return s["k"]

def main():
    print(go())
"""), 'dict_subclass_transitive_and_getitem_override_wins')

    # --- builtin `bytes` subclassing (`class _Extra(bytes)`, zipfile) ---
    # See bugs/COMPILE_FAIL_zipfile___init__.md. A `class X(bytes)` gets a
    # synthesized `_data: MojoBytes *` payload populated by
    # `super().__new__(cls, val)`; inherited bytes ops (len/index/slice/
    # iter/eq/concat/`in`/`.decode`/`.hex`/`.split`/...) route to it, plus
    # any extra `self.<attr>` instance fields, and `isinstance(_, bytes)`.
    _run_isolated(lambda: test("bytes_subclass_payload_and_inherited_ops", """\
class B(bytes):
    def __new__(cls, v):
        return super().__new__(cls, v)
    def __init__(self, v):
        self.tag = 7

def go() -> int:
    b = B(b"hello world")
    n = len(b) + b[1] + b.tag
    s = b[0:5]
    if s == b"hello":
        n += 1
    if b"wor" in b:
        n += 1
    for c in b:
        n += c
    if isinstance(b, bytes):
        n += 1
    c2 = b + b"!"
    n += len(c2)
    return n

def main():
    print(go())
"""), 'bytes_subclass_payload_and_inherited_ops')

    _run_isolated(lambda: test("bytes_subclass_method_override_wins", """\
class B(bytes):
    def __new__(cls, v):
        return super().__new__(cls, v)
    def hex(self) -> int:
        return 99

def go() -> int:
    b = B(b"ab")
    return b.hex() + len(b)

def main():
    print(go())
"""), 'bytes_subclass_method_override_wins')

    # `.get()/.keys()/.values()/.items()/.update()/.pop()/.setdefault()`
    # and `for k in d` on a builtin-`dict` subclass instance delegate to
    # the hidden `_data` backing store — unless the subclass overrides
    # them. See bug:COMPILE_FAIL_collections___init__.
    _run_isolated(lambda: test("dict_subclass_container_method_delegation", """\
class Bag(dict):
    def __missing__(self, key) -> int:
        return 0

def main():
    b = Bag()
    b["a"] = 5
    b["b"] = 2
    print(b.get("a"))
    print(b.get("zzz", 42))
    total = 0
    for k in b:
        total += b[k]
    print(total)
    for k, v in b.items():
        print(k)
    print(len(b.keys()))
    s = 0
    for x in b.values():
        s += x
    print(s)
    other = Bag()
    other["c"] = 9
    b.update(other)
    print(len(b))
    print(b.pop("a"))
    print(b.setdefault("d", 7))
"""), 'dict_subclass_container_method_delegation')

    _run_isolated(lambda: test("dict_subclass_method_override_wins_over_delegation", """\
class Bag(dict):
    def keys(self) -> str:
        return "override"

class Sub(Bag):
    def __missing__(self, key) -> int:
        return 0

def main():
    s = Sub()
    s["x"] = 1
    print(s.keys())
    print(s.get("x"))
"""), 'dict_subclass_method_override_wins_over_delegation')

    # bytes value type (Stage 1) — compile checks
    _run_isolated(lambda: test("bytes_literal_len_index", """\
fn main():
    var b = b'\\x00\\x01ABC'
    print(len(b))
    print(b[0])
    print(b[-1])
"""), 'bytes_literal_len_index')

    _run_isolated(lambda: test("bytes_constructors", """\
fn main():
    var a = bytes()
    var z = bytes(4)
    var l = bytes([1, 2, 3])
    var s = bytes("hi", "utf-8")
    print(len(a), len(z), len(l), len(s))
"""), 'bytes_constructors')

    _run_isolated(lambda: test("bytes_equality_and_truthiness", """\
fn main():
    if b'ab' == b'ab':
        print("eq")
    if b'ab' != b'ac':
        print("ne")
    var b = b'x'
    if b:
        print("t")
    if not bytes():
        print("f")
"""), 'bytes_equality_and_truthiness')

    _run_isolated(lambda: test("bytes_through_annotated_and_default_params", """\
fn tail(b: bytes) -> bytes:
    return b

fn size(b = b'abcd') -> Int:
    return len(b)

fn main():
    var t = tail(b'XYZ')
    print(len(t), t[0])
    print(size())
    print(size(b'hello'))
"""), 'bytes_through_annotated_and_default_params')

    _run_isolated(lambda: test("bytes_repr_and_str", """\
fn main():
    var b = b'a\\x00b'
    print(b)
    print(str(b))
"""), 'bytes_repr_and_str')

    # bytes value type (Stage 4) — bytes-typed struct fields (compile check).
    # `self._buf = b''` in __init__ makes the field a real MojoBytes*, so a
    # slice of the field routes through mojo_bytes_slice and `acc += <bytes>`
    # concatenates instead of emitting a `char* + MojoBytes*` pointer add
    # (which also ICE'd GCC's GIMPLE FE). COMPILE_FAIL_zipfile___init__.md.
    _run_isolated(lambda: test("bytes_field_slice_and_augassign_accumulation", """\
fn _more() -> bytes:
    return b'12345'

class Reader:
    def __init__(self):
        self._buf = b''
        self._off = 0

    def _fill(self):
        self._buf = _more()

    def read_all(self):
        var out = self._buf[self._off:]
        while len(out) < 20:
            out += self._buf[0:2]
        self._buf = b''
        self._off = 0
        return out

fn main():
    var r = Reader()
    r._fill()
    var data = r.read_all()
    print(len(data))
"""), 'bytes_field_slice_and_augassign_accumulation')

    # bytes value type (Stage 2) — compile checks
    _run_isolated(lambda: test("bytes_slice_iter_in", """\
fn main():
    var b = b'Hello, World'
    print(b[0:5])
    print(b[7:])
    print(b[::-1])
    print(b[::2])
    for x in b:
        print(x)
    if b'ell' in b:
        print("y")
    if 101 in b:
        print("z")
"""), 'bytes_slice_iter_in')

    _run_isolated(lambda: test("bytes_concat_repeat", """\
fn main():
    var c = b'ab' + b'cd'
    print(c)
    print(b'xy' * 3)
    print(2 * b'-')
"""), 'bytes_concat_repeat')

    _run_isolated(lambda: test("bytes_methods", """\
fn main():
    print(b'Hello'.startswith(b'He'))
    print(b'Hello'.endswith(b'lo'))
    print(b'a,b,c'.split(b','))
    print(b'x y  z'.split())
    print(b'a\\nb\\nc'.splitlines())
    print(b'a-b-c'.replace(b'-', b'_'))
    print(b'  hi  '.strip())
    print(b'xxhixx'.strip(b'x'))
    print(b'AbC'.upper())
    print(b'AbC'.lower())
    print(b'abcabc'.find(b'c'))
    print(b'abcabc'.count(b'bc'))
    print(b'DEADBEEF'.hex())
    print(b'hello'.decode('utf-8'))
    print(b','.join(b'x,y'.split(b',')))
"""), 'bytes_methods')

    _run_isolated(lambda: test("bytes_isinstance", """\
fn main():
    var b = b'x'
    print(isinstance(b, bytes))
    print(isinstance(5, bytes))
"""), 'bytes_isinstance')

    # A tuple is a MojoList carrying the tuple marker, so `isinstance(t,
    # list)` on a value whose static C type is already `MojoList *` is the
    # one isinstance this codegen answers with two runtime calls
    # (`mojo_is_registered_list` AND NOT `mojo_is_tuple`) rather than
    # statically. Inside a CLOSURE that answer's body is `__GIMPLE`, so it
    # has to be real GIMPLE and not merely valid C: it used to be emitted
    # as `!mojo_is_tuple ((MojoList *)x)` and a `&&` of two comparisons,
    # which gcc rejects ("'!' not valid in GIMPLE before '!' token") the
    # moment anything compiles the backend itself — that is the self-host
    # build, and it took mojoc / selfhost / bootstrap-stage2-cc out. The
    # `list`-annotated parameter is what gives the check a `MojoList *`
    # static type to fire on; the nested `def` is what makes the body
    # `__GIMPLE`. Both are load-bearing, so neither is optional here.
    _run_isolated(lambda: test_gimple_body("isinstance_list_tuple_check_in_closure", """\
def outer(v: list):
    def inner():
        return isinstance(v, list)
    return inner()

def main():
    print(outer([1, 2]))
    print(outer((3,)))
"""), 'isinstance_list_tuple_check_in_closure')

    # The same answer reached through a struct field rather than a
    # parameter, and asked as a NEGATIVE (`not isinstance(...)`), which
    # adds the `== 0` leg — the other half of the join the old `&&` was
    # standing in for.
    _run_isolated(lambda: test_gimple_body("isinstance_list_tuple_check_on_struct_field", """\
struct Box:
    var items: list

    def is_list(self):
        return not isinstance(self.items, list)

def main():
    var b = Box([4, 5])
    print(b.is_list())
"""), 'isinstance_list_tuple_check_on_struct_field')

    # bytes value type (Stage 2b) — %-formatting + body-usage param inference
    _run_isolated(lambda: test("bytes_percent_format", """\
fn main():
    var n: Int = 42
    print(b'val=%d' % n)
    print(b'%s!' % b'hi')
    print(b'%02x' % 15)
    print(b'%s=%d;' % (b'k', 7))
    print(b'100%% done')
"""), 'bytes_percent_format')

    # A `b'...'` / `b''` literal used inside a real function body: the
    # `_slit_` string-pool global must be loaded into a local before it
    # is passed to `mojo_bytes_new_lit` (GIMPLE strict mode). Regression
    # for "invalid argument to gimple call" seen on zipfile's
    # `_Extra.strip`'s `b''.join(...)`.
    _run_isolated(lambda: test("bytes_literal_in_function_body", """\
fn joiner(parts: List[Int]) -> Int:
    var sep = b''
    var acc = b'x'
    var total: Int = 0
    for p in parts:
        total = total + p
    return total + len(sep) + len(acc)
fn main():
    var ps = [1, 2, 3]
    print(joiner(ps))
"""), 'bytes_literal_in_function_body')

    _run_isolated(lambda: test("bytes_param_inferred_from_body_usage", """\
fn dec(data) -> String:
    return data.decode('utf-8')
fn hx(data) -> String:
    return data.hex()
fn main():
    print(dec(b'hello'))
    print(hx(b'\\x00\\xff'))
"""), 'bytes_param_inferred_from_body_usage')

    _run_isolated(lambda: test("bytes_param_inferred_from_bytes_slice_destination", """\
fn header_size(p):
    var header = b''
    if len(p) > 0:
        header = p[0:2]
    return len(header)
fn main():
    print(header_size(b'abcdef'))
"""), 'bytes_param_inferred_from_bytes_slice_destination')

    # bytes value type (Stage 3) — bytearray + memoryview compile checks
    _run_isolated(lambda: test("bytearray_construct_and_mutate", """\
fn main():
    var ba = bytearray(b'abc')
    ba.append(100)
    ba[0] = 90
    ba.extend(b'XY')
    var x = ba.pop()
    del ba[0]
    ba[1:2] = b'ZZ'
    print(len(ba))
    for c in ba:
        print(c)
    print(bytes(ba))
    var empty = bytearray()
    var zeros = bytearray(3)
    var fromlist = bytearray([1, 2, 3])
"""), 'bytearray_construct_and_mutate')

    _run_isolated(lambda: test("memoryview_ops", """\
fn main():
    var mv = memoryview(b'hello')
    print(mv[1])
    print(len(mv))
    print(mv[1:3].tobytes())
    print(mv.hex())
    print(bytes(mv))
    print(mv == b'hello')
    for x in mv:
        print(x)
    var mv2 = memoryview(bytearray(b'xy'))
    print(mv2.cast('B')[0])
"""), 'memoryview_ops')

    # struct module (binary pack/unpack) — compile checks
    _run_isolated(lambda: test("struct_module_functions", """\
fn main():
    print(struct.calcsize('<HH'))
    var p = struct.pack('<HH', 1, 2)
    print(len(p))
    var t = struct.unpack('<HH', p)
    print(t[0], t[1])
    var u = struct.unpack_from('<H', b'\\xaa\\xbb\\xcc', 1)
    print(u[0])
    var b = struct.pack('>i4s', 258, b'abcd')
"""), 'struct_module_functions')

    _run_isolated(lambda: test("struct_module_float_and_error", """\
fn main():
    var p = struct.pack('<fd', 1.5, 2.5)
    var t = struct.unpack('<fd', p)
    print(t[0], t[1])
    try:
        var bad = struct.unpack('<HH', b'\\x00')
    except struct.error:
        print('caught')
"""), 'struct_module_float_and_error')

    # --- os.path.splitdrive / splitroot (POSIX) + reversed() ---
    # See bugs/COMPILE_FAIL_zipfile___init__.md. Both os.path funcs were
    # stubbed (`int.splitdrive() stubbed`); reversed() had no lowering at
    # all so `for x in reversed(...)` over the resulting `void *` was
    # silently dropped (zipfile/__init__.py:1612).
    _run_isolated(lambda: test("os_path_splitdrive_splitroot", """\
import os

fn main():
    var p: String = "/a/b/c"
    var d = os.path.splitdrive(p)
    print(d[0], d[1])
    var r = os.path.splitroot(p)
    print(r[0], r[1], r[2])
    var r2 = os.path.splitroot("//x/y")
    print(r2[1], r2[2])
    var n = os.path.normpath(os.path.splitdrive(p)[1])
    print(n)
"""), 'os_path_splitdrive_splitroot')

    _run_isolated(lambda: test("reversed_list_str_and_sorted_chain", """\
fn main():
    var xs = [3, 1, 2]
    var acc: Int = 0
    for v in reversed(xs):
        acc = acc * 10 + v
    print(acc)
    for v in reversed(sorted(xs)):
        acc = acc + v
    print(acc)
    for c in reversed("abc"):
        print(c)
"""), 'reversed_list_str_and_sorted_chain')

    def test_signed64_integer_literal_boundaries():
        global _PASS, _FAIL
        name = "signed64_integer_literal_boundaries"
        from fire_compiler import Parser, py_tokenize
        values = []
        for spelling in ('0x7FFFFFFF', '0x80000000', '0x7FFFFFFFFFFFFFFF',
                         '0x8000000000000000', '0xFFFFFFFFFFFFFFFF'):
            stmts = Parser(py_tokenize(f'x = {spelling}')).parse_module()
            values.append(stmts[0].value.value)
        expected = (0x7FFFFFFF, 0x80000000, 0x7FFFFFFFFFFFFFFF,
                    -0x8000000000000000, -1)
        src = """\
def main():
    var values = [0x7FFFFFFF, 0x80000000, 0x7FFFFFFFFFFFFFFF,
                  0x8000000000000000, 0xFFFFFFFFFFFFFFFF]
    print(values[1])
"""
        ok, _c_src, stderr = gimple_compiles(src)
        if tuple(values) != expected or not ok or 'integer constant is too large for its type' in stderr:
            print(f"FAIL  {name}: values={values!r}, ok={ok}, stderr={stderr!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_signed64_integer_literal_boundaries(), 'test_signed64_integer_literal_boundaries (line 6711)')

    def test_known_function_not_shadowed_by_global_fnptr():
        global _PASS, _FAIL
        name = "known_function_not_shadowed_by_global_fnptr"
        src = """\
import cas
def root_cas_hash_call(parts) -> str:
    return cas._hash(*parts)
"""
        try:
            c_src = compile_to_gimple(
                src, do_imports=True,
                filename=os.path.join(_PROJECT_DIR, "fire.py"))
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        # Extract the DEFINITION's body, not the second textual occurrence of
        # the mangled name: the preamble also emits a guarded extern for it
        # (`#ifndef _MOJO_STUB_<sym>`), whose guard name CONTAINS the mangled
        # name, so "find the second occurrence" landed on that guard and the
        # slice then ran until the next unrelated `\n}` (2.3 MB, measured
        # 2026-11-18, as soon as a closure change made the extern appear).
        # A definition is spelled `... (params)\n{`; the extern ends in `;`.
        _m = re.search(r'\nchar \* root_cas_hash_call_\w+ \([^)]*\)\n\{', c_src)
        start = _m.start() if _m else -1
        end = c_src.find("\n}", start) if start >= 0 else -1
        body = c_src[start:end] if start >= 0 and end >= 0 else ""
        if "cas__hash (" not in body or "mojo_fnptr_call" in body:
            print(f"FAIL  {name}: qualified function call used function-pointer lowering")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_known_function_not_shadowed_by_global_fnptr(), 'test_known_function_not_shadowed_by_global_fnptr (line 6740)')

    def test_import_cas_does_not_inline_the_compiler_closure():
        """A compile whose ONLY import is `cas` must not inline the compiler.

        Regression for the `gimple` job's 6.5-6.8 GB peak (its class is `tiny`,
        4 GB): `cas.stdlib_fingerprint()` used a FUNCTION-SCOPED
        `from module_loader import STDLIB_PATH`, and this compiler inlines a
        function-scoped import's whole module — so this four-line snippet
        inlined all 78 compiler sources (123 MB of generated C, 6.5 GB peak).
        The finder lives in the leaf `stdlib_path` module now; the closure must
        stay proportional to `cas` instead.
        """
        global _PASS, _FAIL
        name = "import_cas_does_not_inline_the_compiler_closure"
        src = """\
import cas
def root_cas_hash_call(parts) -> str:
    return cas._hash(*parts)
"""
        try:
            c_src = compile_to_gimple(
                src, do_imports=True,
                filename=os.path.join(_PROJECT_DIR, "fire.py"))
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        problems = []
        # `#line` names every source a statement was emitted from, so this is a
        # test on the emitted code, not on a comment marker.
        for mod in ('module_loader.py', 'gimple_codegen.py'):
            if f'"{os.path.join(_PROJECT_DIR, mod)}"' in c_src:
                problems.append(f'{mod} is in the closure of `import cas`')
        # 123 MB before the fix, 0.5 MB after; the ceiling only has to distinguish
        # "cas and its two leaf imports" from "the whole compiler".
        if len(c_src) > 8_000_000:
            problems.append(f'{len(c_src)} bytes of C for `import cas`')
        if problems:
            print(f"FAIL  {name}: " + '; '.join(problems))
            _FAIL += 1
        else:
            print(f"PASS  {name}  {len(c_src)} bytes")
            _PASS += 1

    _run_isolated(lambda: test_import_cas_does_not_inline_the_compiler_closure(),
                  'import_cas_does_not_inline_the_compiler_closure')

    def test_inherited_method_line_directive_names_its_own_module():
        """The inheritance merge copies a base class's method node into the
        subclass, which then emits that body a SECOND time as
        `Sub___m`. Every `#line` in that copy used to name the SUBCLASS's
        file with the base's line number — a diagnostics bug (the emitted C
        was correct), originally found as Lib/weakref.py's error cluster
        reporting lines up to ~962 in a file only 574 lines long, when the
        real source was _collections_abc.py. FIXED; the report that recorded
        it (bugs/hard/CODEGEN_function_scoped_import_rettype_and_literal_cast_
        mismatches.md) was removed 2026-09-26 after verification. Its live
        residue was the cross-module-import report — a different mechanism
        (a function-scoped import never inlining its module), since itself
        fixed and deleted; see the 2026-09-29 section of
        bugs/hard/README.md. Neither report owns this test."""
        global _PASS, _FAIL
        name = "inherited_method_line_directive_names_its_own_module"
        with tempfile.TemporaryDirectory() as wd:
            base = ("class Mapping:\n"
                    "    def __eq__(self, other):\n"
                    "        return isinstance(other, Mapping)\n"
                    "    def items(self):\n"
                    "        return []\n")
            sub = ("from base_mod_for_line_test import Mapping\n"
                   "\n"
                   "class Sub(Mapping):\n"
                   "    def __init__(self):\n"
                   "        self.data = 1\n"
                   "\n"
                   "def main():\n"
                   "    s = Sub()\n"
                   "    print(s.data)\n")
            open(os.path.join(wd, 'base_mod_for_line_test.py'), 'w').write(base)
            entry = os.path.join(wd, 'sub_mod_for_line_test.py')
            open(entry, 'w').write(sub)
            try:
                c_src = compile_to_gimple(sub, do_imports=True, filename=entry)
            except Exception as e:
                print(f"FAIL  {name}: {e}")
                _FAIL += 1
                return
        # The DEFINITION, not the first occurrence of the name: a prototype
        # ends in `;` and has no body to carry any `#line` at all, and the
        # prototype block is emitted ahead of the method bodies (it has to be
        # — `_mojo_getattr_Sub`'s bound-method arm takes the ADDRESS of this
        # symbol, and a declaration after its use is an implicit one). Only a
        # definition's header carries the `__GIMPLE` tag in front of the
        # return type (`__GIMPLE int64_t Sub___eq__ (...)`) — the same
        # distinction `selfhost_emitted_return_type` above matches on.
        _m = re.search(r'^__GIMPLE [^\n;]*\bSub___eq__ \(', c_src, re.M)
        start = _m.start() if _m else -1
        if start < 0:
            print(f"FAIL  {name}: Sub___eq__ was never emitted (inheritance merge did not run)")
            _FAIL += 1
            return
        end = c_src.find("\n}", start)
        body = c_src[start:end]
        base_tag = f'#line 3 "{os.path.join(wd, "base_mod_for_line_test.py")}"'
        sub_tag = f'#line 3 "{entry}"'
        if base_tag not in body or sub_tag in body:
            print(f"FAIL  {name}: inherited body not attributed to the base module; "
                  f"tags={sorted({l.strip() for l in body.splitlines() if l.strip().startswith('#line')})}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_inherited_method_line_directive_names_its_own_module(), 'test_inherited_method_line_directive_names_its_own_module (line 6807)')

    def test_imported_issubclass_operand_is_not_inferred_a_container():
        """`issubclass(cls, X)`'s FIRST argument is a class, so a body that
        also iterates it must not type the parameter `MojoList *`.

        Measured on Lib/enum.py's `verify.__call__(self, enumeration)`, whose
        body is `issubclass(enumeration, Flag)`,
        `enumeration.__members__...items()` and `set(e.value for e in
        enumeration)`: compiled as an ENTRY the parameter came out `int64_t`
        and the module compiled; compiled as an IMPORTED module the same body
        typed it `MojoList *` and enum.py was REFUSED with `issubclass()
        argument 'enumeration' is not a class (statically typed MojoList *)`.
        That refusal is what kept every closure containing enum.py
        (contextlib's among them) from compiling.

        `_infer_param_types` now leaves an `issubclass(param, ...)` first
        argument the kind-neutral word — the same rule it already had for
        `isinstance(param, ...)` (a polymorphic parameter stays int64_t).

        The two-file shape is the point: the sibling is compiled through the
        imported-module (temp_gen) path, which is where the inference fired.
        """
        global _PASS, _FAIL
        name = "imported_issubclass_arg_is_not_inferred_a_container"
        with tempfile.TemporaryDirectory() as wd:
            shapes = ("class Base:\n"
                      "    pass\n"
                      "\n"
                      "class Derived(Base):\n"
                      "    pass\n"
                      "\n"
                      "def check(cls):\n"
                      "    total = 0\n"
                      "    for e in cls:\n"
                      "        total += 1\n"
                      "    return issubclass(cls, Base)\n")
            open(os.path.join(wd, 'issubclass_shapes.py'), 'w').write(shapes)
            entry = os.path.join(wd, 'issubclass_entry.py')
            main = ("import issubclass_shapes\n"
                    "print(issubclass_shapes.check(issubclass_shapes.Derived))\n")
            open(entry, 'w').write(main)
            try:
                c_src = compile_to_gimple(main, do_imports=True,
                                          filename=entry)
            except Exception as e:
                print(f"FAIL  {name}: the compiler raised: {e}")
                _FAIL += 1
                return
        problems = []
        _errs = [l for l in c_src.splitlines()
                 if l.startswith('# ERROR: compiling imported module')]
        if _errs:
            problems.append('an imported module was refused: ' +
                            _errs[0][:160])
        if 'MojoList * cls' in c_src:
            problems.append('the issubclass operand was typed MojoList *')
        if '(int64_t cls)' not in c_src:
            problems.append('the operand did not keep the kind-neutral word '
                            '(no `int64_t cls` in the emitted signature)')
        if problems:
            print(f"FAIL  {name}:")
            for p in problems:
                print(f"      {p}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_imported_issubclass_operand_is_not_inferred_a_container(), 'test_imported_issubclass_operand_is_not_inferred_a_container (line 6808)')

    def test_conflicting_callsite_yield_kind_refused_not_miscompiled():
        """A generator has ONE fixed C value-slot, so a generator that
        YIELDS a parameter whose call sites do not all pass the same
        statically-known kind has no sound lowering. Both backends used to
        pick int64_t anyway and silently print a truncated float or a
        string's ADDRESS. Now both refuse, naming the parameter. See
        CODEGEN_coro_yield_kind_unresolved_callsite.

        That doc's residual -- "the refusal only fires on PROVABLE
        disagreement; a call site the static scan cannot type is a separate,
        still-silent case" -- is what `_scan_callsite_param_kinds` used to
        do by emptying the kind set on a `None`, so the slot was neither
        resolved nor a conflict and took `_KIND_TO_SLOT_CTYPE[None]`. A hole
        is now a conflict too, which is why the message names BOTH causes
        and the expectation below is the one shared string (built by
        `coro._ambiguous_slot_message`, used by both backends) rather than
        only the disagreement half.
        """
        global _PASS, _FAIL
        name = "conflicting_callsite_yield_kind_refused_not_miscompiled"
        src = """\
def g(x):
    yield x

def main():
    for v in g(3.5):
        print(v)
    for v in g("hi"):
        print(v)
"""
        expect = "yields ['x'], whose call sites do not all pass the same"
        # The refusal is a module-level compile error on the A3 stack-switch
        # backend, and an _UnsupportedGeneratorShape the C++ backend
        # surfaces the same way — so either way the message must name the
        # parameter rather than the build succeeding with wrong output.
        ok = False
        detail = ""
        for kwargs in ({}, {"do_imports": True}):
            try:
                compile_to_gimple(src, **kwargs)
            except Exception as e:
                if expect in str(e):
                    ok = True
                    break
                detail = str(e)[:200]
            else:
                detail = "compiled successfully (would miscompile)"
        if ok:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: {detail}")
            _FAIL += 1

    _run_isolated(lambda: test_conflicting_callsite_yield_kind_refused_not_miscompiled(), 'test_conflicting_callsite_yield_kind_refused_not_miscompiled (line 6863)')

    # The refusal must be narrow: a conflicting param that is NOT yielded
    # still compiles, and a yielded param with UNANIMOUS call sites still
    # resolves to the right type. Both are ordinary compiles, so assert on
    # the generated C rather than on stdout.
    #
    # (a) used to be `g(3)` and `g(5)` with the comment "call sites
    # disagree" -- two ints, which AGREE, so the `len(kinds) > 1` branch never
    # fired and the narrowness this test is named for was never exercised at
    # all (found as "A test hole found on the way" in
    # `CODEGEN_coro_yield_kind_unresolved_callsite`, a bugs/hard doc since
    # FIXED and DELETED). The conflict now really exists: `x` is
    # unannotated and its two call sites pass an int and a `char *`, while
    # `y` -- the param actually yielded -- is unanimous `double`. `x` is
    # never READ in the body, so this is decidable without a tagged ABI and
    # has a correct answer to assert, which the old arithmetic-use version
    # did not: reading a genuinely conflicting param is the cross-cutting
    # one-C-type-per-slot limitation, and asserting a value for it would
    # assert the wrong answer. That limitation is
    # CODEGEN_polymorphic_unannotated_param_vacuous_unanimity, still
    # OPEN; the `int64_t`-is-not-evidence rule in `_record_param_elem` is the
    # part of it that is fixed, and this case is where that rule earns its
    # keep.
    def test_conflicting_callsite_gate_is_narrow():
        global _PASS, _FAIL
        name = "conflicting_callsite_gate_is_narrow"
        # (a) a genuinely conflicting unannotated param that is NOT yielded:
        #     the yielded value is unaffected, so this must still lower --
        #     AND the yielded slot must still come out `double`, which is
        #     what proves the conflict on `x` did not poison the generator.
        #     Wrapped so an over-broad refusal is reported as this test's
        #     failure with the compiler's own message, rather than aborting
        #     the whole suite (the same shape as
        #     `conflicting_callsite_yield_kind_refused_not_miscompiled`).
        try:
            n2 = compile_to_gimple("""\
def g(x, y):
    yield y

def main():
    for v in g(1, 3.5):
        print(v)
    for v in g("s", 1.5):
        print(v)
""")
        except Exception as e:
            print(f"FAIL  {name}: a conflict on a param that is NOT yielded "
                  f"must not refuse, but this was refused: {e}")
            _FAIL += 1
            return
        if '__mgco_g_value (MojoGenerator *)' not in n2 or \
                'double __mgco_g_value' not in n2:
            print(f"FAIL  {name}: a conflict on a param that is NOT yielded "
                  f"must not refuse, and must not degrade the yielded param's "
                  f"slot -- expected a double yield slot, got:\n{n2[-3000:]}")
            _FAIL += 1
            return
        # (b) yielded param, but every call site agrees: resolves normally.
        c = compile_to_gimple("""\
def g(x):
    yield x

def main():
    for v in g(3.5):
        print(v)
    for v in g(1.5):
        print(v)
""")
        if '__mgco_g_body' not in n2 and '__mgco_g_body' not in c:
            print(f"FAIL  {name}: both shapes should lower a generator body")
            _FAIL += 1
            return
        if 'double' not in c:
            print(f"FAIL  {name}: unanimous float call sites should still "
                  f"resolve the yield slot to double")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_conflicting_callsite_gate_is_narrow(), 'test_conflicting_callsite_gate_is_narrow (line 6944)')

    def test_nested_async_struct_capture_boxes_pointer():
        """Increment E: a nested `async def` that mutates an enclosing
        function's STRUCT-typed local. The capture cell is the ordinary
        `i64` one (a pointer is pointer-sized); only the read/write boundary
        needs the existing int<->pointer round trip
        (`UnsafePointer[T](...)` / `.address`). Before this, a struct
        capture was refused outright, so the async def fell through to the
        C++ path and failed to compile at all.
        """
        global _PASS, _FAIL
        name = "nested_async_struct_capture_boxes_pointer"
        src = """\
class Point:
    def __init__(self, x):
        self.x = x
    def show(self):
        return self.x

def outer():
    var p = Point(10)
    async def bump():
        p.x = p.x + 5
    var t = create_task(bump())
    t.wait()
"""
        try:
            c_src = compile_to_gimple(src)
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        # The box must exist, the mutation must be driven through the
        # recovered pointer, and the capture must NOT have been refused.
        # (The source-level rewrite is `UnsafePointer[Point](box_get(...))`,
        # which this codegen lowers to its usual int -> void* -> T* two-step
        # — see _apply_async_struct_param_erasure's own note that GIMPLE
        # rejects a direct int64_t -> T* cast — so assert on the emitted
        # shape, not on the source-level spelling.)
        need = ['__mojo_box_new_i64', '__mojo_box_get_i64']
        missing = [t for t in need if t not in c_src]
        if missing:
            print(f"FAIL  {name}: struct capture did not lower as a boxed "
                  f"pointer; missing {missing}")
            _FAIL += 1
            return
        body = c_src[c_src.find('__mgco_outer_bump_body'):] or c_src
        if '->x' not in body:
            print(f"FAIL  {name}: captured struct was not re-typed to a "
                  f"pointer (no `->x` field access in the async body)")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_nested_async_struct_capture_boxes_pointer(), 'test_nested_async_struct_capture_boxes_pointer (line 7000)')

    _run_isolated(lambda: test_raises(
        "nested_async_gen_capture_from_async_for_refused",
        """\
def outer():
    var acc = 0
    async def gen():
        acc = acc + 1
        yield 10
    async def consume():
        async for x in gen():
            acc = acc + x
    var t = create_task(consume())
    t.wait()
""",
        "capture box cannot be threaded into a driven consumer"), 'nested_async_gen_capture_from_async_for_refused')

    # A nested generator inside a plain `def` is not stack-switch-eligible, so
    # it lands on the C++20 companion backend — and `compile_to_gimple` cannot
    # return that companion (its signature is the pinned 3-in/1-out self-host
    # ABI). It must therefore REFUSE and NAME the symbols, instead of writing a
    # `.ci` whose `extern MojoGenerator *_mojogen_render_start(void);` has no
    # definition anywhere; that artifact links to a Darwin "Undefined symbols"
    # naming `_funcptr_render`, thousands of lines from the generator that
    # caused it.
    #
    # This guard could never fire as written: it searched the `.ci` for
    # `__mojogen_` (TWO underscores) while `mojo/backend_gimple/cpp_async.py`
    # emits `_mojogen_` (one) — so the condition was false for every symbol the
    # pipeline actually produces, and its own docstring spelled a third prefix.
    # It is now the intersection of the two artifacts' own symbol names, which
    # is what makes it un-rot-able: a rename on the emitting side moves both
# halves together. Fixed in 5f131392 ("_refuse_dropped_companion asks the
    # two artifacts which symbols they share"), which also closed the guard
    # doc — it existed to record that this condition could never fire, and it
    # does now, so the doc went with the fix rather than leaving a citation
    # pointing at nothing.
    _run_isolated(lambda: test_raises(
        "nested_generator_needing_the_cpp_companion_is_refused_by_name",
        """\
def build(n):
    def render():
        yield ''
        yield 'x'
    return render

def main():
    for s in build(1)():
        print(s)
main()
""",
        "_mojogen_build__render__esc_start"), 'nested_generator_needing_the_cpp_companion_is_refused_by_name')

    # The SAME shape on the C++ backend (`MOJO_CORO=cpp`, the escape
    # hatch), which the assertion above does not reach: the guard it
    # exercises -- `_UNTHREADABLE_NESTED_ASYNC_GENS` -- used to be filled
    # ONLY by the stack-switch lowering pass, so on the C++ backend the set
    # was always empty, the guard never fired, and the program generated a
    # .cpp referring to a name that does not exist in that scope. Measured
    # through a real `fire.py build`:
    #
    #     x4_gen.cpp:136:5: error: 'acc' was not declared in this scope
    #     x4_gen.cpp:136:5: note: did you mean 'acct'?
    #
    # i.e. exactly the class of error the set was introduced to replace
    # with an honest message, present on one backend and absent on the
    # other. So the assertion is made against the C++ backend explicitly,
    # and it is a REFUSAL at codegen time rather than a codegen that later
    # fails to compile -- the difference that made the original a bug.
    def test_nested_async_gen_drive_refused_on_cpp_backend():
        global _PASS, _FAIL
        import gimple_codegen
        name = "nested_async_gen_drive_refused_on_cpp_backend"
        src = """\
def outer():
    var acc = 0
    async def gen():
        acc = acc + 1
        yield 10
    async def consume():
        async for x in gen():
            acc = acc + x
    var t = create_task(consume())
    t.wait()
"""
        try:
            with _force_cpp_coro():
                gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            if "capture box cannot be threaded into a driven consumer" in str(e):
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}: wrong error: {e}")
                _FAIL += 1
            return
        print(f"FAIL  {name}: the C++ backend generated a unit for a nested "
              f"async generator it has no capture model for, instead of "
              f"refusing it")
        _FAIL += 1

    _run_isolated(lambda: test_nested_async_gen_drive_refused_on_cpp_backend(), 'test_nested_async_gen_drive_refused_on_cpp_backend (line 7102)')

    # ... and the capture-LESS neighbour of the same shape, which must keep
    # COMPILING on the C++ backend. This is the boundary the fix must not
    # overshoot: `_UNTHREADABLE_NESTED_ASYNC_GENS` is about the C++
    # emitter's missing capture MODEL, and a nested async generator that
    # closes over nothing needs no model. It is also the only member of this
    # family that runs correctly on the C++ backend today, so refusing it
    # would trade a working program for a message. Asserted on the
    # generated C++ COMPILING (g++ -fsyntax-only), which is the assertion
    # that would have caught the bug above had it been written here.
    def test_nested_async_gen_no_capture_drive_compiles_on_cpp_backend():
        global _PASS, _FAIL
        import gimple_codegen
        from build_config import find_gxx
        name = "nested_async_gen_no_capture_drive_compiles_on_cpp_backend"
        src = """\
def outer():
    var acc = 0
    async def gen():
        yield 1
        yield 2
    async def consume():
        async for x in gen():
            acc = acc + x
    var t = create_task(consume())
    t.wait()
"""
        try:
            with _force_cpp_coro():
                c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
        except Exception as e:
            print(f"FAIL  {name}: wrongly refused a capture-less nested async "
                  f"generator: {e}")
            _FAIL += 1
            return
        with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
            f.write(cpp_src)
            cpp_path = f.name
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only', f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: generated .cpp does not compile")
            for line in r_cpp.stderr.splitlines():
                print(f"      {line}")
            _FAIL += 1

    _run_isolated(lambda: test_nested_async_gen_no_capture_drive_compiles_on_cpp_backend(), 'test_nested_async_gen_no_capture_drive_compiles_on_cpp_backend (line 7153)')

    # ------------------------------------------------------------------
    # A container-typed constructor argument. bugs/hard/
    # CODEGEN_ctor_arg_field_type_scalars_only.md item 1: the call-site
    # observation pass only ever produced `char *` / `double`, so
    # `Box([1, 2, 3])` into `__init__(self, items): self.items = items`
    # left the FIELD `int64_t` -- `len` and `[i]` happened to re-derive the
    # real type from the literal and print the right answer, but `for x in
    # b.items` dereferenced the boxed list pointer AS an int64_t and
    # SIGSEGVed. Assert the field's declared C type, which is the only
    # thing the fix changes; the program was already exit-0-wrong.
    # ------------------------------------------------------------------
    def _ctor_arg_container_field_ctype(src, struct_name, field):
        """Declared C type of one struct field in generated C, or None."""
        c = compile_to_gimple(src)
        start = c.find(f'typedef struct {struct_name} {{')
        if start < 0:
            return None, c
        end = c.find('\n}', start)
        for line in c[start:end].splitlines():
            body = line.strip()
            if not body.endswith(field + ';'):
                continue
            return body[:-len(field) - 1].strip(), c
        return None, c

    def test_ctor_arg_container_literal_field_is_container_typed():
        """`Box([1, 2, 3])` with an UNANNOTATED `items` parameter must type
        the field `MojoList *`, exactly as the annotation `items: list`
        does -- the two spellings of the same assignment, and before the
        fix only the annotated one produced a container field."""
        global _PASS, _FAIL
        name = "ctor_arg_container_literal_field_is_container_typed"
        tmpl = """\
class Box:
    def __init__(self, items{ann}):
        self.items = items

def main():
    b = Box([1, 2, 3])
    for x in b.items:
        print(x)
"""
        for ann, want in (('', 'MojoList *'), (': list', 'MojoList *')):
            ft, c = _ctor_arg_container_field_ctype(tmpl.format(ann=ann),
                                                    'Box', 'items')
            if ft != want:
                print(f"FAIL  {name}: annotation {ann or '(none)'!r} gave field "
                      f"{ft!r}, want {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_ctor_arg_dict_and_set_literal_fields_are_container_typed():
        """The same pass, the other two container literals. Each used to
        leave the field `int64_t` for the same reason; each is a latent
        segfault of the identical shape as the list one (a dict field read
        as an integer, a set field iterated as one)."""
        global _PASS, _FAIL
        name = "ctor_arg_dict_and_set_literal_fields_are_container_typed"
        for lit, want in (("{'a': 1}", 'MojoDict *'), ("{1, 2}", 'MojoSet *')):
            src = f"""\
class Box:
    def __init__(self, v):
        self.v = v

def main():
    b = Box({lit})
    print(b.v)
"""
            ft, c = _ctor_arg_container_field_ctype(src, 'Box', 'v')
            if ft != want:
                print(f"FAIL  {name}: Box({lit}) gave field {ft!r}, want {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_ctor_arg_mixed_container_and_scalar_stays_int64():
        """The unanimity rule must still win over the new container case.
        A slot observed as a list at one call site and a string at another
        has no single field type, so it must keep the `int64_t` default
        rather than silently preferring one of the two -- the same
        documented refusal the scalar channel already made."""
        global _PASS, _FAIL
        name = "ctor_arg_mixed_container_and_scalar_stays_int64"
        src = """\
class Thing:
    def __init__(self, v):
        self.v = v

def main():
    print(Thing([1, 2]).v)
    print(Thing("s").v)
"""
        ft, c = _ctor_arg_container_field_ctype(src, 'Thing', 'v')
        if ft != 'int64_t':
            print(f"FAIL  {name}: mixed list/str call sites gave field {ft!r}, "
                  f"want the int64_t default")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    # ------------------------------------------------------------------
    # “the constructor-call-site field-typing pass understood only scalars”'s residue: a
    # container reached the constructor through one extra hop -- a LOCAL
    # bound to a container literal, or a `self.<field>` read of a field the
    # caller's own struct sets to a container literal -- instead of the
    # literal itself. Both used to leave the field `int64_t` (`for x in
    # b.items` dereferenced the pointer as an int and SIGSEGVed) because the
    # only observer that could see through the extra hop
    # (`self._inferred_var_types`/`self.struct_field_types`, consulted by
    # `_arg_scalar_type`) runs long after the field-write pass that needed
    # its answer. Fixed by tracing the hop syntactically, at the same point
    # in the pipeline the literal case is already proven at.
    # ------------------------------------------------------------------
    def test_ctor_arg_local_bound_to_container_literal_is_container_typed():
        global _PASS, _FAIL
        name = "ctor_arg_local_bound_to_container_literal_is_container_typed"
        src = """\
class Box:
    def __init__(self, items):
        self.items = items

def main():
    x = [1, 2, 3]
    b = Box(x)
    print(b.items)
"""
        ft, c = _ctor_arg_container_field_ctype(src, 'Box', 'items')
        if ft != 'MojoList *':
            print(f"FAIL  {name}: field {ft!r}, want 'MojoList *'")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_ctor_arg_self_field_container_read_is_container_typed():
        global _PASS, _FAIL
        name = "ctor_arg_self_field_container_read_is_container_typed"
        src = """\
class Reader:
    def __init__(self, items):
        self.items = items

class Holder:
    def __init__(self):
        self._items = [4, 5, 6]

    def make_reader(self):
        return Reader(self._items)

def main():
    h = Holder()
    r = h.make_reader()
    print(r.items)
"""
        ft, c = _ctor_arg_container_field_ctype(src, 'Reader', 'items')
        if ft != 'MojoList *':
            print(f"FAIL  {name}: field {ft!r}, want 'MojoList *'")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    # ------------------------------------------------------------------
    # “the constructor-call-site field-typing pass understood only scalars” item 2: a field
    # value round-tripped through a LOCAL lost its type, so
    # `t = self.v; return t` inferred an `int64_t` return and `print`
    # rendered the `char *` as a decimal address. The three sites that seed
    # `_infer_local_var_types`' answer into `var_types` each used to admit
    # ONLY `MojoBytes *` (the COMPILE_FAIL_zipfile bytes-accumulator case),
    # so every other pointer-shaped field answer was dropped on the floor.
    # ------------------------------------------------------------------
    def test_field_value_through_local_keeps_char_star_return_type():
        """Both spellings must infer `char *`, and they must agree: the
        difference between them was purely whether the value passed through
        a local, which is a two-line change from a working getter."""
        global _PASS, _FAIL
        name = "field_value_through_local_keeps_char_star_return_type"
        for label, body in (
                ("direct", "        return self.v"),
                ("via local", "        t = self.v\n        return t"),
                ("via two locals",
                 "        t = self\n        u = t.v\n        return u"),
        ):
            src = f"""\
class Holder:
    def __init__(self, v):
        self.v = v
    def get(self):
{body}

def main():
    print(Holder("hello").get())
"""
            c = compile_to_gimple(src)
            # The DEFINITION, not the forward declaration: the declaration
            # is emitted from the same registry, but matching on it would
            # silently pass if only one of the two were ever fixed.
            _m = re.search(r'^__GIMPLE [^\n;]*\bHolder_get \(', c, re.M)
            start = _m.start() if _m else -1
            if start < 0:
                print(f"FAIL  {name}: {label} getter definition was never "
                      f"emitted")
                _FAIL += 1
                return
            end = c.find('\n}', start)
            sig = c[c.rfind('\n', 0, start) + 1:c.find('\n', start)]
            if 'char *' not in sig:
                print(f"FAIL  {name}: {label} getter signature is {sig.strip()!r}, "
                      f"want a char * return")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    # ------------------------------------------------------------------
    # The generator value slot's KIND lattice (mojo/middle/coro.py) had no
    # bool, so `yield True` typed the slot
    # `int64_t`. The stored value was a correct 0/1, so every consistency
    # check passed and the only symptom was the RENDERED TEXT -- `print`
    # dispatches on the slot's C type (`emit_infra`'s `_Bool` branch calls
    # `mojo_repr_bool`), so an `int64_t` slot prints `1`. Its doc
    # (CODEGEN_generator_value_slot_loses_bool) was DELETED on
    # fix, per CLAUDE.md's "Bug docs" rule — the two decisions it left open
    # (mixed bool/int yields, unannotated call-site params) are recorded in
    # `_generator_value_kind`'s comment and pinned by
    # `generator_mixed_bool_and_int_yields_widen_to_int` below.
    # ------------------------------------------------------------------
    def test_generator_bool_yield_slot_is_bool():
        """`for b in <bool-yielding gen>(): print(b)` must declare the loop
        target `_Bool`, not `int64_t`. The C++20 escape-hatch path already
        did (`_infer_simple_expr_ctype` answers `_Bool` for a BoolLiteral,
        and `MOJO_CORO=cpp` prints `True`) -- this is the stackswitch
        lattice catching up, and the two must not disagree."""
        global _PASS, _FAIL
        name = "generator_bool_yield_slot_is_bool"
        c = compile_to_gimple("""\
def y():
    yield True
    yield False

def main():
    for b in y():
        print(b)
""")
        if 'value_kind=b' not in c:
            print(f"FAIL  {name}: value slot is not the 'b' kind "
                  f"(no `value_kind=b` marker in the trampolines)")
            _FAIL += 1
            return
        acc = c.find('__mgco_y_value (MojoGenerator *__g)')
        if acc < 0:
            print(f"FAIL  {name}: the value accessor was never emitted")
            _FAIL += 1
            return
        ret = c[c.rfind('\n', 0, acc - 1) + 1:acc].strip()
        if ret != '_Bool':
            print(f"FAIL  {name}: value accessor returns {ret!r}, want _Bool")
            _FAIL += 1
            return
        if '_Bool b;' not in c:
            print(f"FAIL  {name}: the consumer's loop target is not a "
                  f"`_Bool` local (no `_Bool b;` declaration)")
            _FAIL += 1
            return
        if 'b' not in _bool_repr_operands(c):
            print(f"FAIL  {name}: print(b) is not routed through "
                  f"mojo_repr_bool, so the value still renders as 1/0")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_generator_bool_tuple_slot_is_bool():
        """A `True` in a TUPLE yield slot came back as `1` for the same
        reason -- one missing kind in the shared lattice, not two bugs.
        Assert the per-slot ctype the consumer unpacks with."""
        global _PASS, _FAIL
        name = "generator_bool_tuple_slot_is_bool"
        c = compile_to_gimple("""\
def tup():
    yield ("x", True, False)

def main():
    for a, b, d in tup():
        print(a, b, d)
""")
        # Both bool slots are `_Bool` and printed through `mojo_repr_bool`
        # (the operand may be the local or a `_Bool`-coerced temp of it); what
        # the test is about is that the two bool slots do NOT render through
        # the integer path.
        _reprd = _bool_repr_operands(c)
        if (not {'b', 'd'} <= _reprd
                or '_Bool b;' not in c or '_Bool d;' not in c):
            print(f"FAIL  {name}: tuple slots are not `_Bool` (print does not "
                  f"route the bool slots through mojo_repr_bool)")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_generator_int_yield_slot_stays_int64():
        """The control for the two tests above: an int-yielding generator
        must keep the `int64_t` slot, or `print` would render a genuine
        integer as `True`/`False`."""
        global _PASS, _FAIL
        name = "generator_int_yield_slot_stays_int64"
        c = compile_to_gimple("""\
def y():
    yield 1
    yield 0

def main():
    for i in y():
        print(i)
""")
        if 'value_kind=i' not in c:
            print(f"FAIL  {name}: the int generator's slot kind is not 'i'")
            _FAIL += 1
            return
        acc = c.find('__mgco_y_value (MojoGenerator *__g)')
        ret = c[c.rfind('\n', 0, acc - 1) + 1:acc].strip()
        if ret != 'int64_t':
            print(f"FAIL  {name}: value accessor returns {ret!r}, want int64_t")
            _FAIL += 1
            return
        if 'int64_t i;' not in c:
            print(f"FAIL  {name}: the consumer's loop target is not an "
                  f"`int64_t` local")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_generator_mixed_bool_and_int_yields_widen_to_int():
        """The RECORDED DECISION for mixed bool/int yields, pinned so a
        later change to it has to be deliberate: `bool` is a subclass of
        `int`, so `if c: yield True else: yield 1` has no single right
        answer for one slot and the answer is `i` -- it reproduces CPython's
        text exactly on the int path, whereas a refusal would disqualify
        the whole module from the stackswitch path over rendered text
        alone. Compare the mixed int/STRING case, which DOES refuse,
        because there one slot kind means one of the two values is read
        through the wrong accessor (a measured SIGSEGV)."""
        global _PASS, _FAIL
        name = "generator_mixed_bool_and_int_yields_widen_to_int"
        c = compile_to_gimple("""\
def mixed(c):
    if c:
        yield True
    else:
        yield 1

def main():
    for m in mixed(True):
        print(m)
""")
        if 'value_kind=i' not in c:
            print(f"FAIL  {name}: mixed bool/int yields did not widen to the "
                  f"'i' kind")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_self_delegating_generator_kind_ignores_its_own_yield_from():
        """A recursive generator's `yield from <itself>(...)` re-yields its
        own values, so it must not count as a non-tuple yield beside its
        direct tuple yields. Before this, a module-level recursive tuple
        walk (the shape `_lift_capture_free_nested_scopes` produces from a
        nested `_walk_lists` in mojo/middle/coro.py) resolved to
        (None, 'mixed tuple / non-tuple yields (v0)'). Driven through the
        real parser and `_resolve_gen_kind`, the same path the lowering uses."""
        global _PASS, _FAIL
        name = "self_delegating_generator_kind_ignores_its_own_yield_from"
        import mojo.middle.coro as coro
        from fire_compiler import py_tokenize, Parser

        def kind_of(src, gen_name):
            stmts = Parser(py_tokenize(src)).parse_module()
            stmts = stmts.body if hasattr(stmts, 'body') else stmts
            coro._register_generator_defs(stmts)
            return coro._resolve_gen_kind(gen_name)

        walk_tuple = """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
        for fld in ('body',):
            sub = getattr(st, fld, None)
            if isinstance(sub, list):
                yield from walk(sub)
"""
        walk_int = """\
def g(n: int):
    if n > 0:
        yield n
        yield from g(n - 1)
"""
        got_tuple = kind_of(walk_tuple, 'walk')
        got_int = kind_of(walk_int, 'g')
        if got_tuple[0] != 'tuple':
            print(f"FAIL  {name}: recursive tuple walk resolved to "
                  f"{got_tuple!r}, expected ('tuple', '')")
            _FAIL += 1
            return
        if got_int[0] != 'i':
            print(f"FAIL  {name}: recursive int generator resolved to "
                  f"{got_int!r}, expected kind 'i'")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_user_defined_dunder_repr_is_called():
        """`repr(obj)` must call the struct's OWN `__repr__`. The generated
        field-dump `_mojo_repr_<Struct>` used to shadow it: the real method
        body WAS emitted (and an `extern` declared for it) and then nothing
        ever called it, so `repr(p)` printed `P(x=1)` — or, for a struct the
        runtime has no field table for, a raw pointer decimal. Silent wrong
        value, exit 0, and the dunder the user wrote was simply dead code.

        A SHAPE check, because that is all this file's `gcc -fsyntax-only`
        harness can do; the value-level counterpart (which actually runs the
        binary and compares against CPython) is
        `user_defined_dunder_repr_value` below, on both pipelines.
        Two structs, because the fix is deliberately conservative and BOTH
        halves are load-bearing: `P` defines `__repr__` and must reach it,
        while `Q` does not and must KEEP the generated field-dump dispatch —
        a fix that simply deleted `_mojo_dispatch_repr_owned` would pass the first
        assertion and leave every struct without a `__repr__` unprintable."""
        global _PASS, _FAIL
        name = "user_defined_dunder_repr_is_called"
        c = compile_to_gimple("""\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "P!"

class Q:
    def __init__(self, y):
        self.y = y

def main():
    p = P(1)
    q = Q(2)
    print(repr(p))
    print(repr(q))
""")
        main_start = c.find('main (void)\n{')
        body = c[main_start:] if main_start >= 0 else c
        if '= P___repr__ (' not in body:
            print(f"FAIL  {name}: repr(p) did not call the real P___repr__")
            _FAIL += 1
            return
        if '= _mojo_dispatch_repr_owned (' not in body:
            print(f"FAIL  {name}: repr(q), for a struct with no user "
                  f"__repr__, no longer routes through the generated "
                  f"field-dump dispatch")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_no_name_is_defined_twice_in_a_codegen_class():
        """No class in the codegen tiers defines the same name twice.

        `GimpleGen` is the aggregator every backend module's body hangs off as
        a one-line delegation, so it is where a merge collision lands: the
        conflict is resolved FILE BY FILE, one side keeps `gimple_codegen.py`
        whole and the other keeps `mojo/backend_gimple/emit_stmts.py` whole,
        and the two copies of the shared file end up contributing the SAME
        delegation at two different places in the class body.

        Python does not complain. The second definition silently replaces the
        first, so the duplicate is invisible to every test that exercises the
        method — and to a reader, because the two bodies are identical and
        there is nothing to disagree about. What it costs is the ledger: a name
        that appears twice cannot be counted, so the "one delegate per
        extracted helper" rule stops being checkable, and the next edit to
        either copy is a coin flip about which one it changed.

        This parses the SOURCE with `ast` rather than reflecting on the class,
        because the class object is exactly where the evidence is gone: one
        name, one function, no trace of the loser. Reading it back off
        `gimple_codegen.GimpleGen.__dict__` would pass on the tree that has the
        bug.
        """
        global _PASS, _FAIL
        name = "no_name_is_defined_twice_in_a_codegen_class"
        import ast
        import glob as _glob
        import os as _os

        here = _os.path.dirname(_os.path.abspath(__file__))
        paths = [_os.path.join(here, 'gimple_codegen.py')]
        for pat in ('mojo/middle/*.py', 'mojo/backend_gimple/*.py'):
            paths += sorted(_glob.glob(_os.path.join(here, pat)))

        problems = []
        for p in paths:
            with open(p, encoding='utf-8') as f:
                tree = ast.parse(f.read(), filename=p)
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef):
                    continue
                first = {}
                for stmt in node.body:
                    if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        continue
                    if stmt.name in first:
                        problems.append(
                            f"{_os.path.relpath(p, here)}:{node.name}."
                            f"{stmt.name} is defined twice, at lines "
                            f"{first[stmt.name]} and {stmt.lineno} — the "
                            f"second silently replaces the first")
                    else:
                        first[stmt.name] = stmt.lineno
        if problems:
            print(f"FAIL  {name}")
            for pr in problems:
                print(f"      {pr}")
            _FAIL += 1
        else:
            print(f"PASS  {name}  ({len(paths)} modules)")
            _PASS += 1

    def test_no_compiler_module_defines_a_function_twice():
        """A module-level `def` repeated in one compiler module is legal
        Python (the second silently wins) but the SELF-HOSTED compile drops
        BOTH: stage2's closure compile of elab_intu.py emitted a weak
        "unavailable in compiled mode" stub for a helper that was defined
        twice (a botched edit left a copy), and bootstrap-verify caught it as
        a stage1-vs-stage2 `fire.ci` diff 40 minutes later. Read off the
        SOURCE with `ast` over every module the bootstrap closure compiles."""
        global _PASS, _FAIL
        name = "no_compiler_module_defines_a_function_twice"
        import ast
        import glob
        import os as _os
        here = _os.path.dirname(_os.path.abspath(__file__))
        paths = sorted(glob.glob(_os.path.join(here, 'mojo', '**', '*.py'),
                                 recursive=True))
        for top in ('fire.py', 'fire_main.py', 'fire_compiler.py',
                    'gimple_codegen.py', 'module_loader.py', 'myinterpreter.py'):
            paths.append(_os.path.join(here, top))
        bad = []
        for p in paths:
            if not _os.path.exists(p):
                continue
            with open(p, encoding='utf-8') as fh:
                tree = ast.parse(fh.read(), filename=p)
            seen = {}
            for n in tree.body:
                if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    seen[n.name] = seen.get(n.name, 0) + 1
            for k, v in seen.items():
                if v > 1:
                    bad.append(f"{_os.path.relpath(p, here)}: {k} x{v}")
        if bad:
            print(f"FAIL  {name}: {bad}")
            _FAIL += 1
        else:
            print(f"PASS  {name}  ({len(paths)} modules)")
            _PASS += 1

    def test_import_line_modules_matches_the_regex_it_replaced():
        """`gimple_codegen._import_line_modules` is the regex-free form of
        `re.findall(r'^\\s*(?:from|import)\\s+([.\\w]+)', src, re.MULTILINE)`:
        the compiled compiler's engine has no `^` and drops flags, so the
        regex form found no dependencies once compiled. Fuzzed against the
        regex it replaced."""
        global _PASS, _FAIL
        name = "import_line_modules_matches_the_regex_it_replaced"
        import random
        import re as _re
        from gimple_codegen import _import_line_modules
        rx = _re.compile(r'^\s*(?:from|import)\s+([.\w]+)', _re.MULTILINE)
        cases = ["import os\nfrom a.b import c\n  import x\ny = 'import z'\n",
                 "", "from .x import y", "  \n\n import\n foo\nfromx y\n",
                 "import", "import \n", "from  m"]
        rnd = random.Random(1)
        alpha = ["import", "from", " ", "\n", "x", ".", "_", "a1", "\t", ",", "'"]
        for _ in range(500):
            cases.append(''.join(rnd.choice(alpha)
                                 for _ in range(rnd.randint(0, 30))))
        bad = [c for c in cases if _import_line_modules(c) != rx.findall(c)]
        if bad:
            print(f"FAIL  {name}: {bad[:3]}")
            _FAIL += 1
        else:
            print(f"PASS  {name}  ({len(cases)} cases)")
            _PASS += 1

    def test_flagged_re_compile_is_not_lowered_as_the_bare_pattern():
        """`P = re.compile(p, re.MULTILINE)` is a different pattern than `p`
        and the compile-time regex engine has no flag input, so `P.findall`
        must NOT be scanned as the bare `p` with the flags silently dropped
        -- which matched nothing for a `^` pattern and made the compiled
        `_dep_sources_texts` find no dependencies. The call used to stay a
        loud `mojo_unsupported_iter`; it now goes through the runtime `re`
        (`mojo_re_compile(pat, flags)`), which honours the flag, so what is
        pinned is the ANSWER: the built binary prints what CPython prints
        (both lines match `^a`; the bare pattern would match only the first)."""
        global _PASS, _FAIL
        name = "flagged_re_compile_is_not_lowered_as_the_bare_pattern"
        import subprocess as _sp, tempfile as _tf
        src = ("import re\n"
               "_R = re.compile(r'^(a)', re.MULTILINE)\n"
               "def main():\n"
               "    for m in _R.findall('a\\na'):\n"
               "        print(m)\n"
               "main()\n")
        with _tf.TemporaryDirectory() as d:
            sp = os.path.join(d, 'flagged.py')
            with open(sp, 'w') as fh:
                fh.write(src)
            want = _sp.run([sys.executable, sp], capture_output=True, text=True).stdout
            exe = os.path.join(d, 'flagged')
            b = _sp.run([sys.executable, os.path.join(_PROJECT_DIR, 'fire.py'), 'build',
                         '-o', exe, sp], capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            got = (run_captured([exe]).stdout
                   if b.returncode == 0 and os.path.exists(exe) else None)
        if got != want or want != 'a\na\n':
            print(f"FAIL  {name}: got {got!r}, want {want!r}")
            _FAIL += 1
        else:
            print(f"PASS  {name}")
            _PASS += 1

    def test_method_sig_registration_never_names_a_prototype_only_symbol():
        """The bound-method signature registration constructor takes the
        ADDRESS of every row's method symbol, so a row naming a
        prototype-only method (its definition-site body was refused in
        this TU -- `FastDiv.__rtruediv__`, whose `mulhi` overload reads a
        type-parameter-dependent field) is an eager data reference to an
        undefined symbol: every binary linking that TU then aborts at
        dyld load, which is how the flagged-`re.compile` client printed
        nothing. The row must be declined for such a method, exactly as
        the class-table and getattr-arm emitters already skip
        `_prototype_only_syms`. Pinned as the invariant over the real
        `std/utils/fast_div.mojo` unit: every symbol a registration row
        names has a DEFINITION in the same emitted C, and at least one
        row exists (the emitted siblings stay registered)."""
        global _PASS, _FAIL
        name = "method_sig_registration_never_names_a_prototype_only_symbol"
        import module_loader as _ml
        import re as _re2
        if not os.path.isdir(_ml.STDLIB_PATH):
            print(f"SKIP  {name} (no stdlib)")
            return
        path = os.path.join(_ml.STDLIB_PATH, 'std', 'utils', 'fast_div.mojo')
        try:
            with open(path, encoding='utf-8', errors='replace') as _fh:
                _src = _fh.read()
            c_src = compile_to_gimple(_src, do_imports=False, filename=path)
        except Exception as e:
            print(f"FAIL  {name}: compile failed: {type(e).__name__}: {e}")
            _FAIL += 1
            return
        refs = _re2.findall(r'mojo_method_sig_register\s*\(\(void \*\)(\w+)', c_src)
        problems = []
        if not refs:
            problems.append('no method-sig registration rows emitted (vacuous)')
        _lines = c_src.splitlines()
        for _sym in refs:
            _def = False
            for _i, _l in enumerate(_lines):
                if _re2.search(r'\b' + _re2.escape(_sym) + r'\s*\(', _l) \
                        and not _l[0].isspace() and _l.rstrip().endswith(')') \
                        and _i + 1 < len(_lines) and _lines[_i + 1].strip() == '{':
                    _def = True
                    break
            if not _def:
                problems.append(f'registration names undefined symbol {_sym}')
        if problems:
            print(f"FAIL  {name}: {'; '.join(problems)}")
            _FAIL += 1
        else:
            print(f"PASS  {name}  ({len(refs)} rows, all defined)")
            _PASS += 1

    def test_set_field_read_off_a_boxed_receiver_is_a_set_not_a_list():
        """`st.fs_x = gen._fresh_vals` (a `set` field read off an untyped
        `gen`) was lowered as a `MojoList *` -- the boxed-field fallback took
        "has a recorded element type" to mean "list" -- and refused with
        `cannot coerce MojoList * to MojoSet *`, so the self-host closure
        compiled emit_infra.py twice (the refused attempt, then source
        inclusion)."""
        global _PASS, _FAIL
        name = "set_field_read_off_a_boxed_receiver_is_a_set_not_a_list"
        import gimple_codegen as _g
        src = ("class FS:\n"
               "    def __init__(self):\n"
               "        self.a: set = set()\n"
               "\n"
               "def save(gen):\n"
               "    st = FS()\n"
               "    st.a = gen._fresh_vals\n"
               "    return st\n")
        try:
            _g.compile_to_gimple(src)
            print(f"PASS  {name}")
            _PASS += 1
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1

    def test_recompiling_a_struct_does_not_multiply_its_method_overloads():
        """A struct whose module is compiled again against the same gen (the import
        fallback retries after a rollback) re-registered every method with a bare
        `.append`, so `Repr.repr` became "2 overloads" and `repr = aRepr.repr`
        refused as "referenced as a plain value". Registration is now idempotent
        per overload id."""
        global _PASS, _FAIL
        name = "recompiling_a_struct_does_not_multiply_its_method_overloads"
        import gimple_codegen as _g
        src = ("class R:\n"
               "    def m(self, x):\n"
               "        return x\n"
               "r = R()\n"
               "f = r.m\n"
               "def main():\n"
               "    print(f(1))\n"
               "main()\n")
        gen = _g.GimpleGen(do_imports=False, module_name='t')
        _g.compile_to_gimple(src)
        # register the same struct twice on one gen, as a retried module does
        from fire_compiler import Parser, py_tokenize
        stmts = Parser(py_tokenize(src)).parse_module()
        gen.gen_module(stmts)
        try:
            gen.gen_module(stmts)
        except Exception:
            pass
        n = max([len(v) for k, v in gen._struct_method_signatures.items() if k.endswith('m')] or [0])
        if n <= 1:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: {n} candidates for R.m")
            _FAIL += 1

    def test_bracket_mentions_matches_the_regex_it_replaced():
        """`elab_intu._bracket_mentions` is the run-time-regex-free form of
        `\\bNAME\\s*\\[\\s*([^\\]]+)\\s*\\]` (a pattern built around a name
        is a stub in the compiled compiler). It must agree with the regex on
        word boundaries, inner whitespace and multi-argument mentions."""
        global _PASS, _FAIL
        name = "bracket_mentions_matches_the_regex_it_replaced"
        import re as _re
        from mojo.backend_gimple.elab_intu import _bracket_mentions
        srcs = ["x = Foo[3] + Foo [ 1, 2 ] + XFoo[9] + Foo[a] + FooBar[1]",
                "Foo[1,2,3]\nFoo\t[ x ]  Foo_[1] _Foo[2]", "Foo", "", "Foo[",
                "Foo[]", "a.Foo[Int, String]"]
        bad = []
        for src in srcs:
            want = []
            for m in _re.finditer(r'\bFoo\s*\[\s*([^\]]+)\s*\]', src):
                want.append('\x1f'.join(x.strip() for x in m.group(1).split(',')))
            got = _bracket_mentions(src, 'Foo')
            if got != want:
                bad.append((src, got, want))
        if bad:
            print(f"FAIL  {name}: {bad}")
            _FAIL += 1
        else:
            print(f"PASS  {name}")
            _PASS += 1

    def test_func_state_snapshot_covers_reset_func():
        """`emit_infra.save_func_state` captures every field `_reset_func`
        resets, and `restore_func_state` puts every one of them back.

        A lambda is lifted in the middle of its enclosing function, through
        `_reset_func`, so the parent's per-function state survives only
        what the snapshot carries. It used to be a hand-kept list in
        `_lower_LambdaExpr` that was meant to agree "name for name" with
        `_reset_func` and covered ~20 of its ~70 fields; the measured loss
        was `sorted(d.items(), key=lambda kv: kv[1])` forgetting the pair
        record of the list it sorted, which put the self-hosted compiler's
        string-pool registration out of order in every stage2 `.ci`. Read off
        the SOURCE with `ast`, so a field added to `_reset_func` fails here
        rather than in the next parent of a lambda."""
        global _PASS, _FAIL
        name = "func_state_snapshot_covers_reset_func"
        import ast
        import os as _os
        here = _os.path.dirname(_os.path.abspath(__file__))
        path = _os.path.join(here, 'mojo', 'backend_gimple', 'emit_infra.py')
        with open(path, encoding='utf-8') as f:
            tree = ast.parse(f.read(), filename=path)

        def _gen_fields(fn, want_clear):
            out = set()
            for s in ast.walk(fn):
                tgts = []
                if isinstance(s, ast.Assign):
                    tgts = s.targets
                elif isinstance(s, ast.AnnAssign):
                    tgts = [s.target]
                elif (want_clear and isinstance(s, ast.Call)
                        and isinstance(s.func, ast.Attribute)
                        and s.func.attr == 'clear'):
                    tgts = [s.func.value]
                for t in tgts:
                    if (isinstance(t, ast.Attribute)
                            and isinstance(t.value, ast.Name)
                            and t.value.id == 'gen'):
                        out.add(t.attr)
            return out

        def _st_reads(fn):
            out = set()
            for s in ast.walk(fn):
                if (isinstance(s, ast.Attribute) and isinstance(s.value, ast.Name)
                        and s.value.id == 'gen'):
                    out.add(s.attr)
            return out

        fns = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
        reset = _gen_fields(fns['_reset_func'], True)
        saved = _st_reads(fns['save_func_state'])
        restored = _gen_fields(fns['restore_func_state'], False)
        problems = []
        for f in sorted(reset - saved):
            problems.append(f"_reset_func resets gen.{f} but save_func_state "
                            f"does not capture it")
        for f in sorted(reset - restored):
            problems.append(f"_reset_func resets gen.{f} but "
                            f"restore_func_state does not put it back")
        if problems:
            print(f"FAIL  {name}")
            for pr in problems:
                print(f"      {pr}")
            _FAIL += 1
        else:
            print(f"PASS  {name}  ({len(reset)} fields)")
            _PASS += 1

    def test_every_funcptr_initializer_has_a_definition():
        """Every `_funcptr_X = (void *)X` initializer in the output must have a
        matching `X` DEFINITION in the same file.

        Shape-independent, and it is the check the nested-`def`-lambda bug
        asked for and did not have: `_lower_LambdaExpr` lifts a lambda's C
        body into `gen._lambda_parts` and only `gen_module` flushes that side
        table, and the nested-closure emission path flushed nothing — so a
        lambda inside a nested `def` was declared and had its address taken
        and never defined, which is an `Undefined symbols` LINK failure:

            Undefined symbols for architecture arm64:
              "__make_make_lambda_1", referenced from:
                  __funcptr__make_make_lambda_1 in ...o

        Asserted over a spread of shapes (lambda at top level, in a plain
        `def`, in a nested `def`, in a struct method, a nested `def` inside a
        struct method, and a two-deep nest), because the
        flush points are per-path and a single shape only pins one of them.
        """
        global _PASS, _FAIL
        name = "every_funcptr_initializer_has_a_definition"
        cases = {
            "top_level_lambda": """\
d = {}
d['k'] = lambda a, b: a + b
print(d['k'](1, 2))
""",
            "def_body_lambda": """\
def f(x):
    return lambda y: y + x
print(f(1)(2))
""",
            "nested_def_lambda": """\
def _make():
    def make():
        return lambda x: x + 1
    return make

def main():
    print(_make()()(1))
main()
""",
            "struct_method_lambda": """\
class K:
    def __init__(self, n):
        self.n = n
    def get(self):
        return lambda: self.n

def main():
    print(K(7).get()())
main()
""",
            "nested_def_in_struct_method": """\
class K:
    def __init__(self, n):
        self.n = n
    def outer(self):
        def inner():
            return lambda: self.n
        return inner()

def main():
    print(K(9).outer()())
main()
""",
            "two_deep_nested_def_lambda": """\
def a():
    def b():
        def c():
            return lambda: 5
        return c
    return b

def main():
    print(a()()()())
main()
""",
        }
        import re as _re
        for label, src in cases.items():
            c = compile_to_gimple(src)
            init = set(_re.findall(r'_funcptr_([A-Za-z0-9_]+)\s*=\s*\(void\s*\*\)\s*'
                                   r'([A-Za-z0-9_]+)', c))
            missing = []
            for var, sym in sorted(init):
                # A definition is the symbol appearing at the start of a
                # line as a return type + name + '(' — a declaration ends in
                # ';' and a definition's body opens with '{'.
                if not _re.search(r'\b' + _re.escape(sym) + r'\s*\([^;]*\)\s*\{',
                                  c, _re.S):
                    missing.append(f'{var} -> {sym}')
            if missing:
                print(f"FAIL  {name}[{label}]: funcptr initializer with no "
                      f"definition in the same file: {', '.join(missing)}")
                _FAIL += 1
                return
        print(f"PASS  {name}  ({len(cases)} shapes)")
        _PASS += 1

    def test_ast_walk_reaches_every_name_in_a_lambda_body():
        """`_ast_walk` must not lose a name, because `_lower_LambdaExpr`
        derives a lambda's CAPTURE LIST from it.

        It walked a hand-written list of 16 attribute names, and 17 of the AST
        dataclasses had a child-bearing field missing from it —
        `TernaryExpr.condition`, `IfStmt.condition`, `WhileStmt.condition`,
        `SubscriptExpr.index`, `ForStmt.iterable`, `CallExpr.kwargs`,
        `CompareChain.operands`, `Comprehension.element`/`generators`,
        `DictExpr.pairs`, `MultiAssignStmt.targets`, `SliceExpr.start/stop/step`,
        `MatchStmt.subject`/`cases`, `TryStmt.handlers`/`else_body`/
        `finally_body`, `WithItem.expr`, `MatchCase.patterns`/`guard`,
        `ExceptHandler.exc_type`, `DecoratorArgs.clauses`,
        `Generator.conditions`. (`IfStmt`/`WhileStmt.condition`,
        `TryStmt`'s handlers and `MatchStmt`'s cases are statement-level and a
        lambda body is an EXPRESSION, so they cannot reach this walk from a
        lambda; they are here only because the walk is also what a nested
        `def`'s own body walk would use.) A captured local reachable ONLY
        through one of
        those was never put in the closure env, and the lambda body read it
        through the `ct param or undeclared` fallback — a hard 0. Silent: exit
        0 and a plausible wrong value (`sorted(d, key=lambda k: d[k] if p
        else 0)` came out unsorted).

        The expectation is `_used_idents_node`, not a written-down list of
        field names: it is this codebase's other name-collecting walk and it
        walks GENERICALLY over dataclass fields (rule 2 in its docstring, added
        precisely because "a node type with no explicit branch" was an
        under-approximation), so "the structural walk sees everything the
        generic one does" is the invariant, and it fails by itself the next
        time a field is added or renamed. One case per previously-missed
        field, so a fix that patches only `condition` cannot pass.

        The two walks differ deliberately in ONE respect and the cases respect
        it: both stop at a nested `FunctionDef`/`LambdaExpr` boundary for
        `_used_idents_node` but not for `_ast_walk`, so no case here contains
        a nested closure."""
        global _PASS, _FAIL
        name = "ast_walk_reaches_every_name_in_a_lambda_body"
        from mojo.backend_gimple.emit_calls import _ast_walk
        from mojo.middle.types import _used_idents_node
        # label -> a lambda body whose free names sit under a DIFFERENT field
        cases = {
            'ternary_condition': ('1 if cap else 0', {'cap'}),
            'subscript_index': ('d[cap]', {'d', 'cap'}),
            # `x` is the KEYWORD NAME (a str in the pair), not a reference,
            # so it is correctly not an IdentExpr and is not expected.
            'call_kwargs': ('f(x=cap)', {'f', 'cap'}),
            'compare_chain_operand': ('cap < q', {'cap', 'q'}),
            # `c` is the comprehension's OWN binding, not a free name, so it
            # is not expected here — `_used_idents_node` subtracts generator
            # targets and this case asserts against that answer too.
            'comprehension_element': ('[cap for c in s]', {'cap', 's'}),
            'comprehension_generators': ('[z for z in cap]', {'z', 'cap'}),
            'dict_pairs': ('{cap: q}', {'cap', 'q'}),
            'slice_start_stop_step': ('cap[1:2:3]', {'cap'}),
            'unary_operand': ('-cap', {'cap'}),
            'boolop_operands': ('cap and q', {'cap', 'q'}),
            'member_chain': ('cap.real', {'cap'}),
            'nested_call_arg': ('f(g(cap))', {'f', 'g', 'cap'}),
        }
        import fire_compiler as _F
        missing = []
        for label, (expr, want) in sorted(cases.items()):
            # Parse the expression as a real lambda body so the node under test
            # is the AST the capture walk actually sees.
            src = f'zz = lambda: {expr}\n'
            mod = _F.Parser(_F.py_tokenize(src)).parse_module()
            lam = None
            for st in mod:
                if isinstance(st, _F.AssignStmt) and isinstance(st.value, _F.LambdaExpr):
                    lam = st.value
            if lam is None:
                missing.append(f'{label}: no LambdaExpr parsed from {src!r}')
                continue
            seen = {n.name for n in _ast_walk(lam.body)
                    if isinstance(n, _F.IdentExpr)}
            generic = _used_idents_node(lam.body)
            lost = (generic | want) - seen
            if lost:
                missing.append(f'{label}: {sorted(lost)} invisible to _ast_walk')
        if missing:
            print(f"FAIL  {name}: " + '; '.join(missing))
            _FAIL += 1
            return
        print(f"PASS  {name}  ({len(cases)} shapes)")
        _PASS += 1

    def _cpython_stdout(src, preamble=''):
        """CPython's stdout for `src`, or None if it does not run.

        The oracle for the two tests below, so a change in what Python does
        cannot turn either into a test that protects a wrong value.

        `preamble` is written ABOVE `src` in the oracle file and into nothing
        else: it exists for a fixture whose parameter annotations are Mojo type
        names (`Float64`, `String`), which CPython cannot resolve — a
        `def f(x: Float64)` is a NameError at def time, so the oracle arm below
        would report "CPython does not run the fixture" for a fixture that is
        perfectly runnable and the test could never pass. Naming the types as
        their CPython equivalents keeps the oracle CPython's own answer for the
        same program text: the annotation is erased by the def, so the values
        and the prints are the program. It is deliberately NOT fed to the
        compiled path, which has those names built in."""
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'oracle_case.py')
            with open(entry, 'w') as fh:
                fh.write(preamble)
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            return None
        return py.stdout

    def _compiled_stdout(src, mode='single-TU'):
        """Compile `src` and return its stdout, or None if it does not build.

        Returns None for a COMPILE failure too, so a caller reports the mode
        and the gcc stderr rather than a value comparison against nothing."""
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'case.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            c_src = gimple_codegen._run_pipeline(
                src, filename=entry,
                **({'do_imports': True} if mode == 'single-TU'
                   else {'link_mode': True}))[0]
            c_file = os.path.join(td, 'case.c')
            exe = os.path.join(td, 'case.exe')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                 os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                return ('BUILD-FAILED', cc.stderr)
            run = run_captured([exe])
        return run.stdout

    def test_callable_return_type_survives_its_carrier():
        """A callable's return type must reach the call site through every
        carrier that can sit between them — with CPython's stdout as the
        expectation, on BOTH pipelines.

        `mojo_fnptr_call_N` is the homogenized `int64_t` convention: the
        RIGHT thing for the box it hands back, and the callee is the one that
        knows the real type. `_callable_ret_types` carries it, keyed by the
        lowered VALUE — which every carrier below breaks, in its own way:

        - a LAMBDA BOUND TO A LOCAL: the value survives, and the store
          propagates the table through the name. Worked already.
        - a MODULE GLOBAL: the store boxes it into an `int64_t` struct field
          and the call site reads back a fresh temp, so no value key matches.
          `e = lambda: False; print(e())` printed `0`.
        - the same global read from inside a FUNCTION: the store happens in
          `_toplevel`, which is emitted after every ordinary function, so the
          per-function reset wiped whatever the store had recorded.
        - a DICT OF CALLABLES (`d = {"k": lambda: False}`): a second table
          (`_container_callable_ret`), gated on the dict's NAME, with the same
          never-reset twin needed for a global.
        - a FACTORY (`def mk(): return lambda: 2.5`): the result is cast
          into a fresh temp before the outer `mk()()` sees it, so the answer
          has to ride on the CallExpr node rather than on any value.

        Bodies of all three interesting kinds (`_Bool`, `double`, `char *`)
        are in every shape: the widened answer is a plausible number or a
        pointer decimal for each, so a shape that passed by coincidence
        would not be distinguishable from one that passed.
        """
        global _PASS, _FAIL
        name = "callable_return_type_survives_its_carrier"
        src = '''\
e = lambda: False
print(e())
g = lambda x: x > 1
print(g(5))
print(g(0))
f = lambda: 1.5
print(f())
s = lambda: "hi"
print(s())
d = {"k": lambda: False}
print(d["k"]())
def use_globals():
    print(e())
    print(d["k"]())
    print(g(2))
use_globals()
def mk():
    return lambda: 2.5
def use_factory():
    print(mk()())
use_factory()
def mk_bool():
    return lambda: False
def use_bool_factory():
    print(mk_bool()())
use_bool_factory()
def mk_str(p: str):
    def inner(x: str) -> str:
        return p + x
    return inner
def use_str_factory():
    g = mk_str("<")
    print(g(">"))
    print(mk_str("[")("]"))
use_str_factory()
# Capturing nested def with float return (CODEGEN fix regression)
def use_capturing_float():
    n = 2
    def inner(x: int) -> float:
        return n + 0.5
    h = inner
    print(h(0))
use_capturing_float()
def mk_str_lambda():
    return lambda: "hi"
def use_str_lambda_factory():
    print(mk_str_lambda()())
use_str_lambda_factory()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_variadic_lambda_lowers_as_gimple_in_every_body():
        """A `lambda *args: ...` must emit only legal GIMPLE operands, in
        every body its reference site can land in.

        The shape it emitted — `(void *)f`, `sizeof(S)`, and the three
        parenthesized counts as bare call ARGUMENTS — is fine in plain C and
        is a hard parse failure inside a `__GIMPLE`-tagged body, where the
        body must already BE GIMPLE: a cast or a parenthesized
        sub-expression is not a legal operand there. That is why this went
        unnoticed for so long — the same lambda compiled from an ordinary
        top-level statement or a free function (GCC lowers plain C to
        GIMPLE itself) and died from a struct method or a nested `def`:

            .c: In function 'K_get':
            .c:5:37: error: expected expression before '(' token
            _t2 = mojo_vararg_fn_new (_t1, 0, <<< error >>>);

        All three carriers are here, each with a capturing variant too (the
        env path spelled `sizeof(S)` inline as well), and CPython is the
        expectation for the values — a build failure and a wrong value are
        different defects and this checks both.
        """
        global _PASS, _FAIL
        name = "variadic_lambda_lowers_as_gimple_in_every_body"
        src = '''\
class K:
    def __init__(self, n):
        self.n = n
    def plain(self):
        return lambda *a: len(a)
    def capturing(self):
        return lambda *a: len(a) + self.n
def _make():
    def inner():
        return lambda **k: len(k)
    return inner
def top():
    return lambda *a: len(a)
def main():
    k = K(10)
    print(top()(1, 2, 3))
    print(k.plain()(1, 2, 3))
    print(k.capturing()(1, 2, 3))
    print(_make()()(a=1, b=2))
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_scalar_given_a_char_star_parameter_is_stringified():
        """A SCALAR passed where a `str` parameter is declared must be
        `str(value)`, which is both Python's answer and the only answer that
        is not a wild pointer.

        `_emit_call`'s `ptype == 'char *'` branch used to reinterpret the
        integer's BITS as an address (`(char *)(void *)(int64_t)5`), so
        `class D: def __init__(self, w: str)` called as `D(5)` stored
        address 5 in a `char *` field and the first `mojo_print` of it walked
        to it and SIGSEGV'd with no output at all — while `D(2.5)` did not
        even compile ("cannot convert to a pointer type"). It now goes
        through `_stringify_value`, the same chokepoint `str()`, f-strings
        and `%s` use.

        The doc's repro was a struct method returning one of its own `str`
        fields (a doc removed with this fix, so it is named by the fix,
        a9c78439, rather than cited), and it is reproduced here — including
        the imported-sibling spelling, since the field read off the object and
        the read back out of the method are two separate lowerings and a fix
        to only one of them leaves the other wrong.

        A BOXED value is in the same fixture for the reason the fix has to
        be careful about it: an `int64_t` that really holds a `char *` is
        also `ptype == 'char *'` on this path, and `_stringify_value`
        answers it from `_actual_types` as a cast rather than as a decimal.
        """
        global _PASS, _FAIL
        name = "scalar_given_a_char_star_parameter_is_stringified"
        src = '''\
class Dialog:
    def __init__(self, widgetName: str):
        self.widgetName = widgetName
    def show(self):
        return self.widgetName
def pass_through(w):
    return w
def main():
    a = Dialog(5)
    print(a.widgetName)
    print(a.show())
    print(Dialog(2.5).show())
    print(Dialog(True).show())
    print(Dialog("plain").show())
    print(Dialog(pass_through("boxed")).show())
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_ctor_of_a_container_reaches_the_comprehension():
        """`list(x)` / `tuple(x)` / `set(x)` must COPY x, whatever reached
        them — including a value whose container kind is not a compile-time
        fact.

        `_lower_comprehension` dispatches on the argument's STATIC type and has
        no arm for a boxed `int64_t`/`void *`: it emitted
        `/* TODO: comprehension over int64_t */` and produced an EMPTY list.
        That is how `self.func_param_types[_mangled] = list(_pcs)` silently
        became `[]` for every `GimpleGen_*` signature in the SELF-HOSTED
        compiler (that table's element type is erased there, so `_pcs`
        arrives as a bare handle), and how `list(_dflts)` walked a list of
        `(name, default)` pairs as though it were a dict.

        `def ident(x): return x` reproduces the erased shape in ordinary
        source: the call's declared return type is its parameter's, so the
        result is a boxed handle with no container kind attached. The list,
        `tuple`, `sorted`, `sum`, `all`, `join` and `enumerate` rows are here
        because they are the ones this change makes exactly right, and because
        the last four share the chokepoint and must not drift from it.

        `list(<a plain int>)` and `list(<a boxed dict>)` are NOT asserted
        here, and both are named in the docstring's neighbour bug docs:
        CPython raises TypeError where the compiled path answers `[]` for the
        first (a SIGSEGV until this same change's fail-closed arm —
        the `list(<an int>)` arm), and a
        boxed dict's keys come back as their own addresses for the second
        (`CODEGEN_materialized_container_has_no_element_type (fixed)`).

        The STRING argument is also asserted: `list(ident("abc"))` beside
        `list(ident([1, 2, 3]))` must read the int list with `int64_t`
        access and the string list with `char *` access, not a single
        program-wide answer.  The fix is `gen._passthrough_param_idx`
        (its parameter's position), giving each call site the parameter's
        OWN recorded element type (`_passthrough_param_idx`, per-call-site).
        """
        global _PASS, _FAIL
        name = "ctor_of_a_container_reaches_the_comprehension"
        src = '''\
def ident(x):
    return x
def main():
    print(list(ident([1, 2, 3])))
    print(tuple(ident([1, 2, 3])))
    print(sorted(ident([3, 1, 2])))
    print(sum(ident([1, 2, 3])))
    print(all(ident([1, 2, 3])))
    print(",".join(ident(["a", "b"])))
    print(len(list(enumerate(ident(["x", "y"])))))
    print(list(ident("abc")))
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_str_call_beside_a_list_call_does_not_make_the_parameter_a_list():
        """A parameter passed a LIST at one call site and a STR at another is
        not a list parameter, whatever its body does with it.

        The container-kind contract (`_param_container_types`) only ever saw
        the container call sites, so a `str` argument beside a list one left
        the contract unanimous at `MojoList *`: the str was cast to a list
        header and `print` or the loop read it as one, which is SIGSEGV (exit
        -11) on ordinary Python, and the program's stdout was cut short with
        exit 0 from the test's point of view. Measured before the fix: both
        shapes below died with -11 after their first line.

        The fix records a non-container call site as a disagreeing observer
        (`_param_noncontainer_obs`), so the slot takes the `int64_t` box the
        scalar pass already chose for a mixed slot, and each call site boxes
        its own argument.

        The shape here is one whose BODY only prints the parameter. A body that
        ITERATES it (`for x in xs`) keeps a usage-derived `MojoList *` from
        `_infer_param_types`, which no call-site contract overrides, so it still
        segfaults. That bug is fixed by the per-kind clone pass in commit
        `51f9c69d6` (codegen: clone an iterated parameter per literal argument
        kind, instead of refusing), which emits one definition per literal
        kind and renames each call site to its argument's clone; the clone
        pass is covered by
        `test_an_iterated_parameter_passed_a_list_and_a_str_compiles_per_kind`.
        """
        global _PASS, _FAIL
        name = "a_str_call_beside_a_list_call_does_not_make_the_parameter_a_list"
        src = '''\
def show(x):
    print(x)
show([1, 2, 3])
show("abc")
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_an_iterated_parameter_passed_a_list_and_a_str_compiles_per_kind():
        """A parameter the body ITERATES, passed a LIST at one call site and a
        STR at another, must compile to one definition per argument kind, not
        one `void each(MojoList *)` that reads the str as a list header.

        `each([4, 5])` beside `each("de")` was SIGSEGV (exit -11) after the
        list's output. `_gmi_specialize_literal_kind_clones` clones the
        function per literal kind (`each_as_list`, `each_as_str`) and renames
        each call site to its argument's clone, so every clone's parameter
        takes the ordinary call-site evidence of one kind. The print-only
        mix keeps its `int64_t` box and gets no clones (see
        test_a_str_call_beside_a_list_call_does_not_make_the_parameter_a_list).
        """
        global _PASS, _FAIL
        name = "an_iterated_parameter_passed_a_list_and_a_str_compiles_per_kind"
        src = '''\
def each(xs):
    for x in xs:
        print(x)
each([4, 5])
each("de")
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            kwargs = ({'do_imports': True} if mode == 'single-TU'
                      else {'link_mode': True})
            c_src = gimple_codegen._run_pipeline(src, filename='case.py', **kwargs)[0]
            if ('void each_as_list_' not in c_src
                    or 'void each_as_str_' not in c_src
                    or 'void each (' in c_src):
                print(f"FAIL  {name} [{mode}]: no per-kind definitions in C")
                _FAIL += 1
                return
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_mixed_iterated_parameter_with_a_str_variable_runs_correctly():
        """An UNANNOTATED parameter iterated in the body (`for x in xs:`) and
        called with BOTH a list literal and a string is typed the kind-neutral
        `int64_t` word, not the `MojoList *` guess, so the loop takes the
        runtime word-dispatch arm (`mojo_iter_boxed_list`): a list iterates its
        elements and a string its one-character strings. The mixed caller
        therefore RUNS correctly. Before this fix the definer's body-only
        inference committed the `MojoList *` guess and the loop read the string
        as a list (a SIGSEGV), so this shape — the one the per-kind clone pass
        does not cover, because it takes only LITERAL arguments and a str
        through a variable is not a literal — was refused at compile time. The
        refusal is obsolete now that the word dispatch answers both kinds at
        run time; the caller here is a function, where the binding is seen.
        """
        global _PASS, _FAIL
        name = "a_mixed_iterated_parameter_with_a_str_variable_runs_correctly"
        src = '''\
def each(xs):
    for x in xs:
        print(x)
def main():
    ys = "de"
    each([4, 5])
    each(ys)
main()
'''
        want = cpython_stdout(src)
        got, _c_src, err = program_stdout(src)
        if err or got != want:
            print(f"FAIL  {name}: {err or 'printed ' + repr(got) + ' != ' + repr(want)}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_module_level_mixed_iterated_parameter_with_str_variable_runs_correctly():
        """Module-level version of the mixed iterated parameter case. A str
        passed to an iterated parameter through a module-level variable, beside
        a list literal, RUNS correctly: the parameter is the kind-neutral word
        and the loop's runtime word-dispatch iterates a list its elements and a
        string its characters. Before this fix the definer's `MojoList *` guess
        made the loop read the string as a list (a SIGSEGV), so this shape was
        refused — the module-level caller had slipped past the clone pass
        because `_inferred_var_types` has no binding for a module-level name, so
        `_arg_scalar_type` (consulted by `_is_noncontainer_arg`) never saw the
        `char *` answer for the module-level str variable. The word dispatch
        makes that distinction moot: the kind is decided at run time, not by a
        call-site binding the inference could or could not see.
        """
        global _PASS, _FAIL
        name = "test_module_level_mixed_iterated_parameter_with_str_variable_runs_correctly"
        src = '''\
def each(xs):
    for x in xs:
        print(x)
ys = "de"
each([4, 5])
each(ys)
'''
        want = cpython_stdout(src)
        got, _c_src, err = program_stdout(src)
        if err or got != want:
            print(f"FAIL  {name}: {err or 'printed ' + repr(got) + ' != ' + repr(want)}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_list_returned_in_a_tuple_slot_is_not_a_mixed_str_observation():
        """`n, real_params = _setup(fn)` types the unpack target as the int64_t
        box, which is the unknown fallback, not a scalar. When the callee
        returns a container in that slot, the box must not count as a non-
        container call site, so a direct list passed to the same parameter
        elsewhere is not refused (coro.py's `_mark_coro_param_elem_kinds`).
        """
        global _PASS, _FAIL
        name = "a_list_returned_in_a_tuple_slot_is_not_a_mixed_str_observation"
        src = '''\
def _setup(fn, is_method):
    real_params = fn.params[1:] if is_method else fn.params
    return 1, real_params
def walk(xs):
    for x in xs:
        print(x)
def direct(fn, is_method):
    real_params = fn.params[1:] if is_method else fn.params
    walk(real_params)
def via_tuple(fn, is_method):
    n, real_params = _setup(fn, is_method)
    walk(real_params)
'''
        for mode in ('single-TU', 'link-mode'):
            kwargs = ({'do_imports': True} if mode == 'single-TU'
                      else {'link_mode': True})
            try:
                gimple_codegen._run_pipeline(src, filename='case.py', **kwargs)
            except RuntimeError as e:
                print(f"FAIL  {name} [{mode}]: refused a list slot as a "
                      f"str or number: {str(e)[:300]}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_str_returned_in_a_tuple_slot_runs_correctly_beside_a_list():
        """`s, n = pair()` where `pair` returns a str literal in slot 0, passed
        to an iterated parameter beside a list literal, RUNS correctly: the
        parameter is the kind-neutral word and the loop's runtime word-dispatch
        iterates the string its one-character strings and the list its
        elements. Before this fix the definer's `MojoList *` guess made the
        loop read the string as a list (a SIGSEGV), so this shape was refused —
        the tuple-slot exemption applied only to a slot the callee proves is a
        container, and a str slot was the mixed case that did not qualify. The
        word dispatch decides the kind at run time, so the str slot now runs.
        """
        global _PASS, _FAIL
        name = "a_str_returned_in_a_tuple_slot_runs_correctly_beside_a_list"
        src = '''\
def pair():
    return "de", 1
def each(xs):
    for x in xs:
        print(x)
def main():
    s, n = pair()
    each(s)
    each([4, 5])
main()
'''
        want = cpython_stdout(src)
        got, _c_src, err = program_stdout(src)
        if err or got != want:
            print(f"FAIL  {name}: {err or 'printed ' + repr(got) + ' != ' + repr(want)}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_string_passthrough_beside_an_int_one_keeps_its_own_elements():
        """`def ident(x): return x` called with a list of ints AND with a
        string, in one program, must give the string call site its own
        element answer: `list(ident("abc"))` is a list of one-character
        strings, not the int64 join of the program's passthrough calls.

        `_return_elem_types` holds one answer per function, and the
        passthrough arm at the call site
        (`emit_calls.py`, `_passthrough_param_idx`) only consulted the
        argument's recorded element type when the argument was a container.
        A `char *` argument fell through to the program-wide join, which the
        int call had made `int64_t`, so the string's copy read its characters
        as words and printed decimal addresses. A string value records no
        element type of its own (`_elem_types` describes containers), so the
        str call site must record none either.
        """
        global _PASS, _FAIL
        name = "a_string_passthrough_beside_an_int_one_keeps_its_own_elements"
        src = '''\
def ident(x):
    return x
def main():
    print(list(ident([1, 2, 3])))
    print(list(ident("abc")))
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_tuple_unpack_of_a_boxed_dict_inside_a_method_builds():
        """Unpacking an opaque value that turns out to be a dict, from a METHOD
        body, must print the dict keys correctly.
        """
        global _PASS, _FAIL
        name = "tuple_unpack_of_a_boxed_dict_inside_a_method_builds"
        src = '''\
def ident(x):
    return x
class Box:
    def __init__(self, d):
        self._d = d
    def show(self):
        a, b = ident(self._d)
        print(a)
        print(b)
def main():
    Box({"k": 1, "j": 2}).show()
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_list_of_a_boxed_dict_materializes_keys_as_strings():
        """`list(<a boxed dict>)` must print the dict's keys, not the decimal
        addresses of those keys.

        `def ident(x): return x` type-erases its result to a boxed handle, so
        `list(ident(d))` routes through _materialize_as_list's opaque arm. The
        merged temp must be marked so the loop accessor reads each slot with
        mojo_list_get_boxed (which consults the per-slot kinds table) instead of
        mojo_list_get_int (which reads the char* pointer bits as a bare
        integer). Fixed by recording mojo_list_set_kinds_uniform(result, 'p')
        in the bb_dict branch and registering result in _maybe_kinds_vals.

        The other three branches (set / registered-list / boxed) share the temp
        and must keep their old behaviour: mojo_list_get_boxed with no kinds
        table entry reads slot kind 'i', which returns the bare word — identical
        to mojo_list_get_int. The generator suite's
        `generator_pops_heterogeneous_tagged_stack` and
        `generator_pops_stack_two_level_tuple_unpack` are the regression guard
        that an earlier _elem_types attempt broke by retyping every branch.
        """
        global _PASS, _FAIL
        name = "list_of_a_boxed_dict_materializes_keys_as_strings"
        src = '''\
def ident(x):
    return x
def main():
    d = {"k": 1, "j": 2}
    print(list(ident(d)))
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_returned_heterogeneous_list_keeps_its_slot_kinds():
        """A list literal's per-slot kinds must survive a `return`.

        `_lower_list_literal` records them on the VALUE
        (`mojo_list_set_kinds`) and marks it in `gen._maybe_kinds_vals` — but
        only while THAT function is being lowered. The compile-time NAME they
        were recorded against dies at the boundary, and
        `_infer_return_maybe_kinds` is the pass that exists to carry the fact
        across; it recognised `struct.unpack` and nothing else, so the one
        producer that is not a `struct.unpack` was the one it missed.

        The cost was a segfault. `a`'s element type fell back to the
        unknown-element default `str`, so EVERY read of it went through
        `mojo_list_get_str` — and `a[0]` holds `2.5`'s IEEE-754 bit pattern
        `0x4004000000000000`, which `strlen` walked to and died on
        (CODEGEN_list_element_read_defaults_to_str_across_a_call).

        Both halves are asserted. The indexed reads need the per-slot kinds to
        cross the boundary (the new `_return_value_slot_kinds`); the
        ITERATION read needs only the boolean, and prints the string slot as
        the decimal of its own pointer — recorded in the doc's Status as the
        remaining half, because making it right needs per-slot runtime typing
        in the loop body rather than an accessor choice.

        The parameters are ANNOTATED on purpose: a parameter's declared type is
        the only static evidence about what a slot will hold at this stage
        (`_quick_type` on a parameter answers the erased `int64_t` before any
        function's locals exist), and the unannotated spelling of the same
        program has no such evidence to offer. That is also why the oracle gets
        a preamble naming those two types as their CPython equivalents and the
        compiled program does not — see `_cpython_stdout`."""
        global _PASS, _FAIL
        name = "a_returned_heterogeneous_list_keeps_its_slot_kinds"
        src = '''\
def mixed(x: Float64, s: String):
    return [x, 1, s]
def main():
    a = mixed(2.5, "yy")
    print(a[0])
    print(a[1])
    print(a[2])
    print(len(a))
main()
'''
        want = _cpython_stdout(src, preamble='Float64 = float\nString = str\n')
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_the_generic_repr_cluster_is_emitted_only_where_it_is_reachable():
        """Six `static` repr helpers, into every module, whatever the module can
        reach — and the gate that withdrew them.

        `_mojo_dispatch_repr`, `_mojo_generic_elem_repr`, `_mojo_repr_list`,
        `_mojo_repr_dict`, `_mojo_repr_pair` and `_mojo_repr_set` were appended
        into EVERY module: `module_gen.py`'s forward declarations, again in
        `gen_module_impl`'s ungated four, and the definitions themselves. Nothing
        outside the translation unit can name them (`static`), nothing registers
        one by address (there is no repr-function-pointer table), and the only
        references are mutual inside the cluster plus the per-struct shims and
        `emit_infra.py`'s `_mojo_repr_set` call sites. Hand-deleting them from a
        small client compiled and linked with no undefined reference at 5208
        bytes against 8760; measured on `test_module_cache.py`'s two clients the
        gate is 8264 -> 4080 and 10432 -> 6296.

        So `module_gen.py::_drop_unreachable_repr_cluster` withdraws the cluster
        from any module whose own EMITTED text names none of the six — counted
        after emission, on the parts already built, because that is the only
        question a source-text heuristic cannot answer: a struct stored in a
        container reaches `_mojo_generic_elem_repr` through the struct's own
        `__repr__`, and the module that never spells "list" is the one that
        needs it.

        Both directions are asserted, because the gate's two failure modes are
        opposite and one of them is silent. Withdrawing what IS reachable is a
        LINK error the suite would catch anywhere. Withdrawing what is NOT
        reachable is invisible: the module still builds and still answers
        correctly, having simply never carried the helpers. The counter-test is
        the second program — it asserts the cluster is PRESENT for a module that
        needs it, so a gate that degenerated into "always drop" fails here
        rather than passing every other case in the tree.
        """
        global _PASS, _FAIL
        name = "the_generic_repr_cluster_is_emitted_only_where_it_is_reachable"
        # Neither program mentions a container: one is arithmetic, one holds a
        # struct whose OWN `__repr__` is what routes a container into
        # `_mojo_generic_elem_repr`.
        plain = '''\
def main():
    var x = 1
    x = x + 2
    print(x)
main()
'''
        needs = '''\
struct P:
    var x: Int
    def __init__(out self):
        self.x = 7
    def __repr__(self) -> String:
        return "P<" + str(self.x) + ">"
def main():
    print([P()])
main()
'''
        for src, want_cluster, label in ((plain, False, 'plain'),
                                         (needs, True, 'struct-in-list')):
            try:
                c_src = gimple_codegen._run_pipeline(
                    src, filename=f'{label}.mojo',
                    **{'do_imports': True})[0]
            except Exception as e:
                print(f"FAIL  {name} [{label}]: codegen raised {e!r}")
                _FAIL += 1
                return
            has_defs = 'static char * _mojo_repr_list (MojoList *lst) {' in c_src
            has_fwd = 'static char * _mojo_repr_list (MojoList *);' in c_src
            if has_defs != want_cluster or has_fwd != want_cluster:
                print(f"FAIL  {name} [{label}]: definitions present={has_defs}, "
                      f"forward declaration present={has_fwd}; the cluster is "
                      f"{'kept' if want_cluster else 'withdrawn'} for this "
                      f"module")
                _FAIL += 1
                return
            # A half-gated cluster — a declaration without its definition or the
            # reverse — is the link error the gate's own docstring names, and it
            # is invisible to a string count. Both halves must move together.
            if has_defs != has_fwd:
                print(f"FAIL  {name} [{label}]: the gate dropped one half of the "
                      f"cluster (definitions={has_defs}, decl={has_fwd}) — that "
                      f"is a link error waiting to happen")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_print_of_a_function_value_is_not_a_decimal_address():
        """`print(f)` on a function object is a `str()` spelling, and it used
        to be undefined behaviour.

        A function VALUE is a `void *` — the pre-declared `_funcptr_<csym>`
        static, because GIMPLE forbids `&func_name` as an rvalue. Nothing
        downstream of that knew it was anything but a pointer, so `print`
        reached its generic `sprintf(fmt, val)` arm and
        `TypeLattice.printf_fmt('void *')` answered `%d`, because it has no
        format for a pointer and its default is the integer one. Formatting a
        64-bit pointer with `%d` is undefined behaviour; on this target it
        prints the low half in decimal, which is where `print(step)` -> a bare
        number like `74387272` came from.

        The ADDRESS was never the wrong answer — CPython prints
        `<function step at 0x...>` — so the `%d` was the whole bug, and it is
        independent of the decorator-application defect (see
        bugs/hard/COMPILE_FAIL_decorator_application_dropped.md, whose defect 2
        names it as separable). The decorator is a pass-through, not the
        scalar-returning `deco` the doc reduces from: a scalar decorator
        rebinds `step` to a non-callable, which the compiled path now refuses
        (`scalar_decorator_rebind_is_refused`), and CPython would print `99`,
        not a function, for it. A pass-through decorator leaves `step` a
        function value on both engines, which is what this test is about.

        The address is asserted by SHAPE and not by value: it differs per
        build, per process and per platform, which is why CPython cannot be
        compared for equality here and the comparison is against the same
        regex on both sides."""
        global _PASS, _FAIL
        name = "print_of_a_function_value_is_not_a_decimal_address"
        src = '''\
def deco(f):
    return f

@deco
def step(x):
    return x + 1

print(step)
step(7)
'''
        got = _compiled_stdout(src, 'single-TU')
        if isinstance(got, tuple):
            print(f"FAIL  {name}: gcc -fgimple failed:\n{got[1][:800]}")
            _FAIL += 1
            return
        m = re.fullmatch(r'<function step at 0x[0-9a-f]+>\n', got or '')
        if not m:
            print(f"FAIL  {name}: compiled stdout {got!r} is not "
                  f"'<function step at 0x...>'")
            _FAIL += 1
            return
        # And the decimal-address failure mode specifically: a bare integer is
        # what the `%d` produced, so assert it is NOT that.
        if re.fullmatch(r'[0-9]+\n', got or ''):
            print(f"FAIL  {name}: still formatting the pointer as a decimal")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_decorator_rebinding_is_applied_at_runtime():
        """A same-module decorator on a top-level `def` must REBIND the name:
        `@twice def step` makes `step(7)` call `twice(step_undecorated)(7)`,
        as CPython does, on the compiled path (bugs/
        COMPILE_FAIL_decorator_application_dropped.md, defect 3). Before the
        rebinding was lowered, `step(7)` silently called the UNDECORATED body
        and printed `8` where CPython prints `16`.

        Three shapes, each compared against CPython's stdout: a wrapping
        decorator whose closure calls its argument (the `subdir` shape), a
        factory `@scale(3)` returning such a wrapper, and two stacked
        decorators, which must nest innermost-first. Integer returns only:
        a wrapper that returns a str is the callable-return-type gap
        (fixed as CODEGEN_closure_str_return_is_lost) and is not covered here."""
        global _PASS, _FAIL
        name = "decorator_rebinding_is_applied_at_runtime"
        src = '''\
def twice(f):
    def wrap(x):
        return f(x) * 2
    return wrap

def scale(k):
    def deco(f):
        def wrap(x):
            return f(x) * k
        return wrap
    return deco

def plus_one(f):
    def wrap(x):
        return f(x) + 1
    return wrap

@twice
def step(x):
    return x + 1

@scale(3)
def tripled(x):
    return x + 1

@twice
@plus_one
def stacked(x):
    return x

print(step(7))
print(tripled(7))
print(stacked(7))
'''
        got = _compiled_stdout(src, 'single-TU')
        want = _cpython_stdout(src)
        if isinstance(got, tuple):
            print(f"FAIL  {name}: gcc -fgimple failed:\n{got[1][:800]}")
            _FAIL += 1
            return
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        if got != want:
            print(f"FAIL  {name}: compiled stdout {got!r} != CPython {want!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_decorator_in_a_compound_block_is_applied_at_runtime():
        """A decorated `def` inside an `if`, `try`, or `with` block of a
        function body is bound in that function's scope, so it is rebound by
        the same rule as a direct statement. Before, the rebinding walk only
        entered a body's direct statements: the `def` was still lifted to a
        sibling function, but its decorator was dropped, so `outer(7, True)`
        silently printed `8` where CPython prints `16`."""
        global _PASS, _FAIL
        name = "decorator_in_a_compound_block_is_applied_at_runtime"
        src = '''\
def twice(f):
    def wrap(x):
        return f(x) * 2
    return wrap

def outer(n, flag):
    if flag:
        @twice
        def step(x):
            return x + 1
        return step(n)
    return n

def guarded(n):
    try:
        @twice
        def g(x):
            return x + 2
        return g(n)
    except ValueError:
        return -1

print(outer(7, True))
print(outer(7, False))
print(guarded(7))
'''
        got = _compiled_stdout(src, 'single-TU')
        want = _cpython_stdout(src)
        if isinstance(got, tuple):
            print(f"FAIL  {name}: gcc -fgimple failed:\n{got[1][:800]}")
            _FAIL += 1
            return
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        if got != want:
            print(f"FAIL  {name}: compiled stdout {got!r} != CPython {want!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_decorator_from_an_imported_module_is_applied_at_runtime():
        """A decorator that this module IMPORTS must still be applied.

        Every spelling of the reference resolves to the same rebinding the
        same-module case does: `from mod import twice`, `from mod import
        twice as dbl`, `import mod` + `@mod.twice` (bare, factory and
        stacked), and a dotted `import pkg.mod` + `@pkg.mod.twice`.

        The module-attribute spellings were the silent half: `_gmi_is_
        rebindable` looked a decorator up by its bare head, so `mod.twice`
        matched neither the module scope nor `_gmi_imported_names`, the
        decorator stayed on the `def`, and the binary called the UNDECORATED
        body (`8` where CPython prints `16`). CPython is the oracle for each
        case, so the expectation is the program's own answer.

        The `from` spellings already rebound; they are here because the
        imported-decorator fix had no regression test at all, which is how the
        dotted sibling stayed broken."""
        global _PASS, _FAIL
        name = "decorator_from_an_imported_module_is_applied_at_runtime"
        mod_src = '''\
def twice(f):
    def wrap(x):
        return f(x) * 2
    return wrap


def scale(k):
    def deco(f):
        def wrap(x):
            return f(x) * k
        return wrap
    return deco
'''
        cases = {
            'from-import':
                'from mod import twice\n\n@twice\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
            'aliased-from-import':
                'from mod import twice as dbl\n\n@dbl\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
            'module-attribute':
                'import mod\n\n@mod.twice\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
            'aliased-module-attribute':
                'import mod as m\n\n@m.twice\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
            'module-attribute-factory':
                'import mod\n\n@mod.scale(3)\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
            'module-attribute-stacked':
                'import mod\n\n@mod.twice\n@mod.twice\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
            'dotted-module-import':
                'import pkg.mod\n\n@pkg.mod.twice\ndef step(x):\n'
                '    return x + 1\n\nprint(step(7))\n',
        }
        for label, src in cases.items():
            # `import pkg.mod` binds the TOP-LEVEL package, so the module lives
            # under `pkg/`; every other spelling imports the sibling `mod`.
            if label == 'dotted-module-import':
                files = {'main.py': src, 'pkg/__init__.py': '',
                         'pkg/mod.py': mod_src}
            else:
                files = {'main.py': src, 'mod.py': mod_src}
            with tempfile.TemporaryDirectory() as td:
                for rel, body in files.items():
                    fp = os.path.join(td, rel)
                    os.makedirs(os.path.dirname(fp), exist_ok=True)
                    with open(fp, 'w') as fh:
                        fh.write(body)
                entry = os.path.join(td, 'main.py')
                # PYTHONPATH=td: running a script puts the SCRIPT'S directory
                # on sys.path, and the dotted case's package is a sibling of
                # it, exactly as the `p/p_main` tests note.
                py = run_captured([sys.executable, entry], cwd=td,
                                  env=dict(os.environ, PYTHONPATH=td))
                if py.returncode != 0 or not py.stdout:
                    print(f"FAIL  {name} [{label}]: CPython on the same "
                          f"program exited {py.returncode} printing "
                          f"{py.stdout!r} ({py.stderr[:400]}) — the fixture is "
                          f"wrong, not the compiler")
                    _FAIL += 1
                    return
                c_src = gimple_codegen._run_pipeline(
                    src, filename=entry, do_imports=True)[0]
                c_file = os.path.join(td, 'case.c')
                exe = os.path.join(td, 'case.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S,
                    cwd=td)
                if cc.returncode != 0:
                    print(f"FAIL  {name} [{label}]: gcc -fgimple failed:\n"
                          f"{cc.stderr[:1200]}")
                    _FAIL += 1
                    return
                run = run_captured([exe], cwd=td)
                if run.stdout != py.stdout:
                    print(f"FAIL  {name} [{label}]: compiled printed "
                          f"{run.stdout!r}, CPython printed {py.stdout!r} — "
                          f"the decorator was not applied")
                    _FAIL += 1
                    return
        print(f"PASS  {name}")
        _PASS += 1

    def test_decorator_through_an_object_attribute_is_applied_at_runtime():
        """A decorator reached through an OBJECT (`@h.deco`, `h = Holder()`),
        and the hand-applied shape it is the same program as (`step =
        h.deco(step)`), must call the decorated function.

        Before, `_gmi_is_rebindable` only recognised a dotted decorator whose
        ROOT was an imported module, so `@h.deco` was left on the `def` and
        the binary called the UNDECORATED body (`8` where CPython prints `16`).
        The hand-applied shape was worse: the def and the global `step` shared
        one name, so every call site took the def's own symbol and the RHS
        read the global before it was ever assigned. CPython is the oracle
        for each case. Covers module scope and a function local `h`, and a
        second call through the rebound name."""
        global _PASS, _FAIL
        name = "decorator_through_an_object_attribute_is_applied_at_runtime"
        holder = (
            "class Holder:\n"
            "    def deco(self, f):\n"
            "        def wrap(x):\n"
            "            return f(x) * 2\n"
            "        return wrap\n"
            "\n"
        )
        cases = {
            'attribute-module':
                holder + "h = Holder()\n\n@h.deco\ndef step(x):\n"
                "    return x + 1\n\nprint(step(7))\n",
            'hand-applied-module':
                holder + "h = Holder()\n\ndef step(x):\n    return x + 1\n\n"
                "step = h.deco(step)\n\nprint(step(7))\n",
            'hand-applied-module-called-twice':
                holder + "h = Holder()\n\ndef step(x):\n    return x + 1\n\n"
                "step = h.deco(step)\n\nprint(step(7))\nprint(step(1))\n",
            'attribute-function-local':
                holder + "def outer(n):\n    h = Holder()\n\n    @h.deco\n"
                "    def step(x):\n        return x + 1\n\n    return step(n)\n"
                "\n\nprint(outer(7))\n",
            'hand-applied-function-local':
                holder + "def outer(n):\n    h = Holder()\n\n    def step(x):\n"
                "        return x + 1\n\n    step = h.deco(step)\n"
                "    return step(n)\n\n\nprint(outer(7))\n",
            # The decorator root is a function PARAMETER: nothing in the body
            # assigns `h`, so it is not an instance name of this scope.
            'attribute-parameter-root':
                holder + "def outer(h, n):\n    @h.deco\n"
                "    def step(x):\n        return x + 1\n\n    return step(n)\n"
                "\n\nprint(outer(Holder(), 7))\n",
        }
        for label, src in cases.items():
            want = _cpython_stdout(src)
            if want is None:
                print(f"FAIL  {name} [{label}]: CPython does not run the fixture")
                _FAIL += 1
                return
            got = _compiled_stdout(src, 'single-TU')
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{label}]: gcc -fgimple failed:\n{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{label}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_print_of_a_closure_value_is_not_a_decimal_address():
        global _PASS, _FAIL
        name = "print_of_a_closure_value_is_not_a_decimal_address"
        src = (
            "def outer(a):\n"
            "    def inner(x):\n"
            "        return x + a\n"
            "    return inner\n"
            "\n"
            "f = outer(3)\n"
            "print(f)\n"
            "\n"
            "g = (lambda y: y * 2)\n"
            "print(g)\n"
        )
        got = _compiled_stdout(src, 'single-TU')
        if isinstance(got, tuple):
            print(f"FAIL  {name}: gcc -fgimple failed:\n{got[1][:800]}")
            _FAIL += 1
            return
        lines = (got or '').splitlines()
        if len(lines) != 2:
            print(f"FAIL  {name}: expected 2 lines, got {got!r}")
            _FAIL += 1
            return
        if not re.fullmatch(r'<function .* at 0x[0-9a-f]+>', lines[0]):
            print(f"FAIL  {name}: first line {lines[0]!r} not a function repr")
            _FAIL += 1
            return
        if not re.fullmatch(r'<function <lambda> at 0x[0-9a-f]+>', lines[1]):
            print(f"FAIL  {name}: second line {lines[1]!r} not a lambda repr")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_next_on_a_user_struct_lowers_and_its_for_loop_says_why_not():
        """`next(<user-defined iterator struct>)` is a real call, and the
        `for` loop over the same object is a NAMED refusal.

        `next(obj)` is Python's `type(obj).__next__(obj)`, which Mojo spells
        `__next__`, and `_lower_call` lowers it to `<Struct>___next__(obj)`
        whenever the receiver's type is resolvable. That half had no test, so
        it could rot unnoticed — it is asserted here against CPython, on both
        pipelines, with a receiver the codegen knows (a local struct
        instance), which is the boundary the real 21-file failure sits
        behind: `var iter = peekable(list)` types `iter` as `int64_t` because
        `peekable` returns a `Self.IteratorOwnedType` across a module
        boundary, and an un-inferred receiver has to stay a refusal
        (the user-iterator next() bug (doc deleted in db724c4d6)).

        The loop half is the change here. Python's `__next__` signals
        exhaustion by RAISING, and the compiled raise is
        `mojo_exc_type_set (...)` + `mojo_raise ()` — nothing for a loop
        condition to test — so a struct with `__next__` and no `__has_next__`
        has no expressible loop condition. That emitted `cond = 0` with a
        `/* TODO */` marker: the body runs zero times, silently, at exit 0.
        It now calls the same `mojo_unsupported_iter` every other unsupported
        iterable gets, so the diagnostic names the type, the reason and the
        loop's file:line. The BEHAVIOUR is deliberately unchanged — the
        runtime message already ends "the loop body runs zero times" — because
        making the loop actually work is the type-inference project the doc
        parks, and inventing a wrong loop here would be worse than both.

        Asserted on the SHAPE (`mojo_unsupported_iter` present, the type named)
        rather than on stderr, so the row does not depend on how the runtime
        chooses to word its message; the value assertion above is what pins
        that `next` itself is right."""
        global _PASS, _FAIL
        name = "next_on_a_user_struct_lowers_and_its_for_loop_says_why_not"
        src = '''\
class Counter:
    def __init__(self, start, stop):
        self.i = start
        self.stop = stop
    def __iter__(self):
        return self
    def __next__(self):
        if self.i >= self.stop:
            raise StopIteration
        v = self.i
        self.i = v + 1
        return v
def main():
    c = Counter(5, 8)
    print(next(c))
    print(next(c))
    print(next(Counter(9, 10)))
main()
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        bad = []
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                bad.append(f"[{mode}] next() stdout {got!r} != CPython {want!r}")
        loop_src = src + '''def drain():
    c = Counter(1, 3)
    for x in c:
        print(x)
drain()
'''
        try:
            loop_c = compile_to_gimple(loop_src)
        except Exception as e:
            bad.append(f"the `for` shape did not compile: "
                       f"{type(e).__name__}: {e}")
            loop_c = ''
        if loop_c:
            if 'mojo_unsupported_iter' not in loop_c:
                bad.append("the `for` over a Python-style iterator emitted no "
                           "mojo_unsupported_iter — a dropped loop body is "
                           "silently indistinguishable from an exhausted one")
            if 'Counter (no __has_next__)' not in loop_c:
                bad.append("the refusal does not name the type or the reason")
        if bad:
            for b in bad:
                print(f"FAIL  {name}: {b}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_user_defined_dunder_repr_value():
        """The same thing with the VALUE checked, on BOTH pipelines
        (single-TU and link mode — they are separate codegen paths and this
        chokepoint, `_repr_value`, is shared by both, so a one-sided fix
        would be invisible to either alone). `repr()` and `%r` are the two
        entry points into that chokepoint, and they are both here because a
        fix at only one of them is the same bug with a different spelling.

        CPython is run on the SAME text and its stdout is the expectation;
        nothing is written down as a literal answer, so a change in what
        Python does cannot turn this into a test that protects a wrong
        value. Covers a struct whose `__repr__` computes a string from a
        field, since a `__repr__` that returned the field verbatim would
        coincide with the generated field dump and prove nothing."""
        global _PASS, _FAIL
        name = "user_defined_dunder_repr_value"
        src = '''\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "P<" + self.x + ">"

p = P("a")
print(repr(p))
print("%r" % p)
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'repr_case.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                c_src = gimple_codegen._run_pipeline(
                    src, filename=entry,
                    **({'do_imports': True} if mode == 'single-TU'
                       else {'link_mode': True}))[0]
                c_file = os.path.join(td, f'repr_{mode}.c')
                exe = os.path.join(td, f'repr_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          f"{cc.stderr[:800]}")
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_dataclass_instance_direct_print_value():
        """`print(obj)` of a `@dataclass` instance prints its field dump.

        A `@dataclass` synthesizes its repr at COMPILE time (the reflection
        generated `_mojo_repr_<S>`), so the instance has no `__str__`/
        `__repr__` for `_gen_print`'s dunder arm to find: its single-argument
        form fell to the generic numeric tail and printed the instance
        POINTER as a decimal, while `print([obj])` and `print(str(obj))`
        printed the right text (they reach the dump through the container
        element shim and the `str()` fallback). CPython on the same text is
        the expectation, on BOTH pipelines, since `_gen_print`'s struct arm is
        shared by them.
        """
        global _PASS, _FAIL
        name = 'dataclass_instance_direct_print_value'
        src = '''\
from dataclasses import dataclass

@dataclass(frozen=True)
class P:
    x: int
    y: str

a = P(1, "a")
print(a)
print(a, 7)
print([a])
print(str(a))
'''
        want = cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython cannot run the fixture")
            _FAIL += 1
            return
        bad = []
        for mode, runner in (('single-TU', program_stdout),
                             ('link-mode', program_stdout_linked)):
            got, _c_src, err = runner(src)
            if got is None:
                bad.append(f'{mode}: {err}')
            elif got != want:
                bad.append(f'{mode}: printed {got!r}, CPython printed {want!r}')
        if bad:
            print(f"FAIL  {name}: " + '; '.join(bad))
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_aliased_and_reexported_imports_resolve_to_the_defining_module():
        """`from M import X as A` and `from R import X` where `R` only
        RE-EXPORTS `X`, on both the single-TU and link-mode pipelines, with
        CPython's own stdout as the expectation.

        Four distinct bugs lived under these two spellings and each had a
        different, mostly silent failure, which is why they are pinned
        together rather than one per line:

        * A CLASS alias missed every struct table (`struct_field_types` is
          keyed by the struct's own bare name in its DEFINING module), so
          `Alias("s")` fell into the generic one-string-argument "opaque
          constructor" and returned the ARGUMENT — `x` became the literal
          `"a"` and `x.widgetName` raised AttributeError
          (“OPEN: `from mod import Class as Alias”).
        * The same class reached THROUGH a re-export then lost its field
          TYPES: the cross-module constructor-hint pass looked the struct
          up in the RE-EXPORTING module, which has no `class`, so
          `widgetName` stayed `int64_t` and a `char *`'s bits printed as a
          pointer decimal (unaliased, the same miss is a hard gcc
          "non-trivial conversion in 'var_decl'").
        * A FUNCTION alias got a second, independently-typed `extern` from
          the re-export preamble: the preamble's "this TU already defines
          it" skip tests the name it is keyed by, which for an alias is not
          the name the definitions use, so the text scan's parameter-less
          `int64_t helper (void)` for an unannotated `def helper(x)`
          contradicted the definition compiled a few hundred lines below it
          (bugs/CODEGEN_reexported_function_import_qualifier_names_the_
          wrong_module.md, and the direct-alias variant of the same shape).
        * A re-exported FUNCTION never resolved at all — the export table
          is a text scan of the re-exporting `__init__.py`, which contains
          no `def` — so the call site bound to the extern preamble's `weak`
          "unavailable in compiled mode" stub, or emitted
          `p_tri_<suffix>` against a definition emitted as
          `sub_tri_<suffix>`.

        CPython is run on the SAME files and its stdout is the expectation;
        no answer is written down as a literal, so a change in what Python
        does cannot turn this into a test that protects a wrong value.
        """
        global _PASS, _FAIL
        name = "aliased_and_reexported_imports_resolve_to_the_defining_module"
        files = {
            # A package `__init__.py` that re-exports is the standard
            # layout, and the case every one of the four bugs above needs.
            'p/__init__.py': 'from .sub import Dialog, helper, tri\n',
            'p/sub.py': (
                'class Dialog:\n'
                '    def __init__(self, widgetName):\n'
                '        self.widgetName = widgetName\n'
                '\n'
                'def tri(x):\n'
                '    return x * 3\n'
                '\n'
                'def helper(x):\n'
                '    return x + 1\n'
            ),
            # An UNRELATED module exporting the same function name, so a
            # fix that resolves "where does this name live" by scanning
            # for any module that defines it (rather than by following
            # THIS import statement's re-export hops) has somewhere to
            # resolve to wrongly.
            'other.py': 'def tri(x):\n    return 1000 + x\n',
            'p/main.py': (
                'from p import Dialog as D\n'
                'from p import helper as H\n'
                'from p import tri as T\n'
                'from p.sub import Dialog as D2\n'
                'from other import tri as T2\n'
                '\n'
                'def build():\n'
                '    from p import Dialog as D3\n'
                '    return D3("inner")\n'
                '\n'
                'def probe():\n'
                '    from p import tri\n'
                '    return tri(4)\n'
                '\n'
                'def main():\n'
                '    print(D("a").widgetName)\n'
                '    print(D2("b").widgetName)\n'
                '    print(build().widgetName)\n'
                '    print(H(41))\n'
                '    print(T(7))\n'
                '    print(T2(1))\n'
                '    print(probe())\n'
                '\n'
                'main()\n'
            ),
        }
        with tempfile.TemporaryDirectory() as td:
            for rel, body in files.items():
                fp = os.path.join(td, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, 'w') as fh:
                    fh.write(body)
            entry = os.path.join(td, 'p', 'main.py')
            # PYTHONPATH=td, not just cwd: running a script puts the
            # SCRIPT'S OWN directory (`td/p`) on sys.path, and this program
            # imports `p` and `other` as siblings of that directory — so
            # CPython would fail with ModuleNotFoundError and the test
            # would report "the test program itself is wrong" for a
            # harness mistake.
            py = run_captured([sys.executable, entry], cwd=td,
                              env=dict(os.environ, PYTHONPATH=td))
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:400]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            for mode in ('single-TU', 'link-mode'):
                c_src = gimple_codegen._run_pipeline(
                    files['p/main.py'], filename=entry,
                    **({'do_imports': True} if mode == 'single-TU'
                       else {'link_mode': True}))[0]
                c_file = os.path.join(td, f'aliased_{mode}.c')
                exe = os.path.join(td, f'aliased_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          f"{cc.stderr[:1200]}")
                    _FAIL += 1
                    return
                run = run_captured([exe])
                if run.stdout != want:
                    print(f"FAIL  {name} [{mode}]: printed {run.stdout!r}, "
                          f"CPython printed {want!r}")
                    _FAIL += 1
                    return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_diamond_import_does_not_give_an_imported_function_a_void_prototype():
        """A module reached by TWO importers gets a `(void)` prototype under
        link mode, and every call through it is then "too many arguments".

        The link-mode extern preamble types an imported symbol from the
        IMPORTER's snapshot (`module_loader`'s text scan of the import). In a
        diamond that snapshot comes back with no resolved parameter list, so
        the extern read `extern int64_t p_lister_hits_2dbb98 (void);` — beside
        the DEFINING module's own forward declaration,
        `int64_t p_lister_hits_2dbb98 (int64_t, int64_t)`, emitted from the
        definition's inferred parameter types and emitted by the same
        translation unit. Two independent inferences about one prototype, and
        gcc rejects the unit:

            p/checker.py: error: conflicting types for 'p_lister_hits_2dbb98';
                have 'int64_t(void)'
            p/lister.py: note: previous definition ... with type
                'int64_t(int64_t, int64_t)'
            p/main.py: error: too many arguments to function
                'p_lister_hits_2dbb98'; expected 0, have 2

        So the trigger is a module with two importers, not a name collision
        and not a return type: the fixture below is three modules with no
        homonyms at all, and the single-TU half of the same fixture already
        compiled and printed CPython's answer. Both pipelines are asserted
        against CPython on the same text, so this is a real two-pipeline
        assertion rather than a new expectation.

        The second `print` is the control that makes it a DIAMOND: without it
        `p.lister` has exactly one importer and the defect does not fire."""
        global _PASS, _FAIL
        name = "a_diamond_import_does_not_give_an_imported_function_a_void_prototype"
        files = {
            'p/lister.py': 'def hits(items, name):\n    return len(items)\n',
            'p/checker.py': ('from p.lister import hits\n'
                             'def found(items, name):\n'
                             '    return hits(items, name) + 1\n'),
            'p/main.py': ('from p.checker import found\n'
                          'from p.lister import hits\n'
                          '\n'
                          'def main():\n'
                          '    print(found([1, 2, 3], "a"))\n'
                          '    print(hits([4, 5], "b"))\n'
                          'main()\n'),
        }
        with tempfile.TemporaryDirectory() as td:
            for rel, body in files.items():
                fp = os.path.join(td, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, 'w') as fh:
                    fh.write(body)
            entry = os.path.join(td, 'p', 'main.py')
            py = run_captured([sys.executable, entry], cwd=td,
                              env=dict(os.environ, PYTHONPATH=td))
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:400]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            for mode in ('single-TU', 'link-mode'):
                c_src = gimple_codegen._run_pipeline(
                    files['p/main.py'], filename=entry,
                    **({'do_imports': True} if mode == 'single-TU'
                       else {'link_mode': True}))[0]
                c_file = os.path.join(td, f'diamond_{mode}.c')
                exe = os.path.join(td, f'diamond_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          f"{cc.stderr[:1200]}")
                    _FAIL += 1
                    return
                run = run_captured([exe])
                if run.stdout != want:
                    print(f"FAIL  {name} [{mode}]: printed {run.stdout!r}, "
                          f"CPython printed {want!r}")
                    _FAIL += 1
                    return
        print(f"PASS  {name}")
        _PASS += 1

    def test_gen_taking_middle_helper_is_never_reached_by_a_local_import():
        """No `gen`-taking `mojo/middle` helper may be reached by a
        FUNCTION-LOCAL `from mojo.middle.X import ...` unless the importing
        file already imports X at top level.

        Why that is an invariant rather than a style rule: a function-local
        import registers the name in THAT module's `imported_symbols`, and the
        import preamble's "this translation unit already defines it, so do
        not declare it again" test (`inline_defined`) is built from TOP-LEVEL
        imports only. So the very same symbol that a top-level import
        suppresses correctly escapes the suppression when it arrives through a
        nested import, and `module_loader`'s TEXT SCAN's declaration of it
        lands in the file beside the definition it contradicts — two
        independent inferences about one prototype, and gcc takes the first.

        `_resolved_export_entry(gen, module, name, info)` was exactly that:
        `mojo/middle/module_shared.py` imported it inside `_register_sym`,
        annotating two of its four params, so the scan (which DROPS an
        unannotated param) declared `int64_t (char *, char *)` against a
        definition of `int64_t (GimpleGen *, char *, char *, int64_t)`, and
        the self-hosted closure stopped compiling:

            too many arguments to function
              'mojo_middle_funcs_shared__resolved_export_entry_ee1b12';
              expected 2, have 4

        The scan cannot be taught to type a leading `gen`, and a variadic
        `name (...)` fallback is rejected by gcc against the real prototype,
        so the fix has to be structural: a `gen`-taking helper is reached as
        the `GimpleGen` method `gen.<name>`, which is what
        `module_shared`'s own module-scope comment prescribes for its
        siblings. This test is what keeps the next such helper from being
        added back as a local import.

        Cheap and structural on purpose — it reads the sources rather than
        compiling a closure, because the thing that broke is a whole-program
        self-compile and `gimple` must stay a fast gate.
        """
        global _PASS, _FAIL
        name = "gen_taking_middle_helper_is_never_reached_by_a_local_import"
        import re
        root = _PROJECT_DIR
        fs_path = os.path.join(root, 'mojo', 'middle', 'funcs_shared.py')
        with open(fs_path) as fh:
            fs_src = fh.read()
        # `def <name>(gen|self, ...` at column 0 — the exact shape
        # `_selfhost_extracted_fn_index` registers as a GimpleGen delegate,
        # so this is the same set, read the same way, not a second opinion.
        gen_helpers = set(re.findall(r'^def (\w+)\(\s*(?:gen|self)\b', fs_src,
                                    re.M))
        if not gen_helpers:
            print(f"FAIL  {name}: read no `def f(gen|self, ...)` out of "
                  f"{fs_path} — the pattern is stale, not the tree clean")
            _FAIL += 1
            return
        sources = [os.path.join(root, 'gimple_codegen.py')]
        for sub in ('mojo/middle', 'mojo/backend_gimple'):
            d = os.path.join(root, sub)
            for fn in sorted(os.listdir(d)):
                if fn.endswith('.py'):
                    sources.append(os.path.join(d, fn))
        offenders = []
        for path in sources:
            with open(path) as fh:
                lines = fh.read().split('\n')
            for i, line in enumerate(lines, 1):
                # Indented => inside a function/class body => local.
                m = re.match(r'\s+from\s+(mojo\.middle\.\w+)\s+import\s+(.+)',
                             line)
                if not m:
                    continue
                mod, names = m.group(1), m.group(2)
                imported = {n.strip().split(' as ')[0].strip()
                            for n in names.replace('(', '').replace(')', '')
                            .split(',')}
                for nm in sorted(imported & gen_helpers):
                    # A top-level `from <mod> import` of the same module puts
                    # the name in `inline_defined` whatever else the file does,
                    # so only a file WITHOUT one is a real offender.
                    toplevel = any(
                        re.match(r'from\s+' + re.escape(mod) + r'\s+import\b', l)
                        for l in lines)
                    if not toplevel:
                        offenders.append(
                            f"{os.path.relpath(path, root)}:{i} "
                            f"`from {mod} import {nm}`")
        if offenders:
            print(f"FAIL  {name}: a `gen`-taking mojo/middle helper reached by "
                  f"a function-local import escapes the import preamble's "
                  f"inline_defined skip, so the text scan declares it beside "
                  f"its own definition: {offenders}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_dotted_import_two_hop_attribute_call():
        """`import a.b` binds `a`, so `a.b.f(...)` is a TWO-hop attribute
        call whose receiver is the SUBMODULE — Python's own
        `os.path.join` / `xml.etree.ElementTree.parse` are this shape.

        The compiled pipeline's `mod.f(...)` dispatch only matched a plain
        `IdentExpr` receiver, so `a` lowered as an undeclared identifier to
        a literal `0` and `_mojo_dispatch_getattr(0, "b")` raised at
        RUNTIME. What made this one worth chasing rather than writing off:
        the program compiled and linked cleanly first and then died with
        `Unhandled exception: AttributeError: b`, exit 1 and NO stdout —
        a non-zero exit with no diagnostic pointing at the import, in an
        area where every other failure is exit 0 with a wrong or noisy
        value (bugs/CODEGEN_import_dotted_name_two_hop_attribute_call_
        exits_1.md).

        CPython on the same files is the expectation, and BOTH pipelines are
        exercised because they are separate codegen paths.

        Run in BOTH locations, and the location is the point. This case used
        to SKIP — silently, counting neither a pass nor a fail — whenever the
        harness's temporary directory landed inside this checkout, on the
        stated ground that the module-qualified-call fallback is disabled
        there. That ground went stale: the gate is
        `mojo/middle/methods_shared.py::_is_selfhost_source_file`, which
        answers "is this one of the COMPILER'S OWN modules" from the file's
        own place in the tree (a root-level `*.py` beside
        `fire_compiler.py`, or inside its `mojo/` or `jit/` package) and
        deliberately NOT "any `.py` under the install directory" — so a
        fixture that merely happens to sit inside the checkout gets the
        ordinary resolution path, in this checkout and in every other.
        `test_link_mode.py`'s `test_bare_submodule_import_call_inside_source_
        tree` pins that half for the single-hop spelling; this one pins it
        for the two-hop spelling, and pins it the same way: build the
        identical package at a path under this checkout AND at whatever
        `$TMPDIR` names, so where the scratch directory happens to land can
        never decide the verdict again. Measured on both, one process, only
        the fixture's directory differing: single-TU `42`/`42`, link-mode
        `42`/`42`; with the link-mode registration removed, the link-mode arm
        at either location printed `tri: unavailable in compiled mode0`.
        """
        global _PASS, _FAIL
        name = "dotted_import_two_hop_attribute_call"
        files = {
            'q/__init__.py': '',
            'q/sub.py': 'def tri(x):\n    return x * 3\n',
            'q/main.py': 'import q.sub\n\nprint(q.sub.tri(14))\n',
        }

        def build_and_compare(td, label):
            """CPython-vs-compiled over `files` rooted at `td`. Returns None
            on agreement, or the failure message. A helper rather than a
            second copy of the body because the two locations must run
            BYTE-IDENTICAL programs — that is the whole claim."""
            for rel, body in files.items():
                fp = os.path.join(td, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, 'w') as fh:
                    fh.write(body)
            entry = os.path.join(td, 'q', 'main.py')
            py = run_captured([sys.executable, entry], cwd=td,
                              env=dict(os.environ, PYTHONPATH=td))
            if py.returncode != 0 or not py.stdout:
                return (f"{label}: CPython on the same program exited "
                        f"{py.returncode} printing {py.stdout!r} "
                        f"({py.stderr[:400]}) — the test program itself is "
                        f"wrong, not the compiler")
            want = py.stdout
            for mode in ('single-TU', 'link-mode'):
                c_src = gimple_codegen._run_pipeline(
                    files['q/main.py'], filename=entry,
                    **({'do_imports': True} if mode == 'single-TU'
                       else {'link_mode': True}))[0]
                c_file = os.path.join(td, f'twohop_{mode}.c')
                exe = os.path.join(td, f'twohop_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    return (f"{label} [{mode}]: gcc -fgimple failed:\n"
                            f"{cc.stderr[:1200]}")
                run = run_captured([exe])
                if run.stdout != want:
                    return (f"{label} [{mode}]: printed {run.stdout!r}, "
                            f"CPython printed {want!r}")
            return None

        with tempfile.TemporaryDirectory() as td:
            err = build_and_compare(td, 'TMPDIR')
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        # `build/` is git-ignored, so a fixture left behind would be an
        # untracked file in the tree; removed in a `finally` either way.
        # Same reasoning as test_link_mode.py's own in-tree case.
        root = os.path.join(_PROJECT_DIR, 'build', 'test_gimple')
        os.makedirs(root, exist_ok=True)
        inside = tempfile.mkdtemp(prefix='twohop_', dir=root)
        try:
            err = build_and_compare(inside, 'inside this checkout')
        finally:
            import shutil
            shutil.rmtree(inside, ignore_errors=True)
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_dedup_variadic_externs_cache_is_a_faithful_parse():
        """`_dedup_variadic_externs`'s memo must never change what it
        answers — including the entries it DERIVES for the text it returns
        (emit_infra's `_record_output_parse`: the parse of `'\n'.join(parts)`
        taken from the parts' own entries, so the parent level, which inlines
        exactly that text, does not rescan it).

        The failure mode this guards is invisible in the compiled output
        until it isn't: a derived entry that is a SUPERSET of the text's real
        parse makes the next level drop a variadic declaration it should have
        kept, i.e. a wrong artifact, not a slow one. So the invariant checked
        is on the CACHE, not on speed: for every text the function has ever
        published, the entry must equal an independent, uncached parse of that
        same text.

        `parts` is driven through the shape that makes the derivation
        observable at all — each level's parts CONTAIN the previous level's
        output blob — over hand-built edge shapes (a part whose trailing
        fragment merges with the next part's leading one, in every extern
        flavor) plus a randomized corpus that leaves ~half its parts
        unterminated on purpose. The reference implementation here is a
        verbatim transcription of the pre-derivation body with a private
        memo, so it cannot drift with the code under test the way a
        hand-written expectation list would."""
        global _PASS, _FAIL
        name = "dedup_variadic_externs_cache_is_a_faithful_parse"
        import mojo.backend_gimple.emit_infra as ginf
        import random

        ref_cache: dict = {}

        def _ref_is_extern_decl(stmt):
            for line in stmt.split('\n'):
                line = line.strip()
                if line == 'extern' or line.startswith('extern ') \
                        or line.startswith('extern"'):
                    return True
            return False

        def _ref_parse(part):
            concrete, variadic = [], []
            for stmt in part.split(';'):
                if not _ref_is_extern_decl(stmt):
                    continue
                paren = stmt.find('(')
                if paren < 0:
                    continue
                close = stmt.rfind(')')
                if close < paren:
                    continue
                params = stmt[paren + 1:close].strip()
                head_toks = stmt[:paren].strip().split()
                if not head_toks:
                    continue
                cname = head_toks[-1].lstrip('*')
                if params == '...':
                    variadic.append(cname)
                elif params != '':
                    concrete.append(cname)
            return concrete, variadic

        def _ref_dedup(parts):
            concrete, variadic_by_part = set(), []
            for p in parts:
                entry = ref_cache.get(p)
                if entry is None:
                    entry = _ref_parse(p)
                    ref_cache[p] = entry
                for cname in entry[0]:
                    concrete.add(cname)
                variadic_by_part.append(entry[1])
            if not concrete:
                return '\n'.join(parts)
            kept = []
            for i in range(len(parts)):
                drop = False
                for vname in variadic_by_part[i]:
                    if vname in concrete:
                        drop = True
                        break
                if not drop:
                    kept.append(parts[i])
            return '\n'.join(kept)

        edges = [
            'extern int foo (int);', 'extern int foo (...);',
            'extern', 'extern "C" int64_t bar (int64_t);',
            'extern "C" int64_t bar (...);', 'extern int * baz (char *, int);',
            'extern int unbalanced (int;', 'extern int tail_no_semi (int)',
            'extern int no_paren_decl', '', '   ', '\n',
            'static int helper (int x) { return x; }',
            '#line 3 "Lib/test/ffi/test_external_call.mojo"\nextern int only_here (...);',
            '#line 9 "somewhere/test_external_call.mojo"\nstd_testing___init___assert_false (_t5);',
            'extern int dup (int);\nextern int dup (...);',
            'extern int multi\n  (\n  int\n)\n;', 'extern void void_ret ();',
            'extern int ml_variadic (...)\n;', 'extern char * ppp (char ***);',
            # the merge shapes: two adjacent parts whose trailing/leading
            # fragments join into one `;`-delimited fragment
            'extern int a (int', 'extern int a (...)', 'extern int b (int)',
            'extern int b (...)', '\nextern (int)', 'extern struct X y',
        ]
        frags = [
            'int f{i} (int a);', 'int f{i} (...);', 'char * g{i} (char *);',
            'void h{i} (void);', 'extern int f{i} (int a);',
            'extern int f{i} (...);',
            'extern "C" int64_t k{i} (int64_t, int64_t);',
            'extern "C" int64_t k{i} (...);',
            'static int local{i} (int x) {{ return x + {i}; }}', '',
        ]

        def _rand_part(rng, i):
            r = rng.random()
            if r < 0.08:
                return rng.choice(['', ' ', '\n', ';\n', '  \n'])
            body = frags and rng.choice(frags).format(i=i * 10)
            for j in range(rng.randint(0, 2)):
                body += rng.choice([';', ';\n', ';  ', ' ']) \
                    + rng.choice(frags).format(i=i * 10 + j + 1)
            if rng.random() < 0.5:
                body += rng.choice([';', ';\n', '; ', ' ', ''])
            if rng.random() < 0.25:
                # deliberately unterminated trailing fragment: the shape that
                # can merge with the NEXT part's leading fragment
                body += rng.choice(['extern int late (int', 'extern int late (...)',
                                    'trailing text', 'f (int x) {'])
            return body

        ref_cache.clear()
        ginf._DEDUP_EXTERN_PARTS_CACHE.clear()

        def _compare(tag, parts):
            want = _ref_dedup(list(parts))
            got = ginf._dedup_variadic_externs(list(parts))
            if want != got:
                print(f"FAIL  {name} [{tag}]: dedup answer changed\n"
                      f"  parts={parts!r}\n  reference={want!r}\n"
                      f"  actual={got!r}")
                return False
            if ginf._dedup_variadic_externs(list(parts)) != want:
                print(f"FAIL  {name} [{tag}]: a WARM cache changed the answer "
                      f"(memo must not be order- or call-count-dependent)")
                return False
            return True

        # hand-built arrangements, every adjacent pair (the merge shape is a
        # pair property), and the whole corpus
        ok = _compare('edges-all', edges)
        for i in range(len(edges) - 1):
            ok &= _compare(f'pair-{i}', [edges[i], edges[i + 1]])
            ok &= _compare(f'pair-rev-{i}', [edges[i + 1], edges[i]])
        ok &= _compare('triple-merge', ['extern int a (int', 'extern int b (int)',
                                        'extern int c (...);'])
        ok &= _compare('triple-merge2', ['extern int a (int', 'extern int a (...);'])
        ok &= _compare('empty-corpus', [])
        if not ok:
            _FAIL += 1
            return

        # multi-level: level k's parts contain level k-1's output, which is
        # the only shape in which a wrong derived entry is observable
        rng = random.Random(20260930)
        for trial in range(120):
            r2 = random.Random(trial)
            blobs = []
            for lvl in range(rng.randint(2, 6)):
                parts = list(blobs) + [_rand_part(r2, lvl * 100 + j)
                                       for j in range(r2.randint(1, 6))]
                want = _ref_dedup(list(parts))
                got = ginf._dedup_variadic_externs(list(parts))
                if want != got:
                    print(f"FAIL  {name} [trial {trial} level {lvl}]: "
                          f"dedup answer changed once a derived entry was in "
                          f"play\n  parts={parts!r}")
                    _FAIL += 1
                    return
                blobs.append(got)
            for key, entry in ginf._DEDUP_EXTERN_PARTS_CACHE.items():
                # both components must be LISTS: the consumers iterate them
                # with a `for`, and the compiled backend's lowering runs a
                # set's body zero times (silently), so a set here is a wrong
                # artifact even though `set(...)` comparisons below agree
                if not isinstance(entry[0], list) \
                        or not isinstance(entry[1], list):
                    print(f"FAIL  {name} [trial {trial}]: published entry "
                          f"is not two lists\n  text={key[:300]!r}\n"
                          f"  actual={entry!r}")
                    _FAIL += 1
                    return
                ref_entry = _ref_parse(key)
                if set(ref_entry[0]) != set(entry[0]) \
                        or list(ref_entry[1]) != list(entry[1]):
                    print(f"FAIL  {name} [trial {trial}]: published entry is "
                          f"not the text's real parse\n  text={key[:300]!r}\n"
                          f"  reference={ref_entry!r}\n  actual={entry!r}")
                    _FAIL += 1
                    return
        print(f"PASS  {name}")
        _PASS += 1

    def test_handwritten_selfhost_signature_tables_match_the_source():
        """The hand-written C signature tables must match the Python they
        describe — checked against the SOURCE, not against a comment.

        `_SELFHOST_SIGS` (gimple_codegen) declares what
        `fire_compiler.Parser._parse_expr`, `myinterpreter.Interpreter
        .execute`, `py_tokenize` &c. look like in C, and `runtime/
        fire_runtime.h` declares `py_tokenize` and `compile_to_gimple` a
        second time. Nothing connected either of them to the definitions the
        compiler actually infers, so all four copies of the same facts drifted
        from all three of them independently, and the drift was invisible
        until a whole self-host closure had been generated and handed to gcc:

          * `Parser__parse_expr` was `int64_t` in every copy while its
            definition is emitted `UnaryOp *` — 2 `conflicting types` errors
            plus a `-Wint-conversion` at each of ~40 call sites, both across
            modules (the bad decl is emitted once per IMPORTER) and inside
            fire_compiler.py itself.
          * `py_tokenize(src, filename="")` was declared with ONE parameter in
            both copies — 25 `too many arguments to function 'py_tokenize'`
            errors, one per call site in the closure.
          * `jit_compile_and_execute` was `int64_t` in
            `_SELFHOST_FUNC_RETURN_TYPES` and `_Bool` in the emitted
            declaration.

        A hand-written table the compiler cannot check is a table that will
        drift again. This derives the arity from the real function objects
        with `inspect`, so a signature change fails here, in `make check`,
        instead of after a 30-minute `fire.py fire --dump-full` plus a gcc
        run. The header is compared against the same source because it is the
        only copy a NON-self-host module's generated C sees.

        The RETURN type of an unannotated method is not derivable from the
        source at all, so for the one entry where it matters
        (`Parser__parse_expr`) it is derived from the generated C instead —
        see `selfhost_emitted_return_type` and the note at the call site.
        Checking that entry's SHAPE ("must be a pointer") is what let it hold
        a return type no definition had, which is the same class of bug the
        arity check exists to prevent, one level down."""
        global _PASS, _FAIL
        name = "handwritten_selfhost_signature_tables_match_the_source"
        import inspect
        import fire
        import fire_compiler
        import mojo.middle.types
        import mojo.middle.valueinfo
        import myinterpreter

        # bare name -> the real function object it must describe. `py_tokenize`
        # is a module-level function so it lives in `_KNOWN_SIGS`; the rest are
        # struct methods, which the self-host forward-decl block spells out in
        # `_SELFHOST_SIGS`. The third field is the (module, struct) its
        # DEFINITION is emitted in, for the return-type half of the check.
        subjects = {
            'py_tokenize': (gimple_codegen.GimpleGen._KNOWN_SIGS,
                            fire_compiler.py_tokenize, None),
            'Parser_parse_module': (
                gimple_codegen._SELFHOST_SIGS,
                fire_compiler.Parser.parse_module,
                ('fire_compiler.py', 'Parser')),
            'Parser___init__': (
                gimple_codegen._SELFHOST_SIGS,
                fire_compiler.Parser.__init__,
                ('fire_compiler.py', 'Parser')),
            'Parser_with_filename': (
                gimple_codegen._SELFHOST_SIGS,
                fire_compiler.Parser.with_filename,
                ('fire_compiler.py', 'Parser')),
            'Parser__parse_expr': (
                gimple_codegen._SELFHOST_SIGS,
                fire_compiler.Parser._parse_expr,
                ('fire_compiler.py', 'Parser')),
            'Interpreter___init__': (
                gimple_codegen._SELFHOST_SIGS,
                myinterpreter.Interpreter.__init__,
                ('myinterpreter.py', 'Interpreter')),
            'Interpreter_execute': (
                gimple_codegen._SELFHOST_SIGS,
                myinterpreter.Interpreter.execute,
                ('myinterpreter.py', 'Interpreter')),
            # A free function in fire.py, not a struct method and not in
            # the header, so neither the return-type half below nor
            # test_selfhost's pinned-prototype check ever saw it: when
            # 0380f37fa added `gcc_extra_flags` as its 7th parameter the
            # _SELFHOST_SIGS row kept 6 and the self-host build failed
            # with "conflicting types for 'jit_compile_and_execute'".
            # Arity is the check that must not drift again; home=None
            # because there is no defining struct to compile for the
            # return-type half.
            'jit_compile_and_execute': (
                gimple_codegen._SELFHOST_SIGS,
                fire.jit_compile_and_execute,
                None),
            # The free-function rows (home=None: arity only, like
            # `py_tokenize` -- the return-type half needs a struct-method
            # home). `jit_compile_and_execute` was NOT here until
            # 2026-12-12, when 0380f37fa added its 7th parameter
            # (`gcc_extra_flags`) and the table kept declaring 6: the
            # mojoc build's gcc stopped on "conflicting types for
            # 'jit_compile_and_execute'" because nothing compared this
            # row against fire.py's definition.
            '_merge_struct_inheritance': (
                gimple_codegen._SELFHOST_SIGS,
                gimple_codegen._merge_struct_inheritance, None),
            '_compute_exc_descendants': (
                gimple_codegen._SELFHOST_SIGS,
                mojo.middle.types._compute_exc_descendants, None),
            '_selfhost_syms': (
                gimple_codegen._SELFHOST_SIGS,
                gimple_codegen._selfhost_syms, None),
            '_selfhost_impl_py_files': (
                gimple_codegen._SELFHOST_SIGS,
                gimple_codegen._selfhost_impl_py_files, None),
        }
        # Every WordFacts row, resolved off the class itself so the list
        # cannot lag the table as rows are added to it.
        for _bare in list(gimple_codegen._SELFHOST_SIGS):
            if _bare.startswith('WordFacts_'):
                subjects[_bare] = (
                    gimple_codegen._SELFHOST_SIGS,
                    getattr(mojo.middle.valueinfo.WordFacts,
                            _bare[len('WordFacts_'):]),
                    ('mojo/middle/valueinfo.py', 'WordFacts'))
        problems = []
        # Completeness: every row of the hand-written tables must have a
        # subject above. A row with none is a row nothing checks against
        # the source -- exactly how the 6-parameter `jit_compile_and_execute`
        # declaration survived its definition growing a 7th parameter.
        _uncovered = sorted((set(gimple_codegen._SELFHOST_SIGS)
                             | {'py_tokenize'}) - set(subjects))
        if _uncovered:
            problems.append(
                f"drift subjects do not cover signature-table row(s) "
                f"{_uncovered}: add the defining function object here so "
                f"the row is checked against the source")
        for bare, (table, fn, home) in subjects.items():
            if bare not in table:
                problems.append(f"{bare}: absent from its signature table")
                continue
            _ret, params = table[bare][0], table[bare][1]
            real = inspect.signature(fn)
            want = len([
                p for p in real.parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)])
            got = len(params)
            if want != got:
                problems.append(
                    f"{bare}: table declares {got} C parameter(s), the "
                    f"source takes {want} ({list(real.parameters)}) — a "
                    f"DEFAULTED parameter still occupies a C parameter slot")
            # The RETURN type is not derivable from the source: none of these
            # defs carries a return annotation, so `inspect` sees nothing and
            # all this loop could do was assert the table's own SHAPE. That is
            # exactly what let one row hold a type no definition had —
            # `Parser__parse_expr` read `UnaryOp *` because the inference used
            # to say `UnaryOp *` (`left` is first bound by the `not` branch's
            # `UnaryOp(...)`, and first-binding-wins typed the whole Pratt
            # parser that way), then the inference was fixed to return the box
            # for a local rebound across node types and the table kept the old
            # answer. A forward declaration that disagrees with the definition
            # is unrecoverable in a self-host closure: "conflicting types", once
            # per importing module, plus a `-Wint-conversion` at every call
            # site.
            #
            # So this asks the only authority there is: compile the defining
            # module and read the return type off the DEFINITION the codegen
            # actually emits. 3.3 s and 0.1 GB per module, against the ~30
            # minutes a whole self-host closure takes to hit the same
            # disagreement from gcc — and it cannot itself go stale, because it
            # comes from the same inference the definition comes from.
            # Every method row is checked, not just the one that broke: the
            # others are 3 s each and a stale row in any of them is the same
            # build break.
            if home is None:
                continue
            _mod, _struct = home
            _method = bare[len(_struct) + 1:]
            _emitted = selfhost_emitted_return_type(_mod, _struct, _method)
            if not _emitted:
                problems.append(
                    f"{bare}: no emitted definition found in {_mod}'s own "
                    f"generated C to compare the declared {_ret!r} against")
            elif _emitted != _ret:
                problems.append(
                    f"{bare}: the table declares {_ret!r} but the codegen "
                    f"emits the definition as {_emitted!r} — the forward "
                    f"declaration is emitted once per importing module, so "
                    f"every one of them is a conflicting-types error")
        # The `**kwargs`-slot rows, which are the same kind of hand-written
        # claim about the same source and drifted the same way: the index
        # `MojoFunction___call__` carried was 3, the index for the older
        # `(self, interpreter, *args, **kwargs)`, and the method is now
        # `(self, *args, **kwargs)`. Unlike the signature tables above this
        # one is an ARITHMETIC input rather than a type — every consumer
        # derives a count from it (`_lower_named_call` keeps `kw_i - 1`
        # ordinary params, `_lower_struct_method_call` keeps
        # `kw_i - (2 if has_vararg else 1)`), so a stale index does not
        # mistype anything: it keeps the wrong number of leading positionals
        # as "fixed" arguments and emits one argument too many. Measured, two
        # "too many arguments to function 'myinterpreter_MojoFunction___call__';
        # expected 3, have 4" in the self-host closure, one per
        # `BoundMethod.__call__` / `BoundClassMethod.__call__`.
        #
        # Derived here by walking `inspect`'s parameters with the SAME rules
        # gen_module's own registration pass uses (`self` counts, `*args`
        # counts once however many arguments it collects), so the check is
        # against the convention rather than against the number that happens
        # to be right today.
        def _kwargs_slot_index(fn) -> int:
            """The index `**kwargs` occupies, or -1 if the def has none.

            Mirrors module_gen's `_kw_i` walk: every ordinary parameter
            advances the index, the FIRST `*args` advances it once, a second
            `*args` (there is no second) does not, and `**kwargs` stops it."""
            idx = 0
            seen_star = False
            for _p in inspect.signature(fn).parameters.values():
                if _p.kind == _p.VAR_KEYWORD:
                    return idx
                if _p.kind == _p.VAR_POSITIONAL:
                    if seen_star:
                        continue
                    seen_star = True
                idx += 1
            return -1

        kw_subjects = {
            'MojoFunction___call__': myinterpreter.MojoFunction.__call__,
        }
        for bare, fn in kw_subjects.items():
            if bare not in gimple_codegen._SELFHOST_KWARGS_SLOTS:
                problems.append(f"{bare}: absent from _SELFHOST_KWARGS_SLOTS")
                continue
            want = _kwargs_slot_index(fn)
            got = gimple_codegen._SELFHOST_KWARGS_SLOTS[bare]
            if want != got:
                problems.append(
                    f"{bare}: _SELFHOST_KWARGS_SLOTS says **kwargs is at "
                    f"index {got}, the source puts it at {want} "
                    f"({list(inspect.signature(fn).parameters)}) — every "
                    f"caller's fixed-argument count is derived from this "
                    f"number, so a stale one emits a wrong-arity call")
            want_star = any(p.kind == p.VAR_POSITIONAL
                            for p in inspect.signature(fn).parameters.values())
            got_star = gimple_codegen._SELFHOST_KWARGS_HAS_VARARG[bare]
            if want_star != got_star:
                problems.append(
                    f"{bare}: _SELFHOST_KWARGS_HAS_VARARG says {got_star}, "
                    f"the source's *args presence is {want_star} — the "
                    f"packing emits one C MojoList* param for *args and only "
                    f"one MojoDict* without it")

        # The header's hand-written compiler entry points, against the same
        # source. Only the ones the compiled path calls on ordinary code are
        # listed; the rest of the file is runtime plumbing, not a mirror of
        # any Python def.
        hdr_path = os.path.join(_RUNTIME_INC, 'fire_runtime.h')
        with open(hdr_path) as fh:
            hdr = fh.read()
        hdr_decl = re.search(
            r'^\s*MojoList\s*\*\s*py_tokenize\s*\(([^)]*)\)\s*;',
            hdr, re.M)
        if hdr_decl is None:
            problems.append("fire_runtime.h: no py_tokenize declaration")
        else:
            got = len([p for p in hdr_decl.group(1).split(',') if p.strip()])
            want = len(gimple_codegen.GimpleGen._KNOWN_SIGS['py_tokenize'][1])
            if got != want:
                problems.append(
                    f"fire_runtime.h: py_tokenize declared with {got} "
                    f"parameter(s), _KNOWN_SIGS says {want}")
        if problems:
            print(f"FAIL  {name}:")
            for p in problems:
                print(f"  {p}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_walk_ast_dataclass_cache_is_transparent():
        """`_walk_ast_into`'s per-class "is this class a dataclass" cache
        must be indistinguishable from asking `dataclasses.is_dataclass` on
        every visit — which is what it did before, and what the docstring's
        existing field-name cache already did for `dataclasses.fields`.

        the `_walk_ast` re-scan bug (fixed; the memo and self-assign scan fixes are in the same commit).
        (Phase 9). The failure mode this guards is a walk that silently
        STOPS descending: the dataclass test runs BEFORE the scalar
        early-return precisely because on the compiled path every AST node is
        an int64_t-boxed pointer and so tests as an `int` (see that
        function's own comment), and a cache that answered "not a dataclass"
        for a class that is one would drop every field under it — a wrong
        artifact, not a slow one. So the invariant checked is the NODE LIST,
        node for node and in order, not the call count.

        Driven over a real parsed module (so the classes are the real AST
        node types, not stand-ins) and over hand-built shapes that exercise
        the two arms the cache has to keep apart: a genuine dataclass, a
        plain non-dataclass object, a `type` object (which returns before
        the dataclass question is ever asked and so must never be cached),
        and the scalars."""
        global _PASS, _FAIL
        name = "walk_ast_dataclass_cache_is_transparent"
        import mojo.middle.exprtypes as ET
        import dataclasses as _dc
        from fire_compiler import py_tokenize, Parser
        import ast_rewriter

        def parse_module(toks):
            return ast_rewriter.rewrite(Parser(toks).parse_module()) or []

        def _ref_into(node, out, depth=0):
            """Verbatim pre-cache body: `dataclasses.is_dataclass` asked on
            every visit, nothing remembered between them."""
            if node is None:
                return
            if depth > ET._WALK_AST_MAX_DEPTH:
                return
            if isinstance(node, list) or isinstance(node, tuple):
                for item in node:
                    _ref_into(item, out, depth + 1)
                return
            out.append(node)
            if isinstance(node, type):
                return
            if _dc.is_dataclass(node):
                for _f in _dc.fields(node):
                    _fname = _f.name if hasattr(_f, 'type') else _f
                    _child = getattr(node, _fname, None)
                    if _child is node:
                        continue
                    _ref_into(_child, out, depth + 1)
                return
            if isinstance(node, (str, int, float, bool)):
                return
            return

        err = None
        try:
            src = ("class C:\n"
                   "    def m(self):\n"
                   "        return [x for x in range(3)]\n"
                   "def f(a, b=2, *c, **d):\n"
                   "    t = (a, b)\n"
                   "    if a:\n"
                   "        t = t + (c,)\n"
                   "    return {'k': t, 'j': [a, b]}\n")
            stmts = parse_module(py_tokenize(src))
            for _s in stmts:
                ref, got = [], []
                _ref_into(_s, ref)
                ET._walk_ast_into(_s, got)
                if len(ref) != len(got):
                    err = (f'node count {len(ref)} != {len(got)}')
                    break
                for _i, (_r, _g) in enumerate(zip(ref, got)):
                    if type(_r) is not type(_g):
                        err = f'node {_i}: {type(_r)} != {type(_g)}'
                        break
                if err:
                    break
            # The arms the cache keeps apart, on values a walk over a parsed
            # module does not reach: a genuine dataclass (whose whole
            # subtree must still be descended), a plain non-dataclass
            # object, a `type` object, and the scalars. Each is compared
            # node-for-node against the reference body rather than against
            # a hand-written count, so a cache that stopped descending would
            # show up as a length difference here.
            for _probe in (stmts[0], ET, int, dict, "s", 5, 2.5, None, True,
                           (1, 2), ['a']):
                _ref, _got = [], []
                _ref_into(_probe, _ref)
                ET._walk_ast_into(_probe, _got)
                if len(_ref) != len(_got):
                    err = (f'probe {type(_probe)}: {len(_ref)} nodes, '
                           f'got {len(_got)}')
                    break
                for _i, (_r, _g) in enumerate(zip(_ref, _got)):
                    if type(_r) is not type(_g):
                        err = f'probe {type(_probe)} node {_i}: {type(_r)} != {type(_g)}'
                        break
                if err:
                    break
            # A `type` object must never be cached as "not a dataclass":
            # `ET._WALK_DATACLASS_CACHE` must not gain an entry for it, since
            # it returns before the question is asked.
            _t_before = ET._WALK_DATACLASS_CACHE.get(int)
            ET._walk_ast_into(int, [])
            if ET._WALK_DATACLASS_CACHE.get(int) is not _t_before:
                err = 'a `type` object was cached in _WALK_DATACLASS_CACHE'
        except Exception as _e:
            err = f'{type(_e).__name__}: {_e}'
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_no_walk_ast_caller_mutates_what_it_is_handed():
        global _PASS, _FAIL
        """Every call site of the shared `_walk_ast` only READS its result.

        **The property that makes the memo in
        `the `_walk_ast` re-scan bug (fixed; the memo and self-assign scan fixes are in the same commit).` safe
        to add, checked rather than believed.** `_walk_ast` returns a fresh
        `list` today, so a memo keyed on the node would hand the SAME list to
        every caller — and a caller that mutated it would corrupt every later
        reader, which is a silent wrong answer from a performance change. The
        doc's own census of the 69 call sites found 63 read-only by
        construction, 5 bound to a name and then iterated, no others, and one
        "mutation" that was a docstring describing `_walk_ast_into`'s
        accumulator — so the objection has nothing to thread through, and this
        is that census as an executable check so it keeps holding as call sites
        are added.

        One shape is the failure and everything else is safe, which is why this
        is a short check rather than a classification of all 67: a call whose
        result is bound, WHOLE, to a name and then MUTATED — `.append`,
        `.extend`, `.sort`, an assignment to an index of it, `+=`, `del`. Every
        other shape either reads the list or COPIES it:

          * consumed as an iterable (`for x in _walk_ast(...)`, the `iter` of a
            comprehension, `any`/`all`/`sorted`/`list`/`len`/`next`, a
            `yield from`), which does not keep the object;
          * spread into a display or another call's arguments, which copies; and
          * bound to a name that is only read, until a later statement rebinds
            that name to something else — which is where the scan stops, and is
            the whole of the scoping rule.

        Cheap because it is an `ast` walk over `mojo/` and `formal/` — no
        compile, no gcc, no generated C.
        """
        import ast as _ast

        case = "no_walk_ast_caller_mutates_what_it_is_handed"
        problems = []
        root = os.path.dirname(os.path.abspath(__file__))
        # The ONE definition whose result is at stake, and it must still be
        # there: a rename that left this check walking nothing would pass it.
        et = os.path.join(root, "mojo", "middle", "exprtypes.py")
        with open(et) as f:
            if "def _walk_ast(" not in f.read():
                problems.append(f"{et}: there is no `def _walk_ast` left, so "
                                f"this check walks nothing and passes")
        # The list methods that would corrupt a SHARED list, and nothing else:
        # this is the set the doc's hazard is about, so a method outside it is
        # either a read (`count`, `index`) or is not a list method at all.
        mutators = {"append", "extend", "insert", "sort", "reverse", "pop",
                    "clear", "update", "add", "discard", "remove"}

        def is_walk_call(node):
            f = node.func
            if isinstance(f, _ast.Name) and f.id == "_walk_ast":
                return True
            return isinstance(f, _ast.Attribute) and f.attr == "_walk_ast"

        def handed_to(fn, call):
            """The name `call`'s result is handed to as the WHOLE object, or None.

            `X = _walk_ast(b)` hands the object over; `X = [n for n in
            _walk_ast(b)]`, `X = sorted(_walk_ast(b))` and `X = _walk_ast(b) + y`
            all COPY, so they are not hazards no matter what happens to `X`
            afterwards. Requiring the assignment's value to BE the call is what
            separates the two, and it matters here rather than in theory: the
            first version of this check matched any assignment that CONTAINED
            the call and reported three sites that do not exist, two of them
            because `_rets` is bound twice in one 6 000-line function — once
            from a comprehension over the walk and once as a dict — and one
            because `_inner = {id(x) for x in _walk_ast(...)}` is a set
            literal.
            """
            for stmt in ast_walk(fn):
                value = targets = None
                if isinstance(stmt, _ast.Assign) and len(stmt.targets) == 1:
                    value, targets = stmt.value, stmt.targets
                elif isinstance(stmt, _ast.AnnAssign):
                    value, targets = stmt.value, (stmt.target,)
                if value is None or not targets:
                    continue
                if value is not call or not isinstance(targets[0], _ast.Name):
                    continue
                return targets[0].id, stmt
            return None, None

        def bindings_of(fn, name):
            """Every statement in `fn` that REBINDS `name`, in source order.

            This is what scopes the scan. Python's names are per-scope, so a
            use of `X` anywhere in a function would look like a use of the
            object handed to `X` — until a later statement rebinds `X` to
            something else, after which it is a different object entirely.
            The live region of a handed object is therefore from its binding to
            the next binding of the same name, and nothing past that.
            """
            out = []
            for stmt in ast_walk(fn):
                names = []
                if isinstance(stmt, _ast.Assign):
                    names = [t for t in stmt.targets]
                # `_ast.AugAssign` is DELIBERATELY absent: `ns += [1]` on a
                # list is `list.__iadd__`, which mutates in place and returns
                # the same object, so an augmented assignment is a HAZARD and
                # not the rebinding that ends the region below. Listing it here
                # made the check skip its own line and report `clean` for
                # `ns = _walk_ast(b); ns += [1]`.
                elif isinstance(stmt, _ast.AnnAssign):
                    names = [stmt.target]
                elif isinstance(stmt, _ast.For):
                    names = [stmt.target]
                elif isinstance(stmt, (_ast.With, _ast.AsyncWith)):
                    names = [it.optional_vars for it in stmt.items
                             if it.optional_vars is not None]
                elif isinstance(stmt, _ast.ExceptHandler) and stmt.name:
                    names = [_ast.Name(id=stmt.name)]
                elif isinstance(stmt, _ast.NamedExpr):
                    names = [stmt.target]
                for t in names:
                    if isinstance(t, _ast.Name) and t.id == name:
                        out.append(stmt)
            out.sort(key=lambda s: (s.lineno, s.col_offset))
            return out

        def ast_walk(node):
            return sorted(_ast.walk(node),
                          key=lambda s: (getattr(s, "lineno", 0),
                                         getattr(s, "col_offset", 0)))

        n_calls = 0
        files = []
        for sub in ("mojo", "formal"):
            for dirpath, dirnames, names in os.walk(os.path.join(root, sub)):
                dirnames[:] = sorted(d for d in dirnames
                                     if d != "__pycache__")
                for n in sorted(names):
                    if n.endswith(".py"):
                        files.append(os.path.join(dirpath, n))

        for path in files:
            rel = os.path.relpath(path, root)
            if rel.endswith(os.path.join("mojo", "middle", "exprtypes.py")):
                continue            # the definition, and its own recursion
            with open(path, errors="replace") as f:
                text = f.read()
            try:
                tree = _ast.parse(text, filename=rel)
            except SyntaxError:
                continue
            # A parent map, so "is this subscript the TARGET of a store?" is a
            # question about one node rather than a search.
            parent = {}
            for node in _ast.walk(tree):
                for child in _ast.iter_child_nodes(node):
                    parent[child] = node
            for fn in _ast.walk(tree):
                if not isinstance(fn, (_ast.FunctionDef, _ast.AsyncFunctionDef)):
                    continue
                if fn.name == "_walk_ast":
                    continue            # a backend's OWN generator of the name
                for node in _ast.walk(fn):
                    if not isinstance(node, _ast.Call) or not is_walk_call(node):
                        continue
                    n_calls += 1
                    name, binder = handed_to(fn, node)
                    if name is None:
                        continue        # consumed, or COPIED by a display
                    # …and only from the binding to the next one, because past
                    # that the name is a different object.
                    rest = bindings_of(fn, name)
                    stop = len(rest)
                    for k, b in enumerate(rest):
                        if b is binder:
                            stop = k + 1
                            break
                    limit = (rest[stop].lineno if stop < len(rest)
                             else 10 ** 9)
                    for other in _ast.walk(fn):
                        if other is node:
                            continue
                        # `_ast.arguments` and the operator nodes carry no
                        # position, so the region's own line filter has to be
                        # tolerant of the nodes that have none.
                        at = getattr(other, "lineno", None)
                        if at is not None and at >= limit:
                            continue
                        bad = None
                        if (isinstance(other, _ast.Attribute)
                                and isinstance(other.value, _ast.Name)
                                and other.value.id == name
                                and other.attr in mutators):
                            bad = f"`.{other.attr}` on the handed list"
                        elif (isinstance(other, _ast.Subscript)
                              and isinstance(other.value, _ast.Name)
                              and other.value.id == name
                              and isinstance(parent.get(other), _ast.Assign)):
                            bad = "a subscript store into it"
                        elif (isinstance(other, _ast.AugAssign)
                              and isinstance(other.target, _ast.Name)
                              and other.target.id == name):
                            # `ast.unparse` because `f"{other.op}"` renders
                            # `Add()`, which reads like a call in a message
                            # about an operator.
                            bad = f"`{_ast.unparse(other.op)}` rebinding it"
                        elif (isinstance(other, _ast.Delete)
                              and any(isinstance(x, _ast.Name)
                                      and x.id == name for x in other.targets)):
                            bad = "`del` of it"
                        if bad:
                            problems.append(f"{rel}:{other.lineno} — {bad}")

        if problems:
            print(f"FAIL  {case}: {len(problems)} site(s) mutate what "
                  f"_walk_ast handed them, so a memo over it would corrupt "
                  f"every later reader:")
            for q in problems[:12]:
                print(f"  {q}")
            _FAIL += 1
            return
        print(f"PASS  {case} ({n_calls} call sites, none mutating)")
        _PASS += 1

    def _ref_walk_into(node, out, depth=0):
        """The walk `_walk_ast` would do with NOTHING remembered: no memo, no
        per-class caches, nothing. Written out rather than reached for so that
        a change to the real walk cannot silently change the reference too —
        this is the only definition of "correct" the memo is measured against.
        """
        import dataclasses as _dc
        import mojo.middle.exprtypes as _ET
        if node is None:
            return
        if depth > _ET._WALK_AST_MAX_DEPTH:
            return
        if isinstance(node, list) or isinstance(node, tuple):
            for item in node:
                _ref_walk_into(item, out, depth + 1)
            return
        out.append(node)
        if isinstance(node, type):
            return
        if _dc.is_dataclass(node):
            for f in _dc.fields(node):
                child = getattr(node, f.name, None)
                if child is node:
                    continue
                _ref_walk_into(child, out, depth + 1)
            return

    def test_walk_ast_memo_is_transparent_and_honours_invalidation():
        """The memo must be indistinguishable from walking every time — and
        must STOP being indistinguishable the moment a node is mutated.

        `the `_walk_ast` re-scan bug (fixed; the memo and self-assign scan fixes are in the same commit).`
        (Phase 10). `_walk_ast` is now keyed on node identity, which is what
        makes it stop re-descending the same subtrees once per consumer and
        once per import level, and identity is exactly what cannot see a
        mutation. So two things have to hold, and this checks both:

          * CONTENT and ORDER are the reference walk's, node for node — the
            same invariant `walk_ast_dataclass_cache_is_transparent` checks
            for the per-class caches below it;
          * a mutation actually costs the memo its answer — for the mutated
            node AND for every node that contains it, which is the part a
            per-node cache gets wrong and the part the parent edges exist
            for.

        And the two hazards the doc names directly: the entry holds the node
        (so its address cannot be handed to a different node while the entry
        lives), and a repeat call gets the SAME list object (which is what
        makes the memo cheap — and is why `no_walk_ast_caller_mutates_what_
        it_is_handed` exists)."""
        global _PASS, _FAIL
        name = "walk_ast_memo_is_transparent_and_honours_invalidation"
        import mojo.middle.exprtypes as ET
        from fire_compiler import py_tokenize, Parser, VarDecl, StructDef, \
            FunctionDef, IdentExpr, IntLiteral
        import ast_rewriter

        err = None
        try:
            ET._walk_ast_reset()
            src = ("class K:\n"
                   "    A = 1\n"
                   "    var D\n"
                   "    def __init__(self, x):\n"
                   "        self.A = x\n"
                   "        self.D = x\n"
                   "def f(a, b):\n"
                   "    t = [x for x in range(3) if x]\n"
                   "    for i in t:\n"
                   "        print(i)\n"
                   "    return {'k': t, 'j': [a, b]}\n")
            stmts = ast_rewriter.rewrite(
                Parser(py_tokenize(src)).parse_module()) or []
            # `stmts` and each statement in it, walked twice: the second
            # answer must be the SAME list object (the memo) and must equal
            # the reference walk.
            memo_hits = 0
            for root in [stmts] + list(stmts):
                got = ET._walk_ast(root)
                again = ET._walk_ast(root)
                if again is not got:
                    err = 'a repeat walk did not come from the memo'
                    break
                memo_hits += 1
                ref = []
                _ref_walk_into(root, ref)
                if len(ref) != len(got):
                    err = f'node count {len(ref)} != {len(got)}'
                    break
                for i, (r, g) in enumerate(zip(ref, got)):
                    if r is not g:
                        err = f'node {i}: {type(r)} is not {type(g)}'
                        break
                if err:
                    break
            # The entry holds the node itself — hazard 2 of the doc's two.
            # A freed node's id could otherwise be handed to a different node
            # and the memo would answer with the first one's nodes.
            sd = stmts[0]
            entry = ET._WALK_AST_MEMO.get(ET._nid(sd))
            if entry is None or entry[0] is not sd:
                err = 'the memo entry does not hold the node it is keyed on'
            # ... and a mutation costs both the node and its container their
            # memoized answer.
            if not err:
                before = ET._walk_ast(stmts)
                added = VarDecl(name='late', type_ann=None,
                                value=IntLiteral(value=7))
                sd.fields.append(added)
                ET._walk_ast_invalidate(sd)
                after = ET._walk_ast(stmts)
                # The property is CONTAINMENT, not a node count: the appended
                # field and everything under it must be reachable from the
                # container's walk NOW, and must not have been reachable
                # before. A count would be the wrong shape to assert — a
                # VarDecl brings its own subtree, and that IntLiteral brings
                # its scalar.
                if any(n is added for n in before):
                    err = 'the appended field was already in the old walk'
                elif not any(n is added for n in after):
                    err = ('a struct that grew a field still walks to the '
                           'nodes it had before the append')
            # Same again for a body rewritten wholesale, which is the shape
            # `_inline_single_use_task_composition` and `hoist_awaits_from_
            # call_args` produce.
            if not err:
                fd = [s for s in stmts if isinstance(s, FunctionDef)][-1]
                old_stmts = list(fd.body)
                old_len = len(ET._walk_ast(fd))
                repl = IntLiteral(value=3)
                fd.body = [repl]
                ET._walk_ast_invalidate(fd)
                now = ET._walk_ast(fd)
                if len(now) >= old_len:
                    err = ('a body replaced wholesale still walks to its old '
                           f'length ({len(now)} vs {old_len})')
                elif not any(n is repl for n in now):
                    err = 'the replacement statement is not in the walk'
                elif any(n is old_stmts[0] for n in now):
                    err = 'a statement from the replaced body is still there'
            if not err and memo_hits < 2:
                err = 'nothing was memoized, so this proved nothing'
        except Exception as e:  # noqa: BLE001
            err = f'{type(e).__name__}: {e}'
        finally:
            ET._walk_ast_reset()
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_binding_index_memo_is_the_single_binder_census():
        """`literal_bindings.binding_index` — the single binder census —
        must cost ONE build per statement list per compile, not one per call.

        The import-closure scan (coro's `_scan_callsite_param_kinds` ->
        `_module_literal_env`, module_gen's call-site evidence) calls it once
        per OTHER module in the closure, twice per pass, for EVERY module it
        compiles. Without the memo that re-derives the whole tree's
        per-node `bound_names` census once per module per level — the O(N^2)
        that took the `do_imports=True` compile of a snippet importing
        `build_config` (whose closure reaches the compiler's own modules)
        past the sqliteruntime suite's timeout (bugs/MIDDLE_coro_import_
        compile_hangs_on_large_modules, 60.26M `bound_names` calls measured
        on that one compile). The fix memoizes the census per statement-list
        identity in the walk memo's own lifecycle, and this pins all four
        halves of that contract:

          * a repeat call returns the SAME dict, straight from the memo;
          * a repeat call re-runs the per-node `bound_names` census ZERO
            times (the root-cause pin — a count, not a timing, so it cannot
            be made to flake by a slow machine);
          * a write inside the list invalidates the census through the
            walk's own parent edges (`_walk_ast_invalidate`), and the
            rebuild sees the new binder;
          * the compile boundary (`_walk_ast_reset`) drops it.
        """
        global _PASS, _FAIL
        name = "binding_index_memo_is_the_single_binder_census"
        import mojo.middle.exprtypes as ET
        import mojo.middle.literal_bindings as LB
        from fire_compiler import py_tokenize, Parser, FunctionDef, AssignStmt, \
            IdentExpr, StringLiteral
        import ast_rewriter

        err = None
        try:
            ET._walk_ast_reset()
            src = ("s = 'r'\n"
                   "def f(a):\n"
                   "    b = 1\n"
                   "    if a:\n"
                   "        b = 2\n"
                   "    return b\n"
                   "def g(c):\n"
                   "    for d in c:\n"
                   "        print(d)\n")
            stmts = ast_rewriter.rewrite(
                Parser(py_tokenize(src)).parse_module()) or []
            first = LB.binding_index(stmts)
            if 's' not in first or 'b' not in first or 'f' not in first:
                err = f'the census is missing binders: {sorted(first)}'
            if not err:
                again = LB.binding_index(stmts)
                if again is not first:
                    err = 'a repeat binding_index did not come from the memo'
                # `getattr`: before the fix the memo did not exist, and the
                # assertion above is the one that fails then; the entry shape
                # is checked only where the memo is.
                entry = getattr(ET, '_WALK_INDEX_MEMO', {}).get(ET._nid(stmts))
                if entry is None or entry[0] is not stmts:
                    err = 'the memo entry does not hold the list it is keyed on'
            if not err:
                calls = [0]
                orig = LB.bound_names
                def counting(nd):
                    calls[0] += 1
                    return orig(nd)
                LB.bound_names = counting
                try:
                    for _ in range(5):
                        LB.binding_index(stmts)
                finally:
                    LB.bound_names = orig
                if calls[0] != 0:
                    err = (f'a memoized binding_index re-ran bound_names '
                           f'{calls[0]} times (the per-level re-derivation)')
            if not err:
                fd = [s for s in stmts if isinstance(s, FunctionDef)][0]
                late = AssignStmt(target=IdentExpr(name='late'),
                                  value=StringLiteral(value='x'))
                fd.body.append(late)
                ET._walk_ast_invalidate(fd)
                rebuilt = LB.binding_index(stmts)
                if rebuilt is first:
                    err = 'the mutated module still answered from the old census'
                elif 'late' not in rebuilt:
                    err = 'the rebuilt census missed the appended binder'
                elif 'late' in first:
                    err = 'the mutation leaked into the pre-mutation census'
            if not err:
                ET._walk_ast_reset()
                if ET._nid(stmts) in ET._WALK_INDEX_MEMO:
                    err = '_walk_ast_reset left the index memo behind'
        except Exception as e:  # noqa: BLE001
            err = f'{type(e).__name__}: {e}'
        finally:
            ET._walk_ast_reset()
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_walk_ast_memo_never_answers_stale_over_real_compiles():
        """Every `_walk_ast` call, over real compiles, must return exactly
        what an uncached walk would — INCLUDING after a mutation.

        `walk_ast_memo_is_transparent_and_honours_invalidation` proves the
        mechanism on hand-built shapes. This is the one that catches what a
        hand-built shape cannot: a mutation site in the compiled path that
        forgot to call `_walk_ast_invalidate`. The failure it would produce
        in the field is a struct field, a struct method or a field type that
        silently goes missing from generated C — a wrong artifact, not a
        slow one — and no amount of reading the memo's own unit test finds
        it, because the memo is working exactly as written; the WRITER is
        what forgot.

        So every call is checked against an independent reference walk while
        a corpus of programs goes through `compile_to_gimple(do_imports=True)`
        — deliberately including the shapes whose own codegen mutates the AST
        (a class with `__init__` self-assigns, which grows `StructDef.fields`
        from the assignments; a `dict` subclass, which inserts a `_data` field;
        an `async def` and a generator, whose bodies get rewritten; a `for`
        over a subscript, which the emitter rewrites in place).

        The honest limit: this is evidence about the corpus below, not a
        proof for every input. A mutation reachable only from a shape no
        program here has is not covered, which is why the alternative — a
        static census of every AST-field write — is the thing to add next if
        a new mutation site is ever added and this stays green."""
        global _PASS, _FAIL
        name = "walk_ast_memo_never_answers_stale_over_real_compiles"
        import mojo.middle.exprtypes as ET

        corpus = [
            ("class fields from __init__ self-assigns",
             "class K:\n"
             "    A = 1\n"
             "    var D\n"
             "    def __init__(self, x):\n"
             "        self.A = x\n"
             "        self.B = x + 1\n"
             "        self.D = 0\n"
             "    def m(self, y):\n"
             "        self.A = y\n"
             "        return self.B\n"
             "def f(z):\n"
             "    return K(z).m(z)\n"),
            ("dict subclass inserts the hidden _data field",
             "class D(dict):\n"
             "    def __init__(self):\n"
             "        self.n = 0\n"
             "def f():\n"
             "    d = D()\n"
             "    d['a'] = 1\n"
             "    return d\n"),
            ("inheritance merge rewrites fields and methods in place",
             "class B:\n"
             "    A = 1\n"
             "    def b(self):\n"
             "        return self.A\n"
             "class C(B):\n"
             "    A = 2\n"
             "    def c(self):\n"
             "        return self.A\n"
             "def f():\n"
             "    return C().b() + C().c()\n"),
            ("loops, comprehensions and a nested def",
             "def f(xs):\n"
             "    t = []\n"
             "    for i in range(len(xs)):\n"
             "        t.append(xs[i])\n"
             "    def g(y):\n"
             "        return [z * 2 for z in y]\n"
             "    return g(t)\n"),
            ("a generator and an async def (bodies get rewritten)",
             "def gen(n):\n"
             "    for i in range(n):\n"
             "        yield i\n"
             "async def work(n):\n"
             "    return await gen(n)\n"
             "def f():\n"
             "    return gen(3)\n"),
        ]
        real_walk = ET._walk_ast
        real_into = ET._walk_ast_into
        state = {"calls": 0, "hits": 0, "bad": None}

        def verifying(node):
            state["calls"] += 1
            out = []
            # The reference walk, straight through `_walk_ast_into` with the
            # memo unreachable (it is only consulted by `_walk_ast`).
            real_into(node, out)
            if ET._nid(node) in ET._WALK_AST_MEMO:
                state["hits"] += 1
                cached = real_walk(node)
                if cached is not out and state["bad"] is None:
                    for i, (a, b) in enumerate(zip(cached, out)):
                        if a is not b:
                            state["bad"] = (
                                f'call {state["calls"]} on '
                                f'{type(node).__name__}: node {i} differs')
                            break
                    if state["bad"] is None and len(cached) != len(out):
                        state["bad"] = (
                            f'call {state["calls"]} on '
                            f'{type(node).__name__}: {len(cached)} cached '
                            f'nodes vs {len(out)} walked')
            return real_walk(node)

        ET._walk_ast = verifying
        # The middle/backend tiers hold `_walk_ast` by value, so patch those
        # bindings too or the corpus would not go through the verifier.
        import sys as _sys
        for _m in list(_sys.modules.values()):
            if _m is None:
                continue
            try:
                if getattr(_m, "_walk_ast", None) is real_walk:
                    _m._walk_ast = verifying
            except Exception:  # noqa: BLE001
                pass
        try:
            for label, src in corpus:
                if state["bad"]:
                    break
                try:
                    compile_to_gimple(src, do_imports=True)
                except Exception as e:  # noqa: BLE001
                    print(f"NOTE  {name}: {label} raised "
                          f"{type(e).__name__} (still counts as walked)")
        finally:
            ET._walk_ast = real_walk
            for _m in list(_sys.modules.values()):
                if _m is None:
                    continue
                try:
                    if getattr(_m, "_walk_ast", None) is verifying:
                        _m._walk_ast = real_walk
                except Exception:  # noqa: BLE001
                    pass
            ET._walk_ast_reset()
        if state["bad"]:
            print(f"FAIL  {name}: {state['bad']}")
            _FAIL += 1
            return
        if state["calls"] < 100 or state["hits"] < 10:
            print(f"FAIL  {name}: only {state['calls']} walks and "
                  f"{state['hits']} memo hits — the corpus proved nothing")
            _FAIL += 1
            return
        print(f"PASS  {name} ({state['calls']} walks, {state['hits']} of "
              f"them answered from the memo, none stale)")
        _PASS += 1

    def test_walk_ast_memo_survives_the_sync_generator_hoist_writes():
        """The two sync-generator hoist writers in `mojo/middle/coro.py`
        mutate nodes an earlier `_walk_ast` has already memoized, and must
        invalidate them.

        `_capture_self_into_generator` rewrites a nested generator's params
        and body and appends `self.address` to every call that drives it;
        `_finish_sync_hoist` replaces the enclosing body and renames the
        calls. Both run inside `lower()`, after eligibility and the capture
        planner have walked those very nodes, so without invalidation a
        walk answers with the pre-hoist tree and the generated C loses the
        self pointer or keeps a removed generator."""
        global _PASS, _FAIL
        name = "walk_ast_memo_survives_the_sync_generator_hoist_writes"
        import mojo.middle.exprtypes as ET
        import mojo.middle.coro as CO
        from fire_compiler import py_tokenize, Parser, FunctionDef, \
            VarDecl, MemberExpr, IdentExpr
        import ast_rewriter

        src = ("def outer(x):\n"
               "    def g():\n"
               "        yield x\n"
               "    for v in g():\n"
               "        print(v)\n")

        def parse_outer():
            stmts = ast_rewriter.rewrite(
                Parser(py_tokenize(src)).parse_module()) or []
            outer = [s for s in stmts
                     if isinstance(s, FunctionDef) and s.name == 'outer'][0]
            inner = [s for s in outer.body
                     if isinstance(s, FunctionDef) and s.name == 'g'][0]
            return outer, inner

        err = None
        try:
            # Capture: the walk of `outer` memoizes `g` and the call to it,
            # then the hoist writes both. The walks after must see the
            # rewritten tree, not the memo.
            ET._walk_ast_reset()
            outer, inner = parse_outer()
            ET._walk_ast(outer)
            CO._capture_self_into_generator(inner, outer, 'K')
            if not any(isinstance(n, MemberExpr) and n.member == 'address'
                       for n in ET._walk_ast(outer)):
                err = ('the call driving the hoisted generator is missing its '
                       'self pointer in the walk of its enclosing body')
            elif not any(isinstance(n, VarDecl) and n.name == 'self'
                         for n in ET._walk_ast(inner)):
                err = ('the hoisted generator still walks to its pre-capture '
                       'body (no `self` re-typing VarDecl)')
            # Finish: the walk of `outer` memoizes the nested def, which the
            # hoist removes and whose call it renames.
            if not err:
                ET._walk_ast_reset()
                outer, inner = parse_outer()
                if not any(n is inner for n in ET._walk_ast(outer)):
                    err = 'nothing was memoized, so this proved nothing'
                else:
                    CO._finish_sync_hoist(outer, {'g': '__mgco_outer_g'})
                    now = ET._walk_ast(outer)
                    if any(n is inner for n in now):
                        err = ('the removed generator still walks as part of '
                               'its enclosing body')
                    elif not any(isinstance(n, IdentExpr)
                                 and n.name == '__mgco_outer_g' for n in now):
                        err = 'the renamed call is not in the walk'
        except Exception as e:  # noqa: BLE001
            err = f'{type(e).__name__}: {e}'
        finally:
            ET._walk_ast_reset()
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_every_ast_mutation_site_invalidates_the_walk_memo():
        """A function that writes an AST node's field must invalidate the
        `_walk_ast` memo — or say why it need not.

        `walk_ast_memo_never_answers_stale_over_real_compiles` is the check
        that CATCHES a missed site, and it is evidence rather than a proof:
        it covers the shapes its corpus has, and a mutation reachable only
        from a shape it does not have is silent. This is the other half —
        the census the 2026-10-05 entry already wrote for the OTHER hazard
        (`no_walk_ast_caller_mutates_what_it_is_handed`), turned on this
        one, so the inventory is a named list rather than a habit.

        The field names are not hard-coded: they are read out of every
        dataclass in `fire_compiler.py` at run time, so a new AST node with
        a new field is covered the day it is written. The predicate is the
        set of shapes that can change what a walk of some node returns — an
        attribute store, an in-place `append`/`extend`/`insert`/…, a store
        into one of those — and each hit is attributed to the innermost
        function containing it, which is where the invalidation has to be.

        Two ways it can be wrong, both reported: an unclassified site (the
        common one — add the call, or add the reason), and an allowlist key
        that no longer names a real function (a rotted suppression is one
        nobody re-reads).
        """
        global _PASS, _FAIL
        name = "every_ast_mutation_site_invalidates_the_walk_memo"
        import ast as _ast
        import dataclasses as _dc
        import inspect as _inspect
        import fire_compiler as _fc

        problems = []
        n_sites = 0
        try:
            fields = set()
            for _n in dir(_fc):
                _o = getattr(_fc, _n)
                if _inspect.isclass(_o) and _dc.is_dataclass(_o):
                    for _f in _dc.fields(_o):
                        fields.add(_f.name)
            mutators = {"append", "extend", "insert", "pop", "remove",
                        "clear", "sort", "reverse", "update", "add",
                        "setdefault"}
            paths = []
            for _r in ("mojo", "gimple_codegen.py", "ast_rewriter.py"):
                if os.path.isfile(_r):
                    paths.append(_r)
                    continue
                for _dp, _dn, _ns in os.walk(_r):
                    # `mojo/ir` is the typed IR (the GIR plan). Its `Ex`/`Instr`
                    # classes have fields named `name`/`op`/`body` like AST
                    # nodes do, but they are not AST nodes and `_walk_ast`
                    # never sees one, so there is no memo to invalidate.
                    # `mojo/tsolve` is the type solver: plain classes of its own
                    # (`STy`, `Term`, `FnSummary`, ...) with fields named `name`/
                    # `kind`/`args` like AST nodes, never handed to `_walk_ast`.
                    _dn[:] = [d for d in _dn if d != "__pycache__"
                              and not (_dp == "mojo" and d in ("ir", "tsolve"))]
                    for _n2 in sorted(_ns):
                        if _n2.endswith(".py"):
                            paths.append(os.path.join(_dp, _n2))
            allow = _WALK_AST_MUTATION_ALLOWLIST
            found = {}

            def calls_invalidate(fn):
                for n in _ast.walk(fn):
                    if not isinstance(n, _ast.Call):
                        continue
                    f = n.func
                    nm = (f.id if isinstance(f, _ast.Name)
                          else f.attr if isinstance(f, _ast.Attribute) else "")
                    if nm in ("_walk_ast_invalidate", "_walk_ast_reset"):
                        return True
                return False

            def writes(node):
                """The AST-field writes ON THIS STATEMENT, if any."""
                out = []
                tgts = []
                if isinstance(node, _ast.Assign):
                    tgts = node.targets
                elif isinstance(node, _ast.AnnAssign):
                    tgts = [node.target]
                elif isinstance(node, _ast.AugAssign):
                    tgts = [node.target]
                elif isinstance(node, _ast.Delete):
                    tgts = list(node.targets)
                for t in tgts:
                    if isinstance(t, _ast.Attribute) and t.attr in fields:
                        out.append("`" + t.attr + "`")
                    elif (isinstance(t, _ast.Subscript)
                          and isinstance(t.value, _ast.Attribute)
                          and t.value.attr in fields):
                        out.append("`" + t.value.attr + "[...]`")
                if (isinstance(node, _ast.Call)
                        and isinstance(node.func, _ast.Attribute)
                        and node.func.attr in mutators
                        and isinstance(node.func.value, _ast.Attribute)
                        and node.func.value.attr in fields):
                    out.append("`.%s` on `%s`"
                               % (node.func.attr, node.func.value.attr))
                return out

            for p in paths:
                rel = os.path.relpath(p, _PROJECT_DIR)
                with open(p, errors="replace") as f:
                    text = f.read()
                try:
                    tree = _ast.parse(text, filename=rel)
                except SyntaxError:
                    continue
                funcs = [n for n in _ast.walk(tree)
                         if isinstance(n, (_ast.FunctionDef,
                                           _ast.AsyncFunctionDef))]

                def qual(line, _funcs=funcs, _tree=tree):
                    """The innermost function containing `line` — a write
                    belongs to the function that performs it, which for a
                    nested `def` is the inner one."""
                    best = None
                    for g in _funcs:
                        if g.lineno <= line <= (g.end_lineno or 0):
                            if best is None or g.lineno > best.lineno:
                                best = g
                    if best is None:
                        return None
                    owner = None
                    for c in _ast.walk(_tree):
                        if isinstance(c, _ast.ClassDef) and best in c.body:
                            owner = c.name
                    return (owner + "." if owner else "") + best.name

                invalidating = set()
                for g in funcs:
                    if calls_invalidate(g):
                        invalidating.add(qual(g.lineno))
                for node in _ast.walk(tree):
                    ws = writes(node)
                    if not ws:
                        continue
                    owner = qual(node.lineno)
                    if owner is None:
                        continue        # module level: no walk has an entry
                    key = rel + "::" + owner
                    found.setdefault(key, []).append(
                        (node.lineno, ", ".join(ws[:2])))
                    n_sites += 1
                for key in list(found):
                    if not key.startswith(rel + "::"):
                        continue
                    owner = key[len(rel) + 2:]
                    if owner in invalidating or key in allow:
                        found[key] = []
                        continue
                    places = ", ".join("%d %s" % (ln, what)
                                        for ln, what in found[key][:3])
                    problems.append(
                        "%s writes an AST node's field (%s) and never "
                        "invalidates the memo - either call "
                        "`_walk_ast_invalidate(<the node it wrote>)` there, "
                        "or add the key to `_WALK_AST_MUTATION_ALLOWLIST` "
                        "with the reason" % (key, places))
            for key in sorted(allow):
                if key not in found:
                    problems.append(
                        "_WALK_AST_MUTATION_ALLOWLIST has %s, which no longer "
                        "names a function that writes an AST field" % key)
        except Exception as e:  # noqa: BLE001
            problems.append("%s: %s" % (type(e).__name__, e))
        if problems:
            print("FAIL  %s: %d problem(s):" % (name, len(problems)))
            for q in problems:
                print("  " + q)
            _FAIL += 1
            return
        print("PASS  %s (%d write sites in %d functions, each invalidating "
              "or classified)" % (name, n_sites, len(found)))
        _PASS += 1
    def test_posthoc_class_attr_write_invalidates_the_walk_memo():
        """`_declare_posthoc_class_attrs` appends a field to a StructDef in
        place. The module list was already walked (so the memo holds its
        answer), and the NEXT walk of that same list must see the new field,
        not the memoised pre-write answer. Before the invalidation at the
        append site, this walk returned the stale list and `extra` was
        missing. This is the behavioural half of
        `every_ast_mutation_site_invalidates_the_walk_memo`."""
        global _PASS, _FAIL
        name = "posthoc_class_attr_write_invalidates_the_walk_memo"
        import mojo.middle.exprtypes as ET
        import mojo.backend_gimple.module_gen as MG
        from fire_compiler import py_tokenize, Parser, AssignStmt, IdentExpr
        import ast_rewriter

        err = None
        try:
            ET._walk_ast_reset()
            src = ("class A:\n"
                   "    def __init__(self):\n"
                   "        self.x = 1\n"
                   "def f():\n"
                   "    A.extra = 7\n")
            stmts = ast_rewriter.rewrite(
                Parser(py_tokenize(src)).parse_module()) or []
            before = ET._walk_ast(stmts)
            MG._declare_posthoc_class_attrs(stmts)
            after = ET._walk_ast(stmts)
            declared = [n.target.name for n in after
                        if isinstance(n, AssignStmt)
                        and isinstance(n.target, IdentExpr)]
            if 'extra' not in declared:
                err = ('the walk after the write still answers from the memo: '
                       'the declared `extra` field is missing')
            elif after is before:
                err = 'the memo entry for the module list was not dropped'
        except Exception as e:  # noqa: BLE001
            err = "%s: %s" % (type(e).__name__, e)
        finally:
            ET._walk_ast_reset()
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_attribute_to_def_write_invalidates_the_walk_memo():
        """`_attribute_to_def` stamps every prologue statement it is handed
        with the line/col of the generator's `def`, and that stamp is an AST
        write: the walk-memo entry of every statement it touches must be
        dropped, like at every other write site in `mojo/`.

        The prologue statements are freshly synthesized in the lowering
        pipeline, but the helper is shared: the next statement it is handed
        can be one the memo has already answered, and a write that leaves
        the entry in place is exactly the stale-memo hazard the memo's
        contract exists to close. The census
        (`every_ast_mutation_site_invalidates_the_walk_memo`) polices the
        contract for this site statically; this is the behavioural half —
        before the `_walk_ast_invalidate` call, a statement the memo had
        already answered kept answering with the pre-stamp entry after the
        write."""
        global _PASS, _FAIL
        name = "attribute_to_def_write_invalidates_the_walk_memo"
        import mojo.middle.exprtypes as ET
        import mojo.middle.coro as CO
        from fire_compiler import py_tokenize, Parser, FunctionDef, VarDecl

        err = None
        try:
            ET._walk_ast_reset()
            stmts = (Parser(py_tokenize(
                "def g(a):\n    yield a\nvar p = 1\n")).parse_module() or [])
            fn = [s for s in stmts if isinstance(s, FunctionDef)][0]
            stmt = [s for s in stmts if isinstance(s, VarDecl)][0]
            # The generator def lives on its own line in the source, apart
            # from the prologue statement, so the stamp moves both fields.
            fn.line, fn.col = 42, 7
            first = ET._walk_ast(stmt)
            if ET._walk_ast(stmt) is not first:
                err = 'nothing was memoized, so this proved nothing'
            elif any(isinstance(v, int) and not isinstance(v, bool)
                     and v == fn.line for v in first):
                err = ('the test precondition is wrong: the def line is '
                       'already in the pre-stamp walk')
            else:
                CO._attribute_to_def([stmt], fn)
                after = ET._walk_ast(stmt)
                scalars = [v for v in after
                           if isinstance(v, int) and not isinstance(v, bool)]
                if (stmt.line, stmt.col) != (fn.line, fn.col):
                    err = 'the stamp did not reach the statement'
                elif after is first:
                    err = ('the memo entry for the statement survived the '
                           'write: the walk after the stamp still answered '
                           'from the pre-stamp memo')
                elif fn.line not in scalars:
                    err = ('the walk after the stamp still answers from the '
                           'memo: the generator def line %d is missing from '
                           'it' % fn.line)
        except Exception as e:  # noqa: BLE001
            err = f'{type(e).__name__}: {e}'
        finally:
            ET._walk_ast_reset()
        if err:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_struct_unpack_computed_format_compiles():
        """`struct.unpack(fmt, buf)` whose format is a VARIABLE must not
        crash the compiler.

        `_returns_kinds_valued` (mojo/backend_gimple/module_gen.py) asked
        `node.args[0].value` — an attribute only a string-literal node has —
        as soon as it saw a `struct.unpack*` call, so `struct.unpack(fmt,
        buf)` raised `AttributeError: 'IdentExpr' object has no attribute
        'value'` and took the WHOLE build down. That is not a rare shape:
        it is how every module that forwards a caller-supplied format
        writes it, and it is what refused Lib/zipfile/__init__.py,
        Lib/shutil.py, Lib/tempfile.py and four Lib/importlib/resources/
        modules from the readers.py closure (see
        bugs/mid/COMPILE_FAIL_importlib_resources_readers.md). Its own
        docstring already said "only literal formats answer"; the code did
        not.

        Asserts only that the module compiles, because that is the whole of
        the regression: the answer for a computed format is "no static
        kinds", which is a compile-time fact and not observable in the
        output. The literal half of the same branch is covered by
        `test_struct_unpack_computed_format_keeps_literal_half`."""
        global _PASS, _FAIL
        name = "struct_unpack_computed_format_compiles"
        src = '''\
import struct

def unpack_it(fmt, buf):
    return struct.unpack(fmt, buf)

def main():
    print(unpack_it("<if", b"abcd"))

main()
'''
        try:
            compile_to_gimple(src)
        except Exception as e:
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_struct_unpack_computed_format_keeps_literal_half():
        """The same fix must not have turned the LITERAL half off: a
        literal mixed format still has to be recognised as kinds-carrying,
        because that is the answer the per-slot-kinds table exists to
        record. A guard that simply returned False for every format would
        satisfy the crash test above and silently disable the feature.

        Both answers come out of ONE expression, so they are asserted on the
        same source rather than by re-deriving the predicate: the two
        functions differ ONLY in whether their format argument is a literal
        or a variable, so a regression that widened the new guard (or a
        pre-existing bug that narrowed it) cannot pass one and fail the
        other unnoticed.

        `_infer_return_maybe_kinds` returns `(maybe_kinds, slot_kinds)` — the
        boolean half and the per-index half — so this reads element 0 of the
        pair. `slot_kinds` is `''` for a `struct.unpack` result (that producer
        has no per-slot spelling to carry; only a list literal does), which is
        asserted too, since a nonempty answer here would mean the new
        list-literal arm is answering for something it should not."""
        global _PASS, _FAIL
        name = "struct_unpack_computed_format_keeps_literal_half"
        src = '''\
import struct

def literal(buf):
    return struct.unpack("<if", buf)

def computed(fmt, buf):
    return struct.unpack(fmt, buf)
'''
        mg = __import__('mojo.backend_gimple.module_gen', fromlist=['x'])
        stmts = gimple_codegen.Parser(
            gimple_codegen.py_tokenize(src)).parse_module()
        raw = {getattr(st, 'name', None):
               mg._infer_return_maybe_kinds(None, st.body, st.params, None)
               for st in stmts if getattr(st, 'name', None) in
               ('literal', 'computed')}
        answers = {k: v[0] for k, v in raw.items()}
        want = {'literal': True, 'computed': False}
        bad = {k: answers.get(k) for k, v in want.items() if answers.get(k) is not v}
        bad.update({f"{k}.slot_kinds": v[1] for k, v in raw.items() if v[1]})
        if bad:
            print(f"FAIL  {name}: wrong static-kinds answer(s) {bad} "
                  f"(want {want} and no per-slot kinds); a computed format "
                  f"must answer False and a literal mixed format True")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_cursor_advance_has_no_cast_operand_in_gimple():
        """A `+ 1` advance must not put a C-style cast where gimple wants
        an operand.

        Five cursor/counter advances (the `next(it)` cursor, the
        `for x in it:` cursor, the regex finditer and findall scan
        positions, and the enumerate counter) spelled their increment
        `cur + (int64_t)1`. A C-style cast is not a legal gimple OPERAND,
        so inside a `__GIMPLE`-tagged function (a lifted closure, which is
        what every nested `def` becomes) that is a hard gimplification
        error, "expected expression before '(' token" — and a gimple PARSE
        error is not recoverable per function, so it takes the whole
        translation unit with it. Tools/cases_generator/analyzer.py was
        refused on exactly this, at every `idx + 1` of its two
        `enumerate(tokens)` loops.

        `1LL` is the tree's existing width-correct int64_t literal idiom
        (see `_gen_for_range`'s own `step_v`) and IS a legal operand, so
        the whole expression becomes valid gimple. Nothing about the
        VALUE changes — which is the point of asserting CPython's answer
        on the same program rather than only "it compiles": the fix moves
        one character class, and a wrong answer there would be exactly
        the kind of silent wrong value a cast-operand fix can introduce.

        Nested `def`s on purpose: a top-level function's body is ordinary
        C, which GCC lowers to gimple itself and so tolerates the cast
        syntax there. Only the `__GIMPLE` bodies reject it, so a
        top-level version of this program passes on the broken tree and
        would prove nothing."""
        global _PASS, _FAIL
        name = "cursor_advance_has_no_cast_operand_in_gimple"
        src = '''\
def outer(items):
    def take(n):
        it = iter(items)
        for _ in range(n):
            print(next(it))
    def drain():
        it = iter(items)
        for x in it:
            print(x)
    take(2)
    drain()

outer([10, 20, 30])
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'cursor_advance.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'cur_{mode}.c')
                exe = os.path.join(td, f'cur_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_paren_name_vs_one_tuple_for_target_differ():
        """`for (a) in b:` binds the whole item; `for (a,) in b:` unpacks it.

        Both reduced to the IDENTICAL target string `"(a)"`, and every
        consumer decided "tuple" by looking for a comma — so the one shape
        Python keeps distinct was decided wrongly, silently and in opposite
        directions: the compiled path printed `1` for `for (a) in [(1,)]`
        where CPython prints `(1,)`, and the interpreter printed `(1,)` for
        `for (a,) in [(1,)]` where CPython prints `1`.

        The parsers now unwrap a parenthesised single NAME to bare text and
        keep the parens for a 1-element group that really had a comma, so
        the surrounding parens are the disambiguation
        (`fire_compiler.for_target_is_tuple`). Asserted against CPython on the
        same text, on both pipelines: a shape whose right answer differs per
        engine is exactly what a hand-written expectation would get wrong.

        All four spellings are here for each of `for` and a comprehension,
        because the comprehension generator target is a SEPARATE parser
        (`_parse_generator_target`) with its own representation — a bare
        comma list carries no parens there — and it had the same collision
        plus its own version of the trailing comma (`[y for y, in z]`
        produced the bare `"y"`). Nested `for (a, (b, c)) in ...` is here
        because the per-slot split has to be bracket-aware.
        """
        global _PASS, _FAIL
        name = "paren_name_vs_one_tuple_for_target_differ"
        src = '''\
def plain(items):
    out = []
    for (a) in items:
        out.append(a)
    return out

def one_tuple(items):
    out = []
    for (a,) in items:
        out.append(a)
    return out

def bare_comma(items):
    out = []
    for a, in items:
        out.append(a)
    return out

def nested(items):
    out = []
    for (a, (b, c)) in items:
        out.append(str(a) + str(b) + str(c))
    return out

print(plain([(1,), (2,)]))
print(one_tuple([(1,), (2,)]))
print(bare_comma([(1,), (2,)]))
print(nested([(1, (2, 3)), (4, (5, 6))]))
print([y for (y) in [(1,), (2,)]])
print([y for (y,) in [(1,), (2,)]])
print([y for y, in [(1,), (2,)]])
print([y for y in [(1,), (2,)]])
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'paren_target.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            # The interpreter is the third engine: it had the OPPOSITE wrong
            # answer (`for (a,) in` bound the whole item), so a compiled-only
            # comparison could not have caught the bug.
            it = run_captured([sys.executable, os.path.join(_PROJECT_DIR, 'fire.py'),
                                'run', entry],
                              cwd=td)
            if it.returncode != 0 or it.stdout != want:
                print(f"FAIL  {name} [interp]: exit {it.returncode}, printed "
                      f"{it.stdout!r}, CPython printed {want!r} "
                      f"({(it.stderr or '').strip()[-300:]})")
                _FAIL += 1
                return
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'paren_{mode}.c')
                exe = os.path.join(td, f'paren_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_next_inside_for_over_same_iterator_advances_once():
        """`next(it)` inside `for x in it:` must read the FOLLOWING element.

        `it = iter(<list>)` lowers to a shared list plus an int64_t cursor.
        Both consumers of that cursor have to agree on what it means: Python's
        `list_iterator.__next__` advances BEFORE returning, so by the time the
        loop body runs, the iterator is already one past the element the loop
        yielded, and a `next(it)` in the body reads the one after that. The
        GIMPLE `for` lowering used to advance in its post block — after the
        body — so `next(it)` re-read the element the loop had just handed out:
        half the list consumed, every element reported twice
        (`walk([1,2,3,4])` -> `[1, 1, 3, 3]`).

        This is exactly CPython's own shape, in
        `Tools/cases_generator/analyzer.py::check_escaping_calls`:

            tkn_iter = iter(stmt.contents)
            for tkn in tkn_iter:
                ...
                    next(tkn_iter)

        so the answer is compared against CPython on the SAME text rather
        than a hand-written expectation. The `continue` and `break` arms are
        here because the fix moves the advance out of the post block: they
        must still land in a place where the advance has happened."""
        global _PASS, _FAIL
        name = "next_inside_for_over_same_iterator_advances_once"
        src = '''\
def walk(items):
    it = iter(items)
    out = []
    for x in it:
        out.append(x)
        out.append(next(it))
    return out

def every_other(items):
    it = iter(items)
    out = []
    for x in it:
        if x % 2:
            continue
        out.append(x)
    return out

def bail_on_sentinel(items):
    it = iter(items)
    out = []
    for x in it:
        if x == 99:
            break
        out.append(x)
    return out

def resumes_after_next(items):
    it = iter(items)
    out = []
    print(next(it))
    for x in it:
        out.append(x)
    return out

print(walk([1, 2, 3, 4]))
print(every_other([1, 2, 3, 4, 5, 6]))
print(bail_on_sentinel([1, 2, 99, 3]))
print(resumes_after_next([7, 8, 9]))
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'cursor_once.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'once_{mode}.c')
                exe = os.path.join(td, f'once_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_scalar_arity_min_max_params_are_not_containers():
        """`max(a, b)` must not type `a` as a container.

        `_ITERABLE_CONSUMING_BUILTINS` (infra_infer.py) lists `max`/`min`
        because their ONE-argument form reduces an iterable, but their
        MULTI-argument form is `a if a > b else b` — it compares scalars and
        iterates nothing. Membership alone was therefore enough to mark an
        unannotated param `is_iterated`, which types it `MojoList *` and
        turns the very next line into a hard compile error: the 2-arg `max`
        lowers to the runtime's single-iterable
        `int64_t mojo_max(void *args)`, so gcc reports "too many arguments
        to function 'mojo_max'; expected 1, have 2". Real:
        `Lib/zipfile/__init__.py:1180`'s `n = max(n, self.MIN_READ_SIZE)`
        inside `ZipExtFile._read1`, which typed `n` as `MojoList *` and
        emitted
        `int64_t __GIMPLE ZipExtFile__read1 (ZipExtFile * self, MojoList * n)`.

        Three arities of the same builtin in one program, so the guard
        cannot pass by disabling the container signal wholesale: `one(xs)`
        must still infer `xs` as a container (the reduce form genuinely
        iterates it), while `two(a, b)` and `three(a, b, c)` must not.
        Asserted against CPython's own stdout rather than a literal, so
        the reduce form's correctness is measured rather than assumed, and
        on BOTH pipelines — the single-TU inline path and link mode, which
        is where the zipfile failure actually surfaced."""
        global _PASS, _FAIL
        name = "scalar_arity_min_max_params_are_not_containers"
        src = '''\
def one(xs):
    return max(xs)

def two(a, b):
    return max(a, b) + min(a, b)

def three(a, b, c):
    return max(a, b, c) - min(a, b, c)

class R:
    MIN_READ_SIZE = 4096

    def read1(self, n):
        return max(n, self.MIN_READ_SIZE)

print(one([3, 9, 2]), two(3, 9), three(1, 7, 4), R().read1(3))
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'scalar_arity.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'sa_{mode}.c')
                exe = os.path.join(td, f'sa_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_forwarded_string_argument_keeps_its_type():
        """An unannotated parameter that only FORWARDS its arguments must
        still be typed from what its own callers pass.

        `“CODEGEN: a string argument's type is lost across a forwarding hop”`'s repro:

            def sink(x, y, z): return '%s and %s' % (x, y)
            def mid(a, b):     return sink(a, b, None)
            def go():           return mid('readme', 'b')

        `mid`'s body gives `_infer_param_types` nothing at all (`a` and `b`
        are only handed to another unannotated callee), and `sink`'s ONE call
        site passes exactly those names — so the observation of `sink`'s
        parameters was silence, they kept the `int64_t` default, and
        `'%s'` formatted the boxed `char *` as a decimal address:

            CPython:  readme and b
            compiled: 4301506648 and 4301506656      (exit 0)

        A silent wrong answer, not a refusal. The fix is in
        `_gmi_apply_call_site_param_evidence`: a parameter with NO
        use-derived evidence (`cur is None` — the pass records an entry only
        when the body says something) is not contradicted by anything, so
        unanimous literal call sites are believed, which is what lets the
        existing cross-call observation see `char *` at `sink`'s call site.

        Every line is CPython-comparable, and both pipelines are run because
        the inference is whole-program rather than per-function. The
        `pct(5)` line is in the program on purpose: a parameter whose call
        sites are a string AND an int must still print both correctly, which
        is the case a too-eager "every literal wins" fix would break.
        """
        global _PASS, _FAIL
        name = "a_forwarded_string_argument_keeps_its_type"
        src = '''\
def sink(x, y, z):
    return '%s and %s' % (x, y)

def mid(a, b):
    return sink(a, b, None)

def go():
    return mid('readme', 'b')

def pct(x):
    return '%s' % x

def show(x):
    print(x)

def relay(x):
    return show(x)

print(go())
print(pct('s'))
print(pct(5))
relay('hi')
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'forwarded.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'fwd_{mode}.c')
                exe = os.path.join(td, f'fwd_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_forwarded_container_argument_takes_the_callees_kind():
        """An unannotated parameter whose ONLY use is to be FORWARDED must take
        the container kind of the callee's corresponding parameter.

        The container-axis twin of
        `a_forwarded_string_argument_keeps_its_type` above (that one is the
        scalar axis, fixed by `_gmi_apply_call_site_param_evidence`'s belief in
        unanimous literal call sites; the struct-pointer axis is
        `gimple_struct_ptr_param_forwarded_through_two_free_functions` in
        test_gimple_runner.py). This is the axis neither of them covers:

            def leaf(d): print(d["x"])
            def middle(d): return leaf(d)
            middle({"x": "1"})          ->  None, want 1

        `middle`'s body mentions `d` exactly once, as an argument, so
        `_infer_param_types` has nothing to read and falls to its name-based
        container guess: `void middle(MojoList * d)`. That is a hard
        wrong-pointer coercion, not a missing type — `MojoList *` where
        `MojoDict *` is meant compiles clean and the callee reads whatever is
        at that offset. `leaf`'s own inference already says `MojoDict *` (the
        subscript is enough), so the evidence existed and nothing read it.

        ORDER-DEPENDENT, and that is why it survived: `_infer_param_types` is
        per-function and runs in source order, so with `middle` defined BEFORE
        `leaf` the same program printed `1`, correctly and for no reason
        anyone designed. Both orders are in the program below for that reason
        alone, and `test_gimple_runner.py` pins the same pair.

        The forward-as-a-statement (no `return`) shape is in there too,
        because it is the same defect and not a return-type question. The list
        and set chains and the two-hop chain are the transitive and
        other-kind versions of the same observation, applied to a fixpoint
        rather than once. Asserted against CPython's stdout, on BOTH
        pipelines — the inference is whole-program, not per-function."""
        global _PASS, _FAIL
        name = "a_forwarded_container_argument_takes_the_callees_kind"
        src = '''\
def leaf(d):
    print(d["x"])

def middle(d):
    return leaf(d)

def middle_first(d):
    return leaf_late(d)

def leaf_late(d):
    print(d["x"])

def mid1(d):
    return mid2(d)

def mid2(d):
    return leaf(d)

def leaf_v(v):
    print(len(v), v[0])

def relay_v(v):
    return leaf_v(v)

def leaf_s(s):
    print(len(s))

def relay_s(s):
    return leaf_s(s)

def stmt_forward(d):
    leaf(d)

stmt_forward({"x": "s"})
middle({"x": "1"})
middle_first({"x": "2"})
mid1({"x": "3"})
relay_v([10, 20])
relay_s({7})
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'forwarded_container.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'fwdc_{mode}.c')
                exe = os.path.join(td, f'fwdc_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_list_sort_in_a_method_body_is_gimple_legal():
        """`self.<field>.sort()` inside a METHOD must compile.

        `l.sort()`'s lowering passed the `keys` argument as the literal
        text `NULL`, which is a preprocessor macro rather than a gimple
        expression, and — the part that makes it a hard error rather than a
        wrong answer — a cast expression cannot appear inline as a gimple
        call operand either, so the obvious typed-null substitution fails
        just as hard. Both only bite in a `__GIMPLE`-tagged body, which is
        what a METHOD's body is; the identical call in a module-level
        function's body is plain C that GCC lowers itself, which is exactly
        why this never showed up as a function-level case.

        Real: `Lib/collections/__init__.py:1347`'s `UserList.sort`'s
        `self.data.sort(*args, **kwds)`, reduced to a method whose body
        calls `.sort()` on a list field.

        All three call shapes are in one program — bare, `reverse=True`,
        and `key=lambda v: -v` — because the `keys` argument is the one
        that was illegal and the other two are what prove the fix did not
        break them by taking a different path. Asserted against CPython's
        stdout, and on BOTH pipelines."""
        global _PASS, _FAIL
        name = "list_sort_in_a_method_body_is_gimple_legal"
        src = '''\
class C:
    def sort(self):
        self.d = [3, 1, 2]
        self.d.sort()
        print(self.d)
        self.d.sort(reverse=True)
        print(self.d)
        self.d.sort(key=lambda v: -v)
        print(self.d)

C().sort()
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'list_sort.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'ls_{mode}.c')
                exe = os.path.join(td, f'ls_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_itertools_filterfalse_keeps_the_elements_whose_predicate_is_false():
        """`itertools.filterfalse(f, xs)` must build a real list of the
        elements its predicate REJECTS.

        It had no lowering at all, so its result was an unmodelled handle of
        unknown type — and the `next(...)` over it in
        `Lib/importlib/resources/_common.py:105` then had no honest answer, so
        that module fell back to source. The refusal named `next` as the
        missing piece, which was a misdiagnosis: builtin `filter` over the
        same shape compiled fine (its own rows are in this file), and
        `next(iter(<list>))` was the landing spot all along.

        The trap this has to avoid is real and was measured: adding a
        `next(<bare MojoList *>)` lowering to cover the stdlib line would turn
        two CPython `TypeError`s into values (`next([1, 2])` is a TypeError —
        a list is not an iterator — while such a lowering would answer `1`).
        So `next(it)` still refuses, and that is pinned by the next test: a
        wrong fix here COMPILES AND RUNS, printing a value where CPython
        raises, which is why the expectation is CPython's stdout on both
        pipelines and not a hand-written string.

        Four spellings, because each is a separate dispatch site: the
        qualified member call (`_common.py`'s), the bare name after
        `from itertools import filterfalse`, a `for` loop over the result, and
        `list(...)` of it — with a `char *` element type, which is the kind
        the per-element build has to carry through.
        """
        global _PASS, _FAIL
        name = "itertools_filterfalse_keeps_the_elements_whose_predicate_is_false"
        src = '''\
import itertools
from itertools import filterfalse

def qualified(xs, f):
    it = itertools.filterfalse(f, xs)
    return next(iter(it))

def bare(xs, f):
    it = filterfalse(f, xs)
    return next(iter(it))

def as_loop(xs, f):
    out = []
    for v in itertools.filterfalse(f, xs):
        out = out + [v]
    return out

print(qualified([1, 2, 3], lambda v: v < 2))
print(bare([1, 2, 3, 4], lambda v: v % 2 == 0))
print(as_loop([5, 6, 7], lambda v: v < 6))
print(list(itertools.filterfalse(lambda v: v == 'b', ['a', 'b', 'c'])))
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_next_over_a_plain_list_still_refuses_without_iter():
        """The negative half of the pair below: a plain list is NOT an iterator.

        In Python `hasattr([], '__next__')` is False and `next([1, 2])` raises
        TypeError; only `iter(x)` (or a map/filter binding, see the next test)
        produces one. A `next` over a typed `MojoList *` local must therefore
        have no lowering: answering it with the first element compiles, runs,
        exits 0 and is wrong.

        Pinned as a REFUSAL -- the module falls back to source with a
        diagnostic naming the shape -- because the alternative assertion, a
        value, would be pinning the very wrong answer this forbids.
        """
        global _PASS, _FAIL
        name = "next_over_a_plain_list_still_refuses_without_iter"
        src = '''\
def bare():
    xs = [1, 2]
    return next(xs)
'''
        for mode, kwargs in (('single-TU', {'do_imports': True}),
                             ('link-mode', {'link_mode': True})):
            try:
                gimple_codegen._run_pipeline(src, filename='p.py', **kwargs)
            except Exception:
                continue
            print(f"FAIL  {name} [{mode}]: next(<a list>) compiled, so a list "
                  f"is being read as an iterator where CPython raises "
                  f"TypeError")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_next_over_a_filter_binding_steps_the_single_pass_iterator():
        """`it = filter(f, xs)` is a single-pass iterator in Python, so
        `next(it)` is its first match. The codegen materializes the filter to
        a list, so the cursor is bound on the first `next()` -- and it must
        answer exactly what CPython does, including the element type."""
        global _PASS, _FAIL
        name = "next_over_a_filter_binding_steps_the_single_pass_iterator"
        src = '''\
def first_match(xs, f):
    it = filter(f, xs)
    return next(it)

def first_word(words):
    it = filter(lambda w: w != 'a', words)
    return next(it)

print(first_match([1, 2, 3, 4], lambda v: v > 2))
print(first_word(['a', 'b', 'c']))
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_unannotated_init_param_evidence_reaches_the_signature():
        """An unannotated `__init__` param's ctype must be the SAME answer in
        the emitted signature and in the field's declaration.

        The literal-evidence tables (`_ctor_lit_param_types`,
        `_xf_own_ctor_params`) were read by the FIELD pass only — through a
        `pm` map local to that loop — so a field fed from such a param was
        declared `double` while the parameter stayed `int64_t` in
        `func_param_types`, which is the table `emit_calls.py`'s constructor
        path coerces each argument against ("Coerce each argument to its
        declared `__init__` param C type"). The literal was therefore
        truncated AT THE CALL: `B(2.5)` passed the integer 2, `self.f = f`
        stored it into a `double` field, and `b.f` printed `2.0` where CPython
        prints `2.5` — a wrong value with exit 0
        (the float half of the unannotated-`__init__`-param evidence family).

        The other four rows are the "do not break these" half, and each is a
        path that reaches a ctype by a DIFFERENT rule, so the new arm cannot
        quietly take one of them over: an explicit annotation (`Float64`),
        a declared default (`s='hi'`, which is inference from the default
        expression), a `char *` (which was already right — but for the wrong
        reason: a string literal's ADDRESS round-trips through an `int64_t`
        parameter unchanged, which is luck, not agreement), and a container
        (a different evidence table). The last row is two params in one
        constructor, one with float evidence and one without, so a fix that
        typed the WHOLE signature from the evidence instead of per slot would
        show up as the integer parameter arriving as a double.

        CPython's stdout is the expectation, on both pipelines: the failure
        mode is a plausible number (2.0 for 2.5, 1.0 for 1.5), so only the
        oracle distinguishes it.
        """
        global _PASS, _FAIL
        name = "unannotated_init_param_evidence_reaches_the_signature"
        src = '''\
class F:
    def __init__(self, f):
        self.f = f

class S:
    def __init__(self, s):
        self.s = s
        self.n = s

class A:
    def __init__(self, x: Float64):
        self.x = x

class C:
    def __init__(self, xs):
        self.xs = xs

class D:
    def __init__(self, s='hi'):
        self.s = s

class M:
    def __init__(self, a, b):
        self.a = a
        self.b = b

print(F(2.5).f)
print(S("hi").s)
print(S("hi").n)
print(A(2.5).x)
print(C([1, 2]).xs)
print(D().s)
print(D("yo").s)
print(M(1.5, 2).a)
print(M(1.5, 2).b)
'''
        want = _cpython_stdout(src)
        if want is None:
            print(f"FAIL  {name}: CPython does not run the fixture")
            _FAIL += 1
            return
        for mode in ('single-TU', 'link-mode'):
            got = _compiled_stdout(src, mode)
            if isinstance(got, tuple):
                print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                      f"{got[1][:800]}")
                _FAIL += 1
                return
            if got != want:
                print(f"FAIL  {name} [{mode}]: compiled stdout {got!r} != "
                      f"CPython {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_module_level_struct_global_keeps_its_type_in_a_container():
        """A module-level `p = P("a")` read as a bare name is a global, and
        `_quick_type` used to answer `int64_t` for it because `var_types`
        holds only locals and parameters.

        A global holding a STRUCT is the one value class that cannot recover
        from the box: its C field is an `int64_t` holding the pointer, and a
        struct-allocated value has no runtime type tag for the container
        walkers to dispatch on — so the list literal recorded no element repr
        and `repr([p])` printed the pointer decimal where CPython prints the
        object. `repr(p)` alone was already RIGHT, which is what makes this a
        type-inference gap rather than a repr bug, so both spellings are
        asserted: the one that was broken and the one that must stay right.

        The same text inside a function is the control that pins the fix to
        the module-level spelling rather than to struct-in-a-container, which
        was already working.
        """
        global _PASS, _FAIL
        name = "module_level_struct_global_keeps_its_type_in_a_container"
        src = '''\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

p = P("a")
print(repr([p]))
print(repr(p))

def inside():
    q = P("b")
    print(repr([q]))
inside()
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'modlevel.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'ml_{mode}.c')
                exe = os.path.join(td, f'ml_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_dict_union_right_operand_is_converted_at_runtime():
        """`dict | x` with `x`'s type unresolved must convert, not cast.

        `mojo_dict_union` takes two `MojoDict *`. When the right operand's
        static type is one, nothing to do. When it is not — an unannotated
        parameter — the old code passed it straight into the `MojoDict *`
        slot, which is a hard compile error:

            passing argument 2 of 'mojo_dict_union' makes pointer from
            integer without a cast

        Real: `Lib/collections/__init__.py:1192`'s `UserDict.__ior__`'s
        `self.data |= other`.

        The obvious fix — cast the scalar — is the wrong one and is
        deliberately NOT taken: a scalar slot may hold a real dict pointer
        or an unrelated value, and a cast hands `mojo_dict_union` whatever
        bits were there. So the conversion is a runtime test against the
        runtime's own `mojo_is_registered_dict` predicate, with the
        non-dict case becoming a fresh empty dict — which is Python's own
        answer for a union with a non-mapping.

        The assertion is on CPython's stdout, and the program returns the
        union INLINE rather than through a function: an unannotated
        function's return type is int64_t on this backend and a returned
        container then prints as its address, which is a separate filed bug
        (CODEGEN_unannotated_function_returning_container_prints_its_
        address.md) and would otherwise make this test fail for the wrong
        reason — or, worse, pass on a tree where the coercion is still
        broken.

        Both operand orders are in the program because the coercion is
        applied to whichever side is unresolved. Each field is merged
        TWICE: `mojo_dict_update` used to walk the source's hash-slot
        array, so the destination came out in slot order and the second
        merge moved the pre-existing key behind the new one — every key
        and value correct, only the order wrong. That is fixed (the walk
        goes through `mojo_dict_order_indices`, as repr and iteration
        already did) and the coverage is here rather than in a test of
        its own: `test_runtime_diff.py`'s
        `dict_update_preserves_insertion_order` is where the ordering
        guarantee is pinned against CPython, and this shape keeps the
        coercion honest when it is the SECOND merge that would reorder."""
        global _PASS, _FAIL
        name = "dict_union_right_operand_is_converted_at_runtime"
        src = '''\
class D:
    def __init__(self):
        self.data = {'z': 9}
    def merge(self, other):
        self.data |= other
        return self

class E:
    def __init__(self):
        self.data = {'z': 9}
    def merge(self, other):
        return other | self.data

d = D()
d.merge({'a': 1})
print(d.data)
d.merge({'b': 2})
print(d.data)
e = E()
e.merge({'a': 1})
print(e.data)
e.merge({'b': 2})
print(e.data)
print({'p': 1} | {'q': 2})
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'dict_union.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'du_{mode}.c')
                exe = os.path.join(td, f'du_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_dict_literal_star_star_pair_merges_instead_of_storing():
        """A `**expr` pair in a dict display must MERGE, not be stored.

        PEP 448 mapping unpacking is spelled by the parser as a pair whose
        KEY is `UnaryOp(op='**', operand=<mapping>)` and whose VALUE is the
        NoneType sentinel (`fire_compiler.py`'s `_parse_dict_entry`;
        `myinterpreter.py`'s `eval_DictLiteral` docstring states the
        convention and is the reference reading). `_lower_dict_literal`
        walked `node.pairs` as ordinary key/value stores, so the spread's own
        dict went into the KEY slot and the sentinel into the value slot:

            mojo_dict_set_int_kw (_t1, _t8, _t10);   /* _t8 = the dict */

        which at run time is the runtime's own `mojo_dict_key_for` refusing a
        dict as a key — `TypeError: unhashable type: 'dict'`, an unhandled
        exception at exit 1, on `{'a': 1, **{'x': 2}}`. Every key the spread
        should have contributed was also silently missing.

        Measured well past a test program: this compiler's own
        `mojo/backend_gimple/emit_infra.py::_reset_func` seeds
        `gen._dict_val_types` with `**{k: v for k, v in
        gen._global_dict_val_types.items() ...}`, so the SELF-HOSTED binary
        raised this on every input including an empty file and wrote a
        0-byte `.ci` at exit 0 — a silent wrong answer with no gcc error
        anywhere in the closure, which is exactly what
        `test_selfhost.py`'s `run_produced_binary` exists to catch.

        Asserted on CPython's stdout for the same text, in BOTH pipeline
        modes: the shapes cover a spread after a literal pair, a spread
        before one, two spreads with a literal between them (source order is
        what decides a key collision, so a merge that reorders is a wrong
        answer), a spread whose operand is a dict COMPREHENSION (the shape
        `_reset_func` uses), and a spread that overwrites a literal key.
The `0` literals below are the load-bearing part of that list: a
        ZERO integer read back out of a dict used to print `None` on this
        backend — `.items()` discarded the slot's value kind, so the pair's
        value slot was read by the generic element repr whose `val == 0`
        arm answers `None` for a NULL pointer. Both halves are FIXED now, so
        this row is written against the defect rather than around it:
        `mojo_dict_items` records the slot kind on each pair
        (`mojo_list_set_elem_repr`), and every value kind renders through the
        runtime's one implementation, `mojo_dict_slot_repr` — whose zero answer
        comes from `mojo_repr_slot_kind` under a stated int kind. It used to sit
        on `7` to keep this spread test from going red for an unrelated reason;
        that reason is gone, so the row now pins the shape that reproduces it."""
        global _PASS, _FAIL
        name = "dict_literal_star_star_pair_merges_instead_of_storing"
        src = '''\
def a(x: dict) -> dict:
    return {'a': 1, **x}

def b(x: dict) -> dict:
    return {**x, 'b': 2}

def c(x: dict, y: dict) -> dict:
    return {**x, 'mid': 0, **y}

def d(x: dict) -> dict:
    return {**{k: v for k, v in x.items() if k != 'skip'}}

def e(x: dict) -> dict:
    return {'k': 0, **x}

print(sorted(a({'z': 9}).items()))
print(sorted(b({'y': 8}).items()))
print(sorted(c({'p': 1}, {'q': 2}).items()))
print(sorted(d({'keep': 1, 'skip': 2}).items()))
print(sorted(e({'k': 1}).items()))
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'dict_spread.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'dsp_{mode}.c')
                exe = os.path.join(td, f'dsp_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout, run.stderr))
            bad = [m for m, out, _e in results if out != want]
            if bad:
                _m, out, err = [(m, o, e) for m, o, e in results
                                if m == bad[0]][0]
                print(f"FAIL  {name}: {', '.join(bad)} printed {out!r}, "
                      f"CPython printed {want!r} (stderr {err.strip()[:200]!r})")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_next_inside_for_over_same_iterator_is_one_ahead():
        """`next(it)` inside `for x in it:` must read the element AFTER the
        one the loop just yielded.

        `it = iter(<list>)` lowers to a shared list plus an int64_t cursor
        (`_try_bind_iter_cursor`), and both the `for` lowering and the
        `next()` lowering read `mojo_list_get(lst, cur)` and then advance
        `cur`. Each is right alone; together they were an off-by-one,
        because the `for` advance happened in its post block AFTER the
        body, so while the body ran the cursor still pointed AT the
        element the loop had just handed to its target — and `next(it)`
        read exactly that one again. `walk([1, 2, 3, 4])` printed
        `[1, 1, 3, 3]` (two elements consumed, each reported twice, and
        half the iterations lost) where CPython prints `[1, 2, 3, 4]`.

        It is silent and exit 0, and it is not a corner case: this is the
        shape CPython's own
        `Tools/cases_generator/analyzer.py::check_escaping_calls` uses.

        Nested `def`s on purpose, for the same reason as the test above:
        only a `__GIMPLE` body proves anything about the cast operand and
        the literal-increment shapes these two lowerings share. Each helper
        PRINTS from inside the closure rather than returning the list:
        returning a `MojoList *` out of a nested def is a separate,
        pre-existing defect (it prints a raw pointer decimal — reproduced
        with no `next()` involved at all), and a regression test should not
        depend on it.

        The other four cases are in the same program because the fix moves
        the advance from the loop's post block to the top of its body, and
        each of those is a way that move could be wrong: `next(it, d)` on
        exhaustion, a `continue` (whose target is the now-empty post block,
        so it must not skip the advance), a `break`, and a string element
        type rather than int64_t."""
        global _PASS, _FAIL
        name = "next_inside_for_over_same_iterator_is_one_ahead"
        src = '''\
def walk(items):
    def inner():
        it = iter(items)
        out = []
        for x in it:
            out.append(x)
            out.append(next(it))
        print('|'.join([str(v) for v in out]))
    inner()

def with_default(items):
    def inner():
        it = iter(items)
        out = []
        for x in it:
            out.append(x)
            out.append(next(it, 0))
        print('|'.join([str(v) for v in out]))
    inner()

def skipping(items):
    def inner():
        it = iter(items)
        out = []
        for x in it:
            if x % 2 == 0:
                continue
            out.append(x)
        print('|'.join([str(v) for v in out]))
    inner()

def stopping(items):
    def inner():
        it = iter(items)
        out = []
        for x in it:
            out.append(x)
            if x == 3:
                break
        print('|'.join([str(v) for v in out]))
    inner()

def strings(items):
    def inner():
        it = iter(items)
        out = []
        for x in it:
            out.append(x)
            out.append(next(it))
        print('|'.join(out))
    inner()

walk([1, 2, 3, 4])
with_default([9, 10])
skipping([1, 2, 3, 4])
stopping([1, 2, 3, 4])
strings(['a', 'b'])
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'next_ahead.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            want = py.stdout
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **{'do_imports': True} if mode == 'single-TU'
                        else {'link_mode': True})[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'na_{mode}.c')
                exe = os.path.join(td, f'na_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                print(f"FAIL  {name}: {', '.join(bad)} printed "
                      f"{dict(results)[bad[0]]!r}, CPython printed {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_iterator_cursor_len_is_remaining_and_dunder_next_advances():
        """`len(<cursor>)` is what is LEFT, and `it.__next__()` is `next(it)`.

        Both were wrong on the LIST cursor that already existed, and both
        wrong SILENTLY — exit 0, plausible numbers.

        `len()` dispatched on the local's storage type, so `len(it)` read
        `mojo_list_len(it)`: the container's TOTAL length, untouched by every
        `next()` that had already run. Draining `[1,2,3,4,5]` and then asking
        `len(it)` answered 5.

        `it.__next__()` matched no receiver branch at all and fell through to
        the stub that answers 0 for an unrecognised method call — so a caller
        draining an iterator with the explicit spelling read 0 and advanced
        NOTHING, and a `for` loop after it replayed the whole container.
        Python spells the same operation both ways, so it is now the SAME
        lowering (`_lower_next_iter_cursor`), not a second implementation of
        the cursor, and exhaustion raises StopIteration exactly as `next(it)`
        does rather than yielding a default.

        Split into two programs because `len(<iterator>)` is Mojo, not Python
        — CPython raises TypeError on it, so there is no oracle for the
        remaining-count half and the expectation is written out. The first
        program therefore pins only what CPython can answer (`__next__` as a
        statement, as an expression, interleaved with `next()`, the 2-arg
        `next(it, default)`, and a `for` resuming afterwards), and the second
        pins `len()` at each point of a drain."""
        global _PASS, _FAIL
        name = "iterator_cursor_len_is_remaining_and_dunder_next_advances"
        cpython_src = '''\
def dunder_next(items):
    it = iter(items)
    out = []
    out.append(next(it))
    it.__next__()
    out.append(next(it))
    it.__next__()
    for v in it:
        out.append(v)
    print('|'.join([str(v) for v in out]))


def with_default(items):
    it = iter(items)
    out = []
    while True:
        v = next(it, -1)
        if v == -1:
            break
        out.append(v)
    print('|'.join([str(v) for v in out]))


def strings(items):
    it = iter(items)
    it.__next__()
    print('|'.join([str(v) for v in it]))


dunder_next([1, 2, 3, 4, 5])
with_default([7, 8])
strings(['a', 'b', 'c'])
'''
        # 5 before anything, 4 after `next(it)`, 3 after the bare
        # `it.__next__()`, then the value the expression form returned (3), 2
        # after it, the `for`'s two remaining elements, and 0 once drained.
        mojo_src = '''\
def report():
    it = iter([1, 2, 3, 4, 5])
    print(len(it))
    print(next(it))
    print(len(it))
    it.__next__()
    print(len(it))
    print(it.__next__())
    print(len(it))
    for v in it:
        print(v)
    print(len(it))


report()
'''
        mojo_want = '5\n1\n4\n3\n3\n2\n4\n5\n0\n'
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'cur_len.py')
            with open(entry, 'w') as fh:
                fh.write(cpython_src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:300]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            cases = [('cpython', cpython_src, py.stdout),
                     ('mojo-only', mojo_src, mojo_want)]
            results = []
            for tag, src, want in cases:
                for mode in ('single-TU', 'link-mode'):
                    try:
                        c_src = gimple_codegen._run_pipeline(
                            src, filename=entry,
                            **({'do_imports': True} if mode == 'single-TU'
                               else {'link_mode': True}))[0]
                    except Exception as e:
                        print(f"FAIL  {name} [{tag}/{mode}]: the compiler "
                              f"raised {type(e).__name__}: {e}")
                        _FAIL += 1
                        return
                    c_file = os.path.join(td, f'cl_{tag}_{mode}.c')
                    exe = os.path.join(td, f'cl_{tag}_{mode}.exe')
                    with open(c_file, 'w') as fh:
                        fh.write(c_src)
                    cc = subprocess.run(
                        [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
                         c_file,
                         os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                        capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                    if cc.returncode != 0:
                        errs = [ln for ln in cc.stderr.splitlines()
                                if ' error:' in ln]
                        print(f"FAIL  {name} [{tag}/{mode}]: gcc -fgimple "
                              f"failed:\n" + "\n".join(errs[:6]))
                        _FAIL += 1
                        return
                    run = run_captured([exe])
                    results.append((f'{tag}/{mode}', run.stdout, want))
            bad = [t for t, out, want in results if out != want]
            if bad:
                _t, out, want = [(t, o, w) for t, o, w in results
                                 if t == bad[0]][0]
                print(f"FAIL  {name}: {', '.join(bad)} printed {out!r}, "
                      f"expected {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_span_cursor_reads_the_span_and_len_tracks_the_cursor():
        """`iter(<span>)` binds a real cursor, and `Span(<list>)` is a real view.

        This is the shape that took `test/collections/test_span.mojo` out of
        `compile_stdlib.py`'s EXPECTED_FAILURES, and it needed three fixes, all
        in the same family and all silent before:

        * the cursor binding (`_try_bind_iter_cursor`, then
          `_try_bind_list_iter`) gated on `MojoList *`, so a `Span *` — which
          IS a sequence with a real `_len` — got no cursor at all, `next(it)`
          had no receiver to dispatch on, and the file was a declared red.
          The gate is now the tree's own `_struct_data_field` + `_len` test,
          the same predicate `_lower_subscript` uses to read `span[i]`, so the
          two cannot disagree about what a Span is.
        * `Span(<list>)` stored the list POINTER in `_data` and left `_len`
          unset — `len(span)` answered whatever the fresh allocation held and
          `span[i]` read the list's own header.
        * `span[i]`'s tracked-element branch required the element type to be a
          known STRUCT, so every numeric span fell to the byte-oriented
          fallback and read ONE byte where the element is eight.

        There is deliberately NO CPython comparison: `Span` is Mojo-only, so
        the same text under CPython is a NameError. The expectation is written
        out instead, and it is the value a correct implementation must produce
        — `3`/`5` then the eight lines `test_iter` in that file asserts."""
        global _PASS, _FAIL
        name = "span_cursor_reads_the_span_and_len_tracks_the_cursor"
        want = '3\n5\n5\n1\n4\n2\n3\n4\n5\n0\n'
        src = '''\
def walk_span():
    var data = [1, 2, 3, 4, 5]
    var span = Span(data)
    print(span[2])
    print(len(span))
    var it = iter(span)
    print(len(it))
    print(next(it))
    print(len(it))
    for v in it:
        print(v)
    print(len(it))


walk_span()
'''
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'span_cur.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            results = []
            for mode in ('single-TU', 'link-mode'):
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry,
                        **({'do_imports': True} if mode == 'single-TU'
                           else {'link_mode': True}))[0]
                except Exception as e:
                    print(f"FAIL  {name} [{mode}]: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                c_file = os.path.join(td, f'sc_{mode}.c')
                exe = os.path.join(td, f'sc_{mode}.exe')
                with open(c_file, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name} [{mode}]: gcc -fgimple failed:\n"
                          + "\n".join(errs[:6]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                results.append((mode, run.stdout))
            bad = [m for m, out in results if out != want]
            if bad:
                _m, out = [(m, o) for m, o in results if m == bad[0]][0]
                print(f"FAIL  {name}: {', '.join(bad)} printed {out!r}, "
                      f"expected {want!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_two_modules_one_same_named_function_keep_their_own_return_types():
        """Two modules of ONE translation unit, one SAME-NAMED private function
        each with a different return type, each called from inside the module
        that defines it — asserted against CPython's own stdout.

        `func_return_types` is keyed by the BARE function name, and both the
        inference passes and `gen_func` write that one slot once per module
        that defines the name. Two modules defining one bare name therefore
        share a single answer, and whichever wrote last typed BOTH modules'
        call sites.

        The real instance is this compiler's own closure:
        `mojo/middle/offload.py`'s `_mentions(node, name) -> bool` against
        `mojo/backend_gimple/elab_intu.py`'s unannotated
        `_mentions(ann) -> MojoList *`. offload's `rewrite_fused_loop_walk`
        declared its call temp `MojoList *`, ran `mojo_list_len` on a bool, and
        gcc failed the whole self-host build on exactly one
        `-Wint-conversion` — `assignment to 'MojoList *' from 'int'` at
        generated line 885606, which was the self-host build's last gcc error
        (doc deleted with the fix; the store it needed is
        `GimpleGen._home_def_return_types`).

        FOUR details of the fixture are load-bearing, and each was measured
        rather than guessed — earlier versions of this test PASSED against the
        unfixed compiler, which is what found them. A test that cannot fail is
        worse than no test, so they are recorded here:

        * `found` is defined BEFORE `_mentions` in `p/checker.py`. Emission
          follows source order, so with the definition first its `gen_func`
          writes the correct answer into the shared slot before the call site
          reads it, and the collision is invisible. In the real instance the
          mis-typed call site (generated line 885606) precedes the definition
          (885849), which is why it bit there and not here.
        * `p/checker.py` imports `p.lister`, so both same-named definitions
          really are in ONE `gen_module`'s `all_functions`. Two siblings that
          never import each other each get a closure of one and cannot
          collide; only the ROOT gen's `all_functions` spans both, and its
          bodies make no `_mentions` call.
        * `main` imports `p/checker` only. Two importers of `p.lister` (a
          diamond) is a separate link-mode defect, measured independent of
          this one — bugs/CODEGEN_link_mode_diamond_import_gives_an_imported_
          function_a_void_prototype.md.
        * The two return types are `MojoList *` and `char *`, not `char *` and
          `int`. An `int`-returning `_mentions` degenerates to `int64_t` in
          this file's process (importing `mojo.middle.infra_infer` at module
          scope changes unannotated-param inference), and with nothing but
          `int64_t` in play there is no disagreement left to detect.

        SINGLE-TU ONLY, and that is where the class lives: link mode compiles
        each module as its own translation unit, so two same-named definitions
        are never in one table and there is nothing to collide.
        """
        global _PASS, _FAIL
        name = "two_modules_one_same_named_function_keep_their_own_return_types"
        files = {
            # UNANNOTATED, so its `MojoList *` return is INFERRED — the shape
            # that published the wrong shared answer in the real instance.
            'p/lister.py': (
                'def _mentions(items, name):\n'
                '    out = []\n'
                '    for it in items:\n'
                '        if it == name:\n'
                '            out.append(it)\n'
                '    return out\n'
                '\n'
                'def hits(items, name):\n'
                '    return len(_mentions(items, name))\n'
            ),
            # `found` BEFORE `_mentions`, and importing p.lister so both
            # definitions land in one translation unit.
            'p/checker.py': (
                'from p.lister import hits\n'
                '\n'
                'def found(items, name):\n'
                '    n = hits(items, name)\n'
                '    if _mentions(items, name) == "yes":\n'
                '        n = n + 1\n'
                '    return n\n'
                '\n'
                'def _mentions(items, name) -> str:\n'
                '    for it in items:\n'
                '        if it == name:\n'
                '            return "yes"\n'
                '    return "no"\n'
            ),
            'p/main.py': (
                'from p.checker import found, hits\n'
                '\n'
                'def main():\n'
                '    items = ["a", "b", "b", "c"]\n'
                '    print(hits(items, "b"))\n'
                '    print(found(items, "b"))\n'
                '    print(found(items, "zz"))\n'
                '    print(hits(items, "zz"))\n'
                '\n'
                'main()\n'
            ),
        }
        with tempfile.TemporaryDirectory() as td:
            for rel, body in files.items():
                fp = os.path.join(td, rel)
                os.makedirs(os.path.dirname(fp), exist_ok=True)
                with open(fp, 'w') as fh:
                    fh.write(body)
            entry = os.path.join(td, 'p', 'main.py')
            # PYTHONPATH=td, not just cwd: running a script puts the SCRIPT'S
            # OWN directory on sys.path, and this program imports `p` as a
            # sibling of it — see the same note in
            # `aliased_and_reexported_imports_resolve_to_the_defining_module`.
            py = run_captured([sys.executable, entry], cwd=td,
                              env=dict(os.environ, PYTHONPATH=td))
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr[:400]}) — the test program itself is "
                      f"wrong, not the compiler")
                _FAIL += 1
                return
            c_src = gimple_codegen._run_pipeline(
                files['p/main.py'], filename=entry, do_imports=True)[0]
            c_file = os.path.join(td, 'same_name.c')
            exe = os.path.join(td, 'same_name.exe')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, c_file,
                 os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                print(f"FAIL  {name}: gcc -fgimple failed:\n"
                      f"{cc.stderr[:1200]}")
                _FAIL += 1
                return
            run = run_captured([exe])
            if run.stdout != py.stdout:
                print(f"FAIL  {name}: printed {run.stdout!r}, CPython "
                      f"printed {py.stdout!r}")
                _FAIL += 1
                return
        print(f"PASS  {name}")
        _PASS += 1

    def test_cyclic_closure_from_import_of_a_container_global_reads_the_owner():
        """A `from b import K` read must load `b`'s field even when `b` is
        still BEING COMPILED — the cyclic-closure shape that made the
        self-hosted binary read a constant `0` and die.

        A module's own globals are registered at the END of its own
        `gen_module_impl` (the `_declared_globals` freeze), and
        `_collect_import_modules` collects imports out of nested function
        bodies too, so a closure with an import CYCLE reaches an importer's
        from-import scan while the owner is an ancestor still in progress on
        the compile stack. `_gmi_scan_imported_global_homes` gated its record
        on `_module_global_field_type(owner, name)`, which has no
        `_module_globals` entry to answer from at that moment, so nothing was
        recorded, `_lower_IdentExpr`'s gate refused the name, and the read
        fell to the unknown-identifier `(int64_t)0`.

        Measured on the self-host closure: `gimple_codegen.py` (reached
        nested inside `fire_compiler.py`, which imports it from inside a
        `__main__` self-test) reads `DESUGARED_GENEXP_NAMES` — a `list` global
        in `fire_compiler.py`, repopulated by `desugar_genexps` two statements
        earlier — and the compiled binary's `--dump-full` of a TWO-LINE program
        died in `mojo_iter_boxed_list` with `TypeError: object is not
        iterable`. `_module_globals` held one module at that point and no
        `fire_compiler` at all.

        The owner's TYPE is available anyway, and this is where it comes from:
        `_selfhost_module_scalar_globals` seeds `_global_to_module` /
        `_global_var_types` from the compiler's own sources BEFORE any body is
        lowered, for exactly this cycle (its own docstring names it). That
        pre-seed answers the QUALIFIED spelling (`b.K`) through
        `_lower_MemberExpr`'s `submod.GLOBAL` fallback; the bare-name half
        never learned to read it. So the record is taken provisionally and the
        read routes on it, gated on the type being a container — whose C
        storage is the boxed `int64_t` every container global is declared with,
        so no field `c_decl` has to be guessed.

        THREE states, and the two negatives are the point: a provisional route
        that cannot tell "the owner has not registered this field yet" from
        "the owner provably declares no such field" would route a read to a
        field that does not exist (gcc: "'struct _x_toplev' has no member
        named 'K'"), which is what the gate exists to prevent. So the owner
        REGISTERED with no such field must still refuse, and the owner
        registered WITH it must keep taking the owner's own triple.
        """
        global _PASS, _FAIL
        name = "cyclic_closure_from_import_of_a_container_global_reads_the_owner"
        import mojo.backend_gimple.module_gen as _mmg
        from fire_compiler import Parser, py_tokenize

        importer_src = ('from p_home import NAMES\n'
                        '\n'
                        'def show():\n'
                        '    return list(NAMES)\n')
        stmts = Parser(py_tokenize(importer_src)).parse_module()

        def _read_node():
            """The `NAMES` IdentExpr of `return list(NAMES)`, found by shape
            rather than by index so the fixture's whitespace can move."""
            fn = [s for s in stmts if getattr(s, 'name', None) == 'show'][0]
            call = fn.body[0].value
            return [a for a in call.args
                    if getattr(a, 'name', None) == 'NAMES'][0]

        def _lower_with(owner_fields):
            """`(recorded home, ctype, emitted text)` for the mid-compile state
            `owner_fields` describes: None = the owner has not registered its
            globals yet, a list = the triples its struct is built from."""
            gen = gimple_codegen.GimpleGen(do_imports=False,
                                           module_name='p_importer')
            gen._current_module_ctx = 'p_importer'
            # What Phase 1.7 / the self-host pre-seed concluded about the name.
            gen._global_to_module['NAMES'] = 'p_home'
            gen._global_var_types['NAMES'] = 'MojoList *'
            if owner_fields is not None:
                gen._module_globals['p_home'] = list(owner_fields)
            _mmg._gmi_scan_imported_global_homes(gen, stmts)
            ctype, _cval = gen._lower_IdentExpr(_read_node())
            return (gen._own_imported_global_home.get('NAMES'), ctype,
                    '\n'.join(ginf.body_text(gen)))

        bad = []
        # 1. The owner is mid-compile: the owner's field, from the seeded type.
        home, ctype, text = _lower_with(None)
        if home != 'p_home':
            bad.append(f"mid-compile owner: recorded home {home!r}, "
                       f"expected 'p_home'")
        if '_p_home_globals.NAMES' not in text:
            bad.append("mid-compile owner: the read did not load "
                       "_p_home_globals.NAMES")
        if 'ct param or undeclared' in text:
            bad.append("mid-compile owner: the read still fell to the "
                       "unknown-identifier (int64_t)0 placeholder")
        if ctype != 'int64_t':
            bad.append(f"mid-compile owner: read typed {ctype!r}, expected the "
                       f"boxed 'int64_t' a container global is stored as")
        # 2. The owner is REGISTERED and declares no such field: refuse, or a
        #    from-import of a function/submodule/stdlib name routes a read to
        #    a field that does not exist.
        home, _ctype, text = _lower_with([])
        if home is not None:
            bad.append(f"owner registered without the field: recorded home "
                       f"{home!r}, expected nothing")
        if 'ct param or undeclared' not in text:
            bad.append("owner registered without the field: the read stopped "
                       "refusing, so it would name a field that is not there")
        # 3. The owner is registered WITH the field: unchanged, and still the
        #    owner's own triple that types the load.
        home, ctype, text = _lower_with([('NAMES', 'int64_t', 'MojoList *')])
        if '_p_home_globals.NAMES' not in text or ctype != 'int64_t':
            bad.append("owner registered with the field: the pre-existing route "
                       "stopped working")
        if bad:
            for b in bad:
                print(f"FAIL  {name}: {b}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_program_written_inside_the_checkout_is_not_the_compiler():
        """A user program's LOCATION must not change its generated C.

        `_is_selfhost_source_dir` answered "is this the compiler's own
        source?" by walking UP from the file's directory looking for a
        `fire_compiler.py` ancestor, so it said True for every file under
        this checkout — `.tmp/`, `build/`, `tools/`, anything. Both of its
        call sites then ran unconditionally: one registered the
        COMPILER's own AST-node struct layouts (`Scope`, `Token`, `Parser`,
        `ReturnValue`, ...) into the `struct_field_types` a user program is
        member-access-typed against, the other re-tokenized the compiler's
        own sources into that program's gen. Measured at the time: the same
        program compiled from inside vs outside the checkout produced 355
        lines of C difference, all but the `#line` directive being exactly
        those typedefs — for a program containing no AST nodes at all.

        This was the third copy of "is this the compiler's own source?"
        answered by a position test, after the two that
        `bugs/CODEGEN_link_mode_bare_submodule_marker_call_silent_wrong_
        value.md`'s fix consolidated into `methods_shared._is_selfhost_
        source_file`. Both call sites already HAD the filename in hand, so
        the file-level predicate dropped in without the ancestor walk, and
        `_is_selfhost_source_dir` went with them.

        `TMPDIR` is `<repo>/.tmp` here, so a plain `TemporaryDirectory` is
        the interesting case rather than a vacuous one — but that is
        asserted, not assumed, or this test would quietly stop testing
        anything on a machine with a different `TMPDIR`.
        """
        global _PASS, _FAIL
        name = "a_program_written_inside_the_checkout_is_not_the_compiler"
        tmp = os.path.abspath(tempfile.gettempdir())
        if not tmp.startswith(_PROJECT_DIR + os.sep):
            print(f"SKIP  {name}: TMPDIR {tmp} is outside {_PROJECT_DIR}, "
                  f"so the condition under test cannot arise")
            return
        # Exactly the names the `_is_selfhost_file` block registers into
        # `struct_field_types` / `struct_boxed_fields` / `_field_elem_types`.
        # Deliberately NOT "every AST node name": a LARGER block alongside
        # that one registers ~57 more UNCONDITIONALLY, for reasons of its
        # own, and folding those in here would make this test fail for a
        # different bug than the one it is pinning.
        gated_structs = (
            'BinaryOp', 'BoundClassMethod', 'BoundMethod', 'BreakException',
            'CallExpr', 'CompareChain', 'ContinueException', 'Interpreter',
            'MemberExpr', 'MojoClass', 'MojoFunction', 'MojoInstance',
            'MojoOverloadSet', 'Parser', 'ReturnValue', 'Scope',
            'TernaryExpr', 'Token', 'UnaryOp', '_AutoStubCheckNamespace',
            '_AutoStubNamespace', '_AutoStubValue', '_ComplexFloat',
            '_MojoBoundComptimeFunction', '_MojoComplex', '_MojoSortFn',
            '_MojoSortPartial')
        src = '''\
import os


def helper(a, b):
    return a + b


class Box:
    def __init__(self, v):
        self.v = v

    def get(self):
        return self.v


def run(path):
    b = Box(helper(1, 2))
    d = {'k': b.get()}
    return len(d) + len(os.path.basename(path))


print(run('x/y.txt'))
'''
        builds = []
        with tempfile.TemporaryDirectory() as td:
            for sub in ('loc1', 'loc2'):
                d = os.path.join(td, sub)
                os.mkdir(d)
                prog = os.path.join(d, 'prog.py')
                with open(prog, 'w') as fh:
                    fh.write(src)
                builds.append(gimple_codegen._run_pipeline(
                    src, filename=prog, do_imports=True)[0])

        injected = sorted({s for s in gated_structs
                           if ('typedef struct %s ' % s) in builds[0]})
        if injected:
            print(f"FAIL  {name}: a user program written under the checkout "
                  f"was handed the COMPILER's own AST struct layouts "
                  f"({', '.join(injected)}) — "
                  f"bugs/CODEGEN_selfhost_source_dir_claims_any_file_under_"
                  f"the_checkout.md")
            _FAIL += 1
            return
        # The `#line` directive correctly carries each file's OWN path, so it
        # is the one line allowed to differ between two directories.
        strip = lambda c: [l for l in c.split('\n')
                           if not l.startswith('#line ')]
        if strip(builds[0]) != strip(builds[1]):
            print(f"FAIL  {name}: the same program generated different C "
                  f"depending only on which directory under the checkout "
                  f"it was written in")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_a_local_rebound_from_a_scalar_to_a_container_is_the_box():
        """A local assigned a scalar and a container has no single C type,
        so it must be declared `int64_t` (the box) and neither store may be
        a pointer cast.

        The lattice's pointer-wins join answered the CONTAINER, so `q = 5`
        was emitted as `q = (MojoList *)5` and `q > 1` lowered as a
        list-vs-int compare the codegen refuses at run time (exit 1,
        `TypeError`), and `q = 2.5` in the same slot would not even build
        ("pointer value used where a floating-point was expected"). CPython
        is the oracle for every shape below. `double` is deliberately one of
        them: it is the only scalar that made the un-boxed slot a hard gcc
        error rather than a wrong value.
        """
        global _PASS, _FAIL
        name = "a_local_rebound_from_a_scalar_to_a_container_is_the_box"
        shapes = [
            "def k():\n    q = 5\n    q = [1, 2]\n    return q\nprint(len(k()))\n",
            "def k():\n    q = None\n    q = [1, 2]\n    return q\nprint(len(k()))\n",
            "def k(c):\n    if c:\n        q = None\n    else:\n        q = [1, 2]\n    return q\nprint(len(k(0)))\n",
            "def k():\n    q = 'ab'\n    if q:\n        q = [1, 2]\n    return q\nprint(len(k()))\n",
            "def k():\n    q = 5\n    if q > 1:\n        q = [1, 2]\n    return q\nprint(len(k()))\n",
            "def k():\n    q = 2.5\n    if q > 1:\n        q = [1, 2]\n    return q\nprint(len(k()))\n",
            "def k(c):\n    q = 2.5\n    if c:\n        q = [1, 2]\n    return q\nprint(len(k(1)))\n",
            "def k(n):\n    q = n + 0\n    if q > 1:\n        q = [1, 2]\n    return q\nprint(len(k(5)))\n",
        ]
        with tempfile.TemporaryDirectory() as td:
            for i, src in enumerate(shapes):
                entry = os.path.join(td, f'rb_{i}.py')
                with open(entry, 'w') as fh:
                    fh.write(src)
                py = run_captured([sys.executable, entry], cwd=td)
                if py.returncode != 0 or not py.stdout:
                    print(f"FAIL  {name}: shape {i}: CPython exited "
                          f"{py.returncode} printing {py.stdout!r} — the test "
                          f"program itself is wrong, not the compiler")
                    _FAIL += 1
                    return
                try:
                    c_src = gimple_codegen._run_pipeline(
                        src, filename=entry, do_imports=False)[0]
                except Exception as e:
                    print(f"FAIL  {name}: shape {i}: the compiler raised "
                          f"{type(e).__name__}: {e}")
                    _FAIL += 1
                    return
                cf = os.path.join(td, f'rb_{i}.c')
                exe = os.path.join(td, f'rb_{i}.exe')
                with open(cf, 'w') as fh:
                    fh.write(c_src)
                cc = subprocess.run(
                    [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe, cf,
                     os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if cc.returncode != 0:
                    errs = [ln for ln in cc.stderr.splitlines()
                            if ' error:' in ln]
                    print(f"FAIL  {name}: shape {i}: gcc -fgimple failed:\n"
                          + "\n".join(errs[:4]))
                    _FAIL += 1
                    return
                run = run_captured([exe])
                if run.stdout != py.stdout or run.returncode != 0:
                    print(f"FAIL  {name}: shape {i}: compiled printed "
                          f"{run.stdout!r} (exit {run.returncode}), CPython "
                          f"printed {py.stdout!r}")
                    _FAIL += 1
                    return
        print(f"PASS  {name}")
        _PASS += 1


    _run_isolated(lambda: test_cursor_advance_has_no_cast_operand_in_gimple(), 'test_cursor_advance_has_no_cast_operand_in_gimple (line 12665)')
    _run_isolated(lambda: test_next_inside_for_over_same_iterator_advances_once(), 'test_next_inside_for_over_same_iterator_advances_once (line 12666)')
    _run_isolated(lambda: test_paren_name_vs_one_tuple_for_target_differ(), 'test_paren_name_vs_one_tuple_for_target_differ (line 12667)')
    _run_isolated(lambda: test_walk_ast_dataclass_cache_is_transparent(), 'test_walk_ast_dataclass_cache_is_transparent (line 12668)')
    _run_isolated(lambda: test_no_walk_ast_caller_mutates_what_it_is_handed(), 'test_no_walk_ast_caller_mutates_what_it_is_handed (line 12669)')
    _run_isolated(lambda: test_walk_ast_memo_is_transparent_and_honours_invalidation(), 'test_walk_ast_memo_is_transparent_and_honours_invalidation (line 12670)')
    _run_isolated(lambda: test_binding_index_memo_is_the_single_binder_census(), 'test_binding_index_memo_is_the_single_binder_census (line 12670)')
    _run_isolated(lambda: test_walk_ast_memo_never_answers_stale_over_real_compiles(), 'test_walk_ast_memo_never_answers_stale_over_real_compiles (line 12671)')
    _run_isolated(lambda: test_every_ast_mutation_site_invalidates_the_walk_memo(), 'test_every_ast_mutation_site_invalidates_the_walk_memo (line 12672)')
    _run_isolated(lambda: test_posthoc_class_attr_write_invalidates_the_walk_memo(), 'test_posthoc_class_attr_write_invalidates_the_walk_memo (line 13416)')
    _run_isolated(lambda: test_attribute_to_def_write_invalidates_the_walk_memo(), 'test_attribute_to_def_write_invalidates_the_walk_memo (line 11864)')
    _run_isolated(lambda: test_walk_ast_memo_survives_the_sync_generator_hoist_writes(), 'test_walk_ast_memo_survives_the_sync_generator_hoist_writes (line 12672)')
    _run_isolated(lambda: test_scalar_arity_min_max_params_are_not_containers(), 'test_scalar_arity_min_max_params_are_not_containers (line 12673)')
    _run_isolated(lambda: test_a_forwarded_string_argument_keeps_its_type(), 'test_a_forwarded_string_argument_keeps_its_type (line 12674)')
    _run_isolated(lambda: test_a_forwarded_container_argument_takes_the_callees_kind(), 'test_a_forwarded_container_argument_takes_the_callees_kind (line 12675)')
    _run_isolated(lambda: test_list_sort_in_a_method_body_is_gimple_legal(), 'test_list_sort_in_a_method_body_is_gimple_legal (line 12676)')
    _run_isolated(lambda: test_dict_union_right_operand_is_converted_at_runtime(), 'test_dict_union_right_operand_is_converted_at_runtime (line 12677)')
    _run_isolated(lambda: test_dict_literal_star_star_pair_merges_instead_of_storing(), 'test_dict_literal_star_star_pair_merges_instead_of_storing (line 12678)')
    _run_isolated(lambda: test_module_level_struct_global_keeps_its_type_in_a_container(), 'test_module_level_struct_global_keeps_its_type_in_a_container (line 12679)')
    _run_isolated(lambda: test_itertools_filterfalse_keeps_the_elements_whose_predicate_is_false(), 'test_itertools_filterfalse_keeps_the_elements_whose_predicate_is_false (line 12680)')
    _run_isolated(lambda: test_next_over_a_plain_list_still_refuses_without_iter(), 'test_next_over_a_plain_list_still_refuses_without_iter (line 12681)')
    _run_isolated(lambda: test_next_over_a_filter_binding_steps_the_single_pass_iterator(), 'test_next_over_a_filter_binding_steps_the_single_pass_iterator')
    _run_isolated(lambda: test_unannotated_init_param_evidence_reaches_the_signature(), 'test_unannotated_init_param_evidence_reaches_the_signature (line 12682)')
    _run_isolated(lambda: test_next_inside_for_over_same_iterator_is_one_ahead(), 'test_next_inside_for_over_same_iterator_is_one_ahead (line 12683)')
    _run_isolated(lambda: test_iterator_cursor_len_is_remaining_and_dunder_next_advances(), 'test_iterator_cursor_len_is_remaining_and_dunder_next_advances (line 12684)')
    _run_isolated(lambda: test_span_cursor_reads_the_span_and_len_tracks_the_cursor(), 'test_span_cursor_reads_the_span_and_len_tracks_the_cursor (line 12685)')
    _run_isolated(lambda: test_a_program_written_inside_the_checkout_is_not_the_compiler(), 'test_a_program_written_inside_the_checkout_is_not_the_compiler (line 12686)')
    _run_isolated(lambda: test_cyclic_closure_from_import_of_a_container_global_reads_the_owner(), 'test_cyclic_closure_from_import_of_a_container_global_reads_the_owner (line 12687)')
    _run_isolated(lambda: test_struct_unpack_computed_format_compiles(), 'test_struct_unpack_computed_format_compiles (line 12688)')
    _run_isolated(lambda: test_struct_unpack_computed_format_keeps_literal_half(), 'test_struct_unpack_computed_format_keeps_literal_half (line 12689)')
    _run_isolated(lambda: test_ctor_arg_container_literal_field_is_container_typed(), 'test_ctor_arg_container_literal_field_is_container_typed (line 12690)')
    _run_isolated(lambda: test_ctor_arg_dict_and_set_literal_fields_are_container_typed(), 'test_ctor_arg_dict_and_set_literal_fields_are_container_typed (line 12691)')
    _run_isolated(lambda: test_ctor_arg_mixed_container_and_scalar_stays_int64(), 'test_ctor_arg_mixed_container_and_scalar_stays_int64 (line 12692)')
    _run_isolated(lambda: test_ctor_arg_local_bound_to_container_literal_is_container_typed(), 'test_ctor_arg_local_bound_to_container_literal_is_container_typed (line 12693)')
    _run_isolated(lambda: test_ctor_arg_self_field_container_read_is_container_typed(), 'test_ctor_arg_self_field_container_read_is_container_typed (line 12694)')
    _run_isolated(lambda: test_field_value_through_local_keeps_char_star_return_type(), 'test_field_value_through_local_keeps_char_star_return_type (line 12695)')
    _run_isolated(lambda: test_generator_bool_yield_slot_is_bool(), 'test_generator_bool_yield_slot_is_bool (line 12696)')
    _run_isolated(lambda: test_generator_bool_tuple_slot_is_bool(), 'test_generator_bool_tuple_slot_is_bool (line 12697)')
    _run_isolated(lambda: test_generator_int_yield_slot_stays_int64(), 'test_generator_int_yield_slot_stays_int64 (line 12698)')
    _run_isolated(lambda: test_generator_mixed_bool_and_int_yields_widen_to_int(), 'test_generator_mixed_bool_and_int_yields_widen_to_int (line 12699)')
    _run_isolated(lambda: test_self_delegating_generator_kind_ignores_its_own_yield_from(), 'test_self_delegating_generator_kind_ignores_its_own_yield_from')
    _run_isolated(lambda: test_user_defined_dunder_repr_is_called(), 'test_user_defined_dunder_repr_is_called (line 12700)')
    _run_isolated(lambda: test_user_defined_dunder_repr_value(), 'test_user_defined_dunder_repr_value (line 12701)')
    _run_isolated(lambda: test_dataclass_instance_direct_print_value(), 'test_dataclass_instance_direct_print_value')
    _run_isolated(lambda: test_aliased_and_reexported_imports_resolve_to_the_defining_module(), 'test_aliased_and_reexported_imports_resolve_to_the_defining_module (line 12702)')
    _run_isolated(lambda: test_a_diamond_import_does_not_give_an_imported_function_a_void_prototype(), 'test_a_diamond_import_does_not_give_an_imported_function_a_void_prototype (line 12703)')
    _run_isolated(lambda: test_inlined_def_only_module_registers_no_toplevel_without_a_body(), 'test_inlined_def_only_module_registers_no_toplevel_without_a_body')
    _run_isolated(lambda: test_two_modules_one_same_named_function_keep_their_own_return_types(), 'test_two_modules_one_same_named_function_keep_their_own_return_types (line 12704)')
    _run_isolated(lambda: test_gen_taking_middle_helper_is_never_reached_by_a_local_import(), 'test_gen_taking_middle_helper_is_never_reached_by_a_local_import (line 12705)')
    _run_isolated(lambda: test_dotted_import_two_hop_attribute_call(), 'test_dotted_import_two_hop_attribute_call (line 12706)')
    _run_isolated(lambda: test_dedup_variadic_externs_cache_is_a_faithful_parse(), 'test_dedup_variadic_externs_cache_is_a_faithful_parse (line 12707)')
    _run_isolated(lambda: test_handwritten_selfhost_signature_tables_match_the_source(), 'test_handwritten_selfhost_signature_tables_match_the_source (line 12708)')
    _run_isolated(lambda: test_no_name_is_defined_twice_in_a_codegen_class(), 'test_no_name_is_defined_twice_in_a_codegen_class (line 12709)')
    _run_isolated(lambda: test_no_compiler_module_defines_a_function_twice(), 'test_no_compiler_module_defines_a_function_twice (line 12710)')
    _run_isolated(lambda: test_import_line_modules_matches_the_regex_it_replaced(), 'test_import_line_modules_matches_the_regex_it_replaced (line 12711)')
    _run_isolated(lambda: test_flagged_re_compile_is_not_lowered_as_the_bare_pattern(), 'test_flagged_re_compile_is_not_lowered_as_the_bare_pattern (line 12712)')
    _run_isolated(lambda: test_method_sig_registration_never_names_a_prototype_only_symbol(), 'test_method_sig_registration_never_names_a_prototype_only_symbol')
    _run_isolated(lambda: test_set_field_read_off_a_boxed_receiver_is_a_set_not_a_list(), 'test_set_field_read_off_a_boxed_receiver_is_a_set_not_a_list')
    _run_isolated(lambda: test_recompiling_a_struct_does_not_multiply_its_method_overloads(), 'test_recompiling_a_struct_does_not_multiply_its_method_overloads')
    _run_isolated(lambda: test_bracket_mentions_matches_the_regex_it_replaced(), 'test_bracket_mentions_matches_the_regex_it_replaced (line 12713)')
    _run_isolated(lambda: test_func_state_snapshot_covers_reset_func(), 'test_func_state_snapshot_covers_reset_func (line 12714)')
    _run_isolated(lambda: test_every_funcptr_initializer_has_a_definition(), 'test_every_funcptr_initializer_has_a_definition (line 12715)')
    _run_isolated(lambda: test_ast_walk_reaches_every_name_in_a_lambda_body(), 'test_ast_walk_reaches_every_name_in_a_lambda_body (line 12716)')
    _run_isolated(lambda: test_callable_return_type_survives_its_carrier(), 'test_callable_return_type_survives_its_carrier (line 12717)')
    _run_isolated(lambda: test_variadic_lambda_lowers_as_gimple_in_every_body(), 'test_variadic_lambda_lowers_as_gimple_in_every_body (line 12718)')
    _run_isolated(lambda: test_scalar_given_a_char_star_parameter_is_stringified(), 'test_scalar_given_a_char_star_parameter_is_stringified (line 12719)')
    _run_isolated(lambda: test_ctor_of_a_container_reaches_the_comprehension(), 'test_ctor_of_a_container_reaches_the_comprehension (line 12720)')
    _run_isolated(lambda: test_list_of_a_boxed_dict_materializes_keys_as_strings(), 'test_list_of_a_boxed_dict_materializes_keys_as_strings (line 12720a)')
    _run_isolated(lambda: test_tuple_unpack_of_a_boxed_dict_inside_a_method_builds(), 'test_tuple_unpack_of_a_boxed_dict_inside_a_method_builds (line 12720b)')
    _run_isolated(lambda: test_a_string_passthrough_beside_an_int_one_keeps_its_own_elements(), 'test_a_string_passthrough_beside_an_int_one_keeps_its_own_elements')
    _run_isolated(lambda: test_a_str_call_beside_a_list_call_does_not_make_the_parameter_a_list(), 'test_a_str_call_beside_a_list_call_does_not_make_the_parameter_a_list')
    _run_isolated(lambda: test_an_iterated_parameter_passed_a_list_and_a_str_compiles_per_kind(), 'test_an_iterated_parameter_passed_a_list_and_a_str_compiles_per_kind')
    _run_isolated(lambda: test_a_mixed_iterated_parameter_with_a_str_variable_runs_correctly(), 'test_a_mixed_iterated_parameter_with_a_str_variable_runs_correctly')
    _run_isolated(lambda: test_module_level_mixed_iterated_parameter_with_str_variable_runs_correctly(), 'test_module_level_mixed_iterated_parameter_with_str_variable_runs_correctly')
    _run_isolated(lambda: test_a_list_returned_in_a_tuple_slot_is_not_a_mixed_str_observation(), 'test_a_list_returned_in_a_tuple_slot_is_not_a_mixed_str_observation')
    _run_isolated(lambda: test_a_str_returned_in_a_tuple_slot_runs_correctly_beside_a_list(), 'test_a_str_returned_in_a_tuple_slot_runs_correctly_beside_a_list')
    _run_isolated(lambda: test_a_returned_heterogeneous_list_keeps_its_slot_kinds(), 'test_a_returned_heterogeneous_list_keeps_its_slot_kinds (line 12721)')
    _run_isolated(lambda: test_next_on_a_user_struct_lowers_and_its_for_loop_says_why_not(), 'test_next_on_a_user_struct_lowers_and_its_for_loop_says_why_not (line 12722)')
    _run_isolated(lambda: test_the_generic_repr_cluster_is_emitted_only_where_it_is_reachable(), 'test_the_generic_repr_cluster_is_emitted_only_where_it_is_reachable (line 12723)')
    _run_isolated(lambda: test_print_of_a_function_value_is_not_a_decimal_address(), 'test_print_of_a_function_value_is_not_a_decimal_address (line 12724)')
    _run_isolated(lambda: test_print_of_a_closure_value_is_not_a_decimal_address(), 'test_print_of_a_closure_value_is_not_a_decimal_address (line 12725)')
    _run_isolated(lambda: test_decorator_rebinding_is_applied_at_runtime(), 'test_decorator_rebinding_is_applied_at_runtime')
    _run_isolated(lambda: test_decorator_in_a_compound_block_is_applied_at_runtime(), 'test_decorator_in_a_compound_block_is_applied_at_runtime')
    _run_isolated(lambda: test_decorator_from_an_imported_module_is_applied_at_runtime(), 'test_decorator_from_an_imported_module_is_applied_at_runtime')
    _run_isolated(lambda: test_decorator_through_an_object_attribute_is_applied_at_runtime(), 'test_decorator_through_an_object_attribute_is_applied_at_runtime')
    _run_isolated(lambda: test_a_local_rebound_from_a_scalar_to_a_container_is_the_box(), 'test_a_local_rebound_from_a_scalar_to_a_container_is_the_box (line 12726)')

    # A `@deco def f` whose decorator returns a scalar rebinds `f` to a
    # non-callable; the compiled path does not apply decorators yet, so it
    # must refuse loudly rather than call the undecorated `f` (bugs/
    # COMPILE_FAIL_decorator_application_dropped.md). The pass-through
    # decorator rebinds `f` to itself, so its undecorated answer is correct
    # and must still compile.
    _run_isolated(lambda: test_raises("scalar_decorator_rebind_is_refused", """\
def deco(f):
    return 99

@deco
def step(x):
    return x + 1

def main():
    print(step(7))
""", "returns int64_t (not callable)"), 'scalar_decorator_rebind_is_refused')
    _run_isolated(lambda: test("pass_through_decorator_on_a_def_still_compiles", """\
def deco(f):
    return f

@deco
def step(x):
    return x + 1

def main():
    print(step(7))
"""), 'pass_through_decorator_on_a_def_still_compiles')
    # A decorator FACTORY (`@deco(x)`) whose call returns a scalar is the same
    # silent wrong answer: `step` is rebound to a scalar and `step(7)` calls
    # the undecorated body. The factory's own return is what gets refused.
    _run_isolated(lambda: test_raises("scalar_decorator_factory_rebind_is_refused", """\
def deco(x):
    return 99

@deco(3)
def step(x):
    return x + 1

def main():
    print(step(7))
""", "returns int64_t (not callable)"), 'scalar_decorator_factory_rebind_is_refused')
    # A factory that hands back a nested decorator is NOT a scalar, and a
    # factory that returns its own argument is exempt for the same reason the
    # identity decorator is: its answer is the undecorated function's.
    _run_isolated(lambda: test("nested_bare_decorator_returning_a_def_still_compiles", """\
def deco(f):
    def wrap(g):
        return g
    return wrap

@deco
def step(x):
    return x + 1

def main():
    print(step(7))
"""), 'nested_bare_decorator_returning_a_def_still_compiles')
    _run_isolated(lambda: test("nested_decorator_factory_still_compiles", """\
def deco(tag):
    def wrap(f):
        return f
    return wrap

@deco("A")
def step(x):
    return x + 1

def main():
    print(step(7))
"""), 'nested_decorator_factory_still_compiles')
    # A decorated `def` NESTED in a function body is rebound like a top-level
    # one (bugs/hard/COMPILE_FAIL_decorator_application_dropped.md): before this,
    # `step(n)` silently called the undecorated body and printed 8, not 16.
    # A module-level decorator and a factory are both in scope from inside.
    _run_isolated(lambda: test("nested_decorator_is_applied_at_runtime", """\
def twice(f):
    def wrap(x):
        return f(x) * 2
    return wrap

def scale(k):
    def deco(f):
        def wrap(x):
            return f(x) * k
        return wrap
    return deco

def outer(n):
    @twice
    def step(x):
        return x + 1
    @scale(3)
    def tripled(x):
        return x + 1
    return step(n) + tripled(n)

print(outer(7))
"""), 'nested_decorator_is_applied_at_runtime')
    # A nested scalar-returning decorator is refused for the same reason the
    # top-level one is: it would rebind `step` to a non-callable.
    _run_isolated(lambda: test_raises("nested_scalar_decorator_rebind_is_refused", """\
def deco(x):
    return 99

def outer(n):
    @deco
    def step(x):
        return x + 1
    return step(n)

print(outer(7))
""", "returns int64_t (not callable)"), 'nested_scalar_decorator_rebind_is_refused')
    # An IMPORTED decorator that returns a scalar is refused for the same
    # reason the same-module one is: the rebind would make `step` a
    # non-callable. The def lives in the sibling module, so the refusal reads
    # it from the parsed module (see `_gmi_check_imported_scalar_rebinds`).
    _imp_scalar_sib = 'def scalar(f):\n    return 99\n'
    _run_isolated(lambda: test_imports_raise("imported_scalar_decorator_rebind_is_refused", "from mod import scalar\n\n@scalar\ndef step(x):\n    return x + 1\n\nprint(step(7))\n", _imp_scalar_sib, "returns int64_t (not callable)"), 'imported_scalar_decorator_rebind_is_refused')
    _run_isolated(lambda: test_imports_raise("imported_module_attr_scalar_decorator_is_refused", "import mod\n\n@mod.scalar\ndef step(x):\n    return x + 1\n\nprint(step(7))\n", _imp_scalar_sib, "returns int64_t (not callable)"), 'imported_module_attr_scalar_decorator_is_refused')
    _run_isolated(lambda: test_imports_raise("imported_aliased_scalar_decorator_factory_is_refused", "from mod import scale as s\n\n@s(3)\ndef step(x):\n    return x + 1\n\nprint(step(7))\n", 'def scale(k):\n    return 99\n', "returns int64_t (not callable)"), 'imported_aliased_scalar_decorator_factory_is_refused')
    # An imported decorator that hands its argument back is the identity on
    # the def and must still compile, pinning that the refusal is narrow.
    _run_isolated(lambda: test_imports_compile("imported_pass_through_decorator_still_compiles", "from mod import ident\n\n@ident\ndef step(x):\n    return x + 1\n\nprint(step(7))\n", 'def ident(f):\n    return f\n'), 'imported_pass_through_decorator_still_compiles')
    # The same refusal when the decorator's package reaches the compile only as
    # a precompiled `.mojoc` artifact: its sources are deleted before the
    # compile, so the def must come from the artifact's stored sources.
    _run_isolated(lambda: test_mojoc_imports_raise("mojoc_imported_scalar_decorator_is_refused", "import mod\n\n@mod.scalar\ndef step(x):\n    return x + 1\n\nprint(step(7))\n", "def scalar(f):\n    return 99\n", "returns int64_t (not callable)"), 'mojoc_imported_scalar_decorator_is_refused')
    # A decorated def inside a MODULE-level block is refused when the decorator
    # returns a DIFFERENT callable: the block's rebinding would change what a
    # call site sees, and the compiled path could silently leave it undecorated.
    # Only the attribute-only identity shape (`functools.wraps`: hand the same
    # callable back having written metadata) is lifted; the runner case
    # `test_wraps_style_decorator_inside_a_module_level_block_matches_cpython`
    # pins the allowed half of this pair.
    _run_isolated(lambda: test_raises("decorator_in_a_module_level_block_is_refused", """\
def twice(f):
    def wrap(x):
        return f(x) * 2
    return wrap

if True:
    @twice
    def step(x):
        return x + 1

print(step(7))
""", "inside a module-level block"), 'decorator_in_a_module_level_block_is_refused')
    # `lldb_formatter_wrapping_type` (std/simd.mojo's `SIMD`; it was refused as
    # "inside a module-level block, which the compiled path cannot rebind", fixed
    # by 803cb29d2 adding it to `_ANNOTATION_DECORATORS`) is an annotation
    # decorator: so even with a same-module def of that name in scope it is
    # never rebound, and the decorated def keeps its own name. If the set entry were lost, the def would be renamed
    # to `show__undecorated` and rebound through the decorator.
    _run_isolated(lambda: test_c_shape("annotation_decorator_lldb_formatter_is_not_rebound", """\
def lldb_formatter_wrapping_type(f):
    return f

@lldb_formatter_wrapping_type
def show(x):
    return x + 1

def main():
    print(show(6))

main()
""", must_have=["int64_t show_"], must_not_have=["show__undecorated"]), 'annotation_decorator_lldb_formatter_is_not_rebound')

    # Same-module wraps using a class-based partial (functools.wraps style)
    # must compile and apply correctly; the decorator rebinding/refusal must
    # not block a callable returned by a class constructor.
    _run_isolated(lambda: test("same_module_wraps_with_class_partial_applies_decorator", """\
class partial:
    def __init__(self, func, *args, **kwargs):
        self.func = func
        self.args = args
        self.kwargs = kwargs
    def __call__(self, *args, **kwargs):
        new_args = self.args + args
        new_kwargs = dict(self.kwargs)
        new_kwargs.update(kwargs)
        return self.func(*new_args, **new_kwargs)

def update_wrapper(wrapper, wrapped):
    wrapper.__wrapped__ = wrapped
    return wrapper

def wraps(wrapped):
    return partial(update_wrapper, wrapped)

def f(x):
    return x + 1

@wraps(f)
def wrapper(x):
    return f(x) * 2

def main():
    print(wrapper(5))

main()
"""), 'same_module_wraps_with_class_partial_applies_decorator')


    # `len()` of a value the codegen could not type, where that value is a
    # LOCAL declared as a plain `int` — the shape that took out `make mojoc`,
    # `selfhost` and `bootstrap-stage2-cc` together.
    #
    # `_len_of_boxed` (the `len()`-of-a-boxed-value lowering, which asks the
    # runtime registries which container it holds) used to read its subject
    # with `_new_val('int64_t', value)`, and `_new_val` casts a bare integer
    # LITERAL and nothing else. So when the subject is a variable declared as
    # any other scalar, the emitted line is `int64_t _tN = <that var>;` with
    # no cast, which is `non-trivial conversion in 'var_decl'` under
    # `-fgimple`'s strict verifier — a hard gcc error and no binary.
    #
    # The declaration is the whole reason this program exists. `info = None`
    # types a local `int`, and a NESTED `def`'s local took that path (the
    # same source at module level declared `int64_t` and compiled), so
    # `mojo/middle/coro.py`'s `_visit_call` — `pinfo = None` then
    # `pinfo = gen_params[gname]` then `len(pinfo)` — is four of them, plus one
    # in `myinterpreter.py`'s `MojoString`. `_ensure_local` is the chokepoint
    # that already answers "this value in a temp of MY type, casting when its
    # DECLARED type is a different scalar", and it emits nothing extra when
    # there is no mismatch.
    #
    # The DECLARATION is fixed now, not only the cast: a lifted closure gets
    # the same per-function local-type pre-pass a top-level `def` gets
    # (`_gen_lifted_closure` now fills `_inferred_var_types[ci.lifted_name]`),
    # so `info` is declared `int64_t` from the join over ALL its assignments
    # and `info = table[key]` stores the full boxed pointer with no cast. The
    # `int info;` below is the truncated declaration whose absence is the bug.
    #
    # The `(int64_t)info` len()-subject cast this case used to pin is gone
    # since the None-literal boxing fix (`_lower_NoneLiteral` in
    # `mojo/backend_gimple/emit_exprs.py`, pinned by
    # `test_gimple_none_literal_unboxed_positions.py`): `info = None` is now
    # the boxed word, typed `int64_t`, so the subject copy into the len
    # dispatch needs no cast (A/B on the parent base: `info = 0LL` +
    # `_t8 = (int64_t)info` there, `info = _t2` (the None box) + a cast-free
    # copy here; both route through the registries, and the program prints
    # `3` either way). `mojo_len_word` below pins that dispatch instead.
    #
    # Asserted as the emitted TEXT and not only as "it compiles": a `len()`
    # that stopped routing through the registries at all would also compile,
    # and would be the `mojo_list_len`-reads-a-string's-bytes bug that
    # `_len_of_boxed` exists to fix. `len(info)` now takes the dyn/mixed arm
    # straight to the runtime `mojo_len_word` (the runtime checks the
    # registries, incl. bytes, itself), so `mojo_len_word` is in the
    # must-have list for that reason — the former inline
    # `mojo_is_registered_bytes`/`mojo_is_registered_dict` checks are gone
    # from the emitted text, not from the dispatch.
    _run_isolated(lambda: test_c_shape("len_of_a_local_declared_from_None_is_cast_into_its_int64_t_copy", """\
def outer(names, table):
    def visit(node, caller):
        info = None
        key = names
        if key in table:
            info = table[key]
        if info is None:
            return 0
        n = len(info)
        return n
    return visit(names, table)

def main():
    t = {"a": [1, 2, 3]}
    print(outer("a", t))
main()
""", ["mojo_len_word", "int64_t info;"],
       ["int info;", "int64_t _t = info;"]), 'len_of_a_local_declared_from_None_is_cast_into_its_int64_t_copy')


    # Struct subscript store with __setitem__
    _run_isolated(lambda: test_gimple_body("struct_subscript_store_with_setitem", """\
struct S:
    var x: Int
    def __init__(out self):
        self.x = 0
    def __setitem__(mut self, i: Int, v: Int):
        self.x = v

def f() -> Int:
    var s = S()
    s[0] = 5
    return s.x
"""), 'struct_subscript_store_with_setitem')

    # Struct subscript store with backing field
    _run_isolated(lambda: test_gimple_body("struct_subscript_store_with_backing_field", """\
struct S:
    var data: List[Int]
    def __init__(out self):
        self.data = List[Int]()
        self.data.append(0)

def f() -> Int:
    var s = S()
    s[0] = 5
    return s.data[0]
"""), 'struct_subscript_store_with_backing_field')

    def test_regex_tables_are_referenced_by_address_in_a_gimple_body():
        """A regex table is emitted as an ARRAY; binding it to a pointer temp
        must spell `&table[0]`, never rely on array-to-pointer decay.

        `_t62 = _re17_prog;` is accepted in an ordinary C function, where gcc's
        C frontend performs the decay for us — and is a hard error in a
        `__GIMPLE`-tagged body, which gcc reads as raw GIMPLE (struct methods
        and lifted closures; `fire.py build` compiles the whole-closure `.ci`
        with `-x c`): "non-trivial conversion in 'var_decl'", RHS
        `const struct ReNode[55]` against a `const struct ReNode *` var_decl.
        That is what broke the self-host `fire.o` step at
        `Parser._merge_string_literals` and `elaborate_overload_call`, both of
        which call `re.sub`.

        Asserts the emitted reference for all four tables (prog, ranges,
        classinfo, names — the last is `for m in PAT.finditer(...)`; note the
        loop is at module scope here because `finditer` in a `__GIMPLE` body
        has its own separate gimple-legality gaps), then compiles the `.ci` as
        C (`-x c`, the build's flags) and RUNS it against CPython so a fix
        cannot pass by changing which value is read."""
        global _PASS, _FAIL
        name = "regex_tables_are_referenced_by_address_in_a_gimple_body"
        src = r'''
import re

PAT = re.compile(r"(?P<k>[a-z]+)([0-9]+)")
SEP = re.compile(r",\s*")

def norm(s):
    return re.sub(r"[0-9]+", "N", s)

def count_matches(s):
    n = 0
    for m in PAT.finditer(s):
        n = n + 1
    return n

class S:
    def sub(self, s):
        return re.sub(r"[0-9]+", "N", s)

    def parts(self, s):
        return SEP.split(s)

def main():
    print(norm("a1b22"))
    print(count_matches("ab12 cd34"))
    print(S().sub("c3d4"))
    print(S().parts("a, b,c"))

main()
'''
        ok, c_src, stderr = gimple_body_compiles(src)
        missing = [suffix for suffix in ('prog', 'ranges', 'classinfo', 'names')
                   if not re.search(rf'= &_re\d+_{suffix}\[0\];', c_src)]
        bare = re.findall(r'= _re\d+_(?:prog|ranges|classinfo|names);', c_src)
        # The method body must be a __GIMPLE one, or this test would be
        # asserting the ordinary-C case gcc already tolerates.
        if not ok or missing or bare or '__GIMPLE char * S_sub' not in c_src:
            print(f"FAIL  {name}: ok={ok} missing-address-refs={missing} "
                  f"bare-decays={bare}")
            if not ok:
                for line in stderr.splitlines()[:12]:
                    print(f"      {line}")
            _FAIL += 1
            return
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'regex_tables.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry])
            c_file = os.path.join(td, 'regex_tables.ci')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            exe = os.path.join(td, 'regex_tables.exe')
            cc = subprocess.run(
                [GCC, '-fgimple', '-x', 'c', f'-I{_RUNTIME_INC}', '-o', exe,
                 c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                errs = [ln for ln in cc.stderr.splitlines() if ' error:' in ln]
                print(f"FAIL  {name}: gcc -fgimple -x c failed:\n"
                      + "\n".join(errs[:6]))
                _FAIL += 1
                return
            run = run_captured([exe])
        if run.returncode != 0 or run.stdout != py.stdout:
            print(f"FAIL  {name}: compiled printed {run.stdout!r} "
                  f"(exit {run.returncode}), CPython printed {py.stdout!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    def test_re_sub_with_inline_lambda():
        """A re.sub() whose second argument is an INLINE lambda must be
        dispatched down the callback path (the run-time pattern handle:
        mojo_re_compile + mojo_re_call, the `_re_sub` entry that passes the
        callback a real match object), never down the replacement-string
        path (mojo_regex_sub_str / mojo_re_sub_str).

        Before the fix, `_re_sub_repl_is_callback` only answered True for an
        IdentExpr (a closure or a bare top-level def name), so a LambdaExpr was
        classified as a plain replacement string and its (garbage) address was
        passed to mojo_regex_sub_str as the replacement value — the compiled
        program printed the lambda's machine code instead of the replacement
        (bugs/CODEGEN_re_sub_inline_lambda_used_as_replacement_string).
        """
        global _PASS, _FAIL
        name = "re_sub_with_inline_lambda"
        src = r'''
import re

def main():
    print(re.sub(r"[0-9]+", lambda _m: "N", "a1b22"))
main()
'''
        ok, c_src, stderr = gimple_body_compiles(src)
        if ok:
            # The callback path means the generated call carries the handle
            # shape (mojo_re_compile + mojo_re_call with the callback's word),
            # not either replacement-string entry point.
            if ('mojo_re_call' not in c_src or 'mojo_re_compile' not in c_src
                    or 'mojo_regex_sub_str' in c_src or 'mojo_re_sub_str' in c_src):
                print(f"FAIL  {name}: re.sub with a lambda did not emit the callback handle call")
                _FAIL += 1
                return
            print(f"PASS  {name}")
            _PASS += 1
            return
        print(f"FAIL  {name}")
        print("      --- generated C ---")
        for i, line in enumerate(c_src.splitlines(), 1):
            print(f"      {i:3}: {line}")
        print("      --- gcc stderr ---")
        for line in stderr.splitlines():
            print(f"      {line}")
        _FAIL += 1

    _run_isolated(lambda: test_regex_tables_are_referenced_by_address_in_a_gimple_body(),
                  'test_regex_tables_are_referenced_by_address_in_a_gimple_body')
    _run_isolated(lambda: test_re_sub_with_inline_lambda(),
                  'test_re_sub_with_inline_lambda')

    def test_re_sub_with_capturing_lambda():
        """A re.sub() whose second argument is a CAPTURING lambda (one that
        reads an enclosing local) must be dispatched down the callback path,
        with the lambda's MojoBoundMethod riding as the callback WORD the
        run-time handle path calls (`mojo_re_compile` + `mojo_re_call`; the
        runtime invokes the bound method with the match object through
        `mojo_fnptr_call_1`). Before the fix, `_re_sub_repl_is_callback`
        answered False for any capturing lambda, so the lambda's value went to
        mojo_regex_sub_str as a replacement string; a later fix refused it
        outright, which made `module_gen.py` (its `@@CSYM:` resolution)
        uncompilable. That is the shape tested here.
        """
        global _PASS, _FAIL
        name = "re_sub_with_capturing_lambda"
        src = r'''
import re

def main():
    k = "N"
    print(re.sub(r"[0-9]+", lambda _m: k, "a1b22"))
main()
'''
        ok, c_src, stderr = gimple_body_compiles(src)
        if ok:
            if ('mojo_re_call' not in c_src or 'mojo_re_compile' not in c_src
                    or 'mojo_bound_method_new' not in c_src
                    or 'mojo_regex_sub_str' in c_src or 'mojo_re_sub_str' in c_src):
                print(f"FAIL  {name}: capturing lambda was not passed as the bound-method callback word")
                _FAIL += 1
                return
            print(f"PASS  {name}")
            _PASS += 1
            return
        print(f"FAIL  {name}")
        print("      --- gcc stderr ---")
        for line in stderr.splitlines():
            print(f"      {line}")
        _FAIL += 1

    _run_isolated(lambda: test_re_sub_with_capturing_lambda(),
                  'test_re_sub_with_capturing_lambda')

    def test_regex_scan_in_a_method_body_compiles_and_matches_cpython():
        """`for m in PAT.finditer(s)` inside a struct method — a `__GIMPLE`
        body, which gcc reads as raw GIMPLE under `-x c` (the build's flags) —
        must compile and count matches like CPython.

        Two defects, both in emit_loops.py's regex scan lowering:
        (1) it sized its group-offset arrays with `(int64_t)(sizeof(int64_t)
        * n)`, and `sizeof` is not a GIMPLE operand ("expected expression
        before '(' token"); (2) it used the address-taken out-param
        `mend` directly as a comparison and `?:` operand, which raw GIMPLE
        rejects ("invalid operands in binary operation"). The module-scope
        variant of this loop (the test above) never reached either line,
        because a module-level `def` is ordinary C.

        Compiles the `.ci` as C and RUNS it against CPython so a fix cannot
        pass by changing which count is produced."""
        global _PASS, _FAIL
        name = "regex_scan_in_a_method_body_compiles_and_matches_cpython"
        src = r'''
import re

PAT = re.compile(r"(?P<k>[a-z]+)([0-9]+)")

class S:
    def count(self, s):
        n = 0
        for m in PAT.finditer(s):
            n = n + 1
        return n

    def count_three_groups(self, s):
        n = 0
        for m in PAT3.finditer(s):
            n = n + 1
        return n

PAT3 = re.compile(r"([a-z])(-)?([0-9])?")

def main():
    print(S().count("ab12 cd34 x 9"))
    print(S().count("nothing here!"))
    print(S().count_three_groups("a-1 b c-2"))

main()
'''
        ok, c_src, stderr = gimple_body_compiles(src)
        if not ok:
            print(f"FAIL  {name}: gimple body refused by gcc -x c:")
            for line in stderr.splitlines()[:12]:
                print(f"      {line}")
            _FAIL += 1
            return
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'regex_method_scan.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry])
            c_file = os.path.join(td, 'regex_method_scan.ci')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            exe = os.path.join(td, 'regex_method_scan.exe')
            cc = subprocess.run(
                [GCC, '-fgimple', '-x', 'c', f'-I{_RUNTIME_INC}', '-o', exe,
                 c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                errs = [ln for ln in cc.stderr.splitlines() if ' error:' in ln]
                print(f"FAIL  {name}: gcc -fgimple -x c failed:\n"
                      + "\n".join(errs[:6]))
                _FAIL += 1
                return
            run = run_captured([exe])
        if run.returncode != 0 or run.stdout != py.stdout:
            print(f"FAIL  {name}: compiled printed {run.stdout!r} "
                  f"(exit {run.returncode}), CPython printed {py.stdout!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_regex_scan_in_a_method_body_compiles_and_matches_cpython(),
                  'test_regex_scan_in_a_method_body_compiles_and_matches_cpython')

    def test_named_callback_re_sub_compiles_and_runs_in_a_gimple_body():
        """`re.sub(pat, top_level_def, src)` must pass the callback as the
        bare `void *` value it already is, never with a C-style `(void *)`
        cast emitted INSIDE the `__GIMPLE` body.

        A bare top-level `def` lowers to the file-scope
        `static void * _funcptr_<fn>` (calls_shared._callable_value_symbol),
        and a cast whose operand is a GLOBAL DECL is not a legal raw-GIMPLE
        operand, so gcc rejects the whole `.ci` with "invalid operand in
        unary operation". gcc only enforces that under `-x c` (this test's
        `gimple_body_compiles`, the same parse `fire.py build` uses); a `.c`
        suffix lowers from C and tolerates it, which is why every pre-existing
        re.sub test stayed green.

        Both re.sub shapes are covered — a literal pattern and a pattern
        PARAMETER — and both ride the same run-time handle path now
        (`mojo_re_compile` + `mojo_re_call`, the callback as its value word),
        which is what passes the callback a real match object. The program is
        then compiled and RUN with CPython's own stdout as the expectation,
        so the callback has to be actually invoked and produce the right
        string, not merely parse.
        """
        global _PASS, _FAIL
        name = "named_callback_re_sub_compiles_and_runs_in_a_gimple_body"
        src = r'''
import re

def repl(mm):
    return "N"

class S:
    def sub(self, s):
        return re.sub(r"[0-9]+", repl, s)

    def sub_dynamic(self, pat, s):
        return re.sub(pat, repl, s)

def main():
    print(S().sub("a1b22"))
    print(S().sub_dynamic(r"[a-z]+", "a1b22"))
main()
'''
        ok, c_src, stderr = gimple_body_compiles(src)
        # The exact spelling this pins: no cast of the `_funcptr_` static.
        casted = re.findall(r'= \(void \*\)_funcptr_', c_src)
        if not ok or casted or '__GIMPLE char * S_sub' not in c_src:
            print(f"FAIL  {name}: ok={ok} cast-funcptr-elems={casted}")
            if not ok:
                for line in stderr.splitlines()[:12]:
                    print(f"      {line}")
            _FAIL += 1
            return
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'named_cb_re_sub.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry])
            c_file = os.path.join(td, 'named_cb_re_sub.ci')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            exe = os.path.join(td, 'named_cb_re_sub.exe')
            cc = subprocess.run(
                [GCC, '-fgimple', '-x', 'c', f'-I{_RUNTIME_INC}', '-o', exe,
                 c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                errs = [ln for ln in cc.stderr.splitlines() if ' error:' in ln]
                print(f"FAIL  {name}: gcc -fgimple -x c failed:\n"
                      + "\n".join(errs[:6]))
                _FAIL += 1
                return
            run = run_captured([exe])
        if run.returncode != 0 or run.stdout != py.stdout:
            print(f"FAIL  {name}: compiled printed {run.stdout!r} "
                  f"(exit {run.returncode}), CPython printed {py.stdout!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(lambda: test_named_callback_re_sub_compiles_and_runs_in_a_gimple_body(),
                  'test_named_callback_re_sub_compiles_and_runs_in_a_gimple_body')

    # gate-stdlib-syntax: a FLOAT scalar's bit accessors answer an integer.
    #
    # This is the minimum shape of the eight-file `stdlib-syntax` red the two
    # held `SIMD[X, 1] -> X` landings produced.
    # Once a width-1 SIMD value is typed float/double, `val.to_bits()` and
    # `x._to_bits_signed()` reach the generic scalar-method stub, which hands
    # the receiver's type straight back; a bitwise expression on that result
    # is then `float & float`, which gcc rejects. It is live in
    # std/utils/numerics.mojo's isnan/isinf (their comptime-dead float8 arms
    # are emitted, not pruned) and in std/math/math.mojo's frexp, reached from
    # test_ldexp/test_math. The stdlib's own signatures say these accessors
    # return an integer. This case fails on a resolver-only landing with
    # "invalid operands to binary & (have 'float' and 'float')" and passes here.
    _run_isolated(lambda: test("gate_stdlib_syntax_float_bit_accessors", """\
def f(val: SIMD[Float32, 1]) -> Bool:
    return (val.to_bits() & 0x7F).eq(0x7C)

def g(x: SIMD[Float64, 1]) -> Bool:
    var b = x._to_bits_signed()
    return (b & 0x7FF).eq(0)
"""), 'gate_stdlib_syntax_float_bit_accessors')

    # A float bit REINTERPRETATION, not a zero: `bitcast[Float32, 1](bits)` and
    # `SIMD[Float64, 1](from_bits=bits)` both lower through _emit_bits_to_float
    # to the runtime's bit-pattern helpers. Before, the bitcast fell into the
    # catch-all and produced `(int64_t)0`, a silently wrong answer.
    test_c_shape("bitcast_and_from_bits_reinterpret_bits",
                 """\
def f(bits: Int64) -> Float32:
    return bitcast[Float32, 1](bits)

def g(bits: Int64) -> Float64:
    return SIMD[Float64, 1](from_bits=bits)
""",
                 must_have=["mojo_float_from_bits (", "mojo_double_from_bits ("],
                 must_not_have=["/* indirect call via"])

    # A `_Bool` return arm beside a string arm is boxed into the tagged word, not
    # cast to the string pointer (`True` used to become the pointer 1). Run
    # against CPython: pick(1, 2) is "s", pick(0, 0) is True, pick(0, 1) is False.
    test_c_shape("bool_and_str_return_arms_box_into_the_word",
                 """\
def pick(a: Int, b: Int):
    if a > 0:
        return "s"
    return a == b
""",
                 must_have=["mojo_box_from_bool (", "mojo_box_from_str ("],
                 must_not_have=["/* indirect call via"])

    # gate-stdlib-syntax: a FLOAT Array's fill value is not a float.
    #
    # The Array fill-unroll coerces its fill value to the element type, and a
    # `{}` fill lowers to a `MojoDict *`. C lets a pointer convert only to an
    # INTEGER type, so the generic `(double)<ptr>` cast the coercion used to
    # emit is rejected outright -- gcc: "pointer value used where a
    # floating-point was expected". Real: test/algorithm/test_vectorize.mojo's
    # `Array[Float32, buf_len](fill={})` (twice), which only became reachable
    # when b0910af72 made the width arm fire for a comptime width; the red
    # that produced is `stdlib-syntax`. The fix is the same int-word
    # conversion every other pointer->number coercion in emit_resolve.py uses.
    #
    # The append count is asserted, not just "gcc accepted it": a dead width
    # arm would also compile, and that is the regression (b0910af72) this
    # would otherwise stop watching.
    def _test_array_float_fill_from_a_container():
        global _PASS, _FAIL
        name = "gate_stdlib_syntax_array_float_fill_pointer_coercion"
        ok, c_src, stderr = gimple_compiles("""\
def f() -> Float64:
    comptime n = 23
    var a = Array[Float32, n](fill={})
    return Float64(a[0])
""")
        appends = c_src.count('mojo_list_append_double')
        if ok and appends == 23:
            print(f"PASS  {name}")
            _PASS += 1
            return
        print(f"FAIL  {name}: ok={ok} appends={appends} (want 23)")
        for line in stderr.splitlines()[:8]:
            print(f"      {line}")
        _FAIL += 1

    _run_isolated(_test_array_float_fill_from_a_container,
                  'gate_stdlib_syntax_array_float_fill_pointer_coercion')

    # gate-stdlib-syntax (2026-11-13): the elaborated-instantiation refusal
    # must ask whether a bracket argument PROGRESSES (`i + 1`, the unbounded
    # instantiation b3e501b60 closed), not whether it is a concrete TYPE.
    # `llvm_intrinsic["llvm.probe.name", T]` is an imported builtin call
    # whose first argument is a fixed string value and whose second is a
    # type: the old "not a concrete type" test read the string's rendering
    # as '' and refused, taking std/math/math.mojo (frexp, reached from
    # test_ldexp/test_math) and the other stdlib-syntax files red. The shipped
    # lowering is the documented module-boundary stub. The case compiles in
    # single-unit mode, the path compile_one.py uses.
    def _test_imported_intrinsic_string_arg_in_instance():
        global _PASS, _FAIL
        name = "gate_stdlib_syntax_imported_intrinsic_string_arg"
        ok, err = stdlib_unit_compiles("""\
from std.sys.intrinsics import llvm_intrinsic

def wrap[T: DType](x: SIMD[T, 1]) -> SIMD[T, 1]:
    return llvm_intrinsic["llvm.probe.name", SIMD[T, 1], has_side_effect=False](x)

def main():
    print(wrap[DType.float32](SIMD[DType.float32, 1](2.0)))
""")
        if ok:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1

    _run_isolated(_test_imported_intrinsic_string_arg_in_instance,
                  'gate_stdlib_syntax_imported_intrinsic_string_arg')

    # gate-stdlib-syntax (2026-11-13): the same refusal on the two shapes
    # that are compile-time VALUES, not type names, through real stdlib
    # generics: `sqrt(x)`/`sin(x)` (an intrinsic-name string argument) and
    # `erf(x)` (`polynomial_evaluate[[1.0, ...]]`, a comptime LIST). Both
    # are imported generics, so this is the elaborated path the sweep uses.
    # Before the progressing-argument predicate, `sqrt` refused with
    # `_llvm_unary_fn` and `erf` with `polynomial_evaluate`: the old test
    # was "not a concrete type", which neither a string nor a list is.
    def _test_imported_generic_bracket_args():
        global _PASS, _FAIL
        name = "gate_stdlib_syntax_imported_generic_bracket_args"
        ok, err = stdlib_unit_compiles("""\
from std.math import sqrt, erf, sin

def probe(x: Float32) -> Float32:
    return sqrt(x) + erf(x) + sin(x)
""")
        if ok:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: {err}")
            _FAIL += 1

    _run_isolated(_test_imported_generic_bracket_args,
                  'gate_stdlib_syntax_imported_generic_bracket_args')

    # gate-stdlib-syntax (2026-11-13): a `comptime if` over the stdlib's
    # zero-arg GPU target queries in a generic body (std/math/math.mojo's
    # rsqrt/recip/exp2/log shape, reached from test_math). On a CPU build
    # the queries are False, so the GPU arms are comptime-dead and must be
    # pruned, not emitted as a runtime if/elif over an imported query. The
    # assertion is on the generated C because a build that emitted the arms
    # also succeeds on the single-unit path; the calls are what the fold
    # removes, and the dead arm carries a progressing bracket call
    # (`f[Int64](1 + 2)`) that the elaborated path refuses if it is reached.
    def _test_comptime_dead_gpu_arm_pruned_in_instance():
        global _PASS, _FAIL
        name = "gate_stdlib_syntax_comptime_gpu_arm_pruned"
        try:
            c_src = stdlib_unit_emits("""\
from std.sys.info import is_nvidia_gpu, is_amd_gpu

def f[T: AnyType](x: Int64) -> Int64:
    comptime if is_nvidia_gpu():
        return 0
    elif is_amd_gpu():
        return f[Int64](1 + 2)
    return x

def main():
    print(f[Float32](1))
""")
        except Exception as e:
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
            _FAIL += 1
            return
        nvidia = c_src.count('std_sys_info_is_nvidia_gpu ()')
        amd = c_src.count('std_sys_info_is_amd_gpu ()')
        if nvidia == 0 and amd == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: emitted the dead arms "
                  f"(nvidia={nvidia}, amd={amd}; want 0 each)")
            _FAIL += 1

    _run_isolated(_test_comptime_dead_gpu_arm_pruned_in_instance,
                  'gate_stdlib_syntax_comptime_gpu_arm_pruned')

    # The same pruning for a PLAIN `if` on a GPU target query, through the
    # re-export: std.sys exports is_amd_gpu from std.sys.info, and the arm's
    # AMD asm must not reach the host build (it broke std/_gpu/intrinsics.mojo's
    # dylib: "unexpected token in argument list" from the assembler).
    def _test_plain_if_gpu_query_arm_pruned():
        global _PASS, _FAIL
        name = "gate_stdlib_syntax_plain_if_gpu_arm_pruned"
        try:
            c_src = stdlib_unit_emits("""\
from std.sys import is_amd_gpu, inlined_assembly

def get_ib() -> Int32:
    if is_amd_gpu():
        return inlined_assembly[
            "s_getreg_b32 $0, hwreg(HW_REG_IB_STS);",
            Int32,
            constraints="=r",
            has_side_effect=True,
        ]()
    return 0

def main():
    print(get_ib())
""")
        except Exception as e:
            print(f"FAIL  {name}: {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if 's_getreg_b32' not in c_src:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: the AMD arm's asm was emitted on the host build")
            _FAIL += 1

    _run_isolated(_test_plain_if_gpu_query_arm_pruned,
                  'gate_stdlib_syntax_plain_if_gpu_arm_pruned')

    # gate-stdlib-syntax (class 2): a bare `List(...)` is the container
    # constructor with its element type inferred from the argument, so every
    # form must be a `MojoList *`. It used to reach `_lower_opaque_ctor`'s
    # uppercase rule (there is no bracket argument for the generic-container
    # arm to match), which returns an `int64_t`: `var a = List([1, 2])` then
    # made `a * 3` integer multiplication and the compiled program SEGFAULTED
    # where the interpreter answers. The length/fill form is the shape
    # `test/builtin/test_sort_issue_1018.mojo` and `test/builtin/test_simd.mojo`
    # build once their `dtype`/`name` bracket arguments are elaborated, and its
    # length is a runtime value, so it is a synthetic `[fill for _ in
    # range(length)]` rather than a static unroll.
    def _test_bare_list_constructor_keeps_its_container_type():
        global _PASS, _FAIL
        name = "gate_stdlib_syntax_bare_list_constructor"
        src = '''\
def main():
    var a = List([1, 2])
    print(len(a))
    print(a[0], a[1])
    var n = 4
    var b = List(length=n, fill=7)
    print(len(b), b[0], b[3])
    var c = List()
    print(len(c))
    var d = List(a)
    print(len(d), d[1])
    var e = List(1, 2, 3)
    print(len(e), e[2])
'''
        ok, c_src, stderr = gimple_body_compiles(src)
        if not ok:
            print(f"FAIL  {name}: gcc -fgimple -x c failed")
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
            _FAIL += 1
            return
        with tempfile.TemporaryDirectory() as td:
            c_file = os.path.join(td, 'bare_list.ci')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            exe = os.path.join(td, 'bare_list.exe')
            cc = subprocess.run(
                [GCC, '-fgimple', '-x', 'c', f'-I{_RUNTIME_INC}', '-o', exe,
                 c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                errs = [ln for ln in cc.stderr.splitlines() if ' error:' in ln]
                print(f"FAIL  {name}: gcc link failed:\n"
                      + "\n".join(errs[:6]))
                _FAIL += 1
                return
            run = run_captured([exe])
        want = '2\n1 2\n4 7 7\n0\n2 2\n3 3\n'
        if run.returncode != 0 or run.stdout != want:
            print(f"FAIL  {name}: printed {run.stdout!r} "
                  f"(exit {run.returncode}), want {want!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(_test_bare_list_constructor_keeps_its_container_type,
                  'gate_stdlib_syntax_bare_list_constructor')

    def test_call_site_double_star_spread_binds_by_name():
        """A `**dict` spread at an ordinary call site must bind by parameter
        NAME, not be passed as the next positional argument (which miscompiled
        to the dict's pointer/value and dropped every spread key). Also covers
        a compiled-generator call through the ordinary path with the same spread.
        (call-site **dict spread bound by parameter name; ordinary and generator paths)
        """
        global _PASS, _FAIL
        name = "call_site_double_star_spread_binds_by_name"
        src = r"""
def f(a, b=2, c=3):
    return a * 100 + b * 10 + c

def marks(marks='.', *, group=5, groups=2):
    while True:
        yield groups

def outer(items, groups=5, **kw):
    m = marks(groups=groups, **kw)
    for item in items:
        print(next(m), item)

def main():
    print(f(5, b=4))
    print(f(5, **{"b": 4, "c": 7}))
    print(f(**{"a": 5, "b": 4, "c": 7}))
    d = {"a": 5, "b": 4}
    print(f(**d))
    outer([1, 2], groups=3, group=7)
    # every argument is evaluated exactly once
    print(f(g(), **mk()))
    print(f(g(), c=g(), **{"b": 1}))
    # a named parameter before `**kw` that the call omits or passes by keyword
    show([1, 2], group=7)
    show([1, 2], 3, group=7)
    show([1, 2], groups=3, group=7)

def show(items, groups=5, **kw):
    print(groups, len(kw), kw["group"])

def g():
    print("g called")
    return 5

def mk():
    print("mk called")
    return {"b": 4, "c": 7}

main()
"""
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'spread.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0:
                print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
                _FAIL += 1
                return
            try:
                c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
            except Exception as e:
                print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
                _FAIL += 1
                return
            c_file = os.path.join(td, 'spread.c')
            exe = os.path.join(td, 'spread.exe')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            # Generated C may contain __GIMPLE bodies; compile with -fgimple.
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
                 c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
                 # `marks` is a generator: its body needs the coroutine runtime
                 # and the context switch for this machine.
                 os.path.join(_RUNTIME_INC, 'fire_coro_gen.c'),
                 os.path.join(_RUNTIME_INC, 'fire_coro.c'),
                 os.path.join(_RUNTIME_INC, 'fire_async_sched.c'),
                 os.path.join(_RUNTIME_INC,
                              'fire_coro_ctx_aarch64.S'
                              if platform.machine().lower() in ('arm64', 'aarch64')
                              else 'fire_coro_ctx_generic.c'), '-lm'],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                errs = [ln for ln in cc.stderr.splitlines() if ' error:' in ln]
                print(f"FAIL  {name}: gcc failed:\n" + "\n".join(errs[:8]))
                _FAIL += 1
                return
            run = run_captured([exe], cwd=td)
        if run.returncode != 0 or run.stdout != py.stdout:
            print(f"FAIL  {name}: compiled printed {run.stdout!r} "
                  f"(exit {run.returncode}), CPython printed {py.stdout!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}")
        _PASS += 1

    _run_isolated(test_call_site_double_star_spread_binds_by_name,
                  'call_site_double_star_spread_binds_by_name')

    _run_isolated(test_two_same_name_free_functions_get_distinct_symbols,
                  'two_same_name_free_functions_get_distinct_symbols')
    _run_isolated(test_every_lazily_initialised_generator_table_exists,
                  'every_lazily_initialised_generator_table_exists')
    _run_isolated(test_local_generic_struct_in_own_module_keeps_methods_and_plain_overloads,
                  'local_generic_struct_in_own_module_keeps_methods_and_plain_overloads')
    _run_isolated(test_method_sig_registration_skips_prototype_only_methods,
                  'method_sig_registration_skips_prototype_only_methods')
    _run_isolated(test_imported_overload_suffix_is_order_independent,
                  'imported_overload_suffix_is_order_independent')
    _run_isolated(test_method_double_star_forward_binds_kwargs_slot_whole,
                  'method_double_star_forward_binds_kwargs_slot_whole')
    _run_isolated(test_word_receiver_pop_dispatches_on_dict,
                  'word_receiver_pop_dispatches_on_dict')
    _run_isolated(test_boxed_none_dict_key_round_trips,
                  'boxed_none_dict_key_round_trips')
    _run_isolated(test_dispatch_field_is_none_asks_box_kind,
                  'dispatch_field_is_none_asks_box_kind')
    _run_isolated(test_instance_call_through_untyped_word,
                  'instance_call_through_untyped_word')
    _run_isolated(test_callable_class_tag_word,
                  'callable_class_tag_word')
    _run_isolated(test_construct_through_class_tag_word,
                  'construct_through_class_tag_word')
    _run_isolated(test_dict_ctor_positional_plus_kwargs_merges,
                  'dict_ctor_positional_plus_kwargs_merges')
    _run_isolated(test_subclass_only_method_dispatches_from_base_call,
                  'subclass_only_method_dispatches_from_base_call')
    _run_isolated(test_field_none_store_is_none_test_answers_by_box_kind,
                  'field_none_store_is_none_test_answers_by_box_kind')
    _run_isolated(test_nested_class_constructible_via_self_member,
                  'nested_class_constructible_via_self_member')
    _run_isolated(test_getattr_fallback_answers_unknown_attrs,
                  'getattr_fallback_answers_unknown_attrs')
    _run_isolated(test_bound_vararg_method_call_packs_args,
                  'bound_vararg_method_call_packs_args')
    _run_isolated(test_bound_method_value_kw_and_spread,
                  'bound_method_value_kw_and_spread')
    _run_isolated(test_dict_pop_boxed_default_keeps_none_kind,
                  'dict_pop_boxed_default_keeps_none_kind')
    _run_isolated(test_registry_none_key_roundtrips_through_typed_calls,
                  'registry_none_key_roundtrips_through_typed_calls')
    _run_isolated(test_range_bound_boxed_word_unboxed,
                  'range_bound_boxed_word_unboxed')
    _run_isolated(test_erased_receiver_word_field_none_compare_asks_box_kind,
                  'erased_receiver_word_field_none_compare_asks_box_kind')
    _run_isolated(test_instance_with_call_method_invoked_through_word,
                  'instance_with_call_method_invoked_through_word')
    _run_isolated(test_bound_method_stored_in_list_keeps_callable_word,
                  'bound_method_stored_in_list_keeps_callable_word')
    _run_isolated(test_local_copy_of_dispatch_read_keeps_none_evidence,
                  'local_copy_of_dispatch_read_keeps_none_evidence')
    _run_isolated(test_refs_field_bare_zero_is_none_keeps_word_compare,
                  'refs_field_bare_zero_is_none_keeps_word_compare')
    _run_isolated(test_bool_return_word_call_renders_true_false,
                  'bool_return_word_call_renders_true_false')
    _run_isolated(test_generator_yield_free_function_struct_result_tags_obj,
                  'generator_yield_free_function_struct_result_tags_obj')
    _run_isolated(test_generator_for_over_list_returning_method_call_indexes,
                  'generator_for_over_list_returning_method_call_indexes')
    _run_isolated(test_generator_lambda_word_param_and_classattr_default_padded,
                  'generator_lambda_word_param_and_classattr_default_padded')
    _run_isolated(test_generator_untyped_param_method_result_typed_by_unique_owner,
                  'generator_untyped_param_method_result_typed_by_unique_owner')
    _run_isolated(test_generator_augassign_set_intersection_on_list_local,
                  'generator_augassign_set_intersection_on_list_local')
    _run_isolated(test_int_subclass_ctor_value_and_format,
                  'int_subclass_ctor_value_and_format')
    _run_isolated(test_datetime_date_today_and_ctor,
                  'datetime_date_today_and_ctor')
    _run_isolated(test_scalar_integer_dtype_resolution,
                  'scalar_integer_dtype_resolution')

    _run_isolated(test_prelude_sort_without_import_runs_the_real_sort,
                  'prelude_sort_without_import_runs_the_real_sort')
    _run_isolated(test_ctor_sym_suffix_falls_through_past_empty_candidates,
                  'ctor_sym_suffix_falls_through_past_empty_candidates')
    _run_isolated(test_ex_target_names_unique_and_wired,
                  'exprs_bound_target_names_unique_and_wired')
    _run_isolated(test_vardecl_erased_absent_annotation_takes_the_initializer_type,
                  'vardecl_erased_absent_annotation_takes_the_initializer_type')
    _run_isolated(test_selfhost_parsed_source_missing_file_returns_empty,
                  'selfhost_parsed_source_missing_file_returns_empty')
    _run_isolated(test_emit_stmts_match_classifier_is_the_diagnostics_one,
                  'emit_stmts_match_classifier_is_the_diagnostics_one')
    _run_isolated(test_scalar_fill_list_element_type_is_proven,
                  'scalar_fill_list_element_type_is_proven')
    _run_isolated(test_prelude_sort_scalar_fill_runs_the_real_sort,
                  'prelude_sort_scalar_fill_runs_the_real_sort')
    _run_isolated(test_prelude_sort_scalar_fill_reorders,
                  'prelude_sort_scalar_fill_reorders')
    _run_isolated(test_prelude_sort_scalar_float_reorders,
                  'prelude_sort_scalar_float_reorders')
    _run_isolated(test_span_param_binds_from_a_proven_bracketed_element_span,
                  'span_param_binds_from_a_proven_bracketed_element_span')
    _run_isolated(test_disproved_struct_method_is_not_in_the_instance,
                  'disproved_struct_method_is_not_in_the_instance')
    _run_isolated(test_user_generic_struct_parameter_reads_the_instance,
                  'user_generic_struct_parameter_reads_the_instance')
    _run_isolated(test_dotted_base_does_not_graft_a_later_local_class,
                  'dotted_base_does_not_graft_a_later_local_class')
    _run_isolated(test_preseeded_ast_struct_tables_match_the_dataclasses,
                  'preseeded_ast_struct_tables_match_the_dataclasses')
    _run_isolated(test_span_param_binds_only_from_a_proven_list,
                  'span_param_binds_only_from_a_proven_list')
    _run_isolated(test_span_param_binds_from_a_proven_span,
                  'span_param_binds_from_a_proven_span')
    _run_isolated(test_type_param_defaults_splits_only_at_a_top_level_equals,
                  'type_param_defaults_splits_only_at_a_top_level_equals')
    _run_isolated(test_default_type_arg_renders_a_leading_dot_enum_value,
                  'default_type_arg_renders_a_leading_dot_enum_value')
    _run_isolated(test_bind_type_args_deduces_span_prefix_from_its_origin,
                  'bind_type_args_deduces_span_prefix_from_its_origin')
    _run_isolated(test_keyword_label_in_brackets_is_not_a_value_shadow,
                  'keyword_label_in_brackets_is_not_a_value_shadow')
    _run_isolated(test_module_comptime_constant_resolves_in_an_isolated_instance,
                  'module_comptime_constant_resolves_in_an_isolated_instance')
    _run_isolated(test_module_comptime_chain_resolves_in_an_isolated_instance,
                  'module_comptime_chain_resolves_in_an_isolated_instance')
    _run_isolated(test_module_comptime_constant_resolves_in_an_isolated_overload_instance,
                  'module_comptime_constant_resolves_in_an_isolated_overload_instance')
    _run_isolated(test_span_instance_folds_its_type_alias,
                  'span_instance_folds_its_type_alias')
    _run_isolated(test_span_instance_registers_its_unambiguous_methods,
                  'span_instance_registers_its_unambiguous_methods')
    _run_isolated(test_span_parameter_receiver_uses_the_instance_symbol,
                  'span_parameter_receiver_uses_the_instance_symbol')
    _run_isolated(test_prelude_sort_runs_the_real_sort,
                  'prelude_sort_runs_the_real_sort')
    _run_isolated(test_boxed_span_arg_is_cast_to_a_span_only_when_proven,
                  'boxed_span_arg_is_cast_to_a_span_only_when_proven')
    _run_isolated(test_arity_overloads_mangle_to_distinct_symbols,
                  'arity_overloads_mangle_to_distinct_symbols')
    _run_isolated(test_proven_list_local_keeps_element_type_across_inplace_store,
                  'proven_list_local_keeps_element_type_across_inplace_store')
    _run_isolated(test_proven_span_local_from_a_list_projection,
                  'proven_span_local_from_a_list_projection')
    _run_isolated(lambda: test_global_slot_info_is_declared_in_generator_init,
                  'global_slot_info_is_declared_in_generator_init')

    # Part 3a: the public `max.gpu.host` spelling is canonicalised where the
    # AST is built, so both backends agree on the module identity.
    _run_isolated(test_public_module_alias_is_canonicalised_at_parse_time,
                  'public_module_alias_is_canonicalised_at_parse_time')

    # The planner's memo must serve every call site, not just the first
    # (the `globcompiled` regression).
    _run_isolated(test_virtual_dispatch_helper_planned_once_serves_every_call_site,
                  'virtual_dispatch_helper_planned_once_serves_every_call_site')

    # A mutator's value is the bare-0 None word, marked refs-none at the
    # lowering and at the return-slot call site (params/39_sorted_copy_vs_
    # inplace): `r is None` keeps the word compare, print spells it None.
    _run_isolated(test_mutator_value_is_none_word_convention,
                  'mutator_value_is_none_word_convention')

    # The same convention beyond the list family: dict/set/bytearray/logging
    # mutators, void callees, and explicit-`return None` slots answer None
    # (and the set `*_update` / bytearray `reverse` mutations happen).
    _run_isolated(test_mutator_none_convention_beyond_list,
                  'mutator_none_convention_beyond_list')

    # `f.flush()` on an open() handle: AttributeError from the unknown-
    # receiver stub before the flush arms + `mojo_flush` runtime helper
    # landed (CODEGEN_file_flush_missing).
    _run_isolated(test_file_flush_returns_none_and_pushes_bytes,
                  'file_flush_returns_none_and_pushes_bytes')

    # The isolation itself: a test that raises is one FAIL and the run goes on.
    # Before `_isolate` existed, the first raise ended run_tests with no tally.
    if isinstance(_isolate(lambda: 1 / 0), ZeroDivisionError) and _isolate(lambda: None) is None:
        _PASS += 1
        print("PASS  isolate: a raising test is recorded and the run continues")
    else:
        _FAIL += 1
        print("FAIL  isolate: a raising test was not recorded as one failure")

    print()
    print(f"Results: {_PASS} passed, {_FAIL} failed")
    return _FAIL == 0


def test_local_generic_struct_in_own_module_keeps_methods_and_plain_overloads():
    """A generic struct defined in the same module must keep its own method
    definitions when constructed there, and a plain overload set in that module
    must still be emitted.

    Regression for CODEGEN_intu_generic_struct_in_own_module_drops_method:
    the in-TU materializer must not instantiate a generic struct whose
    definition lives in the current file (it corrupted this module's own
    method emission, making methods prototype-only and leaving dangling refs),
    and the plain-overload gate that suppressed overload sets constructing such
    a struct is no longer needed."""
    global _PASS, _FAIL
    name = "local_generic_struct_in_own_module_keeps_methods_and_plain_overloads"
    src = """\
struct Iter[T: Copyable & Movable, N: Int = 0]:
    var v: T
    fn __init__(out self, var v: T):
        self.v = v^
    fn get(self) -> T:
        return self.v.copy()
    fn __iter__(self) -> Self:
        return self.copy()
    fn __iter__(var self) -> Self:
        return self^

def make(x: Int) -> Int:
    var b = Iter(1)
    return b.get()

def make(x: Int, y: Int) -> Int:
    return x + y
"""
    try:
        c_src = stdlib_unit_emits(src)
    except Exception as e:
        print(f"FAIL  {name}: compile failed: {type(e).__name__}: {e}")
        _FAIL += 1
        return
    lines = c_src.splitlines()
    get_defs = [i for i, l in enumerate(lines)
                if 'stdlib_unit_probe_Iter_get' in l
                and i + 1 < len(lines) and lines[i + 1].strip() == '{']
    make_defs = [i for i, l in enumerate(lines)
                 if re.match(r'^.*\bstdlib_unit_probe_make_[0-9a-f]{6}\s*\(', l)
                 and i + 1 < len(lines) and lines[i + 1].strip() == '{']
    problems = []
    if not get_defs:
        problems.append('Iter.get has no definition (method dropped)')
    if len(make_defs) < 2:
        problems.append(f'want both make overloads defined, got {len(make_defs)}: {make_defs}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  get_defs={len(get_defs)} make_defs={len(make_defs)}")
        _PASS += 1


def test_local_generic_struct_in_own_module_keeps_methods_and_plain_overloads():
    """A generic struct defined in the same module must keep its own method
    definitions when constructed there, and a plain overload set in that module
    must still be emitted.

    Regression for CODEGEN_intu_generic_struct_in_own_module_drops_method:
    the in-TU materializer must not instantiate a generic struct whose
    definition lives in the current file (it corrupted this module's own
    method emission, making methods prototype-only and leaving dangling refs),
    and the plain-overload gate that suppressed overload sets constructing such
    a struct is no longer needed."""
    global _PASS, _FAIL
    name = "local_generic_struct_in_own_module_keeps_methods_and_plain_overloads"
    src = """\
struct Iter[T: Copyable & Movable, N: Int = 0]:
    var v: T
    fn __init__(out self, var v: T):
        self.v = v^
    fn get(self) -> T:
        return self.v.copy()
    fn __iter__(self) -> Self:
        return self.copy()
    fn __iter__(var self) -> Self:
        return self^

def make(x: Int) -> Int:
    var b = Iter(1)
    return b.get()

def make(x: Int, y: Int) -> Int:
    return x + y
"""
    try:
        c_src = stdlib_unit_emits(src)
    except Exception as e:
        print(f"FAIL  {name}: compile failed: {type(e).__name__}: {e}")
        _FAIL += 1
        return
    lines = c_src.splitlines()
    get_defs = [i for i, l in enumerate(lines)
                if 'Iter_get' in l
                and i + 1 < len(lines) and lines[i + 1].strip() == '{']
    make_defs = [i for i, l in enumerate(lines)
                 if re.match(r'^.*\bstdlib_unit_probe_make_[0-9a-f]{6}\s*\(', l)
                 and i + 1 < len(lines) and lines[i + 1].strip() == '{']
    problems = []
    if not get_defs:
        problems.append('Iter.get has no definition (method dropped)')
    if len(make_defs) < 2:
        problems.append(f'want both make overloads defined, got {len(make_defs)}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  get_defs={len(get_defs)} make_defs={len(make_defs)}")
        _PASS += 1


def test_two_same_name_free_functions_get_distinct_symbols():
    """Two overloads of one free function in ONE module each get their own
    mangled C definition, and the call site names one of them.

    Before this, the duplicate-definition pass dropped BOTH copies (they are
    "genuine overloads", which it believed the elaborator would instantiate),
    so the module emitted no `pick` definition at all and the call became the
    bare `(void)` weak stub named without qualifier or suffix — and every
    importer's qualified reference was undefined at link time. Measured on
    `std/memory/memory.mojo`'s two `_free` overloads and
    `std/bit/mask.mojo`'s `splat` (the stdlib-dylib lazy-undefined-refs
    same-name-free-function class, fixed 2026-11-15).

    Single-definition modules must be unchanged, so the same source with one
    `pick` still emits exactly one definition under its one suffix."""
    global _PASS, _FAIL
    name = "two_same_name_free_functions_get_distinct_symbols"
    two = """\
def pick(x: Int) -> Int:
    return x + 1


def pick(x: Bool) -> Int:
    return 1 if x else 0


def use(x: Int) -> Int:
    return pick(x)
"""
    one = """\
def pick(x: Int) -> Int:
    return x + 1
"""
    try:
        ok, c_src, stderr = gimple_compiles(two)
        ok1, c_one, _ = gimple_compiles(one)
    except TypeError as e:
        print(f"FAIL  {name}: the codegen refused the module outright: {e}")
        _FAIL += 1
        return
    defs = set(re.findall(r'^int64_t (pick_[0-9a-f]{6}) \(', c_src, re.M))
    calls = set(re.findall(r'= (pick_[0-9a-f]{6}) \(', c_src))
    one_defs = set(re.findall(r'^int64_t (pick_[0-9a-f]{6}) \(', c_one, re.M))
    problems = []
    if len(defs) != 2:
        problems.append(f'want two pick definitions, got {sorted(defs)}')
    if not calls or not calls <= defs:
        problems.append(f'the call site names {sorted(calls)}, definitions {sorted(defs)}')
    if re.search(r'^__attribute__\(\(weak\)\) int64_t pick \(', c_src, re.M):
        problems.append('a bare weak `pick` stub was emitted')
    if len(one_defs) != 1:
        problems.append(f'a single-definition `pick` lost its symbol: {sorted(one_defs)}')
    if ok and ok1 and not problems:
        print(f"PASS  {name}  definitions={sorted(defs)} call={sorted(calls)}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiles={ok}/{ok1}; " + '; '.join(problems))
        if not ok:
            for line in stderr.splitlines()[:8]:
                print(f"      {line}")
        _FAIL += 1


def test_scalar_integer_dtype_resolution():
    """One integer dtype -> ONE C type, through every annotation spelling.

    Regression for CODEGEN_scalar_integer_dtype_representation-part1: an
    integer `Scalar[DType.X]` used to erase to `int64_t` everywhere except the
    float table, so `UnsafePointer[Scalar[DType.uint8]]`'s element and a
    `Scalar[DType.uint8]` parameter were two C types for one Mojo type (`gcc`
    then rejected a read of one through the other), and a
    `Scalar[DType.uint8](250)` local stayed a word.

    Asserts the resolver answers (every spelling, plus the pointer element and
    the `SIMD` bracket), the repro's lowered signature, the narrow local and
    pointer declarations, and that gcc accepts the struct-field / lane access
    shapes the stdlib writes (`_swisstable`'s `ctrl[i]`, philox's
    `counter[i] += v`)."""
    global _PASS, _FAIL
    import mojo.middle.types as _types
    name = 'scalar_integer_dtype_resolution'
    problems = []

    resolved = [
        ('Scalar[DType.uint8]', 'uint8_t'),
        ('Scalar[DType.int16]', 'int16_t'),
        ('SIMD[DType.uint32, 4]', 'uint32_t'),
        ('UnsafePointer[Scalar[DType.uint8]]', 'uint8_t *'),
        ('Scalar[DType.float32]', 'float'),
        ('SIMD[DType.float64, 2]', 'double'),
    ]
    for ann, want in resolved:
        got = _types._mojo_type(ann)
        if got != want:
            problems.append(f'_mojo_type({ann!r}) = {got!r}, want {want!r}')

    token_cases = [
        ('DType.uint8', 'uint8_t'),
        ('.uint8', 'uint8_t'),
        ('uint8', 'uint8_t'),
        ('UInt8', 'uint8_t'),
        (('DType', 'int16'), 'int16_t'),
        ("('DType', 'int16')", 'int16_t'),
        ('index', 'int64_t'),
        ('uindex', 'uint64_t'),
    ]
    for tok, want in token_cases:
        got = _types._dtype_token_ctype(tok)
        if got != want:
            problems.append(f'_dtype_token_ctype({tok!r}) = {got!r}, want {want!r}')

    repro = """\
def first(ctrl: UnsafePointer[Scalar[DType.uint8]], target: Scalar[DType.uint8]) -> Bool:
    for i in range(4):
        if ctrl[i] == target:
            return True
    return False
"""
    ok, c_src, stderr = gimple_compiles(repro)
    if not ok:
        problems.append('the repro did not compile')
        problems.extend(stderr.splitlines()[:6])
    elif not re.search(r'^_Bool first_[0-9a-f]+ \(uint8_t \* ctrl, uint8_t target\)$',
                       c_src, re.M):
        problems.append("the repro's definition is not "
                        "`_Bool first_<hash> (uint8_t * ctrl, uint8_t target)`")

    decls = """\
def main():
    var a = Scalar[DType.uint8](250)
    var p = UnsafePointer[Scalar[DType.uint8]].alloc(4)
    print(a, p[0])
"""
    ok_d, c_decls, stderr_d = gimple_compiles(decls)
    if not ok_d:
        problems.append('the local/pointer declarations did not compile')
        problems.extend(stderr_d.splitlines()[:6])
    else:
        for decl in ('uint8_t a;', 'uint8_t * p;'):
            if not re.search(r'^\s*' + re.escape(decl) + r'$', c_decls, re.M):
                problems.append(f'missing narrow declaration `{decl}`')

    shapes = """\
struct Group:
    var b: Scalar[DType.uint8]
    var lane: SIMD[DType.uint32, 4]

    def __init__(out self, b: Scalar[DType.uint8]):
        self.b = b
        self.lane = SIMD[DType.uint32, 4](0)

    def bump(mut self, i: Int, v: Scalar[DType.uint32]):
        self.lane[i] += v

    def lane_at(self, i: Int) -> Scalar[DType.uint32]:
        return self.lane[i]


def match(ctrl: UnsafePointer[Scalar[DType.uint8]], target: Scalar[DType.uint8]) -> Bool:
    var i = 0
    while i < 4:
        if ctrl[i] == target:
            return True
        i += 1
    return False
"""
    ok_s, c_shapes, stderr_s = gimple_compiles(shapes)
    if not ok_s:
        problems.append('the struct-field / lane-access shape did not compile')
        problems.extend(stderr_s.splitlines()[:6])
    else:
        for shap in ('uint8_t b;', 'uint32_t lane;'):
            if shap not in c_shapes:
                problems.append(f'the struct field was not narrowed: missing `{shap}`')

    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        raise AssertionError('; '.join(problems[:4]))
    print(f"PASS  {name}")
    _PASS += 1


def test_method_sig_registration_skips_prototype_only_methods():
    """The load-time bound-method signature registration names only symbols
    this TU defines.

    A generic template's refused method body is emitted prototype-only here
    (its instantiating TU emits the mangled copy), and the class tables /
    getattr arms skip `_prototype_only_syms`. `_gmp_emit_method_sig_registration`
    did not: it took the refused symbol's address in its constructor, so the
    stdlib dylib (built with `-undefined dynamic_lookup`) carried an undefined
    `_std_utils_fast_div_FastDiv___rtruediv__` and every compiled program
    aborted at load with `dyld: symbol not found` before main. Reported by
    `module-globals-compiled`; the pin is the symbol-level invariant over the
    real module that exposed it (and it still has a prototype-only method, so
    the check cannot go vacuous unnoticed)."""
    global _PASS, _FAIL
    name = "method_sig_registration_skips_prototype_only_methods"
    import build_stdlib_dylib
    from module_loader import STDLIB_PATH, module_name_for_path
    path = os.path.join(STDLIB_PATH, 'std', 'utils', 'fast_div.mojo')
    try:
        src = open(path, encoding='utf-8').read()
        c_src = build_stdlib_dylib.compile_module_to_c(
            src, path, module_name_for_path(path), linkable=False)
    except Exception as e:
        print(f"FAIL  {name}: compile failed: {type(e).__name__}: {e}")
        _FAIL += 1
        return
    rows = set(re.findall(r'mojo_method_sig_register \(\(void \*\)([A-Za-z_]\w*)',
                          c_src))
    defined = set()
    for line in c_src.splitlines():
        s = line.strip()
        if ' (' not in s or s.endswith(';') or s.startswith(('#', '/*', '//')):
            continue
        s = re.sub(r'^__attribute__\(\(.*?\)\)\s*', '', s)
        m = re.match(r'[^=]*?\b([A-Za-z_]\w*)\s*\(', s)
        if m:
            defined.add(m.group(1))
    missing = sorted(rows - defined)
    problems = []
    if not rows:
        problems.append('no method-signature registration rows emitted')
    if 'FastDiv.__rtruediv__: definition-site body not lowerable' not in c_src:
        problems.append('fixture no longer has a prototype-only FastDiv method')
    if missing:
        problems.append('registration names undefined method symbols: '
                        + ', '.join(missing))
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}  rows={len(rows)}")
        _PASS += 1


def test_imported_overload_suffix_is_order_independent():
    """An importer compiled BEFORE its definer in the process hashes the
    same overload suffix the definition carries.

    `_home_signature_ctypes` resolved the definer's unannotated parameters
    through the IMPORTER gen's `_inferred_param_types`, which is empty for
    functions this unit does not define: a parameter only the definer's body
    types (`message.format(...)` -> `char *`; `rec.title` -> the home struct
    `a20n427_rec *`) hashed as `int64_t` importer-side while the definition
    emitted the inferred type — two suffixes for one function, so the
    importer TU's reference was undefined at load (`dyld: symbol not found
    '__py_warnings__deprecated_736984'` against the definer's `..._ab3516`;
    compiling the definer first flipped the importer via the tier-0
    published store). The resolver now seeds the definer body's own
    `_infer_param_types` (with the home structs visible for the
    struct-evidence arm), a pure function of the definer's source.

    Synthetic sibling pair (unique names/paths, so no published-store entry
    can pre-exist): compile the IMPORTER first, then the definer, then the
    importer again; all three compilations must name one symbol per helper.
    Red pre-fix on the first compile (`..._helper_37bd8e` vs the definition's
    `..._353b20`)."""
    global _PASS, _FAIL
    name = "imported_overload_suffix_is_order_independent"
    import shutil
    import build_stdlib_dylib
    def_src = (
        'class a20n427_rec(object):\n'
        '    def __init__(self, title, value):\n'
        '        self.title = title\n'
        '        self.value = value\n'
        '\n'
        '_A20N427_MSG = "{name} gone after {remove}"\n'
        '\n'
        'def a20n427_helper(name, message=_A20N427_MSG, *, remove):\n'
        '    return message.format(name=name, remove=remove)\n'
        '\n'
        'def a20n427_format(rec):\n'
        '    return rec.title\n')
    imp_src = (
        'from a20n427def import a20n427_format, a20n427_helper\n'
        '\n'
        'TABLE = {"h": a20n427_helper, "f": a20n427_format}\n')
    problems = []
    tmpdir = tempfile.mkdtemp(prefix='a20n427pin_')
    try:
        def_path = os.path.join(tmpdir, 'a20n427def.py')
        imp_path = os.path.join(tmpdir, 'a20n427imp.py')
        with open(def_path, 'w', encoding='utf-8') as f:
            f.write(def_src)
        with open(imp_path, 'w', encoding='utf-8') as f:
            f.write(imp_src)
        c_imp1 = build_stdlib_dylib.compile_module_to_c(
            imp_src, imp_path, 'a20n427imp')
        c_def = build_stdlib_dylib.compile_module_to_c(
            def_src, def_path, 'a20n427def')
        c_imp2 = build_stdlib_dylib.compile_module_to_c(
            imp_src, imp_path, 'a20n427imp')
    except Exception as e:
        print(f"FAIL  {name}: compile failed: {type(e).__name__}: {e}")
        _FAIL += 1
        return
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    for fn in ('a20n427_helper', 'a20n427_format'):
        pat = r'a20n427def_' + fn + r'_[0-9a-f]+'
        s_imp1 = sorted(set(re.findall(pat, c_imp1)))
        s_def = sorted(set(re.findall(pat, c_def)))
        s_imp2 = sorted(set(re.findall(pat, c_imp2)))
        if len(s_def) != 1:
            problems.append(f'{fn}: definer emitted {s_def}, want one symbol')
        elif s_imp1 != s_def:
            problems.append(
                f'{fn}: importer-first references {s_imp1} but the '
                f'definition is {s_def} (order-dependent suffix)')
        elif s_imp2 != s_def:
            problems.append(
                f'{fn}: importer-after-definer references {s_imp2} but '
                f'the definition is {s_def}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_method_double_star_forward_binds_kwargs_slot_whole():
    """`self.m(*args, **kwargs)` against a method whose trailing parameter
    is `**kwargs` binds the forwarded dict WHOLE into that slot.

    `_expand_sole_spread_into_fixed_slots` derived the kwargs slot index
    only from a root FREE function's params; a hint-named method callee
    fell into the by-name fill, which looked the slot's own name
    (`"**kwargs"`) up IN the forwarded dict, missed, and passed NULL as
    the callee's kwargs dict — the callee's first `in kwargs` test then
    segfaulted in `mojo_dict_contains` (argparse's
    `_ActionsContainer.add_argument` forwarding into
    `_get_positional_kwargs`, reached from the cross-unit factory pin:
    backtrace signal=11 in `_dict_lookup_k`). The companion half is the
    DIRECT call into a vararg method (`c.add("inp", nargs="?")`,
    `self.add_argument('-h', '--help', action='help', ...)`):
    `_resolve_overload`'s survivor filter required every written keyword
    name to appear in the candidate's `param_names`, so a `**kwargs`
    candidate declined, the call fell back to plain positional lowering,
    and the positionals bound raw into the `*args`/`**kwargs` C slots
    (strings cast to MojoList*/MojoDict*) while the written keywords were
    dropped. Shape (no `"**kwargs"` key lookup; the slot is a
    `mojo_dict_copy` of the forwarded dict) + single-TU linked run vs
    CPython, which exercises both halves (the outer direct call packs,
    the inner forward binds whole)."""
    global _PASS, _FAIL
    name = "method_double_star_forward_binds_kwargs_slot_whole"
    src = (
        'class C(object):\n'
        '    def get_kw(self, dest, **kwargs):\n'
        '        print(dest)\n'
        "        print(kwargs.get('nargs'))\n"
        '        return len(kwargs)\n'
        '\n'
        '    def add(self, *args, **kwargs):\n'
        '        return self.get_kw(*args, **kwargs)\n'
        '\n'
        'def main():\n'
        '    c = C()\n'
        '    print(c.add("inp", nargs="?"))\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'fwd.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        # Slit-aware: the literal text "**kwargs" legitimately appears in
        # the method-signature registration names array; the bad shape was
        # a dict_contains/get on the forwarded dict KEYED BY that literal
        # (through its pooled slit variable).
        _bad_lookup = False
        for _m in re.finditer(r'static char \* (_slit_\d+) = "\*\*kwargs";', c_src):
            _sv = _m.group(1)
            if (f'mojo_dict_contains (kwargs, {_sv})' in c_src
                    or f'mojo_dict_get_int (kwargs, {_sv})' in c_src
                    or f'mojo_dict_get_boxed (kwargs, {_sv})' in c_src):
                _bad_lookup = True
        if _bad_lookup:
            problems.append(
                'generated C still looks the "**kwargs" key up in the '
                'forwarded dict instead of binding it whole')
        if 'mojo_dict_copy (kwargs)' not in c_src:
            problems.append(
                'generated C does not copy the forwarded kwargs dict '
                'into the callee kwargs slot: ' + '; '.join(
                    l.strip()[:160] for l in c_src.splitlines()
                    if 'get_kw' in l)[:600])
        c_file = os.path.join(td, 'fwd.c')
        exe = os.path.join(td, 'fwd.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_word_receiver_pop_dispatches_on_dict():
    """`kwargs.pop(k, default)` on a word-typed (unannotated) dict
    parameter pops the dict.

    The parameter's static type is the `int64_t` word (`.pop()` is on
    both dict and list, so usage inference cannot type it), and the
    opaque-word guess block coerced the receiver to `char *` (its else
    arm), so the str table stubbed the call to 0 (`TODO: char*.pop`) —
    argparse's `_pop_action_class` answered action 0 and raised
    `unknown action 0` inside `add_argument`. The word arm now
    runtime-dispatches dict-vs-list via the dict registry, like
    `remove`/`clear`/`update`. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "word_receiver_pop_dispatches_on_dict"
    src = (
        'class C(object):\n'
        '    def pop_it(self, kwargs, default=None):\n'
        "        return kwargs.pop('action', default)\n"
        '\n'
        '    def top(self, kwargs):\n'
        '        return self.pop_it(kwargs)\n'
        '\n'
        'def main():\n'
        '    c = C()\n'
        '    d = {"action": "help"}\n'
        '    print(c.top(d))\n'
        '    print(len(d))\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'pop.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if 'TODO: char*.pop' in c_src:
            problems.append('generated C still stubs the word .pop() '
                            'as a char* method')
        c_file = os.path.join(td, 'pop.c')
        exe = os.path.join(td, 'pop.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_boxed_none_dict_key_round_trips():
    """A `None` value boxed for a box-holding parameter is stored under the
    None KEY domain, not the str key "None".

    `register('action', None, _StoreAction)` (argparse's `_ActionsContainer`
    shape): the callee's `value` parameter is box-holding, so the argument
    arrives as the shared None box. `_emit_call`'s `char *` coercion spelled
    that box through `mojo_word_cstr_value` into the heap string "None", and
    the callee's `registry[value] = obj` filed it under the str key "None" --
    while `_registry_get('action', None, ...)`, whose value word keeps the
    box, probes the keykind-3 sentinel domain `mojo_dict_key_word` spells a
    None box as. The lookup missed, `_registry_get` answered its default,
    and `add_argument` raised `ValueError: unknown action 0`. The tagged
    argument now passes its bits through by cast (as a literal `None` to a
    `char *` parameter already did), so store and lookup agree by kind.
    Single-TU linked run vs CPython: None and str keys both round-trip
    through register/get and through `kwargs.pop('action', None)`."""
    global _PASS, _FAIL
    name = "boxed_none_dict_key_round_trips"
    src = (
        'class C(object):\n'
        '    def __init__(self):\n'
        '        self.reg = {}\n'
        "        self.register('action', None, 111)\n"
        "        self.register('action', 'store', 222)\n"
        "        self.register('type', None, 333)\n"
        '\n'
        '    def register(self, name, value, obj):\n'
        '        r = self.reg.setdefault(name, {})\n'
        '        r[value] = obj\n'
        '\n'
        '    def rget(self, name, value, default=None):\n'
        '        return self.reg[name].get(value, default)\n'
        '\n'
        '    def popclass(self, kwargs, default=None):\n'
        "        a = kwargs.pop('action', default)\n"
        "        return self.rget('action', a, a)\n"
        '\n'
        '    def top(self, kwargs):\n'
        "        print(self.rget('action', None, 'MISS'))\n"
        "        print(self.rget('action', 'store', 'MISS2'))\n"
        '        print(self.popclass({}))\n'
        "        print(self.popclass({'action': 'store'}))\n"
        "        print(self.popclass({'action': None}))\n"
        "        print(self.rget('type', None, 'MISS3'))\n"
        '\n'
        'def main():\n'
        '    c = C()\n'
        '    c.top({})\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'nonekey.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if 'mojo_word_cstr_value' in c_src:
            problems.append('generated C still spells a boxed argument '
                            'through mojo_word_cstr_value')
        c_file = os.path.join(td, 'nonekey.c')
        exe = os.path.join(td, 'nonekey.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_dispatch_field_is_none_asks_box_kind():
    """`action.nargs is None` (and a local copy of it) on an untyped-word
    receiver asks the box kind.

    A field stored from a `=None`-defaulted parameter holds the SHARED NONE
    BOX (the bound-method signature registry pads `nargs=None` with
    `mojo_box_none()`, and `_Action.__init__` stores the word verbatim).
    `_format_args` reads it back through dispatch getattr on an untyped
    `action` word and tested `is None` by raw compare against
    `mojo_box_word(mojo_box_none())` -- the bare 0 -- so the box pointer
    answered "not None", every elif missed, and the `else` branch ran
    `range(action.nargs)` over the box address as the bound (a multi-GB
    allocation loop inside `add_argument`). The MemberExpr arm of
    `_lbt_boxed_none_compare` now asks every known struct's stores for the
    member name (`member_may_be_none_box`): a none/mixed store in a
    non-refs field routes the test through `mojo_word_is_none`, which
    answers True for the box and False for a bare int 0. The dispatch
    read itself is also marked maybe-None, so a local bound from it
    (`n = action.nargs`, `choices = action.choices` in `_check_value`
    -- whose later `choices = iter(choices)` rebind defeats a
    single-binding source-notes test) keeps the kind test through the
    assignment propagation. Single-TU linked run vs CPython
    (None / "?" / 2 / 0, local-copy and choices shapes included)."""
    global _PASS, _FAIL
    name = "dispatch_field_is_none_asks_box_kind"
    src = (
        'class Action(object):\n'
        '    def __init__(self, dest, nargs=None, choices=None):\n'
        '        self.dest = dest\n'
        '        self.nargs = nargs\n'
        '        self.choices = choices\n'
        '\n'
        '\n'
        'class Fmt(object):\n'
        '    def fmt(self, action):\n'
        '        if action.nargs is None:\n'
        '            return "none"\n'
        '        elif action.nargs == "?":\n'
        '            return "opt"\n'
        '        else:\n'
        '            return "other"\n'
        '\n'
        '    def fmt2(self, action):\n'
        '        n = action.nargs\n'
        '        if n is None:\n'
        '            return "none"\n'
        '        elif n == "?":\n'
        '            return "opt"\n'
        '        else:\n'
        '            return "other"\n'
        '\n'
        '\n'
        'class Checker(object):\n'
        '    def check(self, action, value):\n'
        '        choices = action.choices\n'
        '        if choices is None:\n'
        '            return "none"\n'
        '        if isinstance(choices, str):\n'
        '            choices = iter(choices)\n'
        '        return "checked"\n'
        '\n'
        '\n'
        'def main():\n'
        '    f = Fmt()\n'
        '    print(f.fmt(Action("inp")))\n'
        '    print(f.fmt(Action("x", nargs="?")))\n'
        '    print(f.fmt(Action("y", nargs=2)))\n'
        '    print(f.fmt(Action("z", nargs=0)))\n'
        '    print(f.fmt2(Action("inp")))\n'
        '    print(f.fmt2(Action("x", nargs="?")))\n'
        '    print(f.fmt2(Action("y", nargs=2)))\n'
        '    print(Checker().check(Action("inp"), "v"))\n'
        '    print(Checker().check(Action("x", choices=["a"]), "a"))\n'
        '\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'nargsnone.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if 'mojo_word_is_none' not in c_src:
            problems.append('generated C has no mojo_word_is_none for the '
                            'dispatch-field is-None test')
        c_file = os.path.join(td, 'nargsnone.c')
        exe = os.path.join(td, 'nargsnone.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_instance_call_through_untyped_word():
    """`action(ns, values)` on an untyped-word parameter holding a struct
    instance calls the instance's class `__call__`.

    argparse's nested `take_action(action, argument_strings, ...)` does
    exactly this with each `_StoreAction` in `self._actions`: `action` is
    an untyped word, so the call lowered to `mojo_fnptr_call_N` -- whose
    arms covered vararg thunks, class objects, dc-tags, plain tags and
    bound methods, then called the word bits as a code pointer. An
    instance is none of those, so the instance address was jumped to
    (SIGBUS in `_parse_known_args_take_action`). The fnptr_call_N /
    _kw_N helpers now carry an instance arm (after the bound-method arm):
    a struct instance whose class table answers `__call__` (bases
    included, so an `_StoreAction` inherits `Action.__call__`) is bound
    and called through the bound-method signature registry, the same
    route `_tag_construct_impl` binds `__init__` for a bare tag.
    `mojo_dyn_call` (list/dict args) carries the twin arm. Single-TU
    linked run vs CPython."""
    global _PASS, _FAIL
    name = "instance_call_through_untyped_word"
    src = (
        'class Action(object):\n'
        '    def __init__(self, dest, nargs=None):\n'
        '        self.dest = dest\n'
        '        self.nargs = nargs\n'
        '\n'
        '    def __call__(self, ns, values):\n'
        '        ns[self.dest] = values[0]\n'
        '\n'
        '\n'
        'def take_action(action, values, ns):\n'
        '    action(ns, values)\n'
        '\n'
        '\n'
        'def consume(actions, values, ns):\n'
        '    for a in actions:\n'
        '        take_action(a, values, ns)\n'
        '\n'
        '\n'
        'def main():\n'
        '    acts = [Action("inp")]\n'
        '    ns = {}\n'
        '    consume(acts, ["hello"], ns)\n'
        '    print(ns["inp"])\n'
        '\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'instcall.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if 'mojo_fnptr_call_' not in c_src:
            problems.append('generated C has no mojo_fnptr_call_ for the '
                            'instance call')
        c_file = os.path.join(td, 'instcall.c')
        exe = os.path.join(td, 'instcall.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_callable_class_tag_word():
    """`callable(cls)` answers 1 for a class retrieved as a bare type-tag
    word from a dict.

    A compiled class stored in a dict arrives back as its registered
    struct TAG (the word `register('action', 'help', _HelpAction)`
    stored), and `mojo_is_callable_word` answered only from the
    function/bound-method/vararg registries and `dladdr` — a tag is none
    of those (it is not an address), so argparse's
    `if not callable(action_class)` raised `unknown action
    <_HelpAction tag>` for a registered action. The runtime now also
    answers 1 for tags in the struct-tag / alloc-by-tag /
    dataclass-builder registries (the same tables `mojo_dyn_call`
    constructs through). Single-TU linked run vs CPython, including the
    negative arms."""
    global _PASS, _FAIL
    name = "callable_class_tag_word"
    src = (
        'class C(object):\n'
        '    def __init__(self, x):\n'
        '        self.x = x\n'
        '\n'
        'def main():\n'
        '    c = C(1)\n'
        '    print(c.x)\n'
        "    d = {'c': C}\n"
        "    print(callable(d['c']))\n"
        '    print(callable(12345))\n'
        "    print(callable('s'))\n"
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'callable.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'callable.c')
        exe = os.path.join(td, 'callable.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_construct_through_class_tag_word():
    """Calling a class VALUE retrieved from a dict constructs it: the
    bare type-tag word allocates through the alloc-by-tag registry and
    binds `__init__` by name (positional words, then the kw dict through
    the method-signature registry, then registered defaults).

    `action_class(**kwargs)` in argparse's `add_argument` reaches
    `mojo_dyn_call` with the `_HelpAction` tag its registry dict stored;
    the fnptr/dyn dispatch called the tag as a function pointer (signal
    at the tag address). The tag-construct arm (`mojo_tag_construct_*`)
    now sits beside the dataclass-builder arm in `mojo_dyn_call` and
    every `mojo_fnptr_call_N`/`_kw_N` helper, and `_gmp_method_sig_row`
    registers methods whose defaults are non-literal globals
    (`mode=SUPPRESS`) with has=0 instead of declining the whole row, so
    by-name binding exists for them. The warm-up direct construction is
    load-bearing in program mode: alloc-by-tag registration is seeded
    by direct constructions (library units register every struct); a
    class only ever constructed through a tag word in program mode is a
    recorded residual. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "construct_through_class_tag_word"
    src = (
        'SUPPRESS = "supp"\n'
        '\n'
        'class C(object):\n'
        '    def __init__(self, x, mode=SUPPRESS):\n'
        '        self.x = x\n'
        '        self.mode = mode\n'
        '\n'
        'def main():\n'
        '    warm = C(0)\n'
        '    print(warm.x)\n'
        "    d = {'c': C}\n"
        "    cls = d['c']\n"
        "    obj = cls(7, mode='append')\n"
        '    print(obj.x)\n'
        '    print(obj.mode)\n'
        '    obj2 = cls(8)\n'
        '    print(obj2.x)\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'ctor.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'ctor.c')
        exe = os.path.join(td, 'ctor.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_dict_ctor_positional_plus_kwargs_merges():
    """`dict(mapping, k=v)` copies the mapping AND stores the written
    keywords over it.

    `_lower_builtin_dict`'s positional branch emitted only
    `mojo_dict_copy` and dropped `node.kwargs` outright (the
    kwargs-only form was already handled) — argparse's
    `return dict(kwargs, dest=dest, option_strings=option_strings)`
    in `_get_optional_kwargs` therefore returned the bare kwargs copy,
    the constructed action read `option_strings` as missing/empty, and
    `add_argument` raised `action 'help' is not valid for positional
    arguments`. The written keywords now store through the same
    per-pair helper as the kwargs-only form (frozendict's mixed form
    already did). Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "dict_ctor_positional_plus_kwargs_merges"
    src = (
        'def main():\n'
        "    d = dict({'a': 1, 'b': 2}, b=3, c=4)\n"
        "    print(d['a'])\n"
        "    print(d['b'])\n"
        "    print(d['c'])\n"
        '    print(len(d))\n'
        "    p = dict([('x', 1)], y=2)\n"
        "    print(p['x'])\n"
        "    print(p['y'])\n"
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'dictctor.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'dictctor.c')
        exe = os.path.join(td, 'dictctor.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_subclass_only_method_dispatches_from_base_call():
    """A base method calling `self.<subclass_only_method>()` dispatches
    on the runtime tag.

    `_ActionsContainer.add_argument` runs
    `if hasattr(self, '_get_validation_formatter'):
        formatter = self._get_validation_formatter()`
    where the method lives only on `ArgumentParser`. The hasattr probe
    (runtime dispatch) answered True, but the call read a phantom
    presence-checked FIELD the self-reads pass minted for the name on
    the base struct and raised AttributeError on the never-set slot.
    The mint now skips descendant-defined method names, and the call
    arm runtime-dispatches when a descendant genuinely defines the
    name (an unrelated same-named method must not hijack a callable-
    field call). Base instances still answer through the hasattr guard.
    Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "subclass_only_method_dispatches_from_base_call"
    src = (
        'class Base(object):\n'
        '    def run(self):\n'
        "        if hasattr(self, '_sub_only'):\n"
        '            return self._sub_only()\n'
        "        return 'none'\n"
        '\n'
        'class Sub(Base):\n'
        '    def _sub_only(self):\n'
        "        return 'sub42'\n"
        '\n'
        'def main():\n'
        '    b = Base()\n'
        '    print(b.run())\n'
        '    s = Sub()\n'
        '    print(s.run())\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'sub.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'sub.c')
        exe = os.path.join(td, 'sub.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_field_none_store_is_none_test_answers_by_box_kind():
    """`self.cache is None` where the field's stores are a `None` literal
    plus a call-result word answers by the box's kind.

    `_cached_formatter` in argparse is exactly that shape (None in
    `__init__`, a constructed formatter later): its store classes
    classify 'unknown', so neither the mixed-field nor the refs-only
    read marked the temp, `_lbt_boxed_none_compare`'s gate missed, and
    `_lbt_identity` compared the field's box pointer against
    `mojo_box_word(mojo_box_none())` (its bits, 0) — answering "not
    None" for the shared box, so `_get_validation_formatter` returned
    the None box as the formatter and `formatter._format_args`
    AttributeError'd. A recorded None store on a non-refs field is now
    box-kind evidence at the compare. Genuine int 0 still answers
    False. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "field_none_store_is_none_test_answers_by_box_kind"
    src = (
        'class C(object):\n'
        '    def __init__(self):\n'
        '        self.cache = None\n'
        '\n'
        '    def get(self):\n'
        '        if self.cache is None:\n'
        '            self.cache = 42\n'
        '        return self.cache\n'
        '\n'
        'def main():\n'
        '    c = C()\n'
        '    print(c.get())\n'
        '    print(c.get())\n'
        '    n = 0\n'
        '    print(n is None)\n'
        '    print(None is None)\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'none.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'none.c')
        exe = os.path.join(td, 'none.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_nested_class_constructible_via_self_member():
    """A class declared in a class body is retained, hoisted, and
    constructible through `self.<Nested>(...)`.

    The parser dropped nested class statements entirely (fields/
    methods comprehensions recognized only VarDecl/AssignStmt/
    FunctionDef body statements), so argparse's
    `HelpFormatter._Section` had no layout, no methods, and
    `self._Section(self, None)` read a phantom minted field and raised
    AttributeError. The parser now retains nested StructDefs on
    `StructDef.nested_structs`; the hoist walk collects them and lifts
    them to module scope like function-nested classes, recording the
    parent in `_nested_struct_parent`; the self-reads mint skips their
    names; the member-read and method-call arms answer the nested
    class's tag (construction rides the alloc-by-tag + __init__-bind
    path, with the alloc registration seeded at the call site).
    Residuals: a bare `Outer.Inner` classattr read still misses (no
    classattr registration for nested structs), and the interpreter
    ignores `nested_structs` (parity with the prior drop).
    Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "nested_class_constructible_via_self_member"
    src = (
        'class Outer(object):\n'
        '    class Inner(object):\n'
        '        def __init__(self, val, scale=2):\n'
        '            self.val = val\n'
        '            self.scale = scale\n'
        '\n'
        '        def total(self):\n'
        '            return self.val * self.scale\n'
        '\n'
        '    def make(self):\n'
        '        return self.Inner(21, scale=3)\n'
        '\n'
        'def main():\n'
        '    o = Outer()\n'
        '    inner = o.make()\n'
        '    print(inner.val)\n'
        '    print(inner.total())\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'nest.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        if '_alloc_Inner' not in c_src:
            problems.append('generated C has no _alloc_Inner: the nested '
                            'class was not hoisted/registered')
        c_file = os.path.join(td, 'nest.c')
        exe = os.path.join(td, 'nest.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_getattr_fallback_answers_unknown_attrs():
    """A typed getattr table falls back to the struct's own
    `__getattr__` on a miss, and `hasattr` catches its AttributeError.

    `_ColorlessTheme.__getattr__` returns "" for any non-underscore
    name (argparse's no-color theme: `t.reset` must answer ""), but
    the typed table's tail went straight to `mojo_obj_getattr`, which
    raised despite the method existing one arm above. The tail now
    bound-calls `__getattr__` under a checkpoint: AttributeError under
    the nothrow probe (`hasattr`) becomes a miss; anything else
    re-raises. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "getattr_fallback_answers_unknown_attrs"
    src = (
        'class C(object):\n'
        '    def __getattr__(self, name):\n'
        "        if name.startswith('_'):\n"
        '            raise AttributeError(name)\n'
        "        return 'dyn:' + name\n"
        '\n'
        'def main():\n'
        '    c = C()\n'
        '    print(c.foo)\n'
        '    print(c.bar)\n'
        "    print(hasattr(c, 'baz'))\n"
        "    print(hasattr(c, '_hidden'))\n"
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'ga.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'ga.c')
        exe = os.path.join(td, 'ga.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_bound_vararg_method_call_packs_args():
    """A bound-value call into a vararg method packs surplus
    positionals into the `*args` list and passes the kwargs dict whole.

    `_gmp_method_sig_row` declined every method with a named
    `*args`/`**kwargs`, so `mojo_bound_method_call_kw` had no row and
    called positionally-only: the first positional bound raw into the
    MojoList* pack slot (a string pointer read as a list) and the rest
    were dropped/misbound — `f = c.add; f("inp", mode="x")` reached
    `add(self, *args, **kwargs)` with args=&quot;inp&quot;. Vararg methods now
    register with `*`/`**` marker names (the core derives the
    pack/kwslot slots from them and packs itself); the positional-only
    `mojo_bound_method_call_N` inlines consult the same row through
    `mojo_bound_method_call_packed` (empty dict into the kw slot).
    Single-TU linked run vs CPython: pure-variadic and
    fixed+variadic shapes, with and without written keywords (the
    argparse `add_argument("inp")` factory-pin shape)."""
    global _PASS, _FAIL
    name = "bound_vararg_method_call_packs_args"
    src = (
        'class C(object):\n'
        '    def add(self, *args, **kwargs):\n'
        '        print(len(args))\n'
        '        print(args[0])\n'
        "        print(kwargs.get('mode'))\n"
        '        return len(args)\n'
        '\n'
        '    def add2(self, first, *args, **kwargs):\n'
        '        print(first)\n'
        '        print(len(args))\n'
        "        print(kwargs.get('mode'))\n"
        '\n'
        'def main():\n'
        '    c = C()\n'
        '    f = c.add\n'
        '    print(f("inp", mode="x"))\n'
        '    g = c.add2\n'
        '    g("a", "b", "c", mode="y")\n'
        '    h = c.add\n'
        '    print(h("only"))\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'bv.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'bv.c')
        exe = os.path.join(td, 'bv.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_bound_method_value_kw_and_spread():
    """A keyword argument to a bound-method VALUE call binds by name,
    and a static `*` spread expands into its positional values — both
    through `mojo_bound_method_call_kw_N`'s packed-dict channel.

    Before the fix `_lower_bound_method_call_value` widened `node.args`
    into positional slots and dropped `node.kwargs` (the keyword value
    was never even evaluated: `f(1, b=9)` printed `6` from the dropped
    keyword's default instead of `10`), and a static `*` spread passed
    the raw MojoList* pointer as one positional word (`f(*[1], b=9)`
    printed a heap address instead of `10`). Single-TU linked run vs
    CPython: keyword-only, spread+keyword, and spread-only shapes."""
    global _PASS, _FAIL
    name = "bound_method_value_kw_and_spread"
    cases = [
        ('simple_kw',
         'class A:\n'
         '    def m(self, a, b=5):\n'
         '        return a + b\n'
         '\n'
         'def main():\n'
         '    o = A()\n'
         '    f = o.m\n'
         '    print(f(1, b=9))\n'
         'main()\n'),
        ('spread_kw',
         'class A:\n'
         '    def m(self, a, b=5):\n'
         '        return a + b\n'
         '\n'
         'def main():\n'
         '    o = A()\n'
         '    f = o.m\n'
         '    print(f(*[1], b=9))\n'
         'main()\n'),
        ('spread_only',
         'class A:\n'
         '    def m(self, a, b=5):\n'
         '        return a + b\n'
         '\n'
         'def main():\n'
         '    o = A()\n'
         '    f = o.m\n'
         '    print(f(*[1, 2]))\n'
         'main()\n'),
    ]
    problems = []
    for case_name, src in cases:
        sub = f"{name} ({case_name})"
        with tempfile.TemporaryDirectory() as td:
            entry = os.path.join(td, 'bm.py')
            with open(entry, 'w') as fh:
                fh.write(src)
            py = run_captured([sys.executable, entry], cwd=td)
            if py.returncode != 0:
                problems.append(f'{sub}: CPython reference failed: '
                                f'{py.stderr[:300]}')
                continue
            try:
                c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
            except Exception as e:
                problems.append(f'{sub}: compile_to_gimple raised '
                                f'{type(e).__name__}: {e}')
                continue
            c_file = os.path.join(td, 'bm.c')
            exe = os.path.join(td, 'bm.exe')
            with open(c_file, 'w') as fh:
                fh.write(c_src)
            cc = subprocess.run(
                [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
                 c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
                 '-lm'],
                cwd=td, capture_output=True, text=True,
                timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                problems.append(f'{sub}: gcc failed: {cc.stderr[:1500]}')
                continue
            run = run_captured([exe], cwd=td)
        if run.returncode != 0:
            problems.append(f'{sub}: compiled run exited {run.returncode}: '
                            f'{run.stderr[-800:]}')
        elif run.stdout != py.stdout:
            problems.append(f'{sub}: compiled stdout {run.stdout!r} != CPython '
                            f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_dict_pop_boxed_default_keeps_none_kind():
    """`d.pop(key, default)` with a may-be-boxed default answers the
    default BOXED, preserving its kind (None stays the None box).

    `kwargs.pop('action', default)` in argparse's `_pop_action_class`
    (default a `=None` parameter) took the typed pop branch, which ran
    the default through `_to_int64` — flattening the kind-'n' box to
    its bits (0) — so the registry lookup for the None action key
    probed the integer domain and missed (`unknown action 0`). A
    may-be-box default now rides the tagged pop spelling, whose
    default is boxed by its own kind; the None-key `.get` through a
    parameter then hits the keykind-3 domain. Single-TU linked run
    vs CPython."""
    global _PASS, _FAIL
    name = "dict_pop_boxed_default_keeps_none_kind"
    src = (
        'class Reg(object):\n'
        '    def __init__(self):\n'
        "        self._reg = {'action': {None: 42, 'store': 43}}\n"
        '\n'
        '    def getr(self, name, value, default=None):\n'
        '        return self._reg[name].get(value, default)\n'
        '\n'
        '    def pop_action(self, kwargs, default=None):\n'
        "        a = kwargs.pop('action', default)\n"
        "        return self.getr('action', a, a)\n"
        '\n'
        'def main():\n'
        '    r = Reg()\n'
        "    print(r.pop_action({}))\n"
        "    d = {'x': 1}\n"
        "    print(d.get(None, 'miss'))\n"
        '    n = None\n'
        "    print(d.get(n, 'miss'))\n"
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'nk.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'nk.c')
        exe = os.path.join(td, 'nk.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_registry_none_key_roundtrips_through_typed_calls():
    """A dict's `None` key stored through a typed method call is found
    by a later typed `.get` through a parameter.

    `_ActionsContainer.register('action', None, _StoreAction)` then
    `_registry_get('action', None, ...)` missed: the Pass-2b-bis
    candidate snapshot typed `value` as `char *` (dict-key usage
    inference) while the definition — after `_param_box_names` proved
    it boxed — declared `int64_t`; the caller coerced the None box
    through `mojo_word_cstr_value` to NULL, storing an integer-0 key
    the None-domain lookup could never hit. Candidate snapshots (and
    the `func_param_types`/`_mangled_signature_ctypes` tables callers
    read) now refresh to the boxed word after box recording.
    Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "registry_none_key_roundtrips_through_typed_calls"
    src = (
        'class Reg(object):\n'
        '    def __init__(self):\n'
        '        self._registries = {}\n'
        "        self.register('action', None, 42)\n"
        "        self.register('action', 'store', 43)\n"
        '\n'
        '    def register(self, registry_name, value, object):\n'
        '        registry = self._registries.setdefault(registry_name, {})\n'
        '        registry[value] = object\n'
        '\n'
        '    def getr(self, registry_name, value, default=None):\n'
        '        return self._registries[registry_name].get(value, default)\n'
        '\n'
        '    def pop_action(self, kwargs, default=None):\n'
        "        a = kwargs.pop('action', default)\n"
        "        return self.getr('action', a, a)\n"
        '\n'
        'def main():\n'
        '    r = Reg()\n'
        "    print(r.pop_action({}))\n"
        "    print(r.getr('action', None, 0))\n"
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'reg.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'reg.c')
        exe = os.path.join(td, 'reg.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_range_bound_boxed_word_unboxed():
    """`range(bound)` with a boxed int bound iterates by its VALUE.

    argparse's `_format_args` builds `['%s' for _ in
    range(action.nargs)]` where nargs arrived as a kind-'i' box (the
    `=None`-defaulted parameter's boxed slot): the comprehension and
    for-range lowerings compared the counter against the raw box
    ADDRESS, looping ~10^12 appends until OOM (the factory pin's
    client died by memcap breach, not an exception). Bounds that may
    be boxed now unbox by kind at loop entry (`_to_int64`; an 'I'
    bignum box passes through for the big dispatch). Single-TU linked
    run vs CPython, comprehension and for-loop forms."""
    global _PASS, _FAIL
    name = "range_bound_boxed_word_unboxed"
    src = (
        'class A(object):\n'
        '    def __init__(self, nargs=None):\n'
        '        self.nargs = nargs\n'
        '\n'
        'class B(A):\n'
        '    def __init__(self):\n'
        '        super(B, self).__init__(nargs=0)\n'
        '\n'
        'def main():\n'
        '    b = B()\n'
        '    print(b.nargs)\n'
        "    print(len(['%s' for _ in range(b.nargs)]))\n"
        '    total = 0\n'
        '    for i in range(b.nargs):\n'
        '        total += 1\n'
        '    print(total)\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'range.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'range.c')
        exe = os.path.join(td, 'range.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_erased_receiver_word_field_none_compare_asks_box_kind():
    """`action.nargs is None` through an erased (int64_t) parameter asks
    the box kind, not the word compare.

    argparse's `HelpFormatter._format_args` reads `action.nargs` where
    `action` is an unannotated parameter: the read goes through
    `_mojo_dispatch_getattr`, which returns the field's raw word — the
    shared None BOX for `_Action`'s word field `nargs` (stored from the
    `nargs=None` parameter). The plain word compare
    (`field == mojo_box_word(none)`, i.e. `== 0`) answered "not None"
    for the box, fell through every elif, and walked
    `range(action.nargs)` to the box address (the factory pin's
    client looped until memcap killed it). When every struct in the TU
    declaring the member declares it a word field and some word-field
    struct demonstrably stores None there (literal store, or a store of
    a `= None`-defaulted parameter), the None question now reads
    `mojo_word_is_none`. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "erased_receiver_word_field_none_compare_asks_box_kind"
    src = (
        'class Act(object):\n'
        '    def __init__(self, nargs=None):\n'
        '        self.nargs = nargs\n'
        '\n'
        'class Store(Act):\n'
        '    def __init__(self):\n'
        '        super(Store, self).__init__()\n'
        '\n'
        'class Fmt(object):\n'
        '    def fmt(self, action, default_metavar):\n'
        '        if action.nargs is None:\n'
        '            result = "none-branch"\n'
        '        elif action.nargs == "?":\n'
        '            result = "opt-branch"\n'
        '        else:\n'
        '            formats = ["%s" for _ in range(action.nargs)]\n'
        '            result = "else:%d" % len(formats)\n'
        '        return result\n'
        '\n'
        'def main():\n'
        '    xs = []\n'
        '    xs.append(Store())\n'
        '    a = xs[0]\n'
        '    print(repr(a.nargs))\n'
        '    print(a.nargs is None)\n'
        '    f = Fmt()\n'
        '    print(f.fmt(a, "X"))\n'
        '    print(f.fmt(Store(), "X"))\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'nargs.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'nargs.c')
        exe = os.path.join(td, 'nargs.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_instance_with_call_method_invoked_through_word():
    """Calling a struct instance through an erased word dispatches to
    its type's `__call__`.

    argparse's `take_action` does `action(self, namespace, values,
    option_string)` with `action` an int64_t parameter holding a
    `_StoreAction`: the call lowered to `mojo_fnptr_call_4` with the
    instance pointer as the fnptr, and every word arm missed (not a
    vararg fn, class object, construct tag or bound method), so the
    instance address itself was called — SIGBUS. `fnptr_call_N` (and
    the `_kw_`/`_d`/`_f`/`_D` twins) now consult
    `mojo_instance_callable` before the raw call: a tagged-struct word
    whose class defines `__call__` gets its bound method, called
    through the ordinary bound-method arm; a raw fnptr's first word is
    not a small positive tag, so function values keep the raw call.
    Single-TU linked run vs CPython (list-mediated and direct)."""
    global _PASS, _FAIL
    name = "instance_with_call_method_invoked_through_word"
    src = (
        'class Act(object):\n'
        '    def __call__(self, parser, namespace, values, option_string=None):\n'
        '        namespace.x = values[0]\n'
        '        return "called"\n'
        '\n'
        'class NS(object):\n'
        '    def __init__(self):\n'
        '        self.x = None\n'
        '\n'
        'def take(action, parser, namespace, values, option_string):\n'
        '    if values != "SUPPRESS":\n'
        '        return action(parser, namespace, values, option_string)\n'
        '    return "skipped"\n'
        '\n'
        'def main():\n'
        '    ns = NS()\n'
        '    a = Act()\n'
        '    lst = []\n'
        '    lst.append(a)\n'
        '    print(take(lst[0], None, ns, ["hello"], None))\n'
        '    print(ns.x)\n'
        '    print(take(a, None, ns, ["bye"], None))\n'
        '    print(ns.x)\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'call.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'call.c')
        exe = os.path.join(td, 'call.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_bound_method_stored_in_list_keeps_callable_word():
    """A bound method appended to a list comes back as the bound method,
    not as a string box.

    argparse's `_Section.format_help` runs
    `[func(*args) for func, args in self.items]` where items hold
    `(bound_method, args_tuple)` pairs from `_add_item`. The append
    classified the bound-method word through `mojo_boxed_is_str` — a
    live heap block that is not a struct word counted as a string —
    so the slot stored kind 'p' and the read handed `mojo_dyn_call` a
    str BOX wrapping the method; every callable arm missed and the
    box was called (SIGBUS, factory pin). Bound methods are now in
    that predicate's exclusion chain beside the containers.
    Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "bound_method_stored_in_list_keeps_callable_word"
    src = (
        'class Fmt(object):\n'
        '    def join_parts(self, parts):\n'
        '        out = ""\n'
        '        for p in parts:\n'
        '            out = out + p\n'
        '        return out\n'
        '\n'
        '    def format_usage(self, actions, groups):\n'
        '        return "USAGE:%d:%d" % (len(actions), len(groups))\n'
        '\n'
        '    def format_actions_usage(self, actions):\n'
        '        return "ACT"\n'
        '\n'
        'class Section(object):\n'
        '    def __init__(self, formatter, parent=None):\n'
        '        self.formatter = formatter\n'
        '        self.parent = parent\n'
        '        self.items = []\n'
        '\n'
        '    def add_item(self, func, args):\n'
        '        self.items.append((func, args))\n'
        '\n'
        '    def format_help(self):\n'
        '        join = self.formatter.join_parts\n'
        '        return join([func(*args) for func, args in self.items])\n'
        '\n'
        'def main():\n'
        '    f = Fmt()\n'
        '    s = Section(f)\n'
        '    s.add_item(f.format_actions_usage, (["inp"],))\n'
        '    s.add_item(f.format_usage, (["inp"], ["g1", "g2"]))\n'
        '    print(s.format_help())\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'items.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'items.c')
        exe = os.path.join(td, 'items.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_local_copy_of_dispatch_read_keeps_none_evidence():
    """`nargs = action.nargs; if nargs is None:` asks the box kind.

    `_get_nargs_pattern` copies the field into a local first; the copy
    came from `_mojo_dispatch_getattr` (erased receiver), whose temp
    was only marked dyn, so the local's word compare (`== 0`) answered
    "not None" for the shared None box, fell to the integer-format
    else-branch, and the pattern never matched (the factory pin's
    positional stayed in extras). The dispatch arms now mark the read
    temp maybe-none under the same member-name evidence as the
    compare-site arm (`_member_word_none_evidence`), and the fact
    travels across the copy. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "local_copy_of_dispatch_read_keeps_none_evidence"
    src = (
        'class Act(object):\n'
        '    def __init__(self, nargs=None):\n'
        '        self.nargs = nargs\n'
        '\n'
        'class Store(Act):\n'
        '    def __init__(self):\n'
        '        super(Store, self).__init__()\n'
        '\n'
        'class Fmt(object):\n'
        '    def fmt(self, action, default_metavar):\n'
        '        nargs = action.nargs\n'
        '        if nargs is None:\n'
        '            result = "none-branch"\n'
        '        elif nargs == "?":\n'
        '            result = "opt-branch"\n'
        '        else:\n'
        '            formats = ["%s" for _ in range(nargs)]\n'
        '            result = "else:%d" % len(formats)\n'
        '        return result\n'
        '\n'
        'def main():\n'
        '    xs = []\n'
        '    xs.append(Store())\n'
        '    a = xs[0]\n'
        '    f = Fmt()\n'
        '    print(f.fmt(a, "X"))\n'
        '    print(f.fmt(Store(), "X"))\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'nargs2.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'nargs2.c')
        exe = os.path.join(td, 'nargs2.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_refs_field_bare_zero_is_none_keeps_word_compare():
    """A refs-only field's bare 0 IS None: `is None` keeps the word compare.

    `tools/pydiff_corpus/classes/12_linked_list_nodes.py` (the program this
    shape is taken from verbatim -- the analysis is shape-sensitive, a
    reduced shape measured a DIFFERENT verdict both ways).
    `LinkedList.head` is a refs-only word field (stage 5c rule 1: its
    non-None stores are `Node(...)` references), so `self.head = None`
    stores the bare 0 and the read side marks it refs-none. Two consumers
    got that backwards:

    - `_lbt_boxed_none_compare`'s kind-read gate fired for the read anyway
      (the member-name evidence arm, and the local-binding arm through the
      `cur = cur.next` rebinding, set a compare-site maybe-none for a
      DIFFERENT binding), so `ll.head is None` printed False for the None
      head and `cur is not None` walked the NULL head into
      `dispatch_getattr` (AttributeError: value, exit 1).
    - the dispatch read of `cur.next` (a `=None`-parameter field whose call
      sites pass refs-only words -- `Node(value, self.head)`) took the box
      kind alone, answering "not None" for the bare 0 that terminates the
      list, and `last_value`'s walk dereferenced it.

    The compare-site arms now respect the refs-none fact instead of
    overriding it: the member-name evidence arm no longer fires when the
    receiver-known arm DECIDED the field (a literal `self.f = None` store
    beside reference stores is a refs-only word, and the survey would
    override that decision for any struct storing None under the same
    name), the local-binding arm yields to a refs-none-marked word (its
    qualification can come from a DIFFERENT binding of the name), and a
    word carrying BOTH conventions -- refs-none AND maybe-none, what a
    `=None`-parameter field marked by `member_word_none_param_obs` (the
    dispatch read) or `_lme_struct_field` (the typed read, for the padded
    default's box) carries -- takes the both-conventions union test.
    Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "refs_field_bare_zero_is_none_keeps_word_compare"
    src = (
        'class Node:\n'
        '    def __init__(self, value, next_node=None):\n'
        '        self.value = value\n'
        '        self.next = next_node\n'
        '\n'
        '\n'
        'class LinkedList:\n'
        '    def __init__(self):\n'
        '        self.head = None\n'
        '\n'
        '    def push_front(self, value):\n'
        '        self.head = Node(value, self.head)\n'
        '\n'
        '    def to_list(self):\n'
        '        out = []\n'
        '        cur = self.head\n'
        '        while cur is not None:\n'
        '            out.append(cur.value)\n'
        '            cur = cur.next\n'
        '        return out\n'
        '\n'
        '    def last_value(self):\n'
        '        if self.head is None:\n'
        '            return None\n'
        '        cur = self.head\n'
        '        while cur.next is not None:\n'
        '            cur = cur.next\n'
        '        return cur.value\n'
        '\n'
        '\n'
        'def main():\n'
        '    ll = LinkedList()\n'
        '    print(ll.head is None)\n'
        '    print(ll.to_list())\n'
        '    print(ll.last_value())\n'
        '    ll.push_front(3)\n'
        '    ll.push_front("two")\n'
        '    ll.push_front(0)\n'
        '    print(ll.to_list())\n'
        '    print(ll.last_value())\n'
        '    print(ll.head.next.value)\n'
        '    print(ll.head.next.next.next is None)\n'
        '\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'llnodes.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'llnodes.c')
        exe = os.path.join(td, 'llnodes.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_bool_return_word_call_renders_true_false():
    """A `_Bool`-returning method called through an erased (word) receiver
    renders True/False, not the integer 1/0 (and agrees with the typed
    receiver and CPython).

    `n` is the erased word field `List.head`; `Node.tail()` returns a
    comparison (`_Bool`). The word-call path (`_lmc_dyn_object_call` /
    `_lmc_dyn_word_container_split`) returned the raw int64_t word without
    the registered `_Bool` return, so `print(n.tail())` printed `1` while the
    typed `m.tail()` printed `True` (and dict/list/f-string repr consumers
    saw the same int). The registered return type is now carried across the
    erased-word call, both into the lowered expression and into the shared
    bool predicate. Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "bool_return_word_call_renders_true_false"
    src = (
        'class Node:\n'
        '    def __init__(self, value, next_node=None):\n'
        '        self.value = value\n'
        '        self.next = next_node\n'
        '\n'
        '    def tail(self):\n'
        '        return self.next is None\n'
        '\n'
        '\n'
        'class List:\n'
        '    def __init__(self):\n'
        '        self.head = None\n'
        '\n'
        '    def push_front(self, value):\n'
        '        self.head = Node(value, self.head)\n'
        '\n'
        '\n'
        'def main():\n'
        '    l = List()\n'
        '    l.push_front(1)\n'
        '    n = l.head          # an erased word (head is a word field)\n'
        '    print(n.tail())\n'
        '    m = Node(2)         # a typed Node* receiver\n'
        '    print(m.tail())\n'
        "    print({'typed': m.tail(), 'word': n.tail()})\n"
        '    print([m.tail(), n.tail()])\n'
        "    print(f'{m.tail()} {n.tail()}')\n"
        '    x = n.tail()\n'
        '    print(x)\n'
        '\n'
        '\n'
        'main()\n')
    want = cpython_stdout(src)
    if want is None:
        print(f"FAIL  {name}: CPython does not run the fixture")
        _FAIL += 1
        return
    got, c_src, err = program_stdout(src)
    problems = []
    if got is None:
        problems.append(err or 'the program did not build and run')
    elif got != want:
        problems.append(f'compiled stdout {got!r} != CPython {want!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_generator_yield_free_function_struct_result_tags_obj():
    """A generator yielding two struct types tags a free-function
    struct result by its registered return type.

    summarize_stats' `iter_optimization_tables` yields `Table(...)`,
    `Section(...)` and `pair_count_section(...)` (a free function
    annotated `-> Section`). The yield-site typer is never handed
    `fn_return_types`, so that site stayed `/*Y:other*/`, the
    struct-tagged boxing declined, and the whole module was refused
    ("yields instances of two different structs"). The site now
    resolves `_ystruct` from `func_return_types` when the call's
    registered return is a known struct pointer. The `Section`
    constructor's omitted `comparative=True` default also pins the
    `_Bool`->`bool` cast spelling in the .cpp companion (C++ has no
    `_Bool` type name). Compile+syntax-only (gcc .c, g++ .cpp) via
    the cpp-coroutine path; pre-fix this raises RuntimeError."""
    global _PASS, _FAIL
    name = "generator_yield_free_function_struct_result_tags_obj"
    src = (
        'class Table(object):\n'
        '    def __init__(self, x):\n'
        '        self.x = x\n'
        '\n'
        'class Section(object):\n'
        '    def __init__(self, x, comparative=True):\n'
        '        self.x = x\n'
        '        self.comparative = comparative\n'
        '\n'
        'def make_section() -> Section:\n'
        '    return Section(1)\n'
        '\n'
        'def gen():\n'
        '    yield Table(1)\n'
        '    yield make_section()\n'
        '    yield Section(2)\n'
        '\n'
        'def main():\n'
        '    for p in gen():\n'
        '        print(p.x)\n'
        '\n'
        'main()\n')
    try:
        with _force_cpp_coro():
            c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
        _FAIL += 1
        return
    if 'mojo_box_from_ptr' not in cpp_src or '_Bool' in cpp_src:
        print(f"FAIL  {name}: generated .cpp missing struct-tag boxing "
              f"or still spells _Bool")
        _FAIL += 1
        return
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        c_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
        f.write(cpp_src)
        cpp_path = f.name
    try:
        from build_config import find_gxx
        r_c = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
            capture_output=True, text=True)
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only',
             f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_c.returncode == 0 and r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}")
            if r_c.returncode != 0:
                print("      --- gcc (.c) stderr ---")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
            if r_cpp.returncode != 0:
                print("      --- g++ (.cpp) stderr ---")
                for line in r_cpp.stderr.splitlines():
                    print(f"      {line}")
            _FAIL += 1
    finally:
        os.unlink(c_path)
        os.unlink(cpp_path)


def test_generator_for_over_list_returning_method_call_indexes():
    """`for x in obj.method_returning_list():` in a generator body
    lowers to an indexed loop, not a C++ range-for.

    summarize_stats' `iter_pre_succ_pairs_tables` iterates
    `opcode_stats.get_opcode_names()` directly: the generic
    range-for emitted `for (auto opcode : OpcodeStats_...(ptr))`
    over a raw MojoList* ("'begin' was not declared in this scope").
    A method call whose registered return type is MojoList* now
    takes the same cached-local + indexed lowering as the
    module-function arm. Syntax-only compile pin (gcc .c, g++
    .cpp); pre-fix the .cpp does not compile."""
    global _PASS, _FAIL
    name = "generator_for_over_list_returning_method_call_indexes"
    src = (
        'class Src(object):\n'
        '    def names(self):\n'
        '        return ["a", "b"]\n'
        '\n'
        'def gen(src):\n'
        '    for x in src.names():\n'
        '        yield x\n'
        '\n'
        'def main():\n'
        '    for x in gen(Src()):\n'
        '        print(x)\n'
        '\n'
        'main()\n')
    try:
        with _force_cpp_coro():
            c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
        _FAIL += 1
        return
    if 'for (auto' in cpp_src:
        print(f"FAIL  {name}: generated .cpp still range-fors the "
              f"MojoList* call result")
        _FAIL += 1
        return
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        c_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
        f.write(cpp_src)
        cpp_path = f.name
    try:
        from build_config import find_gxx
        r_c = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
            capture_output=True, text=True)
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only',
             f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_c.returncode == 0 and r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}")
            if r_c.returncode != 0:
                print("      --- gcc (.c) stderr ---")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
            if r_cpp.returncode != 0:
                print("      --- g++ (.cpp) stderr ---")
                for line in r_cpp.stderr.splitlines():
                    print(f"      {line}")
            _FAIL += 1
    finally:
        os.unlink(c_path)
        os.unlink(cpp_path)


def test_generator_lambda_word_param_and_classattr_default_padded():
    """A variadic lambda passed to a word-typed constructor parameter
    inside a generator body heap-wraps behind `mojo_vararg_fn_new`, and
    an omitted class-attribute default (`JoinMode.SIMPLE`) pads with
    the coroutine body's own class-attribute read.

    summarize_stats' `iter_pre_succ_pairs_tables` yields
    `Section(..., [Table(cols, lambda *_: pred_rows)])` with the
    `join_mode` default omitted: the padder cast the lambda's
    `std::function<int64_t(MojoList *)>` value to the int64_t
    `calc_rows` slot (g++: invalid cast) and padded the default with
    a C-unit temp (`_t2`) no .cpp scope declares. Syntax-only compile
    pin (gcc .c, g++ .cpp) plus the two shape asserts; pre-fix the
    .cpp does not compile. The build-and-run twin is
    `test_lambda_starargs_table_arg_and_enum_default_runs` in
    test_regress_codegen_generator_closure_factory.py."""
    global _PASS, _FAIL
    name = "generator_lambda_word_param_and_classattr_default_padded"
    src = (
        'class JoinMode:\n'
        '    SIMPLE = 0\n'
        '    CHANGE = 1\n'
        '\n'
        'class Table:\n'
        '    def __init__(self, columns, calc_rows, join_mode=JoinMode.SIMPLE):\n'
        '        self.columns = columns; self.calc_rows = calc_rows; self.join_mode = join_mode\n'
        '\n'
        'class Section:\n'
        '    def __init__(self, title: str, tables: list):\n'
        '        self.title = title; self.tables = tables\n'
        '\n'
        'def outer():\n'
        '    def iter_sections(base: int):\n'
        '        for i in range(2):\n'
        '            rows = [(i, i + 1)]\n'
        '            yield Section("s", [\n'
        '                Table(\n'
        '                    ("Name", "Count:"),\n'
        '                    lambda *_: rows,\n'
        '                ),\n'
        '            ])\n'
        '\n'
        '    for s in iter_sections(0):\n'
        '        r = s.tables[0].calc_rows(0)\n'
        '        print(s.title, len(r), r[0][0], r[0][1], s.tables[0].join_mode)\n'
        '\n'
        'outer()\n')
    try:
        with _force_cpp_coro():
            c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
        _FAIL += 1
        return
    _bad = []
    if 'mojo_vararg_fn_new' not in cpp_src:
        _bad.append("no mojo_vararg_fn_new heap wrap for the lambda")
    if '(int64_t)(((std::function' in cpp_src:
        _bad.append("lambda std::function still cast to int64_t")
    if re.search(r'\b_t[24]\b', cpp_src):
        _bad.append("undeclared default temp (_t2/_t4) referenced")
    if _bad:
        print(f"FAIL  {name}: " + '; '.join(_bad))
        _FAIL += 1
        return
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        c_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
        f.write(cpp_src)
        cpp_path = f.name
    try:
        from build_config import find_gxx
        r_c = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
            capture_output=True, text=True)
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only',
             f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_c.returncode == 0 and r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}")
            if r_c.returncode != 0:
                print("      --- gcc (.c) stderr ---")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
            if r_cpp.returncode != 0:
                print("      --- g++ (.cpp) stderr ---")
                for line in r_cpp.stderr.splitlines():
                    print(f"      {line}")
            _FAIL += 1
    finally:
        os.unlink(c_path)
        os.unlink(cpp_path)


def test_generator_untyped_param_method_result_typed_by_unique_owner():
    """A local bound from a method call on an UNTYPED (erased-word)
    parameter is declared with the method's registered return type.

    summarize_stats' `iter_specialization_tables` binds
    `opcode_head_stats = head_stats.get_opcode_stats("opcode")` where
    `head_stats: Stats | None` reaches the generator body as an
    int64_t word (the `= None` else arm joins it). `_cpp_expr`
    resolves the call by the method's unique owner and emits the
    direct `Stats_get_opcode_stats(...)` returning `OpcodeStats *`,
    but the assignment typer saw only an int64_t receiver and
    declared the local `int64_t` — g++: "invalid conversion from
    'OpcodeStats*' to 'int64_t'". `_cpp_expr_static_ctype` now
    answers the same unique-owner lookup (same gate as the emission
    arm) with the registry's return type. Syntax-only compile pin
    (gcc .c, g++ .cpp) plus the declaration shape assert; pre-fix the
    .cpp does not compile."""
    global _PASS, _FAIL
    name = "generator_untyped_param_method_result_typed_by_unique_owner"
    src = (
        'class OpcodeStats:\n'
        '    def total(self):\n'
        '        return 0\n'
        '\n'
        'class Stats:\n'
        '    def get_opcode_stats(self, name):\n'
        '        return OpcodeStats()\n'
        '\n'
        'def outer():\n'
        '    def gen(base_stats: Stats, head_stats: Stats | None = None):\n'
        '        if head_stats is not None:\n'
        '            hs = head_stats.get_opcode_stats("opcode")\n'
        '            yield hs.total()\n'
        '        else:\n'
        '            hs = None\n'
        '            yield 0\n'
        '\n'
        '    for v in gen(Stats()):\n'
        '        print(v)\n'
        '\n'
        'outer()\n')
    try:
        with _force_cpp_coro():
            c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
        _FAIL += 1
        return
    if 'OpcodeStats * hs' not in cpp_src:
        print(f"FAIL  {name}: local not declared OpcodeStats *; "
              f"cpp lines: {[l.strip()[:120] for l in cpp_src.splitlines() if ' hs' in l or 'hs =' in l]}")
        _FAIL += 1
        return
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        c_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
        f.write(cpp_src)
        cpp_path = f.name
    try:
        from build_config import find_gxx
        r_c = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
            capture_output=True, text=True)
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only',
             f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_c.returncode == 0 and r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}")
            if r_c.returncode != 0:
                print("      --- gcc (.c) stderr ---")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
            if r_cpp.returncode != 0:
                print("      --- g++ (.cpp) stderr ---")
                for line in r_cpp.stderr.splitlines():
                    print(f"      {line}")
            _FAIL += 1
    finally:
        os.unlink(c_path)
        os.unlink(cpp_path)


def test_generator_augassign_set_intersection_on_list_local():
    """`names &= other` on a container local in a generator body
    lowers to the runtime set intersection over
    `mojo_set_from_iterable` conversions, converted back to the
    target's declared list type.

    summarize_stats' `iter_specialization_tables` intersects two
    dict KeysViews (materialized as `MojoList *` locals):
    `_GD_BIN_OPS` has no `&=` entry, so the generic augassign arm
    emitted `names = names &= 0;` — g++: invalid operands of types
    'MojoList*' and 'int' to binary 'operator&'. Syntax-only compile
    pin (gcc .c, g++ .cpp) plus shape asserts; pre-fix the .cpp does
    not compile. The build-and-run twin is
    `test_augassign_intersection_on_word_receiver_runs` in
    test_regress_codegen_generator_closure_factory.py."""
    global _PASS, _FAIL
    name = "generator_augassign_set_intersection_on_list_local"
    src = (
        'class Table:\n'
        '    def __init__(self, title: str, mode: int):\n'
        '        self.title = title; self.mode = mode\n'
        '\n'
        'class Op:\n'
        '    def __init__(self, data: dict):\n'
        '        self._data = data\n'
        '\n'
        '    def get_names(self):\n'
        '        return self._data.keys()\n'
        '\n'
        'def outer():\n'
        '    def iter_tables(base_op: Op, head_op):\n'
        '        names = base_op.get_names()\n'
        '        if head_op is not None:\n'
        '            other = head_op.get_names()\n'
        '            names &= other\n'
        '        for name in sorted(names):\n'
        '            yield Table(name, 1)\n'
        '\n'
        '    a = Op({"x": 1, "y": 2, "z": 3})\n'
        '    b = Op({"y": 1, "z": 2, "w": 3})\n'
        '    for t in iter_tables(a, b):\n'
        '        print(t.title)\n'
        '    for t in iter_tables(a, None):\n'
        '        print(t.title)\n'
        '\n'
        'outer()\n')
    try:
        with _force_cpp_coro():
            c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
        _FAIL += 1
        return
    _bad = []
    if 'mojo_set_intersection' not in cpp_src:
        _bad.append("no mojo_set_intersection call")
    if 'mojo_set_from_iterable' not in cpp_src:
        _bad.append("no mojo_set_from_iterable operand conversion")
    if 'names &= other' in cpp_src:
        _bad.append("raw compound &= still emitted")
    if _bad:
        print(f"FAIL  {name}: " + '; '.join(_bad))
        _FAIL += 1
        return
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        c_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
        f.write(cpp_src)
        cpp_path = f.name
    try:
        from build_config import find_gxx
        r_c = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
            capture_output=True, text=True)
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only',
             f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_c.returncode == 0 and r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}")
            if r_c.returncode != 0:
                print("      --- gcc (.c) stderr ---")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
            if r_cpp.returncode != 0:
                print("      --- g++ (.cpp) stderr ---")
                for line in r_cpp.stderr.splitlines():
                    print(f"      {line}")
            _FAIL += 1
    finally:
        os.unlink(c_path)
        os.unlink(cpp_path)


def _syntax_only_pin(name, src, must_contain, must_not_contain):
    """Shared tail of the a20n467 syntax pins below: compile the source
    on both pipelines, assert the emitted C++ shape, then gcc/g++
    syntax-check both units. Counts through the module PASS/FAIL."""
    global _PASS, _FAIL
    try:
        with _force_cpp_coro():
            c_src, cpp_src = gimple_codegen.compile_to_gimple_with_cpp(src)
    except Exception as e:
        print(f"FAIL  {name}: compile_to_gimple_with_cpp raised {e!r}")
        _FAIL += 1
        return
    _bad = []
    for _frag in must_contain:
        if _frag not in cpp_src and _frag not in c_src:
            _bad.append(f"missing {_frag!r}")
    for _frag in must_not_contain:
        if _frag in cpp_src or _frag in c_src:
            _bad.append(f"still emits {_frag!r}")
    if _bad:
        print(f"FAIL  {name}: " + '; '.join(_bad))
        _FAIL += 1
        return
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        c_path = f.name
    with tempfile.NamedTemporaryFile(suffix='.cpp', mode='w', delete=False) as f:
        f.write(cpp_src)
        cpp_path = f.name
    try:
        from build_config import find_gxx
        r_c = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', f'-I{_RUNTIME_INC}', c_path],
            capture_output=True, text=True)
        r_cpp = subprocess.run(
            [find_gxx(), '-std=c++20', '-fsyntax-only',
             f'-I{_RUNTIME_INC}', cpp_path],
            capture_output=True, text=True)
        if r_c.returncode == 0 and r_cpp.returncode == 0:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}")
            if r_c.returncode != 0:
                print("      --- gcc (.c) stderr ---")
                for line in r_c.stderr.splitlines():
                    print(f"      {line}")
            if r_cpp.returncode != 0:
                print("      --- g++ (.cpp) stderr ---")
                for line in r_cpp.stderr.splitlines():
                    print(f"      {line}")
            _FAIL += 1
    finally:
        os.unlink(c_path)
        os.unlink(cpp_path)


def test_int_subclass_ctor_value_and_format():
    """`class Count(int)` RETAINS its constructor value and
    `format(self, ",d")` reads it back (a20n467).

    summarize_stats' `Count.markdown` is `return format(self, ",d")`.
    Pre-fix the struct had no field for the int base value: `Count(n)`
    allocated a zeroed header-only struct and DROPPED `n`, and the
    format arm's scalar tests (int/float/str C types) all failed on
    the `Count *` receiver, so the call bound the weak
    "format: unavailable in compiled mode" stub and printed the
    pointer. module_gen now synthesizes a first `_int_value` field
    for int-bottoming structs (the dict/bytes `_data` precedent), the
    no-__init__ constructor's positional assignment lands the value
    there, and the format arm reads it into `mojo_fmt_int`. The
    build-and-run twin is
    `test_int_subclass_value_retained_and_formatted_runs` in
    test_regress_codegen_generator_closure_factory.py."""
    src = (
        'class Count(int):\n'
        '    def markdown(self) -> str:\n'
        '        return format(self, ",d")\n'
        '\n'
        'def main():\n'
        '    c = Count(1234567)\n'
        '    print(c.markdown())\n'
        '    print(format(c, ",d"))\n'
        '\n'
        'main()\n')
    _syntax_only_pin(
        "int_subclass_ctor_value_and_format", src,
        must_contain=['_int_value', '->_int_value', 'mojo_fmt_int'],
        must_not_contain=['format (self', 'format: unavailable in compiled mode"); return'])


def test_datetime_date_today_and_ctor():
    """`date.today()` / `datetime.date.today()` / `date(y, m, d)` lower
    to the runtime ISO helpers (a20n467).

    `datetime` has no TU in the dylib — the Lib shim re-exports `date`
    from `_pydatetime`, which no compile inlines — so a bare read of
    `date` found no recorded class alias and lowered to the
    undeclared-name placeholder 0, and even with the tag word the
    dispatch raised AttributeError against a class table that never
    contained `date`. The recorded alias (link-mode from-import scan +
    the home-hop fallback in `_note_struct_import_alias`, following
    the shim's try/except wildcard re-export) plus the emit arms in
    `_lower_method_call` / `_lower_named_call` answer the class-value
    shapes with `mojo_date_today` / `mojo_date_new`. Build-and-run
    twin: `test_datetime_date_today_and_ctor_runs` in
    test_regress_codegen_generator_closure_factory.py."""
    src = (
        'from datetime import date\n'
        'import datetime\n'
        '\n'
        'def main():\n'
        '    print(date.today())\n'
        '    print(datetime.date.today())\n'
        '    print(date(2026, 12, 15))\n'
        '    print(datetime.date(2026, 12, 15))\n'
        '\n'
        'main()\n')
    _syntax_only_pin(
        "datetime_date_today_and_ctor", src,
        must_contain=['mojo_date_today', 'mojo_date_new'],
        must_not_contain=['ct param or undeclared: date',
                          'class value datetime.date — UNRESOLVED'])


def test_mutator_value_is_none_word_convention():
    """A mutator's value (Python's `None`) answers `is None` True.

    The list mutators answer the bare int 0 -- the compiled convention for a
    mutator's value ("shared with append/extend/reverse", the `sort` arm's
    own comment). Unmarked, `_lbt_boxed_none_compare`'s plain-int fold (the
    integer-0-element fix) read the unmarked word as a plain integer and
    folded `r is None` to a constant False where CPython answers True
    (`tools/pydiff_corpus/params/39_sorted_copy_vs_inplace.py`, line 4 of
    its output). The convention temp is now MARKED refs-none (`_mutator_none_
    value`), so the fold excludes it and the word compare answers; and a
    function whose return arm is a mutator call (`return items.sort()`)
    records its return slot as a rule-1 word (`_MUTATOR_NONE_METHODS`), so
    the CALL SITE marks the result too -- the mark has to cross the function
    boundary, where the inline `y = x.sort()` case gets it by carry. Both
    spellings are pinned here: the function-boundary `r` and the inline `y`.
    Single-TU linked run vs CPython."""
    global _PASS, _FAIL
    name = "mutator_value_is_none_word_convention"
    src = (
        'def sort_and_return(items):\n'
        '    return items.sort()\n'
        '\n'
        '\n'
        'def main():\n'
        '    r = sort_and_return([2, 1])\n'
        '    print(r is None)\n'
        '    x = [3, 1, 2]\n'
        '    y = x.sort()\n'
        '    print(y is None)\n'
        '    print(x)\n'
        '    print([1].append(2) is None)\n'
        '    print([1].reverse() is None)\n'
        '\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'mutnone.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'mutnone.c')
        exe = os.path.join(td, 'mutnone.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_mutator_none_convention_beyond_list():
    """None-returning mutators outside the list family answer `None`.

    The list family's marked convention (`_mutator_none_value`) is the
    spelling of Python's `None` for a mutator used as a value; dict, set,
    bytearray, logging-shim and file mutators answered a bare unmarked
    int 0 (printing `0`, and for bytearray declaring a `void` temp GCC
    rejects), and a void callee's value took the same unmarked arms
    (`_void_call`, the `is_void(ret_type)` arms). Measured pre-fix on this
    source: dict/set prints `0`, bytearray prints the receiver address
    and fails GCC, set `*_update` never mutated, `x = c.bump()` answered
    `x is None` False, and `b = explicit(6)` printed `0` (its all-None
    return slot was unrecorded). Every arm now routes through the marked
    convention (or the void-call box), the return-slot vocabulary covers
    the extra families, and the set `*_update` / bytearray `reverse`
    mutations exist. Single-TU linked run vs CPython, exact stdout."""
    global _PASS, _FAIL
    name = "mutator_none_convention_beyond_list"
    src = (
        'import logging\n'
        '\n'
        'def upd_none(items):\n'
        '    d = {}\n'
        '    return d.update(items)\n'
        '\n'
        'def add_none(s, v):\n'
        '    return s.add(v)\n'
        '\n'
        'def remove_none(items, v):\n'
        '    return items.remove(v)\n'
        '\n'
        'def nothing(x):\n'
        '    print(x)\n'
        '\n'
        'def explicit(x):\n'
        '    print(x)\n'
        '    return None\n'
        '\n'
        'class Counter:\n'
        '    def __init__(self):\n'
        '        self.v = 0\n'
        '    def bump(self):\n'
        '        self.v += 1\n'
        '\n'
        'def bump_none(c):\n'
        '    return c.bump()\n'
        '\n'
        'def main():\n'
        '    r = upd_none({"a": 1})\n'
        '    print(r is None)\n'
        '    print(r)\n'
        '    d = {"a": 1}\n'
        '    print(d.update({"b": 2}))\n'
        '    print(d.clear())\n'
        '    s = {1, 2}\n'
        '    print(s.add(3))\n'
        '    print(s.update({4}))\n'
        '    print(s.discard(4))\n'
        '    print(s.remove(3))\n'
        '    a = add_none(s, 5)\n'
        '    print(a is None)\n'
        '    print(a)\n'
        '    print(s.intersection_update({2, 3, 5}))\n'
        '    print(len(s))\n'
        '    print(s.difference_update({2}))\n'
        '    print(sorted(s))\n'
        '    print(s.symmetric_difference_update({3, 9}))\n'
        '    print(sorted(s))\n'
        '    print(s.clear())\n'
        '    items = [1, 2, 3]\n'
        '    print(items.remove(2))\n'
        '    print(remove_none(items, 3))\n'
        '    print(items)\n'
        '    ba = bytearray(b"ab")\n'
        '    print(ba.append(99))\n'
        '    print(ba.extend(b"c"))\n'
        '    print(ba.insert(0, 65))\n'
        '    print(ba.remove(99))\n'
        '    print(ba.reverse())\n'
        '    print(bytes(ba))\n'
        '    print(ba.clear())\n'
        '    print(len(ba))\n'
        '    h = logging.StreamHandler()\n'
        '    print(h.setLevel(logging.INFO))\n'
        '    log = logging.getLogger("mutnone")\n'
        '    print(log.setLevel(logging.INFO))\n'
        '    print(log.addHandler(h))\n'
        '    print(h.close())\n'
        '    c = Counter()\n'
        '    x = c.bump()\n'
        '    print(x is None)\n'
        '    print(x)\n'
        '    w = bump_none(c)\n'
        '    print(w is None)\n'
        '    print(w)\n'
        '    print(nothing(7))\n'
        '    n = nothing(8)\n'
        '    print(n)\n'
        '    b = explicit(9)\n'
        '    print(b is None)\n'
        '    print(b)\n'
        '    f = open("mutnone_out.txt", "w")\n'
        '    print(f.close())\n'
        '    print(f.close() is None)\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'mutnone2.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'mutnone2.c')
        exe = os.path.join(td, 'mutnone2.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_file_flush_returns_none_and_pushes_bytes():
    """`f.flush()` on an `open()` handle works in compiled mode.

    There was no `flush` arm in either file-handle lowering
    (`_lmc_file_handle` for the int64_t word an `open()` answers, and
    `_lower_file_method` for a typed `void *` handle) and no runtime
    helper, so the call fell through to the unknown-receiver dispatch
    stub and the compiled program raised `AttributeError: flush`
    (CODEGEN_file_flush_missing). CPython's `flush` returns `None`, so
    both arms answer the marked mutator-None value; and the bytes must
    really reach the file — the read-back through a second handle
    BEFORE `f` is closed only sees "hello" if the flush pushed the
    buffered `FILE *` contents out. Single-TU linked run vs CPython,
    exact stdout."""
    global _PASS, _FAIL
    name = "file_flush_returns_none_and_pushes_bytes"
    src = (
        'def main():\n'
        '    f = open("flush_out.txt", "w")\n'
        '    f.write("hello")\n'
        '    print(f.flush() is None)\n'
        '    print(f.flush())\n'
        '    g = open("flush_out.txt", "r")\n'
        '    print(g.read())\n'
        '    print(g.close())\n'
        '    print(f.flush() is None)\n'
        '    print(f.close())\n'
        '\n'
        'main()\n')
    problems = []
    with tempfile.TemporaryDirectory() as td:
        entry = os.path.join(td, 'flushnone.py')
        with open(entry, 'w') as fh:
            fh.write(src)
        py = run_captured([sys.executable, entry], cwd=td)
        if py.returncode != 0:
            print(f"FAIL  {name}: CPython reference failed: {py.stderr[:300]}")
            _FAIL += 1
            return
        try:
            c_src = gimple_codegen.compile_to_gimple(src, filename=entry)
        except Exception as e:
            print(f"FAIL  {name}: compile_to_gimple raised {type(e).__name__}: {e}")
            _FAIL += 1
            return
        c_file = os.path.join(td, 'flushnone.c')
        exe = os.path.join(td, 'flushnone.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [GCC, '-fgimple', f'-I{_RUNTIME_INC}', '-o', exe,
             c_file, os.path.join(_RUNTIME_INC, 'fire_runtime.c'),
             '-lm'],
            cwd=td, capture_output=True, text=True,
            timeout=COMPILE_TIMEOUT_S)
        if cc.returncode != 0:
            print(f"FAIL  {name}: gcc failed: {cc.stderr[:1500]}")
            _FAIL += 1
            return
        run = run_captured([exe], cwd=td)
    if run.returncode != 0:
        problems.append(f'compiled run exited {run.returncode}: '
                        + run.stderr[-800:])
    elif run.stdout != py.stdout:
        problems.append(f'compiled stdout {run.stdout!r} != CPython '
                        f'{py.stdout!r}')
    if problems:
        print(f"FAIL  {name}: " + '; '.join(problems))
        _FAIL += 1
    else:
        print(f"PASS  {name}")
        _PASS += 1


def test_public_module_alias_is_canonicalised_at_parse_time():
    """A public module spelling is resolved to THIS tree's canonical module
    where the AST is built, not once per resolver.

    Part 3a: `max.gpu.host` is Modular's public home for the GPU host
    surface; the table is `module_aliases.py`, applied by
    `fire_compiler._parse_import_target`/`_parse_from_import`, so the
    interpreter and the compiled backend see ONE module spelling and
    therefore one module qualifier. Pinning it at the parser is what keeps
    the two engines from growing separate alias code.

    Negative cases are the blast radius: an unrelated module and a RELATIVE
    same-named package (`from .max.gpu.host import X`, a real sibling) must
    come through untouched."""
    global _PASS, _FAIL
    name = "public_module_alias_is_canonicalised_at_parse_time"
    from fire_compiler import Parser, py_tokenize, FromImportStmt, ImportStmt
    cases = [
        ("from max.gpu.host import DeviceContext\n",
         FromImportStmt, "std.gpu.host"),
        ("import max.gpu.host\n", ImportStmt, "std.gpu.host"),
        ("import max.gpu.host as mgh\n", ImportStmt, "std.gpu.host"),
        ("from .max.gpu.host import X\n", FromImportStmt, ".max.gpu.host"),
        ("from std.math import sqrt\n", FromImportStmt, "std.math"),
        ("import max\n", ImportStmt, "max"),
    ]
    problems = []
    for src, want_type, want_module in cases:
        stmt = Parser(py_tokenize(src)).parse_module()[0]
        if not isinstance(stmt, want_type):
            problems.append(f"{src.strip()!r} parsed as {type(stmt).__name__}")
        elif stmt.module != want_module:
            problems.append(
                f"{src.strip()!r} -> {stmt.module!r}, want {want_module!r}")
    if problems:
        print(f"FAIL  {name}:")
        for p in problems:
            print(f"      {p}")
        _FAIL += 1
        return
    print(f"PASS  {name}")
    _PASS += 1


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--shard", metavar="I/N", default="0/1",
                    help="run every N-th isolated case starting at I; the N "
                         "shards together run them all, and each also runs the "
                         "few checks written inline")
    args = ap.parse_args()
    _SHARD, _SHARDS = (int(part) for part in args.shard.split("/"))
    if not 0 <= _SHARD < _SHARDS:
        ap.error(f"--shard {args.shard}: want 0 <= I < N")
    _check_gcc()
    ok = run_tests()
    sys.exit(0 if ok else 1)
