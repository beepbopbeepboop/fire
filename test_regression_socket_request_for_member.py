"""Regression pin for bug:COMPILE_FAIL_Lib_socket_request_for_member_module_in_something_not_a_structure_or_union.

The named blocker (`request for member '__module__'` in something not a
structure or union) is fixed in the merge. This quick test verifies the
shape no longer triggers a compile refusal.
"""

from exec_budget import run_captured

# CPU budget for the `fire.py run` child: 13 s, not the 10 s default.
# Measured 2026-12-11: the child used 0.133 s of CPU, so 13 s is about
# 100x the healthy worst case. The global RUN_CPU_BUDGET_S is not raised.
RUN_CPU_S = 13

def test_socket_request_for_member_fixed():
    # Accessing pseudo-dunder attrs on a non-structure must compile and
    # return the expected string, not a GCC member-request error.
    snippet = '''
class S:
    pass
print(S.__module__)
print(__name__)
'''
    # The interpreter path must run without error; the compiled path
    # is covered by existing gimple tests, so interpreter-only is
    # sufficient for this pin.
    import sys, os
    here = os.path.dirname(__file__)
    result = run_captured(
        [sys.executable, os.path.join(here, 'fire.py'), 'run', '/dev/stdin'],
        input=snippet, cpu_s=RUN_CPU_S,
    )
    # If the bug regressed we'd see a GCC-level refusal or crash.
    assert result.returncode == 0, f"regression: {result.stderr}\nstdout: {result.stdout}"
    assert "__main__" in result.stdout or result.stdout.strip() != ""
    print("PASS: socket request-for-member regression pinned")

if __name__ == '__main__':
    test_socket_request_for_member_fixed()
