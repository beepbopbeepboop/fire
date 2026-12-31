#!/usr/bin/env python3
"""Regression test for the String.write bug in the interpreter.

The interpreter should support `s.write(...)` on a String variable `s`,
rebinding `s` to `s + str(args...)` at statement level, just like the compiled path.
"""

import os
import subprocess
import tempfile
import sys
from exec_budget import run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')
RUN_TIMEOUT = 120  # seconds

def _run_mojo(src):
    """Run a .mojo source file via fire.py run and return (rc, stdout)."""
    with tempfile.TemporaryDirectory(prefix='interp_string_write_') as d:
        src_path = os.path.join(d, 'prog.mojo')
        with open(src_path, 'w') as f:
            f.write(src)
        r = run_captured([sys.executable, FIRE, 'run', src_path], cwd=d,
                         cpu_s=RUN_TIMEOUT)
        return r.returncode, r.stdout

def main():
    # Test case 1: simple string write
    src1 = '''def main():
    var s = String()
    s.write("b")
    print(s)
'''

    rc, out = _run_mojo(src1)
    if rc != 0:
        print(f"FAIL test1: rc={rc}, stdout={out!r}")
        return 1
    if out.strip() != "b":
        print(f"FAIL test1: expected 'b', got {out!r}")
        return 1
    print("PASS test1")

    # Test case 2: string write with multiple arguments
    src2 = '''def main():
    var s = String("x")
    s.write("y", 1, 2.5)
    print(s)
'''

    rc, out = _run_mojo(src2)
    if rc != 0:
        print(f"FAIL test2: rc={rc}, stdout={out!r}")
        return 1
    if out.strip() != "xy12.5":
        print(f"FAIL test2: expected 'xy12.5', got {out!r}")
        return 1
    print("PASS test2")

    # Test case 3: write_string method (if supported)
    src3 = '''def main():
    var s = String()
    s.write_string("hello")
    print(s)
'''

    rc, out = _run_mojo(src3)
    if rc != 0:
        print(f"FAIL test3: rc={rc}, stdout={out!r}")
        return 1
    if out.strip() != "hello":
        print(f"FAIL test3: expected 'hello', got {out!r}")
        return 1
    print("PASS test3")

    print("ALL tests passed")
    return 0

if __name__ == '__main__':
    sys.exit(main())