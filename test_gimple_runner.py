"""Test runner that compiles and executes GIMPLE programs.

Uses gcc (gcc-15 if available, else fallback) with -fgimple to compile and execute
GIMPLE-annotated C code. This tests the GIMPLE backend which is used for the gimple codegen tests.

Per-child budgets come from `exec_budget.py` and every one of them used to be a
literal here — ten of them, from `timeout=10` to `timeout=90`. That is how the
2026-10-03 gate failed this job with `300 passed, 1 failed, 8 timed out`: eight
programs that execute in milliseconds were reported as compiler bugs because
their parent's wall clock ran out under `-j18`. `exec_budget.py` exists to
replace exactly that class of literal and this file had been missed by it (only
five files imported it). The numbers and the measurement behind them are there,
not here; what belongs here is WHICH budget each child is, which is what the
comment at each site now says.
"""
import os
import sys
import platform
import subprocess
import tempfile
from io import StringIO
from build_config import find_gcc
from exec_budget import (COMPILE_TIMEOUT_S, LINK_TIMEOUT_S, RUN_CPU_BUDGET_S,
                         RUN_WALL_BACKSTOP_S, BudgetExceeded, run_captured)
import re

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_HDR = os.path.join(HERE, 'runtime', 'fire_runtime.h')

_PASS = 0
_FAIL = 0
_TIMEOUT = 0


def _run_bounded(argv, **kw):
    """`exec_budget.run_captured`, with the two kinds of kill kept apart.

    A compiled snippet is bounded by its own CPU time (RUN_CPU_BUDGET_S), which
    load cannot move, so a run is never timed out by a busy machine. The only
    way it reports TIMEOUT now is the wall backstop, which is a fact about the
    machine: that is re-raised as `subprocess.TimeoutExpired`, the class every
    caller here already counts as TIMEOUT (infra, not a verdict). A CPU-budget
    kill is a wedge in the image and stays `BudgetExceeded`, which is a
    RuntimeError, so the callers report it as a FAIL with the budget named.
    """
    try:
        return run_captured(argv, **kw)
    except BudgetExceeded as e:
        if e.kind == 'wall':
            raise subprocess.TimeoutExpired(
                [str(a) for a in argv], RUN_WALL_BACKSTOP_S) from e
        raise


def compile_mojo_to_gimple_exe(mojo_src: str, filename: str = '') -> str:
    """Compile mojo source to GIMPLE executable, return path to executable. A
    `filename` ending in `.py` compiles the text as Python source (Python scoping
    rules apply to nested defs)."""
    from gimple_codegen import compile_to_gimple, compile_to_gimple_with_cpp

    # A program with a generator the C++20 path lowers (`gimple_check_all_idiom`)
    # has a companion .cpp that must be built and linked. That is the build the
    # generator runner already does through the production linker, so reuse it
    # rather than refuse the program: this is what `fire.py build` does.
    if filename:
        c_code, cpp_code = compile_to_gimple_with_cpp(mojo_src, filename=filename)
    else:
        c_code, cpp_code = compile_to_gimple_with_cpp(mojo_src)
    if cpp_code.strip():
        import test_gimple_generator_runner as _gen_runner
        return _gen_runner._build_generator_program_from_code(c_code, cpp_code)

    with tempfile.NamedTemporaryFile(mode='w', suffix='.c', delete=False) as f:
        f.write(c_code)
        c_file = f.name

    exe_file = c_file.replace('.c', '.exe')

    try:
        # Compile GIMPLE C to executable using gcc -fgimple
        runtime_dir = os.path.join(HERE, 'runtime')
        sources = [c_file, os.path.join(runtime_dir, 'fire_runtime.c')]
        # A3 stack-switch coroutine runtime (doc/COROUTINE.html): the
        # generated C calls __mgco_* / __mojo_gen_* whenever gimple_gen_coro
        # lowered a generator — which now includes every compiled generator
        # EXPRESSION, since fire_compiler.desugar_genexps rewrites those
        # into real generator functions. fire.py's own build_executable
        # decides this with the identical textual check on the generated C
        # (see its `if '__mgco_' in c_code ...` block); mirror it here so
        # this runner can execute generator programs at all, instead of
        # failing to link with undefined __mojo_gen_new_* symbols.
        if '__mgco_' in c_code or '__mojo_coro_yield_i' in c_code or '__mojo_gen_throw' in c_code:
            import platform as _plat
            _arch_src = ('fire_coro_ctx_aarch64.S'
                         if _plat.machine().lower() in ('arm64', 'aarch64')
                         else 'fire_coro_ctx_generic.c')
            for _cs in ('fire_coro_gen.c', 'fire_coro.c', 'fire_async_sched.c',
                        _arch_src):
                sources.append(os.path.join(runtime_dir, _cs))
        # Compile the program TU with -fgimple and every runtime source
        # PLAIN, in separate objects (the production linker's shape):
        # one mixed invocation puts the runtime itself through the
        # GIMPLE transform, which hangs on setjmp-based `with` regions
        # (contextlib inner part17, measured: plain `with CM():` in
        # main() infinite-loops only under the mixed build).
        _gcc = find_gcc()
        _objs = []
        for _si, _src in enumerate(sources):
            _o = f"{c_file}.o{os.extsep}{_si}.o"
            _flags = ['-fgimple'] if _si == 0 else []
            _r = subprocess.run(
                [_gcc, *_flags, f'-I{runtime_dir}', '-c', '-o', _o, _src],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if _r.returncode != 0:
                raise RuntimeError(
                    f"gcc compilation of {_src} failed: {_r.stderr}")
            _objs.append(_o)
        result = subprocess.run(
            [_gcc, '-o', exe_file, *_objs, '-lm'],
            capture_output=True,
            text=True,
            timeout=COMPILE_TIMEOUT_S
        )
        if result.returncode != 0:
            raise RuntimeError(f"gcc -fgimple compilation failed: {result.stderr}")
        return exe_file
    finally:
        try:
            os.unlink(c_file)
        except:
            pass


def run_executable(exe_path: str) -> int:
    """Execute the program and return its exit code."""
    # RUNNING a compiled snippet that executes in milliseconds: CPU-bounded.
    result = _run_bounded([exe_path], text=False)
    return result.returncode


# Freed memory is filled with 0x55 bytes (macOS libmalloc; ignored elsewhere), so a
# use-after-free reads garbage deterministically instead of "usually still the old
# value". Ownership-freeing tests are only worth having if a wrong free is visible.
_SCRIBBLE_ENV = dict(os.environ, MallocScribble='1')


def run_executable_stdout(exe_path: str) -> str:
    """Execute the program and return its captured stdout, decoded."""
    result = _run_bounded([exe_path], text=False, env=_SCRIBBLE_ENV)
    return result.stdout.decode('utf-8', errors='replace')


def test_gimple_execution(name: str, mojo_src: str, expected_return: int = 0):
    """Test that mojo code compiles to GIMPLE and executes with expected return code."""
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        exe_path = compile_mojo_to_gimple_exe(mojo_src)
        result = run_executable(exe_path)
        if result == expected_return:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected return {expected_return}, got {result}")
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        # A timeout is LOAD, not a wrong answer: these are 30s/10s
        # subprocess budgets, and running this suite back-to-back with the
        # other heavyweight suites can blow them on an otherwise healthy
        # binary. Reporting it as a plain FAIL makes infra noise
        # indistinguishable from a real miscompile, which costs a full
        # debugging cycle to disprove. Counted separately, on its own
        # grep-able prefix.
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1

    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


def test_gimple_stdout_repeated(name: str, mojo_src: str, expected_stdout: str,
                                runs: int = 8):
    """`test_gimple_stdout`, but runs the binary `runs` times and requires
    EVERY run to agree.

    For a bug whose symptom is reading uninitialised or freed memory, one run
    is a coin flip and the test is worth much less than it looks. The
    capture-by-pointer-of-a-pointer case
    (`gimple_lambda_capture_pointer_local_by_value`) was measured at 8/16
    correct, 4/16 wrong answer, 4/16 SIGSEGV — because the lambda read the
    first 8 bytes of the ADDRESS of a stack local, so what it got depended on
    what the stack happened to hold. A single-run assertion there passes half
    the time, which is the worst kind of regression test: green on the gate
    that introduced the bug.

    Reporting the distinct outcomes (not just the first mismatch) matters too,
    because "wrong value" and "crashed" are different bugs and only the first
    one is a silent-wrong-answer.
    """
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        exe_path = compile_mojo_to_gimple_exe(mojo_src)
        seen = {}
        for _ in range(runs):
            try:
                r = _run_bounded([exe_path], text=True)
                key = f"exit {r.returncode}: {r.stdout!r}"
            except subprocess.TimeoutExpired:
                key = "TIMEOUT"
                _TIMEOUT += 1
            seen[key] = seen.get(key, 0) + 1
        if len(seen) == 1 and next(iter(seen)) == f"exit 0: {expected_stdout!r}":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {expected_stdout!r} on all {runs} runs, "
                  f"got {sorted(seen.items(), key=lambda kv: -kv[1])}")
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            for suffix in ('', '.c'):
                try:
                    os.unlink(exe_path + suffix)
                except OSError:
                    pass


def dict_param_reader_is_str(name: str, mojo_src: str, fn: str, want: bool):
    """Assert whether the generated C for `fn` reads a dict slot through
    `mojo_dict_get_str`; return the reader calls it found.

    The stdout assertions cannot see this axis at all: an UNTYPED dict slot is
    read through `mojo_dict_get_int`, so a `char *` value comes back as the
    stored pointer's own digits — an ASLR address that differs run to run and
    no equality assertion can pin. What IS pinnable is which accessor the
    generated C chose, and that is the entire content of the cross-call
    dict-value contract, so both its positive and its negative case are
    asserted this way."""
    global _PASS, _FAIL
    from gimple_codegen import compile_to_gimple
    try:
        c = compile_to_gimple(mojo_src, do_imports=False, filename='dvt.py')
        # The mangled DEFINITION, not the forward declaration: `c.index(f'{fn}_')`
        # finds the prototype first, whose `\n}`-terminated "body" is some
        # unrelated function that follows it.
        m = re.search(rf'^[^\n]*\b{fn}_[0-9a-f]+ \([^;]*\)\n\{{', c, re.M)
        if m is None:
            raise AssertionError(f'no definition of {fn}_ found in the generated C')
        body = c[m.end():c.index('\n}', m.end())]
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return []
    reads = [ln.strip() for ln in body.splitlines()
             if 'mojo_dict_get' in ln or 'mojo_dict_subscript' in ln]
    # The bare-subscript reads moved from the sentinel `mojo_dict_get_*`
    # getters (which answer 0 for an absent key) to the raising
    # `mojo_dict_subscript_*` family. Both spellings answer the same
    # question here — WHICH VALUE TYPE the slot is read as — so the
    # contract accepts either.
    got = any('mojo_dict_get_str' in r or 'mojo_dict_subscript_str' in r
              for r in reads)
    if got != want:
        print(f"FAIL  {name}: {fn} {'does' if want else 'does not'} read its "
              f"dict slot as a string, wanted {want} (reader calls: {reads})")
        _FAIL += 1
        return reads
    print(f"PASS  {name}")
    _PASS += 1
    return reads


def test_gimple_stdout(name: str, mojo_src: str, expected_stdout: str, filename: str = ''):
    """Test that mojo code compiles to GIMPLE, executes, and prints exactly
    `expected_stdout`. Unlike test_gimple_execution's exit-code check, this
    verifies the ACTUAL printed value — needed for bugs where the compiled
    binary runs fine and exits 0 but prints a wrong/garbage value (e.g. a
    raw pointer reinterpreted as an integer instead of the real string), a
    class of bug an exit-code-only check can't detect at all."""
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        exe_path = compile_mojo_to_gimple_exe(mojo_src, filename)
        # The exit code and stderr are kept for the failure message: an empty
        # stdout with exit 0 and an empty stdout after a crash are different
        # bugs, and a bare `got ''` cannot tell them apart.
        _r = _run_bounded([exe_path], text=False, env=_SCRIBBLE_ENV)
        out = _r.stdout.decode('utf-8', errors='replace')
        if out == expected_stdout:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected stdout {expected_stdout!r}, got {out!r} "
                  f"(exit {_r.returncode}, stderr {_r.stderr[-200:]!r})")
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        # A timeout is LOAD, not a wrong answer: these are 30s/10s
        # subprocess budgets, and running this suite back-to-back with the
        # other heavyweight suites can blow them on an otherwise healthy
        # binary. Reporting it as a plain FAIL makes infra noise
        # indistinguishable from a real miscompile, which costs a full
        # debugging cycle to disprove. Counted separately, on its own
        # grep-able prefix.
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1

    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


def test_gimple_build_refusal(name: str, mojo_src: str, expected_substr: str):
    """Assert the GENERATION step refuses the program, naming `expected_substr`.

    The shape of a wrong-answer fix's counterpart, and it needs its own helper
    because every other helper here compiles first: a refusal that arrives as a
    gcc error is a different claim from one that arrives from the emitter, and
    the one this file cares about is that the EMITTER decided — a value it
    cannot represent, said so, rather than stored something.

    `compile_to_gimple` is called directly rather than through
    `compile_mojo_to_gimple_exe` because this asserts the exception, not a
    binary: there is no binary. `do_imports=False` and a fixed filename are the
    same ones `test_gimple_dict_value_accessor` uses, so the C is produced
    without the stdlib closure this assertion does not need.

    The substring is the sentence's OPERATIVE clause and not its whole framing,
    for the reason `test_formal_time.py`'s `structroute` group records: a
    reworded refusal that still names the cause must not turn the test red, and
    a refusal that stops naming the cause must.
    """
    global _PASS, _FAIL
    from gimple_codegen import compile_to_gimple
    try:
        compile_to_gimple(mojo_src, do_imports=False, filename='zl.py')
    except Exception as e:
        if expected_substr in str(e):
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: refused, but not naming {expected_substr!r}: "
                  f"{e}")
            _FAIL += 1
        return
    print(f"FAIL  {name}: built, where the refusal naming "
          f"{expected_substr!r} is the answer")
    _FAIL += 1


def test_gimple_matches_cpython(name: str, mojo_src: str, filename: str = ''):
    """Compile, run, and require the COMPILED program's stdout and exit code
    to be byte-identical to CPython's on the same source.

    Stronger than `test_gimple_stdout`, which pins an answer this file has to
    keep in sync by hand, and the right shape for the class of bug where the
    compiled path produces a PLAUSIBLE wrong value: a `lambda: False` called
    through a module global printed `0`, and no fixed expectation written
    after the bug would have said `0` was wrong — only CPython does. It also
    cannot rot: if the compiler starts diverging, this fails.

    `filename` ending in `.py` compiles the text as Python source (see
    compile_mojo_to_gimple_exe). A loop over a list of 3+ DISTINCT struct
    classes has an int64_t (dynamic word) variable, and a method call on a
    dynamic word dispatches per instance tag only in Python mode — the
    scalar-method arms of `_lower_method_call` gate the dynamic dispatch on
    a `.py` filename so a Mojo `Int`'s real scalar methods are never
    redirected — so a repro of that shape passes `filename='x.py'`, the same
    mode `tools/pydiff.py` runs it in.

    CPython is run first and a non-zero exit or empty output from it is
    reported as the test program's own problem, not a compiler failure —
    otherwise a program that raises would 'pass' by matching an empty string
    on both sides.
    """
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py',
                                         delete=False) as f:
            f.write(mojo_src)
            entry = f.name
        try:
            py = _run_bounded([sys.executable, entry], text=False)
            if py.returncode != 0 or not py.stdout:
                print(f"FAIL  {name}: CPython on the same program exited "
                      f"{py.returncode} printing {py.stdout!r} "
                      f"({py.stderr.decode('utf-8', 'replace')[:300]}) — the "
                      f"test program itself is wrong, not the compiler")
                _FAIL += 1
                return
            want_out = py.stdout
            want_rc = py.returncode
        finally:
            os.unlink(entry)
        exe_path = compile_mojo_to_gimple_exe(mojo_src, filename=filename)
        got = _run_bounded([exe_path], text=False, env=_SCRIBBLE_ENV)
        if got.stdout == want_out and got.returncode == want_rc:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: CPython {want_out!r} exit {want_rc}, "
                  f"compiled {got.stdout!r} exit {got.returncode}")
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except OSError:
                pass


def test_gimple_diagnostic(name: str, mojo_src: str, expected_stderr: str,
                           expected_stdout: str = None, expected_return: int = 0):
    """Assert the compiled program prints `expected_stderr` on stderr and,
    optionally, exactly `expected_stdout` with exit `expected_return`.

    The shape of a LOUD-BUT-CONTINUING refusal — the compiled path's
    established alternative to a signal or to a silent wrong value, the same
    one `mojo_unsupported_iter` and the `_unsupported_generator_names` weak
    stubs use (see those comments for why abort() is worse: no Mojo-level
    try/except can catch SIGABRT, so it takes down the whole process). It
    needs its own helper because `test_gimple_runtime_error` asserts a
    NON-ZERO exit, which is the opposite convention: there the program fails
    as CPython would, here it says what it cannot do and carries on with the
    behaviour the gap already produced. Asserting only the stderr substring
    would be weak, so the stdout and exit code are pinned too where the test
    has an opinion."""
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        exe_path = compile_mojo_to_gimple_exe(mojo_src)
        result = _run_bounded([exe_path], text=False)
        err = result.stderr.decode('utf-8', errors='replace')
        out = result.stdout.decode('utf-8', errors='replace')
        if (expected_stderr in err and result.returncode == expected_return
                and (expected_stdout is None or out == expected_stdout)):
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {expected_stderr!r} on stderr with "
                  f"exit {expected_return}"
                  + (f' and stdout {expected_stdout!r}' if expected_stdout is not None else '')
                  + f', got exit {result.returncode} err={err[-300:]!r} out={out[-200:]!r}')
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


_EMPTY_PROGRAM = "def main():\n    print(0)\nmain()\n"
_EMPTY_BASELINE_MB = None


def _run_with_peak_rss(exe_path: str, cpu_s: float):
    """Run one compiled binary and return (stdout bytes, its peak RSS in MB).

    TWO children: a probe interpreter runs the binary so RUSAGE_CHILDREN
    holds only this binary's peak. The binary is CPU-bounded by `cpu_s`.
    The probe's own CPU limit must sit above it: an rlimit is inherited,
    and a child's hard limit is clamped to its parent's, so an outer bound
    at the default would silently cap a longer binary's bound.
    """
    probe = (
        "import resource, sys\n"
        "import os\n"
        f"sys.path.insert(0, {HERE!r})\n"
        "from exec_budget import run_captured\n"
        f"r = run_captured([sys.argv[1]], text=False, cpu_s={cpu_s!r},\n"
        "                 env=dict(os.environ, MallocScribble='1'))\n"
        "sys.stdout.buffer.write(r.stdout)\n"
        "sys.stderr.write(str(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss))\n"
    )
    r = _run_bounded([sys.executable, "-c", probe, exe_path], text=False,
                     cpu_s=cpu_s + 60)
    out = r.stdout
    maxrss = int(r.stderr.decode().strip().splitlines()[-1])
    rss_mb = maxrss / (1024 * 1024) if sys.platform == 'darwin' else maxrss / 1024
    return out, rss_mb


def _empty_program_baseline_mb() -> float:
    """Peak RSS of a program that does nothing, measured through the same
    probe on this host, once per process.

    A compiled binary has a fixed footprint (runtime, libc, the MallocScribble
    pages it touches) that is not a leak and differs by host: on this tree it
    is ~3.3 MB, so an ABSOLUTE ceiling of 3 MB fails every row even when
    nothing leaks. The memory rows therefore bound growth ABOVE this baseline.
    """
    global _EMPTY_BASELINE_MB
    if _EMPTY_BASELINE_MB is None:
        exe_path = compile_mojo_to_gimple_exe(_EMPTY_PROGRAM)
        try:
            out, rss_mb = _run_with_peak_rss(exe_path, RUN_CPU_BUDGET_S)
        finally:
            os.unlink(exe_path)
        if out != b"0\n":
            raise RuntimeError(f"empty baseline program printed {out!r}, want b'0\\n'")
        _EMPTY_BASELINE_MB = rss_mb
    return _EMPTY_BASELINE_MB


def _bounded_memory_verdict(rss_mb: float, baseline_mb: float, limit_mb: float) -> bool:
    """True when the program's peak RSS grew by at most `limit_mb` over the
    empty-program baseline. This is the leak tripwire: a leak of L bytes per
    iteration shows up as growth of about L * iterations, independent of the
    host's fixed footprint."""
    return rss_mb - baseline_mb <= limit_mb


def test_bounded_memory_verdict_is_growth_over_baseline():
    """Pins the verdict the memory rows depend on, on the numbers measured on
    this host (2026-12-26): an empty program peaks at 3.33 MB, a leak-free
    200 000-iteration loop at 3.37 MB, and the documented leak at this slope
    (12.8 B x 200 000 = ~2.6 MB) on top of the baseline. An ABSOLUTE 3 MB
    ceiling fails the first two; growth-over-baseline passes the first two
    and fails the third."""
    baseline = 3.33
    assert _bounded_memory_verdict(3.37, baseline, 1), "clean run must pass"
    assert _bounded_memory_verdict(baseline, baseline, 1), "fixed footprint is not growth"
    assert not _bounded_memory_verdict(baseline + 2.56, baseline, 1), "a 2.6 MB leak must fail"
    print("PASS  test_bounded_memory_verdict_is_growth_over_baseline")


def test_gimple_bounded_memory(name: str, mojo_src: str, expected_stdout: str, limit_mb: float,
                               cpu_s: float = RUN_CPU_BUDGET_S):
    """The program prints exactly `expected_stdout` AND its peak RSS grows by
    at most `limit_mb` over the empty-program baseline on this host
    (`_empty_program_baseline_mb`). A leak in a loop shows up as RSS
    proportional to the iteration count while stdout stays correct, so neither
    test_gimple_stdout nor an exit-code check can see it; size the loop so
    the leak, if present, is several times `limit_mb` (see doc/MEMORY.html
    section 8 for why one size proves nothing about a slope, and why this
    limit is a tripwire rather than a measurement). Peak RSS is read from a
    fresh helper interpreter's RUSAGE_CHILDREN so it is this binary's own
    peak, not the max over every child this suite has ever spawned."""
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        baseline_mb = _empty_program_baseline_mb()
        exe_path = compile_mojo_to_gimple_exe(mojo_src)
        out_bytes, rss_mb = _run_with_peak_rss(exe_path, cpu_s)
        out = out_bytes.decode('utf-8', errors='replace')
        growth_mb = rss_mb - baseline_mb
        if out == expected_stdout and _bounded_memory_verdict(rss_mb, baseline_mb, limit_mb):
            print(f"PASS  {name}  (growth {growth_mb:.2f} MB over {baseline_mb:.2f} MB baseline "
                  f"<= {limit_mb})")
            _PASS += 1
        else:
            print(f"FAIL  {name}: stdout {out!r} (want {expected_stdout!r}), "
                  f"peak RSS {rss_mb:.2f} MB = baseline {baseline_mb:.2f} + growth "
                  f"{growth_mb:.2f} MB (limit {limit_mb} MB growth)")
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


def test_gimple_runtime_error(name: str, mojo_src: str, expected_substr: str):
    """Assert the compiled program FAILS at RUNTIME with `expected_substr` on
    stderr — the shape of a wrong-but-compiles bug's correct counterpart: a
    call CPython rejects outright (`b'a'.isprintable()`, a `ljust` fill of
    the wrong length). `test_gimple_stdout` cannot see these, because the
    program exits non-zero with the message on stderr rather than printing;
    `test_gimple_execution`'s exit-code check cannot either, because it
    would also pass for a segfault or an unrelated gcc failure."""
    global _PASS, _FAIL, _TIMEOUT
    exe_path = None
    try:
        exe_path = compile_mojo_to_gimple_exe(mojo_src)
        result = _run_bounded([exe_path], text=False)
        err = result.stderr.decode('utf-8', errors='replace')
        if result.returncode != 0 and expected_substr in err:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected a non-zero exit with {expected_substr!r} "
                  f"on stderr, got rc={result.returncode} err={err[-300:]!r}")
            _FAIL += 1
    except subprocess.TimeoutExpired as e:
        print(f"TIMEOUT {name}: {e}")
        _TIMEOUT += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


def test_gimple_no_poly_dispatch(name: str, mojo_src: str, expected_stdout: str):
    """`test_gimple_stdout`, plus: the generated C must contain no
    `_mojo_poly_*` dispatch. For a slot the constructor observation resolves
    to ONE type, a dispatch would mean the polymorphic record widened to a
    unanimous slot — the right answer is still correct, but the static call is
    the contract this pins."""
    global _PASS, _FAIL, _TIMEOUT
    from gimple_codegen import compile_to_gimple
    try:
        c_code = compile_to_gimple(mojo_src)
        if "_mojo_poly_" in c_code:
            print(f"FAIL  {name}: unanimous slot lowered to a polymorphic dispatch")
            _FAIL += 1
            return
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return
    test_gimple_stdout(name, mojo_src, expected_stdout)


def run_tests():
    """Run GIMPLE-specific tests."""

    # 1. Simple arithmetic in GIMPLE
    test_gimple_execution("gimple_arithmetic", """\
def main() -> Int:
    var a: Int = 10
    var b: Int = 32
    return a + b
""", expected_return=42)

    # 2. Nested control flow in GIMPLE
    test_gimple_execution("gimple_nested_if", """\
def main() -> Int:
    var x: Int = 5
    if x > 0:
        if x > 3:
            return 42
        else:
            return 0
    else:
        return -1
""", expected_return=42)

    # 3. Loop in GIMPLE
    test_gimple_execution("gimple_loop", """\
def main() -> Int:
    var sum: Int = 0
    var i: Int = 0
    while i < 10:
        sum = sum + i
        i = i + 1
    return sum
""", expected_return=45)

    # 4. Function calls in GIMPLE (no function call restrictions yet)
    test_gimple_execution("gimple_function_call", """\
def add(x: Int, y: Int) -> Int:
    return x + y

def main() -> Int:
    return add(20, 22)
""", expected_return=42)

    # 5. For loop in GIMPLE
    # TODO: Bug in loop variable handling - produces 208 instead of 720
    # test_gimple_execution("gimple_for_loop", """\
    # def main() -> Int:
    #     var product: Int = 1
    #     for i in range(1, 7):
    #         product = product * i
    #     return product
    # """, expected_return=720)

    # 6. Recursion in GIMPLE
    test_gimple_execution("gimple_recursion", """\
def fib(n: Int) -> Int:
    if n <= 1:
        return 1
    else:
        return fib(n - 1) + fib(n - 2)

def main() -> Int:
    return fib(9)
""", expected_return=55)

    # 7. Multiple local variables
    test_gimple_execution("gimple_locals", """\
def main() -> Int:
    var a: Int = 5
    var b: Int = 10
    var c: Int = 20
    return a + b + c
""", expected_return=35)

    # 8. Augmented assignment
    test_gimple_execution("gimple_aug_assign", """\
def main() -> Int:
    var x: Int = 10
    x += 5
    x *= 2
    x -= 8
    return x
""", expected_return=22)

    # 10. set(iterable) / list(iterable) constructors actually populate the
    # collection from the argument, instead of silently producing an empty
    # one — see CODEGEN_set_list_ctor_ignores_iterable_arg. This is
    # a genuine behavioral check (len() + a sum over the iterated elements),
    # not just "does it compile": the bug compiled clean and returned 0 for
    # everything below before the fix.
    test_gimple_execution("gimple_set_ctor_from_list", """\
def main() -> Int:
    var s: Set = set([1, 2, 3, 3])
    var total: Int = 0
    for x in s:
        total = total + x
    return len(s) * 10 + total
""", expected_return=36)  # len == 3 (deduped), elements sum to 1+2+3 == 6

    test_gimple_execution("gimple_list_ctor_from_list", """\
def main() -> Int:
    var l: List = list([1, 2, 3])
    var total: Int = 0
    for x in l:
        total = total + x
    return len(l) * 10 + total
""", expected_return=36)  # len == 3, elements sum to 1+2+3 == 6

    # 9. Matrix multiply operator (simple test with scalar multiplication)
    # TODO: Full matrix multiply example with actual 2D arrays once struct literals work
    # For now, test that the @ operator parses and compiles
    # (full implementation requires struct __matmul__ method binding)

    # 10. A bound method referenced as a plain VALUE (not called
    # immediately) — `f = self.b` — then invoked later via `f()`. Compiling
    # this used to fail outright (a C compiler error, not just a wrong
    # answer — see CODEGEN_bound_method_as_value_not_resolved), so
    # this is a real behavioral round-trip check, not just "it compiles":
    # confirms the stored value actually calls back into the right method
    # WITH the right `self`, not merely that gcc accepts the generated C
    # (the same "compiles but produces the wrong answer" class of bug the
    # set()/list() ctor fix hit).
    test_gimple_execution("gimple_bound_method_as_value", """\
class C:
    def b(self) -> Int:
        return 42
    def a(self) -> Int:
        f = self.b
        return f()

def main() -> Int:
    var c: C = C()
    return c.a()
""", expected_return=42)

    # 10a2. A local branch-joined between a lambda value and a `self.method`
    # bound-method value, then called — the call site can't tell statically
    # which kind of callable is live, so it must dynamically dispatch
    # (mojo_maybe_bound_call_N). Previously the join collapsed the slot to
    # void* and the call unconditionally used mojo_fnptr_call_0, so the
    # bound-method branch called the MojoBoundMethod struct as code (bus
    # error). See “CODEGEN (A3 stack-switch): 4 further generator-body semantic gaps found”
    # #3. Reproduces in a plain (non-generator) method — this is the
    # codegen-wide check; the generator twin is in
    # test_gimple_generator_runner.py.
    test_gimple_stdout("gimple_branch_joined_lambda_and_bound_method_value", """\
class Ticker:
    def __init__(self, start: Int):
        self.value = start
    def tell(self):
        return self.value
    def run(self, use_lambda: Int):
        if use_lambda:
            getpos = lambda: 42
        else:
            getpos = self.tell
        print(getpos())

fn main():
    tk = Ticker(7)
    tk.run(1)
    tk.run(0)
""", "42\n7\n")

    # A CALLABLE-VALUED PARAMETER, keyword-only and positional-with-default
    # alike. Both used to be padded with `calls_shared._default_expr_to_pair`'s
    # `('int', '0')` fallback -- i.e. a NULL function pointer -- because that
    # helper had no case for a default that IS a function, so the body called
    # address 0 and the process died with SIGSEGV (exit 139, nothing on
    # stdout). The generator instance of the same shape is
    # `Tools/c-analyzer/c_common/fsutil.py`'s `walk_tree(root, *,
    # walk=_walk_tree)`, tracked in
    # the (since-fixed) c_common/fsutil.py compile failure; this is the
    # ordinary-path twin, which that doc did not mention. Expected text is
    # CPython's for the same source.
    test_gimple_stdout("gimple_callable_valued_parameter_default", """\
def twice(x):
    return x + x

def kw_only(x, *, f=twice):
    return f(x)

def positional(x, f=twice):
    return f(x)

def main():
    print(kw_only(3))
    print(kw_only(4, f=twice))
    print(positional(5))
    print(positional(6, twice))

main()
""", "6\n8\n10\n12\n")

    # The same value read out of a parameter and handed on, which is the
    # other half of the fix (`_lower_IdentExpr`'s function-value arm): a
    # function passed as an ARGUMENT must arrive as its real address, not
    # as the `(int64_t)0` placeholder the unknown-identifier fallback
    # emitted.
    test_gimple_stdout("gimple_function_passed_as_argument", """\
def twice(x):
    return x + x

def via_param(x, f):
    return f(x)

def main():
    print(via_param(7, twice))

main()
""", "14\n")

    # A CAPTURING lambda: `n` lives in the enclosing function, but a lifted
    # lambda is a top-level C function that does not contain it, so the read
    # stubbed to 0 — silently, exit 0. When the lambda's local is called
    # directly in the same function and never escapes, the body is inlined at
    # the call site instead, where the name resolves. Covers an int capture, a
    # capture used through a builtin, and a second lambda in the same
    # function. See the (since-fixed) compiled-generator lambda-expression bug.
    test_gimple_stdout("gimple_capturing_lambda_inlined_at_call", """\
fn outer():
    var n = 7
    var f = lambda: n
    print(f())
    var xs = [1, 2, 3]
    var g = lambda: len(xs)
    print(g())
    var h = lambda x: n + x
    print(h(1))

fn main():
    outer()
""", "7\n3\n8\n")

    # The inline reduction must NOT fire when the lambda's local escapes —
    # there is no call site to inline into, so the lambda stays lifted. The
    # lifted capturing lambda used to LOSE the capture (its body is a
    # top-level C function that does not contain `n`, and the read stubbed
    # to 0), printing 1 instead of 8. That expectation was pinned
    # deliberately so the env-struct work would flip this test instead of
    # changing it silently — and it has now landed: `_lower_LambdaExpr`
    # gives a capturing lambda a heap env (a `MojoBoundMethod`, env as its
    # first parameter), so it is correct whether or not it escapes. Expected
    # output is now CPython's answer. See
    # the (since-fixed) compiled-generator lambda-expression bug.
    test_gimple_stdout("gimple_escaping_capturing_lambda_still_lifted", """\
fn apply(f, v):
    return f(v)

fn main():
    var n = 7
    var e = lambda x: n + x
    print(apply(e, 1))
""", "8\n")

    # A VARIADIC lambda. The lifted definition was always correct — its
    # parameters are the PACKED forms (`MojoList *` for `*args`, `MojoDict *`
    # for `**kwargs`) — but the lambda's VALUE was a bare function pointer,
    # and `mojo_fnptr_call_N` is arity-based: it casts the callee to
    # `int64_t(*)(int64_t, ...)` and passes the arguments written at the call
    # positionally. So `e(4, 5)` handed the callee `a = 4` where a
    # `MojoList *` was wanted, and the body dereferenced address 4 — every one
    # of these SIGSEGV'd before the fix, whatever the lambda captured.
    # `_lower_LambdaExpr` now materializes a `MojoVarargFn` (callee, env,
    # leading-parameter count, and which of the three shapes it has), and the
    # runtime dispatch helpers pack. See
    # the (since-fixed) compiled-generator lambda-expression bug.
    test_gimple_stdout("gimple_variadic_lambda_positional_args_packed", """\
def add(a, b):
    return a + b

def main():
    e = lambda *a: add(a[0], a[1])
    print(e(4, 5))
""", "9\n")

    # `print(...)` inside a LAMBDA body emitted no separator and no newline:
    # `print` is a statement-level builtin whose separators live only in
    # `gen._gen_print`, and a lambda's body is an EXPRESSION, so the lifted
    # function wrapped it in `ReturnStmt` and the generic call path claimed it
    # instead — `mojo_print(<one value>)`, full stop. Three prints came out as
    # `ABC` on one line for CPython's `A\nB\nC\n`, exit 0. Compared against
    # CPython rather than a literal, because the separator and the line ending
    # are the whole subject.
    test_gimple_matches_cpython("gimple_print_in_lambda_body_terminates", """\
def main():
    a = lambda: print("A")
    a()
    b = lambda x: print("B")
    b(1)
    c = lambda x: print(x, "|", x)
    c("C")
    h = lambda s: print(s + "!")
    h("hello")
main()
""")

    # An untyped LAMBDA parameter is physically `int64_t` whatever it is
    # handed (`mojo_fnptr_call_N` widens every argument), so a string arrives
    # with its pointer bits and nothing recorded -- and `print(x)` in the body
    # fell through to the generic `%ld` arm and printed the ADDRESS. `_lower_
    # LambdaExpr` now asks the runtime's own discriminator, gated on a call
    # site of this very lambda that was seen passing a `char *`, which is
    # positive evidence and not "no evidence" (a bare integer is
    # pointer-shaped in `[2^31, 2^47)`, so an ungated discriminator would
    # trade one wrong answer for another). The `a(42)` line is the gate: an
    # ordinary integer must still print as an integer.
    test_gimple_matches_cpython("gimple_lambda_param_str_and_int_both", """\
def main():
    a = lambda x: print(x)
    a(42)
    a("s")
main()
""")

    # The same shape through a nested `def`, which the cross-call evidence
    # collector could not see at all: `all_functions` is the module's
    # top-level statement list, so a `def` inside a function body has no entry
    # in the callee table the call sites are matched against. The evidence
    # was collected and dropped. Both the direct spelling and the FORWARDED
    # one (`inner(n)` with `n` the enclosing's own untyped parameter), because
    # the second needs the interprocedural fixed point and the first does not
    # — a fix that only handled the first would look complete.
    test_gimple_matches_cpython("gimple_nested_def_param_str_and_int", """\
def outer(n):
    def inner(s):
        print(s)
    inner(n)
    inner(7)
    return 0

def main():
    outer("A")
    outer(3)
main()
""")

    # A CAPTURING lambda inside a NESTED `def`: the env struct's field types
    # and the stores that fill them disagreed. The int case was the loud one
    # -- an `int s;` field filled with `_t4 = (int64_t)s; _env->s = _t4;`,
    # which `-fgimple` rejects ("non-trivial conversion in 'var_decl'"), so
    # the whole program FAILED TO BUILD rather than merely printing wrong.
    #
    # The lambda is RETURNED, which is what forces the env: a lambda that
    # never escapes is beta-reduced into its call site instead
    # (`gimple_capturing_lambda_inlined_at_call`, above).
    test_gimple_matches_cpython("gimple_capturing_lambda_in_nested_def_env", """\
def outer():
    s = 9
    return (lambda: s)

def use(fn):
    return fn()

def main():
    print(use(outer()))
main()
""")

    # The OTHER two capture kinds, pinned for BUILDABILITY rather than for
    # their printed value. Every env-fill arm used to hard-code the scalar
    # coercion as `(int64_t)`, so `char *` and `MojoList *` fields stored a
    # raw word against a pointer field -- a second non-trivial conversion, and
    # one that cost this program its build entirely. The VALUES they still
    # print wrong (a pointer decimal) are a SEPARATE gap and they are not
    # env-field questions: the callable comes back out of a function into an
    # unannotated `int64_t` parameter, which loses its return type at the
    # `mojo_fnptr_call_N` boundary. That is
    # bug:CODEGEN_callable_return_type_lost_at_more_hops — the same hop
    # `use(<callable>)` is at the bottom of
    # `gimple_nested_def_capturing_lambda_call_is_typed` below, which pins the
    # hop one level in (the factory's own `outer()()`) and passes.
    # `test_gimple_execution` is the honest assertion for that: it fails on a
    # gcc error, which is what this case is about.
    # A CLOSURE VALUE stored at MODULE SCOPE. `_gen_stmt_AssignStmt` routes a
    # module-scope assignment to this module's `_root_globals` struct, whose
    # fields are minted by the Phase-1.7 global passes — and the inference for
    # a name bound to a call's result (`outer(3)` -> a `MojoBoundMethod *`)
    # was not one of them, so the file did not compile at all: `_root_globals`
    # had no field `f`, and the diagnostic pointed at an `#include <stdio.h>`
    # line three statements above the store that failed. Two shapes are pinned
    # because the question that decided it was "is the gap specific to
    # `MojoBoundMethod *`, or is it every global whose type comes from a call?"
    # and the answer has to be visible from the test, not from a comment: a
    # closure value, a dict literal, and a struct-returning call all route
    # through the same struct with three different inferred types.
    #
    # `print(f)` is NOT part of this case: a `MojoBoundMethod *` read as a
    # value has no `__repr__` lowering yet and prints its address decimal,
    # which is a different defect with its own doc
    # (now fixed; doc deleted).
    test_gimple_matches_cpython("gimple_module_scope_closure_value_is_declared", """\
class Tok:
    def __init__(self, k):
        self.k = k
    def show(self):
        return 'Tok:' + self.k

def outer(a):
    def inner(x):
        return x + a
    return inner

def mk():
    return Tok('z')

f = outer(3)
print(f(10))
D = {'k': 1}
print(D['k'])
t = mk()
print(t.show())
main_unused = 1
""")

    test_gimple_execution("gimple_capturing_lambda_nested_def_ptr_kinds_build", """\
def outer_str():
    t = 'x'
    return (lambda: t)

def outer_list():
    u = [1, 2]
    return (lambda: u)

def use(fn):
    return fn()

def main():
    print(use(outer_str()))
    print(use(outer_list()))
    return 0
main()
""", expected_return=0)

    # A comprehension's `for` target is a fresh binding in the comprehension's
    # OWN scope, so it must not take over an existing binding of that source
    # name -- for the rest of the enclosing function, either. Two shapes, and
    # they were two different defects, which is why both are here:
    #
    #  * against a MODULE CONSTANT. `_declare_var` writes `var_types[name]`,
    #    and `_lower_IdentExpr`'s module-global branch is gated on
    #    `(name in _func_declared_globals or name not in var_types)` — so the
    #    target's declaration was all it took to route every later read of `G`
    #    away from `root__mojo_global_get_G()` and onto the comprehension's
    #    last element: 3, where CPython answers 6. The one decision both sides
    #    now ask is `module_shared.bare_global_read_plan`.
    #  * against an enclosing LOCAL, through an arm that DID take the shadow
    #    (`force=True`) but never undid it. The list/set/cursor arms already
    #    restored; the range arm did not, so `return x` read the loop's last
    #    value: 3, where CPython answers 5.
    #
    # Every iterable shape is a separate `_compr_*_loop` arm with its own bind
    # site, so one program per family: list (also the module-constant case),
    # range, set, dict-key, enumerate, char* string, two nested clauses.
    # `_mojo_repr_pair` is for a PAIR, and the walker used to decide "is a pair"
    # from the element's LENGTH alone — which an ordinary two-element list also
    # is. `mojo_mark_as_tuple` is called at every real pair site
    # (`mojo_dict_items`, `mojo_zip`, `mojo_list_repeat`, `mojo_list_concat`)
    # and `mojo_is_tuple` reads it back, so the marker is the predicate and the
    # length is only a cheap guard in front of it. Measured before the fix:
    # `x = [1, 2]; print([x])` printed `[(1, 2)]` where CPython prints
    # `[[1, 2]]`.
    #
    # Every REAL pair is in this program, which is what makes tightening the
    # predicate safe to land: a tuple display, a tuple inside a list beside a
    # plain list, an `enumerate` pair, and a `dict.items()` pair. `zip` is NOT
    # here — `list(zip([1, 2], [3, 4]))` prints decimals for a DIFFERENT reason
    # (a `mojo_zip` result read as plain ints, the element-type half) and is
    # filed as `CODEGEN_materialized_container_has_no_element_type (fixed)`.
    # The dict key here is a STRING on purpose: an INTEGER key is quoted by
    # this repr (where CPython does not quote it) because a `keykind == 2`
    # slot has to remember whether the source wrote `1` or `"1"` and does
    # not — that is the absent arm `_mojo_repr_dict`'s own comment declines,
    # and asking for it here would put a second, unrelated red in this case.
    test_gimple_matches_cpython("gimple_two_element_list_is_not_a_pair", """\
x = [1, 2]
print([x])
print([(1, 2)])
print([sorted([1, 2])])
print([(1, 2), [3, 4]])
print([(1, 2), [3, 4], (5, 6)])
print(list(enumerate([7, 8])))
print(sorted({'k': 'a'}.items()))
print([[1, 2], [3, 4]])
""")

    test_gimple_matches_cpython("gimple_comprehension_target_binds_its_own_scope", """\
G = 5
S = 'zz'
D = {'k': 2}

def a(rows):
    x = 100
    o1 = [x for x in rows]
    return x + len(o1)

def b(rows):
    o2 = [G for G in rows]
    return G + len(o2)

def c():
    S = 'local'
    o3 = {S for S in ['p', 'q']}
    return S + str(len(o3))

def d():
    o4 = [D for D in [7, 8, 9]]
    return D['k'] + len(o4)

def e(words):
    i = 'pre'
    w = 'W'
    o5 = [q for q, w in enumerate(words)]
    return i + w + str(len(o5))

def f(names):
    n = 'N'
    o6 = [n for n in names]
    return n + '/' + str(len(o6))

def g(s):
    c = 'C'
    o7 = [c for c in s]
    return c + '/' + str(len(o7))

def h(n):
    x = 5
    o8 = [x for x in range(n)]
    return x

def i(rows):
    o9 = [G for G in rows for G in G]
    return str(G) + str(len(o9))

def main():
    print(a([1, 2, 3]))
    print(b([1, 2]))
    print(c())
    print(d())
    print(e(['x', 'y']))
    print(f(['p', 'q']))
    print(g('abc'))
    print(h(3))
    print(i([[1, 2], [3]]))
    return 0
main()
""")

    # The same three capture kinds with the factory DEFINED INSIDE a function,
    # which is where the env was already right and the callable's RETURN TYPE
    # was not: `_return_callable_ret_types` is recorded by the return site
    # under `gen.current_func_name`, and for a nested `def` that is the LIFTED
    # symbol (`main_outer_str`), while the call site spells the bare
    # `outer_str`. The lookup found nothing, so the call went through the
    # homogenized `mojo_fnptr_call_0` and `sprintf("%ld", ...)` rendered a
    # `char *` as its own decimal address. The `double` row then needed the
    # runtime half as well — `mojo_fnptr_call_dN`'s bound-method arm called
    # through the `int64_t` signature and so read the garbage register a
    # double return leaves behind — which is why this is a `matches_cpython`
    # over all three kinds and not an int-only case.
    #
    # `use(<callable>)` is deliberately NOT here: routing the callable through
    # an unannotated parameter loses the return type one hop further out,
    # which is bug:CODEGEN_callable_return_type_lost_at_more_hops and is
    # what `gimple_capturing_lambda_nested_def_ptr_kinds_build` above still
    # pins for buildability only.
    test_gimple_matches_cpython("gimple_nested_def_capturing_lambda_call_is_typed", """\
def main():
    def outer_int():
        s = 9
        return (lambda: s)

    def outer_str():
        t = 'x'
        return (lambda: t)

    def outer_dbl():
        u = 9.5
        return (lambda: u)

    def outer_nocapture():
        return (lambda: 3)

    print(outer_int()())
    print(outer_str()())
    print(outer_dbl()())
    print(outer_nocapture()())
main()
""")

    # The bound-method twin of the float-function-value fix, WHOLE PROGRAM
    # (class and forwarding `apply` in one file — the per-file spelling is
    # test_codegen_float_function_value.py). `m`'s return is a raw `double`
    # (`/`), its parameter stays a word, and the forwarded call
    # `apply(b.m, 3.0)` must reach it through the receiver-form word wrapper
    # (`_word_entry`), as must the local spelling `f = b.m; f(3.0)`. The
    # annotated-float method has a raw `double` parameter instead: its
    # argument side is the other shape. (The bound-method double-forwarding
    # bug; the per-file spelling is test_codegen_float_function_value.py.)
    test_gimple_matches_cpython("gimple_bound_method_double_forwarded_whole_program", """\
class B:
    def m(self, x):
        return x / 2
def apply(f, x):
    return f(x)
def main():
    b = B()
    print(apply(b.m, 3.0))
    f = b.m
    print(f(3.0))
main()
""")
    test_gimple_matches_cpython("gimple_bound_method_double_param_forwarded_whole_program", """\
class B:
    def m(self, x: float):
        return x * 2.0
def apply(f, x):
    return f(x)
def main():
    b = B()
    print(apply(b.m, 3.0))
main()
""")

    # A lambda inside a nested `def` that reads a local of the enclosing
    # function's OWN enclosing scope. The `def` never names `n` itself, only
    # its lambda does, and a lambda is a closure boundary to the capture
    # analysis, so `inner` used to skip the capture and the lifted lambda read
    # `n` as 0: exit 0, stdout 4, CPython 6. Also the value the lambda reads
    # must survive the `def`'s own env: `m` is captured one hop further in.
    test_gimple_matches_cpython("gimple_lambda_in_nested_def_reads_outer_outer_local", """\
def outer(x):
    n = 2
    def inner(y):
        g = lambda z: z + n
        return g(y)
    return inner(x)

def outer2(x):
    n = 2
    m = 10
    def inner2(y):
        g = lambda z: z + n + m
        return g(y)
    return inner2(x)

def main():
    print(outer(4))
    print(outer2(4))
main()
""")

    # Two arguments through a slot that may hold a string: the discriminator
    # arm used to print its own answer immediately and `continue` WITHOUT
    # appending to the resolved-argument list, so the pair came out SWAPPED
    # and the `' '` separator landed on the wrong one (`two1` for `1 two`).
    test_gimple_matches_cpython("gimple_print_two_args_one_may_hold_str", """\
def main():
    b = lambda x, y: print(x, y)
    b(1, "two")
    b("one", 2)
main()
""")

    # A variadic lambda's `*args` really is a sequence: len(), iteration and
    # indexing all read the packed list, and the ZERO-argument call packs an
    # empty one rather than passing a stray scalar.
    # `*a` is a real sequence, so indexing it works AND reading past its end
    # is CPython's IndexError rather than a silent default. This case was
    # pinned to "0\n31\n" from b3de1658b ("each pinned to CPython's answer")
    # until 2026-11-18; that expectation is NOT CPython's -- CPython raises
    # `tuple index out of range` for `e()`, and the compiled raise
    # (`mojo_list_get_int_checked`) is the correct behaviour. Pinned as a
    # runtime error, with the in-bounds index asserted separately.
    test_gimple_runtime_error("gimple_variadic_lambda_args_is_a_sequence", """\
def main():
    e = lambda *a: len(a) * 10 + a[0]
    print(e())
    print(e(1, 2, 3))
""", "IndexError")

    test_gimple_stdout("gimple_variadic_lambda_args_sequence_index", """\
def main():
    e = lambda *a: len(a) * 10 + a[0]
    print(e(1, 2, 3))
""", "31\n")

    # CAPTURING + variadic: the closure env leads the packed parameters, and
    # the capture is read through it. This is the corpus shape
    # `Lib/importlib/util.py`'s LazyLoader factory has
    # (`lambda *args, **kwargs: cls(loader(*args, **kwargs))`).
    test_gimple_stdout("gimple_variadic_lambda_captures_env", """\
def add(a, b):
    return a + b

def main():
    n = 7
    e = lambda *args, **kwargs: add(n, args[0])
    print(e(1))
    m = 2
    f = lambda *args, **kwargs: m * 100 + len(args) + len(kwargs)
    print(f(1, 2, z=3))
""", "8\n203\n")

    # A lambda's DECLARED defaults, on both paths they used to get wrong, plus
    # every shape that was already right — because a fix for "the default
    # overrides an argument the call site passed" and one for "the argument the
    # call site omitted is never supplied" are two edits to the same mechanism
    # and either alone leaves the other silent.
    #
    # Both were exit 0 with a plausible integer:
    #   lambda x=n, *a: x + a[0]   e(0, 5)   CPython 5   compiled 8   (n + n)
    #   lambda x, y=n, z=10: ...    e(4)      CPython 17  compiled 135
    #
    # The root cause was one thing: `_lower_LambdaExpr` captures a declared
    # default into the lifted function's ENV under the parameter's OWN name,
    # and `_gen_lifted_closure` resolves a captured name to `_env-><name>` —
    # so the default and an argument at the call site name the same C slot and
    # the env read wins. Fixed at both ends: a parameter a call site SUPPLIES
    # is never captured (`lambdareduce.params_supplied_at_calls`, which leaves
    # the `lambda e, self=self:` idiom alone because that parameter is never
    # supplied — that is what the idiom means), and an omitted argument is
    # padded from the lambda's own declaration
    # (`emit_calls._pad_lambda_defaults`).
    #
    # Against CPython rather than a fixed expectation, because `8` and `135`
    # are values a hand-written expectation could have been written to match
    # after the fact.
    test_gimple_matches_cpython("gimple_lambda_declared_defaults_reach_the_call", """\
def add(a, b):
    return a + b

def add3(a, b, c):
    return a + b + c

def addall(a):
    return a[0] + a[1] + a[2]

def r_dup_first(n):
    e = lambda x=n, *a: add(x, a[0])
    return e(0, 5)

def r_dup(n):
    e = lambda x, y=n, z=10: add3(x, y, z)
    return e(4)

def r_dup_all(n):
    e = lambda x=n, y=2, z=3: add3(x, y, z)
    return e()

def r_tkinter(n):
    e = lambda ev, self=n: add(self, 1)
    return e(0)

def r_varargs(n):
    e = lambda *args, **kwargs: add(n, args[0])
    return e(7)

def r_one_lead(n):
    e = lambda f, *a: add(f, a[0])
    return e(4, 5)

def r_kwonly(n):
    e = lambda **k: add(k["a"], 1)
    return e(a=6)

def r_var_then_kw(n):
    e = lambda *a, k=n: add(a[0], k)
    return e(4)

def r_bare_kwonly(n):
    e = lambda *, x=n: x + 1
    return e()

def r_one_default(n):
    e = lambda x=n: x + 1
    return e()

def r_second_default(n):
    e = lambda x, y=n: add(x, y)
    return e(4)

def r_kw_and_default(n):
    e = lambda x, *, k=n: add(x, k)
    return e(4)

def r_var(n):
    e = lambda *a: add(a[0], a[1])
    return e(4, 5)

def main():
    print(r_dup_first(3))
    print(r_dup(3))
    print(r_dup_all(3))
    print(r_tkinter(3))
    print(r_varargs(3))
    print(r_one_lead(3))
    print(r_kwonly(0))
    print(r_var_then_kw(3))
    print(r_bare_kwonly(3))
    print(r_one_default(3))
    print(r_second_default(3))
    print(r_kw_and_default(3))
    print(r_var(3))
main()
""")

    # Keyword arguments at the call site reach a `**kwargs` callee, packed
    # into the MojoDict the lifted body reads. A call with none must still
    # hand the callee a real (empty) dict, never NULL: `len(k)` and `k['x']`
    # are ordinary spellings and NULL segfaults on the second.
    test_gimple_stdout("gimple_variadic_lambda_kwargs_reach_the_callee", """\
def main():
    e = lambda *a, **k: len(a) * 100 + len(k)
    print(e(1, 2))
    print(e(1, 2, z=9))
    only = lambda **k: len(k)
    print(only(a=1, b=2, c=3))
    print(only())
""", "200\n201\n3\n0\n")

    # ORDINARY leading parameters ahead of the `*args` stay POSITIONAL — the
    # callee declares them before its `*args`, so they must not be packed —
    # and everything after them is what `*args` collects. This shape did not
    # compile at all before the fix: the forward declaration built for the
    # lambda silently dropped its `*`-prefixed parameters, so GCC rejected
    # `int64_t f(int64_t)` against a definition of `int64_t f(int64_t,
    # MojoList *)` as conflicting types.
    test_gimple_stdout("gimple_variadic_lambda_fixed_prefix_stays_positional", """\
def main():
    two = lambda f, g, *a: f * g + len(a)
    print(two(3, 4, 1, 2))
    four = lambda a, b, c, d, *rest: a + b + c + d + len(rest)
    print(four(1, 2, 3, 4, 5, 6))
""", "14\n12\n")

    # Because the packing happens at the RUNTIME dispatch point rather than
    # at each call site, every way of holding the value works at once: passed
    # as an argument, returned, stored in a dict, stored in a struct field,
    # rebound across branches, and used as a `sorted(key=)` / `map` / `filter`
    # callable. The `Lib/doctest.py` shape this bug doc names is the struct
    # field one (`_colorize.can_colorize = lambda *args, **kwargs: False`).
    test_gimple_stdout("gimple_variadic_lambda_works_through_every_holder", """\
def apply(f, v):
    return f(v, v)

def mk():
    return lambda *a: a[0] * 2

class Box:
    def __init__(self):
        self.fn = None

def main():
    print(apply(lambda *a: a[0] + a[1], 3))
    print(mk()(21))
    d = {}
    d['k'] = lambda *a: a[0] + a[1]
    from_dict = d['k']
    print(from_dict(2, 3))
    b = Box()
    b.fn = lambda *a: a[0] + 1
    print(b.fn(41))
    if 1:
        r = lambda *a: a[0]
    else:
        r = lambda *a: a[1]
    print(r(7, 8))
    print(sorted([1, 2, 3], key=lambda *a: -a[0]))
    print(list(map(lambda *a: a[0] * 10, [1, 2])))
""", "6\n42\n5\n42\n7\n[3, 2, 1]\n[10, 20]\n")

    # More than four arguments. `mojo_fnptr_call_N` used to stop at four and
    # silently drop the rest — for a `*args` callee that means losing
    # elements, so the helpers now go to eight. (The truncation was a silent
    # wrong value for every five-or-more-argument indirect call, not only
    # this one.)
    test_gimple_stdout("gimple_fnptr_call_carries_more_than_four_args", """\
def main():
    f = lambda *a: len(a)
    print(f(1, 2, 3, 4, 5, 6, 7))
""", "7\n")

    # `lambda *a, **k: <expr>` forwarding its own arguments on, which is what
    # every one of the three real corpus occurrences does.
    test_gimple_stdout("gimple_variadic_lambda_forwards_its_arguments", """\
def add3(a, b, c):
    return a + b + c

def walk(*a, **k):
    return len(a) * 10 + len(k)

def main():
    unpack = lambda *a: add3(*a)
    print(unpack(1, 2, 3))
    both = lambda *a, **k: walk(*a, **k)
    print(both(1, 2, 3))
    print(both(1, z=5))
""", "6\n30\n11\n")

    # The SAME defect for a NAMED function taken as a value, which is the
    # same packing with no lambda involved: `def m(*a)` really does take a
    # `MojoList *`, so `r = m; r(1, 2, 3)` handed the callee the integer 1
    # where a list pointer was wanted and it dereferenced address 1 — a
    # SIGSEGV. A DIRECT call by name is untouched and still goes through
    # `_lower_named_call`'s own packing; only the value form changes, and it
    # changes to the same `MojoVarargFn` a variadic lambda gets.
    test_gimple_stdout("gimple_variadic_named_function_through_a_value", """\
def m(*a):
    return len(a)

def both(*a, **k):
    return len(a) * 100 + len(k)

def main():
    r = m
    print(r(1, 2, 3))
    s = both
    print(s(1, 2, z=3))
    print(s(1, 2))
    print(m(1, 2, 3))
    print(both(1, 2, z=3))
""", "3\n201\n200\n3\n201\n")

    # The same packing for a nested DEF (a lifted closure), not just a
    # top-level function or lambda value. `_gen_lifted_closure` registers the
    # `*args` slot of a `**kwargs`-bearing closure as a CONCRETE `MojoList *`
    # (the `**kwargs` `MojoDict *` follows it, so the trailing `'...'`
    # packing sentinel cannot sit there), and only
    # `_pack_closure_star_slots` at the closure call site packs the loose
    # elements and the keyword arguments into those two pointers. Before it,
    # a call to a nested `def f(*a, **kw)` emitted the flat arguments against
    # a `(MojoList *, MojoDict *)` prototype — "too few arguments" — and a
    # nested `def f(**kw)` silently dropped every keyword argument.
    test_gimple_stdout("gimple_nested_def_star_kwargs_packed_at_call", """\
def outer(k):
    def f(*a, **kw):
        print(a[0] + k)
        print(kw['x'])
    f(1, 2, x=3)


def main():
    outer(10)

main()
""", "11\n3\n")
    test_gimple_stdout("gimple_nested_def_kwargs_only_packed_at_call", """\
def outer():
    def f(**kw):
        print(kw['x'])
        print(kw['y'])
    f(x=5, y=7)


def main():
    outer()

main()
""", "5\n7\n")
    # The padding-and-packing interaction: a defaulted fixed parameter is
    # filled from its default while the call's keyword arguments pack into
    # the `**kwargs` slot. The keyword expression is lowered exactly once
    # (`_bind_closure_kwargs` stashes its lowered kwarg dict on the node
    # instead of letting the packing re-lower it).
    test_gimple_stdout("gimple_nested_def_default_then_kwargs_packed", """\
def outer():
    def f(a=1, **kw):
        print(a)
        print(kw['x'])
    f(x=3)


def main():
    outer()

main()
""", "1\n3\n")
    # Pinning test for *args/**kwargs packing at call sites (PLAN_contextlib_step1)
    test_gimple_stdout("gimple_call_star_args_and_kwargs_packing", """\
def f(*args, **kwargs) -> Int:
    print(args[0])
    print(args[1])
    print(kwargs["x"])
    return args[0] + args[1] + kwargs["x"]


def main():
    print(f(1, 2, x=10))


main()
""", "1\n2\n10\n13\n")

    # A `*seq` element of a list or tuple DISPLAY extends the container
    # instead of occupying one slot, and it is the one place where a runtime
    # slot COUNT meets a compile-time kinds string. Three separate mechanisms
    # had to agree and none of them did, so `[0, *a, 9]` and `(0, *a)` both
    # SIGSEGVed (exit -11, no output) on shapes ordinary Python writes:
    #
    #   * the per-slot KIND string counted the spread as one slot carrying the
    #     OPERAND's kind — `'l'`, the nested-list slot — so `[0, *a, 9]`
    #     recorded `"ili"` for a FOUR-slot list and slot 1 (the integer 1
    #     inside `a`) was rendered through the nested-list arm as
    #     `(MojoList *)1`, which reads a list header out of address 1;
    #   * the element-type join did the same, so the literal looked
    #     heterogeneous, no uniform repr reader was picked, and the generic
    #     walker's "a zero slot is a boxed None" heuristic printed
    #     `[None, 1, 2, 9]`;
    #   * the operand of a `char *` spread was lowered through the
    #     `UnaryOp` wrapper, which `_lower_UnaryOp` reads as a POINTER
    #     DEREFERENCE (`_t2 = *a;` — the operand's first character), so
    #     `(0, *"ab")` extended the tuple with `(MojoList *)'a'`.
    #
    # Asserted against CPython on BOTH pipeline modes, and the list case
    # carries a string spread because that is the only shape whose element
    # type is provable: iterating a `str` yields one-character strings.
    test_gimple_matches_cpython("gimple_star_spread_in_a_list_display_extends", """\
def mid(a: list) -> list:
    return [0, *a, 9]

def only(a: list) -> list:
    return [*a]

def literal(a: list) -> list:
    return [0, *[1, 2], 9]

def from_string(s: str) -> list:
    return [*s]

def main():
    print(mid([1, 2]))
    print(only(['x', 'y']))
    print(literal([5]))
    print(from_string('ab'))
main()
""")

    test_gimple_matches_cpython("gimple_star_spread_in_a_tuple_display_extends", """\
def mid(a: list) -> tuple:
    return (0, *a)

def only(a: list) -> tuple:
    return (*a,)

def main():
    print(mid([1, 2]))
    print(only(['x', 'y']))
main()
""")

    # The third shape the same bug doc named: a `*args` CALL argument. There
    # is no spread in the SOURCE here, so the loose arguments are packed once
    # by `_emit_call`'s `'...'` sentinel arm, and the bug doc's evidence that
    # they were "packed once as a tuple and then collected again" no longer
    # holds on this tree — `a` really does hold `[1, 2]`. Asserted through
    # `len(a)` and `sorted(a)` rather than through the printed tuple, because
    # the tuple bracket itself comes from `_mojo_repr_pair`'s "any registered
    # two-element list is a runtime-built pair" heuristic, which is a separate
    # bug with its own cause (see bugs/CODEGEN_a_registered_two_element_list_
    # is_not_always_a_pair.md) and must not be what pins the vararg packing.
    # `fwd` forwards its own `*a`/`**k`, which is the other direction of the
    # same contract, and `g()` with nothing is the empty-pack case.
    test_gimple_matches_cpython("gimple_call_star_args_collects_loose_arguments_once", """\
def g(*a, **k):
    return len(a), sorted(a), len(k)

def fwd(*a, **k):
    return g(*a, **k)

def main():
    print(g(1, 2, x=3))
    print(fwd(4, 5, y=6))
    print(g())
main()
""")

    # The bugs/CODEGEN_varargs_count_wrong_and_star_elements_unboxed doc's
    # repro, pinned whole: the call-site arg-padding loop used to treat the
    # `'...'` packing sentinel as a fillable param and append `('int', '0')`
    # to the packed `MojoList *`, so `show("a")` against
    # `def show(first, *rest)` handed the callee a one-element `[0]` where
    # CPython hands `()`, and every packed element went in through the int64
    # coercion with no per-slot kinds row, so `char *` elements printed their
    # pointer bits (`[4301523784, 4301523792]` for `['b', 'c']`). All six
    # lines: the two phantom-count cases (`total()`, `show("a")`), the
    # string-element reprs, and the `total(*args)` spread path.
    test_gimple_matches_cpython("gimple_call_varargs_count_and_str_elements", """\
def total(*nums):
    s = 0
    for n in nums:
        s += n
    return s

def show(first, *rest):
    print(first, len(rest), list(rest))

def main():
    print(total())
    print(total(5))
    print(total(1, 2, 3))
    show("a")
    show("a", "b", "c")
    args = [1, 2, 3]
    print(total(*args))
main()
""")

    # The SAME question -- "the function `f` as a bare C value" -- has two
    # spellings in this codegen: a direct binding (`f = g`) and a callable-
    # valued parameter DEFAULT (`def apply(*, g=v): ...`). They were two
    # separate implementations, and this shape is the one input on which they
    # disagreed: the default path had no variadic handling, so a `*args`
    # callee reached `mojo_fnptr_call_N` as a bare `_funcptr_`, was called
    # with loose scalars, and dereferenced the integer 1. Measured on the
    # merged tree before the consolidation: this program exited -11 with no
    # output and no diagnostic, where the direct-binding spelling one screen
    # up printed its answer correctly and CPython printed 16.
    test_gimple_stdout("gimple_variadic_callable_valued_default", """\
def g(*a):
    return sum(a)

def apply_it(x, *, f=g):
    return f(1, 2, 3) + x

print(apply_it(10))
""", "16\n")

    # Same root cause, `**kwargs` half, and with the default actually
    # consulted rather than shadowed by an argument.
    test_gimple_stdout("gimple_variadic_kwargs_callable_valued_default", """\
def g(**k):
    return len(k)

def apply_it(x, *, f=g):
    return f(a=1, b=2) + x

print(apply_it(10))
""", "12\n")

    # 10a3. Heterogeneous stack drained with .pop(), each popped value
    # discriminated with `isinstance(top, tuple)`. `isinstance(x, tuple)`
    # had no real lowering (fell through to an always-false runtime stub),
    # so the tuple branch was dead. See
    # “CODEGEN (A3 stack-switch): 4 further generator-body semantic gaps found” #4.
    test_gimple_stdout("gimple_isinstance_tuple_on_heterogeneous_pop", """\
fn walk():
    stack = [(1, 2)]
    stack.append("leaf")
    stack.append((3, 4))
    while stack:
        top = stack.pop()
        if isinstance(top, tuple):
            a, b = top
            print(a + b)
        else:
            print(99)

fn main():
    walk()
""", "7\n99\n3\n")

    # 10b. A BUILTIN-CONTAINER method bound to a local and invoked later —
    # `append = xs.append` / `a = ba.append` — the container twin of #10.
    # Behavioral round-trip: the bound value must mutate the ORIGINAL
    # container. bytes/bytearray + memoryview used to emit an invalid
    # `->append` field access ('MojoBytes' has no member named 'append');
    # zipfile's `_ZipDecrypter.decrypter` is the real trigger.
    test_gimple_execution("gimple_bound_container_method_value", """\
def main() -> Int:
    xs = [10]
    f = xs.append
    f(20)
    f(30)
    ba = bytearray()
    a = ba.append
    a(65)
    a(66)
    return xs[2] + len(xs) + ba[0] + len(ba)
""", expected_return=30 + 3 + 65 + 2)

    # 11. An f-string whose nested `{...}` interpolation contains a string
    # literal reusing the SAME quote character as the f-string's own
    # delimiter (legal since PEP 701 / Python 3.12) — this used to truncate
    # the f-string at the first reused quote (see
    # PARSE_FAIL_fstring_same_quote_reuse), producing a "could not
    # be compiled" warning (falling back to mangled literal text). This is
    # a real behavioral round-trip check (VALUE, not just "it compiles"):
    # `len('ab')` interpolates to `2`, and the surrounding f-string text
    # ("value: ") must have survived intact around the reused-quote call,
    # so `len(x)` on the final string confirms both the interpolated value
    # AND the literal text boundaries are correct, not just that some
    # string got produced.
    test_gimple_execution("gimple_fstring_same_quote_reused", """\
def main() -> Int:
    x = f'value: {len('ab')}'
    return len(x)
""", expected_return=len("value: 2"))

    # 12. Untyped-parameter identity function called with a string argument
    # — CODEGEN_untyped_param_string_passthrough_wrong. `a` has no
    # body-usage evidence at all (just returned unchanged), so the
    # parameter and the function's inferred return type used to default to
    # int64_t; the real char* argument was silently reinterpreted as an
    # integer and printed as a garbage large number. A pure "does it
    # compile"/exit-code check can't catch this at all (the binary built
    # and exited 0 both before and after the fix) — must check stdout.
    test_gimple_stdout("gimple_untyped_param_string_passthrough", """\
def g(a):
    return a
print(g("ab"))
""", "ab\n")

    # 13. Same bug, explicitly-annotated sibling — confirms the fix to the
    # UNANNOTATED-parameter inference path didn't disturb the already-correct
    # annotated path.
    test_gimple_stdout("gimple_typed_param_string_passthrough_still_works", """\
def g(a: str) -> str:
    return a
print(g("ab"))
""", "ab\n")

    # 14. Two-untyped-parameter shape (`a + b`, both strings) — the shape
    # that originally surfaced via an f-string interpolating a run-time-
    # computed string value from a function just like this one (see
    # PARSE_FAIL_fstring_same_quote_reuse's verification pass).
    test_gimple_stdout("gimple_untyped_param_string_concat_passthrough", """\
def g(a, b):
    return a + b
y = g("a", "b")
print(y)
""", "ab\n")

    # `print(<unannotated param>)` typed the parameter `char *` (the
    # BUILTIN_PARAM_TYPES entry for `print`, since `print` accepts a value of
    # ANY type in Python and so says nothing about its argument's type), and
    # the call site then passed the integer as a pointer:
    #
    #   void g (char * x) { mojo_print (x); ... }
    #   _t1 = (void *)1; g ((char *)_t1);
    #
    # so `g(1)` strlen'd address 1 and died with SIGSEGV, and `g(1.5)` did
    # not even compile. Every OTHER use of the same parameter was already
    # right (`print("v=", x)`, `print(str(x))`, `print(x + 1)`,
    # `return x`), which is why the trigger is so narrow. The sibling
    # `gimple_untyped_param_string_passthrough` above is the case that must
    # keep working, and the string call site is the third: all three in one
    # test so removing the inference cannot quietly trade a crash for a wrong
    # string.
    test_gimple_stdout("gimple_print_of_untyped_param_is_not_a_pointer", """\
def gi(x):
    print(x)

def gs(x):
    print(x)

def gf(x):
    print(x)
gi(1)
gf(1.5)
gs("s")
""", "1\n1.5\ns\n")

    # 15. Same two-param concat shape, but the result is read back through an
    # f-string interpolation (`{y}`) rather than a plain print(y) — the exact
    # surrounding shape that originally surfaced this bug class.
    test_gimple_stdout("gimple_untyped_param_string_concat_fstring", """\
def g(a, b):
    return a + b
y = g("a", "b")
print(f"result: {y}")
""", "result: ab\n")

    # 15a. `len()` on a parameter whose call sites are BOTH a list and a
    # string. The parameter has ONE C type (`int64_t` — one 64-bit slot, two
    # kinds) and therefore NO recorded `_actual_types` kind, so `len` used to
    # fall through to an unconditional `mojo_list_len((MojoList *)word)`:
    # a `MojoList` header read out of a `char *`'s bytes, or the reverse.
    # `print` on the same parameter was already right, because its operand
    # goes through the runtime's `mojo_cstr_or_int_str` discriminator; `len`
    # was the one member of that family with no guard, and it now asks the
    # same registry chain `emit_infra._len_of_boxed` emits — the one
    # `emit_infra._repr_boxed_container` already walks for the repr side, so
    # `len` and `print` cannot disagree about what a boxed word holds.
    #
    # REPEATED, not single-run: the old answer was whatever bytes followed
    # the operand in the heap, so it was right some of the time (measured 3
    # on one run of five and a 19-digit garbage word on the others). A
    # one-shot assertion here passes often enough to be worthless — which is
    # how the bug stayed in the tree. The string call site is in the program
    # so a fix cannot simply resolve the slot to a container.
    test_gimple_stdout_repeated("gimple_len_of_param_called_with_list_and_str", """\
def lst(x):
    return len(x)

print(lst([1, 2, 3]))
print(lst("abcd"))
""", "3\n4\n")

    # The same discriminator reached through a dict and a set, and through a
    # value forwarded from a call rather than a literal.
    test_gimple_stdout_repeated("gimple_len_of_param_called_with_dict_and_str", """\
def dct(x):
    return len(x)

print(dct({"a": 1, "b": 2}))
print(dct("hello"))
""", "2\n5\n")
    test_gimple_stdout_repeated("gimple_len_of_param_called_with_set_and_str", """\
def st(x):
    return len(x)

print(st({1, 2, 3}))
print(st("xy"))
""", "3\n2\n")
    test_gimple_stdout_repeated("gimple_len_of_forwarded_param_list_and_str", """\
def ident(x):
    return x

print(len(ident([1, 2, 3])))
print(len(ident("abcd")))
""", "3\n4\n")

    # Two polymorphic parameters in ONE call, so the discriminator is reached
    # for a slot that is neither first nor special.
    test_gimple_stdout_repeated("gimple_len_of_two_polar_param_slots", """\
def both(a, b):
    return len(a) + len(b)

print(both("ab", [1, 2, 3]))
print(both([1, 2, 3], "ab"))
""", "5\n5\n")

    # A slot whose call sites AGREE must keep the direct accessor, not pay a
    # runtime probe: both arms are lists, and the second is a list built and
    # returned by another function.
    test_gimple_stdout_repeated("gimple_len_of_unanimous_param_stays_direct", """\
def lst(x):
    return len(x)

def mk():
    return [4, 5, 6, 7]

print(lst([1, 2, 3]))
print(lst(mk()))
""", "3\n4\n")

    # 15b. Mojo's CAPITALIZED type constructors are the same operations as
    # the lowercase builtins (and the interpreter already treats them that
    # way). `String(i)` used to fall through to the generic call path and be
    # emitted as a bare C cast of the argument, so `"item" + String(i)`
    # concatenated the integer's raw bits as a pointer — a silent wrong
    # answer (and a crash for a real pointer value), invisible to a
    # compile-only or exit-code check.
    test_gimple_stdout("gimple_capitalized_String_constructor", """\
print("item" + String(7))
print(String(1.5))
""", "item7\n1.5\n")

    # `Int`/`Float`/`Bool` are deliberately NOT aliased to their lowercase
    # builtins: this codegen's generic call path already lowers them right,
    # including for a struct argument, where the `int` builtin's stringifying
    # path would not (test/builtin/test_bfloat16.mojo's
    # `Int(BFloat16(3.0))` regressed to "cannot convert to a pointer type").
    # Pinned here so a future alias attempt has to face this case.
    test_gimple_stdout("gimple_capitalized_Int_and_Bool_constructors", """\
print(Int(41) + 1)
print(int(Bool(1)))
""", "42\n1\n")

    # 15b2. A generator expression whose element uses a STRUCT/method
    # receiver is deliberately left on the eager (but CORRECT) lowering by
    # fire_compiler's genexp desugar: the compiled coroutine body has no
    # working model for a captured receiver, and lowering it anyway printed
    # raw pointer garbage. The answer must still be right — just not lazy.
    test_gimple_stdout("gimple_genexp_struct_receiver_still_correct", """\
struct Counter:
    var n: Int
    def __init__(out self):
        self.n = 0
    def note(self, v: Int) -> Int:
        self.n = self.n + 1
        return v * v

c = Counter()
out = []
for x in (c.note(i) for i in range(4)):
    out.append(x)
print(out)
print(c.n)
""", "[0, 1, 4, 9]\n4\n")

    # enumerate() in VALUE position. The runtime's mojo_enumerate is an
    # identity passthrough, so `list(enumerate([7, 8]))` returned the VALUES
    # with no indices at all, and over a generator the consuming list() found
    # nothing iterable in the coroutine handle and produced an empty list —
    # silently. Routed through a comprehension instead (what list(x) does)
    # it produced `[0, 1]`, because that path's synthetic target has ONE
    # slot and the enumerate loop bound the INDEX to it, dropping the value.
    # Built directly now, and repr'd by the pair-aware runtime helpers so
    # the index prints as 0 rather than the None sentinel.
    test_gimple_stdout("gimple_list_of_enumerate", """\
print(list(enumerate([7, 8])))
""", "[(0, 7), (1, 8)]\n")

    # (Function scope deliberately: a module-level global assigned a CALL's
    # result — `z = sorted([3, 1])` — still loses its container typing and
    # prints a raw pointer. That is a separate pre-existing gap in how a
    # module-level global's type is derived from a call result, and is not
    # what this test is about; the module-level NESTED LITERAL form below is
    # fixed and covered separately.)
    test_gimple_stdout("gimple_enumerate_value_printed", """\
def main():
    z = enumerate([7, 8])
    print(len(z))
    print(z)

main()
""", "2\n[(0, 7), (1, 8)]\n")

    # A module-level nested list literal: the store side records the inner
    # lists' element type, but the READ of the global dropped it, so the repr
    # fell back to the generic list walker — whose int-vs-pointer heuristic
    # saw a boxed 0 and printed the None sentinel, giving
    # `[[None, 7], [1, 8]]` for `[[0, 7], [1, 8]]`.
    test_gimple_stdout("gimple_global_nested_list_literal", """\
z = [[0, 7], [1, 8]]
print(z)
""", "[[0, 7], [1, 8]]\n")

    # sorted(key=...) / reverse=. The ordinary GIMPLE path dropped both, so
    # `sorted([1, 3, 2], key=lambda v: -v)` sorted ASCENDING and
    # `reverse=True` did nothing — silently, and differently from the C++20
    # companion path, which implements both (so the same source sorted
    # differently depending on which backend handled it).
    test_gimple_stdout("gimple_sorted_key_lambda", """\
print(sorted([1, 3, 2], key=lambda v: -v))
""", "[3, 2, 1]\n")

    # A builtin as the key: `key=len` is the single most common form, and
    # going through the ordinary call path is what makes it work (a lambda
    # lowers to a function-pointer VARIABLE, not a callable symbol). The
    # element keeps its real `char *` type, so `len` sees the string rather
    # than its address.
    test_gimple_stdout("gimple_sorted_key_builtin_len", """\
print(sorted(["ccc", "a", "bb"], key=len))
""", "['a', 'bb', 'ccc']\n")

    test_gimple_stdout("gimple_sorted_reverse", """\
print(sorted([1, 3, 2], reverse=True))
print(sorted(["b", "a", "c"], reverse=True))
""", "[3, 2, 1]\n['c', 'b', 'a']\n")

    # `l.sort()` — the METHOD — used to be a no-op stub in the runtime
    # (`void mojo_list_sort(MojoList *l) { (void)l; }`), so it returned the
    # list in its original order with exit 0 and said nothing: the worst
    # shape, because `sorted(l)` was right and `l.sort(); x = l` was silently
    # wrong, so the two spellings of one operation disagreed.
    # A lambda inside a nested `def` was lifted and its address taken but
    # never DEFINED, because `_lower_LambdaExpr` puts the body in the
    # `gen._lambda_parts` side table and the nested-closure emission path
    # flushed nothing — so this was a hard `Undefined symbols
    # ...: "__make_make_lambda_1"` LINK failure. A lambda at the same
    # nesting depth in a TOP-LEVEL function does get its definition, which is
    # what made the shape look supported. The shape-independent guard (every
    # `_funcptr_X` initializer has a matching definition) is
    # `every_funcptr_initializer_has_a_definition` in test_gimple.py; this
    # is the end-to-end run beside CPython.
    test_gimple_stdout("gimple_lambda_in_nested_def_is_emitted", """\
def _make():
    def make():
        return lambda x: x + 1
    return make

def main():
    f = _make()()
    print(f(1))
main()
""", "2\n")

    # The two-deep nest is a separate path — a second `gen._gen_lifted_closure`
    # level, so its `_lambda_parts` flush has to happen at each one — and is
    # here rather than assumed to follow from the single-level case.
    # (`*args` is deliberately NOT here: a variadic lambda segfaults on this
    # tree at every nesting depth including top level, which is
    # the (since-fixed) compiled-generator lambda-expression bug's already-fixed
    # variadic work sitting in an unlanded branch, not this path.)
    test_gimple_stdout("gimple_lambda_two_deep_nested_def", """\
def a():
    def b():
        def c():
            return lambda: 5
        return c
    return b

def main():
    print(a()()()())
main()
""", "5\n")

    # A callable VALUE's real return type used to be lost at the call,
    # because `mojo_fnptr_call_N` is the homogenized `int64_t` convention —
    # the RIGHT thing for the box it hands back, but the CALLEE is the one
    # that knows the type. So `lambda: False` printed `0` (the bug doc's
    # symptom), `lambda: "hi"` printed its own pointer decimal, and
    # `lambda: 1.5` printed `2.1393696074e-314`: a `double` cannot even ride
    # the `int64_t` return, which reads a general-purpose register the value
    # is not in, so the fix for THAT one is a `double`-returning twin of the
    # helper family rather than a reinterpretation.
    #
    # An ordinary `def` returning the same value is in the same test because
    # it was already right — it is what proves the loss is in the callable
    # VALUE path and not in the return-type inference.
    # `d['k'](2, 3)` — a callable value held in a dict subscript, a
    # name-keyed dispatch table — was stubbed to 0, exit 0, silently wrong.
    # It was lumped in with the ONE other SubscriptExpr callee that is not a
    # runtime value read (`Scalar[x.dtype](...)`, a comptime bracket
    # argument), which `_static_generic_return_ctype` tells apart and which
    # still keeps the stub.
    #
    # The `f = d['k']` line is in the same test because the doc records it as
    # ALREADY working (`print(f(2, 3))` printed 5) — so it is the control
    # that proves the loss is in the subscript-callee dispatch and not in the
    # value representation.
    test_gimple_stdout("gimple_call_through_subscript_callee", """\
def main():
    d = {}
    d['k'] = lambda a, b: a + b
    print(d['k'](2, 3))
    f = d['k']
    print(f(4, 5))
    e = {"j": lambda: "hi"}
    print(e["j"]())
main()
""", "5\n9\nhi\n")

    # The SAME subscript callee, reached with a `MojoBoundMethod *` in the
    # dict instead of a bare function pointer. `note_container_callable_ret`
    # consulted only `_callable_ret_types`, which is where a non-capturing
    # closure and a lifted free function land; a struct method bound as a
    # value (`C().m`) lands in `_bound_method_ret_types` instead. With no
    # entry for the container, `dd['m'](4)` took the indirect-call stub and
    # printed 0 at exit 0 — while `f = dd['m']; f(4)` in the same program
    # printed CPython's 8, because the value in the dict was a perfectly
    # good bound method all along and `mojo_fnptr_call_1` dispatches it. So
    # this is a missing ENTRY, not a missing mechanism, and the named-local
    # line is in the test as the control that says so.
    #
    # It reproduces only when the bound method is the dict's FIRST callable
    # store: one lambda stored first puts the container in the table and the
    # bound method then rides in on that entry, which is how the original
    # bug report's `d['k'] = lambda a, b: a + b` repro looked already-fixed
    # while this shape stayed broken. `g` is the control for THAT ordering
    # dependence and `e` is the fixed shape: the two dicts differ only in
    # what is stored first.
    test_gimple_stdout("gimple_dict_held_bound_method_through_subscript", """\
class C:
    def m(self, x):
        return x * 2

def main():
    dd = {}
    dd['m'] = C().m
    print(dd['m'](4))
    f = dd['m']
    print(f(5))
    g = {}
    g['cap'] = lambda x: x + 1
    g['m'] = C().m
    print(g['m'](4))
main()
""", "8\n10\n8\n")

    # The same subscript callee reached through a LIST rather than a dict, and
    # through a FUNCTION-RETURNED closure rather than a literal. Both were
    # still stubbed when this doc's dict half landed, for reasons that are
    # worth recording because they are the same reason twice:
    #
    #   * the gate is a POSITIVE test -- "was a callable recorded being stored
    #     into THIS container?" -- and a list literal, an `append` and a
    #     comprehension are three different code paths, so recording the dict
    #     store recorded none of them. All three now record through the one
    #     `note_container_callable_ret`, which is why the table is named for
    #     the CONTAINER and not for the dict (`_container_callable_ret`;
    #     the rename is the doc's own instruction, and it is why the helper
    #     reads `container_val`).
    #   * `e['c'] = mk(100)` stores a CALL RESULT, and the value-keyed tables
    #     are keyed by a lowered value a call result never has. Its fact is
    #     under the callee's name in `_return_callable_ret_types` — the same
    #     compile-scoped record the named-local hop reads.
    #
    # `lst3 = [add3, mk(10)]` is the control for the second point: with the
    # bare function pointer stored first, the dict is already recorded, so a
    # missing entry for the second element rides in on the first. That
    # ordering dependence is exactly why the `mk` line is not a comment.
    test_gimple_matches_cpython("gimple_call_through_a_list_subscript_callee", """\
def add3(a, b, c):
    return a + b + c

def mk(n):
    return lambda x: x + n

def main():
    lst = [add3]
    print(lst[0](1, 2, 3))
    grown = []
    grown.append(add3)
    print(grown[0](1, 2, 3))
    built = [add3 for _ in range(1)]
    print(built[0](1, 2, 3))
    tup = (add3,)
    print(tup[0](1, 2, 3))
    e = {}
    e['c'] = mk(100)
    print(e['c'](1))
    lst3 = [add3, mk(10)]
    print(lst3[0](1, 2, 3))
main()
""")

    test_gimple_stdout("gimple_call_nested_def_fetched_from_container", """def keep(kept, base):
    def inner(x):
        return x + base
    kept.append(inner)
    return inner(1)

kept = []
print(keep(kept, 10))
print(len(kept))
print(kept[0](5))
""", "11\n1\n15\n")
    # struct set reads the MODULE-LEVEL statement list, and a `StructDef`
    # nested in a `FunctionDef.body` was in none of them, so the class had no
    # layout and no emitted methods: `_lower_MemberExpr`'s method-call arm
    # resolves the receiver's struct through `struct_field_types`, found
    # nothing, and fell into its stub branch, which yields the RECEIVER. So
    # `i.twice()` returned `21` for `i = Inner(21)` — the right shape for the
    # zero-argument case by accident, and a plausible number at exit 0 with no
    # diagnostic for every other one.
    #
    # `dd['m'](4)` is the OTHER end of the same root cause and is in this test
    # for that reason: with no layout the bound method `c.m` never became a
    # `MojoBoundMethod *` at all (it stayed a plain `int64_t` receiver word, so
    # `note_container_callable_ret` had nothing to record), and the subscript callee
    # lowered to a dict read followed by a generic attribute lookup on a value
    # that is not a `C` — an `AttributeError`, exit 1.
    #
    # The rest of the program is the collision matrix, because a hoisted name
    # that is already taken has to be disambiguated or two classes would both
    # claim one struct and the loser would silently borrow the winner's layout:
    # `mk1`/`mk2` declare `Inner` in two different functions, and `Inner` is
    # ALSO a module-level class here. All four answer differently (`4 60 200
    # 45`), so a rename that lost the wrong mapping shows up immediately.
    test_gimple_stdout("gimple_nested_class_methods", """\
class Inner:
    def __init__(self, v: int):
        self.v = v
    def twice(self):
        return self.v * 100

def mk1(n: int):
    class Inner:
        def __init__(self, v: int):
            self.v = v
        def twice(self):
            return self.v * 2
    return Inner(n).twice()

def mk2(n: int):
    class Inner:
        def __init__(self, v: int):
            self.v = v * 10
        def twice(self):
            return self.v * 3
    return Inner(n).twice()

def main():
    class C:
        def m(self, x):
            return x * 2
    c = C()
    print(c.m(4))
    dd = {}
    dd['m'] = c.m
    print(dd['m'](4))

main()
print(mk1(2))
print(mk2(2))
print(Inner(2).twice())
""", "8\n8\n4\n60\n200\n")

    # A callable-valued PARAMETER, CALLED in an ordinary function body. The
    # call returned `mojo_fnptr_call_N`'s homogenized `int64_t` box — right
    # for the box, wrong for the value inside — so a `char *` result printed
    # its own pointer decimal, `len()` of it was 0, and a `for` loop over it
    # iterated nothing:
    #
    #     def upper(s):
    #         return s.upper()
    #     def apply_to(items, _f=upper):
    #         r = _f(items)
    #         print(r)          # CPython AB
    #         print(len(r))      # CPython 2
    #         for ch in r: ...
    #     apply_to('ab')        # compiled 4337064208 / 0 / nothing, exit 0
    #
    # The parameter is typed `int64_t` because `_param_ctype` is shared by
    # both generator emitters and neither has a callable category, so the fix
    # is the doc's own second option: carry the parameter's callable-ness as
    # side-table metadata the way `_callable_param_gen_api` already does.
    # `calls_shared._callable_param_ret_types` reads the declared default's
    # bare name out of `func_return_types`; `_lower_fnptr_call_value`
    # consults it where it already consults `_callable_ret_types`.
    #
    # `print(s.upper())` directly above each line is the control that says
    # the loss is in the callable PARAMETER and not in a string-returning
    # function's own call site.
    test_gimple_stdout("gimple_callable_param_result_keeps_its_type", """\
def upper(s):
    return s.upper()

def apply_to(items, _f=upper):
    r = _f(items)
    print(r)
    print(len(r))
    for ch in r:
        print(ch)

def main():
    apply_to('ab')
    print('ab'.upper())
    print(len('ab'.upper()))
main()
""", "AB\n2\nA\nB\nAB\n2\n")

    # The same hoisting, in the statement lists a class statement can hide in:
    # an `if` arm, a loop body (re-created per iteration, so the struct must
    # not carry per-call state), and a METHOD body — the last one is the case
    # `module_shared._gmi_collect_self_assigns` folds a nested class's
    # `self.<f> = ...` onto the ENCLOSING struct for, because a nested class
    # had no layout of its own. The hoist APPENDS rather than moves for
    # exactly that reason: moving the statement out of the body would silently
    # withdraw the folded field.
    # A method of a class declared inside a function cannot reach that
    # function's frame directly, so its free reads are captured.
    # Reads of an enclosing name are captured BY REFERENCE (the
    # `functools.cmp_to_key` shape, a CALLED capture, included), so a name the
    # enclosing function rebinds after the class statement is late-bound; only
    # a method with no `self` is still refused instead of answering 0.
    test_gimple_stdout("gimple_nested_class_method_calls_enclosing_param", """\
def mkpair(mycmp: int, a: int, b: int):
    class K:
        def __init__(self, obj: int):
            self.obj = obj
        def __lt__(self, other: K):
            return mycmp(self.obj, other.obj) < 0
    return K(a) < K(b)

def c(x: int, y: int) -> int:
    return x - y

def main():
    print(mkpair(c, 1, 2), mkpair(c, 5, 2))
""", "True False\n")

    # A user struct's ordering dunder is what `<`/`>=` call, with Python's
    # reflection when only the opposite one exists; it was a heap-address
    # comparison (True for every pair).
    test_gimple_stdout("gimple_user_struct_ordering_dunders", """\
class K:
    def __init__(self, obj: int):
        self.obj = obj
    def __lt__(self, other: K):
        return self.obj < other.obj
    def __ge__(self, other: K):
        return self.obj >= other.obj

def main():
    print(K(1) < K(2), K(5) < K(2), K(5) > K(2), K(2) > K(5), K(3) >= K(3), K(1) <= K(3))
""", "True False True False True True\n")

    # A read of a plain (non-called, bound-once) enclosing name is captured:
    # the class body gains `_cap_t = t` and the method reads `self._cap_t`.
    test_gimple_stdout("gimple_nested_class_method_reads_enclosing_local", """\
def mk(n: int):
    t = n + 1
    class C:
        def get(self):
            return t
    return C().get()

def main():
    print(mk(10))
""", "11\n")

    # Each execution of the `class` statement has its own captured values.
    test_gimple_stdout("gimple_nested_class_captures_are_per_execution", """\
def mk(n: int, s: str):
    class C:
        def __init__(self, k: int):
            self.v = n + k
        def get(self):
            return self.v + n
        def tag(self):
            return s + "!"
    return C(1)

def main():
    a = mk(10, "x")
    b = mk(100, "yy")
    print(a.get(), b.get(), a.tag(), b.tag())
""", "21 201 x! yy!\n")

    # A name the enclosing function rebinds is late-bound in Python. The
    # capture is BY REFERENCE (the enclosing local is heap-boxed and the
    # class attribute is the box), so the method sees the CURRENT value.
    test_gimple_stdout(
        "gimple_nested_class_method_reads_rebound_enclosing_local", """\
def mk(n: int):
    class C:
        def get(self):
            return n
    n = n + 1
    return C().get()

def main():
    print(mk(1))
""", "2\n")

    # An instance built BEFORE the rebind must still see the new value: that
    # is what distinguishes Python's cell from a snapshot taken at instance
    # construction, and it is the property the `class` statement's box exists
    # to preserve.
    test_gimple_stdout(
        "gimple_nested_class_method_sees_rebind_after_instance_built", """\
def mk(n: int):
    class C:
        def get(self):
            return n
    c = C()
    n = n + 1
    return c.get()

def main():
    print(mk(1))
""", "2\n")

    # A captured `str` is a pointer value, not an int: the method's own C
    # return type has to be the class attribute's semantic type (`char *`)
    # or the string's address prints in decimal.
    test_gimple_stdout(
        "gimple_nested_class_method_returns_rebound_str_capture", """\
def mk(s: str):
    class C:
        def tag(self):
            return s
    t = C()
    s = s + "!"
    return t.tag()

def main():
    print(mk("x"))
""", "x!\n")

    # A function returning a subscript of a tuple local must be declared to
    # return the slot's type (e.g. `char *` for a string element), not the
    # int64_t default — otherwise the string pointer prints in decimal.
    test_gimple_stdout(
        "gimple_tuple_index_return_type", """\
def f():
    args = ("a", "b")
    return args[0]

def main():
    print(f())
""", "a\n")

    # The shape the bug was reported for (`http.server._main`'s
    # `DualStackServerMixin.finish_request`): a PARAMETER rebound before the
    # `class` statement, read by a method as a FIELD of the captured object
    # (not as the method's return value). `args` is rebound AGAIN after the
    # class, so the answer ("e") also pins that the field read goes through
    # the late-bound box, not a snapshot of the first `Args`. The old capture
    # pass saw "parameter + assignments" and refused this outright.
    test_gimple_stdout(
        "gimple_nested_class_method_reads_field_of_rebound_capture", """\
class Args:
    def __init__(self, d: str):
        self.directory = d

def emit(s: str):
    print(s)

def f(args=None):
    args = Args("d")
    class C:
        def go(self):
            emit(args.directory)
    args = Args("e")
    C().go()

def main():
    f()
""", "e\n")

    # The doc's source is CPython (`Lib/socketserver.py`), which is compiled
    # under PYTHON scoping rules (`filename` ending in `.py`), not the default
    # Mojo rules. The doc's exact shape is a `super().finish_request(...)`
    # call forwarding `args`, a parameter of the class-declaring function
    # that the function rebinds before AND after the `class` statement, and
    # the method reads it as a bare call argument. Pin that path separately:
    # the scoping analysis and the `super()` lowering are not exercised by
    # the default-scoping case above.
    test_gimple_stdout(
        "gimple_nested_class_rebound_capture_python_scoping", """\
class Server:
    def finish_request(self, request: str, kwargs: str):
        print(request, kwargs)

def _main(args=None):
    args = "d"
    class ServerMixin(Server):
        def finish_request(self, request: str):
            super().finish_request(request, args)
    args = "e"
    ServerMixin().finish_request("r")

def main():
    _main()
""", "r e\n", filename='classcatch.py')

    # The same problem with no REBIND: a local whose FIRST binding is after
    # the class statement. A snapshot taken at the class statement read it
    # before it was bound (the compiled path answered 0).
    test_gimple_stdout(
        "gimple_nested_class_method_reads_local_bound_after_class", """\
def mk():
    class C:
        def get(self):
            return x
    x = 7
    return C().get()

def main():
    print(mk())
""", "7\n")

    # A class declared inside a NESTED `def` reaches the outer local
    # through that closure's env. The non-rebind shape uses the same boxed
    # cell as the direct case; the rebind shapes below pin that the box
    # pointer travels through the env, so late binding still holds.
    test_gimple_stdout(
        "gimple_nested_class_inside_nested_def_capture", """\
def outer():
    x = 5
    def inner():
        class C:
            def get(self):
                return x
        return C().get()
    return inner()

def main():
    print(outer())
""", "5\n")

    # The SAME nested-`def` shape, but the outer function rebinds the local
    # after `inner` is defined. Python's cell is shared by reference, so the
    # method sees 7. The outer local is heap-boxed and the inner closure's
    # env field carries the BOX POINTER (the by-reference capture), which the
    # lifted frame installs on the class attribute.
    test_gimple_stdout(
        "gimple_nested_class_inside_nested_def_late_binds", """\
def outer():
    x = 5
    def inner():
        class C:
            def get(self):
                return x
        return C().get()
    x = 7
    return inner()

def main():
    print(outer())
""", "7\n")

    # An instance built before the outer rebind must see the new value: the
    # instance's hidden cell field points at the box, not at a snapshot.
    test_gimple_stdout(
        "gimple_nested_class_inside_nested_def_sees_later_rebind", """\
def outer():
    x = 5
    def inner():
        class C:
            def get(self):
                return x
        return C()
    c = inner()
    x = 7
    return c.get()

def main():
    print(outer())
""", "7\n")

    # A local of the nested `def` that SHADOWS an outer name is the inner
    # function's own binding: it must stay by value (boxing the outer one
    # would be the wrong cell entirely).
    test_gimple_stdout(
        "gimple_nested_class_inside_nested_def_shadows_outer_capture", """\
def outer():
    x = 5
    def inner():
        x = 100
        class C:
            def get(self):
                return x
        y = C().get()
        x = 200
        return y
    return inner()

def main():
    print(outer())
""", "100\n")

    # The class-declaring frame's OWN local (not the outermost function's):
    # the box has to live in the lifted nested `def`, which is where the
    # `class` statement is emitted. A name whose first binding comes after
    # the class statement used to be captured by value (silent 0).
    test_gimple_stdout(
        "gimple_nested_class_nested_def_own_local_late_binds", """\
def outer():
    def inner():
        class C:
            def get(self):
                return x
        x = 100
        print(C().get())
    inner()

def main():
    outer()
""", "100\n")

    # ...and a name the SAME nested `def` binds before the class and rebinds
    # after it was refused outright. Python's cell is late-bound: the method
    # sees 200. `_ef_own` (the outermost frame's set) cannot answer this --
    # the owner is `inner` -- so the capture pass has to carry the declaring
    # frame through the walk.
    test_gimple_stdout(
        "gimple_nested_class_nested_def_own_local_rebind", """\
def outer():
    def inner():
        x = 100
        class C:
            def get(self):
                return x
        x = 200
        print(C().get())
    inner()

def main():
    outer()
""", "200\n")

    # An instance built BEFORE the rebind must see the new value: the
    # instance cell points at `inner`'s box, not at a snapshot.
    test_gimple_stdout(
        "gimple_nested_class_nested_def_own_local_sees_rebind", """\
def outer():
    def inner():
        x = 100
        class C:
            def get(self):
                return x
        c = C()
        x = 200
        return c.get()
    return inner()

def main():
    print(outer())
""", "200\n")

    # The box's C type comes from the declaring frame's scope: a `str` bound
    # after the class statement is a pointer, so a wrong-width box would
    # print its address as decimal.
    test_gimple_stdout(
        "gimple_nested_class_nested_def_own_str_keeps_pointer_width", """\
def outer():
    def inner():
        class C:
            def show(self):
                print(x)
        x = "word"
        C().show()
    inner()

def main():
    outer()
""", "word\n")

    # A PARAMETER of the class-declaring nested `def` is owned by that frame
    # too (not by the outermost function), and must be boxed in the lifted
    # frame the same way.
    test_gimple_stdout(
        "gimple_nested_class_nested_def_own_param_late_binds", """\
def outer():
    def inner(x: str):
        class C:
            def show(self):
                print(x)
        C().show()
    inner("param")

def main():
    outer()
""", "param\n")

    # A `global` declared by the class-declaring nested `def` is a MODULE
    # variable there, so it must be left uncaptured and read at call time --
    # the same rule the direct shape already follows.
    test_gimple_stdout(
        "gimple_nested_class_nested_def_global_is_not_captured", """\
G = 3

def outer():
    def inner():
        global G
        class C:
            def get(self):
                return G
        G = 10
        print(C().get())
    inner()

def main():
    outer()
""", "10\n")

    # A name bound ONLY inside a nested `def` is not a local of the
    # class-declaring function: Python resolves the method's read to the
    # MODULE global of that name, and the nested def's local must not become
    # a box in the enclosing frame (which would shadow the global and leave
    # the method reading an unwritten box).
    test_gimple_stdout(
        "gimple_nested_class_ignores_nested_def_local_shadowing_global", """\
G = 3

def f():
    def inner():
        G = 10
        return G
    class C:
        def get(self):
            return G
    return C().get() + inner()

def main():
    print(f())
""", "13\n")

    # A local whose ONLY binding is a `match` case body is still this
    # function's own local, so a class method reading it captures the CELL by
    # reference, not a snapshot taken at the `class` statement (before the
    # case ran). The shared bound-name walk had no `MatchStmt` arm, so the
    # capture stayed by value and printed 0; this is the shape the residual
    # `match`/`except`/walrus doc measured.
    test_gimple_stdout(
        "gimple_nested_class_match_bound_local_is_late_bound", """\
def f(v: int):
    class C:
        def get(self):
            return x
    match v:
        case 1:
            x = 5
    return C().get()

def main():
    print(f(1))
""", "5\n")

    # The same shape with a `str`: the capture box's C type comes from the
    # closure pre-pass's typing of the enclosing scope, which also had no
    # `MatchStmt` arm and fell back to int64_t -- a wrong-width box. Printing
    # inside the method keeps this test on the capture type alone; returning
    # a method call through the enclosing function is the separate
    # CODEGEN_function_return_type_from_method_call bug.
    test_gimple_stdout(
        "gimple_nested_class_match_bound_str_keeps_pointer_width", """\
def f(v: int):
    class C:
        def show(self):
            print(x)
    match v:
        case 1:
            x = "word"
    C().show()

def main():
    f(1)
""", "word\n")

    # `except E as e:` binds `e` in the handler. Capturing it by value took a
    # snapshot before the handler ran; the box now receives the caught object
    # too (the handler's own references still go through its typed temp).
    test_gimple_stdout(
        "gimple_nested_class_except_bound_local_is_late_bound", """\
def f():
    class C:
        def show(self):
            print(x)
    try:
        raise ValueError("boom")
    except ValueError as x:
        C().show()

def main():
    f()
""", "boom\n")

    # A walrus target is a binding in an EXPRESSION, not a statement: the
    # capture must box it (like an assignment) and the walrus store must go
    # THROUGH the box (`*x = 5`), not overwrite the box pointer.
    test_gimple_stdout(
        "gimple_nested_class_walrus_bound_local_is_late_bound", """\
def f():
    class C:
        def get(self):
            return x
    if (x := 5):
        pass
    return C().get()

def main():
    print(f())
""", "5\n")

    # The walrus spelling with a `str`, so the boxed name's width is checked
    # as well as the store (printed inside the method for the reason above).
    test_gimple_stdout(
        "gimple_nested_class_walrus_bound_str_keeps_pointer_width", """\
def f():
    class C:
        def show(self):
            print(x)
    if (x := "word"):
        pass
    C().show()

def main():
    f()
""", "word\n")

    # The enclosing function's own call through the SAME captured callable
    # goes through a heap box (the class capture boxes the local), so the
    # callable value is `*box`, not the box address: passing the box to
    # `mojo_fnptr_call_N` jumped into heap data after the class use printed.
    test_gimple_stdout(
        "gimple_nested_class_method_calls_captured_callable_after_rebind", """\
def mkpair(mycmp, a: int, b: int):
    class K:
        def __init__(self, obj: int):
            self.obj = obj
        def __lt__(self, other: K):
            return mycmp(self.obj, other.obj) < 0
    p = K(a) < K(b)
    mycmp = dec
    return p, mycmp(5, 3)

def dec(x: int, y: int) -> int:
    return x - y

def main():
    print(mkpair(dec, 1, 2))
""", "(True, 2)\n")

    # A method that reads only its own names and a module-level global is not
    # refused: the refusal is for enclosing-function scope and nothing wider.
    test_gimple_stdout("gimple_nested_class_method_reads_module_global", """\
SCALE = 3

def mk(n: int):
    class C:
        def get(self, k: int):
            t = k * SCALE
            return t
    return C().get(n)

def main():
    print(mk(4))
""", "12\n")

    # A method of a class declared inside a NESTED `def` returning a MODULE
    # global inferred its C return type as the internal `int` marker, while
    # the caller in the lifted `__GIMPLE` function holds the word type: gcc
    # rejected the call ("invalid conversion in gimple call"). The direct
    # shape escaped only because its caller is not a GIMPLE function.
    test_gimple_stdout(
        "gimple_nested_class_nested_def_method_returns_module_global", """\
G = 4

def outer():
    def inner():
        class C:
            def get(self):
                return G
        return C().get()
    return inner()

def main():
    print(outer())
""", "4\n")

    # A name the enclosing function declares `global` is a module variable,
    # not a local, even though the body assigns it: the class method must read
    # the global at CALL time. `_gmi_local_binding_names` is deliberately
    # over-broad, so the capture pass boxed `G` as if it were a local and the
    # method read the unwritten heap cell (a pointer-shaped garbage value)
    # instead of 10.
    test_gimple_stdout("gimple_nested_class_global_declared_is_not_captured", """\
G = 3

def f():
    global G
    class C:
        def get(self):
            return G
    G = 10
    print(C().get())

def main():
    f()
""", "10\n")

    # A `@property` read is the getter's result (it printed the bound-method
    # pointer, and `==` compared two such pointers), and `@x.setter` is a
    # call of the setter on assignment, not a second overload of `x`.
    test_gimple_stdout("gimple_property_getter_and_setter", """\
class S:
    def __init__(self, a: int):
        self._v = a
    @property
    def val(self) -> int:
        return self._v
    @val.setter
    def val(self, value: int):
        self._v = value * 2
    def __eq__(self, o: S):
        return self.val == o.val

def main():
    s = S(3)
    print(s.val, s.val + 1, s == S(3))
    s.val = 5
    print(s.val, s == S(10))
""", "3 4 True\n10 True\n")

    # `print(x)` of a user struct is its `__str__`, else `__repr__` (it printed
    # the object's address as a decimal), and a namedtuple whose typename
    # differs from the bound name keeps the typename in its repr.
    test_gimple_stdout("gimple_print_user_struct_dunder_repr", """\
from collections import namedtuple

class P:
    def __init__(self, a: int):
        self.a = a
    def __repr__(self) -> str:
        return "P(a=" + repr(self.a) + ")"

_CI = namedtuple("CacheInfo", ("hits", "misses"))

def main():
    c = P(1)
    print(c)
    print(c, 5)
    k = _CI(1, 2)
    print(k, k.hits)
""", "P(a=1)\nP(a=1) 5\nCacheInfo(hits=1, misses=2) 1\n")

    # A local named like a nested generator in ANOTHER method (`g = gen()` in
    # `test2`, `def g()` in `test`) made every `next(g)` there a "consumer" of
    # the generator (the tagged-consumer scan is keyed by name) and refused a
    # compilable module.
    test_gimple_stdout("gimple_local_named_like_a_generator_elsewhere", """\
class T:
    def inner(self):
        print("inner")
    def test(self):
        endly = False
        def g():
            nonlocal endly
            try:
                yield
                self.inner()
            finally:
                endly = True
        it = g()
        next(it)
        it.close()
        print(1 if endly else 0)
    def test2(self):
        n = 5
        def gen():
            yield n
        g = gen()
        print(next(g))

def main():
    t = T()
    t.test()
    t.test2()
""", "1\n5\n")

    # A bool local captured by a nested def is boxed (`__mojo_box_new_i64`),
    # which hid its bool-ness from `print`: `print(done)` answered `1`.
    test_gimple_stdout("gimple_boxed_bool_local_prints_as_bool", """\
def outer():
    n = 0
    done = False
    def bump():
        nonlocal n, done
        n += 1
        done = True
    bump()
    bump()
    print(n, done)
    print(done)

def main():
    outer()
""", "2 True\nTrue\n")

    test_gimple_stdout("gimple_nested_class_in_every_body", """\
class WithAttrs:
    tag = 7
    def __init__(self, v: int):
        self.v = v
    def get(self):
        return self.v

class Outer:
    def build(self, k: int):
        class Nested:
            def __init__(self, v: int):
                self.v = v
            def get(self):
                return self.v * 2
        return Nested(k).get()

def in_if(flag: int):
    if flag:
        class K:
            def __init__(self, v: int):
                self.v = v
            def get(self):
                return self.v + 1
        return K(10).get()
    return -1

def in_loop(n: int):
    total = 0
    for i in range(n):
        class L:
            def __init__(self, v: int):
                self.v = v
            def get(self):
                return self.v
        total = total + L(i).get()
    return total

def useattrs(x: int):
    class WithAttrs2:
        def __init__(self, v: int):
            self.v = v
            self.b = WithAttrs(v)
        def both(self):
            return self.v + self.b.get() + WithAttrs.tag
    return WithAttrs2(x).both()

print(in_if(1))
print(in_if(0))
print(in_loop(4))
print(Outer().build(21))
print(useattrs(3))
""", "11\n-1\n6\n42\n13\n")


    test_gimple_stdout("gimple_callable_value_keeps_its_return_type", """\
def plain():
    return False

def main():
    a = lambda: True
    print(a())
    b = lambda: False
    print(b())
    c = lambda x: x > 1
    print(c(5))
    print(c(0))
    d = lambda: 1.5
    print(d())
    e = lambda: "hi"
    print(e())
    print(plain())
main()
""", "True\nFalse\nTrue\nFalse\n1.5\nhi\nFalse\n")

    # The RESULT of calling a lambda-bound local, bound to a local of its own.
    # `r = f()` takes its declared type from `_quick_type` of the call, and a
    # call through a local lambda was an unknown callee there, so `r` came out
    # `int64_t` and printed its box (`0`) where CPython prints `False`. The
    # return-type table the emitter already keeps for that callee was not
    # visible to the local-variable pre-pass. The `*args, **kwargs` lambda is
    # the same answer through the variadic value, whose record was missing
    # from its own arm of `_lower_LambdaExpr`.
    test_gimple_matches_cpython("gimple_lambda_call_result_bound_to_a_local_keeps_its_type", """\
def main():
    f = lambda: False
    r = f()
    print(r)
    h = lambda: True
    s = h()
    print(s)
    g = lambda *args, **kwargs: False
    print(g())
main()
""")

    # The MODULE-LEVEL spelling of the test above, and the one that was broken.
    # `gimple_callable_value_keeps_its_return_type` puts its lambdas inside
    # `main()`, where a read of the local returns the variable's own C name and
    # the callable's return type survives to the call site. At module scope the
    # target is a field of this module's globals struct, so the store takes a
    # different path from a local assignment AND every read mints a fresh temp
    # — and all three of the "what does this callable really return" tables
    # (`_callable_ret_types`, `_container_callable_ret`, `_bound_method_ret_types`)
    # were dropped at BOTH of those hops, silently. `mojo_fnptr_call_N` is the
    # homogenized `int64_t` convention (right for the box it hands back, wrong
    # for the value inside), so with the type missing every module-level
    # callable printed the box:
    #
    #     e = lambda: False; print(e())          -> 0            (False)
    #     e = lambda: "hi";  print(e())          -> 4330320072   (its own pointer)
    #     d = {"k": lambda: True}; print(d["k"]()) -> 0           (True)
    #     f = m.truthy;      print(f())          -> 1            (True)
    #
    # CPython-compared rather than pinned, because every answer here is the one
    # a reader would otherwise have to take on trust: `0` looks like a
    # plausible printing of a boolean until you see CPython print `False`.
    test_gimple_matches_cpython("gimple_module_level_callable_keeps_its_return_type", """\
e = lambda: False
print(e())
e2 = lambda x: x > 1
print(e2(5))
print(e2(0))
e3 = lambda: "hi"
print(e3())
e4 = lambda: 1.5
print(e4())
e5 = lambda: 42
print(e5())
e6 = lambda: not False
print(e6())
d = {"k": lambda: True}
print(d["k"]())
""")

    # A second hop through the same tables — a module global that holds
    # another global's callable (`alias = e`), and a dict of callables
    # aliased the same way. Each hop re-keys the tables on a new name, so a
    # carry that only handled the first would still print `0` here, and a
    # dict-of-lambdas alias additionally goes through the separate
    # `_container_callable_ret` table.
    test_gimple_matches_cpython("gimple_module_level_callable_alias_keeps_its_return_type", """\
e = lambda: False
alias = e
print(alias())
d = {"k": lambda: True}
d2 = d
print(d2["k"]())
""")

    # A function that RETURNS a callable — the hop the tables above cannot
    # reach at all, because the value is a CALL RESULT rather than a
    # materialized lambda. `def a(): return lambda: False` boxes its
    # `void *` into an `int64_t` (`func_return_types` records `a` as
    # returning `int64_t`), so `e = a()` records nothing, and `print(e())`
    # printed `0` where CPython prints `False`.
    #
    # The carry that fixes it cannot be the shared one: `carry_callable_
    # ret_types` copies from the lowered VALUE, and a call result is a fresh
    # temp with no entry. The fact lives on the AST — `node._callable_ret`,
    # set by `GimpleGen.lower_expr` — and before that in the compile-scoped
    # `_return_callable_ret_types[callee]` that the callee's own `return`
    # wrote — so `carry_callable_ret_from_call` reads the callee name straight
    # off the CallExpr. `print(a())` on the same program is the control: the
    # direct `mk()(...)` callee spelling already worked, via `node._callable_
    # ret` directly.
    test_gimple_matches_cpython("gimple_function_returning_a_callable_keeps_its_return_type", """\
def a():
    e = lambda: False
    return e

def b():
    e = lambda x: x > 1
    return e

def c():
    e = a()
    print(e())
    f = b()
    print(f(5))
    print(f(0))
c()
""")

    # A BOUND METHOD stored in a MODULE GLOBAL — the calling CONVENTION, not
    # the return type, and the two failed separately. The globals struct field
    # is `int64_t`, so the call site had nothing to dispatch on and routed
    # `f()` to `mojo_fnptr_call_N`, which calls the RAW method symbol with no
    # `self`: a call with the wrong arity. It happened to print `1` rather
    # than crash, which is luck and not a property. `truthy` returning `k > 4`
    # is one argument, so a missing receiver is a single garbage register
    # read; `add(a, b)` is two, and is the shape that shows the arity is
    # really wrong rather than merely untidy.
    #
    # A function whose only `return` is a call to a USER-CLASS method:
    # the callee is a MemberExpr and the function's inferred return type
    # must follow the method's return type, not default to int64_t
    # (which truncates a double).  (deleted bug doc: CODEGEN_function_return_type_from_method_call)
    test_gimple_matches_cpython("gimple_function_return_type_from_method_call", """\
class C:
    def get(self):
        return 2.5

def mk():
    return C().get()

def main():
    print(mk())
main()
""")

    # Two fixes, and the second was only reachable after the first: the global
    # store records `_actual_types[name] = 'MojoBoundMethod *'` (the kind IS
    # known there — `_bound_method_ret_types` holds a bound method and nothing
    # else), and `_lower_bound_method_call` then resolved the name the way
    # `_lower_fnptr_call` and `_lower_maybe_bound_call` already did. Without
    # that second one the call site emitted a bare `f`, and gcc rejected the
    # module with "'f' undeclared", because a global is a field of the globals
    # struct and not a C identifier.
    #
    # The `local()` lines are the control: the identical spelling bound to a
    # local was always right, which is what made this look like a return-type
    # carry rather than a calling-convention one.
    test_gimple_matches_cpython("gimple_bound_method_in_a_module_global_keeps_its_convention", """\
class C:
    def __init__(self):
        self.k = 9
    def truthy(self):
        return self.k > 4
    def add(self, a, b):
        return self.k + a + b

m = C()
f = m.truthy
print(f())
g = m.add
print(g(1, 2))

def local():
    lf = m.truthy
    lg = m.add
    print(lf())
    print(lg(3, 4))
local()
""")

    # A global whose module-level initialiser is `None` and whose real value
    # is assigned later from inside a function (`global x; x = ...`) is the
    # standard lazy-initialised singleton. `None` is the NULL value of every
    # pointer kind, so it must not fix the field's type the way a real scalar
    # initialiser does; before the cross-function join learned this, the field
    # was frozen `int64_t` from the `None` and the later `char *` store was
    # read back as the pointer's own decimal (or the list's address). The list
    # row is the control that exercises the container arm of the same join.
    test_gimple_matches_cpython("gimple_global_none_then_assigned_a_string", """\
x = None

def setup():
    global x
    x = "abc"

setup()
print(x)
""")

    test_gimple_matches_cpython("gimple_global_none_then_assigned_a_list", """\
x = None

def setup():
    global x
    x = [1, 2]

setup()
print(x)
""")

    # The bound-method spelling of the same lazy-init shape: the store lives
    # in one function and the call in another, so the method's return type has
    # to survive the box through the whole-program table (a per-function one
    # is reset before the call is emitted). A `-> bool` method must print
    # `True`, not the `1` its `int64_t` box decodes to.
    test_gimple_matches_cpython("gimple_global_none_then_bound_method_across_functions", """\
class M:
    def truthy(self):
        return True

m = M()
f = None

def setup():
    global f
    f = m.truthy

setup()
print(f())
""")

    # ── `with` teardown: the `as` target is optional, and so is running
    # ── __exit__ at all. Fixed, and the doc
    # ── (`CODEGEN_with_no_as_target_drops_exit`) is deleted, so this comment
    # ── is the record.

    # `with C():` with NO `as` target used to drop the teardown entirely. The
    # five index-parallel per-item lists `_gen_stmt_WithStmt` feeds
    # `_with_emit_exits` from were appended INSIDE
    # `if item.alias is not None:`, so a no-`as` item appended nothing:
    # `has_exit` stayed False, no `setjmp`-protected region was emitted, and
    # the exit walk iterated an empty list. `__enter__` ran, the body ran, and
    # `__exit__` never did — with exit 0, on every `with` over a class that has
    # one.
    #
    # The interpreter is the reference and gets this right, and
    # `test_runtime_diff.py`'s A/B engine comparison CANNOT see it even in
    # principle: the two engines differ on the OUTPUT, and here the output can
    # be byte-identical (the body worked) while the teardown never ran. So the
    # only shape that catches it is one where `__exit__` PRINTS — which is what
    # both spellings below do, each on the same class so the only difference
    # between the two halves is the `as`.
    #
    # Found on a lock (`build_stdlib_dylib`'s publish lock, commit ccd83a2b):
    # a `with` on a cross-process lock object that never releases it wedges
    # every other process wanting the same lock for the life of the tree, so
    # this is not only a per-iteration leak.
    test_gimple_matches_cpython("gimple_with_no_as_target_still_calls_exit", """\
class Ctx:
    def __init__(self, n):
        self.n = n
    def __enter__(self):
        print("enter", self.n)
        return self.n * 10
    def __exit__(self, a, b, c):
        print("exit", self.n)

def with_alias():
    with Ctx(1) as v:
        print("as", v)

def without_alias():
    with Ctx(2):
        print("noas")

with_alias()
without_alias()
""")

    # The exceptional and early-exit paths, which are separate emission sites
    # and separate bugs — all silent, all with exit 0:
    #   * a `raise` in the body has to unwind through the bb_exc arm, which
    #     emits the exit again, so `__exit__` must appear exactly ONCE (twice
    #     would be a different wrong answer, and a visible one);
    #   * a `return` out of the body used to emit the teardown AFTER the
    #     `return`, i.e. the cleanup was itself unreachable — same for the
    #     `continue`/`break` arm, which popped the exception stack and emitted
    #     nothing else.
    # Those two leaked on the `as` spelling too, so they are pre-existing and
    # independent of the no-`as` fix; they are here because a no-`as` `with`
    # only reaches the setjmp region at all now that it registers.
    test_gimple_matches_cpython("gimple_with_teardown_on_raise_return_and_loop_exit", """\
class Ctx:
    def __init__(self, n):
        self.n = n
    def __enter__(self):
        print("enter", self.n)
        return self.n
    def __exit__(self, a, b, c):
        print("exit", self.n)

def raising():
    try:
        with Ctx(1):
            print("raising")
            raise ValueError("boom")
    except ValueError:
        print("caught")

def returning():
    with Ctx(2):
        print("returning")
        return 7

def looping():
    for i in range(3):
        with Ctx(3 + i):
            print("loop", i)
            if i == 1:
                continue
            if i == 2:
                break

raising()
print("ret", returning())
looping()
""")

    # A MULTI-ITEM `with` has to unwind in REVERSE acquisition order —
    # `exit 7` before `exit 6` — which is the entire point of nesting: an
    # inner context manager's teardown may depend on the outer one's state
    # still being live. `_with_emit_exits` walked its index-parallel item
    # lists FORWARD, so every multi-item `with` released the outer manager
    # first (a multi-item `with` unwound forward, so the outer one was released first),
    # silently, exit 0.
    #
    # Every exit route is in the one program because there are five emission
    # sites for the same walk (normal tail, the `return` interceptor, the
    # loop `continue`/`break` arm, the setjmp exception arm, and the no-`__exit__`
    # fallback) and each is a separate place to get the order wrong. `as` on
    # the first item only, because the teardown order is independent of it
    # and CPython has to agree about the alias too.
    test_gimple_matches_cpython("gimple_multi_item_with_unwinds_in_reverse", """\
class Ctx:
    def __init__(self, n):
        self.n = n
    def __enter__(self):
        print("enter", self.n)
        return self.n
    def __exit__(self, a, b, c):
        print("exit", self.n)

def three():
    with Ctx(1), Ctx(2), Ctx(3):
        print("body")

def raiser():
    with Ctx(4) as a, Ctx(5):
        print("before", a)
        raise ValueError("boom")

def early():
    with Ctx(6), Ctx(7):
        return 99

def nested():
    with Ctx(8):
        with Ctx(9):
            print("inner")

three()
try:
    raiser()
except ValueError as e:
    print("caught", e)
print("early", early())
nested()
""")

    # Iterating a value that is not a container RAISES, for every consumer of
    # the shared chokepoint — and a string, which IS iterable, is answered
    # rather than refused.
    #
    # The chokepoint (`_materialize_as_list`'s ambiguous arm) had two wrong
    # answers for one decision. It used to WALK whatever it was handed, so
    # `list(12345678)` died with SIGSEGV; the fail-closed arm that fixed the
    # crash answered an EMPTY list instead, which is a silent wrong answer —
    # a program's loop body never runs and nothing says so, exit 0
    # (the shared materialize-as-list chokepoint's not-a-container arm). CPython
    # raises TypeError, so that is what this asserts, one row per consumer
    # because each is a separate emission site over one chokepoint:
    # list/all/any/enumerate/str.join/bytes.join.
    #
    # A `char *` was excluded from `all`/`any`'s materialization arm only
    # because the arm could not answer it, and what it used instead was a stub
    # that never looks at the value: `any("ab")` printed False where CPython
    # prints True. The string rows below are that fix, on both spellings — a
    # statically-typed literal and a value boxed through a parameter.
    # An inlined lambda's value keeps its type across the enclosing
    # function's RETURN boundary, for the kinds the return-type inference can
    # see. The lambda is never materialized here — `_lower_LambdaExpr` records
    # it and `_lower_inlined_lambda_call` emits its body straight into `o2` —
    # so the inlined value is a real `char *` and the only thing that could
    # lose it is `o2`'s own inferred signature, which saw `return fn()` as a
    # call to an unknown callee and inferred `int64_t`. Both functions
    # printed their string's own address.
    #
    # The int row is the control: `int64_t` is already the answer for an int,
    # so it must be unchanged by the fix that teaches the estimator to look
    # through a lambda-bound local.
    test_gimple_matches_cpython("gimple_inlined_lambda_string_return_keeps_its_type", """\
def o2():
    s = 'ab'
    fn = lambda: s
    return fn()

def o3():
    s = 'ab'
    fn = lambda: s + '!'
    return fn()

def i1():
    n = 7
    fn = lambda: n + 1
    return fn()

print(o2())
print(o3())
print(i1())
""")

    # The `double` flavour of the same defect, and it is a different KIND of
    # wrong: a `char *` truncated to `int64_t` is recoverable (the boxed-pointer
    # convention round-trips the bits and `_get_actual_type` re-derives
    # `char *`), a `double` is not — `(int64_t)5.0` is `5` and nothing left in
    # the tables can tell that from a genuine 5. So the loss has to be
    # prevented, which is what recording the `double` local in
    # `_prebound_local_ctypes` does.
    #
    # The last row is the same fix WITHOUT the lambda, and it was broken too
    # (printed `2`): the defect was never about the lambda boundary, only
    # about a `double` local being invisible to inference. `float` is pinned
    # here for the same reason `int` is pinned above — `q = 2.5` is a
    # `FloatLiteral`, so `float` and `double` must agree.
    test_gimple_matches_cpython("gimple_double_local_keeps_its_type_across_inference", """\
def g():
    q = 2.5
    fn = lambda: q * 2
    return fn()

def h():
    q = 2.5
    fn = lambda: q
    return fn()

def j():
    q = 2.5
    return q

def k():
    q = 2.5
    fn = lambda: q * 2.0
    return fn()

print(g())
print(h())
print(j())
print(k())
""")

    # `x /= 2` REBINDS `x` to a float: the local-type pre-pass has to join
    # the augmented assignment's result with the name's other bindings, or
    # the int type from `x = 9` wins and the store truncates (`4` for `4.5`).
    # The float-local truthiness rows are the same bug's other half: Python
    # truthiness is `x != 0.0`, so 0.5 and 0.0001 are true, at module level
    # (the compile-time fold) and inside a function (the emitted condition).
    test_gimple_matches_cpython("gimple_float_augmented_assignment_widens_an_int_local", """\
def main():
    x = 9
    x /= 2
    print(x)
    y = 13
    y += 0.5
    print(y)
    print(7 / 2)
    print(1e-9 > 0)
    if 0.0001:
        print("tiny truthy")
    print(3 == 3.0)
    print(round(2.5), round(3.5))
main()
""")

    # The same rebinding rule, one scope out: a PARAMETER is one C variable
    # for its whole life, so `x /= 2` cannot declare a new local — the int64_t
    # parameter slot truncated the double the emitter computed. The parameter
    # slot widens instead (`funcs_shared.param_aug_rebinding_ctype`).
    test_gimple_matches_cpython("gimple_float_augmented_assignment_widens_an_unannotated_parameter", """\
def f(x):
    x /= 2
    print(x)
f(9)

def g(y):
    y += 0.5
    print(y)
g(9)
""")

    # The ANNOTATED flavour. CPython evaluates a function annotation at def
    # time, so the Mojo `Int` of the bug doc's repro is bound here; the
    # compiler resolves the same annotation to its int64_t slot. Python's
    # rebinding rule still wins over the annotation (the slot widens) — an
    # annotation is not enforced in the Python-source mode this test uses,
    # and truncating would be a silently wrong value.
    test_gimple_matches_cpython("gimple_float_augmented_assignment_widens_an_annotated_parameter", """\
Int = int
def f(x: Int):
    x /= 2
    print(x)
f(9)
""")

    # `global x` / module-level `x`: the field's C type is decided by the
    # module-global scans (`_phase17_apply_augmented_global_types`), and the
    # store then coerces to it. Without the augmented-assignment join the
    # field stayed the int its plain `x = 9` froze and truncated.
    test_gimple_matches_cpython("gimple_float_augmented_assignment_widens_a_global_rebound_in_a_function", """\
x = 9
def f():
    global x
    x /= 2
f()
print(x)

y = 9
def g():
    global y
    y += 0.5
g()
print(y)
""")

    test_gimple_matches_cpython("gimple_float_augmented_assignment_widens_a_module_global", """\
x = 9
x /= 2
print(x)
y = 9
y += 0.5
print(y)
""")

    # The same truncation through the other typing paths the estimator reads
    # for a `/`, from the doc this branch closes: `_quick_type`'s BinaryOp
    # arm fell through to `join(int64_t, int64_t) = int64_t`, so a plain
    # `x = x / 2` stored a double into the int64_t local and a `return n / 2`
    # joined an int64_t return slot — while the emitter's `_lower_binary_tail`
    # answered double. The rule is now shared (`gimple_ctypes._true_div_cotype`),
    # so the estimator and the emitter cannot drift.
    test_gimple_matches_cpython("gimple_true_division_widens_a_plain_int_local", """\
def main():
    x = 9
    x = x / 2
    print(x)
main()
""")

    test_gimple_matches_cpython("gimple_true_division_widens_a_return_expression", """\
def half(n):
    return n / 2

def main():
    print(half(9))
main()
""")

    # The RETURN slot: by the `return` the local is ALREADY double — the
    # augmented-assignment join above, and `x * 0.5` for the second — so the
    # only thing that can cast it back into the int64_t return conversion is
    # a stale estimate: `_infer_return_type` re-estimated the name before the
    # local table existed (pass 2a runs before `_infer_local_var_types`), and
    # a bare identifier answered its int64_t default. Passing the FunctionDef
    # lets it merge the body's local table instead.
    test_gimple_matches_cpython("gimple_true_division_widens_an_augmented_return_slot", """\
def f():
    x = 9
    x /= 2
    return x

def main():
    print(f())
main()
""")

    test_gimple_matches_cpython("gimple_true_division_widens_a_return_slot_local", """\
def f():
    x = 3.0
    y = x * 0.5
    return y

def main():
    print(f())
main()
""")

    # The control that must NOT be widened: a PythonObject operand keeps its
    # int64_t word of double bits — `_lower_binary_tail`'s box arm answers
    # before the true-division gate, so `_true_div_cotype` refuses a box
    # operand and the estimator says int64_t too. `4614838538166547251` is
    # 3.4's double bits printed as that word. CPython cannot run the source,
    # so this pins the emitted value directly rather than matching it.
    test_gimple_stdout("gimple_python_object_division_keeps_its_box", """\
def main():
    a = PythonObject(34)
    b = PythonObject(10)
    c = a / b
    print(c)
main()
""", "4614838538166547251\n", filename='true_div_box.py')

    test_gimple_matches_cpython("gimple_float_truthiness_is_not_its_integer_part", """\
def f():
    x = 0.0001
    if x:
        print("tiny")
    y = 0.5
    while y:
        print("once")
        y = 0.0
    print(bool(0.0001), bool(0.0))

if 0.5:
    print("module truthy")
else:
    print("module falsy")

f()
""")

    # A module-level `if` on a folded NON-NUMERIC constant used to take the
    # else arm: `eval_const_bool` converted only a folded bool/int/float to a
    # truth value, so a folded str/list/dict fell through to None and
    # `eval_const_bool_state` reported CONST_FALSE (the tri-state cannot
    # distinguish "fold failed" from "false"). `module_gen` then resolved the
    # statement to its else arm, deleting the then-arm before emission.
    # CPython's truthiness is the oracle: a non-empty string/list/dict is
    # true, the empty form false.
    test_gimple_matches_cpython("gimple_module_constant_container_condition", """\
def main():
    print("ran")

if "x":
    print("str yes")
else:
    print("str no")

if [1]:
    print("list yes")
else:
    print("list no")

if {1: 2}:
    print("dict yes")
else:
    print("dict no")

if "":
    print("empty str yes")
else:
    print("empty str no")

if []:
    print("empty list yes")
else:
    print("empty list no")

if {}:
    print("empty dict yes")
else:
    print("empty dict no")

main()
""")

    # `not` folds through the SAME truthiness rule. `eval_const`'s UnaryOp
    # `not` arm accepted only bool/int operands, so a folded string/list/
    # tuple/dict answered None, and `eval_const_bool_state` read that as
    # CONST_FALSE: a module-level `if not "":` / `if not []:` took its else
    # arm. The non-empty rows are the control — they printed the right arm
    # before only because "not a number, so false" coincided with the
    # correct answer — and the double `not` pins that the fold composes
    # rather than just widening the accepted type.
    test_gimple_matches_cpython("gimple_module_constant_not_condition", """\
def main():
    pass

if not "":
    print("empty str true")
else:
    print("empty str false")

if not "x":
    print("str true")
else:
    print("str false")

if not []:
    print("empty list true")
else:
    print("empty list false")

if not [0]:
    print("list true")
else:
    print("list false")

if not ():
    print("empty tuple true")
else:
    print("empty tuple false")

if not (0,):
    print("tuple true")
else:
    print("tuple false")

if not {}:
    print("empty dict true")
else:
    print("empty dict false")

if not {1: 2}:
    print("dict true")
else:
    print("dict false")

if not 0:
    print("zero true")
else:
    print("zero false")

if not 0.5:
    print("float true")
else:
    print("float false")

if not not "x":
    print("double not true")
else:
    print("double not false")
""")

    # A float operand makes an expression float-VALUED, and no integer
    # folder can answer those, so `eval_const`'s unary sign arm (bool/int
    # only) and its arithmetic arm (both operands bool/int) declined every
    # such condition. `eval_const_bool_state` reads a declined fold as
    # CONST_FALSE, so a module-level `if -0.5:`, `if 1.5 * 2:` and even
    # `if not -0.0:` took the else arm and lost their then-arm before
    # emission. The zero rows are the control: they printed the right arm
    # before only because "declined, so false" coincided with the answer.
    test_gimple_matches_cpython("gimple_module_constant_float_condition", """\
def main():
    pass

if -0.5:
    print("neg float truthy")
else:
    print("neg float falsy")

if +0.5:
    print("pos float truthy")
else:
    print("pos float falsy")

if -0.0:
    print("neg zero truthy")
else:
    print("neg zero falsy")

if not -0.0:
    print("not neg zero truthy")
else:
    print("not neg zero falsy")

if 1.5 * 2:
    print("product truthy")
else:
    print("product falsy")

if 1.5 - 1.5:
    print("zero difference truthy")
else:
    print("zero difference falsy")

if 3.0 / 2:
    print("quotient truthy")
else:
    print("quotient falsy")

if 2 ** 0.5:
    print("root truthy")
else:
    print("root falsy")

if 1.5 % 1:
    print("remainder truthy")
else:
    print("remainder falsy")
""")

    # The root cause BEHIND the three cases above: `eval_const_bool_state`
    # answered CONST_FALSE both for "the fold produced a falsy value" and for
    # "the shape is foldable but the fold declined". `[1] + [2]` is foldable by
    # SHAPE (a BinaryOp of two foldable list literals) and the folder has no
    # list `+` arm, so its None was read as false and a module-level `if`
    # deleted its then-arm. Teaching the folder one more operator would leave
    # the class open; the condition now answers CONST_UNKNOWN and the backend
    # emits BOTH arms as a runtime branch, so CPython's answer is what runs.
    # The empty rows are the control (their empty result is falsy either way),
    # and the `x`/`x - 3` rows pin that a genuine non-constant condition still
    # resolves to a runtime branch instead of being pruned.
    test_gimple_matches_cpython(
        "gimple_module_constant_operator_fold_declined_condition", """\
def main():
    pass

if [1] + [2]:
    print("list-plus THEN")
else:
    print("list-plus ELSE")

if [1] + []:
    print("list-plus-empty THEN")
else:
    print("list-plus-empty ELSE")

if (1,) + (2,):
    print("tuple-plus THEN")
else:
    print("tuple-plus ELSE")

if (1,) * 2:
    print("tuple-mul THEN")
else:
    print("tuple-mul ELSE")

if "ab" * 2:
    print("str-mul THEN")
else:
    print("str-mul ELSE")

if {1: 2} | {3: 4}:
    print("dict-or THEN")
else:
    print("dict-or ELSE")

if {1: 2} | {}:
    print("dict-or-empty THEN")
else:
    print("dict-or-empty ELSE")

if [] + []:
    print("empty-list-plus THEN")
else:
    print("empty-list-plus ELSE")

if () * 2:
    print("empty-tuple-mul THEN")
else:
    print("empty-tuple-mul ELSE")

if "ab" * 0:
    print("empty-str-mul THEN")
else:
    print("empty-str-mul ELSE")

x = 0
if x:
    print("runtime THEN")
else:
    print("runtime ELSE")

if x - 3:
    print("runtime-diff THEN")
else:
    print("runtime-diff ELSE")

main()
""")

    # The decision the CONST_UNKNOWN change forces: a fold that RAISES at
    # compile time (`1 // 0`) is no longer reported FALSE. The build still
    # refuses to fold it (`fold_arith` answers None for a zero divisor), the
    # condition is now a runtime branch, and CPython's ZeroDivisionError is the
    # observable answer — so the program prints its first statement and then
    # exits non-zero naming the error, instead of silently printing the else
    # arm. Pinned by the runtime-error harness because `matches_cpython`
    # refuses a program whose oracle exits non-zero.
    test_gimple_runtime_error(
        "gimple_module_constant_division_by_zero_condition",
        """\
print("before")
if 1 // 0:
    print("div THEN")
else:
    print("div ELSE")
""", "ZeroDivisionError")

    # The `comptime if` spelling of the same decision, and the reason it has to
    # be a runtime branch rather than a silent else: `comptime` is not Python,
    # so there is no oracle for "which arm", but there is one for "the
    # condition raises" — and the old CONST_FALSE answer hid that entirely.
    test_gimple_runtime_error(
        "gimple_comptime_if_division_by_zero_condition",
        """\
def f():
    comptime if 1 // 0:
        print("ct div THEN")
    else:
        print("ct div ELSE")
    return 0

def main():
    print("before")
    f()

main()
""", "ZeroDivisionError")

    # measured wrong independently of the rows above: a lambda that is
    # RETURNED as a value is lifted into its own C function taking a heap env
    # struct, so the captured `double` crosses a struct field, a `malloc`'d env
    # and a `mojo_bound_method_new` box on the way, and the lifted body's
    # result crosses an `int64_t` on the way back. Before, the store, the env
    # field declaration and the read all said `double` and the answer was still
    # 1.0/2.0 — two different wrong values, which is what an uninitialised
    # env looks like rather than a zeroed one.
    #
    # The three rows are the three ways the capture reaches the env: a local
    # (`n`), an ANNOTATED `float` PARAMETER (`k` — so this is not the
    # unannotated-parameter inference gap), and the INLINED shape as a control
    # that must not move (`m`, identical to `n` except the lambda is called in
    # the same statement list and never materialized).
    #
    # Two branches named this same program — the rows below it and the
    # materialized-lambda env family — and only one name survived, because
    # `CODEGEN_lambda_call_boundary_loses_the_return_type` was fixed. The name
    # those docs carried is the one kept.
    test_gimple_matches_cpython("gimple_materialized_lambda_keeps_a_double_capture", """\
def m():
    q = 2.5
    fn = lambda: q + 1
    return fn()

def n():
    q = 2.5
    fn = lambda: q + 1
    return fn

def k(p: float):
    fn = lambda: p * 2
    return fn()

print(m())
print(n()())
print(k(2.5))
""")

    # Same env, a capture that is NOT added to (so the lifted body returns the
    # captured value itself rather than arithmetic on it), and an `int`
    # capture as the control: an `int64_t` env field has always round-tripped,
    # so a regression that homogenised the env would show up here first.
    test_gimple_matches_cpython("gimple_materialized_lambda_capture_kinds_survive_the_call", """\
def n():
    q = 2.5
    fn = lambda: q
    return fn

def k(p: float):
    fn = lambda: p
    return fn

def i():
    q = 7
    fn = lambda: q + 1
    return fn

def s():
    q = 'ab'
    fn = lambda: q + '!'
    return fn

print(n()())
print(k(2.5)())
print(i()())
print(s()())
""")

    # A NESTED DEF is the same defect through a different door, and the one
    # this doc listed as still open. Its body is its own function with its own
    # `return`s, so return inference answers it exactly as it answers any other
    # function -- but nothing WAS asking, because the enclosing function's
    # signature is written before any nested def is emitted, and a call to
    # `inner` is an unknown callee until something says otherwise. So
    # `a1` inferred `int64_t` and the `char *` it returned printed as
    # 4378056936.
    #
    # Three capture kinds (string / dict / list) because the inference has to
    # see the CAPTURED local as a pointer, which is what
    # `_prebound_local_ctypes` does and what the nested def's own body needs;
    # two nesting levels because the nested def's return type is computed
    # through the same public entry point and so has to compose with itself;
    # and an `int` row that was already right and must stay right.
    test_gimple_matches_cpython("gimple_nested_def_return_type_is_inferred_from_its_own_returns", """\
def a1():
    p = 'mm'
    def inner():
        return p
    return inner()

def a2():
    d = {'k': 'v'}
    def inner():
        return d
    return inner()

def a3():
    L = [1, 2]
    def inner():
        return L
    return inner()

def a4():
    n = 5
    def inner():
        return n * 2
    return inner()

print(a1())
print(a2())
print(a3())
print(a4())
""")

    # Two levels, and the inner def captures a `double` from the OUTERMOST
    # body -- so the value has to survive both the inner return inference and
    # the middle one's, and `3` where CPython prints `3.5` is the truncation
    # this table exists to prevent.
    test_gimple_matches_cpython("gimple_nested_def_return_type_composes_through_two_levels", """\
def outer():
    q = 2.5
    def mid():
        def deep():
            return q + 1
        return deep()
    return mid()

def two():
    x = 5
    def g():
        def h():
            return x
        return h()
    return g()

print(outer())
print(two())
""")

    # The case the new table's docstring says it deliberately does NOT handle:
    # two MUTIVELY recursive nested defs, where neither can be typed from the
    # other's returns. Both stay at the `int64_t` default, which is what they
    # inferred before the table existed, so this is pinned as "unchanged"
    # rather than as correct -- what it protects is that the table does not
    # start FOLLOWING CALLS and recursing.
    test_gimple_execution("gimple_mutually_recursive_nested_defs_do_not_recurse_inference", """\
def outer_fn(n):
    if n == 0:
        return 0
    def inner_fn(k):
        return outer_fn(k - 1)
    return inner_fn(n)

print(outer_fn(3))
""", expected_return=0)

    test_gimple_runtime_error("gimple_iterating_a_non_container_raises", """\
def ident(x):
    return x

print(list(5))
""", "TypeError")

    test_gimple_runtime_error("gimple_all_of_a_non_container_raises", """\
print(all(5))
""", "TypeError")

    test_gimple_runtime_error("gimple_any_of_a_non_container_raises", """\
print(any(12345678))
""", "TypeError")

    test_gimple_runtime_error("gimple_enumerate_of_a_non_container_raises", """\
print(list(enumerate(7)))
""", "TypeError")

    test_gimple_runtime_error("gimple_str_join_of_a_non_container_raises", """\
print(",".join(3))
""", "TypeError")

    test_gimple_runtime_error("gimple_bytes_join_of_a_non_container_raises", """\
print(b"".join(9))
""", "TypeError")

    # ── `itertools.zip_longest`'s PADDED slot ──────────────────────────
    #
    # The fill a padded slot takes is the one value in this model with no
    # representation of its own, and the three cases below are the three ways
    # it used to produce a wrong answer instead of saying so. `zip_longest`
    # hands every slot the value AS GIVEN, and each slot here is a C local of
    # the sequence's own element type, so a value of one type in a slot of
    # another is not a conversion — it is the wrong bits read back through the
    # right type.
    #
    # The positive cases are here too and they are not the easy half: a
    # `fillvalue` that MATCHES its slot is emitted and is right, a fill the
    # loop can never select does not stop the program building, and the
    # fillvalue is evaluated ONCE. That last one used to be once PER SLOT —
    # `gen.lower_expr(fill_node)` sat inside the per-slot loop — so a
    # fillvalue with a side effect ran twice.
    test_gimple_build_refusal(
        "gimple_zip_longest_a_padded_float_slot_is_refused", """\
import itertools

def main():
    for a, b in itertools.zip_longest([1.5], ["q", "r"]):
        print(a, b)
    return 0

main()
""", "a padded `double` slot has no value that means `absent`")

    test_gimple_build_refusal(
        "gimple_zip_longest_a_string_fill_into_an_int_slot_is_refused", """\
import itertools

def main():
    for a, b in itertools.zip_longest([1], ["p", "q"], fillvalue="-"):
        print(a, b)
    return 0

main()
""", "`fillvalue` is char * and cannot fill an integer sequence")

    test_gimple_build_refusal(
        "gimple_zip_longest_a_float_fill_into_an_int_slot_is_refused", """\
import itertools

def main():
    for a, b in itertools.zip_longest([1, 2], [3], fillvalue=0.0):
        print(a, b)
    return 0

main()
""", "`fillvalue` is double and cannot fill an integer sequence")

    # A float `fillvalue` into a float slot: emitted, and CPython's answer. The
    # SECOND slot is a `char *` the fill can never reach (two elements, two
    # iterations), and naming the fillvalue in it anyway was a hard gcc error
    # rather than dead code — so this row is also what says an unreachable slot
    # stops mentioning the fill.
    test_gimple_matches_cpython("gimple_zip_longest_a_float_fill_fills_a_float_slot", """\
import itertools

def main():
    for a, b in itertools.zip_longest([1.5], ["q", "r"], fillvalue=9.0):
        print(a, b)
    return 0

main()
""")

    # The two sequences the same length, so NO slot is padded and a `fillvalue`
    # of a type neither slot can hold is never asked for: this has to keep
    # building and keep matching CPython. It is the row that stops the refusal
    # above from costing correct code — the refusal is about a fill that can
    # REACH a slot, and this fill reaches neither.
    test_gimple_matches_cpython("gimple_zip_longest_equal_lengths_ignore_the_fill", """\
import itertools

def main():
    for a, b in itertools.zip_longest([1.5, 2.5], ["q", "r"], fillvalue="-"):
        print(a, b)
    return 0

main()
""")

    # The doc's own program: a string fill into an INTEGER slot that is never
    # padded, plus a string slot that is. The first half is why the refusal
    # needs `_zip_longest_reaches` rather than a type check per slot.
    test_gimple_matches_cpython("gimple_zip_longest_a_fill_that_cannot_reach_still_builds", """\
import itertools

def main():
    for a, b in itertools.zip_longest([1, 2], ["p"], fillvalue="-"):
        print(a, b)
    return 0

main()
""")

    # The fillvalue evaluated ONCE, which CPython does and the per-slot
    # `gen.lower_expr(fill_node)` did not: two slots, two evaluations.
    test_gimple_matches_cpython("gimple_zip_longest_evaluates_the_fillvalue_once", """\
import itertools

_calls = 0

def f():
    global _calls
    _calls = _calls + 1
    return 7

def main():
    for a, b in itertools.zip_longest([1, 2], [3, 4], fillvalue=f()):
        print(a, b)
    print("fill calls =", _calls)
    return 0

main()
""")

    # A boxed handle that IS a container: `all`/`any` used to answer from a
    # stub that never looked at the value, so this was True whatever `x` was.
    test_gimple_stdout("gimple_all_any_of_a_boxed_container_reads_it", """\
def ident(x):
    return x

print(all(ident([1, 2])))
print(any(ident([0, 0])))
print(all(ident([])))
""", "True\nFalse\nTrue\n")

    test_gimple_matches_cpython("gimple_a_string_is_iterable_through_the_same_chokepoint", """\
def ident(x):
    return x

print(",".join(ident("a,b")))
print(list(ident("abc")))
print(any(ident("ab")))
print(all(ident("")))
""")

    # A plain string literal whose CONTENT both starts and ends with a quote
    # character lost its outer characters on the compiled path: the parser
    # strips a non-f/t literal's delimiters (so `"'x'"`'s value is the three
    # characters `'x'`), and `resolve_shared._decode_str_literal_text` then
    # stripped a MATCHING first/last quote pair off that already-stripped body.
    # The predicate is the parser's own `is_interpolated` flag now, so only an
    # f/t token (the one producer that keeps its prefix and quotes) strips.
    # The trailing rows are the guard that a body merely STARTING with a
    # prefix-like letter (`T`, `f`, `r`, `b`, `u`, `t`) is not read as a
    # prefixed token — the failure mode of guessing from the text, which is
    # what `_str_literal_interp_flag` exists to avoid.
    test_gimple_matches_cpython("gimple_string_literal_whose_content_is_quoted", """\
def main():
    print("'x'", len("'x'"))
    print("a'b'c", len("a'b'c"))
    print('say "hi"', len('say "hi"'))
    print("it's", len("it's"))
    print("", len(""))
    print("'''x'''", len("'''x'''"))
    print("'a'", len("'a'"))
    print('"x"', len('"x"'))
    print("The quick", len("The quick"))
    print("fox", len("fox"))
    print("rat", len("rat"))
    print("box", len("box"))
    print("tab", len("tab"))
    print("uber", len("uber"))
    print("Fern", len("Fern"))
    print("n={n}", len("n={n}"))
main()
""")

    test_gimple_stdout("gimple_list_sort_method_in_place", """\
def main():
    l = [3, 1, 2]
    l.sort()
    print(l)
    m = ['c', 'a', 'b']
    m.sort()
    print(m)
    n = [3, 1, 2]
    print(sorted(n))
main()
""", "[1, 2, 3]\n['a', 'b', 'c']\n[1, 2, 3]\n")

    # Every element kind the sort has to tell apart. A MojoList slot is a raw
    # int64_t, so a double is its IEEE bits and a str is a pointer: ordering
    # the slots as integers sorts floats by SIGN and strings by ADDRESS. The
    # kind byte the call site passes (gen._elem_of -> TypeLattice.slot_kind_byte)
    # is what makes each of these right. `bool` is an int subclass in Python,
    # so False sorts before True.
    test_gimple_stdout("gimple_list_sort_every_element_kind", """\
def main():
    f = [3.5, -1.25, 2.0]
    f.sort()
    print(f)
    b = [True, False, True]
    b.sort()
    print(b)
    d = ['b', 'a', 'c']
    d.sort()
    print(d)
    n = [[2], [1]]
    n.sort()
    print(n)
main()
""", "[-1.25, 2.0, 3.5]\n[False, True, True]\n['a', 'b', 'c']\n[[1], [2]]\n")

    # `key=` and `reverse=` on the METHOD, which used to be dropped on the
    # floor exactly as they were on `sorted()` before its own fix.
    test_gimple_stdout("gimple_list_sort_key_and_reverse", """\
def main():
    l = [1, 3, 2]
    l.sort(key=lambda v: -v)
    print(l)
    m = [1, 3, 2]
    m.sort(reverse=True)
    print(m)
    w = ['ccc', 'a', 'bb']
    w.sort(key=len)
    print(w)
main()
""", "[3, 2, 1]\n[3, 2, 1]\n['a', 'bb', 'ccc']\n")

    # A list of lists sorts ELEMENTWISE (Python's ordering, shorter first) —
    # the one total order a MojoList-of-MojoList has. Past
    # MOJO_SORT_MAX_DEPTH nesting the two compare equal rather than risking
    # unbounded recursion on a self-referential list.
    test_gimple_stdout("gimple_list_sort_nested_shorter_first", """\
def main():
    l = [[1, 2], [1], [1, 2, 3], []]
    l.sort()
    print(l)
main()
""", "[[], [1], [1, 2], [1, 2, 3]]\n")

    # `sorted()` must agree with CPython on BOTH halves of a `key=` ordering:
    # every element is mapped through the key ONCE, and the keys — not the
    # elements' raw int64_t slots — decide the order. The integer zero used to
    # print as `None` because a keyed sort dropped the result list's per-slot
    # kinds, and a zero slot with no kind row is the runtime's "boxed None"
    # guess.
    test_gimple_matches_cpython("gimple_sorted_key_order", """\
def main():
    words = ["pear", "Apple", "fig", "banana", ""]
    print(sorted(words, key=len))
    print(sorted(words, key=lambda w: w.lower()))
    nums = [3, -7, 2, 0, -1]
    print(sorted(nums, key=abs))
    print(sorted(nums, key=lambda n: -n))
main()
""")

    # A tuple is compared ELEMENT BY ELEMENT, and the sort is stable: the two
    # `al` pairs of the keyed sorts keep their input order. `sorted(pairs)`
    # used the generic int64 payload sort and ordered the tuple POINTERS, while
    # `.sort(key=lambda p: p[0])` compared the string key's ADDRESS.
    test_gimple_matches_cpython("gimple_sorted_tuple_order", """\
def main():
    pairs = [("bob", 3), ("al", 3), ("cy", 1), ("al", 0)]
    print(sorted(pairs))
    print(sorted(pairs, key=lambda p: p[1]))
    pairs.sort(key=lambda p: p[0])
    print(pairs)
main()
""")

    # The same two properties on the shapes the repros do not spell out: a
    # nested-list `sorted()` (elementwise, not by the inner list's address or
    # its LENGTH first) and a `key=` whose value is a DOUBLE (bit-pattern
    # ordering put every negative key after every positive one).
    test_gimple_matches_cpython("gimple_sorted_nested_and_double_key", """\
def main():
    print(sorted([[2], [1, 2], [1]]))
    xs = [0.9, 0.1, 0.5]
    print(sorted(xs, key=lambda x: x))
    nums = [-0.25, 0.75, 0.25]
    nums.sort(key=lambda x: x)
    print(nums)
    ys = [-1.5, 2.5, 0.5, -3.0]
    print(sorted(ys))
main()
""")

    # What Python REFUSES to sort must be refused here too, and loudly. The
    # silent no-op this replaced was indistinguishable from a sort that
    # happened to leave the list alone; a heterogeneous list's only correct
    # answer is the TypeError, so that is what this must be — verified by
    # stderr text because the compiled binary's exit code alone cannot tell a
    # TypeError from an unrelated failure (and the signal it replaced was
    # exit 0 with a wrong list).
    # A callable-valued parameter default naming an IMPORTED module's function
    # (`def probe(x, *, g=os.walk)`) has no address in this translation unit:
    # whether `os.walk` was compiled in at all is a property of the whole
    # import closure, not of the expression. The padded default was 0, so `g`
    # arrived as address 0 and the callee called through a null pointer:
    # SIGSEGV, exit 139, no output.
    #
    # Then it became a stub that printed a line and returned 0 — which stopped
    # the signal and made the answer WORSE, because 0 handed back from
    # `g(x)` is indistinguishable from a real 0 the function could have
    # returned: `probe('/r')` printed `0` where CPython prints a generator
    # object, and every number derived from it downstream was wrong with exit
    # 0. So the stub RAISES a catchable NotImplementedError naming the
    # callable, which is what `mojo_module_not_compiled` already does for a
    # method call on a bare-imported module this compile did not include —
    # the identical situation one level out.
    #
    # Both halves are asserted: the uncaught form (exit non-zero, name in the
    # message) and the CAUGHT one, because "catchable" is the property that
    # lets a program probe for the capability instead of dying, and a test
    # that only checked the crash could not tell a catchable raise from a
    # hard abort.
    test_gimple_runtime_error("gimple_imported_callable_default_raises", """\
def probe(x, *, g=os.getloadavg):
    return g(x)

def main():
    print(probe("."))
main()
""", "NotImplementedError: os.getloadavg is a callable that is not available in compiled mode")

    test_gimple_stdout("gimple_imported_callable_default_raise_is_catchable", """\
def probe(x, *, g=os.getloadavg):
    return g(x)

def main():
    try:
        r = probe(".")
    except NotImplementedError as e:
        print('NotImplementedError')
        print('os.getloadavg' in str(e))
    else:
        print('no exception')
main()
""", "NotImplementedError\nTrue\n")

    # The same default in a callee that NEVER CALLS the parameter must be
    # completely unaffected: the raise lives inside the stub, so it fires on a
    # call, not on a padding. Without this the fix would trade a crash for a
    # spurious exception in every program that merely mentions a callable
    # default.
    test_gimple_stdout("gimple_uncalled_imported_callable_default_is_silent", """\
def probe(x, *, g=os.getloadavg):
    return x

def main():
    print(probe("hello"))
main()
""", "hello\n")

    test_gimple_runtime_error("gimple_list_sort_mixed_types_is_a_typeerror", """\
def main():
    l = [1, 'a', 2.5]
    l.sort()
    print(l)
main()
""", "TypeError: list.sort()")

    # reverse=True composes with key= (the sort is by key, then flipped) —
    # sorting by -v descending puts the original order back.
    test_gimple_stdout("gimple_sorted_key_and_reverse", """\
print(sorted([1, 3, 2], key=lambda v: -v, reverse=True))
""", "[1, 2, 3]\n")

    # A named function as the key. Int elements first; the string-element
    # case below was once measured as a miscompile
    # (`sorted(["ccc","a","bb"], key=bylen)` -> ['bb','ccc','a'], an
    # unannotated parameter receiving the string bits) and is now correct, so
    # it is pinned rather than left as a comment about a gap that is gone.
    test_gimple_stdout("gimple_sorted_key_function", """\
def negate(x):
    return -x

print(sorted([1, 3, 2], key=negate))
""", "[3, 2, 1]\n")

    # A named key over STRING elements, with an unannotated parameter: the
    # shape that used to receive the string's bits in an `int64_t` slot.
    test_gimple_stdout("gimple_sorted_key_function_string_elements", """\
def bylen(s):
    return len(s)

print(sorted(["ccc", "a", "bb"], key=bylen))
""", "['a', 'bb', 'ccc']\n")

    # `items = iter(items)` rebinds an already-declared PARAMETER to a cursor
    # over itself (the first line of c_common/iterutil.py's peek_and_iter and
    # iter_many). Before, only a fresh local got the cursor, so `next(items)`
    # on the rebound parameter fell to the always-refused `next` extern.
    # `for` must resume where `next` stopped, and a 2-arg `next` must default.
    test_gimple_stdout("gimple_iter_rebinds_a_parameter_to_a_cursor", """\
def rest(items):
    items = iter(items)
    a = next(items)
    out = []
    for x in items:
        out.append(x * 10)
    return a, out

def twice(items):
    items = iter(items)
    a = next(items)
    b = next(items)
    return a + b

def dflt(items):
    items = iter(items)
    return next(items, -1)

print(rest([1, 2, 3]), twice([4, 5, 6]), dflt([]), dflt([9]))
""", "(1, [20, 30]) 9 -1 9\n")

    # A constructor stub lowers to int64_t 0. The iter() rebind guard must
    # not treat that scalar as a MojoList * cursor. (Stdlib-syntax gate fix,
    # commit 86f908c22; doc deleted when fixed.)
    test_gimple_execution("gimple_iter_does_not_rebind_scalar_to_cursor", """\
from collections import LinkedList
def go():
    var ll = LinkedList[Int]()
    var it = iter(ll)
    return 0
print(go())
""")

    # A FLAT list parameter whose call sites disagree on the element type
    # (ints, strings, floats; literal and bound-to-a-name). The contract is
    # unknown, so the loop reads each slot through mojo_list_get_boxed and the
    # CALLER records the kind of a string/float list it passes
    # (`_tag_mixed_list_call_args`). Before, the strings and the second list's
    # floats printed their addresses/bits, exit 0.
    test_gimple_stdout("gimple_mixed_kind_flat_list_param_loop", """\
def show(items):
    for it in items:
        print(it)

def go():
    a = ["p", "q"]
    show(a)
    b = [1.5, 2.5]
    show(b)

show([1, 2])
show(["a", "b"])
show([2.5])
go()
""", "1\n2\na\nb\n2.5\np\nq\n1.5\n2.5\n")

    # A name the module binds at module scope is not the builtin: `repr = mine`
    # then `repr(5)` used to lower as the builtin (printed `5`, CPython `<5>`).
    test_gimple_stdout("gimple_module_global_function_value_shadows_builtin", """\
def mine(x):
    return "<" + str(x) + ">"
repr = mine
def main():
    print(repr(5))
main()
""", "<5>\n")

    # ...and the same when the global is a BOUND METHOD (reprlib's
    # `repr = aRepr.repr`): the call must go through the bound-method path and
    # return the method's own type (a str, not its pointer's decimal).
    test_gimple_stdout("gimple_module_global_bound_method_shadows_builtin", """\
class Repr:
    def repr(self, x):
        return self.repr1(x, 2)
    def repr1(self, x, level):
        return "<" + str(x) + ">" * level

aRepr = Repr()
repr = aRepr.repr

def main():
    print(repr(5))
main()
""", "<5>>\n")

    # A module-scope bound method called from a function keeps its return type
    # (the call is emitted before `_toplevel` lowers the store).
    test_gimple_stdout("gimple_module_global_bound_method_call_keeps_return_type", """\
class R:
    def m(self, x):
        return "<" + str(x) + ">"
a = R()
rr = a.m
def main():
    print(rr(5))
    print(a.m(6))
main()
""", "<5>\n<6>\n")

    # `it = iter(<list>)` passed to another function: a C-local cursor cannot cross
    # the call, so `it` is a runtime list-iterator word that the callee's next()
    # and the caller's `for` both consume from the same position
    # (Lib/dis.py's `_parse_varint(iterator)`).
    test_gimple_stdout("gimple_list_iterator_crosses_a_call", """\
def pv(iterator):
    b = next(iterator)
    val = b & 63
    while b & 64:
        val <<= 6
        b = next(iterator)
        val |= b & 63
    return val

def take(it, d):
    return next(it, d)

def main():
    it = iter([1, 65, 3, 9, 7])
    print(pv(it))
    print(pv(it))
    print(pv(it))
    j = iter([1, 2, 3, 4, 5])
    print(take(j, -1))
    for x in j:
        print("rest", x)
    print(take(j, -1))
    k = iter([1])
    print(pv(k))
    try:
        pv(k)
    except StopIteration:
        print("stop")
main()
""", "1\n67\n9\n1\nrest 2\nrest 3\nrest 4\nrest 5\n-1\n1\nstop\n")

    # `d.pop(key, *args)` (weakref.WeakKeyDictionary.pop): the default is the first
    # spread element when present. The packed `*args` list used to be taken for the
    # DEFAULT VALUE and refused as a MojoList on an int-valued dict.
    test_gimple_stdout("gimple_dict_pop_with_spread_default", """\
class W:
    def __init__(self):
        self.data = {1: 10, 2: 20}
    def pop(self, key, *args):
        return self.data.pop(key, *args)
def main():
    w = W()
    print(w.pop(1))
    print(w.pop(5, 99))
    print(w.pop(2, 7))
    print(w.pop(2, 7))
main()
""", "10\n99\n20\n7\n")

    # A capturing nested function handed on AS A VALUE from inside another nested function:
    # its env used to be NULL, so the callee crashed on its first capture read.
    test_gimple_stdout("gimple_capturing_closure_value_passed_from_a_closure", """\
def outer(base, items):
    seen = {}
    gen_names = {"a": 1}
    def visit_call(node, env, callee):
        seen[node] = base + gen_names["a"]
    def visit_main(node, env):
        visit_call(node, env, None)
    def collect_from(src, visit, closure):
        for n in src:
            visit(n, None)
    def collect():
        collect_from(items, visit_main, False)
    collect()
    return len(seen) + base
print(outer(10, [1, 2, 3]))
""", "13\n")

    # Python-level frames (stage 1): `sys._getframe(n)`, `.f_back`, `.f_lineno`,
    # `.f_code.co_name`, in a module that says `_getframe`. A frame record is pushed per
    # function and popped by `return`, by falling off the end, and by an exception
    # unwinding past it. Module-level code is not a frame (CPython's `<module>`).
    test_gimple_stdout("gimple_sys_getframe_names_lines_and_callers", """\
import sys

def where():
    return sys._getframe(1).f_code.co_name + ":" + str(sys._getframe(1).f_lineno)

def boom(n):
    if n == 0:
        raise ValueError("x")
    return boom(n - 1)

def catcher():
    try:
        boom(3)
    except ValueError:
        pass
    return where()

def rec(n):
    if n == 0:
        return sys._getframe(0).f_back.f_code.co_name
    return rec(n - 1)

def branches(a):
    if a:
        return where()
    x = 2
    return where()

def inner():
    f = sys._getframe(0)
    print(f.f_code.co_name, f.f_lineno)
    g = sys._getframe(1)
    print(g.f_code.co_name, g.f_lineno)

def middle():
    x = 1
    inner()

def top():
    print(catcher())
    print(rec(3))
    print(branches(True), branches(False))
    middle()

top()
""", "catcher:16\nrec\nbranches:25 branches:27\ninner 31\nmiddle 37\n")

    # Tracebacks (frames stage 2): `e.__traceback__` walks tb_next from the frame that caught the
    # exception down to the one that raised it, each entry with the line it was executing at the
    # raise; a bare `raise` keeps the original traceback. `<module>` is a frame.
    # A generator's frame is live only while it RUNS: after a yield the
    # resumer sees its own frame again (the generator's frame stayed on the
    # shadow stack, so `sys._getframe()` in the consuming loop named the
    # generator, and the resumer's frame pop cancelled the wrong cleanup
    # record), and inside the body `f_code.co_name` is the source name, not
    # the lowered `__mgco_g_body`.
    test_gimple_stdout("gimple_generator_frame_is_live_only_while_running", """\
import sys

def g():
    f = sys._getframe()
    print("in", f.f_code.co_name, f.f_back.f_code.co_name)
    yield 1
    f = sys._getframe()
    print("in", f.f_code.co_name, f.f_back.f_code.co_name)
    yield 2

def caller():
    for x in g():
        print(x, sys._getframe().f_code.co_name, sys._getframe().f_back.f_code.co_name)

def main():
    caller()

main()
""", "in g caller\n1 caller main\nin g caller\n2 caller main\n")

    # A traceback read from an exception stays valid after many later raises:
    # the runtime frees a superseded frame snapshot only when no `__traceback__`
    # was read from it, so the frame kept here must still name its function.
    test_gimple_stdout("gimple_traceback_frame_survives_later_raises", """\
def keep():
    try:
        1/0
    except ZeroDivisionError as e:
        fr = e.__traceback__.tb_frame
    return fr

def main():
    f = keep()
    for i in range(1000):
        try:
            1/0
        except ZeroDivisionError:
            pass
    print(f.f_code.co_name)
""", "keep\n")

    # `frame.clear()`: an EXECUTING frame refuses (RuntimeError); a finished
    # one (a traceback frame kept past its function's return) clears. A frame
    # is an int64 word, so `.clear()` is recognised by where the receiver came
    # from (`sys._getframe`, `tb_frame`, `f_back`, a name bound to one).
    test_gimple_stdout("gimple_frame_clear_refuses_an_executing_frame", """\
import sys

def keep():
    try:
        1/0
    except ZeroDivisionError as e:
        fr = e.__traceback__.tb_frame
    try:
        fr.clear()
        print("cleared")
    except RuntimeError:
        print("executing")
    return fr

def after():
    f = keep()
    f.clear()
    print("finished frame clears")

def caller():
    try:
        sys._getframe(1).clear()
    except RuntimeError:
        print("caller executing")

def main():
    after()
    caller()

main()
""", "executing\nfinished frame clears\ncaller executing\n")

    # `gen.gi_frame` is the generator's frame object: it names the generator
    # (`f_code.co_name`) and `clear()` refuses a SUSPENDED one.
    test_gimple_stdout("gimple_generator_gi_frame_clear_refuses_suspended", """\
def g():
    yield 1
    yield 2

def main():
    gen = g()
    next(gen)
    f = gen.gi_frame
    print(f.f_code.co_name)
    try:
        f.clear()
        print("cleared")
    except RuntimeError:
        print("suspended refuses")
    print(next(gen))

main()
""", "g\nsuspended refuses\n2\n")

    # `frame.f_generator` is the generator the frame belongs to (None for a
    # plain function's frame), and `gi_frame` of an exhausted generator is None.
    test_gimple_stdout("gimple_frame_f_generator_and_exhausted_gi_frame", """\
import sys

def t1():
    frame = sys._getframe()
    return frame.f_generator

def t2():
    frame = sys._getframe()
    yield frame.f_generator
    frame = sys._getframe()
    yield frame.f_generator

def main():
    print(t1() is None)
    g = t2()
    a = next(g)
    b = next(g)
    print(a == g, b == g)
    for _ in g:
        pass
    print(g.gi_frame is None)

main()
""", "True\nTrue True\nTrue\n")

    # A nested bare-`yield` generator that holds `self` and a `nonlocal` is
    # still hoisted when its handle is only advanced with `next()` and asked
    # for `gi_frame` (test_frame.py's test_clear_generator): `gi_frame` never
    # reads the value slot and never hands the receiver out of the method.
    test_gimple_stdout("gimple_nested_generator_gi_frame_use_is_not_an_escape", """\
class T:
    def inner(self):
        print("inner")
    def test_clear_generator(self):
        endly = False
        def g():
            nonlocal endly
            try:
                yield
                self.inner()
            finally:
                endly = True
        gen = g()
        next(gen)
        print(1 if endly else 0)
        try:
            gen.gi_frame.clear()
            print("cleared")
        except RuntimeError:
            print("suspended refuses")
        print(1 if endly else 0)

def main():
    T().test_clear_generator()
""", "0\nsuspended refuses\n0\n")

    # A nested generator that assigns a name its enclosing function also
    # binds has its OWN local of that name (Python scoping), not a capture of
    # the outer one: the capture analysis only counted `var` declarations as
    # inner-local, so `f = 1` inside `g` aliased the outer `f`'s box and the
    # outer `f` printed 2 instead of 10.
    test_gimple_stdout("gimple_nested_generator_local_shadowing_an_outer_name", """\
def outer():
    f = 10
    n = 0
    def g():
        f = 1
        yield f + n
        f = 2
        yield f + n
    for x in g():
        print(x)
    print(f)

def main():
    outer()
""", "1\n2\n10\n", filename='shadow.py')

    # A STRING-valued local returned from a function with no return annotation
    # printed the string's ADDRESS as a number: `_prebound_local_ctypes` only
    # accepted literals/containers/struct constructors as pointer evidence, so
    # `return a` inferred int64_t for `a = d + "x"` (and str(), .strip(),
    # os.path.join, ...) while `return d + "x"` directly was right.
    test_gimple_stdout("gimple_string_local_returned_from_an_unannotated_function", """\
import os

def cat(d: str):
    a = d + "x"
    return a

def num(n: int):
    a = str(n)
    return a

def strip(d: str):
    a = d.strip()
    return a

def join(d: str, f: str):
    a = os.path.join(d, f)
    return a

def base(d: str):
    a = os.path.basename(d)
    return a

def absp(d: str):
    a = os.path.abspath(d)
    return a

def fstr(n: int):
    a = f"{n}x"
    return a

def main():
    print(cat("/t/a.c"))
    print(num(3))
    print(strip(" q "))
    print(join("/t", "abc.c"))
    print(base("/t/abc.c"))
    print(absp("/t/abc.c"))
    print(fstr(4))
""", "/t/a.cx\n3\nq\n/t/abc.c\nabc.c\n/t/abc.c\n4x\n", filename='strlocal.py')

    # `os.path.join(<word-typed attribute>, <str expression>)` took the
    # word-ABI join, which passed `(int64_t)(intptr_t)tN` -- not a GIMPLE call
    # operand -- as the second argument: "invalid argument to gimple call".
    # `self.temp_dir` is a word because it starts None and is later bound from
    # a call; jit/arm64.py's `_compile_to_so` is the real instance.
    test_gimple_stdout("gimple_os_path_join_of_a_word_attribute_and_an_fstring", """\
import os

class J:
    def __init__(self):
        self.temp_dir = None
    def go(self, so_name: str) -> bool:
        if self.temp_dir is None:
            self.temp_dir = os.path.join("/t", "d")
        c_file = os.path.join(self.temp_dir, f"{so_name}.c")
        print(c_file)
        return len(c_file) > 0

def main():
    j = J()
    print(j.go("abc"))
main()
""", "/t/d/abc.c\nTrue\n", filename='joinword.py')

    # ROOT CAUSE (symptom: `os.path.join(self.attr, f"...")` dropped its first
    # operand when `self.attr` was None-initialised and later bound to a str):
    # `self.x = None` in `__init__` stored the shared None BOX into a field
    # whose other store is a reference, while the field's `is None` test
    # compared it with the NULL word (`mojo_box_word(None)` == 0). So the test
    # was False after the field was bound, and `os.path.join` then read the
    # box's bytes as a path. Stage 5c rule 1: a refs-only field stores None as
    # the NULL word. Both spellings below must agree with CPython.
    test_gimple_stdout("gimple_none_attribute_later_bound_to_str_literal", """\
class J:
    def __init__(self):
        self.name = None
    def go(self) -> bool:
        if self.name is None:
            self.name = "/t/d"
        print(self.name)
        print(self.name is None)
        return True

def main():
    j = J()
    print(j.go())
main()
""", "/t/d\nFalse\nTrue\n", filename='nonefield.py')

    test_gimple_stdout("gimple_none_field_identity_after_str_store_in_method", """\
class K:
    def __init__(self):
        self.tag = None
    def set_tag(self):
        self.tag = "t"

def main():
    k = K()
    print(k.tag is None)
    k.set_tag()
    print(k.tag, k.tag is None, k.tag is not None)
main()
""", "True\nt False True\n", filename='nonefield2.py')

    # The GENERAL form of the arm above: a field's references-only class can
    # come from a call RESULT, not only from a literal. `make` returns `str`,
    # so its C return type (`char *`) proves the store is a reference. This
    # went `unknown` before `value_class_of` read the callee's return type, so
    # the field kept the None box and `self.p is None` was False -- the same
    # wrong answer that made `os.path.join(self.attr, ...)` emit a control
    # byte.
    test_gimple_stdout("gimple_none_attribute_later_bound_from_str_call", """\
def make(a: str, b: str) -> str:
    return a + "/" + b

class J:
    def __init__(self):
        self.p = None
    def go(self) -> bool:
        if self.p is None:
            self.p = make("/t", "d")
        print(self.p)
        print(self.p is None)
        return True

def main():
    j = J()
    print(j.go())
main()
""", "/t/d\nFalse\nTrue\n", filename='callfield.py')

    # `os.path.normpath` / `abspath` / `realpath` are the other `os.path`
    # members `mojo.middle.exprtypes` types as `char *`; the references-only
    # arm must know them too, or a field bound from one keeps the None box.
    test_gimple_stdout("gimple_none_attribute_later_bound_from_normpath", """\
import os

class J:
    def __init__(self):
        self.p = None
    def go(self) -> bool:
        if self.p is None:
            self.p = os.path.normpath("/t/./d")
        print(self.p)
        print(self.p is None)
        return True

def main():
    j = J()
    print(j.go())
main()
""", "/t/d\nFalse\nTrue\n", filename='normpathfield.py')

    # An ANNOTATED parameter has no call-site observation (the annotation is
    # the representation decision), so a `self.<f> = <param>` store used to be
    # `unknown`: with `v: str` the field then stored the None BOX and
    # `self.name is None` was False after `__init__`.
    test_gimple_stdout("gimple_none_field_identity_after_param_store", """\
class K:
    def __init__(self):
        self.name = None
    def set_name(self, v: str):
        self.name = v

def main():
    k = K()
    print(k.name is None, k.name is not None)
    k.set_name("abc")
    print(k.name is None, k.name is not None)
main()
""", "True False\nFalse True\n", filename='paramstore.py')

    # The scalar half of the same annotation arm: `v: int` proves a scalar
    # store, so None beside it must be the BOX (rule 2), not the NULL word.
    test_gimple_stdout("gimple_none_field_identity_after_annotated_int_param", """\
class C:
    def __init__(self):
        self.n = None
    def set(self, v: int):
        self.n = v

def main():
    c = C()
    print(c.n is None)
    c.set(5)
    print(c.n, c.n is None)
main()
""", "True\n5 False\n", filename='intparam.py')

    # Unpacking `(list, list, dict)` returned by a call read each slot with
    # `mojo_list_get_boxed`, which boxed the list slots: `out` then pointed at a
    # box header and the first `for s in out` crashed (the self-hosted compiler
    # died in coro.lower this way). A container slot is its own word now.
    test_gimple_stdout("gimple_unpack_of_a_returned_list_list_dict_tuple", """\
def hoist(stmts: list):
    hoisted = []
    maps = {}
    for s in stmts:
        if len(s) > 1:
            hoisted.append(s + "!")
            maps[s] = len(s)
    return stmts, hoisted, maps

def main():
    out, nested, maps = hoist(["a", "bb", "ccc"])
    for s in out:
        print("out", s)
    for s in nested:
        print("nested", s)
    print(len(maps))
    print(out)
    print(nested)
    both = out + nested
    print(len(both))
main()
""", "out a\nout bb\nout ccc\nnested bb!\nnested ccc!\n2\n['a', 'bb', 'ccc']\n['bb!', 'ccc!']\n5\n", filename='lld.py')

    # Regression for list + list when both come from unpacking a call result
    # (dyn words / boxed slots) — must use mojo_add_words/list concat path.
    test_gimple_stdout("gimple_list_plus_on_unpacked_call_result", """\
def hoist(stmts: list):
    hoisted = []
    maps = {}
    for s in stmts:
        if len(s) > 1:
            hoisted.append(s + "!")
            maps[s] = len(s)
    return stmts, hoisted, maps

def main():
    out, nested, maps = hoist(["a", "bb", "ccc"])
    both = out + nested
    print(len(both))
    print(both)
main()
""", "5\n['a', 'bb', 'ccc', 'bb!', 'ccc!']\n", filename='lldplus.py')

    # A `+` result's kinds row derives a ROW-LESS side's slots from the slots
    # themselves with prior 'i' — never from the OTHER side's kind. The all-'i'
    # row invariant stores no row for an all-int list, so a real `None` beside
    # it records the row that resolves every 0 slot there; inheriting the
    # other side's kind was what labelled `[0]`'s 0 as 'n' and printed it as
    # `None`, and made a large int beside a float list print as a double
    # (`[0] + [1.5]` printed `[0.0, 1.5]`, `[100000] + [None]` printed
    # `[None, None]`). The string/container slots of a row-less side are
    # classified by value (registry / box kind), which is why `["a"] + [0]`
    # keeps both slots right. Values are CPython's, measured with
    # tools/pydiff.py before the fix.
    test_gimple_stdout("gimple_list_concat_rowless_side_keeps_zero_slots", """\
def main():
    print([0] + [None])
    print([0] + ["a"])
    print([0, 1] + [None])
    print(["a"] + [0])
    print([0] + [1.5])
    print([100000] + [None])
    print([2**70] + [None])
    print([0] + [None] + [0])
    print([None] + [0, 0])
main()
""", "[0, None]\n[0, 'a']\n[0, 1, None]\n['a', 0]\n[0, 1.5]\n"
      "[100000, None]\n[1180591620717411303424, None]\n"
      "[0, None, 0]\n[None, 0, 0]\n")

    # `StopIteration.value`: the generator's / coroutine's `return` value, the
    # argument of `raise StopIteration(x)`, None when there is none (it printed
    # None in every case).
    test_gimple_stdout("gimple_stopiteration_value", """\
def g():
    yield 1
    return 5

def h():
    yield 1

def k():
    yield 1
    return "done"

async def co():
    return 7

def run(it):
    for _ in range(2):
        try:
            next(it)
        except StopIteration as ex:
            print(ex.value)

def main():
    run(g())
    run(h())
    run(k())
    c = co()
    try:
        c.send(None)
    except StopIteration as ex:
        print(ex.value)
    try:
        raise StopIteration(9)
    except StopIteration as ex:
        print(ex.value)
    try:
        raise StopIteration
    except StopIteration as ex:
        print(ex.value)
""", "5\nNone\ndone\n7\n9\nNone\n")

    # `frame.f_locals` has no compiled representation yet: it is refused by name,
    # not read as an object attribute of an int64 frame word (garbage at exit 0).
    test_gimple_build_refusal("gimple_frame_f_locals_is_refused", """\
import sys

def f():
    x = 1
    return sys._getframe().f_locals

def main():
    print(f())
""", "frame attribute `f_locals` is not modelled")

    # `frame.f_trace` / `f_trace_lines` / `f_trace_opcodes` are plain settable frame
    # attributes: None / True / False by default, reading back what was stored.
    test_gimple_stdout("gimple_frame_f_trace_attributes_read_back", """\
import sys

def test(trace):
    if trace:
        sys._getframe(0).f_trace = True
    f = sys._getframe(0)
    print(f.f_trace_lines, f.f_trace_opcodes)
    f.f_trace_lines = False
    print(f.f_trace_lines)
    f.f_trace = 42
    print(f.f_trace == 42)

def main():
    test(False)
    test(True)
    print(sys._getframe(0).f_trace is None)
""", "True False\nFalse\nTrue\nTrue False\nFalse\nTrue\nTrue\n")

    # `f_trace_lines` / `f_trace_opcodes` accept only a bool: a non-bool store raises TypeError
    # (CPython: "attribute value type must be bool") and stores nothing.
    test_gimple_stdout("gimple_frame_f_trace_lines_requires_bool", """\
import sys

def test():
    f = sys._getframe(0)
    try:
        f.f_trace_lines = 1
        print("stored")
    except TypeError as e:
        print("TypeError")
    f.f_trace_lines = False
    print(f.f_trace_lines)
    f.f_trace_opcodes = 2 > 1
    print(f.f_trace_opcodes)

def main():
    test()
""", "TypeError\nFalse\nTrue\n")

    # `del frame.f_trace` clears the hook back to None; `del frame.f_trace_lines` is a TypeError
    # and `del frame.f_trace_opcodes` an AttributeError (CPython 3.15), and neither deletes.
    test_gimple_stdout("gimple_frame_del_trace_attributes", """\
import sys

def test():
    f = sys._getframe(0)
    f.f_trace = 42
    del f.f_trace
    print(f.f_trace is None)
    try:
        del f.f_trace_lines
        print("deleted")
    except TypeError:
        print("TypeError")
    try:
        del f.f_trace_opcodes
        print("deleted")
    except AttributeError:
        print("AttributeError")
    print(f.f_trace_lines, f.f_trace_opcodes)

def main():
    test()
""", "True\nTypeError\nAttributeError\nTrue False\n")

    test_gimple_stdout("gimple_traceback_chain_names_and_lines", """\
import sys

def leaf(n):
    if n == 0:
        raise KeyError("k")
    leaf(n - 1)

def mid():
    try:
        leaf(2)
    except KeyError as e:
        tb = e.__traceback__
        names = []
        while tb is not None:
            names.append(tb.tb_frame.f_code.co_name + ":" + str(tb.tb_lineno))
            tb = tb.tb_next
        print(names)
        raise

def top():
    try:
        mid()
    except KeyError as e:
        tb = e.__traceback__
        names = []
        while tb is not None:
            names.append(tb.tb_frame.f_code.co_name + ":" + str(tb.tb_lineno))
            tb = tb.tb_next
        print(names)
        fb = e.__traceback__.tb_frame.f_back
        print(fb.f_code.co_name if fb is not None else None)

top()
print(sys._getframe(0).f_code.co_name, sys._getframe(0).f_lineno)
""", "['mid:10', 'leaf:6', 'leaf:6', 'leaf:5']\n['top:22', 'mid:10', 'leaf:6', 'leaf:6', 'leaf:5']\n<module>\n<module> 34\n")

    # `for d, e in f(xs):` where `f` is a callable PARAMETER or a loop variable over a list of
    # generator functions: dispatched through mojo_dyn_call and drained, the tuple targets read
    # boxed so a None / a string beside an int keep their kinds. The generators record the
    # per-slot kinds of the tuple they yield. (This used to print mojo_unsupported_iter and run the
    # body zero times.)
    test_gimple_stdout("gimple_for_over_a_call_through_a_function_value", """\
def ga(xs):
    for x in xs:
        yield x, None
def gb(xs):
    for x in xs:
        if x > 1:
            yield x, "big"
def run(f, xs):
    for d, e in f(xs):
        print(d, e)
def run2(fs, xs):
    for f in fs:
        for d, e in f(xs):
            print(d, e)
run(ga, [1, 2])
run(gb, [1, 2, 3])
run2([ga, gb], [1, 2])
""", "1 None\n2 None\n2 big\n3 big\n1 None\n2 None\n2 big\n")

    # A module name bound once by a constant decides a top-level `if` at build
    # time; one bound again in a loop, a branch, a `try` or a function does not.
    test_gimple_stdout("toplevel_if_on_a_rebound_name", """\
n = 0
while n < 2:
    n += 1
if n:
    print("while", n)
if not n:
    print("wrong: while")
f = 0
for i in range(3):
    f = i
if f:
    print("for", f)
b = False
if n > 1:
    b = True
if b:
    print("branch")
else:
    print("wrong: branch")
t = 0
try:
    t = 4
finally:
    pass
if t:
    print("try", t)
g = 0
def up():
    global g
    g = 3
up()
if g:
    print("global", g)
a = n
if a:
    print("alias", a)
once = 0
if once:
    print("wrong: once")
else:
    print("once")
""", "while 2\nfor 2\nbranch\ntry 4\nglobal 3\nalias 2\nonce\n")

    # The `else` clause of a loop (runs when the loop ends without a `break`) used to be dropped by
    # every loop lowering. Desugared to a flag + loop + `if flag:`; a `break` in a nested loop's own
    # `else` belongs to the OUTER loop, and `else: continue` / `break` pairs (itertools-style
    # nested-break idiom) behave.
    test_gimple_stdout("gimple_loop_else_clauses", """\
def a(ys):
    for b in ys:
        print(b)
    else:
        print("else-a")
def b2(ys):
    for b in ys:
        if b == 9:
            break
    else:
        print("else-b")
def c(ys, zs):
    for q in zs:
        for b in ys:
            print(q, b)
        else:
            print("else-c", q)
def d(xs, ys):
    for a in xs:
        for b in ys:
            print(a, b)
        else:
            continue
        break
def e(n):
    i = 0
    while i < n:
        i += 1
        if i == 7:
            break
    else:
        print("while-else", i)
def f(n):
    for i in range(n):
        if i == 3:
            break
    else:
        print("range-else")
def g(xs, ys):
    for a in xs:
        for b in ys:
            pass
        else:
            break
    print("g done")
a([1]); a([])
b2([1]); b2([9])
c([1], [0, 5])
d([1, 2], [3, 4])
e(3); e(10)
f(2); f(5)
g([1, 2], [3])
""", '1\nelse-a\nelse-a\nelse-b\n0 1\nelse-c 0\n5 1\nelse-c 5\n1 3\n1 4\n2 3\n2 4\nwhile-else 3\nrange-else\ng done\n')

    # A callable chain as `itertools`/c-analyzer's `check_all` writes it: a generator that loops over
    # `check(analysis)` for each callable in `checks or ()` and re-yields the (data, failure) pair,
    # with the `for ... else: continue` / `break` fail-fast idiom.
    test_gimple_stdout("gimple_check_all_idiom", """\
def check_a(analysis):
    for x in analysis:
        yield x, None

def check_b(analysis):
    for x in analysis:
        if x > 1:
            yield x, "big"

def check_all(analysis, checks, failfast=False):
    for check in checks or ():
        for data, failure in check(analysis):
            if failure is None:
                continue
            yield data, failure
            if failfast:
                yield None, None
                break
        else:
            continue
        break

for d, f in check_all([1, 2, 3], [check_a, check_b]):
    print(d, f)
for d, f in check_all([1, 2, 3], [check_a, check_b], True):
    print(d, f)
""", '2 big\n3 big\n2 big\nNone None\n')

    # `case A | B | C:` in a Python source is an OR-PATTERN (PEP 634); the lowering refused it (and read
    # `case 1 | 2` as the number 3 elsewhere). The alternatives are flattened into the comma list the
    # arm chain already tests one block at a time.
    test_gimple_stdout("gimple_match_or_pattern", """\
import enum

class Fmt(enum.IntEnum):
    VALUE = 1
    FORWARDREF = 2
    STRING = 3
    OTHER = 4

def name(f):
    match f:
        case Fmt.VALUE | Fmt.FORWARDREF | Fmt.STRING:
            return "one-of-three"
        case Fmt.OTHER:
            return "other"
        case _:
            return "none"

def num(n):
    match n:
        case 1 | 2:
            return "small"
        case 3 | 4 | 5:
            return "mid"
        case _:
            return "big"

print(name(Fmt.VALUE), name(Fmt.STRING), name(Fmt.OTHER), name(9))
print(num(1), num(2), num(4), num(7), num(10))
""", 'one-of-three one-of-three other none\nsmall small mid big big\n')

    # A function whose only `return`s are inside `match` arms was typed from NO return statement and
    # handed back 0 for a string.
    test_gimple_stdout("gimple_return_type_through_match_arms", """\
def num(n):
    match n:
        case 1:
            return "small"
        case 3:
            return "mid"
        case _:
            return "big"
print(num(1), num(3), num(10))
""", 'small mid big\n')

    # String site FIRST, int site second (an int list records no contract, so
    # it used to be invisible as a disagreeing call site).
    test_gimple_stdout("gimple_mixed_kind_flat_list_param_str_first", """\
def show(items):
    for it in items:
        print(it)

show(["a", "b"])
show([1, 2])
""", "a\nb\n1\n2\n")

    # A string key is compared as a string, not as the address in its int64_t
    # slot (which would order by ADDRESS): the runtime picks the comparison
    # with mojo_boxed_is_str, since a lambda's declared return type is
    # int64_t whatever it returns and the codegen cannot tell.
    test_gimple_stdout("gimple_sorted_string_key", """\
print(sorted(["bb", "a", "ccc"], key=lambda s: s))
""", "['a', 'bb', 'ccc']\n")

    # The test above only catches a broken mojo_boxed_is_str BY LUCK: the
    # three literals it uses sit in a merged .rodata section at ...644,
    # ...647, ...649 — i.e. ALREADY ASCENDING BY ADDRESS — so comparing the
    # keys as raw int64_t pointers instead of strings reproduces the input
    # order, and the assertion only trips because the input is already
    # sorted. Any other input would pass silently while being sorted by
    # memory address. This one emits the same three literal CONTENTS in
    # the opposite order, so the .rodata addresses DESCEND while the
    # strings must still sort ascending — a regressed discriminator can no
    # longer pass by coincidence, and the keyless form is pinned alongside
    # it because it shares the same recovery path.
    test_gimple_stdout("gimple_sorted_string_key_not_in_address_order", """\
print(sorted(["ccc", "a", "bb"], key=lambda s: s))
print(sorted(["ccc", "a", "bb"]))
""", "['a', 'bb', 'ccc']\n['a', 'bb', 'ccc']\n")

    # A guard rather than a fails-before regression: runtime-BUILT strings
    # are heap-allocated, so they are 8-byte aligned and malloc_size() >= 8,
    # and therefore satisfied even the over-strict predicate that used to
    # reject literals. Pinned anyway, because "literal and heap string are
    # BOTH strings" is the invariant the discriminator actually has to
    # hold, and this is the half that a future tightening could break
    # silently. A runtime that recognises only one of the two shapes is
    # the bug both this and the two cases above exist to catch.
    test_gimple_stdout("gimple_sorted_string_key_runtime_built", """\
def k3(x):
    return x + "!"

names = ["ccc", "a", "bb"]
print(sorted(names, key=lambda s: k3(s)))
print(sorted(names, key=lambda s: s + "!"))
""", "['a', 'bb', 'ccc']\n['a', 'bb', 'ccc']\n")

    # The MODULE-LEVEL spelling of the same list, which is where
    # `gimple_sorted_string_key_runtime_built` above was red. A module-level
    # container is stored in the globals struct as a BOXED `int64_t`, so at
    # the read its C type is `int64_t` and its real kind lives in
    # `_actual_types` — and every `sorted` dispatch asked the C type, so all
    # three forms took the generic int64-slot path. A LOCAL list of the same
    # contents works, which is what made this read as a bug about lambdas.
    #
    #   sorted(names)            ordered the strings by ADDRESS (non-
    #                            deterministic across runs; here the input
    #                            order, because the literals descend)
    #   sorted(names, key=k3(s)) each key was `mojo_str_from_int(<address>)
    #                            + "!"`, so the DECIMAL of each address
    #                            decided the order and the answer was the
    #                            input order — the symptom the bug doc filed
    #   sorted(words, key=len)   SEGFAULTED (exit -11): the key loop read a
    #                            list that was never materialized
    #
    # See CODEGEN_sorted_key_of_runtime_built_strings_sorts_by_address.
    test_gimple_stdout("gimple_sorted_module_level_string_list", """\
words = ["pear", "fig", "apple"]
print(sorted(words, key=len))
print(sorted(words))
""", "['fig', 'pear', 'apple']\n['apple', 'fig', 'pear']\n")

    # ── MojoSet rehash: the `tag == 2` (bytes) domain ────────────────────
    # `_set_grow`'s replay had a `tag == 0` branch and a `tag == 1` branch
    # and NO `tag == 2` branch, so every BYTES element in a set was
    # discarded by the rehash — and its `val_s` leaked, because the free
    # lived in the tag-1 branch. `mojo_set_init` starts `cap` at 8 and
    # grows when `used * 2 >= cap`, so the first grow is the FOURTH insert
    # and every bytes set of 4+ elements silently lost all but the element
    # that triggered the grow:
    #
    #     s = {b'a', b'b', b'c', b'd', b'e'}
    #     print(len(s))          ->  1        (expected 5)
    #
    # A silent wrong answer, not a crash: the set is still a valid set
    # afterwards, so nothing else reports it. Only the compiled path is
    # affected — the interpreter's set is CPython's.
    #
    # The other two element domains are pinned alongside it because the
    # same replay previously probed every key TWICE (once inside the public
    # adder, once more to recover the index the adder had already found)
    # and strdup'd + freed every string entry for a net no-op. Both were
    # removed by the same rewrite and both are silent if they regress.
    test_gimple_stdout("gimple_set_bytes_survive_rehash", """\
s = {b'a', b'b', b'c', b'd', b'e'}
print(len(s), b'e' in s, b'a' in s, b'c' in s)
""", "5 True True True\n")

    test_gimple_stdout("gimple_set_bytes_many_rehashes", """\
s = set()
for i in range(30):
    s.add(b'k' + str(i).encode())
print(len(s), b'k0' in s, b'k29' in s)
""", "30 True True\n")

    # ── A set COMPREHENSION over bytes lost every element ────────────────
    # Same tag-2 (bytes) domain as the rehash case above, but on the two
    # codegen paths a comprehension owns — and both were wrong in a way that
    # is only visible once you look at what the result CONTAINS:
    #
    #   1. `_compr_set_loop` chose the loop-variable read by asking only
    #      "is this a str set?" and otherwise took `mojo_set_iter_val_int`,
    #      which has no bytes arm and returns a tag-2 slot's `val_i` — 0 by
    #      construction. Every bytes element was read as the int 0.
    #   2. `_gen_compr_append`'s set arm had str / unknown-word / else, so a
    #      bytes element fell through to `mojo_set_add_int` with its POINTER
    #      bits: `{x for x in [b'k', b'z']}` was a valid two-element set OF
    #      INTS, and `b'k' in <it>` then answered False.
    #
    # Measured before the fix (compiled path; the interpreter was right):
    # the `{b'k', b'z'}` probe printed `0 1 0` where CPython prints `1 2 1`,
    # and a 21-element add-built bytes set reported `b'k7' in g` True while
    # `{x for x in g if x == b'k7'}` was EMPTY. Both halves are asserted,
    # plus the multi-clause form, which merges through `mojo_set_update`
    # (the runtime's tag branches had the identical omission).
    #
    # Only single-element or length/membership output: a multi-element set's
    # ITERATION order is CPython-hash-dependent, so printing it whole would
    # pin CPython's hash seed rather than the compiler's answer.
    test_gimple_matches_cpython("gimple_bytes_set_comprehension_keeps_its_elements", """\
def main():
    g = {b'k', b'z'}
    keep = {x for x in g if x == b'k'}
    print(len(keep))
    for x in keep:
        print(x)
    every = {x for x in g}
    print(len(every), b'k' in every, b'z' in every, b'q' in every)
    lst = [b'a', b'b', b'a']
    from_list = {x for x in lst}
    print(len(from_list), b'a' in from_list, b'b' in from_list, b'c' in from_list)
    multi = {x for x in g for y in [1, 2]}
    print(len(multi), b'k' in multi, b'z' in multi)
    big = set()
    for i in range(21):
        big.add(b'k' + str(i).encode())
    hit = {x for x in big if x == b'k7'}
    print(len(hit))
    for x in hit:
        print(x)
main()
""")

    # The runtime half of the same domain: every operation that copies
    # elements out of one set into another had its own hand-written tag
    # branches and knew only 0/1 (+3 after None got its tag), so a bytes
    # element was silently DROPPED. `s.copy()` and `a | b` returned sets
    # missing them; `a & b` / `a - b` could not report a bytes element that
    # was present. One shared `_set_add_entry` now carries every domain, and
    # `mojo_set_update` (which the multi-clause comprehension above uses, and
    # `|=` too) goes through it as well. The multi-element repr is deliberately
    # not printed here for the iteration-order reason above.
    test_gimple_matches_cpython("gimple_bytes_set_ops_keep_their_elements", """\
def main():
    a = {b'k', b'z'}
    b = {b'z', b'q'}
    c = a.copy()
    print(len(c), b'k' in c, b'z' in c, b'q' in c)
    u = a | b
    print(len(u), b'k' in u, b'z' in u, b'q' in u, b'n' in u)
    i = a & b
    print(len(i), b'k' in i, b'z' in i, b'q' in i)
    d = a - b
    print(len(d), b'k' in d, b'z' in d, b'q' in d)
    e = set()
    e |= a
    print(len(e), b'k' in e, b'z' in e)
main()
""")

    # `c in ["a", "c"]` for a one-character `char *` taken from a string: a
    # list-of-strings literal deliberately carries NO per-slot kinds row
    # (`_literal_needs_kinds` -- the generic walker already names those
    # slots), and `mojo_list_contains_str`'s non-string-slot guard read
    # `mojo_list_slot_kind`'s 'i' fallback as "this slot is an int". Every
    # slot was skipped, so the membership test answered False for every
    # character and the branch never ran (CPython prints a, c, a, c). The
    # second half is the same question against a list BUILT by append, which
    # is also undescribed: a fix that only tagged string LITERALS with kinds
    # would pass the first half and still answer False here.
    test_gimple_matches_cpython("gimple_str_in_list_of_string_literals", """\
def main():
    seen = ""
    for c in "abcabc":
        if c in ["a", "c"]:
            print(c)
            seen += c
    print("seen=" + seen)

    built = []
    built.append("a")
    built.append("c")
    print("a" in built, "b" in built, "c" in built)
main()
""")

    # An INT needle over a list whose elements are `char *` (a str list, or a
    # kind-mixed literal) was cast to `char *` and handed to
    # mojo_list_contains_str, which strcmp'd the integer's value as a pointer:
    # `1 in ["a", 1]` was a SIGSEGV with no output. Each slot is compared in
    # its own domain instead, so membership is defined per element as Python
    # defines it. The `None` cases are the ones a naive word comparison gets
    # wrong (a None slot is the NULL word, which is 0), and `not in` must
    # negate the answer of the mixed branch, not return it raw.
    test_gimple_matches_cpython("gimple_int_in_mixed_str_int_list", """\
def main():
    print(1 in ["a", 1], 1 in ["a"], 0 in ["a", None])
    print(0 in [None, "a", 0], None in ["a", None], None in ["a"])
    print(None in [0, 1], None in [1, None], 0 in [1, None])
    print(1 not in ["a", 1], 3 not in ["a", 1], True in ["a", 1])
    print(2 in [1, 2.0], True in [1.0, "a"], 2 in ["a", 2.5])
    names = ["ccc", "a", "bb"]
    print(1 in names, 0 in names, "a" in names)
    built = ["a"]
    built.append(1)
    print(1 in built, 2 in built, "a" in built)
    t = (None, "x")
    print(None in t, "x" in t, 1 in t)
    print('a' not in [b'a', b'b'], b'a' not in [b'a'], b'a' in [b'a'])
main()
""")

    # A FLOAT needle over a str or kind-mixed list. The int-needle fix above
    # gave ints their own helper; a double needle still fell into the generic
    # str branch and passed a `double` to mojo_list_contains_str, a gcc error
    # (`2.5 in [2.5, "a"]` produced no binary). Membership is per-element `==`,
    # so an int slot matches only when it is exactly the needle's value, a
    # double slot matches by numeric equality, and str/None/bytes slots never
    # match a number. -0.0 == 0 and NaN equals nothing, as CPython says.
    test_gimple_matches_cpython("gimple_double_in_mixed_str_list", """\
def main():
    print(2.5 in [2.5, "a"], 2.0 in [2, "a"], 2.5 in ["a"])
    print(2.5 not in [2.5, "a"], 3.0 not in [2.5, "a"], 2.0 in ["a", 2])
    print(2.0 in [2, 2.0], -0.0 in [0, "a"], 0.0 in [None, "a"])
    print(1.5 in ["a", None, 1.5], 2.0 in [1, "a"], 2.5 in [2, "a"])
    mixed = ["a", 2.5, 3]
    print(2.5 in mixed, 2.0 in mixed, 3.0 in mixed, "a" in mixed)
main()
""")

    # `.append(<float>)` stored the double into the list's int64_t slot by C
    # conversion, so 2.5 became 2 and every later read saw the int. The
    # element is the double itself, recorded under the 'd' kind, for every
    # list the append can reach: a str list (the slot already holds str
    # pointers, which the kinds row must still describe as 'p'), an int list,
    # and an empty list. CPython is the oracle for the repr and the `in`.
    test_gimple_matches_cpython("gimple_append_float_keeps_double", """\
def main():
    built = ["a"]
    built.append(2.5)
    print(built)
    print(2.5 in built, 2.0 in built, "a" in built)
    xs = [1]
    xs.append(2.5)
    print(xs)
    print(2.5 in xs, 2.0 in xs, 1 in xs)
    empty = []
    empty.append(2.5)
    empty.append(1)
    print(empty)
    print(2.5 in empty)
main()
""")

    # str.encode() is BYTES, not a str. It was lowered as an identity stub
    # typed char*, so the value printed as the str and len() counted the
    # wrong thing for a non-ASCII string (2 for "héllo" was not 6, the
    # 'é' is two UTF-8 bytes). CPython is the oracle: the bytes repr, the
    # length, the equality against a bytes literal, the round trip, and the
    # type are all pinned, from a local, a module global, a function return,
    # and a chained expression, so each of the four type-inference paths
    # (lowering, resolve_shared pre-pass, chained quick-type, module global)
    # is exercised.
    test_gimple_matches_cpython("gimple_str_encode_is_bytes", """\
s = "abc"
b = s.encode()
print(b)
print(len(b), type(b) == bytes)
print(b == b'abc', s.encode().decode() == s)
GREETING = "héllo"
ENC = GREETING.encode()
print(ENC, len(ENC))

def pack(x):
    return x.encode()

p = pack("é")
print(p, len(p))
print(str(7).encode() + b'!')
print(len("héllo".encode()), "é".encode() == 'é'.encode())
""")

    # str.encode(codec) / bytes.decode(codec) honour the codec NAME. The
    # runtime used to ignore it: "é".encode("latin-1") gave the UTF-8 bytes
    # c3 a9 (CPython: e9), and ascii silently accepted what it must refuse.
    # An unencodable character is a UnicodeEncodeError (a ValueError), an
    # unknown codec a LookupError, and the codec spellings are CPython's own.
    test_gimple_matches_cpython("gimple_str_encode_codecs", """\
s = "héllo"
print(s.encode("latin-1"), len(s.encode("latin-1")))
print(s.encode("ISO-8859-1") == s.encode("latin1"))
print("abc".encode("US-ASCII"), "abc".encode("ascii") == b"abc")
print(s.encode("UTF_8") == s.encode("utf8"), len(s.encode("utf-8")))
try:
    print("é".encode("ascii"))
except UnicodeEncodeError:
    print("ascii refused")
try:
    print("中".encode("latin-1"))
except ValueError:
    print("latin-1 refused as ValueError")
try:
    "nope".encode("no-such-codec")
except LookupError:
    print("unknown codec is LookupError")
print(b"\\xe9".decode("latin-1") == "é", b"abc".decode("ascii"))
try:
    print(b"\\xe9".decode("ascii"))
except UnicodeDecodeError:
    print("ascii decode refused")
""")

    # Pinning regression for CODEGEN_str_encode_compiles_to_the_identity_char_ptr:
    # `str.encode()` must return bytes (MojoBytes*), not an identity char*.
    test_gimple_matches_cpython("gimple_str_encode_identity_fixed", """\
s = "abc"
b = s.encode()
print(b)
print(type(b) == bytes, len(b) == 3, b == b'abc')
""")

    test_gimple_matches_cpython("gimple_str_encode_errors_and_decode_remaining", """\
s = "é"
print(s.encode("ascii", "replace"))
print(s.encode("ascii", "ignore"))
print(b"\\xff".decode("ascii", "replace"))
try:
    b"\\xff\\xfe".decode("utf-8")
except UnicodeDecodeError:
    print("utf-8 decode refused malformed")
""")

    test_gimple_stdout("gimple_set_str_rehash_unchanged", """\
s = set()
for i in range(30):
    s.add('k' + str(i))
print(len(s), 'k0' in s, 'k29' in s)
""", "30 True True\n")

    test_gimple_stdout("gimple_set_int_rehash_unchanged", """\
s = set()
for i in range(30):
    s.add(i * 7)
print(len(s), 0 in s, 203 in s)
""", "30 True True\n")

    # All three tag domains in ONE set, so a replay that handled only some
    # of them — the shape the bug actually had — is caught even when each
    # domain survives on its own. 4 + 10 = 14 elements, so two rehashes.
    test_gimple_stdout("gimple_set_mixed_domains_rehash", """\
s = {1, 'a', b'b', 2}
for i in range(10):
    s.add(100 + i)
print(len(s), 1 in s, 'a' in s, b'b' in s, 105 in s)
""", "14 True True True True\n")

    # A container element keeps its real type for the key, so `t[0]` works —
    # binding it as int64_t emitted "conflicting types" from the lambda's
    # forward declaration.
    test_gimple_stdout("gimple_sorted_key_tuple_element", """\
print(sorted([(2, "b"), (1, "a")], key=lambda t: t[0]))
""", "[(1, 'a'), (2, 'b')]\n")

    # Keyless sorted is unchanged by all of the above.
    test_gimple_stdout("gimple_sorted_plain_unchanged", """\
print(sorted([3, 1, 2]))
print(sorted(["b", "a"]))
""", "[1, 2, 3]\n['a', 'b']\n")

    # ── Module-level globals assigned a CALL's result ──────────────────
    # The global's C type is inferred by a pre-pass that honored only
    # `char *` from the type estimator and defaulted every OTHER pointer to
    # int64_t, so the global was declared an integer and printing it showed
    # the container's ADDRESS. The value was always right; the declaration
    # was not. Three separate sites discarded the pointer, so all three
    # shapes are covered.
    test_gimple_stdout("gimple_global_from_builtin_call", """\
z = sorted([3, 1])
print(z)
""", "[1, 3]\n")

    test_gimple_stdout("gimple_global_from_enumerate_call", """\
z = enumerate([7, 8])
print(z)
""", "[(0, 7), (1, 8)]\n")

    # `range()` returned `void *`, so nothing downstream could attach an
    # element type and the leading 0 hit the repr's int-vs-pointer
    # heuristic and printed the None sentinel: `[None, 1, 2]`.
    test_gimple_stdout("gimple_global_from_range_call", """\
z = range(3)
print(z)
""", "[0, 1, 2]\n")

    # Container-returning METHODS took a third path, which hardcoded
    # int64_t instead of consulting the estimator at all.
    test_gimple_stdout("gimple_global_from_dict_method_call", """\
z = {"a": 1}.keys()
w = {"a": 1}.values()
print(z)
print(w)
""", "['a']\n[1]\n")

    test_gimple_stdout("gimple_global_from_str_method_call", """\
z = "a,b".split(",")
print(z)
""", "['a', 'b']\n")

    # ── map() / filter() ───────────────────────────────────────────────
    # The runtime's mojo_map/mojo_filter are IDENTITY STUBS (a char*
    # function pointer cannot call back into a GIMPLE-compiled body), so
    # `map` handed back the input list unchanged, `list(map(f, xs))` printed
    # the INPUT rather than the mapped values, and `for v in map(f, xs):`
    # iterated the wrong values. The per-element calls are now lowered in
    # the codegen, which is also what lets the result's element type be
    # known.
    test_gimple_stdout("gimple_map_value", """\
print(list(map(lambda v: v * 2, [1, 2])))
""", "[2, 4]\n")

    test_gimple_stdout("gimple_map_for_loop", """\
for v in map(lambda v: v + 1, [1, 2, 3]):
    print(v)
""", "2\n3\n4\n")

    # A builtin callee: the result elements are strings, and recording them
    # as int64_t printed the two string ADDRESSES as decimals.
    test_gimple_stdout("gimple_map_builtin_str", """\
print(list(map(str, [1, 2])))
""", "['1', '2']\n")

    test_gimple_stdout("gimple_filter_value", """\
print(list(filter(lambda v: v > 1, [1, 2, 3])))
""", "[2, 3]\n")

    # filter keeps the INPUT's elements: appending the predicate's verdict
    # instead made this `[1, 1]` (two truthy verdicts, both the value 1).
    test_gimple_stdout("gimple_filter_for_loop", """\
for v in filter(lambda v: v > 1, [1, 2, 3]):
    print(v)
""", "2\n3\n")

    # ── Booleans print as True/False ───────────────────────────────────
    # Every printed boolean went through the generic numeric path
    # (printf_fmt('_Bool') -> "%d"), so `print(True)` printed `1`. This is
    # not about any/all: a bare literal was wrong too.
    test_gimple_stdout("gimple_bool_literal_prints", """\
print(True)
print(False)
""", "True\nFalse\n")

    test_gimple_stdout("gimple_bool_comparison_prints", """\
print(1 == 1)
print(1 == 2)
""", "True\nFalse\n")

    # A bool local: its C type is the plain int a BoolLiteral lowers to, so
    # the static type alone cannot see it — the name is recorded instead.
    test_gimple_stdout("gimple_bool_local_prints", """\
b = True
print(b)
""", "True\n")

    # any/all/isinstance are C ints by design; only the static type knows
    # the value is a bool.
    test_gimple_stdout("gimple_bool_builtin_prints", """\
print(any([0, 1]))
print(all([1, 1]))
print(isinstance(1, int))
print(1 in [1, 2])
""", "True\nTrue\nTrue\nTrue\n")

    # A bool or None reaching an UNANNOTATED parameter keeps its kind across
    # the call. The parameter is the `int64_t` word, so the value has to be
    # tagged at the call site (a bool/None LITERAL passed for it, found by the
    # module-wide scan `callsite_tagged_literal_params`) and at the default
    # (`recursive=False` pads the bare 0). Before the fix `str()` of the
    # parameter printed `1` / `0` / `1` / `0`, the integer each value is.
    # The control `print(f(1))` line is the omitted-default case; the others
    # are a passed bool and a passed None.
    test_gimple_stdout("gimple_unannotated_param_keeps_bool_and_none", """\
def f(p, *, recursive=False):
    return str(recursive)

def g(v):
    return str(v)

def k(v):
    print(v)
    return str(v)

def main():
    print(f(1, recursive=True))
    print(f(1))
    print(g(True))
    print(g(None))
    print(k(True))
    print(k(None))
main()
""", "True\nFalse\nTrue\nNone\nTrue\nTrue\nNone\nNone\n")

    # The same tag must not break what the body does with the value: a
    # boxed parameter still does arithmetic, truthiness and a `None` default
    # beside a bool. Each expected line is CPython's.
    test_gimple_stdout("gimple_tagged_param_arithmetic_and_truth", """\
def add(a, b=1):
    return a + b

def pick(flag, n=0):
    if flag:
        return n + 10
    return n

def tog(x=False):
    return not x

def pad(v, w=None):
    return str(v) + str(w)

print(add(True))
print(add(5))
print(pick(True))
print(pick(0, 3))
print(tog())
print(tog(True))
print(pad(True))
print(pad(None, 2))
print(pad(1))
""", "2\n6\n10\n3\nTrue\nFalse\nTrueNone\nNone2\n1None\n")

    # ── round() ────────────────────────────────────────────────────────
    # The one-argument form had no lowering at all and returned a float, so
    # `round(2.6)` printed `3.0`; Python returns an int. Python also rounds
    # half to even, which C's `round()` does NOT (it gives 3 for 2.5), so
    # `rint` is the correct libm call.
    test_gimple_stdout("gimple_round_one_arg_returns_int", """\
print(round(2.6))
print(round(2.5))
print(round(-2.5))
""", "3\n2\n-2\n")

    # The two-argument form was DEAD CODE: it sat below the arity fixup that
    # clamps arguments to the callee's known C signature, and `round`'s is
    # libc's `double round(double)` — one parameter — so the ndigits
    # argument was dropped and `round(2.567, 2)` computed `round(2.567)`.
    test_gimple_stdout("gimple_round_two_args_keeps_ndigits", """\
print(round(2.567, 2))
""", "2.57\n")

    # ── dict keys held in an untyped int64 slot ────────────────────────
    # A lambda parameter is typed int64_t whatever it is handed, so a string
    # key arrives as its pointer bits with nothing recorded anywhere. The
    # codegen stringified that by address and looked up "97", so
    # `d[k]` returned 0.
    test_gimple_stdout("gimple_dict_key_from_untyped_slot", """\
d = {"a": 1}
f = lambda k: d[k]
print(f("a"))
""", "1\n")

    # ── Lambdas that close over the enclosing function ──────────────────
    # A lambda is lifted to a top-level C function, so a value it reads from
    # the function it was written in has nowhere to live in a plain code
    # address. Those reads used to be emitted as a hard 0:
    #     d = {"a": 1}
    #     f = lambda k: d[k]
    #     print(f("a"))          ->  0
    # silently wrong — latent in the compiler's own source only because the
    # self-hosted binary compiles uncached and never calls the builder. A
    # closing lambda is now a MojoBoundMethod: the lifted function takes a
    # heap env as its first parameter and the value materialized at the
    # reference site is `mojo_bound_method_new(fn, env)`. It works at every
    # call site because mojo_fnptr_call_N dispatches on the callee.
    test_gimple_stdout("gimple_lambda_captures_enclosing_local", """\
def main():
    d = {"a": 1}
    f = lambda k: d[k]
    print(f("a"))

main()
""", "1\n")

    # A subclass that OVERRIDES a class-level constant read the BASE's value,
    # silently, at exit 0 — and so did every method of its own, because a
    # lifted `Child_who` reads `_classattr_Child__tag`, which
    # `_mojo_classattr_init` had initialised from `Base`'s declaration:
    #
    #     _classattr_Base__tag  = 7;
    #     _classattr_Child__tag = 7;      <- Child says 9
    #     _classattr_Grand__tag = 7;      <- Grand says 11
    #
    # `_merge_struct_inheritance` builds a subclass's `.fields` as BASE
    # declarations FIRST and the class's OWN last (its own docstring: "own
    # members override every base"), and the class-attribute emitter broke on
    # the FIRST match — so it took the base's. The whole chain read the root's
    # value. `other`, which NO subclass overrides, is the control that the
    # inherited declaration is still found when there is no own one.
    test_gimple_stdout("gimple_subclass_overrides_a_class_constant", """\
class Base:
    tag = 7
    other = 1

class Child(Base):
    tag = 9

class Grand(Child):
    tag = 11

def main():
    print(Base.tag, Child.tag, Grand.tag)
    print(Base.other, Child.other, Grand.other)
    b = Base()
    c = Child()
    print(b.tag, c.tag)
main()
""", "7 9 11\n1 1 1\n7 9\n")

    # The `cls`-half of the same inheritance story, on the shape most real
    # code uses: a `@classmethod` accessor reading `cls.<attr>`. The doc
    # recorded this as needing a runtime class OBJECT ("feature-sized"), and
    # it does not: the lifted method is emitted PER SUBCLASS and the fix above
    # gives each one its own `_classattr_<Cls>__<attr>` initialiser, so the
    # name-resolved `cls.tag` reads the right one for free. `Base.who()` is in
    # the same test because a fix that made the subclass read its own value by
    # also making the base read the subclass's would pass the first line.
    test_gimple_stdout("gimple_inherited_classmethod_reads_its_own_cls", """\
class Base:
    tag = 7
    @classmethod
    def who(cls):
        return cls.tag

class Child(Base):
    tag = 9

def main():
    print(Child.who())
    print(Base.who())
main()
""", "9\n7\n")

    # A capture DISCOVERY gap, not a truthiness gap, which is what
    # “CODEGEN: a captured `char *` local reads as falsey inside the closure body” reported it as. The
    # lambda-capture scan walked a hand-grown list of AST child fields, and a
    # field that was not on it was an UNDER-approximation of what the body
    # reads: the name never reached the env struct, and the body read a hard
    # `(int64_t)0; /* ct param or undeclared: p */` for it. `p` read as 0, so
    # `p` was falsey, so `sorted` saw all-equal keys and preserved insertion
    # order — which is why the symptom read as "sorted() didn't sort".
    #
    # The field list is now every child-node field on the parser's AST
    # dataclasses, as one table. Each line below is a field that was missing,
    # and each is a name the body really does read:
    #   condition  — `d[k] if s else 0`, the doc's own shape
    #   index      — `d[p]`, a captured name as a subscript key
    #   pairs      — `{'k': s}`, a captured name as a dict value (the list
    #                said `key`/`val`, which no AST node has had for a while)
    #   start/stop — `s[1:]`
    #   operands   — `0 < n < 3`, a comparison chain
    #   kwargs     — `two(a=1, b=n)`
    # Every spelling prints CPython's answer, and each one printed a
    # plausible number or string before, at exit 0.
    test_gimple_stdout("gimple_lambda_capture_of_every_ast_child_field", """\
def two(a, b):
    return a - b

def main():
    d = {'b': 2, 'a': 1}
    p = 'b'
    s = 'abc'
    n = 1
    print(sorted(d, key=lambda k: d[k] if s else 0))
    print((lambda: d[p])())
    print((lambda: {'k': s})())
    print((lambda: s[1:])())
    print((lambda: 0 < n < 3)())
    print((lambda: two(a=1, b=n))())
    print(sorted(d, key=lambda k: d[k] if n else 0))
main()
""", "['a', 'b']\n2\n{'k': 'abc'}\nbc\nTrue\n0\n['a', 'b']\n")

    # …as a sorted() key, the shape that also required the forward
    # declaration to mirror the definition's own parameter resolution (the
    # call site binds the dict's `char *` key element to the lambda's
    # parameter, so an independently computed declaration said `char *` where
    # the definition inferred `int64_t`).
    #
    # Repeated, because this is the case that caught the capture-by-pointer
    # regression below and it is NONDETERMINISTIC: the broken build read
    # `_env->d` as the first 8 bytes of `&d`, so the answer depended on the
    # stack. Measured 8/16 correct, 4/16 wrong, 4/16 SIGSEGV. See
    # test_gimple_stdout_repeated.
    test_gimple_stdout_repeated("gimple_lambda_capture_as_sorted_key", """\
def main():
    d = {"b": 2, "a": 1}
    print(sorted(d, key=lambda k: d[k]))

main()
""", "['a', 'b']\n")

    # The regression itself, stated as its own case, in a shape that reaches the
    # LIFTED path (the lambda has to have an env materialized at the reference
    # site) rather than the beta-reduced/inlined one. That distinction is the
    # whole test: with the bug, the four shapes below all fail, and a lambda
    # that gets inlined never notices. Capturing a local that is ITSELF a
    # pointer puts a `MojoDict **` into a `MojoDict *` env field when the
    # address is taken instead of the value, and the body then reads the first
    # 8 bytes of the address of a stack local.
    #
    # via map(), where the wrong value is unmissable (garbage ~4.3e9 rather
    # than a plausible-but-wrong small int).
    test_gimple_stdout_repeated("gimple_lambda_capture_pointer_local_via_map", """\
def main():
    n = [10]
    print(list(map(lambda v: v + n[0], [1, 2])))

main()
""", "[11, 12]\n")

    # …and two pointer locals at once, so a fix that only handles the
    # single-capture case cannot pass.
    test_gimple_stdout_repeated("gimple_lambda_captures_two_pointer_locals", """\
def main():
    d = {"b": 2, "a": 1}
    off = [0]
    print(sorted(d, key=lambda k: d[k] + off[0]))

main()
""", "['a', 'b']\n")

    # A scalar local captured BY VALUE alongside the pointer one, so the rule
    # has to choose per-capture rather than once per closure.
    test_gimple_stdout_repeated("gimple_lambda_captures_pointer_and_scalar_locals", """\
def main():
    d = {"b": 2, "a": 1}
    z = 0
    print(sorted(d, key=lambda k: d[k] + z))

main()
""", "['a', 'b']\n")

    # …as a map() callable, whose per-element calls the codegen lowers itself.
    test_gimple_stdout("gimple_lambda_capture_in_map", """\
def main():
    n = 3
    print(list(map(lambda v: v + n, [1, 2])))

main()
""", "[4, 5]\n")

    test_gimple_stdout("gimple_lambda_capture_scalar", """\
def main():
    n = 10
    f = lambda v: v + n
    print(f(5))

main()
""", "15\n")

    # A captured local that the lambda body only mentions inside an AST FIELD
    # the capture walk did not visit. `_ast_walk` (emit_calls.py — the walk
    # `_lower_LambdaExpr` derives the capture list from) named 16 child
    # attributes and missed 17 of the 53 AST dataclasses' child-bearing ones,
    # `TernaryExpr.condition` among them. A name reachable ONLY through a
    # missed field is not put in the closure env at all, and the body then
    # reads it through the `ct param or undeclared` fallback, which is a hard
    # 0 — so the value silently became falsey and every truthiness test on it
    # took the wrong branch. `sorted`'s all-equal-keys stable order is what
    # made the symptom read as "sorted() didn't sort".
    #
    # Repeated, and the dict is a MODULE GLOBAL rather than a local on
    # purpose: a dict passed as an unannotated parameter is typed `MojoList *`
    # and `sorted()` then mis-dispatches, which is a different bug with its
    # own doc (CODEGEN_polymorphic_unannotated_param_vacuous_unanimity) and
    # would mask this one. Every line below is a DIFFERENT missed field, so a
    # fix that patches only `condition` cannot pass.
    test_gimple_stdout_repeated("gimple_lambda_capture_through_unwalked_fields", """\
D = {"b": 2, "a": 1}


def t_ternary(p):
    return sorted(D, key=lambda k: D[k] if p else 0)


def t_subscript_index(p, k):
    return sorted(D, key=lambda kk: D[kk] + (0 if p[k] else 0))


def t_compare(p, q):
    return sorted(D, key=lambda kk: D[kk] if p < q else 0)


def t_kwargs(p):
    return sorted(D, key=lambda kk: len(p) if p.strip() else 0)


def t_comprehension(p):
    return sorted(D, key=lambda kk: D[kk] + len([c for c in p]))


def t_slice(p):
    return sorted(D, key=lambda kk: D[kk] + len(p[1:2]))


def t_dict_pairs(p):
    return sorted(D, key=lambda kk: D[kk] + len({"z": p}))


print(t_ternary("x"))
print(t_ternary(""))
print(t_subscript_index({"a": 1}, "a"))
print(t_compare("a", "b"))
print(t_kwargs("  "))
print(t_comprehension("ab"))
print(t_slice("abcd"))
print(t_dict_pairs("q"))
""", "['a', 'b']\n['b', 'a']\n['a', 'b']\n['a', 'b']\n['b', 'a']\n"
       "['a', 'b']\n['a', 'b']\n['a', 'b']\n")

    # The reported shape itself, as its own case: `sorted` over a dict whose
    # ordering depends on a captured string. Both the truthy and the falsey
    # value are in it, because the falsey one is the only answer a broken
    # capture can produce and it is ALSO the correct answer for an empty
    # string — so a test with only the empty string would pass either way.
    test_gimple_stdout("gimple_lambda_captured_string_truthiness", """\
def f():
    p = "x"
    d = {"b": 2, "a": 1}
    return sorted(d, key=lambda k: d[k] if p else 0)


def g():
    p = ""
    d = {"b": 2, "a": 1}
    return sorted(d, key=lambda k: d[k] if p else 0)


print(f())
print(g())
""", "['a', 'b']\n['b', 'a']\n")

    # The default-argument capture form still works, and a parameter must NOT
    # be treated as capturing without a real default: the old
    # `default is None and pname in var_types` fallback gave every parameter
    # an env field it never read, and the body emitted `_env->v` against a
    # struct with no such member.
    #
    # This also happens to be one of only two lowerings in the whole suite
    # that route a boxed int64_t through mojo_cstr_or_int_str, so it
    # silently became a regression test for the runtime's str-vs-container
    # discriminator. The emitted C is correct on its own (`_env->d` is read
    # properly) and this printed 0 when mojo_boxed_is_str was aliased to
    # _mojo_tagged_addr_ok: that predicate's 8-byte-alignment and
    # malloc_usable_size >= 8 requirements are obligations for reading an
    # int64_t type tag, and a .rodata string literal satisfies NEITHER
    # (measured: `"a"` lands at an address whose low 3 bits are 7, with
    # malloc_size() == 0). The literal key was therefore formatted as a
    # decimal address and the dict lookup missed. See the sorted-key tests
    # above for the same root cause seen from the other side, and
    # runtime/fire_runtime.c's mojo_boxed_is_str docstring for the fix.
    test_gimple_stdout("gimple_lambda_captures_via_default_arg", """\
def main():
    d = {"a": 1}
    f = lambda k, d=d: d[k]
    print(f("a"))

main()
""", "1\n")

    # ── Transient dict keys / concat temporaries are RELEASED, borrowed ones
    # are not (doc/MEMORY.html section 4). Two directions, both needed:
    # the leak (an Int-keyed dict in a loop grew ~48 B/iteration) and the
    # over-free (freeing a key that was really a borrowed string would crash
    # or corrupt the dict). 4M iterations leaked ~190 MB before the release;
    # the limit is a tripwire far below that and far above the ~10 MB floor.
    test_gimple_bounded_memory("gimple_int_dict_key_release_bounded", """\
def main():
    var d: Dict[Int, Int] = {}
    var total = 0
    for i in range(3000000):
        d[i % 10] = i
        total += d[i % 10] - i + 1
        if (i % 10) in d:
            total += 1
        total += d.get(i % 7, 0) - d.get(i % 7, 0)
    print(total)
    print(len(d))

main()
""", "6000000\n10\n", 40)

    test_gimple_stdout("gimple_dict_key_release_keeps_borrowed_string_key", """\
def main():
    d = {"a": 1, "bb": 2}
    f = lambda k, d=d: d[k]
    print(f("a"))
    print(f("bb"))
    print(f("a") + f("bb"))
    n = {1: 10, 2: 20}
    n[3] = 30
    n[1] += 5
    print(n[1], n[2], n[3], len(n))
    print(2 in n, 9 in n)
    print(n.get(2, 0), n.get(9, -1))
    del n[2]
    print(len(n))

main()
""", "1\n2\n3\n15 20 30 3\nTrue False\n20 -1\n2\n")

    test_gimple_stdout("gimple_concat_chain_does_not_free_aliased_operand", """\
def main():
    a = String("ab")
    s = a + String("cd")
    t = s + String("ef")
    u = t + s
    print(s)
    print(t)
    print(u)
    n = String("n=") + 7 + String("!")
    print(n)

main()
""", "abcd\nabcdef\nabcdefabcd\nn=7!\n")

    # ── Loop-body-scoped container destruction (doc/MEMORY.html section 7.1).
    # A container declared directly in a loop body is owned by that body:
    # freed at the end of each iteration and before every break/continue/
    # return that leaves it. Two things are pinned at once — the printed
    # results (so an over-free or a wrong exit path shows up as a wrong
    # answer or a crash) and peak RSS (so a missing free shows up as a leak
    # several times the limit; unfixed, each of these grows ~100-300 MB).
    test_gimple_bounded_memory("gimple_loop_scoped_containers_all_exit_paths", """\
def early_return(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var l: List[Int] = []
        l.append(i)
        l.append(i * 2)
        if i == 7:
            return t + len(l) * 100 + l[1]
        t += len(l)
    return -1

def brk_cont(n: Int) -> Int:
    var t = 0
    for i in range(n):
        if i % 5 == 0:
            continue
        var d: Dict[String, Int] = {}
        d["a"] = i
        if i == 13:
            break
        if i % 2 == 0:
            continue
        t += d["a"]
    return t

def nested(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var outer: List[Int] = []
        outer.append(i)
        for j in range(4):
            var inner: Dict[String, Int] = {}
            inner["k"] = j
            if j == 2:
                continue
            if j == 3:
                break
            t += inner["k"] + len(outer)
        t += len(outer)
    return t

def while_loop(n: Int) -> Int:
    var t = 0
    var i = 0
    while i < n:
        var s = {1, 2, 3}
        s.add(i)
        i += 1
        if i == 6:
            continue
        t += len(s)
    return t

def main():
    print(early_return(20))
    print(brk_cont(30))
    print(nested(10))
    print(while_loop(10))
    var total = 0
    for k in range(200000):
        total += early_return(9) + brk_cont(16) + nested(3) + while_loop(4)
    print(total)
""", "228\n31\n40\n33\n56800000\n", 40)

    test_gimple_bounded_memory("gimple_loop_scoped_containers_freed_on_exception_unwind", """\
def boom(n: Int) raises:
    if n % 3 == 0:
        raise Error("boom")

def scan(i: Int) -> Int:
    var t = 0
    try:
        for k in range(4):
            var l: List[Int] = []
            l.append(k)
            l.append(i)
            boom(k + i)
            t += len(l)
    except:
        t += 100
    return t

def main():
    var total = 0
    for i in range(150000):
        total += scan(i)
    print(total)
""", "15300000\n", 40)

    # The named-binding twin of the case above: `except Error as e` with `e`
    # read only by `len(e)` inside the handler qualifies for the fall-through
    # `mojo_exc_free` (ownership_destruct.analyze_exc_bindings), so the same
    # per-raise leak is freed here too. (Before that free, this shape leaked
    # one exception block + args list per raise, like the bare case: ~59 MB.)
    test_gimple_bounded_memory("gimple_loop_scoped_containers_freed_on_named_exception_unwind", """\
def boom(n: Int) raises:
    if n % 3 == 0:
        raise Error("boom")

def scan(i: Int) -> Int:
    var t = 0
    try:
        for k in range(4):
            var l: List[Int] = []
            l.append(k)
            l.append(i)
            boom(k + i)
            t += len(l)
    except Error as e:
        t += len(e)
    return t

def main():
    var total = 0
    for i in range(150000):
        total += scan(i)
    print(total)
""", "900000\n", 40)

    # The other side of that analysis: a handler binding whose value is
    # STORED (`kept.append(e)`) escapes the handler and must not be freed.
    # The bounded probe runs under MallocScribble, and the churn allocations
    # after each store reuse/scribble a wrongly-freed block, so a premature
    # free changes the read-back text or crashes.
    test_gimple_bounded_memory("gimple_exc_binding_stored_in_container_is_not_freed", """\
def boom(n: Int) raises:
    if n % 3 == 0:
        raise Error("stored-boom")

def main():
    var kept: List[String] = []
    var total = 0
    for i in range(3000):
        try:
            boom(i)
        except Error as e:
            kept.append(e)
        var junk: List[String] = []
        for j in range(4):
            junk.append("churn-churn-churn")
        total += len(junk)
    print(len(kept))
    print(kept[0] + "|" + kept[1] + "|" + kept[999])
    print(total)
""", "1000\nstored-boom|stored-boom|stored-boom\n12000\n", 40)

    # A bare `raise` inside a LATER handler, after an earlier bare handler
    # freed its exception at fall-through: the re-raise must still propagate
    # the second exception to the outer handler (the free clears the globals
    # only when they still alias the freed block, and this handler's raise
    # never reaches its own fall-through free).
    test_gimple_stdout("gimple_bare_raise_in_later_handler_after_freed_handler", """\
def boom1() raises:
    raise Error("inner")

def boom2() raises:
    raise KeyError("second")

def top():
    var state = 0
    try:
        try:
            boom1()
        except:
            state += 1
        try:
            boom2()
        except:
            raise
    except:
        state += 10
    print(state)

top()
""", "11\n")

    # The traceback-snapshot key must not survive a freed exception: the
    # first (bare, freed) exception's block is the size class the second
    # raise reuses, so a stale key would attach the FIRST traceback to the
    # second exception. The chain read here is the second raise's own.
    test_gimple_stdout("gimple_traceback_after_freed_exception_is_fresh", """\
def leaf() raises:
    raise KeyError("k2")

def main():
    try:
        raise Error("first")
    except:
        pass
    try:
        leaf()
    except KeyError as e:
        tb = e.__traceback__
        print(tb.tb_frame.f_code.co_name + ":" + str(tb.tb_lineno))
        print(tb.tb_next.tb_frame.f_code.co_name + ":" + str(tb.tb_next.tb_lineno))

main()
""", "main:10\nleaf:2\n")

    # ── Solver widening + small-buffer lists (doc/MEMORY.html sections 3.B, 7).
    # Non-empty literals are stack-homed and freed per iteration; a local that
    # is only iterated, passed to callees that provably never keep it, or
    # declared under the same name in sibling loops is still owned by its loop
    # body. Bounded RSS pins the free; the printed values pin that nothing was
    # freed too early (every one of these read the container after its last
    # mutation and across the small-buffer boundary).
    test_gimple_bounded_memory("gimple_loop_scoped_nonempty_literals_stack_homed", """\
def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var a = [1, 2, 3, i]
        var b = {1, 2, i % 3}
        var d = {"x": i, "y": 2}
        var s = ["p", "q"]
        t += len(a) + a[3] + len(b) + d["x"] + d["y"] + len(s) + len(s[0])
        if i == 2:
            continue
        if i == 7:
            return t * 1000 + len(a)
    return t

def main():
    print(work(10))
    var total = 0
    for k in range(150000):
        total += work(5)
    print(total)
""", "147004\n11550000\n", 40)

    test_gimple_bounded_memory("gimple_solver_callee_summaries_iteration_sibling_loops", """\
def total(l: List[Int]) -> Int:
    var t = 0
    for x in l:
        t += x
    return t

def fill(mut l: List[Int], n: Int):
    for i in range(n):
        l.append(i)

def sibling(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var tmp: List[Int] = []
        tmp.append(i)
        t += len(tmp)
    for j in range(n):
        var tmp: List[Int] = []
        tmp.append(j)
        tmp.append(j)
        t += len(tmp)
    return t

def main():
    var acc = 0
    for i in range(200000):
        var a: List[Int] = []
        fill(a, 6)
        acc += total(a) + sibling(3)
        var c = 0
        for y in a:
            if y > 2:
                c += y
        acc += c
    print(acc)
""", "7200000\n", 40,
        # Measured 2026-12-11: this binary burns 8.9 s of CPU on the healthy
        # path (the RSS verdict is a separate, pre-existing red). 100x that is
        # the convention for a binary over 0.1 s, so the wedge bound is 900 s.
        cpu_s=900)

    # A list starts in a small inline buffer (MOJO_LIST_INLINE slots) and is
    # copied to the heap when it outgrows it; insert/pop/reverse/extend/slice
    # and a returned (escaping) list all cross that boundary. (The `[10, 20]`
    # argument to extend and the slice result are call-result containers,
    # which still leak by design, so this one checks values only.)
    test_gimple_stdout("gimple_list_small_buffer_growth_boundary", """\
def grow(n: Int) -> Int:
    var t = 0
    for r in range(n):
        var a: List[Int] = []
        for i in range(r + 1):
            a.append(i * 3)
        t += len(a) + a[0] + a[len(a) - 1]
    return t

def ops() -> Int:
    var l: List[Int] = []
    for i in range(3):
        l.append(i)
    l.insert(0, 99)
    l.insert(2, 77)
    l.append(5)
    l.append(6)
    l.append(7)
    var s = 0
    for x in l:
        s += x
    var p = l.pop()
    l.reverse()
    var m = [10, 20]
    l.extend(m)
    var c = l[1:4]
    return s * 1000 + p + len(l) * 7 + len(c) + l[0] + l[len(l) - 1]

def heap_escape(n: Int) -> List[Int]:
    var r: List[Int] = []
    for i in range(n):
        r.append(i + 1)
    return r

def main():
    print(grow(9))
    print(ops())
    var h = heap_escape(2)
    var g = heap_escape(6)
    print(len(h), h[1], len(g), g[5])
    var acc = 0
    for k in range(100000):
        acc += (grow(6) + ops()) % 1000
    print(acc)
""", "153\n197099\n2 2 6 6\n16500000\n")

    # ── Temporary containers (doc/MEMORY.html section 7): a container built by
    # an expression and consumed exactly once — a `for` iterable (display,
    # comprehension), an `extend` source (display, slice, `+` result), a `+`
    # operand — is freed by its consumer. Every exit from the loop over a
    # temporary is exercised (normal, `break`, `continue`, an early `return`),
    # and the printed values pin that nothing was freed before it was read.
    test_gimple_bounded_memory("gimple_temporary_containers_freed_by_consumer", """\
def work(n: Int) -> Int:
    var t = 0
    var base: List[Int] = [1, 2, 3]
    for i in range(n):
        for z in [v * 2 for v in base]:
            t += z
            if z == 4:
                break
        var acc: List[Int] = []
        acc.extend([i, 1])
        acc.extend(base[0:2])
        acc.extend([1, 2] + [3])
        t += len(acc) + acc[0]
        for q in [10, 20]:
            if i == n - 1 and q == 20:
                return t * 100 + q
            if q == 10:
                continue
            t += q
    return t

def main():
    print(work(1))
    print(work(5))
    var total = 0
    for k in range(60000):
        total += work(4) % 1000
    print(total)
""", "1320\n15520\n49200000\n", 40)

    # A local bound from a CALL RESULT (a slice, a comprehension, `.keys()`, a
    # `+`) owns its value only when codegen can prove the value fresh at the
    # declaration (emit_infra.maybe_push_owned_local). The other half of this
    # test is the point: `stored = h.get()` returns `self.items`, a container
    # the struct still owns, so it must NEVER be freed — if the freshness check
    # were wrong the second call would read a freed list, and the final sum of
    # `h.items` (printed last) would not be 6.
    test_gimple_bounded_memory("gimple_call_result_locals_owned_only_when_fresh", """\
struct Holder:
    var items: List[Int]

    def __init__(out self):
        self.items = [1, 2, 3]

    def get(self) -> List[Int]:
        return self.items

def work(h: Holder, base: List[Int], d: Dict[String, Int], n: Int) -> Int:
    var t = 0
    for i in range(n):
        var a = base[0:2]
        var c = [v + i for v in base]
        var k = d.keys()
        var s = base + base
        var stored = h.get()
        t += len(a) + a[1] + len(c) + c[2] + len(k) + len(s) + s[4] + len(stored) + stored[0]
        if i == 2:
            continue
        if i == 3:
            break
    return t

def main():
    var h = Holder()
    var base: List[Int] = [5, 6, 7]
    var d: Dict[String, Int] = {"x": 1, "y": 2}
    print(work(h, base, d, 2))
    print(work(h, base, d, 9))
    print(len(h.items))
    var total = 0
    for k in range(50000):
        total += work(h, base, d, 6) % 1000
    print(total)
    print(h.items[0] + h.items[1] + h.items[2])
""", "73\n150\n3\n7500000\n6\n", 40)

    # A caller owns what a user function returns only when the function is
    # PROVEN to hand back a brand-new container (ownership_destruct.
    # analyze_returns_fresh: every path returns a display or a local built once
    # from one that escapes only through the return, or `return l^`). `mk`/
    # `mk_direct` qualify, also when only their length is read (`len(mk(i))`);
    # `Box.get` returns a list the struct still owns, so `s = bx.get()` must
    # never be freed — the last printed value (the sum of `bx.items`, 24) is
    # what a wrongly freed list would corrupt.
    test_gimple_bounded_memory("gimple_fresh_returning_functions_owned_by_caller", """\
struct Box:
    var items: List[Int]

    def __init__(out self):
        self.items = [7, 8, 9]

    def get(self) -> List[Int]:
        return self.items

def mk(i: Int) -> List[Int]:
    var l: List[Int] = []
    l.append(i)
    l.append(i + 1)
    return l^

def mk_direct(i: Int) -> List[Int]:
    return [i, 2]

def work(bx: Box, n: Int) -> Int:
    var t = 0
    for i in range(n):
        var a = mk(i)
        var b = mk_direct(i)
        var s = bx.get()
        t += len(a) + a[1] + b[0] + b[1] + s[0] + s[2]
        t += len(mk(i)) + len(mk_direct(i)) + len(bx.get())
        if i == 1:
            continue
        if i == 4:
            break
    return t

def main():
    var bx = Box()
    print(work(bx, 3))
    print(work(bx, 9))
    var total = 0
    for k in range(60000):
        total += work(bx, 6) % 1000
    print(total)
    print(bx.items[0] + bx.items[1] + bx.items[2])
""", "90\n160\n9600000\n24\n", 40)

    # ── Struct instances (doc/MEMORY.html section 7): a local bound to a
    # constructor call of a VETTED struct is owned — freed at scope exit — only
    # while every use is a field access, a method that provably never retains
    # `self`, or a function whose parameter provably is not kept; and only if
    # `__init__` does not retain `self`. The first program is the positive case
    # under a memory bound. The second has, next to an owned struct, one that
    # `enroll` stores into a list the caller keeps: it must NOT be freed, and the
    # checksum over the enrolled structs (printed 4th) is read after `work` has
    # returned, so a wrongly freed struct corrupts it.
    test_gimple_bounded_memory("gimple_struct_locals_owned_when_never_retained", """\
struct Pt:
    var x: Int
    var y: Int

    def __init__(out self, x: Int, y: Int):
        self.x = x
        self.y = y

    def total(self) -> Int:
        return self.x + self.y

def peek(q: Pt) -> Int:
    return q.x * 2

def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var p = Pt(i, 3)
        t += p.total() + peek(p) + p.x
        p.x = 1
        t += p.x
        if i == 2:
            continue
        if i == 4:
            break
    return t

def once(k: Int) -> Int:
    var p = Pt(k, 5)
    return p.total() + peek(p)

def main():
    print(work(3))
    print(work(9))
    var total = 0
    for r in range(400000):
        total += work(6) % 1000 + once(r % 100)
    print(total)
""", "24\n60\n85400000\n", 40)

    test_gimple_stdout("gimple_struct_local_retained_by_a_method_is_not_freed", """\
struct Pt:
    var x: Int
    var y: Int

    def __init__(out self, x: Int, y: Int):
        self.x = x
        self.y = y

    def total(self) -> Int:
        return self.x + self.y

    def enroll(self, into: List[Pt]):
        into.append(self)

def peek(q: Pt) -> Int:
    return q.x * 2

def work(n: Int, kept: List[Pt]) -> Int:
    var t = 0
    for i in range(n):
        var p = Pt(i, 3)
        t += p.total() + peek(p) + p.x
        var q = Pt(i + 1, 4)
        q.enroll(kept)
        t += q.y
        if i == 2:
            continue
        if i == 4:
            break
    return t

def main():
    var kept: List[Pt] = []
    print(work(3, kept))
    print(work(9, kept))
    print(len(kept))
    var s = 0
    for k in range(len(kept)):
        s += kept[k].x * 10 + kept[k].y
    print(s)
    var total = 0
    for r in range(40000):
        var kk: List[Pt] = []
        total += work(6, kk) % 1000 + len(kk)
    print(total)
""", "33\n75\n8\n242\n3200000\n")

    # ── A capturing lambda's value, and the environment it captured, are ONE
    # allocation unit (doc/MEMORY.html §3.B): a `malloc(sizeof env)` plus a
    # `malloc(sizeof MojoBoundMethod)` plus a `_reg_bound_method` entry per
    # creation, ~74 B/iteration, now flat at 100k and 400k. Four consumers of
    # that ownership are in one program: a lambda in a LOOP BODY (freed at the
    # end of the body and on every `break`/`continue` that leaves it), a
    # function-level one, a non-capturing one (a bare static function pointer,
    # which allocates nothing and must NOT be freed), and one raised past by an
    # exception (freed by the cleanup thunk the declaration pushed, not by the
    # skipped free). The second program is the fail-closed half: a closure
    # stored in a list, captured by another lambda, or aliased must stay alive.
    test_gimple_bounded_memory("gimple_owned_closure_env_is_freed", """\
def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var f = lambda x: x + i
        t += f(1)
        if i == 2:
            continue
        if i == 4:
            break
    return t

def once() -> Int:
    var g = lambda x: x * 3
    return g(5)

def boom(n: Int) -> Int:
    var f = lambda x: x + n
    if n > 2:
        raise ValueError("no")
    return f(10)

def main():
    print(work(3))
    print(work(9))
    print(once())
    var total = 0
    for r in range(300000):
        total += work(6) % 1000 + once()
    print(total)
    var hits = 0
    for r in range(20000):
        try:
            hits += boom(9)
        except ValueError as e:
            hits += 1
    print(hits)
""", "6\n15\n15\n9000000\n20000\n", 40)

    test_gimple_stdout("gimple_closure_that_escapes_is_not_freed", """\
def escape_list(kept: List, base: Int) -> Int:
    var t = 0
    for i in range(4):
        var f = lambda x: x + base
        kept.append(f)
        t += f(1)
    return t

def escape_rebind() -> Int:
    var f = lambda x: x + 1
    var g = f
    return g(2)

def capture_chain() -> Int:
    var f = lambda x: x + 1
    var h = lambda y: f(y) + 1
    return h(3)

def main():
    var kept: List = []
    print(escape_list(kept, 10))
    print(len(kept))
    # CALL each stored closure AFTER escape_list returned: freeing it with its
    # scope would dispatch through a freed pointer here, and the base is a
    # PARAMETER precisely so that every stored closure answers the same number
    # and the two engines' answers can be compared.
    var seen = 0
    for k in range(len(kept)):
        var fv = kept[k]
        seen += fv(1)
    print(seen)
    print(escape_rebind())
    print(capture_chain())
    var acc = 0
    for r in range(20000):
        var kk: List = []
        acc += escape_list(kk, 10) % 1000 + escape_rebind() + capture_chain()
    print(acc)
""", "44\n4\n44\n3\n5\n1040000\n")

    # ── A nested `def`'s ENVIRONMENT, which is a bare `malloc` block and NOT a
    # bound method, so its teardown is `free` and not `mojo_closure_free` --
    # measured at +16 B/iteration (3.06 MB at 100k, 7.64 MB at 400k) in that
    # nested-def env-leak probe. One
    # environment is shared by BOTH of `callee`'s call sites, which is why it
    # must be freed once at the enclosing function's scope exit rather than at
    # each call. The last two consumers are the ones that make it an ownership
    # question rather than a `free`: raised past by an exception (the push the
    # declaration emitted frees it, the skipped `return` free does not), and a
    # nested `def` RETURNED to its caller, which is a real escape and must stay
    # alive -- calling it after `maker` returned is a use-after-free if the
    # rule is not fail-closed. `Boxed` is the same pair inside a STRUCT METHOD,
    # whose `_reset_func` is immediately followed by `reset_no_candidates`: the
    # owning body has to survive that reset or every "how is this name USED?"
    # question is answered about an empty body, which reads as "nothing can
    # hold it" and frees BOTH of these.
    test_gimple_bounded_memory("gimple_nested_def_env_is_freed", """\
def callee(base: Int) -> Int:
    def inner(x: Int) -> Int:
        return x + base
    return inner(1) + inner(2)

def maker(base: Int):
    def adder(x: Int) -> Int:
        return x + base
    return adder

def boom(base: Int) -> Int:
    def inner(x: Int) -> Int:
        return x + base
    if base > 2:
        raise ValueError("no")
    return inner(1)

struct Boxed:
    var v: Int

    def run(self, base: Int) -> Int:
        def inner(x: Int) -> Int:
            return x + base
        return inner(1) + inner(2)

    def make(self, base: Int):
        def adder(x: Int) -> Int:
            return x + base + self.v
        return adder

def main():
    var f = maker(10)
    print(f(1))
    print(f(2))
    print(callee(10))
    var b = Boxed(7)
    print(b.run(10))
    print(b.make(10)(1))
    var total = 0
    for r in range(4000000):
        total += callee(6) % 1000
    print(total)
    var hits = 0
    for r in range(20000):
        try:
            hits += boom(9)
        except ValueError as e:
            hits += 1
    print(hits)
""", "11\n12\n23\n23\n18\n60000000\n20000\n", 40)

    # ── A {mut}-captured local's BOX (`nonlocal x`), which is malloc'd once per
    # CALL in the prologue and was never freed (bugs/CODEGEN_closure_env_and_
    # boxed_local_never_freed.md's OPEN 2). Its lifetime is the call's when no
    # closure built in `counter` can outlive it, so `counter`'s exit frees it.
    # The 4M calls are the tripwire: the leaked box is 16 B/call (64 MB) against
    # a 40 MB ceiling, and it is measured flat with the rule in place.
    test_gimple_bounded_memory("gimple_boxed_mut_local_is_freed", """\
def counter(n: Int) -> Int:
    var x = n
    def bump() -> Int:
        nonlocal x
        x = x + 1
        return x
    return bump() + bump()

def main():
    var total = 0
    for r in range(4000000):
        total += counter(r) % 1000
    print(total)
""", "2000000000\n", 40)

    # ── The same box for a PARAMETER captured by `nonlocal`: its box is filled
    # from the incoming argument in the prologue (`_mut_boxed_param_c`), and it
    # must be freed on the same terms as a `var`'s box.
    test_gimple_bounded_memory("gimple_boxed_mut_param_is_freed", """\
def bumped(n: Int) -> Int:
    def bump() -> Int:
        nonlocal n
        n = n + 1
        return n
    return bump() + bump()

def main():
    var total = 0
    for r in range(4000000):
        total += bumped(r) % 1000
    print(total)
""", "2000000000\n", 40)

    # ── The same box inside a STRUCT METHOD, whose prologue and body are lowered
    # by `_gen_struct_method` (not `gen_func`), with `self.v` read by the closure.
    test_gimple_bounded_memory("gimple_boxed_mut_local_in_a_struct_method_is_freed", """\
struct Acc:
    var v: Int

    def run(self, n: Int) -> Int:
        var x = n
        def bump() -> Int:
            nonlocal x
            x = x + self.v
            return x
        return bump() + bump()

def main():
    var a = Acc(2)
    var total = 0
    for r in range(4000000):
        total += a.run(r) % 1000
    print(total)
""", "1996000000\n", 40)

    # ── The parent's box must survive LIFTING a child that has a box of its own:
    # `mid` is lowered in the middle of `outer`'s body, and its body resets the
    # per-function box set. If that set were not saved and restored around the
    # lift, `outer`'s own `x` would be dropped from its exit frees and leak.
    test_gimple_bounded_memory("gimple_boxed_mut_local_survives_a_lifted_child", """\
def outer(n: Int) -> Int:
    var x = n
    def bump() -> Int:
        nonlocal x
        x = x + 1
        return x
    def mid(k: Int) -> Int:
        var y = k
        def inner() -> Int:
            nonlocal y
            y = y + 1
            return y
        return inner() + inner()
    return bump() + mid(n)

def main():
    var total = 0
    for r in range(4000000):
        total += outer(r) % 1000
    print(total)
""", "1998000000\n", 40)

    # ── The per-owner half of the box rule: `inner` is nested two levels deep,
    # and `mid` RETURNS it, so `outer` returns it too. `inner` captures `outer`'s
    # box `x`, and it is CALLED after `outer` has returned, so that box must
    # survive `outer`'s exit even though `outer`'s own body never names `inner`.
    # Freed at the exit, the calls below read a dead cell.
    test_gimple_stdout("gimple_boxed_mut_local_held_by_a_returned_inner_is_kept", """\
def outer(n: Int):
    var x = n
    def mid():
        def inner() -> Int:
            nonlocal x
            x = x + 1
            return x
        return inner
    return mid()

def main():
    var g = outer(5)
    print(g())
    print(g())
    var h = outer(10)
    print(h())
""", "6\n7\n11\n")

    # ── A box in a function whose body has a try/except that RAISES past its own
    # return: the box's cleanup thunk sits on the same stack the try unwinds, and
    # the return-path cancel counts on that stack. A miscount here is a double
    # free or a dropped thunk, and the 100k calls make either one a crash.
    test_gimple_stdout("gimple_boxed_mut_local_survives_try_and_raise", """\
def guarded(n: Int) -> Int:
    var x = n
    def bump() -> Int:
        nonlocal x
        x = x + 1
        return x
    try:
        if n > 2:
            raise ValueError("big")
        return bump()
    except ValueError as e:
        return bump() + 100

def main():
    var total = 0
    for r in range(100000):
        total += guarded(r)
    print(total)
    print(guarded(1))
    print(guarded(5))
""", "5010049700\n2\n106\n")

    # ── The escape half of the box rule: a closure that RETURNS its
    # `nonlocal` box must keep it alive. `make_counter`'s `bump` outlives the
    # call, so the box must not be freed at `make_counter`'s exit; calling it
    # afterwards is a use-after-free if the rule is not fail-closed.
    # A `{mut}` nested `def` READ AS A VALUE (passed to a call) builds a bound
    # method that records its env's box with `mojo_bound_method_add_box`. The
    # box is a struct-field read, which must be a GIMPLE temp of its own: the
    # inline `env->field` form made gcc reject the whole statement (every
    # stdlib method passing a `{mut}` closure to `fmt.write_sequence_to` failed).
    test_gimple_stdout("gimple_boxed_mut_nested_def_passed_as_value", """\
struct It:
    var i: Int
    def __init__(out self):
        self.i = 0
    def next(mut self) -> Int:
        self.i += 1
        return self.i

def consume(element_fn: def(mut Int) raises StopIteration):
    var k = 0
    try:
        for _ in range(3):
            element_fn(k)
    except:
        pass

struct D:
    var base: Int
    def __init__(out self):
        self.base = 10
    def go(self):
        var iterator = It()
        def iterate(mut w: Int) raises StopIteration {mut iterator}:
            w = iterator.next() + self.base
        consume(iterate)
        print(iterator.i)

def main():
    var d = D()
    d.go()
""", "3\n")

    test_gimple_stdout("gimple_boxed_mut_local_escapes_is_kept", """\
def make_counter(n: Int):
    var x = n
    def bump() -> Int:
        nonlocal x
        x = x + 1
        return x
    return bump

def main():
    var f = make_counter(5)
    print(f())
    print(f())
""", "6\n7\n")

    # ── The box of a `{mut}` local whose nested `def` is OWNED (called here,
    # never escaping) may be freed at the outer function's exit, even when that
    # nested `def` binds a capturing lambda of its own. Before the per-owner
    # rule, `_no_closure_escapes` asked one whole-tree question and refused the
    # outer function outright, because a lambda anywhere in it disqualified it,
    # so this box leaked (63 MB at 4M iterations). The lambda is owned by
    # `inner`'s body and freed there; only the box is outer's.
    test_gimple_bounded_memory("gimple_boxed_mut_local_with_owned_inner_lambda_is_freed", """\
def helper(n: Int) -> Int:
    var x = n
    def inner(k: Int) -> Int:
        nonlocal x
        x = x + 1
        var g = lambda j: j + x
        return g(k)
    return inner(1) + inner(2)

def main():
    var total = 0
    for r in range(4000000):
        total += helper(r) % 1000
    print(total)
""", "1996000000\n", 40)

    # Regression for bug:CODEGEN_closure_env_and_boxed_local_never_freed —
    # the escaping half (a returned closure's box stays alive with it).
    # Before the single-owner design this leaks ~91 B/iter (38 MB at 400k);
    # after it must stay flat (within 40 MB ceiling) with stdout unchanged.
    test_gimple_bounded_memory("gimple_boxed_mut_local_escapes_is_flat", """\
def make_counter(n: Int):
    var x = n
    def bump() -> Int:
        nonlocal x
        x = x + 1
        return x
    return bump

def main():
    var total = 0
    for r in range(400000):
        var f = make_counter(r)
        total += f() % 1000
    print(total)
""", "199800000\n", 40)

    # ── The other side of the same rule: a lambda bound inside a nested `def`
    # that RETURNS it is the closure's escape, so `maker`'s box must be kept.
    # The per-owner walk refuses `inner` (a returned def is not owned) and must
    # not let the lambda's binding be judged by some other body.
    test_gimple_stdout("gimple_boxed_mut_local_held_by_a_lambda_returned_from_inner_is_kept", """\
def maker(n: Int):
    var x = n
    def inner(k: Int):
        nonlocal x
        x = x + 1
        var g = lambda j: j + x
        return g
    return inner(0)

def main():
    var f = maker(5)
    print(f(1))
    print(f(2))
""", "7\n8\n")

    # ── A callee that provably returns a FRESH STRING hands ownership to its
    # caller, exactly as one returning a fresh container always has
    # (analyze_returns_fresh, which until now accepted only a container
    # display). The three shapes are the ones the analysis reads off the
    # lowering rather than infers from a type: a `+` (mojo_str_cat always
    # copies), a local bound to a `+`, and a slice (mojo_cstr_slice). Both
    # consumers of that ownership are in the same program: bound to a local and
    # freed at scope exit, and consumed on the spot by `len` (which reads the
    # length and nothing else). The second program is the other side of the
    # rule: a callee that returns its own ARGUMENT, or a plain literal it never
    # owned anything of, must NOT be freed — `str(s)` is the identity for a
    # string, so freeing a returned `str(s)` is a crash. The runner scribbles
    # freed memory, so a wrong free makes the comparisons (printed 3rd) fail
    # rather than usually pass.
    test_gimple_bounded_memory("gimple_fresh_returning_string_functions_are_owned", """\
def mk(i: Int) -> String:
    return "n" + String(i)

def via_local(i: Int) -> String:
    var s = "m" + String(i)
    return s

def via_slice(i: Int) -> String:
    return ("abcdef")[1:3]

def main():
    print(mk(3))
    print(via_local(9))
    print(via_slice(0))
    var total = 0
    for r in range(600000):
        total += len(mk(r % 100)) + len(via_local(r % 100)) + len(via_slice(0))
    var bound = 0
    for r in range(600000):
        var a = mk(r % 100)
        var b = via_local(r % 100)
        var c = via_slice(0)
        bound += len(a) + len(b) + len(c)
    print(total)
    print(bound)
""", "n3\nm9\nbc\n4680000\n4680000\n", 40)

    test_gimple_stdout("gimple_returned_string_that_is_not_fresh_is_not_freed", """\
def alias(s: String) -> String:
    return s

def identity(s: String) -> String:
    return str(s)

def make() -> String:
    return "kept-by-caller"

def work(kept: List[String]) -> Int:
    var t = 0
    for i in range(4):
        kept.append(alias("zz"))
        kept.append(identity("yy"))
        kept.append(make())
        var c = String("q=") + String(i)
        t += len(c)
    return t

def main():
    var kept: List[String] = []
    print(work(kept))
    print(len(kept))
    var hits = 0
    for k in range(len(kept)):
        if kept[k] == "zz":
            hits += 1
        if kept[k] == "yy":
            hits += 10
        if kept[k] == "kept-by-caller":
            hits += 100
    print(hits)
""", "12\n12\n444\n")

    # ── A list that owns its own string ELEMENTS (doc/MEMORY.html §3.B). A
    # `split()` result's elements are fresh allocations made by the runtime
    # function that built the list and by nothing else, but
    # `mojo_list_append_str` stores the pointer it is given, so
    # `mojo_list_free` released the container and left every string behind —
    # ~48 B/iteration, measured over 100k and 400k iterations and now flat.
    # The second program is the fail-closed half: `parts[0]` appended to a
    # list the caller keeps hands an element pointer out of the list, and
    # freeing the elements would dangle it, so the analysis
    # (ownership_destruct.list_elements_owned) must refuse the element free
    # there. The runner scribbles freed memory, so a wrong free shows up as
    # the comparisons (printed 4th) failing rather than usually passing.
    test_gimple_bounded_memory("gimple_split_result_element_strings_are_owned", """\
def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var parts = String("a b c").split(" ")
        t += len(parts)
        if i == 2:
            continue
        if i == 4:
            break
    return t

def lines(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var parts = String("x\\ny\\nz").splitlines()
        t += len(parts)
    return t

def main():
    print(work(3))
    print(work(9))
    print(lines(6))
    var total = 0
    for r in range(300000):
        total += work(6) % 1000 + lines(4)
    print(total)
""", "9\n15\n18\n8100000\n", 40)

    test_gimple_stdout("gimple_split_elements_that_escape_are_not_freed", """\
def work(kept: List[String]) -> Int:
    var t = 0
    for i in range(4):
        var parts = String("a b c").split(" ")
        t += len(parts)
        kept.append(parts[0])
        var one = parts[1]
        kept.append(one)
    return t

def main():
    var kept: List[String] = []
    print(work(kept))
    print(len(kept))
    var hits = 0
    for k in range(len(kept)):
        if kept[k] == "a":
            hits += 1
        if kept[k] == "b":
            hits += 10
    print(hits)
    var total = 0
    for r in range(20000):
        var kk: List[String] = []
        total += work(kk) % 1000
    print(total)
""", "12\n8\n44\n240000\n")

    # ── Strings bound to locals (doc/MEMORY.html section 3.B). A local bound
    # to a provably FRESH string (a `+` result, `String(i)`, a slice) is owned and
    # freed at scope exit, but only when every use is a read: `len`, a comparison,
    # a condition, the left operand of `+`, a right operand after a string
    # literal, and method calls whose result is consumed on the spot. The second
    # program is the other half: `str(y)` can RETURN its own argument, so `b2`
    # aliases `y`, which is then stored in a list the caller keeps, and `y` may not
    # be freed. (`z.strip()` no longer aliases `z`: the str methods always return a
    # copy, so `z` IS freed while `a2` lives on in the list.) The runner scribbles
    # freed memory, so a wrong free makes the comparisons (printed 4th) fail
    # instead of usually passing.
    test_gimple_bounded_memory("gimple_string_locals_owned_when_only_read", """\
def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var s = String("n=") + String(i)
        t += len(s)
        if s == "n=3":
            t += 100
        var u = s + "!"
        t += len(u)
        var w = "id:" + s
        t += len(w)
        if len(s) > 2:
            t += 1
        if i == 2:
            continue
        if i == 4:
            break
    return t

def once(k: Int) -> Int:
    var s = String("k") + String(k)
    return len(s) + len(s + "z")

def main():
    print(work(3))
    print(work(9))
    var total = 0
    for r in range(300000):
        total += work(6) % 1000 + once(r % 100)
    print(total)
""", "42\n170\n53040000\n", 40)

    # The str methods always return a copy (runtime `_str_fresh_copy`), so a local bound
    # to `s.strip()` / `.upper()` / `.replace()` / `.lower().lstrip()` is owned and freed
    # each iteration, and a method chain no longer keeps the receiver alive.
    test_gimple_bounded_memory("gimple_string_method_results_are_owned", """\
def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var s = String("  n=") + String(i) + String("  ")
        var a = s.strip()
        var b = a.upper()
        var c = b.replace("N", "M")
        var d = c.lower().lstrip()
        t += len(a) + len(b) + len(c) + len(d)
        if c == "M=3":
            t += 100
    return t

def main():
    print(work(3))
    print(work(9))
    var total = 0
    for r in range(300000):
        total += work(6) % 1000
    print(total)
""", "36\n208\n51600000\n", 40)

    # The shape of this compiler's own tokenizer: a scan over a string, one
    # character at a time, asking `c in ('(', '[', '{')` and `c == "x"`. Every
    # step used to malloc a one-character string (mojo_char_to_str) plus a fresh
    # list for each tuple literal, and free neither: ~150 bytes per character,
    # i.e. gigabytes for the self-hosted compiler over its own source
    # (the content-keyed tuple key fix, leak-hunt). The characters are now shared
    # immortal strings and a display used only as the right side of `in` is freed
    # after the test. 16M characters here; the leak, if back, is gigabytes.
    test_gimple_bounded_memory("gimple_char_scan_allocates_nothing_per_character", """\
def scan(s: String) -> Int:
    var depth = 0
    var seen = 0
    var i = 0
    while i < len(s):
        var c = s[i]
        if c in ('(', '[', '{'):
            depth += 1
        elif c in (')', ']', '}'):
            depth -= 1
        if c == "x":
            seen += 1
        i += 1
    return depth * 1000 + seen

def main():
    var line = "(x[x{}x]) " * 8
    var total = 0
    for r in range(200000):
        total += scan(line)
    print(total)
""", "4800000\n", 60,
        # Measured 2026-12-11 on the merged tree, with the test's own
        # MallocScribble=1 environment: this binary burns 11.4 s of CPU on the
        # healthy path, i.e. just over the 10 s default, which reported it as a
        # wedge (BudgetExceeded) instead of the PASS it is. 100x that is the
        # convention for a binary over 0.1 s, so the wedge bound is 1200 s.
        cpu_s=1200)

    # A `with` whose teardown is OBSERVABLE, over both spellings and on both
    # exits. Compiling and RUNNING is the point: the bug this covers emitted
    # perfectly valid C that simply had no teardown in it, so only the
    # program's own output can tell.
    #
    # Two independent holes, both silent, both in `_gen_stmt_WithStmt`:
    #   * the five `.append` calls that register an item for teardown sat
    #     inside `if item.alias is not None:`, so `with C():` registered
    #     nothing — no `__exit__` at all (bugs/
    #     CODEGEN_with_no_as_target_drops_exit);
    #   * the `has_exit` pre-scan read `_ctx_sns` only, so an item whose
    #     teardown is a GENERATOR's final resume+destroy looked like "no
    #     teardown" too — and then the raise path lost it as well, which for
    #     `@contextlib.contextmanager` means the `finally` that releases the
    #     resource never runs.
    # Each shape is here twice, once with `as` and once without, so neither
    # hole can be reintroduced behind the other one.
    _WITH_TEARDOWN_CLASS = """\
class Tracked:
    var name: String
    def __init__(out self, name: String):
        self.name = name
    def __enter__(var self) -> Int:
        print("enter " + self.name)
        return 7
    def __exit__(var self) -> Bool:
        print("exit " + self.name)
        return False
"""
    test_gimple_stdout("gimple_with_without_as_target_still_exits", _WITH_TEARDOWN_CLASS + """
def main():
    with Tracked("a"):
        print("body a")
    with Tracked("b") as fd:
        print("body b " + str(fd))
    print("done")
""", "enter a\nbody a\nexit a\nenter b\nbody b 7\nexit b\ndone\n")

    test_gimple_stdout("gimple_with_without_as_target_exits_on_the_raise_path",
                       _WITH_TEARDOWN_CLASS + """
def main() raises:
    try:
        with Tracked("a"):
            print("body a")
            raise ValueError("boom")
    except ValueError:
        print("caught")
    print("done")
""", "enter a\nbody a\nexit a\ncaught\ndone\n")

    # The same two, for the generator arm: a `@contextlib.contextmanager`
    # whose teardown is a `finally` printing. The compiled `with` lowering
    # implements contextmanager by driving the handle (first resume is
    # `__enter__`, the second is `__exit__`), so this is the only way to
    # check that the second resume happens on the raise path too.
    _WITH_TEARDOWN_CM = """\
import contextlib

@contextlib.contextmanager
def tracked(name: String):
    print("enter " + name)
    try:
        yield
    finally:
        print("exit " + name)
"""
    test_gimple_stdout("gimple_with_generator_context_manager_exits",
                       _WITH_TEARDOWN_CM + """
def main():
    with tracked("a"):
        print("body a")
    with tracked("b") as v:
        print("body b")
    print("done")
""", "enter a\nbody a\nexit a\nenter b\nbody b\nexit b\ndone\n")

    test_gimple_stdout("gimple_with_generator_context_manager_exits_on_the_raise_path",
                       _WITH_TEARDOWN_CM + """
def main() raises:
    try:
        with tracked("a"):
            print("body a")
            raise ValueError("boom")
    except ValueError:
        print("caught")
    print("done")
""", "enter a\nbody a\nexit a\ncaught\ndone\n")

    # scriptutil traceback_cm shape (part 2, no plain-assignment capture dep):
    # nested @contextlib.contextmanager generator, single yield, try/except/finally
    # around yield, reads an enclosing var local (capturable), instantiated and
    # used as a context manager. Normal and exception paths exercise the
    # contextmanager protocol: on body exception the generator receives it at
    # the yield point (so finally/cleanup runs); re-raise propagates out.
    test_gimple_stdout("gimple_contextmanager_nested_generator_captures_var_and_handles_exceptions",
                       """\
import contextlib

def run(mode):
    var show = "show"
    @contextlib.contextmanager
    def cm():
        try:
            yield 7
        finally:
            print("fin-" + show)

    m = cm()
    try:
        with m as v:
            print("body-" + str(v))
            if mode == "boom":
                raise ValueError("x")
    except ValueError:
        print("caught")

def main():
    run("ok")
    print("---")
    run("boom")
""", "body-7\nfin-show\n---\nbody-7\nfin-show\ncaught\n")

    # Module-level `@contextlib.contextmanager` with a PARAMETER, a computed
    # value captured across the yield, and a `finally` that restores state:
    # the exact shape of mojo/middle/coro.py's `pinned` (the generator the
    # compiled path used to refuse whole-module, bugs/CODEGEN_contextmanager_
    # generator_refused.md). Used both on the normal path and through a raise
    # out of the `with` body, so the restore runs and the exception still
    # reaches the outer handler.
    test_gimple_stdout("gimple_user_contextmanager_param_restore_finally",
                       """\
import contextlib

@contextlib.contextmanager
def pinned(mode: String):
    var prev = mode + "_prev"
    try:
        yield len(mode)
    finally:
        print("restore " + prev)

def main() raises:
    with pinned("cpp") as n:
        print("body " + str(n))
    try:
        with pinned("stack"):
            raise ValueError("boom")
    except ValueError:
        print("caught")
""", "body 3\nrestore cpp_prev\nrestore stack_prev\ncaught\n")

    # Rebuilding a string from its characters must still be right now that the
    # character strings are shared and never freed: `out + ch` frees its own
    # conversion temp only for a number, never for a character (a free of a
    # shared character string would corrupt the heap; the runner scribbles freed
    # memory, so a wrong free changes the output or crashes).
    test_gimple_bounded_memory("gimple_char_concat_never_frees_shared_character", """\
def rebuild(text: String) -> String:
    var out = String("")
    for i in range(len(text)):
        var ch = text[i]
        out = out + ch
    return out

def main():
    var t = String("(x[x{}x]) tokens")
    var hits = 0
    for r in range(100000):
        var u = rebuild(t)
        if u == t:
            hits += 1
    print(hits)
    print(rebuild(t))
    var seen = ""
    for c in "abcabc":
        if c in ["a", "c"]:
            seen = seen + c
    print(seen)
""", "100000\n(x[x{}x]) tokens\nacac\n", 60)

    # Owned string accumulators (ownership_destruct.analyze_str_accumulators)
    # free the value each `x = x + e` replaces. Each of these shapes lets the
    # value escape or be read later, so it must NOT be freed: a wrong free
    # changes the printed text, and the bounded-memory probe runs under
    # MallocScribble, which scribbles freed memory. The same probe also covers
    # the accumulators that DO qualify (the `build` loop, the `lit_only` store).
    test_gimple_bounded_memory("gimple_str_accumulator_escapes_are_not_freed", """\
def take_len(s: String) -> Int:
    return len(s)

def f1() -> String:
    var out = String("a")
    var y = out
    out = out + "b"
    out = out + "c"
    return y + "|" + out

def f2(n: Int) -> String:
    var out = String("")
    for i in range(n):
        out = out + String(i)
    var s = f"{out}"
    out = out + "!"
    return s + "/" + out

def f3() -> String:
    var out = String("")
    for i in range(3):
        out = out + "x"
        var n = take_len(out)
        out = out + String(n)
    return out

def f4() -> String:
    var out = String("q")
    out = out + out
    out = out + "z"
    return out

def f5() -> String:
    var out = String("")
    for c in "abc":
        out = out + c
    var t = out.strip()
    out = out + "-"
    return t + out

def build(n: Int) -> String:
    var acc = "start"
    var i = 0
    while i < n:
        if i % 2 == 0:
            acc = acc + "e"
        else:
            acc = acc + "o"
        if len(acc) > 12:
            return acc + "!"
        i += 1
    return acc

def main():
    print(f1())
    print(f2(4))
    print(f3())
    print(f4())
    print(f5())
    print(build(3))
    print(build(20))
    var total = 0
    for k in range(20000):
        total += len(build(k % 9))
    print(total)
""", "a|abc\n0123/0123!\nx1x3x5\nqqz\nabcabc-\nstarteoe\nstarteoeoeoeo!\n182215\n", 40)

    test_gimple_stdout("gimple_string_local_aliased_by_strip_or_str_is_not_freed", """\
def work(n: Int, kept: List[String]) -> Int:
    var t = 0
    for i in range(n):
        var s = String("n=") + String(i)
        t += len(s)
        var z = String("x") + String(i)
        var a2 = z.strip()
        kept.append(a2)
        var y = String("y") + String(i)
        var b2 = str(y)
        kept.append(b2)
        if i == 2:
            continue
        if i == 4:
            break
    return t

def main():
    var kept: List[String] = []
    print(work(3, kept))
    print(work(9, kept))
    print(len(kept))
    var hits = 0
    for k in range(len(kept)):
        if kept[k] == "x0":
            hits += 1
        if kept[k] == "x1":
            hits += 10
        if kept[k] == "y2":
            hits += 100
        if kept[k] == "x4":
            hits += 1000
        if kept[k] == "y3":
            hits += 10000
    print(hits)
    var total = 0
    for r in range(20000):
        var kk: List[String] = []
        total += work(6, kk) % 1000
    print(total)
""", "9\n15\n16\n11222\n300000\n")

    # ── Integer dict keys (doc/MEMORY.html section 10.4). An Int key is stored as an
    # INTEGER slot (its decimal string kept alongside, so iteration/repr/copy/pop
    # are unchanged) and looked up through `_kw` entry points that take the raw
    # word. Every operation is exercised — set, get, augmented set, `in`,
    # `get(k, default)`, `pop`, `del`, `setdefault`, negative/zero/large keys, a
    # string-keyed dict next to them, and a dict created and dropped in a loop —
    # against CPython's answers. (The C shape is pinned in test_gimple.py.)
    test_gimple_stdout("gimple_int_dict_keys_word_lookup_all_operations", """\
def main():
    var d: Dict[Int, Int] = {}
    for i in range(1000):
        d[i % 37] = i
    var acc = 0
    for i in range(1000):
        acc += d[i % 37] % 5
        if (i % 41) in d:
            acc += 1
    d[5] += 100
    acc += d[5] % 1000
    acc += d.get(9999, -3) + d.get(3, 0)
    acc += d.pop(4)
    del d[6]
    acc += len(d)
    print(acc)
    var n: Dict[Int, Int] = {}
    n[0] = 7
    n[-1] = 8
    n[-2000000000] = 9
    n[2000000000] = 10
    n[12] = 11
    n[12] += 1
    print(n[0] + n[-1] + n[-2000000000] + n[2000000000] + n[12])
    print(len(n))
    print(-1 in n)
    print(-2 in n)
    print(n.setdefault(77, 5))
    print(n.setdefault(0, 99))
    print(len(n))
    var s: Dict[String, Int] = {}
    s["abc"] = 1
    s["12"] = 2
    s["abd"] = 3
    print(s["abc"] + s["12"] + s["abd"])
    print(len(s))
    print("12" in s)
    print("13" in s)
    var tot = 0
    for r in range(20000):
        var e: Dict[Int, Int] = {}
        for k in range(10):
            e[k * 3 - 7] = k
        tot += e[2] + len(e)
        if (r % 3) in e:
            tot += 1
    print(tot)
""", "5017\n46\n5\nTrue\nFalse\n5\n7\n6\n6\n3\nTrue\nFalse\n266666\n")

    # ── A CONTAINER used as a dict key keys by its VALUE
    # (CODEGEN_tuple_dict_key_hashed_by_address). A tuple word reached
    # the dict as a bare address: `(p, os.path.getmtime(p))` built twice hit
    # twice as often as it missed never, so every lookup grew the dict and the
    # self-hosted `mojoc --dump-full fire.py` carried ~16 GB of it.
    #
    # What is asserted here is the whole key path, not one spelling: store,
    # read, `in`, `get(k, default)`, a dict LITERAL key of the same tuple (the
    # two must agree or one dict is two dicts), a NESTED tuple (whose inner
    # list must be walked by value rather than addressed), and — the half that
    # a literal-only test would pass by accident — a key whose string element
    # is built at RUN time from a runtime value, so the two builds of it are
    # different strings at different addresses. That last case is why the
    # string slot is read by the model's own boxed-string discriminator rather
    # than by a pointer-shape test.
    test_gimple_stdout("gimple_tuple_dict_key_is_content_keyed", """\
def main():
    d = {}
    k1 = ("a", 1)
    k2 = ("a", 1)
    k3 = ("a", 2)
    d[k1] = "one"
    d[("b",)] = "tuple1"
    d[(1, 2)] = "ints"
    print(d[k2], d.get(k3, "none"), d[k3] if k3 in d else "none")
    print(d[("b",)], d[(1, 2)], d.get((2, 1), "none"), d.get(("a", 1), "none"))
    d[k1] = "again"
    print(d[k2], len(d))
    lit = {(9, 9): "lit"}
    lit[(9, 9)] = "lit2"
    print(lit[(9, 9)], len(lit))
    n = {}
    n[(("x",), "y")] = 1
    print(n[(("x",), "y")], n.get((("x",), "z"), "none"))
    for name in ["alpha", "beta", "alpha"]:
        e = {}
        e[(name, len(name))] = 1
        print(e[(name, len(name))], len(e))
main()
""", "one none none\ntuple1 ints none one\nagain 3\nlit2 1\n1 none\n"
       "1 1\n1 1\n1 1\n")

    # `for w in PATTERN.findall(text)` on a module-level `re.compile(<literal>)`
    # pattern: the method spelling of `re.findall(PATTERN, text)`. It emitted
    # `mojo_unsupported_iter` and ran zero times (the compiled compiler's own
    # `infra_infer._bound_names_in`, so its int-keyed-dict scan saw nothing).
    test_gimple_stdout("gimple_compiled_pattern_findall_method_loop", """\
import re
_TOK = re.compile(r'[A-Za-z_][A-Za-z0-9_]*')
_PAIR = re.compile(r'(\\w+)=(\\d+)')

def names(x, out):
    if isinstance(x, str):
        for m in _TOK.findall(x):
            out.add(m)

def main():
    out = set()
    names("a, (b_1, c)", out)
    print(sorted(out))
    for k, v in _PAIR.findall("x=1 yy=22"):
        print(k, v)
main()
""", "['a', 'b_1', 'c']\nx 1\nyy 22\n")

    # `d.get(k, default)` on a str-valued dict tests PRESENCE, not truth: an
    # empty-string value is a real value (the self-hosted compiler's root
    # module qualifier is ''), and the presence test must read the first
    # lookup's word rather than probe the dict again (a content-keyed key is
    # consumed by the first lookup).
    test_gimple_stdout("gimple_dict_get_str_hit_empty_string_is_not_a_miss", """\
def main():
    d = {"root": ""}
    print("[" + d.get("root", "dflt") + "]")
    print("[" + d.get("x", "dflt") + "]")
    t = {}
    t[("a", 1)] = ""
    print("[" + t.get(("a", 1), "dflt") + "]")
    print("[" + t.get(("a", 2), "dflt") + "]")
main()
""", "[]\n[dflt]\n[]\n[dflt]\n")

    # The VALUE side of a container-keyed store, and specifically the value
    # KINDS whose setter had no `_kw` twin. `_KW_DICT_FNS` tests the setter's
    # NAME, so `mojo_dict_set_bool` / `_none` / `_struct` /
    # `_other_struct` were not "unsupported": they fell through to the
    # "materialise the key as a decimal string now" arm, which writes the
    # entry in the plain char* key DOMAIN while the matching `_kw` READ looks
    # it up in the content-keyed one. So a bool (or None, or struct) under a
    # container key produced TWO entries for one source-level assignment, and
    # the read saw neither:
    #
    #     d = {}
    #     d[("a",)] = True
    #     print(d[("a",)], len(d))       ->  0 1, want True 1
    #
    # `len(d) == 1` is in the assertion because it is what makes the defect
    # visible rather than invisible: the store "worked", so a check that only
    # looked at the value's shape saw a dict with an entry in it.
    #
    # The 3.5 under a container key is the DOUBLE setter, which DID have a
    # twin, and it is here to pin that the fix did not disturb the arm that was
    # already right. `d[("a",)] = "R"` (a str value) is here for the same
    # reason. What `d[("a",)] = True` still prints — `1` rather than `True` —
    # is the READ side's value kind, which is the remaining half of
    # CODEGEN_dict_slot_read_loses_its_value_kind and is not what this row is
    # about; the row asserts the entry is REACHABLE from every spelling, which
    # is what the missing twin cost. `("a",) in n` is the `None` row's
    # assertion for the same reason: `in` asks the key domain and nothing else,
    # so it is the one spelling of the read that cannot be answered by the
    # value's own accessor (a kind-4 slot's word IS 0).
    #
    # KNOWN WRONG, pinned on purpose so the row stays about reachability: the
    # first line's `1` is the bool VALUE read as an int. CPython prints
    # `True 1`. The read drops the bool kind for every dict, string keys too
    # (`d["a"] = True; print(d["a"])` also prints `1`), so it is the value-kind
    # read gap in CODEGEN_dict_slot_read_loses_its_value_kind, not a container-
    # key defect. Update this expectation when that read lands.
    test_gimple_stdout("gimple_container_keyed_store_reaches_its_own_read", """\
def main():
    b = {}
    b[("a",)] = True
    print(b[("a",)], len(b))
    n = {}
    n[("a",)] = None
    print(("a",) in n, len(n))
    f = {}
    f[(1, 2)] = 3.5
    print(f[(1, 2)], len(f))
    s = {}
    s[(1, 2)] = "R"
    print(s[(1, 2)], len(s))
main()
""", "True 1\nTrue 1\n3.5 1\nR 1\n")

    # The string half of the same seam: a string slot built by a CALL, not a
    # literal. A homogeneous string tuple used to record no kinds, so the key
    # renderer read the slot's word as an int and keyed the dict by the slot's
    # ADDRESS -- two calls to `k("a")` are two addresses, so the read missed.
    # Recording the kinds for a homogeneous string row (`_literal_needs_kinds`)
    # is what lets `mojo_dict_key_for` render the slot by content.
    test_gimple_stdout("gimple_runtime_string_tuple_key_is_content_keyed", """\
def k(s):
    return s + "!"
def main():
    d = {}
    d[(k("a"),)] = "R"
    print(d[(k("a"),)], len(d))
    print(d.get((k("b"),), "none"), len(d))
main()
""", "R 1\nnone 1\n")

    # The module-scope half of the value-type seam: `d = {}` at module level
    # is boxed as int64_t, so its subscript store comes through the untyped
    # dict arm and every bare read of `d` loads a FRESH temp. The store's value
    # type was recorded only on its own temp, so the read answered as int64_t:
    # a double printed its IEEE-754 bits and a string printed its address
    # (`4621537642612260864`, `4372406328` on the same tree). The record is
    # now also keyed by the source name (`_note_global_dict_store`), which
    # `_lower_IdentExpr` carries onto each read. Both halves are read in the
    # same scope as the store, which is the case this covers; the cross-function
    # READ is `gimple_module_dict_value_type_read_in_other_function`.
    # The READ in a function other than the one holding the store: an empty
    # module dict gets its value type from the Phase 1.7 store pre-scan
    # (`_gmi_phase17_collect_appends`'s `_store_hits`), not from a literal.
    test_gimple_stdout("gimple_module_dict_value_type_read_in_other_function", """\
d = {}
d["a"] = "R"
f = {}
f[(1, 2)] = 9.5
b = {}
b["t"] = True
def show():
    print(d["a"], len(d))
    print(f[(1, 2)], len(f))
    print(b["t"], len(b))
def main():
    show()
main()
""", "R 1\n9.5 1\nTrue 1\n")

    test_gimple_stdout("gimple_module_scope_dict_value_type_survives_read", """\
d = {}
d[(1, 2)] = 9.5
print(d[(1, 2)], len(d))
s = {}
s[("a",)] = "R"
print(s[("a",)], len(s))
p = {}
p["k"] = 2.5
print(p["k"], len(p))
def main():
    pass
main()
""", "9.5 1\nR 1\n2.5 1\n")

    # The other half of that doc, and the expensive one: a MISSING tuple key
    # grew the dict by one entry per lookup, which is where ~16 GB of the live
    # set on `mojoc --dump-full fire.py` went (a cache keyed by
    # `(module, name)` re-inserting what it had just looked up, every call).
    # stdout alone cannot see it, so this is the bounded-memory shape: the
    # answer is identical with or without the leak, and only the peak is not.
    #
    # The four keys are built ONCE, before the loop, and only INDEXED inside it.
    # That is deliberate: a tuple LITERAL in the loop allocates a list per
    # iteration and nothing ever frees one, which measures a different (also
    # real, also pre-existing) leak — ~180 B per literal, so 1.2 M of them is
    # ~220 MB on its own — and would swamp the ~78 B per LOOKUP this is here to
    # pin. What has to stay flat across the loop is the key rendering and the
    # dict itself, and those are the only things that move when this test fails.
    test_gimple_bounded_memory("gimple_tuple_dict_key_lookup_does_not_grow", """\
def main():
    keys = [("stable", 0), ("stable", 1), ("stable", 2), ("stable", 3)]
    d = {}
    for i in range(300000):
        d[keys[i % 4]] = i
        d[keys[i % 4]]
        if keys[i % 4] in d:
            d[keys[i % 4]] = i
        d.get(keys[i % 4], 0)
    print(len(d))
    print(d[keys[3]])
main()
""", "4\n299999\n", 40)

    # Printing a container is not an exotic program: it is what a compiler's
    # `--dump` does, what a logging path does, and what this file's own leak
    # instrumentation would do to itself. Every repr walker is a chain of
    # `mojo_str_cat`, each of which allocates a new buffer and leaves both
    # arguments alone, so an N-element container leaked N+1 buffers sized to
    # the text so far (~500 B per `print` of an 8-element list, measured at
    # 99.7 MB for 200000 of them) plus one string per element. Both halves
    # exist in TWO places — the runtime's `mojo_repr_list_*` family and the
    # `_mojo_repr_list`/`_pair`/`_dict`/`_set` the codegen emits into every
    # generated program — and a fix in only one of them leaves the program
    # growing, which is why every shape is printed here rather than just the
    # one the report measured.
    #
    # Each shape is here for a different walker, and between them they cover
    # every branch whose ownership had to be decided: `xs` is the uniform-int
    # runtime walker, `ys` the nested-int-list one, `ps` the pair-list one
    # (runtime-built by `zip`, so its slots go through `mojo_repr_int` /
    # `mojo_repr_str`), `fs` the float one, `d` the emitted `_mojo_repr_dict`,
    # `st` the emitted `_mojo_repr_set`, and `mix` the emitted `_mojo_repr_list`
    # over a heterogeneous list. `MallocScribble` (set by the harness) is what
    # turns a `free()` of one of the two SHARED buffers this runtime returns —
    # `mojo_repr_obj`'s static and `mojo_repr_bool`'s literals — into a wrong
    # answer instead of a silent heap corruption, so a wrong branch here is a
    # red rather than a crash three allocations later.
    #
    # The peak, not the stdout, is the assertion. The text itself is pinned
    # separately by `gimple_container_repr_text_is_unchanged` below, because a
    # repr that printed the wrong thing and leaked nothing would pass this.
    #
    # A TUPLE list is deliberately NOT in the loop. In a full run of this file
    # `ps = [(0, 'a'), (1, 'b')]` prints as two pointer decimals, while the same
    # program run on its own prints `[(0, 'a'), (1, 'b')]` — the compiler's
    # per-process reflection state is shared by every case in the file, so a
    # tuple list's element inference is order-dependent. That is a real thing
    # to know about this harness and the wrong foundation for a memory
    # tripwire, so the pair walkers are covered by the TEXT case below instead
    # (`[(5, 6), (7, 8)]`, `[(1, 'a'), (2, 'b')]`, `zip(...)`) and what is left
    # here is one walker per remaining runtime helper plus all four of the
    # emitted ones.
    #
    # `{1, 2, 3}` covers the emitted `_mojo_repr_set`, and the float in `d` is
    # the branch that used to be a SIGSEGV (`mojo_dict_slot_double`'s own
    # comment) — a shape that crashes cannot be in a loop at all.
    _PRINTED = ('[1, 2, 3, 4, 5, 6, 7, 8]\n'
                '[[1, 2], [3, 4]]\n'
                '[1.0, 2.5]\n'
                "{'a': 1, 'b': 'two', 'c': 3.5}\n"
                '{1, 2, 3}\n'
                "[1, 'two', None]\n")
    test_gimple_bounded_memory("gimple_printed_container_does_not_grow", """\
def main():
    xs = [1, 2, 3, 4, 5, 6, 7, 8]
    ys = [[1, 2], [3, 4]]
    fs = [1.0, 2.5]
    d = {"a": 1, "b": "two", "c": 3.5}
    st = {1, 2, 3}
    mix = [1, "two", None]
    for i in range(60000):
        print(xs)
        print(ys)
        print(fs)
        print(d)
        print(st)
        print(mix)
main()
""", _PRINTED * 60000, 40)

    # …and the SAME leak at a size and a ceiling that can SEE it, which is the
    # half the case above cannot be. Its own docstring says why: "size the loop
    # so the leak, if present, is several times limit_mb", and 40 MB against
    # ~9.6 MB of leaked repr buffers measures nothing.
    #
    # One shape, four times the iterations, and a ceiling that sits between the
    # two answers. Measured on this tree (peak RSS, `/usr/bin/time -l`):
    #
    #     50 000 iterations    2.52 MB with the leak    1.69 MB without
    #   200 000 iterations    4.92 MB with the leak    1.69 MB without
    #
    # i.e. 16.4 B per printed container, flat, exactly the size of the buffer
    # `_mojo_repr_list` `strdup`s and nobody freed. 3 MB therefore passes with
    # ~1.8x headroom and fails by ~1.65x if the free is ever removed, and the
    # run takes 0.7 s.
    #
    # Which helpers may be released at all is `_OWNED_REPR_FNS` in
    # `mojo/backend_gimple/emit_infra.py`, and it is a table rather than a
    # convention because the ownership is not uniform: three helpers return a
    # string LITERAL on some arm (`mojo_repr_bool`, `mojo_bool_to_str`, and
    # `mojo_repr_float`'s nan/inf arms), where a `free` is heap corruption
    # rather than a leak. `MallocScribble=1` is set by
    # `test_gimple_bounded_memory`'s own probe, so a free of the wrong buffer
    # shows up as a scrambled one rather than passing quietly.
    # See the eight `gimple_*_repr_is_released` rows below, which cover the
    # other four consumers of the same walkers.
    test_gimple_bounded_memory("gimple_printed_container_repr_is_released", """\
def main():
    xs = [1, 2, 3]
    for i in range(200000):
        print(xs)
main()
""", "[1, 2, 3]\n" * 200000, 1)

    # …and the FOUR SPELLINGS THAT DO NOT CONSUME AT THE CALL, which is where
    # the rest of this doc's leak was. `print` frees after its last
    # `mojo_print`; the other three hand the walker's buffer to something that
    # COPIES out of it and then throw the buffer away, so the release is owed
    # at the consumer and each consumer needs its own:
    #
    #   `s = str(xs)`   the walker result becomes `s`, and the free is the
    #                   block-scope one at the end of the loop body
    #   `s = repr(xs)`  the same, through `_repr_value`
    #   `s = f"{xs}"`   `mojo_str_cat` copies out of the interpolated part
    #   `s = '%s' % xs` `mojo_str_format_dict` copies out of the whole format
    #
    # All four leaked 12.8 B per iteration, flat over a 4x range, and the
    # `%r`-of-a-dict row leaked 122 B — the buffer, not a fixed overhead.
    # Each is its own row because they are four different consumers of one
    # table, and a fix that reached three of them would pass a single-row
    # test. Ceilings are 1 MB of GROWTH over the empty-program baseline (see
    # `test_gimple_bounded_memory`): the measured leak slope is 12.8 B x 200 000
    # = ~2.6 MB, so 1 MB separates it from a clean run (~0.05 MB of noise),
    # and the loops are 200 000 so the slope has room to show.
    test_gimple_bounded_memory("gimple_str_of_container_repr_is_released", """\
def main():
    xs = [1, 2, 3]
    n = 0
    for i in range(200000):
        s = str(xs)
        n = n + len(s)
    print(n)
main()
""", "1800000\n", 1)
    test_gimple_bounded_memory("gimple_repr_of_container_repr_is_released", """\
def main():
    xs = [1, 2, 3]
    n = 0
    for i in range(200000):
        s = repr(xs)
        n = n + len(s)
    print(n)
main()
""", "1800000\n", 1)
    test_gimple_bounded_memory("gimple_fstring_interpolated_container_is_released", """\
def main():
    xs = [1, 2, 3]
    n = 0
    for i in range(200000):
        s = f"{xs}"
        n = n + len(s)
    print(n)
main()
""", "1800000\n", 1)
    # The MULTI-part spelling too: `f"a{xs}b{xs}"` interpolates the walker
    # TWICE and each copy is a separate allocation, so a fix that released
    # only the last one would still leak at half the rate and still be under
    # the ceiling above. Lengths sum, so the expected total is 2 x 450000.
    test_gimple_bounded_memory("gimple_fstring_two_interpolated_containers_are_released", """\
def main():
    xs = [1, 2, 3]
    n = 0
    for i in range(200000):
        s = f"a{xs}b{xs}"
        n = n + len(s)
    print(n)
main()
""", "4000000\n", 1)
    test_gimple_bounded_memory("gimple_percent_s_of_container_repr_is_released", """\
def main():
    xs = [1, 2, 3]
    n = 0
    for i in range(200000):
        s = "%s" % xs
        n = n + len(s)
    print(n)
main()
""", "1800000\n", 1)
    # The `%r` spelling of the same word-form helper: its per-spec render comes
    # from `mojo_repr_word`, a DIFFERENT fresh-text producer than the row above's
    # `mojo_word_str_or_none`, and the helper releases each render through one
    # ownership flag — so a fix that freed only the `%s` arm's text would still
    # leak here. Before the release landed this row grew with the loop exactly
    # like the one above (the render is copied into the spec piece and then
    # died unreferenced).
    test_gimple_bounded_memory("gimple_percent_r_of_container_repr_is_released", """\
def main():
    xs = [1, 2, 3]
    n = 0
    for i in range(200000):
        s = "%r" % xs
        n = n + len(s)
    print(n)
main()
""", "1800000\n", 1)
    # The dict-keyed `%` primitive, which is a DIFFERENT runtime helper from
    # the repr walkers (`mojo_str_format_dict`, not `_mojo_repr_dict`) and so
    # a second row rather than a variant of the one above: it was missing from
    # the table too, and leaked the whole formatted buffer per call.
    #
    # `'%(k)s' % d` and NOT `'%r' % d`, deliberately: the latter used to not
    # compile at all when `d` was a module-level global (a boxed `int64_t`
    # reaching a `MojoDict *` parameter) and printed a two-character answer
    # when it was a local. Both are FIXED now — the RHS is coerced to
    # `MojoDict *`, and `_repr_value` re-types a boxed container through
    # `_get_actual_type` — but the memory row stays on the keyed spelling
    # because that is the shape whose per-call buffer the release covers.
    # doc/MEMORY.html §8 is explicit that a slope is only evidence when the
    # output is right.
    test_gimple_bounded_memory("gimple_percent_keyed_of_dict_repr_is_released", """\
def main():
    d = {'k': 'v'}
    n = 0
    for i in range(200000):
        s = '%(k)s' % d
        n = n + len(s)
    print(n)
main()
""", "200000\n", 1)

    # …and the three shapes that must NOT be freed, because a `free` of a
    # borrowed or literal buffer is a use-after-free / heap corruption rather
    # than a leak, and `MallocScribble=1` (which
    # `test_gimple_bounded_memory`'s own probe sets) turns that into a
    # scrambled read. A plain string literal is a `_slit_N` pool global;
    # `str("ab")` is the identity (`_stringify_value`'s `char *` arm returns
    # its operand); integer `%` is not the string-concatenation operator at
    # all. Each is flat, so a ceiling here measures "still not freed" and a
    # use-after-free fails it as a crash.
    test_gimple_bounded_memory("gimple_a_literal_and_an_identity_are_not_freed", """\
def main():
    n = 0
    for i in range(200000):
        n = n + len(str("ab")) + len("xy") + (5 % 2) + (i % 7)
    print(n)
main()
""", "1599994\n", 1)

    # The text of every walker above, printed ONCE, against CPython. Separate
    # from the memory case because the memory case would still pass if a repr
    # printed something else and leaked nothing, and because this is the half
    # of the fix that a `free()`-the-wrong-buffer mistake shows up in.
    #
    # `print([1, 'two', None, True, 2.5])` is NOT here: a `True` in a MIXED
    # list prints `1` on this tree, which is
    # CODEGEN_bool_annotated_struct_field_prints_as_int (bool in mixed list
    # prints 1): still open; not this fix, and pinning the wrong text here
    # not this fix, and pinning the wrong text here would make it look settled.
    # `[True, False]` (all-bool, so it routes to `mojo_repr_list_bools`) is
    # here, and so is a bool DICT VALUE (`"f": True` in the dict below): that
    # one is the `kind == 3` branch of `_mojo_repr_dict`, whose only non-owned
    # value in the walker is the `"True"`/`"False"` LITERAL (see the comment
    # above that branch in `mojo/backend_gimple/module_gen.py`). It was absent
    # because `{"d": True}` used to emit a call to a runtime entry point the
    # runtime had deleted, so the program did not compile at all; every store
    # shape now goes through `emit_dict_int_value_store`, and
    # `gimple_dict_of_bool_values` / `gimple_dict_store_shapes_share_one_
    # bool_slot` below pin the tag on all of them. This line pins the TEXT, and
    # the plain `"e"`/`"a"` slots beside it are what a whole-DICT tag would
    # have turned into `True`/`False`.
    test_gimple_stdout("gimple_container_repr_text_is_unchanged", """\
def main():
    print([1, 2, 3, 4, 5, 6, 7, 8])
    print([1.0, 2.5, 3.0])
    print([True, False])
    print([[1, 2], [3, 4]])
    print([(5, 6), (7, 8)])
    print([(1, "a"), (2, "b")])
    print([(1.5, 2)])
    print({"a": 1, "b": "two", "c": 3.5, "e": None, "f": True})
    print({1, 2, 3})
    print({"x", "y"})
    print((1, 2, 3))
    print([(1,), (2,)])
    print((5,))
    print(zip([0, 1], ["a", "b"]))
    print(b"ab".split(b"a"))
    d = {"f": 3.5}
    print(d["f"])
main()
""", "[1, 2, 3, 4, 5, 6, 7, 8]\n"
       "[1.0, 2.5, 3.0]\n"
       "[True, False]\n"
       "[[1, 2], [3, 4]]\n"
       "[(5, 6), (7, 8)]\n"
       "[(1, 'a'), (2, 'b')]\n"
       "[(1.5, 2)]\n"
       "{'a': 1, 'b': 'two', 'c': 3.5, 'e': None, 'f': True}\n"
       "{1, 2, 3}\n"
       "{'x', 'y'}\n"
       "(1, 2, 3)\n"
       "[(1,), (2,)]\n"
       "(5,)\n"
       "[(0, 'a'), (1, 'b')]\n"
       "[b'', b'b']\n"
       "3.5\n")

    # The generated STRUCT field dump (`_mojo_repr_<Struct>`), which reaches
    # this through the element-repr shim — a struct-allocated value carries no
    # runtime type tag, so `print(p)` alone would not get here
    # (`mojo_repr_obj`'s `<object at 0x...>`), and the list is what supplies the
    # answer.
    #
    # Its cat chain released its LEFT operand and nothing else, so every field's
    # own string survived the print: six fields here, so six leaked buffers per
    # line, 176.7 B/iteration measured over a 4x range of loop counts against
    # 80.4 after. Each field shape carries its OWN ownership answer now, decided
    # where the expression is built: `mojo_repr_int`/`_str`/`_float` strdup or
    # malloc, `_mojo_generic_elem_repr` owns its return on every branch, a
    # `"True"`/`"None"` literal does not, and a NON-NULLABLE container field is
    # released only when its pointer is there (a null list renders as a literal
    # `"[]"` in every `mojo_repr_list_*` helper, so freeing that would be a
    # crash). The nullable spellings get their `"None"` fallback from one
    # `_mojo_repr_none()`, which is what lets a mixed ternary have ONE answer.
    #
    # `ps` is hoisted out of the loop ON PURPOSE: `[p]` would allocate a fresh
    # list per iteration and measure that instead (~310 B/iteration, and it is
    # a different defect). The residual 80.4 B/iteration this case still shows
    # is also not the struct dump — it is the top-level repr result `print` asks
    # for and never frees, which a plain `print([1, 2, 3])` loop leaks too (16.4
    # B/iteration) and which `gimple_printed_container_does_not_grow`'s 40 MB
    # ceiling is too loose to see. Filed, not fixed here:
    # the repr-walker ownership family; all four consumers are pinned below.
    _P_REPR = ("[P(n=7, f=1.5, s='hi', l=[1, 2], d={'a': 1}, inner=Inner(k=3))]\n")
    # The classes are @dataclass so the reflective FIELD dump is this class's
    # repr (a class with neither dunder and no decorator now prints CPython's
    # `<module.P object at 0x...>`, which contains an address and cannot be the
    # expected text of a 100000-line memory check). The test's subject is the
    # repr walker's allocation behaviour, which the field dump exercises.
    test_gimple_bounded_memory("gimple_printed_struct_repr_does_not_grow", """\
from dataclasses import dataclass

@dataclass
class Inner:
    def __init__(self):
        self.k = 3

@dataclass
class P:
    def __init__(self):
        self.n = 7
        self.f = 1.5
        self.s = "hi"
        self.l = [1, 2]
        self.d = {"a": 1}
        self.inner = Inner()

def main():
    p = P()
    ps = [p]
    for i in range(100000):
        print(ps)
main()
""", _P_REPR * 100000, 14)

    # ── `with C():` with no `as` target still runs `__exit__`
    # (“`with C():` with no `as` target never calls `__exit__` in the compiled path”, deleted with that fix).
    # The five index-parallel lists `_gen_stmt_WithStmt` accumulates per with
    # item were appended from inside `if item.alias is not None:`, so the
    # no-`as` spelling registered nothing: `__enter__` was called, the body ran,
    # and NO teardown was emitted at all — not a wrong `__exit__` argument, no
    # teardown. On a lock that wedges every other process for the life of the
    # tree.
    #
    # It has to RUN to be a test: the generated C is well-formed either way and
    # the body's own output is identical, which is why `test_runtime_diff.py`'s
    # A/B engine comparison cannot see it. `__exit__` prints, so its absence is
    # in stdout. Both spellings are in one program because the fix is exactly
    # "the no-`as` spelling registers like the other one", and the loop is here
    # because a per-iteration teardown leak is what the bug was FOR.
    test_gimple_stdout("gimple_with_no_as_target_still_calls_exit", """\
class Lock:
    def __init__(self, name):
        self.name = name
        self.held = 0
    def __enter__(self):
        self.held = self.held + 1
        print("enter", self.name, self.held)
        return self.held
    def __exit__(self, t, v, tb):
        self.held = self.held - 1
        print("exit", self.name, self.held)

def work():
    l = Lock("A")
    with l:
        print("body no as")
    with l as n:
        print("body as", n)
    print("held after both", l.held)

def loop():
    for i in range(3):
        with Lock("B"):
            print("loop body", i)

def main():
    work()
    loop()
main()
""", "enter A 1\nbody no as\nexit A 0\nenter A 1\nbody as 1\nexit A 0\n"
       "held after both 0\n"
       "enter B 1\nloop body 0\nexit B 0\n"
       "enter B 1\nloop body 1\nexit B 0\n"
       "enter B 1\nloop body 2\nexit B 0\n")

    # ── An unannotated integer local is 64-bit (“CODEGEN: an unannotated integer local is a 32-bit `int`, not a 64-bit `Int`”).
    # `var a = 0` used to be a 32-bit `int`, so the accumulator wrapped at 2^31 while
    # `var b: Int = 0` and CPython both reached 6000000000.
    test_gimple_stdout("gimple_unannotated_integer_local_is_64_bit", """\
def main():
    var a = 0
    var b: Int = 0
    for i in range(3):
        a += 2000000000
        b += 2000000000
    print(a)
    print(b)
    var c = 1
    for i in range(40):
        c = c * 2
    print(c)
    var d = 5
    d = d * 1000000000
    print(d)
""", "6000000000\n6000000000\n1099511627776\n5000000000\n")

    # `var s: Set[Int] = {}` — an empty `{}` is a dict DISPLAY, so resolving
    # the binding from the initializer alone declared `s` a `MojoDict` and
    # stack-allocated dict storage for it. `s.add(i)` then dispatched against
    # a dict header and silently did nothing, `i in s` was False and `len(s)`
    # was 0, all with exit 0; where the body needed the set's real kind the
    # same program instead hard-refused ("cannot coerce MojoDict * to
    # MojoSet *") depending on what else it contained. An empty literal is
    # evidence for no container kind at all, so the annotation decides —
    # through all three places that used to answer from the display alone
    # (the owned-local storage decision, the declaration's ctype, and the
    # coercion). The three spellings are `var s: Set[Int] = {}` (VarDecl),
    # the bare annotated `s: Set[Int] = {}` (an AssignStmt carrying the
    # annotation), and the same with strings.
    test_gimple_stdout("gimple_annotated_set_from_empty_braces", """\
def main():
    var s: Set[Int] = {}
    var acc = 0
    for i in range(10):
        s.add(i % 5)
    for i in range(10):
        if (i % 7) in s:
            acc += 1
    print(acc)
    print(s)
    print(len(s))
    print(0 in s)
    print(9 in s)

main()
""", "8\n{0, 1, 2, 3, 4}\n5\nTrue\nFalse\n")

    test_gimple_stdout("gimple_annotated_set_from_empty_braces_unannotated_spelling", """\
def main():
    s: Set[String] = {}
    s.add("a")
    print(s)
    print(len(s))
    print("a" in s)
    print("b" in s)
    var t: Set[Int] = Set[Int]()
    t.add(3)
    print(t)
    print(3 in t)
    d: Dict[String, Int] = {}
    d["k"] = 1
    print(d)

main()
""", "{'a'}\n1\nTrue\nFalse\n{3}\nTrue\n{'k': 1}\n")

    # A `List[String]` filled only from a CALLEE read back as ints: the
    # element type of a list is otherwise recorded by its `append` sites,
    # and a caller that only sees the list through a call has none — so
    # `kept[0]` was typed int64_t, `len(kept[0])` read the string pointer's
    # bits as a header (6581285), `print(kept[0])` formatted the pointer
    # with %ld, and only the comparison still worked because it dispatched
    # on the string-literal side. The declaration's own annotation is real
    # evidence and is now honoured on all three paths that can consume a
    # binding statement: the two ordinary statement paths, and the
    # owned-local stack allocation that swallows `kept: List[String] = []`
    # whole (which is the shape this very program takes, because `[]` is an
    # empty constructor) and which had no element-type seeding at all.
    # `other` is the control that stays broken and is NOT asserted as
    # correct: an unannotated `other = []` genuinely has no static evidence
    # anywhere, which is what the cross-call element-type contract is for.
    test_gimple_stdout("gimple_annotated_list_string_filled_in_a_callee", """\
def fill(kept):
    kept.append("cde")

def main():
    kept: List[String] = []
    fill(kept)
    print(len(kept[0]))
    print(kept[0])
    print(kept[0] == "cde")
    for k in kept:
        print(k)
        print(len(k))
    ints: List[Int] = []
    ints.append(7)
    print(ints[0] + 1)
    print(f"{kept[0]}")

main()
""", "3\ncde\nTrue\ncde\n3\n8\ncde\n")

    # The same annotation→element-type rule on the THIRD path that can
    # consume a binding statement: a bracketed declaration with NO
    # initializer (`var s: List[String]`, real Mojo's "must assign before
    # use" form, which this codegen deliberately does not auto-allocate --
    # see the VarDecl path's own note) that a later statement then binds.
    # That copy was a third hand-written twin of the same computation and
    # had drifted: it tested `ctype == 'MojoList *'`, so a `Set[T]`
    # declared the same way got no element type at all, where the other
    # two paths answer for both kinds. It is now the shared helper
    # (`_annotation_container_elem_type`, the function whose own docstring
    # says it is the ONE place this rule lives), so all three cannot
    # disagree again. Every value here is already right -- the set literal
    # and the list literal each record their own element types on the way
    # in -- so this pins the CONSOLIDATION, not a fix, and the set is the
    # half the drift would have lost.
    test_gimple_stdout("gimple_annotated_container_elem_type_noinit_decl", """\
def main():
    var s: List[String]
    s = ["abc", "de"]
    print(s[0])
    print(len(s[0]))
    for k in s:
        print(k)
        print(len(k))
    var t: Set[String]
    t = {"abc", "de"}
    print(len(t))
    for k in t:
        print(k)
        print(len(k))
    var u: List[Int]
    u = [7, 8]
    print(u[0] + 1)
    var d: Dict[String, Int]
    d = {"a": 1}
    print(d["a"] + 1)

main()
""", "abc\n3\nabc\n3\nde\n2\n2\nabc\n3\nde\n2\n8\n2\n")

    # A dynamically-set attribute whose value is a STRING, read back through
    # every spelling. The struct declared no such field, so the field-scan
    # pass minted a phantom one — and minted it `int`, because that is the
    # "nothing is known about this member" answer and a read-only phantom is
    # the case it is right for. A member that IS assigned is not read-only,
    # and storing a `char *` through a 4-byte `int` field truncates it: the
    # read printed the low 32 bits of the string's address as a decimal, and
    # `len(o.x)` then dereferenced that truncated value and SEGFAULTED. The
    # minted field's type now comes from the value assigned to it (pointer-
    # shaped and floating answers only, so a member assigned an ordinary
    # integer keeps exactly the declaration it always had). `o.n` is that
    # control. `getattr` is the same read by a different spelling, and it
    # needed its own fix: the value was already in the field (the generated
    # `_mojo_getattr_C` reads it) and only the call site's cast was missing,
    # which is gated on the self-hosted source because a bare by-NAME field
    # lookup is unsound for an arbitrary receiver. The receiver's OWN
    # declared field is sound, and is what `o.x` already used, so the two
    # spellings now agree by construction.
    test_gimple_stdout("gimple_dynamic_attribute_string_keeps_its_type", """\
class C:
    pass

def main():
    o = C()
    o.x = "hello"
    o.n = 5
    print(o.x)
    print(len(o.x))
    print(f"{o.x}")
    print(str(o.x))
    print("%s" % o.x)
    print(o.x == "hello")
    print(o.n)
    print(o.n + 1)
    print(getattr(o, "x", ""))

main()
""", "hello\n5\nhello\nhello\nhello\nTrue\n5\n6\nhello\n")

    # ── Struct methods get the same ownership treatment as plain functions, and the typed

    # empty constructors `List[T]()` / `Dict[K, V]()` / `Set[T]()` are containers like `[]`/`{}`:
    # stack-homed when they do not escape, freed at scope exit when they must live on the heap.
    # A method that stores a local into `self` (or returns it) must NOT free it.
    test_gimple_bounded_memory("gimple_struct_method_locals_and_typed_constructors_are_owned", """\
struct Acc:
    var total: Int
    var held: List[Int]

    def __init__(out self):
        self.total = 0
        self.held = List[Int]()

    def work(mut self, n: Int):
        for i in range(n):
            var l = [i, i + 1, i + 2]
            var d: Dict[Int, Int] = {}
            d[i] = i
            var s = String("k") + String(i)
            self.total += len(l) + len(d) + len(s)

    def build(self, n: Int) -> Int:
        var l = List[Int]()
        for i in range(n):
            l.append(i)
        var e = Dict[Int, Int]()
        e[1] = 2
        var t = Set[Int]()
        t.add(3)
        return len(l) + len(e) + len(t)

    def remember(mut self, n: Int):
        var l = List[Int]()
        l.append(n)
        self.held = l

    def make(self, n: Int) -> List[Int]:
        var l = List[Int]()
        l.append(n)
        return l

def main():
    var a = Acc()
    for r in range(200000):
        a.work(6)
        a.total += a.build(5)
    a.remember(41)
    var m = a.make(7)
    print(a.total)
    print(a.held[0])
    print(m[0])
    print(len(a.held) + len(m))
""", "8600000\n41\n7\n2\n", 40)

    # ── A struct instance that is an owned local and never escapes lives in the frame
    # (`_init_P (&storage)`), not on the heap; one that is returned or stored in a list is
    # still heap-allocated and must survive its function (the runner scribbles freed memory).
    test_gimple_bounded_memory("gimple_owned_struct_locals_live_in_the_frame", """\
struct P:
    var x: Int
    var y: Int

    def __init__(out self, x: Int, y: Int):
        self.x = x
        self.y = y

    def sum(self) -> Int:
        return self.x + self.y

def work(n: Int) -> Int:
    var t = 0
    for i in range(n):
        var p = P(i, i + 1)
        t += p.sum()
        var q = P(p.y, p.x)
        t += q.x - q.y
    return t

def once(k: Int) -> Int:
    var p = P(k, 2)
    return p.sum()

def make(k: Int) -> P:
    var p = P(k, 5)
    return p

def keep(k: Int, out_list: List[P]):
    var p = P(k, 9)
    out_list.append(p)

def main():
    print(work(4))
    var total = 0
    for r in range(300000):
        total += work(6) % 1000 + once(r % 10)
    print(total)
    var m = make(3)
    var kept: List[P] = []
    for k in range(3):
        var p = P(k, 9)
        kept.append(p)
    print(m.x + m.y)
    print(kept[0].y + kept[1].x + kept[2].sum())
""", "20\n14550000\n8\n21\n", 40)

    # ── A dict owns its key strings: a key that escapes by iteration (`for k in d: out.append(k)`)
    # must keep the dict from being freed, or the returned list dangles (the runner scribbles freed
    # memory and a second allocation reuses the block). Real: fire_compiler's Parser._parse_paren_args.
    test_gimple_stdout("gimple_dict_key_escaping_by_iteration_is_not_freed_with_the_dict", """\
def pairs(n: Int) -> List[String]:
    var keywords: Dict[String, Int] = {}
    keywords["alpha" + String(n)] = n
    keywords["beta" + String(n)] = n + 1
    var out: List[String] = []
    for k in keywords:
        out.append(k)
    return out

def main():
    var a = pairs(1)
    var b = pairs(2)
    var junk = String("zzzzzzzzzzzz") + String(7)
    print(len(a))
    print(a[0])
    print(a[1])
    print(b[0])
""", "2\nalpha1\nbeta1\nalpha2\n")

    # ── Iterating a Dict[Int, V] yields integer keys (“CODEGEN: iterating a `Dict[Int, V]` yields the keys as strings”).
    # The keys used to come back as decimal STRINGS typed `char *`, so `ks += k` added
    # pointers. Covers `for k in d`, `.keys()`, `.items()` (pair and unpacked forms, a
    # parameter) and a string-keyed dict reusing the loop name (which must stay strings).
    test_gimple_stdout("gimple_int_keyed_dict_iteration_yields_ints", """\
def total(d: Dict[Int, Int]) -> Int:
    var t = 0
    for k, v in d.items():
        t += k * 100 + v
    return t

def main():
    var d: Dict[Int, Int] = {}
    d[5] = 50
    d[7] = 70
    d[1] = 10
    var ks = 0
    for k in d:
        ks += k
    print(ks)
    var tot = 0
    for kv in d.items():
        tot += kv[0] + kv[1]
    print(tot)
    var t2 = 0
    for kv in d.items():
        t2 += kv.key * 2
    print(t2)
    var t3 = 0
    for k in d.keys():
        t3 += k
    print(t3)
    print(total(d))
    var s: Dict[String, Int] = {}
    s["a"] = 1
    for k in s:
        print(k)
""", "13\n143\n26\n13\n1430\na\n")

    # ── zip() / dict.items() pair shapes ───────────────────────────────
    # zip and dict.items() yield TUPLES. Unmarked, they printed as
    # `[[1, 3], [2, 4]]`; and a pair's first slot is a real value (the 0
    # INDEX of the first pair), which the generic element repr answers
    # "None" for, giving `[(None, 2), (1, 3)]`.
    test_gimple_stdout("gimple_zip_value_pairs_are_tuples", """\
print(zip([0, 1], [2, 3]))
""", "[(0, 2), (1, 3)]\n")

    test_gimple_stdout("gimple_dict_items_pairs_are_tuples", """\
print({"a": 1}.items())
""", "[('a', 1)]\n")

    # ── zip_longest's PADDED slot: the one thing a loop's own element read
    # cannot supply ──────────────────────────────────────────────────────
    #
    # A padded slot holds CPython's `fillvalue`, which DEFAULTS to `None`, and
    # this model's `None` is a per-domain zero: 0 in an integer slot
    # (`print(None)` answers `0` here, so an integer slot's padded row is
    # right modulo that one convention) and NULL in a string slot
    # (`mojo_print`'s own rule). A FLOATING-POINT slot has neither, and the
    # old `(double)0` fill answered `0.0` where CPython answers `None` — a
    # number no source wrote, indistinguishable from a real `0.0` the
    # sequence held. So that row now raises, naming the domain, from inside
    # the loop and only on the row that IS padded: the equal-length float
    # case below pads nothing and has to keep working, which is why the
    # refusal is not a shape-level one.
    #
    # The first program is the ORACLE for the second and third, so the
    # expectations here are CPython's own answers rather than strings this
    # file has to keep in sync by hand.
    test_gimple_matches_cpython("gimple_zip_longest_pads_every_domain_it_can", """\
import itertools
for a2, b2 in itertools.zip_longest(["x"], ["y", "z"]):
    print(a2, b2)
for a3, b3 in itertools.zip_longest(["x", "w"], ["y"], fillvalue="-"):
    print(a3, b3)
for a4, b4 in itertools.zip_longest(["x", "w"], ["y"], fillvalue=None):
    print(a4, b4)
for a5, b5 in itertools.zip_longest([1.5, 2.5], [9.0], fillvalue=0.0):
    print(a5, b5)
for a6, b6 in itertools.zip_longest([1, 2], [3], fillvalue=0):
    print(a6, b6)
""")

    # An INTEGER slot's padded row is this model's `None` — 0 — and CPython's
    # is `None`, so this one program cannot be an oracle comparison and is
    # pinned by hand. That divergence is `print(None)`'s own convention on
    # this path (measured: `print(None)` answers `0`, and `print(x is None)`
    # tests the same 0), not a gap in the padding: an absent integer is
    # spelled 0 everywhere else on this backend too.
    test_gimple_stdout("gimple_zip_longest_an_integer_slot_pads_with_zero", """\
import itertools
for a, b in itertools.zip_longest([1, 2], [3]):
    print(a, b)
""", "1 3\n2 0\n")

    # The float slot, unpadded: the refusal is on the padded ROW, not on the
    # shape, so this program is CPython's answer unchanged. A refusal
    # emitted before the loop would take this down on its first line, which
    # is what makes this the test for WHERE the raise is.
    test_gimple_matches_cpython("gimple_zip_longest_an_unpadded_float_slot_is_fine",
                                """\
import itertools
for a, b in itertools.zip_longest([1.5, 2.5], [9.0, 8.0]):
    print(a, b)
""")

    # The refusal is a BUILD refusal on this backend, not a raise emitted into
    # the loop body: `work/formal31-5` answered this construct by emitting
    # `mojo_raise_not_implemented` on the padded row, and the arm above pins
    # the build refusal instead — a program that builds and then exits 1 is
    # the shape this path calls a wrong answer wearing a runtime error's
    # clothes. Same program, same reason, the refusal point this backend uses.
    test_gimple_build_refusal(
        "gimple_zip_longest_a_padded_float_slot_raises", """\
import itertools
for a, b in itertools.zip_longest([1.5, 2.5, 3.5], [9.0]):
    print(a, b)
""", "a padded `double` slot has no value that means `absent`")

    # Regression (a padded zip_longest struct slot was a NULL the body
    # dereferenced: SIGSEGV on a member write, fixed by the `_nullable_ptrs`
    # recording in emit_loops.py): a member read through a padded struct-pointer slot must take the None-aware
    # dynamic path (not a raw -> dereference) when the slot can hold NULL.
    test_gimple_runtime_error(
        "gimple_zip_longest_struct_padded_slot_member_read_is_none_aware", """\
struct StackItem:
    var peek: Bool = False
import itertools
def main():
    var inputs = [StackItem(), StackItem(), StackItem()]
    var outputs = [StackItem()]
    for input, output in itertools.zip_longest(inputs, outputs):
        input.peek = output.peek = True
    print("done")
main()
""", "AttributeError")

    # The READ twin of the case above: `output.peek` on a padded struct slot
    # is a member read through a NULL pointer, which must take the None-aware
    # dynamic dispatch (AttributeError), not a raw `->` dereference (SIGSEGV).
    # The write-only program above never reads the slot, so it could not see
    # a read path that had lost its guard.
    test_gimple_runtime_error(
        "gimple_zip_longest_struct_padded_slot_member_read_is_none_aware_read", """\
struct StackItem:
    var peek: Bool = False
import itertools
def main():
    var inputs = [StackItem(), StackItem(), StackItem()]
    var outputs = [StackItem()]
    for input, output in itertools.zip_longest(inputs, outputs):
        print(input.peek, output.peek)
    print("done")
main()
""", "AttributeError")

    # A fillvalue outside the slot's own domain is the same wrong answer in a
    # second spelling: CPython hands every slot the value as given, so this
    # prints `b 5` where the old `(int64_t)(0.0)` fill printed `b 0`. The
    # string slot's half is here too, and it is the one that used to be a
    # refusal for the WRONG reason (`fillvalue=None` spelled out is the
    # default, not a fill) — see the program above.
    # …and the same shape at BUILD time, for the same reason as the row above.
    # `b` is an integer slot and the loop runs three times over a sequence of
    # two, so the fill IS selected into it; `a` is a float slot the float fill
    # matches, so only the second slot is the question.
    test_gimple_build_refusal(
        "gimple_zip_longest_a_cross_domain_fill_is_refused", """\
import itertools
for a, b in itertools.zip_longest([1.5, 2.5], [7], fillvalue=0.0):
    print(a, b)
""", "`fillvalue` is double and cannot fill an integer sequence")


    # A pair's VALUE slot kept no kind, so every reader of it guessed: the
    # zero word printed `None` (the generic element repr's `val == 0` arm, right
    # for a NULL pointer slot and wrong for a dict value, since `None` is stored
    # as 0 with kind 4 and a plain `0` as 0 with kind 0), a bool printed 1, and
    # a float's IEEE-754 bits are a POINTER-SHAPED word, so `print({'a': 1.5}
    # .items())` SIGSEGVed in mojo_read_type_tag_safe — exit -11, no output.
    # `mojo_dict_items` now records the slot's own value kind on each pair via
    # `mojo_list_set_elem_repr`, the channel both pair walkers already ask for
    # slot 1, and `mojo_dict_slot_repr` is the one implementation both they and
    # the emitted `_mojo_repr_dict` render through. The MIXED dict is in the same
    # program on purpose: the thunk is chosen per pair, so one repr function for
    # the whole dict would get only half of these right.
    # A closure value stored in a MODULE-SCOPE name, and then both printed and
    # called. Two build failures used to meet here and neither was an answer,
    # which is why it was survivable: `_root_globals` minted no field for `f`
    # (the global's inferred type is `MojoBoundMethod *`, and the pre-scan that
    # declares the struct's fields had no row for it), and the CALL read the
    # bare `f` while every other read in the same block went through
    # `_root_globals.f` — so even with the field declared it would have read an
    # undeclared local. `print(f)` is a pointer decimal rather than CPython's
    # `<function outer.<locals>.inner at 0x...>`; that is a FUNCTION-VALUE
    # repr gap with no doc of its own, and the two lines below are here for the
    # field and the call, not for it.
    test_gimple_stdout("gimple_module_scope_closure_value_is_declared_and_callable", """\
def outer(a):
    def inner(x):
        return x + a
    return inner

f = outer(3)
print(f(10))
print(f(4))
""", "13\n7\n")

    test_gimple_stdout("gimple_module_scope_global_bound_to_container_returning_call", """\
def mk():
    return {"a": 1}
f = mk()
print(f["a"])
""", "1\n")
    # The container-returning-call globals in ONE program, against CPython.
    # `mk` (dict) and `mkl` (list) are the two fixtures the bug doc named;
    # `pick` returns a dict on one path and a list on the other, so its
    # return type is not a single container and its global must keep the
    # boxed `int64_t` field rather than being narrowed to either pointer.
    # Each of the four globals is stored and read back through its field
    # (`_root_globals.NAME`), so a store that is not boxed to match the
    # declared field fails here at gcc, not silently at runtime.
    test_gimple_stdout("gimple_module_scope_global_bound_to_container_returning_calls_one_program", """\
def mk():
    return {"a": 1}
def mkl():
    return [1, 2]
def pick(n):
    if n:
        return {"a": 7}
    return [9, 8]
f = mk()
g = mkl()
h = pick(1)
k = pick(0)
print(f["a"])
print(g[1])
print(h["a"])
print(k[0])
""", "1\n2\n7\n9\n")

    test_gimple_stdout("gimple_dict_items_value_kinds_survive", """\
def c() -> dict:
    return {"mid": 0}
print(sorted(c().items()))
print({"a": 1}.items())
print({"a": None}.items())
print({"a": True}.items())
print({"a": False}.items())
print({"a": 1.5}.items())
print({"a": "x"}.items())
print({"a": 0, "b": None, "c": True, "d": 1.5}.items())
for k, v in {"a": 0}.items():
    print(k, v)
print(list({"a": 0}.values()))
print(list({"a": 1.5}.values()))
""", "[('mid', 0)]\n"
       "[('a', 1)]\n"
       "[('a', None)]\n"
       "[('a', True)]\n"
       "[('a', False)]\n"
       "[('a', 1.5)]\n"
       "[('a', 'x')]\n"
       "[('a', 0), ('b', None), ('c', True), ('d', 1.5)]\n"
       "a 0\n"
       "[0]\n"
       "[1.5]\n")
    # `for (v) in d.items():` binds ONE name to the whole [key, value] pair,
    # and the variable carried no evidence that it is a 2-element list, so
    # `print(v)` / `str(v)` / an f-string reached the scalar `mojo_str_from_int`
    # path with a `MojoList *` in hand and printed the pair's HEAP ADDRESS --
    # a different decimal on every run, which is also exactly what breaks
    # bootstrap's stage2-vs-stage3 byte-identity check. `v.key` / `v.value` are
    # the two spellings that already worked and must keep working, so they are
    # in the same program: a fix to the variable's repr that broke either would
    # show up here. See
    # CODEGEN_dict_items_pair_valued_loop_var_prints_as_pointer.
    test_gimple_stdout("gimple_dict_items_pair_var_prints_as_a_pair", """\
def ints():
    d = {"a": 1, "b": 2}
    for (v) in d.items():
        print(v)
        print(str(v))
        print(f"{v}")
        print(v.key, v.value)

def strs():
    d = {"a": "x", "b": "y"}
    for (v) in d.items():
        print(v)

def main():
    ints()
    strs()
""", "('a', 1)\n('a', 1)\n('a', 1)\na 1\n"
       "('b', 2)\n('b', 2)\n('b', 2)\nb 2\n"
       "('a', 'x')\n('b', 'y')\n")

    # `d.pop(k, default)` answers the DEFAULT on a miss. `mojo_dict_pop_int`
    # had no `dflt` parameter, so the `-1` the source wrote was never lowered
    # and every miss came back 0 -- a real value in this model, so a "remove
    # if present, else report absence" idiom got a plausible number with exit
    # 0. `d.pop(k)` with no default is correct today (it raises KeyError), so
    # this is specifically the two-argument form; and a str-valued dict needs
    # the `mojo_dict_pop_str` reader or its value pops as a pointer decimal.
    # See “CODEGEN: `d.pop(k, default)` returns 0 on a MISS” and
    # “A dict's value accessor is guessed from the DEFAULT argument”.
    test_gimple_stdout("gimple_dict_pop_default_on_a_miss", """\
def main():
    d = {}
    d["a"] = 1
    print(d.pop("a", -1))
    print(d.pop("a", -1))
    print(d.pop("zz", -1))
    s = {"k": "hello"}
    print(s.pop("k"))
    print(s.pop("k", "dflt"))
""", "1\n-1\n-1\nhello\ndflt\n")

    test_gimple_stdout("gimple_enumerate_start_and_strings", """\
print(list(enumerate([7, 8], 1)))
print(list(enumerate(["a", "b"])))
print(list(enumerate(["a", "b"], start=5)))
""", "[(1, 7), (2, 8)]\n[(0, 'a'), (1, 'b')]\n[(5, 'a'), (6, 'b')]\n")

    # The BYTES value form: the pair spec's second slot is `MojoBytes *`,
    # which `_list_repr_fn`'s pair branch had no arm for, so the list routed
    # to the generic `mojo_repr_list_pairs` and its int fallback printed the
    # element's pointer as a decimal ADDRESS (`[(0, 4309868608), ...]`).
    # `mojo_repr_list_pairs_b` reads slot 1 through the bytes renderer. The
    # str/int value forms and the two-target for-loop form already worked and
    # are pinned here as guards (2026-12-16 fix).
    test_gimple_stdout("gimple_enumerate_value_bytes_pair_repr", """\
print(list(enumerate([b'a', b'b'])))
print(list(enumerate([7, 8])))
print(list(enumerate(['a', 'b'])))
for i, v in enumerate([b'a', b'b']):
    print(i, v)
""", "[(0, b'a'), (1, b'b')]\n[(0, 7), (1, 8)]\n"
       "[(0, 'a'), (1, 'b')]\n0 b'a'\n1 b'b'\n")

    # The `for` and comprehension forms were already right — pinned so the
    # value-position work cannot regress them.
    test_gimple_stdout("gimple_enumerate_for_and_comprehension_unchanged", """\
for i, v in enumerate([7, 8]):
    print(i, v)
print([i for i, v in enumerate([7, 8])])
print([v for i, v in enumerate([7, 8], 3)])
""", "0 7\n1 8\n[0, 1]\n[7, 8]\n")

    # 15c. ... and a module's OWN `def String(...)` still wins over the
    # builtin alias (the same shadowing guarantee `str`/`enumerate`/
    # `hasattr` already have).
    test_gimple_stdout("gimple_capitalized_constructor_shadowing", """\
def String(v):
    return "shadowed"

print(String(7))
""", "shadowed\n")

    # 16. Same two-param concat shape, but called DIRECTLY inline inside the
    # f-string's `{...}` interpolation — no intermediate variable at all.
    # CODEGEN_untyped_param_string_direct_fstring_call: an f-string
    # interpolation's `{expr}` sub-expression is raw source text kept inside
    # the StringLiteral node, only parsed at actual codegen time — it was
    # invisible to the earlier cross-call scalar-contract call-site scan
    # (_collect_calls/_calls_in_stmts) that the `y = g(...)` shape above
    # goes through, so `g`'s param/return types never got corrected from
    # int64_t to char* for this shape specifically.
    test_gimple_stdout("gimple_untyped_param_string_direct_fstring_call", """\
def g(a, b):
    return a + b
print(f"result: {g('a', 'b')}")
""", "result: ab\n")

    test_gimple_stdout("gimple_print_double_python_repr", """\
def main():
    x = 2.0 * 2.5
    print(x)
    print(10.0)
    print(1.0e20)
    print(0.1 + 0.2)
    print([x, 1.5])
""", "5.0\n10.0\n1e+20\n0.30000000000000004\n[5.0, 1.5]\n")

    # A float literal that OVERFLOWS to infinity still has to be emitted as
    # C. `repr(float('inf'))` is the PYTHON name `inf`, which gcc reported as
    # "'inf' undeclared" (bug:CODEGEN_inf_undeclared, from
    # mojo/test/mojo-integration/floats.mojo). `-999e9000` covers the sign,
    # and `inf - inf` the NaN reached from two such literals.
    test_gimple_stdout("gimple_nonfinite_float_literals", """\
def main():
    print(999e9000)
    print(-999e9000)
    print(0.0 - 999e9000)
    print(999e9000 - 999e9000)
""", "inf\n-inf\n-inf\nnan\n")

    test_gimple_stdout("gimple_nonfinite_float_in_list", """\
def main():
    print([999e9000, -999e9000])
""", "[inf, -inf]\n")

    # 17. Dynamic-attribute Steps 1-4 (bugs/hard/CODEGEN_dynamic_attribute_
    # on_generic_object.md): a genuinely NEW attribute set on an opaque
    # object (real per-object storage, not a silent no-op) and a MISSING
    # dynamic attribute raising a real, catchable AttributeError (not the
    # old silent-0 stub) -- both required for this doc's own minimal repro
    # (`try: x = cls.__slot_names__ except AttributeError: ...`) to behave
    # correctly, not merely "stop erroring at compile time". Checks the
    # first call takes the except branch (miss, initializes), and a SECOND
    # call with the same object takes the fast path and sees the value the
    # first call actually stored -- confirms mojo_setattr's storage is
    # real and persists per-object, not just that mojo_raise_attribute_
    # error fires once.
    test_gimple_stdout("gimple_dynamic_attribute_real_storage_and_attributeerror", """\
class Holder:
    pass


def get_or_init(cls):
    try:
        slotnames = cls.__slot_names__
        print("fast path, got:", len(slotnames))
    except AttributeError:
        print("miss, initializing")
        slotnames = cls.__slot_names__ = []
    slotnames.append("x")
    return slotnames


def main():
    h = Holder()
    r1 = get_or_init(h)
    print("after first call:", len(r1))
    r2 = get_or_init(h)
    print("after second call:", len(r2))


main()
""", "miss, initializing\nafter first call: 1\nfast path, got: 1\nafter second call: 2\n")

    # 18. Sub-case C (bugs/hard/CODEGEN_dynamic_attribute_on_generic_
    # object.md Step 4): a dynamic attribute set/read on a value whose
    # static type resolved to one of this codegen's own FIXED-layout
    # runtime structs (MojoBoundMethod, here -- a capturing closure) rather
    # than an opaque int64_t/void*. Confirmed real instance: Tools/scripts/
    # var_access_benchmark.py's `inner.__name__ = 'read_nonlocal'` / a
    # later `f.__name__` read. Before this fix: a hard GCC "'MojoBoundMethod'
    # has no member named '__name__'" compile failure (the write went
    # through a raw `->__name__` field write no such C struct field exists
    # for) -- not merely a wrong runtime value, an outright compile error.
    test_gimple_stdout("gimple_dynamic_attribute_fixed_runtime_struct_bound_method", """\
def make_closure():
    captured = 10

    def inner():
        return captured + 1

    return inner


def main():
    f = make_closure()
    f.__name__ = "read_nonlocal"
    print(f.__name__)
    print(f())


main()
""", "read_nonlocal\n11\n")

    # 19. (CODEGEN_keyword_only_ctor_call_skips_earlier_default) A
    # keyword-only constructor call must fill every SKIPPED earlier param
    # with its own declared default, not 0. Before the fix: `Derived(b=99)`
    # emitted a=0, b=99, c=3 -- a silent wrong value, invisible to any
    # compile-only gate.
    test_gimple_stdout("gimple_ctor_kwarg_skipped_earlier_defaults", """\
struct Base:
    var a: Int
    var b: Int
    var c: Int
    fn __init__(out self, a: Int = 1, b: Int = 2, c: Int = 3):
        self.a = a
        self.b = b
        self.c = c

fn main():
    var d = Base(b=99)
    print(d.a)
    print(d.b)
    print(d.c)

main()
""", "1\n99\n3\n")

    # 20. Same bug through the **kwargs ctor slot: unknown keywords pack
    # into the dict while earlier defaulted params keep their real default.
    test_gimple_stdout("gimple_ctor_kwargs_pack_keeps_earlier_default", """\
struct Cfg:
    var verbose: Int
    var rest: Dict[String, Int]
    fn __init__(out self, verbose: Int = 5, **rest):
        self.verbose = verbose
        self.rest = rest

fn main():
    var c = Cfg(level=2)
    print(c.verbose)

main()
""", "5\n")

    # 21. Builtin `dict` subclassing (Counter/OrderedDict shape) -- see
    # bug:COMPILE_FAIL_collections___init__ (dict-subclass backing store). `class X(dict)` gets a
    # synthesized `_data: MojoDict *` backing store allocated by
    # `_alloc_X`; inherited `d[k]`, `d[k] = v`, `d[k] += n`, `k in d`,
    # `len(d)` route to it, and `__missing__` handles a subscript-read
    # miss (Counter uses this to return 0). A compile-only gate can't
    # catch a wrong runtime value here.
    test_gimple_stdout("gimple_dict_subclass_counter_shape", """\
class Bag(dict):
    def __missing__(self, key) -> int:
        return 0

def main():
    b = Bag()
    b["a"] = 5
    b["a"] += 3
    b["b"] += 1
    print(b["a"])
    print(b["b"])
    print(b["never_set"])
    print(len(b))
    if "a" in b:
        print("has a")
    if "zzz" not in b:
        print("no zzz")
""", "8\n1\n0\n2\nhas a\nno zzz\n")

    # 21b. Inherited container METHODS on a dict-subclass instance —
    # `.get()/.keys()/.values()/.items()/.update()/.pop()/.setdefault()`
    # and `for k in d` — delegate to the hidden `_data` backing store.
    # A compile-only gate can't catch a wrong runtime value here.
    test_gimple_stdout("gimple_dict_subclass_container_method_delegation", """\
class Bag(dict):
    def __missing__(self, key) -> int:
        return 0

def main():
    b = Bag()
    b["a"] = 5
    b["b"] = 2
    b["c"] = 9
    print(b.get("a"))
    print(b.get("zzz", 42))
    total = 0
    for k in b:
        total += b[k]
    print(total)
    for k, v in b.items():
        print(v)
    print(len(b.keys()))
    s = 0
    for x in b.values():
        s += x
    print(s)
    other = Bag()
    other["d"] = 1
    b.update(other)
    print(len(b))
    print(b.pop("a"))
    print(b.setdefault("e", 7))
    print(b.setdefault("b", 100))
""", "5\n42\n16\n5\n2\n9\n3\n16\n4\n5\n7\n2\n")

    # 21c. A subclass method override beats builtin-dict delegation, and
    # delegation still reaches through a transitive (non-overriding) base.
    test_gimple_stdout("gimple_dict_subclass_override_beats_delegation", """\
class Bag(dict):
    def keys(self) -> str:
        return "override"

class Sub(Bag):
    def __missing__(self, key) -> int:
        return 0

def main():
    s = Sub()
    s["x"] = 1
    s["y"] = 2
    print(s.keys())
    print(s.get("x"))
    for k, v in s.items():
        print(k)
""", "override\n1\nx\ny\n")

    # Dict-subclass `del d[k]` -- see
    # bug:CODEGEN_del_on_dict_subclass_is_noop. The struct type matched none
    # of `_gen_stmt_DelStmt`'s container arms, so the delete fell to the
    # unsupported-container fallback and was a SILENT NO-OP (`len` stayed 1),
    # and `del d["missing"]` raised nothing where CPython raises a catchable
    # KeyError. The store/read arms already routed to the hidden `_data`
    # backing store; the delete now mirrors them, with the subclass's own
    # (or inherited) `__delitem__` winning as protocol dispatch -- CPython's
    # item deletion never consults `__missing__` (that is the read's
    # protocol), so a miss is a KeyError, not a `"miss"` answer.
    test_gimple_stdout("gimple_dict_subclass_del_item", """\
class D(dict):
    def __missing__(self, k):
        return "miss"

def main():
    d = D()
    d["x"] = 1
    del d["x"]
    print(len(d))
""", "0\n")

    test_gimple_stdout("gimple_dict_subclass_del_missing_raises", """\
class D(dict):
    def __missing__(self, k):
        return "miss"

def main():
    d = D()
    d["x"] = 1
    try:
        del d["missing"]
    except KeyError:
        print("keyerror")
    print(len(d))
""", "keyerror\n1\n")

    test_gimple_stdout("gimple_dict_subclass_del_item_override", """\
class D(dict):
    def __delitem__(self, k):
        print("custom del", k)

def main():
    d = D()
    d["x"] = 1
    del d["x"]
""", "custom del x\n")

    # 21e. A dict-subclass instance subscripted behind an opaque (untyped)
    # parameter word -- CODEGEN_dict_subclass_opaque_word_subscript_crashes.
    # The receiver is a D struct pointer passed as an int64_t word, so the
    # read goes through mojo_word_subscript (not the typed static arm).
    # The runtime must recognize the dict-subclass word and key it by the
    # word key (int here), not only by a boxed str.
    test_gimple_stdout("gimple_dict_subclass_opaque_word_subscript", """\
class D(dict):
    def __missing__(self, k):
        return "miss"

def f(d, k):
    return d[k]

def main():
    d = D()
    d[7] = "seven"
    print(f(d, 7))
""", "seven\n")

    # 21e. A builtin-container subclass inherits the container's repr, not
    # the generic `<module.Name object at 0x...>` object repr: a
    # `class D(dict)` / `class X(bytes)` with no __repr__ of its own prints
    # like the base container (CPython behaviour).
    # case 21: dict-subclass backing store (CODEGEN_dict_subclass_repr_is_object_repr).
    test_gimple_stdout("gimple_dict_subclass_repr_uses_container_repr", """\
class D(dict):
    pass

class X(bytes):
    pass

def main():
    o = 3 > 4
    d = D()
    d[o] = "v"
    print(d)
    print(X(b"hi"))
""", "{False: 'v'}\nb'hi'\n")

    # 21d. Builtin `bytes` subclassing (`class _Extra(bytes)`, zipfile) --
    # see COMPILE_FAIL_zipfile___init__. `super().__new__(cls, v)`
    # populates the synthesized `_data: MojoBytes *` payload; inherited
    # len/index/slice/iter/eq/concat/`in`/`.decode`/`.hex`/`.startswith`/
    # `.split` route to it; extra `self.<attr>` fields sit alongside;
    # `isinstance(_, bytes)` is true; a method override wins. A
    # compile-only gate can't catch a wrong runtime value here.
    # NOTE on the bool expectations in the bytes/memoryview tests below
    # (`True`/`False`, where they previously read `1`/`0`): every printed
    # boolean used to take the generic numeric path and print its int form.
    # Python prints True/False, so those expectations were wrong and are
    # corrected here rather than preserved.
    test_gimple_stdout("gimple_bytes_subclass_shape", """\
class Extra(bytes):
    def __new__(cls, v, id=0):
        return super().__new__(cls, v)
    def __init__(self, v, id=0):
        self.id = id

def main():
    e = Extra(b"hello world", 42)
    print(len(e))
    print(e[1])
    print(e.id)
    print(e[0:5].decode())
    if e == b"hello world":
        print("eq")
    if b"wor" in e:
        print("contains")
    total = 0
    for c in e:
        total += c
    print(total)
    print(e.hex())
    print(e.startswith(b"hello"))
    parts = e.split(b" ")
    print(len(parts))
    if isinstance(e, bytes):
        print("is bytes")
    c2 = e + b"!"
    print(c2.decode())
""", "11\n101\n42\nhello\neq\ncontains\n1116\n68656c6c6f20776f726c64\nTrue\n2\nis bytes\nhello world!\n")

    test_gimple_stdout("gimple_bytes_subclass_method_override", """\
class B(bytes):
    def __new__(cls, v):
        return super().__new__(cls, v)
    def hex(self) -> str:
        return "OVR"

def main():
    b = B(b"ab")
    print(b.hex())
    print(len(b))
""", "OVR\n2\n")

    # 21e. `b''.join(<iterable of bytes-subclass instances>)` operates on
    # each element's `_data` payload (zipfile's `_Extra.strip`).
    test_gimple_stdout("gimple_bytes_subclass_join", """\
class B(bytes):
    def __new__(cls, v):
        return super().__new__(cls, v)

def main():
    xs = [B(b"aa"), B(b"bb"), B(b"cc")]
    print(b"-".join(xs).decode())
""", "aa-bb-cc\n")

    # Slice-assignment really mutates the list in place (full + bounded,
    # growing and shrinking, pure insert, negative bounds) — this is the
    # regression guard for “CODEGEN: bounded/full slice-assignment (`x[a:b] = y`”
    # (compiled `x[a:b] = y` used to be a silent no-op).
    test_gimple_stdout("gimple_slice_assign_mutation", """\
def main():
    a = [1, 2, 3]
    a[0:2] = [7, 8]
    print(a[0])
    print(a[1])
    print(a[2])
    b = [1, 2]
    b[:] = [9, 9, 5]
    print(len(b))
    print(b[2])
    c = [1, 2, 3, 4, 5]
    c[1:4] = [0]
    print(len(c))
    print(c[1])
    print(c[2])
    d = [1, 2, 3]
    d[1:1] = [8, 8]
    print(len(d))
    print(d[1])
    print(d[3])
    e = [1, 2, 3, 4]
    e[-2:] = [9]
    print(len(e))
    print(e[2])
    f = [0, 0, 0, 0, 0]
    f[::2] = [1, 2, 3]
    print(f[0])
    print(f[1])
    print(f[2])
    print(f[4])
    g = [1, 2, 3, 4]
    g[::-1] = [10, 20, 30, 40]
    print(g[0])
    print(g[3])
""", "7\n8\n3\n3\n5\n3\n0\n5\n5\n8\n2\n3\n9\n1\n0\n2\n3\n40\n10\n")

    # ── bytes value type (Stage 1) ───────────────────────────────────────
    test_gimple_stdout("gimple_bytes_literal_len_index", """\
fn main():
    var b = b'\\x00\\x01ABC'
    print(len(b))
    print(b[2])
    print(b[-1])
    print(b[0])
""", "5\n65\n67\n0\n")

    test_gimple_stdout("gimple_bytes_constructors", """\
fn main():
    var z = bytes(3)
    print(len(z), z[0])
    var l = bytes([65, 66, 67])
    print(len(l), l[0], l[2])
    var e = bytes()
    print(len(e))
    var s = bytes("hi", "utf-8")
    print(len(s), s[0], s[1])
""", "3 0\n3 65 67\n0\n2 104 105\n")

    test_gimple_stdout("gimple_bytes_equality_and_truthiness", """\
fn main():
    if b'ab' == b'ab':
        print("eq")
    if b'ab' != b'ac':
        print("ne")
    var b = b'x'
    if b:
        print("truthy")
    var e = bytes()
    if not e:
        print("empty-falsy")
""", "eq\nne\ntruthy\nempty-falsy\n")

    test_gimple_stdout("gimple_bytes_through_functions", """\
fn tail(b: bytes) -> bytes:
    return b

fn size(b = b'abcd') -> Int:
    return len(b)

fn main():
    var t = tail(b'XYZ')
    print(len(t), t[0])
    print(size())
    print(size(b'hello'))
""", "3 88\n4\n5\n")

    test_gimple_stdout("gimple_bytes_repr_print", """\
fn main():
    print(b'a\\x00\\nZ')
""", "b'a\\x00\\nZ'\n")

    # ── bytes value type (Stage 2) ───────────────────────────────────────
    test_gimple_stdout("gimple_bytes_slice", """\
fn main():
    var b = b'Hello, World'
    print(b[0:5])
    print(b[7:])
    print(b[::-1])
    print(b[::2])
""", "b'Hello'\nb'World'\nb'dlroW ,olleH'\nb'Hlo ol'\n")

    test_gimple_stdout("gimple_bytes_iter_and_in", """\
fn main():
    var total = 0
    for x in b'ABC':
        total += x
    print(total)
    if b'ell' in b'Hello':
        print("sub")
    if 101 in b'Hello':
        print("byte")
""", "198\nsub\nbyte\n")

    test_gimple_stdout("gimple_bytes_concat_repeat", """\
fn main():
    print(b'ab' + b'cd')
    print(b'xy' * 3)
    print(3 * b'-')
""", "b'abcd'\nb'xyxyxy'\nb'---'\n")

    test_gimple_stdout("gimple_bytes_methods", """\
fn main():
    print(b'Hello'.startswith(b'He'))
    print(b'Hello'.endswith(b'lo'))
    print(b'a,b,c'.split(b','))
    print(b'a-b-c'.replace(b'-', b'_'))
    print(b'  hi  '.strip())
    print(b'AbC'.upper())
    print(b'abcabc'.find(b'c'))
    print(b'abcabc'.count(b'bc'))
    print(b'DEADBEEF'.hex())
    print(b'hello'.decode('utf-8'))
    print(b','.join(b'x,y'.split(b',')))
""", "True\nTrue\n[b'a', b'b', b'c']\nb'a_b_c'\nb'hi'\nb'ABC'\n2\n2\n4445414442454546\nhello\nb'x,y'\n")

    test_gimple_stdout("gimple_bytes_isinstance", """\
fn main():
    var b = b'x'
    if isinstance(b, bytes):
        print("is-bytes")
    if not isinstance(5, bytes):
        print("int-not-bytes")
""", "is-bytes\nint-not-bytes\n")

    # ── bytes value type (Stage 2b) ──────────────────────────────────────
    test_gimple_stdout("gimple_bytes_percent_format", """\
fn main():
    var n: Int = 42
    print(b'val=%d' % n == b'val=42')
    print(b'%s!' % b'hi' == b'hi!')
    print(b'%02x' % 15 == b'0f')
    print(b'%s=%d;' % (b'k', 7) == b'k=7;')
    print(b'%5d|' % 3 == b'    3|')
""", "True\nTrue\nTrue\nTrue\nTrue\n")

    test_gimple_stdout("gimple_bytes_param_inferred_from_body", """\
fn dec(data) -> String:
    return data.decode('utf-8')
fn main():
    print(dec(b'hello'))
""", "hello\n")

    test_gimple_stdout("gimple_bytes_param_inferred_from_slice_destination", """\
fn header_size(p):
    var header = b''
    if len(p) > 0:
        header = p[0:2]
    return len(header)
fn main():
    print(header_size(b'abcdef'))
""", "2\n")

    test_gimple_stdout("gimple_list_param_slice_destination_stays_list", """\
fn header_size(p):
    var header = []
    header = p[0:2]
    return len(header)
fn main():
    print(header_size([1, 2, 3]))
""", "2\n")

    # ── bytes value type (Stage 3): bytearray + memoryview ───────────────
    test_gimple_stdout("gimple_bytearray_mutation", """\
fn main():
    var ba = bytearray(b'abc')
    ba.append(100)
    ba[0] = 90
    print(1 if bytes(ba) == b'Zbcd' else 0)
    ba.extend(b'XY')
    var x = ba.pop()
    print(x)
    del ba[0]
    print(1 if bytes(ba) == b'bcdX' else 0)
    ba[1:3] = b'ZZZ'
    print(1 if bytes(ba) == b'bZZZX' else 0)
    var t = 0
    for c in ba:
        t = t + c
    print(t)
""", "1\n89\n1\n1\n456\n")

    test_gimple_stdout("gimple_memoryview", """\
fn main():
    var mv = memoryview(b'hello')
    print(mv[1])
    print(len(mv))
    print(1 if mv[1:3].tobytes() == b'el' else 0)
    print(mv.hex())
    print(1 if mv == b'hello' else 0)
    var t = 0
    for x in mv:
        t = t + x
    print(t)
""", "101\n5\n1\n68656c6c6f\n1\n532\n")

    # ── bytes/bytearray/memoryview: the API surface that used to lower to
    # a silent `0` stub (the `_stub_result('int', '0', ...)` fallthrough at
    # the end of _lower_bytes_method) instead of anything real.
    test_gimple_stdout("gimple_bytes_search_family", """\
fn main():
    print(b'abcabc'.find(b'c'))
    print(b'abcabc'.rfind(b'c'))
    print(b'abcabc'.index(b'c'))
    print(b'abcabc'.index(b'c', 3))
    print(b'abcabc'.rfind(b'c', 0, 4))
    print(b'abcabc'.count(b'bc'))
    print(b'abcabc'.count(b'bc', 0, 5))
    print(b'abc'.index(98))
    print(b'abcb'.count(98))
    print(b'abc'.rindex(99))
    print(b'abcabc'.find(b'z'))
""", "2\n5\n2\n5\n2\n2\n1\n1\n2\n2\n-1\n")

    test_gimple_stdout("gimple_bytes_case_and_affix_methods", """\
fn main():
    print(b'hello world'.title())
    print(b'hELLO'.capitalize())
    print(b'Hello'.swapcase())
    print(b'abcabc'.removeprefix(b'ab'))
    print(b'abcabc'.removesuffix(b'bc'))
    print(b'abc'.removeprefix(b'zz'))
    print(b'a'.ljust(5, 46))
    print(b'a'.rjust(5, 46))
    print(b'a'.center(5, 46))
    print(b'a'.ljust(5, b'.'))
    print(b'a'.rjust(5, b'-'))
    print(b'a'.center(5, b'*'))
    print(b'ab'.ljust(5, b'.'))
    print(b'ab'.center(5, b'.'))
    print(b'a'.ljust(2, b'.'))
    print(b'a'.ljust(fillchar=b'#', width=4))
    print(b'42'.zfill(5))
    print(b'-42'.zfill(5))
    print(b'42'.zfill(2))
""", "b'Hello World'\nb'Hello'\nb'hELLO'\nb'cabc'\nb'abca'\nb'abc'\n"
     "b'a....'\nb'....a'\nb'..a..'\n"
     "b'a....'\nb'----a'\nb'**a**'\nb'ab...'\nb'..ab.'\nb'a.'\nb'a###'\n"
     "b'00042'\nb'-0042'\nb'42'\n")

    # `isprintable` and `isnumeric` are `str` methods. CPython raises
    # AttributeError for them on a `bytes` receiver, and so does this
    # compiler's own interpreter reference (myinterpreter.py leaves them to
    # Python's bytes). They used to be IMPLEMENTED here anyway, on the
    # stated grounds that "Python defines only the ASCII flavours of these on
    # bytes" — which is not what CPython does — so `b'a'.isprintable()`
    # answered True and the two families disagreed with the reference. The
    # honest answer is the raise, which is what CPython gives; a wrong-length
    # fill is the same shape of error.
    # A call on a MODULE MARKER — a bare `import M` for a module this compile
    # cannot resolve, so `M` is an `int64_t` global initialised to 0 — used to
    # be answered by the generic scalar passthrough, which returns the receiver
    # unchanged. So `argparse.ArgumentParser(...)` "constructed" a 0,
    # `add_argument`/`parse_args` echoed the 0 back, and the program computed
    # with a parser that is not a parser, silently, until the first attribute
    # read off the result died naming an attribute of a class the program never
    # built: CPython's own `Apple/__main__.py --help` printed usage and exited
    # 0, and this printed `Unhandled exception: AttributeError:
    # cross_build_dir` and exited 0 too
    # (DELETED commit 319ab932c; module-marker stub now loud)
    #
    # The raise happens at the CALL, which is where it becomes true, and it is
    # catchable — which is the second half of the assertion: a program that
    # probes for the capability can still say so, and a raise that could not be
    # caught would be a strictly worse stub than the silent one it replaces.
    #
    # `argparse` is the whole of the first program because it is the case the
    # doc measured; the second is a lowercase member of the same marker, which
    # is the same silent-0 shape and used to print `1` (see the note on
    # `gimple_module_marker_lowercase_member_raises` below).
    test_gimple_runtime_error("gimple_module_marker_call_raises", """\
import argparse

def main():
    p = argparse.ArgumentParser(description="demo")
    p.add_argument("--x", type=int)
    print(p.parse_args())
""", "NotImplementedError: argparse.ArgumentParser: module 'argparse' is not "
       "compiled into this binary")

    # The SAME program must still run to completion when the program itself
    # handles the absence — the point of raising rather than aborting. `try` /
    # `except NotImplementedError` is the shape a real consumer would use to
    # fall back to its own argument parsing.
    test_gimple_stdout("gimple_module_marker_call_is_catchable", """\
import argparse

def main():
    try:
        p = argparse.ArgumentParser(description="demo")
        print("constructed")
    except NotImplementedError as e:
        print("fell back")
""", "fell back\n")

    # Pinning regression — DELETED commit 319ab932c
    # (already fixed: stub raises NotImplementedError at call site, not silent 0)
    test_gimple_stdout("gimple_argparse_parse_args_pin", """\
import argparse
def main():
    try:
        p = argparse.ArgumentParser()
        p.parse_args(["--help"])
    except NotImplementedError as e:
        print("stub-loud", e)
""", "stub-loud argparse.ArgumentParser: module 'argparse' is not compiled into this binary\n")

    # The other end of the same marker: a member that IS a C library
    # function. `math.floor(1.5)` used to print `0` and exit 0 (the generic
    # scalar passthrough returning the module marker unchanged), then to raise
    # `NotImplementedError` once the marker became loud — both wrong, because
    # `<math.h>` is in every generated preamble and `_LIBC_SIGS` already pins
    # the signatures. `math.<fn>` now lowers to the libm symbol, which is the
    # same mechanism `os.environ` / `os.path.isdir` / `os.unlink` already use.
    #
    # `floor` / `ceil` / `trunc` are in the program for the one thing that is
    # NOT a plain rename: Python's three return an `int` and C's three return
    # a `double`, so without the truncation `math.floor(1.5)` prints `1.0`.
    # `hypot` and `pow` are two-argument members, so the arity check in
    # `module_member_libc`'s caller is exercised. `gcd` is the negative: an
    # INTEGER member that is not libm at all, and the honest answer for it is
    # still the named raise — which is why the table's absence is a decision
    # rather than a gap.
    test_gimple_stdout("gimple_math_module_members_lower_to_libm", """\
import math

def main():
    print(math.floor(1.5))
    print(math.ceil(1.2))
    print(math.trunc(-1.7))
    print(math.floor(-1.5))
    print(math.sqrt(2))
    print(math.fabs(-2.5))
    print(math.pow(2, 10))
    print(math.hypot(3, 4))
    print(math.log10(1000), math.copysign(3, -1))
main()
""", "1\n2\n-1\n-2\n1.4142135623730951\n2.5\n1024.0\n5.0\n3.0 -3.0\n")

    test_gimple_runtime_error("gimple_math_non_libm_member_still_raises", """\
import math

def main():
    print(math.gcd(4, 6))
main()
""", "NotImplementedError: math.gcd: module 'math' is not compiled into this "
       "binary")

    # `bytes` raises are the same mechanism reached a different way; keeping
    # this one next to the module-marker case is the point — an unavailable
    # thing should say so, whichever route it took to be unavailable.
    test_gimple_runtime_error("gimple_bytes_isprintable_raises", """\
fn main():
    print(b'a'.isprintable())
""", "AttributeError: 'bytes' object has no attribute 'isprintable'")

    test_gimple_runtime_error("gimple_bytes_isnumeric_raises", """\
fn main():
    print(b'1'.isnumeric())
""", "AttributeError: 'bytes' object has no attribute 'isnumeric'")

    test_gimple_runtime_error("gimple_bytes_bad_fill_length_raises", """\
fn main():
    print(b'a'.ljust(4, b'..'))
""", "TypeError: ljust() argument 2 must be a byte string of length 1, not 2")

    # `ljust`/`rjust`/`center`'s fillchar is a ONE-BYTE value, and in
    # CPython the only spelling that produces one is a one-byte `bytes` —
    # the bare int these two cases use is a fire extension (kept: the
    # corpus and the case above both use it), and it must not have
    # displaced the CPython spelling. It used to: the bytes fill was read
    # as a scalar, so `b'a'.ljust(4, b'.')` padded with the low byte of a
    # HEAP ADDRESS and printed a different wrong value on every run.
    # A wrong LENGTH is a TypeError, at runtime (the fill is not a
    # compile-time constant) — see gimple_bytes_bad_fill_length_raises.
    test_gimple_stdout("gimple_bytes_affix_bytes_fillchar", """\
fn main():
    print(b'ab'.ljust(6, b'_'))
    print(b'ab'.rjust(6, b'_'))
    print(b'ab'.center(6, b'_'))
    print(b'x'.ljust(4, b'\\x00'))
    var f = b'='
    print(b'ab'.ljust(5, f))
    print(b'ab'.ljust(5, b'xy'[0:1]))
""", "b'ab____'\nb'____ab'\nb'__ab__'\nb'x\\x00\\x00\\x00'\nb'ab==='\nb'abxxx'\n")

    # CPython's `bytes` predicates, transcribed. Three of these EXPECTED
    # strings were wrong and this case is why the bugs survived:
    #   * `b''.isalpha()`/`b''.isdigit()` were expected True. Python's
    #     "every char is in C" is False over an empty string; only isascii
    #     (and isprintable, which `bytes` does not have) is vacuously True.
    #   * `b'a b'.isprintable()` was expected True. `isprintable` is a
    #     `str` method: `b'a b'.isprintable()` is an AttributeError in
    #     CPython AND in this compiler's own interpreter reference, so
    #     asking it of a `bytes` receiver is now a real raise, pinned by
    #     gimple_bytes_str_only_predicates_raise below. Its slot here is
    #     taken by isascii on a non-ASCII byte.
    # The islower/isupper/istitle rows are new and were all wrong: a
    # `bytes` predicate ignores UNCASED characters, so `b'ab1'.islower()`
    # is True, and istitle needs at least one cased char and a fresh title
    # run after every uncased one.
    test_gimple_stdout("gimple_bytes_predicates", """\
fn main():
    print(b'abc'.isalpha(), b'a1'.isalnum(), b'12'.isdigit())
    print(b' '.isspace(), b'AB'.isupper(), b'ab'.islower())
    print(b'Hello World'.istitle(), b'hi'.isascii(), b'\xff'.isascii())
    print(b'ab1'.isalpha(), b'ab'.isupper(), b'Hello world'.istitle())
    print(b''.isalpha(), b''.isdigit())
    print(b''.isalnum(), b''.isspace(), b''.islower(), b''.isupper())
    print(b''.istitle(), b''.isascii())
    print(b'ab1'.islower(), b'AB1'.isupper(), b'1ab'.islower(), b'1AB'.isupper())
    print(b'1'.istitle(), b'_'.istitle(), b'A1B'.istitle(), b'a1B'.istitle())
    print(b'Hello_World'.istitle(), b'Hello world'.istitle())
""", "True True True\nTrue True True\nTrue True False\nFalse False False\n"
     "False False\nFalse False False False\nFalse True\n"
     "True True True True\nFalse False True False\nTrue False\n")

    # The `str` half of the same ten predicates. `isprintable`/`isnumeric`
    # are `str`-only in CPython and were NOT implemented on this side at
    # all: `"1".isnumeric()` fell to the generic unknown-method stub and
    # answered a raw int `0` — printed as `0`, not `False`, and wrong for
    # `"1"` (True) and for `"a".isprintable()` (also True). `istitle` and
    # `isascii` were missing the same way. They now share the bytes
    # predicates' kernel, so the two families cannot drift again.
    # LIMITATION, stated here because it is a real divergence: the kernel
    # works over a UTF-8 byte window and has no Unicode category table, so
    # a non-ASCII char is "not in any ASCII class" — `'é'.isalpha()` is
    # False here and True in CPython, and `'²'.isnumeric()` likewise. That
    # limit already applied to isalpha/isalnum/isdigit/isspace before this
    # change; isprintable is exact over ASCII and the C1 control block.
    test_gimple_stdout("gimple_str_predicates", """\
fn main():
    print('a'.isalpha(), ''.isalpha(), 'a1'.isalpha())
    print('12'.isdigit(), ''.isdigit(), '1a'.isdigit())
    print('a1'.isalnum(), ''.isalnum(), 'a-'.isalnum())
    print('a b'.isspace(), ''.isspace(), 'a'.isspace())
    print('A1'.isupper(), '1'.isupper(), ''.isupper(), 'A1'.islower())
    print('a1'.islower(), '_'.islower(), ''.islower(), 'A_1'.islower())
    print('Hello World'.istitle(), '1'.istitle(), ''.istitle())
    print('A1B'.istitle(), 'a1B'.istitle(), 'Hello world'.istitle())
    print('hi'.isascii(), ''.isascii(), chr(0xff).isascii())
    print('a'.isprintable(), ' '.isprintable(), ''.isprintable())
    print(chr(9).isprintable(), chr(0x7f).isprintable())
    print('1'.isnumeric(), 'a'.isnumeric(), ''.isnumeric(), '12x'.isnumeric())
""", "True False False\nTrue False False\nTrue False False\nFalse False False\n"
     "True False False False\nTrue False False False\n"
     "True False False\nTrue False False\nTrue True False\n"
     "True True True\nFalse False\nTrue False False False\n")

    # A defaulted POINTER parameter was padded with the INTEGER 0, which for
    # a `char *` parameter `_emit_call` coerces through
    # `mojo_cstr_or_int_str` into the one-character string "0" — a true,
    # non-null pointer. So `def f(value: str = None)` called as `f()`
    # delivered `"0"`, and every `if value:` in the callee took the
    # non-None branch.
    #
    # It is not a local imprecision: `fire_compiler.py`'s
    # `Parser._expect(self, kind, value: str = None)` is that exact shape, so
    # the self-hosted parser's `self._expect("LPAREN")` believed a value had
    # been passed and refused every file with "Expected '0' got ')'" — the
    # parser half of the class in
    # the stage2 empty-dump bug (its doc was deleted with the fix), and the reason the
    # tokenizer fix alone still left every `.ast` unwritten.
    #
    # CPython is the oracle. The cases cover a `str` default, a `list`
    # default, a defaulted parameter that is NOT the last one, an explicit
    # empty string (which must still read as absent), and an explicit value
    # of each kind.
    test_gimple_matches_cpython("gimple_null_default_for_pointer_param", """\
def f(kind, value: str = None):
    if value:
        print(kind, "set", value)
    else:
        print(kind, "none")

def g(items: list = None, n: int = 0):
    if items:
        print("g set", len(items), n)
    else:
        print("g none", n)

def h(a, b: str = None, c: str = "z"):
    print("h", a, b, c)

def main():
    f("a")
    f("b", "x")
    f("c", "")
    g()
    g([1, 2])
    g([1, 2], 2)
    h(1)
    h(1, "q")
    h(1, "q", "w")

main()
""")

    # The optional `[start[, end]]` window of startswith/endswith/find/index/
    # rfind/rindex/count was DROPPED: every one of those arms passed only the
    # needle to the no-window runtime helper, so `s.startswith(p, i)` compared
    # from byte 0 and `s.rfind(sep, 0, n)`/`s.count(sep, 0, n)` searched the
    # whole string. The damage was not local — `fire_compiler.py`'s own
    # `_scan_string_end` asks `src.startswith(delim, j)` whether the literal
    # opening at `i` closes at `j`, so the SELF-HOSTED tokenizer answered
    # "does the whole FILE start with this delimiter", refused 25 of the 46
    # bootstrap inputs as "unterminated string literal" (exit 1) and gave the
    # 21 that begin with a `"""` docstring a 2-token stream — so this one
    # defect was both bootstrap-stage2-dumps' failure and the
    # dumps-nothing class behind the stage2 empty-dump bug (its doc was deleted with the fix).
    #
    # CPython is the oracle, so this states no expected output: the grid below
    # is the whole clamping surface (negative, zero, past-the-end and inverted
    # windows against a 1-char, a 2-char, an over-long and an EMPTY needle),
    # and the compiled program has to agree with CPython on every cell. `b()`
    # is there because a `bool` reaching `print` through an unannotated
    # parameter is typed `int64_t` and prints 0/1, which is a repr question
    # this test is not about.
    test_gimple_matches_cpython("gimple_str_window_matches_cpython", """\
def b(x):
    if x:
        return 1
    return 0

def row(s, needle):
    print('row', repr(s), repr(needle),
          b(s.startswith(needle)), b(s.endswith(needle)),
          s.find(needle), s.rfind(needle), s.count(needle))

def win(s, needle, a, c):
    print('win', repr(s), repr(needle), a, c,
          b(s.startswith(needle, a, c)), b(s.endswith(needle, a, c)),
          s.find(needle, a, c), s.rfind(needle, a, c), s.count(needle, a, c))

def main():
    row("abcabc", "b")
    row("abcabc", "z")
    row("abcabc", "abc")
    row("abcabc", "bcab")
    row("abcabc", "")
    for a in (-2, 0, 1, 2, 5, 6, 9):
        for c in (-1, 0, 1, 2, 5, 6, 9):
            win("abcabc", "b", a, c)
            win("abcabc", "bc", a, c)
            win("abcabc", "", a, c)
            win("abcabc", "cabc", a, c)
    # A needle in a VARIABLE, and a one-character one: `_scan_string_end` asks
    # about `delim` (a `char *` local) and `_src_loc` asks about a literal
    # '\\n', and a one-character argument arrives typed `char` rather than
    # `char *` — the shape the windowed arms have to materialise.
    q = "\\n"
    t = "x\\ny\\nz"
    print('var', t.find(q), t.rfind(q), t.count(q))
    print('varwin', t.find(q, 2), t.rfind(q, 0, 3), t.count(q, 0, 3),
          b(t.startswith(q, 2)), b(t.endswith(q, 0, 3)))
    print('scan', b(t.startswith("x\\n", 0)), b(t.startswith("\\ny", 1)),
          b(t.endswith("y\\n", 1, 4)), t.rfind("\\n", 0, 4))

main()
""")

    # partition/rpartition return a TUPLE in CPython and were returning an
    # unmarked list here, so the three expected strings below said `[...]`
    # where CPython says `(...)`. Two more divergences in the same function,
    # both found while fixing that one and neither in the original report:
    #   * the no-match arms were SWAPPED between the two methods, so
    #     `b'abc'.partition(b'=')` and `b'abc'.rpartition(b'=')` each
    #     returned the other's answer — on the common case of a separator
    #     that is not present, not an edge case;
    #   * an EMPTY separator is a ValueError in CPython and was answered
    #     `(b'', b'', b'a=b')` here (pinned by the raise case below).
    test_gimple_stdout("gimple_bytes_partition_split_limits", """\
fn main():
    print(b'a=b'.partition(b'='))
    print(b'a=b=c'.rpartition(b'='))
    print(b'abc'.partition(b'='))
    print(b'abc'.rpartition(b'='))
    print(b''.partition(b'='))
    print(b'=a'.partition(b'='))
    print(b'a==b'.rpartition(b'='))
    print(b'a,b,c'.split(b',', 1))
    print(b'a,b,c'.rsplit(b',', 1))
    print(b'a,b,c'.split(b',', maxsplit=1))
    print(b'a b  c'.split())
    print(b'a\\nb\\n'.splitlines(True))
    print(b'aaa'.replace(b'a', b'b', 2))
    print(b'aaa'.replace(b'a', b'b', 0))
""", "(b'a', b'=', b'b')\n(b'a=b', b'=', b'c')\n(b'abc', b'', b'')\n(b'', b'', b'abc')\n"
     "(b'', b'', b'')\n(b'', b'=', b'a')\n(b'a=', b'=', b'b')\n"
     "[b'a', b'b,c']\n[b'a,b', b'c']\n[b'a', b'b,c']\n[b'a', b'b', b'c']\n"
     "[b'a\\n', b'b\\n']\nb'bba'\nb'aaa'\n")

    test_gimple_runtime_error("gimple_bytes_partition_empty_sep_raises", """\
fn main():
    print(b'a=b'.partition(b''))
""", "ValueError: empty separator")

    # The `str` half of the same pair. `mojo_str_partition`/`mojo_str_
    # rpartition` built an unmarked `MojoList`, so their result PRINTED as
    # `[...]`, `isinstance('a=b'.partition('='), tuple)` was False and
    # `isinstance(..., list)` True where CPython says the opposite; and the
    # empty-separator arm answered `('a=b','','')` where CPython raises
    # ValueError.
    test_gimple_stdout("gimple_str_partition_marks_tuple", """\
fn main():
    print('a=b'.partition('='))
    print('a=b=c'.rpartition('='))
    print('abc'.partition('='))
    print('abc'.rpartition('='))
    print('=a'.partition('='))
    print('a==b'.rpartition('='))
""", "('a', '=', 'b')\n('a=b', '=', 'c')\n('abc', '', '')\n"
     "('', '', 'abc')\n('', '=', 'a')\n('a=', '=', 'b')\n")

    test_gimple_runtime_error("gimple_str_partition_empty_sep_raises", """\
fn main():
    print('a=b'.partition(''))
""", "ValueError: empty separator")

    test_gimple_runtime_error("gimple_str_rpartition_empty_sep_raises", """\
fn main():
    print('a=b'.rpartition(''))
""", "ValueError: empty separator")

    # The four escapes the shared decoder used to leave verbatim (`\uXXXX`,
    # `\UXXXXXXXX`, `\N{…}` and a multi-digit octal run). The compiled path
    # hands a literal's body to the C compiler and passes known escapes
    # through, so these need `_c_escape` to pass them through too — and
    # `\N{…}` has no C spelling at all, so it is decoded there. Equality with
    # the character is the pin: before the fix each spelling was a
    # six/ten/thirty-five-character string of source text. The `\x41` control
    # is the escape that already worked, so a fix that broke the pass-through
    # would go red here.
    test_gimple_stdout("gimple_named_and_octal_escapes_decode", """\
fn main():
    print('é' == '\\u00e9')
    print('😀' == '\\U0001F600')
    print('é' == '\\N{LATIN SMALL LETTER E WITH ACUTE}')
    print('A' == '\\101')
    print('A' == '\\x41')
""", "True\nTrue\nTrue\nTrue\nTrue\n")

    # The doc's item 6a residue: `partition`'s container TYPE. The doc
    # concluded it was unfixable for want of a tuple type; re-tested, that
    # premise is STALE. A tuple type has existed for some time — a
    # `mojo_mark_as_tuple` marker on the MojoList (see that function's own
    # doc comment) — but only repr and `isinstance(x, tuple)` read it, so a
    # "tuple" was a list that merely PRINTED like one. The fix makes the
    # marker load-bearing, and these four cases pin each way it is now
    # observable: the mutation refusals, the value comparison, the
    # cross-type inequality, and the type predicates.
    test_gimple_runtime_error("gimple_tuple_append_raises", """\
fn main():
    print('before')
    t = b'a=b'.partition(b'=')
    t.append(b'z')
""", "'tuple' object has no attribute 'append'")

    # The two item forms are a TypeError with CPython's exact wording, and
    # are NOT the same operation as `.pop` even though all three remove an
    # element — which is why `del t[i]` got its own runtime entry point
    # (mojo_list_delitem) rather than sharing mojo_list_pop_at's.
    test_gimple_runtime_error("gimple_tuple_setitem_raises", """\
fn main():
    print('before')
    t = (1, 2, 3)
    t[0] = 9
""", "'tuple' object does not support item assignment")

    test_gimple_runtime_error("gimple_tuple_delitem_raises", """\
fn main():
    print('before')
    t = (1, 2, 3)
    del t[0]
""", "'tuple' object doesn't support item deletion")

    # The refusals must be TYPED and CATCHABLE, not a print-and-exit: real
    # code distinguishes AttributeError from TypeError here, and a
    # program that guards `if not isinstance(p, list): p.append(...)`
    # depends on being able to catch and continue. Pinned because "raises
    # the right text" and "raises catchably with the right type" are
    # different properties and only the second one is load-bearing.
    test_gimple_stdout("gimple_tuple_mutation_refusals_are_catchable", """\
fn main():
    t = (1, 2, 3)
    try:
        t.append(9)
    except AttributeError:
        print('caught AttributeError')
    try:
        t[0] = 9
    except TypeError:
        print('caught TypeError set')
    try:
        del t[0]
    except TypeError:
        print('caught TypeError del')
    try:
        t.pop()
    except AttributeError:
        print('caught AttributeError pop')
    try:
        t.extend([4])
    except AttributeError:
        print('caught AttributeError extend')
    try:
        t.insert(0, 4)
    except AttributeError:
        print('caught AttributeError insert')
    try:
        t.remove(1)
    except AttributeError:
        print('caught AttributeError remove')
    try:
        t.clear()
    except AttributeError:
        print('caught AttributeError clear')
    try:
        t.reverse()
    except AttributeError:
        print('caught AttributeError reverse')
    try:
        t.sort()
    except AttributeError:
        print('caught AttributeError sort')
    print(t)
    # A REAL list is unaffected by any of that.
    l = [1, 2, 3]
    l.append(4); l.extend([5]); l.insert(0, 0); l.pop()
    l.remove(0); l.reverse(); l.clear()
    print(l, len(l))
    l = [1, 2, 3]
    l[0] = 9; del l[0]; l[0:1] = [7, 8]; del l[0:1]
    print(l)
""", "caught AttributeError\ncaught TypeError set\ncaught TypeError del\n"
     "caught AttributeError pop\ncaught AttributeError extend\n"
     "caught AttributeError insert\ncaught AttributeError remove\n"
     "caught AttributeError clear\ncaught AttributeError reverse\n"
     "caught AttributeError sort\n(1, 2, 3)\n[] 0\n[8, 3]\n")

    # The remaining half of the container TYPE: what the marker decides
    # about the value, not just about mutation. `==` was a raw C POINTER
    # comparison, so two equal containers compared unequal — including two
    # equal tuples, and (the other direction) a tuple equalling a list.
    test_gimple_stdout("gimple_container_value_equality", """\
fn main():
    t = (1, 2)
    u = (1, 2)
    print(t == u, t == (1, 2), u == t, t != u, t == (1, 3))
    l = [1, 2]
    m = [1, 2]
    print(l == m, l == [1, 2], m == l, l != m, l == [1, 3])
    # a tuple is never equal to a list, in either order
    print(t == l, l == t)
    s = b'ab'.split(b'b')
    print(s == [b'a', b''], s != [b'a', b'z'])
    st = (b'a', b'')
    print(st == (b'a', b''), st == s)
    # strings compare by content, not by address
    print(['a', 'b'] == ['a', 'b'], ['a'] == ['b'])
    # floats stored as raw bits
    print([1.5, 2.5] == [1.5, 2.5], [1.5] == [2.5])
    # different lengths
    print([1, 2] == [1, 2, 3], [] == [], () == ())
""", "True True True False False\nTrue True True False False\n"
     "False False\nTrue True\nTrue False\nTrue False\nTrue False\n"
     "False True True\n")

    # `count` counts OCCURRENCES; `x in l` only asks whether there is one.
    # There was no `count` case at all for a list, so every `l.count(v)`
    # fell to the dummy 0-stub and answered 0 for a list that plainly
    # contained the value — a silent wrong value, not an error.
    test_gimple_stdout("gimple_list_count_counts_occurrences", """\
fn main():
    l = [1, 2, 1]
    print(l.count(1), l.count(2), l.count(9))
    m = ['a', 'b', 'a']
    print(m.count('a'), m.count('b'), m.count('z'))
    s = b'ab'.split(b'a')
    print(s.count(b'a'), s.count(b'b'), s.count(b'z'))
    t = (1, 2, 1)
    print(t.count(1), t.count(2))
    print([] .count(1), [1].count(1))
""", "2 1 0\n2 1 0\n0 1 0\n2 1\n0 1\n")

    # The rest of what the marker decides, beyond mutation and equality:
    # the operations that PRESERVE a container's type and the two that do
    # not. `mojo_list_copy` deliberately does NOT propagate the marker
    # (`list(t)` is a list), while slice/concat/repeat do.
    test_gimple_stdout("gimple_tuple_type_preserved_by_ops", """\
fn main():
    t = (1, 2)
    l = [1, 2]
    print(t + (3,), t * 2, t[:], t[:1])
    print(l + [3], l * 2, l[:], l[:1])
    print(list(t), tuple(l), list(l))
    print(isinstance(t, tuple), isinstance(t, list))
    print(isinstance(l, tuple), isinstance(l, list))
    print(isinstance(b'a=b'.partition(b'='), tuple))
    print(isinstance(b'a=b'.partition(b'='), list))
    print(isinstance((1, 2), (int, str)))
    print(isinstance((1, 2), (list, str)))
""", "(1, 2, 3) (1, 2, 1, 2) (1, 2) (1,)\n[1, 2, 3] [1, 2, 1, 2] [1, 2] [1]\n"
     "[1, 2] (1, 2) [1, 2]\nTrue False\nFalse True\nTrue\nFalse\nFalse\nFalse\n")

    # The SAME question as `gimple_tuple_type_preserved_by_ops` above, but
    # asked through a value the codegen cannot type statically: a tuple
    # literal lowers to the very `MojoList` a list literal does, so the
    # tuple MARKER is the only thing telling them apart, and the boxed path
    # (an untyped parameter, which is `int64_t`) delegates to the runtime
    # `mojo_isinstance` rather than to the codegen's pointer-typed lowering.
    # `mojo_isinstance`'s `type_id == 5` arm used to answer `list` for a
    # marked list, so every tuple reaching it through an untyped binding
    # reported itself a list — the silently-wrong direction. The codegen
    # path already excluded the marker; the two are the same question and
    # had to stop disagreeing. Both `partition` halves now set the marker, so
    # both report `not list` — the `str` half used to return an unmarked
    # list, the last remaining member of this family.
    test_gimple_stdout("gimple_isinstance_list_excludes_tuple_on_the_boxed_path", """\
def probe(x):
    if isinstance(x, list):
        print("list")
    else:
        print("not list")

probe([1, 2])
probe((1, 2))
probe(b'a=b'.partition(b'='))
probe('a=b'.partition('='))
""", "list\nnot list\nnot list\nnot list\n")

    test_gimple_stdout("gimple_bytes_fromhex_maketrans_translate", """\
fn main():
    print(bytes.fromhex('68656c6c6f'))
    print(bytes.fromhex('68 65 6c'))
    print(bytes.fromhex('DEADBEEF'))
    print(b'abc'.translate(bytes.maketrans(b'a', b'b')))
    print(b'abc'.translate(bytes.maketrans(b'a', b'b', b'c')))
    print(b'abc'.translate(bytes(range(256))))
""", "b'hello'\nb'hel'\nb'\\xde\\xad\\xbe\\xef'\nb'bbc'\nb'bbc'\nb'abc'\n")

    # Found by a differential sweep of the bytes surface against CPython
    # (one expression per line, run on both engines, diffed). Each of these
    # answered a PLAUSIBLE wrong value with exit 0, or a raw int 0.
    #
    # `startswith`/`endswith` took [start[, end]] and silently DROPPED it —
    # the call site passed only (bytes, prefix), so the comparison ran over
    # the whole string and `b'abc'.startswith(b'a', 1, 2)` said True.
    test_gimple_stdout("gimple_bytes_startswith_endswith_window", """\
fn main():
    print(b'abc'.startswith(b'a', 1, 2))
    print(b'abc'.startswith(b'b', 1, 2))
    print(b'abc'.endswith(b'c', 0, 2))
    print(b'abc'.endswith(b'b', 0, 2))
    print(b'abc'.startswith(b'abc', 0, 3))
    print(b'abc'.endswith(b'abc', 0, 3))
    print(b'abc'.startswith(b'a', -1))
    print(b'abc'.endswith(b'c', -1))
    print(b'abc'.startswith(b'a', 10))
    print(b'abc'.endswith(b'c', 10))
    print(b'abc'.startswith(b'a', 2, 1))
    print(b'abc'.startswith(b'a'))
    print(b'abc'.endswith(b'c'))
    print(b'abc'.startswith(b''))
    print(b''.startswith(b''))
    print(b'abc'.endswith(b''))
""", "False\nTrue\nFalse\nTrue\nTrue\nTrue\nFalse\nTrue\nFalse\nFalse\n"
     "False\nTrue\nTrue\nTrue\nTrue\nTrue\n")

    # `expandtabs` had NO bytes implementation at all: every spelling fell to
    # the generic unknown-method stub and answered a raw int 0. The
    # non-positive-tabsize row is here because CPython REMOVES the tab
    # there (`b'a\\tb\\tc'.expandtabs(0)` is `b'abc'`) rather than leaving it.
    test_gimple_stdout("gimple_bytes_expandtabs", """\
fn main():
    print(b'abc'.expandtabs())
    print(b'a\\tb'.expandtabs(4))
    print(b'\\t'.expandtabs())
    print(b'a\\tb\\tc'.expandtabs(0))
    print(b'a\\tb\\tc'.expandtabs(-1))
    print(b'\\ta\\tb'.expandtabs(1))
    print(b''.expandtabs(0))
    print(b''.expandtabs(4))
    print(b'a\\rb\\tc'.expandtabs(4))
    print(b'a\\t\\f\\tx'.expandtabs(4))
    print(b'a\\tb\\tc'.expandtabs(tabsize=2))
""", "b'abc'\nb'a   b'\nb'        '\nb'abc'\nb'abc'\nb' a b'\nb''\nb''\n"
     "b'a\\rb   c'\nb'a   \\x0c   x'\nb'a b c'\n")

    # `b.translate(table, delete)` dropped the DELETE set entirely, so
    # `b'hello'.translate(None, b'l')` came back unchanged. A table of the
    # wrong length is a ValueError in CPython; a short one used to be
    # partially applied instead.
    test_gimple_stdout("gimple_bytes_translate_delete_set", """\
fn main():
    print(b'hello'.translate(None, b'l'))
    print(b'hello'.translate(None, b'l'))
    print(b'hello'.translate(bytes(range(256)), b'l'))
    print(b'hello'.translate(None, b'lxo'))
    print(b'hello'.translate(None, b''))
    print(b'hello'.translate(bytes(range(256))))
    print(b'abc'.translate(bytes.maketrans(b'a', b'b')))
""", "b'heo'\nb'heo'\nb'heo'\nb'he'\nb'hello'\nb'hello'\nb'bbc'\n")

    # `None` lowers to a BOXED word (`mojo_box_none()`, typed int64_t), not a
    # void pointer, so the table/delete emitter has to recognise the None
    # literal from the AST. Treating the box as a `MojoBytes *` crashed the
    # binary on every None spelling — the one-argument table form and the
    # `delete=` keyword with no table.
    test_gimple_stdout("gimple_bytes_translate_none_table_forms", """\
fn main():
    print(b'hello'.translate(None))
    print(b'hello'.translate(None, delete=b'l'))
    print(b'hello'.translate(bytes(range(256)), delete=b'l'))
""", "b'hello'\nb'heo'\nb'heo'\n")

    test_gimple_runtime_error("gimple_bytes_translate_short_table_raises", """\
fn main():
    print(b'hello'.translate(b'xyz', b'l'))
""", "ValueError: translation table must be 256 characters long")

    # `b.replace(b'', x)` is a real CPython spelling, not a no-op: the empty
    # pattern matches before every character and after the last. It
    # answered the string UNCHANGED, because the loop advances by the
    # pattern length and so never matched at all.
    test_gimple_stdout("gimple_bytes_replace_empty_pattern", """\
fn main():
    print(b'aaa'.replace(b'', b'-'))
    print(b''.replace(b'', b'-'))
    print(b'ab'.replace(b'', b'--'))
    print(b'aaa'.replace(b'', b'-', 2))
    print(b'aaa'.replace(b'', b'-', 0))
    print(b'aaa'.replace(b'a', b'b'))
    print(b'aaa'.replace(b'a', b'b', 2))
    print(b'aaa'.replace(b'a', b'b', 0))
    print(b'hello'.replace(b'l', b'L'))
""", "b'-a-a-a-'\nb'-'\nb'--a--b--'\nb'-a-aa'\nb'aaa'\nb'bbb'\nb'bba'\n"
     "b'aaa'\nb'heLLo'\n")

    # `b.count(b'')` counts len+1 non-overlapping empty matches, not 0. The
    # counting loop advances by needle->len, which is 0, so it could not
    # produce that answer and answered 0 for every input.
    test_gimple_stdout("gimple_bytes_count_empty_needle", """\
fn main():
    print(b'abc'.count(b''))
    print(b''.count(b''))
    print(b'abc'.count(b'b'))
    print(b'aaa'.count(b'a'))
    print(b'aaa'.count(b'a', 1))
    print(b'abc'.count(b'b', 1, 3))
    print(b'abc'.count(97))
    print(b'abc'.count(98, 0, 2))
""", "4\n1\n1\n3\n2\n1\n1\n1\n")

    # `split(b'')` is a ValueError, and it was conflated with the genuinely
    # absent separator (`split()`, which IS a whitespace split) because both
    # arrive as a NULL-or-empty `sep`. So `split(b'')` silently
    # whitespace-split instead of raising.
    test_gimple_runtime_error("gimple_bytes_split_empty_sep_raises", """\
fn main():
    print(b'ab'.split(b''))
""", "ValueError: empty separator")

    test_gimple_runtime_error("gimple_bytes_rsplit_empty_sep_raises", """\
fn main():
    print(b'ab'.rsplit(b''))
""", "ValueError: empty separator")

    test_gimple_stdout("gimple_bytes_split_no_sep_is_whitespace", """\
fn main():
    print(b'a b'.split())
    print(b'a b'.split(None))
    print(b'  a  b '.split())
    print(b'a,,b'.split(b','))
    print(b'a-b-c'.rsplit(b'-', 1))
    print(b'a-b-c'.rsplit(b'-'))
    print(b''.split(b','))
    print(b'a,b'.split(b',', 1))
    print(b'a b c'.split(maxsplit=1))
""", "[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n[b'a', b'', b'b']\n"
     "[b'a-b', b'c']\n[b'a', b'b', b'c']\n[b'']\n[b'a', b'b']\n[b'a', b'b c']\n")

    # A None separator is the whitespace split, not an empty separator. The
    # None lowers to the boxed None word, and a NULL is the absent separator,
    # so a None must become NULL on every path that reaches mojo_bytes_split_max:
    # a literal, a flow-None local, a word-typed parameter, a list element, a
    # dict value, and the `sep=` keyword (which used to be dropped, so
    # `sep=b','` split on whitespace). Only an explicit `b''` may raise.
    test_gimple_stdout("gimple_bytes_split_none_sep_is_whitespace", """\
def pick(s):
    return b'a b'.split(s)

def main():
    print(b'a b'.split(None))
    print(b' a  b '.split(None))
    print(b'a b'.rsplit(None))
    none_sep = None
    print(b'a b'.split(none_sep))
    print(pick(None))
    print(b'a b'.split(sep=None))
    xs = [None]
    print(b'a b'.split(xs[0]))
    d = {'k': None}
    print(b'a b'.split(d['k']))
    print(b'a,b'.split(sep=b','))
    print(b'a,b'.rsplit(sep=b','))
""", "[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n"
     "[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n[b'a', b'b']\n")

    # `rsplit(None, maxsplit)` takes its pieces from the RIGHT: the bound
    # keeps the rightmost words and the unsplit remainder is the LEFT part
    # (trailing whitespace stripped, leading kept). The whitespace branch
    # always scanned left to right, so these came back [b'a', b'b c'] and
    # [b'  a', b'b', b'c'] order-wise wrong. Expected values from CPython 3.
    test_gimple_stdout("gimple_bytes_rsplit_none_sep_maxsplit_takes_right", """\
def main():
    print(b'a b c'.rsplit(None, 1))
    print(b'  a  b  c '.rsplit(None, 2))
    print(b'  a '.rsplit(None, 0))
    print(b'   '.rsplit(None, 1))
    print(b' a b '.rsplit(None, 5))
""", "[b'a b', b'c']\n[b'  a', b'b', b'c']\n[b'  a']\n[]\n[b'a', b'b']\n")

    # `maxsplit=0` means ZERO splits: the whole input comes back as one
    # piece. The whitespace branch took the bound's "rest" only after
    # pushing the first word, and both separator branches cut once before
    # testing the bound, so all three split once at 0. A NEGATIVE maxsplit
    # is unbounded, exactly like the omitted argument (the separator
    # branches cut once and stopped for every negative value).
    # Expected values from CPython 3.
    test_gimple_stdout("gimple_bytes_split_maxsplit_zero_does_not_split", """\
def main():
    print(b'a b'.split(None, 0))
    print(b'  a  b  '.split(None, 0))
    print(b'   '.split(None, 0))
    print(b'a,b'.split(b',', 0))
    print(b'a,b'.rsplit(b',', 0))
    print(b'a,b,c'.split(b',', 0))
    print(b'a,b,c'.rsplit(b',', 0))
    print(b''.split(b',', 0))
    print(b''.rsplit(b',', 0))
    print(b'a b c'.split(None, -1))
    print(b'a,b,c'.split(b',', -1))
    print(b'a,b,c'.rsplit(b',', -1))
    print(b'a b c'.rsplit(None, -1))
""", "[b'a b']\n[b'a  b  ']\n[]\n[b'a,b']\n[b'a,b']\n[b'a,b,c']\n"
     "[b'a,b,c']\n[b'']\n[b'']\n[b'a', b'b', b'c']\n[b'a', b'b', b'c']\n"
     "[b'a', b'b', b'c']\n[b'a', b'b', b'c']\n")

    # `index`/`rindex` RAISE when the subsection is absent; `find`/`rfind`
    # answer -1. All four were one function, so both halves were wrong:
    # `index` printed -1, and the byte-value form of `find` raised.
    test_gimple_runtime_error("gimple_bytes_index_missing_raises", """\
fn main():
    print(b'abc'.index(b'z'))
""", "ValueError: subsection not found")

    test_gimple_runtime_error("gimple_bytes_rindex_missing_raises", """\
fn main():
    print(b'abc'.rindex(b'z'))
""", "ValueError: subsection not found")

    test_gimple_stdout("gimple_bytes_find_rfind_still_return_minus_one", """\
fn main():
    print(b'abc'.find(b'z'))
    print(b'abc'.rfind(b'z'))
    print(b'abc'.find(300 - 203))
    print(b'abc'.rfind(300 - 203))
    print(b'abc'.find(b'b'))
    print(b'abc'.rfind(b'b'))
    print(b'abc'.find(98))
    print(b'abc'.rfind(98))
    print(b'abc'.index(b'c'))
    print(b'abc'.rindex(b'a'))
    print(b'abc'.index(b'c', 2))
    print(b'abc'.rindex(b'a', 0, 2))
""", "-1\n-1\n0\n0\n1\n1\n1\n1\n2\n0\n2\n0\n")

    # A byte VALUE outside 0-255 is a ValueError, not a silently wrapped
    # one: `& 0xFF` turned 300 into 44, so `count(300)` counted 'c'.
    test_gimple_runtime_error("gimple_bytes_count_out_of_range_raises", """\
fn main():
    print(b'abc'.count(300))
""", "ValueError: byte must be in range(0, 256)")

    # `b[i]` at an explicit subscript RAISES out of range. It answered 0,
    # and 0 is not a neutral value here: it is a real byte value, so
    # `if b[i] == 0:` on a short buffer silently took the true branch.
    test_gimple_runtime_error("gimple_bytes_index_out_of_range_raises", """\
fn main():
    print(b'abc'[10])
""", "IndexError: index out of range")

    test_gimple_runtime_error("gimple_bytes_negative_index_out_of_range_raises", """\
fn main():
    print(b'abc'[-10])
""", "IndexError: index out of range")

    test_gimple_runtime_error("gimple_empty_bytes_index_raises", """\
fn main():
    print(b''[0])
""", "IndexError: index out of range")

    test_gimple_stdout("gimple_bytes_in_range_index_still_works", """\
fn main():
    print(b'abc'[0], b'abc'[1], b'abc'[2], b'abc'[-1], b'abc'[-3])
    print(b'ab'[0], b'ab'[-1])
    total = 0
    for b in b'abc':
        total = total + b
    print(total)
""", "97 98 99 99 97\n97 98\n294\n")

    # Iterating `bytes` yields its INTEGERS. all/any/sum/max/min over a
    # bytes object were either the codegen's constant stub or a reinterpret
    # of the MojoBytes header as a list — so `sum(b'abc')` printed a
    # heap-pointer decimal and `max(b'abc')` printed an address.
    test_gimple_stdout("gimple_bytes_builtins_iterate_as_ints", """\
fn main():
    print(all(b'abc'))
    print(all(b''))
    print(all(b'a0b'))
    print(any(b'abc'))
    print(any(b''))
    print(sum(b'abc'))
    print(sum(b''))
    print(max(b'abc'))
    print(min(b'abc'))
    print(max(b'cba'))
    print(min(b'cba'))
    print(max(b'\\x00\\x7f'))
    print(min(b'\\x00\\x7f'))
""", "True\nTrue\nTrue\nTrue\nFalse\n294\n0\n99\n97\n99\n97\n127\n0\n")

    # `any` asks whether any ELEMENT is truthy, and an element of a bytes
    # object is an int where 0 is falsy — so this is not "is the container
    # non-empty", and `any(b'\\x00')` is False in CPython.
    test_gimple_stdout("gimple_bytes_any_tests_elements", """\
fn main():
    print(any(b'\\x00'))
    print(any(b'\\x00\\x00'))
    print(any(b'\\x00a'))
    print(all(b'\\x00\\x00'))
    print(any(b''))
""", "False\nFalse\nTrue\nTrue\nFalse\n")

    # `list(reversed(b))` and `sorted(b)` had no bytes route: the first
    # produced an EMPTY list (the comprehension cannot iterate a reversed()
    # call) and the second SEGFAULTED, reading the MojoBytes header as a
    # list's data pointer and length.
    test_gimple_stdout("gimple_bytes_reversed_and_sorted", """\
fn main():
    print(list(reversed(b'abc')))
    print(list(reversed(b'')))
    print(bytes(reversed(b'abc')))
    print(sorted(b'cba'))
    print(sorted(b''))
    print(sorted(b'cab'))
    for x in sorted(b'ba'):
        print(x)
""", "[99, 98, 97]\n[]\nb'cba'\n[97, 98, 99]\n[]\n[97, 98, 99]\n97\n98\n")

    # `casefold` exists on str and NOT on bytes; `hex` exists on bytes and
    # NOT on str, and takes no arguments. Each pair used to answer a raw
    # int 0 from the generic unknown-method stub — `str.hex` resolving to
    # the runtime's integer formatter, and `bytes.hex` dropping its
    # argument.
    test_gimple_runtime_error("gimple_bytes_casefold_raises", """\
fn main():
    print(b'abc'.casefold())
""", "AttributeError: 'bytes' object has no attribute 'casefold'")

    test_gimple_runtime_error("gimple_str_hex_raises", """\
fn main():
    print('abc'.hex())
""", "AttributeError: 'str' object has no attribute 'hex'")

    test_gimple_runtime_error("gimple_bytes_hex_takes_no_args_raises", """\
fn main():
    print(b'abc'.hex(2))
""", "TypeError: hex() takes no arguments")

    # str.casefold / swapcase / title / capitalize: all four were missing
    # from the str lowering and answered the unknown-method stub's 0.
    test_gimple_stdout("gimple_str_case_methods", """\
fn main():
    print('aBc'.swapcase())
    print('hello world'.title())
    print('aBC'.capitalize())
    print('abc'.capitalize())
    print('ABC'.casefold())
    print('Hello World'.casefold())
    print('aBc dEf'.swapcase())
    print('a1b c'.title())
    print('hello WORLD'.title())
    print(''.title())
    print(''.capitalize())
    print(''.swapcase())
    print('  lead'.capitalize())
""", "AbC\nHello World\nAbc\nAbc\nabc\nhello world\nAbC DeF\nA1B C\n"
     "Hello World\n\n\n\n  lead\n")

    # A bytes literal did not decode \\a, \\b, \\f or \\v, so b"\\f" was TWO
    # characters (backslash, f) rather than one (0x0c) — a silent wrong
    # value in every bytes literal using them, and an inconsistency with
    # the str path, which decoded all four correctly.
    test_gimple_stdout("gimple_bytes_literal_escapes", """\
fn main():
    print(b'\\f')
    print(b'\\v')
    print(b'\\a')
    print(b'\\b')
    print(b'\\x0c')
    print(b'\\f\\v\\a\\b\\n\\t\\r\\0\\\\')
    print(b'a\\fb\\vc')
    print(b'\\q')
    print(rb'\\f')
    print(len(b'\\f'), len(b'\\n'), len(b'\\x41'))
""", "b'\\x0c'\nb'\\x0b'\nb'\\x07'\nb'\\x08'\nb'\\x0c'\n"
     "b'\\x0c\\x0b\\x07\\x08\\n\\t\\r\\x00\\\\'\nb'a\\x0cb\\x0bc'\nb'\\\\q'\n"
     "b'\\\\f'\n1 1 1\n")

    # `x[a:b:0]` is a ValueError in CPython — a zero step is a
    # contradiction, not an empty range. Every slice helper treated step 0
    # as "step 1", so the compiled path answered the WHOLE sequence.
    test_gimple_runtime_error("gimple_bytes_slice_zero_step_raises", """\
fn main():
    print(b'abc'[1:2:0])
""", "ValueError: slice step cannot be zero")

    test_gimple_runtime_error("gimple_list_slice_zero_step_raises", """\
fn main():
    print([1,2,3][0:3:0])
""", "ValueError: slice step cannot be zero")

    test_gimple_stdout("gimple_bytes_membership_in_containers", """\
fn main():
    print(1 if b'a' in [b'a', b'b'] else 0)
    print(1 if b'c' in [b'a', b'b'] else 0)
    var d = {}
    d[b'a'] = 1
    print(d[b'a'], 1 if b'a' in d else 0)
    var s = {b'a', b'b'}
    print(1 if b'a' in s else 0, len(s))
    s.add(b'a')
    print(len(s))
    for x in s:
        print(x)
""", "1\n0\n1 1\n1 2\n2\nb'a'\nb'b'\n")

    # A needle in a DIFFERENT domain than the container's elements is not a
    # comparison the runtime can perform, and the domains already imply the
    # answer: `b'a' == 'a'` is False in Python, so `'a' in [b'a', b'b']` is
    # False. The list case used to cast the `char *` needle to `MojoBytes *`
    # instead, which gcc -fgimple rejects outright — a hard compile error,
    # not a wrong value. Separate case from the set iteration above because
    # set iteration ORDER is not part of what is being pinned here, and
    # adding locals to that program perturbs it.
    test_gimple_stdout("gimple_bytes_membership_across_domains", """\
fn main():
    print(1 if 'a' in [b'a', b'b'] else 0)
    print(1 if b'a' in ['a', 'b'] else 0)
    print(1 if 'a' in {'a', 'b'} else 0)
    var d = {}
    d[b'a'] = 1
    print(1 if 'a' in d else 0, 1 if b'a' in d else 0)
    print(1 if 'a' in (b'q',) else 0, 1 if b'a' in ('q',) else 0)
""", "0\n0\n1\n0 1\n0 0\n")

    # A bytes KEY is its own dict key domain, so `d[b'a']` and `d['a']` are
    # two distinct entries (Python's answer) rather than one aliasing the
    # other — and a bytes-keyed read finds what a bytes-keyed write stored.
    test_gimple_stdout("gimple_bytes_dict_key_domain", """\
fn main():
    var d = {}
    d[b'a'] = 1
    d['a'] = 2
    print(d[b'a'], d['a'], len(d))
    print(1 if 'a' in d else 0, 1 if b'a' in d else 0)
    var e = {b'x': 1.5}
    print(e[b'x'])
    var g = {b'y': 'z'}
    print(g[b'y'])
    var h = {}
    print(h.setdefault(b'k', 7), h[b'k'])
    var f = {b'a', 'a'}
    print(len(f), 1 if 'a' in f else 0, 1 if b'a' in f else 0)
""", "1 2 2\n1 1\n1.5\nz\n7 7\n2 1 1\n")

    # ...and so must get/pop, which read the same domain they wrote. They
    # did not: both called `_char_to_cstr` on the `MojoBytes *` — casting
    # the POINTER to a char* — and then emitted the str-domain runtime
    # helper, so `d[b'a'] = 7; d.get(b'a')` answered 0 and `d.pop(b'a')`
    # neither found the key nor removed it. `setdefault` already guarded on
    # the key type, which is exactly why only these two were wrong. The
    # runtime halves (mojo_dict_get_bytes_*, mojo_dict_pop_bytes_int) were
    # already there and correct; the call sites just never named them.
    test_gimple_stdout("gimple_bytes_dict_get_pop_bytes_key", """\
fn main():
    var d = {}
    d[b'a'] = 7
    print(d.get(b'a'), d.get(b'z'), d.get(b'z', -1))
    print(d.pop(b'a'), len(d), 1 if b'a' in d else 0)
    var e = {}
    e[b'a'] = 7
    e[b'b'] = 8
    print(e.pop(b'z', -1), len(e))
    print(e.pop(b'a'), e.pop(b'b'), len(e))
    var f = {}
    f[b'k'] = 3
    print(f.setdefault(b'k', 9), f.get(b'k'), len(f))
    var g = {}
    g[b'k'] = 3
    print(g.setdefault(b'j', 9), g.get(b'j'), g.get(b'k'), len(g))
    var h = {b's': 'v'}
    print(h.get(b's'), h.pop(b's'), len(h))
    var m = {b'f': 1.5}
    print(m.get(b'f'))
    # a str key and a bytes key are still two distinct entries
    var n = {}
    n[b'a'] = 1
    n['a'] = 2
    print(n.get(b'a'), n.get('a'), n.pop(b'a'), len(n), n['a'])
""", "7 None -1\n7 0 0\n-1 2\n7 8 0\n3 3 1\n9 9 3 2\nv v 0\n1.5\n1 2 1 1 2\n")

    # `x in <dict>` where the DICT arrived at the test with its static type
    # erased -- a dict handed to an unannotated parameter, which is what any
    # cross-module table looks like -- used to go to `mojo_in_dispatch_int`,
    # and that dispatcher had branches for a list and a set and no dict at
    # all, so it fell off the end and answered False. Compiled, exit 0, no
    # diagnostic; only the ANSWER was wrong, which is why the helper below
    # has to take the dict as a parameter for this to be the erased path.
    #
    # Both key domains are covered because the erased view cannot tell them
    # apart: a str key is a boxed `char *` in the same int64_t the integers
    # use, so the dispatcher's dict branch has to decide between them (the
    # existing `mojo_dict_contains_kw`), and a dict mixing the two domains
    # is the case where deciding wrong is visible.
    test_gimple_stdout("gimple_in_erased_dict_answers_membership", """\
def count_str(keys, d) -> Int:
    var n = 0
    for k in keys:
        if k in d:
            n = n + 1
    return n

def count_int(keys, d) -> Int:
    var n = 0
    for k in keys:
        if k in d:
            n = n + 1
    return n

fn main():
    var names = ["f0", "f1"]
    var byname = {}
    byname["f0"] = 1
    byname["f1"] = 1
    print(count_str(names, byname))
    var nums = [1, 2]
    var bynum = {}
    bynum[1] = 1
    bynum[2] = 1
    print(count_int(nums, bynum))
    # an absent key is still absent, and the mixed-domain dict answers both
    print(count_str(["f0", "f9"], byname))
    print(count_int([1, 9], bynum))
    # A numeric STRING key and the integer it spells are DIFFERENT keys, as
    # in CPython: `1 in {"1": 100}` is False and `{"1": 100}["1"]` is 100.
    # (They used to be one entry, because the dict canonicalized every
    # decimal-looking key into its integer slot; the owner-approved key-domain
    # split makes the key's ORIGIN decide -- see bugs' strings/19 round.)
    var numeric = {}
    numeric["1"] = 100
    print(count_int([1, 2], numeric), 1 if numeric["1"] == 100 else 0)
    return 0
""", "2\n2\n1\n1\n0 1\n")

    # A set's loop TARGET is a fresh binding, not a read of an existing
    # name, so two loops over sets of different element domains in one
    # function must both work. They did not: `_declare_var` is
    # first-decl-wins (deliberately, for every other caller), so the second
    # loop wrote its `char *` elements into the first loop's `MojoBytes *`
    # target and gcc -fgimple rejected the assignment — a hard compile
    # error. Not a bytes/set peculiarity: the int-then-str pair failed
    # identically. Accumulate rather than print: set ITERATION ORDER is not
    # what is under test and is not stable.
    test_gimple_stdout("gimple_set_loop_target_rebinds_across_domains", """\
fn main():
    var n = 0
    for x in {b'a', b'b'}:
        n = n + 1
    for x in {'p', 'q'}:
        n = n + len(x)
    for x in {1, 2}:
        n = n + x
    for x in {10, 20}:
        n = n + x
    print(n)
    print(x)
    var s = {b'z', b'y'}
    for x in s:
        n = n + 1
    for x in {'one', 'two'}:
        n = n + len(x)
    print(n, len(s))
""", "37\n20\n45 2\n")

    test_gimple_stdout("gimple_bytearray_index_remove_insert", """\
fn main():
    var ba = bytearray(b'abcb')
    print(ba.index(98), ba.count(98), ba.rfind(b'b'))
    ba.remove(98)
    print(bytes(ba))
    ba.insert(1, 88)
    print(bytes(ba))
    print(bytes(ba[1:3]))
""", "1 2 3\nb'acb'\nb'aXcb'\nb'Xc'\n")

    # `readonly` used to be constant-folded to False here, on the reasoning
    # that "this representation is always a writable 1-D byte window" — a
    # true statement about the WINDOW and an irrelevant one about the
    # ANSWER, which is the mutability of the object the view was taken
    # over. CPython: True for a bytes-backed view, False for a
    # bytearray-backed one, and True again after `bytes(...)` re-wraps it.
    test_gimple_stdout("gimple_memoryview_descriptors", """\
fn main():
    var mv = memoryview(b'abcd')
    print(mv.nbytes, mv.itemsize, mv.format)
    print(mv.obj)
    print(mv.readonly, mv.c_contiguous)
    print(len(mv.cast('B')))
    var ba = bytearray(b'abcd')
    print(memoryview(ba).readonly, memoryview(ba).c_contiguous)
    print(memoryview(bytes(ba)).readonly, memoryview(bytearray(b'xy')).readonly)
    print(mv.cast('B').readonly, mv[1:3].readonly)
    ba[0] = 90
    print(memoryview(ba).readonly)
""", "4 1 B\nb'abcd'\nTrue True\n4\nFalse True\nTrue False\nTrue True\nFalse\n")

    # The rest of the memoryview descriptor surface, found by the same
    # differential sweep. None of these had a lowering at either the member
    # read or the call form, so each fell to the generic unknown-member path
    # and printed ITS OWN HEAP ADDRESS as a decimal: `mv.shape` printed
    # 4341225952 where CPython prints `(4,)`. That is a silent wrong value
    # twice over — it is not a shape, and it changes every run, so a program
    # comparing it against anything took a branch decided by the allocator.
    test_gimple_stdout("gimple_memoryview_shape_descriptors", """\
fn main():
    var mv = memoryview(b'abcd')
    print(mv.shape)
    print(mv.strides)
    print(mv.suboffsets)
    print(mv.ndim)
    print(mv.c_contiguous, mv.f_contiguous, mv.contiguous)
    print(memoryview(b'').shape)
    print(memoryview(bytearray(b'abc')).shape)
    print(mv[1:3].shape)
    # The CALL form must agree with the member read, or a program that
    # writes `mv.shape` and one that writes `mv.__getattribute__('shape')`
    # would not.
    print(len(str(mv.shape)))
""", "(4,)\n(1,)\n()\n1\nTrue True True\n(0,)\n(3,)\n(2,)\n4\n")

    test_gimple_stdout("gimple_memoryview_tolist", """\
fn main():
    print(memoryview(b'abcd').tolist())
    print(memoryview(bytearray(b'abc')).tolist())
    print(memoryview(b'').tolist())
    print(memoryview(b'abcd')[1:3].tolist())
    for x in memoryview(b'ab').tolist():
        print(x)
""", "[97, 98, 99, 100]\n[97, 98, 99]\n[]\n[98, 99]\n97\n98\n")

    # An out-of-range memoryview read raises a real, CATCHABLE IndexError.
    # It was a print-and-exit, so a program guarding an optional read
    # (`try: v = mv[n] except IndexError: v = None`) died instead of
    # taking the fallback.
    test_gimple_stdout("gimple_memoryview_index_error_is_catchable", """\
fn main():
    var mv = memoryview(b'abcd')
    print(mv[0], mv[3], mv[-1], mv[-4])
    try:
        print(mv[10])
    except IndexError:
        print('caught IndexError')
    try:
        print(mv[-10])
    except IndexError:
        print('caught IndexError neg')
    print(bytes(mv[1:100]), bytes(mv[1:3]))
""", "97 100 100 97\ncaught IndexError\ncaught IndexError neg\n"
     "b'bcd' b'bc'\n")

    # ── constructor-call-site inference reaches METHOD bodies and
    # MemberExpr/BinaryOp arguments ───────────────────────────────────────
    # `Reader(self._p)` / `Reader(self._p + "!")` inside a method: the
    # ctor-argument observation pass only walked free functions and toplevel,
    # and only resolved bare literals/IdentExprs, so these contributed no
    # evidence, the `__init__` param stayed int64_t, and the field printed as
    # a raw pointer decimal.
    test_gimple_stdout("gimple_ctor_arg_from_method_self_field", """\
class Reader:
    def __init__(self, path):
        self._path = path

class Holder:
    def __init__(self, p):
        self._p = p
    def direct(self):
        var r = Reader(self._p)
        return r._path
    def concat(self):
        var r = Reader(self._p + "!")
        return r._path
    def literal(self):
        var r = Reader("lit")
        return r._path

fn main():
    var h = Holder("hello")
    print(h.direct())
    print(h.concat())
    print(h.literal())
""", "hello\nhello!\nlit\n")

    # The positive case is only safe because the evidence is UNANIMOOUS. A
    # slot with mixed `char *`/`double` call-site evidence must stay at the
    # default rather than pick a winner. (Each field here is separately
    # unanimous: a single field cannot be both types in this codegen's
    # one-type-per-field model at all.)
    test_gimple_stdout("gimple_ctor_arg_unanimous_str_and_int", """\
class FromStr:
    def __init__(self, label):
        self.label = label

class FromInt:
    def __init__(self, count):
        self.count = count

fn use_str():
    var o = FromStr("abc")
    return o.label
fn use_int():
    var o = FromInt(42)
    return o.count

fn main():
    print(use_str())
    print(use_int())
""", "abc\n42\n")

    # ── bytes value type (Stage 4): bytes-typed struct fields ────────────
    # `self._buf = b''` in __init__ makes the field a real bytes value, so
    # a slice of the field and `acc += <bytes>` accumulation work end to
    # end (was: char* field -> mojo_cstr_slice -> char*+MojoBytes* pointer
    # arithmetic + a GCC GIMPLE-FE ICE). COMPILE_FAIL_zipfile___init__.
    test_gimple_stdout("gimple_bytes_field_slice_and_augassign", """\
fn chunk() -> bytes:
    return b'hello world'

class Buf:
    def __init__(self):
        self._data = b''
        self._offset = 0

    def fill(self):
        self._data = chunk()

    def drain(self):
        var out = self._data[self._offset:]
        var more = self._data[0:2]
        out += more
        self._data = b''
        self._offset = 0
        return out

def main():
    b = Buf()
    b.fill()
    var r = b.drain()
    print(1 if r == b'hello worldhe' else 0)
    print(len(r))
""", "1\n13\n")

    # ── struct module (binary pack/unpack) ──────────────────────────────
    test_gimple_stdout("gimple_struct_calcsize", """\
fn main():
    print(struct.calcsize('<HH'))
    print(struct.calcsize('>i'))
    print(struct.calcsize('4s2h'))
    print(struct.calcsize('<10s'))
""", "4\n4\n8\n10\n")

    test_gimple_stdout("gimple_struct_pack_unpack_roundtrip", """\
fn main():
    var a = struct.pack('<HH', 1, 2)
    print(len(a), a[0], a[1], a[2], a[3])
    var ta = struct.unpack('<HH', a)
    print(ta[0], ta[1])
    var b = struct.pack('>i', 258)
    print(b[0], b[1], b[2], b[3])
    var tb = struct.unpack('>i', b)
    print(tb[0])
    var c = struct.pack('<q', -1)
    var tc = struct.unpack('<q', c)
    print(tc[0])
    var d = struct.pack('4s', b'ab')
    print(len(d), d[0], d[1], d[2])
    var td = struct.unpack('4s', d)
    print(1 if td[0] == b'ab\\x00\\x00' else 0)
""", "4 1 0 2 0\n1 2\n0 0 1 2\n258\n-1\n4 97 98 0\n1\n")

    test_gimple_stdout("gimple_struct_float_formats", """\
fn main():
    var p = struct.pack('<f', 1.5)
    var t = struct.unpack('<f', p)
    print(t[0])
    var p2 = struct.pack('>d', 2.25)
    var t2 = struct.unpack('>d', p2)
    print(t2[0])
""", "1.5\n2.25\n")

    # A format that MIXES ints and floats. The unpack result is one
    # MojoList, which carries a single element ctype, so this used to
    # degrade wholesale to int64 slots and hand back the float's raw IEEE
    # bits (1 4607182418800017408). The format is a compile-time constant,
    # so each slot's real kind IS statically known — the per-slot kinds are
    # recorded and every statically-indexed read of the result picks the
    # right accessor per index. `print(m)` is the whole-result repr, which
    # reads EVERY slot and so needs its own accessor per slot (see
    # mojo_repr_list_kinds); the un-assigned `print(struct.unpack(...))`
    # spelling is here too, because per-slot kinds are a property of the
    # VALUE and not of whether it was bound to a local.
    # The reads with NO compile-time slot index — iteration, a computed
    # subscript, a copy — are in the two tests below; they are a different
    # mechanism (a BOX, plus the kinds recorded on the value itself) and not
    # a continuation of this one.
    test_gimple_stdout("gimple_struct_mixed_int_float_formats", """\
fn main():
    var m = struct.unpack('<if', b'\\x01\\x00\\x00\\x00\\x00\\x00\\x80?')
    print(m[0])
    print(m[1])
    var q = struct.unpack('>dhh', b'?\\xf0\\x00\\x00\\x00\\x00\\x00\\x00\\x00\\x02\\x00\\x01')
    print(q[0])
    print(q[1])
    print(q[2])
    var b = struct.unpack('<Bd', b'\\x07\\x00\\x00\\x00\\x00\\x00\\x00\\xf0?')
    print(b[0])
    print(b[1])
    print(struct.unpack('<if', struct.pack('<if', 1, 1.0)))
    var n = struct.unpack('<if', struct.pack('<if', 1, 1.0))
    print(n)
    var c, d = struct.unpack('<if', struct.pack('<if', 1, 1.0))
    print(c)
    print(d)
    var s = struct.Struct('<if')
    print(s.unpack(struct.pack('<if', 1, 1.0)))
    var e, f = struct.unpack('<2sH', struct.pack('<2sH', b'ab', 7))
    print(e)
    print(f)
""", "1\n1.0\n1.0\n2\n1\n7\n1.0\n(1, 1.0)\n(1, 1.0)\n1\n1.0\n(1, 1.0)\nb'ab'\n7\n")

    # The uniform cases must be unchanged by the per-slot-kind path — and the
    # whole-result repr has to stay right for them too, which is a different
    # helper from the one a mixed format takes.
    # A DERIVED value — one the codegen never saw as a `struct.unpack` call —
    # used to lose the per-slot kinds entirely and print raw IEEE-754 bits
    # again, because they lived in a table keyed by the C value name the
    # unpack was assigned to. They now travel with the VALUE (the runtime
    # records them on it, `mojo_list_set_kinds`), so `list(t)`, `t[:]`,
    # `t + t` and a copy made by any spelling are right. Every expectation
    # here is CPython's, checked on the same program.
    test_gimple_stdout("gimple_struct_mixed_reads_survive_a_derivation", """\
fn main():
    var b = struct.pack('<if', 1, 1.0)
    var t = struct.unpack('<if', b)
    print(t)
    print(list(t))
    print(t[:])
    print(t + t)
    var c = struct.unpack('>dhh', struct.pack('>dhh', 1.0, 2, 1))
    print(c)
    print(list(c))
    print(c[:])
    print(c + c)
    var s = struct.Struct('>dhh')
    print(list(s.unpack(struct.pack('>dhh', 1.0, 2, 1))))
""", "(1, 1.0)\n[1, 1.0]\n(1, 1.0)\n(1, 1.0, 1, 1.0)\n"
       "(1.0, 2, 1)\n[1.0, 2, 1]\n(1.0, 2, 1)\n(1.0, 2, 1, 1.0, 2, 1)\n"
       "[1.0, 2, 1]\n")

    # A read whose slot index is NOT a compile-time constant. There is no
    # single right C type for the value it produces, because the list holds
    # both an int and a float, so the read boxes a float slot
    # (`mojo_list_get_boxed`) and `print` resolves the box by tag. Before
    # this, all three spellings handed back 4607182418800017408 for 1.0.
    # `t[i]` with a computed `i` and `for x in t` are the two shapes the
    # removed doc named; `list(t)` and `t[:]` exercise the same read on a
    # derived value.
    test_gimple_stdout("gimple_struct_mixed_reads_without_a_static_index", """\
fn main():
    var b = struct.pack('<if', 1, 1.0)
    var t = struct.unpack('<if', b)
    for x in t:
        print(x)
    var i = 1
    print(t[i])
    print(t[0])
    for y in list(t):
        print(y)
    var j = 0
    print(list(t)[j])
    var s = struct.Struct('<if')
    for z in s.unpack(b):
        print(z)
""", "1\n1.0\n1.0\n1\n1\n1.0\n1\n1\n1.0\n")

    # Arithmetic on an element read out of a heterogeneous container. The
    # read produces a BOX (a heap cell, because a float has no int64_t
    # spelling), so the operand has to be taken apart before it can be added
    # to or multiplied by. Before this, `t[i] + 1` printed 4353979905 — the
    # box's own address, which is a silent wrong value and the outcome this
    # repo ranks above every other. `_to_int64` is the hook for an integer
    # context; `_lower_binary` always unpacks as a DOUBLE, because a box only
    # ever holds a float and in Python a float operand makes the whole
    # operation a float one.
    #
    # The sixth and ninth lines are a boxed read whose runtime slot is an
    # INT: `+ 1` on it must answer by the box's KIND (an int word, printed
    # `2` as CPython prints it), not promote to a double (`2.0`). That
    # promotion used to be recorded here as an accepted cost of "always a
    # double"; the read-side box now carries its kind and
    # `_tagged_arith_select` answers by it (`_kind_arith_operand`), so the
    # expectation is CPython's own output. Line seven is the control: a read
    # with a COMPILE-TIME index takes no box at all, so `t[0] + 1` is exact.
    test_gimple_stdout("gimple_heterogeneous_element_arithmetic_unboxes", """\
fn main():
    var t = struct.unpack('<if', struct.pack('<if', 1, 1.5))
    var i = 1
    print(t[i])
    print(t[i] + 1)
    print(t[i] * 2.0)
    print(str(t[i]))
    print(f"{t[i]}")
    var k = 0
    print(t[k] + 1)
    print(t[0] + 1)
    var a = [1, 2.5]
    for x in a:
        print(x + 1)
""", "1.5\n2.5\n3.0\n1.5\n1.5\n2\n2\n2\n3.5\n")

    # The SAME case one level down, in the spelling that is not `var`:
    # `b = [1, 2.5]` / `t = struct.unpack(...)` is an `AssignStmt`, and the
    # per-slot-kind side tables were carried across only by the VarDecl path,
    # so every read of the assigned name used the container's PROMOTED
    # element type ('double') — `b[0]` printed `5e-324`, the int slot's bit
    # pattern read as a denormal double, and the loop printed `5e-324` too.
    # Exit 0, no diagnostic, and the identical `var` spelling one line away
    # was right. `c` is the control: a homogeneous list is untouched, and
    # `t`'s two reads are the static-index and computed-index cases of the
    # same value.
    test_gimple_stdout("gimple_heterogeneous_reads_survive_a_plain_assignment", """\
fn main():
    b = [1, 2.5]
    print(b)
    print(b[0])
    var i = 0
    print(b[i])
    for y in b:
        print(y)
    t = struct.unpack('<if', struct.pack('<if', 1, 1.5))
    print(t[0])
    var j = 1
    print(t[j])
    for z in t:
        print(z)
    c = [1, 2, 3]
    for w in c:
        print(w)
""", "[1, 2.5]\n1\n1\n1\n2.5\n1\n1.5\n1\n1.5\n1\n2\n3\n")

    # The same limit one level lower, without `struct` at all: a
    # HETEROGENEOUS LITERAL. `[1, 2.5]` used to append the int through the
    # list-wide 'double' suffix, so the literal printed `[1.0, 2.5]` and
    # iterated as `1.0, 2.5`. The uniform cases must be untouched — a
    # promoted `[1, 2.0]` still holds two doubles, and an all-int list is
    # unchanged.
    test_gimple_stdout("gimple_heterogeneous_list_literal_keeps_each_slot", """\
fn main():
    var a = [1, 2.5]
    print(a)
    for y in a:
        print(y)
    var i = 0
    print(a[i])
    var j = 1
    print(a[j])
    print(len(a))
    print([1, 2.0])
    print([1, 2, 3])
    print(['a', 1])
    for e in [1, 2.5]:
        print(e)
    var f = [1, 2.5]
    print(list(f))
    print(f[:])
""", "[1, 2.5]\n1\n2.5\n1\n2.5\n2\n[1, 2.0]\n[1, 2, 3]\n['a', 1]\n"
       "1\n2.5\n[1, 2.5]\n[1, 2.5]\n")

    # `list(<a mixed list>)` is a copy of RAW WORDS with the source's kinds,
    # not a typed walk: a copy read by index, by iteration, or copied again
    # must answer each slot by its own kind. The typed walk read the int slot
    # as a double (`[5e-324, 2.5]`) because the promoted element type is
    # 'double' (CPython: `[1, 2.5]` / `1` / `2.5` / `1` / `2.5` / `[1, 2.5]`).
    test_gimple_stdout("gimple_list_copy_of_mixed_list_reads_each_slot", """\
fn main():
    var f = [1, 2.5]
    var g = list(f)
    print(g[0])
    print(g[1])
    for y in g:
        print(y)
    print(list(list(f)))
    print(list(f)[0])
""", "1\n2.5\n1\n2.5\n[1, 2.5]\n1\n")

    # A `struct.Struct` handle held in a CLASS ATTRIBUTE has no local name
    # for the codegen to have recorded the handle's format against, so its
    # unpack result had no per-slot kinds at all and a mixed format's float
    # slot came back as its raw bits on every statically-indexed read
    # (`t[1]`) — the class-attribute residue the removed doc named. Two
    # classes declaring the SAME attribute name with DIFFERENT formats is
    # the case where guessing would be wrong, so the lookup is keyed by the
    # owning type and both must come out right.
    test_gimple_stdout("gimple_struct_class_attribute_handle_format_known", """\
struct A:
    var F = struct.Struct('<if')

    def go(self):
        var t = self.F.unpack(struct.pack('<if', 1, 2.5))
        print(t)
        print(t[0])
        print(t[1])
        var p, q = self.F.unpack(struct.pack('<if', 1, 2.5))
        print(p)
        print(q)

struct B:
    var F = struct.Struct('<2f')

fn main():
    var a = A()
    a.go()
    var t = A.F.unpack(struct.pack('<if', 3, 4.5))
    print(t)
    print(t[0])
    print(t[1])
    var b = B()
    var u = b.F.unpack(struct.pack('<2f', 1.5, 2.5))
    print(u)
    print(u[0])
    print(u[1])
""", "(1, 2.5)\n1\n2.5\n1\n2.5\n(3, 4.5)\n3\n4.5\n(1.5, 2.5)\n1.5\n2.5\n")

    # The same value crossing a FUNCTION boundary. The kinds are recorded on
    # the value at runtime, so the whole-result repr was already right; the
    # read with no compile-time index additionally needs to be LOWERED as a
    # boxed read, and whether it may be is a compile-time question the
    # per-value marker cannot answer — the name the kinds were recorded
    # against died with the callee's frame. So the callee is scanned
    # whole-program before anything is lowered (the same shape as the
    # existing return-ELEMENT-type inference) and the call site reads the
    # answer back. A callee that returns a UNIFORM format is in the test on
    # purpose: it must keep the plain accessor it always had.
    test_gimple_stdout("gimple_struct_mixed_reads_survive_a_function_boundary", """\
fn make(buf: DynamicVector):
    return struct.unpack('<if', buf[0])

fn uniform(buf: DynamicVector):
    return struct.unpack('<HH', buf[0])

fn main():
    var u = make([struct.pack('<if', 7, 0.5)])
    print(u)
    print(u[0])
    print(u[1])
    for x in u:
        print(x)
    var i = 1
    print(u[i])
    print(list(u))
    var v = uniform([struct.pack('<HH', 4, 5)])
    print(v)
    print(v[0])
    print(v[1])
""", "(7, 0.5)\n7\n0.5\n7\n0.5\n0.5\n[7, 0.5]\n(4, 5)\n4\n5\n")

    # The per-slot kinds travel with the VALUE, keyed by the live list's
    # address in a runtime side table — and that table's DELETE was clearing
    # the slot outright instead of closing the probe gap, so freeing one list
    # stripped the kinds off every other live list that shared its probe
    # cluster. Heap MojoLists were 64 bytes apart (sizeof was 56, malloc's
    # size class rounds up; the 2026-12-08 shrink made them 40 B in 48-byte
    # blocks, and 48 still shares the factor 16 with every power-of-two
    # table, so the multiplicative hash is what keeps the clusters apart and
    # stays required), and a bare `addr & mask` home function put EVERY
    # kinds row in one cluster and the collision was the norm, not a
    # coincidence: `pick()` below frees its first local on return, and the
    # list it RETURNS is allocated one malloc block later, so its repr came back
    # through the no-kinds fallback — which reads each slot with
    # mojo_list_get_int and hands a double's IEEE-754 bit pattern to
    # strlen. It segfaulted. Both halves are pinned here: the printed repr
    # and element reads (which go through mojo_list_get_boxed, so they need
    # the row), and the survival of a second, longer-lived list in the same
    # function (the direct-collision shape, without a callee boundary).
    test_gimple_stdout("gimple_kinds_survive_a_sibling_list_being_freed", """\
fn mixed(x: Float64, s: String) -> List:
    return [x, 1, s]

fn drop_one() -> List:
    var first = mixed(1.5, "aa")
    var kept = mixed(9.5, "zz")
    return kept

fn main():
    var b = drop_one()
    print(b)
    var i = 0
    print(b[i])
    var j = 1
    print(b[j])
    print(b[2] == "zz")
    var a = mixed(2.5, "yy")
    var c = mixed(3.5, "xx")
    print(a)
    print(c)
    print(list(a), list(c))
""", "[9.5, 1, 'zz']\n9.5\n1\nTrue\n[2.5, 1, 'yy']\n[3.5, 1, 'xx']\n[2.5, 1, 'yy'] [3.5, 1, 'xx']\n")

    # A MIXED LIST LITERAL returned across a function boundary, read at a
    # computed index. Two hops, because the bug needed both: a helper that
    # returns a mixed literal, and a wrapper that returns the helper's result
    # BY NAME. Without the fix the runtime list really is kinds-marked
    # (`mojo_list_set_kinds` is emitted for it) but the compile-time marker
    # is missing, so `b[i]` picked an accessor by guesswork and read the
    # Float64 slot through `mojo_list_get_str` — the printed "pointer" was
    # the float's own bits, and this SIGSEGVed.
    #
    # Asserted over three shapes because each one can be fixed alone: the
    # direct return, the by-name return through a wrapper (which is what
    # needs the callee fixpoint), and a HOMOGENEOUS literal that must still
    # NOT be marked — over-approximating here would cost a boxed read on
    # every list the program builds, and the third case is what holds that
    # line.
    test_gimple_stdout("gimple_kinds_survive_a_mixed_list_literal_returned",
                       """\
fn mixed(x: Float64, s: String) -> List:
    return [x, 1, s]

fn main():
    var b = mixed(9.5, "zz")
    print(b)
    var i = 0
    print(b[i])
""", "[9.5, 1, 'zz']\n9.5\n")

    test_gimple_stdout("gimple_kinds_survive_a_mixed_list_returned_by_name",
                       """\
fn mixed(x: Float64, s: String) -> List:
    return [x, 1, s]

fn drop_one() -> List:
    var first = mixed(1.5, "aa")
    var kept = mixed(9.5, "zz")
    return kept

fn main():
    var b = drop_one()
    print(b)
    var i = 0
    print(b[i])
""", "[9.5, 1, 'zz']\n9.5\n")

    test_gimple_stdout("gimple_a_homogeneous_list_return_is_not_marked",
                       """\
fn three(n: Int) -> List:
    return [n, n + 1, n + 2]

fn main():
    var b = three(1)
    print(b)
    var i = 0
    print(b[i])
""", "[1, 2, 3]\n1\n")

    test_gimple_stdout("gimple_struct_uniform_formats_still_uniform", """\
fn main():
    var d = struct.unpack('<2f', b'\\x00\\x00\\x80?\\x00\\x00\\x00@')
    print(d[0])
    print(d[1])
    print(d)
    var i = struct.unpack('<3i', b'\\x01\\x00\\x00\\x00\\x02\\x00\\x00\\x00\\x03\\x00\\x00\\x00')
    print(i[0])
    print(i[1])
    print(i[2])
    print(i)
    var s = struct.unpack('<4s', b'ab\\x00\\x00')
    print(s[0])
    print(s)
    print(struct.unpack('>dhh', struct.pack('>dhh', 1.0, 2, 1)))
    print(struct.unpack('<Bd', struct.pack('<Bd', 7, 1.0)))
    print(struct.unpack('<2sH', struct.pack('<2sH', b'ab', 7)))
""", "1.0\n2.0\n(1.0, 2.0)\n1\n2\n3\n(1, 2, 3)\nb'ab\\x00\\x00'\n(b'ab\\x00\\x00',)\n(1.0, 2, 1)\n(7, 1.0)\n(b'ab', 7)\n")

    # `struct`'s call surface is positional-only, with three measured
    # exceptions (`Struct(format=)`, and `buffer=`/`offset=` on both
    # `unpack_from`s). Before the arguments were bound, `node.kwargs` was
    # never read at all: `s.unpack_from(b, offset=2)` read offset 0 and
    # returned a well-formed tuple of the WRONG fields, and
    # `struct.calcsize(fmt='<HH')` returned 0 where CPython raises. Every
    # entry point is exercised here, and the exception text is compared
    # because the silent 0 was the whole failure.
    test_gimple_stdout("gimple_struct_keyword_arguments", """\
fn main():
    var b = b'\\x00\\x00\\x05\\x00\\x06\\x00'
    var s = struct.Struct('<HH')
    print(struct.unpack_from('<HH', b, offset=2)[0])
    print(struct.unpack_from('<HH', b, offset=2)[1])
    print(struct.unpack_from('<HH', buffer=b, offset=2)[0])
    print(s.unpack_from(b, offset=2)[0])
    print(s.unpack_from(buffer=b, offset=2)[0])
    print(struct.Struct(format='<HH').size)
    try:
        print(struct.calcsize(fmt='<HH'))
    except TypeError as e:
        print('calcsize:', e)
    try:
        print(struct.pack(fmt='<H', v=1))
    except TypeError as e:
        print('pack:', e)
    try:
        print(struct.unpack(fmt='<HH', buffer=b))
    except TypeError as e:
        print('unpack:', e)
    try:
        print(struct.iter_unpack(fmt='<HH', buffer=b))
    except TypeError as e:
        print('iter_unpack:', e)
    try:
        struct.pack_into('<HH', bytearray(8), offset=0, v=1, w=2)
        print('pack_into: no-error')
    except TypeError as e:
        print('pack_into:', e)
    try:
        print(s.pack(v=1, w=2))
    except TypeError as e:
        print('Struct.pack:', e)
    try:
        print(s.unpack(buffer=b))
    except TypeError as e:
        print('Struct.unpack:', e)
    try:
        s.pack_into(bytearray(8), offset=0, v=1, w=2)
        print('Struct.pack_into: no-error')
    except TypeError as e:
        print('Struct.pack_into:', e)
    try:
        print(struct.unpack_from('<HH', b, bogus=2))
    except TypeError as e:
        print('unpack_from bogus:', e)
    try:
        print(struct.unpack_from('<HH', b, buffer=b))
    except TypeError as e:
        print('unpack_from twice:', e)
    try:
        print(struct.unpack_from(buffer=b, offset=2))
    except TypeError as e:
        print('unpack_from no fmt:', e)
    try:
        print(s.unpack_from(offset=2))
    except TypeError as e:
        print('Struct.unpack_from no buf:', e)
    try:
        print(struct.Struct(bogus=1))
    except TypeError as e:
        print('Struct bogus:', e)
    # `str(e)` is the bare message, character-for-character CPython's (the
    # runtime stores the detail only; the `TypeError: ` prefix appears solely
    # in the uncaught form). These cases pin the MESSAGE, which is CPython's
    # arg-clinic text for each entry point.
""", "5\n6\n5\n5\n5\n4\n"
        "calcsize: _struct.calcsize() takes no keyword arguments\n"
        "pack: _struct.pack() takes no keyword arguments\n"
        "unpack: _struct.unpack() takes no keyword arguments\n"
        "iter_unpack: _struct.iter_unpack() takes no keyword arguments\n"
        "pack_into: _struct.pack_into() takes no keyword arguments\n"
        "Struct.pack: Struct.pack() takes no keyword arguments\n"
        "Struct.unpack: Struct.unpack() takes no keyword arguments\n"
        "Struct.pack_into: Struct.pack_into() takes no keyword arguments\n"
        "unpack_from bogus: unpack_from() got an unexpected keyword argument 'bogus'\n"
        "unpack_from twice: argument for unpack_from() given by name ('buffer') and position (2)\n"
        "unpack_from no fmt: unpack_from() takes at least 1 positional argument (0 given)\n"
        "Struct.unpack_from no buf: unpack_from() missing required argument 'buffer' (pos 1)\n"
        "Struct bogus: Struct() missing required argument 'format' (pos 1)\n")

    test_gimple_stdout("gimple_struct_unpack_from_and_error", """\
fn main():
    var u = struct.unpack_from('<H', b'\\xff\\x01\\x00\\x02', 2)
    print(u[0])
    try:
        var bad = struct.unpack('<HH', b'\\x01\\x00')
        print('no-error')
    except struct.error:
        print('caught')
""", "512\ncaught\n")

    # Stage 2 — struct.Struct instances (compiled-once format).
    test_gimple_stdout("gimple_struct_Struct_instance", """\
fn main():
    var s = struct.Struct('<HH')
    print(s.size)
    print(s.format)
    var t = s.unpack(b'\\x0a\\x00\\x14\\x00')
    print(t[0], t[1])
    var p = s.pack(3, 4)
    print(p[0], p[2])
    var u = s.unpack_from(b'\\x00\\x0a\\x00\\x14\\x00', 1)
    print(u[0], u[1])
""", "4\n<HH\n10 20\n3 4\n10 20\n")

    test_gimple_stdout("gimple_struct_Struct_class_attr", """\
struct CentralDir:
    FIELD_STRUCT = struct.Struct('<HH')

    fn read(self, data: bytes):
        var t = self.FIELD_STRUCT.unpack(data)
        print(t[0], t[1], self.FIELD_STRUCT.size)

fn main():
    var c = CentralDir()
    c.read(b'\\x01\\x00\\x02\\x00')
""", "1 2 4\n")

    # `Struct.format` and `Struct.size` are DATA attributes (CPython models
    # both as getset_descriptors on the type), not methods: reading one
    # gives the format string / the byte count, and CALLING one is a
    # TypeError. The call used to escape the struct-receiver dispatch
    # entirely — `format` is spelled like a container method, so it reached
    # the container-method name-guess and became `mojo_obj_call1(handle,
    # "format", 70)`, a runtime function that is a documented hardcoded
    # `return 0`: a silent wrong value with exit 0, indistinguishable from a
    # real 0. `size` is not in that list and instead fell through to a call
    # to the phantom C symbol `_MojoStructFmt_size`, a LINK failure. The
    # namespace is closed and fully modelled, so both are now the
    # determinate exception they are in CPython, and a name that is not an
    # attribute of the type at all is the AttributeError.
    test_gimple_stdout("gimple_struct_Struct_data_attr_call_raises", """\
fn main():
    var s = struct.Struct('<HH')
    print(s.size, s.format)
    try:
        s.format(70)
        print('no-error')
    except TypeError:
        print('format TypeError')
    try:
        s.size()
        print('no-error')
    except TypeError:
        print('size TypeError')
    try:
        s.nosuch(1)
        print('no-error')
    except AttributeError:
        print('nosuch AttributeError')
""", "4 <HH\nformat TypeError\nsize TypeError\nnosuch AttributeError\n")

    # A module-level runtime CONSTRUCTOR's result, returned from a function.
    # The lowering builds a real `MojoStructFmt *` (mojo_struct_new) and knows
    # its type exactly, but the type ESTIMATOR that writes the function's C
    # prototype had no row for it and answered `int64_t` — so the body was
    # obliged to box the handle through `void *` to satisfy the declaration,
    # and every consumer of the returned value degraded: `s.size` became
    # `_mojo_dispatch_getattr` on an untyped value and raised
    # `AttributeError: size` (exit 1) from a program CPython runs cleanly.
    # Both sides now read one table (mojo/middle/types.py's
    # _STRUCT_MODULE_FN_RETVALS), so they cannot disagree again.
    test_gimple_stdout("gimple_struct_ctor_result_returned_from_function", """\
fn make():
    return struct.Struct('<HH')

fn main():
    var s = make()
    print(s.size)
    print(s.format)

main()
""", "4\n<HH\n")

    # A method call on a struct passed as a free-function PARAMETER. Only the
    # method's NAME varies below, and nothing else about each class does: a
    # parameter used as a method receiver contributes no field accesses, so
    # the struct-inference branch never ran for it and the parameter was
    # decided entirely by a chain of name-based builtin-container fallbacks.
    # `get`/`items`/`keys` -> `MojoDict *`, `hex`/`decode` -> `MojoBytes *`,
    # `append`/`other` -> the `int64_t` default, `find` -> `int64_t` too
    # (its own name poisoned the field-access counter the string heuristic
    # gates on). Four of these eight crashed in a builtin container's runtime
    # helper; the other four boxed the `Box *` and printed it as a decimal
    # with exit 0. The call site is the only place this codegen ever knows
    # the argument's type, so that is where the answer now comes from.
    test_gimple_stdout("gimple_method_call_on_struct_param_not_mistyped", """\
class G:
    def __init__(self, v):
        self.v = v
    def get(self, a):
        return 1
class I:
    def __init__(self, v):
        self.v = v
    def items(self, a):
        return 2
class K:
    def __init__(self, v):
        self.v = v
    def keys(self, a):
        return 3
class A:
    def __init__(self, v):
        self.v = v
    def append(self, a):
        return 4
class F:
    def __init__(self, v):
        self.v = v
    def find(self, a):
        return 5
class H:
    def __init__(self, v):
        self.v = v
    def hex(self, a):
        return 6
class D:
    def __init__(self, v):
        self.v = v
    def decode(self, a):
        return 7
class O:
    def __init__(self, v):
        self.v = v
    def other(self, a):
        return 8

def use_g(p):
    return p.get(0)
def use_i(p):
    return p.items(0)
def use_k(p):
    return p.keys(0)
def use_a(p):
    return p.append(0)
def use_f(p):
    return p.find(0)
def use_h(p):
    return p.hex(0)
def use_d(p):
    return p.decode(0)
def use_o(p):
    return p.other(0)

def main():
    print(use_g(G('s')), use_i(I('s')), use_k(K('s')), use_a(A('s')))
    print(use_f(F('s')), use_h(H('s')), use_d(D('s')), use_o(O('s')))

main()
""", "1 2 3 4\n5 6 7 8\n")

    # The sharpest form of the same defect: BOTH spellings in one binary, on
    # the same object, one line apart. The local receiver was always right
    # (`self` is a known struct pointer, so `_lower_struct_method_call`
    # resolves it); the identical call arriving as an argument was not. There
    # was no diagnostic and the exit code was 0.
    test_gimple_stdout("gimple_method_call_on_struct_param_matches_local", """\
class Box:
    def __init__(self, v):
        self.v = v
    def get(self):
        return self.v

def meth(b):
    return b.get()

def main():
    b = Box('str')
    print(meth(b))
    print(b.get())

main()
""", "str\nstr\n")

    # A field read through the same parameter is unaffected (`char *` and no
    # builtin-container mis-typing), and a method on a REAL dict parameter
    # still resolves as a dict — the fix decides from the call site's argument
    # type, not from a blanket "prefer a user struct over a container".
    test_gimple_stdout("gimple_struct_param_field_and_dict_receiver_unaffected", """\
class Box:
    def __init__(self, v):
        self.v = v

def field(b):
    return b.v

def dict_size(d):
    return len(d)

def main():
    print(field(Box('str')))
    print(dict_size({'a': 1, 'b': 2}))

main()
""", "str\n2\n")

    # A parameter ANNOTATED `str` handed a non-string. In Python an
    # annotation is documentation, not a cast, so every line of this is
    # legal and prints what CPython prints. `char *` is this dialect's
    # string slot (`_TYPE_MAP` maps only `str`/`String` to it), so the call
    # site used to satisfy the annotation by BIT-REINTERPRETING the integer:
    # `Dialog(5)` emitted `_t3 = (void *)_t5; _t4 = (char *)_t3;` with
    # `_t5 = (int64_t)5`, and the first `mojo_print` then `strlen`ed address
    # 5 — SIGSEGV, exit -11, not even the line before it reached stdout
    # (both docs FIXED and DELETED with the fix, so this comment is the
    # record, and the fix is named rather than the docs because a deleted
    # doc is a citation with no referent: a9c78439. The same crash was
    # filed a second time under the name of a struct method returning one
    # of its own `str` fields, whose diagnosis pointed at the method's
    # return path and was wrong — the generated C for `Dialog_show` is a
    # correct `char *` load and the fault is entirely upstream, at the
    # constructor's argument.)
    #
    # Every spelling of the same mistake is here — a bare literal, a local,
    # and a value reached through a method — and the string cases are here
    # too, because the fix routes an UNTRACKED int64_t through the runtime's
    # own discriminator (`mojo_cstr_or_int_str`) rather than a cast, and that
    # must still hand a genuine boxed `char *` back as the same address.
    #
    # The two large values are the ones the discriminator gets WRONG: it is a
    # range test, so it calls every positive int64 in [2^31, 2^47) a pointer.
    # They are here because the codegen PROVABLY knows an integer literal is
    # an integer, and supplies the answer rather than asking (see
    # commit f7343ee40, whose
    # dict-key spelling has its own test below).
    test_gimple_stdout("gimple_annotated_str_param_given_a_non_str", """\
class Dialog:
    def __init__(self, widgetName: str):
        self.widgetName = widgetName
    def show(self):
        return self.widgetName

def echo(s: str):
    print(s)

def main():
    a = Dialog(5)
    print(a.widgetName)
    print(a.show())
    n = 7
    echo(n)
    echo("hello")
    echo(3000000001)
    big = 1099511627776
    echo(big)
main()
""", "5\n5\n7\nhello\n3000000001\n1099511627776\n")

    # A large integer as a dict key. `mojo_boxed_is_str` — the runtime's
    # str-vs-container discriminator, and what the dict's `_kw` entry points
    # ask — is a RANGE test (`_mojo_ptr_shaped`: below 2 GiB, below 2^47), so
    # it calls every positive int64 in [2^31, 2^47) a pointer, and
    # `mojo_dict_set_int_kw(d, 3000000000, 1)` became
    # `mojo_dict_set_int(d, (char *)3000000000, 1)` — a `strcmp` of address
    # 3000000000. SIGSEGV, at -O0, -O2 and under AddressSanitizer alike.
    #
    # The fix is the codegen SUPPLYING the answer, not a better range: an
    # integer literal cannot be a pointer at any magnitude, so the call site
    # knows, and a literal or a local bound from one now renders its decimal
    # and uses the ordinary dict entry point (which re-normalises the text
    # through `_canon_int`, so it is the same integer slot). The `lambda`
    # line is the other half of the contract: a value the codegen genuinely
    # cannot type still goes through the `_kw` twin, and a string passed
    # through one must still be found.
    test_gimple_stdout("gimple_dict_key_above_2gb_is_an_integer", """\
def main():
    d = {}
    d[3000000000] = 1
    print(d[3000000000])
    k = 3000000002
    d[k] = 2
    print(d[k])
    print(3000000000 in d)
    print(1099511627776 in d)
    s = {}
    s["a"] = 7
    f = lambda q: s[q]
    print(f("a"))
    print(s["a"])
main()
""", "1\n2\nTrue\nFalse\n7\n7\n")

    # The producers of the same fact, so the case above is not the only thing
    # standing between a COMPUTED large key and a SIGSEGV.
    # `gen._int_word_vals` records "this value holds a plain Python integer",
    # and it was seeded only from `_lower_IntLiteral` — so `i + 1`, `-1` and
    # `j * 1000000000` were all still asked of the runtime's range-only
    # discriminator, which calls every positive int64 in [2^31, 2^47) a
    # pointer: `mojo_dict_set_int_kw(d, 3000000001, 1)` is a `strcmp` of
    # address 3000000001.  None of it involves inference, which is what keeps
    # the table monotone-safe — a miss falls back to today's behaviour and
    # never to a crash.
    #
    # The five cases below are the five distinct LOSSES between the literal and
    # the key, not five spellings of one:
    #
    #   * the ARITHMETIC RESULT and the unary spelling — `i + 1`, `i * 3`,
    #     `-1`, `~n`, `base << 1`, `m % 4`, and `//`, which never reaches the
    #     binary tail where the other operators are covered;
    #   * the STORE — a large key ASSIGNED to a name (`var x = ...`, `x += ...`)
    #     rather than written at the subscript, which loses the record the
    #     literal seeded;
    #   * the MODULE-GLOBAL store, a separate hop: writing into the globals
    #     struct is its own helper, and READING a global mints a fresh temp
    #     whose record has to be carried across as well;
    #   * `**` and the ternary, the other two ways a large key is computed
    #     rather than written;
    #   * the CONSUMERS other than the subscript store — `+=`, `.get` with and
    #     without a default, `in`, `.pop`, `.setdefault`, a dict literal whose
    #     key is computed, `sorted(d.keys())`.
    #
    # The operand-WIDENING cast sits inside the first of those and is why a
    # two-operand rule alone marks nothing: `base + 1` lowers its literal `1`
    # to an `int64_t` temp through exactly that block.  See `_mark_known_int`
    # and `_INT_ARITH_OPS`.
    #
    # The string half is the SOUNDNESS contract and is why this is not just a
    # list of integers: the SAME `+` on two `char *` operands must stay a
    # `mojo_str_cat`, and the resulting key must still be FOUND.  A producer
    # that marked a pointer would turn these into a silent wrong answer, which
    # this codebase rates as worse than the crash it replaces.
    #
    # `echo(base + 1)` is the SECOND consumer of the same table (an annotated
    # `str` parameter, which `_emit_call` either stringifies or hands to
    # `mojo_cstr_or_int_str`); `gimple_annotated_str_param_given_a_non_str`
    # above covers it for a literal and a plain local.

    # SIGSEGV (exit -11), empty stdout, on the tree before this: every one
    # of the eight computed keys below.

    test_gimple_stdout("gimple_dict_key_computed_is_still_an_integer", """\
def echo(s: str):
    print(s)

def main():
    d = {}
    base = 3000000000
    d[base + 1] = "add"
    print(d[base + 1])
    print(base + 1 in d)
    i = 7
    d[i * 3] = "mul"
    print(d[i * 3])
    d[i - 2] = "sub"
    print(d[i - 2])
    d[-1] = "neg"
    print(d[-1])
    n = -3000000000
    d[~n] = "invert"
    print(d[~n])
    d[base << 1] = "shift"
    print(d[base << 1])
    m = 10
    d[m % 4] = "mod"
    print(d[m % 4])
    d[6000000000 // 2] = "floordiv"
    print(d[6000000000 // 2])
    echo(base + 1)
    s = {}
    a = "foo"
    b = "bar"
    s[a + b] = 1
    print(s[a + b])
    print(s["foo" + "bar"])
main()
""", "add\nTrue\nmul\nsub\nneg\ninvert\nshift\nmod\nfloordiv\n3000000001\n1\n1\n")

    # The same computed key through the OTHER dict entry points, because they
    # are separate consumers and not all of them route through the one
    # subscript-store the case above covers: `+=` (two key conversions in one
    # statement), `.get` with and without a default, `in`, `.pop`,
    # `.setdefault`, a dict LITERAL whose key is a computed expression, and
    # `sorted(d.keys())` (the key is re-materialised as text there). A fix
    # that reached the plain store and nothing else would leave most of these
    # crashing, which is why they are enumerated rather than left implied.

    # SIGSEGV on the tree before, at the `+=` line: the other dict entry
    # points are SEPARATE consumers and not all of them route through the one
    # subscript store the case above covers.

    test_gimple_stdout("gimple_dict_key_computed_reaches_every_dict_consumer", """\
def main():
    base = 3000000000
    d = {}
    d[base + 1] = 10
    d[base + 1] += 5
    print(d[base + 1])
    print(d.get(base + 1))
    print(d.get(base + 2, -1))
    print(base + 1 in d)
    print(d.pop(base + 1))
    print(base + 1 in d)
    d.setdefault(base + 3, 7)
    print(d[base + 3])
    e = {3000000000 + 2: "lit"}
    print(e[3000000002])
    for k in sorted(d.keys()):
        print(k)
main()
""", "15\n15\n-1\nTrue\n15\nFalse\n7\nlit\n3000000003\n")


    # `d.keys()`/`d.items()` hand back key OBJECTS, not their text spelling —
    # CPython's view contract, and the last thing the int-key/tuple-key domain
    # was missing (`tools/pydiff_corpus/containers/15`, `/16`). Three shapes,
    # because each one is a different producer in the runtime and a different
    # element type in the codegen:
    #
    #  * an INTEGER key (`squares[i] = i * i`, no annotation anywhere) —
    #    `sorted(d.keys())` used to sort the decimal SPELLINGS and print them
    #    quoted (`['-1', '-2', '0', '1', '2', '3']`);
    #  * a TUPLE key, which the slot keeps as an owned OBJECT beside its
    #    content key — `sorted(d.keys())` used to print the `T1100032...`
    #    content spelling, and `sorted(d.items())` sorted those spellings;
    #  * a dict that CROSSED a function boundary, where no store was observed,
    #    so the codegen can only say "the runtime knows" and the per-slot kinds
    #    row must carry a str key's 'p' through a list typed `int64_t`.
    #
    # CPython is the oracle (no hand-written expectation to rot), and every
    # line here was wrong before the change in exactly the way the comment
    # says. `for k in d` is deliberately NOT in this case: dict ITERATION has
    # its own case below (`gimple_dict_iteration_yields_key_objects`), which
    # is where the closing half of the same contract lives — a dict loop now
    # binds the key OBJECT too, so no view disagrees with another.
    test_gimple_matches_cpython("gimple_dict_views_yield_key_objects", """\
def int_keyed() -> Int:
    squares = {}
    for i in range(-2, 4):
        squares[i] = i * i
    print(squares)
    print(sorted(squares.keys()))
    print(sorted(squares.values()))
    print(sorted(squares.items())[0])
    print(list(squares.keys()))
    print(1.0 in squares, squares.get(2.0))
    return len(squares.keys())

def tuple_keyed() -> Int:
    grid = {}
    grid[(0, 0)] = "origin"
    grid[(0, 1)] = "east"
    grid[(1, 0)] = ""
    grid[(-1, 0)] = 0
    print(sorted(grid.keys()))
    print(sorted(grid.items())[0])
    for k in grid.keys():
        print(k, k[0])
    return len(grid.keys())

def str_keyed(d) -> Int:
    n = 0
    for k in d.keys():
        if k.startswith("a"):
            n += 1
    print(sorted(d.keys()))
    print(sorted(d.items()))
    return n

def main():
    print(int_keyed())
    print(tuple_keyed())
    print(str_keyed({"apple": 1, "bob": 2, "avocado": 3}))
main()
""")

    # `for k in d` binds the key OBJECT, like every other view — the half the
    # case above left out on purpose. It used to lower through
    # `mojo_dict_iter_key`, which returns the key's TEXT, so an int-keyed dict
    # answered `-2` here and `-2` there only by accident of `print`: the
    # disagreement was visible the moment the key was USED as a value
    # (`for k in squares: print(k + 1)` concatenated `-21` where CPython adds
    # to `-1`). `k` now comes back as the same object `d.keys()` yields.
    #
    # Five cases, one per input of the loop's KEY-DOMAIN decision
    # (`_dict_loop_key_domain`):
    #  * an ANNOTATED `Dict[Int, Int]` local — the annotated-name analysis,
    #    the existing integer iterator;
    #  * a dict whose every key store was a proven INTEGER LITERAL — the
    #    observed-store half of the same `int` answer, also the integer
    #    iterator, and the branch this round added;
    #  * a STR domain from observed stores — the text fast path is kept, and
    #    the target must still behave as a string (concat, len, startswith,
    #    use as a dict key beside the loop);
    #  * `mixed`: `squares[i] = i*i` over a `range` target (an untyped key
    #    word, so the domain is only a RUNTIME fact) and `crossed({7: ...})`,
    #    a dict that CROSSED a function boundary (no store observed at all).
    #    Both iterate the `d.keys()` view, and the target is the boxed word
    #    every consumer dispatches on (arithmetic, comparison, f-string);
    #  * a TUPLE key, whose object is the tuple (`k[0]`), and the tuple
    #    TARGET `for a, b in {"xy": 1}`, which still unpacks the key's
    #    characters (and refuses an integer key with CPython's TypeError —
    #    an int is not iterable). A LOCAL annotation is not evaluated by
    #    CPython inside a function body, which is how this text stays valid
    #    Python for the oracle.
    # The last clause, `comps()`, covers the SAME decision on the
    # comprehension lowering (`_lower_comprehension`'s dict arm), which had
    # its own dict walk and its own text accessor: a list comprehension, a
    # generator expression, a filtered comprehension and a dict comprehension,
    # over both the int (mixed) and str domains.
    test_gimple_matches_cpython("gimple_dict_iteration_yields_key_objects", """\
def annotated() -> Int:
    d: Dict[Int, Int] = {}
    d[1] = 10
    d[2] = 20
    total = 0
    for k in d:
        total = total + k
        print(k + 1)
    return total

def literal_int_keys() -> Int:
    d = {}
    d[5] = 50
    d[3000000000] = 7
    total = 0
    for k in d:
        total = total + k
        print(k - 1)
    return total

def int_keyed() -> Int:
    squares = {}
    for i in range(-2, 4):
        squares[i] = i * i
    acc = 0
    for k in squares:
        acc = acc + k
        print(k + 1, k > 0, f"<{k}>")
    return acc

def str_keyed() -> Int:
    d = {"apple": 1, "bob": 2, "avocado": 3}
    total = 0
    for k in d:
        print(k, k + "!", len(k), k.startswith("a"))
        total = total + d[k]
    copied = {}
    for k in d:
        copied[k] = d[k]
    print(sorted(copied.keys()), len(copied))
    return total

def crossed(d) -> Int:
    out = []
    for k in d:
        out.append(k * 10)
    print(sorted(out))
    for k in d:
        print(k + 1, k > 5)
    return len(out)

def tuple_keyed() -> Int:
    grid = {(0, 0): "origin", (0, 1): "east"}
    for k in grid:
        print(k, k[0] + k[1])
    return len(grid)

def comps() -> Int:
    squares = {}
    for i in range(-2, 4):
        squares[i] = i * i
    names = {"a": 1, "bb": 2, "cc": 3}
    print(sorted([k + 1 for k in squares]))
    print(sorted(k * 2 for k in squares))
    print(sorted([k for k in squares if k > 0]))
    print(sorted(k.upper() for k in names))
    print(sorted({k: 1 for k in names}.keys()))
    return len([k for k in squares])

def main():
    print(annotated())
    print(literal_int_keys())
    print(int_keyed())
    print(str_keyed())
    print(crossed({7: "a", 9: "b"}))
    print(tuple_keyed())
    print(comps())
    for a, b in {"xy": 1}:
        print("split", a, b)
    try:
        for a, b in {12: 1}:
            print(a)
    except TypeError:
        print("unpack refused")
main()
""")

    # A tuple TARGET over a dict unpacks each key OBJECT, because iterating a
    # dict yields its keys and a tuple key is itself iterable. The starless
    # dict arm used to measure the key TEXT (`T1...` content spelling) against
    # the target arity, so `for a, b in grid` raised ValueError before the
    # loop body ran; the same list arm over `.keys()` indexed a str key's
    # `char *` as a `MojoList *`. The int shapes keep CPython's TypeError, and
    # the arity shape keeps its ValueError — now measured on the tuple itself.
    test_gimple_matches_cpython("gimple_dict_tuple_key_unpacks_as_loop_target", """\
def main():
    grid = {(0, 1): "origin", (2, 3): "east"}
    for a, b in grid:
        print(a, b)
    for a, b in grid.keys():
        print("keys", a, b)
    for a, b in {"xy": 1}.keys():
        print("strkeys", a, b)
    mixed = {}
    mixed["xy"] = 1
    mixed[(3, 4)] = 2
    for a, b in mixed:
        print("mixed", a, b)
    for a, b in mixed.keys():
        print("mixedkeys", a, b)
    try:
        for a, b, c in grid:
            print(a, b, c)
    except ValueError:
        print("arity")
    squares = {}
    for i in range(2):
        squares[i] = i
    try:
        for a, b in squares:
            print(a, b)
    except TypeError:
        print("intkey")
    try:
        for a, b in squares.keys():
            print(a, b)
    except TypeError:
        print("intkeys")
main()
""")

    # The STARRED tuple target over a mixed-domain dict. The starless arm
    # above asks each slot's key OBJECT first; the starred arm used to skip
    # that and split the key's `T1...` content spelling as text, so
    # `for a, *rest in {(0, 1, 2): "x"}` printed the tuple's spelling
    # characters where CPython prints `0 [1, 2]`. A container key binds its
    # front slots from the tuple, its starred slot from the tuple's middle,
    # and its end slots from the tuple's end; a str key keeps the character
    # split (`a ['b', 'c']`); an int key and a too-short tuple keep CPython's
    # TypeError and ValueError. `rest[0]` reads the boxed middle, not a char.
    test_gimple_matches_cpython("gimple_dict_tuple_key_starred_loop_target", """\
def main():
    grid = {(0, 1, 2): "x"}
    for a, *rest in grid:
        print(a, rest)
    mixed = {}
    mixed["xyz"] = 1
    mixed[(3, 4, 5)] = 2
    for a, *rest in mixed:
        print("mixed", a, rest, len(rest), rest[0])
    grid2 = {(0, 1, 2): "x", (7, "q", 9, 10): "y"}
    for a, *mid, z in grid2:
        print("both", a, mid, z)
    for a, *rest in grid2:
        print("rest", a, rest)
    for a, *rest in {"abc": 1}:
        print("str", a, rest)
    short = {(1,): "one"}
    try:
        for a, *rest, z in short:
            print(a, rest, z)
    except ValueError:
        print("short")
    ints = {}
    ints[4] = 1
    try:
        for a, *rest in ints:
            print("ints", a, rest)
    except TypeError:
        print("intkey")
main()
""")

    # `min(d)` / `max(d)` iterate the dict's KEYS, in the key domain — the
    # same view `d.keys()` hands back. They used to be answered from the
    # materialized key list typed `char *` unconditionally
    # (`_materialize_as_list`'s dict arms), so an integer key was compared
    # as a string pointer: `max` answered the FIRST key (the string compare
    # of two non-pointer words is 0, so the extreme never moved), a key in
    # the pointer window (3000000003) was dereferenced by that compare, and
    # the boxed-dict arm stamped a uniform 'p' kinds row over the runtime's
    # per-slot row, giving the plain `mojo_max` the same wrong order. Each
    # shape below is a different producer of that list — a module global
    # (boxed word), an inline literal (typed dict), a function local, a
    # dict built by stores, and a dict that crossed a function boundary
    # (no store observed, so only the runtime row knows) — for both the
    # int domain (negative and pointer-window keys included) and the str
    # domain, with `d.keys()` as the control that always worked.
    test_gimple_matches_cpython("gimple_min_max_over_dict", """\
g = {1: 10, 2: 20}
neg = {-2: 4, -1: 1, 0: 0, 1: 1, 2: 4, 3: 9}
big = {3000000003: 1, 5: 2}
words = {"b": 1, "a": 2}

def crossed(d):
    print(min(d), max(d))
    return 0

def local():
    d = {5: 1, -7: 2, 42: 3}
    s = {"pear": 1, "apple": 2}
    print(min(d), max(d))
    print(min(s), max(s))
    print(min(d.keys()), max(d.keys()))
    return 0

def main():
    print(min(g), max(g))
    print(min(g) + 1, max(g) * 10)
    print(min(neg), max(neg))
    print(min(big), max(big))
    print(min(words), max(words))
    print(min(words) + "!")
    print(min({1: 10, 2: 20}), max({1: 10, 2: 20}))
    print(min({-2: 4, 3: 9}), max({-2: 4, 3: 9}))
    print(min({"b": 1, "a": 2}), max({"b": 1, "a": 2}))
    print(max(g, default=99), min(neg, default=99))
    print(max({}, default="none"))
    local()
    crossed({3: 1, -7: 2, 40: 3})
    crossed({"b": 1, "a": 2})
    squares = {}
    for i in range(-2, 4):
        squares[i] = i * i
    print(min(squares), max(squares))
main()
""")

    # The KEY OBJECT and its DOMAIN are slot state, not a property of one
    # VIEW: `keys()`, `items()`, `sorted(d)`, `for k in d` and the repr must
    # all agree about what a key is. They did for str, integer and tuple keys
    # and did NOT for three shapes, each a different producer in the runtime:
    #
    #  * a BOOL literal key — `{True: 'x'}` is one entry keyed `True`, and the
    #    slot keeps only the integer 1, so `.keys()` printed `[1]` and the
    #    repr `{1: 'x'}`. The key's OBJECT is recorded at the store
    #    (`_DictSlot.keybool`, from `mojo_bool_str_transient`, chosen where the
    #    key EXPRESSION is still visible because a bool is the same int64_t 1
    #    an integer key is). CPython's FIRST-key-object rule is exercised both
    #    ways round (`{True: 'a'}` then `d[1] = 'b'` stays `True`; the reverse
    #    stays `1`) — the slot flag is set at creation only.
    #  * a BYTES key — its domain already kept the characters, but not the
    #    `MojoBytes` OBJECT, so the views yielded the bare text: `[b'x']` read
    #    back as `['x']`. The slot now records the object (shared: bytes are
    #    immutable and this runtime never frees one) and the view's kind byte
    #    is 's'.
    #  * a BOXED integer key — a key read out of a kinded list is a tagged
    #    `'v'` box for the value 0 and a bare word for everything else, and the
    #    box used to spell through the DISPLAY path as a plain heap string, so
    #    `for k in squares.keys(): e[k] = k * 10` put `0` in the str domain and
    #    the other keys in the integer one: `('0', 0)` beside `(1, 10)`.
    #    `mojo_dict_key_word` (the dict-KEY spelling, vs the print spelling)
    #    unboxes it into the integer pool so the store and every later lookup
    #    agree, and `_kw_kind` unboxes a boxed word the same way.
    #
    # CPython is the oracle for every line (no hand-written answer to rot),
    # and each case is exactly the `tools/pydiff.py` program that measured the
    # bug. `for k, v in pairs` is deliberately over `.items()` directly and
    # over a dict that CROSSED no boundary; unpacking a pair out of a SAVED
    # `.items()` value has its own case immediately below
    # (`gimple_saved_dict_items_pair_keeps_the_key_kind`).
    test_gimple_matches_cpython("gimple_dict_key_slot_keeps_the_key_object", """\
def bool_keys() -> Int:
    d = {True: "x"}
    print(list(d.keys()))
    print(d)
    print([k for k in d])
    first_bool = {True: "a"}
    first_bool[1] = "b"
    print(first_bool, list(first_bool.keys()))
    first_int = {1: "a"}
    first_int[True] = "b"
    print(first_int, list(first_int.keys()))
    print({False: "f"}, list({False: "f"}.keys()))
    m = {}
    m[True] = 10
    m[2] = 20
    print(m, sorted(m.items())[0])
    n = {}
    for k in m:
        n[k] = k
    print(n)
    return len(m)

def bytes_keys() -> Int:
    b = {b"x": 1, b"y": 2}
    print(list(b.keys()))
    print(b)
    print(b[b"x"], b.get(b"y"))
    for k, v in b.items():
        print(k, v)
    print(b"x" in b, b"z" in b)
    c = dict(b)
    print(list(c.keys()))
    bl = {}
    bl[b"k"] = b"v"
    print(bl, list(bl.keys()), list(bl.values()))
    return len(b)

def boxed_int_keys() -> Int:
    squares = {}
    for i in range(-2, 4):
        squares[i] = i * i
    e = {}
    for k in squares.keys():
        e[k] = k * 10
    print(sorted(e.items()))
    print(sorted(e.keys()))
    print(e)
    print(0 in e, e[0], e.get(0))
    f = dict(e)
    print(f[0], sorted(f.keys()))
    return len(e)

def main():
    print(bool_keys())
    print(bytes_keys())
    print(boxed_int_keys())
main()
""")

    # A pair unpacked out of a SAVED `.items()` value must keep the key's
    # kind: the pair metadata (`_dict_items_val_elems` with its key sets) is
    # keyed by the C name the `.items()` call returned, and a plain
    # assignment used to carry the value half without the key half, so the
    # saved list read as str-keyed — slot 0 through `mojo_list_get_str`,
    # handing a tuple key's header bytes to `print` as text and a `True`
    # key back as `1`, while the direct `for k, v in d.items():` loop was
    # correct. Measured with `tools/pydiff.py`, one file per shape below;
    # every line is CPython's own output on the same program. The `sorted`
    # arm pins the same boundary at the builtin: a saved items list sorted
    # by pair POINTERS (kind 0) for every key domain.
    test_gimple_matches_cpython("gimple_saved_dict_items_pair_keeps_the_key_kind", """\
def show_pairs(pairs):
    for k, v in pairs:
        print("param", k, v)

def show_keys(ks):
    for k in ks:
        print("keys", k)

def main():
    t = {}
    t[(1, 2)] = "x"
    t[(0, 9)] = "y"
    t_items = t.items()
    for k, v in t_items:
        print(k, v)
    for k, v in t.items():
        print(k, v)
    t2 = t_items
    for k, v in t2:
        print(k, v)
    print([(k, v) for k, v in t_items])
    tk, tv = list(t_items)[0]
    print(tk, tv)
    show_pairs(t.items())
    show_keys(t.keys())
    b = {}
    b[True] = 10
    b[2] = 20
    b_items = b.items()
    for k, v in b_items:
        print(k, v)
    for k, v in b.items():
        print(k, v)
    show_pairs(b.items())
    show_keys(b.keys())
    bo = {True: 10, False: 20}
    bo_items = bo.items()
    for k, v in bo_items:
        print(k, v)
    i = {2: "b", 1: "a"}
    i_items = i.items()
    for k, v in i_items:
        print(k, v)
    for k, v in sorted(i_items):
        print(k, v)
    s = {"b": 2, "a": 1, "c": 3}
    s_items = s.items()
    for k, v in s_items:
        print(k, v)
    for k, v in sorted(s_items):
        print(k, v)
    for k, v in sorted(t_items):
        print(k, v)
main()
""")

    # A `list(...)` / `tuple(...)` rebuild of a `.items()` list is still a list
    # of PAIRS, and sorting it must order by the pair (CPython's container
    # compare), not by the pair POINTERS. The constructor's comprehension
    # route records no pair shape, so the `.sort()` method arm and sorted()'s
    # generic branch both answered kind 0 for `list(d.items())` for every key
    # domain. Measured with `tools/pydiff.py`: `items = list(d.items());
    # items.sort()` printed `b 2 / a 1 / c 3` (input order). The reversed and
    # keyed-by-int/tuple forms pin the same boundary through the other routes.
    test_gimple_matches_cpython("gimple_list_of_dict_items_sort_keeps_the_pair_kind", """\
def str_keys():
    d = {"b": 2, "a": 1, "c": 3}
    items = list(d.items())
    items.sort()
    for k, v in items:
        print(k, v)
    for k, v in sorted(list(d.items())):
        print(k, v)
    for k, v in sorted(list(d.items()), reverse=True):
        print(k, v)
    t = tuple(d.items())
    for k, v in sorted(t):
        print(k, v)
    p = [kv for kv in d.items()]
    for k, v in sorted(p):
        print(k, v)

def int_keys():
    n = {3: "x", 1: "y", 2: "z"}
    ni = list(n.items())
    ni.sort()
    for k, v in ni:
        print(k, v)

def tuple_keys():
    tk = {(2, 1): "p", (1, 9): "q"}
    tl = list(tk.items())
    tl.sort()
    for k, v in tl:
        print(k, v)

def main():
    str_keys()
    int_keys()
    tuple_keys()
main()
""", filename='x.py')

    # The loop-TARGET arm for a bytes key. Once a bytes key keeps its
    # `MojoBytes` in `_DictSlot.keyobj`, the starless target's container test
    # read that bytes header as a MojoList and printed `31096 0` with exit 0 —
    # a SILENT wrong value, which is the one failure class this file exists to
    # catch. The unpack site now reads a bytes key (a dict key, or a list
    # element, which is what `.keys()` and a saved `list(...keys())` hand out)
    # through `mojo_bytes_unpack_list`, so CPython's answer — `b"xy"` unpacks
    # into its byte ints, 120 and 121 — is what this compares against. Each
    # arity is CPython's own error: too many / not enough.
    test_gimple_matches_cpython("gimple_dict_bytes_key_loop_target_unpacks_the_bytes", """\
def unpack() -> Int:
    d = {b"xy": 1}
    for a, b in d:
        print(a, b)
    for p, q in {b"xy": 1}.keys():
        print(p, q)
    saved = list({b"ab": 2}.keys())
    for r, s in saved:
        print(r, s)
    return 0

def too_many() -> Int:
    try:
        for a, b in {b"xyz": 1}:
            print(a, b)
    except ValueError:
        print("too many")
    ks = list({b"xyz": 1}.keys())
    try:
        for a, b in ks:
            print(a, b)
    except ValueError:
        print("too many saved")
    return 0

def not_enough() -> Int:
    try:
        for a, b in {b"x": 1}:
            print(a, b)
    except ValueError:
        print("not enough")
    ks = list({b"x": 1}.keys())
    try:
        for a, b in ks:
            print(a, b)
    except ValueError:
        print("not enough saved")
    return 0

def main():
    print(unpack())
    print(too_many())
    print(not_enough())
main()
""")

    # SIGSEGV on the tree before, printing nothing at all: `i + 1` computed
    # from a large literal, `-1` (a negative word is outside the predicate's
    # window, so it is the ASSIGNMENT that must recognise it), a
    # literal-plus-literal, and a product of a small local by a large literal.

    test_gimple_stdout("gimple_computed_dict_key_above_2gb_is_an_integer", """\
def main():
    i = 2999999999
    d = {}
    d[i + 1] = 7
    print(d[i + 1])
    e = {}
    e[-1] = 9
    print(e[-1])
    f = {}
    f[3000000000 + 1] = 3
    print(f[3000000001])
    g = {}
    j = 5
    g[j * 1000000000] = 1
    print(g[j * 1000000000])
    print(3000000000 in e)
    print(-1 in e)
main()
""", "7\n9\n3\n1\nFalse\nTrue\n")

    # The NONE side of the same provenance. `None` lowers to the literal '0',
    # the same spelling an integer 0 has, so once any `0` literal is in the
    # function `callee = None` looked like an integer assignment and carried
    # the integer mark onto `callee`, which is a `char *` local on the `name`
    # branch. Its later `in` key was then bit-cast into an int word and the
    # release got the pointer as its int64_t `orig` (-Wint-conversion, the
    # self-host `mojoc` build). The `None` store must discard, and the str key
    # must still find its entry.
    test_gimple_stdout("gimple_none_store_does_not_mark_str_local_as_int", """\
def main():
    zero = 0
    known = {"foo": 1}
    name = "foo"
    if zero == 0:
        callee = name
    else:
        callee = None
    print(callee in known)
    print(callee is None)
main()
""", "True\nFalse\n")

    # The STORE side of the same fact: a large key that is ASSIGNED to a name,
    # rather than written at the subscript. `gen._int_word_vals` was carried
    # across a plain assignment and a tuple unpack, and NOT across the two
    # other ways a value reaches a name — `var x = ...` and `x += ...` — or
    # across a module-global store, so every one of these lost the record the
    # literal had seeded and asked the runtime's range-only discriminator
    # instead (every positive int64 in [2^31, 2^47) is a "pointer" to it).
    # Both are now the same chokepoint the plain-assignment path already used
    # (`_track_pointer_actual_type`), which is what keeps them sound: its
    # `discard` branch clears the record on an RHS the codegen cannot vouch
    # for, and the case below pins that direction too (`s` is a string by the
    # time it is used as a key, and must stay a string key).
    #
    # `//` is here because it never reaches the binary tail where `%` is
    # already covered; `**` because it is the usual way a large key is
    # COMPUTED rather than written (`3 ** 20` is 3486784401), and its
    # `(int)` cast makes "this is an integer" true for every input, so it
    # needs no inference at all; and the ternary because two known-integer
    # branches produce an integer, gated on BOTH branch types being
    # integer-shaped so a branch that really lowers to a pointer cannot be
    # recorded as one.
    #
    # SIGSEGV (exit -11) on the tree before, at the third line (`1`, `2` and
    # `3` printed, then the ternary's `d[...]` died).

    # SIGSEGV (exit -11) on the tree before, at the `1` line: `//` never
    # reaches the binary tail, `3 ** 20` is 3486784401 and its `(int)` cast
    # makes "this is an integer" true for every input, and the ternary is gated
    # on BOTH branch types being integer-shaped so a branch that really lowers
    # to a pointer cannot be recorded as one.  The last assignment is the sound
    # direction: `s` is a string by the time it is used as a key, and must stay
    # a string key — `_track_pointer_actual_type`'s `discard` is what does that.

    test_gimple_stdout("gimple_assigned_large_dict_key_survives_every_store_shape", """\
def main():
    k = 2999999999
    k += 1
    d = {}
    d[k] = 1
    print(d[k])
    e = {}
    e[3000000000 // 2] = 2
    print(e[3000000000 // 2])
    f = {}
    f[3 ** 20] = 3
    print(f[3 ** 20])
    g = {}
    g[3000000000 if True else 1] = 4
    print(g[3000000000 if True else 1])
    var h: Int = 3000000000
    h2 = {}
    h2[h] = 5
    print(h2[h])
    s = 3000000000
    s = "sk"
    d2 = {}
    d2[s] = 6
    print(d2["sk"])
main()
""", "1\n2\n3\n4\n5\n6\n")

    # …and the MODULE-GLOBAL half, which is a separate hop rather than the
    # same one: storing into the globals struct is its own shared helper
    # (`_note_global_store_types`), and READING a global mints a fresh temp
    # whose record has to be carried across as well — without that second
    # copy the record stops at the temp and the dict site, which is keyed on
    # the value it was handed, sees nothing. Both spellings of the
    # declaration are here because they take different stores: a bare
    # assignment and a `var`.
    #
    # SIGSEGV (exit -11) on the tree before, printing nothing at all: the
    # very first statement's `d[K] = 1` was a `strcmp` of address 3000000000.

    # SIGSEGV (exit -11) on the tree before, printing nothing at all: the very
    # first statement's `d[K] = 1` was a `strcmp` of address 3000000000.  Both
    # spellings of the declaration are here because they take different stores.

    test_gimple_stdout("gimple_module_scope_large_dict_key_survives_the_global_store", """\
K = 3000000000
d = {}
d[K] = 1
print(d[K])
var V = 3000000001
e = {}
e[V] = 2
print(e[V])
""", "1\n2\n")

    # The CONSTRUCTOR half of the same cross-call struct contract
    # (the ctor-direction cross-call struct contract in `module_gen.py`'s
    # constructor observation pass). The receiver
    # here is `self.w`, whose C type comes from `__init__`'s own unannotated
    # `w`, so the only evidence anywhere is the `L(T(15))` CALL SITE — the
    # free-function pass that fixes the case above cannot see it. Before the
    # fix `w` stayed `int64_t`, the field inherited it, and `self.w.numel()`
    # hit the generic no-op stub and returned the `T *`'s own bits: a
    # pointer-sized garbage decimal, exit 0, no diagnostic.
    test_gimple_stdout("gimple_ctor_param_used_only_as_field_then_receiver", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def main():
    print(L(T(15)).numel())

main()
""", "15\n")

    # The same contract one hop FURTHER OUT: a dataclass travelling through
    # two thin free-function wrappers, `b(w) -> a(w) -> L(w)`, where `w` is in
    # `b`'s body only as `a(w)`'s argument and NOTHING calls `a` directly, so
    # `a`'s own parameter has no call-site evidence at all. It gets the
    # struct from `b`'s body, and `b` gets it from `b(T(9))` — so admission and
    # propagation have to run to a fixpoint, one hop per round, or the chain
    # stops at whichever function was reached first.
    #
    # Before the forwarding arm this printed the `T *`'s own bits (measured
    # 4377466752 where CPython says 9): `self.w.numel()` degraded to the
    # generic no-op stub at every level, exit 0, no diagnostic.
    test_gimple_stdout("gimple_struct_ptr_param_forwarded_through_two_free_functions", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def a(w):
    return L(w)

def b(w):
    return a(w).numel()

def main():
    print(b(T(9)))

main()
""", "9\n")

    # Three hops, so the bound is asserted rather than assumed: the fixpoint is
    # capped at four rounds, and this is the case that would notice if the cap
    # were lowered or the propagation removed.
    test_gimple_stdout("gimple_struct_ptr_param_forwarded_through_three_free_functions", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def a(w):
    return L(w)

def b(w):
    return a(w)

def c(w):
    return b(w).numel()

def main():
    print(c(T(11)))

main()
""", "11\n")


    # The same fix reached through a FREE FUNCTION's parameter instead of
    # through a field, and with a second (`char *`) constructor argument
    # beside it, so the struct answer has to be admitted per SLOT and not
    # simply as "this constructor saw a struct somewhere".
    test_gimple_stdout("gimple_ctor_param_struct_and_scalar_slots_are_independent", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w, tag):
        self.w = w
        self.tag = tag
    def numel(self):
        return self.w.numel()
    def label(self):
        return self.tag

def mk(t):
    return L(t, 'hi')

def main():
    x = mk(T(8))
    print(x.numel(), x.label())

main()
""", "8 hi\n")

    # The element-type contract's THIRD argument shape: a CALL RESULT. The
    # two beside it were already right — a container LITERAL (`total([T(1),
    # T(2)])`) is provable at the call site, and a caller's scanned local
    # (`total(mylist)`) carries its own element type — but a parameter whose
    # every call site is handed a function's return value had no evidence at
    # all, fell to `int64_t`, and the callee's `for t in xs:` read the
    # elements with `mojo_list_get_int`, so `t.numel()` degraded to the no-op
    # stub and the answer was a `T *`'s own bits. Exit 0, no diagnostic: a
    # heap address where CPython prints `21`.
    #
    # The evidence is the callee's RETURN (its `return [T(n), T(n + 1)]`
    # literal), not its parameter list, which is why this is a distinct arm
    # rather than a reuse of the callee-parameter rule. All three element
    # kinds are in one program because the fix is exactly "the call-result
    # shape types like the other two", and CPython is run on the same text.
    test_gimple_stdout("gimple_param_receiving_a_call_result_has_an_element_type", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

def total(xs):
    s = 0
    for t in xs:
        s = s + t.numel()
    return s

def build(n):
    return [T(n), T(n + 1)]

def total_f(xs):
    s = 0.0
    for x in xs:
        s = s + x
    return s

def floats():
    return [1.5, 2.5]

def join(xs):
    s = ""
    for x in xs:
        s = s + x
    return s

def strs():
    return ["aa", "bb"]

def main():
    print(total(build(10)))
    print(total_f(floats()))
    print(join(strs()))
main()
""", "21\n4.0\naabb\n")

    # The `self.<field>` constructor argument, resolved from the owning
    # method's struct — and the one-hop chain that needs it: `Box(self.t)`
    # inside `Holder.go` is only observable once `Holder.t` has a `T *`
    # field type, which is itself written by the same observation pass from
    # `Holder(T(4))` at the call site. So collection and application have to
    # run to a fixpoint; one pass sees `Holder.t` as the int64_t default and
    # the chain stops there.
    test_gimple_stdout("gimple_ctor_param_self_field_argument_resolves_a_chain", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class Box:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

class Holder:
    def __init__(self, t):
        self.t = t
    def go(self):
        return Box(self.t).numel()

def main():
    print(Holder(T(4)).go())

main()
""", "4\n")

    # A genuinely POLYMORPHIC constructor argument — `T` and `U` both passed
    # into the same slot — must stay unresolved, which is the documented rule
    # ("not unanimous over the call sites → leave it at the int64_t default").
    # What is asserted is that the widening above does not resolve such a slot
    # by picking a winner: both classes answer `0` for a method that does not
    # read the field, so a resolved `T *` would still print `0 0` here and the
    # test would pass either way — which is exactly why the receiver-reading
    # variant lives in
    # the receiver-reading regression that distinguishes resolved (`2/2`)
    # from unresolved (garbage pointer bits) — see `gimple_ctor_param_`
    # `polymorphic_slot_reads_receiver` for the pinned case.
    test_gimple_stdout("gimple_ctor_param_polymorphic_slot_stays_unresolved", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class U:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w):
        self.w = w
    def tag(self):
        return 0

def main():
    print(L(T(2)).tag(), L(U(2)).tag())

main()
""", "0 0\n")

    # Receiver-reading variant from bugs/CODEGEN_unresolved_method_receiver_
    # returns_its_own_pointer.md: distinguishes resolved (2/2) from unresolved
    # (garbage pointer bits) when the receiver field is read.
    test_gimple_stdout("gimple_ctor_param_polymorphic_slot_reads_receiver", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class U:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def main():
    print(L(T(2)).numel())
    print(L(U(2)).numel())

main()
""", "2\n2\n")

    # A slot that received ONE struct type everywhere still resolves statically:
    # the receiver is a typed `T *` call, not a `_mojo_poly_*` dispatch. Pins
    # that the polymorphic record does not widen to unanimous slots.
    test_gimple_no_poly_dispatch("gimple_ctor_param_unanimous_slot_has_no_poly_dispatch", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def main():
    print(L(T(2)).numel(), L(T(5)).numel())

main()
""", "2 5\n")

    # Three candidates for one zero-argument method, each answering differently:
    # every candidate's own method must be reached through the tag switch, not
    # only the first two. CPython's answer is the reference.
    test_gimple_stdout("gimple_ctor_param_three_candidate_poly_dispatch", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class U:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n * 10

class V:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n + 100

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def main():
    print(L(T(2)).numel(), L(U(2)).numel(), L(V(2)).numel())

main()
""", "2 20 102\n")

    # Candidates that disagree on the method's RETURN TYPE cannot share one
    # dispatch: the plan must refuse, naming the polymorphic receiver, rather than
    # fall back to the scalar no-op stub that answers the receiver's own bits.
    test_gimple_build_refusal("gimple_poly_dispatch_refuses_return_type_disagreement", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class U:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return 2.5

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def main():
    print(L(T(2)).numel())
    print(L(U(1)).numel())

main()
""", "polymorphic receiver")

    # Same refusal for a disagreement on ARITY: one candidate takes an extra
    # argument, so no single dispatch call shape exists for both.
    test_gimple_build_refusal("gimple_poly_dispatch_refuses_arity_disagreement", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

class U:
    def __init__(self, n):
        self.n = n
    def numel(self, k):
        return self.n * k

class L:
    def __init__(self, w):
        self.w = w
    def numel(self):
        return self.w.numel()

def main():
    print(L(T(2)).numel())
    print(L(U(1)).numel())

main()
""", "polymorphic receiver")


    # A container SHARED ACROSS FUNCTIONS — a module global, populated by a
    # constructor and read by a different function. The mechanism is recorded
    # in `_gmi_phase17_collect_appends`' own docstring
    # (mojo/middle/module_shared.py); its bug doc is deleted. The list
    # is correct at runtime the whole way through; what is lost is the
    # compile-time knowledge of what is IN it, so `REGISTRY[0].numel()`'s
    # receiver is an `int64_t`, finds no matching user method, and hits the
    # generic no-op stub — the `T *`'s own bits as a decimal, exit 0.
    # `print(len(REGISTRY), ...)` printed `4` and the garbage in the same
    # breath, which is what makes the shape easy to miss.
    #
    # Two halves had to change for this, and each is a half on its own:
    # `_gmi_phase17_collect_appends` walked FunctionDef/If/While/For/Try/
    # With but NOT `StructDef`, so an append inside a constructor — the
    # dominant registry shape — was invisible to the whole pass.
    test_gimple_stdout("gimple_global_registry_element_type_survives_a_function_boundary", """\
REGISTRY = []

class T:
    def __init__(self, n):
        self.n = n
        REGISTRY.append(self)
    def numel(self):
        return self.n * 2

def build(k):
    T(k)

def main():
    for i in range(4):
        build(i + 1)
    print(len(REGISTRY), REGISTRY[0].numel())

main()
""", "4 2\n")

    # A def-time MUTABLE-DEFAULT CELL alongside an ORDINARY module global.
    # The two register through different paths and in either order: the cell
    # (`_gmi_register_mutable_default_cells`, while the `def` statement is
    # walked) creates `_module_globals[mod]` — its own `_mojo_dflt_<fn>_
    # <param>` entry — and nothing else, while the later
    # `_gmp_fill_missing_global_decls` pass creates `_module_global_inits
    # [mod]` only inside a guard on that same list. With both ingredients the
    # guard was already false, the second write hit the missing dict and the
    # build died `KeyError: 'root'` at gen_module time — before any of this
    # module's own codegen, so no amount of correctness elsewhere could show
    # through. A second disagreement in the same neighbourhood (the entry
    # module spelled by its FILE STEM when `_module_globals` keys it "root")
    # then emitted its `_root_toplev` typedef from a pre-fill snapshot, so the
    # fill pass's later fields were added under an already-defined guard.
    test_mutable_default_cell_beside_a_module_global()

    # The same conclusion read back through a comprehension and through a
    # method that is not `numel`, so the fix is a real element type on the
    # global rather than one call site happening to work.
    test_gimple_stdout("gimple_global_registry_element_type_reaches_every_reader", """\
REG = []

class T:
    def __init__(self, n):
        self.n = n
        REG.append(self)
    def numel(self):
        return self.n * 2
    def tag(self):
        return 't'

def report():
    return [r.numel() for r in REG]

def main():
    for i in range(3):
        T(i + 1)
    print(len(REG), report(), REG[2].tag())

main()
""", "3 [2, 4, 6] t\n")

    # The CLASS-ATTRIBUTE spelling, which is a different receiver shape at
    # the append site: `T.registry.append(self)` reads as
    # `MemberExpr(obj=IdentExpr('T'), member='registry')`, so the collector's
    # bare-`IdentExpr` test rejected it and the conclusion was never reached
    # at all. Its key has to be the `_classattr_T__registry` global the
    # class-attribute registration synthesizes, which is what makes the
    # recorded answer reachable by the reader.
    test_gimple_stdout("gimple_class_attribute_registry_element_type", """\
class T:
    registry = []
    def __init__(self, n):
        self.n = n
        T.registry.append(self)
    def numel(self):
        return self.n

class U:
    registry = []
    def __init__(self, n):
        self.n = n
        U.registry.append(self)
    def numel(self):
        return self.n * 7

def main():
    T(3)
    U(4)
    print(len(T.registry), T.registry[0].numel())
    print(len(U.registry), U.registry[0].numel())

main()
""", "1 3\n1 28\n")

    # A local list has always worked (populate and read in the same
    # function), and it must keep working: it is the control that shows the
    # fix is about where the element type is RECORDED, not about the read.
    test_gimple_stdout("gimple_local_registry_element_type_unchanged", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n * 2

def main():
    reg = []
    for i in range(4):
        reg.append(T(i + 1))
    print(len(reg), reg[0].numel())

main()
""", "4 2\n")

    # The `var` spelling of a class-body field. To Python this is the SAME
    # declaration as the bare `NAME = ...` above — `var` only suppresses a
    # type inference the class body never did — but only the bare spelling
    # reached the class-attribute registration and global-declaration
    # passes. A `var` field got a struct field with NO initializer anywhere,
    # so it stayed NULL and the first read was a live segfault; a scalar
    # `var` field was typed as a `struct <Cls> *` (the "unknown field"
    # fallback) and read back 0.
    test_gimple_stdout("gimple_struct_var_declared_class_field", """\
struct CentralDir:
    var FIELD_STRUCT = struct.Struct('<HH')

    fn read(self, data: bytes):
        var t = self.FIELD_STRUCT.unpack(data)
        print(t[0], t[1], self.FIELD_STRUCT.size)

class Config:
    var NAME = 'hello'
    var N = 5
    var ITEMS = []
    var TABLE = {}

    fn show(self):
        print(self.NAME, self.N, len(self.ITEMS), len(self.TABLE))

fn main():
    var c = CentralDir()
    c.read(b'\\x01\\x00\\x02\\x00')
    Config().show()
""", "1 2 4\nhello 5 0 0\n")

    # struct.pack with a trailing splat arg + the packed bytes fed into a
    # `+` concat whose other operand isn't statically MojoBytes* — the
    # exact shape of zipfile `_write_end_record`'s `struct.pack('<HH' +
    # 'Q'*len(extra), 1, 8*len(extra), *extra) + extra_data` (used to
    # ICE GCC's GIMPLE FE via an `int64 + pointer` POINTER_PLUS).
    test_gimple_stdout("gimple_struct_pack_splat_and_concat", """\
fn main():
    var extra = [10, 20]
    var packed = struct.pack('<HH' + 'Q' * len(extra), 1, 16, *extra)
    var tail = b'ZZ'
    var whole = packed + tail
    print(len(whole))
    var t = struct.unpack('<HHQQ', packed)
    print(t[0], t[1], t[2], t[3])
""", "22\n1 16 10 20\n")

    # Stage 3 — struct.pack_into into a bytearray.
    test_gimple_stdout("gimple_struct_pack_into", """\
fn main():
    var buf = bytearray(8)
    struct.pack_into('<HH', buf, 2, 5, 6)
    print(buf[0], buf[2], buf[4])
""", "0 5 6\n")

    # Generator expression bound to a local, then consumed exactly once by
    # a forward iteration. It is a REAL lazy generator now
    # (fire_compiler.desugar_genexps rewrites it into a call to a
    # synthesized module-level generator function), so this also pins the
    # value-typing of what flows through it.
    # COMPILE_FAIL_zipfile___init__ blocker 3.
    test_gimple_stdout("gimple_genexp_local_sum_once", """\
fn main():
    g = (x * 2 for x in [1, 2, 3])
    print(sum(x for x in g))
""", "12\n")

    test_gimple_stdout("gimple_genexp_local_for_once", """\
fn main():
    g = (x + 1 for x in [10, 20, 30])
    for v in g:
        print(v)
""", "11\n21\n31\n")

    # The exact ZipFile._sanitize_windows_name shape: a genexp bound to a
    # PARAMETER (char*-typed slot), iterated by a second genexp, plus a
    # bare `if x` string-truthiness filter (empty string must be dropped).
    test_gimple_stdout("gimple_genexp_param_reassigned_sanitize_shape", """\
fn clean(arcname: String, pathsep: String) -> String:
    arcname = (x.rstrip(" .") for x in arcname.split(pathsep))
    arcname = pathsep.join(x for x in arcname if x)
    return arcname

fn main():
    print(clean("a. /b .// c", "/"))
""", "a/b/ c\n")

    # A genexp local consumed TWICE. It used to be an eagerly materialized
    # list, so the second read saw the same values again (and the consumer
    # paths destroyed the generator handle after the first pass — a
    # use-after-free once genexps became real lazy generators). Generator
    # expressions are now REAL generators (fire_compiler.desugar_genexps),
    # so this asserts CPython's actual semantics: the first pass drains it,
    # the second sees an exhausted generator and sums nothing.
    test_gimple_stdout("gimple_genexp_local_consumed_twice", """\
def main():
    g = (x * 2 for x in [1, 2, 3])
    print(sum(x for x in g))
    print(sum(x for x in g))
""", "12\n0\n")

    # os.path.splitdrive / splitroot — POSIX (see
    # COMPILE_FAIL_zipfile___init__). splitdrive is always
    # ('', p); splitroot follows posixpath (1/>=3 leading slashes -> '/',
    # exactly 2 -> '//').
    test_gimple_stdout("gimple_os_path_splitdrive_splitroot", """\
import os

fn main():
    print(os.path.splitdrive("/usr/bin")[0] + "|" + os.path.splitdrive("/usr/bin")[1])
    print(os.path.splitdrive("rel/x")[1])
    var r = os.path.splitroot("/a/b")
    print(r[0] + "|" + r[1] + "|" + r[2])
    var r2 = os.path.splitroot("//a/b")
    print(r2[1] + "|" + r2[2])
    var r3 = os.path.splitroot("///a/b")
    print(r3[1] + "|" + r3[2])
    var r4 = os.path.splitroot("rel/x")
    print(r4[0] + "|" + r4[1] + "|" + r4[2])
""", "|/usr/bin\nrel/x\n|/|a/b\n//|a/b\n/|//a/b\n||rel/x\n")

    # reversed() over a list / str, and the reversed(sorted(...)) chain
    # that was silently dropped in zipfile/__init__.py:1612.
    test_gimple_stdout("gimple_reversed_list_str_sorted", """\
fn main():
    var xs = [3, 1, 2, 5, 4]
    var acc: Int = 0
    for v in reversed(xs):
        acc = acc * 10 + v
    print(acc)
    var s2: Int = 0
    for v in reversed(sorted(xs)):
        s2 = s2 * 10 + v
    print(s2)
    var out: String = ""
    for c in reversed("hello"):
        out = out + c
    print(out)
""", "45213\n54321\nolleh\n")

    # PARTIAL_WORK_HANDOFF §4.1 (fixed): a function returning a local it just
    # bound was typed int64_t regardless of the local's real value, so the
    # caller printed the pointer's decimal address instead of the string.
    test_gimple_stdout("gimple_return_local_bound_to_string_literal", """\
def f():
    s = 'abc'
    return s

print(f())
""", "abc\n")

    # The same class of gap one step further on: a function whose only
    # `return` is a METHOD CALL on a local it just constructed. The call
    # site was already exactly right — the right method, the right mangled
    # symbol, `char *` into a `char *` temp — but the enclosing function's
    # declared return type was `int64_t`, because return-type inference
    # types each `return` expression with `_quick_type`, whose
    # struct-receiver arm looks the receiver's C type up in `var_types`, and
    # at return-inference time that table does not yet hold this function's
    # own locals. One wrong declaration turned the value into a pointer
    # decimal by the time `print` saw it. `h` (a `repr(...)` call, which
    # returns an explicit typed pair) and `k` (a field read) were already
    # right, so the difference is the expression kind, not the method.
    # `m` and `n` are the alias and non-dunder-method forms of the same
    # case.
    test_gimple_stdout("gimple_return_type_from_a_method_call_on_a_local", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"
    def twice(self):
        return self.x + self.x

def g():
    p = P("a")
    return p.__repr__()

def h():
    p = P("a")
    return repr(p)

def k():
    p = P("a")
    return p.x

def m():
    p = P("a")
    q = p
    return q.__repr__()

def n():
    p = P("a")
    return p.twice()

def mk():
    return P("a")

def mk2(x):
    return P(x)

def f1():
    p = mk()
    return p.__repr__()

def f2():
    p = mk2("b")
    return p.__repr__()

print(g())
print(h())
print(k())
print(m())
print(n())
print(f1())
print(f2())
""", "R<a>\nR<a>\na\nR<a>\naa\nR<a>\nR<b>\n")

    # A user-defined `__str__`, consulted by `str()` and by `"%s" %` — a
    # SECOND, entirely separate route from the `repr()` one. Both lower to
    # `_stringify_value`, which had no dunder awareness at all: a struct
    # pointer fell to the generic `mojo_str`, i.e. the generated field dump
    # with an empty field list, which is where the bare type name `P` came
    # from. `__str__` is preferred and `__repr__` is the fallback, which is
    # CPython's own order for `str` — so `Q`, which defines only
    # `__repr__`, stringifies as its repr rather than as its type name.
    # A struct with NEITHER is deliberately not asserted here: it keeps the
    # pre-existing lowering, which prints the bare type name where CPython
    # prints `<R object at 0x...>`. That is a real, separate gap — a
    # struct-allocated local carries no runtime type tag for the field-dump
    # dispatch to find, the same missing tag as the container rows left open
    # in bugs/CODEGEN_user_defined_dunder_repr_not_consulted_by_str_and_
    # container_spellings.md — and freezing the wrong answer here would make
    # it invisible. The `%r` / `repr()` spellings are the controls:
    # unchanged by this, because CPython's fallback there is `__str__` and
    # taking it would change the repr of every struct in the tree that
    # defines `__str__` alone.
    test_gimple_stdout("gimple_user_defined_dunder_consulted_by_str_and_percent_s", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"
    def __str__(self):
        return "S<" + self.x + ">"

class Q:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "Q<" + self.x + ">"

p = P("a")
q = Q("b")
print(str(p))
print("%s" % p)
print(f"{p}")
print(str(q))
print("%s" % q)
print(repr(p))
print("%r" % p)
print(repr(q))
print(1)
print("x")
print([1, 2])
print({"a": 1})
""", "S<a>\nS<a>\nS<a>\nQ<b>\nQ<b>\nR<a>\nR<a>\nQ<b>\n1\nx\n[1, 2]\n{'a': 1}\n")

    # A `*`-width and a `.*`-precision in a %-format spec, each of which
    # consumes an operand of its own BEFORE the value. The compiler's spec
    # parser treated `*` as the conversion character, so the template's
    # operand count never matched its spec count and the WHOLE template
    # degraded to its literal text — `'0x%0*X' % (precision, t)` printed
    # `0x%0*X` (commit e186f9737's reported
    # `    (): (0x%0*X, 0x%0*X),` entry lines).
    #
    # Every conversion is exercised, not just the hex one, because the
    # operand ordering has to be right for each: C reads the dynamic width
    # out of the varargs in the same position Python consumes it, so
    # `'%.*f' % (3, x)` passing `x` where the precision belongs is the
    # failure this shape invites, and it would print something plausible.
    # `%%` rides along because an escaped percent inside a template that
    # also has a dynamic spec used to defeat the whole thing.
    #
    # Compared against CPython rather than a hand-written expectation: the
    # widths, the zero padding and the rounding are exactly what this is
    # checking, and a hand-written string is one more thing to keep in sync.
    test_gimple_matches_cpython("gimple_percent_format_star_width_and_precision", """\
def hexdigits(precision, item):
    return '0x%0*X' % (precision, item)

def main():
    for p in [2, 4, 6]:
        print(hexdigits(p, 255))
    print('%*d|' % (6, 42))
    print('%-*d|' % (5, 3))
    print('%.*f' % (3, 3.14159))
    print('%*.*f|' % (8, 2, 3.14159))
    print('%*x %*o' % (5, 255, 6, 8))
    print('%*s|' % (5, 'x'))
    print('%*r|' % (5, 'y'))
    print('%*c|' % (4, 65))
    print('a%%b %*s' % (5, 'x'))
    print('%s=%r %d %05.2f' % ('k', 'v', 7, 1.5))
main()
""")

    # The `bytes` spelling shares the SAME parser now, so a template whose
    # lit/spec split the parser gets wrong is caught here too — the two copies
    # had drifted into agreeing only by accident. It deliberately stops short
    # of the `*`-width shapes: `MojoBytes` is `{data, len}`, not a C string, so
    # a width cannot be applied through `sprintf` there without truncating at
    # an embedded NUL, and that half is still open (see
    # `_lower_bytes_percent_format`'s own comment).
    test_gimple_matches_cpython("gimple_bytes_percent_format_shares_the_parser", """\
def main():
    print(b'0x%02X' % 255)
    print(b'%d-%s' % (3, b'bb'))
    print(b'%% plain')
    print(b'%5d|%-5d|' % (42, 3))
    print(b'%s' % b'a\\x00b')
main()
""")

    # A container of structs prints its ELEMENTS through the element's own
    # `__repr__` — the container rows of
    # bugs/CODEGEN_user_defined_dunder_repr_not_consulted_by_str_and_
    # container_spellings.md, which printed a raw pointer decimal where CPython
    # prints the object (and the decimal moves run to run, so no value
    # comparison could pass).
    #
    # The mechanism: the codegen records, ON THE VALUE, how to render one
    # element (`mojo_list_set_elem_repr(t, _mojo_elem_repr_P)`), because the
    # element's static type is known where the list is built and is
    # unrecoverable later — `_mojo_dispatch_repr` needs a runtime type TAG,
    # which a struct-allocated value does not carry. The shim prefers the
    # user's `__repr__` and falls back to the generated field dump, so a struct
    # with no dunder reprs as `P(x='a')`, which is what it already printed on
    # its own.
    #
    # Every spelling here is one where the element's type IS visible at the
    # literal: a parameter, a local, a slice, a copy, a concatenation. The two
    # shapes where it is not are filed, because each needs a type recorded
    # somewhere it currently is not: an unannotated MODULE-LEVEL binding read
    # at module level (boxed into an int64_t with no type anywhere), and a
    # struct-typed FIELD inside another struct's field dump (the field's
    # semantic type is not in `struct_field_types`, so the dump formats the
    # slot as an integer). See the Status section of the bug doc.
    test_gimple_stdout("gimple_container_element_repr_uses_the_struct_dunder", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

def containers(p: P):
    print(repr([p]))
    print(repr((p,)))
    print(repr([p, p]))
    print(repr([[p]]))
    print(repr([p][0:2]))
    print(repr(list([p])))
    print(repr([p] + [p]))

def main():
    containers(P("a"))
main()
""", "[R<a>]\n(R<a>,)\n[R<a>, R<a>]\n[[R<a>]]\n[R<a>]\n[R<a>]\n"
       "[R<a>, R<a>]\n")

    # A struct-typed FIELD inside another struct's generated field dump is
    # rendered through that struct's own repr shim (`_mojo_repr_Q`), so
    # `Holder(p=Q(x='b'))` reads as itself. It used to be formatted as an
    # integer — `mojo_repr_int((int64_t)obj->p)`, i.e. the struct's ADDRESS,
    # which ASLR moves every run, so nothing could compare it and no exit code
    # could report it. The doc's fixture as written (a field holding a `P`
    # from one place and a `Q` from another) is a DIFFERENT limitation and
    # still is: one C type per slot, so `struct_field_types['Holder']['p']`
    # is int64_t for two disagreeing call sites and the dump has nothing
    # better to say. One field type per Holder is the shape this pins, with
    # and without a `__repr__` on the field's own class (the dunder case
    # takes the shim, the no-dunder case the field dump — both must not be a
    # decimal).
    #
    # `DunderHolder(p=R(x='c'))` and not `DunderHolder(p=R<c>)`: a field dump
    # is this runtime's own rendering (CPython has no field dump at all — it
    # prints `<__main__.R object at 0x...>`), so the dunder is not consulted
    # for it, while the CONTAINER case above does consult it. The point of
    # this row is the same in both: not a decimal address.
    test_gimple_stdout("gimple_struct_field_dump_is_not_an_address", """\
class Q:
    def __init__(self, x):
        self.x = x

class R:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

class PlainHolder:
    def __init__(self, p):
        self.p = p

class DunderHolder:
    def __init__(self, p):
        self.p = p

def main():
    var h = PlainHolder(Q("b"))
    var g = DunderHolder(R("c"))
    # A class with NEITHER dunder and NO `@dataclass` now prints CPython's own
    # `<module.Name object at 0x...>` (owner decision 2026-12-03), so the
    # address makes an exact-output assertion impossible: this row pins the
    # documented property instead — the object is not a decimal address, and
    # the user `__repr__` of a FIELD is still consulted.
    print(repr(h).startswith("<"))
    print(repr([h]).startswith("[<"))
    print(str(h).startswith("<"))
    print("R<c>" in str([R("c")]))
    print(repr([g]).startswith("[<"))
main()
""", "True\nTrue\nTrue\nTrue\nTrue\n")

    # A @dataclass FIELD dump spells a struct-typed field with that field's
    # OWN repr: CPython's dataclass repr is `!r` on every field, so a field
    # whose class has a user `__repr__` prints the dunder's answer, not the
    # field's own dump. This is the analyzer's `EscapingCall(call=Token)`
    # shape -- p3p2 regression (a), whose build driver compares the whole
    # source against CPython end-to-end
    # (test_casesgen_analyzer_p3p2_regressions_build.py). Pre-10009eb4f the
    # field dump reached `_mojo_repr_Token`, which IS the dunder; 10009eb4f
    # routed it through a reflective-only `_mojo_field_repr_*` instead, on
    # the strength of a PLAIN class's field dump -- a rendering the
    # 2026-12-03 owner decision (52d1c172d) then removed from plain classes
    # entirely (they print CPython's `<module.Name object at 0x...>`),
    # leaving the dunder bypass wrong for the only callers it had left:
    # dataclass field dumps. This row is the runner-level pin, in the shape
    # this pipeline carries: the field's type comes from a no-arg
    # constructor call in `__init__` (the pattern
    # `gimple_printed_struct_repr_does_not_grow` uses), and the instance is
    # rendered through a container, whose element walker dispatches to the
    # struct's own dumper.
    test_gimple_matches_cpython("gimple_dataclass_field_dump_consults_the_field_dunder", """\
from dataclasses import dataclass

@dataclass
class Token:
    kind: str
    text: str

    def __init__(self):
        self.kind = "IDENTIFIER"
        self.text = "x"

    def __repr__(self):
        return self.kind + "(" + repr(self.text) + ")"

@dataclass
class EscapingCall:
    call: Token

    def __init__(self):
        self.call = Token()

def main():
    e = EscapingCall()
    print([e])
main()
""")

    # The DICT half of the same question, which the list fix above left open:
    # `print({'k': p})` printed the generated field dump `P(x='a')` where
    # CPython prints the object's own `__repr__`. The dict's slots already
    # carried a `kind`; what they did not carry was a way to render a struct
    # VALUE, for the same reason the list needed `mojo_list_set_elem_repr` — a
    # struct-allocated value has no runtime type tag for `_mojo_dispatch_repr`
    # to find. So the dict records the same shim, per slot (`kind == 5`) and on
    # the dict itself (`mojo_dict_set_val_repr`), and `mojo_dict_values` /
    # `mojo_dict_items` carry it into the list they build, which is what makes
    # `list(d.values())` and `d.items()` agree with `print(d)`.
    #
    # Against CPython, so neither of this path's remaining gaps can be quietly
    # asserted here: what is pinned is the VALUE's repr in each place it
    # appears, plus the shape a per-dict function has to get right — an int
    # stored beside the struct (the tag is per slot, so both are right, and in
    # EITHER store order). `print(d.values())` and `print(d.items())` are not in
    # this program because both print the list without its `dict_values(...)` /
    # `dict_items(...)` view wrapper; `list(d.values())` is the same value and
    # does match.
    test_gimple_matches_cpython("gimple_dict_value_repr_uses_the_struct_dunder", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

def shapes():
    p = P("a")
    d = {}
    d['k'] = p
    print(d)
    print(repr(d))
    print(list(d.values()))
    print(dict(d))
    e = d | {'z': 1}
    print(e)
    h = {}
    h['p'] = p
    h['n'] = 5
    print(h)
    m = {}
    m['n'] = 5
    m['p'] = p
    print(m)

shapes()
""")

    # The two shapes the CPython comparison above cannot carry, pinned as they
    # are rather than as they should be, so that a change to either is a
    # decision somebody makes:
    #
    #   `print(d.items())` prints `[('k', R<a>)]` where CPython wraps it in
    #   `dict_items(...)` — the pairs are right, the VIEW type is missing. That
    #   is the items() wrapper, not this fix.
    #   `{'p': p, 'q': q}` prints `'p': R<a>` and `'q': Q(y='b')` — the dict
    #   records ONE repr function and the tag is per slot, so the second
    #   struct type is `kind == 6` and goes to the generic dispatch, which
    #   gives the field dump. Handing it the recorded function instead would
    #   print 'q' as `R<...>` by reading a `Q *` through `P`'s repr, which is
    #   a wild read rather than a wrong string.
    test_gimple_stdout("gimple_dict_value_repr_remaining_two_shapes", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

class Q:
    def __init__(self, y):
        self.y = y
    def __repr__(self):
        return "Q<" + self.y + ">"

def shapes():
    p = P("a")
    q = Q("b")
    d = {}
    d['k'] = p
    print(d.items())
    g = {}
    g['p'] = p
    g['q'] = q
    print(g)

shapes()
""", "[('k', R<a>)]\n{'p': R<a>, 'q': Q<b>}\n")

    # The three DERIVED containers, which is where a struct value stopped
    # being its own `__repr__` even though the dict's own repr was already
    # right. The dict's repr consults `d->val_repr`, which
    # `emit_dict_int_value_store` records from the value's static type — so
    # `print(d)` always worked. Everything the dict goes on to BUILD consults
    # a WALKER chosen at compile time from `gen._elem_types`, and that table
    # said `int64_t`:
    #
    #   * `dict_literal_val_ctype` could not name a struct at all (its three
    #     answers were double / char * / int64_t), so the dict LITERAL
    #     `{"k": p}` recorded `int64_t` where the SUBSCRIPT store `d['k'] = p`
    #     recorded `P *`. Two spellings of one dictionary, two answers;
    #   *   `mojo_dict_values` does hand the recorded function to the list it
    #     builds, so the generic walker was already the right one — the int
    #     walker was chosen over it and rendered each slot with
    #     `mojo_repr_int`, i.e. the struct's own address as a decimal;
    #   * `dict(d)` / `d.copy()` produced a dict with no entry in either table
    #     at all, for the same reason and one derivation further out.
    #
    # Asserted through `list(...)`, which is the wrapper-free spelling on both
    # sides: CPython's `d.values()` prints as `dict_values([R<a>])` and this
    # codegen has no view wrapper, which is the OTHER open row of this doc's
    # subject and is pinned by `gimple_dict_value_repr_remaining_two_shapes`
    # above. Pinning it here too would make this case about the wrapper rather
    # than about the repr. The bare `.values()` rows are the next case.
    test_gimple_matches_cpython("gimple_dict_derived_containers_use_the_struct_dunder", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

def main():
    p = P("a")
    stored = {}
    stored['k'] = p
    literal = {"k": p}
    vs = literal.values()
    print(list(stored.values()))
    print(list(literal.values()))
    print(list(vs))
    print(list(dict(stored).values()))
    print(list(stored.copy().values()))
main()
""")

    # The bare `.values()` rows, pinned as they are for the reason the case
    # above gives: CPython wraps them in `dict_values(...)` and this codegen
    # does not, so there is no CPython stdout to agree with byte for byte. The
    # CONTENT is the user's `__repr__` and not a pointer decimal, which is what
    # this fix is about, and that is what these expectations say.
    test_gimple_stdout("gimple_dict_values_view_prints_the_dunder_without_a_wrapper", """\
class P:
    def __init__(self, x):
        self.x = x
    def __repr__(self):
        return "R<" + self.x + ">"

def main():
    p = P("a")
    literal = {"k": p}
    print(literal.values())
    print(dict(literal).values())

main()
""", "[R<a>]\n[R<a>]\n")

    # A scalar list/tuple LITERAL nested in a container the runtime walks
    # generically (a dict display is the measured case) used to be rendered by
    # `_mojo_generic_elem_repr`, which answers "None" for a zero word and
    # reads a double's IEEE-754 bits as an integer: `print({'k': [0, 1]})`
    # printed `{'k': [None, 1]}`. The literal is the only place these kinds are
    # statically known, so `_lower_list_literal`/`_lower_tuple_literal` now
    # record them (`mojo_list_set_kinds`) for a homogeneous scalar literal,
    # exactly as they always have for a heterogeneous or `None`-bearing one.
    # CPython is the oracle: all of int/float/bool/None, both containers, and
    # the subscript-store and kwargs spellings of the same dict.
    test_gimple_matches_cpython("gimple_nested_scalar_container_repr_uses_recorded_kinds", """\
def main():
    print({'k': [0, 1]})
    print({'k': [1.5, 2.5]})
    print({'k': [True, False]})
    print({'k': [None, 1]})
    print({'k': (0, 1)})
    print({'k': [[0, 1]]})
    print({'k': {'j': [0, 1]}})
    d = {}
    d['k'] = [0, 1]
    print(d)
    print(dict(k=[0, 1]))
    print([0, 1])
    print([1.5, 2.5])
    print([True, False])
main()
""")

    # Regression for CODEGEN_scalar_container_repr_derived_list_nested_in_a_container:
    # a list BUILT at runtime (comprehension / list(range)) nested in a
    # container the runtime walks generically used to render a 0 as None (and
    # crash on a float). CPython is the oracle.
    test_gimple_matches_cpython("gimple_nested_scalar_container_repr_derived_list", """\
def main():
    print({'k': [i for i in range(2)]})
    print({'k': [i * 0.5 for i in range(2)]})
    print({'k': list(range(2))})
    def f():
        return [i for i in range(2)]
    print({'k': f()})
    print([{'j': [i for i in range(2)]}])
main()
""")

    # §4.2a: print([True, False]) printed [1, None] -- the generic list repr
    # both formats a bool slot with %d instead of True/False AND treats a
    # False (0) slot as the None sentinel.
    test_gimple_stdout("gimple_print_bool_list", """\
print([True, False])
""", "[True, False]\n")

    # repr() of a bool printed `1`/`0` — the right VALUE, the wrong type.
    # print() was already right (`_gen_print`'s `_Bool` arm calls
    # mojo_repr_bool) and so were `%s` and `f'{x}'`, which is exactly what let
    # this survive: the obvious smoke test passes and the spellings that ship
    # are the wrong ones. `_repr_value` had no `_Bool` arm at all, so a
    # `_Bool` fell through to the int64_t one — the ordering trap being that
    # the new arm has to come before the `endswith(' *')` test.
    #
    # `%d` and `%i` are in the same test deliberately: they are RIGHT (Python
    # formats a bool as an int there), and a fix that made them print
    # True/False would pass every other assertion in this file.
    test_gimple_stdout("gimple_repr_of_a_bool_is_true_false", """\
x = 1 == 1
print(repr(x))
print(repr(x == 2))
print('%r' % (x,))
print(f'{x!r}')
print('%d' % (x,))
print('%i' % (x == 2,))
print('%s' % (x,))
print(f'{x}')
print(str(x))
""", "True\nFalse\nTrue\nTrue\n1\n0\nTrue\nTrue\nTrue\n")

    # A bool stored as a dict VALUE is a plain `int` slot by the time it is
    # stored, so the store goes through `mojo_dict_set_bool`, which tags THAT
    # one `_DictSlot.kind == 3` and the dict repr reads the tag. The tag used
    # to be a whole-DICT flag (mojo_mark_dict_bool_values, since deleted), so
    # one bool value made every OTHER value print as True/False too — the last
    # two lines here are the regression that shape caused, and they are why
    # this test has a mixed dict in it at all. `{'k': 1}` (a genuine int) is
    # here too so the tag cannot become a blanket "this dict holds 0/1".
    test_gimple_stdout("gimple_dict_of_bool_values", """\
b = True
print({'k': b})
print({'k': 1 == 1})
print({'k': 1 == 2})
print({'k': 1})
d = {}
d['a'] = b
print(d)
d['n'] = 5
print(d)
print({'ok': True, 'count': 3})
""", "{'k': True}\n{'k': True}\n{'k': False}\n{'k': 1}\n{'a': True}\n"
       "{'a': True, 'n': 5}\n{'ok': True, 'count': 3}\n")

    # ...and EVERY dict store shape has to reach that same shared store.
    # `emit_dict_int_value_store` is the one implementation of it, but the six
    # lowering sites that used to spell the store out between them had drifted
    # in two directions: five still called the whole-dict marker
    # `mojo_mark_dict_bool_values`, which the runtime DELETED when the per-slot
    # `kind` replaced it (so `{'k': True}` and `d['a'] = True` emitted a call
    # to a function that does not exist — "implicit declaration" in the
    # generated C, a hard build failure, not a wrong value), and the sixth, a
    # bytes key with a non-str value, called `gen._emit_dict_int_value_store`,
    # a `gen.` name that was never a delegate, so it raised AttributeError and
    # took four registered cases with it.
    #
    # One program per shape, all against CPython: the dict literal, the
    # subscript store (a local and a module-level dict), a CHAINED assignment
    # (`d['a'] = e = False`, the MultiAssignStmt path), the dict comprehension,
    # `dict(k=v)`'s kwarg pairs (the literal's other caller) and the bytes-key
    # domain. Each asserts `True`/`False` for a bool slot AND leaves a plain
    # int in the same dict, so a store that tags the whole dict instead of the
    # one slot cannot pass.
    test_gimple_matches_cpython("gimple_dict_store_shapes_share_one_bool_slot", """\
def literal_store():
    d = {}
    d['a'] = True
    d['n'] = 5
    return d

def chained():
    g = {}
    e = 0
    g['a'] = e = False
    return g

def bytes_keyed():
    b = {}
    b[b'k'] = 5
    b[b'j'] = 9
    print(b[b'k'], b[b'j'], len(b))

print(literal_store())
print(chained())
print({k: True for k in ['x', 'y']})
print(dict(ok=True, n=3))
d = {}
d['p'] = 1 == 1
d['r'] = 1 == 2
d['s'] = 7
print(d)
bytes_keyed()
""")

    # What a dict's REPR makes of each value kind, against CPython. Three
    # separate defects, one shared cause — the walker had a `val == 0` arm
    # answering "None" (right for a NULL pointer slot) and no arm for `kind`,
    # so it read every untagged word as if it were a pointer:
    #
    #   {'z': 0}            -> {'z': None}   a plain zero is not a None
    #   print({'x': 1.5})   -> SEGFAULT      1.5's IEEE bits (4609434218613702656)
    #                                       cleared 65536, so the bits were
    #                                       dereferenced as an address
    #   d['f'] = 1.5        -> {'f': 1}      the SUBSCRIPT store boxed the
    #                                       float through _to_int64 while the
    #                                       literal store used the double
    #                                       setter, so one dict had two answers
    #
    # `None` now has its own slot kind (`mojo_dict_set_none`, kind 4), which is
    # what lets a kind-0 zero print `0` in the same dict where a `None` prints
    # `None`. `d['n']` still prints `0` where CPython says `None` — a READ
    # does not carry the slot kind anywhere — which is deliberately NOT pinned
    # here; see CODEGEN_dict_slot_read_loses_its_value_kind.
    # A `(key, value)` pair built by `mojo_dict_items` has to carry the dict
    # slot's kind, because a pair slot is a raw int64_t and the pair is built by
    # the runtime with nothing from the dict slot travelling with it. Without it
    # the dict's own repr and the pair's repr disagreed about the SAME value:
    # `print({'mid': 0})` printed `0` and `sorted({'mid': 0}.items())` printed
    # `[('mid', None)]` — and a float did not merely print wrong, it SEGFAULTED,
    # because the pair walker handed the IEEE-754 bits to the runtime type-tag
    # reader, which dereferences them. `print(d.items())` is in this program
    # rather than `sorted(...)` because it is the SEGFAULT that made the missing
    # kinds row impossible to miss.
    #
    # The mechanism is the same one `mojo_list_set_kinds` and `MojoDict.val_repr`
    # already use — the static type is known where the value is built and is
    # unrecoverable later — and the renderer is `mojo_repr_slot_kind`, now the ONE
    # place any walker asks what a slot of a given kind looks like.
    #
    # `print(d.items())` is not here: CPython prints a `dict_items([...])` VIEW,
    # which is a different spelling of the same pairs, so a CPython comparison
    # cannot use it. `sorted(d.items())` is the shape that did SEGFAULT (the
    # float value's bits reaching the runtime type-tag reader), so it carries the
    # same evidence. `list(d.items())` is separately broken — it reads each pair
    # pointer as an integer, which is the element-type half of
    # `list(<a boxed container>)` and is filed as
    # `CODEGEN_materialized_container_has_no_element_type (fixed)`.
    #
    # `%(s)s` at the end is the SUBSCRIPT store's half: `d['s'] = 'q'` reached a
    # dict through a container global, which reads back as a boxed `int64_t`, so
    # it took the opaque-receiver store site — and that site had no `char *` arm,
    # so the pointer went in through `mojo_dict_set_int` with `kind == 0` and
    # `'%(s)s' % d` printed the pointer decimal. `print(d)` hid it: a `kind == 0`
    # word above 65536 goes to the generic reader, which renders a pointer-shaped
    # word as a string. The `char *` arm is now in `emit_dict_int_value_store`
    # with the other four, so all four store sites agree.
    test_gimple_matches_cpython("gimple_dict_items_pairs_keep_the_slot_kind", """\
d = {}
d['z'] = 0
d['n'] = None
d['b'] = True
d['f'] = 1.5
d['s'] = 'q'
d['c'] = [1, 2]
d['e'] = {}
d['i'] = {'k': 1}
print(d)
print(sorted(d.items()))
print('%s' % d)
print('%(z)s %(n)s %(b)s %(f)s %(s)s' % d)
""")

    # The keyed spec of the same value kinds, and the unkeyed one, in one
    # program. Two halves, and both were wrong in DIFFERENT ways:
    #
    #  * `'%s' % d` emitted the mapping as the bare `int64_t` a container global
    #    reads back as, straight into a `MojoDict *` parameter — "passing
    #    argument 2 of 'mojo_str_format_dict' makes pointer from integer
    #    without a cast", a BUILD failure that took out the three correct lines
    #    above it in `gimple_dict_repr_kinds_agree_with_cpython`. The LHS was
    #    already coerced to `char *`; the RHS was not.
    #  * an unkeyed spec against a mapping is `str(d)` in CPython (measured on
    #    3.14.7: `'%s' % d` prints the dict; the TypeError is `'%s %s' % d`),
    #    and the runtime copied the spec through and printed a bare `%s`. It
    #    now takes the dict's own repr as a third argument rather than
    #    re-deriving one, for the same reason `MojoDict.val_repr` travels on the
    #    value: the runtime cannot render a dict.
    test_gimple_matches_cpython("gimple_percent_of_a_dict_reads_the_mapping", """\
d = {}
d['z'] = 0
d['n'] = None
d['b'] = True
d['f'] = 1.5
d['s'] = 'v'
print('%s' % d)
print('%(z)s/%(n)s/%(b)s/%(f)s/%(s)s' % d)
""")

    # The doc's own program: the list rows are the control that `%r` of a
    # BOXED container is not just "the dict spelling". `xs` is a module-level
    # global, so its value crosses the read as an `int64_t` box; `%s`/`str`/
    # `print` already re-typed it through `_get_actual_type`, but `repr` and
    # `%r` did not and printed the box's decimal address. The dict rows are
    # the doc's own subject (a non-keyed spec on a dict operand).
    test_gimple_matches_cpython("gimple_percent_and_repr_of_a_module_global_container", """\
xs = [1, 2, 3]
d = {'k': 'v'}
print('%s' % xs)
print('%r' % xs)
print(repr(xs))
print('%(k)s' % d)
print('%s' % d)
print('%r' % d)
""")

    test_gimple_matches_cpython("gimple_dict_repr_kinds_agree_with_cpython", """\
d = {}
d['n'] = None
d['z'] = 0
d['b'] = False
d['f'] = 1.5
d['s'] = 'v'
d['c'] = [1, 2]
d['d'] = {}
print(d)
print({'a': None, 'z': 0, 'b': True, 'f': 2.5, 's': 'q'})
print({k: None for k in ['p', 'q']})
print({k: 0 for k in ['p', 'q']})
print('%s' % d)
""")

    # A `bool`-ANNOTATED struct field. `_TYPE_MAP` maps `'bool'` to `'int'`
    # on purpose (see struct_bool_fields' docstring), so the field's lowered
    # C type is an ordinary integer and its LAYOUT carries no trace of the
    # bool-ness — every spelling below printed 1/0 while the same value
    # compared (`b.flag == True`) was right, because a comparison makes its
    # own `_Bool`. The annotation is recorded per struct
    # (`gen.struct_bool_fields`, already consulted by the generated
    # `_mojo_repr_<Sn>`) and read back by the ONE shared predicate,
    # `is_python_bool_expr`, so print / repr / str / the %-formats / the
    # f-strings / the dict store / the list literal cannot disagree about the
    # same field — which is the whole point of that predicate.
    #
    # `b.n` (an `int` field) and `%d` of the bool are in the test
    # deliberately: they are RIGHT, and a fix that made them print True/False
    # or 1 would pass every other assertion in this file.
    #
    # The reads are at MODULE SCOPE, which is the point of this spelling and
    # not an incidental choice of fixture: `b` is then a module-level GLOBAL,
    # so the receiver's type lives in `_global_var_types` and there is no
    # `var_types` entry for it at all. `_receiver_ctypes` is the helper that
    # knows this, and `_is_python_bool_field` asking `_quick_type` instead is
    # what printed every line below as 1/0 while the same field read inside a
    # function printed True/False.
    test_gimple_stdout("gimple_bool_annotated_struct_field_at_module_scope", """\
class Box:
    def __init__(self, flag: bool, n: int):
        self.flag = flag
        self.n = n


b = Box(True, 5)
c = Box(False, 5)
print(b.flag)
print(c.flag)
print(repr(b.flag))
print(str(b.flag))
print('%r' % (b.flag,))
print('%s' % (b.flag,))
print('%d' % (b.flag,))
print(f'{b.flag}')
print(f'{b.flag!r}')
print(b.n)
print({'k': b.flag})
print([b.flag])
print([b.flag, c.flag])
print({'flag': b.flag, 'n': b.n})
if b.flag:
    print('then')
""", "True\nFalse\nTrue\nTrue\nTrue\nTrue\n1\nTrue\nTrue\n5\n"
       "{'k': True}\n[True]\n[True, False]\n{'flag': True, 'n': 5}\nthen\n")

    # A `bool`-ANNOTATED struct FIELD, which is the same class one level out
    # from the two tests above: for a field the bool-ness is gone before any
    # chokepoint can look at it. `_TYPE_MAP` maps `'bool'` to `'int'`, so
    # `_resolve_type('bool')` returns `int`, the struct declares `int flag`,
    # and every `_Bool` arm in print/repr/str/the dict store has nothing to
    # fire on. Nine spellings printed `1` and none said anything about it.
    # `struct_bool_fields` already existed and the struct's own generated
    # `__repr__` already consulted it, which is exactly why this survived:
    # `print(b)` said `flag=True` while `print(b.flag)` said `1`.
    #
    # Every consumer is reached through the ONE shared predicate
    # (`is_python_bool_expr`), which gained a MemberExpr arm, so this test
    # pins every spelling rather than the one that was easiest to look at.
    # The `int` field in the same struct and `b.flag + 0` are the controls
    # that a fix did not turn a bool field into something else.
    #
    # The reads are inside a function, where `b` is a LOCAL and so has a
    # `var_types` entry — the spelling
    # `gimple_bool_annotated_struct_field_at_module_scope` above covers is the
    # same field through a module-level GLOBAL, and the two are separate
    # regressions that separate as readily as separate cases: they resolve the
    # receiver's struct through different tables.
    test_gimple_stdout("gimple_bool_annotated_struct_field", """\
class Box:
    def __init__(self, flag: bool, n: int):
        self.flag = flag
        self.n = n
    def get(self):
        return self.flag

def main():
    b = Box(True, 5)
    c = Box(False, 5)
    print(b.flag)
    print(repr(b.flag))
    print(b.n)
    print(c.flag)
    print('%r' % (b.flag,))
    print(f'{b.flag}')
    print(str(c.flag))
    print({'k': b.flag})
    print(b.get())
    print(repr(b.get()))
    print(b.flag + 0)
    print(b.flag == True)
main()
""", "True\nTrue\n5\nFalse\nTrue\nTrue\nFalse\n{'k': True}\n"
       "True\nTrue\n1\nTrue\n")

    # The two shapes the field case does NOT reach on its own, and the
    # controls that keep them honest. A list of bool fields needs the list
    # LITERAL's element type to be `_Bool`, because the generic list repr
    # both formats a slot as "1" and reads a False (0) slot as the None
    # sentinel -- `[1, None]`, not `[1, 0]`. A bool field read through a
    # BOUND METHOD's receiver (`other.flag` where `other` is a `self`
    # parameter) resolves the receiver's struct rather than `self`, which is
    # the second spelling `_is_python_bool_field` has to answer.
    test_gimple_stdout("gimple_bool_field_in_a_list_and_through_a_receiver", """\
class Box:
    def __init__(self, flag: bool):
        self.flag = flag
    def echo(self, other: Box):
        return other.flag
    def truthy(self):
        if self.flag:
            return 1
        return 0

def main():
    b = Box(True)
    c = Box(False)
    print([b.flag])
    print([b.flag, c.flag])
    print(b.echo(c))
    print(b.truthy())
    print(c.truthy())
main()
""", "[True]\n[True, False]\nFalse\n1\n0\n")

    # A `bool`-annotated PARAMETER, which is the third shape the one shared
    # bool predicate has to answer and the only one that cannot be keyed on a
    # type. `'bool'` resolves to `'int'` and `'int'` to `'int64_t'`, so a bool
    # param IS distinguishable from an int param in `func_param_types` — but
    # NOT from a small integer LITERAL's own lowering, which is also a plain C
    # `int` (see `_local_literal_ctype`). Keying off the type would have
    # turned `x = 5; print(x)` into `True`; the annotation is instead
    # captured where it is still readable, by
    # `mojo/middle/exprtypes.record_bool_params` at the two sites that set
    # `current_func_name` with the FunctionDef in hand, and read back per
    # function by `bool_param_in_scope`.
    #
    # `get2() -> bool` and `get()` are the method-return shapes and belong
    # here too because they share the predicate; `b.report(True)` is the
    # METHOD's bool parameter, whose key is `<Struct>_<method>` rather than
    # the bare name — the two spellings of the same table. `v + 1` is the
    # control: a bool param is still an ordinary int in arithmetic.
    test_gimple_stdout("gimple_bool_annotated_parameter", """\
class Box:
    def __init__(self, flag: bool, n: int):
        self.flag = flag
        self.n = n
    def get(self):
        return self.flag
    def get2(self) -> bool:
        return self.flag
    def report(self, other: bool):
        print(other)

def show(v: bool, n: int):
    print(v)
    print({'k': v})
    print(v + 1)

def main():
    b = Box(True, 5)
    print(b.get())
    print(repr(b.get()))
    print({'g': b.get()})
    print(b.get2())
    b.report(True)
    b.report(False)
    show(True, 5)
    show(False, 5)
main()
""", "True\nTrue\n{'g': True}\nTrue\nTrue\nFalse\nTrue\n{'k': True}\n2\n"
       "False\n{'k': False}\n1\n")

    # §4.2b: print({1, 2}) printed the set's own ADDRESS -- print had no
    # MojoSet * dispatch branch at all (len()/iteration on the same value
    # were already correct).
    test_gimple_stdout("gimple_print_set_literal", """\
print({1, 2})
""", "{1, 2}\n")

    # §4.3: a for-loop TARGET name reused across two loops over different
    # element domains is a REBIND, not a read -- `_declare_var`'s first-
    # decl-wins default silently kept the FIRST loop's int64_t declaration
    # for the second (string) loop, printing pointer decimals with exit 0.
    test_gimple_stdout("gimple_for_loop_target_rebind_int_then_str", """\
for x in [1, 2]:
    print(x)
for x in ['p', 'q']:
    print(x)
""", "1\n2\np\nq\n")

    # PARTIAL_WORK_HANDOFF §2.1: a container literal reaches a field through
    # TWO constructor hops -- `Owner([10, 20])` binds Owner's param, then
    # `Reader(self._items)` passes that field on. The call-site evidence was
    # only ever read one hop deep, so `Reader.items` stayed `int64_t` and the
    # loop took the dynamic dispatch path, which SIGSEGVed printing the
    # integer as a `char *`. The one-hop shapes already worked and are kept
    # here as the guard for the same field pass.
    test_gimple_stdout("gimple_ctor_container_two_hops_field_iterates", """\
class Reader:
    def __init__(self, items):
        self.items = items
class Owner:
    def __init__(self, items):
        self._items = items
    def read(self):
        return Reader(self._items).items
def main():
    o = Owner([10, 20])
    for i in o.read():
        print(i)
main()
""", "10\n20\n")

    # Negative guard for the same hop: a SCALAR forwarded through `self.<f>`
    # must not be promoted to a container by the new route.
    test_gimple_stdout("gimple_ctor_scalar_two_hops_stays_scalar", """\
class Reader:
    def __init__(self, items):
        self.items = items
class Owner:
    def __init__(self, n):
        self._n = n
    def read(self):
        return Reader(self._n).items
def main():
    o = Owner(7)
    print(o.read() + 1)
main()
""", "8\n")

    test_gimple_stdout("gimple_for_loop_target_rebind_str_then_bytes", """\
for x in "cd":
    print(x)
for x in b"ab":
    print(x)
""", "c\nd\n97\n98\n")

    test_gimple_stdout("gimple_for_loop_target_rebind_int_then_dict_key", """\
for k in [5]:
    print(k)
for k in {"a": 1}:
    print(k)
""", "5\na\n")

    # A `for` loop whose target is a bare 1-tuple — `for patterns, in ...:`,
    # real at c_parser/preprocessor/__init__.py:169
    # (`for patterns, in _resolve_file_values(filename, file_same.items()):`).
    # `_parse_unpack_target` cannot tell a TRAILING comma from a separator, so
    # the parser used to consume the `in` as a second target name and the whole
    # module failed to parse — `169:17: Expected KW got NAME(...)` — which
    # took every c-analyzer file whose closure reaches
    # `c_parser/preprocessor` down with it. The compiled path already
    # unpacks a one-name parenthesised for-target correctly, so restoring the
    # parse restores compiled-path/CPython parity for the shape; asserted here
    # against CPython's own output rather than a hardcoded literal for exactly
    # that reason.
    test_gimple_stdout("gimple_for_target_bare_one_tuple", """\
def main():
    for a, in [(1,), (2,), (3,)]:
        print(a)
    for b, in [('x',), ('y',)]:
        print(b)
""", "1\n2\n3\nx\ny\n")

    # The parser invariant the fix rests on: the bare trailing-comma spelling
    # and the parenthesised one produce the IDENTICAL target representation,
    # so there is exactly one shape for every downstream consumer (the
    # interpreter's `_bind_comprehension_target`, both codegen paths'
    # tuple-target machinery) to learn rather than two spellings. Asserted on
    # the AST, not on behaviour, because the two Python meanings that share
    # this spelling were a separate bug — `for (a) in b:` (parenthesised NAME,
    # no comma) shared this representation with `for (a,) in b:` — since FIXED
    # and its doc deleted, so the comment is the only record: the invariant
    # asserted here is the bare comma and the parens agree, and the paren-NAME
    # no longer does, which is `test_paren_name_vs_one_tuple_for_target_differ`
    # in test_gimple.py.
    def test_for_target_bare_one_tuple_matches_paren_ast():
        global _PASS, _FAIL
        name = "gimple_for_target_bare_one_tuple_matches_paren_ast"
        try:
            import fire_compiler as _N
            def _tgt(src):
                return _N.Parser(_N.py_tokenize(src)).parse_module()[0].target
            _bare = _tgt("for a, in b:\n    pass\n")
            _paren = _tgt("for (a,) in b:\n    pass\n")
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if _bare == _paren:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: bare trailing comma parses to {_bare!r}, "
                  f"`for (a,) in` parses to {_paren!r}")
            _FAIL += 1

    test_for_target_bare_one_tuple_matches_paren_ast()

    # Item 8 of `CODEGEN_coro_yield_kind_unresolved_callsite` (a
    # bugs/hard doc, FIXED and DELETED with the fix, so this comment and the
    # cases below are the record): a
    # for-loop over a list PARAMETER read every element through
    # `mojo_list_get_int` whenever the argument was a list LITERAL, because
    # the cross-call container element-type contract only ever looked at an
    # argument that was a bare identifier naming a tracked local. `show(xs)`
    # was right and `show([1.5, 2.5])` -- the same call with the list written
    # in place -- printed the floats' raw IEEE-754 bit patterns
    # (4609434218613702656) and a list of strings printed pointer decimals,
    # both exit 0. Every expected value below is CPython's, checked with
    # `python3` on the identical program text.
    test_gimple_stdout("gimple_for_over_list_param_from_float_literal", """\
def show(data):
    for r in data:
        print(r)

def main():
    show([1.5, 2.5])
""", "1.5\n2.5\n")

    # The keyword spelling of the same call: a kwarg names the parameter
    # directly, so the contract reads it the same way.
    test_gimple_stdout("gimple_for_over_list_param_from_keyword_literal", """\
def show(data):
    for r in data:
        print(r)

def main():
    show(data=[1.5, 2.5])
""", "1.5\n2.5\n")

    # The KEYWORD IDENTIFIER spelling of the same call: a kwarg names the
    # parameter directly, so `show(data=fs)` is the same call as `show(fs)`
    # and the caller's own scanned local map already says `fs` is a list of
    # doubles. Every other case in this group passes something the walk can
    # read on the spot; this is the only one whose argument is a bare
    # identifier reached by NAME. Fed only from a literal, the walk left the
    # callee's loop target untyped and every element read back through
    # `mojo_list_get_int`, so a list of doubles printed their raw IEEE-754
    # bit patterns with exit 0.
    test_gimple_stdout("gimple_for_over_list_param_from_keyword_identifier", """\
def show(data):
    for r in data:
        print(r)

def main():
    fs = [1.5, 2.5]
    show(data=fs)
""", "1.5\n2.5\n")

    # A string list is the case where the int64_t default is most visibly
    # wrong: a `char *` element read as an int64_t prints its address.
    test_gimple_stdout("gimple_for_over_list_param_from_str_literal", """\
def show(data):
    for r in data:
        print(r)

def main():
    show(["a", "b"])
""", "a\nb\n")

    # A list of LISTS: the inner element ctype has to reach the callee too,
    # or the outer loop yields a boxed pointer and the inner loop reads
    # garbage. (The bare-identifier form of this already worked.)
    test_gimple_stdout("gimple_for_over_nested_list_param_from_literal", """\
def show(rows):
    for row in rows:
        for cell in row:
            print(cell)

def main():
    show([[1, 2], [3, 4]])
""", "1\n2\n3\n4\n")

    # A SET literal as the argument, which the cross-call element-type
    # contract simply did not ask about: `_static_arg_elems` (the positional
    # path) and `_literal_arg_elems` (the keyword path) both recognised
    # `ListExpr` only, so an unannotated set PARAMETER stayed at the
    # `int64_t` default and every reader of its elements used the int
    # accessor.
    #
    # The damage was three wrong answers in one program, and the third is the
    # reason this was worth fixing rather than filing. `{v for v in f({'r',
    # 'q'})}` read each element as a boxed pointer DECIMAL, and the
    # comprehension's own arm then STORED those decimals (`mojo_set_add_int`),
    # so `sorted()` of the result ordered by address — which means the program's
    # answer depended on where the string literals happened to be placed, and
    # that depends on how many other programs the same compiler PROCESS
    # compiled first. That is the intermittency this bug was filed for, and it
    # is why the acceptance bar was five consecutive whole-file runs rather
    # than one.
    #
    # `pick` is the comprehension half and `via_for` the plain-loop half; both
    # are asserted against CPython so the order is pinned, not just the set.
    test_gimple_matches_cpython("gimple_set_literal_param_keeps_its_element_type", """\
def pick(box):
    box = {v for v in box}
    return sorted(box)

def via_for(box):
    out = []
    for v in box:
        out.append(v)
    return sorted(out)

def main():
    print(pick({'r', 'q'}))
    print(via_for({'r', 'q'}))
main()
""")

    # The line above fixed the set literal's ELEMENT type across the call
    # boundary and said nothing about which CONTAINER the parameter holds, so
    # a set argument to a parameter whose body iterates it still took the LIST
    # path. Nothing in this tree typed a parameter's container kind from its
    # call sites: `_scalar_obs`'s container-literal arm records `'void *'`,
    # which its own application loop rejects on purpose (a non-scalar member
    # in the set drops the slot to the `int64_t` box), so the parameter kept
    # whatever its USAGE evidence guessed -- and an iteration-shaped body is
    # equally consistent with a list and a set, so that guess is always
    # `MojoList *`.
    #
    # That was invisible for as long as it stayed a header detail: `MojoSet`'s
    # first two fields are `len` and `data` exactly as `MojoList`'s are, so
    # `mojo_list_len` and `mojo_list_get_str` read the right words. It stops
    # being invisible at the two things the set runtime is FOR -- iteration in
    # INSERTION order (`mojo_set_order_indices`, the runtime's own determinism
    # requirement) and `sorted()` over string content -- and the four lines
    # below are those: a set of strings printed `[4294967295, 0, 0]` for three
    # elements (the hash-table order read as integers) and then the process
    # segfaulted.
    #
    # `sorted_of(s)` with `s` a LOCAL and `sorted_of({'r','q'})` with the
    # literal written in place are the two halves of the fix and are kept
    # apart on purpose: the container kind comes from the argument either way,
    # but the ELEMENT type of a local set is a second contract
    # (`_scan_container_elems`'s set arm) and the literal's is
    # `_literal_arg_elems`, so a fix that only handled the local would still
    # print pointer decimals here. `forward` is the third shape: a
    # forwarding chain, where the intermediate's parameter is itself a
    # parameter, which the contract settles by iterating its collection twice
    # (the dict-value twin's own arrangement).
    #
    # Every line is `sorted()`-ed, deliberately: a set's ITERATION order is a
    # runtime detail on this side and PYTHONHASHSEED-dependent on CPython's,
    # so an unsorted `for v in box: print(v)` could not be compared against
    # CPython at all. `count_of` iterates without sorting, and asserts a sum.
    #
    # The dict rows are the same contract's other two answers and were already
    # right (a subscript-usage parameter resolves to `MojoDict *` on its own);
    # they are here so that re-pointing a container kind cannot quietly break
    # the kind it is not about.
    test_gimple_matches_cpython("gimple_set_param_container_kind_from_its_call_sites", """\
def count_of(box):
    n = 0
    for v in box:
        n = n + len(v)
    return n

def sorted_of(box):
    out = []
    for v in box:
        out.append(v)
    return sorted(out)

def forward(box):
    return count_of(box)

def keys_of(d):
    out = []
    for k in d:
        out.append(k)
    return sorted(out)

def val_of(d):
    return d["a"]

def main():
    s = {"bb", "aa", "cc"}
    print(sorted_of(s))
    print(sorted_of({'r', 'q'}))
    print(count_of(s))
    print(forward(s))
    print(keys_of({"b": 1, "a": 2}))
    print(val_of({"a": 5}))
main()
""")

    # The case the contract must NOT resolve, and the reason it is here: a
    # parameter reached from two call sites that disagree about the container
    # kind is a POLYMORPHIC slot, and a polymorphic slot's elements are not
    # decided either. The element contract on its own cannot see this, because
    # `int64_t` is deliberately not positive evidence there
    # (`_informative_elem_ctype`: recording it would collide with a real
    # `char *` observation and erase it), so `either`'s string-set site would
    # hand the parameter an element type that its int-list site then reads
    # wrongly -- `sorted([3, 1])` printed `[3, 1]`.
    #
    # Both rows are correct here because both sites agree on the ELEMENT
    # domain (ints), which is exactly what makes them a test of the
    # retraction rather than of the set path. The string-set version of the
    # same disagreement is deliberately NOT asserted: it prints a pointer
    # decimal, and freezing an ASLR-dependent wrong answer in a test is how a
    # divergence stops being a report.
    test_gimple_matches_cpython("gimple_multi_kind_container_param_stays_unknown", """\
def either(box):
    out = []
    for v in box:
        out.append(v)
    return sorted(out)

def main():
    print(either([3, 1]))
    print(either({7, 8}))
main()
""")

    # The STRING spelling of the line above, which is where the same program
    # was wrong. The OUTER loop already carried the nested element ctype
    # across the call boundary (`_param_elem_types` / `_nested_elem_types`
    # from `note_list_literal`), so `row` was correctly a `MojoList *` — but
    # the target of a loop never inherited the iterable's OWN nested element
    # type, so the INNER loop's target fell to the `int64_t` default and read
    # its elements with `mojo_list_get_int`: `show([["a", "b"]])` printed the
    # strings' heap addresses. The integer spelling passed only because
    # `int64_t` is what that default already is, which is why this went
    # unnoticed. Compared against CPython, and with `len()` and a `print` of
    # the row itself so the fix has to be a real element type rather than a
    # shape that happens to print.
    test_gimple_matches_cpython("gimple_for_over_nested_list_param_of_str", """\
def show_str(rows):
    for row in rows:
        for cell in row:
            print(cell)

def collect_str(rows):
    out = []
    for row in rows:
        for cell in row:
            out.append(cell)
    return out

def show_int(rows):
    for row in rows:
        for cell in row:
            print(cell)

def main():
    show_str([["a", "bb"], ["c"]])
    print(collect_str([["x", "y"], ["z"]]))
    show_int([[1, 2], [3, 4]])
main()
""")

    # Regression for the list-of-lists parameter whose int and str call sites
    # made every row print as a pointer decimal (and the nested loop SIGSEGV):
    # a parameter called with BOTH int and str nested lists must not drop
    # the container evidence and fall to the int64_t default.
    test_gimple_matches_cpython("gimple_nested_list_param_two_kinds", """\
def show(rows):
    for row in rows:
        for cell in row:
            print(cell)

def main():
    show([[1, 2], [3, 4]])
    show([["a", "bb"], ["c"]])
    show([[1, 2], [3, 4]])
main()
""")

    # The REPR half of the same join: `print(row)` on each inner list, from
    # the same two call sites. Before the fix the joined element type made
    # every row print as its own `MojoList *` decimal.
    test_gimple_matches_cpython("gimple_nested_list_param_two_kinds_print_row", """\
def show(rows):
    for row in rows:
        print(row)
        for cell in row:
            print(cell)

def main():
    show([[1, 2], [3, 4]])
    show([["a", "bb"], ["c"]])
main()
""")

    # The same contract one hop further out: the argument is not a literal at
    # the call site and not a caller-scanned local, it is ANOTHER FUNCTION'S
    # RETURN VALUE. That is the third shape of the same question, and it was
    # the one left out, so a parameter whose every call site is handed a call
    # result recorded no element evidence at all, fell to `int64_t`, and every
    # read of its elements used `mojo_list_get_int` -- so `t.numel()`
    # degraded to the generic no-op stub and `total(build(10))` accumulated a
    # `T *`'s own bits. Exit 0, no diagnostic, and BOTH one-hop neighbours
    # (a container literal at the call site, a local holding one) were already
    # right, which is what made this a gap rather than a known limit.
    #
    # Asserted with the two already-correct spellings side by side, because a
    # test of only the broken one would not say which of the three the fix is
    # responsible for, and with an `int` and a `str` producer as well as the
    # struct one, because an `int64_t` element type is this codegen's "cannot
    # tell" default rather than positive evidence and must stay silent.
    test_gimple_matches_cpython("gimple_param_elem_from_a_call_result", """\
class T:
    def __init__(self, n):
        self.n = n
    def numel(self):
        return self.n

def total(xs):
    s = 0
    for t in xs:
        s = s + t.numel()
    return s

def build(n):
    return [T(n), T(n + 1)]

def sum_ints(xs):
    t = 0
    for x in xs:
        t = t + x
    return t

def build_ints():
    return [1, 2, 3]

def cat(xs):
    r = ''
    for x in xs:
        r = r + x
    return r

def build_strs():
    return ['aa', 'bb']

print(total(build(10)))
print(total([T(1), T(2)]))
def total_local(n):
    xs = [T(n), T(n + 1)]
    return total(xs)
print(total_local(10))
print(sum_ints(build_ints()))
print(cat(build_strs()))
""")

    # A dict's VALUE type is a compile-time fact at the call site, and there is
    # no binding site inside the callee to record it -- so before the cross-call
    # dict-value contract (`_param_dict_val_types`, seeded at the same
    # Pass-1.3d site as the scalar and element contracts and read by
    # `gen_func` / `_gen_struct_method` beside `_param_elem_types`), the
    # callee's `d[k]` fell to the `int64_t` default and read a `char *` slot
    # through `mojo_dict_get_int`: the stored pointer's own bits, printed as a
    # decimal, exit 0. Two spellings that MUST agree are asserted side by
    # side, because the same program with the literal bound to a local first
    # was already correct -- so a test of only one of them would pass on the
    # broken tree for the wrong reason.
    test_gimple_stdout("gimple_dict_param_value_type_from_the_call_site", """\
def via_next(d):
    a, b = next(iter(d.items()))
    print(b)

def via_for(d):
    for k, v in d.items():
        print(v)

def via_subscript(d):
    print(d["x"])

def via_get(d):
    print(d.get("x"))

def via_alias(d):
    e = d
    print(e["x"])

def main():
    via_next({"x": "1"})
    via_for({"x": "1"})
    via_subscript({"x": "1"})
    via_get({"x": "1"})
    via_alias({"x": "1"})
""", "1\n1\n1\n1\n1\n")

    # The constructor carrier, which is not a MemberExpr callee at all and so
    # needs its own observation to reach `_gen_struct_method` — a dict reaches
    # a user class through `self.d = d` more often than through any other
    # shape. Both the field read in another method and a `show()` driven
    # through a free function's receiver are asserted, because the receiver
    # spelling goes through a different resolution.
    test_gimple_stdout("gimple_dict_param_value_type_reaches_a_constructor", """\
class Box:
    def __init__(self, d):
        self.d = d
    def show(self):
        print(self.d["x"])

def drive(b):
    b.show()

def main():
    Box({"x": "1"}).show()
    drive(Box({"x": "1"}))
""", "1\n1\n")

    # A float-valued dict takes the same contract through the `double` lane,
    # which is a DIFFERENT reader (`mojo_dict_get_double`) from the string one.
    test_gimple_stdout("gimple_dict_param_float_value_type_from_the_call_site", """\
def f(d):
    print(d["x"])
def main():
    f({"x": 1.5})
""", "1.5\n")

    # `a | b` on two dicts is `dict.__or__`, which MATERIALISES a new dict.
    # The dict-union lowering has always existed (`mojo_dict_union`) but only
    # fired when an operand's lowered C type was literally `MojoDict *`, and
    # that is unreachable for a module-level global or an unannotated
    # parameter — both are stored through the int64_t boxing convention and
    # so lower to `int64_t`. The union then became a raw C `|` between two
    # POINTERS (`_t13 | _t14`) and `print` formatted the result's bits with
    # `%s`: an address, exit 0, no diagnostic.
    #
    # Both operands must be provably dicts, which is also Python's own rule —
    # the sibling `int |` cases are asserted below so this cannot be a
    # general "make `|` a union" change.
    test_gimple_stdout("gimple_dict_union_of_globals_and_through_a_return", """\
e = {}
o = {'PATH': '/b'}
d = {'PATH': '/a', 'X': '1'}

def merged(x, y):
    return x | y

print(e | o | d)
print(merged(e, d))
""", "{'PATH': '/a', 'X': '1'}\n{'PATH': '/a', 'X': '1'}\n")

    # The merged dict's own read-back, which is where the doc's real instance
    # (`merged = env_defaults | os.environ | updates`, then `merged.get(k)`)
    # lived: the KIND has to survive the store into the global, and the VALUE
    # type has to reach the callee parameter when the union is passed
    # straight in. An EMPTY dict contributes no value type at all, so it is
    # not a disagreement with a string operand — it is silence, and treating
    # the `int64_t` default as evidence is what made `{} | {'PATH': '/a'}`
    # record nothing.
    test_gimple_stdout("gimple_dict_union_result_reads_and_crosses_a_call", """\
def show(m):
    print(m['k'])
    print(m.get('k'))
    print(len(m))

e = {}
d = {'k': 'v'}
m = e | d
print(m)
show(e | d)
""", "{'k': 'v'}\nv\nv\n1\n")

    # `int.__or__` is untouched, through the same shapes (globals, locals, and
    # a function's return): the new evidence is a table this codegen fills for
    # DICTS only, so an integer pair has none of it.
    test_gimple_stdout("gimple_int_or_is_still_bitwise_or", """\
A = 6
B = 3
def either(x, y):
    return x | y
print(A | B)
print(either(6, 3))
print(either(4, 1))
print(6 ^ 3)
""", "7\n7\n5\n5\n")

    # DISAGREEMENT, asserted on the generated C rather than on stdout: the
    # honest answer for `f({'x': '1'}); f({'x': 2})` is the `int64_t` default,
    # and its observable consequence at the string call site is the stored
    # pointer's own digits — an ASLR address, which no equality assertion can
    # pin. So what is asserted is the absence of the accessor the contract
    # would otherwise have chosen. The agreeing program is asserted FIRST, so
    # the disagreeing one cannot pass by the generator never producing that
    # call at all.
    _agree_src = '''\
def f(d):
    print(d["x"])
def main():
    f({"x": "1"})
    f({"x": "1"})
'''
    dict_param_reader_is_str(
        'gimple_dict_param_value_type_agreement_types_the_slot', _agree_src, 'f', True)
    dict_param_reader_is_str(
        'gimple_dict_param_value_type_disagreement_stays_untyped', '''\
def f(d):
    print(d["x"])
def main():
    f({"x": "1"})
    f({"x": 2})
''', 'f', False)

    # `len()` on a parameter whose call sites are BOTH a container and a
    # string. One C type per slot means the parameter is declared `int64_t`
    # and the lowering has to ASK which kind it is holding; it committed to
    # `mojo_list_len`, so the string's own bytes were read as a MojoList
    # header and the answer was whatever followed the pointer on the heap —
    # stable within a run, arbitrary across runs, which is why this is the
    # repeated-run helper and not `test_gimple_stdout`.
    #
    # The dict, set and bytes rows are the other half of the same question:
    # each was measured wrong or wrong-only-by-accident before (the bytes one
    # was right solely because `MojoBytes.len` sits at `MojoList.len`'s
    # offset), so a fix that added a string arm alone would trade one wrong
    # answer for another.
    test_gimple_stdout_repeated("gimple_len_of_param_called_with_list_and_str", """\
def lst(x):
    return len(x)

def main():
    print(lst([1, 2, 3]))
    print(lst("abcd"))
    print(lst({"a": 1, "b": 2}))
    print(lst({1, 2, 3}))
    print(lst((1, 2)))
    print(lst(b"abc"))
main()
""", "3\n4\n2\n3\n2\n3\n")

    # CODEGEN_function_scoped_import_module_not_inlined: a
    # cross-module constructor call whose only field-type evidence is an
    # unannotated scalar/container LITERAL argument (`Parameter('v', 7)`,
    # `Parameter` defined in a SIBLING module) left the field `int64_t` in
    # the DEFINING module's own compiled struct -- neither the same-module
    # ctor-literal pass nor its one-hop `_ctxlit_*` companion ever sees a
    # DIFFERENT module's call site. A scalar mismatch is a hard
    # `gcc -fgimple` "non-trivial conversion" failure, so this failed to
    # even COMPILE before the fix (`_xmod_ctor_field_hints`, mirroring the
    # existing `_xmod_gen_param_hints` cross-module pattern).
    def _compile_two_files_do_imports_and_run(defn_filename, defn_src,
                                               use_filename, use_src,
                                               timeout=COMPILE_TIMEOUT_S):
        """Write two sibling .py files, compile the SECOND with
        do_imports=True (single-TU inline path), build with gcc -fgimple,
        run, and return captured stdout. Raises on any failure, with the
        stage that failed in the message (compile / gcc / run).

        `timeout` covers the `gcc -fgimple` (the run below has its own, from
        `run_executable_stdout`), so the default is the COMPILE budget rather
        than a number picked before anyone measured a loaded machine."""
        with tempfile.TemporaryDirectory() as wd:
            open(os.path.join(wd, defn_filename), 'w').write(defn_src)
            entry = os.path.join(wd, use_filename)
            open(entry, 'w').write(use_src)
            from gimple_codegen import compile_to_gimple
            c_code = compile_to_gimple(use_src, do_imports=True, filename=entry)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.c', delete=False) as f:
            f.write(c_code)
            c_file = f.name
        exe_file = c_file.replace('.c', '.exe')
        try:
            runtime_dir = os.path.join(HERE, 'runtime')
            result = subprocess.run(
                [find_gcc(), '-fgimple', f'-I{runtime_dir}', '-o', exe_file,
                 c_file, os.path.join(runtime_dir, 'fire_runtime.c')],
                capture_output=True, text=True, timeout=timeout)
            if result.returncode != 0:
                raise RuntimeError(f"gcc -fgimple failed: {result.stderr[:300]}")
            return run_executable_stdout(exe_file)
        finally:
            try:
                os.unlink(c_file)
            except Exception:
                pass
            if os.path.exists(exe_file):
                try:
                    os.unlink(exe_file)
                except Exception:
                    pass

    def _compile_package_and_run(pkg_name, files, entry_relpath,
                                 timeout=COMPILE_TIMEOUT_S):
        """Write `files` ({relpath: src}) into a temp PACKAGE directory,
        compile `entry_relpath` with do_imports=True (single-TU inline
        path), build with gcc -fgimple, run, and return captured stdout.
        Returns (compiled_stdout, cpython_stdout) so the caller can compare
        the compiled program against the interpreter on the SAME source —
        the comparison this file's other helpers skip because their fixtures
        have no imports to run twice.

        `timeout` is the COMPILE budget, spent on the `gcc -fgimple` below
        (the CPython reference run is a run, bounded by `_run_bounded`'s CPU
        budget, not by this). A package fixture that compiles several
        modules is the slowest `gcc -fgimple` this job does, which is why
        the old `60` was the literal that made a healthy case a compiler
        bug."""
        with tempfile.TemporaryDirectory() as wd:
            for rel, src in files.items():
                path = os.path.join(wd, pkg_name, rel)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, 'w').write(src)
            entry = os.path.join(wd, pkg_name, entry_relpath)
            from gimple_codegen import compile_to_gimple
            c_code = compile_to_gimple(open(entry).read(),
                                       do_imports=True, filename=entry)
            # CPython, on the very same files, from the package's parent so
            # the relative import resolves the same way it must for the
            # compiled path (`python3 -m <pkg>.<entry>`). A RUN, so it goes
            # through `_run_bounded` (CPU-bounded) like every other run in
            # this file; `timeout` below is the gcc COMPILE budget only.
            cp = _run_bounded(
                [sys.executable, '-m', pkg_name + '.' +
                 entry_relpath[:-len('.py')].replace('/', '.')],
                cwd=wd, text=True)
            cpython_stdout = cp.stdout
        with tempfile.NamedTemporaryFile(mode='w', suffix='.c', delete=False) as f:
            f.write(c_code)
            c_file = f.name
        exe_file = c_file.replace('.c', '.exe')
        try:
            runtime_dir = os.path.join(HERE, 'runtime')
            result = subprocess.run(
                [find_gcc(), '-fgimple', f'-I{runtime_dir}', '-o', exe_file,
                 c_file, os.path.join(HERE, 'runtime', 'fire_runtime.c')],
                capture_output=True, text=True, timeout=timeout)
            if result.returncode != 0:
                raise RuntimeError(f"gcc -fgimple failed: {result.stderr[:300]}")
            return run_executable_stdout(exe_file), cpython_stdout
        finally:
            for p in (c_file, exe_file):
                try:
                    os.unlink(p)
                except Exception:
                    pass

    def test_relative_underscore_module_mangled_suffix_agrees():
        """A `from ._helper import f` (leading-dot relative import whose
        module basename starts with `_`) must give the imported free
        function ONE mangled C identifier across its declaration, its
        definition and its call site — even when the defining and importing
        modules DISAGREE about the callee's parameter types.

        The disagreement is the point, not decoration. `count_items` infers
        `items` as `MojoList *` from its own `for it in items:` body; the
        importing module's own `_signature_ctypes` snapshot of the same
        FunctionDef has no such evidence and freezes `int64_t`. The whole
        program shares `_home_def_param_types` precisely so the definer's
        committed signature — the one the emitted definition's overload
        suffix is hashed from — wins that disagreement.

        It did not, for any module whose name has BOTH a leading depth dot
        and its own leading underscore: `_local_def_pts` published the entry
        under `module_name.replace('.', '_')`, which spells `._helper` as
        `__helper`, while every importer resolves the same module as
        `_helper`. The read missed, the all-int64_t tier answered, the two
        halves of one symbol hashed different suffixes, and the build died
        at gcc with

            implicit declaration of function '__helper_count_items_2dbb98';
            did you mean '__helper_count_items_d07985'?

        — the exact shape that refused Tools/c-analyzer's
        c_parser/parser/__init__.py (`_common_set_capture_groups_37bd8e` vs
        `..._6aabcf`). Asserted on the built binary's real stdout against
        CPython's, so a future regression cannot pass by merely compiling:
        the pre-fix state does not compile at all."""
        global _PASS, _FAIL, _TIMEOUT
        name = "relative_underscore_module_mangled_suffix_agrees"
        files = {
            '__init__.py': '',
            '_helper.py': ("def count_items(items, stop):\n"
                           "    n = 0\n"
                           "    for it in items:\n"
                           "        n = n + 1\n"
                           "    return n\n"),
            'main.py': ("from ._helper import count_items\n"
                        "\n"
                        "def main():\n"
                        "    print(count_items(('a', 'b'), 0))\n"
                        "\n"
                        "main()\n"),
        }
        try:
            got, want = _compile_package_and_run(
                'uscore', files, 'main.py')
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if want != "2\n":
            print(f"FAIL  {name}: CPython baseline is not '2\\n' "
                  f"(got {want!r}) — fixture is wrong, not the compiler")
            _FAIL += 1
            return
        if got == want:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: compiled stdout {got!r} != CPython {want!r}")
            _FAIL += 1

    test_relative_underscore_module_mangled_suffix_agrees()

    def test_cross_module_ctor_scalar_field_type():
        global _PASS, _FAIL, _TIMEOUT
        name = "cross_module_ctor_scalar_field_type"
        defn = ("class Parameter:\n"
                "    def __init__(self, name, kind=0):\n"
                "        self.name = name\n"
                "        self.kind = kind\n")
        use = ("from xmodctor_defn import Parameter\n"
               "\n"
               "def f():\n"
               "    p = Parameter('v', 7)\n"
               "    return p.name\n"
               "\n"
               "print(f())\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodctor_defn.py', defn, 'xmodctor_use.py', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if out == "v\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected 'v\\n', got {out!r}")
            _FAIL += 1

    test_cross_module_ctor_scalar_field_type()

    # Cross-module half (commit 68802e723 fixed the module-local half): a MODULE-scope class attribute whose value names a global the
    # module IMPORTS (`from m import S`) was never stored. The module-local
    # store (`_module_class_attr_global_stores`) gated on this module's own
    # globals only, so C().name read 0 (int) / None (str) while CPython prints
    # `x`. The imported global is a `var` in a .mojo sibling (module_loader
    # exports only `var` globals), read through its defining module's accessor.
    def test_module_class_attr_from_imported_global():
        global _PASS, _FAIL, _TIMEOUT
        name = "module_class_attr_from_imported_global"
        defn = 'var S = "x"\nvar N = 7\n'
        use = ("from xmodclsattr_defn import S, N\n"
               "\n"
               "class C():\n"
               "    var name = S\n"
               "    val = N + 1\n"
               "\n"
               "def main():\n"
               "    print(C().name)\n"
               "    print(C().val)\n"
               "\n"
               "main()\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodclsattr_defn.mojo', defn, 'xmodclsattr_use.mojo', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if out == "x\n8\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected 'x\\n8\\n', got {out!r}")
            _FAIL += 1

    test_module_class_attr_from_imported_global()

    # A module-scope `var` initialised from a CALL to a same-file `def`,
    # imported by name. The defining module types the global from the
    # callee's return type (int64_t here, double for a Float64 return); the
    # export table used to answer `void *` for every call-valued RHS, so the
    # importer's extern disagreed with the accessor and gcc rejected the TU:
    # "conflicting types for '<mod>__mojo_global_get_N'".
    def _test_imported_call_initialized_global(name, defn, use_src, expect):
        global _PASS, _FAIL, _TIMEOUT
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodint_defn.mojo', defn, 'xmodint_use.mojo', use_src)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if out == expect:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {expect!r}, got {out!r}")
            _FAIL += 1

    _test_imported_call_initialized_global(
        "imported_call_initialized_global_int",
        "def g():\n    return 7\n\nvar N = g()\n",
        "from xmodint_defn import N\n\ndef main():\n    print(N)\n\nmain()\n",
        "7\n")

    _test_imported_call_initialized_global(
        "imported_call_initialized_global_float",
        "def h() -> Float64:\n    return 2.5\n\nvar F = h()\n",
        "from xmodint_defn import F\n\ndef main():\n    print(F)\n\nmain()\n",
        "2.5\n")

    # Call-valued RHS shapes the export's text scan does not model. The
    # definer types `var N = g() + 1` as int64_t (a BinOp, not a whole call)
    # and `var N = k()` as char * (k is unannotated, so its return comes from
    # the body). The text scan answered void * and int64_t, so the importer's
    # extern disagreed with the accessor the definer emits in the same unit:
    # "conflicting types for '<mod>__mojo_global_get_N'". The importer must
    # take the definer's own final type.
    _test_imported_call_initialized_global(
        "imported_call_initialized_global_binop",
        "def g():\n    return 7\n\nvar N = g() + 1\n",
        "from xmodint_defn import N\n\ndef main():\n    print(N)\n\nmain()\n",
        "8\n")

    _test_imported_call_initialized_global(
        "imported_call_initialized_global_unannotated_str",
        "def k():\n    return \"a\"\n\nvar N = k()\n",
        "from xmodint_defn import N\n\ndef main():\n    print(N)\n\nmain()\n",
        "a\n")

    # The same disagreement for RHS shapes with no callee at all. The export
    # scan types a non-literal expression `void *` and every container
    # literal `void *`, while `_phase17_value_type` types them `int64_t` /
    # `MojoList *` / `MojoDict *`; measured on this tree, each of these three
    # was a "conflicting types for '<mod>__mojo_global_get_N'" before the
    # importer took the definer's final accessor type. They exercise the
    # BinOp / ListExpr / DictExpr rows of that one table, so a future edit
    # that narrows the fix back to "call shapes" is caught here.
    _test_imported_call_initialized_global(
        "imported_expression_initialized_global_binop",
        "var N = 1 + 2\n",
        "from xmodint_defn import N\n\ndef main():\n    print(N)\n\nmain()\n",
        "3\n")

    _test_imported_call_initialized_global(
        "imported_container_initialized_global_list",
        "var N = [1, 2, 3]\n",
        "from xmodint_defn import N\n\ndef main():\n    print(N[0])\n\nmain()\n",
        "1\n")

    _test_imported_call_initialized_global(
        "imported_container_initialized_global_dict",
        "var N = {\"a\": 4}\n",
        "from xmodint_defn import N\n\ndef main():\n    print(N[\"a\"])\n\nmain()\n",
        "4\n")

    # A FLOAT module-scope `var` imported by name. The defining module declared
    # its global `int` (the VarDecl pre-scan's catch-all arm had no FloatLiteral
    # row) and its initializer `0` (`_extract_init_expr` had no float row), so
    # the accessor came out `int64_t` against the importer's `extern double`:
    # "conflicting types for '<mod>__mojo_global_get_F'", and the value read
    # back as 0 even when the types agreed. Both the bare read and a class
    # attribute initialised from the import must print the float.
    def test_imported_float_global():
        global _PASS, _FAIL, _TIMEOUT
        name = "imported_float_global"
        defn = 'var F = 2.5\n'
        use = ("from xmodattr_defn import F\n"
               "\n"
               "class C():\n"
               "    var fl = F\n"
               "\n"
               "def main():\n"
               "    print(F)\n"
               "    print(C().fl)\n"
               "\n"
               "main()\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodattr_defn.mojo', defn, 'xmodattr_use.mojo', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if out == "2.5\n2.5\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected '2.5\\n2.5\\n', got {out!r}")
            _FAIL += 1

    test_imported_float_global()

    # The same defect from the definer side, no import involved: a module-scope
    # `var F = g()` whose callee returns a float. Every RHS-to-type arm answered
    # `int64_t` for it (the call arms only let pointers through), so the global
    # was a box and `print(F)` read the double's bit pattern as an integer.
    def test_float_global_from_call_same_module():
        global _PASS, _FAIL, _TIMEOUT
        name = "float_global_from_call_same_module"
        src = ("def g():\n"
               "    return 2.5\n"
               "\n"
               "var F = g()\n"
               "\n"
               "def main():\n"
               "    print(F)\n"
               "\n"
               "main()\n")
        try:
            with tempfile.TemporaryDirectory() as wd:
                entry = os.path.join(wd, 'floatcall_same.mojo')
                open(entry, 'w').write(src)
                from gimple_codegen import compile_to_gimple
                c_code = compile_to_gimple(src, do_imports=False, filename=entry)
                c_file = os.path.join(wd, 'floatcall_same.c')
                exe_file = os.path.join(wd, 'floatcall_same.exe')
                open(c_file, 'w').write(c_code)
                runtime_dir = os.path.join(HERE, 'runtime')
                result = subprocess.run(
                    [find_gcc(), '-fgimple', f'-I{runtime_dir}', '-o', exe_file,
                     c_file, os.path.join(runtime_dir, 'fire_runtime.c')],
                    capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
                if result.returncode != 0:
                    raise RuntimeError(f"gcc -fgimple failed: {result.stderr[:300]}")
                out = run_executable_stdout(exe_file)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if out == "2.5\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected '2.5\\n', got {out!r}")
            _FAIL += 1

    test_float_global_from_call_same_module()

    # The `sizeof`/`fnaddr` accessor helpers are file-scope `static`s, and every
    # module's parts land in ONE translation unit, so the sets that decide
    # whether one has already been DEFINED must be shared into every
    # `_compile_imported_module` temp_gen. They were not: each temp_gen
    # started with an empty `_c_helpers_needed` dict AND an empty
    # `_emitted_c_helpers` set, so `_c_helper_def` returned a second
    # definition of a helper the root gen had already emitted, and gcc
    # rejected the closure with `error: redefinition of
    # '_mojo_sizeof_<X>_env'`.
    #
    # Asserted on the GENERATED .ci, not on a built binary: the smallest
    # honest reproducer (two sibling modules with a same-named lifted
    # closure) ALSO collides on the lifted FUNCTION's own name, which is a
    # separate pre-existing defect (see that bug doc's "Related"), so a
    # "does it compile" assertion here would be satisfied by the wrong one of
    # the two being fixed. "Exactly one definition of each accessor" is the
    # property, and it is what sharing buys.
    def test_c_accessor_helpers_emitted_once_across_modules():
        global _PASS, _FAIL, _TIMEOUT
        name = "c_accessor_helpers_emitted_once_across_modules"
        mod = ("def pick(v):\n"
               "    f = lambda x: x + v\n"
               "    return f(1)\n")
        files = {'xhelp_a.py': mod, 'xhelp_b.py': mod,
                 'xhelp_main.py': "import xhelp_a\nimport xhelp_b\n"}
        try:
            with tempfile.TemporaryDirectory() as wd:
                for fn, src in files.items():
                    open(os.path.join(wd, fn), 'w').write(src)
                ep = os.path.join(wd, 'xhelp_main.py')
                from gimple_codegen import compile_to_gimple
                c_code = compile_to_gimple(files['xhelp_main.py'],
                                           do_imports=True, filename=ep)
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        sz = [ln for ln in c_code.splitlines()
              if ln.startswith('static int64_t _mojo_sizeof_')]
        fa = [ln for ln in c_code.splitlines()
              if ln.startswith('static void * _mojo_fnaddr_')]
        # The two modules' lifted closures are now module-qualified
        # (`xhelp_a_pick_lambda_1` / `xhelp_b_pick_lambda_1`), so each has
        # its own accessor pair. The property is unchanged: no accessor NAME
        # is defined twice in the one translation unit.
        names = [ln.split('(')[0] for ln in sz + fa]
        if sz and fa and len(names) == len(set(names)):
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected every sizeof/fnaddr accessor to be "
                  f"defined exactly once across the closure, got "
                  f"{len(sz)} sizeof and {len(fa)} fnaddr: {sz + fa}")
            _FAIL += 1

    test_c_accessor_helpers_emitted_once_across_modules()

    # CODEGEN_same_bare_name_struct_collision_across_modules
    # §4 ("module.Class(...) construction is unresolved on every path"):
    # `mod_a.Dialog("a")` — a struct constructed through its OWNING MODULE
    # object rather than its bare name — lowered to a generic "method call"
    # whose receiver (the module marker) was echoed straight back as the
    # "result", so `x` bound to the module handle and `x.widgetName` raised
    # AttributeError at runtime.
    def test_qualified_module_struct_construction():
        global _PASS, _FAIL, _TIMEOUT
        name = "qualified_module_struct_construction"
        defn = ("class Dialog:\n"
                "    def __init__(self, widgetName):\n"
                "        self.widgetName = widgetName\n")
        use = ("import xmodctor2_defn\n"
               "\n"
               "def main():\n"
               "    x = xmodctor2_defn.Dialog(\"a\")\n"
               "    print(x.widgetName)\n"
               "\n"
               "main()\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodctor2_defn.py', defn, 'xmodctor2_use.py', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if out == "a\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected 'a\\n', got {out!r}")
            _FAIL += 1

    test_qualified_module_struct_construction()

    # the user-iterator next() bug (doc deleted in db724c4d6),
    # the part that is fixable without the type-inference project it is
    # parked on: an iterator struct reached through `from mod import Struct`
    # composes its protocol methods' C names with a hand-written
    # `{Struct}___{method}__` f-string instead of `gen._struct_method_csym`,
    # the tree's ONE composer — so the home-module qualifier was missing and
    # the call went to a symbol nothing defines.
    #
    # The failure mode is worse than a link error. gcc's
    # -Wimplicit-function-declaration fallback types the undeclared call as
    # returning `int`, so `It___iter__(It *)` became an `int` and the `for`
    # lowering assigned that int to an `It *`:
    #
    #   implicit declaration of function 'It___iter__'; did you mean 'itmod_It___iter__'?
    #   assignment to 'It *' from 'int' makes pointer from integer without a cast
    #
    # and `next(obj)`'s `{Struct}___next__` had the identical defect.
    #
    # No CPython comparison here, deliberately: `__has_next__` is a Mojo-only
    # protocol (CPython has no such method and would call `__next__` until it
    # raises), so CPython cannot be the oracle for this fixture — running it
    # loops forever. The expectation is hand-written and the assertion is
    # the built binary's REAL stdout, plus a gcc run that must be clean
    # (pre-fix it does not compile at all).
    def test_cross_module_iterator_struct_protocol_symbols():
        global _PASS, _FAIL, _TIMEOUT
        name = "cross_module_iterator_struct_protocol_symbols"
        defn = ("class It:\n"
                "    def __init__(self):\n"
                "        self.n = 0\n"
                "    def __iter__(self):\n"
                "        return self\n"
                "    def __has_next__(self) -> Bool:\n"
                "        return self.n < 3\n"
                "    def __next__(self) -> Int:\n"
                "        self.n = self.n + 1\n"
                "        return self.n\n"
                "\n"
                "def make() -> It:\n"
                "    return It()\n")
        use = ("from xmoditer_defn import make, It\n"
               "\n"
               "def main():\n"
               "    d = make()\n"
               "    print(next(d))\n"
               "    for x in d:\n"
               "        print(x)\n"
               "    e = It()\n"
               "    print(next(e))\n"
               "\n"
               "main()\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmoditer_defn.py', defn, 'xmoditer_use.py', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        # next(d) -> 1 (n becomes 1); the `for` then yields n=2,3 and stops
        # at __has_next__ (n<3); next(e) on a fresh It -> 1.
        if out == "1\n2\n3\n1\n":
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected '1\\n2\\n3\\n1\\n', got {out!r}")
            _FAIL += 1

    test_cross_module_iterator_struct_protocol_symbols()

    # “An unannotated `__init__` param still types its field `int64_t`” (deleted
    # with that fix): the cross-module constructor evidence above types a PARAM,
    # but the `_xmod_ctor_field_hints` merge applied it to the FIELD whose name
    # MATCHES the param. So a constructor that stores one param in two fields —
    # `self.s = s` and `self.n = s` — typed only `self.s`, and `b.n` read back
    # as a heap address: the same `char *` stored into an `int64_t` slot,
    # silently wrong, exit 0, and ASLR-varying so no value comparison could ever
    # pass. The identical class in ONE module was already right, which is what
    # says the rule (type the param, then every field assigned from it) rather
    # than "cross-module is hard".
    #
    # Both spellings are in one program because the fix is exactly "the second
    # field types like the first", and CPython is run on the same source so the
    # expected text is anchored rather than recorded.
    def _test_cross_module_ctor_param_types_every_field():
        global _PASS, _FAIL, _TIMEOUT
        name = "cross_module_ctor_param_types_every_field"
        defn = ("class Dialog:\n"
                "    def __init__(self, s):\n"
                "        self.s = s\n"
                "        self.n = s\n"
                "\n"
                "class Pair:\n"
                "    def __init__(self, tag):\n"
                "        self.first = tag\n"
                "        self.second = tag\n"
                "        self.of = [tag]\n")
        use = ("import xmodctor3_defn\n"
               "\n"
               "def main():\n"
               "    b = xmodctor3_defn.Dialog(\"hi\")\n"
               "    print(b.s)\n"
               "    print(b.n)\n"
               "    p = xmodctor3_defn.Pair(\"t\")\n"
               "    print(p.first)\n"
               "    print(p.second)\n"
               "    print(len(p.of))\n"
               "\n"
               "main()\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodctor3_defn.py', defn, 'xmodctor3_use.py', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        # `self.of = [tag]` is a list OF the param, not the param: it must stay
        # a list, which is why this asserts its length rather than its contents.
        want = "hi\nhi\nt\nt\n1\n"
        if out == want:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {want!r}, got {out!r}")
            _FAIL += 1
    _test_cross_module_ctor_param_types_every_field()

    # A constructor PARAMETER is not a FIELD. The cross-module constructor
    # evidence above (`_xmod_ctor_field_hints`) records a literal argument's
    # ctype under "<qualifier>::<struct>::<name>", and the defining gen
    # applied that key straight into its own `struct_field_types` — which
    # MINTS the entry when it is not already there. So `def __init__(self,
    # tokens): self.toks = tokens` gave the struct a second field named
    # `tokens`, never assigned by anything, and every generated accessor
    # answered for it: `getattr(obj, 'tokens')` returned that unwritten slot
    # (an empty container, because that is what a container field is
    # initialised to) where CPython raises `AttributeError`. Exit 0, no
    # diagnostic, and a plausible-looking wrong value.
    #
    # The assertion has to be the AttributeError and not the struct text: of
    # the three symptoms (the typedef, the generated getattr, the field dump)
    # only the AttributeError is one a user can observe, and only it
    # distinguishes "the field is absent" from "the field is there and
    # happens to be empty". Every constructor parameter is a candidate, which
    # is why the fixture has two per class.
    def _test_imported_ctor_param_is_not_a_field():
        global _PASS, _FAIL, _TIMEOUT
        name = "imported_ctor_param_is_not_a_field"
        defn = ("class Zorp:\n"
                "    def __init__(self, tokens, more):\n"
                "        self.toks = tokens\n"
                "        self.other = more\n")
        use = ("from xmodctor4_defn import Zorp\n"
               "\n"
               "def main():\n"
               "    z = Zorp([9], [1])\n"
               "    print(z.toks)\n"
               "    print(z.other)\n"
               "    for name in ('tokens', 'more'):\n"
               "        try:\n"
               "            print(getattr(z, name))\n"
               "        except AttributeError:\n"
               "            print('AttributeError')\n"
               "\n"
               "main()\n")
        try:
            out = _compile_two_files_do_imports_and_run(
                'xmodctor4_defn.py', defn, 'xmodctor4_use.py', use)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        want = "[9]\n[1]\nAttributeError\nAttributeError\n"
        if out == want:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {want!r}, got {out!r}")
            _FAIL += 1
    _test_imported_ctor_param_is_not_a_field()
    # CODEGEN_same_bare_name_struct_collision_across_modules:
    # two REAL classes sharing a bare name across two modules. The single
    # string this codegen used as a struct's C identity was the bare
    # `StructDef.name`, so whichever module was processed first owned the
    # field table and the second one's `self.<field>` accesses, field types
    # and `__init__` call sites all resolved against the winner's. The
    # helpers below compile 2 or 3 sibling files with do_imports=True, run
    # the result, AND run the same source under CPython, and require the two
    # stdouts to agree — so every assertion here is anchored to what Python
    # actually answers, never to a value this compiler happens to produce.
    def _compile_n_files_and_run(files: dict, entry: str,
                                 timeout=COMPILE_TIMEOUT_S,
                                 extra_runtime=()):
        """Write `files` ({name: source}), compile `entry` with
        do_imports=True (the single-TU inline path), build with gcc -fgimple,
        run, return (compiled_stdout, cpython_stdout, emitted_c). The emitted
        C is handed back because a compile that SUCCEEDS can still be wrong
        about its own shape, and the string-pool case below is one: what it
        emits more than once is invisible to a zero exit code.

        `extra_runtime` names more runtime translation units to link beside
        `fire_runtime.c` — the coroutine set, for a fixture whose sibling
        module yields. Without it such a program emits calls to
        `___mojo_coro_yield_i` / `___mojo_gen_arg` and fails to LINK, which
        says nothing about the shape under test. Raises on any failure with the
        stage that failed in the message."""
        with tempfile.TemporaryDirectory() as wd:
            for name, src in files.items():
                path = os.path.join(wd, name)
                # `name` may name a module INSIDE a package (`pkg/sub.py`),
                # which is its own test subject and not just a convenience:
                # a flat module name sanitizes to itself, a dotted one does
                # not, so the package shape needs a real subdirectory to
                # reproduce.
                os.makedirs(os.path.dirname(path), exist_ok=True)
                open(path, 'w').write(src)
            ep = os.path.join(wd, entry)
            from gimple_codegen import compile_to_gimple
            c_code = compile_to_gimple(files[entry], do_imports=True,
                                       filename=ep)
            # CPython's own answer for the identical program text, so the
            # expectation is never a hardcoded string this repo chose. Taken
            # INSIDE the `with`, while the source files still exist. A RUN,
            # so `_run_bounded` (CPU-bounded); `timeout` is the gcc COMPILE
            # budget below only.
            cp = _run_bounded([sys.executable, ep], text=True, cwd=wd)
            cp_out = cp.stdout
        with tempfile.NamedTemporaryFile(mode='w', suffix='.c',
                                         delete=False) as f:
            f.write(c_code)
            c_file = f.name
        exe_file = c_file.replace('.c', '.exe')
        try:
            runtime_dir = os.path.join(HERE, 'runtime')
            result = subprocess.run(
                [find_gcc(), '-fgimple', f'-I{runtime_dir}', '-o', exe_file,
                 c_file, os.path.join(runtime_dir, 'fire_runtime.c')]
                + list(extra_runtime),
                capture_output=True, text=True, timeout=timeout)
            if result.returncode != 0:
                raise RuntimeError(f"gcc -fgimple failed: {result.stderr[:400]}")
            return run_executable_stdout(exe_file), cp_out, c_code
        finally:
            for p in (c_file, exe_file):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def _check_agrees_with_cpython(name, files, entry,
                                   timeout=COMPILE_TIMEOUT_S):
        """Run `files` both ways; PASS only if compiled == CPython."""
        global _PASS, _FAIL, _TIMEOUT
        try:
            got, want, _c = _compile_n_files_and_run(files, entry, timeout)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if got == want:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: compiled {got!r} != CPython {want!r}")
            _FAIL += 1

    # A comprehension's `for` target is a NEW binding in the comprehension's own
    # scope, so it cannot reuse the enclosing function's C variable for that
    # name. Every comprehension whose iterable lowers to a `MojoList *` goes
    # through `_compr_list_loop` (whatever its result kind), and that was the
    # one comprehension loop helper NOT passing `_declare_var(..., force=True)`
    # — so the `char *` element was routed through an `(int64_t)` temp into the
    # existing `struct Tok *` variable and gcc refused the whole program:
    #
    #   u.py:10:5: error: assignment to 'Tok *' from 'int64_t' makes pointer
    #   from integer without a cast [-Wint-conversion]
    #
    # This was filed as a doc whose own next step was "reduce to a user-level
    # reproducer", having failed to find one: its negative results (a struct
    # VALUE local, an int64_t local, a `MojoList *` local, a `String` local, a
    # dict local) all came out correct and the shape was reported as narrower
    # than "shadows a struct pointer". It is not: this is that reproducer, six
    # lines of plain Python, because a `class` lowers to a struct and so the
    # fixture is something CPython can run and be the oracle for. Neither the
    # loop-assigned local nor the `if`-nested `return` in the original report
    # is needed. Both the compile and the values are asserted: the helper
    # raises on a gcc failure, so before the fix this case failed at the
    # compile and not on an answer.
    #
    # The second row is the same fix's other half. A comprehension's target
    # does not outlive the comprehension, so the enclosing binding has to come
    # back — `a = [t for t in names]` followed by `print(t.k)` must read the
    # OUTER `t`, not the comprehension's last element. It is printed rather
    # than returned on purpose: a heterogeneous list bound from a call result
    # reads its elements back through the wrong accessor, which is its own
    # filed bug (CODEGEN_list_element_read_defaults_to_str_across_a_call)
    # and would otherwise be what made this case red.
    _check_agrees_with_cpython("comprehension_target_shadows_struct_local", {
        'compr_shadow.py': "class Tok:\n"
                           "    def __init__(self, k):\n"
                           "        self.k = k\n"
                           "\n"
                           "def peek(i):\n"
                           "    return Tok(i)\n"
                           "\n"
                           "def f(names):\n"
                           "    t = peek(0)\n"
                           "    return [t for t in names]\n"
                           "\n"
                           "def g(names):\n"
                           "    t = peek(3)\n"
                           "    a = [t for t in names]\n"
                           "    print(t.k)\n"
                           "    return a\n"
                           "\n"
                           "def main():\n"
                           "    r = f(['aa', 'bb'])\n"
                           "    print(r[0])\n"
                           "    print(r[1])\n"
                           "    s = g(['cc'])\n"
                           "    print(s[0])\n"
                           "main()\n",
    }, 'compr_shadow.py')

    # The tuple-target half of the same comprehension target: `[(a, b) for a,
    # b in pairs]` binds BOTH names, so both must be their own bindings (and
    # both must come back afterwards). A `char *` slot against an enclosing
    # struct-pointer slot of the same name was the same int64_t-into-pointer
    # refusal as the single-target row.
    _check_agrees_with_cpython("comprehension_tuple_target_shadows_struct_local", {
        'compr_shadow2.py': "class Tok:\n"
                            "    def __init__(self, k):\n"
                            "        self.k = k\n"
                            "\n"
                            "def f(names):\n"
                            "    a = Tok(7)\n"
                            "    b = Tok(8)\n"
                            "    return [a for a, b in names]\n"
                            "\n"
                            "def main():\n"
                            "    r = f([['p', 'q'], ['r', 's']])\n"
                            "    print(r[0])\n"
                            "    print(r[1])\n"
                            "main()\n",
    }, 'compr_shadow2.py')

    # An imported module's string-literal pool. Its doc
    # (`CODEGEN_inline_import_string_pool_name_collision`) is FIXED and DELETED,
    # so this comment is the record of what it reported and what is actually
    # there.
    #
    # It reported a gcc `redefinition of 'char* _slit_10000'` from an inline
    # compile of a package whose sibling yields strings. Re-measured on this
    # tree, that cannot happen, for two independent reasons: the pool is SHARED
    # across every gen in the closure (`temp_gen._str_pool = gen._str_pool` in
    # `_compile_imported_module`), so two modules cannot mint the same `_slit_N`,
    # and only the ROOT emits definitions, so there is one of those per name at
    # most. And the shape the doc quoted — `static char * x;` at file scope
    # followed by `static char * x = "...";` — is a tentative definition
    # followed by the real one, which C allows (checked: `gcc -c` on exactly
    # that file, and on the definition-first order too).
    #
    # What IS there, and was the doc's step 1 half right about, is that every
    # imported module emits a pool block of its own in the DECLARATION form
    # listing the WHOLE shared pool — so each module re-declared every name
    # interned before it, one redundant line per name per module, quadratic in
    # the imported-module count, in every `.ci` this backend writes. Legal C,
    # invisible to any exit code, and dropped now: `GimpleGen._str_pool_declared`
    # is shared the way `_regex_progs_defined` already is (the same job for the
    # same reason), so a name is declared once per translation unit.
    #
    # Two assertions, because they are different claims. The emitted C must
    # declare each pool name exactly once, whatever the module count — and the
    # program must still print what CPython prints for the identical text, which
    # is the part that would catch a filter that dropped a declaration some
    # module's code needed (`gcc` would say so, but only for the modules this
    # fixture happens to reach).
    #
    # The fixture is the doc's own program — a string-yielding sibling consumed
    # with `next()` and then a `for`, the shape its next step asked a
    # regression for — plus two more string-bearing siblings, so the pool is
    # large enough for the duplication to be unmissable (before the fix this
    # program emitted 13 names' worth of duplicate declarations).
    _RUNTIME_DIR = os.path.join(HERE, 'runtime')

    def _check_string_pool_declared_once(name, files, entry,
                                         timeout=COMPILE_TIMEOUT_S):
        global _PASS, _FAIL, _TIMEOUT
        # The fixture's sibling is a generator, so the image needs the
        # coroutine runtime; `test_gimple_generator_runner.py` names the set
        # (fire_coro.c / fire_coro_gen.c / fire_async_sched.c and the
        # stack-switch context, which is an assembly file on arm64 and C
        # elsewhere).
        _coro_ctx = os.path.join(
            _RUNTIME_DIR, 'fire_coro_ctx_aarch64.S'
            if platform.machine().lower() in ('arm64', 'aarch64')
            else 'fire_coro_ctx_generic.c')
        extra_runtime = [os.path.join(_RUNTIME_DIR, f) for f in
                         ('fire_coro.c', 'fire_coro_gen.c', 'fire_async_sched.c')]
        extra_runtime.append(_coro_ctx)
        try:
            got, want, c_code = _compile_n_files_and_run(files, entry, timeout,
                                                          extra_runtime)
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        decls = re.findall(r'^static char \* (_slit_\d+);', c_code, re.M)
        repeated = sorted({d for d in decls if decls.count(d) > 1})
        if repeated:
            print(f"FAIL  {name}: the emitted C declares {len(repeated)} pool "
                  f"name(s) more than once ({repeated[:6]}…) — each imported "
                  f"module emitted a declaration block for the whole shared "
                  f"pool")
            _FAIL += 1
            return
        if got != want:
            print(f"FAIL  {name}: compiled {got!r} != CPython {want!r}")
            _FAIL += 1
            return
        print(f"PASS  {name}  ({len(set(decls))} pool names, each declared "
              f"once)")
        _PASS += 1

    #
    # Every parameter here is ANNOTATED, and that is not decoration: an
    # unannotated parameter of an IMPORTED function used to be typed from its
    # call sites, and a module-qualified call site was invisible to the pass
    # that collects them, so such a parameter fell back to `int64_t` and
    # `len(x)` on it read a list header. The module-qualified-collector half of
    # that defect is fixed, so this fixture pins the annotation spelling it
    # kept as the cross-module shape. This test is about the shape of the
    # emitted C; a second defect must not be what makes it red.
    _check_string_pool_declared_once("imported_string_pool_declared_once", {
        'slitpool_rows.py': "def keep(line: str) -> str:\n"
                            "    return line.partition('#')[0]\n",
        'slitpool_words.py': "NAMES = ['alpha', 'beta', 'gamma', 'delta']\n"
                             "def shout(word: str) -> str:\n"
                             "    return word.upper() + '!'\n",
        'slitpool_gaps.py': "SEPS = (',', ';', '\\t')\n"
                            "def width(text: str) -> int:\n"
                            "    return len(text) * 2\n",
        'slitpool_main.py': "import slitpool_rows\n"
                            "import slitpool_words\n"
                            "import slitpool_gaps\n"
                            "def main():\n"
                            "    print(slitpool_rows.keep('a  # x'))\n"
                            "    print(slitpool_words.shout(slitpool_words.NAMES[2]))\n"
                            "    print(slitpool_gaps.width(slitpool_gaps.SEPS[1]))\n"
                            "    for name in slitpool_words.NAMES:\n"
                            "        print(name)\n"
                            "main()\n",
    }, 'slitpool_main.py')

    # The two shapes the bug doc calls out as the LIVE residues, both
    # re-measured on this tree before the fix: (a) a `str` field sharing a
    # NAME with the winner's `int64_t` field was stored as a raw pointer
    # into the winner's int slot, so reading it back printed a heap address
    # (ASLR-varying, exit 0, no diagnostic) where CPython printed the
    # string; (b) a 0-arg `mod_b.Dialog()` called the winner's 1-arg
    # `__init__`, a hard gcc "too few arguments" compile error.
    _check_agrees_with_cpython("same_bare_name_struct_shared_field_cname", {
        'colln_mod_a.py': "class Dialog:\n"
                          "    def __init__(self, n):\n"
                          "        self.n = n\n",
        'colln_mod_b.py': "class Dialog:\n"
                          "    def __init__(self, unused):\n"
                          "        self.n = 'hello'\n",
        'colln_main.py': "import colln_mod_a, colln_mod_b\n"
                         "def main():\n"
                         "    a = colln_mod_a.Dialog(5)\n"
                         "    b = colln_mod_b.Dialog(0)\n"
                         "    print(a.n)\n"
                         "    print(b.n)\n"
                         "main()\n",
    }, 'colln_main.py')

    _check_agrees_with_cpython("same_bare_name_struct_ctor_arity", {
        'colln2_mod_a.py': "class Dialog:\n"
                           "    def __init__(self, n):\n"
                           "        self.n = n\n",
        'colln2_mod_b.py': "class Dialog:\n"
                           "    def __init__(self):\n"
                           "        self.n = 'hello'\n",
        'colln2_main.py': "import colln2_mod_a, colln2_mod_b\n"
                          "def main():\n"
                          "    a = colln2_mod_a.Dialog(5)\n"
                          "    b = colln2_mod_b.Dialog()\n"
                          "    print(a.n)\n"
                          "    print(b.n)\n"
                          "main()\n",
    }, 'colln2_main.py')

    # The doc's §3 shape: the two classes share NO field name, so before the
    # fix the loser's access degraded to a runtime AttributeError rather
    # than a wrong value. Method dispatch has to reach the right class too:
    # both `show` methods are same-named, and the loser's call site used to
    # resolve to the winner's body.
    _check_agrees_with_cpython("same_bare_name_struct_methods_and_fields", {
        'colln3_mod_a.py': "class Dialog:\n"
                           "    def __init__(self, widgetName: str):\n"
                           "        self.widgetName = widgetName\n"
                           "    def show(self):\n"
                           "        return self.widgetName\n",
        'colln3_mod_b.py': "class Dialog:\n"
                           "    def __init__(self, result: str):\n"
                           "        self.result = result\n"
                           "    def show(self):\n"
                           "        return self.result\n",
        'colln3_main.py': "import colln3_mod_a, colln3_mod_b\n"
                          "def main():\n"
                          "    x = colln3_mod_a.Dialog('a')\n"
                          "    y = colln3_mod_b.Dialog('b')\n"
                          "    print(x.widgetName)\n"
                          "    print(y.result)\n"
                          "    print(x.show())\n"
                          "    print(y.show())\n"
                          "main()\n",
    }, 'colln3_main.py')

    # A submodule that FAILS to compile must not leave its per-translation-unit
    # "already emitted this" marks behind. `_compile_imported_module` inlines a
    # module's whole subtree into the ONE generated translation unit, so every
    # `static char * _slit_N;` forward declaration, `_mojo_sizeof_*`/`_mojo_fnaddr_*`
    # helper, compiled-regex table, list-marshalling pair, type-name singleton and
    # "unavailable in compiled mode" stub lives in the FAILING module's own text —
    # which the except handler throws away whole. The marks used to survive it, so
    # every LATER module computed "already declared", emitted nothing, and gcc
    # rejected the surviving reference sites: `error: '_slit_10000' undeclared
    # (first use in this function)`.
    #
    # The nesting is what makes it reachable from a module's OWN code: a module's
    # own string-pool block is appended near the very END of gen_module_impl, so a
    # module can only leave a stale mark for a NESTED module that compiled
    # successfully first. Hence `badmod` -> `innermod` (succeeds, emits the
    # declaration) -> `badmod` itself raises, and `goodmod` — a sibling that
    # survives and uses the same literal — is the one that dies.
    #
    # `next(it)` on an unannotated parameter is the refusal that makes `badmod`
    # fail: it has no lowering at all (`emit_calls.py`'s own diagnostic, which
    # refuses rather than emit a call to a symbol that does not exist), so it
    # raises even under the `relaxed_imports=True` every imported module is
    # compiled with, and takes the rollback path this asserts on. CPython runs
    # the identical text fine (`pick` is never called), which is what makes the
    # compiled-vs-CPython comparison below a real expectation rather than a
    # hardcoded string.
    _check_agrees_with_cpython("failed_submodule_rollback_string_pool_marks", {
        'rb_inner.py': "def show():\n"
                       "    print('rb_shared_literal')\n",
        'rb_bad.py': "import rb_inner\n"
                     "def pick(it):\n"
                     "    return next(it)\n"
                     "def go():\n"
                     "    return rb_inner.show()\n",
        'rb_good.py': "def shout():\n"
                      "    print('rb_shared_literal')\n",
        'rb_main.py': "import rb_bad\n"
                      "import rb_good\n"
                      "def main():\n"
                      "    rb_good.shout()\n"
                      "main()\n",
    }, 'rb_main.py')

    # A CPython source checkout's `Lib/` is a SIBLING of `Tools/`, not an
    # ancestor, so the inline importer's bounded upward walk from a
    # `Tools/<tool>/x.py` entry file can never arrive there and every CPython
    # `Lib/` import used to degrade to a receiver stub with the source tree
    # sitting right there on disk (bugs/
    # COMPILE_FAIL_cpython_lib_is_invisible_outside_it). The layout below is
    # a real one — `<root>/Lib/os.py` is what marks the root as a checkout, and
    # `<root>/Tools/probe/entry.py` is the entry — and the expectation is
    # CPython's own, run with `Lib` on its `PYTHONPATH` (which is how the
    # interpreter finds it), so a stub or a silently-empty result fails rather
    # than merely compiling.
    #
    # `_compile_n_files_and_run` cannot express this shape: it writes every
    # fixture flat into one directory and runs CPython with that directory as
    # cwd, which would make `libmod` a plain sibling and prove nothing. So this
    # one gets its own helper, and the only difference from the shared one is
    # the nested layout and the interpreter's `PYTHONPATH`.
    def _compile_cpython_checkout_and_run(root, entry_relpath,
                                          timeout=COMPILE_TIMEOUT_S):
        entry = os.path.join(root, entry_relpath)
        from gimple_codegen import compile_to_gimple
        c_code = compile_to_gimple(open(entry).read(), do_imports=True,
                                   filename=entry)
        cp_env = dict(os.environ)
        cp_env['PYTHONPATH'] = os.path.join(root, 'Lib')
        # The CPython reference run is a RUN (CPU-bounded, `_run_bounded`);
        # `timeout` is now only the gcc COMPILE budget below, which is why
        # its default is COMPILE_TIMEOUT_S and not a literal.
        cp = _run_bounded([sys.executable, entry], text=True, env=cp_env)
        with tempfile.NamedTemporaryFile(mode='w', suffix='.c',
                                         delete=False) as f:
            f.write(c_code)
            c_file = f.name
        exe_file = c_file.replace('.c', '.exe')
        try:
            runtime_dir = os.path.join(HERE, 'runtime')
            result = subprocess.run(
                [find_gcc(), '-fgimple', f'-I{runtime_dir}', '-o', exe_file,
                 c_file, os.path.join(runtime_dir, 'fire_runtime.c')],
                capture_output=True, text=True, timeout=timeout)
            if result.returncode != 0:
                raise RuntimeError(f"gcc -fgimple failed: {result.stderr[:400]}")
            return run_executable_stdout(exe_file), cp.stdout
        finally:
            for p in (c_file, exe_file):
                try:
                    os.unlink(p)
                except OSError:
                    pass

    def _check_cpython_lib_is_visible(name, lib_mod_src, entry_src):
        global _PASS, _FAIL, _TIMEOUT
        try:
            with tempfile.TemporaryDirectory() as wd:
                root = os.path.join(wd, 'cpy')
                os.makedirs(os.path.join(root, 'Lib'))
                os.makedirs(os.path.join(root, 'Tools', 'probe'))
                # The marker `cpython_lib_root` recognises. Contents irrelevant:
                # only its EXISTENCE is the contract, which is why a real
                # checkout's `os.py` (a top-level module every CPython `Lib/`
                # has, and not something an ordinary project directory
                # contains) is a sound thing to test for.
                open(os.path.join(root, 'Lib', 'os.py'), 'w').write("# marker\n")
                open(os.path.join(root, 'Lib', 'libmod.py'), 'w').write(lib_mod_src)
                open(os.path.join(root, 'Tools', 'probe', 'entry.py'),
                     'w').write(entry_src)
                got, want = _compile_cpython_checkout_and_run(
                    root, os.path.join('Tools', 'probe', 'entry.py'))
        except subprocess.TimeoutExpired as e:
            print(f"TIMEOUT {name}: {e}")
            _TIMEOUT += 1
            return
        except Exception as e:
            print(f"FAIL  {name}: {e}")
            _FAIL += 1
            return
        if got == want:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: compiled {got!r} != CPython {want!r}")
            _FAIL += 1

    _check_cpython_lib_is_visible(
        "cpython_checkout_lib_is_visible_from_a_tools_entry",
        "VALUE = 40\n"
        "\n"
        "def bump():\n"
        "    return VALUE + 2\n",
        "import libmod\n"
        "\n"
        "def main():\n"
        "    print(libmod.bump())\n"
        "\n"
        "main()\n")

    # A `from mod import name` binding, not just a module-qualified call: the
    # two go through different resolution paths in the inline importer
    # (`_gen_stmt_FromImportStmt` consults `_submodule_source_path`, which
    # reuses `_module_candidate_paths` rather than re-implementing it), so
    # fixing only the qualified-call spelling would leave the binding one
    # unresolved and still stubbed.
    _check_cpython_lib_is_visible(
        "cpython_checkout_lib_from_import_binds_the_real_module",
        "def twice(n):\n"
        "    return n * 2\n",
        "from libmod import twice\n"
        "\n"
        "def main():\n"
        "    print(twice(21))\n"
        "\n"
        "main()\n")

    # A `from mod import Dialog as X` binding must not change which class a
    # module-qualified construction picks, and the two classes must stay
    # independent when BOTH are constructed in one program (the shape where
    # a single shared field table is most visible).
    _check_agrees_with_cpython("same_bare_name_struct_from_import_alias", {
        'colln4_mod_a.py': "class Dialog:\n"
                           "    def __init__(self, n):\n"
                           "        self.n = n\n",
        'colln4_mod_b.py': "class Dialog:\n"
                           "    def __init__(self, s: str):\n"
                           "        self.s = s\n"
                           "        self.n = 42\n",
        'colln4_main.py': "from colln4_mod_a import Dialog\n"
                          "import colln4_mod_b\n"
                          "def main():\n"
                          "    a = Dialog(3)\n"
                          "    b = colln4_mod_b.Dialog('hi')\n"
                          "    print(a.n)\n"
                          "    print(b.s)\n"
                          "    print(b.n)\n"
                          "main()\n",
    }, 'colln4_main.py')

    # The four shapes above all use FLAT module names. A class inside a
    # PACKAGE has a dotted home (`pkg.dia_b`), and that is where the
    # collision pass was still broken: `_struct_cname_by_home` was written
    # under the raw home and read under the sanitized one, so every lookup
    # missed, fell back to the WINNER's bare name, and the loser's field
    # reads raised a runtime `AttributeError` instead of printing the value.
    # Measured before the fix on exactly this file set: compiled
    # `'5\n'` + `AttributeError: s` (exit 1), CPython `'5\nhi\n42\n'`.
    # Note the two spellings are IDENTICAL for a flat module, which is why
    # none of the four cases above could see it.
    _check_agrees_with_cpython("same_bare_name_struct_in_a_package", {
        'colln5pkg/__init__.py': "",
        'colln5pkg/dia_a.py': "class Dialog:\n"
                              "    def __init__(self, n):\n"
                              "        self.n = n\n",
        'colln5pkg/dia_b.py': "class Dialog:\n"
                              "    def __init__(self, s: str):\n"
                              "        self.s = s\n"
                              "        self.n = 42\n",
        'colln5_main.py': "from colln5pkg import dia_a\n"
                          "from colln5pkg import dia_b\n"
                          "def main():\n"
                          "    a = dia_a.Dialog(5)\n"
                          "    b = dia_b.Dialog('hi')\n"
                          "    print(a.n)\n"
                          "    print(b.s)\n"
                          "    print(b.n)\n"
                          "main()\n",
    }, 'colln5_main.py')

    # An IMPORTED class's `__init__` PARAMETER names must not become struct
    # FIELDS. `_xmod_ctor_field_hints` records what a foreign call site
    # proves about a constructor argument and the defining temp_gen writes it
    # straight into `struct_field_types[<struct>][<key>]` — and the key used to
    # be the PARAMETER's name, so a parameter the class never assigns to a
    # field of that name became a field, and the generated
    # `_mojo_getattr_Parser` answered for it. `getattr(p, 'tokens')` then
    # returned the never-written slot and printed `[]` where CPython raises
    # `AttributeError`: a plausible-looking wrong value rather than an error,
    # exit 0. The field is now derived from the `self.<f> = <param>`
    # assignment, which is the shape the literal evidence is actually proof
    # about.
    #
    # Asserted as the `AttributeError` (the only user-observable half of the
    # three symptoms, and the one that distinguishes "the field is absent"
    # from "the field exists and happens to be empty"), with the real field
    # read in the same program so the fix cannot be "declare no fields at
    # all", and with a second parameter the constructor stores NOWHERE so the
    # fix cannot be "declare one field per parameter, correctly typed".
    _check_agrees_with_cpython("imported_class_ctor_params_are_not_fields", {
        'cparam_def.py': "class Parser:\n"
                         "    def __init__(self, tokens, extra):\n"
                         "        self.toks = tokens\n",
        'cparam_main.py': "from cparam_def import Parser\n"
                          "p = Parser([9], 'ignored')\n"
                          "try:\n"
                          "    print(getattr(p, 'tokens'))\n"
                          "except AttributeError:\n"
                          "    print('AttributeError')\n"
                          "try:\n"
                          "    print(getattr(p, 'extra'))\n"
                          "except AttributeError:\n"
                          "    print('AttributeError')\n"
                          "print(p.toks)\n",
    }, 'cparam_main.py')

    # …and the case the table EXISTS for, so the fix cannot be "drop the
    # hints": the field still takes its type from the FOREIGN call site's
    # literal. The value is the assertion — an `int64_t` field would print the
    # pointer's own bits and an untyped `char *` would be a `strlen` of a small
    # integer — and the guard is on the FIELD name being one the struct
    # declares, so a same-named field has to keep working.
    #
    # The RENAMED spelling (`def __init__(self, payload): self.body = payload`)
    # is the case where the parameter's name is not the field's name. It used
    # to leave the field `int64_t` because the hint was keyed on the parameter
    # name and nothing mapped it to the field; the producer now records the
    # `(param -> [field])` map from the defining `__init__` and keys the hint on
    # the FIELD, so the field is typed. Pinned below by
    # `imported_class_ctor_renamed_field_still_types` (bare binding, no sibling
    # `import` — the spelling that was wrong) and by
    # `imported_class_ctor_hints_survive_an_alias` (the aliased route).
    _check_agrees_with_cpython("imported_class_ctor_literal_still_types_the_field", {
        'cparam2_def.py': "class Box:\n"
                          "    def __init__(self, name):\n"
                          "        self.name = name\n"
                          "    def show(self):\n"
                          "        return self.name\n",
        'cparam2_main.py': "from cparam2_def import Box\n"
                           "print(Box('hello').show())\n"
                           "print(Box('there').show())\n",
    }, 'cparam2_main.py')

    _check_agrees_with_cpython("imported_class_ctor_renamed_field_still_types", {
        'cparam4_def.py': "class Box:\n"
                          "    def __init__(self, payload):\n"
                          "        self.body = payload\n"
                          "    def show(self):\n"
                          "        return self.body\n",
        'cparam4_main.py': "from cparam4_def import Box\n"
                           "print(Box('hello').show())\n",
    }, 'cparam4_main.py')

    # …through the ALIASED and MODULE-QUALIFIED spellings, which resolve the
    # defining module by a different route (`_find_symbol_home_module`) and
    # would keep the old key if the fix only landed on the direct one.
    _check_agrees_with_cpython("imported_class_ctor_hints_survive_an_alias", {
        'cparam3_def.py': "class Box:\n"
                          "    def __init__(self, payload):\n"
                          "        self.body = payload\n"
                          "    def show(self):\n"
                          "        return self.body\n",
        'cparam3_main.py': "from cparam3_def import Box as B\n"
                           "import cparam3_def\n"
                           "print(B('hi').show())\n"
                           "print(cparam3_def.Box('there').show())\n",
    }, 'cparam3_main.py')

    # `from b import K` at MODULE level, with `K` read from a function body
    # in the importing module: the value is b's, so the read is
    # `_b_globals.K`, and before the fix it was `_root_globals.K` — a field
    # the importing module's own `<module>_toplev` never declares, so gcc
    # refused the whole program ("'struct _root_toplev' has no member named
    # 'K'"). The self-host closure had 26 such names across 15 modules (one
    # of the two `<module>_toplevel` families fixed in 6b7241c5); the
    # qualified `b.K` spelling of the same value was already correct, so this
    # is the bare-name half of that pair.
    _check_agrees_with_cpython("imported_module_constant_reads_the_owners_field", {
        'fgi_b.py': "K = 'abc'\n\ndef f():\n    return 1\n",
        'fgi_a.py': "from fgi_b import K\n\ndef main():\n    print(K)\nmain()\n",
    }, 'fgi_a.py')

    # A container global crosses the boundary the same way, and the read has
    # to take its ELEMENT type from the owner's field triple rather than from
    # the importing module's own (empty) overlay — a bare int64_t address for
    # the list when it did not.
    _check_agrees_with_cpython("imported_module_list_constant_keeps_its_elements", {
        'fgj_b.py': "L = [1, 2, 3]\n",
        'fgj_a.py': "from fgj_b import L\n\ndef main():\n    print(L)\n    print(len(L))\nmain()\n",
    }, 'fgj_a.py')

    # `from b import N as J`: the LOCAL spelling is `J` and the owner's FIELD
    # is still `N`, so both halves of the binding have to be tracked — a
    # single "local name == field name" shortcut answers here.
    _check_agrees_with_cpython("imported_module_constant_alias_reads_the_owners_field", {
        'fgk_b.py': "N = 7\n",
        'fgk_a.py': "from fgk_b import N as J\n\ndef main():\n    print(J)\nmain()\n",
    }, 'fgk_a.py')

    # A parameter whose ONLY use is to be forwarded takes the callee's container
    # kind, not a guess from its own name. `_infer_param_types` reads a parameter
    # type from how the body USES it, and a pure forwarder has no use — so the
    # name-based container guess ran, and it guessed a KIND it has no evidence
    # for: `void middle (MojoList * d)` where `MojoDict *` was meant. The wrong
    # pointer survives the C compiler silently and `leaf` reads a `DictSlot` out
    # of a `MojoList` header and answers `None` where CPython answers `1`.
    #
    # FOUR shapes, and each is a different thing that had to be true:
    #
    #  * `fwd_callee_first` / `fwd_forwarder_first` — the SAME program with the
    #    two definitions in either order. It printed `1` in one order and `None`
    #    in the other before the fix, for no reason anyone designed (the callee's
    #    conclusion has to be in place when the forwarder's is read), which is
    #    exactly what makes this bug survivable: a test written in the lucky
    #    order passes and the unlucky one never runs.
    #  * `fwd_forward_as_a_statement` — `leaf(d)` with no `return`, so it is
    #    not return-type inference but the parameter's own type.
    #  * `fwd_two_hop_chain` — `mid1 -> mid2 -> leaf`. Two hops needs TWO extra
    #    rounds of the dict-value collection, and it did exactly one; see
    #    `_gmi_apply_forwarded_param_evidence` and the fixpoint beside it.
    test_gimple_matches_cpython("fwd_forwarder_before_callee", """\
def leaf(d):
    print(d["x"])

def middle(d):
    return leaf(d)

def main():
    middle({"x": "1"})
    return 0
main()
""")
    test_gimple_matches_cpython("fwd_callee_before_forwarder", """\
def middle(d):
    return leaf(d)

def leaf(d):
    print(d["x"])

def main():
    middle({"x": "1"})
    return 0
main()
""")
    test_gimple_matches_cpython("fwd_forward_as_a_statement", """\
def leaf(d):
    print(d["x"])

def middle(d):
    leaf(d)

def main():
    middle({"x": "1"})
    return 0
main()
""")
    test_gimple_matches_cpython("fwd_two_hop_chain", """\
def leaf(d):
    print(d["x"])

def mid2(d):
    return leaf(d)

def mid1(d):
    return mid2(d)

def main():
    mid1({"x": "1"})
    return 0
main()
""")

    # The two rows that must NOT be re-routed, i.e. the gates
    # `_gmi_scan_imported_global_homes` exists to enforce. A module-level
    # `N = ...` rebinds the name in THIS module's namespace (Python
    # semantics), so the bare read afterwards is this module's own field; and
    # a function-local `N` shadows the import outright. Both printed the
    # imported side's value when the routing was unconditional.
    _check_agrees_with_cpython("own_module_global_beats_the_imported_homonym", {
        'fgl_b.py': "N = 'b-side'\n",
        'fgl_a.py': "from fgl_b import N\nN = 'a-side'\n\ndef main():\n    print(N)\nmain()\n",
    }, 'fgl_a.py')
    _check_agrees_with_cpython("local_beats_the_imported_module_global", {
        'fgm_b.py': "N = 'b-side'\n",
        'fgm_a.py': "from fgm_b import N\n\ndef main():\n    N = 'local'\n    print(N)\nmain()\n",
    }, 'fgm_a.py')

    # A container-of-struct literal in an IMPORTED module. The per-struct
    # element-repr shims (`_mojo_elem_repr_P`) and the `void *` aliases of
    # them are declared in the ROOT module's reflection block, which
    # `gen_module_impl` splices in AFTER the imported modules' code — so this
    # list's `mojo_list_set_elem_repr(t, _mojo_elem_repr_P)` used to name a
    # function that was not yet declared. gcc's `__GIMPLE` parser cannot
    # convert a function designator to `void *` by any means at all (a bare
    # assignment is "non-trivial conversion in 'function_decl'", a C-style
    # cast is "invalid operand in unary operation"), so 59 such calls across
    # the self-host closure took out the functions containing them. Same
    # family as the from-import rows above, in the same emission area, and
    # only visible in a multi-module closure — a single-TU program declares
    # and defines the shim in one block and never sees it.
    _check_agrees_with_cpython("imported_module_list_of_structs_reprs_them", {
        'fgn_b.py': "class P:\n"
                    "    def __init__(self, x):\n"
                    "        self.x = x\n"
                    "    def __repr__(self):\n"
                    "        return 'P<' + self.x + '>'\n"
                    "def make():\n"
                    "    return [P('a'), P('b')]\n",
        'fgn_a.py': "import fgn_b\n\ndef main():\n    print(fgn_b.make())\nmain()\n",
    }, 'fgn_a.py')

    # “`f"{a_list}"` and `str(a_list)` print the container's raw header bytes”: f"{container}"
    # and str(container) read the container's raw header bytes as a C
    # string (`_stringify_value` had no container branch at all, unlike
    # `print`'s dispatch, which was already correct for the same values).
    test_gimple_stdout("gimple_fstring_and_str_of_containers", """\
l = [1, 2, 3]
print(f"{l}")
print(str(l))
s = {1, 2}
print(f"{s}")
d = {'a': 1}
print(str(d))
""", "[1, 2, 3]\n[1, 2, 3]\n{1, 2}\n{'a': 1}\n")

    # A user class named `Parser`, imported across a module boundary. `Parser`
    # is a struct name this compiler hardcodes for its OWN parser
    # (`fire_compiler.Parser`: `_tok` / `_pos` / `_filename` /
    # `_pending_decs` / `_known_traits`), and the hardcoding used to be
    # unconditional — so a user's `Parser` was MERGED into that layout and
    # every one of its methods resolved against `fire_compiler.Parser`, whose
    # `__init__` has a different signature. The generated struct was:
    #
    #   typedef struct Parser { ... _tok; _pos; _filename; _pending_decs;
    #                                 _known_traits; struct Parser * toks; }
    # and the call sites referenced `fire_compiler_Parser_peek`, which
    # nothing defined.
    #
    # Both halves are asserted by RUNNING rather than by inspecting the C,
    # because the merge's symptom is a wrong-offset field read, which prints a
    # plausible wrong value rather than failing: this program's `p.toks[1]`
    # reads offset 6 of a 5-field struct. The re-export variant below covers
    # the harder disambiguation (the class crosses TWO module boundaries, via
    # a base class, so neither the defining module's name nor the importing
    # module's is enough).
    _check_agrees_with_cpython("user_struct_named_parser_survives_the_selfhost_name", {
        'pcol_def.py': "class Parser:\n"
                       "    def __init__(self, tokens):\n"
                       "        self.toks = tokens\n"
                       "    def peek(self):\n"
                       "        return self.toks[0]\n",
        'pcol_main.py': "from pcol_def import Parser\n"
                        "def use(src):\n"
                        "    psr = Parser(src)\n"
                        "    if not psr.peek():\n"
                        "        return None\n"
                        "    return psr\n"
                        "p = use([1, 2])\n"
                        "print(p.peek())\n"
                        "print(p.toks[1])\n",
    }, 'pcol_main.py')

    # Same name, but the class is RE-EXPORTED through a third module and
    # inherits from a base class defined in a fourth — the real instance's
    # shape (`Cases/cases_generator/parsing.py`'s `class Parser(PLexer)`,
    # re-exported by `parser.py`). Three modules and four hops, so a
    # qualifier resolved from either end alone gets it wrong.
    _check_agrees_with_cpython("user_struct_named_parser_survives_a_re_export_and_a_base", {
        'pcol_base.py': "class PLexer:\n"
                        "    def __init__(self, t):\n"
                        "        self.t = t\n",
        'pcol_parsing.py': "from pcol_base import PLexer\n"
                           "class Parser(PLexer):\n"
                           "    def peek(self):\n"
                           "        return self.t[0]\n",
        'pcol_facing.py': "from pcol_parsing import Parser\n",
        'pcol_main.py': "from pcol_facing import Parser\n"
                        "p = Parser([5, 6])\n"
                        "print(p.peek())\n"
                        "print(p.t[1])\n",
    }, 'pcol_main.py')

    # ...and the structural half, which is what makes a run-level assertion
    # above able to mean anything: the emitted struct must carry NONE of
    # `fire_compiler.Parser`'s own five field names, must carry the user's,
    # and the method symbols must be mangled with the DEFINING module's
    # qualifier. A merge or a wrong qualifier shows up here as a field or a
    # symbol the user never wrote, with no gcc error at all.
    #
    # The field set is asserted EXACTLY, not against a hand-listed subset of
    # names to exclude. It used to be the latter — "none of the five selfhost
    # names is present" — for a reason that has since stopped being true: the
    # cross-module registration had a SEPARATE defect of its own (an imported
    # class's constructor PARAMETER name leaking in as a field), an assertion
    # about that would have been red for a reason this test is not about, and
    # so the parameter name came in unasserted — `tokens` here, which the
    # class never assigns. That defect is FIXED (the constructor-evidence pass
    # reads the assigned fields, not the parameter names), so there is nothing
    # left to exclude: the only field this fixture assigns is `toks`, and
    # `fields - {'__mojo_type_id', 'toks'}` empty is the whole claim.
    def _parser_struct_and_symbols():
        global _PASS, _FAIL
        with tempfile.TemporaryDirectory() as wd:
            open(os.path.join(wd, 'pcol_def.py'), 'w').write(
                "class Parser:\n"
                "    def __init__(self, tokens):\n"
                "        self.toks = tokens\n"
                "    def peek(self):\n"
                "        return self.toks[0]\n")
            entry = os.path.join(wd, 'pcol_main.py')
            open(entry, 'w').write("from pcol_def import Parser\n"
                                   "print(Parser([9]).peek())\n")
            from gimple_codegen import compile_to_gimple
            c = compile_to_gimple(open(entry).read(), do_imports=True,
                                  filename=entry)
        m = re.search(r'typedef struct Parser \{(.*?)\} Parser;', c, re.S)
        fields = set(re.findall(r'\b(\w+);', m.group(1))) if m else set()
        extra = sorted(fields - {'__mojo_type_id', 'toks'})
        syms = sorted({s for s in re.findall(r'\b(\w*Parser_\w+)\s*\(', c)})
        bad_syms = [s for s in syms if s.startswith('fire_compiler_')]
        if extra or bad_syms or 'toks' not in fields \
                or not any(s.endswith('_Parser_peek') for s in syms):
            print("FAIL  user_struct_named_parser_emits_its_own_layout_and_qualifier: "
                  f"fields={sorted(fields)} unexpected={extra} symbols={syms}")
            _FAIL += 1
        else:
            print("PASS  user_struct_named_parser_emits_its_own_layout_and_qualifier")
            _PASS += 1

    # `id(x)` must be an INT, and the generated stub returned the VALUE
    # (`static int64_t id (int64_t x) { return x; }`). For a container that is
    # the live HANDLE, so the container registries read the token as that
    # container: `mojo/middle/lambdareduce.py`'s `if id(body) in cache` reached
    # `mojo_dict_key_for`, which rightly refuses a list as a dict key, and the
    # self-hosted compiler raised `TypeError: unhashable type: 'list'` inside
    # gen_module_impl on every input — the failure that stopped it compiling
    # anything (the stage2 empty-dump bug (its doc was deleted with the fix)).
    #
    # CPython is the oracle and the program states no expected output, because
    # the addresses differ. What has to match is the SEMANTICS: the token is
    # stable for one object, distinct across objects, usable as a dict/set
    # member, and readable back as an integer.
    test_gimple_matches_cpython("gimple_id_is_an_integer", """\
def show(label, x):
    print(label, isinstance(id(x), int), id(x) == id(x))

def main():
    a = [1, 2]
    b = [1, 2]
    show('list', a)
    show('list', b)
    print('distinct', id(a) != id(b))
    print('same', id(a) == id(a))
    # The shape that raised: a membership test keyed by an id.
    cache = {}
    print('miss', id(a) in cache)
    cache[id(a)] = 'A'
    print('hit', id(a) in cache, cache[id(a)] == 'A')
    print('other', id(b) in cache)
    # A set of ids, and reading one back as a number.
    ids = {id(a), id(b), id(a)}
    print('set', len(ids), int(id(a)) > 0, id(None) == id(None))
    # id() of a non-container is still an integer, and distinct objects of
    # different kinds never share a token.
    s = 'text'
    t = 'text'
    print('str', id(s) != id(t), isinstance(id(s), int))
    # The dict VALUE survives a round trip through the token's integer form.
    d = {int(id(a)): 'v'}
    print('int key', d[int(id(a))] == 'v')

main()
""")

    # Minimal shape of the id-token set bug: two different lists with equal
    # CONTENT must still contribute two distinct id() elements. Before the
    # fix, mojo_set_add_word unwrapped a kind-'i' id box to the container
    # pointer in bx->bits, _set_word_key turned that into a CONTENT key, and
    # the two equal-content lists collapsed into one set element.
    test_gimple_matches_cpython("gimple_id_token_set_dedupes_by_identity", """\
def main():
    a = [1, 2]
    b = [1, 2]
    ids = {id(a), id(b), id(a)}
    print(len(ids))
    print(id(a) != id(b))
    # A different-content list must also be distinct.
    c = [3, 4]
    ids2 = {id(a), id(c)}
    print(len(ids2))

main()
""")

    # The reduced form of the full `gimple_id_is_an_integer` program: the same
    # two equal-content lists, their id() tokens as DICT KEYS (written and read
    # back) and as the members of one set literal, nothing else. Reducing the
    # full program one statement at a time over the pre-fix tree, the collapse
    # survived every reduction down to the bare set literal — the codegen
    # refactors after the bug was found routed the set elements through the
    # boxed-word path even in isolation, so the floor the doc's next step
    # expected never stopped failing — which `gimple_id_token_set_dedupes_by_identity`
    # pins in its bare form. This case pins the dict-keyed interaction the full
    # program adds: before the fix, `mojo_set_add_word` unwrapped the kind-'i'
    # id box to the container pointer in bx->bits, `_set_word_key` saw a
    # registered container and re-keyed by CONTENT, and the two equal-content
    # lists collapsed to one element (`set 1` where CPython says `set 2`),
    # with the dict arm printing its hit throughout.
    test_gimple_matches_cpython("gimple_set_of_id_tokens_collapses", """\
def main():
    a = [1, 2]
    b = [1, 2]
    # The dict half of the full program: id tokens as keys, read back.
    cache = {}
    cache[id(a)] = 'A'
    print('hit', cache[id(a)] == 'A')
    # The set half: id tokens of two equal-content lists.
    ids = {id(a), id(b), id(a)}
    print('set', len(ids))

main()
""")

    # `int(id(x))` must be `id(x)`: the token IS an integer (the interned box's
    # address). `mojo_int_of_word` (and `mojo_box_int`) unwrapped the kind-'i'
    # box to `bx->bits` -- the wrapped container -- so `int(id(a)) == id(a)`
    # was False while `int(id(a)) > 0` stayed True.
    test_gimple_matches_cpython("gimple_int_of_id_is_the_id", """\
def main():
    a = [1, 2]
    print('eq', id(a) == int(id(a)))
    print('gt', int(id(a)) > 0)
    print('isnone', id(a) is None, id(a) == None)
main()
""")

    # `try: return d[key]` beside `except KeyError: return "missing"`: two arms
    # of different kinds. The join picked `char *` and the present arm cast the
    # dict's int slot into it -- `_t9 = (char *)(int64_t)_t8;` -- so `print`
    # dereferenced address 1 and the program SIGSEGV'd before the first print
    # flushed. Now the body is widened to the tagged word
    # (`_return_arms_need_boxed_word`: a bare-name container subscript beside a
    # STRING join) and each arm keeps its kind.
    test_gimple_matches_cpython("gimple_return_in_try_mixes_int_and_str", """\
def lookup(d, key):
    try:
        return d[key]
    except KeyError:
        return "missing"


def main():
    d = {"a": 1}
    print(lookup(d, "a"))
    print(lookup(d, "zz"))


main()
""")


    # `c == in_str` where one side is a `char *` VALUE and the other an
    # `int64_t` slot that holds EITHER a boxed string pointer or a byte code:
    # the codegen cannot tell them apart in one pass (the slot is assigned its
    # `char *` LATER in the loop body than the read, so no `_actual_types`
    # entry exists yet), and the guess it made was `mojo_char_to_str((char)w)`,
    # which truncates a pointer to its low byte. So a quote character never
    # matched itself, `fire_compiler.py`'s `_strip_inline_comment` /
    # `_split_on_separators` left every single-quoted string open, and the `;`
    # separator after ``in_str !='`'`` read as string content — the self-hosted
    # parser then refused the file with `Unexpected SEMICOLON(';')`.
    #
    # CPython is the oracle and the program states no expected output: the two
    # functions are the compiler's own, verbatim, and the lines are the ones its
    # own source contains. Both were wrong on the parent commit — the `;` line
    # did not split at all, because the single-quoted string never closed.
    test_gimple_matches_cpython("gimple_erase_slot_holding_a_string", """\
_CMT_CHAR = '#'
_SEP_CHAR = ';'

def _strip_inline_comment(s):
    in_str = None
    i = 0
    while i < len(s):
        c = s[i]
        if in_str:
            if c == "\\\\" and in_str != '`': i += 2; continue
            if c == in_str: in_str = None
        elif c in ('"', "'", '`'):
            in_str = c
        elif i > 0 and c in ('"', "'") and s[i-1] in 'fFrRbBuUtT':
            in_str = c
        elif c == _CMT_CHAR:
            return s[:i]
        i += 1
    return s

def _split_on_separators(s):
    parts, buf, in_str, depth = [], [], None, 0
    i = 0
    while i < len(s):
        c = s[i]
        if in_str:
            buf.append(c)
            if c == "\\\\" and in_str != '`' and i + 1 < len(s):
                i += 1; buf.append(s[i])
            elif c == in_str:
                in_str = None
        elif c in ('"', "'", '`'):
            in_str = c; buf.append(c)
        elif c in ('[', '(', '{'):
            depth += 1; buf.append(c)
        elif c in (']', ')', '}'):
            depth = max(0, depth - 1); buf.append(c)
        elif c == _SEP_CHAR and depth == 0:
            parts.append("".join(buf)); buf = []
        else:
            buf.append(c)
        i += 1
    parts.append("".join(buf))
    return parts

def main():
    # The exact shapes the compiler's own source has.
    for line in ("if c == '\\\\' and in_str != '`': i += 2; continue",
                 "if x != '`': y = 1; z = 2",
                 "if x != '`': y = 1",
                 "if x: y = 1; z = 2",
                 "s = 'a`b'", "s = `a`", "q = '#'; r = ';'",
                 "f(x)  # a comment"):
        print('strip', repr(_strip_inline_comment(line)))
        print('split', _split_on_separators(line))

main()
""")

    test_gimple_stdout("gimple_star_spread_of_string_beside_own_slot", """\
def tup_str(a: str) -> tuple:
    return (0, *a)

def list_str(a: str) -> list:
    return [0, *a]

print(tup_str('ab'))
print(list_str('ab'))
print([*'ab'])
""", "(0, 'a', 'b')\n[0, 'a', 'b']\n['a', 'b']\n")

    # `case .NAME:` in a `__match` on a struct-typed subject is the variant of
    # that struct: the stdlib's enum-like structs (`TestResult`, `Level`,
    # `AddressSpace`, `DType`) match `self` against their own `comptime`
    # variants, and the compiled answer is `==`, which is `__eq__`. The pointer
    # comparison this used to reach never matches a freshly constructed variant,
    # so every arm but the fallthrough would print `other`.
    test_gimple_stdout("gimple_enum_case_pattern_matches_through_eq", """\
@fieldwise_init
struct Color:
    var _v: Int
    comptime RED = Self(0)
    comptime GREEN = Self(1)

    def __eq__(self, rhs: Self) -> Bool:
        return self._v == rhs._v

    def write_name(self):
        __match self:
        case .RED:
            print('red')
        case .GREEN:
            print('green')
        case _:
            print('other')

def main():
    Color(0).write_name()
    Color(1).write_name()
    Color(7).write_name()
""", "red\ngreen\nother\n")

    # `!=` on a struct with its own `__ne__` calls `__ne__`, and a `__eq__`
    # written as `~(self != rhs)` (stdlib Bool's shape) must not recurse into
    # itself: negating `__eq__` for `!=` would loop forever here. The stdlib's
    # bool.mojo is the cross-module-qualified case this shape broke.
    test_gimple_stdout("gimple_struct_ne_dispatches_to_ne_not_negated_eq", """\
@fieldwise_init
struct Tag:
    var _v: Int

    def __eq__(self, rhs: Self) -> Bool:
        return ~(self != rhs)

    def __ne__(self, rhs: Self) -> Bool:
        return self._v != rhs._v

def main():
    print(Tag(1) == Tag(1))
    print(Tag(1) != Tag(2))
    print(Tag(1) == Tag(2))
""", "True\nTrue\nFalse\n")

    # The same spelling against a struct with no `__eq__` to compare by stays
    # refused: `case .NAME:` is `subject == S.NAME`, and there is no `==` to
    # call, so the refusal is the honest answer rather than a pointer compare.
    test_gimple_build_refusal("gimple_enum_case_without_eq_is_refused", """\
@fieldwise_init
struct Color:
    var _v: Int
    comptime RED = Self(0)

    def write_name(self):
        __match self:
        case .RED:
            print('red')
        case _:
            print('other')
""", "ENUM CASE")

    # A `__match` arm with several patterns, or a guard, inside a struct method
    # (a `__GIMPLE` body): `||` / `&&` on a condition are not GIMPLE, so each
    # pattern is its own test block and the guard its own block after them.
    test_gimple_stdout("gimple_match_multi_pattern_and_guard_in_method", """\
struct K:
    var _v: Int
    def __init__(out self, v: Int):
        self._v = v
    def pick(self, n: Int):
        __match self._v:
        case 1, 2:
            print('low')
        case 3 if n > 0:
            print('three-guarded')
        case 4, 5 if n > 0:
            print('four-five-guarded')
        case _:
            print('other')

def main():
    K(1).pick(0)
    K(2).pick(0)
    K(3).pick(1)
    K(3).pick(0)
    K(5).pick(1)
    K(5).pick(0)
    K(9).pick(1)
""", "low\nlow\nthree-guarded\nother\nfour-five-guarded\nother\nother\n")

    test_gimple_stdout("gimple_module_attribute_value_and_alias", """\
import sys
import sys as s
import os as o
import signal as g
print(sys.platform == 'linux' or sys.platform == 'darwin')
print(s.platform == sys.platform)
print(o.sep == '/' or o.sep == '\\\\')
print(g.SIGTERM > 0)
""", "True\nTrue\nTrue\nTrue\n")

    _parser_struct_and_symbols()

    test_scalar_integer_narrow_arithmetic()


def test_scalar_integer_narrow_arithmetic():
    """A `Scalar[DType.*]` integer BELOW the 64-bit word keeps its dtype's
    real C type through arithmetic, comparison, subscript and `.cast`:

    - arithmetic CASTS BACK to the narrow type after the operation — C
      integer promotion makes `uint8_t + uint8_t` an `int`, so without it
      `250 + 10` prints 260 where the width answer is 4;
    - comparisons run the two real types directly, with no `int64_t`
      coercion (an unsigned value above 2^31 is not compared as a
      negative signed value);
    - a subscript load/store through `UnsafePointer[Scalar[...]]` temps
      at the ELEMENT type — one byte for `uint8` — not a 64-bit word that
      reads/writes neighbouring elements;
    - `.cast[DType.x]()` is a real C conversion: a value above the target
      width loses its high bits (256 -> 0), and a cast to the same width
      keeps the value (4000000000 -> 4000000000).

    The generated-C half pins the TYPES the statements used, because two
    of the four printed values are the same answer either way:
    `4000000000 > 1` is True with or without the signed coercion, and
    `Int(Scalar[DType.uint32](4000000000))` fits in a 64-bit word, so for
    those the narrow declaration and the unsigned comparison are the only
    evidence. The runtime half pins the printed values end to end."""
    global _PASS, _FAIL
    src = """\
def main():
    a = Scalar[DType.uint8](250)
    b = Scalar[DType.uint8](10)
    print(Int(a + b))
    c = Scalar[DType.uint8](0)
    d = Scalar[DType.uint8](1)
    print(Int(c - d))
    p = UnsafePointer[Scalar[DType.uint8]].alloc(4)
    p[0] = Scalar[DType.uint8](250)
    print(Int(p[0]))
    e = Scalar[DType.uint32](4000000000)
    f = Scalar[DType.uint32](1)
    print(e > f)
    print(Int(e))
    g = Scalar[DType.uint32](256)
    print(Int(g.cast[DType.uint8]()))
    h = Scalar[DType.uint32](4000000000)
    print(Int(h.cast[DType.uint32]()))

main()
"""
    from gimple_codegen import compile_to_gimple
    try:
        c = compile_to_gimple(src, do_imports=False, filename='narrow_arithmetic.py')
    except Exception as e:
        print(f"FAIL  gimple_scalar_integer_narrow_arithmetic_c_types: {e}")
        _FAIL += 1
        return
    # Temp names (_tNN) and declaration order are not part of the contract,
    # so each check matches the SHAPE of the statement at its type, never a
    # particular temp.
    checks = [
        (r'\buint8_t a;', 'the uint8 local is declared at the dtype width'),
        (r'\buint32_t e;', 'the uint32 local is declared at the dtype width'),
        # GIMPLE takes a cast only over a name, so the op runs in a wide word
        # into its own temp and the result is truncated by a second statement
        # (`t = (uint8_t)w;`); a cast around the parenthesised op is rejected
        # by gcc -fgimple ("expected expression before '('").
        (r'(_t\d+) = _t\d+ \+ _t\d+;\n(?:#line [^\n]*\n)?\s*_t\d+ = \(uint8_t\)\1;',
         'the add runs in a wide word and is truncated back to uint8_t'),
        (r'(_t\d+) = _t\d+ - _t\d+;\n(?:#line [^\n]*\n)?\s*_t\d+ = \(uint8_t\)\1;',
         'the sub runs in a wide word and is truncated back to uint8_t'),
        (r'uint8_t \* p;', 'the pointer local is the element type'),
        (r'_mojo_at_uint8_t \(',
         'the subscript runs the uint8_t element helper (one byte)'),
        (r' = e > f;', 'the uint32 comparison runs on the real types'),
        (r' = \(uint8_t\)_t\d+;', '.cast[DType.uint8]() emits a real uint8_t cast'),
    ]
    missed = [why for rx, why in checks if re.search(rx, c) is None]
    if missed:
        print(f"FAIL  gimple_scalar_integer_narrow_arithmetic_c_types: emitted C "
              f"misses: {missed}")
        _FAIL += 1
        return
    print("PASS  gimple_scalar_integer_narrow_arithmetic_c_types")
    _PASS += 1
    test_gimple_stdout("gimple_scalar_integer_narrow_arithmetic", src,
                       "4\n255\n250\nTrue\n4000000000\n0\n4000000000\n")


def test_mutable_default_cell_beside_a_module_global():
    """A def-time mutable container default AND an ordinary module global.

    The def-site cell and the ordinary module-global registration are two
    creators of the same `_module_globals[mod]` entry, and the module body
    plus the later fill pass run them in that order. The cell created only
    the list, so with a second global present the fill pass's guard was
    already false, its write into `_module_global_inits['root']` hit a dict
    nobody had created (`KeyError: 'root'`, at gen_module time, before any of
    the program's own codegen), and the entry module's name was ALSO spelled
    two ways (`'root'` for the registration dicts, the file stem for the
    early toplevel-struct declaration pass) so the first fix alone exposed a
    pre-fill `_root_toplev` typedef missing the later field.

    `CWD` is the module-level constant that is the second global; `g` is an
    ordinary compiled generator whose kwonly `t=[]` is the cell. Run alone:
    `python3 -c "import test_gimple_runner as R;
    R.test_mutable_default_cell_beside_a_module_global(); print(R._PASS, R._FAIL)"`
    """
    test_gimple_matches_cpython(
        "gimple_mutable_default_cell_beside_a_module_global", """\
CWD = '.'

def g(x, *, t=[]):
    yield x

for v in g([1]):
    print(v)
""", filename='mutable_default_cell_global.py')


def main():
    global _FAIL
    gcc = find_gcc()
    result = subprocess.run([gcc, '--version'], capture_output=True)
    if result.returncode != 0:
        print(f"ERROR: gcc not found: {gcc}", file=sys.stderr)
        sys.exit(1)

    print("=" * 60)
    print("GIMPLE EXECUTION TESTS")
    print("=" * 60)

    run_tests()
    # Defined below main(): nothing else calls them, so without this list they
    # never ran (module-level code after `main()` is unreachable, since main()
    # ends in sys.exit). The stdout cases count themselves through
    # test_gimple_stdout; the refusal cases raise AssertionError on a miss,
    # which is counted here so one failure does not abort the tally.
    for _late in (test_namedtuple_literal_lowers_and_runs,
                  test_namedtuple_mixed_literal_types_is_refused,
                  test_namedtuple_tuple_protocol_is_refused_by_name,
                  test_nested_class_attr_reads_enclosing_local_regression,
                  test_nested_class_in_method_captures_enclosing_param_regression,
                  test_nested_class_attr_from_str_param_regression,
                  test_nested_class_var_attr_from_str_param_regression,
                  test_nested_class_var_attr_annotated_from_str_param_regression,
                  test_nested_class_attr_annotated_from_str_param_regression,
                  test_nested_class_var_attr_from_enclosing_local_regression,
                  test_nested_class_var_attr_method_read_regression,
                  test_nested_class_var_attr_rebind_after_construction_regression,
                  test_nested_class_var_attr_instance_write_shadows_regression,
                  test_module_class_attr_from_module_global_regression,
                  test_module_class_attr_bare_and_int_from_module_global_regression,
                  test_module_class_attr_expr_over_module_globals_regression,
                  test_nested_class_attr_expr_over_str_param_regression,
                  test_instance_write_shadows_class_attr_regression,
                  test_nested_class_attr_rebind_after_construction_regression,
                  test_namedtuple_shaped_class_runs_regression,
                  test_none_bound_local_is_none_not_zero_in_membership,
                  test_none_member_of_a_set_is_not_the_int_zero,
                  test_none_set_member_survives_discard_algebra_and_growth,
                  test_none_set_iteration_keeps_the_none_member,
                  test_module_scope_set_iteration_keeps_the_none_member,
                  test_none_member_of_a_dict_is_not_the_int_zero,
                  test_none_argument_is_none_in_the_callee,
                  test_none_representation_stage5c_rules,
                  test_list_remove_absent_value_raises,
                  test_stage5c_bool_identity_and_none_padding,
                  test_stage5c_mixed_dict_entries,
                  test_tuple_sort_keys_and_max_of_tuples,
                  test_min_max_with_a_double_and_integer_pow,
                  test_none_prints_as_none,
                  test_none_vs_zero_distinguished,
                  test_optional_int_param_none_check_keeps_its_none_arm,
                  test_dict_get_unknown_domain_into_a_list_local,
                  test_none_dict_slot_read_is_none,
                  test_none_word_subscript_read_is_none,
                  test_global_dict_word_key_read_escapes_by_kind,
                  test_dict_word_key_identity_truth_and_double_eq_reads,
                  test_global_dict_read_keeps_its_value_kind,
                  test_none_list_search_sees_kinds,
                  test_textwrap_indent_matches_cpython,
                  test_textwrap_dedent_matches_cpython,
                  test_mixed_return_none_string_and_set_arms,
                  test_none_held_in_local_with_if_join_is_none_needle,
                  test_none_held_in_a_reassigned_local_is_a_needle_by_value,
                  test_none_held_in_a_reassigned_local_keys_a_dict_by_value,
                  test_or_chain_of_bool_word_and_dict_does_not_run_len_on_a_bool,
                  test_and_chain_with_a_bool_call_and_an_empty_list_caller,
                  test_and_chain_with_a_classmethod_bool_call_does_not_run_len_on_a_bool,
                  test_and_chain_with_a_bool_call_on_a_class_defined_later,
                  test_repr_of_struct_union_return_results_and_their_list,
                  test_parser_shaped_node_list_none_returns_keep_struct_reprs,
                  test_struct_union_word_is_none_matches_cpython,
                  test_struct_union_with_a_none_arm_bound_locally_matches_cpython,
                  test_struct_union_str_consults_the_arm_dunder_str,
                  test_untyped_dict_word_subscripted_by_a_str_key_after_a_copy,
                  test_fstring_of_a_str_slot_of_a_mixed_dict_is_not_quoted,
                  test_none_beside_a_scalar_arm_returns_the_tagged_word,
                  test_forwarded_tagged_box_survives_the_hop,
                  test_copy_of_a_tagged_none_keeps_it,
                  test_copy_of_a_dynamic_word_keeps_it,
                  test_fstring_format_specs_match_cpython,
                  test_slice_equals_after_a_multibyte_character,
                  test_caught_exception_prints_its_message,
                  test_except_around_builtin_errors_matches_cpython,
                  test_empty_message_exception_str_repr_is_empty_string,
                  test_except_as_args_matches_cpython,
                  test_except_as_args_repr_is_tuple_matches_cpython,
                  test_raise_call_message_matches_cpython,
                  test_del_missing_dict_key_raises_matches_cpython,
                  test_unpack_from_a_list_of_mixed_tuples_keeps_each_slot_type,
                  test_gimple_values_print_as_pointers_inside_containers,
                  test_dataclass_default_factory_fields_start_empty_and_per_instance,
                  test_param_annotation_contradicted_by_the_body,
                  test_untyped_parameter_word_kind_not_recovered,
                  test_flow_bucket_control_flow_and_builtins):
        try:
            _late()
        except AssertionError as e:
            print(f"FAIL  {_late.__name__}: {e}")
            _FAIL += 1

    print()
    print(f"Results: {_PASS} passed, {_FAIL} failed"
          + (f", {_TIMEOUT} timed out" if _TIMEOUT else ""))
    sys.exit(0 if _FAIL == 0 else 1)


def test_flow_bucket_control_flow_and_builtins():
    """The `tools/pydiff_corpus/flow/` fixes (2026-12-02). Each case is
    CPython-compared, and each names the compiled answer that was wrong:

    * a `finally` must run when the `return` that leaves the try comes from an
      `except` HANDLER, not only from the try body;
    * `a, b = <iterable>` of the wrong length raises ValueError (it used to
      read a garbage slot / drop the excess silently);
    * a local inferred as `bool` keeps `_Bool` into a return slot, and bool
      ARITHMETIC is an int (`True + False` is 1), while `&`/`|`/`^` stay bool;
    * `abs(-0.0)` is `0.0`, `divmod` on floats answers floats, `pow` with a
      constant non-negative exponent is an int, and `min`/`max` of two lists
      compares them lexicographically;
    * a user exception class with fields raises a real instance (`e.value`
      reads the field, `print(e)` prints the message `Exception.__init__`
      recorded, and `raise e` on a bound instance is not a stale-tag
      re-raise);
    * `type(<exactly-typed expr>) == <builtin type>` is decided statically,
      and `isinstance(<bool>, bool)` is True for a bool literal (it used to be
      False because the literal lowers to a plain `int`).
    """
    test_gimple_matches_cpython("gimple_python_finally_runs_on_a_handler_return", """\
def nested(n):
    try:
        try:
            print("inner try", n)
            return 100 // n
        finally:
            print("inner finally")
    except ZeroDivisionError:
        print("outer caught")
        return -1
    finally:
        print("outer finally")

def main():
    print(nested(4))
    print(nested(0))
main()
""", filename='flow_finally.py')

    # A `return` inside an `except` handler whose `try` has a `finally` must
    # leave the exception stack exactly once. The handler's region was already
    # left at the landing (`bb_exc` pops it), so a second `mojo_exc_pop` on the
    # return walked `_mojo_exc_top` one level too low per call: the first call
    # was right, and the second one died inside `mojo_raise`. Two calls are the
    # minimum that shows the imbalance. The element read is `len`, not
    # `kept[1]` — this case is about the exception stack, not element types.
    # (A list filled from an `except ... as e` binding DID read its later
    # elements as int — a separate defect, the empty-list initializer's
    # annotation losing to the empty literal's storage-default element record;
    # fixed and pinned by `gimple_list_element_from_except_binding` below.)
    test_gimple_stdout("gimple_handler_return_with_finally_repeated_calls", """\
def boom(n: Int) raises:
    if n == 0:
        raise Error("zero")
    raise Error("one")

def g(n: Int, kept: List[String]) -> Int:
    try:
        boom(n)
    except Error as e:
        kept.append(e)
        return len(e) + 100
    finally:
        print("fin")
    return 7

def main():
    var kept: List[String] = []
    print(g(1, kept))
    print(g(0, kept))
    print(len(kept))
""", "fin\n103\nfin\n104\n2\n")

    # A `List[String]` bound to `[]` and filled only from a callee read its
    # elements back as int: the empty literal's STORAGE-default element record
    # (`_lower_list_literal` pins `'int64_t'` on every `[]`) outranked the
    # binding's own `List[String]` annotation, so the subscript took
    # `mojo_list_get_int_checked` and printed the string slots as pointer
    # decimals. The `except ... as e` append is only the shape that hides it —
    # the next case shows a plain literal append misreads the same way, and the
    # two `g(kept)` calls are what keep `kept` off the stack-allocated path
    # (which seeds the annotation correctly). FIXED: at the binding site the
    # annotation now wins; the empty literal's default is not carried onto the
    # name. The root cause was never the except-as binding.
    test_gimple_stdout("gimple_list_element_from_except_binding", """\
def boom(n: Int) raises:
    raise Error("zero")

def g(kept: List[String]):
    try:
        boom(0)
    except Error as e:
        kept.append(e)

def main():
    var kept: List[String] = []
    g(kept)
    g(kept)
    print(kept[0] + "|" + kept[1])
""", "zero|zero\n")

    # The same defect with no `except` anywhere: the annotated empty-list
    # declaration was the whole story.
    test_gimple_stdout("gimple_list_element_annotated_empty_init_callee_filled", """\
def g(kept: List[String]):
    kept.append("a")

def main():
    var kept: List[String] = []
    g(kept)
    g(kept)
    print(kept[0] + "|" + kept[1])
""", "a|a\n")

    # The float spellings `Double` and `Float` were absent from the scalar
    # type table (`mojo/middle/types.py::_TYPE_MAP`), so they resolved to the
    # int64 word: a `List[Double]` filled only from a callee read its doubles
    # back as integer bit patterns (`9225623836668461056` is 2.5's bits), and
    # scalar `Double` arithmetic was integer arithmetic (`2.5 * 2.0` printed
    # 4). `Float64`/`Float32`/`float` were always correct.
    test_gimple_stdout("gimple_list_double_elem_callee_filled", """\
def fill(k: List[Double]):
    k.append(2.5)

def main():
    var ds: List[Double] = []
    fill(ds)
    fill(ds)
    print(ds[0] + ds[1])
""", "5.0\n")

    test_gimple_stdout("gimple_scalar_double_and_float_are_floats", """\
def half(x: Double) -> Double:
    return x / 2.0

def main():
    var a: Double = 2.5
    print(a * 2.0)
    print(half(a))
    var f: Float = 3.0
    print(f + 0.5)
""", "5.0\n1.25\n3.5\n")

    test_gimple_matches_cpython("gimple_python_unpack_length_raises_value_error", """\
def pair(text):
    try:
        left, right = text.split(",")
        return left + "/" + right
    except ValueError:
        return "VE"

def main():
    print(pair("a,b"))
    print(pair("a"))
    print(pair("a,b,c"))
    try:
        first, *rest = []
    except ValueError:
        print("VE starred")
main()
""", filename='flow_unpack.py')

    test_gimple_matches_cpython("gimple_python_bool_local_return_and_arithmetic", """\
def is_even(n: int) -> bool:
    return n % 2 == 0

def combine(n):
    even = is_even(n)
    both = even and even
    return both

def main():
    r1 = combine(4)
    r3 = combine(3)
    print(r1, r3)
    print(r1 + r3, r1 * 3, r1 & r3, r1 + True)
main()
""", filename='flow_bool.py')

    test_gimple_matches_cpython("gimple_python_abs_divmod_pow_and_list_min", """\
def main():
    print(abs(-3), abs(3.5), abs(-0.0))
    print(divmod(17.5, 5), divmod(-17.5, 5))
    print(pow(3, -1 + 3), pow(3, 2), 3 ** 3)
    print(min([3, 1], [2, 9]), max([3, 1], [2, 9]), min([1, 2], [1, 3]))
main()
""", filename='flow_builtins.py')

    test_gimple_matches_cpython("gimple_python_user_exception_instance_attributes", """\
class LimitError(Exception):
    def __init__(self, value, limit):
        Exception.__init__(self, "value " + str(value) + " exceeds " + str(limit))
        self.value = value
        self.limit = limit

def check(x):
    if x > 100:
        raise LimitError(x, 100)
    return x * 2

def run(x):
    try:
        return check(x)
    except LimitError as e:
        print("limit:", e, e.value, e.limit)
        return -1

def main():
    print(run(5))
    print(run(101))
    e = LimitError(7, 3)
    try:
        raise e
    except LimitError as caught:
        print(caught.value, caught.limit)
main()
""", filename='flow_exc.py')

    test_gimple_matches_cpython("gimple_python_type_object_and_bool_isinstance", """\
def main():
    print(type(4 / 2) == float, type(4 / 2) is float)
    print(type(4 / 2) == int, type(1) == int, type(1) == float)
    print(type("s") == str, type(True) == int, type(True) == bool)
    b = 1 < 2
    print(type(b) == bool, type(b) == int)
    print(isinstance(True, bool), isinstance(1, bool), isinstance(b, bool))
main()
""", filename='flow_type.py')


def test_namedtuple_literal_lowers_and_runs():
    """A module-level `Name = namedtuple('Name', [...])` with literal fields
    lowers to the static class it denotes (fire_compiler.desugar_namedtuples)
    instead of the unresolved-import stub that printed `namedtuple: unavailable
    in compiled mode` and exited 0. Each field takes its type from the literal
    constructor calls, so an int field and a str field are two namedtuples
    here, as they must be (one untyped field would print its ints as strings).
    The two have different arities, so Point's `_replace(3, 4)` is not
    attributed to Triple.
    Covers `_replace` returning a new instance and the original unchanged."""
    test_gimple_stdout("gimple_namedtuple_literal_runs", """\
from collections import namedtuple

Point = namedtuple('Point', ['x', 'y'])
Triple = namedtuple('Triple', 'a, b, c')

def main():
    p = Point(1, -2)
    q = p._replace(3, 4)
    print(repr(p))
    print(q.x)
    print(q.y)
    s = Triple('a', 'b', 'c')
    print(repr(s))
    print(s.a)
""", "Point(x=1, y=-2)\n3\n4\nTriple(a='a', b='b', c='c')\na\n")


def test_namedtuple_mixed_literal_types_is_refused():
    """One namedtuple field fed an int and a str literal must be refused by
    name. Before the typed lowering an untyped field took one type for every
    call, so `Point(1, 2)` next to `Point('a', 'b')` printed `Point(x='1', ...)`
    and exited 0."""
    src = """from collections import namedtuple

Point = namedtuple('Point', ['x', 'y'])

def main():
    p = Point(1, 2)
    q = Point('a', 'b')
    print(repr(p))
"""
    try:
        compile_mojo_to_gimple_exe(src)
    except RuntimeError as e:
        if 'namedtuple Point field' in str(e) and 'both int and str' in str(e):
            return
        raise AssertionError(f"refused, but not with the named message: {e}")
    raise AssertionError("mixed int/str namedtuple fields compiled; they must be refused")


def test_namedtuple_tuple_protocol_is_refused_by_name():
    """A namedtuple value used as a TUPLE (indexed, unpacked, passed to `len`,
    read through `_asdict`) must be refused by name. The lowered class has named
    fields only, and before this refusal each of these compiled and exited 0:
    `p[0]` printed a stack address, `len(p)` was 0. UNPACKING is no longer in
    this list: `_unpack_namedtuple_fields` reads the class's fields in order, a
    deliberate feature with its own positive case
    (`test_namedtuple_unpack_reads_fields_matches_cpython`)."""
    head = "from collections import namedtuple\n\nPoint = namedtuple('Point', ['x', 'y'])\n\n"
    bodies = {
        "indexing": "def main():\n    p = Point(1, 2)\n    print(p[0])\n",
        "len": "def main():\n    p = Point(1, 2)\n    print(len(p))\n",
        "_asdict": "def main():\n    p = Point(1, 2)\n    print(p._asdict())\n",
        # Reached through a container: the desugar's name tracking never sees
        # `p` or `pts[0]` as a namedtuple, so these are refused by the static
        # struct type at the subscript (emit_calls._refuse_namedtuple_tuple_use).
        # Before that check each compiled and printed a stack address, exit 0.
        "container_index": "def main():\n    pts = [Point(1, 2)]\n    print(pts[0][0])\n",
        "for_index": "def main():\n    pts = [Point(1, 2)]\n    for q in pts:\n        print(q[0])\n",
        "container_len": "def main():\n    pts = [Point(1, 2)]\n    print(len(pts[0]))\n",
        # The tuple BUILTINS, each on a container element. Before the
        # builtin-site checks each compiled and failed at runtime (exit 1,
        # "object is not iterable"), printed nothing (`reversed`), or crashed
        # (`max`, SIGSEGV). Each is refused at its own lowering site, where
        # the operand's static C type is known.
        "container_list": "def main():\n    pts = [Point(1, 2)]\n    print(len(list(pts[0])))\n",
        "container_sum": "def main():\n    pts = [Point(1, 2)]\n    print(sum(pts[0]))\n",
        "container_max": "def main():\n    pts = [Point(1, 2)]\n    print(max(pts[0]))\n",
        "container_any": "def main():\n    pts = [Point(1, 2)]\n    print(any(pts[0]))\n",
        "container_sorted": "def main():\n    pts = [Point(1, 2)]\n    print(sorted(pts[0]))\n",
        "container_reversed": "def main():\n    pts = [Point(1, 2)]\n    for v in reversed(pts[0]):\n        print(v)\n",
        "container_enumerate": "def main():\n    pts = [Point(1, 2)]\n    for i, v in enumerate(pts[0]):\n        print(i)\n",
        "container_zip": "def main():\n    pts = [Point(1, 2)]\n    for a, b in zip(pts[0], pts[0]):\n        print(a)\n",
        "container_for_iter": "def main():\n    pts = [Point(1, 2)]\n    for v in pts[0]:\n        print(v)\n",
    }
    for kind, body in bodies.items():
        try:
            compile_mojo_to_gimple_exe(head + body)
        except RuntimeError as e:
            if 'has no tuple protocol' in str(e):
                continue
            raise AssertionError(f"{kind}: refused, but not with the named message: {e}")
        raise AssertionError(f"{kind}: a namedtuple used as a tuple compiled; it must be refused")



def test_nested_class_attr_reads_enclosing_local_regression():
    """Regression: a class-level attribute whose value names an enclosing
    function's local was lowered as a `class` statement no-op, so the
    attribute stayed 0 at exit 0. The class statement must store the value
    when it executes. Each
    call reads its own value right after its `class` statement, so the two
    calls must each print their own argument."""
    test_gimple_stdout("gimple_nested_class_attr_reads_local", """\
def tag(version: int):
    class Tag():
        __version__ = version
    return Tag().__version__

def main():
    print(tag(5))
    print(tag(7))
""", "5\n7\n")


def test_nested_class_in_method_captures_enclosing_param_regression():
    """Regression: a `class` statement inside a struct METHOD, whose attribute
    captures the method's parameter. The class-capture save/restore emits the
    address of the `_classattr_` cell global for its unwind record, and a
    method body is `__GIMPLE`-tagged, where `-fgimple` rejects
    `&<variable>`: the whole program failed to compile with
    "expected expression before '(' token". The capture must behave exactly
    as it does from a plain function, including per-execution cells.

    The enclosing method returns an `int`, deliberately: a POINTER-returning
    function's `__GIMPLE` tag is not honoured by gcc's parser at all (measured;
    see `_alloc_C`'s shape), so a pointer-returning method would pass even
    with the address-of emitted and would not pin this bug."""
    test_gimple_stdout("gimple_nested_class_in_method_captures_param", """\
class Outer:
    def make(self, n: int):
        class C:
            def get(self):
                return n
        return C().get()

    def twice(self, n: int) -> int:
        class C:
            def get(self):
                return n
        a = C()
        b = C()
        return a.get() * 10 + b.get()

def main():
    print(Outer().make(3))
    o = Outer()
    print(o.make(4), o.make(5))
    print(o.twice(6))
""", "3\n4 5\n66\n")


def test_instance_write_shadows_class_attr_regression():
    """Pins the instance-read half of CPython's class-attribute lookup order.
    An instance write to a name its class defines as an attribute shadows the
    class attribute on read; an instance that was never written, and a read
    through the class name, still see the class value. Reading the class
    attribute through the instance must consult the instance first, and must
    not lose the class value when the instance holds nothing
    (the instance-write-ignored-on-read bug, fixed in 3accbab0f; the fix that
    followed it dropped the class read entirely, which is what this pins
    against: `obj.tag` and `self.FIELD` then read nothing)."""
    test_gimple_stdout("gimple_instance_write_shadows_class_attr", """\
def f(v: int):
    class A():
        x = v
    a = A()
    a.x = 9
    return a.x

def g(v: int):
    class B():
        x = v
    b = B()
    c = B()
    c.x = 9
    print(b.x, c.x, B.x)

class Base:
    tag = 7

def main():
    print(f(4))
    print(f(10))
    g(3)
    b = Base()
    b.tag = 3
    print(b.tag, Base.tag, Base().tag)
main()
""", "9\n9\n3 9 3\n3 7 7\n")


def test_nested_class_attr_from_str_param_regression():
    """Regression: a function-scoped class attribute taken from a `str` parameter.
    A function-scoped class attribute whose value is a bare name of the
    enclosing function's parameter was typed `int64_t` (the fallback for a
    value with no literal type), so a `str` argument read back as a pointer-
    sized integer. The attribute takes its C type from the parameter's
    annotation, so each call must print its own string."""
    test_gimple_stdout("gimple_nested_class_attr_from_str_param", """\
def h(s: str):
    class C():
        name = s
    return C()

def main():
    a = h("x")
    b = h("y")
    print(a.name)
    print(b.name)
""", "x\ny\n")


def test_nested_class_var_attr_from_str_param_regression():
    """Regression: `var` form of function-scoped class attribute from non-literal."""
    test_gimple_stdout("gimple_nested_class_var_attr_from_str_param", """\
def h(s: str):
    class C():
        var name = s
    return C()

def main():
    a = h("x")
    b = h("y")
    print(a.name)
    print(b.name)
""", "x\ny\n")


def test_nested_class_var_attr_annotated_from_str_param_regression():
    """Regression: the ANNOTATED `var` form (bug:CODEGEN_nested_class_var_attr_
    untyped_field). `var name: str = s` typed its struct field `char *` right,
    but the per-execution cell never seeded the field — the allocator's
    per-instance init fires only when the field type and the `_classattr_`
    global type agree, and a cell attribute's global is a POINTER to the cell —
    so every instance read the never-written field and printed `None`. A
    per-execution attribute is not a visible struct field at all; the read
    goes through the cell this instance was built under, exactly like the
    unannotated bare spelling `name = s` (which never minted a field and
    always worked)."""
    test_gimple_stdout("gimple_nested_class_var_attr_annotated_str_param", """\
def h(s: str):
    class C():
        var name: str = s
    return C()

def main():
    a = h("x")
    b = h("y")
    print(a.name)
    print(b.name)
""", "x\ny\n")


def test_nested_class_attr_annotated_from_str_param_regression():
    """Regression: the annotation alone, in the BARE spelling, mints the
    shadowing field too. `name: str = s` (no `var`) goes through the typed-
    assign field loop, so before the fix it failed exactly like the `var`
    form — `None` through the instance — while the unannotated `name = s`
    printed right. An annotation on a per-execution attribute must not turn
    it into a visible struct field."""
    test_gimple_stdout("gimple_nested_class_attr_annotated_str_param", """\
def h(s: str):
    class C():
        name: str = s
    return C()

def main():
    a = h("x")
    b = h("y")
    print(a.name)
    print(b.name)
""", "x\ny\n")


def test_nested_class_var_attr_from_enclosing_local_regression():
    """Regression: the value is an enclosing LOCAL, not a parameter of the
    class's declaring function (so it is not in the parameter-type table the
    class-attribute registration resolves from). The read must still reach
    the per-execution cell; the `var` spelling's shadowing field made it
    answer 0 for a string the `class` statement stored right."""
    test_gimple_stdout("gimple_nested_class_var_attr_from_local", """\
def h():
    s = "x"
    class C():
        var name = s
    return C()

def main():
    print(h().name)
    print(h().name)
""", "x\nx\n")


def test_nested_class_var_attr_method_read_regression():
    """Regression: a METHOD of the function-scoped class reads the cell
    attribute through `self`. With the `var` spelling's visible field gone,
    `self.name` resolves through the same class-attribute path as an external
    read — the cell the instance was built under — so each call's method
    answers its own value."""
    test_gimple_stdout("gimple_nested_class_var_attr_method_read", """\
def h(s: str):
    class C():
        var name = s
        def get(self):
            return self.name
    return C()

def main():
    a = h("x")
    b = h("y")
    print(a.get())
    print(b.get())
""", "x\ny\n")


def test_nested_class_var_attr_rebind_after_construction_regression():
    """Pins CPython's lookup order for the `var` spelling, mirroring
    `test_nested_class_attr_rebind_after_construction_regression` (the bare
    form). A class attribute rebound on the CLASS after an instance was built
    is seen by that instance — the instance holds no attribute of its own, so
    it reads the class's current value, 3. The pre-fix read went through the
    visible struct field the `var` spelling minted and answered 0/None; a
    per-construction SNAPSHOT copy into that field would answer 5 here, which
    is also wrong — the read must reach the cell, where the rebind lands."""
    test_gimple_stdout("gimple_nested_class_var_attr_rebind_after_construct", """\
def make(version: int):
    class Tag():
        var __version__ = version
    t = Tag()
    Tag.__version__ = 3
    return t

def main():
    t = make(5)
    print(t.__version__)
""", "3\n")


def test_nested_class_var_attr_instance_write_shadows_regression():
    """Pins the instance-write half for the `var` spelling: an instance write
    to a name its class defines as an attribute shadows the class attribute
    on a later read. With no visible struct field, the write lands in the
    instance's dynamic storage and the read probes it before the cell — the
    same machinery the bare spelling already used (the companion test for it
    is `test_instance_write_shadows_class_attr_regression`)."""
    test_gimple_stdout("gimple_nested_class_var_attr_instance_write_shadows", """\
def f(v: int):
    class A():
        var x = v
    a = A()
    a.x = 9
    return a.x

def main():
    print(f(4))
""", "9\n")


def test_module_class_attr_from_module_global_regression():
    """Regression (module-scope class attribute reading a module global, commit 68802e723):
    a MODULE-scope class attribute whose value names a module global is never
    stored. `gen_module` seeds `_classattr_<C>__<attr>` only from literal
    values, the global was typed `int64_t` for a `char *` source, and nothing
    stored `C.name = S` afterwards, so `C().name` read back 0 (int) or None
    (str) while CPython prints `x`. The class body runs at the class statement,
    so the store belongs there in the module's top-level body, after `S` is
    assigned, typed from `S`'s own global."""
    test_gimple_stdout("gimple_module_class_attr_from_module_global", """\
S = "x"

class C():
    var name = S

def main():
    print(C().name)
""", "x\n")


def test_module_class_attr_bare_and_int_from_module_global_regression():
    """Companion: the bare spelling and an integer global, which before the
    fix read 0 for the str and the int alike."""
    test_gimple_stdout("gimple_module_class_attr_bare_and_int_from_module_global", """\
S = "x"
N = 7

class C():
    name = S
    val = N

def main():
    print(C().name)
    print(C().val)
""", "x\n7\n")


def test_module_class_attr_expr_over_module_globals_regression():
    """The harder half of the same bug: the value is an EXPRESSION over this
    module's globals (`S + "!"`, `N + 1`), not a bare name. Its type is the
    `_quick_type` estimate over the module's own global overlay, and the store
    is the same top-level `C.attr = <value>` statement."""
    test_gimple_stdout("gimple_module_class_attr_expr_over_module_globals", """\
S = "x"
N = 7

class C():
    var name = S + "!"
    val = N + 1

def main():
    print(C().name)
    print(C().val)
""", "x!\n8\n")


def test_module_class_attr_call_value_regression():
    """A module-scope class attribute whose value is a CALL (`f()` of a module
    function with a declared `String` return, `len(S)` of a builtin) was never
    stored: `_module_class_attr_global_ctype` returned None for any free name
    that was not a global, so `C().name` read 0 and `C().n` read 0 while CPython
    prints `q` and `1`. The store belongs at the class statement, typed from the
    callee's declared return (bugs/CODEGEN_module_scope_class_attr_call_value_
    unstored.md)."""
    test_gimple_stdout("gimple_module_class_attr_call_value", """\
S = "x"

def f() -> String:
    return "q"

class C():
    var name = f()
    var n = len(S)

def main():
    print(C().name)
    print(C().n)

main()
""", "q\n1\n")


def test_nested_class_attr_expr_over_str_param_regression():
    """Companion to the bare-name case above:
    an EXPRESSION over the enclosing function's parameters is typed from the
    parameters' annotations, not the int64_t fallback."""
    test_gimple_stdout("gimple_nested_class_attr_expr_over_str_param", """\
def h(s: str):
    class C():
        name = s + "!"
    return C()

def main():
    a = h("x")
    b = h("y")
    print(a.name)
    print(b.name)
""", "x!\ny!\n")


def test_nested_class_attr_rebind_after_construction_regression():
    """Pins the answer any per-execution fix for
    a nested class attribute reading an enclosing local (fixed)
    must keep. A class attribute rebound on the CLASS after an instance was
    built is seen by that instance (Python: the instance has no attribute of
    its own, so it reads the class's current value, 3). A per-instance copy of
    the attribute, read off the instance field, would answer 5 here."""
    test_gimple_stdout("gimple_nested_class_attr_rebind_after_construct", """\
def make(version: int):
    class Tag():
        __version__ = version
    t = Tag()
    Tag.__version__ = 3
    return t

def main():
    t = make(5)
    print(t.__version__)
""", "3\n")


def test_namedtuple_shaped_class_runs_regression():
    """Pins the compiled-path target for `collections.namedtuple` (bug:COMPILE_FAIL_collections___init__, Option B): a static struct with
    `__init__`, the `_replace` method and a `__repr__` that the synthesized
    class would have to emit. The namedtuple lowering is not built yet; this
    proves the struct shape it will produce compiles and runs with the
    right values, so the next step can build on a verified target."""
    test_gimple_stdout("gimple_namedtuple_shaped_class", """\
class Point:
    def __init__(self, x: int, y: int):
        self.x = x
        self.y = y
    def _replace(self, x: int, y: int) -> Point:
        return Point(x, y)
    def __repr__(self) -> str:
        return "Point(x=" + str(self.x) + ", y=" + str(self.y) + ")"

def main():
    p = Point(1, 2)
    q = p._replace(3, 4)
    print(repr(p))
    print(q.x)
    print(q.y)
""", "Point(x=1, y=2)\n3\n4\n")


def test_none_bound_local_is_none_not_zero_in_membership():
    """A `None` HELD in a local is the NULL word, not the int 0 its int64_t
    storage spells. `n = None; n in ["a", None]` was False (CPython: True),
    because the membership lowering only saw the local's static type and
    applied the int meaning to the needle. A local every binding of which is
    the literal None is answered as the None needle it is, while a local
    that is also bound to something else keeps the int path. The second
    function shows the decision is per function: `n = 0` there is an int,
    and `0 in ["a", None]` is False."""
    test_gimple_matches_cpython("gimple_none_local_needle_in_membership", """\
def f():
    n = None
    return n in ["a", None]

def g():
    n = 0
    return n in ["a", None]

def main():
    n = None
    print(n in ["a", None], n in ["a"], n in [0, 1], n in [1, None])
    print(n not in ["a", None], n not in ["a"])
    print(f(), g())

main()
""")


def test_min_max_with_a_double_and_integer_pow():
    """min/max with a double among the arguments is a double (min(3, 2.5) is 2.5), and pow of an
    int with a literal non-negative exponent is an int (pow(2, 10) is 1024, not 1024.0).
    `max(1.5, 2)` is not here: CPython returns the winning argument, an int, and a static double
    cannot say so (stage 5c-style mixed-kind result; see the funcs doc)."""
    test_gimple_matches_cpython("gimple_min_double_arg_and_int_pow", """\
def main():
    print(min(3, 2.5))
    print(pow(2, 10))
    x = pow(3, 2)
    print(x, x + 1)


main()
""")


def test_tuple_sort_keys_and_max_of_tuples():
    """A tuple-valued `key=` orders elementwise (a tuple key was appended by address, so it kept
    its allocation order), and min/max over tuples or strings compare by content."""
    test_gimple_matches_cpython("gimple_sort_tuple_key_and_max_tuples", """\
def main():
    nums = [3, -1, 0, -7]
    print(sorted(nums, key=lambda x: (x < 0, x)))
    words = ["pear", "fig", "kiwi"]
    print(sorted(words, key=lambda w: (len(w), w)))
    pairs = [(2, 'b'), (1, 'z'), (1, 'a')]
    print(sorted(pairs))
    print(max(pairs), min(pairs))
    print(max(["apple", "kiwi"]), min(["pear", "fig"]))


main()
""")


def test_stage5c_mixed_dict_entries():
    """Stage 5c E2: a mixed dict's entry is read by its kind. Truthiness of an empty string
    or a 0 is False; `d[k] == 1.5` compares a double, not an address; `d.get(k, default)`
    answers a stored 0 or "" as a hit, not the default."""
    test_gimple_matches_cpython("gimple_stage5c_mixed_dict_truthiness", """\
def main():
    d = {"a": 0, "b": "", "c": [], "d": 1, "e": None, "f": False, "g": "x"}
    for k in ["a", "b", "c", "d", "e", "f", "g"]:
        if d[k]:
            print(k, "truthy")
        else:
            print(k, "falsy")


main()
""")
    test_gimple_matches_cpython("gimple_stage5c_mixed_dict_double_compare", """\
def main():
    d = {"a": 0, "b": 1.5}
    print(d["b"] == 1.5, d["a"] == 0, d["a"] is None)
    e = {"x": 2.5, "y": 3}
    print(e["x"] == 2.5, e["y"] == 3)


main()
""")
    test_gimple_matches_cpython("gimple_stage5c_dict_get_default_stored_zero", """\
def main():
    d = {"a": 0, "b": "", "d": 1}
    print(d.get("d", 9))
    print(d.get("z", 9))
    print(d.get("a", 9))
    print(d.get("b", 9))
    e = {"a": 0, "b": 1.5}
    print(e.get("a", 9), e.get("b", 9), e.get("z", 9))


main()
""")


def test_stage5c_bool_identity_and_none_padding():
    """Stage 5c E1: an omitted `= None` argument pads the None box, a parameter that
    receives both a scalar and a reference is tagged whatever its inferred type, and
    `x is True` / `x is False` on a tagged word is the box's kind and payload (an int
    is never a bool, a bool local is still exact)."""
    test_gimple_matches_cpython("gimple_stage5c_none_default_pad", """\
def pick(first, second=None):
    if second is None:
        return first
    return second


def main():
    print(pick(1))
    print(pick(1, None))
    print(pick(1, 0))
    print(pick(1, ""))
    print(pick(None))
    print(pick(None, 5))


main()
""")
    test_gimple_matches_cpython("gimple_stage5c_bool_identity_tagged", """\
def describe(item):
    if item is None:
        return "nothing"
    if item is False:
        return "false-object"
    if item is True:
        return "true-object"
    if item == 0:
        return "zero-like"
    return "thing " + str(item)


def main():
    print(describe(None))
    print(describe(False))
    print(describe(True))
    print(describe(0))
    print(describe(1))
    print(describe(""))
    print(describe("a"))
    flag = True
    print(flag is True, flag is False)


main()
""")


def test_list_remove_absent_value_raises():
    """`list.remove(x)` with `x` absent is a ValueError in CPython, for a str, an int
    and a None needle alike; the compiled path used to return silently (stage 5c's
    error-semantics subpart)."""
    test_gimple_matches_cpython("gimple_tuple_set_slot_unpacks_as_set", """\
def g(node):
    if node:
        return False, {"a"}
    return True, {"b"}


def f(node):
    names = set()
    c, n = g(node)
    names |= n
    return names


print(sorted(f(1)), sorted(f(0)))
""")
    test_gimple_matches_cpython("gimple_list_remove_absent_str_raises", """\
def main():
    xs = ["a", "b"]
    try:
        xs.remove("z")
    except ValueError:
        print("str ValueError")
    print(xs)


main()
""")
    test_gimple_matches_cpython("gimple_list_remove_absent_int_raises", """\
def main():
    xs = [1, 2]
    try:
        xs.remove(9)
    except ValueError:
        print("int ValueError")
    print(xs)


main()
""")
    test_gimple_matches_cpython("gimple_list_remove_absent_none_raises", """\
def main():
    xs = [1, 0]
    try:
        xs.remove(None)
    except ValueError:
        print("None ValueError")
    print(xs)


main()
""")


def test_tuple_set_slot_survives_sibling_slot_disagreement():
    """`return complete, names` beside `return False, names`: slot 0's lowered
    ctype is `int64_t` on the variable arm and `int` on the literal arm, and
    that spelling disagreement used to withdraw the callee's WHOLE per-slot
    record (`_return_slot_types`), slot 1's unanimous `MojoSet *` included.
    A later caller's unpack then read the set slot through the boxed reader
    as an `int64_t` word, so `names |= n` / `names & captured` lowered to
    generic word operations on the handle (ownership_destruct.py's
    `_nested_capture_names` / `analyze_returns_fresh` shape). The record is
    now joined per slot: a disagreeing slot erases to the word, an agreeing
    pointer slot keeps its type."""
    test_gimple_matches_cpython("gimple_tuple_set_slot_survives_sibling_disagreement", """\
def g(node) -> tuple:
    complete = True
    names = set()
    if isinstance(node, list):
        for item in node:
            c, n = g(item)
            complete = complete and c
            names |= n
        return complete, names
    if node:
        names.add("a")
        return False, names
    return True, names


def f(node):
    out = set()
    c, n = g(node)
    out |= n
    if out & n:
        print("hit", sorted(out))
    return sorted(out)


def h(node):
    names = {"a", "x"}
    ok, captured = g(node)
    if ok:
        print("ok")
    if names & captured:
        print("cap", sorted(names & captured))
    return sorted(names)


print(f([1, 0]), f(1))
print(h(1), h([0]))
""")


def test_none_representation_stage5c_rules():
    """Stage 5c's rules, each the case a probe found wrong at the time (the
    None-representation doc was deleted with its fix — these cases are its
    living record). An `object` parameter is a tagged word: a
    default of None is the None box, so `is None` tells it from the integer 0. A
    `None` element of an untyped list stays a box for `==` against a None box. An
    `is None` test on a dict entry asks the entry's kind, so an int 0 is not None."""
    test_gimple_matches_cpython("gimple_none_object_default_is_none", """\
def label(value: object = None) -> str:
    if value is None:
        return "missing"
    if value == 0:
        return "zero"
    return "value=" + str(value)


def main():
    print(label())
    print(label(None))
    print(label(0))
    print(label(""))
    print(label([]))
    print(label("text"))


main()
""")
    test_gimple_matches_cpython("gimple_none_element_equals_none_box", """\
def find(items: list, target: object) -> int:
    for i in range(len(items)):
        if items[i] == target:
            return i
    return -1


def main():
    print(find(["a", 0, None], None))
    print(find(["a", 0, None], 0))
    print(find([3, 1, 4], 4))


main()
""")
    test_gimple_matches_cpython("gimple_none_dict_int_entry_is_not_none", """\
def main():
    d = {"a": 0, "b": None}
    print(d["a"] is None, d["b"] is None, d["a"] is not None)
    print(d["a"] == None, d["b"] == None)


main()
""")


def test_none_argument_is_none_in_the_callee():
    """A literal `None` argument is the NULL word in the callee, and the callee's
    `is None` and `== None` agree on it, for an unannotated parameter and for a `str`
    one (which used to receive the one-character string "0" from
    `mojo_word_cstr_value(0)`). The guards are the two things the reverted 2026-11-16
    attempt broke: the integer 0 and the empty string are NOT None, and `== None` on
    an annotated int is still False."""
    test_gimple_matches_cpython("gimple_none_argument_is_none_in_the_callee", """\
def a(x):
    print("unann is None:", x is None)
    print("unann == None:", x == None)
    print("unann != None:", x != None)


def b(x: str):
    print("str is None:", x is None)
    print("str == None:", x == None)
    print("str != None:", x != None)


def c(n: int):
    print("int == None:", n == None)
    print("int != None:", n != None)


def d(x: str):
    return x is None


a(None)
b(None)
b("")
b("abc")
c(0)
c(5)
print(d(None), d(""), d("0"))
print(0 == None, 0 != None)


def r(x: str):
    return x


print(repr(r(None)), r(None), repr(r("")), repr(r("0")))


def u(x):
    return x


print(u(None) is None, u(0) is None, u(5) is None)
print(repr(u(None)), repr(u(0)), repr(u(5)))
""")


def test_none_prints_as_none():
    """A None stored in a return value, a dict miss, a local, a list slot, an
    f-string and `str()` prints `None`, not the integer `0`. The function with
    a `None` arm returns the tagged word, `dict.get` with no default answers
    the None box on a miss, and a local bound to None is a box-holding word.
    The bug was "None prints as 0 and equals 0"; its doc was deleted with this
    case."""
    test_gimple_matches_cpython("gimple_none_prints_as_none", """\
def find(items, target):
    i = 0
    for x in items:
        if x == target:
            return i
        i += 1
    return None

def main():
    print(find([5, 0], 9))
    print(find([5, 0], 5))
    d = {"a": 1}
    print(d.get("zz"))
    print(d.get("a"))
    x = None
    print(x)
    print([None, 1])
    print([0, 1])
    print(f"{x}")
    print(str(None))
    print(repr(None))
    got = d.get("zz")
    hit = d.get("a")
    print(got, got is None, hit, hit is None, hit + 1)
    print(d.get("zz") is None, d.get("a") is None)
main()
""")


def test_none_vs_zero_distinguished():
    """`None` and the integer `0` are different values everywhere this program
    observes them: an unannotated parameter declared `= None` (a tagged word,
    so `label(0)` takes the zero arm and `label()`/`label(None)` take the None
    arm), `0 == None` / `0 is None` / `None == None`, and a local bound to 0
    (provably an int, so `n is None` is False)."""
    test_gimple_matches_cpython("gimple_none_vs_zero_distinguished", """\
def label(value=None):
    if value is None:
        return "missing"
    if value == 0:
        return "zero"
    return "value"

def main():
    print(label())
    print(label(None))
    print(label(0))
    print(label(-1))
    print(0 == None)
    print(None == None)
    n = 0
    print(n is None)
    print([0, 1, 2][0])
    lst = [0, 1]
    print(lst)
    print(None in [0, 1])
    print(0 in [None, 1])
main()
""")


def test_optional_int_param_none_check_keeps_its_none_arm():
    """`x is None` / `is not None` on a parameter DECLARED `Optional[Int]` asks
    about the value, not about the resolved C type.

    `_resolve_type` erases `Optional[Int]` to `int64_t`, and the provably-int
    fold added for `n = 0; n is None` read that ctype as proof the parameter
    could never be None: `look()` compiled to `return 7` (the wrong arm), and
    in a large enough function the same fold emitted a bare integer_cst into a
    `_Bool` temp that `-fgimple` rejects, which is how five stdlib modules
    (collections/list, collections/deque, collections/interval, os/os,
    os/process) fell back to source and turned the `stdlib-dylib` job red
    (2026-11-21). The `Int`-annotated parameter below keeps the
    fold: its `x is None` is the constant False on both sides of the fix, so
    this case also pins that the fold was narrowed, not removed.
    """
    test_gimple_stdout("gimple_optional_int_param_none_check_keeps_its_none_arm", """\
def look(stop: Optional[Int] = None) -> Int:
    if stop is None:
        return -1
    return 7

def present(stop: Optional[Int] = None) -> Bool:
    return stop is not None

def int_param(x: Int) -> Bool:
    return x is None

def main():
    print(look())
    print(look(5))
    print(present(), present(5))
    print(int_param(0), int_param(3))
""", "-1\n7\nFalse True\nFalse False\n")


def test_dict_get_unknown_domain_into_a_list_local():
    """A no-default `d.get(k)` whose value domain is only the `int64_t`
    default (here `self.rows`, a class attribute) is boxed, so a miss prints
    None. Bound to a local that is ALSO bound a list, the local keeps its
    declared `MojoList *`: the word is unwrapped for the list consumers
    instead of raising the tagged-word/container refusal. This is the shape
    `module_gen.py`'s own `param_ctypes = self._mangled_signature_ctypes.get(
    bare_mangled)` had, which made `fire.py --dump module_gen.py` refuse."""
    test_gimple_matches_cpython("gimple_dict_get_of_lists", """\
class Table:
    def __init__(self):
        self.rows = {}
    def put(self, k, v):
        self.rows[k] = v
    def lookup(self, k):
        out = []
        out = self.rows.get(k)
        return out

def main():
    t = Table()
    t.put("a", [1, 2])
    t.put("b", [3])
    r = t.lookup("a")
    print(len(r), r[1])
    print(len(t.lookup("b")))
main()
""")


def test_none_list_search_sees_kinds():
    """`l.index(None)`, `l.count(None)` and `l.remove(None)` scan the list's
    kinds row. Before this they lowered to the int siblings with the None
    literal's 0 word, so an int 0 AHEAD of the None matched first:
    `(0, "", None, "abc").index(None)` answered 0 where CPython answers 2
    (corpus `containers/12_in_tuple_str_dict`), and `count` would over-count.
    The kinds row is the only thing that can tell the two slots apart -- the
    word is the same -- so the runtime scans it, the same test
    `mojo_list_contains_none` already uses for `None in l`."""
    test_gimple_matches_cpython("gimple_none_list_search_sees_kinds", """\
def main():
    t = (0, "", None, "abc")
    print(t.index(None))
    print(t.count(None))
    xs = [0, None]
    print(xs.index(None), xs.count(None))
    xs.remove(None)
    print(xs)
    ys = [None, 0, None]
    print(ys.count(None))
    ys.remove(None)
    print(ys)
    print(ys.count(None))
main()
""")


def test_none_dict_slot_read_is_none():
    """`d[k]` of a dict whose value type is unknown reads through
    `mojo_dict_subscript_boxed`, which answers a stored `None` with the
    shared None box and every other slot with its own word. The identity
    test must ask that box's kind: the word compare `x == 0` said False
    for the box (its address is non-zero), so `{"tags": None}["tags"] is
    None` was False (corpus `containers/39_list_of_dicts`). The non-None
    slots pin the other direction -- an int 0, a string, a bool and a
    list are not the None box."""
    test_gimple_matches_cpython("gimple_none_dict_slot_read_is_none", """\
def main():
    d = {"a": 0, "b": 1.5, "c": "x", "d": True, "e": None, "f": [1]}
    print(d["e"] is None)
    print(d["e"] is not None)
    print(d["e"] == None)
    print(d["a"] is None)
    print(d["c"] is None)
    print(d["d"] is None)
    print(d["f"] is None)
    print(d["a"] == 0)
    print(d["e"])
main()
""")


def test_none_word_subscript_read_is_none():
    """`people[0]["tags"] is None` where the list element is read as a dyn
    WORD (`mojo_list_get_boxed` on an 'o' container slot) and the dict
    subscript therefore goes through `mojo_word_subscript`: its stored
    `None` answers as the shared None box (non-zero), so the identity test
    must ask the box's kind (`mojo_word_is_none`, via the maybe-none mark
    the dyn subscript arm now sets). Without the mark both directions
    were backwards -- the stored None read False and a stored int 0 read
    True (`x == 0`). Corpus `containers/39_list_of_dicts` (regressed when
    a dict element of a list literal began storing under the 'o' kind).
    The append-built list pins the same read without the literal, and the
    trailing lines pin the word's other consumers (concat, arithmetic,
    ordering) staying themselves."""
    test_gimple_matches_cpython("gimple_none_word_subscript_read_is_none", """\
def main():
    people = [{"name": "ann", "age": 0, "tags": None}]
    print(people[0]["tags"] is None)
    print(people[0]["tags"] is not None)
    print(people[0]["tags"] == None)
    print(people[0]["age"] is None)
    people.append({"name": "bo", "age": 31, "tags": []})
    print(people[1]["tags"] is None)
    print(people[1]["age"] is None)
    print(people[1]["name"] + "!")
    print(people[1]["age"] + 1)
    print(people[1]["age"] > 30)
main()
""")


def test_global_dict_word_key_read_escapes_by_kind():
    """A subscript read of a MODULE-GLOBAL dict whose key is a raw int WORD
    (an untracked int64 — a parameter here) and whose result escapes the
    frame was re-emitted through the str-key runtime fn with the word cast to
    `char *`: the runtime dereferenced the key as a C string and segfaulted
    inside `_dict_lookup` (BUG-2026-032 — the game's `World._slot_of` shape;
    build, jit and dylib all crashed while the interpreter answered). The
    record the re-emission reads now carries the word under a 'word' kind,
    and every consumer of a record spells the read through the `_kw` twin:
    the escape re-emission (`mojo_dict_slot_boxed_kw`), str
    (`mojo_dict_str_slot_kw`), repr (`mojo_dict_repr_slot_kw`). The in-frame
    read, the local dict and the literal key were always safe and stay here
    as the contrast: the trigger is the VARIABLE word key on a global whose
    read leaves the frame (returned, printed)."""
    test_gimple_matches_cpython("gimple_global_dict_word_key_read_escapes_by_kind", """\
g_map = {}

def put(key):
    g_map[key] = 42

def lookup_a(key):
    if key in g_map:
        return g_map[key]
    return -1

def lookup_b(key):
    return g_map[key]

def show(key):
    print(g_map[key])
    print(str(g_map[key]))
    print(repr(g_map[key]))

def use_in_frame(key):
    x = g_map[key]
    return x + 0

def main():
    k = 2305878743352971935
    put(k)
    print(lookup_a(k))
    print(lookup_b(k))
    show(k)
    print(use_in_frame(k))

main()
""")


def test_dict_word_key_identity_truth_and_double_eq_reads():
    """The word-key record feeds the three RE-READ consumers of
    `_dict_read_src` too: the `is None` identity test, the `== <double>`
    equality and the `if d[k]:` truthiness each re-read the entry through
    `mojo_dict_subscript_tagged` — and a word key recorded under the char*
    spelling crashed the re-read the same way (`d[k] is None` on a local
    dict with a word key segfaulted inside `mojo_dict_subscript_tagged`,
    measured). The record now carries the word with an 'int64_t' key type
    and the re-read goes through the `_kw` twin, which dispatches on the
    word's kind; the boxed answer keeps every value kind's own truth."""
    test_gimple_matches_cpython("gimple_dict_word_key_identity_truth_and_double_eq_reads", """\
def local_reads(key):
    d = {}
    d[key] = 42
    if d[key] is None:
        print("none")
    else:
        print("notnone")
    d[key + 1] = 1.5
    if d[key + 1] == 1.5:
        print("dbl-ok")
    else:
        print("dbl-BAD")
    d[key + 2] = ""
    if d[key + 2]:
        print("truthy")
    else:
        print("falsy")
    d[key + 3] = "text"
    if d[key + 3]:
        print("str-truthy")
    else:
        print("str-falsy")
    print(d[key])

def main():
    k = 7
    local_reads(k)

main()
""")


def test_global_dict_read_keeps_its_value_kind():
    """A subscript read of a MODULE-GLOBAL dict took `_ls_scalar_word`'s
    actual-type-dict branch, which recorded the slot read for the escape
    re-emission but never called `_record_dict_read_src`. Every kind-aware
    consumer of that record -- `is None`, `== <double>`, `== <bool>` and the
    `if d[k]:` truthiness arm -- therefore fell through to word compares,
    which cannot see a double box's value, a bool box's payload or an empty
    string's NUL: `g_d[key] == 1.5` printed False and `if g_d[key]:` on an
    empty string took the truthy arm. The gap was key-shape independent (a
    str key lost the kind the same way), so both shapes are pinned here; the
    typed-value arms need no record, and a local dict already took the main
    path, which is why the wrong answer read as globals-only.
    """
    test_gimple_matches_cpython("gimple_global_dict_read_keeps_its_value_kind", """\
g_w = {}
g_s = {}

def word_key_reads(key):
    g_w[key] = 1.5
    if g_w[key] == 1.5:
        print("dbl-ok")
    else:
        print("dbl-BAD")
    g_w[key] = True
    if g_w[key] == True:
        print("bool-ok")
    else:
        print("bool-BAD")
    g_w[key] = ""
    if g_w[key]:
        print("empty-truthy-BAD")
    else:
        print("empty-falsy")
    g_w[key] = None
    if g_w[key] is None:
        print("none-ok")
    else:
        print("none-BAD")

def str_key_reads():
    g_s["k"] = 1.5
    if g_s["k"] == 1.5:
        print("str-dbl-ok")
    else:
        print("str-dbl-BAD")
    g_s["k"] = True
    if g_s["k"] == True:
        print("str-bool-ok")
    else:
        print("str-bool-BAD")
    g_s["k"] = ""
    if g_s["k"]:
        print("str-empty-truthy-BAD")
    else:
        print("str-empty-falsy")
    g_s["k"] = None
    if g_s["k"] is None:
        print("str-none-ok")
    else:
        print("str-none-BAD")

def main():
    word_key_reads(2305878743352971935)
    str_key_reads()

main()
""")


def test_textwrap_indent_matches_cpython():
    """`textwrap.indent` is the sibling runtime helper of `dedent` above (same reason: the
    module is not compiled into the binary). `Tools/c-analyzer/c_parser/_regexes.py` calls it
    at import — `text = textwrap.indent(text, indent)` — and with no arm the call fell to the
    unresolved-module stub, so the next read off `text` raised `AttributeError: indent` at
    startup. The corpus is the default predicate's corners: a blank and a whitespace-only line
    are NOT prefixed, `\\r\\n` is one terminator, a missing trailing newline still prefixes the
    last line, empty and all-blank inputs, an empty prefix, and the `'    ' * level` spelling
    the c-analyzer uses."""
    test_gimple_matches_cpython("gimple_textwrap_indent_matches_cpython", r"""
import textwrap

def indent(text, prefix):
    return textwrap.indent(text, prefix)

cases = [
    ("", "> "),
    ("\n", "> "),
    ("   \n", "> "),
    ("   ", "> "),
    ("a\nb\n", "> "),
    ("a\n\n  \nb\n", ".."),
    ("a\r\nb", "-"),
    ("a\r\nb\r\n", "-"),
    ("no newline", "    "),
    ("  already  \n", "x"),
    ("\ta\n\t\n\tb\n", "--"),
    ("a\nb", ""),
]
for text, prefix in cases:
    print(repr(indent(text, prefix)))

level = 2
print(repr(textwrap.indent("x\ny", "    " * level)))
""")


def test_textwrap_dedent_matches_cpython():
    """`textwrap.dedent` is a runtime helper (the module itself is not compiled into the
    binary, so the call used to raise NotImplementedError; c_common/tables.py runs it at
    import). The corpus is the rule's corners: tabs and spaces share no margin, a blank
    or whitespace-only line normalises to empty, a ragged margin, no trailing newline,
    a single line, empty and all-blank input, and a margin set by the SMALLEST line."""
    test_gimple_matches_cpython("gimple_textwrap_dedent_matches_cpython", r"""
import textwrap

cases = [
    "",
    "   ",
    "\n",
    "\n\n   \n",
    "hello",
    "  hello",
    "    a\n    b\n",
    "    a\n      b\n    c",
    "  a\n\n  b",
    "  a\n   \n  b\n",
    "\ta\n\tb\n",
    "\ta\n  b\n",
    "  a\n\tb\n",
    "    a\n  b\n      c\n",
    "\n    first\n      second\n    third\n  ",
    "x\n  y\n",
    "  \t a\n  \t b",
    "  \t a\n  \tb",
    "no margin\n  indented\n",
    "   trailing space   \n   next   \n",
]
for c in cases:
    print(repr(textwrap.dedent(c)))
""")


def test_mixed_return_none_string_and_set_arms():
    """A function whose return arms mix a `str` (which may be None, the NULL word), a bool and
    a set returns the TAGGED word, and each arm renders by its kind at the call site:
    `None` for a NULL string (it used to be a 'p' box around NULL, which crashed the
    consumer), the string itself, `True`, and a set as `{...}` (a raw set pointer used to
    print as its address). The shape is `c_common/scriptutil.normalize_selection`'s."""
    test_gimple_matches_cpython("gimple_mixed_return_none_string_and_set_arms", """\
def pick(sel: str, which: int):
    if which == 0:
        return sel
    if which == 1:
        return True
    if which == 2:
        return {'only'}
    return sel

print(pick(None, 0))
print(pick('a', 0))
print(pick('x', 1))
print(pick('x', 2))
print(pick(None, 3))
""")


def test_param_annotation_contradicted_by_the_body():
    """A parameter whose annotation the body CONTRADICTS is the tagged word.

    `def normalize_selection(selected: str, ...)` is CPython's own
    `Tools/c-analyzer/c_common/scriptutil.py` shape: an annotation says `str`,
    and the body rebinds the name to a LIST (`selected = [selected]`) and
    compares it to `None`/`True`/`False`. Before, the slot stayed `char *` for
    its whole life, so the list pointer went through the string slot (every
    later string operation read the list struct's bytes) and a `True` argument
    arrived as its stringified spelling -- wrong values at exit 0.

    The fix makes the slot the tagged `int64_t` word, boxes the arguments by
    kind at the call site, appends a box word to a list under its runtime kind,
    and asks the runtime for membership against a word needle. The two arms a
    `frozenset` repr cannot spell (this runtime has no frozen marker) are
    compared by sorted CONTENT against CPython; every other line is the value
    itself. The extra functions pin the general rule, not just the reported
    shape: `int` -> list, `str` -> int, and a same-kind `str` rebound must keep
    its ordinary string type."""
    test_gimple_matches_cpython("gimple_param_annotation_contradicted_by_body", """\
def as_int(n: int):
    n = [n]
    return n

def as_str(s: str):
    s = 3
    return s

def as_dict(x: list):
    x = {"a": 1}
    return x

def same_kind(c: str):
    c = c + "!"
    return c

def normalize_selection(selected: str, *, possible=None):
    if selected in (None, True, False):
        return selected
    elif isinstance(selected, str):
        selected = [selected]
    elif not selected:
        return ()
    return frozenset(selected)

print(as_int(5))
print(as_str("abc"))
print(as_dict([1]))
print(same_kind("x"))
print(normalize_selection(None))
print(normalize_selection(True))
print(normalize_selection(False))
print(normalize_selection(selected=True))
print(normalize_selection([]))
print(sorted(normalize_selection("")))
print(sorted(normalize_selection("a")))
print(sorted(normalize_selection(selected="ab")))
""")


def test_untyped_parameter_word_kind_not_recovered():
    """The UNANNOTATED twin of `test_param_annotation_contradicted_by_the_body`.

    `def normalize_selection(selected, ...)` (no annotation) with a body
    that rebinds the name to a list (`selected = [selected]`) and compares
    it to `None`/`True`/`False` must get the same tagged `int64_t` word as
    the annotated shape: the slot's kind is proven by the BODY, not by an
    annotation. Before, usage inference typed the slot `MojoList *` (the
    body iterates/frozensets it) and every reader split over that:
    `None`/`True`/`False` arrived as their raw word bits (printed `0`/`1`/`0`
    instead of their values) and a `''` argument segfaulted, while the
    definition's word body and the declaration's pointer slot disagreed.

    The binding-estimator reconcile that corrects a container-KIND error
    (`list` vs `set`) must not treat that deliberate `int64_t` as a usage
    guess to overwrite — the same declaration/definition split the annotated
    fix closes. The two arms a `frozenset` repr cannot spell are compared by
    sorted CONTENT against CPython, as in the annotated twin.
    """
    test_gimple_matches_cpython("gimple_untyped_parameter_word_kind_not_recovered", """\
def normalize_selection(selected, *, possible=None):
    if selected in (None, True, False):
        return selected
    elif isinstance(selected, str):
        selected = [selected]
    elif not selected:
        return ()
    return frozenset(selected)

print(normalize_selection(None))
print(normalize_selection(True))
print(normalize_selection(False))
print(sorted(normalize_selection('')))
print(sorted(normalize_selection('a')))
""")


def test_none_held_in_local_with_if_join_is_none_needle():
    """Flow-sensitive None tracking at if/while/try join points: a local that
    is None on some paths and reassigned on others must still be treated as
    None on the paths where it remains None."""
    test_gimple_matches_cpython("gimple_none_held_if_join", """\
def main():
    n = None
    if len("ab") > 5:
        n = 1
    print(n in ["a", None])
main()
""")


def test_none_held_in_a_reassigned_local_is_a_needle_by_value():
    """A local bound to None on one path and to a scalar on another is ANSWERED
    BY ITS RUNTIME VALUE, not by a static "None on some path" claim.

    A word local cannot spell None and 0 apart, so the flow-sensitive state
    used to force the None needle whenever ANY path left the local None: with
    the branch taken (`n = 1`) `n in ["a", 1]` answered False and `n in
    ["a", None]` answered True, both backwards. The local is now a box-holding
    word (the shared None box on the None path, an int box on the other), and
    every needle/key arm asks the word's runtime kind. Covers an if join in
    both directions, a while join, a try/except join, and set and dict
    membership, plus `.add`/`.discard` of such a local."""
    test_gimple_matches_cpython("gimple_none_reassigned_local_needle_by_value", """\
def check_taken():
    n = None
    if len("ab") > 1:
        n = 1
    print(n in ["a", 1], n in ["a", None])

def check_not_taken():
    n = None
    if len("ab") > 5:
        n = 1
    print(n in ["a", 1], n in ["a", None])

def check_while():
    n = None
    i = 0
    while i < 2:
        n = 1
        i += 1
    print(n in ["a", 1])

def check_try():
    n = None
    try:
        n = 1
        raise ValueError("x")
    except ValueError:
        pass
    print(n in ["a", 1])

def check_set():
    n = None
    if len("ab") > 1:
        n = 1
    s = {0, 1}
    print(n in s, n in {None})

def check_set_add():
    n = None
    if len("ab") > 1:
        n = 1
    s = set()
    s.add(n)
    print(len(s), 1 in s, None in s, 0 in s)

def check_set_add_none():
    n = None
    if len("ab") > 5:
        n = 1
    s = {0}
    s.add(n)
    print(len(s), None in s, 0 in s)
    s.discard(n)
    print(len(s), None in s, 0 in s)

def check_dict_taken():
    n = None
    if len("ab") > 1:
        n = 1
    d = {0: "zero", 1: "one"}
    print(n in d, n in {0: "zero"})

def check_dict_not_taken():
    n = None
    if len("ab") > 5:
        n = 1
    d = {0: "zero"}
    print(n in d)

def main():
    check_taken()
    check_not_taken()
    check_while()
    check_try()
    check_set()
    check_set_add()
    check_set_add_none()
    check_dict_taken()
    check_dict_not_taken()

main()
""")


def test_none_held_in_a_reassigned_local_keys_a_dict_by_value():
    """The same box-holding local used as a DICT KEY: `d[k]`, `d.get(k)`,
    `d[k] = v`, `d.pop(k)` and `del d[k]` must select the None-key domain
    (keykind 3) exactly when the runtime word is the None box, and the int key
    otherwise.

    `mojo_dict_key_word` answers the static None-key sentinel for the None box,
    and every dict probe recognises it by address (see `_none_probe_key`), so
    one lowering serves both paths. The final `pop` before the `del` pins the
    deletion rehash: a keykind-3 slot hashed as its empty `_ikey_lazy` text
    moved to a bucket no None probe visits, so the present None key raised
    KeyError after any other entry had been removed."""
    test_gimple_matches_cpython("gimple_none_reassigned_local_dict_key", """\
def main():
    k = None
    if len("ab") > 1:
        k = 1
    d = {None: "none", 0: "zero", 1: "one"}
    print(d[k], d.get(k))
    d[k] = "set"
    print(d[k], d[None], d[1], len(d))
    k2 = None
    if len("ab") > 5:
        k2 = 1
    print(d[k2], d.get(k2))
    print(d.pop(k))
    print(len(d), 1 in d)
    del d[k2]
    print(len(d), None in d)
    try:
        print(d[None])
    except KeyError as e:
        print("key", e)
main()
""")


def test_none_held_beside_an_unproven_binding_is_a_needle_by_value():
    """A local bound to None beside a binding the compiler cannot PROVE (a
    call to a function whose return type the local scan has no literal proof
    for) must be the same box-holding word as the proven scalar/container
    shapes: its None store is `mojo_box_none()`, not the bare word 0.

    The declaration pass joined such a name to a SCALAR slot from the
    unproven binding (the int64_t unknown default, `_Bool` for a bool-typed
    call) while `mixed_value_locals` deliberately excluded it, so the None
    store took the ordinary word arm and flattened the None box to 0 and the
    membership read classified that 0 as the INTEGER 0:
    `n in [1, None]` answered False, and `d[n]` read the 0 key. Both
    directions of the if are covered, the call-first binding order, a
    bool-typed call, and a struct-pointer binding (the unproven shape that is
    a genuine POINTER, where None stays the NULL the slot already spells and
    member reads are unchanged).
    """
    test_gimple_matches_cpython("gimple_none_beside_unproven_binding_needle", """\
def f(x):
    return x

def w(x):
    return x > 0

class S:
    def __init__(self, a):
        self.a = a

def mk(x):
    return S(x)

def main():
    n = None
    if len("ab") > 5:
        n = f(1)
    print(n in [1, None], n in [0], n == None)

    m = None
    if len("ab") > 1:
        m = f(1)
    print(m in [1, None], m in [0], m == None)

    q = f(1)
    if len("ab") > 5:
        q = None
    print(q in [1, None], q in [0], q == None)

    d = {None: "none", 0: "zero", 1: "one"}
    k = None
    if len("ab") > 5:
        k = f(1)
    print(d[k], k in d)

    b = None
    if len("ab") > 1:
        b = w(5)
    print(b in [True, None], b in [0], b == None)

    s = None
    if len("ab") > 5:
        s = mk(3)
    if s is None:
        print("none")
    else:
        print(s.a)

main()
""")


def test_none_member_of_a_set_is_not_the_int_zero():
    """A set's `None` member has its own slot tag (3): `0 in {None, 1}` is
    False, `None in {0}` is False, `None in {None, 0}` is True, and a None
    local used as a needle against `{0, 1}` is False."""
    test_gimple_matches_cpython("gimple_set_none_member_distinct_from_zero", """\
def main():
    s = {None, 1}
    print(0 in s, None in s)
    t = {0, 1}
    print(None in t)
    n = None
    print(n in t)
    u = {None, 0}
    print(None in u, 0 in u, len(u))
    v = set()
    v.add(None)
    v.add(None)
    print(len(v), None in v, 0 in v)

main()
""")


def test_none_member_of_a_dict_is_not_the_int_zero():
    """A dict's `None` key is distinct from int 0: `0 in {None: 1}` is
    False, `None in {0: 1}` is False, `None in {None: 0}` is True."""
    test_gimple_matches_cpython("gimple_dict_none_member_distinct_from_zero", """\
def main():
    d = {None: 1, "a": 2}
    print(0 in d, None in d)
    t = {0: 1}
    print(None in t)
    n = None
    print(n in t)
    u = {None: 0}
    print(None in u, 0 in u, len(u))

main()
""")


def test_none_set_member_survives_discard_algebra_and_growth():
    """A set's `None` member (tag 3) is removed only by `.discard(None)`, and
    survives the set algebra and a table that has grown past its first
    capacity. `.discard(None)` used to lower to the bare word 0 and discard
    the int 0 slot instead, and `&` / `-` dropped the None member outright
    (the operator forms in mojo_set_intersection/mojo_set_difference had no
    tag-3 arm; union did)."""
    test_gimple_matches_cpython("gimple_none_set_member_discard_algebra", """\
def main():
    s = {None, 1}
    s.add(None)
    s.discard(None)
    print(None in s, len(s), 1 in s)
    t = {0, 1}
    t.discard(None)
    print(0 in t, None in t, len(t))
    big = {i for i in range(20)}
    big.add(None)
    print(None in big, 0 in big, 19 in big, len(big))
    print(None in (big | {5}), None in (big & {5}), None in (big - {5}))
    print(None in big.copy(), 0 in big.copy())
    big.discard(None)
    print(None in big, 0 in big, len(big))
    n = None
    s2 = {None, 0, 1}
    s2.discard(n)
    print(None in s2, 0 in s2, len(s2))
    m = None
    u = {None, 2}
    u.remove(m)
    print(None in u, len(u))
    w = {None, 3}
    k = None
    w.add(k)
    print(len(w), None in w)

main()
""")


def test_none_set_iteration_keeps_the_none_member():
    """Iterating a set that holds `None` yields the None member, not the
    int 0 its tag-3 slot spells through the int accessor: `for x in {None}`
    printed `0` (and `x == None` was False) while `None in s` was True, and
    a set comprehension over such a set rebuilt it with a 0 member instead
    of a None member. The iteration target is now the boxed word
    (`mojo_set_iter_val_boxed`), marked boxed/maybe-none like a kinded
    list's target. Output is order-insensitive counts: a multi-element
    set's iteration order is CPython-hash-dependent."""
    test_gimple_matches_cpython("gimple_set_iteration_keeps_none_member", """\
def main():
    for x in {None}:
        print(x)
    s = {None}
    for x in s:
        print(x == None, x is None)
    t = {None, 0, 1}
    n_none = 0
    n_zero = 0
    for x in t:
        if x is None:
            n_none += 1
        elif x == 0:
            n_zero += 1
    print(n_none, n_zero, len(t))
    c = {x for x in t}
    print(len(c), None in c, 0 in c, 1 in c)
    lst = [x for x in t]
    print(len(lst), None in lst, 0 in lst)
    n2 = None
    w = {n2, 2}
    print(None in w, 0 in w, len(w))
    cnt = 0
    for x in c:
        if x is None:
            cnt += 1
    print(cnt)

main()
""")


def test_module_scope_set_iteration_keeps_the_none_member():
    """A set bound to a MODULE-SCOPE name and iterated at module scope must
    yield its None member as None, not as the int 0 its tag-3 slot spells
    through the int accessor: the global read minted a fresh temp with no
    `_set_elem_kinds` row, so `set_may_contain_none` said False for `s =
    {None}` and its `.add(None)` / alias shapes. Expected output is CPython's
    on the same source (the oracle). Output is order-insensitive counts for
    the multi-element set, since set iteration order is hash-dependent."""
    test_gimple_matches_cpython("gimple_module_scope_set_iteration_keeps_none_member", """\
s_lit = {None}
for x in s_lit:
    print(x)

s_cmp = {None}
for x in s_cmp:
    print(x == None, x is None)

s_add = {1}
s_add.add(None)
n_none = 0
n_one = 0
for x in s_add:
    if x is None:
        n_none += 1
    elif x == 1:
        n_one += 1
print(n_none, n_one)

s_empty = set()
s_empty.add(None)
for x in s_empty:
    print(x)

s_alias = {None}
t_alias = s_alias
for x in t_alias:
    print(x)

# Controls: the shapes already correct must stay so.
for x in {None}:
    print(x)
print(0 in {None, 1}, None in {None, 1})
d = {None: 1}
for k in d:
    print(k)
l = [None]
for x in l:
    print(x)
for x in {"a"}:
    print(x)
for x in {b"a"}:
    print(x)

def main():
    s = {None}
    for x in s:
        print(x)

main()
""")


def test_copy_of_a_tagged_none_keeps_it():
    """`x = h(0)` kept the None box, but the copy `y = x` unwrapped it to the
    plain word: `y is None` was True for the integer 0, and a copy of None
    printed `0`. A copy of a name bound to a mixed-return call stays tagged."""
    test_gimple_matches_cpython("gimple_copy_of_a_tagged_none", """\
def h(n):
    if n == 0:
        return 0
    return None

def main():
    x = h(0)
    y = x
    print(y)
    print(y is None)
    z = h(1)
    w = z
    print(w)
    print(w is None)
main()
""")


def test_none_beside_a_scalar_arm_returns_the_tagged_word():
    """A function that returns `None` on one path and a literal or a
    comparison on another used to return the NULL word for `None`, which is
    also the integer 0: `print(f(0))` showed `0`, `h(0) is None` was True and
    `h(1) is None` agreed with it. `None` is now the shared None box in such a
    function (`infra_infer._return_arms_are_int_or_none`), and `h(0) == 0`
    stays True while `h(0) is None` is False."""
    test_gimple_matches_cpython("gimple_none_beside_a_scalar_arm", """\
def f(n):
    if n > 0:
        return 5
    return None

def g(n):
    if n > 5:
        return n > 7
    return None

def h(n):
    if n == 0:
        return 0
    return None

def main():
    print(f(1))
    print(f(0))
    print(f(1) is None)
    print(f(0) is None)
    x = f(0)
    if x is None:
        print("none")
    else:
        print("val", x)
    print(g(9), g(6), g(1))
    print(h(0), h(1))
    print(h(0) is None, h(1) is None)
    print(h(0) == 0)
    print(f(1) + 1)
main()
""")


def test_forwarded_tagged_box_survives_the_hop():
    """A parameter holding a tagged word (a bool/None literal reached its own
    call site) that is FORWARDED to another function's unannotated parameter
    lost its box at that hop: `g(x, False)` inside `h(x)` with `h(True)` called
    `g` with the bare word, and `print(a)` printed `1` where CPython prints
    `True`. The destination parameter is now tagged too
    (`infra_infer.forwarded_tagged_dest_names`), at module level and in nested
    defs alike; a nested def two levels down also gets its literal evidence
    (`module_gen._gmi_scope_call_edges`), and a kept tag survives the boxing
    of the next argument (`emit_infra._box_param_call_args`).

    The forwarding of a `None` default into `_isdir(dir_fd)` (the `glob`
    shape `forwarded_param_names` records) and an arithmetic destination must
    keep CPython's output too."""
    test_gimple_matches_cpython("gimple_forwarded_tagged_box_top_level", """\
def g(a, b):
    print(a, b)

def h(x):
    g(x, False)

def main():
    h(True)
main()
""")
    test_gimple_matches_cpython("gimple_forwarded_tagged_box_nested", """\
def main():
    def h(x):
        def g(a, b):
            print(a, b)
        g(x, False)
    h(True)
main()
""")
    test_gimple_matches_cpython("gimple_forwarded_tagged_box_arithmetic_dest", """\
def g(a, b):
    print(a + 1, b)

def h(x):
    g(x, False)

def main():
    h(True)
main()
""")
    test_gimple_matches_cpython("gimple_forwarded_none_default_reaches_is_none", """\
def _isdir(p, dir_fd):
    if dir_fd is None:
        return 'none ' + p
    return 'fd'

def _glob2(d, pat, dir_fd, dironly):
    return _isdir(d, dir_fd)

def main():
    print(_glob2('r', '**', None, False))
    print(_glob2('r', '**', 3, False))
main()
""")


def test_struct_init_zeroes_storage_before_setting_type_id():
    """A struct/class _init must memset its storage to zero BEFORE writing
    __mojo_type_id and registering the runtime tag. Reversing that order
    (memset after) wipes the type id, so tag-based dispatch, attribute
    lookup and repr see an uninitialised/untagged instance. Regression for
    CODEGEN_runner_regressions_after_system_struct_collision_commit."""
    global _PASS, _FAIL
    from gimple_codegen import compile_to_gimple
    name = "gimple_struct_init_zeroes_storage_before_setting_type_id"
    try:
        c = compile_to_gimple("""\
class C:
    pass

def main():
    o = C()
""", do_imports=False, filename='initorder.py')
        m = re.search(r'(static void _init_C \(C \* _p\)\n\{.*?\n\})', c, re.S)
        if not m:
            raise AssertionError("no _init_C definition found")
        body = m.group(1)
        memset_i = body.find('memset (_p, 0, sizeof(C));')
        tag_i = body.find('_p->__mojo_type_id')
        if memset_i < 0:
            raise AssertionError(f"no memset in _init_C:\n{body}")
        if tag_i < 0:
            raise AssertionError(f"no __mojo_type_id in _init_C:\n{body}")
        if memset_i > tag_i:
            raise AssertionError(
                f"memset must precede __mojo_type_id in _init_C:\n{body}")
        print(f"PASS  {name}")
        _PASS += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def test_and_chain_with_a_bool_call_and_an_empty_list_caller():
    """Two defects, one shape. `args and hasattr(args[-1], 'op')` / `lines and
    lines[-1].endswith(':')`: the right operand's type was estimated as an
    unknown word, so the chain kept the list's pointer type and stored the
    bool into it (`(MojoList *)1`). And `f([])` was recorded as a call site
    passing a list of INTS, which made the `list[str]` parameter kind-mixed
    and its element read a boxed word cast to `char *`: every answer came out
    False (`plain` / `closed`) with exit 0."""
    test_gimple_matches_cpython("gimple_and_chain_bool_call_empty_list_caller", """\
class N:
    def __init__(self, op):
        self.op = op

def last_is_star(args: list) -> str:
    if args and hasattr(args[-1], 'op') and getattr(args[-1], 'op') == '**':
        return "star"
    return "plain"

def ends(lines: list[str]) -> str:
    if lines and lines[-1].endswith(':'):
        return "open"
    return "closed"

def main():
    print(last_is_star([]))
    print(last_is_star([N('**')]))
    print(last_is_star([N('+')]))
    print(ends([]))
    print(ends(["a", "b:"]))
    print(ends(["a"]))

main()
""")


def test_list_str_param_read_wrong_after_empty_list_caller():
    """`e: list[str] = []` then `ends(e)`: the empty list VARIABLE was recorded
    as a list of ints (the annotation's element type was not read), which made
    the `list[str]` parameter kind-mixed and its element read a boxed word cast
    to `char *` (always False). CPython prints `closed` then `open`."""
    test_gimple_matches_cpython("gimple_list_str_param_read_wrong_after_empty_list_caller", """\
def ends(lines: list[str]) -> str:
    if lines and lines[-1].endswith(':'):
        return "open"
    return "closed"

def main():
    e: list[str] = []
    print(ends(e))
    print(ends(["a", "b:"]))

main()
""")


def test_and_chain_with_a_classmethod_bool_call_does_not_run_len_on_a_bool():
    """`xs and Lat.is_x(t)` where `is_x` is a classmethod declared `-> bool`:
    `_quick_type` answered the unknown word for a `Class.method(...)` callee,
    so the chain kept the LEFT operand's list pointer type, stored the bool
    into it (`(MojoList *)1`) and the next truth test ran `mojo_list_len` on
    address 1 -- SIGSEGV. Real: the self-hosted compiler's own
    `_release_transient_cstr_args` (`arg_pairs and TypeLattice.is_dict(...)`)
    crashed stage2 on module_loader.py. CPython prints `1 0 0 1 0 0`."""
    test_gimple_matches_cpython("gimple_and_chain_classmethod_bool_call", """\
class Lat:
    @classmethod
    def is_x(cls, t: str) -> bool:
        return t == 'x'

def test(xs: list[str], t: str) -> int:
    if xs and Lat.is_x(t):
        return 1
    return 0

def pick(xs: list[str], t: str) -> int:
    d = xs[0] if (xs and Lat.is_x(t)) else None
    if d is None:
        return 0
    return 1

def main():
    print(test(['a'], 'x'))
    print(test([], 'x'))
    print(test(['a'], 'y'))
    print(pick(['a'], 'x'))
    print(pick([], 'x'))
    print(pick(['a'], 'y'))

main()
""")


def test_and_chain_with_a_bool_call_on_a_class_defined_later():
    """The same chain when the predicate's class is not registered yet at the
    point the `and` is lowered (defined after its use, or in a sibling module
    compiled later in an import cycle -- `TypeLattice.is_dict` in
    `_release_transient_cstr_args`). The right operand's type is then an
    unknown word, and the chain used to keep the LEFT list's pointer type and
    store the bool into it (`(MojoList *)1`; `mojo_list_len` SIGSEGV). It is a
    word now, tested through `mojo_truthy_word`."""
    test_gimple_matches_cpython("gimple_and_chain_bool_call_class_defined_later", """\
def test(xs: list[str], t: str) -> int:
    if xs and Lat.is_x(t):
        return 1
    return 0

def pick(xs: list[str], t: str) -> str:
    r = xs and Lat.is_x(t)
    if r:
        return "yes"
    return "no"

class Lat:
    @classmethod
    def is_x(cls, t: str) -> bool:
        return t == 'x'

def main():
    print(test(['a'], 'x'))
    print(test([], 'x'))
    print(test(['a'], 'y'))
    print(pick(['a'], 'x'))
    print(pick([], 'x'))
    print(pick(['a'], 'y'))

main()
""")


def test_repr_of_struct_union_return_results_and_their_list():
    """A function whose returns mix UNRELATED struct types (`Node` on one path,
    `Leaf` on another) returns a word holding a RAW struct pointer. Callers read
    it as an integer: `append` recorded an int slot kind, so `repr` of the list
    chose `mojo_repr_list_ints` and printed addresses, and `repr(call())` printed
    the address through `mojo_repr_word`. Real: the self-hosted compiler's own
    `repr(Parser(...).parse_module())` -- stage2 wrote `.ast` as `[4365682528]`
    for every input. The call result is now marked struct-union (the
    `_ret_struct_union` set, `_word_mark_struct_union`): `append` stores a plain
    slot with element type `void *` (so `repr` of the list walks it by type
    tag) and `repr(call())` dispatches on the object's own tag. A base and its
    subclass are not a union and are untouched. A function that only passes a
    union call through (`return pick(flag)`, `return self.parse_stmt()`) is a
    union itself, resolved by a fixpoint."""
    test_gimple_matches_cpython("gimple_repr_struct_union_returns", """\
from dataclasses import dataclass

@dataclass
class Leaf:
    name: str
    line: int = 0

@dataclass
class Node:
    name: str
    kids: list
    ret: object = None

class Parser:
    def __init__(self):
        self.pos = 0
    def parse_stmt(self):
        self.pos += 1
        if self.pos == 1:
            return Node('main', [Leaf('a', 2), Leaf('b', 3)])
        return Leaf('z')
    def parse_module(self) -> list:
        stmts = []
        while self.pos < 2:
            stmts.append(self.parse_stmt())
        return stmts

def pick(flag):
    if flag:
        return Node('p', [])
    return Leaf('q', 7)

def wrap(flag):
    return pick(flag)

class Top:
    def __init__(self):
        self.p = Parser()
    def first(self):
        if self.p.pos > 5:
            return Leaf('late')
        return self.p.parse_stmt()

def main():
    p = Parser()
    print(repr(p.parse_stmt()))
    ast = p.parse_module()
    print(repr(ast))
    print(repr(pick(True)))
    print(repr(pick(False)))
    xs = []
    xs.append(pick(True))
    xs.append(pick(False))
    print(repr(xs))
    print(len(xs))
    ys = []
    ys.append(wrap(True))
    ys.append(wrap(False))
    ys.append(Top().first())
    print(repr(ys))
    print(repr(wrap(False)))

main()
""")


def test_parser_shaped_node_list_none_returns_keep_struct_reprs():
    """The parser's own shape: `_parse_stmt` returns a node of one of several
    struct types, a LIST of nodes, or `None`; a helper appends the node, or
    extends with the list, into a list parameter; the caller reprs the result.
    Three defects, one program. Return inference answered the LAST arm's type
    (`Leaf *`) for arms `Node *`, `MojoList *`, `None`, `Leaf *`, so the local
    bound to the call was `Leaf *` and `isinstance(r, list)` on it was a constant
    false: the list was APPENDED as one element (4 elements, CPython 5). The
    struct-pointer words were stored under the int slot kind, so the runtime's
    list walker printed them as addresses. The runtime int/boxed repr now asks the
    modules' registered struct-repr hooks (`mojo_register_struct_repr`) before it
    spells a word as digits. Stage2's `.ast` was `[4365682528]` for this reason."""
    test_gimple_matches_cpython("gimple_parser_shaped_node_list_none_returns", """\
from dataclasses import dataclass

@dataclass
class Leaf:
    name: str
    line: int = 0

@dataclass
class Node:
    name: str
    kids: list
    ret: object = None

class P:
    def __init__(self):
        self.n = 0
    def stmt(self):
        self.n += 1
        if self.n == 1:
            return Node('a', [])
        if self.n == 2:
            return [Leaf('x'), Leaf('y')]
        if self.n == 3:
            return None
        return Leaf('z')
    def into(self, out: list):
        r = self.stmt()
        if r is None:
            return
        if isinstance(r, list):
            out.extend(r)
        else:
            out.append(r)
    def module(self) -> list:
        out = []
        while self.n < 5:
            self.into(out)
        return out

def main():
    ast = P().module()
    print(repr(ast))
    print(len(ast))

main()
""")


def test_struct_union_word_is_none_matches_cpython():
    """`r = self.pick(k)` where `pick` is a METHOD returning one of several
    unrelated struct types or `None`: the return slot is a word marked
    struct-union, and its `None` arm is the SHARED NONE BOX (`mojo_box_none()`),
    not the bare word 0. The local that binds a method call result keeps that
    box (`r = _t1` in the generated C), so the identity lowering -- which
    unboxed only the `None` LITERAL to 0 -- compared `r` with 0, answered all
    four None tests backwards for the None arm (`r is None` False, `r is not
    None` True, `r == None` False, `r != None` True), and appended a spurious
    `None` element to a list built from such a call. Real: the compiled parser
    appended a spurious `None` node to its statement list
    (`gimple_parser_shaped_node_list_none_returns`). `_lbt_boxed_none_compare`
    now takes a struct-union word the same way it takes a MAYBE_NONE one: the
    answer is the box's kind (`mojo_word_is_none`)."""
    test_gimple_matches_cpython("gimple_struct_union_word_is_none", """\
from dataclasses import dataclass

@dataclass
class Pos:
    line: int

@dataclass
class Tok:
    text: str

class P:
    def __init__(self):
        self.n = 0
    def pick(self, kind):
        if kind == 0:
            return Pos(1)
        if kind == 1:
            return Tok('t')
        return None
    def probe(self, kind):
        r = self.pick(kind)
        print(r is None, r is not None, r == None, r != None)
        if r is None:
            print('none arm')
        else:
            print('struct arm')

def main():
    p = P()
    p.probe(0)
    p.probe(1)
    p.probe(2)
    r = p.pick(2)
    if r is None:
        print('skipped the None arm')
    if p.pick(0) is not None:
        print('kept the struct arm')

main()
""")


def test_struct_union_with_a_none_arm_bound_locally_matches_cpython():
    """`r = node(kind)` where `node` is a PLAIN FUNCTION whose returns mix two
    unrelated struct types and `None`: the local is the struct-union word (a raw
    struct pointer on the struct arms, the shared None box on the `None` arm),
    and every renderer must see that.

    The callee is in BOTH `_ret_struct_union` (two unrelated struct roots plus
    a `None` arm) and `_ret_boxed_word_funcs` (`emit_stmts`' return handler
    records it because the `None` arm IS a box). `_emit_call` ran both marks,
    and the box one won the bind: the assignment took `_word_bind_box`'s
    UNBOX path (`r = mojo_box_word (<call>)`), which turned the None box into
    its bare 0 bits and left `r` a word with no facts, so

        repr(r)   -> the struct pointer's ADDRESS (4306440848), `0` for None
        str(r)    -> the same address
        r == None -> False (only `is None`, which asks the box, was right)
        [r]       -> [0] for the None arm

    where CPython prints `Pos(line=1)`, `None`, True, `[None]`. The method form
    of the same three arms kept the word (a method result never consulted the
    boxed-word set) but still rendered its `None` arm as `<object at 0x...>`:
    `_repr_value`'s struct-union arm dispatched the BOX through the type-tag
    switch, which read the box header as a tag. Both halves are pinned here,
    because the doc's `## Done when` is "the repro prints exactly what CPython
    prints, both when the callee is a plain function and when it is a method".

    The list rows are the ones `returns_struct_union` was introduced for
    (`gimple_repr_struct_union_returns`): a union word appended to a list has
    to render each arm by its own type."""
    test_gimple_matches_cpython("gimple_struct_union_plus_none_local", """\
from dataclasses import dataclass

@dataclass
class Pos:
    line: int

@dataclass
class Tok:
    text: str

def node(kind):
    if kind == 0:
        return Pos(1)
    if kind == 1:
        return Tok('t')
    return None

def probe(kind):
    r = node(kind)
    print(repr(r))
    print(r)
    print(r is None, r is not None, r == None, r != None)
    xs = [r]
    print(repr(xs))
    ys = []
    ys.append(r)
    print(repr(ys))

class P:
    def __init__(self):
        self.n = 0
    def pick(self, kind):
        if kind == 0:
            return Pos(1)
        if kind == 1:
            return Tok('t')
        return None
    def probe(self, kind):
        r = self.pick(kind)
        print(repr(r))
        print(r)
        print(r is None, r is not None, r == None, r != None)
        xs = [r]
        print(repr(xs))

def main():
    probe(0)
    probe(1)
    probe(2)
    p = P()
    p.probe(0)
    p.probe(1)
    p.probe(2)
    if node(2) is None:
        print('the None arm is None')
    if node(0) is not None:
        print('the struct arm is not None')
    print(repr(node(0)))
    print(node(1))

main()
""")


def test_struct_union_str_consults_the_arm_dunder_str():
    """`str(r)` / `print(r)` of a STRUCT-UNION word (`r = pick(kind)`, where
    `pick` returns two unrelated dataclasses that each define `__str__`) must
    answer with the arm's own `__str__`, as CPython's `str()` does. The word is a
    raw struct pointer, so the run-time type-tag dispatch decides the arm; that
    dispatch used to be REPR-only (`_mojo_dispatch_repr_owned`) and printed the
    reflected field dump `A(n=1)` where CPython prints `A-str:1`. `repr(r)` was
    already right and is pinned alongside it. Both the plain-function and the
    method form are checked, and so is a struct arm with no `__str__`, which
    must keep its repr."""
    test_gimple_matches_cpython("gimple_struct_union_str_arm_dunder", """\
from dataclasses import dataclass

@dataclass
class A:
    n: int
    def __str__(self):
        return 'A-str:' + str(self.n)

@dataclass
class B:
    m: int
    def __str__(self):
        return 'B-str:' + str(self.m)

@dataclass
class C:
    k: int

def pick(kind):
    if kind == 0:
        return A(1)
    if kind == 1:
        return B(2)
    return C(3)

def probe(kind):
    r = pick(kind)
    print(str(r))
    print(r)
    print(repr(r))

class P:
    def pick(self, kind):
        if kind == 0:
            return A(1)
        return B(2)
    def probe(self, kind):
        r = self.pick(kind)
        print(str(r))
        print(r)
        print(repr(r))

def main():
    probe(0)
    probe(1)
    probe(2)
    p = P()
    p.probe(0)
    p.probe(1)

main()
""")


def test_untyped_dict_word_subscripted_by_a_str_key_after_a_copy():
    """`def reg(info): ... elif isinstance(info, dict): info = dict(info);
    info['return_type']` -- a parameter the compiler cannot type is an `int64_t`
    word, and a subscript on such a word went through `mojo_word_subscript`, which
    knew a list, bytes and a str but not a DICT: it raised `TypeError: object is
    not subscriptable`. The self-hosted compiler's `_register_sym` hit it for every
    sibling-imported function and swallowed the error, so the call bound to a weak
    stub instead of the real `extern`."""
    test_gimple_matches_cpython("gimple_untyped_dict_word_str_key_subscript", """\
def reg(sym_info):
    out = 'none'
    if isinstance(sym_info, str):
        out = 'str'
    elif isinstance(sym_info, dict):
        sym_info = dict(sym_info)
        sym_info['module'] = 'm'
        out = sym_info['module'] + ':' + sym_info['return_type']
    return out

def main():
    print(reg({'return_type': 'Int'}))
    print(reg('s'))
    print(reg(3))

main()
""")


def test_fstring_of_a_str_slot_of_a_mixed_dict_is_not_quoted():
    """`f"{api['base']}_start"` where `api` mixes value kinds (a str, an int, a list):
    the slot's kind is only known at run time, and the stringify path asked
    `mojo_dict_repr_slot`, whose str arm is the QUOTED repr -- `'__mgco_gen'_start`.
    `str()` of a str slot is its own text (`mojo_dict_str_slot`); every other kind keeps
    its repr spelling. Seen as a compiled-compiler `.ci` with a quoted symbol name."""
    test_gimple_matches_cpython("gimple_fstring_str_slot_of_mixed_dict", """\
def mk(flag):
    api = {'base': '__mgco_gen', 'n': 3}
    if flag:
        api['extra'] = [1, 2]
    return api

def main():
    api = mk(True)
    print(f"{api['base']}_start")
    name = f"{api['base']}_start"
    print(name == '__mgco_gen_start')
    print(f"{api['n']}")
    api2 = mk(False)
    print(f"{api2.get('base')}_start")

main()
""")


def test_or_chain_of_bool_word_and_dict_does_not_run_len_on_a_bool():
    """`a.flag or getattr(a, 'x', False) or a.some_dict`: the middle link is a
    word of unknown kind, and the last link joined it with a dict pointer, so
    the bool 1 was stored into a `MojoDict *` slot and the truth test ran
    `mojo_dict_len` on address 1 (SIGSEGV; the self-hosted compiler's own
    crash in `_gmi_specialize_literal_kind_clones`)."""
    test_gimple_matches_cpython("gimple_or_chain_bool_getattr_dict", """\
class F:
    def __init__(self, g, d):
        self.is_generator = g
        self.param_has_default = d
        self.is_async = False

def check(fn):
    if fn.is_generator or getattr(fn, 'is_async', False) or fn.param_has_default:
        return "skip"
    return "keep"

def main():
    print(check(F(False, {})))
    print(check(F(True, {})))
    print(check(F(False, {1: 2})))
    fs = {}
    fs["a"] = F(False, {})
    for k, v in fs.items():
        if v.is_generator or getattr(v, 'is_async', False) or v.param_has_default:
            print("skip")
        else:
            print("keep")
main()
""")


def test_dict_equality_by_value_for_integer_keys():
    """`d == e` on two separately-built dicts with integer keys was False: the
    comparison probed an integer-domain slot (keykind 2) with the string probe,
    which cannot find it. The probe is the dict's own, so equal dicts compare
    equal, unequal values and unequal keys still differ, and key order does not
    matter (the convergence loop `nxt == proven` depends on this)."""
    test_gimple_matches_cpython("gimple_dict_eq_int_keys", """\
def main():
    d = {1: 2}
    e = {1: 2}
    print(d == e)
    f = {1: 2}
    g = {1: 3}
    print(f == g)
    h = {5: 'a', 7: 'b'}
    k = {7: 'b', 5: 'a'}
    print(h == k)
    m = {'x': 1, 'y': 2}
    n = {'y': 2, 'x': 1}
    print(m == n)
    p = {1: 2}
    q = {2: 2}
    print(p == q)
    print({} == {})
    print({1: 2, 3: 4} == {1: 2})
main()
""")


def test_slice_equals_after_a_multibyte_character():
    """`src[j:j + n] == lit` after a non-ASCII character compared the BYTES at
    the codepoint offsets (`mojo_cstr_region_eq` read start/stop as byte
    offsets), so a scanner that tests a delimiter by slice found it one
    position early. The compiled tokenizer lost string boundaries that way: the
    stage2 bootstrap binary refused every dump input with a non-ASCII comment
    followed by a few string entries."""
    test_gimple_matches_cpython("gimple_slice_eq_after_multibyte", """\
def scan(src: str, i: int, quote: str) -> int:
    n = len(src)
    j = i + 1
    while j < n:
        if src[j:j + 1] == quote:
            return j + 1
        j += 1
    return -1

def main():
    src = "# a → b\\nx = {\\n    'k0': 'v0',\\n    'k1': 'v1',\\n}\\n"
    print(scan(src, 18, "'"), scan(src, 24, "'"))
    print(src[2:5] == "a →", src[:3] == "# a", src[3:4] == "→")
    print(src[18:22] == "'k0'", src[0:200] == src, src[-2:] == "}\\n")
    t = "éeab"
    print(t[2:4] == "ab", t[-2:] == "ab", t[:2] == "ée", t[1:3] == "ea")
    print(src.startswith("'k0'", 18), src.startswith("'k0'", 17), src.startswith("→", 4))
    print(src.endswith("→", 0, 5), src.endswith("b", 0, 7), src.count("'"), src.count("'", 20), src.count(""), t.count("", 1, 3))

main()
""")


def test_dataclass_default_factory_fields_start_empty_and_per_instance():
    """`items: list = field(default_factory=list)` was never evaluated: the
    member stayed NULL and the first `.append` crashed. It is now an empty
    container built fresh for each instance."""
    test_gimple_stdout("gimple_dataclass_default_factory", """\
from dataclasses import dataclass, field

@dataclass
class P:
    a: int = 3
    items: list = field(default_factory=list)
    seen: dict = field(default_factory=dict)
    tag: str = "x"

def main():
    p = P()
    p.items.append(5)
    p.seen["k"] = 1
    print(p.a, len(p.items), len(p.seen), p.tag)
    q = P(7)
    q.items.append(1)
    q.items.append(2)
    print(q.a, len(q.items), len(q.seen), q.tag)
main()
""", "3 1 1 x\n7 2 0 x\n")


def test_unpack_from_a_list_of_mixed_tuples_keeps_each_slot_type():
    """`body, idx = stack[-1]` over `stack = [(list, 0)]`: the tuple's slots
    have different types, and the unpack read both with the joined element
    type, so `idx` was a list (`idx + 1` printed `[]`, `idx >= n` raised
    TypeError). The explicit-stack walk in module_gen's own
    `_flatten_resolved_conditionals` is this shape."""
    test_gimple_stdout("gimple_unpack_list_of_mixed_tuples", """\
def flat(root: list) -> list:
    out = []
    stack = [(root, 0)]
    while stack:
        body, idx = stack[-1]
        if idx >= len(body):
            stack.pop()
            continue
        stmt = body[idx]
        stack[-1] = (body, idx + 1)
        if isinstance(stmt, list):
            stack.append((stmt, 0))
        else:
            out.append(stmt)
    return out

def main():
    stack = [([1, 2], 0)]
    body, idx = stack[-1]
    print(len(body), idx + 1)
    print(len(flat([1, [2, 3], 4])))
main()
""", "2 1\n4\n")


def test_caught_exception_prints_its_message():
    """`str(e)` / `print(e)` / an f-string of a caught exception read the
    message. The handler bound the raw exception OBJECT (a struct whose first
    bytes are the type tag), so every one of them printed those bytes -- and an
    f-string message was freed by the unwind before the handler ran. The object
    is now the registered message text, with the args list in a header before
    it."""
    test_gimple_matches_cpython("gimple_caught_exception_message", """\
class Shape(Exception):
    pass

def f(n):
    if n > 1:
        raise Shape(f"fn{n}: bad shape")
    if n > 0:
        raise ValueError("plain " + "message")
    return n

def main():
    reasons = {}
    for k in (1, 2):
        try:
            f(k)
        except Shape as e:
            reasons[k] = str(e)
        except ValueError as e:
            reasons[k] = str(e)
            print(e)
    print(reasons)
    try:
        f(3)
    except Exception as e:
        print("got:", str(e), f"[{e}]")

main()
""")


def test_dict_subclass_missing_value_not_reread_as_zero():
    """A dict subclass __missing__ result is a computed word, not a dict slot,
    so escaping consumers (print, return, ...) must not re-read the absent key
    as 0."""
    test_gimple_matches_cpython("gimple_dict_subclass_missing_value", """\
class D(dict):
    def __missing__(self, k):
        return "miss:" + k

def main():
    d = D()
    d["a"] = 1
    print(d["a"], d["zz"])
main()
""")


def test_dict_subclass_bool_key_iteration_preserves_boolness():
    """A dict subclass key iteration must keep a bool key's boolness (a plain
    dict does). The store records the key domain under the instance name and the
    for-loop consults it, like the plain-dict branch."""
    test_gimple_matches_cpython("gimple_dict_subclass_bool_key_iter", """\
class D(dict):
    pass

def main():
    o = 3 > 4
    d = D()
    d[o] = "v"
    for k in d:
        print(k)
    print(list(d.keys()))

main()
""")


def test_dict_subclass_missing_receives_bool_key_as_text():
    """__missing__ receives the key's display spelling, not the dict-lookup
    canonical (a bool key is "0"/"1" for lookup but str(False) is "False")."""
    test_gimple_matches_cpython("gimple_dict_subclass_missing_bool_key_text", """\
class D(dict):
    def __missing__(self, k):
        return "miss:" + str(k)

def main():
    o = 3 > 4
    d = D()
    d["x"] = "v"
    print(d[o])
main()
""")


def test_standalone_tests_are_invoked_by_the_driver():
    """Every zero-argument top-level `test_*` function is a standalone
    regression pin, not a `run_tests()` case: the only thing that executes it
    is the driver (`main()`'s late list, the `if __name__ == '__main__':`
    block, or a function reachable from them). A `def` that nothing reachable
    from the driver calls is dead coverage, so pin the wiring itself with an
    AST reachability check rather than trusting a grep. Parameterized helpers
    (e.g. `test_gimple_diagnostic(name, ...)`) are not standalone tests and are
    excluded by the zero-argument filter."""
    import ast
    with open(os.path.abspath(__file__), encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=__file__)
    funcs = {n.name: n for n in tree.body
             if isinstance(n, ast.FunctionDef)}
    standalone = sorted(
        name for name, fn in funcs.items()
        if name.startswith('test_')
        and not (fn.args.posonlyargs or fn.args.args or fn.args.vararg
                 or fn.args.kwonlyargs or fn.args.kwarg))

    def loaded_names(node):
        return {n.id for n in ast.walk(node)
                if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}

    reachable = set()
    for stmt in tree.body:
        if (isinstance(stmt, ast.If)
                and isinstance(stmt.test, ast.Compare)
                and any(isinstance(c, ast.Constant)
                        and c.value == '__main__' for c in stmt.test.comparators)):
            reachable |= loaded_names(stmt)
        elif isinstance(stmt, ast.FunctionDef) and stmt.name == 'main':
            reachable |= loaded_names(stmt)

    visited = set()
    changed = True
    while changed:
        changed = False
        for name in list(reachable):
            fn = funcs.get(name)
            if fn is not None and name not in visited:
                visited.add(name)
                before = len(reachable)
                reachable |= loaded_names(fn)
                changed = changed or len(reachable) != before

    unwired = sorted(set(standalone) - reachable)
    assert not unwired, (
        f"standalone zero-argument tests are defined but never invoked "
        f"reachably from the driver: {unwired}")


def test_list_subclass_container_backing_store():
    """A builtin-`list` subclass gets the same hidden `_data: MojoList *`
    backing store a `dict`/`bytes` subclass gets: `append`/`len`/repr operate
    on list storage instead of falling to the dynamic-dispatch stub (a silent
    no-op), the zero answer, and the generic `<module.B object at 0x...>`
    object repr. The doc's quick test (CODEGEN_list_subclass_has_no_container_
    backing_store): CPython prints `2` then `[1, 2]`."""
    test_gimple_matches_cpython("gimple_list_subclass_container_backing_store", """\
class B(list):
    pass

def main():
    b = B()
    b.append(1)
    b.append(2)
    print(len(b))
    print(b)

main()
""")


def test_list_subclass_inherited_ops_route_to_backing_store():
    """The rest of the list-subclass wiring: extend/insert/index reads/
    subscript store/iteration/`in`/index()/count() all route through the
    hidden `_data` backing store, and a subclass's own method override still
    beats the delegation. Compared against CPython on the same source, so
    the expected values cannot rot."""
    test_gimple_matches_cpython("gimple_list_subclass_inherited_ops", """\
class B(list):
    pass

class O(list):
    def append(self, x):
        return "OVR"

def main():
    b = B()
    b.append(1)
    b.extend([2, 3])
    b.insert(0, 0)
    print(len(b))
    print(b)
    print(b[1])
    print(b[-1])
    b[1] = 100
    print(b[1])
    total = 0
    for x in b:
        total += x
    print(total)
    if 100 in b:
        print("has 100")
    if 7 not in b:
        print("no 7")
    print(b.index(3))
    print(b.count(2))
    o = O()
    o.append(5)
    print(o)

main()
""")


def test_list_subclass_opaque_word_ops():
    """A builtin-`list` subclass instance passed through an untyped (opaque
    word) parameter: len/subscript/iteration/membership must unwrap the hidden
    `_data` backing list through the runtime registry instead of raising
    "object of type 'B' has no len()" (CODEGEN_list_subclass_opaque_word_ops_
    raise). The doc's quick test prints `2`; the variant pins the rest against
    CPython."""
    test_gimple_stdout("gimple_list_subclass_opaque_word_len", """\
class B(list):
    pass

def f(x):
    return len(x)

def main():
    b = B()
    b.append(1)
    b.append(2)
    print(f(b))

main()
""", "2\n")
    test_gimple_matches_cpython("gimple_list_subclass_opaque_word_ops", """\
class B(list):
    pass

def f_len(x):
    return len(x)

def f_get(x, i):
    return x[i]

def f_iter(x):
    total = 0
    for v in x:
        total += v
    return total

def f_in(x, v):
    return v in x

def main():
    b = B()
    b.append(1)
    b.append(2)
    print(f_len(b))
    print(f_get(b, 0))
    print(f_get(b, 1))
    print(f_iter(b))
    print(f_in(b, 2))
    print(f_in(b, 9))

main()
""")


def test_list_subclass_in_list_typed_slot_reads_back_as_list():
    """A list-subclass instance stored in a `list`-typed dict slot keeps its
    struct pointer in the word the dict hands back. The codegen cast that
    word to `MojoList *` and the list accessors read the struct's type tag as
    the list header (SIGSEGV in `mojo_list_get_boxed`); the cast now unwraps
    the instance to its hidden `_data` list (`mojo_listsub_word`). The program
    below is CPython-checked: it prints the read-back instance's elements
    (`2 int str`) and its `isinstance` answers, including the identity of the
    unwrapped backing list through the runtime owner registry
    (`isinstance(k, Kinded)` is True, while the plain-list control p is not a
    Kinded). A plain list in the same slot is the control, so the unwrap is
    shown to leave a real list word alone."""
    test_gimple_matches_cpython("gimple_list_subclass_list_typed_slot_read", """\
class Kinded(list):
    pass

class G:
    def __init__(self):
        self.rows: dict[str, list] = {}

def main():
    g = G()
    g.rows['x'] = Kinded(['int', 'str'])
    g.rows['y'] = [7, 8, 9]
    k = g.rows.get('x')
    print(len(k), k[0], k[1])
    p = g.rows.get('y')
    print(len(p), p[0], p[2])
    print(p)
    print(isinstance(k, Kinded))
    print(isinstance(p, Kinded))
    print(isinstance(k, list), isinstance(p, list))

main()
""", 'x.py')


def test_dict_subclass_in_dict_typed_slot_reads_back_as_dict():
    """A dict-subclass instance stored in a `dict`-typed dict slot keeps its
    struct pointer in the word the outer dict hands back. The codegen cast that
    word to `MojoDict *` and `mojo_dict_len` read the struct's type tag as the
    dict header (`len` came back as an address, 4375798784). The subscript
    already unwrapped through `_dictsub_unwrap`, so `k['a']` was right and only
    `len` was wrong. The cast now unwraps the instance to its backing dict
    (`mojo_dictsub_word`). The program below is CPython-checked: it prints
    `1 5`. A plain dict in the same slot is the control, so the unwrap is shown
    to leave a real dict word alone."""
    test_gimple_matches_cpython("gimple_dict_subclass_dict_typed_slot_read", """\
class Kd(dict):
    pass

class G:
    def __init__(self):
        self.rows: dict[str, dict] = {}

def main():
    g = G()
    d = Kd()
    d['a'] = 5
    g.rows['x'] = d
    g.rows['y'] = {'b': 7, 'c': 8}
    k = g.rows.get('x')
    print(len(k), k['a'])
    p = g.rows.get('y')
    print(len(p), p['c'])

main()
""", 'x.py')


def test_star_unpack_of_generator_expression_in_call():
    """Star-unpacking a generator expression in a call argument is an ITERABLE
    spread, not a C pointer dereference: `f(*(... for ...))` used to lower the
    `MojoGenerator *` handle with `_lower_UnaryOp`'s `*`, emitting
    `_t10 = *_t6`, which gcc rejects ("storage size of '_t10' isn't known",
    "invalid use of incomplete typedef 'MojoGenerator'"). The generator is now
    materialized as a list and that list is unpacked."""
    test_gimple_matches_cpython("gimple_star_unpack_generator_expression_call", """\
def cat(*parts):
    out = ""
    for p in parts:
        out += p
    return out

def total(*nums):
    s = 0
    for n in nums:
        s += n
    return s

def main():
    texts = {"x": "1", "y": "2"}
    # The iterable is INLINE `sorted(texts)`: that is the shape that hands the
    # call a `MojoGenerator *` operand.
    print(cat(*(f"{p}=;" for p in sorted(texts))))
    print(total(*(x * x for x in [1, 2, 3, 4])))

main()
""")


def test_star_unpack_doc_symptom_program():
    """The bug doc's `## Symptom` program, VERBATIM. It needs both halves of
    the fix: the star-unpacked operand is a generator (materialized, not
    dereferenced), and the generator's value slot is `char *` while `texts`
    stays a `MojoDict *` inside the lifted generator expression."""
    test_gimple_matches_cpython("gimple_star_unpack_symptom", """\
def cat(*parts):
    out = ""
    for p in parts:
        out += p
    return out

def main():
    texts = {"x": "1", "y": "2"}
    print(cat(*(f"{p}={texts[p]};" for p in sorted(texts))))

main()
""")


def test_generator_string_value_slot_over_inline_sorted():
    """A generator whose value is a string read from an inline `sorted(...)`
    must have a `char *` value slot: `list(g())` printed the strings' pointer
    bits, and `list(p for p in sorted(xs))` came out in ADDRESS order rather
    than lexically. A dict's iteration yields its KEYS, which are strings too,
    and its `d[k]` is a dict read, not a list read of the dict header. All
    four shapes are pinned here, plus the star-unpack doc's own program."""
    test_gimple_matches_cpython("gimple_generator_string_value_slot", """\
def cat(*parts):
    out = ""
    for p in parts:
        out += p
    return out

def g():
    for p in sorted(["b", "a"]):
        yield p

def main():
    xs = ["b", "a"]
    print(list(p for p in sorted(["b", "a"])))
    print(list(g()))
    print(list(p for p in sorted(xs)))
    texts = {"x": "1", "y": "2"}
    # A dict's iteration yields its KEYS, which are strings.
    print(list(p for p in sorted(texts)))
    print(cat(*(f"{p}={texts[p]};" for p in sorted(texts))))

main()
""")


def test_generator_over_sorted_dict_keys_is_string_typed():
    """The minimal dict-key shape, on its own: `list(p for p in sorted(d))`
    over a dict's keys printed the keys' pointer decimals
    (`[4322308320, 4322308352]`) instead of `['x', 'y']`.

    The genexp body is synthesized as a module-level generator that captures
    `d`, so `d`'s dict-ness reaches it only through the container half of the
    call-site contract (`_CALLSITE_PARAM_CONTAINERS`). That entry must type
    `p` as the key kind, not be shadowed by the bare `'dict'` scalar kind the
    call-site table may already hold for `d`."""
    test_gimple_stdout("gimple_generator_sorted_dict_keys_string", """\
def main():
    texts = {"x": "1", "y": "2"}
    print(list(p for p in sorted(texts)))

main()
""", "['x', 'y']\n")


def test_genexp_over_range_next_shapes_match_cpython():
    """`next((i for i in range(...) if ...), default)` — the exact shapes
    the self-hosted stage2 binary refuses with `generator expression could
    not be compiled into a generator: __genexp_0`
    (bugs/focus/GATE_red_recover-land_2026-11-02-part5-part2.md, fire.py
    defs 8-19, `_first_input_index`). Three shapes, one per capture class:
    no capture (pure-iter outer inlined), a list parameter captured both
    by the outer `range(1, len(argv))` and by the condition (the
    `_first_input_index` shape verbatim in structure), and a scalar
    parameter captured by the condition. The reference compiler lowers
    all three through the desugared `__genexp_0`; the compiled binary's
    refusal is the open bug these shapes pin from the reference side —
    when stage2 claims them again, its `--dump` of each shape exits 0
    with `__mgco___genexp_0_` in the output."""
    test_gimple_matches_cpython("gimple_genexp_range_next_no_capture", """\
def main():
    print(next((i for i in range(3) if i > 1), 0))
    print(next((i for i in range(3) if i > 9), 7))
main()
""")
    test_gimple_matches_cpython("gimple_genexp_range_next_list_param_capture", """\
def first_input_index(argv: list) -> int:
    return next((i for i in range(1, len(argv)) if argv[i].endswith('.py')), len(argv))

def main():
    print(first_input_index(['prog', '--flag', 'a.py', 'b.py']))
    print(first_input_index(['prog']))
main()
""")
    test_gimple_matches_cpython("gimple_genexp_range_next_scalar_capture", """\
def first_over(k):
    return next((i for i in range(5) if i > k), -1)

def main():
    print(first_over(1))
    print(first_over(9))
main()
""")


def test_for_loop_over_plain_function_returning_a_generator():
    """`for x in f(...)` where `f` RETURNS a generator without being one.

    bug:CODEGEN_loop_over_plain_function_returning_generator. `_mojo_iter` in
    myinterpreter.py returns a generator on one path and `iter(value)` on the
    other, so its static return type is `MojoGenerator *` but the per-function
    `_generator_var_api` table (deliberately reset between functions) has no
    entry for the handle at the consumer. The loop used to be dropped with
    `mojo_unsupported_iter`, so the compiled body ran ZERO times while CPython
    printed the values.

    Both runtime shapes are pinned: the generator-returning path (`make(3)`)
    and the `iter(list)` path (`make([7, 8])`), plus a `break` from each arm
    and a string-yielding generator (`"w:" + w`) whose yielded word is a
    `char *`, not an int.
    """
    test_gimple_matches_cpython("gimple_for_over_gen_returning_function", """\
def count(n):
    i = 0
    while i < n:
        yield i
        i += 1
def make(v):
    if isinstance(v, int):
        return count(v)
    return iter(v)
def main():
    for x in make(3):
        print(x)
    for y in make([7, 8]):
        print(y)
main()
""")
    test_gimple_matches_cpython("gimple_for_over_gen_returning_function_arms", """\
def words(n):
    i = 0
    while i < n:
        yield "w" + str(i)
        i += 1
def make(v):
    if isinstance(v, int):
        return words(v)
    return iter(v)
def main():
    for a in make(2):
        print(a)
    for b in make(["c", "d"]):
        print(b)
        break
main()
""")
    # A generator whose declared yield kind is `double`/`bool`, escaping through
    # a plain function's `return`: the generic handle protocol the consumer
    # drives carries no value-kind, so the loop target used to bind the
    # DOUBLE'S BIT PATTERN — 0.5 printed as 4602678819172646912 — and a bool
    # as 1/0. The handle is registered with its vkind at the `return` that
    # lets it escape, and the loop reads the value by that kind.
    # bug:CODEGEN_unknown_generator_loop_yields_untagged_word.
    test_gimple_matches_cpython("gimple_for_over_gen_returning_function_float", """\
def fr(n):
    i = 0
    while i < n:
        yield i * 0.5
        i += 1
def make(v):
    if isinstance(v, int):
        return fr(v)
    return iter(v)
def main():
    for x in make(3):
        print(x)
        print(x * 2)
main()
""")
    test_gimple_matches_cpython("gimple_for_over_gen_returning_function_bool", """\
def flags(n):
    i = 0
    while i < n:
        yield i % 2 == 0
        i += 1
def make(v):
    if isinstance(v, int):
        return flags(v)
    return iter(v)
def main():
    for b in make(3):
        print(b)
    for c in make(["x", "y"]):
        print(c)
main()
""")


def test_copy_of_a_dynamic_word_keeps_it():
    """A word of unknown kind (`_dyn_word_vals`: a slot read from a container
    whose element kinds only the runtime knows) lost that fact at a copy, so
    the copy was added as a plain integer. `xs = [1.5, 2, None]` boxes the
    double; `v = xs[0]; w = v; print(w + 1)` added the BOX POINTER to 1 and
    printed 4350185905 where CPython prints 2.5. `gen._copy` now carries the
    word facts (`WordFacts.carry`), so the copy stays dynamic and `+` asks the
    runtime for the kind (`mojo_add_words`)."""
    test_gimple_matches_cpython("gimple_copy_of_a_dynamic_word", """\
def main():
    xs = [1.5, 2, None]
    v = xs[0]
    w = v
    print(w + 1)
    u = w
    print(u + 1)
    n = xs[1]
    m = n
    print(m + 1)

main()
""")


def test_fstring_format_specs_match_cpython():
    """f-string format specs are applied to the VALUE, not to its text.

    bug:CODEGEN_format_specs_in_fstrings_are_ignored. The old helper parsed
    only fill/align/width from the spec and padded the already-stringified
    value, so `:^N` on a negative int centred the sign wrong, `:.2f` was
    ignored, `:04d` put the zeros before the minus, and `:x`/`:b` printed
    decimal. `test_gimple_matches_cpython` is the right oracle here: every
    wrong answer is a plausible string, so a hand-pinned expectation could
    only restate whatever the compiler happened to print.
    """
    test_gimple_matches_cpython("gimple_fstring_format_specs", """\
def main():
    s = "ab"
    n = -3
    x = 3.14159
    print(f"[{s:<5}]")
    print(f"[{s:>5}]")
    print(f"[{s:^6}]")
    print(f"[{n:^5}]")
    print(f"{x:.2f}")
    print(f"{n:04d}")
    print(f"{255:x}")
    print(f"{5:b}")
    print(f"{42:5d}|")
main()
""")
    test_gimple_matches_cpython("gimple_fstring_format_specs_negative_and_wide", """\
def main():
    n = -3
    p = 255
    x = 3.14159
    s = "ab"
    print(f"[{s:^5}]")
    print(f"[{s:10.1}]")
    print(f"[{n:05d}]")
    print(f"[{n:+05d}]")
    print(f"[{n:>08d}]")
    print(f"[{p:X}]")
    print(f"[{p:#08x}]")
    print(f"[{p:o}]")
    print(f"[{p:#b}]")
    print(f"[{1234:010,d}]")
    print(f"[{x:^12.2f}]")
    print(f"[{x:*>12.2f}]")
    print(f"[{-x:08.2f}]")
    print(f"[{x:.2e}]")
    print(f"[{x:.2g}]")
    print(f"[{1234.5:.3g}]")
    print(f"[{0.000123:g}]")
    print(f"[{x:.1%}]")
main()
""")


def test_list_slice_of_mixed_list_reads_slots_as_values():
    """A slice of a kind-mixed list must preserve per-slot kinds (bug:CODEGEN_list_slice_of_mixed_list_reads_slot_as_bits)."""
    test_gimple_matches_cpython("gimple_list_slice_mixed", """\
def main():
    a = [1, 2.5]
    b = a[:]
    print(b)
    print(b[0])
    print(b[1])
    c = a[1:]
    print(c)
    print(c[0])

main()
""")


def test_list_str_param_read_wrong_after_empty_list_caller():
    """A list[str] param read after a caller passes an empty list variable."""
    test_gimple_matches_cpython("gimple_list_str_param_after_empty_list_var", """\
def ends(lines: list[str]) -> str:
    if lines and lines[-1].endswith(':'):
        return "open"
    return "closed"

def main():
    e: list[str] = []
    print(ends(e))
    print(ends(["a", "b:"]))

main()
""")
    test_gimple_matches_cpython("gimple_mixed_param_negative_index_boxed_str", """\
def show(xs):
    print(xs[-1])

def main():
    show([1, 2])
    show(["a", "b:"])

main()
""")

    # User __eq__/__len__/__contains__/__getitem__/__str__ were not dispatched
    # on a struct receiver, and the type tag was zeroed by _init's own memset
    # (the tag was written BEFORE it), so even isinstance(a, SameClass) was
    # False. `2 in a` must call P.__contains__ statically instead of asking
    # the list/dict/set registry about a struct address.
    test_gimple_matches_cpython("gimple_class_dunder_methods_dispatch", """\
class P:
    def __init__(self, x, y):
        self.x = x
        self.y = y
    def __eq__(self, other):
        return self.x == other.x and self.y == other.y
    def __len__(self):
        return self.x
    def __contains__(self, v):
        return v == self.x or v == self.y
    def __getitem__(self, i):
        return self.x if i == 0 else self.y
    def __str__(self):
        return "P(" + str(self.x) + ", " + str(self.y) + ")"

def main():
    a = P(1, 2)
    b = P(1, 2)
    print(a == b)
    print(a is b)
    print(len(a))
    print(2 in a)
    print(5 in a)
    print(a[0], a[1])
    print(a)
    print(str(a))
    print(isinstance(a, P))
main()
""")

    # The same doc's second repro: a hierarchy where the derived __init__
    # calls super().__init__ AND the instances live in a mixed-class list.
    # Needs the base-prefix field layout (super() writes at base offsets),
    # the presence set after the super() call (the base writes name through
    # its own emission), the MRO-aware isinstance (zoo[1] is a Dog, an
    # Animal but not a Cat), and the int64_t element type for a list of
    # 3+ distinct classes so a.speak() dispatches per instance tag. That
    # dispatch is a method call on a DYNAMIC WORD (the mixed-class loop
    # variable), which _lower_method_call answers only in Python mode —
    # the .py filename selects it, the same mode tools/pydiff.py runs this
    # repro in.
    test_gimple_matches_cpython("gimple_class_inheritance_super_init", """\
class Animal:
    def __init__(self, name):
        self.name = name
    def speak(self):
        return self.name + " says ..."

class Dog(Animal):
    def speak(self):
        return self.name + " says woof"

class Cat(Animal):
    def __init__(self, name, lives):
        super().__init__(name)
        self.lives = lives
    def speak(self):
        return self.name + " says meow"

def main():
    zoo = [Animal("thing"), Dog("rex"), Cat("tom", 9)]
    for a in zoo:
        print(a.speak())
    print(isinstance(zoo[1], Animal))
    print(isinstance(zoo[1], Cat))
    print(zoo[2].lives)
main()
""", filename='inherit.py')


def test_gimple_values_print_as_pointers_inside_containers():
    """CODEGEN_values_print_as_pointers_inside_containers: strings, nested
    containers and bool-returning calls inside containers must print as
    values, not raw pointer words / 1/0."""
    test_gimple_matches_cpython("gimple_ptr_print_repro", """\
def pair():
    return ("a", "b")

def main():
    print(pair())
    t = (-3.5, 3)
    print(t)
    d = {"ann": 3, "bo": 0}
    print(list(d.items()))
    print([(i, c) for i, c in enumerate("hi")])
    print([[1, 2], [3, [4, []]]])
main()
""")
    test_gimple_matches_cpython("gimple_bool_append_repro", """\
def main():
    e = []
    e.append(True)
    print(e)
    print(e[0])
    f = []
    f.append(False)
    f.append(True)
    print(f)
    g = []
    g.append(True)
    g.append("x")
    print(g)
main()
""")
    test_gimple_matches_cpython("gimple_bool_print_repro", """\
def is_pos(n):
    return n > 0

def main():
    r = is_pos(3)
    print(r)
    print(is_pos(-1))
    flags = [is_pos(1), is_pos(-2)]
    print(flags)
    f = lambda n: n > 0
    print(f(5))
    print(not r)
    print(bool(""))
    print(bool("0"))
main()
""")


def test_except_as_args_repr_is_tuple_matches_cpython():
    """The whole-list repr of `e.args` must be a TUPLE, as CPython's
    `BaseException.args` is: `print(e.args)` printed `['littext']` (a list
    spelling), because `mojo_exc_args` answered a plain `MojoList` that no tuple
    marker had been put on. Covers the raise-stored list (literal- and
    call-fed, `mojo_exc_text_new`) and the fallback list a message-less raise
    builds (`mojo_exc_args`'s own construction, answered as `()`)."""
    test_gimple_matches_cpython("gimple_except_as_args_repr_tuple", """\
def make_msg():
    return "from" + "call"

def literal_fed():
    try:
        raise ValueError("littext")
    except ValueError as e:
        print(e.args)

def call_fed():
    try:
        raise ValueError(make_msg())
    except ValueError as e:
        print(e.args)

def message_less():
    try:
        raise StopIteration
    except StopIteration as e:
        print(e.args)

def main():
    literal_fed()
    call_fed()
    message_less()
main()
""")


def test_except_as_args_matches_cpython():
    """`e.args` on a handler-bound exception (`except ValueError as e`) must
    recover the args list the raise stored, as CPython does. It used to fall
    through to the generic dynamic attribute dispatch on the bound `char *`
    and raise AttributeError (`e.value` had a dedicated arm; `.args` did not).
    Covers a literal-fed raise, a call-fed raise, and a runtime-raised error
    (no args header on its text: `int("x")`, and a message-less StopIteration,
    whose args are `()`). The shapes read are an element and the length; the
    whole-list repr is pinned by test_except_as_args_repr_is_tuple_matches_cpython."""
    test_gimple_matches_cpython("gimple_except_as_args", """\
def make_msg():
    return "from" + "call"

def literal_fed():
    try:
        raise ValueError("littext")
    except ValueError as e:
        print(e.args[0])
        print(len(e.args))

def call_fed():
    try:
        raise ValueError(make_msg())
    except ValueError as e:
        print(e.args[0])
        print(len(e.args))

def runtime_raised():
    try:
        int("x")
    except ValueError as e:
        print(len(e.args))

def message_less():
    try:
        raise StopIteration
    except StopIteration as e:
        print(len(e.args))

def main():
    literal_fed()
    call_fed()
    runtime_raised()
    message_less()
main()
""")


def test_empty_message_exception_str_repr_is_empty_string():
    """`repr(str(e))` of a handler-bound exception whose message is empty is
    `''`, as in CPython -- it printed `None`, because the bound object for a
    message-less raise was a NULL `char *` and `repr` of a `char *` spells NULL
    as None. The concatenation `"[" + str(e) + "]"` already read NULL as `""`,
    which is why the two shapes disagreed. Covers every producer of a
    message-less StopIteration/raise that `mojo_exc_set_empty` serves: a
    compiled bare `raise StopIteration` (and `raise ValueError`), the
    zero-argument constructor `raise StopIteration()`, a generator's exhaustion
    on `next()`, and a list iterator's exhaustion. The last two used to answer
    the PREVIOUS raise's text (the runtime's slots were only ever overwritten),
    so a "boom" raise before them is what pins the stale-text half of the bug.
    The non-empty message keeps printing its text."""
    test_gimple_stdout("gimple_empty_message_exception_str_repr", """\
def bare_stop():
    try:
        raise StopIteration
    except StopIteration as e:
        print(repr(str(e)))
        print("[" + str(e) + "]")

def bare_value():
    try:
        raise ValueError
    except ValueError as e:
        print(repr(str(e)))

def empty_parens():
    try:
        raise StopIteration()
    except StopIteration as e:
        print(repr(str(e)))
        print("[" + str(e) + "]")

def with_text():
    try:
        raise StopIteration("boom")
    except StopIteration as e:
        print(repr(str(e)))

def gen_exhausted():
    def g():
        yield 1
    it = g()
    next(it)
    try:
        next(it)
    except StopIteration as e:
        print(repr(str(e)))

def list_iter_exhausted():
    it = iter([1])
    next(it)
    try:
        next(it)
    except StopIteration as e:
        print(repr(str(e)))

def main():
    bare_stop()
    bare_value()
    empty_parens()
    with_text()
    gen_exhausted()
    list_iter_exhausted()
main()
""", "''\n[]\n''\n''\n[]\n'boom'\n''\n''\n")


def test_raise_call_message_matches_cpython():
    """`raise X(<call>)` carries the call's text, as CPython does. The raise
    lowering only evaluated a literal/name/concatenation message, so a call
    message left the runtime's message/object slots untouched: on a fresh
    program the handler bound NULL (`repr(str(e))` printed `None`, the
    concatenation read `[]`), and after any earlier raise it bound THAT
    raise's text (`'first'` instead of `'calltext'`) -- a plausible wrong
    message, so nothing looked broken. Also pinned: the argument is
    evaluated once (a `mk()` that prints when called), before the raise is tagged (a
    message argument that itself raises keeps its own exception type), a
    `StopIteration(x)` call argument still sets `ex.value` from the single
    evaluation, `str(e)` re-raised into another exception keeps its text,
    and a non-string single argument reads as `str(arg)`."""
    test_gimple_matches_cpython("gimple_raise_call_message", """\
def mk():
    return "calltext"

def counted():
    print("called")
    return "once"

def boom():
    raise KeyError("fromboom")

def fresh_call():
    try:
        raise ValueError(mk())
    except ValueError as e:
        print(repr(str(e)))
        print("[" + str(e) + "]")

def stale_call():
    try:
        raise ValueError("first")
    except ValueError:
        pass
    try:
        raise ValueError(mk())
    except ValueError as e:
        print(repr(str(e)))
        print("[" + str(e) + "]")

def other_shapes():
    msgs = ["subtext"]
    s = "hi"
    try:
        raise ValueError(str(42))
    except ValueError as e:
        print(repr(str(e)))
    try:
        raise ValueError(s.upper())
    except ValueError as e:
        print(repr(str(e)))
    try:
        raise ValueError("x{}y".format(7))
    except ValueError as e:
        print(repr(str(e)))
    try:
        raise ValueError(msgs[0])
    except ValueError as e:
        print(repr(str(e)))
    try:
        raise ValueError(123)
    except ValueError as e:
        print(repr(str(e)))

def evaluated_once():
    try:
        raise ValueError(counted())
    except ValueError as e:
        print(repr(str(e)))

def message_raises():
    try:
        raise ValueError(boom())
    except KeyError:
        print("key")
    except ValueError:
        print("value")

def stop_value():
    try:
        raise StopIteration(counted())
    except StopIteration as e:
        print(e.value)

def nested_str():
    try:
        try:
            raise ValueError("inner")
        except ValueError as e:
            raise RuntimeError(str(e))
    except RuntimeError as e2:
        print(repr(str(e2)))

def main():
    fresh_call()
    stale_call()
    other_shapes()
    evaluated_once()
    message_raises()
    stop_value()
    nested_str()
main()
""")


def test_except_around_builtin_errors_matches_cpython():
    """The builtin operations below raise real, catchable exceptions on the
    compiled path, as they do in CPython: `int("x")` a ValueError (it used to
    answer 0), `d["zz"]` a KeyError (it used to answer the slot's zero),
    `[...][99]` an IndexError, and `1 // 0` a ZeroDivisionError. Before the
    fixes the handlers printed plausible values instead of running, so nothing
    fell over — only CPython on the same text says which answer is right."""
    test_gimple_matches_cpython("gimple_except_around_builtin_errors", """\
def safe_int(s):
    try:
        return int(s)
    except ValueError:
        return -1

def main():
    print(safe_int("12"))
    print(safe_int("x"))
    d = {"a": 1}
    try:
        print(d["zz"])
    except KeyError:
        print("no key")
    try:
        print([1, 2][99])
    except IndexError:
        print("no index")
    try:
        print(1 // 0)
    except ZeroDivisionError:
        print("div zero")
    finally:
        print("finally")
main()
""")


def test_functools_wraps_shape_reads_function_attributes_matches_cpython():
    """`functools.wraps`'s body — `wrapper.__name__ = f.__name__`,
    `wrapper.__doc__ = f.__doc__` — runs, and a compiled function used as a
    VALUE has CPython's attribute defaults.

    A compiled function used as a value is a bare `int64_t` C-function address
    with no heap object, so `f.__name__` had nowhere to go: the decorator
    compiled and then died with `AttributeError: __name__` at module init
    (measured on Lib/signal.py's `_wraps`, which is the reason signal.py could
    not be built). `mojo_func_note` (emitted where the codegen materializes a
    function value) records the word in a runtime table, so
    `mojo_obj_getattr` answers CPython's defaults for an attribute-less
    function — `__name__`/`__qualname__` the noted source name, `__doc__`/
    `__module__` None — and `mojo_setattr`'s existing per-word table carries
    whatever a decorator sets. A word that was never noted keeps the old
    behaviour exactly (a miss still raises).

    The decorator's wrapper here is called through the rebound global (so the
    `*a, **k` forwarding is exercised), and `base.__name__` / `base.__doc__`
    are read directly. What is NOT asserted is `g.__name__` after the
    rebinding: the wrapper is a nested `def`, which this codegen materializes
    as a FRESH closure object each time it is read, so an attribute set on it
    inside the decorator does not survive to the rebound global — a per-object
    identity limit, not an attribute-table one (see the contextlib doc).
    """
    test_gimple_matches_cpython(
        "gimple_functools_wraps_shape", """\
def deco(f):
    def wrapper(*a, **k):
        return f(*a, **k)
    wrapper.__name__ = f.__name__
    wrapper.__doc__ = f.__doc__
    return wrapper

def base(x):
    return x + 1

@deco
def g(x):
    return x + 1

print(g(2))
print(base.__name__)
print(base.__doc__ is None)
print(g(10))
""", filename='functools_wraps_shape.py')


def test_wraps_style_decorator_inside_a_module_level_block_matches_cpython():
    """A `_wraps`-shaped decorator on a def INSIDE a module-level block is
    rebound and runs.

    `module_gen._gmi_decorator_pass` refused every decorated def inside a
    module-level `if`/`for`/`with`/`try` block ("the global machinery only sees
    top-level bindings"), because a rebinding that was silently dropped would
    leave the call sites calling the undecorated function. The sixth session's
    `_gmh_drop_defs` made the block's other statements survive the promoted
    defs, so the rebinding is emitted; this case pins the shape that is now
    allowed and the one still refused.

    The ALLOWED shape is `functools.wraps`'s: the decorator (or the def its
    factory returns) only writes attributes on its parameter and hands the
    SAME parameter back, so the decorated name still holds the same callable —
    no call site can observe a different function. That is `Lib/signal.py`'s
    `_wraps`, whose four block-decorated wrappers are the reason for this. The
    still-refused shape (`twice`, which returns a NEW function) is pinned by
    `test_gimple.py::decorator_in_a_module_level_block_is_refused`.

    Deliberately not asserted: the attributed reads. A nested `def` read
    through the rebound global is a FRESH `MojoBoundMethod` per materialization
    (see the contextlib doc's closure-identity boundary), so `wrapped.__doc__`
    may miss — the attributes are metadata and the call result is the contract.
    """
    test_gimple_matches_cpython(
        "gimple_block_wraps_style", """\
def _wraps(wrapped):
    def decorator(wrapper):
        wrapper.__doc__ = wrapped.__doc__
        return wrapper
    return decorator

def base(x):
    return x

if True:
    @_wraps(base)
    def wrapped(x):
        return x * 2

    @_wraps(base)
    def wrapped_abs(x):
        return x if x >= 0 else -x

print(wrapped(3))
print(wrapped_abs(-4))
""", filename='block_wraps_style.py')


def test_function_value_as_dict_value_and_call_argument_matches_cpython():
    """A function used as a VALUE — in a dict, in a list, and as a call
    argument — compiles and runs.

    This is the shape the c-analyzer corpus's last diagnostic was made of: a
    function-valued DEFAULT padded into a call that has a `**dict` spread is
    lowered from `_default_expr_to_pair` as the bare `static void *
    _funcptr_<sym>` spelling, and the padding cast it directly —
    `_t10 = (int64_t)_funcptr__parse_files;` — which `-fgimple -x c` rejects
    ("invalid operand in unary operation": a cast's operand must be a
    register, not a file-scope VAR_DECL). `emit_calls._raw_gimple_operand`
    now loads the global into a temp of its own type first (the same
    `_ensure_local` step `emit_exprs._note_func_value` uses).

    The corpus build is the end-to-end proof (`gcc -x c` over 13 MB of .ci,
    0 diagnostics); this case pins the VALUE spellings themselves, which is
    where the emitter and the consumer have to agree on what a function value
    looks like at run time.
    """
    test_gimple_matches_cpython(
        "gimple_function_value_dict_and_argument", """\
def inc(x):
    return x + 1

def call(fn, x):
    return fn(x)

table = {"inc": inc}
items = [inc, inc]

print(table["inc"](4))
print(call(inc, 5))
print(items[0](6))
""", filename='function_value_dict_argument.py')


def test_swapped_container_local_beside_a_container_parameter_matches_cpython():
    """A dict local that a SWAP rebound is not "a proven number" at a call site.

    Lib/typing.py's `get_type_hints` does

        base_globals, base_locals = base_locals, base_globals     # the swap
        base_globals, base_locals = _add_type_params_to_scope(...)
        value = _eval_type(value, base_globals, base_locals, ())

    and `_eval_type`'s own body types `globalns` as a dict (`dict(globalns)`,
    `globalns[name] = ...`), while the recursive call inside it passes the
    parameter again — so the mixed-container contract saw "a container at one
    call site". The other observation was the swap: the pre-pass judges
    `_is_confident_scalar` against `gen.var_types` AS THE SCAN RUNS, where the
    swap's source was still the `int64_t` STORAGE DEFAULT, so `base_globals`
    counted as a number. typing.py was refused for that; the fix withdraws the
    confidence for a name bound from a container (directly or through a
    copy/swap edge) after the join, in `resolve_shared._infer_local_var_types`.

    This case is the reduced shape — same functions, same swap, same recursive
    `_eval_type` call — and it compiles AND runs to CPython's answer. Before
    the fix it was refused with the typing.py message.
    """
    test_gimple_matches_cpython(
        "gimple_swapped_container_local", """\
def _add_type_params_to_scope(type_params, globalns, localns, is_class):
    if not type_params:
        return globalns, localns
    globalns = dict(globalns)
    for param in type_params:
        if not is_class or param not in globalns:
            globalns[param] = 1
    return globalns, localns

def _eval_type(t, globalns, localns, type_params):
    if t == 9:
        globalns = None
        globalns = dict(globalns)
        globalns['p'] = 1
    if t == 1:
        return _eval_type(2, globalns, localns, type_params) + 1
    globalns['z'] = t
    return len(globalns)

def get_type_hints(obj, globalns=None, localns=None):
    base_globals = globalns
    base_locals = dict() if localns is None else localns
    if localns is None and globalns is None:
        base_globals, base_locals = base_locals, base_globals
    base_globals, base_locals = _add_type_params_to_scope(
        [], base_globals, base_locals, True)
    return _eval_type(1, base_globals, base_locals, ())

print(get_type_hints({'q': 1}, {'w': 2}))
""", filename='swapped_container_local.py')


def test_statement_after_a_promoted_def_in_module_block_matches_cpython():
    """A statement after a promoted `def` in a module-level block still runs.

    `module_gen`'s conditional-def promotion lifts a `def` out of a
    module-level `if`/`for`/`with`/`try` block so it becomes a real module
    function — and it used to REPLACE the block with the promoted defs alone,
    so every other statement of the block was dropped:

        if True:
            def h(x): ...
            z = 5            # never emitted: `z` read as an undeclared name (printed 0)

    (Measured on HEAD: the block's `z = 5` produced no store and `print(z)`
    read the undeclared-name placeholder.) `_gmh_drop_defs` now removes only
    the promoted defs from a copy of the block, so the rest of it runs.

    A *decorated* def in such a block stays REFUSED (see
    `decorator_in_a_module_level_block_is_refused` in test_gimple.py): the
    rebinding needs `functools.wraps`-style function-value attributes the
    compiled path does not model. The top-level decorated def here is the
    control: decoration outside a block already worked.
    """
    test_gimple_matches_cpython(
        "gimple_statement_after_promoted_def_in_module_block", """\
def deco(f):
    def wrapper(x):
        return f(x) + 1
    return wrapper

if True:
    def h(x):
        return x * 2
    z = 5

@deco
def top(x):
    return x * 3

print(h(3), z)
print(top(1))
""", filename='promoted_def_block.py')


def test_namedtuple_computed_field_list_matches_cpython():
    """`namedtuple('X', ('a',) + Base._fields)` lowers, including the field
    list of a namedtuple SUBCLASS.

    The desugar only accepted a literal spec, so a COMPUTED one stayed a
    `namedtuple(...)` call, which the compiled path refuses by name —
    inspect.py:1616's `_FrameInfo = namedtuple('_FrameInfo', ('frame',) +
    Traceback._fields)` was the one stdlib site, and it kept `inspect` (and
    everything importing it) uncompilable. `Traceback` there is a SUBCLASS of
    `_Traceback`, so the field list comes from the base.

    `fire_compiler._nt_spec_names` resolves a spec expression — a string, a
    literal list/tuple, a `+` concatenation, or `X._fields` of a namedtuple
    this module already lowered (a tuple subclass cannot add slots, so a
    subclass inherits its base's list) — and the spec argument is REWRITTEN to
    the literal tuple it denotes, so the tuple-op scan never sees a `_fields`
    read the lowered class cannot serve.
    """
    test_gimple_matches_cpython(
        "gimple_namedtuple_computed_field_list", """\
from collections import namedtuple

Base = namedtuple('Base', ('a', 'b'))
Ext = namedtuple('Ext', ('first',) + Base._fields + ('last',))
e = Ext(1, 2, 3, 4)
print(e.first, e.a, e.b, e.last)
print(e)

class Sub(Base):
    def show(self):
        return self.a + self.b

s = Sub(10, 20)
print(s.show(), s.a, s.b)
Alias = namedtuple('Alias', Sub._fields)
al = Alias(5, 6)
print(al.a, al.b)
x, y, z, w = Ext(7, 8, 9, 10)
print(x, y, z, w)
""", filename='namedtuple_computed.py')


def test_namedtuple_unpack_reads_fields_matches_cpython():
    """`x, y, z, w = <namedtuple value>` binds the class's FIELDS in order,
    with CPython's ValueError when the target count differs.

    The lowered namedtuple class has named fields and no tuple protocol, so
    unpacking used to be refused outright (`unpacking a namedtuple P value;
    ... has no tuple protocol`) — that refusal is what kept `platform.py`
    uncompilable: `system, release, _, _ = ios_ver()` unpacks a value whose
    namedtuple-ness only the CALL's return type reveals.
    `emit_stmts._unpack_namedtuple_fields` now keys on the value's static C
    type, so it also reaches a namedtuple returned by a call, and reads each
    field into its target. A count mismatch raises CPython's own texts
    ("too many values to unpack (expected N)" / "not enough values to unpack
    (expected N, got M)") as a real catchable ValueError whose `str(e)` is the
    message alone (the same prefix-free sequence a program's own
    `raise ValueError(...)` lowers to; the runtime's
    `mojo_raise_unpack_error` likewise stores the bare detail).
    """
    test_gimple_matches_cpython(
        "gimple_namedtuple_unpack_reads_fields", """\
from collections import namedtuple

Point = namedtuple('Point', ('x', 'y', 'z', 'w'))
Pair = namedtuple('Pair', ('name', 'value'))

def make(a, b, c, d):
    return Point(a, b, c, d)

p = Point(1, 2, 3, 4)
x, y, z, w = p
print(x, y, z, w)
a, b, c, d = make(5, 6, 7, 8)
print(a, b, c, d)
n, v = Pair(name='n', value=9)
print(n, v)
q, r, s, t = Point(10, 11, 12, 13)
print(q, r, s, t)
try:
    m1, m2 = p
except ValueError as e:
    print(e)
try:
    m1, m2, m3 = Pair('m', 2)
except ValueError as e:
    print(e)
""", filename='namedtuple_unpack.py')


def test_call_splat_binds_constructor_fields_matches_cpython():
    """`C(*xs)` / `C(**kw)` bind to the class's fields, with CPython's
    TypeError for the arity/binding mistakes.

    Before this the ordinary call path lowered a `*xs` argument as the
    ITERABLE VALUE, so `C(*[1, 2])` on a two-field class called
    `C___init__(c, xs, 0)` — the list bound to field `a`, `b` padded with 0 —
    and `C(**kw)` passed the dict as field `a`. Both printed a wrong line and
    exited 0 (a silent wrong answer for every class; `ssl`'s
    `DefaultVerifyPaths(..., *parts)` and `platform`'s
    `IOSVersionInfo(*result)` are the stdlib shapes).

    `emit_calls._bind_call_with_star_splat` now binds against the
    constructor's own parameter list: a literal splat by arity at compile
    time, any other iterable with a runtime `mojo_list_len` check against the
    slots the splat must fill, and a `**dict` by parameter NAME from a COPY of
    the dict (popping the caller's dict made `C(**kw)` twice silently empty it
    after the first call). Each mistake raises a real catchable TypeError —
    the excess/defect count, a missing required field, a key that is not a
    field — which the program's own `except TypeError:` arm catches.
    """
    test_gimple_matches_cpython(
        "gimple_call_splat_binds_constructor_fields", """\
class C:
    def __init__(self, a, b):
        self.a = a
        self.b = b

class Wide:
    def __init__(self, a, b, c, d, e, f):
        self.a = a
        self.b = b
        self.c = c
        self.d = d
        self.e = e
        self.f = f

xs = [1, 2]
print(C(*xs).a, C(*xs).b)
print(C(*[3, 4]).a, C(*[3, 4]).b)
three = [1, 2, 3]
try:
    C(*three)
except TypeError:
    print('runtime too many')
try:
    C(*[1, 2, 3])
except TypeError:
    print('too many')
try:
    C(*[1])
except TypeError:
    print('too few')
kw = {'a': 5, 'b': 6}
print(C(**kw).a, C(**kw).b)
try:
    C(**{'a': 1})
except TypeError:
    print('missing kw')
try:
    C(**{'a': 1, 'b': 2, 'z': 3})
except TypeError:
    print('unexpected kw')
parts = ('c', 'd', 'e', 'f')
w = Wide('a', 'b', *parts)
print(w.a, w.b, w.c, w.d, w.e, w.f)
half = {'a': 5}
print(C(**half, b=6).a, C(**half, b=6).b)
try:
    C(**{'a': 1, 'b': 2}, b=3)
except TypeError:
    print('multiple values')
try:
    C(**half, z=1)
except TypeError:
    print('unexpected explicit kw')
""", filename='call_splat.py')


def test_namedtuple_keyword_and_nonliteral_construction_matches_cpython():
    """A namedtuple constructed with KEYWORD arguments, or with values whose
    type no literal reveals, lowers and runs like CPython's.

    `fire_compiler.desugar_namedtuples` types each field from the literal
    arguments of every construction site. It used to require *only* literals
    and *only* positional arguments, and refused everything else, which kept
    `statistics` (`LinearRegression(slope=0.1, intercept=1.5)` and
    `LinearRegression(slope=slope, intercept=intercept)`), `selectors`
    (`SelectorKey(fileobj, self._fileobj_lookup(fileobj), events, data)`),
    `unittest.util` (`_Mismatch(cnt_s, cnt_t, elem)`) and `ssl`
    (`DefaultVerifyPaths(...)`) from compiling — the shared
    `namedtuple(...)` wall of the contextlib closure
    (bug:COMPILE_FAIL_collections___init__).

    Now: a keyword argument is matched to its field by NAME (and an unknown
    name or a repeated field is still refused, because CPython raises
    TypeError there), a float literal types its field `float` → `double`, and
    a non-literal argument leaves the field the kind-neutral word the rest of
    this codegen uses for an unknown value (`mojo_cstr_or_int_str` renders
    such a word by its own kind). `print` of the namedtuple itself exercises
    the generated `__repr__`, field by field.
    """
    test_gimple_matches_cpython(
        "gimple_namedtuple_keyword_and_nonliteral_construction", """\
from collections import namedtuple

Pair = namedtuple('Pair', ('left', 'right'))
Rec = namedtuple('Rec', ('a', 'b'))

def mk(a, b):
    return Pair(left=a, right=b)

def build(x, y):
    return Rec(x, y)

p = Pair(left=1.5, right='x')
q = mk(2.5, 'y')
print(p.left, p.right)
print(q.left, q.right)
print(p)
r = build(1, 2)
print(r.a, r.b)
print(r)
s = Rec(a=5, b=6)
print(s.a, s.b)
""", filename='namedtuple_construction.py')


def test_plain_list_iterator_next_copied_between_locals_matches_cpython():
    """`next(it)` over a plain list iterator, copied into a second local, is a
    plain element read — not a tagged generator word.

    `tagged_next_bind_name` used to accept any `name = next(g)` whose `g` is
    bound once, so an `it = iter(items)` / `next_ent = next(it)` /
    `ent = next_ent` chain (pprint.py's `_format_items`, and the 12-line repro
    recorded in the contextlib bug doc) claimed a BOX for names that hold an
    ordinary typed element. Nothing ever stored a box into them, so the first
    COPY raised `internal: copy of a tagged for-loop target into 'ent' did not
    keep the box (source 'next_ent')` and the module could not compile at all.
    The rule now asks the precise question (`_tagged_generator_iterable`: is
    the iterator a mixed-slot generator?), so this shape compiles to
    `ent = next_ent;` between two int64_t locals and prints the elements.
    """
    test_gimple_matches_cpython(
        "gimple_plain_iterator_next_copy_is_not_a_tagged_box", """\
def f(items):
    it = iter(items)
    try:
        next_ent = next(it)
    except StopIteration:
        return
    last = False
    while not last:
        ent = next_ent
        try:
            next_ent = next(it)
        except StopIteration:
            last = True
        print(ent)
f([1, 2, 3])

def g(items):
    it = iter(items)
    a = next(it)
    b = a
    print(b)
g([7])
""", filename='plain_iter_copy.py')


def test_sys_builtin_module_names_value_read_matches_cpython():
    """`sys.builtin_module_names` read as a VALUE is the host's tuple, not a
    dead `sys` marker read.

    The fold (`comptime.HOST_CONST_SYS_MEMBERS`) already decided a
    `if 'nt' in sys.builtin_module_names:` branch, but a bare VALUE read had no
    arm in `_lower_MemberExpr`, so it fell to the generic dynamic-getattr
    dispatch where a `sys` module marker is obj=NULL: a fatal
    `AttributeError: builtin_module_names` at run time. Real readers of it as a
    value are `pydoc.py:504`, `pyclbr.py:144`, `modulefinder.py:489`,
    `unittest/loader.py:309`. The arm lowers the AST tuple literal through the
    ordinary TupleExpr path (marked as a tuple, with element kinds), so `len`,
    membership and iteration behave exactly as CPython's tuple does.

    The ASSIGNMENT half of the same constant (os.py's
    `_names = sys.builtin_module_names`, which crashed at module init) is the
    module-level prefold; `test_import_missing_module_diagnostic.py` pins the
    emitted shape for that one.
    """
    test_gimple_matches_cpython(
        "gimple_sys_builtin_module_names_value_read_is_a_tuple", """\
import sys

names = sys.builtin_module_names
print(len(names) > 0)
print(len(sys.builtin_module_names) > 0)
print(len(sys.builtin_module_names) == len(names))
found = ''
for x in sys.builtin_module_names:
    if x == 'sys':
        found = 'yes'
print(found)
first = sys.builtin_module_names[0]
print(first == names[0])
print('sys' in sys.builtin_module_names)
print('definitely_not_a_builtin_module' in sys.builtin_module_names)
""", filename='sysbmn.py')


def test_del_missing_dict_key_raises_matches_cpython():
    """`del d[k]` raises a catchable KeyError for an ABSENT key and really
    removes a PRESENT one. It used to lower to `mojo_dict_pop_int(d, k, 0)`,
    the defaulted pop, whose miss arm answered the default: the statement was
    a silent no-op and the `except KeyError:` handler never ran. Both `del`
    lowering arms are covered — a statically typed `MojoDict *` local, and
    the dynamic dispatch an untyped parameter gets.
    """
    test_gimple_matches_cpython("gimple_del_missing_dict_key_raises", """\
def remove_from(d, k):
    try:
        del d[k]
    except KeyError:
        print("param caught")
    print(len(d))

def main():
    d = {"a": 1}
    try:
        del d["y"]
    except KeyError:
        print("del caught")
    print(len(d))
    del d["a"]
    print(len(d))
    e = {"b": 2}
    remove_from(e, "zz")
    remove_from(e, "b")
main()
""")


def test_gimple_bignum_chr_bounds_match_cpython():
    """`chr()` refuses everything outside CPython's code-point range with a
    CATCHABLE ValueError, and a float argument with TypeError.

    Before the fix `mojo_chr` was `mojo_char_to_str((char)code)` with no check
    at all: `chr(2 ** 100)` printed the low byte of the bignum box's POINTER
    and `chr(-5)` printed 0xFB, both exit 0, so a `try/except ValueError:`
    around either never caught (the 2026-12-07 coercion-site sweep, fixed
    2026-12-08).
    `chr(0)` is read back through `ord` because a one-character NUL cannot be
    printed through the C string path.
    """
    test_gimple_matches_cpython("gimple_bignum_chr_bounds", """\
def main():
    print(chr(65))
    print(ord(chr(0)))
    try:
        print(chr(2 ** 100))
    except ValueError:
        print("huge ValueError")
    try:
        print(chr(-5))
    except ValueError:
        print("negative ValueError")
    try:
        print(chr(0x110000))
    except ValueError:
        print("bound ValueError")
    try:
        print(chr(2.5))
    except TypeError:
        print("float TypeError")
main()
""")


def test_gimple_int_of_float_bignum_is_exact_and_raises_matches_cpython():
    """`int(float)` is EXACT past ±2^63 and raises for inf/NaN.

    The compiled conversion was a raw C `(int64_t)` cast, which saturates for
    an out-of-range double: `int(1e300)` answered INT64_MAX, `int(-1e300)`
    INT64_MIN and `int(1e30)` lost its last digits, all exit 0. inf/NaN had no
    raises at all. CPython answers the double's exact integer value (1e300 is
    301 digits) and raises OverflowError/ValueError respectively
    (the 2026-12-07 coercion-site sweep, fixed 2026-12-08).
    """
    test_gimple_matches_cpython("gimple_int_of_float_bignum_exact", """\
def main():
    print(int(2.7), int(-2.7))
    print(int(1e30))
    print(int(-1e30))
    print(int(1e300))
    print(int(-1e300))
    try:
        print(int(float("inf")))
    except OverflowError:
        print("inf OverflowError")
    try:
        print(int(float("-inf")))
    except OverflowError:
        print("-inf OverflowError")
    try:
        print(int(float("nan")))
    except ValueError:
        print("nan ValueError")
main()
""")


def test_gimple_range_bignum_bound_refuses_instead_of_materializing():
    """A range VALUE whose bound cannot be materialized answers a catchable
    OverflowError instead of OOM/hang, and ordinary ranges keep working.

    `mojo_range` builds a real list, so it read a bignum bound's 'I' box ADDRESS
    as the stop and started appending ~10^17 elements: `range(2 ** 100)` was
    OOM-killed pre-merge and still running at a 20 s timeout after it
    (the 2026-12-07 coercion-site sweep, fixed 2026-12-08). The semantics are
    now CPython's lazy range: construction succeeds and `r[0]` answers
    exactly (pinned by
    `test_gimple_range_bignum_lazy_getitem_matches_cpython`), while the one
    refusal that stays is the materialization answer CPython itself gives
    for a count that does not fit `Py_ssize_t` — `len(range(2 ** 100))`
    raises OverflowError "Python int too large to convert to C ssize_t",
    caught here. A bignum range whose count DOES fit (`2**100` to
    `2**100 + 5`) len()s and indexes normally. The step shapes are here
    because a bignum STEP still has an answerable, exact count (`list(range(0,
    10, 2**100))` is `[0]`), and `range(-2**63, 2**63-1, 2**63)` is the
    two-element case that proves the 128-bit walk.
    """
    test_gimple_stdout("gimple_range_bignum_bound_refuses", """\
def main():
    try:
        r = range(2 ** 100)
        print("no raise", len(r))
    except OverflowError:
        print("OverflowError caught")
    r = range(2 ** 100, 2 ** 100 + 5)
    print("len", len(r))
    print(r[0])
    print(list(range(5)))
    print(list(range(10, 0, -3)))
    print(list(range(0, 10, 2 ** 100)))
    print(list(range(10, 0, -(2 ** 100))))
    print(list(range(-2**63, 2**63-1, 2**63)))
main()
""", "OverflowError caught\nlen 5\n1267650600228229401496703205376\n"
     "[0, 1, 2, 3, 4]\n[10, 7, 4, 1]\n[0]\n[10]\n"
     "[-9223372036854775808, 0]\n")


def test_gimple_range_bignum_lazy_getitem_matches_cpython():
    """A bignum-bound `range` VALUE is lazy in the compiled path: indexing
    answers exactly as CPython does, and only `len()` of a range whose count
    does not fit refuses (with CPython's own message).

    `r = range(2 ** 100)` used to refuse at construction (the materializing
    `mojo_range` read the bound's box address as a count), so `r[0]` never
    ran. The lazy value carries start/stop/step as words, so `r[0]`/`r[1]`,
    a negative index, a bignum index past the end (IndexError), `len()` of a
    small-count bignum range, and a slice all answer exactly. CPython's
    `len(range(2 ** 100))` raises OverflowError "Python int too large to
    convert to C ssize_t" -- the one refusal that stays -- while ordinary
    int64 ranges keep their list-backed value (the last line).
    """
    test_gimple_matches_cpython("gimple_range_bignum_lazy_getitem", """\
def main():
    r = range(2 ** 100)
    print(r[0], r[1])
    print(r[-1])
    print(range(2 ** 100, 2 ** 100 + 5)[0])
    print(range(2 ** 100, 2 ** 100 + 10, 3)[2])
    print(len(range(2 ** 100, 2 ** 100 + 5)))
    try:
        len(r)
        print("no raise")
    except OverflowError:
        print("OverflowError caught")
    try:
        print(r[2 ** 100])
        print("no raise")
    except IndexError:
        print("IndexError caught")
    print(list(range(2 ** 100, 2 ** 100 + 3)))
    print(list(range(2 ** 100, 2 ** 100 + 10)[2:5]))
    print(range(5)[2], list(range(10, 0, -3)))
main()
""")


def test_gimple_range_bignum_for_loop_is_lazy():
    """A `for` over a bignum-bound `range` yields one element at a time.

    CPython's range is lazy, so `break` stops the loop without the bound ever
    being materialized. The compiled range-for must walk start/stop/step
    directly, not build a list from the bound. Shapes: an early `break` out
    of a 2**100 range, a bignum-start range of three elements, an int64
    range with a negative step (unchanged), and a bignum step (one element).
    """
    test_gimple_matches_cpython("gimple_range_bignum_for_loop_lazy", """\
def walk(lo, hi, s):
    for i in range(lo, hi, s):
        if i == 3:
            continue
        print(i)

def main():
    for i in range(2 ** 100):
        print(i)
        break
    for i in range(2 ** 100, 2 ** 100 + 3):
        print(i)
    for i in range(10, 0, -3):
        print(i)
    for i in range(0, 10, 2 ** 100):
        print(i)
    walk(0, 6, 1)
    walk(2 ** 100, 2 ** 100 + 4, 2)
    walk(2 ** 100 + 4, 2 ** 100, -2)
main()
""")


def test_gimple_range_bignum_for_loop_prints_digits():
    """The loop variable of a bignum-bound `for` is a box word in the body.

    The counter of a bignum range is an 'I' box (`mojo_box_int` /
    `mojo_range_big_next`), and the body's `print(i)` used to take the plain
    int64 spelling, printing the box's ADDRESS (2**100's limb vector read as a
    word: 4355124160, 4355124304, ...). The loop variable is now a runtime-
    kinded word for the body of a bignum-dispatch loop, so print renders the
    digits, the same spelling `print(2 ** 100)` gets.
    """
    test_gimple_matches_cpython("gimple_range_bignum_for_loop_prints_digits", """\
def main():
    for i in range(2 ** 100, 2 ** 100 + 3):
        print(i)
main()
""")


def test_gimple_range_bignum_materialize_refuses_and_lazy_index_matches():
    """The whole part-3 acceptance in one CPython-diffed program: a bignum
    `range` indexes lazily (`r[0]`, `r[1]` answer like CPython) while the one
    operation that must materialize it, `list(range(2 ** 100))`, still raises
    CPython's OverflowError, catchable, with CPython's exact message.

    The lazy value (parts 1-2) is what makes the lazy-index half possible; the
    refusal is the materialization answer CPython itself gives. The ordinary
    int64 ranges are the controls: their list-backed representation must stay
    unchanged. Kept separate from `test_gimple_range_bignum_lazy_getitem_matches_cpython`
    because this is the part-3 contract (lazy indexing AND the materialization
    refusal in the same compiled program), while part 1's test is the richer
    lazy-value sweep.
    """
    test_gimple_matches_cpython("gimple_range_bignum_materialize_and_lazy_index", """\
def main():
    r = range(2 ** 100)
    print(r[0], r[1])
    print(range(2 ** 100, 2 ** 100 + 5)[0])
    try:
        xs = list(range(2 ** 100))
        print("no raise", len(xs))
    except OverflowError as e:
        print(e)
    print(list(range(2 ** 100, 2 ** 100 + 3)))
    print(list(range(5)))
    print(list(range(10, 0, -3)))
main()
""")


def test_gimple_list_of_bignum_range_raises_cpython_message():
    """`list(range(2 ** 100))` raises OverflowError with CPython's exact text,
    catchable by `except OverflowError` in the compiled binary.

    This is the materialization shape the bignum range refusal exists for: the
    lazy-range work (parts 1/2 of the bignum coercion-site gaps) must keep this
    answer, because CPython raises exactly here when a range is materialized.
    The refusal test above only exercises `len(range(...))`; this pins the
    message text itself, which no other test does.
    """
    test_gimple_stdout("gimple_list_bignum_range_message", """\
def main():
    try:
        x = list(range(2 ** 100))
        print("no raise", len(x))
    except OverflowError as e:
        print(e)
main()
""", "Python int too large to convert to C ssize_t\n")


def test_gimple_struct_int64_field_bignum_store_is_lenient_matches_cpython():
    """A `struct`-shaped field store of a bignum keeps the exact value.

    The bug sweep called this LENIENT (real Mojo refuses an out-of-dtype value
    at the call site): both engines store the exact box and read it back
    exactly, so nothing corrupts. The decision recorded with the coercion-site
    fix is to KEEP the leniency rather than enforce a dtype that would change
    what the stdlib may store; this pins that chosen behaviour against
    CPython, which is exact too (the 2026-12-07 coercion-site sweep).
    """
    test_gimple_matches_cpython("gimple_struct_field_bignum_lenient", """\
class P:
    def __init__(self):
        self.f = 0

def main():
    p = P()
    p.f = 2 ** 100
    print(p.f)
    p.f = -(2 ** 100)
    print(p.f)
main()
""")


def test_module_scope_mixed_list_slice_reads_slots_as_values():
    """Module-scope mixed list sliced to a module/global name must preserve per-slot kinds."""
    test_gimple_matches_cpython("gimple_module_scope_mixed_list_slice", """\
a = [1, 2.5]
b = a[:]
print(b)
print(b[0])
print(b[1])

def main():
    print(b[1])

main()
""")


def test_bytes_keyed_dict_second_struct_repr():
    """Bytes-keyed dict with a second struct type must use struct repr."""
    test_gimple_matches_cpython("gimple_bytes_keyed_dict_second_struct_repr", """\
class R:
    def __init__(self):
        self.x = 1
    def __repr__(self):
        return "R<a>"

class Q:
    def __init__(self):
        self.y = "b"
    def __repr__(self):
        return "Q<b>"

def main():
    d = {b"k": R(), b"p": Q()}
    print(d)

main()
""")


def test_fieldless_struct_user_repr_in_container():
    """A struct with NO fields and NO __init__, but a user __repr__, must
    render through that __repr__ inside a list and a dict -- not as the
    object's address. The struct gets no reflective field dump, so the
    element shim must still exist and call the user's symbol directly."""
    test_gimple_matches_cpython("gimple_fieldless_struct_user_repr_in_container", """\
class L:
    def __repr__(self):
        return "L<lit>"

def main():
    print([L()])
    print({"j": L()})

main()
""")


def test_fieldless_struct_user_repr_in_set():
    """A struct with NO fields and NO __init__, but a user __repr__, must
    render through that __repr__ inside a SET too -- not as the object's
    address. A repr-only struct has no __eq__/__hash__, so the set store
    keeps it as a plain int word; the set renderer must still reach the
    user's __repr__ the way the list and dict renderers do."""
    test_gimple_matches_cpython("gimple_fieldless_struct_user_repr_in_set", """\
class L:
    def __repr__(self):
        return "L<lit>"

def main():
    print({L()})

main()
""")


def _run_child_peak_rss_kb(exe_path: str) -> int:
    """Run `exe_path` in its own process and return ITS peak resident set in
    KB. A probe interpreter does the running, so `RUSAGE_CHILDREN` holds only
    the program (this process has already reaped other children that could
    peak higher). macOS reports `ru_maxrss` in bytes, Linux in KB."""
    probe = (f"import resource, sys\n"
             f"sys.path.insert(0, {HERE!r})\n"
             "from exec_budget import run_captured\n"
             "run_captured([sys.argv[1]], text=False)\n"
             "print(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)\n")
    out = _run_bounded([sys.executable, '-c', probe, exe_path], text=True)
    rss = int(out.stdout.strip().splitlines()[-1])
    return rss // 1024 if platform.system() == 'Darwin' else rss


def test_struct_repr_fresh_string_is_not_leaked_per_element():
    """A user `__repr__` that returns a FRESH string (an f-string here) must not
    leak that string once per element the container walker prints.

    The shim copied the user's result for the walker to free, and never freed
    the original, so each element leaked ~1 KB: 30000 elements in this program
    is ~30 MB. Measured on the pre-fix tree: 35 MB peak RSS; with the fix the
    peak is 4 MB, the same as a `__repr__` that returns a literal. The
    threshold sits between the two with room on both sides.
    """
    global _PASS, _FAIL
    name = "gimple_struct_repr_fresh_string_not_leaked"
    exe_path = compile_mojo_to_gimple_exe(
        'class R:\n'
        '    def __init__(self):\n'
        '        self.x = 1\n'
        '    def __repr__(self):\n'
        '        return f"R<{self.x}>" + "y" * 1000\n'
        '\n'
        'def main():\n'
        '    xs = [R() for _ in range(100)]\n'
        '    total = 0\n'
        '    for i in range(300):\n'
        '        total = total + len(str(xs))\n'
        '    print(total)\n'
        '\n'
        'main()\n', filename='x.py')
    got = _run_bounded([exe_path], text=False, env=_SCRIBBLE_ENV)
    peak_kb = _run_child_peak_rss_kb(exe_path)
    ok = got.returncode == 0 and got.stdout.strip() == b'30180000' and peak_kb < 16 * 1024
    if ok:
        print(f"PASS  {name}: peak {peak_kb // 1024} MB")
        _PASS += 1
    else:
        print(f"FAIL  {name}: exit {got.returncode} stdout {got.stdout!r} "
              f"peak {peak_kb // 1024} MB (the fresh __repr__ string is leaked "
              f"once per element)")
        _FAIL += 1
    assert ok, f"{name}: peak {peak_kb // 1024} MB, exit {got.returncode}"


def test_struct_repr_fresh_single_value_not_leaked():
    """A user `__repr__` that returns a FRESH string must not leak that string
    when the struct is printed by itself (`print(r)`, not inside a container).

    The struct arm of `print` calls the user dunder and never releases its
    result, so each call leaked one ~1 KB f-string: 30000 prints is ~30 MB on
    the pre-fix tree. The print site must own the result the same way the
    container walkers do once the dunder's freshness is proven.
    """
    global _PASS, _FAIL
    name = "gimple_struct_repr_fresh_single_value_not_leaked"
    exe_path = compile_mojo_to_gimple_exe(
        'class R:\n'
        '    def __init__(self):\n'
        '        self.x = 1\n'
        '    def __repr__(self):\n'
        '        return f"R<{self.x}>" + "y" * 1000\n'
        '\n'
        'def main():\n'
        '    r = R()\n'
        '    for i in range(30000):\n'
        '        print(r)\n'
        '\n'
        'main()\n', filename='x.py')
    got = _run_bounded([exe_path], text=False, env=_SCRIBBLE_ENV)
    peak_kb = _run_child_peak_rss_kb(exe_path)
    ok = got.returncode == 0 and got.stdout.count(b'R<1>') == 30000 and peak_kb < 16 * 1024
    if ok:
        print(f"PASS  {name}: peak {peak_kb // 1024} MB")
        _PASS += 1
    else:
        print(f"FAIL  {name}: exit {got.returncode} peak {peak_kb // 1024} MB "
              f"(the fresh __repr__ string is leaked once per print)")
        _FAIL += 1
    assert ok, f"{name}: peak {peak_kb // 1024} MB, exit {got.returncode}"


def _assert_repr_route_not_leaked(name: str, src: str, expect_stdout: bytes) -> None:
    """Compile `src`, run it, and require the expected stdout and a peak RSS
    under 16 MB. Shared by the str()/repr() route leak tests: a fresh `__repr__`
    string (or a dump) reached through a consumer that never frees it grows the
    peak by ~1 KB per iteration, so 30000 iterations is ~30 MB."""
    global _PASS, _FAIL
    exe_path = compile_mojo_to_gimple_exe(src, filename='x.py')
    got = _run_bounded([exe_path], text=False, env=_SCRIBBLE_ENV)
    peak_kb = _run_child_peak_rss_kb(exe_path)
    ok = got.returncode == 0 and got.stdout.strip() == expect_stdout and peak_kb < 16 * 1024
    if ok:
        print(f"PASS  {name}: peak {peak_kb // 1024} MB")
        _PASS += 1
    else:
        print(f"FAIL  {name}: exit {got.returncode} stdout {got.stdout!r} "
              f"peak {peak_kb // 1024} MB (a str()/repr() result is leaked "
              f"once per iteration)")
        _FAIL += 1
    assert ok, f"{name}: peak {peak_kb // 1024} MB, exit {got.returncode}"


_FRESH_R_CLASS = (
    'class R:\n'
    '    def __init__(self):\n'
    '        self.x = 1\n'
    '    def __repr__(self):\n'
    '        return f"R<{self.x}>" + "y" * 1000\n'
    '\n'
)


def test_struct_field_dump_fresh_repr_field_not_leaked():
    """`len(str(h))` on a dataclass holding a fresh-`__repr__` struct field:
    the str route's struct arm (`_mojo_dispatch_repr`) result is never released.
    Expected peak under 16 MB; measured RED at 32 MB before the fix."""
    _assert_repr_route_not_leaked(
        "gimple_struct_field_dump_fresh_repr_not_leaked",
        _FRESH_R_CLASS +
        '@dataclass\n'
        'class H:\n'
        '    r: R\n'
        '\n'
        'def main():\n'
        '    h = H(R())\n'
        '    total = 0\n'
        '    for i in range(30000):\n'
        '        total = total + len(str(h))\n'
        '    print(total)\n'
        '\n'
        'main()\n',
        expect_stdout=b'30270000')


def test_struct_str_and_repr_of_fresh_repr_not_leaked():
    """`len(str(r))` and `len(repr(r))` on a bare struct with a fresh `__repr__`
    must not leak the dunder's result per iteration."""
    _assert_repr_route_not_leaked(
        "gimple_struct_str_of_fresh_repr_not_leaked",
        _FRESH_R_CLASS +
        'def main():\n'
        '    r = R()\n'
        '    total = 0\n'
        '    for i in range(30000):\n'
        '        total = total + len(str(r))\n'
        '    print(total)\n'
        '\n'
        'main()\n',
        expect_stdout=b'30120000')
    _assert_repr_route_not_leaked(
        "gimple_struct_repr_of_fresh_repr_not_leaked",
        _FRESH_R_CLASS +
        'def main():\n'
        '    r = R()\n'
        '    total = 0\n'
        '    for i in range(30000):\n'
        '        total = total + len(repr(r))\n'
        '    print(total)\n'
        '\n'
        'main()\n',
        expect_stdout=b'30120000')


def test_struct_repr_mixed_return_shapes_matches_cpython():
    """The repr shim frees the user's result only when EVERY `return` of the
    `__repr__` was fresh. A method that mixes shapes (a literal, a field, a
    fresh f-string) must print as CPython does, and the literal and field
    returns must never be freed: under MallocScribble a `free` of static
    storage or of a field's string aborts or prints garbage.
    """
    global _FAIL
    before = _FAIL
    test_gimple_matches_cpython("gimple_struct_repr_mixed_return_shapes", """\
class A:
    def __init__(self):
        self.name = "field"
    def __repr__(self):
        if self.name == "":
            return "A<empty>"
        return f"A<{self.name}>"

class F:
    def __init__(self):
        self.s = "stored"
    def __repr__(self):
        return self.s

class L:
    def __init__(self):
        self.k = 0
    def __repr__(self):
        return "L<lit>"

def main():
    print([A(), A()])
    a = A()
    a.name = ""
    print([a, A()])
    print({"k": F(), "j": L()})
    print([F(), F(), L()])

main()
""")
    assert _FAIL == before, "struct repr mixed return shapes diverged from CPython"


def test_gimple_bytes_set_element_repr_matches_cpython():
    """A bytes element of a set renders as bytes (`b'a'`), not as its slot's
    never-written int word.

    The emitted `_mojo_repr_set` had no tag-2 (bytes) arm, so a bytes slot fell
    into `mojo_repr_int(val_i)`, which reads an uninitialised word (`{0, 0}`).
    CPython prints `{b'a'}`. Only single-element sets are printed directly:
    a multi-element set's iteration order is PYTHONHASHSEED-dependent on
    CPython's side (see `test_gimple_set_param_container_kind_from_its_call_sites`).
    The grown case (`_set_grow` replays the slots) is a set that has gone
    through many adds before it is read.

    The helper reports a mismatch by bumping `_FAIL` rather than raising, so
    this asserts the counter did not move: under pytest that is the only way
    the mismatch is visible.
    """
    global _FAIL
    before = _FAIL
    test_gimple_matches_cpython("gimple_bytes_set_element_repr", """\
def main():
    s = {b'a'}
    print(s)
    print(repr({b'x'}))
    g = set()
    for i in range(20):
        g.add(b'k')
        g.add(b'g' + str(i).encode())
    print(len(g), b'k' in g)
    print(len(repr(g)))

main()
""")
    assert _FAIL == before, "bytes set element repr diverges from CPython"


# Keep the existing main if present; append our test call via module globals not needed
# The test will be discovered by name if run differently, but easier to just run it directly
if __name__ == '__main__':
    # Run all tests including our new one
    try:
        test_functools_wraps_shape_reads_function_attributes_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_wraps_style_decorator_inside_a_module_level_block_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_function_value_as_dict_value_and_call_argument_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_swapped_container_local_beside_a_container_parameter_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_statement_after_a_promoted_def_in_module_block_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_namedtuple_computed_field_list_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_namedtuple_unpack_reads_fields_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_call_splat_binds_constructor_fields_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_namedtuple_keyword_and_nonliteral_construction_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_plain_list_iterator_next_copied_between_locals_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_sys_builtin_module_names_value_read_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_slice_of_mixed_list_reads_slots_as_values()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_star_unpack_of_generator_expression_in_call()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_star_unpack_doc_symptom_program()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_generator_string_value_slot_over_inline_sorted()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_generator_over_sorted_dict_keys_is_string_typed()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_str_param_read_wrong_after_empty_list_caller()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_for_loop_over_plain_function_returning_a_generator()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_tuple_set_slot_survives_sibling_slot_disagreement()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_bignum_chr_bounds_match_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_int_of_float_bignum_is_exact_and_raises_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_range_bignum_bound_refuses_instead_of_materializing()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_range_bignum_lazy_getitem_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_range_bignum_materialize_refuses_and_lazy_index_matches()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_list_of_bignum_range_raises_cpython_message()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_struct_int64_field_bignum_store_is_lenient_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_module_scope_mixed_list_slice_reads_slots_as_values()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_bytes_keyed_dict_second_struct_repr()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_fieldless_struct_user_repr_in_container()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_fieldless_struct_user_repr_in_set()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_genexp_over_range_next_shapes_match_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_subclass_container_backing_store()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_subclass_inherited_ops_route_to_backing_store()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_subclass_opaque_word_ops()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_subclass_in_list_typed_slot_reads_back_as_list()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_dict_subclass_missing_value_not_reread_as_zero()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_dict_subclass_bool_key_iteration_preserves_boolness()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_dict_subclass_missing_receives_bool_key_as_text()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_module_class_attr_call_value_regression()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_none_held_beside_an_unproven_binding_is_a_needle_by_value()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_struct_init_zeroes_storage_before_setting_type_id()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_dict_equality_by_value_for_integer_keys()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_range_bignum_for_loop_is_lazy()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_range_bignum_for_loop_prints_digits()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_struct_repr_fresh_string_is_not_leaked_per_element()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_struct_repr_fresh_single_value_not_leaked()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_struct_field_dump_fresh_repr_field_not_leaked()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_struct_str_and_repr_of_fresh_repr_not_leaked()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_struct_repr_mixed_return_shapes_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_gimple_bytes_set_element_repr_matches_cpython()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_list_subclass_in_list_typed_slot_reads_back_as_list()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_dict_subclass_in_dict_typed_slot_reads_back_as_dict()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_standalone_tests_are_invoked_by_the_driver()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_bounded_memory_verdict_is_growth_over_baseline()
    except Exception as e:
        print(f"ERR: {e}")
    main()
