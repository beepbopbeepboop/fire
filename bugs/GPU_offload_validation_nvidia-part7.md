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

## Status (2026-12-09, worker round 2 — measured on master; blocked on branch base)

**Part 6 IS on master now** (`50ac78564` plumbing, `932b8a348`/`1a31aa295`
landing; its doc is gone from master). This branch
(`work/bug-gpu-offload-validation-nvidia-part7`, base `f15b80442`) is 116
commits behind master and has no `--sanitize` code, so the blocker named
below is gone on master but the branch cannot run the test. Rule 4 forbids
rebasing, so the measurement was taken from a `git archive master` snapshot
(`.tmp/snap`, scratch only).

Measured on master, probe = the two-function shape from the section above
(`step_b` stores `p[i]` one past a 4-`Int` alloc, `step_a` calls it,
`main` frees), `python3 fire.py build --sanitize address -O{0,3} probe.mojo`:

- `-O3`: exit 134 (ASan abort). Report line:
  `ERROR: AddressSanitizer: heap-buffer-overflow ... WRITE of size 8`,
  frames `#0 step_b_743522 probe.mojo:2`, `#1 step_a_55072c probe.mojo:5`,
  `#2 _gimple_main`, `#3 main`, all at the same PC. `nm` lists
  `T _step_b_743522` and `T _step_a_55072c`, and the binary has no `bl`
  to `_step_b`, so `step_b` IS inlined into `step_a` and its name survives
  through debug info. The inlined-frame case this doc names is already
  correct on master for this probe.
- `-O0`: the same report, same frames.

So the acceptance check's ASan-and-helper-name criterion already holds on
master. What is still missing is the pinning test and the doc deletion.
Next step for the round that has master's part 6 in its base:

1. Add `test_gpu_offload_validation_nvidia_part7.py` next to part 6's test.
   It builds the probe above with `--sanitize address -O3` and `-O0` under
   `tools/memslot.py --gb 8`, asserts non-zero exit, and asserts stderr
   contains `heap-buffer-overflow` and `step_b`. Skip only when clang is
   absent. Clean up the binaries. Use a volatile or read-back store if the
   write is ever made dead (the store above is observable through `p[0]`'s
   so keep the OOB write observable with a volatile store or read-back, or
   `-O3` can delete it and the test becomes vacuous).
2. Keep the `-O3` non-sanitized build check as a second assertion
   (exit 0, `42` printed) for the "CAS key does not collide" acceptance.
3. Then `git rm bugs/GPU_offload_validation_nvidia-part7.md` and run
   `python3 tools/dangling_doc_refs.py --ratchet` in the same commit.

The `-O3` hello-world sanitized check is not measured yet.

## Status (2026-12-09, planning round — no code landed)

Blocked on part 6, and the clang-level premise is not what breaks.

- Part 6 is NOT landed: `bugs/GPU_offload_validation_nvidia-part6.md` still
  exists, `fire.py`/`driver.py` have no `--sanitize` handling, and the
  `bug:GPU_offload_validation_nvidia-part6` claim is held by another worker.
  This part's `Done when` test (`fire.py build --sanitize address -O3`)
  cannot run until part 6 lands. Writing the test now would fail for the
  wrong reason, so no regression test was added this round.
- Measurement (clang directly, the toolchain part 6 will use): a two-function
  probe, `step_a` (noinline) calling `static inline step_b` which does a
  `volatile long` store one past a `malloc(4*8)` buffer, built with
  `clang -g -fsanitize=address -fno-omit-frame-pointer`:
  - `-O0`: `heap-buffer-overflow ... in step_b`, frames `#0 step_b`, `#1 step_a`.
  - `-O3`: identical report, frames `#0 step_b`, `#1 step_a`. The inlined
    frame is still named, from debug info.
  - Without `volatile` the `-O3` build deletes the dead OOB store and exits 0,
    so the probe in the acceptance test must make the write observable
    (volatile or a read-back), or the test is vacuous.
- So the optimiser does not drop the name at the C level. The open question is
  whether the Mojo emitter's generated C keeps `step_b` as a named, non-static,
  non-renamed function that reaches the binary's symbol table at `-O3`. That
  needs part 6's sanitizer build to measure end-to-end.

- Measurement (2026-12-09, Mojo emitter, no sanitizer): the same two-function
  shape written as Mojo (`def step_b(p: UnsafePointer[Int], i: Int)` stores
  through the pointer, `def step_a` calls it, `main` allocs/calls/frees) built
  with `python3 fire.py build probe.mojo -O3 -o probe_o3` (about 4 minutes
  wall-clock). The binary runs and prints the stored value. `nm` shows both
  helpers as external (`T`) symbols: `_step_a_743522` and `_step_b_743522`.
  So the default `-O3` path keeps the helper's name in the symbol table with a
  per-definition numeric suffix (`_<name>_<id>`), and the name is not renamed
  away or localised. The acceptance check should match the substring
  `step_b`, not the exact symbol. Still unmeasured: whether `step_b` is inlined
  into `step_a` at `-O3` in this probe (it is kept as a symbol either way), and
  whether an `always_inline`/`static` helper loses its symbol. That needs a
  probe that forces inlining and the generated C, which the next round can
  produce with the part-6 `--sanitize address -O3` build.

**Next step (after part 6 lands):** build the part-7 probe through
`fire.py build --sanitize address -O3` and `-O0`, and grep the stderr for
`heap-buffer-overflow` and `step_b`. If `step_b` is missing at `-O3` only,
check the generated C for `static`/`always_inline` on the helper and for a
renamed or localised symbol (`nm` on the binary). Fix the naming seam in the
emitter, not in the driver. Then add `test_gpu_offload_validation_nvidia_part7.py`
with a volatile OOB store, and delete this doc in the commit where it passes.

## Status (2026-12-09, worker round 3 — fix already on master; pinning test added)

The defect is not present on master. Measured on a `git archive master`
snapshot (scratch only; this branch is 155 commits behind master and has no
`--sanitize` code), with the new `test_gpu_offload_validation_nvidia_part7.py`
(committed here): `-O3` and `-O0` `--sanitize address` builds of the
`step_b`/`step_a` probe both exit non-zero, report `heap-buffer-overflow`,
and name `step_b` in the stack; the plain `-O3` build runs with no sanitizer
report. Passes in about 4.5 min under `tools/memslot.py --gb 8`.

On this branch's base the same test fails with `Error reading --sanitize`
(exit 1), i.e. for the wrong reason, as expected.

Remaining, not doable on this branch (rule 4 forbids rebasing it): once the
branch is integrated onto master, run `test_gpu_offload_validation_nvidia_part7.py`
there, then `git rm bugs/GPU_offload_validation_nvidia-part7.md` and run
`python3 tools/dangling_doc_refs.py --ratchet` in that same commit.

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
