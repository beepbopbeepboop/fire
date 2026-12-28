#!/usr/bin/env python3
"""Regression: `shutil.rmtree` must not compile to an undefined extern.

Item 9 of CODEGEN_selfhost_workarounds_hide_compiler_gaps: `shutil` is a
dylib-only member whose surgical shim (`runtime/dylib_members/shutil.py`)
provides only `get_terminal_size`, so `rmtree` is absent from the resolved
module source. Before the fix the compiler treated `rmtree` as a plain
module-level function (it is one in the host Lib/shutil.py it resolved
against) and emitted a direct extern call to `shutil_rmtree_*`, which no
TU defines -> `Undefined symbols: _shutil_rmtree_*` at link time.

After the fix, a member that is not declared in a module that is not
actually compiled into this binary falls through to the `mojo_module_not_compiled`
stub, so the program links and raises the documented run-time marker instead.

Run:  python3 test_shutil_rmtree_not_compiled.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc  # noqa: E402
from gimple_codegen import compile_to_gimple  # noqa: E402

RUNTIME = os.path.join(HERE, 'runtime')

PROGRAM = r'''
import shutil

def main():
    try:
        shutil.rmtree("/tmp/no_such_shutil_rmtree_target")
        print("silent")
    except NotImplementedError as e:
        print("loud", e)

main()
'''

_PASS = 0
_FAIL = 0


def main():
    global _PASS, _FAIL
    c = compile_to_gimple(PROGRAM, filename='shutil_rmtree_not_compiled.py')
    tmp = tempfile.mkdtemp(prefix='shutil_rmtree_nc_')
    cfile = os.path.join(tmp, 't.c')
    exe = os.path.join(tmp, 't')
    with open(cfile, 'w') as f:
        f.write(c)
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        cfile, os.path.join(RUNTIME, 'fire_runtime.c')],
                       capture_output=True, text=True)
    if r.returncode != 0:
        print('FAIL  link/compile error: ' + r.stderr[-400:])
        _FAIL += 1
        print('Results: %d passed, %d failed' % (_PASS, _FAIL))
        return 1 if _FAIL else 0
    p = subprocess.run([exe], capture_output=True, text=True)
    if 'silent' in p.stdout:
        print('FAIL  rmtree ran silently instead of raising: ' + p.stdout)
        _FAIL += 1
    elif 'loud' not in p.stdout or "module 'shutil' is not compiled into this binary" not in p.stdout:
        print('FAIL  expected loud module-not-compiled marker, got stdout=%r stderr=%r'
              % (p.stdout, p.stderr[-300:]))
        _FAIL += 1
    else:
        print('PASS  shutil.rmtree links and raises the documented module-not-compiled marker')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
