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
