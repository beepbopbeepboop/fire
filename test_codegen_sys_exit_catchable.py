"""Regression: sys.exit() must raise catchable SystemExit so except/finally run
(item 6 of bugs/CODEGEN_compiled_gaps_found_by_identity_work.md)."""
import sys, test_gimple_runner as R

CASES = {
    'sys_exit_caught': """\
import sys
try:
    sys.exit(3)
except SystemExit as e:
    print(e)
""",
    'sys_exit_finally': """\
import sys
try:
    try:
        sys.exit(4)
    finally:
        print('finally')
except SystemExit as e:
    print(e)
""",
    'sys_exit_caught_bare': """\
import sys
try:
    sys.exit()
except SystemExit:
    print('caught')
""",
    'sys_exit_caught_no_arg_code': """\
import sys
try:
    sys.exit()
except SystemExit as e:
    print(repr(str(e)))
""",
    'sys_exit_int_code': """\
import sys
try:
    sys.exit(7)
except SystemExit as e:
    print(e)
    print(type(e).__name__)
""",
}

def main():
    for name, src in CASES.items():
        R.test_gimple_matches_cpython(name, src, filename='x.py')
    print(f'\n{R._PASS} passed, {R._FAIL} failed')
    return 1 if (R._FAIL or R._TIMEOUT) else 0

if __name__ == '__main__':
    sys.exit(main())
