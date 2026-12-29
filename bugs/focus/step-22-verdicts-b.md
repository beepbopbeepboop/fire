# step-22 verdicts (chunk b): the x86-64 container budget is what is left

Rows 12-16 and 18-22 of the original table were root `test_*.py` drivers, which
left the sweep's scope in `e66a345f1`; each is refused with a sentence naming the
skipped source or the unsupported construct, so nothing is owed for them here.
Row 17 is `test_llm/dumb_gemm.mojo`. The round-by-round history is in this
file's git log.

## Status (2026-12-29)

`fire.py build --formal --no-prove` on `test_llm/dumb_gemm.mojo`:

- **arm64: builds, and is right.** The binary prints `checksum -4.01171875` and
  `elems 0.109375 0.54296875 -0.7578125 0.18359375 0.41015625`, the same lines
  as the `fire.py build` binary.
- **x86-64: refused.** `a list repetition does not fit in the frame: it needs
  16 bytes and this function has 0 left for containers`. The three `[0.0] * 4096`
  lists are 96 KiB; `X86_64_CONTAINER_BUDGET` (`formal/model/values.py`) is
  16 KiB, `ARM64_CONTAINER_BUDGET` is 128 KiB.

### Decision needed (owner)

The x86-64 figure is deliberate. The two readings:

1. **Raise x86-64 to 128 KiB.** One backend difference disappears. The cost:
   `stack_floor_depth('x86_64')` drops from 480 frames to 60, because the stack
   floor is a budget in bytes (`formal/model/module.py`).
2. **Keep 16 KiB.** `dumb_gemm` on x86-64 then needs its lists somewhere other
   than the frame (a run-time container allocation), which this path does not
   have for a literal repetition.

### Plan for reading 1

1. `formal/model/values.py`: `X86_64_CONTAINER_BUDGET = 131072`; correct the
   comments there, in `formal/model/module.py` (`STACK_FLOOR_BUDGET_BYTES`,
   `stack_floor_depth`) and at `_BLOB_BYTES` in `formal/x86_64_codegen.py`.
2. `lib/X86.lean`: re-check the stack-floor and frame-bound lemmas against the
   new frame size (`formal/x86_64_codegen.py` names the obligation beside
   `_BLOB_BYTES`). Offsets into the region must still fit the disp32 forms.
3. Re-run `tools/formal_fuzz.py`'s `big_blob` row and the recursion-depth pins
   that compare the two machines.
4. Proof: `python3 fire.py build --formal --no-prove --backend=x86_64
   test_llm/dumb_gemm.mojo`, run under Rosetta, must print the two lines above;
   pin it in `test_formal_run.py` beside `REPEAT_FOLD_CASES`.
