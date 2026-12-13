"""GIR self-host worklist part 2 part 2: the list-literal spread arm of `lower_call_args`.

Three call shapes that expand a list literal into the argument list:

    add3(*[1], *[2, 3])          two literal spreads in one call (3 pairs, 2 arguments)
    add3(*[n, n + 1, n + 2])     elements taken from variables
    print(*[1, 2, 3])            the `print` builtin

Two checks, in order:

1. Reference (no binary needed): `python3 fire.py run <prog>` must print exactly what
   `python3 <prog-with-main()-call>` prints, and exit 0. The Mojo files do not call
   `main()` themselves, so the CPython copy gets a trailing `main()` call.
2. Self-hosted (needs the binary): `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`, built
   by `python3 tools/selfhost_probe.py build <dir>`. `probe` runs `mojo_selfhost --dump-full`
   on each shape and compares the `.ci` with `fire.py --dump-full` of the same file, exiting
   non-zero on any DIFFERENT verdict. The self-hosted binary's program-run output is NOT
   established by this tree, so this check is the dump comparison only.

It FAILS, and does not skip, when SELFHOST_OUT is unset or the binary is missing.
Run under `python3 tools/memslot.py --gb 8 --label x --`.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import SWEEP_TIMEOUT_S, run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)
PY = sys.executable

ADD3 = 'def add3(a, b, c):\n    return a + 10 * b + 100 * c\n\n'

SHAPES = {
    'part2_two_literal_spreads': ADD3 + 'def main():\n    print(add3(*[1], *[2, 3]))\n',
    'part2_variable_elements': ADD3 + 'def main():\n    n = 4\n    print(add3(*[n, n + 1, n + 2]))\n',
    'part2_print_literal_spread': 'def main():\n    print(*[1, 2, 3])\n',
}


def reference_check(work: str) -> list:
    """Return a list of failure messages (empty means every shape agrees with CPython)."""
    failures = []
    for name, src_text in SHAPES.items():
        mojo = os.path.join(work, name + '.mojo')
        py = os.path.join(work, name + '_cpython.py')
        with open(mojo, 'w') as f:
            f.write(src_text)
        with open(py, 'w') as f:
            f.write(src_text + '\nmain()\n')
        mine = run_captured([PY, os.path.join(HERE, 'fire.py'), 'run', mojo],
                              cwd=work,  text=True, cpu_s=RUN_INTERP_CPU_S)
        ref = run_captured([PY, py], cwd=work,  text=True)
        if mine.returncode != 0:
            failures.append('%s: fire.py run exited %d\n%s'
                            % (name, mine.returncode, mine.stderr[-1500:]))
        elif mine.stdout != ref.stdout or ref.returncode != 0:
            failures.append('%s: fire.py run stdout %r != CPython %r (cpython exit %d)'
                            % (name, mine.stdout, ref.stdout, ref.returncode))
    return failures


def binary_check(out_dir: str, work: str) -> int:
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        print('FAIL: no self-hosted binary at %s' % exe)
        return 1
    progs = [os.path.join(work, name + '.mojo') for name in SHAPES]
    p = subprocess.run([PY, os.path.join(HERE, 'tools', 'selfhost_probe.py'), 'probe', out_dir]
                       + progs, cwd=HERE, capture_output=True, text=True, timeout=SWEEP_TIMEOUT_S)
    print(p.stdout + p.stderr)
    if p.returncode != 0:
        print('FAIL: selfhost_probe reported a DIFFERENT or failed verdict (see above)')
        return 1
    return 0


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        failures = reference_check(work)
        if failures:
            print('FAIL: reference path disagrees with CPython:\n' + '\n'.join(failures))
            return 1
        print('PASS: reference path matches CPython on %d shapes' % len(SHAPES))

        out_dir = os.environ.get('SELFHOST_OUT', '')
        if not out_dir:
            print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
                  'mojo_selfhost built by tools/selfhost_probe.py build')
            return 1
        rc = binary_check(os.path.abspath(out_dir), work)
        if rc == 0:
            print('PASS: self-hosted dumps identical to the reference on %d shapes' % len(SHAPES))
        return rc


if __name__ == '__main__':
    sys.exit(main())
