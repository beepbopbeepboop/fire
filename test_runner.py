"""Test runner that compiles and executes mojo programs.

Compiles mojo source to C with `gimple_codegen.compile_to_c`, links it against
the C runtime with gcc, and executes the resulting executable to verify
behavior. Nothing here runs a prebuilt compiler binary: this suite is a test of
codegen, driven from python3 through the reference path, so it needs no
`build/` artifact at all.
"""
import os
import sys
import subprocess
import tempfile
from build_config import find_gcc
from exec_budget import (COMPILE_TIMEOUT_S, BudgetExceeded, run_captured,
                         run_program)

HERE = os.path.dirname(os.path.abspath(__file__))

_PASS = 0
_FAIL = 0


def compile_mojo_to_executable(mojo_src: str) -> str:
    """Compile mojo source to executable, return path to executable."""
    from gimple_codegen import compile_to_c

    with tempfile.NamedTemporaryFile(mode='w', suffix='.c', delete=False) as f:
        # Compile mojo to C (without GIMPLE annotations for executability)
        c_code = compile_to_c(mojo_src)
        f.write(c_code)
        c_file = f.name

    exe_file = c_file.replace('.c', '.exe')

    try:
        # Compile C to executable using gcc
        runtime_dir = os.path.join(HERE, 'runtime')
        result = subprocess.run(
            [find_gcc(),
             f'-I{runtime_dir}',
             '-o', exe_file, c_file,
             os.path.join(runtime_dir, 'fire_runtime.c'), '-lm'],
            capture_output=True,
            text=True,
            # A `gcc` over one module: the COMPILE budget, not a literal. See
            # exec_budget.py for the measurement behind the number.
            timeout=COMPILE_TIMEOUT_S
        )
        if result.returncode != 0:
            raise RuntimeError(f"gcc compilation failed: {result.stderr}")
        return exe_file
    finally:
        try:
            os.unlink(c_file)
        except:
            pass


# Was a wall budget: 10 s, raised to 60, then to the shared `RUN_TIMEOUT_S`
# (120 s), each time after a loaded gate fired it on a program that runs in
# milliseconds -- `int_is_64bit` in 2026-09. The last raise was still not a fix:
# on 2026-12-09 `test_simple_mojo` reached 120 s in the full gate and passed
# 17/17 alone in ~100 s. A wall budget is a claim about the machine, and the
# gate's load is not bounded by anything this file can know.
#
# The wedge this file has to catch is an image that SPINS, and that is a fact
# about CPU time, which load does not inflate: a starved child accumulates CPU
# only as fast as it is scheduled, while a spinning one burns it whatever the
# load. `exec_budget.run_program` enforces that with `RLIMIT_CPU` and keeps the
# wall clock only as a backstop for a child that consumes no CPU at all (see
# there for the measurements and the three states). The gate red at
# `8676ef1bd6` is the case that forced the move, and the three self-tests at
# the bottom of `run_tests` pin the behaviour.


def run_executable(exe_path: str) -> int:
    """Execute the program and return its exit code."""
    return run_program([exe_path]).rc


def run_executable_capture(exe_path: str) -> tuple:
    """Execute the program, returning (exit code, decoded stdout)."""
    r = run_program([exe_path])
    return r.rc, r.stdout.decode('utf-8', errors='replace')


def test_file_output(name: str, mojo_path: str, must_contain: str, must_not_contain: str = None):
    """Compile a .mojo FILE (not an inline snippet) and assert on its stdout,
    for programs that report success via printed text rather than a return
    code (e.g. a self-check that tallies pass/fail counts internally)."""
    global _PASS, _FAIL
    exe_path = None
    try:
        with open(mojo_path) as f:
            mojo_src = f.read()
        exe_path = compile_mojo_to_executable(mojo_src)
        rc, out = run_executable_capture(exe_path)
        ok = must_contain in out and (must_not_contain is None or must_not_contain not in out)
        if ok:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {must_contain!r} in output (rc={rc}):\n{out}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


def test_execution(name: str, mojo_src: str, expected_return: int = 0):
    """Test that mojo code compiles and executes with expected return code."""
    global _PASS, _FAIL
    exe_path = None
    try:
        exe_path = compile_mojo_to_executable(mojo_src)
        result = run_executable(exe_path)
        if result == expected_return:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected return {expected_return}, got {result}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
    finally:
        if exe_path:
            try:
                os.unlink(exe_path)
            except:
                pass


def run_tests():
    """Run all execution tests."""

    # 1. Simple return
    test_execution("simple_return", """\
def main() -> Int:
    return 42
""", expected_return=42)

    # 2. Arithmetic
    test_execution("arithmetic", """\
def main() -> Int:
    var x: Int = 10
    var y: Int = 32
    return x + y
""", expected_return=42)

    # 3. Control flow
    test_execution("control_flow", """\
def main() -> Int:
    var x: Int = 5
    if x > 0:
        return 42
    else:
        return 0
""", expected_return=42)

    # 4. Loops
    test_execution("loop_sum", """\
def main() -> Int:
    var s: Int = 0
    for i in range(10):
        s = s + i
    return s
""", expected_return=45)

    # 5. Function call
    test_execution("function_call", """\
def add(a: Int, b: Int) -> Int:
    return a + b

def main() -> Int:
    return add(20, 22)
""", expected_return=42)

    # 6. While loop
    test_execution("while_loop", """\
def main() -> Int:
    var x: Int = 1
    var result: Int = 0
    while x < 8:
        result = result + x
        x = x + 1
    return result
""", expected_return=28)

    # 7. Factorial
    test_execution("factorial", """\
def factorial(n: Int) -> Int:
    if n <= 1:
        return 1
    else:
        return n * factorial(n - 1)

def main() -> Int:
    return factorial(5)
""", expected_return=120)

    # 8. Print statement
    test_execution("print_stmt", """\
def main():
    print(42)
""", expected_return=0)

    # 9. Int is the 64-bit machine word (ABI: Int = int64_t). 3e9 overflows a
    #    32-bit int, so this returns 42 only if Int arithmetic is genuinely 64-bit.
    test_execution("int_is_64bit", """\
def main() -> Int:
    var x: Int = 3000000000
    var y: Int = x + x
    if y == 6000000000:
        return 42
    return 1
""", expected_return=42)

    # 10. Slice of an unannotated list param, then concat. Regression for the
    #     slice->'int' hallucination: the param `items` must infer as a list (it
    #     is sliced), the slice must carry the list type, and list+list must be
    #     concat. Before the fix this compiled to pointer-arithmetic garbage and
    #     crashed at runtime. [1,2] + [99] -> len 3.
    test_execution("slice_then_concat", """\
def take(items):
    head = items[:2]
    return head + [99]

def main() -> Int:
    xs = [1, 2, 3, 4]
    r = take(xs)
    return len(r)
""", expected_return=3)

    # 11. Nested list of floats: append inner double-lists, then read grid[i][j].
    #     Regression for lost nested element type on append -> inner read used the
    #     int getter on a double list and returned 0 (silent). The append must carry
    #     the inner list's element type as the container's nested element type so
    #     grid[i][j] reads with mojo_list_get_double.
    test_execution("nested_float_list", """\
def main() -> Int:
    grid = []
    grid.append([10.0, 20.0, 30.0])
    grid.append([40.0, 50.0, 60.0])
    a = grid[0][0]
    b = grid[1][2]
    if a == 10.0:
        if b == 60.0:
            return 42
    return 1
""", expected_return=42)

    # 12. Cross-call element-type contract: a function receives a list-of-float-
    #     lists and reads grid[0][0]. The element type must cross the call
    #     boundary (caller knows it; the param does not, on its own), so the
    #     callee reads with mojo_list_get_double and its return infers as double.
    #     Before the contract this returned/printed 0 (silent).
    test_execution("xcall_nested_elem", """\
def head_x(grid):
    return grid[0][0]

def main() -> Int:
    g = []
    g.append([7.0, 8.0])
    g.append([9.0, 10.0])
    if head_x(g) == 7.0:
        return 42
    return 1
""", expected_return=42)

    # 13. Cross-call scalar contract: an unannotated scalar param defaults to the
    #     int64_t machine word, so a double argument truncated (bnbody's dt=0.01
    #     -> 0 froze the sim). The param type must follow the (unanimous) call-site
    #     argument type: scale(double, double) -> double. 4.0 * 0.5 == 2.0.
    test_execution("xcall_scalar_double", """\
def scale(x, factor):
    return x * factor

def main() -> Int:
    f = 0.5
    r = scale(4.0, f)
    if r == 2.0:
        return 42
    return 1
""", expected_return=42)

    # 14. Nested tuple unpacking: (a, b), (c, d) = pairs[0], pairs[1]. The unpack
    #     targets are themselves tuples; before the fix the inner names were never
    #     declared ('a'/'c' undeclared). 10 + 30 == 40.
    test_execution("nested_tuple_unpack", """\
def f(pairs):
    (a, b), (c, d) = pairs[0], pairs[1]
    return a + c

def main() -> Int:
    p = []
    p.append([10, 20])
    p.append([30, 40])
    return f(p)
""", expected_return=40)

    # 15. Dict-of-dicts: a dict whose values are dicts. The value type must be
    #     recorded on assignment and recovered on read so the inner .get() reads
    #     as a dict, not as garbage. Before the fix this silently crashed.
    test_execution("dict_of_dicts", """\
def main() -> Int:
    outer = {}
    inner = {}
    inner["x"] = 5
    outer["k"] = inner
    got = outer["k"]
    return got.get("x", 0)
""", expected_return=5)

    # 16. Dict comprehension + lookup. Exercises the dict-comprehension lowering
    #     (key coercion to char*, value store) end-to-end. out["b"] == 1.
    test_execution("dict_comprehension", """\
def main() -> Int:
    out = {k: 1 for k in ["a", "b", "c"]}
    return out.get("b", 0)
""", expected_return=1)

    # 17. test_simple.mojo: a hand-written self-check exercising arithmetic,
    #     comparisons, booleans, collections, control flow, and function calls
    #     end-to-end. It tallies its own pass/fail counts internally and prints
    #     a SUCCESS/FAILURE marker rather than returning a distinguishing exit
    #     code, so this asserts on stdout instead of the return code.
    test_file_output(
        "test_simple_mojo",
        os.path.join(HERE, 'test_simple.mojo'),
        must_contain="SUCCESS: All tests passed",
        must_not_contain="FAILURE",
    )

    # 18-22. The bounds the corpus above runs UNDER (the 8676ef1bd6 gate red).
    # These are about the harness, not the codegen: a loaded machine must not be
    # able to turn a healthy image into a failure, a spinning image must still
    # be caught, a child that consumes no CPU at all must not hold the job open,
    # the capture semantics the cases above rely on must stay separate, and the
    # drop-in a converted suite calls must hand back exactly those semantics.
    _harness_case("budget_starved_child_is_not_a_wedge",
                  _starved_child_is_not_a_wedge)
    _harness_case("budget_spinning_child_is_a_wedge",
                  _spinning_child_is_a_wedge)
    _harness_case("budget_blocked_child_hits_the_wall_backstop",
                  _blocked_child_hits_the_wall_backstop)
    _harness_case("budget_exit_status_and_streams_are_separate",
                  _exit_status_and_streams_are_separate)
    _harness_case("budget_run_captured_returns_the_subprocess_shape",
                  _run_captured_returns_the_subprocess_shape)
    _harness_case("budget_check_flags_wall_run_sites_and_passes_converted_ones",
                  _check_flags_wall_run_sites_and_passes_converted_ones)
    _harness_case("budget_run_cpu_bounded_batch_has_no_wall_run_site",
                  _converted_run_sites_carry_no_wall_budget)


def _harness_case(name, fn):
    """Report one harness self-check in the same PASS/FAIL tally as the cases."""
    global _PASS, _FAIL
    try:
        fn()
        print(f"PASS  {name}")
        _PASS += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def _starved_child_is_not_a_wedge():
    """A child the OS stops for a while is STALLED, not wedged.

    This is the 2026-12-09 gate failure made deterministic: the child's wall
    clock runs far past its CPU time because it is not being scheduled. A
    wall-clock budget reports that as a failure on the compiled image; the CPU
    bound must not, because the image did nothing wrong. Run on the DEFAULT
    bounds, which are the ones `run_executable` uses for every corpus case.
    """
    import signal
    import threading
    import time

    stopped = []

    def start(pid):
        try:
            os.kill(pid, signal.SIGSTOP)
        except ProcessLookupError:
            return
        stopped.append(pid)
        t = threading.Timer(1.5, os.kill, (pid, signal.SIGCONT))
        t.daemon = True
        t.start()

    started = time.monotonic()
    r = run_program(
        [sys.executable, '-c', 'import time; time.sleep(0.2); print("ok")'],
        on_start=start)
    elapsed = time.monotonic() - started
    assert stopped, 'the child exited before it could be stopped'
    assert r.rc == 0, f'expected exit 0, got {r.rc} (stderr {r.stderr!r})'
    assert b'ok' in r.stdout, r.stdout
    # The stop really did inflate the wall clock, which is what makes this the
    # gate's failure: without it the child finishes in well under a second.
    assert elapsed >= 1.4, f'the child was not actually stalled ({elapsed:.2f}s)'


def _spinning_child_is_a_wedge():
    """A child that spins is caught by CPU time, not by waiting out a wall budget."""
    import time

    started = time.monotonic()
    try:
        run_program([sys.executable, '-c', 'while True: pass'],
                    cpu_s=1, wall_s=30)
    except BudgetExceeded as e:
        elapsed = time.monotonic() - started
        assert e.kind == 'cpu', f'expected the CPU bound, got {e.kind}: {e}'
        assert elapsed < 20, (f'the CPU bound took {elapsed:.1f}s of wall '
                              f'clock to fire; it must not wait for the wall '
                              f'backstop')
        return
    raise AssertionError('a spinning child finished without hitting its bound')


def _blocked_child_hits_the_wall_backstop():
    """A child that consumes no CPU is bounded, and reported as a stall."""
    import time

    started = time.monotonic()
    try:
        run_program([sys.executable, '-c', 'import time; time.sleep(60)'],
                    cpu_s=30, wall_s=1)
    except BudgetExceeded as e:
        assert e.kind == 'wall', f'expected the wall backstop, got {e.kind}: {e}'
        assert 'not a verdict on the image' in str(e), str(e)
        assert time.monotonic() - started < 15, 'the backstop did not fire promptly'
        return
    raise AssertionError('a blocked child finished without hitting a bound')


def _exit_status_and_streams_are_separate():
    """`run_program` keeps the exit status and the two streams apart.

    `test_file_output` asserts a marker is in STDOUT and absent, and a runtime
    warning on stderr must not be able to satisfy it, so the split is load
    bearing rather than cosmetic.
    """
    r = run_program([sys.executable, '-c',
                     'import sys; print("out"); print("err", file=sys.stderr);'
                     ' sys.exit(7)'])
    assert r.rc == 7, f'expected exit 7, got {r.rc}'
    assert r.stdout == b'out\n', r.stdout
    assert r.stderr == b'err\n', r.stderr


def _check_flags_wall_run_sites_and_passes_converted_ones():
    """`exec_budget.py --check FILE` is the per-file pin the conversion parts use.

    A fixture with a `subprocess.run(..., timeout=RUN_TIMEOUT_S)` run site must
    fail with its `path:line:` naming the site, a fixture that runs its child
    through `run_captured` must pass, and a missing path must fail naming the
    path rather than passing silently.
    """
    exec_budget = os.path.join(HERE, 'exec_budget.py')
    with tempfile.TemporaryDirectory() as d:
        unconverted = os.path.join(d, 'unconverted.py')
        with open(unconverted, 'w') as f:
            f.write('import subprocess\n'
                    'from exec_budget import RUN_TIMEOUT_S\n'
                    'subprocess.run(["true"], timeout=RUN_TIMEOUT_S)\n')
        converted = os.path.join(d, 'converted.py')
        with open(converted, 'w') as f:
            f.write('from exec_budget import run_captured\n'
                    'run_captured(["true"])\n')
        missing = os.path.join(d, 'no_such_file.py')

        def check(*paths):
            return subprocess.run(
                [sys.executable, exec_budget, '--check', *paths],
                capture_output=True, text=True, cwd=HERE)

        r = check(unconverted)
        assert r.returncode != 0, f'a run site passed --check: {r.stdout!r}'
        assert f'{unconverted}:3: subprocess.run(timeout=RUN_TIMEOUT_S)' in r.stdout, \
            r.stdout

        r = check(converted)
        assert r.returncode == 0, f'a converted file failed --check: {r.stdout!r}{r.stderr!r}'
        assert r.stdout == '', r.stdout

        r = check(missing)
        assert r.returncode != 0, 'a missing path passed --check'
        assert missing in r.stderr, r.stderr


def _run_captured_returns_the_subprocess_shape():
    """`run_captured` is the drop-in a converted suite's run sites call.

    It has to hand back exactly the shape (and the stream policy) a
    `subprocess.run(..., capture_output=True, timeout=...)` call site read,
    because the conversion is only a change of BOUND: `text=True` is `str`,
    `text=False` is BYTES, and the bytes one matters -- a row that decodes a
    refusal itself is checking the bytes, so a replacement character from an
    eager decode would satisfy exactly the assertion the row exists to make.
    """
    r = run_captured([sys.executable, '-c',
                      'import sys; print("out"); print("err", file=sys.stderr);'
                      ' sys.exit(7)'])
    assert r.returncode == 7, f'expected exit 7, got {r.returncode}'
    assert r.stdout == 'out\n', repr(r.stdout)
    assert r.stderr == 'err\n', repr(r.stderr)
    b = run_captured([sys.executable, '-c', 'print("h\u00e9llo")'], text=False)
    assert b.returncode == 0, f'expected exit 0, got {b.returncode}'
    assert isinstance(b.stdout, bytes), f'text=False returned {type(b.stdout)}'
    assert b.stdout == 'h\u00e9llo\n'.encode(), b.stdout


# The seven test files whose run sites were converted from wall-clock run
# budgets to exec_budget.run_captured (GATE run-budget part11).
# Every child run in them goes through `run_captured`, so none may keep a
# RUN-budget wall `timeout=` (a compile keeps its wall budget and is exempt by
# name). Same walk `exec_budget.py --census --run-budget` uses.
_RUN_CPU_BOUNDED_BATCH = (
    'test_regress_codegen_generator_frame.py',
    'test_regress_gpu_offload_validation_modular_part1.py',
    'test_regress_gpu_offload_validation_modular_part8.py',
    'test_regress_list_extend_owned_kinds.py',
    'test_regress_list_slot_store_kind.py',
    'test_regression_ctor_temp_field_read_loses_element_type.py',
    'test_arm64_emission.py',
    # run-budget part17: formal files whose run sites moved to `run_captured`.
    'test_formal_metamorph.py',
    'test_formal_mlir_precedence.py',
    'test_formal_peephole.py',
    'test_formal_platform.py',
    'test_formal_posixpath.py',
    'test_formal_random.py',
    'test_formal_reproducible.py',
)


def _converted_run_sites_carry_no_wall_budget():
    # The census definition (`exec_budget.run_budget_sites`), not a second
    # name filter over the broad walk: a param-threaded budget on a
    # `sys.executable` run is a run site the name filter alone would miss.
    import ast
    from exec_budget import run_budget_sites
    found = []
    for rel in _RUN_CPU_BOUNDED_BATCH:
        with open(os.path.join(HERE, rel), encoding='utf-8') as f:
            tree = ast.parse(f.read(), filename=rel)
        for line, call, budget in run_budget_sites(tree):
            found.append(f'{rel}:{line}: {call}(timeout={budget})')
    assert not found, 'run site(s) still on a wall budget: ' + '; '.join(found)


def main():
    print("=" * 60)
    print("MOJO EXECUTION TESTS")
    print("=" * 60)

    run_tests()

    print()
    print(f"Results: {_PASS} passed, {_FAIL} failed")
    sys.exit(0 if _FAIL == 0 else 1)


if __name__ == '__main__':
    main()
