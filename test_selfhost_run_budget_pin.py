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

Four assertions, all structural (no build, no child process, ~0.05 s):

  * `exec_budget.py --check test_selfhost.py` exits 0 — the bug doc's Done-when;
  * no `timeout=` in the file is anything but a compile/link budget (the shared
    `exec_budget.wall_timeout_lines` walk, which also catches a literal);
  * every direct `subprocess.run` / `subprocess.Popen` call carries
    `COMPILE_TIMEOUT_S` specifically (no budget at all is invisible to the
    walks above, and a run relabelled with a compile budget must not pass);
  * each of the two produced-executable runs is a `run_captured` call inside
    its own function (`build_scratch_is_private_and_removed`,
    `run_produced_binary`).

Run directly: `python3 test_selfhost_run_budget_pin.py`. It takes the subject
path as an optional argument so master's copy can be fed to it to show the pin
is red before the fix:

    git show master:test_selfhost.py > .tmp/master_test_selfhost.py
    python3 test_selfhost_run_budget_pin.py .tmp/master_test_selfhost.py  # fails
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
    #    above, so it is unbounded rather than wall-bounded; every direct
    #    subprocess call in this file is a compile (`--dump-full` or the gcc
    #    link) and must carry COMPILE_TIMEOUT_S specifically, so a run cannot
    #    be reintroduced under a compile budget's name.
    direct = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
              and ast.unparse(n.func) in ('subprocess.run', 'subprocess.Popen')]
    unbounded = [n.lineno for n in direct
                 if not any(k.arg == 'timeout' for k in n.keywords)]
    if unbounded:
        fails.append(f'line(s) {unbounded} spawn a child with no budget at '
                     f'all; a compile gets COMPILE_TIMEOUT_S and a run '
                     f'goes through run_captured')
    wrong_budget = [n.lineno for n in direct
                    if any(k.arg == 'timeout'
                           and ast.unparse(k.value) != 'COMPILE_TIMEOUT_S'
                           for k in n.keywords)]
    if wrong_budget:
        fails.append(f'line(s) {wrong_budget} pass a direct subprocess '
                     f'timeout that is not COMPILE_TIMEOUT_S; the compiles '
                     f'keep that budget and the runs go through run_captured')
    # 4. The two produced-executable runs stay in their own functions: a
    #    file-wide count would still pass if one run moved under a compile
    #    budget and an unrelated run_captured appeared elsewhere.
    for fname in ('build_scratch_is_private_and_removed',
                  'run_produced_binary'):
        fn = next((n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef) and n.name == fname),
                  None)
        if fn is None:
            fails.append(f'no function {fname} in {subject}')
            continue
        nruns = sum(1 for n in ast.walk(fn) if isinstance(n, ast.Call)
                    and ast.unparse(n.func) == 'run_captured')
        if nruns != 1:
            fails.append(f'{fname} holds {nruns} run_captured call(s), '
                         f'want exactly 1 for its produced-executable run')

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
