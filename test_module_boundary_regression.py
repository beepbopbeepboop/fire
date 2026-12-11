# Regression tests for cross-module generator/value-typing (bug:CODEGEN_module_boundary_carries_no_value_types, fixed).
#
# Each case is a two-module program compiled through the real import closure
# (`compile_to_gimple(..., do_imports=True)`), linked with `gcc -fgimple`, run,
# and compared with the stdout CPython prints for the same two files.
#
# Status of the cases (2026-10-29, measured on this tree):
#   module_qualified_str_param       PASSES -- `m.f('abcd')` types as char *
#                                    across the boundary; pinned so it stays so.
#   imported_generator_yields_str    PASSES -- the importer's `m.gen(['p', 'q'])`
#                                    call site types the child generator's yield
#                                    slot (coro.lower's closure call sites).
#                                    Failed before that change: the yielded
#                                    `char *` printed as its address.
#   imported_generator_yields_str_via_from_import
#                                    PASSES -- the same, reached through
#                                    `from m import gen`.
#   imported_generator_yields_int    PASSES -- the int spelling, pinned.
#   imported_generator_yields_str_via_aliased_from_import
#   imported_generator_yields_str_via_module_alias
#                                    The same call site spelled through an alias
#                                    (`from m import gen as g`, `import m as k`).
#
# COMPILE_REFUSAL_CASES are the other outcome the rule allows: a program this
# entry point cannot deliver an honest artifact for is refused at COMPILE time,
# naming the symbols it cannot define, never built into a `.ci` that dies at
# link with "Undefined symbols". Mixed str/int call sites of one imported
# generator are one of those in the single-`.ci` pipeline: the C++20 path types
# the generator (each yield is a boxed word), so a build that also links the
# imported companion prints `p q 1 2` — but its definitions live in the
# imported module's companion .cpp, which `compile_to_gimple`'s pinned
# one-string ABI has nowhere to return.
# Before the guard learned about imported companions, this case emitted a `.ci`
# naming `_mojogen_m_gen_value` with no definition anywhere (link error).
#
# Not covered here (still wrong): a call site in a module the child is not
# compiled under, or a value passed on through a parameter.
#
# Scratch files go under TMPDIR (the worktree's .tmp/), never a fixed path.
#
# The built program's RUN is bounded by CPU time (`exec_budget.run_captured`),
# not by a wall clock a loaded machine can reach; the `gcc -fgimple` compile
# keeps its wall budget.

import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc                       # noqa: E402
from exec_budget import run_captured, wall_timeout_lines  # noqa: E402
from gimple_codegen import compile_to_gimple            # noqa: E402

RUNTIME = os.path.join(HERE, 'runtime')
# A COMPILE, so a wall budget on purpose. The programs this file builds are
# RUN under `run_captured` (CPU-bounded), never a wall clock a loaded machine
# can reach.
COMPILE_TIMEOUT_S = 120

# The coroutine runtime is linked whenever the generated C calls into it, the
# same textual test test_gimple_runner.py uses for the same reason.
CORO_SOURCES = ['fire_coro_gen.c', 'fire_coro.c', 'fire_async_sched.c']

CASES = [
    (
        'module_qualified_str_param',
        # m.py
        'def f(s):\n    return len(s)\n',
        # u.py
        'import m\n'
        'def main():\n'
        '    print(m.f("abcd"))\n'
        '    print(m.f("xy"))\n'
        'main()\n',
        '4\n2\n',
    ),
    (
        'imported_generator_yields_str',
        'def gen(xs):\n'
        '    for x in xs:\n'
        '        yield x\n',
        'import m\n'
        'def main():\n'
        '    for v in m.gen(["p", "q"]):\n'
        '        print(v)\n'
        'main()\n',
        'p\nq\n',
    ),
    (
        # The same generator reached through `from m import gen`: the importer
        # binds the bare name, and the call site is still the only evidence.
        'imported_generator_yields_str_via_from_import',
        'def gen(xs):\n'
        '    for x in xs:\n'
        '        yield x\n',
        'from m import gen\n'
        'def main():\n'
        '    for v in gen(["p", "q"]):\n'
        '        print(v)\n'
        'main()\n',
        'p\nq\n',
    ),
    (
        # The int spelling of the same shape: already right before the fix,
        # pinned so the new call-site typing cannot turn it into a pointer.
        'imported_generator_yields_int',
        'def gen(xs):\n'
        '    for x in xs:\n'
        '        yield x\n',
        'import m\n'
        'def main():\n'
        '    for v in m.gen([1, 2, 3]):\n'
        '        print(v)\n'
        'main()\n',
        '1\n2\n3\n',
    ),
    (
        # `from m import gen as g`: the call site spells the local alias, so
        # the walk must map `g` back to the generator's own name.
        'imported_generator_yields_str_via_aliased_from_import',
        'def gen(xs):\n'
        '    for x in xs:\n'
        '        yield x\n',
        'from m import gen as g\n'
        'def main():\n'
        '    for v in g(["p", "q"]):\n'
        '        print(v)\n'
        'main()\n',
        'p\nq\n',
    ),
    (
        # `import m as k`: the call is `k.gen(...)`, which only the module's
        # alias table can tie back to module `m`.
        'imported_generator_yields_str_via_module_alias',
        'def gen(xs):\n'
        '    for x in xs:\n'
        '        yield x\n',
        'import m as k\n'
        'def main():\n'
        '    for v in k.gen(["p", "q"]):\n'
        '        print(v)\n'
        'main()\n',
        'p\nq\n',
    ),
]

# (name, m.py, u.py, needles) -- `compile_to_gimple(do_imports=True)` must
# refuse, and the message must name what went missing.
COMPILE_REFUSAL_CASES = [
    (
        'imported_generator_mixed_str_int_call_sites_refused',
        'def gen(xs):\n'
        '    for x in xs:\n'
        '        yield x\n',
        'import m\n'
        'def main():\n'
        '    for v in m.gen(["p", "q"]):\n'
        '        print(v)\n'
        '    for w in m.gen([1, 2]):\n'
        '        print(w)\n'
        'main()\n',
        ('single .ci', '_mojogen_m_gen_value'),
    ),
]


def build_and_run(name, m_src, u_src):
    """Compile u.py (importing m.py) to an executable and return its stdout."""
    work = tempfile.mkdtemp(prefix=f'modboundary_{name}_')
    try:
        with open(os.path.join(work, 'm.py'), 'w') as f:
            f.write(m_src)
        u_path = os.path.join(work, 'u.py')
        with open(u_path, 'w') as f:
            f.write(u_src)
        c_code = compile_to_gimple(u_src, do_imports=True, filename=u_path)
        c_file = os.path.join(work, 'u.c')
        exe = os.path.join(work, 'u.exe')
        with open(c_file, 'w') as f:
            f.write(c_code)
        sources = [c_file, os.path.join(RUNTIME, 'fire_runtime.c')]
        if '__mgco_' in c_code or '__mojo_coro_yield_i' in c_code:
            import platform
            arch = ('fire_coro_ctx_aarch64.S'
                    if platform.machine().lower() in ('arm64', 'aarch64')
                    else 'fire_coro_ctx_generic.c')
            sources += [os.path.join(RUNTIME, c)
                        for c in CORO_SOURCES + [arch]]
        link = subprocess.run(
            [find_gcc(), '-fgimple', f'-I{RUNTIME}', '-o', exe, *sources],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if link.returncode != 0:
            return f'<gcc -fgimple failed: {link.stderr[-300:]}>'
        run = run_captured([exe])
        return run.stdout
    finally:
        shutil.rmtree(work, ignore_errors=True)


def compile_refusal(name, m_src, u_src):
    """Compile u.py (importing m.py) expecting a refusal; return its message."""
    work = tempfile.mkdtemp(prefix=f'modboundary_{name}_')
    try:
        with open(os.path.join(work, 'm.py'), 'w') as f:
            f.write(m_src)
        u_path = os.path.join(work, 'u.py')
        with open(u_path, 'w') as f:
            f.write(u_src)
        try:
            compile_to_gimple(u_src, do_imports=True, filename=u_path)
        except RuntimeError as e:
            return str(e)
        return '<compiled: no refusal>'
    finally:
        shutil.rmtree(work, ignore_errors=True)


def test_every_run_is_cpu_bounded():
    """No child RUN in this file may carry a wall `timeout=` (CPU-bound instead).

    A wall budget reads a loaded machine as a compile bug: a compiled program
    that executes in milliseconds was reported as a timeout under the gate's
    load (bugs/hard/GATE_run_wall_budget_still_load_reachable.md). The built
    programs are RUN through `exec_budget.run_captured`, bounded by CPU time;
    the `gcc -fgimple` compile keeps its wall budget. The AST walk is
    `exec_budget.wall_timeout_lines`, shared with the other suites' pins, so it
    cannot drift from the call sites.
    """
    import ast
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    if wall:
        print(f'FAIL every_run_is_cpu_bounded: wall timeout= at line(s) {wall}; '
              f'route the run through run_captured')
        return False
    print('PASS every_run_is_cpu_bounded')
    return True


def main():
    failed = []
    if not test_every_run_is_cpu_bounded():
        failed.append('every_run_is_cpu_bounded')
    for name, m_src, u_src, expected in CASES:
        got = build_and_run(name, m_src, u_src)
        if got == expected:
            print(f'PASS {name}')
        else:
            print(f'FAIL {name}: expected {expected!r}, got {got!r}')
            failed.append(name)
    for name, m_src, u_src, needles in COMPILE_REFUSAL_CASES:
        got = compile_refusal(name, m_src, u_src)
        missing = [needle for needle in needles if needle not in got]
        if not missing:
            print(f'PASS {name}')
        else:
            print(f'FAIL {name}: expected a refusal containing {missing!r}, got {got!r}')
            failed.append(name)
    total = len(CASES) + len(COMPILE_REFUSAL_CASES) + 1
    print(f'{total - len(failed)}/{total} passed')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
