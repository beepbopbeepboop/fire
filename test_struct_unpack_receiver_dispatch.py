#!/usr/bin/env python3
"""Regression test: `struct.unpack(...)` result indexed with a literal.

`struct` is a module name, and a module-qualified call to it is lowered
statically by `_lower_struct_module_call`. But the general "any method call on
a plain int-word receiver" arm in `_lower_method_call` runs FIRST for an
IdentExpr receiver it has no name for (the module marker is an undeclared
`(int64_t)0` placeholder to it), and it wraps the call in a RUNTIME tag test:
a struct instance takes the dynamic object dispatch, anything else takes the
ordinary lowering. The two results are joined into ONE int64_t temp, so the
static `MojoList *` result was flattened to a word, its element type and its
per-slot kinds were lost, and `t[0]` read a float's IEEE-754 bits through
`mojo_word_subscript`:

    print(struct.unpack('<f', p)[0])   ->  4609434218613702656   (want 1.5)

A mixed format survived only because its value is marked slot-kinded on the
value itself (`_word_mark_slot_kinds`), so the runtime boxed the float slot.

The fix is that the module-call gate and the dynamic split agree on what a
`struct.<fn>` call is: the split no longer wraps a call the static module
lowering claims.
"""

import os
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, _HERE)

from gimple_codegen import compile_to_gimple  # noqa: E402
from monomorphize import find_gcc  # noqa: E402
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402

_RUNTIME = os.path.join(_HERE, 'runtime')

_SRC = '''\
def main():
    var p = struct.pack('<f', 1.5)
    var t = struct.unpack('<f', p)
    print(t[0])
    print(struct.unpack('<d', struct.pack('<d', 2.25))[0])
    var m = struct.unpack('<if', b'\\x01\\x00\\x00\\x00\\x00\\x00\\x80?')
    print(m[0])
    print(m[1])
'''

_EXPECTED = ['1.5', '2.25', '1', '1.0']


def _compile_and_run(src: str, name: str):
    c_src = compile_to_gimple(src, do_imports=False, filename=name)
    gcc = find_gcc()
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as td:
        c_file = os.path.join(td, f'{name}.c')
        exe = os.path.join(td, f'{name}.exe')
        with open(c_file, 'w') as fh:
            fh.write(c_src)
        cc = subprocess.run(
            [gcc, '-fgimple', '-x', 'c', f'-I{_RUNTIME}', '-o', exe, c_file,
             os.path.join(_RUNTIME, 'fire_runtime.c'), '-lm'],
            capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        assert cc.returncode == 0, cc.stderr[-2000:]
        run = run_captured([exe], text=True)
    assert run.returncode == 0, run.stderr
    return c_src, run.stdout.split()


def test_uniform_float_unpack_result_reads_as_double():
    c_src, got = _compile_and_run(_SRC, 'struct_unpack_dispatch.mojo')
    assert got == _EXPECTED, f'got {got!r}, want {_EXPECTED!r}'
    # The result's static type is the list, so a literal-index read must not
    # go through the untyped word subscript (which would read the float bits).
    assert 'mojo_word_subscript' not in c_src, (
        'struct.unpack result was flattened to a word by the dynamic receiver '
        'split and read through mojo_word_subscript')


if __name__ == '__main__':
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
                print('PASS ', name)
            except AssertionError as e:
                failures += 1
                print('FAIL ', name, e)
    print('FAILURES:', failures)
    sys.exit(1 if failures else 0)
