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
print('PASS budget_regression_pin')
print('PASS budget_regression_pin part23-part4')
