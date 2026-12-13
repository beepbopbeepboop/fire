#!/usr/bin/env python3
"""Regression: `fire.py build --sanitize address` is a real AddressSanitizer
build (GPU offload validation, NVIDIA part 6).

Before this, `--sanitize` was read as the input filename (`Error reading
--sanitize`, exit 1). Now the flag selects the plain-C/clang path: the client
is emitted as `gimple_codegen.to_plain_c`, because Apple clang rejects the
generator's `-fgimple`/`__GIMPLE` form and gcc's AddressSanitizer runtime
hangs mapping its shadow on this macOS. A deliberate `UnsafePointer.alloc`
heap write one Int past the end must therefore be stopped by ASan
(`ERROR: AddressSanitizer: heap-buffer-overflow`, `WRITE of size 8`, a frame
inside the offending function) with a non-zero exit, while the same program
built without the flag runs to its normal output. The ASan -> plain -> ASan
sequence pins the cache separation for the same source file.

Each build goes through `tools/memslot.py --gb 8`, so running this file under
its own reservation reuses the inherited slot rather than queueing behind
itself. Skipped (with the reason) only when clang is absent.
"""
import os
import shutil
import subprocess
import sys
import tempfile

# A RUN (the built image) is bounded by CPU time (`run_captured` ->
# `exec_budget.run_program`), not by a wall clock
# (`GATE_run_wall_budget_still_load_reachable (deleted)`). A COMPILE keeps its wall
# budget, `BUILD_TIMEOUT`.
from exec_budget import run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
MEMSLOT = os.path.join(HERE, 'tools', 'memslot.py')
BUILD_TIMEOUT = 1800

PROBE = '''def oob_write():
    var p = UnsafePointer[Int].alloc(1)
    p[0] = 1
    p[1] = 2
    p.free()

def main():
    oob_write()
    print("clean")
'''

HELLO = 'def main():\n    print("hello asan")\n'


class Skip(Exception):
    pass


def require_clang():
    if not shutil.which('clang'):
        raise Skip("clang is not on PATH; it is the only compiler here whose "
                   "AddressSanitizer runtime works (gcc's hangs)")


def write_probe(tmp, name='probe', src=PROBE):
    path = os.path.join(tmp, name + '.mojo')
    with open(path, 'w') as f:
        f.write(src)
    return path


def build(src_path, out, args):
    """One `fire.py build` through the memory reservation, as the bug doc's
    Done-when requires. Inside an existing reservation memslot serves this
    from the inherited slot (MEMSLOT_HELD), so nesting is safe."""
    cmd = [sys.executable, MEMSLOT, '--gb', '8',
           '--label', 'part6-' + os.path.basename(out), '--',
           sys.executable, FIRE, 'build', '-o', out] + list(args) + [src_path]
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=BUILD_TIMEOUT)


def build_ok(src_path, out, args):
    p = build(src_path, out, args)
    assert p.returncode == 0, (
        f"build with {args} failed (rc={p.returncode}):\n"
        f"{p.stdout}\n{p.stderr}")
    assert os.path.exists(out), f"build with {args} produced no binary"
    return p


def run(binary):
    return run_captured([binary])


def test_every_run_is_cpu_bounded():
    """Regression pin for `GATE_run_wall_budget_still_load_reachable (deleted)`.

    The built image is a RUN, and a wall budget reads a loaded machine as a
    compiler defect, so no call in this file may pass a wall `timeout=` that
    is not a compile budget exempt by name. The walk is
    `exec_budget.wall_run_lines`,
    the one shared walk every per-file pin uses, so the open/parse cannot
    drift between pins.
    """
    wall_lines = wall_run_lines(__file__)
    assert not wall_lines, (
        f"wall-clock timeout= at line(s) {wall_lines}; route runs through "
        f"run_captured / exec_budget.run_program and spell compile budgets "
        f"by name")


def assert_asan_report(r):
    assert r.returncode != 0, (
        "the out-of-bounds write was not stopped: "
        f"rc={r.returncode}\n{r.stdout}\n{r.stderr}")
    assert 'ERROR: AddressSanitizer' in r.stderr, r.stderr
    assert 'heap-buffer-overflow' in r.stderr, r.stderr
    assert 'WRITE of size 8' in r.stderr, r.stderr


def assert_clean(r):
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert 'AddressSanitizer' not in r.stderr, r.stderr


def test_asan_build_reports_the_heap_overflow():
    require_clang()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'probe_asan')
        build_ok(write_probe(tmp), out, ['--sanitize', 'address'])
        r = run(out)
        assert_asan_report(r)
        assert 'oob_write' in r.stderr, r.stderr


def test_plain_build_of_the_same_source_runs_clean():
    require_clang()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'probe_plain')
        build_ok(write_probe(tmp), out, [])
        r = run(out)
        assert_clean(r)
        assert 'clean' in r.stdout, r.stdout


def test_asan_and_plain_never_share_a_cache_artifact():
    """Same source file, three builds, alternating flag: each output must show
    the behaviour of ITS OWN flags. A sanitizer flag missing from a CAS key
    would serve the previous build's artifact and this is what sees it."""
    require_clang()
    with tempfile.TemporaryDirectory() as tmp:
        src_path = write_probe(tmp)
        asan1 = os.path.join(tmp, 'a1')
        plain = os.path.join(tmp, 'p1')
        asan2 = os.path.join(tmp, 'a2')
        build_ok(src_path, asan1, ['--sanitize', 'address'])
        assert_asan_report(run(asan1))
        build_ok(src_path, plain, [])
        r = run(plain)
        assert_clean(r)
        assert 'clean' in r.stdout, r.stdout
        build_ok(src_path, asan2, ['--sanitize', 'address'])
        assert_asan_report(run(asan2))


ALLOC_TYPED_PROBE = '''def main():
    var p = alloc[Int]({length = 2}).unsafe_leak()
    p[unsafe_offset=0] = 40
    p[unsafe_offset=1] = 2
    print(p[unsafe_offset=0] + p[unsafe_offset=1])
'''

ALLOC_TYPED_OOB_PROBE = '''def main():
    var p = alloc[Int]({length = 1}).unsafe_leak()
    p[unsafe_offset=1] = 4
'''


def test_alloc_typed_leak_spelling_is_a_real_heap_buffer():
    """`alloc[T]({length = N}).unsafe_leak()` -- the spelling Modular's
    `sanitize_address.mojo` uses -- must lower to a real N-element heap
    buffer on the compiled path. Before: the parser discarded the
    `{length = N}` fields and the backend only recognised
    `alloc(Layout[S].single())`, so the leaked value was a generic-call
    stub temp and the `unsafe_offset` store below went through the
    list-subscript path (measured: SIGSEGV in `mojo_list_set_int`)."""
    require_clang()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'alloc_typed')
        build_ok(write_probe(tmp, 'alloc_typed', ALLOC_TYPED_PROBE), out, [])
        r = run(out)
        assert_clean(r)
        assert '42' in r.stdout, r.stdout


def test_alloc_typed_leak_spelling_oob_write_is_caught_by_asan():
    """The Modular sanitize shape: one past a 1-element typed allocation
    must be stopped by ASan (`WRITE of size 8`), not segfault or pass."""
    require_clang()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'alloc_typed_oob')
        build_ok(write_probe(tmp, 'alloc_typed_oob', ALLOC_TYPED_OOB_PROBE),
                 out, ['--sanitize', 'address', '-O0'])
        r = run(out)
        assert_asan_report(r)
        assert 'main' in r.stderr, r.stderr


def test_hello_world_asan_build_runs_normally():
    require_clang()
    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, 'hello_asan')
        build_ok(write_probe(tmp, 'hello', HELLO), out, ['--sanitize', 'address'])
        r = run(out)
        assert_clean(r)
        assert 'hello asan' in r.stdout, r.stdout


def test_unknown_sanitizer_is_refused_by_name():
    with tempfile.TemporaryDirectory() as tmp:
        src = write_probe(tmp)
        out = os.path.join(tmp, 'never')
        p = subprocess.run([sys.executable, FIRE, 'build', '-o', out,
                            '--sanitize', 'thread', src],
                           capture_output=True, text=True, timeout=BUILD_TIMEOUT)
        assert p.returncode == 2, (p.returncode, p.stdout, p.stderr)
        assert "unknown --sanitize 'thread'" in p.stderr, p.stderr
        assert 'Error reading' not in p.stderr, p.stderr
        assert not os.path.exists(out)


def test_missing_sanitizer_value_is_an_error():
    with tempfile.TemporaryDirectory() as tmp:
        src = write_probe(tmp)
        out = os.path.join(tmp, 'never')
        p = subprocess.run([sys.executable, FIRE, 'build', '-o', out,
                            '--sanitize', '--Werror', src],
                           capture_output=True, text=True, timeout=BUILD_TIMEOUT)
        assert p.returncode == 2, (p.returncode, p.stdout, p.stderr)
        assert '--sanitize needs a value' in p.stderr, p.stderr
        assert not os.path.exists(out)


def test_extract_sanitize_leaves_other_args_alone():
    sys.path.insert(0, HERE)
    import fire
    # '' (not None) when absent: `fire._extract_sanitize`'s documented
    # sentinel, because an untyped None is the erased word 0 in the
    # self-hosted binary.
    assert fire._extract_sanitize(['-O2', 'a.mojo']) == ('', ['-O2', 'a.mojo'])
    assert fire._extract_sanitize(['--sanitize', 'address', 'a.mojo']) == \
        ('address', ['a.mojo'])
    assert fire._extract_sanitize(['--sanitize=address', '-g']) == \
        ('address', ['-g'])


def test_plain_c_twin_only_rewrites_declarations():
    """The sanitizer path compiles `to_plain_c` output with clang, so the two
    rewrites must be exactly: drop `__GIMPLE`, and spell `T name (...);` as
    `T name ();`. A call with the same shape (`return f(...);`) must survive."""
    sys.path.insert(0, HERE)
    import gimple_codegen as g
    src = ('__GIMPLE int64_t f(void) { return g(...); }\n'
           'int64_t String(...);\n'
           'void swap (...);\n'
           "extern char *foo (...);  /* from m */\n"
           '    return f(...);\n'
           '    x = f(...);\n')
    out = g.to_plain_c(src)
    assert '__GIMPLE' not in out, out
    assert 'int64_t String();' in out, out
    assert 'void swap ();' in out, out
    assert 'extern char *foo ();' in out, out
    assert 'return g(...);' in out, out
    assert 'return f(...);' in out, out
    assert 'x = f(...);' in out, out


def test_sanitize_and_emit_are_refused_together():
    """`--emit asm` (landed separately) writes PTX and never a binary, so
    `--sanitize` alongside it would instrument nothing. The combination is
    refused by name rather than silently producing an unsanitized artifact."""
    with tempfile.TemporaryDirectory() as tmp:
        src = write_probe(tmp, 'hello', HELLO)
        p = subprocess.run([sys.executable, FIRE, 'build', '--emit', 'asm',
                            '--target-accelerator', 'nvidia:sm_90',
                            '--sanitize', 'address', src],
                           capture_output=True, text=True, timeout=BUILD_TIMEOUT)
        assert p.returncode == 2, (p.returncode, p.stdout, p.stderr)
        assert '--sanitize address cannot be combined with --emit asm' \
            in p.stderr, p.stderr
        assert p.stdout == '', p.stdout


def test_sanitize_without_a_file_does_not_enter_the_repl():
    """Bare `--sanitize address` (and the `--jit` REPL spelling) have no
    compiled build to instrument. They are refused with exit 2 instead of
    dropping into a REPL that silently ignores the flag."""
    for argv in (['--sanitize', 'address'], ['--jit', '--sanitize', 'address']):
        p = subprocess.run([sys.executable, FIRE] + argv, input='',
                           capture_output=True, text=True, timeout=BUILD_TIMEOUT)
        assert p.returncode == 2, (argv, p.returncode, p.stdout, p.stderr)
        assert '--sanitize address applies to a compiled build' in p.stderr, \
            (argv, p.stderr)


if __name__ == '__main__':
    tests = [v for k, v in list(globals().items()) if k.startswith('test_')]
    failed = skipped = 0
    for t in tests:
        try:
            t()
            print(f'PASS {t.__name__}')
        except Skip as e:
            skipped += 1
            print(f'SKIP {t.__name__}: {e}')
        except AssertionError as e:
            failed += 1
            print(f'FAIL {t.__name__}: {e}')
    print(f'{len(tests) - failed - skipped} passed, {skipped} skipped, '
          f'{failed} failed')
    sys.exit(1 if failed else 0)
