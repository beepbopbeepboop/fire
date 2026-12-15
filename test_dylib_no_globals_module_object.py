#!/usr/bin/env python3
"""Regression pins for two one-line defects in gen_module's module-globals
block (mojo/backend_gimple/module_gen.py), both deleted by eaec095e1's
module_gen rewrite and both making `build_stdlib_dylib.py` skip modules:

A. `_mo_obj_name`/`_mo_obj_safe`/`_mo_acc_emitted` were bound only INSIDE
   the `len(_mg_list) > 0 or _overflow_here` block but read unconditionally
   after it, so every named module with no module-level globals of its
   own raised `cannot access local variable '_mo_obj_name'` and was
   skipped (213 of the 215 skips in the 2026-12-14 owner repro; the
   initialization existed verbatim at bb634ad82^1 and bb634ad82).

B. The capitalized-global registration width test called
   `TypeLattice.is_int64`, a predicate that never existed on the class
   (is_word IS the int64_t test, checked just before it), so any
   capitalized global typed neither pointer nor word raised
   `type object 'TypeLattice' has no attribute 'is_int64'` and the whole
   module -- the host Lib `_colorize` first -- was skipped.

Both pins compile real modules to C in-process (no gcc, no link), so run
under `tools/memslot.py --gb 8`.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_stdlib_dylib as bsd

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  {detail}" if detail and not cond else ""))


# A: a named module with NO module-level globals reaches the post-block
# module-object arm, which reads the three names bound before the block.
src_a = """struct Point:
    var x: Int
    def get(self) -> Int:
        return self.x
"""
try:
    c_a = bsd.compile_module_to_c(src_a, os.path.join(HERE, 'probe_mod.mojo'),
                                  'probe_mod')
    check('no-globals module compiles', bool(c_a))
    check('no-globals module emits module-object accessors',
          'module_object' in c_a or 'mojo_module_get' in c_a)
except Exception as e:
    check('no-globals module compiles', False, f'{type(e).__name__}: {e}')

# B: the host `_colorize` (argparse's companion in the dylib link) carries
# the capitalized globals that reached the dead `is_int64` term.
p_b = bsd._cpython_lib_module_path('_colorize')
if p_b:
    try:
        c_b = bsd.compile_module_to_c(open(p_b).read(), p_b, '_colorize')
        check('_colorize compiles (no TypeLattice.is_int64)', bool(c_b))
    except Exception as e:
        check('_colorize compiles (no TypeLattice.is_int64)', False,
              f'{type(e).__name__}: {e}')
else:
    print('SKIP _colorize pin: no host Lib _colorize found')

print(f"== {len(PASS)} passed, {len(FAIL)} failed ==")
sys.exit(1 if FAIL else 0)
