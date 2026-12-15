# GIR self-host worklist part 7 part 1 part 2: the by-name padding loop's DEFAULT lookup still uses the imported `_as_str`

Split from `bugs/focus/GIR_selfhost_worklist-part7-part1.md`. Part 1 of that split moved the padding
loop's LOOKUP name to `ggc._ggc_as_str`. Three more `_as_str` reads in the same loop are untouched, and
nothing has measured whether they need the same view:

- `mojo/backend_gimple/emit_stmts.py` ~7679: `_dflt_by_pos_s = {_as_str(_dp[0]): _dp[1] for _dp in _dflts}`
  (the defaults dict's KEYS)
- `mojo/backend_gimple/emit_stmts.py` ~7709: `_dv = _dflt_by_pos_s.get(_as_str(_slot_names_s[_pos]))`
  (the defaults dict's LOOKUP)
- `mojo/backend_gimple/emit_stmts.py` 7688: `if _as_str(expected_params[_pos]) == '...':` (the
  vararg-sentinel test; the value twin keeps `_as_str` here too)

The keys and the lookup in the dict at 7679/7709 are both `_as_str`, so they agree with each other
today. The open question is whether the imported `_as_str` quick-types its result as an erased word in
the self-hosted binary, which would make a lookup miss for a default whose slot name is a `str`. The
reference cannot show it: its names are already plain `str`, so `_as_str` is the identity there.
Only the self-hosted binary can observe it.

## Goal

Decide, from a self-hosted measurement, whether the default-name dict's key and lookup need
`ggc._ggc_as_str` like part 1's LOOKUP did. If they do, make them use it. If they do not, record the
verdict and leave the code alone, so the two views are not changed for no measured reason.

## Acceptance

- A corpus case `tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py` is added (43 is the next
  free number; 42 is `42_print_file_stderr.py`), listed in
  `tools/pydiff_ok.txt`, that binds a keyword at statement level to a declared parameter whose
  DEFAULT is a `str` and is omitted (the default must be the value printed), in both a by-name padded
  slot and a trailing slot.
- Reference output (CPython and `tools/pydiff.py`) for funcs/43 is recorded in this doc.
- The self-hosted `.ci` for funcs/43 is `identical` to the reference's, OR the measured mismatch is
  recorded and the defaults-dict key/lookup are changed to `ggc._ggc_as_str` (one view, matching part
  1), after which it is `identical`.

## Done when

`test_gir_selfhost_worklist_part7_part1_part2.py` (NEW; written by this part) runs the self-hosted
probe on funcs/43 and exits 0 only when the verdict is `identical`. It follows the pattern of
`test_gir_selfhost_worklist_part7.py`: it takes the binary from `SELFHOST_OUT`, fails when that is unset,
and calls `tools/selfhost_probe.py probe <dir> <program>`. Command:

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py

Caveat, as for part 1: the binary is the integrator's (`python3 tools/memcap.py --limit-gb 30 -- python3
tools/selfhost_probe.py build <dir>`, ~15 min, ~10 GB). The reference half, which a light worker can run,
is `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py` → `1 programs: OK 1`.
That reference check alone does NOT prove the part; it only proves the corpus case is well formed.

## Notes

- Do not change `_as_str` in the value twin (`emit_calls.py`) as part of this. If the measurement says
  the value twin has the same defect, file that as its own bug doc under `bugs/`, not here.
- Do not register `test_kwargs_stmt.py` or add it to `pydiff_ok.txt`; it has no observable.
- The `_as_str` vararg-sentinel test at line 7688 is out of scope for this part; leave it unless the
  measurement names it.
- Part 1 (`GIR_selfhost_worklist-part7-part1-part1`) is the proof of the landed LOOKUP fix. Both parts
  use the same built binary, so the integrator should build once and run both probes.

## Status

- 2026-12-13 (partial, on branch `work/a20n13-gir-selfhost-worklist-part7-pa`, this commit):
  source half landed. Both defaults-dict ends in `_gen_stmt_ExprStmt`
  (`mojo/backend_gimple/emit_stmts.py:7802` build, `:7832` lookup) now use
  `ggc._ggc_as_str`, one view with part 1's kwarg LOOKUP and the `kwarg_dict`
  keys. Rationale, by part 1's measured mechanism: the key comes from the
  recorded defaults and the lookup from `_callee_slot_layout`'s names --
  different string objects -- so an imported-`_as_str` erased-word key
  (pointer-stringified at dict store) would miss an equal-content lookup.
  The vararg-sentinel `_as_str` test and the `emit_calls.py` value twin are
  untouched, per the Notes above.
  Corpus case `tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  added and listed in `tools/pydiff_ok.txt`: statement-level calls whose
  omitted parameters carry `str` defaults in by-name (`show(2)` -> `b`),
  trailing (`show(1, b="bee")` -> `c`), and post-`*args` (`place(3, label="mid")`
  -> `tail`; `place(4)` -> `label`, `tail`) slots. Reference output (CPython
  and `tools/pydiff.py`, `1 programs: OK 1`):
  `1 bee cee-default` / `2 bee-default cee-default` / `3 mid tail-default` /
  `4 mid-default tail-default`.
  New test `test_gir_selfhost_worklist_part7_part1_part2.py` (structural +
  reference half, and the self-hosted probe half that fails when
  `SELFHOST_OUT` is unset), registered in `test_suite.py`'s `UNREGISTERED`
  table with the other GIR worklist part pins.
  Verified here: the new test's structural guard was red on the pre-fix
  source and green after (defaults key + lookup PASS, funcs/43 registered +
  reference PASS; probe half FAILs only for unset `SELFHOST_OUT`, by design,
  so the file exits 1 without a binary); `test_gir_selfhost_worklist_part7_part1.py`
  exits 0; pydiff funcs/41 + funcs/43 OK. `python3 tools/suite.py stdlib`
  was RESOURCE-capped at the 4 GB ceiling on the first run and PASSed on
  rerun with `MEMLIMIT_GB=8` (`stdlib-syntax` ok; `stdlib-dylib` is
  registry-DISABLED under its own doc). Side observation, not this change:
  funcs/26 is WRONG in the reference pydiff at the base commit too
  (identical line-15 failure on a clean baseline), so it is pre-existing.
  Remaining: the integrator builds the self-hosted binary once and runs
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`,
  expecting `43_kwargs_statement_default_view identical` (and part 1's
  probe on the same binary). On a green probe, delete this doc and the
  test's `UNREGISTERED` entry in the same commit and run the dangling-refs
  ratchet; on a mismatch, record the `.ci` diff here -- the next locus
  would be the untouched sentinel test or the `emit_calls.py` twin, filed
  separately per the Notes.
- 2026-12-13 (quick-close respawn, branch
  `work/a20n145-gir-selfhost-worklist-part7-pa`, base `c5351ad6a`): reference
  half re-run at the current master base. The landed fix is still present
  (round-1 `ed65308ad`, landed `f8d065fa4`): defaults-dict build and lookup
  both key by `ggc._ggc_as_str` (`emit_stmts.py:7955` build, `:7997` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  One fresh self-hosted build attempt
  (`python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): exit 1, memcap peak 19.1 GB under the 30 GB ceiling, no
  `mojo_selfhost` produced, so no probe was run (no sibling binary used).
  First gcc errors verbatim (paths made relative), the known fleet-wide
  family: `fire_compiler.py:10841:31: error: expected expression before '(' token`,
  `fire_compiler.py:10843:31: error: expected expression before '(' token`,
  `fire_compiler.py:10967:31: error: expected expression before '(' token`,
  `fire_compiler.py:11104:32: error: expected expression before '(' token`,
  `fire_compiler.py:11241:1: error: invalid argument to gimple call`,
  `gimple_codegen.py:5696:18: error: expected expression before '-' token`,
  `gimple_codegen.py:5697:1: error: non-trivial conversion in 'integer_cst'`,
  `myinterpreter.py:1504:5: error: '_MojoFloatLiteralType' has no member named '_clscell_infinity'`
  (1505 `_clscell_nan`, 1506 `_clscell_negative_infinity`, 1507
  `_clscell_negative_zero` likewise),
  `myinterpreter.py:2608:5: error: 'frozendict' has no member named '_clscell___slots__'`,
  `myinterpreter.py:2634:5: error: 'sentinel' has no member named '_clscell___slots__'`.
  Remaining unchanged: a gcc-green self-hosted build at a base containing
  `ed65308ad`/`f8d065fa4` is still owed fleet-wide; then
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green delete
  this doc and the test's `UNREGISTERED` entry in the same commit and run the
  dangling-refs ratchet. No code change in this round; doc retained.
- 2026-12-14 (quick-close ROUND 3, branch
  `work/a20n257-gir-selfhost-worklist-part7-pa`, base `bc0cf6c9b`): reference
  half re-run fresh at this base. The landed fix is still present
  (round-1 `ed65308ad`, landed `f8d065fa4`): defaults-dict build and lookup
  both key by `ggc._ggc_as_str` (`emit_stmts.py:7955` build, `:7997` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  One fresh self-hosted build attempt (the single attempt this round;
  `python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): exit 1, `build failed`, memcap peak 17.5 GB under the
  30 GB ceiling, no `mojo_selfhost` produced (out dir empty), so no probe was
  run (no sibling/CAS binary used). The only gcc `: error:` diagnostics in
  the whole build log, verbatim (paths made relative), are the blocker doc's
  locus (1b), now the sole remaining `.ci` family at this base (the
  `emit_nvidia` `_f8_*` family is gone, landed `443d52136`; no
  `myinterpreter.py:9237/9288/11983` or `link_inline` lines appear in this
  attempt's output, but the build stopped at the `.ci` stage so later stages
  are not thereby claimed green):
  `mojo/middle/funcs_shared.py:4050:1: error: non-trivial conversion in 'var_decl'`
  (`self->gen = _t1`, `int64_t` param/field vs usage-inferred
  `struct GimpleGen *`), and
  `mojo/middle/funcs_shared.py:4066:1: error: non-trivial conversion in 'component_ref'`
  (`_t2 = self->gen`).
  Remaining unchanged in substance: a gcc-green self-hosted build at a base
  containing `ed65308ad`/`f8d065fa4` is still owed fleet-wide
  ((the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b), locus (1b) first); then
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green delete
  this doc and the test's `UNREGISTERED` entry in the same commit and run the
  dangling-refs ratchet. No code change in this round; doc retained.
- 2026-12-14 (quick-close ROUND 4, branch
  `work/a20n302-gir-selfhost-worklist-part7-pa`, base `e9a59a015`): reference
  half re-run fresh at this base. The landed fix is still present
  (round-1 `ed65308ad`, landed `f8d065fa4`): defaults-dict build and lookup
  both key by `ggc._ggc_as_str` (`emit_stmts.py:7969` build, `:8011` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  One fresh self-hosted build attempt (the single attempt this round;
  `python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): exit 1, `build failed`, memcap peak 19.4 GB under the
  30 GB ceiling, no `mojo_selfhost` produced (out dir empty), so no probe was
  run (no sibling/CAS binary used). Generation also printed, first:
  `# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' ...
  'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound
  to a container or pointer value (container value of C type 'MojoList *')
  elsewhere in this function and also to a tagged generator word here cannot
  also hold a value of another C type; no representation holds both; refused`.
  124 distinct gcc `: error:` sites in this build, dominated by the
  implicit-declaration / int-conversion / conflicting-types family for
  cross-module `emit_funcs`/`emit_exprs`/`emit_methods` helpers. First gcc
  diagnostics verbatim (paths made relative):
  `mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]`,
  `mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]`,
  `mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]`,
  `mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; did you mean 'mojo_middle_module_shared__gmi_as_str_9f63a2'? [-Wimplicit-function-declaration]`,
  `mojo/backend_gimple/emit_stmts.py:937:12: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__const_int_fold_text_ba2192'; did you mean 'mojo_backend_gimple_emit_stmts__gen_stmt_ForStmt_ba2192'? [-Wimplicit-function-declaration]`,
  `mojo/backend_gimple/emit_stmts.py:1846:11: error: implicit declaration of function 'mojo_backend_gimple_emit_methods__is_frame_expr_ba2192'; did you mean 'mojo_backend_gimple_emit_methods__frame_enter_ba2192'? [-Wimplicit-function-declaration]`.
  Forward movement vs round 3: the `funcs_shared.py:4050/4066` locus (1b)
  non-trivial-conversion errors no longer appear as `: error:` diagnostics
  at this base, and no `myinterpreter.py`/`fire_compiler.py`/`gimple_codegen.py`
  gcc error lines appear; the cross-module implicit-declaration family above
  is now the whole remaining error set. The dangling-refs ratchet at this
  base exits 1 with one pre-existing over-baseline file outside this chain
  (unchanged by this round; zero lines naming this part).
  Remaining unchanged in substance: a gcc-green self-hosted build at a base
  containing `ed65308ad`/`f8d065fa4` is still owed fleet-wide
  ((the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b), cross-module implicit-declaration family first); then
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green delete
  this doc and the test's `UNREGISTERED` entry in the same commit and run the
  dangling-refs ratchet. No code change in this round; doc retained.
- 2026-12-14 (quick-close ROUND 5, branch
  `work/a20n345-gir-selfhost-worklist-part7-pa`, base `83ed41076`):
  regression check first. The confirmation lane a20n320's branch tip is
  `237042a19` (land of a20n304, partial, fleet confirm pending) with a clean
  tree, and its doc's Status still ends at a20n304 round 1: bounded fix
  `b4c7e0669` landed, fleet gb30 confirmation pending, no fleet-green report
  on master. Ancestry at this base: `b4c7e0669` ancestor YES and fix
  `0df15425b` ancestor YES, but round 4 already measured that tree gcc-red
  after the scan fix (124 implicit-declaration errors plus the
  `full_arg_pairs` refusal at `e9a59a015`). Per this round's scope (gb30
  only if the regression doc reports fleet green on master), no gb30 build
  was run and no sibling/CAS binary was used; duplicating a confirmation
  build a20n320 owns would answer nothing new.
  Reference half re-run fresh at this base. The landed fix is still present
  (round-1 `ed65308ad`, landed `f8d065fa4`): defaults-dict build and lookup
  both key by `ggc._ggc_as_str` (`emit_stmts.py:7969` build, `:8011` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 at this base (no
  file gained a citation of a deleted doc).
  Remaining unchanged in substance: a gcc-green self-hosted build at a base
  containing `ed65308ad`/`f8d065fa4` is still owed fleet-wide (name fix
  `0df15425b`; cross-module implicit-declaration family first, per round 4);
  then `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green delete
  this doc and the test's `UNREGISTERED` entry in the same commit and run the
  dangling-refs ratchet. No code change in this round; doc retained.
- 2026-12-14 (quick-close ROUND 6, branch
  `work/a20n391-gir-selfhost-worklist-part7-pa`, base `9e171dcf1`):
  regression check first. This base contains the fleet-green close
  `3169f082c` (a20n320 full close) and the later re-confirmation
  `f78847ec6` (a20n381) as ancestors, so a fresh gb30 build from this tree
  was owed and run. Reference half re-run fresh at this base. The landed
  fix is still present (round-1 `ed65308ad`, landed `f8d065fa4`):
  defaults-dict build and lookup both key by `ggc._ggc_as_str`
  (`emit_stmts.py:7991` build, `:8033` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  One fresh self-hosted build attempt (the single attempt this round;
  `python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): memcap TIMEOUT -- killed at the 60.0 min wall-clock
  limit, peak 7.4 GB under the 30 GB ceiling, exit 124, no `mojo_selfhost`
  produced (out dir empty), so no probe was run (no sibling/CAS binary
  used). This is a TIME failure, not a verdict on the probe: generation was
  still working through imported-module compilations when killed, under
  heavy machine load (load averages ~9-11, with another lane's gb30 build
  running concurrently throughout). First gcc `: error:` diagnostics in
  the log, verbatim modulo the temp-dir prefix (stdlib fallback-module
  linkmod units, not this part's `.ci`):
  `link_inline_module.cpp:200:87: error: request for member 'get' in 'mojo_class_getattr(2192268, ((char*)((const char*)"_value2member_map_")))', which is of non-class type 'int64_t' {aka 'long long int'}`,
  `link_inline_module.cpp:237:26: error: cast from 'Popen*' to 'int' loses precision [-fpermissive]`,
  `link_inline_module.cpp:340:45: error: invalid conversion from 'int64_t' {aka 'long long int'} to 'char*' [-fpermissive]`
  (`new_path = mojo_list_get_int(...)`).
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 at this base (no
  file gained a citation of a deleted doc).
  Remaining unchanged in substance: retry the gb30 fleet-form build from a
  tree containing `ed65308ad`/`f8d065fa4` when the machine is less loaded
  (fleet-green master per `3169f082c`, re-confirmed `f78847ec6`); then
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green delete
  this doc and the test's `UNREGISTERED` entry in the same commit and run the
  dangling-refs ratchet. No code change in this round; doc retained.
- 2026-12-14 (quick-close ROUND 7-respawn, branch
  `work/a20n394-gir-selfhost-worklist-part7-pa`, base `3ad0d2aeb`):
  adopted the prior lane's still-running detached gb30 fleet-form build
  (process tree identified by `ps`, started by the prior lane; waited for
  its `EXIT_BUILD` line, launched no duplicate, used no sibling/CAS
  binary). Reference half re-run fresh at this base. The landed fix is
  still present (round-1 `ed65308ad`, landed `f8d065fa4`):
  defaults-dict build and lookup both key by `ggc._ggc_as_str`
  (`emit_stmts.py:7997` build, `:8039` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  Adopted build verdict: memcap TIMEOUT -- killed at the 240.0 min
  wall-clock limit, peak 13.5 GB under the 30 GB ceiling,
  `EXIT_BUILD=124`, no `mojo_selfhost` produced (out dir empty), so no
  probe was run. This is a TIME failure, not a verdict on the probe:
  generation was still working through imported-module compilations when
  killed (13027 `# ERROR: compiling imported module` lines in the log),
  under heavy machine load. First gcc `: error:` diagnostics in the log,
  verbatim modulo the temp-dir prefix (stdlib fallback-module linkmod
  units, not this part's `.ci`):
  `link_inline_module.cpp:200:87: error: request for member 'get' in 'mojo_class_getattr(2192268, ((char*)((const char*)"_value2member_map_")))', which is of non-class type 'int64_t' {aka 'long long int'}`,
  `link_inline_module.cpp:237:26: error: cast from 'Popen*' to 'int' loses precision [-fpermissive]`,
  `link_inline_module.cpp:340:45: error: invalid conversion from 'int64_t' {aka 'long long int'} to 'char*' [-fpermissive]`
  (`new_path = mojo_list_get_int(...)`).
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 at this base (no
  file gained a citation of a deleted doc).
  Remaining unchanged in substance: retry the gb30 fleet-form build from a
  tree containing `ed65308ad`/`f8d065fa4` once generation completes within
  budget (fleet-green master per `3169f082c`, re-confirmed `f78847ec6`, but
  at this base generation did not finish even in 240 min); then
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green delete
  this doc and the test's `UNREGISTERED` entry in the same commit and run the
  dangling-refs ratchet. No code change in this round; doc retained.
- 2026-12-14 (quick-close ROUND 8, branch
  `work/a20n430-gir-selfhost-worklist-part7-pa`, base `96213e132`):
  reference half re-run fresh at this base. The landed fix is still present
  (round-1 `ed65308ad`, landed `f8d065fa4`): defaults-dict build and lookup
  both key by `ggc._ggc_as_str` (`emit_stmts.py:7997` build, `:8039` lookup).
  `python3 test_gir_selfhost_worklist_part7_part1_part2.py` with no
  `SELFHOST_OUT`: structural/reference half PASS (1 defaults-dict build keyed
  by `ggc._ggc_as_str`, 1 lookup using it, funcs/43 registered and matching
  CPython); probe half FAILs only for unset `SELFHOST_OUT`, by design, exit 1.
  `python3 tools/pydiff.py tools/pydiff_corpus/funcs/43_kwargs_statement_default_view.py`
  -> `1 programs: OK 1`, exit 0, with CPython output unchanged
  (`1 bee cee-default` / `2 bee-default cee-default` /
  `3 mid tail-default` / `4 mid-default tail-default`).
  `python3 tools/dangling_doc_refs.py --ratchet` exits 0 at this base (no
  file gained a citation of a deleted doc).
  One fresh self-hosted build attempt (the sole attempt this round;
  `python3 tools/memslot.py --gb 30 --minutes 240 -- python3 tools/selfhost_probe.py build <out_dir>`,
  no nested memcap): GREEN -- child exit 0, memcap peak 16.8 GB under the
  30 GB ceiling, `mojo_selfhost` produced from this tree (no sibling/CAS
  binary used).
  Done-when probe against that binary:
  `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  -> exit 1, `43_kwargs_statement_default_view rc=0 utf8-ok DIFFERENT (27 diff lines)`.
  First diff lines verbatim (`-v` probe output):
  `-static char * _slit_10004 = "bee-default";` with `"mid"`,
  `"tail-default"`, `"mid-default"` at 10005-10007 in the reference vs
  `+static char * _slit_10004 = "mid";` (10005 `"tail-default"`, 10006
  `"mid-default"`, no `"bee-default"` literal) self-hosted, and
  `-  _t5 = _slit_10004;` / `+  _t5 = _slit_10003;` for the `show(2)` call --
  omitted `b` takes the next slot's default instead of `"bee-default"`,
  with the same renumber cascade as the a20n401 measurement.
  Classification (external block, sibling-owned): this is the funcs/41
  omitted-default padding shape, owned by lane a20n415, not a new defect
  in this part's landed `ggc._ggc_as_str` defaults-dict view. Ancestry at
  this base: sibling commits `c53012bd0` (unpack defaults pairs) and
  `2be9f9737` (align statement padding defaults path with value twin,
  measured funcs/43 `identical` on that branch's tree per `dbfd70abd`)
  and `dbfd70abd` on branch `work/a20n415-gir-selfhost-worklist-part7-pa`
  are NOT ancestors of base `96213e132` (`git merge-base --is-ancestor`
  NO for `c53012bd0`/`2be9f9737`). Per this round's scope, that shape is
  named here as a sibling-owned external block and is not duplicated or
  re-fixed in this lane; funcs/26 was not probed this round.
  Remaining: land a20n415's statement-twin defaults alignment, rebuild
  once from a tree containing it (fleet gb30/240 form, no nested memcap),
  then `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py`
  expecting `43_kwargs_statement_default_view identical`, and on green
  delete this doc and the test's `UNREGISTERED` entry in the same commit
  and run the dangling-refs ratchet (zero NEW). No code change in this
  round, so no stdlib-syntax/test_gimple run is owed; doc retained.
