# GIR self-host worklist part 7 part 3: close part 7 once both probe verdicts are `identical`

Split from `bugs/hard/GIR_selfhost_worklist-part7.md` (hard). Parts 1 and 2 put part 7's two landed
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
- `bugs/hard/GIR_selfhost_worklist-part7.md`, `bugs/hard/GIR_selfhost_worklist-part7-part1.md` and
  `bugs/hard/GIR_selfhost_worklist-part7-part2.md` are `git rm`'d in that same commit — a fully fixed
  bug's doc is deleted, per `CLAUDE.md` `## Bug docs`, not left with a Status history.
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
- `bugs/hard/GIR_selfhost_worklist.md`'s SPLIT line keeps naming part 7 — do not edit that parent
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
sit in the chain and cite the hard part-1 path — `bugs/GIR_selfhost_worklist-part7-part1-part1.md`
(lines 3, 50, 53; its Done-when is exactly the 26+41 probe) and
`bugs/GIR_selfhost_worklist-part7-part1-part2.md` (lines 3, 59; its probe is funcs/43, reference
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
