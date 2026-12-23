#!/usr/bin/env python3
"""A part that only CONTAINS a weak 'unavailable' stub is never dropped.

`_drop_unreferenced_unimpl_stubs` removes stub definitions nothing names. A part
can be a whole imported module's C holding such a stub among its own
definitions; claiming that part dropped the module, and the self-build emitted
5 of 101 source files (19163 gcc errors on undeclared string literals).
"""
import unittest

from mojo.backend_gimple.module_gen import (_drop_unreferenced_unimpl_stubs,
                                            _gmh_guarded_stub)


class WeakStubDrop(unittest.TestCase):
    def test_a_lone_unreferenced_stub_is_dropped(self):
        stub = _gmh_guarded_stub('iter', 'int64_t iter (int64_t);')
        self.assertEqual(_drop_unreferenced_unimpl_stubs([stub]), [])

    def test_a_referenced_stub_is_kept(self):
        stub = _gmh_guarded_stub('iter', 'int64_t iter (int64_t);')
        parts = [stub, 'void user (void) { iter (0); }']
        self.assertEqual(_drop_unreferenced_unimpl_stubs(parts), parts)

    def test_a_module_holding_a_stub_is_kept(self):
        module = (_gmh_guarded_stub('iter', 'int64_t iter (int64_t);')
                  + '\nvoid module_body (void)\n{\n  return;\n}\n')
        self.assertEqual(_drop_unreferenced_unimpl_stubs([module]), [module])


if __name__ == '__main__':
    unittest.main()
