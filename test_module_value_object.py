#!/usr/bin/env python3
"""Regression: a module read as a VALUE is the module object, not the integer 0.

`import helper as h` bound a module MARKER — the word 0 — so a module passed
to a function arrived as the integer 0: `type(v)` said `int`, `print(v)`
said `0`, and `v is os` was true only by the 0==0 accident. The marker was
fine for what the compiler used it FOR (member access and module-qualified
calls resolve by NAME before any value matters), but the value itself is the
module's registered object now: `mojo_module_object(<module name>)`, the same
word `sys.modules` holds, or 0 for a name no compiled module registered (the
marker, unchanged).

Every case is a whole PROGRAM run twice — the importing module compiled
through the GIMPLE backend (its inlined helper registers the module object
from a load-time constructor), and by CPython on the same text — and stdout
AND exit status must agree. Before the fix `type(v)` said `<class 'int'>`
and `print(v)` said `0`, so every assertion below FAILED here.

Run:  python3 test_module_value_object.py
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

HELPER = '''
def double_it(x):
    return x * 2
'''

PROGRAM = '''
import _module_value_helper as h

def ident(m):
    return m

def main():
    v = ident(h)
    print(v is h)
    print(str(type(v)))
    print(v is not None)
    w = ident(h)
    print(w is v)

main()
'''

_PASS = 0
_FAIL = 0


def _run_compiled(src_dir, tag):
    src_path = os.path.join(src_dir, tag + '.py')
    with open(src_path, 'w') as f:
        f.write(PROGRAM)
    c = compile_to_gimple(PROGRAM, do_imports=True, filename=src_path)
    cfile = os.path.join(src_dir, 't.c')
    exe = os.path.join(src_dir, 't')
    with open(cfile, 'w') as f:
        f.write(c)
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        cfile, os.path.join(RUNTIME, 'fire_runtime.c')],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, 'gcc failed: ' + r.stderr[-400:]
    p = subprocess.run([exe], capture_output=True, text=True, cwd=src_dir)
    return (p.returncode, p.stdout), ''


def main():
    global _PASS, _FAIL
    tmp = tempfile.mkdtemp(prefix='mod_value_')
    with open(os.path.join(tmp, '_module_value_helper.py'), 'w') as f:
        f.write(HELPER)
    # Write the program where CPython can import the helper, then run it.
    prog = os.path.join(tmp, 'mod_value_prog.py')
    with open(prog, 'w') as f:
        f.write(PROGRAM)
    py = subprocess.run([sys.executable, prog], capture_output=True,
                        text=True, cwd=tmp)
    if py.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py.stderr[-300:])
        return 1
    got, why = _run_compiled(tmp, 'mod_value_prog')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  a module value is the module object (identity, type, repr)')
        _PASS += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())