#!/usr/bin/env python3
"""Regression: a module's repr spells CPython's ` from '<source path>'` qualifier.

The module-as-value fix (test_module_value_object.py) made a module read as a
VALUE the registered handle, but the handle's repr was `<module 'NAME'>` --
CPython's carries ` from '<source path>'`, and the compiled runtime tracked no
source paths (the item-2 remainder of the self-host gap list, deleted with
its fixes).
The registration now carries the module's own source file as the compile
resolved it (an absolute path, abspath semantics -- measured: CPython's module
repr spells the path absolute and symlink-UNresolved for an explicit sys.path
entry), and `mojo_module_repr` spells the qualifier from it: for a compiled
module the compile-time source file is the only "loaded from" there ever was.

Every case is a whole PROGRAM run twice -- the importing module compiled
through the GIMPLE backend (its inlined helper registers the module object
with its source path) and by CPython on the same text (which imports the same
file from the same directory) -- and stdout AND exit status must agree.
Before the fix the compiled repr said `<module '_mod_repr_helper'>` while
CPython said `<module '_mod_repr_helper' from '<tmp>/_mod_repr_helper.py'>`,
so the comparison below FAILED here. The trailing pin checks the qualifier is
really present (both sides losing it at once -- e.g. an empty registration
path -- could not pass silently).

Run:  python3 test_module_repr_source_path.py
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
import _mod_repr_helper as h

def main():
    print(repr(h))
    print(str(h))
    print(repr(h) == str(h))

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
    # realpath the scratch dir: on a host whose TMPDIR sits under a symlink
    # (e.g. /tmp -> /private/tmp) CPython's script-dir spelling is the
    # resolved one, and the compiled side spells the path as given. Both
    # sides then agree on the canonical spelling.
    tmp = os.path.realpath(tempfile.mkdtemp(prefix='mod_repr_'))
    with open(os.path.join(tmp, '_mod_repr_helper.py'), 'w') as f:
        f.write(HELPER)
    # Write the program where CPython can import the helper, then run it.
    prog = os.path.join(tmp, 'mod_repr_prog.py')
    with open(prog, 'w') as f:
        f.write(PROGRAM)
    py = subprocess.run([sys.executable, prog], capture_output=True,
                        text=True, cwd=tmp)
    if py.returncode != 0:
        print('FAIL  the CPython reference itself failed: ' + py.stderr[-300:])
        return 1
    got, why = _run_compiled(tmp, 'mod_repr_prog')
    if why:
        print('FAIL  build: ' + why)
        _FAIL += 1
    elif got != (py.returncode, py.stdout):
        print('FAIL  compiled %r != CPython %r' % (got, (py.returncode, py.stdout)))
        _FAIL += 1
    else:
        print('PASS  a module repr spells the source-path qualifier (matches CPython)')
        _PASS += 1
    # The qualifier must actually BE there, spelled from the helper's real
    # file: CPython's own line is the ground truth for the shape.
    want = "<module '_mod_repr_helper' from '%s'>" % os.path.join(
        tmp, '_mod_repr_helper.py')
    if want not in py.stdout:
        print('FAIL  CPython reference lost the qualifier: %r' % (py.stdout,))
        _FAIL += 1
    print('Results: %d passed, %d failed' % (_PASS, _FAIL))
    return 0 if _FAIL == 0 else 1


if __name__ == '__main__':
    sys.exit(main())