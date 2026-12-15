#!/usr/bin/env python3
"""Regression test: a function-scope bare-name assignment to a global-shaped
name binds a LOCAL and leaves the module global untouched.

Bug (retired with this fix): without a
`global` declaration, a function-scope `g = 5` wrote
`_root_globals.g = 5` instead of declaring a local whenever this module also
had a top-level `g`. Under Python scoping (and under fire.py's interpreter)
the assignment binds a local: the in-function `print(g)` sees 5 and the
module-level `g` after the call is unchanged. The compiled path corrupted
the module global (the doc's `g = False` symptom printed `5` then `True`).

Root cause and fix: `_gen_stmt_AssignStmt`/`_gen_stmt_MultiAssignStmt` routed
a bare-name write to this module's globals field for the BUG-2026-018
interpreter-parity shape (`_passed = _passed + 1`: read the global, then
increment it). The predicate only asked whether a same-named unimpeded
module global existed, so a WRITE-ONLY binding (or a write-before-read
binding) was also routed to the field. The routing now also requires that
THIS function has already lowered a bare read of the name through the global
path (`gen._func_global_reads`, recorded in `_lower_IdentExpr` when
`bare_global_read_plan` wins). That keeps the read-then-write parity shape
on the field and makes every first-binding plain assignment a local.

Expected answers for the CPython-valid fixtures are computed by running each
fixture under CPython itself; the read-then-write parity control is an
explicit expectation because CPython raises UnboundLocalError on it while
this compiler keeps its existing BUG-2026-018 field route.

Run: python3 tools/memslot.py --gb 8 --label local-assign-global -- \
     python3 test_codegen_local_assign_writes_through.py
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_gimple_runner import (  # noqa: E402
    compile_mojo_to_gimple_exe, run_executable_stdout)

# name -> program source; expected stdout is CPython's on the same fixture.
CASES = {
    # The bug doc's symptom: write then print inside f, print toplevel after.
    'doc_bool_write_then_print': (
        'g = False\n'
        'def f():\n'
        '    g = 5\n'
        '    print(g)\n'
        'f()\n'
        'print(g)\n'),
    # Pure write-only first binding.
    'write_only_int': (
        'g = 0\n'
        'def f():\n'
        '    g = 7\n'
        'f()\n'
        'print(g)\n'),
    # Same shape inside a method body.
    'method_write_only': (
        'g = 0\n'
        'class C:\n'
        '    def m(self):\n'
        '        g = 5\n'
        '        print(g)\n'
        'C().m()\n'
        'print(g)\n'),
    # Chained assignment: both targets are locals, neither touches the global.
    'chained_assign_middle': (
        'g = 0\n'
        'def f():\n'
        '    x = g = 7\n'
        '    print(x, g)\n'
        'f()\n'
        'print(g)\n'),
    'chained_assign_first': (
        'g = 0\n'
        'def f():\n'
        '    g = x = 7\n'
        '    print(x, g)\n'
        'f()\n'
        'print(g)\n'),
    # Control: a declared `global` still writes the module binding.
    'declared_global_control': (
        'g = 0\n'
        'def f():\n'
        '    global g\n'
        '    g = 5\n'
        'f()\n'
        'print(g)\n'),
}

# CPython raises UnboundLocalError on these; the compiled path keeps its
# BUG-2026-018 read-then-write field route (the RHS reads the module global
# before the assignment stores to it), so pin the existing answers.
PARITY_CASES = {
    'read_then_write_increment_keeps_global': (
        'g = 0\n'
        'def f():\n'
        '    g = g + 1\n'
        '    print(g)\n'
        'f()\n'
        'f()\n'
        'print(g)\n',
        '1\n2\n2\n'),
    'module_rebind_after_local_control': (
        'g = 0\n'
        'def f():\n'
        '    g = 7\n'
        'f()\n'
        'g = 9\n'
        'print(g)\n',
        '9\n'),
}


def _cpython_stdout(src):
    r = subprocess.run([sys.executable, '-c', src],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, r.stderr[:400]
    return r.stdout, None


def main():
    failures = []
    for name, src in CASES.items():
        want, err = _cpython_stdout(src)
        if want is None:
            failures.append(f"[{name}] the fixture is not valid Python: {err}")
            continue
        exe = None
        try:
            exe = compile_mojo_to_gimple_exe(src, filename=name + '.py')
            out = run_executable_stdout(exe)
        except Exception as e:      # noqa: BLE001 — a refusal is a failure
            failures.append(f"[{name}] did not compile and run: "
                            f"{str(e).splitlines()[0][:200]}")
            continue
        finally:
            if exe:
                try:
                    os.unlink(exe)
                except OSError:
                    pass
        if out != want:
            failures.append(f"[{name}] compiled printed {out!r}; "
                            f"CPython printed {want!r}")

    for name, (src, want) in PARITY_CASES.items():
        exe = None
        try:
            exe = compile_mojo_to_gimple_exe(src, filename=name + '.py')
            out = run_executable_stdout(exe)
        except Exception as e:      # noqa: BLE001
            failures.append(f"[{name}] did not compile and run: "
                            f"{str(e).splitlines()[0][:200]}")
            continue
        finally:
            if exe:
                try:
                    os.unlink(exe)
                except OSError:
                    pass
        if out != want:
            failures.append(f"[{name}] compiled printed {out!r}; "
                            f"expected {want!r}")

    if failures:
        print("FAILED:")
        for f in failures:
            print("  " + f)
        return 1
    print(f"PASS: function-scope bare-name assignments to global-shaped names "
          f"bind locals ({len(CASES)} CPython-oracle shapes + "
          f"{len(PARITY_CASES)} parity controls)")
    return 0


if __name__ == '__main__':
    sys.exit(main())
