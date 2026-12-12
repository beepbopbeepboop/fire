# GATE coverage: `test_runtime_fp16_param_x86_64.py` is registered in no bucket

Found 2026-12-12 while fixing `gate-formal-shlex`. The `test_suite.py` estate
check fails on it:

    FAIL  the estate: every test file is run by something, or says why not: not run by
          any registered spec, not in UNREGISTERED, and in no declared family: ...
          test_runtime_fp16_param_x86_64.py, ...

## Why it matters

That file is the only regression pin for the `__fp16` x86_64 runtime fix
(`dbf65dd72`). Its root cause took the `formal-shlex` job red at `6ecdfabe92`
(`clang` rejected `mojo_half_to_bits(__fp16 v)` on the x86_64 runtime build). With the
test in no bucket, nothing runs it, so the same regression could come back unseen.

## Expected

`test_runtime_fp16_param_x86_64.py` is registered in `tools/suite.py` in a bucket
(most likely `x86` or `check`, since it is a single clang cross-compile on Darwin
and skips elsewhere), measured under `tools/memslot.py --gb 8` before it is
named, and the estate check passes for it.

## Exact next step

1. Measure: `python3 tools/memslot.py --gb 8 --label fp16 -- python3 test_runtime_fp16_param_x86_64.py`
   (passed in 4.6 s on `work/bug-gate-formal-shlex`).
2. Register it with `test('runtime-fp16-param-x86-64', [PY, 'test_runtime_fp16_param_x86_64.py'], ...)`
   and add it to the bucket it belongs in.
3. Rerun `python3 test_suite.py` and require the estate line to drop that file.

Note: this is separate from `bugs/GATE_run_wall_budget_residue_census_fp16_test.md`,
which is about the file's `600` timeout literal. That doc's fix changes the
same file, so coordinate with it before editing (`python3 tools/control.py claims`).
