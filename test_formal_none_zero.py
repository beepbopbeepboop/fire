#!/usr/bin/env python3
"""Regression test for a one-field struct holding 0 in a boolean context.

A one-field struct whose field value is 0 must agree with CPython when tested
with `if x:` -- None and S(0) are distinct words. Verifies the output against
CPython, built once through fire.py.
"""
import subprocess, sys, os, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 600


def reference() -> str:
    src = ("class S:\n    def __init__(self, a: int):\n        self.a = a\n\n\n"
           "def ask(x: S = None) -> int:\n    if x:\n        return 1\n    return 0\n\n\n"
           "print(ask(None), ask(S(0)), ask(S(2)), ask())\n")
    return subprocess.run([sys.executable, "-c", src], capture_output=True,
                          text=True, cwd=HERE, timeout=60).stdout.strip()


def build_and_run() -> str:
    src_lib = ("class S:\n    def __init__(self, a: int):\n"
               "        self.a = a\n\n\ndef ask(x: S = None) -> int:\n"
               "    if x:\n        return 1\n    return 0\n")
    src_p = ("from lib_ops import S, ask\n\n\n"
             "print(ask(None), ask(S(0)), ask(S(2)), ask())\n")
    folder = tempfile.mkdtemp(prefix="regr_none_zero_")
    with open(os.path.join(folder, "lib_ops.py"), "w") as f:
        f.write(src_lib)
    with open(os.path.join(folder, "p_lib.py"), "w") as f:
        f.write(src_p)
    out_bin = os.path.join(folder, "out")
    build_r = subprocess.run([sys.executable, FIRE, "build", "--formal",
                              "--no-prove", "--backend=arm64",
                              "-o", out_bin, os.path.join(folder, "p_lib.py")],
                             capture_output=True, text=True, cwd=HERE,
                             timeout=BUILD_TIMEOUT)
    if build_r.returncode:
        return ("build failed:\n" + (build_r.stderr or build_r.stdout))[-500:]
    run_r = subprocess.run([out_bin], capture_output=True, text=True,
                           cwd=HERE, timeout=60)
    if run_r.returncode:
        return ("run failed:\n" + (run_r.stderr or run_r.stdout))[-500:]
    return run_r.stdout.strip()


def main():
    want = reference()
    got = build_and_run()
    print("CPython:", repr(want))
    print("Formal :", repr(got))
    return 0 if got == want else 1


if __name__ == "__main__":
    sys.exit(main())
