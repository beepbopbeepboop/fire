#!/usr/bin/env python3
"""Pin for the GATE run-budget conversion of test_selfhost.py's run sites
(a wall-clock run bound reads a loaded machine as a compiler failure).

`test_selfhost.py` has two child RUNS — `build_scratch_is_private_and_removed`
running each same-basename build's executable, and `run_produced_binary`
running the `print(1)` image it just linked — and each used to be a
`subprocess.run(..., timeout=RUN_TIMEOUT_S)` wall clock. A wall budget reads a
loaded machine as a compiler bug: those images execute in ~0.005 s of child CPU
(measured; record in the file's header), which no load can inflate, while the
2026-12-09 gate reported a 0.15 s run as `timed out after 120 seconds`. Both are
now `exec_budget.run_captured` (CPU-bounded, default `RUN_CPU_BUDGET_S`); the
compiles and `--dump-full` invocations keep `COMPILE_TIMEOUT_S`.

Three assertions, all structural (no build, no child process, ~0.05 s):

  * `exec_budget.py --check test_selfhost.py` exits 0 — the bug doc's Done-when;
  * no `timeout=` in the file is anything but a compile/link budget (the shared
    `exec_budget.wall_timeout_lines` walk, which also catches a literal);
  * every `subprocess.run` / `subprocess.Popen` call carries such a budget, and
    the two produced-executable runs are `run_captured` calls.

Run directly: `python3 test_selfhost_run_budget_pin.py`. It takes the subject
path as an optional argument so HEAD's copy can be fed to it to show the pin is
red before the fix:

    git show HEAD:test_selfhost.py > .tmp/head_test_selfhost.py
    python3 test_selfhost_run_budget_pin.py .tmp/head_test_selfhost.py   # fails
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import (NON_RUN_BUDGET_NAMES, check_files,  # noqa: E402
                         wall_timeout_lines)


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    subject = os.path.abspath(argv[0]) if argv else os.path.join(
        HERE, 'test_selfhost.py')
    with open(subject, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=subject)
    fails = []

    # 1. The bug doc's Done-when: no run-budget wall site left.
    rc = check_files([subject])
    if rc != 0:
        fails.append(f'exec_budget.py --check exits {rc} on {subject}')

    # 2. Broader than --check: ANY `timeout=` that is not a compile/link budget
    #    (including a bare literal) is a wall run bound.
    wall = wall_timeout_lines(tree)
    if wall:
        fails.append(f'line(s) {wall} pass a wall timeout= that is not a '
                     f'compile budget (names: {sorted(NON_RUN_BUDGET_NAMES)})')

    # 3. A `subprocess.run` with NO timeout at all is invisible to the walks
    #    above, so it is unbounded rather than wall-bounded; both of this
    #    file's direct subprocess calls are compiles and must say so.
    direct = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
              and ast.unparse(n.func) in ('subprocess.run', 'subprocess.Popen')]
    unbounded = [n.lineno for n in direct
                 if not any(k.arg == 'timeout' for k in n.keywords)]
    if unbounded:
        fails.append(f'line(s) {unbounded} spawn a child with no budget at '
                     f'all; a compile gets COMPILE_TIMEOUT_S and a run '
                     f'goes through run_captured')
    runs = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
            and ast.unparse(n.func) == 'run_captured']
    if len(runs) < 2:
        fails.append(f'only {len(runs)} run_captured call(s); the two '
                     f'produced-executable runs (build_scratch_is_private_'
                     f'and_removed, run_produced_binary) must stay CPU-bounded')

    if fails:
        for f in fails:
            print(f'FAIL  {os.path.basename(subject)}: {f}')
        print(f'FAIL  selfhost run budget: {len(fails)} failure(s)')
        return 1
    print(f'PASS  {os.path.basename(subject)}: both runs go through '
          f'run_captured (CPU-bounded); every direct subprocess call is a '
          f'compile with a compile budget')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
