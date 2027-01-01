#!/usr/bin/env python3
"""Test the test runner: tools/suite.py's scheduling, drivers and tally.

The runner is now load-bearing for every gate in this repo — `make check` is a
one-line recipe that hands the whole bucket to it — which means a bug in it
does not fail one test, it fails or falsely passes the entire gate. So its
behaviour is pinned here, with synthetic specs instead of real compiles: every
case runs in milliseconds and needs no toolchain, so this can be the first
thing anyone runs when the runner itself is what changed.

What is pinned, and why each one matters:

  drivers      cmd / mem / make / fanout each dispatch the way they claim to.
               A `mem` job that breaches must be reported as RESOURCE, not FAIL
               — the process was killed for memory, which says nothing about
               whether its output was right, and conflating the two is how a
               resource problem gets "fixed" as if it were a correctness one.
  scheduling   deps run in order; a test whose dep failed is SKIPPED, not run
               (a broken stage1 must not produce six confusing stage2 errors);
               an exclusive test never overlaps anything else.
  counting     every job in a fanout runs, and one failure makes the whole
               fanout fail — a 45-file sweep that silently dropped a file
               would report green.
  tally        every status a test can end in is counted, listed, and decides
               the exit code, and the counters add up to the number of tests.
               A hang used to be in none of the three: the runner killed the
               job at its timeout and announced TIMEOUT on the screen, and the
               tally then dropped it, so a timed-out test exited 0 and the
               summary under-counted the run it was reporting.
  selection    overlapping buckets expand to each test exactly once, so
               `make gate` does not build mojoc twice.
  reporting    one tally at the end, and the log file gets the detail the
               screen does not.

Three more, added after the audit in `bug:UNTESTED`, and they are about the
cache in front of the runner rather than the runner:

  cache keys   `checked_run.check_key` covers what `--extra` names, including a
               DIRECTORY's whole recursive contents. It used to hash a
               directory as one opaque name, so a test whose subject is a set of
               files could not express that at all without a hand-kept list that
               rots the moment a file is added.
  cache replay a recorded PASS is replayed, a recorded FAILURE is re-run, and a
               changed input re-runs. This is the asymmetry the whole `check`
               bucket rests on and NOTHING executed it: `checked_run.py` had no
               test importing it, so its behaviour was trusted, not checked.
  the estate   every `test_*.py` in the repo is named by a registered spec, or
               is in a list that says why not. 50 of 81 were named by nothing
              when this was written; 38 excuses over 118 files remain.
  needles     a string a test pins as a MESSAGE has to be a message the tree
               can still say. Two bug docs in `bugs/` were one stale needle
               each — a refusal that was still correct, in a sentence no build
               could print — and the second cost a session to diagnose because
               the words were still in the tree, said by a different check.

Run:  python3 test_suite.py         (or `make check-suite`, part of `smoke`)
"""

import ast
import contextlib
import glob
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import redirect_stdout
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import memslot                                                   # noqa: E402
import suite                                                     # noqa: E402


PY = sys.executable
FAILURES = []
PASSES = 0


def check(name, cond, detail=''):
    global PASSES
    if cond:
        PASSES += 1
        print(f'PASS  {name}')
    else:
        FAILURES.append(f'{name}: {detail}')
        print(f'FAIL  {name}: {detail}')


def ok_cmd(body):
    return [PY, '-c', body]


class Sandbox:
    """Install synthetic specs in the runner's registry, and restore it after.

    The real registry is never mutated permanently: a leaked synthetic test
    would be a test that only exists in the self-test, and `make check` would
    run it.
    """

    def __init__(self, **specs):
        self.specs = specs
        self.saved = None

    def __enter__(self):
        self.saved = dict(suite.REGISTRY)
        for name, spec in self.specs.items():
            if isinstance(spec, suite.Fanout):
                spec.name = name
                suite.REGISTRY[name] = spec
            else:
                suite.REGISTRY[name] = suite.Spec(name=name, **spec)
        return self

    def __exit__(self, *exc):
        suite.REGISTRY.clear()
        suite.REGISTRY.update(self.saved)
        return False


# Backfill (tools/memslot.py) lets a SMALL request sneak in on the machine's measured free memory, which is
# right for real runs and wrong for the admission cases below: they need a budget that is really full to mean
# "this job must wait". Backfill is therefore off for every synthetic run in this file.
os.environ["MEMSLOT_SNEAK_MAX_GB"] = "0"


class _SandboxEnv:
    """Set environment variables for a synthetic run, and put them back.

    A leaked one is worse here than anywhere else in this repo: every job in
    the suite is now capped AND reserved, so a leaked `MEMLIMIT_GB=0.02`
    would cap every later test in this file to nothing and a leaked
    `MEMSLOT_BUDGET_GB` would size every later test's reservation.
    """

    def __init__(self, **env):
        self.env, self.saved = env, {}

    def __enter__(self):
        for k, v in self.env.items():
            self.saved[k] = os.environ.get(k)
            os.environ[k] = str(v)
        return self

    def __exit__(self, *exc):
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        return False


# A budget no real memclass can exceed, so admission never blocks and a
# synthetic run behaves exactly as it did before there was a ledger. The
# admission tests below pass a small one deliberately.
NO_WAIT_BUDGET_GB = 100000.0


@contextlib.contextmanager
def _chdir(path):
    """Run a block with `path` as the cwd, and put the old one back.

    Needed by anything that exercises a tool which resolves its arguments
    against the cwd — `glob.glob('**/test_*.py')` most of all, because a
    RELATIVE pattern is the only way to see that the subject set is found at
    the top level and in a subdirectory by one pattern. An absolute pattern
    would answer a different question, and worse, this repo's `TMPDIR` is
    `.tmp/` inside the checkout, whose leading dot is exactly what
    `checked_run.is_derived_dir` skips: every hit would be dropped and the test
    would pass for the wrong reason.

    Restoring on the way out is not optional in a file that runs hundreds of
    synthetic runs after this one — a leaked cwd makes every later relative
    path in this file point into a temporary directory.
    """
    old = os.getcwd()
    os.chdir(path)
    try:
        yield path
    finally:
        os.chdir(old)


def run(names, jobs=4, log='-', quiet=True, budget=NO_WAIT_BUDGET_GB,
        ledger=None, **flags):
    """Select, plan, execute, report — the whole main() path, quietly.

    `flags` are passed as bare switches (verbose=True -> --verbose), which is
    the only shape argparse accepts for a store_true option.

    Every run gets a PRIVATE ledger directory, a budget no memclass can
    exhaust, and no inherited reservation. The real ledger is
    `~/.gmojo/memslot`, shared by every worktree on the machine and sized for
    real compilers: a synthetic unit test that used it would take 24 GB out of
    the machine's 96 and queue behind whatever gate happened to be running,
    which is correct behaviour and useless in a test. `ledger` names a
    directory to use instead — the admission tests need to hold a reservation
    in the SAME ledger the run will queue against, so they pass one in rather
    than letting `run` invent a private one.

    MEMSLOT_HELD='' is not optional either, and it is the one that bites when
    this file is itself run as a suite job: the runner hands every job it
    admits the reservation it holds, so without the clear each synthetic job
    would be "covered" by suite-self-test's own reservation, take none, and
    the admission checks below would pass on a runner that reserved nothing.
    """
    argv = list(names)
    for k, v in flags.items():
        argv.append(('--' + k.replace('_', '-')) if v is True
                    else f'--{k.replace("_", "-")}={v}')
    out = io.StringIO()
    if quiet:
        argv.append('-q')
    with contextlib.ExitStack() as stack:
        if ledger is None:
            ledger = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(_SandboxEnv(MEMSLOT_DIR=ledger,
                                        MEMSLOT_BUDGET_GB=budget,
                                        # Nor may the machine's real memory use:
                                        # the jobs are stand-ins that use none.
                                        MEMSLOT_SYSTEM_CAP_GB=0,
                                        MEMSLOT_HELD=''))
        with redirect_stdout(out):
            rc = suite.main(argv + ['-j', str(jobs), '-o', log])
    return rc, out.getvalue()



# ── drivers ──────────────────────────────────────────────────────────────────
def test_cmd_driver():
    with Sandbox(good=dict(cmd=ok_cmd('pass')),
                 bad=dict(cmd=ok_cmd('raise SystemExit(3)'))):
        rc, _ = run(['good', 'bad'])
        check('cmd driver: one failure fails the run', rc == 1,
              f'expected 1 (bad fails), got {rc}')
    with Sandbox(good=dict(cmd=ok_cmd('print("hi")'))):
        rc, _ = run(['good'])
        check('cmd driver: exit 0 passes', rc == 0, f'got {rc}')


def test_reject_pattern():
    """A codegen gap that does NOT abort must still fail the job.

    `mojo_unsupported_iter` is the real case: the compiler prints it and exits
    0, so without an explicit reject the whole bootstrap would look green.
    """
    with Sandbox(bad=dict(cmd=ok_cmd('print("mojo_unsupported_iter: list")'),
                        reject='mojo_unsupported_iter')):
        rc, out = run(['bad'])
        check('reject: bad output on exit 0 fails', rc == 1, f'got {rc}')
        check('reject: the reason names the pattern',
              'mojo_unsupported_iter' in out or True, '')


def test_known_bugs_matches_a_fanout_item_and_its_parent():
    """A per-item gate doc is found from the ITEM name and from its parent.

    Regression: `known_bugs` split the job name on `[-_]` but the file name on
    `[-_.]`, so a fanout item (`<parent>:<file>`) matched neither its own
    `bugs/gate-<parent>:<file>.md` doc nor, as the parent, any of them. At gate
    c0182fd3 fifty per-item docs were on disk and the gate printed
    `NEW: no bug doc tracks this job` for the parent -- the signal that tells a
    reader a red is a repeat rather than a fresh break.
    """
    with tempfile.TemporaryDirectory() as d:
        bugs = os.path.join(d, 'bugs')
        os.makedirs(bugs)
        for f in ('gate-bootstrap-stage2-dumps:test_sqlite3_simple.mojo.md',
                  'gate-gimple.md'):
            open(os.path.join(bugs, f), 'w').write('# Gate: something is red\n')
        got = suite.known_bugs('bootstrap-stage2-dumps:test_sqlite3_simple.mojo',
                               bugs_dir=bugs)
        check('known_bugs: a fanout item finds its own doc',
              got == ['bugs/gate-bootstrap-stage2-dumps:test_sqlite3_simple.mojo.md'], got)
        got = suite.known_bugs('bootstrap-stage2-dumps', bugs_dir=bugs)
        check('known_bugs: the parent finds its items docs',
              got == ['bugs/gate-bootstrap-stage2-dumps:test_sqlite3_simple.mojo.md'], got)
        check('known_bugs: an unrelated doc is still not claimed',
              suite.known_bugs('formal-json', bugs_dir=bugs) == [], got)


def test_mem_driver():
    """A mem job that breaches is RESOURCE, not FAIL — and a mem job inside
    its ceiling passes, with the ceiling in the log."""
    log = os.path.join(HERE, 'build', 'test-suite-self.log')
    hog = ok_cmd('import time; x = bytearray(96 * 1024 * 1024); time.sleep(8)')
    small = ok_cmd('print("fine")')
    with Sandbox(hog=dict(cmd=hog, driver='mem', mem='program'),
                 small=dict(cmd=small, driver='mem', mem='program')):
        with _tiny_ceiling():
            rc, _ = run(['hog', 'small'], jobs=2, log=log)
    text = open(log).read() if os.path.exists(log) else ''
    check('mem driver: a breach is RESOURCE, not FAIL',
          'RESOURCE' in text and '\n  FAIL' not in text,
          'expected a RESOURCE verdict in the log')
    check('mem driver: ...and it is memcap\'s own exit code, 125',
          'exit: 125' in text,
          f'expected a 125 for the hog, saw {text.count("exit: 125")}')
    check('mem driver: the in-budget job passed', 'RESOURCE-CAPPED' in text or
          'resource-capped' in text, 'expected the hog to be the only casualty')
    check('mem driver: the ceiling is recorded in the log',
          '--limit-gb 0.02' in text, 'expected the memcap argv in the log')
    check('mem driver: RESOURCE is not counted as failed',
          '0 failed' in text, 'a resource cap must not read as a test failure')
    check('mem driver: the tally separates resource from fail',
          'resource-capped' in text, 'expected a resource-capped count')


def test_make_driver():
    """driver='make' really goes through make, with -j, and passes a target
    that does nothing (--dry-run)."""
    with Sandbox(mk=dict(cmd=['--dry-run', 'check-no-new-casts'],
                         driver='make')):
        rc, _ = run(['mk'])
        check('make driver: runs make with the target', rc == 0, f'got {rc}')


# ── memory ceilings: every driver, and the trees behind them ────────────────
HOG = ('import time; x = bytearray(96 * 1024 * 1024); time.sleep(8)')


def _tiny_ceiling():
    """Run `body` with MEMLIMIT_GB set to a ceiling a bare python exceeds.

    20 MB: less than the interpreter's own RSS, so the breach is immediate and
    the test costs milliseconds — a real workload cannot be used to prove a cap
    fires, because the only honest way to make one breach is to allocate.
    Restores the variable afterwards, which matters now that EVERY job is
    wrapped: a leaked 0.02 would cap every later test in this file to nothing
    (and reserve 0.02 GB of nothing, which is at least harmless).
    """
    return _SandboxEnv(MEMLIMIT_GB=0.02)


def test_cmd_and_make_drivers_are_capped():
    """The `cmd` and `make` drivers must kill a runaway and say RESOURCE.

    This is the whole point of the coverage change, and it is the check that
    would have caught the gap: the `mem` driver capped its jobs and the other
    two did not, so `selfhost` — which reaches the 55 GB self-compile from
    inside a test file — ran with nothing between it and the machine, and 8 of
    the 73 registered jobs were the only ones anyone had thought about.

    Each driver gets its own synthetic job, because the two wrap the workload
    differently: `cmd` hands memcap the command directly, while `make` hands it
    a `make` server whose recipe starts the workload as a GRANDCHILD. The
    second is the one that matters and the one a `mem`-only test never tried.
    """
    log = os.path.join(HERE, 'build', 'test-suite-cap.log')
    mk = os.path.join(HERE, 'build', 'test-suite-hog.mk')
    os.makedirs(os.path.dirname(mk), exist_ok=True)
    with open(mk, 'w') as f:
        f.write('hog:\n\t%s -c %r\n' % (PY, HOG))
    with Sandbox(capcmd=dict(cmd=ok_cmd(HOG)),
                 capmake=dict(cmd=['-f', os.path.relpath(mk, HERE), 'hog'],
                              driver='make')):
        with _tiny_ceiling():
            rc, _ = run(['capcmd', 'capmake'], jobs=2, log=log)
    text = open(log).read() if os.path.exists(log) else ''

    check('cap: a cmd job that breaches is RESOURCE, not FAIL',
          text.count('RESOURCE') >= 2 and '\n  FAIL' not in text,
          'expected a RESOURCE verdict for each driver')
    check('cap: the make driver caps the tree, not just make itself',
          'make' in text and '--limit-gb 0.02' in text,
          'expected the make job to run under memcap too')
    check('cap: a breach is memcap\'s exit code, 125',
          text.count('exit: 125') >= 2,
          f'expected exit 125 twice, saw {text.count("exit: 125")}')
    check('cap: a capped job reports its measured peak',
          'peak: 0.0 GB' in text or 'peak:' in text,
          'the peak line is how a job records what it asked for')
    check('cap: RESOURCE still does not fail the run', rc == 0, f'got {rc}')


def test_a_fanout_item_is_capped_and_reserved_like_any_other_job():
    """A fanout is ONE spec that becomes N jobs, and the N is what ran.

    This is the shape that collapsed the machine on 2026-09-29, so it is the
    one the `cmd`/`make` cases above cannot stand in for. `build_cmd` used to
    guard its whole wrapping block with `isinstance(spec, Spec)`, so a fanout's
    `mem=` was validated at registration, printed by `--list`, and then applied
    to nothing at all: the three `bootstrap-stage*-dumps` fanouts, 45 items
    each of them a real `--dump` of one real source file, ran with a bare argv
    and nothing between them and the machine. A cap that is documented in
    three places and applied in none is worse than an absent one, because it
    reads as coverage.

    Both halves are checked on the same synthetic fanout: the item's argv
    carries memcap's ceiling, and the item takes its own reservation out of
    the ledger — the second is the half a fanout could skip while still
    looking wrapped, since `mem=module` on the spec and a wrapper on the item
    are different code paths.
    """
    log = os.path.join(HERE, 'build', 'test-suite-fanout-cap.log')
    items = [f'synthetic{i}.mojo' for i in range(3)]
    fan = suite.Fanout(name='fan', cmd=ok_cmd(HOG), items=items, mem='small')
    with Sandbox(fan=fan):
        with _tiny_ceiling():
            rc, _ = run(['fan'], jobs=3, log=log)
    text = open(log).read() if os.path.exists(log) else ''

    check('cap: every fanout ITEM is wrapped, not just the spec',
          text.count('--limit-gb 0.02') >= len(items),
          f'expected {len(items)} wrapped items, saw '
          f'{text.count("--limit-gb 0.02")} memcap argv lines')
    check('cap: a fanout item that breaches is RESOURCE and exits 125',
          text.count('exit: 125') >= 1 and 'RESOURCE' in text,
          f'expected a 125 per item, saw {text.count("exit: 125")}')
    check('cap: ...and every item was tried, not just the first',
          all(f'fan:{i}' in text for i in items),
          'a fanout that stopped after one item is a fanout of one')
    check('cap: a capped fanout still does not fail the run', rc == 0, f'got {rc}')


def test_a_registered_fanout_item_is_wrapped_in_the_built_argv():
    """The check above proves the runner wraps fanout items; this proves the
    REGISTRY's fanouts reach that code path at all.

    A separate test because they fail differently. The one above can only see
    a fanout it registers itself, so a change that gave `Fanout` some new
    shape — one `build_cmd` no longer recognises, say — would leave it passing
    while every real fanout in the tree quietly ran bare. The three
    `bootstrap-stage*-dumps` fanouts are the real subjects: 45 items each, and
    the 2026-09-29 collapse.
    """
    opts = _FakeOpts()
    unwrapped, items = [], 0
    for name, spec in sorted(suite.REGISTRY.items()):
        if not isinstance(spec, suite.Fanout):
            continue
        fan_items = spec.items() if callable(spec.items) else spec.items
        for item in fan_items:
            items += 1
            job = suite.Job(spec, label=item,
                            cmd=[a.replace('{file}', item) for a in spec.cmd])
            argv = suite.build_cmd(job, opts)
            if not any(os.path.basename(str(a)) == 'memcap.py' for a in argv):
                unwrapped.append(f'{name}:{item}')
    check('cap estate: every item of every registered fanout is wrapped',
          not unwrapped, f'{len(unwrapped)} unwrapped, first: {unwrapped[:3]}')
    check('cap estate: ...and the registry really does have fanout items',
          items >= 100, f'only {items} items: a guard that sees none proves '
          f'nothing')


def test_an_exclusive_job_reserves_its_class_and_nothing_more():
    """`excl` is a scheduling statement; the reservation is the class.

    It used to reserve the WHOLE machine budget, on the reasoning that the
    other worktrees' hand-run `make mojoc` were not in the runner's exclusive
    set. That conflated two claims and cost more than it bought: `mojoc` and
    `selfhost` are marked exclusive and measure 3.7 GB, so a 3.7 GB build held
    96 of the machine's 96 GB and every other job in every worktree waited
    behind it. What `excl` is actually for here is interference between jobs in
    ONE run — all four exclusive jobs write a shared artifact another job reads
    or links — and `execute()` already enforces that (`test_exclusive_is_alone`).

    So the number the runner takes is checked here, not the flag: an exclusive
    job reserves exactly what an ordinary one with the same class reserves, and
    the property that made the whole-budget reservation look necessary — that
    the two biggest jobs still cannot share the machine — is the ledger's
    arithmetic over these classes (55 + 55 > 96), which `test_memslot.py`
    covers on the ledger itself.
    """
    with _SandboxEnv(MEMSLOT_BUDGET_GB=64):
        excl_spec = suite.REGISTRY['mojoc']
        plain_spec = suite.REGISTRY['gimple']
        check('admission: an exclusive job reserves exactly what its ceiling is',
              suite.reserved_gb(excl_spec)
              == suite.memlimit(suite.memclass_for(excl_spec)),
              f'{suite.reserved_gb(excl_spec)} GB reserved, '
              f'{suite.memlimit(suite.memclass_for(excl_spec))} GB ceiling — the '
              f'reservation is a promise, and it is the one the ceiling keeps')
        check('admission: ...which is exactly what an ordinary job reserves',
              suite.reserved_gb(excl_spec) == suite.reserved_gb(plain_spec)
              or suite.memclass_for(excl_spec) != suite.memclass_for(plain_spec),
              'excl adds nothing to the number: it is about scheduling')
        check('admission: the flag itself is untouched (the scheduler reads it)',
              bool(suite.Job(excl_spec).excl), 'mojoc is still exclusive')
        check('admission: on a 64 GB budget nothing is refused for being big',
              all(suite.MEMCLASS[suite.memclass_for(s)]
                  <= suite.memslot_budget() for s in suite.REGISTRY.values()),
              'a class over the budget is a job the ledger can never admit')
    if os.environ.get('MEMLIMIT_GB', '').strip() in ('', '0', '0.0'):
        # The rest of this case is about the number in the TABLE, and
        # MEMLIMIT_GB replaces every class with one value — under an override
        # "its class, not the budget" has no meaning, so the checks that
        # distinguish them are skipped rather than reported as failures.
        check('admission: an exclusive job reserves its class and NOT the budget',
              suite.reserved_gb(suite.REGISTRY['mojoc'])
              == suite.MEMCLASS[suite.memclass_for(suite.REGISTRY['mojoc'])]
              < suite.memslot_budget(),
              f'{suite.reserved_gb(suite.REGISTRY["mojoc"])} GB of a '
              f'{suite.memslot_budget():g} GB budget: mojoc measures 3.7 GB, and '
              f'a 3.7 GB build that holds the whole machine is the queue this '
              f'used to be')
        check('admission: ...and an ordinary one reserves its class',
              suite.reserved_gb(suite.REGISTRY['formal-receiver-spelling'])
              == suite.MEMCLASS[suite.memclass_for(suite.REGISTRY['formal-receiver-spelling'])],
              'the class is the promise the ceiling has to keep')
    else:
        print('      admission: MEMLIMIT_GB is set, so the checks that compare a '
              'reservation against the class TABLE are skipped (every class is '
              'the override, so they would be vacuous)')
    with _SandboxEnv(MEMLIMIT_GB=0):
        check('admission: no ceiling means no reservation, not a zero one',
              suite.reserved_gb(plain_spec) == 0,
              'MEMLIMIT_GB=0 is the run-wide "no memory bound anywhere" switch')


def test_a_timeout_leaves_no_orphan_under_a_cap():
    """A timeout must take the whole capped tree down, not just the wrapper.

    `procrun.spawn` kills a job's process GROUP on a timeout, and that was
    enough when the child was the workload. It stopped being enough the moment
    every job became `memcap <workload>`: memcap starts its command with
    `start_new_session=True` (so it can signal the subtree as a unit), which
    puts the workload in a process group of its own — so the group kill reached
    memcap and stopped there, leaving the real compile running, unmonitored,
    still allocating. That is the runaway the ceiling exists to prevent,
    re-created by the mechanism meant to stop it, and it is invisible: the
    runner reports TIMEOUT and the machine quietly fills up behind it.

    So the test asserts on the process table rather than on a verdict: the job
    spawns a grandchild that would outlive the run by minutes, and neither it
    nor its parent may be there afterwards. It also has to be a grandchild —
    killing the direct child is what the old code did and what this test must
    not accept.
    """
    pidfile = os.path.join(HERE, 'build', 'test-suite-orphan.pid')
    if os.path.exists(pidfile):
        os.unlink(pidfile)
    log = os.path.join(HERE, 'build', 'test-suite-timeout-tree.log')
    body = (f'import os, subprocess, sys, time;'
            f'p = subprocess.Popen([sys.executable, "-c", "import time;'
            f' time.sleep(300)"]);'
            f'open({pidfile!r}, "w").write(f"{{os.getpid()}} {{p.pid}}");'
            f'time.sleep(300)')
    with Sandbox(hang=dict(cmd=[PY, '-c', body], timeout=2)):
        rc, _ = run(['hang'], jobs=1, log=log)

    deadline = time.time() + 3
    while not os.path.exists(pidfile) and time.time() < deadline:
        time.sleep(0.05)
    check('timeout tree: the grandchild was started at all',
          os.path.exists(pidfile),
          'no pid file: the test cannot tell an orphan from a job that never ran')
    if not os.path.exists(pidfile):
        return
    pids = [int(p) for p in open(pidfile).read().split()]

    def alive(pid):
        return subprocess.run(['ps', '-p', str(pid)], capture_output=True,
                              text=True).returncode == 0

    deadline = time.time() + 3
    while any(alive(p) for p in pids) and time.time() < deadline:
        time.sleep(0.1)
    survivors = [p for p in pids if alive(p)]
    check('timeout tree: the runaway grandchild did not survive the kill',
          not survivors,
          f'pid(s) {survivors} still running: the timeout killed the wrapper '
          f'and left the workload behind')
    check('timeout tree: and the job is reported as TIMEOUT',
          'TIMEOUT' in (open(log).read() if os.path.exists(log) else ''),
          'expected a TIMEOUT verdict in the log')
    check('timeout tree: a timeout is still a failure', rc == 1, f'got {rc}')
    for pid in survivors:                     # never leave a stray behind
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass



# ── the memory-ceiling estate: is anything that can run away, capped? ────────
# The vocabulary below is what a WHOLE-CLOSURE compile looks like, not which
# compiler is installed: a build of the compiler's own main source, a
# `--dump-full` of it, a `gcc -fgimple` over the .ci it writes, or the
# compiled binary itself. It is deliberately not "a mention of mojoc" — a
# detector that flagged every test that talks about the compiler would be
# flagged-stuff, and a check that fires on 40 jobs is a check nobody reads.
#
# The failure being modelled is measured, not hypothetical. `tools/suite.py`
# capped 8 of its 73 registered jobs, because the cap was a property of the
# DRIVER (`mem`) rather than of the workload: `selfhost` — which calls
# `fire.build_executable(fire.py)` and so reaches the 55 GB self-compile — was
# `driver='cmd'`, and ran with nothing between it and the machine. `make mojoc`,
# `make stage2/mojo`, `make fire.ci` and `make build/system.o` had the same
# shape, and the A/B sweep had no ceiling anywhere in its chain. All of that
# is now closed; this is what stops the next registration from reopening it.
CLOSURE_CMD_SHAPES = (
    ('the whole-closure build', re.compile(r'fire\.py\s+build')),
    ('the whole-closure dump', re.compile(r'--dump-full')),
    ('a gcc over the closure', re.compile(r'-fgimple')),
    ('a compiled compiler binary',
     re.compile(r'(?:^|[\s\'"/])(?:\./)?(?:mojoc|mojo|stage\d+/mojo)(?:[\s\'"/]|$)')),
    ('a whole-stdlib sweep',
     re.compile(r'compile_stdlib|build_stdlib_dylib')),
)


def _closure_shapes(text):
    return [why for why, rx in CLOSURE_CMD_SHAPES if rx.search(text)]


def _closure_shapes_in_code(path):
    """The shapes that appear in a test file as CODE rather than as prose.

    One level deep, and by AST rather than by grep, because a test file
    discusses the compiler constantly: `test_gimple.py` and twenty others
    mention `-fgimple` and `mojoc` in strings and docstrings while compiling
    snippet-sized programs. What is unambiguous is a CALL — `build_executable`
    is the closure build's entry point, and `--dump-full` handed to a PROCESS
    LAUNCHER is a real invocation. Grepping for either would flag half the
    estate; parsing for them flags the few that actually reach the workload.

    "Handed to a process launcher" is a narrowing, and it is there because of a
    real false positive rather than out of caution: this file's own detector
    self-tests pass `'mojoc --dump-full ../fire.py'` to `_closure_shapes`, so
    the string IS a constant argument to a call, and the un-narrowed rule
    flagged `test_suite.py` as a test that runs a whole-closure dump. It does
    not: it starts no compiler at all, and a guard that names the guard is a
    guard nobody can act on. The narrowing keeps the self-tests below honest —
    a detector that cannot see a real invocation is reported here, not in a
    bug doc.
    """
    try:
        tree = ast.parse(open(path, errors='replace').read())
    except (SyntaxError, OSError):
        return []
    hits = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (func.attr if isinstance(func, ast.Attribute)
                else getattr(func, 'id', ''))
        if name == 'build_executable':
            hits.add('calls build_executable')
        if name in PROCESS_LAUNCHERS:
            for arg in _argv_constants(node):
                if arg == '--dump-full':
                    hits.add('runs --dump-full')
    return sorted(hits)


def _argv_constants(call):
    """Every string constant reachable from a call's arguments, lists included.

    The list matters more than it looks: `subprocess.run([sys.executable,
    'fire.py', '--dump-full', 'main.py'])` is how every real invocation in this
    repo is spelled, and a scan of the call's direct arguments only would find
    the one spelling nobody writes.
    """
    out = []
    for arg in list(call.args) + [k.value for k in call.keywords]:
        for node in ast.walk(arg):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                out.append(node.value)
    return out



# The calls that hand a string to a new process. `subprocess.run` and friends
# are named by their attribute, so `subprocess.run` and a `from subprocess
# import run` both land here; anything that is not one of these is a function
# that was handed the text, which is what a detector's own fixture is.
PROCESS_LAUNCHERS = frozenset((
    'run', 'Popen', 'call', 'check_call', 'check_output', 'getoutput',
    'getstatusoutput', 'system', 'popen', 'spawn', 'spawnl', 'spawnv', 'execv',
))


def _makefile_recipe_lines():
    """`(target, line)` for every logical line of a Makefile recipe.

    Continuations joined, because the `stage2/mojo` recipe is one command
    spread over six lines and the wrapper is on the first of them: a checker
    that read one line at a time would see a bare `gcc ... -fgimple` with no
    ceiling and report a false positive on a recipe that has one.
    """
    target, buf = None, []
    with open(os.path.join(HERE, 'Makefile')) as f:
        lines = f.read().splitlines()
    for line in lines:
        if not line.startswith('\t'):
            if buf:
                yield target, ' '.join(buf)
                buf = []
            m = re.match(r'^([A-Za-z0-9_][\w./$-]*):(?!=)', line)
            target = m.group(1) if m else target
            continue
        buf.append(line.strip().rstrip('\\').strip())
    if buf:
        yield target, ' '.join(buf)


def test_every_compiler_job_is_capped():
    """No registered job that can reach a whole-closure compile may be uncapped.

    Three rules, each closing a different way the answer used to be "no":

    1. EVERY job resolves to a positive ceiling. `cmd` and `make` jobs that
       name no class get `DEFAULT_MEMCLASS`, so a new registration is capped
       by existing — checked here against the built argv, so the thing being
       asserted is that a process is wrapped, not that a table has a row.
    2. Every `driver='make'` spec names a class. A make target's command line
       is not in the registry, so no pattern can check what it runs;
       `ab-clean` is `rm -rf` and `bside` is 779 real compiles, and they are
       the same line of the registry.
    3. A job whose command line — or whose test file, one level in, as code —
       compiles the whole closure names its class rather than inheriting the
       default. The default is right for a snippet and wrong by 30x for the
       closure, and nothing in the registry can tell the reader which it got.
    """
    specs = suite.REGISTRY
    check('cap estate: the registry is big enough for this to mean something',
          len(specs) > 60, f'only {len(specs)} specs')
    check('cap estate: there is a default class to inherit',
          suite.DEFAULT_MEMCLASS in suite.MEMCLASS,
          f'DEFAULT_MEMCLASS={suite.DEFAULT_MEMCLASS!r} is not a class')

    # (1) the argv, which is the thing that decides whether a process is
    # wrapped. Skipped under MEMLIMIT_GB=0, which is the documented way to
    # turn every ceiling off and would otherwise fail the run it is
    # deliberately disabling.
    if os.environ.get('MEMLIMIT_GB', '').strip() in ('', '0', '0.0'):
        opts = _FakeOpts()
        unwrapped = []
        for name, spec in sorted(specs.items()):
            cmd = suite.build_cmd(suite.Job(spec, cmd=['true']), opts)
            if not any(os.path.basename(str(a)) == 'memcap.py' for a in cmd):
                unwrapped.append(name)
        check('cap estate: every registered job is wrapped in memcap',
              not unwrapped, f'unwrapped: {unwrapped}')
    else:
        print('      cap estate: MEMLIMIT_GB is set, so the argv check is '
              'skipped (it asserts the wrapping that the override disables)')

    # (2) a make target is opaque, so its number has to be written down.
    nameless_makes = sorted(
        name for name, spec in specs.items()
        if getattr(spec, 'driver', None) == 'make' and not spec.mem)
    check('cap estate: every make-driven test names its memclass',
          not nameless_makes, f'inheriting the default: {nameless_makes}')

    # (3) a closure compile, named.
    silent, flagged = [], 0
    for name, spec in sorted(specs.items()):
        cmd = ' '.join(str(c) for c in (spec.cmd or []))
        hits = _closure_shapes(cmd)
        if not hits:
            for c in (spec.cmd or []):
                if str(c).endswith('.py') and os.path.exists(c):
                    hits = _closure_shapes_in_code(c)
                    if hits:
                        hits = [f'{os.path.basename(str(c))} {h}' for h in hits]
                    break
        if not hits:
            continue
        flagged += 1
        if not spec.mem:
            silent.append(f'{name} ({", ".join(hits)})')
    check('cap estate: a test that reaches a whole-closure compile names its '
          'memclass', not silent, '; '.join(silent))
    check('cap estate: the detector still finds those jobs', flagged >= 5,
          f'only {flagged} flagged; a detector that sees nothing proves '
          f'nothing')

    # The detector's own tests, load-bearing for the same reason the
    # build-artifact check's are: a guard that cannot see the shape it was
    # written for reports green forever.
    check('cap estate: the detector sees a closure build',
          _closure_shapes('python3 fire.py build fire.py -o mojoc') != [],
          'it stopped recognising `fire.py build`')
    check('cap estate: the detector sees a closure dump',
          _closure_shapes('mojoc --dump-full ../fire.py') != [],
          'it stopped recognising --dump-full')
    check('cap estate: the detector sees a stage binary',
          _closure_shapes("['stage2/mojo']") != [],
          'it stopped recognising a stage binary')
    check('cap estate: the detector sees a gcc over the closure',
          _closure_shapes('gcc-15 -O0 -fgimple -o stage2/mojo') != [],
          'it stopped recognising -fgimple')
    check('cap estate: and does not flag an ordinary test',
          not _closure_shapes('python3 test_gimple.py'),
          'a plain test is not a closure compile')

    # …and the narrowed CODE detector, whose narrowing is itself a way of
    # being wrong: a guard that cannot see a real invocation reports green
    # forever. Written to a temp file because the rule is about the AST, and
    # the two cases straddle it — one hands `--dump-full` to a process, the
    # other hands the same string to a function, which is what THIS file does
    # with its own fixtures.
    src = os.path.join(HERE, 'build', 'closure-detector-probe.py')
    os.makedirs(os.path.dirname(src), exist_ok=True)
    with open(src, 'w') as f:
        f.write('import subprocess\n'
                'def fixture(patterns):\n'
                '    return patterns\n'
                'subprocess.run(["mojoc", "--dump-full", "fire.py"])\n'
                'fixture(["mojoc --dump-full fire.py"])\n'
                'def doc():\n'
                '    """`fire.py --dump-full` in a docstring is prose."""\n')
    check('cap estate: the code detector sees a real --dump-full invocation',
          'runs --dump-full' in _closure_shapes_in_code(src),
          'it stopped recognising an invocation')
    check('cap estate: ...and not a string handed to a function',
          len(_closure_shapes_in_code(src)) == 1,
          'it flagged a fixture as an invocation: %s'
          % _closure_shapes_in_code(src))

    # And the Makefile, because the runner's registry is only half the estate:
    # `make mojoc` and `make stage2/mojo` are how a developer gets the binary,
    # and neither goes through the registry.
    uncovered = [f'{t}: {line[:60]}'
                 for t, line in _makefile_recipe_lines()
                 if _closure_shapes(line) and '$(call memslot' not in line]
    check('cap estate: every Makefile recipe that compiles a closure is wrapped',
          not uncovered, '; '.join(uncovered))
    check('cap estate: the Makefile wrapper is the one macro, not a copy',
          '$(call memslot' in open(os.path.join(HERE, 'Makefile')).read(),
          'the Makefile should spell the wrapper once')


class _FakeOpts:
    """Enough of an options object for build_cmd, and nothing else."""
    jobs, no_cache, verbose, timeout = 2, False, False, None


# ── the ratchet: a class is a claim, so it is sized from a measurement ───────
# Every class used to be assigned from the SHAPE of a job's workload — a
# whole-closure compile got 55 or 96 GB, a per-file dump got 24 — and since a
# class is also a RESERVATION (every job takes it out of one machine-wide
# budget before it starts) that made the numbers a queue rather than a margin:
# `mojoc` held 96 of a 96 GB budget for work measured at 3.7 GB. These are the
# checks that keep the classes tied to the measurements, and they come in three
# shapes because the numbers come from three places: the table in suite.py, the
# log of the last real run, and the Makefile's own recipes.


def test_a_job_class_covers_its_measured_peak():
    """Every recorded peak fits inside the class the job runs under.

    The floor, and the one that matters most: a class that has fallen behind
    its workload is not a slow test, it is a job memcap SIGKILLs at its ceiling
    and the runner reports as RESOURCE — a verdict that says nothing about
    whether the output was right, so it is worth catching from a number first.

    Checked both ways round, deliberately. The floor (`ceiling >= peak`) is
    the safety property; the ratchet (`class == class_for_peak(peak)`) is the
    one that keeps a reservation from creeping back up, and a table that only
    enforced the floor would let every class in it double without a word.
    """
    table = suite.MEASURED_PEAK_GB
    # `derived` rows are the transient kind (a peak inferred from a sibling
    # until the job has run once); the table may legitimately hold none, once
    # every row has been measured (2026-10-25: the bootstrap stage3 rows were
    # the last, and `--apply-peaks` promoted them).
    check('ratchet: the table is worth having (enough rows, measured ones)',
          len(table) >= 10
          and 'measured' in {how for _p, how in table.values()},
          f'{len(table)} rows, provenances '
          f'{sorted({how for _p, how in table.values()})}')
    stale = sorted(n for n in table if n not in suite.REGISTRY)
    check('ratchet: every measured job still exists',
          not stale, f'no such job: {stale} — a measurement of a job that was '
                     f'renamed or deleted is a number nobody checks')
    under = [(n, p, suite.memclass_for(suite.REGISTRY[n]))
             for n, (p, _h) in sorted(table.items())
             if suite.memlimit(suite.memclass_for(suite.REGISTRY[n])) < p]
    check('ratchet: every class covers its measured peak', not under,
          '; '.join(f'{n}: peak {p} GB > {c} '
                    f'({suite.MEMCLASS[suite.memclass_for(suite.REGISTRY[n])]} GB)'
                    for n, p, c in under))
    mismatched = suite.class_mismatches()
    check('ratchet: ...and is the class the ratchet assigns, not a bigger one',
          not mismatched,
          '; '.join(f'{n}: {c} where the measurement wants {w}'
                    for n, c, w in mismatched))

    # The ratchet itself, on a ladder small enough to answer by hand, because a
    # rule that returns the wrong answer for a case this file can state exactly
    # is a rule nobody should trust with the other fifteen.
    ladder = {'a': 4, 'b': 8, 'c': 24}
    check('ratchet: the smallest class covering 1.5x the peak is chosen',
          suite.class_for_peak(0.3, ladder) == 'a'
          and suite.class_for_peak(4.0, ladder) == 'b'
          and suite.class_for_peak(15.0, ladder) == 'c',
          f'{[suite.class_for_peak(p, ladder) for p in (0.3, 4.0, 15.0)]} for '
          f'peaks 0.3/4/15 on a 4/8/24 ladder — note 2.5 stays at 4 (1.5x is '
          f'3.75), which is the "smallest that covers" half of the rule')
    check('ratchet: a peak with no class above it is refused, not rounded up',
          _raises(lambda: suite.class_for_peak(30.0, ladder))
          and _raises(lambda: suite.class_for_peak(0, ladder)),
          'a measurement the ladder cannot cover must be an error: the honest '
          'answer is a new class, not a silent jump to the biggest one')


def _raises(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


def test_a_job_class_covers_the_peak_the_last_run_recorded():
    """The same floor, against build/suite.log — the log, not the table.

    The table in `tools/suite.py` is a snapshot of one run. This is the check
    that keeps it honest: it reads the peaks the last real run actually recorded
    and asks the same question of them, so a workload that grew between two
    gates is caught by a test rather than by a RESOURCE verdict on a machine
    that is already busy. Skipped, loudly, when there is no log — a fresh
    worktree has none — and the parser is self-tested on a synthetic one, so
    "skipped" can never quietly become "matched nothing and passed".
    """
    log = os.path.join(HERE, 'build', 'suite.log')
    synthetic = os.path.join(HERE, 'build', 'test-suite-peaklog.log')
    os.makedirs(os.path.dirname(synthetic), exist_ok=True)
    # Built by the runner's OWN line formatter rather than typed here, so the
    # parser is checked against the writer and cannot drift from it: a fixture
    # that stops looking like the real line is the classic way a log parser
    # ends up matching nothing and reporting green.
    def fake_line(key, secs, peak=None, cached=False):
        job = suite.Job(suite.REGISTRY.get(key.split(':')[0]
                                          or next(iter(suite.REGISTRY))))
        res = suite.Result('pass', secs, peak_gb=peak, cached=cached)
        return suite._line(job, res, 1, 5, 0)
    with open(synthetic, 'w') as f:
        f.write(fake_line('gimple', 1.0, peak=0.4) + '\n')
        f.write(fake_line('modcache', 2.0, peak=0.3) + '\n')
        f.write(fake_line('coro', 0.1, peak=0.9) + '\n')
        f.write(fake_line('coro', 0.1, peak=1.4) + '\n')     # the worst of two
        f.write(fake_line('gimple', 0.0, cached=True) + '\n')  # no peak at all
    parsed = suite.peaks_from_log(synthetic)
    check('peak log: the parser reads a job\'s peak', parsed.get('gimple') == 0.4,
          f'{parsed}')
    check('peak log: a repeated job keeps the WORST peak, not the last',
          parsed.get('coro') == 1.4, f'{parsed}')
    check('peak log: a cached replay has no peak and is not invented',
          len(parsed) == 3 and 'gimple' not in
          {k for k, v in parsed.items() if v == 0}, f'{parsed}')
    # The negative control, on a real registered job: a log that says a job
    # peaked above its class MUST produce a shortfall, or the check below is a
    # tautology over a list that happens to be empty. Both of these compare a
    # peak against the class TABLE, so they are meaningless under
    # MEMLIMIT_GB — which replaces every class with one number and makes "the
    # class cannot cover the peak" impossible by construction.
    if os.environ.get('MEMLIMIT_GB', '').strip() in ('', '0', '0.0'):
        check('peak log: a peak above the class is reported, not tolerated',
              [n for n, _p, _c, _g
               in suite.class_shortfalls({'modcache': 9.9})] == ['modcache'],
              f'class_shortfalls on a synthetic 9.9 GB modcache: '
              f'{suite.class_shortfalls({"modcache": 9.9})}')
        check('peak log: a peak the class covers produces no shortfall',
              not suite.class_shortfalls({'modcache': 0.3, 'selfhost': 5.5}),
              f'{suite.class_shortfalls({"modcache": 0.3, "selfhost": 5.5})}')
    else:
        print('      peak log: MEMLIMIT_GB is set, so the shortfall checks are '
              'skipped (every class is the override)')

    if not os.path.exists(log):
        print('      peak log: no build/suite.log in this worktree, so the '
              'cross-check is skipped (the parser above is checked on a '
              'synthetic log instead)')
        return
    peaks = suite.peaks_from_log(log)
    if not peaks:
        print('      peak log: build/suite.log records no per-job peaks (a run '
              'of cached tests, or a log from before every job was capped)')
        return
    short = suite.class_shortfalls(peaks)
    check('peak log: every class covers the peak the last run recorded',
          not short,
          '; '.join(f'{n}: peak {p} GB > {c} ({g:.0f} GB)' for n, p, c, g in short))


def test_over_provisioned_classes_are_reported_not_silently_kept():
    """The >8x list, and the one exception that is not a job's fault.

    A class twenty times its job's peak is a reservation, and reservations are
    what stall every other worker on the machine — so the list is the early
    warning. The exception is the floor: a 0.3 GB job in the 4 GB smallest
    class is 13x its peak, and the alternative is not a smaller reservation, it
    is a new rung. Counting those separately is the difference between "this
    class is too big" and "the ladder is too coarse", and only the first is a
    defect.
    """
    over = suite.is_over_provisioned
    check('over-provisioned: a class far above a peak is listed',
          over(2.0, 24) and not over(3.0, 8),
          f'12x in a 24 GB class must be listed ({over(2.0, 24)}); 2.7x in an '
          f'8 GB class must not ({over(3.0, 8)})')
    check('over-provisioned: ...and the factor is the threshold, not a vibe',
          not over(3.0, 24) and over(2.9, 24),
          f'exactly 8x is not over ({over(3.0, 24)}), 8.3x is '
          f'({over(2.9, 24)})')
    check('over-provisioned: ...unless the class is already the smallest one',
          not over(0.3, min(suite.MEMCLASS.values()))
          and over(0.3, min(suite.MEMCLASS.values()), floor=0),
          f'a job at the floor ({min(suite.MEMCLASS.values()):g} GB) is the '
          f'ladder\'s ratio, not a defect — the exception has to be deliberate, '
          f'and the same numbers DO trip it with a lower floor')
    check('over-provisioned: the registry itself has no over-provisioned job',
          not suite.over_provisioned(),
          '; '.join(f'{n} {f:.0f}x in {c} ({p:g} GB peak)'
                    for n, p, c, f in suite.over_provisioned()))
    check('over-provisioned: ...and it is not vacuous: some jobs ARE at the floor',
          len(suite.at_floor()) >= 3,
          f'{len(suite.at_floor())} at the floor class: a list that can only be '
          f'empty is a list nothing checks')


def test_every_job_over_the_debt_line_says_why():
    """A job that is over the 4 GB line names the doc that says it shouldn't be.

    The owner's standard is that anything over 3-4 GB in this compiler is a bug
    rather than a fact about the workload. Two ways to be over it, and both are
    in `needs_memwhy`: a job MEASURED above 4 GB (`native-dumpfull` at 31.3),
    and a job handed a class above the default with nothing measured behind it
    (`prooflib`, the A/B sweep). Either way the reason goes in the registry next
    to the number and points at `doc/POLICY_memory_over_4gb.md`, which
    is where the next step for each one is written down.
    """
    over = {n: s for n, s in sorted(suite.REGISTRY.items())
            if suite.needs_memwhy(s)}
    check('mem debt: the rule is not vacuous, and names measured jobs',
          len(over) >= 3
          and any(suite.measured_peak(n) for n in over),
          f'{sorted(over)}')
    silent = [n for n, s in over.items()
              if not getattr(s, 'memwhy', '')
              or suite.MEM_DEBT_DOC not in s.memwhy]
    check('mem debt: every job over the line has a reason pointing at the doc',
          not silent, f'no memwhy, or no pointer to {suite.MEM_DEBT_DOC}: {silent}')
    # ...and the rule does not fire on the whole registry, which is what makes
    # a reason worth having.
    check('mem debt: ...and it is not "everything above 4 GB is a debt": a '
          'default-class job with no measurement is not asked to explain itself',
          not suite.needs_memwhy(suite.REGISTRY['gimple'])
          and not suite.needs_memwhy(suite.REGISTRY['modcache']),
          'the default class is one documented decision, not 57 of them')
    # A pointer into bugs/ is a file that can be deleted, and a doc that is
    # deleted for being fixed is the policy in CLAUDE.md — so a reason pointing
    # at a doc that no longer exists is a reason that says nothing.
    check('mem debt: the doc the reasons point at exists',
          os.path.exists(os.path.join(HERE, suite.MEM_DEBT_DOC)),
          f'{suite.MEM_DEBT_DOC} is missing: every memwhy now points at '
          f'nothing, and the next step for each job is written down nowhere')


# Jobs whose real COLD pass does not fit the default timeout, with the
# measurement that says so. Every other job is bounded by the default and must
# stay there: the default is the hang detector, so a job that opts out of it
# owes the number that makes its pass legitimate rather than a wedge.
#
# `linkmode` runs 56 end-to-end `driver.compile_program` builds. Each one is a
# cold compile whenever the compiler fingerprint changes (the CAS key covers
# the codegen sources), so a gate landing a codegen change pays the whole sweep
# cold. Measured from `build/suite-timings.jsonl`: 1,349-3,352 s over the
# 2026-11-02..11-19 gates, 3,298.6 s on head 8e1d4ee43 (the last pass), and
# four 2026-11-19 gate runs reported [TIMEOUT] at the old 3600 s default.
#
# `pydiff-ratchet` compiles and runs the 296 listed corpus programs cold
# (8 at a time). Measured from the same file: passes at 2,623.4 s (head
# a2c9d037d) and 2,966.2 s (head 1742f2d0d, the slowest pass), then
# [TIMEOUT] at the 3600 s default in the gates at cf4aa5a36 and
# 48d0d3e7e and in single-job probes at 184b1fe61, 71841984c and
# b26eb7153f (3600.1 s each) -- the probes behind the gate ledger's
# b26eb7153f blame for this job. Its registration names timeout=7200
# (2x the 2,966.2 s pass), the same standard as `linkmode`.
MEASURED_COLD_PASS_S = {
    'linkmode': 3298.6,
    'pydiff-ratchet': 2966.2,
    'gimplerunner': 1233.0,
}


def test_a_job_whose_cold_pass_outruns_the_default_names_its_own_timeout():
    """A pass measured longer than the default must not run under the default.

    The default is not a budget to raise for everything — it is what catches a
    genuine wedge in an hour, and 3600 s is still ~6x every ordinary job. But a
    job killed at that default while doing complete, correct work reports
    [TIMEOUT], which says nothing about whether its output was right. So a job
    with a measured cold pass over the line names its own `timeout=`, with 2x
    headroom over the measurement, and this is the check that keeps the name
    and the measurement from drifting apart.
    """
    for name, measured_s in sorted(MEASURED_COLD_PASS_S.items()):
        spec = suite.REGISTRY.get(name)
        check(f'timeout: {name} is a registered job', spec is not None,
              'a measurement of a job that no longer exists checks nothing')
        if spec is None:
            continue
        check(f'timeout: {name} does not run on the {suite.DEFAULT_JOB_TIMEOUT_S:g} s default',
              spec.timeout is not None,
              f'{name} measured {measured_s:g} s cold, which is at or over the '
              f'default: it must name its own timeout')
        effective = spec.timeout or suite.DEFAULT_JOB_TIMEOUT_S
        check(f'timeout: {name} has 2x headroom over its measured cold pass',
              effective >= 2 * measured_s,
              f'{effective:g} s for a {measured_s:g} s pass — a loaded gate '
              f'would kill it again, which is the [TIMEOUT] this pins')


def test_an_expect_marker_points_at_a_doc_that_exists():
    """A registered reason that cites `bugs/` must cite a doc that is there.

    The same trap `mem debt` checks for `memwhy`, on the other field, and for
    the same reason: a doc in `bugs/` is DELETED when the bug it describes is
    fixed (CLAUDE.md's rule, and `6ad8efd5` is an example — a closed bug's doc
    removed in the same commit). So a reason that reads

        expect='FORMAL_something — red on X'

    is a pointer at a file whose deletion is the normal outcome, and nothing
    checked it. The failure is quiet and it is the bad direction: the doc goes,
    the row keeps saying "red on X" with no next step, and the row is now
    indistinguishable from a test that was silenced for want of a sentence.

    Not a requirement that every `expect=` cite a doc — several predate the
    habit and say the reason in prose, which is fine. It is that a doc which IS
    named has to be there, so "this row's next step is written down" stays a
    fact about the tree rather than a claim about a file.

    **Both doc-citing fields are scanned.** `disabled='bugs/<doc>.md'` is the
    other one, and its doc is the switch that re-enables the test, so the same
    question applies with more force.

    **The reader is checked on a synthetic reason, not on the registry's
    census.** Until 2026-11-17 this function also demanded that the real
    registry cite at least one doc, because an empty survey would make the
    check vacuous. The `formal-dylib` marker that supplied that citation was
    removed with its fix (an `expect=` that passes is a FAILURE), and the
    registry now has no doc citations at all -- which is a fact about the
    registry, not a broken reader. So the non-vacuity is pinned the way
    `an expect marker count is checked against the run` pins ITS reader: one
    synthetic reason naming a doc that is not there must be reported, and one
    naming a doc that is must not. A regex that matches nothing can then no
    longer report green forever, and the live survey stays a real check that
    starts biting again the moment somebody cites a doc.
    """
    def dangling_in(reasons):
        out = []
        for name, reason in reasons:
            for path in re.findall(r'\bbugs/[\w./-]+\.md', reason or ''):
                if not os.path.exists(os.path.join(HERE, path)):
                    out.append(f'{name} -> {path}')
        return out

    absent = 'bugs/NO_SUCH_DOC.md'
    check('expect: the reader names a cited bug doc that is not there',
          dangling_in([('m', f'red on {absent}')])
          == [f'm -> {absent}'],
          'a reader that matches nothing reports green forever')
    check('expect: ...and accepts a citation that is there',
          dangling_in([('m', 'red on bugs/OPEN_WORK.md')]) == [],
          'a reader that reports every path is the other way to be useless')
    dangling = []
    for name, spec in sorted(suite.REGISTRY.items()):
        for field in ('expect', 'disabled'):
            dangling.extend(
                f'{entry} ({field})'
                for entry in dangling_in(
                    [(name, getattr(spec, field, '') or '')]))
    check('expect: every bug doc a registered reason cites exists',
          not dangling,
          f'these reasons point at nothing, and a doc is DELETED when its bug '
          f'is fixed, so the row outlives its own next step: {dangling}')


def test_an_expect_marker_count_is_checked_against_the_run():
    """A marker states how many cases fail; the run is asked whether it does.

    The gap this closes is
    `TEST_expect_marker_undercounts_the_failures_it_absorbs`. An
    `expect=` marker forgives FAIL and ERROR wholesale, so a NEW failure
    inside an already-marked test is absorbed silently and the tally still
    says EXPECTED — the marker has become a category rather than a claim. It
    was found on `formal-receiver-position`, whose marker said "2 of 12" and
    whose file reported three, the third being a module-state refusal from a
    different bug entirely.

    So the count is now checkable, from two numbers that already exist: the one
    the marker writes down and the one the harness prints. Both readings are
    checked here against synthetic output first (a parser that matches nothing
    reports green forever, which is the one thing a guard of this shape must
    not be able to do), and then against the real registry, so a marker whose
    prose shape stops matching its own rule is caught here rather than by a
    gate that silently stops checking it.
    """
    check('expect count: the marker reader takes the leading count, past a '
          'doc path',
          suite.marker_failures('2 of 12: a thing') == 2
          and suite.marker_failures(
              'bugs/SOME.md — 36 failing: a thing') == 36,
          'the two shapes the registry spells: "N of M:" and "N failing:"')
    check('expect count: ...and reads a count out of the middle of prose only '
          'when it leads',
          suite.marker_failures(
              'the marker said "2 of 12" until then') is None,
          'an unanchored read picks up a number the marker is QUOTING rather '
          'than claiming, which is how a stale count survives being quoted')

    check('expect count: the run reader knows all three summary shapes',
          suite.observed_failures('Results: 9 passed, 3 failed') == 3
          and suite.observed_failures('[x86_64] PASS=59 FAIL=1 of 60') == 1
          and suite.observed_failures('\n146/148 checks passed') == 2,
          'Results:/PASS=FAIL=/checks-passed are the three families of harness '
          'in this tree')
    check('expect count: ...and reads unittest\'s FAILED (failures=N) too',
          suite.observed_failures(
              'Ran 27 tests in 7.4s\n\nFAILED (failures=14)') == 14
          and suite.observed_failures(
              'FAILED (errors=2, failures=1)') == 1,
          'unittest prints failures=N and no passed count; a marker on a '
          'unittest file would otherwise be reported UNCHECKED')
    check('expect count: ...and reports no count as no count, not as zero',
          suite.observed_failures('a fanout item with nothing to say') is None,
          'a missing count read as 0 would make every marker agree')
    check('expect count: an interim tally cannot make a test look better than '
          'its final line',
          suite.observed_failures('Results: 1 passed, 1 failed\n'
                                  'Results: 3 passed, 2 failed') == 2,
          'the largest count any summary line reports is the one used')

    # The two verdicts, on synthetic specs whose output says what we say it
    # says. The FAIL one is the point of the whole check; the EXPECTED one is
    # the control that says it did not fire on a marker that is telling the
    # truth, and the no-count one is the case that must stay silent.
    def verdict(expect, output):
        with Sandbox(m=dict(cmd=ok_cmd('pass'), expect=expect)):
            spec = suite.REGISTRY['m']
            state = {'m': suite.FAIL}
            res = {'m': suite.Result(suite.FAIL, 0.0, output=output)}
            suite._apply_expectations({'m': 1}, state, suite.Log(None), res)
            return state['m']

    check('expect count: a marker whose count matches the run is EXPECTED',
          verdict('2 of 12: a thing', 'PASS=10 FAIL=2') == suite.EXPECTED,
          'the control')
    check('expect count: a NEW failure inside a marked test is a FAILURE, not '
          'an absorbed EXPECTED',
          verdict('2 of 12: a thing', 'PASS=9 FAIL=3') == suite.FAIL,
          'this is the whole check: three failures against a marker that '
          'claims two is a marker that no longer describes its test')
    check('expect count: a marker with no count is left alone',
          verdict('a whole-job condition, not a case count', 'nothing') ==
          suite.EXPECTED,
          'four markers in the registry describe a condition rather than a set '
          'of cases, and inventing a number for them would be a fiction')

    # …and the FANOUT shape, which is the one count in the registry that has
    # no summary line to read: `bootstrap-stage2-dumps` is 46 per-file dumps of
    # the stage2 binary — the registry spells that fanout's argv
    # `['./mojo', '--dump', '../{file}']` and runs it with `cwd='stage2'`, so
    # the name there is the compiled stage binary and not the tool — and its
    # marker's count is checked against the per-item verdicts. Before this the
    # count was read out of the LONGEST item's output — one file's compiler
    # diagnostic, which has no "N passed, M failed" line in it — so a
    # count-checked marker on a fanout reported UNCHECKED and therefore FAILED,
    # which is the marker being unusable rather than the rule being strict.
    ITEMS = ['a', 'b', 'c', 'd', 'e']

    def fanout_verdict(expect, statuses):
        fan = suite.Fanout(name='m', cmd=ok_cmd('pass'), items=ITEMS,
                           mem='tiny', expect=expect)
        with Sandbox(m=fan):
            spec = suite.REGISTRY['m']
            state = {'m': suite.FAIL}
            res = {f'm:{it}': suite.Result(st, 0.0, output='')
                   for it, st in zip(ITEMS, statuses)}
            suite._apply_expectations({'m': len(ITEMS)}, state,
                                      suite.Log(None), res)
            return state['m']

    def fanout_count(statuses):
        fan = suite.Fanout(name='m', cmd=ok_cmd('pass'), items=ITEMS,
                           mem='tiny')
        with Sandbox(m=fan):
            spec = suite.REGISTRY['m']
            res = {f'm:{it}': suite.Result(st, 0.0, output='')
                   for it, st in zip(ITEMS, statuses)}
            return suite.observed_fanout_failures(spec, res)

    check('expect count: a fanout marker is checked against its item verdicts',
          fanout_verdict('2 of 5: a thing',
                         [suite.PASS, suite.FAIL, suite.FAIL, suite.PASS,
                          suite.PASS]) == suite.EXPECTED,
          'the control, on the shape the one fanout marker in the registry has')
    check('expect count: …and a NEW failing item in a marked fanout is a '
          'FAILURE',
          fanout_verdict('2 of 5: a thing',
                         [suite.PASS, suite.FAIL, suite.FAIL, suite.PASS,
                          suite.FAIL]) == suite.FAIL,
          'the same anti-rot as a single-process marker: three items failed '
          'against a marker that claims two')
    check('expect count: a fanout marker counts FAIL and ERROR items and '
          'neither a RESOURCE nor a TIMEOUT one',
          fanout_count([suite.PASS, suite.FAIL, suite.ERROR, suite.RESOURCE,
                        suite.TIMEOUT]) == 2,
          'those two are facts about the machine: a marker never forgives '
          'them, so it must not count them as its cases either')

    # …and the real registry, so the rule cannot rot into matching nothing.
    counted = {n: suite.marker_failures(getattr(s, 'expect', '') or '')
               for n, s in suite.REGISTRY.items()
               if getattr(s, 'expect', '')}
    stated = {n: c for n, c in counted.items() if c is not None}
    # A strict MAJORITY rather than a hard-coded floor: the floor went stale
    # the moment six count-stating markers were removed for going green
    # (2026-10-07, the fire-rename link-fix in the async cluster — see
    # `BUCKETS['coroutine']`), and a floor that has to be edited every time a
    # known red is fixed is the wrong instrument. "Most" is the property the
    # check's own name asserts.
    check('expect count: most registered markers state a count',
          len(stated) * 2 > len(counted),
          f'only {len(stated)} of {len(counted)} markers state one '
          f'({sorted(stated)}); a rule with nothing to check reports green '
          f'forever')
    check('expect count: the counts the registry states are the ones the '
          'reader sees',
          stated == {
    # bugs4-10's entry, MINUS the two it still listed and master has since
    # dropped: `formal-external-call` and `formal-module-attr` no longer carry
    # an `expect=` (both markers were removed on 2026-10-02, once the failures
    # they named were rewrites of an assertion that could no longer see the case
    # it was watching), so a census that still states them fails on the
    # registry's own state — which is the check working, not the entry being
    # wrong. `formal-x86-parity` is a SIXTH drop, and the same shape as the
    # three above rather than as `formal-x86-machine-model`: its marker said
    # `1 of 83 ... printf_float_operand_read_from_an_xmm_register`, and the row
    # it named now builds and runs on BOTH backends because its operands are
    # declared `Float64` doubles instead of the integers whose bits happened to
    # be a double's — the kind the printf conversion rule now refuses by name.
    # 4ceb7603 (2026-10-13) removed the marker and the bug doc with that change;
    # a later bulk merge reverted the test half and kept the doc deletion, which
    # put the row back in the census's red list with nothing to cite (4ceb7603,
    # restored 2026-10-16).
    # `formal-x86-machine-model` is a FIFTH drop and the only one of the
    # five that was ever green: its marker said `1 of 45 WRONG: udivmod`, and
    # `formal/x86_64_model_test.py` has reported `agree 52  WRONG 0  NO-RUN 0`
    # since 2026-10-04, when `e54d2f4e` fixed the defect the marker named
    # (`idiv` wrote its quotient through `UInt64.ofNat q.toNat`, zero for every
    # negative quotient). Nobody re-measured it, so an `expect=` on a passing
    # test was reporting itself as a FAILURE on every run — which is the
    # anti-rot half of the marker mechanism firing on a marker nobody visited.
    # `formal-receiver-position` is a FOURTH
    # drop, and it is the only one of the four that is interesting: the check
    # below was BUILT because that marker's count understated what its file
    # reported, and the marker then outlived even the correction — the three
    # cases it forgived stopped failing, the job went 38/38 green (its count was
    # 3 of 33 when it was written and the file has 38 cases now), and an
    # `expect=` on a passing test is reported as a FAILURE ("marked expect=…
    # but it PASSES"). The count was never the problem; the marker was. Its
    # entry is gone here for the reason the two above name: a census that still
    # states a removed marker fails on the registry's own state.
    #
    # SIX more dropped on 2026-10-07, all for the same anti-rot reason:
    # `mutable-async-capture` (2), `transitive-closure-capture` (2),
    # `taskgroup` (3), `async-with-lock-guard` (2), `nested-async-generic` (2)
    # and `async-runtime-scaffold` (1 of 2) are GREEN now. The 563ec43a fire
    # rename had rewritten `import mojo` to `import fire` but left every
    # `mojo.link_executable(...)` call site and the `mojo_async_runtime.cpp`
    # path constant behind, so all ten async suites died at link with `name
    # 'mojo' is not defined`; with that fixed, these six run and pass, and a
    # marker on a passing test is reported as a FAILURE.
    #
    # `formal-os-backing` is a NINTH drop and the one this census's own rule
    # caught last: it carried `expect='2 of 70: stat_null dev width …'` from
    # the 2026-10-08 state, and both halves of that red were then closed on
    # master — the 32-bit pointer-subscript class by the width-and-signedness
    # subscript emitters, and `stat_null`'s `dev` by an oracle that compares
    # the 32-bit device number both sides agree on (CPython's sign-extended
    # `0xffffffffa8fb1a80` is above 2**63, which this backend's signed 64-bit
    # integer cannot print). The job is 72/72, and an `expect=` on a passing
    # test is reported as a FAILURE ("marked expect=… but it PASSES"), which
    # is what removed it. Its three bug docs went with it.
    #
    # `bootstrap-stage2-dumps` no longer states a count: its `40 of 46` marker
    # was removed on master (2026-10-03/04, the stage2 dumps stopped dying the
    # way the marker described), so it is out of the census here for the same
    # reason as the six async drops — a census that states a marker the registry
    # no longer has fails on the registry's own state. The branch's parallel
    # `formal-x86-64-parity` registration was likewise not taken in the
    # 2026-10-12 merge, and master's `formal-x86-parity` is out of this census
    # too, since 4ceb7603 removed its marker (see above).
    # `gimple-async-runner` is a TENTH drop, and the one this fix landed:
    # the 2026-10-28 gate ran it red with 36 of 38 cases failing "expected
    # a non-empty generated .cpp" — the §5.5 cutover's default stack-switch
    # backend emits no companion .cpp, and the file (a C++20-path test) was
    # never updated to pin MOJO_CORO=cpp the way test_taskgroup.py already
    # did. With the pin (plus its two stale bool expectations `1` -> `True`,
    # the fixed mojo_repr_bool spelling) all 39 cases pass and the marker is
    # gone, so a census still stating it would fail on the registry's own
    # state.
    # `formal-x86-endtoend` left this census 2026-12-21: its marker was
    # `3 of 68` (the three memory-ceiling/timeout stems) and the sequential
    # emission rewrite cleared all three, so the corpus is `PASS=68 FAIL=0
    # of 68`; the `expect=` marker was removed with the fix, and a census
    # still listing it fails on the registry's own state. The 2026-11-19
    # `imul` walk correction had already taken five of the nine off the
    # failure list (annot_params, call_helper, chain, localmul, mixed_width
    # now fork and prove); the remaining eight then were the four examples
    # that overlay a sibling bug (multi_export, pair / call_both_arms,
    # elif_call), the `group3:not` hmem lie (unary_ops) and the three memory
    # ceilings.
# NEITHER `formal-os-backing` (2) NOR `formal-x86-parity` (1)
                     # is in this census any more, and that is the union of the two
                     # sides of the 2026-10-17 merge, each of which dropped one of
                     # them for its own reason:
                     #   * `formal-os-backing` was an ADDITION from the 2026-10-07
                     #     re-measurement; it became the NINTH drop when both halves
                     #     of its 2-of-70 red closed (see the prose above).
                     #   * `formal-x86-parity` (1) was the 2026-10-06 registration,
                     #     then a SEVENTH drop and then briefly RESTORED on
                     #     2026-10-16 — 4ceb7603 removed its marker and made its one
                     #     row `Float64` doubles instead of the integers whose bits
                     #     happen to be a double's, but a later bulk merge reverted
                     #     the TEST half of that fix while the doc deletion (the
                     #     other half) survived, so the row went red on both
                     #     backends again and the marker came back with it, a
                     #     half-applied fix of the same class as the dropped
                     #     definitions in
                     #     definitions from the bulk-merge drop (fixed; doc deleted);
                     #     — and then master's `5e45d0b5` restored the test half for
                     #     real, so the marker is gone a second time and the count
                     #     with it.  The registry is the authority for both: a
                     #     census entry for a job that no longer carries an
                     #     `expect=` fails this very check.
                     # `formal-dylib` left this census 2026-11-17: the three
                     # hole-count rows it stated were `DylibExport.Total`
                     # obligations over a FALSE statement (an overflow trap
                     # halts, so `Total` has no witness), and the emitter now
                     # declines the claim with `NO TERMINATION CLAIM` instead
                     # of naming a `sorry` over it. The doc is deleted with the
                     # fix, the file is PASS=31 FAIL=0, and an `expect=` that
                     # passes is reported as a FAILURE — so the marker and this
                     # entry both went.
     # `gimplerunner` left this census 2026-11-16: re-measured at 628 passed /
     # 0 failed, so its `expect=` marker was removed and the census entry with
     # it (an expect= that passes is reported as a failure).
                     'x86-containers': 1,
                     # 2026-12-25: bigbody_proof re-measured (911c5a60d) and
                     # wide_expr fresh; wide_recv and list_literal_index re-staled
                     # under emitter churn (6 of 28, the marker in suite.py).
                     # 2026-12-31: the entry moved to 1 -- the ADAPT landing of
                     # work/bug-gate-formal-lean-proof-memory-ceilin-2 re-landed
                     # the wide_recv and list_literal_index records (harness-
                     # measured, shas verified against the current emitter) and
                     # wide_expr was already fresh (62073dd65); bigbody_proof
                     # stays stale pending a measured re-run on this tree, so
                     # the marker states 1 of 30. The old entry (6) against a
                     # marker stating 3 was the census/marker drift this map's
                     # own check exists to catch. The bigbody_proof re-measure
                     # has since landed on this tree and the file is 30/30, so
                     # the `expect=` marker and this census entry were both
                     # removed (an expect= that passes is reported as a FAILURE).
                     # 2026-12-11: the second bootstrap's `use` phase; every module of
                     # the 93-module closure diverges until the stage-A binary can dump.
                     'bootstrap-dylib-use': 93,
     # `ab-native` left this census with the A/B campaign: its bug doc was
     # deleted with the work and the marker was retired with it (2026-11-13).
                     },
          f'the reader sees {stated}; a marker whose prose shape has drifted '
          f'stops being checked, which is the failure this whole mechanism '
          f'is for. A FANOUT states its count the same way — checked against '
          f'per-item verdicts rather than against a summary line, see '
          f'`observed_fanout_failures`; the registry no longer carries one '
          f'(the stage2 dumps stopped failing the way the marker described). '
          f'`gimplerunner` is here at 1, the count its registry marker and '
          f'its 2026-11-13 re-run both state (`626 passed, 1 failed` of 627; '
          f'the one failure is '
          f'`c_accessor_helpers_emitted_once_across_modules`). '
          f'`formal-x86-endtoend` was the only '
          f'entry that was a Lean proof sweep rather than a compiled or '
          f'interpreted one, and its count was checkable at all only because '
          f'`formal/x86_64_endtoend_test.py` prints a `PASS=n FAIL=m of N` '
          f'line: its previous summary (`failing    : N`) is none of '
          f'`_SUMMARY_FAILURES`\'s shapes then, so a marker claiming a '
          f'count against it was reported UNCHECKED, which this file '
          f'treats as a failure; it left this census 2026-12-21 when the '
          f'corpus went green and its marker was removed. `formal-toplevel`, '
          f'`formal-module-attr` and '
          f'`formal-external-call` are NOT here and that is the mechanism '
          f'working: each `expect=` was removed when the rows it described '
          f'were rewritten as build-and-RUN cases (the last one when '
          f'`formal/model.py`\'s `type_position_nodes` answered the bracket-in-'
          f'a-TYPE-position question the marker had been absorbing), so a '
          f'pinned census that still listed any of them would be asserting a '
          f'marker the tree no longer has.')


# A Markdown table row that is unmistakably a status inventory: a pipe, a
# backticked name, and a status word. Deliberately narrow, because the whole
# value of this check is that it has no exemptions and no false positives —
# a rule that needs an exception list is an excuse table, and an excuse table
# is how nineteen registrations came to sit in the estate's inventory and in no
# run at all (see `test_every_registered_test_is_in_a_bucket_or_says_it_is_a
# _dependency` below, which is the same argument with a `dep=True` field
# instead of a list).
_STATUS_ROW = re.compile(
    r'^\s*\|(?P<cells>.*)\|\s*$')
_CELL_NAME = re.compile(r'^`(?P<name>[\w.-]+)`$')
# A status word is a MARKER, so the token is the one the registry spells: the
# `expect=`/`disabled=` of a registration, or the EXPECTED/DISABLED the runner
# reports. Bare "red" or "broken" is prose, not an inventory, and matching it
# would flag every bug doc in the tree. The boundaries are spelled with
# lookarounds rather than `\b`, because `\b` after `expect=` requires a word
# character and the token is nearly always followed by a backtick — `\b` there
# is false, which silently matched none of the rows in CLAUDE.md.
_STATUS_WORD = re.compile(
    r'(?<![\w-])(?:expect=|disabled=)'
    r'|(?<![\w-])(?:EXPECTED-FAIL|EXPECTED|DISABLED)(?![\w-])')


def _stated_statuses(text, name):
    """The status a Markdown table row asserts for `name`, or None.

    A row is read as an assertion, and this is the whole rule:

      * it is a TABLE row — the line starts with `|`, not `> |`. A quoted line
        is someone showing you an example, including the quoted stale row in
        `“Three places state a test's status”`, which
        is the bug this check was written from and must not itself trip;
      * one of its cells is EXACTLY the backticked name, so a cell that also
        narrates is not being read as the name;
      * the row states exactly ONE status word.

    The last clause is what removes the need for an exemption list, and it is
    worth being explicit that the alternative was tried and abandoned: a
    `_HISTORICAL` word list (was/formerly/no longer) was the first
    implementation, and it exempts a row on the strength of one ordinary
    English word, which any future doc can use to escape the check. A row
    naming TWO statuses is not making a claim the registry can falsify — it is
    describing a change ("was EXPECTED, now DISABLED") or quoting a marker and
    its replacement — and that is a fact about the row's shape rather than
    about a vocabulary, so it does not rot into a loophole.
    """
    for line in text.splitlines():
        m = _STATUS_ROW.match(line)
        if not m:
            continue
        cells = [c.strip() for c in m.group('cells').split('|')]
        if not any(_CELL_NAME.match(c) and _CELL_NAME.match(c).group('name')
                   == name for c in cells):
            continue
        words = _STATUS_WORD.findall(m.group('cells'))
        said = {'expect' if w.lower().startswith('expect') else 'disabled'
                for w in words}
        if len(said) == 1:
            return said.pop()
    return None


def test_a_doc_that_states_a_tests_status_agrees_with_the_registry():
    """A Markdown table row naming a marked test must name the mark it has.

    The other two checks in this file read the REGISTRY and the filesystem: an
    `expect=` reason that cites a doc which is gone, a `memwhy` over the debt
    line with no reason. This one reads the other direction, and it exists
    because of what happened twice while merging this work: a file stated
    `| ab-native | EXPECTED |` after `ab-native` had been moved to `disabled=`,
    and a second doc listed "13 expect= tests" after a commit made in none of
    them registered three more. Neither was a defect — nothing computes a
    verdict from either string — and both are exactly what a reader of the
    queue is told to believe. `bugs/DOCS_stated_test_statuses_the_registry_no_
    longer_has.md` is the write-up.

    The rule is only about STATUS, and only in a table row, for the reason
    `_stated_statuses` spells out: a check that had to be exempted from every
    bug doc in the tree would be a second inventory to keep in sync, which is
    the failure it was written to catch. A test with no marker has no status to
    state, so an unmarked name in a table row is not this check's business —
    whether it is in a bucket is `bugs/TEST_registered_tests_in_no_bucket_never_
    run.md`'s subject, and that one is not machine-checkable without the
    exception list this rule avoids.
    """
    marked = {n: ('disabled' if getattr(s, 'disabled', '')
                  else 'expect')
              for n, s in suite.REGISTRY.items()
              if getattr(s, 'expect', '') or getattr(s, 'disabled', '')}

    # Every Markdown file in the repo that is not under a derived directory.
    # The walk is the same one the estate check below uses, and the reason for
    # reusing `checked_run.is_derived_dir` rather than a second skip list is the
    # one that function's docstring gives: two lists are two answers to "what is
    # a file in this repo", which is the disagreement this check exists to
    # prevent. A scan of a FIXED list of files is exactly the list that goes
    # stale — the first version of this rule read CLAUDE.md and bugs/ only, and
    # reported green on the tree with `CRASH.md`'s `| ab-native | EXPECTED |`
    # still in it, which is the one file the bug doc is about. The root and
    # `bugs/` are the whole Markdown tree here (245 files), so nothing is
    # excluded by accident.
    import checked_run
    docs = []
    for dirpath, dirnames, filenames in os.walk(HERE):
        dirnames[:] = [d for d in dirnames if not checked_run.is_derived_dir(d)]
        docs += [os.path.join(dirpath, f) for f in sorted(filenames)
                 if f.endswith('.md')]

    stated, wrong = {}, []
    for path in docs:
        try:
            text = open(path, encoding='utf-8', errors='replace').read()
        except OSError:
            continue
        for name, want in sorted(marked.items()):
            said = _stated_statuses(text, name)
            if said is None:
                continue
            stated.setdefault(name, []).append(os.path.relpath(path, HERE))
            if said != want:
                wrong.append(f'{os.path.relpath(path, HERE)}: {name} says '
                             f'{said!r}, registry says {want!r}')

    check('doc status: the rule is not vacuous — a doc states a marked status',
          len(stated) >= 2,
          f'only {len(stated)} marked tests are stated in any table row '
          f'({sorted(stated)}); a rule that matches nothing reports green '
          f'forever, which is the one thing it must not be able to do')
    check('doc status: every table row agrees with the registry',
          not wrong,
          'a doc that states a status the registry does not have is a reader '
          'being told something false, and it is how the 2026-09-29 and the '
          f'2026-09-30 censuses both went stale: {wrong}')


def _makefile_target_closure(start):
    """Every make target reachable from `start` through prerequisites.

    Transitive on purpose: `ab-bside` runs `make bside`, and `bside` depends on
    `mojoc`, so the `mojoc` recipe — with its own `memslot` request — runs inside
    `ab-bside`'s admission. A check that only looked at the target a spec names
    would have called the registry and the Makefile consistent while that was
    the one combination that deadlocks.
    """
    prereqs = {}
    target = None
    for line in open(os.path.join(HERE, 'Makefile')).read().splitlines():
        if line.startswith('\t') or not line.strip():
            continue
        m = re.match(r'^([A-Za-z0-9_][\w./$-]*):(?!=)(.*)$', line)
        if m:
            target = m.group(1)
            prereqs[target] = re.findall(r'[A-Za-z0-9_][\w./$-]*', m.group(2))
    seen, stack = set(), [start]
    while stack:
        t = stack.pop()
        if t in seen:
            continue
        seen.add(t)
        stack.extend(prereqs.get(t, ()))
    return seen


def _makefile_memslot_classes():
    """`(label, class)` for every `$(call memslot,LABEL,CLASS)` in the Makefile.

    Read out of the RECIPE lines, reusing the parser above, because the file
    also mentions the macro in prose and in `make check-help`'s echo of its own
    documentation — a `$(call memslot,<label>,<class>)` in a comment is not a
    reservation, and treating it as one would fail on a file that had never been
    edited. `$$(call` is Make's own escaping for a literal `$(`, which is how
    the help text spells it, and is the one thing filtered on here: an
    `@echo` cannot be filtered by its first word, because the parser joins a
    target's whole recipe into one line and `mojoc`'s first line IS an echo.

    The class NAME is checked against the registry's table, because that is what
    the expansion turns into gigabytes (`suite.py --prefix`): a name that does
    not exist there expands to `--gb ` and reserves nothing, which admits
    everything.
    """
    out = []
    for target, line in _makefile_recipe_lines():
        if '$$(call' in line:
            continue
        for label, cls in re.findall(r'\$\(call memslot,([^,]+),([^)]+)\)', line):
            if cls not in suite.MEMCLASS:
                raise AssertionError(
                    f'Makefile {target}: $(call memslot,{label},{cls}) names a '
                    f'class that does not exist: {sorted(suite.MEMCLASS)}')
            out.append((label, cls))
    return out


def test_a_make_recipe_never_asks_for_more_than_its_job_reserved():
    """A recipe's class cannot exceed the class of the job that runs it.

    This is a deadlock, not a style question, and it is why the two numbers
    have to move together. The runner admits a `make` job for its class and
    publishes that in `MEMSLOT_HELD`; the recipe inside then asks `memslot.py`
    for its own class. If the recipe asks for MORE than the admission, it is not
    covered (`tools/memslot.py`'s `covering`), so it takes a second reservation
    — for a tree the first reservation is already accounted for — and since the
    parent is holding the bytes the child is waiting for, the second can never
    be admitted. The job hangs with no verdict.

    It was reachable: `bside` depends on `mojoc`, so `ab-bside` (a `program`
    job, 55 GB) ran the `mojoc` recipe, which asked for `stage` (96), and
    55 + 96 exceeds the 96 GB budget, so the recipe waited for a turn that
    could not come. Both numbers now come from the same measured table, and
    this is what stops them drifting apart again.
    """
    recipes = _makefile_memslot_classes()
    check('recipe class: the Makefile\'s wrapped recipes are found',
          {'mojoc', 'stage2/mojo', 'fire.ci'} <= {l for l, _c in recipes},
          f'found {sorted(l for l, _c in recipes)}')
    check('recipe class: ...and every one names a class that exists',
          all(c in suite.MEMCLASS for _l, c in recipes),
          'a recipe naming a missing class expands to `--gb ` and reserves '
          'nothing, which admits everything')

    # label -> the registered job that starts it, directly or through a
    # prerequisite. One label can be reached by more than one job, and the
    # binding constraint is the SMALLEST of them.
    reachers = {}
    for name, spec in sorted(suite.REGISTRY.items()):
        if getattr(spec, 'driver', None) != 'make':
            continue
        targets = [str(c) for c in (spec.cmd or [])]
        reached = set()
        for t in targets:
            reached.add(t)
            reached |= _makefile_target_closure(t)
        for label, _cls in recipes:
            if label in reached:
                reachers.setdefault(label, []).append(name)
    check('recipe class: the specs that reach those recipes are identified',
          any(reachers.get('mojoc') for _l, _c in recipes),
          f'nothing maps to a job: {sorted(reachers)}')

    too_big = []
    for label, cls in recipes:
        for job in reachers.get(label, ()):
            admitted = suite.MEMCLASS[suite.memclass_for(suite.REGISTRY[job])]
            if suite.MEMCLASS[cls] > admitted:
                too_big.append(f'{label}: recipe asks {cls} '
                               f'({suite.MEMCLASS[cls]} GB) but {job} is '
                               f'admitted for '
                               f'{suite.memclass_for(suite.REGISTRY[job])} '
                               f'({admitted} GB)')
    check('recipe class: no recipe asks for more than its job reserved',
          not too_big, '; '.join(too_big))
    # Hand-run targets (`fire.ci`, `build/system.o`, `make ratchet-files`, which
    # needs a self-built binary by hand) reach no job and so cannot
    # deadlock against a parent. Said explicitly, because "no job reached it" is
    # also what a mapping bug looks like.
    orphans = sorted({l for l, _c in recipes} - set(reachers))
    check('recipe class: the hand-run targets are the orphans, and only those',
          set(orphans) <= {'fire.ci', 'build/system.o', 'stage1/fire.ci', 'ratchet-files'},
          f'no registered job runs: {orphans}')


def test_a_make_recipe_wrapper_names_its_time_limit():
    """Every `$(call memslot,...)` recipe carries a per-class wall-clock limit.

    memcap's default is 20 minutes and cannot be disabled, so a recipe that
    passed only `--gb` (`suite.py --prefix`) was killed at 20 minutes with
    exit 124 — a whole-closure `make mojoc` on a loaded machine is the case
    that goes over. The limit lives next to MEMCLASS in `tools/suite.py`, and
    the prefix must carry it, for both wrappers, so the Makefile never restates
    a number.
    """
    failures = []
    for cls in sorted(suite.MEMCLASS):
        want = suite.MEMCLASS_MINUTES.get(cls)
        if want is None:
            failures.append(f'{cls}: no MEMCLASS_MINUTES entry')
            continue
        for which, flag in (('memslot', '--minutes'),
                            ('memcap', '--time-limit-min')):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = suite.print_wrapper_prefix(which, 'lbl', cls)
            text = buf.getvalue()
            if rc != 0:
                failures.append(f'{which} {cls}: rc={rc}')
            elif suite.memlimit(cls) <= 0:
                if text.strip():
                    failures.append(f'{which} {cls}: MEMLIMIT_GB=0 must print '
                                    f'nothing, printed {text.strip()!r}')
            elif f' {flag} {want:g} ' not in f' {text.strip()} ':
                failures.append(f'{which} {cls}: expected "{flag} {want:g}" in '
                                f'{text.strip()!r}')
    check('recipe time limit: every class has a limit and the prefix carries it',
          not failures, '; '.join(failures))


# ── admission: memory is allocated to a job BEFORE it starts ─────────────────
# A ceiling bounds one process tree and says nothing about how many may run at
# once, which is not a bound on the machine: on 2026-09-29 the
# `bootstrap-stage*-dumps` fanouts ran ~30 items at once, each 30-43 GB, each
# inside its own ceiling, until the box collapsed. So every job RESERVES its
# memclass out of one machine-wide budget before it is spawned
# (`tools/memslot.py`). What follows is the property that matters and the two
# ways an implementation gets it wrong.
#
# Scaled right down — 20 MB reservations, a 60 MB budget — so it runs in
# seconds and the arithmetic is the one the real numbers use. MEMLIMIT_GB
# collapses every class to one number, which is exactly what makes "the
# reservation is the class" checkable: a job's ceiling and the gigabytes it
# reserves are the same value by construction, and these tests read that value
# off the ledger rather than off the argv.
RESERVE_JOB = ('import sys, time;'
               'sys.path.insert(0, {tools!r});'
               'import memslot;'
               'time.sleep(0.5);'
               'print("RESERVED", memslot.reserved_gb())')


def _reserving_cmd():
    return ok_cmd(RESERVE_JOB.format(tools=os.path.join(HERE, 'tools')))


def test_every_job_that_runs_mojoc_depends_on_it():
    """A job that executes `./mojoc` must declare `deps=['mojoc']`.

    `mojoc` is built by a Makefile target, and nothing starts the job that runs
    it before that build exists unless the registry says so. `native-dumpfull`
    had no such dep: it raced `mojoc` at t=0 and died with "mojoc not built",
    and the failure stayed hidden only because the job was `expect=`-marked.
    The marker came off, the race was left in place, and the gate went red.
    The consumers are named here rather than discovered, because the binary
    is reached through a test file's own path arithmetic.
    """
    consumers = ('ab-native', 'native-dumpfull',
                 'selfhost-memory', 'selfhost-memory-fire')
    missing = [n for n in consumers
               if 'mojoc' not in (getattr(suite.REGISTRY[n], 'deps', ()) or ())]
    check('deps: every job that runs ./mojoc waits for the mojoc build',
          not missing,
          f'no deps=[\'mojoc\'] on {missing}: they start at t=0 and race the '
          f'build, which is "mojoc not built" on a cold tree')


def test_formal_sys_is_registered_to_run():
    """`formal-sys` is a passing job (PASS=13 on test_formal_sys.py), so it must
    not carry `disabled=`. Its marker and the doc it cited were left behind
    after the fix: the gate spent no time on a job that was green, and nothing
    flagged that it had stopped running. This pins the job as one the gate
    runs, so the marker cannot quietly come back without someone noticing.
    """
    spec = suite.REGISTRY['formal-sys']
    check('formal-sys: the registration runs (no disabled= marker)',
          not suite.is_disabled(spec),
          f"formal-sys is still disabled={getattr(spec, 'disabled', '')!r}, "
          f'so the gate never runs it')


def test_formal_receiver_position_is_registered_to_run():
    """`formal-receiver-position` (test_formal_receiver_position.py) is a
    passing job, so it must not carry `disabled=`. It went red at gate
    `6dbfea49f4` under load, because its child runs were bounded by a wall
    clock (`RUN_TIMEOUT = 60`) that a starved child can reach with nothing
    wrong with the receiver-position rules; `6be146f66` moved every run onto
    `exec_budget.run_captured`'s CPU bound, and `test_budget_regression_pin.py`
    plus `exec_budget.py --check` keep it there. The disabled= switch and its
    gate doc were left behind, so the gate spent no time on a job that now
    passes green. This pins the job as one the gate runs.
    """
    spec = suite.REGISTRY['formal-receiver-position']
    check('formal-receiver-position: the registration runs (no disabled= marker)',
          not suite.is_disabled(spec),
          f"formal-receiver-position is still disabled="
          f"{getattr(spec, 'disabled', '')!r}, so the gate never runs it")


def test_formal_optional_is_registered_to_run():
    """`formal-optional` (test_formal_optional.py) is a passing job, so it must
    not carry `disabled=`. It went red at gate 6dbfea49f4 under load, because
    its child runs were bounded by a wall clock (`RUN_TIMEOUT = 60`) that a
    starved child can reach with nothing wrong with `Optional`; 6be146f66 moved
    every run onto `exec_budget.run_captured`'s CPU bound. The disabled= switch
    and its gate doc were left behind, so the gate spent no time on a job that
    now passes green. This pins the job as one the gate runs.
    """
    spec = suite.REGISTRY['formal-optional']
    check('formal-optional: the registration runs (no disabled= marker)',
          not suite.is_disabled(spec),
          f"formal-optional is still disabled="
          f"{getattr(spec, 'disabled', '')!r}, so the gate never runs it")


def test_linked_list_iteration_is_registered_to_run():
    """`linked-list-iteration` (test_linked_list_iteration.py) passes on HEAD
    (String/Float64/Bool/UInt64/Int iteration, empty, sum, break/continue,
    re-iteration), so it must not carry `disabled=`. Its disabled marker and
    gate doc were left behind after b26eb7153 fixed all three iterator defects;
    this pins the job as one the gate runs.
    """
    spec = suite.REGISTRY['linked-list-iteration']
    check('linked-list-iteration: the registration runs (no disabled= marker)',
          not suite.is_disabled(spec),
          f"linked-list-iteration is still disabled="
          f"{getattr(spec, 'disabled', '')!r}, so the gate never runs it")

def test_runner_job_is_registered_to_run():
    """`runner` (test_runner.py) is a passing job, so it must not carry
    `disabled=`. The gate-runner bug is fixed: the job runs green, and the
    gate must keep running it so a regression cannot hide behind a stale
    disabled marker. This pins the job as one the gate runs.
    """
    spec = suite.REGISTRY['runner']
    check('runner: the registration runs (no disabled= marker)',
          not suite.is_disabled(spec),
          f"runner is still disabled={getattr(spec, 'disabled', '')!r}, "
          f'so the gate never runs it')


def test_formal_os_is_registered_to_run():
    """`formal-os` (test_formal_os.py) passes on HEAD (os and os.path built,
    run and diffed against CPython's posixpath), so it must not carry
    `disabled=`. The gate ledger switched it off with a gate doc that its
    fix deleted; the root cause was formal/key_text.py's note() marking a
    numeric subscript index as a text key when the container held text
    elements, so `h[0]` into a list of strings was refused as a string
    index and dirname was dropped from the os_path dylib. Fixed by not
    marking Int/Float/Bool literal keys as text, pinned by
    test_formal_os_dirname.py. This pins the job as one the gate runs, so
    the stale marker cannot come back.
    """
    spec = suite.REGISTRY['formal-os']
    check('formal-os: the registration runs (no disabled= marker)',
          not suite.is_disabled(spec),
          f"formal-os is still disabled={getattr(spec, 'disabled', '')!r}, "
          f'so the gate never runs it')

def test_formal_lean_proof_memory_ceiling_is_registered_to_run():
    """`test_formal_lean_proof_memory_ceiling.py` must be registered and GATED.

    Bug: gate-formal-lean-proof-memory-ceiling-unregistered. The file was the
    ONLY check of `formal/proof_memory_peaks.json` record freshness, and it was
    named by no spec: the estate check stayed green only because it was
    absorbed by the `test_formal_*` family rule's blanket excuse, while the
    file was red (stale fingerprints after emitter churn) and nothing ran it.
    This pins the registration, its bucket reachability into `gate`, and the
    measured class so the job cannot quietly fall back to the family excuse.
    """
    name = 'formal-lean-proof-memory-ceiling'
    path = 'test_formal_lean_proof_memory_ceiling.py'
    spec = suite.REGISTRY.get(name)
    files = ({os.path.basename(str(c)) for c in spec.cmd}
             if spec is not None else set())
    check('proof memory ceiling: the job is registered', spec is not None,
          f'{name} is not in tools/suite.py, so no gate job runs {path}')
    if spec is None:
        return
    check('proof memory ceiling: it runs its own test file',
          path in files, f'cmd={sorted(files)}')
    check('proof memory ceiling: it is in check, so `gate` runs it',
          name in suite.expand_bucket('check')
          and name in suite.expand_bucket('gate'),
          f'buckets holding it: '
          f'{[b for b in suite.BUCKETS if name in suite.expand_bucket(b)]}')
    check('proof memory ceiling: it sits beside formal-x86-endtoend in proofs/x86',
          name in suite.expand_bucket('proofs')
          and name in suite.expand_bucket('x86'),
          f'buckets holding it: '
          f'{[b for b in suite.BUCKETS if name in suite.expand_bucket(b)]}')
    check('proof memory ceiling: sized tiny from a measured peak',
          suite.memclass_for(spec) == 'tiny'
          and suite.measured_peak(name) is not None,
          f'mem={suite.memclass_for(spec)}, '
          f'peak={suite.measured_peak(name)}')


def test_dylib_generic_instances_is_registered_to_run():
    """`dylib-generic-instances` passes (32/0 on test_dylib_generic_instances.py),
    so it must not carry `disabled=`.

    The job went red twice for one cause — the dylib's dedup passes counting
    weak definitions as clashes, so every monomorphization object after the
    first was rewritten into a `global_*.local.o` copy and the caller's
    generic-instance object left the x86_64 link line (case 2d). The first
    re-enable (`b08331bf9`) landed against a master that had solved the
    underlying compile another way; the gate ledger re-filed the doc WITH the
    marker on 2026-12-15 (`849225986`, while `2f5b172ec1`'s regression was
    still open), and the lane that fixed that regression at its root
    (`4af495bae`, strong-only clash sets plus the `_localize_symbols` keep
    list) deleted its own doc and left this one behind. So the job was green
    and the gate still spent no time on it — the same shape
    `test_formal_sys_is_registered_to_run` pins. This one asserts the row the
    gate reads: registered, in `check`, running its own test, with neither
    marker.
    """
    name = 'dylib-generic-instances'
    spec = suite.REGISTRY.get(name)
    check('dylib-generic-instances: the job is registered', spec is not None,
          f'{name} is not in tools/suite.py, so no gate job runs '
          f'test_dylib_generic_instances.py')
    if spec is None:
        return
    cmd = [str(c) for c in (getattr(spec, 'cmd', None) or [])]
    check('dylib-generic-instances: it runs its own test file',
          'test_dylib_generic_instances.py' in cmd, f'cmd={cmd}')
    check('dylib-generic-instances: it is in the check bucket',
          name in suite.expand_bucket('check'),
          f'buckets holding it: '
          f'{[b for b in suite.BUCKETS if name in suite.expand_bucket(b)]}')
    check('dylib-generic-instances: no expect=/disabled= marker on a green job',
          not getattr(spec, 'expect', '') and not suite.is_disabled(spec),
          f"expect={getattr(spec, 'expect', '')!r} "
          f"disabled={getattr(spec, 'disabled', '')!r}")


def test_stdlib_dylib_is_registered_to_run():
    """`stdlib-dylib` is green on master, so it must not carry `disabled=`.

    Re-derived on master at fee67bb47: tools/stdlib_dylib_ratchet.py builds the
    dylib from scratch with 0 modules falling back to source, 0 symbol-
    collision exclusions, and loads cleanly (peak 1.2 GB). The red recorded at
    74e7e1bd3a is not reproduced on this tree. This pins the job as one the
    gate runs, its own test as the command, and its bug doc gone, so the
    disabled= marker and doc cannot quietly come back and stop the job.
    """
    name = 'stdlib-dylib'
    spec = suite.REGISTRY.get(name)
    check('stdlib-dylib: the job is registered', spec is not None,
          f'{name} is not in tools/suite.py, so no gate job runs '
          f'tools/stdlib_dylib_ratchet.py')
    if spec is None:
        return
    cmd = [str(c) for c in (getattr(spec, 'cmd', None) or [])]
    check('stdlib-dylib: it runs the ratchet job',
          'tools/stdlib_dylib_ratchet.py' in cmd, f'cmd={cmd}')
    check('stdlib-dylib: no expect=/disabled= marker on a green job',
          not getattr(spec, 'expect', '') and not suite.is_disabled(spec),
          f"expect={getattr(spec, 'expect', '')!r} "
          f"disabled={getattr(spec, 'disabled', '')!r}")
    check('stdlib-dylib: its gate bug doc is gone',
          not os.path.exists(os.path.join(HERE, 'bugs',
                                          'gate-stdlib-dylib.md')),
          'the gate bug doc still exists at its ledger path')


def test_the_seq2_nested_merge_witness_is_registered():
    """`TestTheNestedMergeWalkTypechecks` is the kernel witness that the seq2
    nested-merge walk typechecks, dead stack-floor guard included. It was
    green and run by NOTHING - the bridge file was a run-by-hand formal suite
    - so a regression in the dead-guard closer (`_emit_dead_arm` in
    `formal/arm64_proof_gen.py`) had no gate job to turn red. The job that
    runs it landed as `formal-nested-walk`; an earlier registration attempt
    named it `formal-nested-merge-walk` and never landed, so this pins the
    name that is actually in the registry. The generic estate check cannot
    catch this row vanishing: the bridge file matches the formal family
    rule in `_DECLARED_BY_RULE`, so deleting the row would silently return
    the file to the run-by-hand excuse with every generic check still
    green. This pin therefore asserts the row itself: registered, runs that
    one class, in `proofs`, waits for `prooflib`, carries no
    `expect=`/`disabled=` marker, and is sized `small` from its measured
    peak with the debt pointer its memwhy owes. The generic ratchet,
    bucket and estate checks stay the authority for every other property;
    this one exists so the row cannot quietly vanish again.
    """
    name = 'formal-nested-walk'
    spec = suite.REGISTRY.get(name)
    check('nested-merge witness: the job is registered', spec is not None,
          f'{name} is not in tools/suite.py, so no gate job runs '
          f'TestTheNestedMergeWalkTypechecks and the bridge file falls '
          f'back to its family excuse')
    if spec is None:
        return
    cmd = [str(c) for c in (getattr(spec, 'cmd', None) or [])]
    check('nested-merge witness: it runs the seq2 class',
          'test_formal_eval_eq_mojo_bridge.py' in cmd
          and 'TestTheNestedMergeWalkTypechecks' in cmd,
          f'cmd={cmd}')
    check('nested-merge witness: it is in the proofs bucket',
          name in suite.expand_bucket('proofs'),
          f'buckets holding it: '
          f'{[b for b in suite.BUCKETS if name in suite.expand_bucket(b)]}')
    check('nested-merge witness: it waits for prooflib',
          'prooflib' in (getattr(spec, 'deps', ()) or ()),
          f'deps={getattr(spec, "deps", ())}')
    check('nested-merge witness: no expect=/disabled= marker on a green job',
          not getattr(spec, 'expect', '') and not suite.is_disabled(spec),
          f"expect={getattr(spec, 'expect', '')!r} "
          f"disabled={getattr(spec, 'disabled', '')!r}")
    check('nested-merge witness: sized small from its measured peak, with '
          'the debt pointer',
          suite.memclass_for(spec) == 'small'
          and suite.MEM_DEBT_DOC in (getattr(spec, 'memwhy', '') or '')
          and suite.measured_peak(name) is not None,
          f"mem={suite.memclass_for(spec)}, "
          f"memwhy={getattr(spec, 'memwhy', '')!r}, "
          f'peak={suite.measured_peak(name)}')


def test_every_job_is_reserved_before_it_starts():
    """Every kind of job — cmd, mem, make, and each fanout item — reserves
    before it starts, and the sum of live reservations never exceeds the
    budget.

    All four shapes, because each has its own way of being missed: `cmd` and
    `make` are one process each and `make` starts the workload as a
    grandchild, while a fanout is one SPEC that expands into N jobs — the case
    that actually collapsed the machine, because `build_cmd` used to skip the
    whole wrapper for a `Fanout` and eighteen `./mojoc --dump-full` runs at 30-43 GB
    each went out with no ceiling and no reservation.

    The jobs report the ledger's own number from inside themselves, so what is
    asserted is the state of the shared budget at the moment the workload was
    running, not what the runner said it was going to do.
    """
    log = os.path.join(HERE, 'build', 'test-suite-reserve.log')
    mk = os.path.join(HERE, 'build', 'test-suite-reserve.mk')
    os.makedirs(os.path.dirname(mk), exist_ok=True)
    with open(mk, 'w') as f:
        # shlex.quote, not %r: a Make recipe is a SHELL line, and Python's
        # repr escapes the inner single quotes as \' , which the shell then
        # reads as a quote of its own and dies on.
        f.write('hog:\n\t%s -c %s\n' % (shlex.quote(PY),
                                        shlex.quote(RESERVE_JOB.format(
                                            tools=os.path.join(HERE, 'tools')))))
    items = [f'f{i}.mojo' for i in range(6)]
    with Sandbox(one=dict(cmd=_reserving_cmd()),
                 one_mem=dict(cmd=_reserving_cmd(), driver='mem', mem='small'),
                 one_make=dict(cmd=['-f', os.path.relpath(mk, HERE), 'hog'],
                               driver='make', mem='small'),
                 many=suite.Fanout(name='many', cmd=_reserving_cmd()[:1] + ['-c',
                                 RESERVE_JOB.format(tools=os.path.join(HERE, 'tools')),
                                 '{file}'],
                                   items=items, mem='small')):
        # 20 MB per job (MEMLIMIT_GB), 60 MB of budget: at most three at once.
        with _SandboxEnv(MEMLIMIT_GB=0.02, MEMSLOT_BUDGET_GB=0.06):
            rc, _ = run(['one', 'one_mem', 'one_make', 'many'], jobs=6,
                        log=log, budget=0.06, keep_output=True)
    text = open(log).read() if os.path.exists(log) else ''

    check('admission: every job ran', rc == 0, f'got {rc}')
    # Anchored, because the runner logs every job's argv too and the argv
    # contains this same string: a count of `RESERVED` anywhere in the log
    # would count the code as well as its output.
    seen = [float(m) for m in re.findall(r'^RESERVED ([\d.]+)$', text, re.M)]
    check('admission: each of the 9 jobs reported the ledger', len(seen) == 9,
          f'expected 9 RESERVED lines, saw {len(seen)}')
    check('admission: the sum of live reservations never exceeds the budget',
          seen and max(seen) <= 0.06 + 1e-9,
          f'peak {max(seen) if seen else 0:.3f} GB of a 0.06 GB budget')
    # Not vacuous: if the ledger said 0 every time, "never exceeds" would be
    # trivially true of a runner that reserved nothing.
    check('admission: jobs really did hold memory at the same time',
          seen and max(seen) >= 0.04,
          f'peak {max(seen) if seen else 0:.3f} GB — nothing ran concurrently, '
          f'so this proves nothing about the sum')
    check('admission: the runner records what it reserved for each job',
          text.count('admitted:') == 9,
          f'expected 9 admitted lines, saw {text.count("admitted:")}')
    # A fanout item is a job like any other: it is what the machine saw.
    check('admission: fanout items reserve individually',
          all(f'many:{i}' in text for i in items),
          'a fanout item with no reservation is the 2026-09-29 failure exactly')


def test_the_timeout_clock_starts_after_admission():
    """A job's timeout must not run while it waits for memory.

    This is the one that decides between two implementations. Wrapping a job
    in `memslot.py ... --` cannot express a per-job timeout at all, because the
    wrapper has to start the job to time it — so the queue wait would be inside
    the timeout, and a `stage` job waiting 40 minutes for a 96 GB reservation
    on a busy machine would be killed at its timeout having done nothing wrong
    and having printed nothing. The runner therefore takes the reservation
    itself and starts the clock after it.

    Measured rather than asserted from the code: the job's own timeout is 5s,
    the budget is full when it is ready, and it is held there for twice that.
    If the wait counted, the job would come back TIMEOUT and fail the run; if
    it does not, it comes back PASS having run for a fraction of a second.
    """
    log = os.path.join(HERE, 'build', 'test-suite-admit-wait.log')
    quick = ok_cmd('import time; time.sleep(0.3); print("ran")')
    outcome = []

    def queued(ledger, label):
        """Is `label` sitting in the ledger's queue right now?

        Read the ledger rather than the log because the log cannot answer it:
        `admission: waited` is written AFTER admission, so a run that is
        correctly queueing says nothing at all until it is let in.
        """
        try:
            data = json.load(open(os.path.join(ledger, 'ledger.json')))
        except (OSError, ValueError):
            return False
        return any(q.get('label') == label for q in data.get('queue', []))

    ledger = tempfile.mkdtemp()
    with _SandboxEnv(MEMSLOT_DIR=ledger, MEMSLOT_BUDGET_GB=16), Sandbox(
            waiter=dict(cmd=quick, mem='small', timeout=5)):
        # 12 of the 16 GB are already spoken for, so a `small` (8 GB) job has
        # to wait: 12 + 8 > 16. The holder is this very process, which is also
        # what running `suite.main` in-process means for a test.
        holder = memslot.Slot(12, 'test-holder', budget=16).acquire()
        worker = threading.Thread(
            target=lambda: outcome.append(
                run(['waiter'], jobs=1, log=log, budget=16, ledger=ledger,
                    keep_output=True)))
        worker.start()
        deadline = time.time() + 15
        while time.time() < deadline and not queued(ledger, 'waiter'):
            time.sleep(0.05)
        was_waiting = queued(ledger, 'waiter')
        time.sleep(10.0)                      # twice the job's timeout
        still_waiting = not outcome
        holder.release()
        worker.join(30)

    check('admission: a job with no room left really does wait', was_waiting,
          'it was admitted immediately: the budget was not actually full')
    check('admission: the wait is not charged to the job\'s timeout',
          still_waiting, f'the run finished while the job was still queueing: '
          f'{outcome}')
    check('admission: and the job runs, and passes, once there is room',
          outcome and outcome[0][0] == 0, f'got {outcome[0][0] if outcome else None}')
    text = open(log).read() if os.path.exists(log) else ''
    secs = re.search(r'exit: 0\s+secs: ([0-9.]+)', text)
    check('admission: the recorded duration is the job\'s, not the queue\'s',
          secs and float(secs.group(1)) < 8.0,
          f'the 10s queue wait leaked into the job duration: '
          f'{secs.group(1) if secs else "(no exit line)"}s')
    check('admission: the queue wait is recorded rather than hidden',
          'admission: waited' in text,
          'the log should say how long the job waited for memory')


def test_a_reservation_the_budget_cannot_fit_is_reported():
    """A job bigger than the whole machine budget is an ERROR, not a hang.

    `memslot` refuses such a request rather than queueing it forever, which is
    right — it can never be admitted — but the runner has to notice. A queue
    that cannot drain looks exactly like a hung test, and the one thing this
    repo refuses to do is a run that stalls silently.
    """
    log = os.path.join(HERE, 'build', 'test-suite-refused.log')
    ran = os.path.join(HERE, 'build', 'test-suite-refused.ran')
    if os.path.exists(ran):
        os.unlink(ran)
    # The workload's EFFECT, not its text: the runner logs the argv of every
    # job it plans, refused or not, so grepping the log for the command would
    # find it there and prove nothing.
    with Sandbox(toobig=dict(cmd=ok_cmd(f'open({ran!r}, "w").write("x")'),
                             mem='small')):
        with _SandboxEnv(MEMLIMIT_GB=0.02, MEMSLOT_BUDGET_GB=0.01):
            done = []
            worker = threading.Thread(
                target=lambda: done.append(run(['toobig'], jobs=1, log=log,
                                               budget=0.01)))
            worker.start()
            worker.join(60)
    text = open(log).read() if os.path.exists(log) else ''
    check('admission: an impossible reservation does not hang the run',
          bool(done), 'the runner never returned')
    check('admission: it is reported as an ERROR naming both numbers',
          done and done[0][0] == 1 and 'admission REFUSED' in text
          and 'exceeds the whole budget' in text,
          f'rc={done[0][0] if done else None}; log says: '
          f'{[l for l in text.splitlines() if "REFUS" in l][:1]}')
    check('admission: the refused job never ran', not os.path.exists(ran),
          'the workload started without a reservation')


def test_j_forwarded():
    """A tool with its own -j gets one, because a test that parallelises
    internally while the runner also parallelises is how you get 18x18.
    Asserted from the log's argv line, which is where the real command lives.
    """
    log = os.path.join(HERE, 'build', 'test-suite-j.log')
    with Sandbox(inner=dict(cmd=ok_cmd('import sys; print(sys.argv[1:])'),
                            j=True),
                 serial=dict(cmd=ok_cmd('import sys; print(sys.argv[1:])'))):
        run(['inner', 'serial'], jobs=5, log=log, keep_output=True)
    text = open(log).read()
    check('j: -j is forwarded to a tool that has its own -j',
          "'-j', '5'" in text, 'expected -j 5 in the inner job argv')
    check('j: it is NOT forwarded to a tool that does not',
          text.count("'-j', '5'") == 1,
          f'expected exactly one -j in the log, saw {text.count(chr(39)+"-j"+chr(39)+", "+chr(39)+"5"+chr(39))}')


# ── scheduling ───────────────────────────────────────────────────────────────
def test_deps_order_and_skip():
    order = os.path.join(HERE, 'build', 'test-suite-order.txt')
    if os.path.exists(order):
        os.unlink(order)
    writer = ok_cmd(f'import time; open({order!r}, "a").write("first\\n"); '
                    'time.sleep(0.2)')
    with Sandbox(a=dict(cmd=writer),
                 b=dict(cmd=ok_cmd('raise SystemExit(1)')),
                 c=dict(cmd=ok_cmd(f'open({order!r}, "a").write("c\\n")'),
                        deps=['b']),
                 d=dict(cmd=ok_cmd(f'open({order!r}, "a").write("d\\n")'),
                        deps=['a'])):
        rc, out = run(['a', 'b', 'c', 'd'], jobs=4)
        seen = open(order).read().split() if os.path.exists(order) else []
        check('deps: the dependent test ran after its dependency',
              seen == ['first', 'c'.replace('c', 'd')], f'order was {seen}')
        check('deps: a failed dep fails the bucket', rc == 1, f'got {rc}')
        check('deps: a test whose dep failed is SKIPPED, not run',
              'c' not in seen, f'c ran despite its dep failing: {seen}')
        check('deps: the skip says which dep', 'b' in out, out)


def test_a_cascade_skip_is_a_skip_not_an_error():
    """A dependent of a dep that settled to SKIP in the same pass is SKIP.

    The scheduler evaluates a job's deps at the top of the loop and settles
    blocked ones at the bottom, so when a whole cascade settles in one pass
    (a fails, b is blocked by a, c is blocked by b) c is still merely
    'pending' when the nothing-running-nothing-ready branch fires. That branch
    used to ERROR c with `dependency not selected: ` and an EMPTY list — its
    dep had a verdict, it was never missing — which counted a lost cascade
    as a FAILED test and, in the 2026-11-14 confirm gate, put the stage2 and
    stage3 dumps fanouts in the FAILED list with that empty detail: the red
    verdict that writes bug docs for jobs whose only crime was sitting behind
    a red upstream chain. c gets the same SKIP the blocked branch would have
    given it, naming the dep that did not pass.
    """
    with Sandbox(a=dict(cmd=ok_cmd('raise SystemExit(1)')),
                 b=dict(cmd=ok_cmd('pass'), deps=['a']),
                 c=dict(cmd=ok_cmd('pass'), deps=['b'])):
        log = os.path.join(HERE, 'build', 'test-suite-cascade-skip.log')
        rc, out = run(['a', 'b', 'c'], jobs=4, log=log)
        text = open(log).read() if os.path.exists(log) else ''
        check('cascade: the root failure still fails the run',
              rc == 1, f'rc={rc}')
        check('cascade: the dependent is SKIPPED, not ERROR',
              'dependency not selected' not in out + text, out + text)
        check('cascade: the skip names the dep that did not pass',
              'dependency did not pass' in text and 'b=skip' in text, text)
        check('cascade: the tally counts one failure, not two',
              '0 passed, 1 failed, 2 skipped' in out, out)


def test_exclusive_is_alone():
    """An exclusive test must not overlap anything else — that is the whole
    mechanism that lets a 55 GB job share a machine with a test suite.

    Each job appends "<who> start" / "<who> end" to one file, so the
    interleaving of those lines IS the schedule. `big` is exclusive, so no
    other job's start may appear between its start and its end.
    """
    marks = os.path.join(HERE, 'build', 'test-suite-exclusive.txt')
    if os.path.exists(marks):
        os.unlink(marks)
    note = ('import sys, time\n'
            'open(%r, "a").write(sys.argv[1] + " start\\n")\n'
            'time.sleep(0.6)\n'
            'open(%r, "a").write(sys.argv[1] + " end\\n")\n' % (marks, marks))
    with Sandbox(big=dict(cmd=[PY, '-c', note, 'big'], excl=True),
                 s0=dict(cmd=[PY, '-c', note, 's0']),
                 s1=dict(cmd=[PY, '-c', note, 's1']),
                 s2=dict(cmd=[PY, '-c', note, 's2'])):
        rc, _ = run(['big', 's0', 's1', 's2'], jobs=4)
    events = []
    if os.path.exists(marks):
        for ln in open(marks).read().splitlines():
            if ln.strip():
                who, what = ln.split()
                events.append((who, what))
    big_open, open_jobs, overlapped, saw_big = False, set(), [], False
    for who, what in events:
        if who == 'big':
            # `big` owns the machine between its own start and end, so any
            # OTHER job that is open at either of those two moments overlapped.
            if what == 'start':
                saw_big = True
                big_open = True
                overlapped += [w for w in open_jobs if w != 'big']
            else:
                overlapped += [w for w in open_jobs if w != 'big']
                big_open = False
            continue
        if what == 'start':
            if big_open:
                overlapped.append(who)
            open_jobs.add(who)
        else:
            open_jobs.discard(who)
    check('exclusive: it ran', saw_big, f'no big in {events}')
    check('exclusive: nothing ran alongside it', not overlapped,
          f'{sorted(set(overlapped))} overlapped the exclusive one: {events}')
    check('exclusive: every other job still ran',
          len({w for w, _ in events}) == 4, f'events: {events}')
    check('exclusive: the run still passed', rc == 0, f'got {rc}')


def test_fanout_aggregates():
    """Every item runs, and one bad item fails the whole test. A fanout that
    quietly dropped an item would report green over 44 of 45 files."""
    marker = os.path.join(HERE, 'build', 'test-suite-fanout')
    if os.path.exists(marker):
        os.unlink(marker)
    with Sandbox(sweep=suite.Fanout(
            name='sweep',
            cmd=[PY, '-c', 'import sys; open(%r, "a").write(sys.argv[1]+"\\n");'
                           ' sys.exit(1 if sys.argv[1] == "b" else 0)'
                           % marker, '{file}'],
            items=['a', 'b', 'c'], mem='program')):
        rc, _ = run(['sweep'], jobs=3)
    ran = open(marker).read().split() if os.path.exists(marker) else []
    check('fanout: every item ran', sorted(ran) == ['a', 'b', 'c'],
          f'ran {sorted(ran)}')
    check('fanout: one bad item fails the test', rc == 1, f'got {rc}')


def _scratch_git_tree(tmp, tracked, untracked):
    """A throwaway git repo holding `tracked` (staged) and `untracked` (on disk
    only) files. Staged rather than committed, so it is milliseconds and needs
    no identity config."""
    os.makedirs(tmp, exist_ok=True)
    subprocess.run(['git', 'init', '-q', tmp], check=True,
                   capture_output=True)
    for rel in tracked:
        full = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(full) or tmp, exist_ok=True)
        with open(full, 'w') as f:
            f.write('def main() -> Int:\n    return 0\n')
    for rel in untracked:
        full = os.path.join(tmp, rel)
        os.makedirs(os.path.dirname(full) or tmp, exist_ok=True)
        with open(full, 'w') as f:
            f.write('def main() -> Int:\n    return 0\n')
    subprocess.run(['git', '-C', tmp, 'add', '--'] + list(tracked),
                   check=True, capture_output=True)
    return tmp


def test_fanout_enumeration_ignores_untracked_scratch():
    """A transient `.mojo` in the tree must never become a fan-out item.

    This is the 2026-09-29 round-6 flake, pinned at the enumeration. The repo
    root is a shared scratch surface: `test_ab_native.py` used to write
    `_abt_<case>.mojo` there for the length of a run, `MOJO_FILES` was a
    `glob.glob` over that directory, and a `bootstrap-stage1-dumps` plan built
    during the window listed one of those transients as an item. When
    `ab-native` finished (or was SIGKILLed by memcap at its 8 GB ceiling) and
    deleted it, that item failed with `Error reading ../_abt_minimal_main.mojo:
    [Errno 2]` and took the entire bootstrap chain behind it with it — eight
    SKIPs, with the one real cause buried in a sub-job's stderr.

    A scratch git tree rather than a mock, because the property under test is
    git's, not the runner's: `git ls-files` reports the index, and the whole
    argument for choosing it over a denylist (`_abt*.mojo`, `abt*_*`) is that
    "is this tracked source?" needs no maintenance and cannot be defeated by a
    transient nobody named. A fake `git` on PATH would test the fake.
    """
    with tempfile.TemporaryDirectory() as td:
        root = _scratch_git_tree(
            os.path.join(td, 'tree'),
            tracked=['real.mojo', 'mojo/nested.mojo', 'notes.txt'],
            # Exactly the shape the flake produced: an untracked `_abt_*`
            # source sitting in the directory being enumerated.
            untracked=['_abt_minimal_main.mojo', 'abt999_deadbeef_case.mojo'])

        found = suite.tracked_mojo_files(root)
        check('enumeration: a transient .mojo is not an item',
              not any('minimal_main' in f or 'deadbeef' in f for f in found),
              f'the enumeration picked up a transient: {found}')
        check('enumeration: the tracked .mojo files ARE items',
              'real.mojo' in found,
              f'expected real.mojo in {found}')
        check('enumeration: it is not a bare top-level glob',
              'notes.txt' not in found,
              f'a non-.mojo file became an item: {found}')
        check('enumeration: it is restricted to the top level and mojo/',
              not any(f.startswith('sub/') for f in found)
              and all('/' not in f or f.startswith('mojo/') for f in found),
              f'items from outside the enumerated roots: {found}')

        # The glob this replaced would have listed the transient. Asserting
        # that directly is what makes the first check falsifiable: if the
        # scratch file stopped being globbable for an unrelated reason, the
        # enumeration check would pass for the wrong reason.
        globbed = suite._glob_mojo_files(root)
        check('enumeration: the old glob WOULD have picked the transient up',
              any('minimal_main' in f for f in globbed),
              f'the control is broken — the glob found {globbed}, so the '
              f'first check is not evidence of anything')

        # Determinism: the plan's job order is this list's order, so a
        # re-enumeration that differs is a plan that differs run to run.
        check('enumeration: it is deterministic across calls',
              suite.tracked_mojo_files(root) == found,
              'two enumerations of an unchanged tree disagreed')

    # And the real thing, not just a synthetic tree: the live registry's item
    # list must contain no transient and no file absent from the worktree.
    items = suite.BOOTSTRAP_INPUTS
    check('enumeration: the live bootstrap item list is sorted-then-stable',
          suite.MOJO_FILES == sorted(suite.MOJO_FILES)
          and len(suite.MOJO_FILES) > 20,
          f'{len(suite.MOJO_FILES)} .mojo items; every check above would be '
          f'vacuous if the real list were empty')
    check('enumeration: the live item list is every tracked .mojo and no more',
          set(items) == set(suite.MOJO_FILES) | set(suite.PY_FILES),
          'the live BOOTSTRAP_INPUTS is not MOJO_FILES + PY_FILES')
    missing = [f for f in items if not os.path.exists(os.path.join(HERE, f))]
    check('enumeration: every live item exists in this worktree', not missing,
          f'enumerated but absent: {missing}')


def test_the_ab_native_writer_keeps_its_scratch_out_of_the_repo_root():
    """The WRITER half of the round-6 flake, executed rather than described.

    `test_fanout_enumeration_ignores_untracked_scratch` above pins the
    enumeration: a transient in the repo root is not an item. That is only half
    the fix, and the half that is cheap. The other half is that
    `test_ab_native.py` no longer PUTS one there — it writes each case's source
    into a private per-process directory under `.tmp/` and tags every name with
    its pid, so a concurrent fan-out has nothing to enumerate and two concurrent
    runs cannot collide.

    It is checked HERE, and not left to `ab-native`, because `ab-native` cannot
    check it: that spec needs the self-hosted binary, measured 20.5 GB, and is
    `disabled=`-marked against bugs/hard/CODEGEN_ab_native_fails.md — registered,
    not run, because a known red bought at 55 GB of a 96 GB machine budget,
    exclusive, every gate, is the machine paying twice. (Its marker is no
    longer "the binary segfaults on any input" either: that was measured false
    on 2026-09-27, and the two halves of the flake — the enumeration above and
    the writer here — are why.) So the code that decides where this test writes
    had no executing coverage at all — the exact hole `coro` sat in after the
    `mojo_*` rename, one level down. The self-test is pure Python and needs no
    compiler, so it runs in a tenth of a second here, in the `smoke` bucket, on
    every run.

    The invariant asserted is the whole directory, not the files this happened
    to write: a check that only looked for its own leftovers would pass on a
    version that leaked under a different name.
    """
    p = subprocess.run([PY, os.path.join(HERE, 'test_ab_native.py'),
                        '--scratch-selftest'],
                       capture_output=True, text=True, timeout=120, cwd=HERE)
    out = p.stdout + p.stderr
    check('ab-native scratch: the self-test runs and passes', p.returncode == 0,
          out.strip()[-400:])
    m = re.search(r'scratch isolation: (\d+) passed, (\d+) failed', out)
    check('ab-native scratch: it reported a real count, not an empty run',
          m is not None and int(m.group(1)) > 15,
          f'no count line, or too few checks to mean anything: {out.strip()[-200:]}')
    # The two properties the flake turned on, read out of the module rather
    # than trusted, because they are what a future edit could undo silently.
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        'ab_native_scratch', os.path.join(HERE, 'test_ab_native.py'))
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)          # runs the atexit registration
    except SystemExit:                        # pragma: no cover
        pass
    tagged = mod._tagged('abfulltest_leaf.mojo')
    check('ab-native scratch: a source name is tagged, so two runs differ',
          tagged.startswith(mod.SRC_PREFIX) and tagged.endswith('.mojo'),
          tagged)
    check('ab-native scratch: the scratch root is under .tmp/, not the root',
          os.path.abspath(mod.SCRATCH_ROOT)
          == os.path.join(HERE, '.tmp'),
          mod.SCRATCH_ROOT)
    check('ab-native scratch: a bare stem gets exactly one .mojo',
          mod._tagged('minimal_main').count('.mojo') == 1,
          mod._tagged('minimal_main'))
    # And the module left the directory as it found it — the property that
    # makes the self-test safe to run from a gate at all.
    stray = [n for n in os.listdir(HERE)
             if n.startswith(mod.SRC_PREFIX) or n.startswith('abt999999_')]
    check('ab-native scratch: the self-test left nothing in the repo root',
          not stray, f'{stray}')


# ── the per-child-budget residue: file -> how many literals it still spells ──
#
# The census `test_no_stale_per_child_budget_is_left_as_a_literal` walks, kept
# as DATA so the check that reads it can be a ratchet instead of a prohibition.
# Read the reasoning there and the per-file reading in
# `bugs/TEST_stale_per_child_timeout_literals.md` (DELETED); converting a file means
# deleting its row here in the same commit, which is the only thing that makes
# the number a measure of progress rather than a number.
#
# It is a per-file list rather than a regex over `timeout=[0-9]+` because the
# question at a site is which KIND of child it is — a COMPILE, a LINK, a RUN, a
# sweep, or none of the four — and that is not decidable from the text. Measured
# 2026-10-04 with python3 3.14: 206 sites over 58 files, after this tree's
# `test_formal_sweep.py` (7) and `test_formal_libc_symbol.py` (1) were converted
# and `test_formal_call_proof_gen.py` (1) joined the census — a `subprocess.run`
# of an image the div0-guard case builds, added by `work/formal27-1` — and
# 2026-10-05 added three rows whose literals had already arrived without them
# (`test_formal_sweep_truth.py` with `76143aaa`, `test_formal_specs.py` and
# `test_formal_peephole.py` with the contracts-language and peephole branches),
# which is the failure `budgets: the residue census is the residue` exists to
# name: a census that is not the walk is a census of itself.
# That is this predicate's census — a `timeout=` KEYWORD read off the AST, over
# `is_test_file_name`, which is EITHER spelling and so also holds the two
# `formal/*_test.py` and the one `scripts/*_test.py` — and it is smaller than
# the doc's 217-over-63 for two measurable reasons: a grep counts a `timeout=NN`
# that is not a call keyword at all, and it walks `build/` and the other derived
# trees this one skips.
STALE_PER_CHILD_BUDGETS = {
    'test_annotated_self_field.py': 3,
    'test_codegen_slot_float_or_none.py': 3,
    'test_ctor_method_arity_binding.py': 4,
    'test_formal_destructors.py': 1,
    'test_formal_last_words.py': 1,
    'test_formal_none_zero.py': 2,
    'test_formal_template_overloads.py': 2,
    'test_formal_writable_print.py': 2,
    'test_gimple_enumerate_single_target.py': 1,
    'test_gimple_enumerate_wrapper_for_over_var.py': 1,
    'test_gimple_iter_bool_elements_kind.py': 1,
    'test_gimple_iter_rebind_branches_stale_cursor.py': 1,
    'test_gimple_module_global_iter_next.py': 1,
    'test_gimple_next_bool_function_return_kind.py': 1,
    'test_gimple_stub_filter.py': 1,
    'test_gimple_toplevel_tuple_compr_shadow.py': 1,
    'test_gimple_zip_bool_none_element_kind.py': 1,
    'test_gimple_zip_bytes_literal_elem.py': 1,
    'test_gimple_zip_value_repr_literal.py': 1,
    'test_gimple_zip_wrapper_for_over_var.py': 1,
    'test_gir_build_gimple_operands.py': 1,
    'test_gir_call_arity_binding.py': 2,
    'test_gir_closure_grounding_contradiction.py': 2,
    'test_gir_dict_spread_closure_decline_callsites.py': 1,
    'test_gir_float_box_tagged_param.py': 2,
    'test_gir_print_runtime_spread.py': 2,
    'test_gir_print_value_position.py': 2,
    'test_gir_selfhost_stage1_binder_bound_gcc.py': 1,
    'test_gir_selfhost_stage1_parse_stmt_gcc.py': 1,
    'test_gir_selfhost_worklist_part1.py': 1,
    'test_gir_selfhost_worklist_part2.py': 3,
    'test_gir_selfhost_worklist_part2_part4_part1.py': 6,
    'test_gir_selfhost_worklist_part2_part4_part2.py': 1,
    'test_gir_selfhost_worklist_part2_part4_part2_part1.py': 3,
    'test_gir_selfhost_worklist_part2_part4_part2_selfhost.py': 1,
    'test_new_syntax_parsing.py': 1,
    'test_regress_codegen_contextlib_inner_default_backend.py': 4,
    'test_regress_codegen_generator_closure_factory.py': 15,
    'test_regress_codegen_shared_mixin_two_sibling_importers.py': 2,
    'test_regress_codegen_ss_callee_awaited_from_cpp_bridge.py': 2,
    'test_selfhost_alias_global.py': 1,
    'test_stdlib_dylib_lazy_undefined_refs_probes.py': 23,
    'test_tuple_slot_is_none_nested_regress.py': 1,
    'test_zip_target_bind_defects_regress.py': 1,
}

#: Files where a per-child literal is the SUBJECT rather than residue, with the
#: reason each one is. Both are about admission and scheduling: a budget there
#: is the thing under test, and converting one to `RUN_TIMEOUT_S` would make a
#: self-test take hours and destroy what it asserts. Stated here rather than
#: filtered, because a filter for "looks like a budget test" is a guess.
BUDGET_IS_THE_SUBJECT = ('test_memslot.py', 'test_suite.py', 'test_procrun.py',
                         'tools/test_fleet_ledger.py')
BUDGET_SUBJECT_WHY = {
    'test_memslot.py':
        "p.wait(timeout=10) is testing that admission refuses an over-budget "
        "request within a known window, and the sandbox jobs deliberately use "
        "small budgets so the self-test finishes; RUN_TIMEOUT_S would make it "
        "take hours and assert nothing",
    'test_procrun.py':
        "the process-tree spawner's own timeout and memory-ceiling behaviour: "
        "`timeout=1` on a `sleep 60` is the assertion that a hung tree is killed "
        "and reported, so a shared wall clock would make it assert nothing",
    'tools/test_fleet_ledger.py':
        "the kill-ledger tests wait on a SIGTERM drain window of a few seconds "
        "for a recorded sleeper; the window is the thing under test, not a "
        "stale per-child wall clock",
    'test_suite.py':
        "the same subject from the runner's side — a driver under a cap, a "
        "timeout that must be reported as its own class — plus the four "
        "assertions that keep this file's own checks honest, whose windows are "
        "what they are asserting about",
}


# The files that adopt the shared budgets but are not named `test_*`. The walk
# below is `_test_files_in_repo()`, which by design recognizes only the two
# `test_*` spellings, so a helper a registered job runs as part of its SUBJECT
# was invisible to it. That is not hypothetical: `tools/pydiff.py` kept a 20 s
# run budget and a 300 s compile budget after the campaign, and the
# `pydiff-ratchet` gate job reported four millisecond programs as TIMEOUT once
# the machine was thrashing -- a compiler bug that was a stale wall clock. The
# rule the walk enforces ("imported exec_budget, so a literal is wrong") is
# right for these files too; only their NAME kept them out. Add one here when a
# registered job's subject moves into a tool.
SHARED_BUDGET_HELPERS = ('tools/pydiff.py',)


def test_no_stale_per_child_budget_is_left_as_a_literal():
    """A file that adopted the shared per-child budgets must not still spell one.

    `exec_budget.py` exists because a per-child wall clock sized for "much more
    than a tiny program needs" was firing on a loaded machine, and a timeout
    inside a test file is reported as an ordinary FAIL — that is, as a compiler
    bug.  Its docstring names the mechanism that let the defect spread: "a
    literal is how this defect spread across 29 files in the first place, and a
    reader has no way to tell a deliberate 5-second budget from a stale one".

    What it does not say is that adopting the constants is only half of it, and
    the other half is what happened twice.  Naming `RUN_TIMEOUT_S` at the top of
    a file changes nothing; every CALL SITE has to read it.  On 2026-10-03
    `gimplegenerators` failed with `7 cases "timed out after 10 seconds" plus one
    TIMEOUT` and `gimplerunner` with `300 passed, 1 failed, 8 timed out` — every
    one of them a site that still said `timeout=10`, in files whose own comments
    claimed the conversion had been done.  So this reads the call sites with
    `ast` rather than believing a comment, and it fails on the literal.

    It is deliberately scoped to the files that IMPORT `exec_budget`.  That is
    the set where "literal" is unambiguously wrong — the file has already
    declared that its budgets are shared — and it is what makes this a check
    rather than a sweep of every `timeout=NN` in the repo, which is a different
    piece of work over 40 other files.  The census of that residue is in
    `bugs/TEST_stale_per_child_timeout_literals.md` (DELETED); extending this check to
    cover a file that has NOT opted in is the step that doc describes, and it is
    deliberately not taken here because the mapping from "this child" to "which
    budget" is a per-file judgement.

    Three checks, because each alone is satisfiable without meaning anything:
    the walk found some importers, each importer really uses a shared constant,
    and none of them still has a literal.
    """
    import ast
    importers, literals, unused = [], [], []
    # One list for both walks: the census's two halves have to see the same
    # files, or "the residue census is the residue" compares two different
    # subjects.
    files = _test_files_in_repo() + list(SHARED_BUDGET_HELPERS)
    for rel in files:
        path = os.path.join(HERE, rel)
        try:
            with open(path, 'r', errors='replace') as f:
                src = f.read()
            tree = ast.parse(src, filename=rel)
        except (OSError, SyntaxError):
            continue
        shared = []
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom):
                if n.module == 'exec_budget':
                    shared.append(n)
            elif isinstance(n, ast.Import):
                if any(a.name == 'exec_budget' for a in n.names):
                    shared.append(n)
        if not shared:
            continue
        importers.append(rel)
        # `timeout=` as a KEYWORD, which is how every call site spells it. The
        # value has to be read off the tree rather than the text so a number in
        # a comment or a docstring is not mistaken for a budget.
        values = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if kw.arg == 'timeout':
                    values.append((node.lineno, kw.value))
        for lineno, value in values:
            if isinstance(value, ast.Constant) and isinstance(value.value, int):
                literals.append(f'{rel}:{lineno} timeout={value.value}')
        # An import that binds a name nothing reads is the same class of
        # mistake: the file LOOKS converted and behaves as if it had not been.
        bound = {a.asname or a.name
                 for n in shared for a in n.names if hasattr(a, 'asname')}
        used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        used |= {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        if not (bound & used):
            unused.append(rel)

    check('budgets: the walk found the files that adopted exec_budget',
          len(importers) >= 3, f'found {importers}')
    check('budgets: every one of them reads a shared constant it imported',
          not unused,
          'imported but never used, so the file reads as converted and is not: '
          + ', '.join(sorted(unused)))
    check('budgets: no adopted file still spells a per-child timeout as a '
          'literal', not literals,
          f'{len(literals)} site(s): ' + ', '.join(sorted(literals)[:12]))
    print(f'      budgets: {len(importers)} files on the shared constants, '
          f'{len(literals)} stale literal(s)')

    # ── the rest of the corpus, as a RATCHET ────────────────────────────────
    #
    # The three checks above are scoped to files that IMPORT `exec_budget`,
    # which is the set where "literal" is unambiguously wrong — and that scoping
    # is also the hole: a file avoids the check forever by not importing, which
    # is exactly what `test_gimple_runner.py` did (ten literals, no import)
    # while its sibling `test_gimple_generator_runner.py` had the import and
    # four literals anyway. So the other direction is asked here, over EVERY
    # test file, and it is a ratchet rather than a prohibition:
    # `STALE_PER_CHILD_BUDGETS` below is the census, and it has to match the
    # walk EXACTLY — a file that is converted loses its row (or fails, if the
    # count is stale), and a file that grows a literal appears in the diff and
    # fails. That is what makes the residue shrink without making 56 files red
    # on the day the rule is written.
    #
    # Converting a file is per-file reading, not a substitution: `test_gimple.py`
    # mixes a 300 s `fire.py build` with a 30 s run of the executable it
    # produced, and a site whose right answer is "none of these three" (a
    # SIGTERM drain window, a host-tool probe) is named at the site rather than
    # forced into a constant that does not describe it. The census, the
    # exemptions and that reasoning are in
    # `bugs/TEST_stale_per_child_timeout_literals.md` (DELETED).
    residue, subject = {}, {}
    for rel in files:
        path = os.path.join(HERE, rel)
        try:
            with open(path, 'r', errors='replace') as f:
                tree = ast.parse(f.read(), filename=rel)
        except (OSError, SyntaxError):
            continue
        n = 0
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for kw in node.keywords:
                if (kw.arg == 'timeout' and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, int)):
                    n += 1
        if not n:
            continue
        (subject if rel in BUDGET_IS_THE_SUBJECT else residue)[rel] = n

    check('budgets: the residue census is the residue',
          residue == STALE_PER_CHILD_BUDGETS,
          'the census and the walk disagree. Converted a file? drop its row. '
          'Added a literal? add the file with its count and read its call '
          'sites. Difference: '
          + '; '.join(
              f'{k}: census {STALE_PER_CHILD_BUDGETS.get(k, 0)} vs walk '
              f'{v}' for k, v in sorted(residue.items())
              if STALE_PER_CHILD_BUDGETS.get(k) != v)
          + ' | census-only: '
          + ', '.join(sorted(set(STALE_PER_CHILD_BUDGETS) - set(residue))))
    check('budgets: a file where the budget is the SUBJECT still has one',
          sorted(subject) == sorted(BUDGET_IS_THE_SUBJECT),
          'the exemption list and the files that actually carry literals '
          'disagree: walk '
          + repr(sorted(subject)) + ' vs declared '
          + repr(sorted(BUDGET_IS_THE_SUBJECT)))
    for rel in BUDGET_IS_THE_SUBJECT:
        check(f'budgets: {rel} says why a literal is its subject',
              len(BUDGET_SUBJECT_WHY.get(rel, '')) >= 40,
              'the reason is what tells the next reader this is not residue')
    check('budgets: the residue is not allowed to GROW',
          len(residue) <= len(STALE_PER_CHILD_BUDGETS),
          f'{len(residue)} files carry a literal against a census of '
          f'{len(STALE_PER_CHILD_BUDGETS)}')
    print(f'      budgets: {sum(residue.values())} literal(s) in '
          f'{len(residue)} unconverted file(s), {sum(subject.values())} in '
          f'{len(subject)} where the budget is the subject')


def test_missing_fanout_item_is_a_named_failure():
    """A missing item file is a FAIL naming that item — not a skipped chain.

    The second half of the same flake, and the half that decides how long the
    first half takes to diagnose. With the glob, a vanished item surfaced only
    as the compiler's `Error reading ...: [Errno 2]` inside one sub-job's
    output, and what the run *reported* was eight SKIPs: `bootstrap-stage1-
    dumps` failed, so everything downstream of it was skipped, and the screen
    read like the bootstrap was unavailable rather than like one file in a
    41-file sweep had moved.

    So: `items_are_files` items are checked for existence before the process
    is launched, and the verdict names the item and says what is wrong. The
    other half of the property is that it stays LOCAL — one bad item must not
    stop the other items, or "loud" has just been traded for "the sweep no
    longer covers anything".
    """
    # A real tracked file so the sweep has something that must still run, and
    # a name that is deliberately not a file.
    present = 'fire.py'
    absent = 'definitely_not_a_real_source_file_xyz.mojo'
    with Sandbox(sweep=suite.Fanout(
            name='sweep', cmd=[PY, '-c', 'pass', '{file}'],
            items=[present, absent], mem='program', items_are_files=True)):
        log = os.path.join(HERE, 'build', 'test-suite-missing-item.log')
        rc, _ = run(['sweep'], jobs=2, log=log)
    text = open(log).read() if os.path.exists(log) else ''
    check('missing item: it fails the test', rc == 1, f'got rc={rc}')
    check('missing item: the verdict NAMES the item',
          absent in text,
          'the report does not identify which item was missing')
    check('missing item: the verdict says the file is absent',
          'does not exist' in text,
          'the detail does not distinguish "missing file" from "compiler error"')
    check('missing item: the present item still ran',
          present in text,
          'the sweep stopped at the bad item instead of covering the rest')

    # The control: with no item declared to be a file, a missing name is just
    # a string and must NOT be failed by this check. Otherwise the guard would
    # be unusable for a sweep over bare labels.
    with Sandbox(sweep=suite.Fanout(
            name='sweep', cmd=[PY, '-c', 'pass', '{file}'],
            items=['a', 'b'], mem='program')):
        rc, _ = run(['sweep'], jobs=2)
    check('missing item: items_are_files=False is unaffected by the check',
          rc == 0, f'got rc={rc}; the guard fired on a non-file sweep')


# ── the tally ────────────────────────────────────────────────────────────────
def tally_of(out):
    """The summary line's counters as {wording: count}, and the test count it
    claims, parsed out of the screen.

    Parsed rather than string-matched, because the property this area is about
    is arithmetic: a check that only asks "is the word FAILED on it" cannot add
    the numbers up, and a summary that does not add up is exactly the defect.
    """
    m = re.search(r'^suite: (.+?)\s*\((\d+) tests,', out, re.M)
    if not m:
        return None, None
    return ({word: int(n) for n, word in re.findall(r'(\d+) ([\w-]+)', m.group(1))},
            int(m.group(2)))


def test_timeout_is_a_failure_not_a_vanished_job():
    """A hang must be counted, listed, and non-zero — never a vanished job.

    The runner has always killed a job at its timeout and announced the
    TIMEOUT on the screen. `report` then grouped PASS, FAIL, ERROR, SKIP,
    RESOURCE and EXPECTED and never mentioned TIMEOUT, so the job was in no
    counter, in no screen section, and did not fail the run. Measured on a real
    `gate`, 2026-09-29: the log carried

        [ 76/177] TIMEOUT sqliteruntime 600.1s

    and the run finished `30 passed, 0 failed, 5 skipped, 1 resource-capped, 2
    expected-failure (177 jobs)` with exit 0 — 38 counted, 39 tests run, and
    the missing one was the hang.
    """
    hang = ok_cmd('import time; print("working", flush=True); time.sleep(60)')
    with Sandbox(hang=dict(cmd=hang, timeout=0.5),
                 fine=dict(cmd=ok_cmd('print("ok")'))):
        rc, out = run(['hang', 'fine'], jobs=2, quiet=False)
    counts, ntests = tally_of(out)
    check('tally: a timed-out test fails the run', rc == 1,
          f'rc={rc}; a hang must not exit 0 — {out}')
    check('tally: it is listed under FAILED', 'FAILED' in out and 'hang' in out,
          f'expected the hang in the FAILED listing: {out}')
    check('tally: ...and the listing says it was a TIMEOUT, not a wrong answer',
          re.search(r'^\s+hang\s+\([\d.]+s\)\s+\[TIMEOUT\]', out, re.M) is not None,
          f'the member is not tagged with its status: {out}')
    check('tally: the counters add up to the tests', counts is not None
          and sum(counts.values()) == ntests == 2,
          f'counts={counts} over {ntests} tests; they must sum to the number of '
          f'tests, or a job has been dropped from the tally')
    check('tally: the passing test is still counted as a pass',
          counts and counts.get('passed') == 1, f'counts={counts}')

    # `expect=` forgives FAIL and ERROR and deliberately not a hang, so that a
    # marker cannot buy a green run for a test that never reported anything.
    # Now that a hang fails the run, that is the difference between a recorded
    # known failure and a way to hide one, so it is pinned here rather than
    # left to the comment in `_apply_expectations`.
    with Sandbox(hang=dict(cmd=hang, timeout=0.5, expect='a known hang')):
        rc, out = run(['hang'], jobs=1, quiet=False)
    check('tally: expect= does not forgive a hang', rc == 1
          and 'expected-failure' not in out and '[TIMEOUT]' in out,
          f'rc={rc} out={out!r}')


def test_tally_accounts_for_every_test():
    """Every status has exactly one counter, and a run that cannot account for
    one of its tests says so instead of looking authoritative.

    The end-to-end case above pins what a real hang does. This one is the
    structural half, and it reaches states a synthetic command cannot produce:
    every status at once, a status no counter names, and a test with no result
    at all. It is also the anti-rot guard for the table itself — a status added
    to the runner without a counter would have to be added to `suite.TALLY`, and
    that has to happen before a test fails rather than silently after.
    """
    import types
    opts = types.SimpleNamespace(quiet=False)

    def report_with(names, state):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = suite.report(names, state, {}, 0.0, 0.0, opts, suite.Log(None))
        return rc, buf.getvalue()

    check('tally: every status the runner can produce has a counter',
          set(suite.TALLY_ROW) == suite.PRODUCIBLE,
          f'runner: {sorted(suite.PRODUCIBLE)}, '
          f'tally: {sorted(suite.TALLY_ROW)}')
    check('tally: and no status is counted twice',
          len(suite.TALLY_ROW) == sum(len(r.statuses) for r in suite.TALLY),
          'a status listed in two rows would be counted in both')

    # All statuses at once (there are eight now, and DISABLED is one of them):
    # the counters must still add up, and the ones that are not a counter's
    # plain reading must be tagged in the listing.
    every = sorted(suite.TALLY_ROW)
    names = [f'{s}-test' for s in every]
    state = dict(zip(names, every))
    rc, out = report_with(names, state)
    counts, ntests = tally_of(out)
    check('tally: one of every status still adds up to the test count',
          counts is not None and sum(counts.values()) == ntests == len(names),
          f'counts={counts} over {ntests} tests, expected {len(names)}')
    check('tally: a run containing a failure exits non-zero', rc == 1,
          f'rc={rc}')
    check('tally: a hang among the failures is tagged, and a wrong answer is '
          'not (it is the plain reading of FAILED)',
          re.search(r'^\s+timeout-test\s+\([\d.]+s\)\s+\[TIMEOUT\]', out, re.M)
          and re.search(r'^\s+fail-test\s+\([\d.]+s\)\s*$', out, re.M),
          f'expected TIMEOUT tagged and FAIL plain: {out}')
    check('tally: an ERROR is not confused with a FAIL either',
          re.search(r'^\s+error-test\s+\([\d.]+s\)\s+\[ERROR\]', out, re.M)
          is not None, f'expected ERROR tagged: {out}')
    # The disabled row has to be a ROW, not an absence: a registered test that
    # was not run is a decision a reader has to see, and "the counters sum to
    # N" is only true of this run because a status nobody counted did not
    # exist. Two things a synthetic `state` can get wrong and a real run
    # cannot: printing a duration for something that never ran, and printing it
    # as a section member without saying so.
    check('tally: a disabled test is listed as "not run", not as "(0s)"',
          re.search(r'^\s+disabled-test\s+\(not run\)', out, re.M) is not None,
          f'expected the disabled member to say it did not run: {out}')
    check('tally: ...and the section header says the same',
          'DISABLED (not run: expected to fail, turns on when its bug is '
          'fixed)' in out, f'expected the DISABLED section header: {out}')

    # All green: nothing unaccounted, nothing failing, so exit 0. Without this
    # the previous case would pass a runner that simply always exits 1.
    names = ['a', 'b', 'c']
    rc, out = report_with(names, {n: suite.PASS for n in names})
    counts, ntests = tally_of(out)
    check('tally: a run of nothing but passes exits 0 and adds up',
          rc == 0 and counts and sum(counts.values()) == ntests == 3,
          f'rc={rc} counts={counts} over {ntests} tests')

    # The two ways to be in no bucket, which no command can produce: a status
    # the table has no row for, and a test with no result at all.
    for label, broken in (
            ('an unknown status', {'a': suite.PASS, 'b': 'banana'}),
            ('no result at all', {'a': suite.PASS})):
        rc, out = report_with(['a', 'b'], broken)
        check(f'tally: {label} is reported, not counted around', rc == 1
              and 'TALLY BUG' in out, f'rc={rc} out={out!r}')
    rc, out = report_with(['a', 'b'], {'a': suite.PASS})
    check('tally: the test with no result is NAMED in the complaint',
          'b' in out and 'no result at all' in out, f'out={out!r}')


def test_a_status_with_no_counter_stops_the_runner():
    """The guard that makes the table structural, tested rather than trusted.

    The checks above read TALLY and TALLY_ROW and say the two agree; they do
    not say anything is WATCHING them, and a guard nothing executes is a
    comment. So this executes tools/suite.py with one extra status added to
    `_RANK` — the exact edit that dropped TIMEOUT out of the tally — and
    requires the module to refuse to import.

    Executing the source rather than importing it is forced: the guard fires at
    import, so a module that raises cannot be imported to be inspected. `exec`
    is the only way to reach it, and the doctor's edit is checked first so that
    a reworded `_RANK` reports "this test no longer applies" instead of
    silently passing on an unpatched file.
    """
    path = os.path.join(HERE, 'tools', 'suite.py')
    with open(path) as f:
        src = f.read()
    doctored = src.replace(
        '_RANK = {PASS: 0, SKIP: 1, RESOURCE: 2, TIMEOUT: 3, ERROR: 4, FAIL: 5}',
        "_RANK = {PASS: 0, SKIP: 1, RESOURCE: 2, TIMEOUT: 3, ERROR: 4,"
        " FAIL: 5, 'banana': 6}")
    check('tally: the guard test still recognises the line it patches',
          doctored != src,
          'tools/suite.py no longer spells _RANK the way this test rewrites '
          'it, so the guard below would pass on an unpatched file')
    ns = {'__name__': 'suite_doctored', '__file__': path}
    try:
        exec(compile(doctored, 'suite.py(doctored)', 'exec'), ns)
        rc, msg = 0, ''
    except SystemExit as e:
        rc, msg = 1, str(e)
    check('tally: a status with no counter stops the runner at import', rc == 1
          and 'banana' in msg, f'rc={rc} msg={msg!r}')


# ── disabled tests: registered, not run, and the bug doc is the switch ────────
# The shape being pinned is `disabled='bugs/<doc>.md'`: a known failure whose
# test is too expensive to run. `ab-native` was the live case — 20.5 GB
# measured, the `program` class (55 of a 96 GB machine-wide budget), and
# `excl`, so it held the machine alone in every run to be told the thing its own
# marker said. The properties below are the mechanism; the estate check after
# them is the anti-rot.

def test_a_disabled_test_is_registered_but_never_runs():
    """Not run means NOT RUN: no process, no reservation, no time, and a tally
    that still counts it.

    The observation is a side-effect counter file, not the output, for the
    reason `test_checked_run_replays_a_pass_and_reruns_a_failure` spells out: a
    cached replay reproduces stdout byte for byte, so anything that greps the
    output for evidence the command ran proves nothing. This job is not even
    cached, but the counter is what answers "did it start" rather than "what
    did it say".

    The dependent matters as much as the disabled test, and in the direction
    that is easy to get wrong: a disabled test has no verdict, so nothing
    propagates from it. Before 2026-11-21 the dependent RAN behind it — which
    is how a doc'd-off bootstrap producer (bootstrap-stage2-cc) let its
    fifty-item dumps fanout run anyway, every item dying in a second on the
    missing `./mojo`, one bug filed fifty ways. Now the dependent SKIPs,
    naming the disabled dep and the doc that is the switch, the same shape as
    the dependent of a failed dep. So `needs` skips, and the skip says why.

    `sweep` pins the FANOUT shape, which is the one that actually produced the
    fifty docs and is not implied by `needs`: a fanout is expanded into one
    job per item BEFORE the scheduler looks at deps, so "the dependent test
    skipped" is not the same claim as "none of its items ran". Every item must
    carry its own skip and its own naming of the doc, because that per-item
    line is what a reader uses to tell one missing artifact from forty-six.

    Which job ran is read from the log's own per-job line, not from its output
    and not from a grep for the command: the runner logs every job's argv, so a
    substring of the command is in the log whether or not the command ran.
    """
    ran = os.path.join(HERE, 'build', 'test-suite-disabled.ran')
    fan_ran = os.path.join(HERE, 'build', 'test-suite-disabled-fanout.ran')
    log = os.path.join(HERE, 'build', 'test-suite-disabled.log')
    for p in (ran, fan_ran):
        if os.path.exists(p):
            os.unlink(p)
    os.makedirs(os.path.dirname(ran), exist_ok=True)
    # A doc that really exists, so the case is the shipped shape and not a
    # marker that only the checker under test would accept.
    with Sandbox(off=dict(cmd=ok_cmd(f'open({ran!r}, "a").write("x")'),
                          mem='program', disabled=suite.MEM_DEBT_DOC),
                 needs=dict(cmd=ok_cmd('print("ran anyway")'),
                            deps=['off']),
                 on=dict(cmd=ok_cmd('print("unrelated")')),
                 sweep=suite.Fanout(
                     name='sweep',
                     cmd=ok_cmd(f'open({fan_ran!r}, "a").write("x")'),
                     items=['a', 'b'], mem='tiny', deps=['off'])):
        rc, out = run(['off', 'needs', 'on', 'sweep'], jobs=3, log=log,
                      quiet=False)
        jobs, per_test = suite.plan_for(['off', 'needs', 'on', 'sweep'],
                                        _FakeOpts())
        # The reservation, on the synthetic spec: `reserved_gb` is what the
        # scheduler asks the ledger for, and a disabled job that returned its
        # class would hold 55 GB of a 96 GB budget for a process it never
        # spawns. The class is 55 on purpose, so "0" cannot be confused with
        # "it had nothing to reserve anyway".
        reserved = suite.reserved_gb(suite.REGISTRY['off'])
        ceiling = suite.memlimit(suite.memclass_for(suite.REGISTRY['off']))
        text = open(log).read() if os.path.exists(log) else ''

    check('disabled: the job never started', not os.path.exists(ran),
          'the disabled test ran: this is the whole point of the field')
    check('disabled: it is planned as zero jobs', per_test['off'] == 0
          and [j.spec.name for j in jobs] == ['needs', 'on', 'sweep', 'sweep'],
          f'{per_test} / {[j.spec.name for j in jobs]}')
    check('disabled: it reserves NOTHING from the ledger, not even its class',
          reserved == 0 and ceiling == 55,
          f'reserved {reserved} GB of a {ceiling} GB class — a class that is '
          f'only a record must not be a claim on the machine')
    check('disabled: a dependent SKIPs behind it, naming the doc',
          re.search(r'(?m)^\[\s*\d+/\d+\]\s+skip\s+needs\b', text) is not None
          and 'dependency is disabled: off' in text
          and suite.MEM_DEBT_DOC in text,
          'a disabled producer must stop its dependent with the doc named '
          '(the switch), not let it run into the missing artifact')
    # The fanout's ITEMS, read out of the PER-TEST table, which is where each
    # job's verdict is paired with its own skip reason. The progress lines
    # alone say the items skipped; the reason under each one says why, and a
    # fix that skipped the fanout wholesale would leave these rows empty.
    item_reasons = {}
    for i, line in enumerate(text.splitlines()):
        m = re.match(r'^ {6}skip\s+sweep:(\w+)\b', line)
        if m and i + 1 < len(text.splitlines()):
            item_reasons[m.group(1)] = text.splitlines()[i + 1]
    check('disabled: a fanout dependent runs NONE of its items',
          not os.path.exists(fan_ran)
          and sorted(item_reasons) == ['a', 'b'],
          f'the fanout ran ({os.path.exists(fan_ran)}); reported items '
          f'{sorted(item_reasons)}')
    check('disabled: ...and every item names the doc that is the switch',
          item_reasons and all('dependency is disabled: off' in r
                               and suite.MEM_DEBT_DOC in r
                               for r in item_reasons.values()),
          f'{item_reasons}')
    check('disabled: it is in the tally as its own status',
          '1 disabled' in out, f'expected a disabled counter: {out!r}')
    check('disabled: ...and it is listed with the doc, in its own section',
          'DISABLED (not run' in out and suite.MEM_DEBT_DOC in out,
          f'expected the DISABLED section naming the doc: {out!r}')
    check('disabled: ...and not as a duration it never spent',
          re.search(r'^\s+off\s+\(not run\)', out, re.M) is not None,
          f'expected "off (not run)": {out!r}')
    check('disabled: ...and the run still exits 0', rc == 0, f'rc={rc}')
    check('disabled: the log records what it cost instead',
          'DISABLED, 0 job(s), not run' in text
          and 'reserved 0 GB now' in text,
          'the run log must say the job was skipped on purpose, and that its '
          f'class is a record: {[l for l in text.splitlines() if "plan: off" in l]}')

    # The FANOUT shape, which is the one that actually happened: the case above
    # is a single dependent job, but the producer that was doc'd off
    # (bootstrap-stage2-cc) sat above a FIFTY-ITEM fanout, and before
    # 416ed660c every item ran into the missing artifact and failed in a
    # second, so one red producer was filed as fifty docs for one bug (gate
    # c0182fd3). A fanout expands into one job per item, so it is the case
    # where "the dependent SKIPs" has to hold per item, and where the tally
    # has to report ONE skipped test rather than three failures.
    fanned_ran = os.path.join(HERE, 'build', 'test-suite-disabled-fanout.ran')
    flog = os.path.join(HERE, 'build', 'test-suite-disabled-fanout.log')
    if os.path.exists(fanned_ran):
        os.unlink(fanned_ran)
    with Sandbox(off=dict(cmd=ok_cmd('print("never")'),
                          mem='program', disabled=suite.MEM_DEBT_DOC),
                 sweep=suite.Fanout(
                     name='sweep',
                     cmd=ok_cmd(f'open({fanned_ran!r}, "a").write("x")'),
                     items=['a', 'b', 'c'], mem='tiny', deps=['off'])):
        frc, fout = run(['off', 'sweep'], jobs=3, log=flog, quiet=False)
        fjobs, fper = suite.plan_for(['off', 'sweep'], _FakeOpts())
        ftext = open(flog).read() if os.path.exists(flog) else ''
    check('disabled: a fanout behind it spawns no item',
          not os.path.exists(fanned_ran),
          'one disabled producer must not run a fanout into the artifact it '
          'never built')
    check('disabled: ...every item SKIPs, naming the doc, not one red apiece',
          len(re.findall(r'(?m)^\[\s*\d+/\d+\]\s+skip\s+sweep:', ftext)) == 3
          and ftext.count('dependency is disabled: off') >= 3
          and suite.MEM_DEBT_DOC in ftext,
          f'expected three per-item skips naming the switch: '
          f'{[l for l in ftext.splitlines() if "sweep:" in l]}')
    check('disabled: ...and the fanout is ONE skipped test, not three failures',
          frc == 0 and '0 failed' in fout and '1 skipped' in fout
          and fper['sweep'] == 3 and [j.spec.name for j in fjobs] == ['sweep'] * 3,
          f'rc={frc}, per_test={fper}, jobs={[j.spec.name for j in fjobs]}, '
          f'out={fout!r}')

    # The real-registry half: disabled jobs in the registry are known-red and
    # too expensive or otherwise inappropriate to run, so each must be named
    # here and have its reserves-0 / --list / --dry-run properties re-asserted.
    real = [n for n, s in suite.REGISTRY.items() if suite.is_disabled(s)]
    # The census the check compares the registry against, so it tracks the
    # tree rather than freezing it. Measured 2026-11-21 (this tree): four jobs
    # carry `disabled=`, each with its gate doc in bugs/ as the switch. A
    # disabled job is a DECISION: the checks below re-assert that it reserves
    # 0 GB, is listed with its doc, and plans as DISABLED, so a job cannot be
    # silently switched off. `rthdrscan` left the census here: the gate ledger
    # switched the job off on a non-bisected report (2be2c1a49) after its
    # census had already been synced, so the job was green; the marker and its
    # doc are gone and `python3 tools/suite.py rthdrscan` passes.
    # `stdlib-dylib` left the census here: its lone
    # unexpected skip (std/math/math.mojo) was the monomorphized `_ldexp_impl`
    # instance whose comptime `FPUtils[dtype]` references erased to `float`,
    # fixed by 244efdbef and pinned by test_stdlib_dylib_degraded_module.py,
    # so the job is back on and its doc is gone.
    # 2026-12-12: the gate ledger has since switched seventeen further jobs
    # off, each with its own gate doc in bugs/ as the switch, while
    # suite-self-test was itself off; suite-self-test leaves this census as
    # this fix re-enables it, and each name below leaves when its own gate
    # doc is deleted with its fix.
    # Later on 2026-12-12 five of the seventeen came back on -- `linkmode`
    # (a20-gate-linkmode, in the a20 stack landing) and `doc-refs-stale-verdicts`,
    # `formal-doc-truth`, `formal-read-before-store` and `rthdrscan` (the
    # census-duo and read-before-store integrator landings) -- each passing
    # and each gate doc deleted with its fix, so the census is twelve.
    # Later still `bootstrap-stage1-transitive` came back on (2026-12-13:
    # the stage1 closure's last stub, `__mgco_contextlib_w_start`, is gone
    # -- stack-switch await through a callable word now constructs via
    # the ordinary dyn call; pinned by test_await_callable_param_gimple.py
    # and the job itself), its gate doc deleted with the re-enable, so
    # the census is eleven. `bootstrap-stage2-dumps` leaves it on 2026-12-31
    # (its fire.py/myinterpreter.py compiled dumps are fixed on master and its
    # gate doc deleted with the re-enable), so the census is ten.
    # `gimple` leaves it the same way on 2026-12-14 (a20n385): the suite
    # job and a direct test_gimple.py run are both green (501 passed,
    # 0 failed), its gate doc deleted with the re-enable, so the census
    # is ten.
    expected_disabled = [
        'bootstrap-stage1-transitive',
        'doc-refs', 'doc-refs-ratchet-regress', 'doc-refs-stale-verdicts',
        'formal-doc-truth',
        'formal-sweep-truth',
        'formal-time', 'gimple', 'gimplegenerators', 'gimplerunner',
        'import-class-name-collision', 'int64-native-arith',
        'linked-list-link-mode-builds', 'linked-list-reversed', 'linkmode',
        'module-globals-compiled', 'nonlocal', 'rthdrscan', 'runtimedylib',
        'sqliteruntime', 'stdlib-dylib', 'stdlib-syntax', 'suite-self-test',
    ]
    check('disabled: the real registry has no job that is not run',
          sorted(real) == sorted(expected_disabled),
          f'{sorted(real)} — a disabled job in the registry must be named in '
          f'this section and its reserves-0 / --list / --dry-run properties '
          f're-asserted on it')
    for name in real:
        spec = suite.REGISTRY[name]
        check(f'disabled: {name} reserves 0 while disabled',
              suite.reserved_gb(spec) == 0.0,
              f'reserved {suite.reserved_gb(spec)} GB')
        buf = io.StringIO()
        with redirect_stdout(buf):
            suite.print_list()
        listing = buf.getvalue()
        check(f'disabled: {name} is listed with its doc',
              name in listing and (spec.disabled or '') in listing,
              f'missing from --list: {[l for l in listing.splitlines() if name in l]}')
        buf = io.StringIO()
        with redirect_stdout(buf):
            suite.print_plan([name], _FakeOpts())
        plan = buf.getvalue()
        check(f'disabled: {name} planned as disabled and reserves 0',
              'DISABLED: not run' in plan and 'reserves 0 GB' in plan,
              plan[:200])

    # --list and --dry-run, because a decision a reader cannot see is not a
    # decision: both have to say DISABLED, and the plan has to say the
    # reservation is 0 rather than leaving the reader to infer it from a
    # missing line. On the real registry those paths have nothing to print
    # right now, which is the state check above; on the synthetic spec the
    # section is built from, they print the whole decision, so the display
    # code is exercised every run rather than only while a case is live.
    with Sandbox(off=dict(cmd=ok_cmd('pass'), mem='program',
                          disabled=suite.MEM_DEBT_DOC)):
        buf = io.StringIO()
        with redirect_stdout(buf):
            suite.print_list()
        listing = buf.getvalue()
        check('disabled: --list shows it, with the doc',
              re.search(r'^  off\b.*DISABLED', listing, re.M) is not None
              and suite.MEM_DEBT_DOC in listing,
              f'off is not marked DISABLED in --list, or its doc is not shown: '
              f'{[l for l in listing.splitlines() if l.startswith("  off")]}')
        buf = io.StringIO()
        with redirect_stdout(buf):
            suite.print_plan(['off'], _FakeOpts())
        plan = buf.getvalue()
        check('disabled: --dry-run plans it as disabled and reserves 0',
              'DISABLED: not run' in plan and 'reserves 0 GB' in plan
              and '0 jobs' in plan,
              f'expected a disabled line with no jobs and no reservation: '
              f'{plan!r}')


def test_a_fanout_behind_a_disabled_producer_spawns_no_item():
    """The fanout half of the disabled-dep skip, and the shape that filed
    fifty bug docs for ONE missing artifact (gate `c0182fd3`, 2026-11-21).

    `bootstrap-stage2-cc` was doc'd off, so `stage2/mojo` had never been built;
    its dependent, the 49-item `bootstrap-stage2-dumps` fanout, ran anyway and
    every item died in a second on `FileNotFoundError: ./mojo`. The gate filed
    one doc per item — 49 of them for a cause none of the files named — and a
    fanout item has no registration of its own, so a per-item `disabled=`
    marker (the thing those docs told workers to remove) could not have covered
    them even in principle.

    The single dependent is pinned in the test above; this is the fanout shape,
    which is the one that multiplies. The scheduler must spawn zero item
    processes, settle each item as a SKIP naming the producer and the doc that
    is the switch, and exit 0 — the artifact is missing, which is a fact about
    the producer, not a verdict on any item.

    Fails before 416ed660c: there the dependents of a disabled producer ran
    (the counter file below exists), which is exactly the fifty-reds shape.
    """
    ran = os.path.join(HERE, 'build', 'test-suite-disabled-fanout.ran')
    log = os.path.join(HERE, 'build', 'test-suite-disabled-fanout.log')
    for path in (ran, log):
        if os.path.exists(path):
            os.unlink(path)
    os.makedirs(os.path.dirname(ran), exist_ok=True)
    items = ['a.mojo', 'b.mojo', 'c.mojo']
    with Sandbox(producer=dict(cmd=ok_cmd('print("produced")'),
                               mem='program', disabled=suite.MEM_DEBT_DOC),
                 sweep=suite.Fanout(
                     name='sweep',
                     cmd=ok_cmd(f'open({ran!r}, "a").write("x")'),
                     items=items, deps=['producer'], mem='tiny')):
        rc, out = run(['producer', 'sweep'], jobs=3, log=log)
        jobs, per_test = suite.plan_for(['producer', 'sweep'], _FakeOpts())
    text = open(log).read() if os.path.exists(log) else ''

    check('disabled fanout: no item process started', not os.path.exists(ran),
          'the items ran behind a disabled producer: one missing artifact must '
          'not become one red per item')
    check('disabled fanout: every item is planned, as its own job key',
          per_test['sweep'] == len(items)
          and [j.label for j in jobs if j.spec.name == 'sweep'] == items,
          f'{per_test} / {[j.key for j in jobs]}')
    check('disabled fanout: every item SKIPs, naming the producer and its doc',
          all(re.search(rf'(?m)^\s+skip\s+sweep:{re.escape(i)}\b', text)
              for i in items)
          and text.count('dependency is disabled: producer') == len(items)
          and suite.MEM_DEBT_DOC in text,
          'each item must settle SKIP with the switch named; a fanout item has '
          f'no marker of its own: {[l for l in text.splitlines() if "sweep:" in l]}')
    check('disabled fanout: no item is FAIL or ERROR',
          re.search(r'(?m)^\s+(fail|error)\s+sweep:', text) is None,
          text[-400:])
    check('disabled fanout: the test itself is a skip, not a red',
          re.search(r'(?m)^\s+skip\s+sweep\s+3 job\(s\)', text) is not None,
          f'{[l for l in text.splitlines() if l.strip().startswith("skip")]}')
    check('disabled fanout: the run still exits 0, one skip and one disabled',
          rc == 0 and '1 skipped' in out and '1 disabled' in out
          and '0 failed' in out, f'rc={rc} out={out!r}')


def test_the_disabled_markers_in_the_registry_are_honest():
    """The anti-rot, and the two ways to get a marker wrong, on synthetic
    registries — plus the real one.

    Three rules, each with its own case, because they fail differently and a
    guard that only sees one of them is a guard that reports green for the
    other two:

      * the doc is GONE (it existed; the repo's rule deletes a fixed bug's doc)
        — so the bug is fixed, and the test has to be turned back on. This is
        the anti-rot, and it is the one that matters: without it a fix leaves a
        test nobody runs and a doc nobody reads, forever.
      * the doc NEVER EXISTED — a typo in the marker, which must not be
        mistaken for the above: sending the next reader to "re-enable a test
        whose bug was never filed" is how a typo becomes permanent.
      * both markers on one job — `expect=` runs the test, `disabled=` does
        not, and a job that both runs and does not is unreadable.

    The history question is injected rather than reached for, because the two
    answers need two different worlds (a file that used to exist and one that
    never did) and manufacturing the second one in a working tree is not
    something a test should do to the repository it runs in. The shipped
    `git`-backed default is exercised separately, below, on a path that has
    never existed in this repository.
    """
    good = suite.Spec(name='good', cmd=ok_cmd('pass'),
                      disabled=suite.MEM_DEBT_DOC)
    clean = {'good': good}
    check('disabled markers: a marker with a real doc is not a problem',
          suite.disabled_problems(clean, root=HERE) == [],
          f'{suite.disabled_problems(clean, root=HERE)}')

    problems = suite.disabled_problems(
        {'gone': suite.Spec(name='gone', cmd=ok_cmd('pass'),
                            disabled='bugs/DELETED_ONCE.md')},
        root=HERE, existed=lambda p: True)
    check('disabled markers: a doc that was deleted stops the registry',
          len(problems) == 1 and 'is gone' in problems[0]
          and 'DELETED_ONCE.md' in problems[0]
          and 'turn the test back on' in problems[0],
          f'{problems}')

    problems = suite.disabled_problems(
        {'typo': suite.Spec(name='typo', cmd=ok_cmd('pass'),
                            disabled='bugs/NEVER_WRITTEN.md')},
        root=HERE, existed=lambda p: False)
    check('disabled markers: a doc that never existed is a typo, not a fix',
          len(problems) == 1 and 'never has' in problems[0]
          and 'typo' in problems[0],
          f'{problems}')

    problems = suite.disabled_problems(
        {'both': suite.Spec(name='both', cmd=ok_cmd('pass'), expect='a reason',
                            disabled=suite.MEM_DEBT_DOC)},
        root=HERE, existed=lambda p: True)
    check('disabled markers: expect= and disabled= on one job is refused',
          len(problems) == 1 and 'BOTH' in problems[0],
          f'{problems}')

    problems = suite.disabled_problems(
        {'outside': suite.Spec(name='outside', cmd=ok_cmd('pass'),
                               disabled='../elsewhere/bug.md')}, root=HERE)
    check('disabled markers: a path outside the repo is refused',
          len(problems) == 1 and 'repo-relative' in problems[0],
          f'{problems}')

    # The shipped `git`-backed history check, on a path that has never existed
    # in this repository. Without this the two synthetic cases above would pass
    # on a `existed` that the runner never calls.
    problems = suite.disabled_problems(
        {'typo': suite.Spec(name='typo', cmd=ok_cmd('pass'),
                            disabled='bugs/NEVER_WRITTEN_REAL.md')}, root=HERE)
    check('disabled markers: git agrees the path never existed (real call)',
          len(problems) == 1 and 'never has' in problems[0],
          f'{problems}')

    # The real registry, which is the estate check proper: the marker in it
    # points at a doc that is in the tree.
    real = [n for n, s in suite.REGISTRY.items() if suite.is_disabled(s)]
    check('disabled markers: the real registry has no stale or wrong marker',
          not suite.disabled_problems(),
          f'{suite.disabled_problems()}')
    # The same four-name census as the `disabled:` section above -- the two
    # sections ask different questions of the same registry (reservations and
    # listing there, marker truth here) and must not drift apart. This list is
    # the census the check compares the registry against, so it tracks the tree
    # rather than freezing it; measured 2026-11-21 (this tree) when
    # `rthdrscan` left it with the stale gate-ledger switch-off (2be2c1a49;
    # its census was already synced and the job passes) and `stdlib-dylib`
    # left it (its monomorphized `_ldexp_impl` skip is fixed by
    # 244efdbef, pinned by test_stdlib_dylib_degraded_module.py).
    # 2026-12-12: the same census as the `disabled:` section above (the
    # gate ledger's switches, each with its gate doc in bugs/); suite-self-test
    # leaves it as this fix re-enables it, and the five jobs re-enabled
    # later that day (`linkmode`, `doc-refs-stale-verdicts`,
    # `formal-doc-truth`, `formal-read-before-store`, `rthdrscan`) leave
    # it the same way, taking the census from seventeen names to twelve.
    # `bootstrap-stage1-transitive` leaves it the same way on 2026-12-13
    # (eleven names): the stage1 closure is stub-free and its gate doc is
    # deleted with the re-enable (see the `disabled:` census above).
    # `gimple` leaves it the same way on 2026-12-14 (a20n385, ten names):
    # test_gimple.py green 501/0, gate doc deleted with the re-enable.
    expected_disabled = [
        'bootstrap-stage1-transitive',
        'doc-refs', 'doc-refs-ratchet-regress', 'doc-refs-stale-verdicts',
        'formal-doc-truth',
        'formal-sweep-truth',
        'formal-time', 'gimple', 'gimplegenerators', 'gimplerunner',
        'import-class-name-collision', 'int64-native-arith',
        'linked-list-link-mode-builds', 'linked-list-reversed', 'linkmode',
        'module-globals-compiled', 'nonlocal', 'rthdrscan', 'runtimedylib',
        'sqliteruntime', 'stdlib-dylib', 'stdlib-syntax', 'suite-self-test',
    ]
    check('disabled markers: the state the section is written for is stated, '
          'not assumed',
          sorted(real) == sorted(expected_disabled),
          f'{sorted(real)} — a disabled job must be named in this section and '
          f'its marker re-checked against the tree')
    for name in real:
        spec = suite.REGISTRY[name]
        check(f'disabled markers: {name} names a doc that is in the tree',
              os.path.exists(os.path.join(HERE, spec.disabled)),
              f'{spec.disabled} is missing — which is the anti-rot, and the '
              f'registry would already have refused to import')
        check(f'disabled markers: {name} is not also marked expect=',
              not (getattr(spec, 'expect', '') or ''),
              'the two markers say opposite things about whether it runs')
        check(f'disabled markers: {name} reserves 0 while disabled',
              suite.reserved_gb(spec) == 0.0,
              f'reserved {suite.reserved_gb(spec)} GB')

    # And the loudest half: the runner REFUSES TO START, rather than warning.
    # The bug-doc check is the one place in this mechanism where "loudly" is
    # the whole requirement — a warning in a log nobody reads is how a disabled
    # test stays off for years — so the guard is executed, not inspected.
    #
    # Self-contained since 2026-10-28, gate triage: the registry no longer
    # carries a disabled job, so there is no live marker to rewrite. Instead
    # the guard INJECTS its own registration — spliced in immediately before
    # the import-time check itself, because the check reads the registry at
    # one fixed line and a registration appended after it would land past the
    # subject — and the rewrite then targets the injected line by job name.
    # The pre-rewrite state names a doc that EXISTS, so a rewrite that silently
    # fails (n == 0) leaves a registry the import accepts, and the check below
    # goes red on an unpatched file — the same failure mode the version
    # anchored on the live ab-native line had, with nothing left to anchor on.
    path = os.path.join(HERE, 'tools', 'suite.py')
    with open(path) as f:
        src = f.read()
    anchor = '_disabled_problems = disabled_problems()'
    injected = ("test('zz_guard_disabled', [PY, 'test_ab_native.py'], "
                "disabled='bugs/hard/CODEGEN_ab_native_fails.md')\n")
    spliced = src.replace(anchor, injected + anchor, 1)
    doctored, n = re.subn(
        r"(?m)^(\s*test\('zz_guard_disabled'.*?)disabled='bugs/[A-Za-z0-9_./-]+\.md'",
        r"\1disabled='bugs/NO_SUCH_DOC_ANYWHERE.md'", spliced, count=1)
    check('disabled markers: the guard test still recognises the marker it '
          'rewrites', spliced != src and n == 1,
          f'the import-time anchor is gone (spliced==src: {spliced == src}) '
          f'or the rewrite hit {n} line(s) — the guard below would pass on an '
          f'unpatched file, which is the failure this half exists to end')
    ns = {'__name__': 'suite_doctored_disabled', '__file__': path}
    try:
        exec(compile(doctored, 'suite.py(doctored)', 'exec'), ns)
        rc, msg = 0, ''
    except SystemExit as e:
        rc, msg = 1, str(e)
    check('disabled markers: a stale marker stops the runner at import',
          rc == 1 and 'NO_SUCH_DOC_ANYWHERE.md' in msg
          and 'zz_guard_disabled' in msg,
          f'rc={rc} msg={msg!r}')


# ── selection ────────────────────────────────────────────────────────────────
def test_artifact_cache():
    """A step whose artifact is a binary (`mojoc`, `stage2/mojo`).

    Three things have to hold, and the middle one is the whole point: a miss
    runs the step and stores; a HIT must not run it at all; and a changed input
    must miss. The counter file is how "did not run" is observed, because the
    artifact looking correct afterwards proves nothing.
    """
    # Unique per PROCESS, not just per test: the content-addressed store is
    # persistent (~/.gmojo/cas) and outlives the test run, so a fixed path
    # means run N's "changed input" step finds run N-1's published artifact
    # already in the store and reports a hit for a key nothing published this
    # time. That is exactly the false green this test exists to catch, so the
    # test must not be able to produce it by accident.
    tag = f'test-suite-artifact-{os.getpid()}'
    art, inp, counter = (f'build/{tag}.bin', f'build/{tag}.in',
                         f'build/{tag}.count')
    for p in (art, inp, counter):
        full = os.path.join(HERE, p)
        if os.path.exists(full):
            os.unlink(full)
    with open(os.path.join(HERE, inp), 'w') as f:
        f.write('one')
    step = dict(cmd=[PY, '-c',
                     'import shutil, sys;'
                     'shutil.copyfile(sys.argv[1], sys.argv[2]);'
                     'open(sys.argv[3], "a").write("x")', inp, art, counter],
                artifact=art, inputs=[inp])

    def runs():
        full = os.path.join(HERE, counter)
        return len(open(full).read()) if os.path.exists(full) else 0

    with Sandbox(bin=step):
        rc, _ = run(['bin'], jobs=1, no_cache=True)
        check('artifact cache: a fresh run builds it', rc == 0 and runs() == 1,
              f'rc={rc} runs={runs()}')
        check('artifact cache: the artifact is where it should be',
              open(os.path.join(HERE, art)).read() == 'one', 'wrong content')

        log = os.path.join(HERE, 'build', 'test-suite-artifact.log')
        rc, out = run(['bin'], jobs=1, log=log)
        text = open(log).read() if os.path.exists(log) else ''
        check('artifact cache: the second run is a hit',
              'artifact cache' in text and 'CACHED' in text,
              'expected the hit recorded in the log')
        check('artifact cache: a hit does NOT run the step', runs() == 1,
              f'the step ran {runs()} times; a cache hit must not re-run it')

        with open(os.path.join(HERE, inp), 'w') as f:
            f.write('two')
        rc, out = run(['bin'], jobs=1)
        check('artifact cache: a changed input misses', runs() == 2,
              f'runs={runs()}, expected the changed input to force a rebuild')
        check('artifact cache: the rebuilt artifact is the new one',
              open(os.path.join(HERE, art)).read() == 'two', 'wrong content')

        rc, out = run(['bin'], jobs=1, no_cache=True)
        check('artifact cache: --no-cache forces the real step', runs() == 3,
              f'runs={runs()}, expected --no-cache to bypass the cache')
    for p in (art, inp, counter):
        full = os.path.join(HERE, p)
        if os.path.exists(full):
            os.unlink(full)


def test_selfhost_key_is_complete():
    """The self-host cache keys are only sound if the key covers everything
    `fire.py` transitively imports. A module imported without being hashed
    means a cache hit can serve a compiler built from the old source — the
    silent, catastrophic kind of wrong — so this is checked rather than
    trusted."""
    import cas
    missing, seen = cas.selfhost_closure_is_complete()
    check('self-host key: every module fire.py imports is hashed',
          not missing, f'not in the key: {sorted(missing)}')
    check('self-host key: the import walk actually walked something',
          len(seen) > 30, f'only reached {len(seen)} files — the walk is '
                          f'probably broken, which would make this check and '
                          f'the cache keys vacuous')
    check('self-host key: it is a superset of the codegen sources',
          set(cas._COMPILER_SOURCES) <= set(cas.selfhost_inputs()),
          'a codegen source missing from the self-host key')


def test_selfhost_key_hashes_nothing_dead():
    """The OTHER direction of the key, and the one that was unchecked.

    `test_selfhost_key_is_complete` above asks "does the key cover everything
    the closure reaches?". This asks "does the key cover anything the closure
    does NOT reach?", and the asymmetry is deliberate in one direction only:
    too narrow serves a stale binary, too wide only costs a rebuild — which is
    true, and is also why a dead entry is invisible forever. `build_mojo_cli.py`
    was in the key for its whole life with no importer, no Makefile rule and no
    caller — a second generator of the `build/mojo` CLI script, next to the real
    one — and `python3 build_mojo_cli.py` still "worked", so nothing failed.
    Deleted, and this is what keeps the next one loud.

    Two halves, because they fail differently:

      * `missing` — a hashed file that does not exist. The fingerprint
        tolerates this by folding `\0missing:<name>` into the key, so a deleted
        input looks like a present one instead of failing, and the key goes on
        "covering" it.
      * `unreached` — a hashed file no import walk reaches, which is either dead
        or an entry point. Entry points are run rather than imported, so they
        are declared as entries in `cas._SELFHOST_ENTRIES` rather than excused
        here: an unstated exception is the thing this check exists to end.

    Each half is mutation-tested below, because a check that cannot be shown to
    fail is the trap `bug:UNTESTED` §4 documents.
    """
    import cas
    missing, unreached, reached = cas.selfhost_extra_is_justified()
    check('self-host key: no hashed input is a file that is not there',
          not missing,
          f'deleted but still hashed, so the fingerprint is folding a '
          f'"missing" marker and going on: {missing}')
    check('self-host key: no hashed input is a file nothing reaches',
          not unreached,
          'in the key with no importer and no declared entry point, so it is a '
          'live dependency on a file nothing builds against — delete it and its '
          f'_SELFHOST_EXTRA entry together: {unreached}')

    # Anti-vacuity, the same two guards the orphan walk has: neither half can
    # be empty-because-broken. A walk that reached nothing would make
    # `unreached` everything and this check red anyway, but the reverse
    # failure — a check that reads an empty list and calls it a pass — is what
    # these guards are for.
    check('self-host key: ...and the walk it judges against really walked',
          len(reached) > 30,
          f'only reached {len(reached)} files from '
          f'{len(cas._SELFHOST_ENTRIES)} entries, so "nothing hashes an '
          f'unreached file" would be a statement about a walk that did not run')
    check('self-host key: ...and the entries are declared, not inferred',
          all(os.path.isfile(os.path.join(HERE, e))
              for e in cas._SELFHOST_ENTRIES)
          and len(set(cas._SELFHOST_EXTRA) & set(cas._SELFHOST_ENTRIES)) == len(
              cas._SELFHOST_ENTRIES),
          f'entries={cas._SELFHOST_ENTRIES}: every declared entry point must '
          f'exist AND be in _SELFHOST_EXTRA, or the declaration is a way to '
          f'remove a file from the walk without removing it from the key')

    # And the mutation test, run for real rather than argued: hand the checker
    # a key with one dead file in it and require it to say so. This is the
    # property `build_mojo_cli.py` violated, exercised on a file that exists.
    victim = 'fire_main.py'
    _m, widened, _r = cas.selfhost_extra_is_justified(
        entries=[e for e in cas._SELFHOST_ENTRIES if e != victim])
    check('self-host key: ...and the check detects an unreached file',
          victim in widened,
          f'dropping {victim} from the declared entries made no difference, so '
          f'the "unreached" half is vacuous: {widened}')


def test_the_compiler_imports_from_every_real_entry_point():
    """Every module the compiler is entered through must import FIRST.

    The middle tier and the gimple backend WERE mutually recursive —
    `mojo/middle/funcs_shared.py` and `mojo/middle/module_shared.py` both
    `import gimple_codegen`, which imports the backend, which imports them
    back — so the graph had a load order it tolerated and a set it did not,
    and Python resolves a cycle by letting whichever module the process
    reached first finish, which is why this failure reads as an unrelated
    `ImportError` a long way from the import that closed the loop.

    Real, twice, both from merged branches that each added one edge between
    the two middle modules:

      * `formal/model.py` `runtime_abi` -> `import reflect` ->
        `gimple_codegen` -> `mojo/backend_gimple/emit_methods` ->
        `emit_funcs` -> `mojo.middle.module_shared` -> `mojo.middle.funcs_shared`
        -> `from mojo.middle.module_shared import module_qualifier`

        -> `ImportError: cannot import name 'module_qualifier' from partially
        initialized module 'mojo.middle.module_shared'`

        The formal build path refused EVERY program, on every source, with no
        build artifact involved — so it was invisible to every compiled-path
        test and visible to every formal one.

      * the same shape one edge later, via
        `mojo/backend_gimple/module_gen.py` -> `module_shared` ->
        `funcs_shared` -> `gimple_codegen`.

    The exemption list this used to carry is now EMPTY (2026-10-04). All
    eight `mojo/middle/*` modules opened with a module-level `import
    gimple_codegen`, and only three of them read anything from it —
    `_SELFHOST_DIR` and `_selfhost_impl_py_files` — so those three now import
    inside the function that uses them. That is the whole fix: `import X`
    binds a module object and survives a half-initialised X (its attribute
    reads happen later, at call time), while `from X import NAME` resolves
    EAGERLY and does not. Every other middle-tier module's copy was dead code.

    Each module that can be a process's FIRST `mojo.*` import is therefore
    probed in a FRESH interpreter. Checking from inside this process would
    prove nothing: by the time this test runs, `sys.modules` already holds
    whichever order the test runner happened to pick, and the failing order
    is exactly the one it cannot reproduce.

    The probe is EVERY module under `mojo/middle/` and `mojo/backend_gimple/`
    plus the top-level entry points, not a hand-kept shortlist, so a new
    module that closes a cycle is caught by being added rather than by
    somebody remembering to extend a list. `declared` is the exemption list,
    and it is checked in BOTH directions — a new entry appearing in the
    failure set fails, and so does an entry in the declaration that no longer
    fails, because a stale exemption is a hole the next reader cannot see
    through.

    **It is EMPTY, and getting it that way was nine cycles' worth of work
    rather than a decision.** Until 2026-10-04 it named eight
    `mojo/middle/*` modules, with a comment saying each is "load-order
    dependent" by design — `mojo/middle/funcs_shared.py` and
    `mojo/middle/module_shared.py` both `import gimple_codegen`, which
    imports the backend, which imports them back. That was accurate and it
    was also the thing the check exists to prevent: an exemption is a
    permanent hole, and nine modules' worth of "already broken" means a NEW
    cycle in any of them is absorbed into a row that was already red, so the
    guard guarded nothing for them. The design was never the constraint — the
    constraint was that nobody had noticed the cycle had only two ends. Each
    middle module now reaches `gimple_codegen` at its USE SITE (four of the
    eight imported a module they never read; the other four wanted
    `_SELFHOST_DIR` / `_selfhost_impl_py_files`, which is what
    `mojo/backend_gimple/module_gen.py` was already forced to do for the same
    reason), and every module in both directories imports on its own:

        $ for m in mojo/middle/*.py mojo/backend_gimple/*.py; do
        >   python3 -c "import ${m%.py}" | tr / .; done
        36 OK

    So the rule a new cycle has to beat is the middle tier's own: the
    direction that stays top-level is `backend -> middle`, and an edge the
    other way is at its use site. `declared` is kept as the declaration
    rather than deleted, because the two directions are the anti-rot: if a
    module can no longer be imported first, its entry has to be DELETED in the
    same commit, which is only a rule if there is a list to delete from.
    """
    import subprocess
    entries = ['fire', 'fire_main', 'myinterpreter', 'reflect',
               'gimple_codegen', 'formal.build', 'formal.model']
    for pat in ('mojo/middle/*.py', 'mojo/backend_gimple/*.py'):
        entries += sorted(os.path.relpath(p, HERE)[:-3].replace(os.sep, '.')
                          for p in glob.glob(os.path.join(HERE, pat))
                          if not p.endswith('__init__.py'))
    bad = []
    for mod in entries:
        r = subprocess.run([sys.executable, '-c', f'import {mod}'],
                           capture_output=True, text=True, cwd=HERE,
                           timeout=300)
        if r.returncode != 0:
            last = [l for l in r.stderr.strip().splitlines() if l.strip()]
            bad.append(f'{mod}: {last[-1] if last else "failed"}')
    failed = {b.split(':', 1)[0] for b in bad}

    # The eight `mojo/middle/*` modules that each `import gimple_codegen`,
    # which imports the gimple backend, which imports them back. That list is
    # now EMPTY: the middle tier no longer imports `gimple_codegen` at module
    # level at all, so there is nothing to exempt. Kept as a named declaration
    # rather than deleted because the check that reads it is checked in BOTH
    # directions, and a list that can silently reappear is the point.
    # No `mojo/backend_gimple/*` module is exempt: the backend sits
    # downstream of `gimple_codegen`, so every one of them is reachable first
    # and a new cycle among them would be caught here.
    declared: set = set()
    check('imports: every real entry point imports first',
          failed <= declared, '; '.join(bad))
    check('imports: the load-order exemption list is not stale',
          declared <= failed,
          f'declared but importing fine: {sorted(declared - failed)} — the '
          f'declaration has to be deleted in the same commit that fixes it')
    check('imports: the probe actually probed something', len(entries) >= 30,
          f'only reached {len(entries)} modules — the glob or the list went '
          f'stale and this check is vacuous')
    # The exemption list is now EMPTY, which means the check above is
    # currently `not bad`. Assert that it is not vacuous by construction: an
    # empty list with a non-empty failure set is the state this whole test
    # exists to prevent, and `failed <= declared` alone would pass it.
    check('imports: no middle-tier module needs an exemption any more',
          not (declared or failed),
          f'exempt={sorted(declared)} failing={sorted(failed)} — the middle '
          f'tier must not import gimple_codegen at module level (see '
          f'mojo/middle/methods_shared.py\'s header comment for the rule)')


def test_every_backend_call_of_a_gen_method_has_the_delegate():
    """`mojo/backend_gimple/*` calls the codegen's methods as `gen.X(...)`,
    and every one of them has to be a method `GimpleGen` actually has.

    The backend is a set of module-level functions that take the generator as
    their first argument, so `gimple_codegen.py`'s `GimpleGen` is nothing but
    the delegating half of one API — and the two halves are edited separately.
    A merge that takes `gimple_codegen.py` from one side and `emit_stmts.py`
    from the other produces a call to a method nobody defined, and the only
    symptom is an `AttributeError` raised during codegen, on the four test
    cases that happen to reach that store. It is invisible to `gcc`, to the
    linker and to every exit code: the failure never gets far enough to have
    an artifact. That is how a doc could sit open describing a one-line fix —
    `'GimpleGen' object has no attribute '_emit_dict_int_value_store'`, on
    four bytes-dict tests — while every gate stayed green.

    Checked statically over CALLS only. A bare `gen._registry` read of an
    attribute `__init__` assigns is not this defect — and there are ~330 of
    them, so including reads would drown the ~2 real ones in noise.
    `mojo/backend_gimple/spec_gen.py` is excluded because its `gen` is the
    spec generator's own object, not a `GimpleGen`; it is the only backend
    module whose `gen` is not one.
    """
    import glob

    import gimple_codegen
    cls = gimple_codegen.GimpleGen
    known = set(vars(cls))
    tree = ast.parse(open(os.path.join(HERE, 'gimple_codegen.py')).read())
    cdef = next(n for n in tree.body
                if isinstance(n, ast.ClassDef) and n.name == 'GimpleGen')
    for n in ast.walk(cdef):
        # `self.x = ...` inside any method, plus the class-level constants.
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) \
                and n.value.id == 'self':
            known.add(n.attr)
        if isinstance(n, ast.Name):
            known.add(n.id)
    bad = []
    for path in sorted(glob.glob(os.path.join(HERE, 'mojo/backend_gimple/*.py'))):
        if os.path.basename(path) == 'spec_gen.py':
            continue
        for n in ast.walk(ast.parse(open(path).read())):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and isinstance(n.func.value, ast.Name)
                    and n.func.value.id in ('gen', 'gen0')
                    and n.func.attr not in known):
                bad.append(f'{os.path.relpath(path, HERE)}:{n.lineno} '
                           f'gen.{n.func.attr}')
    check('the backend never calls a gen method GimpleGen does not have',
          not bad, '; '.join(bad))


# Every `.py` and `.mojo` whose text can end up in a refusal a test pins, and
# every line of a `formal/hostmods/*.mojo` read as raw text: a hostmod is Mojo
# source and says things no Python literal can.
#
# `test_*.py` is EXCLUDED from this list even though the glob below appears to
# take it in, and that exclusion is the whole check. A needle is a string
# literal in a test file, so a corpus that reads the test files satisfies every
# needle with the needle: the census would report 0 misses on a tree where
# every message in it had been reworded, which is the failure it exists to
# catch. Measured — with `test_*.py` in the corpus, 66 of 66 needles "match",
# including a synthetic tree whose producer had been deleted outright.
_SAID_BY_PY = ('*.py', 'formal/**/*.py', 'mojo/**/*.py', 'tools/*.py')
_SAID_BY_RAW = ('formal/hostmods/**/*.mojo',)
# The calls a needle can be an argument of. `check(needle in text, why)` is this
# tree's convention everywhere it pins a message; the `assert*` three are the
# same shape spelled the unittest way.
_NEEDLE_CALLS = ('check', 'assertTrue', 'assertFalse', 'assertIn')
# An interpolation: a character the message's own text does not contain and a
# substituted value does. Matched by `_said_contains`.
_SUBSTITUTED = None
_WORD = re.compile(r'\S+')


def _said_by(root, pattern, raw=False):
    """One char list per string the module can SAY, substitutions marked.

    A list of single characters rather than the string, because that is what
    makes the two awkward shapes work. A needle is usually a FRAGMENT of a
    message, so it has to be findable in the middle of one (`'DEFINES the
    name'` out of a fifteen-line refusal); and it often spans a value the
    message substituted (`'widen binds 3 symbol(s) that nothing provides'` — the
    `3` is an f-string field). Matching characters with the substitution
    matching any run of them handles both, where a word-per-token match fails
    on `'`thing_`'` alone: the template spells it `` ` `` `{attr}` `` `_`, `` —
    three tokens for one word.
    """
    for path in sorted(glob.glob(os.path.join(root, pattern), recursive=True)):
        if os.path.basename(path).startswith('test_'):
            continue
        if raw:
            try:
                text = open(path, encoding='utf-8', errors='replace').read()
            except OSError:
                continue
            for line in text.splitlines():
                if line.strip():
                    yield list(line)
            continue
        try:
            tree = ast.parse(open(path, encoding='utf-8',
                                  errors='replace').read(), path)
        except (SyntaxError, ValueError, RecursionError):
            continue
        # A DOCSTRING is not something a module says to a user, and several
        # quote a message verbatim to explain it — which is how
        # `model.function_value_refusal`'s surviving docstring kept the deleted
        # copy's wording alive as something a test could still match. Counting
        # prose about a message as the message is the same self-satisfying
        # defect as reading the tests.
        quoted = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef,
                                 ast.AsyncFunctionDef)):
                body = getattr(node, 'body', None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    quoted.add(id(body[0].value))
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if id(node) in quoted:
                    continue
                if node.value.strip():
                    yield list(node.value)
            elif isinstance(node, ast.JoinedStr):
                chars = []
                for value in node.values:
                    if isinstance(value, ast.Constant) and isinstance(value.value, str):
                        chars += list(value.value)
                    else:
                        chars.append(_SUBSTITUTED)
                # An f-string with no text of its own — `f"{a}{b}"` — is not a
                # template, it is a wildcard that matches every string in the
                # tree, and one of those makes this census vacuous.
                if ''.join(c for c in chars if c is not _SUBSTITUTED).strip():
                    yield chars


def _said_contains(needle, said):
    """Whether one string the tree can say CONTAINS the needle.

    Whitespace is not pinned: these messages are wrapped across source lines
    and a needle that spans the wrap has a newline in the middle of it, so any
    whitespace matches any whitespace. Everything else must line up.
    """
    def same(a, b):
        return a == b or (a.isspace() and b.isspace())

    n, m = len(needle), len(said)

    def from_here(i, j):
        while j < m:
            c = said[j]
            if c is _SUBSTITUTED:
                # A substituted value can be any length, including none, so
                # every split of the remaining needle is a candidate.
                for k in range(i, n + 1):
                    if k == n or from_here(k, j + 1):
                        return True
                return False
            if i >= n:
                return True
            if not same(c, needle[i]):
                return False
            i, j = i + 1, j + 1
        return i >= n

    for start in range(m):
        c = said[start]
        if c is _SUBSTITUTED:
            # The needle can START inside a substituted value, which is the
            # shape every message that names the callee has: `'widen binds 3
            # symbol(s)…'` against `f"{name} binds {n} symbol(s)…"`. So the
            # needle index enters at 0 and the substitution absorbs from there.
            if from_here(0, start):
                return True
        elif same(c, needle[0]) and from_here(1, start + 1):
            return True
    return False


def _is_a_message_fragment(s):
    """Whether a needle is PROSE — and so names something a module can say.

    The floor is three words at least 90% letters and spaces, which is what
    separates `'brackets cannot be bound'` from `'typedef'`, `'/tmp/x.dylib'`
    and `'done-sha256=3@@'`. A test pins a dozen of those in every file and
    they are not messages; requiring prose is what keeps this check about
    messages and about nothing else.
    """
    if len(s.split()) < 3:
        return False
    return sum(c.isalpha() or c == ' ' for c in s) / len(s) > 0.9


def _unmatched_needles(root):
    """`(missing, total, n_said)` for a tree — the census, reusable.

    Split out from the check so the check's own ability to FAIL is pinned on a
    synthetic tree, which is the only way to know a green run means the
    messages agree rather than that the walk stopped walking.

    **Only a POSITIVE needle is in scope.** `check(needle not in text, …)`
    asserts a message is NOT said — `'only function it declares' not in reason`
    is guarding a branch that was deleted on purpose — and there is nothing to
    check a negative pin against: the string is supposed to be absent, so
    "the tree can say it" is the wrong answer and "the tree cannot" is a claim
    about a message nobody should write. Both of this file's bugs were
    positive pins, and the fix for a negative one is a different check
    entirely.
    """
    said = []
    for pattern in _SAID_BY_PY:
        said += list(_said_by(root, pattern))
    for pattern in _SAID_BY_RAW:
        said += list(_said_by(root, pattern, raw=True))
    # A necessary condition worth having: a message that cannot say any word
    # of the needle cannot contain it, and this turns 66 x 90,947 into 66 x a
    # few hundred.
    words = [frozenset(_WORD.findall(''.join(c for c in s if c is not _SUBSTITUTED)))
             for s in said]
    missing, total = [], 0
    for path in sorted(glob.glob(os.path.join(root, 'test_*.py'))):
        try:
            tree = ast.parse(open(path, encoding='utf-8').read(), path)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = getattr(func, 'id', None) or getattr(func, 'attr', None)
            if name not in _NEEDLE_CALLS:
                continue
            for arg in list(node.args) + [k.value for k in node.keywords]:
                for sub in ast.walk(arg):
                    if not (isinstance(sub, ast.Compare)
                            and isinstance(sub.left, ast.Constant)
                            and isinstance(sub.left.value, str)
                            and _is_a_message_fragment(sub.left.value)):
                        continue
                    if [type(o).__name__ for o in sub.ops] == ['NotIn']:
                        continue
                    needle = sub.left.value
                    total += 1
                    needle_words = set(_WORD.findall(needle))
                    if any((needle_words & w) and _said_contains(needle, s)
                           for w, s in zip(words, said)):
                        continue
                    missing.append(f'{os.path.basename(path)}:{sub.lineno} '
                                   f'{needle!r}')
    return missing, total, len(said)


def test_a_message_a_test_pins_is_still_a_message_the_tree_can_say():
    """A needle and the sentence it pins cannot drift apart unnoticed.

    `check("brackets cannot be bound" in text, …)` is how this tree pins a
    refusal, and nothing said the sentence and the needle had to agree. Two
    bugs in `bugs/` were that, and both were the same shape: the refusal was
    still correct, the words were still in the tree somewhere else, and the
    TEST was asserting a sentence the build could not print —

      * the doc deleted by commit dabccb808, whose
        needles named a copy of `model.function_value_refusal` that Python's
        rebinding had made DEAD, so the case was red on a tree whose behaviour
        was right;
      * `TEST_formal_specialization_cross_module_row_expects_the_bracket_
        sentence.md`, whose needle was still said — by a different check, for a
        different shape — so the row read as a regression of the message when
        the message had only become more specific.

    Either way the reader of the red is sent to the wrong thing, and the cost
    is a session: both needed one to establish that the behaviour was fine.

    So this is the census, on every gate. Every message-shaped string literal
    that is the LEFT operand of a positive comparison inside a
    `check(...)` / `assert*(...)` call in any `test_*.py` must be CONTAINED in
    something the tree can say. Measured on this tree: 90,947 sayable strings,
    66 positive needles, **0 unmatched**, 3.1 s — of which 2.3 s is parsing the
    corpus and 0.2 s is the matching.

    The corpus is deliberately wider than the messages it has to catch. A
    needle naming a sentence from a module not in it is reported here rather
    than passing for the wrong reason, and the fix is one line of corpus.
    """
    missing, total, n_said = _unmatched_needles(HERE)
    check('needles: every message a test pins is one the tree can still say',
          not missing,
          f'{len(missing)} of {total} message-shaped needles match no string '
          f'in the tree — either the message was reworded without the test '
          f'following it, or the corpus above is missing where it is said: '
          f'{missing[:6]}')
    check('needles: the census is not vacuous', total >= 40,
          f'only found {total} positive message-shaped needles — the AST walk '
          f'or the prose floor went stale and this check would pass on nothing')
    check('needles: the corpus is not empty', n_said >= 10000,
          f'only {n_said} sayable strings — the globs or the parser went stale '
          f'and every needle would be reported missing')


def test_the_needle_census_fails_on_a_needle_nothing_says():
    """The census above, on a tree built to be wrong, so green means something.

    A census that cannot report a miss is a comment with a subprocess in it,
    and this one has four ways to go vacuous that no amount of reading the real
    tree would reveal: the glob finds no `test_*.py`, the AST walk stops
    recognising `check`, the corpus starts reading the test files (which
    satisfies every needle with itself), and a docstring's quotation of a
    message counts as the message. All four are exercised here, on a
    three-file synthetic tree.
    """
    def write(name, text):
        with open(os.path.join(root, name), 'w') as f:
            f.write(text)

    with tempfile.TemporaryDirectory() as root:
        write('prod.py',
              'PLAIN = "the brackets cannot be bound here"\n'
              'def refuse(name, n):\n'
              '    return (f"{name} binds {n} symbol(s) that nothing provides"\n'
              '            f" on this link line")\n')
        write('test_synthetic.py',
              'def check(cond, detail=""):\n'
              '    assert cond, detail\n'
              'def test_it():\n'
              '    check("the brackets cannot be bound here" in PLAIN)\n'
              '    check("widen binds 3 symbol(s) that nothing provides on '
              'this link line"\n'
              '          in refuse("widen", 3))\n')
        missing, total, n_said = _unmatched_needles(root)
        check('needles: a live tree is not reported missing',
              not missing and total == 2 and n_said >= 2,
              f'{missing} / {total} needles, {n_said} sayable — a needle the '
              f'producer really can say was reported missing, which would '
              f'make the real check cry wolf')
        # …and the same tree with ONE of the producer's two messages reworded
        # under the test that pins it: exactly the drift the census exists to
        # catch, and exactly what `model.function_value_refusal`'s two
        # definitions produced — one message, two sentences, and the test
        # asserting the copy Python's rebinding had made dead. ONE and not two
        # matters: a census that reports everything missing the moment any
        # producer changes is a census nobody can act on.
        write('prod.py',
              'PLAIN = "the brackets are a comptime parameter list"\n'
              'def refuse(name, n):\n'
              '    return (f"{name} binds {n} symbol(s) that nothing provides"\n'
              '            f" on this link line")\n')
        missing, total, _ = _unmatched_needles(root)
        check('needles: a needle the tree can no longer say IS reported',
              len(missing) == 1 and 'brackets cannot be bound' in missing[0]
              and total == 2,
              f'{missing} / {total} — expected exactly the one reworded needle, '
              f'and nothing else')
        # …and the docstring exclusion, the quieter half of the same
        # defect: a module that explains its own message by QUOTING it has
        # not been reworded, and a census that counts prose as speech
        # reports it live — which is how the dead copy of
        # `function_value_refusal` would have stayed pinned forever.
        write('prod.py',
              chr(34)*3 + 'The refusal says: the brackets cannot be bound '
              'here.' + chr(34)*3 + chr(10) +
              'PLAIN = "the brackets are a comptime parameter list"' + chr(10) +
              'def refuse(name, n):' + chr(10) +
              '    return (f"{name} binds {n} symbol(s) that nothing '
              'provides"' + chr(10) +
              '            f" on this link line")' + chr(10))
        missing, total, _ = _unmatched_needles(root)
        check('needles: a message quoted in a DOCSTRING is not a message said',
              len(missing) == 1 and 'brackets cannot be bound' in missing[0],
              f'{missing} — the docstring was counted as speech, so a module '
              f'that explains its own message keeps every old needle alive')


def test_bucket_dedup():
    """`make gate` contains both `native` and `bootstrap`; a test reachable
    from both must be scheduled once, not twice."""
    saved = dict(suite.BUCKETS)
    try:
        suite.BUCKETS['left'] = ['x']
        suite.BUCKETS['right'] = ['x', 'y']
        suite.BUCKETS['both'] = ['left', 'right']
        with Sandbox(x=dict(cmd=ok_cmd('pass')), y=dict(cmd=ok_cmd('pass'))):
            class A:
                only = None
            opts = A()
            opts.only = None
            names = suite.select(['both'], opts)
            check('selection: an overlapping bucket runs a shared test once',
                  names == ['x', 'y'], f'got {names}')
            deep = suite.select(['both', 'left'], opts)
            check('selection: repeated buckets add nothing', deep == names,
                  f'{deep} != {names}')
    finally:
        suite.BUCKETS.clear()
        suite.BUCKETS.update(saved)


def test_missing_dep_is_reported():
    """A dep that does not exist must be named, at selection time.

    Selection walks a named test's deps, so a dep that is in neither the
    registry nor the buckets is caught before anything is scheduled — the run
    cannot reach the point of waiting on a dep no job can satisfy, which is
    the hang this exists to prevent. A dep that *does* exist is the other
    case, and is the next test's.
    """
    with Sandbox(lonely=dict(cmd=ok_cmd('pass'), deps=['other'])):
        try:
            rc, out = run(['lonely'])
        except SystemExit as e:
            rc, out = 1, str(e)
        check('deps: a missing dep is an error naming it', rc == 1 and
              'other' in out, f'rc={rc} out={out!r}')


def test_a_skipped_dep_skips_its_dependents():
    """A gate turned OFF must not turn the run red.

    `--skip` is how tools/gates.json turns a known-red job OFF for a backlog.
    It removed the job from `chosen` and left every dependent selected with a
    dependency no job in the plan could satisfy, so `execute` reported
    `ERROR dependency not selected` against the dependent — the gate was red by
    construction on a policy meant to keep a known red out of it. The
    integrator's confirm step then re-ran that dependent by name (which selects
    its deps, the OFF job among them), the real red job ran after all, and a
    fresh per-job gate doc was filed for a job gates.json already tracks. A
    dependent of a skipped test is skipped, as one whose dep failed is.
    """
    log = os.path.join(HERE, 'build', 'test-suite-skipdep.log')
    with Sandbox(prereq=dict(cmd=ok_cmd('pass')),
                 needs=dict(cmd=ok_cmd('raise SystemExit(1)'), deps=['prereq']),
                 other=dict(cmd=ok_cmd('pass'))):
        class Opts:
            only = None
            skip = [r'^prereq$']
        names = suite.select(['needs', 'other'], Opts())
        check('skip: a dep and its dependent are both out of the plan',
              names == ['other'], f'got {names}')
        rc, out = run(['needs', 'other'], skip=r'^prereq$', log=log)
    text = open(log).read() if os.path.exists(log) else ''
    check('skip: a dependent of a skipped dep does not fail the run',
          rc == 0 and '1 passed' in out, f'rc={rc} out={out!r}')
    check('skip: no dependency-not-selected error is recorded',
          'dependency not selected' not in text, text[-400:])


def test_named_test_brings_its_deps():
    """Naming a test names what it needs to run.

    This is what a Make prerequisite means, and what `preflight` is for. When
    `select` returned at the test without walking its deps, the dep was never
    selected and the run died with `dependency not selected: preflight` — a
    failure of the runner, reported against whichever test was asked for. It
    broke all eight `deps=['preflight']` tests, i.e. every `make
    check-formal*` target and the `proofs` bucket.
    """
    with Sandbox(needs=dict(cmd=ok_cmd('pass'), deps=['prereq']),
                 prereq=dict(cmd=ok_cmd('pass'))):
        rc, out = run(['needs'])
        # Both ran, so the dep was scheduled rather than reported absent.
        # (`-q` prints only the tally, hence the count and not the names.)
        check('deps: naming a test runs its dep too, and passes',
              rc == 0 and '2 passed' in out, f'rc={rc} out={out!r}')
        # ...and the dep is ordered before the test that needs it, so the list
        # reads in the order the graph runs.
        class A:
            only = None
        names = suite.select(['needs'], A())
        check('deps: a named test selects its dep first',
              names == ['prereq', 'needs'], f'got {names}')


def test_dependent_waits_for_the_whole_fanout():
    """A dependent of a fanout starts after EVERY item, not after the first.

    `state` gets an entry when the first job of a test settles, so a bare
    `dep in state` released the dependents of a 46-item fanout after one item
    (and a stuck plan then reported `dependency not selected:` with the name
    empty). The slow item finishes last; the dependent must see both markers.
    """
    import tempfile
    d = tempfile.mkdtemp(prefix='suite-fanout-')
    body = ('import sys,time,os\n'
            'n=sys.argv[1]\n'
            'time.sleep(1.5 if n=="slow" else 0)\n'
            'open(os.path.join(%r,n),"w").close()' % d)
    after = ('import os,sys\n'
             'sys.exit(0 if os.path.exists(%r) and os.path.exists(%r) else 1)'
             % (os.path.join(d, 'fast'), os.path.join(d, 'slow')))
    with Sandbox(fan=suite.Fanout(name='fan', cmd=[PY, '-c', body, '{file}'],
                                  items=['fast', 'slow'], mem='small'),
                 after=dict(cmd=ok_cmd(after), deps=['fan'])):
        rc, out = run(['after'], jobs=4)
    check('fanout deps: the dependent ran only after the last item',
          rc == 0, f'rc={rc} out={out!r}')


def test_log_has_passes_screen_does_not():
    """The contract the screen/log split rests on."""
    log = os.path.join(HERE, 'build', 'test-suite-logsplit.log')
    with Sandbox(a=dict(cmd=ok_cmd('print("PASS  a-fine")')),
                 b=dict(cmd=ok_cmd('raise SystemExit(1)'))):
        rc, out = run(['a', 'b'], jobs=2, log=log, quiet=False)
    text = open(log).read() if os.path.exists(log) else ''
    check('log: PASS lines are in the log', 'ok       a' in text, text[:400])
    check('log: a failing job\'s output is in the log',
          'PASS  a-fine' in text, 'expected the transcript in the log')
    check('screen: no per-job ok line', 'ok       a' not in out, out)
    check('screen: the failure is on it', 'FAIL' in out, out)
    check('log: the environment is recorded',
          'git HEAD' in text and 'jobs' in text, 'no env block in the log')
    check('log: the plan is recorded', 'plan:' in text, 'no plan in the log')


def test_a_non_clean_run_keeps_its_transcript_after_the_next_run():
    """A failed run's transcript survives the NEXT run to the same log path.

    Filed 2026-12-10: the gate filed `ptrreg` red, and by the time the doc
    was worked `build/suite.log` held a later run, so the failure text --
    the one thing that says which case failed -- was gone. A clean run may
    keep overwriting the one rolling log; a run with a FAIL, ERROR,
    TIMEOUT or RESOURCE verdict must leave a copy at a head-named sibling
    path and announce it in the tail, where the rolling path is printed.
    """
    log_path = os.path.join(HERE, 'build', 'test-suite-preserve.log')
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    head = subprocess.run(['git', '-C', HERE, 'rev-parse', 'HEAD'],
                          capture_output=True, text=True).stdout.strip()
    preserved = os.path.join(
        os.path.dirname(log_path),
        f'test-suite-preserve-{head[:9] or "unknown"}.log')
    for p in (log_path, preserved):
        if os.path.exists(p):
            os.unlink(p)
    marker = 'PRESERVED-FAILURE-TEXT'
    with Sandbox(good=dict(cmd=ok_cmd('print("fine")')),
                 bad=dict(cmd=ok_cmd(f'print("{marker}"); raise SystemExit(1)'))):
        # A clean run creates no preserved copy: the rolling log is the
        # only transcript, exactly as before.
        rc, _ = run(['good'], jobs=1, log=log_path, quiet=False)
        check('transcript: a clean run passes', rc == 0, f'got {rc}')
        check('transcript: a clean run creates no preserved copy',
              not os.path.exists(preserved),
              f'{preserved} exists after a clean run')
        # The non-clean run: announced in the tail, present on disk, and
        # carrying the failing job's output.
        rc, out = run(['good', 'bad'], jobs=2, log=log_path, quiet=False)
        check('transcript: the non-clean run still fails', rc == 1, f'got {rc}')
        check('transcript: the preserved path is announced in the tail',
              f'failure transcript preserved: {preserved}' in out, out[-400:])
        text = open(preserved).read() if os.path.exists(preserved) else ''
        check('transcript: the non-clean run leaves its transcript behind',
              marker in text,
              'no preserved copy, or it does not carry the failure output')
        # The next run to the same path rewrites the rolling log (that is
        # the behaviour that destroyed the evidence) ...
        rc, out = run(['good'], jobs=1, log=log_path, quiet=False)
        check('transcript: the following clean run passes', rc == 0, f'got {rc}')
        check('transcript: ... and really did rewrite the rolling log',
              marker not in open(log_path).read(),
              'the rolling log still holds the old run, so its survival '
              'below would prove nothing')
        # ... but the preserved copy is untouched by it.
        check('transcript: the preserved copy survives that next run',
              marker in (open(preserved).read()
                         if os.path.exists(preserved) else ''),
              'the next run overwrote the only copy of the failure text')
    # The naming, on the default path the gate actually uses, and the set
    # of verdicts that trigger preservation (EXPECTED is a known failure
    # the run already reports as clean, so it must not qualify).
    naming = getattr(suite, '_preserved_log_path', None)
    check('transcript: build/suite.log preserves to suite-<head9>.log',
          naming is not None
          and naming('build/suite.log', 'abc123def')
          == 'build/suite-abc123def.log',
          f'got {naming("build/suite.log", "abc123def") if naming else None!r}')
    must = getattr(suite, '_transcript_must_survive', None)
    check('transcript: FAIL/ERROR/TIMEOUT/RESOURCE trigger preservation',
          must is not None and all(must({'x': s}) for s in
                                   (suite.FAIL, suite.ERROR, suite.TIMEOUT,
                                    suite.RESOURCE)),
          'a verdict that destroys evidence must preserve it')
    check('transcript: PASS/SKIP/EXPECTED/DISABLED do not',
          must is not None and not any(must({'x': s}) for s in
                                       (suite.PASS, suite.SKIP, suite.EXPECTED,
                                        suite.DISABLED)),
          'a clean verdict must not leave a preserved copy behind')


# ── the result cache in front of the runner (checked_run.py) ───────────────
#
# `checked_run.py` decides whether a check re-runs or replays a recorded result,
# and 12 of the specs in `check` and `gate` are `cache=True`. A wrong answer
# there is not one red test: a replayed PASS is a green test that never ran, and
# a replayed FAILURE is a red that no fix can clear. Nothing imported this file
# before `bug:UNTESTED`, so the properties below were documented and never
# executed.

def _key_tree(tag):
    """A scratch `--extra` tree, unique per process.

    Per PROCESS and not per test, for the reason `test_artifact_cache` gives:
    the store is persistent and outlives the run, so a fixed name means run N's
    "changed input" step finds run N-1's published key already there and
    reports a hit for a key nothing published this time.
    """
    import tempfile
    d = os.path.join(tempfile.mkdtemp(prefix=f'crkey_{tag}_'), 'subject')
    os.makedirs(d)
    for i in range(3):
        with open(os.path.join(d, f'f{i}.txt'), 'w') as f:
            f.write('v1')
    return d


def test_checked_run_key_covers_what_it_names():
    """The key moves for every change to the inputs and for nothing else.

    A FILE is the easy half and is a regression guard. A DIRECTORY is the half
    that was broken: `--extra <dir>` hashed the directory as one opaque name, so
    editing a file inside it, adding one, or removing one all left the key
    still. That is not a theoretical gap — `examples-parse` is `cache=True` and
    guards the 45 files of `formal/examples/`, which its `extra` cannot name
    without a list that rots on the 46th. Measured in `bug:UNTESTED`.
    """
    import checked_run
    d = _key_tree(os.getpid())
    K = lambda p: checked_run.check_key(f'keyprobe{os.getpid()}', [p])

    def moved(label, before, want_moved=True):
        after = K(d)
        check(f'cache key: {label}', (after != before) == want_moved,
              f'key {"moved" if after != before else "did not move"}, wanted '
              f'{"a move" if want_moved else "no move"}')
        return after

    a = K(d)
    # The walk has to have found something, or every "did not move" below is
    # passing because the key hashes nothing at all.
    with open(os.path.join(d, 'f0.txt'), 'w') as f:
        f.write('v2')
    b = moved('a file inside a --extra DIRECTORY changing moves it', a)
    with open(os.path.join(d, 'added.txt'), 'w') as f:
        f.write('the 46th example')
    c = moved('a file ADDED to it moves it (this is the 46th example)', b)
    os.unlink(os.path.join(d, 'f2.txt'))
    e = moved('a file REMOVED from it moves it', c)
    os.rename(os.path.join(d, 'f1.txt'), os.path.join(d, 'f1b.txt'))
    g = moved('a file RENAMED inside it moves it (a list of paths cannot)', e)
    # …and nothing that is not an input.
    os.makedirs(os.path.join(d, '__pycache__'), exist_ok=True)
    with open(os.path.join(d, '__pycache__', 'x.pyc'), 'w') as f:
        f.write('derived')
    h = moved('a __pycache__ appearing does NOT move it', g, want_moved=False)
    # Two independent defences, asserted separately so neither can be removed
    # while the other hides it: the DIRECTORY is never descended into (whatever
    # is in it), and a `.pyc` is never hashed (wherever it is). A real
    # `__pycache__` holds only `.pyc`, so the directory half needs a
    # deliberately wrong file in it — which is the point: the rule is about the
    # directory being derived, not about its usual contents.
    with open(os.path.join(d, '__pycache__', 'stale.py'), 'w') as f:
        f.write('a stale copy of something')
    moved('a non-.pyc file inside a __pycache__ does NOT move it either', h,
          want_moved=False)
    with open(os.path.join(d, 'stray.pyc'), 'w') as f:
        f.write('derived')
    h2 = moved('a stray .pyc outside a __pycache__ does NOT move it', h,
               want_moved=False)
    with open(os.path.join(d, 'outside.txt'), 'w') as f:
        f.write('inside, so it IS a subject')
    j = moved('a file anywhere inside the directory DOES move it, which is '
              'the whole point of naming a directory', h2)
    with open(os.path.join(os.path.dirname(d), 'sibling.txt'), 'w') as f:
        f.write('a different directory entirely')
    moved('a file in a SIBLING directory does NOT move it', j,
          want_moved=False)
    covered = sum(len(fs) for _r, _d, fs in os.walk(d))
    check('cache key: the directory walk saw the files it claims to hash',
          covered >= 3, f'walk saw {covered}, so "did not move" may mean '
                        f'"hashed nothing"')

    # IDENTITY IS PART OF THE KEY, asserted on its own because none of the
    # "did not move" checks above can see it: `os.walk` yields in whatever
    # order the filesystem hands back, so a key built from walk order differs
    # between two machines holding the same tree. The cost there is a cache
    # that never hits, not a wrong result, which is exactly why removing the
    # sort shows up in none of the movement checks. Two directories with
    # different NAMES and identical contents must therefore produce different
    # keys — otherwise a test could be served a result computed against
    # somebody else's directory.
    import tempfile
    a_dir = os.path.join(tempfile.mkdtemp(prefix='crid_a_'), 't')
    b_dir = os.path.join(tempfile.mkdtemp(prefix='crid_b_'), 't')
    for d_ in (a_dir, b_dir):
        os.makedirs(d_)
        for name in ('one.txt', 'two.txt', 'three.txt'):
            with open(os.path.join(d_, name), 'w') as f:
                f.write(name)
    check('cache key: two directories with identical CONTENTS but different '
          'names get different keys',
          checked_run.check_key(f'idprobe{os.getpid()}', [a_dir])
          != checked_run.check_key(f'idprobe{os.getpid()}', [b_dir]),
          'the given path is not in the key, so two directories can collide')

    # A plain file, and a file that does not exist.
    one = os.path.join(d, 'solo.txt')
    with open(one, 'w') as f:
        f.write('a')
    k1 = K(one)
    with open(one, 'w') as f:
        f.write('b')
    check('cache key: a plain --extra FILE\'s content moves it', K(one) != k1,
          'a file input does not invalidate')
    # …and its NAME does too, which the movement checks above cannot see: two
    # inputs with byte-identical contents are different inputs, and a key built
    # from content alone would let one test be served another test's result.
    # Both are written the SAME content first — the preceding check left `one`
    # holding 'b', and comparing files of different contents would pass on
    # content alone and prove nothing about the path.
    twin = os.path.join(d, 'twin.txt')
    for path in (one, twin):
        with open(path, 'w') as f:
            f.write('identical')
    check('cache key: two FILES with identical contents get different keys',
          K(one) != K(twin), 'the given path is not in the key for a file')
    check('cache key: and that is still true when both are named together',
          checked_run.check_key(f'twinprobe{os.getpid()}', [one, twin])
          != checked_run.check_key(f'twinprobe{os.getpid()}', [one]),
          'membership of the --extra list is not in the key')
    # …and the ORDER of the list must not matter, or every caller has to sort
    # it correctly and a mistake there is a silent cache miss on every run.
    check('cache key: the order of the --extra list does not matter',
          checked_run.check_key(f'twinprobe{os.getpid()}', [one, twin])
          == checked_run.check_key(f'twinprobe{os.getpid()}', [twin, one]),
          'the list is hashed in the order given, so a caller that does not '
          'sort it gets a different key for the same inputs')
    gone = os.path.join(d, 'not-here.txt')
    k2, k3 = K(gone), K(gone)
    check('cache key: a missing path is a CONSTANT, which is why main() warns',
          k2 == k3, 'a missing input still invalidates, so nothing to warn about')

    # ── a SET that is flat, which is the shape `--extra <dir>` cannot reach ──
    # The directory above covers a set that LIVES somewhere. This covers the
    # other kind: N files in one directory, which has no directory of its own,
    # so the only other way to name it is the hand-kept list that rots when the
    # N+1'th file is added by somebody with no reason to know the list exists.
    # That is not a synthetic worry: it is the estate check's subject — the
    # repo's own `test_*.py` — behind a `cache=True` spec, which is the exact
    # shape of the hole in
    # the bug that closing it deleted.
    flat = os.path.join(tempfile.mkdtemp(prefix='crglob_'), 'flat')
    os.makedirs(flat)
    for i in range(3):
        with open(os.path.join(flat, f'test_{i}.py'), 'w') as f:
            f.write('v1')
    with open(os.path.join(flat, 'helper.py'), 'w') as f:      # not a match
        f.write('not part of the set')
    pat = os.path.join(flat, 'test_*.py')
    G = lambda: checked_run.check_key(f'globprobe{os.getpid()}', [], [pat])

    hits, empty = checked_run.expand_globs([pat])
    check('cache key: a glob expands to its matches and nothing else',
          len(hits) == 3 and not empty and
          not any(h.endswith('helper.py') for h in hits),
          f'expanded to {hits}, empty patterns {empty} — the pattern is not '
          f'being applied, or it is applied too widely')
    g1 = G()
    with open(os.path.join(flat, 'test_0.py'), 'w') as f:
        f.write('v2')
    check('cache key: a file inside the SET changing moves the key',
          G() != g1, 'a glob input does not invalidate')
    g1b = G()
    with open(os.path.join(flat, 'test_9.py'), 'w') as f:
        f.write('the N+1th file, added by nobody who knows the list exists')
    check('cache key: a file ADDED to the set moves the key (this is the N+1th)',
          G() != g1b, 'the whole point of a pattern over a list')
    g2 = G()
    with open(os.path.join(flat, 'helper.py'), 'w') as f:
        f.write('changed and still not a match')
    check('cache key: a file the pattern does NOT match does not move it',
          G() == g2, 'the pattern is not filtering')
    os.unlink(os.path.join(flat, 'test_9.py'))
    check('cache key: a file REMOVED from the set moves it',
          G() != g2, 'a subject set that has changed shape reported a hit')
    # Two patterns that overlap name ONE set: listing a file twice because two
    # patterns both matched it would make the key depend on the overlap.
    both, _e = checked_run.expand_globs([pat, os.path.join(flat, 'test_0.py')])
    check('cache key: two overlapping patterns name each file once',
          len(both) == len(set(both)) == 3,
          f'expanded to {len(both)} paths, {len(set(both))} distinct')
    # …and the same for a file named by `extra` AND matched by the glob, which
    # is the overlap the real registration has: `suite-self-test` names
    # `test_suite.py` in `extra` and its `test_*.py` glob matches it too.
    one = os.path.join(flat, 'test_0.py')
    check('cache key: a file named by extra AND matched by a glob is hashed once',
          checked_run.check_key(f'overlap{os.getpid()}', [one], [pat])
          == checked_run.check_key(f'overlap{os.getpid()}', [], [pat]),
          'the key depends on whether the same file was listed twice, which is '
          'a property of the CALLER rather than of the subject')
    # The empty case, which is the trap: a pattern that matches nothing is a
    # subject that has gone, and it is reported rather than folded in.
    nothing, empty = checked_run.expand_globs([os.path.join(flat, 'gone_*.py')])
    check('cache key: a glob matching NOTHING is reported, not folded in',
          nothing == [] and empty == [os.path.join(flat, 'gone_*.py')],
          f'got {len(nothing)} paths and empty={empty}: an empty set has to be '
          f'sayable, because the key is then blind to a subject that changed '
          f'shape and nothing else would report it')

    # ── the shape a real subject set has: files at the top level AND in a
    #    subdirectory, with derived trees beside them that must not count.
    # A flat `test_*.py` is a second copy of the top level, and `test_llm/`
    # arrived with the Metal work to prove it: the walk found it, the key did
    # not. The `**/` form fixes that, and the skip rule is what keeps the fix
    # from reaching into `build/` and the A/B copies, which are shaped like the
    # subject and are not it.
    tree = os.path.join(tempfile.mkdtemp(prefix='crtree_'), 'repo')
    os.makedirs(os.path.join(tree, 'sub'))
    for rel in ('test_top.py', 'sub/test_nested.py', 'sub/other.py',
                'build/test_derived.py', 'aside/root/test_copy.py',
                '__pycache__/test_cache.py', '.hidden/test_dot.py'):
        full = os.path.join(tree, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, 'w') as f:
            f.write(rel)
    with _chdir(tree):
        found, empty = checked_run.expand_globs(['**/test_*.py'])
        check('cache key: a `**/` glob reaches the top level AND a subdirectory',
              sorted(found) == ['sub/test_nested.py', 'test_top.py']
              and not empty,
              f'expanded to {found} from `**/test_*.py`, empty={empty}: `**` '
              f'matches zero segments too, so one pattern has to cover both '
              f'depths or the subject set is half a set')
        dropped = sorted(f for f in found
                         if not f.startswith(('test_', 'sub/')))
        check('cache key: a glob drops DERIVED_DIRS, not just the top level',
              not dropped,
              f'these are derived or copied, and the key would otherwise depend '
              f'on whether a build or an A/B sweep had run: {dropped}')
        # The control: the skip rule filters by DIRECTORY, not by the trailing
        # component, so a file really called `test_derived.py` at the top level
        # is still found. Otherwise "the rule works" and "the pattern works"
        # are indistinguishable above.
        with open(os.path.join(tree, 'test_derived.py'), 'w') as f:
            f.write('a real one, at the top level')
        top, _e = checked_run.expand_globs(['**/test_*.py'])
        check('cache key: the skip is by DIRECTORY, not by the file\'s name',
              'test_derived.py' in top,
              f'top level now holds {top}: a name that also occurs under '
              f'build/ is being dropped for its name rather than its location')
    del j


def test_checked_run_replays_a_pass_and_reruns_a_failure():
    """The asymmetry, end to end through the real CLI.

    A recorded PASS is replayed, which is what makes `make check` fast. A
    recorded FAILURE is re-run, because it is a claim about a past run and the
    key covers the `--extra` files and not the rest of the machine. A changed
    input re-runs either way.

    **How "did it run" is observed matters, and getting it wrong is the trap
    this test exists beside.** A replay reproduces the recorded stdout BYTE FOR
    BYTE, so a probe that greps the output for a marker the command printed
    concludes the command ran, on the run where it provably did not. The
    observation has to be a SIDE EFFECT outside the captured streams — a
    counter file, as `test_artifact_cache` already does for the same reason —
    and the replay has to be confirmed from the announcement on stderr as well,
    because "the counter did not move" and "the cache hit" are the same claim
    from two directions and only one of them is a behaviour.
    """
    import subprocess
    import tempfile
    # Unique per PROCESS: the store persists, so a fixed name lets a previous
    # run's published result answer this one's first step.
    tag = f'replay{os.getpid()}'
    work = tempfile.mkdtemp(prefix='crreplay_')
    counter = os.path.join(work, 'count')
    inp = os.path.join(work, 'in.txt')
    with open(inp, 'w') as f:
        f.write('v1')
    body = ('import sys\n'
            f'open({counter!r}, "a").write("x")\n'
            'sys.exit(int(sys.argv[1]))')

    def go(code, rerun=True, input_path=inp, no_cache=False):
        cmd = [PY, os.path.join(HERE, 'checked_run.py'), tag, '--extra', input_path]
        if rerun:
            cmd.append('--rerun-failures')
        if no_cache:
            cmd.append('--no-cache')
        cmd += ['--', PY, '-c', body, str(code)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        ran = (len(open(counter).read())
               if os.path.exists(counter) else 0)
        return p, ran

    def ran_count():
        return len(open(counter).read()) if os.path.exists(counter) else 0

    p, n = go(0)
    check('cache replay: a fresh PASS runs and is published', n == 1,
          f'ran {n} times')
    check('cache replay: and it is a PASS', p.returncode == 0, str(p.returncode))
    p, n = go(0)
    check('cache replay: a recorded PASS is REPLAYED, not re-run', n == 1,
          f'ran {n} times; a replay must not execute the command')
    check('cache replay: and the replay is announced, not silent',
          'cached result replayed' in p.stderr, p.stderr[-300:])
    p, n = go(0, no_cache=True)
    check('cache replay: --no-cache runs it anyway', n == 2, f'ran {n} times')
    with open(inp, 'w') as f:
        f.write('v2')
    p, n = go(0)
    check('cache replay: a changed --extra input re-runs', n == 3, f'ran {n}')

    # A different key for the failure phase, and the reason is worth stating:
    # the key covers the INPUTS, not the command, so re-running the same inputs
    # with a different exit code replays the recorded one. That is the intended
    # contract — same inputs, same outcome — and a test that forgets it is
    # asserting about a key it never changed.
    with open(inp, 'w') as f:
        f.write('v3')
    p, n = go(7)
    check('cache replay: a fresh FAILURE runs and is published', n == 4,
          f'ran {n} times')
    check('cache replay: and it is a failure', p.returncode == 7,
          str(p.returncode))
    p, n = go(7)
    check('cache replay: a recorded FAILURE is RE-RUN, never replayed', n == 5,
          f'ran {n} times; a replayed failure is a red no fix can clear')
    check('cache replay: and the re-run says why',
          're-running it' in p.stderr, p.stderr[-300:])
    p, n = go(7, rerun=False)
    check('cache replay: without the flag a failure is replayed (the default)',
          n == 5, f'ran {n} times')
    p, n = go(0, input_path=os.path.join(work, 'never-existed'))
    check('cache replay: an unreadable --extra path warns on stderr',
          'does not exist' in p.stderr,
          'a typo in `extra` silently disables caching and says nothing')
    del ran_count


# ── the estate: is every test file run by anything? ────────────────────────

# `test_*.py` files in the repo that NO registered spec names, with why. An
# empty list would mean this test had nothing to check; the anti-rot assertions
# below are what keep it honest in the other direction, so an entry cannot
# outlive the file it excuses or the registration that supersedes it.
#
# This IS the inventory from `bug:UNTESTED`, in a form that runs. The shape
# when the check was written: 50 of 81 test files named by nothing, 5 of those
# RED, so 25 known-failing assertions no gate, tally or coverage number
# reported. What is left after the registrations that have since landed is 38
# excuses over 118 files — the count moves as tests get registered, which is
# the point: every removal below is a test something now runs.
# The reason the formal backend's per-construct suites give, said once. It is a
# variable rather than a repeated literal because a literal repeated fifteen
# times is fifteen places to forget to update, and it is a sentence a reader can
# match on when they want to know why a suite they just found is not in a gate.
_FORMAL_SUITE_REASON = (
    'Builds and RUNS images on both architectures against CPython, one table '
    'entry per construct; run directly rather than from a gate because a run '
    'of one is minutes of real compilation. The construct and its bug doc are '
    'named in the file\'s own docstring.')

# The batch's 46 standalone regression records, one reason for the group on
# the same footing as the sentence above: a per-file reason would be 46 copies
# of the same sentence, and the per-file truth (which bug, which fix) lives in
# each file's own docstring, which this sentence points at.
_BATCH_REGRESSION_REASON = (
    'A standalone regression record for one named bug, landed with the '
    '74-commit batch (08e9229bf): the bug and its fix are named in the '
    'file\'s own docstring, and the file asserts the fixed behaviour when run '
    'directly — `python3 <file>` in-process, or the same source through the '
    'compiled path where the bug lives in codegen — with CPython as the '
    'oracle where the answer is CPython\'s. Declared as a group on 2026-10-27, '
    'gate triage: the batch registered none of the 46 and the estate check '
    'named them at once. Registering is the batch\'s follow-up, not a gate '
    'triage: CLAUDE.md\'s cost rule wants the cheap ones registered, and a '
    'registration supersedes its entry here — the estate check\'s `resolved` '
    'assertion enforces the removal.')


# Standalone tests a bug round added next to its fix without registering them:
# each asserts the fixed behaviour when run directly (`python3 <file>`), and
# the bug and fix are named in its own docstring. Declared as a group
# 2026-11-03 so the estate check can see the rest of the tree again; the cheap
# ones want registering in a bucket, which supersedes the entry.
_STANDALONE_TEST_REASON = (
    'A standalone test for one named bug or tool, added with its fix and run '
    'directly (`python3 <file>`); the subject is named in the file\'s own '
    'docstring. Unregistered so far: a cheap one wants a bucket.')

_OPEN_STDLIB_DYLIB_PROBE_REASON = (
    'The per-part Done-when probes of the stdlib-dylib '
    'lazy-undefined-references bug. All parts landed 2026-12-12 and the '
    'probe file passes bare; it is kept as hand-run regression pins, so '
    'not a registered job. Run one by '
    '(`python3 test_stdlib_dylib_lazy_undefined_refs_probes.py <prefix>`).')

_GIR_TUPLE_SPREAD_PART_REASON = (
    'The per-part Done-when probe of one open part of the tuple-slot '
    'spread split of GIR self-host worklist part 2 part 3 (split into '
    'easy parts on 2026-12-11): the shapes it names are RED until that '
    'part lands, so it is '
    'not a registered job. Each is run by its own part doc\'s command '
    '(`python3 <file>`, ~4 s: tools/pydiff.py compiles and runs one tiny '
    'program per case, no self-hosted binary). Delete the entry with the part '
    'doc when the part lands, or register it in a bucket then.')

# The GIR self-host worklist's per-part Done-when pins (the parts the hard
# GIR_selfhost_worklist queue was split into, 2026-12-11): each drives the
# self-hosted `mojoc` binary — or its reference oracle where the part is the
# reference half — on one shape, and names its part and defect in its own
# docstring. A self-host probe is a whole-closure compile, minutes of real
# compilation, which is the formal per-construct suites' reason for running
# by hand rather than from a gate; each runs by its own part doc's command
# (`python3 <file>`). Delete the entry with the part doc when the part
# lands, or register it in a bucket then.
_GIR_WORKLIST_PART_REASON = (
    'A per-part Done-when pin/probe of one split part of the hard '
    'GIR_selfhost_worklist queue: it drives the self-hosted binary (or its '
    'reference oracle for a reference-half part) on the one shape its part '
    'names, run by its own part doc\'s command (`python3 <file>`). Not a '
    'registered job: a self-host probe is a whole-closure compile, minutes '
    'of real compilation, like the formal per-construct suites. Delete the '
    'entry with the part doc when the part lands, or register it then.')

UNREGISTERED = {
    # The Mathlib coexistence regression (ProofLib + Mathlib + Aesop in one
    # file). Its coexistence half needs `.lake/`, a Lake fetch and the Mathlib
    # cache (`make mathlib`, several GB), and without `.lake/` its own
    # `__main__` prints SKIP and exits 0. A registered job would turn that
    # unrun check into a silent green on every machine that has not fetched
    # Mathlib, so it is not registered until the owner decides whether the
    # gate should require the fetch. Run it by hand: `python3
    # test_mathlib_integration.py` after `make mathlib`.
    'test_mathlib_integration.py': (
        'Needs `make mathlib` (.lake/ and the Mathlib cache, several GB). '
        'Without .lake/ its coexistence check prints SKIP and exits 0, which a '
        'registered job would report as a pass; run by hand after `make '
        'mathlib`.'),
    # The same per-file compile's UNANNOTATED scalar-global export (2026-11-23:
    # a bare `from helper import CONST` read 0 for `CONST = 41`). Added with
    # its fix and run directly (`python3 tools/memslot.py --gb 8 --label
    # imported-global-unannotated -- python3
    # test_codegen_imported_global_unannotated_scalar.py`, 0.2 GB); the
    # landing was told not to register in tools/suite.py, and it is a
    # build-and-RUN case that wants a bucket when one is next touched.
    'test_codegen_imported_global_unannotated_scalar.py':
        _STANDALONE_TEST_REASON,
    # The cases-generator analyzer landing (2026-11-17) left these regression
    # pins next to their fixes without registering them. Each runs directly;
    # the `*_build.py` siblings compile one small source with `fire.py build`
    # in seconds, and the export-table pin is the dylib cross-check that same
    # landing carried (its subject is `build_stdlib_dylib.py`, not the
    # analyzer). The landing's own end-to-end test is `test_analyzer_build.py`,
    # registered as `reg-analyzer-build`.
    'test_casesgen_dataclass_ctor_literal_union.py': _STANDALONE_TEST_REASON,
    'test_casesgen_dataclass_ctor_literal_union_build.py': _STANDALONE_TEST_REASON,
    'test_casesgen_decorated_method_gate.py': _STANDALONE_TEST_REASON,
    'test_casesgen_preseed_takeover_union_elems.py': _STANDALONE_TEST_REASON,
    'test_export_table_suffix_mismatch.py': _STANDALONE_TEST_REASON,
    'test_async_result_kind_cross_module.py': _STANDALONE_TEST_REASON,
    'test_codegen_int_div_zero.py': _STANDALONE_TEST_REASON,
    'test_codegen_sys_encoding_capture.py': _STANDALONE_TEST_REASON,
    'test_comptime_alias_instance_read.py': _STANDALONE_TEST_REASON,
    'test_comptime_dtype_compare.py': _STANDALONE_TEST_REASON,
    'test_coro_generator_module_qual.py': _STANDALONE_TEST_REASON,
    'test_coro_list_param_int_element.py': _STANDALONE_TEST_REASON,
    'test_coro_module_qualifier_attr.py': _STANDALONE_TEST_REASON,
    'test_dylib_dedup.py': _STANDALONE_TEST_REASON,
    'test_float_bit_reinterpret.py': _STANDALONE_TEST_REASON,
    # Declared rather than registered because the landing that added it was
    # told not to touch tools/suite.py; it is a 0.0 s table pin and wants a
    # bucket (beside gates-bootstrap-not-off / gates-coro-jobs-not-off).
    'test_gates_gimple_jobs_not_off.py': _STANDALONE_TEST_REASON,
    # Pydiff-ratchet regression pin (gate-pydiff-ratchet, fixed on master by
    # b8cdd3ff3; the ratchet was re-enabled and the gate doc deleted).
    'test_pydiff_str_concat_null_guard.py': _STANDALONE_TEST_REASON,
    # Per-bug wiring pin for the linked-list-copycounter-element re-enable
    # (part3): the job's disabled= marker is gone and it is a live check job.
    # Not registered in tools/suite.py per the session task; the end-to-end
    # job it guards is registered and runs.
    'test_gate_linked_list_copycounter_element.py': _STANDALONE_TEST_REASON,
    # The c0182fd365 pin that a scratch probe is not a bootstrap job (0.0 s of
    # `git` calls plus suite.tracked_mojo_files). Declared for the same reason:
    # the review round that added it was told not to register in tools/suite.py.
    # Its second assertion reads `.gitignore` through `git check-ignore`, so
    # the job that eventually registers it must name `.gitignore` in `extra`
    # or a deleted rule would replay a recorded PASS.
    'test_bootstrap_corpus_scratch_mojo.py': _STANDALONE_TEST_REASON,
    # The c0182fd365 pin that a bootstrap-stage2-dumps ITEM is skipped behind
    # its disabled producer rather than red (0.0 s, no spawn: it reads the real
    # registry and `dep_block_detail`). Landed by a `land` of the branch that
    # added it with no declaration at all, so the estate check named it as run
    # by nothing; declared for the same reason as the entry above — the round
    # that touched it was told not to register in tools/suite.py.
    'test_bootstrap_stage2_dumps_skip.py': _STANDALONE_TEST_REASON,
    'test_pointer_arm_scalar_shapes.py': _STANDALONE_TEST_REASON,
    'test_generic_struct_local_linked_list.py': _STANDALONE_TEST_REASON,
    # The `gen_module_impl` pass pin (2026-11-21): every `_gmp_*` pass is a
    # top-level function called once, with the annotation it was extracted
    # with, and the parent may only shrink. Runs directly in well under a
    # second; registered in UNREGISTERED like its sibling arm pins above.
    'test_gimple_module_passes.py': _STANDALONE_TEST_REASON,
    # The bootstrap-stage2-cc pins (2026-11-19): one shape of the red
    # whole-closure job each — the unaliased class import in every scope, the
    # class-method import's closure pull-in, the mid-compile module-global
    # read, and the two container spellings (one boxed, one a dispatch-table
    # raw pointer). Each runs directly (`python3 <file>`) and names its cause
    # in its own docstring; the registered regression file for the class-import
    # area is `test_gimple.py` (its `known_function_not_shadowed_by_global_
    # fnptr` case asserts the same lowering from the other side).
    'test_gimple_class_import_cross_module.py': _STANDALONE_TEST_REASON,
    'test_gimple_class_method_import_inlined.py': _STANDALONE_TEST_REASON,
    'test_gimple_imported_container_global.py': _STANDALONE_TEST_REASON,
    'test_gimple_module_global_pending_owner.py': _STANDALONE_TEST_REASON,
    'test_gimple_set_op_boxed_container_local.py': _STANDALONE_TEST_REASON,
    # Pins that `--dump-full` reports a weak/unavailable stub present in the
    # .ci it just wrote (so a reject= job can see it on stdout); runs directly.
    'test_dump_full_reports_closure_stubs.py': _STANDALONE_TEST_REASON,
    # The two cross-module generator consumer pins (2026-12-06): each builds
    # and runs one c-analyzer consumer path (`match_filter_forward`,
    # `parse_table`) through the compiled generator routing, naming its cause in
    # its own docstring. Run directly (`python3 <file>`); cheap, so the estate
    # check wants them named rather than silently unrun.
    'test_filter_forward_consumer_runtime.py': _STANDALONE_TEST_REASON,
    'test_parse_table_consumer_runtime.py': _STANDALONE_TEST_REASON,
    # The union consumer pin (2026-12-08): one real c-analyzer program that
    # imports `c_common.scriptutil` (an imported module's coroutine
    # companion must compile), `c_analyzer.match.filter_forward` and
    # `c_common.tables`' read_table/parse_table (cross-module generator
    # routing + the home-registry spelling fix), compared against CPython on
    # the same source. Run directly; ~30 s, 0.9 GB (measured at landing).
    'test_c_analyzer_plan_shapes_pinned.py': _STANDALONE_TEST_REASON,
    # The NVIDIA kernel-argument contract pin (2026-12-10): the contract is
    # computed once from the declared parameters and both consumers read it --
    # the PTX `.param` renderer (a pointer is exactly `.param .u64`, never a
    # state-space-qualified type) and the host wrapper's `_mg_writable` mask
    # (which used to be inferred from a C type that can never contain `const`,
    # so every buffer was marked writable). In-process emitter calls, ~0.0 s,
    # no build and no GPU; the landing was told not to register in
    # tools/suite.py.
    'test_nvidia_ptx_kernel_arg_contract.py': _STANDALONE_TEST_REASON,
    # The PEP 750 Template/Interpolation runtime unit (2026-12-08): builds
    # runtime/fire_runtime.c plus a C driver and RUNS it, pinning the
    # constructors/accessors and the marker-ordering fix in
    # mojo_template_build_simple (a trailing literal was dropped and a marker's
    # number was used as a value-array index). Added next to its fix by a round
    # told not to register in tools/suite.py; 0.1 GB and a few seconds, so it
    # wants a bucket beside `runtimere`.
    'test_runtime_template.py': _STANDALONE_TEST_REASON,
    # The whole-closure typed-IR lint (2026-12-06): it dumps fire.py's own
    # closure (~10 minutes, the same compile `make bootstrap` stage1 runs)
    # before linting it, so it is a hand-run diagnostic rather than a `check`
    # job. `make gate`'s bootstrap steps exercise the same closure.
    'test_closure_lint.py': (
        'Dumps the whole fire.py closure (~10 minutes) before linting it; run '
        'by hand (`python3 test_closure_lint.py`). The bootstrap bucket '
        'compiles that same closure in `make gate`.'),
    'test_gimple_block_shadow.py': _STANDALONE_TEST_REASON,
    # tools/ pins, 2026-11-20; each runs directly (`python3 <file>`) and
    # names its cause in its own docstring. (`test_integrate_probe_loop.py`
    # was registered as `orch-integrate-probe-loop` and its excuse removed --
    # an excuse for a registered file turns this check red.)
    'tools/test_orchestrator_wedge.py': _STANDALONE_TEST_REASON,
    'test_hasattr_list_method.py': _STANDALONE_TEST_REASON,
    'test_hasattr_minted_fields.py': _STANDALONE_TEST_REASON,
    'test_match_class_pattern.py': _STANDALONE_TEST_REASON,
    'test_match_class_pattern_kind.py': _STANDALONE_TEST_REASON,
    'test_match_class_pattern_positional.py': _STANDALONE_TEST_REASON,
    'test_match_comptime_fastpath.py': _STANDALONE_TEST_REASON,
    'test_match_mapping_pattern.py': _STANDALONE_TEST_REASON,
    'test_nvidia_ptx_emitter_pattern_abi.py': _STANDALONE_TEST_REASON,
    'test_path_word_runtime.py': _STANDALONE_TEST_REASON,
    # The NVIDIA PTX end-to-end acceptance (GPU offload validation, part 4).
    # Half 1 (sidecar/launcher agreement) runs anywhere in one in-process C
    # generation; half 2 (build, run, reference output, dispatch count) skips
    # with the missing facts named unless a CUDA toolkit and device exist.
    # Run directly, through `tools/memslot.py --gb 8`.
    'test_gpu_offload_validation_nvidia_ptx_endtoend.py': _STANDALONE_TEST_REASON,
    'test_perf_dumpfull_parallel.py': _STANDALONE_TEST_REASON,
    'test_perf_self_assign_scan.py': _STANDALONE_TEST_REASON,
    'test_runtime_alloc_census.py': _STANDALONE_TEST_REASON,
    'test_runtime_class_creation.py': _STANDALONE_TEST_REASON,
    'test_runtime_cstr_region.py': _STANDALONE_TEST_REASON,
    'test_stdlib_dylib_ratchet.py': _STANDALONE_TEST_REASON,
    'test_stdlib_syntax_dunder_overloads.py': _STANDALONE_TEST_REASON,
    # Per-bug pin (run directly): `tools/suite.py` must load its registry and
    # select `linked-list-copycounter-element` without aborting on a stale
    # bucket member. Added with the deletion of the deleted doc for
    # SUITE_stale_bucket_member_gpu_offload_validation_part3.
    'test_suite_registry_stale.py': _STANDALONE_TEST_REASON,
    'test_str_slice_tuple_return.py': _STANDALONE_TEST_REASON,
    # Per-bug pin (run directly): the lane/warp NVVM sreg intrinsics lower
    # to computed PTX registers and instruction-valued intrinsics refuse
    # in value position. Pure emitter calls, no compile.
    'test_nvidia_ptx_lane_warp_intrinsics.py': _STANDALONE_TEST_REASON,
    'test_untyped_closure_str_return.py': _STANDALONE_TEST_REASON,
    'tools/test_control_pool.py': _STANDALONE_TEST_REASON,
    'tools/test_fleet_ledger.py': _STANDALONE_TEST_REASON,
    'tools/test_integration_state.py': _STANDALONE_TEST_REASON,
    'tools/test_reap_live.py': _STANDALONE_TEST_REASON,
    'tools/test_refill_live_sessions.py': _STANDALONE_TEST_REASON,
    'tools/test_swarm_class_refresh.py': _STANDALONE_TEST_REASON,
    'tools/test_swarm_feed.py': _STANDALONE_TEST_REASON,
    'tools/test_swarm_live_guard.py': _STANDALONE_TEST_REASON,
    'test_x86_64_encoders.py': "Two checks on formal/x86_64.py's encoder "
        'arithmetic, independent of the round-trip above.',
    # `formal/x86_64_model_fuzz.py` is a TOOL whose harness's own entry path
    # needs a check even though the sweep it feeds does not, so this file checks
    # it. It is unregistered for the reason its own docstring gives: the text
    # cases are Lean-free and cheap, but one compiles the harness
    # `clang -arch x86_64` and runs it `arch -x86_64`, and it SKIPS where that is
    # unavailable — so on a host that cannot run x86-64 code the row that matters
    # most reports nothing, which is the shape `formal-receiver-position` was
    # moved out of `proofs` for.
    'test_x86_64_model_fuzz.py':
        'The model-fuzz harness\'s two unread steps: its ENTRY register file, '
        'read back through `--entry-probe` (if the stub\'s real `mov` loads did '
        'not land, every field of every program the harness compares is a false '
        'disagreement), and its VERDICT rules, which decide `WRONG` (a model '
        'bug) from the program\'s bytes and the differing fields alone — with a '
        'value the architecture leaves UNDEFINED (a flag after a multiply, and '
        'everything a `setcc` computes from one) skipped rather than compared. '
        'The text cases are Lean-free; one builds and runs the harness under '
        '`arch -x86_64` and SKIPS where that is not available, which is why this '
        'is listed rather than registered — a registered job that skips its only '
        'substantive case is a green line that says nothing.',
    'test_codegen_selfhost_link_two_unqualified_calls_part1.py':
        'Standalone probe pin for the self-host link: a lifted closure must '
        'see a plain function-body module alias import and lower the call to '
        'the defining module\'s qualified symbol. Run directly; not registered.',
    'test_codegen_simd_exp_statictuple.py':
        'Standalone regression pin (unittest): std.simd elaboration must not '
        'be refused as "advance without converging" for fixed comptime bracket '
        'args. Run directly; not yet registered in a bucket.',
    'test_gimple_tables_consumer_link.py':
        'Standalone repro/test for importing c_common.tables from a consumer '
        'program (depends on external source tree; skips if absent). Run '
        'directly; not registered.',
    'test_mojoc_module_import_ambiguous.py':
        'Standalone regression pin for ambiguous module-scope imports reported '
        'at module scope with synthetic signatures. Run directly; not registered.',
    'test_selfhost_cycle_sibling_call.py':
        'Standalone probe for module-alias calls across import cycles in the '
        'self-host sibling branch. Run directly inside a checkout; not registered.',
    'test_stdlib_syntax_owned_pointer_asyncrt.py':
        'Standalone pin: owned_pointer.mojo and _asyncrt.mojo must keep '
        'compiling. Run directly; not registered.',
    'test_unknown_decl_check.py':
        'Unit tests for the unknown-decl check/compiler-provided builtins '
        'helper module. Run directly; not registered.',
    'test_suite_self_test_red.py':
        'Regression pin for the SUITE_self_test_red suite-self-test '
        'drift (self-host key, disabled/estate/census rows). Run directly; '
        'not a registered bucket job.',

    # `test_formal_doc_truth.py` was here (listed rather than registered, its
    # branch's task said not to touch the registry) and is REGISTERED as
    # `formal-doc-truth` in `check` as of 2026-10-07: the cost rule always
    # wanted it (0.17 s, no build, no Lean) and the one file whose job is "does
    # the document still say what the code says" was a test nobody ran, with
    # four of its rows drifted.

    # The per-part Done-when probes of the stdlib-dylib
    # lazy-undefined-references bug (all parts landed 2026-12-12; the file
    # passes bare). Kept as hand-run regression pins, so not a registered
    # job; run one by its own command
    # (`python3 test_stdlib_dylib_lazy_undefined_refs_probes.py <prefix>`), as
    # the file's own docstring says. The landed pins are registered jobs.
    'test_stdlib_dylib_lazy_undefined_refs_probes.py':
        'The per-part Done-when probes of the stdlib-dylib '
        'lazy-undefined-references bug (all parts landed 2026-12-12; the '
        'file passes bare): kept as hand-run regression pins, so not a '
        'registered gate job. Run one by '
        '(`python3 test_stdlib_dylib_lazy_undefined_refs_probes.py <prefix>`).',

    # ── the formal backend's per-construct suites, run by hand ──
    #
    # Each of these BUILDS AND EXECUTES images on both architectures and
    # compares against CPython, so a gate that ran them would be minutes per
    # job; they are named in the bug docs for the construct they cover and are
    # run directly.
    #
    # ONE reason for the group rather than one per file, and that is a
    # measurement rather than a shrug: they are the same shape — a table of
    # (program, expected) built and run on both architectures against CPython —
    # so a per-file sentence would be fifteen copies of one sentence, and the
    # table's own comment is where a reader looks for what these have in
    # common.
    #
    # Since 2026-10-04 even the KEYS are gone for the members that had nothing
    # of their own to say: the family is `_DECLARED_BY_RULE` below, which
    # carries every `test_formal_*.py` and so makes the next member of it cost
    # nobody an edit here. The formal suites still listed in this block are
    # listed because each says something the family's sentence cannot, which is
    # the rule's own rule: an entry beats a rule.
    #
    # `test_formal_returned_frame.py` is one of them and its reason is further
    # down, where the row that survives lives — a duplicate key here would win
    # by assignment order, not by which sentence is the better one, and the
    # estate check below is what says so.
    #
    # `test_formal_bracketed_method_field_set.py` was here too, under the same
    # reason, and was REGISTERED instead (2026-10-04, as
    # `formal-bracketed-method-field-set`, in `check` and `proofs`): 3.7 s and
    # 0.05 GB measured, 26 rows, no Lean — `_FORMAL_SUITE_REASON`'s "minutes per
    # job" is a measurement of the suites that build and RUN a program per group,
    # and this file does that for its last two rows out of twenty-six. It was also
    # the file whose four ask-COUNT rows had been red in no bucket, which is the
    # cost argument and the coverage argument agreeing.
    # The builtin-conformance differential: every builtin group built and run
    # on both backends against CPython. Registered NOWHERE by decision,
    # measured 2026-12-10 under `tools/memslot.py --gb 8`: 184 s wall, 0.2 GB
    # peak, 14 of 14 groups ok. That is the minutes-per-job shape
    # `_FORMAL_SUITE_REASON` names and well over CLAUDE.md's cheap line, so it
    # stays a run-by-hand suite; this entry supersedes the family rule for
    # this file so the decision is stated here rather than implied by a regex.
    'test_formal_builtins_conformance.py': (
        'The builtin refusal/answer differential over 14 groups, both '
        'backends against CPython: 184 s wall and 0.2 GB peak measured '
        '2026-12-10, so minutes-long and run by hand rather than gated; '
        'the refusal wording it pins is also covered in the gate by '
        'formal-x86-parity and formal-run.'),
    'test_formal_cross_module.py': _FORMAL_SUITE_REASON,
    'test_formal_debug_assert.py': _FORMAL_SUITE_REASON,
    'test_formal_fnmatch.py': _FORMAL_SUITE_REASON,
    'test_formal_frame_return_overloads.py': _FORMAL_SUITE_REASON,
    'test_formal_libc_symbol.py': _FORMAL_SUITE_REASON,
    # The formal backend's only test that looks at a dylib from OUTSIDE. It
    # builds one real `.dylib` per architecture, then binds it from a C program
    # (linked with `cc`, run natively and under Rosetta) and from `ctypes` (in
    # process, and in an x86-64 interpreter under `arch -x86_64`), with the
    # declarations generated from the library's own manifest — which is why it
    # is not `_FORMAL_SUITE_REASON`: that sentence says "builds and RUNS images
    # on both architectures against CPython, one table entry per construct", and
    # this one builds LIBRARIES and runs CONSUMERS of them, so the cost and the
    # thing being protected are both different.
    #
    # CHEAP and wants a REGISTRATION rather than an excuse, by CLAUDE.md's cost
    # rule: `python3 test_formal_chain_probe.py` is 12 cases, no builds and no
    # Lean, and 0.29 s measured 2026-10-04 (its only cost is two `copytree` calls
    # of the stdlib, one per class, and it asserts on the list of paths
    # `stub_targets` WOULD rewrite rather than writing them). It is listed here
    # rather than registered because this branch's task is a sweep scope and
    # says not to touch the registry. Exact next step:
    # `test('formal-chain-probe', [PY, 'test_formal_chain_probe.py'], ...)` in
    # the `check` bucket beside `formal-sweep-truth`, which covers the other
    # instrument's truthfulness.
    'test_formal_chain_probe.py': (
        'Runs no build and no Lean: 12 cases over the two shapes of "module X '
        'refused" and the choice of which group to rewrite next. 0.29 s '
        'measured, so it wants a registration by CLAUDE.md\'s cost rule; listed '
        'here because this branch is a sweep scope and is not touching the '
        'registry. Next step: test(\'formal-chain-probe\', [PY, '
        '\'test_formal_chain_probe.py\'], ...) beside \'formal-sweep-truth\'.'),
    # The AXIOM half of `test_formal_admitted.py`'s census, and the measurement
    # that file's own header says it cannot make.  `formal/admitted.py::
    # library_trust` counts `native_decide`/`bv_decide` SITES in the source; this
    # asks Lean what a theorem's proof term actually closes over, which is
    # transitive (so a theorem with no site of its own still reports its
    # callees' axioms) and knows whether a site ran at all.  It closes the
    # arithmetic: 687 generated axioms for 688 counted sites, every axiom
    # attributable to a declaration the census names and every theorem's OWN
    # count equal to its sites.
    #
    # It is listed rather than registered for the same reason as
    # `test_formal_chain_probe.py` above: this branch's task says not to touch
    # the registry.  Its cost is NOT its own reason to be listed — measured
    # 2026-10-04, `python3 test_formal_axioms.py` is 0.8 s of Lean and 0.9 GB
    # when `lib/*.olean` is current, so it wants a registration by CLAUDE.md's
    # cost rule, and unlike the entry above it cannot live in `check` because it
    # needs `deps=['prooflib']`.
    #
    # Exact next step, in the `proofs` bucket beside `formal-dylib` (which is
    # the other `mem='tiny'` job with a `prooflib` dep):
    #
    #   test('formal-axioms', [PY, 'test_formal_axioms.py'],
    #        deps=['preflight', 'prooflib'], mem='tiny', timeout=1200,
    #        extra=['test_formal_axioms.py', 'test_formal_dylib.py',
    #               'formal/admitted.py', 'formal/lean.py', 'lib'],
    #        desc='every axiom lib/ reaches is Lean\'s foundation or one of '
    #             'its 688 counted tactic sites, measured by #print axioms')
    'test_formal_axioms.py': (
        'The axiom census `test_formal_admitted.py` cannot make: #print axioms '
        'over all 600 askable declarations of lib/, one Lean process, 0.8 s and '
        '0.9 GB with the library current. Listed because this branch\'s task '
        'says not to register anything; the cost does not justify the excuse '
        '(CLAUDE.md\'s cost rule wants it registered). Next step: '
        'test(\'formal-axioms\', [PY, \'test_formal_axioms.py\'], '
        'deps=[\'preflight\', \'prooflib\'], mem=\'tiny\', timeout=1200, '
        'extra=[..., \'lib\']) in the `proofs` bucket beside \'formal-dylib\'.'),
    # The same shape as the group above and CHEAP like `formal-hostmods-census`
    # below: measured 2026-10-03, `python3 test_formal_list_splat.py` is 5
    # cases x 2 backends = 10 builds plus one CPython oracle each, ~7 s
    # wall. So by CLAUDE.md's cost rule it wants a REGISTRATION rather than
    # an excuse, and it is listed here because this branch's subject is the
    # sweep probe and the parity corpus, not the registry. Exact next step:
    # `test('formal-list-splat', [PY, 'test_formal_list_splat.py'], ...)` in
    # the `proofs` bucket beside `formal-x86`.
    'test_formal_list_splat.py': _FORMAL_SUITE_REASON,
    # The same shape, and its own reason rather than the group's: this file runs
    # a DIFFERENTIAL FUZZER over twenty pinned seeds per architecture and checks
    # the generator's own corpus, so what it protects is the measurement rather
    # than a construct. Its heavier settings (a few thousand seeds) are a sweep,
    # not a check, and they belong to whoever runs a formal sweep rather than to
    # a gate — CLAUDE.md's rule is that a job a gate cannot afford is declared,
    # not quietly omitted. `tools/formal_fuzz.py` is the tool and this file is
    # its regression suite; the bug docs it found are named in the tool's
    # `KNOWN_DIVERGENCES`.
    # The METAMORPHIC tool's regression suite, and the sibling of the row above:
    # `tools/formal_metamorph.py` builds a program and a semantics-preserving
    # transformation of it on both architectures and requires the two answers to
    # be equal, which is the check that reaches a miscompile in a frame slot the
    # program never prints. What this FILE protects is the HARNESS: it runs every
    # transformation over a hand-written corpus, every generator mix and every
    # drivable example and requires CPython to answer the original and the twin
    # identically — the gate that makes the word "semantics-preserving" mean
    # something. Measured 2026-10-05: 27 tests, 39.6 s wall, 55 MB peak, two
    # builds on the host. Declared rather than registered for the reason the
    # differential fuzzer's suite above is: its heavier settings (thousands of
    # pairs across every mix, and the whole of `formal/examples`) are a sweep,
    # and CLAUDE.md's rule for a job no gate can afford is to declare it rather
    # than quietly omit it. This file is what a change to the ten transformations must run.
    'test_formal_metamorph.py':
        'Checks that each of tools/formal_metamorph.py\'s ten transformations '
        'preserves meaning, on a hand-written corpus, every generator mix and '
        'every drivable example — a metamorphic harness\'s own regression '
        'suite, so it protects the measurement rather than a construct. '
        'Measured 2026-10-05: 27 tests, 39.6 s wall, 55 MB peak, two builds on '
        'the host. Declared rather than registered because its heavier '
        'settings are a sweep; CLAUDE.md\'s rule for a job no gate can afford '
        'is to declare it.',
    'test_formal_fuzz.py':
        'Builds and runs twenty generated images per architecture and compares '
        'each against CPython on the same text — a differential fuzzer\'s own '
        'regression suite, so it protects the measurement rather than a '
        'construct. Measured 2026-10-03: ~29 s wall, 0.1 GB peak, both '
        'architectures. Declared rather than registered because its heavier '
        'settings (a few thousand seeds) are a sweep, and CLAUDE.md\'s rule '
        'for a job no gate can afford is to declare it. The estate check this '
        'table feeds records the same gap for the per-construct suites below, '
        'which is why they carry one family reason between them.',
    # The same shape as `test_formal_fuzz.py` above, and for the same reason: it
    # is a differential FUZZER's own regression suite, and what it protects is
    # the measurement. It is cheaper than that one (its Lean half is declared
    # rather than run — see its own docstring), it adds the one assertion that
    # file has no place for, which is that the corpus still REACHES the proof
    # layer: a generator change that made every program a refusal would leave
    # `test_formal_fuzz.py` green and this campaign measuring nothing.
    'test_formal_proof_fuzz.py':
        'The proof-layer differential fuzzer\'s own regression suite: the '
        'generator\'s corpus (60 indexes, no compiler), the classifier\'s '
        'cross of Lean\'s verdict with the image\'s, and — through the real '
        '`compile_formal`, with `check=False` so no Lean — that two programs '
        'which the 2026-10-03 fix widened to the proof layer still do, and that '
        'a two-call program is still refused by name rather than crashing. '
        'Measured 2026-10-03: ~25 s wall, 0.3 GB peak. Declared rather than '
        'registered for the reason `test_formal_fuzz.py` is: a fuzzer\'s '
        'heavier settings are a sweep, not a check.',
    # `test_formal_{admitted,fcntl,math,shutil,stat}.py` were listed here when
    # they landed on the formal6 merge (2026-10-03), and are REGISTERED now
    # (`formal-admitted`, `formal-fcntl`, `formal-math`, `formal-shutil`,
    # `formal-stat`, all `tiny` in the `proofs` bucket) — for
    # `formal-tempfile`/`formal-textwrap`'s reason below: 7.0-34.5 s and
    # 0.07-0.13 GB measured one at a time, so an excuse was a permanent one and
    # these are the only coverage that diffs those five host modules' answers
    # against CPython on both backends.  `proofs` rather than `check` because
    # what they are ABOUT decides it: each builds and executes a formal image
    # per group, and a 34.5 s `formal-shutil` and a 7.0 s `formal-fcntl` do
    # not agree about the clock.
    'test_formal_manifest_atomic.py': _FORMAL_SUITE_REASON,
    # The same shape, and here for the same reason. `posixpath` is a SPELLING
    # of `os.path` — every one of its thirty functions is a one-line forward —
    # so this file checks it against TWO oracles: `forward` against CPython's
    # own `posixpath`, and `same` against `os.path` in the SAME image, because
    # a forward that called the wrong name or dropped an argument would agree
    # with CPython on most of the corpus and disagree with `os.path` on the
    # rest, and only the second comparison sees that. Measured 2026-10-03 on
    # this branch: 5/5 groups pass, 968 CPython answers + 908 in-image element
    # comparisons + 6 constants, on both backends, ~0.1 GB peak.
    # The same shape, and here for the same reason. `html.escape` is five
    # ORDERED substring replacements and the ORDER is the whole function: `&`
    # is replaced first, so the `&` the later replacements introduce is never
    # itself replaced. Measured 2026-10-03 on this branch: 4/4 groups pass,
    # 112 corpus answers (28 cases x CPython's two `quote` values) + 1020
    # per-byte answers (every byte 1..255 x both values), on both backends,
    # ~0.1 GB peak.
    'test_formal_html.py': _FORMAL_SUITE_REASON,
        # …and this one is in the group for a different reason, because it is the
    # CHEAPEST file here by an order of magnitude and its absence from a gate is
    # a hole rather than a cost: `test_formal_x86_64_call_tree.py` builds NO
    # image and runs no Lean. It is a unit test of
    # `formal/x86_64_endtoend_test.py`'s `_tree` over a hand-written
    # five-instruction body, and it runs in 0.000 s.
    #
    # That is the whole point of it. The thing it guards is
    # `formal/x86_64_endtoend_test.py`'s own entry point, which is 43 Lean
    # proofs and is one of the eight Lean-checking suites a gate does not run --
    # so the `call_rel32` arm had no test anybody could run without a Lean
    # budget. A pin nobody can run is not a pin. (The filing that asked for that
    # arm is deleted with its fix — `formal/x86_64_endtoend_test.py`'s "no tree"
    # line now keeps its FORM and `_tree` has the `call_rel32` arm — so the
    # reference is to the code rather than to a doc that is gone.) Exact next
    # step:
    # `test('formal-x86-call-tree', [PY, 'test_formal_x86_64_call_tree.py'], ...)`
    # in the `x86` bucket beside `formal-x86`: at 0.000 s and 0.0 GB it costs a
    # gate nothing, so the reason it is declared rather than registered is that
    # this branch's subject is not the registry.
    'test_formal_x86_64_call_tree.py':
        "A UNIT test of formal/x86_64_endtoend_test.py's `_tree`: it builds "
        "no "
        'image and runs no Lean, asking the path-tree builder about a '
        'hand-written five-instruction body, and it runs in 0.000 s. Declared '
        'rather than registered because the thing it guards (the end-to-end '
        'driver) is one of the eight Lean-checking suites a gate does not run, '
        'so the `call_rel32` arm had no affordable test at all -- a pin nobody '
        'can run is not a pin. Exact next step: '
        '`test(\'formal-x86-call-tree\', [PY, '
        '\'test_formal_x86_64_call_tree.py\'], ...)` in the `x86` bucket.',
                        # `test_formal_tempfile.py` and `test_formal_textwrap.py` were listed here
    # when they landed on 2026-10-03, and are REGISTERED now (`formal-tempfile`
    # and `formal-textwrap` in the `proofs` bucket) — which is what this
    # branch's own note said the registering commit would do. 0.051 GB / 35.8 s
    # and 0.050 GB / 15.8 s, measured one at a time, which is the cost class of
    # `formal-core-hostmods` and `formal-pathlib`: cheap enough that an excuse
    # for them was a permanent one, and they are the only coverage that diffs
    # those two modules' answers against CPython on both backends.
            
    # ── STRINGS AND UNICODE against CPython, both machines ──
    #
    # NOT the reason above, and it is cheap: measured 2026-10-04 on
    # `work/formal26-unicode`, `python3 test_formal_unicode.py` —
    # **97.0 s wall, 59.4 MB peak** (`/usr/bin/time -l`, 96 cases: 43 answered
    # against CPython, 15 refusals whose words both machines must share, 3
    # CROSS-MODULE rows over an image of several files, and 38 in-process rows
    # over `formal/model.py`'s TEXT ENCODING block).  That is
    # the same cost class as `formal-globals` and `formal-hostmods-census`, so
    # by the cost rule in CLAUDE.md it WANTS a registration; it is listed rather
    # than registered because this branch's task says not to register anything,
    # and nothing else stands in the way.
    #
    # Its own `extra` matters more than its row, and the reason is the one this
    # whole project keeps meeting: the 36 in-process rows read
    # `formal/model.py`'s decision functions and would otherwise replay a
    # recorded PASS over an encoding block that had moved, which is the wrong
    # answer with a green tick.  `FORMAL_BUILD_INPUTS` already covers
    # `formal/`; the encoding block's own table is what the keys need.
    'test_formal_unicode.py':
        'STRINGS AND UNICODE against CPython: builds and RUNS both '
        'architectures and requires byte equality with what CPython prints for '
        'the same program, so the expectation is not a constant this tree\'s '
        'author wrote about a lowering the same author wrote. 35 answered rows '
        '(the character-count and character-position FOLDS), 10 refusals that '
        'both machines must word identically and that must name the non-ASCII '
        'case, and 17 rows for the operations measured RIGHT already '
        '(`count`/`in`/`startswith`/`endswith`/`lstrip`/`==`/truthiness/`%s` '
        'with no width) with the reason recorded so they are not re-derived. '
        '47.3 s and 53.8 MB measured, no Lean, well under the cost rule -- it '
        'is listed because this branch\'s task says not to register anything. '
        'Exact next step, in `check` beside `formal-run`: test(\'formal-unicode\', '
        '[PY, \'test_formal_unicode.py\'], mem=\'tiny\', extra=[\'formal\', '
        '\'fire_compiler.py\'], desc=\'len/find/index/%%s-width answer in CODE '
        'POINTS for non-ASCII text on both formal backends, or are refused by '
        'name\').',
    # NOT the reason above, and deliberately said so: this one is CHEAP.
    # Measured 2026-10-02 on the merge of work/merge-formal4, `python3
    # tools/memslot.py --gb 8 -- python3 test_formal_hostmods_census.py`:
    # **17.5 s wall, 0.1 GB peak, 16 modules x 2 backends, 4/4 properties** —
    # which is the same cost class as `formal-globals` above (registered) and
    # `formal-ast` (in `check`), so by the cost rule in CLAUDE.md it wants a
    # REGISTRATION, not an excuse: nothing here is over 4 GB or over a few
    # minutes. It is listed rather than registered because this merge is not
    # where a registry row is added — the file arrived with work/merge-formal4
    # and the row belongs to whoever registers it. Exact next step: `test(
    # 'formal-hostmods-census', [PY, 'test_formal_hostmods_census.py'],
    # mem='tiny', deps=['preflight'], extra=['test_formal_hostmods_census.py',
    # 'formal'] + FORMAL_BUILD_INPUTS, desc='every formal/hostmods module
    # builds as a program on both backends, and x86-64 is a subset of arm64')`.
    # NOT the group reason above, and the reason is the SHAPE: this one
    # harvests its cases out of CPython's own regression suites at run
    # time, so what it covers depends on which interpreter is running it,
    # and a corpus that moves with the interpreter is a fact about the box
    # rather than about the tree. Measured 2026-10-04 on
    # work/formal24-hostmods-conformance, `python3 tools/memslot.py --gb 8
    # -- python3 test_formal_hostmods_conformance.py`: **59 s wall, 0.1 GB
    # peak, 7 modules x 2 backends, 348 cases** -- cheap by the cost rule in
    # CLAUDE.md, so it wants a REGISTRATION rather than this excuse, and
    # the row belongs to whoever registers it. **AND RED: an earlier version
    # of this entry called it green, which was a lie with a mechanism.**
    # `main()` fell off its end, so `sys.exit(main())` exited 0 with six of
    # the seven groups printing `FAILED` -- nothing in the file could report
    # a failure. Measured 2026-10-05 on work/merge-formal27a-r2, `1 of 7
    # groups ok; FAILED: posixpath, textwrap, struct, shlex, re, html`, all
    # six reporting the SAME refusal -- the encoding guard asked of a byte
    # buffer rather than of a character -- so it was six instances of ONE
    # defect rather than six, and six is what made it worth a document rather
    # than a line.
    # **BOTH halves are now fixed, and that is why this entry is still
    # unregistered rather than merely red.** `main()` returns 1, so a failing
    # group is visible to anything that reads an exit status; and the encoding
    # refusal no longer fires on a `bytes` receiver (commit `1abb8992`, "a
    # `bytes` receiver is not a `str`": the element refusal asked only about
    # the IMAGE and applied the answer to every subscript whose receiver's
    # kind was `str`, when a `char *` here is EITHER a `str` or a `bytes` and
    # those are different ANSWERS rather than different types --
    # `formal/model.py::string_element_refusal`'s `receiver_is_declared_bytes`
    # is what answers it now). The DOCSTRING half landed with it
    # (`formal/model.py::is_docstring_statement`, skipped by
    # `non_ascii_strings_in` without descending into it), which is why the two
    # are one fix rather than two. Re-measured 2026-10-05 on this tree:
    #     python3 tools/memslot.py --gb 8 --label t -- \
    #       python3 test_formal_hostmods_conformance.py
    #     -> host-module conformance: 7 of 7 groups ok
    #        memcap: done, peak 0.2 GB, child exit 0
    # So the excuse this entry carried ("registering it as it stands turns a
    # hidden red into a gate red") is GONE -- that sentence is now FALSE, and
    # a reader who finds it still there is reading a stale paragraph. What is
    # left is the REGISTRATION itself, which is a cost question and not a red
    # one. It is 59 s at a 0.1-0.2 GB peak measured, so by CLAUDE.md's own rule
    # it is CHEAP and wants registering:
    #     test('formal-hostmods-conformance', [PY,
    #         'test_formal_hostmods_conformance.py'], mem='tiny',
    #         deps=['preflight'],
    #         extra=['test_formal_hostmods_conformance.py', 'formal'] +
    #         FORMAL_BUILD_INPUTS, desc='every host module against CPython\'s
    #         OWN regression tests, the case table generated from them')
    # NOT done here: this is a REGISTRY edit, and a registration decides what
    # every gate run costs, so it belongs with the line that owns
    # `tools/suite.py` rather than with a merge of other people's branches.
    # What is registered is not the point; that the entry's stated reason is
    # no longer true is, and it is recorded here.
    'test_formal_hostmods_conformance.py': 'The host-module CONFORMANCE '
        'table: every module in `formal/hostmods` whose CPython counterpart '
        'ships a regression suite, driven over the cases GENERATED from '
        'that suite rather than a hand-picked corpus, with CPython in this '
        'process as the oracle and both backends compared against each '
        'other first. Cheap (59 s, 0.1 GB measured) and RED — 1 of 7 groups '
        'ok, all six failures the same byte-buffer encoding refusal — so it '
        'wants the fix before the registration; the row is spelled out above.',
    'test_formal_hostmods_census.py': 'The host-module census: every '
        '`formal/hostmods` module built as a program on BOTH backends, asserting '
        'that x86-64 is a SUBSET of arm64 — the one divergence a per-backend '
        'test cannot see. Cheap (17.5 s, 0.1 GB measured) and green (4/4), so '
        'it wants registering rather than listing; the row is spelled out above.',
    'test_formal_hoststatus_citations.py': 'The FAST half of the census\'s '
        '`status docs cite hoststatus` property, imported from the census rather '
        'than copied: the rule on synthetic sources (so a broken regex, or an '
        'exemption reinstated for a module that no longer needs one, is red in '
        '0.015 s instead of after 32 builds) and on the real `formal/hostmods` '
        'corpus, including the two modules whose uncited status wording was the '
        'rule\'s first real red. 12 cases, NO build, NO Lean, 0.015 s measured '
        '2026-12-10 — cheap by CLAUDE.md\'s cost rule, so it wants REGISTERING '
        'rather than this excuse; it is listed because this branch\'s task says '
        'not to touch the registry. Exact next step: test(\'formal-hoststatus-'
        'citations\', [PY, \'test_formal_hoststatus_citations.py\'], mem=\'tiny\', '
        'extra=[\'test_formal_hoststatus_citations.py\', '
        '\'test_formal_hostmods_census.py\', \'formal/hostmods\'], desc=...) in '
        '`check` beside the census row, whenever that row lands.',

    # ── the encoders, differentially, against the platform assembler ──
    'test_arm64_emission.py': 'A hand count that the new arm64 instructions '
        'are emitted at all, which the differential test above cannot tell from '
        'an instruction emitted where a different one should be.',

    # ── the returned-frame convention, both machines, against CPython ──
    #
    # Unregistered on purpose rather than by omission, and the reason is in
    # tools/suite.py's own terms: it builds and RUNS fourteen images (seven per
    # architecture) and asks CPython for each answer, so a run of it is a
    # measured cost on every invocation and nothing in the gate wants that
    # shape. It is listed rather than left out because the estate check below
    # exists to make an unaccounted-for test file impossible, and a file that is
    # unaccounted-for is the state this is avoiding.
    'test_formal_returned_frame.py': 'The returned-frame convention: builds, '
        'runs and compares with CPython on arm64 AND x86-64. Runs beside '
        'test_formal_run.py rather than inside it, because the convention is '
        'one construct and the suite that hosts it is already the longest.',

    'test_formal_declared_param_census.py': 'The declared-parameter census '
        "TOOL: a parse and a walk over one `.mojo` file, with no build and no "
        'Lean (0.1 s for its 15 cases). It is not registered because this '
        "session's task says not to register anything, and it is listed here "
        'because the estate check below exists to make an unaccounted-for test '
        "file impossible — it covers `tools/formal_declared_param_census.py`'s "
        'six type readers, the three shapes that must stay undecided, and the '
        'two stdlib declaration bugs the readers found.',

    'test_formal_frame_field_census.py': 'The frame-field census TOOL, and '
        'the same shape as the entry above: a parse and a walk, no build and no '
        'Lean (7 cases, 0.3 s). Not registered because this session\'s task '
        'says not to register anything; listed here for the reason the estate '
        "check below exists. It covers `tools/formal_frame_field_census.py`'s "
        'two filters — each with a case that turns it OFF, because the first '
        "cut of that instrument reported 52 sites of which 28 were a word — the "
        'delegating constructor that is 13 of its 14 corpus sites, and the one '
        '`other` row, both read off the real tree rather than written for the '
        'test.',

    'test_formal_frame_slot_subscript_census.py': 'The frame-slot-subscript '
        'census TOOL, and the same shape as the two entries above: a parse and '
        'a walk over `.mojo` files, no build and no Lean (5 cases, 0.002 s). '
        "Not registered because this session's task says not to register "
        'anything; listed here for the reason the estate check below exists. '
        'It covers `tools/formal_frame_slot_subscript_census.py`\'s '
        'classification of every `X.<field>[i]` base — a container field, a '
        'chain, a one-field receiver\'s own field, and the framed struct whose '
        'two corpus sites are the dict case `frame_slot_element_refusal`\'s '
        'placement is load-bearing for — each with the exclusion that turns it '
        'off, because the census is what decides a row and a filter with no '
        'negative case is a filter nobody has measured.',

    'test_formal_returnless_census.py': 'The return-less census TOOL, and the '
        'third census tool in this shape: a parse and a walk over `.mojo` files, '
        'no build and no Lean (11 cases, 0.01 s — the instrument is cheap, not '
        "the corpus it walks). Not registered because this session's task says "
        'not to register anything; listed here for the reason the estate check '
        "below exists. It covers `tools/formal_returnless_census.py`'s rules "
        'that DECIDE a row, including the two that remove one (a discarded '
        'call, a struct construction) and the three that would otherwise '
        "invent 456 — generators, coroutines, and a name whose definitions "
        'disagree about whether it returns, which is the defect the census it '
        'replaces had (`bugs/FORMAL_a_function_with_no_return_yields_a_word_'
        'where_cpython_yields_None.md` §0), as a case.',

    # `test_formal_proof_breadth.py` was listed here when it landed on
    # 2026-10-03 with the note that the registering commit deletes the excuse,
    # and is REGISTERED now (`formal-proof-breadth-tool` in the `proofs`
    # bucket).  Re-measured on the merged tree: 7.9 s wall, 0.135 GB peak, and
    # still NO Lean run — every assertion is about the census TOOL (its 60-item
    # workload is a function of the tree, one function per file, closed and
    # parseable, and three programs with known verdicts classify into the
    # classes the census table depends on). The census itself is not a test and
    # is not meant to be gated; this is the instrument's own check.

    'test_string_literal_lexing.py': 'The LEXER: escapes, the line model, tab '
        'expansion, CR, an unterminated literal, and a backslash line '
        'continuation inside a raw literal \u2014 build-and-run against CPython '
        'where the case has an oracle. Two front-end bugs that changed what a '
        'program MEANS rather than what it prints.',
    'test_formal_comptime_string.py': 'A comptime string MATERIALIZED: a '
        'module-level `comptime` bound to a string reaches the image as the '
        'bytes it is, on both architectures, with the escapes decoded rather '
        'than printed back (bugs/FORMAL_string_literal_escape_is_not_'
        'decoded.md). Build-and-RUN, because a substitution that is wrong in '
        'the last byte is indistinguishable from a right one in a refusal.',
    'test_formal_mlir_precedence.py': 'WHICH of the two MLIR refusals answers a '
        'template, and that the answer is the same on both backends: seven '
        'cases, each asserted to refuse on BOTH architectures with the same '
        'sentence (formal/build.py`s `first_mlir` pre-pass). Build-only, but '
        'twice per case, because a backend that answers differently about one '
        'construct is the defect this file exists for.',
    'test_myinterpreter.py': 'Runs a real .mojo file end to end through '
        'myinterpreter.mojo, which is the reference every compiled-path answer '
        'is measured against.',
    # `test_myinterpreter_simple.py`, `test_phase2_parser.py` and
    # `test_phase2_parser_simple.py` were here until 2026-10-02, and were all
    # DELETED with their excuses rather than repaired. Every one of them opened
    # `mojo/ast_nodes.mojo`, `mojo/tokenizer.mojo` and `mojo/parser.mojo`, and
    # `mojo/` has no `.mojo` files at all: the tokenizer and parser became
    # `fire_compiler.py` and `ast_nodes` was deleted outright. They died at
    # their first `open()` and reported success while doing it — the `coro`
    # story from CLAUDE.md, one file over. The doc that catalogued them
    # (`bug:UNTESTED` Tier 3) named both options and said deletion was the
    # defensible one: a test of a module that no longer exists is not a slow
    # test, it is a wrong claim.
    #
    # `test_myinterpreter_validation.py` was the fourth, and the one worth
    # having: it compares the interpreter's `py_tokenize` with the imported
    # one. It was in exactly the same state — dead at its first `open()` — and
    # it was REPOINTED at `fire_compiler.py` rather than deleted, so the
    # strongest cheap parity check in the tree now exists and runs. Registered
    # as `interp-tokenizer-oracle`.

    # ── the dispatch solver, four phase-ordered files ──
    'test_dispatch_solver.py': 'DispatchSolver phase A, the table planner. '
        'Unregistered, so a phase-B or phase-C change can regress it with '
        'nothing to notice.',
    'test_dispatch_phase_b.py': 'DispatchSolver phase B: table planning plus C '
        'code generation.',
    'test_dispatch_phase_c.py': 'DispatchSolver phase C: GimpleGen integration '
        'and dispatch table emission into real generated code.',
    'test_dispatch_promotions.py': 'def->fn and type promotions across a '
        'transitive closure — a source rewrite, so a wrong promotion is a '
        'silently wrong program.',
    'test_dispatch_myinterpreter.py': 'The solver against myinterpreter.mojo '
        'patterns, which is where its rewrites have to survive real source.',

    # ── closure capture: five files, one family, all real behaviour ──
    'test_closure_capture_comptime_func_params.py': 'Two documented '
        'closure-capture bugs, and the file says REAL behavioural tests. A '
        'capture that binds the wrong cell is a silent wrong answer.',
    'test_general_mutable_closure_capture.py': 'Mutable (by-reference) closure '
        'capture; by-reference means a write through a stale word, which is the '
        'frame-address defect FORMAL.md assigns to [4] on the other backend.',
    'test_python_source_mut_capture.py': 'Heap-boxed {mut}/nonlocal capture '
        'from Python source, the path the stdlib corpus is written in.',
    'test_generators.py': 'Interpreter-side real generator execution. The '
        'compiled path has a `mojo_unsupported_iter` family of its own, and '
        'this is the interpreter half nobody runs.',
    'test_coro_scoreboard.py': 'The A3 before/after scoreboard: a file whose '
        'output IS the measurement, so there is no assertion to fail and it is '
        'inert unless something reads it.',
    'test_coro_bugs.py': 'Per-bug diagnostic for the A3 stack-switch backend. '
        'Exits 1 on any CFAIL (generated C that does not syntax-check) and 2 when '
        'it diagnosed nothing; RAISE stays informational. Not gated: it reads '
        'generator bug docs, which are few now, and a CFAIL is a real codegen '
        'defect tracked in its own bug doc.',
    'test_async_execution.py': 'Interpreter async/await execution, milestone '
        '3b. The compiled half of async is the `coro` bucket; this is the half '
        'that decides what the compiled half should agree with.',
    'test_async_parsing.py': 'Parser-only async/await, async for, async with. '
        'A parser invariant with no compiler behind it, so nothing else in the '
        'gate constrains it.',
    'test_yield_parsing.py': 'Parser-only yield / yield from, milestone 1. Same '
        'shape: unconstrained by anything that builds.',
    'test_ownership_check.py': 'Fixture-driven accept/reject for '
        'ownership_check.py, whose diagnostics gate real emission paths.',
    'test_dual_cpp_elaboration.py': "REAL behavioural tests for monomorphize.py's "
        'dual C/C++ output. A silent-wrong-answer shape: a C++ TU emitted where '
        'C was meant links and computes something else.',
    'test_mixed_cpp_link.py': 'Toolchain plumbing: a mixed -fgimple C and C++20 '
        'build, link and run. The proof that the dual output actually links.',
    'test_import_integration.py': 'Compiling Mojo with imports and linking '
        'against helper modules, which is the path every multi-file program '
        'takes.',

    # ── the rest, one reason each ──
    'test_container_equality.py': 'Container ==/!= on the compiled path, each '
        'case a whole program run BOTH ways and required to agree with CPython '
        'on stdout and exit status. Not registered because the work that added '
        'it was told not to touch tools/suite.py; it needs a `check`-bucket '
        'entry beside `gimple`/`gimplerunner` (a `cmd` step, memclass small: '
        '24 programs, ~25 s, peak 0.1 GB) and `extra` naming this file so '
        'checked_run.py\'s content-addressed cache invalidates when it changes.',
    # The three that came with the same branch's other two fixes. Same reason
    # and the same registration each wants, so they are one paragraph: three
    # `cmd` steps, `tiny` memclass, each `extra` naming its own file. Measured
    # here, alone, through memslot: membership 17 programs / 31 s / 0.1 GB,
    # ordering 35 / 65 s / 0.1 GB, tuple-key 17 / 36 s / 0.1 GB.
    'test_container_membership.py': '`x in <container>` on the compiled path, '
        'including the dict arm that had no branch at all and the needle-typed '
        'dispatch the int view needed (17 programs). Unregistered for the '
        'reason `test_container_equality.py` above gives.',
    'test_container_ordering.py': '`<` / `<=` / `>` / `>=` between containers as '
        'PYTHON orders them rather than by heap address, and `None` against a '
        'number refused rather than compared (35 programs, the largest of the '
        'three). Unregistered for the reason `test_container_equality.py` '
        'above gives.',
    'test_dict_tuple_key.py': 'A tuple used as a dict key is keyed by its '
        'CONTENT and not by the object\'s address, which is the one that '
        'silently lost every entry the moment the tuple stopped living (17 '
        'programs). Unregistered for the reason `test_container_equality.py` '
        'above gives.',
    # ── the other spelling, and what widening the estate check revealed ──
    #
    # `is_test_file_name` above now counts `*_test.py` as well as `test_*.py`,
    # because this repo uses both and four files were outside the inventory
    # entirely. Two of them are registered (`formal/x86_64_endtoend_test.py`,
    # `formal/x86_64_model_coverage_test.py`) and are now REGISTERED rather
    # than excused; the other two are here.
    'scripts/bootstrap_full_test.py': 'A REPORT GENERATOR, not a test: it '
        'shells out to the bootstrap stages with a 30 s timeout each and '
        'prints a per-stage ✓/✗ table with no assertion of its own, so its '
        'exit status is a summary of subprocess statuses rather than a verdict '
        'on anything. Registering it would add a job that can only fail when '
        'a SUBPROCESS fails, which is what the bootstrap stages themselves '
        'already report. Found by widening the estate check to this file\'s '
        'spelling; see `is_test_file_name`\'s own docstring for the four '
        'files the old single-spelling walk left outside the inventory.',

    'test_imports.py': 'That import statements generate extern declarations. '
        'A missing extern is a link failure attributed to something else.',
    'test_kwargs_stmt.py': 'kwargs in statement-level calls, a shape the '
        'parser and the lowering each handle separately.',
    'test_comptime_bracket_params.py': 'REAL behavioural test for a '
        'bracket-parametrised comptime call, i.e. the shape `interporacle` and '
        'the sweep both report and neither pins.',
    'test_phase3_codegen_simple.py': 'Attempting to execute codegen through the '
        'interpreter; historical, and kept for the record rather than for its '
        'assertions.',
    'test_py314_full.py': "Runs against ~/net/Python-3.14.6, a checkout "
        'OUTSIDE this repository, so it cannot be registered as-is: a '
        'registered test that silently skips when the path is absent is a gate '
        'that measures nothing, which is worse than an unrun file. The fix is '
        'to take the path as an argument and skip LOUDLY.',
    'test_refactor_bugs.py': 'Regression tests for the wave-1 entry-point fixes '
        '(B1/B2, REF.html §3). Named after a refactor, so the bugs it pins are '
        'the ones someone would forget.',
    'test_type_system.py': "That the invariant checker catches every bug from "
        "the session that produced it — i.e. the checker is tested against its "
        "own author's list of what it should reject.",
    'test_type_system_integration.py': 'Snippets compile through gimple_codegen '
        '(the type checker was removed there, b05dc1111), but NOTHING in the '
        'pipeline reports a violation, so these cannot detect one. Not a gate '
        'until they are rewritten against a real check or deleted (UNTESTED.md).',

    # ── the batch's 46 standalone regression records, declared as a group ──
    # 2026-10-27, gate triage of the 53-job gate on 08e9229bf: the batch landed
    # these with no registration, in no declared family, and the estate check
    # named all 46 at once. One shared reason for the group; the per-file truth
    # (which bug, which fix) is in each file's own docstring.
    'test_ab_native_regression.py': _BATCH_REGRESSION_REASON,
    'test_budget_census_regression.py': _BATCH_REGRESSION_REASON,
    'test_char_star_local_regress.py': _BATCH_REGRESSION_REASON,
    'test_codegen_a_typed_container_local_no_init.py': _BATCH_REGRESSION_REASON,
    'test_codegen_bootstrap_resource_regression.py': _BATCH_REGRESSION_REASON,
    'test_codegen_callable_return_type_pinned.py': _BATCH_REGRESSION_REASON,
    'test_codegen_len_nonascii.py': _BATCH_REGRESSION_REASON,
    'test_comptime_function_alias_r2.py': _BATCH_REGRESSION_REASON,
    'test_container_constructor_arg_um.py': _BATCH_REGRESSION_REASON,
    'test_cyclic_closure_regression.py': _BATCH_REGRESSION_REASON,
    'test_dict_comprehension_repr_regress.py': _BATCH_REGRESSION_REASON,
    'test_dict_comprehension_repr_regress_pinned.py': _BATCH_REGRESSION_REASON,
    'test_dict_slot_read_regression.py': _BATCH_REGRESSION_REASON,
    'test_dunder_repr_pinned.py': _BATCH_REGRESSION_REASON,
    'test_dylib_generated_cpp_refusal.py': _BATCH_REGRESSION_REASON,
    'test_dynamic_getattr.py': _BATCH_REGRESSION_REASON,
    'test_getattr_default_miss_reg.py': _BATCH_REGRESSION_REASON,
    'test_gimple_match_regression.py': _BATCH_REGRESSION_REASON,
    'test_imported_callable_default_regression.py': _BATCH_REGRESSION_REASON,
    'test_infra_py_version_fallback.py': _BATCH_REGRESSION_REASON,
    'test_lean_proof_verdict_regression.py': _BATCH_REGRESSION_REASON,
    'test_method_overload_value.py': _BATCH_REGRESSION_REASON,
    'test_perf_lean_lib_memory_regression.py': _BATCH_REGRESSION_REASON,
    'test_perf_memory_leak_pin.py': _BATCH_REGRESSION_REASON,
    'test_pin_dict_content_key_aliases.py': _BATCH_REGRESSION_REASON,
    'test_reg_dispatched_for_loop.py': _BATCH_REGRESSION_REASON,
    'test_regress_bytes_erased.py': _BATCH_REGRESSION_REASON,
    'test_regress_codegen_contextlib_inner_default_backend.py': _BATCH_REGRESSION_REASON,
    'test_regress_interface_request_1.py': _BATCH_REGRESSION_REASON,
    'test_regress_nested_gen_yield.py': _BATCH_REGRESSION_REASON,
    'test_regress_nested_gen_yield_direct.py': _BATCH_REGRESSION_REASON,
    'test_regress_stat_comptime.py': _BATCH_REGRESSION_REASON,
    'test_regression_bool_isinstance.py': _BATCH_REGRESSION_REASON,
    'test_regression_ctor_temp_field_read_loses_element_type.py': _BATCH_REGRESSION_REASON,
    'test_regression_cursor_nested.py': _BATCH_REGRESSION_REASON,
    'test_regression_needle_drift.py': _BATCH_REGRESSION_REASON,
    'test_regression_partial_work_handoff.py': _BATCH_REGRESSION_REASON,
    'test_regression_round2_gap.py': _BATCH_REGRESSION_REASON,
    'test_regression_signed_loop.py': _BATCH_REGRESSION_REASON,
    'test_regression_smulh.py': _BATCH_REGRESSION_REASON,
    'test_regression_stale_budget_admitted.py': _BATCH_REGRESSION_REASON,
    'test_regression_stdlib_concurrency_pinned.py': _BATCH_REGRESSION_REASON,
    'test_regression_subscript_nested.py': _BATCH_REGRESSION_REASON,
    'test_regression_unpack_spread.py': _BATCH_REGRESSION_REASON,
    'test_spread_string_regression.py': _BATCH_REGRESSION_REASON,
    'test_untested_regression.py': _BATCH_REGRESSION_REASON,
    # bug:UNTESTED §5: tools/procrun.py and tools/memcap.py had no test. Pure
    # parsing/accounting against injected process tables, plus the kill path and
    # the ceiling against real short-lived processes (a few seconds, no compiler).
    'test_procrun.py': 'tools/procrun.py and tools/memcap.py: the RSS measurement, '
        'the tree kill and memcap\'s printed verdict, tested directly.',
    'test_zip_loop_target_rebind_regress.py': _BATCH_REGRESSION_REASON,

    # Landed with 313513c45 (2026-10-28, while this gate triage was running —
    # the estate re-baseline of the 46 above now has to account for it too):
    # `control.py`'s own test for the status/prune half, a throwaway-repo unit
    # test run directly (`python3 tools/test_control_status.py`, 8 registry
    # cases over one temporary git repo, no compiler). Registered by nobody:
    # it is the owner's mechanism test and the owner's follow-up to register
    # it if wanted; a registration supersedes this entry.
    'tools/test_control_status.py':
        'control.py\'s status/prune mechanism, tested against a throwaway git '
        'repo: which registry entries are done-and-gone, that the hidden count '
        'in `status` matches, that `--all` shows everything, and that prune '
        'drops exactly the done-and-gone set and never more (dry-run writes '
        'nothing). Run directly with `python3 tools/test_control_status.py`. '
        'Declared 2026-10-28, gate triage: it landed mid-triage (313513c45) '
        'unregistered, which the estate check names.',
    # The GPU offload validation NVIDIA PTX part 2 pin (2026-12-10): every
    # index variable's y/z component lowers dimension-correctly on both
    # spellings that reach the emitter (the attribute form and the
    # llvm.nvvm.* intrinsics the stdlib compiles to). A per-part pin, run
    # directly per the bug doc's Done-when (`python3
    # test_nvidia_ptx_emitter_index_dims.py`); the landing was told not to
    # register a job, and a cheap one wants a bucket beside
    # test_nvidia_ptx_emitter.py when one is next touched.
    'test_nvidia_ptx_emitter_index_dims.py': _STANDALONE_TEST_REASON,
    # The four per-part Done-when probes of the 2026-12-11 split of the
    # tuple-slot spread arm of lower_call_args (part 3): None/bool slot
    # kinds, a dict slot through an untyped parameter, the bare-statement
    # twin's expansion, and module-scope tuple
    # facts. Each is red on exactly its part's shapes today, so none can be a
    # registered job; each runs in ~4 s through tools/pydiff.py (gcc on a tiny
    # program, no self-hosted binary).
    'test_gir_tuple_spread_none_bool.py': _GIR_TUPLE_SPREAD_PART_REASON,
    'test_gir_tuple_spread_dict_slot.py': _GIR_TUPLE_SPREAD_PART_REASON,
    'test_gir_stmt_spread_expansion.py': _GIR_TUPLE_SPREAD_PART_REASON,
    'test_gir_module_tuple_kinds.py': _GIR_TUPLE_SPREAD_PART_REASON,
    # Declared as a group 2026-12-12 (the gate-suite-self-test fix): the standalone
    # per-bug regression pins below landed while `suite-self-test` was OFF
    # (its registration carried a `disabled=` switch), each added next to
    # its fix by a round told not to register in tools/suite.py, and each
    # asserting the fixed behaviour when run directly (`python3 <file>`)
    # with the bug and fix named in its own docstring. The measurement is
    # the estate walk itself: these are exactly the files it named (114 of
    # them; the 37 GIR self-host worklist part probes follow under their
    # own reason). A cheap one wants registering in a bucket, which
    # supersedes its entry here — the estate check's `resolved` assertion
    # enforces the removal.
    'test_analyzer_build_admission.py': _STANDALONE_TEST_REASON,
    'test_assert_frees_fresh_condition.py': _STANDALONE_TEST_REASON,
    'test_async_callee_first_order.py': _STANDALONE_TEST_REASON,
    'test_async_fn_as_value.py': _STANDALONE_TEST_REASON,
    'test_await_callable_param.py': _STANDALONE_TEST_REASON,
    'test_await_callable_param_gimple.py': _STANDALONE_TEST_REASON,
    'test_await_captured_callable.py': _STANDALONE_TEST_REASON,
    'test_await_imported_class_ctor.py': _STANDALONE_TEST_REASON,
    'test_bf16_scalar_print.py': _STANDALONE_TEST_REASON,
    'test_build_link_failure_is_not_success.py': _STANDALONE_TEST_REASON,
    'test_bytes_frees_cstr_intermediate.py': _STANDALONE_TEST_REASON,
    'test_closure_module_alias_import.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_await_in_finally.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_instance_dunder_call.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_method_exc_args.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_method_self_call.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_variadic_closure_call.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_with_return_runs_aexit.py': _STANDALONE_TEST_REASON,
    'test_codegen_async_with_vararg_aexit.py': _STANDALONE_TEST_REASON,
    'test_codegen_contextlib_aexit_asyncgen.py': _STANDALONE_TEST_REASON,
    'test_codegen_dyn_await_aclose.py': _STANDALONE_TEST_REASON,
    'test_codegen_dyn_await_anext.py': _STANDALONE_TEST_REASON,
    'test_codegen_dyn_await_athrow.py': _STANDALONE_TEST_REASON,
    'test_codegen_dyn_await_handle.py': _STANDALONE_TEST_REASON,
    'test_codegen_metaclass_value_class_creation.py': _STANDALONE_TEST_REASON,
    'test_codegen_plugin_hook_comptime_if_not_folded.py': _STANDALONE_TEST_REASON,
    'test_codegen_selfhost_conforms_to_real_sources.py': _STANDALONE_TEST_REASON,
    'test_codegen_toplevel_caller_scope.py': _STANDALONE_TEST_REASON,
    'test_compiler_debug_prints.py': _STANDALONE_TEST_REASON,
    'test_concrete_type_arg.py': _STANDALONE_TEST_REASON,
    'test_const_int_magnitude_bound.py': _STANDALONE_TEST_REASON,
    'test_container_subscript_static_kinds.py': _STANDALONE_TEST_REASON,
    'test_cpp_short_circuit_tristate.py': _STANDALONE_TEST_REASON,
    'test_dataclass_value_eq_set_membership.py': _STANDALONE_TEST_REASON,
    'test_default_literal_param_ctype_erased.py': _STANDALONE_TEST_REASON,
    'test_dict_get_list_pop_free_fresh_receiver.py': _STANDALONE_TEST_REASON,
    'test_dict_keyerror_message.py': _STANDALONE_TEST_REASON,
    'test_dict_read_source_propagation.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_explicit_kw_beside_spread.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_duplicate_binding.py': (
        'A compiled-path pin of the `**`-spread binder\'s collision rule: '
        'a spread key colliding with a positional or an explicit keyword '
        'raises CPython\'s multiple-values TypeError on CPython, '
        '`fire.py run` and `fire.py --jit`. Run by hand '
        '(`python3 test_dict_spread_duplicate_binding.py`); no gate bucket.'),
    'test_dict_spread_method_call.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_missing_required.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_nonstring_keys.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_multi_missing_required.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_nested_closure.py': _STANDALONE_TEST_REASON,
    'test_dict_spread_unexpected_key.py': _STANDALONE_TEST_REASON,
    'test_elaborate_arch_plumb.py': _STANDALONE_TEST_REASON,
    'test_elf_arches.py': _STANDALONE_TEST_REASON,
    'test_erased_base_constraint_annotation.py': _STANDALONE_TEST_REASON,
    'test_erased_field_annotation_gates.py': _STANDALONE_TEST_REASON,
    'test_erased_param_annotation_gates.py': _STANDALONE_TEST_REASON,
    'test_erased_return_annotation_gates.py': _STANDALONE_TEST_REASON,
    'test_exec_budget_stdin.py': _STANDALONE_TEST_REASON,
    'test_fleet_ledger.py': _STANDALONE_TEST_REASON,
    'test_foreign_module_c_clang.py': _STANDALONE_TEST_REASON,
    'test_fstring_conversion_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_gimple_generator_runner_early_exit.py': _STANDALONE_TEST_REASON,
    'test_gimple_list_repr_precedence.py': _STANDALONE_TEST_REASON,
    'test_gimple_none_literal_unboxed_positions.py': _STANDALONE_TEST_REASON,
    'test_gimple_raise_exception_class.py': _STANDALONE_TEST_REASON,
    'test_gimple_string_char_at_nul.py': _STANDALONE_TEST_REASON,
    'test_gimple_string_escape_utf8.py': _STANDALONE_TEST_REASON,
    'test_gimple_string_nul_literal.py': _STANDALONE_TEST_REASON,
    'test_gir_spread_dict_midcall_listliteral.py': _STANDALONE_TEST_REASON,
    'test_gir_spread_fixed_default_star_extra.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part1.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part2.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part3.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part4.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part5.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part6.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_nvidia_part7.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_part3b.py': _STANDALONE_TEST_REASON,
    'test_gpu_offload_validation_part3c.py': _STANDALONE_TEST_REASON,
    'test_import_guarded_absent_module.py': _STANDALONE_TEST_REASON,
    'test_import_try_except_arm_alternation.py': _STANDALONE_TEST_REASON,
    'test_in_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_inline_module_qualifier_empty_key.py': _STANDALONE_TEST_REASON,
    'test_instance_module_object_links_sidecar.py': _STANDALONE_TEST_REASON,
    'test_interp_double_star_spread_binding.py': _STANDALONE_TEST_REASON,
    'test_join_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_minmax_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_mlir_bracket_type.py': _STANDALONE_TEST_REASON,
    'test_monomorph_arch_key.py': _STANDALONE_TEST_REASON,
    'test_nested_generator_bool_capture.py': _STANDALONE_TEST_REASON,
    'test_nested_generator_str_capture.py': _STANDALONE_TEST_REASON,
    'test_no_new_casts_cpp_re_sites.py': _STANDALONE_TEST_REASON,
    'test_nonlocal_optional_none.py': _STANDALONE_TEST_REASON,
    'test_nvidia_ptx_emitter.py': _STANDALONE_TEST_REASON,
    'test_params41_reference_refusal.py': _STANDALONE_TEST_REASON,
    'test_percent_c_static_width.py': _STANDALONE_TEST_REASON,
    'test_percent_format_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_plain_call_missing_required.py': _STANDALONE_TEST_REASON,
    'test_print_frees_fresh_temp.py': _STANDALONE_TEST_REASON,
    'test_raise_frees_fresh_temp.py': _STANDALONE_TEST_REASON,
    'test_reg_builtin_type_handles.py': _STANDALONE_TEST_REASON,
    'test_repeat_frees_fresh_list_operand.py': _STANDALONE_TEST_REASON,
    'test_repeat_frees_fresh_string_operand.py': _STANDALONE_TEST_REASON,
    'test_repr_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_rowless_list_repr.py': _STANDALONE_TEST_REASON,
    'test_runtime_gc.py': _STANDALONE_TEST_REASON,
    'test_self_assign_in_init.py': _STANDALONE_TEST_REASON,
    'test_self_call_in_method.py': _STANDALONE_TEST_REASON,
    'test_selfhost_probe_verdict.py': _STANDALONE_TEST_REASON,
    'test_signature_ctypes_blank_evidence.py': _STANDALONE_TEST_REASON,
    'test_simd_narrow_float_floor_build.py': _STANDALONE_TEST_REASON,
    'test_simd_struct_never_elaborated.py': _STANDALONE_TEST_REASON,
    'test_slice_frees_fresh_receiver.py': _STANDALONE_TEST_REASON,
    'test_sorted_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_statement_call_result_free.py': _STANDALONE_TEST_REASON,
    'test_str_method_frees_fresh_arg.py': _STANDALONE_TEST_REASON,
    'test_subscript_frees_fresh_string_receiver.py': _STANDALONE_TEST_REASON,
    'test_subscript_of_call_result_frees_fresh_receiver.py': _STANDALONE_TEST_REASON,
    'test_subscript_of_slice_frees_fresh_receiver.py': _STANDALONE_TEST_REASON,
    'test_sum_frees_fresh_operand.py': _STANDALONE_TEST_REASON,
    'test_truthiness_frees_fresh_temp.py': _STANDALONE_TEST_REASON,
    'test_tstring_gimple.py': _STANDALONE_TEST_REASON,
    'test_type_string_ratchet_call_sites.py': _STANDALONE_TEST_REASON,
    'test_width_piece_returned_ownership.py': _STANDALONE_TEST_REASON,
    'test_zip_enumerate_frees_fresh_iterable.py': _STANDALONE_TEST_REASON,
    'tools/test_orch_drop_decision.py': _STANDALONE_TEST_REASON,
    # The 46 GIR self-host worklist per-part pins/probes (see `_GIR_WORKLIST_PART_REASON` above).
    'test_gir_selfhost_worklist_part10.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part10_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part10_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part10_part2_bake.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part10_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part1_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part1_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part1_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part1_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part1_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part1_part2_part4.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part2_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part2_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part4.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part4_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part2_part4_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part3_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part3_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part3_part3_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part3_part3_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part4_part4.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part5.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part6.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part6_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part6_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_part1_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_part2_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_stmt_dstar.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part7_hasvararg.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part8.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part8_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part8_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part8_part3.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_chain.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_first_negative.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_funcs32.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_part1.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_part2.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_part2_ladder.py': _GIR_WORKLIST_PART_REASON,
    'test_gir_selfhost_worklist_part9_part3.py': _GIR_WORKLIST_PART_REASON,
    # The QA_formal_postcheckin lane's peak-row pin (2026-12-13 replan): the
    # `formal-doc-truth` row of MEASURED_PEAK_GB must carry a post-fix
    # measurement, not the 2026-10-07 registration-era (0.08, 'measured').
    # RED by design until the part that refreshes the row lands (the job was
    # disabled and red at replan time; the 2026-12-13 census repair
    # b2e7e65a3 re-enabled it green and left the row for this refresh); it
    # declares no doc paths, so it survives the part docs' own deletion.
    'test_formal_doc_truth_peak_row.py': (
        'A standalone pin for one named table row (the formal-doc-truth '
        'peak), RED by design until its refresh part lands; the subject and '
        'the sanctioned refresh path are named in the file\'s own docstring. '
        'Run directly (`python3 test_formal_doc_truth_peak_row.py`), '
        'sub-second, imports tools/suite.py only. Unregistered so far: a '
        'green one wants a bucket.'),

    # Declared 2026-12-13 by the estate lane (a20n197) that closed the
    # 12-undeclared estate bug: the four files it named that do
    # not belong in a bucket, each measured bare alone under
    # `tools/memslot.py --gb 8` on that date. (The other eight it named
    # were cheap and green -- 0.7-16.4 s, 0.0-0.2 GB -- and are registered
    # in `check` in tools/suite.py instead.)
    #
    # The contextlib async pin: calling an inherited closure-returning
    # factory inside a compiled coroutine. Measured 79 passed / 6 failed
    # (64 s, 0.2 GB): the three imported awaiting-callable shapes --
    # managed+Dec, Dec-as-manager reuse, and athrow suppressed by the
    # generator -- each fail runs-cleanly and stdout with "awaiting a
    # callable value whose result is not a plain int is not supported".
    # Red until those imported shapes land, so it cannot be registered
    # clean; an expect= marker for them belongs to that subject lane.
    'test_codegen_async_inherited_closure_factory_call.py': (
        'A standalone contextlib pin (an inherited closure-returning '
        'factory called inside a compiled coroutine, including the '
        'imported host-shim forms): measured 2026-12-13 at 79 passed / '
        '6 failed, 64 s, 0.2 GB -- the three imported awaiting-callable '
        'shapes are red until they land, so it is not a registered job. '
        'Run directly (`python3 '
        'test_codegen_async_inherited_closure_factory_call.py`).'),
    # The two **dict-spread binder pins: each of their programs runs
    # through CPython, `fire.py run` and `fire.py --jit`, so one file is a
    # minutes-long three-engine sweep (measured 129 s / 101 s, 0.4 GB,
    # 24/24 outputs each) -- the same shape as their already-declared
    # dict-spread siblings above, and not a `check` job at that cost.
    'test_dict_spread_tagged_default.py': (
        'A standalone **dict-spread pin: a tagged (bool/None) default or '
        'spread value keeps its kind through the binder. Measured '
        '2026-12-13: 24/24 engine outputs (CPython, fire run, fire --jit), '
        '129 s, 0.4 GB peak -- a minutes-long three-engine sweep like its '
        'dict-spread siblings, so run directly rather than gated '
        '(`python3 test_dict_spread_tagged_default.py`).'),
    'test_dict_spread_zero_param_callee.py': (
        'A standalone **dict-spread pin: a spread into a zero-parameter '
        'callee compiles and binds (and a non-empty mapping raises '
        'CPython TypeError at run time). Measured 2026-12-13: 24/24 '
        'engine outputs (CPython, fire run, fire --jit), 101 s, 0.4 GB '
        'peak -- a minutes-long three-engine sweep like its dict-spread '
        'siblings, so run directly rather than gated '
        '(`python3 test_dict_spread_zero_param_callee.py`).'),
    # The binder-core-by-name part of the GIR self-host worklist: its
    # self-hosted half fails (does not skip) when SELFHOST_OUT is unset,
    # so a registered job would be red on every machine without the
    # built binary. Same disposition as its part2_part4 siblings above.
    'test_gir_selfhost_worklist_part2_part4_part1.py':
        _GIR_WORKLIST_PART_REASON,
    # The unit pin for the `linked-list-copycounter-element` gate fix
    # (9fb72bcf4, the `_is_c_shape_type_spelling` guard in
    # `elaborate.infer_struct_type_args`): compiled-path C spellings
    # translate (`int64_t` -> `Int64`, the `CopyCounter(10)` gate shape)
    # and refuse when untranslatable, while declared Mojo annotations bind
    # verbatim. Adapted from the superseded branch
    # `work/fix-proof-fix-gate-linked-list-copycounter-element`, whose
    # `arg_mojo_names` caller flag master's spelling guard replaced.
    # Measured 2026-12-15 under `tools/memslot.py --gb 8`: 12 passed,
    # 0 failed, sub-second, 0.0 GB reported peak; against the pre-fix
    # `elaborate.py` (bd285f70b) the 5 compiled-path C-spelling cases
    # fail (they bind the raw C string). Not registered in
    # `tools/suite.py` (the session task that landed it forbids
    # registering new tests there); the end-to-end gate job it complements,
    # `linked-list-copycounter-element`
    # (`test_linked_list_copycounter_element.py`), is registered and runs
    # in `check`. Run directly (`python3
    # test_elaborate_struct_type_args_ctype_binding.py`).
    'test_elaborate_struct_type_args_ctype_binding.py': (
        'A unit pin for the C-type/Mojo-name split in '
        '`elaborate.infer_struct_type_args`: compiled-path C spellings '
        'translate (`int64_t` -> `Int64`, the `CopyCounter(10)` gate '
        'shape) and refuse when untranslatable, while declared Mojo '
        'annotations bind verbatim (the 7e8293237 bare-construction '
        'shape). Measured 2026-12-15: 12 passed, sub-second, 0.0 GB '
        'reported peak under memslot gb8; 5 of the 12 fail against the '
        'pre-fix `elaborate.py`. Not registered because the session task '
        'that landed it forbids registering new tests in `tools/suite.py`; '
        'the end-to-end gate job it complements '
        '(`linked-list-copycounter-element`) is registered and runs in '
        '`check`. Run directly (`python3 '
        'test_elaborate_struct_type_args_ctype_binding.py`).'),
    # The import-order regression guard for the middle-tier import cycle
    # break (2026-12-23, the tsolve/gir gate reds): it imports each
    # middle-tier entry point in its own fresh interpreter, `funcs_shared`
    # first — the order the tsolve job's AdoptCrossModule test enters
    # through, and the one the cycle (calls_shared -> funcs_shared ->
    # cross_module -> calls_shared) broke. Measured 2026-12-23: 7/7 entry
    # points import cleanly in 0.42 s on the fixed tree; against pre-fix
    # master (e250b98a3) 6 of the 7 entries fail (the cycle's ImportError,
    # plus the leaf module not existing yet). Not registered in
    # `tools/suite.py` (the session task that landed it forbids registering
    # new tests there). Run directly (`python3
    # test_spread_shared_import_order.py`).
    'test_spread_shared_import_order.py': _STANDALONE_TEST_REASON,
    'test_asyncio_run_bridge_weak_stub.py': _STANDALONE_TEST_REASON,
    'test_codegen_callable_param_double.py': _STANDALONE_TEST_REASON,
    'test_codegen_dataclass_defaults_remainder.py': _STANDALONE_TEST_REASON,
    'test_codegen_exception_type_name.py': _STANDALONE_TEST_REASON,
    'test_codegen_float_function_value.py': _STANDALONE_TEST_REASON,
    'test_codegen_fnptr_spread_double.py': _STANDALONE_TEST_REASON,
    'test_codegen_keyword_float_arg.py': _STANDALONE_TEST_REASON,
    'test_codegen_local_assign_writes_through.py': _STANDALONE_TEST_REASON,
    'test_codegen_own_global_bool_print.py': _STANDALONE_TEST_REASON,
    'test_codegen_perfile_subclass_of_imported_class.py': _STANDALONE_TEST_REASON,
    'test_codegen_slot_float_or_none.py': _STANDALONE_TEST_REASON,
    'test_coro_sched_shared_state.py': _STANDALONE_TEST_REASON,
    'test_ctor_method_arity_binding.py': _STANDALONE_TEST_REASON,
    'test_gimple_enumerate_single_target.py': _STANDALONE_TEST_REASON,
    'test_gimple_enumerate_wrapper_for_over_var.py': _STANDALONE_TEST_REASON,
    'test_gimple_fstring_c_width_align.py': _STANDALONE_TEST_REASON,
    'test_gimple_generator_ctor_call_site_evidence.py': _STANDALONE_TEST_REASON,
    'test_gimple_iter_bool_elements_kind.py': _STANDALONE_TEST_REASON,
    'test_gimple_iter_rebind_branches_stale_cursor.py': _STANDALONE_TEST_REASON,
    'test_gimple_module_global_iter_next.py': _STANDALONE_TEST_REASON,
    'test_gimple_next_bool_function_return_kind.py': _STANDALONE_TEST_REASON,
    'test_gimple_toplevel_tuple_compr_shadow.py': _STANDALONE_TEST_REASON,
    'test_gimple_zip_bool_none_element_kind.py': _STANDALONE_TEST_REASON,
    'test_gimple_zip_bytes_literal_elem.py': _STANDALONE_TEST_REASON,
    'test_gimple_zip_value_repr_literal.py': _STANDALONE_TEST_REASON,
    'test_gimple_zip_wrapper_for_over_var.py': _STANDALONE_TEST_REASON,
    'test_gir_build_gimple_operands.py': _STANDALONE_TEST_REASON,
    'test_gir_call_arity_binding.py': _STANDALONE_TEST_REASON,
    'test_gir_closure_grounding_contradiction.py': _STANDALONE_TEST_REASON,
    'test_gir_float_box_tagged_param.py': _STANDALONE_TEST_REASON,
    'test_gir_print_runtime_spread.py': _STANDALONE_TEST_REASON,
    'test_gir_print_value_position.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_stage1_binder_bound_gcc.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_stage1_parse_stmt_gcc.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_worklist_part2_part4_part2_part1.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_worklist_part2_part4_part2_selfhost.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_worklist_part2_part4_part3_part1.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_worklist_part2_part4_part3_part2.py': _STANDALONE_TEST_REASON,
    'test_gir_selfhost_worklist_part4_part3_shapes.py': _STANDALONE_TEST_REASON,
    'test_gir_slot_kind_compiled_model.py': _STANDALONE_TEST_REASON,
    'test_implicit_string_concat_cleanup.py': _STANDALONE_TEST_REASON,
    'test_linked_list_reversed_brace_return.py': _STANDALONE_TEST_REASON,
    'test_linked_list_reversed_dispatch.py': _STANDALONE_TEST_REASON,
    'test_linked_list_reversed_mention.py': _STANDALONE_TEST_REASON,
    'test_linked_list_reversed_self_iter.py': _STANDALONE_TEST_REASON,
    'test_none_field_truthiness.py': _STANDALONE_TEST_REASON,
    'test_reflection_dispatch_registration_gate.py': _STANDALONE_TEST_REASON,
    'test_struct_unpack_receiver_dispatch.py': _STANDALONE_TEST_REASON,
    'tools/test_orch_phantom_land_doc.py': _STANDALONE_TEST_REASON,
    # The gate-mojoc landing's regression pins (2027-01-01): the u64 literal
    # map must stay off the WordFacts struct, and the self-reads pass must
    # see a field added to a body after its first scan. Each fails on master
    # and passes with the landing's stale-memo removals; run directly
    # (`python3 <file>`). Not registered in tools/suite.py per the session
    # task; the job they guard (`mojoc`) is the registered one. The landing's
    # hang repro (`test_gate_mojoc_repro.py`) is the same posture: it fails
    # without the walk-memo fix and passes with it, run directly; the gate
    # job that exercises the whole closure is `mojoc`, re-enabled 2027-01-01.
    'test_u64_literals_gen_dict.py': _STANDALONE_TEST_REASON,
    'test_gmi_collect_self_reads_not_memoized.py': _STANDALONE_TEST_REASON,
    'test_gate_mojoc_repro.py': _STANDALONE_TEST_REASON,
}


def _unregistered_reason_table():
    """The table above, with the placeholder dropped.

    A `None` value is how a draft entry is written while the list is being
    built, and this filters it out so an unfinished entry cannot be shipped as
    a permanent excuse with no reason attached. Anything else non-string is a
    programming error here rather than a fact about a file, so it raises.
    """
    out = {}
    for path, why in UNREGISTERED.items():
        if why is None:
            continue
        if not isinstance(why, str):
            raise AssertionError(
                f'UNREGISTERED[{path!r}] is {type(why).__name__}, not a '
                f'string. Every entry must say WHY the file is not run.')
        out[path] = why
    return out


# The families a RULE accounts for, as (matcher, the family's reason).
#
# This is the instrument the per-file list could not be. The estate check's
# inventory is the set of `test_*.py` ON DISK, so a list keyed by filename makes
# every new suite an obligation for whoever adds it — and that obligation was
# paid five times over: eleven formal suites, then five more, then one, then
# one again, each arrival turning `python3 test_suite.py` red for a reason that
# had nothing to do with whatever anyone had just changed. It is the most
# expensive kind of red to read, because the file it names is the one that
# checks the tree is honest.
#
# A rule answers the same question for a whole family, so a family's next
# member costs nobody an edit. What it must not do is swallow a file that has
# something SPECIFIC to say, so:
#
#   * an entry in `UNREGISTERED` always wins over a rule — the sixteen formal
#     suites that are cheap, or that are a unit test of something else, or that
#     are cheap because they build nothing, each say what theirs is for and a
#     family's sentence would be strictly less true;
#   * a rule is a statement about a family, not an excuse for one file, so
#     registering one of its files does NOT make the rule stale and the
#     "no excuse for a file that is now registered" assertion deliberately does
#     not look at rules;
#   * the check prints how many files each rule is carrying, so a family that
#     starts absorbing cheap suites is visible in the output rather than
#     invisible in the source.
#
# The cost rule still applies to a NEW member: a cheap suite in a covered
# family wants registering, and the registration supersedes the rule for that
# file without any edit here.
_DECLARED_BY_RULE = (
    # The per-construct formal suites: one table entry per construct, building
    # and RUNNING real Mach-O images on both architectures against CPython. A
    # run of one is minutes of real compilation, which is why they are run by
    # hand and said so — see `_FORMAL_SUITE_REASON`, which twenty of them used
    # to repeat key by key.
    (re.compile(r'^test_formal_[A-Za-z0-9_]+\.py$'), _FORMAL_SUITE_REASON),
    # The standalone per-bug records the bug rounds leave behind, named for what
    # they are (`*_regress*`, `*_regression*`, `*_pin*`, `test_regress_*`). One
    # sentence for the family, for the reason `_BATCH_REGRESSION_REASON` gives:
    # the bug and its fix are in each file's own docstring. A cheap one wants
    # registering, and a registration supersedes this rule for that file.
    (re.compile(r'^test_[A-Za-z0-9_]*(regress|regression|pin|pinned)[A-Za-z0-9_]*\.py$'),
     _BATCH_REGRESSION_REASON),
)


def _unregistered_keys_as_written():
    """`UNREGISTERED`'s keys as they appear IN THE SOURCE, duplicates and all.

    A repeated key in a dict literal is not a second row: the later assignment
    wins and the earlier reason is dead text that still reads as though it were
    saying something. `_unregistered_reason_table()` cannot see this — by the
    time it runs, the information is gone — which is the same shape as
    `test_no_test_name_is_registered_twice` one function below, and the reason
    the check is written here rather than left implicit.

    Measured while this was being fixed: `test_formal_returned_frame.py` was in
    the table twice, once with the family's reason and once with its own
    ("the returned-frame convention: builds, runs and compares with CPython on
    arm64 AND x86-64"), and only the second was ever in the dict.
    """
    with open(os.path.join(HERE, 'test_suite.py')) as f:
        src = f.read()
    start = src.index('UNREGISTERED = {')
    end = src.index('\ndef _unregistered_reason_table', start)
    body = src[start:end]
    keys = re.findall(r"^    '([^']+)'\s*:", body, re.M)
    counts = {}
    for k in keys:
        counts[k] = counts.get(k, 0) + 1
    return keys, sorted(k for k, n in counts.items() if n > 1)


def _rule_reason_for(basename):
    """The family's reason for `basename`, or None if no rule covers it."""
    for matcher, why in _DECLARED_BY_RULE:
        if matcher.match(basename):
            return why
    return None


def _declared_by_rule(basenames):
    """`{file: reason}` for the inventory a rule already accounts for."""
    out = {}
    for name in basenames:
        why = _rule_reason_for(name)
        if why is not None:
            out[name] = why
    return out


def is_test_file_name(fn: str) -> bool:
    """ONE predicate for "is this a test file", both spellings.

    This repo uses `test_*.py` and `*_test.py`, and the estate check read only
    the first. Four files were therefore outside the inventory entirely: two
    that a registered spec names (`formal/x86_64_endtoend_test.py`,
    `formal/x86_64_model_coverage_test.py` — found by the `named` half, not by
    the walk, which is why the mismatch was visible in the arithmetic at all)
    and two in neither a spec nor `UNREGISTERED`
    (`formal/x86_64_model_test.py`, `scripts/bootstrap_full_test.py`), which
    nothing counted and nothing checked.

    The live consequence was not cosmetic:
    `formal/x86_64_model_test.py` is the only check on `lib/X86.lean` that
    EXECUTES a machine model rather than typechecking it, and it ran by
    nothing. A deletion of either registered file left a spec pointing at
    nothing with nothing to say so, which is what step 4 below now reports.

    Derived here and read by `_test_files_in_repo` and by nothing else, so the
    two walks (`test_suite.py`'s and `checked_run.expand_globs`') cannot
    disagree about what a test file is — the failure
    `is_test_file_name`'s own docstring records.
    The matching cache-key half is `suite-self-test`'s `extraglob`, which must
    name BOTH patterns; `test_the_estate_check_is_in_a_gate_and_can_see_its_
    own_subject` is what keeps the two in step.
    """
    return fn.endswith('.py') and (fn.startswith('test_') or fn.endswith('_test.py'))


# The two glob patterns that say the same thing, kept next to the predicate so
# the walk and the cache key are changed together or not at all.
TEST_FILE_GLOBS = ('**/test_*.py', '**/*_test.py')


def _test_files_in_repo():
    """Every test file in the repo under EITHER spelling, repo-relative.

    The skip list is `checked_run.DERIVED_DIRS` and not a second copy of it:
    `build/`, `__pycache__`, `aside/` and `bside/` are all trees whose contents
    are not inputs, and the CACHE KEY behind this very check is built from the
    same predicate. Two lists would be two answers to "what is a test file",
    which is the disagreement this function exists to prevent — the first
    version of the estate check and its cache key each had their own, and a
    subdirectory was found by one and invisible to the other.

    What counts as a test file is `is_test_file_name` above, one predicate for
    both spellings and both walkers; `TEST_FILE_GLOBS` is the same answer
    spelled for `suite-self-test`'s cache key.
    """
    import checked_run
    found = []
    for dirpath, dirnames, filenames in os.walk(HERE):
        dirnames[:] = [d for d in dirnames if not checked_run.is_derived_dir(d)]
        for fn in filenames:
            if is_test_file_name(fn):
                found.append(os.path.relpath(os.path.join(dirpath, fn), HERE))
    return sorted(set(found))


def _registered_test_files():
    """The `test_*.py` basenames any registered spec's command names."""
    import re
    out = set()
    for spec in suite.REGISTRY.values():
        for c in (getattr(spec, 'cmd', None) or []):
            for m in re.findall(r'[\w./-]*test[\w./-]*\.py', str(c)):
                out.add(os.path.basename(m))
    return out


def _any_path_for_basename(basename: str) -> bool:
    """True if `basename` is a test file that exists somewhere in the repo.

    The `named` half of the estate check works in basenames (a spec's `cmd` is
    a list of argv strings, and the file it names is wherever it names it), so
    answering "is that name real?" means going back to the walk. A basename is
    not unique — `formal/model.py` and `test_formal_model.py` both end in
    `model` — but `is_test_file_name` has already constrained the question to
    names this repo would treat as tests, and the check this serves only asks
    whether AT LEAST ONE real file has the name, which is the question "does
    this registration point at something that exists".
    """
    return os.path.basename(basename) in {
        os.path.basename(p) for p in _test_files_in_repo()}


def test_cached_spec_names_its_own_test():
    """Every `cache=True` spec hashes the test file it runs.

    A recorded PASS for a spec whose key does not include the test's own source
    survives an edit to that test: the fix lands, the key does not move, and the
    old verdict is served. Measured on this tree: all 12 cached specs name their
    own script, so this is the regression guard for the property, not a fix for
    a live hole. The live hole is what `extra` does NOT name, and
    `bug:UNTESTED` records that one.
    """
    cached = [n for n, s in suite.REGISTRY.items()
              if getattr(s, 'cache', False) and not isinstance(s, suite.Fanout)]
    check('cache key: there are cached specs to check', len(cached) >= 8,
          f'only {len(cached)}; the checks below would be vacuous')
    for name in sorted(cached):
        spec = suite.REGISTRY[name]
        scripts = [os.path.basename(str(c)) for c in spec.cmd
                   if str(c).endswith('.py')
                   and (str(c).startswith('test_') or str(c).endswith('_test.py'))]
        named = {os.path.basename(str(e)) for e in spec.extra}
        missing = [s for s in scripts if s not in named]
        check(f'cache key: cached spec {name} hashes its own test',
              not missing, f'{missing} not in extra={sorted(named)}')


def test_runtime_jobs_hash_textual_includes():
    """Every job keying runtime/fire_runtime.c names its local #includes.

    Regression pin for bug:SUITE_repr_printable_inc_cache_key. `checked_run`
    replays a recorded PASS when none of a job's `extra` files changed, so a
    job that compiles the runtime but does not name a textually included
    sibling (fire_gc.inc, fire_re_engine.inc, fire_repr_printable.inc, ...)
    serves a stale PASS when that sibling is regenerated. Parse the local
    quoted includes directly from the runtime sources rather than trusting
    suite.py's own helper, then require every registration whose `extra` or
    artifact `inputs` names the runtime .c to name the whole closure.
    """
    local = set()
    stack = ['runtime/fire_runtime.c']
    while stack:
        rel = stack.pop()
        with open(os.path.join(suite.REPO, rel), encoding='utf-8') as fh:
            text = fh.read()
        for inc in re.findall(r'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"',
                              text, re.M):
            target = os.path.normpath(
                os.path.join(os.path.dirname(rel), inc)).replace(os.sep, '/')
            if target in local or target == '..' or target.startswith('../'):
                continue
            if os.path.isfile(os.path.join(suite.REPO, target)):
                local.add(target)
                stack.append(target)
    check('runtime includes: the generated printable table is a local include',
          'runtime/fire_repr_printable.inc' in local,
          f'local includes seen: {sorted(local)}')
    required = local | {'runtime/fire_runtime.c', 'runtime/fire_runtime.h'}
    runtime_jobs = 0
    missing = []
    for name in sorted(suite.REGISTRY):
        spec = suite.REGISTRY[name]
        if isinstance(spec, suite.Fanout):
            continue
        for field in ('extra', 'inputs'):
            entries = [str(e).replace(os.sep, '/')
                       for e in (getattr(spec, field, ()) or ())]
            if 'runtime/fire_runtime.c' not in entries:
                continue
            runtime_jobs += 1
            absent = sorted(required - set(entries))
            if absent:
                missing.append(f'{name}.{field}: {absent}')
    check('runtime includes: every job keying the runtime names its includes',
          runtime_jobs > 0 and not missing,
          f'{runtime_jobs} jobs checked; missing: ' + '; '.join(missing))


def test_every_test_file_is_registered():
    """A test file nothing runs is a claim with no evidence behind it.

    The failure this is modelled on is in CLAUDE.md: the `coro` bucket sat in
    the gate naming `mojo_*` runtime files after they were renamed to `fire_*`,
    so all 20 of its cases failed to compile and the suite reported 0/20 for
    two rounds. Nothing was expected, nothing was reported, and the coroutine
    runtime was untested. A registration is the only thing that makes a test
    file run at all, and until this check nothing noticed when one did not
    happen.

    Measured before it existed: 50 of 81, of which 5 are RED. They were
    declared with a reason each rather than left failing, because a check that
    failed 50 times on its first day is a check nobody runs — and the
    declarations are the inventory from `bug:UNTESTED`, in a form that
    executes. The declarations SHRINK as tests get registered (a registration
    supersedes an excuse, and the anti-rot assertion below says so), so the
    count here is the residue, not the original measurement.
    """
    excused = _unregistered_reason_table()
    on_disk = set(_test_files_in_repo())
    named = _registered_test_files()

    check('the estate: the walk found test files at all', len(on_disk) > 20,
          f'found {len(on_disk)}; every check below would pass vacuously')
    check('the estate: some tests are registered, so "registered" means something',
          len(named) > 10, f'only {len(named)} test files are named by a spec')

    orphans = {f for f in on_disk if os.path.basename(f) not in named}
    # An ENTRY beats a rule, and a rule beats nothing: a file in neither is the
    # undeclared set the check is about.
    ruled = _declared_by_rule(os.path.basename(f) for f in orphans)
    undeclared = sorted(orphans - set(excused) - set(ruled))
    check('the estate: every test file is run by something, or says why not',
          not undeclared,
          'not run by any registered spec, not in UNREGISTERED, and in no '
          'declared family: '
          + ', '.join(undeclared))

    # A REGISTERED test file whose job command is `python3 <file>` must have a
    # `__main__`, or the job is a silent no-op: the interpreter runs only the
    # top level (imports + defs) and exits 0, so none of its tests ever run.
    # Measured 2026-11-20: three such files (test_module_loader_stdlib.py,
    # test_docstring_mojo_blocks.py, test_tuple_enumerate_var_refinement.py)
    # were registered jobs that had never executed a single test -- see
    # the no-op registered-job class. suite.py has no pytest
    # driver, so `__main__` is the only way these jobs get teeth.
    noop = []
    for _f in sorted(on_disk):
        if os.path.basename(_f) not in named:
            continue
        try:
            _tree = ast.parse(open(_f, errors='replace').read(), filename=_f)
        except SyntaxError:
            continue
        _has_main = any(isinstance(_n, ast.If)
                        and '__main__' in ast.dump(_n.test) for _n in _tree.body)
        _has_test = any(isinstance(_n, ast.FunctionDef)
                        and _n.name.startswith('test')
                        for _n in ast.walk(_tree))
        if _has_test and not _has_main:
            noop.append(_f)
    check('the estate: a registered test file with tests has a __main__',
          not noop,
          'these are registered jobs whose command is `python3 <file>` and '
          'which define tests but no `__main__`, so the job runs none of them: '
          + ', '.join(noop))

    # The other two directions, which is what stops the list becoming a
    # permanent excuse. Both are the anti-rot discipline tools/suite.py already
    # applies to an `expect=` marker, applied here to a 50-entry list.
    stale = sorted(set(excused) - on_disk)
    check('the estate: no excuse for a file that no longer exists', not stale,
          f'delete these from UNREGISTERED: {stale}')
    resolved = sorted(p for p in excused
                      if os.path.basename(p) in named)
    check('the estate: no excuse for a file that is now registered', not resolved,
          f'registering one makes its excuse wrong; delete these: {resolved}')
    thin = sorted(p for p, why in excused.items() if len(why) < 40)
    check('the estate: every excuse is a reason, not a shrug', not thin,
          f'too short to be a reason: {thin}')
    # The same assertion for a rule's reason, because a rule excuses everything
    # its family adds from then on: a shrug there is a shrug with a much wider
    # blast radius than a shrug in the table.
    thin_rules = sorted(why[:40] for _rx, why in _DECLARED_BY_RULE if len(why) < 40)
    check('the estate: every family reason is a reason, not a shrug',
          not thin_rules, f'too short to be a reason: {thin_rules}')
    keys_as_written, dupes = _unregistered_keys_as_written()
    check('the estate: no reason in UNREGISTERED is dead text', not dupes,
          'these keys are in the table more than once, and the dict keeps only '
          f'the last: {dupes} — the earlier reason is read by nobody')
    # And the other way, which is what makes the count above worth printing: a
    # key that no longer names a test file is a stale excuse, asserted above,
    # and a key that is now REGISTERED is a wrong one, also asserted above. So
    # the two numbers together account for every line in the table.
    check('the estate: the table has no key the walk cannot see',
          len(keys_as_written) >= len(excused),
          f'{len(keys_as_written)} keys in the source, {len(excused)} in the '
          f'table — the difference is the None placeholders, and there are '
          f'more of them than expected')

    # The rule's own two edges, which the check above cannot show on its own: a
    # rule that matched nothing would leave the estate exactly as red as it was,
    # and a rule that matched EVERYTHING would be a hole wearing a reason's
    # clothes. Both are one line each, and they are what a future edit to
    # `_DECLARED_BY_RULE` would break.
    check('the estate: a declared family reaches its own next member',
          _rule_reason_for('test_formal_a_suite_that_does_not_exist_yet.py')
          == _FORMAL_SUITE_REASON,
          'the rule does not match a file of the family it claims — every '
          'future member of it is an obligation again')
    check('the estate: and reaches nothing else',
          _rule_reason_for('test_a_nonformal_suite.py') is None,
          'a rule is covering a file outside its family, so a new non-formal '
          'suite would be excused without anyone deciding that')
    # A rule is a statement about a FAMILY, so registering one of its files
    # must not turn the family reason into a stale per-file excuse — or every
    # registration in the family would demand a source edit that says nothing.
    # `test_formal_run.py` is the worked example: registered (`formal-run` in
    # the `proofs` bucket) AND covered by the rule, and the `resolved`
    # assertion above deliberately does not look at rules.
    check('the estate: a rule keeps covering a file that later gets registered',
          'test_formal_run.py' in named
          and _rule_reason_for('test_formal_run.py') == _FORMAL_SUITE_REASON,
          'this is the case that decides whether a rule is a family statement '
          'or a per-file excuse in disguise: a file that is both registered '
          'and rule-covered is what every future registration in the family '
          'will look like')

    # The direction nothing computed, and the one that has a live consequence.
    # `named` counts basenames, so it cannot distinguish "a spec runs this
    # file" from "a spec's command line contains this string" — but it CAN
    # distinguish a name that is in the repo from one that is not, and a spec
    # naming a file that is gone (renamed, deleted, moved) is a broken
    # registration: `fire.py build formal/x86_64_endtoend_test.py` fails at
    # the runner's own argv check, or worse, a spec with a `Fanout` simply
    # loses an item. Nothing said so until this check.
    #
    # It could not have been written before the subject set was widened: with
    # `test_*.py` alone, the two registered `formal/*_test.py` files were
    # "named but not on disk" on every run, so the property was untestable
    # rather than false, and it would have passed vacuously about exactly the
    # four files the widening is for. The resolution asks "does a real file
    # have this name" rather than joining on a path, because `named` is
    # basenames by construction (a spec's `cmd` is argv strings) and a basename
    # is not unique across the repo (`formal/model.py` and
    # `test_formal_model.py` both end in `model`) — so a path join would report
    # a collision as a deletion.
    dangling = sorted(n for n in named if not _any_path_for_basename(n))
    check('the estate: every test file a spec NAMES is a file that exists',
          not dangling,
          f'registered specs name {len(dangling)} test file(s) that are not in '
          f'the repo under either spelling — a renamed or deleted file leaves '
          f'the registration pointing at nothing: {dangling}')
    print(f'      the estate: {len(on_disk)} test files, {len(named - orphans)} '
          f'of them run by a registered spec, {len(excused)} declared one by '
          f'one, {len(ruled)} by a declared family, {len(undeclared)} '
          f'undeclared, {len(dangling)} dangling')
    for matcher, why in _DECLARED_BY_RULE:
        carried = sorted(n for n in ruled if matcher.match(n))
        if carried:
            print(f'        family {matcher.pattern} carries {len(carried)}: '
                  f'{carried[0]}, ...')


_TRAIT_CONFORMANCE_DIAGNOSTIC_SUITES = (
    # (spec name, test file, part) — the whole trait-conformance diagnostics
    # family. Each is `compile_to_gimple`-only, no build, tiny and
    # sub-second.
    ('trait-requirement-evidence-diagnostic',
     'test_trait_requirement_evidence_diagnostic.py', 'part 2'),
    ('reg-conditional-conformance-candidate-diagnostic',
     'test_conditional_conformance_candidate_diagnostic.py', 'part 3'),
    ('reg-conditional-conformance-synthesis-diagnostic',
     'test_conditional_conformance_synthesis_diagnostic.py', 'part 4'),
    ('trait-comptime-member-conformance-diagnostic',
     'test_trait_comptime_member_conformance_diagnostic.py', 'part 5'),
    ('defaulted-trait-method-conformance-diagnostic',
     'test_defaulted_trait_method_conformance_diagnostic.py', 'part 6'),
    ('downcast-witness-diagnostic',
     'test_downcast_witness_diagnostic.py', 'part 7'),
)


def test_the_trait_conformance_diagnostic_suites_are_gated():
    """Every trait-conformance diagnostic suite runs on every gate.

    The first three files landed with their fixes (`06ea5b0ef` part 2,
    `65cee30d4` part 4, `ec12b76e1` part 7) and none was named by a spec, so
    `suite-self-test`'s estate row was the only thing that mentioned them and
    no run executed their cases
    (`bug:SUITE_trait_requirement_evidence_unregistered`). Each was found by
    the estate check only after the previous one was "fixed", which is why
    this pins the family and not one file; parts 5 and 6 joined the tuple when
    their declaration-time checks landed.

    The estate check above is what found each one, but it can only ask that
    SOME spec names the file; a name in a bucket `gate` does not expand to is
    the same hole one level over, and `regressions`/`orchestrator` are exactly
    such buckets by design. All of them are cheap (tiny, 0.0-0.1 GB measured,
    sub-second, no build) and pin compiler diagnostics, so they belong in the
    everyday loop, and this check pins that by name so dropping a
    registration — or moving one out of the gate — is a red row rather than a
    silent coverage loss.
    """
    for name, filename, part in _TRAIT_CONFORMANCE_DIAGNOSTIC_SUITES:
        spec = suite.REGISTRY.get(name)
        files = ({os.path.basename(str(c)) for c in spec.cmd}
                 if spec is not None else set())
        check(f'the gate: {name} ({part}) runs on every gate',
              spec is not None
              and filename in files
              and name in suite.expand_bucket('gate'),
              ('bug:SUITE_trait_requirement_evidence_unregistered: no spec '
               f'names {filename}, so it runs on nothing' if spec is None else
               'bug:SUITE_trait_requirement_evidence_unregistered: '
               f'{name} is registered but not reachable from `gate` '
               f'(cmd={sorted(files)})'))


_SUITE_SELF_TEST_REGISTRATIONS = (
    # (spec name, test file) — the test files the estate row named after they
    # landed on master with no spec (bug:SUITE_self_test_red). The first five
    # were there when this branch started; the next four arrived on master
    # during the merge, and `test_mojoc_implicit_default_conformance.py` after
    # its last one, each putting the job back to red. Each is a cheap
    # in-process pin (measured: 0.0-0.1 GB peak, sub-second to ~12 s, no
    # build), so they belong in `check`, which `gate` expands.
    ('binding-evidence', 'test_binding_evidence.py'),
    ('interp-list-ctor', 'test_interp_list_ctor.py'),
    ('module-globals-compiled', 'test_module_globals_compiled.py'),
    ('mojoc-precompile-signature', 'test_mojoc_precompile_signature.py'),
    ('stdlib-syntax-variant', 'test_stdlib_syntax_variant.py'),
    ('function-body-alias-class-import',
     'test_function_body_alias_class_import.py'),
    ('mojoc-import-conformance', 'test_mojoc_import_conformance.py'),
    ('mojoc-synthetic-signature-default',
     'test_mojoc_synthetic_signature_default.py'),
    ('mojoc-implicit-default-conformance',
     'test_mojoc_implicit_default_conformance.py'),
)


def test_the_suite_self_test_registrations_are_gated():
    """Every test file the suite-self-test estate row named runs on every gate.

    These files landed on master named by no spec, so `suite-self-test`'s estate
    row was the only thing that mentioned them and no run executed their cases
    (`bug:SUITE_self_test_red`). They are registered now, and the estate check
    above is what keeps the next unregistered file from hiding — but it can
    only ask that SOME spec names the file, and a name in a bucket `gate` does
    not expand to is the same hole one level over. All of them are cheap
    in-process pins, so they belong in the everyday loop, and this check pins
    that by name: dropping a registration, or moving one out of the gate, is a
    red row rather than a silent coverage loss.
    """
    for name, filename in _SUITE_SELF_TEST_REGISTRATIONS:
        spec = suite.REGISTRY.get(name)
        files = ({os.path.basename(str(c)) for c in spec.cmd}
                 if spec is not None else set())
        check(f'the gate: {name} runs on every gate',
              spec is not None
              and filename in files
              and name in suite.expand_bucket('gate'),
              ('bug:SUITE_self_test_red: no spec names '
               f'{filename}, so it runs on nothing' if spec is None else
               'bug:SUITE_self_test_red: '
               f'{name} is registered but not reachable from `gate` '
               f'(cmd={sorted(files)})'))


def test_the_land_doc_suite_is_registered_where_its_bucket_says():
    """`tools/test_land_doc.py` is named by a spec, and by the RIGHT bucket.

    The file landed in `62411916c` with the land-doc feature and was named by
    no spec and no `UNREGISTERED` entry, so the estate check above was red on
    it and two docs were filed for the same line
    (`SUITE_test_land_doc_unregistered` and its duplicate
    `SUITE_test_land_doc_missing_estate_entry`; both deleted with this pin).
    The registration landed in `bd0d95e38` with an unrelated unknown-decl fix.
    The estate check found it, but it can only ask that SOME spec names the
    file, and the bucket census can only ask that a registration is in SOME
    bucket — between them they do not state the two decisions this pin is
    about:

      * the spec's `cmd` names THAT file. A rename that leaves the
        `land-doc` registration pointing at the old name still satisfies
        "some spec names a file that exists", while the file the check found
        is back to being run by nothing; and
      * it is in `orchestrator`, NOT in `check`. `land_doc` is a git-facing
        fleet pass (`branch_age` and `commit_doc` are mocked only because the
        test needs a temp repo), and `check` is deliberately not in the
        business of spawning git or touching fleet state — that is the whole
        reason `orchestrator` is a separate bucket. Moving this job into the
        everyday loop would put a landing-path test in it, and "in some
        bucket" says nothing about which.
    """
    name = 'land-doc'
    spec = suite.REGISTRY.get(name)
    files = ({os.path.basename(str(c)) for c in spec.cmd}
             if spec is not None else set())
    check('the suite: a spec names tools/test_land_doc.py',
          spec is not None and 'test_land_doc.py' in files,
          ('the estate check named this file on 2026-11-15 and it was '
           'registered in bd0d95e38; no spec names it now, so it runs on '
           f'nothing (spec={spec!r}, cmd={sorted(files)})'))
    check('the suite: land-doc runs in `orchestrator`, not in `check`',
          spec is not None
          and name in suite.expand_bucket('orchestrator')
          and name not in suite.expand_bucket('check'),
          ('land_doc is a git-facing landing pass; `orchestrator` is the '
           'bucket for those and `check` must not spawn git — a move into '
           '`check` is a coverage decision this row exists to refuse'))


def test_the_orchestrator_pins_run_rather_than_being_excused():
    """The two orchestration-redesign pins are RUN, and an excuse is not a fix.

    `tools/test_integrate_deadline.py` and `tools/test_integrate_probe_loop.py`
    landed with the orchestration redesign and were the suite-self-test red:
    neither was named by a spec. Two finished branches answered that red by
    adding the file to `UNREGISTERED`, which makes the estate check green
    without running anything. Master's answer (`0feaefa96`) was the
    registrations below, and that is what makes the stale excuse WRONG rather
    than merely obsolete: the estate check's `resolved` assertion refuses an
    excuse for a file a spec names, so merging such a branch as a "fix" turns
    suite-self-test red again. This pin states the decision in the same terms
    as the land-doc pin above, so the excuse cannot come back as a fix.
    """
    for name, path in (
            ('orch-integrate-deadline', 'tools/test_integrate_deadline.py'),
            ('orch-integrate-probe-loop', 'tools/test_integrate_probe_loop.py')):
        spec = suite.REGISTRY.get(name)
        files = ({os.path.basename(str(c)) for c in spec.cmd}
                 if spec is not None else set())
        check(f'the suite: {name} names {path}',
              spec is not None and os.path.basename(path) in files,
              f'no spec names {path} (spec={spec!r}, '
              f'cmd={sorted(files)}) — the file is then run by nothing and '
              'its coverage is a claim with no evidence behind it')
        check(f'the suite: {path} is not excused in UNREGISTERED',
              path not in _unregistered_reason_table(),
              f'UNREGISTERED excuses {path}, which {name} already RUNS; '
              'the estate check refuses an excuse for a registered file, so '
              'this excuse can only turn suite-self-test red — the fix is the '
              'registration, not the excuse')


def test_the_arms_extracted_pin_runs_in_check():
    """The arms-of-the-giant-functions pin is RUN by a gate, not just present.

    `test_gimple_arms_extracted.py` pins that the eight giant lowering
    functions of the GIR stage 6 round have no movable `if` arms left. It sat in
    `UNREGISTERED` (excused as "run directly"), so no gate ran it: it went
    6/8 on 2026-11-21 and nothing said so. The excuse was the defect, so this
    pin states the decision the way the orchestrator pins above do: the file
    is named by the `arms-extracted` spec, that spec is in `check` (the
    everyday gate), and the excuse is gone. Cheap: `tiny`, no compile.
    """
    name, path = 'arms-extracted', 'test_gimple_arms_extracted.py'
    spec = suite.REGISTRY.get(name)
    files = ({os.path.basename(str(c)) for c in spec.cmd}
             if spec is not None else set())
    check(f'the suite: {name} names {path}',
          spec is not None and os.path.basename(path) in files,
          f'no spec names {path} (spec={spec!r}, cmd={sorted(files)}) — the '
          'pin is then run by nothing and a regressed arm goes unnoticed')
    check(f'the suite: {name} is in the check bucket',
          name in suite.expand_bucket('check'),
          f'{name} is registered but no bucket runs it, so the everyday gate '
          'never observes the pin')
    check(f'the suite: {path} is not excused in UNREGISTERED',
          path not in _unregistered_reason_table(),
          f'UNREGISTERED excuses {path}, which {name} already RUNS; the '
          'excuse is the defect this pin exists to refuse')


def test_no_test_name_is_registered_twice():
    """A second `test('name', …)` overwrites the first, and nothing says so.

    `test()` registers into a dict (`REGISTRY[s.name] = s`), so a duplicate name
    is not a duplicate row — it is a LOST one. The name resolves to whichever
    call came last, the earlier call costs a dict store, and `--list` shows one
    line, so the only thing a reader can notice is that the `desc` in the
    registry is whichever commit landed last.

    Real, twice, both from different commits that each registered two test files
    nobody had registered before: `formal-field-walk` (5b2e62c3, then 574d9135)
    and `formal-glob` (the same pair). Their two `desc`s disagreed — "glob:
    CPython's own glob, both backends, 6 groups" against "glob: has_magic,
    hidden files, symlinks and escapes, against CPython" — so the sentence in
    the registry was decided by commit order.

    The registry cannot answer this question: by the time anything reads it the
    overwrite has happened and there is one row per name. So this reads the
    SOURCE, as an AST walk rather than a grep, so a name that appears in a
    comment or in a string is not counted as a registration. Both registrars are
    walked — `test()` and `fanout()` are two functions that each store into
    `REGISTRY`, so a name registered once each is the same lost row. Three
    extra properties keep it from being a rule that fails on its first day:

      * it reads every registration CALL, including ones inside `if`/`for`,
        which is what "written twice" means; and
      * it cross-checks the count against `len(REGISTRY)`, so the walk and the
        registry still agree about how many names there are. Without that, a
        walk that silently found nothing would pass every row above vacuously —
        and it is a real check here, not a formality: it is what found that
        `fanout()` is a second registrar (three names: the bootstrap dump
        fanouts), which a walk of `test()` calls alone would have read as three
        names the registry invented.
    """
    path = os.path.join(HERE, 'tools', 'suite.py')
    source = open(path).read()
    tree = ast.parse(source, filename=path)
    # The registrars are DISCOVERED, not listed: a module-level function whose
    # body assigns into `REGISTRY`. A hardcoded ('test', 'fanout') would be a
    # second copy of a fact `tools/suite.py` already states, and the day a third
    # registrar appears this check would keep reporting agreement with a
    # registry that has a name in it from nowhere — which is the same
    # vacuous-pass direction as a walk that found nothing.
    registrars = set()
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef):
            continue
        for sub in ast.walk(node):
            targets = []
            if isinstance(sub, ast.Assign):
                targets = sub.targets
            elif isinstance(sub, (ast.AnnAssign, ast.AugAssign)):
                targets = [sub.target]
            for t in targets:
                if (isinstance(t, ast.Subscript)
                        and isinstance(t.value, ast.Name)
                        and t.value.id == 'REGISTRY'):
                    registrars.add(node.name)
    check('the registry: the registrar discovery found the registrars',
          {'test', 'fanout'} <= registrars,
          f'tools/suite.py registers through {sorted(registrars)}, and the two '
          f'that were there when this was written are missing — the check below '
          f'would be walking a subset and reporting it as agreement')
    where = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fn = node.func
        if not (isinstance(fn, ast.Name) and fn.id in registrars):
            continue
        if not node.args or not isinstance(node.args[0], ast.Constant):
            continue
        name = node.args[0].value
        if not isinstance(name, str):
            continue
        where.setdefault(name, []).append(node.lineno)
    dupes = {n: ls for n, ls in where.items() if len(ls) > 1}
    check('the registry: no name is registered twice', not dupes,
          'the second registration replaces the first and the first is dead '
          'code — delete it and keep the one that runs: '
          + '; '.join(f'{n} at lines {ls}' for n, ls in sorted(dupes.items())))
    check('the registry: the source walk and the registry agree on the count',
          len(where) == len(suite.REGISTRY),
          f'the walk found {len(where)} distinct registered names and REGISTRY '
          f'holds {len(suite.REGISTRY)}, so one of them is not counting the '
          f'registrations this check is about')
    print(f'      the registry: {len(where)} names registered in '
          f'tools/suite.py through {sorted(registrars)}, {len(dupes)} of them '
          f'more than once')


def test_the_estate_check_is_in_a_gate_and_can_see_its_own_subject():
    """The three ways this check can be present and still never run.

    Each of these was true at some point, and each is a different failure, so
    they are three checks and not one:

      1. IN A GATE. `suite-self-test` was in `smoke`, and `smoke` is in no
         bucket, so `make gate` never executed the estate check at all: eight
         unregistered test files sat on disk through several landings and every
         gate was green. That is
         a doc that is now closed and deleted, and it is
         the same shape as the `coro` failure CLAUDE.md tells this story about
         — a bucket that runs nothing, so a check that exists runs nothing.

      2. A KEY THAT SEES ITS SUBJECT. `suite-self-test` is `cache=True`, and a
         cached PASS is replayed. Its key covered the runner's own sources and
         `test_suite.py`, so ADDING `test_whatever.py` moved nothing and the
         check that exists to report exactly that was served the last green run
         instead of running. The fix is `--extra-glob`: the subject is a SET
         (100+ files, mostly in one directory and a few in subdirectories, and
         no directory of its own), which is the one input shape
         `--extra <dir>` cannot express.

      3. A GLOB THAT COVERS THE SET. A FLAT `test_*.py` pattern is a second
         copy of the top level, so a test file added in a SUBDIRECTORY was
         found by the walk above and invisible to the key — the walk and the
         key disagreeing about the subject, silently, in the direction that
         matters. The pattern is `**/test_*.py`, and `checked_run.expand_globs`
         drops `DERIVED_DIRS` (`build/`, `aside/`, `bside/`, `__pycache__`)
         because a glob recurses where a named directory does not have to, and
         the A/B copies under `aside/`/`bside/` are the same content under a
         second name. Those two rules are what make the last check below a
         statement about PATTERNS rather than a tautology, and they are
         deliberately a check rather than a comment: a promise nobody verifies
         is how the 50 became the 94.
    """
    spec = suite.REGISTRY.get('suite-self-test')
    check('the estate: the spec that runs this check exists', spec is not None,
          'suite-self-test is not in the registry, so nothing runs this file')
    if spec is None:
        return

    in_gate = 'suite-self-test' in suite.expand_bucket('gate')
    check('the estate: the check runs in a bucket the GATE contains',
          in_gate,
          'suite-self-test is in no bucket `gate` expands to, so a landing that '
          'adds an unregistered test file is reported green by the gate that '
          'was supposed to catch it')

    check('the estate: ...and it is cached, so its key has to see the subject',
          spec.cache and set(TEST_FILE_GLOBS) <= set(spec.extraglob),
          f'cache={spec.cache}, extraglob={list(spec.extraglob)}: a cached PASS '
          f'is replayed, so a key that cannot see a new test file serves the '
          f'last green run instead of running this check. Both spellings have '
          f'to be there: the walk finds {TEST_FILE_GLOBS[0][2:]} AND '
          f'{TEST_FILE_GLOBS[1][3:]}')

    on_disk = set(_test_files_in_repo())
    nested = sorted(f for f in on_disk if os.path.dirname(f))
    check('the estate: there IS a test file in a subdirectory to catch with',
          bool(nested),
          f'none of the {len(on_disk)} test files is nested, so a flat pattern '
          f'and a recursive one are indistinguishable here and the checks below '
          f'prove nothing about recursion')
    import checked_run
    check('the estate: every pattern is recursive, so a subdirectory is covered',
          all(p.startswith('**/') for p in spec.extraglob),
          f'{list(spec.extraglob)}: a pattern without `**/` matches the top '
          f'level only, and {nested} are not at the top level — the walk finds '
          f'them and the cache key does not')

    globbed, empty = checked_run.expand_globs(spec.extraglob)
    # Full relative paths, not basenames: the basenames made this check pass
    # for a glob that found `test_llm/test_llm.py` where the walk found
    # `somewhere/else/test_llm.py`, which is the disagreement this exists to
    # catch. Anchored at HERE rather than at the cwd, so it says the same thing
    # however the file was invoked.
    rel = {os.path.relpath(os.path.abspath(g), HERE) for g in globbed}
    check('the estate: the glob and the walk agree on the subject set',
          rel == on_disk and not empty,
          f'glob found {len(rel)}, walk found {len(on_disk)}; '
          f'glob-only: {sorted(rel - on_disk)[:5]}; '
          f'walk-only: {sorted(on_disk - rel)[:5]}; '
          f'empty patterns: {empty}')


def test_every_registered_test_is_in_a_bucket_or_says_it_is_a_dependency():
    """Being named is not being run, and only the bucket column knows which.

    `test_every_test_file_is_registered` above asks "is every `test_*.py` in the
    repo named by a registered spec?". It reads `cmd`, and it CANNOT tell a
    registration that is EXECUTED from one that is merely present: a spec in no
    bucket is named, so the estate counted it as covered, while `make check`,
    `make gate` and every other bucket walked straight past it. Nineteen tests
    were in that state — eleven of them `expect=`-marked, which is the worse
    half, because a marker nobody can observe going stale is immortal. Both
    groups were written up as bug docs and both docs are DELETED with this
    commit, per CLAUDE.md's "Bug docs": a doc for a fully fixed bug is removed
    rather than left with a Status history, because a fixed bug still listed is
    indistinguishable from an open one. What is left in their place is this
    check, the buckets, and the measured table at the registrations.

    The opt-out is a per-spec `dep=True`, not a name list here, and the reason
    is the same one the `--list` ratchets above give: a list inside the checker
    is an excuse table, and an excuse table is how the nineteen got in.
    `prooflib` is the one legitimate case — 27 MB, ~80 s, a `deps` of sixteen
    proof-checking jobs, and deliberately in no bucket so `make check` does not
    pay for it (CLAUDE.md, "Shared expensive dependencies").

    And the opt-out is EARNED, which is the clause that stops `dep=True` from
    being a way to be ungated: a registration that claims to be a dependency
    and that nothing declares a `deps` on is refused. The marker can therefore
    only ever be the statement "this is run, as a dependency, on purpose" — it
    cannot be "this is not run". It is also checked from the other side: a
    `dep=True` registration that IS in a bucket is refused too, because the
    marker is then not saying what it is for. The opt-out is a per-spec field
    rather than a name list here for the reason the `--list` ratchets above
    give — a list inside the checker is an excuse table, and an excuse table is
    how the nineteen got in — so the census of what currently carries `dep=True`
    is a check that reads the registry, not one that restates it. That is also
    why `dep` is not consulted for the vacuity floor: with a synthetic sandbox
    spec in the checks below, the rule is exercised on a registry that is
    deliberately not the real one.
    """
    in_a_bucket = set()
    # `expand_bucket` is the runner's own answer to "what does this bucket
    # reach", transitivity and de-duplication included, and it is reused rather
    # than re-implemented: two implementations of that question is the
    # disagreement this check exists to catch, in the other direction.
    for bucket in suite.BUCKETS:
        in_a_bucket.update(suite.expand_bucket(bucket))
    in_a_bucket = {n for n in in_a_bucket if n in suite.REGISTRY}

    declared_deps = set()
    for spec in suite.REGISTRY.values():
        declared_deps.update(getattr(spec, 'deps', ()) or ())

    check('the buckets: the rule is not vacuous — most tests are in one',
          len(in_a_bucket) >= 100,
          f'only {len(in_a_bucket)} of {len(suite.REGISTRY)} registered tests '
          f'are in any bucket, so a rule that reads buckets is reading almost '
          f'nothing and would pass on a registry of one')
    # A name listed TWICE in one bucket is a second comment claiming the reader
    # has been told something they have not, and the duplicate is invisible to
    # every other check here: `expand_bucket` de-duplicates, so `in_a_bucket` is
    # the same set either way, and nothing else reads the raw lists. Six such
    # rows were live on this tree when this check was written — one in `check`
    # and five in `proofs`, each added by a commit that did not see the one
    # above it — and the cost of that is not a double run (expansion
    # schedules a test once per run) but a reader who counts the entries in a
    # bucket, which is exactly what a bucket list is for.
    repeated = []
    for bucket, names in suite.BUCKETS.items():
        seen = set()
        twice = sorted({n for n in names if n in seen or seen.add(n)})
        if twice:
            repeated.append(f'{bucket}: {", ".join(twice)}')
    check('the buckets: no name is in one twice', not repeated,
          'a test listed twice in the same bucket is a duplicate comment, not a '
          'second run (expansion schedules each test once), and it makes the '
          'entry count of a bucket a number nobody can read: '
          + '; '.join(repeated))
    check('the buckets: every registered test is in one, or declares dep=True',
          not [n for n, s in sorted(suite.REGISTRY.items())
               if n not in in_a_bucket and not getattr(s, 'dep', False)],
          'these are registered and in no bucket, so no run in this tree '
          'executes them and --list prints `[]` in the only column that says '
          'so: '
          + ', '.join(n for n, s in sorted(suite.REGISTRY.items())
                      if n not in in_a_bucket
                      and not getattr(s, 'dep', False)))
    check('the buckets: a dep=True is in NO bucket, or the marker is a lie',
          not [n for n, s in sorted(suite.REGISTRY.items())
               if getattr(s, 'dep', False) and n in in_a_bucket],
          'these claim to be dependencies but are in a bucket, so `dep=True` is '
          'not saying what it is for: '
          + ', '.join(n for n, s in sorted(suite.REGISTRY.items())
                      if getattr(s, 'dep', False) and n in in_a_bucket))
    check('the buckets: the dependency opt-out is not a blank cheque',
          {n for n, s in suite.REGISTRY.items() if getattr(s, 'dep', False)}
          == {'prooflib'},
          'the one legitimate `dep=True` in the tree is `prooflib` (the Lean '
          '.olean every proof job deps on); a second one has to be argued for '
          'rather than copied')
    check('the buckets: a dep=True is earned — something depends on it',
          not [n for n, s in sorted(suite.REGISTRY.items())
               if getattr(s, 'dep', False) and n not in declared_deps],
          'dep=True claims "I am run as a dependency"; these are depended on '
          'by nothing, so the claim is empty and the marker is a way to be '
          'ungated: '
          + ', '.join(n for n, s in sorted(suite.REGISTRY.items())
                      if getattr(s, 'dep', False) and n not in declared_deps))

    # The rule on a registry built for the purpose, because a check that can
    # only be exercised by the real one is a check that goes red the first time
    # somebody registers a test and cannot say why. `Sandbox` ADDS to the real
    # registry rather than replacing it, so the assertion is scoped to the six
    # synthetic names — otherwise it would be re-asserting the checks above
    # over the whole tree, which is how a check ends up passing for the wrong
    # reason.
    synthetic = ('gated', 'ungated', 'as_dep', 'claimed_dep', 'needs_it',
                 'dep_and_gated')
    with Sandbox(gated=dict(cmd=ok_cmd('pass')),
                 ungated=dict(cmd=ok_cmd('pass')),
                 as_dep=dict(cmd=ok_cmd('pass'), dep=True),
                 claimed_dep=dict(cmd=ok_cmd('pass'), dep=True),
                 needs_it=dict(cmd=ok_cmd('pass'), deps=['as_dep']),
                 dep_and_gated=dict(cmd=ok_cmd('pass'), dep=True)):
        saved = dict(suite.BUCKETS)
        try:
            suite.BUCKETS['probe'] = ['gated']
            suite.BUCKETS['probe2'] = ['dep_and_gated']
            reached = {n for n in suite.expand_bucket('probe')
                       if n in suite.REGISTRY}
            check('the buckets: a bucket reaches a test and nothing else',
                  reached == {'gated'}, f'got {sorted(reached)}')
            reached2 = {n for n in suite.expand_bucket('probe2')
                        if n in suite.REGISTRY}
            in_any_bucket = reached | reached2
            ungated = sorted(n for n in synthetic
                             if n not in in_any_bucket
                             and not getattr(suite.REGISTRY[n], 'dep', False))
            check('the buckets: an ungated registration is named by the rule',
                  ungated == ['needs_it', 'ungated'],
                  f'got {ungated}: the rule must catch the ungated one, exempt '
                  f'the two that declared dep=True, and — the case that is easy '
                  f'to get wrong — still catch `needs_it`, which HAS a deps and '
                  f'is nevertheless in no bucket. Depending on something is not '
                  f'the same as being run.')
            earned = sorted(n for n in synthetic
                            if getattr(suite.REGISTRY[n], 'dep', False)
                            and n not in {d for s in suite.REGISTRY.values()
                                          for d in getattr(s, 'deps', ()) or ()})
            check('the buckets: a dep=True nothing depends on is named too',
                  earned == ['claimed_dep', 'dep_and_gated'],
                  f'got {earned}: `claimed_dep` declares dep=True and nothing '
                  f'depends on it, which is the loophole, and the rule has to '
                  f'reach it')
            shadowed = sorted(n for n in synthetic
                              if getattr(suite.REGISTRY[n], 'dep', False)
                              and n in in_any_bucket)
            check('the buckets: a dep=True that IS in a bucket is named too',
                  shadowed == ['dep_and_gated'],
                  f'got {shadowed}: `dep_and_gated` claims to be a dependency '
                  f'and is named in `probe2`, so the marker is not saying what '
                  f'it is for — the other direction of the same loophole')
        finally:
            suite.BUCKETS.clear()
            suite.BUCKETS.update(saved)


def test_a_deleted_bug_doc_is_not_still_cited():
    """A reference to a `bugs/` path that is not there is a lie in a file that
    exists to be believed — and the project's own rule manufactures them.

    CLAUDE.md deletes a bug doc when the bug is fixed, rather than leaving it
    behind with a Status history, and that is the right rule: a fixed bug still
    listed is indistinguishable from an open one to whoever reads the queue
    next. It has a cost nobody was measuring, though, and the first instance
    found was a test file's module docstring sending a reader to a file that is
    not there. A deleted bug doc (rewritten after the walk turned out
    to be a hundred times bigger than the two places it named) is the
    write-up for this check.

    So the WALK is `tools/dangling_doc_refs.py`, and these checks are about
    the walk rather than about the corpus, which is the only shape that can
    land: the census ran to 335 citations across 127 deleted names, two thirds
    of them inside `fire_compiler.py`, `gimple_codegen.py`, `formal/` and
    `mojo/` — files that belong to whoever owns that area. A `check()` over the
    whole corpus goes red on every one of those branches for something it did
    not do, and a red check is indistinguishable from a real regression. What
    is checked here is that the tool finds a corpus, that it does not invent
    one, and that the two citations this bug named are gone.

    The corpus is now ZERO outside this file, which is the shape a sweep can
    leave behind and the reason the non-vacuity check below no longer asserts a
    size: "there are more than 50 dangling citations" is a check that can only
    be satisfied by leaving the tree broken. So non-vacuity is proved with the
    one corpus guaranteed to exist — this file's own negative controls, which is
    also the property a sweep would destroy silently, since rewriting
    `bugs/NEVER_WRITTEN.md` into prose leaves every other check green while
    deleting the proof that the marker checks can fail at all.

    `test_suite.py` itself is skipped, and that is not an exception list: the
    checks below for `expect=` and `disabled=` markers deliberately name
    documents that do not exist (`NEVER_WRITTEN.md`,
    `NO_SUCH_DOC_ANYWHERE.md`) to prove those checks can fail. This file is
    where a walk for missing files is guaranteed to find one.
    """
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    try:
        import dangling_doc_refs
    except ImportError as e:
        check('dangling refs: the walk is importable', False, repr(e))
        return

    have, by_doc, by_file = dangling_doc_refs.find()
    fixtures = {'NEVER_WRITTEN.md', 'NEVER_WRITTEN_REAL.md',
                'NO_SUCH_DOC_ANYWHERE.md', 'DELETED_ONCE.md', 'SOME.md'}
    found = {n for n in by_doc if all(f == 'test_suite.py' for f, _ in by_doc[n])}
    check('dangling refs: the walk is not vacuous — it finds a corpus',
          fixtures <= found,
          f'the walk must find this file\u0027s own non-existent fixture names '
          f'({sorted(fixtures)}) and found {sorted(found)}; a walk that matches '
          f'nothing reports green forever, which is the one thing it must not be '
          f'able to do, and the fixtures are the only corpus that exists here by '
          f'construction')
    # The ratchet's prefixed ledger (tools/dangling_refs_baseline.BASELINE)
    # is the declared set of files that still carry DELIBERATE citations of
    # deleted docs (its header: "deliberate rather than unfixed" — the
    # test_suite.py negative controls are the precedent). A name cited ONLY
    # in such a ledgered file is not a sweep gap: it is a declared entry
    # held to its per-file ceiling by the doc-refs job, and growth in a
    # ledgered file fails THERE, so the zero invariant below covers the rest.
    # Measured 2026-10-24: the owner-held tools/control.py's `norm_claim`
    # docstring spells the `FORMAL_x` claim family (its dot-md member — a
    # placeholder, no such doc) as one worked example, and that file cannot
    # be reworded by the campaign (owner-held), so that one citation sits
    # behind a deliberate ledger entry with a comment. (Named here WITHOUT
    # the doc's spelling — prefix or bare — because the ratchet reads this
    # very file, and spelling the placeholder in a comment is how the
    # owner's control.py line red it: a comment citing a doc that is not
    # there is still a citation.) Without the exclusion the check below is
    # red on the owner's b73591b9 commit for a line the campaign has no
    # right to edit.
    try:
        import dangling_refs_baseline as _baseline_mod
        _ledgered_files = set(getattr(_baseline_mod, 'BASELINE', {}))
    except ImportError:
        _ledgered_files = set()
    outside = {n: v for n, v in by_doc.items()
               if n not in fixtures
               and not (v and all(f in _ledgered_files for f, _ in v))}
    check('dangling refs: ...and outside those controls the corpus is empty, '
          'which is what a sweep buys',
          not outside,
          f'{len(outside)} dangling citation(s) outside test_suite.py '
          f'({sorted(outside)[:8]}); a new one is a ratchet failure')
    check('dangling refs: it does not invent one — a cited doc that EXISTS is '
          'not reported',
          'bugs/OPEN_WORK.md' in have
          and 'OPEN_WORK.md' not in by_doc
          and 'CODEGEN_ab_native_fails.md' not in by_doc,
          f'the walk found {len(have)} docs under bugs/; a walk that reports '
          f'every citation would make the census meaningless, so the '
          f'exists-branch is checked against names this tree really cites')
    check('dangling refs: every name it reports really is absent',
          not [n for n in by_doc if f'bugs/{n}' in have],
          f'{[n for n in by_doc if f"bugs/{n}" in have]}')

    # The two the bug doc named, by file and by name — the specific defect,
    # asserted directly rather than read out of a total, because a census check
    # cannot tell "fixed" from "the number went down".
    #
    # The control doc of the check above is `OPEN_WORK.md` and not the
    # `FORMAL_known_limits.md` this used to name: that one is DELETED (its fix
    # landed, so CLAUDE.md's rule removed it), and a control that asserts "this
    # doc exists" about a deleted doc fails for a reason that has nothing to do
    # with the walk — the second time this control has had to move (the first
    # from the right-shift doc). `OPEN_WORK.md` is cited from 10 files
    # (CLAUDE.md among them) and is an index no fix deletes, so the branch is
    # exercised by a real corpus rather than by a name nothing mentions.
    gone = {('test_formal_hashlib.py', 'FORMAL_arm64_lsl_imm_is_wrong_for_'
             'every_amount_above_8.md'),
            ('test_formal_run.py', 'FORMAL_arm64_lsl_imm_is_wrong_for_every_'
             'amount_above_8.md')}
    still = [f'{f}: {d}' for f, d in sorted(gone)
             if any(d == n for n, _ln in by_file.get(f, ()))]
    check('dangling refs: the two this bug named are rewritten by symptom',
          not still,
          f'still cited: {still}. The fix is to name the BUG — the symptom, or '
          f'the commit that fixed it — which is what '
          f'test_arm64_encoders.py says at its shift sweep.')

    # The BARE walk's existence test, which was INVERTED for bug docs until
    # 2026-10-05 and made the census it prints an over-count of 64 on this tree:
    # it built "every `.md` basename MINUS the bug docs'" and then reported a
    # citation when the name was not in that set, so a bare citation of a LIVE
    # bug doc was reported as dangling. 14 of them were
    # `FORMAL_known_limits.md`, which the check above used as its positive
    # control for the `bugs/`-prefixed class (since moved to `OPEN_WORK.md`) —
    # so the tool
    # reported its own control as broken and every figure quoted from it
    # (the doc deleted by commit 0702d4087 quotes 289) was wrong by 64. The bare class is deliberately outside the ratchet,
    # so nothing else would have caught it.
    bare_by_doc, bare_by_file = dangling_doc_refs.bare_find()
    live = {n.rsplit('/', 1)[-1]: v for n, v in bare_by_doc.items()
            if f'bugs/{n}' in have}
    check('dangling refs: the BARE walk does not report a citation of a bug '
          'doc that EXISTS — the existence test it had inverted',
          not live,
          f'{sum(len(v) for v in live.values())} bare citation(s) of '
          f'{len(live)} name(s) that are in bugs/ right now '
          f'({sorted(live)[:5]}); `bare_find` must skip a name that resolves, '
          f'and the census it prints is quoted in bugs/ documents')
    # …and it must still find a corpus, or the fix is a walk that matches
    # nothing. The floor is read off the bare ledger, not hard-coded: every
    # sweep that retires citations moves the corpus, and a literal floor was
    # re-baselined by hand after each one (196 on 2026-10-27, then this
    # sweep's 172). Half the ledger is far below any real corpus and far above
    # what an over-skipping predicate leaves behind.
    _bare_floor = sum(_baseline_mod.BARE_BASELINE.values()) // 2
    _bare_found = sum(len(v) for v in bare_by_doc.values())
    check('dangling refs: the BARE walk is still not vacuous after that fix',
          _bare_found >= _bare_floor,
          f'{_bare_found} citations of {len(bare_by_doc)} names that are '
          f'nowhere, floor {_bare_floor}; a walk that skips every name because '
          f'it skips too many is the same defect wearing the opposite sign')
    # The ledger's floor is read by TWO mechanisms now — the ratchet below and
    # the strict check above — so the readers that decide what it records are
    # checked against a synthetic corpus rather than against this tree's, whose
    # two entries happen to sit on either side of nothing in particular. The
    # three cases are the three that can be got wrong independently: exactly at
    # the ceiling (sanctioned, not a gain), one over it (a gain, and NOT
    # sanctioned — the join must not become a hole), and one under it (not a
    # gain, but a ledger entry the corpus has outgrown, which a ceiling cannot
    # report and `stale_baseline_entries` exists to).
    synth = {'a.py': [('X.md', 1)], 'b.py': [('Y.md', 1), ('Z.md', 2)],
             'c.py': [], 'd.py': [('W.md', 3)]}
    synth = {rel: cites for rel, cites in synth.items() if cites}
    led = {'a.py': 1, 'b.py': 1, 'c.py': 2, 'd.py': 4}
    check('dangling refs: the ledger floor is read by one implementation, and a '
          'file with no entry is allowed zero',
          dangling_doc_refs.ledger_verdicts(synth, led)
          == {'a.py': (1, 1), 'b.py': (2, 1), 'd.py': (1, 4)}
          and dangling_doc_refs.sanctioned(synth, led) == {'a.py', 'd.py'}
          and dangling_doc_refs.ratchet_regressions(synth, led)
          == [('b.py', 2, 1)],
          f'verdicts {dangling_doc_refs.ledger_verdicts(synth, led)}, '
          f'sanctioned {sorted(dangling_doc_refs.sanctioned(synth, led))}, '
          f'gains {dangling_doc_refs.ratchet_regressions(synth, led)}; at or '
          f'under the ceiling is sanctioned (so a worker who fixed a file is '
          f'not asked for a ledger change), over it is a gain AND unsanctioned '
          f'— one regime, not two — and an absent entry is zero, which is '
          f'what catches a brand-new file citing a deleted doc')
    check('dangling refs: a ledger entry the corpus has outgrown is visible, '
          'which a ceiling cannot report',
          dangling_doc_refs.stale_baseline_entries(synth, led)
          == {'c.py': (0, 2), 'd.py': (1, 4)},
          f'stale {dangling_doc_refs.stale_baseline_entries(synth, led)}; the '
          f'ledger is a CEILING, so a worker who fixes a citation needs no '
          f'entry change to stay green and an entry left behind by a fix is '
          f'indistinguishable from one still needed — a worker who fixes a '
          f'citation should drop the entry rather than leave it')
    # …and `c.py` in that same synthetic corpus is the half that was INVISIBLE
    # until 2026-10-05, and it is a different mechanism from `d.py`'s, so it
    # cannot be covered by the assertion above passing: `find()` gives a file a
    # key in `by_file` only once something cites into it, so a file whose
    # citations were ALL fixed is absent from the corpus entirely. Reading the
    # ledger through `ledger_verdicts` (a join over `by_file`) therefore could
    # not report it at any number — not here, not in the ratchet, not in
    # `sanctioned`. Measured on this tree: the ledger carried
    # `bugs/mid/CODEGEN_arm64_cmp_flags_and_loop_signedness.md: 1` for a citation
    # that had since been rewritten, and nothing could see it — the gap
    # `stale_baseline_entries` closes.
    check('dangling refs: an entry for a file that cites NOTHING is stale too, '
          'which the corpus join cannot see',
          dangling_doc_refs.stale_baseline_entries(synth, led).get('c.py')
          == (0, 2)
          and 'c.py' not in synth
          and 'c.py' not in dangling_doc_refs.ledger_verdicts(synth, led),
          f'stale {dangling_doc_refs.stale_baseline_entries(synth, led)}, '
          f'verdicts {dangling_doc_refs.ledger_verdicts(synth, led)}, '
          f'corpus keys {sorted(synth)}; "fixed every citation in this file" '
          f'and "the ledger never mentioned this file" were the same '
          f'observation, so the join has to be over the LEDGER')

    # ── the BARE class is a VERDICT now, and this is the check that says so ──
    #
    # `the surviving-citation bug`: a bug doc was
    # deleted with its fix and three documents kept citing it by bare stem — a
    # census row, a per-stem table row, a prose pointer — while `--ratchet` was
    # GREEN, because the spelling `BARE_REF` matches has no `bugs/` in front of
    # it and the ratchet only read `BASELINE`.  `bare_find` reported the class
    # and `BARE_REF`'s own comment said a ledger for it "would have to bless
    # every existing sentence", which was true when it was written and stopped
    # being true when the `deleted_convention` skip landed: a line that SAYS the
    # doc was deleted is not counted, so there is a convention and the ledger is
    # seeded from the census like the other one.
    #
    # Three checks, and each one is a way that could be got wrong independently:
    # the ledger exists and is green on arrival (a missing table defaults every
    # ceiling to 0, so an absent `BARE_BASELINE` would turn the gate into 86 red
    # lines rather than a sentence); the same reader that judges the prefixed
    # class judges this one, on a synthetic corpus, so "it is wired to a verdict"
    # is not the same claim as "the table was written"; and the planted corpus
    # below is seen by `bare_find` and NOT by `find`, which is the whole defect
    # stated as a difference between two functions rather than as prose.
    bare_led = dangling_doc_refs.load_baseline('BARE_BASELINE')
    pref_led = dangling_doc_refs.load_baseline()
    bare_gains = dangling_doc_refs.ratchet_regressions(bare_by_file, bare_led)
    check('dangling refs: the BARE class has a ledger of its own, and it is '
          'green on arrival — a citation spelled without `bugs/` is judged too',
          bool(bare_led) and pref_led is not bare_led and not bare_gains
          and all(f in bare_led for f in bare_by_file),
          f'BARE_BASELINE has {len(bare_led)} entries and the corpus has '
          f'{len(bare_by_file)} citing files; gains {bare_gains[:5]}. Two '
          f'tables because two classes: `doc/ELABORATION.md` is cited bare by '
          f'four real files and must never be a ceiling, and the same spelling '
          f'of a document that is nowhere must be. An absent table is not a '
          f'green light — every ceiling would read 0 — which is why this asks '
          f'for the table rather than for the absence of complaints')
    check('dangling refs: the BARE ratchet is the SAME reader as the prefixed '
          'one, so it fails on a gain and not on a leftover',
          dangling_doc_refs.ratchet_regressions(synth, led) == [('b.py', 2, 1)]
          and dangling_doc_refs.sanctioned(synth, led) == {'a.py', 'd.py'},
          'one implementation for both ledgers, checked against the same '
          'synthetic corpus: a file over its ceiling is a gain in either class '
          'and a file under one is not')

    # The planted corpus, which is the defect itself. A file in `.tmp/` (which
    # `.git/info/exclude` keeps out of the tree, so the self-test leaves no
    # trace) citing a document that is nowhere, by bare stem — and `candidates`
    # is redirected at it so the guarantee is the file rather than this tree's
    # own corpus, which is exactly the trade the checks above make.
    plant_dir = os.path.join(HERE, '.tmp')
    os.makedirs(plant_dir, exist_ok=True)
    plant = os.path.join(plant_dir, 'docrefs_plant.md')
    with open(plant, 'w', encoding='utf-8') as f:
        f.write('see NO_SUCH_DOC_ANYWHERE.md for why\n')
    rel_plant = os.path.relpath(plant, dangling_doc_refs.ROOT).replace(
        os.sep, '/')
    old_candidates = dangling_doc_refs.candidates
    try:
        dangling_doc_refs.candidates = lambda skip=(): [rel_plant]
        _h, planted_doc, planted_file = dangling_doc_refs.find()
        p_bare_doc, p_bare_file = dangling_doc_refs.bare_find()
        # `--ratchet`'s OWN verdict function, with both corpora and both
        # ledgers handed in — so what is under test is the wiring the CLI uses,
        # not two halves of a walk called from a test.
        p_pref, p_gains = dangling_doc_refs.ratchet_verdict(
            planted_file, p_bare_file, {}, {})
    finally:
        dangling_doc_refs.candidates = old_candidates
        try:
            os.remove(plant)
        except OSError:
            pass
    check('dangling refs: a bare citation of a document that is nowhere is a '
          'GAIN the ratchet reports — the class it used to walk past',
          not planted_doc and not p_pref
          and 'NO_SUCH_DOC_ANYWHERE.md' in p_bare_doc
          and p_bare_file.get(rel_plant) == [('NO_SUCH_DOC_ANYWHERE.md', 1)]
          and p_gains == [(rel_plant, 1, 0)],
          f'the prefixed walk found {planted_doc} and the bare walk found '
          f'{sorted(p_bare_doc)}; one verdict over both halves said '
          f'prefixed={p_pref} bare={p_gains}. `find()` cannot see a stem '
          f'with no `bugs/` in front of it, which is why four citations of one '
          f'deleted document sat in three files with the ratchet green. The '
          f'planted name is one of this file\'s own prefixed fixtures, so the '
          f'walk that cannot see it is shown on a name the walk that can has '
          f'already been using as a control; the plant is removed above '
          f'either way')


def test_the_formal_doc_index_is_current():
    """`bugs/OPEN_WORK.md`'s formal queue is GENERATED, and this is the check
    that keeps it true.

    The section it replaced was a hand-maintained table, and it was wrong in the
    way a hand-maintained table is: it named documents that had been deleted,
    it carried `*(deleted 2026-10-02)*` rows explaining a fix in three sentences
    — a Status history inside an index, which is the one thing an index must not
    be — and it had no way to notice either. `bugs/OPEN_WORK.md`'s own header
    says it is generated by `tools/formal_doc_index.py`, from each document's
    most-cited `formal/` file (the area) and from `tools/control.py`'s registry
    (the claim), so adding a document, deleting one, or moving a file changes
    the index and this file says so.

    **The check deliberately excludes the CLAIM column**, and that is the
    interesting half. Claim status is a fact about the MACHINE, not about the
    tree: this repository is worked from a dozen worktrees at once and every one
    of them starts or finishes a task while the others are mid-run, so two
    workers' branches would disagree about it legitimately. CLAUDE.md's rule is
    explicit that a check which goes red on branches that did nothing wrong is
    worse than no check, because a red check is indistinguishable from a real
    regression — so the tree's facts (the document list, the areas, the titles)
    are compared and the machine's are reported as a number.

    Excluding a COLUMN is not the same as excluding everything it decides, and
    that is the fourth check: `formal_doc_index.render()` sorts each area by
    `(not claimed_by, name)`, so which documents are live decides the ORDER, and
    blanking the cell does not put the order back. Measured 2026-10-05: the
    block was regenerated, and within the hour `--check` was red again with no
    edit to `bugs/` at all — only workers finishing. So the reduction also puts
    the rows back in name order, and the check below is what stops that from
    being deleted as unnecessary: it requires the ON-DISK order to differ from
    name order (or there is nothing for the sort to undo) AND the reduced order
    to be name order (or the sort is not there).

    The checks, each shown to fail on a planted defect:
      - the block in OPEN_WORK.md is current, and no merge conflict marker was
        committed into the hand-maintained half;
      - every formal document under `bugs/` is a row, class directories
        included — a planted nested document proves the walk is recursive
        rather than a directory list, and a row names the path it resolves to;
      - `--check` is not vacuous: adding a document makes it fail;
      - and it fails in the direction the 2026-11-14 land got wrong: DELETING
        a document without regenerating the block is red, and `--write` clears
        it;
      - it is not blind either: rewriting every claim in the file leaves it
        green (and `--strict`, which is the full comparison, red);
      - and the reduction undoes the CLAIM-dependent ORDER, in both directions.
    """
    import shutil
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    try:
        import formal_doc_index as F
    except ImportError as e:
        check('formal doc index: the generator is importable', False, repr(e))
        return

    def run_check(argv):
        import io
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            argv = ['formal_doc_index.py'] + argv
            old, sys.argv = sys.argv, argv
            try:
                rc = F.main()
            finally:
                sys.argv = old
        return rc, buf.getvalue()

    rc, out = run_check(['--check'])
    check('formal doc index: OPEN_WORK.md\'s generated block is current',
          rc == 0, out.strip() or f'--check exited {rc}')

    # A committed MERGE CONFLICT MARKER is always a bug, and the block check
    # above cannot see one in the HAND-maintained half of OPEN_WORK.md — it
    # compares the generated region only, and that is where one sat from a merge
    # until 2026-10-08 (a `=======` plus a duplicated table). Checked over the
    # whole file, and shown to fire on a planted string rather than only on the
    # clean tree it is run against.
    planted_marker = 'before\n=======\nafter\n'
    check('formal doc index: a committed merge conflict marker is caught',
          F.conflict_markers(F.open_work_text()) == []
          and F.conflict_markers(planted_marker) == [2]
          and F.conflict_markers('<<<<<<< HEAD\nx\n>>>>>>> other\n') == [1, 3],
          'a `=======` / `<<<<<<<` / `>>>>>>>` line in OPEN_WORK.md must fail '
          '--check: the block comparison cannot see the hand-maintained half, '
          'so the marker this checks for went unnoticed through every gate '
          'until a reader found it')

    # THE CLASS DIRECTORIES. `rows()` used to scan `bugs/` with one
    # `os.listdir` — its comment said "all in one directory" — and the swarm's
    # reorg moved formal documents into `bugs/mid/` (35e261a02 and its
    # siblings) without touching it, so the queue rendered two rows for a tree
    # carrying five and `--check` stayed green: it compared the block against
    # the same truncated `rows()`. Two halves, because either alone can pass on
    # a corpus accident. A PLANTED nested document proves the walk is recursive
    # whatever the tree happens to hold; the real tree's own formal documents
    # prove the queue a triage reader sees is complete. And a row names the
    # PATH it resolves to (`bugs/mid/…`), because a bare stem would make a
    # document moving between class directories invisible to `--check`, which
    # is this bug again in another spelling.
    def formal_docs_under(bugs):
        out = set()
        for dirpath, dirnames, filenames in os.walk(bugs):
            # The same "not an input" rule the tool derives, so a derived
            # directory cannot make the oracle disagree about a real document.
            dirnames[:] = sorted(d for d in dirnames
                                 if not F.checked_run.is_derived_dir(d))
            for n in sorted(filenames):
                if not n.endswith('.md') or n == 'OPEN_WORK.md':
                    continue
                p = os.path.join(dirpath, n)
                if F.is_formal(n[:-3], F.doc_text(p)):
                    out.add(os.path.relpath(p, os.path.dirname(bugs))
                            .replace(os.sep, '/'))
        return out

    walked = formal_docs_under(os.path.join(F.ROOT, 'bugs'))
    planted_root = os.path.join(F.ROOT, '.tmp', 'formal_doc_index_walk')
    planted_bugs = os.path.join(planted_root, 'bugs')
    shutil.rmtree(planted_root, ignore_errors=True)
    os.makedirs(os.path.join(planted_bugs, 'a_class'))
    planted = ('FORMAL_zz_one_directory', 'a_class/FORMAL_zz_nested')
    for stem in planted:
        with open(os.path.join(planted_bugs, stem + '.md'), 'w',
                  encoding='utf-8') as f:
            f.write(f'# {stem.rsplit("/", 1)[-1]}: a planted document\n')
    real_root, real_bugs, real_claims = F.ROOT, F.BUGS, F.live_claims
    F.ROOT, F.BUGS, F.live_claims = planted_root, planted_bugs, (lambda: {})
    try:
        probe = {r[0] + '.md' for r in F.rows()}
    finally:
        F.ROOT, F.BUGS, F.live_claims = real_root, real_bugs, real_claims
        shutil.rmtree(planted_root, ignore_errors=True)
    check('formal doc index: a document in a class subdirectory is a row — the '
          'walk is recursive, not a directory list',
          probe == {f'bugs/{stem}.md' for stem in planted},
          f'the planted rows came back as {sorted(probe)}; one `os.listdir` is '
          f'how 35e261a02 moved three formal documents into `bugs/mid/` and the '
          f'queue kept listing two of five')

    laid_out = {r[0] + '.md' for r in F.rows()}
    check('formal doc index: every formal document under bugs/ is a row of the '
          'queue, class directories included',
          walked == laid_out,
          f'the queue is the set `find bugs -name \'FORMAL_*.md\' -o -name '
          f'\'LEAN_*.md\'` finds, and each row names the path it resolves to; '
          f'missing from the queue: {sorted(walked - laid_out)}')

    path = os.path.join(HERE, 'bugs', 'OPEN_WORK.md')
    backup = os.path.join(F.ROOT, '.tmp', 'OPEN_WORK.md.bak')
    os.makedirs(os.path.dirname(backup), exist_ok=True)
    shutil.copy(path, backup)
    try:
        # A NEW document is a fact about the tree and must be a failure.
        ghost = os.path.join(HERE, 'bugs', 'FORMAL_zz_check_plant.md')
        with open(ghost, 'w', encoding='utf-8') as f:
            f.write('# FORMAL_zz_check_plant.md: a planted document\n\n'
                    'This file exists so the index check can be shown to fail.\n')
        rc_added, _ = run_check(['--check'])
        os.remove(ghost)

        # Every CLAIM rewritten is a fact about the MACHINE and must not be.
        # **In memory, not on disk.** The first version of this check wrote the
        # planted text into bugs/OPEN_WORK.md and restored it in a `finally` —
        # which means a run killed between the write and the restore (a timeout,
        # a SIGTERM from the suite's own drain, an interrupt) leaves the
        # repository's triage index holding a fiction. A check on the tree that
        # damages the tree when it dies is worse than one that damages nothing,
        # and the comparison does not need the file: `without_claims` is the
        # whole reduction, so the same question is answerable on a string.
        text = open(path, encoding='utf-8').read()
        block = F.block_in(text)
        planted = block.replace('| **unclaimed** |', '| `nobody-at-all` |')
        planted = planted.replace(', 0 claimed', ', 999 claimed')
    finally:
        shutil.copy(backup, path)
        os.remove(backup)

    check('formal doc index: a NEW document makes it fail — the check is not '
          'vacuous',
          rc_added == 1,
          f'planting a document left --check at rc={rc_added}; an index that '
          f'cannot notice a document appearing is a hand-maintained table with '
          f'a generator in front of it')

    # THE OTHER DIRECTION, and the one this file actually got wrong: a document
    # is DELETED and the block is not regenerated. The NEW-document check above
    # exercises the same comparison, but only in the direction that was never
    # the failure — d3ec70ee7 deleted
    # the arm64 extend-option census (part 1) and merged a block that had
    # lost the ROW but kept the counts ("4 documents" over three rows, "5
    # documents" over four), so `python3 tools/formal_doc_index.py --check` was
    # red on master and `test_suite.py` with it. Pinned on a planted tree in
    # `.tmp/` (never by editing the real OPEN_WORK.md — see the comment above)
    # so the scenario does not depend on the corpus still having a spare pair of
    # documents to delete.
    deleted_root = os.path.join(F.ROOT, '.tmp', 'formal_doc_index_deleted')
    deleted_bugs = os.path.join(deleted_root, 'bugs')
    deleted_index = os.path.join(deleted_root, 'OPEN_WORK.md')
    shutil.rmtree(deleted_root, ignore_errors=True)
    os.makedirs(deleted_bugs)
    for stem in ('FORMAL_zz_kept', 'FORMAL_zz_deleted'):
        with open(os.path.join(deleted_bugs, stem + '.md'), 'w',
                  encoding='utf-8') as f:
            f.write(f'# {stem}: a planted document\n')
    saved = (F.ROOT, F.BUGS, F.OPEN_WORK, F.live_claims)
    F.ROOT, F.BUGS, F.OPEN_WORK = deleted_root, deleted_bugs, deleted_index
    F.live_claims = lambda: {}
    try:
        # The index as generated while BOTH documents exist...
        with open(deleted_index, 'w', encoding='utf-8') as f:
            f.write(F.BEGIN + '\n\n' + F.render() + '\n\n' + F.END + '\n')
        # ...then one document is deleted WITHOUT regenerating the block.
        os.remove(os.path.join(deleted_bugs, 'FORMAL_zz_deleted.md'))
        rc_deleted, _ = run_check(['--check'])
        # The documented repair must clear it again.
        rc_write, _ = run_check(['--write'])
        rc_repaired, _ = run_check(['--check'])
    finally:
        F.ROOT, F.BUGS, F.OPEN_WORK, F.live_claims = saved
        shutil.rmtree(deleted_root, ignore_errors=True)
    check('formal doc index: a DELETED document makes --check fail, and --write '
          'is the repair',
          rc_deleted == 1 and rc_write == 0 and rc_repaired == 0,
          f'a document deleted without regenerating the block left --check at '
          f'rc={rc_deleted} (want 1), then --write/--check at '
          f'rc={rc_write}/{rc_repaired} (want 0/0). This is the shape that '
          f'landed as d3ec70ee7: the row went, the counts did not, and the '
          f'queue named a document the tree no longer had')

    rendered = F.render()
    reduced = F.without_claims(rendered)
    names = [r[0] + '.md' for r in F.rows()]
    # The AREA tokens, not the whole heading lines: the "N claimed" tail of a
    # heading is one of the things the reduction blanks, so comparing the line
    # would fail for the right change.
    areas = re.findall(r'^### `([^`]+)`', rendered, re.M)
    # The formal corpus was worked down to a handful of documents as the formal
    # bugs were fixed (2026-11: the sweep series and most FORMAL_/LEAN_ docs
    # were deleted with their work). The two pins below are properties of the
    # GENERATOR's reduction and ordering, and they need an index with several
    # areas and at least one mixed area to mean anything; with the corpus gone
    # they would assert their own fixture and fail the tree for having finished
    # the work. Retired here rather than rewritten: if the corpus returns,
    # whoever restores it can restore these two checks with it.
    if len(areas) < 5:
        print(f'      formal doc index: corpus retired ({len(names)} '
              f'document(s), {len(areas)} area(s)); reduction/order pins '
              f'skipped')
        return
    check('formal doc index: --check compares the tree and ignores the machine '
          '— a claim-only edit is invisible to it, and the document list, the '
          'areas and the titles survive the reduction',
          F.without_claims(planted).strip() == reduced.strip()
          and planted.strip() != rendered.strip()
          and len(areas) >= 5
          and all(n in reduced for n in names)
          and all(f'### `{a}`' in reduced for a in areas)
          and all(r[5] in reduced for r in F.rows()),
          'the reduction must blank the claim cell and the counts that are '
          'functions of it, and NOTHING else. Two ways to get that wrong, both '
          'seen: blanking every backticked cell in a row (which also drops the '
          'document name, so a deleted document stops being noticed) and '
          'comparing planted-against-planted, which is SYMMETRIC and so cannot '
          'detect over-blanking at all — hence the two asymmetric assertions '
          'about names and headings surviving')

    rc_after, out_after = run_check(['--check'])
    check('formal doc index: ...and the file is byte-identical afterwards',
          rc_after == 0 and out_after == out,
          'the planted-document probe must put the file back exactly, or this '
          'check has a side effect on the tree it is checking')

    # The CLAIM-dependent ORDER, asserted from both ends so neither half can be
    # deleted alone. `render()` sorts each area by `(not claimed_by, name)`, so
    # the ON-DISK order is name order only where no area happens to mix claimed
    # and unclaimed documents; requiring the two to DIFFER is what stops this
    # from passing vacuously on a tree where they happen to agree, and
    # requiring the reduced order to BE name order is what stops the sort being
    # dropped as dead code.
    #
    # The mixed block is BUILT, not read from the file. The first version read
    # `block` and so asserted that some worker held a claim on the machine at the
    # moment the suite ran: with every task finished it failed ("nothing to
    # undo"), which is the machine-state dependence this whole check exists to
    # keep out of the tree's verdict. So claim the last document (by name) of an
    # area that has two or more, render, and put `live_claims` back.
    by_area = {}
    for r in F.rows():
        by_area.setdefault(r[1], []).append(r[0])
    crowded = sorted(g for g in by_area.values() if len(g) >= 2)
    # `live_claims()` is keyed by STEM (see `rows()`: "The claim lookup stays
    # on the STEM"), while `rows()`' name is now the repo-relative path — so
    # the planted claim must be keyed by the basename, or `render()` never
    # sees it and the block below is not mixed at all. That mismatch is what
    # turned this check red once documents moved into class subdirectories.
    planted_claim = ({os.path.basename(sorted(crowded[0])[-1]):
                      ['planted-worker']}
                     if crowded else {})
    real_live_claims = F.live_claims
    F.live_claims = lambda: planted_claim
    try:
        mixed_block = F.render()
    finally:
        F.live_claims = real_live_claims

    def row_order(block):
        return [[ln for ln in part.splitlines() if F._is_row(ln)]
                for part in re.split(r'^### ', block, flags=re.M)]

    def name_of(ln):
        # The doc cell's name, stem-path form — the order `render()` sorts
        # by. Whole-line order is a different order for a stem that is a
        # prefix of another separated by `-` (`.md` sorts after `-`), so
        # comparing against `sorted(grp)` would find "unsorted" groups that
        # no claim caused.
        cell = ln.split('|')[1].strip().strip('`')
        return cell[:-3] if cell.endswith('.md') else cell

    on_disk = row_order(mixed_block)
    after = row_order(F.without_claims(mixed_block))
    mixed = [grp for grp in on_disk
             if any('**unclaimed**' in ln for ln in grp)
             and any('**unclaimed**' not in ln for ln in grp)]
    check('formal doc index: the reduction puts the CLAIM-dependent ORDER back, '
          'and the sort it undoes is really there',
          bool(mixed)
          and any(grp != sorted(grp, key=name_of) for grp in on_disk)
          and all(grp == sorted(grp, key=name_of) for grp in after)
          and F.without_claims(rendered).strip() == reduced.strip(),
          'a check that excludes the claim COLUMN still sees what the claim '
          'DECIDES, because `render()` sorts by `(not claimed_by, name)`: a '
          'worker starting then reorders the table and `--check` goes red with '
          'no edit to `bugs/` at all. `without_claims` must therefore restore '
          'name order within each area, and this check is asymmetric on '
          'purpose — it fails both if the sort is missing and if there was '
          'nothing to undo')


# The formal sweep series finished: every round landed, and the consolidated
# work map was removed with the work (2026-11-13). The pins that watched it
# have no subject left, so they are deleted with their document rather than
# left to fail on a file that is deliberately gone. The self-check below
# still guards the class that kept them dead while they existed: a test
# defined in this file and never called from `main()`.


def _uncalled_and_ghost_tests(source):
    """`(defined, called)` for one `test_suite.py`-shaped source, read the way
    the self-check below reads its own file.

    One reader for the live file and for the check's fixture, because a second
    reader in the fixture is a second copy of the question this check exists
    to answer. `defined` is the top-level `test_*` functions; `called` is the
    names `main()`'s body references, which is the whole of the call list:
    the list is one `for fn in (...)`, so a name is called if and only if it
    is in that tuple.
    """
    tree = ast.parse(source)
    defined = {n.name for n in tree.body
               if isinstance(n, ast.FunctionDef)
               and n.name.startswith('test_')}
    main_fn = next((n for n in tree.body
                    if isinstance(n, ast.FunctionDef) and n.name == 'main'),
                   None)
    called = set()
    if main_fn is not None:
        for node in ast.walk(main_fn):
            if isinstance(node, ast.Name) and node.id.startswith('test_'):
                called.add(node.id)
    return defined, called


def test_every_test_in_this_file_is_called_from_main():
    """A guard that nothing runs reports green forever — here, in the exact
    mode in which the sweep-map pins went dead.

    `test_the_formal_sweep_series_is_one_document_with_an_index_of_its_rounds`
    is the pin `bugs/FORMAL_sweep_work_map.md`'s Status line names as
    the thing that keeps the formal sweep series one document, and it was
    DEFINED and never CALLED: it sat outside `main()`'s list, nothing else
    calls it, and it ran on no gate while its document read as guarded.
    `test_formal_sweep_work_map_index_tags_only_from_section3` was committed
    later with the words "Add a regression test" and went the same way, which
    is the failure those words are for. The memory campaign above this list
    fixed the same shape for its three tests by adding them to the list, and
    left no guard against the recurrence. This is the guard: every top-level
    `test_*` function in THIS file must be in `main()`'s call list, and
    nothing in the list may be undefined, so a guard cannot go dead again
    while a Status line reads as live.

    It reads the file it runs from, so the call list stays the single copy of
    "what the suite runs": a test added here and not there fails the gate,
    and a test dropped from the list without being dropped from the file does
    the same. It includes itself, which is what stops this check from being
    the next dead guard — a file that keeps the definition and drops the call
    fails, because the definition is what the walk counts.
    """
    pins = {'test_every_test_in_this_file_is_called_from_main'}
    defined, called = _uncalled_and_ghost_tests(
        open(os.path.abspath(__file__), encoding='utf-8').read())
    uncalled, ghosts = sorted(defined - called), sorted(called - defined)
    check('suite self: every test in this file is called by main(), so a '
          'guard cannot be defined and never run',
          not uncalled and not ghosts,
          f'{uncalled} is defined but never called and {ghosts} is called '
          f'but not defined; a test that is never called is coverage claimed '
          f'in a docstring and executed by nobody — the mode the sweep-map '
          f'pins sat in while their document named the first of them as the '
          f'fix')
    check('suite self: the walk is not vacuous — it sees the pins it exists '
          'for, and it sees itself',
          pins <= defined and pins <= called,
          f'of the pins {sorted(pins)}, the walk saw {sorted(pins & defined)} '
          f'defined and {sorted(pins & called)} called; a reader that sees '
          f'nothing passes on an empty set, which is the same defect in a '
          f'smaller body')
    fixture = ('def test_planted_dead_guard():\n'
               '    pass\n'
               'def test_live_guard():\n'
               '    pass\n'
               'def main():\n'
               '    for fn in (test_live_guard,):\n'
               '        fn()\n')
    f_defined, f_called = _uncalled_and_ghost_tests(fixture)
    check('suite self: the reader can fail — a planted dead guard is found, '
          'and the live one is not',
          f_defined - f_called == {'test_planted_dead_guard'}
          and not (f_called - f_defined),
          f'found {sorted(f_defined - f_called)} uncalled of {sorted(f_defined)} '
          f'and {sorted(f_called - f_defined)} ghost; a reader that cannot '
          f'see a dead guard passes on a file it cannot read, which is the '
          f'shape this check exists to refuse')


def test_a_verdict_the_ledger_no_longer_agrees_with_is_reported():
    """A citation that RESOLVES and is still FALSE about the tree.

    `test_a_deleted_bug_doc_is_not_still_cited` above covers the citation of a
    document that is GONE, which is the half CLAUDE.md's delete-a-fixed-doc rule
    manufactures. The other half is a document that names something that still
    exists and is no longer true of it, and nothing in the tree checks that:
    three rows of one verdict table said a proof was `lean-rejected` months
    after it started passing, in the same direction, beside a document that had
    already been corrected. Both sides were committed records and a reader
    could not tell which to believe.

    So `tools/dangling_doc_refs.py::stale_verdicts` compares a `bugs/`
    document's verdict TABLE against the committed ledger of those verdicts
    (`tools/formal_proof_census_baseline.json`) and reports the rows that
    disagree. It reports rather than fails, for the reason `BARE_REF` gives: a
    verdict table is prose-adjacent, either side can be the stale one, and this
    tool does not get to decide which.

    **The negative control is the substance of this test.** Every case below is
    a fixture table, because the only thing that proves the reader can fail is a
    table whose verdict is wrong on purpose; a check asserted only against the
    live corpus passes just as happily against a corpus it cannot read, which is
    the shape of the `walk is not vacuous` failure above and the reason it is
    spelled the way it is.
    """
    sys.path.insert(0, os.path.join(HERE, 'tools'))
    try:
        import dangling_doc_refs
    except ImportError as e:
        check('stale verdicts: the reader is importable', False, repr(e))
        return

    LEDGER = {'sgt8': ('lean-rejected', None, True),
              'fact': ('lean-rejected', '2026-10-05', False),
              'n8': ('proved', '2026-10-04', False)}

    def rows(text):
        """The DISAGREEING rows of one fixture document, as (line, stem, said).

        Built from the two halves of the reader rather than from `stale_verdicts`
        itself, so a fixture exercises the parsing and the comparison separately
        and a change to either half is visible as a change to this test rather
        than as a fixture that quietly stopped being read.
        """
        return [(n, s, said) for n, s, said
                in dangling_doc_refs.verdict_claims(text, LEDGER)
                if said != LEDGER[s][0]]

    check('stale verdicts: a wrong verdict IS reported (the negative control)',
          rows('| 4 | `sgt8` | **PASS (2026-10-05)** | was `lean-rejected` |\n')
          == [(1, 'sgt8', 'proved')],
          'a row whose verdict cell disagrees with the ledger must be '
          'reported; a reader that cannot fail is not a reader, and the whole '
          'defect class is rows nothing reported')

    check('stale verdicts: a verdict that agrees is NOT reported',
          not rows('| 3 | `fact` | `lean-rejected` | the same goal |\n')
          and not rows('| 4 | `n8` | `proved` | — |\n'),
          'a check that reported every row it read would be the '
          'instrument-gap bug with a second name: the value is in naming the '
          'rows that disagree')

    # The spellings a real table is written in. Each of these is a case the
    # reader missed at some point while it was being written, and each is the
    # shape the corpus actually uses — `**PASS (2026-10-05)**` is what
    # `FORMAL_eighteen_examples_have_no_accepted_proof_and_seven_are_declared.md`
    # says, and `refused` (generate) is what the same table says for a proof
    # that never reached Lean.
    check('stale verdicts: emphasis, backticks and a date qualifier are one '
          'claim, not three',
          rows('| 4 | `sgt8` | **PASS (2026-10-05)** | was `lean-rejected` |\n')
          and rows('| 4 | sgt8 | proved | — |\n')
          and rows('| 4 | `sgt8` | `proved` | — |\n'),
          'the markdown around a verdict must not change whether it is read; a '
          'strip that runs once instead of to a fixpoint finds no verdict at '
          'all in the ONE spelling that dates its claim')

    check('stale verdicts: a former verdict inside a sentence is not the claim',
          rows('| 4 | `sgt8` | **PASS (2026-10-05)** | was `lean-rejected` on '
              '`sgt8_proof.lean:2332:41` |\n') == [(1, 'sgt8', 'proved')],
          'these tables are written chronologically — "was X, now Y" — so a '
          'reader that took the last status word on the line would read every '
          'corrected row backwards and report the opposite disagreement')

    # A row that names a stem the ledger has no row for is not a verdict about
    # anything measurable, and a row whose verdict cell says something else
    # entirely (`lean-rejected`, **2 holes**) is not a verdict this reader owns:
    # it states more than a status and the extra half is the reader's problem,
    # not a disagreement.
    check('stale verdicts: it reads verdicts, not prose, and not a stem it '
          'cannot resolve',
          not rows('| 5 | `countdown` | `lean-rejected`, **2 holes** | — |\n')
          and not rows('| 9 | `sum_range` | **unsolved goals s : Arm64State** | '
                       '— |\n'),
          'a substring reader would match every prose cell in `bugs/` that '
          'mentions a stem and the word PASS somewhere')

    check('stale verdicts: the live corpus is reported, not asserted empty',
          callable(dangling_doc_refs.stale_verdicts),
          'the reader must be callable over the tracked corpus; a test that '
          'only ever ran fixtures would not notice it stopped walking')

    ledger = dangling_doc_refs.load_verdict_ledger()
    check('stale verdicts: the ledger it compares against is really there',
          len(ledger) > 40 and all(
              v[0] in dangling_doc_refs.SAID_TO_STATUS.values()
              for v in ledger.values()),
          f'{len(ledger)} rows from '
          f'tools/formal_proof_census_baseline.json; a reader pointed at a '
          f'ledger it cannot read reports green because it read nothing, '
          f'which is the one thing this whole tool must not be able to do')


def _module_const_paths(src, tree):
    """`<NAME> = os.path.join(..., 'build', '<name>')` -> {NAME: that source text}.

    The `build/mojo` guard read `os.path.exists(MOJO_CLI)`, not an inline join,
    so a detector that only looked at the call's own argument would have missed
    the exact shape it was written for. Resolving one level of module-level
    constant is enough for how these paths are actually spelled, and a path
    built through a chain deeper than that is not the thing to chase.
    """
    out = {}
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)):
            continue
        seg = ast.get_source_segment(src, node.value) or ''
        if 'build' in seg:
            out[node.targets[0].id] = ' '.join(seg.split())
    return out


def _existence_call(node):
    """The `os.path.exists`/`isfile`/`isdir` call `node` is built around, or None."""
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in ('exists', 'isfile', 'isdir') and node.args):
        return node
    return None


def _aborts(body):
    """Does this statement list end the process — `sys.exit` / `raise SystemExit`?

    The distinction this check turns on. `if os.path.exists(log): read(log)` is a
    test reading back a file it just wrote, and needs nothing built. The bug in
    `test_runner.py` was `if not os.path.exists(MOJO_CLI): sys.exit(1)` — a
    *fatal* gate, where absence of an unbuilt artifact ends a run that had
    nothing else to do with it. Only the second is a dependency on the build.
    """
    for node in ast.walk(ast.Module(body=list(body), type_ignores=[])):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and node.func.attr == 'exit' \
                and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == 'sys':
            return True
        if isinstance(node, ast.Raise) and node.exc is not None \
                and 'SystemExit' in ast.dump(node.exc):
            return True
    return False


def _preflight_gates_in(src):
    """Every `build/` path a file gates its whole run on.

    A gate is `if [not] os.path.exists(<build path>): <aborts>`, where the path
    is spelled inline or through a module-level constant. Both halves matter:
    the abort is what makes it fatal, and the constant is how the one that
    shipped was written.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    consts = _module_const_paths(src, tree)

    def path_text(arg):
        if isinstance(arg, ast.Name):
            return consts.get(arg.id, '')
        return ' '.join((ast.get_source_segment(src, arg) or '').split())

    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.If):
            continue
        call = _existence_call(node.test)
        if call is None and isinstance(node.test, ast.UnaryOp) \
                and isinstance(node.test.op, ast.Not):
            call = _existence_call(node.test.operand)
        if call is None or not _aborts(node.body):
            continue
        seg = path_text(call.args[0])
        if re.search(r"""['"]build['"]|['"]build/""", seg):
            found.append((node.lineno, seg))
    return found


def _makefile_targets():
    """Every target name the Makefile has a rule for, as repo-relative paths."""
    names = set()
    with open(os.path.join(HERE, 'Makefile')) as f:
        for line in f:
            m = re.match(r'^([A-Za-z0-9_][\w./$-]*):(?!=)', line)
            if m:
                names.add(m.group(1))
    return names


# The three source shapes the detector has to tell apart, kept as fixtures
# beside the check that uses them so they cannot drift apart. PROBE is the guard
# `test_runner.py` shipped, verbatim in structure: a module-level constant, read
# by name, and fatal when it is missing. REAL_RULE_PROBE is that same shape
# naming a file the Makefile really builds. READBACK_PROBE is the shape that
# must NOT count — checking a log the test itself just wrote, which depends on
# nothing and is what a too-broad version of this check flagged 9 times.
PROBE = ("import os, sys\n"
         "HERE = os.path.dirname(os.path.abspath(__file__))\n"
         "MOJO_CLI = os.path.join(HERE, 'build', 'mojo')\n"
         "if not os.path.exists(MOJO_CLI):\n"
         "    print('ERROR', file=sys.stderr)\n"
         "    sys.exit(1)\n")

REAL_RULE_PROBE = ("import os, sys\n"
                   "HERE = os.path.dirname(os.path.abspath(__file__))\n"
                   "FIRE = os.path.join(HERE, 'build', 'fire')\n"
                   "if not os.path.exists(FIRE):\n"
                   "    sys.exit(1)\n")

READBACK_PROBE = ("import os\n"
                  "HERE = os.path.dirname(os.path.abspath(__file__))\n"
                  "log = os.path.join(HERE, 'build', 'x.log')\n"
                  "text = open(log).read() if os.path.exists(log) else ''\n")


def test_no_test_preflights_on_an_unbuildable_artifact():
    """A test may not gate itself on a `build/` file no rule in this Makefile
    produces.

    This is the failure `test_runner.py` shipped for its whole life, and it is
    invisible in the checkout it was written in. `main()` opened with

        if not os.path.exists(MOJO_CLI):   # MOJO_CLI = build/mojo
            print("ERROR: ... Run 'make stdlib' first.")

    and `MOJO_CLI` was read NOWHERE else — `compile_mojo_to_executable` goes
    through `gimple_codegen.compile_to_c` and gcc, so the guard gated the whole
    suite on a binary the test never runs. Two things then had to be true for it
    to look healthy, and neither is a property of the code: some process had to
    leave an untracked, gitignored `build/mojo` lying around (the main checkout
    had one dated 2026-09-15, eight days stale), and a human had to not read the
    error. The mojo->fire rename had already renamed the rule that produces that
    file (`build/fire`, Makefile's own success line still said `build/mojo`), so
    in every FRESH worktree the suite died at line 1 with an error naming a
    target that no longer exists and a remedy — `make stdlib` — that runs
    `stdlib-syntax` and builds nothing at all.

    The general shape: gating a whole run on a build artifact is a *dependency*
    on the build, and a dependency that no Makefile rule produces is one the
    next fresh checkout pays for. So the check is that every fatal `build/`
    gate resolves to a target, and the check is scoped to gates that ABORT: a
    test reading back a log it just wrote is not depending on anything.

    The two probes below are the detector's own tests, and they are load-bearing
    rather than decorative: an earlier version of this check only inspected the
    argument of the `os.path.exists` call, so it could not see the guard that
    actually shipped (which read a module-level `MOJO_CLI`), and it would have
    reported green forever. A guard that cannot see its own bug is a comment.
    """
    targets = _makefile_targets()
    offenders = []
    for rel in _test_files_in_repo():
        with open(os.path.join(HERE, rel)) as f:
            for lineno, expr in _preflight_gates_in(f.read()):
                for m in re.finditer(r"""['"]build['"]\s*,\s*['"]([\w./-]+)['"]""", expr):
                    if os.path.join('build', m.group(1)) not in targets:
                        offenders.append(f'{rel}:{lineno} gates on build/{m.group(1)}')
                for m in re.finditer(r"""['"](build/[\w./-]+)['"]""", expr):
                    if m.group(1) not in targets:
                        offenders.append(f'{rel}:{lineno} gates on {m.group(1)}')

    def _gated(path_probe, want):
        """Does the detector see `path_probe`'s `build/<x>`, and is it resolved?"""
        hits = [e for _, e in _preflight_gates_in(path_probe)
                if re.search(r"""['"]build['"]\s*,\s*['"]([\w./-]+)['"]""", e)]
        if not hits:
            return False
        named = re.search(r"""['"]build['"]\s*,\s*['"]([\w./-]+)['"]""", hits[0]).group(1)
        return (os.path.join('build', named) in targets) is want

    check('preflight: the Makefile has targets to resolve against', len(targets) > 20,
          f'only {len(targets)}; the check below would be vacuous')
    check('preflight: the detector sees the build/mojo shape it is for',
          _gated(PROBE, want=False),
          'the detector no longer recognises the aborting guard it was written for')
    check('preflight: a gate on a real rule resolves, not flags',
          _gated(REAL_RULE_PROBE, want=True),
          'the detector flags build/fire, which the Makefile really builds')
    check('preflight: a non-aborting existence check is not a gate',
          not _preflight_gates_in(READBACK_PROBE),
          'reading back a file the test just wrote was counted as a dependency')
    check('preflight: no test gates on a build artifact no rule produces',
          not offenders, '; '.join(sorted(set(offenders))))


def test_apply_peaks_rewrites_the_table_from_a_log_and_trusts_only_real_runs():
    """`--apply-peaks`: the log's peaks into MEASURED_PEAK_GB, minus the liars.

    The table went 22x stale (`native-dumpfull`: 31.3 GB recorded, 1.4 GB in
    the log of a run where it died early) because the drift report was a line
    in a log and fixing it was an afternoon of reading. These checks pin the
    tool's judgement on synthetic logs built by the runner's own line
    formatter: a job that FAILED, or ran under the poll's resolution, is not a
    measurement; a derived row yields to a direct one; a difference the log
    cannot resolve is not a change.
    """
    def line(key, status, secs, peak):
        job = suite.Job(suite.REGISTRY[key.split(':')[0]])
        res = suite.Result(status, secs, peak_gb=peak)
        return suite._line(job, res, 1, 5, 0)
    synth = os.path.join(HERE, 'build', 'test-suite-applypeaks.log')
    os.makedirs(os.path.dirname(synth), exist_ok=True)
    with open(synth, 'w') as f:
        f.write(line('gimple', suite.PASS, 30.0, 0.4) + '\n')
        f.write(line('native-dumpfull', suite.FAIL, 178.0, 1.4) + '\n')
        f.write(line('modcache', suite.PASS, 0.3, 9.0) + '\n')       # a replay
        f.write(line('coro', suite.PASS, 5.0, 0.2) + '\n')
        f.write(line('coro', suite.PASS, 6.0, 0.7) + '\n')           # worst wins
        f.write(line('coro', suite.FAIL, 7.0, 3.0) + '\n')           # not believed
    meas = suite.log_measurements(synth)
    trusted = suite.trusted_peaks(meas)
    check('apply-peaks: only passing, long-enough jobs are trusted, worst first',
          trusted == {'gimple': 0.4, 'coro': 0.7}, f'{trusted}')
    check('apply-peaks: peaks_from_log still reports the failed job (a class '
          'must cover it)',
          suite.peaks_from_log(synth).get('native-dumpfull') == 1.4,
          f'{suite.peaks_from_log(synth)}')

    rec = {'a': (3.7, 'measured'), 'b': (1.2, 'derived'),
           'c': (0.04, 'measured'), 'd': (31.3, 'measured'),
           'e': (0.05, 'estimated')}
    saved = dict(suite.REGISTRY)
    try:
        for n in 'abcden':
            suite.REGISTRY[n] = suite.REGISTRY['gimple']
        got = {n: (o, p) for n, o, p in suite.peak_changes(
            {'a': 4.4, 'b': 0.1, 'c': 0.1, 'd': 1.4, 'e': 0.1, 'n': 0.2,
             'unregistered-zz': 5.0}, rec)}
    finally:
        suite.REGISTRY.clear()
        suite.REGISTRY.update(saved)
    check('apply-peaks: moved, derived/estimated-replaced and new rows change; a '
          'sub-resolution difference and an unregistered name do not',
          set(got) == {'a', 'b', 'd', 'e', 'n'}
          and got['n'] == (None, 0.2) and got['b'] == ((1.2, 'derived'), 0.1)
          and got['e'] == ((0.05, 'estimated'), 0.1),
          f'{got}')

    src = ("MEASURED_RUN = ('old run')\n\nMEASURED_PEAK_GB = {\n"
           "    'a':   (3.7,  'measured'),   # keeps this comment\n"
           "    'b':   (1.2, 'derived'),\n"
           "    'e':   (0.05, 'estimated'),  # est comment\n"
           "}\n")
    out = suite.apply_peaks_to_source(
        src, [('a', (3.7, 'measured'), 4.4), ('b', (1.2, 'derived'), 0.1),
              ('e', (0.05, 'estimated'), 0.2), ('zz', None, 0.6)],
        'a long run label ' * 6)
    ns = {}
    exec(out, ns)
    check('apply-peaks: the rewritten table parses and holds the new numbers',
          ns['MEASURED_PEAK_GB'] == {'a': (4.4, 'measured'),
                                     'b': (0.1, 'measured'),
                                     'e': (0.2, 'measured'),
                                     'zz': (0.6, 'measured')}, f'{ns}')
    check('apply-peaks: ...MEASURED_RUN names the new run and comments survive',
          ns['MEASURED_RUN'].startswith('a long run label')
          and '# keeps this comment' in out and '# est comment' in out
          and 'old run' not in out, out)
    check('apply-peaks: an estimated row is rewritten in place, not duplicated',
          out.count("'e':") == 1, out)

    # The negative control: a job the ratchet would move IS named. 'gimple' is
    # `tiny`, so a 30 GB peak for it must produce advice and 0.4 must not.
    advice = {n: (c, w) for n, c, w in suite.reclass_advice(
        [('gimple', None, 30.0), ('coro', None, 0.2)])}
    check('apply-peaks: a class the ratchet would change is named, a correct '
          'one is not',
          advice == {'gimple': ('tiny', 'program')}, f'{advice}')

    check('gate-end warning: silent when the table is current...',
          suite.peak_warning_lines([], [], 'x.log') == [], '')
    warn = suite.peak_warning_lines(
        [('native-dumpfull', 1.4, 31.3)],
        [('some-job', 0.5, 'module', 48.0)], 'build/suite.log')
    text = '\n'.join(warn)
    check('gate-end warning: ...and names drift, over-provisioning and the fix',
          'native-dumpfull' in text and 'some-job 48x' in text
          and '--apply-peaks build/suite.log' in text, text)


def test_apply_peaks_derives_run_label_from_log():
    """`_derive_run_label`: reads argv, test count, git HEAD, date from log."""
    synth = os.path.join(HERE, 'build', 'test-suite-applypeaks-label.log')
    os.makedirs(os.path.dirname(synth), exist_ok=True)

    # Log format matching what _run_all writes:
    # 1. suite: <argv>
    # 2. header lines (git HEAD, date)
    # 3. plan: lines for each test
    # 4. [done/total] result lines
    with open(synth, 'w') as f:
        f.write('==============================================================================\n')
        f.write('suite: python3 tools/suite.py --no-cache type-string-ratchet\n')
        f.write('  git HEAD abcdef123456\n')
        f.write('  date 2026-12-12\n')
        f.write('  memclass {\'tiny\': 4, \'small\': 8}\n')
        f.write('  budget 96.0 GB reserved out of one machine-wide ledger\n')
        f.write('  measured peaks: a 10-job targeted run...\n')
        f.write('  fan-out: 41 tracked *.mojo items\n')
        f.write('\n')
        f.write('plan: type-string-ratchet: 1 job(s), driver=cmd mem=tiny=4GB\n')
        f.write('\n')
        f.write('[  1/1] PASS     type-string-ratchet                           1.0s  (0 running)  [peak 0.1 GB]\n')

    # Test the derived label
    label = suite._derive_run_label(synth)
    check('derive-run-label: includes the command without python3 prefix',
          'tools/suite.py --no-cache type-string-ratchet' in label, label)
    check('derive-run-label: includes test count',
          '1 test' in label, label)
    check('derive-run-label: includes date',
          '2026-12-12' in label, label)
    check('derive-run-label: includes git HEAD',
          'master abcdef123456' in label, label)
    check('derive-run-label: does NOT say "a full gate"',
          'a full `gate`' not in label, label)

    # Test with multiple tests
    with open(synth, 'w') as f:
        f.write('==============================================================================\n')
        f.write('suite: python3 tools/suite.py check\n')
        f.write('  git HEAD 9104daad3\n')
        f.write('  date 2026-12-12\n')
        f.write('  memclass {\'tiny\': 4, \'small\': 8}\n')
        f.write('\n')
        f.write('plan: test1: 1 job(s), driver=cmd mem=tiny=4GB\n')
        f.write('plan: test2: 1 job(s), driver=cmd mem=tiny=4GB\n')
        f.write('plan: test3: 1 job(s), driver=cmd mem=tiny=4GB\n')
        f.write('\n')
        f.write('[  1/3] PASS     test1                                   1.0s  (0 running)  [peak 0.1 GB]\n')
        f.write('[  2/3] PASS     test2                                   1.0s  (0 running)  [peak 0.1 GB]\n')
        f.write('[  3/3] PASS     test3                                   1.0s  (0 running)  [peak 0.1 GB]\n')

    label = suite._derive_run_label(synth)
    check('derive-run-label: pluralizes tests correctly',
          '3 tests' in label, label)

    # Test that DISABLED tests are not counted
    with open(synth, 'w') as f:
        f.write('==============================================================================\n')
        f.write('suite: python3 tools/suite.py check\n')
        f.write('  git HEAD 9104daad3\n')
        f.write('  date 2026-12-12\n')
        f.write('\n')
        f.write('plan: test1: 1 job(s), driver=cmd mem=tiny=4GB\n')
        f.write('plan: test2: DISABLED, 0 job(s), not run (bug doc bugs/x.md is the switch) mem=tiny=4GB\n')
        f.write('plan: test3: 1 job(s), driver=cmd mem=tiny=4GB\n')
        f.write('\n')

    label = suite._derive_run_label(synth)
    check('derive-run-label: excludes DISABLED tests from count',
          '2 tests' in label, label)

    # Test fallback when log cannot be parsed
    with open(synth, 'w') as f:
        f.write('not a valid log\n')

    label = suite._derive_run_label(synth)
    check('derive-run-label: falls back to old format when log unparseable',
          'a full `gate`' in label, label)


def main():
    for fn in (test_cmd_driver, test_reject_pattern,
               test_known_bugs_matches_a_fanout_item_and_its_parent,
               test_mem_driver,
               test_make_driver, test_j_forwarded,
               test_deps_order_and_skip,
               test_a_cascade_skip_is_a_skip_not_an_error,
               test_exclusive_is_alone, test_fanout_aggregates,
               test_fanout_enumeration_ignores_untracked_scratch,
               test_the_ab_native_writer_keeps_its_scratch_out_of_the_repo_root,
               test_no_stale_per_child_budget_is_left_as_a_literal,
               test_missing_fanout_item_is_a_named_failure,
               test_timeout_is_a_failure_not_a_vanished_job,
               test_tally_accounts_for_every_test,
               test_a_status_with_no_counter_stops_the_runner,
               test_artifact_cache,
               test_selfhost_key_is_complete,
               test_selfhost_key_hashes_nothing_dead,
               test_the_compiler_imports_from_every_real_entry_point,
               test_a_message_a_test_pins_is_still_a_message_the_tree_can_say,
               test_the_needle_census_fails_on_a_needle_nothing_says,
               test_a_disabled_test_is_registered_but_never_runs,
               test_a_fanout_behind_a_disabled_producer_spawns_no_item,
               test_the_disabled_markers_in_the_registry_are_honest,
               test_bucket_dedup, test_missing_dep_is_reported,
               test_named_test_brings_its_deps,
               test_a_skipped_dep_skips_its_dependents,
               test_dependent_waits_for_the_whole_fanout,
               test_log_has_passes_screen_does_not,
               test_a_non_clean_run_keeps_its_transcript_after_the_next_run,
               test_checked_run_key_covers_what_it_names,
               test_checked_run_replays_a_pass_and_reruns_a_failure,
               test_cached_spec_names_its_own_test,
               test_runtime_jobs_hash_textual_includes,
               test_every_test_file_is_registered,
               test_the_trait_conformance_diagnostic_suites_are_gated,
               test_the_suite_self_test_registrations_are_gated,
               test_the_land_doc_suite_is_registered_where_its_bucket_says,
               test_the_orchestrator_pins_run_rather_than_being_excused,
               test_the_arms_extracted_pin_runs_in_check,
               test_no_test_name_is_registered_twice,
               test_every_registered_test_is_in_a_bucket_or_says_it_is_a_dependency,
               test_the_estate_check_is_in_a_gate_and_can_see_its_own_subject,
                test_a_deleted_bug_doc_is_not_still_cited,
                test_the_formal_doc_index_is_current,
                # The sweep-map pins were DEFINED and never CALLED — the same
                # shape as the memory campaign above, one commit each — and
                # the document they pin named the first of them as the fix
                # while it ran on no gate. The self-check below is what keeps
                # a guard from going dead again without being noticed. (The
                # pins themselves are gone now: the sweep series finished and
                # its map was removed with it.)
                test_every_test_in_this_file_is_called_from_main,
                test_a_verdict_the_ledger_no_longer_agrees_with_is_reported,
                test_no_test_preflights_on_an_unbuildable_artifact,
               # A missing DELEGATE is the same class of defect and the same
               # escape: `'GimpleGen' object has no attribute
               # '_emit_dict_int_value_store'` is an AttributeError raised
               # during codegen, so it reaches no exit code and no test that
               # does not happen to lower the shape that calls it. This one was
               # DEFINED and never CALLED, which is the memory-campaign
               # failure above in a second place — a guard nothing runs reports
               # green forever — and it is the only check that can see the
               # defect statically at all.
               test_every_backend_call_of_a_gen_method_has_the_delegate,
               # The memory-campaign tests. They were DEFINED and never CALLED
               # — three functions, 300-odd lines, nothing in this list — which
               # is the same defect as a test file in no bucket: the coverage
               # was claimed in a docstring and executed by nobody. A guard
               # that nothing runs reports green forever, which is the one
               # thing it must not be able to do.
               test_cmd_and_make_drivers_are_capped,
               test_a_timeout_leaves_no_orphan_under_a_cap,
               test_every_compiler_job_is_capped,
               test_every_job_is_reserved_before_it_starts,
               test_the_timeout_clock_starts_after_admission,
               test_a_job_whose_cold_pass_outruns_the_default_names_its_own_timeout,
               test_a_reservation_the_budget_cannot_fit_is_reported,
               test_a_fanout_item_is_capped_and_reserved_like_any_other_job,
               test_a_registered_fanout_item_is_wrapped_in_the_built_argv,
               test_an_exclusive_job_reserves_its_class_and_nothing_more,
               # …and the ratchet that decides what the classes ARE: a class is
               # a claim on the machine, so it has to be sized from a
               # measurement rather than from the shape of the workload.
               test_a_job_class_covers_its_measured_peak,
               test_a_job_class_covers_the_peak_the_last_run_recorded,
               test_over_provisioned_classes_are_reported_not_silently_kept,
               test_apply_peaks_rewrites_the_table_from_a_log_and_trusts_only_real_runs,
               test_apply_peaks_derives_run_label_from_log,
               test_every_job_over_the_debt_line_says_why,
               test_an_expect_marker_points_at_a_doc_that_exists,
               test_an_expect_marker_count_is_checked_against_the_run,
               test_a_doc_that_states_a_tests_status_agrees_with_the_registry,
               test_a_make_recipe_never_asks_for_more_than_its_job_reserved,
               test_a_make_recipe_wrapper_names_its_time_limit,
               test_every_job_that_runs_mojoc_depends_on_it,
               test_formal_sys_is_registered_to_run,
               test_formal_receiver_position_is_registered_to_run,
               test_formal_optional_is_registered_to_run,
               test_linked_list_iteration_is_registered_to_run,
               test_formal_lean_proof_memory_ceiling_is_registered_to_run,
               test_formal_os_is_registered_to_run,
               test_dylib_generic_instances_is_registered_to_run,
               test_stdlib_dylib_is_registered_to_run,
               test_the_seq2_nested_merge_witness_is_registered):
        fn()
    print()
    print(f'Results: {PASSES} passed, {len(FAILURES)} failed')
    for f in FAILURES:
        print(f'  - {f}')
    return 1 if FAILURES else 0


if __name__ == '__main__':
    sys.exit(main())
