# CODEGEN: `fire.py build` of a casesgen sibling sometimes prints `error:` lines on an exit-0 build

The casesgen build drivers (`test_casesgen_analyzer_p3p2_regressions_build.py`,
`test_casesgen_dataclass_ctor_literal_union_build.py`) fail with
`build exit 0, 9 error line(s)` whenever the build's combined output contains a
line with `error:` in it. On an exit-0 build that is not a build failure, and
the same build sometimes produces no such line.

## What was run (2026-12-11, worktree `work/bug-gate-run-wall-budget-still-load-reac-12`)

- `python3 tools/memslot.py --gb 8 --label x -- python3 test_casesgen_dataclass_ctor_literal_union_build.py`
  on HEAD: **PASS** (`casesgen sibling builds and matches CPython`).
- The same file, same tree, run again a few minutes later, after the
  wall-clock timeout of the p3p2 driver had just fired: **FAIL**, `build exit 0,
  9 error line(s); first: ['attempt 1 of 3: .../SIMD_5_dtype_14_exp_x002Edtype_6_length_16_self_x002Elength.mojo:1651:1: error: invalid conversion in gimple call']`.
- Re-run once more (sequential, after the earlier batch had finished): **PASS** again.
- `test_casesgen_analyzer_p3p2_regressions_build.py` on HEAD: **FAIL**, the same
  9 `error:` lines with exit 0. Re-run on the same tree: **PASS** (a
  p3p2 run earlier that day hit the 300 s wall budget of its compile step instead).

So the same build, on the same HEAD, gives PASS and FAIL on different runs.

## What is expected

A successful `fire.py build` of these siblings prints no `error:` line. A line
like `attempt 1 of 3: ... error: invalid conversion in gimple call` is a
per-attempt diagnostic of a retry, and if the retry succeeds the build should
not present it as a failure.

## What is actually happening (what is known)

- The failing line names `SIMD_5_dtype_14_exp_x002Edtype_6_length_16_self_x002Elength.mojo`,
  a generated monomorphized `SIMD` instantiation in a `mojo_inst_*` temp dir.
  The `invalid conversion in gimple call` text is the GCC-side diagnostic for
  that instantiation, not a fire.py message.
- The lines appear on some runs and not others with identical inputs. The
  unexplained variable is whether the instantiation is compiled fresh or served
  from the CAS (`~/.gmojo/cas`). Not yet verified.
- The drivers scan the whole `stdout + stderr` for the substring `error:` and
  fail on any hit, so a retry diagnostic is indistinguishable from a real error.

## Next step

1. Confirm the cache dependence: run the dataclass sibling build with the CAS
   warm (PASS expected), then force the instantiation to recompile (the
   `--no-cache` flag on `fire.py build`, or a fresh `MOJO_CAS` path) and look
   for the `attempt 1 of 3` lines. Do **not** clear `~/.gmojo/cas` for the
   whole machine; use a scratch cas path.
2. If the cache dependence is confirmed, find why the first attempt's
   `invalid conversion in gimple call` is produced at all for that
   `SIMD_5_dtype_14_..._length_16` instantiation, and whether the retry that
   succeeds is what the build should have used from the start.
3. Separately, decide the driver contract: either a build's pass criterion is
   exit 0 plus no `error:` in the FINAL attempt's output, or the retry
   diagnostics are printed at a level that does not match `error:`.

Not fixed by the run-budget campaign: the drivers' wall budget and their
`error:` scan are unchanged by that work, and both are reported here so the
verdicts above are not read as stable.

## Status (2026-12-11): root cause measured; planning guide (no code fix this round)

Measured this round on a cold scratch CAS (`GMOJO_HOME=<worktree>/.tmp/cas-*`),
never the machine CAS:

- The driver's failing build is reproducible but NOT on every cold run. Five
  cold runs of `fire.py build` on the sibling: 1 FAIL (driver, `build exit 0,
  9 error line(s)`), 4 PASS (`PYTHONHASHSEED` 1 and 2, a mirror of the driver's
  own argv, and one more). So the flake is real; the hash seed is NOT its cause
  (two fixed seeds both passed).
- **The failing C is deterministic.** Recompiling the kept instantiation
  `.tmp/mojo_inst_038lmh11/SIMD_5_dtype_14_exp_x002Edtype_6_length_16_self_x002Elength.c`
  with the same gcc and flags (`gcc-mp-15 -fgimple -fPIC -I<RUNTIME> -c`)
  fails with 3 `invalid conversion in gimple call` errors (`___floor__`
  line 1651, `___ceil__` 1660, `___round___0120be` 1695). Each one is the same
  defect: `_t4 = __builtin_floor (_t3)` assigns a `double` result to an
  `int64_t` temp.
- **Root cause of the errors (type resolution, not the cache):** the
  instantiation's field is emitted as `int64_t _mlir_value;` (C line 836), but
  the Mojo source declares `var _mlir_value: Self._mlir_type` with
  `comptime _mlir_type = __mlir_type[`!kgen.simd<`, self.length._mlir_value,
  `, `, exp.dtype._mlir_value, `>`]`. When the concrete body is elaborated in
  isolation (`monomorphize.instantiate`, a fresh `GimpleGen`), `Self._mlir_type`
  does not resolve to a double-based SIMD type for `dtype = float64`, so it
  erases to `int64_t`, and every float-returning intrinsic on it
  (`__floor__`, `__ceil__`, `__round__`) mis-types.
- **The retry premise in the doc is wrong.** All three `gcc -c` attempts
  (monomorphize.py ~1836-1848) fail with the same stderr: the 9 `error:` lines
  are 3 gcc errors x 3 attempts. The retry is not catching a transient; it
  reproduces the defect three times, then raises `RuntimeError("gcc -c failed
  for the monomorphized ... (3 attempts) ...")`. monomorphize.py's own comment
  says a retry "cannot turn a red into a green" for a deterministic failure,
  and that is exactly what it does here.
- **Why the build still exits 0:** the `CalledProcessError`/`RuntimeError`
  from `instantiate` propagates to the elaborator call site, which catches it
  with a blanket `except Exception` and declines the call (documented in
  `tools/elab_fail_census.py`'s header). The decline is silent, so the program
  falls back and the build succeeds. The `error:` text only reaches stdout or
  stderr on SOME runs, and the path that prints it is NOT yet identified.
  That is the unexplained half of the flake: whether the declined call's
  exception text is printed depends on a state not yet measured (leading
  candidate: whether the failing instantiation is elaborated once, or
  re-elaborated on a later pass that reports the exception).

### Decisions needed (for the next round)

1. **Which half to fix first.** (a) Fix the type resolution so the
   instantiation compiles (the real defect; the build then emits no error on
   any run). (b) Stop the driver seeing the diagnostic (contract change). Fix
   (a) first: (b) alone hides a miscompile that is currently being silently
   declined. Recommended: (a), then (b) only if a legitimate `error:` still
   reaches output.
2. **Retry policy.** Retry only on the transient classes it was written for
   (the child dies of a signal, or cannot write its output), and fail at once
   on a deterministic gcc rejection. This makes the retry diagnostics go away
   by construction. Recommended: adopt this with (a).

### Plan (exact files, ordering, tests)

1. Minimal repro: a Mojo file with `var x = SIMD[DType.float64, 16](1.5);
   print(x.__floor__())` (or the smallest call that reaches `__floor__` of
   `SIMD[float64, 16]`), built with `GMOJO_HOME=<scratch>` and
   `python3 fire.py build -o <bin> <src>` under
   `python3 tools/memslot.py --gb 8 --label x --`. Check the emitted struct
   field type (`grep _mlir_value <kept mojo_inst dir>/*.c`). Expect `int64_t`.
2. Find the resolver that turns `__mlir_type[...]` with `self.length._mlir_value`
   and `exp.dtype._mlir_value` into a C type for an isolated instantiation.
   Start from `mojo/middle/types.py:2251` (the `__mlir_type.` annotation path)
   and `mlir.type_to_c`; the element dtype `float64` must map to `double`.
   Compare with the same type in the `DType.float32` case, which the stdlib
   already compiles. Fix in the shared resolver, not at the call site.
3. Regression test next to `test_casesgen_dataclass_ctor_literal_union.py`
   (or the existing SIMD/casesgen test file): build the minimal repro cold and
   assert no `error:` in combined output and the CPython output match. It must
   FAIL before the fix (the exit-0 + `error:` shape above).
4. Retry policy in `monomorphize.py` `instantiate` build() (the loop at
   ~1836): retry only on a signal/IO failure; raise immediately on a
   deterministic rejection, and do not record it as "attempt N of 3".
5. Then re-run the driver `test_casesgen_dataclass_ctor_literal_union_build.py`
   and `test_casesgen_analyzer_p3p2_regressions_build.py` (both cold, 3x each)
   to close the flake. Quick tests only; the integrator runs compile_stdlib.

Still unmeasured: the exact site that prints the `error:` text on the failing
runs (step 0 for the next round: run the cold build with the driver's argv and
capture `stdout`/`stderr` separately to see which stream the text arrives on).
