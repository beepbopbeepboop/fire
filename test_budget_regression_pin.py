#!/usr/bin/env python3
"""Pin for bug-test-stale-per-child-timeout-literal-3915: the budget census
must stay reconciled (no stale literals in adopted files, residue not growing)."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_suite import (test_no_stale_per_child_budget_is_left_as_a_literal,
                        STALE_PER_CHILD_BUDGETS, BUDGET_IS_THE_SUBJECT)
# The check is pure-python synthetic; run the census portion directly.
# If anyone reverts the exec_budget conversions this fails.
test_no_stale_per_child_budget_is_left_as_a_literal()

# GATE run-budget part7 and the formal-admitted / value-model / os-backing batch
# (8 run sites across these three files): the test_formal files converted to
# run_captured must stay free of wall-clock run budgets. Their census is
# `exec_budget --check`; before each conversion it exited 1 naming its run sites
# (part7: 14; the three-file batch: 8).
import subprocess
_HERE = os.path.dirname(os.path.abspath(__file__))
_PART7 = ['test_formal_globals.py', 'test_formal_libc_symbol.py',
          'test_formal_method_param_field.py', 'test_formal_module_attr.py',
          'test_formal_receiver_spelling.py', 'test_formal_specialization.py',
          'test_formal_specialized_method_call.py']
_PART23_PART5 = ['test_formal_admitted.py', 'test_formal_value_model.py',
                 'test_formal_os_backing.py']
_p = subprocess.run([sys.executable, os.path.join(_HERE, 'exec_budget.py'),
                     '--check', *_PART7, *_PART23_PART5], cwd=_HERE,
                    capture_output=True, text=True)
assert _p.returncode == 0, 'exec_budget --check regressed:\n' + _p.stdout + _p.stderr

# GATE run-budget part23-part3: the four regression pins converted to
# run_captured (CPU-bounded runs). Before the conversion their census exited 1
# naming all 8 run sites (2 per file, each `subprocess.run(timeout=RUN_TIMEOUT_S)`).
_PART23_3 = ['test_regress_codegen_async_with_untyped_manager_dispatch.py',
             'test_regress_codegen_contextlib_part3_attr_assign.py',
             'test_regress_codegen_contextlib_part5_p2_callable_local_call.py',
             'test_regress_codegen_coro_untyped_param_method_call.py']
_p = subprocess.run([sys.executable, os.path.join(_HERE, 'exec_budget.py'),
                     '--check', *_PART23_3], cwd=_HERE, capture_output=True, text=True)
assert _p.returncode == 0, 'exec_budget --check regressed:\n' + _p.stdout + _p.stderr

# GATE run-budget part23-part4: the four files below had their run sites
# converted to exec_budget.run_captured (a wall-clock RUN_TIMEOUT_S was the
# bound before). Their census is `exec_budget --check`; before the conversion
# it exited 1 naming 5 run sites.
_PART23_4 = ['test_regress_coroutine_field_list_pop.py',
             'test_codegen_contextlib_aexit_asyncgen.py',
             'test_gimple_class_import_cross_module.py',
             'test_gimple_module_global_pending_owner.py']
_q = subprocess.run([sys.executable, os.path.join(_HERE, 'exec_budget.py'),
                     '--check', *_PART23_4], cwd=_HERE, capture_output=True, text=True)
assert _q.returncode == 0, 'exec_budget --check regressed (part23-part4):\n' + _q.stdout + _q.stderr
# GATE run-budget part12-part2: test_async_void_return.py and
# test_async_with_lock_guard.py run their children through run_captured. The
# lock-guard run sits in the `_build_and_run` helper, whose budget arrived as a
# parameter named `timeout`, which `--check` cannot see by name. So the pin is
# the AST walk itself: a file may pass NO wall `timeout=` to any call except a
# compile or link budget (COMPILE_TIMEOUT_S et al.), whatever the value's name.
# Before the conversion this found the helper's `timeout=timeout` run and the
# `timeout=RUN_TIMEOUT_S` caller.
import exec_budget
_PART12_2 = ['test_async_void_return.py', 'test_async_with_lock_guard.py']
for _f in _PART12_2:
    _sites = exec_budget.wall_timeout_sites(exec_budget._parse_file(os.path.join(_HERE, _f)))
    assert not _sites, f'{_f} still bounds a run by a wall clock: {_sites}'
print('PASS budget_regression_pin part12-part2')

# GATE run-budget part23-part7: test_gimple_runner.py's eleven run sites go
# through exec_budget.run_captured (via `_run_bounded`). Its census is the same
# `--check`; before the conversion it exited 1 naming all 11 sites.
_PART23_P7 = ['test_gimple_runner.py']
_p = subprocess.run([sys.executable, os.path.join(_HERE, 'exec_budget.py'),
                     '--check', *_PART23_P7], cwd=_HERE, capture_output=True,
                    text=True)
assert _p.returncode == 0, 'exec_budget --check regressed:\n' + _p.stdout + _p.stderr

# ...and `_run_bounded` keeps the two kinds of kill apart: a CPU-budget kill is
# a wedge in the image and must stay a BudgetExceeded (a FAIL), while a wall
# backstop kill is machine load and must surface as TimeoutExpired (the file's
# TIMEOUT class). Swapping them would file a real wedge as infra noise.
from exec_budget import BudgetExceeded
import subprocess as _sp
from test_gimple_runner import _run_bounded
_spin = [sys.executable, '-c', 'while True: pass']
_sleep = [sys.executable, '-c', 'import time; time.sleep(30)']
try:
    _run_bounded(_spin, cpu_s=1)
except BudgetExceeded as _e:
    assert _e.kind == 'cpu', _e.kind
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

# A bounded-memory stress program is the ONE shape whose run is not
# milliseconds: the 10 s default applies to snippets, but two of them burn
# nearly that much CPU on the healthy path (measured on the merged tree,
# 2026-12-11, under the test's own MallocScribble=1: 8.9 s and 11.4 s --
# the second straddles the default, so the whole-file run killed it as a
# wedge). Each carries a cpu_s sized at 100x its measurement. This pin reads
# the call, not the program, so dropping the sizing (back to the default that
# fails the run) is caught here.
import ast as _ast
_SIZED = {}
for _node in _ast.walk(exec_budget._parse_file(
        os.path.join(_HERE, 'test_gimple_runner.py'))):
    if (isinstance(_node, _ast.Call) and isinstance(_node.func, _ast.Name)
            and _node.func.id == 'test_gimple_bounded_memory' and _node.args
            and isinstance(_node.args[0], _ast.Constant)):
        for _kw in _node.keywords:
            if _kw.arg == 'cpu_s':
                _SIZED[_node.args[0].value] = _ast.literal_eval(_kw.value)
for _name, _want in (
        ('gimple_solver_callee_summaries_iteration_sibling_loops', 900),
        ('gimple_char_scan_allocates_nothing_per_character', 1200)):
    assert _SIZED.get(_name) == _want, (
        f'{_name} lost its measured cpu_s={_want} (found {_SIZED.get(_name)!r})')

# GATE run-budget part8: test_gimple.py's 61 child RUNS go through run_captured
# (CPU-bounded); its compile sites keep COMPILE_TIMEOUT_S. Before the conversion
# `exec_budget.py --check test_gimple.py` exited 1 naming all 61 run sites.
_r = subprocess.run([sys.executable, os.path.join(_HERE, 'exec_budget.py'),
                     '--check', 'test_gimple.py'], cwd=_HERE, capture_output=True, text=True)
assert _r.returncode == 0, 'exec_budget --check test_gimple.py regressed:\n' + _r.stdout + _r.stderr
print('PASS budget_regression_pin')
print('PASS budget_regression_pin part23-part4')
print('PASS budget_regression_pin part23-part7')
print('PASS budget_regression_pin part8')
