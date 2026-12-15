# `test_gimple_symbol_decl_agreement.py` is red on master, standalone

**Test:** `test_gimple_symbol_decl_agreement.py` (not registered in
`tools/suite.py`). Found 2026-12-15 while placing a regression case for the
`gate-gimple-lint` fix; that case went into `test_gimple_lint.py` instead
because this file was already red before the fix was applied.

## What was run

    python3 tools/memslot.py --gb 8 --label test-decl-prefix -- \
        python3 test_gimple_symbol_decl_agreement.py

## What was seen

Exit 1 with 77 `CYCLE:` failures, every one of the shape

    FAIL  CYCLE: <symbol> declared with 2 shapes: [('int64_t', ()), ('int64_t', ('...',))]

i.e. the same symbol collected once with an empty parameter tuple and once
with a variadic `...` tuple, from the emitted TU's preamble (weak/variadic
stubs such as `Span_as_bytes`, `_getpw_linux`, `sync_parallelize`).

Identical with the `gate-gimple-lint` fix (`635d31b2a`) present and with it
reversed (`git apply -R` of the `mojo/middle/infra_infer.py` hunk): the
failure set does not change, so it is pre-existing on `80f32be82`-era master
and unrelated to that fix. No copy of this test's output exists in the gate
logs because the test is not registered in any suite bucket.

## What was expected

Either the test passes standalone, or it is registered in `tools/suite.py`
(with `expect=`/`disabled=` naming this doc if knowingly red), so its state
is visible to the gate instead of only to whoever runs it by hand.

## Exact next step

Decide which side is wrong for the preamble's variadic weak stubs:

1. If two spellings of one stub (`()` vs `('...',)`) are an accepted emitted
   form, teach `_param_types`/`_top_level_decls` in the test to normalise a
   lone `...` parameter list against the empty one, and re-run standalone.
2. If they are an emitter defect (one symbol, two parameter shapes — the
   invariant this test exists to pin), fix the stub emission and keep the
   test as-is.

Then register the test in `tools/suite.py` (or record here why it stays
unregistered) and delete this doc in the same commit that makes it pass.
