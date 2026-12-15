SPLIT: GIR_selfhost_worklist-part7-part2-part1, GIR_selfhost_worklist-part7-part2-part2
# GIR self-host worklist part 7 part 2: statement-level `print(..., file=sys.stderr)` has no corpus case

Split from `bugs/focus/GIR_selfhost_worklist-part7.md` (hard). Part 7's item 4 (round part7-4)
normalised each keyword NAME in `_gen_print` (`mojo/backend_gimple/emit_infra.py:13324`, inside the
`for kw_name, kw_val in kwargs` loop of `_gen_print` at 13304) with `ggc._ggc_as_str` before the
`'file'` / `'end'` / `'sep'` comparisons — the same erased-word defect as the call path, but for
`print`. That round recorded the fix as "not covered by a fail-before quick test", and nothing has
covered it since: `sep`/`end` are exercised by corpus programs that are already in
`tools/pydiff_ok.txt` (`strings/21_print_args_sep_end.py`, `min/print_end.py`,
`min/print_sep_end.py`), but no corpus program passes `file=` to `print`
(`grep -rn "file=" tools/pydiff_corpus/` finds nothing), so the
`if kw_name == 'file' and gen._is_sys_stderr(kw_val)` arm has no probe case at all.

## Goal

Put the `file=sys.stderr` arm of `_gen_print` under the self-host probe, so a keyword name that does
not survive the self-hosted compiler's type erasure becomes a `DIFFERENT` `.ci` instead of silently
sending a statement-level `print` to stdout.

## Acceptance

- New `tools/pydiff_corpus/funcs/42_print_file_stderr.py` writes to stdout AND makes a
  statement-level `print("...", file=sys.stderr)` call, plus one `sep`/`end` line as the control;
  it is listed in `tools/pydiff_ok.txt` and `python3` (CPython) runs it cleanly.
- The reference's `.ci` for it contains `mojo_print_stderr` for the `file=sys.stderr` statement
  (and `mojo_print` for the stdout ones), so the verdict word distinguishes the two arms.
- The built self-hosted binary's `.ci` for it is `identical` to the reference's.
- The doc records, from the reference's `.ci`, which runtime helper each print statement emitted.

## Done when

`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py` (new test, added by this part)
probes `tools/pydiff_corpus/funcs/42_print_file_stderr.py` and requires the verdict `identical`; it
fails when `SELFHOST_OUT` is unset (an unset variable must not read as a pass). The cheap,
always-runnable reference half is
`python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py` → `1 programs: OK 1`.
The build the probe needs is the integrator's:
`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>`; run the
probe test under `python3 tools/memcap.py --limit-gb 8 -- ...`.

## Measured 2026-12-11 (this worktree)

- `python3 fire.py --dump-full` on the candidate program writes a 28,022-line `.ci` in which the
  `file=sys.stderr` statement emits `mojo_print_stderr` (two calls, message + newline) while the
  stdout statements emit `mojo_print`, so a missed `'file'` comparison is a `.ci` difference, which
  is exactly what `tools/selfhost_probe.py` classifies as `DIFFERENT`.
- `python3 tools/pydiff.py` on the candidate program: `1 programs: OK 1`, peak 0.2 GB (run under
  `tools/memslot.py --gb 8`).
- The landed normalisation is the one line at `emit_infra.py:13324`
  (`kw_name = ggc._ggc_as_str(kw_name)`); `ggc` is already a module-level import of `emit_calls` in
  `emit_infra.py`, so no import cycle is involved.

## Notes

- Do not add the fixed-parameter call shapes here; part 1 owns those
  (`tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py`).
- A stdout-only program would be a vacuous corpus entry (the pydiff runner compares stdout), which
  is why the program prints to both streams.
- If only the corpus program and its reference half can land here (the probe needs the integrator's
  binary), commit that and finish `CONTROL-STATUS: PARTIAL` naming the probe command above.

## Status 2026-12-13 (a20n14 lane, planning round — probe blocked on build admission)

Everything except the self-hosted `identical` verdict is landed and was re-measured on this tree
today; the remaining step is exactly one build + probe run, owned by the integrator per Done-when.

- Landed already (ancestors of this branch's base): the fix itself,
  `kw_name = ggc._ggc_as_str(kw_name)` at `mojo/backend_gimple/emit_infra.py:13809` (inside
  `_gen_print`, now at line 13783; the 13324 above is where it sat on 2026-12-11), corpus program
  `tools/pydiff_corpus/funcs/42_print_file_stderr.py` + its `tools/pydiff_ok.txt` line, and
  `test_gir_selfhost_worklist_part7_part2.py` (structural half + probe half). The two split
  sub-docs were deleted with those landings; this parent doc is the one left carrying the probe
  requirement, and the part-3 doc closes the chain once both parts record `identical`.
- `python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py` under an 8 GB
  memslot: `1 programs: OK 1` (peak 0.3 GB). CPython runs the program cleanly (exit 0; stdout gets
  the plain and sep/end lines, stderr gets the two `file=sys.stderr` lines).
- `python3 test_gir_selfhost_worklist_part7_part2.py` (SELFHOST_OUT unset): structural half PASS
  (1 kw_name normalisation via `ggc._ggc_as_str` before the `'file'` comparison; funcs/42
  registered), probe half FAIL naming `SELFHOST_OUT` — exit 1 by design, as Acceptance requires.
- Fresh reference dump today (`fire.py --dump-full` on funcs/42): a 1,579-line `.ci` (the
  28,022-line figure above is the 2026-12-11 measurement's context; the helper distinction is the
  same and the probe compares same-method artifacts, so the verdict is unaffected). Per statement:
  line 5 (stdout) → `mojo_print` ×8; line 6 (`file=sys.stderr`) → `mojo_print_stderr` ×4;
  line 7 (sep/end control) → `mojo_print` ×2; line 13 in `main` → `mojo_print`; line 14
  (`file=sys.stderr` in `main`) → `mojo_print_stderr` ×2. A missed `'file'` comparison flips the
  six stderr calls to `mojo_print`, i.e. a `DIFFERENT` verdict — the probe is not vacuous.
- Build attempt today, for the record: queued in memslot from 13:15, admitted, then killed at
  20.0 min by the *inner* `memcap.py --limit-gb 30` default wall-clock limit (peak 9.5 GB,
  exit 124; memcap itself calls this a TIME failure, not a verdict). The nesting was the mistake:
  memslot already sets the ceiling and the time limit. Corrected build command (the form sibling
  self-host lanes use):
  `python3 tools/memslot.py --gb 24 --minutes 240 --label <lane> -- python3 tools/selfhost_probe.py build <dir>`
  then `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py` under an 8 GB
  memslot, requiring `42_print_file_stderr identical`.
- Ratchet at base today: `python3 tools/dangling_doc_refs.py --ratchet` exits 0. When the probe
  records `identical`, delete this doc in that commit and fix the only two citations of it (the
  `bugs/hard/README.md` table row and the part-3 doc's prose path) to name the bug — keyword-name
  erasure on the self-hosted compiled path — instead of the deleted path; re-run the ratchet to 0.

## Status 2026-12-13 (a20n143 lane, round 2 — build admitted, build fails at HEAD; probe NOT run)

Branch `work/a20n143-gir-selfhost-worklist-part7-pa` at base `c8f7cd102` (round 1 planning
landing `671d3f0c6` is an ancestor). No code change this round; the only edit is this Status.
The `_gen_print` normalisation, corpus program and probe test named above are unchanged and
present on this tree — what failed is the integrator-owned self-host build the probe needs,
with the corrected non-nested command form exactly as recorded above (memslot `--gb 24
--minutes 240` direct to `tools/selfhost_probe.py build`, absolute out_dir in a temp probe
directory; no inner `memcap.py` wrapper).

Queue and build facts, measured today (all times PST):

- 19:25 queued in memslot as ticket 3113 at the head of the line (`0 ahead`): 24.0 GB wanted,
  92.0 of the 96.0 GB budget already reserved, system used 94.0 GB against the 120 GB cap.
- Admitted about 19:28 (~3–4 min wait; the small holders ahead of it released first).
- Ran until about 19:55 (~27 min under the 24 GB ceiling): `memcap: done, peak 18.7 GB`,
  child exit 1, `build failed`, `BUILD_EXIT:1`. The out_dir is empty — no `mojo_selfhost`
  binary was produced, so the probe was not run and **no probe verdict is claimed**.

The failure is in the C compile of the generated `.ci` for the whole compiler closure, not
in this bug's locus: 37 `error:` diagnostics, the load-bearing families being
`expected expression before '(' token` at `return self.<method>(...)` sites
(`fire_compiler.py:10841`, `:10843`, `:10967`, `:11104` in `_parse_stmt`;
`myinterpreter.py:9019`, `:9028`, `:9407`, `:9417`, `:9418`, `:9420`, `:11984`), the paired
`invalid argument to gimple call` / `<<< error >>>` diagnostics (`fire_compiler.py:11241` ×4;
`myinterpreter.py:9021`, `:9030`, `:9344` ×4, `:11985`), `_clscell` member errors
(`myinterpreter.py:1504`–`1507`, `:2608`, `:2634`), and `gimple_codegen.py:5696`/`5697`.
Two sibling self-host builds run the same evening under other lane labels (peaks 17.6 GB and
18.6 GB) failed with the same error set — the sole difference being a +109 line shift in
`myinterpreter.py`, exactly the a20n96 land (`23bf69e86`) between their bases and this one.
So the self-host build is broken HEAD-wide at `c8f7cd102` independent of this doc's fix;
bisecting it is not bounded inside this doc's scope.

Cheap halves re-measured on this tree today, unchanged:

- `python3 test_gir_selfhost_worklist_part7_part2.py` with `SELFHOST_OUT` unset (19:25):
  structural half PASS (1 `kw_name` normalisation via `ggc._ggc_as_str` before the `'file'`
  comparison; funcs/42 registered), probe half FAIL naming `SELFHOST_OUT`, exit 1 by design.
- `python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py` under an 8 GB
  memslot (20:01): `1 programs: OK 1`, peak 0.2 GB.

Next step, unchanged and still exactly one build + probe once the upstream build is green
again (fix owned outside this doc): rebuild with the corrected command above, then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py` under an 8 GB memslot
requiring `42_print_file_stderr identical`. Only on that observed verdict: delete this doc in
the same commit, fix the hard-README table row and the part-3 doc's prose citation to name
the bug (keyword-name erasure on the self-hosted compiled path), and re-run
`python3 tools/dangling_doc_refs.py --ratchet` to 0.

## Status 2026-12-14 (a20n265 lane, round 3 — reference half fresh-green; gb30 build attempt still gcc-red at HEAD; probe NOT run)

Branch `work/a20n265-gir-selfhost-worklist-part7-pa` at base `84e1c2656`.
No code change this round; the only edit is this Status. The `_gen_print`
normalisation (`kw_name = ggc._ggc_as_str(kw_name)` at
`mojo/backend_gimple/emit_infra.py:13846`), corpus program
`tools/pydiff_corpus/funcs/42_print_file_stderr.py` (registered in
`tools/pydiff_ok.txt:296`) and probe test named above are unchanged and
present on this tree — what still fails is the integrator-owned self-host
build the probe needs (upstream blocker
(the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b)).

Reference half re-measured fresh on this tree today, unchanged:

- `python3 test_gir_selfhost_worklist_part7_part2.py` with `SELFHOST_OUT`
  unset: structural half PASS (1 `kw_name` normalisation via
  `ggc._ggc_as_str` before the `'file'` comparison; funcs/42 registered),
  probe half FAIL naming `SELFHOST_OUT`, exit 1 by design.
- `python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py`
  under an 8 GB memslot: `1 programs: OK 1`, peak 0.3 GB, child exit 0.

Build attempt today (the one gb30 attempt for this doc): `python3
tools/memslot.py --gb 30 --minutes 60 --label a20n265-part7pa-build --
python3 tools/selfhost_probe.py build <abs-out>` (direct to the probe, no
nested `memcap.py` wrapper), peak 19.5 GB, child exit 1, `build failed`,
`BUILD_EXIT:1`. The out_dir is empty — no `mojo_selfhost` binary was
produced, so the probe was not run and **no probe verdict is claimed**.

First gcc errors verbatim (worktree prefix stripped; 136 gcc `error:` lines
in total in the whole-closure `.ci` compile):

```
mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]
mojo/backend_gimple/emit_resolve.py:4418:8: error: assignment to 'MojoSet *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; did you mean 'mojo_middle_module_shared__gmi_as_str_9f63a2'? [-Wimplicit-function-declaration]
mojo/backend_gimple/emit_stmts.py:937:12: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__const_int_fold_text_ba2192'; did you mean 'mojo_backend_gimple_emit_stmts__gen_stmt_ForStmt_ba2192'? [-Wimplicit-function-declaration]
mojo/middle/funcs_shared.py:4050:1: error: non-trivial conversion in 'var_decl'
mojo/middle/funcs_shared.py:4066:1: error: non-trivial conversion in 'component_ref'
```

The dominant family is now implicit declarations of cross-module helpers
in the single-TU closure (the `emit_funcs`/`emit_exprs`/`emit_methods`
helpers called from `cpp_core.py`, `emit_resolve.py`, `emit_stmts.py`),
with the blocker doc's `ClosureLoader.gen` locus still present at the
tail (`funcs_shared.py:4050`/`:4066`). Bisecting the upstream build is not
bounded inside this doc's scope.

Next step, unchanged and still exactly one build + probe once the upstream
self-host build is green again (fix owned outside this doc): rebuild with
the corrected command above (gb30 form), then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py`
under an 8 GB memslot requiring `42_print_file_stderr identical`. Only on
that observed verdict: delete this doc in the same commit, fix the
hard-README table row and the part-3 doc's prose citation to name the bug
(keyword-name erasure on the self-hosted compiled path), and re-run
`python3 tools/dangling_doc_refs.py --ratchet` to 0.

## Status 2026-12-14 (a20n327 lane, round 4 — reference half fresh-green; no gb30 build, fleet green still unreported; probe NOT run)

Branch `work/a20n327-gir-selfhost-worklist-part7-pa` at base `eea906ce8`.
No code change this round; the only edit is this Status. The `_gen_print`
normalisation (`kw_name = ggc._ggc_as_str(kw_name)` at
`mojo/backend_gimple/emit_infra.py:13879`), corpus program
`tools/pydiff_corpus/funcs/42_print_file_stderr.py` (registered in
`tools/pydiff_ok.txt:296`) and probe test named above are unchanged and
present on this tree (the earlier deleted gcc-failures blocker doc's fix
`0df15425b` is an ancestor of this base).

Regression check first, per scope: the regressed-build doc's latest Status
(a20n304 round 1) records the scan fix `b4c7e0669` landed on master via
`237042a19` (verified an ancestor of this base), the per-module
`full_arg_pairs` refusal gone, pin/neighbours/`stdlib-syntax` green — but
the fleet gb30 confirmation still pending, the doc not deleted, and no
fleet green reported. The sibling confirmation lane a20n320's branch sits
at that same land commit (`237042a19`) with no confirming commit yet, so
its gb30 build is still in flight on this base lineage. Per scope the gb30
build is therefore NOT run this round (it runs only once the regression
doc reports fleet green on master; running it now would duplicate the
sibling lane's in-flight same-base build). No probe verdict is claimed.

For the record, the still-unconfirmed regression's first diagnostic
verbatim (lane a20n296 measurement at base `828400795`, as filed in that
doc; not re-measured here because no build was run):

```
# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused
mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
```

Reference half re-measured fresh on this tree today, unchanged:

- `python3 test_gir_selfhost_worklist_part7_part2.py` with `SELFHOST_OUT`
  unset: structural half PASS (1 `kw_name` normalisation via
  `ggc._ggc_as_str` before the `'file'` comparison; funcs/42 registered),
  probe half FAIL naming `SELFHOST_OUT`, exit 1 by design.
- `python3 tools/pydiff.py tools/pydiff_corpus/funcs/42_print_file_stderr.py`
  under an 8 GB memslot: `1 programs: OK 1`, peak 0.3 GB, child exit 0.
  CPython runs the program cleanly (exit 0; stdout gets the plain and
  sep/end lines, stderr gets the two `file=sys.stderr` lines).
- `python3 tools/dangling_doc_refs.py --ratchet` at base today: exit 0
  (no file gained a citation of a deleted doc).

Next step, unchanged and still exactly one build + probe once the upstream
self-host build is reported fleet green again (fix owned outside this
doc): rebuild with the fleet gb30 form
(`python3 tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py build <abs-out>`,
no nested `memcap.py` wrapper), then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7_part2.py`
under an 8 GB memslot requiring `42_print_file_stderr identical`. Only on
that observed verdict: delete this doc in the same commit, fix the
hard-README table row and the part-3 doc's prose citation to name the bug
(keyword-name erasure on the self-hosted compiled path), and re-run
`python3 tools/dangling_doc_refs.py --ratchet` to 0.
