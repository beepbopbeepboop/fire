"""Regression tripwire for a list built in a loop and iterated through a
callee: the list must be freed per iteration, and the zero-slot box the
untyped element read creates must not accumulate.

`for x in l` over a parameter whose element type is not known at compile time
reads each slot through `mojo_list_get_boxed_tagged`. Two independent leaks
made this shape climb:

  * the caller never freed the fresh list argument, because the callee's
    `t += x` read of the loop variable was walked as a RETAINED use and the
    parameter summarised as escaping (fixed by the augmented-assignment arm in
    ownership_destruct._name_uses_consumed); and
  * every int slot holding 0 materialised a per-(list, slot) box, and the
    boxes are immortal (they are registered as box words), so each destroyed
    list left one 32 B box plus its GC/registry entries behind (fixed by the
    single shared kind-'v' box, `_box_zero_word` in runtime/fire_runtime.c).

Measured before either fix: 100k/400k peaks of tens of MB with a slope of
hundreds of B/iterate — gimplerunner's
gimple_solver_callee_summaries_iteration_sibling_loops hit its 40 MB tripwire
at 200k. After both, the profile is flat: the two peaks differ by ~0 MB.
"""
import os
import sys

sys.path.insert(0, '.')
from test_gimple_runner import compile_mojo_to_gimple_exe

SRC = """def total(l: List[Int]) -> Int:
    var t = 0
    for x in l:
        t += x
    return t

def fill(mut l: List[Int], n: Int):
    for i in range(n):
        l.append(i)

def main():
    var acc = 0
    for r in range(%d):
        var a: List[Int] = []
        fill(a, 6)
        acc += total(a)
    print(acc %% 1000)
"""


def measure(iterations):
    exe = compile_mojo_to_gimple_exe(SRC % iterations)
    pid = os.fork()
    if pid == 0:
        os.execv(exe, [exe])
    else:
        _, _, rusage = os.wait4(pid, 0)
        peak_mb = rusage.ru_maxrss / (1024.0 * 1024.0)
        try:
            os.unlink(exe)
        except OSError:
            pass
        return peak_mb


if __name__ == "__main__":
    mb100 = measure(100000)
    mb400 = measure(400000)
    delta = mb400 - mb100
    slope_bytes = (delta * 1024 * 1024) / 300000.0  # B/iter
    print(f"100k={mb100:.2f}MB 400k={mb400:.2f}MB delta={delta:.2f}MB "
          f"slope~{slope_bytes:.1f}B/iter")
    # Before the fixes the slope is ~100-700 B/iter (the exact figure depends
    # on which half is present); a flat profile is < 20.
    if slope_bytes > 20:
        print("TRIPWIRE: slope > 20 B/iter — the iterated list argument is not "
              "being freed, or its zero-slot boxes are accumulating")
        sys.exit(1)
    print("PASS: flat slope (iterated list argument freed, zero box shared)")
    sys.exit(0)
