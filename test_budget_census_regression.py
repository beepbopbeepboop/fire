#!/usr/bin/env python3
"""Pinning regression for bug:TEST_budget_census_disagrees_on_formal_link_accounting.
Before the fix (census 2 vs walk 4) this failed; after (census 4 vs 4) it passes.
Written 2026-10-27."""
import ast, os
HERE = os.path.dirname(os.path.abspath(__file__))

def test_formal_link_accounting_census_matches_walk():
    """The subject's budget shape, read with the shared census walker.

    Stale since 002feda40 (2026-12-11): the run site moved to `run_captured`
    (no `timeout=` kwarg) and the three compile sites now spell their budget by
    name (`timeout=COMPILE_TIMEOUT_S`), so the int-literal count this test used
    to pin (4) is legitimately 0. The subject's budget shape is now: three
    `COMPILE_TIMEOUT_S` compile sites, zero run-budget sites, and no wall
    `timeout=` that is not exempt by name. Walks with `exempt=frozenset()` so
    every `timeout=` is seen, and matches the budget by name, the same rule
    `test_formal_link_accounting.py::test_every_run_is_cpu_bounded` and
    `exec_budget.py --census` apply.
    """
    import ast
    from exec_budget import RUN_BUDGET_NAMES, wall_timeout_sites
    path = os.path.join(HERE, 'test_formal_link_accounting.py')
    with open(path, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=path)
    sites = wall_timeout_sites(tree, exempt=frozenset())
    budgets = [budget.split('.')[-1] for _line, _call, budget in sites]
    runs = [s for s, b in zip(sites, budgets) if b in RUN_BUDGET_NAMES]
    compiles = [b for b in budgets if b == 'COMPILE_TIMEOUT_S']
    assert not runs, f'run-budget wall timeouts, expected none: {runs}'
    assert len(compiles) == len(budgets) == 3, (
        f'expected three COMPILE_TIMEOUT_S compile sites and nothing else, '
        f'walk found {sites}')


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


def test_interp_call_kwargs_printf_run_is_cpu_bounded():
    """The compiled-binary run in test_interp_call_kwargs_and_printf.py goes
    through `run_captured` (CPU-bounded), not a wall `timeout=RUN_TIMEOUT_S`.

    Regression for the gate exec-budget-check red: 314db5813 spelled the
    literals as `SWEEP_TIMEOUT_S`/`RUN_TIMEOUT_S`, which made the run site
    visible to `exec_budget.py --check-tree` and turned the gate job red.
    Before the conversion `wall_run_lines` reports line 128."""
    from exec_budget import wall_run_lines
    path = os.path.join(HERE, 'test_interp_call_kwargs_and_printf.py')
    assert wall_run_lines(path) == [], wall_run_lines(path)


def test_no_file_keeps_its_own_pin_walk():
    """Every per-file CPU-bound pin walks through `exec_budget.wall_run_lines`.

    The run-budget consolidation's acceptance check: no file but the helper
    itself may carry its own parse-and-walk for a CPU-bound pin -- each pin
    calls `wall_run_lines(__file__)` instead, so the open/parse cannot drift
    between pins. Before the conversion 45 test files kept their own copy of
    the walk; this lists them and fails. The sites-returning walk spelled
    with a file-local parse, then a name filter of its own, is the same
    duplication in the other shape, so it is the second half of the needle
    (part23 close-out, 2026-12-12)."""
    import checked_run
    # The needles are split so this file does not itself contain the
    # contiguous patterns (the acceptance grep would flag it): the halves
    # concatenate to the walks' call shapes.
    needles = ('wall_timeout_lines(' 'ast.parse',
               'wall_timeout_sites(' 'ast.parse')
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
                text = f.read()
            if any(needle in text for needle in needles):
                bad.append(rel)
    assert not bad, (
        f'{len(bad)} file(s) keep their own wall-timeout pin walk; convert '
        f'each to exec_budget.wall_run_lines(__file__): {sorted(bad)}')
