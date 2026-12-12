"""Regression test for CODEGEN_len_of_a_non_ascii_string_counts_bytes.

Before the fix, len(s) counted UTF-8 bytes (strlen) for plain char* strings
and MojoStr* byte lengths (MojoStr.len), giving 2 for "é" instead of 1.
After the fix, len(s) counts UTF-8 code points (mojo_str_codepoint_len).
"""

import ast, sys, os, subprocess, tempfile
from exec_budget import COMPILE_TIMEOUT_S, run_captured, wall_timeout_lines
HERE = os.path.dirname(__file__)
_FIRE = os.path.join(os.path.dirname(HERE), 'fire.py')
# `fire.py run` is the interpreter: measured 2026-12-11 at 0.18 s CPU for this
# four-line program. 20 s is ~100x that, per exec_budget's sizing rule; the
# CPython reference and the compiled image keep the default 10 s budget.
INTERP_CPU_BUDGET_S = 20

TEST_SRC = '''
def main():
    # Four-line measurement from the bug doc
    print(len("\\u00e9"))
    print(len("\\U0001F600"))
    print(len("\\N{LATIN SMALL LETTER E WITH ACUTE}"))
    # Actual non-ASCII character literal
    print(len("\\u00e9"))
'''

def run_test():
    with tempfile.NamedTemporaryFile(suffix='.mojo', mode='w', delete=False) as f:
        f.write(TEST_SRC)
        tmp = f.name
    try:
        # 1. Get CPython reference output
        cp = run_captured([sys.executable, tmp])
        want = cp.stdout.strip()

        # 2. Run via interpreter (fire.py run)
        ri = run_captured([sys.executable, _FIRE, 'run', tmp],
                          cpu_s=INTERP_CPU_BUDGET_S)
        got_i = ri.stdout.strip()
        
        # 3. Run via JIT (fire.py --jit)
        rj = subprocess.run(
            [sys.executable, _FIRE, '--jit', tmp],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        got_j = rj.stdout.strip()
        
        # Both should match CPython: four lines of "1"
        want_lines = want.splitlines()
        ok = True
        if got_i != want:
            print(f'FAIL  interpreter: expected {want!r}, got {got_i!r}')
            ok = False
        if got_j != want:
            print(f'FAIL  jit: expected {want!r}, got {got_j!r}')
            ok = False
        if ok:
            print('PASS  nonascii_len_matches_cpython')
        return ok
    finally:
        os.unlink(tmp)

def check_every_run_is_cpu_bounded():
    """Regression pin for bugs/hard/GATE_run_wall_budget_still_load_reachable.md.

    No child run in this file may carry a wall `timeout=`; every run goes
    through `run_captured` and is bounded by CPU time. Compiles keep their
    compile budget (`COMPILE_TIMEOUT_S`). The AST walk is shared with the other
    pins (`exec_budget.wall_timeout_lines`).
    """
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    return not wall


if __name__ == '__main__':
    if not check_every_run_is_cpu_bounded():
        print('FAIL  every run is CPU-bounded: a run carries a wall timeout=')
        sys.exit(1)
    ok = run_test()
    sys.exit(0 if ok else 1)