#!/usr/bin/env python3
"""Regression: link-mode (`fire.py build`) builds `LinkedList[T]` for
non-Int element types.

Two defects made every non-Int instantiation fail to link (verified
pre-existing by rebuilding on the clean tree):

1. Duplicate symbols. `LinkedList[String]` elaborated in the client TU
   emits `Node[String]`'s bodies there, and `_register_generic_struct`
   ALSO appended the `monomorphize.instantiate` object for `Node[String]`
   to the link line -- five `duplicate symbol '_Node_1_T_6_String_*'`
   errors (inst `.o` vs client `.o`). (`Node[Int]` linked only because
   the two routes spell the type argument differently: `T_3_Int` in-TU
   vs `T_5_Int64` in the object.) Fix: `_register_generic_struct`
   appends the instantiation object only when that call performed the
   registration (`mojo/backend_gimple/emit_resolve.py`).

2. UInt64 `var_decl` conversion. `maybe_pop` returns
   `Optional[UInt64](...)` through an `int64_t` word temp; the copy
   `uint64_t -> int64_t` was emitted without a cast because
   `copy_needs_cast` reused the call-argument rule (same width, different
   signedness = same bits), but GCC's GIMPLE verifier DOES reject the
   bare copy ("non-trivial conversion in 'var_decl'" at
   linked_list.mojo's `deinit_with` line). Fix: `copy_needs_cast`
   (`mojo/middle/rt_call.py`) casts every scalar-to-scalar copy between
   different declared spellings.

The expected hashes are the signed-`int64_t` spellings of the real-Mojo
values pinned in `test_linked_list_hash_values.py` (same program shapes).

FAILS before the fix (link error: duplicate symbols for String/Float/
Bool/narrow types, `var_decl` conversion error for UInt64) and passes
after it. Iteration (`for x in l`) is deliberately not exercised: it is
broken in link mode for every element type including Int (a separate
pre-existing defect, recorded in the bug doc).

Run: `python3 test_linked_list_link_mode_builds.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

def main():
    print(len(LinkedList[String]("a", "b")))
    print(hash(LinkedList[String]("a", "b")))
    print(len(LinkedList[Float64](1.5)))
    print(hash(LinkedList[Float64](1.5)))
    print(len(LinkedList[Float32](Float32(1.5))))
    print(hash(LinkedList[Float32](Float32(1.5))))
    print(len(LinkedList[Bool](True)))
    print(hash(LinkedList[Bool](True)))
    print(len(LinkedList[Int8](Int8(-1))))
    print(hash(LinkedList[Int8](Int8(-1))))
    print(len(LinkedList[UInt64](UInt64(42))))
    print(hash(LinkedList[UInt64](UInt64(42))))
    print(len(LinkedList[Int32](Int32(-1))))
    print(hash(LinkedList[Int32](Int32(-1))))
'''
# Signed spellings (value - 2**64 when the unsigned Mojo hash is >= 2**63).
EXPECTED = (
    '2\n'
    '4925734196656799469\n'
    '1\n'
    '5099020174652265565\n'
    '1\n'
    '-5314068741773735680\n'
    '1\n'
    '7121024052126637824\n'
    '1\n'
    '-4024474181042171367\n'
    '1\n'
    '6298619649789039366\n'
    '1\n'
    '3690585083486137738\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_linkmode_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(SOURCE)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, SOURCE, output=out, run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  link-mode build failed:\n{str(e)[:2000]}')
            return 1
        if rc != 0 or not os.path.exists(out):
            print(f'FAIL  compile_program rc={rc}, binary exists={os.path.exists(out)}')
            return 1
        ran = run_captured([out])
        if ran.returncode != 0:
            print(f'FAIL  binary exit {ran.returncode}: {ran.stderr[:500]}')
            return 1
        if ran.stdout != EXPECTED:
            print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED!r}')
            return 1
    finally:
        os.chdir(cwd)

    print('PASS  link-mode LinkedList builds link and hash correctly for all element types')
    return 0


if __name__ == '__main__':
    sys.exit(main())
