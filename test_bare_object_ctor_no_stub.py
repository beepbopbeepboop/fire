#!/usr/bin/env python3
"""Pin: what a bare `object()` constructor lowers to, in the emitted C.

Two pins over the same lowering arm (`_lower_call`'s `object` branch):

1. NO WEAK STUB. `the stage1-transitive closure stub residue (the
   bootstrap-stage1-transitive job)`'s `object` row: the self-host closure
   carries `NOT_SET = object()` (`funcs_shared._PARSE_FAILED`, and real
   stdlib code's `c_common/__init__.py` has the same idiom). The lowering
   used to run too late: `_is_unknown` was true for `object` (no definition,
   no import entry), so `_lnc_unknown` first emitted a weak
   `int64_t object (...)` "unavailable in compiled mode" DEFINITION. The
   call site then took the placeholder branch, making that definition dead —
   but it still sat in the dumped `.ci`, which is the half of the job's
   acceptance the `reject=` regex cannot see (it reads the child's output,
   not `fire.ci`).

2. A TRUTHY, DISTINCT INSTANCE. The placeholder was the word 0, so
   `bool(object())` answered False and every `object()` compared equal.
   The arm now lowers to the runtime's registered sentinel
   (`mojo_object_new`): truthy through any container round-trip, distinct
   per call. The registered handle matters: an unregistered heap pointer is
   a STRING to the runtime's kind system (`mojo_boxed_is_str`'s live-block
   rule), so a bare `malloc(1)` was stored in a list as a 'p' slot, read
   back as a str box, and truth-tested by reading its zero-filled first
   byte — the list round-trip still answered False on a bare allocation.

Both fixtures require zero unavailable-in-compiled-mode text where they
assert it, build the emitted C, and require the binary's stdout to equal
CPython's.

The fixture MUST live inside a checkout (under `build/`, git-ignored): the
probe resolves sibling modules against the importing file's own directory, and
a `$TMPDIR` outside the tree takes the generic branch instead.

Run: python3 test_bare_object_ctor_no_stub.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
from exec_budget import COMPILE_TIMEOUT_S, run_captured

RUNTIME_DIR = os.path.join(HERE, 'runtime')
RUNTIME_C = os.path.join(RUNTIME_DIR, 'fire_runtime.c')

PROGRAM_SRC = """\
NOT_SET = object()


def same(x):
    return x is NOT_SET


def main():
    print(same(NOT_SET))
    print(same(3))


main()
"""

# The sentinel's observable contract: truthy through a list round-trip,
# self-identical, distinct per call. `direct-truthy` covers the call result
# consumed with no store/read round-trip; the list form is the one that
# routes the word through the runtime's per-slot kind system.
PROGRAM_SENTINEL_SRC = """\
box = [object(), 3]
o = box[0]
print('obj-truthy:', bool(o))
print('self-identical:', o is o)
print('fresh-distinct:', object() is object())
print('direct-truthy:', bool(object()))
"""

SENTINEL_EXPECTED = ('obj-truthy: True\n'
                     'self-identical: True\n'
                     'fresh-distinct: False\n'
                     'direct-truthy: True\n')


def _cpython_stdout(root: str, td: str) -> str:
    env = dict(os.environ)
    env['PYTHONPATH'] = td + (os.pathsep + env['PYTHONPATH']
                              if env.get('PYTHONPATH') else '')
    r = run_captured([sys.executable, root], cwd=td, env=env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return r.stdout


def _build_and_run(ci: str, td: str) -> str:
    gcc = find_gcc()
    c_path = os.path.join(td, 'consumer.ci')
    with open(c_path, 'w') as f:
        f.write(ci)
    c_o = os.path.join(td, 'consumer.o')
    rt_o = os.path.join(td, 'fire_runtime.o')
    exe = os.path.join(td, 'consumer.exe')
    r = subprocess.run([gcc, '-O0', '-fgimple', '-x', 'c',
                        f'-I{RUNTIME_DIR}', '-c', '-o', c_o, c_path],
                       capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr + '\n---\n' + ci
    r = subprocess.run([gcc, '-O0', f'-I{RUNTIME_DIR}', '-c', '-o', rt_o,
                        RUNTIME_C],
                       capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([gcc, '-o', exe, c_o, rt_o, '-lm'], capture_output=True,
                       text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr + '\n---\n' + ci
    r = run_captured([exe])
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return r.stdout


def test_bare_object_ctor_leaves_no_stub():
    import gimple_codegen
    root = os.path.join(HERE, 'build', 'test_bare_object_ctor_no_stub')
    os.makedirs(root, exist_ok=True)
    td = tempfile.mkdtemp(prefix='probe_', dir=root)
    try:
        probe = os.path.join(td, 'probe.py')
        with open(probe, 'w') as f:
            f.write(PROGRAM_SRC)
        expected = _cpython_stdout(probe, td)
        assert expected == 'True\nFalse\n', expected
        ci = gimple_codegen.compile_to_gimple(
            PROGRAM_SRC, do_imports=True, filename=probe)
        bad = [ln for ln in ci.splitlines()
               if 'unavailable in compiled mode' in ln]
        assert not bad, (
            'a bare `object()` emitted a dead weak stub; the placeholder '
            'lowering must run before `_lnc_unknown`:\n  ' + '\n  '.join(bad))
        # The placeholder arm is what must have replaced the stub; a call to
        # the symbol itself would mean the constructor went back to dynamic
        # dispatch.
        assert not any('object (' in ln and 'weak' in ln for ln in ci.splitlines())
        assert _build_and_run(ci, td) == expected
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)


def test_object_call_is_a_truthy_distinct_instance():
    """Pin 2: `object()` is a truthy instance with a distinct identity per
    call — through a list round-trip AND direct.

    The word-0 placeholder made `bool(object())` False and every `object()`
    compare equal; a bare heap allocation fixed the call site but not the
    read: the runtime's kind system answers "live heap block => string" for
    any unregistered pointer-shaped word, so the list stored it as a 'p'
    slot, the read handed back a str box, and truthiness read the box's
    zero-filled first byte. The registered sentinel (`mojo_object_new`) is
    excluded from that rule, so both forms answer CPython's."""
    import gimple_codegen
    root = os.path.join(HERE, 'build', 'test_bare_object_ctor_no_stub')
    os.makedirs(root, exist_ok=True)
    td = tempfile.mkdtemp(prefix='probe_', dir=root)
    try:
        probe = os.path.join(td, 'probe.py')
        with open(probe, 'w') as f:
            f.write(PROGRAM_SENTINEL_SRC)
        expected = _cpython_stdout(probe, td)
        assert expected == SENTINEL_EXPECTED, expected
        ci = gimple_codegen.compile_to_gimple(
            PROGRAM_SENTINEL_SRC, do_imports=True, filename=probe)
        bad = [ln for ln in ci.splitlines()
               if 'unavailable in compiled mode' in ln]
        assert not bad, (
            'a bare `object()` emitted a weak stub:\n  ' + '\n  '.join(bad))
        got = _build_and_run(ci, td)
        assert got == expected, (
            f'compiled stdout != CPython:\n--- got ---\n{got}'
            f'--- expected ---\n{expected}')
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)


if __name__ == '__main__':
    test_bare_object_ctor_leaves_no_stub()
    test_object_call_is_a_truthy_distinct_instance()
    print('PASS')
