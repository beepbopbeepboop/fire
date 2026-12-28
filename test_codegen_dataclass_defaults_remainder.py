#!/usr/bin/env python3
"""Regression cases for the remaining dataclass / class-attribute default defects.

Each case is one row (or one group of rows with a shared cause) from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md`. Run one case with

    python3 test_codegen_dataclass_defaults_remainder.py --case <name>

or all of them with no arguments. Every program is compiled, run, and compared
with CPython. Whole-program cases go through `compile_to_gimple(do_imports=True)`
(one file or a two-file import); per-file cases go through the multi-process
shape of `test_codegen_imported_method_none_return.run_per_file`.

Run under `python3 tools/memslot.py --gb 8 --label dc-defaults-rem --`.
"""

import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc  # noqa: E402
from test_codegen_imported_method_none_return import (  # noqa: E402
    RUNTIME_C, RUNTIME_DIR, run_per_file)
from test_gir_spread_static_literal_args import compile_two_files  # noqa: E402

HEAD = 'from dataclasses import dataclass\n'


def cpython_one(src: str) -> str:
    with tempfile.TemporaryDirectory(prefix='dc_rem_want_') as td:
        path = os.path.join(td, 'want.py')
        with open(path, 'w') as f:
            f.write(src)
        return subprocess.run([sys.executable, path], capture_output=True,
                              text=True, check=True).stdout


def check_one_file(src: str, want: str) -> None:
    got = compile_two_files('', src)
    assert got == want, f'one-file whole program: want {want!r}, got {got!r}'


def check_whole_two(helper: str, main_xdefn: str, want: str) -> None:
    got = compile_two_files(helper, main_xdefn)
    assert got == want, f'two-file whole program: want {want!r}, got {got!r}'


def check_per_file(name: str, files: dict, want: str) -> None:
    with tempfile.TemporaryDirectory(prefix='dc_rem_') as td:
        runtime_obj = os.path.join(td, 'fire_runtime.o')
        subprocess.run([find_gcc(), f'-I{RUNTIME_DIR}', '-c', RUNTIME_C,
                        '-o', runtime_obj], check=True)
        case_dir = os.path.join(td, 'case')
        os.makedirs(case_dir)
        run_per_file(name, files, want, case_dir, runtime_obj)


# ---------------------------------------------------------------- case 1 (row 2)

INT_DEFAULT_HELPER = HEAD + '''\
@dataclass
class D:
    x: int
    y: float = 2
'''
INT_DEFAULT_MAIN = '''\
from helper import D
print(D(1).y)
'''


def case_int_default_in_float_field() -> None:
    one = INT_DEFAULT_HELPER + '\nprint(D(1).y)\n'
    want = cpython_one(one)
    check_one_file(one, want)
    check_whole_two(INT_DEFAULT_HELPER, INT_DEFAULT_MAIN.replace('helper', 'xdefn'), want)
    check_per_file('int_default_in_float_field',
                   {'helper': INT_DEFAULT_HELPER, 'main': INT_DEFAULT_MAIN}, want)


# ------------------------------------------------------------- case 2 (rows 3/7/8)

def case_float_class_attributes() -> None:
    # Row 7: the class, not an instance.
    row7 = HEAD + '''\
@dataclass
class D:
    x: int
    y: float = 2.5
print(D.y)
'''
    check_one_file(row7, cpython_one(row7))
    # Row 8: a plain class, no decorator.
    row8 = '''\
class C:
    f = 2.5
print(C().f)
'''
    check_one_file(row8, cpython_one(row8))
    # Row 3: a float class attribute initialised from a module global.
    helper = HEAD + '''\
K = 1.25
@dataclass
class D:
    x: int
    y: float = K
'''
    main = '''\
from xdefn import D
print(D(1).y)
'''
    check_whole_two(helper, main, '1.25\n')


# ------------------------------------------------------------------ case 3 (row 4)

def case_cross_module_class_attr_rebound() -> None:
    helper = HEAD + '''\
@dataclass
class D:
    x: int
    y: int = 7
'''
    main = '''\
from xdefn import D
D.y = 9
print(D(1).y)
'''
    check_whole_two(helper, main, '7\n')


# ------------------------------------------------------------------ case 4 (row 9)

def case_imported_dataclass_module_alias_ctor() -> None:
    helper = HEAD + '''\
@dataclass
class D:
    x: int
    y: int = 7
'''
    main = '''\
import helper
d = helper.D(1)
print(d.x, d.y)
'''
    check_per_file('imported_dataclass_module_alias_ctor',
                   {'helper': helper, 'main': main}, '1 7\n')


# ----------------------------------------------------------------- case 5 (row 10)

def case_imported_dataclass_repr_eq() -> None:
    helper = HEAD + '''\
@dataclass
class D:
    x: int
    y: int = 2
'''
    main = '''\
from helper import D
print(D(1))
print(D(1) == D(1))
print(D(1) == D(2))
'''
    check_per_file('imported_dataclass_repr_eq',
                   {'helper': helper, 'main': main},
                   'D(x=1, y=2)\nTrue\nFalse\n')


# ----------------------------------------------------------------- case 6 (row 11)

def case_imported_function_none_argument() -> None:
    helper = HEAD + '''\
@dataclass
class D:
    x: int
    y: int | None = None

def show_none(v):
    print(v is None)

def is_none_list(v: list):
    print(v is None)
'''
    main = '''\
from helper import D, show_none, is_none_list
d = D(1)
v = d.y
show_none(v)
show_none(0)
show_none(None)
show_none(False)
show_none("x")
is_none_list(None)
is_none_list([1])
'''
    check_per_file('imported_function_none_argument',
                   {'helper': helper, 'main': main},
                   'True\nFalse\nTrue\nFalse\nFalse\nTrue\nFalse\n')


# --------------------------------------- case 6b (imported None parameter shapes)

def case_imported_reference_param_none() -> None:
    helper = '''\
def index_or_none(v):
    if v is None:
        return -1
    return v[0]
'''
    main = '''\
from helper import index_or_none
print(index_or_none(None))
print(index_or_none([7]))
'''
    check_per_file('imported_reference_param_none',
                   {'helper': helper, 'main': main}, '-1\n7\n')


def case_imported_printed_param_none() -> None:
    helper = '''\
def show_pair(a, b):
    print(a is None)
    print(b)
'''
    main = '''\
from helper import show_pair
show_pair(None, 0)
show_pair(0, None)
'''
    check_per_file('imported_printed_param_none',
                   {'helper': helper, 'main': main},
                   'True\n0\nFalse\nNone\n')


# ----------------------------------------------------------------- case 7 (row 12)

def case_global_list_augassign_read() -> None:
    src = '''\
N = [0]

def mk():
    N[0] += 1
    return 40 + N[0]

Y = mk()
print(Y)
print(N[0])
'''
    want = cpython_one(src)
    check_one_file(src, want)
    check_per_file('global_list_augassign_read', {'main': src}, want)


# ------------------------------------------------------------ case 8 (post_init)

def case_post_init_with_initvar() -> None:
    src = '''\
from dataclasses import dataclass, InitVar

@dataclass
class D:
    x: int
    scale: InitVar[int] = 2
    y: int = 0

    def __post_init__(self, scale):
        self.y = self.x * scale

print(D(3).y)
print(D(3, 4).y)
print(D(3))
print(D(3) == D(3, 2))
print(D(3) == D(3, 9))
print(D(3, scale=5).y)
print(D(x=4, y=1).y)
'''
    check_one_file(src, cpython_one(src))


CASES = {
    'int_default_in_float_field': case_int_default_in_float_field,
    'float_class_attributes': case_float_class_attributes,
    'cross_module_class_attr_rebound': case_cross_module_class_attr_rebound,
    'imported_dataclass_module_alias_ctor': case_imported_dataclass_module_alias_ctor,
    'imported_dataclass_repr_eq': case_imported_dataclass_repr_eq,
    'imported_function_none_argument': case_imported_function_none_argument,
    'imported_reference_param_none': case_imported_reference_param_none,
    'imported_printed_param_none': case_imported_printed_param_none,
    'global_list_augassign_read': case_global_list_augassign_read,
    'post_init_with_initvar': case_post_init_with_initvar,
}


def main() -> int:
    names = list(CASES)
    if len(sys.argv) >= 3 and sys.argv[1] == '--case':
        name = sys.argv[2]
        if name not in CASES:
            print(f'unknown case {name!r}; known: {", ".join(CASES)}')
            return 2
        names = [name]
    failed = 0
    for name in names:
        try:
            CASES[name]()
        except Exception as exc:  # noqa: BLE001 - a compile refusal is a failure
            failed += 1
            print(f'FAIL {name}: {exc}')
        else:
            print(f'PASS {name}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
