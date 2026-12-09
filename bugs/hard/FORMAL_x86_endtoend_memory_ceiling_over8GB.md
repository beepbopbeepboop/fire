SPLIT: FORMAL_x86_endtoend_memory_ceiling_over8GB-part4 (part1 landed: the generated-text cost baseline is pinned by test_formal_x86_endtoend_hval_cost_baseline.py; part2 landed: each distinct peel triple is named once, pinned by test_formal_x86_endtoend_peel_named_once.py; part3 landed: one named memory-invariance fact per register-only form, pinned by test_formal_x86_endtoend_hmem_named_once.py)

SPLIT: FORMAL_x86_endtoend_memory_ceiling-part3 (landed the per-proof ceiling mechanism and wide_recv's entry; this doc covers the two stems whose ceiling exceeds 8192 MB).

# FORMAL_x86_endtoend_memory_ceiling: two proofs still exceed the 8192 MB ceiling

## Symptom, measured

    python3 tools/measure_proof_peaks.py  (measured 2026-11-24)

    wide_expr           peak 7987 MB -> needs 10240 MB ceiling (exceeds 8192)
    list_literal_index  peak 6963 MB -> needs 8704 MB ceiling (exceeds 8192)

Both stems were measured under `-M 8192` with the memory ceiling harness.
The per-proof ceiling mechanism (part 3 of FORMAL_x86_endtoend_memory_ceiling)
can only raise a proof's `-M` up to `CEILING_MAX_MB = 8192` (the machine's
memslot reservation). These two proofs need more than 8192 MB, so they stay
out of `PROOF_MEMORY_MB` and still fail under the corpus default of 6144 MB.

`wide_recv` fit under 8192 MB (peak 6349 MB -> ceil_to_512 = 8192 MB) and is
now in the table. This doc covers the two that do not fit.

## Why the memory is needed

`list_literal_index` has a 47-successor, 26-lemma scale (the coverage run's
report). Its per-step `hval` chain exists because one `simp` over the whole
chain did not finish in 1500 s on `wide_recv` (`emit_value_facts`'s docstring
records the measurement). The cost moved from wall-time to memory, and these
two files are where the memory form bites.

`wide_expr` was measured at 7987 MB -- just under the 8192 MB ceiling, but its
rule-based ceiling (ceil_to_512 of peak x 1.25) would be 10240 MB, which
exceeds the machine's reservation limit.

## Next step

1. Reduce the per-step `hval` chain cost: the simp set re-normalizes the nested
   `mem_write_bytes` `ite` at every step on the long paths. The addresses they
   peel should be reduced once and named, so the per-step facts are cheaper.
   This is the `hval` chain cost reduction from the original bug's step 2.
2. After the cost drops, re-measure each stem's peak. When a stem's measured
   peak fits under 8192 MB with the 1.25 margin, it can be added to
   `PROOF_MEMORY_MB` (see part 3 of the bug).

## Done when

`wide_expr` and `list_literal_index` elaborate to completion (`PROVED`, or
`PROVED` with a counted hole named), and no generated proof in the corpus is
rejected by the `-M` ceiling.
