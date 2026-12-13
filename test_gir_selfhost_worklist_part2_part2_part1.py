"""GIR self-host worklist part 2 part 2 part 1: `print(*[1, 2, 3])` must not lower to a list repr.

`print(*[1, 2, 3])` is the one list-literal spread shape whose REFERENCE output already
disagrees with the compiled path's dump. CPython prints `1 2 3`. The reference interpreter
(`python3 fire.py run`) prints `1 2 3` too. But `fire.py --dump-full` lowers the call by
building a MojoList of the three elements and printing it with `mojo_repr_list_ints`, which
writes `[1, 2, 3]`. The self-hosted binary emits the same lowering, because it compiles the
same `mojo/backend_gimple/emit_calls.py`.

Check (cheap, no binary, a few seconds): dump the one-line program and assert that the emitted
C never calls `mojo_repr_list_ints`. A list repr is the wrong lowering for a starred argument:
the spread must become three separate prints, separated by a space, as CPython does.

Run: `python3 test_gir_selfhost_worklist_part2_part2_part1.py`
Exit 0 means the lowering has no list repr. The check FAILS (not skips) while the bug stands.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
PY = sys.executable

SRC = 'def main():\n    print(*[1, 2, 3])\n'


def dump_text(work: str) -> str:
    mojo = os.path.join(work, 'print_spread.mojo')
    with open(mojo, 'w') as f:
        f.write(SRC)
    # `--dump-full` writes `<basename>.ci` into the current directory, so run it in `work`.
    p = subprocess.run([PY, os.path.join(HERE, 'fire.py'), '--dump-full', mojo],
                       cwd=work, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    if p.returncode != 0:
        raise SystemExit('FAIL: fire.py --dump-full exited %d\n%s' % (p.returncode, p.stderr[-1500:]))
    with open(os.path.join(work, 'print_spread.ci')) as f:
        return f.read()


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        text = dump_text(work)
    if 'mojo_repr_list_ints' in text:
        print('FAIL: print(*[1, 2, 3]) lowers to a list repr (mojo_repr_list_ints), '
              'which prints "[1, 2, 3]"; CPython prints "1 2 3"')
        return 1
    print('PASS: print(*[1, 2, 3]) lowers without a list repr')
    return 0


if __name__ == '__main__':
    sys.exit(main())
