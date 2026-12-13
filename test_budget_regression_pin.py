#!/usr/bin/env python3
"""Pin for bug-test-stale-per-child-timeout-literal-3915: the budget census
must stay reconciled (no stale literals in adopted files, residue not growing).

The pin's exit status is the status of its checks. `test_suite.check()` does
not raise on a failed check: it prints FAIL and appends to
`test_suite.FAILURES`. So the census half reads that record, not the return
value of the check function, which is always None. A pin that ignored the
record printed PASS and exited 0 on a red census
(bug-test-budget-regression-pin-passes-ov, landed via
bug-land-test-budget-regression-pin-pass); `test_budget_regression_pin_selftest.py`
pins both halves against synthetic red/green censuses."""
import sys, os, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_suite
from test_suite import test_no_stale_per_child_budget_is_left_as_a_literal

# GATE run-budget part7 and the formal-admitted / value-model / os-backing batch
# (8 run sites across those three files): the test_formal files converted to
# run_captured must stay free of wall-clock run budgets. Their census is
# `exec_budget --check`; before each conversion it exited 1 naming its run sites
# (part7: 14; the three-file batch: 8).
_PART7 = ['test_formal_globals.py', 'test_formal_libc_symbol.py',
          'test_formal_method_param_field.py', 'test_formal_module_attr.py',
          'test_formal_receiver_spelling.py', 'test_formal_specialization.py',
          'test_formal_specialized_method_call.py']
_PART23_PART5 = ['test_formal_admitted.py', 'test_formal_value_model.py',
                 'test_formal_os_backing.py']

# GATE run-budget part23-part3: the four regression pins converted to
# run_captured (CPU-bounded runs). Before the conversion their census exited 1
# naming all 8 run sites (2 per file, each `subprocess.run(timeout=RUN_TIMEOUT_S)`).
_PART23_3 = ['test_regress_codegen_async_with_untyped_manager_dispatch.py',
             'test_regress_codegen_contextlib_part3_attr_assign.py',
             'test_regress_codegen_contextlib_part5_p2_callable_local_call.py',
             'test_regress_codegen_coro_untyped_param_method_call.py']

# GATE run-budget part23-part4: the four files below had their run sites
# converted to exec_budget.run_captured (a wall-clock RUN_TIMEOUT_S was the
# bound before). Their census is `exec_budget --check`; before the conversion
# it exited 1 naming 5 run sites.
_PART23_4 = ['test_regress_coroutine_field_list_pop.py',
             'test_codegen_contextlib_aexit_asyncgen.py',
             'test_gimple_class_import_cross_module.py',
             'test_gimple_module_global_pending_owner.py']

# GATE run-budget part12-part2: test_async_void_return.py and
# test_async_with_lock_guard.py run their children through run_captured. The
# lock-guard run sits in the `_build_and_run` helper, whose budget arrived as a
# parameter named `timeout`, which `--check` cannot see by name. So the pin is
# the AST walk itself: a file may pass NO wall `timeout=` to any call except a
# compile or link budget (COMPILE_TIMEOUT_S et al.), whatever the value's name.
# Before the conversion this found the helper's `timeout=timeout` run and the
# `timeout=RUN_TIMEOUT_S` caller.
_PART12_2 = ['test_async_void_return.py', 'test_async_with_lock_guard.py']

# GATE run-budget part23-part7: test_gimple_runner.py's eleven run sites go
# through exec_budget.run_captured (via `_run_bounded`). Its census is the same
# `--check`; before the conversion it exited 1 naming all 11 sites.
_PART23_P7 = ['test_gimple_runner.py']

# GATE run-budget part8: test_gimple.py's 61 child RUNS go through
# run_captured (CPU-bounded); its compile sites keep COMPILE_TIMEOUT_S. Before
# the conversion `exec_budget.py --check test_gimple.py` exited 1 naming all
# 61 run sites.
_PART8 = ['test_gimple.py']

# GATE run-budget part23-part9: the last batch, and the five files it holds are
# the ones a claimed lane had been sitting on. Five carried a wall-clock run
# budget (`timeout=RUN_TIMEOUT[_S]`, 31 sites: 7, 3, 3, 2 and 16); before the
# conversion `--check` exited 1 naming all 31. `tools/pydiff.py` is here too:
# its two sites were already converted by the pydiff-ratchet lane, and this pin
# is what keeps them converted. The sixth file of the batch is checked, not
# merely assumed, for exactly that reason.
_PART23_PART9 = ['test_formal_os.py', 'test_formal_optional.py',
                 'test_formal_time.py', 'test_formal_receiver_position.py',
                 'test_gimple_generator_runner.py', 'tools/pydiff.py']


def earned_status(budget_check):
    """Run one check and return the exit status it earns: 1 if it recorded any
    FAIL through `test_suite.check()`, else 0. It leaves what the check
    recorded in `test_suite.FAILURES`; it does not clear it."""
    before = len(test_suite.FAILURES)
    budget_check()
    return 1 if len(test_suite.FAILURES) > before else 0


def exec_budget_status(files, label=''):
    """`exec_budget --check` over `files`: 1 (with the census output printed)
    if it exits non-zero, else 0."""
    p = subprocess.run([sys.executable, os.path.join(HERE, 'exec_budget.py'),
                        '--check', *files], cwd=HERE,
                       capture_output=True, text=True)
    if p.returncode != 0:
        where = f' ({label})' if label else ''
        print(f'FAIL  exec_budget --check regressed{where}:\n' + p.stdout + p.stderr)
        return 1
    return 0


def _part12_2_status():
    import exec_budget
    status = 0
    for f in _PART12_2:
        sites = exec_budget.wall_timeout_sites(
            exec_budget._parse_file(os.path.join(HERE, f)))
        if sites:
            print(f'FAIL  {f} still bounds a run by a wall clock: {sites}')
            status = 1
    if not status:
        print('PASS budget_regression_pin part12-part2')
    return status


def _named_timeout_param_status():
    # The named-timeout-parameter census bug: a CPython
    # reference run threaded through a helper as `timeout=<parameter>` was
    # invisible to `--census --run-budget` / `--check`, which classified a
    # site only by its budget NAME (`RUN_TIMEOUT_S` et al.). The parameter
    # carries no category, so the classifier now also counts a
    # `timeout=<enclosing-function-parameter>` on a call whose argv starts
    # with `sys.executable` -- the shape of a CPython run of a test program.
    # Resolving the parameter's default instead would re-blind the exact
    # site that was found (`timeout=COMPILE_TIMEOUT_S` spent on a CPython
    # run), so case 2 pins that the default does not decide it.
    # The negative controls are the shapes that must NOT be newly flagged:
    # a gcc compile threaded the same way (the argv is the compiler, not
    # Python), a compiler invoked through Python under its named compile
    # budget, a wait with no argv at all, and a module-constant budget on a
    # compiler child (`tools/pydiff.py`'s ONE_TIMEOUT_S) -- only a PARAMETER
    # is indeterminate; a named constant is a budget spelled at the site.
    import ast
    import exec_budget
    cases = [
        ('param on a sys.executable run',
         'import subprocess, sys\n'
         'def run_it(ep, timeout):\n'
         '    return subprocess.run([sys.executable, ep], timeout=timeout)\n',
         ['timeout']),
        ('param defaulting to a compile budget, still a run',
         'import subprocess, sys\n'
         'def run_it(ep, timeout=COMPILE_TIMEOUT_S):\n'
         '    return subprocess.run([sys.executable, ep], timeout=timeout)\n',
         ['timeout']),
        ('param on a tuple-argv sys.executable run',
         'import subprocess, sys\n'
         'def run_it(ep, timeout):\n'
         '    return subprocess.run((sys.executable, ep), timeout=timeout)\n',
         ['timeout']),
        ('param of a lambda on a sys.executable run',
         'import subprocess, sys\n'
         'run_it = lambda ep, timeout: subprocess.run(\n'
         '    [sys.executable, ep], timeout=timeout)\n',
         ['timeout']),
        ('param on a gcc compile',
         'import subprocess\n'
         'def build(timeout):\n'
         '    return subprocess.run([find_gcc(), "-fgimple"], timeout=timeout)\n',
         []),
        ('named compile budget on a python-invoked compiler',
         'import subprocess, sys\n'
         'subprocess.run([sys.executable, FIRE], timeout=BUILD_TIMEOUT)\n',
         []),
        ('named run budget still counts',
         'import subprocess\n'
         'subprocess.run([exe], timeout=RUN_TIMEOUT_S)\n',
         ['RUN_TIMEOUT_S']),
        ('param on a wait with no argv',
         'def wait(lock, timeout):\n'
         '    return lock.acquire(timeout=timeout)\n',
         []),
        ('module-constant budget on a sys.executable compiler child',
         'import subprocess, sys\n'
         'def run_child(path):\n'
         '    return subprocess.run([sys.executable, path],\n'
         '                          timeout=ONE_TIMEOUT_S)\n',
         []),
    ]
    status = 0
    for label, source, want in cases:
        got = [budget for _line, _call, budget
               in exec_budget.run_budget_sites(ast.parse(source))]
        if got != want:
            print(f'FAIL  named-timeout-param [{label}]: '
                  f'run_budget_sites budgets {got!r}, want {want!r}')
            status = 1
    if not status:
        print('PASS budget_regression_pin named-timeout-param')
    return status


def _run_bounded_status():
    # ...and `_run_bounded` keeps the two kinds of kill apart: a CPU-budget
    # kill is a wedge in the image and must stay a BudgetExceeded (a FAIL),
    # while a wall backstop kill is machine load and must surface as
    # TimeoutExpired (the file's TIMEOUT class). Swapping them would file a
    # real wedge as infra noise.
    from exec_budget import BudgetExceeded
    import subprocess as _sp
    from test_gimple_runner import _run_bounded
    try:
        _spin = [sys.executable, '-c', 'while True: pass']
        _sleep = [sys.executable, '-c', 'import time; time.sleep(30)']
        try:
            _run_bounded(_spin, cpu_s=1)
        except BudgetExceeded as e:
            assert e.kind == 'cpu', e.kind
        else:
            raise AssertionError('a spinning child was not CPU-killed')
        try:
            _run_bounded(_sleep, cpu_s=1, wall_s=0.5)
        except _sp.TimeoutExpired:
            pass
        else:
            raise AssertionError('a sleeping child was not wall-killed as a TIMEOUT')
        _ok = _run_bounded([sys.executable, '-c', 'print(7)'], text=False)
        assert _ok.returncode == 0 and _ok.stdout == b'7\n', _ok
    except AssertionError as e:
        print(f'FAIL  _run_bounded kill kinds regressed: {e}')
        return 1
    return 0


def _sized_status():
    # A bounded-memory stress program is the ONE shape whose run is not
    # milliseconds: the 10 s default applies to snippets, but two of them burn
    # nearly that much CPU on the healthy path (measured on the merged tree,
    # 2026-12-11, under the test's own MallocScribble=1: 8.9 s and 11.4 s --
    # the second straddles the default, so the whole-file run killed it as a
    # wedge). Each carries a cpu_s sized at 100x its measurement. This pin
    # reads the call, not the program, so dropping the sizing (back to the
    # default that fails the run) is caught here.
    import ast
    import exec_budget
    sized = {}
    for node in ast.walk(exec_budget._parse_file(
            os.path.join(HERE, 'test_gimple_runner.py'))):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id == 'test_gimple_bounded_memory' and node.args
                and isinstance(node.args[0], ast.Constant)):
            for kw in node.keywords:
                if kw.arg == 'cpu_s':
                    sized[node.args[0].value] = ast.literal_eval(kw.value)
    status = 0
    for name, want in (
            ('gimple_solver_callee_summaries_iteration_sibling_loops', 900),
            ('gimple_char_scan_allocates_nothing_per_character', 1200)):
        if sized.get(name) != want:
            print(f'FAIL  {name} lost its measured cpu_s={want} '
                  f'(found {sized.get(name)!r})')
            status = 1
    return status


def main(budget_check=test_no_stale_per_child_budget_is_left_as_a_literal,
         check_exec_budget=True):
    status = earned_status(budget_check)
    if check_exec_budget:
        status |= exec_budget_status(_PART7 + _PART23_PART5)
        status |= exec_budget_status(_PART23_3)
        status |= exec_budget_status(_PART23_4, 'part23-part4')
        status |= _part12_2_status()
        status |= _named_timeout_param_status()
        status |= _run_bounded_status()
        status |= _sized_status()
        status |= exec_budget_status(_PART23_P7)
        status |= exec_budget_status(_PART8, 'test_gimple.py')
        status |= exec_budget_status(_PART23_PART9, 'part23-part9')
    if status:
        print('FAIL budget_regression_pin')
        return 1
    print('PASS budget_regression_pin')
    print('PASS budget_regression_pin part23-part4')
    print('PASS budget_regression_pin part23-part7')
    print('PASS budget_regression_pin part23-part9')
    print('PASS budget_regression_pin part8')
    return 0


if __name__ == '__main__':
    sys.exit(main())
