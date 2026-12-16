# Gate: modcache is red on master

**Job:** `modcache`. Filed by the full gate at `6196455bc`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py modcache`), then fix the cause.
Do not skip or mark the test.

## What the fix-gate-gimple-lint round measured (2026-12-15)

The red case is `test_stage2_3_dylib_and_cas`'s size guard
(`test_module_cache.py:211`, threshold 6144 bytes):

    FAIL  stage2: client object is tiny (<6KB)  6536 bytes

The client is the small unnamed-unit program at `test_module_cache.py:167-172`,
compiled with `compile_to_gimple_linked(client)` and `gcc -fgimple -c`.

Narrow repro (one stage, no full-file run): import `test_module_cache` and call
`tmc.test_stage2_3_dylib_and_cas(tempdir)` -- it builds the 2-function `s2lib`
module via `bsd.build`, compiles the client, and prints the size check.

Measured on this tree:

- At `6196455bc` (the verify run's master): **6536 bytes**.
- With the gimple-lint fix (`mojo/backend_gimple/module_gen.py`: unnamed units
  stop emitting the `_mojo_moduleattr_get_root`/`_set_root` pair -- commit
  `a1092978d` on `work/fix-gate-gimple-lint`): **6352 bytes**. The root
  accessor was 184 bytes of the object; the remaining ~208-byte overage is
  NOT that accessor and is NOT fixed by it.

The threshold's last measurement was **4080** (2026-10-04, per the comment
above the check); the client has since grown ~2.2 KB from other codegen
changes landed between then and now. Two candidate directions, the lane's
call:

1. Find the growth (the guard's stated purpose is that BODIES must not land
   in the client; past growth was "a CALL into the runtime registry and not a
   body in the client" -- inspect the client object's symbols/sections to see
   what the ~2.2 KB is) and withdraw whatever does not belong.
2. Re-measure and raise the threshold per the "clear the number and keep the
   teeth" rule the comment above the check documents (two 1024 increments
   above the measurement, as the previous bumps did).

## Gate ledger

- **Last known working:** `bec8246dbd` integrate fix-rescue-gate-formal-doc-truth
- **First known not working:** `2f5b172ec1` Fix stdlib dylib build: string pool forward declarations, variadic function signatures, and multiple definition errors
- **Seen red in the full gate at:** `3ab1f88319` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-3ab1f883.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-modcache.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.
