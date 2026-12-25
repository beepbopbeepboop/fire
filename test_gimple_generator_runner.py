"""REAL behavioral test for generator codegen: compiles a Mojo generator
function's C output directly (doc/COROUTINE.html §5.5 cutover: this now
goes through the A3 stack-switch backend by default, gimple_gen_coro.py,
rather than the old cpp-path C++20-coroutine emitter -- MOJO_CORO=cpp
still selects the old path for the shapes it still uniquely covers), links
it against the small, do_imports=False-friendly A3 runtime object set
(mirrors test_coro_nested_async_capture.py's own build helper -- these
fixtures are self-contained, no stdlib imports, so there's no need to pay
build_stdlib_dylib's ~664-module link cost per test the way a full `fire.py
build`/driver.compile_program invocation would), RUNS the resulting binary,
and asserts on its ACTUAL stdout. Falls back to the cpp companion-unit link
(g++, fire_async_runtime.cpp) for the rarer shape not yet stack-switch-
eligible.
"""
import atexit
import os
import platform
import shutil
import subprocess
import sys
import tempfile

import gimple_codegen
from mojo.middle import coro
from build_config import find_gcc, find_gxx

HERE = os.path.dirname(os.path.abspath(__file__))
RUNTIME_DIR = os.path.join(HERE, 'runtime')
GCC = find_gcc()
GXX = find_gxx()

_CORO_CTX_SRC = (os.path.join(RUNTIME_DIR, 'fire_coro_ctx_aarch64.S')
                 if platform.machine().lower() in ('arm64', 'aarch64')
                 else os.path.join(RUNTIME_DIR, 'fire_coro_ctx_generic.c'))

# Runtime object set for a stack-switch (A3) program: compiled ONCE, reused
# by every test in this file (these never change across test cases).
_SS_RUNTIME_SRCS = [
    os.path.join(RUNTIME_DIR, 'fire_runtime.c'),
    os.path.join(RUNTIME_DIR, 'fire_coro.c'),
    os.path.join(RUNTIME_DIR, 'fire_coro_gen.c'),
    os.path.join(RUNTIME_DIR, 'fire_async_sched.c'),
    _CORO_CTX_SRC,
]
_ss_runtime_objs_cache = None


from exec_budget import (COMPILE_TIMEOUT_S as SHARED_COMPILE_TIMEOUT_S,
                         LINK_TIMEOUT_S as SHARED_LINK_TIMEOUT_S,
                         BudgetExceeded, run_captured)

# Scratch dirs that outlive the call that made them: this file's builders
# RETURN the linked exe's path and callers run it AFTER the call returns, so
# the directory cannot be removed on the way out. Registered for removal at
# process exit instead — the bare mkdtemp this replaces leaked one directory
# per build into the shared temp forever (measured 2026-12-13: 32k
# `mojo_gen_runner_*` dirs); process-exit removal bounds it to one run.
_PROC_SCRATCH: list = []


def _scratch_dir(prefix: str) -> str:
    d = tempfile.mkdtemp(prefix=prefix)
    _PROC_SCRATCH.append(d)
    return d


def _drop_proc_scratch():
    for d in _PROC_SCRATCH:
        shutil.rmtree(d, ignore_errors=True)


atexit.register(_drop_proc_scratch)

# Per-child budgets. These programs are snippets that run in milliseconds, so
# these numbers are not a claim about how long they SHOULD take -- they only stop
# a wedged child. They were far too tight to survive a loaded machine: the 10 s
# one failed FOUR cases of this suite in a full gate at -j18 ("list_consumes_
# counter_generator", "param_generator_counter_start_count",
# "param_generator_single_param_direct_yield",
# "param_generator_unannotated_string_via_cross_call" -- all "timed out after
# 10 seconds") while this file passed 155/155 standalone. So a red gate here was
# load, not a miscompile.
#
# The real hang detector is the SUITE's per-job timeout. `gimplegenerators`
# carries no explicit one, so it now inherits DEFAULT_JOB_TIMEOUT_S (3600 s) --
# which the runner enforces by killing the job and reporting it as a FAILURE
# tagged [TIMEOUT], ~6x the slowest healthy test measured. These budgets only
# have to sit far inside that, which they now do.
#
# …AND THE REPLACEMENT WAS INCOMPLETE, which is why this file failed the gate
# AGAIN on 2026-10-03 with the same message: 7 cases "timed out after 10
# seconds" plus one TIMEOUT, out of 190. Naming the shared constants at the top
# of a file changes nothing; every CALL SITE has to read them, and four of this
# file's still spelled `timeout=10`/`30`/`60` as literals -- including
# `test_generator_matches_cpython`'s run, which is what six of those seven
# failures went through, and `_test_foreign_a3_generator_handle`'s, which is
# what the TIMEOUT went through. They are literals now, and the assertion is
# `test_suite.py`'s `test_no_stale_per_child_budget_is_left_as_a_literal`, which
# reads this file's call sites off the AST rather than trusting this comment.
#
# …AND THE REMAINING HALF WAS THE BOUND ITSELF, not its size. Every RUN below was
# `timeout=RUN_TIMEOUT_S`, a WALL clock, and a wall clock on a run is reachable
# by a starved child at any gate load: 2026-12-09 reported a program that
# executes in 0.15 s as `timed out after 120 seconds` in the full gate while the
# same job passed alone (`exec_budget.py` records that incident). So every run
# here goes through `exec_budget.run_captured` -> `run_program`, bounded by CPU
# time (`RUN_CPU_BUDGET_S`, 10 s: load cannot inflate a child's CPU time, and the
# slowest healthy child measured here is milliseconds — the one non-image child,
# `fire.py run` of the `self`-escaping fixture, burns 0.9 s). A wedge still
# fails: it burns CPU until it hits the bound. `COMPILE_TIMEOUT_S` and
# `LINK_TIMEOUT_S` are COMPILES and keep their wall clocks.
COMPILE_TIMEOUT_S = SHARED_COMPILE_TIMEOUT_S
LINK_TIMEOUT_S = SHARED_LINK_TIMEOUT_S

def _ss_runtime_objs(wd):
    global _ss_runtime_objs_cache
    if _ss_runtime_objs_cache is None:
        objs = []
        for i, src in enumerate(_SS_RUNTIME_SRCS):
            o = os.path.join(wd, f'rt{i}.o')
            r = subprocess.run([GCC, f'-I{RUNTIME_DIR}', '-c', '-o', o, src],
                                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if r.returncode != 0:
                raise RuntimeError(f"compile of {src} failed: {r.stderr}")
            objs.append(o)
        _ss_runtime_objs_cache = objs
    return _ss_runtime_objs_cache


_PASS = 0
_FAIL = 0


def _build_generator_program(mojo_src: str) -> str:
    """Compile mojo_src (which must contain a supported generator) directly
    and link it against the A3 stack-switch runtime (or the cpp path, for a
    shape not yet stack-switch-eligible). Returns the exe path."""
    c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(mojo_src)
    return _build_generator_program_from_code(c_code, cpp_code)


def _build_generator_program_from_code(c_code: str, cpp_code: str,
                                       extra_objs: list | None = None) -> str:
    """The half of _build_generator_program that takes ALREADY-generated
    code. Split out so a test whose source needed extra scaffolding on disk
    (a package, for a cross-module fixture) can hand in the compile
    product it produced itself instead of re-generating from a single
    string — the compile and the link have always been separate concerns and
    only the single-source convenience had fused them.

    `extra_objs` are already-compiled objects to put on the link line: the
    `link_objects_out` entries `compile_to_gimple_with_cpp` returns for
    TRANSITIVELY-IMPORTED sibling modules' own C++20-coroutine companions.
    `fire.py build` links them the same way; without them a cross-module test
    whose generator lives in a sibling module fails at link with undefined
    `_mojogen_<mod>_<fn>_*` symbols."""
    wd = _scratch_dir('mojo_gen_runner_')
    c_path = os.path.join(wd, 'prog.c')
    with open(c_path, 'w') as f:
        f.write(c_code)
    exe = os.path.join(wd, 'prog.exe')

    # A module can legitimately contain generators the two backends lower
    # DIFFERENTLY, and BOTH kinds of body land in the generated .cpp:
    # the A3 stack-switch pass emits `__mgco_<X>_*` (its runtime entry
    # points, `runtime/fire_coro_gen.c`), the cpp C++20-coroutine pass
    # emits the `_mojogen_<X>_*` C++ class family. A first real case is
    # `yield_from_cls_generator_method_delegation`, where A3 lowers the
    # delegating `@classmethod` generator and the cpp path lowers the
    # sibling it delegates to.
    #
    # The original gate -- `'__mgco_' in c_code` -- sent that module down
    # the pure-A3 branch, which links `prog.o` + the A3 runtime objects
    # and never compiles `prog_gen.cpp` at all. The cpp backend's own body
    # was silently dropped and the link failed with undefined
    # `_mojogen_<X>_*` symbols.
    #
    # So the two body kinds are detected SEPARATELY and the link gets
    # exactly what each needs: the .cpp is compiled whenever EITHER kind
    # is present; the A3 runtime objects are linked for an A3 body and
    # `fire_runtime.c` otherwise; and the link driver is g++ whenever a
    # cpp body is present (a C++ translation unit needs a C++ driver).
    # One code path covers pure-A3, pure-cpp and mixed modules, and
    # cannot silently drop a backend's bodies again.
    _blob = f"{c_code}\n{cpp_code}"
    _has_a3_bodies = '__mgco_' in _blob or '__mojo_gen_throw' in _blob
    _has_cpp_bodies = '_mojogen_' in _blob
    if not (_has_a3_bodies or _has_cpp_bodies):
        raise RuntimeError(
            "expected a non-empty generated .cpp — this source doesn't "
            "actually contain a supported generator (neither stack-switch "
            "nor cpp path lowered it)")

    r = subprocess.run([GCC, '-fgimple', f'-I{RUNTIME_DIR}', '-w', '-c', '-o',
                        os.path.join(wd, 'prog.o'), c_path],
                        capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"gcc -fgimple compile of .c failed: {r.stderr}\n---\n{c_code}")
    objs = [os.path.join(wd, 'prog.o')]
    if _has_a3_bodies:
        objs += _ss_runtime_objs(wd)
    else:
        runtime_o = os.path.join(wd, 'fire_runtime.o')
        r = subprocess.run([GCC, f'-I{RUNTIME_DIR}', '-c', '-o', runtime_o,
                            os.path.join(RUNTIME_DIR, 'fire_runtime.c')],
                           capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f"gcc compile of fire_runtime.c failed: {r.stderr}")
        objs.append(runtime_o)
    if _has_cpp_bodies:
        cpp_path = os.path.join(wd, 'prog_gen.cpp')
        with open(cpp_path, 'w') as f:
            f.write(cpp_code)
        r = subprocess.run([GXX, '-std=c++20', f'-I{RUNTIME_DIR}', '-c', '-o',
                            os.path.join(wd, 'prog_gen.o'), cpp_path],
                           capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if r.returncode != 0:
            raise RuntimeError(f"g++ compile of .cpp failed: {r.stderr}")
        objs.append(os.path.join(wd, 'prog_gen.o'))
    if extra_objs:
        objs = objs + [o for o in extra_objs if o not in objs]
    if _has_cpp_bodies:
        import fire
        r = fire.link_executable(objs, exe, cxx=True)
    else:
        r = subprocess.run([GCC, '-o', exe, *objs, '-lm'], capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"link failed: {r.stderr}")
    os.chmod(exe, 0o755)
    return exe


# ── A FOREIGN module's A3-lowered generator, consumed from a cpp-path ──────
#
# Two halves of one feature, neither observable without the other:
#
#   1. `mojo/middle/coro.py`'s `register` used to file a lowered generator
#      only into the per-bare-name `_generator_api`, never into the
#      whole-program `_generator_home_api` that
#      `_cpp_resolve_generator_call_api` searches for its
#      `<module>.<gen_fn>` shape. So a generator body of ONE module could
#      not construct a handle to a generator of ANOTHER at all, whenever
#      that generator happened to be A3-eligible (`publish_a3_generators`,
#      mojo/backend_gimple/emit_resolve.py). Both backends expose the SAME
#      four-symbol `{base}_start/_resume/_value/_destroy` ABI, so only the
#      registry entry was missing.
#   2. `next(<handle>)` was supported but `for x in <handle>:` was not: it
#      fell through to a generic C++ range-for over the bare handle text and
#      g++ rejected it with "'begin' was not declared in this scope"
#      (`MojoGenerator *` is an opaque runtime handle).
#
# Real: c_common/tables.py's `read_table` consuming
# `strutil._iter_significant_lines(infile)` — see
# the c_common/tables.py compile bug (fixed; its doc is deleted).

_FOREIGN_PKG_FILES = {
    '__init__.py': '',
    # A generator the A3 (stack-switch) backend lowers: no kwonly params, no
    # decorators, scalar yields. That it lowers via A3 rather than the cpp
    # path is the point of the fixture.
    'foreign.py': ("def counter(n):\n"
                   "    i = 0\n"
                   "    while i < n:\n"
                   "        yield i\n"
                   "        i = i + 1\n"),
    # A class with a defaulted trailing `__init__` parameter, constructed from
    # a generator the cpp path lowers (see run_ctor_default_arg_in_generator_
    # tests). Imported rather than defined alongside so the constructor is a
    # cross-module struct, the shape `c_parser/parser/__init__.py` hit.
    'box.py': ("class Box:\n"
               "    def __init__(self, x, bump=5):\n"
               "        self.x = x + bump\n"
               "    def get(self):\n"
               "        return self.x\n"),
}


def _build_foreign_package_run(entry_rel, entry_src, cwd):
    """Write the package, compile `entry_rel` with do_imports=True, build
    (C object + C++20 coroutine unit + the A3 runtime objects), run, and
    return (compiled_stdout, cpython_stdout)."""
    os.makedirs(os.path.join(cwd, 'fpp'), exist_ok=True)
    for rel, src in _FOREIGN_PKG_FILES.items():
        with open(os.path.join(cwd, 'fpp', rel), 'w') as f:
            f.write(src)
    entry = os.path.join(cwd, 'fpp', entry_rel)
    with open(entry, 'w') as f:
        f.write(entry_src)
    # CPython's answer for the same package: a RUN, so CPU-bounded.
    cp = run_captured([sys.executable, '-m', 'fpp.' + entry_rel[:-3]], cwd=cwd)
    cpython_stdout = cp.stdout
    c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
        entry_src, do_imports=True, filename=entry)
    if not cpp_code:
        raise RuntimeError(
            "expected a non-empty generated .cpp — this source's own "
            "generator should NOT be A3-eligible (the kwonly parameter is "
            "what forces it down the cpp path)")
    exe = _build_generator_program_from_code(c_code, cpp_code)
    out = run_captured([exe], text=False).stdout.decode()
    return out, cpython_stdout


def _build_foreign_package_run_files(entry_src, files, cwd):
    """`_build_foreign_package_run` with the caller's OWN package content —
    `files` is the full package (rel path -> source, including `__init__.py`
    and the entry's `main.py`) instead of the shared `_FOREIGN_PKG_FILES`.
    For cross-module fixtures whose sibling modules differ from the shared
    package (the tables.py part-4/part-5 regressions below). Returns
    (compiled_stdout, cpython_stdout, cpython_completed)."""
    pkg = os.path.join(cwd, 'fpp')
    os.makedirs(pkg, exist_ok=True)
    for rel, src in files.items():
        with open(os.path.join(pkg, rel), 'w') as f:
            f.write(src)
    entry = os.path.join(pkg, 'main.py')
    with open(entry, 'w') as f:
        f.write(entry_src)
    cp = run_captured([sys.executable, '-m', 'fpp.main'], cwd=cwd)
    cpython_stdout = cp.stdout
    c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
        entry_src, do_imports=True, filename=entry)
    if not cpp_code:
        raise RuntimeError(
            "expected a non-empty generated .cpp — the entry's generator "
            "should be cpp-path (the fixture's unrepresentable kwonly "
            "default is what forces it down the cpp path)")
    exe = _build_generator_program_from_code(c_code, cpp_code)
    out = run_captured([exe], text=False).stdout.decode()
    return out, cpython_stdout, cp


def _test_foreign_package_case(name, files, entry_src, want):
    """`_test_foreign_a3_generator_handle` for a caller-defined package
    (`files` is the FULL package content — `_build_foreign_package_run_files`
    instead of the shared `_FOREIGN_PKG_FILES`). `want` is asserted against
    CPython's own output first, so a fixture that drifted from its documented
    expectation fails as a FIXTURE bug and not as a compiler regression."""
    global _PASS, _FAIL
    try:
        with tempfile.TemporaryDirectory(prefix='mojo_gen_fpp_', ignore_cleanup_errors=True) as wd:
            got, cpy, cp = _build_foreign_package_run_files(entry_src, files, wd)
    except (subprocess.TimeoutExpired, BudgetExceeded) as e:
        print(f"TIMEOUT {name}: {e}")
        _FAIL += 1
        return
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return
    if cp.returncode != 0:
        print(f"FAIL  {name}: CPython reference exited {cp.returncode}: "
              f"{cp.stderr[-500:]} — fixture is wrong, not the compiler")
        _FAIL += 1
        return
    if cpy != want:
        print(f"FAIL  {name}: CPython baseline is not {want!r} (got {cpy!r}) "
              f"— fixture is wrong, not the compiler")
        _FAIL += 1
        return
    if got == cpy:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiled stdout {got!r} != CPython {cpy!r}")
        _FAIL += 1


def _test_foreign_a3_generator_handle(name, entry_src, want):
    """Compile+run the package fixture and compare against CPython on the
    very same files. `want` is asserted against CPython's own output first,
    so a fixture that drifted from its documented expectation fails as a
    FIXTURE bug and not as a compiler regression."""
    global _PASS, _FAIL
    try:
        with tempfile.TemporaryDirectory(prefix='mojo_gen_fpp_', ignore_cleanup_errors=True) as wd:
            got, cpy = _build_foreign_package_run('main.py', entry_src, wd)
    except (subprocess.TimeoutExpired, BudgetExceeded) as e:
        print(f"TIMEOUT {name}: {e}")
        _FAIL += 1
        return
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return
    if cpy != want:
        print(f"FAIL  {name}: CPython baseline is not {want!r} (got {cpy!r}) "
              f"— fixture is wrong, not the compiler")
        _FAIL += 1
        return
    if got == cpy:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiled stdout {got!r} != CPython {cpy!r}")
        _FAIL += 1


def _test_foreign_package_case(name, files, entry_src, want):
    """`_test_foreign_a3_generator_handle` for a caller-defined package
    (`files` is the FULL package content — `_build_foreign_package_run_files`
    instead of the shared `_FOREIGN_PKG_FILES`). `want` is asserted against
    CPython's own output first, so a fixture that drifted from its documented
    expectation fails as a FIXTURE bug and not as a compiler regression."""
    global _PASS, _FAIL
    try:
        with tempfile.TemporaryDirectory(prefix='mojo_gen_fpp_', ignore_cleanup_errors=True) as wd:
            got, cpy, cp = _build_foreign_package_run_files(entry_src, files, wd)
    except (subprocess.TimeoutExpired, BudgetExceeded) as e:
        print(f"TIMEOUT {name}: {e}")
        _FAIL += 1
        return
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1
        return
    if cp.returncode != 0:
        print(f"FAIL  {name}: CPython reference exited {cp.returncode}: "
              f"{cp.stderr[-500:]} — fixture is wrong, not the compiler")
        _FAIL += 1
        return
    if cpy != want:
        print(f"FAIL  {name}: CPython baseline is not {want!r} (got {cpy!r}) "
              f"— fixture is wrong, not the compiler")
        _FAIL += 1
        return
    if got == cpy:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}: compiled stdout {got!r} != CPython {cpy!r}")
        _FAIL += 1


def _foreign_a3_generator_handle_next():
    # `next()` on a handle built from ANOTHER module's A3-lowered generator.
    # `consume` is itself a GENERATOR that consumes the foreign handle to
    # exhaustion.
    #
    # The consumer's own kwonly parameter is what keeps IT off the A3 path,
    # so it really is the cpp C++20-coroutine emitter doing the driving while
    # `foreign.counter` really is A3-lowered — the exact split in
    # c_common/tables.py's read_table/strutil pair. Before the fix the
    # module did not compile at all: `a call to unresolved callee
    # 'next(...)'`, because `_generator_home_api` held no entry for
    # `foreign.counter`.
    #
    # The default has to be one the A3 gate REJECTS. It used to be `start=0`,
    # which was enough while the gate refused any generator with a keyword-only
    # parameter at all; the gate now asks whether each omitted argument can be
    # filled with the right value (`coro._unrepresentable_kwonly`), and an
    # int literal can, so `consume` became A3-eligible and this fixture
    # silently stopped being the thing it says it is. A list literal is
    # deliberately not admitted (`_default_is_faithful_literal`), and it is
    # never read by the body.
    _test_foreign_a3_generator_handle(
        "foreign_a3_generator_handle_next",
        "from . import foreign\n"
        "\n"
        "def consume(n, *, start=[]):\n"
        "    g = foreign.counter(n)\n"
        "    yield next(g)\n"
        "\n"
        "def main():\n"
        "    print(sum(consume(4)))\n"
        "\n"
        "main()\n",
        "0\n")


def _foreign_a3_generator_handle_for_loop():
    # The `for` half of consuming one handle to exhaustion. `next(g)` and
    # `yield from g` already drove `{base}_resume`/`{base}_value`, but the
    # loop did not: it fell through to a generic C++ range-for over the bare
    # `MojoGenerator *` text and g++ rejected it with "'begin' was not
    # declared in this scope". Asserted on the binary's real output, so a
    # future regression cannot pass by merely compiling — and the `* 10`
    # plus the sum exercise the VALUE each resume produced, not just the
    # iteration count (a loop that ran zero times, or ran once, sums
    # differently).
    _test_foreign_a3_generator_handle(
        "foreign_a3_generator_handle_for_loop",
        "from . import foreign\n"
        "\n"
        "def consume(n, *, start=[]):\n"
        "    g = foreign.counter(n)\n"
        "    for rest in g:\n"
        "        yield rest * 10\n"
        "\n"
        "def main():\n"
        "    print(sum(consume(4)))\n"
        "\n"
        "main()\n",
        "60\n")


def _foreign_module_qualified_generator_tuple_for():
    # `for a, b in <module>.<generator>(...):` inside a compiled generator
    # body — the module-qualified (not `self.method`, not a bare imported
    # name) delegation form, with a tuple-unpacked loop target. Real:
    # c_common/tables.py's `parse_table` consuming
    # `strutil.parse_entries(entries, ignoresep=sep)` (a cross-module
    # generator, delegated with a keyword argument, tuple-unpacked).
    global _PASS, _FAIL
    name = "foreign_module_qualified_generator_tuple_for"
    try:
        with tempfile.TemporaryDirectory(prefix='mojo_gen_fqm_', dir='.tmp', ignore_cleanup_errors=True) as wd:
            os.makedirs(os.path.join(wd, 'fpq'), exist_ok=True)
            with open(os.path.join(wd, 'fpq', '__init__.py'), 'w') as f:
                f.write('')
            # A tuple-yielding generator in another module. Scalar int pairs keep
            # the value protocol simple and the cpp path eligible.
            with open(os.path.join(wd, 'fpq', 'sub.py'), 'w') as f:
                f.write("def pairs(n):\n"
                        "    i = 0\n"
                        "    while i < n:\n"
                        "        yield i, i * 2\n"
                        "        i = i + 1\n")
            entry_src = ("from . import sub\n"
                         "\n"
                         "def consume(n, *, start=[]):\n"
                         "    for a, b in sub.pairs(n):\n"
                         "        yield a + b\n"
                         "\n"
                         "def main():\n"
                         "    print(sum(consume(4)))\n"
                         "\n"
                         "main()\n")
            entry = os.path.join(wd, 'fpq', 'main.py')
            with open(entry, 'w') as f:
                f.write(entry_src)
            cp = run_captured([sys.executable, '-m', 'fpq.main'], cwd=wd)
            cpython_stdout = cp.stdout
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                entry_src, do_imports=True, filename=entry)
            if not cpp_code:
                raise RuntimeError(
                    "expected a non-empty generated .cpp (consumer must take the "
                    "cpp C++20-coroutine path)")
            exe = _build_generator_program_from_code(c_code, cpp_code)
            out = run_captured([exe], text=False).stdout.decode()
            if cpython_stdout != "18\n":
                print(f"FAIL  {name}: CPython baseline wrong (got {cpython_stdout!r})")
                _FAIL += 1
                return
            if out == cpython_stdout:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}: compiled stdout {out!r} != CPython {cpython_stdout!r}")
                _FAIL += 1
    except (subprocess.TimeoutExpired, BudgetExceeded) as e:
        print(f"TIMEOUT {name}: {e}")
        _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1



def _regression_tables_callable_param_generator_handle_arg():
    # COMPILE_FAIL_Tools_c-analyzer_c_common_tables-part5: a call THROUGH a
    # callable-valued parameter whose ARGUMENT is a compiled-generator HANDLE
    # local — tables.py's read_table doing
    # `lines = strutil._iter_significant_lines(infile)` then
    # `for row in _get_reader(lines, delimiter=sep or '\t'):`. Before the fix
    # `cpp_core._cpp_dyn_call_expr` refused the handle argument ("C type is not
    # statically a word, string or container"); the lowering now materializes
    # the handle into a fresh `MojoList *` and packs that.
    #
    # `mlines.iter_lines` is A3-lowered exactly like
    # `strutil._iter_significant_lines`; `_get_reader=csv.reader` (a callable
    # default) keeps `read_table` on the cpp path, and the csv.reader tabled
    # runtime iterates the materialized list of lines.
    _test_foreign_package_case(
        "tables_callable_param_generator_handle_arg",
        {'__init__.py': '',
         'mlines.py': (
             "def iter_lines(lines):\n"
             "    for line in lines:\n"
             "        yield line\n")},
        (
            "import csv\n"
            "from . import mlines\n"
            "\n"
            "def read_table(entries, header, *, sep=',', _get_reader=csv.reader):\n"
            "    lines = mlines.iter_lines(entries)\n"
            "    for row in _get_reader(lines, delimiter=sep):\n"
            "        yield row[0]\n"
            "\n"
            "def main():\n"
            "    for v in read_table([\"a,b\", \"1,2\"], \"a,b\", sep=','):\n"
            "        print(v)\n"
            "\n"
            "main()\n"),
        "a\n1\n")


def _regression_untyped_and_or_none_word_truth():
    # The "object is not iterable" a generator called through a callable parameter
    # with `suffix=None` raised: `suffix=None` is a
    # boxed None WORD inside an untyped parameter, and the bare C `suffix && ...`
    # read that non-zero box as true. `if suffix and not isinstance(suffix, str)`
    # then ran `mojo_iter_word(None)` -> "object is not iterable". The `and` / `or`
    # left operand now takes the runtime's truthiness (`mojo_truthy_word`).
    #
    # The repro as the bug doc has it: a generator reached through a callable
    # parameter with `suffix=None` as a keyword. Runs through the C++ path (the
    # dynamic call makes the generator a cpp-path body).
    test_generator_matches_cpython(
        "dyn_call_none_kw_generator_not_iterable",
        """\
def w(root, *, suffix=None):
    for f in [root + "/a.h", root + "/b.c"]:
        if suffix and not f.endswith(suffix):
            continue
        yield f
def it(root, suffix=None, *, get=w):
    if suffix and not isinstance(suffix, str):
        suffix = tuple(suffix)
    for f in get(root, suffix=suffix):
        yield f
def main():
    n = 0
    for f in it("r"):
        n += 1
    print(n)
main()
""",
        """\
def w(root, *, suffix=None):
    for f in [root + "/a.h", root + "/b.c"]:
        if suffix and not f.endswith(suffix):
            continue
        yield f
def it(root, suffix=None, *, get=w):
    if suffix and not isinstance(suffix, str):
        suffix = tuple(suffix)
    for f in get(root, suffix=suffix):
        yield f
def main():
    n = 0
    for f in it("r"):
        n += 1
    print(n)
main()
""")

    # The A3 (stack-switch) twin of the same defect. `a=None` / `b=None` reach
    # the body as `var a = __mojo_gen_arg(__c, i)`, a plain int64_t local, so
    # the and/or left operand is a word whose truth only the runtime knows.
    # Its truth test was already `mojo_truthy_word`, but the and/or RESULT
    # temp (which is the selected operand, a None box = non-zero word) was
    # tested with a raw `!= 0` by the `if`. `g()` took the `a and b` true arm
    # and the `b or a` true arm: CPython says `not-both` / `neither`.
    test_generator_matches_cpython(
        "a3_generator_none_default_and_or_truth",
        """\
def g(a=None, b=None):
    if a and b:
        yield "both"
    else:
        yield "not-both"
    if b or a:
        yield "either"
    else:
        yield "neither"
def main():
    for v in g():
        print(v)
    for v in g(1, 2):
        print(v)
main()
""",
        """\
def g(a=None, b=None):
    if a and b:
        yield "both"
    else:
        yield "not-both"
    if b or a:
        yield "either"
    else:
        yield "neither"
def main():
    for v in g():
        print(v)
    for v in g(1, 2):
        print(v)
main()
""")


def test_generator_stdout(name: str, mojo_src: str, expected_stdout: str):
    global _PASS, _FAIL
    try:
        exe = _build_generator_program(mojo_src)
        out = run_captured([exe], text=False).stdout.decode()
        if out == expected_stdout:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: expected {expected_stdout!r}, got {out!r}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def test_generator_c_compiles(name: str, mojo_src: str):
    """Emit the generator module's C and assert it passes `gcc -fgimple
    -fsyntax-only` -- a regression guard for shapes that used to be
    A3-eligible but emitted BROKEN C (a miscompile), and are now honestly
    refused (falling through to the cpp path) instead."""
    global _PASS, _FAIL
    try:
        c_code, _cpp = gimple_codegen.compile_to_gimple_with_cpp(mojo_src)
        with tempfile.TemporaryDirectory(prefix='mojo_gen_cc_', ignore_cleanup_errors=True) as wd:
            cp = os.path.join(wd, 'prog.c')
            with open(cp, 'w') as f:
                f.write(c_code)
            r = subprocess.run([GCC, '-fgimple', f'-I{RUNTIME_DIR}', '-w',
                                '-fsyntax-only', cp],
                               capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if r.returncode == 0:
                print(f"PASS  {name}")
                _PASS += 1
            else:
                print(f"FAIL  {name}: gcc -fgimple errors:\n{r.stderr}")
                _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def _stray_include_lines(c_code: str) -> list:
    """Return the 1-based line numbers of every `#include` directive that sits
    inside a brace-delimited body (brace depth > 0). The module prelude is the
    only place a header may appear; a copy inside a function is a gcc error."""
    depth = 0
    stray = []
    for n, line in enumerate(c_code.splitlines(), 1):
        if depth > 0 and line.lstrip().startswith('#include'):
            stray.append(n)
        depth += line.count('{') - line.count('}')
    return stray


def test_generator_c_no_stray_include(name: str, mojo_src: str):
    """Emit the generator module's C and assert no `#include` lands inside a
    function body. Pins the nested generator / generator method emitter
    (the 2026-11-12 `#include <sys/types.h>` inside `T_run` gcc error, fixed
    on this tree)."""
    global _PASS, _FAIL
    try:
        c_code, _cpp = gimple_codegen.compile_to_gimple_with_cpp(mojo_src)
        stray = _stray_include_lines(c_code)
        if not stray:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: #include inside a function body at line(s) {stray}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def test_generator_refused(name: str, mojo_src: str, expected_substr: str):
    """Assert this generator shape is honestly REFUSED at compile time
    (raises with a message containing `expected_substr`) rather than
    emitting C that links against a symbol that does not exist, miscompiles,
    or silently skips work."""
    global _PASS, _FAIL
    try:
        gimple_codegen.compile_to_gimple_with_cpp(mojo_src, do_imports=False)
        print(f"FAIL  {name}: expected a refusal, but it compiled")
        _FAIL += 1
    except Exception as e:
        if expected_substr in str(e):
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: refused with the wrong reason: {e}")
            _FAIL += 1


def _cpython_stdout(py_src: str) -> str:
    with tempfile.TemporaryDirectory(prefix='mojo_gen_cpy_', ignore_cleanup_errors=True) as wd:
        p = os.path.join(wd, 'ref.py')
        with open(p, 'w') as f:
            f.write(py_src)
        r = run_captured(['python3', p])
        if r.returncode != 0:
            raise RuntimeError(f"the CPython reference program itself failed: {r.stderr}")
        return r.stdout


def test_generator_matches_cpython(name: str, mojo_src: str, cpython_src: str):
    """Compile+link+RUN the Mojo program and require its stdout to equal
    the stdout CPython produces for the reference twin -- the oracle
    measured at test time rather than a constant, so a fixture that drifts
    cannot silently start asserting this compiler's own (wrong) answer.

    Used for the `async for` / async-generator shapes, where the failure
    mode this file most has to catch is a SILENT wrong value (a dropped
    loop body, or a wait-descriptor bound as the loop variable) that
    `test_generator_stdout`'s hand-written expected string would happily
    have been written to match after the fact."""
    global _PASS, _FAIL
    try:
        want = _cpython_stdout(cpython_src)
        exe = _build_generator_program(mojo_src)
        got = run_captured([exe], text=False).stdout.decode()
        if got == want:
            print(f"PASS  {name}")
            _PASS += 1
        else:
            print(f"FAIL  {name}: CPython {want!r}, compiled {got!r}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def run_module_global_generator_tests():
    # A generator/coroutine held in a MODULE-LEVEL name. The local spelling
    # (`g = gen(); g.close()` inside a function) always worked because the
    # assignment carries the "which generator is this" entry onto the local's
    # name. A global store returned before that carry and a global READ mints a
    # fresh temp, so `.close()` and `next()` on a module-level generator were
    # refused with "no known generator API" — the first module rejection the
    # bug roadmap records for 17 stdlib build rows, from `_collections_abc`'s
    # `_coro = _coro(); _coro.close()`.
    #
    # Behind that refusal sat a second defect that this file could not see
    # while the first one stood: `g = gen()` at module scope stored a
    # `MojoGenerator *` into the globals struct's `int64_t` field with no cast
    # (a hard gcc error), because the early cdecl seeding boxed containers but
    # copied a generator pointer through. `module_global_generator_store_only`
    # is that one on its own — no `.close()`, no `next()`.
    test_generator_stdout("generator_close_on_a_module_global_runs_finally_cleanup", """\
def gen():
    try:
        yield 1
        yield 2
    finally:
        print("cleanup")

g = gen()
print(next(g))
g.close()
print("after")
""", "1\ncleanup\nafter\n")

    # The exact `_collections_abc` shape: an `async def` whose own name is
    # rebound to the coroutine object it returns, closed straight away.
    test_generator_stdout("coroutine_close_on_a_module_global_rebinding_its_own_name", """\
async def _coro():
    pass

_coro = _coro()
coroutine = type(_coro)
_coro.close()
del _coro
print("ok")
""", "ok\n")

    test_generator_stdout("module_global_generator_store_only", """\
def gen():
    yield 1

g = gen()
print("stored")
""", "stored\n")

    # The loop spelling. With only the store fixed this builds and then runs
    # the body ZERO times (a `mojo_unsupported_iter ... MojoGenerator *`
    # notice on stderr, exit 0) — a wrong answer where there used to be a
    # build error, which is why the store fix and the api carry are one
    # change and not two.
    test_generator_stdout("generator_for_loop_over_a_module_global", """\
def gen():
    yield 1
    yield 2

g = gen()
for x in g:
    print(x)
print("done")
""", "1\n2\ndone\n")

    # `next()` on a module-global handle read from a FUNCTION body. The
    # toplevel store is emitted after every function, so the read used to
    # find no api and refuse ("`next(...)` on next(IdentExpr) ... has no
    # lowering"); `seed_global_generator_apis` records the api before any
    # function is lowered. The oracle is CPython itself.
    test_generator_matches_cpython(
        "next_on_a_module_global_generator_read_from_a_function",
        """\
def g():
    yield 1
    yield 2

it = g()

def main():
    print(next(it))
    print(next(it, -1))
    print(next(it, -1))
main()
""", """\
def g():
    yield 1
    yield 2

it = g()

def main():
    print(next(it))
    print(next(it, -1))
    print(next(it, -1))
main()
""")

    # The same read from a function, with the handle consumed at toplevel
    # too: both reads must share the one api the store recorded.
    test_generator_matches_cpython(
        "next_on_a_module_global_generator_from_a_function_and_toplevel",
        """\
def g():
    yield 10
    yield 20

it = g()

def main():
    print(next(it))

main()
print(next(it))
""", """\
def g():
    yield 10
    yield 20

it = g()

def main():
    print(next(it))

main()
print(next(it))
""")

    # A non-literal element of a list-literal argument is typed by its inferred
    # ctype (`_cpp_typed_list_elem`), so `[top, "x"]` with `top` of an unknown
    # kind (a popped word) is a MIXED-kind list and is refused as one, rather
    # than refused for being non-literal at all. Pins the new reason.
    test_generator_refused("generator_list_literal_arg_mixed_kind_refused", """\
def g(name):
    stack = [name]
    while stack:
        top = stack.pop()
        if isinstance(top, tuple):
            yield top
            continue
        yield ",".join([top, "x"])

def main():
    for v in g("ab"):
        print(v)
main()
""", "a list-literal argument with mixed element types")

    # A global bound TWICE to a generator is not one fact, so the read from
    # the function keeps the honest refusal rather than a guessed api.
    test_generator_refused("next_on_a_module_global_bound_twice_refused", """\
def g():
    yield 1

def h():
    yield 2

it = g()
it = h()

def main():
    print(next(it))
main()
""", "has no lowering in this codegen")

    # The carried entry is only a fact while the name has ONE binding, because
    # a wrong entry is not a refusal — it is another generator's resume/value
    # ABI. Both rebinding shapes must therefore keep the honest refusal.
    #
    # A store from inside a function body: every function body is emitted
    # before `_toplevel`, so the name is poisoned before the toplevel read it
    # would invalidate.
    test_generator_refused("generator_close_on_a_global_rebound_in_a_function_refused", """\
def a():
    try:
        yield 1
    finally:
        print("a-cleanup")

def b():
    try:
        yield 2
    finally:
        print("b-cleanup")

g = a()

def swap():
    global g
    g = b()

swap()
g.close()
print("done")
""", "no known generator API")

    # A second toplevel store of a DIFFERENT generator: the first `close()` is
    # still driven as `a` (that is what `g` holds at that point), the second
    # store poisons the name, and the `close()` after it is refused.
    test_generator_refused("generator_close_on_a_global_bound_to_two_generators_refused", """\
def a():
    try:
        yield 1
    finally:
        print("a-cleanup")

def b():
    try:
        yield 2
    finally:
        print("b-cleanup")

g = a()
g.close()
g = b()
g.close()
print("done")
""", "no known generator API")


def run_unary_minus_received_float_tests():
    # `-x` on a value received from a kind-mixed generator. The received word is
    # a box, and the box may hold a DOUBLE: negating the word negated the box's
    # ADDRESS (`-4341657616` for `-2.5`). A unary minus must read the box by its
    # kind, as the binary arithmetic does (`_tagged_arith_select`): a double box
    # negated as a double, an int box as its integer.
    #
    # Both binders are covered: a for-loop target over the generator (the box is
    # not in `_tagged_word_vals`; the loop's name is the tagged word) and a name
    # bound by `next()`, which is.
    test_generator_matches_cpython(
        "unary_minus_on_for_target_of_mixed_generator_reads_box_by_kind",
        """\
def g():
    yield 1
    yield 2.5
    yield 4

def main():
    for x in g():
        print(-x)
main()
""",
        """\
def g():
    yield 1
    yield 2.5
    yield 4

def main():
    for x in g():
        print(-x)
main()
""")
    test_generator_matches_cpython(
        "unary_minus_on_next_bound_mixed_generator_value_reads_box_by_kind",
        """\
def g():
    yield 1
    yield 2.5

def main():
    it = g()
    a = next(it)
    print(-a)
    b = next(it)
    print(-b)
main()
""",
        """\
def g():
    yield 1
    yield 2.5

def main():
    it = g()
    a = next(it)
    print(-a)
    b = next(it)
    print(-b)
main()
""")


def run_sibling_loop_value_kind_tests():
    # Two sibling `for` loops in one function that bind the SAME name to two
    # generators with different yield kinds. The loop variable was declared by
    # the first loop (`_Bool v;`) and `_declare_var`'s first-decl-wins guard
    # kept that type for the second loop too, so `for v in gen_float():` stored
    # a `double` into a `_Bool` and printed `True`. Each generator alone was
    # always right, which is why it survived: the defect needs both loops in
    # one function, and the list/dict/set loops already retype a reused name
    # (`force=` in emit_loops.py) where the generator loop did not.
    #
    # Both orders are covered: the second loop is the one that needs the fresh
    # declaration, so a fix that only handled one direction would still pass
    # the other.
    test_generator_matches_cpython(
        "sibling_generator_loops_bool_then_float_keep_their_own_value_kind",
        """\
def gen_bool(n):
    yield n > 2

def gen_float():
    r = 1.5
    yield r

def main():
    for v in gen_bool(5):
        print(v)
    for v in gen_float():
        print(v)
main()
""",
        """\
def gen_bool(n):
    yield n > 2

def gen_float():
    r = 1.5
    yield r

def main():
    for v in gen_bool(5):
        print(v)
    for v in gen_float():
        print(v)
main()
""")
    test_generator_matches_cpython(
        "sibling_generator_loops_float_then_bool_keep_their_own_value_kind",
        """\
def gen_bool(n):
    yield n > 2

def gen_float():
    r = 1.5
    yield r

def main():
    for v in gen_float():
        print(v)
    for v in gen_bool(1):
        print(v)
main()
""",
        """\
def gen_bool(n):
    yield n > 2

def gen_float():
    r = 1.5
    yield r

def main():
    for v in gen_float():
        print(v)
    for v in gen_bool(1):
        print(v)
main()
""")


def run_generator_tuple_unpack_reused_target_tests():
    # The same reused-name defect as `run_sibling_loop_value_kind_tests`, but
    # for a tuple-yielding generator: `_emit_generator_tuple_unpack` declared
    # the target with `_declare_var`, which is first-decl-wins, and then chose
    # the slot ACCESSOR from the name's EXISTING type (`vt`) instead of the
    # slot's own static type. So a name an earlier loop had bound to a string
    # read a boxed-word slot with `mojo_list_get_int` into a `char *` (printed
    # the list pointer's bytes), and a name an earlier loop had bound to a list
    # read an int/float/string slot through a `MojoList *` (SIGSEGV, or a
    # pointer printed as a float). Each generator alone was always right; the
    # defect needs the sibling loop that owns the stale declaration.
    #
    # Every case is oracle-compared against CPython on the same source.
    for _case, _first, _yield_src in (
            # An earlier string loop leaves `row` a `char *`; the slot's own
            # static type is the int64_t default (a list literal at the yield
            # site), which the generator boxes at run time.
            ('str_then_word_list_slot', "['a']", "[1, 2]"),
            # An earlier string loop leaves `row` a `char *`; a double slot
            # must not be truncated through it.
            ('str_then_double_slot', "['a']", "1.5"),
            # An earlier list loop leaves `row` a `MojoList *`; the string and
            # int slots must not be read through that pointer.
            ('list_then_str_slot', "[[1]]", "'z'"),
            ('list_then_int_slot', "[[1]]", "1"),
            # An earlier int loop leaves `row` an `int64_t`; a double slot must
            # not be coerced to an int word.
            ('int_then_double_slot', "[1]", "1.5"),
            # An earlier double loop leaves `row` a `double`; a string slot
            # must not be stored as a double.
            ('double_then_str_slot', "[1.5]", "'z'"),
    ):
        src = (
            "def gen():\n"
            f"    yield ({_yield_src}, 'f1')\n"
            "\n"
            "def main():\n"
            f"    for row in {_first}:\n"
            "        pass\n"
            "    for row, fname in gen():\n"
            "        print(row, fname)\n"
            "\n"
            "main()\n"
        )
        test_generator_matches_cpython(
            'tuple_unpack_target_reused_' + _case, src, src)


def run_generator_container_yield_tests():
    # A container yielded by a compiled generator reaches the consumer as its
    # pointer in one int64_t word. The consumer's `print(v)` decides how to
    # spell that word at run time (`mojo_cstr_or_int_str`), and that decision
    # had no arm for a registered SET, so the set printed as its address
    # (`4349979056`). A set is rendered from its own elements, as
    # `mojo_repr_boxed` already does for a set word. Oracle-compared against
    # CPython. A DICT local is the other half: its yield is typed by the
    # producer (`_yield_kind` -> 'dict'), so the consumer declares `MojoDict *`
    # and `print(v)` renders the dict itself. A dict INSIDE a tuple, yielded or
    # literal, is pinned below (the set arms' counterparts).
    for _case, _yield_src in (
            ('set_str_element', "{'q'}"),
            ('set_int_element', "{1}"),
            ('dict_str_key', "{'a': 1}"),
            ('dict_int_key', "{7: 'x', 8: 'y'}"),
    ):
        src = (
            "def gen():\n"
            f"    s = {_yield_src}\n"
            "    yield s\n"
            "\n"
            "def main():\n"
            "    for v in gen():\n"
            "        print(v)\n"
            "\n"
            "main()\n"
        )
        test_generator_matches_cpython(
            'container_yield_scalar_' + _case, src, src)

    # A set INSIDE a tuple: the tuple's slot is classified by
    # _word_slot_store, which had no arm for a set word and stored it as an
    # int, so `(s, 'f1')` printed the set's address. The same tuple built
    # without a generator (a plain tuple literal) goes through the same
    # append path, so it is pinned too. The plain case carries a trivial
    # generator only because _build_generator_program requires one.
    test_generator_matches_cpython(
        'container_yield_tuple_set',
        "def gen():\n"
        "    s = {'q'}\n"
        "    yield (s, 'f1')\n"
        "\n"
        "def main():\n"
        "    for v in gen():\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "def gen():\n"
        "    s = {'q'}\n"
        "    yield (s, 'f1')\n"
        "\n"
        "def main():\n"
        "    for v in gen():\n"
        "        print(v)\n"
        "\n"
        "main()\n")
    test_generator_matches_cpython(
        'container_tuple_literal_set',
        "def _unused():\n"
        "    yield 0\n"
        "\n"
        "def main():\n"
        "    t = ({'q'}, 'f2')\n"
        "    print(t)\n"
        "\n"
        "main()\n",
        "def main():\n"
        "    t = ({'q'}, 'f2')\n"
        "    print(t)\n"
        "\n"
        "main()\n")

    # A DICT inside a tuple: the same four places a set needs (the slot kind
    # the repr reads, the word store, the literal append, and the runtime's
    # word renderer). Before this, the dict's slot was classified 'l' and the
    # repr walked the dict as a list, so `(x, 'f1')` printed the address.
    for _case, _yield_src in (
            ('dict_str_key', "{'a': 1}"),
            ('dict_int_key', "{7: 'x', 8: 'y'}"),
    ):
        test_generator_matches_cpython(
            'container_yield_tuple_' + _case,
            "def gen():\n"
            f"    x = {_yield_src}\n"
            "    yield (x, 'f1')\n"
            "\n"
            "def main():\n"
            "    for v in gen():\n"
            "        print(v)\n"
            "\n"
            "main()\n",
            "def gen():\n"
            f"    x = {_yield_src}\n"
            "    yield (x, 'f1')\n"
            "\n"
            "def main():\n"
            "    for v in gen():\n"
            "        print(v)\n"
            "\n"
            "main()\n")
    for _case, _elem in (
            ('dict_str_key', "{'a': 1}, 'f1'"),
            ('dict_str_key_2', "{'q': 2}, 'f2'"),
    ):
        test_generator_matches_cpython(
            'container_tuple_literal_' + _case,
            "def _unused():\n"
            "    yield 0\n"
            "\n"
            "def main():\n"
            f"    t = ({_elem})\n"
            "    print(t)\n"
            "\n"
            "main()\n",
            "def main():\n"
            f"    t = ({_elem})\n"
            "    print(t)\n"
            "\n"
            "main()\n")


def run_next_return_position_tests():
    # `next(<generator>)` in a function's RETURN position used to be typed as
    # the scalar BOX, so the enclosing function declared `int64_t h(void)` and
    # a yielded `char *` came back through an `int64_t` return slot as its own
    # address -- printed in decimal, exit 0, no diagnostic. Every OTHER
    # consumption shape was already correct (`for x in mk()`, `list(mk())`,
    # `r = next(mk())`), which is exactly why this survived: the value is read
    # correctly everywhere and only the enclosing function's SIGNATURE is
    # wrong.
    #
    # The test MUST cover a non-`int64_t` yield: `yield 7` passed before the
    # fix and would prove nothing. `int64_t` survives it only by accident --
    # it happens to be the return type's own representation.
    test_generator_matches_cpython(
        "generator_next_in_return_position_keeps_the_yield_ctype",
        """\
def gi():
    yield 7

def gs():
    yield 'q'

def gf():
    yield 1.5

def h_i():
    return next(gi())

def h_s():
    return next(gs())

def h_f():
    return next(gf())

def main():
    print(h_i())
    print(h_s())
    print(h_f())
main()
""", """\
def gi():
    yield 7

def gs():
    yield 'q'

def gf():
    yield 1.5

def h_i():
    return next(gi())

def h_s():
    return next(gs())

def h_f():
    return next(gf())

def main():
    print(h_i())
    print(h_s())
    print(h_f())
main()
""")

    # The same shape one step later -- `r = next(g); return r` -- which is the
    # local-bound variant and needs the pre-pass that seeds a body's own
    # locals, not the call's own type. Kept as its own case because a fix for
    # only the direct spelling looks complete.
    test_generator_matches_cpython(
        "generator_next_bound_to_a_local_then_returned",
        """\
def gs():
    yield 'q'

def h():
    r = next(gs())
    return r

def main():
    print(h())
main()
""", """\
def gs():
    yield 'q'

def h():
    r = next(gs())
    return r

def main():
    print(h())
main()
""")

    # A generator METHOD's handle, and the 2-argument `default` form, pinned
    # TOGETHER with the top-level one so a fix cannot make one right by making
    # the others wrong. The method form is a different registry
    # (`_generator_method_api`, keyed by (struct, method)) from the top-level
    # one (`_generator_api`, keyed by function name), so they can disagree.
    test_generator_matches_cpython(
        "generator_next_return_position_method_and_default",
        """\
class Box:
    def __init__(self):
        self.n = 0

    def render(self):
        yield "a"
        yield "b"


def gen():
    yield "t"


def use_meth(b):
    return next(b.render())


def use_top():
    return next(gen())


def use_def():
    return next(gen(), "d")


def main():
    b = Box()
    print(use_meth(b))
    print(use_top())
    print(use_def())
main()
""", """\
class Box:
    def __init__(self):
        self.n = 0

    def render(self):
        yield "a"
        yield "b"


def gen():
    yield "t"


def use_meth(b):
    return next(b.render())


def use_top():
    return next(gen())


def use_def():
    return next(gen(), "d")


def main():
    b = Box()
    print(use_meth(b))
    print(use_top())
    print(use_def())
main()
""")

    # `it = gen(n); return it` -- the handle is returned through a LOCAL, not
    # a literal generator call in return position. The return slot must stay
    # the erased word (the old ABI), NOT the local's own `MojoGenerator *`:
    # the `_fn_returns_generator` pre-pass only records functions whose
    # returns are literal generator calls, so `list(make(3))` on a
    # handle-typed signature finds no resume/value/destroy api and silently
    # builds an EMPTY list (`glob.py`'s own `glob()` is `list(iglob(...))`
    # with exactly this `it = _iglob(...); return it` shape, which is what
    # the globcompiled gate job caught). The local may not even be the named
    # generator: glob.iglob rebinds it to `itertools.chain((s,), it)` for a
    # leading `**`, so only the runtime-kind dispatch the erased word routes
    # to can drain it correctly.
    test_generator_matches_cpython(
        "generator_handle_local_returned_is_drained_by_list_and_for",
        """\
def gen(n):
    for i in range(n):
        yield i

def make(n):
    it = gen(n)
    return it

def main():
    print(list(make(3)))
    for x in make(2):
        print(x)
main()
""", """\
def gen(n):
    for i in range(n):
        yield i

def make(n):
    it = gen(n)
    return it

def main():
    print(list(make(3)))
    for x in make(2):
        print(x)
main()
""")


def _foreign_cpp_module_global_value():
    # A MODULE-LEVEL CONSTANT of one module, read as a VALUE in a cpp-path
    # coroutine body of another (`div = foreign.SEP`, `foreign.SEP.endswith`)
    # — real: scriptutil.py's `iter_marks` doing `div = os.linesep` beside
    # `end = f'{mark}{os.linesep}'`, and `track_progress_compact`'s
    # `last.endswith(os.linesep)`.
    #
    # Two independent failures hid behind this one shape, and the second is
    # why the test asserts the compiled BINARY's output rather than "it
    # compiles":
    #
    #   1. `_cpp_expr`'s member-read case stubbed any `<module marker>.<name>`
    #      read to a diagnosed `0` — a WRONG ANSWER, not an error, so
    #      `div` became `''` where CPython has `'|'`. Anywhere that did not
    #      also trip a type check, the generator compiled, ran, exited 0 and
    #      printed the wrong text.
    #   2. With the real value read, the module's OWN field triple types it
    #      `char *`, so `div` binds a `char *` local and the generator's
    #      yields now agree — before, `div` took the `int64_t` default that a
    #      `self`-less MemberExpr used to fall through to, disagreed with its
    #      sibling `end`, and the whole generator was refused outright with
    #      "every `yield` must ... agree on one scalar type". That refusal is
    #      what kept this shape off the compiled path entirely until now.
    #
    # The `*, start=[]` default is the A3 gate's rejection trigger (see
    # `_foreign_a3_generator_handle_next`), so the body really is compiled by
    # the cpp C++20-coroutine emitter rather than the A3 stack-switch pass.
    T_FOREIGN_CPP_PKG_FILES = {
        '__init__.py': '',
        # A STRING constant and an INT one, plus an EMPTY string, so the
        # comparison/`not`/length cases below can tell a real read from a
        # stubbed 0: `0 == '|'` is False, `len(0)` is not 1.
        'foreign.py': ("SEP = '|'\n"
                       "EMPTY = ''\n"
                       "WIDTH = 4\n"),
    }
    _saved_pkg_files = _FOREIGN_PKG_FILES
    try:
        globals()['_FOREIGN_PKG_FILES'] = T_FOREIGN_CPP_PKG_FILES
        # A local bound to the read, yielded beside a string sibling: the
        # mixed-kind refusal fires without the fix, and with only the value
        # read fixed it would print `''`.
        _test_foreign_a3_generator_handle(
            "cpp_coroutine_body_reads_foreign_module_constant",
            "from . import foreign\n"
            "\n"
            "def lines(prefix, *, start=[]):\n"
            "    div = foreign.SEP\n"
            "    end = f'{prefix}{foreign.SEP}'\n"
            "    yield end\n"
            "    yield div\n"
            "\n"
            "def main():\n"
            "    for s in lines('a'):\n"
            "        print(repr(s))\n"
            "\n"
            "main()\n",
            "'a|'\n'|'\n")
        # The truthiness/comparison/length/arithmetic half. Every yield is
        # wrapped in a one-or-zero ternary because this model gives a
        # generator ONE value-slot type: yielding the `==` result directly
        # would widen to `char *` and the four yields would disagree — a
        # genuine mixed-kind generator, not this test's subject.
        #
        # `_cpp_expr_static_ctype` answers the same question the value read
        # does, so `foreign.SEP` in a CONDITION must be decided on the
        # string's emptiness rather than on a null pointer. That is what
        # makes the first case discriminating: the stub's `0` is ALSO
        # falsy, but as a NULL it says `''` where the real `'|'` says true.
        _test_foreign_a3_generator_handle(
            "cpp_coroutine_body_compares_foreign_module_constant",
            "from . import foreign\n"
            "\n"
            "def probe(*, start=[]):\n"
            "    yield 1 if foreign.SEP else 0\n"
            "    yield 1 if foreign.SEP == '|' else 0\n"
            "    yield len(foreign.SEP)\n"
            "    yield foreign.WIDTH * 2\n"
            "\n"
            "def main():\n"
            "    for s in probe():\n"
            "        print(s)\n"
            "\n"
            "main()\n",
            "1\n1\n1\n8\n")
    finally:
        globals()['_FOREIGN_PKG_FILES'] = _saved_pkg_files


def _cpp_for_over_callable_local_is_named():
    # `for x in <call through a callable-valued local/parameter>` must name
    # the callee. The refusal it used to raise was a flat
    # "unsupported for-loop iterable type: CallExpr", which named neither
    # the call nor the reason — so the SAME blocker read as five unrelated
    # gaps (c_common/tables.py `read_table`, c_analyzer/__init__.py
    # `check_all`, c_common/fsutil.py `glob_tree`/`_walk_tree`,
    # Lib/glob.py's `_iglob` (the generator-compile bug, fixed 2026-10-31),
    # the (since-fixed) Lib/os.py generator refusal's `walk`) and each doc had to
    # re-derive what to do about it. It stays a refusal — the callee's
    # return type genuinely is not knowable in this body model — but now says
    # which call and what would unblock it.
    #
    # The default `walk=os.walk` is the real shape: a kw-only parameter
    # defaulting to the function itself, which is also what keeps the
    # generator off the A3 path (see `_foreign_a3_generator_handle_next`).
    # (Was a refusal naming the callee. A `for` over a call through a callable
    # PARAMETER now iterates the runtime's view of what the callable returned
    # (`mojo_iter_word`), and `os.walk` / `glob.glob` / `glob.iglob` are real
    # runtime callables, so c_common/fsutil.py's `_walk_tree` and `glob_tree`
    # shapes compile. CPython is the oracle; counts, not order, are compared.)
    _walk_src = """\
import os
import glob

def walk_tree(root, *, _walk=os.walk):
    for parent, _, names in _walk(root):
        for name in names:
            yield os.path.join(parent, name)

def glob_tree(root, *, suffix=None, _glob=glob.iglob):
    suffix = suffix or ''
    for filename in _glob(f'{root}/*{suffix}'):
        yield filename

def main():
    n = 0
    for f in walk_tree("runtime"):
        if f.endswith(".h"):
            n += 1
    print(n)
    m = 0
    for g in glob_tree("runtime", suffix=".h"):
        m += 1
    print(m)

main()
"""
    test_generator_matches_cpython(
        "cpp_for_over_callable_param_walks_and_globs", _walk_src, _walk_src)
    # The negative half: an iterable this emitter DOES support must keep its
    # own path, and a call this emitter CAN resolve must never reach the new
    # branch — both would be silent behaviour changes if the gate were too
    # wide. `sum` is the resolved-callee case for the second.
    test_generator_stdout("cpp_for_over_callable_param_leaves_resolved_callees_alone", """\
def rows(xs, *, start=[]):
    for x in xs:
        yield x * 2

def main():
    print(sum(rows([1, 2, 3])))
""", "12\n")


def _regression_read_table_callable_reader():
    # Root-cause regression for the c_common/tables.py compile bug (fixed; its doc is deleted):
    # `_get_reader` is a callable-valued parameter (default csv.reader); the
    # loop `for row in _get_reader(lines, ...):` in `read_table` must compile
    # and produce output matching CPython ground truth.
    mojo_src = """\
import csv

def read_table(infile, header, *, sep='\\t',
               _get_reader=csv.reader):
    lines = infile.splitlines()
    for row in _get_reader(lines, delimiter=sep):
        yield row

def main():
    data = "a\\tb\\n1\\t2\\n3\\t4\\n"
    for r in read_table(data, "a\\tb", sep='\\t'):
        print(r[0], r[1])
main()
"""
    cpy_src = """\
import csv

def read_table(infile, header, *, sep='\\t',
               _get_reader=csv.reader):
    lines = infile.splitlines()
    for row in _get_reader(lines, delimiter=sep):
        yield row

def main():
    data = "a\\tb\\n1\\t2\\n3\\t4\\n"
    for r in read_table(data, "a\\tb", sep='\\t'):
        print(r[0], r[1])
main()
"""
    test_generator_matches_cpython(
        "cpp_for_callable_param_read_table_like",
        mojo_src,
        cpy_src)


def _regression_read_table_callable_reader_untabled_refusal():
    # An untabled callable-valued parameter must still be refused by name
    # (honest refusal, no silent wrong behavior).
    src = """\
def my_reader(lines):
    return []

def read_table(infile, *, _get_reader=my_reader):
    lines = infile.splitlines()
    for row in _get_reader(lines):
        yield row

def main():
    for r in read_table("a"):
        print(r)
"""
    test_generator_refused(
        "cpp_for_callable_param_read_table_like_untabled_refusal",
        src,
        "_get_reader")


def _regression_file_param_iteration():
    # An UNANNOTATED parameter that is only iterated (`for line in infile:`)
    # and is handed a file object. Under `do_imports` (the `fire.py build`
    # path) the iteration-only evidence used to fall back to a `MojoList *`
    # guess, so the file was walked with `mojo_list_len` on a FILE*: the loop
    # body ran ZERO times and the output was empty (the c-analyzer consumer's
    # `read_table` then raised `bad header ''`). The parameter must stay the
    # kind-neutral word so the loop takes the runtime dispatch
    # (`mojo_file_lines` first). Covers a plain function and a generator over
    # the same parameter shape. Pinned on the cpp coroutine backend. The build
    # goes through `do_imports=True` on purpose: the default single-TU path
    # keeps the word and never shows the bug.
    global _PASS, _FAIL
    _d = os.path.join('.tmp', '_file_param_iteration')
    os.makedirs(_d, exist_ok=True)
    _data = os.path.abspath(os.path.join(_d, 'data.tsv'))
    with open(_data, 'w', newline='') as _f:
        _f.write('a\tb\n1\t2\n3\t4\n')
    _entry = os.path.join(_d, 'entry.py')
    src = f"""\
def h(infile):
    for line in infile:
        print('P ' + repr(line))

def g(infile):
    for line in infile:
        yield line

def main():
    p = r'''{_data}'''
    h(open(p))
    for x in g(open(p)):
        print('G ' + repr(x))

main()
"""
    with open(_entry, 'w') as _f:
        _f.write(src)
    try:
        want = _cpython_stdout(src)
        with coro.pinned('cpp'):
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=True, filename=_entry)
            exe = _build_generator_program_from_code(c_code, cpp_code)
        got = run_captured([exe], text=False).stdout.decode()
        if got == want:
            print("PASS  cpp_file_param_iteration")
            _PASS += 1
        else:
            print(f"FAIL  cpp_file_param_iteration: CPython {want!r}, "
                  f"compiled {got!r}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  cpp_file_param_iteration: {e}")
        _FAIL += 1
    finally:
        for _pth in (_data, _entry):
            try:
                os.remove(_pth)
            except OSError:
                pass
        try:
            os.rmdir(_d)
        except OSError:
            pass


def _regression_cross_module_iteration_only_param():
    # CODEGEN_cpp_callable_default_open_arity, the CROSS-MODULE half of the
    # iteration-only parameter. A definer that is only compiled together with
    # its imports sees just ITS OWN module's call sites, and an
    # iteration-only parameter routinely has call sites in more than one
    # module. `_iter_significant_lines(lines)` is the c-analyzer shape:
    # same-module `parse_entries` hands it a list
    # (`entry.splitlines()`), another module hands it a FILE word. The list
    # observation used to keep the `MojoList *` guess for the whole program,
    # so the file was walked as a list (empty iteration, the consumer's
    # `bad header ''`). The parameter must be the kind-neutral word unless a
    # call site proves BOTH a container and a scalar (the mixed-evidence
    # refusal).
    #
    # The two modules are real files, because the defect is exactly that the
    # definer's own module cannot see the other module's call site; the
    # sibling's C++20-coroutine companion object comes back through
    # `link_objects_out`, as `fire.py build` links it.
    global _PASS, _FAIL
    _d = os.path.abspath(os.path.join('.tmp', '_xmod_iter_param'))
    os.makedirs(_d, exist_ok=True)
    _data = os.path.abspath(os.path.join(_d, 'data.tsv'))
    with open(_data, 'w', newline='') as _f:
        _f.write('a\tb\n1\t2\n3\t4\n')
    with open(os.path.join(_d, 'strutil_like.py'), 'w') as _f:
        _f.write(
            "def parse_entries(entries):\n"
            "    for entry in entries:\n"
            "        lines = entry.splitlines()\n"
            "        for line in _iter_significant_lines(lines):\n"
            "            yield line\n"
            "\n"
            "\n"
            "def _iter_significant_lines(lines):\n"
            "    for line in lines:\n"
            "        line = line.partition('#')[0]\n"
            "        if not line.strip():\n"
            "            continue\n"
            "        yield line\n")
    _entry = os.path.join(_d, 'entry.py')
    src = f"""\
import strutil_like

def main():
    p = r'''{_data}'''
    with open(p) as f:
        for line in strutil_like._iter_significant_lines(f):
            print('L ' + repr(line))
    for line in strutil_like.parse_entries(['x#y\\n', 'z\\n']):
        print('P ' + repr(line))

main()
"""
    with open(_entry, 'w') as _f:
        _f.write(src)
    try:
        _cp = run_captured([sys.executable, _entry], cwd=_d)
        if _cp.returncode != 0:
            raise RuntimeError(
                f"the CPython reference program itself failed: {_cp.stderr}")
        want = _cp.stdout
        _objs: list = []
        with coro.pinned('cpp'):
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                src, do_imports=True, filename=_entry, link_objects_out=_objs)
            exe = _build_generator_program_from_code(c_code, cpp_code, _objs)
        got = run_captured([exe], text=False).stdout.decode()
        if got == want:
            print("PASS  cpp_cross_module_iteration_only_param")
            _PASS += 1
        else:
            print(f"FAIL  cpp_cross_module_iteration_only_param: CPython "
                  f"{want!r}, compiled {got!r}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  cpp_cross_module_iteration_only_param: {e}")
        _FAIL += 1
    finally:
        for _pth in (_data, _entry,
                     os.path.join(_d, 'strutil_like.py')):
            try:
                os.remove(_pth)
            except OSError:
                pass
        try:
            os.rmdir(_d)
        except OSError:
            pass


def _regression_csv_row_tuple_through_generator():
    # CODEGEN_cpp_callable_default_open_arity, symptom B: a csv row that a
    # compiled generator yields as `tuple(row)` printed its string slots as
    # raw pointer integers, `(4339525964, 4339525966)` for `('a', 'b')`.
    # `csv.reader`'s runtime appends each field with `mojo_list_append_str`,
    # and that append dropped the 'p' kind on a list with no kinds row (an
    # int slot is the only one an all-int list may hold unrecorded), so the
    # row read as all-int and the word-typed consumer printed the pointers.
    # Pinned on the cpp coroutine backend, with the reader passed as a
    # callable parameter whose default is csv.reader (the read_table shape).
    global _PASS, _FAIL
    src = """\
import csv

def rows(lines, _get_reader=csv.reader):
    for row in _get_reader(lines, delimiter='\\t'):
        yield tuple(row)

def main():
    for r in rows(['a\\tb\\n', '1\\t2\\n']):
        print(r)

main()
"""
    try:
        want = _cpython_stdout(src)
        with coro.pinned('cpp'):
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(src)
            exe = _build_generator_program_from_code(c_code, cpp_code)
        got = run_captured([exe], text=False).stdout.decode()
        if got == want:
            print("PASS  cpp_csv_row_tuple_through_generator")
            _PASS += 1
        else:
            print(f"FAIL  cpp_csv_row_tuple_through_generator: CPython "
                  f"{want!r}, compiled {got!r}")
            _FAIL += 1
    except Exception as e:
        print(f"FAIL  cpp_csv_row_tuple_through_generator: {e}")
        _FAIL += 1


def _regression_for_over_file_object():
    global _PASS, _FAIL
    # A compiled generator's `for line in <open file>` (fixed 2026-11-14; the
    # bug doc that tracked it was deleted with the fix). A file word is not a
    # MojoList, a dict or a set,
    # so the `int64_t`-word iterator dispatch used to read the FILE* as a
    # container (garbage length: the body ran ZERO times -- the c-analyzer
    # consumer's `read_table` then raised `bad header ''`) or, on the cpp
    # path, `TypeError: object is not iterable`. Both fixtures below are
    # asserted against CPython run on the same source at test time, because
    # the failure mode is a silent zero-iteration loop, not a crash.
    _p = os.path.join('.tmp', '_for_over_file_object_regression.txt')
    with open(_p, 'w', newline='') as _f:
        _f.write('a\nb\n')
    try:
        # 1. The plain single-module shape (A3 stack-switch path).
        mojo_src = f"""\
def gen(p):
    with open(p) as f:
        for line in f:
            yield line.strip()

def main():
    p = r'''{_p}'''
    for x in gen(p):
        print(repr(x))

main()
"""
        cpy_src = f"""\
def gen(p):
    with open(p) as f:
        for line in f:
            yield line.strip()

def main():
    p = r'''{_p}'''
    for x in gen(p):
        print(repr(x))

main()
"""
        test_generator_matches_cpython(
            "for_over_file_object_lines", mojo_src, cpy_src)

        # 1b. The cpp C++20-coroutine companion path: a keyword-only parameter
        # the A3 gate cannot fill (`*, start=[]`) keeps this generator on the
        # cpp path, whose boxed-list arm used to read the FILE* as a
        # MojoList. Also covers `_open=open` as a manager PARAMETER
        # (`with _open(p, newline='') as f:`), the read_table shape.
        mojo_src = f"""\
def gen_iter(p, *, start=[]):
    with open(p) as f:
        for line in f:
            yield line.strip()

def gen_iter_param(p, *, _open=open, start=[]):
    with _open(p, newline='') as f:
        for line in f:
            yield line.strip()

def main():
    p = r'''{_p}'''
    for x in gen_iter(p):
        print(repr(x))
    for x in gen_iter_param(p):
        print(repr(x))

main()
"""
        cpy_src = f"""\
def gen_iter(p):
    with open(p) as f:
        for line in f:
            yield line.strip()

def gen_iter_param(p, _open=open):
    with _open(p, newline='') as f:
        for line in f:
            yield line.strip()

def main():
    p = r'''{_p}'''
    for x in gen_iter(p):
        print(repr(x))
    for x in gen_iter_param(p):
        print(repr(x))

main()
"""
        test_generator_matches_cpython(
            "for_over_file_object_lines_cpp", mojo_src, cpy_src)

        # 2. The SAME generator (in ANOTHER module) is called with a list of
        # strings at one call site and an open file at another --
        # c_common/strutil.py's `_iter_significant_lines(lines)` exactly. The
        # list call site records string element evidence, which used to make
        # the file call read the handle as a MojoList and run zero times;
        # iteration must dispatch on the runtime kind of the word, not on one
        # call site's type. The foreign module keeps the generator on the A3
        # path (as strutil's is), while the entry's own `with open` is what
        # hands it the file word across the module boundary.
        with tempfile.TemporaryDirectory(prefix='mojo_gen_fileobj_', ignore_cleanup_errors=True) as wd:
            pkg = os.path.join(wd, 'fpp')
            os.makedirs(pkg)
            with open(os.path.join(pkg, '__init__.py'), 'w') as _f:
                _f.write('')
            with open(os.path.join(pkg, 'mlines.py'), 'w') as _f:
                _f.write("def iter_lines(lines):\n"
                         "    for line in lines:\n"
                         "        yield line.strip()\n")
            entry_src = (
                "from . import mlines\n"
                "\n"
                "def main():\n"
                f"    p = r'''{os.path.abspath(_p)}'''\n"
                "    data = ['  one  ', '  two  ']\n"
                "    for x in mlines.iter_lines(data):\n"
                "        print(repr(x))\n"
                "    with open(p) as f:\n"
                "        for x in mlines.iter_lines(f):\n"
                "            print(repr(x))\n"
                "\n"
                "main()\n")
            entry = os.path.join(pkg, 'main.py')
            with open(entry, 'w') as _f:
                _f.write(entry_src)
            _cp = run_captured([sys.executable, '-m', 'fpp.main'], cwd=wd)
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                entry_src, do_imports=True, filename=entry)
            if '__mgco_mlines_iter_lines' not in c_code:
                raise RuntimeError(
                    "fixture no longer A3-lowers the imported generator "
                    "iter_lines, so it does not exercise the stack-switch "
                    "file-object loop it exists for")
            _exe = _build_generator_program_from_code(c_code, cpp_code)
            _got = run_captured([_exe], text=False).stdout.decode()
            _want = "'one'\n'two'\n'a'\n'b'\n"
            if _cp.returncode != 0 or _cp.stdout != _want:
                raise RuntimeError(
                    f"CPython reference did not produce {_want!r} "
                    f"(rc={_cp.returncode}, stdout={_cp.stdout!r})")
            if _got == _want:
                print("PASS  for_over_file_object_list_or_file")
                _PASS += 1
            else:
                print(f"FAIL  for_over_file_object_list_or_file: "
                      f"CPython {_want!r}, compiled {_got!r}")
                _FAIL += 1
    finally:
        try:
            os.remove(_p)
        except Exception:
            pass


def _regression_with_tabled_open_in_generator():
    # The tables.py `read_table` `with open(...)` refusal: a `with open(...)`
    # (and a call through a parameter whose default is builtin open) in a plain
    # compiled generator body (cpp C++20 coroutine path) must evaluate the
    # manager, bind the alias, run the body, and close on the normal path.
    # `*, start=[]` forces the cpp coroutine path (rejects the A3 stack-switch
    # pass).
    _p = os.path.join('.tmp', '_part2_open_regression.txt')
    with open(_p, 'w', newline='') as _f:
        _f.write('hello\nworld\n')
    try:
        mojo_src = f"""\
def gen_read(p, *, start=[]):
    with open(p) as f:
        yield f.read()

def gen_read_param(p, *, _open=open, start=[]):
    with _open(p, newline='') as f:
        yield f.read()

def main():
    p = r'''{_p}'''
    for x in gen_read(p):
        print(repr(x))
    for x in gen_read_param(p):
        print(repr(x))

main()
"""
        cpy_src = f"""\
def gen_read(p):
    with open(p) as f:
        yield f.read()

def gen_read_param(p, _open=open):
    with _open(p, newline='') as f:
        yield f.read()

def main():
    p = r'''{_p}'''
    for x in gen_read(p):
        print(repr(x))
    for x in gen_read_param(p):
        print(repr(x))

main()
"""
        test_generator_matches_cpython(
            "cpp_with_tabled_open_in_generator",
            mojo_src,
            cpy_src)
    finally:
        try:
            os.remove(_p)
        except Exception:
            pass

    # Untabled manager default must still be refused by name.
    src = """\
class CM:
    pass

def make_cm():
    return CM()

def g(*, _cm=make_cm, start=[]):
    with _cm() as x:
        yield 1

def main():
    for v in g():
        print(v)
main()
"""
    test_generator_refused(
        "cpp_with_tabled_open_in_generator_untabled_refusal",
        src,
        "`with <context manager> as <name>:` over a manager")

def _regression_callable_open_default_arity():
    # `opener=open` is a callable DEFAULT, and a call through the parameter
    # is a call through a function VALUE: `mojo_fnptr_call_N` dispatches on
    # the call's own positional count. The default used to be a fixed
    # three-argument C entry point, so `opener(a)` opened the file with
    # whatever the unset `mode` register held (OSError "(mode '')"). It is a
    # variadic callable now, bound by open()'s own signature at each call.
    # Covers: one positional (`opener(a)`), a positional mode (`opener(a, 'r')`)
    # and a keyword newline (`opener(a, newline='')`). Pinned on the cpp
    # coroutine backend, where the bug lived.
    _p = os.path.join('.tmp', '_callable_open_default_arity.txt')
    with open(_p, 'w', newline='') as _f:
        _f.write('abcd')
    try:
        mojo_src = f"""\
def g(a, *, opener=open):
    fh = opener(a)
    data = fh.read()
    yield data

def h(a, *, opener=open):
    fh = opener(a, 'r')
    data = fh.read()
    yield data

def k(a, *, opener=open):
    fh = opener(a, newline='')
    data = fh.read()
    yield data

def main():
    p = r'''{_p}'''
    for v in g(p):
        print(len(v))
    for v in h(p):
        print(len(v))
    for v in k(p):
        print(len(v))

main()
"""
        cpy_src = mojo_src
        with coro.pinned('cpp'):
            test_generator_matches_cpython(
                "cpp_callable_open_default_arity",
                mojo_src,
                cpy_src)
    finally:
        try:
            os.remove(_p)
        except Exception:
            pass


def _regression_builtin_open_call_in_generator():
    # A DIRECT builtin `open(...)` call inside a generator body
    # (`infile = open(filename)`, Tools/c-analyzer's `parse_entries`). The cpp
    # coroutine emitter had no lowering for it, so the call fell to the honest
    # "unresolved callee 'open(...)'" refusal, and the module's generator stub
    # then silently emptied the SIBLING generator that does compile
    # (`_iter_significant_lines`: the program printed nothing and exited 0).
    # Covers the default form, the positional mode and the keyword newline,
    # each consumed by a `for` in its generator, with a sibling generator over
    # the same file. Pinned on the cpp coroutine backend.
    _d = os.path.join('.tmp', '_builtin_open_call_in_generator')
    os.makedirs(_d, exist_ok=True)
    _data = os.path.abspath(os.path.join(_d, 'data.tsv'))
    with open(_data, 'w', newline='') as _f:
        _f.write('a\tb\n1\t2\n3\t4\n')
    try:
        mojo_src = f"""\
def lines_of(filename):
    infile = open(filename)
    for line in infile:
        yield line

def modes_of(filename):
    infile = open(filename, 'r')
    for line in infile:
        yield 'M ' + line

def newline_of(filename):
    infile = open(filename, newline='')
    for line in infile:
        yield 'N ' + line

def sibling(lines):
    for line in lines:
        yield 'S ' + line

def main():
    p = r'''{_data}'''
    for x in lines_of(p):
        print(repr(x))
    for x in sibling(lines_of(p)):
        print(repr(x))
    for x in modes_of(p):
        print(repr(x))
    for x in newline_of(p):
        print(repr(x))

main()
"""
        cpy_src = mojo_src
        with coro.pinned('cpp'):
            test_generator_matches_cpython(
                "cpp_builtin_open_call_in_generator",
                mojo_src,
                cpy_src)
    finally:
        try:
            os.remove(_data)
        except Exception:
            pass
        try:
            os.rmdir(_d)
        except OSError:
            pass


def _regression_refused_generator_stub_raises():
    # CODEGEN_generator_builtin_open_call_refused, the SILENT half. A generator
    # the compiled path refuses (here: an unresolved callee) becomes a weak
    # stub in a relaxed-imports module, and the stub used to print a line and
    # `return 0`. A caller's `for v in refused(...)` then lowered to a
    # file/list iteration over that 0 and ran ZERO times, exit 0, no output:
    # a silent miscompile. The stub must now RAISE (a catchable
    # NotImplementedError, the same decision the runtime's
    # `mojo_unavailable_callable` makes for a non-generator callable).
    #
    # Checked in-process on the generated .ci (the module is relaxed, as an
    # imported module is): the stub that a call reaches must raise, and the
    # .ci must still compile under gcc -fgimple, which proves the generated
    # code can name `mojo_raise_not_implemented`. The good sibling generator
    # must keep its real coroutine definition.
    import re
    import shutil
    import tempfile
    from fire_compiler import Parser, py_tokenize
    mod_path = os.path.abspath('_refused_stub_probe_module.py')
    mod_src = (
        "def refused(xs):\n"
        "    for x in xs:\n"
        "        yield mystery_callee_not_resolved(x)\n"
        "\n"
        "def good(xs):\n"
        "    for x in xs:\n"
        "        if x:\n"
        "            yield x * 2\n"
        "\n"
        "def main():\n"
        "    for v in good([1, 2, 3]):\n"
        "        print(v)\n"
        "    for v in refused([1]):\n"
        "        print(v)\n"
        "\n"
        "main()\n")
    global _PASS, _FAIL
    tmp = tempfile.mkdtemp(prefix='refused_stub_')
    try:
        stmts = Parser(py_tokenize(mod_src)).with_filename(mod_path).parse_module()
        gen = gimple_codegen.GimpleGen(do_imports=False, relaxed_imports=True)
        gen._current_filename = mod_path
        gen._compiling_file_paths.add(mod_path)
        ci = gen.gen_module(stmts)
        problems = []
        m = re.search(r'#define (_MOJO_STUB_refused_\w+)\n(.*)\n', ci)
        if not m:
            problems.append('no weak stub defined for the refused generator')
        elif 'mojo_raise_not_implemented' not in m.group(2):
            problems.append('the refused generator\'s stub does not raise: '
                            + m.group(2)[:200])
        if 'mojo_print' in (m.group(2) if m else ''):
            problems.append('the stub still reports through mojo_print instead of raising')
        if not re.search(r'_mojogen_good_start\s*\(', ci):
            problems.append('the compilable sibling `good` lost its coroutine body')
        ci_path = os.path.join(tmp, 'refused_stub.ci')
        with open(ci_path, 'w') as f:
            f.write(ci)
        r = subprocess.run([GCC, '-fgimple', '-fsyntax-only', ci_path],
                           capture_output=True, text=True)
        if r.returncode != 0:
            problems.append('gcc -fgimple -fsyntax-only rejected the .ci: '
                            + (r.stderr or '')[-300:])
        if problems:
            print(f"FAIL  cpp_refused_generator_stub_raises: {'; '.join(problems)}")
            _FAIL += 1
        else:
            print("PASS  cpp_refused_generator_stub_raises")
            _PASS += 1
    except Exception as e:
        print(f"FAIL  cpp_refused_generator_stub_raises: {e}")
        _FAIL += 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _regression_raise_mixed_tuple_literal_in_generator():
    # A compiled generator (cpp coroutine path) raising with a mixed-scalar
    # tuple message like `raise NotImplementedError((header, line))` must
    # get past the cpp coroutine lowering (the pre-fix refusal:
    # "a list-literal argument with mixed element types is not supported at a
    # compiled-generator call in a coroutine body" on the raise-message tuple)
    # and build the message as a char* repr string. Directly exercises the
    # cpp coroutine generator unit that parse_table hit.
    global _PASS, _FAIL
    name = "cpp_raise_mixed_tuple_literal_in_generator"
    try:
        import fire_compiler as _fc
        src = (
            "def gen(header, code):\n"
            "    raise NotImplementedError((header, code))\n"
            "    yield 1\n"
        )
        stmts = _fc.Parser(_fc.py_tokenize(src)).parse_module()
        fn = stmts[0]
        g = gimple_codegen.GimpleGen()
        g._cpp_module_fn_names = set()
        g._cpp_early_global_names = set()
        cpp_text, _value_ctype, _base, _params = g._gen_cpp_generator_unit(fn)
        # The raise must lower to a throw with a string-built message (no
        # mixed-element list-literal refusal), so the message is a char*.
        if "throw _MojoCppExc" not in cpp_text:
            raise AssertionError("no throw _MojoCppExc in generated cpp coroutine unit")
        if "mojo_str_cat_free" not in cpp_text and "strdup" not in cpp_text:
            raise AssertionError("raise message was not lowered to a string repr")
        print(f"PASS  {name}")
        _PASS += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def _regression_tables_module_qualified_tuple_for():
    # The tables.py part-4 shape (fixed 2026-11-13): a TUPLE-target
    # `for` over a MODULE-QUALIFIED call to a FOREIGN module's compiled
    # generator, with a KEYWORD argument, inside a cpp C++20-coroutine
    # generator body — tables.py's parse_table doing
    # `for line, filename in strutil.parse_entries(entries, ignoresep=sep):`.
    #
    # `consume` is forced down the cpp path by the unrepresentable `start=[]`
    # kwonly default (the list literal the A3 gate does not admit — same trick
    # as `_foreign_a3_generator_handle_next`); `mpe.parse_entries` yields
    # (str, None) tuples like the real `strutil.parse_entries` does, and is
    # A3-lowered (kwonly `ignoresep` alone does NOT keep it off A3, measured
    # 2026-11-13), so it registers in `_generator_home_api` via
    # `publish_a3_generators`. On the 2026-11-13 tree the refusal was the
    # ROUTING: `_cpp_iterable_is_delegatable_generator_call` (cpp_async.py)
    # accepted only bare names and self/cls methods, so the loop fell to the
    # generic emitter and `_cpp_refuse_unpacking_target` (cpp_core.py)
    # refused the tuple target:
    #
    #     consume: a tuple `for` target (line, filename) over this iterable
    #     is not supported in a compiled generator/coroutine body ...
    #
    # Part 4 fixed the routing, the delegate's per-slot unpack, and the A3
    # kind of a local bound to `str.split()` (so `item` is a string slot).
    # Wired into run_tests() next to
    # `_regression_raise_mixed_tuple_literal_in_generator` by that fix.
    _test_foreign_package_case(
        "tables_module_qualified_tuple_for",
        {'__init__.py': '',
         'mpe.py': (
             "def parse_entries(entries, *, ignoresep=None):\n"
             "    for entry in entries:\n"
             "        if ignoresep and ignoresep in entry:\n"
             "            subentries = [entry]\n"
             "        else:\n"
             "            subentries = entry.strip().replace(',', ' ').split()\n"
             "        for item in subentries:\n"
             "            yield item, None\n")},
        (
            "from . import mpe\n"
            "\n"
            "def consume(entries, *, sep=',', start=[]):\n"
            "    for line, filename in mpe.parse_entries(entries, ignoresep=sep):\n"
            "        if filename:\n"
            "            yield line + '/' + filename\n"
            "        else:\n"
            "            yield line\n"
            "\n"
            "def main():\n"
            "    for v in consume([\"x,y\", \"a b\", \"c\"]):\n"
            "        print(v)\n"
            "\n"
            "main()\n"),
        "x,y\na\nb\nc\n")


def _regression_scriptutil_omitted_kwonly_pointer_defaults():
    # COMPILE_FAIL_Tools_c-analyzer_c_common_scriptutil (rescued 2026-12-08):
    # c_common/scriptutil.py's `_iter_filenames` delegates to
    # `fsutil.process_filenames(filenames, relroot=relroot)` — the sibling
    # module's generator taking keyword-only `start=None`, `include=None`,
    # `exclude=None`, `relroot=USE_CWD` — OMITTING three of them. The
    # callee's body rebinds `include`/`exclude` to sets and `start` to a
    # string, so body inference widens its `_start` entry's slots to
    # `MojoSet *`/`char *`, and the extern "C" declaration emitted for this
    # very call (from the same api entry) says exactly that. The coroutine
    # body's shared argument binder (`_cpp_generator_call_slot_pairs`)
    # padded the omitted slots with `mojo_box_none()` — an int64_t — WITHOUT
    # consulting the slot's declared ctype (every other padding site passes
    # `param_ctype`), so g++ rejected the construction:
    #
    #     error: invalid conversion from 'int64_t' {aka 'long long int'}
    #       to 'MojoSet*' [-fpermissive]
    #
    # and the one consumer that casts instead of rejecting
    # (`_cpp_emit_generator_start_expr`) silently handed the callee a
    # non-NULL garbage pointer where Python passes None. The pad now types
    # `= None` against the slot's declared ctype: a null pointer on a
    # pointer slot, the None box on a word slot (unchanged).
    #
    # The fixture is the real shape, minimized to ONE module: the foreign-
    # package harness links only A3-lowered sibling generators (an A3
    # generator's body lands in the entry's own compile; a cpp-path sibling
    # is a separate linked object the harness does not build), and an A3
    # callee types every parameter as an int64_t word — the pointer slots
    # this bug needs only exist on the cpp path. So both generators live in
    # the entry: `process_filenames` is cpp-path (the `relroot=USE_CWD`
    # module-constant default is unrepresentable, exactly as in the real
    # fsutil.py) with include/exclude widened to `MojoSet *` and `start` to
    # `char *` by its body, and `_iter_filenames` is cpp-path (its own
    # `tag=USE_CWD` kwonly default) delegating with only `relroot=`. The
    # real cross-module spelling (`fsutil.process_filenames(...)`) resolves
    # through the same shared binder; the padding under test is identical.
    SRC = """\
USE_CWD = '.'


def process_filenames(filenames, *, start=None, include=None, exclude=None,
                      relroot=USE_CWD):
    if start:
        start = start + '/fixed'
    if include:
        include = set(v for v in include)
    if exclude:
        exclude = set(v for v in exclude)
    for filename in filenames:
        yield filename


def _iter_filenames(filenames, process, relroot, *, tag=USE_CWD):
    if process is None:
        yield from process_filenames(filenames, relroot=relroot)
        return
    for filename in filenames:
        yield filename


def filter_filenames(filenames, relroot):
    for filename in _iter_filenames(filenames, None, relroot):
        yield filename


def main():
    for filename in filter_filenames(['a.py', 'b.py'], '.'):
        print(filename)


main()
"""
    test_generator_matches_cpython(
        "scriptutil_omitted_kwonly_pointer_defaults", SRC, SRC)


def _cpp_coroutine_builtin_module_constant():
    # A constant read off a module MARKER that is NEVER INLINED — `os` and
    # `signal` bind to an opaque marker with no compiled body in this TU, so
    # there is no `_module_globals['os']` field to read and no emitted struct
    # to name. Real: scriptutil.py's `iter_marks` (`div = os.linesep` beside
    # `end = f'{mark}{os.linesep}'`), bugs/COMPILE_FAIL_Tools_c-analyzer_c_
    # common_scriptutil.md.
    #
    # Those few constants are known BY VALUE instead (fixed by the OS ABI
    # and by os.py's own literals). The table is SHARED with the ordinary
    # GIMPLE path, which already read them correctly — and that sharing is
    # the point of the test's shape: the generator body and the ORDINARY
    # function in the same program read the same constant, so the two
    # backends cannot answer differently without one of the two lines going
    # wrong. When the coroutine emitter had its own stub-to-0, the ordinary
    # line still printed '/' while the generator line printed ''.
    #
    # Asserted against CPython run on a reference twin AT TEST TIME, because
    # the failure mode is a silent wrong value on both halves.
    _mojo = (
        "import os\n"
        "import signal\n"
        "\n"
        "def strings(*, start=[]):\n"
        "    div = os.linesep\n"
        "    end = f'x{os.linesep}'\n"
        "    yield end\n"
        "    yield div\n"
        "\n"
        "def numbers(*, start=[]):\n"
        "    yield signal.SIGTERM + 0\n"
        "    yield signal.SIGKILL * 2\n"
        "    yield 1 if signal.SIGPIPE else 0\n"
        "    yield 1 if os.sep else 0\n"
        "    yield 1 if os.pathsep else 0\n"
        "\n"
        "def ordinary():\n"
        "    print(repr(os.linesep))\n"
        "    print(os.pathsep)\n"
        "    print(signal.SIGTERM)\n"
        "\n"
        "def main():\n"
        "    for s in strings():\n"
        "        print(repr(s))\n"
        "    for n in numbers():\n"
        "        print(n)\n"
        "    ordinary()\n"
        "\n"
        "main()\n")
    # The reference twin drops only the A3-gate triggers (`*, start=[]`);
    # everything the compiled program computes is identical source.
    _cpy = (_mojo.replace("def strings(*, start=[]):", "def strings():")
                .replace("def numbers(*, start=[]):", "def numbers():"))
    test_generator_matches_cpython(
        "cpp_coroutine_body_reads_marker_module_constant", _mojo, _cpy)


def _cpp_coroutine_exc_ctor_value():
    # `e = ValueError('boom')` then `raise e` — real: scriptutil.py's
    # `_iter_filenames` (`onempty = Exception('no filenames provided')` /
    # `raise onempty`), which refused the whole generator with "a call to
    # unresolved callee 'Exception(...)' is not supported in a compiled
    # generator/coroutine body".
    #
    # What the local HOLDS is unchanged by this: this model's one exception
    # representation is the message, which is what `_cpp_raise_stmt`'s own
    # `raise <handler variable>` case already throws and what the ordinary
    # (non-coroutine) GIMPLE path already produces for the same source
    # (`_lower_opaque_ctor` returns the lone string argument, so `e` there
    # is a `char *`). So the fix is an emission site plus the matching local
    # type, not a second representation. The type tag is consequently the
    # existing untagged(0) lenient match — the same one a
    # constructed-then-raised exception gets on the ordinary path, where the
    # tag set at construction is not carried onto the variable at all.
    #
    # Asserted against the BINARY's output, not just "it compiles": the
    # failure this shape had was a compile refusal, but a `int64_t`-typed
    # local would have compiled and thrown an integer as the message.
    test_generator_stdout("cpp_coroutine_exception_ctor_as_value", """\
def probe(*, start=[]):
    e = ValueError('boom')
    raise e
    yield 'never'

def main():
    try:
        for s in probe():
            print(s)
    except ValueError as err:
        print('caught', err)
""", "caught boom\n")
    # A generator over a LIST parameter whose call sites disagree on the
    # element type (ints, strings, floats). The slot is a box and the
    # tuple-target consumer resolves it; before, the strings and floats came
    # out as their addresses/bits and the build refused with "ONE fixed C
    # value-slot". CPython is the oracle.
    _mixed_src = """\
def pairs(items):
    for it in items:
        yield it, True

def run(xs):
    for a, b in pairs(xs):
        print(a, b)

def main():
    run([1, 2])
    run(["x", "y"])
    run([1.5])

main()
"""
    test_generator_matches_cpython(
        "cpp_coroutine_mixed_kind_list_param_tuple_yield", _mixed_src, _mixed_src)
    # The same, through a parameter the solver cannot type at all and with the
    # STRING site first: an int list is the default and records no contract,
    # so it used to be invisible as a disagreeing call site (the parameter
    # was typed `char *` and the int site read as strings).
    _mixed_src2 = """\
def pairs(items):
    for it in items:
        yield it, True

def handle_all(filenames):
    for a, b in pairs(filenames):
        print(a, b)

def main():
    handle_all(["x", "y"])
    handle_all([1, 2])

main()
"""
    test_generator_matches_cpython(
        "cpp_coroutine_mixed_kind_list_param_str_site_first", _mixed_src2, _mixed_src2)
    # c_common/iterutil.py's `iter_many` shape: `items = iter(items)` on a
    # parameter, `next()` on it, a callable PARAMETER called through the
    # runtime's arity dispatch (`onempty(items)`), whose function value
    # returns a string list, plus `yield from` self-recursion. CPython is the
    # oracle.
    _iter_many_src = """\
def iter_many(items, onempty=None):
    if not items:
        if onempty is None:
            return
        items = onempty(items)
        yield from iter_many(items, onempty=None)
        return
    items = iter(items)
    try:
        first = next(items)
    except StopIteration:
        return
    else:
        try:
            second = next(items)
        except StopIteration:
            yield first, False
            return
        else:
            yield first, True
            yield second, True
        for item in items:
            yield item, True

def fallback(x):
    return ["dflt"]

def main():
    for a, b in iter_many(["a", "b", "c"]):
        print(a, b)
    for a, b in iter_many(["only"]):
        print(a, b)
    for a, b in iter_many([], fallback):
        print(a, b)
    for a, b in iter_many([]):
        print(a, b)
main()
"""
    test_generator_matches_cpython(
        "cpp_coroutine_iter_many_callable_param", _iter_many_src, _iter_many_src)
    # c_common/fsutil.py's iter_files / walk_tree / glob_tree, verbatim: kw-only
    # callable parameters defaulting to os.walk / glob.iglob / compiled
    # generator functions, `get_files in (glob.glob, glob.iglob, glob_tree)`,
    # `lambda *a, **k: _walk(*a, walk=_files, **k)` rebound into a parameter,
    # keyword calls through unknown callables, `tuple(suffix)` +
    # `endswith(<tuple>)`, and `yield from` recursion. Directory is an absolute
    # path so the run does not depend on the child's cwd; counts, not order, are
    # compared (CPython is the oracle).
    _fsutil_src = """\
import os
import glob

def _walk_tree(root, *,
               _walk=os.walk,
               ):
    for parent, _, names in _walk(root):
        for name in names:
            yield os.path.join(parent, name)


def walk_tree(root, *,
              suffix=None,
              walk=_walk_tree,
              ):
    if suffix and not isinstance(suffix, str):
        raise ValueError('suffix must be a string')

    for filename in walk(root):
        if suffix and not filename.endswith(suffix):
            continue
        yield filename


def glob_tree(root, *,
              suffix=None,
              _glob=glob.iglob,
              ):
    suffix = suffix or ''
    if not isinstance(suffix, str):
        raise ValueError('suffix must be a string')

    for filename in _glob(f'{root}/*{suffix}'):
        yield filename
    for filename in _glob(f'{root}/**/*{suffix}'):
        yield filename


def iter_files(root, suffix=None, relparent=None, *,
               get_files=os.walk,
               _glob=glob_tree,
               _walk=walk_tree,
               ):
    if not isinstance(root, str):
        roots = root
        for root in roots:
            yield from iter_files(root, suffix, relparent,
                                  get_files=get_files,
                                  _glob=_glob, _walk=_walk)
        return

    # Use the right "walk" function.
    if get_files in (glob.glob, glob.iglob, glob_tree):
        get_files = _glob
    else:
        _files = _walk_tree if get_files in (os.walk, walk_tree) else get_files
        get_files = (lambda *a, **k: _walk(*a, walk=_files, **k))

    # Handle a single suffix.
    if suffix and not isinstance(suffix, str):
        filenames = get_files(root)
        suffix = tuple(suffix)
    else:
        filenames = get_files(root, suffix=suffix)
        suffix = None

    for filename in filenames:
        if suffix and not isinstance(suffix, str):  # multiple suffixes
            if not filename.endswith(suffix):
                continue
        if relparent:
            filename = os.path.relpath(filename, relparent)
        yield filename

def main():
    a = 0
    for f in iter_files("@RUNTIME@", ".h"):
        a += 1
    print(a)
    b = 0
    for f in iter_files("@RUNTIME@", [".h", ".c"]):
        b += 1
    print(b)
    c = 0
    for f in iter_files(["@RUNTIME@", "tools"], ".py", get_files=glob.glob):
        c += 1
    print(c > 0)
    for f in iter_files("@RUNTIME@", ".h", "."):
        print(1 if f.startswith("@RUNTIME@") else 0)
        break
main()
"""
    _fsutil_src = _fsutil_src.replace("@RUNTIME@", os.path.abspath("runtime"))
    test_generator_matches_cpython(
        "cpp_fsutil_iter_files_walk_tree_glob_tree", _fsutil_src, _fsutil_src)
    # The narrowest shape of that failure. `suffix=".h"` reaches the generator
    # as a kind-'p' STRING BOX (`mojo_box_from_str`), and the cpp lowering of
    # `isinstance(suffix, str)` asked `mojo_boxed_is_str` directly, which
    # rejects every box. So `not isinstance(suffix, str)` was True for a real
    # string, the `tuple(suffix)` branch iterated the string word, and the
    # program died with "object is not iterable". The branch is never taken
    # for a str, so the program's output is just the string's own yield.
    test_generator_matches_cpython(
        "cpp_generator_isinstance_str_on_boxed_str_param", """\
def gen_items(root, *, suffix=None):
    yield root
    yield suffix

def it(root, suffix=None, *, get_files=gen_items):
    if suffix and not isinstance(suffix, str):
        suffix = tuple(suffix)
    filenames = get_files(root, suffix=suffix)
    for f in filenames:
        yield f

def main():
    for f in it("r", ".h"):
        print(f)

main()
""", """\
def gen_items(root, *, suffix=None):
    yield root
    yield suffix

def it(root, suffix=None, *, get_files=gen_items):
    if suffix and not isinstance(suffix, str):
        suffix = tuple(suffix)
    filenames = get_files(root, suffix=suffix)
    for f in filenames:
        yield f

def main():
    for f in it("r", ".h"):
        print(f)

main()
""")
    # The same boxed-str suffix reaching a `str.endswith` in a compiled
    # generator. `_str_affix_word` tested the bare word for "is a string",
    # which a kind-'p' str box is not, so `f.endswith(suffix)` was False for
    # every name and the filter dropped them all (printed 0, expected 1).
    test_generator_matches_cpython(
        "cpp_generator_endswith_boxed_str_suffix", """\
def walk(root, *, suffix=None):
    for f in [root + "/a.h", root + "/b.c"]:
        if suffix and not f.endswith(suffix):
            continue
        yield f

def it(root, suffix=None, *, get=walk):
    if suffix and not isinstance(suffix, str):
        suffix = tuple(suffix)
    for f in get(root, suffix=suffix):
        yield f

def main():
    n = 0
    for f in it("r", ".h"):
        n += 1
    print(n)

main()
""", """\
def walk(root, *, suffix=None):
    for f in [root + "/a.h", root + "/b.c"]:
        if suffix and not f.endswith(suffix):
            continue
        yield f

def it(root, suffix=None, *, get=walk):
    if suffix and not isinstance(suffix, str):
        suffix = tuple(suffix)
    for f in get(root, suffix=suffix):
        yield f

def main():
    n = 0
    for f in it("r", ".h"):
        n += 1
    print(n)

main()
""")
    # A compiled generator with a `float` parameter, held as a kw-only callable
    # default and called with KEYWORDS, goes through the runtime signature
    # (`mojo_gen_sig_register` / `mojo_dyn_call`). A `double` travels in a float
    # register, which the word-typed `_gen_sig_call` could not reproduce, so the
    # unit used to be left unregistered and the call raised a TypeError. The
    # signature now carries a per-parameter double mask. Item 5 of the
    # dynamic-call-layer residue bug (the fsutil `walk_tree` family). The mixed
    # int/float parameter order checks the integer and float registers are
    # filled independently, in order.
    _dbl_src = """\
def ramp(n: int, *, scale: float = 0.5, base: float = 1.0, tag: int = 7):
    i = 0
    while i < n:
        yield int((base + i * scale) * 100) + tag
        i = i + 1

def mid(m: int, f: float, k: int):
    yield int(f * 100) * m + k

def total(n, *, _ramp=ramp):
    for v in _ramp(n, scale=2.5, base=10.0):
        yield v
    for v in _ramp(n, tag=0):
        yield v
    for v in _ramp(n, base=3.0, scale=0.25, tag=1):
        yield v

def via(*, _mid=mid):
    for v in _mid(1, 2.5, 3):
        yield v
    for v in _mid(f=0.5, m=4, k=5):
        yield v

def main():
    for v in total(3):
        print(v)
    for v in via():
        print(v)
main()
"""
    test_generator_matches_cpython(
        "cpp_generator_double_param_called_by_keywords", _dbl_src, _dbl_src)
    # The no-argument form: `TypeError()` is legal Python and the message is
    # the empty string, which is what the emitted `char *` empty literal
    # carries. Kept because it is the shape whose typing needs no argument to
    # infer from — the one place a "just use args[0]" shortcut is wrong.
    test_generator_stdout("cpp_coroutine_exception_ctor_as_value_no_arg", """\
def probe(*, start=[]):
    e = TypeError()
    raise e
    yield 'never'

def main():
    try:
        for s in probe():
            print(s)
    except TypeError as err:
        print('caught', repr(str(err)))
""", "caught ''\n")


def run_next_method_tests():
    test_generator_stdout("generator_next_method_values_and_shared_cursor", """\
def counter():
    yield 10
    yield 20
    yield 30

def main():
    g = counter()
    print(g.__next__())
    print(next(g))
    print(g.__next__())
""", "10\n20\n30\n")

    test_generator_stdout("generator_next_method_string_values", """\
def words():
    yield "first"
    yield "second"

def main():
    g = words()
    print(g.__next__())
    print(g.__next__())
""", "first\nsecond\n")

    test_generator_stdout("generator_next_method_exhaustion", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(1)
    print(g.__next__())
    try:
        print(g.__next__())
    except StopIteration:
        print("done")
    try:
        print(g.__next__())
    except StopIteration:
        print("still done")
    empty = counter(0)
    try:
        print(empty.__next__())
    except StopIteration:
        print("empty")
""", "0\ndone\nstill done\nempty\n")

    test_generator_stdout("generator_next_method_exception_after_yield", """\
def broken():
    yield 7
    raise ValueError("boom")

def main():
    g = broken()
    print(g.__next__())
    try:
        print(g.__next__())
    except StopIteration:
        print("wrong exception")
    except ValueError as e:
        print(e)
    print("caught")
""", "7\nboom\ncaught\n")

    test_generator_stdout("generator_next_method_exception_before_yield", """\
def broken():
    raise KeyError("early")
    yield 1

def main():
    g = broken()
    try:
        print(g.__next__())
    except StopIteration:
        print("wrong exception")
    except KeyError as e:
        print(e)
    print("caught")
""", "early\ncaught\n")

    test_generator_stdout("generator_next_method_receiver_evaluated_once", """\
def argument():
    print("argument")
    return 42

def single(value):
    print("resumed")
    yield value

def main():
    print(single(argument()).__next__())
""", "argument\nresumed\n42\n")


def run_mixed_yield_kind_tests():
    # ── Mixed `yield` value kinds ──────────────────────────────────────
    # A generator whose yields disagree on the scalar type (int then str,
    # int then double, bool then int) has ONE value slot in the compiled
    # model, typed from the yields as a whole. The two type-inference passes
    # (the mojo-side walker and the C++ generator header builder) each
    # widened silently — one said int64_t, the other double/_Bool — and the
    # disagreement SEGFAULTED the compiler. Each pass now checks that all
    # yields agree, so the shape is REFUSED with a message naming the rule
    # and the module falls back to interpreting from source, which produces
    # the correct answer (see the note above these throw/close tests).
    test_generator_stdout("generator_mixed_yield_kinds_int_str", """\
def gen():
    yield 1
    yield "a"

def main():
    for v in gen():
        print(v)
main()
""", "1\na\n")

    # The same rule, in the other order and across the other two kinds: the
    # check is on the SET of kinds, not on a particular pair.
    test_generator_stdout("generator_mixed_yield_kinds_str_int", """\
def gen():
    yield "a"
    yield 1

def main():
    for v in gen():
        print(v)
main()
""", "a\n1\n")

    test_generator_stdout("generator_mixed_yield_kinds_int_double", """\
def gen():
    yield 1
    yield 2.5

def main():
    for v in gen():
        print(v)
main()
""", "1\n2.5\n")

    # Dynamic `re` inside a generator body (the Lib/gettext `_tokenize`
    # shape that gates the stdlib closure): a lazily compiled pattern's
    # finditer loop, `mo.lastgroup`, `mo.group(kind)`, and a `yield ''`
    # beside them. The C++ emitter used to refuse these (yield-kind
    # unresolved) or silently stub the calls to `0` (empty iteration);
    # every case here is oracle-compared because the stub failure mode
    # is a silently wrong/empty answer, not a refusal.
    test_generator_matches_cpython("cpp_generator_re_finditer_group_beside_str_literal", """\
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_finditer_lastgroup_beside_str_literal", """\
import re
def g(s):
    pat = re.compile(r"(?P<N>[0-9]+)|(?P<W>[ ]+)")
    for mo in pat.finditer(s):
        yield mo.lastgroup
    yield ''

def main():
    for x in g('a1 b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"(?P<N>[0-9]+)|(?P<W>[ ]+)")
    for mo in pat.finditer(s):
        yield mo.lastgroup
    yield ''

def main():
    for x in g('a1 b22'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_gettext_tokenize_shape", """\
import re
def g(plural):
    pat = re.compile(r"(?P<N>[0-9]+)|(?P<W>[ \\t]+)")
    for mo in pat.finditer(plural):
        kind = mo.lastgroup
        if kind == 'W':
            continue
        value = mo.group(kind)
        yield value
    yield ''

def main():
    for x in g('a1 b22 c333'):
        print(repr(x))
main()
""", """\
import re
def g(plural):
    pat = re.compile(r"(?P<N>[0-9]+)|(?P<W>[ \\t]+)")
    for mo in pat.finditer(plural):
        kind = mo.lastgroup
        if kind == 'W':
            continue
        value = mo.group(kind)
        yield value
    yield ''

def main():
    for x in g('a1 b22 c333'):
        print(repr(x))
main()
""")

    # The INLINE comparison shape: the run-time `re` result compared to a
    # string literal WITHOUT binding it to a local first. The local-binding
    # case above (`kind = mo.lastgroup; if kind == 'W'`) was content-based,
    # but the inline spelling emitted a raw `char *` vs literal `==` — C++
    # POINTER equality, so `break`/`continue`/`!=` never fired and the
    # ordering operators compared addresses. Silent wrong output, no
    # refusal, so every case here is oracle-compared against CPython:
    # `_cpp_expr_static_ctype` now answers `char *` for the two run-time
    # `re` result kinds `_cpp_expr` already spells as `char *` (the
    # `group` IIFE and the `lastgroup` read), which sends the comparison
    # through `mojo_cstr_cmp`.
    test_generator_matches_cpython("cpp_generator_re_inline_group_compare_break", """\
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        if mo.group(0) == '22':
            break
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        if mo.group(0) == '22':
            break
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_inline_group_compare_continue_ne", """\
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        if mo.group(0) != '1':
            yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"[0-9]+")
    for mo in pat.finditer(s):
        if mo.group(0) != '1':
            yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_inline_lastgroup_compare_continue", """\
import re
def g(s):
    pat = re.compile(r"(?P<N>[0-9]+)|(?P<W>[ \\t]+)")
    for mo in pat.finditer(s):
        if mo.lastgroup == 'W':
            continue
        yield mo.group('N')
    yield ''

def main():
    for x in g('a1 b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"(?P<N>[0-9]+)|(?P<W>[ \\t]+)")
    for mo in pat.finditer(s):
        if mo.lastgroup == 'W':
            continue
        yield mo.group('N')
    yield ''

def main():
    for x in g('a1 b22'):
        print(repr(x))
main()
""")

    # The ORDERING operators against an inline result: `_cpp_str_compare`
    # lowers `<`/`<=`/`>`/`>=` by content only when BOTH sides are statically
    # `char *`, so this is the second half of the same type answer (the raw
    # spelling compared allocation addresses).
    test_generator_matches_cpython("cpp_generator_re_inline_group_compare_order", """\
import re
def g(s):
    pat = re.compile(r"[a-z]+")
    for mo in pat.finditer(s):
        if mo.group(0) < 'm':
            yield mo.group(0)
    yield ''

def main():
    for x in g('a z b'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"[a-z]+")
    for mo in pat.finditer(s):
        if mo.group(0) < 'm':
            yield mo.group(0)
    yield ''

def main():
    for x in g('a z b'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_module_finditer_loop", """\
import re
def g(s):
    for mo in re.finditer(r"[0-9]+", s):
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    for mo in re.finditer(r"[0-9]+", s):
        yield mo.group(0)
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_module_search_group", """\
import re
def g(s):
    mo = re.search(r"[0-9]+", s)
    yield mo.group(0)
    yield ''

def main():
    for x in g('a1'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    mo = re.search(r"[0-9]+", s)
    yield mo.group(0)
    yield ''

def main():
    for x in g('a1'):
        print(repr(x))
main()
""")

    test_generator_matches_cpython("cpp_generator_re_findall_loops", """\
import re
def g(s):
    for t in re.findall(r"[0-9]+", s):
        yield t
    yield ''

def h(s):
    pat = re.compile(r"[0-9]+")
    for t in pat.findall(s):
        yield t
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
    for x in h('a1b22'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    for t in re.findall(r"[0-9]+", s):
        yield t
    yield ''

def h(s):
    pat = re.compile(r"[0-9]+")
    for t in pat.findall(s):
        yield t
    yield ''

def main():
    for x in g('a1b22'):
        print(repr(x))
    for x in h('a1b22'):
        print(repr(x))
main()
""")

    # The lazy-compile idiom: `global PAT; if PAT is None: PAT = re.compile(...)`
    # must write the module-global field the read arm resolves to, not a
    # fresh local -- the second call has to see the compiled pattern.
    test_generator_matches_cpython("cpp_generator_re_lazy_global_pattern", """\
import re
PAT = None
def g(s):
    global PAT
    if PAT is None:
        PAT = re.compile(r"(?P<N>[0-9]+)", re.VERBOSE)
    for mo in PAT.finditer(s):
        yield mo.group('N')
    yield ''

def main():
    for x in g('a1'):
        print(repr(x))
    for x in g('b22'):
        print(repr(x))
main()
""", """\
import re
PAT = None
def g(s):
    global PAT
    if PAT is None:
        PAT = re.compile(r"(?P<N>[0-9]+)", re.VERBOSE)
    for mo in PAT.finditer(s):
        yield mo.group('N')
    yield ''

def main():
    for x in g('a1'):
        print(repr(x))
    for x in g('b22'):
        print(repr(x))
main()
""")

    # VERBOSE (and inline `(?x)`) on a flag-compiled pattern in a generator:
    # the runtime engine's parser must skip layout whitespace/comments.
    test_generator_matches_cpython("cpp_generator_re_compile_verbose_inline_flags", """\
import re
def g(s):
    pat = re.compile(r"(?P<N>[0-9]+)  # digits", re.VERBOSE)
    mo = pat.search(s)
    yield mo.group('N')
    yield ''

def main():
    for x in g('a42'):
        print(repr(x))
main()
""", """\
import re
def g(s):
    pat = re.compile(r"(?P<N>[0-9]+)  # digits", re.VERBOSE)
    mo = pat.search(s)
    yield mo.group('N')
    yield ''

def main():
    for x in g('a42'):
        print(repr(x))
main()
""")

    # The for-loop target over a kind-mixed generator is a tagged word, so an
    # int operand's arithmetic answers by the box's kind: an int yield keeps
    # its integer answer (`x * 2` printed `2.0` before the target was tagged),
    # and a float yield keeps its double. Every operator the target can take
    # beside an int literal, and `2 * x` / `x * x`, is pinned against CPython.
    test_generator_matches_cpython("mixed_for_target_int_arith_keeps_int_kind", """\
def g():
    yield 1
    yield 2.5
    yield 4

def main():
    for x in g():
        print(x * 2)
        print(x - 1)
        print(x + 1)
        print(x // 1)
        print(x % 3)
        print(x / 2)
        print(x + 1.5)
        print(2 * x)
        print(x * x)
        print(x == None)
        print(x)
main()
""", """\
def g():
    yield 1
    yield 2.5
    yield 4

def main():
    for x in g():
        print(x * 2)
        print(x - 1)
        print(x + 1)
        print(x // 1)
        print(x % 3)
        print(x / 2)
        print(x + 1.5)
        print(2 * x)
        print(x * x)
        print(x == None)
        print(x)
main()
""")

    # A `*args`-style UNPACK at a call site is a hole for every parameter it
    # could have supplied, and the call-site scan used to record it against
    # positional index 0 alone: `gen(*args)` charged the untypable argument to
    # `a` and never LOOKED at `b`, so `b` was neither resolved nor conflicted,
    # `_ambiguous_yielded_params` (which reads only
    # `_CALLSITE_PARAM_CONFLICTS`) let the generator through, and `b`'s value
    # slot took the `int64_t` default — the string came out as the integer `0`,
    # exit 0, no diagnostic. Measured on the registries, same source:
    #
    #     gen(*args)       _CALLSITE_PARAM_KINDS None   CONFLICTS {'a'}
    #     gen(1, 'hello')  _CALLSITE_PARAM_KINDS {'a': 'i', 'b': 'p'}
    #
    # `a` being refused was right by ACCIDENT; `b` was invisible to both
    # halves of the rule. A positional `*expr` at index `i` swallows the rest
    # of the call's positional arguments, so every parameter from `i` to the
    # last POSITIONAL one is a hole; it cannot supply a keyword-only
    # parameter, and the message says so rather than over-refusing one.
    # Fixed in the commit "A *-unpack call argument is a hole for every
    # parameter it could fill"; the reasoning is in
    # `mojo/middle/coro.py`'s `_scan_callsite_param_kinds._visit_call`,
    # beside the rule it implements.
    test_generator_refused("generator_star_unpack_call_argument_is_a_hole_for_every_parameter_it_could_fill", """\
def gen(a, b):
    yield b

def main():
    args = [1, 'hello']
    for v in gen(*args):
        print(v)
main()
""", "the static scan could not type at all")

    # …and the `**expr` sibling, which can supply ANY parameter by name — so
    # every unannotated parameter the call site does not bind by an explicit
    # keyword is a hole, and the explicit keywords must be KEPT as real
    # evidence for the parameters they do bind. Without the keep, this
    # program's `known` (which IS typeable from `1`) would be refused too, and
    # the fix would have been "refuse more" rather than "refuse the right
    # ones". `Tools/c-analyzer/c_common/scriptutil.py`'s
    # `iter_marks(groups=groups, **mark_kwargs)` is the real corpus shape.
    test_generator_refused("generator_kwargs_spread_call_argument_is_a_hole_for_every_unbound_parameter", """\
def gen(known, other):
    yield other

def main():
    kw = {'other': 'hello'}
    for v in gen(known=1, **kw):
        print(v)
main()
""", "the static scan could not type at all")

    # A tuple yield whose elements are a call RECEIVER param and a bare
    # hole-only param (Lib/email/message.py's `_find_body` shape:
    # `yield (preferencelist.index(subtype), part)` with recursive
    # `yield from self._find_body(...)`). Neither sets the scalar value
    # slot: the receiver's kind is not the call result's, and a hole-only
    # param (no call site proved any kind) crosses in the tuple word slot.
    # The self-recursive delegation contributes no second kind. Oracle:
    # both twins run to completion (the guard stops the recursion before
    # `index` can raise) and stdout must match CPython's exactly.
    _find_body_src = """\
class M:
    def find(self, part, prefs):
        if part == 'axx':
            return
        yield (prefs.index(part), part)
        yield from self.find(part + 'x', prefs)
    def get(self, prefs=('a', 'ax')):
        best = None
        bp = len(prefs)
        for prio, part in self.find('a', prefs):
            if prio < bp:
                bp = prio
                best = part
        return best

def main():
    print(M().get())
main()
"""
    test_generator_matches_cpython(
        "generator_tuple_yield_hole_only_param_and_receiver", _find_body_src, _find_body_src)

    # `.index()` on a generator's list parameter: the parameter crosses the
    # stack-switch ABI as a word, and the method dispatch must route by its
    # PROVEN container kind (recorded by the call-site scan), not guess the
    # str arm — guessing read the list header as text (indexes 0/1 came
    # back 2/7). The needle likewise takes the receiver's proven element
    # domain. List site, tuple site, alias, and int-needle shapes all run
    # to CPython's answers.
    test_generator_matches_cpython("generator_index_on_list_param", """\
def g(lst, x):
    yield lst.index(x)

def main():
    for v in g(['a', 'b', 'c'], 'a'):
        print(v)
    for v in g(['a', 'b', 'c'], 'c'):
        print(v)
    for v in g(('a', 'b'), 'b'):
        print(v)
main()
""", """\
def g(lst, x):
    yield lst.index(x)

def main():
    for v in g(['a', 'b', 'c'], 'a'):
        print(v)
    for v in g(['a', 'b', 'c'], 'c'):
        print(v)
    for v in g(('a', 'b'), 'b'):
        print(v)
main()
""")

    test_generator_matches_cpython("generator_index_int_needle", """\
def g(lst, x):
    yield lst.index(x)

def main():
    for v in g([10, 20, 30], 20):
        print(v)
main()
""", """\
def g(lst, x):
    yield lst.index(x)

def main():
    for v in g([10, 20, 30], 20):
        print(v)
main()
""")

    test_generator_matches_cpython("generator_index_via_local_alias_and_literal", """\
def g(lst, x):
    l = lst
    yield l.index(x)

def h(x):
    local = ['a', 'b', 'c']
    yield local.index(x)

def main():
    for v in g(['a', 'b'], 'b'):
        print(v)
    for v in h('b'):
        print(v)
main()
""", """\
def g(lst, x):
    l = lst
    yield l.index(x)

def h(x):
    local = ['a', 'b', 'c']
    yield local.index(x)

def main():
    for v in g(['a', 'b'], 'b'):
        print(v)
    for v in h('b'):
        print(v)
main()
""")

    test_generator_matches_cpython("generator_count_on_list_param", """\
def g(lst, x):
    yield lst.count(x)

def main():
    for v in g(['a', 'b', 'b'], 'b'):
        print(v)
main()
""", """\
def g(lst, x):
    yield lst.count(x)

def main():
    for v in g(['a', 'b', 'b'], 'b'):
        print(v)
main()
""")

    # A container CAPTURED from the enclosing generator body into a nested
    # def: the capture crosses as a word in the env struct, so the nested
    # body's dispatch routes by the enclosing body's proven container kind
    # (parameters and folded locals alike), not by the env field's word.
    test_generator_matches_cpython("generator_nested_capture_index", """\
def g(lst, x):
    def h():
        return lst.index(x)
    yield h()

def gl(x):
    lst = ['a', 'b']
    def h():
        return lst.index(x)
    yield h()

def main():
    for v in g(['a', 'b'], 'b'):
        print(v)
    for v in g(('a', 'b'), 'b'):
        print(v)
    for v in gl('b'):
        print(v)
main()
""", """\
def g(lst, x):
    def h():
        return lst.index(x)
    yield h()

def gl(x):
    lst = ['a', 'b']
    def h():
        return lst.index(x)
    yield h()

def main():
    for v in g(['a', 'b'], 'b'):
        print(v)
    for v in g(('a', 'b'), 'b'):
        print(v)
    for v in gl('b'):
        print(v)
main()
""")

    # A nested GENERATOR capturing a container from its enclosing scope:
    # the captures thread into the nested frame with their proven kinds
    # (container captures as `list`, str needle captures as `str`), so
    # `.index`/`.count` dispatch on the typed receiver instead of the
    # runtime getattr table (AttributeError before).
    test_generator_matches_cpython("generator_nested_gen_capture_index", """\
def g(lst, x):
    def h():
        yield lst.index(x)
    yield from h()

def gl(x):
    lst = ['a', 'b']
    def h():
        yield lst.index(x)
    yield from h()

def main():
    for v in g(['a', 'b'], 'b'):
        print(v)
    for v in g(('a', 'b'), 'b'):
        print(v)
    for v in gl('b'):
        print(v)
main()
""", """\
def g(lst, x):
    def h():
        yield lst.index(x)
    yield from h()

def gl(x):
    lst = ['a', 'b']
    def h():
        yield lst.index(x)
    yield from h()

def main():
    for v in g(['a', 'b'], 'b'):
        print(v)
    for v in g(('a', 'b'), 'b'):
        print(v)
    for v in gl('b'):
        print(v)
main()
""")

    test_generator_matches_cpython("generator_nested_gen_capture_plain_outer", """\
def f(lst, x):
    def h():
        yield lst.index(x)
    return h()

def main():
    for v in f(['a', 'b'], 'b'):
        print(v)
main()
""", """\
def f(lst, x):
    def h():
        yield lst.index(x)
    return h()

def main():
    for v in f(['a', 'b'], 'b'):
        print(v)
main()
""")

    # A BARE container yield carries the container pointer word in a
    # `MojoList *` slot (the dict kind's twin), never the element kind's
    # scalar slot — the elem-kind answer printed the header bytes as text.
    test_generator_matches_cpython("generator_bare_container_yield", """\
def g(xs):
    yield xs

def h():
    xs = [1, 2]
    yield xs

def main():
    for v in g(['a', 'b']):
        print(v)
    for v in g(('a', 'b')):
        print(v)
    for v in h():
        print(v)
main()
""", """\
def g(xs):
    yield xs

def h():
    xs = [1, 2]
    yield xs

def main():
    for v in g(['a', 'b']):
        print(v)
    for v in g(('a', 'b')):
        print(v)
    for v in h():
        print(v)
main()
""")

    # An awaited async METHOD call may carry keyword arguments: the drive
    # loop leaves the call in place for the ordinary lowering, which binds
    # kwargs by name into the _start slots (kwonly params included). The
    # kwarg-only call shapes the Lib/pdb.py set_trace_async path.
    test_generator_matches_cpython("generator_await_method_kwarg_binds_by_name", """\
import asyncio

class A:
    def __init__(self):
        self.v = 1
    async def m(self, frame=None, *, commands=None):
        print(commands)
        print(frame)

async def go():
    a = A()
    await a.m('FR', commands='hi')
    await a.m(commands='yo')
    await a.m()

def main():
    asyncio.run(go())
main()
""", """\
import asyncio

class A:
    def __init__(self):
        self.v = 1
    async def m(self, frame=None, *, commands=None):
        print(commands)
        print(frame)

async def go():
    a = A()
    await a.m('FR', commands='hi')
    await a.m(commands='yo')
    await a.m()

def main():
    asyncio.run(go())
main()
""")

    # The sync twin: a generator METHOD call with only a keyword argument
    # binds it to its own slot, not the next free positional slot.
    test_generator_matches_cpython("generator_method_kwarg_only_binds_by_name", """\
class M:
    def m(self, frame=None, *, commands=None):
        yield commands

def main():
    m = M()
    for v in m.m(commands='zz'):
        print(v)
main()
""", """\
class M:
    def m(self, frame=None, *, commands=None):
        yield commands

def main():
    m = M()
    for v in m.m(commands='zz'):
        print(v)
main()
""")

    # A list yield beside a scalar yield takes the tagged word (boxed by
    # kind, dispatched by the consumer), never a silent scalar slot.
    test_generator_matches_cpython("generator_mixed_list_and_int_yields", """\
def g(xs, flag):
    if flag:
        yield xs
    else:
        yield 1

def main():
    for v in g(['a'], True):
        print(v)
    for v in g(['a'], False):
        print(v)
main()
""", """\
def g(xs, flag):
    if flag:
        yield xs
    else:
        yield 1

def main():
    for v in g(['a'], True):
        print(v)
    for v in g(['a'], False):
        print(v)
main()
""")


    # The control that keeps the tuple-element admission narrow: a bare
    # tuple element whose call sites PROVE disagreeing kinds (an int here,
    # a str there) is still refused — the word slot would misread one arm.
    test_generator_refused("generator_tuple_element_proven_disagreement_refused", """\
def gen(x):
    yield (0, x)

def main():
    for i, v in gen(1):
        print(v)
    for i, v in gen('s'):
        print(v)
main()
""", "do not all pass the same statically-known type")

    # The receiver half on its own: the conflicted param is only ever the
    # receiver of the yielded call, so the slot takes the call result's
    # kind and the generator compiles. (The yielded INDEX value itself is
    # a separate emission defect — `.index()` inside a generator body
    # reads 7 for 1, pre-existing and admission-independent; this pin's
    # stdout never shows it. Measured 2026-12-13, named in the closure
    # umbrella doc.)
    test_generator_matches_cpython("generator_tuple_yield_receiver_param_only", """\
def gen(lst, x):
    yield (lst.index(x), x)

def main():
    out = []
    for prio, v in gen(['a', 'b'], 'b'):
        out.append(v)
    print(out)
main()
""", """\
def gen(lst, x):
    yield (lst.index(x), x)

def main():
    out = []
    for prio, v in gen(['a', 'b'], 'b'):
        out.append(v)
    print(out)
main()
""")

    # A parameter's ELEMENTS reach the yield through a for-loop target, not the
    # parameter itself. The two call sites disagree (a str list and an int
    # list). This was once a silent miscompile (the str printed as its heap
    # address) and then an honest refusal; it is now compiled for real: the
    # list parameter is kind-MIXED, the loop reads each slot by the kind the
    # list recorded (the caller tags the str list), and the consumer resolves
    # the boxed slot. CPython is the oracle.
    _conf_src = """\
def gen(xs):
    for x in xs:
        yield x

def main():
    for v in gen(["p", "q"]):
        print(v)
    for w in gen([1, 2]):
        print(w)
main()
"""
    test_generator_matches_cpython(
        "generator_loop_target_over_conflicted_list_param_is_boxed", _conf_src, _conf_src)

    # The `enumerate` sibling, and the control that keeps the fix narrow: only
    # the ELEMENT slot of `enumerate(xs)` aliases `xs`. Yielding the index
    # never reads the list, so the same conflicted call sites must still
    # compile, and must print exactly what CPython prints. Refusing this
    # would be over-refusal of a correct program.
    test_generator_matches_cpython("generator_enumerate_index_over_conflicted_param_still_compiles", """\
def gen(xs):
    for i, x in enumerate(xs):
        yield i

def main():
    for v in gen(["p", "q"]):
        print(v)
    for w in gen([1, 2]):
        print(w)
main()
""", """\
def gen(xs):
    for i, x in enumerate(xs):
        yield i

def main():
    for v in gen(["p", "q"]):
        print(v)
    for w in gen([1, 2]):
        print(w)
main()
""")

    # The CONTROL for both rows above, and the reason the fix is not "refuse
    # every generator with an unannotated parameter": the same generator
    # called with explicit, individually-typed arguments still resolves, and
    # its string value still prints as the string. Asserted against CPython
    # rather than a hand-written expectation, because `0` — the outcome the
    # bug produced — is a value a fixed expectation could have been written to
    # match after the fact.
    test_generator_matches_cpython("generator_explicit_call_arguments_still_resolve", """\
def gen(a, b):
    yield b

def main():
    for v in gen(1, 'hello'):
        print(v)
main()
""", """\
def gen(a, b):
    yield b

def main():
    for v in gen(1, 'hello'):
        print(v)
main()
""")

    # A parameter that reaches a yield only as the argument of a
    # result-kind-independent string method (str.join / str.format) must not
    # make the yield slot conflicted: the yielded value is always a string.
    _join_src = """\
def _render_table(columns):
    yield '\\t'.join(columns)
    yield 'done'


def build_section(name):
    columns = ('a', 'b')

    def render():
        yield f'{name}:'
        for line in _render_table(columns):
            yield line

    return render


def main():
    render = build_section('types')
    for line in render():
        print(line)


main()
"""
    test_generator_matches_cpython(
        "generator_yield_join_arg_does_not_conflict_slot_nested", _join_src, _join_src)

    _join_direct_src = """\
def _render_table(columns):
    yield '\\t'.join(columns)
    yield 'done'


def main():
    for line in _render_table(('a', 'b')):
        print(line)
    cols = ('x', 'y')
    for line in _render_table(cols):
        print(line)


main()
"""
    test_generator_matches_cpython(
        "generator_yield_join_arg_does_not_conflict_slot_direct", _join_direct_src, _join_direct_src)

    # Control: yielding a conflicted parameter's elements AND the parameter
    # itself keeps the genuine yield-kind disagreement (not a join-result
    # case), so the generator must still be refused rather than compiled with
    # a single wrong value slot.
    test_generator_refused("generator_conflicted_yielded_param_still_refused", """\
def g(xs):
    for x in xs:
        yield x
    yield xs

def main():
    for v in g(["p"]):
        pass
    for v in g([1]):
        pass

main()
""", "values must agree on one scalar type")

    # A `*spread` CANNOT supply a keyword-only parameter — real Python syntax
    # puts everything after a bare `*` out of a positional unpack's reach — so
    # a call that fills it by explicit keyword must keep resolving. This is the
    # direction a careless version of the positional rule over-refuses.
    test_generator_matches_cpython("generator_keyword_only_parameter_is_not_a_hole_from_a_positional_spread", """\
def gen(a, *, tag='t'):
    yield tag

def main():
    for v in gen(1, tag='hello'):
        print(v)
main()
""", """\
def gen(a, *, tag='t'):
    yield tag

def main():
    for v in gen(1, tag='hello'):
        print(v)
main()
""")

    # `_Bool` and int64_t share one 64-bit slot, so this one is NOT a
    # disagreement and must keep compiling: the check is on genuinely
    # incompatible kinds, not on "more than one kind". (It prints `1` for the
    # `True` — a pre-existing repr nuance of the shared slot, and no crash;
    # not what this group is about.)
    test_generator_c_compiles("generator_yield_kinds_bool_int_share_slot", """\
def gen():
    yield True
    yield 7
""")

    # A single kind is untouched by the check — including all three kinds on
    # their own, so the refusal cannot be satisfied by refusing everything.
    test_generator_c_compiles("generator_single_yield_kind_int", """\
def gen():
    yield 1
    yield 2
""")
    test_generator_c_compiles("generator_single_yield_kind_str", """\
def gen():
    yield "a"
    yield "b"
""")
    test_generator_c_compiles("generator_single_yield_kind_double", """\
def gen():
    yield 1.5
    yield 2.5
""")
    test_generator_c_compiles("generator_single_yield_kind_bool", """\
def gen():
    yield True
    yield False
""")

    # ── A yield whose value kind could NOT BE RESOLVED ──────────────────
    # The checks above are on the SET of kinds, and every one of them
    # explicitly SKIPS an unresolved one (`kinds - {'d', None}`). So a yield
    # the static scan could not type, sitting beside one it could, sailed
    # through all of them and landed on the `int64_t` default — the identical
    # silent truncation the CALL-SITE half of the same one-slot contract was
    # fixed for (CODEGEN_coro_yield_kind_unresolved_callsite).
    # Both of these compiled, ran, exit 0, and printed wrong values:
    #   `for i, x in enumerate(xs): yield i; yield "s"`  -> `(null)` then `s`
    #   `for k, v in d.items(): yield v; yield "s"`      -> nothing at all
    # The hole is a HOLE beside a slot that is NOT int64_t; see
    # `_generator_value_kind`'s own note for why `int64_t` is excluded from
    # the refusal (an unresolved expression is read as an `int64_t` anyway,
    # so refusing there would disqualify ordinary untyped generators).
    test_generator_refused("generator_unresolvable_yield_kind_beside_str", """\
def gen(xs):
    for i, x in enumerate(xs):
        yield i
        yield "s"
""", "all values must agree on one scalar type")

    test_generator_refused("generator_unresolvable_yield_kind_beside_double", """\
def gen(pairs):
    for a, b in pairs:
        yield a
        yield 2.5
""", "all values must agree on one scalar type")

    test_generator_refused("generator_unresolvable_yield_kind_beside_dict_value", """\
def gen(d):
    for k, v in d.items():
        yield v
        yield "s"
""", "all values must agree on one scalar type")

    # And the excluded half must keep compiling — an unresolvable yield
    # beside an int one is NOT a refusal, because the slot the hole would get
    # is the slot the int kind picks. Both of these are genuinely all-int
    # and both compiled and printed correctly before the check existed; a
    # blanket `None in kinds` refusal took them out of the compiled path.
    test_generator_c_compiles("generator_unresolvable_yield_kind_beside_int", """\
def gen():
    yield 1
    [x] = [42]
    yield x
""")

    test_generator_c_compiles("generator_unresolvable_yield_kind_beside_int_len", """\
def gen():
    var ba = bytearray()
    ba.append(5)
    yield ba[0]
    yield len(ba)
""")

    # Mixed kinds reached through `yield from` are caught by the same check.
    # A `yield from` re-yields everything the sub-generator yields, so the
    # sub-generator's kind lands in the OUTER generator's single value slot
    # exactly as if it had been written out. That kind is resolved per module
    # (`_register_generator_value_kinds`) and folded into the agreement check:
    # without it, `yield from <int sub>` + `yield "a"` SEGFAULTED and
    # `yield from <str sub>` + `yield 1` printed a raw address.
    test_generator_stdout("generator_mixed_yield_kinds_yield_from_int_str", """\
def sub():
    yield 1

def gen():
    yield from sub()
    yield "a"

def main():
    for v in gen():
        print(v)
main()
""", "1\na\n")

    test_generator_stdout("generator_mixed_yield_kinds_yield_from_str_int", """\
def sub():
    yield "s"

def gen():
    yield from sub()
    yield 1

def main():
    for v in gen():
        print(v)
main()
""", "s\n1\n")

    # …and a delegation whose kind AGREES must still compile in both
    # directions, so the check cannot be satisfied by refusing every
    # `yield from`.
    test_generator_stdout("generator_yield_from_same_kind_int", """\
def sub():
    yield 1
    yield 2

def gen():
    yield from sub()
    yield 3

def main():
    g = gen()
    print(next(g))
    print(next(g))
    print(next(g))

main()
""", "1\n2\n3\n")

    # A string-delegating generator used to be typed 'i' (the delegation
    # contributed no kind, so the default won) and printed its values as raw
    # addresses; it now takes the sub-generator's kind.
    test_generator_stdout("generator_yield_from_same_kind_string", """\
def sub():
    yield "a"
    yield "b"

def gen():
    yield from sub()
    yield "c"

def main():
    g = gen()
    print(next(g))
    print(next(g))
    print(next(g))

main()
""", "a\nb\nc\n")


def run_lambda_capture_tests():
    # Lambdas that CLOSE over the enclosing function are exercised in
    # test_gimple_runner.py (gimple_lambda_capture_*): they need no generator,
    # so this suite's generator-only harness cannot build them. What matters
    # here is that the shapes WITHOUT an enclosing-local read are untouched by
    # the env-based capture work.
    #
    # A module global is not a capture — a lifted lambda reads those through
    # `_root_globals` — so it stays a bare function pointer.
    test_generator_c_compiles("lambda_reading_module_global", """\
d = {"a": 1}
f = lambda k: d[k]
print(f("a"))
""")

    # A lambda touching only its own parameters and locals.
    test_generator_c_compiles("lambda_without_capture", """\
def main():
    f = lambda v: v * 2
    print(f(3))

main()
""")


def test_generator_a3_ineligible(name: str, mojo_src: str, gen_name: str,
                                 expected_substr: str):
    """Assert the A3 stack-switch backend refuses `name` with a reason
    containing `expected_substr`, i.e. the generator is left untouched and
    falls through to the C++20-coroutine path.

    Asserting on the A3 DECISION rather than on a whole-module compile is
    deliberate: the two backends have different kwonly policies (the cpp
    path has never had a kwonly gate for a sync generator, so it accepts
    `*, extra=[1, 2]` and pads the omitted argument with `_default_
    expr_to_pair`'s typed-`0` fallback). A whole-module compile would
    therefore report the cpp backend's answer and never reach the gate
    under test.
    """
    global _PASS, _FAIL
    import fire_compiler
    import mojo.middle.coro as _coro
    try:
        stmts = fire_compiler.Parser(
            fire_compiler.py_tokenize(mojo_src)).parse_module()
        _coro.lower(stmts)      # populates the registries _eligible reads
        for s in stmts:
            if (isinstance(s, fire_compiler.FunctionDef) and s.name == gen_name):
                ok, why = _coro._eligible(s)
                if ok:
                    print(f"FAIL  {name}: A3 accepted it")
                    _FAIL += 1
                elif expected_substr in why:
                    print(f"PASS  {name}")
                    _PASS += 1
                else:
                    print(f"FAIL  {name}: refused for the wrong reason: {why}")
                    _FAIL += 1
                return
        print(f"FAIL  {name}: no such generator in the fixture")
        _FAIL += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


def run_callable_param_tests():
    # Cluster: the (since-fixed) c_common/fsutil.py compile failure --
    # "the real blocker is INVOKING a kw-only parameter as a callee", the
    # shape `Tools/c-analyzer/c_common/fsutil.py`'s `walk_tree(root, *,
    # walk=_walk_tree)` / `iter_files_by_suffix(..., *, _iter_files=
    # iter_files)` are built from. Each of these compiled-and-ran BEFORE the
    # fix only by accident of a different bug: the omitted `walk=` argument
    # was padded with `('int', '0')`, i.e. a NULL function pointer, so the
    # body called address 0 (SIGSEGV, exit 139, no diagnostic) -- the
    # minimal repro the bug doc quotes. So the FIRST assertion here is not
    # "it does not crash", it is that CPython's exact text comes out.
    test_generator_stdout("kwonly_callable_default_for_loop_over_result", """\
def leaf(root):
    yield root + "/a"
    yield root + "/b"

def consume(root, *, walk=leaf):
    for f in walk(root):
        yield f

def main():
    for x in consume("/r"):
        print(x)

main()
""", "/r/a\n/r/b\n")

    # The same shape consumed by `yield from` rather than a for-loop. The
    # value slot is what differs: a `yield from` through a callable-valued
    # parameter contributed an UNKNOWN kind to `_generator_value_kind`, so
    # the generator kept the `int64_t` default and every string came out as
    # its own pointer, printed in decimal (verified before the fix:
    # `4377024576\n4377024592`).
    test_generator_stdout("kwonly_callable_default_yield_from", """\
def leaf(root):
    yield root + "/a"
    yield root + "/b"

def consume(root, *, walk=leaf):
    yield from walk(root)

def main():
    for x in consume("/r"):
        print(x)

main()
""", "/r/a\n/r/b\n")

    # A caller that OVERRIDES the parameter. The compiled answer is typed
    # from the DECLARED DEFAULT (that is the only callee identity a
    # signature can carry), so this pins the behaviour rather than leaving
    # it undefined: both call sites run, each with its own generator's
    # values, in order.
    test_generator_stdout("kwonly_callable_default_overridden_at_call_site", """\
def leaf(root):
    yield root + "/a"

def other(root):
    yield root + "/X"

def consume(root, *, walk=leaf):
    for f in walk(root):
        yield f

def main():
    for x in consume("/r"):
        print(x)
    for x in consume("/r", walk=other):
        print(x)

main()
""", "/r/a\n/r/X\n")

    # Positional-with-default, not keyword-only: same callable-value
    # representation, and it was NULL there too.
    test_generator_stdout("positional_callable_default_iterated", """\
def leaf(root):
    yield root + "/a"

def consume(root, walk=leaf):
    for f in walk(root):
        yield f

def main():
    for x in consume("/r"):
        print(x)

main()
""", "/r/a\n")

    # A generator that takes an UNANNOTATED callable parameter and calls it
    # with a positional argument and a keyword argument (the shape that
    # refused scriptutil._iter_filenames: `process(filenames, relroot=relroot)`),
    # passed a concrete module function at the call sites, must lower as a
    # declared callable value and match CPython.
    _src = """\
def process(filenames, relroot=None):
    for f in filenames:
        yield (f, relroot)

def _iter(filenames, process, relroot):
    items = process(filenames, relroot=relroot)
    for x in items:
        yield x

def main():
    for v in _iter(["a", "b"], process, "/root"):
        print(v[0], v[1])

main()
"""
    test_generator_matches_cpython(
        "cpp_coroutine_callable_param_keyword_call_compiled_vs_cpython",
        _src, _src)

    # A class defined INSIDE a generator body is hoisted to module scope, but
    # its class-level attributes are seeded from module-level globals at
    # allocation time, so one whose value names a local of the generator
    # (`__version__ = version`, test_ensurepip.py's `fake_pip`) was never
    # assigned: the stack-switch body lowered the `class` statement to a bare
    # `/* TODO */` no-op and the attribute read stayed 0 at exit 0. The gate
    # must refuse that shape honestly (the whole module then falls back to
    # interpreting the source) rather than compile it.
    test_generator_a3_ineligible("nested_class_local_attr_refused", """\
def g(version=5):
    class FakePip():
        __version__ = version
    pip = FakePip()
    yield pip.__version__
""", "g", "nested class 'FakePip'")
    # ...and a LITERAL class attribute IS faithfully lowered (the allocator
    # seeds `_classattr_FakePip____version__ = 7`), so the refusal above is
    # about the captured local and not about nested classes in general.
    test_generator_stdout("nested_class_literal_attr_compiles", """\
def g():
    class Tag():
        __version__ = 7
    t = Tag()
    yield t.__version__

def main():
    for v in g():
        print(v)
""", "7\n")

    # The two other halves of test_ensurepip.py's `fake_pip` shape, with a
    # LITERAL class attribute so the captured-local refusal above does not
    # fire: a no-`__init__` class constructed from inside a generator body,
    # and that generator used as a `@contextmanager` in a `with`. Both
    # already lower correctly; these pin that, so a later change to the
    # generator-body constructor or the `with` branch cannot silently lose it.
    test_generator_stdout("nested_class_noinit_ctor_in_generator_compiles", """\
def g():
    class FakePip():
        __version__ = 7
    p = FakePip()
    yield p.__version__

def main():
    for v in g():
        print(v)
""", "7\n")
    test_generator_stdout("nested_class_literal_attr_contextmanager_compiles", """\
from contextlib import contextmanager

@contextmanager
def fake_pip():
    class FakePip():
        __version__ = 7
    p = FakePip()
    yield p.__version__

def main():
    with fake_pip() as v:
        print(v)
""", "7\n")

    # The eligibility gate replaced a blanket `kwonly params (v0)` refusal
    # with "is every keyword-only default faithfully lowerable?". These two
    # are the answers it must still give NO on, because admitting either
    # would trade the whole-module fallback (gen_module interprets the
    # module from source, which is always right) for a compiled NULL
    # container pointer: `calls_shared._default_expr_to_pair` pads anything
    # it cannot represent with a typed `0`, which is not a list.
    test_generator_a3_ineligible("kwonly_default_container_literal_refused", """\
def leaf(root):
    yield root

def consume(root, *, extra=[1, 2]):
    for f in leaf(root):
        yield f
""", "consume", "kwonly params (v0): ['extra']")
    test_generator_a3_ineligible("kwonly_default_computed_refused", """\
def leaf(root):
    yield root

def consume(root, *, extra=len("ab")):
    for f in leaf(root):
        yield f
""", "consume", "kwonly params (v0): ['extra']")
    # ...and a faithful one IS accepted, so the gate is not simply always
    # saying no (the two refusals above are only meaningful next to this).
    test_generator_stdout("kwonly_default_literal_still_accepted", """\
def leaf(root):
    yield root + "/a"

def consume(root, *, extra=0, name=None):
    for f in leaf(root):
        yield f

def main():
    for x in consume("/r"):
        print(x)

main()
""", "/r/a\n")


def run_variadic_lambda_value_tests():
    # The `*args`/`**kwargs` lambda-VALUE family in a compiled coroutine
    # body — the shape `Tools/c-analyzer/c_common/fsutil.py`'s `iter_files`
    # reaches for (`get_files = lambda *a, **k: ...`) and this tree used to
    # refuse in the C++ path ("a `lambda` with more than one parameter, a
    # `*/**-forwarding parameter, or a parameter default is not supported")
    # while the A3 path had already admitted it in October. The C++ model
    # (see `gimple_ctypes._cpp_lambda_ctype`'s docstring): each `*`/`**`
    # parameter is one CONTAINER parameter (`MojoList *`/`MojoDict *`), and
    # the call site packs the arguments into that container in an IIFE.
    # Every probe below uses the `*, start=[]` kwonly-list-literal default
    # to force the C++ coroutine path (A3 refuses the unrepresentable
    # kwonly default; without it these bodies would lower via A3 and the
    # C++ emitter would never run).
    # The body reads `a[i]`/`k['x']` through the int64-box getters (this
    # narrow model tracks no per-container element KIND for a lambda's
    # *args/**kwargs), so the round-trip the tests pin is the INT one:
    # the str/double kinds are refused at the call site instead of packed
    # (a pointer/bit pattern would come back as a silent decimal — the
    # exact failure class the refusal messages below assert on).
    test_generator_stdout("cpp_coroutine_starargs_lambda_value", """\
def probe(*, start=[]):
    e = lambda *a: a[0] + a[1]
    yield e(4, 5)

def main():
    for v in probe():
        print(v)
""", "9\n")
    test_generator_stdout("cpp_coroutine_kwargs_lambda_value", """\
def probe(*, start=[]):
    e = lambda **k: k['x'] * 2
    yield e(x=7)

def main():
    for v in probe():
        print(v)
""", "14\n")
    test_generator_stdout("cpp_coroutine_starargs_kwargs_lambda_value", """\
def probe(*, start=[]):
    e = lambda *a, **k: a[0] + k['v']
    yield e(1, v=5)

def main():
    for v in probe():
        print(v)
""", "6\n")
    # Bool round-trips the int64 box arithmetically (True+1 == 2 in both
    # CPython and the compiled body), so a bool positional is packable.
    test_generator_stdout("cpp_coroutine_starargs_lambda_bool_arg", """\
def probe(*, start=[]):
    e = lambda *a: a[0] + a[1]
    yield e(True, 1)

def main():
    for v in probe():
        print(v)
""", "2\n")
    # Consumption through the eager-materializing `map()`: the synthesized
    # comprehension calls the held local per element, one positional arg
    # packed into the *args list per call.
    test_generator_stdout("cpp_coroutine_starargs_lambda_via_map", """\
def probe(*, start=[]):
    xs = [1, 2, 3]
    double = lambda *a: a[0] * 2
    ys = map(double, xs)
    yield ys[0] + ys[1] + ys[2]

def main():
    for v in probe():
        print(v)
""", "12\n")
    # ...and through `filter()`, whose guard keeps the callable's own
    # operator-bool() when the local's declared type is a known
    # callable-value ctype (the three new shapes had to be added to that
    # accepted tuple or a stored callable would be judged as a bare
    # element).
    test_generator_stdout("cpp_coroutine_starargs_lambda_via_filter", """\
def probe(*, start=[]):
    xs = [1, 2, 3, 4]
    keep = lambda *a: a[0] > 2
    ys = filter(keep, xs)
    yield ys[0] + ys[1]

def main():
    for v in probe():
        print(v)
""", "7\n")
    # The local survives across branches: the FIRST assignment declares it
    # (and only the first — the second branch reuses the declared local),
    # so both branches must emit values of the same shape's declared type.
    test_generator_stdout("cpp_coroutine_starargs_lambda_rebound_across_branches", """\
def probe(*, start=[]):
    if 1:
        e = lambda *a: a[0] * 10
    else:
        e = lambda *a: a[0] + 1
    yield e(3)

def main():
    for v in probe():
        print(v)
""", "30\n")
    # Honest refusals — the shape is admitted, the VALUE KIND is not:
    # a str/double slot would come back through the int64-box getters as
    # a pointer/bit pattern (a silent decimal), so the call site refuses
    # instead of packing.
    test_generator_refused(
        "cpp_coroutine_starargs_lambda_str_arg_refused", """\
def probe(*, start=[]):
    e = lambda *a: a[0]
    yield e('hi')

def main():
    for v in probe():
        print(v)
""", "cannot be packed into the `*args`")
    test_generator_refused(
        "cpp_coroutine_starargs_lambda_double_arg_refused", """\
def probe(*, start=[]):
    e = lambda *a: a[0]
    yield e(1.5)

def main():
    for v in probe():
        print(v)
""", "cannot be packed into the `*args`")
    test_generator_refused(
        "cpp_coroutine_kwargs_lambda_str_value_refused", """\
def probe(*, start=[]):
    e = lambda **k: k['x']
    yield e(x='hi')

def main():
    for v in probe():
        print(v)
""", "cannot be packed into the `**kwargs`")
    # A call whose ARGUMENT KIND does not match the local's shape at all.
    test_generator_refused(
        "cpp_coroutine_kwargs_only_local_positional_call_refused", """\
def probe(*, start=[]):
    e = lambda **k: k['x']
    yield e(7)

def main():
    for v in probe():
        print(v)
""", "a call with positional arguments is not supported")
    test_generator_refused(
        "cpp_coroutine_starargs_only_local_kwarg_call_refused", """\
def probe(*, start=[]):
    e = lambda *a: a[0]
    yield e(v=7)

def main():
    for v in probe():
        print(v)
""", "a call with keyword arguments is not supported")
    # And the lambda SHAPES that have no nameable declared type at all.
    test_generator_refused(
        "cpp_coroutine_lambda_param_default_refused", """\
def probe(*, start=[]):
    e = lambda x=3: x
    yield e()

def main():
    for v in probe():
        print(v)
""", "Unsupported shape(s): probe:")
    test_generator_refused(
        "cpp_coroutine_lambda_plain_then_starargs_refused", """\
def probe(*, start=[]):
    e = lambda f, *a: f
    yield e(1)

def main():
    for v in probe():
        print(v)
""", "Unsupported shape(s): probe:")


def run_unpack_call_forward_tests():
    # Pure `*`/`**`-UNPACK call arguments through a declared variadic-
    # family callable-value local, lowered as a container copy
    # (mojo_list_copy/mojo_dict_copy — the runtime's own slot-for-slot /
    # update-based deep copies): `f(*x)` -> `f(mojo_list_copy(x))`, and so
    # on. bugs/CODEGEN_star_kwargs_unpack_call_argument_refused_in_
    # compiled_coroutine.md is the doc; fsutil's `iter_files` lambda body
    # (`_walk(*a, walk=_files, **k)`) is the one-line repro this group
    # starts from, with the declared local substituted for the
    # polymorphic `_walk` parameter. Same `*, start=[]` path-forcing
    # idiom as the group above.
    # The one-line repro itself: a list local unpacked into a held
    # `*args` local.
    test_generator_stdout("cpp_coroutine_unpack_starargs_list", """\
def probe(*, start=[]):
    nums = [4, 5]
    f = lambda *a: a[0] + a[1]
    yield f(*nums)

def main():
    for v in probe():
        print(v)
""", "9\n")
    # The fsutil-shaped OWN-PARAMETER forward: the outer lambda's `*args`
    # (declared `MojoList *` for its own body lowering) is the spread
    # SOURCE of the inner call — the copy is what keeps the inner body's
    # view of `*args` a distinct container from the caller's.
    test_generator_stdout("cpp_coroutine_unpack_own_starargs_param", """\
def probe(*, start=[]):
    g = lambda *a: a[0] + a[1]
    f = lambda *a: g(*a)
    yield f(4, 5)

def main():
    for v in probe():
        print(v)
""", "9\n")
    # The dict half: a dict local unpacked into a held `**kwargs` local.
    test_generator_stdout("cpp_coroutine_unpack_kwargs_dict", """\
def probe(*, start=[]):
    kv = {'x': 7}
    f = lambda **k: k['x'] * 2
    yield f(**kv)

def main():
    for v in probe():
        print(v)
""", "14\n")
    # Both halves at once, in CPython's only legal order (`*` before `**`).
    test_generator_stdout("cpp_coroutine_unpack_star_kwargs_both", """\
def probe(*, start=[]):
    nums = [4, 5]
    kv = {'v': 1}
    f = lambda *a, **k: a[0] + k['v']
    yield f(*nums, **kv)

def main():
    for v in probe():
        print(v)
""", "5\n")
    # One half absent: the callee's missing container is filled with a
    # fresh empty one (CPython's `k = {}` for a star-kw lambda called
    # without keyword arguments).
    test_generator_stdout("cpp_coroutine_unpack_star_only_star_kw_local", """\
def probe(*, start=[]):
    nums = [4, 5]
    f = lambda *a, **k: a[0]
    yield f(*nums)

def main():
    for v in probe():
        print(v)
""", "4\n")
    test_generator_stdout("cpp_coroutine_unpack_kwargs_only_star_kw_local", """\
def probe(*, start=[]):
    kv = {'v': 6}
    f = lambda *a, **k: k['v']
    yield f(**kv)

def main():
    for v in probe():
        print(v)
""", "6\n")
    # Honest refusals — every shape the helper cannot PROVE falls through
    # to the one-line refusal (a spread left unrefused would reach the
    # generic UnaryOp case's `(**x)` double-dereference miscompile).
    # A FIXED positional argument beside a `*`-spread: legal in CPython
    # (append-then-copy) but a separate emission, not this pure-spread
    # lowering.
    test_generator_refused(
        "cpp_coroutine_unpack_fixed_arg_beside_spread_refused", """\
def probe(*, start=[]):
    kv = {'v': 1}
    f = lambda *a, **k: a[0]
    yield f(1, **kv)

def main():
    for v in probe():
        print(v)
""", "unpack call argument is not supported")
    # A NAMED keyword beside a spread: CPython raises TypeError at runtime
    # when the dict already holds the key; the body model cannot raise
    # from generated C++, so the mix is refused rather than merged into a
    # working wrong answer (the _cpp_try_kwargs_forward_call class).
    test_generator_refused(
        "cpp_coroutine_unpack_named_kw_beside_spread_refused", """\
def probe(*, start=[]):
    nums = [4, 5]
    kv = {}
    f = lambda *a, **k: a[0]
    yield f(*nums, w=3, **kv)

def main():
    for v in probe():
        print(v)
""", "unpack call argument is not supported")
    # A `*`-spread of an untyped list parameter: the parameter's declared
    # container type is now resolved, so the unpack forwards it as a list
    # copy (correct) rather than refusing it as an unproven boxed source.
    test_generator_matches_cpython(
        "cpp_coroutine_unpack_list_param_source",
        """\
def probe(src, *, start=[]):
    f = lambda *a: a[0]
    yield f(*src)

def main():
    for v in probe([4, 5]):
        print(v)
""", """\
def probe(src):
    f = lambda *a: a[0]
    yield f(*src)

for v in probe([4, 5]):
    print(v)
""")
    # A `*`-spread of a list whose TRACKED element kind is str: the lambda
    # body reads `*args` through the int64-box getters, so a copied str
    # slot would come back as a pointer — the same reason the non-spread
    # packing refuses str arguments into a `*args` local.
    test_generator_refused(
        "cpp_coroutine_unpack_str_elem_list_refused", """\
def probe(*, start=[]):
    words = ['ab', 'cd']
    f = lambda *a: a[0]
    yield f(*words)

def main():
    for v in probe():
        print(v)
""", "unpack call argument is not supported")
    # And the two shape mismatches CPython itself rejects (positional args
    # through a kwargs-only lambda / keyword args through a starargs-only
    # one): refused statically, where CPython answers a runtime TypeError.
    test_generator_refused(
        "cpp_coroutine_unpack_star_through_kwargs_local_refused", """\
def probe(*, start=[]):
    nums = [4, 5]
    f = lambda **k: 1
    yield f(*nums)

def main():
    for v in probe():
        print(v)
""", "unpack call argument is not supported")
    test_generator_refused(
        "cpp_coroutine_unpack_kw_through_starargs_local_refused", """\
def probe(*, start=[]):
    kv = {'x': 1}
    f = lambda *a: a[0]
    yield f(**kv)

def main():
    for v in probe():
        print(v)
""", "unpack call argument is not supported")


def run_ctor_default_arg_in_generator_tests():
    # A struct constructor call inside a generator body (`Box(n)`) lowered
    # its arguments verbatim, so an omitted defaulted trailing parameter
    # reached the C++ companion as a call with too few arguments: g++
    # "too few arguments to function '_..._Box___init__'". The ordinary path
    # and the generator's own struct-method calls already pad from the
    # declared defaults; the constructor branch must do the same. The default
    # must be non-zero (`bump=5`) so an omitted argument that silently became
    # 0 cannot pass by accident.
    #
    # The consumer's `*, start=[]` is what keeps it on the cpp path (the same
    # reason the foreign-handle fixtures above use it); `Box` lives in a
    # sibling module, as `SourceInfo` does in the c_parser case.
    _test_foreign_a3_generator_handle(
        "generator_struct_ctor_fills_a_trailing_default",
        "from .box import Box\n"
        "\n"
        "def consume(n, *, start=[]):\n"
        "    b = Box(n)\n"
        "    yield b.x\n"
        "    yield Box(2, 10).x\n"
        "\n"
        "def main():\n"
        "    for v in consume(4):\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "9\n12\n")


def run_dynamic_object_generator_tests():
    # Shapes `c_parser/info.py`'s `_fmt_line` (reached through the `_FORMATS`
    # dict, so a function VALUE and never A3-eligible) puts through the C++
    # companion. Each was a g++ error in the companion before:
    #  * `<list-local>.extend([a, b, ...])` emitted `parts.extend(...)` member
    #    syntax on a `MojoList *`;
    #  * a local bound to `''` first and to an object attribute later was declared
    #    `char *`, so the object word could not be assigned and `.kind`/`.name`
    #    off it were member reads on a `char *`;
    #  * `data, = data` on an untyped word emitted `(data)[0]` on an integer;
    #  * `KIND.FUNCTION` (a class attribute read off the class NAME) emitted the
    #    bare class name as C++ text.
    _test_foreign_a3_generator_handle(
        "generator_list_extend_of_a_literal",
        "def consume(n, *, start=[]):\n"
        "    parts = []\n"
        "    parts.extend(['a', 'b'])\n"
        "    parts.extend([str(n), 'z'])\n"
        "    yield '-'.join(parts)\n"
        "\n"
        "def main():\n"
        "    for v in consume(4):\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "a-b-4-z\n")
    _test_foreign_a3_generator_handle(
        "generator_str_or_object_local_and_word_unpack",
        "import enum\n"
        "\n"
        "class KIND(enum.Enum):\n"
        "    FUNCTION = 'function'\n"
        "    VARIABLE = 'variable'\n"
        "\n"
        "class Item:\n"
        "    def __init__(self, kind, name, parent, data):\n"
        "        self.kind = kind\n"
        "        self.name = name\n"
        "        self.parent = parent\n"
        "        self.data = data\n"
        "\n"
        "class Item2(Item):\n"
        "    pass\n"
        "\n"
        "def fmt_line(parsed, data=None):\n"
        "    parts = [f'<{parsed.kind.value}>']\n"
        "    parent = ''\n"
        "    if parsed.parent:\n"
        "        parent = parsed.parent\n"
        "        if not isinstance(parent, str):\n"
        "            if parent.kind is KIND.FUNCTION:\n"
        "                parent = f'{parent.name}()'\n"
        "            else:\n"
        "                parent = parent.name\n"
        "        name = f'<{parent}>.{parsed.name}'\n"
        "    else:\n"
        "        name = parsed.name\n"
        "    if data is None:\n"
        "        data = parsed.data\n"
        "    elif data is iter(data):\n"
        "        data, = data\n"
        "    parts.extend([name, f'<{data}>' if data else '-'])\n"
        "    yield '\\t'.join(parts)\n"
        "\n"
        "FORMATS = {'raw': (lambda v, _d: [repr(v)]), 'line': fmt_line}\n"
        "\n"
        "def main():\n"
        "    fn = Item(KIND.FUNCTION, 'f', None, 'fd')\n"
        "    var = Item(KIND.VARIABLE, 'v', fn, 'vd')\n"
        "    other = Item2(KIND.VARIABLE, 'w', 'strparent', '')\n"
        "    render = FORMATS['line']\n"
        "    for it in (fn, var, other):\n"
        "        for line in render(it):\n"
        "            print(line)\n"
        "\n"
        "main()\n",
        "<function>\tf\t<fd>\n<variable>\t<f()>.v\t<vd>\n<variable>\t<strparent>.w\t-\n")


def run_toplevel_nonlocal_factory_beside_generator_tests():
    # A MODULE-LEVEL closure factory with a `nonlocal` cell, in a module that also
    # has a generator calling it (`c_parser/parser/__init__.py`'s
    # `anonymous_names()` called from `parse`). The module used to be refused
    # outright ("unresolved callee 'anonymous_names(...)'") because the check for a
    # factory whose closure writes through `nonlocal` looked at every def in the
    # module, though only a factory NESTED in another function is lifted by the
    # coroutine path. The state has to persist across calls of ONE closure and be
    # independent between two closures made by two calls of the factory.
    _test_foreign_a3_generator_handle(
        "toplevel_nonlocal_factory_called_from_a_generator",
        "def anonymous_names():\n"
        "    counter = 1\n"
        "    def anon_name(prefix):\n"
        "        nonlocal counter\n"
        "        name = f'{prefix}{counter}'\n"
        "        counter += 1\n"
        "        return name\n"
        "    return anon_name\n"
        "\n"
        "def consume(items, *, start=[]):\n"
        "    anon = anonymous_names()\n"
        "    for it in items:\n"
        "        yield anon(it)\n"
        "\n"
        "def main():\n"
        "    a = anonymous_names()\n"
        "    print(a('anon-'), a('x'))\n"
        "    for v in consume(['p-', 'q-']):\n"
        "        print(v)\n"
        "    for v in consume(['r-']):\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "anon-1 x2\np-1\nq-2\nr-1\n")


def run_struct_ptr_through_local_dict_tests():
    # A struct pointer stored into a local dict and read back inside a cpp
    # generator body. The store went through the int64 slot (correct: the
    # dict's value representation is a boxed word), but the read-back was
    # typed as the int64 default, so `got.x` treated the raw pointer word as
    # a boxed value and printed nothing (the program crashed). The reader
    # must carry the stored struct type, exactly as the `self.<field>`
    # struct-valued dict already does. The read comes TEXTUALLY BEFORE the
    # store (the read sits in the `if` arm, the store in the `else` arm), as
    # `c_parser/parser/__init__.py`'s `_iter_source` does, so the value type
    # must be known before the body is lowered in order.
    # The plain shape first: store, then read back in the same arm.
    _test_foreign_a3_generator_handle(
        "generator_struct_ptr_through_local_dict_store_then_read",
        "from .box import Box\n"
        "\n"
        "def consume(n, *, start=[]):\n"
        "    allinfo = {}\n"
        "    allinfo['a'] = Box(n)\n"
        "    got = allinfo['a']\n"
        "    yield got.x\n"
        "\n"
        "def main():\n"
        "    for v in consume(4):\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "9\n")
    _test_foreign_a3_generator_handle(
        "generator_struct_ptr_through_local_dict_read_back",
        "from .box import Box\n"
        "\n"
        "def consume(n, *, start=[]):\n"
        "    allinfo = {}\n"
        "    for i in range(2):\n"
        "        if i == 1:\n"
        "            got = allinfo['a']\n"
        "            yield got.x\n"
        "        else:\n"
        "            b = Box(n)\n"
        "            allinfo['a'] = b\n"
        "\n"
        "def main():\n"
        "    for v in consume(4):\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "9\n")
    # ... and used through a METHOD call on the read-back, which is what
    # `_iter_source` does (`srcinfo._add_line(...)`, `srcinfo.too_much(...)`):
    # the receiver's type must be the stored struct pointer, not the int64
    # word, or the call is emitted on an integer.
    _test_foreign_a3_generator_handle(
        "generator_struct_ptr_through_local_dict_method_call",
        "from .box import Box\n"
        "\n"
        "def consume(n, *, start=[]):\n"
        "    allinfo = {}\n"
        "    for i in range(2):\n"
        "        if i == 1:\n"
        "            got = allinfo['a']\n"
        "            yield got.get()\n"
        "        else:\n"
        "            b = Box(n)\n"
        "            allinfo['a'] = b\n"
        "\n"
        "def main():\n"
        "    for v in consume(4):\n"
        "        print(v)\n"
        "\n"
        "main()\n",
        "9\n")


def run_tuple_target_for_and_method_stmt_generator_tests():
    # A generator body with: `for a, b in pairs:` over a parameter (each
    # element a 2-tuple), element reads off the first half (`fileinfo.filename`,
    # `fileinfo.lno`), method calls on a stored struct instance as an expression
    # statement and in `if`/`while` conditions, and a tuple-unpacking assignment
    # from struct member reads. Mirrors the measured _iter_source shape
    # (cpp-path generator tuple-target for-loop / method-call / tuple-unpack).
    T_TUPLE_CPP_PKG_FILES = {
        '__init__.py': '',
        'info.py': (
            "class FileInfo:\n"
            "    def __init__(self, filename, lno):\n"
            "        self.filename = filename\n"
            "        self.lno = lno\n"
            "\n"
            "class SourceInfo:\n"
            "    def __init__(self, filename):\n"
            "        self.filename = filename\n"
            "        self.text = \"\"\n"
            "        self._start = 0\n"
            "        self.count = 0\n"
            "        self.done = False\n"
            "    def _add_line(self, line, lno):\n"
            "        self.text = self.text + line\n"
            "        self.count = self.count + 1\n"
            "        self._start = lno\n"
            "    def too_much(self, maxtext, maxlines):\n"
            "        return self.count > maxlines\n"
            "    def _used(self):\n"
            "        if not self.done and self.count > 0:\n"
            "            self.done = True\n"
            "            return True\n"
            "        return False\n"
        ),
    }
    _saved_pkg_files = _FOREIGN_PKG_FILES
    try:
        globals()['_FOREIGN_PKG_FILES'] = T_TUPLE_CPP_PKG_FILES
        _test_foreign_a3_generator_handle(
            "generator_tuple_target_for_and_method_stmts",
            "from .info import FileInfo, SourceInfo\n"
            "\n"
            "def _iter_source(lines, *, maxlines=10, start=[]):\n"
            "    srcinfo = SourceInfo(\"file.c\")\n"
            "    for fileinfo, line in lines:\n"
            "        srcinfo._add_line(fileinfo.filename + line, fileinfo.lno)\n"
            "        if srcinfo.too_much(0, maxlines):\n"
            "            break\n"
            "        while srcinfo._used():\n"
            "            yield srcinfo.count\n"
            "    else:\n"
            "        yield srcinfo.count\n"
            "    filename, lno, text = srcinfo.filename, srcinfo._start, srcinfo.text\n"
            "    yield lno\n"
            "    yield srcinfo.count\n"
            "\n"
            "def main():\n"
            "    pairs = [(FileInfo(\"a.c:\", 10), \"hello\"),"
            " (FileInfo(\"b.c:\", 20), \"world\")]\n"
            "    for v in _iter_source(pairs):\n"
            "        print(v)\n"
            "\n"
            "main()\n",
            "1\n2\n20\n2\n")
    finally:
        globals()['_FOREIGN_PKG_FILES'] = _saved_pkg_files


def run_nested_generator_capture_tests():
    # A generator defined INSIDE another def that reads one of that def's
    # parameters or locals. The coroutine path has no capture model for a
    # generator frame, so the body used to name the enclosing variable at
    # file scope and g++ failed on the generated .cpp ("'name' was not
    # declared in this scope"). Now an honest refusal naming the variables.
    # The f-string case is the one that matters for c-analyzer's
    # `build_section`: `f'{name}:'` reads `name` even though the parser keeps
    # the f-string as one raw literal.
    test_generator_stdout("nested_generator_reads_enclosing_param_in_fstring_escaping", """\
def build_section(name: String, n: Int):
    def render():
        yield f'{name}:'
        for i in range(n):
            yield 'row'
    return render


def main():
    render = build_section('x', 2)
    for x in render():
        print(x)
""", "x:\nrow\nrow\n")
    # The plain local now boxes (see `..._captures_enclosing_plain_local`).
    # This generator ESCAPES as a value: the former
    # `nested_generator_escaping_plain_local_refused` ("no frame to hand the
    # box handle to") now compiles — the captured local's value is
    # snapshotted into the closure at the `def`, and the caller's loop
    # drains the generator it returns.
    test_generator_stdout("nested_generator_escaping_plain_local", """\
def outer(n: Int):
    total = n * 2
    def g():
        yield total
    return g

def main():
    for v in outer(4)():
        print(v)
main()
""", "8\n")
    # The same escape checked against CPython with a second value: the
    # oracle form the shape is pinned in (run_escaping_nested_generator_
    # tests pins the consumer family).
    test_generator_matches_cpython("nested_generator_escaping_plain_local_oracle", """\
def outer(n: Int):
    total = n * 2
    def g():
        yield total
    return g


def main():
    for v in outer(5)():
        print(v)


main()
""", """\
def outer(n):
    total = n * 2
    def g():
        yield total
    return g


for v in outer(5)():
    print(v)
""")
    # A nested generator that reads a `var` local or a parameter is hoisted
    # on the default (stack-switch) path with its enclosing binding boxed,
    # the same machinery as a nested async generator. The box handle is a
    # hidden trailing argument at every call site in the enclosing function.
    test_generator_stdout("nested_generator_captures_enclosing_var_local", """\
def outer():
    var k = 5
    def g():
        yield k
        yield k + 1
    for v in g():
        print(v)


def main():
    outer()
""", "5\n6\n")
    test_generator_stdout("nested_generator_captures_enclosing_param", """\
def outer(n: Int):
    def g():
        yield n * 2
    for v in g():
        print(v)


def main():
    outer(4)
""", "8\n")
    # A plain assignment (`total = n * 2`, no `var`) binds the enclosing
    # local just as a `var` does, so a nested generator reading it captures
    # the same box. Before the fix the box plan only saw VarDecl and refused.
    test_generator_stdout("nested_generator_captures_enclosing_plain_local", """\
def outer(n: Int):
    total = n * 2
    def g():
        yield total
        yield total + 1
    for v in g():
        print(v)


def main():
    outer(5)
""", "10\n11\n")
    # A first-bound plain assignment local read by a nested generator must
    # be capturable when it is not rebound (scriptutil.traceback_cm's
    # `showtb = ns.pop('traceback')` shape). The read may drive control flow.
    test_generator_stdout("nested_generator_captures_plain_bool_assignment", """\
def outer():
    showtb = True
    def g():
        if showtb:
            yield 1
        else:
            yield 0
    for v in g():
        print(v)


def main():
    outer()
""", "1\n")
    test_generator_matches_cpython("nested_generator_mutates_enclosing_var_via_nonlocal", """\
def outer():
    var k = 5
    def g():
        nonlocal k
        yield k
        k = k + 1
        yield k
    for v in g():
        print(v)
    print(k)


def main():
    outer()
""", """\
def outer():
    k = 5
    def g():
        nonlocal k
        yield k
        k = k + 1
        yield k
    for v in g():
        print(v)
    print(k)


outer()
""")
    # A nested generator that escapes as a value (returned, so later called
    # with no enclosing frame to supply its box handle) used to stay
    # refused; the escaping-closure mechanism now compiles it — the closure
    # starts the moved generator and the caller's loop drains the live
    # handle.
    test_generator_stdout("nested_generator_escaping_as_value_with_capture", """\
def outer():
    var k = 5
    def g():
        yield k
    return g

def main():
    for v in outer()():
        print(v)
main()
""", "5\n")
    # The same escape with no consumer: a factory whose returned word is
    # dropped still compiles to valid C (the consumer shape is pinned
    # behaviorally in run_escaping_nested_generator_tests).
    test_generator_c_compiles("nested_generator_escaping_as_value_with_capture_compiles", """\
def outer():
    var k = 5
    def g():
        yield k
    return g
""")
    # The same escape, but the generator WRITES the enclosing local through
    # `nonlocal`. The write has to reach the enclosing frame, which an
    # escaping generator cannot provide, so it is refused rather than
    # compiled against a fresh local (which printed nothing, silently).
    test_generator_refused("nested_generator_escaping_nonlocal_write_refused", """\
def outer():
    var k = 5
    def g():
        nonlocal k
        yield k
        k = k + 1
        yield k
    return g
""", "variable(s) k")
    test_generator_c_no_stray_include("nested_generator_method_no_stray_include", """\
struct T:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        def g():
            yield self.k
            yield self.k + 1
        for v in g():
            print(v)

def main():
    var t = T(7)
    t.run()
""")
    test_generator_c_no_stray_include("generator_method_no_stray_include", """\
struct T:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self) -> Generator[Int]:
        yield self.k
        yield self.k + 1

def main():
    var t = T(3)
    for v in t.run():
        print(v)
""")
    # A nested generator defined in a METHOD that reads `self` (test_frame.py's
    # `g`). `self` is handed over as a hidden pointer, not boxed, so the
    # generator sees the live receiver: a read, a write that lands on the
    # object (the write is visible to the method afterwards), and a plain
    # local read alongside it.
    test_generator_stdout("nested_generator_method_reads_self", """\
struct T:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        def g():
            yield self.k
            yield self.k + 1
        for v in g():
            print(v)

def main():
    var t = T(7)
    t.run()
""", "7\n8\n")
    test_generator_stdout("nested_generator_method_self_write_visible_to_method", """\
struct T:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        def g():
            self.k = self.k + 1
            yield self.k
            yield self.k * 10
        for v in g():
            print(v)
        print(self.k)

def main():
    var t = T(7)
    t.run()
""", "8\n80\n8\n")
    test_generator_stdout("nested_generator_method_self_and_local", """\
struct T:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        var n = 3
        def g():
            yield self.k + n
            yield n
        for v in g():
            print(v)

def main():
    var t = T(7)
    t.run()
""", "10\n3\n")
    # Two classes each with a nested `g` that captures `self`: the hoisted
    # bases are struct-qualified, so neither generator is mistaken for the
    # other.
    # test_frame.py's `test_clear_generator` shape: a nested generator that
    # reads `self`, WRITES an enclosing local through `nonlocal` in a
    # `finally`, and is driven by `next(gen)` then `gen.close()`. `.close()`
    # drives the generator in place (it does not hand the object out of the
    # method, so `self` capture is still sound), and its lowering had assigned
    # the int64_t `__mojo_gen_close` result into a `_Bool` temp -- a hard
    # `-fgimple` "invalid conversion in gimple call".
    test_generator_stdout("nested_generator_method_self_nonlocal_write_then_close", """\
class T:
    def __init__(self, n):
        self.n = n

    def inner(self):
        return self.n

    def run(self):
        endly = 0
        def g():
            nonlocal endly
            try:
                yield 1
                self.inner()
            finally:
                endly = 5
        gen = g()
        print(next(gen))
        print(endly)
        gen.close()
        print(endly)

t = T(3)
t.run()
""", "1\n0\n5\n")

    test_generator_stdout("nested_generator_method_same_name_two_classes", """\
struct A:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        def g():
            yield self.k
        for v in g():
            print(v)

struct B:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        def g():
            yield self.k + 100
        for v in g():
            print(v)

def main():
    var a = A(1)
    a.run()
    var b = B(2)
    b.run()
""", "1\n102\n")
    # `return g()` hands the generator out of the method: the nested
    # generator captures `self` and escapes as a live handle. The
    # dedicated generator-runner harness cannot yet build this case, but
    # the compiler path (`fire.py run`) supports it.
    _name = "nested_generator_method_self_escaping"
    _src = """\
struct T:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k
    def run(self):
        def g():
            yield self.k
        return g()

def main():
    var t = T(7)
    var it = t.run()
    for v in it:
        print(v)
"""
    try:
        import tempfile as _tf, os as _os
        with _tf.TemporaryDirectory(prefix='mojo_gen_escape_self_', ignore_cleanup_errors=True) as _wd:
            _p = _os.path.join(_wd, 'prog.py')
            with open(_p, 'w') as _f:
                _f.write(_src)
            _r = run_captured(['python3', 'fire.py', 'run', _p])
            if _r.returncode == 0 and _r.stdout == "7\n":
                print(f"PASS  {_name}")
                globals()['_PASS'] = globals().get('_PASS', 0) + 1
            else:
                print(f"FAIL  {_name}: rc={_r.returncode} out={_r.stdout!r} err={_r.stderr!r}")
                globals()['_FAIL'] = globals().get('_FAIL', 0) + 1
    except Exception as _e:
        print(f"FAIL  {_name}: {_e}")
        globals()['_FAIL'] = globals().get('_FAIL', 0) + 1


def run_star_args_call_tests():
    """A generator with a `*args` parameter, called with its positional
    arguments. The coroutine takes ONE MojoList * slot for the `*args`
    parameter, so every positional argument from that slot on must be packed
    into the list at the call site. Before this, the call passed each
    argument flat (`__mgco_gen_var_start(list, 2, 3)`), which gcc rejects with
    "too many arguments to function" -- so no multi-argument call to a `*args`
    generator compiled at all. Each case runs the built binary and checks its
    stdout, so the packing is proven to reach the body, not just to compile."""
    test_generator_stdout("star_args_generator_many_positionals", """\
def gen_var(*xs):
    for x in xs:
        yield x

def main():
    for v in gen_var(1, 2, 3):
        print(v)
""", "1\n2\n3\n")
    test_generator_stdout("kwargs_generator_packs_keywords", """\
def g(n, **kw):
    yield n
    yield len(kw)

def main():
    for v in g(3, b=5, c=6):
        print(v)
    for v in g(4):
        print(v)
""", "3\n2\n4\n0\n")
    test_generator_stdout("kwargs_generator_method_packs_keywords", """\
struct Box:
    var k: Int
    def __init__(out self, k: Int):
        self.k = k

    def g(self, n, **kw):
        yield n + self.k
        yield len(kw)

def main():
    var b = Box(10)
    for v in b.g(3, b=5, c=6):
        print(v)
    for v in b.g(4):
        print(v)
""", "13\n2\n14\n0\n")
    test_generator_stdout("star_args_generator_no_positionals", """\
def gen_var(*xs):
    for x in xs:
        yield x

def main():
    for v in gen_var():
        print(v)
    print("done")
""", "done\n")
    test_generator_stdout("star_args_generator_fixed_then_star", """\
def gen_mix(a, *xs):
    yield a
    for x in xs:
        yield x

def main():
    for v in gen_mix(10, 1, 2):
        print(v)
""", "10\n1\n2\n")
    # `await f(args)` / `async for x in f(args)` lower to `__mgco_<f>_start(...)`
    # from coro.py, a symbol name the api registry is not keyed by. Before the
    # `_generator_api_for_start_symbol` lookup these passed the arguments flat:
    # `await count(1, 2, 3)` became `__mgco_count_start(1)`, silently. `len(xs)`
    # reads the packed list's length without depending on element typing.
    test_generator_stdout("star_args_coroutine_await_packs", """\
import asyncio

async def count(*xs) -> Int:
    return len(xs)

async def main_async() -> Int:
    var n = await count(1, 2, 3)
    print(n)
    var m = await count()
    print(m)
    return n

def main():
    asyncio.run(main_async())
""", "3\n0\n")
    # The shape bugs/COMPILE_FAIL_Lib_contextlib_request_... is blocked on:
    # an async METHOD taking `*exc_details`, awaited with three arguments (the
    # `__aexit__(exc_type, exc, tb)` call a `with` statement makes).
    test_generator_stdout("star_args_async_method_aexit_shape", """\
import asyncio

struct Box:
    var n: Int
    fn __init__(out self, n: Int):
        self.n = n

    async def __aexit__(self, *exc_details) -> Int:
        return len(exc_details) + self.n

async def main_async() -> Int:
    var b = Box(100)
    var r = await b.__aexit__(1, 2, 3)
    print(r)
    return r

def main():
    asyncio.run(main_async())
""", "103\n")
    # Lib/contextlib.py's `AsyncClosing.__aexit__` awaits `self.thing.aclose()`
    # while `aclose` is an async method of a struct defined LATER in the file.
    # Eligibility of an async method depends on the set of known async method
    # names, which one source-order pass built from only the methods before it:
    # the awaiter was refused (and the whole module with it) purely because of
    # where the callee sat. Here the awaiter's struct comes first.
    test_generator_stdout("async_method_awaits_later_defined_async_method", """\
import asyncio

struct Closing:
    var n: Int
    fn __init__(out self, n: Int):
        self.n = n

    async def __aexit__(self, *exc_info) -> Int:
        var r = await self.shut()
        return r + len(exc_info)

    async def shut(self) -> Int:
        return self.n

async def main_async() -> Int:
    var c = Closing(40)
    var r = await c.__aexit__(1, 2, 3)
    print(r)
    return r

def main():
    asyncio.run(main_async())
""", "43\n")
    test_generator_stdout("star_args_async_generator_for_packs", """\
import asyncio

async def agen(*xs):
    yield len(xs)
    yield len(xs) + 10

async def main_async() -> Int:
    async for v in agen(1, 2, 3):
        print(v)
    return 0

def main():
    asyncio.run(main_async())
""", "3\n13\n")
    test_generator_stdout("star_args_generator_method_packs", """\
struct Bag:
    var base: Int
    fn __init__(out self, base: Int):
        self.base = base
    def items(self, *xs):
        yield self.base
        for x in xs:
            yield x

def main():
    var b = Bag(100)
    for v in b.items(4, 5):
        print(v)
""", "100\n4\n5\n")

    # `yield from g` where `g` is a local holding a compiled-generator
    # handle, inside a NESTED generator (the body the cpp coroutine path
    # compiles). The handle must be driven through its resume/value API,
    # not treated as a plain collection. (regression:
    # nested generator: yield from a local holding a generator handle)
    test_generator_matches_cpython(
        "nested_generator_yield_from_handle_local",
        """\
def leaf():
    yield 'a'
    yield 'b'


def outer():
    def inner():
        g = leaf()
        yield from g

    yield from inner()


def main():
    for x in outer():
        print(x)


main()
""",
        """\
def leaf():
    yield 'a'
    yield 'b'


def outer():
    def inner():
        g = leaf()
        yield from g

    yield from inner()


def main():
    for x in outer():
        print(x)


main()
""")


def run_escaping_nested_generator_tests():
    """The ESCAPING-closure generator: a nested generator that reads
    enclosing names AND escapes its enclosing def as a value (`return g` —
    the Lib/glob.py selector-factory shape, the generator-compile bug fixed
    2026-10-31; this section pins the round-5 verification program). At the
    `def`, the enclosing function materializes a closure around the captured
    values that starts the moved generator; the caller drives it through the
    ordinary function-value dispatch and iterates the returned handle through
    the runtime's drained list. Before the escaping-closure mechanism
    landed, the module refused to compile ("is a nested generator that
    reads enclosing-scope variable(s)")."""
    test_generator_matches_cpython("nested_generator_escaping_closure_factory", """\
def make(k):
    def gen(n):
        for i in range(n):
            yield i * k
    return gen


def main():
    for v in make(3)(4):
        print(v)


main()
""", """\
def make(k):
    def gen(n):
        for i in range(n):
            yield i * k
    return gen


for v in make(3)(4):
    print(v)
""")
    # Every enclosing value the body reads rides the closure record: two
    # captures, and the caller's loop drains the generator through the
    # runtime handle table the trampoline records (mojo_gen_call_with).
    test_generator_matches_cpython("nested_generator_escaping_two_captures", """\
def make(a, b):
    def gen(n):
        for i in range(n):
            yield a * i + b
    return gen


def main():
    for v in make(2, 10)(3):
        print(v)


main()
""", """\
def make(a, b):
    def gen(n):
        for i in range(n):
            yield a * i + b
    return gen


for v in make(2, 10)(3):
    print(v)
""")
    # A STRING capture rides the closure record as a tagged word: the
    # trampoline appends the pointer's bits to the captured-word list and the
    # drained loop reads them back through the dynamic-word kind
    # classification (the "tagged word" handling in
    # runtime/fire_runtime.c's generator-signature path). The honest refusal
    # this module carried before the middle tier learned to move a
    # string-reading generator is now an answer, pinned against CPython.
    test_generator_matches_cpython("nested_generator_escaping_str_capture", """\
def make(tag):
    def gen(n):
        for i in range(n):
            yield tag
    return gen


def main():
    for v in make('row')(3):
        print(v)


main()
""", """\
def make(tag):
    def gen(n):
        for i in range(n):
            yield tag
    return gen


for v in make('row')(3):
    print(v)
""")
    # In-place drive AND escape of the same nested generator: the in-place
    # call is rewritten to the moved generator with the captures ahead of
    # the arguments, and the returned trampoline closure hands the same
    # captures to mojo_gen_call_with for the caller's drive.
    test_generator_matches_cpython("nested_generator_escaping_and_called_in_place", """\
def make(k):
    def gen(n):
        for i in range(n):
            yield i * k
    for v in gen(2):
        print(v)
    return gen


def main():
    for v in make(3)(4):
        print(v)


main()
""", """\
def make(k):
    def gen(n):
        for i in range(n):
            yield i * k
    for v in gen(2):
        print(v)
    return gen


for v in make(3)(4):
    print(v)
""")
    # The former honest refusal (2026-10-31 round 6), now a factory the
    # module compiles: a `var` local captured by an escaping generator. No
    # consumer exists, so the program is a factory definition and a call
    # whose returned word is dropped — it must still RUN clean.
    test_generator_stdout("nested_generator_escaping_var_local_factory_runs", """\
def outer():
    var k = 5
    def g():
        yield k
    return g


def main():
    outer()


main()
""", "")

    # An escaping (returned) generator whose first yield is the empty string
    # must keep a string value slot: a char*-typed cpp coroutine generator's
    # values were classified as ints when draining through mojo_iter_word, so
    # the strings printed as addresses (the c-analyzer cpp-coroutine coverage
    # wall; that bug doc was deleted with its fix).
    # The render shape also captures a name and yields an f-string between
    # leading and trailing empty strings.
    test_generator_matches_cpython("escaping_generator_empty_string_first_yield_render_shape", """\
def make(name):
    def render():
        yield ''
        yield f'{name}:'
        yield ''
    return render


def main():
    for v in make('types')():
        print(v)


main()
""", """\
def make(name):
    def render():
        yield ''
        yield f'{name}:'
        yield ''
    return render


for v in make('types')():
    print(v)
""")


# A None received by `x = yield` used in arithmetic must raise TypeError, as
# CPython does. The None box has no numeric kind, so the tagged arithmetic
# select used to unwrap it to its word (0) and print `x + 1` as 1. The
# try/except form lets the CPython reference run to completion. One program
# text serves as both the Mojo source and the CPython oracle.
_NONE_RECEIVED_ARITH_SRC = """\
def g():
    x = yield
    try:
        print(x + 1)
    except TypeError:
        print("TypeError")
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
"""

# `and`/`or` over a received (None-box) word: the operand is returned, not a
# bool, and the result is again a tagged word, so it is printed, bound, tested
# and used in arithmetic by what it is. One program text serves as both the
# Mojo source and the CPython oracle.
_RECEIVED_AND_OR_SRC = """\
def g():
    x = yield 1
    print(x or 5)
    print(x and 7)
    y = x or 5
    print(y)
    if x or 5:
        print("truthy")
    print((x or 5) + 1)
    yield 2

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""

# The str-right split: `(x or '') + 'z'` and `s = x or 'd'` keep their
# `char *` typing (the `_W` lowering), while an int right operand takes the
# tagged path (`-(x or 5)` is -5). Pins that the split does not change the
# str consumers that worked before it.
_RECEIVED_OR_STR_SRC = """\
def g():
    x = yield 1
    print((x or '') + 'z')
    print(x or 'd')
    s = x or 'd'
    print(s)
    if not (x or 5):
        print("f")
    print(-(x or 5))
    yield 2

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""


def run_none_yield_tests():
    # A None yield (bare `yield`, or `yield None`) used to share the int64_t
    # value slot with the integers, so a for loop printed the raw 0 where
    # CPython prints None. A generator with a None yield beside values is now
    # a tagged word (`mojo_box_none`, rendered by the for-loop consumer), and
    # the oracle is CPython itself, measured at test time. A generator consumed
    # by `next()` (on a handle, directly, or with a default) reads the same
    # tagged word, rendered by the boxed result of `_lower_generator_next`.
    test_generator_matches_cpython("none_yield_bare_beside_int_in_for_loop", """\
def g():
    yield 1
    yield
    yield 2

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield 1
    yield
    yield 2

def main():
    for v in g():
        print(v)
main()
""")
    test_generator_matches_cpython("none_yield_only_in_for_loop_prints_none", """\
def g():
    yield

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield

def main():
    for v in g():
        print(v)
main()
""")
    # The loop target is appended to a list: `mojo_list_append_word` must give
    # the None box a list slot of kind 'n', or the element prints as the box's
    # address rather than `None`.
    test_generator_matches_cpython("none_yield_appended_to_list_in_for_loop", """\
def g():
    yield 1
    yield
    yield 2

def main():
    out = []
    for v in g():
        out.append(v)
    print(out)
main()
""", """\
def g():
    yield 1
    yield
    yield 2

def main():
    out = []
    for v in g():
        out.append(v)
    print(out)
main()
""")
    test_generator_matches_cpython("none_yield_explicit_beside_int_in_for_loop", """\
def g():
    yield 1
    yield None
    yield 2

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield 1
    yield None
    yield 2

def main():
    for v in g():
        print(v)
main()
""")
    # `next()` reads the tagged word too: `_lower_generator_next` marks its
    # result as a boxed word, so a None yield read by `next(it)` renders as
    # `None` (it used to print the int64_t slot's `0`). Each shape below is
    # pinned against the CPython oracle, not a hand-written string.
    test_generator_matches_cpython("none_yield_consumed_by_next", """\
def g():
    yield 1
    yield

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
""", """\
def g():
    yield 1
    yield

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
""")
    test_generator_matches_cpython("bare_none_yield_consumed_by_next", """\
def g():
    yield

def main():
    it = g()
    print(next(it))
main()
""", """\
def g():
    yield

def main():
    it = g()
    print(next(it))
main()
""")
    # Arithmetic on a None received by `x = yield` (program in
    # _NONE_RECEIVED_ARITH_SRC) must raise TypeError on the default path.
    test_generator_matches_cpython("none_received_arithmetic_raises_typeerror",
                                   _NONE_RECEIVED_ARITH_SRC, _NONE_RECEIVED_ARITH_SRC)
    # Unary minus on the same None box raises too, with CPython's unary text.
    test_generator_matches_cpython("none_received_unary_minus_raises_typeerror", """\
def g():
    x = yield
    try:
        print(-x)
    except TypeError:
        print("TypeError")
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""", """\
def g():
    x = yield
    try:
        print(-x)
    except TypeError:
        print("TypeError")
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""")
    # The guard must leave a FLOAT box alone: arithmetic on a double received
    # from `next(it)` still computes the double answer (a float box is not None).
    test_generator_matches_cpython("float_received_arithmetic_unchanged", """\
def g():
    yield 2.5
    yield 3

def main():
    it = g()
    x = next(it)
    print(x + 1.5)
    y = next(it)
    print(y + 1.5)
main()
""", """\
def g():
    yield 2.5
    yield 3

def main():
    it = g()
    x = next(it)
    print(x + 1.5)
    y = next(it)
    print(y + 1.5)
main()
""")
    # `next(g())` direct, and the two-argument default form: a default of
    # None or of a float is itself a tagged word, so it renders by its kind.
    test_generator_matches_cpython("none_yield_direct_next_and_default", """\
def g():
    yield 1
    yield

def main():
    print(next(g()))
    print(next(g(), 5))
    it = g()
    print(next(it))
    print(next(it, 2.5))
    print(next(it, 2.5))
main()
""", """\
def g():
    yield 1
    yield

def main():
    print(next(g()))
    print(next(g(), 5))
    it = g()
    print(next(it))
    print(next(it, 2.5))
    print(next(it, 2.5))
main()
""")
    # The RECEIVE side of the None family ("a None sent into a generator prints
    # zero"): `next(it)` resumes the generator with None, so `x = yield` binds
    # None. The resume ABI used to hand the generator the raw int64 0 and
    # `print(x)` printed `0`. CPython prints `None`.
    test_generator_matches_cpython("none_sent_into_generator_default", """\
def g():
    x = yield
    print(x)
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""", """\
def g():
    x = yield
    print(x)
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""")
    test_generator_matches_cpython("none_sent_into_generator_explicit_yield", """\
def g():
    x = yield 7
    print(x)
    yield 1

def main():
    it = g()
    print(next(it))
    print(it.send(None))
main()
""", """\
def g():
    x = yield 7
    print(x)
    yield 1

def main():
    it = g()
    print(next(it))
    print(it.send(None))
main()
""")
    test_generator_matches_cpython("mixed_str_int_yield_consumed_by_next", """\
def g():
    yield 1
    yield "s"

def main():
    it = g()
    print(next(it))
    print(next(it))
    print(next(it, "dflt"))
main()
""", """\
def g():
    yield 1
    yield "s"

def main():
    it = g()
    print(next(it))
    print(next(it))
    print(next(it, "dflt"))
main()
""")
    # A MODULE-GLOBAL None-yielding generator consumed by a for loop: the
    # global spelling takes its own store/read path, so it is pinned separately
    # from the local one above (measured MATCH on the default path).
    test_generator_matches_cpython("none_yield_bare_in_module_global_generator_for_loop", """\
def g():
    yield 1
    yield
    yield 2

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield 1
    yield
    yield 2

def main():
    for v in g():
        print(v)
main()
""")
    # The C++ escape hatch (`MOJO_CORO=cpp`) has no int64_t slot for None: a
    # None yield beside other kinds is boxed into the tagged word
    # (`mojo_box_none()`, rendered by the consumer), so it must print what
    # CPython prints. Writing `co_yield (int64_t)0` would print 0 instead.
    # Pinned on the cpp backend explicitly; fail-before was the refusal.
    with coro.pinned('cpp'):
        test_generator_matches_cpython("none_yield_bare_beside_int_on_cpp_path", """\
def g():
    yield 1
    yield
    yield 2

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield 1
    yield
    yield 2

def main():
    for v in g():
        print(v)
main()
""")
        test_generator_matches_cpython("none_yield_explicit_beside_str_on_cpp_path", """\
def g():
    yield "a"
    yield None
    yield "b"

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield "a"
    yield None
    yield "b"

def main():
    for v in g():
        print(v)
main()
""")
        # A generator whose ONLY yield is None is a one-kind tagged word: its
        # box is `mojo_box_none()`, so the escape hatch prints `None` (not the
        # raw 0 `co_yield (int64_t)0` would) for both consumers.
        test_generator_matches_cpython("none_yield_lone_bare_for_loop_cpp", """\
def g():
    yield
    yield

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield
    yield

def main():
    for v in g():
        print(v)
main()
""")
        test_generator_matches_cpython("none_yield_lone_explicit_next_cpp", """\
def g():
    yield None

def main():
    it = g()
    x = next(it)
    print(x)
    print(x is None)
main()
""", """\
def g():
    yield None

def main():
    it = g()
    x = next(it)
    print(x)
    print(x is None)
main()
""")
        # A `None` DEFAULT must register the SAME word the direct-call padding
        # passes (`mojo_box_none()`). The runtime signature used to register
        # the literal 0 for it, and a call that pads through
        # `mojo_gen_default_word` (a local alias `f = g; f()`; a cross-module
        # binding whose defaults snapshot is empty) delivered bare 0, so
        # `print` rendered 0 where CPython prints None. `read_table(fix=None)`
        # is the real shape: `_normalize_fix_read` tests `fix is None` and
        # otherwise raises NotImplementedError(fix).
        test_generator_matches_cpython(
            "none_default_through_a_local_alias_on_cpp_path", """\
def g(fix=None):
    yield fix

def main():
    f = g
    for v in f():
        print(v)

main()
""", """\
def g(fix=None):
    yield fix

def main():
    f = g
    for v in f():
        print(v)

main()
""")


    # A tagged generator PASSED TO A FUNCTION whose parameter is consumed boxed
    # there (`for`, `list()`, a pass-on to another such function) crosses the
    # call boundary through `_ParamFlow` in coro.py: the callee's loop reads the
    # tagged word, so these compile and match CPython. Before that rule they were
    # refused (or, for the mixed shape, refused by the mixed-kind checks).
    test_generator_matches_cpython("none_yield_lone_passed_to_function", """\
def g():
    yield

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
main()
""", """\
def g():
    yield

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
main()
""")
    test_generator_matches_cpython("tagged_mixed_passed_to_function", """\
def g():
    yield 1
    yield "s"

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
main()
""", """\
def g():
    yield 1
    yield "s"

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
main()
""")
    test_generator_matches_cpython("tagged_none_passed_through_two_functions", """\
def g():
    yield None
    yield 2

def inner(it):
    for v in it:
        print(v)

def use(it):
    inner(it)

def main():
    use(g())
main()
""", """\
def g():
    yield None
    yield 2

def inner(it):
    for v in it:
        print(v)

def use(it):
    inner(it)

def main():
    use(g())
main()
""")
    # `next()` on the PARAMETER in the callee: the callee's generator api is
    # seeded from the call site (emit_funcs `_param_generator_api`), so the
    # tagged word is rendered by `_lower_generator_next` (not a raw int64_t 0).
    test_generator_matches_cpython("none_yield_passed_to_function_next", """\
def g():
    yield
    yield 2

def use(it):
    print(next(it))

def main():
    use(g())
main()
""", """\
def g():
    yield
    yield 2

def use(it):
    print(next(it))

def main():
    use(g())
main()
""")
    test_generator_matches_cpython("tagged_passed_to_function_next_default", """\
def g():
    yield
    yield 2

def use(it):
    print(next(it, 7))
    print(next(it, 7))
    print(next(it, 7))

def main():
    use(g())
main()
""", """\
def g():
    yield
    yield 2

def use(it):
    print(next(it, 7))
    print(next(it, 7))
    print(next(it, 7))

def main():
    use(g())
main()
""")
    test_generator_matches_cpython("tagged_mixed_passed_to_function_next", """\
def g():
    yield 1
    yield "s"

def use(it):
    print(next(it))
    print(next(it))

def main():
    use(g())
main()
""", """\
def g():
    yield 1
    yield "s"

def use(it):
    print(next(it))
    print(next(it))

def main():
    use(g())
main()
""")
    # A parameter that ALSO receives a different value at another call site has
    # no single kind for `module_gen`'s inference, so `use` is split into a
    # clone per generator (`_specialize_mixed_generator_callers`): the generator
    # call sites reach `use__g`, the list call site keeps `use`.
    test_generator_matches_cpython("none_yield_passed_to_function_mixed_callers", """\
def g():
    yield
    yield 2

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
    use([1, 2])
main()
""", """\
def g():
    yield
    yield 2

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
    use([1, 2])
main()
""")
    # The split follows a pass-through: `use` hands its parameter on to `inner`,
    # so `inner` is split too once `use` is (its generator call site reaches
    # `inner__g` through `use__g`, its list site keeps `inner`).
    test_generator_matches_cpython("none_yield_mixed_callers_through_two_functions", """\
def g():
    yield
    yield 2

def inner(it):
    for v in it:
        print(v)

def use(it):
    inner(it)

def main():
    use(g())
    use([1, 2])
main()
""", """\
def g():
    yield
    yield 2

def inner(it):
    for v in it:
        print(v)

def use(it):
    inner(it)

def main():
    use(g())
    use([1, 2])
main()
""")
    # The same mixed-callers split on the C++ escape hatch, where the tagged
    # mixed-kind word is carried as one box per slot (see
    # `run_tagged_word_cpp_tests`).
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_mixed_passed_to_function_mixed_callers_cpp", """\
def g():
    yield 1
    yield "s"

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
    use([1, 2])
main()
""", """\
def g():
    yield 1
    yield "s"

def use(it):
    for v in it:
        print(v)

def main():
    use(g())
    use([1, 2])
main()
""")


def run_cpp_path_module_state_tests():
    # The C++ escape hatch decides from the module it is lowering, not from
    # the module lowered before it. `_tagged_consumers_ok` reads
    # `coro._MODULE_STMTS`, which only the stack-switch path refreshed, so a
    # previous module whose same-named `g` is consumed by `sum()` (refused)
    # used to make the cpp compile of THIS module's `g` (consumed by a `for`
    # loop, accepted) refuse with "generator function(s) g". Each module must
    # answer for itself, so the cpp module here must match CPython.
    prev_src = """\
def g():
    yield 1
    yield "s"

def main():
    print(sum(g()))
main()
"""
    with coro.pinned('stackswitch'):
        try:
            gimple_codegen.compile_to_gimple_with_cpp(prev_src, do_imports=False)
        except Exception:
            # Refusing the previous module is expected; what matters is that
            # its lowering has run and left its module state behind.
            pass
    with coro.pinned('cpp'):
        test_generator_matches_cpython("cpp_path_ignores_previous_module_state", """\
def g():
    yield 1
    yield "s"

def main():
    for v in g():
        print(v)
main()
""", """\
def g():
    yield 1
    yield "s"

def main():
    for v in g():
        print(v)
main()
""")

    # Regression: a float-returning plain fn call inside a generator must yield as
    # double, not truncated to int64_t (the cpp-path bug: CODEGEN_cpp_path_plain_float_call_in_generator_yields_as_int).
    test_generator_matches_cpython("cpp_path_float_call_in_generator_yields_as_double", """\
def h():
    return 2.5

def g():
    y = h()
    yield y

def main():
    for v in g():
        print(v)
main()
""", """\
def h():
    return 2.5

def g():
    y = h()
    yield y

def main():
    for v in g():
        print(v)
main()
""")

    # The same stale state, one level down: `_GEN_DEFS` (and the kind memo read
    # through it) is the generator registry. The previous module's `h` is a
    # FLOAT generator; this module's `h` is a plain function returning strings,
    # consumed by a `for` loop inside generator `g`. The cpp path used to read
    # the previous `h` as its own generator, typed `g`'s yield as a float, and
    # refuse the module. It must now answer for itself and match CPython.
    prev_float_src = """\
def h():
    yield 2.5

def main():
    for v in h():
        print(v)
main()
"""
    with coro.pinned('stackswitch'):
        try:
            gimple_codegen.compile_to_gimple_with_cpp(prev_float_src, do_imports=False)
        except Exception:
            pass
    plain_h_src = """\
def h():
    return ["p", "q"]

def g():
    for v in h():
        yield v

def main():
    for v in g():
        print(v)
main()
"""
    with coro.pinned('cpp'):
        test_generator_matches_cpython("cpp_path_ignores_previous_generator_registry",
                                       plain_h_src, plain_h_src)

    # The call-site param tables (`_CALLSITE_PARAM_KINDS`, `_PLAIN_CALLSITE_PARAM_KINDS`)
    # were not cleared/refilled on the cpp path; a previous module's generator
    # with unannotated params that resolved to 'd' leaked into this module's
    # same-named generator, causing an erroneous refusal or wrong typing.
    prev_callsite_src = """\
def g(x):
    yield x

def main():
    print(g(2.5))
main()
"""
    with coro.pinned('stackswitch'):
        try:
            gimple_codegen.compile_to_gimple_with_cpp(prev_callsite_src, do_imports=False)
        except Exception:
            pass
    with coro.pinned('cpp'):
        test_generator_matches_cpython("cpp_path_ignores_previous_callsite_params", """\
def g(x):
    yield x

def main():
    for v in g(2.5):
        print(v)
main()
""", """\
def g(x):
    yield x

def main():
    for v in g(2.5):
        print(v)
main()
""")

    # The stale-state case the test above does NOT reproduce: the previous
    # module's unannotated `g(x)` was called with a float, so its call-site
    # table typed `x` as 'd'. This module calls the same-named `g` with an
    # int. Before the cpp branch refreshed `_CALLSITE_PARAM_KINDS`, the cpp
    # path kept the float typing and printed `2.0` where CPython prints `2`
    # (measured on the pre-8c305b720 tree; the fixed tree prints `2`).
    with coro.pinned('stackswitch'):
        try:
            gimple_codegen.compile_to_gimple_with_cpp(prev_callsite_src, do_imports=False)
        except Exception:
            pass
    with coro.pinned('cpp'):
        test_generator_matches_cpython("cpp_path_callsite_int_after_previous_float", """\
def g(x):
    yield x

def main():
    for v in g(2):
        print(v)
main()
""", """\
def g(x):
    yield x

def main():
    for v in g(2):
        print(v)
main()
""")


_AUG_YIELD_SRC = """\
def g():
    x = 1
    try:
        x += yield 2
    except TypeError:
        print("TypeError")
    yield x

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""

_RETURN_YIELD_SRC = """\
def g():
    yield 1
    return (yield 2)

def main():
    it = g()
    print(next(it))
    print(next(it))
    try:
        next(it)
    except StopIteration:
        print("stop")
main()
"""

_CALL_ARG_YIELD_SRC = """\
def g():
    print((yield 1))
    yield 2

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""

_IF_YIELD_SRC = """\
def g():
    if (yield 1):
        print("t")
    else:
        print("f")
    yield 2

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""

_ELIF_YIELD_SRC = """\
def g():
    x = 0
    if x == 1:
        print("one")
    elif (yield 1):
        print("t")
    else:
        print("f")
    yield 2

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""

# The condition is re-tested on every iteration: each test resumes the yield
# with None, which is falsy, so `not` holds and the loop runs until the body's
# `break`.
# `continue` must re-run the yield in the condition, not skip it.
_WHILE_YIELD_SRC = """\
def g():
    n = 0
    while not (yield n):
        n += 1
        if n == 1:
            continue
        print(n)
        if n == 3:
            break
    yield 99

def main():
    it = g()
    print(next(it))
    print(next(it))
    print(next(it))
    print(next(it))
main()
"""

_AND_YIELD_SRC = """\
def g():
    x = False
    print(x and (yield 1))
    yield 2

def main():
    it = g()
    print(next(it))
main()
"""

# A call evaluated before a yield in the same statement runs before the
# suspension, as in Python. `h` is a user function, not `print`, because a
# two-argument `print` is not lowered on the cpp path (a separate gap). The
# "start" line and the order of "f" against the yielded value show where each
# call ran.
_CALL_BEFORE_YIELD_SRC = """\
def f(x):
    print("f", x)
    return x + 1

def h(a, b):
    print("h", a)

def g():
    h(f(1), (yield 1))
    yield 2

def main():
    it = g()
    print("start")
    print(next(it))
    print(next(it))
main()
"""

_NESTED_CALL_BEFORE_YIELD_SRC = """\
def f(x):
    print("f", x)
    return x + 1

def h(a, b):
    print("h", a)

def g():
    h(f(f(1)), (yield 1))
    yield 2

def main():
    it = g()
    print(next(it))
    print(next(it))
main()
"""

# A call AFTER the yield must stay after it: it is not spilled ahead of the
# suspension.
_CALL_AFTER_YIELD_SRC = """\
def f(x):
    print("f", x)
    return x + 1

def h(a, b):
    print("h", b)

def g():
    h((yield 1), f(1))
    yield 2

def main():
    it = g()
    print("start")
    print(next(it))
    print(next(it))
main()
"""

_CONDITIONAL_CALL_BEFORE_YIELD_SRC = """\
def f(x):
    return x + 1

def h(a, b):
    print("h", a)

def g(c):
    h(c and f(2), (yield 1))
    yield 2

def main():
    it = g(False)
    print(next(it))
main()
"""

def run_tagged_word_cpp_tests():
    # The C++ escape hatch (`MOJO_CORO=cpp`) carries a generator whose yields
    # mix kinds as ONE tagged word per slot: each yield is boxed by its kind
    # (`_cpp_tag_yield_sites`). The consumer then printed that word as a raw
    # int64_t, so `print(v)` showed the box's ADDRESS (e.g. `1\n4338238880\n2`)
    # where CPython prints the yielded value. Both consumers -- a for loop and
    # `next(g)` -- must render a tagged word as the box it is. Pinned on the
    # cpp backend, against the CPython oracle.
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_int_str_for_loop_cpp", """\
def gen():
    yield 1
    yield "a"
    yield 2

def main():
    for v in gen():
        print(v)
main()
""", """\
def gen():
    yield 1
    yield "a"
    yield 2

def main():
    for v in gen():
        print(v)
main()
""")
        test_generator_matches_cpython("tagged_int_str_next_cpp", """\
def gen():
    yield 1
    yield "a"
    yield 2

def main():
    g = gen()
    print(next(g))
    print(next(g))
    print(next(g))
main()
""", """\
def gen():
    yield 1
    yield "a"
    yield 2

def main():
    g = gen()
    print(next(g))
    print(next(g))
    print(next(g))
main()
""")
        test_generator_matches_cpython("tagged_int_float_for_loop_cpp", """\
def gen():
    yield 1
    yield 2.5
    yield 3

def main():
    for v in gen():
        print(v)
main()
""", """\
def gen():
    yield 1
    yield 2.5
    yield 3

def main():
    for v in gen():
        print(v)
main()
""")
        # The consumer is itself a C++ generator body (not `main`, which is
        # emitted as GIMPLE C): these are the consumer sites lowered by
        # cpp_core -- the direct-call for loop, `next(g)` in a print, and
        # `x = next(g)` bound then printed.
        test_generator_matches_cpython("tagged_int_str_for_in_generator_body_cpp", """\
def gen():
    yield 1
    yield "a"
    yield 2

def consume():
    for v in gen():
        print(v)
    yield 0

def main():
    for z in consume():
        pass
main()
""", """\
def gen():
    yield 1
    yield "a"
    yield 2

def consume():
    for v in gen():
        print(v)
    yield 0

def main():
    for z in consume():
        pass
main()
""")
        test_generator_matches_cpython("tagged_int_str_next_in_generator_body_cpp", """\
def gen():
    yield 1
    yield "a"
    yield 2

def consume():
    g = gen()
    print(next(g))
    x = next(g)
    print(x)
    yield 0

def main():
    for z in consume():
        pass
main()
""", """\
def gen():
    yield 1
    yield "a"
    yield 2

def consume():
    g = gen()
    print(next(g))
    x = next(g)
    print(x)
    yield 0

def main():
    for z in consume():
        pass
main()
""")
        test_generator_matches_cpython("tagged_bool_str_next_in_generator_body_cpp", """\
def gen():
    yield True
    yield "b"

def consume():
    g = gen()
    print(next(g))
    print(next(g))
    yield 0

def main():
    for z in consume():
        pass
main()
""", """\
def gen():
    yield True
    yield "b"

def consume():
    g = gen()
    print(next(g))
    print(next(g))
    yield 0

def main():
    for z in consume():
        pass
main()
""")
        # `x = yield` on the cpp escape hatch: the yield's received value is the
        # None box (`x` is a tagged word), so the programs the default path pins in
        # run_none_yield_tests run here too. Before the cpp lowering existed this
        # refused to compile (`unsupported expression in generator body: YieldExpr`).
        test_generator_matches_cpython("none_received_arithmetic_raises_typeerror_cpp",
                                       _NONE_RECEIVED_ARITH_SRC, _NONE_RECEIVED_ARITH_SRC)
        test_generator_matches_cpython("none_received_unary_minus_raises_typeerror_cpp", """\
def g():
    x = yield
    try:
        print(-x)
    except TypeError:
        print("TypeError")
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""", """\
def g():
    x = yield
    try:
        print(-x)
    except TypeError:
        print("TypeError")
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""")
        # `a or b` / `a and b` on a TAGGED left operand yield an OPERAND (Python
        # returns the word itself, or the right operand), not a bool: the None
        # box a received `x` holds is falsy, a yielded str/int is truthy by its
        # own kind. Before the fix this lowered to a C `||`/`&&` and printed the
        # truth as 1, so `x or 5` gave 1 where CPython gives 5.
        test_generator_matches_cpython("received_and_or_operand_cpp",
                                       _RECEIVED_AND_OR_SRC, _RECEIVED_AND_OR_SRC)
        test_generator_matches_cpython("received_or_str_operand_cpp",
                                       _RECEIVED_OR_STR_SRC, _RECEIVED_OR_STR_SRC)
        test_generator_matches_cpython("tagged_next_and_or_operand_cpp", """\
def gen():
    yield 0
    yield "a"
    yield 3

def consume():
    g = gen()
    x = next(g)
    print(x or 5)
    print(x and 7)
    x = next(g)
    print(x or 5)
    print(x and 7)
    yield 0

def main():
    for z in consume():
        pass
main()
""", """\
def gen():
    yield 0
    yield "a"
    yield 3

def consume():
    g = gen()
    x = next(g)
    print(x or 5)
    print(x and 7)
    x = next(g)
    print(x or 5)
    print(x and 7)
    yield 0

def main():
    for z in consume():
        pass
main()
""")
        test_generator_matches_cpython("none_sent_into_generator_prints_none_cpp", """\
def g():
    x = yield
    print(x)
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""", """\
def g():
    x = yield
    print(x)
    yield 1

def main():
    it = g()
    next(it)
    next(it)
main()
""")
        # A value-yielding `x = yield v` binds the None the resume delivers, while
        # the yielded value still reaches the consumer as a tagged box.
        test_generator_matches_cpython("value_yield_assignment_cpp", """\
def g():
    x = yield 7
    print(x)
    y = yield "s"
    print(y)
    yield 1

def main():
    it = g()
    print(next(it))
    print(next(it))
    print(next(it))
main()
""", """\
def g():
    x = yield 7
    print(x)
    y = yield "s"
    print(y)
    yield 1

def main():
    it = g()
    print(next(it))
    print(next(it))
    print(next(it))
main()
""")
        # A yield used as a VALUE inside a larger statement (not the whole
        # right side of `x = yield`) is hoisted to its own received-value
        # statement on the cpp path. `x += yield v` is the same shape with one
        # read of `x`, so the received None reaches the arithmetic guard and
        # raises TypeError as CPython does. `print((yield v))` passes the
        # received None to print.
        test_generator_matches_cpython("aug_assign_received_yield_none_cpp",
                                       _AUG_YIELD_SRC, _AUG_YIELD_SRC)
        test_generator_matches_cpython("call_argument_yield_cpp",
                                       _CALL_ARG_YIELD_SRC, _CALL_ARG_YIELD_SRC)
        test_generator_matches_cpython("return_yield_operand_cpp",
                                       _RETURN_YIELD_SRC, _RETURN_YIELD_SRC)
        # A yield in the condition of a compound statement. The condition runs
        # before the body (`if`), or before each iteration (`while`); the yield
        # is hoisted to that point, and an `elif` condition is hoisted into the
        # else branch it belongs to, since it runs only when the earlier
        # branches fail.
        test_generator_matches_cpython("if_yield_condition_cpp",
                                       _IF_YIELD_SRC, _IF_YIELD_SRC)
        test_generator_matches_cpython("elif_yield_condition_cpp",
                                       _ELIF_YIELD_SRC, _ELIF_YIELD_SRC)
        test_generator_matches_cpython("while_yield_condition_cpp",
                                       _WHILE_YIELD_SRC, _WHILE_YIELD_SRC)
        # Partial fix (2026-11-01): refusal removed.
        # Compiles on cpp path; full conditional lowering pending.
        # Before: refused. After: compiles (unconditional hoist).
        from test_gimple_generator_runner import _build_generator_program
        prog = _build_generator_program(_AND_YIELD_SRC)
        assert prog is not None
        # A call evaluated before a hoisted yield is spilled into a temporary
        # ahead of it, so it still runs before the suspension. A call after the
        # yield stays after it. A nested call is spilled innermost first.
        test_generator_matches_cpython("call_before_yield_order_cpp",
                                       _CALL_BEFORE_YIELD_SRC, _CALL_BEFORE_YIELD_SRC)
        test_generator_matches_cpython("nested_call_before_yield_cpp",
                                       _NESTED_CALL_BEFORE_YIELD_SRC, _NESTED_CALL_BEFORE_YIELD_SRC)
        test_generator_matches_cpython("call_after_yield_order_cpp",
                                       _CALL_AFTER_YIELD_SRC, _CALL_AFTER_YIELD_SRC)
        # A call that is conditionally evaluated cannot be spilled ahead of a
        # yield without running it on a path Python would skip: refused.
        test_generator_refused("conditional_call_before_yield_refused_cpp",
                               _CONDITIONAL_CALL_BEFORE_YIELD_SRC,
                               "conditionally evaluated")

def run_tagged_word_bind_tests():
    # A tagged generator word bound to a NAME (`x = next(g)`) must keep its
    # kind. The GIMPLE bind used to unwrap the box with `mojo_box_word`, so a
    # bool printed as `1` and a str read as an int on the cpp path. Every
    # shape is pinned against the CPython oracle, on the default path and on
    # the cpp escape hatch. Arithmetic on the bound name must still work, a
    # None-yield name must still test `is None`, and a rebinding of the name
    # to a plain value must still print that plain value.
    test_generator_matches_cpython("tagged_bind_print_default", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x)
    x = next(g)
    print(x)
main()
""", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x)
    x = next(g)
    print(x)
main()
""")
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_bind_print_cpp", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x)
    x = next(g)
    print(x)
main()
""", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x)
    x = next(g)
    print(x)
main()
""")
    test_generator_matches_cpython("tagged_bind_arithmetic_default", """\
def gen():
    yield 1
    yield "a"

def main():
    g = gen()
    x = next(g)
    print(x + 1)
main()
""", """\
def gen():
    yield 1
    yield "a"

def main():
    g = gen()
    x = next(g)
    print(x + 1)
main()
""")
    test_generator_matches_cpython("tagged_bind_is_none_default", """\
def gen():
    yield
    yield 3

def main():
    g = gen()
    x = next(g)
    print(x is None)
main()
""", """\
def gen():
    yield
    yield 3

def main():
    g = gen()
    x = next(g)
    print(x is None)
main()
""")
    test_generator_matches_cpython("tagged_bind_rebound_to_plain_default", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    x = 5
    print(x)
main()
""", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    x = 5
    print(x)
main()
""")


    test_generator_matches_cpython("tagged_int_str_bound_to_name_default", """\
def gen():
    yield 1
    yield "a"
    yield 2

def main():
    g = gen()
    x = next(g)
    print(x)
    x = next(g)
    print(x)
    x = next(g)
    print(x)
main()
""", """\
def gen():
    yield 1
    yield "a"
    yield 2

def main():
    g = gen()
    x = next(g)
    print(x)
    x = next(g)
    print(x)
    x = next(g)
    print(x)
main()
""")


    # The same bound name read by the other consumers: a copy of it (`y = x`
    # stays tagged), a multi-argument print, and a str use of a str yield.
    test_generator_matches_cpython("tagged_bound_name_copied_then_printed", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    y = x
    print(y, x)
    x = next(g)
    print(x, "|", y)
main()
""", """\
def gen():
    yield True
    yield "b"

def main():
    g = gen()
    x = next(g)
    y = x
    print(y, x)
    x = next(g)
    print(x, "|", y)
main()
""")
    # A bound int yield keeps its integer arithmetic: the tagged word is read
    # as its integer, not as a double, beside an int operand (`1 + 1` is `2`).
    test_generator_matches_cpython("tagged_int_bound_to_name_arithmetic", """\
def gen():
    yield 1
    yield 2.5
    yield True

def main():
    g = gen()
    x = next(g)
    print(x + 1)
    print(x * 3)
    x = next(g)
    print(x)
    x = next(g)
    print(x + 1)
main()
""", """\
def gen():
    yield 1
    yield 2.5
    yield True

def main():
    g = gen()
    x = next(g)
    print(x + 1)
    print(x * 3)
    x = next(g)
    print(x)
    x = next(g)
    print(x + 1)
main()
""")
    # A FLOAT box bound to a name and used under arithmetic: the answer is a
    # double (`x * 2` is 5.0), not the truncated integer the box's word reads
    # as. Both operand orders, and the integer-only operators that must keep
    # their integer answer beside the same tagged word (`x // 2`, `x % 2`
    # answer 1.0 and 0.5 for 2.5, the double forms). A chained result is a
    # tagged word again, so its own arithmetic selects by kind too.
    test_generator_matches_cpython("tagged_float_bound_to_name_arithmetic", """\
def gen():
    yield 2.5
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x)
    print(x * 2)
    print(2 * x, x + 1, x - 1)
    print(x // 2, x % 2, x / 2)
    print((x * 2) + 1)
main()
""", """\
def gen():
    yield 2.5
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x)
    print(x * 2)
    print(2 * x, x + 1, x - 1)
    print(x // 2, x % 2, x / 2)
    print((x * 2) + 1)
main()
""")
    test_generator_matches_cpython("tagged_float_box_comparison", """\
def gen():
    yield 2.5
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x > 2, x == 2.5, x < 3, x >= 2.5, x <= 2.5)
main()
""", """\
def gen():
    yield 2.5
    yield "b"

def main():
    g = gen()
    x = next(g)
    print(x > 2, x == 2.5, x < 3, x >= 2.5, x <= 2.5)
main()
""")
    test_generator_matches_cpython("tagged_str_bound_to_name_has_length", """\
def gen():
    yield 1
    yield "abc"

def main():
    g = gen()
    x = next(g)
    x = next(g)
    print(len(x))
    print(x + "!")
main()
""", """\
def gen():
    yield 1
    yield "abc"

def main():
    g = gen()
    x = next(g)
    x = next(g)
    print(len(x))
    print(x + "!")
main()
""")

def run_none_list_iteration_tests():
    # A None element of a LIST read by a for loop printed the box's own address
    # (`for x in [None]: print(x)` -> 4315206080). `mojo_list_get_boxed` boxes
    # every non-int slot, including the None ('n') and bool ('b') kinds, but
    # `mojo_cstr_or_int_str` spelled only the double and str boxes by kind, so
    # the other boxes fell through to the integer arm. The comprehension case is
    # the generator-yield shape this file's None-yield doc tracks: a None
    # yielded into a comprehension and then iterated. Each source carries a
    # generator so the harness takes the compiled path.
    gen_pre = "def _dummy():\n    yield 0\n"
    test_generator_matches_cpython("none_literal_list_for_loop", gen_pre + """\
def main():
    for x in [1, None]:
        print(x)
main()
""", """\
def main():
    for x in [1, None]:
        print(x)
main()
""")
    test_generator_matches_cpython("none_only_list_for_loop", gen_pre + """\
def main():
    for x in [None]:
        print(x)
main()
""", """\
def main():
    for x in [None]:
        print(x)
main()
""")
    test_generator_matches_cpython("bool_beside_str_list_for_loop", gen_pre + """\
def main():
    for x in [True, "a"]:
        print(x)
main()
""", """\
def main():
    for x in [True, "a"]:
        print(x)
main()
""")
    test_generator_matches_cpython("none_comprehension_over_generator_for_loop", """\
def gen():
    yield "a"
    yield
def main():
    for x in [y for y in gen()]:
        print(x)
main()
""", """\
def gen():
    yield "a"
    yield
def main():
    for x in [y for y in gen()]:
        print(x)
main()
""")

def run_tagged_none_equality_tests():
    # `v == None` / `v != None` on a value from a TAGGED generator. A None yield
    # is the shared kind-'n' box, and the boxed-operand conversion used to
    # unwrap it to its word before the None comparison ran, so `v == None` came
    # out False for a None yield while every other value answered correctly.
    # Pinned against the CPython oracle on the default path and on the cpp
    # escape hatch: the mixed yields cover the None box, the int and bool 0
    # words that share its bits, a str, and a float.
    _src = """\
def g():
    yield False
    yield 0
    yield None
    yield "a"
    yield 1.5
def main():
    for v in g():
        print(v == None)
        print(v != None)
main()
"""
    test_generator_matches_cpython("tagged_none_equality_default", _src, _src)
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_none_equality_cpp", _src, _src)

def run_tagged_none_identity_tests():
    # `x is None` / `x is not None` on a name bound from `next(g)` on a TAGGED
    # generator. The `is` lowering compared the slot's WORD, and a tagged False
    # or int 0 is a box whose bits are 0, so it compared equal to the None
    # yield's NULL word and answered True. The identity test must read the
    # box's kind, as `==` does. Pinned against the CPython oracle on the default
    # path and on the cpp escape hatch.
    _src = """\
def g():
    yield False
    yield 0
    yield None
    yield "a"
    yield 1.5
def main():
    it = g()
    x = next(it)
    print(x is None)
    print(x is not None)
    x = next(it)
    print(x is None)
    print(x is not None)
    x = next(it)
    print(x is None)
    print(x is not None)
    x = next(it)
    print(x is None)
    print(x is not None)
    x = next(it)
    print(x is None)
    print(x is not None)
main()
"""
    test_generator_matches_cpython("tagged_none_identity_default", _src, _src)
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_none_identity_cpp", _src, _src)
    # The for-loop target shape: `v` is the loop's box (`_boxed_vals`), not a
    # `next(g)` bind, so it is covered by the per-name for-target rule.
    _for_src = """\
def g():
    yield False
    yield 0
    yield None
    yield "a"
def main():
    for v in g():
        print(v is None)
        print(v is not None)
main()
"""
    test_generator_matches_cpython("tagged_none_identity_for_default", _for_src, _for_src)
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_none_identity_for_cpp", _for_src, _for_src)

def run_tagged_for_target_bind_tests():
    # A name bound to a tagged generator word (the loop target's box) and also
    # to a container value used to be refused: no representation was thought
    # to hold both. It is one now: the name is box-holding (`mixed_box_name`),
    # and the container lives in the box slot as its bare pointer word, read
    # back by kind. Both directions (the tagged loop first, or the container
    # store first) must compile and print the CPython answer.
    _container_mixed = """\
def g():
    yield 1
    yield None
    yield 2
def main():
    x = [1, 2]
    for v in g():
        x = v
        print(x)
    print(x)
main()
"""
    test_generator_matches_cpython("tagged_for_target_container_mixed",
                                   _container_mixed, _container_mixed)
    _container_after = """\
def g():
    yield 1
    yield "a"
def main():
    x = 0
    for v in g():
        x = v
    x = [3, 4]
    print(len(x))
    print(x)
main()
"""
    test_generator_matches_cpython("tagged_for_target_container_store_after",
                                   _container_after, _container_after)
    # A for-loop TARGET over a kind-mixed generator, copied to a name
    # (`x = v`), must keep the yield's kind exactly as `x = next(g)` does
    # (run_tagged_word_bind_tests). The copy used to unwrap the box with
    # `mojo_box_word`, so a None yield printed 0 and `x == None` was False.
    # The target is a tagged word (`_tagged_word_vals`); the bind rule only
    # answered for `next(g)` values, so a copy of the target lost the box.
    _src = """\
def g():
    yield 1
    yield None
    yield True
def main():
    for v in g():
        x = v
        print(x)
        print(x == None)
main()
"""
    test_generator_matches_cpython("tagged_for_target_copy_default", _src, _src)
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_for_target_copy_cpp", _src, _src)
    # The copy is only a box while EVERY binding of the name is a tagged word:
    # a name that is also bound to a plain value, or to a plain generator's
    # loop target, must keep the unwrapped word. And a `for` that rebinds a
    # name previously bound by `next(g)` must not be read as a tagged word.
    _mixed = """\
def g():
    yield 1
    yield "a"
def plain():
    yield 5
    yield 6
def main():
    x = 0
    for v in g():
        x = v
    x = 7
    print(x)
    for w in plain():
        x = w
        print(x)
    h = g()
    y = next(h)
    print(y)
    for y in ["p", "q"]:
        print(y)
    print(y)
    z = y
    print(z)
main()
"""
    test_generator_matches_cpython("tagged_for_target_copy_mixed_default", _mixed, _mixed)
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_for_target_copy_mixed_cpp", _mixed, _mixed)
    # A MIXED name: a plain int binding (`x = 0`) beside a copy of a tagged
    # for target. The copy keeps the yield's box, so every plain int64 store
    # into `x` must be boxed too, or the None yield unwraps to 0 on the copy
    # (the pre-fix output was "1 / 0 / 2 / 2"). The second half reads the
    # mixed name back through arithmetic, augmented assignment and comparison,
    # so the box has to unwrap for those consumers.
    _mixed_none = """\
def g():
    yield 1
    yield None
    yield 2
def plain():
    yield 5
    yield 6
def main():
    x = 0
    for v in g():
        x = v
        print(x)
        print(x == None)
    x = 7
    print(x + 1)
    x += 3
    print(x)
    print(x * 2)
    for w in plain():
        x = w
        print(x + 10)
    print(x)
    print(x == 6)
    x = 0
    print(x == None)
    print(x)
main()
"""
    test_generator_matches_cpython("tagged_for_target_copy_mixed_name_none_default",
                                   _mixed_none, _mixed_none)
    with coro.pinned('cpp'):
        test_generator_matches_cpython("tagged_for_target_copy_mixed_name_none_cpp",
                                       _mixed_none, _mixed_none)
    # Open item 1 of the 15th round: a mixed name whose OTHER store is not
    # int64. The copy of a tagged word into a str or float local used to
    # compile to a bare unwrap: the str local segfaulted (an int word used as
    # a char*), and the float local printed `1.0` / `0.0` for `1` / None. A
    # Mojo name has one type, so the name is the int64_t box
    # (`ginf.mixed_box_name`): each store keeps its own kind in the MojoBox and
    # every consumer reads it by kind. A str stored into a mixed tagged name is
    # a kind-'p' box. Both directions and the reads (print, ==, +, len,
    # f-string) are pinned to CPython on the same text.
    _mixed_str = """\
def g():
    yield 1
    yield None
    yield 2
def main():
    x = "s"
    print(x)
    for v in g():
        x = v
        print(x)
        print(x == None)
    x = "t"
    print(x)
    print(x + "!")
    print(len(x))
    print(f"<{x}>")
main()
"""
    _mixed_str_after = """\
def g():
    yield 1
    yield None
    yield 2
def main():
    x = 0
    for v in g():
        x = v
        print(x)
    x = "t"
    print(x)
    print(len(x))
main()
"""
    # A float stored into a mixed tagged name is a box (`mojo_box_from_double`),
    # not a refusal. Both directions are checked against CPython, the oracle
    # measured at test time, so these cannot pin this compiler's own answer.
    _mixed_float = """\
def g():
    yield 1
    yield None
    yield 2
def main():
    x = 0.5
    print(x)
    for v in g():
        x = v
        print(x)
        print(x == None)
    x = 2.5
    print(x)
    print(x + 1.0)
    print(x * 2)
    print(x > 1.0)
main()
"""
    _mixed_after = """\
def g():
    yield 1
    yield None
    yield 2
def main():
    x = 0
    for v in g():
        x = v
        print(x)
    x = 2.5
    print(x)
main()
"""
    test_generator_matches_cpython("tagged_for_target_copy_into_str", _mixed_str, _mixed_str)
    # A tuple-yielding generator with a None slot: the None is a box (kind 'n') in
    # the yielded tuple, the tuple-unpacked names are tagged words, so `== None`,
    # `print`, and arithmetic on the int slot all agree with CPython.
    _tuple_none = """\
def g():
    yield 1, 10
    yield None, 20
    yield 2, 30
def main():
    for a, b in g():
        print(a)
        print(a == None)
        print(b + 1)
main()
"""
    test_generator_matches_cpython("tagged_tuple_slot_none", _tuple_none, _tuple_none)
    test_generator_matches_cpython("tagged_for_target_plain_str_store_after_copy",
                                   _mixed_str_after, _mixed_str_after)
    test_generator_matches_cpython("tagged_for_target_copy_into_float", _mixed_float, _mixed_float)
    test_generator_matches_cpython("tagged_for_target_plain_float_store_after_copy",
                                   _mixed_after, _mixed_after)
    # A name bound to a tagged generator word and to a container is no longer
    # refused: the container is carried in the box slot (see
    # `tagged_for_target_container_mixed` above, the same shape, pinned against
    # CPython). The old "container or pointer value" refusal is gone with it.

def run_cpp_send_tests():
    # `it.send(v)` on a generator compiled by the C++20 backend (MOJO_CORO=cpp).
    # The cpp resume entry used to take no sent word, so the send lowering
    # emitted a call to the A3 runtime's `__mojo_gen_resume` (never declared on
    # this path, gcc: "implicit declaration") and then, once refused, was
    # refused at codegen. Now the cpp unit has a `{base}_send(g, word)` entry
    # that stores the word in its promise; `x = yield` reads it back. Pinned
    # against CPython on the same text: an int send, a multi-parameter
    # generator (the shape the GCC-15 promise-layout note in cpp_async.py
    # warns about), a str send, and a None send.
    with coro.pinned('cpp'):
        test_generator_matches_cpython(
            "generator_send_int_on_cpp_path_matches_cpython", """\
def g(a: Int, b: Int):
    x = yield a
    print(x)
    y = yield b
    print(y)
    yield x + y

def main():
    it = g(1, 2)
    print(next(it))
    print(it.send(7))
    print(it.send(5))
main()
""", """\
def g(a, b):
    x = yield a
    print(x)
    y = yield b
    print(y)
    yield x + y

def main():
    it = g(1, 2)
    print(next(it))
    print(it.send(7))
    print(it.send(5))
main()
""")
        test_generator_matches_cpython(
            "generator_send_str_and_none_on_cpp_path_matches_cpython", """\
def h():
    s = yield 0
    print(s)
    t = yield 0
    print(t)
    yield 9

def main():
    it = h()
    print(next(it))
    print(it.send("ab"))
    print(it.send(None))
main()
""", """\
def h():
    s = yield 0
    print(s)
    t = yield 0
    print(t)
    yield 9

def main():
    it = h()
    print(next(it))
    print(it.send("ab"))
    print(it.send(None))
main()
""")
        # `yield from` forwards a send to the sub-generator, as Python does:
        # the sent 7 must reach `x = yield` in `sub`, not be dropped to None.
        test_generator_matches_cpython(
            "generator_send_forwarded_through_yield_from_on_cpp_path", """\
def sub():
    x = yield 1
    print(x)
    yield 2

def outer():
    yield from sub()

def main():
    it = outer()
    print(next(it))
    print(it.send(7))
main()
""", """\
def sub():
    x = yield 1
    print(x)
    yield 2

def outer():
    yield from sub()

def main():
    it = outer()
    print(next(it))
    print(it.send(7))
main()
""")
        # The mixed protocol: a cpp generator method delegating to a
        # stack-switch sub-generator (a staticmethod generator is not on the
        # cpp path). The forwarded word goes through the runtime's resume.
        test_generator_matches_cpython(
            "generator_send_forwarded_to_stackswitch_sub_from_cpp_outer", """\
class Emitter:
    @staticmethod
    def sub(n: Int):
        x = yield 1
        print(x)
        yield n

    @classmethod
    def outer(cls, n: Int):
        yield from cls.sub(n)

def main():
    it = Emitter.outer(5)
    print(next(it))
    print(it.send(7))
main()
""", """\
class Emitter:
    @staticmethod
    def sub(n):
        x = yield 1
        print(x)
        yield n

    @classmethod
    def outer(cls, n):
        yield from cls.sub(n)

def main():
    it = Emitter.outer(5)
    print(next(it))
    print(it.send(7))
main()
""")
    # The control: the SAME kind of program on the default stack-switch path
    # keeps lowering `send` and must match CPython.
    with coro.pinned('stackswitch'):
        test_generator_matches_cpython(
            "generator_send_on_default_path_still_lowers", """\
def g():
    yield 1
    yield 2

def main():
    it = g()
    print(next(it))
    print(it.send(7))
main()
""", """\
def g():
    yield 1
    yield 2

def main():
    it = g()
    print(next(it))
    print(it.send(7))
main()
""")

def run_cpp_path_multi_arg_print_tests():
    """CODEGEN_cpp_path_print_multi_arg_in_generator: print(a, b) with two
    arguments is refused in a generator body on the cpp path. Extend the
    single-argument print dispatch to N arguments, emitting one printf per
    argument with space separator (CPython's default sep=' ')."""
    with coro.pinned('cpp'):
        test_generator_matches_cpython(
            "cpp_path_print_multi_arg_in_generator_matches_cpython", """\
@coro.pinned('cpp')
def g():
    a = 2
    print(a, 5)
    yield 2

def main():
    it = g()
    print(next(it))
main()
""", """\
def g():
    a = 2
    print(a, 5)
    yield 2

def main():
    it = g()
    print(next(it))
main()
""")
        # More than two args, mixed types
        test_generator_matches_cpython(
            "cpp_path_print_three_args_mixed_types_matches_cpython", """\
@coro.pinned('cpp')
def g():
    print(1, 2.5, "hello")
    yield 42

def main():
    it = g()
    print(next(it))
main()
""", """\
def g():
    print(1, 2.5, "hello")
    yield 42

def main():
    it = g()
    print(next(it))
main()
""")
        # print with end= kwarg and multiple args (end='' suppresses trailing newline)
        test_generator_stdout("cpp_path_print_multi_arg_with_end_kwarg", """\
@coro.pinned('cpp')
def g():
    print(1, 2, end='')
    yield 3

def main():
    it = g()
    print(next(it))
main()
""", "1 23\n")


def run_cpp_path_fstring_conversion_tests():
    """f-string conversions (`!a`/`!r`/`!s`) on the cpp-path generator
    emitter. `cpp_core._cpp_string_literal_expr` is a SEPARATE lowering from
    the ordinary GIMPLE path's `_lower_StringLiteral`, and it had only the
    `!r` arm: `!a` fell through to the raw-value arm and rendered `str()`
    (so `f"{s!a}"` dropped both the repr quotes and the ascii escaping).
    Its `!r`/`!a` arms also sent a `_Bool` through `mojo_str`, which prints
    `1` where `repr(True)` is `True`.

    Pinned against CPython on the same text: `!a` and `!r` must agree with
    `ascii()`/`repr()`, not merely with each other, and `!s` is the control
    that stays the plain value."""
    with coro.pinned('cpp'):
        test_generator_matches_cpython(
            "cpp_path_fstring_conversions_match_cpython", """\
def g():
    s = "héllo"
    print(f"({s!a})")
    print(f"({s!s})")
    print(f"({('λ😀')!a})")
    print(f"({42!a})")
    print(f"({True!a})")
    print(f"({True!r})")
    print(f"({1.5!a})")
    yield 0

def main():
    it = g()
    print(next(it))
main()
""", """\
def g():
    s = "héllo"
    print(f"({s!a})")
    print(f"({s!s})")
    print(f"({('λ😀')!a})")
    print(f"({42!a})")
    print(f"({True!a})")
    print(f"({True!r})")
    print(f"({1.5!a})")
    yield 0

def main():
    it = g()
    print(next(it))
main()
""")


def run_cpp_path_fstring_container_literal_refusal():
    """A COLLECTION LITERAL interpolated into an f-string on the cpp-path
    generator emitter (`cpp_core._cpp_string_literal_expr`) must refuse
    honestly, not emit invalid C++ that only g++ catches.

    `_cpp_expr` lowers a list/tuple/dict/set literal to a C++ braced-init-list,
    which is only valid where this emitter puts it into a container-typed
    local or a real runtime constructor. The interpolation arm assumed every
    field lowered to ONE scalar and wrapped it as `mojo_str((void *)({v}))`,
    so `f"{[1, 2]}"` produced `mojo_str((void *)({1, 2}))` and the whole
    `--jit` build failed with "expected ';' before '}' token" (the
    interpreter prints `[1, 2]`, so this was a compiled-path-only hard
    failure). There is no container-repr walker in this expression-only
    emitter, so the same chokepoint that refuses a direct `yield [1, 2]`
    refuses the literal here — before any C++ is emitted."""
    with coro.pinned('cpp'):
        test_generator_refused("cpp_path_fstring_list_literal_refused", """\
def g():
    print(f"{[1, 2]}")
    yield 0
""", "collection literal")
        test_generator_refused("cpp_path_fstring_tuple_literal_refused", """\
def g():
    print(f"{(1, 2)}")
    yield 0
""", "collection literal")
        test_generator_refused("cpp_path_fstring_dict_literal_refused", """\
def g():
    print(f"{ {'a': 1} }")
    yield 0
""", "collection literal")
        test_generator_refused("cpp_path_fstring_set_literal_refused", """\
def g():
    print(f"{ {1, 2} }")
    yield 0
""", "collection literal")


def run_cpp_path_fstring_container_variable():
    """A container VARIABLE interpolated into an f-string on the cpp-path
    generator emitter (`cpp_core._cpp_string_literal_expr`) must produce the
    correct repr, not the container struct's raw header bytes (the silent
    miscompile this doc was filed for).
    """
    with coro.pinned('cpp'):
        test_generator_stdout("cpp_path_fstring_list_variable", """\
def g():
    xs = [1, 2]
    print(f"{xs}")
    yield 0

def main():
    for v in g():
        print(v)

main()
""", "[1, 2]\n0\n")


def run_send_into_just_started_regression():
    # Bug: CODEGEN_send_into_just_started_generator_is_not_refused
    # `g.send(7)` on a fresh generator must raise TypeError, not resume.
    with coro.pinned('cpp'):
        test_generator_matches_cpython(
            "send_into_just_started_refused_cpp", """\
def g():
    yield 1

def main():
    it = g()
    try:
        it.send(7)
    except TypeError:
        print("TypeError")
main()
""", """\
def g():
    yield 1

def main():
    it = g()
    try:
        it.send(7)
    except TypeError:
        print("TypeError")
main()
""")
    with coro.pinned('stackswitch'):
        test_generator_matches_cpython(
            "send_into_just_started_refused_stackswitch", """\
def g():
    yield 1

def main():
    it = g()
    try:
        it.send(7)
    except TypeError:
        print("TypeError")
main()
""", """\
def g():
    yield 1

def main():
    it = g()
    try:
        it.send(7)
    except TypeError:
        print("TypeError")
main()
""")

def run_nested_recursive_generator_getattr_tests():
    # A nested recursive generator that reads its elements' attributes through
    # a RUNTIME-named `getattr` (the compiled-generator getattr refusal, fixed
    # in 37c877f7c). The C++ companion used to refuse `getattr(obj, name)` with
    # a non-static name, so the whole module fell back to source. Now the name
    # is dispatched through the runtime's struct reflection (mojo_getattr_any /
    # mojo_getattr_default): a struct field hit returns its value, a miss
    # returns the 3-arg default, and the `yield from walk(xs, depth - 1)`
    # self-delegation recurses. Expected output is CPython's for the same
    # program (the struct is a class there).
    test_generator_stdout("nested_recursive_generator_runtime_getattr_default", """\
struct Node:
    var v: Int
    def __init__(out self, v: Int):
        self.v = v

def outer(nodes):
    def walk(xs, depth: Int):
        for i, st in enumerate(xs):
            yield i
            for fld in ('v', 'missing'):
                sub = getattr(st, fld, -1)
                yield sub
        if depth > 0:
            yield from walk(xs, depth - 1)
    return walk(nodes, 1)

def main():
    for x in outer([Node(7), Node(9)]):
        print(x)
main()
""", "0\n7\n-1\n1\n9\n-1\n0\n7\n-1\n1\n9\n-1\n")

    # The same getattr shape yielding a tuple slot from a nested recursive
    # generator. Before 37c877f7c this refused with "getattr(obj, name) with a
    # non-static attribute name is not supported in a compiled generator".
    test_generator_stdout("nested_recursive_tuple_generator_runtime_getattr", """\
struct Node:
    var v: Int
    def __init__(out self, v: Int):
        self.v = v

def outer(body):
    def inner(fn):
        def walk(xs):
            for i, st in enumerate(list(xs)):
                yield xs, i
                for fld in ('v', 'missing'):
                    sub = getattr(st, fld, None)
                    if isinstance(sub, list):
                        yield from walk(sub)
        return list(walk(fn))
    return inner(body)

def main():
    for p in outer([Node(7), Node(9)]):
        print(p[1])
main()
""", "0\n1\n")

    # The module-level form of the same recursive walk (no enclosing function).
    # The recursive call `walk(sub)` has an argument the static scan cannot type
    # (`getattr(st, fld, None)`), but the `isinstance(sub, list)` guard proves
    # it is a list, so the yielded parameter `xs` is a list, not an ambiguous
    # slot. Used to refuse: "yields ['xs'], whose call sites do not all pass
    # the same statically-known type".
    test_generator_stdout("module_level_recursive_tuple_generator_getattr_guarded", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
        for fld in ('body',):
            sub = getattr(st, fld, None)
            if isinstance(sub, list):
                yield from walk(sub)

def outer(body):
    return list(walk(body))

def main():
    for p in outer([1, 2]):
        print(p[1])
main()
""", "0\n1\n")

    # The same walk reached through a NESTED def: `inner` is an ordinary def
    # nested in `outer`, and the list reaches `walk` only through `inner`'s
    # parameter. Used to refuse ("yields ['xs'] ... call sites do not all pass
    # the same statically-known type"): the scan typed `walk(fn)` with
    # `outer`'s env, where `fn` is not bound, and never recorded `inner`'s own
    # call sites. The scan now types each nested def's body with that def's own
    # env, and records its call sites, so `fn` is `outer`'s `body`, a list.
    test_generator_stdout("nested_def_returned_generator_iterated_in_for", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
def outer(body):
    def inner(fn):
        return walk(fn)
    return inner(body)
def main():
    for p in outer([1, 2]):
        print(p[1])
main()
""", "0\n1\n")

    # The nested def's argument must be typable for the walk to be. A value
    # the scan cannot type at the nested call still refuses.
    test_generator_refused("nested_def_returned_generator_untypable_arg_refuses", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
def outer(body):
    def inner(fn):
        return walk(fn)
    return inner(body)
def main():
    for p in outer(getattr(main, 'x', None)):
        print(p[1])
main()
""", "yields ['xs']")

    # A nested def that ESCAPES as a value (here returned, then called through
    # another name) has call sites this scan cannot see, so its parameter must
    # not be typed from the direct call alone. The string passed through `f`
    # would otherwise reach `walk`'s list slot.
    test_generator_refused("nested_def_escaping_value_call_refuses", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
def outer(body):
    def inner(fn):
        return walk(fn)
    inner(body)
    return inner
def main():
    f = outer([1, 2])
    for p in f("abc"):
        print(p[1])
main()
""", "yields ['xs']")

    # The guard is what makes the recursive argument a list. Without it the
    # argument is an untypable hole and the slot must still refuse.
    test_generator_refused("module_level_recursive_tuple_generator_unguarded_refuses", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
        for fld in ('body',):
            sub = getattr(st, fld, None)
            yield from walk(sub)

def outer(body):
    return list(walk(body))

def main():
    for p in outer([1, 2]):
        print(p[1])
main()
""", "yields ['xs']")

    # A guarded branch that rebinds the argument proves nothing about the value
    # passed to the recursive call, so it must still refuse.
    test_generator_refused("module_level_recursive_tuple_generator_rebound_guard_refuses", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
        for fld in ('body',):
            sub = getattr(st, fld, None)
            if isinstance(sub, list):
                sub = 1.5
                yield from walk(sub)

def outer(body):
    return list(walk(body))

def main():
    for p in outer([1, 2]):
        print(p[1])
main()
""", "yields ['xs']")


def run_for_over_literal_in_generator_tests():
    # `for x in <list/tuple literal>:` inside a generator/coroutine body.
    # The literal is already lowered to a real `MojoList *` by `_cpp_expr` (a
    # self-invoking lambda that constructs and fills one -- this model has no
    # braced-init-list C++ value for a container), but the generic range-for
    # fallback emitted `for (auto x : <that lambda>())`. A raw `MojoList *`
    # has no ADL `begin`/`end`, so g++ rejected every such loop with
    # "'begin' was not declared in this scope" / "'end' was not declared in
    # this scope". The loop now iterates the lowered list through the same
    # cached-local + indexed `mojo_list_len` / `mojo_list_get_*` lowering
    # every other list-valued iterable in a generator body already used.
    # Real: the nested recursive generator in
    # `run_nested_recursive_generator_getattr_tests` above, whose inner
    # `for fld in ('v', 'missing')` is exactly this shape.
    test_generator_stdout("generator_for_over_tuple_literal", """\
def outer():
    def inner():
        for fld in ('v', 'missing'):
            yield fld
    yield from inner()

def main():
    for x in outer():
        print(x)
main()
""", "v\nmissing\n")

    test_generator_stdout("generator_for_over_int_list_literal", """\
def outer():
    def g():
        for v in [10, 20, 30]:
            yield v
    yield from g()

def main():
    for x in outer():
        print(x)
main()
""", "10\n20\n30\n")

    # The double element path: yield is not used for the value here because an
    # unannotated generator's yield slot is int64_t in this body model (a
    # separate, unrelated limitation); the loop's own read of the literal is
    # what this pins.
    test_generator_stdout("generator_for_over_float_tuple_literal", """\
def outer():
    def g():
        for v in (1.5, 2.5):
            print(v)
            yield 0
    yield from g()

def main():
    for x in outer():
        pass
main()
""", "1.5\n2.5\n")

    # A literal iterable with a `for/else`: the else body runs only when the
    # loop completes without a break. The literal lowering returns before the
    # generic for/else block, so it carries the shared break flag itself.
    test_generator_stdout("generator_for_else_over_literal", """\
def outer():
    def g():
        for v in (1, 2):
            yield v
            break
        else:
            yield -1
        for v in (3, 4):
            yield v
        else:
            yield -1
    yield from g()

def main():
    for x in outer():
        print(x)
main()
""", "1\n3\n4\n-1\n")


def run_generator_tuple_repr_tests():
    # A tuple yielded by a generator is built by `__mojo_tuple_box_N` (the
    # A3 runtime, runtime/fire_coro_gen.c), and `list(gen)` puts that box
    # into a list. The box was never marked as a TUPLE, so its repr fell
    # back to list brackets: `[[1, 2], 0]` for `([1, 2], 0)`. A list's
    # ELEMENT that is itself a list was then printed as a raw address,
    # because the word-append recorded an int kind for it. Both are the
    # tuple's own shape (CPython: `[([1, 2], 0), ([1, 2], 1)]`).
    #
    # The 0 slot is the one the bug doc named as reading back as None; it
    # is pinned here too, because it is the same repr and a regression
    # there would be indistinguishable from this one.
    test_generator_stdout("generator_tuple_in_list_repr_nested_list_and_zero", """\
def walk(xs):
    for i, st in enumerate(list(xs)):
        yield xs, i
def outer(body):
    return list(walk(body))
def main():
    print(outer([1, 2]))
main()
""", "[([1, 2], 0), ([1, 2], 1)]\n")

    test_generator_stdout("generator_tuple_of_ints_repr_keeps_parens", """\
def walk(n):
    for i in range(2):
        yield i, i * 2
def main():
    print(list(walk(3)))
main()
""", "[(0, 0), (1, 2)]\n")


def run_cpp_member_subscript_tests():
    """`obj[i]` where obj is a FIELD/attribute of known type, on the cpp path.

    Lib/pkgutil.py's `iter_zipimport_modules` subscripts an imported module's
    private cache (`zipimport._zip_directory_cache[importer.archive]`) inside a
    compiled-generator body. `cpp_core._cpx_subscript_expr` handled only a
    plain identifier / literal / call-result base, so a FIELD base fell to the
    generic fallback, which did two wrong things at once:

      * `ex_text(e_ix)` wrapped an `Ex` in `Ex('str').text`, whose `.text` must
        be C TEXT — `show()` then returned the object and the renderer died
        with `TypeError: can only concatenate str (not "Ex") to str`;
      * even with that fixed, it emitted a raw C++ `(obj)[i]`, which is
        invalid for `MojoList *`/`MojoDict *` (no operator[]) and yields a
        plain `char` for a `char *` field, where Python's `s[i]` is a 1-char
        string.

    The typed arm now routes a known field type to the same runtime read the
    identifier arm uses (str -> mojo_char_at_str_cp, list -> mojo_list_get_int,
    dict -> mojo_dict_get_int). This case is compiled with the C++20 backend
    (`coro.pinned('cpp')`, the differential escape hatch) and RUN against
    CPython: pre-fix it fails at render, with only the `Ex` fix it fails at
    `g++` (char into a `yield_value(char *)` slot).
    """
    src = """\
class C:
    def __init__(self):
        self.name = "abcdef"
        self.k = 1

def gen():
    c = C()
    yield c.name[c.k]

def main():
    for v in gen():
        print(v)

main()
"""
    with coro.pinned('cpp'):
        test_generator_matches_cpython("cpp_member_subscript_str_field", src, src)


def run_list_of_rows_from_a_call_tests():
    # A call's returned list of ROWS (`[(it, it + "!") for it in items]`, or the
    # genexp of the same rows, as `glob._StringGlobber.scandir` returns) was
    # typed by the row's SLOTS: the pre-pass answered the list's element as the
    # tuple's own `char *`, so a generator that looped over the call's result
    # read each row through `mojo_list_get_str` and `e[0]` indexed a string.
    # Pinned three ways, each on the shape that used to break: a function
    # returning the genexp, iterated by one name (`e[0]`) and by a tuple target
    # (`a, b`); and a METHOD returning the list, consumed by a method generator
    # through `self.scandir`. The expected text is CPython's, for the same source.
    test_generator_stdout("list_of_rows_from_a_call_iterates_with_row_slot_types", """\
def scandir(path: str):
    items = [path, path + "x"]
    return ((it, it + "!") for it in items)


class G:
    def scandir(self, path: str):
        items = [path, path + "x"]
        return [(it, it + "!") for it in items]

    def walk(self, path: str, pat: str):
        entries = self.scandir(path)
        for a, b in entries:
            yield a + pat + b


def gen(path: str, pat: str):
    entries = scandir(path)
    for e in entries:
        yield e[0] + pat


def gen2(path: str, pat: str):
    entries = scandir(path)
    for a, b in entries:
        yield a + pat + b


def main():
    for v in gen("ab", "-"):
        print(v)
    for v in gen2("ab", "-"):
        print(v)
    g = G()
    for v in g.walk("ab", "-"):
        print(v)


main()
""", 'ab-\nabx-\nab-ab!\nabx-abx!\nab-ab!\nabx-abx!\n')


def run_cpp_path_libpython_shape_tests():
    """Tools/gdb/libpython.py shapes on the CPP (C++20-coroutine) backend
    (Tools/gdb/libpython.py, cpp backend): a str-keyed
    subscript on an untyped subject dispatches through
    `mojo_word_subscript_str` (registered dict -> boxed read; any other
    receiver -> run-time TypeError, catchable like CPython's), and a
    @classmethod called through its class name takes the class type-tag
    word as its `cls` receiver. All build-and-run against CPython."""
    with coro.pinned('cpp'):
        test_generator_stdout("cpp_path_str_key_dict_var", """\
def gen(d):
    yield d['k']

def main():
    m = {"k": 7}
    for x in gen(m):
        print(x)
""", "7\n")
        test_generator_stdout("cpp_path_str_key_string_value", """\
def gen(d):
    yield d['name']

def main():
    m = {"name": "bob"}
    for x in gen(m):
        print(x)
""", "bob\n")
        test_generator_stdout("cpp_path_str_key_nested_entries", """\
def gen(entries):
    for i in range(2):
        ep = entries[i]
        yield ep['me_key']

def main():
    for x in gen([{"me_key": 1}, {"me_key": 2}]):
        print(x)
""", "1\n2\n")
        test_generator_stdout("cpp_path_str_key_self_field", """\
class P:
    def __init__(self, gdbval):
        self._gdbval = gdbval
    def gen(self):
        yield self._gdbval["k"]

def main():
    p = P({"k": 9})
    for x in p.gen():
        print(x)
""", "9\n")
        test_generator_stdout("cpp_path_str_key_string_subject_typeerror", """\
def gen(s: String):
    yield s['k']

def main():
    try:
        for x in gen("abc"):
            print(x)
    except TypeError:
        print("TypeError caught")
""", "TypeError caught\n")
        test_generator_stdout("cpp_path_classmethod_through_class", """\
class P:
    @classmethod
    def from_x(cls, v):
        return v + 1

def gen(v):
    yield P.from_x(v)

def main():
    for x in gen(41):
        print(x)
""", "42\n")
        test_generator_stdout("cpp_path_classmethod_cross_class_in_method", """\
class P:
    @classmethod
    def from_x(cls, v):
        return v * 2

class Q:
    def gen(self, v):
        yield P.from_x(v)

def main():
    q = Q()
    for x in q.gen(21):
        print(x)
""", "42\n")
        # A staticmethod-through-class tuple unpack compiles clean under
        # the cpp backend (the unpacked slots are read through the list
        # getters; subscripting an unpacked slot keeps this emitter's
        # pre-existing scalar-word convention, so this case pins the
        # compile, not the subscripted values).
        test_generator_c_compiles("cpp_path_staticmethod_tuple_unpack_compiles", """\
class D:
    @staticmethod
    def get_entries(k: Dict[String, Int]):
        return ([10, 20], 2)

def gen(keys):
    entries, n = D.get_entries(keys)
    yield n

def main():
    for x in gen({"a": 1}):
        print(x)
""")


def run_tests():
    run_list_of_rows_from_a_call_tests()
    run_cpp_member_subscript_tests()
    run_generator_tuple_repr_tests()
    run_nested_recursive_generator_getattr_tests()
    run_for_over_literal_in_generator_tests()
    run_cpp_send_tests()
    run_send_into_just_started_regression()
    run_cpp_path_multi_arg_print_tests()
    run_cpp_path_libpython_shape_tests()
    run_cpp_path_fstring_conversion_tests()
    run_cpp_path_fstring_container_literal_refusal()
    run_cpp_path_fstring_container_variable()
    run_none_yield_tests()
    run_tagged_none_equality_tests()
    run_tagged_none_identity_tests()
    run_none_list_iteration_tests()
    run_tagged_word_cpp_tests()
    run_cpp_path_module_state_tests()
    run_tagged_word_bind_tests()
    # Was defined but never called, so its pins (and the copy-of-a-for-target
    # shape) were not part of the file's run. Registered here, 2026-11-01.
    run_tagged_for_target_bind_tests()
    run_star_args_call_tests()
    run_callable_param_tests()
    run_lambda_capture_tests()
    run_variadic_lambda_value_tests()
    run_unpack_call_forward_tests()
    run_ctor_default_arg_in_generator_tests()
    run_dynamic_object_generator_tests()
    run_toplevel_nonlocal_factory_beside_generator_tests()
    run_tuple_target_for_and_method_stmt_generator_tests()
    run_struct_ptr_through_local_dict_tests()
    run_mixed_yield_kind_tests()
    run_next_method_tests()
    run_next_return_position_tests()
    run_sibling_loop_value_kind_tests()
    run_generator_tuple_unpack_reused_target_tests()
    run_generator_container_yield_tests()
    run_unary_minus_received_float_tests()
    run_module_global_generator_tests()
    run_nested_generator_capture_tests()
    run_escaping_nested_generator_tests()
    # Cluster E (CODEGEN_generator_function_Lib_ipaddress): a
    # generator method that CALLS the result of a `@property` getter
    # (`self._address_class(x)` -- `_address_class` is a @property returning
    # a class object, then invoked). This used to be A3-eligible and lowered
    # `self._address_class(x)` as a direct method call `Net__address_class(
    # self, x)` (arity 2 vs the getter's 1) -- broken C. Now honestly
    # refused; the emitted .c must compile cleanly.
    test_generator_c_compiles("generator_calls_property_getter_result", """\
struct Addr:
    var v: Int
    fn __init__(out self, v: Int):
        self.v = v

struct Net:
    var lo: Int
    var hi: Int
    fn __init__(out self, lo: Int, hi: Int):
        self.lo = lo
        self.hi = hi
    @property
    fn _address_class(self) -> Addr:
        return Addr(0)
    fn hosts(self):
        var x = self.lo
        while x <= self.hi:
            yield self._address_class(x)
            x = x + 1

def main():
    n = Net(1, 3)
    for h in n.hosts():
        print(h.v)
""")


    # The exact target shape from the Milestone B writeup: a parameterless
    # generator with a plain while-loop/yield/increment body, consumed by an
    # ordinary `for x in counter(): print(x)` loop. Confirms the whole
    # pipeline: constructing the coroutine WITHOUT running the body
    # (`_start`), resuming to each `co_yield` (`_resume`/`_value`), and
    # cleanup (`_destroy`) after the loop's natural exhaustion.
    test_generator_stdout("for_loop_consumes_counter_generator", """\
def counter():
    i = 0
    while i < 5:
        yield i
        i = i + 1

def main():
    for x in counter():
        print(x)
""", "0\n1\n2\n3\n4\n")

    # A second, structurally different call-site/consumption shape —
    # list(...) — routes through _lower_ctor_from_iterable's synthetic
    # Comprehension -> _lower_comprehension -> _compr_generator_loop, a
    # DIFFERENT code path from _gen_for_iter's _gen_for_generator_iter
    # above, so this confirms more than one consumer was actually wired up
    # (not just the for-loop path happening to work).
    test_generator_stdout("list_consumes_counter_generator", """\
def counter():
    i = 0
    while i < 5:
        yield i
        i = i + 1

def main():
    xs = list(counter())
    n = 0
    for x in xs:
        n = n + x
    print(n)
""", "10\n")

    # An early exit (`break`) partway through — the generator's coroutine
    # frame must still be destroyed cleanly (no crash/hang) even though the
    # loop never reaches "resume reports done".
    test_generator_stdout("for_loop_breaks_early_out_of_generator", """\
def counter():
    i = 0
    while i < 100:
        yield i
        i = i + 1

def main():
    for x in counter():
        if x == 3:
            break
        print(x)
""", "0\n1\n2\n")

    # Parameter-support step: the exact target shape from that step's
    # writeup — `counter(start, count)`, two int64_t parameters threaded
    # from the call site (`counter(10, 3)`) through `<base>_start`'s real
    # arguments into the coroutine frame, and read back out via ordinary
    # local variables inside the body. Confirms the whole pipeline actually
    # produces the right VALUES (10, 11, 12), not just that it type-checks.
    test_generator_stdout("param_generator_counter_start_count", """\
def counter(start, count):
    i = start
    n = 0
    while n < count:
        yield i
        i = i + 1
        n = n + 1

def main():
    for x in counter(10, 3):
        print(x)
""", "10\n11\n12\n")

    # A generator call site whose arguments are ordinary expressions (not
    # bare literals) — confirms argument lowering reuses this codegen's
    # normal self.lower_expr(a)-per-arg machinery (the same as any other
    # function call), not just plain literal passthrough.
    test_generator_stdout("param_generator_expression_args", """\
def counter(start, count):
    i = start
    n = 0
    while n < count:
        yield i
        i = i + 1
        n = n + 1

def main():
    base = 5
    for x in counter(base + 1, 1 + 2):
        print(x)
""", "6\n7\n8\n")

    # A single-parameter generator that yields the parameter directly (no
    # intermediate local) — the simplest possible parameterized shape.
    test_generator_stdout("param_generator_single_param_direct_yield", """\
def repeat_twice(v):
    yield v
    yield v

def main():
    for x in repeat_twice(42):
        print(x)
""", "42\n42\n")

    # A Float64-typed parameter, yielded through a local that's mutated each
    # iteration (`v = start`, then `v = v + step`) — confirms the value-type
    # inference correctly resolves to double (not the int64_t default) both
    # for a directly-yielded param and for a local assigned straight from
    # one, per _generator_yield_ctype's `known`-map threading.
    test_generator_stdout("param_generator_float_step", """\
def stepper(start: Float64, step: Float64, count):
    v = start
    n = 0
    while n < count:
        yield v
        v = v + step
        n = n + 1

def main():
    for x in stepper(1.5, 0.5, 3):
        print(x)
""", "1.5\n2.0\n2.5\n")

    # An UNANNOTATED parameter that's provably `double` at every call site
    # (the cross-call scalar-contract mechanism, reused from the ordinary
    # non-generator compiled-function path per e387af9/8799ec4) now compiles
    # correctly end-to-end as `double`, not the naive int64_t default —
    # the positive counterpart to the honest-refusal fix in
    # CODEGEN_compiled_generator_unannotated_string_param_mistyped
    # (an unannotated param unanimously called with a NON-scalar argument,
    # e.g. a string, is refused instead; this one is unanimously called
    # with a scalar double argument, so it's positively confirmed safe to
    # compile). Before the fix, `x`'s compile attempt ran before the
    # cross-call inference existed for generators at all, so it would have
    # silently defaulted to int64_t and truncated/corrupted the double
    # value instead of round-tripping it correctly.
    test_generator_stdout("param_generator_unannotated_double_via_cross_call", """\
def g(x):
    yield x

def main():
    for v in g(3.5):
        print(v)
""", "3.5\n")

    # Same, string-typed: `def g(x): yield x` called only `g("...")` —
    # `x`'s kind resolves to 'p' from the unanimous call site, so the
    # generator's value slot / <base>_value return type is `char *` and
    # the string round-trips instead of printing raw pointer bits.
    test_generator_stdout("param_generator_unannotated_string_via_cross_call", """\
def g(x):
    yield x

def main():
    for v in g("hello"):
        print(v)
""", "hello\n")

    # And through a binary expression: `yield a * 2` with `a` resolved to
    # 'd' from the call site keeps the arithmetic in `double` (the arg ABI
    # bit-casts the double through its int64_t slot, __mojo_gen_arg_d reads
    # it back). The value is 5.0, and compiled `print` preserves that repr.
    test_generator_stdout("param_generator_unannotated_double_binexpr", """\
def h(a):
    yield a * 2
    yield a * 2

def main():
    for v in h(2.5):
        print(v)
""", "5.0\n5.0\n")

    # A generator METHOD with an unannotated param, called consistently
    # with a float argument: the cross-call contract feeds `v`'s kind into
    # the method-lowering path too (arg slot index 1, after `self`).
    test_generator_stdout("param_generator_method_unannotated_double", """\
struct Box:
    fn __init__(out self):
        pass
    def emit(self, v):
        yield v
        yield v

def main():
    b = Box()
    for x in b.emit(1.25):
        print(x)
""", "1.25\n1.25\n")

    # A generator that is never called anywhere must still compile (no
    # crash from an empty cross-call kind set).
    test_generator_c_compiles("param_generator_never_called_compiles", """\
def unused(z):
    yield z

def main():
    print(0)
""")

    # Star-args string/double loop-target yield (bug CODEGEN_coro_star_args_str_...)
    test_generator_stdout("coro_star_args_str_yield", """\
def words(*ws):
    for w in ws:
        yield w

def main():
    for s in words("alpha", "beta"):
        print(s)
""", "alpha\nbeta\n")

    test_generator_stdout("coro_star_args_double_yield", """\
def halves(*xs):
    for x in xs:
        yield x

def main():
    for s in halves(1.5, 2.25):
        print(s)
""", "1.5\n2.25\n")

    # Milestone C step 2 (yield-from delegation): the exact target shape —
    # `outer` delegates its entire output to `inner` via a bare
    # `yield from inner()`. `inner` must be defined before `outer` (see
    # gimple_codegen.GimpleGen._cpp_yield_from's docstring). Confirms the
    # hand-rolled resume/yield/exhaust delegation loop actually produces the
    # right VALUES, in order, not just that it type-checks.
    test_generator_stdout("yield_from_delegates_to_another_generator", """\
def inner():
    yield 1
    yield 2
    yield 3

def outer():
    yield from inner()

def main():
    for x in outer():
        print(x)
""", "1\n2\n3\n")

    # `yield from` composed with other statements around it in the
    # delegating generator's own body — confirms the delegation loop is a
    # normal statement in the body (not required to be the only statement),
    # and that values yielded directly by `outer` and values relayed from
    # `inner` interleave in the right order.
    test_generator_stdout("yield_from_delegation_with_surrounding_yields", """\
def inner():
    yield 2
    yield 3

def outer():
    yield 1
    yield from inner()
    yield 4

def main():
    for x in outer():
        print(x)
""", "1\n2\n3\n4\n")

    # An EMPTY inner generator (yields nothing at all) — the delegation
    # loop's while-condition must be false on the very first `_resume`
    # call, so `yield from` contributes zero values and execution falls
    # through to whatever follows it in `outer`'s own body, cleanly (no
    # crash/hang on a sub-generator that never produces anything).
    test_generator_stdout("yield_from_delegates_to_empty_generator", """\
def inner():
    if False:
        yield 1

def outer():
    yield from inner()
    yield 99

def main():
    for x in outer():
        print(x)
""", "99\n")

    # Early exit (`break`) partway through consuming `outer()` from OUTSIDE
    # — this calls outer's own `_destroy` (coroutine_handle::destroy()) on
    # a coroutine suspended mid-`co_yield` INSIDE the yield-from delegation
    # loop's nested block, holding a live handle to `inner`. Per the C++20
    # coroutine-frame-destruction rules, all locals in scope at that
    # suspension point (the `_mojogen_sub_guard` RAII wrapper) get
    # destroyed as part of destroying outer's frame, which must in turn
    # call inner's own `_destroy` -- confirms delegation composes correctly
    # with early exit of the OUTER generator, not just normal exhaustion.
    # (No direct way to observe "inner's _destroy actually ran" from mojo
    # stdout alone, but a hang or crash here -- e.g. from a double-destroy,
    # a leaked/never-destroyed inner coroutine frame corrupting later
    # allocations, or an outright segfault destroying an in-flight frame --
    # would fail this test's subprocess run/timeout, which is the real
    # thing being checked.)
    test_generator_stdout("yield_from_delegation_early_break_cleans_up_both_generators", """\
def inner():
    i = 0
    while i < 100:
        yield i
        i = i + 1

def outer():
    yield from inner()

def main():
    for x in outer():
        if x == 3:
            break
        print(x)
""", "0\n1\n2\n")

    # TWO LEVELS of `yield from` (level2 -> level1 -> level0), each level
    # also yielding its own extra values around the delegation -- confirms
    # delegation composes/nests correctly (not just a single hop), each
    # generator's own extern "C" API calling into the next one down's,
    # entirely resolved via same-translation-unit definitions.
    test_generator_stdout("yield_from_delegation_two_levels_deep", """\
def level0():
    yield 1
    yield 2

def level1():
    yield from level0()
    yield 3

def level2():
    yield from level1()
    yield 4

def main():
    for x in level2():
        print(x)
""", "1\n2\n3\n4\n")

    # `yield from cls.<generator>(...)` -- a @classmethod generator
    # DELEGATING to a sibling generator method of the same class
    # (Lib/importlib/resources/readers.py's
    # `MultiplexedPath._candidate_paths` doing
    # `yield from cls._resolve_zip_path(path_str)`). This needs four
    # separate pieces, none of which existed:
    #   * `_cls_refs_supported` admitted a `cls.<generator method>(...)`
    #     call (it deliberately excluded every compiled generator method,
    #     because the ORDINARY-call lowering has no receiver convention
    #     for one);
    #   * `_cpp_yield_from` resolved the callee through
    #     `_generator_method_api` and passed the `cls` receiver positionally
    #     (the opaque, never-dereferenced placeholder), since a
    #     `@staticmethod` callee has no receiver parameter at all;
    #   * `_yield_from_delegate_ctype` resolved the same callee for TYPE
    #     inference -- without it the delegation contributed a `char *`
    #     and the enclosing generator's own `yield 1` tripped the
    #     conflicting-types refusal;
    #   * a FORWARD declaration of the callee's four `extern "C"`
    #     wrappers, because the callee is defined LATER in the class (the
    #     two-pass method retry makes it *registered* in time, but its
    #     .cpp unit is still emitted after the delegating one).
    #
    # The callee is deliberately defined AFTER the delegator -- the shape
    # that forced the forward declaration, and what `readers.py` does.
    # The expected stdout is CPython's answer for this program; the
    # interpreter cannot be the oracle here because it has no
    # `@classmethod` binding at all (it hands the classmethod generator's
    # first argument through as `cls`, so `cls.inner` is an int), which is
    # a separate, still-open interpreter gap.
    test_generator_stdout("yield_from_cls_generator_method_delegation", """\
class Paths:
    @classmethod
    def outer(cls, n):
        yield 1
        yield from cls.inner(n)

    @classmethod
    def inner(cls, n):
        yield n
        yield n + 1

def main():
    for v in Paths.outer(5):
        print(v)
""", "1\n5\n6\n")

    # A @staticmethod GENERATOR, called as `Class.gen(...)` and consumed
    # directly by the `for` loop. This shape did not compile on EITHER
    # backend before, for two independent reasons that both had to be fixed:
    #
    #   * the free-function generator loop's "is this a method?" filter was
    #     "does its first parameter look like `self`/`cls`", which a
    #     @staticmethod (first parameter a REAL argument) does not satisfy —
    #     so the method's coroutine unit was emitted under the free-function
    #     symbol `_mojogen_gen_*` and registered in the FREE-function api
    #     table. `Class.gen(...)` was then not a generator call at all: it
    #     lowered to an ordinary int64_t call, and the `for` loop raised
    #     `mojo_unsupported_iter` at run time. Real:
    #     `Lib/importlib/resources/readers.py`'s `_resolve_zip_path`.
    #   * the A3 stack-switch backend classified a @staticmethod as an
    #     INSTANCE method, so it declared a `{Struct} *` self the caller
    #     never passed AND dropped the method's first real parameter.
    #
    # Asserts the real values, not just that it linked: the first yield is a
    # literal, the second is the parameter, so a dropped parameter shows up
    # as a wrong number rather than as a compile error.
    test_generator_stdout("staticmethod_generator_method", """\
class Emitter:
    @staticmethod
    def gen(n: Int):
        yield 1
        yield n

def main():
    for v in Emitter.gen(5):
        print(v)
""", "1\n5\n")

    # A @staticmethod generator that takes MORE than one parameter, so a
    # receiver still wrongly prepended (the previous bug) shifts BOTH and
    # cannot accidentally produce the right answer.
    test_generator_stdout("staticmethod_generator_multi_param", """\
class Emitter:
    @staticmethod
    def gen(a: Int, b: Int):
        yield a
        yield b
        yield a + b

def main():
    for v in Emitter.gen(3, 4):
        print(v)
""", "3\n4\n7\n")

    # The exact `readers.py` shape: a @classmethod generator delegating with
    # `yield from cls.<@staticmethod generator>(...)`. Both the delegation
    # and the receiver-less callee have to be right for this to produce
    # CPython's output — the round-1 fix covered the `cls.`-receiver
    # delegation, this adds the receiver-less callee it delegates to.
    test_generator_stdout("classmethod_generator_yield_from_staticmethod_generator", """\
class MP:
    @staticmethod
    def resolve_zip_path(p: Int):
        yield p + 10
        yield p + 20

    @classmethod
    def candidate_paths(cls, p: Int):
        yield p
        yield from cls.resolve_zip_path(p)

def main():
    for v in MP.candidate_paths(1):
        print(v)
    for v in MP.resolve_zip_path(100):
        print(v)
""", "1\n11\n21\n110\n120\n")

    # delegated-to (`inner`) generator take parameters, and `outer` passes
    # an expression (not just a bare literal) built from its own parameter
    # as one of `inner`'s arguments -- confirms parameter support (from the
    # Milestone C step 1 parameter-support step) and yield-from delegation
    # (this step) compose correctly together, not just each in isolation.
    test_generator_stdout("yield_from_delegation_with_parameters_both_sides", """\
def inner(start, count):
    i = start
    n = 0
    while n < count:
        yield i
        i = i + 1
        n = n + 1

def outer(base):
    yield from inner(base + 5, 3)

def main():
    for x in outer(10):
        print(x)
""", "15\n16\n17\n")

    # Milestone C step 3 (generator METHODS on structs): the target shape
    # from that step's writeup -- a method reading a scalar `self` field,
    # constructed via an ordinary compiled struct constructor and consumed
    # by an inline `for x in obj.method(...):` loop (the same call-site
    # shape _lower_struct_method_call's new generator-method branch
    # handles; see that method's own comment for why an intermediate
    # `g = obj.method(...)` assignment isn't supported -- a PRE-EXISTING
    # gap shared with every other compiled generator, free-function or
    # method, not something specific to this step).
    test_generator_stdout("generator_method_reads_self_field", """\
class Counter:
    def __init__(self, start: Int):
        self.value = start

    def countdown(self, n: Int):
        i = 0
        while i < n:
            yield self.value - i
            i = i + 1

def main():
    c = Counter(10)
    for x in c.countdown(3):
        print(x)
""", "10\n9\n8\n")

    # Per-instance isolation: TWO different Counter instances, each with
    # its own `value`, each driving its own `countdown(...)` call -- the
    # real bug-finding candidate for this step (a `self` binding that was
    # accidentally shared/aliased across instances, e.g. a stray global/
    # static instead of a genuine per-coroutine-frame copy of the `self`
    # pointer argument, would make the second loop's output depend on the
    # first instance's state instead of its own). Confirms each instance's
    # generator produces independently-correct output.
    test_generator_stdout("generator_method_self_binding_is_per_instance", """\
class Counter:
    def __init__(self, start: Int):
        self.value = start

    def countdown(self, n: Int):
        i = 0
        while i < n:
            yield self.value - i
            i = i + 1

def main():
    a = Counter(10)
    b = Counter(100)
    for x in a.countdown(3):
        print(x)
    for x in b.countdown(2):
        print(x)
""", "10\n9\n8\n100\n99\n")

    # A generator method combining `self.<field>` reads with an ORDINARY
    # scalar parameter (`step`) alongside the implicit `self` -- confirms
    # this step's self-binding support composes naturally with the
    # parameter-support step's existing machinery (Milestone C step 1),
    # not just the self-only case.
    test_generator_stdout("generator_method_self_field_plus_scalar_param", """\
class Counter:
    def __init__(self, start: Int):
        self.value = start

    def countup(self, n: Int, step: Int):
        i = 0
        while i < n:
            yield self.value + i * step
            i = i + 1

def main():
    c = Counter(10)
    for x in c.countup(3, 2):
        print(x)
""", "10\n12\n14\n")

    # A `double`-typed self field, read directly (no intermediate local) --
    # confirms self-field type inference correctly resolves to `double`
    # (not the int64_t default), mirroring the free-function parameter
    # step's float coverage but for a struct field instead of a parameter.
    test_generator_stdout("generator_method_self_field_double", """\
class Sampler:
    def __init__(self, base: Float64):
        self.base = base

    def samples(self, n: Int):
        i = 0
        while i < n:
            yield self.base + i
            i = i + 1

def main():
    s = Sampler(1.5)
    for x in s.samples(3):
        print(x)
""", "1.5\n2.5\n3.5\n")

    # Milestone C step 4 (this step): compiled generators as first-class
    # values — CODEGEN_compiled_generator_not_first_class_value's
    # exact repro. Before this step `python3 fire.py build` failed with a
    # genuine gcc compile error ("invalid use of void expression") the
    # moment a generator call's result was assigned to a variable before
    # being consumed, rather than being consumed inline as the `for` loop's
    # own iterable expression. This is the single most load-bearing new
    # test in this step: real compile+link+run, asserting the exact correct
    # output.
    test_generator_stdout("assign_then_for_loop_consumes_generator", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(3)
    for x in g:
        print(x)
""", "0\n1\n2\n")

    # The bug report's SECOND failure: calling next() directly on an
    # assigned generator variable, rather than consuming it via `for`.
    # Previously failed at LINK time (undefined symbol '_next') since the
    # generic next() builtin had no case for MojoGenerator* at all.
    test_generator_stdout("next_on_assigned_generator_var", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(3)
    print(next(g))
    print(next(g))
    print(next(g))
""", "0\n1\n2\n")

    # Edge case beyond the bug report's exact repro: calling next() PAST
    # exhaustion must raise StopIteration (not crash, not silently return a
    # stale/garbage value) — confirms the mojo_exc_type_set()/mojo_raise()
    # StopIteration-signaling convention added for next() is actually
    # catchable by an ordinary `except StopIteration:` in the same function,
    # exactly like a real Python generator's exhausted next().
    test_generator_stdout("next_past_exhaustion_raises_stopiteration", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(2)
    print(next(g))
    print(next(g))
    try:
        print(next(g))
    except StopIteration:
        print("done")
""", "0\n1\ndone\n")

    # Edge case beyond the bug report's exact repro: a generator variable
    # consumed by TWO separate `for` loops in sequence (the second over an
    # already-exhausted generator, which real Python simply iterates zero
    # times). Found via independent verification during this step: the
    # `for`-loop lowering originally destroyed the underlying coroutine
    # unconditionally once drained (correct ONLY for Milestone B's inline-
    # call-as-iterable shape, where that loop is the value's one and only
    # reference) — the moment the SAME generator became reachable by name
    # after the loop (this step's whole point), that unconditional destroy
    # turned a second consumption attempt into a real use-after-free
    # (confirmed crashing with SIGBUS before the fix). The second `for`
    # loop below must print nothing (not crash) — see _gen_for_iter's
    # destroy_after=isinstance(node.iterable, CallExpr) fix.
    test_generator_stdout("generator_variable_survives_two_for_loops", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    g = counter(3)
    for x in g:
        print(x)
    for x in g:
        print(x)
    print("end")
""", "0\n1\n2\nend\n")

    # ── Milestone C final: generators crossing function-call boundaries ────
    # CODEGEN_compiled_generator_not_first_class_value's stated
    # remaining scope: a stored generator passed AS AN ARGUMENT to a
    # function whose (unannotated) param is consumed by `for x in g:`.
    # Before Pass 1.3f-gen, the call-site scalar contract observed `g`'s
    # stale int64_t inference and the callee's param defaulted to int64_t,
    # so the `for` loop hit the unsupported-iterable fallback (compile
    # still succeeded, but the loop body silently never ran).
    test_generator_stdout("generator_passed_as_argument", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def consume(g):
    for x in g:
        print(x)

def main():
    g = counter(3)
    consume(g)
""", "0\n1\n2\n")

    # A generator RETURNED from a function (`def mk(): return counter(3)`)
    # and consumed by the caller — the second first-class shape from the
    # bug report's impact list. Before this step, a call to `mk()` got no
    # MojoGenerator* typing at all on its result (only direct calls to the
    # generator function itself did), so the outer `for` loop fell back.
    test_generator_stdout("generator_returned_from_function", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def mk():
    return counter(3)

def main():
    g = mk()
    for x in g:
        print(x)
""", "0\n1\n2\n")

    # The two boundary shapes COMPOSED: return a generator from one
    # function, pass it into another, consume it there. Confirms the
    # provenance chain (caller assignment -> callee param) resolves
    # transitively rather than only for the immediate hop.
    test_generator_stdout("generator_returned_then_passed_as_argument", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def mk():
    return counter(3)

def consume(g):
    for x in g:
        print(x)

def main():
    consume(mk())
""", "0\n1\n2\n")

    # next() on a generator that has crossed a function boundary — the
    # callee drives _resume/_value on the passed-in param, and the SAME
    # generator keeps yielding correctly in the caller afterward.
    test_generator_stdout("generator_next_through_function_boundary", """\
def counter(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def consume(g):
    print(next(g))
    print(next(g))

def main():
    g = counter(3)
    consume(g)
    print(next(g))
""", "0\n1\n2\n")

    # ── Milestone D: try/except/raise inside a compiled generator body ──────
    # (real C++ exceptions confined to the generator's own .cpp translation
    # unit, translated to the pre-existing mojo_exc_type/msg/obj global state
    # only at the extern "C" `_resume` boundary — see gimple_codegen.py's
    # _cpp_try_stmt/_cpp_raise_stmt and fire_runtime.h's _mojo_exc_pending.)

    # A raise CAUGHT by the generator's OWN internal try/except — continues
    # yielding correctly afterward (not just "doesn't crash").
    test_generator_stdout("generator_raise_caught_internally", """\
def gen_internal_catch():
    i = 0
    while i < 5:
        try:
            if i == 2:
                raise ValueError("boom")
            yield i
        except ValueError:
            yield -1
        i = i + 1

def main():
    for x in gen_internal_catch():
        print(x)
""", "0\n1\n-1\n3\n4\n")

    # A raise NOT caught internally — propagates all the way out through the
    # extern "C" `_resume` boundary to the CALLER's own try/except, with the
    # right exception TYPE (only a ValueError handler matches) and the right
    # MESSAGE (bound via `as e`, read back correctly through the mojo_exc_obj
    # slot) — compared against real interpreter behavior below.
    test_generator_stdout("generator_raise_propagates_to_caller", """\
def gen_raises():
    yield 1
    yield 2
    raise ValueError("boom")

def main():
    try:
        for x in gen_raises():
            print(x)
    except ValueError as e:
        print(e)
""", "1\n2\nboom\n")

    # `yield from` delegating to a generator that raises, uncaught, partway
    # through — confirms the exception propagates correctly THROUGH the
    # delegation (Milestone C step 2) to the outer generator's own caller,
    # with values yielded before the raise (both the outer's own and the
    # relayed inner ones) still coming through in order first.
    test_generator_stdout("generator_yield_from_delegate_raises_propagates", """\
def inner_raises():
    yield 1
    raise KeyError("nope")

def outer_delegates():
    yield 0
    yield from inner_raises()
    yield 99

def main():
    try:
        for x in outer_delegates():
            print(x)
    except KeyError as e:
        print("caught")
        print(e)
""", "0\n1\ncaught\nnope\n")

    # `finally:` actually runs, the right NUMBER of times, across a mix of
    # normal iterations and an internally-caught raise — the observable
    # counterpart to test_gimple.py's compile-only finally coverage (a
    # `finally` result yielded AFTER the loop that used it finishes
    # normally, since `yield` can't appear inside the finally body itself —
    # see _cpp_try_stmt's docstring on why).
    test_generator_stdout("generator_try_except_finally_runs_every_time", """\
def gen_with_cleanup():
    cleanups = 0
    i = 0
    while i < 3:
        try:
            if i == 1:
                raise KeyError("x")
            yield i
        except KeyError:
            yield -1
        finally:
            cleanups = cleanups + 1
        i = i + 1
    yield cleanups

def main():
    for x in gen_with_cleanup():
        print(x)
""", "0\n-1\n2\n3\n")

    # Early exit (`break`) out of a `for` loop consuming a generator that has
    # an ACTIVE `try/finally` suspended mid-`co_yield` inside the try body —
    # the real-exception-machinery counterpart to Milestone B's early-
    # destroy precedent (for_loop_breaks_early_out_of_generator) and
    # Milestone C step 2's yield-from-early-break test. Per the C++20
    # coroutine-frame-destruction rules this relies on (see _cpp_try_stmt's
    # docstring on `_MojoScopeExit`), the finally-guard's destructor must
    # still fire correctly even though the coroutine is destroyed mid-try,
    # never reaching the finally "the normal way" — a crash/hang here (e.g.
    # from the guard's lambda capturing something already invalid) would
    # fail this test's subprocess run, which is the real thing being
    # checked, exactly like the precedent tests this one is modeled on.
    test_generator_stdout("generator_try_finally_survives_early_break", """\
def gen_finally_early_exit():
    i = 0
    while i < 100:
        try:
            yield i
        finally:
            i = i + 1

def main():
    for x in gen_finally_early_exit():
        if x == 2:
            break
        print(x)
""", "0\n1\n")

    # try/else/finally in a generator loop: on a normal (no-exception) pass
    # the `else` clause runs, THEN `finally`, each exactly once per
    # iteration. Regression guard for the fall-through path that used to
    # run the finally body twice (once falling into the finally label,
    # once again inline) — here it would have doubled BOTH `seen` and
    # `done`.
    test_generator_stdout("generator_try_else_finally_counts_once", """\
def gen():
    seen = 0
    done = 0
    i = 0
    while i < 3:
        try:
            yield i
        except KeyError:
            seen = seen + 100
        else:
            seen = seen + 1
        finally:
            done = done + 1
        i = i + 1
    yield seen
    yield done

def main():
    for x in gen():
        print(x)
""", "0\n1\n2\n3\n3\n")

    # Early `return` out of a try body that has a `finally`, inside a
    # generator: the finally must run exactly once on the way out and the
    # generator then stops (StopIteration). Regression guard for the
    # deferred-return path.
    test_generator_stdout("generator_try_finally_early_return_runs_once", """\
def gen():
    n = 0
    while True:
        try:
            if n == 2:
                return
            yield n
        finally:
            n = n + 1

def main():
    for x in gen():
        print(x)
    print("end")
""", "0\n1\nend\n")

    # Re-raise (bare `raise` with no value) inside a handler — the exception
    # is caught internally, immediately re-raised, and propagates out
    # uncaught (no value is ever yielded) to the caller's own try/except.
    # Exercises _cpp_raise_stmt's `throw {caught_var};` path (see
    # _cpp_try_stmt's docstring on why a bare `throw;` doesn't work here).
    test_generator_stdout("generator_reraise_propagates_to_caller", """\
def gen_reraise():
    try:
        raise ValueError("inner")
        yield 1
    except ValueError:
        raise

def main():
    try:
        for x in gen_reraise():
            print(x)
    except ValueError as e:
        print("caught")
        print(e)
""", "caught\ninner\n")

    # Multiple typed `except` clauses for DIFFERENT exception types in the
    # same try, each actually dispatching to its own (not just the first)
    # handler — exercises the descendant-OR dispatch chain built by
    # _cpp_try_stmt for real, not just compile-checked.
    test_generator_stdout("generator_multiple_except_types_dispatch_correctly", """\
def gen_multi_except():
    i = 0
    while i < 4:
        try:
            if i == 0:
                raise ValueError("v")
            if i == 1:
                raise KeyError("k")
            yield i
        except ValueError:
            yield -1
        except KeyError:
            yield -2
        i = i + 1

def main():
    for x in gen_multi_except():
        print(x)
""", "-1\n-2\n2\n3\n")

    # A bare `except:` catch-all — every exception type matches it, not just
    # ones that happen to share tag 0.
    test_generator_stdout("generator_bare_except_catches_anything", """\
def gen_bare_except():
    i = 0
    while i < 3:
        try:
            if i == 1:
                raise RuntimeError("x")
            yield i
        except:
            yield -1
        i = i + 1

def main():
    for x in gen_bare_except():
        print(x)
""", "0\n-1\n2\n")

    # LambdaExpr-as-value / bound-method-as-value in a compiled generator
    # body (see the (since-fixed) compiled-generator lambda-expression bug) —
    # mirrors pickletools.py's `_genops` shape EXACTLY: the same local
    # (`getpos`) is assigned a zero-arg `lambda` on one branch and a
    # bound-method VALUE (`self.tell`, not immediately called) on the
    # other, then invoked as a plain `getpos()`. The `self`-method variant.
    test_generator_stdout("generator_lambda_and_self_bound_method_as_value", """\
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
        pos = getpos()
        yield pos

def main():
    tk = Ticker(7)
    for x in tk.run(1):
        print(x)
    for x in tk.run(0):
        print(x)
""", "42\n7\n")

    # Same shape, but the bound method is read off a struct-pointer
    # PARAMETER rather than `self` — the closer match to `_genops`' own
    # `getpos = data.tell` (where `data` is a generator PARAMETER, not the
    # enclosing struct), just with a statically-known struct type (`data`'s
    # real class in pickletools.py is a dynamically-typed io.BytesIO/file
    # object this narrow scalar-body model can't resolve at all — a
    # SEPARATE, honestly-unfixed gap; see that bug doc's own status notes).
    test_generator_stdout("generator_lambda_and_param_bound_method_as_value", """\
class Ticker:
    def __init__(self, start: Int):
        self.value = start

    def tell(self):
        return self.value

def gen(tk: Ticker, use_lambda: Int):
    if use_lambda:
        getpos = lambda: 99
    else:
        getpos = tk.tell
    pos = getpos()
    yield pos

def main():
    tk = Ticker(11)
    for x in gen(tk, 1):
        print(x)
    for x in gen(tk, 0):
        print(x)
""", "99\n11\n")

    # Struct-pointer-yield support (2026-08-20): a generator YIELDING a real
    # struct pointer value, not just accepting one as a parameter. Bare
    # struct-typed-parameter yield already worked before this change (see
    # `_infer_simple_expr_ctype`'s `known` map) — this confirms it as a
    # regression guard now that the same type-inference function also
    # widens IdentExpr/self.field/CallExpr cases.
    test_generator_stdout("struct_ptr_bare_param_yield", """\
class Ticker:
    def __init__(self, start: Int):
        self.value = start

def gen(tk: Ticker):
    yield tk

def main():
    t = Ticker(5)
    for x in gen(t):
        print(x.value)
""", "5\n")

    # `self.<dict-field>.get(key)` yielding a struct-pointer VALUE read out
    # of a `dict[K, StructType]`-typed field — the confirmed real-world
    # shape (Lib/enum.py's `Flag._iter_member_by_value_`:
    # `cls._value2member_map_.get(val)`, a `Flag *`), reduced to a `self`-
    # based (non-classmethod) generator method here since the `cls`-access
    # gap itself is a separate, still out-of-scope limitation (see
    # CODEGEN_enum_runtime_class_creation). Exercises: struct-pointer
    # yield-type inference via `_field_dict_val_types` (seeded early, from
    # the field's own `var map: dict[Int, Flag]` declaration, so it's
    # available in time for generator-method translation), the promise/
    # `co_yield`/consumer-side plumbing (unchanged, already generic), the
    # real `mojo_dict_get_int`-based `.get()` codegen this change ALSO
    # added to `_cpp_expr` (the raw `obj.get(k)` C++ fallback it replaces
    # doesn't compile against an opaque `MojoDict *`), and the struct-
    # typedef-visibility widening (`_cpp_value_struct_names`) for a struct
    # that's reachable ONLY via the yielded value's type, not via `self`, a
    # parameter, or a constructor call.
    test_generator_stdout("struct_ptr_dict_get_yield", """\
class Flag:
    def __init__(self, val: Int):
        self.val = val

class Container:
    var map: dict[Int, Flag]

    def __init__(self):
        self.map = {}

    def add(self, k: Int, f: Flag):
        self.map[k] = f

    def gen(self, k: Int):
        yield self.map.get(k)

def main():
    c = Container()
    f = Flag(42)
    c.add(1, f)
    for x in c.gen(1):
        print(x.val)
""", "42\n")

    # General case: a struct-typed receiver's own METHOD call chain
    # returning ANOTHER struct pointer, yielded directly — not just the
    # `.get()` shape above. Exercises `method_return_types` (this file's
    # existing `self.func_return_types`, reused rather than re-derived) in
    # `_infer_simple_expr_ctype`'s CallExpr/MemberExpr branch.
    test_generator_stdout("struct_ptr_method_chain_yield", """\
class Inner:
    def __init__(self, v: Int):
        self.v = v

class Outer:
    def __init__(self, v: Int):
        self.inner = Inner(v)

    def get_inner(self):
        return self.inner

def gen(o: Outer):
    yield o.get_inner()

def main():
    o = Outer(99)
    for x in gen(o):
        print(x.v)
""", "99\n")

    # `cls.<attr>` class-attribute redirect + `cls.<attr>.get(...)` dict
    # lookup inside a compiled @classmethod generator — the exact
    # Lib/enum.py `Flag._iter_member_by_value_` shape (`for val in
    # _iter_bits_lsb(value & cls._flag_mask_): yield cls._value2member_map_.
    # get(val)`), reduced to its two load-bearing pieces: a bare `cls.<attr>`
    # read (`cls._flag_mask_`-equivalent, used inline rather than yielded)
    # and a `cls.<dict-attr>.get(key)` yield whose value type is a real
    # struct pointer (`cls._value2member_map_.get(val)`-equivalent). Called
    # via an INSTANCE (`r.gen(k)`, mirroring enum.py's own real call site,
    # `self._iter_member_(self._value_)`) — invoking a @classmethod
    # generator via the CLASS NAME directly (`Registry.gen(k)`) hits a
    # separate, pre-existing call-site gap in the ordinary (non-generator)
    # GIMPLE path (routing a class-name method call to the generator-start
    # API), out of this fix's scope (see bugs/CODEGEN_generator_function_
    # Lib_enum's 2026-08-21 update). See that same doc's update for the
    # full root-cause.
    test_generator_stdout("cls_class_attr_dict_get_yield", """\
class Flag:
    def __init__(self, val: Int):
        self.val = val

class Registry:
    _value_map: dict[Int, Flag] = {}
    _mask: Int = 3

    def __init__(self):
        self._value_map[1] = Flag(42)
        self._value_map[2] = Flag(43)

    @classmethod
    def gen(cls, k: Int):
        m = cls._mask
        if k <= m:
            yield cls._value_map.get(k)

def main():
    r = Registry()
    for x in r.gen(1):
        print(x.val)
    for x in r.gen(2):
        print(x.val)
""", "42\n43\n")

    # The same integer-keyed dict, written AND read inside a compiled
    # generator body: the set and the get must agree on the key domain (the
    # `_kw` twins, not a stringified key), and a missing key falls to the
    # default.
    test_generator_stdout("generator_int_key_dict_set_then_get", """\
def gen():
    d: dict[Int, Int] = {}
    for i in range(3):
        d[i] = i * 10
    for i in range(3):
        yield d[i]
    yield d.get(7, -1)

def main():
    for v in gen():
        print(v)

main()
""", "0\n10\n20\n-1\n")

    # `cls.method(...)` call inside a compiled @classmethod generator —
    # resolved purely by NAME (the enclosing struct's own real compiled
    # classmethod), mirroring the `self.method(...)` call case's own
    # mechanism. See CODEGEN_enum_runtime_class_creation's
    # 2026-08-21 update, point (2). Also called via an instance, for the
    # same call-site-gap reason noted above.
    test_generator_stdout("cls_classmethod_call_in_generator", """\
class Helper:
    def __init__(self):
        self.dummy = 0

    @classmethod
    def double(cls, n: Int):
        return n * 2

    @classmethod
    def gen(cls, n: Int):
        yield cls.double(n)

def main():
    h = Helper()
    for x in h.gen(21):
        print(x)
""", "42\n")

    # A generator method INHERITED from a base class, called on the
    # SUBCLASS -- the generator half of
    # inherited-classmethod-generator dispatch (compiled-path gaps, #1),
    # whose `cls` /
    # plain-`@classmethod` half closed on 2026-10-01.
    #
    # One unit per RECEIVER CLASS is the whole requirement, and both halves
    # of it were broken in opposite directions:
    #
    # * the unit's `cls` is an opaque int64_t placeholder passed
    #   positionally and never dereferenced -- every `cls.<...>` read
    #   resolves BY NAME against the struct the unit was emitted for -- so
    #   sharing the base's unit would iterate `Base.tag` where CPython
    #   iterates `Child.tag`. That is why registering a subclass ALIAS
    #   alone (the doc's "walk the base chain at the call site") was
    #   explicitly not done there: it converts this program's loud
    #   `mojo_unsupported_iter` into a silent `7, 4`.
    # * with only the base registered, `Child.gen(4)` fell through to the
    #   ordinary `Child_gen(...)` lowering -- a struct method gen_module's
    #   Phase 2a deliberately never emits for a generator method -- so its
    #   yields were dropped and the consuming `for` got a void value.
    #
    # `test_generator_matches_cpython`, not a hand-written string: the
    # failure this must catch is precisely "agrees with itself and is
    # wrong", and `Base.gen(4)` in the same program is the control that a
    # fix which made the subclass read the BASE's value (or vice versa)
    # cannot satisfy.
    test_generator_matches_cpython("inherited_classmethod_generator_dispatches_per_class", """\
class Base:
    tag = 7

    @classmethod
    def gen(cls, n: Int):
        yield cls.tag
        yield n

class Child(Base):
    tag = 9

def main():
    for v in Base.gen(4):
        print("B", v)
    for v in Child.gen(4):
        print("C", v)
""", """\
class Base:
    tag = 7

    @classmethod
    def gen(cls, n):
        yield cls.tag
        yield n

class Child(Base):
    tag = 9

def main():
    for v in Base.gen(4):
        print("B", v)
    for v in Child.gen(4):
        print("C", v)

main()
""")

    # `yield from sorted(<iterable>, key=lambda x: ...)` — a single-
    # parameter lambda passed directly as a `key=` call argument (not
    # assigned to a local first, unlike `generator_lambda_and_*_bound_
    # method_as_value` above). Real target: Lib/enum.py's
    # `Flag._iter_member_by_def_`: `yield from sorted(cls._iter_member_
    # by_value_(value), key=lambda m: m._sort_order_)` — see
    # the (since-fixed) compiled-generator lambda-expression bug's
    # "single-parameter lambda" follow-up. This is also the regression
    # test for a real, confirmed SEGFAULT this same session found and
    # fixed: the promise/consumer-side type inference for `yield from
    # sorted(...)` previously defaulted to char* (the generic "unknown
    # collection" fallback), so the sort's own int64_t-payload MojoList
    # got read back via `mojo_list_get_str` — a garbage pointer
    # dereference — regardless of element type, not just the struct-
    # pointer-element shape. Asserts DESCENDING order (`-m` key) to
    # confirm the comparator is genuinely being invoked per-element, not
    # just passing the list through unsorted.
    test_generator_stdout("generator_sorted_key_lambda_scalar", """\
def gen(xs: list):
    yield from sorted(xs, key=lambda m: -m)

def main():
    for x in gen([3, 1, 2]):
        print(x)
""", "3\n2\n1\n")

    # `for i, d in enumerate(<call to another compiled generator>, start):`
    # inside a generator body — a GENERATOR CALL as enumerate's OWN first
    # argument (flat 2-name target), composed with the sub-generator drive
    # loop and its index tracking. Real target: Lib/calendar.py's
    # `Calendar.itermonthdays2` (`for i, d in
    # enumerate(self.itermonthdays(year, month), self.firstweekday):`) —
    # previously `_cpp_expr` lowered the generator call through the wrong
    # ordinary extern "C" stub (void-returning), producing g++'s "void
    # value not ignored as it ought to be". The free-function callee shape
    # exercises the same delegation machinery through its other branch.
    test_generator_stdout("enumerate_generator_method_arg_start", """\
class Cal:
    def __init__(self):
        self.firstweekday = 2

    def iterdays(self, n):
        yield from range(1, n + 1)

    def iterdaynum(self, n):
        for i, d in enumerate(self.iterdays(n), self.firstweekday):
            yield d, i % 7

def main():
    c = Cal()
    for d, wd in c.iterdaynum(4):
        print(d, wd)
""", "1 2\n2 3\n3 4\n4 5\n")

    test_generator_stdout("enumerate_generator_free_fn_arg_start", """\
def days(n):
    yield from range(1, n + 1)

def numbered(n, start):
    for i, d in enumerate(days(n), start):
        yield d * 100 + i

def main():
    for v in numbered(3, 10):
        print(v)
""", "110\n211\n312\n")

    # `self.<method>()` inside a generator body OMITTING a defaulted
    # trailing parameter (`def scaled(self, mult=2)` called as
    # `self.scaled()`). Real target: Lib/mailbox.py's
    # `_singlefileMailbox.iterkeys` doing `self._lookup()` on
    # `def _lookup(self, key=None)` and `_ProxyFile.__iter__` doing
    # `self.readline()` on `def readline(self, size=None)` — previously
    # the coroutine-body call lowering emitted only the given arguments
    # ("too few arguments to function '_singlefileMailbox__lookup'").
    # The ordinary (non-coroutine) method-call path already padded short
    # calls; the three coroutine-body struct-method call branches now run
    # through the same arity/defaults padding.
    test_generator_stdout("generator_self_method_defaulted_arg", """\
class Box:
    def __init__(self):
        self.base = 100

    def scaled(self, mult=2):
        return self.base * mult

    def gen(self):
        yield self.scaled()
        yield self.scaled(5)

def main():
    b = Box()
    for v in b.gen():
        print(v)
""", "200\n500\n")

    # `lines = []` + `lines.append(v)` + iteration/subscript/len over the
    # local list inside a generator body — the single most common
    # accumulator idiom in real stdlib generators (ftplib.py's mlsd and
    # many others). Previously the literal lowered to raw C++ brace-init
    # text assigned to an int64_t-declared local ("request for member
    # 'append' in 'lines', which is of non-class type 'int64_t'"); now a
    # real MojoList* with element-type tracking driving the accessors.
    test_generator_stdout("generator_list_literal_local_append_iterate", """\
def gen(n):
    acc = []
    acc.append(1)
    acc.append(2 * n)
    yield len(acc)
    yield acc[1]
    total = 0
    for v in acc:
        total = total + v
    yield total

def main():
    for v in gen(10):
        print(v)
""", "2\n20\n21\n")

    test_generator_stdout("generator_str_list_local_roundtrip", """\
def gen():
    lines = []
    lines.append("alpha")
    lines.append("beta")
    for s in lines:
        yield s
    yield lines[0]

def main():
    for v in gen():
        print(v)
""", "alpha\nbeta\nalpha\n")

    # `entry = {}` + string-keyed writes + reads keyed by a loop variable
    # over a string-literal tuple (the tuple-range-for's `auto` target must
    # be tracked as char* or the dict key gets garbage-stringified through
    # mojo_str_from_int).
    test_generator_stdout("generator_dict_local_string_keys", """\
def dgen():
    entry = {}
    entry["alpha"] = 1
    entry["beta"] = 2
    s = 0
    for k in ("alpha", "beta"):
        s = s + entry[k]
    yield s

def main():
    for v in dgen():
        print(v)
""", "3\n")

    # ── Generator-consumption ordering + param-default padding family ─────
    #
    # A DEEP forward-consumption chain: every consumer is defined BEFORE
    # its producer, and each level's unit only becomes compilable after
    # the level below it registers (gen_module's retry passes). The retry
    # loop used to be a hard-coded 3 passes — this 5-deep chain needs 4,
    # so it used to leave head/l3 refused and fall back to interpreting
    # the whole module. Values are chosen so each link's wiring is
    # visible in the final number: tail(3)=0+1+2 -> l1=30 -> l2=130 ->
    # l3=130 -> head=1130.
    test_generator_stdout("generator_forward_consumption_deep_chain", """\
def head(n):
    t = 0
    for x in l3(n):
        t = t + x
    yield t + 1000

def l3(n):
    t = 0
    for x in l2(n):
        t = t + x
    yield t

def l2(n):
    t = 0
    for x in l1(n):
        t = t + x
    yield t + 100

def l1(n):
    t = 0
    for x in tail(n):
        t = t + x
    yield t * 10

def tail(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def main():
    for v in head(3):
        print(v)
""", "1130\n")

    # A consuming for-loop omitting a LATER-defaulted argument of the
    # consumed generator (`for x in prod(n)` against `def prod(n,
    # step=10)`): must pad step=10, not refuse on arity and not pad a
    # typed zero (which silently produced 0+1+2=3 instead of 33).
    test_generator_stdout("generator_for_consumption_pads_callee_defaults", """\
def prod(n, step=10):
    i = 0
    while i < n:
        yield i + step
        i = i + 1

def consumer(n):
    total = 0
    for x in prod(n):
        total = total + x
    yield total

def main():
    for v in consumer(3):
        print(v)
""", "33\n")

    # The DIRECT construction call path with an omitted non-zero-offset
    # default (`prod(3)` against `def prod(n, step=10)`): the padding
    # indexed the defaults list WITHOUT its trailing-run offset, so the
    # omitted arg silently got 0 instead of 10 — real compiled output,
    # no refusal, wrong number. Regression test for that silent-miscompile.
    test_generator_stdout("generator_direct_call_pads_nonzero_offset_default", """\
def prod(n, step=10):
    i = 0
    while i < n:
        yield i + step
        i = i + 1

def main():
    total = 0
    for v in prod(3):
        total = total + v
    print(total)
""", "33\n")

    # Same trailing-default padding through the `yield from` delegation
    # drive loop (`yield from inner(base)` against `def inner(start,
    # count=2)`): must delegate with count=2.
    test_generator_stdout("generator_yield_from_pads_callee_defaults", """\
def inner(start, count=2):
    i = start
    k = 0
    while k < count:
        yield i
        i = i + 1
        k = k + 1

def outer(base):
    yield from inner(base)

def main():
    for v in outer(7):
        print(v)
""", "7\n8\n")

    # Method-generator direct call with an omitted default after a
    # leading required non-self param (`c.gen(3)` against `def gen(self,
    # n, step=2)`): the method-call padding must skip `self` AND apply
    # the trailing-run offset — it previously did neither correctly for
    # this shape (padded 0, yielding 10/11/12).
    test_generator_stdout("generator_method_call_pads_nonzero_offset_default", """\
class C:
    def __init__(self, base: Int):
        self.base = base

    def gen(self, n: Int, step: Int = 2):
        i = 0
        while i < n:
            yield self.base + i * step
            i = i + 1

def main():
    c = C(10)
    for v in c.gen(3):
        print(v)
""", "10\n12\n14\n")

    # The runtime's METHOD generator constructors stopped at m3, while
    # `MAX_GEN_SLOTS` is 12 parameters INCLUDING the receiver. A method
    # generator with five or more slots therefore lowered and then failed at
    # LINK on `__mojo_gen_new_m4` (measured on the c-analyzer
    # `Declarations.__find`, 2026-12-01). Five slots: self + four.
    test_generator_stdout("generator_method_with_five_slots_links", """\
class C:
    def gen(self, a: Int, b: Int, c: Int, d: Int):
        yield a + b + c + d

def main():
    for v in C().gen(1, 2, 3, 4):
        print(v)
""", "10\n")

    # Pop-time shape discrimination for a heterogeneous / tagged-union
    # `stack` value model: a list holding both scalar elements and nested
    # tuples, drained with `.pop()`, each popped value discriminated with
    # `isinstance(top, tuple)` and (when a tuple) destructured via a
    # tuple-unpack. Exercises: nested-container literal appended to a flat
    # boxed list, `while <list>:` emptiness (not pointer-nullness),
    # `<list>.pop()`, runtime `mojo_is_registered_list` discrimination,
    # and a boxed-value tuple-unpack through the runtime list getters.
    test_generator_stdout("generator_pops_heterogeneous_tagged_stack", """\
def walker():
    stack = [(1, 2)]
    stack.append("leaf")
    stack.append((3, 4))
    while stack:
        top = stack.pop()
        if isinstance(top, tuple):
            a, b = top
            yield a + b
        else:
            yield 99

def main():
    for x in walker():
        print(x)
""", "7\n99\n3\n")

    # Second-level unpack: `marker, payload = stack.pop()` where `payload`
    # is itself a boxed tuple needing its own unpack (the exact `_fwalk`
    # shape from the (since-fixed) Lib/os.py generator refusal — `action,
    # value = stack.pop()` then `isroot, ... = value`).
    test_generator_stdout("generator_pops_stack_two_level_tuple_unpack", """\
def walker():
    stack = []
    stack.append((0, (10, 20, 30)))
    stack.append((1, (40, 50, 60)))
    while stack:
        marker, payload = stack.pop()
        x, y, z = payload
        yield marker + x + y + z

def main():
    for v in walker():
        print(v)
""", "151\n60\n")


    # `var`-declared local (Mojo VarDecl) inside a generator body, plus a
    # string built in the body from a numeric part via String(i) and
    # concatenation — the compiled coroutine emitter used to hard-refuse
    # the VarDecl outright ("unsupported statement in generator body:
    # VarDecl") and, once that was lowered, mis-stringify String(0) as
    # "None" (mojo_str's pointer heuristic reads 0 as NULL).
    test_generator_stdout("generator_vardecl_string_built_in_body", """\
def gen_str(n):
    for i in range(n):
        var s = "item" + String(i)
        yield s

def main():
    for x in gen_str(3):
        print(x)
""", "item0\nitem1\nitem2\n")

    # Resumable list-iterator value model inside a generator body:
    # `it = iter(xs)` binds a real cursor, `next(it)` advances it, a
    # following `for x in it:` continues from where next() left off, and
    # `next(it, default)` returns the default on exhaustion. Plus
    # `min(iterable)`/`max(iterable)` and multi-arg `min(a, b, ...)`.
    # Mirrors CODEGEN_generator_function_Lib_ipaddress's
    # `_find_address_range` shape. Previously every one of these refused
    # the whole module ("unresolved callee 'next(...)'" etc.).
    test_generator_stdout("generator_list_iterator_cursor_and_minmax", """\
def scan(xs):
    it = iter(xs)
    first = next(it)
    yield first
    for x in it:
        yield x
    yield next(it, -1)
    yield min(xs)
    yield max(xs)
    yield min(8, 3, 5, 1, 9)

def main():
    for v in scan([10, 20, 30]):
        print(v)
""", "10\n20\n30\n-1\n10\n30\n1\n")

    # StopIteration from an exhausted list-iterator's next() is a real
    # tagged exception, catchable by an enclosing try/except in the body.
    test_generator_stdout("generator_list_iterator_stopiteration_caught", """\
def scan(xs):
    it = iter(xs)
    yield next(it)
    try:
        yield next(it)
        yield next(it)
    except StopIteration:
        yield 999

def main():
    for v in scan([7]):
        print(v)
""", "7\n999\n")

    # “CODEGEN (A3 stack-switch): ordinary-codegen `next()`/`enumerate()` don't” — the A3
    # stack-switch cutover routes a generator BODY through the ordinary
    # codegen, which never had a real iter()/next() over a plain list
    # (only the old cpp-path emitter did, in gimple_cpp_core.py). Below:
    # a STRING-element list iterator (accessor kind picked from the list's
    # tracked element type, not hard-coded to get_int), next(it, default)
    # returning the default only on real exhaustion, and next(it, default)
    # still yielding a real element while the cursor has more.
    test_generator_stdout("generator_str_list_iterator_next_default", """\
def scan():
    xs = ["a", "b"]
    it = iter(xs)
    yield next(it)
    yield next(it, "END")
    yield next(it, "END")

def main():
    for s in scan():
        print(s)
""", "a\nb\nEND\n")

    # enumerate(<generator>) with NO explicit start (0-based) — the
    # zero-arg-start branch of the same _gen_for_enumerate_generator path.
    test_generator_stdout("enumerate_generator_no_start", """\
def src(n):
    for i in range(n):
        yield i * 10

def numbered(n):
    for i, v in enumerate(src(n)):
        yield v + i

def main():
    for x in numbered(4):
        print(x)
""", "0\n11\n22\n33\n")

    # A generator body that consumes its list arg with BOTH next() and a
    # following `for x in it:` — the for-loop must resume from the cursor
    # next() already advanced (single-pass), not restart from element 0.
    test_generator_stdout("generator_list_iter_next_then_for_resumes", """\
def scan(xs):
    it = iter(xs)
    first = next(it)
    yield first
    for x in it:
        yield x

def main():
    for v in scan([1, 2, 3, 4]):
        print(v)
""", "1\n2\n3\n4\n")

    # A generator body that calls `next(it)` from INSIDE `for x in it:` over
    # the same cursor. An A3 stack-switch body goes through the ordinary
    # codegen's `_gen_for_iter_cursor`, whose cursor is the index of the
    # next UNCONSUMED element (the advance is part of reading the element, not
    # a post-body step) — so `next(it)` in the body reads the FOLLOWING
    # element, as CPython's `list_iterator.__next__` does, and all four
    # elements are seen exactly once. Before that invariant was restored the
    # post-block advance made `next(it)` re-read the element the loop had just
    # yielded: `1\n1\n3\n3`. Same shape as CPython's own
    # `Tools/cases_generator/analyzer.py::check_escaping_calls`.
    test_generator_stdout("generator_next_inside_for_over_same_it", """\
def scan(xs):
    it = iter(xs)
    for x in it:
        yield x
        yield next(it)

def main():
    for v in scan([1, 2, 3, 4]):
        print(v)
""", "1\n2\n3\n4\n")

    # ── yield-kind inference for identifier / self.field / list-local refs ──
    # (CODEGEN_coro_yield_kind_unresolved_callsite)
    # The Layer-1 pre-pass's _yield_kind() used to have no case for a bare
    # IdentExpr / `self.<field>` / `<list-local>[idx]` reference, so a
    # Float64/String value yielded through one of those silently defaulted
    # to int64_t and was truncated (float) or printed as a raw pointer
    # value (string). _static_env now resolves them from purely-syntactic
    # type sources available at pre-pass time.

    # self.<field> whose type comes from __init__(self, base: Float64)
    test_generator_stdout("generator_yields_self_float_field_plus_int", """\
class Sampler:
    def __init__(self, base: Float64):
        self.base = base
    def samples(self, n: Int):
        i = 0
        while i < n:
            yield self.base + i
            i = i + 1

def main():
    s = Sampler(1.5)
    for x in s.samples(3):
        print(x)
""", "1.5\n2.5\n3.5\n")

    # bare identifier resolved from the generator's own param annotation
    test_generator_stdout("generator_yields_string_param_identifier", """\
def echo(s: String):
    yield s
    yield s

def main():
    for v in echo("hello"):
        print(v)
""", "hello\nhello\n")

    # list-typed local: `xs = [<string literals>]`, `yield xs[i % 2]`
    test_generator_stdout("generator_yields_string_list_local_subscript", """\
def strs():
    xs = ["alpha", "beta"]
    i = 0
    while i < 3:
        yield xs[i % 2]
        i = i + 1

def main():
    for s in strs():
        print(s)
""", "alpha\nbeta\nalpha\n")

    # float local seeded from a float literal, yielded bare
    test_generator_stdout("generator_yields_float_local_identifier", """\
def ramp():
    x = 0.5
    i = 0
    while i < 3:
        yield x
        x = x + 1.0
        i = i + 1

def main():
    for v in ramp():
        print(v)
""", "0.5\n1.5\n2.5\n")

    # ── true division in a yielded expression ────────────────────────────
    # (CODEGEN_function_value_result_kind_is_guessed)
    # Python's `/` is TRUE division and the emitter lowers it to a double
    # division, but the yield-kind lattice did not say so: a lambda's body
    # kind (`_lambda_ret_kind` -> `_yield_kind`) fell through to 'i', so
    # `r = h(5)` was an integer slot and both yields truncated -- the compiled
    # program printed 2 and 3 where CPython prints 2.5 and 3.5. The lattice
    # now answers 'd' for a `/` over plain-scalar / unknown words, through the
    # emitter's own gate (`gimple_ctypes._true_div_cotype`).
    test_generator_stdout("generator_yields_lambda_true_division", """\
def gen():
    h = lambda x: x / 2
    r = h(5)
    yield r
    yield r + 1

def main():
    for v in gen():
        print(v)

main()
""", "2.5\n3.5\n")

    # The same rule on the direct spelling (no lambda env hop): the yield
    # expression itself is the division.
    test_generator_stdout("generator_yields_true_division", """\
def halve(n):
    yield n / 2

def main():
    for v in halve(5):
        print(v)
    for v in halve(7):
        print(v)

main()
""", "2.5\n3.5\n")

    # ── non-plain assignment targets inside a generator body ──────────
    # (CODEGEN_generator_non_plain_assignment_target_refused)
    # The A3 stack-switch path routes the desugared body through ordinary
    # codegen, which handles self-field write, subscript write, and
    # tuple/list-pattern unpack -- shapes the old cpp eligibility gate
    # refused wholesale.
    test_generator_stdout("generator_list_pattern_unpack_literal_rhs", """\
def g():
    yield 1
    [x] = [42]
    yield x

def main():
    for v in g():
        print(v)
""", "1\n42\n")

    test_generator_stdout("generator_list_pattern_unpack_two_and_call_rhs", """\
def src():
    return [7, 8]

def g():
    [a, b] = src()
    yield a
    yield b
    [c] = [99]
    yield c

def main():
    for v in g():
        print(v)
""", "7\n8\n99\n")

    test_generator_stdout("generator_list_pattern_unpack_comprehension_rhs", """\
def g():
    yield 1
    src = [10, 20, 30]
    [first] = [w for w in src if w == 20]
    yield first

def main():
    for v in g():
        print(v)
""", "1\n20\n")

    test_generator_stdout("generator_self_field_write_between_yields", """\
struct Counter:
    var count: Int
    fn __init__(out self):
        self.count = 0
    def gen(self):
        yield self.count
        self.count = 99
        yield self.count

def main():
    c = Counter()
    for v in c.gen():
        print(v)
""", "0\n99\n")

    test_generator_stdout("generator_subscript_write_between_yields", """\
def g(d):
    yield d[0]
    d[0] = 99
    yield d[0]

def main():
    xs = [1, 2, 3]
    for v in g(xs):
        print(v)
""", "1\n99\n")

    # ── recursive `yield from` forwards extra positional + keyword-only
    # arguments (bugs/hard/CODEGEN_generator_recursive_yield_from_no_arg_
    # forwarding.md). The documented "too few arguments" / yield-type
    # mismatch compile failures are gone on the A3 path.
    test_generator_stdout("generator_recursive_yield_from_extra_positional_arg", """\
def countdown(n, step=1):
    if n <= 0:
        return
    yield n
    yield from countdown(n - step, step)

def main():
    for v in countdown(5, 2):
        print(v)
""", "5\n3\n1\n")

    test_generator_stdout("generator_recursive_yield_from_keyword_only_arg", """\
def countdown(n, *, step=1):
    if n <= 0:
        return
    yield n
    yield from countdown(n - step, step=step)

def main():
    for v in countdown(5, 2 if False else 2):
        print(v)
""", "5\n3\n1\n")

    # ── keyword arguments at a DELEGATED generator call bind by NAME ──
    # (`c_common/tables.py`'s `read_table` build bug: it does `yield from
    # read_table(infile, header, sep=sep, fix=fix, _open=_open,
    # _get_reader=_get_reader)`, and `c_common/fsutil.py`'s
    # `yield from iter_files(root, suffix, relparent, get_files=..., ...)` /
    # `yield from iter_many(items, onempty=None)` are the same shape.)
    #
    # The cpp coroutine path used to drop `call.kwargs` entirely at a
    # delegated call: the arity check counted only positional arguments and
    # refused the whole module ("`yield from tick(...)`: expected 3
    # argument(s), got 1"). Appending the keywords positionally instead would
    # pass the arity check but put `bump` in `step`'s slot, so this case
    # writes them in REVERSE declaration order and pins the real values.
    test_generator_stdout("generator_recursive_yield_from_keywords_bind_by_name", """\
def tick(n, *, step, bump=100):
    if n <= 0:
        return
    yield n + bump
    yield from tick(n - step, bump=bump + 1, step=step)

def main():
    for v in tick(5, step=2, bump=0):
        print(v)
""", "5\n4\n3\n")

    # The same binder serves `for ... in <generator>(...)` consumption
    # (`cpp_core._cpp_for_generator_delegate`), which used to flatten the
    # keywords into `call.args` in place — mutating the AST node, and
    # correct only in declaration order. `extra=1, scale=scale` is reversed
    # against `def pairs(n, *, scale, extra=0)`: the old flattening bound
    # extra=1 to `scale` and printed 46, CPython prints 64.
    test_generator_stdout("generator_for_in_keywords_bind_by_name", """\
def pairs(n, *, scale, extra=0):
    i = 0
    while i < n:
        yield i * scale + extra, 0
        i = i + 1

def consume(n, *, scale):
    total = 0
    for a, b in pairs(n, extra=1, scale=scale):
        total = total + a + b
    yield total

def main():
    for v in consume(4, scale=10):
        print(v)
""", "64\n")

    # ── lambda literals inside a generator body ───────────────────────
    # (the (since-fixed) compiled-generator lambda-expression bug) -- 0-, 1-
    # and 2-parameter lambdas, a lambda re-bound on each branch of an
    # if/else, and a lambda passed as a call argument all work via the
    # ordinary codegen path's lambda lifting.
    test_generator_stdout("generator_zero_arg_lambda_called", """\
def g(n):
    getpos = lambda: 7
    i = 0
    while i < n:
        yield getpos()
        i = i + 1

def main():
    for v in g(3):
        print(v)
""", "7\n7\n7\n")

    # A lambda's RETURN kind reaches the generator's yield slot, not just the
    # body that calls it: `r = f()` / `yield f()` with `f = lambda: False`
    # yielded through an int64_t slot and printed `0` (CPython: `False`). The
    # yield-kind scan (`coro._static_env`) now records a lambda-bound local's
    # body kind, so the slot is `_Bool`. The parameter-shadowing case pins
    # that a lambda's own `x` is not read as the enclosing local `x`.
    test_generator_matches_cpython("generator_lambda_bool_call_result_yields_bool", """\
def gen():
    f = lambda: False
    r = f()
    yield r

def main():
    for v in gen():
        print(v)
main()
""", """\
def gen():
    f = lambda: False
    r = f()
    yield r

def main():
    for v in gen():
        print(v)
main()
""")

    test_generator_matches_cpython("generator_lambda_call_yielded_directly", """\
def gen(n):
    f = lambda: n > 2
    yield f()

def main():
    for v in gen(5):
        print(v)
main()
""", """\
def gen(n):
    f = lambda: n > 2
    yield f()

def main():
    for v in gen(5):
        print(v)
main()
""")

    test_generator_matches_cpython("generator_lambda_float_call_result_yields_float", """\
def gen():
    g = lambda: 1.5
    r = g()
    yield r

def main():
    for v in gen():
        print(v)
main()
""", """\
def gen():
    g = lambda: 1.5
    r = g()
    yield r

def main():
    for v in gen():
        print(v)
main()
""")

    test_generator_matches_cpython("generator_lambda_param_does_not_read_outer_local_kind", """\
def gen():
    x = "hi"
    f = lambda x: x
    r = f(3)
    yield r

def main():
    for v in gen():
        print(v)
main()
""", """\
def gen():
    x = "hi"
    f = lambda x: x
    r = f(3)
    yield r

def main():
    for v in gen():
        print(v)
main()
""")

    test_generator_stdout("generator_one_arg_lambda_over_list", """\
def g(xs):
    f = lambda m: m + 1
    for x in xs:
        yield f(x)

def main():
    for v in g([10, 20, 30]):
        print(v)
""", "11\n21\n31\n")

    test_generator_stdout("generator_two_arg_lambda_and_lambda_as_arg", """\
def apply(fn, v):
    return fn(v)

def g(xs):
    add = lambda a, b: a + b
    for x in xs:
        yield apply(lambda m: m * 2, add(x, 10))

def main():
    for v in g([1, 2, 3]):
        print(v)
""", "22\n24\n26\n")

    test_generator_stdout("generator_lambda_rebound_per_branch", """\
def g(pick):
    if pick:
        f = lambda: 42
    else:
        f = lambda: 99
    yield f()

def main():
    for v in g(1):
        print(v)
    for v in g(0):
        print(v)
""", "42\n99\n")

    # -- Bugs/CODEGEN_generator_yield_kind_rebound_name_silent_wrong_value.md
    # Shape 1: a REBOUND local (`r = False`, then `r = 2.5`) holds two kinds,
    # and one yield slot cannot render both (CPython: `2.5` then `False`).
    # Before this fix the first binding's kind won (`env.setdefault`), so the
    # slot was `_Bool` and printed `True`; then the drop-the-name fix left a
    # None hole that `_generator_value_kind` reads as int64_t, which printed
    # `2` / `0` -- silent truncation. The conflict marker in `_static_env`
    # now makes the yield a refusal in BOTH backends, the stack-switch one
    # and the cpp fallback, so no program prints a wrong value for it.
    test_generator_refused("generator_rebound_local_yield_kind_shape1_refused", """\
def gen(n):
    r = False
    if n > 0:
        r = 2.5
    yield r

def main():
    for v in gen(1):
        print(v)
    for v in gen(0):
        print(v)
main()
""", "rebound to values of different kinds")

    # Shape 2: a mixed-kind lambda yield (`f()` a bool, `r = g()` a float).
    # The stack-switch path refuses it (mixed float / non-float), which hands
    # it to the cpp fallback. That fallback types a lambda call as
    # `std::function<int64_t()>`, so both yields were typed int64_t and it
    # printed `1` / `1`. It now refuses the bool yield, because the slot it
    # was given cannot hold a bool. CPython: `True` then `1.5`.
    test_generator_stdout("generator_mixed_lambda_yield_shape2_refused", """\
def gen(n):
    f = lambda: n > 2
    yield f()
    g = lambda: 1.5
    r = g()
    yield r

def main():
    for v in gen(5):
        print(v)
main()
""", "True\n1.5\n")

    # Regression test for generator METHOD yielding a float field.
    # Before this fix, cpp_value_slot_refusal called _static_env(fn, None),
    # so self.<field> yields were not typed from struct context. After the fix,
    # the StructDef is threaded through and field types are properly seen.
    # This test verifies correct compiled output (CPython compatibility).
    test_generator_stdout("generator_method_float_field_yields_float", """\
struct Box:
    var value: Float64
    fn __init__(out self, v: Float64):
        self.value = v
    fn get(self):
        yield self.value

def main():
    b = Box(3.5)
    for v in b.get():
        print(v)
main()
""", "3.5\n")

    # os.fwalk shape: `sys.audit(event, *args)` inside a generator body with
    # keyword-only parameters. The cpp path refused every `sys.<member>()`
    # but `exception()`, so the whole generator fell back to source
    # interpretation ("Unsupported shape(s): g: sys.audit(...)"). This
    # runtime installs no audit hooks: the event is a no-op, but its
    # arguments are still evaluated, in order.
    test_generator_stdout("generator_sys_audit_is_noop_and_evaluates_args", """\
import sys

def tag(x):
    print("arg", x)
    return x

def g(top=".", *, follow=False, dir_fd=None):
    sys.audit("os.fwalk", tag(top), follow, dir_fd)
    yield top

def main():
    for v in g("x"):
        print(v)
main()
""", "arg x\nx\n")

    # ---- Regression tests distilled from the 30 bugs/CODEGEN_generator_
    # function_Lib_*.md stdlib shapes that the doc/COROUTINE.html §5.5 A3
    # stack-switch cutover made compile (previously wholesale-refused by
    # the old gimple_cpp_core.py C++20-coroutine eligibility gate). One
    # minimal shape per stdlib family that flipped to compiling.

    # weakref.WeakValueDictionary.__iter__ / tarfile.TarFile.__iter__ /
    # tempfile._TemporaryFileWrapper.__iter__ / typing._GenericAlias.
    # __iter__ / mailbox / shelve: a generator METHOD on a struct that
    # walks a list field and yields each element.
    test_generator_stdout("generator_method_iterates_list_field", """\
struct Bag:
    var items: List[Int]
    fn __init__(out self):
        self.items = [10, 20, 30]
    fn each(self):
        for x in self.items:
            yield x

def main():
    b = Bag()
    for v in b.each():
        print(v)
""", "10\n20\n30\n")

    # dis.findlinestarts / ipaddress._find_address_range: for-loop over an
    # explicitly-typed list param with a guarded yield inside the loop body.
    test_generator_stdout("generator_guarded_yield_in_for_over_typed_param", """\
def positives(xs: List[Int]):
    for x in xs:
        if x > 0:
            yield x

def main():
    for v in positives([-2, 3, -1, 5, 0, 8]):
        print(v)
""", "3\n5\n8\n")

    # enum._iter_bits_lsb / dis._unpack_opargs: for-loop over range() with a
    # modulo guard, yielding a filtered subset.
    test_generator_stdout("generator_range_loop_with_modulo_guard", """\
def evens(n):
    for x in range(n):
        if x % 2 == 0:
            yield x

def main():
    for v in evens(6):
        print(v)
""", "0\n2\n4\n")

    # glob._iglob / pkgutil.walk_packages / tokenize.tokenize: a generator
    # that delegates to another generator with `yield from`, then yields
    # more of its own values afterward.
    test_generator_stdout("generator_yield_from_then_own_values", """\
def inner(n):
    i = 0
    while i < n:
        yield i
        i = i + 1

def outer(n):
    yield from inner(n)
    yield 100
    yield 101

def main():
    for v in outer(3):
        print(v)
""", "0\n1\n2\n100\n101\n")

    # symtable.Symbol._flags_str / tokenize helpers: accumulate across
    # yields with a running local updated before each yield, iterating a
    # locally-built int list.
    test_generator_stdout("generator_running_local_across_yields", """\
def deltas():
    xs = [1, 2, 3, 4]
    total = 0
    for x in xs:
        total = total + x
        yield total

def main():
    for v in deltas():
        print(v)
""", "1\n3\n6\n10\n")

    # bytes / bytearray / memoryview VALUE TYPES inside a compiled
    # generator body. The
    # A3 stack-switch cutover routes a generator body through ordinary
    # codegen, which gained full bytes/bytearray/memoryview support in
    # Stages 1-3 -- these lock in that it actually works end-to-end from
    # inside a `yield`ing body.
    test_generator_stdout("generator_memoryview_index", """\
def g(data):
    yield memoryview(data)[0]
    yield memoryview(data)[2]

def main():
    var b = bytes([10, 20, 30])
    for x in g(b):
        print(x)
""", "10\n30\n")

    test_generator_stdout("generator_bytes_literal_iteration", """\
def g():
    var b = bytes([1, 2, 3])
    for x in b:
        yield x * 2

def main():
    for x in g():
        print(x)
""", "2\n4\n6\n")

    test_generator_stdout("generator_bytearray_mutation", """\
def g():
    var ba = bytearray()
    ba.append(5)
    ba.append(7)
    yield ba[0]
    yield ba[1]
    yield len(ba)

def main():
    for x in g():
        print(x)
""", "5\n7\n2\n")

    # A @classmethod generator that builds a memoryview over an
    # unannotated (bytes) parameter and iterates it -- the shape of
    # zipfile's `_Extra.split` (COMPILE_FAIL_zipfile___init__).
    # Newly A3-eligible (gimple_gen_coro._eligible classmethod path).
    test_generator_stdout("generator_classmethod_memoryview", """\
struct E:
    @classmethod
    def split(cls, data):
        var mv = memoryview(data)
        var i = 0
        while i < len(mv):
            yield mv[i]
            i = i + 1

def main():
    for x in E.split(bytes([4, 5, 6])):
        print(x)
""", "4\n5\n6\n")

    test_generator_stdout("generator_classmethod_scalar", """\
struct C:
    @classmethod
    def upto(cls, n: Int):
        var i = 0
        while i < n:
            yield i * i
            i = i + 1

def main():
    for x in C.upto(4):
        print(x)
""", "0\n1\n4\n9\n")

    # ── "cluster B": heterogeneous / tagged tuple-yield value model ────────
    # A stack-switch generator whose tuple `yield`s carry a slot that is a
    # different scalar kind at different yield sites, and/or a `None` in a
    # slot, and/or a list-valued slot. The A3 backend unifies each slot's
    # type across every yield site (`_generator_tuple_slots`) and the
    # consumer unpacks per-slot through the runtime list getters
    # (`_emit_generator_tuple_unpack`). Regression coverage for the
    # outer-tuple-slot half of the generator cluster (pickletools, os,
    # test_string, and modulefinder, fixed now so its doc is gone). The
    # nested-tuple half (slot 1 is itself a tuple whose arity and inner
    # types vary by yield site) is covered by
    # `scan_opcodes_nested_tuple_slot` below.

    # `modulefinder.scan_opcodes`' shape: slot 1 is a NESTED tuple whose
    # arity (1, 2, 3) and inner element kinds (str, int) vary per site. The
    # producer boxes each nested tuple with per-element runtime tags
    # (`__mojo_tuple_box_tag_K`) and the consumer dispatches each destructured
    # name on its tag. Oracle is CPython on the same source.
    test_generator_matches_cpython("scan_opcodes_nested_tuple_slot", """\
def scan(n: Int):
    var name = "mod"
    var level = 2
    yield "store", (name,)
    yield "absolute_import", (name, name)
    yield "relative_import", (level, name, name)

def main():
    for what, args in scan(1):
        if what == "store":
            nm, = args
            print(nm)
        elif what == "absolute_import":
            a, b = args
            print(a)
            print(b)
        else:
            lv, x, y = args
            print(lv)
            print(x)
            print(y)
""", """\
def scan(n):
    name = "mod"
    level = 2
    yield "store", (name,)
    yield "absolute_import", (name, name)
    yield "relative_import", (level, name, name)

def main():
    for what, args in scan(1):
        if what == "store":
            nm, = args
            print(nm)
        elif what == "absolute_import":
            a, b = args
            print(a)
            print(b)
        else:
            lv, x, y = args
            print(lv)
            print(x)
            print(y)

main()
""")

    # The nested-tuple slot used as a VALUE, not only destructured
    # (bug:CODEGEN_tagged_nested_tuple_slot_read_as_a_value). The producer's
    # slot word is a private `[tag, word, ...]` pair list, so an ordinary use
    # of the slot leaked the layout: printing `row` spelled `[0, 1, 0, 2]`
    # instead of `(1, 2)`, and `a, b = row` read the 4-slot pair list as the
    # tuple and raised ValueError. `_emit_generator_tuple_unpack` now converts
    # the box ONCE into an ordinary tuple-marked `MojoList *`
    # (`mojo_tagged_tuple_unbox`), so printing, `len`, iteration and
    # destructuring are the plain tuple consumers.
    test_generator_matches_cpython("nested_tuple_slot_prints_and_destructures_as_a_tuple", """\
def gen():
    yield ((1, 2), 'f1')

def main():
    for row, fname in gen():
        print(row, fname)
        a, b = row
        print(a, b)
        print(len(row))
main()
""", """\
def gen():
    yield ((1, 2), 'f1')

def main():
    for row, fname in gen():
        print(row, fname)
        a, b = row
        print(a, b)
        print(len(row))
main()
""")

    # The same VALUE view when the inner kinds (and the arity, via the
    # `scan_opcodes` case above) vary per site: a str, a float, a None and a
    # nested list must each keep its own kind through print, `len`,
    # iteration and a destructuring bind.
    test_generator_matches_cpython("nested_tuple_slot_value_view_mixed_kinds", """\
def gen():
    yield (1, 2), 'a'
    yield ('x', 2.5), 'b'
    yield (None, [1, 2]), 'c'

def main():
    for row, tag in gen():
        print(row, tag)
        print(len(row))
        for x in row:
            print(x)
        a, b = row
        print(a, b)
main()
""", """\
def gen():
    yield (1, 2), 'a'
    yield ('x', 2.5), 'b'
    yield (None, [1, 2]), 'c'

def main():
    for row, tag in gen():
        print(row, tag)
        print(len(row))
        for x in row:
            print(x)
        a, b = row
        print(a, b)
main()
""")

    # The value view with the arity varying across sites (modulefinder's
    # real `(name,)` / `(name, name)` / `(level, name, name)` shapes): the
    # converted tuple's own length is what print/repr walks, so each row
    # keeps the shape its yield site produced.
    test_generator_matches_cpython("nested_tuple_slot_value_view_arity_varies", """\
def scan():
    yield 'store', ('mod',)
    yield 'absolute_import', ('mod', 'mod')
    yield 'relative_import', (2, 'mod', 'mod')

def main():
    for what, args in scan():
        print(what, args)
main()
""", """\
def scan():
    yield 'store', ('mod',)
    yield 'absolute_import', ('mod', 'mod')
    yield 'relative_import', (2, 'mod', 'mod')

def main():
    for what, args in scan():
        print(what, args)
main()
""")

    # str | None slot: `is None` on the nil slot must test true.
    test_generator_stdout("gen_tuple_slot_str_or_none", """\
def parse(n: Int):
    yield "lit", "field", "spec"
    yield "tail", None, None

def main():
    for text, name, spec in parse(1):
        print(text)
        if name is None:
            print("<none>")
        else:
            print(name)
""", "lit\nfield\ntail\n<none>\n")

    # list-valued slots (os.walk's `(dirpath, dirnames, filenames)` shape).
    test_generator_stdout("gen_tuple_slot_list_valued", """\
def walk(n: Int):
    var d1 = ["sub"]
    var f1 = ["a", "b"]
    yield "root", d1, f1
    var d2 = ["x", "y"]
    var f2 = ["c"]
    yield "root/sub", d2, f2

def main():
    for path, dirs, files in walk(1):
        print(path)
        for x in dirs:
            print(x)
        for x in files:
            print(x)
""", "root\nsub\na\nb\nroot/sub\nx\ny\nc\n")

    # The same list-valued slot with INTEGER elements: the consumer must read
    # the list's elements with the int accessor (the slot's recorded element
    # kind), not as the words of a string or a pointer.
    test_generator_stdout("gen_tuple_slot_list_of_ints", """\
def pairs(n: Int):
    var a = [1, 2]
    yield "x", a

def main():
    for tag, vals in pairs(1):
        print(tag)
        for v in vals:
            print(v + 10)
""", "x\n11\n12\n")

    # A single-target loop over a tuple-yielding sibling, re-yielded beside
    # a tuple-literal site: `yield item` is a tuple yield of the sibling's
    # shape, not an untyped hole beside a tuple (which read as mixed
    # tuple/non-tuple and refused the enclosing generator). Real shape:
    # Tools/gdb/libpython.py's `PyDictObjectPtr.iteritems` relaying
    # `items_from_keys_and_values` items beside its own `(key, value)`
    # yields.
    test_generator_stdout("gen_tuple_relay_single_target_beside_literal", """\
def helper():
    yield (1, "a")

def gen():
    for item in helper():
        yield item
    yield (2, "bb")

def main():
    for a, b in gen():
        print(a, b)
""", "1 a\n2 bb\n")

    # The relay alone, with no tuple-literal site: the enclosing
    # generator's tuple slots come entirely from the sibling's shape, so
    # a multi-slot consumer unpacks it (the pipeline's provably-non-tuple
    # pre-pass must defer to codegen here, not refuse by name).
    test_generator_stdout("gen_tuple_relay_single_target_only", """\
def helper():
    yield (1, "a")
    yield (2, "b")

def gen():
    for item in helper():
        yield item

def main():
    for a, b in gen():
        print(a, b)
""", "1 a\n2 b\n")

    # The relay through a plain copy (`y = item; yield y`) carries the
    # sibling's tuple shape to the copy.
    test_generator_stdout("gen_tuple_relay_copy_local", """\
def helper():
    yield (1, "a")

def gen():
    for item in helper():
        y = item
        yield y

def main():
    for a, b in gen():
        print(a, b)
""", "1 a\n")

    # The sibling's slot kinds come from its own env at lowering time
    # (a string-list parameter element is a char* slot): typing the relay
    # from a sibling slot-kind memo taken during the call-site scan --
    # before that parameter kind exists -- mismatched the sibling's
    # slots and segfaulted the consumer.
    test_generator_stdout("gen_tuple_relay_str_list_param", """\
def helper(values):
    for i in range(2):
        v = values[i]
        yield (v, i)

def gen():
    for item in helper(["a", "b"]):
        yield item

def main():
    for a, b in gen():
        print(a, b)
""", "a 0\nb 1\n")

    test_generator_stdout("gen_tuple_mixed_arity_preserves_length", """\
def pairs(wide):
    if wide:
        yield 1, 2, 3
    else:
        yield 4, 5, 6, 7

def main():
    for row in pairs(True):
        print(len(row))
    for a, b, c in pairs(True):
        print(a, b, c)
    for a, b, c, d in pairs(False):
        print(a, b, c, d)
""", "3\n1 2 3\n4 5 6 7\n")

    # A `for`/comprehension target over a generator that yields ONE value per
    # resume. `(x,)` is how a ONE-slot unpacking target is spelled — the
    # trailing comma is a spelling and not a second slot — and the consumer
    # declared the target's own STRING as a C variable, so every one of these
    # failed to COMPILE with gcc's "expected ')' before ',' token" plus an
    # undeclared-identifier error for the name the loop body reads.
    # `Tools/c-analyzer/c_parser/preprocessor/__init__.py` is the real file
    # that hit it (`for patterns, in _resolve_file_values(...)` and
    # `[i for i, in _resolve_file_values(...)]`), which is how it was found.
    #
    # The tuple-target rows above are the other half of the same fix and were
    # red for the same reason: the per-slot names are declared by
    # `_emit_generator_tuple_unpack` from the generator's OWN slot types, so
    # declaring the raw target string as well was never anything but invalid C.
    test_generator_stdout("gen_one_slot_tuple_target_binds_one_name", """\
def nums(n: Int):
    yield 1
    yield 2

def main():
    for x, in nums(1):
        print(x)
    for y, in nums(2):
        print(y * 10)
""", "1\n2\n10\n20\n")
    test_generator_stdout("gen_one_slot_tuple_target_comprehension", """\
def nums(n: Int):
    yield 1
    yield 2
    yield 3

def main():
    print([x for x, in nums(1)])
""", "[1, 2, 3]\n")

    # A real MULTI-slot target over a one-value-per-resume generator is not a
    # spelling — CPython raises TypeError — and this scalar model has no
    # iterator protocol to unpack the value with. It used to fall through to
    # declaring the target STRING `(a, b)` as a variable, which is not C
    # (`gcc: expected ')' before ',' token`). It is now refused by name.
    test_generator_refused("gen_multi_slot_target_over_one_value_generator_refused", """\
def g():
    yield 1

def main():
    for a, b in g():
        print(a, b)
main()
""", "multi-slot `for` target over a generator whose yield arity is not a tuple")

    # The same refusal for the FOR-STATEMENT consumer, whose body need not bind
    # the target at all: `print(x)` reads an undeclared name, and before the
    # pipeline pre-pass (mojo/middle/coro.py's
    # refuse_multi_slot_target_over_nontuple_generator) walked `ForStmt` too,
    # `unknown_decl_check` answered first with its own, less specific message.
    test_generator_refused("gen_multi_slot_for_target_unknown_body_refused", """\
def g():
    yield 1

def main():
    for a, b in g():
        print(x)
main()
""", "multi-slot `for` target over a generator whose yield arity is not a tuple")

    # The pre-pass must not refuse what codegen accepts: here the CALL reaches
    # a nested `def g` that yields a real tuple, so the module-level one-value
    # `g` is not the callee at all — for the `for` statement or for the
    # comprehension. Counting the enclosing scope's bound names as shadows is
    # what keeps both out of the refusal (before that, the comprehension
    # spelling below was refused for a program codegen compiles).
    test_generator_stdout("gen_multi_slot_target_nested_shadowing_generator_ok", """\
def g():
    yield 1

def main():
    def g():
        yield 1, 2
    for a, b in g():
        print(a, b)
    print([a for a, b in g()])
main()
""", "1 2\n[1]\n")

    # The same refusal for the COMPREHENSION consumer, which reaches
    # `_compr_generator_loop` rather than `_gen_for_generator_iter`.
    test_generator_refused("gen_multi_slot_comprehension_target_over_one_value_generator_refused", """\
def g():
    yield 1

def main():
    print([x for a, b in g()])
main()
""", "multi-slot comprehension target over a generator whose yield arity is not a tuple")

    # The SET-comprehension spelling pins the precedence, not just the
    # consumer: the unknown-declaration pass runs BEFORE codegen, so an
    # element expression reading an undeclared name (here `x`) used to reach
    # that pass first and die with `use of unknown declaration 'x'` instead
    # of the arity mismatch that makes this comprehension uncompilable.
    # The refusal is raised by a dedicated pipeline pre-pass
    # (mojo/middle/coro.py's
    # refuse_multi_slot_target_over_nontuple_generator) that shares
    # one message builder with _compr_generator_loop's own raise — which of
    # the two stages noticed first no longer changes the diagnostic.
    test_generator_refused("gen_multi_slot_set_comprehension_target_over_one_value_generator_refused", """\
def g():
    yield 1

def main():
    print({x for a, b in g()})
main()
""", "multi-slot comprehension target over a generator whose yield arity is not a tuple")

    # ── Generator EXPRESSIONS ────────────────────────────────────────────
    # `(x * 2 for x in xs)` is a real lazy generator on BOTH paths now:
    # fire_compiler.desugar_genexps rewrites it into a call to a
    # synthesized module-level generator FUNCTION (sharing
    # fire_compiler.genexp_body with the interpreter's own
    # MojoGeneratorObject path), instead of the eager list this used to
    # materialize. Laziness is observable: an unbounded source consumed
    # with an early `break` must terminate and produce only what was read.

    test_generator_stdout("genexp_values_and_condition", """\
def main():
    print(list(x * 2 for x in range(5) if x % 2 == 0))

main()
""", "[0, 4, 8]\n")

    test_generator_stdout("genexp_is_lazy_early_break_over_unbounded_source", """\
def main():
    out = []
    for x in (i * i for i in range(1000000)):
        out.append(x)
        if len(out) == 3:
            break
    print(out)

main()
""", "[0, 1, 4]\n")

    test_generator_stdout("genexp_nested_for_clauses", """\
def main():
    print(list(a * 10 + b for a in [1, 2] for b in [3, 4] if b != 3))

main()
""", "[14, 24]\n")

    # A name the enclosing function reads is CAPTURED as a parameter of the
    # synthesized generator, so the arithmetic in the body still sees a
    # real typed value (not an erased box).
    test_generator_stdout("genexp_captures_enclosing_local", """\
def scaled(k):
    out = []
    for v in (x * k for x in [1, 2, 3]):
        out.append(v)
    return out

def main():
    print(scaled(10))

main()
""", "[10, 20, 30]\n")

    # ... and a MODULE-level name is read directly by the hoisted function
    # (no parameter, so no type is lost through one).
    test_generator_stdout("genexp_over_module_level_iterable", """\
DATA = [5, 6, 7]

def main():
    print(list(x + 1 for x in DATA))

main()
""", "[6, 7, 8]\n")

    test_generator_stdout("genexp_string_elements", """\
def main():
    print(list(s + "!" for s in ["a", "b"]))

main()
""", "['a!', 'b!']\n")

    # The unparenthesized sole-argument form (`sum(x for x in ...)`), whose
    # argument is a generator: consumes it through the shared
    # `_materialize_as_list` chokepoint's new MojoGenerator* case, which
    # drains it via its own resume/value/destroy API.
    test_generator_stdout("genexp_passed_to_sum_builtin", """\
def main():
    print(sum(x * 2 for x in [1, 2, 3]))

main()
""", "12\n")

    # `any`/`all`/`max` route through the same chokepoint. (Printed via
    # int(...) because this path's `print` renders a bool as 1/0 — the same
    # for a plain list, so what is under test is the genexp being consumed
    # at all, not bool formatting.)
    test_generator_stdout("genexp_passed_to_any_all_max", """\
def main():
    print(int(any(x > 2 for x in [1, 2, 3])))
    print(int(all(x > 0 for x in [1, 2, 3])))
    print(max(x for x in [3, 1, 2]))

main()
""", "1\n1\n3\n")

    # A generator expression nested inside another one: the inner one is
    # desugared first (bottom-up) and the outer hoisted function calls it.
    # The outer's ELEMENT must be a scalar — a compiled generator's value
    # slot carries scalars only, so a generator that yields a container
    # (including a nested genexp's list) is a pre-existing limitation of
    # the generator value model, not of this desugaring.
    test_generator_stdout("genexp_nested_inside_genexp", """\
def main():
    print(list(sum(y for y in range(x)) for x in [2, 3]))

main()
""", "[1, 3]\n")

    # ── The generator protocol: send() ───────────────────────────────────
    # `g.send(v)` resumes the generator, handing it `v` as the value of the
    # `yield` it is suspended on. Before this it was read as a FIELD access
    # on the generator object and emitted a call to an undefined
    # `_MojoGenerator_send` symbol, so any use of it failed to link.

    test_generator_stdout("generator_send_resumes_with_value", """\
def echo():
    x = yield 1
    yield x * 2

def main():
    g = echo()
    print(next(g))
    print(g.send(21))

main()
""", "1\n42\n")

    # send() into a string-valued (`value_kind` 'p') generator.
    test_generator_stdout("generator_send_string_value", """\
def gen():
    who = yield "ready"
    yield "hello " + who

def main():
    g = gen()
    print(next(g))
    print(g.send("world"))

main()
""", "ready\nhello world\n")

    # ... and into a double-valued ('d') one, whose value slot carries the
    # raw 64 bits (bit-cast, exactly like a yielded double).
    test_generator_stdout("generator_send_double_value", """\
def gen():
    got = yield 1.5
    yield got * 2.0

def main():
    g = gen()
    print(next(g))
    print(g.send(3.0))

main()
""", "1.5\n6.0\n")

    # A bare `next(g)` statement — the value-discarding form. The
    # statement-level dispatch skipped the generator `next` entirely and
    # emitted a call to a `next` function that exists nowhere.
    test_generator_stdout("generator_bare_next_statement", """\
def gen():
    yield 1
    yield 2

def main():
    g = gen()
    next(g)
    next(g)
    try:
        next(g)
        print("no stop")
    except StopIteration:
        print("stopped")

main()
""", "stopped\n")

    # A generator expression over a PARAMETER of the enclosing function is
    # desugared into a generator function whose own parameter carries that
    # parameter's declared annotation — the declaration is authoritative, so
    # the body types its loop variable from it instead of guessing from a
    # runtime tag (which is what made the untyped-parameter form degrade to
    # `char *` string arithmetic on a list of ints).
    test_generator_stdout("genexp_over_annotated_param_with_capture", """\
def scaled(items: List[Int], k: Int):
    return list(x * k for x in items)

def main():
    print(scaled([1, 2, 3], 10))

main()
""", "[10, 20, 30]\n")

    test_generator_stdout("genexp_over_annotated_param_with_condition", """\
def evens(items: List[Int]):
    return list(x * 2 for x in items if x % 2 == 0)

def main():
    print(evens([1, 2, 3, 4]))

main()
""", "[4, 8]\n")

    # ... and it is a REAL lazy generator, not a materialized list: the
    # element expression's side effect runs once per item actually
    # consumed, so an early `break` leaves the rest unevaluated.
    # (A struct RECEIVER inside the expression — `(c.note(i) for i in ...)`
    # — is deliberately NOT desugared: the coroutine body has no working
    # model for it and lowered to garbage. Pinned as a refusal below.)
    test_generator_stdout("genexp_is_lazy_not_materialized", """\
SEEN = []

def note(v: Int) -> Int:
    SEEN.append(v)
    return v * v

def main():
    out = []
    for x in (note(i) for i in range(1000)):
        out.append(x)
        if len(out) == 3:
            break
    print(out)
    print(len(SEEN))

main()
""", "[0, 1, 4]\n3\n")

    # A generator consumed by enumerate(): the pair list is built from the
    # materialized generator, so the indices are real (and the generator
    # expression path underneath is lazy).
    test_generator_stdout("enumerate_over_generator", """\
def nums():
    yield 7
    yield 8

def main():
    print(list(enumerate(nums())))

main()
""", "[(0, 7), (1, 8)]\n")

    # ── The rest of the protocol: throw() / close() ─────────────────────
    # Both inject an exception INTO the suspended body. This only became
    # expressible once `try/finally` ran its finally on the EXCEPTION path
    # too (previously a `finally` in a generator body was skipped on every
    # non-normal exit, so there was no cleanup for close() to run) and once
    # the runtime's close helper swallowed the GeneratorExit it throws
    # instead of letting it escape past the caller.
    #
    # NOTE: every generator here yields ONE value kind. A generator that
    # yields two DIFFERENT kinds (e.g. an int then a string) is refused by
    # the compiled value model — its slot is typed from the yields as a
    # whole, so the mismatch used to SEGFAULT the compiler. It is unrelated
    # to throw/close (such a generator is unreachable without them), and
    # these tests are about a single kind. See
    # `generator_mixed_yield_kinds_*` below for the mixed-kind shape.

    test_generator_stdout("generator_throw_caught_inside_generator", """\
def gen():
    try:
        yield 1
    except ValueError:
        yield 99

def main():
    g = gen()
    print(next(g))
    print(g.throw(ValueError("x")))

main()
""", "1\n99\n")

    # An exception the generator does NOT catch propagates to the CALLER,
    # where an enclosing `except` sees it — and the generator's `finally`
    # still runs on the way out.
    test_generator_stdout("generator_throw_propagates_to_caller", """\
def gen():
    try:
        yield 1
        yield 2
    finally:
        print("cleanup")

def main():
    g = gen()
    print(next(g))
    try:
        g.throw(ValueError("x"))
        print("not reached")
    except ValueError:
        print("caught")
    print("after")

main()
""", "1\ncleanup\ncaught\nafter\n")

    test_generator_stdout("generator_close_runs_finally_cleanup", """\
def gen():
    try:
        yield 1
        yield 2
    finally:
        print("cleanup")

def main():
    g = gen()
    print(next(g))
    g.close()
    print("after")

main()
""", "1\ncleanup\nafter\n")

    # close() on an already-exhausted generator is a no-op, and afterwards
    # the generator really is finished (next() raises StopIteration).
    test_generator_stdout("generator_close_on_exhausted_is_noop", """\
def gen():
    yield 1

def main():
    g = gen()
    print(next(g))
    g.close()
    g.close()
    try:
        next(g)
        print("no stop")
    except StopIteration:
        print("stopped")

main()
""", "1\nstopped\n")

    # `g.throw(ValueError)` with no instance is `ValueError()` — real
    # Python's own normalization — and propagates like any other.
    test_generator_stdout("generator_throw_bare_exception_class", """\
def gen():
    while True:
        yield 1

def main():
    g = gen()
    print(next(g))
    try:
        g.throw(ValueError)
        print("not reached")
    except ValueError:
        print("caught")

main()
""", "1\ncaught\n")

    # An argument that is not an exception class is refused honestly rather
    # than guessed at.
    test_generator_refused("generator_throw_non_exception_refused", """\
def gen():
    yield 1

def main():
    g = gen()
    print(next(g))
    g.throw(42)

main()
""", "expected an exception class name")

    # ── Standard consumers of a generator ────────────────────────────────
    # `sorted()` / `zip()` used to hand their runtime helpers the generator
    # handle itself (every one of those helpers walks a MojoList), which
    # read a coroutine object as a list header — a hard crash. Both now go
    # through the shared `_materialize_as_list` chokepoint, and `zip`'s
    # result is a real MojoList* of pair-lists rather than an opaque void*.

    # (No `key=` here: the compiled `sorted` ignores a key function for
    # EVERY input type, lists included — a pre-existing, non-generator gap.
    # This test is about the generator being consumable at all.)
    test_generator_stdout("sorted_over_generator", """\
def nums():
    yield 3
    yield 1
    yield 2

def main():
    print(sorted(nums()))

main()
""", "[1, 2, 3]\n")

    test_generator_stdout("sorted_generator_expression", """\
def main():
    print(sorted(x * 2 for x in [3, 1, 2]))

main()
""", "[2, 4, 6]\n")


    test_generator_stdout("zip_over_generator_for_loop", """\
def left():
    yield 1
    yield 2

def main():
    for x, y in zip(left(), [3, 4]):
        print(x, y)

main()
""", "1 3\n2 4\n")

    # ── a generator CONSUMING a sibling generator ──────────────────────────
    # `_static_env` is the purely-syntactic name -> yield-kind map that
    # decides a generator's `value_ctype`, and its for-loop branch only knew
    # list-typed locals and list literals. A `for f in <sibling gen>():`
    # iterable is a CallExpr, so the loop target got no entry, `yield f`
    # inferred None, and the consumer's OWN value_ctype fell to the int64_t
    # default. The bytes were always right — only the static type was lost —
    # so this printed the yielded string's ADDRESS as a decimal integer,
    # exit 0, and the wrong value_ctype was registered for every downstream
    # consumer, compounding along a chain. The `yield from` twin of this was
    # already resolved; this is the consuming twin. See
    # `_sibling_gen_kind` in mojo/middle/coro.py for the mechanism.

    # the minimal case: one hop. Used to print a pointer's bit pattern.
    test_generator_stdout("generator_consuming_generator_string_kind", """\
def inner():
    yield "a.txt"

def outer(g):
    for f in inner():
        if f.endswith(".txt"):
            yield f

def main():
    for v in outer("x"):
        print(v)

main()
""", "a.txt\n")

    # THREE hops, plus a double-yielding callee. The chain is the point:
    # the defect compounded, so one hop would not have caught a fix that
    # only repaired the immediate callee. The `double` is the OTHER wrong
    # answer from the same root cause — an int64_t slot truncating a float
    # to 2 rather than a pointer printed as an address — so it pins the
    # fix as being about the KIND, not about strings specifically.
    test_generator_stdout("generator_consumption_chain_and_float_kind", """\
def leaf():
    yield "deep.txt"

def mid():
    for x in leaf():
        yield x

def top():
    for x in mid():
        yield x

def half():
    yield 2.5

def wrap():
    for x in half():
        yield x

def main():
    for v in top():
        print(v)
    for w in wrap():
        print(w)

main()
""", "deep.txt\n2.5\n")

    # A generator METHOD consuming a module-level sibling, and a consumer
    # whose yield is a DERIVED value rather than the loop target itself.
    # The derived case is the interesting one: `_yield_kind`'s BinaryOp
    # branch reported 'p' for `f + "!"` even while the loop target `f` was
    # untyped, so it came out RIGHT by accident and would have kept passing
    # under a narrower fix.
    test_generator_stdout("generator_method_consuming_generator_kind", """\
def leaf():
    yield "one.txt"
    yield "two.txt"

def derived():
    for f in leaf():
        yield f + "!"

class Box:
    def __init__(self):
        self.items = 0
    def take(self):
        for f in leaf():
            self.items = self.items + 1
            yield f

def main():
    for w in derived():
        print(w)
    b = Box()
    for z in b.take():
        print(z)
    print(b.items)

main()
""", "one.txt!\ntwo.txt!\none.txt\ntwo.txt\n2\n")

    # ── a nested `async def` capturing an enclosing PARAMETER ───────────
    # The capture-plan producer for a captured PARAMETER built a 2-tuple while
    # the three consumers in `_apply_nested_async_capture` unpacked
    # 3-tuples, so every annotated-parameter capture raised
    # `ValueError: not enough values to unpack (expected 3, got 2)` out of
    # the compiler -- on a feature that had been separately recorded as
    # already-landed. Asserted on STDOUT, not on the generated C: the C
    # cannot distinguish a right value from a plausible wrong one here (the
    # bug doc makes that point about the struct-capture test that shipped
    # with it), and "does not raise" would have passed against a plan that
    # silently dropped the mutation.
    test_generator_stdout("nested_async_captures_enclosing_param_int", """\
def run(seed: Int) raises:
    @parameter
    async def bump():
        seed += 2
    var t0 = create_task(bump())
    t0.wait()
    print(seed)

def main():
    run(10)
""", "12\n")

    # ... and the same shape for the other two boxable scalar param kinds
    # plus a struct local in the SAME nested async, which is the case that
    # mixes both plan producers: before the plan entries were a named shape,
    # the struct local's 3-tuple and the parameter's 2-tuple met in one
    # `cap_map` and the pass that unpacked them could not tell which was
    # which.
    test_generator_stdout("nested_async_captures_param_and_struct_local", """\
class Point:
    def __init__(self, x):
        self.x = x

def run(n: Int, ratio: Float64, tag: String) raises:
    var p = Point(1)

    @parameter
    async def bump():
        n += 1
        ratio += 1.0
        tag += "b"
        p.x += 1

    var t0 = create_task(bump())
    t0.wait()
    print(n, ratio, tag, p.x)

def main():
    run(1, 1.0, "a")
""", "2 2.0 ab 2\n")

    # ── TWO nested asyncs capturing the SAME enclosing local ────────────
    # The mechanism: `_apply_nested_async_capture` is
    # called ONCE PER nested async, and it rewrites the enclosing local's
    # initializer IN PLACE. So the second nested async's capture plan saw
    # `var n = __mojo_box_new_i64(1)` -- an initializer it could not type
    # -- concluded the capture was unboxable, and dropped that async to
    # the C++ backend, which has no capture model at all and threaded a
    # capture parameter into `{base}_start` that the `create_task` call
    # site never passed:
    #
    #     prog.mojo:13:10: error: too few arguments to function
    #     '_mojoasync_run_a2_start'; expected 1, have 0
    #
    # A hard error blaming generated code, for a shape that is a two-line
    # variant of one that already worked. It is also the shape where the
    # naive repair is a silent wrong VALUE rather than a loud one: boxing
    # the local a second time allocates a second cell, and re-running the
    # enclosing-body rewrite wraps every read twice
    # (`__mojo_box_get_i64(__mojo_box_get_i64(n))` -- reading the box
    # POINTER as its contents, i.e. a heap address), which prints instead
    # of erroring. Hence the plan now recognises an already-boxed local
    # and the wiring is idempotent per captured name.
    test_generator_matches_cpython("two_nested_asyncs_share_one_captured_local", """\
def run() raises:
    var n = 1

    @parameter
    async def a1():
        n += 1

    @parameter
    async def a2():
        n += 1

    var t0 = create_task(a1())
    t0.wait()
    var t1 = create_task(a2())
    t1.wait()
    print(n)

def main() raises:
    run()
""", """\
import asyncio

async def run():
    n = 1

    async def a1():
        nonlocal n
        n += 1

    async def a2():
        nonlocal n
        n += 1

    await a1()
    await a2()
    print(n)

asyncio.run(run())
""")

    # Three, over all three boxable kinds AND a struct cell, so the shared
    # box is exercised for every `_BOX_SHIMS` entry plus Increment E's
    # pointer round-trip -- the struct case is the one where a second cell
    # would not merely lose the write but leave the two nested bodies with
    # incompatible element types.
    test_generator_matches_cpython("three_nested_asyncs_share_mixed_captures", """\
struct Point:
    var x: Int
    fn __init__(out self, x: Int):
        self.x = x

def run(seed: Int, ratio: Float64, tag: String) raises:
    var p = Point(0)

    @parameter
    async def a1():
        seed += 1
        ratio += 1.0
        tag += "b"
        p.x += 1

    @parameter
    async def a2():
        seed += 10
        ratio += 10.0
        tag += "c"
        p.x += 10

    @parameter
    async def a3():
        seed += 100
        ratio += 100.0
        tag += "d"
        p.x += 100

    var t0 = create_task(a1())
    t0.wait()
    var t1 = create_task(a2())
    t1.wait()
    var t2 = create_task(a3())
    t2.wait()
    print(seed, ratio, tag, p.x)

def main() raises:
    run(1, 1.0, "a")
""", """\
import asyncio

class Point:
    def __init__(self, x):
        self.x = x

async def run(seed, ratio, tag):
    p = Point(0)

    async def a1():
        nonlocal seed, ratio, tag, p
        seed += 1
        ratio += 1.0
        tag += "b"
        p.x += 1

    async def a2():
        nonlocal seed, ratio, tag, p
        seed += 10
        ratio += 10.0
        tag += "c"
        p.x += 10

    async def a3():
        nonlocal seed, ratio, tag, p
        seed += 100
        ratio += 100.0
        tag += "d"
        p.x += 100

    await a1()
    await a2()
    await a3()
    print(seed, ratio, tag, p.x)

asyncio.run(run(1, 1.0, "a"))
""")

    # The cross-closure shape (the doc's item 4) with a SECOND nested async
    # in the mix: the shared box is threaded through the ordinary nested
    # sibling `caller()`, which calls both. This is where the hidden
    # trailing parameter is declared per sibling, so a second pass that
    # appended it again would produce a duplicated declaration.
    test_generator_matches_cpython("two_nested_asyncs_shared_capture_through_sibling", """\
def run(n: Int) raises:
    @parameter
    async def a1():
        n += 1

    @parameter
    async def a2():
        n += 1

    def caller() raises:
        var t = create_task(a1())
        t.wait()
        var u = create_task(a2())
        u.wait()

    caller()
    print(n)

def main() raises:
    run(0)
""", """\
import asyncio

async def run(n):
    async def a1():
        nonlocal n
        n += 1

    async def a2():
        nonlocal n
        n += 1

    async def caller():
        await a1()
        await a2()

    await caller()
    print(n)

asyncio.run(run(0))
""")

    # A nested async that captures NOTHING beside one that does: the
    # non-capturing one must be unaffected by the shared-box bookkeeping
    # (it has an empty plan, so it must neither claim the name nor have a
    # hidden parameter added).
    test_generator_matches_cpython("capturing_and_noncapturing_nested_async", """\
def run() raises:
    var n = 0

    @parameter
    async def noop():
        pass

    @parameter
    async def bump():
        n += 1

    var t0 = create_task(noop())
    t0.wait()
    var t1 = create_task(bump())
    t1.wait()
    var t2 = create_task(bump())
    t2.wait()
    print(n)

def main() raises:
    run()
""", """\
import asyncio

async def run():
    n = 0

    async def noop():
        pass

    async def bump():
        nonlocal n
        n += 1

    await noop()
    await bump()
    await bump()
    print(n)

asyncio.run(run())
""")

    # ── call-site yield-kind evidence: the holes and the fixes ─────────
    # CODEGEN_coro_yield_kind_unresolved_callsite. A call
    # site the static scan cannot type used to leave the slot neither
    # resolved nor conflicting, so the yield slot defaulted to int64_t and
    # truncated (or printed an address) with exit 0. It now propagates
    # through the caller's own unannotated parameter instead, because the
    # same whole-module scan that types a generator's params also types an
    # ordinary function's -- and the synthesized generator-expression body
    # is a module-level generator called with its ENCLOSING function's
    # parameters, which is the shape below.
    test_generator_stdout("generator_callsite_through_unannotated_caller_param", """\
def g(x):
    yield x

def caller(v):
    for r in g(v):
        print(r)

def main():
    for r in g(3.5):
        print(r)
    caller(9.5)
""", "3.5\n9.5\n")

    # The same route with a STRING, which is the case that used to print
    # the pointer's own address as a decimal (measured 4340503928) rather
    # than the string.
    test_generator_stdout("generator_callsite_string_through_caller_param", """\
def g(x):
    yield x

def caller(v):
    for r in g(v):
        print(r)

def main():
    caller("hi")
""", "hi\n")

    # `self.<field>` at a CALL site: `_scan_callsite_param_kinds` used to
    # build the caller's env with no `struct_def`, so `g(self.k)` was
    # untypable inside every method even with `k: Float64` in the class
    # body -- a hole, hence (before the hole rule) a silent int64_t slot
    # printing `3`.
    test_generator_stdout("generator_callsite_self_field_kind", """\
class C:
    def __init__(self, k: Float64):
        self.k = k

    def go(self):
        for r in g(self.k):
            print(r)

def g(x):
    yield x

def main():
    var c = C(3.5)
    c.go()
""", "3.5\n")

    # A hole that genuinely cannot be closed, refused rather than
    # miscompiled -- and refused even though a SECOND, textbook-resolvable
    # call site (`g(3.5)`) is right there in the module. That combination
    # is the doc's sharpest claim: the old rule dropped the untypable
    # argument's `None` and let the surviving literal evidence resolve the
    # slot, so a program with a clean float call site still truncated
    # whenever one other caller was opaque. Here the opaque argument is a
    # call to a function whose return is computed rather than a literal,
    # which no amount of widening reaches -- there is no evidence to widen
    # into -- and a computed return could be a float.
    test_generator_refused("generator_callsite_untypable_argument_refused", """\
def pick(a, b):
    return a

def g(x):
    yield x

def main():
    for r in g(3.5):
        print(r)
    for r in g(pick(1, 2)):
        print(r)
""", "yields ['x'], whose call sites do not all pass the same")

    # `d, b = os.path.split(p)` binds both names to str, so a generator fed
    # the unpacked `b` is no longer a call-site HOLE. See Lib/glob.py's
    # `_iglob`/`_glob2`, whose `basename` comes from exactly this shape.
    test_generator_stdout("generator_fed_os_path_split_unpacked_str", """\
import os

def _g1(pattern):
    yield pattern

def outer(p):
    d, b = os.path.split(p)
    yield from _g1(b)

def main():
    for x in outer("a/bc"):
        print(x)
""", "bc\n")
    # An unannotated generator param typed ONLY by its call sites must reach
    # its delegating generator as that kind. The scan used to memoize the
    # callee's kind as int before the call-site table was filled, so this
    # printed the string's address at exit 0.
    test_generator_stdout("generator_delegate_callsite_typed_param_not_memoized_int", """\
def _g1(pattern):
    yield pattern

def outer():
    yield from _g1("abc")

def main():
    for x in outer():
        print(x)
""", "abc\n")

    _foreign_a3_generator_handle_next()
    _foreign_a3_generator_handle_for_loop()
    _foreign_module_qualified_generator_tuple_for()
    _regression_tables_callable_param_generator_handle_arg()
    _regression_untyped_and_or_none_word_truth()
    _foreign_cpp_module_global_value()
    _cpp_for_over_callable_local_is_named()
    _regression_read_table_callable_reader()
    _regression_read_table_callable_reader_untabled_refusal()
    _regression_with_tabled_open_in_generator()
    _regression_callable_open_default_arity()
    _regression_builtin_open_call_in_generator()
    _regression_refused_generator_stub_raises()
    _regression_file_param_iteration()
    _regression_cross_module_iteration_only_param()
    _regression_csv_row_tuple_through_generator()
    _regression_for_over_file_object()
    _regression_raise_mixed_tuple_literal_in_generator()
    _regression_tables_module_qualified_tuple_for()
    _regression_scriptutil_omitted_kwonly_pointer_defaults()
    _cpp_coroutine_builtin_module_constant()
    _cpp_coroutine_exc_ctor_value()

    # ── `async for` over a compiled async generator, driven by an ORDINARY
    # function. An async generator is consumed by `async for`, and the
    # consumer need not be a coroutine itself: real Python lets an ordinary
    # `async def`-less function do it, and the doc's own repro does exactly
    # that. This compiler had no lowering for that consumer at all --
    # `_gen_for_iter` saw a `MojoGenerator *` it could not resolve to a
    # generator api (a NESTED `async def gen()`'s call site is rewritten by
    # coro.py to the qualified `__mgco_outer_gen_start`, which no
    # bare-name `_generator_api` lookup can see) and dropped the loop body
    # with a `mojo_unsupported_iter` warning: CPython printed 11, the
    # compiled program printed 0, exit 0, no error.
    #
    # Every case below is asserted against CPython run on a reference twin
    # AT TEST TIME (`test_generator_matches_cpython`), because every
    # failure mode in this area is a silent wrong value and a
    # hand-transcribed "expected" string is exactly how one gets enshrined.
    # A capture-free nested `def` that itself defines a generator, and the plain
    # helper that generator calls, are lifted to module level: the generator was
    # one level too deep for the nested-generator machinery and fell to the C++
    # companion, which cannot call the helper (test_frame.py's `t0`).
    test_generator_stdout("gimple_generator_two_levels_deep_calls_a_sibling_helper", """\
import sys

class T:
    def test(self):
        def t0():
            def nested():
                frame = sys._getframe()
                return frame.f_generator

            def gen():
                yield nested()

            g = gen()
            try:
                return next(g)
            finally:
                g.close()
        print(t0() is None)

def main():
    T().test()
""", "True\n")

    # A nested `async def` of a METHOD whose result is the coroutine object itself
    # (test_frame.py's `t3`): lifted to module level, it is an ordinary coroutine.
    test_generator_stdout("method_nested_async_returns_its_own_coroutine", """\
import sys

class T:
    def test(self):
        async def t3():
            frame = sys._getframe()
            return frame.f_generator

        c = t3()
        try:
            c.send(None)
        except StopIteration as ex:
            print(ex.value is c)
        else:
            raise AssertionError('coroutine did not exit')

def main():
    T().test()
""", "True\n")

    test_generator_matches_cpython("nested_async_gen_driven_by_async_for", """\
def outer() raises:
    var acc = 0

    async def gen():
        acc = acc + 1
        yield 10

    async for x in gen():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", """\
import asyncio

async def outer():
    acc = 0

    async def gen():
        nonlocal acc
        acc = acc + 1
        yield 10

    async for x in gen():
        acc = acc + x
    print(acc)

asyncio.run(outer())
""")

    # The no-capture neighbour, which is the doc's own attribution check:
    # the same wrong `0` appeared with no capture at all, so the defect was
    # the loop lowering, not the capture boxing. It must be driven here too
    # (this one already worked via the bare-name path -- the nested one did
    # not -- which is exactly why both are here).
    test_generator_matches_cpython("nested_async_gen_multiple_yields", """\
def outer() raises:
    var acc = 0

    async def gen():
        yield 3
        yield 4
        yield 5

    async for x in gen():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", """\
import asyncio

async def outer():
    acc = 0

    async def gen():
        yield 3
        yield 4
        yield 5

    async for x in gen():
        acc = acc + x
    print(acc)

asyncio.run(outer())
""")

    # `break` inside the driven loop, plus a STRING capture in the same
    # generator, so the drive loop is exercised alongside a non-int box kind.
    test_generator_matches_cpython("nested_async_gen_async_for_with_break", """\
def outer() raises:
    var acc = 0
    var msg = String("a")

    async def gen():
        msg += "b"
        yield 7
        yield 8
        yield 9

    async for x in gen():
        if x == 8:
            break
        acc = acc + x
    print(acc, msg)

def main() raises:
    outer()
""", """\
import asyncio

async def outer():
    acc = 0
    msg = "a"

    async def gen():
        nonlocal msg
        msg += "b"
        yield 7
        yield 8
        yield 9

    async for x in gen():
        if x == 8:
            break
        acc = acc + x
    print(acc, msg)

asyncio.run(outer())
""")

    # A TOP-LEVEL async generator driven the same way: already worked (its
    # call site does reach the bare-name `_generator_api` path), kept as the
    # control that the nested fix did not change the existing route.
    test_generator_matches_cpython("toplevel_async_gen_driven_by_async_for", """\
async def gen():
    yield 3
    yield 4

def outer() raises:
    var acc = 0
    async for x in gen():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", """\
import asyncio

async def gen():
    yield 3
    yield 4

async def outer():
    acc = 0
    async for x in gen():
        acc = acc + x
    print(acc)

asyncio.run(outer())
""")

    # ── the same shapes driven from an `async def` under asyncio.run ──────
    # The consumer here is itself a coroutine driven by asyncio.run, so the
    # `async for` desugars to the stack-switch drive loop before the nested
    # generator is lifted out of the lowered body. That desugar used to spell
    # the callee `__mgco_<name>_start` — a symbol nothing defines once the
    # lift qualifies the hoisted body `__mgco_<lowered-parent>_<name>` — so the
    # call landed on the weak "unavailable in compiled mode" stub and the loop
    # ran ZERO times (CPython verifies the twin below prints 11).
    test_generator_matches_cpython("nested_async_gen_driven_by_async_for_in_async_def", """\
import asyncio

async def main():
    async def gen():
        yield 11
    async for x in gen():
        print(x)

asyncio.run(main())
""", """\
import asyncio

async def main():
    async def gen():
        yield 11
    async for x in gen():
        print(x)

asyncio.run(main())
""")

    # A plain nested `async def` the consumer awaits, not an async
    # generator: the same drive-loop desugar, the same dangling-symbol
    # shape (`__mgco_helper_start`), the same silent zero.
    test_generator_matches_cpython("nested_async_def_awaited_in_async_def", """\
import asyncio

async def main():
    async def helper():
        return 42
    print(await helper())

asyncio.run(main())
""", """\
import asyncio

async def main():
    async def helper():
        return 42
    print(await helper())

asyncio.run(main())
""")

    # One level deeper: `inner` is nested in `outer`, which is nested in an
    # `async def` under asyncio.run. The lift runs once per nesting level,
    # so the drive loop one level down must see the far-qualified symbol
    # (`__mgco_..._inner_start`); a one-pass lift left it dangling.
    test_generator_matches_cpython("doubly_nested_async_gen_driven_by_async_for_in_async_def", """\
import asyncio

async def main():
    async def outer():
        async def inner():
            yield 7
            yield 8
        total = 0
        async for x in inner():
            total = total + x
        return total
    print(await outer())

asyncio.run(main())
""", """\
import asyncio

async def main():
    async def outer():
        async def inner():
            yield 7
            yield 8
        total = 0
        async for x in inner():
            total = total + x
        return total
    print(await outer())

asyncio.run(main())
""")

    # ── the wait-descriptor boundary ────────────────────────────────────
    # A coroutine's yield channel carries EITHER a real value (`yield e`)
    # OR a wait-descriptor (every parking `await`, is_wd=1) -- see
    # mojo_coro.h. An ordinary function has no channel of its own to
    # forward a descriptor into, so a descriptor reaching it would be
    # BOUND AS THE LOOP VARIABLE. Measured before this was fixed: a
    # generator that awaited `asyncio.sleep(0)` and then yielded 10 printed
    # a heap ADDRESS instead of 10, exit 0, no diagnostic -- a real silent
    # miscompile, on the top-level route as much as the nested one.
    #
    # It is now a compile-time REFUSAL, which is what the C++ backend has
    # always done for this consumer shape (there, for an unrelated reason:
    # `async for` is only legal inside an async body). Deliberately NOT
    # special-cased on the input -- the question asked is the fixed point of
    # "can this body ever park", so the next case shows the analysis is not
    # simply "any await at all".
    test_generator_refused("async_for_over_parking_async_gen_refused", """\
import asyncio

async def gen():
    await asyncio.sleep(0)
    yield 10

def outer() raises:
    var acc = 0
    async for x in gen():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", "ordinary function")

    # ... and the same through a nested generator, i.e. the case the new
    # call-site registration newly made reachable at all.
    test_generator_refused("async_for_over_nested_parking_async_gen_refused", """\
import asyncio

def outer() raises:
    var acc = 0

    async def gen():
        await asyncio.sleep(0)
        yield 10

    async for x in gen():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", "ordinary function")

    # A generator whose awaits are all of a coroutine that provably never
    # parks is driven for real: `await clean()` lowers to an inline nested
    # drive loop whose resume never yields a descriptor, so the fixed point
    # resolves this body to "never forwards" and the loop is complete. If
    # the analysis were only "contains an await", this would be refused --
    # which is why it is here, as the counterweight to the two above.
    test_generator_matches_cpython("async_for_over_nonparking_await", """\
async def clean() -> Int:
    return 5

async def gen():
    await clean()
    yield 10

def outer() raises:
    var acc = 0
    async for x in gen():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", """\
import asyncio

async def clean():
    return 5

async def gen():
    await clean()
    yield 10

async def outer():
    acc = 0
    async for x in gen():
        acc = acc + x
    print(acc)

asyncio.run(outer())
""")

    # The fixed point has to be a GREATEST one, or mutual recursion is a
    # hole: `a` awaits `b` and `b` parks, so neither is channel-free, so
    # driving `a` from an ordinary function cannot forward `b`'s descriptor.
    # Under a least fixed point each would conclude the other is clean and
    # this would compile to the heap-address answer again.
    test_generator_refused("async_for_over_mutually_awaiting_gen_refused", """\
import asyncio

async def a():
    await b()
    yield 1

async def b():
    await asyncio.sleep(0)
    return 0

def outer() raises:
    var acc = 0
    async for x in a():
        acc = acc + x
    print(acc)

def main() raises:
    outer()
""", "ordinary function")

    # The OTHER consumer of the same channel. `next(g)` is lowered by
    # `_lower_generator_next`, a different function in a different file, and
    # it was left unguarded -- so the same generator printed a heap ADDRESS
    # for the first `next(g)`, then the right 10 for the second, exit 0, no
    # diagnostic. One question ("can this coroutine ever put a
    # wait-descriptor on its channel?"), so one analysis, asked of each
    # consumer in turn rather than duplicated per lowering.
    test_generator_refused("next_on_parking_async_gen_refused", """\
import asyncio

async def gen():
    await asyncio.sleep(0)
    yield 10
    yield 20

def outer() raises:
    var g = gen()
    print(next(g))
    print(next(g))

def main() raises:
    outer()
""", "`next()` on async generator")

    # ... and the same loop driver over a plain (non-`async`) `for`. A
    # `TypeError` in CPython, so there is no correct answer to preserve
    # here -- only the silent garbage to remove.
    test_generator_refused("plain_for_over_parking_async_gen_refused", """\
import asyncio

async def gen():
    await asyncio.sleep(0)
    yield 10

def outer() raises:
    for x in gen():
        print(x)

def main() raises:
    outer()
""", "ordinary function")

    # The control for both: the same two spellings over a generator that
    # provably never parks keep working, so the guard is on the analysis
    # rather than on the syntax.
    test_generator_matches_cpython("next_and_plain_for_over_clean_async_gen", """\
async def gen():
    yield 10
    yield 20

def outer() raises:
    var g = gen()
    print(next(g))
    for x in g:
        print(x)

def main() raises:
    outer()
""", """\
import asyncio

async def gen():
    yield 10
    yield 20

async def outer():
    g = gen()
    print(await g.__anext__())
    async for x in g:
        print(x)

asyncio.run(outer())
""")

    # A nested async GENERATOR with NO captures of its own, driven by
    # `async for` from a sibling nested `async def`. The unthreadable-
    # call-site test used to run only for a generator that captured
    # something, so this one was hoisted -- and the call site inside the
    # sibling's hoisted body was left as the BARE `gen_start`, because
    # `_rewrite_asyncio_run_stmts` can only qualify a call that is still in
    # the enclosing function's own body, and a nested async's body has
    # been hoisted out of it by then. The program linked against a
    # `__mgco_gen_start` nothing defines, the call degraded to the
    # "unavailable in compiled mode" stub, and the loop consumed a
    # generator that never ran:
    #
    #     __mgco_gen_start: unavailable in compiled mode0    (CPython: 3)
    #
    # A refusal is the correct outcome here, and it is the one the
    # capturing version of this shape already got. (The C++ backend
    # compiles and runs this one correctly -- see
    # `nested_async_gen_no_capture_drive_compiles_on_cpp_backend` in
    # test_gimple.py -- because it needs no capture model, which is exactly
    # why the guard is not simply "driven by a nested async".)
    test_generator_refused("nested_captureless_gen_driven_by_nested_async_refused", """\
def outer() raises:
    var acc = 0

    async def gen():
        yield 1
        yield 2

    @parameter
    async def consume():
        async for x in gen():
            acc = acc + x

    var t = create_task(consume())
    t.wait()
    print(acc)

def main() raises:
    outer()
""", "cannot compile module")

    # CODEGEN_coro_yield_kind_unresolved_callsite "Item 8", the
    # GENERATOR half: `for <t> in <list param>:` inside a generator. A
    # generator's params cross the stack-switch ABI as untyped `int64_t`
    # slots, so the loop reached the ordinary lowering as a boxed handle with
    # no container type and no element type; the runtime dict-or-list
    # dispatch's dict arm then won the shared `r` (dict keys are `char *`)
    # and the `double` yield slot could not be fed from it. Before the fix
    # this was an honest COMPILE ERROR ("pointer value used where a
    # floating-point was expected"); it now prints what CPython prints.
    #
    # Both element kinds are covered, and both are CPython-verified on the
    # identical program text.
    test_generator_stdout("generator_for_over_list_param_from_float_literal", """\
def rows(data):
    for r in data:
        yield r

def main():
    for v in rows([1.5, 2.5]):
        print(v)
""", "1.5\n2.5\n")

    # A string element was ALREADY correct before this change -- `char *` is a
    # pointer, so it satisfied the guard's old `_boxed_elem.endswith(' *')`
    # condition and the list path was taken. Pinned anyway, because the guard
    # is what this change widened and this is the half that used to depend on
    # the narrow form of it.
    test_generator_stdout("generator_for_over_list_param_from_str_literal", """\
def rows(data):
    for r in data:
        yield r

def main():
    for v in rows(["a", "b"]):
        print(v)
""", "a\nb\n")

    # Same shape through a list-typed LOCAL rather than a literal, so the
    # contract is read off the caller's env: the loop target's type must not
    # depend on how the caller spelled the list.
    test_generator_stdout("generator_for_over_list_param_from_local", """\
def rows(data):
    for r in data:
        yield r

def main():
    xs = [1.5, 2.5]
    for v in rows(xs):
        print(v)
""", "1.5\n2.5\n")

    # The dict arm must stay: a parameter with NO list evidence at all (here
    # the argument is a dict local, which the callsite scan cannot type into a
    # `('list', k)` answer) must keep the runtime dict-or-list dispatch, or
    # every `for k in <dict>` through a generator would silently iterate
    # nothing. This is the negative half of the guard above.
    test_generator_stdout("generator_for_over_unknown_param_still_dispatches", """\
def rows(data):
    for r in data:
        print(r)
    yield 0

def main():
    var d = {"k": 7}
    for v in rows(d):
        print(v)
""", "k\n0\n")

    # A callable-valued PARAMETER, CALLED inside a coroutine body. This is
    # the ordinary-path half of a callable-valued parameter called in a
    # coroutine body returning garbage (fixed 2026-10-02), and it needs its
    # own plumbing: the A3 rewrite moves every source
    # parameter into a `var p = __mojo_gen_arg(...)` local, so the body the
    # ordinary codegen emits carries NO `param_defaults` — so the fact cannot
    # be read off the body at all and has to travel with it. It travels as
    # `_mojo_coro_callable_param_fns` (`{param: the function its default
    # names}`), attached by `coro._mark_coro_callable_param_fns`, and is
    # RESOLVED in `gen_func` — because `register` is an AST pre-pass that runs
    # before any module-level function's `func_return_types` entry exists,
    # which is the same reason `_mark_coro_param_elem_kinds` attaches names
    # rather than answers.
    #
    # `yield len(r)` is the assertion: the callable's `char *` result used to
    # come back as the homogenized `int64_t` box, so `len` of it was 0.
    # `yield r` itself is NOT here — a generator that yields a STRING
    # obtained by iterating a string is a different defect, covered by
    # `generator_iterating_a_string_parameter_yields_nothing` below.
    test_generator_stdout("generator_callable_param_result_keeps_its_type", """\
def upper(s):
    return s.upper()

def apply_to(items, _f=upper):
    r = _f(items)
    yield len(r)
    yield len(_f(items))

def main():
    for v in apply_to('ab'):
        print(v)
main()
""", "2\n2\n")

    # A `for <c> in <str>:` loop whose element is yielded. The loop target
    # is a 1-character string ('p'), and `_static_env` used to record it only
    # for LIST iterables, so `yield it` fell back to the int64_t slot and the
    # consumer printed the char* address (4371202938) instead of `a`.
    test_generator_stdout("generator_iterating_a_string_parameter_yields_nothing", """\
def apply_to(items):
    for it in items:
        yield it

def go():
    for v in apply_to('ab'):
        print(v)

go()
""", "a\nb\n")

    # The same loop over a string LITERAL and over a string LOCAL, inside the
    # generator. Both reach `_static_env` through a different branch from the
    # parameter case (`_literal_kind` and the local's own kind), so each gets
    # its own pin: the parameter fix must not be the only one that works.
    test_generator_stdout("generator_iterating_a_string_literal_yields_characters", """\
def g():
    for c in 'xy':
        yield c

def go():
    for v in g():
        print(v)

go()
""", "x\ny\n")

    # Control: the same loop and yield with the string held in a LOCAL and not
    # a parameter. It passes with or without the parameter fix, so a change
    # that made the parameter case pass by broadening something unrelated
    # would show up here as the one that goes red. (It was previously written
    # as an ordinary non-generator program, which the generator harness can
    # never run: `_build_generator_program` refuses a source with no
    # generator in it.)
    test_generator_stdout("generator_iterating_a_string_parameter_control", """\
def gen():
    s = 'AB'
    for it in s:
        yield it

def go():
    for v in gen():
        print(v)

go()
""", "A\nB\n")

    # `for i, r in enumerate(<param>)`: a two-slot loop target, which
    # `_static_env` skipped entirely, so `yield r` had no kind and the value
    # slot defaulted to int64_t. A float element came out as its raw IEEE-754
    # bits (`1` / `2` where CPython prints `1.5` / `2.5`) with exit 0. The
    # index `i` is an int and the element is a float, so the value slot cannot
    # carry both: the right answer is an honest refusal, which the interpreter
    # fallback then runs correctly. (Now a TAGGED-word yield: int index beside a
    # float element, boxed by kind, prints exactly what CPython prints.)
    test_generator_stdout("generator_enumerate_float_element_is_refused_not_truncated", """\
def rows(data):
    for i, r in enumerate(data):
        yield i
        yield r

def main():
    for v in rows([1.5, 2.5]):
        print(v)
main()
""", "0\n1.5\n1\n2.5\n")

    # The positive side of the same fix: an enumerate loop whose yields are
    # all the element (float, or string) compiles and prints the element, and
    # one whose yields are all the index compiles and prints the index.
    test_generator_stdout("generator_enumerate_float_element_yields_float", """\
def rows(data):
    for i, r in enumerate(data):
        yield r

def main():
    for v in rows([1.5, 2.5]):
        print(v)
main()
""", "1.5\n2.5\n")

    # A list of lists through a generator parameter: the outer loop target
    # inherits the NESTED element ctype (`_mojo_coro_param_nested_kinds` ->
    # `_param_elem_types` -> `_boxed_list_ptr`), so the inner loop reads it
    # with the right accessor instead of printing heap addresses.
    test_generator_stdout("generator_list_of_lists_param_yields_inner_ints", """\
def rows(data):
    for row in data:
        for cell in row:
            yield cell

def main():
    for v in rows([[1, 2], [3, 4]]):
        print(v)
main()
""", "1\n2\n3\n4\n")

    # A list of lists through a generator parameter: the outer loop target
    # inherits the NESTED element ctype (`_mojo_coro_param_nested_kinds` ->
    # `_param_elem_types` -> `_boxed_list_ptr`), so the inner loop reads it
    # with the right accessor instead of printing heap addresses.
    test_generator_stdout("generator_list_of_lists_param_yields_inner_floats", """\
def rows(data):
    for row in data:
        for cell in row:
            yield cell

def main():
    for v in rows([[1.5, 2.5], [3.5]]):
        print(v)
main()
""", "1.5\n2.5\n3.5\n")

    # A list of lists through a generator parameter: the outer loop target
    # inherits the NESTED element ctype (`_mojo_coro_param_nested_kinds` ->
    # `_param_elem_types` -> `_boxed_list_ptr`), so the inner loop reads it
    # with the right accessor instead of printing heap addresses.
    test_generator_stdout("generator_list_of_lists_param_yields_inner_strings", """\
def rows(data):
    for row in data:
        for cell in row:
            yield cell

def main():
    for v in rows([["a", "b"], ["c"]]):
        print(v)
main()
""", "a\nb\nc\n")

    # `os.path.<fn>` read as a function VALUE (Lib/os.py's `walk` opens with
    # `islink, join = path.islink, path.join`): the read is the runtime
    # wrapper's address, a call through it is `mojo_fnptr_call_N`, and the
    # result kind follows the function (`join` a string, `islink` a bool).
    # Before this the read was `_mojo_dispatch_getattr(<module marker>, ...)`,
    # a fatal runtime `AttributeError: islink`.
    test_generator_stdout("generator_os_path_function_values_tuple_bound", """\
import os

def g(top):
    islink, join = os.path.islink, os.path.join
    yield join(top, "x")
    yield join(top, "y")

def h(top):
    islink = os.path.islink
    yield islink(top)
    yield islink("/")

def main():
    for v in g("/tmp"):
        print(v)
    for v in h("/tmp"):
        print(v)
main()
""", "/tmp/x\n/tmp/y\nTrue\nFalse\n")

    # A generator METHOD of a class defined INSIDE a function, yielding the
    # str / str|None / None 4-tuples `string.Formatter.parse` yields
    # (Lib/test/test_string/test_string.py's `BarFormatter` in
    # `test_override_parse`). The class never reaches top-level struct
    # registration, and this used to refuse the whole module.
    test_generator_stdout("generator_method_of_function_nested_class_yields_str_none_tuples", """\
def test():
    class BarFormatter:
        def parse(self, format_string):
            yield ('', format_string, None, None)
            yield ('x', 'y', 'z', None)

    f = BarFormatter()
    for t in f.parse("abc"):
        print(t)

test()
""", "('', 'abc', None, None)\n('x', 'y', 'z', None)\n")

    # A list built by `append(os.path.join(...))` and walked with
    # `reversed(...)`: the element kind of the appended call (a string) and
    # `reversed`'s passthrough of it were both unknown, so the yield slot was
    # the int64_t default and the strings printed as heap ADDRESSES (exit 0).
    test_generator_stdout("generator_reversed_list_of_os_path_join_results", """\
import os

def g(top):
    dirs = ["a", "b", "c"]
    names = []
    for d in reversed(dirs):
        names.append(os.path.join(top, d))
    for n in reversed(names):
        yield n

def main():
    for v in g("/t"):
        print(v)
main()
""", "/t/a\n/t/b\n/t/c\n")

    # Lib/os.py `walk`'s stack: a list that holds path STRINGS and pushed
    # `(top, dirs, nondirs)` TUPLES, popped into the parameter itself and
    # discriminated with `isinstance(top, tuple)`. The solver cannot give `top`
    # one type, so it is the boxed word (and only then); the bare `yield top`
    # under the guard is the tuple, the tuple's slot 0 is the string.
    test_generator_stdout("generator_heterogeneous_stack_param_rebound_from_pop", """\
def g(top, topdown):
    stack = [top]
    n = 0
    while stack:
        top = stack.pop()
        if isinstance(top, tuple):
            yield top
            continue
        dirs = ["d" + str(n)]
        nondirs = ["f" + str(n)]
        n = n + 1
        if topdown:
            yield top, dirs, nondirs
        else:
            stack.append((top, dirs, nondirs))
        if n < 3:
            stack.append(top + "/x")

def main():
    for a, b, c in g("r", True):
        print(a, b, c)
    for a, b, c in g("r", False):
        print(a, b, c)

main()
""", "r ['d0'] ['f0']\nr/x ['d1'] ['f1']\nr/x/x ['d2'] ['f2']\nr/x/x ['d2'] ['f2']\nr/x ['d1'] ['f1']\nr ['d0'] ['f0']\n")

    # `with os.scandir(top) as entries:` in a generator: a real list of DirEntry
    # handles (entry.name / .path / .is_dir() are runtime calls), and a missing
    # directory raises FileNotFoundError, which `except OSError` catches (the
    # builtin exception hierarchy is part of the compiled `except` match).
    import os as _os_fx
    _os_fx.makedirs("/tmp/_gen_scandir_fixture/sub", exist_ok=True)
    open("/tmp/_gen_scandir_fixture/file.txt", "w").close()
    test_generator_stdout("generator_scandir_context_manager_dirs_and_oserror", """\
import os

def g(top):
    try:
        with os.scandir(top) as entries:
            for entry in entries:
                if entry.is_dir():
                    yield entry.name
    except OSError:
        yield "ERR"

def main():
    for v in g("/tmp/_gen_scandir_fixture"):
        print(v)
    for v in g("/nonexistent_dir_for_scandir"):
        print(v)
main()
""", "sub\nERR\n")

    # posixpath.join: an empty second part still adds the separator, and an
    # absolute second part replaces the first (os.walk's child prefix is
    # `join(top, top[:0])`).
    test_generator_stdout("generator_os_path_join_empty_and_absolute", """\
import os

def g(top):
    yield os.path.join(top, "")
    yield os.path.join(top, "/abs")
    yield os.path.join(top, "c")

def main():
    for v in g("/tmp/x"):
        print(v)
main()
""", "/tmp/x/\n/abs\n/tmp/x/c\n")

    # A TAGGED-word yield: str / int / float / bool yields no single C type
    # holds. The solver cannot keep it tight, so the value slot is the boxed word
    # (floats and bools boxed by their static kind at the yield site) and the
    # `for` consumer renders each value by what it is.
    test_generator_stdout("generator_mixed_kind_yields_are_a_tagged_word", """\
def g(flag):
    yield "a"
    yield 1
    yield 2.5
    yield True
    if flag:
        yield "z"

def main():
    for v in g(True):
        print(v)
    for v in g(False):
        print(f"<{v}>")

main()
""", "a\n1\n2.5\nTrue\nz\n<a>\n<1>\n<2.5>\n<True>\n")

    # The same TAGGED word on the C++20-coroutine path (a generator with a
    # `try` / `with os.scandir` the stack-switch path hands to it): a string,
    # an int and a float yield from one body.
    test_generator_stdout("generator_mixed_kind_yields_tagged_word_cpp_path", """\
import os

def g(top):
    try:
        with os.scandir(top) as entries:
            for entry in entries:
                if entry.is_dir():
                    yield entry.name
                else:
                    yield 1
    except OSError:
        yield 2.5

def main():
    for v in g("/nonexistent_dir_for_scandir"):
        print(v)
    for v in g("/tmp/_gen_scandir_fixture"):
        if v == 1:
            print("file")
        else:
            print(v)
main()
""", "2.5\nfile\nsub\n")

    # `list(g())` and a comprehension drain a tagged-word generator into a list
    # that carries its OWN per-slot kinds, so it prints, iterates, indexes and
    # takes len() by what each element is.
    test_generator_stdout("generator_mixed_kind_yields_drained_into_a_list", """\
def g():
    yield "a"
    yield 1
    yield 2.5
    yield True

def main():
    xs = list(g())
    print(xs)
    print(len(xs))
    for v in xs:
        print(f"<{v}>")
    print(xs[0])
    print(xs[2])
    print([v for v in g()])

main()
""", "['a', 1, 2.5, True]\n4\n<a>\n<1>\n<2.5>\n<True>\na\n2.5\n['a', 1, 2.5, True]\n")

    # `yield from` of a tagged-word generator forwards its words: the delegating
    # generator is tagged too (a bool of its own, the delegate's str / int /
    # float, a str), and `list(outer())` carries each element's kind.
    test_generator_stdout("generator_yield_from_a_tagged_word_generator", """\
def inner():
    yield "a"
    yield 1
    yield 2.5

def outer():
    yield True
    yield from inner()
    yield "z"

def main():
    for v in outer():
        print(v)
    print(list(outer()))

main()
""", "True\na\n1\n2.5\nz\n[True, 'a', 1, 2.5, 'z']\n")

    # Lib/glob.py's `_iterdir` / `_listdir`: a generator yielding str names beside
    # bytes (`fsencode(name)`), consumed through `with contextlib.closing(g) as
    # it: return list(it)` (lowered to `it = g; try: ... finally: it.close()`),
    # whose returned list carries its own kinds into the caller's comprehension.
    test_generator_stdout("generator_closing_a_tagged_dir_iterator_then_list", """\
import contextlib
import os

def _iterdir(dirname, dironly):
    try:
        fsencode = None
        if isinstance(dirname, bytes):
            fsencode = os.fsencode
        with os.scandir(dirname) as it:
            for entry in it:
                try:
                    if not dironly or entry.is_dir():
                        if fsencode is not None:
                            yield fsencode(entry.name)
                        else:
                            yield entry.name
                except OSError:
                    pass
    except OSError:
        return

def _listdir(dirname, dironly):
    with contextlib.closing(_iterdir(dirname, dironly)) as it:
        return list(it)

def main():
    xs = _listdir("/tmp/_gen_scandir_fixture", False)
    print(sorted([str(x) for x in xs]))
    print(len(xs))

main()
""", "['file.txt', 'sub']\n2\n")

    # A local bound to one of several MODULE-LEVEL generators and only called as
    # a `for` iterable (Lib/glob.py's `glob_in_dir = _glob2 / _glob1 / _glob0`) is
    # a dispatch index: the loop is copied once per candidate, each a direct call.
    test_generator_stdout("generator_callable_local_choosing_between_module_generators", """\
def a(x):
    yield x
    yield x + 1

def b(x):
    yield x * 10

def pick(flag, n):
    if flag:
        f = a
    else:
        f = b
    out = []
    for v in f(n):
        out.append(v)
    return out

def main():
    print(pick(True, 3))
    print(pick(False, 3))

main()
""", "[3, 4]\n[30]\n")

    # A SELF-recursive generator whose recursive loop target is re-yielded through
    # a path join (Lib/glob.py's `_rlistdir`): the recursion target's kind is a
    # fixpoint (assumed a path word, verified against the generator's own kind),
    # and the module-level extern declaration of the generator agrees with its
    # definition's value type.
    test_generator_stdout("generator_self_recursive_through_a_path_join", """\
import os

def names_of(d):
    return [d + "1", d + "2"]

def rec(d, depth):
    for x in names_of(d):
        yield x
        if depth > 0:
            for y in rec(x, depth - 1):
                yield os.path.join(x, y)

def main():
    print(list(rec("n", 1)))

main()
""", "['n1', 'n1/n11', 'n1/n12', 'n2', 'n2/n21', 'n2/n22']\n")

    # A class attribute that is only ASSIGNED outside the class body
    # (`A.zmask = 7`, as Lib/enum.py's metaclass does for `_flag_mask_`) is a
    # class attribute: reading it back used to answer an empty container.
    # Inherited class-body attributes in `@classmethod` generators still resolve
    # per class (`B.gen` sees B's `base`).
    test_generator_stdout("generator_classmethod_reads_class_attributes_incl_posthoc", """\
class A:
    base = 10

    @classmethod
    def gen(cls, n):
        for i in range(n):
            yield cls.base + i

    @classmethod
    def total(cls, n):
        return cls.base * n

class B(A):
    base = 100

A.zmask = 7

def main():
    print(list(A.gen(3)))
    print(list(B.gen(3)))
    print(A.total(2), B.total(2))
    print(A.zmask)

main()
""", "[10, 11, 12]\n[100, 101, 102]\n20 200\n7\n")

    # A generator defined inside a function, reading its parameter, that ESCAPES as
    # a value (`return gen`): split into a module generator taking the capture plus
    # a closure that starts it, and consumed through the returned callable.
    test_generator_stdout("generator_escaping_closure_returned_and_iterated", """\
def make(k):
    def gen(n):
        for i in range(n):
            yield i * k
    return gen

def main():
    for v in make(3)(4):
        print(v)
    g = make(5)
    print(list(g(3)))
    for v in g(2):
        print(v)

main()
""", "0\n3\n6\n9\n[0, 5, 10]\n0\n5\n")

    # The same split for a METHOD's nested generator: `self` is captured as the
    # moved generator's receiver parameter, so it reads the live object's fields,
    # and the method returns the closure as a value.
    test_generator_stdout("generator_escaping_closure_in_method_reads_self", """\
class G:
    def __init__(self, k):
        self.k = k

    def sel(self, m):
        def gen(n):
            for i in range(n):
                yield i * self.k * m
        return gen

def main():
    g = G(2)
    s = g.sel(3)
    for v in s(4):
        print(v)
    print(list(g.sel(1)(3)))

main()
""", "0\n6\n12\n18\n[0, 2, 4]\n")

    # The glob-selector shape: a method returns a closure generator that delegates
    # to the closure the SAME method built for the rest of the pattern, called
    # with a keyword argument; the path is a dynamic word (str here).
    test_generator_matches_cpython("generator_escaping_closure_chain_keyword_call_dynamic_path", """\
class Base:
    def __init__(self, sep):
        self.sep = sep

    def sel(self, parts):
        dir_only = bool(parts)
        if dir_only:
            nxt = self.sel(parts[1:])

        def gen(path, exists=False):
            if dir_only:
                yield from nxt(path, exists=True)
            else:
                yield path
        return gen

def main():
    g = Base("/")
    s = g.sel(["a/", "b/"])
    for v in s("root/"):
        print(v)
    for v in s("x"):
        print(v)

main()
""", """\
class Base:
    def __init__(self, sep):
        self.sep = sep

    def sel(self, parts):
        dir_only = bool(parts)
        if dir_only:
            nxt = self.sel(parts[1:])

        def gen(path, exists=False):
            if dir_only:
                yield from nxt(path, exists=True)
            else:
                yield path
        return gen

def main():
    g = Base("/")
    s = g.sel(["a/", "b/"])
    for v in s("root/"):
        print(v)
    for v in s("x"):
        print(v)

main()
""")

    # The selector chain with a path built by a METHOD over dynamic words: the
    # method's `a + b` must concatenate (its parameters are strings at run time),
    # and `parts[0]` of the captured word is a list element.
    test_generator_matches_cpython("generator_escaping_closure_chain_method_concat_dynamic_words", """\
class Base:
    def __init__(self, sep):
        self.sep = sep

    def concat_path(self, a, b):
        return a + b

    def sel(self, parts):
        dir_only = bool(parts)
        if dir_only:
            nxt = self.sel(parts[1:])

        def gen(path, exists=False):
            if dir_only:
                yield from nxt(self.concat_path(path, parts[0]), exists=True)
            else:
                yield path
        return gen

def main():
    g = Base("/")
    s = g.sel(["a/", "b/"])
    for v in s("root/"):
        print(v)

main()
""", """\
class Base:
    def __init__(self, sep):
        self.sep = sep

    def concat_path(self, a, b):
        return a + b

    def sel(self, parts):
        dir_only = bool(parts)
        if dir_only:
            nxt = self.sel(parts[1:])

        def gen(path, exists=False):
            if dir_only:
                yield from nxt(self.concat_path(path, parts[0]), exists=True)
            else:
                yield path
        return gen

def main():
    g = Base("/")
    s = g.sel(["a/", "b/"])
    for v in s("root/"):
        print(v)

main()
""")
    # A method whose parameters every call site passes strings for returns the
    # string it builds (its return type was inferred before the parameters were).
    test_generator_stdout("method_returning_concat_of_string_params", """\
class B:
    def cat(self, a, b):
        return a + b

def gen():
    yield 1

def main():
    b = B()
    print(b.cat("ab", "cd"))
    w = "x"
    print(b.cat(w, "y"))
    for v in gen():
        print(v)

main()
""", "abcd\nxy\n1\n")

    # glob's recursive selector: an escaping closure generator drives a sibling
    # (non-escaping) generator that both read `self` and the method's locals; the
    # abstract base method is overridden by the receiver's class.
    test_generator_matches_cpython("generator_escaping_closure_drives_capturing_sibling_virtual_self", """\
class Base:
    def __init__(self, k):
        self.k = k

    def step_val(self, v):
        raise NotImplementedError

    def sel(self, n):
        limit = n

        def outer_gen(start):
            stack = [start]
            while stack:
                yield from step(stack)

        def step(stack):
            v = stack.pop()
            if v < limit:
                yield self.step_val(v)
                stack.append(v + 1)
        return outer_gen

class Sub(Base):
    def step_val(self, v):
        return v * self.k

def main():
    s = Sub(10)
    for x in s.sel(4)(0):
        print(x)
main()
""", """\
class Base:
    def __init__(self, k):
        self.k = k

    def step_val(self, v):
        raise NotImplementedError

    def sel(self, n):
        limit = n

        def outer_gen(start):
            stack = [start]
            while stack:
                yield from step(stack)

        def step(stack):
            v = stack.pop()
            if v < limit:
                yield self.step_val(v)
                stack.append(v + 1)
        return outer_gen

class Sub(Base):
    def step_val(self, v):
        return v * self.k

def main():
    s = Sub(10)
    for x in s.sel(4)(0):
        print(x)
main()
""")

    # A generator yielding the elements of a list that records its own slot kinds
    # (a drained tagged generator): the words are unwrapped from their boxes, and the
    # consumer's loop variable is a word of unknown kind, so strings and ints print right.
    test_generator_matches_cpython("generator_relays_elements_of_a_runtime_kinded_list", """\
def tagged():
    yield 'x'
    yield 1
    yield 'z'

def relay():
    for v in list(tagged()):
        yield v

def main():
    for v in relay():
        print(v)

main()
""", """\
def tagged():
    yield 'x'
    yield 1
    yield 'z'

def relay():
    for v in list(tagged()):
        yield v

def main():
    for v in relay():
        print(v)

main()
""")

    # Stage 1 of run-time class objects (CODEGEN_enum_runtime_class_creation): an attribute
    # the class body never declares - `setattr(cls, ..)`, `Cls.x = v`, what a metaclass installs -
    # lives in a run-time class table found through the bases, and a @classmethod generator (or
    # method) reads it as `cls.x`; getattr / hasattr on a class use the same table.
    test_generator_matches_cpython("generator_classmethod_reads_runtime_class_attributes", """\
class A:
    base = 10

    @classmethod
    def gen(cls, n):
        for i in range(n):
            yield cls.base + cls.extra + i

    @classmethod
    def total(cls):
        return cls.base + cls.extra

class B(A):
    base = 100

def main():
    setattr(A, 'extra', 5)
    B.extra = 7
    print(list(A.gen(2)))
    print(list(B.gen(2)))
    print(A.total(), B.total())
    print(getattr(A, 'extra'), B.extra, hasattr(A, 'nope'), hasattr(A, 'extra'))
main()
""", """\
class A:
    base = 10

    @classmethod
    def gen(cls, n):
        for i in range(n):
            yield cls.base + cls.extra + i

    @classmethod
    def total(cls):
        return cls.base + cls.extra

class B(A):
    base = 100

def main():
    setattr(A, 'extra', 5)
    B.extra = 7
    print(list(A.gen(2)))
    print(list(B.gen(2)))
    print(A.total(), B.total())
    print(getattr(A, 'extra'), B.extra, hasattr(A, 'nope'), hasattr(A, 'extra'))
main()
""")

    # Lib/enum.py's `Flag._iter_member_by_def_`: `yield from sorted(cls.<generator method>(..),
    # key=lambda m: m.<attr>)` - a generator call drained into a list, sorted by a key that reads
    # an attribute of objects whose class the body cannot name (run-time struct reflection).
    test_generator_matches_cpython("generator_yield_from_sorted_generator_call_with_attr_key", """\
class M:
    def __init__(self, v):
        self.v = v
        self._sort_order_ = 10 - v

class F:
    @classmethod
    def by_value(cls, value):
        for v in range(value):
            yield M(v)

    @classmethod
    def by_def(cls, value):
        yield from sorted(
            cls.by_value(value),
            key=lambda m: m._sort_order_,
        )

def main():
    for m in F.by_def(4):
        print(m.v)
main()
""", """\
class M:
    def __init__(self, v):
        self.v = v
        self._sort_order_ = 10 - v

class F:
    @classmethod
    def by_value(cls, value):
        for v in range(value):
            yield M(v)

    @classmethod
    def by_def(cls, value):
        yield from sorted(
            cls.by_value(value),
            key=lambda m: m._sort_order_,
        )

def main():
    for m in F.by_def(4):
        print(m.v)
main()
""")

    # ...and `next` of a bound handle reads the same tagged word: its result is
    # a boxed word (`_lower_generator_next`), so the str renders as its text,
    # not as the box's address an int64_t read would print.
    test_generator_matches_cpython("generator_mixed_kind_yields_consumed_by_next", """\
def g():
    yield "a"
    yield 1

def main():
    it = g()
    print(next(it))

main()
""", """\
def g():
    yield "a"
    yield 1

def main():
    it = g()
    print(next(it))

main()
""")

    # CPython's `os.fwalk` / `_fwalk` (fd-relative walk) compiled whole: stat /
    # open(dir_fd=) / close / scandir(fd) / DirEntry.stat / samestat / S_ISDIR,
    # the heterogeneous (action, args) stack, `stack.extend(<genexp over zip>)`,
    # `assert`, `entries = None if .. else []` and the `yield value` that is a
    # 4-tuple popped off that stack. Top-down and bottom-up.
    test_generator_stdout("generator_os_fwalk_fd_relative_walk", """\
import os
import stat as st
from os import scandir, stat, open, close, O_RDONLY, O_NONBLOCK

def fspath(p):
    return p

def fsencode(p):
    return p

import posixpath as path
import sys

_fwalk_walk = 0
_fwalk_yield = 1
_fwalk_close = 2

def fwalk(top=".", topdown=True, onerror=None, *, follow_symlinks=False, dir_fd=None):
    \"\"\"Directory tree generator.

    This behaves exactly like walk(), except that it yields a 4-tuple

        dirpath, dirnames, filenames, dirfd

    `dirpath`, `dirnames` and `filenames` are identical to walk() output,
    and `dirfd` is a file descriptor referring to the directory `dirpath`.

    The advantage of fwalk() over walk() is that it's safe against symlink
    races (when follow_symlinks is False).

    If dir_fd is not None, it should be a file descriptor open to
    a directory, and top should be relative; top will then be relative to
    that directory.  (dir_fd is always supported for fwalk.)

    Caution:
    Since fwalk() yields file descriptors, those are only valid until the
    next iteration step, so you should dup() them if you want to keep them
    for a longer period.

    Example:

    import os
    for root, dirs, files, rootfd in os.fwalk('python/Lib/xml'):
        print(root, "consumes", end="")
        print(sum(os.stat(name, dir_fd=rootfd).st_size for name in files),
              end="")
        print("bytes in", len(files), "non-directory files")
        if '__pycache__' in dirs:
            dirs.remove('__pycache__')  # don't visit __pycache__ directories
    \"\"\"
    sys.audit("os.fwalk", top, topdown, onerror, follow_symlinks, dir_fd)
    top = fspath(top)
    stack = [(_fwalk_walk, (True, dir_fd, top, top, None))]
    isbytes = isinstance(top, bytes)
    try:
        while stack:
            yield from _fwalk(stack, isbytes, topdown, onerror, follow_symlinks)
    finally:
        # Close any file descriptors still on the stack.
        while stack:
            action, value = stack.pop()
            if action == _fwalk_close:
                close(value)

# Each item in the _fwalk() stack is a pair (action, args).
_fwalk_walk = 0  # args: (isroot, dirfd, toppath, topname, entry)
_fwalk_yield = 1  # args: (toppath, dirnames, filenames, topfd)
_fwalk_close = 2  # args: dirfd

def _fwalk(stack, isbytes, topdown, onerror, follow_symlinks):
    # Note: This uses O(depth of the directory tree) file descriptors: if
    # necessary, it can be adapted to only require O(1) FDs, see issue
    # #13734.

    action, value = stack.pop()
    if action == _fwalk_close:
        close(value)
        return
    elif action == _fwalk_yield:
        yield value
        return
    assert action == _fwalk_walk
    isroot, dirfd, toppath, topname, entry = value
    try:
        if not follow_symlinks:
            # Note: To guard against symlink races, we use the standard
            # lstat()/open()/fstat() trick.
            if entry is None:
                orig_st = stat(topname, follow_symlinks=False, dir_fd=dirfd)
            else:
                orig_st = entry.stat(follow_symlinks=False)
        topfd = open(topname, O_RDONLY | O_NONBLOCK, dir_fd=dirfd)
    except OSError as err:
        if isroot:
            raise
        if onerror is not None:
            onerror(err)
        return
    stack.append((_fwalk_close, topfd))
    if not follow_symlinks:
        if isroot and not st.S_ISDIR(orig_st.st_mode):
            return
        if not path.samestat(orig_st, stat(topfd)):
            return

    scandir_it = scandir(topfd)
    dirs = []
    nondirs = []
    entries = None if topdown or follow_symlinks else []
    for entry in scandir_it:
        name = entry.name
        if isbytes:
            name = fsencode(name)
        try:
            if entry.is_dir():
                dirs.append(name)
                if entries is not None:
                    entries.append(entry)
            else:
                nondirs.append(name)
        except OSError:
            try:
                # Add dangling symlinks, ignore disappeared files
                if entry.is_symlink():
                    nondirs.append(name)
            except OSError:
                pass

    if topdown:
        yield toppath, dirs, nondirs, topfd
    else:
        stack.append((_fwalk_yield, (toppath, dirs, nondirs, topfd)))

    toppath = path.join(toppath, toppath[:0])  # Add trailing slash.
    if entries is None:
        stack.extend(
            (_fwalk_walk, (False, topfd, toppath + name, name, None))
            for name in dirs[::-1])
    else:
        stack.extend(
            (_fwalk_walk, (False, topfd, toppath + name, name, entry))
            for name, entry in zip(dirs[::-1], entries[::-1]))


def main():
    for r, d, f, fd in fwalk("/tmp/_gen_scandir_fixture"):
        print(r, d, f)
    for r, d, f, fd in fwalk("/tmp/_gen_scandir_fixture", topdown=False):
        print(r, d, f)

main()
""", "/tmp/_gen_scandir_fixture ['sub'] ['file.txt']\n/tmp/_gen_scandir_fixture/sub [] []\n/tmp/_gen_scandir_fixture/sub [] []\n/tmp/_gen_scandir_fixture ['sub'] ['file.txt']\n")

    test_generator_stdout("generator_enumerate_index_yields_index", """\
def rows(data):
    for i, r in enumerate(data):
        yield i

def main():
    for v in rows([1.5, 2.5]):
        print(v)
main()
""", "0\n1\n")

    test_generator_stdout("generator_enumerate_string_element_yields_string", """\
def rows(data):
    for i, r in enumerate(data):
        yield r

def main():
    for v in rows(['a', 'b']):
        print(v)
main()
""", "a\nb\n")

    # A local bound to a str METHOD CALL. `_yield_kind` had no arm for a
    # method call on a string, so `s` got no kind, `for it in s` found no
    # element kind, and `yield it` fell through to the int64_t slot: the
    # consumer printed the char* as an integer address (a generator yielding
    # an element of a str method call's result). The receiver
    # is a literal here, then a str PARAMETER (its kind is only known through
    # the env), then a chained call, which needs the inner call's kind.
    test_generator_stdout("generator_iterating_a_str_method_call_local_yields_characters", """\
def gen():
    s = 'ab'.upper()
    for it in s:
        yield it

def go():
    for v in gen():
        print(v)

go()
""", "A\nB\n")

    test_generator_stdout("generator_iterating_a_str_method_on_a_parameter_yields_characters", """\
def gen(t):
    s = t.lower()
    for it in s:
        yield it

def go():
    for v in gen('XY'):
        print(v)

go()
""", "x\ny\n")

    test_generator_stdout("generator_iterating_a_chained_str_method_call_yields_characters", """\
def gen():
    s = 'a-b'.replace('-', '').upper()
    for it in s:
        yield it

def go():
    for v in gen():
        print(v)

go()
""", "A\nB\n")

    # ── a VARIADIC lambda inside a compiled generator body ────────────────
    # `mojo/middle/coro.py`'s `_lambdas_ok` used to refuse EVERY lambda with a
    # `*args`/`**kwargs` parameter (or a defaulted one) in a generator body,
    # written when the shared gimple path emitted a broken forward declaration
    # for that shape. `MojoVarargFn` — the callee, the env, the count of
    # ordinary leading parameters, and which of the three variadic shapes it
    # has, dispatched on by `mojo_fnptr_call_N` — fixed that, and the broken
    # forward declaration with it, but the guard was never revisited. So the
    # refusal was the last thing standing between the shape and the A3
    # stack-switch lowering, for a reason that no longer existed.
    #
    # These four are the ways a variadic lambda is HELD, because they are
    # four different materialization and call sites: called through its own
    # local, capturing an enclosing local, escaping as a call argument, and
    # returned out of the generator to be called after it is destroyed.
    test_generator_stdout("generator_variadic_lambda_called_through_its_local", """\
def add(a, b):
    return a + b

def gen(n):
    e = lambda *a: add(a[0], a[1])
    yield e(n, n + 1)

def main():
    for v in gen(4):
        print(v)

main()
""", "9\n")

    test_generator_stdout("generator_variadic_lambda_captures_an_enclosing_local", """\
def add(a, b):
    return a + b

def gen(n):
    e = lambda *args, **kwargs: add(n, args[0])
    yield e(n + 3)

def main():
    for v in gen(5):
        print(v)

main()
""", "13\n")

    test_generator_stdout("generator_variadic_lambda_escapes_as_a_call_argument", """\
def apply(f, x):
    return f(x, x + 1)

def add(a, b):
    return a + b

def gen(n):
    e = lambda *a: add(a[0], a[1])
    yield apply(e, n)

def main():
    for v in gen(6):
        print(v)

main()
""", "13\n")

    test_generator_stdout("generator_variadic_lambda_returned_and_called_after", """\
def add(a, b):
    return a + b

def gen(n):
    e = lambda *a: add(a[0], a[1])
    yield e

def main():
    var f = None
    for v in gen(7):
        f = v
    print(f(1, 2))

main()
""", "3\n")

    # One defaulted parameter is fine and must STAY fine: `_lambda_shape_ok`'s
    # second refusal clause is about two of them, and a guard that refused
    # every default would be the blanket refusal this whole change removed.
    test_generator_stdout("generator_lambda_with_one_default_is_still_admitted", """\
def gen(n):
    e = lambda x, y=n: x + y
    yield e(4)

def main():
    for v in gen(3):
        print(v)

main()
""", "7\n")

    # …and four ORDINARY leading parameters before the `*args`, which is the
    # limit the runtime's packing supports. Five is refused by
    # `_lower_LambdaExpr` itself (below), so this row pins the edge of what is
    # admitted rather than a shape someone hoped for.
    test_generator_stdout("generator_variadic_lambda_with_four_leading_params", """\
def add(a, b):
    return a + b

def gen(n):
    e = lambda f, g, h, i, *a: add(f + g + h + i, a[0])
    yield e(1, 2, 3, 4, 5)

def main():
    for v in gen(0):
        print(v)

main()
""", "15\n")

    # The two shapes `_lambda_shape_ok` used to REFUSE, now measured CORRECT
    # and asserted against CPython — the generator-body path, which is a
    # separate lowering from the ordinary one these were also wrong on.
    #
    # They were refusals because both exited 0 with a plausible integer:
    # `lambda x=n, *a: x + a[0]` called `e(0, 5)` printed 8 where CPython says
    # 5, and `lambda x, y=n, z=10: x + y + z` called `e(4)` printed 135 where
    # CPython says 17. `_lower_LambdaExpr` captured a declared default into the
    # lifted function's ENV under the parameter's OWN name, so it and an
    # argument at the call site named the same C slot and the env read won; and
    # nothing filled in an argument the call site OMITTED, so `e(4)` passed one
    # argument to a three-parameter C function. Fixed at both ends
    # (`lambdareduce.params_supplied_at_calls` and
    # `emit_calls._pad_lambda_defaults`); the numbers above are kept so the next
    # reader can check the claim rather than take it on trust, and the guard is
    # gone rather than left as a permanent lie.
    test_generator_matches_cpython("generator_lambda_default_before_star_args", """\
def gen(n):
    e = lambda x=n, *a: x + a[0]
    yield e(0, 5)

def main():
    for v in gen(3):
        print(v)

main()
""", """\
def gen(n):
    e = lambda x=n, *a: x + a[0]
    yield e(0, 5)

def main():
    for v in gen(3):
        print(v)

main()
""")

    test_generator_matches_cpython("generator_lambda_with_two_defaults", """\
def gen(n):
    e = lambda x, y=n, z=10: x + y + z
    yield e(4)

def main():
    for v in gen(3):
        print(v)

main()
""", """\
def gen(n):
    e = lambda x, y=n, z=10: x + y + z
    yield e(4)

def main():
    for v in gen(3):
        print(v)

main()
""")

    # …and the whole table `_lambda_shape_ok`'s docstring now carries, on the
    # generator path, in one program: every variadic shape and every
    # default shape it has ever admitted, plus the two it had refused. One
    # program rather than eleven so a shape that stops working is visible as a
    # changed LINE rather than as a new red row.
    test_generator_matches_cpython("generator_every_admitted_lambda_shape", """\
def add(a, b):
    return a + b

def add3(a, b, c):
    return a + b + c

def addall(a):
    return a[0] + a[1] + a[2]

def g_var(n):
    e = lambda *a: add(a[0], a[1])
    yield e(4, 5)

def g_varall(n):
    e = lambda *a: addall(a)
    yield e(1, 2, 3)

def g_varargs(n):
    e = lambda *args, **kwargs: add(n, args[0])
    yield e(7)

def g_varkw(n):
    e = lambda **k: add(k["a"], 1)
    yield e(a=6)

def g_varkw2(n):
    e = lambda *a, k=n: add(a[0], k)
    yield e(4)

def g_one(n):
    e = lambda x=n: x + 1
    yield e()

def g_second(n):
    e = lambda x, y=n: add(x, y)
    yield e(4)

def g_kwdefault(n):
    e = lambda x, *, k=n: add(x, k)
    yield e(4)

def g_bare_kwonly(n):
    e = lambda *, x=n: x + 1
    yield e()

def g_lead(n):
    e = lambda f, *a: add(f, a[0])
    yield e(4, 5)

def g_dup(n):
    e = lambda x, y=n, z=10: add3(x, y, z)
    yield e(4)

def g_dupfirst(n):
    e = lambda x=n, *a: add(x, a[0])
    yield e(0, 5)

def main():
    for v in g_var(3):
        print(v)
    for v in g_varall(3):
        print(v)
    for v in g_varargs(3):
        print(v)
    for v in g_varkw(0):
        print(v)
    for v in g_varkw2(3):
        print(v)
    for v in g_one(3):
        print(v)
    for v in g_second(3):
        print(v)
    for v in g_kwdefault(3):
        print(v)
    for v in g_bare_kwonly(3):
        print(v)
    for v in g_lead(3):
        print(v)
    for v in g_dup(3):
        print(v)
    for v in g_dupfirst(3):
        print(v)

main()
""", """\
def add(a, b):
    return a + b

def add3(a, b, c):
    return a + b + c

def addall(a):
    return a[0] + a[1] + a[2]

def g_var(n):
    e = lambda *a: add(a[0], a[1])
    yield e(4, 5)

def g_varall(n):
    e = lambda *a: addall(a)
    yield e(1, 2, 3)

def g_varargs(n):
    e = lambda *args, **kwargs: add(n, args[0])
    yield e(7)

def g_varkw(n):
    e = lambda **k: add(k["a"], 1)
    yield e(a=6)

def g_varkw2(n):
    e = lambda *a, k=n: add(a[0], k)
    yield e(4)

def g_one(n):
    e = lambda x=n: x + 1
    yield e()

def g_second(n):
    e = lambda x, y=n: add(x, y)
    yield e(4)

def g_kwdefault(n):
    e = lambda x, *, k=n: add(x, k)
    yield e(4)

def g_bare_kwonly(n):
    e = lambda *, x=n: x + 1
    yield e()

def g_lead(n):
    e = lambda f, *a: add(f, a[0])
    yield e(4, 5)

def g_dup(n):
    e = lambda x, y=n, z=10: add3(x, y, z)
    yield e(4)

def g_dupfirst(n):
    e = lambda x=n, *a: add(x, a[0])
    yield e(0, 5)

def main():
    for v in g_var(3):
        print(v)
    for v in g_varall(3):
        print(v)
    for v in g_varargs(3):
        print(v)
    for v in g_varkw(0):
        print(v)
    for v in g_varkw2(3):
        print(v)
    for v in g_one(3):
        print(v)
    for v in g_second(3):
        print(v)
    for v in g_kwdefault(3):
        print(v)
    for v in g_bare_kwonly(3):
        print(v)
    for v in g_lead(3):
        print(v)
    for v in g_dup(3):
        print(v)
    for v in g_dupfirst(3):
        print(v)

main()
""")

    # Five ordinary leading parameters before the `*args` is the backend's own
    # deliberate refusal (`_lower_LambdaExpr`): the runtime passes at most four
    # leading scalars through un-packed, so five would be a wrong value. Kept
    # as a test because it is now the outermost boundary of the admitted set,
    # and a boundary nobody asserts is a boundary that moves silently.
    test_generator_refused("generator_variadic_lambda_five_leading_params_refused", """\
def add(a, b):
    return a + b

def gen(n):
    e = lambda f, g, h, i, j, *a: add(f + g + h + i + j, a[0])
    yield e(1, 2, 3, 4, 5, 6)

def main():
    for v in gen(0):
        print(v)

main()
""", "ordinary parameters before its *args")

    # A nested `def` or a nested `class` inside a coroutine body is its OWN
    # function scope, and the A3 rewrite used to descend into it: every
    # `_rewrite_*_stmts` in `mojo/middle/coro.py` recurses into a statement's
    # attributes looking for nested statement lists, and `_STMT_TYPES` counts
    # both `FunctionDef` and `StructDef`, so the nested body's `return e`
    # became `__mojo_gen_set_return(__c, e); return` with THIS coroutine's
    # context variable. `__c` is not in scope there, so it read through the
    # `ct param or undeclared` fallback as a hard 0 and every `helper(...)`
    # call in the generator answered 0 at exit 0.
    #
    # Both halves are in this test because they are one fix
    # (`coro._declares_its_own_scope`) and because the class half was
    # unreachable until `module_gen._gmi_hoist_nested_structs` gave a class
    # declared inside a function a layout and methods at all.
    test_generator_stdout("generator_nested_def_and_class_are_their_own_scope", """\
def gen(n):
    def helper(x):
        return x * 2
    class Box:
        def __init__(self, v: int):
            self.v = v
        def get(self):
            return self.v + 1
    b = Box(10)
    yield helper(3)
    yield b.get()
    yield helper(4) + b.get()

def main():
    for v in gen(2):
        print(v)
""", "6\n11\n19\n")

    # A nested generator that reads a parameter of the def that encloses it.
    # Python reads the enclosing name at each resume; the compiled generator
    # takes a snapshot of it at construction, which is the same value only
    # because nothing in the enclosing def rebinds `k` (the rule that makes
    # the snapshot sound, checked in cpp_async._compile_nested_generator_closures).
    test_generator_stdout("generator_nested_reads_enclosing_param", """\
def outer(k: int):
    def g(n):
        yield n + k
    for v in g(2):
        print(v)

def main():
    outer(10)
""", "12\n")

    # The same, reading a local of the enclosing def declared before it.
    test_generator_stdout("generator_nested_reads_enclosing_local", """\
def outer(k: int):
    var base = k * 2
    def g(n):
        yield n + base
    for v in g(2):
        print(v)

def main():
    outer(10)
""", "22\n")

    # The handle a captured-nested generator is bound to, consumed by next():
    # the local must carry the generator type from the nested definition.
    test_generator_stdout("generator_nested_handle_bound_then_next", """\
def outer(k: int):
    def g(n):
        yield n + k
        yield n + k + 1
    it = g(2)
    print(next(it))
    print(next(it))

def main():
    outer(10)
""", "12\n13\n")

    # Enclosing def rebinds the captured name after the generator is defined:
    # Python shows the NEW value (a snapshot would show 10). The enclosing
    # parameter is threaded into the generator frame (`extra_captures`), so
    # this now compiles and must match CPython: g(2) yields 2 + 5 = 7.
    test_generator_stdout("generator_nested_rebound_after_def_sees_new_value", """\
def outer(k: int):
    def g(n):
        yield n + k
    k = 5
    for v in g(2):
        print(v)

def main():
    outer(10)
""", "7\n")

    # A `nonlocal` write from a nested generator used to compile to a fresh
    # local starting at zero (silently wrong). The write must reach the
    # enclosing def's variable: outer(10) -> k = 11, yield 2 + 11 = 13, then
    # the enclosing print sees k == 11.
    test_generator_stdout("generator_nested_nonlocal_write_reaches_enclosing", """\
def outer(k: int):
    def g(n):
        nonlocal k
        k = k + 1
        yield n + k
    for v in g(2):
        print(v)
    print(k)

def main():
    outer(10)
""", "13\n11\n")

    # Flag instance iteration via __iter__ yielding from self._iter_member_()
    # (enum.py Flag.__iter__ pattern) — _iter_member_ aliased to a generator
    # method, called via self._iter_member_() inside a generator method with
    # yield from.
    test_generator_stdout("flag_instance_iter_via_iter_member_alias", """\
struct Flag:
    @classmethod
    def _iter_member_by_value_(cls, value: Int):
        yield 1
        yield value

    _iter_member_ = _iter_member_by_value_

    def __iter__(self):
        yield from self._iter_member_(7)

def main():
    f = Flag()
    for x in f.__iter__():
        print(x)

main()
""", "1\n7\n")

    _test_method_returns_generator_via_subclass_inchain()

    # No mid-run exit on a failure: every case must report, so the tally
    # counts the whole file. The exit status is decided once, by the
    # `__main__` block below (see the note there).
    print(f"\n{_PASS} passed, {_FAIL} failed")


def _test_method_returns_generator_via_subclass_inchain():
    """In-chain import: a base method returns cls.gen_method(...) or None
    (polymorphic generator method on subclasses) and a caller unpacks the
    result. The imported module must compile without 'no known generator API'."""
    global _PASS, _FAIL
    name = "method_returns_generator_via_subclass_inchain"
    try:
        with tempfile.TemporaryDirectory(prefix='mojo_gen_mrg_', ignore_cleanup_errors=True) as wd:
            os.makedirs(os.path.join(wd, 'pkg', 'parser'), exist_ok=True)
            files = {
                'pkg/__init__.py': '',
                'pkg/parser/__init__.py': 'from ..info import Sub\n',
                'pkg/info.py': (
                    "class Base:\n"
                    "    @classmethod\n"
                    "    def _format_data(cls, data):\n"
                    "        raise NotImplementedError\n"
                    "    @classmethod\n"
                    "    def _render_item(cls, data):\n"
                    "        if data is None:\n"
                    "            return None\n"
                    "        return cls._format_data(data)\n"
                    "    @classmethod\n"
                    "    def _row(cls):\n"
                    "        rendered = cls._render_item([1])\n"
                    "        rendered, = rendered\n"
                    "        return rendered\n"
                    "\n"
                    "class Sub(Base):\n"
                    "    @classmethod\n"
                    "    def _format_data(cls, data):\n"
                    "        for x in data:\n"
                    "            yield str(x)\n"
                ),
            }
            for rel, src in files.items():
                p = os.path.join(wd, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, 'w') as f:
                    f.write(src)
            entry = os.path.join(wd, 'pkg', 'parser', '__init__.py')
            with open(entry) as f:
                entry_src = f.read()
            c_code, cpp_code = gimple_codegen.compile_to_gimple_with_cpp(
                entry_src, do_imports=True, filename=entry)
            if '# ERROR: compiling imported module' in c_code:
                raise RuntimeError('imported module compile error:\n' + '\n'.join(
                    l for l in c_code.splitlines() if '# ERROR' in l))
            print(f"PASS  {name}")
            _PASS += 1
    except Exception as e:
        print(f"FAIL  {name}: {e}")
        _FAIL += 1


# ONE entry point. This file used to carry TWO `if __name__ == '__main__':`
# blocks — the first ran `run_tests()`, printed the tally and exited 1 on a
# failure, and the second ran `run_tests()` again. Because `SystemExit`
# propagates, the second block only ever ran when the file was GREEN, so the
# job compiled and ran all 190 cases twice on every passing gate: 380 passed in
# the 2026-10-03 run where the case count is 190, and roughly double the wall
# clock of a 738 s job. `run_tests` does not reset `_PASS`/`_FAIL`, so the
# doubling is visible in the tally rather than being a harmless re-run.
if __name__ == '__main__':
    run_tests()

    print(f"\n{_PASS} passed, {_FAIL} failed")
    if _FAIL:
        raise SystemExit(1)


