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


def test_wall_run_lines_honours_a_wider_exempt_set():
    """`wall_run_lines(path, exempt=...)` widens the exempt set for one pin.

    A file that declares its own wall budgets (test_formal_sweep.py's two
    SIGTERM waits, `SIGTERM_DRAIN_S` / `SIGTERM_REAP_S`) exempts them on top
    of the compile/link names instead of keeping its own open/parse walk.
    Before the `exempt` parameter existed this failed with a TypeError."""
    import tempfile
    from exec_budget import wall_run_lines
    src = (
        "child.communicate(timeout=120)\n"
        "child.communicate(timeout=SIGTERM_DRAIN_S)\n"
        "subprocess.run(['x'], timeout=RUN_TIMEOUT_S)\n"
    )
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, 'pin_probe.py')
        with open(path, 'w') as f:
            f.write(src)
        assert wall_run_lines(path) == [1, 2, 3], wall_run_lines(path)
        wider = wall_run_lines(path, exempt={'SIGTERM_DRAIN_S'})
        assert wider == [1, 3], wider


def test_no_file_keeps_its_own_pin_walk():
    """Every per-file CPU-bound pin walks through `exec_budget.wall_run_lines`.

    The run-budget consolidation's acceptance check: no file but the helper
    itself may carry its own parse-and-walk for a CPU-bound pin -- each pin
    calls `wall_run_lines(__file__)` instead, so the open/parse cannot drift
    between pins. Before the conversion 45 test files kept their own copy of
    the walk; this lists them and fails."""
    import checked_run
    # The needle is split so this file does not itself contain the contiguous
    # pattern (the acceptance grep would flag it): the halves concatenate to
    # the walk's call shape.
    needle = 'wall_timeout_lines(' 'ast.parse'
    bad = []
    for dirpath, dirnames, filenames in os.walk(HERE):
        dirnames[:] = [d for d in dirnames
                       if not checked_run.is_derived_dir(d)]
        for name in filenames:
            if not name.endswith('.py'):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, HERE)
            if rel == 'exec_budget.py':
                continue
            with open(path, encoding='utf-8', errors='replace') as f:
                if needle in f.read():
                    bad.append(rel)
    assert not bad, (
        f'{len(bad)} file(s) keep their own wall-timeout pin walk; convert '
        f'each to exec_budget.wall_run_lines(__file__): {sorted(bad)}')
