#!/usr/bin/env python3
"""The one runner for everything this repo checks: named buckets, driver
dispatch, dependency order, and a single pass/fail count at the end.

Why this exists
---------------
`make check` and `make bootstrap` used to be two independent piles of shell:
each `check-*` target carried its own copy of the input-file list that feeds
`checked_run.py`'s cache key, and `bootstrap` was ~180 lines of `for f in ...;
do ...; done` inside a Make recipe. Three things went wrong with that, and
this file is the fix for all three:

1. **The memory ceiling was opt-in per recipe.** `tools/memcap.py` exists
   because the whole-transitive-closure self-compile has been measured at
   192 GB and had to be killed by hand; macOS will not reliably pick what to
   kill, and `ulimit`/`RLIMIT_AS` gives no usable cap. It was wired into
   exactly one target (`check-native-dumpfull`) and into nothing else — while
   `bootstrap` ran the *same class of workload* (`stage2/mojo --dump-full`,
   `gcc -fgimple` over the 40 MB closure) three more times, uncapped, in the
   one target a developer is told to run before committing. The set of things
   that need a ceiling is a fact about the workloads, not about which recipe
   somebody remembered, so it lives in one table here (`MEMCLASS` plus each
   test's `mem=` field) and `--list` prints it.
   Two rounds later the same audit found the coverage was still 8 of 73: the
   `mem` driver capped, `cmd` and `make` did not, so whether a compiler ran
   under a ceiling was decided by which driver a test happened to pick. Now
   every job is wrapped, `cmd`/`make` jobs that name no class get
   `DEFAULT_MEMCLASS`, and a spec that can reach a whole-closure compile must
   name a class (test_suite.py enforces both). A side effect worth having: the
   peak is measured for every job, because measuring it is what the wrapper
   does.

   A ceiling still is not a bound on the machine. On 2026-09-29 the
   `bootstrap-stage*-dumps` fanouts ran about thirty items at once, each
   inside its own 24 GB ceiling, until the box collapsed — thirty jobs each
   *allowed* 24 GB is 720 GB of allowance, whatever any one of them measured.
   So the ceiling is also a RESERVATION: every job takes its
   memclass out of one machine-wide budget (`tools/memslot.py`, strict FIFO)
   before it is spawned, and gives it back when it exits. That is what makes
   "18 x 24 GB" mean "four at a time", and it counts the other worktrees and
   the developer's own terminal as well as this run.

2. **Ordering and dependencies were Make's job, and Make could only see
   targets.** `stage1 -> stage2/mojo -> stage2 dumps -> transitive -> stage3
   -> verify` is a real dependency graph, with a "must not run concurrently
   with anything else" edge on it (two 55 GB jobs on one 128 GB box is a
   different test from one 55 GB job). Expressing that needs per-test
   metadata, so it is expressed as per-test metadata now, and `bootstrap` is
   an ordered bucket of named steps rather than one 180-line recipe. The Make
   targets (`stage1`, `stage2`, `verify`, `validate-all`, `bootstrap`) remain
   and now just call this, so nothing that used to work stopped working.

3. **There was no single count.** Seven `check-*` targets each printed their
   own PASS/FAIL lines, and `make check` printed a hand-written ✓ that did not
   depend on any of them. Every run now ends with one tally and one exit code.

Usage
-----
    tools/suite.py                      # the `check` bucket, -j ncpu
    tools/suite.py bootstrap            # the ordered 3-stage self-host chain
    tools/suite.py gate                 # check + every heavy CLAUDE.md gate step
    tools/suite.py orchestrator         # the swarm/registry/landing tests (no git in `check`)
    tools/suite.py check selfhost       # two buckets
    tools/suite.py gimple               # one test, by name
    tools/suite.py -j1 bootstrap        # strictly serial, output streamed live
    tools/suite.py --list               # the registry: drivers, memclasses, deps
    tools/suite.py --dry-run check      # the plan and its ordering, run nothing

`MEMLIMIT_GB` still works exactly as the Makefile documented it, and now
applies to every capped job rather than to one target:

    MEMLIMIT_GB=96 tools/suite.py gate       # raise every ceiling
    MEMLIMIT_GB=0  tools/suite.py gate       # no ceiling at all; watch it

It is also the answer to a class that no longer fits its workload: the
per-job classes are assigned from MEASURED peaks, and a run that legitimately
needs more says so with the override rather than by editing the table.

Drivers
-------
A test says what kind of thing it is and the runner works out how to launch
it, so nobody has to remember which wrapper a given test needs:

    cmd      a plain subprocess
    mem      the same, wrapped in tools/memcap.py at its memclass's ceiling
    make     `make -j<J> <target>`, for the targets whose parallelism is
             Make's own job server (the per-file A/B sweep in ab.mk)
    fanout   one `mem` job per item in a file list, scheduled individually so
             it gets real parallelism and a real per-item verdict, aggregated
             into one test result

`mem` is now only a way of SAYING the class out loud: every job is wrapped in
tools/memcap.py, at `DEFAULT_MEMCLASS` unless the test names a class, and
`MEMLIMIT_GB=0` is the single switch that turns the whole thing off. The `mem`
driver is kept because "this job's ceiling is deliberate" is worth being able
to write down, and because a test that names a class is a test whose number a
reviewer can see.

Memory classes
--------------
Two mechanisms, and the second is the one that bounds the machine.

A **ceiling** is per process tree: every job that runs a `mojoc` binary, or a
whole-closure compile standing in for one, is capped by `tools/memcap.py` at
the ceiling its `memclass` names — `tiny` 4 GB, `small` 8, `module` 24,
`program` 55, `stage` 96 (the `MEMCLASS` table says which is which). Every
class is assigned from the job's MEASURED peak (`MEASURED_PEAK_GB`, read off a
real run's log by the same wrapper that does the killing) rather than from the
shape of the workload it resembles, so a class is sized to what the job does
and not to the worst thing the runner has ever seen; a class above the 4 GB
line has to say why, in `memwhy`, and `--list` prints it.

A **reservation** is per machine, and it is not optional. A ceiling bounds one
tree and says nothing about how many may run at once, which is not a bound at
all: on 2026-09-29 about thirty compiler processes, every one of them inside
its own ceiling, collapsed the box. (This sentence used to say "30-43 GB each",
which does not reproduce; see the admission comment below for the measurement
that replaced the number and kept the shape.) So every job takes its
memclass out of ONE machine-wide budget (`tools/memslot.py`, strict FIFO,
`~/.gmojo/memslot`, `MEMSLOT_BUDGET_GB`, default 96) *before* it is spawned,
and gives it back when it exits — so "18 x 24 GB" means four at a time, and
the count includes the other worktrees and your own terminal. The classes being
measured is what makes the reservation cheap: a class that is 20x the job's
peak is not a safety margin, it is twenty other jobs that cannot run.

Exclusive tests are dispatched only when nothing else is running, and while
one is running nothing else is started. That is a statement about jobs in THIS
run racing on a shared artifact (`./mojoc`, `fire.ci`, the stdlib dylib), and
it is what makes a big job safe to leave running without anyone having to
remember not to start two at once. It is not a machine-wide claim: an
exclusive job reserves its class like any other, and a job that really needs
the machine to itself is one whose class is over half the budget, which the
ledger's arithmetic already enforces.

Disabled tests
--------------
A test can be REGISTERED AND NOT RUN. `test('x', ..., disabled='bugs/<doc>.md')` is
in `--list`, in its buckets, in the plan and in the tally, and it spawns
nothing: no process, no memory ceiling, no reservation, no wall time, no peak.
It reports as its own status, `DISABLED`, with the doc, and does not fail the
run. A test that DEPENDS on a disabled one does not run either: a disabled
producer hands on no artifact, so the dependent SKIPs behind it, naming the
disabled dep and its doc (the switch), until the producer is fixed — the same
shape as the dependent of a failed dep, and what stops a doc'd-off bootstrap
producer from turning its fifty-item dumps fanout into fifty one-second
`FileNotFoundError` reds (2026-11-21, gate c0182fd3).

It is for a known failure whose test is more expensive than its verdict is
worth — a job that measures 20.5 GB, takes the `program` class (55 of a 96 GB
machine budget) and is exclusive in the run, to be told what its own marker
already says. Its cheap sibling is `expect=`, which still RUNS the test so its
anti-rot (an expected-fail that starts passing is a FAILURE) keeps working; the
two are not combinable and the registry refuses to load if a job carries both.

The anti-rot is mechanical rather than a matter of remembering: the bug doc IS
the switch, because a fixed bug's doc is DELETED (CLAUDE.md's bug-doc policy),
so the doc disappearing is exactly the event "the bug is fixed". A disabled test
whose doc is gone stops the runner, by name, with the fix spelled out — so a fix
cannot land without re-enabling its test, and a disabled test cannot stay off
forever. A doc that never existed is a typo and fails the same way, with its
own message.
"""

from __future__ import annotations

import argparse
import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
PY = sys.executable
DEFAULT_LOG = 'build/suite.log'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO)
import cas                                                       # noqa: E402
import memslot                                                   # noqa: E402
import procrun                                                   # noqa: E402

# ── Paths, mirroring what the Makefile used to spell out ─────────────────────
RUNTIME_SRC = 'runtime/fire_runtime.c'
RUNTIME_HDR = 'runtime/fire_runtime.h'


def _runtime_local_includes(*entries: str) -> list[str]:
    """Repo-local files textually `#include "..."`d by ``entries``, recursively.

    `runtime/fire_runtime.c` pulls in sibling headers and `.inc` fragments by
    quoted include (`fire_gc.inc`, `fire_re_engine.inc`,
    `fire_repr_printable.inc`, ...), so they are compile inputs of every job
    that builds the runtime. Deriving the closure from the source rather than
    hand-listing siblings is what keeps a newly added `.inc` in every job's
    cache key: `checked_run` replays a recorded PASS when none of a job's
    `extra` inputs changed, and a hand list missed the newly landed
    `fire_repr_printable.inc` (bug:SUITE_repr_printable_inc_cache_key).

    Quoted includes resolve relative to the file that contains them; includes
    that leave the repo or name system headers are not repo inputs and are
    skipped. Sorted, and the entry files themselves are excluded from the
    returned closure.
    """
    seen: set[str] = set()
    stack = list(entries)
    while stack:
        rel = stack.pop()
        if rel in seen:
            continue
        seen.add(rel)
        full = os.path.join(REPO, rel)
        if not os.path.isfile(full):
            continue
        try:
            with open(full, encoding='utf-8', errors='replace') as f:
                text = f.read()
        except OSError:
            continue
        for inc in re.findall(r'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"',
                              text, re.M):
            target = os.path.normpath(
                os.path.join(os.path.dirname(rel), inc)).replace(os.sep, '/')
            if target == '..' or target.startswith('../'):
                continue
            if os.path.isfile(os.path.join(REPO, target)):
                stack.append(target)
    return sorted(seen - set(entries))


RUNTIME_INCLUDES = _runtime_local_includes(RUNTIME_SRC)
# The full input set for any job whose result depends on compiling
# `runtime/fire_runtime.c`: the source, its header, and every local file the
# runtime textually includes (including anything a future generator adds).
RUNTIME_INPUTS = [RUNTIME_SRC, RUNTIME_HDR] + [
    p for p in RUNTIME_INCLUDES if p != RUNTIME_HDR]
CORO_RUNTIME = [
    'runtime/fire_coro.c', 'runtime/fire_coro.h', 'runtime/fire_coro_ctx.h',
    'runtime/fire_coro_ctx_aarch64.S', 'runtime/fire_coro_ctx_generic.c',
    'runtime/fire_coro_gen.c', 'runtime/fire_async_sched.c',
    'runtime/test_fire_coro.c', 'runtime/test_fire_coro_ctx.c',
    'runtime/test_fire_coro_exc_stub.c',
    # test_coro_runtime.py's own remaining two subjects. They were missing
    # here, so `coro`'s checked_run cache key did not cover them: editing
    # either one replayed a recorded PASS instead of re-running it, which is
    # the same class of hole as the two unregistered generator suites.
    'runtime/test_fire_coro_gen.c', 'runtime/test_fire_async_sched.c',
    'runtime/test_fire_future.c',
]
MOJO_MAIN = 'fire.py'
PY_FILES = ['fire.py', 'fire_compiler.py', 'myinterpreter.py',
            'module_loader.py', 'fire_main.py', 'generated_dispatch.py']


# Whether the last `tracked_mojo_files()` call really enumerated git's index
# rather than falling back to a directory glob. Recorded because the two
# produce item lists that differ in exactly the way that caused the flake
# (transients included), and a log that cannot tell them apart is a log that
# cannot be used to explain one.
_MOJO_FILES_ARE_TRACKED = False


def _glob_mojo_files(root: str) -> list:
    """The pre-git enumeration, kept as the fallback. One definition, called
    from both failure paths below, so the fallback cannot drift into a third
    shape."""
    return sorted(
        [os.path.basename(p) for p in glob.glob(os.path.join(root, '*.mojo'))]
        + [os.path.relpath(p, root)
           for p in glob.glob(os.path.join(root, 'mojo', '*.mojo'))])


def tracked_mojo_files(root: str = REPO) -> list:
    """Every top-level and `mojo/`-level `*.mojo` that GIT TRACKS, sorted.

    This replaced a `glob.glob(REPO + '/*.mojo')`, and the glob was one half of
    a real flake (the other half was the writer it raced; see
    test_ab_native.py's scratch-dir handling). A glob enumerates whatever is
    *in the directory* at plan time, and this repo root is a shared, writable
    scratch surface: the `ab-native` job writes `_abt_<case>.mojo` here while
    it runs. So a plan built during that window listed one of those transients
    as a `bootstrap-stage*-dumps` item, and the job that then deleted it (its
    `finally`, or a `memcap` kill of the whole tree) failed that item with
    `Error reading ../_abt_minimal_main.mojo: [Errno 2]` — which SKIPPED the
    entire bootstrap chain behind it. Measured 2026-09-29, integrator gate
    round 6.

    `git ls-files` is the fix rather than a scratch-pattern exclusion list, for
    a reason beyond the obvious one. An exclusion list is a denylist that has
    to learn the name of every future transient, and the next one would come
    from some job that never heard of the list; "is this file tracked source?"
    is a property that holds for every item and needs no maintenance. It also
    does not hide the other way a tracked file goes missing — a worktree that
    never had it, or one deleted between the plan and the launch — which
    `Fanout.items_are_files` now reports as a named per-item FAIL, so the
    enumeration and the existence check reinforce each other rather than one
    masking the other.

    `:(top,glob)` is load-bearing, not decoration: a git pathspec matches at
    any depth by default, so a bare `*.mojo` would also pull in all 54
    `formal/examples/*.mojo` and every stdlib file, silently turning a 41-item
    sweep into a 664-item one. Sorted explicitly because the fan-out's job
    order is the plan's order, and a reproducible plan is worth more than
    git's incidental ordering.

    Falls back to the glob where git is unavailable (a source tarball, a
    vendored copy) because refusing to run would be a worse failure than the
    one being fixed — and `_MOJO_FILES_ARE_TRACKED` makes the fallback visible
    in the run log, so such a run is never mistaken for a tracked one.
    """
    global _MOJO_FILES_ARE_TRACKED
    out = subprocess.run(
        ['git', '-C', root, 'ls-files', '-z', '--',
         ':(top,glob)*.mojo', ':(top,glob)mojo/*.mojo'],
        capture_output=True, text=True)
    if out.returncode == 0:
        found = sorted(p for p in out.stdout.split('\0') if p)
        if found:
            _MOJO_FILES_ARE_TRACKED = True
            return found
        # An empty result from a SUCCESSFUL ls-files is indistinguishable from
        # a pathspec this git does not understand, and `plan_for` raises on a
        # fan-out with no items — which would read as a bug in the runner.
        # Fall through to the glob rather than fail opaquely.
    _MOJO_FILES_ARE_TRACKED = False
    return _glob_mojo_files(root)


# Every source the bootstrap stages dump: the tracked top-level `*.mojo`, the
# tracked `mojo/*.mojo` (currently none), and the core .py files.
MOJO_FILES = tracked_mojo_files()
BOOTSTRAP_INPUTS = MOJO_FILES + PY_FILES

# Codegen sources: an edit to any of these can change every generated .ci, so
# they belong in every cached check's key. This is now the only copy of the
# list the Makefile called GIMPLE_SOURCES.
GIMPLE_SOURCES = (
    ['gimple_codegen.py', 'ownership_check.py', 'ownership_destruct.py',
     'host_python.py']
    + sorted(os.path.relpath(p, REPO)
             for p in glob.glob(os.path.join(REPO, 'mojo', 'middle', '*.py')))
    + sorted(os.path.relpath(p, REPO)
             for p in glob.glob(os.path.join(REPO, 'mojo', 'backend_gimple', '*.py')))
    # The IR the backend builds statements with (mojo/ir/build.py and the
    # Instr/Type shapes it returns) is codegen too: a change there can change
    # every generated .ci, so it belongs in every cached check's key.
    + sorted(os.path.relpath(p, REPO)
             for p in glob.glob(os.path.join(REPO, 'mojo', 'ir', '*.py'))))

# ── Named memory buckets ─────────────────────────────────────────────────────
# Ceilings in GB, applied to a job's whole process TREE (memcap sums the tree
# because mojoc spawns `gcc -fgimple` children, and a cap that watched only
# the parent would let the real cost hide in a child). Every test that runs a
# mojoc binary — or a whole-closure compile standing in for one — names a class
# here, including the ones whose measured peak is well under 10 GB: a cheap
# cap on a small job costs nothing, and it turns a future 2x regression into a
# RESOURCE verdict instead of a machine-destroying one.
#
# THE NUMBERS ARE CEILINGS, NOT TARGETS, and a ceiling is also a RESERVATION
# (see `reserved_gb`): a job reserves its class out of one machine-wide budget
# before it is spawned. So a class is a claim on the machine, and a class that
# is 25x the job's measured peak is not a safety margin — it is 25 other jobs
# that cannot run at the same time. That is why every job's class below is
# assigned from a MEASUREMENT (`MEASURED_PEAK_GB`) rather than from the shape
# of the workload it resembles, and why the class ladder has a rung below
# `small` at all:
#
#   tiny     4 GB. A python check, a snippet compile, or a single `--dump` of
#            one source file. The measured peaks at this end of the registry
#            are 0.2-1.5 GB (`MEASURED_PEAK_GB`), so 4 covers the largest of
#            them with 2.7x. It exists because `small` was the floor, and that
#            floor was documented for a mojoc run over the A/B corpus — the
#            one workload in the tree that turned out not to fit it (9.4 GB on
#            2026-09-29, a guaranteed RESOURCE, and a class that still had to
#            keep covering the cheap end).
#   small    8 GB. A mojoc run over a snippet-sized input, a pure-python check
#            that compiles snippet-sized programs, and the whole-closure
#            self-compile as it measures TODAY (`selfhost` 4.4 GB, `mojoc`
#            4.9 GB). It is also the class a job that names nothing gets.
#   module   24 GB. One module of the compiler's own closure compiled by a
#            compiler we did not measure here, plus the honest "we do not know
#            how much of a compiler this runs" class: `prooflib` hands the job
#            to LEAN, whose 27 MB .olean is a real typechecker's memory, and
#            `tools/ab_run_one.py` caps each per-file A/B compile at this same
#            number for the same reason.
#   program  55 GB. The measured peak of `native-dumpfull` (31.3 GB) with
#            headroom, and `ab-aside`/`ab-bside`/`ab-native` with it.
#   stage    96 GB. Kept as the ceiling for a genuine whole-transitive-closure
#            self-compile plus a `gcc -fgimple` over the resulting 40 MB
#            translation unit — the shape it was written for, which no job in
#            this registry has any more (those workloads measure 1.4-4.9 GB,
#            below, which is 20-70x under it).
#
#            It is EMPTY again, and that is a fact about the tree rather than a
#            goal: the workloads it was written for measure 1.4-4.9 GB (below),
#            20-70x under it. The one job that measured above `program` is
#            `formal` — 46.2 GB over 32 concurrent Lean processes on the
#            93-proof formal/examples corpus, registered at `small` (8 GB) and so
#            RESOURCE-killed on every run — and it is deliberately NOT here:
#            46.2 is summed tree RSS and reads high, `program` (55 GB) covers
#            the measurement at 1.19x, and `stage` would reserve the entire
#            ledger for one job and make it unadmittable on a 64 GB budget.
#            That exception is `CLASS_ABOVE_PEAK`, with its reason, and the
#            measurement that would settle it is
#            measurement that would settle it is the unique-memory instrument
#            (procrun.tree_usage_unique, fixed by the work on formal's peak).
#            rung stays because MEMLIMIT_GB=96 has to mean something.
#
# `program` and `stage` used to be justified by "55.8 GB healthy / 192 GB
# runaway" and "the largest footprint ever observed completing a self-compile
# is ~96 GB". Those are real observations — 2026-09-25/26, days before the gate
# below — but the second is a *footprint* probe and every ceiling here is
# enforced against summed RSS, and neither has been re-measured since. The
# measurement a ceiling is actually enforced against is in `MEASURED_PEAK_GB`,
# read off the run log by the same wrapper that does the killing.
#
# Override with MEMLIMIT_GB (absolute, all classes) or MEMLIMIT_GB=0 (no cap at
# all, loudly).
# `small` (8 GB) is the rung the `check` bucket's PEAK job sits on: `selfhost`
# measures 4.6 GB, the 1.5x standard asks for 6.9, and the ladder covers that
# with `small` (8) — the standard rung itself. It sat one step below, on
# `mid` (6), because the owner asked for the check peak to carry 6 rather
# than 8 (2026-10-11, deviation registered in `CLASS_ABOVE_PEAK`); the
# measurement grew past `mid`'s 1.5x coverage on 2026-10-20 and the ratchet
# re-classed it to the standard rung. `small` stays 8 for the jobs that take
# the default and for everything else that names it.
MEMCLASS = {
    'tiny': 4,
    'mid': 6,
    'small': 8,
    'module': 24,
    'program': 55,
    'stage': 96,
}

# The wall-clock limit (minutes) a job of each class gets when it runs under a
# wrapper. memcap's own default is 20 and cannot be disabled, so a wrapper that
# named only the memory ceiling killed every whole-closure compile at 20 minutes
# (exit 124) — including the `make mojoc` recipe, which is the one that goes
# over on a loaded machine. Bigger ceilings are the heavier jobs, and they get
# the longer clocks. Keyed by the SAME class names as MEMCLASS, and
# test_suite.py checks the two tables agree, so a class cannot gain memory and
# keep the old clock. Override the whole mechanism with MEMLIMIT_GB=0 (which
# drops the wrappers entirely) or by passing --minutes to memslot directly.
MEMCLASS_MINUTES = {
    'tiny': 20,
    'mid': 30,
    'small': 30,
    'module': 60,
    'program': 90,
    'stage': 120,
}

# The line above which a class is a DEBT rather than a ceiling. The owner's
# standard is that anything over 3-4 GB in this compiler is a bug, not a fact
# about the workload, so a job that has to be given more than this carries a
# `memwhy` naming the reason and pointing at the doc that says the class should
# not have to be that big. Enforced by test_suite.py, not by a comment: a
# comment is a promise nobody checks, and this one is the difference between a
# reservation and a wish.
MEM_DEBT_GB = 4.0
MEM_DEBT_DOC = 'doc/POLICY_memory_over_4gb.md'


def needs_memwhy(spec) -> bool:
    """Must this job carry a `memwhy`?

    Two ways to be over the debt line, and neither of them is "the class table
    has a big number in it":

      * the job is MEASURED above the line, so it really does use that much
        (`native-dumpfull` at 31.3 GB), or
      * the job is given a class above `small` with nothing measured behind it
        — an unbacked claim on the machine, which is the same thing wearing a
        different hat.

    A job on `DEFAULT_MEMCLASS` is neither: the default is one documented
    decision, sized for a snippet-sized python check, taken once for the 57
    jobs that inherit it. Requiring a reason there would be requiring 57
    copies of the same sentence, and a rule that fires on almost everything is
    a rule nobody reads.
    """
    peak = measured_peak(getattr(spec, 'name', ''))
    if peak:
        return peak[0] > MEM_DEBT_GB
    return MEMCLASS[memclass_for(spec)] > MEMCLASS[DEFAULT_MEMCLASS]

# ── Measured peaks: the ratchet's input ──────────────────────────────────────
# Peak RSS in GB of a job's whole process tree, as `tools/memcap.py` measured it
# — which is the same instrument that enforces the ceiling, so these are the
# numbers the ceilings are compared against, not a `ps` reading taken after the
# fact. Read off the run log's `MEMORY:` table.
#
# `MEASURED_RUN` names the run they came from, and it is the first line of the
# table for a reason: a measurement with no run attached is a rumour, and a
# ratchet built on a rumour is how a 55 GB workload ends up capped at 4 GB. The
# next full `make gate` replaces this table wholesale, and the floor check in
# test_suite.py (a class must cover its recorded peak) is what notices if
# somebody adds a measurement and forgets to move the class.
MEASURED_RUN = ('tools/suite.py type-string-ratchet, 1 test, 2026-12-31, master '
                'b4fc993b5')

# `measured`: read off that run for this job.
    # The two `selfhost-memory*` rows are DELIBERATELY absent rather than
    # unmeasured-by-omission, and the reason is worth stating where a reader
    # looks for them: both `deps=['mojoc']`, and `mojoc` does not exist in a
    # fresh worktree — it is `fire.py build fire.py`, a whole-closure
    # self-compile, which is the integrator's to run and not a measurement
    # session's. So their peaks cannot be taken without first doing the heavy
    # thing they exist to measure, which is circular and expensive.
    #
    # What IS known about them is recorded where it belongs, on their own
    # registrations: `selfhost-memory-fire` carries a 12.2 GB measurement from
    # doc/MEMORY.html section 11, and the 2026-10-07 gate read 0.5 GB because
    # `mojoc --dump-full` died early (TypeError, no .ci) and the test asserts the
    # peak rather than the exit code. Neither number is in this table, because
    # neither is a measurement of a run that finished — which is the only kind
    # this table claims to hold. `MEM_DEBT_DOC` carries the debt.
    #
# `derived`:  the same command over the same inputs by the same engine, so the
#             measurement is the same measurement — `stage3`'s fanout is
#             `stage2`'s argv with a different path prefix, and a per-file
#             dump cannot cost more than the whole-closure dump of the same
#             sources. Labelled rather than silently merged, because "derived"
#             is a weaker claim and a reader is entitled to see which is which.
MEASURED_PEAK_GB = {
    'native-dumpfull':             (10.4, 'measured'),
    'ab-native':                   (20.5, 'measured'),
    'selfhost':                    (7.9, 'measured'),
    # 2026-11-22/23: `mojoc` compiles the compiler's WHOLE import closure, so its
    # peak depends on the class it is given. At the old `small` (8 GB) class a run
    # was RESOURCE-capped -- 8.0 GB there is a LOWER bound, not a measurement --
    # and the 4.9 GB figure before that was a snippet-sized input. Both the
    # registration (`mem='module'`) and the Makefile recipe now use `module`
    # (24 GB), under which the job completes: measured peak 9.5 GB across the
    # process tree (550.7 s; an earlier partial run read 9.2 GB).
    'mojoc':                       (9.5, 'measured'),
    'stdlib-syntax':               (4.4, 'measured'),
    # 2026-11-28: a pure-Python `symtable` read of the compiler's own sources,
    # no build and no subprocess; 0.1 GB, 2.5 s.
    'compiler-source-names-bound': (0.1,  'measured'),
    # 5.58 GB was this job's number until 2026-11-21, when the cause was found
    # rather than just measured: a single case compiled the compiler's WHOLE
    # import closure (147 MB of C, 681 s, 8.06 GB cold). It now compiles the
    # runtime signature table alone, and the job measures 0.7 GB for its whole
    # process tree on a cold CAS cache (368 s) and 0.4 GB warm (119 s). The
    # 1.3 -> 2.3 -> 5.58 GB growth that was recorded here as an "unresolved
    # compiler memory regression" was that ONE whole-closure compile, not a
    # drift in the builds this job exists to exercise.
    'sqliteruntime':               (0.7, 'measured'),
    'bootstrap-stage1-transitive': (16.2, 'measured'),   # 2026-11-29 gate: RESOURCE at 8 GB; a floor, not a verdict
    'bootstrap-stage2-cc':         (4.1, 'measured'),
    'bootstrap-stage2-dumps':      (0.7, 'measured'),   # per item
    'ptrreg':                      (0.4,  'measured'),
    'ptrreg-boxed-str':            (0.4, 'measured'),
    'runtimediff':                 (0.3,  'measured'),
    'interp-tokenizer-oracle':     (0.1,  'measured'),   # 67 texts, ~1 s
    'modcache':                    (1.2,  'measured'),
    'stdlib-dylib':                (1, 'measured'),
    'bootstrap-dylib-build':       (11.9, 'measured'),   # 2026-12-11, 26 min, -j6
    'bootstrap-dylib-use':         (9.7, 'measured'),    # 2026-12-11, 12 min, -j6
    'bootstrap-stage1-dumps':      (0.3, 'measured'),    # per item, 3 ok items of 2-4 s
    'bootstrap-stage2-transitive': (30, 'measured'),    # the binary's whole-closure dump
    'bootstrap-stage3-dumps':      (0.7, 'measured'),    # from stage2-dumps
    'bootstrap-stage3-transitive': (30, 'derived'),     # from stage2-transitive (same binary shape)
    # The eight formal host-module suites, measured one at a time under
    # `tools/memslot.py --gb 8` on 2026-09-30, arm64, python 3.14.7. The peak
    # is memcap's own poll of the whole process tree (`procrun.tree_rss`, the
    # shared measurement memcap enforces with) — the same instrument as every
    # row above, and the reason these are 0.04-0.21 GB rather than the 24 or 96
    # their shape ("builds a compiler, links it") would have earned.
    #
    # Recorded to two decimals because that poll has a 0.5 s sample and a whole
    # case is 4-7 s, so a tenth-of-a-GB reading is three or four samples. The
    # ladder's floor class covers 0.21 GB 19x over, so the precision is not
    # load-bearing for the class — it is here so `--list` prints a number
    # somebody measured instead of one somebody guessed.
    'formal-argparse':  (0.21, 'measured'),   # 11 images, the largest of the eight
    'formal-hashlib':   (0.10, 'measured'),   # 390 s cold, 36 s warm
    'formal-struct':    (0.08, 'measured'),
    'formal-os':        (0.2, 'measured'),
    # Registered 2026-10-07 (import-and-compare) at the 0.17 s-era 0.08 GB.
    # Refreshed 2026-12-13 on a clean tree at master 70f644689, after the
    # census repair b2e7e65a3 re-enabled the job green at 463 checks: the
    # runner's own tree (checked_run wrapper + test, fresh --no-cache path),
    # `procrun.tree_rss` polled at 20 ms under `tools/memslot.py --gb 8`, max
    # of 3 runs 0.153 GB -> 0.15 (the test process alone: 0.11). The suite's
    # memcap reads 0.2 for the same tree — this number at its 0.1 GB report
    # resolution. The refresh is manual because the row cannot wait on a gate
    # run: `--apply-peaks` trusts only PASS suite runs >= MIN_MEASURED_SECS
    # (2 s), a cached replay records no peak, and the job's suite-measured
    # wall straddles that boundary with load (2.2 s on a busy machine here;
    # the tree itself is ~0.5 s). Re-verified at landing (a20n277 ADAPT,
    # master 73650596f, 2026-12-14): subject still 463 PASS / 0 FAIL under
    # `memslot --gb 8`, memcap peak 0.2 GB — the measured row stands.
    'formal-doc-truth': (0.15, 'measured'),
    'formal-sys':       (0.06, 'measured'),
    'formal-time':      (0.2, 'measured'),
    'formal-frame-len': (0.05, 'measured'),
    'formal-toplevel':  (0.04, 'measured'),
    # The four that arrived after that count, measured the same way the same
    # day (arm64, python 3.14.7, one at a time under `tools/memslot.py --gb 8`).
    # `formal-os-backing` is the cheapest formal suite in the tree and
    # `formal-dataclasses` the most expensive of these four, and neither is
    # close to a class boundary — which is the point of writing the number
    # down rather than inheriting a class from a resemblance.
    'formal-os-backing':   (0.06, 'measured'),
    'formal-module-attr':  (0.07, 'measured'),
    'llm-reference':       (0.07, 'measured'),   # 31 cases of pure CPython
    'formal-dataclasses':  (0.10, 'measured'),
    'formal-namedtuple':   (0.10, 'measured'),
    # Five that were registered and in NO BUCKET, so nothing ran them; each was
    # measured once, alone, the same way, before being given a class and a
    # bucket. The two at 0.01 are under what a 0.5 s poll resolves across a
    # 0.5 s job, and are written down rather than rounded up to look measured.
    'arm64-encoders':      (0.04, 'measured'),   # 15.1 s of `as` round-trips
    'dec-while-pattern':   (0.01, 'measured'),   # pure python, 0.0 GB under memcap
    'cli-usage-text':      (0.04, 'measured'),   # 1.1 s
    'ownership-destruct':  (0.01, 'measured'),   # 0.5 s, 113 fixture cases
    'x86-decode':          (0.01, 'measured'),   # 0.5 s, one round-trip check
    'md2html':             (0.01, 'measured'),   # 0.5 s, 14 unittest cases
    # The ten the batch merge left unregistered, measured 2026-10-01 on this
    # tree the same way — one at a time under `tools/memslot.py --gb 8`, arm64,
    # python 3.14.7 — except that `tools/memcap.py`'s own report rounds to
    # 0.1 GB and eight of the ten are under it, so the peak here is
    # `procrun.tree_rss` polled every 50 ms instead: the same instrument memcap
    # enforces its ceiling with, at a finer interval. Two decimals for the same
    # reason the rows above carry two.
    #
    # `formal-json` is 4.5x every other one of the ten and is still `tiny`, which
    # is the number worth having written down: a class assigned from "it builds
    # images like the others" would have been a guess, and a guess here is a
    # machine-wide reservation.
    'formal-json':            (0.37, 'measured'),   # 31 s, 10 groups
    'formal-pathlib':         (0.08, 'measured'),   # 15 s, 7 groups
    'formal-target-queries':  (0.08, 'measured'),   # 5 s, 25 cases
    'formal-small-hosts':     (0.08, 'measured'),   # 5 s, 4 groups
    'formal-specialization':  (0.07, 'measured'),   # 1 s, 6 cases
    'formal-method-param-field': (0.07, 'measured'),  # 21.5 s, 35 cases
    'formal-external-call':   (0.08, 'measured'),   # 3 s, 29 cases
    'formal-receiver-position': (0.07, 'measured'),  # 16 s, 38 cases (was "2 s, 12 cases")
    'formal-value-model':     (0.07, 'measured'),   # 9 s, 19 cases
    'formal-python-objects':  (0.6, 'measured'),    # 4 builds of 150 MB at a time (2026-12-22)
    'formal-pydiff-ratchet':  (0.9, 'measured'),    # 42 s, 8 builds at a time (memcap peak, 2026-12-21)
    'formal-x86-dylib':       (0.09, 'measured'),   # 2 s, 9 cases
    # The x86-64 PARITY differential, measured 2026-10-06 under
    # `tools/memslot.py --gb 8`: 30 s and 0.1 GB peak across the tree, 83 cases
    # x 2 backends, every image built `--formal --no-prove` and RUN, the x86-64
    # half under Rosetta.  `tiny` from that number rather than from the shape.
    'formal-x86-parity':      (0.1, 'measured'),
    # The x86-64 MACHINE MODEL against the hardware, which had never been run
    # by anything: `formal/x86_64_model_test.py` is spelled `*_test.py` and the
    # estate check's walk counted only `test_*.py`, so it was in no bucket and
    # no suite. Measured one at a time under `tools/memslot.py --gb 8` on
    # 2026-10-02, arm64 host (the job itself is x86-64 + Rosetta), ~20 min for
    # 45 sequential formal builds, 45 Rosetta runs and one `lean` `#eval!` over
    # all 180 runs. 1.4 GB is memcap's own tree poll — the instrument every
    # other row here uses — and it is 2.9x under `tiny`, which is the number
    # worth having: this is the job whose SHAPE (45 builds plus a Lean
    # interpreter run) argues for `stage`, and its measurement says `tiny`.
    'formal-x86-machine-model': (1.4, 'measured'),
    # The x86-64 END-TO-END termination sweep, which was registered, was in two
    # buckets, and was red in BOTH with nothing to say so — 26 of 26 `terminates`
    # cases failing and no gate job running the file at all (fixed 2026-10-05,
    # `formal43-x86-endtoend-red`; its queue entry was deleted with that fix).
    # Measured 2026-10-05 under `tools/memslot.py --gb 8`
    # on the 93-program corpus, ~55 min: 6.1 GB peak across the process
    # tree by memcap's own poll, which is the row's value here. The 2026-12-21
    # sequential-emission rewrite reduced the per-proof peaks to wide_expr
    # 3379 MB, wide_recv 3277 MB, list_literal_index 2970 MB (all rc 0 under
    # `-M 6144`); the suite-level tree peak has not been re-measured yet, so
    # this row stays at the last measured value and the class stays `module`
    # until `--apply-peaks` reads a fresh suite log.
    'formal-x86-endtoend': (6.1, 'measured'),
    'formal-x86-cost-baseline': (0.2, 'measured'),  # 2026-12-14 measurement under `tools/memslot.py --gb 8` suite job (`--no-cache -j1`): 0.2 GB peak (build/suite.log), 2 tests OK in ~2.3 s; pins are host-format-aware (Mach-O wide 385818 / list 311393 as of 2026-12-23, Linux ELF 382632 / 309398); supersedes the 2026-12-12 0.10 GB registration probe made while pins were stale
    # 2026-12-24 registration measurement under `tools/memslot.py --gb 8`:
    # memcap peak 0.3 GB across up to 3 procs, ~6-8 s, 27 unittest cases
    # (14 expected failures, no Lean process started).
    'formal-lean-proof-memory-ceiling': (0.3, 'measured'),
    'formal-elf-runtime-bind-wiring': (0.1, 'measured'),  # 2026-12-12 first registration measurement under `tools/memcap.py --limit-gb 4`: 0.1 GB peak, ~13 s, 9/9 checks passed, exit 0
    'formal-elf-exit-status': (0.1, 'measured'),  # 2026-12-12 first registration measurement under `tools/memcap.py --limit-gb 4`: 0.1 GB peak, ~1.9 s, 47/47 checks passed, exit 0
    'formal-elf-needed-roundtrip': (0.02, 'measured'),  # 2026-12-12 first registration measurement under `tools/memcap.py --limit-gb 4`: memcap peak 0.0 GB (maxRSS 18 MB), ~0.8 s, 7/7 checks passed, exit 0
    'formal-elf-runtime-bind': (0.05, 'measured'),  # 2026-12-12 first registration measurement under `tools/memcap.py --limit-gb 4`: memcap peak 0.0 GB (maxRSS 45 MB), ~1.4 s, SKIP 0/0 on darwin by design, exit 0
    'formal-elf-runtime-run': (0.1, 'measured'),  # 2026-12-13 first registration measurement under `tools/memslot.py --gb 8`: memcap peak 0.1 GB, 10/10 host-independent checks passed (execution SKIP on darwin by design), exit 0
    # The eleven `expect=`-marked tests that were registered and in NO BUCKET,
    # so no run ever executed them and no `expect=` anti-rot could fire on any
    # of them (that bug's doc, deleted with its fix). Same
    # instrument and the same day as the rows above: one at a time under
    # `tools/memslot.py --gb 8`, `procrun.tree_rss` polled every 50 ms, because
    # all eleven are under what memcap's own 0.1 GB report resolves.
    #
    # Every one is `tiny` by 20x or more, which is the number worth having
    # written down: each of these compiles and RUNS real programs (they are the
    # compiled-path async/await and coroutine coverage), so a class assigned
    # from what they resemble would have been `module` or `small` — a
    # machine-wide reservation of 8-24 GB for a job that peaks at 0.18.
    'async-runtime-scaffold':  (0.18, 'measured'),   # 1.0 s, 2 cases
    'mutable-async-capture':   (0.14, 'measured'),   # 2.8 s
    'taskgroup':               (0.14, 'measured'),   # 3.4 s
    'transitive-closure-capture': (0.14, 'measured'),  # 2.6 s
    'async-void-return':       (0.12, 'measured'),   # 2.5 s
    'async-with-lock-guard':   (0.12, 'measured'),   # 2.8 s
    'coro-future-await':       (0.12, 'measured'),   # 15.4 s, 17 cases
    'nested-async-generic':    (0.12, 'measured'),   # 2.8 s
    'coro-detached-async':     (0.11, 'measured'),   # 1.8 s
    # The pure-parser pin registered with its fix (2026-11-22): 0.6 s, 2 cases,
    # and 25.9 MB maximum RSS by `/usr/bin/time -l` (below memcap's 0.1 GB
    # report, hence the finer instrument). `tiny` is 133x the recorded value,
    # which is the ladder's floor and therefore the exception `--list` names
    # rather than a class assigned from a resemblance.
    'coro-paramflow-cycle':    (0.03, 'measured'),
    'regression-param-callee-unpack-spread': (0.03, 'measured'),   # 0.0 GB, pure-Python fake-generator pin
    'x86-containers':          (0.06, 'measured'),   # 47.6 s, 60 cases x 2 backends
    'gimple-async-runner':     (0.2, 'measured'),   # 93.8 s, 41 cases
    # …and the three that were registered, ungated, and NOT expect-marked —
    # the wider census; that doc is deleted with its fix.
    # All three measured GREEN before being given a bucket, which is the only
    # reason they are cheap to gate: a registration nobody runs cannot be
    # known to pass.
    'metalgpu':                (0.37, 'measured'),   # 117 s cold, GPU + clang
    'x86-examples':            (0.6, 'measured'),   # 33 s, every formal/examples
    'new-syntax-parse':        (0.02, 'measured'),   # 0.1 s, 87 parser cases

    # Two suites the estate check caught with no spec naming them, measured
    # 2026-10-02 the same way (one at a time under `tools/memslot.py --gb 8`,
    # arm64, python 3.14.7) before being registered rather than excused: at
    # 8.5 s and 2.8 s they are the CHEAPEST formal coverage in the tree, and
    # `formal-receiver-position`'s own 2 s is the nearest neighbour. The
    # alternative — a 39th entry in `test_suite.py`'s UNREGISTERED — would
    # have been a permanent excuse for a test that costs less than the poll
    # that measures it.
    'formal-read-before-store': (0.08, 'measured'),  # 8.5 s, 61 cases, no builds
    'formal-receiver-spelling': (0.08, 'measured'),  # 2.8 s, 3 differential cases
    # …and `formal-bracketed-method-field-set`, registered 2026-10-04 off the
    # same measurement (`/usr/bin/time -l`, 3.73 s real, 52 559 872 B maximum
    # RSS): 26 rows of a struct's field set, both backends for the last two, no
    # Lean. It was in `test_suite.py`'s UNREGISTERED under the reason for the
    # per-construct suites that build and run for MINUTES, which is not a
    # measurement of this file.
    # Peak re-measured 2026-12-11 to 0.2 GB under memslot (27/27 PASS;
    # memcap tree total, the same instrument/reading the wall-budget round
    # recorded for this file) — this row does NOT take its run from
    # MEASURED_RUN above, whose "rows outside that run keep their earlier
    # provenance" covers it. 0.05 was the registration-day `/usr/bin/time -l`
    # reading at the top of this comment.
    'formal-bracketed-method-field-set': (0.2, 'measured'),  # 27 cases
    # …and `formal-reproducible`, measured on the day it was registered under
    # `python3 tools/memslot.py --gb 8 -- python3 test_formal_reproducible.py`:
    # 3.9 s, `PASS=7 FAIL=0`, memcap `peak 0.1 GB`. Twelve formal builds across
    # both backends (four of them in child processes, so the peak is the tree's
    # and not one process's) and no Lean — which is why it sits with the 4-7 s
    # rows above rather than with the `formal-argparse` ones.
    'formal-reproducible': (0.1, 'measured'),  # 3.9 s, 12 builds, both backends
    # …and `formal-field-walk`, the third file the estate check named, measured
    # 2026-10-04 the day it was registered. `/usr/bin/time -l` rather than
    # memcap's own poll, because the run is 0.08 s long and a poll with a 0.5 s
    # sample cannot see a process that is gone before the first tick — memcap
    # reports `peak 0.0 GB` three times out of three. Same quantity (maximum
    # RSS of the tree), measured by the kernel instead of by a sampler, and
    # three runs agreed to within 2 MB: 30.4, 29.8, 30.3.
    'formal-field-walk': (0.03, 'measured'),  # 0.08 s, 3 cases, no builds
    # …and `formal-host-import-wall`, the fourth file the estate check named
    # (2026-10-04, with `work/formal27-6`'s tool), measured the same way:
    # three runs, `/usr/bin/time -l` because 0.46 s is shorter than memcap's
    # own poll interval. 0.46-0.47 s wall and 48.3-50.1 MB maximum RSS —
    # `tiny` by 80x over its 4 GB ceiling.
    'formal-host-import-wall': (0.05, 'measured'),  # 0.46 s, 17 cases
    # …and `formal-per-struct-asks`, named by the same estate check on the same
    # day and for the same reason — a test in NO bucket and NO `UNREGISTERED`,
    # so seven assertions about a per-FUNCTION ask of a per-STRUCT table were
    # red in nobody's tally. Measured the same way: 0.95-0.98 s and 42.1-42.5 MB
    # maximum RSS over three runs, `tiny` by 95x, no build and no Lean (it
    # measures `formal/model.py`'s own predicates with the per-struct tables
    # stubbed).
    'formal-per-struct-asks': (0.04, 'measured'),  # 0.96 s, 7 checks
    # `formal-glob` is the other file the same estate check named on 2026-10-04,
    # measured the same way (three runs, two instruments): 40.7 s wall and
    # 65.6 MB maximum RSS, which memcap's own poll rounds to the 0.1 GB its
    # `%.1f` prints and this table records — so the number here is the kernel's.
    'formal-glob': (0.07, 'measured'),      # 40.7 s, 6 groups, 2 backends
    # …and `formal-shlex`, registered with the module it covers, on the one fact
    # that decides its bucket: it runs no Lean.  Measured 2026-10-04 the same
    # way, 5 groups and 61 re-splits by CPython's own `shlex.split`.
    'formal-shlex': (0.1, 'measured'),
    # …and the third the estate check caught, on the merge of the formal5 batch
    # (2026-10-02): `test_formal_core_hostmods.py`, measured one at a time
    # under `tools/memslot.py --gb 8` before being named, like the two above.
    'formal-core-hostmods':  (0.1,  'measured'),   # 25 s, 6 groups
    # …and the two `work/formal12-hostmods-subprocess` brought in, measured the
    # same way one at a time under `tools/memslot.py --gb 8` on 2026-10-03:
    # `tempfile` 35.8 s over 7 groups and `textwrap` 15.8 s over 4, both
    # building and RUNNING a formal image per group on both architectures.
    'formal-tempfile':       (0.051, 'measured'),
    'formal-textwrap':       (0.050, 'measured'),
    # …and the census instrument from `work/formal14-proofs-breadth`, measured
    # the same way: 7.9 s, no Lean, and the largest of the three new ones at
    # 0.135 GB because 22 of its 60 items compile a formal image.
    'formal-proof-breadth-tool': (0.135, 'measured'),
    # …and the proof-regression ratchet with its instrument, measured the same
    # way (one at a time, arm64, python 3.14.7). The instrument is 46
    # assertions over the tool's own logic and the committed baseline: 0.45 s
    # and 55 MB by `/usr/bin/time -l`, three runs within 3 MB of each other
    # (53.4 / 54.6 / 56.3) — `/usr/bin/time` rather than memcap's poll for
    # `formal-field-walk`'s reason, the run is shorter than one poll interval.
    # The ratchet itself is TWO numbers and the class comes from the larger: on
    # a warm `formal/lean.py` verdict cache — the state every repeat run of this
    # repository is in, since a verdict is content-addressed on the proof's
    # exact bytes — the 52 Lean checks are ~0.1 s each, the whole job is **4.6 s
    # and 0.076 GB** by `/usr/bin/time -l` (three runs: 4.54 / 4.56 / 4.66 s and
    # 76.4 / 79.4 / 78.9 MB); with Lean ACTUALLY elaborating (a `--remeasure` pass, which
    # is what a cold tree or any change to a proof generator puts this job into)
    # it is **28 min for 17 of the 52 and 4.4 GB**, the peak being `sqsum`'s one
    # elaboration (167 s of Lean CPU for that row alone).
    # Both are stated because the honest reservation is for the state the job
    # can be in, not the state it was last seen in, and `mem='small'` is 1.8x
    # the larger.
    'formal-proof-census':      (4.40, 'measured'),
    'formal-proof-census-tool': (0.05, 'measured'),
    # …and the one `work/formal13-1` brought in, a pure SOURCE check over
    # `HOST_OWNED_BLOBS` and the `hostmods` it describes: 0.036 GB and 0.63 s,
    # the same cost class as the two below it and measured the same way one at a
    # time under `tools/memslot.py --gb 8`.
    'formal-blob-contract':  (0.036, 'measured'),
    # …and `test_formal_monomorph.py`, which the estate check named on
    # `work/formal15-generic-monomorph` (2026-10-03) and which is registered
    # rather than excused for the reason the three above are: it is 9 s and
    # 0.1 GB across the process tree, it is the only coverage of
    # `doc/ABI.md` §Generics on this path at all, and the alternative would
    # have been a permanent UNREGISTERED entry for a test that costs less than
    # `formal-core-hostmods`'s 25 s.
    'formal-monomorph':      (0.1,  'measured'),   # 9 s, 11 cases
    'formal-operators':      (0.2,  'measured'),   # 42 s, 142 builds, 4 at once
    'formal-simd-vectors':   (0.3,  'measured'),   # 20 cases on two backends
    # …and `formal-optional`, which the branch that wrote the file declared
    # rather than registered (its own task forbade the registry) and this merge
    # registers.  Same measurement, same instrument: 11.4-13.0 s and 0.1 GB for
    # 22 cases on two backends.
    'formal-optional':       (0.1,  'measured'),
    # …and the five the estate check caught on the formal6 merge (2026-10-03),
    # which is the largest it has ever named at once: the eleven branches that
    # merge brought in landed five test FILES with no registration and no
    # excuse, so `suite-self-test` went red naming exactly those five and
    # nothing else — which is the check working, and is why the receipt is here
    # rather than in a doc.
    #
    # Measured the same way as every row above (one at a time under
    # `tools/memslot.py --gb 8`, this tree, python 3.14.7), and with the same
    # instrument for the same reason: `tools/memcap.py`'s own report rounds to
    # 0.1 GB and all five are under it, so the peak is `procrun.tree_rss`
    # polled every 20 ms. `formal-shutil`'s 34.5 s is the largest wall time of
    # the five and it is still a tenth of what `formal-hashlib` costs cold, so
    # the deciding number for every one of them is the same: `tiny`, and not
    # `UNREGISTERED`.
    'formal-admitted': (0.13, 'measured'),   # 10.5 s, 10 groups + the ratchet
    'formal-fcntl':    (0.07, 'measured'),   # 7.0 s, 5 groups, 30 constants
    'formal-math':     (0.09, 'measured'),   # 18.7 s, 8 groups, 20204 isqrts
    'formal-shutil':   (0.09, 'measured'),   # 34.5 s, 9 groups
    'formal-stat':     (0.10, 'measured'),   # 10.4 s, 4 groups, 65547 modes
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'coro':                                   (0.2, 'measured'),
    'coro-nested-capture':                    (0.2, 'measured'),
    'formal-ast':                             (0.1, 'measured'),
    # 0.4 GB was this job's number until 2026-11-21, from a gate that ran
    # BEFORE `test_known_function_not_shadowed_by_global_fnptr` was added: its
    # `import cas` compile inlined the whole compiler closure (123 MB of C,
    # 6.5-6.8 GB) because `cas.stdlib_fingerprint()` imported `module_loader`
    # from inside a function, which RESOURCE-killed the job at this 4 GB class.
    # That dependency is a leaf module now (`stdlib_path.py`); the job measures
    # 0.4-0.9 GB again depending on how many gcc children overlap, and `tiny`
    # covers it either way.
    'gimple':                                 (1.7, 'measured'),
    'gimplegenerators':                       (0.2, 'measured'),
    'runtimere':                              (0.2, 'estimated'),
    'globcompiled':                           (0.2, 'estimated'),
    'gimplerunner':                           (0.2, 'measured'),
    'interporacle':                           (0.1, 'measured'),
    'linkmode':                               (0.6, 'measured'),
    'nonlocal':                               (1.2, 'measured'),
    'refusal-taxonomy':                       (0.2, 'measured'),
    'runner':                                 (0.1, 'measured'),
    'runtimedylib':                           (0.4, 'measured'),
    'silentnoop':                             (0.4, 'measured'),
    'suite-self-test':                        (0.6, 'measured'),
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'comptime-parity':                        (0.3, 'measured'),
    'formal-globals':                         (0.1, 'measured'),
    'formal-link-accounting':                 (0.1, 'measured'),
    'formal-re':                              (0.2, 'measured'),
    'formal-run':                             (0.2, 'measured'),
    'formal-runtime-link':                    (0.2, 'measured'),
    'formal-sweep':                           (0.1, 'measured'),
    # The corpus-wide arm64 formal sweep, which was registered at `small` (8 GB)
    # and could therefore never pass: it is RESOURCE-killed at the ceiling
    # before it finishes. Measured once at MEMLIMIT_GB=96 to find the real
    # number -- 46.2 GB over 1129 s, up to 32 processes -- which is 5.8x its
    # whole class. Trusted despite the run being RED: it ran 1129 s and did all
    # 93 proofs (PASS=34 KNOWN-GAP=31 FAIL=28), and the exit 1 is a stale
    # expected-failure row in the sweep's own report, not a job that died early,
    # so the peak is what the job needs rather than how far it got.
    'formal':                                (46.2, 'measured'),  # 93 proofs, 32 procs
    # The WARM peak, and deliberately not the one its class is sized from: this
    # job calls `ensure_library` itself, so on a cold store it is the 9.0 GB
    # build recorded under `prooflib` above, which is what `mem='module'`
    # covers. 1.5 GB is what it did on the run this row was read from.
    'formal-sweep-truth':                     (1.5, 'measured'),   # warm store, 35 s
    # The one measurement here that is NOT a run of the job as registered, and
    # the reason is in the row: `prooflib` on a WARM tree costs 0.06 GB, because
    # `lib/*.olean` is current and `ensure_library` takes its stamp-valid early
    # return. The number its class has to cover is the build, so that is what was
    # measured: the same `ensure_library` call against a private copy of
    # `lib/*.lean` with its own empty `GMOJO_HOME` cas (so every module really
    # elaborates), polled at 50 ms — 9.0 GB across 5 procs, 281 s for all eight
    # modules. That is the whole RUN, and it is consistent with the 7.8 GB
    # `formal/lean.py` records rather than a correction to it: 7.8 is one
    # `lean` elaborating the largest module alone, and this is that plus the
    # driver's Python half and the other seven modules. The class is sized for
    # the run — `module` (24 GB) covers 1.5x of 9.0 = 13.5, `small` (8) does
    # not, and a RESOURCE verdict on the step every proof job deps on is not a
    # saving. Measured on a copy: the repo's own `lib/` and the shared cas were
    # not written to.
    'prooflib':                               (9.0, 'measured'),   # cold store, 8 modules
    # The nine of this branch's never-measured 36 that `--apply-peaks` CANNOT
    # record, because the runner's own instrument cannot resolve them: they PASS
    # in under `MIN_MEASURED_SECS` (2 s), and `tools/memcap.py`'s report rounds
    # to 0.1 GB. Same instrument as every row above and the reason the earlier
    # sub-0.1 GB batches are written to two decimals — `procrun.tree_rss`, the
    # poll memcap enforces its ceiling with — at 20 ms instead of memcap's 500,
    # one job at a time under `tools/memslot.py --gb 8` on this tree,
    # 2026-10-09, arm64, python 3.14.7.
    #
    # `preflight` is the floor of the whole registry: it imports the parser and
    # the codegen and prints OK, and nothing else in the tree is cheaper.
    'preflight':                              (0.06, 'measured'),  # 0.6 s, 3 procs
    'no-new-casts':                           (0.10, 'measured'),  # 0.7 s
    'rthdrscan':                              (0.11, 'measured'),  # 0.7 s
    'tsolve':                                 (0.05, 'estimated'),  # pure unit tests, no compile
    'gimple-lint':                            (0.50, 'measured'),  # 10 s; four --dump children, the largest (myinterpreter.py) 0.5 GB
    'gir-builder':                            (0.06, 'measured'),  # 2026-12-10 first registration run: one small compile in a single python process (maxRSS 57.8 MB, memcap peak 0.0 GB)
    'pydiff-ratchet':                         (2.30, 'measured'),  # ~3 min; 8 compiles at a time (peak measured 2026-12-13, the run that made the job green again)
    'doc-refs':                               (0.15, 'measured'),  # 1.4 s
    'doc-refs-ratchet-regress':               (0.11, 'measured'),  # 2026-12-11 first registration measurement: procrun.tree_rss polled at 20 ms under memslot --gb 8, peak 0.108 GB over 2 procs; sequential ratchet walks plus one suite import
    'returned-frame-layout':                  (0.09, 'measured'),  # 0.8 s
    'formal-typed-flag':                      (0.08, 'measured'),  # 0.8 s
    'examples-parse':                         (0.09, 'measured'),  # 0.8 s
    'comprehension-parse-shape':              (0.09, 'measured'),  # 0.8 s
    'doc-refs-stale-verdicts':                (0.07, 'measured'),  # 0.9 s
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'memslot':                                (0.5, 'measured'),
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'formal-imports':                         (0.2, 'measured'),
    'formal-interop':                         (0.1, 'measured'),
    # The x86-64 half of the same corpus sweep as `formal`, and it was
    # registered at `small` (8 GB) too, so it was RESOURCE-capped in 2 s at
    # 20.5 GB before it could do anything. It PASSES at the raised ceiling, and
    # `class_for_peak` agrees with the class landed here, so unlike `formal` it
    # needs no `CLASS_ABOVE_PEAK` entry.
    'formal-x86':                             (24.8, 'measured'),  # 80 s, x86-64 corpus
    # Red on 9 of 175 cases and still recorded, for the reason `formal`'s row
    # gives: it ran every case in 77 s, so 2.5 GB is what it needs and not how
    # far it got. The failures are a proof-generation fixture that no longer
    # emits the goal its own harness looks for ("the fixture generates no
    # `q_compiles_correctly_universal` carrying `all_goals (first | done |
    # sorry)`") — a formal lane, not a measurement finding.
    'formal-call-proofgen':                   (2.5, 'measured'),   # 175 cases, 9 red
    # One Lean run of the seq2 nested-merge walk, measured under
    # `tools/memslot.py --gb 8` (peak 4.1 GB, ~96 s, 2026-12-11/12): a single
    # generated proof elaborated by one `lean`, so the peak is the elaborator's,
    # not a fan-out's. `small` (8 GB) is the smallest rung covering 1.5x it.
    'formal-nested-walk':                     (4.1, 'measured'),
    # 6.5 s looked like a skip, so checked before recording: it is not one. The
    # file reports 223 samples over 80 forms, 25 step-lemmas at 52 encodings and
    # 523 hypotheses, the 128-bit divide against exact integer arithmetic, and
    # the shift and multiply against their definitions — it is a MODEL check in
    # pure python and does no Lean, so it is fast rather than empty.
    'formal-x86-model':                       (1.3, 'measured'),   # 223 samples, 80 forms
    # The 321-file stdlib corpus through interpreter and JIT, 2163 s. RED (15
    # pass / 306 fail, mostly unimportable stdlib modules) and recorded anyway:
    # all 321 items ran to completion, so this is what the job needs and not how
    # far it got.
    #
    # The WORST of two runs, because they disagree by half: 34.9 GB at
    # MEMLIMIT_GB=96 and 52.2 GB at `program` — the same 321 items, the same
    # inputs, 2163 s each. `trusted_peaks` keeps the worst for exactly this
    # reason, and a class sized to the smaller of them would be a coin flip.
    # The spread is the finding; see
    # PERF_stdlib_tests_peaks_35_to_52gb_on_the_same_run.
    'stdlib-tests':                           (52.2, 'measured'),  # 321 items, of 34.9/52.2
    # RED and recorded anyway, for the reason `formal`'s row gives: it ran all
    # 102 s to completion and peaks at 2.2 GB, so that is what it needs and not
    # how far it got. Two dylib PROOF obligations are open -- "the 3-export
    # proof admits 1 hole(s)" and "a conditional value is not a branch" -- which
    # is a proof lane, not a memory finding, so neither is filed here as one.
    # 2.2 GB was the 102 s run's number. Re-measured 2026-11-16 with
    # `/usr/bin/time -l`: peak RSS 4.58 GB over 263 s, PASS=*** FAIL=3 -- at the
    # 4 GB `tiny` class the suite killed it before it finished (RESOURCE, not a
    # verdict), so the peak is the uncapped run's.
    'formal-dylib':                           (4.58, 'measured'),
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'ambiguous-import-diagnostic':            (0.1, 'measured'),
    'attr-error-messages':                    (0.1, 'measured'),
    'comptime-assert-diagnostic':             (0.1, 'measured'),
    'comptime-dtype-diagnostic':              (0.1, 'measured'),
    'dict-none-key':                          (0.1, 'measured'),
    'enum-desugar':                           (0.1, 'measured'),
    'formal-host-import-shapes':              (0.1, 'measured'),
    'globcompiled':                           (0.7, 'measured'),
    'implicit-string-concat':                 (1.1, 'measured'),
    'linked-list-link-symbols':               (0.3, 'measured'),
    'out-param-return-type-diagnostic':       (0.1, 'measured'),
    'runtimere':                              (0.5, 'measured'),
    'sys-utf8-default-encoding':              (0.1, 'measured'),
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'int64-native-arith':                     (0.3, 'measured'),
    # Added by --apply-peaks from ONE `python3 tools/suite.py
    # reg-analyzer-build` run on 2026-11-15 (master c5b8a96ed), not a full
    # gate: the landing that made the test pass turned the job from a fast
    # early red into a build of the analyzer closure plus a run of the
    # compiled analyzer.
    'reg-analyzer-build':                     (8, 'measured'),
    # `runtime-fp16-param-x86-64`, 2026-12-12 first registration measurement:
    # one run alone under `tools/memslot.py --gb 8`, 2.1 s over 2 cases,
    # memcap peak 0.1 GB across the tree — `tiny` by 27x over the ratchet's
    # 1.5x need. Darwin-only (skips elsewhere), so the reading is this host's.
    'runtime-fp16-param-x86-64':              (0.1, 'measured'),
    # Added by --apply-peaks from a 1-job run of this job alone, 2026-12-12
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-hash-values':                (0.3, 'measured'),
    # Added by --apply-peaks from a 1-job run of this job alone, 2026-12-12
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-link-mode-builds':           (0.4, 'measured'),
    # Added by --apply-peaks from a 1-job run of this job alone, 2026-12-12
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-iteration':                  (0.5, 'measured'),
    # Added by --apply-peaks from a 1-job run of this job alone, 2026-12-12
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-pop-values':                 (0.8, 'measured'),
    'optional-value-box':                     (0.8, 'measured'),
    # 2026-12-28, the pin's own one-job builds under memslot (memcap peak).
    'linked-list-format':                     (1, 'measured'),
    # Updated by --apply-peaks from a 1-job run of this job alone, 2026-12-22
    # (MEASURED_RUN's run; the row's own provenance is this comment). That run
    # rebuilt the stdlib dylib from scratch, so the peak is the dylib build's.
    'linked-list-check-bounds':               (1, 'measured'),
    # 2026-12-12, the pin's own one-job run (~1050 files parsed, a few
    # seconds): memcap's poll of the whole process tree, 0.1 GB.
    'exec-budget-check':                      (0.1, 'measured'),
    # Added by --apply-peaks from a 1-job run of this job alone, 2026-12-12
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-reversed':                   (0.7, 'measured'),
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-dunder-reversed':            (0.3, 'measured'),
    # Added by --apply-peaks from a 1-job run of this job alone, 2026-12-13
    # (not MEASURED_RUN's run; the row's own provenance is this comment).
    'linked-list-bracketed-iter':             (0.7, 'measured'),
    # Direct memslot gb8 run of the pin alone, 2026-12-13 (a20n97): 0.2 GB.
    'linked-list-copycounter-element':        (0.2, 'measured'),
    # The four estate registrations (a20n197, 2026-12-13) whose suite-run
    # peaks the log trusted (passed, >= 2 s): the 8-job suite run of the
    # registrations alone, memcap peak 0.2 GB each. The other four
    # registrations measured 0.0-0.1 GB bare but ran under the log's 2 s
    # trust line, so they stay unmeasured rather than guessed.
    'bytes-subscript-concat-frees':           (0.2, 'measured'),
    'scalar-conv-frees-fresh-operand':        (0.2, 'measured'),
    'returns-fresh-bytes-credit':             (0.2, 'measured'),
    'gir-part8-vararg-slot-empty-pack':       (0.2, 'measured'),
    # Added by --apply-peaks (see MEASURED_RUN for the run).
    'type-string-ratchet':                    (0.2, 'measured'),  # a text scan, well under 1 s; first measurement of the job this landing re-enables
}

# How much room above a measured peak a class must leave. 1.5x, and the reason
# it is not 1.0x: a ceiling is also the answer to "how much can this job grow
# before it is killed", and a machine's memory use is not a constant. It is not
# 2x either, and the ladder is the reason: 2x moves exactly one job
# (`native-dumpfull`, 31.3 → 62.6 GB, the only class that covers it), and the
# whole point of the ratchet is that `stage` should have no members at all.
# A headroom that pushed work up a rung would be a smaller ratchet with more
# steps in it.
PEAK_HEADROOM = 1.5

# A class this many times the measured peak is not covering a measurement, it is
# reserving the machine for one. Reported, not fatal: some jobs have a reason to
# be over (and say so in `memwhy`), and the list is the thing that has to be
# empty for the everyday jobs.
OVER_PROVISIONED_FACTOR = 8


def class_for_peak(peak_gb: float, classes=None) -> str:
    """The smallest class whose ceiling covers `peak_gb` with headroom.

    The ratchet, as code, so the numbers in the registry are checkable against
    the rule that justifies them instead of against the intention of whoever
    typed them. Ties go to the smaller ceiling, and an unknown peak is a
    `ValueError` rather than a guess: "assign a class from a measurement" has
    no meaning for a job with no measurement, and the honest answer for those
    is `unmeasured` — keep what it has.
    """
    if peak_gb is None or peak_gb <= 0:
        raise ValueError(f'no peak to size a class from ({peak_gb!r})')
    need = peak_gb * PEAK_HEADROOM
    for name, gb in sorted((classes or MEMCLASS).items(), key=lambda kv: kv[1]):
        if gb >= need:
            return name
    raise ValueError(f'no class covers {peak_gb} GB with {PEAK_HEADROOM}x '
                     f'headroom ({need:.1f} GB needed)')

# The class a `cmd` or `make` job runs under when it names none. This is the
# structural half of the coverage: before it, "is this job capped" was a
# question about the DRIVER (`mem` capped, `cmd`/`make` did not), so the answer
# for a new job was decided by which driver it happened to pick, and a job
# that ran the compiler uncapped looked exactly like one that did not. With a
# default there is no uncapped path except `MEMLIMIT_GB=0`, which says so
# loudly, and every job's peak is measured as a side effect of being capped.
#
# `small` (8 GB), and the owner of this table asked for exactly that split: a
# `module` for a cmd job that runs a compiler, `small` for a pure-python
# check, and a per-spec override wherever the workload is bigger. It used to
# be `module` (24) for everything unnamed, which is defensible as a CEILING
# and indefensible as a RESERVATION: 57 of the 73 registered jobs name no
# class, so a 24 GB default on a 96 GB machine-wide budget admits FOUR of them
# at a time, and the everyday `check` bucket would have gone from ncpu-wide to
# 4-wide to protect jobs whose largest measured peak is 2.1 GB
# (`formal-x86-endtoend`; `silentnoop`, the largest non-formal one, is 1.6).
# A reservation is a claim on the machine, so the default has to be sized for
# what the job IS rather than for the worst thing the runner has ever seen.
#
# The alternative reading — keep it at 24 until every job has a measured peak —
# was rejected for a reason that is not only about speed: 8 GB is 2.2x the
# largest peak actually measured anywhere in this registry (`mojoc`,
# 4.9 GB — see MEASURED_PEAK_GB), and the checks in test_suite.py that would
# notice a job that outgrew the class are the ones that fire when it does. So
# the guess is bounded rather than hidden, and every job's peak is recorded
# (`report`'s peak table) so the next real gate replaces the 57 rows of this
# table's absence with measurements and drops the default.
DEFAULT_MEMCLASS = 'small'


def memlimit(cls: str) -> float:
    """Ceiling in GB for a memclass, honouring the MEMLIMIT_GB override.

    A float, not an int: `MEMLIMIT_GB=0.5` is a real (if unwise) ceiling, and
    truncating it to 0 would silently turn "cap at 0.5 GB" into "no cap at
    all" — the exact opposite of what was asked for. 0 still means no cap.
    """
    if cls not in MEMCLASS:
        raise KeyError(f"unknown memclass {cls!r}; known: {sorted(MEMCLASS)}")
    override = os.environ.get('MEMLIMIT_GB', '').strip()
    if override:
        return max(0.0, float(override))
    return float(MEMCLASS[cls])


def memclass_for(spec) -> str:
    """The class a spec's memory ceiling is measured against.

    A spec that names one gets it; a `cmd`/`make` spec that does not gets
    DEFAULT_MEMCLASS. Fanouts already require a class (a fanout runs the
    compiler once per item, so there is nothing to infer), so this is the
    only place the fallback lives.
    """
    return getattr(spec, 'mem', None) or DEFAULT_MEMCLASS


# ── Admission: memory is ALLOCATED to a job before it starts ─────────────────
# A per-job ceiling bounds ONE process tree. It says nothing about how many
# trees may run at once, so on its own it is not a bound on the machine at all:
# the three `bootstrap-stage*-dumps` fanouts are 47 items each, and `-j18` of
# them at the `module` class it used to be was 18 x 24 GB = 432 GB of ALLOWED
# ceiling on a 128 GB box. That is not hypothetical — on 2026-09-29 those
# fanouts ran about thirty items at once until the machine collapsed and a
# human killed them by hand. Every individual process was inside its own cap
# the whole time, which is exactly the point: a per-process ceiling cannot be
# defeated by width unless something bounds the SUM.
#
# The per-item figure this comment used to carry — "each observed between 30
# and 43 GB" — is GONE, because it does not reproduce and never did, on either
# side of the fanout. Measured 2026-10-01 through the same instrument, one at
# a time: the compiled side is 0.5 GB per item (`MEASURED_PEAK_GB`) and the
# PYTHON side is 0.04 GB for an actual fanout item and 0.09 GB for the worst
# case on it (dumping gimple_codegen.py / fire_compiler.py / myinterpreter.py
# through `fire.py --dump`, three of them, 4-5 s each). A tree state carrying
# the self-hosting pre-pass could have been 15-30 GB per call
# (BLOW.md §0), but that is not this tree, and a number that only held on a
# tree nobody can name is not a number to leave in a file people read. What is
# NOT in doubt is the SHAPE — width defeated a per-process cap — which is why
# the reservation below exists regardless of what any one item measured.
#
# So the ceiling is also a RESERVATION, taken out of one machine-wide budget
# before the job is spawned (`tools/memslot.py`, the ledger in
# ~/.gmojo/memslot). A 55 GB job takes 55 of the 96 GB budget, so a second one
# waits instead of running beside it; a 4 GB fanout item runs 24 at a time
# rather than four. MEMSLOT_BUDGET_GB is the whole-machine number (default
# 96, memslot's own default: it leaves ~30 GB of a 128 GB box for the OS).
#
# `excl` used to be the same mechanism carried one step further: an exclusive
# job reserved the WHOLE budget rather than its class, so it held the ledger
# and nothing anywhere on the machine was admitted while it ran. That conflated
# two different claims, and the conflation cost more than it bought.
#
#   * What `excl` is FOR, in this registry, is interference between jobs in
#     ONE run: all four exclusive jobs write a shared artifact another job
#     reads or links — `./mojoc`, `fire.ci`, `build/libmojostdlib.<arch>.dylib`
#     — and two of them racing on one name is a wrong answer, not a slow one.
#     That is a scheduling statement, and `execute()` already enforces it: an
#     exclusive job drains the pool first and nothing starts until it is done.
#
#   * What the whole-budget reservation added was a claim about the whole
#     MACHINE, sized by nothing. `mojoc` was marked exclusive while measuring
#     3.7 GB (MEASURED_PEAK_GB when it was written; 4.9 GB today), so a 3.7 GB job held 96 of the machine's 96
#     GB and every other job on the box — every other worktree's gate, every
#     `smoke`, the developer's own test run — waited behind it. That is the
#     reservation version of the same mistake this whole table was corrected
#     for: a class is a claim, and a claim nobody measured is a queue.
#
# So `excl` now reserves its CLASS, like every other job, and says what it
# actually says: nothing else in this run starts while it runs. The machine-wide
# property is not lost, it is arithmetic: the ledger admits no set of jobs whose
# reservations sum past the budget, and the classes are now measured, so two
# jobs that together could hurt the machine still cannot both be admitted —
# 55 + 55 > 96 for the two `program` jobs, which is the case that mattered when
# `excl` was taking the whole ledger. A job that genuinely needs the machine to
# itself is a job whose class is more than half the budget, and that is
# expressed by its class rather than by a flag on top of it.
#
# An earlier attempt at a second bound lived here as `MEMBUDGET_GB`, a
# sum-of-ceilings the runner compared before launching. It was never wired to
# anything, and even wired it would have been the wrong tool: it bounds
# concurrency inside one runner and knows nothing about the other worktrees,
# which is where a hand-run `make mojoc` lives. One machine-wide ledger, not a
# second budget that only one process honours.
def memslot_budget() -> float:
    """The machine-wide reservation budget in GB, honouring MEMSLOT_BUDGET_GB.

    Read through `memslot` rather than restated, because the ledger's own
    default is the one number that has to agree across every worktree, and two
    spellings of it is one more number to drift.
    """
    return memslot.budget_gb()


def reserved_gb(spec) -> float:
    """The gigabytes a job takes out of the machine-wide budget before it starts.

    Its memclass — the same number the ceiling keeps, because a reservation is a
    PROMISE and the promise has to be the one the ceiling keeps, in both
    directions: the scheduler never admits more than the budget, and no
    admitted job may take more than it was given.

    Not the whole budget for an `excl` job, which is the one behaviour that
    changed when the classes were assigned from measured peaks: `excl` is a
    scheduling statement (nothing else in this run starts, enforced in
    `execute`), and the machine-wide bound is the ledger's arithmetic over
    classes that are now measured. See the note above `memslot_budget`.

    0 for a job with no ceiling, too. `MEMLIMIT_GB=0` is the run-wide "no
    memory bound anywhere" switch; reserving nothing for it is the honest
    reading, and reserving a token's worth would be a queue that admits
    everything, which is the collapse with extra steps.

    And 0 for a DISABLED job, which is the whole point of the marker: it
    reserves nothing because it runs nothing. A disabled job's memclass and
    measured peak are still recorded (they are what the job will cost the day
    it is turned back on, and they are what `--list` and the peak table read),
    but a class that is only a record must not be a claim on the machine — a
    55 GB reservation for a test that will never be spawned is the exact
    failure this field exists to stop.
    """
    if is_disabled(spec):
        return 0.0
    ceiling = memlimit(memclass_for(spec))
    return 0.0 if ceiling <= 0 else ceiling


def measured_peak(name: str):
    """`(peak_gb, provenance)` for a job, or None when there is no measurement.

    None is a real answer and not a failure: 57 of the registered jobs have no
    measured peak, they keep the class they have, and `memclass_report_lines`
    lists them as unmeasured so "we do not know" is visible rather than
    indistinguishable from "we checked".
    """
    return MEASURED_PEAK_GB.get(name)


def memclass_ratios():
    """`(name, peak, how, cls, ceiling, factor, want)` for every measured job.

    `want` is what the ratchet says the class should be (`class_for_peak`), so
    a class that has drifted away from its measurement is a COMPARABLE value and
    not a judgement call in a comment: `class_mismatches` is a one-liner over
    this table, and the report prints both columns side by side.

    Sorted by the factor — how much of the class the job actually used —
    biggest first, because that column is the one a reader is looking for: a
    factor near 1 is a class sized to a measurement, and a factor in the tens
    is a reservation.
    """
    rows = []
    for name, (peak, how) in MEASURED_PEAK_GB.items():
        spec = REGISTRY.get(name)
        cls = memclass_for(spec) if spec is not None else None
        ceiling = MEMCLASS.get(cls) if cls else None
        rows.append((name, peak, how, cls, ceiling,
                     ceiling / peak if peak and ceiling else None,
                     class_for_peak(peak)))
    return sorted(rows, key=lambda r: (-(r[5] or 0), r[0]))


# Jobs whose class is deliberately NOT the one their recorded peak asks for,
# because the peak is not the job's worst path. A ratchet with no exceptions is
# a ratchet that shrinks a class onto a measurement taken on a warm tree: this
# is the list where that would happen, and each entry has to say what the
# unmeasured path costs, or the exception is indistinguishable from drift.
#
# `formal-sweep-truth` is the one that exists today. Its recorded peak is a WARM
# run (1.5 GB, 35 s), but the job calls `formal/lean.py::ensure_library` itself,
# so on a cold store it pays the whole lib/*.olean build: measured 9.0 GB under
# `prooflib`, for which `class_for_peak` says `module` (24 GB covers 1.5x of
# 9.0 = 13.5). Recording the warm peak and letting the ratchet assign `tiny`
# would cap a job that can need 9.0 GB at 4 GB, and the verdict would be
# RESOURCE — which says nothing about the output and forgives nothing.
CLASS_ABOVE_PEAK = {
    'formal-sweep-truth': 'the cold-store lib/*.olean build it can start: 9.0 '
                          'GB (see MEASURED_PEAK_GB["prooflib"]), not the '
                          '1.5 GB warm peak recorded here',
    # The other direction, and the reason this is a dict and not a set: a class
    # SMALLER than class_for_peak asks for, justified by a peak that is an UPPER
    # BOUND. `formal`'s 46.2 GB is memcap's SUMMED tree RSS over up to 32
    # concurrent Lean processes, and `procrun.tree_usage` documents that summing
    # double-counts the pages those processes share, so the instrument errs high
    # — the safe direction for a CEILING. Reserving `stage` (96 GB) would be
    # treating an over-counted maximum as a floor, and it costs something the
    # peak does not show: 96 GB is the whole machine-wide ledger, so the job can
    # only ever run alone, and on a 64 GB budget (MEMSLOT_BUDGET_GB=64) it could
    # never be admitted AT ALL — which is what test_suite.py's own admission
    # check exists to catch. `program` (55 GB) still covers the measurement at
    # 1.19x. Settling it properly means measuring unique pages instead of the
    # sum; settled by the unique-memory instrument (procrun.tree_usage_unique).
    'stdlib-tests': 'the peak is UNSTABLE across runs (34.9 and 52.2 GB for '
                    'the same 321 items) and 52.2 is the worst; `program` (55) '
                    'covers it at 1.05x where class_for_peak wants `stage` '
                    '(96), which would reserve the whole machine-wide ledger '
                    'for one job and make it unadmittable on a smaller budget',
    'formal': '46.2 GB is summed tree RSS over 32 Lean processes and reads '
              'HIGH (see procrun.tree_usage); `program` (55 GB) covers the '
              'measurement at 1.19x, where `stage` (96 GB) would reserve the '
              'whole ledger and make the job unadmittable on a 64 GB budget',
}


def class_mismatches():
    """Measured jobs whose class is not the one the ratchet assigns.

    The one thing that must be true of the whole table, and deliberately a
    function rather than a comment on each registration: a class that has
    drifted from its measurement is invisible in a run — nothing fails, the
    machine is just slower or the job is killed for no visible reason — so it
    is checked in one place, by a test, with both numbers in the message.
    """
    return [(n, c, w) for n, _p, _h, c, _g, _f, w in memclass_ratios()
            if c != w and n not in CLASS_ABOVE_PEAK]


def is_over_provisioned(peak_gb, ceiling, floor=None) -> bool:
    """Is a class of `ceiling` GB over-provisioned for a `peak_gb` GB peak?

    The warning rule, as a function of two numbers rather than of the table, so
    it can be checked on cases whose answer is computable by hand. `floor` is
    the smallest class in the ladder, and the exception it buys is the point
    rather than a loophole: a 0.3 GB job in the 4 GB floor class is 13x its
    peak, but the ladder has nothing below it, so the alternative is not a
    smaller reservation, it is a new rung. Those are counted separately, by
    `at_floor`, so "the class is too big" and "the ladder is too coarse" are two
    different findings and only the first is a job's fault.
    """
    floor = min(MEMCLASS.values()) if floor is None else floor
    return (bool(peak_gb) and peak_gb > 0 and ceiling > floor
            and ceiling / peak_gb > OVER_PROVISIONED_FACTOR)


def over_provisioned():
    """The measured jobs whose class is more than OVER_PROVISIONED_FACTOR their peak.

    A warning list, not a failure: a job with a recorded reason in `memwhy` is
    allowed to be over-provisioned on purpose, and the everyday jobs are not.
    It is the shape a regression takes when a class is left at a historical
    number — invisible in the run, since nothing fails, and visible here.

    `CLASS_ABOVE_PEAK` is not consulted, deliberately and for the same reason
    `class_mismatches` consults only the other half of the story: a job in it is
    over-provisioned against a peak that is NOT its worst path, so the ratio
    here is the ratio of the warm run, and saying so on the gate's screen every
    time would be noise about a decision that is written down. The gate that
    matters for those is the one above — the class must cover the cold path, and
    `class_mismatches` is what says whether it does.
    """
    return [(n, p, c, g / p) for n, p, _h, c, g, _f, _w in memclass_ratios()
            if is_over_provisioned(p, g) and n not in CLASS_ABOVE_PEAK]


def at_floor():
    """The measured jobs whose class is the smallest one there is."""
    floor = min(MEMCLASS.values())
    return [(n, p, f) for n, p, _h, _c, g, f, _w in memclass_ratios()
            if g == floor]


def unmeasured_jobs():
    """Registered jobs with no recorded peak, sorted: they keep their class."""
    return sorted(n for n in REGISTRY if n not in MEASURED_PEAK_GB)


def class_shortfalls(peaks):
    """`(name, peak, class, ceiling)` for every job whose class cannot cover `peak`.

    The floor, as a function of a `{name: peak_gb}` mapping, so the same check
    runs against a run's own measurements and against the peaks in a log left
    by an earlier run. Empty is the healthy answer and is the whole point: a
    job whose class has stopped covering its workload is a job memcap kills at
    its ceiling and the runner reports as RESOURCE — a verdict that says
    nothing about the output, which is exactly why it is worth catching in a
    test first, from a number, rather than on a machine mid-gate.
    """
    out = []
    for name, peak in sorted((peaks or {}).items()):
        spec = REGISTRY.get(name.split(':')[0])
        if spec is None or peak is None:
            continue
        cls = memclass_for(spec)
        ceiling = memlimit(cls)
        if ceiling > 0 and peak > ceiling:
            out.append((name, peak, cls, ceiling))
    return out


# The per-job line `report` writes, read back. Parsed here rather than in
# test_suite.py because the format is this module's own: a second copy of it is
# a second thing to forget to update when the line changes, and a parser that
# silently matches nothing is worse than no parser.
_JOB_LINE = re.compile(r'^\[\s*\d+/\d+\]\s+(\S+)\s+(\S+)\s+([0-9.]+)s\s+'
                       r'\(\d+ running\)(?:\s+\[([^\]]*)\])?')
_PEAK_IN_TAIL = re.compile(r'peak ([\d.]+) GB')


def peaks_from_log(path):
    """`{job key: peak_gb}` for every job a run log recorded a peak for.

    Per job, the LARGEST peak seen — a fanout's 45 items are 45 lines with the
    same test name, and the class has to cover the worst of them, not the one
    that happened to finish first. Cached replays have no peak (they start no
    process), which is why a log is not a complete record of what a job needs:
    it is a record of what the jobs that actually ran needed. Status is NOT
    filtered here (a class must cover a failed job's peak too); the table
    update, which must not believe a job that died early, is `trusted_peaks`.
    """
    peaks = {}
    for key, _status, _secs, peak in log_measurements(path):
        peaks[key] = max(peaks.get(key, 0.0), peak)
    return peaks


# ── Applying a run's peaks to the table ──────────────────────────────────────
# `peak_drift` says the table has gone stale; this is the half that fixes it, so
# that "update the table" is one command rather than an afternoon of reading a
# log by hand (which is why a 31.3 GB entry survived a run that measured 1.4).
#
# What is NOT trusted as a measurement, and why each is a rule and not a taste:
#   * a job that did not PASS. `native-dumpfull` is `expect=` and died early:
#     its 1.4 GB is how far it got, not what it needs (recorded 31.3 GB), and
#     the stage2 `--dump` items exit 245 in under two seconds at 0.0-0.1 GB.
#   * a job that ran for under MIN_MEASURED_SECS. The poll is 0.5 s, so a
#     sub-2 s job is at most three samples, and a `checked_run.py` replay of a
#     recorded PASS (which starts nothing) looks exactly like one.
# The log prints peaks to one decimal, so a value within LOG_RESOLUTION_GB of
# the recorded one is the same measurement, not a new one: without that rule an
# apply would overwrite a two-decimal `0.04` with the log's `0.1` and lose
# precision for no information.
MIN_MEASURED_SECS = 2.0
LOG_RESOLUTION_GB = 0.1

_LOG_STATUS_PASS = 'ok'


def log_measurements(path):
    """`[(job key, status tag, secs, peak_gb)]` for every job line with a peak.

    The one reader of the per-job line; `peaks_from_log` is a view of it.
    """
    out = []
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            for line in f:
                m = _JOB_LINE.match(line)
                if not m:
                    continue
                p = _PEAK_IN_TAIL.search(m.group(4) or '')
                if p:
                    out.append((m.group(2), m.group(1), float(m.group(3)),
                                float(p.group(1))))
    except OSError:
        return []
    return out


def trusted_peaks(measurements):
    """`{test name: peak_gb}`: the worst peak among jobs worth believing.

    `measurements` is `log_measurements` output (or the same tuples built from a
    live run). A fanout's items fold into their test's name, worst first, for
    the same reason `peaks_from_log` keeps the worst: the class has to cover the
    biggest item, not the first to finish.
    """
    out = {}
    for key, status, secs, peak in measurements:
        if status != _LOG_STATUS_PASS or secs < MIN_MEASURED_SECS or peak <= 0:
            continue
        name = key.split(':')[0]
        out[name] = max(out.get(name, 0.0), peak)
    return out


def peak_changes(trusted, recorded=None):
    """`[(name, old entry or None, new peak)]` an apply would make.

    A name with no entry is added; a `derived` or `estimated` entry is replaced
    by a direct measurement (the weaker claim never outlives the stronger one);
    a `measured` entry moves only when the run differs by more than the log can
    resolve. Names that are not registered tests are ignored.
    """
    recorded = MEASURED_PEAK_GB if recorded is None else recorded
    out = []
    for name, peak in sorted(trusted.items()):
        if name not in REGISTRY:
            continue
        old = recorded.get(name)
        if (old is None or old[1] in ('derived', 'estimated')
                or round(abs(peak - old[0]), 6) > LOG_RESOLUTION_GB):
            out.append((name, old, peak))
    return out


def apply_peaks_to_source(src, changes, run_label):
    """`src` (suite.py's text) with `changes` written into MEASURED_PEAK_GB.

    Text surgery on one dict literal, not a regenerate-the-file: the table
    carries comments (what each row is, how it was measured) that a
    pretty-printer would destroy. An existing row has its number and
    provenance rewritten in place, keeping its trailing comment; a new row
    goes in just before the dict's closing brace under a header naming the run.
    `MEASURED_RUN` is replaced with `run_label` so the table never claims a run
    it was not read from.
    """
    new_rows = []
    for name, old, peak in changes:
        row = re.compile(r"^(\s*'" + re.escape(name) + r"':\s*)\([0-9.]+,\s*"
                         r"'(?:measured|derived|estimated)'\)", re.M)
        if old is not None and row.search(src):
            src = row.sub(lambda m: f"{m.group(1)}({peak:g}, 'measured')",
                          src, count=1)
        else:
            new_rows.append((name, peak))
    if new_rows:
        end = re.search(r'^MEASURED_PEAK_GB = \{.*?^\}', src, re.M | re.S)
        if end is None:
            raise ValueError('MEASURED_PEAK_GB literal not found in suite.py')
        body = ''.join(f"    {repr(n) + ':':<42}({p:g}, 'measured'),\n"
                       for n, p in new_rows)
        header = '    # Added by --apply-peaks (see MEASURED_RUN for the run).\n'
        pos = end.end() - 1
        src = src[:pos] + header + body + src[pos:]
    label = re.compile(r"^MEASURED_RUN = \(.*?\)\n", re.M | re.S)
    if not label.search(src):
        raise ValueError('MEASURED_RUN not found in suite.py')
    chunks = textwrap.wrap(run_label, 66) or ['']
    lit = '\n                '.join(repr(c + (' ' if i < len(chunks) - 1 else ''))
                                 for i, c in enumerate(chunks))
    src = label.sub(lambda m: f"MEASURED_RUN = ({lit})\n", src, count=1)
    return src


def reclass_advice(changes):
    """`[(name, current class, class the ratchet assigns)]` after `changes`.

    What a human still has to do by hand: the table is rewritten by
    `--apply-peaks`, the `mem=` on the registration is not (it carries a
    `memwhy` that has to stay truthful).
    """
    out = []
    for name, _old, peak in changes:
        spec = REGISTRY.get(name)
        if spec is None:
            continue
        cur, want = memclass_for(spec), class_for_peak(peak)
        if cur != want:
            out.append((name, cur, want))
    return out


def _derive_run_label(log_path):
    """Derive a run label from the log file.

    Reads the first `suite: <argv>` line and counts `plan:` lines to produce
    a label like `"tools/suite.py --no-cache type-string-ratchet", 1 test,
    2026-12-12, master 9104daad3`.
    """
    head, when = '?', '?'
    cmd = None
    test_count = 0

    try:
        with open(log_path, encoding='utf-8', errors='replace') as f:
            for line in f:
                # First non-empty line starting with "suite: " is the command
                if cmd is None and line.startswith('suite: '):
                    # Strip "suite: " prefix
                    cmd = line[7:].strip()
                    # Remove the python3 prefix if present
                    if cmd.startswith('python3 '):
                        cmd = cmd[8:]
                    elif cmd.startswith('python '):
                        cmd = cmd[7:]
                # Count plan: lines that are not DISABLED
                elif line.startswith('plan: ') and 'DISABLED' not in line:
                    test_count += 1
                # Extract git HEAD and date from the header
                elif line.startswith('  git HEAD'):
                    head = line.split()[-1]
                elif line.startswith('  date'):
                    when = ' '.join(line.split()[1:2])
                # Stop after the plan section
                elif line.startswith('['):
                    break
    except OSError:
        pass

    if cmd is None:
        # Fallback to the old behavior if we can't parse the log
        return (f'a full `gate`, {when}, master {head}, per-job peaks '
                f'from the run log (--apply-peaks)')

    # Format: "command, N test(s), date, master sha"
    test_str = f'{test_count} test{"s" if test_count != 1 else ""}'
    return f'{cmd}, {test_str}, {when}, master {head}'


def apply_peaks(log_path, dry_run=False, run_label=None, out=print):
    """`--apply-peaks LOG`: write a run's trustworthy peaks into this file."""
    meas = log_measurements(log_path)
    if not meas:
        out(f'suite: {log_path} records no per-job peaks; nothing to apply')
        return 1
    trusted = trusted_peaks(meas)
    skipped = sorted({k.split(':')[0] for k, s, secs, p in meas
                      if k.split(':')[0] not in trusted})
    changes = peak_changes(trusted)
    for name, old, peak in changes:
        out(f'  {name:<34} {"new" if old is None else f"{old[0]:g} ({old[1]})":>16}'
            f' -> {peak:g} GB measured')
    out(f'suite: {len(changes)} table change(s) from {len(trusted)} trusted '
        f'test(s); {len(skipped)} not trusted (failed, or under '
        f'{MIN_MEASURED_SECS:g}s): ' + (', '.join(skipped) or 'none'))
    for name, cur, want in reclass_advice(changes):
        out(f'  RE-CLASS {name}: mem={cur!r} -> {want!r} (edit its registration '
            f'and keep its memwhy truthful)')
    if run_label is None:
        run_label = _derive_run_label(log_path)
    if dry_run or not changes:
        return 0
    path = os.path.abspath(__file__)
    with open(path, encoding='utf-8') as f:
        src = f.read()
    new = apply_peaks_to_source(src, changes, run_label)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(new)
    out(f'suite: wrote {path}; now re-class the jobs above and run '
        f'test_suite.py')
    return 0


def peak_drift(measured):
    """`(name, this run, recorded)` for jobs whose measurement has moved.

    The table is a snapshot of one run, and a snapshot goes stale silently:
    a workload that grows keeps fitting its class until it does not, and one
    that shrinks keeps reserving 20x what it needs until someone notices. Both
    directions are reported, because both are how this file becomes a lie, and
    "the number in the table is from a run, and this is a newer one" is the
    only thing that keeps it honest.
    """
    out = []
    for key, peak in sorted((measured or {}).items()):
        name = key.split(':')[0]
        recorded = MEASURED_PEAK_GB.get(name)
        if recorded is None or peak <= 0:
            continue
        old = recorded[0]
        if peak > old * (1 + PEAK_HEADROOM) or peak < old / (1 + PEAK_HEADROOM):
            out.append((name, peak, old))
    return out


def peak_warning_lines(drift, over, log_path):
    """The gate-end screen warning: `[]` when the table is current.

    Takes `peak_drift`'s and `over_provisioned`'s own output rather than
    recomputing either, so the screen, `--list` and the tests read one
    definition of "over-provisioned". Names the one command that fixes it.
    """
    if not drift and not over:
        return []
    out = ['']
    if drift:
        out.append(f'suite: {len(drift)} measured peak(s) have moved since '
                   f'MEASURED_PEAK_GB was written: '
                   + ', '.join(n for n, _p, _o in drift))
    if over:
        out.append(f'suite: {len(over)} job(s) reserve more than '
                   f'{OVER_PROVISIONED_FACTOR}x their measured peak: '
                   + ', '.join(f'{n} {f:.0f}x in {c}' for n, _p, c, f in over))
    out.append(f'suite: python3 tools/suite.py --apply-peaks {log_path} '
               f'rewrites the table from this run (then re-class what it names)')
    return out


def memclass_report_lines():
    """The memclass table, measured where it can be — for `--list` and the log.

    One implementation, three readers: `--list` is what a reviewer checks a new
    registration against, the run log is where a reader looks up why a job
    reserved what it reserved, and test_suite.py asserts against the same
    numbers. A table printed in one place and asserted in another is a table
    that drifts.
    """
    out = [f'measured peaks: {MEASURED_RUN}',
           f'  assigned: the smallest class covering {PEAK_HEADROOM:g}x the '
           f'measured peak; over {OVER_PROVISIONED_FACTOR}x is reported, not fatal']
    # One decimal is enough for every peak the ladder had until the formal
    # host-module suites landed, and not enough after: a 0.04 GB job printed as
    # `0.0` is indistinguishable from a row with no measurement at all, in the
    # one table whose entire job is to tell those two apart. The precision
    # follows the smallest peak in the table rather than being typed, so the
    # next sub-0.1 measurement widens it without anybody deciding to.
    places = 1 if min(p for p, _h in MEASURED_PEAK_GB.values()) >= 0.1 else 2
    for name, peak, how, cls, ceiling, factor, want in memclass_ratios():
        out.append(f'  {name:<30} {peak:6.{places}f} GB {how:<8} -> {cls:<7} '
                   f'{ceiling:>5.0f} GB  {factor:5.1f}x'
                   + ('   MISMATCH: the ratchet assigns '
                      f'{want}' if cls != want else ''))
    over = over_provisioned()
    floor_jobs = at_floor()
    unmeasured = unmeasured_jobs()
    out.append(f'  {len(over)} over-provisioned (>'
               f'{OVER_PROVISIONED_FACTOR}x, and not already at the smallest '
               f'class): '
               + (', '.join(f'{n} {f:.0f}x' for n, _p, _c, f in over) or 'none'))
    out.append(f'  {len(floor_jobs)} at the floor class '
               f'({min(MEMCLASS.values()):g} GB; the ladder has nothing smaller, '
               f'so their ratio is the ladder\'s, not their fault): '
               + ', '.join(f'{n} {f:.0f}x' for n, _p, f in floor_jobs))
    out.append(f'  {len(unmeasured)} unmeasured (keep their class): '
               + ', '.join(unmeasured))
    return out


# ── Registry ─────────────────────────────────────────────────────────────────
class Spec:
    """One named test.

    driver  'cmd' | 'mem' | 'make'
    mem     memclass name; optional, and meaningful on EVERY driver. Omitted
            means DEFAULT_MEMCLASS — see why the default exists above. A
            `mem` driver with no class is refused, because `mem` says "this
            job's ceiling is deliberate" and a deliberate nothing is a
            contradiction; a `cmd` job that inherits the default is not
            saying nothing, it is saying "like everything else".
    memwhy  one line saying why this job needs the class it names, REQUIRED
            above MEM_DEBT_GB — see the table's own comment. Not enforced at
            registration (a synthetic spec in test_suite.py should not have to
            explain itself), enforced by the estate check that reads the real
            registry, and printed by `--list` next to the number it justifies.
    deps    test names that must pass first
    extra   files whose content affects the outcome (feeds checked_run's key)
    extraglob
            shell PATTERNS naming a set of inputs, for a subject that is not
            one file and not one directory — the repo's own `test_*.py`, which
            is 93 files in one directory and the subject of the estate check.
            A hand-kept `extra` list cannot express that without rotting on the
            file the next person adds, and a key that cannot see its own
            subject replays a recorded PASS over a change nobody can see.
    cache   wrap in checked_run.py so an unchanged input replays its result
    j       forward `-j <slots>` to a command that has its own -j
    excl    nothing else in THIS RUN may start while it runs. A scheduling
            statement about shared artifacts, not a memory claim: the
            reservation is the class, like every other job's, and a job that
            really needs the machine is one whose class is over half the
            budget. See `reserved_gb`.
    reject  fail if this pattern appears in the output even on exit 0
    cwd    run in this repo-relative directory
    env     extra environment for this test's process
    expect  this test is KNOWN to fail, and here is why; it is run, and a
            verdict of FAIL/ERROR is reported as EXPECTED instead
    disabled  this test is NOT RUN AT ALL, and `bugs/<doc>.md` is the switch:
              the doc is the marker, so deleting the doc (which is what a fix
              does — see the bug-doc policy) is what turns the test back on,
              and the registry refuses to load while a disabled test's doc is
              gone. Costs nothing: no process, no reservation. A test that
              depends on one does not run either — it SKIPs behind the
              disabled dep, naming the doc, until the producer is fixed. The
              two markers are not combinable, and `disabled` is the one to
              reach for when running the test would cost more than its verdict
              is worth — a 20 GB, minutes-long run to learn something already
              written down. See "Disabled tests" below, and CLAUDE.md,
              "Known failures: expect= or disabled=, decided by cost".
    artifact  a binary this step produces, cached by the content of its real
              inputs (see ArtifactCache); `inputs` are the files, on top of the
              self-host closure, that its key folds in
    dep     this registration is a DEPENDENCY of other tests, not a test in
              its own right, and deliberately belongs to no bucket. It is the
              one honest way out of "every registered test is in a bucket"
              (checked in test_suite.py), and it is a per-spec opt-out rather
              than a name list in the checker for exactly that reason: a list
              in the checker is an excuse table, and an excuse table is how
              nineteen registrations came to sit in the estate's inventory and
              in no run at all. The checker refuses a `dep` that NOTHING
              depends on, and a `dep` that is in a bucket after all (the
              marker is then not saying what it is for), so it cannot become a
              way to be ungated — it can only be the statement that this is run,
              as a dependency, on purpose. `prooflib` is the one: 27 MB, ~80 s,
              sixteen jobs `deps` on it.
    """
    __slots__ = ('name', 'cmd', 'driver', 'mem', 'memwhy', 'deps', 'extra',
                 'extraglob', 'cache', 'j', 'excl', 'reject', 'timeout',
                 'cwd', 'env', 'desc', 'artifact', 'inputs', 'expect',
                 'disabled', 'dep')

    def __init__(self, name, cmd, driver='cmd', mem=None, memwhy='', deps=(),
                 extra=(), extraglob=(), cache=False, j=False, excl=False,
                 reject=None, timeout=None, cwd=None, env=None, desc='',
                 artifact=None, inputs=(), expect='', disabled='', dep=False):
        self.name, self.cmd, self.driver, self.mem = name, cmd, driver, mem
        self.deps, self.extra, self.cache = tuple(deps), tuple(extra), cache
        self.extraglob = tuple(extraglob)
        self.j, self.excl, self.reject = j, excl, reject
        self.timeout, self.cwd = timeout, cwd
        self.env, self.desc = dict(env or {}), desc
        self.artifact, self.inputs = artifact, tuple(inputs)
        self.expect = expect
        self.disabled = disabled
        self.dep = dep
        self.memwhy = memwhy
        if driver not in ('cmd', 'mem', 'make'):
            raise ValueError(f"{name}: unknown driver {driver!r}")
        if driver == 'mem' and mem is None:
            raise ValueError(f"{name}: driver 'mem' without a memclass")
        if mem is not None and mem not in MEMCLASS:
            # Eager, so a typo is a registration error rather than a job that
            # dies inside memcap with a KeyError on a class name.
            raise ValueError(f"{name}: unknown memclass {mem!r}; "
                             f"known: {sorted(MEMCLASS)}")
        if artifact and not inputs:
            raise ValueError(f"{name}: an artifact cache with no inputs is a "
                             f"cache that cannot miss")



class Fanout:
    """One named test, expanded into one job per item.

    The items are independent by construction — that is the whole reason to
    fan them out — so each gets its own process, its own memory ceiling and
    its own verdict, and the bucket reports one result for the whole set.
    Never cached: the artifact a fanout produces *is* its output, so replaying
    a cached result would leave the artifact missing.

    `items_are_files` declares that every item names a file in the repo (the
    bootstrap sweeps do; a synthetic sweep over bare strings legitimately does
    not), which is what lets `run_job` turn "the file this item is supposed to
    read is not there" into a FAIL naming that item instead of whatever the
    compiler happens to say about a path it cannot open.
    """
    __slots__ = ('name', 'cmd', 'items', 'cwd', 'env', 'mem', 'memwhy',
                 'deps', 'excl', 'reject', 'timeout', 'desc', 'expect',
                 'disabled', 'items_are_files')

    def __init__(self, name, cmd, items, cwd=None, env=None, mem=None,
                 memwhy='', deps=(), excl=False, reject=None, timeout=None,
                 desc='', expect='', disabled='', items_are_files=False):
        self.name, self.cmd = name, list(cmd)
        self.items = list(items) if not callable(items) else items
        self.cwd, self.env, self.mem = cwd, dict(env or {}), mem
        self.deps, self.excl, self.reject = tuple(deps), excl, reject
        self.timeout, self.desc = timeout, desc
        self.expect = expect
        self.disabled = disabled
        self.memwhy = memwhy
        self.items_are_files = items_are_files

        if mem is None:
            raise ValueError(f"{name}: a fanout runs the compiler per item; "
                             f"it needs a memclass")


REGISTRY: dict[str, object] = {}

# The per-job timeout for any test that does not name its own. This used to be
# None, which meant a hang was UNBOUNDED for 82 of the 91 registered tests --
# and the only hang detector those tests had was whatever budget the test file
# itself happened to pass to `subprocess`, which is the wrong owner twice over:
# too tight to survive load (test_runner.py's 10 s failed the whole gate on a
# loaded box, while the same test passed 17/17 standalone), and unlabelled when
# it fired, so a timeout was indistinguishable from a miscompile in the tally.
#
# The runner already does the right thing when a timeout IS armed: it kills the
# job and records it as a failure in its own class, tagged [TIMEOUT], because a
# job killed at its timeout has reported nothing and a run that hangs a test and
# exits 0 has silently not run the thing it was asked to run (see the note above
# `Verdict`). So this is not a new policy, it is arming an existing one for every
# job instead of nine.
#
# 3600 s is ~6x the slowest healthy test measured across the last two full gates
# (gimplerunner, 607 s; then mojoc 417 s, selfhost 408 s, gimplegenerators
# 371 s), so a healthy ordinary job cannot reach it, while a genuine wedge is
# caught in an hour instead of never. The one job over that band is `linkmode`,
# whose real cold pass is a 56-program end-to-end compile sweep measured at
# 1,349-3,352 s and 3,298.6 s on the head where it last passed; it names its own
# 7200 s below, from that measurement, instead of being killed at a default
# sized for other jobs. Per-test `timeout=` still wins, and `--timeout` still
# overrides everything.
DEFAULT_JOB_TIMEOUT_S = 3600.0


def test(*a, **kw) -> Spec:
    s = Spec(*a, **kw)
    REGISTRY[s.name] = s
    return s


def fanout(*a, **kw) -> Fanout:
    f = Fanout(*a, **kw)
    REGISTRY[f.name] = f
    return f


# ── The everyday gate ────────────────────────────────────────────────────────
# Same membership as the old `check:` prerequisite list, kept deliberately:
# adding a test to the default gate is a decision, not a side effect of
# reorganising the runner. `gate` below is the wider one.
test('gimple', [PY, 'test_gimple.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_gimple.py'],
     desc='GIMPLE unit suite (python-interpreted codegen)',
     disabled='bugs/gate-gimple.md')
# Registered 2026-09-26. Both `test_gimple_runner.py` and
# `test_gimple_generator_runner.py` were in NO bucket — no `make check`, no
# `make gate` ran a single case in them — for as long as they existed. That
# is not a theoretical gap: on 2026-09-26 a correct fix sat RED in
# test_gimple_runner.py for a full pass (`gimple_escaping_capturing_lambda_
# still_lifted` expected "1" where the landed fix now correctly produces
# "8", CPython's answer) because nothing executed it, and a whole wave of
# new regression tests would likewise have gone in and never run. The
# Makefile's old `check-gimple-runner` was a stray alias nothing referenced.
# Registered here as `gimplerunner`/`gimplegenerators` (below, with `runner`
# and the rest) rather than right after `gimple` — see that comment for the
# full rationale and the `extra` cache-invalidation list.
test('runner', [PY, 'test_runner.py'], cache=True, mem='tiny',
     # `exec_budget.py` is imported by the test file, so it belongs in the key:
     # without it, raising a budget replays a recorded PASS and the change never
     # runs. The runner's cache is content-addressed over exactly `extra`.
     # `tools/procrun.py` joined the key with `run_program`'s tree kill (the
     # 2026-12-09 CPU-bound run); a change to the kill or the `ps` walk there
     # changes what this job exercises, so it is an input too.
     extra=['test_runner.py', 'exec_budget.py', 'tools/procrun.py',
            'myinterpreter.py', 'fire.py',
            'fire_main.py', *RUNTIME_INPUTS],
     desc='compile-and-execute runner over a hand-written corpus',
     )  # disabled removed for test
# `runner` runs on `DEFAULT_JOB_TIMEOUT_S` (3600 s) rather than naming its own
# 1800 (2026-12-09, the 8676ef1bd6 gate red): its 102 s healthy pass, and the
# 726 s it took on that loaded gate, are both far inside the default, while
# the per-child bound that flaked there is now CPU time rather than wall clock
# (`exec_budget.run_program`: 10 s of CPU is a wedge, and a starved child cannot
# reach it; a 1500 s wall backstop only stops a child that consumes no CPU at
# all). So load can no longer make this job red, and the job timeout is only
# its outer, labelled hang detector -- 3600 s for a 102 s pass.
#
# `timeout=1800` on `modcache` (2026-09-30): the job had NO suite-level timeout,
# so `spec.timeout or opts.timeout` was None and the only hang detector
# anywhere was the test's own per-executable `subprocess` budget -- 20 s in
# test_module_cache.py. Those binaries run in milliseconds, so the budget was
# pure slack, except under load: at -j18 with the machine-wide memslot queue,
# process startup alone exceeded 10 s and the job failed with a spurious
# `FAIL ... timed out after 10 seconds`. It passes standalone (83/83), so it
# was never a miscompile.
#
# The fix is layering, not forgiveness. The runner already treats a hang as a
# FAILURE in its own class and tags it [TIMEOUT] (see the note above Verdict);
# it just was not armed for this job. Now it is, and the inner budget sits far
# INSIDE it where it still stops a wedged child long before the job is killed.
# Nothing is absorbed by an `expect=` marker: a real hang is still a red run.
# `mem='tiny'` (4 GB), down from `module` (24): measured peak 0.3 GB (1.2 GB on
# the 2026-12-16 re-enable run), so the ratchet assigns 1.2 x 1.5 = 1.8 GB and
# the smallest class that covers it is the new floor. The reason it NAMED a class at all is unchanged and is the one
# the estate check in test_suite.py exists to catch: it looks at a test file's
# CODE and finds `fire.build_executable(...)`, which is the whole-closure
# build's entry point. Here the closures are two- and three-file toy projects,
# so the class is not about this test's size — it is the statement that the
# class was chosen from a measurement rather than inherited.
#
# Re-enabled 2026-12-22 (the e6fe6d42 gate red; first non-working
# da6d18b85d): 987f71590's `_local_struct_cnames` was built from the
# POST-materialization `all_struct_defs` population, so the structs
# `_elab_intu.run` materializes in-TU were claimed as this module's
# own and their method symbols took the module qualifier instead of
# staying BARE — breaking the agreement with the CAS object's
# `module_name=''` build (the modcache job's own
# `test_in_tu_instantiation` intu#5 was the canary). The fix excludes
# the materialized structs from the owned-struct set; the job's test
# now also pins the bare spelling directly (intu#6).
test('modcache', [PY, 'test_module_cache.py'], mem='tiny', cache=True,
     timeout=1800,
     extra=GIMPLE_SOURCES + ['test_module_cache.py', 'exec_budget.py',
                             'myinterpreter.py', 'fire.py', 'fire_main.py'],
     desc='module cache end-to-end stages')
# Registered 2026-09-27. Found while implementing FORMAL.md phase 0:
# `reflect._PROTO_RE` could not match a pointer return (`char *name(...)` — the
# `*` is attached to the type with no space before the name), so it silently
# dropped every pointer-returning declaration: 210 of fire_runtime.h's 470, 7 of
# fire_sqlite3.h's 22, and most of fire_python.h. `build_stdlib_dylib.py` builds
# the stdlib dylib's reflection table with that function, so the shipped dylib
# was advertising 260 of its own 459 runtime entry points — a C client
# resolving `mojo_c_getenv` through reflection was told the symbol did not
# exist. On the gimple path, and predating FORMAL.md.
test('ptrreg', [PY, 'test_ptr_registry.py'], mem='tiny', cache=True,
     extra=['test_ptr_registry.py', *RUNTIME_INPUTS],
     desc='runtime unit test: pointer-registry table + inline-buffer lists (-O0/-O2/ASan)')
# The one dedicated group of the same harness, split out from `ptrreg` so the
# large-integer-key case is named rather than folded into the always-green set.
# Registered 2026-09-30 (asserts had been compiled out by -DNDEBUG, and with
# them live a segfault had been sitting in the file the whole time) and carried
# an `expect=` until the sound predicate landed: a pointer-shaped int64 in
# [2^31, 2^47) is now answered by positive membership — a live heap allocation
# or a codegen-registered literal — not by the range alone, so a bare integer
# renders as its decimal instead of being dereferenced.
test('ptrreg-boxed-str', [PY, 'test_ptr_registry.py', '--group', 'boxedstr'],
     mem='tiny', cache=True,
     extra=['test_ptr_registry.py', *RUNTIME_INPUTS],
     desc='a large integer dict key is not dereferenced as a pointer')
# The boxed-string predicate's literal contract (a literal is a string only
# once registered; an unregistered image address is an integer, including
# after a dlopen) and a 4M-classification speed guard. This replaced the
# BUG-2026-036 memoized image-range table, which 46ba37587 deleted as the root
# cause of the `acc + n` TypeError; the test asserted the old contract until
# this change (fixed path measures ~50 ms against a 4 s budget).
test('static-image-memo', [PY, 'test_runtime_static_image_memo.py'],
     mem='tiny', cache=True,
     extra=['test_runtime_static_image_memo.py', *RUNTIME_INPUTS],
     desc='a literal is a boxed string only once registered, a dlopen-ed '
          'literal is classified by its registration at once, and the '
          'classification path stays fast')
# The two instruments from the previous round, which existed and ran by nothing
# for the same reason until agent [5]'s estate check reported them. The taxonomy
# is what makes the coverage number honest, and `comptime` parity pins the one
# cell where it is silently 0 — an instrument nothing runs is a claim.
test('refusal-taxonomy', [PY, 'test_refusal_taxonomy.py'],
     deps=['preflight'], mem='tiny',
     desc='the sweep\'s refusal families stay a taxonomy, and stay out of "other"')
# ~275 s, because it builds and runs real programs on both paths. `proofs`, not
# `check`: the everyday inner loop should not pay for it every time.
test('comptime-parity', [PY, 'test_comptime_parity.py'],
     deps=['preflight'], mem='tiny',
     desc='comptime measured on both paths, including the one silent cell')
# [4]'s returned-frame layout, which existed and ran by NOTHING until agent
# [5]'s test-estate check reported it.  That is the whole argument for that
# check in one line: the test was written, it passes 10/10, and a suite with
# no inventory of test files could not tell you it was not running.
test('returned-frame-layout', [PY, 'test_returned_frame_layout.py'],
     deps=['preflight'], mem='tiny',
     desc="a frame that outlives its creator has a place to live, or is refused by name")
# `formal/build.py`, `FORMAL.md` and
# `build_stdlib_dylib.py` are in `extra` because the check READS them, not
# because the scanner does: `test_runtime_header_scan.py`'s census check
# compares the figures those three quote in prose with `runtime_abi()`, and an
# edit to any of them can make it red (it went red four ways on 2026-10-04 that
# way). Without them in the key, `cache=True` would replay a recorded PASS over
# exactly the edits that break it — the failure mode `extra` exists for, and one
# the `cache key: cached spec X hashes its own test` check cannot see, because
# that check only asks whether the spec hashes ITS OWN test.
test('rthdrscan', [PY, 'test_runtime_header_scan.py'], mem='tiny', cache=True,
     extra=['test_runtime_header_scan.py', 'reflect.py', *RUNTIME_INPUTS,
            'runtime/fire_sqlite3.h', 'runtime/fire_zlib.h',
            'runtime/fire_ssl.h', 'runtime/fire_ncurses.h',
            'runtime/fire_python.h',
            'formal/model', 'FORMAL.md', 'formal/build.py',
            'build_stdlib_dylib.py'],
     desc='runtime header export scan sees every declaration',
     disabled='bugs/gate-rthdrscan.md')
# `mem='small'` (8 GB), down from `stage` (96) — the single biggest change in
# the ratchet, and the reason it needed a measurement to be safe.
# `test_selfhost.py` calls `fire.build_executable(fire.py)`, which is the
# whole-closure self-compile plus `gcc -O2 -fgimple` plus a link, so this job
# used to take the class documented on the 55.8 GB self-compile and reserve 96
# of the machine's 96 GB: the everyday `check` bucket serialised behind a job
# measured at 3.7 GB (4.4 GB today), twelve times a second, on every other worker's runs too.
# Measured peak 3.7 GB then (4.4 GB in the 2026-10-07 gate, 4.3 in the
# 2026-10-11 check, 4.6 in the 2026-10-20 check), so the 1.5x standard asks
# for 6.9 GB, which the ladder covers with `small` (8). The job sat one step
# below that, on `mid` (6), because the owner asked for the check bucket's
# peak to carry 6 — but the measurement grew past `mid`'s 1.5x coverage on
# 2026-10-20 (6.9 > 6), so the ratchet re-classed it to the standard rung and
# the one-step-below-standard placement (and its CLASS_ABOVE_PEAK
# registration) is superseded. What replaced the 55.8 GB figure is
# MEASURED_PEAK_GB, read off a run's log by the same wrapper that enforces the
# ceiling — and note that the same measurement taken on 2026-09-29 for
# `bootstrap-stage1-transitive` (the same python closure dump) reads 1.1 GB, so
# the 55.8/96 numbers are not this workload's RSS on this tree. A build that
# genuinely needs more says so: MEMLIMIT_GB=96.
test('selfhost', [PY, 'test_selfhost.py'], mem='module', cache=True,
     memwhy='measured 7.9 GB FOOTPRINT (2026-11-15 check; it read 4.4-4.6 GB '
            'while the ceiling measured RSS, because the compressed pages RSS '
            'leaves out were not counted): `fire.build_executable` of '
            'fire.py, the same whole-closure self-compile as `mojoc` plus the '
            'link. `small` (8) no longer covers it (1.01x), so the ratchet '
            're-classed it to `module` (24). Over the 4 GB line and '
            'therefore a debt, not a fact — see '
            + MEM_DEBT_DOC,
     extra=GIMPLE_SOURCES + ['fire_compiler.py', 'myinterpreter.py', 'fire.py',
                             'fire_main.py', 'test_selfhost.py'],
     desc='the compiler compiles itself to a linked binary, cleanly',
     disabled='bugs/hard/gate-selfhost.md')
# Red on master 2026-11-21: `ComptimeVarStmt.comptime_params` was declared in
# fire_compiler.py but had no row in module_gen.py's hardcoded
# struct_field_types map, so the emitted C struct would define no such member
# and the first compiled reader of it (mojo/middle/comptime.py's
# `_comptime_alias_template` / `_eval_alias_application`) would have been a
# gcc failure of the whole self-host TU — the defect class the test's
# docstring records (Parser.errors, ImportStmt.lazy, StructDef.presence_fields).
# Registered by no suite job, which is why no run ever saw it. It is a pure
# source-text reader (0.0 GB, sub-second, no build) and it is NOT cached,
# matching the reg-pin convention: the map it audits IS the input, and a
# recorded PASS would replay over exactly the change this pin exists to catch.
test('selfhost-struct-layout-map',
     [PY, 'test_selfhost_struct_layout_map_regression.py'], mem='tiny',
     desc='every field declared in fire_compiler.py has a row in the '
          'hardcoded struct_field_types map in module_gen.py, so the emitted '
          'self-host C struct defines every member the closure reads')
test('presence-store-before-mint',
     [PY, 'test_presence_store_before_mint.py'], mem='tiny',
     desc='a field is not minted presence-tracked after a store of it was '
          'emitted without a bit (import-cycle order; self-hosted compiler '
          'AttributeError on var_types)')
test('module-alias-class-method',
     [PY, 'test_module_alias_class_method.py'], mem='small',
     desc='`mod.Class.method(args)` through a module alias calls the method '
          '(it was the unknown-method stub: ~2600 TypeLattice predicates in the '
          'self-hosted compiler were all false)')
test('annotated-self-field-struct',
     [PY, 'test_annotated_self_field_struct.py'], mem='small',
     desc='`self.f: Cls = make()` types the field Cls *, not the erased word '
          '(the IR\'s Instr.lhs: the self-hosted compiler printed garbage)')
test('itcursor-cursor-for',
     [PY, 'test_itcursor_cursor_for.py'], mem='tiny',
     desc='itcursor.cursor_for returns the record through _as_dict (a boxed '
          '`.get` result crashed the self-hosted compiler lowering len(x))')
test('call-node-params-annotated',
     [PY, 'test_call_node_params_annotated.py'], mem='tiny',
     desc='lowering helpers annotate their call-node parameter (an unannotated '
          '`node.args` param was typed `Ex *` by field evidence and the '
          'self-hosted compiler read a type tag as a list)')
test('ctx-params-annotated',
     [PY, 'test_ctx_params_annotated.py'], mem='tiny',
     desc='a `ctx` parameter (the middle tier\'s generator) is annotated: '
          'unannotated, `ctx.var_types` is a dynamic getattr in the '
          'self-hosted compiler')
test('tagged-param-forwarded',
     [PY, 'test_tagged_param_forwarded.py'], mem='small',
     desc='a tagged `= None` parameter forwarded to another keeps its box '
          '(mojo_unbox_plain turned the omitted argument into 0)')
test('method-none-default-boxed',
     [PY, 'test_method_none_default_boxed.py'], mem='small',
     desc='a method call passes a `= None` parameter (the tagged word) as the '
          'None box, not the integer 0 (self-hosted compiler crash)')
test('runtime-function-not-prefix',
     [PY, 'test_runtime_function_not_prefix.py'], mem='tiny',
     desc='"runtime helper" is an rt_sigs lookup, not a `mojo_` prefix: the '
          'compiler\'s own mojo_middle_* symbols were handed an unconverted '
          'None box (self-hosted compiler crash under ASLR)')
test('presence-helpers-annotated',
     [PY, 'test_presence_helpers_annotated.py'], mem='tiny',
     desc='the presence-bit helpers take an annotated StructDef (an '
          'unannotated one was a dynamic getattr that killed the '
          'self-hosted compiler on its first compile)')
test('uncompiled-marker-alias',
     [PY, 'test_uncompiled_marker_alias.py'], mem='tiny',
     desc='a call through `import a.b as alias` of a COMPILED module is not '
          'lowered to a "module not compiled" raise (the self-hosted '
          'compiler died on its first compile)')
test('sys-maxsize-value',
     [PY, 'test_sys_maxsize_value.py'], mem='small',
     desc='`sys.maxsize` read as a value compiles (the self-hosted compiler '
          'died on startup in comptime.py\'s module-level _HOST_IS_32BIT)')
test('selfhost-class-tables-literal',
     [PY, 'test_selfhost_class_tables_literal.py'], mem='tiny',
     desc='GimpleGen\'s class-level signature tables are all-literal: one computed entry '
          'empties the whole table in the compiled compiler (_KNOWN_SIGS: bin/hex/oct '
          'lost their char * return type)')
test('tagged-select-no-none',
     [PY, 'test_tagged_select_no_none.py'], mem='tiny',
     desc='_tagged_cmp_select/_tagged_arith_select answer "does not apply" with a '
          'value, not None (the self-hosted compiler lowered every `a + 1` to nothing)')
test('imported-default-padding',
     [PY, 'test_imported_default_padding.py'], mem='small',
     desc='a call to an imported module\'s defaulted function pads with the '
          'definer\'s own defaults in an import cycle (the self-hosted compiler '
          'wrote every statement at column 0: build.assign lost indent=2)')
test('importer-param-forwarder',
     [PY, 'test_importer_param_forwarder.py'], mem='small',
     desc='an importer compiled before its definer in an import cycle links: '
          'the definer also defines the overload suffix the earlier call '
          'sites hashed (annotated_return_ctype / _pack_kwargs_dict family)')
test('dotted-module-global-accessor',
     [PY, 'test_dotted_module_global_accessor.py'], mem='small',
     desc='a module global read through a dotted project import links: the '
          'extern accessor is named after the definer\'s spelling, not the '
          'file basename (mojoc/selfhost undefined *__mojo_global_get_*)')
test('selfhost-sig-types-declared',
     [PY, 'test_selfhost_sig_types_declared.py'], mem='tiny',
     desc='every struct type a _SELFHOST_SIGS row names is declared in a '
          'compiler-source module that does not define it (WordFacts: the '
          'mojoc / stdlib-dylib `unknown type name` failure)')
# Every global name a compiler source reads must be bound somewhere. A
# `NameError` in a branch only the whole-closure dump reaches is not a compile
# error anywhere else, so it silently rolled a module compile back to source
# inclusion (the closure's `_as_list` / `kwarg_exprs`). 0.1 GB, ~2.5 s, no
# build, no cache.
test('compiler-source-names-bound',
     [PY, 'test_compiler_source_names_bound.py'], mem='tiny',
     desc='every global name a compiler source reads is bound at module scope '
          '(a NameError here silently rolls a closure module compile back to '
          'source inclusion)')
test('runtimediff', [PY, 'test_runtime_diff.py'], mem='tiny', cache=True,
     extra=GIMPLE_SOURCES + ['fire_compiler.py', 'myinterpreter.py', 'fire.py',
                             'test_runtime_diff.py'],
     desc='interpreter vs JIT: identical stdout and exit code')
# The interpreter's OWN output, against a directly-imported one: it runs
# `fire_compiler.py`'s `py_tokenize` twice, once imported and once reached
# THROUGH `myinterpreter.py`'s `Interpreter` executing that file's own source,
# and requires identical token streams AND identical exception types and
# messages over 67 corpus texts (18 snippets plus 49 whole files).
#
# It is the only check of its kind and the reason it exists is that an
# interpreter bug produces a WRONG ANSWER, not an exception: the compiled path
# is then wrong in the same direction and every engine-vs-engine diff in the
# tree stays clean. That is how `@classmethod`'s `cls` binding the first real
# ARGUMENT, and `@deco` being parsed and then never applied at all, stayed
# invisible (`bug:UNTESTED` 3.2 -- and what `interporacle` was written for).
#
# It ran by NOTHING until 2026-10-02: it loaded `mojo/ast_nodes.mojo`,
# `mojo/tokenizer.mojo` and `mojo/parser.mojo`, none of which exists, and
# reported success while dying at its first `open()`. Repointed at
# `fire_compiler.py` rather than deleted, and the corpus grew from eight
# hand-written snippets to whole real files.
#
# `extra` names BOTH subjects, not just the test: the oracle is "the same
# function through two engines", so a change to either `fire_compiler.py`'s
# tokenizer or `myinterpreter.py`'s evaluation of it is exactly an input.
# Measured 0.1 GB peak through memcap's own report, one run alone under
# `tools/memslot.py --gb 8`, about a second -- `tiny`.
test('interp-tokenizer-oracle', [PY, 'test_myinterpreter_validation.py'],
     mem='tiny', cache=True,
     extra=['test_myinterpreter_validation.py', 'fire_compiler.py',
            'myinterpreter.py', 'formal/examples'],
     desc='the interpreter\'s tokenizer vs the imported one, over the corpus '
          'of snippets and whole files')
test('metalgpu', [PY, 'test_metal_codegen.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_metal_codegen.py',
                             'mojo/middle/metal_ops.py',
                             'mojo/backend_gimple/device_select.py',
                             'mojo/backend_gimple/emit_metal.py'],
     desc='Metal codegen: op tables, device-region selection, MSL emission, '
          'and the generated MSL compiled by Apple\'s real compiler and run '
          'on the GPU against a CPU reference')
test('md2html', [PY, 'test_md2html.py'], cache=True, mem='tiny',
     extra=['tools/md2html.py', 'test_md2html.py',
            'doc/GPU_OFFLOAD_PLAN.html', 'doc/METAL.html'],
     desc='the docs\' HTML generator keeps every word of its Markdown, and '
          'the committed HTML is not stale')
# `timeout=7200`: this job builds 56 real programs through
# `driver.compile_program`, and every compiler-fingerprint change invalidates
# the CAS artifacts (the key folds in the codegen sources), so a gate on a tree
# with a codegen change pays a full COLD pass here. Measured: 1,349-3,352 s over
# the 2026-11-02..11-19 gates; 3,298.6 s on head 8e1d4ee43 where it last passed;
# and four consecutive gate runs on 2026-11-19 (12:33, 13:35, 15:54, 16:54) hit
# the 3600 s default exactly and were reported [TIMEOUT] — a job killed for
# doing 56 builds, not a wedge. 7200 s is 2x the measured slowest pass, the same
# headroom standard as `stdlib-syntax` below.
test('linkmode', [PY, 'test_link_mode.py'], cache=True, mem='tiny',
     timeout=7200,
     extra=GIMPLE_SOURCES + ['fire_compiler.py', 'myinterpreter.py', 'fire.py',
                             'driver.py', 'test_link_mode.py'],
     desc='the real driver.compile_program link-mode pipeline',
     disabled='bugs/gate-linkmode.md')
test('no-new-casts', [PY, 'test_no_new_container_casts.py'], cache=True,
     mem='tiny', extra=GIMPLE_SOURCES + ['test_no_new_container_casts.py'],
     desc='grow-only allowlist on ad-hoc container casts (text scan)')
# The typed-IR checker over real emitted code (the GIR plan). GCC verifies only
# `__GIMPLE`-tagged functions and never a call's arguments, and a mismatched
# argument is passed unconverted (an `int` for an `int64_t` parameter arrives
# with garbage upper bits; measured with gcc-mp-15 on arm64). So this is the
# only job that type-checks every statement the backend emits. Its BASELINE
# counts may only shrink.
# Stage 4 of the GIR plan: the count of string-typed type tests in the backend
# (`.endswith(' *')`, `== 'int64_t'`, ...) may only fall.
test('type-string-ratchet', [PY, 'test_type_string_ratchet.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_type_string_ratchet.py'],
     desc='string-typed type tests in the gimple backend may only shrink (stage 4 ratchet)')
# Every program in tools/pydiff_ok.txt must print what CPython prints (the
# corpus is tools/pydiff_corpus; the finder is tools/pydiff.py). The list may
# only grow, so a fix that lands is locked in and a regression is named.
# `timeout=7200`: this job compiles and runs the 296 listed corpus programs
# cold (8 at a time), so a gate landing a codegen change pays the whole
# sweep cold. Measured from `build/suite-timings.jsonl`: passes at
# 2,623.4 s (head a2c9d037d) and 2,966.2 s (head 1742f2d0d), then [TIMEOUT]
# at the 3600 s default in the gates at cf4aa5a36 and 48d0d3e7e and in
# single-job probes at 184b1fe61, 71841984c and b26eb7153f (3600.1 s each)
# -- a job killed while doing complete, correct work, which is what the
# gate ledger then recorded as a b26eb7153f regression. 7200 s is 2x the
# slowest measured pass (2,966.2 s), the same headroom standard as
# `linkmode` above. The one program failure behind the cf4aa5a36 red,
# flow/23_mixed_int_float (int `/` folded to floor division), was fixed
# at the root in d1f8af0d4; the job is re-enabled on that fix plus this
# timeout, with the full listed corpus re-run green to prove it.
# Re-enabled 2026-12-15 (ADAPT, bug-land-gate-pydiff-ratchet-2): the red at
# e0cc1ca43b was classes/12_linked_list_nodes (a refs-field bare-0 None read
# through the box-kind gate) and params/39_sorted_copy_vs_inplace (a mutator's
# int-0 value folded to a constant-False `is None`). The classes/12 half
# landed separately as f85e8dbe7 (integrated 9f0e3c668); this change carries
# only the mutator half (`_mutator_none_value` + `_MUTATOR_NONE_METHODS`), so
# the two landings do not duplicate `member_word_none_param_obs` or its pin.
# With f85e8dbe7 present the full listed corpus re-runs green (296/296,
# measured on the integrated tree); on a tree without f85e8dbe7 classes/12
# still crashes, which is that change's pin, not this one's.
# Re-enabled 2026-12-16 (bug-gate-pydiff-ratchet): the red at e14037b1ad was
# flow/19_int_floor_mod_negative -- its loop binds the pair targets through
# the tagged list reads, so `//`/`%` route to mojo_floordiv_word/
# mojo_mod_word, whose plain-int arms carried the guard
# `x >= 0 || y < 0 || x % y == 0`: the floor correction was SKIPPED for a
# positive dividend over a negative divisor (7 // -2 answered -3, CPython
# -4). The guard is now the sign-differ test __mojo_floordiv already uses
# (`(x ^ y) < 0`); the same pass fixed _bi_divmod's bignum arm double-
# counting the divisor sign onto the remainder ((2**200) % -7 answered
# -11, CPython -3 -- found by the new pin, not by this job's red). Both
# arms are pinned by test_regress_int64_native_arith.py's
# word_floordiv_mod_plain_arm_sign_rule /
# word_floordiv_bignum_mixed_sign_remainders cases; the full listed corpus
# re-runs green (296/296, measured on this tree), and the doc is deleted in
# this commit, per its own switch.
# Re-enabled 2026-12-25 (bug-gate-pydiff-ratchet): the red at 8c30b0f9d2 was
# containers/24_tuple_list_sort -- a mixed tuple list's element-slot record
# was written into _tuple_slot_types (a tuple VALUE's OWN slots), so
# `records[0]` read the tuple's slot 0 string through the list's element
# accessor. The record now lives in _elem_tuple_slots (the existing
# element-tuple table), with _ls_list, loops and sort keys reading the table
# that matches their question; the full listed corpus re-runs green (296/296).
test('pydiff-ratchet', [PY, 'test_pydiff_ratchet.py'], cache=True, mem='tiny',
     timeout=7200,
     extra=GIMPLE_SOURCES + ['test_pydiff_ratchet.py', 'tools/pydiff.py',
                             'tools/pydiff_ok.txt', 'exec_budget.py',
                             *RUNTIME_INPUTS, 'test_gimple_runner.py'] + sorted(
         os.path.relpath(p, REPO)
         for p in glob.glob(os.path.join(REPO, 'tools', 'pydiff_corpus', '*', '*.py'))),
     desc='programs that match CPython keep matching (ratchet over tools/pydiff_corpus)')
test('tsolve', [PY, 'test_tsolve.py'], cache=True, mem='tiny',
     extra=['test_tsolve.py', 'tools/tsolve_report.py',
            'mojo/backend_gimple/module_gen.py', 'mojo/backend_gimple/emit_loops.py',
            # the import-cycle members: this job's red at 45b9e40837 was a
            # cycle edge added in cross_module.py, which the extra list did
            # not cover, so a recorded PASS could replay across the regression
            'mojo/middle/funcs_shared.py', 'mojo/middle/cross_module.py',
            'mojo/middle/calls_shared.py', 'mojo/middle/infra_infer.py',
            'mojo/middle/spread_shared.py'] + sorted(
         os.path.relpath(p, REPO)
         for p in glob.glob(os.path.join(REPO, 'mojo', 'tsolve', '*.py'))) + [
         'fire_compiler.py', 'ast_rewriter.py'],
     desc='whole-closure type solver: join/from_annotation/ret_ctype rows, summaries, fixpoint (doc/TYPE_SOLVER.md, 4)')
test('module-global-attr-read', [PY, 'test_module_global_attr_read.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_module_global_attr_read.py', 'fire.py',
                             'imports.py'],
     desc='a struct-typed module global read through its module (print(a.BOX.n)) reads statically')
test('return-disagreement', [PY, 'test_return_disagreement.py'], cache=True, mem='tiny',
     extra=['test_return_disagreement.py', 'mojo/backend_gimple/emit_funcs.py', 'gimple_codegen.py'],
     desc='the early-decision disagreement classes (same | refined | weak | conflict), the GIR type solver precision fix 4.5')
test('global-homonym-struct', [PY, 'test_global_homonym_struct.py'], cache=True, mem='tiny',
     extra=['test_global_homonym_struct.py', 'fire.py', 'gimple_codegen.py',
            'mojo/backend_gimple/module_gen.py', 'mojo/middle/funcs_shared.py'],
     desc='two modules declare one global name with two struct types: each keeps its own (the GIR type solver precision fix, 4b)')
test('import-class-name-collision', [PY, 'test_import_class_name_collision.py'], cache=True, mem='tiny',
     extra=['test_import_class_name_collision.py', 'fire.py', 'gimple_codegen.py',
            'mojo/backend_gimple/emit_calls.py', 'mojo/backend_gimple/emit_funcs.py',
            'mojo/backend_gimple/emit_methods.py',
            'mojo/middle/funcs_shared.py', 'mojo/middle/resolve_shared.py'],
     desc='an imported class constructs itself through both spellings: the bare from-import name, and `mod.Class()` bound to a module global (a typed struct pointer, so `q.add` dispatches to the class)',
     disabled='bugs/hard/gate-import-class-name-collision.md')
test('import-cycle-sigs', [PY, 'test_import_cycle_sigs.py'], cache=True, mem='tiny',
     extra=['test_import_cycle_sigs.py', 'fire.py', 'gimple_codegen.py',
            'mojo/backend_gimple/emit_funcs.py', 'mojo/backend_gimple/module_gen.py',
            'mojo/backend_gimple/emit_resolve.py', 'mojo/middle/funcs_shared.py',
            'mojo/middle/resolve_shared.py', 'mojo/tsolve/__init__.py'] +
           sorted(os.path.relpath(p, REPO)
                  for p in glob.glob(os.path.join(REPO, 'mojo', 'tsolve', '*.py'))),
     desc='an import-cycle back-edge gets the solver return type: output matches python, no conflicts (doc/TYPE_SOLVER.md, S1)')
test('tsolve-report', [PY, 'tools/tsolve_report.py', 'fire.py', 'selfhost.ci'], cache=True, mem='tiny',
      extra=['tools/tsolve_report.py', 'fire.py', 'gimple_codegen.py',
             'mojo/tsolve/__init__.py', 'mojo/tsolve/solve.py',
             'mojo/tsolve/lower.py', 'mojo/tsolve/summary.py',
             'mojo/tsolve/summarize.py', 'mojo/tsolve/sty.py',
             'mojo/middle/funcs_shared.py'],
      desc='S2 shadow report: solver vs backend return types over the self-host closure (doc/TYPE_SOLVER.md, S2)')
test('gimple-lint', [PY, 'test_gimple_lint.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + sorted(
         os.path.relpath(p, REPO)
         for p in glob.glob(os.path.join(REPO, 'mojo', 'ir', '*.py'))) + [
         'test_gimple_lint.py', 'tools/gimple_lint.py', 'runtime/fire_runtime.h',
         'fire_compiler.py', 'myinterpreter.py', 'module_loader.py', 'cas.py',
         'ast_rewriter.py', 'fire.py', 'hello.mojo', 'class_jit.mojo',
         'test_struct.mojo', 'array_ops_jit.mojo'],
     desc='typed-IR check of emitted GIMPLE: call arguments, copies, returns (ratchet)')
# The tool prints the name it was INVOKED as (fire / mojoc / stage2/mojo), not a
# hard-coded one. Registered by the integrator: the test landed with help-rename
# but in no bucket, which turned `suite-self-test`'s estate check red.
#
# `mem='tiny'` and in `check`, both added here rather than at registration:
# registering a test is not the same as running it, and 19 of this registry's
# members sat in NO bucket at all — named by a spec, in the estate's inventory,
# and executed by nothing. Every one is in a bucket now, and
# test_suite.py's `the buckets:` checks are what keeps it that way. This one is
# 1.1 s and 0.04 GB, which is what the everyday bucket is for.
test('cli-usage-text', [PY, 'test_cli_usage_text.py'], cache=True, mem='tiny',
     extra=['test_cli_usage_text.py', 'fire.py', 'fire_main.py', 'fire_compiler.py'],
     extraglob=['**/*.py'],
     desc='the tool prints the name it was invoked as, in usage, -v and every error')
# `extraglob=['**/*.py']` is the same hole `suite-self-test` documents, one
# subject over: `test_no_stale_command_name_in_prose` WALKS every `.py` file in
# the tree (it ratchets `mojo <command>` out of the prose, and its doc was
# deleted with the sweep that emptied it), so its subject is a SET that no
# entry in `extra` can name. Keyed on the four files above, adding the old
# command name to `module_loader.py` would move no key, the recorded PASS would
# be replayed, and the check written to catch exactly that would not run. A
# cached job is a promise that its inputs are its subject.

# The other ratchet, and the one with the larger corpus. CLAUDE.md deletes a bug
# doc when its bug is fixed, and every citation of that doc is left pointing at
# nothing: 480 of them, across 156 files, at last measurement. A `check()` over
# the corpus cannot land while it is that size — it would be red on arrival and
# in every branch that did not cause it — so this is the one shape that can:
# `--ratchet` fails only when a file GAINS a citation, against per-file ceilings
# in `tools/dangling_refs_baseline.py`. The corpus drifted red while nothing
# was watching it (2026-11-09: 28 files over their baselines) and the campaign
# that cleared it landed, so the older `expect=` marker and its doc are both
# gone and this job is plain green: measured 2026-11-22, `--ratchet` exits 0.
#
# It was briefly switched OFF with a `disabled=` marker after the gate at
# 0d832b8d39, and the job is turned back on here because the red that filing
# recorded is gone from master: the file that had gained the citations was the
# `CODEGEN_imported_str_global_return_int64` bug report, which cited two
# deleted gate-bootstrap-stage2-cc docs and has since been deleted with its own
# fix (6148b8cbf), so the gain went with the file. A red this job reports is
# fixed by the prose rewrite `--ratchet`'s own message asks for, never by
# re-adding the marker.
#
# Turned back on again 2026-12-09 after the 0751f8cb6b gate went red on it
# (first bad 1feecbc787): two files had gained citations of docs deleted
# with their fixes — the maybe-none `+` guard (f0f7ed411) and the row-less
# generic-repr fix (5f82916cc) — and both citations now name the bug and
# its fix commit instead of the deleted doc.
#
# Turned back on again 2026-12-09 after the 34f0a6cb84 gate went red on it
# (first bad f17e9ae71a, last good 709a2ef119): that merge landed the
# tagged nested-tuple-slot fix, which deleted its bug doc and retargeted
# the citation in the generator-runner ledger's case-2 note, but the merge
# also combined in a newer revision of the same ledger whose still-open
# section cited the deleted doc by path — the merged tree cited a doc
# the merge itself had deleted, and listed the fixed case as open. That
# citation now names the bug, its fix commit (8ccdf68d0) and its
# regression tests, and the case is recorded landed.
#
# Turned back on again after the af228f61dd gate went red on it (the ledger's
# bisect window, a919d90d6d..66987893e7, is the segment aa38ff597 already
# fixed; after that re-enable the job went red again on two gains -- the
# disjunction doc deleted by 41ec1df3b left its row in the derived
# OPEN_WORK index, regenerated here with `formal_doc_index.py --write`, and
# the GATE ratchet doc deleted by 58eee558d was still named by path in a LAND
# doc's Status entry, now naming the bug and its deleting commit instead).
#
# Turned back on again after the 9f6376bc37 gate went red on it (the gate
# ledger's bisect window, a919d90d6d..66987893e7, is that same already-fixed
# segment; the gains at 9f6376bc37 were two) -- the x86-endtoend-memory-ceil-4
# LAND doc's generated "Original work" line named the ceil-3 LAND doc by path,
# and 899e06a32 (DROP ceil-3: obsolete, master already adjudicated its work in
# 077fc9afd) deleted that doc after the line was written, stranding it; and
# the GATE finding doc filed at 4c6ef2f3c to report that very gain quoted the
# deleted ceil-3 path verbatim in its own text, a second gain from birth. The
# ceil-4 line now names the bug and its deleting commits instead of the path,
# and the finding doc leaves with the fix, as a fixed bug's doc does.
#
# Turned back on again after the 688759c0fc gate went red on it (first bad
# 8a7219b851, last good 6239255672): that red reproduces alone on master and is
# not load, and its three gains are all the same merge artefact -- a class
# directory move rewrote the citations in the tree it saw, and a branch cut
# BEFORE the move landed afterwards still spelling the old path --
#   * the x86 endtoend memory-ceiling over8GB part-4 doc (since deleted with
#     the sequential-emission memory fix, 2026-12-21) cited the part-1 doc at
#     the bugs/ root; the split moved that doc to bugs/mid/ and
#     0373d4dfe moved it on to bugs/hard/, and the part-4 correction paragraph
#     was written on a branch cut before those moves; and
#   * test_gimple_string_nul_literal.py and test_gir_selfhost_worklist_part5.py
#     cited the NUL-string worklist doc at the bugs/ root; that branch
#     (7ef2d92f4) was cut before c286cb39d moved the doc into bugs/mid/ and
#     landed after it, so the mover rewrote the part8 test it could see and
#     never saw these two, which were not on master yet.
# The three citations now name the class directory the docs live in (both docs
# are open work, so they stay), the gate-doc-refs doc leaves with the fix, and
# the round is pinned in
# test_gate_doc_refs_688759c0_gains_are_retargeted.
#
# Turned back on again after the bb5c5b23a6 gate went red on it, by ADAPT
# of `work/fix-gate-doc-refs` (244b0a5fd) rather than a cherry-pick: the
# branch's regenerated open-work index is superseded on master by
# 662e65724 (which regenerated the same index -- 30 documents, check
# PASS -- dropping the deleted bridge row and retargeting the moved
# x86-endtoend row), so taking the branch's index would conflict and
# regress rows gained since. The ratchet was still red at 236149860 on
# the same move-artefact shape: 14f728eba moved the ELF part-1 doc into
# `bugs/mid/` (rewriting the index row it could see), but
# `test_formal_elf_runtime_bind.py` (fd18910e2) and the ELF part-2 doc
# (236149860) were cut before that move and landed after it citing the
# part-1 doc at the bugs/ root. Both citations now name `bugs/mid/`,
# the gate-doc-refs doc leaves with the fix, and the round (both halves
# pinned) is recorded in
# test_gate_doc_refs_bb5c5b23_and_2361498_gains_are_retargeted.
#
# Turned back on again after the 90778e0117 gate went red on it (first bad
# 5b46a8b429, last good 98ac35f5d7, and red alone on master -- the ratchet
# exits 1 naming both files, so it is not load): two gains, each a citation
# in a test landed by the very commit that deleted the cited doc with its
# fix -- test_raise_frees_fresh_temp.py named the raise-path fresh-temporary
# leak's doc (part 6, fixed and deleted by ea4dba588), and
# test_cross_module_method_nonescaping.py named the imported-struct
# non-escaping-method leak's doc (part 7, fixed and deleted by cab7a9f05).
# Both citations now name the bug and its fix commit instead of the deleted
# doc, the gate-doc-refs doc leaves with the fix, and the round is
# pinned in test_gate_doc_refs_90778e01_gains_are_retargeted.
#
# Turned back on again after the ef23434fac gate went red on it (first bad
# 166f77a7cc, last good 522eb2eed7, and it reproduces alone on master -- the
# ratchet exits 1 naming four files, so it is not load). Three gains are the
# stale-sibling-path shape: a bug doc filed citing a sibling that had already
# been deleted or MOVED into `bugs/mid/`, written against a base cut before
# that move and landed after it --
#   * the bigbody-peak part-1 doc named the frame-carry shrink's doc, deleted
#     with its fix (c7cb3e0c5), and named the ceiling-registration part at the
#     `bugs/hard/` path after 28743f54d moved it to `bugs/mid/`;
#   * the ret-block part-2 doc abbreviated part 1 and part 3 with a literal
#     `...` in place of the common stem, which read as a citation of a file
#     called `...-part2-part1-part3.md`; and
#   * the wide_expr gap-branch doc's decision tree named the part-4 doc it
#     says to FILE (never a path this tree resolves) by a full `bugs/` path.
# The first two now name the live class directory (their docs are open work,
# so a retarget rather than a delete is the fix), the deleted sibling names
# its fix commit instead, and the planned part-4 filename became a stem in
# prose. The fourth gain was the finding doc filed at 4facb3302 to report the
# first three: it quoted every dangling path verbatim, so it was red from
# birth and leaves with this fix, as a fixed bug's doc does. The gate doc
# leaves with the fix and the round is pinned in
# test_gate_doc_refs_2026_12_11_gains_are_retargeted.
#
# Turned back on again after the 1b2ffde2fe full gate went red on it (last
# good 3b16dc0320, first bad 01623422e6, and it reproduces alone on master --
# the ratchet exits 1 naming one file, so it is not load). The one gain was
# the formal/elf part-4 doc citing the no-externs DT_NEEDED case by the path
# of a bug doc that its fix e2263d592 deleted; that citation now names the
# fix commit. The gate doc leaves with the fix, and the round is pinned in
# test_gate_doc_refs_e2263d592_gain_is_retargeted.
#
# Turned back on again after the 2d2d86707d full gate went red on it (the
# ledger's last good 3b16dc0320, first bad 01623422e6, and it reproduces
# alone on master -- the ratchet exits 1 naming three files, so it is not
# load). The e2263d592 gain above was fixed at 48d1dae97, but three later
# gains re-broke it:
#   * the eval_eq bridge split (358533c00) filed its part-2 doc citing the
#     x86 endtoend memory-ceiling part-1 doc at the bugs/ root; that doc
#     lives in bugs/hard/ now, so the citation names bugs/hard/;
#   * the shared is_none_literal_expr fix (d6c9a9042) deleted its GIR
#     part4-part3-part1 doc, which its regression test still cited by path;
#     the test now names the fix commit; and
#   * the DOCREFS pins finding doc quoted the eval_eq bridge docs at the
#     paths 5aa601a29 and e65f45163 moved them from; its pins are retargeted
#     to bugs/hard/ and bugs/mid/ respectively and the finding doc leaves
#     with this fix, as a fixed bug's doc does.
# The gate doc leaves with the fix, and the round is pinned in
# test_gate_doc_refs_2d2d8670_gains_are_retargeted.
#
# The fb6edb74 full gate went red on it again (the ledger's last good
# 3b16dc0320, first bad 01623422e6, and it reproduces alone on master --
# the ratchet exits 1 naming one file, so it is not load). The one gain
# was the eval_eq frame-carry part-3 doc (now in bugs/hard/), citing
# ret-block part 1 by the path of the doc that its fix 77621612a deleted,
# ret-block part 2 at the bugs/ root after 4e87cbb1c moved that doc to
# bugs/mid/, and part 2 abbreviated with a literal `...`. Part 1 now
# names its fix commit and part 2 names bugs/mid/; the round is pinned
# in test_gate_doc_refs_fb6edb74_gain_is_retargeted.
#
# The 02ba526ceb full gate went red on it again -- and on the regress pins'
# job too, whose filing docs both left with this fix: four files had gained
# citations of docs deleted with their fixes or moved to class directories --
#   * the cross-arch dylib part3-part1/part2 docs named the fp16-param
#     runtime doc by its bugs/ path after dbf65dd72 deleted it with its fix,
#     and part 2 also named the dylib gate doc by path after b08331bf9
#     deleted it when it re-enabled that job;
#   * the eval_eq bigbody-peak part doc named its sibling part 2 at the
#     bugs/ root and its prerequisite sub-part 2 in bugs/mid/ after moves
#     had taken the siblings to bugs/mid/ and bugs/hard/;
#   * the bracketed-method-field-set registration pin quoted its gate doc
#     path twice after cd0d35ba3 deleted it with the job's re-enable.
# All four now name the bug and its fix commit, or the doc's current class
# directory; the round is pinned in
# test_gate_doc_refs_02ba526c_gains_are_retargeted. Both filing docs
# (gate-doc-refs and gate-doc-refs-ratchet-regress) leave with the fix and
# both jobs come back enabled, their markers removed in the same commit.
#
# Turned back on again after the 847f30dc58 full gate went red on it
# (ledger: last good c9bcb9cb40, first bad 847f30dc58 -- the integrate
# of the type-string-ratchet fix 90d612826 -- and red alone at that
# commit, exiting 1 naming one file, so it is not load). The one gain
# was the --apply-peaks labelling finding doc filed by that same fix
# commit, citing the type-string-ratchet gate doc by its `bugs/` path
# in the very commit that deleted that doc with the fix (the
# SUITE_apply_peaks_labels_any_run_a_full_gate finding). The citation
# now names the fix commit 90d612826 instead of the deleted path
# (retargeted by 928002120), the gate-doc-refs doc leaves with this
# fix, and the round is pinned in
# test_gate_doc_refs_847f30dc_gain_is_retargeted.
#
# Turned back on again after the b11f1eed69 full gate went red on both this
# job and the regress pins' job (ledger: last good 52c275088e, first bad
# c7fd5a36ac -- a merge -- and red alone on master, exiting 1 naming 38
# files, so it is not load). The gains are the unpark move artefact one
# round later, plus four citations of docs deleted with their fixes:
#   * thirty-four files cited a doc at its parked xhard/ path after the
#     unpark moves took the docs to bugs/hard/ (one to the bugs/ root);
#     those citations now name the class directory the doc lives in;
#   * the QA postcheckin doc named the formal-doc-truth filing by path
#     in the commit that deleted it (562070486, landing b2e7e65a3);
#   * the contextlib doc named the coro star-args str/double doc by path
#     after 10ee514eb deleted it with its fix;
#   * the recover-land part-2 doc named its parent part-1 doc by path
#     after 8d17f3461 deleted it with its fix; and
#   * the instance-module sidecar pin named the gate-gimple doc by path
#     after 513acde30 deleted it when it re-enabled that job.
# The last four now name the bug and its fix commit instead of the deleted
# path. Both filing docs (gate-doc-refs and
# gate-doc-refs-ratchet-regress) leave with the fix and both jobs come back
# enabled, their markers removed in the same commit; the round is pinned in
# test_gate_doc_refs_b11f1eed_gains_are_retargeted.
#
# The key covers `**/*.md`, `**/*.py`, `**/*.mojo` and `**/*.lean` because
# the walk's subject is every `.md`, `.py`, `.mojo` and `.lean` in the tree
# — `fire_compiler.py` alone is 24 of the citations, and a key that cannot
# see a change there serves the last green run. Same promise
# `suite-self-test` makes with `**/test_*.py`.
test('doc-refs', [PY, 'tools/dangling_doc_refs.py', '--ratchet'], cache=True,
     mem='tiny',
     extra=['tools/dangling_doc_refs.py', 'tools/dangling_refs_baseline.py',
            'checked_run.py'],
     extraglob=['**/*.md', '**/*.py', '**/*.mojo', '**/*.lean'],
     desc='no file cites a deleted bug doc more than it used to',
     disabled='bugs/gate-doc-refs.md')
# The ratchet's own regress pins. This file was named by no spec and sat in
# no bucket (the estate check excused it only through the `*regress*` family
# rule), so its pins ran only when someone ran the file by hand -- and two
# of them went stale unnoticed that way. Registered next to `doc-refs` with
# the same cache key as that job (its subject is the same tree walk, plus
# `tools/suite.py`, which two of its pins import), and its own file named
# in `extra` as every cached spec's must be. Re-enabled 2026-12-12 with its
# filing doc, the 02ba526ceb gate run's regress-side half; the round is
# pinned in test_gate_doc_refs_02ba526c_gains_are_retargeted.
# The 1742f2d0db full gate went red on both jobs again (ledger: last good
# d688f4bd33, first bad 8d83cab2cd; the ratchet reproduced alone on master,
# exiting 1 naming two files, so it was not load), and the ledger re-filed
# this job's side with the gate-doc-refs-ratchet-regress doc. The two gains
# -- each a citation in a file landed by the commit that deleted the cited
# doc, the colon-fanout finding doc's regex example quoting a fictional LAND
# doc by path, and the formal-receiver-spelling registration pin quoting
# its gate doc's path after 4e47eab3f deleted it -- were retargeted by
# 6b27e6d77, which re-enabled doc-refs and deleted the gate-doc-refs doc
# with the fix. This commit retires the regress-side filing doc and re-
# enables the job, the ratchet being green on master; the round is pinned in
# test_gate_doc_refs_1742f2d0_gains_are_retargeted.
# The 20a05f2bf9 full gate re-filed this job's side (53801aae2 re-added the
# disabled= marker and the doc) on a red that was a move artefact, not a
# regression: 07630bd1f moved the eval_eq bigbody-peak part-1 doc from
# bugs/mid/ to bugs/hard/ and updated only the derived index and the README,
# so the 02ba526c pin's read of it raised FileNotFoundError (the gate
# transcript names exactly that line). The pin now follows the doc to
# bugs/hard/; this commit takes the marker off and the filing doc leaves
# with the job green -- the two-state contract the doc itself states.
# The cf4aa5a367 full gate re-filed this job's side (ledger: last good
# d688f4bd33, first bad 8d83cab2cd, the same segment as the 1742f2d0
# filing above). On that tree the ratchet itself was green and the pins
# were stale (a doc one pin asserted deleted had been re-filed, then
# left again in e9a209677). The park commit e403c4f80 then turned the
# ratchet red on master by itself: 14 parked records over a 0 baseline,
# while its parent was green. Parked records are frozen snapshots, not
# live citers: `candidates()` in tools/dangling_doc_refs.py now prunes
# the parked directory (tools/control.py's `doc_exists_for` prunes the
# same directory from the live-doc walk, and a doc resumes by moving
# back, which re-enters the walk), while citations OF parked docs still
# resolve. The two pins that read the arm64 coverage doc in its old
# class directory follow it to the parked directory. This commit takes
# the marker off and the filing doc leaves with it; the round is pinned
# in test_gate_doc_refs_cf4aa5a3_xhard_park_not_live_citers.
# The b11f1eed69 full gate re-filed this job's side on the same red as
# doc-refs above (the unpark move artefacts plus the four deleted-doc
# citations); the two pins that read the arm64 coverage doc in the parked
# directory now follow it to bugs/hard/, where cdf00545d resumed it, and
# the cf4aa5a3 pin's parked-record example (the gate-gimple record) resumed
# to bugs/hard/ in d52a74bb6 and left with its fix in 513acde30, so that
# pin now asserts the exclusion mechanism and the deletion instead of a
# parked file on disk. This commit takes the marker off and the filing doc
# leaves with it; the round is pinned in
# test_gate_doc_refs_b11f1eed_gains_are_retargeted.
test('doc-refs-ratchet-regress', [PY, 'test_doc_refs_ratchet_regress.py'],
     cache=True, mem='tiny',
     extra=['test_doc_refs_ratchet_regress.py', 'tools/dangling_doc_refs.py',
            'tools/dangling_refs_baseline.py', 'tools/suite.py',
            'checked_run.py'],
     extraglob=['**/*.md', '**/*.py', '**/*.mojo', '**/*.lean'],
     desc='the doc-refs ratchet regress pins pass in the gate, not by hand',
     disabled='bugs/gate-doc-refs-ratchet-regress.md')
# Reads the CHECKABLE half of FORMAL.md, doc/ABI.md and OPUS.md (counts,
# function names, limits, refusal messages, ABI signatures, tool flags) out of
# the documents and compares them with the tree, both directions. Registered
# 2026-10-07: it was in no bucket, so the one file whose job is "does the
# document still say what the code says" was a test nobody ran, and eight of
# its rows had drifted. 0.17 s / 0.08 GB measured, no build and no Lean, which
# is the everyday `check` cost shape. `extra` names the runtime headers and
# `lib/` because two of its groups read them.
test('formal-doc-truth', [PY, 'test_formal_doc_truth.py'], mem='tiny', cache=True,
     extra=['test_formal_doc_truth.py', 'FORMAL.md', 'OPUS.md',
            'doc/ABI.md', 'runtime', 'lib', 'formal/model',
            'formal/lean.py', 'formal/build.py',
            'formal/arm64_proof_gen.py',
            'formal/x86_64_proof_gen.py', 'build_stdlib_dylib.py',
            'reflect.py'],
     desc='every checkable figure in FORMAL.md, doc/ABI.md and OPUS.md '
          'agrees with the tree',
     disabled='bugs/gate-formal-doc-truth.md')
# The two checks that arrived with a merge and ran by nothing (the estate check
# in suite-self-test reported both). The stale-verdict half of doc-refs has a
# negative control -- a deliberately wrong verdict row must be flagged or the
# report can never fail -- and the Comprehension shape test pins the field names
# a dict comprehension's key and value live in, which formal/model.py reads.
test('doc-refs-stale-verdicts', [PY, 'test_dangling_doc_refs.py'], cache=True,
     mem='tiny', extra=['test_dangling_doc_refs.py', 'tools/dangling_doc_refs.py'],
     # The live-tree halves of this file (the hard-index rows and the
     # stale-parked-path guard) read the whole corpus, so the cache key must
     # cover it like `doc-refs`' does -- plus the `.mojo`/`.lean` citers the
     # parked-path guard scans -- or a cached PASS replays over a tree that
     # gained a stale citation neither file named.
     extraglob=['**/*.md', '**/*.py', '**/*.mojo', '**/*.lean'],
     desc='the stale-verdict report flags a wrong row and passes a right one',
     disabled='bugs/gate-doc-refs-stale-verdicts.md')
test('comprehension-parse-shape', [PY, 'test_comprehension_parse_shape.py'],
     cache=True, mem='tiny', extra=['test_comprehension_parse_shape.py', 'fire_compiler.py'],
     desc='Comprehension stores a dict comprehension\'s key in .element, value in .value')
# `nonlocal` on both execution paths. Its own test because the feature spans
# the parser (a new statement node), the interpreter (scope resolution) and
# the closure-capture pass (by-reference capture), and a regression in any one
# of the three is a SILENT wrong answer rather than a build failure — the
# compiled program used to exit 0 with the pre-`nonlocal` value.
test('nonlocal', [PY, 'test_nonlocal.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_nonlocal.py', 'myinterpreter.py',
                             'fire.py', 'fire_main.py', 'driver.py',
                             *RUNTIME_INPUTS],
     desc='nonlocal: interpreter and compiled paths agree with CPython')
# The two COMPILE-AND-RUN suites over generated C. They were unregistered,
# which is why the round-1 `yield from cls.<generator>` regression in
# `test_gimple_generator_runner.py` never ran in the gate at all: a real
# regression was invisible. `test_gimple` (above) is a UNIT suite — it
# inspects emitted text — and neither of these is covered by anything else in
# the registry, so each is its own test with its own input list.
#
# `extra` is the union of what can change their verdicts: the codegen sources
# (they drive codegen in-process), `build_config` (they pick the compiler),
# and — for the generator suite — the coroutine runtime sources it links
# against, which CORO_RUNTIME already enumerates. Both use `driver='cmd'`,
# not `'mem'`: they invoke gcc directly on a snippet-sized translation unit,
# the same `small`-workload shape `test_gimple.py` is, and a cap on a job
# that never loads the whole closure buys nothing (see the MEMCLASS note).
# `gimplerunner` was red on the tree (2026-11-11): 20 cases fail, a mix of wrong output,
# RSS over the 40 MB limit, compile-time refusals, and one CPython-side mismatch. The 20 are listed
# in the (now retired) gimplerunner-21 inventory; the 21st,
# `gimple_nested_class_var_attr_from_str_param`,
# was fixed 2026-11-11 by not minting a visible struct field for a per-execution class attribute
# (bug:CODEGEN_nested_class_var_attr_untyped_field). The count in the marker is checked against the run,
# so a case that starts or stops failing makes this marker disagree and the gate says so.
#
# 2026-11-13: re-measured at 626 passed / 1 failed (627 cases); the one failure
# was `c_accessor_helpers_emitted_once_across_modules`.
# 2026-11-16: re-measured at 628 passed / 0 failed -- that last case passes, so
# the `expect=` marker is REMOVED (an expect= that passes is reported as a
# failure) and the gimplerunner-21 inventory doc is retired with it.
# 2026-12-12: the 2026-12-08 gate-ledger red is closed. The two failing cases
# were `gimple_boxed_mut_nested_def_passed_as_value` (the parser minted a
# phantom parameter from the `raises` clause inside a `def(...)` type
# annotation; see `_skip_raised_exception_types` in fire_compiler.py) and
# `gimple_solver_callee_summaries_iteration_sibling_loops` (a callee that only
# sums an iterated list was summarised as RETAINING it, so the caller never
# freed a fresh list argument, and each destroyed list's zero-slot box was
# allocated instead of shared; see `_name_uses_consumed` in
# ownership_destruct.py and `_box_zero_word` in runtime/fire_runtime.c).
# 790 passed / 0 failed, so this registration's `disabled=` marker is removed
# and the gate-ledger doc that filed the red is retired together.
test('gimplerunner', [PY, 'test_gimple_runner.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_gimple_runner.py', 'build_config.py',
                             'exec_budget.py',      # imported: must be in the key
                             *RUNTIME_INPUTS, 'gimple_codegen.py'],
     desc='compile-and-execute: plain programs, structs, closures, stdlib calls',
     timeout=7200)
test('gimplegenerators', [PY, 'test_gimple_generator_runner.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_gimple_generator_runner.py',
                             'exec_budget.py',      # imported: must be in the key
                             'build_config.py', *RUNTIME_INPUTS]
         + CORO_RUNTIME,
     desc='compile-and-execute: every generator/coroutine shape, both backends',
     disabled='bugs/gate-gimplegenerators.md')

test('runtimere', [PY, 'test_runtime_re.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_runtime_re.py', 'build_config.py', 'exec_budget.py',
                             *RUNTIME_INPUTS,
                             'runtime/test_fire_re_engine.c'],
     desc='run-time re: the engine against CPython, and a compiled program using it')

test('globcompiled', [PY, 'test_glob_compiled.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_glob_compiled.py', 'build_config.py', 'exec_budget.py',
                             *RUNTIME_INPUTS],
     desc="CPython's glob.py + fnmatch.py compiled as siblings and run on a tree, vs CPython")

# [1]'s round was "the silent no-op class", and this is the test that pins it.
# It is in `check` and not in a heavyweight bucket because it needs no Lean and
# no library -- 212 s measured, against `sqliteruntime`'s ~100 s, so it costs
# `check` about what an existing member already costs. The reason it cannot sit
# outside the everyday gate is the class itself: a silent wrong answer cannot be
# caught by an exit code, so a test that only runs in a bucket nobody runs daily
# is not guarding the property it was written for.
#
# `cache=True` with `extra=GIMPLE_SOURCES` is load-bearing rather than
# boilerplate. GIMPLE_SOURCES is gimple_codegen.py plus every mojo/middle/*.py
# and mojo/backend_gimple/*.py, which is exactly this test's surface -- and
# [1]'s three fixes were all in mojo/backend_gimple/emit_{loops,calls,infra}.py.
# Without those in the key a fix to emit_loops.py would serve a recorded PASS for
# a test whose whole subject is emit_loops.py, which is the one failure mode
# `extra` exists to prevent.
# `timeout` is deliberately the runner's default (3600), NOT a measured
# performance ceiling: this is the same layering `runner` got at its 2026-12-09
# gate red (8676ef1bd6), and for the same reason. The job is WAITING-bound —
# 4m36s of user CPU inside 18m42s of wall is 24% of one core; its subprocesses
# are gcc and the compiled binaries — so a tight wall turns machine load into a
# red, and a `TIMEOUT` is a FAILURE in its own class (reported under `FAILED:`
# tagged `[TIMEOUT]`, deliberately not something an `expect=` marker can
# forgive). The job was registered at 900 s, which was UNDER its cost: 26
# cases took **1122 s ALONE** on 2026-10-04, so that was a standing red and the
# wall went to 1500 (1122 + a third). 1500 then flaked exactly the way a
# performance-shaped wall does: on 2026-12-12, a `--no-cache` run on the shared
# box (load average 30-40 on 18 cores, and about a third of one core to this
# job) was killed at 1500 s with nothing reported, while the same 28 cases pass
# **28/28** and cost **656 s** as a registered suite job on the same box, and
# **676 s wall / 435 s user, cold** in a private CAS home (slowest single case
# 67 s, peak 0.4 GB). The file also has 28 cases now, two more than the 1122 s
# measurement, so even the alone-cost is stale. The outer wall is therefore the
# labelled hang detector (3600 s for a ~660 s pass); the per-case
# `TIMEOUT = 300` inside test_silent_noop_iter.py stays the pathology bound
# that stops a wedged build. Making the job cheaper is a separate project, and
# the job's CONTENT was green in every measurement — the clock was the only
# thing failing.
test('silentnoop', [PY, 'test_silent_noop_iter.py'], cache=True, mem='tiny',
     deps=['preflight'],
     # The cases build through `fire.build_executable` in a `python3 -c`
     # subprocess, so `fire.py` itself and the content-addressed codegen cache
     # it uses are part of this job's subject: a change to either must not be
     # hidden by a cached PASS recorded before it.
     extra=GIMPLE_SOURCES + ['test_silent_noop_iter.py', 'build_config.py',
                             'fire.py', 'cas.py',
                             *RUNTIME_INPUTS],
     desc='the silent no-op class: no loop may iterate zero times, read a '
          'container as another kind, or drop reversed/findall order')
# The ORACLE's own suite: myinterpreter vs CPython, on programs written in the
# subset of syntax that is valid Mojo AND valid Python. Its own test because
# every other parity test here compares the two ENGINES with each other, which
# structurally cannot catch a bug they share — and a shared wrong answer is
# exactly what an interpreter bug produces. Two real ones went unnoticed for
# exactly that reason: a `@classmethod`'s `cls` binding the first real
# ARGUMENT, and `@deco` being parsed and then never applied at all (the
# compiled path ignored decorators too, so the diff was clean).
test('interporacle', [PY, 'test_interp_oracle.py'], cache=True, mem='tiny',
     extra=['test_interp_oracle.py', 'fire_compiler.py', 'myinterpreter.py',
            'fire.py', 'fire_main.py'],
     desc='the interpreter oracle itself, diffed against CPython')
# Every `formal/examples/*.mojo` parses. Registered in `check` — not in the
# formal bucket its files feed — because this is a PARSER invariant whose
# failure mode is invisible from where the files are consumed.
#
# `19bc0dd` (merged in as part of ae9877d) made a decorator's parenthesised
# argument list a real parse where it had been skipped token by token. That
# is the right fix — `@deco` and `@deco(x)` had become indistinguishable, and
# every parameterised decorator was inert — but it also imposed Mojo
# call-argument syntax on a decorator whose arguments are not call arguments.
# `@spec(fact_spec; fact_spec 0 = 1; ...)` is a `;`-separated specification,
# so 4 of the 45 examples (`fact`, `fib`, `sum`, `count`) stopped parsing. `make check` stayed green
# throughout: the only consumers of these files are the `formal*` steps, the
# most expensive tests in the repo, and the only visible symptom was a
# coverage number that had quietly gone 41/4/0 -> 26/6/13. A 0.1s,
# toolchain-free, `expect`-free structural check turns the next one into a
# `check` failure. See test_examples_parse.py's docstring.
test('examples-parse', [PY, 'test_examples_parse.py'], cache=True, mem='tiny',
     # The 45 example files are hashed as a DIRECTORY, not as 45 paths.
     # `fire_compiler.py` is redundant here — it is already in
     # cas._COMPILER_SOURCES, so cas.compiler_fingerprint() covers it — and it
     # was standing in for the real subject. `checked_run.py` hashes a
     # directory's whole recursive contents by relative path in sorted order,
     # so the 46th example is covered the day it is added and a rename moves
     # the key. Measured by [5]: this key read 48 repo files and 0 under
     # formal/examples/, so a SyntaxError in any of the 45 could not invalidate
     # it and a recorded PASS replayed. See bug:UNTESTED 3.1.
     extra=['test_examples_parse.py', 'formal/examples'],
     desc='every formal/examples/*.mojo parses; decorator arg shapes distinct')


# ── the test estate, inventoried by [5] in bug:UNTESTED ────────────────
#
# 50 test files were named by no registered spec, and 21 of those exited
# non-zero. Measured per file here rather than read out of a bug doc, because
# the two lists disagree: `test_x86_64_containers.py` appears in [5]'s Tier 1
# ("mostly green") AND its Tier 2, and it is red. Registering is still the
# right move in both directions -- a declared red is a report and an unrun red
# is silence -- and `expect=` is how a red is declared rather than silenced.
# The anti-rot then FAILS any of these that starts passing, which is the
# signal worth having.
# …and every one of them is in a BUCKET now, which is the other half of the
# same sentence. All of this block was registered in one commit and bucketed in
# none, so `--list` printed `[]` in the bucket column for nineteen of them and
# no run in the tree executed them. Eleven were `expect=`-marked, which is the
# worse half: a marker nobody can observe going stale is immortal, and a
# `coro` bucket that ran nothing for two rounds is what that looks like in this
# tree's own history. The buckets plus the `dep=True` field below are the fix;
# the `the buckets:` checks in test_suite.py are the part that stops the next
# one arriving the same way, and their bug docs are deleted with the fix rather
# than left with a Status history (CLAUDE.md, "Bug docs").
#
# The `mem=` on each row below is the ratchet's, from a measured run: every one
# of these is 0.0-0.2 GB, and at 0.2 GB the 1.5x rule that assigns a class puts
# them all at the floor, `tiny`. They were all `small` (8 GB) before, which is
# 40-80x their peak — see the "at the floor" list `make check-list` prints, and
# note that a class is a claim on the machine, so an 8 GB claim from eleven
# 0.2 GB jobs is eighty-four gigabytes of budget spent on nothing.
#
# The ungated cluster (eleven `expect=`-marked tests and three plain ones) is
# the same defect seen from the other side and is bucketed at the bottom of this
# file: `coroutine` for the eleven, `check`/`x86` for the three. Two of the
# markers below state their count (`mutable-async-capture`,
# `transitive-closure-capture`), which the runner now CHECKS against the run.
test('x86-examples', [PY, 'test_x86_64_examples.py'], mem='tiny',
     deps=['preflight'],
     desc='the x86-64 examples build, run and agree with the source')
test('argv-list-pop', [PY, 'test_argv_list_pop.py'], mem='tiny', cache=True,
     extra=['test_argv_list_pop.py', 'gimple_codegen.py'] + GIMPLE_SOURCES,
     desc='sys.argv.pop(i) and dict.pop(k, None) lower to real operations, not a no-op or a NULL in GIMPLE')
test('dec-while-pattern', [PY, 'test_dec_while_pattern.py'], mem='tiny',
     deps=['preflight'],
     desc='the while-decrement recognizer accepts exactly the spellings its '
          'closed-form model and rfl bridge are sound for, and refuses the rest')
test('arm64-encoders', [PY, 'test_arm64_encoders.py'], mem='tiny',
     deps=['preflight'],
     desc='every arm64 encoder: the immediate, the shifted, the REX forms')
test('x86-decode', [PY, 'test_x86_64_decode.py'], mem='tiny',
     deps=['preflight'],
     desc='the x86-64 decoder, byte at a time, against hand-written encodings')
test('ownership-destruct', [PY, 'test_ownership_destruct.py'], mem='tiny',
     deps=['preflight'],
     desc='an owned value is destructed exactly once')
# Registered 2026-09-30 with the new-modular work. Nine parser features landed
# that day (dotted literals, `__match` and its flat case layout, typed lambdas
# with capture/comptime blocks, explicit `def` capture lists, the `imm`
# convention, struct `where` clauses, multi-target `comptime`, function types in
# subscript position, decorated imports) and compile_stdlib went 356/610 ->
# 610/610 on them — with NO fixture for any of them, so a regression in any
# one would have shown up only as a compile_stdlib delta, days later, in a
# 610-file run. It already caught one real bug on the day it was written: the
# multi-target `comptime` consumed its own `=` and then looked for a second,
# silently dropping the binding (codepoint.mojo compiled with `char` and
# `num_bytes` bound to nothing).
test('new-syntax-parse', [PY, 'test_new_syntax_parsing.py'], cache=True, mem='tiny',
     # `fire_compiler.py` is the file under test and is NOT in GIMPLE_SOURCES
     # (that list is the CODEGEN sources); without it in the key, editing the
     # parser replayed a recorded PASS.
     extra=(['test_new_syntax_parsing.py', 'fire_compiler.py']
            + GIMPLE_SOURCES),
     desc="the new-modular syntax parses, and still does NOT parse where it "
          "must not (ellipsis, float literals, attribute access)")
# The pure-parser half of `mojo/middle/coro.py`: `_ParamFlow`'s cycle rule in
# `_mixed_generator_callee` (492d9fffd). An unfed pass-through cycle used to
# answer "fed", so the mixed-generator specialization cloned a caller for a
# generator that never reaches it and recursed until `RecursionError` (seen on
# cpp_core.py once its printers were split). The file landed with the fix and
# was registered NOWHERE until this entry: `test_suite.py`'s estate check named
# it as "not run by any registered spec, not in UNREGISTERED, and in no
# declared family", so the regression ran only when someone typed its name.
#
# `check` is the bucket the bug doc names, and it is the right one: this parses
# source and calls `_mixed_generator_callee` directly, so there is no build and
# no compiled path. The `coroutine` bucket is the compile-and-RUN coro cluster;
# this is the analysis pin that keeps their generator routing honest. Measured
# 0.6 s and 25.9 MB maximum RSS (`/usr/bin/time -l`, two runs agreeing) before
# registration, well under what memcap's own 0.1 GB poll resolves.
test('coro-paramflow-cycle', [PY, 'test_coro_paramflow_cycle.py'], cache=True,
     mem='tiny', deps=['preflight'],
     # Every `mojo/middle/*.py` is in GIMPLE_SOURCES, `mojo/middle/coro.py`
     # among them, and coro.py imports several of its siblings; `fire_compiler`
     # is the parser/AST the fixture is tokenized and parsed with. Without both
     # in the key, editing either replayed a recorded PASS.
     extra=GIMPLE_SOURCES + ['test_coro_paramflow_cycle.py', 'fire_compiler.py'],
     desc='a pass-through cycle nothing feeds is not a generator source, so '
          'the mixed-generator specialization does not recurse on it')
# The x86-64 PARITY differential, registered 2026-10-06 (`work/x86-coverage-endtoend`)
# because it was in NO bucket and in no `UNREGISTERED` list — the shape
# `test_suite.py`'s estate check exists to report: a test file neither
# registered nor excused, counted as covered while no run executes it. That is
# the bug this registration closes (its doc was deleted with the fix).
#
# What it holds that nothing else does: every case is checked on BOTH backends
# against a CPython oracle computed at run time, so a construct one architecture
# lowers and the other refuses — or the two lower differently — is the defect it
# is about, and a one-sided assertion stays green through the whole class. It
# builds and RUNS every image, the x86-64 half under Rosetta.
#
# `tiny` from the measurement (30 s, 0.1 GB peak across the tree under
# `tools/memslot.py --gb 8`, 83 cases x 2 backends), not from the shape: the
# builds are `--formal --no-prove` single-file compiles, and the doc's guess of
# `small`/`module` was not what the instrument said. `printf_float_operand_read_
# from_an_xmm_register` was the one pre-existing red this row carried: it wrote
# doubles' bit patterns as unannotated INTEGERS and passed THOSE to `%g`, which
# the printf kind rule now refuses by name. The row is declared `Float64`
# doubles now, so both backends build and run it and it is an ordinary parity
# row again -- the `expect=` marker and the bug doc that recorded the refusal
# are both gone with the fix (4ceb7603, 2026-10-13; the test-file half of that
# fix was reverted by a later bulk merge and is restored here).
test('formal-x86-parity', [PY, 'test_formal_x86_64_parity.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_x86_64_parity.py', 'formal/x86_64.py',
            'formal/arm64.py', 'formal/x86_64_codegen.py',
            'formal/arm64_codegen.py',
            # The model holds the refusal messages these rows assert on; without
            # it a recorded PASS replays across a wording change in
            # formal/model/builtins.py (the 2026-12-10 NOT_LOWERED_BUILTINS
            # drift). The whole directory rather than the three files the drift
            # named, so a new model module cannot leave the key blind again.
            'formal/model'],
     desc='both backends answer every construct, and the CPython oracle')
test('x86-containers', [PY, 'test_x86_64_containers.py'], mem='tiny',
     deps=['preflight'],
     expect="1 of 60 on x86_64: the `with-statement` case is refused by the "
            "FORMAL backend's read-before-store rule: `with 7 as y: x = y` "
            "binds y, and the refusal says 'y is read at line 4 before "
            "anything in this function stores it'. Pre-existing in the "
            "batch-1 tree (the rule and its call site are byte-identical to "
            "b13a01b2), and NOT this job's construct — the nested-comprehension "
            "cluster this marker originally named is closed and its doc "
            "deleted. c8ae1555 is the commit that made the read-before-store "
            "rule GENERAL and deleted that doc, so this names the commit rather "
            "than the path",
     desc='`with ... as` is refused by the read-before-store rule')
# The `__fp16`-in-parameter-position pin, registered 2026-12-12: the file was
# in NO bucket and no spec until this entry, so the estate check named it as
# run by nothing — the same hole `coro-paramflow-cycle` above describes. It is
# the only regression pin for dbf65dd72's `mojo_fp16_param_t` alias in
# `runtime/fire_runtime.h`: when `mojo_half_to_bits(__fp16 v)` was declared,
# every cold x86_64 `fire_runtime.c` build died in clang ("parameters cannot
# have __fp16 type"), taking the x86 gate jobs with it, and the pin that
# proves the alias spelling still compiles ran only when someone typed the
# file's name.
#
# Measured one run alone under `tools/memslot.py --gb 8` (2026-12-12, arm64,
# python 3.14): 2.1 s, memcap peak 0.1 GB across the tree — `tiny` from the
# measurement, recorded in MEASURED_PEAK_GB. Darwin-only: it skips where
# there is no `-arch x86_64` clang, rather than guessing a triple.
#
# `extra` is the test's real input set — the `.c` it cross-compiles, the
# header its caller snippet includes, the local `.h`/`.inc` files those pull
# in, and `exec_budget.py` for the `COMPILE_TIMEOUT_S` its clang calls run
# under. Without them a recorded PASS would replay across the very `runtime/`
# edit this pin exists to catch.
#
# Buckets below: `x86`, because it is an x86_64 clang cross-compile of the
# runtime every x86_64 link builds; and `check`, because at 2.1 s with no
# Lean and no compiler build it is the everyday-loop shape, and the failure
# it catches arrives disguised as an innocent `runtime/` edit — the loop
# that edit runs in is where it should be named.
test('runtime-fp16-param-x86-64', [PY, 'test_runtime_fp16_param_x86_64.py'],
     cache=True, mem='tiny', deps=['preflight'],
     extra=['test_runtime_fp16_param_x86_64.py', 'exec_budget.py',
            *RUNTIME_INPUTS],
     desc='`fire_runtime.c` still compiles for x86_64 clang, and a plain '
          '`__fp16` local still passes to `mojo_half_to_bits`')
test('mutable-async-capture', [PY, 'test_mutable_async_capture.py'], mem='tiny',
     deps=['preflight'],
     desc='async capture of a mutable binding')
test('transitive-closure-capture', [PY, 'test_transitive_closure_capture.py'],
     mem='tiny', deps=['preflight'],
     desc='closure capture through a transitive import')
test('gimple-async-runner', [PY, 'test_gimple_async_runner.py'], mem='tiny',
     deps=['preflight'],
     desc='compiled-path async/await runner (C++20 escape hatch; the file '
          'pins MOJO_CORO=cpp the way test_taskgroup.py does)')
test('coro-future-await', [PY, 'test_coro_future_await.py'], mem='tiny',
     deps=['preflight'],
     desc='Future/Event awaitable protocol, done-callbacks, and awaited '
          'async struct-method calls (receiver + args)')
test('async-void-return', [PY, 'test_async_void_return.py'], mem='tiny',
     deps=['preflight'],
desc='void-returning async functions and the device_context-shaped '
          'repro, on both coroutine backends')
test('taskgroup', [PY, 'test_taskgroup.py'], mem='tiny',
     deps=['preflight'],
     desc='TaskGroup')
test('async-with-lock-guard', [PY, 'test_async_with_lock_guard.py'], mem='tiny',
     deps=['preflight'],
     desc='`async with` holding a lock guard across a suspension')
test('nested-async-generic', [PY, 'test_nested_async_generic.py'], mem='tiny',
     deps=['preflight'],
     desc='a generic inside a nested async')
test('coro-detached-async', [PY, 'test_coro_detached_async.py'], mem='tiny',
     deps=['preflight'],
     desc='a detached coroutine task')
test('async-runtime-scaffold', [PY, 'test_async_runtime_scaffold.py'], mem='tiny',
     deps=['preflight'],
     desc='toolchain/runtime proof for step A of compiled-path async/await')
# Module-scope `asyncio.run(main())` through the DEFAULT linked pipeline
# (`fire.py build`), which is the shape the coroutine cluster's own tests do
# not build: they drive bespoke C++20 or stack-switch harnesses, so a
# declaration-order defect in the emitted translation unit stayed invisible.
# It is what `test_gimple_async_runner.py` cannot see: that file asserts on
# the generated .c/.cpp it compiles itself, while this one asserts the
# linked binary's stdout against CPython's for the same source.
#
# Registered rather than left to `_DECLARED_BY_RULE`'s `*_regress*` family
# (which is where it sat, excused and unrun) because it is CHEAP and it
# caught a real red: measured 1.3 s and 9 MB when it was two whole programs.
# Before the generator/async opaque-handle typedefs were hoisted ahead of the
# `_<mod>_toplevel` globals struct, `variadic_aexit_awaited_in_main` did not
# build at all (`unknown type name 'MojoGenerator'` at the struct field).
#
# Each case is now built through BOTH pipelines (three cases x two = six
# whole programs): the linked one above, and the INLINE pipeline
# (fire.build_executable) that `fire.py build` falls back to when the link
# driver raises an internal error. The inline pass pins the A3 stack-switch
# runtime gate's widening to the mixed-backend `asyncio.run` bridge names
# (`__mojo_async_run_gen`/`__mojo_gen_retval`): without it the inline TU's
# weak "unavailable in compiled mode" stubs were the only definitions in the
# link, and the program printed them instead of CPython's answer (the shape
# gate 288caa85c6 rode home on, when the link-mode build was broken and every
# build fell back to inline).
test('asyncio-run-module-scope', [PY, 'test_asyncio_run_module_scope_regress.py'],
     mem='tiny', deps=['preflight'],
     desc='`asyncio.run(main())` at module scope builds, links and prints what '
          'CPython prints (the opaque coroutine typedefs must precede the '
          'globals struct), through the linked AND the inline pipeline')

# The same family, one spelling over: a top-level `var g: List[Int] = ...`
# used to declare an uninitialized `_toplevel` LOCAL shadow of the module
# global, so the next top-level statement (`g.append(5)`) dereferenced
# garbage and died during module init (BUG-2026-037 in the game tree). Four
# whole programs (list/dict/no-init locals-plus-globals and a
# function-local guard); measured 1.2 s and ~9 MB warm, same shape and class
# as the asyncio row above.
test('toplevel-var-global-shadow', [PY, 'test_regress_toplevel_var_global_shadow.py'],
     mem='tiny', deps=['preflight'],
     desc='top-level `var` of a module global binds the FIELD, not a local '
          'shadow: container mutation at module scope survives build AND run')

# BUG-2026-035 (game tree): plain integer arithmetic lowered through the
# dynamic boxed-word ops. Two changes, one soundness rule each: constant
# folding (comptime/literal arithmetic folds to one literal, DECLINED when the
# value leaves int64 so the bignum producers keep it), and fixed-width-
# evidenced native `+ - *` (compile-time constants and fixed-width-dtype-
# annotated parameters; everything unproven keeps the overflow-checked
# helper — flow/20's `x = x * 3` loop still boxes). The test pins both the
# emitted shape AND the value, including the unbounded-survival rows.
test('int64-native-arith', [PY, 'test_regress_int64_native_arith.py'],
     mem='tiny', cache=True, deps=['preflight'],
     extra=GIMPLE_SOURCES + ['test_regress_int64_native_arith.py'],
     desc='constant folding + fixed-width-evidenced native integer arithmetic; '
          'unbounded-int sites keep the overflow-checked helpers',
     disabled='bugs/gate-int64-native-arith.md')

test('preflight', [PY, '-c',
                   'import fire_compiler, gimple_codegen; '
                   'assert fire_compiler.Parser; print("parser+codegen OK")'],
     mem='tiny',
     desc='import-level smoke check of the parser and codegen')
# The runner tests itself. `make check` is a one-line recipe that hands the
# whole bucket to tools/suite.py, so a bug in the runner does not fail one
# test — it fails or falsely passes the entire gate. This is synthetic specs
# and synthetic commands: no toolchain, milliseconds, so it can be the first
# thing anyone runs when the runner itself is what changed.
#
# `extraglob` is load-bearing and not decoration, and it is the reason this
# registration is honest rather than merely present. This spec is `cache=True`,
# and it carries the estate check — the check that fails when a test file lands
# with neither a registration nor a reason. Keyed on the runner's own sources,
# ADDING `test_whatever.py` moved no key: the recorded PASS was replayed and
# the check written to catch exactly that never ran. A cached job is a promise
# that its inputs are its subject, and here the subject is a set of files that
# nothing in `extra` could name without a list that rots on the next one.
#
# `**/test_*.py` rather than `test_*.py`, and that `**` is the second half of
# the same bug found by the merge rather than by design: the flat pattern is a
# second copy of the top level, so when `test_llm/test_llm.py` landed the walk
# below found it and the cache key did not — the check that exists to report
# exactly that, not seeing it. `**` matches zero segments too, so one pattern
# still covers the root. `checked_run.expand_globs` drops `DERIVED_DIRS`
# (`build/`, `aside/`, `bside/`, `__pycache__`) because a glob recurses where a
# named directory does not have to, and the A/B copies under `aside/`/`bside/`
# are the same content under a second name; that list is shared with the walk
# in `test_suite.py`, so the two cannot drift about what a test file is.
#
# That is the whole of the bug this doc used to point at
# (that bug's doc, closed and DELETED with the fix) in one mechanism: the check existed, and the cache in
# front of it was a hole exactly the shape of the thing the check looks for.
#
# BOTH patterns, and that is the same reasoning applied a second time. The walk
# behind the check counts `test_*.py` AND `*_test.py` (one predicate,
# `test_suite.py`'s `is_test_file_name`, and four files were outside the
# inventory entirely before it: two registered `formal/*_test.py` suites the
# walk never saw, and `formal/x86_64_model_test.py`, the only check on
# `lib/X86.lean` that EXECUTES a machine model instead of typechecking it, run
# by nothing). A key that named one spelling would replay a recorded PASS over
# a change to a file in the other. `test_suite.py`'s
# `test_the_estate_check_is_in_a_gate_and_can_see_its_subject` asserts both
# patterns are present and that the glob and the walk agree, so the two cannot
# drift back apart.
test('suite-self-test', [PY, 'test_suite.py'], cache=True, mem='tiny',
     extra=['test_suite.py', 'tools/suite.py', 'tools/procrun.py',
            'tools/memslot.py', 'tools/memcap.py', 'checked_run.py',
            'test_memslot.py', 'tools/dangling_doc_refs.py',
            # The budget census reads this helper's call sites (it is in
            # `SHARED_BUDGET_HELPERS`), so it is an input to this job.
            'tools/pydiff.py'],
     extraglob=['**/test_*.py', '**/*_test.py'],
     desc='the runner: drivers, deps, exclusivity, fanout, tally, log split',
     disabled='bugs/gate-suite-self-test.md')

# The ledger every job above reserves out of, tested on its own. In `smoke`
# rather than nowhere, which is where it was for a commit: `test_memslot.py`
# arrived untracked, was committed, and still had no spec and no bucket, so
# the estate check that exists to catch exactly that reported it — correctly.
# And it earns one. A bug in the ledger is not a failing test, it is a HUNG
# GATE: two reservations for one process tree deadlock (measured, see
# `covering` in tools/memslot.py), and every job in every bucket goes through
# it. Cheap — its own private ledger, a 10 GB budget of made-up gigabytes, and
# nothing compiled.
test('memslot', [PY, 'test_memslot.py'], cache=True, mem='tiny',
     extra=['test_memslot.py', 'tools/memslot.py', 'tools/memcap.py'],
     desc='the machine-wide memory ledger: FIFO, budgets, crash, tree coverage')
test('coro', [PY, 'test_coro_runtime.py'], cache=True, mem='tiny',
     extra=['test_coro_runtime.py'] + CORO_RUNTIME,
     desc='A3 stack-switch coroutine runtime, every backend at -O0 and -O2')
test('coro-nested-capture', [PY, 'test_coro_nested_async_capture.py'], cache=True, mem='tiny',
     extra=['test_coro_nested_async_capture.py', 'gimple_codegen.py',
            'runtime/fire_async_runtime.cpp', 'runtime/fire_async_runtime.h'] + CORO_RUNTIME,
     desc='nested async-def mutable closure capture under MOJO_CORO=stackswitch '
          '(was 0/9, unregistered, naming the pre-rename mojo_*.c runtime files)')
# Two pure-Python pins the estate check reported as run by nothing (bug:
# SUITE_estate_two_test_files_unregistered). Neither compiles anything.
# This is the fanout's REGISTERED pin, so it carries what the gate must notice:
# the parent doc and the fanout's `disabled=` marker were removed 2026-12-31
# after the compiled fire.py/myinterpreter.py dumps were fixed (not by a
# disabled producer any more — 54a69ed1c lifted that marker), and the per-item
# docs filed by the c0182fd365 cascade stay deleted. It also runs `fire.py --dump fire_main.py`
# (the job measured 1.7 s at 0.2 GB end to end, 0.7 s on a cache replay) so a
# per-file dump regression is a red in `check` rather than another per-item
# gate doc; `**/*.py` is that dump's input closure (the reference path imports
# the compiler modules by name, and naming them by hand is the drift
# `checked_run.py` documents) and the doc glob makes re-filing a per-item doc
# a cache MISS instead of a replayed PASS over it.
test('bootstrap-stage2-dumps-t-print', [PY, 'test_bootstrap_stage2_dumps_t_print.py'],
     cache=True, mem='tiny',
     extra=['test_bootstrap_stage2_dumps_t_print.py', 'tools/suite.py'],
     extraglob=['**/*.py', 'bugs/gate-bootstrap-stage2-dumps*.md'],
     desc='bootstrap-stage2-dumps: per-item docs gone, fire_main.py dumps '
          'through the reference path')
# The GIR stage-4 type-lattice predicates over mojo/middle/types.py; the GIR W1
# tail (landed 2026-11-22) checks its rewrites against this file.
test('type-lattice-predicates', [PY, 'test_type_lattice_predicates.py'], cache=True,
     mem='tiny',
     extra=['test_type_lattice_predicates.py', 'mojo/middle/types.py',
            'tools/type_string_codemod.py'],
     desc='GIR stage-4 type-lattice predicates over mojo/middle/types.py (pure Python)')
# The GIR builder's own pins: statement-shape rendering, the terminal flag, the
# #line rule, and one COMPILED function's whole lowered body. Registered
# 2026-12-10 after its compiled-body pin was found stale -- it was in NO
# bucket, so 74a87cd62 (2026-12-06, bare `Int` leaving the fixed-width
# evidence set) moved that body from a native `total + i` to the
# `mojo_add_words`/`mojo_box_word` helper shape and nothing ran the file to
# say so. Same gap the `gimplerunner` registration above describes.
test('gir-builder', [PY, 'test_gir_builder.py'], cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_gir_builder.py'],
     desc='GIR builder statement shapes, the #line rule and one compiled body')

# ── The self-hosted BINARY's own compiled codegen ───────────────────────────
# Everything here runs a mojoc process, so everything is capped, and
# everything that writes a .ci into the repo root is exclusive: two of them
# racing on the same fire.ci would diff two half-written files.
#
# `mojoc` and `stage2/mojo` are also the two steps whose artifact is a binary,
# and the only two that are cached by content — see ArtifactCache for why they
# are safe to cache and the stage trees are not.
#
# `bootstrap-verify` and `bootstrap-validate` (below) are the jobs that compare
# what the stages PRODUCED, which is what makes them the only ones that can see
# a compiled-codegen divergence: `reject=` on the fanouts is a regex over a
# child's output and a child that writes a wrong artifact prints nothing.
# Since 2026-10-25 they pass (184 files identical across the three stage trees)
# and carry no marker.
# `ab-native`/`native-dumpfull` no longer segfault (verified 2026-09-27,
# BLOW.md §0) but are STILL red for a different, real reason: their corpora
# legitimately trigger this compiler's self-hosting bootstrap pre-pass
# (a genuine, do_imports=True sibling-import compile whose sources live in a
# per-run scratch directory under the worktree — see test_ab_native.py's
# module docstring; they used to be placed in the repo root on purpose, which
# is what raced the fan-out enumeration and is no longer the case), and that
# pre-pass itself is extremely expensive per call
# (~15-30 GB, ~15-25s — see BLOW.md §0's "NOT closed" addendum for the
# measured repro and hot-stack profile: mojo_cstr_region_eq/
# mojo_set_add_int/_set_grow dominating, the same signature as the original
# bug this doc fixed, just now correctly SCOPED to only the cases that
# should trigger it at all). Update this reason (not just delete it) once
# that per-call cost is actually brought down — see BLOW.md for the
# specific next-step suggestions (cross-call caching across the three
# `_selfhost_*` seed passes within one process; degenerate-hashing check on
# the tokenizer's `MojoSet` usage).
#
# `native-dumpfull` was marked with this same reason until its bootstrap chain
# went green (2026-10-25); its registration below says why it is not marked
# any more. This constant is
# also the whole of §4's subject matter: CODEGEN_ab_native_fails tables
# every `expect=` job in the registry with its measured peak, its class and its
# reservation, and a recommendation each.
# `small` (8 GB), not `stage` (96): `fire.py build fire.py` is the
# whole-closure self-compile AND the `gcc -O2 -fgimple` over the resulting
# 40 MB translation unit, and it used to be given the class documented on the
# 55.8 GB self-compile, reserving the whole 96 GB machine budget. Measured
# peak 3.7 GB when written, 4.9 GB in the 2026-10-07 gate (MEASURED_PEAK_GB), so
# the ratchet assigns 4.9 x 1.5 = 7.35 GB
# and the smallest class covering it is `small`. The Makefile's recipe for this
# target names the same class, which is not tidiness: a recipe asking for MORE
# than the job reserved takes a second reservation inside a tree the first one
# is already accounted for, and that deadlocks rather than failing
# (tools/memslot.py's `covering`). test_suite.py checks the two cannot drift.
#
# `excl` for the artifact, not for the memory: `./mojoc` and `fire.ci` are
# written in the repo root and another job in this run links against them, so
# nothing else may start while this runs. The reservation is the class, like
# every other job's — see `reserved_gb`.
#
# Re-enabled 2027-01-01, the gate doc deleted with this registration change.
# The job went red in the full gate at 28731ef79e (FAIL, exit 2 after 2160s;
# bracket: last good 4d27a991d5, first bad 319081ae0e) when the whole-closure
# self-host build began hanging in a walk-memo parent-chain blowup in
# Writable default synthesis -- over-broad invalidation that dropped every
# ancestor's walk memo, the module stmt list included, and compounded into
# catastrophic re-walks. Fixed at the root by 294276ea3 and pinned by
# test_gate_mojoc_repro.py, which passes on master. The full job run
# (`python3 tools/suite.py mojoc`) is the gate's to make: mem=`module`,
# excl, the whole compiler closure. A completed run before the regression
# measured 9.5 GB across the tree in 550 s (MEASURED_PEAK_GB below), so the
# class and the default 3600 s timeout both cover a green build with room.
# If this job is red again, the red is the work: file the new failure mode
# as its own bug doc with a cheap reproducer; the marker/doc switch that
# takes a job off is for a red that is KNOWN and TOO EXPENSIVE to run, not
# for a red nobody has diagnosed.
test('mojoc', ['mojoc'], driver='make', mem='module', excl=True,
     memwhy='measured 4.9 GB (2026-10-07 gate) but RESOURCE-CAPPED at the 8 GB '
            '`small` ceiling on 2026-11-22 (peak 8.0 GB, 729s): the whole-closure '
            'self-compile has grown past the class the old measurement chose. '
            '`module` (24) is the next rung up; over the 4 GB line and therefore a '
            'debt, not a fact -- see ' + MEM_DEBT_DOC,
     artifact='mojoc', inputs=[MOJO_MAIN] + PY_FILES + RUNTIME_INPUTS,
     desc='build the one managed native compiler (-O2 -g0)')
# The A/B native corpus (`test_ab_native.py`) is ENABLED: registered with no
# `disabled=` and no `expect=`, in the `native` and `gate` buckets, and run in
# every gate that reaches it. Its marker went on 2026-11-13, when the campaign's
# bug doc (`CODEGEN_ab_native_fails`) was deleted with the work; a marker with no
# live subject is a red line in every gate.
#
# `program` (55 GB), UP from `module` (24) -- the one job the ratchet moves up,
# and the measurement is why: registered at `small` (8 GB) it was killed by its
# own ceiling on 2026-09-29 at a peak of 9.4 GB (a RESOURCE verdict, which is
# not a verdict on anything), and at `module` (24) the 2026-09-30 measurement is
# 20.5 GB -- 85% of the ceiling, one more corpus file from a guaranteed kill. The
# ratchet asks for 1.5x, which is 30.75 GB, and the smallest class covering that
# is `program`. The 20.5 GB is MEASURED_PEAK_GB; it is not refreshed here.
#
# `excl`: the job's scratch output and the shared artifacts it links against
# (`./mojoc`, `fire.ci`) are not safe to share with another job in the run, so
# nothing else starts while it runs. The reservation is the class, like every
# other job's (see `reserved_gb`).
#
# The bug doc is no longer the switch for this job: it is enabled, and the
# test is what a regression in the native path would turn red on.
test('ab-native', [PY, 'test_ab_native.py'], driver='mem', mem='program',
     memwhy='measured 20.5 GB when it last ran: the self-hosting bootstrap '
            'pre-pass this corpus legitimately triggers (see '
            'CODEGEN_ab_native_fails), and 1.5x is 30.75 GB, so '
            '`module` (24) was 85% of what it uses. Reserved in full on every '
            'run that includes it. Over the 4 GB line '
            'because the workload is -- see ' + MEM_DEBT_DOC,
     deps=['mojoc'], excl=True, cache=True, extra=['test_ab_native.py'],
     desc='python vs native codegen, byte-for-byte, over the A/B corpus')
# NOT switched, deliberately, and the reason is per job rather than per
# principle: `bootstrap-stage2-dumps` carries the same blowup in its `expect=`
# reason and is the owner's call, because it is also the job whose run produces
# the measurements the blowup work is steered by — a marker that cannot be
# observed going green is weak, and this is the case for not weakening it.
# §4 of CODEGEN_ab_native_fails tables it with its peak, class and
# reservation and a recommendation, so the choice is a line rather than an
# investigation.
# `native-dumpfull` needs `mojoc` built first: it runs `./mojoc --dump-full`
# and writes `fire.ci` into the repo root, the same shared-artifact pattern
# that makes `ab-native` `excl`. Without `deps` it raced `mojoc` at t=0 and
# died with "mojoc not built" — hidden until now only because `expect=` used
# to forgive that failure.
test('native-dumpfull', [PY, 'test_native_dumpfull.py'], driver='mem',
     mem='module', deps=['mojoc'], excl=True,
     memwhy='measured 10.4 GB (2026-10-25, the full gate): the self-hosting '
            'bootstrap pre-pass this corpus legitimately triggers, still over '
            'the 4 GB line - see ' + MEM_DEBT_DOC + '. The job PASSES now '
            '(its `expect=` came off the day the bootstrap chain went green).',
     desc="the native --dump-full ARTIFACT, diffed against the reference")
# Peak-memory budgets for the self-hosted binary, as numbers (see the module
# docstring of test_selfhost_memory.py). `selfhost-memory` is the fixed cost of
# one invocation (17.6 GB before the 2026-09-30 leak hunt, 0.4 GB after);
# `selfhost-memory-fire` is the compiler compiling itself (37 GB, SIGSEGV ->
# 12 GB) and is excl because it reserves a program-sized slice of the ledger.
test('selfhost-memory', [PY, 'test_selfhost_memory.py', 'snippet'], driver='mem',
     mem='small', deps=['mojoc'], extra=['test_selfhost_memory.py'],
     desc='peak RSS of one self-hosted --dump-full (fixed cost), under budget')
test('selfhost-memory-fire', [PY, 'test_selfhost_memory.py', 'fire'], driver='mem',
     mem='module', deps=['mojoc'], excl=True, extra=['test_selfhost_memory.py'],
     memwhy='measured 12.2 GB when it last ran (doc/MEMORY.html section 11: '
            'the type-scan scratch pool and the shared one-character strings '
            'took the self-hosted compiler compiling fire.py from 34-47 GB to '
            '12.2 GB), so `module` (24) is the smallest class that covers it and '
            '1.5x is 36 GB. Over the 4 GB line and therefore a debt rather than '
            'a fact — see doc/POLICY_memory_over_4gb.md. It is `excl` '
            'because at this size it is alone on the machine by arithmetic, not '
            'by choice. The 2026-10-07 gate measured 0.5 GB, but only because '
            '`mojoc --dump-full` died early (TypeError, no .ci) and this test '
            'asserts the peak, not the exit code; 12.2 stays the last real '
            'measurement.',
     desc='peak RSS of the self-hosted compiler compiling fire.py, under budget')

# ── stdlib ───────────────────────────────────────────────────────────────────
test('stdlib-tests', [PY, 'test_stdlib.py'], mem='program',
     memwhy='measured 52.2 GB over 2163 s — the 321-file stdlib corpus, '
            'interpreter and JIT — against a `small` (8 GB) class it carried, '
            'which RESOURCE-capped it in 9 s. This is the one job in this batch '
            'whose class goes UP: it was a guess, and the guess was low. It is '
            'also the one whose peak is UNSTABLE — the same 321 items measured '
            '34.9 GB and 52.2 GB on two runs — so `program` (55 GB) covers the '
            'worst at 1.05x rather than the 1.5x the ratchet asks for. '
            '`class_for_peak(52.2)` is `stage` (96 GB), which would reserve the '
            'entire machine-wide ledger for one job and make it unadmittable on '
            'any budget under 96 GB; that is a worse failure than a thin margin '
            'and it is why this is a CLASS_ABOVE_PEAK entry. Over the 4 GB '
            'line and therefore a debt, not a fact; the spread is '
            'PERF_stdlib_tests_peaks_35_to_52gb_on_the_same_run. See ' +
            MEM_DEBT_DOC,
     desc='every stdlib test/benchmark through interpreter and JIT')
# Fresh by design: reusing the built dylib would make "did this module fall
# back to source" unanswerable, and that skip count is the signal CLAUDE.md's
# gate step 2 asks for. The output path is now PER-ARCH --
# build/libmojostdlib.<arch>.dylib, not build/libmojostdlib.dylib -- because the
# architecture is part of the link key, so one file cannot hold both. Exclusive
# because it deletes and rewrites a shared artifact that other tests link
# against — an artifact, not a memory claim, so the reservation is the class
# like any other job's.
#
# `mem='tiny'` (4 GB), down from `program` (55): measured peak 0.2 GB, so the
# ratchet assigns 0.3 GB and the floor covers it. CAVEAT, and it is the reason
# the number is worth re-measuring rather than trusting: 0.2 GB is the peak of
# a python process, and a dylib build whose modules all "fell back to source"
# is cheap by construction — the same skip count CLAUDE.md's gate step 2 tells
# you not to let grow. If the next gate shows this step at a much higher peak,
# the measurement changed and the class follows it (test_suite.py fails the
# moment a recorded peak stops fitting its class).
test('stdlib-dylib', [PY, 'tools/stdlib_dylib_ratchet.py'],
     mem='tiny', excl=True, timeout=3600,
     desc='from-scratch stdlib dylib; reports modules that fell back to source',
     disabled='bugs/gate-stdlib-dylib.md')
test('runtimedylib', [PY, 'test_runtime_dylib.py'],
     deps=['preflight'], mem='tiny',
     desc='the runtime dylib: export table, per-arch link, cross-arch checks',
     disabled='bugs/hard/gate-runtimedylib.md')

# test_sqlite3_runtime.py was deliberately left unregistered because an
# earlier version of it hung the gate: `fire.py build` on
# `test_sqlite3*.mojo` never linked the optional runtime units at all, so the
# built binary died at link time in a way this suite's own capture never
# noticed hanging. Re-verified 2026-09-28, after [1]/[2]/[3]/[4]/[5]'s
# optional-runtime-unit linking landed (21a82d6 and ancestors): the file now
# runs to completion three times in a row, ~100-105s each, exit 0, 64/64
# checks passing, both the `link` and `fallback` pipelines, all five
# test_sqlite3*.mojo sources. No infinite loop reproduces on this tree
# anymore -- it was the missing link, not the test.
# 2026-11-15, memcap now measures FOOTPRINT: run ALONE this passes 66/66 in
# ~240 s at a 2.4 GB peak, so `tiny` (4) is the class the ratchet assigns. In
# the 17-job `check` run its footprint inflated to the 4.0 GB ceiling and it was
# killed (a RESOURCE verdict, reported apart from FAIL), and a later 3-job run
# timed out at 600 s. Both of those were the whole-closure compile recorded on
# the registration below; with it gone the job is back to `tiny` and a
# measured 368 s.
test('sqliteruntime', [PY, 'test_sqlite3_runtime.py'],
     # `tiny` (4 GB) is the floor class, and it is now the MEASURED one. The
     # job used to peak at 5.58 GB (and was RESOURCE-killed at 4.2 GB) because
     # one of its cases, `test_probe_ignores_the_runtime_signature_table` (then
     # named `test_probe_ignores_mentions`), compiled the compiler's
     # WHOLE import closure (`from build_config import find_gcc` with
     # do_imports=True): re-measured 2026-11-21 on this tree, that single
     # compile emits 147 MB of C, takes 681 s cold and peaks at 8.06 GB. That
     # case now compiles the compiler's runtime signature table
     # (`mojo/middle/rt_sigs.py`, do_imports=False — 0.5 s, ~1 MB, the module
     # that actually carries the optional units' names as literal data), so
     # the job's own measurement is 368 s / 0.7 GB tree on the first (cold CAS)
     # run and 119 s / 0.4 GB on a warm one — memcap's tree peak and
     # `/usr/bin/time -l`'s 414 MB max RSS for the driver, 2026-11-21. A QUICK
     # suite job must not contain a whole-closure compile: that is a self-host
     # step's cost, and it is what timed this job out at 600 s in the gate at
     # ce55ca85bf.
     mem='tiny',
     # 119-368 s measured is 12 real build/link/RUN steps (5 programs x 2
     # pipelines plus two link-line probes), and the suite runs it beside
     # ~17 other jobs, so the margin is for the machine, not for the job:
     # this was the entry that stretched past a cap on load alone before
     # (CONTROL.html round 2: 724 s wall for 122 s CPU). Nothing here compiles
     # the compiler's closure any more, so a genuine hang still costs one
     # cap, not a day.
     deps=['preflight'], timeout=1200,
     desc='optional-unit link mechanism: derivation, probe, and every '
          'GIMPLE test_sqlite3*.mojo fixture built+linked+RUN on both pipelines')

# `mem='tiny'` (4 GB), down from `program` (55), and the aggregate is what the
# ceiling is still for: the per-file gcc here is small (a snippet-sized
# translation unit, `-fsyntax-only`), so what a ceiling on this job bounds is
# the AGGREGATE of `-j18` of them plus the driving process — the same reasoning
# as the A/B sweep below. A fan-out is bounded by its total, and its
# per-process bound is each child's own. Measured peak 1.5 GB (all 18 at once,
# on a 96 GB budget), so the ratchet assigns 2.25 GB and the floor covers it.
test('stdlib-syntax', [PY, 'compile_stdlib.py'], j=True, mem='small',
     memwhy='measured 4.4 GB (2026-12-13, MEMLIMIT_GB=8 pass; was 2.6 GB) -- over the 4 GB standard, see doc/POLICY_memory_over_4gb.md',
     timeout=7200,
     desc='gcc -fsyntax-only on the generated GIMPLE, whole stdlib tree',
     disabled='bugs/gate-stdlib-syntax.md')

# ── bootstrap: an ordered graph, not one recipe ─────────────────────────────
# Every step below runs a compiler, or the compiler over a whole closure, so
# every step names a memclass — and every one of them is now `tiny` except the
# artifacts, because the measurements say so (MEASURED_PEAK_GB: the whole
# python closure dump 1.4 GB, each per-file dump 0.1-0.5 GB, the gcc -O0 over the
# resulting 40 MB translation unit 1.9 GB). These are the classes the 2026-09-25
# footprint probe put at 24/55/96, and the ledger turned those numbers into a
# queue: a `stage` item reserved the whole 96 GB machine budget, and the three
# fanouts of 45 items each ran four wide.
test('bootstrap-clean', ['rm', '-rf', 'stage1', 'stage2', 'stage3'],
     desc='wipe the stage trees (see the Makefile note on stale artifacts)')

# `tiny` (4), from `bootstrap-stage1-transitive`'s measured 1.4 GB (a per-file
# dump cannot cost more than the whole-closure dump of the same sources, which
# is where the number comes from — MEASURED_PEAK_GB's 'derived' rows are exactly
# this kind of transfer, and they are labelled so a reader can see which rows
# are which). 45 items at 4 GB is 180 GB of ALLOWANCE on a 96 GB budget, and
# the ledger is what makes that safe rather than the other way round: it admits
# 24 at a time, and each measured at 0.5 GB.
fanout('bootstrap-stage1-dumps',
       [PY, '../fire.py', '--dump', '../{file}'],
       items=BOOTSTRAP_INPUTS, cwd='stage1',
       env={'PYTHONPATH': '..'}, mem='tiny',
       deps=['bootstrap-clean'], reject='mojo_unsupported_iter',
       items_are_files=True,
       desc='stage1: python dumps every .mojo and core .py source')
# Must stay AFTER the per-file dumps above: that loop writes fire.ci into
# stage1/ from fire.py as a single module, and this transitive-closure dump
# has to be the last writer of that name or stage2 links a skeleton.
#
# `tiny` (4), down from `program` (55). This is the step the "55.8 GB
# whole-closure self-compile" number was written about, and it is the direct
# measurement of that claim: 1.2 GB in the 2026-09-30 gate, 1.1 GB in the
# 2026-09-29 one, both through this same wrapper. What the older 55.8/96
# numbers were measuring (a macOS *footprint* probe, on a tree state weeks
# older) is not what memcap enforces: a ceiling is applied to summed RSS of
# the process tree, and that is 1.1-1.2 GB.
#
# `reject=CLOSURE_INCOMPLETE`: `_compile_imported_module` deliberately
# survives a sibling module that raises — it prints `# ERROR: compiling
# imported module ...`, rolls the module back and keeps going, which is the
# right fallback for a user program and exactly wrong here. A closure missing
# a module still links (every call into it becomes a weak "unavailable in
# compiled mode" stub), so this step used to PASS while `stage2/mojo` lacked
# all of `emit_stmts.py` — the binary then lowered no statement at all and
# every later bootstrap failure was downstream of a dropped module, not of the
# code being debugged. The stage2/stage3 closure dumps reject the stub's own
# diagnostic too: the binary calling a stub while compiling itself is the
# same hole seen from the other side.
CLOSURE_INCOMPLETE = r'# ERROR: compiling imported module|unavailable in compiled mode'
# The per-file dumps of the COMPILED binary reject the same stub diagnostic:
# the binary calling a weak stub while compiling a file means a call into a
# sibling module of its own closure was never resolved (a module-qualified
# call across an import cycle is the usual cause), and the file it was
# compiling came out wrong with exit 0.
SELFHOST_DUMP_REJECT = r'mojo_unsupported_iter|unavailable in compiled mode'
test('bootstrap-stage1-transitive',
     [PY, '../fire.py', '--dump-full', '../' + MOJO_MAIN],
     driver='mem', mem='program', cwd='stage1', env={'PYTHONPATH': '..'},
     deps=['bootstrap-stage1-dumps'], reject=CLOSURE_INCOMPLETE,
     memwhy='2026-12-14 re-enable run (gb30, PASS 1220 s): measured 16.2 GB peak; '
            '1.5x = 24.3 GB exceeds `module` (24), so `program` (55). Supersedes '
            'the 2026-11-29 8.6 GB/`module` measurement (RESOURCE at the `small` '
            '(8) ceiling). See '
            + MEM_DEBT_DOC,
     desc='stage1: the one transitive-closure fire.ci that stage2 compiles',
     disabled='bugs/gate-bootstrap-stage1-transitive.md')

# The gcc -O0 -fgimple compile of the 40 MB closure into a real binary. Its
# artifact is cached by the content of stage1/fire.ci plus the runtime sources
# and the exact argv (BOOTSTRAP_OPT, the gcc, the link flags all fold in
# through the argv), which is a textbook content-addressed build: a miss costs
# a few minutes, and a wrong hit could not survive its own output being
# compared by `verify` a few steps later.
#
# `mem='small'` (8), measured peak 4.0 GB on 2026-11-14; the ratchet assigns the
# smallest class covering 1.5x (mid = 6 GB is ≥ 4.0×1.5 = 6.0 GB, so the rule `mid`
# is the official ratchet answer), but both `mid` and `small` are in the debt-line
# territory since 6 > 4.0 and the job is over the line by the suite's MEM_DEBT_GB
# rule — see MEASURED_PEAK_GB and MEM_DEBT_DOC — so the class registered is the
# one that actually completes the gcc compile under memslot. The Makefile's own
# `stage2/mojo` rule names the same class, so a hand-run `make stage2/mojo` and
# this step cannot disagree — and they must not, because a recipe asking for more
# than the job reserved takes a second reservation inside a tree the first already
# accounts for, which deadlocks instead of failing. The old `tiny` (4) measured
# 1.9 GB when this job passed; the tree has grown since.
test('bootstrap-stage2-cc', ['stage2/mojo'], driver='make', mem='small',
     deps=['bootstrap-stage1-transitive'],
     artifact='stage2/mojo', inputs=['stage1/fire.ci', 'stage1/fire_gen.cpp',
                                     'runtime/fire_async_runtime.cpp',
                                     *RUNTIME_INPUTS],
     memwhy='measured 4.1 GB (2026-11-14 bootstrap run, MEMLIMIT_GB=96, gcc '
            'completed): gcc -O0 over the 40 MB translation unit peaks at 4.1 GB; '
            '1.5x = 6.15 GB so `small` (8) is the ratchet class — `mid` (6) covers '
            'only 1.46x and the run was RESOURCE-capped at it. Over the 4 GB debt '
            'line — see ' + MEM_DEBT_DOC,
     desc='gcc -fgimple + link: stage1/fire.ci -> stage2/mojo')

# `tiny` (4), down from `module` (24): 0.5 GB measured PER ITEM, the only
# fanout item peak in the table, so the ratchet assigns 0.75 GB. `module` was
# never close to this workload — it was ~48x it — and what made the number
# matter was never the ceiling, it was the reservation the class stands for.
#
# `expect=` WAS HERE until 2026-10-03, was deliberately NOT here from then
# until 2026-10-04, and is here again. The middle paragraph of that history is
# kept because the reasoning was correct FOR THE SHAPE THAT EXISTED: this
# fanout passed, and could not be made to fail by the defect it was marked
# for, because `reject` is a regex over a child's OUTPUT (`run_job`) and a
# child that opens a `.ci` and writes nothing into it prints nothing — the
# measured shape was a correct `.pyi`, a 0-byte `.ci`, no `.tok`/`.ast`,
# exit 0. Nothing about the fanout changed; the COMPILER did. The fixes to the
# tokenizer and the parser made `.tok`/`.ast` byte-identical and moved the
# failure into the compiled codegen, where it is loud.
#
fanout('bootstrap-stage2-dumps',
       ['./mojo', '--dump', '../{file}'],
       items=BOOTSTRAP_INPUTS, cwd='stage2',
       env={'MOJO_HOME': '..', 'PYTHONPATH': '..'}, mem='tiny',
       memwhy='measured 0.7 GB per item (the largest dump, fire_compiler.py); tiny (4 GB) is 5.7x it. '
              'The 4.1 GB reading this row used to cite was the whole-closure blowup, which this fanout '
              'does not run — see CODEGEN_bootstrap_resource_blowup for that one',
       deps=['bootstrap-stage2-cc'], reject=SELFHOST_DUMP_REJECT,
       items_are_files=True,
       desc='stage2: the compiled binary dumps every source')
# Same ordering constraint as stage1's: the per-file loop writes fire.ci into
# stage2/ from a single-module dump, so the closure dump has to go last or
# `verify` compares a full closure against a skeleton.
test('bootstrap-stage2-transitive',
     ['./mojo', '--dump-full', '../' + MOJO_MAIN],
     driver='mem', mem='program', memwhy='doc/POLICY_memory_over_4gb.md', cwd='stage2',
     env={'MOJO_HOME': '..', 'PYTHONPATH': '..'},
     deps=['bootstrap-stage2-dumps'], reject=CLOSURE_INCOMPLETE,
     desc='stage2: the compiled binary compiles itself, transitively')

fanout('bootstrap-stage3-dumps',
       ['../stage2/mojo', '--dump', '../{file}'],
       items=BOOTSTRAP_INPUTS, cwd='stage3',
       env={'MOJO_HOME': '..', 'PYTHONPATH': '..'}, mem='tiny',
       deps=['bootstrap-stage2-transitive'], reject=SELFHOST_DUMP_REJECT,
       items_are_files=True,
       desc='stage3: same binary, fresh dir (idempotency)')
test('bootstrap-stage3-transitive',
     ['../stage2/mojo', '--dump-full', '../' + MOJO_MAIN],
     driver='mem', mem='program', memwhy='doc/POLICY_memory_over_4gb.md', cwd='stage3',
     env={'MOJO_HOME': '..', 'PYTHONPATH': '..'},
     deps=['bootstrap-stage3-dumps'], reject=CLOSURE_INCOMPLETE,
     desc='stage3: same binary again (idempotency of the closure)')

test('bootstrap-verify', [PY, 'tools/bootstrap_verify.py'],
     deps=['bootstrap-stage3-transitive'],
     desc='stage1 == stage2 == stage3 for every generated file')
test('bootstrap-validate', [PY, 'bootstrap-validate.mojo'],
     deps=['bootstrap-stage3-transitive'],
     desc='bootstrap-validate.mojo over the three stage trees')

# ── formal ───────────────────────────────────────────────────────────────────
# ── the Lean library, built ONCE and made a dependency ──────────────────────
# lib/ProofLib.olean is 27MB and takes ~80s to produce, and EVERY
# proof-checking path reaches `formal.lean.ensure_library`, which is a
# check-then-act on a shared filesystem. Run 16 of those concurrently — which
# is exactly what the proofs bucket does at -j18, since eight registered
# tests between them drive test_formal.py, test_formal_sweep.py and the four
# test_x86_64_* sub-suites — and on a cold content-addressed store every one
# of them misses the stamp, misses the cas, and starts its own `lean -o` on
# the SAME output path. Measured here before the fix: 3 concurrent callers,
# 3 simultaneous builds, peak 3 `lean` processes, all done at ~81s. Sixteen
# is sixteen. It is also a correctness hazard, not just a waste: concurrent
# unsynchronised writes to one .olean can interleave into a truncated file
# that every later typecheck then reads.
#
# Two fixes, and the second is this one. `formal/lean.py` now builds under an
# exclusive flock with the currency check repeated inside it, and writes via
# a private temp + os.replace, so concurrent callers cannot duplicate or
# corrupt a build (that is what makes the mechanism safe for ANY number of
# callers, including two humans and a fanout inside one test). This test is
# the other half: the lock still makes the 15 latecomers QUEUE, so the
# library is built as its own step, once, alone, before the proof fan-out is
# released — and the other 15 then find the stamp valid and return in
# ~0.1s without contending at all.
#
# Not `cache=True` on purpose: the .olean is already content-addressed twice
# over (the cas publish inside ensure_library, and the .srcsha256 stamp that
# makes a repeat run a stat rather than a hash), so a suite-level artifact
# cache would be a third cache in front of two that already work — and
# would go stale in a new way when the cas is shared between checkouts.
# `mem='module'`, and it is the one job the ratchet could not move: there is no
# measurement for it (it is UNMEASURED, and the peak table in the run log is
# what would replace this sentence). Every other unnamed job in the registry is
# a python check over snippet-sized programs, which is what `small` describes;
# this one hands the job to LEAN, whose 27 MB .olean is a real typechecker's
# real memory and is the only external tool in the everyday registry that this
# repo has no measurement for at all. A RESOURCE verdict here is not forgiven by
# anything (`expect` forgives FAIL and ERROR), and `prooflib` is a `deps` of the
# whole proofs bucket, so a ceiling that fired would SKIP sixteen proof runs
# and report a passing gate. `module` is the "we do not know, and it is not
# snippet-sized" answer — which is why it is the one job here that carries a
# `memwhy` and no number behind it.
test('prooflib', [PY, '-c',
                  'import os, formal.lean as L; '
                  'L.ensure_library(L.find_lean(), '
                  'os.path.join(L._default_root(), "lib"))'],
     mem='module', timeout=2400, dep=True,
     memwhy='measured 9.0 GB: the cold-store lib/*.olean build, all eight '
            'modules, which is the work this step exists to have happen once. '
            'Over the 4 GB line and therefore a debt rather than a fact — '
            "Lean's own -M is 12 GB for a library build (6144 for a generated "
            'proof) and a 4 GB ceiling is not a tighter policy but a red suite, '
            'measured: see formal/lean.py and '
            'measured (see MEASURED_PEAK_GB["prooflib"]). `module` (24) is '
            'the smallest class covering 1.5x of 9.0 = 13.5 GB; `small` (8) is '
            'not, and a RESOURCE verdict here takes down every proof job that '
            'deps on it. See ' + MEM_DEBT_DOC,
     desc='build lib/*.olean once — 27MB, ~80s, and 16-way duplicated '
          'without this step. `dep=True`: a DEPENDENCY, not a test — see the '
          'field in `Spec`, and `test_suite.py` checks that it is the only '
          'registration allowed to be in no bucket')

# The eight gate tests that typecheck generated Lean were `disabled=` against
# `“The formal Lean proof checks in the gate have no time bound”` from 2026-10-02 to
# 2026-10-03, and the markers are gone.  The doc named two conditions and both
# are met:
#
#   1. ONE launcher bounding every Lean run in wall AND cpu, killing the
#      process tree, and reporting a breach as its own verdict rather than a
#      pass -- `formal/lean.py::run_lean`, `PROOF_WALL_S`/`PROOF_CPU_S` = 1500 s
#      from the measured slowest legitimate proof (297.8 s / 219.2 s,
#      `formal/examples/udivmod.mojo`).  `FORMAL.md` §12 is the policy.
#   2. The looping obligation found.  It was the per-export dylib contract: a
#      fourteen-fold nest of the runner's own `if pc = pc then .. else ..`
#      around the whole composed `Arm64State`, which `bv_decide`'s internal
#      normalisation cannot be configured out of, and three budgets were
#      measured failing to fire (`FORMAL.md` §12,
#      `FORMAL_dylib_export_loops_and_frame_bounds` §1).
#      `formal/arm64_proof_gen.py` now
#      emits the `if` resolved for every step it knows moves no pc, and keeps
#      it only for the closing `ret`, which `BlockCert` genuinely cannot
#      resolve.  Measured on the generated `triple` proof: 9.0 s wall /
#      14.4 s CPU / 1.63 GB peak, rc 0, 0 holes -- against "did not finish"
#      (177 s CPU in 80 s wall before `RLIMIT_CPU` fired).
#
# What re-enabling them is NOT is a measurement of all eight by the change
# author.  That was written when it was true and every job it named as
# unmeasured has since been measured by the memory-measurement pass
# (2026-10-09, one job at a time, every peak in MEASURED_PEAK_GB with the
# instrument named in its row):
#
#   formal-dylib          2.2 GB  (RED here on 2 dylib proof obligations --
#                                  the "14 PASS / 0 FAIL" above predates them)
#   formal                46.2 GB  (was RESOURCE-capped at its `small` class)
#   formal-x86            24.8 GB  (was RESOURCE-capped at its `small` class)
#   formal-call-proofgen   2.5 GB  (RED on 9 of 175)
#   formal-imports         0.2 GB  green
#   formal-sweep           0.1 GB  green
#   formal-x86-model       1.3 GB  green
#
# `formal-x86-endtoend` was already measured (6.1 GB, 2026-10-05).  So the
# honest split this paragraph used to carry no longer exists: every job named
# here has been run, and the three reds are in a proof lane rather than in the
# `run_lean` bounds, so the "same bounds as the 33 siblings" argument below is
# no longer what the evidence rests on.
test('formal', [PY, 'test_formal.py'], j=True,
     deps=['preflight', 'prooflib'], mem='program',
     memwhy='measured 46.2 GB over 1129 s — the whole formal/examples corpus '
            'through Lean, 93 proofs, up to 32 processes at once — against a '
            '`small` (8 GB) class it used to carry, so every run of it was a '
            'guaranteed RESOURCE verdict. `class_for_peak` asks for `stage` '
            '(96 GB) and this is `program` (55 GB) ON PURPOSE, which is what '
            'CLASS_ABOVE_PEAK exists to record: the 46.2 is summed tree RSS '
            'over 32 Lean processes and summing double-counts the pages they '
            'share, so it reads HIGH; `program` covers the measurement at '
            '1.19x, and `stage` would reserve the entire machine-wide ledger '
            'for one job — which also makes it unadmittable outright on a '
            '64 GB budget. The unique-pages measurement (procrun.tree_usage_unique)'
            ' fixes the double-counting that made the sum read HIGH. Over '
            'the 4 GB line and therefore a debt, not a fact. See ' + MEM_DEBT_DOC,
     desc='every formal/examples/*.mojo typechecks its generated Lean proof')
test('formal-run', [PY, 'test_formal_run.py'], deps=['preflight'], mem='tiny',
     desc='formal arm64 executables that actually build AND run (no lean)')
# REPRODUCIBILITY. Its own file because the assertion is about BYTES rather than
# about what an image computes, so every other formal suite is structurally
# blind to it: they all ask "does this program answer the right number", and an
# image that is wrong in byte 49160 and right everywhere else passes all of
# them. This is what it found on its first run, measured on this tree, both
# backends: `codesign` derives an ad-hoc signature's identifier from the file's
# BASENAME when no `-i` is given, so the same source published as `alpha.aout`
# and as `zzz9.aout` differed in one byte inside the CodeDirectory — and
# `cas.formal_build_key` correctly does not carry the output path, so nothing
# could have made that true except fixing the emitter. Fixed in
# `formal/build.py::_signature_identity`; the same sweep found `LC_UUID`'s 16
# payload bytes left zero by all three Mach-O builders, now a digest of the
# image (`formal/macho_linker.py::_stamp_content_uuid`).
#
# `mem='tiny'` and no `deps` beyond `preflight`, from its MEASURED cost: 3.9 s
# and 0.1 GB for 12 formal builds (both backends, plus a dylib, plus an
# importing program and its module dylib) and no Lean. It is in `check` and
# `proofs` for `formal-sys`'s reason — cheap formal coverage with no Lean, so
# it belongs on the side of the line the everyday loop can afford — and it is
# `extra`-listed on the two jobs whose subject it reads, because a recorded PASS
# replayed over an edited emitter is exactly the wrong answer for a test whose
# whole claim is that the emitter's bytes changed.
#
# It was switched off once, from the 6ecdfabe92 gate: 5472e2f40 had declared
# `mojo_half_to_bits(__fp16 v)`, and non-ARM clang rejects `__fp16` in parameter
# position, so every COLD x86_64 fire_runtime compile failed and all five of the
# job's x86_64 cases went red while every arm64 case passed. Fixed in dbf65dd72
# (`mojo_fp16_param_t` in runtime/fire_runtime.h, pinned by
# test_runtime_fp16_param_x86_64.py); the job is back on, and its x86_64 cases
# are what keep a cold-runtime regression like that from going green again.
test('formal-reproducible', [PY, 'test_formal_reproducible.py'],
     deps=['preflight'],
     mem='tiny',
     extra=['test_formal_reproducible.py', 'formal/build.py',
            'formal/macho_linker.py', 'formal/arm64_codegen.py',
            'formal/x86_64_codegen.py', 'formal/imports.py', 'cas.py',
            'fire.py', 'fire_compiler.py'],
     desc='the same input produces the same bytes, on both backends')
# Module-global state. Its own file rather than more rows in `formal-run`
# because it is the only formal test that runs each case THREE ways — the two
# backends' images plus the Mojo interpreter — and that is the assertion: a
# module global's correctness depends on a codegen, a linker and a segment
# agreeing about one address, and no single-backend run can see a disagreement
# between two codegens. It was worth its own file that it found three
# x86-64-only instruction-encoding bugs (`jne rel32` with a spurious ModRM, a
# `jne` guarding on flags `mov` never set, and the initializer flag stored
# before its value was in it) — all of which presented as a crash somewhere
# else entirely.
test('formal-globals', [PY, 'test_formal_globals.py'], deps=['preflight'],
     mem='tiny', desc='module-global state: image + interpreter agree, on both backends')
# `deps=['preflight', 'prooflib']` and NOT in `check`: half this file's
# assertions are "Lean accepts the generated file", and without `prooflib` they
# SKIP -- which would be a silent coverage hole of exactly the kind `prooflib`
# exists to prevent. It is in `proofs` rather than `check` because that is the
# bucket whose members pay for the 27 MB library build, and CLAUDE.md is
# explicit that `make check` and `make gate` must not.
#
# No `cache=True`, deliberately: `formal/lean.py`'s `check_proof_cached` already
# memoises Lean verdicts on a key that digests the proof bytes AND the .olean
# files, which is strictly finer than anything a suite-level cache could key on.
# A second cache in front of that one could only add a way to go stale.
#
# The lib/*.lean entries in `extra` are not decoration. Agent [3]'s rewrite of
# lib/ changed what every generated proof typechecks against, and a test that
# generates its own proofs inside the run does not need the key to notice --
# but the recorded-PASS path does, and that is where a library change would
# have been served stale.
test('formal-call-proofgen', [PY, 'test_formal_call_proof_gen.py'],
     deps=['preflight', 'prooflib'], timeout=1200, mem='tiny',
     extra=['test_formal_call_proof_gen.py', 'fire_compiler.py',
            'formal/arm64_proof_gen.py', 'formal/x86_64_proof_gen.py',
            'formal/arm64_codegen.py', 'formal/x86_64_codegen.py',
            'formal/build.py', 'formal/lean.py',
            'formal/type_vocab.py', 'lib/ProofLib.lean', 'lib/Refine.lean',
            'lib/X86.lean', 'lib/work.lean'],
     desc='proof generation on programs that CALL: a call must not raise, the '
          'model must be the model of the call, and no declaration may be '
          'vacuous')
# The nested-merge walk's kernel witness, in its own job because the file it
# lives in also carries the heavyweight per-program Lean sweep
# (`TestBridgeTypechecks`, `bigbody` included), which is not this job's to
# pay: the class below names `TestTheNestedMergeWalkTypechecks` alone, the
# two-sequential-`if` fixture whose shared continuation chain
# (`seq2_cont_2`/`seq2_cont_1`) is the only place the dead stack-floor guard
# arm is closed from the carried branch-selected register values. `small`
# (8 GB) from its MEASURED peak (4.1 GB under `tools/memslot.py --gb 8`,
# ~96 s, 2026-12-11/12; see MEASURED_PEAK_GB["formal-nested-walk"]) -- over
# the 4 GB line, so a debt, not a fact: see MEM_DEBT_DOC. No `cache=True`:
# `check_proof_cached` already memoises the Lean verdict on the proof bytes
# and the .olean files, and the `extra` list is what keeps a recorded PASS
# from replaying over an edited generator. Not marked: the witness is green,
# and a marker on a green test is a rot risk.
test('formal-nested-walk',
     [PY, 'test_formal_eval_eq_mojo_bridge.py', 'TestTheNestedMergeWalkTypechecks'],
     deps=['preflight', 'prooflib'], mem='small',
     memwhy='measured 4.1 GB peak (one `lean` elaborating the seq2 '
            'nested-merge proof, ~96 s under `tools/memslot.py --gb 8`, '
            '2026-12-11/12; see MEASURED_PEAK_GB["formal-nested-walk"]). '
            'Over the 4 GB line and therefore a debt, not a fact -- see '
            + MEM_DEBT_DOC,
     extra=['test_formal_eval_eq_mojo_bridge.py', 'formal/arm64_proof_gen.py',
            'formal/bridge_proof.py', 'formal/lean.py', 'lib/ProofLib.lean'],
     desc='the nested-merge walk (seq2) typechecks with no sorries')
test('formal-try-model', [PY, 'test_formal_try_model.py'],
     deps=['preflight'], mem='tiny',
     extra=['test_formal_try_model.py', 'formal/arm64_proof_gen.py',
            'formal/x86_64_proof_gen.py', 'fire_compiler.py'],
     desc='try/except/finally flattening in the proof model')
test('formal-eh-tables', [PY, 'test_formal_eh_tables.py'],
     deps=['preflight'], mem='tiny',
     extra=['test_formal_eh_tables.py', 'formal/model/eh.py',
            'formal/model/__init__.py', 'formal/model/types.py'],
     desc='landing-pad/personality tables in the value model')
# `mem='tiny'` (4 GB) from a MEASURED peak, not from the shape of the workload.
# `test_formal_dylib.py` peaked at 1.7 GB across the process tree on
# 2026-10-03 (`python3 tools/memslot.py --gb 8 -- python3
# test_formal_dylib.py`, 14 PASS / 0 FAIL), of which the one Lean run is 1.63 GB
# -- the same figure the generated `triple` proof reports through `run_lean`.
# `small` was the unmeasured default, so this releases 4 GB of the machine's
# 96 GB budget for every claim on the job.
test('formal-dylib', [PY, 'test_formal_dylib.py'],
     deps=['preflight', 'prooflib'],
     # `tiny` (4) was set from a 0.1 GB peak. Measured 2026-11-16 with
     # `/usr/bin/time -l`: peak RSS 4.58 GB, and at that class the job was
     # KILLED before finishing -- RESOURCE, "not a verdict on the output". So
     # `small` (8) covers it. Over the 4 GB line and therefore a debt, not a
     # fact -- see MEM_DEBT_DOC.
     mem='small',
     memwhy='measured 4.58 GB peak RSS 2026-11-16 (/usr/bin/time -l on '
            'test_formal_dylib.py, 263 s wall): the Lean dylib contract proof '
            'over the whole export closure. `tiny` (4) killed the job at the '
            'ceiling before it finished, so the class was raised to `small` '
            '(8). Over the 4 GB line and therefore a debt, not a fact -- see '
            + MEM_DEBT_DOC,
     # No `expect=` any more. The three hole-count checks used to demand a
     # PROVED `DylibExport.Total` for exports whose run can halt at the
     # integer-overflow trap, which is a FALSE statement (measured:
     # `runExport … add1 0x7FFFFFFFFFFFFFFF = none`), so the emitter now emits
     # `NO TERMINATION CLAIM` instead of a `sorry` over it and the counts are
     # 0/0/1. The marker was measured at PASS=27 FAIL=3 on 2026-11-16; the
     # three checks are the ones that changed, and the new
     # `an overflow-trapping export makes no termination claim` pins the
     # emitter's verdict. The doc was deleted with the fix.
     desc='formal dylib emission, Mach-O re-read, dlopen, prove')
test('formal-imports', [PY, 'test_formal_imports.py'],
     deps=['preflight', 'prooflib'], mem='tiny',
     desc='formal import surface')
# The formal dylib boundary seen by a CONSUMER, which is the half
# `formal-dylib` above cannot see from the inside: that one checks the emitted
# library and this one BINDS it, from a real C program and from `ctypes`, on each
# architecture, with the declarations generated from the library's manifest. It is
# a separate job because the failures are a different class — a boundary that
# LINKS and answers wrong is not a library that fails to emit.
#
# `deps=['prooflib']` because it builds the library through `formal/build.py`,
# and `mem='tiny'` from the 0.1 GB peak its own branch measured; the 1800 s
# timeout is the `formal-dylib` sibling's, for the same reason (a Lean-backed
# build on a loaded machine).
test('formal-interop', [PY, 'test_formal_interop.py'],
     deps=['preflight', 'prooflib'],
     mem='tiny', timeout=1800,
     extra=['test_formal_interop.py', 'formal/model', 'formal/build.py',
            'formal/macho_linker.py', 'reflect.py', 'exec_budget.py',
            'doc/ABI.md'],
     desc='the formal dylib boundary, bound and called on both architectures')
# The hostmod claim: `ast` left HOST_MODELLED, and this is what says the module
# behind it is CPython's tokenizer rather than a plausible one — every case run
# through the built arm64 image AND through this process's `tokenize`, with the
# known parse gaps PINNED rather than skipped. In `check` and not in `proofs`
# because it needs no `prooflib` (it asserts without Lean) and costs about four
# seconds, which is the same class as the other two formal claims in that
# bucket: `formal-link-accounting` says the NAME left the host set, this says
# the module that replaced it is right.
test('formal-ast', [PY, 'test_ast_formal.py'],
     deps=['preflight'], mem='tiny',
     desc='formal/hostmods/ast.mojo tokenizes and validates like CPython\'s')
# No j=True: test_formal_sweep.py is a plain unittest.main() and has no -j of
# its own, so forwarding one makes it exit 2 on "unrecognized arguments".
# `j` is a claim about the tool, not a request — test_formal.py, which does
# parse -j, keeps it above.
test('formal-sweep', [PY, 'test_formal_sweep.py'],
     deps=['preflight', 'prooflib'], mem='tiny',
     desc='the formal sweep')
# The two suites that pin the reach claims and the bind audit.  Unregistered
# until now, and the second is the one standing between a real backend defect
# and a `codegen` misclassification on the executable path, so its absence
# from the gate was the gap worth closing.
#
# `formal-sweep-truth` DOES reach Lean, through the one case that elaborates a
# generated proof (`formal/x86_64_endtoend_test.py`'s end-to-end `sorry`
# attribution), so the sentence that used to sit here — "Neither needs
# `prooflib` to do anything" — was a claim about the file as it was then, and
# it stopped being true when that case landed in it.  It was not visible
# because the registered job that runs THAT emitter (`formal-x86-endtoend`)
# deps on `prooflib`, and this one does not: `make check` does not pay for the
# library build, so on a tree with no `lib/*.olean` the case ran anyway and
# reported `unknown module prefix 'X86'` as `lean exited 1: no error message`.
# The library is a PRECONDITION of a generated proof, so it is established
# where the proof is elaborated — `ensure_lean_ready` →
# `formal/lean.py::ensure_library`, the lock + content-addressed-store path the
# other three x86-64 emitters already open with — and not by a bucket's
# dependency list.  `deps=['prooflib']` is therefore still wrong here, and
# adding it would put an 80 s / 27 MB build in the everyday loop.
#
# `mem='module'` follows from that, and is the same argument `prooflib`'s own
# registration makes: the guard is free on a warm store (this job measured
# 1.5 GB and 35 s here on 2026-10-09) and is the whole cold lib/*.olean build on
# a cold one (measured 9.0 GB across 5 procs, 281 s for all eight modules — the
# number is in MEASURED_PEAK_GB under `prooflib`), so the class is sized for the
# build this job can now start rather than for the warm case.  An 8 GB ceiling
# over a 9.0 GB build is a RESOURCE verdict, and `expect=` forgives neither that
# nor a skipped dep.  Its table row is the WARM peak on purpose: a row is what
# the job was measured doing, and 1.5 GB is what it did here.
test('formal-sweep-truth', [PY, 'test_formal_sweep_truth.py'],
     deps=['preflight', 'prooflib'], mem='module',
     memwhy='reaches Lean\'s lib/*.olean build through '
            'formal/lean.py::ensure_library — measured 1.5 GB warm and 9.0 GB on '
            'a cold store (the same build `prooflib` exists to pay for, which '
            'this job can be the one to pay) — so it is capped like the step '
            'whose work it can now do itself rather than like the pure-python '
            'check it mostly is. The 1.5 GB warm peak is its table row and is '
            'NOT what may size this class; see '
            'a cold store (MEASURED_PEAK_GB["prooflib"]). See ' + MEM_DEBT_DOC,
     desc='the sweep, measured against the interpreter: no invented coverage')
test('formal-link-accounting', [PY, 'test_formal_link_accounting.py'],
     deps=['preflight'], mem='tiny',
     desc='every bound symbol is accounted for, on every container format')
# Scaffold holes are ledgered in formal/proof_gaps.py and counted by
# library_census; every sorry must live only in lib/Scaffold.lean.
test('formal-proof-gaps', [PY, 'test_formal_proof_gaps.py'],
     deps=['preflight', 'prooflib'], mem='module',
     memwhy='the proof-gap ledger runs library_census over the whole Lean '
            'library (module class); over the 4 GB line because the workload '
            'is — see ' + MEM_DEBT_DOC,
     desc='proof-gap ledger matches library_census (Scaffold only)')
test('formal-once-bound-strings', [PY, 'test_formal_once_bound_strings.py'],
     deps=['preflight'], mem='tiny',
     desc='only once-bound string literals may be folded through a name')
test('formal-str-trim-runtime', [PY, 'test_formal_str_trim_runtime.py'],
     deps=['preflight'], mem='tiny',
     desc='strip()/rstrip() on an unfoldable receiver, arm64 and x86-64 vs CPython')
test('lean-hne-chain', [PY, 'test_lean_hne_chain.py'],
     deps=['preflight'], mem='tiny',
     desc='arm64_step hne negation chain generator')
# `formal/hostmods/re.mojo` against CPython's own `re`: 112 patterns, eight
# sections each, every integer compared.  In `proofs` rather than `check` for
# the reason it is slow and not the reason it is fast: it builds and EXECUTES
# ~140 arm64 images, and a suite that only checked the interpreter would miss
# the whole class of bug this one exists for (a silently wrong span is
# indistinguishable from a right one to anything downstream).
test('formal-re', [PY, 'test_re_formal.py'],
     deps=['preflight'], mem='tiny',
     extra=['test_re_formal.py', 'formal/hostmods/re.mojo',
            'formal/hostmods/os/_syscalls.mojo', 'formal/imports.py'],
     desc='the `re` host module, span for span, against CPython')
# The gimple runtime's C library on a formal link line, and the three-way
# split a `mojo_*` call now takes: linked, refused for its TYPES, and refused
# because this library does not export the name. In `proofs` rather than
# `check` because it builds ~20 images across both architectures and needs
# `otool`; no `prooflib` dep because it asserts without Lean.
test('formal-runtime-link', [PY, 'test_formal_runtime_link.py'],
     deps=['preflight'], mem='tiny',
     desc='the mojo_* runtime library is on a formal link line, and what is still refused')
# output/x86_64/ keeps these from colliding with the arm64 verdicts above, so
# they can share the machine with them.
test('formal-x86', [PY, 'test_formal.py', '--backend', 'x86_64'], j=True,
     deps=['preflight', 'prooflib'], mem='program',
     memwhy='measured 24.8 GB (80 s, the same corpus as `formal` on the x86-64 '
            'backend) against a `small` (8 GB) class it used to carry, which '
            'RESOURCE-capped it in 2 s at 20.5 GB before it could do anything. '
            '`program` is exactly what class_for_peak assigns here (1.5x of '
            '24.8 = 37.2), so unlike `formal` this one needs no exception. '
            'Over the 4 GB line and therefore a debt, not a fact; same subject '
            'as `formal` and the same open measurement. See ' + MEM_DEBT_DOC,
     desc='the x86-64 examples, built and proof-checked')
# **This job was RED and NOTHING RAN IT**, and both halves were true for the
# same reason: it is registered, it is in two buckets, and neither of them is in
# `gate`. So 26 of its 26 `terminates` cases were failing — every one of them an
# elaboration error from one mechanism, three stale rows in
# `formal/x86_64_endtoend_test.py`'s successor table against a corrected model —
# and the only report of it was a bug doc. Fixed 2026-10-05
# (`formal43-x86-endtoend-red`): 26 -> 1. The remaining failures were memory
# and wall-time costs of the generated proofs; the sequential-emission rewrite
# (`formal/x86_64_endtoend_test.py`, 2026-12-21) makes the whole corpus pass
# (PASS=68 FAIL=0 of 68) and all three large stems elaborate cleanly under the
# per-proof `-M 6144` ceiling. There is no `expect=` marker: the job is green
# and a new failure is a failure again.
test('formal-x86-endtoend', [PY, 'formal/x86_64_endtoend_test.py'],
     deps=['preflight', 'prooflib'], mem='module',
     memwhy='measured 6.6 GB peak across its process tree (memcap, '
            '2026-11-19; 6.1 on 2026-10-05) before the 2026-12-21 '
            'sequential-emission rewrite; the fresh per-proof records are '
            'wide_expr 3379 MB / 49.1 s, wide_recv 3277 MB / 46.0 s and '
            'list_literal_index 2970 MB / 329.4 s, all rc=0 under `-M 6144`. '
            'The suite-level tree peak has not been re-measured yet, so the '
            '`module` class stays as the ratchet on the last suite measurement '
            '(`PEAK_HEADROOM` 1.5x needs 9.9 GB for 6.6 GB). Over the debt line '
            'in ' + MEM_DEBT_DOC + '; re-class from the next gate log with '
            '`--apply-peaks` after measuring the whole job.',
     desc='x86-64 whole run, every input, no sorry')
# The x86-64 end-to-end cost baseline's char pins, as a TEXT measurement (no
# Lean runs): registered 2026-12-12 on the owner's word after the pins
# drifted twice while the file sat in no bucket (family-declared only) --
# the same gap the `gir-builder` registration beside type-lattice-predicates
# describes. No expect= marker: the pins are current and host-format-aware
# (Mach-O: wide_expr 385817 chars, list_literal_index 311392, refreshed
# 2026-12-23 after the Mach-O text moved with the x86-64 codegen churn and was
# proved by Lean on arm64-darwin; Linux ELF: 382632 / 309398; all structural
# fields identical, e.g. 360 `x86_eff_addr`) and the driver is green under
# them, so a pass here is a pass rather than an expected failure to be absorbed. `tiny` from a
# measurement: memcap peak
# 0.2 GB, ~2 s (2026-12-14 suite-job run under memslot gb8; see the
# MEASURED_PEAK_GB row for this job).
test('formal-x86-cost-baseline', [PY, 'test_formal_x86_endtoend_hval_cost_baseline.py'],
     cache=True, mem='tiny',
     extra=['test_formal_x86_endtoend_hval_cost_baseline.py',
            'formal/x86_64_endtoend_test.py', 'formal/x86_64_codegen.py'],
     desc='x86-64 end-to-end cost baseline char pins (text-only measurement)')
# The proof peak-record freshness check and the per-proof `-M` table, registered
# 2026-12-24 (bug: gate-formal-lean-proof-memory-ceiling-unregistered). It runs
# NO Lean: the mechanism tests monkeypatch `run_lean` off, and the freshness
# tests only regenerate proof texts through clang. Measured on this tree under
# `tools/memslot.py --gb 8`: 27 unittest cases, ~6 s, 0.3 GB peak (`tiny`).
# It is the ONLY check of `formal/proof_memory_peaks.json` record freshness in
# the tree, and it sat outside the registry under the `test_formal_*` family
# rule's blanket excuse while RED -- proof texts moved under emitter churn, the
# records went stale, and the gate stayed green because no job ran it. In
# `check` so every gate observes the staleness, and in `proofs`/`x86` beside
# `formal-x86-endtoend`, whose stems it watches.
#
# RED at registration (14 of 27): 11 failures are stale `text_sha256`
# fingerprints after emitter churn (all four committed records: wide_expr,
# wide_recv, list_literal_index and bigbody_proof), and 3 are the bigbody
# table/policy trio. The re-measure and the bigbody ceiling decision are their
# own docs; the marker's count is the anti-rot that forces it off when they
# land.
#
# 2026-12-25: the anti-rot fired, as designed. bigbody_proof re-measured and
# landed (911c5a60d), wide_expr fresh; the two x86 records re-staled under
# later emitter churn are carried by their own part docs. The count below moved
# with the landing (measured on the landing tree: 28 cases, ~4 s, 0.2 GB).
#
# 2026-12-31 (ADAPT landing of work/bug-gate-formal-lean-proof-memory-ceilin-2;
# the LAND doc that asked for the decision is deleted by the landing commit,
# the decision recorded there): wide_expr was refreshed on master (62073dd65);
# wide_recv and list_literal_index are re-landed as that branch's
# harness-measured records
# (text_sha256 be6086c0... / 38152e9a... -- verified equal to the CURRENT
# emitter's text on this tree, peak 2970/2662 MB both deriving the table's
# 6144 entry, so PROOF_MEMORY_MB needs no change). bigbody_proof's re-measure
# on that branch (4281e724..., ran_at 2026-12-31T16:04:55Z) PREDATES the
# key_text.note() numeric-index guard (63faf38d6, 9feaef60b, both landed
# 2026-12-31), so the branch record was NOT landed; the current emitter
# produces 47eb44ef... and the record needed a measured re-run on this tree:
# `python3 tools/measure_proof_peaks.py bigbody_proof` (run directly -- the
# harness books its own memslot reservation; an enclosing memslot wrapper
# breaks it). That re-run has NOW landed (peak 7270 MB, rc 0, wall 194.33 s;
# `PROOF_MEMORY_MB["bigbody_proof"] = 9216`), the file is 30/30, and the
# `expect=` marker and the test_suite.py census entry were removed with it.
test('formal-lean-proof-memory-ceiling',
     [PY, 'test_formal_lean_proof_memory_ceiling.py'],
     deps=['preflight'], mem='tiny',
     desc='proof-record freshness and per-proof -M table vs the ceiling policy')
test('formal-x86-model', [PY, 'formal/x86_64_model_coverage_test.py'],
     deps=['preflight', 'prooflib'], mem='tiny',
     desc='every byte the x86-64 emitter can produce is a step the model can step')
# The check that `lib/X86.lean` is a MODEL of the machine rather than a
# well-typed program: it builds every `formal/examples/*.mojo` for x86-64, RUNS
# each image under Rosetta, runs the same bytes through `x86_exec_exit` in the
# Lean interpreter and compares the value left in RAX. A machine model that has
# only been typechecked proves nothing — every definition in it is trivially
# well-typed — so this is the only thing on `lib/X86.lean` that can fail, and
# it ran by NOTHING: the file is spelled `*_test.py`, and the estate check's
# walk only counted `test_*.py`, so it was in no spec and in no `UNREGISTERED`
# (“The estate check only sees files named `test_*.py`”).
#
# `tiny` from a MEASUREMENT, not from the shape: one run alone under
# `tools/memslot.py --gb 8`, 1.4 GB peak across the whole tree (`procrun`'s own
# RSS poll), ~20 min wall — 45 sequential formal builds, 45 Rosetta runs, then
# ONE `lean` invocation `#eval!`-ing all 180 runs. `1.5 x 1.4 = 2.1`, so the
# ratchet picks `tiny` (4 GB) and the floor class covers the peak 2.9x. A class
# assigned from "it builds 45 images and runs Lean" would have been `stage` (96
# GB), which is a machine-wide reservation for a job whose measured peak is
# under a third of the cheapest rung.
#
# It is RED, and deliberately `expect=`-marked rather than left unregistered.
# The marker this comment used to carry — `udivmod` disagrees with the
# hardware (real 4, model 7905747460161236410) — is no longer true, and the
# marker it described was never attached: a comment that says a job is
# `expect=`-marked beside a registration that has no marker is a claim about
# the tree that is not true, and the first thing a reader does with it is
# trust it. Measured 2026-10-29, the run is `agree 91  WRONG 0  NO-RUN 3
# (of 93)` with exit 1: `udivmod` is among the 91 that agree, and the red is
# three runs the model stops before returning — `accum_max` (the plan builds,
# so the model stops at a byte it accepted), `printf_int` (a `movsxd_r64_r32`
# step is not wired) and `str_len` (the nine SSE2 scalar binary64 forms have
# no decoder arm). That is the x86-64 instruction-coverage backlog, and it is
# zero WRONG rows. The marker states the condition rather than a count,
# because the harness prints no summary line the runner's drift check can
# read, and a count here would fail as UNCHECKED on every run (`marker_failures`).
# A model bug on a file that has been running by nobody for as long as it has
# existed is exactly what an `expect=` marker is for — it says WHAT is red
# instead of leaving the file invisible. Fix the model and the marker flips
# loudly.
test('formal-x86-machine-model', [PY, 'formal/x86_64_model_test.py'],
     deps=['preflight', 'prooflib'], mem='tiny',
     extra=['formal/x86_64_model_test.py', 'formal/x86_64.py', 'lib/X86.lean'],
     expect='red with zero WRONG rows (re-measured 2026-11-19): agree 92 of 94, and 3 '
            'runs the model stops before returning (NO-RUN) — `accum_max` '
            '(the plan builds, so the model stops at a byte it accepted), '
            '`printf_int` (a `movsxd_r64_r32` step is not wired) and '
            '`str_len` (the nine SSE2 scalar binary64 forms have no decoder '
            'arm). The former `udivmod` disagreement is gone: it is among the '
            '91 that agree. The three NO-RUNs are the x86-64 '
            'instruction-coverage backlog, not a wrong step.',
     desc='lib/X86.lean EXECUTED against the hardware it models, every example')

# ── the formal host modules: built, EXECUTED, diffed against CPython ────────
# Eight test files that build a formal image per case and RUN it, comparing the
# answer with CPython's own rather than with a table of expected values. On
# 2026-09-30 they were named by no registered spec and were in no bucket, which
# is the defect CLAUDE.md tells `coro` about: the coro runtime was renamed
# `mojo_*` -> `fire_*` and 20 cases failed to compile for two rounds while
# nothing noticed, because the estate check that should have noticed was itself
# in no bucket. These eight are the same failure in a quieter form — eight
# claims about the formal backend, every one of them unbacked, and every one of
# them building and RUNNING images that nothing was executing.
#
# `mem='tiny'` on all eight, from MEASURED_PEAK_GB rather than from the shape
# of the workload. That shape is "builds a compiler and links it", which the
# ladder once answered with `module` (24 GB) and would answer with `stage`
# today; what it actually costs is 41-213 MB, because a case is a snippet and
# the snippet is the only thing the tree ever holds. Eight reservations of
# 24 GB would have admitted four of them at a time out of a 96 GB budget, to
# protect work measured at 0.06 GB.
#
# No `cache=True` on any of them, and the reason is the one `formal` and
# `formal-call-proofgen` already give: `fire.py build --formal` writes through
# the content-addressed store, so the expensive part — the generated C and the
# object — is already memoised on the content that produced it. A second cache
# in front of that one can only add a way to go stale. The `extra` lists are
# still written down, because they are the honest answer to "what changes this
# verdict" and they are what makes a future `cache=True` correct rather than
# wrong.
FORMAL_BUILD_INPUTS = (['fire.py', 'fire_main.py', 'fire_compiler.py',
                        'module_loader.py', 'reflect.py']
                       # The formal driver reaches the gimple tier through
                       # `module_loader`, whatever `fire.py`'s comment about
                       # isolation says, so an edit under mojo/ can change what
                       # these eight observe. Measured, not assumed: the repo
                       # modules a `fire.py build --formal` run really loads are
                       # fire_compiler, formal/*, module_loader, reflect and
                       # the whole gimple tier.
                       + GIMPLE_SOURCES
                       # What a `.py` program is compiled with when its kinds
                       # cannot be read from the source.
                       + ['formal/python_objects.py', 'formal/mixed_kinds.py',
                          'formal/object_runtime.py', 'formal/first_build.py',
                          'formal/last_words.py', 'formal/one_source.py',
                          'formal/outgrows.py',
                          'formal/object_modules.py', 'formal/shadowed_functions.py',
                          'formal/python_classes.py',
                          'formal/python_collections.py',
                          'formal/python_json.py', 'formal/python_library.py',
                          'formal/python_modules.py', 'formal/python_numbers.py',
                          'formal/python_re.py',
                          'formal/python_source.py',
                          'formal/unasked.py'])

# `os` and `os.path`, against the `posixpath`/`genericpath` they are a
# transcription of — 436 string answers, 75 real filesystem operations, 13
# environment answers, 22 constants, every one of them asked of CPython rather
# than stated. In `check` as well as `proofs` because it is the cheapest
# coverage in this group by an order of magnitude (4.2 s, 0.06 GB, 546
# assertions) and a transcription is exactly the kind of thing that is right on
# the inputs you tried.
test('formal-os', [PY, 'test_formal_os.py'], mem='tiny', deps=['preflight'],
     extra=['test_formal_os.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='os and os.path built, run, and diffed against CPython\'s posixpath')
# `sys`, and with it the module-call lowering: a dotted name crossing a dylib
# boundary, a `str` coming back as a string rather than as a pointer's own
# value, and a module calling another module. 6.8 s.
test('formal-sys', [PY, 'test_formal_sys.py'], mem='tiny', deps=['preflight'],
     # `test_formal_dylib.py` because this file imports its Mach-O re-reader
     # and its `check`, and `tools/formal_sweep.py` because two of the twelve
     # cases are about how the sweep CLASSIFIES a sys refusal. Both are inputs
     # in the plain sense: edit either and this file's answers change.
     extra=['test_formal_sys.py', 'test_formal_dylib.py', 'tools/formal_sweep.py',
            'formal'] + FORMAL_BUILD_INPUTS,
     desc='sys: the module-call lowering, both backends, and a real string back')
# `len()` where the operand is a struct FRAME ADDRESS. It has to be
# `h.__len__()`, not a count-word load, and the slot at offset 0 of a frame is
# the struct's first field — so the wrong lowering produces a plausible number
# meaning nothing. 5.2 s.
test('formal-frame-len', [PY, 'test_formal_frame_len.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_frame_len.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='len() on a frame address is the struct\'s own __len__')
# `time`, where a table of expected values would be a table of numbers that
# were right when it was written: every case is a RELATION against this
# process's own clock, and the one exact case (ns -> double) is checked against
# exact rational arithmetic because CPython's `ns / 1e9` double-rounds. 5.3 s.
test('formal-time', [PY, 'test_formal_time.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_time.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='time: clocks as relations, and the ns->double conversion exactly')
# `argparse`, where the oracle is CPython's own argparse on 63 cases across 11
# parsers, each built as an arm64 image and run. The most expensive of the
# eight (43 s, and the only one over 0.1 GB) because it is the only one that
# builds eleven images; `proofs` rather than `check` for that reason, and
# because 43 s of image building is not what the everyday inner loop is for.
test('formal-argparse', [PY, 'test_formal_argparse.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_argparse.py', 'test_formal_dylib.py',
            'tools/formal_sweep.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='argparse: 63 parses, 11 parsers, each run against CPython argparse')
# `hashlib`, and with it the only export in the tree with real arithmetic in
# it: BLAKE2b is computed from scratch in `formal/hostmods/hashlib.mojo`,
# because libSystem has none. 1128 digests byte-exact, over every message length
# from 0 to 139 and six digest sizes.
#
# `timeout=1800` is the one number here that is not a class. This job took 390 s
# on a cold content-addressed store and 36 s warm, and the cold figure is the
# one a fresh clone or a cleared `~/.gmojo/cas` pays; the runner has no default
# timeout, so without this a wedged build is unbounded.
test('formal-hashlib', [PY, 'test_formal_hashlib.py'], mem='tiny',
     deps=['preflight'], timeout=1800,
     extra=['test_formal_hashlib.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='hashlib: sha/md5 from libSystem and BLAKE2b from scratch, byte-exact')
# `struct`, the module every Mach-O and ELF header in this tree is written
# through, and the reason its test compares BYTES rather than counting them: a
# subtly wrong byte packer produces a malformed binary that still links.
#
# GREEN, and it was registered RED. It carried
# `expect='“`struct.pack` for a format naming 8 values was refused at the CALL SITE” …'` because the two
# 8-value formats produced a 9-argument `pack()` call, which a formal arm64 call
# cannot make — the call was refused above `struct.mojo`'s own "return an empty
# list" decline, so the decline was unreachable. That test now hands the call
# exactly the five values the module has slots for, on the measured ground that
# the module answers the FORMAT it was given (`_nvalues(fmt)`) rather than the
# number of arguments that arrived, so "five supplied, more wanted" is exactly
# the state under test. Both ABIs have since grown their stack-argument
# convention, so the wall that doc pointed at is gone and the doc with it.
#
# `proofs` and not `check` for a reason the solo number hides: 43 s alone, and
# 201 s measured in a `-j4` run beside the other seven (it is 154 checks, most
# of them a build). A job's cost in a bucket is its cost beside the others, and
# that is the number the everyday loop would have paid.
#
# 154 and not 148 because `test_struct_formal.py` now carries a harness
# self-test (`test_the_harness_records_a_case_even_when_it_cannot_pass`, six
# checks, one of them a real build). It is there because the file's own total
# used to move with its own verdicts — 122, 127, 144, 145, 147, 148 across six
# runs of one tree — which is a suite a reader learns to re-run, and a re-run
# that comes back green is not evidence. Every case now costs a fixed number of
# checks whatever happened to it, so the denominator is a function of the cases.
test('formal-struct', [PY, 'test_struct_formal.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_struct_formal.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='struct: calcsize/pack/pack_into byte-for-byte against CPython struct')
# A module's top-level statements RUN. A file whose whole body was
# `import sys; sys.exit(3)` used to build, link, pass the symbol-bind audit
# and exit 0: every statement outside a `FunctionDef` was dropped without a
# diagnostic. That bug is closed and its doc deleted (6ad8efd5), so the
# durable record is this file, and its cases build the image, EXECUTE it, and
# compare stdout and exit status with CPython on the same text.
#
# The `expect=` this row carried (`FORMAL_toplevel_body_struct_construction_no_
# longer_refused.md`, 2 of 70) is gone with the two rows it described: the
# stale `case_refused` for a construction the backend inlines is now a
# build-and-RUN case plus the class-default case beside it, and the second
# row was a rewording of `name_in_function`, which `case_refused_without:`
# now pins in the direction a needle-only assertion cannot see.
test('formal-toplevel', [PY, 'test_formal_toplevel.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_toplevel.py', 'tools/formal_sweep.py',
            'formal'] + FORMAL_BUILD_INPUTS,
     desc='a module body runs: built, executed, and diffed against CPython')

# ── the formal backend's other three unregistered files, same shape ─────────
# Registered here rather than beside the eight above because they were not part
# of that count: they arrived on master AFTER it, each with a merged branch
# behind it, and the unregistered-test-files hole (closed and deleted with
# this) is the one they walked through one file at a
# time. `mem='tiny'` for the same reason the eight have it, and `proofs` rather
# than `check` because none of the three is in the everyday inner loop.

# `@dataclass` as a COMPILE-TIME transform: the annotation is read by the build
# and the generated `__init__`/`__repr__`/`__eq__` are emitted, so the test
# builds each case as an image, RUNS it, and compares with a CPython class using
# the same decorator. 50 checks, 11.9 s, 0.10 GB.
test('formal-dataclasses', [PY, 'test_dataclasses_formal.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_dataclasses_formal.py', 'formal/dataclass_transform.py',
            'formal/build.py', 'formal/imports.py', 'formal/arm64.py',
            'formal/arm64_codegen.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='@dataclass as a compile-time transform, against CPython')
# `typing.NamedTuple` on both architectures, each execution case run under
# CPython and both images and required to agree; refusals pinned by message.
# 57 checks, 11.8 s.
test('formal-namedtuple', [PY, 'test_namedtuple_formal.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_namedtuple_formal.py', 'formal/dataclass_transform.py',
            'formal/build.py', 'formal/imports.py', 'formal/arm64.py',
            'formal/arm64_codegen.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='typing.NamedTuple on the formal backend, against CPython')
# `mod.NAME`: a call, a RE-EXPORTED call, a submodule chain, and a module-level
# constant, each built for both architectures and run — plus the three shapes
# that must stay refused, each with a message that names its own reason, and the
# manifest that is the contract between the two. 18/18. 10.3 s, 0.07 GB.
#
# GREEN, and the marker is gone rather than relaxed: the one red case was a
# bracketed call to a private name, refused as a specialization whose brackets
# have nowhere to bind rather than as the export gap it is. The export rule is
# asked first now for a bracketed callee whose base name the defining module
# does not publish, so the two facts are told apart by the link line instead of
# being conflated (`formal/build.py`'s `_bracketed_export_gap`); a bracketed
# callee the module DOES publish keeps the brackets' own refusal, which is the
# sentence that is true of it.
test('formal-module-attr', [PY, 'test_formal_module_attr.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_module_attr.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='mod.NAME: calls, re-exports, chains, constants and attribute '
          'reads, on both backends')
# The REAL syscalls behind the `os` host module — the `_syscalls.mojo` layer and
# the images it builds — against the machine rather than against a table: 51
# cases (the file's own tally says so, and it is printed), on BOTH
# architectures, with CPython as the arbiter of every answer. The x86-64 half
# used to SKIP, for a reason that was false — "an `os` dylib that calls the C
# library is arm64-only on this backend", citing a bug doc that does not exist —
# and that skip is why a silently wrong `os.listdir` and a silently wrong
# `os.stat` survived on x86-64 (formal/model.py's `target_libc_symbol` is what
# binds the C names macOS spells twice; see the `formal-os-backing` cases'
# own commit). One case is still arm64-only and says why: the x86-64 backend
# refuses an augmented assignment through a subscript.
test('formal-os-backing', [PY, 'test_formal_os_backing.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_os_backing.py', 'formal/hostmods/os/_syscalls.mojo',
            'formal/model', 'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     # 72 of 72, and the `expect=` this carried is gone with its bug doc. The
     # 2026-10-07 six reds (three cases x two backends) are all closed on
     # master: the 32-bit pointer-subscript class (`pointer_subscript_i32`,
     # `pointer_subscript_augmented`) is fixed because the subscript emitters
     # now read and store at the element's width AND signedness on both
     # backends; `stat_null`'s `dev` difference is the 32-bit `dev_t` the two
     # sides render differently when its high bit is set — the image
     # zero-extends the four bytes, CPython sign-extends them into an unsigned
     # long above 2**63, a value this backend's signed 64-bit integer cannot
     # print — so the oracle compares the 32-bit device number both sides
     # agree on. A live `expect=` on a passing job is an anti-rot FAILURE
     # (CLAUDE.md, "Known-failing tests"), which is what dropping it fixes.
     desc='the syscalls under the os host module, through real images')

# ── the ten the batch merge left unregistered ──────────────────────────────
# `suite-self-test`'s estate check is red with exactly these ten, and every one
# of them arrived in the batch that the integrator merged in one commit
# (`0aaf9806`, `git log --merges master..HEAD`) with a merged branch behind it
# and no registration. That is the same unregistered-test-files hole,
# opened and closed, walked through again one file at a time — which is what the check
# is FOR, and this paragraph is the receipt: it fired on the batch rather than
# on the next reader.
#
# Registered, not excused. `UNREGISTERED` in `test_suite.py` exists for a file
# that genuinely is not run, and every one of these is a build-and-RUN suite
# against CPython, so declaring ten of them unaccounted-for would be the estate
# check's own failure mode repeated on purpose. `mem='tiny'` because that is what
# they measure (0.065-0.373 GB, the table below), and `proofs` rather than
# `check` because they are not the everyday inner loop: `formal-json` alone is
# 31 s, and the rest are 1-15 s each.
#
# Peaks are MEASURED, not inferred from the shape, because the ratchet in
# `test_suite.py` compares each class against its recorded peak and a class is
# also a machine-wide reservation (`tools/memslot.py`). Measured one at a time on
# 2026-10-01 on this tree, each under `tools/memslot.py --gb 8`, with the peak
# read by polling `procrun.tree_rss` every 50 ms — the same instrument
# `tools/memcap.py` enforces its ceiling with, at a finer interval, because
# memcap's own report rounds to 0.1 GB and eight of these ten are under it.

# `external_call["sym", RetType](...)`: the construct that was the terminal
# refusal behind the largest single family in the sweep residue. 30 cases, and
# the needle half of the file is as load-bearing as the answer half: a refusal
# that stops being made is a wrong program, so both directions are pinned.
#
# NOT red any more. It carried `expect=` for one case — `env_round_trip`, which
# declares its `getenv` return type as `_CPointer[UInt8, UntrackedOrigin[mut=False]]`,
# where the tuple subscript in THAT ANNOTATION was refused as a value subscript
# before the `external_call` itself was ever read. The construct was right and
# it was being asked the question at the wrong moment: `model.type_position_nodes`
# now tells the module-symbols walk which brackets sit in a TYPE position, so it
# stops asking what they mean at runtime.
# NO `expect=`, and its removal is the anti-rot working rather than a coverage
# hole: this row carried one for two cases (`a_nested_bracket_in_the_type_
# argument_is_not_a_tuple_index` and `env_round_trip`, the same construct
# asked at two moments) and the merged tree is `PASS=45 FAIL=0`, because
# `formal/model.py`'s `type_position_nodes` now tells the module-symbols walk
# which brackets sit in a TYPE position instead of asking what they mean at
# runtime. A marker on a passing test is reported as a FAILURE, so it had to go;
# and the doc it cited was gone already, which is the other half of the same
# signal (the doc it cited — a multi-parameter generic application refused as a
# subscript — is not in the tree, and `suite-self-test`'s "every bug doc a
# registered reason cites exists" is what said so).
test('formal-external-call', [PY, 'test_formal_external_call.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_external_call.py', 'formal/build.py',
            'formal/model', 'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='external_call[sym, RetType]: both the answers and the refusals')
# The ELEVENTH of the section above, and the first one to arrive with a merge
# rather than with a batch: `work/formal8-4` added `test_formal_typed_flag.py`
# and neither registered it nor excused it, so `suite-self-test`'s estate check
# ("every test file is run by something, or says why not") was red on the merge
# of that branch. Registered rather than excused, for the reason the section
# above gives — it is a real test and it passes, and an `UNREGISTERED` entry for
# it would be the estate check's own failure mode repeated on purpose.
#
# It is also the CHEAPEST test in this section by an order of magnitude, which
# is why it is here rather than in `check`: it reads `formal/model.py`'s
# `uses_typed_model` flag over `formal/examples/` and prints the table — no
# build, no image, no Lean. Measured 2026-10-03 on this tree under
# `tools/memslot.py --gb 8`, peak read by polling `procrun.tree_usage` every
# 20 ms: **0.033 GB, 0.64 s wall**. `mem='tiny'` from that peak and not from
# the shape. `proofs` rather than `check` to stay with its neighbours; it is
# cheap enough that either is defensible and it is not worth the second argument.
test('formal-typed-flag', [PY, 'test_formal_typed_flag.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_typed_flag.py', 'formal/model', 'formal/type_vocab.py',
            'formal/build.py'],
     desc="the `typed` model flag: one definition, and not vacuous")
# `json`: RFC 8259 on the formal backend, every case computed twice — once
# through `fire.py build --formal` and executed, once through this process's own
# `json` — because a table of digests is a table that is wrong the moment
# someone transposes a character, which is the one mistake a byte-oriented
# module cannot be allowed to make. 10 groups, 31 s, and the largest peak of the
# ten (0.373 GB, still `tiny`).
test('formal-json', [PY, 'test_formal_json.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_json.py', 'formal/hostmods/json.mojo',
            'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='json: RFC 8259 built, run, and diffed against CPython\'s json')
# `pathlib`, and the `PurePosixPath` half of it: a module whose every answer is
# short, which is exactly what makes a table of them dangerous — `name`, `stem`
# and `suffix` differ from each other by one rule each, and a transposed row in
# a table of expected values looks like a pass.
test('formal-pathlib', [PY, 'test_formal_pathlib.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_pathlib.py', 'formal/hostmods/pathlib.mojo',
            'test_formal_json.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='pathlib: the pure half of PurePosixPath, against CPython\'s pathlib')
# A method parameter's field, established by its DECLARED type and nothing else.
# A method's other parameters were never seeded as frame holders, so
# `other.start` in `Slice.__eq__` read a slot nothing had written — and the
# neighbouring case that must STAY refused, a struct's frame where a one-field
# struct is declared, is in the same file because the two are one decision.
test('formal-method-param-field', [PY, 'test_formal_method_param_field.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_method_param_field.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='a method parameter\'s field, from its declared type')
# A frame address at an ARGUMENT position of a comptime-specialized call —
# `f[T](r)` — which is not a method call at all, so none of the receiver-handoff
# family covers it.
#
# **GREEN, and the `expect=` it carried is GONE. Both facts are the same event:
# the marker forgave three cases whose subject was a comptime specialization
# defeating the frame-escape refusals — all three of which assert a REFUSAL —
# and all three refuse again, with the sentences their rows pin, so the count it
# stated stopped being true in KIND rather than in number. That doc is deleted
# with its fix, and so is the DOCS doc filed against it for still reporting three
# reds that had started passing: its subject was a stale transcript INSIDE that
# file, and both things it asked to be changed (this marker, and the transcript)
# had already been changed here.** Since an expect-marked job that PASSES is reported as
# a FAILURE whose text is "it PASSES — drop the marker", every `proofs` run was
# reporting this job red for the right reason and nobody runs `proofs`. The job
# is in `check` below, so the next red is visible in the everyday gate; that
# placement is the half of the fix that keeps it from rotting back.
#
# All three are answered on this tree, each by a case that asserts something
# TRUE rather than by the case being dropped, and the file is 38/38 green —
# measured here, both backends, three runs at 14.8-17.4 s. 38 cases, 16 s,
# 0.05 GB, no Lean (`build --formal --no-prove`), which is the cost shape
# `formal-shlex` (40 s) and `formal-receiver-spelling` (2.8 s) are in `check`
# for:
#
#     $ python3 tools/memslot.py --gb 8 --label rp -- \
#           python3 test_formal_receiver_position.py
#     formal receiver position: PASS=38 FAIL=0
#
#   * a specialized call that hands a RECEIVED frame address back now BUILDS,
#     because the creator of a returned holder is an ancestor of the CALLER —
#     every channel that would let it outlive the creator is still refused, and
#     the case moved to `test_formal_returned_frame.py` as
#     `received_frame_handed_back_through_a_specialized_parameter` (a
#     differential against CPython, both backends, 46/46 green here) because
#     what it adds there is new: a comptime parameter SHIFTS the argument
#     positions, so the hidden trailing word the convention adds has to land
#     after the last of them;
#   * the value-only-callee case stopped being about `origin_of` — that became
#     `FRAME_IDENTITY_CALLS` and `_rewrite_identity_intrinsic_calls` erases it
#     to its operand, so there is no value-only callee in the program and what
#     it does is hand a received frame out of the ENTRY. It is
#     `refuse_a_received_frame_returned_out_of_the_entry`, and the needle is
#     that sentence rather than an edit — which is what §6 item 1 of the doc
#     that recorded the defect asked for;
#   * the dotted specialization stopped at a module-state refusal before
#     reaching the specialization check its needle wanted, which was the
#     "stopped at the wrong check" half. `refuse_a_method_with_parameters_and_
#     no_receiver` and `refuse_a_method_call_on_a_subscripted_receiver` are the
#     two shapes it now answers, and the argument-binding off-by-one that made
#     the first report a false refusal (`Box_run(bx, 0, r)` passes the literal
#     0, which it does not) is fixed in `model.method_declares_receiver`.
#
# None of the three ROWS is in the file any more, so a reader who goes looking
# for them finds the replacements the bullets name. That is also why the doc
# that recorded the defect is deleted rather than left with a Status: a fixed
# bug still listed is indistinguishable from an open one.
#
# What the marker was FOR, and why its absence is not a hole: the defect it
# named was that a construct with no representation BUILDS instead of being
# refused, and the measured symptom of that is a case in this file going from a
# refusal to a differential that disagrees with CPython. `run_diff_case` is what
# catches that, and it is in the file.
test('formal-receiver-position', [PY, 'test_formal_receiver_position.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_receiver_position.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='a frame address at a specialization\'s argument position, refused')
# `io` and `typing`: four numeric constants and one function, which is the
# measurement behind why `typing` is one function — the formal backends ERASE
# annotations, so `from typing import Optional` resolves as soon as the module
# EXISTS and the name need not be in its export table at all.
test('formal-small-hosts', [PY, 'test_formal_small_hosts.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_small_hosts.py', 'test_formal_json.py',
            'formal/hostmods/io.mojo', 'formal/hostmods/typing.mojo',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='io and typing, and the 38 names that must stay absent')
# A comptime SPECIALIZATION, `f[a, b](...)`, on both formal paths. The bracket
# is spelled like a subscript and both backends resolve it by flattening the
# callee to its base NAME, which is where everything that goes wrong here goes
# wrong — so the file also pins the shapes that must stay refused.
#
# The two EMITTERS are in the cache key (`extra`) because every assertion in
# this file is about what `_emit_call` decides, and the recorded PASS is
# replayed on unchanged inputs: a fix that changed only
# `formal/arm64_codegen.py` or `formal/x86_64_codegen.py` left this key
# untouched, so the suite would have reported the pre-fix PASS for a build the
# fix had just changed. Measured, not assumed — the refusals this file pins are
# raised from `_emit_call` in those two files, and `formal/build.py` +
# `formal/model.py` were the only two of the four it named.
test('formal-template-overloads', [PY, 'test_formal_template_overloads.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_template_overloads.py', 'formal/monomorph.py',
            'formal/build.py', 'formal/overloads.py',
            'formal/template_overloads.py'] + FORMAL_BUILD_INPUTS,
     desc='two templates of one name, told apart by their bracket parameters')
test('formal-writable-print', [PY, 'test_formal_writable_print.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_writable_print.py', 'formal/build.py',
            'formal/writable_print.py'] + FORMAL_BUILD_INPUTS,
     desc='print of a struct that writes its own text, on both arches')
test('formal-frame-call-operands', [PY, 'test_formal_frame_call_operands.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_frame_call_operands.py', 'formal/build.py']
           + FORMAL_BUILD_INPUTS,
     desc='a container operation on a call that returns a struct frame')
test('formal-specialization', [PY, 'test_formal_specialization.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_specialization.py', 'formal/arm64_codegen.py',
            'formal/x86_64_codegen.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='f[a, b](...): a specialization, and what must stay refused')
# `#kgen.param.expr<…>`: the family whose meaning is not an MLIR object at all
# but a QUESTION the build can answer. `std/sys/info.mojo` is built out of them
# and 35 of the 46 files in that family are blocked behind the construct.
test('formal-target-queries', [PY, 'test_formal_target_queries.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_target_queries.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='#kgen.param.expr<…>: a build-time question, answered and executed')
# The value model's shapes, measured against CPython rather than pinned. Its
# `global`-write case is the one worth naming here: it was a REFUSAL until the
# batch, and it is a differential case now, because `formal-module-globals` gave
# the name a real `__DATA` slot and the refusal's premise went with it. The case
# carries that measurement and the two commits.
test('formal-value-model', [PY, 'test_formal_value_model.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_value_model.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='the value model\'s shapes, against CPython on both backends')
# The formal half of `pydiff-ratchet`: the whole corpus on both architectures.
# Refusals are allowed; a lost match, or a new wrong answer, is not.
test('formal-pydiff-ratchet', [PY, 'test_pydiff_ratchet.py', '--formal'],
     mem='tiny', deps=['preflight'],
     extra=['test_pydiff_ratchet.py', 'tools/pydiff.py',
            'tools/pydiff_formal_ok.txt', 'exec_budget.py', 'formal/build.py',
            'formal/python_objects.py', 'formal/object_runtime.py',
            'formal/model'] + FORMAL_BUILD_INPUTS + sorted(
         os.path.relpath(p, REPO)
         for p in glob.glob(os.path.join(REPO, 'tools', 'pydiff_corpus', '*', '*.py'))),
     desc='the pydiff corpus on the formal backend: no new wrong answer')
# What the ratchet above gets right through `formal/python_objects.py`, one
# construct at a time, and what that lowering must not take.
test('formal-python-objects', [PY, 'test_formal_python_objects.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_python_objects.py', 'exec_budget.py',
            'formal/build.py', 'formal/python_objects.py',
            'formal/object_runtime.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='refused Python programs built with values that say their kind')
# `enum` and `contextlib`, the two host modules whose whole content is one or two
# names whose answers are CPython's to give. Registered because
# `test_suite.py`'s estate check said so on the merge that brought the file:
# `test_formal_core_hostmods.py` arrived with `work/formal5-hostmods-core` and
# was named by nothing, which is the hole that check exists to close — a suite no
# gate runs cannot rot out either. Beside `formal-json` and `formal-pathlib`
# because it is the same shape (a hostmod differential, every answer computed
# twice, no `prooflib`), and `formal-link-accounting`'s `test_host_tiers` is what
# ties the two together: it requires every written `formal/hostmods/*.mojo` to
# name the test that keeps it honest, and these two were the entries it caught
# unregistered. Measured: 6 groups, 25 s, peak 0.1 GB.
test('formal-core-hostmods', [PY, 'test_formal_core_hostmods.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_core_hostmods.py', 'formal/hostmods/enum.mojo',
            'formal/hostmods/contextlib.mojo', 'formal/hostmods/operator.mojo',
            'formal/hostmods/traceback.mojo', 'formal/hostmods/signal.mojo',
            'formal/hostmods/functools.mojo',
            'formal/build.py',
            'formal/model', 'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='enum and contextlib: S.NAME.value/.name and nullcontext, against CPython')
# An x86-64 MODULE dylib that calls out: it must build, sign, load and RUN.
# Module dylibs are how every cross-module call reaches its definition on this
# backend, so a defect here is a whole class of link failures.
test('formal-x86-dylib', [PY, 'test_formal_x86_64_dylib.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_x86_64_dylib.py', 'formal/macho_linker.py',
            'formal/elf.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='an x86-64 module dylib that calls out, built, signed and run')
# The four ELF pins post-checkin QA found in NO bucket and no spec: each
# file passed when typed by name, but nothing ran it, so a regression in
# formal/elf.py's DT_NEEDED round-trip, the ELF exit_group tail or the
# runtime bind audit landed green -- the same gap the
# formal-x86-cost-baseline registration above describes. Registered
# 2026-12-12 beside formal-x86-dylib, below FORMAL_BUILD_INPUTS so the
# three that drive formal.build's codegen seam can share it (the
# round-trip pin touches only formal/elf.py and its extra says so).
# Measured one run alone under `tools/memcap.py --limit-gb 4` that day
# (peaks in MEASURED_PEAK_GB beside formal-x86-cost-baseline): in-process
# codegen only, no Lean, no toolchain build, so `tiny` and `check` (the
# appends beside gir-builder below) from the measurements. The bind pin
# SKIPs 0/0 on darwin by design -- the ELF runtime is built only on a
# Linux host -- and is registered anyway, so the Linux leg is a gate job
# when it runs there.
test('formal-elf-runtime-bind-wiring', [PY, 'test_formal_elf_runtime_bind_wiring.py'],
     cache=True, mem='tiny',
     extra=['test_formal_elf_runtime_bind_wiring.py',
            'test_formal_elf_runtime_bind.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='ELF runtime wiring end to end in-process: compile_formal(fmt="elf") binds mojo_strlen and lands DT_NEEDED')
test('formal-elf-exit-status', [PY, 'test_formal_elf_exit_status.py'],
     cache=True, mem='tiny',
     extra=['test_formal_elf_exit_status.py', 'formal'] + FORMAL_BUILD_INPUTS,
     desc='ELF exit-status convention: the startup stub feeds main\'s return register to exit_group, per backend')
test('formal-elf-needed-roundtrip', [PY, 'test_formal_elf_needed_roundtrip.py'],
     cache=True, mem='tiny',
     extra=['test_formal_elf_needed_roundtrip.py', 'formal/elf.py',
            'formal/__init__.py'],
     desc='ELF DT_NEEDED writer and reader agree with elf_needed for every emitted image shape')
test('formal-elf-runtime-bind', [PY, 'test_formal_elf_runtime_bind.py'],
     cache=True, mem='tiny',
     extra=['test_formal_elf_runtime_bind.py', 'formal',
            'target_arch.py'] + FORMAL_BUILD_INPUTS,
     desc='ELF runtime bind: a word-shaped mojo_* call builds, binds and lands in DT_NEEDED (SKIPs 0/0 on darwin by design, Linux-only)')
test('formal-elf-runtime-run', [PY, 'test_formal_elf_runtime_run.py'],
     cache=True, mem='tiny',
     extra=['test_formal_elf_runtime_run.py', 'test_formal_elf_runtime_bind.py',
            'test_formal_runtime_manifest_elf.py',
            'formal/elf.py', 'formal/build.py', 'formal/x86_64_decode.py',
            'target_arch.py'] + FORMAL_BUILD_INPUTS,
     desc='ELF runtime execution harness, table-driven (literal + computed scale cases): DT_NEEDED/DT_RUNPATH/PT_INTERP read back from the produced image plus the stub exit_group tail; the loader contract (DT_NEEDED search, SysV/GNU hash resolution, GOT fills, initializers, .rela.plt) executes host-independently on every host; emulated execution runs under Unicorn (SKIPs with no checks when absent); the real-loader execution half is Linux-only (SKIPs on darwin)')

# ── the two the estate check caught on master, 2026-10-02 ──────────────────
# The same check, the same hole, one landing later: `formal/model.py`'s CFG
# dominance fix (`f1ad7dc7`) and the ONE-rule-for-receiver change before it
# (`44e90eec`) each landed with a test file, and neither was registered, so
# `suite-self-test` went red naming exactly these two.
#
# Registered rather than excused, and the deciding number is the cost: 8.5 s
# and 2.8 s, both under 0.1 GB, so neither is anywhere near the "too expensive
# to run a known answer" line that `UNREGISTERED` exists for (the fifteen
# formal suites it already excuses build and RUN images for minutes each).
# `formal-receiver-position`, at 2 s, is the nearest registered neighbour and
# `formal-read-before-store` is the second-cheapest analysis suite in the tree.
#
# `read_before_store` is the more interesting of the two as a unit test: it
# asks the analysis directly and uses CPython as the oracle IN BOTH
# directions — a refusal must be one CPython also makes, and a non-refusal
# must be one CPython does not — so it covers shapes (`try`/`except` with a
# `return` in the `finally`, a `break` out of one arm, a wildcard `match` arm)
# that a build-and-run row would each cost a compiler invocation to reach.
test('formal-read-before-store', [PY, 'test_formal_read_before_store.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_read_before_store.py', 'formal/model'],
     desc='read-before-store dominance, against CPython in both directions')
# `iter_statement_nodes` against the full `iter_nodes`, over the three node
# shapes that hid a store from a walk without `_STATEMENT_CONSTRUCTS`: a class
# nested in a method, an `except` arm, a `match` arm. `struct_receiver_stores`
# reads assignments through the cheap walk, so an assignment it cannot see is a
# field this struct does not have — two real fields share one slot and every
# read of the second returns the first's word. No image, no Lean, no sweep: a
# parse and two walks, 0.08 s. The registration is further down, beside
# `formal-glob`, which arrived with it.

# The field set of a struct, and the ONE store census it is derived from. Four of
# this file's rows are the only place in the tree that asserts the ask COUNT, and
# they were red on all four for a year and a half: they wrapped
# `struct_receiver_stores` around a second `struct_field_names`, which for a
# `parse_module`-prepared struct reads the PUBLISHED merge and asks nothing, so
# the counter saw 0 where it wanted 1. They now count where the derivation runs
# (inside `parse_module`, one per struct whatever the method count) and separately
# assert that every read after it asks nothing — both halves verified to fail when
# the merge stops being published and when the derivation happens twice.
#
# Registered rather than excused, which is `test_suite.py`'s UNREGISTERED row for
# this file getting `_FORMAL_SUITE_REASON` — a reason written for a file that
# builds and RUNS images for minutes per group, and this one does that for its
# last two rows only. 3.7 s and 0.05 GB measured (26 rows, both backends, no
# Lean), which is `formal-read-before-store`'s and `formal-receiver-spelling`'s
# cost shape and the reason both are registered rather than excused. What it
# protects is a frame laid out one slot short: `struct_receiver_stores` missing an
# assignment demotes a real field name, and every read of that slot returns
# another field's word.
#
# It was also the one file in the estate that no gate ran at all while
# the 2026-10-03 build-cost measurement (§3.1, doc in git history) rested on it, because
# `test_suite.py`'s `test_formal_*` FAMILY rule excused it on the cost rule
# ("minutes of real compilation") — a rule made about the file rather than about
# its expensive part, since only two of the 26 rows build. The `module table`
# group is what that document actually leans on: the same source parsed twice
# with and without eight padding functions, asserting every per-struct ask COUNT
# is unchanged, so a derivation that started being asked per function again
# fails rather than merely getting slower.
# `RUNTIME_INPUTS` are in the key because the last two rows build a
# FORMAL image, and a formal image links a per-arch `fire_runtime.o` compiled
# from them (`formal/link.py`'s `get_runtime_object_path`): the x86_64 rows
# were red at the 6ecdfabe gate because the runtime could not compile for
# x86_64 at all (`mojo_half_to_bits(__fp16)`), fixed on master by dbf65dd72's
# `mojo_fp16_param_t` alias — an edit under `runtime/` that broke it again
# must re-run this job rather than replay a recorded PASS. Re-enabled
# 2026-12-11 (ADAPT of work/fix-proof-fix-gate-formal-bracketed-method-field-set:
# the branch's own runtime guard is superseded by dbf65dd72; this job's
# re-enable and cache key are the parts still wanted).
test('formal-bracketed-method-field-set',
     [PY, 'test_formal_bracketed_method_field_set.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_bracketed_method_field_set.py', 'formal/model',
            'formal/build.py', *RUNTIME_INPUTS] + FORMAL_BUILD_INPUTS,
     desc='a struct\'s field set, and the one store census it is derived from')
# Every case is DIFFERENTIAL and each `this` case has a `self` twin that has
# to compute the same thing, which is what stops the file from passing for the
# wrong reason (a build that stopped taking ANY receiver would satisfy "the
# `this` case prints 31" if the two spellings were not compared). It builds
# and runs on both backends, so `FORMAL_BUILD_INPUTS` is in its key.
# `RUNTIME_INPUTS` are in the key for the same reason as the job
# above: every case builds a FORMAL image, and a formal image links a
# per-arch `fire_runtime.o` compiled from them (`formal/link.py`'s
# `get_runtime_object_path`) — the x86_64 rows were red at the 6ecdfabe gate
# because the runtime could not compile for x86_64 at all
# (`mojo_half_to_bits(__fp16)`), fixed on master by dbf65dd72's
# `mojo_fp16_param_t` alias, so an edit under `runtime/` that broke it again
# must re-run this job rather than replay a recorded PASS. Re-enabled
# 2026-12-12: the root cause is fixed on master (pinned by
# `test_runtime_fp16_param_x86_64.py`), the job's cases pass on both
# backends, and the registration here was the only thing still red.
test('formal-receiver-spelling', [PY, 'test_formal_receiver_spelling.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_receiver_spelling.py', 'formal/model',
            'formal/build.py', *RUNTIME_INPUTS] + FORMAL_BUILD_INPUTS,
     desc='a receiver spelled `this`, diffed against a `self` twin and CPython')
# `formal/imports.py`'s `HOST_OWNED_BLOBS` is the one place this tree says what
# the words of another module's pointer MEAN, and it is a declaration rather
# than something derived — `str_alloc` also returns a `malloc`'d block and the
# caller owns every word of that one, so what separates them is who frees the
# words, and a callee's own body does not say. A declaration that drifts from
# the module it describes is worse than none: the refusal it produces would
# refuse a store that is fine, or let one through that the module's `free` then
# walks as a pointer.
#
# So this one is a SOURCE check with no image in it — 30 assertions over
# `formal/hostmods/*.mojo` and the table — and the end-to-end half (the
# contract reaches a manifest, and an importer is refused by name) is
# `formal-os`'s `blob` group, which builds the real `os` dylib. The cheapest
# formal coverage in the tree and one of the two cheapest overall: measured
# 2026-10-03 under `tools/memslot.py --gb 8`, peak read by polling
# `resource.getrusage(RUSAGE_CHILDREN).ru_maxrss` over the same run: **0.036
# GB, 0.63 s wall**. `mem='tiny'` from that peak and not from the shape.
test('formal-blob-contract', [PY, 'test_formal_blob_contract.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_blob_contract.py', 'formal/imports.py',
            'formal/hostmods/os/__init__.mojo'],
     desc="HOST_OWNED_BLOBS is checked against the hostmods' own source")
# The two the `work/formal12-hostmods-subprocess` merge brought in, both of which
# that branch listed in `test_suite.py`'s `UNREGISTERED` with the note that the
# registering commit is the one that deletes the excuse. Registered rather than
# excused for the reason every other host-module suite here is: they build and
# RUN a formal image per group on BOTH architectures and diff every answer
# against this interpreter's own module, which is the coverage that catches a
# mirror drifting, and the deciding number is the cost.
#
# Measured 2026-10-03 one at a time under `tools/memslot.py --gb 8`, arm64 host,
# peak read by polling `resource.getrusage(RUSAGE_CHILDREN).ru_maxrss` over the
# same run: `formal-tempfile` **0.051 GB, 35.8 s** (7 groups, 128 differential
# cases), `formal-textwrap` **0.050 GB, 15.8 s** (4 groups). Both are the cost
# class of `formal-core-hostmods` (25 s, 0.1 GB) and `formal-pathlib` (15 s,
# 0.08 GB), which are both registered, so `tiny` is from the measurement.
test('formal-tempfile', [PY, 'test_formal_tempfile.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_tempfile.py', 'formal/hostmods/tempfile.mojo',
            'formal/hostmods/os/_syscalls.mojo', 'formal/hostmods/os/path',
            'formal/hostmods/shutil.mojo'] + FORMAL_BUILD_INPUTS,
     desc="tempfile's directory half, diffed against CPython on both backends")
test('formal-textwrap', [PY, 'test_formal_textwrap.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_textwrap.py', 'formal/hostmods/textwrap.mojo',
            'formal/hostmods/os/_syscalls.mojo'] + FORMAL_BUILD_INPUTS,
     desc="textwrap's dedent and indent, diffed against CPython on both backends")
# The proof-breadth census instrument: `tools/formal_proof_breadth.py` takes
# 60 functions from this repository's own `*.py` through
# `compile_formal(prove=True, …)` on both architectures and reads Lean's verdict.
# So what is registered here is the check that those numbers stay COMPARABLE
# across runs — the 60 identifiers are a function of the tree rather than of the
# clock, every emitted program is a closed module that reads nothing it does not
# define, and three programs with known verdicts classify into the classes the
# census table depends on.
#
# That is 7 tests and NO Lean run, which is the point: the census's own
# Lean-dependent numbers are its ledger's business and the instrument is cheap
# and always available, so it can be checked on every change to itself.
# Measured 2026-10-03 on the merged tree under `tools/memslot.py --gb 8`, peak
# by `resource.getrusage(RUSAGE_CHILDREN).ru_maxrss`: **0.135 GB, 7.9 s**.
# `mem='tiny'` from that peak, and it is a `module`-class workload in the sense
# that matters here — 22 of the 60 items compile formal images — which is why
# `FORMAL_BUILD_INPUTS` is in its key: an edit under `mojo/` changes what it
# observes.
test('formal-proof-breadth-tool', [PY, 'test_formal_proof_breadth.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_proof_breadth.py', 'tools/formal_proof_breadth.py',
            'lib/ProofLib.lean'] + FORMAL_BUILD_INPUTS,
     desc='the proof-breadth census instrument: deterministic, closed, honest')
# ── the proof REGRESSION ratchet, and the instrument behind it ───────────────
# Two registrations because they are two different questions, and the split is
# `formal-proof-breadth-tool`'s above for the same reason: what a job MEASURES
# and what keeps the measurement honest are not the same job, and folding them
# together would make the cheap one pay for the expensive one.
#
# `formal-proof-census` is the ratchet. `tools/formal_proof_census.py` runs
# every `formal/examples/*.mojo` through `formal.build.compile_formal(prove=True,
# check=True)` — the call `fire.py build --formal` makes — through
# `formal/lean.py::run_lean`'s bounds, and compares the result against the
# committed `tools/formal_proof_census_baseline.json`, failing when an example's
# status gets worse, a `sorry` or an admitted contract appears, or a proof costs
# more than twice what it cost. It exists because that RECORD did not exist:
# `formal` (test_formal.py) prints today's pass/fail against a hand-maintained
# `EXPECTED_FAILURES` dict and throws the rest away, so a proof that got five
# times slower, or started admitting holes, or started needing 3 GB, leaves the
# suite green; measurements are recorded in committed ledgers.
#
# Why it is a separate job from `formal` and not folded into it: `formal` runs
# `fire.py` as a subprocess and learns a boolean per example, this one keeps the
# per-example record, and the two have different costs (`formal` is 52 subprocess
# launches plus Lean; this is one process plus a comparison). Its own cost is
# dominated by the same Lean work `formal` already pays for, and on a warm
# verdict cache — which is the state every repeat run of this repo is in, since
# `formal/lean.py` publishes verdicts content-addressed on the proof's bytes —
# the Lean half is ~0.1 s per example and the whole job is the codegen.
#
# `-j 1` on purpose (`tools/formal_proof_census.py`'s own default, and the tool
# reads no `-j` from the suite): this is a TIMING measurement, and it gates on
# CPU seconds rather than wall for that reason. `mem='small'` from the peak
# measured with Lean ACTUALLY elaborating (a `--remeasure` pass, below), which is
# the state a cold tree or a changed generator puts this job in; the warm number
# is far smaller and is stated in the comment at the registration.
#
# `formal-proof-census-tool` is `test_formal_proof_census.py`: 46 assertions, no
# Lean, no build — the corpus is the whole directory and sorted, the rank order
# is the documented one, an unmeasured time is never compared and never zero, a
# changed example is never compared against its old row, the three check
# outcomes classify apart, and the COMMITTED baseline is honest about all of it
# (every example has a row, every status is one the tool has, no row claims a
# zero-second proof, every timing names the date it was taken, and at least one
# carries a real measured time so the 2x gate is not inert). That last one is the
# check that keeps a hand-edited baseline from being a green light.
#
# `deps=['preflight', 'prooflib']`: one assertion,
# `test_library_state_agrees_with_the_question_it_asks`, asks the same
# library-state question the census above asks — it requires every
# `formal/lean.py::LIBRARY_MODULES` key (all six of them) to have a
# `lib/*.olean`, which is what says a cache report is not reporting about a
# missing library — so the job must not start before the shared library build
# when a parallel `proofs` bucket runs it beside `formal-proof-census`. It went
# unnoticed because a warm tree already has the library: this job's own work
# stays Lean-free and the dep only orders it behind the one build every proof
# job shares.
# `timeout` raised 3600 -> 7200 on 2026-10-05, and the arithmetic is the
# reason: `formal/examples` grew from 52 programs to 93, and the census is `-j 1`
# by design (it gates on whole-tree CPU seconds, which is a per-example cost, so
# `-j 1` is about the WALL CLOCK of a cold run rather than about the
# measurement).  Measured over the 42 new examples on that day: 1 033 s of Lean
# CPU and 1 274 s of wall at `-j 1` on a box at load 10-14, of which the 19
# refusals cost nothing (no Lean run at all) and the rest ran 21.4-177.5 s each.
# So the cold-cache cost of the corpus is now roughly double what 3600 s was
# sized for, and a timeout that fires is a job killed for having done nothing
# wrong -- `CLAUDE.md`'s rule about bounds.  The per-example cost did NOT grow:
# the new rows are 1.65-2.35 GB and 21-60 s each, inside the band the
# registration above already states, and the two that were not (806 s / 2.2 GB
# and 4.2 GB) are documented and NOT in the corpus.
test('formal-proof-census', [PY, 'tools/formal_proof_census.py'],
     mem='small', timeout=7200, deps=['preflight', 'prooflib'],
     memwhy='4.40 GB is LEAN, not this job: it is one elaboration of '
            '`formal/examples/sqsum.mojo` (4552 lines, 505 native_decide '
            'sites) under `formal/lean.py`\'s own `LEAN_MEMORY_MB = 6144`, '
            'whose docstring argues that the project\'s 4 GB line cannot be '
            'enforced by capping Lean — measured there, at `-M 4096` the '
            '`lib/ProofLib.lean` build fails with "(kernel) excessive memory '
            'consumption" and peaks at 7.8 GB. The census\'s own process is '
            '0.14 GB on a warm verdict cache and its Python half never exceeds '
            'that. The debt is real and it is filed against the checker: see ' +
            MEM_DEBT_DOC + ' and `formal/lean.py`\'s measurements for every '
            'example in `lib/`.',
     extra=['tools/formal_proof_census.py',
            'tools/formal_proof_census_baseline.json',
            'test_formal_proof_census.py', 'formal/lean.py', 'formal/build.py',
            'formal/admitted.py', 'formal/model', 'formal/imports.py',
            'formal/arm64.py', 'formal/arm64_proof_gen.py',
            'formal/macho_linker.py', 'formal/macho.py', 'formal/elf.py',
            'formal/type_vocab.py', 'lib/ProofLib.lean', 'lib/Refine.lean',
            'lib/X86.lean', 'lib/work.lean', 'lib/Contracts.lean',
            'lib/IEEE754.lean'] + FORMAL_BUILD_INPUTS,
     # `formal/examples/*.mojo` is in the key and not decoration: this job's
     # subject IS those 52 files, and an example added, edited or deleted is the
     # difference between "52 of 52 verdicts" and a count of 51.
     extraglob=['formal/examples/*.mojo'],
     desc='every formal/examples proof against its recorded state: a worse '
          'status, a new hole, or a 2x slower proof fails')
test('formal-proof-census-tool', [PY, 'test_formal_proof_census.py'],
     mem='tiny', deps=['preflight', 'prooflib'],
     extra=['test_formal_proof_census.py', 'tools/formal_proof_census.py',
            'tools/formal_proof_census_baseline.json', 'formal/admitted.py',
            'formal/lean.py'],
     desc='the proof-regression ratchet: ranked statuses, no phantom timings, '
          'an honest committed baseline')
# `doc/ABI.md` §Generics on the formal path: a module declaring only
# `struct Pair[T]` has no boundary symbol, and each INSTANTIATION is one. The
# estate check named this file on `work/formal15-generic-monomorph`, and it is
# in `proofs` rather than `check` for the same reason as its neighbours
# `formal-specialization` and `formal-receiver-spelling` — it BUILDS and EXECUTES
# a multi-module program per case, on both backends, and the differential that
# makes it worth anything is against CPython running the same text. 9 s and
# 0.1 GB measured; `tiny` releases 4 GB of the machine's budget.
test('formal-monomorph', [PY, 'test_formal_monomorph.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_monomorph.py', 'formal/monomorph.py',
            'formal/imports.py', 'formal/build.py', 'formal/model',
            'monomorphize.py', 'elaborate.py', 'reflect.py'] + FORMAL_BUILD_INPUTS,
     desc="a generic's instantiations are its boundary symbols, differentially")

# Integer `SIMD[D, n]` values (a tuple of lanes) and the per-shape instantiation
# of a `SIMD[_, _]` method, including the stdlib's Fnv1a, built and run on both
# backends against CPython.
test('formal-simd-vectors', [PY, 'test_formal_simd_vectors.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_simd_vectors.py', 'formal/simd_vectors.py',
            'formal/monomorph.py', 'formal/imports.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='vector lanes and SIMD[_, _] instantiation, differentially')

# An operation on a struct is a call of its method: every operator and truth test,
# local and imported, one field and several, on both backends against CPython.
test('formal-operators', [PY, 'test_formal_operators.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_operators.py', 'formal/operators.py', 'formal/paths.py',
            'formal/module_variables.py', 'formal/told_tests.py',
            'formal/truth_only.py', 'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc="an operator on a struct calls the struct's method or is refused")

# Equal strings are one dict key or set element wherever each was made, and a
# number is never read as a string: against CPython, on both backends.
test('formal-key-text', [PY, 'test_formal_key_text.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_key_text.py', 'test_formal_operators.py',
            'formal/key_text.py', 'formal/true_division.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='string keys and elements compare by text')

# A container's block is in the frame of the call that makes it, and a module
# variable or a library's caller holds it for longer.
test('formal-reserved-register', [PY, 'test_formal_reserved_register.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_reserved_register.py', 'formal/arm64_codegen.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='no arm64 instruction names x18, which macOS clears')

test('formal-kept-blocks', [PY, 'test_formal_kept_blocks.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_kept_blocks.py', 'test_formal_operators.py',
            'formal/kept_blocks.py', 'formal/true_division.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='a container outlives the call that makes it where it is kept')

test('formal-printed-kinds', [PY, 'test_formal_printed_kinds.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_printed_kinds.py', 'test_formal_operators.py',
            'formal/printed_kinds.py', 'formal/text_items.py',
            'formal/true_division.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='print writes a bool, a string and None as CPython does')

test('formal-python-containers', [PY, 'test_formal_python_containers.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_python_containers.py', 'test_formal_operators.py',
            'formal/spelled_out.py', 'formal/shown_containers.py',
            'formal/dict_walks.py', 'formal/list_methods.py', 'formal/module_variables.py',
            'formal/true_division.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='lists and dicts of Python programs: enumerate, items, append, sorted, print')

test('formal-one-source', [PY, 'test_formal_one_source.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_one_source.py', 'test_formal_operators.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='Python programs with imports or operator methods, compiled as one file')

test('formal-object-libraries', [PY, 'test_formal_object_libraries.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_object_libraries.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='Python programs that import collections, math, random or itertools')

test('formal-library-modules', [PY, 'test_formal_library_modules.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_library_modules.py',
            'test_formal_object_libraries.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='Python programs that import heapq, bisect, time, json, re or abc, '
          'and the texts of these modules against CPython')

test('formal-last-words', [PY, 'test_formal_last_words.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_last_words.py', 'formal/build.py',
            'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='The last line on stderr of a Python program that ends with an error, '
          'and the text of floats')

test('formal-text-values', [PY, 'test_formal_text_values.py'],
     mem='tiny', deps=['preflight'],
     extra=['test_formal_text_values.py', 'test_formal_operators.py',
            'formal/text_values.py', 'formal/text_items.py',
            'formal/spelled_out.py', 'formal/dict_walks.py',
            'formal/true_division.py',
            'formal/build.py', 'formal/model'] + FORMAL_BUILD_INPUTS,
     desc='strings Python programs compose: str(n), f-string values, characters')

# `Optional[T]`'s NICHE representation — `formal/model.py`'s
# `optional_none_word`, which is what makes `None` a word rather than an absence,
# and `formal/build.py`'s `apply_optional_none_representation`, which is where
# the obligation becomes real on a read.  `proofs` rather than `check` on what it
# is ABOUT, for `formal-monomorph`'s reason: it builds and executes a formal
# image per case on both architectures.
#
# Registered here rather than left in `test_suite.py`'s `UNREGISTERED`, where the
# branch that wrote it put it because THAT branch's task said not to touch the
# registry — and the entry said so itself, with this row as its next step.  A
# declared test is a test no gate runs, and this one is 22 cases x 2 backends of
# build-and-run against CPython plus the niche table's own properties and a
# cross-read of `lib/ProofLib.lean`'s `optionalNoneWord` as failures.
# Measured 2026-10-04 under `tools/memslot.py --gb 8`: 11.4-13.0 s, 0.1 GB peak.
test('formal-optional', [PY, 'test_formal_optional.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_optional.py', 'formal/model', 'formal/build.py',
            'formal/arm64_codegen.py', 'formal/x86_64_codegen.py',
            'lib/ProofLib.lean'] + FORMAL_BUILD_INPUTS,
     desc="Optional[T]'s niche: truthiness, unwrap and the calls that refuse")

# ── the five the estate check named on the formal6 merge, 2026-10-03 ─────────
# The same check, the same hole, and the largest it has named at once: the eleven
# branches that merge brought in landed five test FILES
# (`test_formal_{admitted,fcntl,math,shutil,stat}.py`) with no registration and
# no entry in `UNREGISTERED`, so `suite-self-test` — registered in `check`,
# `gate` and `smoke`, and re-run for a change to ANY `**/test_*.py` — went red
# naming exactly those five and nothing else. The transcript and the reasoning
# are the two sections above; this paragraph is the receipt, for the same reason
# theirs is: a check that fires is worth a receipt, because "registered, not
# excused" is a decision somebody has to be able to audit later.
#
# Registered, not excused, and the deciding number is cost again. 7.0 s, 10.4 s,
# 10.5 s, 18.7 s and 34.5 s at 0.07-0.13 GB, against the line `UNREGISTERED`
# exists for ("minutes per job", and the formal suites it already excuses are
# minutes each). The nearest registered neighbour for the shape is
# `formal-core-hostmods` at 25 s, which is in `proofs` only, and these are the
# same kind of thing: a host module's ANSWERS, each computed twice — once
# through `fire.py build --formal` and executed, once through this process's own
# CPython — so `formal/build.py` is in the key and `FORMAL_BUILD_INPUTS` with it.
#
# `test_formal_dylib.py` and `test_formal_json.py` are in three of these keys
# because the file IMPORTS them (`run_fire`/`check`, and `Failure`), so a change
# to either changes what these observe; naming the import is the whole of the
# "one failure type, not two" discipline those two files' headers argue for.
test('formal-admitted', [PY, 'test_formal_admitted.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_admitted.py', 'test_formal_dylib.py',
            'test_formal_json.py',
            # The ratchet walks EVERY `formal/hostmods/` module for its count, so
            # the whole tree is this test's subject and a directory is the only
            # honest key: a named file would be a list that rots on the next
            # module. 14 contracts across 4 modules, 14 counted `sorry`.
            'formal'] + FORMAL_BUILD_INPUTS,
     desc='the ADMITTED host-contract ratchet, and everything not admitted')
# Registered rather than excused, and the measurement is why (2026-10-04, one
# at a time under `tools/memslot.py --gb 8`, arm64 host):
#
#   formal-field-walk   0.05 s, <0.05 GB   exit 0
#   formal-glob        31.8 s,  0.1 GB    `PASS=6 FAIL=0 (backends: arm64, x86_64)`
#
# Both arrived with master's formal20 batches and were in neither a bucket nor
# `UNREGISTERED`, which is what `test_suite.py`'s estate check reports — a FAIL
# on a test that is in `check`, so the tree was red in the everyday loop. The
# check asks for a declaration, and an excuse is the wrong one at this price:
# `formal-field-walk` is the cheapest test in the formal tier and pins
# `iter_statement_nodes` against the full walk, which is the difference between
# a field this struct has and two real fields sharing one slot.
#
# `proofs` rather than `check` for `formal-glob` because of what it is ABOUT,
# for `formal-tempfile`'s reason above: every group that builds an image builds
# it on BOTH backends, and 31.8 s is a third of a minute of two machines per
# gate. `formal-field-walk` builds nothing, so `check` is where it belongs —
# and it is in `proofs` too, so the bucket is the whole formal picture.
test('formal-field-walk', [PY, 'test_formal_field_walk.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_field_walk.py', 'formal/model',
            'formal/imports.py', 'formal/build.py',
            'tools/formal_field_walk_differential.py'] + FORMAL_BUILD_INPUTS,
     desc='iter_statement_nodes against the full walk, 61 statement shapes')
# The host-import WALL's READERS, not its numbers. `tools/formal_host_import_wall.py`
# was promoted out of scratch by `work/formal27-6` and three bug docs had already
# described it in prose, which is the shape a measurement's readers drift in: an
# `ast`-based walk calls `traceback` a 38-file row where the backend says 0, and
# a "could not be read" that returns `[]` reads as "imports nothing". So what is
# pinned is the SET OF READERS — `imported_modules` really wants the node classes,
# an unreadable file is `None`, `--unmodelled` is the before/after instrument,
# `alone` means the only wall and not the first found. The numbers themselves are
# deliberately NOT pinned; a snapshot of one is red within a week and means
# nothing when it goes green.
#
# Registered rather than excused: 17 cases, 0.36 s, peak 0.0 GB, no build and no
# Lean (`test_formal_host_import_wall.py`'s own docstring says so), so it is in
# `check` for the `formal-field-walk` reason — at this price an excuse is the
# wrong answer — and in `proofs` so the formal bucket is the whole picture.
test('formal-host-import-wall', [PY, 'test_formal_host_import_wall.py'],
     mem='tiny',
     deps=['preflight'],
     extra=['test_formal_host_import_wall.py', 'formal/imports.py',
            'tools/formal_host_import_wall.py',
            'tools/formal_sweep_causes.py'] + FORMAL_BUILD_INPUTS,
     desc='the host-import wall tool: which readers it asks, not its numbers')
# The measurement behind `formal-host-import-wall`: the shape that separates
# each reader, pinned on synthetic sources rather than on the live sweep.
# 10 s, 0.2 GB peak, `tiny`; in `check` because it is the same area and a
# red here was the root cause of the dead-import / importlib.util row bugs.
test('formal-host-import-shapes', [PY, 'test_formal_host_import_shapes.py'],
     mem='tiny',
     deps=['preflight'],
     extra=['test_formal_host_import_shapes.py', 'tools/formal_host_import_shapes.py',
            'tools/formal_host_import_wall.py',
            'formal/imports.py', 'tools/formal_sweep_causes.py'] + FORMAL_BUILD_INPUTS,
     desc='the host-import shapes instrument: which shapes each reader maps to')
# The other file the same estate check named on the same day, registered on
# the same reasoning rather than excused: seven assertions that a per-STRUCT
# predicate (`struct_is_framed`, `struct_is_one_field`, `struct_field_names`) is
# not asked once per FUNCTION — the shape 43 508 redundant derivations on
# `myinterpreter.py` measured, and the two surviving per-function askers the fix
# left behind are what this pins. 0.96 s, no build, no Lean, so `check`.
#
# `cache=True` is right HERE and wrong for most of the formal suite: this job
# has no build, no Lean and no artifact, so its inputs are its `extra` list and
# nothing else, and at 0.96 s re-running it every gate buys nothing. The `extra`
# names the two modules whose tables are under test plus the parser inputs,
# because the check counts asks made BY `formal/build.py` while it parses
# `myinterpreter.py` — an edit to any of them must not replay a recorded PASS.
test('formal-per-struct-asks', [PY, 'test_formal_per_struct_asks.py'],
     mem='tiny', cache=True,
     deps=['preflight'],
     extra=['test_formal_per_struct_asks.py', 'formal/model',
            'formal/build.py'] + FORMAL_BUILD_INPUTS,
     desc='a per-struct predicate is asked once per struct, not once per function')
# `glob`, differential against CPython's own. Registered rather than excused
# twice over: this name was registered by two commits that each registered two
# test files nobody had registered before (5b2e62c3 and 574d9135), and because
# `test()` stores into a dict the FIRST call was dead code — a `Spec` computed
# and thrown away, and a `desc` in the registry that was whichever landed last.
# `test_suite.py::test_no_test_name_is_registered_twice` is what makes that
# visible now; this is the row that survives, and it is the later one, so
# nothing about any run changed when the earlier was deleted.
test('formal-fcntl', [PY, 'test_formal_fcntl.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_fcntl.py', 'test_formal_dylib.py',
            'formal/hostmods/fcntl.mojo',
            'formal/hostmods/os/_syscalls.mojo',   # `fs_open_ro`, `fs_close`
            'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='fcntl: flock(2) and CPython\'s whole constant surface, both backends')
test('formal-math', [PY, 'test_formal_math.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_math.py', 'test_formal_dylib.py',
            'formal/hostmods/math.mojo', 'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='math: the integer-valued surface, against CPython on both backends')
test('formal-shutil', [PY, 'test_formal_shutil.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_shutil.py', 'test_formal_dylib.py',
            'formal/hostmods/shutil.mojo',
            'formal/hostmods/os/_syscalls.mojo',   # the 8 fs_* it calls
            'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='shutil: copy, move, rmtree, copytree and which, over the real filesystem')
test('formal-stat', [PY, 'test_formal_stat.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_stat.py', 'formal/hostmods/stat.mojo',
            'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='stat: the mode vocabulary, all 65547 modes against CPython')
# `glob`, differential against CPython's own, over a fixture tree this file
# builds itself (dots, a symlink to a file, a DANGLING one, magic in every
# position) because `glob`'s rules are about names that are not there in an
# ordinary directory. The lists are compared IN ORDER and not sorted: both sides
# walk `os.scandir`, so the orders are the same order, and a module that
# answered the right paths in a different order is a different program from the
# one CPython runs.
#
# Registered rather than excused, and `proofs` rather than `check`, on
# `formal-shutil`'s reasoning: an image per group, executed on both backends,
# against CPython. 40.7 s and 0.07 GB measured, which is `formal-shutil`'s cost
# class (34.5 s) rather than `formal-sys`'s (6.9 s, in both buckets).
test('formal-glob', [PY, 'test_formal_glob.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_glob.py', 'formal/hostmods/glob.mojo',
            'test_formal_dylib.py', 'formal/hostmods/os/__init__.mojo',
            'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='glob: has_magic, hidden files, symlinks and escapes, against CPython')

# `shlex.quote` is the row `tools/formal_sweep_causes.py --host` ranks next
# after `glob`, and it is ONE file (`tools/suite.py` itself spells `shlex.quote`
# three times and builds a shell line out of the answer) — so the win is that
# the row is CLOSED, not that it is large.  Which is why its corpus is weighted
# towards the shapes where a wrong `quote` is EXPLOITABLE rather than visible: a
# space, a semicolon, a dollar, a backtick, a quote of each kind and a byte above
# 0x7F, plus the empty string (which is `''`, not `""` — a difference every
# transcription gets wrong, and a syntax error on a shell command line).
#
# `check` rather than `proofs` on the one fact that decides it: this file runs
# NO Lean, so nothing here waits on the 27 MB library build, and a host module
# nothing runs is the coverage hole `test_suite.py`'s own estate check names.
# Measured 2026-10-04 one at a time under `tools/memslot.py --gb 8`: 5 groups,
# 122 + 1020 answers against CPython and 61 re-splits by CPython's own
# `shlex.split`, both backends, 0.1 GB peak.
test('formal-shlex', [PY, 'test_formal_shlex.py'], mem='tiny',
     deps=['preflight'],
     extra=['test_formal_shlex.py', 'test_formal_dylib.py',
            'formal/hostmods/shlex.mojo', 'formal/build.py', 'formal/model',
            'formal/imports.py'] + FORMAL_BUILD_INPUTS,
     desc='shlex.quote against CPython, both backends, 5 groups')

# ── not the compiler: the CPU reference the Metal path is checked against ───
# `test_llm/` is a self-contained sub-project: a ~1M-parameter linear-attention
# character model in pure Python, with hand-written Metal kernels and a bench C
# program beside it, and it is what `mojo/middle/metal_ops.py`,
# `mojo/backend_gimple/device_glue.py` and `doc/GPU_OFFLOAD_PLAN.html` all cite
# as the reference their generated kernels are compared against. So it belongs
# to the tree, and `test_llm.py` is a `unittest` suite over it that nothing ran.
#
# `-m unittest <path>` rather than `python3 test_llm.py`, and the difference is
# the whole registration: the file's own `main()` TRAINS the full model and
# prints samples, which is a benchmark, not a test. Naming the path rather than
# the module name also keeps it visible to the estate check, which reads the
# `.py` in a spec's `cmd`.
#
# `check` and not `proofs`: it needs no compiler at all, so it has no business
# in the formal bucket, and 14.3 s of CPython arithmetic beside the GPU work is
# what the everyday bucket is for. 31 cases, 0.07 GB, no `deps` because nothing
# here reads a build artifact.
test('llm-reference', [PY, '-m', 'unittest', 'test_llm/test_llm.py'],
     mem='tiny', extra=['test_llm/test_llm.py'],
     desc='the pure-Python linear-attention reference model: 31 unittest cases')

# ── the A/B sweep: Make's own job server, so driver='make' ─────────────────
# Every `make` step names a class, and that is a RULE rather than a fact about
# these four: a make target's command line is not in the registry, so nothing
# can check what it runs, and `ab-clean` here is `rm -rf` while `bside` is 779
# real compiles. A `make` spec that names nothing is a spec whose ceiling
# nobody chose, so test_suite.py's coverage check refuses it.
test('ab-clean', ['ab-clean'], driver='make', mem='small',
     desc='drop aside/ bside/ ab.mk and the per-file locks')
# `program` for the AGGREGATE, and it stays there: each of these is a `make
# -j<N>` over the ~779-file corpus, and the total across N concurrent per-file
# compiles is what a ceiling on a `make` tree can see. The per-PROCESS bound is
# the one that matches "no compiler process may exceed 50 GB", and it is applied
# where the process is started: `tools/ab_run_one.py` wraps every single file's
# compile in memcap at `module` (24 GB). That per-file cap is deliberately NOT
# the fanouts' class — the two bound different things (one process vs one job's
# whole width), and giving them the same number was how `module` ended up
# meaning "24 GB, per process" and "24 GB, whole job" at once.
#
# UNMEASURED, so the ratchet does not touch them, and they are over the 4 GB
# line for that reason alone: a 779-file sweep has never been in a `gate` with
# the peak table, and one measurement of it would replace both numbers.
test('ab-aside', ['aside'], driver='make', mem='program', deps=['ab-clean'],
     memwhy='unmeasured: the 779-file A/B sweep has never run in a gate that '
            'records peaks, so the aggregate class is the standing guess (the '
            'per-file cap lives in tools/ab_run_one.py, which is a per-process '
            'bound, not this one). Over the 4 GB line because we do not know — '
            'see ' + MEM_DEBT_DOC,
     desc='per-file python-reference dumps for the whole A/B corpus')
test('ab-bside', ['bside'], driver='make', mem='program', deps=['ab-aside'],
     memwhy='unmeasured, for ab-aside\'s reason; also the one job that runs '
            '`mojoc`\'s recipe inside its own tree (`bside: ... mojoc ...`), '
            'so its class has to be at least `mojoc`\'s or that recipe takes a '
            'second reservation inside a tree the first one accounts for and '
            'the job deadlocks. See ' + MEM_DEBT_DOC,
     desc='per-file native dumps for the whole A/B corpus')
test('ab-compare', [PY, 'tools/ab_compare.py'], deps=['ab-bside'],
     desc='diff the two sides, print only the failures')

# ── Named buckets ───────────────────────────────────────────────────────────
# A bucket is a name for "a set of tests worth running together", and nothing
# more. A bucket may list other buckets, and expansion is transitive with each
# test scheduled exactly once per run — so `make gate`, which contains both
# `selfhost` and `bootstrap`, runs `mojoc` and `native-dumpfull` once, not
# twice, and there is no second copy of any test's name to keep in sync.
# Test files the estate check found unregistered (2026-11-10): each one runs in `check`.
test('ambiguous-import-diagnostic', [PY, 'test_ambiguous_import_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('attr-error-messages', [PY, 'test_attr_error_messages.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('backtick-import-literals', [PY, 'test_backtick_import_literals.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('bootstrap-hotspots', [PY, 'test_bootstrap_hotspots.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('bootstrap-dylib-toy', [PY, 'test_bootstrap_dylib.py'], mem='tiny',
     desc='tools/bootstrap_dylib.py on a toy closure: walk, verdicts, report, exit status')
# The SECOND bootstrap (`make bootstrap-dylib`, bucket `bootstrap-dylib`; in neither
# `check` nor `gate`): every module of fire.py's closure built as its own dylib, the
# entry linked against them (stage A), then stage A used to build/dump the closure
# again and every module compared with the python-driven reference. Two phases, the
# second depending on the first because it reads build/bootstrap_dylib/stageA/mojo.
test('bootstrap-dylib-build', [PY, 'tools/bootstrap_dylib.py', 'build'],
     driver='mem', mem='module', timeout=7200,
     memwhy='measured 11.9 GB peak (2026-12-11, memcap over the process tree, 6 parallel '
            'module builds + the stage-A link of the whole closure, 26 min); `small` (8) '
            'would RESOURCE. See ' + MEM_DEBT_DOC,
     desc='bootstrap-dylib phase 1: 93 per-module dylibs + stage-A link (python-driven)')
test('bootstrap-dylib-use', [PY, 'tools/bootstrap_dylib.py', 'use'],
     driver='mem', mem='module', timeout=7200, deps=['bootstrap-dylib-build'],
     memwhy='measured 9.7 GB peak (2026-12-11, 6 parallel dumps by the python reference '
            'plus 6 by the stage-A binary); `small` (8) would RESOURCE. See ' + MEM_DEBT_DOC,
     expect='93 of 93: the stage-A binary (python-driven dylib build) cannot yet dump or build: '
            'every module reports ERROR against the reference (dyld-level crash after the .tok/.ast '
            'dumps; stage-A `build` dies with AttributeError: modules). The per-module report '
            'is the product; see build/bootstrap_dylib/report.json',
     desc='bootstrap-dylib phase 2: stage A builds stage B; per-module ref/A/B comparison')
test('compile-linked-result', [PY, 'test_compile_linked_result.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('comptime-assert-diagnostic', [PY, 'test_comptime_assert_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('comptime-dtype-diagnostic', [PY, 'test_comptime_dtype_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('constrained-diagnostic', [PY, 'test_constrained_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('dict-none-key', [PY, 'test_dict_none_key.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('floatliteral-special', [PY, 'test_floatliteral_special.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('foreign-callable-lambda-default', [PY, 'test_foreign_callable_lambda_default.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('implicit-string-concat', [PY, 'test_implicit_string_concat.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('import-missing-module-diagnostic', [PY, 'test_import_missing_module_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('lexer-double-slash-operator', [PY, 'test_lexer_double_slash_operator.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('linked-list-link-symbols', [PY, 'test_linked_list_link_symbols.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('linked-list-prepend-insert', [PY, 'test_linked_list_prepend_insert.py'], mem='tiny',
     desc='LinkedList prepend/insert for Int, a struct and a one-letter struct')
test('linked-list-struct-element-step4', [PY, 'test_linked_list_struct_element_step4.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('linked-list-struct-element-step4b', [PY, 'test_linked_list_struct_element_step4b.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('linked-list-struct-element-step4c', [PY, 'test_linked_list_struct_element_step4c.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('module-loader-stdlib', [PY, 'test_module_loader_stdlib.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('mro', [PY, 'test_mro.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
# `ParityBuildFailureIsClassifiedByLayer`'s control case builds one source with
# the OTHER backend and requires that build to SUCCEED, which is what makes it
# an oracle for the classification. The job reddened at the 6ecdfabe gate
# because the x86_64 `fire_runtime.c` did not compile on that tree at all
# (`__fp16` in parameter position, fixed by dbf65dd72's `mojo_fp16_param_t`),
# so the control reported "both backends refused" instead — a runtime red, not
# this test's subject. Re-enabled 2026-12-12 with that cause fixed and pinned
# by `test_runtime_fp16_param_x86_64.py`.
test('out-param-return-type-diagnostic', [PY, 'test_out_param_return_type_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('parser-param-for', [PY, 'test_parser_param_for.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('python315-free-threaded-abi', [PY, 'test_python315_free_threaded_abi.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('python315-frozendict', [PY, 'test_python315_frozendict.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('python315-sentinel', [PY, 'test_python315_sentinel.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('qualified-member-no-leak', [PY, 'test_qualified_member_no_leak.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('reg-formal-ast-bridge-two-arg', [PY, 'test_reg_formal_ast_bridge_two_arg.py'], mem='module',
     memwhy='2026-11-29: the gate measured 8.0 GB peak against the `small` (8) '
            'ceiling and memcap killed it (RESOURCE). The footprint is a Lean '
            'proof, and it grows with the proof census, so `module` (24) is '
            'the class that holds it at 3x. Earlier readings: 4.1 GB '
            '(killed at `tiny`), 5.6 GB floor on a failed re-run. See '
            + MEM_DEBT_DOC,
     desc='registered by the estate audit (every test file runs)')
test('selfhost-debug-flag', [PY, 'test_selfhost_debug_flag.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('selfhost-moduleloader-method-symbols', [PY, 'test_codegen_selfhost_moduleloader_method_symbols.py'],
     mem='tiny',
     desc='the self-host closure qualifies ModuleLoader methods; a local same-named class keeps its own home')
test('sys-utf8-default-encoding', [PY, 'test_sys_utf8_default_encoding.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('trait-comptime-member-conformance-diagnostic',
     [PY, 'test_trait_comptime_member_conformance_diagnostic.py'], mem='tiny',
     desc='trait comptime member type/where requirements at declaration '
          '(trait conformance part 5)')
test('tuple-enumerate-var-refinement', [PY, 'test_tuple_enumerate_var_refinement.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('unpacking-in-comprehensions', [PY, 'test_unpacking_in_comprehensions.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('where-clause-call-site-diagnostic', [PY, 'test_where_clause_call_site_diagnostic.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
# Defaulted trait method conformance (DIAGNOSTICS_trait_conformance part 6):
# a struct inheriting a trait default whose signature cannot be instantiated
# for the conforming struct must be rejected at declaration time.
test('defaulted-trait-method-conformance-diagnostic',
     [PY, 'test_defaulted_trait_method_conformance_diagnostic.py'], mem='tiny',
     desc='defaulted trait method conformance (part 6): inherited defaults '
          'whose partially-applied return types are uninstantiable are '
          'rejected, while Self/fully-applied defaults and overrides compile')
# Landed with 06ea5b0ef ("compiler: enforce trait method requirement
# evidence (part 2)") and registered nowhere until
# bug:SUITE_trait_requirement_evidence_unregistered. Cheap (tiny, 0.1 GB
# measured, sub-second, drives `compile_to_gimple` in-process only) and it
# pins a compiler diagnostic, so it runs in the everyday loop rather than in
# `regressions`; `test_suite.py`'s
# test_the_trait_conformance_diagnostic_suites_are_gated pins that.
test('trait-requirement-evidence-diagnostic', [PY, 'test_trait_requirement_evidence_diagnostic.py'], mem='tiny',
     desc='trait method requirement evidence at use sites (part 2): '
          'conditional methods, mismatched constraints, conditional defaults '
          'and the MOCO-4214/4400 shapes are refused with the modular '
          'diagnostic, and the positive controls still compile')
# Landed with ec12b76e1 ("Diagnose missing witness table for rebind downcast
# (trait conformance part 7)") and registered nowhere: the same hole the
# part-2 file was in, one part later, and the same shape the part-4 file was
# in when cd4f93687 registered it. The estate check named all three; this
# file is the one no fix had reached. Cheap (tiny, 0.0 GB measured,
# sub-second, `compile_to_gimple` in-process only), so it runs with its
# siblings in the everyday loop rather than in `regressions`;
# `test_suite.py`'s test_the_trait_conformance_diagnostic_suites_are_gated
# pins that.
test('downcast-witness-diagnostic', [PY, 'test_downcast_witness_diagnostic.py'], mem='tiny',
     desc='rebind[downcast[T, Trait]] is refused when the concrete T has no '
          'witness table for Trait (part 7), with the generic-T and '
          'conforming-struct positive controls still compiling')
test('dead-worker-state', [PY, 'tools/test_dead_worker_state.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('land-doc', [PY, 'tools/test_land_doc.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('gate-files', [PY, 'tools/test_gate_files.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('dylib-generic-instances', [PY, 'test_dylib_generic_instances.py'],
     mem='tiny',
     desc='dylib generic instances (estate backlog, 2026-11-17)')
test('import-overload-choice', [PY, 'test_import_overload_choice.py'],
     mem='tiny',
     desc='imported plain overload + generic registration (estate backlog, 2026-11-17)')
test('out-param-local', [PY, 'test_out_param_local.py'],
     mem='tiny',
     desc='out parameter reaches the caller, local and cross-module (estate backlog, 2026-11-17)')
test('closure-address-of-capture', [PY, 'test_closure_address_of_capture.py'],
     mem='tiny',
     desc="Pointer(to=x) of a by-value capture takes the env field's address (CODEGEN closure capture)")
test('codegen-container-param-unknown-arg', [PY, 'test_codegen_container_param_unknown_arg.py'],
     mem='tiny',
     desc='container parameter with an unknown argument (registered by the estate audit)')
# Pins the parameter-callee spread lowering (`_cpp_dyn_call_expr` owns it; see
# the test's docstring). Pure Python on the fake-generator seam, no C++ build.
test('regression-stdlib-closure-shapes', [PY, 'test_regression_stdlib_closure_shapes.py'],
     mem='tiny',
     desc='shapes met compiling the Python stdlib closure, built and run against CPython')
test('regression-param-callee-unpack-spread', [PY, 'test_regression_param_callee_unpack_spread.py'],
     mem='tiny',
     extra=GIMPLE_SOURCES + ['test_regression_param_callee_unpack_spread.py', 'fire_compiler.py'],
     desc='a * / ** spread through a callable-valued parameter is packed by _cpp_dyn_call_expr')
test('comptime-generic-alias-fold', [PY, 'test_comptime_generic_alias_fold.py'],
     mem='tiny',
     desc='a generic comptime alias folds (registered by the estate audit)')
test('extend-register-refusal', [PY, 'test_extend_register_refusal.py'],
     mem='tiny',
     desc='the extended-register refusal names the word\'s own sf, option and '
          'imm3; only the unallocated imm3>4 words of a non-UXTX option reach it')
test('gates-coro-jobs-not-off', [PY, 'test_gates_coro_jobs_not_off.py'],
     mem='tiny',
     desc='no gates.json OFF pattern may name a coro gate job (registered by the estate audit)')
test('stdlib-import-suffix', [PY, 'test_stdlib_import_suffix.py'],
     mem='tiny',
     desc='stdlib import suffix (registered by the estate audit)')
test('stdlib-syntax-quick-bench-math', [PY, 'test_stdlib_syntax_quick_bench_math.py'],
     mem='tiny',
     desc='quick_bench math stdlib syntax (registered by the estate audit)')
test('land-doc-summary', [PY, 'tools/test_land_doc_summary.py'],
     mem='tiny',
     desc='land doc summary (registered by the estate audit)')
test('arms-extracted', [PY, 'test_gimple_arms_extracted.py'], mem='tiny',
     extra=['mojo/backend_gimple/emit_calls.py', 'mojo/backend_gimple/emit_exprs.py',
            'mojo/backend_gimple/emit_methods.py', 'tools/extract_arm.py'],
     desc='GIR Stage 6: the eight giant lowering functions have no movable `if` arms (the pin was in no bucket; registered)')
test('gimple-cpp-core-arms', [PY, 'test_gimple_cpp_core_arms.py'], mem='tiny',
     extra=['mojo/backend_gimple/cpp_core.py', 'mojo/backend_gimple/cpp_async.py',
            'gimple_codegen.py', 'tools/extract_arm.py'],
     desc='cpp_core printers: the pinned arms answer as HEAD (stub fakes mirror GimpleGen\'s _cpp_* tables; was in no bucket)')
test('gates-bootstrap-not-off', [PY, 'test_gates_bootstrap_jobs_not_off.py'],
     mem='tiny',
     desc='GATE_red_recover-land_2026-11-02-part5-part3: no gates.json OFF pattern may name a bootstrap gate job')
test('gates-runtime-not-off', [PY, 'test_gates_runtime_jobs_not_off.py'],
     mem='tiny',
     desc='recover-land remainder: no gates.json OFF pattern may name a runtime/utility job')
test('done-ratchet-landing', [PY, 'tools/test_done_ratchet_landing.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('modular', [PY, 'tools/test_modular.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('refill-claim-blocked', [PY, 'tools/test_refill_claim_blocked.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('swarm-reclass-busy-set', [PY, 'tools/test_swarm_reclass_busy_set.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('swarm-replan', [PY, 'tools/test_swarm_replan.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('swarm-rescue', [PY, 'tools/test_swarm_rescue.py'], mem='tiny',
     desc='the dead-work survey: dead attempts whose origin doc is not on master queue ONE rescue '
          'worker per claim family; the worker\'s text is verdict-first (the bug\'s TEST CASE against '
          'current master — a gone doc may be renamed or fixed outside the swarm), then currency '
          '(rebase to the master tip) and the nothing-to-gain reset path; dedup by tip, re-arm on '
          'new commits, cap per pass, gate families and dry runs included')
test('control-probe-backoff', [PY, 'tools/test_control_probe_backoff.py'], mem='tiny',
     desc='the daily-free-tier probe cadences: FLAT 12 h by default, exponential ONLY where a slot '
          'configures probe_backoff (nemotron-ultra: 20 s doubling to a 12 h cap — unique to it for '
          'now, the owner\'s); an answering tier lifts its ban at once and resets the backoff; '
          'expired and non-daily bans are not probed; a model removed from the pool loses its '
          'ledger row')
test('control-enqueue-meta', [PY, 'tools/test_control_enqueue_meta.py'], mem='tiny',
     desc='cmd_enqueue takes meta two ways and both must work: the CLI --meta flag is a JSON '
          'STRING, the in-process callers (integrate.py\'s proof review, bounce\'s re-queue) hand '
          'a DICT through the Namespace — json.loads on a dict crashed seven land() passes and '
          'stalled every landing for five hours (2026-12-08); absent means {}')
test('swarm-why', [PY, 'tools/test_swarm_why.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('sync-restart-guards', [PY, 'tools/test_sync_restart_guards.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('enum-desugar', [PY, 'test_enum_desugar.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
test('python3-absolute-imports', [PY, 'test_import_python3_absolute.py'], mem='tiny',
     desc='a packaged importer does not search its own directory for a bare import; '
          'flat, entry-dir and relative imports still resolve')
test('import-relative-signature', [PY, 'test_import_relative_signature.py'], mem='tiny',
     desc='a relative sibling import keeps the definition\'s char * first parameter '
          '(one canonical module name and one committed signature per file)')
test('logging-shim', [PY, 'test_logging_shim.py'], mem='tiny',
     desc='the logging runtime shim: level gating, stderr warnings/errors, '
          'constants and the empty handler list')
test('classattr-module-reader', [PY, 'test_classattr_module_reader.py'], mem='tiny',
     desc='an imported module reads its own classes\' body attributes through a '
          'class object (one classattr reader per module)')
test('classattr-comprehension', [PY, 'test_classattr_comprehension.py'], mem='tiny',
     desc='a class-body attribute keeps its real C type inside a '
          'comprehension (int word vs char *, list and dict spellings); '
          'sorted() over the int-keyed dict orders the keys numerically')
test('unpack-length-error', [PY, 'test_unpack_length_error.py'], mem='tiny',
     desc='a too-short/too-long tuple unpack raises ValueError with CPython\'s '
          'wording, not IndexError (the opaque-word unpack guard)')
test('cpp-callable-c-signature', [PY, 'test_cpp_callable_c_signature.py'], mem='tiny',
     desc='a callable-valued default is an int64_t word in C output and the '
          'std::function spelling survives only as string data')
test('closure-return-extern', [PY, 'test_closure_return_extern.py'], mem='tiny',
     desc='a closure-returning function imported from a sibling is declared '
          'once, with the definition\'s return/parameter shape')
test('coroutine-decl-agreement', [PY, 'test_coroutine_decl_agreement.py'], mem='tiny',
     desc='a stack-switch generator body with a qualified self struct has ONE '
          'declaration across the prototype and the trampoline extern')
test('relative-compiled-module-global', [PY, 'test_relative_compiled_module_global.py'], mem='tiny',
     desc='a module compiled under a relative name is read back through the '
          'globals struct it was registered under (path identity, not basename)')
test('imported-main-call', [PY, 'test_imported_main_call.py'], mem='tiny',
     desc='a call to an imported function whose real name is `main` names the '
          '`_<module>_main` symbol its definition was emitted under')
test('closure-symbol-identity', [PY, 'test_closure_symbol_identity.py'], mem='tiny',
     desc='a lifted closure\'s symbol carries its DEFINING module (two modules\' '
          'same-named closures differ; one closure via two spellings is emitted once)')
test('cpp-companion-word-slots', [PY, 'test_cpp_companion_word_slots.py'], mem='tiny',
     desc='the C++ companion unit\'s word slots compile: a word lambda gets an '
          'exact void* conversion (no ambiguous cast) and a word stored into a '
          'pointer slot reinterprets through intptr_t')
test('imported-generator-alias-binding', [PY, 'test_imported_generator_alias_binding.py'],
     mem='tiny',
     desc='an aliased import of a compiled generator resolves to the DEFINING '
          'module\'s api, so a **dict spread binds its keyword-only parameters '
          'by name instead of refusing them')
test('closure-capture-shadows-function', [PY, 'test_closure_capture_shadows_function.py'],
     cache=True, mem='tiny',
     extra=['test_closure_capture_shadows_function.py', 'fire_compiler.py',
            'mojo/middle/closures.py', 'mojo/middle/resolve_shared.py'],
     desc='a free name the enclosing function also binds is a capture even '
          'when another module defines a same-named function; and _quick_type '
          'does not answer a call through a parameter from the same-named '
          'function\'s bare slot')
test('codegen-mixed-kind-local', [PY, 'test_codegen_mixed_kind_local.py'],
     cache=True, mem='tiny',
     extra=GIMPLE_SOURCES + ['test_codegen_mixed_kind_local.py',
                             'test_gimple_runner.py', 'exec_budget.py',
                             'tools/procrun.py'],
     desc='a local bound to a container and to a tagged word (a mixed-kind '
          'generator yield, or a mixed-return call beside None) is '
          'box-holding, not refused')
test('linked-list-hash-step1', [PY, 'test_linked_list_hash_step1.py'], mem='tiny',
     desc='registered by the estate audit (every test file runs)')
# CODEGEN_linked_list decision B: the hasher word replicates Mojo's default
# AHasher[0] bit-for-bit, so compiled LinkedList hashes equal real Mojo's.
# A single-TU compile + gcc + run of ten element types (measured 0.3 GB --
# see MEASURED_PEAK_GB -- so `tiny`, the standard rung for a sub-1.5 GB job).
test('linked-list-hash-values', [PY, 'test_linked_list_hash_values.py'], mem='tiny',
     extra=['test_linked_list_hash_values.py', 'exec_budget.py',
            'build_stdlib_dylib.py', 'build_config.py',
            *RUNTIME_INPUTS],
     desc='compiled LinkedList hash values equal real Mojo (AHasher replication)')
# Link-mode (`fire.py build`) LinkedList[T] builds for non-Int element
# types: duplicate Node[T] symbols (inst object appended although the
# instance was already registered in-TU) and the UInt64 var_decl copy
# conversion. One combined program through driver.compile_program.
test('linked-list-link-mode-builds', [PY, 'test_linked_list_link_mode_builds.py'], mem='tiny',
     extra=['test_linked_list_link_mode_builds.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='link-mode LinkedList builds link for String/Float/Bool/narrow/UInt64/Int32')
# Link-mode `for x in l` iteration over LinkedList[T]: the struct-iter
# dispatch gate (signature table, ref __iter__ overload), the
# return-position generic ctor in __iter__'s body, and the `-> Self.Element`
# return erasure that truncated Float64 elements to integers. One combined
# program through driver.compile_program.
test('linked-list-iteration', [PY, 'test_linked_list_iteration.py'], mem='tiny',
     extra=['test_linked_list_iteration.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='link-mode for-loop iteration over LinkedList[String/Float64/Bool/UInt64/Int]')
# pop()/maybe_pop() return values: unsafe_take_pointee on a struct element
# aliased the pointee, so _into_value read the freed node storage after
# dealloc(nn) (1024-as-double garbage). One combined program through
# driver.compile_program.
test('linked-list-pop-values', [PY, 'test_linked_list_pop_values.py'], mem='tiny',
     extra=['test_linked_list_pop_values.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='link-mode LinkedList pop/maybe_pop return the popped values')
# print/repr/str of a materialized LinkedList: write_sequence_to lowering, the
# threaded `f=write_to[T]` comptime function parameter, print via write_to.
test('linked-list-format', [PY, 'test_linked_list_format.py'], mem='tiny',
     extra=['test_linked_list_format.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='link-mode LinkedList print/repr/str output')
test('optional-value-box', [PY, 'test_optional_value_box.py'], mem='tiny',
     extra=['test_optional_value_box.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py', 'mojo/middle/types.py'],
     desc='Optional of a value type keeps None apart from 0')
test('writable-reflective', [PY, 'test_writable_reflective.py'], mem='tiny',
     extra=['test_writable_reflective.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py', 'mojo/middle/writable_defaults.py'],
     desc='reflective default write_to/write_repr_to and Float32 elements')
test('string-writer', [PY, 'test_string_writer.py'], mem='tiny',
     extra=['test_string_writer.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='a String used as a Writer')
test('custom-hasher', [PY, 'test_custom_hasher.py'], mem='tiny',
     extra=['test_custom_hasher.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc="a program's own Hasher through an erased Some[Hasher]")
test('uint64-wide-literals', [PY, 'test_uint64_wide_literals.py'], mem='tiny',
     extra=['test_uint64_wide_literals.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='UInt64 literals above Int64.MAX and unsigned //')
# check_bounds at indexed-access call sites: the generic @inline helper is
# never elaborated into an importing TU, so indexed pops/inserts printed
# the weak stub's "unavailable in compiled mode" text and checked nothing.
# Now emitted at the call site (unsigned compare + trap); a user-defined
# check_bounds stays untouched (second program in the pin).
test('linked-list-check-bounds', [PY, 'test_linked_list_check_bounds.py'], mem='tiny',
     extra=['test_linked_list_check_bounds.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='link-mode check_bounds: silent in-bounds, traps out-of-bounds')
# reversed(LinkedList): `__reversed__` dispatch (was: fallthrough drove
# `__iter__`, silently forward), the `forward=False` iterator materialized
# from a direct annotation mention, and brace-init return lowering.
test('linked-list-reversed', [PY, 'test_linked_list_reversed.py'], mem='tiny',
     extra=['test_linked_list_reversed.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py'],
     desc='link-mode reversed(LinkedList) iterates backward')
# Direct `l.__reversed__()`: the forward=False instantiation its return
# annotation names never materialized (bracket kwarg bound positionally,
# trailing-comma mention pieces), and its brace-literal body lowered as a
# set literal. One combined program through driver.compile_program,
# stdout also checked against a CPython twin; bind-locus unit checks for
# the bracketed mention spellings.
test('linked-list-dunder-reversed', [PY, 'test_linked_list_dunder_reversed.py'], mem='tiny',
     extra=['test_linked_list_dunder_reversed.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py', 'elaborate.py'],
     desc='link-mode direct LinkedList.__reversed__() iterates backward for all element types')
# Bracketed `_LinkedListIter[...]` construction in user code: the graft
# enqueued a bogus Pointer[LinkedList[Self.Element]] instance (undefined
# litref helpers at link). One combined program (Int + struct element)
# through driver.compile_program, stdout checked against a CPython twin.
test('linked-list-bracketed-iter', [PY, 'test_linked_list_bracketed_iter.py'], mem='tiny',
     extra=['test_linked_list_bracketed_iter.py', 'exec_budget.py',
            'driver.py', 'gimple_codegen.py', 'elaborate.py'],
     desc='link-mode bracketed _LinkedListIter[...] construction steps backward')
# CopyCounter-class element (generic, defaulted T + trivial_copy, three
# __init__ overloads incl. the comptime assert) with BARE inferred
# construction in LinkedList[T]: materializes and runs in the
# single-translation-unit path (the hash-values harness, immune to the
# stdlib-dylib _colorize load crash that currently blocks every
# link-mode binary run). Narrows the imported-CopyCounter remainder.
test('linked-list-copycounter-element', [PY, 'test_linked_list_copycounter_element.py'], mem='tiny',
     extra=['test_linked_list_copycounter_element.py', 'exec_budget.py',
            'build_stdlib_dylib.py', 'build_config.py',
            *RUNTIME_INPUTS],
     desc='single-TU LinkedList[CopyCounter-class] bare ctor + iteration runs')

# ── pins the 2026-11-13 estate audit found unregistered ───────────────
# These test files landed while `suite-self-test` was OFF (the recover-land
# backlog) and no spec named them. Registered so the estate's "every test
# file is run by something" is true again; the buckets below keep them out
# of `check`/`gate` (the everyday loop stays curated).
test('reg-align-decorator-literal-diagnostic', [PY, 'test_align_decorator_literal_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-align-decorator-parametric-diagnostic', [PY, 'test_align_decorator_parametric_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-align-decorator-part1-storage', [PY, 'test_align_decorator_part1_storage.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-analyzer-build', [PY, 'test_analyzer_build.py'], mem='module',
     # The estate backlog registered this at `tiny` on 2026-11-13, when the
     # analyzer build still FAILED EARLY (a fast red at 0.1-0.6 GB). Once the
     # landing makes it pass, the job BUILDS the analyzer's whole closure and
     # then RUNS the compiled analyzer on bytecodes.c: measured 8.0 GB at the
     # tree peak under this runner (2026-11-15; the same build alone reports
     # 0.3 GB, and the test's own inner memslot asks for 8 GB), and both the
     # 4 GB `tiny` and the 8 GB `small` ceiling killed it. Above the 4 GB debt
     # line, hence the reason; see doc/POLICY_memory_over_4gb.md.
     memwhy='builds the analyzer closure and runs the analyzer (8.0 GB '
            'measured); see doc/POLICY_memory_over_4gb.md',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-binding-deferral-diagnostic', [PY, 'test_binding_deferral_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-class-rebind-late-binding', [PY, 'test_class_rebind_late_binding.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-drop-unreferenced-unimpl-stubs', [PY, 'test_codegen_drop_unreferenced_unimpl_stubs.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-enumerate-unpack-shadow-store-cast', [PY, 'test_codegen_enumerate_unpack_shadow_store_cast.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-erased-container-values', [PY, 'test_codegen_erased_container_values_pins.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-import-extern-annotated-ptr-return', [PY, 'test_codegen_import_extern_annotated_ptr_return.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-import-extern-unannotated-param-dropped-arity', [PY, 'test_codegen_import_extern_unannotated_param_dropped_arity.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-local-bindings-cache', [PY, 'test_codegen_local_bindings_cache.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-comptime-bound-bracket-arg', [PY, 'test_comptime_bound_bracket_arg.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-15)')
test('reg-signature-bound-evidence-diagnostic', [PY, 'test_signature_bound_evidence_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-15)')
test('reg-codegen-local-generic-float-literal', [PY, 'test_codegen_local_generic_float_literal.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-codegen-tuple-slot-scalar-beside-list', [PY, 'test_codegen_tuple_slot_scalar_beside_list.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-comptime-float-condition-diagnostic', [PY, 'test_comptime_float_condition_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
# Landed with "fix stdlib-dylib: two regressions from today's diagnostics
# commits" (b3b2233b0) and registered nowhere until this audit, which is the
# same hole the suite's estate check names. 0.15 s, 0.0 GB measured: it only
# drives `compile_to_gimple`, no build.
test('reg-comptime-member-monomorphized-instance',
     [PY, 'test_comptime_member_monomorphized_instance.py'], mem='small',
     timeout=1800,
     desc='a comptime member/static-method read through a parameterized '
          'struct folds inside a monomorphized function instance (the '
          '_ldexp_impl family), and the four stdlib files compile')
test('reg-system-struct-helpers-compile',
     [PY, 'test_system_struct_helpers_compile.py'], mem='tiny',
     desc='a struct named like a C system struct compiles; its helpers '
          'do not read fields the typedef pass never declared')
test('reg-conditional-conformance-declaration-diagnostic', [PY, 'test_conditional_conformance_declaration_diagnostic.py'], mem='tiny',
     desc='conditional conformance declarations are diagnosed: the diamond, '
          'the derived/ancestor constraint, conditional RegisterPassable, and '
          'the `ref` origin rule; positive controls still compile')
test('reg-conditional-conformance-candidate-diagnostic', [PY, 'test_conditional_conformance_candidate_diagnostic.py'], mem='tiny',
     desc='conditional conformance candidate selection under a where clause '
          '(trait conformance part 3): ambiguity, unprovable-vs-provable, and '
          'disproved candidates are refused; the positive controls still compile')
test('reg-conditional-conformance-synthesis-diagnostic', [PY, 'test_conditional_conformance_synthesis_diagnostic.py'], mem='tiny',
     desc='conditional conformance copy/move synthesis is diagnosed when the '
          'field type is unsynthesizable (part 4); positive controls still compile')
test('reg-conforms-to-condition-diagnostic', [PY, 'test_conforms_to_condition_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-constrained-paren-diagnostic', [PY, 'test_constrained_paren_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-candidate-selection-diagnostic', [PY, 'test_candidate_selection_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-diagnostic-format-modular', [PY, 'test_diagnostic_format_modular.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-diagnostics-in-missing-locs', [PY, 'test_diagnostics_in_missing_locs.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-fieldwise-init-and-deprecated-conversion', [PY, 'test_fieldwise_init_and_deprecated_conversion.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-inferred-generic-statement-call', [PY, 'test_inferred_generic_statement_call.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-invalid-downcast-build', [PY, 'test_invalid_downcast_build.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-overload-diagnostic', [PY, 'test_overload_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-predicate-where-diagnostic', [PY, 'test_predicate_where_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-srcless-package-diagnostics', [PY, 'test_srcless_package_diagnostics.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-static-call-diagnostics', [PY, 'test_static_call_diagnostics.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-trait-comptime-member-untyped', [PY, 'test_trait_comptime_member_untyped.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-trait-generic-method-alpha-rename', [PY, 'test_trait_generic_method_alpha_rename.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-trait-imported-diagnostic', [PY, 'test_trait_imported_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-trait-members-diagnostic', [PY, 'test_trait_members_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-trait-requirements-diagnostic', [PY, 'test_trait_requirements_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-where-clause-diagnostic', [PY, 'test_where_clause_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-gates-off-entries-name-a-doc', [PY, 'test_gates_off_entries_name_a_doc.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-selfhost-closure-parses', [PY, 'test_selfhost_closure_parses.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-stdlib-dylib-degraded-module', [PY, 'test_stdlib_dylib_degraded_module.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-dylib-module-isolation', [PY, 'test_dylib_module_isolation.py'], mem='tiny',
     desc='a dylib module\'s C does not depend on what its pool worker compiled before it (the _cpython _DLHandle skip)')
test('reg-dylib-no-globals-module-object', [PY, 'test_dylib_no_globals_module_object.py'], mem='tiny',
     desc='mo_obj_name unbound + TypeLattice.is_int64: no-globals module and _colorize dylib compiles (a20n446, 2026-12-14)')
test('reg-dylib-warnings-extern-spelling', [PY, 'test_dylib_warnings_extern_spelling.py'], mem='tiny',
     desc='warnings dylib TU externs: no mid-list ... sentinel, no foreign WarningMessage*, gcc-clean (a20n446, 2026-12-14)')
test('reg-inline-extern-home-struct-spelling', [PY, 'test_inline_extern_home_struct_spelling.py'], mem='tiny',
     desc='inline-TU imported externs keep GimpleGen * (locus-D void* rewrite is per-file only; 233-symbol selfhost conflict, a20n464, 2026-12-15)')
test('reg-str-pool-registration-ctor', [PY, 'test_str_pool_registration_ctor.py'], mem='tiny',
     desc='str-pool registration ctor registers every literal (ec65f01d9c dropped the loop; a20n446, 2026-12-14)')
test('reg-stdlib-syntax-tanh', [PY, 'test_stdlib_syntax_tanh.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-issubclass-builtin', [PY, 'test_issubclass_builtin.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-isinstance-class-value', [PY, 'test_isinstance_class_value.py'], mem='tiny',
     desc='isinstance(x, cls) with cls a variable, attribute, default, tuple or union, against CPython')
test('reg-mojoc-dual-mount-import', [PY, 'test_mojoc_dual_mount_import.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
# Nine more test files landed by other workstreams and registered nowhere,
# which is the hole the estate check names. Each was measured green on this
# tree before being registered. None is `cache=True`, matching the reg-*
# convention: an uncached pin cannot serve a recorded PASS for a change it
# does not name. `test_stdlib_dylib_lazy_undefined_refs_probes.py` is NOT here
# — it is a per-part Done-when probe harness for the stdlib-dylib
# lazy-undefined-references bug (all parts landed 2026-12-12; passes bare),
# kept as hand-run regression pins in `test_suite.py`'s UNREGISTERED.
test('reg-binding-evidence', [PY, 'test_binding_evidence.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-bool-or-mixed-containers', [PY, 'test_bool_or_mixed_containers.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-codegen-yield-from-walk-ast-memo', [PY, 'test_codegen_yield_from_walk_ast_memo.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-codegen-module-alias-global-read', [PY, 'test_codegen_module_alias_global_read.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-23)')
test('reg-codegen-module-attr-module-value', [PY, 'test_codegen_module_attr_module_value.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-23)')
test('reg-gimple-mixed-field-names', [PY, 'test_gimple_mixed_field_names.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-23)')
test('reg-gir-stage7-build-api', [PY, 'test_gir_stage7_build_api.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-23)')
test('reg-measure-proof-peaks', [PY, 'test_measure_proof_peaks.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-23)')
test('reg-function-body-alias-class-import', [PY, 'test_function_body_alias_class_import.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-mojoc-implicit-default-conformance', [PY, 'test_mojoc_implicit_default_conformance.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-mojoc-import-conformance', [PY, 'test_mojoc_import_conformance.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-mojoc-synthetic-signature-default', [PY, 'test_mojoc_synthetic_signature_default.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
test('reg-stdlib-syntax-variant', [PY, 'test_stdlib_syntax_variant.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-14)')
# A Mojo keyword used as an ordinary Python identifier: the compiler compiles
# its own sources, so `trait = ...` must parse (fixed in 4c7e5d1a4 by the
# statement-dispatch carve-out). Not cached, like the other reg-* pins.
test('reg-keyword-identifier-collision', [PY, 'test_keyword_identifier_collision.py'], mem='tiny',
     desc='a Mojo keyword used as an ordinary Python identifier (`trait = ...`) '
          'parses; a real `trait Foo:` declaration still parses')
# Landed with "Reject membership on provably scalar containers without
# `__contains__`" (03d4302ba) and registered nowhere until this audit. 0.0 GB
# measured, 0.65 s.
test('reg-contains-method-diagnostic', [PY, 'test_contains_method_diagnostic.py'], mem='tiny',
     desc="membership on a provably scalar type is refused with the "
          "'__contains__' diagnostic")
test('reg-dict-mixed-join', [PY, 'test_dict_mixed_join.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-dict-slot-read-bug', [PY, 'test_dict_slot_read_bug.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-dict-slot-read-bug-demo', [PY, 'test_dict_slot_read_bug_demo.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-dict-slot-read-selfhost-modules', [PY, 'test_dict_slot_read_selfhost_modules.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-docstring-mojo-blocks', [PY, 'test_docstring_mojo_blocks.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-docstring-self-import', [PY, 'test_docstring_self_import.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
# Landed with "Refuse mutually recursive and unbounded generic instantiation"
# (b3e501b60) and registered nowhere until this audit. 0.6 GB measured (it
# builds and runs seven programs through `fire.py`).
test('reg-elaboration-recursion-diagnostic', [PY, 'test_elaboration_recursion_diagnostic.py'], mem='tiny',
     desc='mutually recursive and unbounded generic instantiation is refused in '
          'bounded work while finite chains still run')
test('reg-float-return-beside-tuple-return', [PY, 'test_float_return_beside_tuple_return.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-gate-rthdrscan', [PY, 'test_gate_rthdrscan.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-signature-diagnostic-anchors', [PY, 'test_signature_diagnostic_anchors.py'], mem='tiny',
     desc='signature diagnostics anchored at the parameter; every bad signature reported (2026-11-19)')
test('reg-stdlib-import-extern-variadic', [PY, 'test_stdlib_import_extern_variadic.py'], mem='tiny',
     desc='overloaded stdlib import: declared concretely, never (void); stdlib-dylib pin (2026-11-19)')
test('reg-gimple-function-scoped-alias-extern', [PY, 'test_gimple_function_scoped_alias_extern.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-gimple-function-scoped-import-extern', [PY, 'test_gimple_function_scoped_import_extern.py'], mem='tiny',
     desc='function-scoped non-aliased import in a class method: the import-extern '
          'preamble (post scope-pop) must mangle the same symbol the call site uses '
          '(bootstrap-stage2-cc, module_loader.ModuleLoader._mojo_type_to_c)')
test('reg-gimple-imported-container-global-field', [PY, 'test_gimple_imported_container_global_field.py'], mem='tiny',
     desc='module-attribute import of a container global (X = N.X, owner pass '
          'started but not scanned): the mirror field must keep the owner\'s '
          'boxed int64_t spelling, not the raw semantic pointer '
          '(bootstrap-stage2-cc, fire_compiler/ownership_check _COMPTIME_TYPE_FUNCS)')
test('reg-gimple-set-op-boxed-operand-ptr', [PY, 'test_gimple_set_op_boxed_operand_ptr.py'], mem='tiny',
     desc='set op over a dict-items loop local (kinds - {None}): the boxed-operand '
          'arm must not unbox a pointer word as a double via mojo_box_double '
          '(bootstrap-stage2-cc, coro._scan_callsite_param_kinds)')
# Landed with the a20n460 locus-D gate (aa0015aa2, 2026-12-15: the
# STRUCTPARAM pin plus the ()/(...) compatible-pair normalisation in
# `_param_types`) and registered nowhere until the decl-agreement red doc
# was deleted with this registration. As an UNREGISTERED "standalone" test
# no gate ran it: its red — 231 shape disagreements, 77 CYCLE-tagged, on
# any lineage without the normalisation — was visible only to whoever ran
# the file by hand (that doc's own report).
test('reg-gimple-symbol-decl-agreement', [PY, 'test_gimple_symbol_decl_agreement.py'], mem='tiny',
     desc='one C symbol, one signature in the emitted TU: overloads erasing '
          'to one parameter tuple keep their own returns, an importer '
          'extern emitted before the definer\'s prototype (mutual-import '
          'cycle) agrees with it, a struct-pointer parameter is not '
          'rewritten to void* in a do_imports TU, and the builtin weak '
          'stubs\' compiler-conditional ()/(...) pair is one shape')
test('reg-inferred-param-dependency-diagnostic', [PY, 'test_inferred_param_dependency_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-inferred-where-clause-diagnostic', [PY, 'test_inferred_where_clause_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-interpreter-assert-message', [PY, 'test_interpreter_assert_message.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-interpreter-constrained-diagnostic', [PY, 'test_interpreter_constrained_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-line-directives-per-generated-line', [PY, 'test_line_directives_per_generated_line.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-linked-list-hash-equality', [PY, 'test_linked_list_hash_equality.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-lsp-error-recovery-part2', [PY, 'test_lsp_error_recovery_part2.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-lsp-error-recovery-part3', [PY, 'test_lsp_error_recovery.py'], mem='tiny',
     desc='an unknown declaration is diagnosed and the following struct is '
          'still emitted by the recovered front end')
test('reg-lsp-error-recovery-parser', [PY, 'test_lsp_error_recovery_parser.py'], mem='tiny',
     desc='the PARSER layer of the same bug: a malformed declaration is recorded '
          'and the following struct is still parsed (from the fire clone)')
test('reg-match-class-pattern-match-args', [PY, 'test_match_class_pattern_match_args.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-mixed-kind-name-representation', [PY, 'test_mixed_kind_name_representation.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-mlir-annotation-diagnostic', [PY, 'test_mlir_annotation_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
# Three more test files landed by other workstreams and registered nowhere,
# which is the hole the estate check names as "not run by any registered spec,
# not in UNREGISTERED, and in no declared family". Each was measured green on
# this tree before being registered, so registering adds no known-red job:
#   test_interp_list_ctor.py          Results: 21 passed, 0 failed
#   test_module_globals_compiled.py   PASS module-scope globals() matches CPython
#   test_mojoc_precompile_signature.py  ok (parses/reads only, no compilation)
# None is `cache=True`, matching the reg-* convention above: a pin that is not
# cached cannot serve a recorded PASS for a change it does not name.
test('reg-interp-list-ctor', [PY, 'test_interp_list_ctor.py'], mem='tiny',
     desc='the List(...) constructor parity cases: interp vs compiled vs CPython')
test('reg-module-globals-compiled', [PY, 'test_module_globals_compiled.py'], mem='tiny',
     desc='module-scope globals() in the compiled path matches CPython')
test('reg-mojoc-precompile-signature', [PY, 'test_mojoc_precompile_signature.py'], mem='tiny',
     desc='precompile a package to a .mojoc signature artifact and read it back '
          'with the sources deleted (parses/reads only)')
test('reg-nested-generator-for-in-coroutine', [PY, 'test_nested_generator_for_in_coroutine.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-nested-generator-yield-from-in-coroutine', [PY, 'test_nested_generator_yield_from_in_coroutine.py'], mem='tiny',
     desc='yield from a captured nested generator inside a coroutine-path '
          'generator matches CPython; unclaimed nested-generator shapes '
          '(rebound / nonlocal / kwarg call) stay refused with the '
          'not-registered-yet + no-capture refusal')
test('reg-os-path-split-word-truthy', [PY, 'test_os_path_split_word_truthy.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-paren-ternary-gimple-operand', [PY, 'test_paren_ternary_gimple_operand.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-parser-error-recovery-part1', [PY, 'test_parser_error_recovery_part1.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-peek-result-print-link', [PY, 'test_peek_result_print_link.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-peekable-iterator-link', [PY, 'test_peekable_iterator_link.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-python315-disjoint-bases', [PY, 'test_python315_disjoint_bases.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-python315-lazy-imports', [PY, 'test_python315_lazy_imports.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-sibling-ast-name-collision', [PY, 'test_sibling_ast_name_collision.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-tagged-container-corpus', [PY, 'test_tagged_container_corpus.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-tagged-mixed-readsites', [PY, 'test_tagged_mixed_readsites.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('reg-interp-call-kwargs-printf', [PY, 'test_interp_call_kwargs_and_printf.py'], mem='tiny',
     desc='interpreter: explicit keywords join a ** spread; std.io.io._printf (modular variadic_kwargs, error_handling)')
test('reg-bare-object-ctor-no-stub', [PY, 'test_bare_object_ctor_no_stub.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
test('reg-globals-in-function-scope', [PY, 'test_globals_in_function_scope.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
test('reg-imported-global-stub', [PY, 'test_imported_global_stub.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
test('reg-codegen-imported-method-none-return', [PY, 'test_codegen_imported_method_none_return.py'], mem='tiny',
     desc='stage 5c: an imported mixed-field method returns the None box (per-file link+run)')
test('reg-codegen-imported-float-slots', [PY, 'test_codegen_imported_float_slots.py'], mem='tiny',
     desc='a float that crosses files keeps its value in the per-file compile (link+run vs CPython)')
test('reg-codegen-dataclass-defaults', [PY, 'test_codegen_dataclass_defaults.py'], mem='tiny',
     desc='an omitted dataclass field takes its default, in one file and across files')
test('reg-mid-gate-kinds-bug', [PY, 'test_mid_gate_kinds_bug.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
test('reg-module-attr-module-call', [PY, 'test_module_attr_module_call.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
# The `_as_comptimevar_node` stage2 AttributeError pin: the per-file (`do_imports=
# False`) compile's module-alias function VALUE, 18 shapes against CPython.
# Was in `test_suite.py`'s UNREGISTERED, so no bucket ran it. 0.2 GB measured,
# ~28 s.
test('reg-module-alias-function-value', [PY, 'test_codegen_module_alias_function_value.py'], mem='tiny',
     desc='stage2 AttributeError pin for the _as_comptimevar_node module-alias function-value bug (per-file do_imports=False compile)')
test('reg-selfhost-iter-structdefs-no-nested-gen', [PY, 'test_selfhost_iter_structdefs_no_nested_gen.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
test('reg-star-reexport-resolution', [PY, 'test_star_reexport_resolution.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-19)')
# Landed with "elaborate: reject where clauses that name module alias
# constants" (491ae6d5b) and registered nowhere until this audit. 0.1 GB
# measured, 2.3 s.
test('reg-where-alias-diagnostic', [PY, 'test_where_alias_diagnostic.py'], mem='tiny',
     desc='a provably false where clause naming a module alias constant is '
          'refused; an undecided one and a plain assignment stay accepted')
test('reg-where-message-diagnostic', [PY, 'test_where_message_diagnostic.py'], mem='tiny',
     desc='per-bug regression pin (estate backlog, 2026-11-13)')
test('orch-chain-cap', [PY, 'tools/test_chain_cap.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-claim-release', [PY, 'tools/test_claim_release.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-control-branch-retire', [PY, 'tools/test_control_branch_retire.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-control-cleanup', [PY, 'tools/test_control_cleanup.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
# Landed with "control: norm_claim treats a `bugs/<class>/` path as its
# document's claim" (6e35ff35e) and registered nowhere until this audit. Pure
# Python, 0.0 GB: every spelling of one bug document is one `bug:<stem>` claim,
# whatever class directory it sits in, and an unrecognised path is refused.
test('orch-control-norm-claim', [PY, 'tools/test_control_norm_claim.py'], mem='tiny',
     desc="control.norm_claim: bare, .md, bugs/, bugs/hard/ and bugs/mid/ "
          "spellings are one claim; an unplaceable path is refused")
test('orch-control-prune-unmerged', [PY, 'tools/test_control_prune_unmerged.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-control-retire-landed', [PY, 'tools/test_control_retire_landed.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-finishing-first', [PY, 'tools/test_finishing_first.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-gate-doc', [PY, 'tools/test_gate_doc.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-gate-ledger', [PY, 'tools/test_gate_ledger.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-integrate-deadline', [PY, 'tools/test_integrate_deadline.py'], mem='tiny',
     desc='integrator round deadline: an overrun stops the child and its '
          'grandchildren, the holder record round-trips, a probe takes no lock, '
          'and a stale generated file is committed only when it changed')
test('orch-integrate-dryrun', [PY, 'tools/test_integrate_dryrun.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-integrate-probe-loop', [PY, 'tools/test_integrate_probe_loop.py'], mem='tiny',
     desc='integrator probe loop: no-verdict probes strike and park, a land-doc '
          'decision caps only its branch, and a retired branch\'s cap is a no-op')
test('orch-land-master-moved', [PY, 'tools/test_land_master_moved.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-orch-fixes', [PY, 'tools/test_orch_fixes.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-orch-review', [PY, 'tools/test_orch_review.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-orchestration-formal-unlanded-task-state', [PY, 'tools/test_orchestration_formal_unlanded_task_state.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-proof-review', [PY, 'tools/test_proof_review.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-stash-ff', [PY, 'tools/test_stash_ff.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-swarm-log-quiet', [PY, 'tools/test_swarm_log_quiet.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')
test('orch-verify-lock', [PY, 'tools/test_verify_lock.py'], mem='tiny',
     desc='orchestrator unit test (estate backlog, 2026-11-13)')

# Registered with this branch's suite-self-test fix: five test files landed on
# master with no `test(...)` entry, no bucket row, and no `UNREGISTERED` note,
# which is exactly what the estate check exists to catch. Each is a small,
# self-contained unit or pin test; `mem='tiny'` and `cache=True` follow the
# pattern of the other cheap `check` members.
test('binding-evidence', [PY, 'test_binding_evidence.py'], cache=True, mem='tiny',
     extra=['test_binding_evidence.py'],
     desc='type-argument bound evidence parse/decision checks (no compilation)')
test('interp-list-ctor', [PY, 'test_interp_list_ctor.py'], cache=True, mem='tiny',
     extra=['test_interp_list_ctor.py'],
     desc='interpreter List(...) copies its iterable, length=/fill= build')
test('module-globals-compiled', [PY, 'test_module_globals_compiled.py'],
     cache=True, mem='tiny', extra=['test_module_globals_compiled.py'],
     desc='module-scope globals() matches CPython in the compiled path',
     disabled='bugs/gate-module-globals-compiled.md')
test('mojoc-precompile-signature', [PY, 'test_mojoc_precompile_signature.py'],
     cache=True, mem='tiny', extra=['test_mojoc_precompile_signature.py'],
     desc='precompile a package to a .mojoc signature artifact and read it back')
test('stdlib-syntax-variant', [PY, 'test_stdlib_syntax_variant.py'],
     cache=True, mem='tiny', extra=['test_stdlib_syntax_variant.py'],
     desc='std/utils/variant.mojo must compile')

# The same hole, one merge later: master landed four more runnable test files
# with no `test(...)` entry while this branch was open, which put
# `suite-self-test` straight back to red (bug:SUITE_self_test_red). All four are
# cheap in-process pins (measured: 0.0-0.1 GB, sub-second to ~1 s, no build), so
# the everyday loop is where they run.
test('function-body-alias-class-import',
     [PY, 'test_function_body_alias_class_import.py'], cache=True, mem='tiny',
     extra=['test_function_body_alias_class_import.py'],
     desc='a function-body `from M import Class as Alias` binds the class, '
          'not an "unavailable in compiled mode" stub')
test('mojoc-import-conformance', [PY, 'test_mojoc_import_conformance.py'],
     cache=True, mem='tiny', extra=['test_mojoc_import_conformance.py'],
     desc='a `.mojoc` import whose stored signature violates a trait bound is '
          'reported, not accepted silently')
test('mojoc-synthetic-signature-default',
     [PY, 'test_mojoc_synthetic_signature_default.py'], cache=True, mem='tiny',
     extra=['test_mojoc_synthetic_signature_default.py'],
     desc='a synthetic signature renders an implicit conversion default '
          'without materializing it')
# Landed on master after this branch's last merge, with no `test(...)` entry,
# which put `suite-self-test`'s estate row back to red (bug:SUITE_self_test_red).
# In-process (writes and reads a `.mojoc`, runs the import-time checker); no
# native build, so it belongs in the everyday loop.
test('mojoc-implicit-default-conformance',
     [PY, 'test_mojoc_implicit_default_conformance.py'], cache=True, mem='tiny',
     extra=['test_mojoc_implicit_default_conformance.py'],
     desc='a `.mojoc` implicit-default bracket parameter reports the full '
          'three-line conformance diagnostic from the stored signature')

BUCKETS = {
    # The everyday green gate — parallel, no exclusive members, minutes.
    'check': ['ambiguous-import-diagnostic', 'attr-error-messages', 'backtick-import-literals', 'bootstrap-hotspots', 'bootstrap-dylib-toy', 'compile-linked-result', 'comptime-assert-diagnostic', 'comptime-dtype-diagnostic', 'constrained-diagnostic', 'defaulted-trait-method-conformance-diagnostic', 'dict-none-key', 'downcast-witness-diagnostic', 'floatliteral-special', 'foreign-callable-lambda-default', 'implicit-string-concat', 'import-missing-module-diagnostic', 'lexer-double-slash-operator', 'linked-list-link-symbols', 'linked-list-prepend-insert', 'linked-list-struct-element-step4', 'linked-list-struct-element-step4b', 'linked-list-struct-element-step4c', 'module-loader-stdlib', 'mro', 'out-param-return-type-diagnostic', 'parser-param-for', 'python315-free-threaded-abi', 'python315-frozendict', 'python315-sentinel', 'qualified-member-no-leak', 'reg-conditional-conformance-synthesis-diagnostic', 'reg-formal-ast-bridge-two-arg', 'selfhost-debug-flag', 'selfhost-moduleloader-method-symbols', 'sys-utf8-default-encoding', 'trait-requirement-evidence-diagnostic', 'tuple-enumerate-var-refinement', 'unpacking-in-comprehensions', 'where-clause-call-site-diagnostic', 'modular', 'enum-desugar', 'python3-absolute-imports', 'import-relative-signature', 'logging-shim', 'classattr-module-reader', 'classattr-comprehension', 'unpack-length-error', 'cpp-callable-c-signature', 'closure-return-extern', 'coroutine-decl-agreement', 'relative-compiled-module-global', 'imported-main-call', 'closure-symbol-identity', 'cpp-companion-word-slots', 'imported-generator-alias-binding', 'closure-capture-shadows-function', 'codegen-mixed-kind-local', 'linked-list-hash-step1', 'linked-list-hash-values', 'linked-list-link-mode-builds', 'linked-list-iteration', 'linked-list-pop-values', 'linked-list-format', 'uint64-wide-literals', 'custom-hasher', 'writable-reflective', 'optional-value-box', 'string-writer', 'linked-list-check-bounds', 'linked-list-reversed', 'linked-list-dunder-reversed', 'linked-list-bracketed-iter', 'linked-list-copycounter-element', 'gimple', 'runner', 'modcache', 'selfhost', 'runtimediff',

              'reg-conditional-conformance-candidate-diagnostic',
              'interp-tokenizer-oracle',
              'linkmode', 'no-new-casts', 'gimple-lint', 'tsolve', 'import-cycle-sigs', 'global-homonym-struct', 'import-class-name-collision', 'return-disagreement', 'module-global-attr-read', 'pydiff-ratchet', 'type-string-ratchet', 'nonlocal', 'gimplerunner',
              'gimplegenerators', 'runtimere', 'globcompiled', 'interporacle', 'examples-parse',
# `ptrreg-boxed-str` is master's split-out dedicated group of the
              # pointer-registry harness and `formal-ast` is the batch's
              # hostmod claim for `ast`; each was added to this bucket on its
              # own side of the merge and both are named here, so a conflict
              # resolution that had to pick one would have quietly dropped a
              # test from the everyday loop.
              'rthdrscan', 'ptrreg', 'ptrreg-boxed-str', 'runtimedylib',
              'static-image-memo',
              'sqliteruntime', 'formal-sweep-truth', 'formal-link-accounting',
              'formal-proof-gaps', 'lean-hne-chain', 'formal-ast', 'silentnoop',
              'refusal-taxonomy', 'returned-frame-layout',
              # The host-import WALL's readers. 17 cases, 0.36 s, no build and
              # no Lean, so the `formal-field-walk` rule puts it in the everyday
              # loop; it arrived with `work/formal27-6` in NO bucket and NO
              # `UNREGISTERED`, which is what the estate check named.
              'formal-host-import-wall',
              # …and `formal-host-import-shapes`, the measurement behind the
              # wall: its registration says "in `check` because it is the same
              # area and a red here was the root cause of the dead-import /
              # importlib.util row bugs", but the batch added the registration
              # and not the row, which is what the bucket check named. 10 s,
              # 0.2 GB peak, no Lean; 15.9 s wall through the runner, measured
              # green 2026-10-28, gate triage. Its one red on the tree (a dead
              # `types` import in a batch regression record the tree-wide
              # ratchet named) is fixed in this series, so the everyday loop
              # runs it green from day one.
              'formal-host-import-shapes',
              # …and `formal-per-struct-asks`, named by the estate check on the
              # same day for the same reason: in NO bucket and NO
              # `UNREGISTERED`. 7 checks, 0.96 s, no build, no Lean.
              'formal-per-struct-asks',
              # The suite tests ITSELF, and so does the inventory of what runs.
              # Both were in `smoke`, which is in no bucket, so `make gate`
              # never executed either — and `suite-self-test` is where the
              # estate check lives, so a landing that added an unregistered
              # test file was reported green by the gate and discovered by
              # whoever ran `smoke` next. That is the whole of a doc that is
              # now closed and deleted, and the defect was a coverage check
              # outside every gate, which is how 50 test files became 94 one at
              # a time. `preflight` is here for the
              # same reason and the smaller one: it is a `deps` of seven
              # members of this bucket and of mojoc/ab-native/native-dumpfull,
              # so it already runs in almost every gate — as a dependency
              # rather than as a counted test, which is why an estate failure
              # is a FAIL on a test the tally does not mention.
'preflight', 'suite-self-test', 'doc-refs', 'doc-refs-ratchet-regress',
               'formal-doc-truth', 'doc-refs-stale-verdicts',
               'comprehension-parse-shape',
              # The four cheapest of the eight formal host-module suites, and
              # the only formal BUILD-AND-RUN coverage in the gate. 4-7 s and
              # 0.04-0.06 GB each, against the same two backends the proofs
              # bucket spends its minutes on. The other four
              # (`formal-argparse` 43 s, `formal-hashlib` 36 s warm and 390 s
              # cold, and the two that are RED) are in `proofs` only: the first
              # two are past what the everyday inner loop is for, and an
              # `expect` in this bucket would put a permanently-EXPECTED line
              # in the tally a developer reads to know their tree is fine.
              'formal-os', 'formal-sys', 'formal-frame-len', 'formal-time',
              # …and the pure-Python reference the Metal path is measured
              # against, which needs no compiler at all and so belongs on the
              # side of the line where the everyday loop can afford it. 14.3 s.
              'llm-reference',
              # …and `metalgpu`, the other half of that pairing, which was
              # registered and in NO bucket because "whether it passes needs a
              # real GPU and a full codegen run, which is not a thing a
              # registration can be assumed to be true of" — the honest answer
              # to which was to run it, not to keep it out of a bucket
              # (that census's doc, deleted with the fix). Measured GREEN on
              # 2026-10-01 (arm64, `--no-cache`,
              # 107 s, 0.37 GB peak), which is what makes putting it here safe
              # rather than a guess: `llm-reference` is its CPU reference and
              # these two disagreeing is the signal. The cost, stated where it
              # is paid: 107 s the first time and a cache replay after, against
              # a `check` that is otherwise minutes — and it is `cache=True`
              # with `extra=GIMPLE_SOURCES`, so any codegen edit re-runs it
              # rather than replaying a stale PASS. The GPU layer
              # (`@unittest.skipUnless` + `skipTest('no Metal device on this
              # machine')`) SKIPS itself where there is no device — "no GPU" is
              # a property of the machine, not a defect — so the bucket does
              # not become a claim that every machine has one.
              'metalgpu',
              # …and the four that were REGISTERED and in no bucket at all, so
              # the estate check counted them as covered while no run executed
              # them. Measured green one at a time before being named here
              # (1.1 s, 0.5 s, 0.5 s, 15.1 s), because "register it" is not the
              # same act as "run it" and the difference is invisible until
              # somebody reads `--list`. `md2html` joins them: it is the docs'
              # HTML-staleness check, which is precisely the thing a doc edit
              # should be caught by.
              'cli-usage-text', 'ownership-destruct', 'md2html',
              'arm64-encoders',
              # The while-decrement recognizer's soundness pins (a regression
              # for the closed-form model and rfl bridge it gates). Pure python,
              # 0.0 GB under memcap, and it was in NO bucket: the estate check
              # named it.
              'dec-while-pattern',
              'argv-list-pop',
              # …and two more of the same kind, measured the same way before
              # being named. `new-syntax-parse` is the parser suite the whole
              # new-modular syntax landed with — registered 2026-09-30 with
              # that work and ungated since the day it was written, so the 87
              # cases it exists for had never run: 87 passed, 1.1 s, 0.0 GB,
              # beside `examples-parse`, the other parser suite, which is 0.1 s
              # and does no compiler work at all (and whose cache key had to be
              # widened to cover its own subject, `fire_compiler.py`).
              # `x86-examples` is the 45 `formal/examples/*.mojo` built for
              # BOTH backends and compared against each other, so it is the
              # only differential arm64-vs-x86-64 evidence for the examples —
              # measured 45/45 in 29.6 s at 0.1 GB. It is in `x86` too, where
              # the rest of the x86-64 picture already is.
              'new-syntax-parse', 'x86-examples',
              # …and the two the estate check named on 2026-10-02, measured at
              # 8.5 s and 2.8 s and at under 0.1 GB each, which is cheaper than
              # most of what is already here (`formal-sys` is 6.9 s,
              # `formal-ast` 1.4 s). Both are formal backend coverage, and both
              # are in `proofs` as well so that bucket stays the whole formal
              # picture; the reason to name a cheap test in two buckets is the
              # reason `x86-examples` is named in two.
              'formal-read-before-store', 'formal-receiver-spelling',
              # …and the two that arrived with their own modules in this merge
              # batch and were in no bucket at all.  `formal-shlex` runs the
              # host-import census's cheapest reachable row (61 re-splits and
              # 1142 answers against CPython) and `formal-optional` is 22 cases
              # of build-and-run on two backends; 40 s and 13 s measured, and
              # NEITHER runs Lean, which is the only reason they can be in the
              # everyday loop at all.  What they protect is a representation:
              # a shell-quoting module that drops an unsafe byte, and a `None`
              # that is a word rather than an absence — both are programs that
              # build, run and answer wrongly.
              'formal-shlex', 'formal-optional',
              # …and the four the bucket census named (TEST_formal_tests_registered_in_no_bucket, 2026-11-12):
              # registered by 0bf96e814, c7f641b19 and 4f0755020 and in no bucket, so no run executed them. Each
              # measured alone at about 1 s, 0.0x GB, `preflight` only: NONE runs Lean, so they belong here.
              'formal-try-model', 'formal-eh-tables',
              'formal-once-bound-strings', 'formal-str-trim-runtime',
              # …and the third file the estate check named (2026-10-04, on the
              # merge of the formal20 batch), measured at 0.08 s and 0.03 GB —
              # the cheapest thing registered in this bucket by an order of
              # magnitude, and the reason it is here rather than in
              # `test_suite.py`'s UNREGISTERED. It pins
              # `formal/model.py::iter_statement_nodes` against the full walk
              # over the node shapes that made the first version of it wrong (a
              # class nested in a method, an `except` arm, a `match` arm), and a
              # missed assignment there is two real struct fields sharing one
              # slot, so this is a coverage hole and not a stale entry — which
              # is the distinction `test_suite.py` draws between registering a
              # file and excusing one. Also in `proofs`, like the two above it,
              # and `formal-glob` is deliberately NOT here (31.8 s, two machines
              # per group).
              'formal-field-walk',
              # …and `formal-receiver-position`, 38 cases on both backends at
              # 16 s and 0.05 GB with no Lean. It is here because of what
              # happened to it rather than what it is: it carried an `expect=`
              # whose three forgiven cases stopped failing, so `proofs` — the
              # only bucket that ran it, and a bucket nobody runs — reported it
              # red as "marked expect=… but it PASSES". A marker nobody can
              # observe rotting out is not a marker, so the job joined the
              # everyday gate with the marker removed and the reasons for both
              # written at its registration. `formal-read-before-store` (8.5 s)
              # and `formal-receiver-spelling` (2.8 s) are the two beside it on
              # cost; the subject — a frame address at an argument position of a
              # specialization — is the reason it is not merely another row here.
              'formal-receiver-position',
              # …and `formal-bracketed-method-field-set`, 26 rows at 3.7 s and
              # 0.05 GB. It is here for the same reason as the row above and one
              # more: its four ask-COUNT rows were red on all four, in no bucket,
              # and so nothing in the everyday gate ever saw that the store
              # census a struct's field set is derived from could have become a
              # per-method-squared one. `formal-field-walk` is its subject-mate
              # and its neighbour — the statement walk that census reads through.
              'formal-bracketed-method-field-set',
              # …and `formal-reproducible`, whose 12 builds cost 3.9 s and
              # 0.1 GB with no Lean — `formal-field-walk`'s cost class and its
              # subject's importance: it is the only formal job that compares
              # BYTES, so it is the only one that can see an emitter change
              # which leaves every computed answer right. It is here beside the
              # others because `proofs` is the whole formal picture in one
              # bucket, and in `check` for `formal-sys`'s reason: no Lean, four
              # seconds.
              'formal-reproducible',
              # …and `formal-lean-proof-memory-ceiling`, registered 2026-12-24:
              # 27 unittest cases, ~6 s / 0.3 GB, no Lean — the only check that
              # compares the committed proof peak records against the current
              # emitter, and the one that was RED with no job running it.
              'formal-lean-proof-memory-ceiling',
              # …and `selfhost-struct-layout-map`: a pure source-text reader
              # (0.0 GB, sub-second, no build) in the everyday loop rather
              # than in `regressions` because GATE registration is exactly
              # the point — it was registered nowhere, which is why
              # `ComptimeVarStmt.comptime_params` sat absent from the emitted
              # self-host C struct and no `make` ever reported it. A field
              # without a row is dropped from the struct the next reader of
              # it makes gcc reject, so the everyday gate has to see the next
              # one (bug doc deleted with the fix, 2026-11-21).
              'selfhost-struct-layout-map', 'selfhost-sig-types-declared',
              'dotted-module-global-accessor', 'importer-param-forwarder', 'imported-default-padding',
              'tagged-select-no-none', 'selfhost-class-tables-literal',
              'sys-maxsize-value', 'uncompiled-marker-alias',
              'presence-helpers-annotated', 'runtime-function-not-prefix',
              'method-none-default-boxed', 'tagged-param-forwarded',
              'ctx-params-annotated', 'presence-store-before-mint',
              'call-node-params-annotated', 'itcursor-cursor-for',
              'annotated-self-field-struct', 'module-alias-class-method'],

    # The orchestrator's own tests (the swarm, the registry, reclass, landing).
    # Deliberately NOT in `check` (and so not in `gate`, which is `check` plus
    # the heavy steps): they exercise tools/swarm.py's git-facing passes and
    # the fleet registry, and `make check` must not be in the business of
    # spawning git or touching checkout/fleet state — the default loop needs no
    # git binary at all. The tests stub `_git` and the registry, but that is a
    # property of the tests, not something a category boundary should rely on.
    # Run them explicitly: `make check-orchestrator`.
    'orchestrator': ['dead-worker-state', 'gate-files', 'land-doc', 'done-ratchet-landing', 'refill-claim-blocked',
                     'control-enqueue-meta', 'control-probe-backoff', 'swarm-reclass-busy-set', 'swarm-replan', 'swarm-rescue', 'swarm-why',
                     'sync-restart-guards'] + ['orch-chain-cap', 'orch-claim-release', 'orch-control-branch-retire', 'orch-control-cleanup', 'orch-control-norm-claim', 'orch-control-prune-unmerged', 'orch-control-retire-landed', 'orch-finishing-first', 'orch-gate-doc', 'orch-gate-ledger', 'orch-integrate-deadline', 'orch-integrate-dryrun', 'orch-integrate-probe-loop', 'orch-land-master-moved', 'orch-orch-fixes', 'orch-orch-review', 'orch-orchestration-formal-unlanded-task-state', 'orch-proof-review', 'orch-stash-ff', 'orch-swarm-log-quiet', 'orch-verify-lock'],

    # Per-bug regression pins from the same audit; explicit, not in `check`.
    'regressions': ['reg-align-decorator-literal-diagnostic', 'reg-align-decorator-parametric-diagnostic', 'reg-align-decorator-part1-storage', 'reg-analyzer-build', 'reg-binding-deferral-diagnostic', 'reg-class-rebind-late-binding', 'reg-codegen-drop-unreferenced-unimpl-stubs', 'reg-codegen-enumerate-unpack-shadow-store-cast', 'reg-codegen-erased-container-values', 'reg-codegen-import-extern-annotated-ptr-return', 'reg-codegen-import-extern-unannotated-param-dropped-arity', 'reg-codegen-local-bindings-cache', 'reg-comptime-bound-bracket-arg', 'reg-signature-bound-evidence-diagnostic', 'reg-codegen-local-generic-float-literal', 'reg-codegen-tuple-slot-scalar-beside-list', 'reg-comptime-float-condition-diagnostic', 'reg-conditional-conformance-declaration-diagnostic', 'reg-conditional-conformance-synthesis-diagnostic', 'reg-conforms-to-condition-diagnostic', 'reg-constrained-paren-diagnostic', 'reg-contains-method-diagnostic', 'reg-dict-mixed-join', 'reg-dict-slot-read-bug', 'reg-dict-slot-read-bug-demo', 'reg-dict-slot-read-selfhost-modules', 'reg-docstring-mojo-blocks', 'reg-docstring-self-import', 'reg-elaboration-recursion-diagnostic', 'reg-float-return-beside-tuple-return', 'reg-gate-rthdrscan', 'reg-signature-diagnostic-anchors', 'reg-stdlib-import-extern-variadic', 'reg-gimple-function-scoped-alias-extern', 'reg-gimple-function-scoped-import-extern', 'reg-gimple-imported-container-global-field', 'reg-gimple-set-op-boxed-operand-ptr', 'reg-gimple-symbol-decl-agreement', 'reg-inferred-param-dependency-diagnostic', 'reg-inferred-where-clause-diagnostic', 'reg-interp-list-ctor', 'reg-interpreter-assert-message', 'reg-interpreter-constrained-diagnostic', 'reg-keyword-identifier-collision', 'reg-issubclass-builtin', 'reg-isinstance-class-value', 'reg-mojoc-dual-mount-import', 'reg-gates-off-entries-name-a-doc', 'reg-selfhost-closure-parses', 'reg-candidate-selection-diagnostic', 'reg-diagnostic-format-modular', 'reg-diagnostics-in-missing-locs', 'reg-fieldwise-init-and-deprecated-conversion', 'reg-inferred-generic-statement-call', 'reg-invalid-downcast-build', 'reg-overload-diagnostic', 'reg-predicate-where-diagnostic', 'reg-srcless-package-diagnostics', 'reg-static-call-diagnostics', 'reg-trait-comptime-member-untyped', 'reg-trait-generic-method-alpha-rename', 'reg-trait-imported-diagnostic', 'reg-trait-members-diagnostic', 'reg-trait-requirements-diagnostic', 'reg-where-clause-diagnostic', 'reg-stdlib-dylib-degraded-module', 'reg-dylib-module-isolation', 'reg-stdlib-syntax-tanh', 'reg-binding-evidence', 'reg-bool-or-mixed-containers', 'reg-codegen-yield-from-walk-ast-memo', 'reg-codegen-module-alias-global-read', 'reg-codegen-module-attr-module-value', 'reg-gimple-mixed-field-names', 'reg-gir-stage7-build-api', 'reg-measure-proof-peaks', 'reg-function-body-alias-class-import', 'reg-mojoc-implicit-default-conformance', 'reg-mojoc-import-conformance', 'reg-mojoc-synthetic-signature-default', 'reg-stdlib-syntax-variant', 'reg-line-directives-per-generated-line', 'reg-linked-list-hash-equality', 'reg-lsp-error-recovery-part2', 'reg-lsp-error-recovery-part3', 'reg-lsp-error-recovery-parser', 'reg-match-class-pattern-match-args', 'reg-mixed-kind-name-representation', 'reg-mlir-annotation-diagnostic', 'reg-module-globals-compiled', 'reg-mojoc-precompile-signature', 'reg-nested-generator-for-in-coroutine', 'reg-nested-generator-yield-from-in-coroutine', 'reg-os-path-split-word-truthy', 'reg-paren-ternary-gimple-operand', 'reg-parser-error-recovery-part1', 'reg-peek-result-print-link', 'reg-peekable-iterator-link', 'reg-python315-disjoint-bases', 'reg-python315-lazy-imports', 'reg-sibling-ast-name-collision', 'reg-tagged-container-corpus', 'reg-tagged-mixed-readsites', 'reg-interp-call-kwargs-printf', 'reg-bare-object-ctor-no-stub', 'reg-globals-in-function-scope', 'reg-imported-global-stub', 'reg-codegen-imported-method-none-return', 'reg-codegen-imported-float-slots', 'reg-codegen-dataclass-defaults', 'reg-system-struct-helpers-compile', 'reg-dylib-no-globals-module-object', 'reg-dylib-warnings-extern-spelling', 'reg-inline-extern-home-struct-spelling', 'reg-str-pool-registration-ctor',
     'reg-comptime-member-monomorphized-instance', 'reg-mid-gate-kinds-bug', 'reg-module-alias-function-value', 'reg-module-attr-module-call', 'reg-selfhost-iter-structdefs-no-nested-gen', 'reg-star-reexport-resolution', 'reg-where-alias-diagnostic', 'reg-where-message-diagnostic'],


    # CLAUDE.md's documented quality gate, in full: the everyday gate, plus
    # every step that is slow, memory-hungry, or both. The heavyweight steps
    # are exclusive, so `gate` is safe to leave running on a 128 GB box even
    # though it will touch it — and, since the classes were assigned from
    # measured peaks, what it touches is bounded by those measurements rather
    # than by the shape the workloads resemble.
    # The second bootstrap: per-module dylibs built, then used. NOT in `check`
    # or `gate` (the toy test is in `check`; the two heavy phases are ~25 min
    # and ~hours). `make bootstrap-dylib`.
    'bootstrap-dylib': ['bootstrap-dylib-toy', 'bootstrap-dylib-build', 'bootstrap-dylib-use'],

    'gate': ['check', 'coroutine', 'stdlib', 'native', 'bootstrap'],

    # The 3-stage self-hosting chain and its verification, as a dependency
    # graph. `make bootstrap`.
    'bootstrap': ['bootstrap-clean', 'bootstrap-stage1-dumps',
                  'bootstrap-stage1-transitive', 'bootstrap-stage2-cc',
                  'bootstrap-stage2-dumps', 'bootstrap-stage2-transitive',
                  'bootstrap-stage3-dumps', 'bootstrap-stage3-transitive',
                  'bootstrap-verify', 'bootstrap-validate', 'tsolve-report'],

    # The self-hosted binary's own compiled (native) codegen, as opposed to
    # the python-interpreted reference every other test drives. Overlaps
    # `bootstrap` in `mojoc` only, and running both runs it once.
    'native': ['mojoc', 'ab-native', 'native-dumpfull', 'selfhost-memory', 'selfhost-memory-fire'],

    # The two stdlib build gates: the from-scratch dylib (whose "fell back to
    # source" count is the signal) and the whole-tree syntax check.
    'stdlib': ['stdlib-dylib', 'stdlib-syntax'],
    # The stdlib test/benchmark corpus, through interpreter and JIT. Not part
    # of the gate: it is a much longer sweep than a build check.
    'stdlib-corpus': ['stdlib-tests'],

    'proofs': ['formal', 'formal-call-proofgen', 'formal-nested-walk',
               'formal-run', 'formal-globals', 'formal-dylib', 'formal-imports',
               # The same container from the OUTSIDE: `formal-dylib` checks the
               # emitted library, this one binds it and calls it. Beside it rather
               # than after it, because a boundary that LINKS and answers wrong is
               # a failure neither of the other two can see.
               'formal-interop',
               'formal-sweep', 'formal-sweep-truth',
               'formal-link-accounting', 'formal-re', 'formal-runtime-link',
               'refusal-taxonomy', 'comptime-parity',
               'returned-frame-layout', 'formal-x86',
               'formal-x86-cost-baseline',
               'formal-lean-proof-memory-ceiling',
               'formal-x86-endtoend', 'formal-x86-model',
               'formal-x86-machine-model',
               # The eight host-module suites registered above. The four in
               # `check` are named here too so `proofs` is the whole formal
               # picture in one bucket, which is what a reader of this list is
               # asking; expansion schedules each test once per run, so being
               # in both costs nothing.
               'formal-os', 'formal-sys', 'formal-frame-len', 'formal-time',
               'formal-argparse', 'formal-hashlib', 'formal-toplevel',
               'formal-struct',
               # The four that arrived after the count of eight, the same way:
               # the whole formal picture in one bucket, which is what a reader
               # of this list is asking. Expansion schedules each test once per
               # run, so being in `check` too costs nothing.
               'formal-dataclasses', 'formal-namedtuple', 'formal-module-attr',
               'formal-os-backing',
               # …and the two that arrived with master's formal20 batches on
               # 2026-10-04 unregistered, registered above with their
               # measurement beside them.
               'formal-field-walk', 'formal-glob',
               # …and `formal-shlex`, which arrived with its module in the same
               # merge and was in neither a bucket nor `UNREGISTERED` until the
               # estate check named it.  In `check` rather than only `proofs`
               # because it runs no Lean: the 61 re-splits and 1142 answers
               # against CPython cost seconds, and a shell-quoting module nobody
               # runs is the hole the check exists to close.
               'formal-shlex',
               # …and `formal-optional`, whose 22 cases on two backends cost
               # 11.4-13.0 s and no Lean — the `formal-admitted` class, and in
               # `check` for that reason rather than only in `proofs`.  What it
               # protects is `None` being a WORD: a niche representation is the
               # difference between an absent value and a value, and a wrong one
               # is a program that runs and answers the wrong thing.
               'formal-optional',
               # …and `formal-host-import-wall`, which arrived with
               # `work/formal27-6`'s tool in neither a bucket nor
               # `UNREGISTERED`. It pins WHICH READERS
               # `tools/formal_host_import_wall.py` asks and not the numbers it
               # prints, and it is in `check` rather than only here for the
               # `formal-field-walk` reason: no build, no Lean, 0.36 s.
               'formal-host-import-wall',
               # …and `formal-host-import-shapes`, the wall's measurement, in
               # both buckets for the same reason the wall is in both: `proofs`
               # is the whole formal picture in one bucket, and the wall's row
               # above is its sibling. Named 2026-10-28, gate triage, with the
               # row in `check` beside it.
               'formal-host-import-shapes',
               # …and `formal-per-struct-asks`, in both buckets for the
               # `formal-field-walk` reason — the estate check named it in NO
               # bucket and NO `UNREGISTERED`, and at 0.96 s with no build an
               # excuse is the wrong answer.
               'formal-per-struct-asks',
               # …and the two that arrived with the formal3 batch and were in
               # NO bucket and NO `UNREGISTERED`, which is what the estate check
               # in `suite-self-test` was reporting — and it is a FAIL on a test
               # that is in `check`, so it was red in the everyday loop and not
               # only in `make gate`. `formal-read-before-store` is a pure unit
               # test of `model.read_before_store` against CPython (61 shapes, no
               # builds); `formal-receiver-spelling` builds and runs three
               # images. Both measured green one at a time before being named
               # (10.9 s / 0.0 GB and 6.0 s / 0.1 GB), and both cost less than the
               # four formal host-module suites already in this list. Registering
               # rather than marking is the project's own rule; the bug doc that
               # asked for it is deleted with this.
              'formal-read-before-store', 'formal-receiver-spelling',
               # The ten the batch merge left unregistered, so `proofs` is
               # where the whole formal picture is and these were the ten
               # missing pieces of it. `formal-value-model` and
               # `formal-receiver-position` are two of the largest formal
               # bodies of test in the tree, so the gap was not marginal.
'formal-external-call', 'formal-json', 'formal-pathlib',
                'formal-method-param-field', 'formal-receiver-position',
                'formal-small-hosts', 'formal-specialization', 'formal-template-overloads', 'formal-frame-call-operands',
                'formal-writable-print',
                'formal-monomorph', 'formal-operators', 'formal-key-text',
                'formal-simd-vectors',
                'formal-kept-blocks',
                'formal-printed-kinds',
                'formal-python-containers', 'formal-one-source',
                'formal-object-libraries', 'formal-library-modules',
                'formal-last-words',
                'formal-text-values',
                'formal-reserved-register',
                 'formal-target-queries', 'formal-value-model',
                 'formal-pydiff-ratchet', 'formal-python-objects',
                 'formal-x86-dylib',
                # …and the one the estate check named on the merge of the
                # formal5 batch: `test_formal_core_hostmods.py` came with
                # `work/formal5-hostmods-core` and was named by no bucket.
                # `proofs` rather than `check` because it builds and EXECUTES a
                # formal image per group and its subject is a host module's
                # answers rather than a static shape; 25 s and 0.1 GB measured,
                # which is the cost class of `formal-json` above.
'formal-core-hostmods',
                # …and the one the estate check named on the merge of
                # `work/formal8-4` (2026-10-03): `test_formal_typed_flag.py`
                # came with that branch and was named by no bucket and by no
                # `UNREGISTERED` excuse. `proofs` rather than `check` to stay
                # with its neighbours; it is the cheapest formal test in the
                # tree (0.64 s, 0.033 GB, no build and no Lean) so `check`
                # would be defensible too, and the choice is not worth a
                # second argument.
                'formal-typed-flag',
                # …and `test_formal_blob_contract.py`, which came with
                # `work/formal13-1` and was named by no bucket. Same shape of
                # thing as the one above and the same cost: 0.63 s and 0.036 GB,
                # a source check with no image and no Lean, so there is no
                # argument for `check` that does not apply equally to
                # `formal-typed-flag`.
                'formal-blob-contract',
                # …and the two `work/formal12-hostmods-subprocess` brought,
                # which that branch excused in `test_suite.py` and this merge
                # registers instead. `proofs` rather than `check` for
                # `formal-core-hostmods`'s reason and not `check`'s: they build
                # and EXECUTE a formal image per group on both backends, so
                # 35.8 s and 15.8 s is real work rather than an analysis.
                'formal-tempfile', 'formal-textwrap',
                # …and the census instrument, for `formal-call-proofgen`'s
                # reason and not `check`'s: it runs `compile_formal` with
                # `prove=True` over 60 items, so 22 of them build an image and
                # the `proof-crash` vs `proof-refused` distinction it pins is
                # only observable with the generator actually running.
'formal-proof-breadth-tool',
                # …and the proof REGRESSION ratchet with its instrument, in
                # `proofs` and not `check` for the reason the whole bucket
                # exists: both drive Lean. `formal-proof-census` runs all 52
                # examples through `compile_formal(prove=True, check=True)`
                # against a committed per-example baseline — the same
                # `formal/lean.py` bounds `formal` pays for, and `deps` on
                # `prooflib` for the same reason — and
                # `formal-proof-census-tool` is the cheap half (46 assertions,
                # no Lean, no build) that keeps that baseline honest.
                'formal-proof-census', 'formal-proof-census-tool',
                # …and the five the estate check named on the formal6 merge,
                # which is the same reason stated once more because it is now
                # the fourth time: four host-module differentials and the
                # admitted-contract ratchet, 7.0-34.5 s and 0.07-0.13 GB
                # measured. `proofs`, for the shape `formal-core-hostmods`
                # above gives — an image per group, executed, against CPython —
                # and not for the clock, because the clock does not agree: a
                # 34.5 s `formal-shutil` argues for `proofs` on cost and a
                # 7.0 s `formal-fcntl`, cheaper than the `formal-sys` that is
                # in both buckets, argues for `check`. What a test costs and
                # what it is ABOUT are different questions, and only the second
                # one should decide where it lives.
                # `formal-glob`, `formal-optional` and `formal-field-walk` are
                # named HERE, in the estate-check block above, each with its own
                # reason — this bucket is the whole formal picture in one place,
                # and expansion schedules a test once per run, so being in
                # `check` as well costs nothing. Spelled once per bucket rather
                # than twice in one: a name listed twice is a second comment
                # claiming the reader has been told something they have not,
                # which is what `test_suite.py`'s "the buckets: no name is in
                # one twice" checks.
                'formal-admitted', 'formal-fcntl', 'formal-math',
                'formal-shutil', 'formal-stat',
                # …and `formal-bracketed-method-field-set`, in `check` above
                # because 3.7 s is what that bucket costs for a field-set table,
                # and here because `proofs` is the whole formal picture.
                'formal-bracketed-method-field-set',
                # …and `formal-reproducible`, in both buckets for the same two
                # reasons stated once: it is cheap enough for the everyday loop
                # (3.9 s, no Lean) and it is the only formal job that compares
                # BYTES, so `proofs` is where the rest of the formal picture
                # lives and it belongs beside it.
                'formal-reproducible'],
    'x86': ['formal-x86', 'formal-x86-cost-baseline', 'formal-lean-proof-memory-ceiling',
            'formal-x86-endtoend', 'formal-x86-model',
            'formal-x86-machine-model',
            # The decoder, which is x86-64 coverage with no image in it: half a
            # second and one round-trip check, and registered with no bucket,
            # which is the same hole as the five in `check`.
            'x86-decode',
            # …and the two x86-64 jobs that were registered and run by nothing.
            # `x86-examples` builds and RUNS every formal/examples/*.mojo for
            # BOTH backends and compares them with each other, so it is the
            # only arm64-vs-x86-64 differential the examples have: 45/45 in
            # 29.6 s at 0.1 GB. In `check` as well, and the reason to name a
            # cheap test in two buckets is the reason `formal-os` and friends
            # are named twice: expansion schedules each test once per run, so
            # it costs nothing and both lists stay whole.
            'x86-examples',
            # `x86-containers` is the one member of this list that is NOT in
            # `check`, and it is here for a cost reason rather than a
            # correctness one: 60 whole programs per backend, each one built
            # and executed, measured at 4 minutes and 0.1 GB. `formal-argparse`
            # at 43 s is already "past what the everyday inner loop is for" and
            # that is the precedent; this is six times that. It is also the
            # only file in the tree that executes an x86-64 container operation
            # and checks what it computed, so between these two the bucket's
            # reason for existing is more than a model check. It is
            # `expect=`-marked for one case (`with 7 as y: x = y`, refused by
            # the read-before-store rule) and the marker is the reason it must
            # be RUN somewhere: a known failure that nothing runs can never be
            # observed going green, which is the whole argument for the
            # `the buckets:` checks in test_suite.py. Its marker states its
            # count.
            'x86-containers',
            # `formal-x86-parity` builds and RUNS every case on BOTH backends
            # against a CPython oracle, 30 s / 0.1 GB, and was in no bucket and
            # no exemption until 2026-10-06 — the same hole `x86-decode` and the
            # two examples jobs above had. It is the only two-architecture
            # differential over this construct corpus.
            'formal-x86-parity',
            # `runtime-fp16-param-x86-64`: the cold x86_64 `fire_runtime.c`
            # compile that died on `mojo_half_to_bits(__fp16 v)` (dbf65dd72's
            # `mojo_fp16_param_t` alias is the fix) — the only pin for it, in
            # no bucket until 2026-12-12. One clang cross-compile on Darwin,
            # skips elsewhere; in `check` too (see its registration).
            'runtime-fp16-param-x86-64'],
    # The compiled-path async/await and coroutine cluster. It was once ten
    # `expect=`-marked suites registered in NO bucket, so the gate walked past
    # ~69 declared failing cases and reported nothing, and no `expect=` anti-rot
    # could fire on any of them (that doc, deleted with the fix). Every job is a
    # real compile-and-run of Mojo source.
    #
    # The markers are ALL GONE (2026-12-05) and every job is green. Shortest
    # useful history: the 563ec43a rename sweep left `mojo.link_executable`
    # call sites behind (six suites went green that day); `gimple-async-runner`
    # dropped its marker on 2026-10-28 when it started pinning MOJO_CORO=cpp;
    # and `coro-future-await` is 18/18 (its 2-failing marker was stale). This
    # round closed a declaration-order defect that had kept the last shape
    # unbuildable: `asyncio.run(main())` at module scope materialises a
    # `MojoGenerator *` global in the `_<mod>_toplevel` struct, and that
    # struct was emitted before the section that introduced the opaque
    # typedef -- `unknown type name 'MojoGenerator'` at gcc. The typedefs now
    # ride the root preamble. `asyncio-run-module-scope` builds that shape
    # through the DEFAULT linked pipeline and is REGISTERED rather than left
    # to `_DECLARED_BY_RULE`'s `*_regress*` family, because it is 1.3 s and
    # 9 MB and it was the only thing in the tree building this shape end to
    # end.
    #
    # `coroutine` is in `gate`. With no `expect=` marker left, its tally is an
    # ordinary green/red verdict; it is still not merged into `check` because
    # the compile-and-run cost below is not what the everyday loop should pay.
    #
    # Measured one at a time under `tools/memslot.py --gb 8`; `mem` is `tiny`
    # (0.0-0.2 GB each, against the `small`/8 GB they carried while ungated):
    #   gimple-async-runner  41.4 s  0.1 GB  40 passed   (green since 2026-10-28)
    #   coro-detached-async  2.2 s  0.1 GB   2 passed   (was red: stale mojo_coro.c paths)
    #   async-void-return    3.3 s  0.1 GB  12 passed   (green 2026-10-29;
    #                                       import-time MOJO_CORO leak fixed)
    #   coro-future-await   11.6 s  0.1 GB  18 passed   (green; was 2 failing)
    #   async-with-lock-guard 2.7 s 0.1 GB   3 passed
    #   mutable-async-capture 2.7 s 0.1 GB   2 passed
    #   transitive-closure-capture 2.7 s 0.1 GB  2 passed
    #   nested-async-generic 3.3 s 0.1 GB    3 passed
    #   taskgroup            3.2 s  0.2 GB   3 passed
    #   async-runtime-scaffold 1.7 s 0.2 GB 11 passed
    # ~35 s in total, against a gate whose slowest everyday members are minutes
    # each, so the added wall time is stated here rather than left to be
    # discovered.
    'coroutine': ['coro', 'coro-nested-capture',
                  'gimple-async-runner', 'coro-detached-async',
                  'async-with-lock-guard', 'mutable-async-capture',
                  'transitive-closure-capture', 'async-void-return',
                  'nested-async-generic', 'taskgroup',
                  'async-runtime-scaffold', 'coro-future-await',
                  'asyncio-run-module-scope'],
    'smoke': ['preflight', 'suite-self-test', 'memslot'],
    'ab': ['ab-clean', 'ab-aside', 'ab-bside', 'ab-compare'],
}

# The trait-conformance part 5 regression runs with the other cheap
# declaration-time diagnostics on every gate. It is added here rather than
# inside the `check` literal because that literal is a single ~4 KB line every
# parallel branch rewrites, so an edit there is a guaranteed merge conflict
# for the one entry it adds.
BUCKETS['check'].append('binding-evidence')
BUCKETS['check'].append('gates-bootstrap-not-off')
BUCKETS['check'].append('gates-runtime-not-off')
BUCKETS['check'].append('closure-address-of-capture')
BUCKETS['check'].append('codegen-container-param-unknown-arg')
BUCKETS['check'].append('regression-param-callee-unpack-spread')
BUCKETS['check'].append('regression-stdlib-closure-shapes')
BUCKETS['check'].append('comptime-generic-alias-fold')
BUCKETS['check'].append('extend-register-refusal')
BUCKETS['check'].append('gates-coro-jobs-not-off')
# The pure-parser `_ParamFlow` cycle pin; its registration above says why
# `check` and not `coroutine`.
BUCKETS['check'].append('coro-paramflow-cycle')
BUCKETS['check'].append('stdlib-import-suffix')
BUCKETS['check'].append('stdlib-syntax-quick-bench-math')
BUCKETS['check'].append('land-doc-summary')
BUCKETS['check'].append('arms-extracted')
BUCKETS['check'].append('gimple-cpp-core-arms')
BUCKETS['check'].append('dylib-generic-instances')
BUCKETS['check'].append('import-overload-choice')
BUCKETS['check'].append('out-param-local')
BUCKETS['check'].append('interp-list-ctor')
BUCKETS['check'].append('module-globals-compiled')
BUCKETS['check'].append('mojoc-precompile-signature')
BUCKETS['check'].append('stdlib-syntax-variant')
BUCKETS['check'].append('function-body-alias-class-import')
BUCKETS['check'].append('mojoc-import-conformance')
BUCKETS['check'].append('mojoc-synthetic-signature-default')
# The two pure-Python pins the estate check named as run by nothing; their
# registrations above say what each one reads.
BUCKETS['check'].append('bootstrap-stage2-dumps-t-print')
BUCKETS['check'].append('type-lattice-predicates')
BUCKETS['check'].append('gir-builder')
# The ELF pins registered beside formal-x86-dylib above; `check`
# because each runs in seconds, in-process, with no Lean and no toolchain
# build (the bind pin SKIPs 0/0 on darwin by design, exit 0; the runtime-run
# pin's execution half likewise SKIPs on darwin and runs on a Linux host).
BUCKETS['check'].append('formal-elf-runtime-bind-wiring')
BUCKETS['check'].append('formal-elf-exit-status')
BUCKETS['check'].append('formal-elf-needed-roundtrip')
BUCKETS['check'].append('formal-elf-runtime-bind')
BUCKETS['check'].append('formal-elf-runtime-run')
BUCKETS['check'].append('mojoc-implicit-default-conformance')
BUCKETS['check'].append('trait-comptime-member-conformance-diagnostic')
BUCKETS['check'].append('compiler-source-names-bound')
BUCKETS['check'].append('toplevel-var-global-shadow')
BUCKETS['check'].append('int64-native-arith')
# The fp16-parameter pin; its registration above says why `check` (2.1 s, no
# Lean, no build) as well as `x86`.
BUCKETS['check'].append('runtime-fp16-param-x86-64')
# The tree-wide run-budget pin (GATE_run_wall_budget_still_load_reachable
# part23-part10): a run bounded by a WALL clock is a timeout the machine's load
# can reach, which is how a correct compiler got reported as a miscompile, so
# a run site belongs on `exec_budget.run_captured`/`run_program` (CPU-bounded).
# `--check-tree` is `exec_budget.py --check` over every `test_*.py` and
# `tools/*.py` -- the same corpus as `--census --run-budget`, through the one
# shared `census_paths()`, so the pin and the census cannot disagree about
# what a run site is. The census reached 0 in 2026-12-12's conversions, so
# this is the strict prohibition, not a ratchet: any site fails. Not cached:
# the input IS the whole tree's call sites, and a recorded PASS would replay
# over exactly the new site this pin exists to catch. ~1050 files parsed,
# a few seconds, 0.1 GB: a `check` member, not a heavy one.
test('exec-budget-check', [PY, 'exec_budget.py', '--check-tree'], mem='tiny',
     desc='every run site in test_*.py and tools/*.py is bounded by CPU time, '
          'not a wall clock (`exec_budget.run_captured`/`run_program`)')
BUCKETS['check'].append('exec-budget-check')

# The eight cheap green pins the estate check named as run by nothing
# (the 12-undeclared estate bug, fixed here 2026-12-13, lane a20n197).
# Each was measured bare alone under `tools/memslot.py --gb 8` on this tree
# before registration (memcap peak over the whole process tree):
#   ab-native-registration               0.7 s, 0.0 GB
#   async-gen-runtime-include            1.8 s, 0.1 GB
#   bytes-subscript-concat-frees         2.9 s, 0.2 GB
#   scalar-conv-frees-fresh-operand      3.4 s, 0.2 GB
#   returns-fresh-bytes-credit           6.7 s, 0.2 GB
#   fw-walker-scalar-entries             1.8 s, 0.1 GB
#   gir-part8-vararg-slot-empty-pack    16.4 s, 0.2 GB
#   gir-part4-part3-part3-bool-valued    0.7 s, 0.0 GB
# so every one is `tiny` (4 GB, the smallest class: 1.5x each measured peak
# is far inside it) and in `check`, the everyday loop. None is cached: each
# runs in seconds, so a recorded PASS buys nothing and would replay over
# exactly the compiler/registry inputs the pin exists to catch a change in.
# The other four files the estate check named are declared in
# test_suite.py's UNREGISTERED instead, each for a measured reason (red,
# minutes-long, or needing a built SELFHOST_OUT): see the block at the end
# of that table.
test('ab-native-registration', [PY, 'test_ab_native_registration.py'],
     mem='tiny',
     desc='the ab-native registration is enabled and its memwhy does not '
          'say the job is disabled (or cite a deleted part doc)')
BUCKETS['check'].append('ab-native-registration')
test('async-gen-runtime-include', [PY, 'test_async_gen_runtime_include.py'],
     mem='tiny',
     desc='a unit whose companion .cpp references the dyn-async runtime '
          'has the fire_async_runtime.h include in its main C')
BUCKETS['check'].append('async-gen-runtime-include')
test('bytes-subscript-concat-frees',
     [PY, 'test_bytes_subscript_concat_frees.py'], mem='tiny',
     desc='fresh bytes subscript/slice/concat/repeat operands are freed '
          'after the read that consumes them; bytearray() is credited fresh')
BUCKETS['check'].append('bytes-subscript-concat-frees')
test('scalar-conv-frees-fresh-operand',
     [PY, 'test_scalar_conv_frees_fresh_operand.py'], mem='tiny',
     desc='a fresh string/bytes operand of hash/int/float/len is freed '
          'after the read; a named or pooled operand keeps its owner')
BUCKETS['check'].append('scalar-conv-frees-fresh-operand')
test('returns-fresh-bytes-credit',
     [PY, 'test_returns_fresh_bytes_credit.py'], mem='tiny',
     desc='a callee returning a fresh-bytes expression is credited fresh, '
          'so read-once consumers release the result temp (declined shapes '
          'still alias)')
BUCKETS['check'].append('returns-fresh-bytes-credit')
test('fresh-return-transitivity',
     [PY, 'test_fresh_return_transitivity.py'], mem='tiny',
     desc='analyze_returns_fresh is transitive through a plain function '
          'call (direct, local-bound and two-hop wrappers credited; '
          'identity/decorated/cyclic callees decline)')
BUCKETS['check'].append('fresh-return-transitivity')
test('mkrf-cache-presence',
     [PY, 'test_mkrf_cache_presence.py'], mem='tiny',
     desc="module_gen _mkrf_round reads its memo by presence, not "
          ".get-is-None (compiled miss sentinel reached len())")
BUCKETS['check'].append('mkrf-cache-presence')
test('dict-get-none-compare',
     [PY, 'test_dict_get_none_compare.py'], mem='tiny',
     desc=".get()-bound is-None asks both miss conventions (typed NULL "
          "and boxed None); plain int 0 still is not None")
BUCKETS['check'].append('dict-get-none-compare')
test('closure-value-ctype-miss',
     [PY, 'test_closure_value_ctype_miss.py'], mem='tiny',
     desc="closure value_ctype answers via the str helper ('' on miss), "
          "never dispatching on the erased ClosureInfo word")
BUCKETS['check'].append('closure-value-ctype-miss')
test('infer-param-presence',
     [PY, 'test_infer_param_presence.py'], mem='tiny',
     desc="_infer_param_types reads _KNOWN_SIGS/_func_param_names by "
          "presence, never by .get() truthiness/is-not-None")
BUCKETS['check'].append('infer-param-presence')
test('dict-get-no-args',
     [PY, 'test_dict_get_no_args.py'], mem='tiny',
     desc="_infer_param_types does not count a zero-argument .get()/."
          "setdefault() call as dict evidence (dict.get() requires an "
          "argument, so param.get() names a struct method, not a dict); "
          "a Box.get() program builds per file and matches CPython, in "
          "the plain module order and with the querying TU's dispatcher "
          "registered first")
BUCKETS['check'].append('dict-get-no-args')
test('set-copy-none-sentinel',
     [PY, 'test_set_copy_and_none_sentinel.py'], mem='tiny',
     desc='set(x) over a tuple/list value converts by runtime kind '
          '(mojo_set_copy dispatch), and a None-sentinel parameter '
          'tri-state resolves (omitted/explicit) against CPython')
BUCKETS['check'].append('set-copy-none-sentinel')
test('cpp-minted-field-presence-assign',
     [PY, 'test_cpp_minted_field_presence_assign.py'], mem='tiny',
     desc='a self.<minted>=v store in a cpp-backend generator/async '
          'method carries its presence-set suffix (Instr.note form); '
          'the Instr+str form crashed asyncio.base_events standalone')
BUCKETS['check'].append('cpp-minted-field-presence-assign')
test('libc-dup-wrapper-mangling',
     [PY, 'test_libc_dup_wrapper_mangling.py'], mem='tiny',
     desc='a libc-named Mojo wrapper imported per-file (std.sys._libc dup/'
          'dup2 into std.io/assert_aborts) is called under its mangled '
          'home symbol at the definition types, never the orphan '
          'mojo_dup spelling that aborted every dylib exe pre-main')
BUCKETS['check'].append('libc-dup-wrapper-mangling')
test('is-instance-arg-typing',
     [PY, 'test_is_instance_arg_typing.py'], mem='tiny',
     desc='an external <MojoClass>.interpreter._is_instance call passes '
          'its string literal as char * (annotated class_name param; '
          'unannotated, the temp-gen registration coerces it to int64_t)')
BUCKETS['check'].append('is-instance-arg-typing')
test('fw-walker-scalar-entries', [PY, 'test_fw_walker_scalar_entries.py'],
     mem='tiny',
     desc='the fw census walkers stop at scalar list/tuple entries and '
          'still collect decls, escapes and pattern names past them')
BUCKETS['check'].append('fw-walker-scalar-entries')
test('gir-part8-vararg-slot-empty-pack',
     [PY, 'test_gir_part8_vararg_slot_empty_pack.py'], mem='tiny',
     desc='a *extra slot with no extra arguments holds an empty tuple, '
          'never a padded 0 (params/30 shapes against CPython)')
BUCKETS['check'].append('gir-part8-vararg-slot-empty-pack')
test('gir-part4-part3-part3-bool-valued',
     [PY, 'test_gir_selfhost_worklist_part4_part3_part3.py'], mem='tiny',
     desc='the _bool_valued record and lookup sides key by the name text '
          '(modelled compiled path flips i->b; reference path unchanged)')
BUCKETS['check'].append('gir-part4-part3-part3-bool-valued')
test('gir-closure-decline-dict-spread',
     [PY, 'test_gir_dict_spread_closure_decline_callsites.py'], mem='tiny',
     desc='a closure call with a run-time `*spread` beside `**d` binds the dict by name '
          '(compiled and interpreted output against CPython)')
BUCKETS['check'].append('gir-closure-decline-dict-spread')
test('gir-static-star-spread-is-positional',
     [PY, 'test_gir_spread_static_literal_args.py'], mem='small',
     desc='`f(*[1, 2])` is `f(1, 2)` for free, method, constructor and imported callees, '
          'including CPython TypeError on a wrong constructor arity')
BUCKETS['check'].append('gir-static-star-spread-is-positional')
test('weak-stub-drop', [PY, 'test_weak_stub_drop.py'], mem='tiny',
     desc='dropping unused weak stubs never drops a module part that merely holds one')
BUCKETS['check'].append('weak-stub-drop')
test('annotated-self-field', [PY, 'test_annotated_self_field.py'], mem='small',
     desc='`self.x: dict = other.attr` keeps the annotated container type')
BUCKETS['check'].append('annotated-self-field')
test('ratchet-cases', [PY, 'tools/ratchet.py', 'cases'], mem='small',
     desc='small compiled-vs-CPython programs reduced from self-host defects; known '
          'failures are listed in tools/ratchet_cases/KNOWN_FAILING and only shrink')
BUCKETS['check'].append('ratchet-cases')
test('selfhost-alias-global', [PY, 'test_selfhost_alias_global.py'], mem='small',
     desc='`alias.GLOBAL.method()` in the compiler sources reads the global, not 0')
BUCKETS['check'].append('selfhost-alias-global')
test('gimple-stub-filter', [PY, 'test_gimple_stub_filter.py'], mem='small',
     desc='no weak stub for a name only spelled in a literal, comment or declarator')
BUCKETS['check'].append('gimple-stub-filter')

# reg-nested-generator-yield-from-in-coroutine promoted from `regressions`
# alone: its negative pin went stale unobserved because no gate ran it
# (bug doc deleted with the re-pin, 2026-12-14). Measured bare under
# `tools/memslot.py --gb 8` on this tree: 2.2 s warm, 0.1 GB peak across the
# tree (cold, the shared stdlib-dylib build dominates: 2m50 s, 1.0 GB peak;
# the stamp answers every later build), so `tiny` and in `check`, the
# everyday loop. It stays in `regressions` too.
BUCKETS['check'].append('reg-nested-generator-yield-from-in-coroutine')

# reg-gimple-symbol-decl-agreement promoted from `regressions` to the everyday
# loop on the same precedent: a pin no gate runs goes stale unobserved — this
# one sat in UNREGISTERED as a "standalone" test and was RED (231 shape
# disagreements, 77 CYCLE-tagged) on every lineage without aa0015aa2's ()/(...)
# normalisation, and no gate ever saw that red. Measured bare under
# `tools/memslot.py --gb 8` on this tree: 1.1 s, 0.2 GB peak, `compile_to_gimple`
# in-process only — `tiny` and in `check`. It stays in `regressions` too.
BUCKETS['check'].append('reg-gimple-symbol-decl-agreement')

# A name that is both a bucket and a test would make `suite.py <name>` mean
# whichever one won the lookup, silently. There is no good reason to want one,
# so refuse it at import.
_clash = sorted(set(BUCKETS) & set(REGISTRY))
if _clash:
    raise SystemExit(f"suite.py: name(s) used for both a bucket and a test: "
                     f"{_clash}")
for _bucket, _members in BUCKETS.items():
    for _m in _members:
        if _m not in REGISTRY and _m not in BUCKETS:
            raise SystemExit(f"suite.py: bucket {_bucket!r} lists {_m!r}, "
                             f"which is neither a test nor a bucket")

# Environment variables forwarded to `make` for driver='make' tests, so
# `BOOTSTRAP_OPT=-O2 tools/suite.py bootstrap` keeps working through the
# runner instead of having to be re-implemented on this side.
MAKE_VARS = ['MEMLIMIT_GB', 'BOOTSTRAP_OPT', 'BOOTSTRAP_RT_OPT', 'MOJO_OPT', 'GCC_MP15']


# ── Screen vs. log ───────────────────────────────────────────────────────────
# The screen answers one question — did anything break, and what — so it stays
# short enough to read while a 40-minute gate runs. The log file answers the
# other one ("what exactly happened, in order"), so it gets everything: a PASS
# line per job with its full argv, exit code, duration and measured peak, the
# complete output of anything that failed, the reason for every skip, and the
# environment the run happened in. Nothing that gets thrown away is lost, it
# just goes to the file.
#
# One exception, which is not an exception but the file's own lifetime: the
# rolling log is rewritten at the start of the NEXT run, so on its own it
# cannot answer "what failed last time" a day later. A run that is not clean
# therefore also leaves a copy at a head-named sibling path (`Log.preserve`);
# a clean run keeps overwriting the one rolling file as before.
def _repo_head9():
    """The first 9 characters of HEAD, or 'unknown' outside a git checkout:
    enough to name the commit a transcript belongs to, short enough to type."""
    try:
        out = subprocess.run(['git', '-C', REPO, 'rev-parse', 'HEAD'],
                             capture_output=True, text=True,
                             timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    return out[:9] if out else 'unknown'


def _preserved_log_path(path, head):
    """The sibling path a non-clean run's transcript is preserved at:
    `build/suite.log` -> `build/suite-<head>.log`, and likewise for any
    `-o` path, so the guarantee is a property of the log rather than of
    one caller remembering to choose a path nobody else rewrites."""
    directory, base = os.path.split(path)
    stem, ext = os.path.splitext(base)
    name = f'{stem}-{head}{ext or ".log"}'
    return os.path.join(directory, name) if directory else name


class Log:
    def __init__(self, path, quiet=False):
        self.path = path
        self.quiet = quiet
        self.fh = None
        self.preserved_path = None
        if path:
            os.makedirs(os.path.dirname(os.path.join(REPO, path)) or '.',
                        exist_ok=True)
            self.fh = open(os.path.join(REPO, path), 'w', encoding='utf-8')

    def line(self, msg=''):
        """Log only. PASS lines and per-job transcripts live here."""
        if self.fh:
            self.fh.write(str(msg).rstrip('\n') + '\n')
            self.fh.flush()

    def notice(self, msg='', force=False):
        """Log *and* print: anything the reader must see without opening a
        file — failures, skips, a resource breach, the tally.

        `force` ignores -q, for the cases where staying quiet would be
        actively misleading (a run that cannot proceed as asked).
        """
        self.line(msg)
        if force or not self.quiet:
            print(msg, flush=True)

    def raw(self, text):
        """Verbatim block into the log (a failing job's whole output)."""
        if self.fh and text:
            self.fh.write(text if text.endswith('\n') else text + '\n')
            self.fh.flush()

    def preserve(self):
        """Copy the log so far to its head-named sibling, and return that
        path (None when there is no log file to copy).

        This is the copy that survives: the rolling log at `self.path` is
        truncated by the next run that opens it, which is how the failure
        text of a gate red filed at one commit was gone by the time the
        doc was worked (2026-12-10, the `ptrreg` job). A later non-clean
        run at the SAME head overwrites the preserved copy -- it is the
        transcript of that commit's latest non-clean run, which is the
        one a reader a day later is looking for. Raises OSError on a
        failed copy; the caller reports it and the run's verdict stands.
        """
        if not self.path or not self.fh:
            return None
        dest = _preserved_log_path(self.path, _repo_head9())
        self.fh.flush()
        shutil.copyfile(os.path.join(REPO, self.path),
                        os.path.join(REPO, dest))
        self.preserved_path = dest
        return dest

    def close(self):
        if self.fh:
            self.fh.close()
            self.fh = None


def env_state(opts, names) -> "list[tuple[str, str]]":
    """What has to be recorded for this run to be reproducible later."""

    def first(*cmd):
        try:
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=20).stdout.strip()
            return out.splitlines()[0] if out else ''
        except (OSError, subprocess.SubprocessError):
            return '?'

    dirty = 'clean'
    if first('git', 'rev-parse', '--git-dir'):
        porcelain = subprocess.run(['git', 'status', '--porcelain'],
                                   capture_output=True, text=True,
                                   timeout=60).stdout.strip()
        dirty = f'{len(porcelain.splitlines())} uncommitted path(s)' if porcelain else 'clean'
    # The project's own resolution, not `command -v gcc`: build_config.find_gcc
    # is what every test in this repo actually compiles with, and a log that
    # named a different compiler than the one that ran would be worse than no
    # log at all.
    try:
        sys.path.insert(0, REPO)
        from build_config import find_gcc
        gcc = find_gcc()
    except Exception:                            # noqa: BLE001
        gcc = first('sh', '-c', 'command -v gcc-15 || command -v gcc')
    return [
        ('date', time.strftime('%Y-%m-%d %H:%M:%S %Z')),
        ('host', first('uname', '-n')),
        ('platform', first('uname', '-srm')),
        ('git HEAD', first('git', 'rev-parse', '--short', 'HEAD') or 'not a repo'),
        ('git tree', dirty),
        ('python', sys.version.split()[0]),
        ('gcc', gcc),
        ('jobs', str(opts.jobs)),
        ('MEMLIMIT_GB', os.environ.get('MEMLIMIT_GB', '') or '(unset)'),
        ('MEMSLOT_GB', f'{memslot_budget():g} of one machine-wide budget '
                       f'(MEMSLOT_BUDGET_GB)'),
        ('memslot held', f'{memslot.reserved_gb():g} GB already reserved'),
        ('selected', ', '.join(names)),
    ]


# ── Jobs ─────────────────────────────────────────────────────────────────────
class Job:
    __slots__ = ('spec', 'label', 'key', 'cmd', 'cwd', 'env')

    def __init__(self, spec, label=None, cmd=None, cwd=None, env=None):
        self.spec, self.label = spec, label
        self.key = f"{spec.name}:{label}" if label else spec.name
        self.cmd = list(cmd) if cmd is not None else list(spec.cmd)
        self.cwd, self.env = cwd, dict(env or {})

    @property
    def excl(self):
        return self.spec.excl


PASS, FAIL, SKIP, RESOURCE, TIMEOUT, ERROR, EXPECTED, DISABLED = (
    'pass', 'fail', 'skip', 'resource', 'timeout', 'error', 'expected',
    'disabled')
# Worst-first, so one bad job decides a multi-job test's verdict. A plain FAIL
# outranks a RESOURCE one: a wrong answer is a more actionable report than a
# process that ran out of memory. DISABLED is deliberately NOT in here: it is
# not a verdict ON a job (no job ran), so there is nothing for a fanout's
# cumulative fold to rank it against, and it is seeded into `state` by
# `execute` rather than settled by a worker thread.
_RANK = {PASS: 0, SKIP: 1, RESOURCE: 2, TIMEOUT: 3, ERROR: 4, FAIL: 5}


# ── The tally ────────────────────────────────────────────────────────────────
# What the summary line and the screen do with each status. `report` RENDERS
# this table rather than naming statuses inline, because the defect it exists
# for was a status the runner produced, announced on the screen, and then
# counted nowhere.
#
# Real, measured on a `gate` run of 2026-09-29: the log carried
#     [ 76/177] TIMEOUT sqliteruntime 600.1s  (0 running)
# and the run finished
#     suite: 30 passed, 0 failed, 5 skipped, 1 resource-capped,
#            2 expected-failure  (177 jobs, 0 replayed from cache, ...)
# with exit 0. 30+0+5+1+2 = 38, and 39 tests ran: the hang was in no counter,
# in no screen section, and did not fail the run — a job that vanished, which
# is the one outcome a tally exists to make impossible.
#
# One row per COUNTER, in the order the summary line reads, so the summary, the
# screen sections and the exit code are all rendered from the same table and
# cannot disagree about which statuses they cover.
#
#   count   wording in the summary line. The three primary verdicts are printed
#           at zero, because "0 failed" is the number a reader looks for; the
#           exceptions — a resource breach, a known failure, a hang, a disabled
#           test — print only when non-zero, because their absence is the
#           normal case.
#   statuses  the statuses this counter counts. The FIRST is the plain reading
#           of the section; a member in any other one is tagged with its status
#           in the listing, so a hang sitting among the failures is named as a
#           hang rather than as one more failing test.
#   header  the screen section that lists this counter's members, or '' for one
#           that is never listed (a pass).
#   fails   whether a member makes the run exit non-zero.
#
# A counter holds more than one status where a reader cannot tell them apart:
# FAIL and ERROR have always been one number, and a TIMEOUT joins them because
# a hang IS a failure (its own class, because "killed at its timeout" and
# "produced the wrong answer" are different bugs and a tally that merged them
# would hide which one a fix has to address; a failure, because a job killed at
# its timeout has reported nothing at all, so a run that hangs a test and exits
# 0 has silently not run the thing it was asked to run).
#
# The two `fails=False, zero=False` rows at the end — `expected-failure` and
# `disabled` — are both "we know, and the knowing is recorded". `expected` is
# the verdict of a test that RAN and failed; `disabled` is the state of a test
# that did not run at all, and it exists as a row rather than as an absence
# precisely so a registered-but-not-run test is still counted: a test that
# vanishes from the summary is how the 2026-09-29 TIMEOUT became invisible,
# and "we chose not to run this" is a decision a reader has to see, not a
# number that quietly goes missing.
class Verdict:
    __slots__ = ('count', 'statuses', 'header', 'fails', 'zero')

    def __init__(self, count, statuses, header='', fails=True, zero=True):
        self.count, self.statuses = count, tuple(statuses)
        self.header, self.fails, self.zero = header, fails, zero


TALLY = (
    Verdict('passed', (PASS,), fails=False),
    Verdict('failed', (FAIL, ERROR, TIMEOUT), 'FAILED'),
    Verdict('skipped', (SKIP,), 'SKIPPED', fails=False),
    Verdict('resource-capped', (RESOURCE,),
            'RESOURCE-CAPPED (not a verdict on the output)', fails=False,
            zero=False),
    Verdict('expected-failure', (EXPECTED,),
            'EXPECTED (known-broken, tracked not hidden)', fails=False,
            zero=False),
    Verdict('disabled', (DISABLED,),
            'DISABLED (not run: expected to fail, turns on when its bug is '
            'fixed)', fails=False, zero=False),
)

# Every status the runner can produce is counted by exactly one row, and every
# status a row names is one the runner can produce. Checked at import rather
# than trusted: a status added to `_RANK` and not to the tally is exactly the
# defect above, and refusing to start is the strongest form of "counted" — the
# runner cannot be used, `--list` included, in a state where it cannot account
# for one of its own verdicts.
#
# `PRODUCIBLE` is the one list, and it is spelled out rather than derived from
# `_RANK` because two of the statuses are not per-job verdicts at all: EXPECTED
# is a post-run fold over a job's verdict (`_apply_expectations`) and DISABLED
# is the absence of a job. A test reads this name instead of re-deriving the
# set, which is how the tally invariant ends up with two spellings.
PRODUCIBLE = set(_RANK) | {EXPECTED, DISABLED}
TALLY_ROW = {s: row for row in TALLY for s in row.statuses}
_mismatch = sorted(PRODUCIBLE ^ set(TALLY_ROW))
if _mismatch or len(TALLY_ROW) != sum(len(r.statuses) for r in TALLY):
    raise SystemExit(
        f"suite.py: the tally and the runner disagree about these statuses: "
        f"{_mismatch or '(a status is listed in two rows)'}\n"
        f"  the runner can produce: {sorted(PRODUCIBLE)}\n"
        f"  the tally counts:      {sorted(TALLY_ROW)}\n"
        f"  Every status needs exactly one Verdict row in TALLY.")

# The verdicts whose transcript must survive the next run, derived from the
# tally rather than spelled out a second time: the `failed` row plus
# `resource-capped`, whose transcript is the only evidence distinguishing a
# machine event (a compiler killed under load) from a source regression.
# EXPECTED is deliberately absent: it is a known failure the run still
# reports clean, and preserving on every gate that carries one would leave
# a head-named copy behind on every commit.
TRANSCRIPT_STATUSES = frozenset(
    status for row in TALLY if row.count in ('failed', 'resource-capped')
    for status in row.statuses)


def _transcript_must_survive(state):
    """Whether any test's verdict in `state` (name -> status) is one whose
    log transcript has to outlive the next run to the same log path."""
    return any(s in TRANSCRIPT_STATUSES for s in state.values())


class Result:
    __slots__ = ('status', 'secs', 'detail', 'cached', 'peak_gb', 'output')

    def __init__(self, status, secs=0.0, detail='', cached=False, peak_gb=None,
                 output=''):
        self.status, self.secs, self.detail = status, secs, detail
        self.cached, self.peak_gb = cached, peak_gb
        self.output = output


_NO_CAP_WARNED = False


def log_warn_no_cap(spec):
    """MEMLIMIT_GB=0 means "no ceiling anywhere" — say so once, loudly, at the
    point where a job would have been capped."""
    global _NO_CAP_WARNED
    if not _NO_CAP_WARNED:
        _NO_CAP_WARNED = True
        print(f'suite: {spec.name}: MEMLIMIT_GB=0 — running with NO memory '
              f'ceiling. Please watch the machine.', flush=True)


def build_cmd(job: Job, opts) -> list[str]:
    """The argv for a job, with its driver and memclass applied."""
    spec = job.spec
    cmd = list(job.cmd)
    fanout = isinstance(spec, Fanout)
    if fanout:
        pass                                    # already the bare command
    elif spec.driver == 'make':
        # Make's own job server, so a per-file A/B target gets real -j.
        # `spec.cmd` is the make TARGET(S) only, never the program: the argv
        # this builds already starts with `make`.
        cmd = (['make', f'-j{opts.jobs}']
               + [f'{v}={os.environ[v]}' for v in MAKE_VARS if os.environ.get(v)]
               + cmd)
    elif spec.cache:
        # Whole tests only, never a fanout item: a fanout's output artifact IS
        # its result, so a replayed cache hit would leave the artifact missing.
        # --rerun-failures: a cached PASS is replayed, a cached FAILURE is
        # re-run, because the cache key covers the files named in `extra` and
        # not the rest of the machine (a stale build/, a leftover module-cache
        # dir, the box itself).
        cmd = ([PY, 'checked_run.py', spec.name]
               + [a for f in spec.extra for a in ('--extra', f)]
               + [a for g in spec.extraglob for a in ('--extra-glob', g)]
               + ['--rerun-failures']
               + (['--no-cache'] if opts.no_cache else [])
               + ['--'] + cmd)
    if isinstance(spec, Spec) and spec.j:
        cmd = cmd + ['-j', str(opts.jobs)]
    # The ceiling goes on LAST, so it wraps the whole job as the runner
    # launched it: the `make` server and its `-j` children, the checked_run
    # cache wrapper, and the workload itself all sit inside the one tree
    # memcap measures. Every driver gets one, which is the point — a cap that
    # only the `mem` driver had made coverage a property of the DRIVER rather
    # than of the workload, and left peak measurement as a side effect
    # available to 5 of the 73 registered jobs.
    #
    # Fanout items included, which they were NOT: `build_cmd` guarded the whole
    # block with `isinstance(spec, Spec)`, so a fanout's `mem=` was validated,
    # printed by `--list`, and then never applied to anything. All three
    # `bootstrap-stage*-dumps` fanouts (45 jobs each, each one a `./mojoc
    # --dump` or `fire.py --dump` of one real source file) ran UNCAPPED while
    # the registry said `mem=module` — a cap that was documented in three
    # places and applied in none, which is worse than an absent one because it
    # reads as coverage.
    cls = memclass_for(spec)
    limit = memlimit(cls)
    if limit > 0:
        # ABSOLUTE, not repo-relative: a job may run in another directory
        # (bootstrap's stage1/stage2/stage3 trees), and `python3
        # tools/memcap.py` then resolves against THAT cwd and dies with
        # "can't open file .../stage1/tools/memcap.py" before the wrapped
        # command ever runs.
        # The wall-clock limit is the job's OWN timeout, so every wrapped job
        # names a real cap rather than inheriting memcap's 20-minute default:
        # a job the suite allows an hour must not be killed at twenty minutes.
        # It is the same number the runner arms, so the two agree.
        time_s = getattr(spec, 'timeout', None) or opts.timeout or DEFAULT_JOB_TIMEOUT_S
        cmd = [PY, os.path.join(HERE, 'memcap.py'),
               '--limit-gb', str(limit),
               '--time-limit-min', '%.4f' % (time_s / 60.0),
               '--label', job.key, '--'] + cmd
    elif not fanout or spec.mem:
        # A `cmd`/`make` job on the default class that resolves to 0 under
        # MEMLIMIT_GB=0 is the run-wide "no ceiling anywhere" switch, already
        # announced at startup; repeating it per job would be noise. A spec
        # that NAMED a class being overridden to nothing is worth a line, since
        # it means the number someone chose is not in force.
        log_warn_no_cap(spec)
    return cmd




# ── Content-addressed artifact cache ─────────────────────────────────────────
# For the steps whose product is a BINARY (`mojoc`, `stage2/mojo`), because
# that is where the minutes are and their inputs are exactly hashable. A miss
# costs a rebuild; a wrong hit is a wrong compiler, quietly, which is the worst
# failure a cache in this position can have — so the key is computed from the
# bytes of the real inputs plus the exact argv, never from a hand-maintained
# prerequisite list, and cas.selfhost_fingerprint() supplies the closure (see
# cas.py for why that is a different, and larger, input set than
# compiler_fingerprint(), and for the check that keeps it complete).
#
# What is deliberately NOT cached: the three stage trees. `verify`'s entire job
# is comparing stage1 against stage2 against stage3, so caching two of those
# three would make its comparison a fresh artifact against a copy of itself —
# the gate would pass by construction and stop detecting the byte-identity
# divergence it exists to detect. That is also not much of a loss, because it
# was measured: the 45-file per-stage sweeps cost 1.8 s in total, so all of
# bootstrap's ~32 minutes is the three whole-closure dumps plus the `gcc -O0`
# compile between them — and those artifacts must be produced fresh.
class ArtifactCache:
    def __init__(self, name, artifact, argv, inputs, fingerprint):
        self.artifact = artifact
        self.ext = os.path.splitext(artifact)[1] or '.bin'
        digests = []
        for p in inputs:
            full = os.path.join(REPO, p)
            digests += [p, cas.file_digest(full) if os.path.exists(full)
                        else 'missing']
        self.key = cas.hash_parts('suite-artifact-v1', name, fingerprint,
                                  *argv, *digests)

    def hit(self):
        """Materialise a cached artifact into place; True if there was one."""
        blob = cas.lookup(self.key, self.ext)
        if blob is None:
            return False
        dest = os.path.join(REPO, self.artifact)
        os.makedirs(os.path.dirname(dest) or '.', exist_ok=True)
        shutil.copyfile(blob, dest)
        os.chmod(dest, 0o755)                # these are executables
        return True

    def store(self):
        path = os.path.join(REPO, self.artifact)
        if not os.path.exists(path):
            return False
        with open(path, 'rb') as f:
            cas.publish(self.key, self.ext, f.read())
        return True


# ── Running one job ──────────────────────────────────────────────────────────
def run_job(job: Job, opts, log: Log) -> Result:
    spec = job.spec
    env = dict(os.environ)
    env.update(job.env)
    log.line(f'--- {job.key}')
    try:
        cmd = build_cmd(job, opts)
    except Exception as exc:                       # a bad registry entry
        return Result(ERROR, detail=f'bad command: {exc!r}')
    log.line('  argv: ' + ' '.join(shlex.quote(a) for a in cmd))
    if job.cwd:
        log.line(f'  cwd:  {job.cwd}')
    if job.env:
        log.line('  env:  ' + ' '.join(f'{k}={v}' for k, v in job.env.items()))
    # Every spec resolves to a memclass (a fanout is required to name one, a
    # cmd/make spec inherits DEFAULT_MEMCLASS), so the ceiling and the
    # reservation below are a property of the workload rather than of whichever
    # driver happens to launch it.
    cls = memclass_for(spec)
    log.line(f'  memcap: {cls} class'
             + (f' (default)' if not spec.mem else '')
             + f', ceiling {memlimit(cls)} GB')

    # A fan-out item that names a file which is not there is this item's
    # failure, and it is checked HERE, before the process is launched, so the
    # verdict names the item instead of relaying the compiler's own message
    # about a path it could not open. This is not defensive padding: the
    # 2026-09-29 round-6 flake was exactly this — `ab-native`'s transient
    # `_abt_minimal_main.mojo` was enumerated as a stage1-dumps item, deleted
    # out from under it, and the report was eight SKIPs with the one real
    # cause buried in an item's stderr. `tracked_mojo_files` stops the
    # transient from being enumerated at all; this catches the residue that
    # survives that (a tracked file absent from this worktree, a file deleted
    # between the plan and the launch) and, critically, keeps the damage
    # local: the item FAILs, the rest of the sweep still runs, and the tally
    # says 1 of 41 rather than reporting a chain that silently did not run.
    if isinstance(spec, Fanout) and spec.items_are_files and job.label:
        item_path = os.path.join(REPO, job.label)
        if not os.path.exists(item_path):
            return Result(FAIL, detail=(
                f'item file {job.label} does not exist — it was enumerated as '
                f'a tracked source but is not in this worktree (deleted after '
                f'the plan was built, or a checkout that never had it)'))

    # An artifact-cached step: a hit means the binary is already correct, so
    # the step does not run at all. Only whole steps are cached; a fanout's
    # items are never one artifact. --no-cache skips the LOOKUP but still
    # publishes, exactly as checked_run.py does, so a forced fresh run seeds
    # the next one.
    cache = None
    if getattr(spec, 'artifact', None):
        cache = ArtifactCache(spec.name, spec.artifact, cmd, spec.inputs,
                              cas.selfhost_fingerprint())
        log.line(f'  artifact cache: {spec.artifact} key {cache.key[7:19]}...')
        if not opts.no_cache and cache.hit():
            log.notice(f'  CACHED   {job.key}  ({spec.artifact} restored from '
                       f'the content-addressed store — inputs unchanged)')
            return Result(PASS, cached=True, detail=f'{spec.artifact} from cache')

    # ── Admission ────────────────────────────────────────────────────────────
    # The gigabytes this job is about to use, taken out of the machine-wide
    # budget, BEFORE anything of it is spawned. The ceiling (`build_cmd`) and
    # the reservation are the same number on purpose: the runner never admits
    # more than the budget, and an admitted job is never allowed to take more
    # than it was given. The single exception is in `reserved_gb`.
    #
    # After the artifact-cache check on purpose. A cache hit starts no process
    # and allocates nothing, so making it queue behind a long wait for a large
    # reservation would make `make gate` slower for no reason at all — the step
    # it is standing in for is already done.
    need = reserved_gb(spec)
    if need <= 0:
        # MEMLIMIT_GB=0. There is no number to reserve and no ceiling to keep,
        # so admission is skipped rather than faked with a zero-gigabyte
        # reservation, which would admit everything and claim to have
        # controlled it. Already announced at startup, loudly.
        log.line('  admission: none — no ceiling on this job, so nothing to '
                 'reserve (MEMLIMIT_GB=0)')
        slot = None
    else:
        slot = memslot.Slot(need, job.key, budget=memslot_budget())
        try:
            slot.acquire()
        except ValueError as exc:
            # A job whose class exceeds the whole budget can never be admitted.
            # That is a configuration fact, not a machine problem and not a
            # wrong answer, so it is an ERROR naming both numbers — the
            # alternative is a queue that never drains and a run that hangs
            # instead of reporting.
            log.line(f'  admission REFUSED: {exc}')
            return Result(ERROR, detail=f'cannot be admitted: {exc}')
        wait = slot.waited
        if wait > 0.5:
            log.line(f'  admission: waited {wait:.0f}s for {slot.gb:g} GB '
                     f'(budget {memslot_budget():g} GB)')
        log.line(f'  admitted:   reserved {slot.gb:g} GB, '
                 f'{max(0.0, memslot_budget() - slot.gb):g} GB left of '
                 f'{memslot_budget():g} GB'
                 + ('   [exclusive: nothing else in this run starts until '
                    'this is done]' if job.excl else ''))
        if slot.covered:
            # An ANCESTOR already holds this reservation, so the ledger was
            # not consulted for it. Real, and not a rare path: a `make` recipe
            # that is itself `memslot.py --gb N -- …` is spawned by a job this
            # runner just admitted for N, and two reservations for one tree
            # would deadlock. See tools/memslot.py.
            log.line('  admitted:   covered by the reservation this process '
                     'tree was started under')
        else:
            # The reservation has to reach the tree it covers, or a wrapper
            # inside that tree queues for a turn its own parent is holding.
            # The POOL is the other half of the same sentence: this job's
            # reservation is also the ceiling on everything its own fan-out
            # runs at once, so `make -j20 bside` — twenty concurrent compiles,
            # each wanting the per-file `module` class — is bounded by the
            # `program` class the job was admitted for instead of being twenty
            # times it. A child opts in (`memslot.Slot(..., pool=True)`); one
            # that does not is unaffected. See tools/memslot.py.
            env.update(memslot.held_env(slot.gb,
                                        pool=f'{job.key}:{os.getpid()}'))

    t0 = time.time()
    cwd = os.path.join(REPO, job.cwd) if job.cwd else REPO
    if job.cwd:
        # Created here, at execution time, rather than in the plan: a stage
        # directory has to exist by the time its first job runs, and the step
        # that wipes it (bootstrap-clean) runs before both.
        os.makedirs(cwd, exist_ok=True)
    run = None
    try:
        # `on_start` fires with the child's pid while it is ALIVE, which is the
        # only moment it is worth recording: the reservation outlives a killed
        # scheduler exactly as long as the process it started keeps running.
        # And t0 is AFTER admission, so a job's timeout is the job's: a `stage`
        # job can wait a long time for 96 GB on a busy machine, and a timeout
        # that counted the queue would kill jobs that had done nothing wrong.
        run = procrun.spawn(cmd, cwd=cwd, env=env,
                            timeout=spec.timeout or opts.timeout,
                            stream=(opts.jobs == 1 or opts.verbose),
                            on_start=slot.note_job if slot else None)
    except OSError as exc:
        return Result(ERROR, detail=f'could not launch: {exc}')
    finally:
        if slot is not None:
            slot.release()
    secs = time.time() - t0
    breached, peak = _memcap_verdict(run.out)
    log.line(f'  exit: {run.rc}   secs: {secs:.1f}'
             + (f'   peak: {peak:.1f} GB' if peak is not None else ''))

    if run.timed_out:
        res = Result(TIMEOUT, secs, f'still running after '
                                    f'{spec.timeout or opts.timeout}s — killed',
                     peak_gb=peak, output=run.out)
    elif breached or (run.rc == 125 and _was_capped(cmd)):
        # memcap's own verdict, read from its output rather than from the exit
        # code: `memcap_verdict` keys on memcap's BREACH line, and the exit-code
        # fallback is only for a job that was supposed to be wrapped (a `cmd`
        # job that happens to exit 125 by itself is a failure, and calling that
        # a memory cap files a real bug under a machine problem). A RESOURCE
        # failure is not a verdict: the process was killed for memory before it
        # finished, so it says nothing about whether the output was right.
        res = Result(RESOURCE, secs,
                     'memory ceiling reached before the job finished — this is '
                     'not a verdict on the output', peak_gb=peak, output=run.out)
    elif spec.reject and re.search(spec.reject, run.out):
        res = Result(FAIL, secs,
                     f'exit {run.rc}, but the output contains {spec.reject!r} — '
                     f'a real codegen gap that does not abort the compiler',
                     peak_gb=peak, output=run.out)
    elif run.rc != 0:
        res = Result(FAIL, secs, f'exit {run.rc}', peak_gb=peak, output=run.out)
    else:
        res = Result(PASS, secs, peak_gb=peak, output=run.out,
                     cached='cached result replayed' in run.out)

    if res.status != PASS:
        log.raw(run.out)                           # the whole transcript
    elif opts.keep_output:
        log.raw(run.out)
    if cache is not None and res.status == PASS and cache.store():
        log.line(f'  published {spec.artifact} to the cache under '
                 f'{cache.key[7:19]}...')
    return res


def _memcap_verdict(text):
    """`(breached, peak_gb)` for a job that ran under a ceiling.

    The reading itself is `procrun.memcap_verdict`, because the A/B harness
    needs the same two facts per file and there is one memcap, not two output
    formats. The rounding is this module's: a peak below 0.1 GB is reported as
    None, since memcap prints one decimal, so a 40 MB job reports "0.0 GB" and
    a stream of those is noise in a report whose whole point is that the big
    numbers stand out.
    """
    breached, peak = procrun.memcap_verdict(text)
    return breached, (peak if peak is not None and peak >= 0.1 else None)


def _was_capped(cmd) -> bool:
    """Did this argv actually go through memcap?

    Only used as a fallback for exit 125 with no BREACH line in the output —
    i.e. the wrapper died without reporting — so that a capped job is never
    filed as a plain failure, and an uncapped one that exits 125 by itself
    still is.
    """
    return any(os.path.basename(str(a)) == 'memcap.py' for a in cmd)


def _screen_excerpt(text, lines=8):
    """The tail of a failing job's output, for the screen. The rest is in the
    log; the point of the screen line is to be recognisable at a glance."""
    body = [ln for ln in str(text).rstrip().splitlines() if ln.strip()]
    return '\n'.join(body[-lines:])


# ── Selection and planning ───────────────────────────────────────────────────
def select(names, opts):
    """Resolve CLI arguments to an ordered, de-duplicated list of test names.

    A bucket may contain other buckets, so this expands transitively — and
    every test lands in the list exactly once however many buckets (or bucket
    references) reach it. That is what makes `make gate` correct: it contains
    both `native` and `bootstrap`, which share `mojoc`, and `mojoc` is
    scheduled one time.

    Naming a *test* brings that test's `deps` with it, before it. Naming a
    thing is naming what it needs in order to run, which is what a Make
    prerequisite means and what `preflight` is for. Without this, `walk`
    returned at the test and its deps were never selected, so the run died
    with `dependency not selected: preflight` — a failure of the runner
    rather than of the test, reported against whichever test was asked for.
    It hit all eight `deps=['preflight']` tests: every `make check-formal*`
    target, and the `proofs` bucket, which never listed `preflight` as a
    member either. Buckets that already spelled their deps out as members
    (`native` naming `mojoc`, `ab` naming `ab-clean`, `smoke` naming
    `preflight`) were relying on this by hand; they still work, because
    `add_test` de-duplicates.
    """
    chosen, seen = [], set()

    def add_test(n):
        if n not in seen:
            seen.add(n)
            chosen.append(n)

    def walk(name, stack):
        if name in stack:
            raise SystemExit("suite.py: bucket cycle: "
                             + " -> ".join(stack + [name]))
        if name in REGISTRY:
            # Deps first, so the list is ordered the way the graph runs and a
            # dep can never land after the test that needs it. `stack + [name]`
            # is what makes a dependency cycle an error rather than a hang.
            for dep in REGISTRY[name].deps:
                walk(dep, stack + [name])
            add_test(name)
            return
        if name not in BUCKETS:
            raise SystemExit(
                f"suite.py: no such bucket or test: {name!r}\n"
                f"  buckets: {', '.join(sorted(BUCKETS))}\n"
                f"  tests:   {', '.join(sorted(REGISTRY))}")
        for member in BUCKETS[name]:
            walk(member, stack + [name])

    for name in names:
        if name == 'all':
            for bucket in BUCKETS:
                walk(bucket, [])
        else:
            walk(name, [])

    if opts.only:
        for pat in opts.only:
            kept = [n for n in chosen if re.search(pat, n)]
            if not kept:
                raise SystemExit(f"suite.py: --only {pat!r} matched nothing")
            chosen = kept
    skip = getattr(opts, 'skip', None) or []
    if skip:
        chosen = [n for n in chosen if not any(re.search(p, n) for p in skip)]
        # A dependent of a skipped test is skipped too. `--skip` is how
        # tools/gates.json turns a known-red job OFF for a backlog, and a
        # dependent cannot run without it; leaving it selected made `execute`
        # report `ERROR dependency not selected` against the dependent, so the
        # gate was RED BY CONSTRUCTION on a policy that is supposed to make it
        # green. Worse, the integrator's confirm step then re-ran that
        # dependent by name — which selects its deps, the OFF job among them —
        # the real red job ran after all, and a fresh `bugs/gate-<job>.md` was
        # filed for a job gates.json already tracks (2026-11-14:
        # bootstrap-stage2-dumps and bootstrap-stage3-dumps, duplicates of the
        # recover-land OFF entry's doc). Dropping the dependent here is what
        # make does when a prerequisite is excluded: the target is not remade.
        while True:
            present = set(chosen)
            kept = [n for n in chosen
                    if all(d in present for d in REGISTRY[n].deps)]
            if len(kept) == len(chosen):
                break
            chosen = kept
    if not chosen:
        raise SystemExit("suite.py: nothing selected")
    return chosen


def plan_for(names, opts):
    """Expand selected test names into jobs, and validate the dep graph."""
    jobs, per_test = [], {}
    for name in names:
        spec = REGISTRY[name]
        if is_disabled(spec):
            # No job, so nothing is spawned, nothing is capped and nothing is
            # reserved — and `per_test` still carries the name with 0 jobs, which
            # is what `execute` reads to seed the DISABLED status and what keeps
            # the name in `report`'s counters. A fanout is the same case with 45
            # jobs' worth of `items` to not expand: expansion is skipped wholesale
            # rather than per item.
            per_test[name] = 0
            continue
        if isinstance(spec, Fanout):
            items = list(spec.items() if callable(spec.items) else spec.items)
            if not items:
                raise SystemExit(f"suite.py: fanout {name!r} has no items")
            for item in items:
                cmd = [a.replace('{file}', item) for a in spec.cmd]
                jobs.append(Job(spec, label=item, cmd=cmd,
                                cwd=spec.cwd, env=spec.env))
            per_test[name] = len(items)
        else:
            jobs.append(Job(spec, cwd=spec.cwd, env=spec.env))
            per_test[name] = 1

    for d in {d for j in jobs for d in j.spec.deps}:
        if d not in REGISTRY:
            raise SystemExit(f"suite.py: unknown dependency {d!r}")

    # Cycle check: a cycle would otherwise look like "waiting forever".
    colour: dict[str, int] = {}

    def visit(n, stack):
        if colour.get(n) == 2:
            return
        if colour.get(n) == 1:
            raise SystemExit("suite.py: dependency cycle: "
                             + " -> ".join(stack + [n]))
        colour[n] = 1
        for d in REGISTRY[n].deps:
            visit(d, stack + [n])
        colour[n] = 2

    for n in per_test:
        visit(n, [])
    return jobs, per_test


# ── Scheduling ───────────────────────────────────────────────────────────────
# The screen gets a heartbeat rather than a line per job: on a 40-minute gate
# the useful thing to watch is "still moving, nothing broken", and a PASS line
# per job is exactly the noise that makes people scroll past the one FAIL.
HEARTBEAT_SECONDS = 30

# The dep statuses a job may proceed on: PASS only. A dep that settled to any
# other state did not hand on what the dependent needs, so the dependent
# cannot run behind it — make's behaviour, and the reason a broken stage1
# produces one skip rather than six stage2 errors. DISABLED settles here as
# well, and it is the 2026-11-21 addition: before it, a disabled producer let
# its dependents run anyway (the bootstrap gcc step was doc'd off while its
# fifty-item dumps fanout ran on), and every item died in a second on the
# missing `./mojo`, so one red producer filed fifty docs for one bug. A
# disabled dep now SKIPs its dependents, naming the doc that is the switch —
# fixing the producer removes the doc and the dependents run again.
DEP_SATISFIED = (PASS,)


def dep_block_detail(deps, state):
    """The SKIP reason for a job whose dep did not settle to PASS.

    A disabled dep is named with its doc, because the doc is the switch that
    turns the producer (and therefore this job) back on, and a reader seeing
    fifty identical skips in one fanout must tell that apart from a plain
    failed dep in one glance.
    """
    disabled = [d for d in deps if d in state and state[d] == DISABLED]
    failed = [d for d in deps if d in state
              and state[d] not in (PASS, DISABLED)]
    parts = []
    if disabled:
        parts.append('dependency is disabled: ' + ', '.join(
            f'{d} ({REGISTRY[d].disabled} is the switch)' for d in disabled))
    if failed:
        parts.append('dependency did not pass: ' + ', '.join(
            f'{d}={state[d]}' for d in failed))
    return '; '.join(parts)


def execute(jobs, per_test, opts, log: Log):
    """Run the plan. Returns (state, results, wall, peak_gb)."""
    order = {j.key: i for i, j in enumerate(jobs)}
    # A disabled test has no job, so nothing will ever `settle` it: its status
    # is seeded here, BEFORE the scheduler starts, which is what lets the
    # scheduler tell a disabled dep is settled (no verdict is coming) so a
    # dependent SKIPs behind it instead of waiting forever.
    state: dict[str, str] = {n: DISABLED for n, k in per_test.items() if k == 0}
    resolved = dict.fromkeys(per_test, 0)
    results: dict[str, Result] = {}
    waiting = {j.key: j for j in jobs}
    done = 0
    total = len(jobs)
    t0 = time.time()
    last_beat = t0
    peak_seen = 0.0
    lock = threading.Lock()

    def settle(name, status):
        """Fold one job's result into its test. A test is only as good as its
        WORST job, and the fold is cumulative, not last-writer-wins: with 45
        files in a fanout, taking only the last job to finish would report a
        sweep that failed on file 3 as green because file 45 passed.
        """
        resolved[name] += 1
        prev = state.get(name)
        state[name] = max([s for s in (prev, status) if s],
                          key=lambda s: _RANK.get(s, 0))

    def pending(name):
        """True while a dependency has no verdict yet. `state` gets an entry
        when the FIRST job of a fanout settles, so `name in state` alone would
        release a dependent after one of 46 items; a passing dep is only done
        when every one of its jobs has settled (`resolved` counts them). A
        failing one is final already: the dependent is skipped at once."""
        if name not in state:
            return True
        return state[name] in DEP_SATISFIED and resolved[name] < per_test[name]

    with ThreadPoolExecutor(max_workers=opts.jobs,
                            thread_name_prefix='suite') as pool:
        running: dict[object, Job] = {}
        exclusive_running = False
        while waiting or running:
            for fut in [f for f in running if f.done()]:
                job = running.pop(fut)
                res = fut.result()
                with lock:
                    results[job.key] = res
                    done += 1
                    peak_seen = max(peak_seen, res.peak_gb or 0.0)
                    settle(job.spec.name, res.status)
                log.line(_line(job, res, done, total, len(running)))
                if res.status != PASS:
                    _announce(log, job, res, opts)
            exclusive_running = any(j.excl for j in running.values())

            ready, blocked = [], []
            for key in sorted(waiting, key=lambda k: order[k]):
                job = waiting[key]
                if any(pending(d) for d in job.spec.deps):
                    continue                     # a dep is still running
                if all(state[d] in DEP_SATISFIED for d in job.spec.deps):
                    ready.append(job)
                else:
                    blocked.append(job)
            # A test whose dep did not pass never runs — make's behaviour,
            # and the reason a broken stage1 does not produce six confusing
            # stage2 errors instead of one. DISABLED settles in that set,
            # since 2026-11-21: a disabled producer hands on no artifact, so
            # a dependent that ran behind it would only die on the missing
            # thing (bootstrap-stage2-cc doc'd off -> all fifty
            # bootstrap-stage2-dumps items exited in a second on
            # `FileNotFoundError: ./mojo`, one bug filed fifty ways, 2026-11-21
            # gate c0182fd3). The dependent SKIPs, naming the doc that is the
            # switch, and runs again the day the producer is fixed.
            for job in blocked:
                del waiting[job.key]
                res = Result(SKIP, detail=dep_block_detail(job.spec.deps, state))
                with lock:
                    results[job.key] = res
                    done += 1
                    settle(job.spec.name, SKIP)
                log.line(_line(job, res, done, total, len(running)))

            if waiting and not running and not ready:
                # Nothing running, nothing ready. Two shapes reach here, and
                # they are not the same defect. One is a dependency that
                # settled to a non-pass verdict THIS iteration: the blocked
                # branch above deleted and settled it after this job had
                # already been seen as merely pending, so the job lost its
                # dep between the two halves of the same pass. That job is a
                # dependent that lost, and it gets the same SKIP the blocked
                # branch gives its own dependants — it was selected, it was
                # never going to run, and "dependency not selected: " with an
                # EMPTY list (the shape a whole cascade settling in one pass
                # produced, turning a red upstream chain into a fresh
                # NEW-no-bug-doc ERROR against an innocent gate job) says
                # neither. Only a dependency with no verdict AND no job that
                # could produce one is the shape this branch exists for: a dep
                # that was never selected, and a plan that would spin forever.
                job = sorted(waiting.values(), key=lambda j: order[j.key])[0]
                failed = [d for d in job.spec.deps
                          if d in state and state[d] not in DEP_SATISFIED]
                if failed:
                    res = Result(SKIP, detail=dep_block_detail(job.spec.deps,
                                                               state))
                    del waiting[job.key]
                    with lock:
                        results[job.key] = res
                        done += 1
                        settle(job.spec.name, SKIP)
                    log.line(_line(job, res, done, total, len(running)))
                    continue
                missing = [d for d in job.spec.deps if pending(d)]
                res = Result(ERROR, detail='dependency not selected: '
                             + ', '.join(missing))
                del waiting[job.key]
                with lock:
                    results[job.key] = res
                    settle(job.spec.name, ERROR)
                _announce(log, job, res, opts)
                if not waiting:
                    break

            launch = []
            if ready and not exclusive_running:
                exclusive = [j for j in ready if j.excl]
                if exclusive and running:
                    # Drain first. Letting unrelated work start would mean the
                    # 55 GB job never gets a quiet machine, which is the one
                    # thing it needs.
                    pass
                elif exclusive:
                    first = exclusive[0]
                    launch = [first] + [j for j in ready
                                        if j.spec is first.spec and j is not first]
                else:
                    launch = ready
            # `not exclusive_running` above is the load-bearing half: once an
            # exclusive job is RUNNING, nothing else may start until it is
            # done. Without that, the three ordinary jobs that were already
            # eligible when the exclusive one launched would start right after
            # it, and the 55 GB job would share the machine after all.
            for job in launch[:max(0, opts.jobs - len(running))]:
                del waiting[job.key]
                log.line(f'  RUN     {job.key}'
                         + ('   [exclusive: alone in this run]'
                            if job.excl else ''))
                if job.excl:
                    log.notice(f'  RUN     {job.key}  (exclusive)')
                running[pool.submit(run_job, job, opts, log)] = job
            if not launch and (running or waiting):
                now = time.time()
                if now - last_beat > HEARTBEAT_SECONDS:
                    last_beat = now
                    with lock:
                        log.notice(f'  ... {done}/{total} jobs done, '
                                   f'{len(running)} running, '
                                   f'{now - t0:.0f}s elapsed')
                time.sleep(0.05)

    _apply_expectations(per_test, state, log, results)
    return state, results, time.time() - t0, peak_seen


# ── Expected failures ───────────────────────────────────────────────────────
# A test registered with `expect='<why>'` is a KNOWN failure, recorded rather
# than hidden: it reports as EXPECTED with its reason, and it does not fail
# the run. This exists because a gate that is red on five known-broken things
# is a gate nobody reads, and a gate that is green because the five were
# deleted is worse than either.
#
# The anti-rot half is load-bearing and is why this is not just "ignore the
# result": an `expect`-marked test that PASSES is reported as a FAILURE
# ("now passing — drop the marker"). A marker nobody revisits is a bug
# quietly re-introduced, and this is the same reasoning as `checked_run.py`
# re-running a recorded failure instead of replaying it.
#
# Deliberately narrow about WHICH outcomes it forgives: only FAIL and ERROR,
# the two verdicts that mean "this test's subject is broken". Not RESOURCE
# (a memory ceiling is a fact about the machine, not a known bug — swallowing
# it would hide exactly the regression the caps exist to catch) and not
# TIMEOUT (a hang is its own failure mode and has never been triaged as
# expected for any test here). A marker also cannot rescue a SKIP: a test
# skipped because its dep failed has not been shown to fail, so there is
# nothing to forgive and its dep's own verdict stands.
def _apply_expectations(per_test, state, log, results=None):
    for name in per_test:
        spec = REGISTRY.get(name)
        reason = getattr(spec, 'expect', '') or ''
        if not reason:
            continue
        status = state.get(name)
        if status in (FAIL, ERROR):
            state[name] = EXPECTED
            log.notice(f'  EXPECTED {name}  ({reason})', force=True)
            drift = _expect_count_drift(spec, reason, results)
            if drift:
                # A marker that forgives FAIL/ERROR wholesale absorbs a NEW
                # failure inside an already-marked test without a word, and the
                # tally still says EXPECTED. The marker states its count, so
                # the count is checkable, and this is the same signal as the
                # case below for the same reason: both mean the marker no
                # longer describes the test.
                state[name] = FAIL
                log.notice(f'  FAIL     {name}  ({drift})', force=True)
        elif status == PASS:
            state[name] = FAIL
            log.notice(f'  FAIL     {name}  (marked expect={reason!r} but it '
                       f'PASSES — drop the marker and fix whatever it was '
                       f'waiting for)', force=True)


# A marker states its failing-case count in the prose the registry already
# spells: "3 failing: …" or "2 of 12: …". Both shapes are read from the reason
# rather than from a second field, because a second spelling of a number that
# is already written down is a number that will disagree with it.
_MARKER_FAILURES = re.compile(
    r'^\s*(?:bugs/[\w./-]+\.md\s*[—–-]\s*)?'
    r'(?P<n>\d+)\s+(?:of\s+(?P<total>\d+)|failing)\b', re.I)

# …and the count the run actually produced, from the summary line the test
# files in this tree print. Four shapes, because four families of harness print
# four: `Results: 9 passed, 3 failed`, `[x86_64] PASS=59 FAIL=1 of 60`,
# `146/148 checks passed` (total minus passed), and unittest's own
# `FAILED (failures=14)` (which prints no passed count at all). The LARGEST
# count any summary line reports is the one used, so a harness that prints an
# interim tally cannot be under-counted, and one that prints only a final line
# is read exactly.
_SUMMARY_FAILURES = (
    (re.compile(r'\b(\d+)\s+passed,\s*(\d+)\s+failed\b'), False),
    (re.compile(r'\bPASS=(\d+)\s+FAIL=(\d+)\b'), False),
    (re.compile(r'\b(\d+)/(\d+)\s+checks passed\b'), True),
    (re.compile(r'\bFAILED\s*\([^)]*\bfailures=(\d+)[^)]*\)'), False),
)


def marker_failures(reason: str):
    """The failing-case count an `expect=` reason claims, or None.

    None means the marker states no count, and this is a real answer rather
    than a failure: the markers that describe a whole-job CONDITION rather
    than a set of cases (`native-dumpfull`'s bootstrap pre-pass cost,
    `formal-struct`'s arity refusal) are the
    ones where "how many cases" is not the question. What is NOT allowed is
    for a marker that does state a count to be unchecked, and that is what
    `observed_failures` / `observed_fanout_failures` below are for.
    """
    m = _MARKER_FAILURES.search(reason or '')
    return int(m.group('n')) if m else None


def observed_failures(output: str):
    """The failing-case count a job's own output reports, or None.

    None when the harness printed no summary shape this knows, which is a
    LIMITATION and is reported as one rather than read as agreement: a marker
    whose count cannot be checked is not a checked marker.
    """
    best = None
    for rx, subtract in _SUMMARY_FAILURES:
        for m in rx.finditer(output or ''):
            groups = m.groups()
            n = int(groups[-1]) - (int(groups[0]) if subtract else 0)
            best = n if best is None else max(best, n)
    return best


def observed_fanout_failures(spec, results):
    """The failing-case count a FANOUT produced: its own per-item verdicts.

    A fanout is N independent processes (`bootstrap-stage2-dumps` is 46 runs of
    the stage2 binary — its argv is `['./mojo', '--dump', '../{file}']` with
    `cwd='stage2'`, so the name in it is the compiled stage, not this tool),
    so it has no harness, no summary line and nothing for `observed_failures` to
    read — and feeding it the LONGEST item's output would be reading one file's
    compiler diagnostic as a count of the sweep.
    The number a fanout's marker can be checked against is the one this runner
    already decided per item: how many items came back FAIL or ERROR, the two
    verdicts `expect=` forgives. A RESOURCE or TIMEOUT item is not counted,
    for the same reason neither is forgiven — those are facts about the
    machine, not a known bug — and in fact they make the whole test's status
    something no marker can absorb, so they never reach this.
    """
    prefix = spec.name + ':'
    return sum(1 for key, res in (results or {}).items()
               if key.startswith(prefix) and res.status in (FAIL, ERROR))


def _expect_count_drift(spec, reason, results):
    """Why this EXPECTED verdict is not the one its marker described, or ''.

    Returns a message when the marker's claimed failing-case count and the
    count the run produced disagree, and '' otherwise — including when either
    side is unavailable, which is why the message says which.
    """
    claimed = marker_failures(reason)
    if claimed is None:
        return ''
    got = None
    if isinstance(spec, Fanout):
        got = observed_fanout_failures(spec, results)
    else:
        seen = None
        for key, res in (results or {}).items():
            if key == spec.name or key.startswith(spec.name + ':'):
                seen = res.output if res.output and (seen is None or
                                                    len(res.output) > len(seen)) \
                    else seen
        got = observed_failures(seen)
    if got is None:
        return (f'marked expect={reason!r} for {claimed} failing case(s), '
                f'but the run printed no failure count this runner can read, '
                f'so that count is UNCHECKED — print one of '
                f'"N passed, M failed" / "PASS=N FAIL=M" / "N/M checks '
                f'passed" / "FAILED (failures=N)", or drop the number from '
                f'the marker')
    if got != claimed:
        return (f'marked expect={reason!r} for {claimed} failing case(s), but '
                f'the run produced {got} — a NEW failure inside an '
                f'already-marked test is absorbed silently otherwise, so '
                f'update the marker (and its doc) or fix the case')
    return ''


def _announce(log: Log, job: Job, res: Result, opts):
    """A non-PASS job, on the screen and in the log: the tag, why, and enough
    of the output to recognise it. The full transcript is already in the log."""
    # An ERROR is usually "the run cannot do what you asked" (a dependency
    # that was not selected, a command that would not launch). That is worth
    # saying out loud even under -q, which asks for less noise, not for less
    # information about a run that did not happen.
    force = res.status == ERROR
    log.notice(f'  {_TAG.get(res.status, res.status):<8} {job.key}  '
               f'({res.secs:.0f}s){"  " + res.detail if res.detail else ""}',
               force=force)
    if res.status == RESOURCE and res.peak_gb is not None:
        log.notice(f'           peak {res.peak_gb:.1f} GB — killed for memory '
                   f'before finishing, so this says nothing about correctness',
                   force=force)
    if res.status in (FAIL, ERROR, TIMEOUT):
        log.line(f'  --- output: last 40 lines of {job.key} ---')
        log.raw(_screen_excerpt(res.output, 40))


_TAG = {PASS: 'ok', FAIL: 'FAIL', SKIP: 'skip', RESOURCE: 'RESOURCE',
        TIMEOUT: 'TIMEOUT', ERROR: 'ERROR', EXPECTED: 'EXPECTED',
        DISABLED: 'DISABLED'}


# ── Disabled tests: registered, not run, and the bug doc is the switch ───────
# `expect=` above says "this test is known to fail"; it still RUNS it, every
# gate, to find out. That is the right trade for a cheap test and the wrong one
# for an expensive one. `ab-native` measured a 20.5 GB peak, held the `program`
# class — 55 of a 96 GB machine-wide budget — and was exclusive in the run while
# it did it, and it was registered `expect=` on top of a byte-parity divergence
# (30/30 identical on 2026-09-21, red since) that nobody was going to fix that
# day. So every gate paid 20 GB and minutes to be told the thing its own marker
# already said, and the jobs queued behind it paid for that too. A known failure
# must not be run at insane cost.
#
# `disabled='bugs/<doc>.md'` is the other half of that sentence: the test is
# REGISTERED (so it is in `--list`, in the plan, in the buckets, and in the
# tally) and NOT RUN (no process, no reservation, no wall time, no peak). It
# reports as its own status, DISABLED, with the doc, and it does not fail the
# run.
#
# The anti-rot is the part that makes this safe, and it is deliberately
# mechanical: the doc IS the switch. The repo's rule is that a fully fixed bug's
# doc is DELETED (CLAUDE.md, "Bug docs"), so the disappearance of the doc is
# exactly the event "the bug is fixed". `disabled_problems` turns that into a
# refusal to load the registry, with the fix spelled out — so a fix cannot land
# without turning the test back on, and a disabled test cannot stay off forever
# because nobody remembers it. A doc that never existed is the same missing file
# with the opposite meaning (a typo in the marker), so the two are told apart by
# asking git, and both fail.
#
# A dependency of a disabled test IS SKIPPED by it (see DEP_SATISFIED and
# dep_block_detail): a disabled producer hands on neither a verdict nor, when it
# is the step that builds an artifact, the artifact. Running dependents anyway
# turned one doc'd-off producer into one red per dependent item
# (bootstrap-stage2-cc disabled while its forty-nine-item dumps fanout ran on,
# every item dying in a second on the missing ./mojo — gate c0182fd3,
# 2026-11-21). The skip names the disabled dep and its doc, which is the switch
# that turns both back on.
def is_disabled(spec) -> bool:
    """Is this spec registered but not to be run? One definition, read by the
    planner, the ledger, `--list`, `--dry-run` and the estate check, so "is it
    disabled" cannot have five answers."""
    return bool(getattr(spec, 'disabled', '') or '')


def disabled_reason(spec) -> str:
    """The one-line explanation a screen/section line carries for a disabled
    test. Its shape mirrors `expect`: a marker without a reason is a silenced
    test, and this one names both the cost saved and the switch. Tolerates a
    spec that is not in the registry (a synthetic name in a report test), so it
    degrades to the part that does not need the path rather than to a sentence
    with a hole in it."""
    doc = (getattr(spec, 'disabled', '') or '').strip()
    return (f'not run: known to fail'
            + (f' while {doc} is open' if doc else '')
            + ' — the doc is the switch, so deleting it (what a fix does) '
              'turns this test back on')


# `existed` is a parameter, not a global, and for one reason: telling "the doc
# was deleted because the bug was fixed" from "this path was never a file" is
# the only step here that has to leave the filesystem, and a seam for it is what
# lets the estate check in test_suite.py exercise both answers without needing a
# deleted file to exist on disk. Everything else is a pure function of the
# registry and a directory.
#
# Memoised because the check runs at import, and a repo whose history is long
# makes `git log -- <path>` a real walk: N disabled jobs would otherwise be N
# walks on every invocation of the runner, including `--list`. A miss is not
# re-asked within a process either way, since the answer cannot change while it
# is running.
_DOC_HISTORY: dict[tuple[str, str], 'bool | None'] = {}


def _doc_in_git_history(path, root) -> bool | None:
    """Did `path` ever exist in this repository's history? None if unknowable.

    None (git missing, not a repository, or the call failed) is not a pass and
    not a fail: the caller reports the weaker message, because "the doc is
    gone" is the finding either way and the typo reading is a refinement of it.
    """
    key = (root, path)
    if key not in _DOC_HISTORY:
        try:
            p = subprocess.run(['git', 'log', '--format=%H', '--', path],
                               cwd=root, capture_output=True, text=True,
                               timeout=30)
        except (OSError, subprocess.SubprocessError):
            p = None
        _DOC_HISTORY[key] = None if p is None or p.returncode != 0 \
            else bool(p.stdout.strip())
    return _DOC_HISTORY[key]


def disabled_problems(registry=None, root=None, existed=None) -> list[str]:
    """Every reason a `disabled=` marker in the registry is wrong, as text.

    All three rules in one function, called at import (so a stale marker stops
    the runner outright — the loudest form of the check, the same one the tally
    invariant uses) and asserted in test_suite.py against synthetic registries
    for each rule.

      1. a disabled test whose doc no longer EXISTS: the bug is fixed, so the
         test must be turned back on. This is the anti-rot, and it is the
         failure mode that would otherwise be invisible: a fixed bug leaves a
         doc nobody reads and a test nobody runs.
      2. a disabled test naming a doc that NEVER existed: the path is a typo,
         and a typo that reads as rule 1 would send the next reader to
         "re-enable a test whose bug was never filed".
      3. a job with BOTH `expect=` and `disabled=`: the two say opposite things
         about whether it runs, and a job that both runs and does not is a
         registration nobody can read. Pick one — `expect` for a cheap known
         failure (its anti-rot works), `disabled` for one too expensive to run.
    """
    registry = REGISTRY if registry is None else registry
    root = REPO if root is None else root
    if existed is None:
        existed = lambda p: _doc_in_git_history(p, root)        # noqa: E731
    out = []
    for name, spec in sorted(registry.items()):
        doc = (getattr(spec, 'disabled', '') or '').strip()
        if not doc:
            continue
        if (getattr(spec, 'expect', '') or '').strip():
            out.append(f'{name}: has BOTH expect= and disabled=; pick one — '
                       f'expect runs the test and forgives FAIL/ERROR, '
                       f'disabled does not run it at all')
            continue
        if os.path.isabs(doc) or doc.startswith('..'):
            out.append(f'{name}: disabled={doc!r} is not a repo-relative path '
                       f'pointing into bugs/')
            continue
        if os.path.exists(os.path.join(root, doc)):
            continue
        ever = existed(doc)
        if ever is False:
            out.append(f'disabled test {name}: its bug doc {doc} does not '
                       f'exist and never has — that is a typo in the marker, '
                       f'and a test disabled against a doc nobody wrote is a '
                       f'test nobody is tracking')
        else:
            out.append(f'disabled test {name}: its bug doc {doc} is gone, so '
                       f'the bug is fixed: turn the test back on (drop the '
                       f'disabled=, and expect= if it is red again)')
    return out


_disabled_problems = disabled_problems()
if _disabled_problems:
    raise SystemExit(
        'suite.py: the registry\'s `disabled=` markers are wrong:\n'
        + ''.join(f'  - {p}\n' for p in _disabled_problems)
        + '  A disabled test is one thing the bug doc is the switch for; see\n'
          '  "Disabled tests" above and CLAUDE.md, "Known-failing tests".')


def _line(job, res, done, total, active):
    extra = []
    if res.cached:
        extra.append('cached')
    if res.peak_gb is not None:
        extra.append(f'peak {res.peak_gb:.1f} GB')
    tail = f"  [{', '.join(extra)}]" if extra else ''
    return (f'[{done:>3}/{total}] {_TAG.get(res.status, res.status):<8} '
            f'{job.key:<44} {res.secs:7.1f}s  ({active} running){tail}')


# ── Reporting ────────────────────────────────────────────────────────────────
# The screen gets the failures and one tally. Everything per-test — a PASS
# line each, with argv, exit code, duration and measured peak — is in the log.
BUGS_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'bugs'))


def known_bugs(name, bugs_dir=None):
    """The bug docs that already track a failing job, so a red gate says whether it is a regression someone has
    seen before (a doc exists) or a new one (none does). A doc matches when its file name carries every word of the
    job's name (`gimple` -> GATE_check_gimple_selfhost_...), or when its title names the job in backticks. The
    result is a list of bugs/ paths, possibly empty; it is a pointer for the reader, not a verdict on the failure.

    The job and the file name are split on the SAME separators, `[-_.:]`. They did not used to be — the job name
    was split on `[-_]` only, while a fanout ITEM's name puts its file after a colon (`bootstrap-stage2-dumps:
    test_sqlite3_simple.mojo`) and a per-item doc's name carries the dots of the extension — so neither the item
    nor its parent could ever match the doc that tracked it. Measured at gate c0182fd3: fifty
    `bootstrap-stage2-dumps:<file>.mojo` docs on disk and the gate still printed `NEW: no bug doc tracks this job`
    for their parent, which is the signal a reader uses to tell a repeat from a fresh break. `bugs_dir` exists so
    the matcher can be tested against a synthetic corpus instead of whatever the live bugs/ holds today."""
    import re as _re
    words = [w for w in _re.split(r'[-_.:]', name.lower()) if w]
    bugs = os.path.normpath(bugs_dir or BUGS_DIR)
    hits = []
    for root, _dirs, files in os.walk(bugs):
        for f in files:
            if not f.endswith('.md') or f.startswith(('OPEN_WORK', 'README')):
                continue
            path = os.path.normpath(os.path.join(root, f))
            tokens = set(_re.split(r'[-_.:]', f[:-3].lower()))
            if all(w in tokens for w in words):
                hits.append(path)
                continue
            try:
                title = open(path, encoding='utf-8', errors='replace').readline()
            except OSError:
                continue
            if title.startswith('#') and f'`{name}`' in title:    # the title names the job, not a passing mention
                hits.append(path)
    base = os.path.dirname(bugs)            # so the answer reads `bugs/<doc>.md` for any corpus handed in
    return sorted(os.path.relpath(h, base) for h in hits)


def _hms(secs):
    """Seconds as H:MM:SS (or M:SS under an hour), for the time line a reader compares run to run."""
    secs = int(round(secs))
    h, rem = divmod(secs, 3600)
    m, sec = divmod(rem, 60)
    return f'{h}:{m:02d}:{sec:02d}' if h else f'{m}:{sec:02d}'


def _record_timing(wall, work, results, opts):
    """Append this run's timing to build/suite-timings.jsonl: one line per run, with the revision and every job's
    own time, so a slowdown can be traced to the job and the commit that caused it."""
    import json as _json, subprocess as _sp, time as _time
    try:
        head = _sp.run(['git', 'rev-parse', '--short', 'HEAD'], capture_output=True, text=True, cwd=HERE).stdout.strip()
    except OSError:
        head = ''
    rec = {'when': _time.strftime('%Y-%m-%dT%H:%M:%S'), 'head': head,
           'wall_s': round(wall, 1), 'work_s': round(work, 1),
           'jobs': {k: round(r.secs, 1) for k, r in sorted(results.items())},
           'cached': sum(1 for r in results.values() if r.cached)}
    path = os.path.join(HERE, '..', 'build', 'suite-timings.jsonl')
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'a') as f:
            f.write(_json.dumps(rec) + '\n')
    except OSError as e:
        print(f'  (could not record timing: {e})')


def report(names, state, results, wall, peak, opts, log: Log):
    # Group the run's tests into the tally's counters, one lookup per test, so
    # a test cannot end up in a bucket nobody reads.
    by_count = {row.count: [] for row in TALLY}
    unaccounted = []
    for name in names:
        row = TALLY_ROW.get(state.get(name))
        if row is None:
            unaccounted.append((name, state.get(name)))
        else:
            by_count[row.count].append(name)

    # The invariant, checked rather than assumed: the counters must add up to
    # the number of tests, and every test must be in one. This is the defect
    # the table above was rebuilt to prevent, and it is verified here so that a
    # summary that cannot count the run says so instead of looking authoritative.
    # A plain `if` and not an `assert`: an assertion is removed by `python -O`,
    # and the one thing this must never be is absent from a run.
    total = sum(len(m) for m in by_count.values())
    if unaccounted or total != len(names):
        for name, status in unaccounted:
            log.notice(f'  TALLY BUG  {name}  status={status!r}'
                       + ('   (no result at all)' if status is None
                          else '   (a status the tally has no row for)'),
                       force=True)
        log.notice(f'  TALLY BUG  the counters sum to {total} over {len(names)} '
                   f'tests, so this summary is NOT a count of the run.',
                   force=True)

    # Whether this run's transcript must survive the next run to the same
    # log path (preserved at the end of report, below, once the log holds
    # the complete run). A run the tally cannot account for qualifies for
    # the same reason a failed one does: it is the run somebody will need
    # to re-investigate, and the rolling log alone will be gone by then.
    preserve_transcript = (_transcript_must_survive(state) or unaccounted
                           or total != len(names))

    cached = sum(1 for r in results.values() if r.cached)
    secs = {n: max([r.secs for k, r in results.items()
                    if k.split(':')[0] == n] or [0.0]) for n in names}

    log.line('')
    log.line('=' * 78)
    log.line('PER-TEST')
    for name in names:
        rows = sorted((k, r) for k, r in results.items() if k.split(':')[0] == name)
        log.line(f'  {_TAG.get(state.get(name), "?"):<8} {name:<32} '
                 f'{len(rows)} job(s)')
        spec = REGISTRY.get(name)
        if state.get(name) == DISABLED:
            # No rows and no jobs, and that is the finding, not a gap: say so
            # here rather than printing an empty "0 job(s)" line that reads like
            # a test whose jobs all vanished.
            log.line(f'      {DISABLED:<8} not run — {disabled_reason(spec)}')
        for key, r in rows:
            extra = []
            if r.cached:
                extra.append('cached')
            if r.peak_gb is not None:
                extra.append(f'peak {r.peak_gb:.1f} GB')
            log.line(f'      {_TAG.get(r.status, r.status):<8} {key:<44} '
                     f'{r.secs:8.1f}s {", ".join(extra)}')
            if r.detail:
                log.line(f'               {r.detail}')

    parts = [f'{len(by_count[row.count])} {row.count}' for row in TALLY
             if by_count[row.count] or row.zero]
    # Every job's measured peak, ranked, once per run. The per-test table above
    # already records each one next to the job it belongs to, which is the
    # right place to look up "what did `formal-x86-endtoend` use"; this is the
    # right place to answer "how big is the biggest thing this runner starts,
    # and how close did it get to its class" — which is the question the
    # memclasses are guesses at, and which had no answer at all until every
    # job was wrapped. Without it, choosing a class is a round number.
    #
    # And it is the INPUT to the next round of choosing: a run whose peak
    # differs from `MEASURED_PEAK_GB` is a run that says a class is wrong, in
    # one of the two directions, and the peak line above is where the next
    # table comes from. Log, not screen: it is 20 lines of numbers nobody
    # wants during a failing run and everybody wants once the run is green.
    measured = sorted(((r.peak_gb, k) for k, r in results.items()
                       if r.peak_gb is not None), reverse=True)
    if measured:
        log.line('')
        log.line(f'MEMORY: peak RSS of every job, largest first '
                 f'({len(measured)} of {len(results)} measured; a cached hit '
                 f'starts nothing and has none)')
        for peak_gb, key in measured[:20]:
            spec = REGISTRY.get(key.split(':')[0])
            cls = memclass_for(spec) if spec is not None else '?'
            ceiling = memlimit(cls) if spec is not None else 0.0
            used = f'{100 * peak_gb / ceiling:3.0f}%' if ceiling > 0 else '  - '
            log.line(f'  {peak_gb:6.1f} GB  {key:<44} {cls:<7} '
                     f'ceiling {ceiling:>5.0f} GB  {used} of it')
        worst = measured[0]
        log.line(f'  worst: {worst[1]} at {worst[0]:.1f} GB')
        # The two things a reader can do with this run's numbers, both of which
        # used to be impossible: a class that this run's peak does not fit (a
        # RESOURCE verdict waiting to happen), and a recorded peak this run
        # contradicts (the table in MEASURED_PEAK_GB is a snapshot, and a
        # snapshot that nobody compares to the next run is a rumour).
        short = class_shortfalls({k: p for p, k in measured})
        for name, peak, cls, ceiling in short:
            log.line(f'  CLASS TOO SMALL: {name} peaked at {peak:.1f} GB and '
                     f'its {cls} class is {ceiling:.0f} GB — the next run will '
                     f'be RESOURCE-capped')
        # Drift is judged on the jobs worth believing (`trusted_peaks`): a job
        # that FAILED early peaks at how far it got, and reporting that as a
        # "measurement" is what made native-dumpfull's 1.4 GB look like a 22x
        # saving. Those are named separately instead of dropped silently.
        trusted = trusted_peaks([(k, _TAG.get(r.status, r.status), r.secs,
                                  r.peak_gb) for k, r in results.items()
                                 if r.peak_gb is not None])
        drift = peak_drift(trusted)
        for name, peak, old in drift:
            log.line(f'  PEAK DRIFT: {name} measured {peak:.1f} GB here, '
                     f'{old:.1f} GB in MEASURED_PEAK_GB — update the table (and '
                     f'the class with it)')
        distrust = sorted({k.split(':')[0] for p, k in measured}
                          - set(trusted))
        if distrust:
            log.line('  NOT TRUSTED as measurements (failed, or under '
                     f'{MIN_MEASURED_SECS:g}s): ' + ', '.join(distrust))
        # The two lists are the early warning that the registry is reserving
        # more than it uses. On the SCREEN, not just in the log: the drift
        # lines above sat in a log nobody opened until the table was 22x off.
        for line in peak_warning_lines(drift, over_provisioned(),
                                       log.path or 'build/suite.log'):
            log.notice(line)

    # The test count is in the tail as well as the job count, because those are
    # the two numbers a reader adds up, and the job count alone is what made the
    # dropped TIMEOUT impossible to check by eye: that summary reported
    # "177 jobs" for 39 tests and nothing on the line said so.
    tail = (f'{len(names)} tests, {len(results)} jobs, {cached} replayed from '
            f'cache, {wall:.1f}s wall')
    if peak:
        tail += f', peak {peak:.1f} GB'
    tally = f'suite: {", ".join(parts)}  ({tail})'
    log.line('')
    log.line(tally)

    if not opts.quiet:
        print()
        print('─' * 78)
        # A counter can hold more than one status (FAILED holds FAIL, ERROR and
        # TIMEOUT). A member whose status is not the counter's plain one is
        # tagged, per member rather than per section: which of the failures was
        # the hang is the first thing a reader needs, and a section of names
        # cannot say it — nor can a section-level tag, which is absent exactly
        # when a section holds nothing but the one status worth naming.
        for row in TALLY:
            members = by_count[row.count]
            if not members or not row.header:
                continue
            print(f'{row.header}:')
            for name in members:
                spec = REGISTRY.get(name)
                why = (getattr(spec, 'expect', '') or ''
                       or (disabled_reason(spec) if is_disabled(spec) else ''))
                status = state[name]
                # A disabled test has no duration and no peak, and printing
                # "(0s)" for it would be a claim it ran in no time at all.
                # "not run" is the truth and the reason is on the same line.
                how = '(not run)' if status == DISABLED else f'({secs[name]:.0f}s)'
                print(f'  {name}  {how}'
                      + (f'  [{_TAG.get(status, "?")}]'
                         if status != row.statuses[0] else '')
                      + (f'  — {why}' if why else ''))
                if row.count == 'failed':
                    # Is this a regression someone has already filed? A gate reads this line to tell a repeat
                    # from a new break: the bug doc that tracks the job, or NEW when no doc does.
                    docs = known_bugs(name)
                    print('      ' + (('previously seen: ' + ', '.join(docs)) if docs
                                      else 'NEW: no bug doc tracks this job'))
    # How long the gate took, and where the time went. The wall clock is what a person waits for; the sum of the jobs'
    # own times is the work done (it exceeds the wall when jobs ran in parallel, and the gap is the parallelism). The
    # slowest jobs are the first place to look when a gate gets slower. Each run is also appended to
    # build/suite-timings.jsonl, so "how long does the gate take" has an answer over time, not just for this run.
    work = sum(r.secs for r in results.values())
    slow = sorted(((r.secs, k) for k, r in results.items() if not r.cached), reverse=True)[:8]
    print(f'time: wall {_hms(wall)} | work {_hms(work)} across {len(results)} job(s) '
          f'({sum(1 for r in results.values() if r.cached)} replayed from cache)')
    for secs, key in slow:
        print(f'  slowest  {_hms(secs):>9}  {key}')
    _record_timing(wall, work, results, opts)
    # The log is complete at this point -- its last line is the tally
    # written above and nothing below writes to it -- so a non-clean run's
    # transcript can be copied whole. The copy's path rides on the same
    # tail line as the rolling log's, which is where a reader looks for
    # "where is the output" first. A failed copy is reported on the
    # screen and changes nothing: the verdict was already decided above.
    preserved = None
    if preserve_transcript and log.path:
        try:
            preserved = log.preserve()
        except OSError as e:
            print(f'  (could not preserve the failure transcript: {e})')
    print(tally + (f'   log: {log.path}' if log.path else '')
          + (f'   failure transcript preserved: {preserved}'
             if preserved else ''))
    # Non-zero for any member of a counter that `fails`, and for a summary that
    # could not account for every test: a run that cannot count itself has not
    # earned an exit code of 0, whatever else it found.
    bad = (unaccounted or total != len(names)
           or any(by_count[row.count] and row.fails for row in TALLY))
    return 1 if bad else 0


def buckets_containing(name):
    """Every bucket that reaches `name`, directly or through another bucket."""
    out = []

    def reaches(bucket, target, seen):
        if bucket in seen:
            return False
        for m in BUCKETS[bucket]:
            if m == target or (m in BUCKETS and reaches(m, target, seen + (bucket,))):
                return True
        return False

    for b in BUCKETS:
        if reaches(b, name, ()):
            out.append(b)
    return out


def print_wrapper_prefix(which: str, label: str, cls: str) -> int:
    """The `tool ... --` prefix for one Makefile recipe, as a shell string.

    Printed for `$(call memslot,<label>,<class>)` so BOTH numbers come from
    this file — the memclass ceiling from MEMCLASS, and the reservation the
    ledger is asked for — rather than from numbers typed into recipes, which is
    how the coverage rotted in the first place: `make mojoc` and `make
    stage2/mojo` each had their own idea about memory and neither had any.

    Two wrappers, one spelling of each, and they compose: `memslot` reserves
    the gigabytes and then runs the job under `memcap` at exactly what it
    reserved, so a hand-run `make mojoc` both queues behind whatever the gate
    is doing and cannot exceed the gigabytes it was given.

    Empty output is meaningful and is the whole reason this is a function
    rather than a variable: `MEMLIMIT_GB=0` means "no ceiling anywhere", and
    a recipe that expanded to `memcap --limit-gb 0` would kill the first
    process it sampled — or to `memslot --gb 0`, which reserves nothing and
    therefore admits everything, i.e. exactly the collapse. The label is
    quoted because it is spliced into a shell command line.
    """
    try:
        limit = memlimit(cls)
        minutes = MEMCLASS_MINUTES[cls]
    except KeyError as exc:
        print(f'suite.py: {exc}', file=sys.stderr)
        return 2
    if limit <= 0:
        return 0
    # Each wrapper spells its two flags its own way; the time limit is always
    # passed, because memcap's default (20 min) would otherwise apply silently.
    spelling = {'memslot': ('--gb', '--minutes', 'memslot.py'),
                'memcap': ('--limit-gb', '--time-limit-min', 'memcap.py')}
    if which not in spelling:
        print(f'suite.py: no wrapper {which!r}; known: memslot, memcap',
              file=sys.stderr)
        return 2
    flag, time_flag, tool = spelling[which]
    print(f'{shlex.quote(PY)} {shlex.quote(os.path.join(HERE, tool))}'
          f' {flag} {limit:g} {time_flag} {minutes:g}'
          f' --label {shlex.quote(label)} --')
    return 0


def print_list():
    print('MEMCLASS (GB ceiling, whole process tree; and what each job '
          'RESERVES from the machine-wide budget):')
    for name, gb in sorted(MEMCLASS.items(), key=lambda kv: kv[1]):
        print(f'  {name:<8} {gb:>4}')
    print(f'  a cmd/make test with no mem= runs under {DEFAULT_MEMCLASS!r}')
    print(f'  one machine-wide budget of {memslot_budget():g} GB '
          f'(MEMSLOT_BUDGET_GB); every job reserves its class before it starts, '
          f'and EXCLUSIVE means alone in THIS RUN (a shared-artifact '
          f'statement) — a class over half the budget already means alone on '
          f'the machine')
    print(f'  MEMLIMIT_GB=0 removes both the ceiling and the reservation')
    if os.environ.get('MEMLIMIT_GB'):
        print(f'  MEMLIMIT_GB={os.environ["MEMLIMIT_GB"]} overrides all of the above')
    for line in memclass_report_lines():
        print(line)
    print('\nTESTS:')
    for name in sorted(REGISTRY):
        spec = REGISTRY[name]
        cls = memclass_for(spec)
        # The ceiling, not the class name: `--list` is the thing a reader checks
        # a new registration against, and "mem=module" says nothing about
        # whether the number is 24 or an override of 96.
        cap = f'mem={cls}={memlimit(cls):g}GB'
        cap += '*' if not spec.mem else ''          # * = the default class
        peak = measured_peak(name)
        if peak:
            cap += f' peak={peak[0]:g}GB'
        if isinstance(spec, Fanout):
            how = f'fanout x{len(spec.items)} {cap}'
        else:
            how = f'{spec.driver:<4} {cap}'
        if spec.excl:
            how += ' EXCLUSIVE'
        if getattr(spec, 'cache', False):
            how += ' cached'
        if getattr(spec, 'j', False):
            how += ' -j'
        if getattr(spec, 'artifact', None):
            how += f' artifact={spec.artifact}'
        if getattr(spec, 'expect', ''):
            how += ' EXPECTED-FAIL'
        if is_disabled(spec):
            # The class and peak stay on the line above: they are what the job
            # will cost the day it is turned back on. What it costs TODAY is
            # this, and it is the reason the marker exists.
            how += ' DISABLED reserves 0'
        print(f'  {name:<30} {how:<34} ['
              f'{",".join(buckets_containing(name))}]')
        if spec.desc:
            print(f'  {"":<30} {spec.desc}')
        if getattr(spec, 'memwhy', ''):
            print(f'  {"":<30} mem={cls} is over the {MEM_DEBT_GB:g} GB line: '
                  f'{spec.memwhy}')
        if getattr(spec, 'expect', ''):
            print(f'  {"":<30} expected to fail: {spec.expect}')
        if is_disabled(spec):
            print(f'  {"":<30} DISABLED: {disabled_reason(spec)}')
        if spec.deps:
            print(f'  {"":<30} after: {", ".join(spec.deps)}')
    print('\nBUCKETS (a bucket may contain other buckets; each test runs once):')
    for b, members in BUCKETS.items():
        n = len(expand_bucket(b))
        print(f'  {b:<14} {n:>2} tests: {", ".join(members)}')
    return 0


def expand_bucket(name, _seen=None):
    """Every test name a bucket reaches, transitively, de-duplicated."""
    _seen = _seen or set()
    if name in _seen or name not in BUCKETS:
        return []
    _seen = _seen | {name}
    out = []
    for m in BUCKETS[name]:
        out += [m] if m in REGISTRY else expand_bucket(m, _seen)
    seen, uniq = set(), []
    for n in out:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def print_plan(names, opts):
    jobs, per_test = plan_for(names, opts)
    depth: dict[str, int] = {}

    def d(n, seen=()):
        if n not in depth:
            deps = [x for x in REGISTRY[n].deps if x not in seen]
            depth[n] = 0 if not deps else 1 + max(d(x, seen + (n,)) for x in deps)
        return depth[n]

    print(f'{len(per_test)} tests, {len(jobs)} jobs, -j{opts.jobs}\n')
    for n in names:
        k = per_test[n]
        spec = REGISTRY[n]
        if is_disabled(spec):
            # Planned, and explicitly not run: a name in the plan with no jobs
            # under it would read as an accident, and the reservation it does
            # NOT take is the thing a reader of this output needs to see.
            print(f'{"  " * d(n)}{n}  (DISABLED: not run, 0 jobs, reserves '
                  f'{reserved_gb(spec):g} GB)  — {disabled_reason(spec)}')
            continue
        mark = '  [exclusive]' if spec.excl else ''
        print(f'{"  " * d(n)}{n}  ({k} job{"s" if k != 1 else ""}){mark}')
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog='suite.py', description=__doc__.split('\n')[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('names', nargs='*', default=['check'],
                    help='buckets and/or test names (default: the check bucket)')
    ap.add_argument('-j', '--jobs', type=int, default=os.cpu_count() or 1,
                    help='parallel slots (default: ncpu). -j1 runs strictly '
                         "serially and streams each job's output live.")
    ap.add_argument('-v', '--verbose', action='store_true',
                    help="also stream every PASSing job's output")
    ap.add_argument('-q', '--quiet', action='store_true',
                    help='print the tally only')
    ap.add_argument('-o', '--log', default=DEFAULT_LOG,
                    help=f'per-run detail log (default {DEFAULT_LOG}; '
                         f'"-" to discard it; a non-clean run also leaves '
                         f'a preserved copy beside it)')
    ap.add_argument('--keep-output', action='store_true',
                    help="put PASSing jobs' output in the log too, not just "
                         'failures')
    ap.add_argument('--no-cache', action='store_true',
                    help='re-run cached tests instead of replaying them '
                         '(fresh results are still published)')
    ap.add_argument('--skip', action='append', metavar='RE', default=[],
                    help='drop tests whose name matches RE (repeatable), and every test that depends on one: a gate turned OFF for a backlog, see tools/gates.json')
    ap.add_argument('--only', action='append', metavar='RE',
                    help='within the selected buckets, keep only tests whose '
                         'name matches RE (repeatable)')
    ap.add_argument('--timeout', type=float, default=DEFAULT_JOB_TIMEOUT_S,
                    help='per-job timeout in seconds (default: %d)' % DEFAULT_JOB_TIMEOUT_S)
    ap.add_argument('--list', action='store_true',
                    help='print the registry and exit')
    ap.add_argument('--prefix', nargs=3, metavar=('WRAPPER', 'LABEL', 'CLASS'),
                    help='print the wrapper prefix for LABEL at CLASS\'s ceiling '
                         '(empty when MEMLIMIT_GB=0), and exit. WRAPPER is '
                         'memslot or memcap; this is how the Makefile spells '
                         'the wrapper once instead of restating the class '
                         'table: memslot reserves the gigabytes out of the '
                         'machine-wide budget and runs the job under memcap '
                         'at exactly what it reserved; both carry the '
                         'class\'s wall-clock limit (MEMCLASS_MINUTES).')
    ap.add_argument('--dry-run', action='store_true',
                    help='print the plan and its ordering, run nothing (with '
                         '--apply-peaks: print the table changes, write nothing)')
    ap.add_argument('--apply-peaks', metavar='LOG',
                    help='rewrite MEASURED_PEAK_GB and MEASURED_RUN in this '
                         "file from a run log's per-job peaks, trusting only "
                         'jobs that PASSED and ran >= %gs, then name the jobs '
                         'whose class the ratchet now assigns differently. '
                         'Run nothing else.' % MIN_MEASURED_SECS)
    ap.add_argument('--run-label', metavar='STR',
                    help='explicit provenance label for --apply-peaks; if omitted, '
                         'derived from the log (argv + test count + git HEAD/date)')
    opts = ap.parse_args(argv)
    if opts.jobs < 1:
        ap.error('-j must be >= 1')
    if opts.apply_peaks:
        return apply_peaks(opts.apply_peaks, dry_run=opts.dry_run, run_label=opts.run_label)
    if opts.prefix:
        return print_wrapper_prefix(*opts.prefix)
    if opts.list:
        return print_list()
    names = select(opts.names, opts)
    if opts.dry_run:
        return print_plan(names, opts)

    log = Log(None if opts.log == '-' else opts.log, quiet=opts.quiet)
    try:
        return _run_all(names, opts, log)
    finally:
        log.close()


def _run_all(names, opts, log: Log):
    override = os.environ.get('MEMLIMIT_GB', '').strip()
    log.line('=' * 78)
    log.line(f'suite: {" ".join(sys.argv)}')
    for k, v in env_state(opts, names):
        log.line(f'  {k:<12} {v}')
    log.line(f'  {"memclass":<12} {MEMCLASS}')
    log.line(f'  {"budget":<12} {memslot_budget():g} GB reserved out of one '
             f'machine-wide ledger (MEMSLOT_BUDGET_GB); every job takes its '
             f'class before it starts')
    for line in memclass_report_lines():
        log.line('  ' + line)
    # Which enumeration produced the fan-out item list. The two differ in a way
    # that matters: the glob fallback picks up whatever transient files happen
    # to be in the repo root, which is the race this line exists to make
    # visible. A reader seeing `glob` in a log knows the sweep's item list was
    # not content-controlled.
    log.line(f'  {"fan-out":<12} {len(MOJO_FILES)} tracked *.mojo items'
             + ('' if _MOJO_FILES_ARE_TRACKED
                else '  (GLOB FALLBACK — not a git checkout)'))
    log.line('')

    if not opts.quiet:
        print(f'suite: {len(names)} tests, -j{opts.jobs}, '
              f'{"serial, output streamed" if opts.jobs == 1 else "parallel"}'
              + (f', MEMLIMIT_GB={override}' if override else '')
              + f', {memslot_budget():g} GB memory budget')
        if override in ('0', '0.0'):
            print('suite: MEMLIMIT_GB=0 — NO memory ceiling on anything, and '
                  'nothing is reserved. Please watch the machine.')

    jobs, per_test = plan_for(names, opts)
    for name in names:
        spec = REGISTRY[name]
        cls = memclass_for(spec)
        if is_disabled(spec):
            # The memclass and the peak still go in the log, and the
            # reservation is recorded as the 0 it is: a disabled job is a
            # record of what a job will cost, and the log is where a reader
            # looks up why this run was cheaper than the registry suggests.
            log.line(f'plan: {name}: DISABLED, 0 job(s), not run '
                     f'(bug doc {spec.disabled} is the switch) '
                     f'mem={cls}={memlimit(cls):g}GB when turned on, '
                     f'reserved {reserved_gb(spec):g} GB now')
            continue
        log.line(f'plan: {name}: {per_test[name]} job(s), driver='
                 f'{getattr(spec, "driver", "fanout")}'
                 + f' mem={cls}={memlimit(cls):g}GB'
                 + (' DEFAULT' if not spec.mem else '')
                 + (' EXCLUSIVE' if spec.excl else '')
                 + (f' after {", ".join(spec.deps)}' if spec.deps else ''))
    log.line('')

    state, results, wall, peak = execute(jobs, per_test, opts, log)
    return report(names, state, results, wall, peak, opts, log)


if __name__ == '__main__':
    sys.exit(main())
