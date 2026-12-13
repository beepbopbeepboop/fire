"""GIR self-host worklist part 2 part 1 part 1: the ORACLE for the unknown-arity `*x` spread.

Pins the reference behaviour of a call whose argument list is spread from a list VARIABLE
(the arm of `lower_call_args` at mojo/backend_gimple/emit_calls.py, pass-through pair
`out.append((_st, _sv))`). Two programs:

    add3(*args)  with args = [1, 2, 3]            elements are literals
    add3(*args)  with args = [n, n + 1, n + 2]    elements are taken from variables

Check (no self-hosted binary needed): `python3 fire.py run <prog>` must print exactly what
`python3 <prog-with-main()-call>` prints, and exit 0. The Mojo files do not call `main()`
themselves, so the CPython copy gets a trailing `main()` call.

It covers no other arm: no list-literal spread (part2-part2), no tuple-slot spread
(part2-part3), no `**` (part2-part4).

Run under `python3 tools/memslot.py --gb 8 --label x --`.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import run_captured  # noqa: E402
RUN_INTERP_CPU_S = 20  # `fire.py run` interpreter child: ~100x its measured ~0.2 s CPU (exec_budget precedent)
PY = sys.executable

ADD3 = 'def add3(a, b, c):\n    return a + 10 * b + 100 * c\n\n'

SHAPES = {
    'part2_1_list_var_literals': ADD3
    + 'def main():\n    args = [1, 2, 3]\n    print(add3(*args))\n',
    'part2_1_list_var_from_variables': ADD3
    + 'def main():\n    n = 4\n    args = [n, n + 1, n + 2]\n    print(add3(*args))\n',
}


def reference_check(work: str) -> list:
    """Return failure messages; an empty list means every shape agrees with CPython."""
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
        if ref.returncode != 0:
            failures.append('%s: CPython oracle exited %d\n%s'
                            % (name, ref.returncode, ref.stderr[-1500:]))
        elif mine.returncode != 0:
            failures.append('%s: fire.py run exited %d\n%s'
                            % (name, mine.returncode, mine.stderr[-1500:]))
        elif mine.stdout != ref.stdout:
            failures.append('%s: fire.py run stdout %r != CPython %r'
                            % (name, mine.stdout, ref.stdout))
    return failures


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        failures = reference_check(work)
    for msg in failures:
        print('FAIL: ' + msg)
    if failures:
        return 1
    print('OK: %d shapes agree with CPython (stdout and exit code)' % len(SHAPES))
    return 0


if __name__ == '__main__':
    sys.exit(main())
