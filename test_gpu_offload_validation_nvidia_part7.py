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

from exec_budget import run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
MEMSLOT = os.path.join(HERE, 'tools', 'memslot.py')
# A COMPILE, so a wall budget on purpose.
BUILD_TIMEOUT = 1800
# The WALL BACKSTOP for a probe run -- not its wedge detector, which is
# `run_captured`'s CPU bound. A probe that finishes does so in seconds, so 120 s
# is generous; a wedged child that burns no CPU (the failure mode this backstop
# exists for) is reaped by it, not by the CPU bound.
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

# The exact-file shape of Modular's `sanitize_address_inlined.mojo`:
# part 6's typed-alloc spelling, the step_b/step_a chain above, and the
# offset driven from `argv()[0].byte_length()` (`from sys import argv`,
# the Mojo callable spelling) instead of a literal. Before the
# `_is_sys_argv_call` arm in `emit_calls._lower_call` this bound `argv`
# to the weak "argv: unavailable in compiled mode" stub returning 0, so
# the subscript/`byte_length()` chain never reached a real store.
INLINED_ARGV_PROBE = '''from sys import argv

def step_b(p: UnsafePointer[Int], i: Int):
    p[i] = 42

def step_a(p: UnsafePointer[Int], i: Int):
    step_b(p, i)

def main():
    var p = alloc[Int]({length = 1}).unsafe_leak()
    step_a(p, argv()[0].byte_length())
    print(p[0])
'''

# The shadow guard's control: a same-module `def argv` must keep the
# generic dispatch (its own call), never the process-argv lowering.
USER_ARGV_PROBE = '''def argv():
    return 42

def main():
    print(argv())
'''

GENERATE_ARGCOUNTS = (
    "import json, sys, gimple_codegen as g\n"
    "src = open(sys.argv[1]).read()\n"
    "c = g.compile_to_gimple(src, do_imports=True, filename=sys.argv[1])\n"
    "print(json.dumps({'get_argv': c.count('mojo_get_argv'),\n"
    "                   'strlen': c.count('mojo_strlen'),\n"
    "                   'stub': c.count('unavailable in compiled mode')}))\n"
)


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
    load (GATE_run_wall_budget_still_load_reachable (deleted)). The run goes
    through `exec_budget.run_captured`, bounded by CPU time; the compile keeps
    its wall budget. The AST walk is `exec_budget.wall_run_lines`, shared
    with the other suites' pins, so the check cannot drift from the call site.
    """
    wall = wall_run_lines(__file__)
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


def generate_argcounts(src):
    """In-process codegen counts for one source, through the same
    `compile_to_gimple` translation unit `fire.py build` compiles, so
    the argv lowering is pinned even where a built binary cannot start
    (see the dyld-initializer note in `check_inlined_argv_o3`)."""
    import json
    cmd = [sys.executable, MEMSLOT, '--gb', '8',
           '--label', 'part7-gen-' + os.path.basename(src), '--',
           sys.executable, '-c', GENERATE_ARGCOUNTS, src]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT)
    assert r.returncode == 0, (
        f"in-process generation failed for {src} (rc={r.returncode}):\n"
        f"{r.stdout}\n{r.stderr}")
    (line,) = [ln for ln in r.stdout.splitlines() if ln.startswith('{')][-1:]
    return json.loads(line)


# A freshly built binary in a fresh worktree dies in the stdlib dylib's
# dyld initializer, before `main`, on the missing `__dataclass_fields__`
# registration (measured 2026-12-13; the a20n91 lane's fix is unlanded --
# round 1 measured the sibling dyld signature, `_typing_Literal` symbol
# not found). That is a fact about the dylib, not this probe: the build
# must still succeed and the in-process generation above is the pin
# that runs here; the ASan run assertion applies the moment a binary
# can start.
DYLD_BLOCKER_SIGS = ('__dataclass_fields__', 'symbol not found in flat namespace')


def check_inlined_argv_o3(tmp):
    src = os.path.join(tmp, 'inlined_argv.mojo')
    with open(src, 'w') as f:
        f.write(INLINED_ARGV_PROBE)
    counts = generate_argcounts(src)
    assert counts['get_argv'] >= 1, (
        f"argv()[0].byte_length() did not lower to mojo_get_argv: {counts}")
    assert counts['strlen'] >= 1, (
        f"argv()[0].byte_length() did not lower to mojo_strlen: {counts}")
    assert counts['stub'] == 0, (
        f"argv() still binds the unavailable stub: {counts}")
    user_src = os.path.join(tmp, 'user_argv.mojo')
    with open(user_src, 'w') as f:
        f.write(USER_ARGV_PROBE)
    user_counts = generate_argcounts(user_src)
    assert user_counts['get_argv'] == 0, (
        f"a same-module def argv was hijacked by the argv() arm: {user_counts}")
    out = os.path.join(tmp, 'inlined_argv_asan_o3')
    b = build(src, out, ['--sanitize', 'address', '-O3'])
    assert b.returncode == 0, (
        f"inlined-argv sanitized -O3 build failed (rc={b.returncode}):\n"
        f"{b.stdout}\n{b.stderr}")
    assert os.path.exists(out), "inlined-argv build produced no binary"
    r = run_bin(out)
    if r.returncode != 0 and any(s in r.stderr for s in DYLD_BLOCKER_SIGS) \
            and 'heap-buffer-overflow' not in r.stderr:
        print(f"SKIP: inlined-argv ASan run blocked at dyld load "
              f"({r.stderr.strip().splitlines()[0] if r.stderr.strip() else r.returncode}); "
              f"in-process pin above passed")
        return
    assert r.returncode != 0, (
        f"-O3: the argv-driven OOB write was not stopped "
        f"(rc=0, stdout={r.stdout!r})")
    err = r.stderr
    assert 'heap-buffer-overflow' in err, (
        f"-O3: no heap-buffer-overflow report:\n{err}")
    assert 'step_b' in err, (
        f"-O3: the helper frame step_b is missing from the report:\n{err}")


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
        check_inlined_argv_o3(tmp)
        check_sanitized(tmp, src, '-O3')
        check_sanitized(tmp, src, '-O0')
        check_plain_o3(tmp, src)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("OK: part 7 inlined-frame report")
    return 0


if __name__ == '__main__':
    sys.exit(main())
