# TEST: test_analyzer_build.py build step times out while queued for memory

## What I ran
`python3 test_analyzer_build.py` on a machine with the memslot budget nearly full
(`memslot: ... 94.0 of 96.0 in use, 4 ahead in line: waiting`).

## What I saw
The build subprocess (`tools/memslot.py --gb 8 -- fire.py build ...`) hit the test's
`RUN_TIMEOUT = 300` and raised `TimeoutExpired`, a traceback instead of a FAIL line.
Running the same build directly afterwards took 4m36s wall, of which the real
compile was far less: memcap reported peak 0.9 GB, child exit 0.

## What I expected
The test should time the compile, not the wait for the memory reservation. A busy
machine should produce a queue delay, not a spurious failure.

## Next step
Start the RUN_TIMEOUT clock after memslot admission (or give the build step its own
timeout that excludes queue time). Simplest honest fix: have memslot print an
admission event and have the test run the build with a timeout sized for the
compile itself, or drop the outer timeout and rely on memcap's 20-minute time limit.
