"""GIR self-host worklist part 2 part 2 part 2: the two `add3(*[...])` spread shapes lower to 3 args.

The list-literal spread arm (`emit_calls.py`, the `isinstance(..., ListExpr)` branch) expands
each element into its own argument pair. Two call shapes exercise it:

    add3(*[1], *[2, 3])          two literal spreads in one call (3 pairs, 2 source arguments)
    add3(*[n, n + 1, n + 2])     elements taken from variables (3 pairs, 1 source argument)

The reference dump (`fire.py --dump-full`, no binary needed) already emits a call to `add3`
with three arguments for each shape, and the reference run matches CPython. This check pins
both halves — the three-argument dump call and `fire.py run` stdout equal to CPython's on the
same text (321 / 654) — so a regression in the reference lowering is caught in the fast tier.
The run half mirrors `reference_check` in `test_gir_selfhost_worklist_part2_part2.py` (the
parent part's test): the Mojo files do not call `main()` themselves, so the CPython copy gets
a trailing `main()` call.

What it does NOT show: whether the SELF-HOSTED binary emits the same calls. That needs a
binary built by `tools/selfhost_probe.py build`, and it is the integrator's job. The
binary verdict goes into the doc's Status, not into this test.

Run: `python3 test_gir_selfhost_worklist_part2_part2_part2.py`. Exit 0 means both dumps pass.
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
PY = sys.executable

ADD3 = 'def add3(a, b, c):\n    return a + 10 * b + 100 * c\n\n'

SHAPES = {
    'two_literal_spreads': ADD3 + 'def main():\n    print(add3(*[1], *[2, 3]))\n',
    'variable_elements': ADD3 + 'def main():\n    n = 4\n    print(add3(*[n, n + 1, n + 2]))\n',
}

# A call to the lifted `add3` in the dump: `_tN = add3_<hash> (a, b, c);`. The `=` before the
# name is what separates a call from the prototype (`int64_t add3_<hash> (int64_t, ...);`).
CALL_RE = re.compile(r'=\s*add3_[0-9a-f]+\s*\(([^()]*)\)\s*;')


def dump_text(work: str, name: str, src: str) -> str:
    mojo = os.path.join(work, name + '.mojo')
    with open(mojo, 'w') as f:
        f.write(src)
    # `--dump-full` writes `<basename>.ci` into the current directory, so run it in `work`.
    p = subprocess.run([PY, os.path.join(HERE, 'fire.py'), '--dump-full', mojo],
                       cwd=work, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    if p.returncode != 0:
        raise SystemExit('FAIL: fire.py --dump-full %s exited %d\n%s'
                         % (name, p.returncode, p.stderr[-1500:]))
    with open(os.path.join(work, name + '.ci')) as f:
        return f.read()


def run_check(work: str, name: str, src: str) -> list:
    """`fire.py run` on the shape must print what CPython prints on the same text."""
    mojo = os.path.join(work, name + '.mojo')
    py = os.path.join(work, name + '_cpython.py')
    with open(py, 'w') as f:
        f.write(src + '\nmain()\n')
    mine = subprocess.run([PY, os.path.join(HERE, 'fire.py'), 'run', mojo],
                          cwd=work, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    ref = subprocess.run([PY, py], cwd=work, capture_output=True, text=True,
                         timeout=COMPILE_TIMEOUT_S)
    if mine.returncode != 0:
        return ['%s: fire.py run exited %d\n%s' % (name, mine.returncode, mine.stderr[-1500:])]
    if mine.stdout != ref.stdout or ref.returncode != 0:
        return ['%s: fire.py run stdout %r != CPython %r (cpython exit %d)'
                % (name, mine.stdout, ref.stdout, ref.returncode)]
    return []


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    failures = []
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        for name, src in SHAPES.items():
            text = dump_text(work, name, src)
            calls = [c for c in CALL_RE.findall(text) if c.count(',') == 2]
            if not calls:
                failures.append('%s: no add3 call with 3 arguments in the reference dump' % name)
            failures += run_check(work, name, src)
    if failures:
        print('FAIL:\n' + '\n'.join(failures))
        return 1
    print('PASS: reference dump calls add3 with 3 arguments and fire.py run matches '
          'CPython for %d shapes' % len(SHAPES))
    return 0


if __name__ == '__main__':
    sys.exit(main())
