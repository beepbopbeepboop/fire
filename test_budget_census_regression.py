#!/usr/bin/env python3
"""Pinning regression for bug:TEST_budget_census_disagrees_on_formal_link_accounting.
Before the fix (census 2 vs walk 4) this failed; after (census 4 vs 4) it passes.
Written 2026-10-27."""
import ast, os
HERE = os.path.dirname(os.path.abspath(__file__))

def test_formal_link_accounting_census_matches_walk():
    path = os.path.join(HERE, 'test_formal_link_accounting.py')
    tree = ast.parse(open(path).read(), filename=path)
    n = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for kw in node.keywords:
                if kw.arg == 'timeout' and isinstance(kw.value, ast.Constant) \
                        and isinstance(kw.value.value, int):
                    n += 1
    # Census row after fix: 4 (three compile-time 600s + one run 120s)
    assert n == 4, f'walk found {n} timeout literals, expected 4 (census 4)'


def test_wall_run_lines_flags_only_wall_run_budgets():
    """`exec_budget.wall_run_lines(path)` is the one shared per-file pin walk.

    A wall `timeout=` on a run is reported by line; a compile budget
    (`COMPILE_TIMEOUT_S`) is exempt, exactly as `wall_timeout_lines` exempts it.
    Before the helper existed every pin re-implemented open/parse/walk, so this
    fails at import until `wall_run_lines` lands."""
    import tempfile
    from exec_budget import wall_run_lines
    src = (
        "import subprocess\n"
        "subprocess.run(['x'], timeout=120)\n"
        "subprocess.run(['x'], timeout=COMPILE_TIMEOUT_S)\n"
        "subprocess.run(['x'], timeout=RUN_TIMEOUT_S)\n"
    )
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'pin_probe.py')
        with open(path, 'w') as f:
            f.write(src)
        assert wall_run_lines(path) == [2, 4], wall_run_lines(path)
