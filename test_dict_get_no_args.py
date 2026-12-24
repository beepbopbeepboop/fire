#!/usr/bin/env python3
"""Pin: a zero-argument `.get()` is not evidence that a parameter is a dict.

`dict.get` requires a key, so `b.get()` on a real dict is a TypeError. The
call therefore names a struct method (or the program is broken), and must not
make an untyped parameter `MojoDict *`. Before the fix, `_infer_param_types`
counted every `.get()` as dict evidence, so

    # helper.py: class Box with get(self) returning self.w
    # mid.py:    def val(b): return b.get()
    # main.py:   print(val(Box(3)))

compiled per file with `mid_val (MojoDict * b)` and returned 0 where CPython
prints 3.

Two layers, both required:
  * unit: `_infer_param_types` over the call shapes. The zero-argument
    `.get()` / `.setdefault()` must not infer a dict, while the calls that ARE
    dict-only evidence (`.get(k)`, `.setdefault(k)`, `.items()`) still do.
  * per file: the Box program is built one module at a time, linked, run, and
    compared with CPython (the same harness as
    test_codegen_imported_method_none_return.py).

Run: python3 tools/memslot.py --gb 8 --label dict-get-no-args -- \
         python3 test_dict_get_no_args.py
"""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from fire_compiler import Parser, py_tokenize, FunctionDef
# `mojo.middle.infra_infer` must NOT be the first `mojo.middle` module this
# process imports: calls_shared -> funcs_shared -> cross_module -> calls_shared
# is an import cycle whose last edge is a from-import of a name calls_shared
# has not defined yet, so entering it through infra_infer raises ImportError
# (filed as bugs/COMPILE_FAIL_mojo_middle_import_cycle.md). Importing
# cross_module first resolves the cycle — the same pattern as
# test_ownership_destruct.py, which loads gimple_codegen first for the same
# reason.
import mojo.middle.cross_module  # noqa: F401
from mojo.middle.infra_infer import _infer_param_types
from test_codegen_imported_method_none_return import run_per_file


class _GenStub:
    _current_filename = 'mid.py'
    struct_field_types = {}
    func_return_types = {}
    _param_usage_scan_cache = {}
    _inferred_param_types = {}
    _local_cname_map = None
    _type_aliases = None
    _materialize_generic_struct_mentions = None
    _c_kw_struct_renames = {}
    _func_param_names = {}
    _KNOWN_SIGS = {}
    do_imports = False
    link_imports = False
    _iter_list_guess = {}
    _callsite_tagged_params = {}


def _inferred_b(body: str):
    src = f'def val(b):\n    return b.{body}\n'
    mod = Parser(py_tokenize(src)).parse_module()
    func = [n for n in mod if isinstance(n, FunctionDef)][0]
    return _infer_param_types(_GenStub(), func, owner_struct=None).get('b')


def test_zero_arg_dict_methods_are_not_dict_evidence():
    assert _inferred_b('get()') != 'MojoDict *', _inferred_b('get()')
    assert _inferred_b('setdefault()') != 'MojoDict *', _inferred_b('setdefault()')


def test_dict_only_calls_with_their_arguments_are_still_dict_evidence():
    assert _inferred_b("get('k')") == 'MojoDict *', _inferred_b("get('k')")
    assert _inferred_b("setdefault('k')") == 'MojoDict *', _inferred_b("setdefault('k')")
    assert _inferred_b('items()') == 'MojoDict *', _inferred_b('items()')


HELPER = '''
class Box:
    def __init__(self, w):
        self.w = w

    def get(self):
        return self.w
'''

MID = '''
def val(b):
    return b.get()
'''

MAIN = '''
from helper import Box
from mid import val
print(val(Box(3)))
'''


def test_box_get_per_file_matches_cpython():
    with tempfile.TemporaryDirectory() as td:
        run_per_file('box-get-no-args', {'helper': HELPER, 'mid': MID, 'main': MAIN},
                     '3\n', td)


def main() -> int:
    test_zero_arg_dict_methods_are_not_dict_evidence()
    test_dict_only_calls_with_their_arguments_are_still_dict_evidence()
    test_box_get_per_file_matches_cpython()
    print('PASS: a zero-argument .get()/.setdefault() is not dict evidence; '
          'dict-only calls with arguments still are; the Box.get program builds '
          'per file and matches CPython')
    return 0


if __name__ == '__main__':
    sys.exit(main())
