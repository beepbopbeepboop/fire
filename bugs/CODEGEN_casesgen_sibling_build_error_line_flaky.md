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

## Done when

`python3 test_concrete_type_arg.py` passes (the value-attribute shapes such as
`exp.dtype` / `self.length` are refused as type arguments), AND a cold
`fire.py build` of `test_casesgen_dataclass_ctor_literal_union.py` on a scratch
`GMOJO_HOME` exits 0 with no `error:` on stdout or stderr and no `skip` line for
`std/simd.mojo`. The doc is deleted in the commit where both hold.

## Status (2026-12-11, round 2): partial fix landed; the second instance remains

Landed in this round (behaviour changed, quick test passes):

1. **The bogus instance is refused.** The first failing instantiation was
   `SIMD[exp.dtype, self.length]`, the `else` branch of `SIMD.__pow__`
   (`std/simd.mojo` ~1255), elaborated in an isolated unit where `exp` is an
   unbound `SIMD[_, _]`. `exprtypes._is_concrete_type_arg` accepted `exp.dtype`
   and `self.length` as concrete (no brackets, not `Self`, not one letter). A
   value attribute of an in-scope variable (lowercase head and tail) is now
   refused, and `test_concrete_type_arg.py` pins it (it returned True for both
   shapes before the change, verified against `HEAD`'s `exprtypes.py`). With the
   instance no longer built, its three gcc errors are gone.
2. **gcc rejections are no longer retried.** `monomorphize.instantiate`'s loop
   retried a positive exit three times, reproducing the same stderr each time
   (`attempt 1 of 3` ... `attempt 3 of 3`). It now retries only a signal-killed
   gcc and raises at once on a rejection, with one attempt recorded.

Measured facts that correct the earlier Status above:

- **The error text reaches stderr through a `skip` line, not a retry print.**
  `build_stdlib_dylib`'s per-module skip embeds the elaboration `RuntimeError`
  (with its gcc stderr) as `skip ../new-modular/Mojo/stdlib/std/simd.mojo:
  elaboration: N generic struct elaboration(s) failed ...`. The build exits 0
  because a degraded module is skipped and the program falls back. So the
  `error:` lines are on stderr (measured: `err.txt`, none on `out.txt`).
- **The failing instance is NOT always float64.** Cold run 1 (before the change)
  failed on `SIMD_5_dtype_14_exp_x002Edtype_6_length_16_self_x002Elength`, the
  `exp.dtype` instance above. Cold run 2 (after change 1) failed on
  `SIMD_5_dtype_14__x002Ebfloat16_6_length_1_2`, i.e. `SIMD[.bfloat16, 2]`
  (the `else` branch of `__pow__` for a bfloat16 exponent, which is a real
  concrete instantiation). The earlier "float64 `_mlir_type` does not resolve"
  reading was from the first instance's name, which is a bogus instance.
- **The remaining defect (the second instance).** In the kept
  `mojo_inst_*/SIMD_5_dtype_14__x002Ebfloat16_6_length_1_2.mojo` the alias is
  `comptime _mlir_type = __mlir_type[`!kgen.simd<`, 2._mlir_value, `, `,
  .bfloat16._mlir_value, `>`]` and the field is `var _mlir_value: Self._mlir_type`.
  `elaborate.resolve_struct_aliases` (mojo/middle/comptime_fn.py:755) folds a
  TYPE alias by textual substitution only (`_type_alias_text`), so the field's
  annotation stays the `__mlir_type[...]` bracket spelling. `types._mojo_type`
  (mojo/middle/types.py:2251) handles only the dotted `__mlir_type.<name>` form,
  so the bracket form falls through to `int64_t` (C line 831/836). Every
  float-returning intrinsic on the value then mis-types (`_t4 = __builtin_floor
  (_t3)` into an `int64_t`), which is the 3 gcc errors per attempt.

Cold run after both changes (scratch cache `GMOJO_HOME=.tmp/cas-s2`):
`rc=0`, 3 `error:` lines on stderr, 1 `skip ... simd.mojo` line, and the binary's
stdout matches CPython. So the driver still fails on this run. The flake's
cause (why some cold runs reach the bfloat16 instance and some do not) is NOT
measured yet.

### Next step (for the next round)

1. Resolve the bracket form. The clean place is a `__mlir_type[`!kgen.simd<`, N,
   `, `, D, `>`]` alias: evaluate `N._mlir_value` and `D._mlir_value` in
   `resolve_struct_aliases` (the `_Evaluator` already decides dtype values, see
   `dtype_name`), and rewrite the alias to a spelling `mlir.type_to_c` can map.
   DECISION NEEDED first: how a `!kgen.simd<N, D>` field is represented when N > 1
   (one scalar word, as the `int64_t` fallback implies, or a vector). The current
   `MLIR_TYPES` table has only scalar spellings (`mojo/middle/types.py` ~2251,
   `mlir.py:81`). Read how `SIMD[DType.float32, 16]` is laid out today before
   choosing.
2. Quick test: extend `test_concrete_type_arg.py` (or a sibling) with the
   `SIMD[.bfloat16, 2].__floor__` shape: a cold build with `GMOJO_HOME` scratch
   must produce no `error:` and no `skip ... simd.mojo`.
3. Then re-run the cold sibling build 3x on fresh scratch caches to measure the
   flake, and delete this doc only if the `## Done when` clause holds.

## Status (2026-12-11, round 3): bracket-form MLIR alias resolved; the return type is the remaining gap

Landed this round (behaviour changed, quick tests pass):

1. **`__mlir_type[...]` bracket spellings map to C.** `types._mlir_bracket_type_ctype`
   reads `__mlir_type[`!kgen.simd<`, N, `, `, D, `>`]` and returns the scalar C
   type of `D`, following the existing SIMD scalar erasure (one C scalar whatever N).
2. **The alias folds into the field.** `comptime_fn._TYPE_MENTION_HEAD` now accepts
   `__mlir_type` as a type head, so `resolve_struct_aliases` replaces the field's
   `Self._mlir_type` with the bracket text. Measured in the kept instance C:
   `int64_t _mlir_value;` became `__bf16 _mlir_value;` (before the fold it was
   the bare alias and erased to int64_t).
3. **bfloat16 has a C type.** `bfloat16` maps to `__bf16` in `_DTYPE_CTYPE`, and
   `__bf16` joins the ir type lattice (`BF16`, `BASE_TYPES`, `RANKED_SPELLINGS`,
   `BASE_WORDS`, `ranked`), `_SCALAR_FLOAT_TYPES`, `generated_dispatch._FLOAT` (rank 1,
   tied with `__fp16`; the spec `doc/gimple-type-system.md` is updated and
   `generated_dispatch.py`'s `_FLOAT` hunk matches the regenerated output).
   `test_type_lattice_predicates.py` pins the new member.
4. **Regression test:** `test_mlir_bracket_type.py` (fold + 8 annotation shapes).
   Fails on the pre-round-3 snapshot (`HEAD`, `int64_t` for each shape and the fold
   returns None), passes now.

Still failing (measured, cold scratch `GMOJO_HOME`, `fire.py build` of a
`SIMD[DType.bfloat16, 2]` `__floor__` repro): rc=0, 3 `error:` lines, 1
`skip ... simd.mojo`, and the binary segfaults (the module is skipped).

The three errors are now on the **return** type, not the field: the instance's
`__floor__` is emitted `__GIMPLE int64_t SIMD_..._floor__(...)`, so
`_t4 = __builtin_floor(_t3)` (where `_t3` is the `__bf16` field) is assigned to
an `int64_t` temp. The `-> Self` return of a scalar-erased bfloat16 SIMD resolves
to `int64_t`. Traced so far: `mojo/tsolve/lower.py:ret_ctype` maps a solved kind
`'int'` (or anything not `float`/`struct`) to `int64_t`, and the solver's `struct`
answer for `Self` of a SIMD instance goes through `gen._resolve_type` (not yet
traced to where SIMD's struct kind is decided; `mojo/tsolve` has no SIMD mention).
`emit_methods.py`'s scalar `__floor__` arm (`is_double`/`is_c_float`) does not
apply because the receiver is a struct, not a scalar.

### Next step (for the next round)

1. Find where the `Self` return of `SIMD[.bfloat16, 2]` gets solver kind `int`
   (start: `sol.ret_ctype` callers `emit_funcs.py:2909/3098/3187`; then the
   `Self`/struct kind producer in `mojo/tsolve`). The right answer is the scalar
   C type of the element dtype (`_simd_dtype_ctype`), the same answer the
   `SIMD[...]` annotation path already gives (`types._mojo_type` `SIMD` arm).
2. Quick test: `test_mlir_bracket_type.py` gains a `ret_ctype` shape, or a cold
   build of the `SIMD[DType.bfloat16, 2]` `__floor__` repro with `GMOJO_HOME` scratch
   must produce no `error:` and no `skip ... simd.mojo`.
3. Then the flake measurement (cold sibling build 3x) and the Done-when clause.

Not verified: the stdlib compile (`compile_stdlib.py`) and `build_stdlib_dylib.py`
(integrator's job). The `__bf16` change reaches every `Scalar[DType.bfloat16]` and
`SIMD[.bfloat16, N]` annotation, so the `skip` count must be compared before and after.

## Status (2026-12-11, round 4): the bf16 elaboration is removed; the flake is not closed

Landed this round (behaviour changed; the regression test fails on the pre-round
tree and passes now):

1. **`SIMD[DType.bfloat16, N]` is scalar-erased at the constructor.** `__bf16` was
   missing from `emit_calls._CAST_SCALAR_CTYPES` (`__fp16` was there), so
   `SIMD[DType.bfloat16, 2](1.5)` fell through to the struct constructor and
   elaborated the stdlib SIMD struct for that instance. That instance is the source of
   the three `invalid conversion in gimple call` errors.
2. **`__bf16` / `__fp16` are scalars for method dispatch.** Both were missing from
   `emit_methods._lmc_scalar_receiver`'s `_ALL_SCALARS`, so a method call on a narrow
   float receiver went to `_lower_struct_method_call` with a struct named `__bf16`
   (a weak "unavailable in compiled mode" stub at run time).
3. **Narrow-float `__floor__` / `__ceil__` / `__trunc__`.** `emit_methods`' libm arm
   now covers `__bf16` / `__fp16` by widening to `float`, calling `floorf` etc., and
   narrowing back (gcc rejects a `double`-returning libm call assigned to a narrow temp).

Regression test: `test_simd_narrow_float_floor_build.py`. A cold `fire.py build` on a
scratch `GMOJO_HOME` of `SIMD[DType.bfloat16, 2]` floor/ceil/trunc, requiring exit 0, no
`error:`/`skip` line, and stdout `1.0 2.0 1.0`. Pre-change: FAIL (`error:` + `skip ...
simd.mojo`). Post-change: PASS.

Measured, and what it does NOT settle:

- The sibling `test_casesgen_dataclass_ctor_literal_union.py` cold build on a scratch
  home FAILED once (rc 0, 3 `error:` lines, 1 `skip ... simd.mojo`, the same bf16
  instance) with these changes in place, after 4 minutes. Its other runs were clean:
  48 fixed-seed cold builds (`PYTHONHASHSEED` 1..8 and 11..50) and 10 unseeded ones,
  all rc 0 and no skip, each about 11 s. The one failing run took 4 minutes against
  about 11 s for the clean ones, so it is likely that the failing run also invoked gcc
  on the bf16 instance (not measured directly). So the failure rate is roughly 1 in
  60 cold runs. The trigger that makes elaboration reach the
  SIMD bf16 struct on some runs is NOT identified. `trace_inst`-style monkeypatching
  of `monomorphize.instantiate` in-process saw no elaboration on the clean runs,
  so the next step is to capture a FAILING run's stack, not a clean one.
- The **`## Done when`** clause is therefore NOT met: the doc is kept.
- Printing a `__bf16` scalar shows its bit pattern (`print(y[0])` -> `16320`). Filed
  separately: `bugs/CODEGEN_bf16_scalar_print_shows_bits.md`.

### Next step (for the next round)

1. Reproduce the FAILING case. Loop the cold sibling build (no `PYTHONHASHSEED`, or
   1..200 seeds, each ~11 s clean) under a scratch `GMOJO_HOME` until one run skips
   `simd.mojo`; keep its scratch home and stderr. Then find the elaboration that
   requests `SIMD[.bfloat16, 2]` on that run (the `mojo_inst_*` dir it keeps is the
   instance; the caller is in `elaborate.py` / `monomorphize.instantiate`, and the
   failing runs are the ones where gcc is invoked for the instance).
2. Decide whether the instance should be elaborated at all: a `SIMD[bf16, N]` whose
   methods all lower through the scalar arms should never need a struct instance. If
   the elaborator still requests one, its `-> Self` return must resolve to `__bf16`
   (the `SIMD[...]` annotation answer), and the constructor body must return the
   scalar, not a `SIMD *`.
3. Done-when: a 3x cold sibling build (scratch homes) with no `error:` and no `skip`, plus
   `test_simd_narrow_float_floor_build.py`, `test_concrete_type_arg.py` and
   `test_mlir_bracket_type.py` passing. Then delete this doc (`git rm`) with
   `dangling_doc_refs.py --ratchet`.
