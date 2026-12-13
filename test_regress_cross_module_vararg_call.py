#!/usr/bin/env python3
"""Regression test for the cross-module vararg call-packing bug (fixed
upstream in f1955324f, `_adopt_emitted_sig`'s sentinel preservation).

An imported *args function must have its arguments packed into a MojoList
at the call site. The bug was that func_param_types for the imported function
held the concrete emitted form ['MojoList *'] instead of the packing sentinel
['...'], causing the call site to pass arguments unpacked (gcc: "too many
arguments").

Fail-before/pass-after proof (measured 2026-12-09 on a `git archive` of
f1955324f^, so no whole-closure build): the first two checks below fail there
with `call has 3 arguments, expected 1: _t5, x, _t2` and gcc's `too many
arguments to function 'lib_instr_ex_cat'; expected 2, have 4`; the
root-cause check fails too because `_adopt_emitted_sig` overwrote the `'...'`
sentinel with the emitted record's `MojoList *`. All pass on this tree.

Run: python3 test_regress_cross_module_vararg_call.py
"""
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from gimple_codegen import compile_to_gimple
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402

def _compile(src, filename):
    return compile_to_gimple(src, do_imports=True, filename=filename, auto_gpu=False)

def _check_packed_call(c_code, callee_name, expected_num_args=1):
    """Verify that the call to callee_name passes the expected number of arguments.
    
    For a pure *args function, expected_num_args=1 (just the packed MojoList).
    For a fixed+*args function, expected_num_args=2 (fixed param + packed MojoList).
    """
    # Find the call line
    pattern = re.compile(rf'_\w+\s*=\s*{re.escape(callee_name)}\s*\(([^)]*)\)\s*;')
    calls = pattern.findall(c_code)
    if not calls:
        return False, f"no call to {callee_name} found"
    # Count arguments in the call
    args_part = calls[0].strip()
    if args_part:
        num_args = len([a for a in args_part.split(',') if a.strip()])
    else:
        num_args = 0
    if num_args != expected_num_args:
        return False, f"call has {num_args} arguments, expected {expected_num_args}: {calls[0]}"
    return True, f"found call with {num_args} arguments: {callee_name}({args_part})"

def _adopt_emitted_sig_keeps_sentinel():
    """Root-cause unit pin: `_adopt_emitted_sig` copies the definition's
    EMITTED C parameter types into `func_param_types`, the table the call site
    both coerces against and scans for the `'...'` packing sentinel. The
    emitted record spells a `*args` slot as the concrete `MojoList *`, so
    adopting it verbatim erased the sentinel and the call stopped packing.
    The sentinel must survive at every position that carries it, whether it
    lived in the name-keyed entry or in the mangled signature."""
    from mojo.backend_gimple.emit_calls import _adopt_emitted_sig

    class _FakeGen:
        def __init__(self):
            self._emitted_sym_sigs = {'sym': ('MojoList *', ['MojoList *'])}
            self.func_param_types = {'sym': ['...']}
            self._mangled_signature_ctypes = {}

    gen = _FakeGen()
    _adopt_emitted_sig(gen, 'sym')
    yield 'sentinel in func_param_types survives adoption', (
        gen.func_param_types['sym'] == ['...'],
        gen.func_param_types['sym'])

    gen = _FakeGen()
    gen.func_param_types = {'sym': ['MojoList *']}
    gen._mangled_signature_ctypes = {'sym': ['...']}
    _adopt_emitted_sig(gen, 'sym')
    yield 'sentinel in the mangled signature survives adoption', (
        gen.func_param_types['sym'] == ['...'],
        gen.func_param_types['sym'])

    gen = _FakeGen()
    gen._emitted_sym_sigs = {'sym': ('char *', ['char *', 'MojoList *'])}
    gen.func_param_types = {'sym': ['char *', '...']}
    _adopt_emitted_sig(gen, 'sym')
    yield 'fixed parameter kept while the trailing sentinel is restored', (
        gen.func_param_types['sym'] == ['char *', '...'],
        gen.func_param_types['sym'])


def main():
    failures = []

    def check(what, ok, detail=''):
        if not ok:
            failures.append(f'{what}: {detail}')
        else:
            print(f'PASS  {what}')

    for what, (ok, detail) in _adopt_emitted_sig_keeps_sentinel():
        check(what, ok, detail)

    with tempfile.TemporaryDirectory() as tmpdir:
        lib_dir = os.path.join(tmpdir, 'lib')
        os.makedirs(lib_dir)

        # Module with *args function
        instr_py = os.path.join(lib_dir, 'instr.py')
        with open(instr_py, 'w') as f:
            f.write('def ex_cat(*parts) -> str:\n    return "".join(parts)\n')

        # Main module that imports and calls it
        main_py = os.path.join(tmpdir, 'main.py')
        with open(main_py, 'w') as f:
            f.write('from lib.instr import ex_cat\n\ndef use_cat(x: str) -> str:\n    return ex_cat(\'a\', x, \'b\')\n')

        # Compile
        c_code = _compile(open(main_py).read(), main_py)

        # Check the generated call uses packed form
        ok, detail = _check_packed_call(c_code, 'lib_instr_ex_cat')
        check('imported *args call packs arguments', ok, detail)

        # Also test fixed params + *args
        with open(instr_py, 'w') as f:
            f.write('def ex_cat(prefix: str, *parts) -> str:\n    return prefix + "".join(parts)\n')
        with open(main_py, 'w') as f:
            f.write('from lib.instr import ex_cat\n\ndef use_cat(x: str) -> str:\n    return ex_cat("start_", "a", x, "b")\n')

        c_code = _compile(open(main_py).read(), main_py)
        # The mangled name may or may not have a hash suffix
        m = re.search(r'char \* (lib_instr_ex_cat(?:_[0-9a-f]+)?) \(char \*, MojoList \*\)', c_code)
        if m:
            callee_name = m.group(1)
            ok, detail = _check_packed_call(c_code, callee_name, expected_num_args=2)
            check('imported fixed+*args call packs trailing arguments', ok, detail)
        else:
            failures.append('imported fixed+*args call: could not find callee symbol')

        # Verify gcc accepts it with -fgimple
        import subprocess
        with tempfile.NamedTemporaryFile(mode='w', suffix='.c', delete=False) as tf:
            tf.write(c_code)
            tf.flush()
            result = subprocess.run(
                ['gcc-mp-15', '-fgimple', '-fsyntax-only', '-I', os.path.join(HERE, 'runtime'), tf.name],
                capture_output=True,
                timeout=COMPILE_TIMEOUT_S
            )
        os.unlink(tf.name)
        if result.returncode != 0:
            failures.append(f'gcc -fgimple rejected the generated C: {result.stderr.decode()}')
        else:
            check('gcc -fgimple accepts generated C', True)

    if failures:
        for f in failures:
            print('FAIL ' + f)
        return 1
    print('PASS cross_module_vararg_call: imported *args function packs arguments correctly')
    return 0


if __name__ == '__main__':
    sys.exit(main())
