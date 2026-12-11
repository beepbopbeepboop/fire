# FORMAL x86 endtoend memory ceiling: hoist the shared simp set out of the wide_expr hblk chain

Part 2 of `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`
(see its SPLIT line). Runs ONLY if part 1's measured peak of the split text
is still above 6554 MB. If part 1 fits, close this part with a commit that
says so and file nothing.

## Goal

Option A from the parent doc's plan. In `formal/x86_64_endtoend_test.py`'s
`emit_terminates`, the 11 `rw [x86_exec_go_exit_step …]` path chains repeat a
~25-name `simp` list at every step (10 distinct `hc*` branch facts, `hdec4`,
4-8 `x86_*` defs); only the `hsK` state equation changes. Emit one `have` per
path holding the shared names, and make each step's simp call reference it, so
each step's simp proof terms are smaller and the text shrinks by ~165 KB of
the 525 KB text.

Note the split from part 1 is already in place: `_emit_leaf_rw` emits
`have hblk<m>` blocks at `CHAIN_BLOCK`. The hoist must compose with that, not
replace it.

## Acceptance

- The emitted `wide_expr` text is smaller; `PINNED["wide_expr"]["chars"]` in
  `test_formal_x86_endtoend_hval_cost_baseline.py` is updated in the same commit
  to the new measured value. Every other pinned count is unchanged, and
  `all_goals sorry` counts do NOT change (they are the counted holes).
- The shared-name list is emitted once per path, and each step's `simp` call
  uses it. The hoisted form must elaborate; the Lean check below is the proof.
- Do not raise `CEILING_MAX_MB`, and do not touch `PROOF_MEMORY_MB` (part 3).
- Text-only lines drop by ~165 KB; the peak effect is unmeasured here. The
  peak is measured in part 3 (heavy, alone under memslot).

## Done when

Test: `test_formal_x86_endtoend_split_chain.py` (Lean elaboration of the split
chain at `chain_block=2` and `chain_block=16` on `ifonly`, under
`python3 tools/memslot.py --gb 8`, about 1.7 GB peak).
Command: `python3 tools/memslot.py --gb 8 --label split-chain -- python3 test_formal_x86_endtoend_split_chain.py`

The hoisted text must still elaborate with 0 errors in that test. Also run
`python3 test_formal_x86_endtoend_hval_cost_baseline.py` (text-only, fast) so the
pin change is checked, but the named Done-when test is the split-chain test.

## Status

- Filed 2026-12-10 by the replan of
  `bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB-part4-part1.md`.
  Not started. Gated on part 1's measured peak exceeding 6554 MB.
- 2026-12-10 (worker round, gate check; no emitter change landed). Gate
  checked against `formal/proof_memory_peaks.json`: the `wide_expr` record is
  still the pre-split measurement (peak 7987 MB, `ran_at` 2026-12-10T11:57:13Z,
  no `text_sha256`). So part 1's peak for the split text is unmeasured and
  this part's gate ("runs only if the measured split-text peak > 6554 MB") is
  unresolved. Option A is NOT applied: it would change the 525225-char text
  that part 1's pending integrator measurement must read, invalidating that
  ~2 h run. `test_formal_x86_endtoend_hval_cost_baseline.py` passes (2/2) on
  the current text. Next: once part 1's record carries `text_sha256` and the
  peak is known, if it exceeds 6554 MB, implement option A (shared simp set
  hoisted per path, `PINNED["wide_expr"]["chars"]` updated, verified by
  `test_formal_x86_endtoend_split_chain.py` under memslot --gb 8).
- 2026-12-10 (round 7, planning round: gate still unresolved; no emitter change
  landed; the doc stays open).
  - Measurement state, re-read this round: `formal/proof_memory_peaks.json`
    `wide_expr` is still the pre-split record (peak 7987 MB, returncode 1, fields
    `lean_version, mem_limit_mb, peak_rss_mb, ran_at, returncode, stem, wall_s`,
    NO `text_sha256`). Part 1 round 6 says the same. The split-text peak is
    therefore still unknown, and this part's gate ("runs only if the split-text
    peak > 6554 MB") cannot be decided by a light worker: the measurement is a
    ~2 h `tools/measure_proof_peaks.py wide_expr` run under memslot that the
    integrator owns. Nothing here changes until it lands.
  - Why no option A edit this round, even though the plan is clear: any emitter
    edit changes the 525225-char text that the pending measurement reads, and it
    would apply option A before the gate has said it is needed. Both break the
    doc's own sequence ("if part 1 fits, close this part … file nothing").
  - Correction to option A's mechanism (found by reading the emitter, so the next
    round does not repeat the wrong plan). The Acceptance text says "emit one
    `have` per path holding the shared names, and make each step's simp call
    reference it". A `have` cannot hold a simp set: `simp [h]` takes one rewrite
    rule per NAME, so a `have` that holds facts still needs every name cited at
    every step, and the text does not shrink. The per-step list is built in
    `_path_simp(forms, path, extra)` (`formal/x86_64_endtoend_test.py` ~2560): it
    is `path` (the per-step `hs` name, which DIFFERS per step) plus
    `sorted(names)`, where `names` = `extra` (the `hc*` cases) plus
    `_SIMP_FORMS` of the forms on the path. Only the `sorted(names)` part is
    shared between steps of one path, and it is constant between forks.
    Two Lean-legal forms that do shrink the text:
      (i) a per-path conjunction hypothesis: `have hshared : hc1 ∧ … ∧ hdec4 :=
          ⟨…⟩` and cite `hshared` once (simp splits a conjunction of hypotheses
          into its conjuncts as rewrite rules). Only the `hc*` / `hdec4` names
          bundle; the `x86_*` DEFINITIONS are not propositions and still need
          their names listed.
      (ii) a per-path tactic macro, emitted once at top level before the theorem:
          `macro "x86_simp_p<n>" h:ident : tactic => `(tactic| simp [$h, <shared
          names>])`, with each step's `rw` argument `(by x86_simp_p<n> hs<k>)`.
          The `hs<k>` argument is per step, so it stays a macro parameter. This
          covers the defs as well, so it saves the most text.
    Recommended: (ii), because the `x86_*` defs are most of the ~25 names. The
    macro is new Lean syntax in generated output and has not been elaborated
    anywhere in this tree; the first thing to verify is that the macro elaborates
    on `ifonly` at `CHAIN_BLOCK` 2 (the split-chain test).
  - Exact sites: `_emit_leaf_rw` (~line 4037, the `have hblk` emitter); the
    per-step `step_rule` construction (~4530-4550, `_Rule(... _path_simp(fs_path,
    (hs_in or ("hs%d" % k),), extra=cases) ...)`, where `prev_defs` is computed
    ~4524); `CHAIN_BLOCK` (~4078). The macro emission belongs in the file
    header/`emit_terminates`' caller, and must not change the text of any stem
    whose `chain_block` is None (`test_default_is_unchanged` must still hold for
    `ifonly`).
  - Gate decision, in order (owner's/integrator's call):
    1. Integrator runs `python3 tools/measure_proof_peaks.py wide_expr` alone
       under memslot. The record must carry `text_sha256` (the freshness test
       then goes green on the right text).
    2. If the peak is <= 6554 MB: close this part. Delete this doc in the commit
       that says so, and run `python3 tools/dangling_doc_refs.py --ratchet`.
    3. If the peak is > 6554 MB: implement form (ii) here. Pin
       `PINNED["wide_expr"]["chars"]` to the new measured value; the
       `all_goals sorry` counts do not change. Quick tests:
       `test_formal_x86_endtoend_split_chain.py` (memslot --gb 8) and
       `test_formal_x86_endtoend_hval_cost_baseline.py`. Then the integrator
       re-measures.
  - The doc stays open.
- 2026-12-10 (round 8, planning round: the two Lean facts that form (ii) depends
  on are now measured on a toy file; gate still unresolved; no emitter change).
  - Gate state re-read: `formal/proof_memory_peaks.json` `wide_expr` is still the
    pre-split record (peak 7987 MB, returncode 1, `ran_at` 2026-12-10T11:57:13Z,
    no `text_sha256`). The split-text peak is unmeasured. Option A is not applied
    for the reason round 7 gives: it would change the text the pending
    integrator measurement reads.
  - Measured (`lean` 4.32.2 from `formal.lean.find_lean`, run under
    `python3 tools/memslot.py --gb 8`, scratch file `.tmp/hyg3.lean`, exit 0):
    1. A macro may take a simp lemma as a parameter:
       `macro "shp" h:Lean.Parser.Tactic.simpLemma : tactic =>
       `(tactic| simp [$h, f])` and call it `shp hc1` with `hc1` a local. Passing
       the name as an argument works under hygiene. The category must be
       `Lean.Parser.Tactic.simpLemma`; `h:ident` and `h:term` both FAIL with an
       "Application type mismatch ... simpStar, simpErase, simpLemma" error.
    2. A macro that names a local literally (`simp [hc1, f]`) does not see the
       caller's `hc1` under hygiene (`Unknown identifier hc1✝`). It works only
       with `set_option hygiene false in macro ...`.
  - Consequence for form (ii): the per-path macro must take EVERY caller-local
    `hc*`/`hdec*`/`hs*` name as a `simpLemma` parameter, or be emitted under
    `set_option hygiene false in`. Global `x86_*` definition names are not
    locals, so they can stay literal in the macro body without hygiene off.
    Recommended: parameters for the locals, literal defs, no hygiene flag, which
    keeps the macro's text hygienic.
  - Not yet verified: that such a macro elaborates on `ifonly` at `CHAIN_BLOCK`
    2 (the split-chain test). The toy check does not establish that the
    `x86_*` defs, the `hc*` case list, and the `hs<k>` argument elaborate
    together at scale; that remains the first step of the implementation round.
  - The doc stays open. Gate decision unchanged: integrator measures
    `wide_expr` alone under memslot; if the peak is > 6554 MB, implement (ii)
    here with the parameterized macro above.
