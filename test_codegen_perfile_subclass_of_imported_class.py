#!/usr/bin/env python3
"""Pin: per file, a subclass of an imported class HAS its base's members.

`class Sub(Box)` where `Box` is defined in another file: per file
(`do_imports=False`) the merge had no StructDef for `Box`, so `Sub` got
neither `Box`'s fields nor its methods — `Sub(3)` ran no `__init__` and
`b.read()` raised `AttributeError`.

The fix (design B; CODEGEN_perfile_subclass_of_imported_class.md deleted with the fix — this file is its pin):
the importer builds a base pool from the defining module's parsed source
(`emit_infra._per_file_base_structdefs`), the merge grafts fields and
methods from it, and each grafted method whose body belongs to a FOREIGN
`.py` home is emitted in the importer as a FORWARDER to the definer's own
symbol (`helper_Box_read`), never recompiled in the importer's scope — a
body is written against its home module's globals, functions and classes,
so compiling it across the file boundary is wrong by construction.

Each case is built the way `build_stdlib_dylib.compile_module_to_c` builds
a dylib module (its own translation unit), gcc `-fgimple`, linked against
`runtime/fire_runtime.c`, RUN, and compared with CPython on the same two
(or three) files, via the same `run_per_file` harness as
test_codegen_imported_method_none_return.py.

Run: python3 tools/memslot.py --gb 8 --label perfile-subclass -- \
     python3 test_codegen_perfile_subclass_of_imported_class.py
"""

import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_codegen_imported_method_none_return import run_per_file  # noqa: E402

# name -> (files {module: source, main last}, expected stdout)
CASES = {
    # The doc's measured program: an inherited method, an inherited field
    # written by the inherited __init__, and the subclass's own method.
    'inherited_method_and_field': (
        {'helper':
         'class Box:\n'
         '    def __init__(self, w):\n'
         '        self.w = w\n'
         '    def read(self):\n'
         '        return self.w\n',
         'main':
         'from helper import Box\n'
         '\n'
         'class Sub(Box):\n'
         '    def dbl(self):\n'
         '        return self.w * 2\n'
         '\n'
         'b = Sub(3)\n'
         'print(b.read(), b.w, b.dbl())\n'},
        '3 3 6\n',
    ),
    # An inherited method that reads a HOME-MODULE global: the body must not
    # be compiled in the importer (where SCALE is unbound and reads 0).
    'inherited_method_reads_home_global': (
        {'helper':
         'SCALE = 10\n'
         '\n'
         'class Box:\n'
         '    def __init__(self, w):\n'
         '        self.w = w\n'
         '    def scaled(self):\n'
         '        return self.w * SCALE\n',
         'main':
         'from helper import Box\n'
         '\n'
         'class Sub(Box):\n'
         '    pass\n'
         '\n'
         'print(Sub(3).scaled())\n'},
        '30\n',
    ),
    # An inherited method that calls a HOME-MODULE free function.
    'inherited_method_calls_home_function': (
        {'helper':
         'def g(x):\n'
         '    return x + 1\n'
         '\n'
         'class Box:\n'
         '    def __init__(self, w):\n'
         '        self.w = w\n'
         '    def r(self):\n'
         '        return g(self.w)\n',
         'main':
         'from helper import Box\n'
         '\n'
         'class Sub(Box):\n'
         '    pass\n'
         '\n'
         'print(Sub(3).r())\n'},
        '4\n',
    ),
    # An inherited method that constructs a HOME-MODULE class.
    'inherited_method_constructs_home_class': (
        {'helper':
         'class Inner:\n'
         '    def __init__(self):\n'
         '        self.k = 7\n'
         '\n'
         'class Box:\n'
         '    def __init__(self, w):\n'
         '        self.w = w\n'
         '    def mk(self):\n'
         '        return Inner()\n',
         'main':
         'from helper import Box\n'
         '\n'
         'class Sub(Box):\n'
         '    pass\n'
         '\n'
         'print(Sub(3).mk().k)\n'},
        '7\n',
    ),
    # A float field through the inherited __init__: the merged layout must
    # carry the double slot, not erase it to int64_t.
    'float_field_through_inherited_init': (
        {'helper':
         'class Box:\n'
         '    def __init__(self, w, h):\n'
         '        self.w = w\n'
         '        self.h = h\n',
         'main':
         'from helper import Box\n'
         '\n'
         'class Sub(Box):\n'
         '    pass\n'
         '\n'
         'b = Sub(3.0, 1.5)\n'
         'print(b.w, b.h)\n'},
        '3.0 1.5\n',
    ),
    # Two levels across two files: helper defines Box, main's Sub extends
    # Mid(Box) defined in the same importer — the chain must merge fully.
    'two_level_chain_two_files': (
        {'helper':
         'class Box:\n'
         '    def __init__(self, w):\n'
         '        self.w = w\n'
         '    def read(self):\n'
         '        return self.w\n',
         'main':
         'from helper import Box\n'
         '\n'
         'class Mid(Box):\n'
         '    pass\n'
         '\n'
         'class Sub(Mid):\n'
         '    def dbl(self):\n'
         '        return self.w * 2\n'
         '\n'
         'b = Sub(3)\n'
         'print(b.read(), b.dbl())\n'},
        '3 6\n',
    ),
}


def test_perfile_subclass_of_imported_class():
    for name, (files, want) in CASES.items():
        with tempfile.TemporaryDirectory() as td:
            run_per_file(name, files, want, td)


def main() -> int:
    test_perfile_subclass_of_imported_class()
    print(f'PASS: per file, a subclass of an imported class has its '
          f'base\'s fields and methods ({len(CASES)} programs linked and '
          f'run, each compared with CPython)')
    return 0


if __name__ == '__main__':
    sys.exit(main())