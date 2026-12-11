"""Regression (generator `os.fwalk` case, test_gimple_generator_runner.py
`generator_os_fwalk_fd_relative_walk`): `sys.audit(...)` in a compiled generator body.

`os.fwalk` is a generator whose body begins with `sys.audit("os.fwalk", ...)`.
The ordinary (GIMPLE) path lowers `sys.audit` to a no-op that evaluates its
arguments and yields 0 (emit_calls.py). The generator/coroutine C++ body path
(cpp_core.py `_cpx_call_member`) had no such arm, so it refused the whole
generator with `sys.audit(...) is not supported ... (only sys.exception() is
lowered)`, and `test_gimple_generator_runner.py`'s fwalk case failed.

Pinned to MOJO_CORO=cpp (the C++20 body path is the one under test; the
default stack-switch backend compiles this shape already).

Before the fix: case (a) refuses with that message.

Cases:
  (a) a generator whose body calls `sys.audit(event, value)` compiles, and the
      emitted C++ contains no `.audit(` member call.
  (b) the call's arguments are still evaluated (a call inside them is emitted).

Run:  python3 test_regress_codegen_sys_audit_generator.py
"""
import os
import sys

# The C++20 generator body path (cpp_core.py) is the one under test; the
# default stack-switch backend never reaches it.
os.environ['MOJO_CORO'] = 'cpp'

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen

CASE_A = r'''import sys

def walk(top, topdown):
    sys.audit("os.fwalk", top, topdown)
    yield top

def main():
    for x in walk("a", True):
        pass
'''

CASE_B = r'''import sys

def note(v):
    return v

def walk(top):
    sys.audit("os.fwalk", note(top))
    yield top

def main():
    for x in walk("a"):
        pass
'''

CASE_C = r'''import sys

def note(v):
    return v

def plain(top):
    sys.audit("os.fwalk", note(top))
    return top

def main():
    x = plain("a")
'''

_PASS = 0
_FAIL = 0


def check(name, cond, detail=''):
    global _PASS, _FAIL
    if cond:
        print(f'PASS  {name}')
        _PASS += 1
    else:
        print(f'FAIL  {name}  {detail}')
        _FAIL += 1


def _compile_cpp(src, name):
    try:
        _c, cpp = gimple_codegen.compile_to_gimple_with_cpp(src, filename=name)
        return cpp or '', None
    except Exception as e:  # refusal or crash: both are failures here
        return '', f'{type(e).__name__}: {e}'


def test_sys_audit_in_generator_compiles():
    cpp, err = _compile_cpp(CASE_A, 'sys_audit_a.mojo')
    check('(a) sys.audit() in a generator compiles',
          err is None and bool(cpp),
          err or 'no C++ emitted')
    check('(a) no `.audit(` member call in the C++',
          '.audit(' not in cpp, 'found an unlowered sys.audit() call')


def test_sys_audit_arguments_still_evaluated():
    cpp, err = _compile_cpp(CASE_B, 'sys_audit_b.mojo')
    check('(b) sys.audit() with a call argument compiles',
          err is None and bool(cpp), err or 'no C++ emitted')
    check('(b) the argument call is still emitted',
          'note(' in cpp or 'note_' in cpp,
          'argument call to note() missing from the C++')


def test_sys_audit_ordinary_path_still_lowers():
    # The shared predicate also drives the ordinary (GIMPLE) lowering: a plain
    # function's sys.audit must still compile, with its argument evaluated and
    # no audit member call left in the output.
    try:
        gimple, _cpp = gimple_codegen.compile_to_gimple_with_cpp(CASE_C, filename='sys_audit_c.mojo')
        err = None
    except Exception as e:
        gimple, err = '', f'{type(e).__name__}: {e}'
    check('(c) sys.audit() in a plain function compiles',
          err is None and bool(gimple), err or 'no GIMPLE emitted')
    check('(c) no `.audit(` member call in the ordinary output',
          '.audit(' not in gimple, 'found an unlowered sys.audit() call')
    check('(c) the argument call is still emitted',
          'note(' in gimple or 'note_' in gimple,
          'argument call to note() missing from the ordinary output')


def run_all():
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            try:
                fn()
            except Exception as e:
                check(name, False, f'exception: {e}')
    print(f'\nResults: {_PASS} passed, {_FAIL} failed')
    return _FAIL == 0


if __name__ == '__main__':
    ok = run_all()
    sys.exit(0 if ok else 1)
