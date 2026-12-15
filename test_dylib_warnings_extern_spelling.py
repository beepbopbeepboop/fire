#!/usr/bin/env python3
"""Regression pin (a20n446 locus D): the host Lib `warnings` TU must be
gcc-clean when compiled into the stdlib dylib.

Two invalid-C spellings reached its imported-symbol externs
(`_gmp_emit_imported_symbol_stubs`, per-file compile: definition and
typedefs live in the `_py_warnings` TU):

* `_py_warnings__add_filter (..., int64_t)` -- the `*args` packing
  sentinel `...` spelled mid-list ("expected ')' before ',' token").
* `_py_warnings__showwarnmsg_impl (WarningMessage *)` and kin -- a
  foreign struct pointer type with no typedef in this TU ("unknown
  type name 'WarningMessage'").

The emitter now truncates the parameter list at a non-final `...` and
spells foreign struct pointers `void *` (unless typedef'd in this TU
or defined in it). This pin generates the warnings C in-process and
gcc-syntax-checks it with the dylib's own flags. Run under
`tools/memslot.py --gb 8`.
"""

import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_config
import build_stdlib_dylib as bsd

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name
          + (f"  {detail}" if detail and not cond else ""))


p = bsd._cpython_lib_module_path('warnings')
if not p:
    print('SKIP: no host Lib warnings.py found')
    sys.exit(0)

c = bsd.compile_module_to_c(open(p).read(), p, 'warnings')
check('no mid-list ... sentinel in externs',
      re.search(r'\(\.\.\.,', c) is None)
check('no foreign WarningMessage * extern',
      re.search(r'extern[^;\n]*WarningMessage', c) is None)

gcc = build_config.find_gcc()
if gcc:
    with tempfile.TemporaryDirectory() as wd:
        cf = os.path.join(wd, 'warnings.c')
        open(cf, 'w').write(c)
        proc = subprocess.run(
            [gcc, '-fgimple', '-fPIC', '-D__MOJO_STDLIB_MODE__',
             f'-I{os.path.join(HERE, "runtime")}',
             '-Wno-error=int-conversion',
             '-Wno-error=incompatible-pointer-types',
             '-fsyntax-only', cf],
            capture_output=True, text=True)
        check('warnings TU gcc -fsyntax-only rc0', proc.returncode == 0,
              (proc.stderr or '')[:400])
else:
    print('SKIP gcc check: no gcc driver found')

print(f"== {len(PASS)} passed, {len(FAIL)} failed ==")
sys.exit(1 if FAIL else 0)
