#!/usr/bin/env python3
"""Regression: `raise Cls(...)` must lower to an allocation of `Cls` followed by
`mojo_exc_obj_set` and `mojo_raise`, wherever the raise sits.

Reported from a fire.py whole-closure build as gcc `expected expression before
'(' token` at `raise _OptionalUnitFailed(...)` inside a nested function
(driver.py:181) and at `raise ReturnValue(value, node)` inside a method
(myinterpreter.py). Neither reproduces on this tree: both whole files lower
with zero `<<< error >>>` lines, and the three shapes below each lower correctly. This test pins them so a regression in any one of the
three is caught here rather than in a whole-closure build:

  (a) a same-module class raised from a NESTED function;
  (b) a same-module class raised from a METHOD;
  (c) a class IMPORTED from a sibling module, raised from a method.

For each, the generated C must (1) pass gcc's GIMPLE parse (the failure mode
in the report is a gcc error, so this is the real check), (2) allocate the
class (`_alloc_<Cls> ()`) before the raise, and (3) set the exception object
and raise: `mojo_exc_obj_set (...)` then `mojo_raise ()`.

Run:  python3 test_gimple_raise_exception_class.py
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc                       # noqa: E402
from gimple_codegen import compile_to_gimple            # noqa: E402

GCC = find_gcc()
RUNTIME = os.path.join(HERE, 'runtime')

# The driver.py shape: an Exception subclass whose __init__ takes one message
# and forwards it to the base class, raised with a call as its argument.
FAILED_CLS = (
    'class _Failed(Exception):\n'
    '    def __init__(self, message):\n'
    '        super().__init__(message)\n'
    '        self.message = message\n'
    'def describe(n: Int) -> String:\n'
    '    return "unit " + String(n)\n'
)

# The myinterpreter.py shape: a two-argument exception class with defaults,
# raised from a method of a struct.
RET_CLS = (
    'class ReturnValue(Exception):\n'
    '    def __init__(self, value=None, node=None):\n'
    '        self.value = value\n'
    '        self.node = node\n'
)

CASE_NESTED = FAILED_CLS + (
    'def compile_unit(unit: Int) raises -> Int:\n'
    '    def build_fn() raises -> Int:\n'
    '        raise _Failed(describe(unit))\n'
    '    return build_fn()\n'
    'def main() raises:\n'
    '    _ = compile_unit(1)\n'
)

CASE_METHOD = RET_CLS + (
    'struct Interp:\n'
    '    var n: Int\n'
    '    def execute(self, value: Int) raises:\n'
    '        raise ReturnValue(value + 1, self.n)\n'
    'def main() raises:\n'
    '    var i = Interp(1)\n'
    '    i.execute(2)\n'
)

CASE_IMPORTED_METHOD = {
    'errs.py': FAILED_CLS,
    'entry.py': (
        'from errs import _Failed\n'
        'struct Runner:\n'
        '    var n: Int\n'
        '    def go(self) raises:\n'
        '        raise _Failed("from " + String(self.n))\n'
        'def main() raises:\n'
        '    var r = Runner(1)\n'
        '    r.go()\n'
    ),
}


def _gcc_parses(c_src: str) -> tuple[bool, str]:
    with tempfile.NamedTemporaryFile(suffix='.c', mode='w', delete=False) as f:
        f.write(c_src)
        path = f.name
    try:
        r = subprocess.run(
            [GCC, '-fgimple', '-fsyntax-only', '-x', 'c', f'-I{RUNTIME}', path],
            capture_output=True, text=True,
        )
        return r.returncode == 0, r.stderr
    finally:
        os.unlink(path)


def _raise_sites_ok(c_src: str, cls: str) -> tuple[bool, str]:
    """Each `mojo_raise ()` must be preceded by the class allocation and an
    `mojo_exc_obj_set` in the raise that leads to it."""
    lines = c_src.splitlines()
    alloc = f'_alloc_{cls} ()'
    if not any(alloc in l for l in lines):
        return False, f'no allocation `{alloc}` in the generated C'
    if any('<<< error' in l for l in lines):
        return False, 'generated C contains an error placeholder'
    sites = [i for i, l in enumerate(lines) if 'mojo_raise ()' in l]
    if not sites:
        return False, 'no `mojo_raise ()` emitted'
    for i in sites:
        # The allocation and the object set sit in the same raise statement,
        # but `#line` markers and the ctor call sit between them, so the
        # window is generous; it still ends at this raise, so an allocation
        # from an earlier, unrelated raise cannot satisfy it.
        window = '\n'.join(lines[max(0, i - 40):i])
        if 'mojo_exc_obj_set' not in window:
            return False, f'mojo_raise at line {i + 1} has no preceding mojo_exc_obj_set'
        if alloc not in window:
            return False, f'mojo_raise at line {i + 1} has no preceding allocation'
    return True, ''


def _check(name, c_src, cls, problems):
    ok, stderr = _gcc_parses(c_src)
    if not ok:
        problems.append(f'{name}: gcc rejects the generated C:\n      '
                        + '\n      '.join(stderr.splitlines()[:6]))
    good, why = _raise_sites_ok(c_src, cls)
    if not good:
        problems.append(f'{name}: {why}')


def run_tests() -> bool:
    problems = []

    c_nested = compile_to_gimple(CASE_NESTED)
    _check('nested_function_same_module', c_nested, '_Failed', problems)

    c_method = compile_to_gimple(CASE_METHOD)
    _check('method_same_module', c_method, 'ReturnValue', problems)

    with tempfile.TemporaryDirectory() as td:
        for rel, body in CASE_IMPORTED_METHOD.items():
            with open(os.path.join(td, rel), 'w') as f:
                f.write(body)
        entry = os.path.join(td, 'entry.py')
        c_imp = compile_to_gimple(CASE_IMPORTED_METHOD['entry.py'],
                                  do_imports=True, filename=entry)
        _check('method_imported_class', c_imp, '_Failed', problems)

    if problems:
        print('FAIL  raise_exception_class_lowering')
        for p in problems:
            print(f'      {p}')
        return False
    print('PASS  raise_exception_class_lowering (nested function, method, imported class)')
    return True


if __name__ == '__main__':
    sys.exit(0 if run_tests() else 1)
