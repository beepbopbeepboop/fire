#!/usr/bin/env python3
"""The analyzer build's timeout clocks the build, not its wait for memory.

Regression for TEST_analyzer_build_timeout_counts_memslot_queue: the build used to
be `subprocess.run(['memslot.py', ...], timeout=RUN_TIMEOUT)`, so a machine whose
budget was full raised TimeoutExpired while the build was still queued.

Scaled down so it runs in seconds: a 8 GB budget, a holder process that owns all
of it for a few seconds, and a probe whose queue wait is longer than its timeout.
The probe must still pass, and it must have waited, or the test proves nothing.
"""
import json, os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_analyzer_build as tab  # noqa: E402  (run_admitted lives there)

HOLD_S = 4.0       # how long the holder keeps the whole budget
PROBE_TIMEOUT = 1.5  # shorter than the queue wait, longer than the probe's own run
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print("PASS  " + name)
    else:
        failed += 1
        print("FAIL  " + name + ("  " + detail if detail else ""))


def env(d):
    # Hermetic: a private ledger, an 8 "GB" budget, no inherited reservation, no backfill.
    return dict(os.environ, MEMSLOT_DIR=d, MEMSLOT_BUDGET_GB="8", MEMSLOT_HELD="",
                MEMSLOT_SNEAK_MAX_GB="0")


def holders(d):
    try:
        with open(os.path.join(d, "ledger.json")) as f:
            return json.load(f).get("holders", [])
    except (OSError, ValueError):
        return []


def main() -> int:
    with tempfile.TemporaryDirectory(dir=tab.SCRATCH) as d:
        e = env(d)
        # The probe runs IN this process, so the in-process reservation must see the same
        # hermetic ledger and budget as the holder. Inherited MEMSLOT_HELD would make the
        # probe "covered" and it would never queue.
        os.environ.update(e)
        holder = subprocess.Popen(
            [sys.executable, "-c",
             "import sys, time; sys.path.insert(0, %r); import memslot\n"
             "with memslot.Slot(8, 'holder'):\n"
             "    time.sleep(%r)" % (os.path.join(HERE, "tools"), HOLD_S)],
            env=e)
        try:
            deadline = time.time() + 10
            while not holders(d) and time.time() < deadline:
                time.sleep(0.05)
            check("holder owns the whole budget before the probe starts", bool(holders(d)))

            t0 = time.time()
            try:
                r = tab.run_admitted([sys.executable, "-c", "print('ran')"], 8, "probe",
                                     PROBE_TIMEOUT)
                timed_out = False
            except subprocess.TimeoutExpired:
                r, timed_out = None, True
            waited = time.time() - t0

            check("a queued probe is not failed by its timeout", not timed_out,
                  "queued %.1fs against a %.1fs timeout" % (waited, PROBE_TIMEOUT))
            check("the probe actually queued behind the holder (test is not vacuous)",
                  waited > PROBE_TIMEOUT, "waited only %.1fs" % waited)
            check("the probe's command ran and exited 0",
                  r is not None and r.returncode == 0 and "ran" in r.stdout,
                  "" if r is None else "rc=%s out=%r err=%r" % (r.returncode, r.stdout[:200], r.stderr[:200]))
        finally:
            holder.wait()

        check("the probe's reservation is released when it exits", holders(d) == [])

    print("Results: %d passed, %d failed" % (passed, failed))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
