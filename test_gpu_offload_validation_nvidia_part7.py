#!/usr/bin/env python3
"""Regression: at -O3 a `--sanitize address` report still names a helper
that the optimiser inlined into its caller (GPU offload validation, NVIDIA
part 7).

Probe: `step_b` writes one Int past a 4-Int heap allocation; `step_a` calls
it; `main` calls `step_a`. The OOB store goes through a read-back-visible
pointer write so -O3 cannot delete it (the test would otherwise be vacuous).
Built with `fire.py build --sanitize address` at -O3 and -O0. Each must exit
non-zero with `heap-buffer-overflow` in stderr and `step_b` in the reported
stack. A non-sanitized -O3 build of the same source must still build and run
(exit 0, no sanitizer report): the probe's OOB store is unchecked there, so
its stdout is not asserted. Building it after the sanitized ones also pins
that its CAS key does not collide with the sanitizer build's.

Each build goes through `tools/memslot.py --gb 8`. Skipped, with the reason,
only when clang is absent.

The sanitized probe's RUN is bounded by CPU time (`exec_budget.run_captured`,
`RUN_CPU_BUDGET_S`), not by a wall clock a loaded machine can reach; the
compile keeps its wall budget.
"""
import os
import shutil
import subprocess
import sys
import tempfile

from exec_budget import run_captured, wall_timeout_lines

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
MEMSLOT = os.path.join(HERE, 'tools', 'memslot.py')
# A COMPILE, so a wall budget on purpose.
BUILD_TIMEOUT = 1800
# The WALL BACKSTOP for a probe run -- not its wedge detector, which is
# `run_captured`'s CPU bound. Kept at the 120 s this file has always used
# because this row is red on HEAD for a HOST reason: ASan's symbolizer blocks
# in `atos -i -p <pid>` on this machine (bugs/GATE_asan_atos_symbolizer_hangs.md)
# and a 0-CPU blocked child is reaped by the backstop, never by the CPU bound.
# Leaving it at `exec_budget.RUN_WALL_BACKSTOP_S` (1500 s) would keep the row
# red and make it 12x more expensive to run for a known answer.
RUN_BACKSTOP_S = 120

PROBE = '''def step_b(p: UnsafePointer[Int], i: Int):
    p[i] = 42

def step_a(p: UnsafePointer[Int]):
    step_b(p, 4)

def main():
    var p = UnsafePointer[Int].alloc(4)
    step_a(p)
    print(p[0])
    p.free()
'''


class Skip(Exception):
    pass


def require_clang():
    if not shutil.which('clang'):
        raise Skip("clang is not on PATH; it is the only compiler here whose "
                   "AddressSanitizer runtime works (gcc's hangs)")


def build(src_path, out, args):
    cmd = [sys.executable, MEMSLOT, '--gb', '8',
           '--label', 'part7-' + os.path.basename(out), '--',
           sys.executable, FIRE, 'build', '-o', out] + list(args) + [src_path]
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=BUILD_TIMEOUT)


def run_bin(binary):
    return run_captured([binary], wall_s=RUN_BACKSTOP_S, subject='the probe')


def test_every_run_is_cpu_bounded():
    """No child RUN in this file may carry a wall `timeout=` (CPU-bound instead).

    A wall budget reads a loaded machine as a compile bug: a compiled program
    that executes in milliseconds was reported as a timeout under the gate's
    load (bugs/hard/GATE_run_wall_budget_still_load_reachable.md). The run goes
    through `exec_budget.run_captured`, bounded by CPU time; the compile keeps
    its wall budget. The AST walk is `exec_budget.wall_timeout_lines`, shared
    with the other suites' pins, so the check cannot drift from the call site.
    """
    import ast
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    assert not wall, (
        f'wall-clock timeout= on a run at line(s) {wall}; route the run '
        f'through run_captured')


def check_sanitized(tmp, src, opt):
    out = os.path.join(tmp, 'probe_asan_' + opt)
    b = build(src, out, ['--sanitize', 'address', opt])
    assert b.returncode == 0, (
        f"sanitized build {opt} failed (rc={b.returncode}):\n"
        f"{b.stdout}\n{b.stderr}")
    assert os.path.exists(out), f"sanitized build {opt} produced no binary"
    r = run_bin(out)
    assert r.returncode != 0, (
        f"{opt}: the OOB write was not stopped (rc=0, stdout={r.stdout!r})")
    err = r.stderr
    assert 'heap-buffer-overflow' in err, (
        f"{opt}: no heap-buffer-overflow report:\n{err}")
    assert 'step_b' in err, (
        f"{opt}: the helper frame step_b is missing from the report:\n{err}")


def check_plain_o3(tmp, src):
    out = os.path.join(tmp, 'probe_plain_o3')
    b = build(src, out, ['-O3'])
    assert b.returncode == 0, (
        f"plain -O3 build failed (rc={b.returncode}):\n{b.stdout}\n{b.stderr}")
    r = run_bin(out)
    assert r.returncode == 0, (
        f"plain -O3 binary failed (rc={r.returncode}):\n{r.stderr}")
    assert 'AddressSanitizer' not in r.stderr, r.stderr


def main():
    test_every_run_is_cpu_bounded()
    try:
        require_clang()
    except Skip as e:
        print(f"SKIP: {e}")
        return 0
    tmp = tempfile.mkdtemp(prefix='part7-')
    try:
        src = os.path.join(tmp, 'probe.mojo')
        with open(src, 'w') as f:
            f.write(PROBE)
        check_sanitized(tmp, src, '-O3')
        check_sanitized(tmp, src, '-O0')
        check_plain_o3(tmp, src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("OK: part 7 inlined-frame report")
    return 0


if __name__ == '__main__':
    sys.exit(main())
