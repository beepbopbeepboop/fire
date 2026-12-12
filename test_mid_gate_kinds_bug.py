#!/usr/bin/env python3
"""Regression test for mid-gate kinds buffer lifecycle bug.

Reproduces the failure where `list.extend` on a list whose per-slot kinds 
came from `append_word` caused a malloc abort on macOS.
"""

import argparse
import os
import platform
import subprocess
import sys
import tempfile

from exec_budget import (COMPILE_TIMEOUT_S, BudgetExceeded, run_captured,
                         wall_timeout_lines)

HERE = os.path.dirname(os.path.abspath(__file__))  # repo root
RUNTIME = os.path.join(HERE, 'runtime')

def _p(*lines: str) -> str:
    return "\n".join(lines) + "\n"

CASES = [
    # List built with append_word (mixed-kind generator), extended by another such list
    ("mid-gate-append-word-list", _p(
        "def g():",
        "    yield 1",
        '    yield "x"',
        "",
        "def main():",
        "    a = []",
        "    for v in g():",
        "        a.append(v)",
        "    b = []",
        "    for v in g():",
        "        b.append(v)",
        "    b.extend(a)",
        "    print(b)",
        "",
        "main()")),
]

def run_cpython(src: str, tmp: str):
    path = os.path.join(tmp, "ref.py")
    with open(path, "w") as f:
        f.write(src + "\n")
    p = run_captured([sys.executable, path])
    return p.stdout, p.returncode, p.stderr

def run_compiled(src: str, tmp: str, name: str):
    from build_config import find_gcc
    from gimple_codegen import compile_to_gimple

    c = compile_to_gimple(src)
    c_file = os.path.join(tmp, name + ".c")
    exe = os.path.join(tmp, name)
    with open(c_file, "w") as f:
        f.write(c)
    sources = [c_file, os.path.join(RUNTIME, "fire_runtime.c")]
    if "__mgco_" in c or "__mojo_coro_yield_i" in c:
        arch = ("fire_coro_ctx_aarch64.S"
                if platform.machine().lower() in ("arm64", "aarch64")
                else "fire_coro_ctx_generic.c")
        sources += [os.path.join(RUNTIME, x) for x in
                    ("fire_coro_gen.c", "fire_coro.c", "fire_async_sched.c",
                     arch)]
    r = subprocess.run([find_gcc(), "-fgimple", "-I" + RUNTIME, "-o", exe,
                        *sources], capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError("generated C rejected by gcc -fgimple:\n"
                           + r.stderr[-3000:])
    p = run_captured([exe])
    return p.stdout, p.returncode, p.stderr

def check_every_run_is_cpu_bounded() -> bool:
    """Regression pin for bugs/hard/GATE_run_wall_budget_still_load_reachable.md.

    No child run in this file may carry a wall `timeout=`: every run goes
    through `run_captured` and is bounded by CPU time. Compiles keep their
    compile budget (`COMPILE_TIMEOUT_S`). The AST walk is shared with the other
    pins (`exec_budget.wall_timeout_lines`).
    """
    import ast
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    if wall:
        print(f"FAIL every run is CPU-bounded: wall timeout= at line(s) {wall}")
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true",
                    help="print every case, not just failures")
    ap.add_argument("--keep", action="store_true",
                    help="keep the generated C and binaries")
    args = ap.parse_args()
    if not check_every_run_is_cpu_bounded():
        return 1

    tmp = tempfile.mkdtemp(prefix="midgate-", dir=os.path.join(HERE, ".tmp"))
    passed = failed = 0
    try:
        for name, src in CASES:
            want_out, want_rc, want_err = run_cpython(src, tmp)
            if want_rc != 0 or want_err.strip():
                print(f"BROKEN {name}: the CPython reference itself failed")
                print(want_err[-800:])
                failed += 1
                continue
            try:
                got_out, got_rc, _got_err = run_compiled(src, tmp, name)
            except (subprocess.TimeoutExpired, BudgetExceeded):
                print(f"FAIL {name}: compiled program did not finish")
                failed += 1
                continue
            except RuntimeError as e:
                print(f"FAIL {name}: {e}")
                failed += 1
                continue
            if got_rc != want_rc or got_out != want_out:
                failed += 1
                print(f"FAIL {name}: compiled exit {got_rc}, cpython "
                      f"exit {want_rc}")
                print(f"      cpython {want_out!r}")
                print(f"      compiled {got_out!r}")
            else:
                passed += 1
                if args.verbose:
                    print(f"ok   {name}: {got_out.strip()}")
    finally:
        if not args.keep:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
    print(f"{passed} passed, {failed} failed"
          + ("" if passed + failed == len(CASES) else
           f" ({len(CASES)} cases)"))
    return 0 if failed == 0 else 1

if __name__ == "__main__":
    sys.exit(main())