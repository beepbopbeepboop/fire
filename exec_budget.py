#!/usr/bin/env python3
"""Per-child subprocess budgets for the test suites, and why they are large.

Every one of these numbers was originally 10, 20 or 30 seconds, chosen as "much
more than a tiny program needs" and therefore meaning nothing. They are not
meaningless now, but only because of what they cost: on a loaded machine they
were firing, and a timeout inside a test file is reported as an ordinary FAIL,
i.e. as a compiler bug.

Measured, in one full `make gate` at `-j18`:

    runner            FAIL int_is_64bit          timed out after 10 seconds
    modcache          traceback, TimeoutExpired  timeout=20
    gimplegenerators  FAIL 4 cases               timed out after 10 seconds

All three pass standalone -- `runner` 17/17, `modcache` 83/83,
`gimplegenerators` 155/155 -- so none of them was a miscompile. The cause is
structural, not bad luck: a test's total duration includes every compile AND
every run, and under `-j18` with the machine-wide memslot queue a single
`gcc -fgimple` or a single process launch can exceed a budget sized for a
program that runs in milliseconds. This box also hosts other worktrees, so the
baseline load is not zero.

## Why the fix is layering and not forgiveness

There is exactly one hang detector that can be trusted to be *labelled*: the
suite's per-job timeout, which kills the job and records it as a failure in its
own class tagged `[TIMEOUT]`. `tools/suite.py` now arms that for every
registered test that does not name its own (`DEFAULT_JOB_TIMEOUT_S`, 3600 s --
~6x the slowest healthy test measured). So the inner budgets below no longer
have to carry that job at all. They only have to be:

  * far above the healthy case, so load cannot reach them, and
  * far below the job timeout, so a wedged child is still reaped long before
    the job is killed and the whole job's other results are lost.

Nothing here absorbs a hang: `expect=` does not forgive a timeout (a job killed
at its timeout has reported nothing, so forgiving it would be a way to not run a
test and call the run green), and a job that exceeds the suite timeout is still
a red run.

A wall budget is a claim about the MACHINE as well as the program, and "far
above the healthy case so load cannot reach it" turned out to be unkeepable:
on 2026-12-09 a `runner` case that executes in 0.15 s reached a 120 s wall
budget in the full gate and passed 17/17 alone. For a compiled IMAGE the honest
wedge detector is CPU time, which load does not inflate; `run_program` below
bounds a run that way, with the wall clock kept only as a backstop for a child
that consumes no CPU at all. `runner` uses it, and it is the model for any
suite still sizing a run with `RUN_TIMEOUT_S`.

## Using these

    from exec_budget import COMPILE_TIMEOUT_S, RUN_TIMEOUT_S
    from exec_budget import run_program, run_captured, BudgetExceeded

Prefer these over a literal. A literal is how this defect spread across 29
files in the first place, and a reader has no way to tell a deliberate 5-second
budget from a stale one.
"""
import collections
import os
import subprocess
import sys
import tempfile

# A single `gcc -fgimple` over one module, or the link of the result. Measured
# individually in the tens of seconds when several run at once; 600 s is ~50x the
# observed worst case and still 6x inside DEFAULT_JOB_TIMEOUT_S.
COMPILE_TIMEOUT_S = 600

# Linking a produced executable is cheaper than compiling it but shares the same
# contention, so it gets the same budget rather than a second guess.
LINK_TIMEOUT_S = 600

# Running a compiled program. These are snippets that execute in milliseconds;
# 120 s is four orders of magnitude above the healthy case.
#
# It is NOT, however, a bound load cannot reach, and 2026-12-09 is the
# measurement: `runner`'s `test_simple.mojo`, a program that executes in 0.15 s,
# was reported `timed out after 120 seconds` in the full gate at `8676ef1bd6`
# while the same job passed 17/17 alone in 102 s. A wall budget is a claim about
# the MACHINE, and this box's gate holds its whole 96 GB budget with 18
# whole-closure compiles at once. `runner`'s children are therefore bounded by
# CPU time, not this constant: see `RUN_CPU_BUDGET_S` and `run_program` below,
# and the gate red at `8676ef1bd6` for the case that forced it. A suite still
# on this wall budget should consider the same move; the CPU bound cannot be
# reached by a starved child at any system load.
RUN_TIMEOUT_S = 120

# Building the stdlib, or any other whole-tree sweep that compiles hundreds of
# files in one child. Far above any healthy observation, and still well inside
# the job timeout.
SWEEP_TIMEOUT_S = 1800

# Two aliases for the two a build-and-run suite actually has, because "which of
# these is the child I am about to spawn" is the first question a call site asks
# and the answer is the same two constants. `BUILD_TIMEOUT` is a COMPILATION, so
# it is the compile budget; `RUN_TIMEOUT` is an execution. A file that had its
# own `BUILD_TIMEOUT = 300` / `RUN_TIMEOUT = 60` was a file that had answered
# that question locally, which is the thing `tools/suite.py`'s `STALE_PER_CHILD_
# BUDGETS` census cannot see — it walks `timeout=` keywords, not constants.
BUILD_TIMEOUT = COMPILE_TIMEOUT_S
RUN_TIMEOUT = RUN_TIMEOUT_S

# ── how a child ENDED, as its own status rather than an exit number ────────
#
# A negative `subprocess` return code is the ONLY record of which signal killed
# a child, and printing it as a number is how "the machine killed it" and "the
# module answered wrongly" come to print the same line. Measured, on
# `test_formal_os_backing.py`: two of six full runs were 56/58 and both times the
# same pair of `stat_*` cases died with `exit -9, stderr ''` and nothing else —
# which reads as a defect in the `os` module and is not one. `bugs/OPEN_WORK.md`
# §C2 says it by name ("a SIGKILL here is evidence of nothing: a manual `kill -9`
# and an OS kill are the same signal"), and this is the mechanical half of that
# sentence: name the signal, and say that nothing in a test harness signals a
# child it launched for a timeout (it reports `TIMEOUT_RC` and stops waiting, or
# sends SIGTERM and then SIGKILL — which is stated where it happens, not
# here).
#
# Four suites hand-rolled this with four different wordings, one of which printed
# a bare `signal 9`; one implementation is the point.

# What `run_child` below reports for a child that exceeded its budget, chosen to
# be a status no compiled program of ours returns and distinct from every signal.
TIMEOUT_RC = 124


def signal_name(rc: int) -> str:
    """`"SIGSEGV"` for `-11`, `"signal 11"` for a signal this host has no name for."""
    import signal as _signal
    try:
        return _signal.Signals(-rc).name
    except (ValueError, AttributeError):
        return f"signal {-rc}"


def child_died_by_signal(rc: int) -> bool:
    """Whether `rc` says a SIGNAL ended the child, rather than an exit status.

    `rc == 0` and any positive `rc` are the child's own exit status; a negative
    one is `-signal`. `TIMEOUT_RC` is deliberately NOT a signal — it is the
    harness's own convention for a child it stopped waiting for, and calling it
    one would put a budget in the same class as a crash.
    """
    return isinstance(rc, int) and rc < 0


# The signals a program CANNOT raise on itself, so a death by one of them is a
# fact about the machine and not an answer the subject gave: SIGKILL is the
# kernel's (nothing catches or ignores it), SIGTERM the supervisor's, SIGINT the
# terminal's. The complement is a FAULT — SIGSEGV, SIGBUS, SIGFPE, SIGILL,
# SIGABRT — which the subject raised on itself, and a suite whose subject is a
# compiled image must not excuse that one: it is the death it exists to catch.
# Named, not numbered, so the set is the same on every host.
EXTERNAL_SIGNAL_NAMES = frozenset(("SIGKILL", "SIGTERM", "SIGINT"))


def died_by_external_signal(rc: int) -> bool:
    """Whether `rc` is a death by a signal nothing a harness sends causes.

    `child_died_by_signal` says a signal ended the child; this says the signal
    was the KERNEL's or the SUPERVISOR's rather than the child's own, which is
    the difference between "look at the machine, re-run it alone" and "look at
    the subject". A harness never signals a child it launched for a timeout —
    it reports `TIMEOUT_RC` and stops waiting, or sends `SIGTERM` then `SIGKILL`,
    and both are stated where they happen — so a suite may safely treat this as
    "no verdict was obtained".
    """
    return child_died_by_signal(rc) and signal_name(rc) in EXTERNAL_SIGNAL_NAMES


def child_exit_reason(rc: int, stderr: str = "", tail: int = 300,
                      subject: str = "the process") -> str:
    """One sentence naming HOW a child ended, for a failure message.

    The three cases a reader has to be able to tell apart, because each needs a
    different next step and none of them is "look at the module":

      * `the image exited 7` — it ran and chose 7. A wrong answer, or a refusal
        it does not print. Look at the module.
      * `the image was killed by SIGSEGV (wait status -11)` — a fault in the
        compiled image. Look at the module, and this is the one the bare number
        used to hide.
      * `the image was killed by SIGKILL … nothing this harness sends` — a
        resource death. Look at the machine, and re-run it alone before reading
        anything into it.

    `subject` is the noun so the sentence composes at every call site — a suite
    that reports "the build" and one that reports "the image" can both use it,
    and quoting the result keeps its subject. `stderr` is appended when there is
    any, truncated to `tail` characters, because a crash's stderr is often where
    its reason is and an empty one is itself the information (a SIGKILL prints
    nothing).
    """
    err = (stderr or "").strip()
    tail_text = f", stderr: {err[-tail:]}" if err else ", with no stderr"
    if child_died_by_signal(rc):
        name = signal_name(rc)
        who = ("nothing this harness sends a child it launched for a timeout: "
               "the harness reports %d and stops waiting, or sends SIGTERM "
               "first" % TIMEOUT_RC) if name in ("SIGKILL", "SIGTERM") else \
            "a signal the image itself raised"
        return (f"{subject} was killed by {name} (wait status {rc}), which is "
                f"{who}{tail_text}")
    if rc == TIMEOUT_RC:
        return (f"{subject} did not finish within its budget "
                f"({TIMEOUT_RC}){tail_text}")
    return f"{subject} exited {rc}{tail_text}"


# ── the RUN bound that load cannot reach: CPU time, not wall clock ─────────
#
# A wall-clock budget for a child says two things at once: "this program cannot
# legitimately take this long" (a claim about the program) and "not even a
# loaded machine can take this long to run it" (a claim about the machine). The
# second was false on 2026-12-09. `runner`'s `test_simple.mojo` -- a program
# that executes in 0.15 s -- was reported `timed out after 120 seconds` in the
# full gate at `8676ef1bd6`, while the same job passed 17/17 alone in 102 s.
# The gate held every byte of its 96 GB budget and ran 18 whole-closure compiles
# at once; on that box a runnable child can wait minutes for a time slice. No
# wall number chosen from healthy-machine measurements is a bound on how bad
# the load can get, only a guess at it, and a bigger guess is still a guess.
#
# CPU time is the axis system load does not move, and the two states it
# separates are exactly the two a harness has to tell apart:
#
#   * STARVED -- alive, but not getting scheduled. It accumulates CPU time in
#     proportion to the service it receives, so its CPU bound is nowhere near
#     being reached no matter how long the wall clock runs. This is a fact about
#     the machine, not a verdict on the compiled image, and it must not be
#     reported as one.
#   * WEDGED -- spinning. It burns CPU as fast as the scheduler lets it, so it
#     reaches the CPU bound whatever the load. This IS a verdict on the image.
#
# The meter is the kernel's, `RLIMIT_CPU`: it charges every thread of the
# process, it cannot miss a spike between two `ps` samples, and at the soft
# limit it sends SIGXCPU (then SIGKILL at the hard limit, so a child that
# catches SIGXCPU is still stopped). `formal/lean.py` bounds a proof the same
# way, for the same reason -- a Lean proof can burn every core while its wall
# clock looks ordinary -- and this is the same mechanism applied to a compiled
# test image.
#
# The wall clock is kept, but only as a BACKSTOP for the third state: a child
# that is neither running nor finishing (blocked on I/O, stopped by the OS, or
# a machine that has gone away) consumes no CPU and so would never trip the CPU
# bound. That case must not hold a job open for ever, but it is not a wedge and
# the message says so.

# A compiled test image's healthy CPU time, measured 2026-12-09: every case in
# `test_runner.py` executes in 0.01-0.15 s wall, so 10 CPU seconds is more than
# 100x the slowest of them. A starved child cannot reach it (see above); a
# spinning one reaches it in 10 s of CPU instead of a minute of wall.
RUN_CPU_BUDGET_S = 10

# The wall backstop, and deliberately NOT a wedge detector. 1500 s is 12x the
# worst child stall the 2026-12-09 gate showed (its `runner` job took 726 s
# against 102 s healthy) and still well inside `DEFAULT_JOB_TIMEOUT_S` (3600),
# so a blocked child is reaped before the job is, and the job keeps the results
# it already collected.
RUN_WALL_BACKSTOP_S = 1500.0

# Past SIGXCPU the kernel sends SIGKILL at the hard limit, so a child that
# catches or ignores SIGXCPU is still stopped. The same allowance
# `formal/lean.py` makes, for the same reason.
_CPU_HARD_GRACE_S = 30.0


def _cpu_budget(cpu_s: float):
    """A `preexec_fn` that puts `RLIMIT_CPU` on the child.

    Clamped to whatever hard limit we inherited, because raising one is a
    privilege this process does not have and `setrlimit` fails outright rather
    than clamping -- which would lose the bound entirely on a machine started
    under a tight `ulimit -t`.
    """
    def install():
        import resource
        try:
            _soft_now, hard_now = resource.getrlimit(resource.RLIMIT_CPU)
            soft = max(1, int(cpu_s))
            hard = soft + int(_CPU_HARD_GRACE_S)
            if hard_now != resource.RLIM_INFINITY:
                hard = min(hard, hard_now)
                soft = min(soft, hard)
            resource.setrlimit(resource.RLIMIT_CPU, (soft, hard))
        except (OSError, ValueError, ImportError):
            # A platform without RLIMIT_CPU keeps the wall backstop, which is a
            # weaker bound rather than no bound. Silently, because a launcher
            # that refuses to run is worse than one with one bound.
            pass
    return install


class BudgetExceeded(RuntimeError):
    """A bounded run that did not finish, naming WHICH bound it hit.

    `kind` is `'cpu'` (the image is wedged -- look at the image) or `'wall'`
    (the image was alive but made no CPU progress -- look at the machine).
    `rc` is None for a wall kill (there is no exit status to report) and the
    signal status for a CPU kill.
    """

    def __init__(self, kind: str, message: str, rc=None, stdout=b'', stderr=b''):
        super().__init__(message)
        self.kind = kind
        self.rc = rc
        self.stdout = stdout
        self.stderr = stderr


#: What `run_program` returns for a child that finished: its exit status and
#: its two streams, undecoded so each caller keeps its own error policy.
RunResult = collections.namedtuple('RunResult', 'rc stdout stderr')


def run_program(argv, *, cpu_s: float = RUN_CPU_BUDGET_S,
                wall_s: float = RUN_WALL_BACKSTOP_S, cwd=None, env=None,
                pass_fds=(), on_start=None, subject: str = 'the program',
                input=None, new_session: bool = True):
    """Run one child program under a CPU wedge bound and a wall backstop.

    Raises `BudgetExceeded` naming the bound it hit; returns a `RunResult`
    otherwise. The child gets its own process group and its whole tree is
    killed on a breach, so a program that spawns a helper cannot leave it
    running (the kill is `tools.procrun.kill_group`, the tree kill the suite
    uses everywhere).

    `new_session=False` is for the ONE shape that has to OBSERVE the
    inheritance the default deliberately breaks: `test_formal_os.py`'s
    `getpgid` case asserts that an image started as a child of the test reports
    the TEST's process group, which a child in its own session can never do.
    Such a child stays in the caller's group, so a breach kills its tree by
    pid (`procrun.kill_tree`, the walk `kill_group` is itself built on) instead
    of with `killpg`: a group kill aimed at a child that shares our group would
    signal this process and everything next to it.

    `pass_fds` is forwarded to `Popen`: a child that reads a socket the parent
    created must be handed that fd, and the fd number is what the program's
    source embeds.

    `on_start(pid)` runs once the child is live and BEFORE it is waited on,
    which is what lets a test act on the child mid-run: stall it (a stopped
    process is the starved case made deterministic), or make a delayed write
    to a pipe the child is blocked on. If it raises, the child is killed
    rather than left running.

    `input` is the child's stdin, as bytes (a str is sent as UTF-8), the same
    as `subprocess.run(input=...)`. It is spooled to a temporary file rather
    than written through a pipe, so a child that reads it in full and writes
    a lot of output cannot deadlock the parent. With no `input`, `stdin` is
    `/dev/null`: a test image must not wait on a terminal.
    """
    import signal
    import subprocess
    from tools import procrun

    if isinstance(input, str):
        input = input.encode('utf-8')
    with tempfile.TemporaryFile(mode='w+b') as out, \
            tempfile.TemporaryFile(mode='w+b') as err, \
            tempfile.TemporaryFile(mode='w+b') as stdin:
        if input is None:
            stdin_fd = subprocess.DEVNULL
        else:
            stdin.write(input)
            stdin.seek(0)
            stdin_fd = stdin
        proc = subprocess.Popen(
            [str(a) for a in argv], cwd=cwd, env=env,
            stdin=stdin_fd, stdout=out, stderr=err,
            pass_fds=tuple(pass_fds),
            start_new_session=new_session, preexec_fn=_cpu_budget(cpu_s))

        def stop():
            """Kill the child's whole tree, the way the process group it lives
            in allows: `killpg` when it leads one, a pid walk when it does not
            (`new_session=False` puts it in OURS, where `killpg` is suicide)."""
            if new_session:
                procrun.kill_group(proc)
            else:
                procrun.kill_tree(proc.pid)

        if on_start:
            try:
                on_start(proc.pid)
            except BaseException:
                stop()
                proc.wait()
                raise
        try:
            rc = proc.wait(timeout=wall_s)
            # The rlimit fires INSIDE the child, so a wedge can arrive here as
            # a clean exit carrying a signal status and no exception at all.
            if rc is not None and rc < 0 and -rc == signal.SIGXCPU:
                stop()   # anything the wedge started
                out.seek(0)
                err.seek(0)
                stderr = err.read()
                raise BudgetExceeded(
                    'cpu',
                    f'{subject} burned {cpu_s:g}s of CPU without finishing '
                    f'(wait status {rc}) -- that is a wedge, not load, and it '
                    f'was killed at its CPU budget'
                    + (f', stderr: {_stderr_tail(stderr)}' if stderr.strip()
                       else ''),
                    rc=rc, stdout=out.read(), stderr=stderr)
        except subprocess.TimeoutExpired:
            stop()
            out.seek(0)
            err.seek(0)
            raise BudgetExceeded(
                'wall',
                f'{subject} was still alive after {wall_s:g}s of wall clock '
                f'and its CPU time never reached the {cpu_s:g}s wedge bound: '
                f'it was starved or blocked, not wedged. Killed by the wall '
                f'backstop, which is a fact about the machine, not a verdict '
                f'on the image',
                stdout=out.read(), stderr=err.read())
        out.seek(0)
        err.seek(0)
        return RunResult(rc, out.read(), err.read())


def _stderr_tail(stderr, limit: int = 300) -> str:
    text = (stderr or b'').decode('utf-8', 'replace').strip()
    return text[-limit:]


def run_captured(argv, *, env=None, cwd=None, cpu_s: float = RUN_CPU_BUDGET_S,
                 wall_s: float = RUN_WALL_BACKSTOP_S, subject=None,
                 text: bool = True, input=None, on_start=None,
                 new_session: bool = True):
    """`subprocess.run(..., capture_output=True, text=True)` under the CPU bound.

    The shape a test file's run sites read is a `subprocess.CompletedProcess`,
    so this is the one place that builds it: a suite that wants a run bounded by
    `run_program` gets the same return value it had from `subprocess.run`, and
    only the bound changes. `text=False` keeps the streams as BYTES, the same
    way `subprocess.run(text=False)` does: a row that decodes a stream itself
    (to prove a refusal's bytes are valid UTF-8, say) cannot be handed text
    that was decoded with replacement characters, because the replacement is
    exactly what it is checking for. `input` is the child's stdin, as
    `run_program` takes it. `on_start` and `new_session` are `run_program`'s
    too: the first is how a caller that has to name the child (`getpid`, say)
    gets its pid without a second spawn, the second is for the one case that
    has to observe process-group inheritance. A `BudgetExceeded` (a wedge, or
    a wall backstop) propagates to the caller rather than being reported as an
    exit status.
    """
    if subject is None:
        subject = os.path.basename(str(argv[0]))
    res = run_program(argv, env=env, cwd=cwd, cpu_s=cpu_s, wall_s=wall_s,
                      subject=subject, input=input, on_start=on_start,
                      new_session=new_session)
    out, err = res.stdout, res.stderr
    if text:
        out = out.decode('utf-8', 'replace')
        err = err.decode('utf-8', 'replace')
    return subprocess.CompletedProcess([str(a) for a in argv], res.rc, out, err)


# The names a compile or link budget is passed under. A `timeout=` keyword that
# names one of these is a compile, not a run, and is exempt from the run pin.
# `SWEEP_TIMEOUT_S` is here for the same reason: it bounds a whole-tree compile
# (the stdlib sweep), so it is a compile budget whatever a particular call site
# compiled.
NON_RUN_BUDGET_NAMES = frozenset(("COMPILE_TIMEOUT_S", "BUILD_TIMEOUT",
                                  "LINK_TIMEOUT_S", "SWEEP_TIMEOUT_S"))

# The names a RUN budget is passed under. These are what the tree-wide pin
# tracks (`--census --run-budget`): the budget's NAME is the file's statement
# that the child is a program, so a site that carries one is a run site without
# needing a subprocess-vs-wait classifier. Sites that spell their budget as a
# number instead are `test_suite.py`'s `STALE_PER_CHILD_BUDGETS` ratchet's.
RUN_BUDGET_NAMES = frozenset(("RUN_TIMEOUT_S", "RUN_TIMEOUT", "EXE_TIMEOUT_S"))


def _budget_name(value):
    """The budget's name: `X` for a bare name, `X` for `mod.X`, else None."""
    import ast
    if isinstance(value, ast.Name):
        return value.id
    if isinstance(value, ast.Attribute):
        return value.attr
    return None


def wall_timeout_sites(tree, exempt=NON_RUN_BUDGET_NAMES):
    """`(line, called-name, budget)` for every call passing a wall `timeout=`.

    The shared AST half of the per-file pins (`test_*.py`'s
    `test_every_run_is_cpu_bounded`): a call whose `timeout=` value is a bare
    name in `exempt` is a compile or link budget and is not counted; any other
    `timeout=` is a wall-clock bound on something, and a run that must not be
    bounded by a wall clock belongs under `run_program`. Walks the parsed tree,
    so it cannot drift from the call sites it pins.

    `wall_timeout_lines` is the pinned shape; this one carries the called name
    and the budget spelling for `--census`, which has to tell a run
    (`subprocess.run`) apart from a wait (`lock.acquire`) without a second walk.

    The budget is matched by its LAST name component, so `BUILD_TIMEOUT` and
    `J.BUILD_TIMEOUT` (a constant imported as a module attribute) are the same
    budget: a compile spelled through a module is exempt like one spelled bare.
    """
    import ast
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        for kw in node.keywords:
            if kw.arg != "timeout":
                continue
            if _budget_name(kw.value) in exempt:
                continue
            found.append((node.lineno, ast.unparse(node.func),
                          ast.unparse(kw.value)))
    return sorted(found)


def wall_timeout_lines(tree, exempt=NON_RUN_BUDGET_NAMES):
    """Line numbers of every call in `tree` that passes a wall `timeout=` keyword."""
    return sorted({line for line, _call, _budget
                   in wall_timeout_sites(tree, exempt)})


def _parse_file(path):
    """The parsed tree of `path`. Raises `OSError` or `SyntaxError`.

    A docstring with a `\\`` escape in it is the file's business, not the
    census's, so the SyntaxWarning it draws is suppressed here.
    """
    import ast
    import warnings
    with open(path, encoding="utf-8", errors="replace") as f:
        source = f.read()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        return ast.parse(source, filename=path)


def wall_run_lines(path, exempt=NON_RUN_BUDGET_NAMES):
    """Sorted line numbers of every wall `timeout=` call in the file at `path`.

    The one shared walk behind every per-file pin (`test_*.py`'s
    `test_every_run_is_cpu_bounded`): a pin calls `wall_run_lines(__file__)` and
    asserts the result is empty. It is the only place a pin opens and parses a
    file, so the walk cannot drift between pins. Compile and link budgets are
    exempt, as in `wall_timeout_lines`; a pin whose file declares its own wall
    budgets (test_formal_sweep.py's two SIGTERM waits) widens `exempt` for them
    instead of keeping its own open/parse walk. Raises `OSError` or
    `SyntaxError`.
    """
    return wall_timeout_lines(_parse_file(path), exempt=exempt)


def _parameter_names(args):
    """Every parameter name of a function definition's `arguments` node."""
    names = {a.arg for a in (list(getattr(args, 'posonlyargs', []))
                             + list(args.args) + list(args.kwonlyargs))}
    if args.vararg is not None:
        names.add(args.vararg.arg)
    if args.kwarg is not None:
        names.add(args.kwarg.arg)
    return frozenset(names)


def _argv_first_element(expr):
    """The first element of an argv spelled as a literal list/tuple (or a
    `+` concatenation whose leftmost piece is one), else None."""
    import ast
    if isinstance(expr, (ast.List, ast.Tuple)):
        return expr.elts[0] if expr.elts else None
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        return _argv_first_element(expr.left)
    return None


def _call_argv_is_sys_executable(call):
    """Whether `call`'s argv literally starts with `sys.executable`."""
    import ast
    argv = call.args[0] if call.args else None
    if argv is None:
        for kw in call.keywords:
            if kw.arg == 'args':
                argv = kw.value
                break
    first = _argv_first_element(argv) if argv is not None else None
    return (isinstance(first, ast.Attribute) and first.attr == 'executable'
            and isinstance(first.value, ast.Name)
            and first.value.id == 'sys')


def run_budget_sites(tree):
    """The wall-`timeout=` sites that bound a RUN, for `--census
    --run-budget` and `--check` (the tree-wide pin's definition, shared by
    both so they cannot disagree about what counts).

    Two shapes count:

    * the budget is NAME-classified as a run (`RUN_BUDGET_NAMES`), as
      before; and
    * the budget is a bare PARAMETER of an enclosing function and the
      call's argv literally starts with `sys.executable` -- a CPython
      reference run of a test program threaded through a helper, the shape
      `test_gimple_runner.py`'s `_compile_n_files_and_run` had. A parameter
      name carries no category, so `--check`/`--census --run-budget`, which
      classified only by that name, answered "0 sites" for a file still
      running children under a wall clock. The argv is what says the child
      is a Python run; the parameter's DEFAULT is deliberately not
      consulted, because the site that was found is exactly a compile
      default (`COMPILE_TIMEOUT_S`) spent on a CPython run -- resolving
      defaults would classify it as the compile it is not.

    The shapes that stay compiles/waits are the ones this rule is careful
    not to sweep in: a `timeout=<parameter>` on a gcc argv (the child is
    the compiler, whatever the budget's name), a compiler invoked through
    Python under a named compile budget (`[sys.executable, FIRE]` with
    `timeout=BUILD_TIMEOUT` -- exempt by name, as in `wall_timeout_sites`),
    a non-parameter constant on a `sys.executable` child (a module-level
    budget spelled at the site, `tools/pydiff.py`'s `ONE_TIMEOUT_S`), and a
    wait with no argv (`lock.acquire(timeout=...)`). A helper that threads
    a budget as a parameter to a Python-invoked COMPILER with a literal
    `[sys.executable, ...]` argv will surface here for a human to look at;
    spelling the compile budget by name at that call site is what
    classifies it as a compile. An argv built in a variable is not seen at
    all -- the walk classifies literal argvs only, which is the shape every
    site this census has ever pinned is written in.
    """
    import ast
    found = set()

    def visit(node, params):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.Lambda)):
            params = params | _parameter_names(node.args)
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg != 'timeout':
                    continue
                budget = ast.unparse(kw.value)
                if _budget_name(kw.value) in RUN_BUDGET_NAMES or (
                        isinstance(kw.value, ast.Name)
                        and kw.value.id in params
                        and _call_argv_is_sys_executable(node)):
                    found.add((node.lineno, ast.unparse(node.func), budget))
        for child in ast.iter_child_nodes(node):
            visit(child, params)

    visit(tree, frozenset())
    return sorted(found)


def _collect_run_sites(paths):
    """`(rows, errors)` for `paths`: rows is `[(path, sites)]` for the files
    that carry a run-budget wall site, errors the count of files that could
    not be read or parsed (each named on stderr). The one walk behind
    `check_files` and `check_tree`, so the two cannot disagree about what a
    site is.
    """
    rows = []
    errors = 0
    for path in paths:
        try:
            tree = _parse_file(path)
        except OSError as e:
            print(f"{path}: cannot read: {e.strerror}", file=sys.stderr)
            errors += 1
            continue
        except SyntaxError as e:
            print(f"{path}:{e.lineno}: does not parse: {e.msg}", file=sys.stderr)
            errors += 1
            continue
        sites = run_budget_sites(tree)
        if sites:
            rows.append((path, sites))
    return rows, errors


def check_files(paths):
    """Print every run-budget wall site in `paths`; return the exit status.

    Output is `path:line: call(timeout=budget)` per site, a format the
    converting parts pin against, so keep it stable. Exit status: 2 if a path
    could not be read or parsed (the path is named on stderr), else 1 if any
    site was found, else 0. An unreadable path is an error and never a silent
    pass.
    """
    rows, errors = _collect_run_sites(paths)
    sites = 0
    for path, file_sites in rows:
        for line, call, budget in file_sites:
            print(f"{path}:{line}: {call}(timeout={budget})")
            sites += 1
    if errors:
        return 2
    return 1 if sites else 0


def census_paths(root='.'):
    """The files the tree-wide census and pin walk: `test_*.py` and `tools/*.py`.

    One list for both halves, because `--census --run-budget` and
    `--check-tree` are the same question asked of the same corpus: a census
    that walked a different set of files than the pin would be a census of
    itself.
    """
    import glob
    return sorted(os.path.normpath(p)
                  for p in (glob.glob(os.path.join(root, 'test_*.py'))
                            + glob.glob(os.path.join(root, 'tools', '*.py'))))


def check_tree(root='.'):
    """The tree-wide run-budget pin: no wall-clock RUN site in the tree.

    `--check-tree`'s body: walk every `test_*.py` and `tools/*.py` under
    `root` (the repo root for the registered `exec-budget-check` job, a
    fixture directory in the tests) and print every `run_budget_sites` site
    in `check_files`' stable `path:line: call(timeout=budget)` form, paths
    relative to `root`. This is the strict end state the run-budget campaign
    was registered for (part23-part10, 2026-12-12): the census reached 0
    when the last three files' sites were converted or re-spelled as the
    compile budgets they always were, so there is no residue table to retire
    and any site at all fails. `--check-tree` is `check_files` over
    `census_paths(root)`, spelled as one command so the registered job's
    argv does not freeze a thousand-file list at import time.

    Exit status: 2 if a file could not be read or parsed (named on stderr,
    and never a silent pass), 1 if any site was found, else 0. On a clean
    walk it prints the census's own summary line.
    """
    paths = census_paths(root)
    rows, errors = _collect_run_sites(paths)
    if errors:
        return 2
    total = 0
    for path, sites in rows:
        rel = os.path.relpath(path, root)
        for line, call, budget in sites:
            print(f"{rel}:{line}: {call}(timeout={budget})")
            total += 1
    print(f"{total} wall `timeout=` site(s) in {len(rows)} file(s)")
    return 1 if total else 0


def main(argv=None):
    """The census the wall-budget campaign is worked from.

    `python3 exec_budget.py --census` lists every `test_*.py` at the tree root
    and `tools/*.py` whose AST still carries a wall `timeout=`, with the count
    and the `--sites` spelling of each call, largest first. The campaign's own
    next step (convert the next suite) starts by reading the top of this list,
    and every previous round re-derived it by hand -- with three different
    answers, because the definition kept being restated instead of reused.

    `--run-budget` narrows it to the run sites `run_budget_sites` defines
    (a budget named in `RUN_BUDGET_NAMES`, or a `timeout=<parameter>` on a
    `sys.executable` argv), which is the tree-wide pin's definition: the rest
    of the list is compile budgets (exempt by name), job timeouts and waits,
    and those are wall clocks on purpose.

    `--check-tree` is that pin as a command: `--check` over every
    `test_*.py` and `tools/*.py` (`census_paths`), so the registered
    `exec-budget-check` job and this census cannot disagree about the corpus.
    """
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--census", action="store_true",
                    help="wall `timeout=` call sites left in the tree")
    ap.add_argument("--run-budget", action="store_true",
                    help="with --census, only sites whose budget is a RUN budget")
    ap.add_argument("--sites", action="store_true",
                    help="with --census, name each call and its budget")
    ap.add_argument("--check", nargs="+", metavar="FILE",
                    help="exit 1 and print `path:line:` for every RUN-budget "
                         "wall site in FILE(s); exit 0 if there are none, 2 if "
                         "a FILE is missing or does not parse")
    ap.add_argument("--check-tree", action="store_true",
                    help="exit 1 and print `path:line:` for every RUN-budget "
                         "wall site in every test_*.py and tools/*.py; the "
                         "registered pin's command")
    args = ap.parse_args(argv)
    if args.check is not None:
        if args.census or args.check_tree:
            ap.error("--check, --census and --check-tree are separate modes")
        return check_files(args.check)
    if args.check_tree:
        if args.census:
            ap.error("--check-tree and --census are separate modes")
        return check_tree()
    if not args.census:
        ap.error("nothing to do: pass --census, --check FILE [FILE ...] or "
                 "--check-tree")

    rows = []
    for path in census_paths():
        try:
            tree = _parse_file(path)
        except (OSError, SyntaxError):
            continue
        sites = wall_timeout_sites(tree)
        if args.run_budget:
            sites = run_budget_sites(tree)
        if sites:
            rows.append((path, sites))
    rows.sort(key=lambda r: (-len(r[1]), r[0]))
    for path, sites in rows:
        print(f"{len(sites):4d}  {path}")
        if args.sites:
            for line, call, budget in sites:
                print(f"        line {line}: {call}(timeout={budget})")
    print(f"\n{sum(len(s) for _p, s in rows)} wall `timeout=` site(s) in "
          f"{len(rows)} file(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
