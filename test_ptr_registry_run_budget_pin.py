#!/usr/bin/env python3
"""Pin for the `ptrreg` gate red of 2027-01-01 (gate at `3b5057b708`).

`test_ptr_registry.py` runs every harness group through
`exec_budget.run_captured`, and both of its run sites inherited the global
`RUN_CPU_BUDGET_S` (10 s) without that constant ever being measured against
this file. The default is calibrated for `test_runner.py`, whose cases execute
in 0.01-0.15 s, so 10 s is ~100x its slowest; but this harness's slowest group
(`dict_int_keys`, clang -O1 ASan) measures 3.74 s of CPU, leaving only ~2.7x
headroom. Under the gate's 17 concurrent jobs that child's CPU time crossed 10 s
and `RLIMIT_CPU` sent SIGXCPU, which `exec_budget` reports as

    BudgetExceeded: harness_dict_int_keys_clangO13 burned 10s of CPU

while the same file passes 40/40 alone. `test_ptr_registry.py` now defines its
own `RUN_CPU_S` (400 s, ~100x the measured worst case, matching the convention
stated in `test_regression_socket_request_for_member.py`,
`test_analyzer_build.py` and `test_formal_globals.py` — each of which also says
the global constant is not raised).

Three assertions, all structural (no build, no child process, ~0.02 s):

  * the file defines `RUN_CPU_S` and it is at least 25x the measured worst-case
    group (3.74 s) — the margin that makes a loaded machine unable to reach it,
    and the reason the default was wrong here rather than merely unlucky;
  * every `run_captured` call in the file passes `cpu_s=RUN_CPU_S` explicitly,
    so a new run site cannot silently arrive on the 10 s default;
  * the global `RUN_CPU_BUDGET_S` is NOT what the file uses — raising the global
    instead would hand every other file in the tree a budget calibrated for a
    workload it does not have.

Run directly: `python3 test_ptr_registry_run_budget_pin.py`. It takes the
subject path as an optional argument so master's copy can be fed to it to show
the pin is red before the fix:

    git show master:test_ptr_registry.py > .tmp/master_test_ptr_registry.py
    python3 test_ptr_registry_run_budget_pin.py .tmp/master_test_ptr_registry.py
"""
import ast
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# The measured worst case per group in test_ptr_registry.py, worst of the three
# variants (CPU seconds, RUSAGE_CHILDREN deltas, 2027-01-01): dict_int_keys
# clang -O1 ASan 3.74 s, gcc -O0 2.02 s, gcc -O2 1.26 s; every other group
# <= 0.30 s. Recorded here so the margin below is checkable against a fact
# rather than against the file's own comment.
MEASURED_WORST_GROUP_CPU_S = 3.74

# The margin this tree states for a per-file run budget (~100x the healthy worst
# case). The pin asks for a quarter of that: enough that a regression back to a
# hand-tuned-but-thin number is caught, without pinning the exact constant.
MIN_MARGIN = 25


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    subject = os.path.abspath(argv[0]) if argv else os.path.join(
        HERE, 'test_ptr_registry.py')
    with open(subject, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=subject)
    fails = []

    # 1. The file owns a budget, and it is wide enough that load cannot reach a
    #    healthy group. A constant that exists but is still thin is the bug.
    run_cpu_s = None
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == 'RUN_CPU_S':
                if isinstance(node.value, ast.Constant) and \
                        isinstance(node.value.value, (int, float)):
                    run_cpu_s = node.value.value
    if run_cpu_s is None:
        fails.append('no numeric RUN_CPU_S constant: the harness runs would '
                     'inherit the global RUN_CPU_BUDGET_S (10 s), which leaves '
                     f'only ~2.7x headroom over the measured {MEASURED_WORST_GROUP_CPU_S} s '
                     'worst-case group')
    elif run_cpu_s < MIN_MARGIN * MEASURED_WORST_GROUP_CPU_S:
        fails.append(f'RUN_CPU_S = {run_cpu_s:g} is under {MIN_MARGIN}x the '
                     f'measured worst-case group ({MEASURED_WORST_GROUP_CPU_S} s); '
                     'a loaded machine can reach a thin bound')

    # 2. Every run site states its budget. A run_captured with no cpu_s is the
    #    exact regression: invisible to a walk for wall `timeout=` sites, which
    #    is how this arrived.
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and ast.unparse(n.func) == 'run_captured']
    if not calls:
        fails.append('no run_captured call found — the walk is not looking at '
                     'the runs this pin is about')
    unbounded = [n.lineno for n in calls
                 if not any(k.arg == 'cpu_s' for k in n.keywords)]
    if unbounded:
        fails.append(f'line(s) {unbounded} call run_captured with no cpu_s, so '
                     'they inherit the 10 s global default')
    wrong = [n.lineno for n in calls
             if any(k.arg == 'cpu_s'
                    and ast.unparse(k.value) != 'RUN_CPU_S'
                    for k in n.keywords)]
    if wrong:
        fails.append(f'line(s) {wrong} pass a cpu_s that is not RUN_CPU_S; the '
                     'file\'s measured budget is the one its groups need')

    # 3. The global is not the mechanism. Raising RUN_CPU_BUDGET_S would give
    #    every other file a budget calibrated for a workload it does not have.
    imported = {a.name for n in tree.body if isinstance(n, ast.ImportFrom)
                if n.module == 'exec_budget' for a in n.names}
    if 'RUN_CPU_BUDGET_S' in imported:
        fails.append('the file imports RUN_CPU_BUDGET_S: the per-file budget '
                     'must not be the global one')

    if fails:
        for f in fails:
            print(f'FAIL  {os.path.basename(subject)}: {f}')
        print(f'FAIL  ptrreg run budget: {len(fails)} failure(s)')
        return 1
    print(f'PASS  {os.path.basename(subject)}: every harness run is bounded by '
          f'this file\'s own RUN_CPU_S ({run_cpu_s:g} s, '
          f'>= {MIN_MARGIN}x the measured {MEASURED_WORST_GROUP_CPU_S} s '
          'worst-case group), not the global 10 s default')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
