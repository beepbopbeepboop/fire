# FORMAL x86 endtoend memory ceiling over 8GB: pin the generated-text cost baseline for both stems

Part 1 of bugs/hard/FORMAL_x86_endtoend_memory_ceiling_over8GB.md (see its SPLIT line).

## Goal

Make the two over-ceiling proofs measurable without running Lean. A real peak
measurement costs 2231 s (`wide_expr`) / 1587 s (`list_literal_index`) of wall
time (`formal/proof_memory_peaks.json`, measured 2026-11-24), so no fast-tier
test can use the peak itself as its signal. Pin the *generated-text* cost shape
of both stems instead, so parts 2 and 3 can be iterated and regression-checked
text-only, and part 4 can tell whether a text reduction actually coincided with
a peak reduction.

Add `test_formal_x86_endtoend_hval_cost_baseline.py` (repo root, beside
`test_formal_x86_64_endtoend_memory_ceiling.py`, whose regex style for reading
`have hval{k}` / `have hmem{k}` lines out of `emit_terminates` output it should
reuse). It emits both proofs with `formal.x86_64_endtoend_test.emit_terminates`
(no Lean process) and pins, per stem: total chars, `have hval` / `have hmem` /
`have hs` / `have hstep` / `have hdec` counts, memory-cell conjunct lines
(`mem_read_bytes s{k}.mem …` plus `mem_read_bytes i0.mem …` in `hval`
statements), peel applications (`mem_read_bytes_write_same|above|below`)
total and distinct, `(by decide)` count, `x86_eff_addr` mentions, identical
`hmem` proof lines (total and distinct), and the largest `native_decide` count
on any single line (the `all_bytes` `And.intro` term).

Measured baseline to reproduce (2026-12-08, text-only emission):

    wide_expr           503226 chars, 5 hval, 155 hmem, 178 hs/hstep, 1 hdec,
                        0 peel apps, 35 cell conjuncts, 914 (by decide),
                        1071 x86_eff_addr, 155 hmem simp-only lines (1 distinct),
                        1231 native_decide on the widest line
    list_literal_index  297235 chars, 94 hval, 86 hmem, 98 hs/hstep, 9 hdec,
                        108 peel apps (81 distinct), 940 cell conjuncts,
                        207 (by decide), 223 x86_eff_addr,
                        86 hmem simp-only lines (1 distinct),
                        787 native_decide on the widest line

The two stems have different shapes — `wide_expr` is an hs/hmem step chain with
almost no `hval`, `list_literal_index` is 94 `hval` facts carrying ~940 cell
conjuncts — which is why they are parts 3 and 2 respectively, not one part.

## Acceptance

`python3 test_formal_x86_endtoend_hval_cost_baseline.py` passes and pins the
counts above for both stems (the test's own counting helpers define the exact
regexes; if a helper's count differs from the table, the helper is wrong, not
the table — fix the helper and say so in the commit). The test must fail if the
emitter's text shape changes without the pin being updated deliberately, and
parts 2/3 update the pin in the same commit as their reduction. No production
code changes in this part.

## Done when

Test: `test_formal_x86_endtoend_hval_cost_baseline.py`
Command: `python3 test_formal_x86_endtoend_hval_cost_baseline.py`
(Text-only emission, no Lean; fails today only because the file does not exist.)
