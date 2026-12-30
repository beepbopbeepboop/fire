# FORMAL: PEP 750 t-strings — what the proof model still does not state

The bug as filed (no `Template`/`Interpolation` model; the proof generator
stated the placeholder text's address) is fixed: `.py` t-strings build a real
`Template` that the model and both proof generators describe.  A `.mojo`
t-string is rendered text and the proof generator refuses it by name.  The
round-by-round history is in this file's git log.

## Status

### 2026-12-29: the Done-when's test passes again, with Lean

`test_a_tstring_value_proof_states_the_built_template` was failing whenever
`lib/ProofLib` was built (it skips its Lean layers otherwise, so the failure
did not show): its with-field arm64 layer wrote the source as `tf.moj`, which
is rendered text since 2026-12-26.  It now writes `tf.py`.  Its neighbour
pinned `f"{t}"` as refused; it generates on both architectures, and the pin
says so.

## Done when

The three items below are closed or moved to docs of their own.

1. **The returns theorem at the default `-M 6144`.** For a callee entered
   twice under a condition (`return f(n) + f(n)`) it checks at `-M 8192` only.
   Factor its nested continuation into one per-entry lemma.  Aliasing the two
   walks' certificates was tried and reverted: the signature-carrying alias
   times out the flow proofs.
2. **A range loop in a followed callee** refuses on arm64 (`unsupported cbz
   taken continuation`), pinned by
   `test_range_loop_in_a_followed_callee_refuses_by_name`.  Needs a per-visit
   exit predicate over the call site's `ret_to`, then a back-edge tail
   generalised to flow order.  `_gen_range_loop` already takes `model_name`.
3. **`f"n={n}"` gets no proof on arm64** (x86-64 generates).  Measured
   2026-12-30: the semantic model is emitted; what refuses is the CFG walk,
   on a runtime callee that calls back into the image (no return-address map
   for it).  The general f-string programme, not a Template one.

The ELF runtime container has its own doc.
