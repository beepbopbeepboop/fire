# GIR self-host worklist part 7 part 1 part 1: prove the padding-loop LOOKUP-view fix in the self-hosted binary

Split from `bugs/focus/GIR_selfhost_worklist-part7-part1.md`. The source half of that doc has landed:
`mojo/backend_gimple/emit_stmts.py` `_gen_stmt_ExprStmt` now reads the by-name padding loop's LOOKUP
name as `ggc._ggc_as_str(_kwn_names[_pos])` (line ~7698), the same view as the `kwarg_dict` keys and
the value twin's `emit_calls.py:16099`. It was `_as_str(...)`. The reference side is already correct
(`tools/pydiff.py` on funcs/41 prints `1 programs: OK 1`), so what is still open is the self-hosted
binary's verdict for the two probed programs.

## Goal

Show, against a self-hosted binary built from the current tree, that a statement-level keyword bound to
a DECLARED parameter is observed by the self-hosted `.ci` the same way the reference observes it:
funcs/41 (by-name padding into declared slots) and funcs/26 (`**kwargs` dict packing) both `identical`.

## Acceptance

- The self-hosted `.ci` for `tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` is
  `identical` to the reference's. The reference output is `1 20 30`, `1 20 30`, `1 10 100`,
  `1 20 100`, `1 10 7`, so the self-hosted run must print the same five lines (in particular
  `show(1, b=20)` prints `1 20 100`, not `1 10 100`).
- The self-hosted `.ci` for funcs/26 stays `identical` (the landed 254d330b8 `**kwargs` normalisation
  must not regress).
- If funcs/41 is NOT identical with the landed fix, this part is not done: record the measured
  `.ci` diff in this doc and the lookup shape that still misses, and leave the doc open.

## Done when

With a built self-hosted binary in `<dir>`:

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py

prints `identical` for both funcs/26 and funcs/41 and exits 0. It exits non-zero when `SELFHOST_OUT` is
unset (as it does today), so it cannot pass by skipping.

Caveat, stated plainly: the probe itself is cheap, but the binary it needs is not. Building it is the
one heavy step and it belongs to the integrator, not to a light worker:

    python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>   # ~15 min, ~10 GB
    SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py

The part is proven only when that probe run is green. Until a binary exists, a light worker can only
land the reference half, which already passes.

## Notes

- Do not change the landed `_ggc_as_str` line to make the probe pass. If the probe shows a mismatch,
  the cause is in the lookup or key shape, and that is the finding to record.
- On a green probe, delete this doc with `git rm` in the same commit, and run
  `python3 tools/dangling_doc_refs.py --ratchet`. The original `bugs/focus/GIR_selfhost_worklist-part7-part1.md`
  keeps its SPLIT line and is not deleted by this part.
- The default-name `_as_str` sites (`emit_stmts.py` ~7679 and ~7709) are NOT part of this part; they are
  `GIR_selfhost_worklist-part7-part1-part2`.

## Status — 2026-12-13 (lane a20n20-gir-selfhost-worklist-part7-pa, branch `work/a20n20-gir-selfhost-worklist-part7-pa`, base `529f60aa1`)

Planning round: no code change. The source fix is landed and the reference half passes;
the only remaining step is the integrator's self-hosted build + probe, which this round
attempted and could not get admitted (measured below). No defect in the landed LOOKUP
line was found, so there is nothing to edit under `mojo/backend_gimple/`.

Measurements on this tree (HEAD `529f60aa1`):

1. Locus present. `mojo/backend_gimple/emit_stmts.py:7815` in `_gen_stmt_ExprStmt`'s
   by-name padding loop reads `_kwn_here = ggc._ggc_as_str(_kwn_names[_pos])`.
   Both landing commits are ancestors of HEAD: `c7f6f7b64` (this LOOKUP fix) and
   `254d330b8` (statement `**kwargs` key normalisation). The structural quick guard
   `test_gir_selfhost_worklist_part7_part1.py` passes both parts (lookup view is
   `ggc._ggc_as_str`; funcs/41 registered and reference-matches CPython), exit 0.
2. Reference half green. `tools/pydiff.py` on
   `tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` → `OK 1`;
   CPython prints the Acceptance's five lines (`1 20 30`, `1 20 30`, `1 10 100`,
   `1 20 100`, `1 10 7`). Named test with `SELFHOST_OUT` unset exits 1 with its
   designed FAIL line, so it cannot pass by skipping.
3. Separate finding, not this part's Acceptance: `tools/pydiff.py` on funcs/26 is
   `WRONG` vs CPython — first differing output line is 15, `describe(**extra)` with
   `extra = {"m": 5, "n": None}`: CPython prints `len(kwargs)` = `2`, the compiled
   reference prints `0` (output lines 1–14 match, so explicit-key packing works;
   statement-level `**dict`-variable unpacking packs empty). This part's funcs/26
   criterion is `.ci`-identical to the reference, not CPython-equal, so a green probe
   must not be read as "funcs/26 is correct". If pursued, that is its own doc; the
   locus to read first is the statement path's dict-unpacking pack
   (`_pack_kwargs_dict` and its callers in `_gen_stmt_ExprStmt`).
4. No reusable binary for this tree. The self-host CAS fingerprint (which includes
   the build source directory) has no entry for a fresh checkout, and self-hosted
   binaries left by other lanes in the shared temp dir come from trees diverging in
   57 of 161 self-host inputs (including `emit_stmts.py`) — not built from this tree,
   so a probe against one would not be proof for this doc.
5. Own build attempted 2026-12-13 and never admitted: memslot 30 GB reservation +
   memcap 30 GB + `tools/selfhost_probe.py build` queued for the full 3600 s shell
   timeout (72/96 GB in use, 7 ahead, system used 107/120 GB when first queued),
   then SIGTERM; no binary produced and no process left running. The blocker is
   machine admission only — the build never started, so no compiler error was
   observed either way.

Exact proving steps for the integrator (unchanged from above, now with the queue
caveat measured): build once under a 30 GB memcap/memslot reservation (`--gb 8`
under-reserves a build whose observed peak in sibling lanes is 13–16 GB), then

    SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py

expecting `identical` for both funcs/26 and funcs/41, exit 0. On green: `git rm` this
doc in the same commit, run `python3 tools/dangling_doc_refs.py --ratchet`, and fix
any citation it names (the parent hard doc's SPLIT line and the part-2 doc both name
this part's stem without a `.md` suffix). On a funcs/41 `DIFFERENT` verdict: record
the measured `.ci` diff here and read, in order, the `kwarg_dict` key-build view in
`_gen_stmt_ExprStmt`, the `_kwn_names` element view, and only then the default-name
`_as_str` sites (part-2 territory). Do not edit the landed line at `:7815` to make
the probe pass.

## Status — 2026-12-13 (round 2, lane a20n191-gir-selfhost-worklist-part7-pa, branch `work/a20n191-gir-selfhost-worklist-part7-pa`, base `a14d7eee7`)

Partial/planning round: no code change. The build blocker moved — this round the
30 GB reservation was admitted and the build ran, but gcc compilation of the
generated C failed at HEAD, so no binary exists and neither the ladder sanity
check nor the Done-when probe could run. The reference half was re-verified
and one round-1 finding is now closed on this tree.

Measurements on this tree (HEAD `a14d7eee7`, which includes `1c1b478ff`,
`c7f6f7b64` and `254d330b8`):

1. Reference half still green, locus present. `test_gir_selfhost_worklist_part7_part1.py`
   passes both parts, exit 0 (the padding lookup is
   `ggc._ggc_as_str(_kwn_names[_pos])` at `mojo/backend_gimple/emit_stmts.py:7986`).
   `tools/pydiff.py` on funcs/41: `1 programs: OK 1`; CPython prints the
   Acceptance's five lines. With `SELFHOST_OUT` unset,
   `test_gir_selfhost_worklist_part7.py` still exits 1 with its designed FAIL
   line, so it cannot pass by skipping.
2. Round-1 finding 3 is gone on this tree: `tools/pydiff.py` on funcs/26 is now
   `1 programs: OK 1` (was `WRONG` at output line 15, `describe(**extra)`).
   No separate doc for that locus is needed from this measurement; the funcs/26
   criterion here remains `.ci`-identical to the reference, not CPython-equal.
3. Build admitted this round (round 1 never was), then failed in gcc:
   `tools/memslot.py --gb 30 --minutes 60` run directly against
   `tools/selfhost_probe.py build <dir>` (no nested memcap; memslot applies
   the ceiling). At queue time the ledger was 96/96 GB reserved with 0 ahead
   and system used 72.0 GB of the 120 GB cap; it was admitted a few minutes
   later when sibling holds freed, and ran under a 30 GB ceiling to a measured
   peak of 17.9 GB. gcc then failed (`build failed`, child exit 1, no
   `mojo_selfhost` produced): 26 distinct error lines in three files —
   `fire_compiler.py:10841,10843,10967,11104` expected expression before `(`,
   `:11241` invalid argument to gimple call; `gimple_codegen.py:5696`
   expected expression before `-`, `:5697` non-trivial conversion in
   `integer_cst`; `myinterpreter.py:1504-1507` `_MojoFloatLiteralType` has no
   member `_clscell_infinity`/`_nan`/`_negative_infinity`/`_negative_zero`,
   `:2608/:2634` `frozendict`/`sentinel` has no member `_clscell___slots__`,
   `:5266` invalid argument to gimple call / non-trivial conversion,
   `:9019,9028,9407,9417,9418,9420,11984` expected expression before `(` with
   `:9021,9030,9344,11985` invalid argument to gimple call. These are
   self-host-build failures at HEAD, not evidence about the landed lookup
   line, which was not edited.

Exact next steps, in order:

1. Fix the self-host gcc build at HEAD first (independent of this part):
   read the generated `.ci` at the `#line` sites above, grouped by shape —
   parenthesised-call expected-expression sites, `_clscell_*` member sites,
   and invalid-gimple-call sites — and land the first error of each shape.
   Do not use a sibling lane's binary as proof for this doc.
2. Once that build is green, rebuild from this tree under a 30 GB memslot
   reservation, run the ladder sanity check (`print(1)` probe), then:
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py`
   expecting `identical` for both funcs/26 and funcs/41, exit 0.
3. On green: delete this doc in the same commit, rewrite the single
   `.md`-path citation of it in `bugs/focus/GIR_selfhost_worklist-part7-part3.md`
   to prose naming the bug (the bare-name mentions in the hard part-1 doc
   and in part-2 carry no `.md` suffix), and run
   `python3 tools/dangling_doc_refs.py --ratchet` expecting zero NEW.
   No `OPEN_WORK.md` regeneration in that commit.
