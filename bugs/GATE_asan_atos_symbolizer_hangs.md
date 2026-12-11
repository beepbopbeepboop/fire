# GATE: ASan symbolization hangs — `atos -i -p <pid>` never returns on this host

## Symptom

Any AddressSanitizer binary whose report needs symbolizing BLOCKS for ever
inside ASan's own report printing: the process writes the report header and
then sits at 0 CPU waiting for the `atos` child it spawned, which never exits.
The report is truncated mid-stack and the program never finishes.

This makes `test_gpu_offload_validation_nvidia_part7.py` red on this host (its
whole probe is "the ASan report names the inlined `step_b` frame"). It is a
HOST fact, not a compiler one: no assertion in the test is ever reached.

## What was run, what was seen (2026-12-11)

    python3 tools/memslot.py --gb 8 --label gpu-build -- \
        python3 fire.py build -o probe_asan -O3 --sanitize address probe.mojo
    ./probe_asan > out 2> err          # HANGS

    $ wc -c out err
       0 out
     248 err
    $ head -3 err
    =================================================================
    ==22174==ERROR: AddressSanitizer: heap-buffer-overflow on address ...
    WRITE of size 8 at 0x60300027e430 thread T0
    (the report stops here — the next thing it does is symbolize #0)

    $ ps -o pid,ppid,etime,time,stat,command -ax | grep atos
    22190 22174   07:25  0:00.00  S  /usr/bin/atos -i -p 22174
    (parent 22174 IS the ASan probe; 7 minutes of wall, 0.00 s of CPU — blocked,
     not starved. A second lane's probe in work-9962 had the identical child.)

The same binary with the symbolizer off finishes immediately:

    ASAN_OPTIONS=symbolize=0 ./probe_asan   # rc=134, 3420 bytes of report

and `atos` does not need the ASan report at all to show the hang — the LIVE
form blocks on any pid, including an Apple-signed shell:

    /usr/bin/atos -i -p $$   <<< "0x100550ae4"     # killed by `alarm 20`

while the OFFLINE form returns immediately:

    /usr/bin/atos -o ./probe_asan -arch arm64 0x100550ae4   # rc=0

So `atos`'s live-task (`-p <pid>`) path is what blocks, not the sanitizer
runtime, not the compiler, and not this worktree's build.

Host: `sw_vers` = macOS 27.2.1 (26B131), arm64.

## What it costs

Both of the test's bounds report the same verdict on HEAD and after
`GATE_run_wall_budget_still_load_reachable-part19` converted its run:

* HEAD (120 s wall `timeout=`) — `subprocess.TimeoutExpired` after 120 s.
* after (CPU-bounded `run_captured`, 120 s wall BACKSTOP kept) —
  `exec_budget.BudgetExceeded('wall')` after 120 s, naming the block rather
  than reading it as a run budget.

Either way the row is red for the host, so the part19 conversion deliberately
kept the file's 120 s backstop instead of the 1500 s default: extending a
known-red row's cost by 12x buys nothing.

## Exact next step

1. Confirm the diagnosis in a plain terminal:
   `atos -i -p $$` then type an address on stdin. If it never returns, this is
   the host, not the tree.
2. Look for a symbolizer that works on this OS: `llvm-symbolizer` (not present
   in this tree's toolchain as of 2026-12-11 — `which llvm-symbolizer` and
   `/opt/local/libexec/llvm-*/bin/` both come up empty). If one is installed,
   point ASan at it — `ASAN_SYMBOLIZER_PATH=/path/to/llvm-symbolizer` — and
   check that `step_b` appears in the report; that is exactly the assertion
   `test_gpu_offload_validation_nvidia_part7.py` makes.
3. If `atos -i -p` is simply broken on macOS 27, the repo's options are
   (a) set `ASAN_SYMBOLIZER_PATH` in the test's build/run environment when a
   working symbolizer exists, or (b) mark the part-7 row with the host
   condition, with this doc as the reason. Do NOT delete the test: its subject
   (the inlined frame staying in the report) is right, only this host's
   symbolizer is not.
