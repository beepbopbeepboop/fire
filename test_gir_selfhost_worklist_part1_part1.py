#!/usr/bin/env python3
"""GIR self-host worklist part 1 part 1: the exception-descendant table must hold
deduplicated, sorted LISTS, not sets.

`_compute_exc_descendants` (mojo/middle/types.py) maps each exception name to every
name that inherits from it. Its values used to be `set`s, and the typed-`except`
consumers had to know that a set is a container that `sorted()` and iteration treat
differently; the self-hosted binary lowered one empty set to a NULL and `sorted`
segfaulted in `mojo_set_sorted` (self-hosted typed-except crash, GIR self-host worklist
part 1). The table is
now `dict[str, list[str]]`, each list sorted, duplicate-free, and containing its key.

Reference-side only (no self-hosted binary): it runs the table builder directly and
compiles a typed-except probe through `compile_to_gimple`.

Run:  python3 test_gir_selfhost_worklist_part1_part1.py
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from fire_compiler import StructDef  # noqa: E402
from mojo.middle.types import _compute_exc_descendants  # noqa: E402
import gimple_codegen  # noqa: E402

# A two-level user hierarchy plus a user class under a builtin exception.
HIERARCHY_DEFS = [
    StructDef(name='BaseError', fields=[], methods=[]),
    StructDef(name='SubError', fields=[], methods=[], bases=['BaseError']),
    StructDef(name='LeafError', fields=[], methods=[], bases=['SubError']),
    StructDef(name='MissingFile', fields=[], methods=[], bases=['FileNotFoundError']),
]

# The probe: a typed `except BaseError:` over a raised subclass.
PROBE_SRC = '''class BaseError(Exception):
    def __init__(self, msg):
        self.msg = msg

class SubError(BaseError):
    def __init__(self, msg):
        self.msg = msg

def main():
    try:
        raise SubError("x")
    except BaseError:
        print("caught")

main()
'''


class ExcDescendantTableShape(unittest.TestCase):
    def setUp(self):
        self.table = _compute_exc_descendants(HIERARCHY_DEFS)

    def test_values_are_lists_sorted_and_deduplicated(self):
        self.assertIsInstance(self.table, dict)
        for key, value in self.table.items():
            self.assertIsInstance(value, list, f'{key!r} maps to {type(value).__name__}')
            self.assertEqual(value, sorted(set(value)),
                             f'{key!r}: not sorted and duplicate-free: {value!r}')
            self.assertIn(key, value, f'{key!r} does not contain itself: {value!r}')

    def test_user_hierarchy_is_transitive(self):
        self.assertEqual(self.table['BaseError'], ['BaseError', 'LeafError', 'SubError'])
        self.assertEqual(self.table['SubError'], ['LeafError', 'SubError'])
        self.assertEqual(self.table['LeafError'], ['LeafError'])

    def test_builtin_ancestor_lists_user_and_builtin_descendants(self):
        self.assertIn('FileNotFoundError', self.table['OSError'])
        self.assertIn('MissingFile', self.table['OSError'])
        self.assertIn('MissingFile', self.table['FileNotFoundError'])


class TypedExceptProbe(unittest.TestCase):
    def test_typed_except_emits_no_mojo_set_sorted(self):
        c_src = gimple_codegen.compile_to_gimple(PROBE_SRC, filename='typed_except.mojo')
        self.assertNotIn('mojo_set_sorted(', c_src)


if __name__ == '__main__':
    unittest.main()
