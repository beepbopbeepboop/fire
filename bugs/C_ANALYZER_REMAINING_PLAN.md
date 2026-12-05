# c-analyzer: remaining work, split into independently-implementable parts

**Status:** implementation in progress. Parts 1, 2, 3, 5, 7 landed (see
commit log); Part 8 is verify-and-close; Part 6 (contextlib async/coroutine
codegen) **not started**; Part 4's IndexError fixture bug patched
(`commands=COMMANDS` in `.tmp/ca/c_analyzer/__main__.py`) and rebuild, but
the rebuilt binary now stops on the dict-vs-list container-parameter typing
gap in `c_common.scriptutil.add_commands_cli`'s `commands` param.

**Landed so far (this session, all committed, each with its own commit):**

- **Part 1** — a `None` default on a WORD parameter now pads to a boxed None
  (`mojo_box_none()`) instead of the integer 0 (`mojo/middle/calls_shared.py::_default_expr_to_pair`, commit
  `bf007001f`). `read_table`'s `_normalize_fix_read(fix)` then sees `fix is None`, so the c-analyzer
  consumer `test_gimple_tables_consumer_link` passes.
- **Part 2** — C++ compilation fixes (`cf871115a`, `448524331`): convert `int64_t` to
  `char*` in `_MojoCppExc` raise (`_cpp_raise_stmt`) and fix loop-variable scope in
  `match_filter_forward` (`_cpf_list_iter_cursor`, `_cpf_named_target_iter_expr`,
  `_iter_list_expr`); no link_inline_module.cpp errors; `py_compile` OK.
- **Part 3** — `set()` no-arg inside a compiled generator/coroutine body
  now lowers to `mojo_set_new ()` (`mojo/backend_gimple/cpp_core.py`,
  commit `8a45c0870`). Previously fell through to the generic
  unresolved-callee refusal.
- **Part 5** — reused local first bound to a string then to a KNOWN STRUCT
  value is reconciled to the known-struct pointer type instead of
  `char *` (`mojo/middle/resolve_shared.py::_infer_local_var_types_core`,
  commit `68e064cfb`). = bug-doc **Issue 2**.
- **Part 7** — `_gmp_pre_register_inline_module_names` now chooses the
  MOST-QUALIFIED spelling as the canonical name per abspath (not
  `.`-relative, not bare basename) and seeds all derived keys to it, then
  remaps the compile loop. Re-entry-safe (same-file + spelling-stability
  checks), so it avoids the earlier 160 s-timeout hazard
  (`mojo/backend_gimple/module_gen.py`, commit `569f3f6b9`).
- runtime: `mojo_raise` now prints a backtrace on unhandled exceptions
  (`runtime/fire_runtime.c`, commit `ccb3bcd4c`) — debugging aid.

**Base:** the c-analyzer **LINKING is solved**. Committed and verified:
- `_logging_Printer___init__` / `_logging_Printer_info` → cleared
  (`_materialize_imported_struct`, `f3f614a68`);
- `_c_common_tables_read_table_55d2ea` → cleared
  (`_gmp_refuse_or_stub_generators`, `b9b72d68c`);
- `_c_common_tables_parse_table_57bf70` / `_match_filter_forward_2dbb98` →
  cleared (caller-side WEAK stub + shared `_unsupported_generator_names`,
  `fc35a24`);
- `--dump-full` `gpu_target` `TypeError`, `cf871115a`.

`fire.py build` of `.tmp/ca/c_analyzer/__main__.py` (and a clean official
`Tools/c-analyzer` copy, fresh cache) now exits 0 and produces a binary;
no `ld` undefined symbol, no `-Wint-conversion`. See
`bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`.

**Everything below is what remains, i.e. linking now succeeds but runtime
still fails, plus separable type/async/module issues.** Each `##`-named
**part** is a self-contained unit: it says what to do, exact files/functions,
ordering, interfaces, and the tests that prove it, so a round can execute it
without re-investigating. Land parts independently; **one commit per part**;
re-run the shared gate at the end of every part.

## Shared verification gate (every part)

1. `python3 -m py_compile <touched files>`.
2. **stdlib-syntax** `python3 compile_stdlib.py` → `FAILED: 0 (0 expected, 0
   unexpected)`, `Refusals: 0`, exit 0.
3. **stdlib-dylib** `python3 build_stdlib_dylib.py` → exit 0; **`skip <module>:`
   count not increased**; `0 misresolved` / `0 undefined`.
4. targeted quick test(s) named in the part + `test_gimple_generator_runner.py`
   A/B vs. base `cf871115a` (same 501/13-pre-existing) where generators are
   touched.
5. `python3 tools/dangling_doc_refs.py --ratchet` clean.
6. c-analyzer repro named in the part, **twice** (this closure is known
   run-to-run nondeterministic; see `_ambient`/module-compile-order notes in
   the bug doc).

## Parts

- **`bugs/C_ANALYZER_PART1_read_table_runtime.md`** — `read_table` consumer
  (and c-analyzer) links but the stubbed generator prints `unavailable in
  compiled mode` and returns 0 at runtime. Reuse the proven `_mojogen_*`
  compiled unit. **Highest priority.**
- **`bugs/C_ANALYZER_PART2_parse_table_filter_forward_runtime.md`** —
  `parse_table` + `match_filter_forward` are LINK-fixed but still runtime
  stubs. Reuse same machinery once Part 1 lands.
- **`bugs/C_ANALYZER_PART3_filter_forward_set_eligibility.md`** —
  `filter_forward` `_UnsupportedGeneratorShape: set(...)`; make it
  cpp-eligible (or `set()` supported in compiled generators).
- **`bugs/C_ANALYZER_PART4_runtime_crash_pprint.md`** — built c-analyzer
  crashes at runtime (`IndexError` on `.tmp/ca`; `AttributeError: pprint`
  seen); separate from linking. IndexError root cause = corpus fixture bug
  (`commands={k: v[1] for k, v in COMMANDS.items()}` → `commands=COMMANDS`;
  CPython raises `ValueError` on any argv); patched `.tmp/ca`, rebuild, but
  now stops at dict-vs-list container-parameter typing for `add_commands_cli`'s
  `commands` param (`TypeError: object is not iterable`).
- **`bugs/C_ANALYZER_PART5_parent_typing.md`** — reused local `parent`
  typed `char *` vs struct (`_infer_local_var_types_core` /
  `TypeLattice.join_all`). (= bug-doc **Issue 2**.)
- **`bugs/C_ANALYZER_PART6_contextlib_async.md`** — contextlib async /
  coroutine codegen in `mojo/backend_gimple/cpp_async.py`. (= **Issue 4**.)
  **NOT started**; large feature-sized scope; explicit "not fixed."
- **`bugs/C_ANALYZER_PART7_module_name_canonicalization.md`** — canonical
  name for a file reached under multiple spellings; most-qualified wins;
  known hang hazard. (bug-doc module-name section.)
- **`bugs/C_ANALYZER_PART8_anonymous_names.md`** — `anonymous_names`
  (= **Issue 3**); stale/not applicable; **verify-and-close** (nm confirmed
  no undefined `anonymous_names` symbol; defined in current builds).

## Ordering

Parts are independent; recommended order 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8.
Part 1 first because 2 and 4's read_table half depend on it. Part 3
strengthens Part 2 but isn't strictly required for the link fixes (already
landed) — it's required for **runtime**. Parts 5–8 don't depend on the
runtime parts. One part per round/commit; do not batch (matches repo
"Bug rounds" rules).

## Not in scope here (already fixed; don't re-litigate)

Link-symbol matching for `read_table`/`parse_table`/`match_filter_forward`
is done. `read_table` being *linked* is not the same as `read_table`
*running*; that is Part 1, not a re-open of the link fix.

## Honest unknowns (to resolve inside the relevant part, not assumed)

- exact `_cpp_refusal_reasons['read_table']` / `['filter_forward']` string
  in the **consumer** closure (Part 1 step 1 / Part 3).
- which unit `sym_info['module']` resolves to for `match_filter_forward`
  (`.match` vs `c_analyzer.match`) at runtime (Part 2).
- `TypeLattice.join_all` short-circuit exact behavior for `parent` (Part 5).
- full extent of Issue 4 in `cpp_async.py` (Part 6; `frame.f_locals` /
  `f_settrace` refusal is known; rest unmeasured).
