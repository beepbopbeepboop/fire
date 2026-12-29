# Gate: gimple is red on master

**Job:** `gimple`. Filed by the full gate at `3ab1f88319`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py gimple`), then fix the cause.

## Measured failures (2026-12-29, `python3 test_gimple.py` on master 939057ce1)

`Results: 539 passed, 2 failed`:

1. `every_ast_mutation_site_invalidates_the_walk_memo` — the original red
   (2 problems), the one this doc was filed for.
2. `dict_pop_default_is_passed_to_the_runtime` — `compiles=True
   missing=['mojo_dict_pop_int_kw (']`. NOT caused by the no-default-pop
   landing (its new arm is gated on `not _dflt_given`, inert for this
   defaulted pop; the tagged arm's condition is byte-identical to master's).
   Root cause: `5bd90be5d` (CODEGEN unknown-domain pop with default: route to
   tagged spelling) added `or not gen._dict_val_is_known(ov)` to the tagged
   arm, and the test's dict is an annotation-only `Dict[Int, Int]` PARAMETER —
   measured: `val_known` False (no observed store), so
   `d.pop(i, -1)` now lowers to `mojo_dict_pop_tagged (d, _t7, _t5)` instead
   of the typed `mojo_dict_pop_int_kw` the test's `must_have` expects. The
   behavior the test pins (the default reaches the runtime; `-1` is present in
   the generated C) still holds through the tagged spelling — the expectation
   is stale, not the lowering. Next step: either update the test's `must_have`
   to the tagged spelling (and keep a known-domain case — one that observes a
   store first — on the typed `_kw` spelling), or give this test's dict an
   observed store so its value domain is known; then re-measure the whole file
   (the job's registration stays `disabled=` until EVERY failure here is green,
   because the job is red on either failure alone).

## Re-measured 2026-12-29 — a THIRD red, new since the 939057ce1 measurement

`python3 test_gimple.py` on the no-default-pop landing's merged tree (commit
`1c5023a88`, verification run): `Results: 538 passed, 3 failed`. Failures 1
and 2 above are unchanged (the walk-memo check, and the stale defaulted-pop
`must_have` with the same `missing=['mojo_dict_pop_int_kw (']` signature);
the third is new:

3. `dynamic_attribute_runtime_getattr_miss_calls_raise_attributeerror` —
   the test reads `runtime/fire_runtime.c` and requires
   `mojo_raise_attribute_error` within a FIXED 2200-char window from
   `int64_t mojo_obj_getattr`'s start. Measured: the first call sits at
   offset 2301 — identically in the merged tree AND in master `4a77e01ab`
   (the function's bytes are identical in both; the landing's only
   `.c` hunks are the dict-pop ones), so it is NOT caused by the landing.
   Root cause: `a2899a5ee` (codegen: x.handlers on an opaque word reads the
   field when a class declares one) grew the function's body past the
   window — the same growth the 1200 -> 2200 widening absorbed once
   before. The runtime is correct; the test's window is the stale part.
   Next step: widen the window, or better, scan to the function's own end
   instead of a fixed char count (every future body growth re-breaks a
   fixed window), then re-measure the whole file — the job stays
   `disabled=` until every failure here is green.

## Gate ledger

- **Last known working:** `bec8246dbd` integrate fix-rescue-gate-formal-doc-truth
- **First known not working:** `f97aa395a7` Merge branch 'master' of up:net/chatgpt/claude/mojo-reference
- **Seen red in the full gate at:** `3ab1f88319` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3ab1f883.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-gimple.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
