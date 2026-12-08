# c-analyzer: remaining work, split into independently-implementable parts

**Status:** the c-analyzer's own codegen work is **complete**. Parts 1, 2,
3, 4, 5, 7, 8 landed (see commit log). Part 6 was measured and **closed as
not-applicable** to this bug (2026-12-05): the c-analyzer contains zero
`async def`/`await`/`asynccontextmanager`/`contextvars`/`f_locals`/
`f_settrace`, and its only contextlib use is the sync
`@contextlib.contextmanager`, which is verified working end to end. The
`MojoGenerator` async cluster that Part named was a real but unrelated
defect, and it is **fixed** (commit `61cb7b6a6`: the opaque coroutine
typedefs now precede the module globals struct; the generator runner went
from 501/13 to 510/4). The only remaining end-to-end blocker is the
stdlib-closure feature project, now recorded in
`bugs/hard/CODEGEN_python_stdlib_closure_compilation.md`.

**End-to-end state (2026-12-05):** the linked c-analyzer binary now gets
all the way to `parse_args` and stops there with the honest
`NotImplementedError: argparse.ArgumentParser: module 'argparse' is not
compiled into this binary`. No Python stdlib module is compiled into the
binary at all, so the remaining end-to-end blocker is that feature gap,
not one of the codegen parts below. The same binary built from the REAL
CPython checkout (`.tmp/out/cam_real`, whose entry is under
`/Users/mrs/net/Python-3.14.6/Tools/`, the one location where
`cpython_lib_root` can see `Lib/`) reaches the stdlib closure with **zero
errors in any c-analyzer module** and 158 refusals in stdlib modules
(`random`, `runpy`, `http.client`, `email.*`, `tarfile`, `multiprocessing.*`,
`asyncio.*`, ...), and did not finish inside 50 minutes. That is the
feature project, not a c-analyzer codegen bug.

**Landed so far (all committed, each with its own commit):**

- **Part 1** — a `None` default on a WORD parameter now pads to a boxed None
  (`mojo_box_none()`) instead of the integer 0 (`mojo/middle/calls_shared.py::_default_expr_to_pair`, commit
  `bf007001f`). `read_table`'s `_normalize_fix_read(fix)` then sees `fix is None`, so the c-analyzer
  consumer `test_gimple_tables_consumer_link` passes: `read_table` is
  routed to the compiled `_mojogen_*` unit and yields the TSV rows
  (`('1', '2')` / `('3', '4')`), matching CPython. Part 1 bug doc
  deleted.
- **Part 2** — C++ compilation fixes (`cf871115a`, `448524331`): convert `int64_t` to
  `char*` in `_MojoCppExc` raise (`_cpp_raise_stmt`) and fix loop-variable scope in
  `match_filter_forward` (`_cpf_list_iter_cursor`, `_cpf_named_target_iter_expr`,
  `_iter_list_expr`); no link_inline_module.cpp errors; `py_compile` OK.
  Runtime confirmed via Part 1's cross-module generator routing + Part 3's
  `set()` support: `parse_table(['a\tb','1\t2'], '\t')` yields
  `('a','b')`/`('1','2')` matching CPython, and `filter_forward([])` (both
  `markpublic=True` and default) runs through the compiled `_mojogen_*`
  unit. Tests added: `test_parse_table_consumer_runtime.py`,
  `test_filter_forward_consumer_runtime.py`. Part 2 bug doc deleted.
- **Part 3** — `set()` no-arg inside a compiled generator/coroutine body now lowers to `mojo_set_new ()` (`mojo/backend_gimple/cpp_core.py`, commit `8a45c0870`). Previously fell through to the generic unresolved-callee refusal.
- **Part 4** — dict-vs-list inference for `add_commands_cli`'s `commands` param fixed (`mojo/middle/infra_infer.py`, commit `cb530fd83`). Loop target names (plain `str` case) now added to `str_vars` so `commands[cmdname]` is recognized as string-key subscript → `commands` inferred `MojoDict *` not `MojoList *`. cam1 binary proceeds past `add_commands_cli`.
- **Part 5** — reused local first bound to a string then to a KNOWN STRUCT value is reconciled to the known-struct pointer type instead of `char *` (`mojo/middle/resolve_shared.py::_infer_local_var_types_core`, commit `68e064cfb`). = bug-doc **Issue 2**.
- **Part 7** — `_gmp_pre_register_inline_module_names` now chooses the MOST-QUALIFIED spelling as the canonical name per abspath (not `.`-relative, not bare basename) and seeds all derived keys to it, then remaps the compile loop. Re-entry-safe (same-file + spelling-stability checks), so it avoids the earlier 160 s-timeout hazard (`mojo/backend_gimple/module_gen.py`, commit `569f3f6b9`). Dead-code cleanup: removed the two helpers `_gmp_module_dotted_package_name` / `_gmp_canon_remap_target` left behind by an abandoned stash (never called; the inline canonicalization is the landed implementation).
- **Part 8** — verified close; no runtime issues. Anonymous names struct member generation works; `nm .tmp/out/cam1` shows defined `_parser_anonymous_names` T-symbols.
- **Runtime marker wall (2026-12-05)** — `_gmp_compile_imports` marked every ATTEMPTED module name in `_compiled_modules` before `_compile_imported_module` could report "no source found", so `_uncompiled_module_marker` read a Python stdlib module (`argparse`) as compiled and silently stubbed `argparse.ArgumentParser(...)` to the receiver (0); the downstream `parser.add_argument(...)` then died with an unexplained `AttributeError`. The name is now discarded when nothing was emitted and no candidate source exists (only the no-source case: `.mojoc` artifacts and rolled-back failures resolved a real file). New `test_link_mode.py::test_uncompiled_module_marker_raises_from_a_sibling_module` pins it. cam1 now exits 1 with the named `NotImplementedError: argparse.ArgumentParser: module 'argparse' is not compiled into this binary` at `parse_args` — the true remaining wall is that no Python stdlib module is compiled into the binary (a feature gap, not a link/codegen bug).
- runtime: `mojo_raise` now prints a backtrace on unhandled exceptions (`runtime/fire_runtime.c`, commit `ccb3bcd4c`) — debugging aid.
- **Parse wall (2026-12-05)** — the PEP 765 `finally` check refused legal source: a `break`/`continue` whose target loop is opened INSIDE the `finally` (real: CPython 3.14.6's `Lib/shutil.py:727`, `Lib/asyncio/locks.py:285`). `Parser._loop_depth` plus a third element on `_try_finally_stack` now refuses only jumps that leave the finally, and `_parse_funcdef` clears both around a nested body so a `return` in a nested `def` is legal. A parse sweep of all 595 `.py` files under CPython 3.14.6's `Lib/` went from 2 failures to 0; `test_new_syntax_parsing.py::test_pep765_finally_loop_nesting` pins it. Also: the reproduction that can see the stdlib is a build of the entry from the REAL CPython checkout (`.tmp/ca` is under this repo, whose `Lib/` has no `os.py`, so `cpython_lib_root` can never find one there).

## Shared verification gate (every part)

1. `python3 -m py_compile <touched files>`.
2. **stdlib-syntax** `python3 compile_stdlib.py` → baseline **`PASSED: 580`,
   FAILED: 30 (0 expected, 30 unexpected)**. The `U` count must not increase
   (the 30 are pre-existing, which is why the script itself exits 1); a
   `skip <module>:` line is not this step's verdict.
3. **stdlib-dylib** `python3 build_stdlib_dylib.py` → exit 0; **`skip <module>:` count not increased** (baseline 16); `0 misresolved` / `0 undefined`.
4. targeted quick test(s) named in the part + `test_gimple_generator_runner.py` A/B vs. base `cf871115a` (same 501/13-pre-existing) where generators are touched.
5. `python3 tools/dangling_doc_refs.py --ratchet` clean.
6. c-analyzer repro named in the part, **twice** (this closure is known run-to-run nondeterministic; see `_ambient`/module-compile-order notes in the bug doc).

## Parts remaining

- **None of the c-analyzer's own codegen parts**, and no c-analyzer codegen
  doc in the queue. Part 6 was measured and closed as not-applicable (its
  async-cluster observation is obsolete: that cluster is fixed).
- The remaining end-to-end blocker is a feature project outside this doc's
  scope: compile CPython's `Lib/` (or provide a compiled `argparse`), with
  158 module refusals measured on the real-checkout build. Its own doc is
  `bugs/hard/CODEGEN_python_stdlib_closure_compilation.md`.