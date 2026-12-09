# GPU offload validation NVIDIA part 7: sanitizer report names the inlined frame (`sanitize_address_inlined.mojo`)

## Goal

At `-O3`, a `--sanitize address` build whose out-of-bounds write happens
in a small helper that the optimiser inlines into its caller still
reports the *inlined* function's frame (`step_b` in Modular's
`sanitize_address_inlined.mojo`) in the ASan stack report — not only the
outermost wrapper frame. Modular symbolises this with `atos -i`; in this
tree the pin is the function name appearing in the ASan report text.

Depends on part 6 (`--sanitize address` plumbing must exist first).
Parent: `bugs/hard/GPU_offload_validation_nvidia.md` (remaining part 4
work; Modular marks the case `UNSUPPORTED: asan, system-linux`).

## Measured today (2026-12-09, this tree)

- Nothing to measure yet end-to-end: `--sanitize` is not recognised
  (part 6's measurement — `Error reading --sanitize`, exit 1), so no
  ASan binary, inlined or otherwise, exists today.
- The ingredients part 6 establishes are the ones this part builds on:
  clang ASan build with `-fno-omit-frame-pointer` (`test_ptr_registry.py:1419`
  pattern) and `-g3` as the default debug flag (`driver.py:199`).
  Whether `-O3` on the generated C keeps `step_b` as a named frame in
  the ASan report (debug line info vs frame pointers vs inlining
  collapsing the name) is unmeasured — measuring the `-O3` report text
  for a two-function probe is the worker's first step.

## Scope

- `driver.py` sanitizer build (from part 6): ensure the `-O3` sanitizer
  build keeps frame pointers (`-fno-omit-frame-pointer`) and debug info
  (`-g`, not `-g0`/stripped) *without* disabling the inlining the case
  is about — no `-fno-inline` escape hatch, and no `opt_flag` override
  that silently drops `-O3`.
- Generated-C naming: if the measurement shows the helper's name lost
  (e.g. the C emitter renames/inlines at its own level or the symbol is
  localised away), fix the seam the measurement names — the generated
  function name for a Mojo `def` is the contract, and the same name must
  survive into the binary's symbol table for the ASan report to print.
  Keep the fix in the one place that names generated functions; do not
  special-case the probe's name.
- macOS `atos` invocation is explicitly not required: ASan prints frame
  function names itself when symbols are present.

## Out of scope

- Line-number precision in the report, `-O0` behaviour (part 6), other
  optimisation levels, and any GPU case.

## Acceptance

- `fire.py build --sanitize address -O3` of a probe whose small helper
  performs the out-of-bounds write: running the binary exits non-zero
  and stderr contains `heap-buffer-overflow` AND the helper's name
  (`step_b` in the probe) in the reported stack.
- The `-O0` control (same probe, part 6 shape) still reports the helper
  frame, and a clean `-O3` sanitizer build of hello-world still runs
  with no report.
- The non-sanitizer `-O3` build of the probe is byte-for-byte unaffected
  in behaviour (builds/runs as today; its CAS key does not collide with
  the sanitizer build's).

## Done when

`python3 test_gpu_offload_validation_nvidia_part7.py` exits 0. The test
(new, next to part 6's test) builds through `tools/memslot.py --gb 8`,
skips with a clear reason only if clang is absent, and cleans up its
binaries.
