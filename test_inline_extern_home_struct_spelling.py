#!/usr/bin/env python3
"""Regression pin (a20n464): an imported-symbol extern in a whole-program
INLINE compile (`do_imports=True`, the self-host TU) must spell a
home-struct parameter exactly as the definition in the same TU spells
it -- never `void *`.

Measured failure (a20n459 sole gb30 build, 415 gcc errors / 233
symbols): every symbol is a `gen`-first extracted backend helper whose
definition spells `GimpleGen *` while an importer's extern spelled
`void (void *, ...)`. The rewrite responsible is a20n446 locus D's
foreign-pointer spelling in `_gmp_emit_imported_symbol_stubs`
(`module_gen.py`): it exists for PER-FILE compiles (stdlib dylib),
where the definition and its typedef live in another TU. Its guard
consulted THIS gen's `_struct_typedef_texts`, which is empty on every
temp_gen of an inline compile (`emit_struct_defs=False`, typedefs are
emitted by the root gen), so in the inline TU it rewrote every
not-yet-declared home-struct pointer to `void *` -- `conflicting
types` against the definition in the same TU.

The pin drives the stubs pass directly on a bare GimpleGen in both
modes: inline (`do_imports=True`) keeps `GimpleGen *`; per-file
(`do_imports=False`) keeps locus D's `void *` spelling.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen
from mojo.backend_gimple.module_gen import _gmp_emit_imported_symbol_stubs

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  {detail}" if detail and not cond else ""))


def extern_for(do_imports):
    gen = gimple_codegen.GimpleGen(do_imports=do_imports)
    gen._emitted_sym_sigs = {}
    parts = []
    imp = {
        '_emit_cf': {
            'module': 'mojo.backend_gimple.emit_infra',
            'original_name': '_emit_cf',
            'signature': 'void _emit_cf (GimpleGen *, char *)',
            'c_return_type': 'void',
            'return_type': 'void',
        },
    }
    _gmp_emit_imported_symbol_stubs(gen, imp, set(), set(), set(), parts)
    return '\n'.join(parts)


inline = extern_for(True)
check('inline extern spells GimpleGen *',
      'GimpleGen *' in inline, inline[:300])
check('inline extern has no void * first param',
      '(void *' not in inline and '(void *,' not in inline, inline[:300])

per_file = extern_for(False)
check('per-file extern spells void * (locus D preserved)',
      'void *' in per_file and 'GimpleGen *' not in per_file,
      per_file[:300])

print(f"== {len(PASS)} passed, {len(FAIL)} failed ==")
sys.exit(1 if FAIL else 0)
