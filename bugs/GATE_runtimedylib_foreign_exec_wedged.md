# GATE: foreign-arch exec (Rosetta/oahd) is wedged on this machine

Residual machine state from the `runtimedylib` gate timeout fixed in
`test_runtime_dylib.py` §5b (bounded harness runs + exec probe). That fix is
landed and the job is green; this doc is the part no repo change can fix.

## What was run, and what was seen

- `python3 test_runtime_dylib.py` (alone, clean tree): hung forever in
  `test_dyld_loads_each_dylib_from_its_own_architecture` at
  `arch -x86_64 harness_x86_64 <dylib>`. Parent blocked in `communicate`;
  child in state `U`, 8 KB RSS, 0.00s CPU, ppid 1.
- The same wedge for a trivial binary: `clang -arch x86_64` hello-world
  (`return 42`) also never returns. `oahd` (pid 960, `_oahd`, up since
  Nov 27) idles at 1:24 total CPU — its translation queue is wedged, not busy.
- One orphaned `harness_x86_64` per hourly verify run since 2026-12-11
  03:07 (pids started 03:07, 04:07, 05:06, 06:07, 07:07, 08:07, 09:07),
  all state `U`. Suite/memcap kills cannot reap a process asleep in the
  kernel; they accumulate until oahd moves again.
- Dec-10 full gates passed the same test in 82-140 s, so this is a machine
  facility change overnight, not code: the bisect pair
  fcfec1796d -> 6ee5e28723 (formal `operator.mojo`) is innocent.

## Expected

`arch -x86_64 <trivial binary>` returns in well under a second, and the
x86_64 dyld subchecks in `test_runtime_dylib.py` run for real instead of
printing the §5b probe skip.

## Exact next step (needs privilege a worker does not have)

Restart Rosetta's daemon as root, e.g. `sudo kill 960` (launchd respawns
oahd; its queued translations are dropped and the U orphans abort), or
reboot. Then confirm with a trivial `arch -x86_64` run and one
`python3 tools/suite.py runtimedylib` with no `skip  dyld-*` lines.
Delete this doc when that run shows the subchecks executing.
