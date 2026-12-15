#!/usr/bin/env python3
"""Regression pin (a20n446 locus E): the string-pool registration
constructor must REGISTER every literal, not merely exist.

ec65f01d9c's merge resolution took eaec095e1's rewritten
_gmp_emit_str_pool_registration wholesale, which dropped the
`mojo_str_register(_slit_N);` loop and left an EMPTY constructor body.
Without registration, the runtime's sound `mojo_boxed_is_str`
predicate cannot tell a string literal from a bare int64_t address,
so strings in word slots repr'd as raw addresses (14 test_gimple
failures: filterfalse lists, dict-slot strings, tuple-slot strings;
parent2 b051cb759 registered every literal).

Restored from parent2: sorted formatted register lines in the ctor
body. This pin compiles a two-literal module in-process and checks
the generated C. Run under `tools/memslot.py --gb 8`.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_stdlib_dylib as bsd

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  {detail}" if detail and not cond else ""))


src = 'def f() -> Int:\n    xs = ["a", "b"]\n    return len(xs)\n'
c = bsd.compile_module_to_c(src, os.path.join(HERE, 'probe_s.mojo'),
                            'probe_s')
regs = re.findall(r'mojo_str_register\(_slit_\d+\);', c)
check('ctor registers every literal (>=2 register calls)', len(regs) >= 2,
      f'found {len(regs)}')
check('registration constructor defined',
      '__mojo_register_str_pool_probe_s' in c)

print(f"== {len(PASS)} passed, {len(FAIL)} failed ==")
sys.exit(1 if FAIL else 0)
