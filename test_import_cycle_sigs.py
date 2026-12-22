#!/usr/bin/env python3
"""An import-cycle back-edge gets the solver's return type (bugs/focus/GIR_type_solver.md, S1).

`main` imports `a`, `a` imports `b` at the top, and `b` calls `a`'s functions
through the module attribute. Compiled in order, `b` is generated inside `a`'s
import step, before `a`'s own return-type passes have run: an importer reading a
definer that is still in progress. Before the solver's early decision this was
`conflicting types` in gcc, and the binary was wrong or did not build.

Case 1 (`sigs`): checks the binary prints what `python3 main.py` prints, and the
solver's ledger (FIRE_TSOLVE_LEDGER) has an `early` decision for `a.make` and
`a.name_of` with no `conflict` and no `undecided` line.

Case 2 (`spread`): the definer returns a value reached through a call with a `*`
spread (`pick(*xs)`). A spread is not an argument of its own (2.3 `*args`/`**kw`
ignored); flowing it as one put its CONTAINER type into a parameter, so the
solver answered `list[int]` for a function returning `int`, froze that as the
definition's return ctype, and the caller read an `int64_t` word as a
`MojoList *` — SIGSEGV inside `_mojo_repr_list`. Checks the output matches
python and that no early decision names a container pointer for `a.call_it`.

Case 3 (`voidfreeze`): the definer returns `x // y if y else None` and is called
through a spread, so no call-site evidence reaches `x`/`y`: their join term
evaluated `bot`, and the `join` with the `None` arm absorbed it (bot is the
identity), answering `none` -> `void` for a function that returns a number. The
back-edge froze that `void` (`conflict` in the ledger), the definition was emitted
returning nothing and the caller read a zero word: the compiled program printed
`0` where python prints `3`. The solver now WAITS on an unknown join operand and
declines (no answer), so the measured `int64_t` stands. Checks the output matches
python, and that no ledger line conflicts and none freezes `void` for `a.op_div`.

Case 4 (`sorter`): a definer whose `none` answer is CORRECT at the source level
(`return items.sort()`) but whose C spelling the backend decides itself — for an
explicit-value `return` it measures the boxed word, not `void` (measured in
`test_tsolve.py`'s `NoneReturnShapes`). The back-edge froze `void` and the
definition's own measurement said `int64_t`, which the ledger reported as a
`conflict` and the binary ran as a zero word. A solved `none` whose return sites
do not decide between `void` and the word is now not claimed at all
(`Solution.ret_ctype`), so the measurement stands and no `void` is frozen. Checks
the ledger has no `conflict`/`weak`/`shadow` line and no `early a.sorter`; the
program's OUTPUT is not compared because `str(...)` of a word-returning `None`
still prints `0` where python prints `None` — the None-boxing bug (a different
bug, with the solver making no decision — the same program without the cycle
prints the same wrong output; its literal positions are fixed and pinned by
`test_gimple_none_literal_unboxed_positions.py`).

Run directly: python3 test_import_cycle_sigs.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

SIGS_FILES = {
    'main.py': 'import a\nprint(a.run())\n',
    'a.py': ('import b\n'
             'def make(n):\n    return [n, n + 1]\n'
             'def name_of(x):\n    if x:\n        return "yes"\n    return None\n'
             'def label(x) -> str:\n    return "L" + str(x)\n'
             'def pair(n) -> tuple[str, str]:\n    return (str(n), "x")\n'
             'def run():\n    return b.use()\n'),
    'b.py': ('import a\n'
             'def use():\n    xs = a.make(3)\n    p = a.pair(2)\n'
             '    return str(len(xs)) + " " + a.name_of(1) + " " + a.label(4) + " " + p[0]\n'),
}

SPREAD_FILES = {
    'main.py': 'import a\nprint(a.run())\n',
    'a.py': ('import b\n'
             'def pick(first, second):\n    return first\n'
             'def call_it():\n    xs = [1, 2]\n    return pick(*xs)\n'
             'def run():\n    return str(b.use())\n'),
    'b.py': ('import a\n'
             'def use():\n    return a.call_it()\n'),
}

VOID_FILES = {
    'main.py': 'import a\nprint(a.run())\n',
    'a.py': ('import b\n'
             'def op_div(x, y):\n    return x // y if y else None\n'
             'def run():\n    return b.use()\n'),
    'b.py': ('import a\n'
             'def use():\n    xs = [7, 2]\n    return a.op_div(*xs)\n'),
}

SORTER_FILES = {
    'main.py': 'import a\nprint(a.run())\n',
    'a.py': ('import b\n'
             'def sorter(items):\n    return items.sort()\n'
             'def run():\n    return str(b.use([1, 2]))\n'),
    'b.py': ('import a\n'
             'def use(items):\n    return a.sorter(items)\n'),
}

PY = sys.executable


def _run_case(name: str, files: dict, early: list, no_bad_lines: bool,
              no_lines: tuple = (), check_output: bool = True):
    """Build one cycle case and check it. Returns a list of failure strings.
    `no_lines` lists ledger-line prefixes that must not appear (a decision the
    case proves unsafe for this program, e.g. a frozen `void`). `check_output`
    is False for a case whose remaining output difference belongs to another bug
    doc (the ledger assertions are the regression)."""
    failures = []
    with tempfile.TemporaryDirectory() as d:
        for fname in files:
            with open(os.path.join(d, fname), 'w') as f:
                f.write(files[fname])
        expected = subprocess.run([PY, 'main.py'], cwd=d, capture_output=True, text=True)
        ledger = os.path.join(d, 'ledger.txt')
        env = dict(os.environ, FIRE_TSOLVE_LEDGER=ledger)
        build = subprocess.run([PY, os.path.join(HERE, 'fire.py'), 'build', '-o', 'prog', 'main.py'],
                               cwd=d, capture_output=True, text=True, env=env)
        if build.returncode != 0:
            failures.append(name + ': build failed: ' + build.stderr[-800:])
        else:
            got = subprocess.run(os.path.join(d, 'prog'), capture_output=True, text=True)
            if check_output and got.stdout != expected.stdout:
                failures.append(name + ': output %r, python gives %r'
                                % (got.stdout, expected.stdout))
            if got.returncode != 0:
                failures.append(name + ': program exited %d (python exits 0)'
                                % got.returncode)
        lines = []
        if os.path.exists(ledger):
            with open(ledger) as f:
                lines = f.read().splitlines()
        # Annotated definers are decided by the backend's own routine (4.4).
        for want in early:
            if not any(ln.startswith(want) for ln in lines):
                failures.append(name + ': ledger has no `%s` line: %r' % (want.strip(), lines))
        if no_bad_lines:
            for bad in ('conflict', 'weak', 'undecided'):
                hits = [ln for ln in lines if ln.startswith(bad)]
                if hits:
                    failures.append(name + ': ledger has `%s` lines: %r' % (bad, hits))
        for bad in no_lines:
            hits = [ln for ln in lines if ln.startswith(bad)]
            if hits:
                failures.append(name + ': ledger has a forbidden `%s` line: %r' % (bad, hits))
        # The spread bug's shape: a frozen early decision that says the definer
        # returns a CONTAINER, which can only have come from the spread's
        # container term landing in a parameter.
        for ln in lines:
            if ln.startswith('early a.call_it '):
                for word in ('MojoList *', 'MojoDict *', 'MojoSet *'):
                    if word in ln:
                        failures.append(name + ': a spread froze a container return: %r' % ln)
    return failures


def main() -> int:
    failures = _run_case('sigs', SIGS_FILES,
                         ('early a.make ', 'early a.name_of ', 'early a.label ',
                          'early a.pair '), True)
    failures += _run_case('spread', SPREAD_FILES, (), False)
    failures += _run_case('voidfreeze', VOID_FILES, (), False,
                          no_lines=('conflict', 'weak', 'early a.op_div void'))
    failures += _run_case('sorter', SORTER_FILES, (), False,
                          no_lines=('conflict', 'weak', 'shadow', 'early a.sorter '),
                          check_output=False)
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS import-cycle back-edge: output matches python, early decisions made, '
              'no conflicts, a spread contributes no positional type, an unknown join '
              'freezes no void, and a decided `none` freezes no void')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
