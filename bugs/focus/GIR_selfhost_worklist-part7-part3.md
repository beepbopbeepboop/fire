# GIR self-host worklist part 7 part 3: close part 7 once both probe verdicts are `identical`

Split from `bugs/focus/GIR_selfhost_worklist-part7.md` (hard). Parts 1 and 2 put part 7's two landed
fixes under the self-hosted probe: part 1 the by-name padding half of `_gen_stmt_ExprStmt`
(`tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`), part 2 the
`print(..., file=sys.stderr)` arm of `_gen_print`
(`tools/pydiff_corpus/funcs/42_print_file_stderr.py`). This part is the bookkeeping that closes the
chain; no generator code is left to change once their verdicts are in.

## Goal

Delete part 7 and its two parts in one commit once funcs/26, funcs/41 and funcs/42 each probe
`identical` against the built self-hosted binary, and leave no dangling citation behind.

## Acceptance

- The three probe verdicts are `identical` and are named in the closing commit message (the
  commands are parts 1 and 2's Done-when lines; do not re-run them without the integrator's binary).
- `bugs/focus/GIR_selfhost_worklist-part7.md` and
  `bugs/focus/GIR_selfhost_worklist-part7-part1.md` are `git rm`'d in that same commit — a fully
  fixed bug's doc is deleted, per `CLAUDE.md` `## Bug docs`, not left with a Status history.
  (Part 7 part 2 closed separately on 2026-12-14, a20n400 lane: funcs/42 probed `identical`
  from a from-tree gb30 build, its doc deleted in that commit, and this citation rewritten to
  name the bug — keyword-name erasure on the self-hosted compiled path — instead of the
  deleted path.)
- `bugs/hard/README.md`'s row `` | `GIR_selfhost_worklist-part7.md` | see doc | workers | `` is
  removed, and every other citation of the three paths (`grep -rn
  "GIR_selfhost_worklist-part7" --include=*.py --include=*.md .`) is rewritten to name the bug
  (keyword-name erasure on the self-hosted compiled path) or deleted.
- `test_gir_selfhost_worklist_part7.py` and `test_gir_selfhost_worklist_part7_part2.py` STAY in the
  tree as the pins, with their docstrings keeping the provenance the deleted docs carried (they are
  not registered in `tools/suite.py`, like the other self-host probe tests); likewise the two corpus
  programs and their `tools/pydiff_ok.txt` lines.

## Done when

`python3 tools/dangling_doc_refs.py --ratchet` exits 0 after the deletions (file
`tools/dangling_doc_refs.py`, command as given; it is the `doc-refs` gate job). This part is blocked
until parts 1 and 2 have each recorded `identical`; if either is still open, stop and report that
instead of deleting a doc whose work is not finished.

## Notes

- Do not delete the two test files or the corpus programs to make the ratchet quiet: they are the
  only observables of the two fixes, and deleting them would put the defects back to unobserved.
- `bugs/focus/GIR_selfhost_worklist.md`'s SPLIT line keeps naming part 7 — do not edit that parent
  worklist here; its own closure is a separate doc.

## Status 2026-12-13 (a20n38 lane, planning round — prerequisites still open, nothing deleted)

This part's own Done-when applies verbatim: it is blocked until parts 1 and 2 have each recorded
`identical`, and if either is still open, stop instead of deleting a doc whose work is not finished.
Both are still open on that verdict, so this round lands the closure plan only — no code, no
deletion. (Branch `work/a20n38-gir-selfhost-worklist-part7-pa`, this commit; ancestors measured
`254d330b8`, `a17a11b0d`, `ed65308ad` are all ancestors of the base HEAD.)

Measured fresh on this tree today:

- Reference halves: `python3 tools/pydiff.py` on funcs/26, 41, 42 and 43 under an 8 GB memslot
  prints `4 programs: OK 4` (peak 1.1 GB). funcs/43 is beyond this part's original three verdicts
  (see the split gap below) and was included so the closing binary run is scoped completely.
- `python3 test_gir_selfhost_worklist_part7_part1.py` under an 8 GB memslot: PASS (padding lookup
  uses `ggc._ggc_as_str`; funcs/41 registered and matches CPython), peak 0.2 GB.
- `python3 test_gir_selfhost_worklist_part7_part2.py` with `SELFHOST_OUT` unset: structural half
  PASS (1 `kw_name` normalisation before the `'file'` comparison; funcs/42 registered), probe half
  FAIL naming `SELFHOST_OUT`, exit 1 by design. `test_gir_selfhost_worklist_part7.py` unset likewise
  fails by design. Neither is evidence about the self-hosted binary either way.
- `python3 tools/dangling_doc_refs.py --ratchet` at base: exit 0 (its stale-ledger notes name only
  pre-existing `bugs/xhard/` citers, outside this chain).
- Current loci: `emit_stmts.py:7693/7699` (kwarg keys), `:7808/:7850` (defaults dict build/lookup),
  `:7839` (padding LOOKUP) all `ggc._ggc_as_str`; `emit_infra.py:13809` (`kw_name` in `_gen_print`).

Still open, unchanged — the one heavy step, integrator-owned per all three prerequisite docs.
Build once (do not nest `memcap.py --limit-gb 30` inside the memslot; the a20n14 lane's attempt
died on that inner 20-min wall, TIME not a verdict):

    python3 tools/memslot.py --gb 24 --minutes 240 --label <lane> -- python3 tools/selfhost_probe.py build <dir>

then, each under an 8 GB memslot and requiring `identical`:

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py            # funcs/26 + funcs/41
    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py       # funcs/42
    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part1_part2.py # funcs/43 (split gap)

Split gap found this round: the Acceptance above predates the later splits. Two further docs now
sit in the chain and cite the hard part-1 path — `bugs/focus/GIR_selfhost_worklist-part7-part1-part1.md`
(lines 3, 50, 53; its Done-when is exactly the 26+41 probe) and
`bugs/focus/GIR_selfhost_worklist-part7-part1-part2.md` (lines 3, 59; its probe is funcs/43, reference
half landed). Deleting only the three hard docs would leave both citing a deleted path, and
`bugs/hard/README.md` carries three rows for this chain (part7, part7-part2, part7-part1), not the
one row named above. The closing commit must therefore also close those two sub-docs on the same
binary (delete them when their probes are `identical`; if funcs/43 is DIFFERENT, this part does
not close either — record the diff here and stop).

Exact closing sequence, once all verdicts are `identical` and named in that commit message:

1. `git rm` six docs: the three hard docs (part7, part7-part1, part7-part2), this part-3 doc, and
   the two `bugs/` sub-docs (part1-part1, part1-part2) — subject to the funcs/43 verdict above.
2. Remove all three chain rows from `bugs/hard/README.md`.
3. Rewrite or delete every remaining citation (`grep -rn "GIR_selfhost_worklist-part7"
   --include=*.py --include=*.md .`): after step 1 the only expected remaining hit is the parent
   worklist's bare SPLIT line (no `.md`, explicitly not edited here); the pins in step 4 cite
   test/corpus names, not doc paths. Name the bug in prose
   (keyword-name erasure on the self-hosted compiled path) instead of any deleted path.
4. Keep, per Acceptance: `test_gir_selfhost_worklist_part7.py`,
   `test_gir_selfhost_worklist_part7_part1.py`, `test_gir_selfhost_worklist_part7_part2.py` (and the
   part1-part2 / stmt_dstar pins) with their docstrings as provenance, unregistered in
   `tools/suite.py` as today, plus funcs/26/41/42/43 and their `tools/pydiff_ok.txt` lines.
5. Prove it: `python3 tools/dangling_doc_refs.py --ratchet` exits 0; the structural pins and the
   four-program pydiff above still pass.

## Status 2026-12-13 (a20n183 lane, respawn #2 — reference green, one gb30 build attempt red in the known fleet family, nothing deleted)

Branch `work/a20n183-gir-selfhost-worklist-part7-pa`, base `416ccecbb`. This part's Done-when
still binds: no probe has recorded `identical`, so the six-doc deletion above does NOT run.

Measured fresh on this tree today (all under `tools/memslot.py`, no nested memcap):

- Reference pydiff vs CPython, funcs/26, 41, 42, 43 under an 8 GB memslot: `4 programs: OK 4`,
  peak 0.6 GB, exit 0.
- Structural pins with `SELFHOST_OUT` unset: `test_gir_selfhost_worklist_part7_part1.py` PASS
  (exit 0); `test_gir_selfhost_worklist_part7_part2_part1.py` PASS; 
  `test_gir_selfhost_worklist_part7_stmt_dstar.py` PASS. The three probe-bearing pins
  (`part7`, `part7_part2`, `part7_part1_part2`) pass their structural halves and FAIL only on
  `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by design) — not evidence about the binary.
- Current loci: `emit_stmts.py:7840/7846` (kwarg keys), `:7955` (defaults-dict build),
  `:7986` (padding LOOKUP name), `:7997` (defaults lookup), all `ggc._ggc_as_str`;
  `emit_infra.py:13846` (`kw_name` in `_gen_print`, before the `'file'` comparison at `:13847`).
- `python3 tools/dangling_doc_refs.py --ratchet` at base `416ccecbb`: exit 1, 41 files over
  baseline — pre-existing fleet drift since the a20n38 measurement above (which read exit 0),
  with zero lines naming this part7 chain. This round adds zero new citations; the closing
  commit must still re-prove the ratchet against its own base.

One build attempt (the only one this round; reference was green first):
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out_dir>` —
`build failed`, child exit 1, peak 18.0 GB, no `mojo_selfhost` produced, so none of the three
probes (funcs/26+41, 42, 43) could run and none is `identical`. First gcc diagnostics verbatim
(log order; line numbers are generated-file / source-file as reported):

    link_inline_module.cpp:374:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope
    fire_compiler.py:10841:31: error: expected expression before '(' token
    fire_compiler.py:10843:31: error: expected expression before '(' token
    fire_compiler.py:10967:31: error: expected expression before '(' token
    fire_compiler.py:11104:32: error: expected expression before '(' token
    fire_compiler.py:11241:1: error: invalid argument to gimple call

followed by the same families as `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` (27 distinct
`(file, line, message)` sites in this build: the `return self.<method>(...)` '(' / gimple-call
sites in `fire_compiler.py`/`myinterpreter.py`, `gimple_codegen.py:5696-5697`, and the missing
`_clscell_*` members in `myinterpreter.py`). This is the tracked fleet-wide blocker owned by
the a20n196 lane; do not re-bisect it here and never substitute a sibling/CAS binary.

Next step, unchanged: once `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` lands its fix, build once
under a gb30 memslot (no nested memcap), then require `identical` from
`test_gir_selfhost_worklist_part7.py` (26+41), `test_gir_selfhost_worklist_part7_part2.py`
(42) and `test_gir_selfhost_worklist_part7_part1_part2.py` (43); only then execute the exact
closing sequence steps 1–5 above, with that commit message naming all three verdicts.

## Status 2026-12-14 (a20n267 lane, round 2 — reference green fresh, one gb30 build attempt red, nothing deleted)

Branch `work/a20n267-gir-selfhost-worklist-part7-pa`, base `29b8b3eb6`. This part's Done-when
still binds: no probe has recorded `identical`, so the six-doc deletion above does NOT run.

Measured fresh on this tree today (all under `tools/memslot.py`, no nested memcap):

- Reference pydiff vs CPython, funcs/26, 41, 42, 43 under an 8 GB memslot: `4 programs: OK 4`,
  peak 1.1 GB, exit 0.
- Structural pins with `SELFHOST_OUT` unset: `test_gir_selfhost_worklist_part7_part1.py` PASS
  (peak 0.2 GB); `test_gir_selfhost_worklist_part7_part2_part1.py` PASS (peak 0.2 GB);
  `test_gir_selfhost_worklist_part7_stmt_dstar.py` PASS (peak 0.3 GB). The probe-bearing pins
  pass their structural halves and FAIL only on `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by
  design, not evidence about the binary): `test_gir_selfhost_worklist_part7_part2.py` (1
  `kw_name` normalisation before the `'file'` comparison; funcs/42 registered) and
  `test_gir_selfhost_worklist_part7_part1_part2.py` (defaults-dict build + lookup by
  `ggc._ggc_as_str`; funcs/43 registered and matches CPython, peak 0.3 GB);
  `test_gir_selfhost_worklist_part7.py` likewise fails only on the unset variable.
- Current loci: `emit_stmts.py:7854/7860` (kwarg keys), `:7969` (defaults-dict build),
  `:8000` (padding LOOKUP name), `:8011` (defaults lookup), all `ggc._ggc_as_str`;
  `emit_infra.py:13846` (`kw_name` in `_gen_print`, before the `'file'` comparison at `:13847`).
- `python3 tools/dangling_doc_refs.py --ratchet` at base `29b8b3eb6`: exit 1, 38 files over
  baseline — pre-existing fleet drift. This round adds zero new citations and zero lines naming
  this part7 chain; the closing commit must still re-prove the ratchet against its own base.

One build attempt (the only one this round; reference was green first):
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out_dir>` —
`build failed`, child exit 1, peak 19.5 GB, no `mojo_selfhost` produced, so none of the three
probes (funcs/26+41, 42, 43) could run and none is `identical`. Generation also printed, first:
`# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' ... 'full_arg_pairs' (in
_lower_outer_closure_call, line 13447): a name bound to a container or pointer value (container
value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word
here cannot also hold a value of another C type; no representation holds both; refused`.
First gcc diagnostics verbatim (log order; relative paths):

    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
    mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4418:8: error: assignment to 'MojoSet *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; did you mean 'mojo_middle_module_shared__gmi_as_str_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4903:11: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__names_bound_by_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__mojo_base_of_9f63a2'? [-Wimplicit-function-declaration]

127 distinct `(file, line, message)` gcc error sites in this build, dominated by the
implicit-declaration / int-conversion / conflicting-types family for cross-module
`emit_funcs`/`emit_methods`/`emit_exprs` helpers (`cpp_core.py`, `emit_resolve.py`,
`emit_stmts.py`, `module_gen.py`, `methods_shared.py`, `emit_funcs.py`) — a shifted, larger
family than the a20n237 eight lines. The `funcs_shared.py:4050/4066` ClosureLoader
non-trivial-conversion sites are still present; no `myinterpreter.py` gcc error lines and no
link-inline Awaiter error appear among this build's distinct gcc errors. This remains the
tracked fleet-wide blocker owned by (the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b); do not
re-bisect it here and never substitute a sibling/CAS binary.

Next step, unchanged: once that blocker lands its fix, build once under a gb30 memslot (no
nested memcap), then require `identical` from `test_gir_selfhost_worklist_part7.py` (26+41),
`test_gir_selfhost_worklist_part7_part2.py` (42) and
`test_gir_selfhost_worklist_part7_part1_part2.py` (43); only then execute the exact closing
sequence steps 1–5 above, with that commit message naming all three verdicts.

## Status 2026-12-14 (a20n295 lane, round 3 — one gb30 build attempt red at this base, nothing deleted)

Branch `work/a20n295-gir-selfhost-worklist-part7-pa`, base `828400795`
(which has `879acb224` — the a20n253 field-annotation precedence fix whose
lane measured its own from-tree build green — as an ancestor). This part's
Done-when still binds: no probe has recorded `identical`, so the six-doc
deletion above does NOT run.

`python3 tools/dangling_doc_refs.py --ratchet` at base `828400795`: exit 0
(540 `bugs/`-prefixed citations across 131 files, 90 bare across 46 files,
all at or below baseline). This round adds zero new citations.

One build attempt (the only one this round):
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <out_dir>`
(no nested memcap) — `build failed`, child exit 1, memcap peak 18.8 GB under
the 30 GB ceiling, no `mojo_selfhost` produced (out dir empty), so none of
the three probes (funcs/26+41, 42, 43) could run and none is `identical`.
No sibling/CAS binary was substituted. Generation also printed, first:
`# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' ...
'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to
a container or pointer value (container value of C type 'MojoList *')
elsewhere in this function and also to a tagged generator word here cannot
also hold a value of another C type; no representation holds both; refused`.
First gcc diagnostics verbatim (log order; relative paths):

    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
    mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4418:8: error: assignment to 'MojoSet *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; did you mean 'mojo_middle_module_shared__gmi_as_str_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4903:11: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__names_bound_by_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__mojo_base_of_9f63a2'? [-Wimplicit-function-declaration]

124 distinct `(file, line, message)` gcc error sites in this build,
dominated by the implicit-declaration / int-conversion / conflicting-types
family for cross-module `emit_funcs`/`emit_methods`/`emit_exprs` helpers
(`module_gen.py` 51, `emit_stmts.py` 44, `methods_shared.py` 10,
`emit_methods.py` 7, `emit_funcs.py` 5, `emit_resolve.py` 5, `cpp_core.py`
2) — the same family and roughly the same count as the a20n267 round-2
build above (127 sites), now measured at a base that contains `879acb224`.
The intervening commits on this base include `2e6305b70` (three
pydiff-ratchet binder fixes touching `emit_calls.py`, `emit_funcs.py`,
`emit_infra.py`, `emit_methods.py`); whether one of them regressed the
self-host build was not bisected this round — that is the fleet-wide
blocker's lane, and this part's probes remain the only proof wanted here.

Next step, unchanged: once a from-tree gb30 build is green again at the
then-current base, build once (no nested memcap), then require `identical`
from `test_gir_selfhost_worklist_part7.py` (26+41),
`test_gir_selfhost_worklist_part7_part2.py` (42) and
`test_gir_selfhost_worklist_part7_part1_part2.py` (43); only then execute
the exact closing sequence steps 1–5 above, with that commit message
naming all three verdicts.

## Status 2026-12-14 (a20n400 lane — part 7 part 2 prerequisite recorded identical; this part stays open)

Branch `work/a20n400-gir-selfhost-worklist-part7-pa` at base `1863d6031`.
One prerequisite of this part's chain is now discharged; this part does
NOT close. Part 7 part 2 (funcs/42, the `print(..., file=sys.stderr)` arm
of `_gen_print`, fix `2fc78b771`) probed `identical`: a from-tree
gb30/240 `tools/selfhost_probe.py build` succeeded (peak 17.9 GB, exit
0; fleet green `3169f082c` is an ancestor of this base), then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py`
under an 8 GB memslot printed `42_print_file_stderr ... identical`
(structural half PASS, exit 0). Fresh reference half on this tree:
`tools/pydiff.py` on funcs/42 printed `1 programs: OK 1`, and the
reference `.ci` (1,599 lines) emits `mojo_print_stderr` x6 for the two
`file=sys.stderr` statements and `mojo_print` x14 for the stdout and
sep/end ones. Part 7 part 2's doc is deleted in this commit, its
hard-index row removed, the parent doc's SPLIT line repaired, and the
Acceptance citation above rewritten to name the bug (keyword-name
erasure on the self-hosted compiled path) instead of the deleted path.
Still owed before the closing sequence above can run: `identical` for
funcs/26 + funcs/41, and funcs/43 per the split gap recorded in the
2026-12-13 round. No verdict for either is claimed here.

## Status 2026-12-14 (a20n401 lane, round 4 — gb30 build GREEN from this tree; probes: 42 `identical`, 26/41/43 `DIFFERENT`; nothing deleted)

Branch `work/a20n401-gir-selfhost-worklist-part7-pa`, base `737c2f682`
(containing fleet-green close `3169f082c`). This part's Done-when still
binds: only funcs/42 recorded `identical`, so the six-doc deletion above
does NOT run. Per the split-gap note above, a `DIFFERENT` funcs/43 verdict
means this part does not close either — recorded here and stopped, with
no retry loop and no sibling/CAS binary substituted.

Measured fresh on this tree today (all under `tools/memslot.py`, no
nested memcap):

- Reference pydiff vs CPython, funcs/26, 41, 42, 43 under an 8 GB memslot:
  `4 programs: OK 4`, peak 1.1 GB, exit 0.
- Structural pins with `SELFHOST_OUT` unset: `test_gir_selfhost_worklist_part7_part1.py`
  PASS, exit 0. The probe-bearing pins pass their structural halves and
  FAIL only on `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by design, not
  evidence about the binary): `test_gir_selfhost_worklist_part7_part2.py`
  (1 `kw_name` normalisation before the `'file'` comparison; funcs/42
  registered), `test_gir_selfhost_worklist_part7_part1_part2.py`
  (defaults-dict build + lookup by `ggc._ggc_as_str`; funcs/43 registered
  and matching CPython), and `test_gir_selfhost_worklist_part7.py` likewise.
- Current loci: `emit_stmts.py:7882/7888` (kwarg keys), `:7997`
  (defaults-dict build), `:8028` (padding LOOKUP name), `:8039`
  (defaults lookup), all `ggc._ggc_as_str`; `emit_infra.py:13889`
  (`kw_name` in `_gen_print`).
- `python3 tools/dangling_doc_refs.py --ratchet` at base `737c2f682`:
  exit 0 (540 `bugs/`-prefixed citations across 131 files, 90 bare across
  46 files, all at or below baseline). This round adds zero new citations.

One build attempt (the only one this round; reference was green first):
`tools/memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py build <out_dir>`
(no nested memcap) — GREEN: `build failed` does not appear, child exit 0,
memcap peak 16.8 GB under the 30 GB ceiling, `mojo_selfhost` produced from
this tree. This is the first from-tree gb30 green for this chain since
the fleet close in `3169f082c`; the earlier rounds above were red or
60-minute TIMEOUTs at their bases.

Probe verdicts against that binary (each under an 8 GB memslot, requiring
`identical`):

- funcs/42: `identical` (0 diff lines), exit 0 — the `_gen_print`
  `file=sys.stderr` half is proven on the self-hosted binary.
- funcs/26: `DIFFERENT` (721 diff lines). First diff lines verbatim:
  `-  MojoDict * _t2;` / `+  MojoList * _t2;`, then the `_gimple_main`
  declaration block renumbers (`int64_t _t4; char * _t5; ... MojoDict * _t8;`
  in the reference vs `MojoDict * _t4; ...` in the self-hosted output)
  for the rest of the hunk — a temp-type/numbering divergence cascade,
  not byte-identical.
- funcs/41: `DIFFERENT` (8 diff lines). Both hunks verbatim:
  `-  _t8 = (int64_t)10;` / `+  _t8 = (int64_t)100;` (the `show(1)` call)
  and `-  _t14 = (int64_t)10;` / `+  _t14 = (int64_t)100;` (the
  `show(1, c=7)` call). An omitted `b` pads with `c`'s default (100)
  instead of its own (10) in the self-hosted output, despite the
  structural pin passing.
- funcs/43: `DIFFERENT` (27 diff lines). First diff lines verbatim:
  reference `-static char * _slit_10004 = "bee-default";` (followed by
  `"mid"`, `"tail-default"`, `"mid-default"` at 10005–10007) vs
  self-hosted `+static char * _slit_10004 = "mid";` (10005
  `"tail-default"`, 10006 `"mid-default"`, no `"bee-default"` literal),
  and `-  _t5 = _slit_10004;` / `+  _t5 = _slit_10003;` for the `show(2)`
  call — omitted `b` takes `"cee-default"` instead of `"bee-default"`.

Next step: the funcs/41 and funcs/43 mismatches are the same shape — an
omitted declared parameter pads with the NEXT slot's default on the
self-hosted compiled path, even though the defaults-dict build and lookup
both read `ggc._ggc_as_str` structurally. That locus (the by-name padding
loop's default selection in `_gen_stmt_ExprStmt`, including which slot
name/default the lookup actually retrieves in the compiled binary) needs
its own fix round on the compiled path; it is not re-bisected here. Once
a from-tree gb30 build shows funcs/26, 41 and 43 each `identical`
(funcs/42 already is), execute the exact closing sequence steps 1–5
above in `bugs/focus/GIR_selfhost_worklist-part7-part3.md`'s chain, with
that commit message naming all verdicts. No compiled-path file was
touched this round, so no stdlib-syntax run was owed; doc retained.
