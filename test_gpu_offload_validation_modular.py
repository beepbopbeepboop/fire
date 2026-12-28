#!/usr/bin/env python3
"""Regression test: the offload-compilation query API (`std.compile`) must
be REFUSED with a diagnostic at first use, not silently stubbed with a
0-valued proxy — pinning the silent-acceptance half of
the modular GPU offload validation report (category C of the
mojo-integration error cases).

Root cause fixed: myinterpreter.py's `_load_mojo_sibling_module` catch-all
`std.*` branch handed every un-shimmed std module an `_AutoStubNamespace`
whose names are all `_AutoStubValue(0)`. `from std.compile import
compile_info` therefore bound a 0-valued proxy, so a program that
offload-compiles a kernel ran to a fabricated `0` and exited 0. Modular's
own `mojo-integration/compile_offload/compile_offload_missing_symbol_error`
case — invalid code the upstream compiler rejects with a diagnostic —
printed `0` and exited 0 here: silently accepted, wrong code, the failure
the bug doc records. The compiled path already refuses this API for the
same reason (the formal sweeps record `std.sys.compile` as "a caller of it
would have nothing to bind", see bugs/sweeps/sweep20-std-collections-2-
arm64-BEFORE-the-resolution-fix.txt); the interpreter now answers the same
honest refusal.

The fix adds a `std.compile`/`std.sys.compile` branch to
`_load_mojo_sibling_module` that binds an `_OffloadCompileRefuser` for
every name: the import still succeeds (the module genuinely exists
upstream, where the error is at the point of use), but the first USE —
subscript, call, or attribute read — raises the offload-unavailable
diagnostic, so the program fails loudly at the line that depends on the
missing GPU/offload backend. The catch-all stub for every OTHER un-shimmed
std module is untouched (case 5 pins that boundary).

Before the fix: cases 1, 2 and 6 printed `0` and exited 0 (FAIL), case 4
conflated `std.sys.compile` with the offload API (FAIL), and case 7 ran
the half-bound function to a raw `int + NoneType` TypeError (FAIL). After:
they answer honestly (PASS). Cases 3 and 5 pass on both sides — they pin
the boundaries of the fix (use, not import; the offload API, not std.* in
general), not its failure mode.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
MOJO = os.path.join(HERE, 'fire.py')
TIMEOUT = 120

# The diagnostic the fix raises at first use of the offload-compile API.
DIAG = "offload compilation is not available in this compiler"

_PASS = 0
_FAIL = 0


def check(name, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        print(f"PASS  {name}")
        _PASS += 1
    else:
        print(f"FAIL  {name}  {detail}")
        _FAIL += 1


def run_interpreter(src, name='prog.mojo'):
    """Run `src` through the interpreter (`fire.py run`), the documented
    quick path for interpreter behavior — no compile, no gate."""
    d = tempfile.mkdtemp(prefix='gpu_offload_validation_')
    p = os.path.join(d, name)
    with open(p, 'w') as f:
        f.write(src)
    return subprocess.run([sys.executable, MOJO, 'run', p],
                          capture_output=True, text=True, timeout=TIMEOUT)


def refused(r, case):
    """True when the run failed with the offload diagnostic instead of
    running to a fabricated 0 (the pre-fix behavior)."""
    combined = r.stdout + r.stderr
    return (r.returncode != 0
            and DIAG in combined
            and r.stdout.strip() != "0")


def main():
    # 1. The shape of modular's compile_offload_missing_symbol_error:
    #    `compile_info[fn]()` must be refused, not run to a fabricated 0.
    r = run_interpreter(
        "from std.compile import compile_info\n\n"
        "def kernel(x: Float64) -> Float64:\n"
        "    return x\n\n"
        "def main() raises:\n"
        "    print(compile_info[kernel]())\n")
    check("compile_info_subscript_refused_not_stubbed", refused(r, 1),
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 2. The call path of the refuser: a bound name used as a callable is
    #    refused too (the pre-fix stub's __call__ answered 0).
    r = run_interpreter(
        "from std.compile import compile_info\n\n"
        "def main() raises:\n"
        "    print(compile_info())\n")
    check("compile_info_call_refused_not_stubbed", refused(r, 2),
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 3. Boundary: the import itself still succeeds (upstream the module
    #    exists; the error is at the point of use). The sanitize_address
    #    cases in the bug doc import compile_info and never use it.
    r = run_interpreter(
        "from std.compile import compile_info\n\n"
        "def main() raises:\n"
        "    print('import-only ok')\n")
    check("import_alone_still_succeeds",
          r.returncode == 0 and r.stdout.strip() == "import-only ok",
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 4. `std.sys.compile` is a DIFFERENT module from the offload API: it is
    #    compile-time build information (SanitizeAddress, OptimizationLevel,
    #    DebugLevel, codegen_unreachable). Before the fix it was conflated
    #    with `std.compile` and `SanitizeAddress` was an offload refuser, so
    #    `print(SanitizeAddress)` raised instead of answering False. After
    #    the fix it answers the build-info default.
    r = run_interpreter(
        "from std.sys.compile import SanitizeAddress\n\n"
        "def main() raises:\n"
        "    print(SanitizeAddress)\n")
    check("std_sys_compile_is_build_info_not_offload",
          r.returncode == 0 and r.stdout.strip() == "False",
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 4b. The new-modular spelling also exposes the offload query names under
    #    `std.sys.compile` (`from std.sys.compile import compile_info`). That
    #    name must be refused at first use, not stubbed to 0 — on master before
    #    this fix the submodule-load path fell through to the catch-all std.*
    #    stub and printed 0 / exited 0.
    r = run_interpreter(
        "from std.sys.compile import compile_info\n\n"
        "def kernel(x: Float64) -> Float64:\n"
        "    return x\n\n"
        "def main() raises:\n"
        "    print(compile_info[kernel]())\n")
    check("std_sys_compile_compile_info_refused_not_stubbed", refused(r, '4b'),
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 5. Boundary: the catch-all stub for OTHER un-shimmed std modules is
    #    untouched — the refusal must not widen to std.* in general.
    r = run_interpreter(
        "from std.benchmark import Bench\n\n"
        "def main() raises:\n"
        "    print('other std modules still stub')\n")
    check("other_unshimmed_std_modules_still_stub",
          r.returncode == 0 and "other std modules still stub" in r.stdout,
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 6. The dotted-module shape: `import std.compile` binds the namespace
    #    through the dotted chain, and reaching for a name on it is a use.
    r = run_interpreter(
        "import std.compile\n\n"
        "def kernel(x: Float64) -> Float64:\n"
        "    return x\n\n"
        "def main() raises:\n"
        "    print(std.compile.compile_info[kernel]())\n")
    check("dotted_module_use_refused", refused(r, 6),
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:200]!r}")

    # 7. The exact shape of modular's compile_offload_unbound_param_error:
    #    a positional specialization that omits a comptime parameter with no
    #    default. The binder used to leave it unbound and let the body run
    #    with `y is None`, so the program died later with a raw
    #    `int + NoneType` TypeError instead of naming `y` at the bracket
    #    upstream rejects. (Already refused by the interpreter's comptime
    #    machinery; pinned here as the offload case's trigger shape.)
    r = run_interpreter(
        "def param_fn[x: Int, y: Int]() -> Int:\n"
        "    return x + y\n\n"
        "def main() raises:\n"
        "    comptime myInstantiatedFn = param_fn[2]\n"
        "    print(myInstantiatedFn())\n")
    check("unbound_comptime_parameter_named_at_specialization",
          r.returncode != 0
          and "failed to infer parameter 'y'" in (r.stdout + r.stderr),
          f"rc={r.returncode} stdout={r.stdout!r} stderr={r.stderr[:300]!r}")

    print(f"\n{_PASS} passed, {_FAIL} failed")
    return 1 if _FAIL else 0


if __name__ == '__main__':
    sys.exit(main())
