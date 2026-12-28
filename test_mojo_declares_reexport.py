#!/usr/bin/env python3
"""`_mojo_declares` must recognize re-exported names, not only direct defs.

Regression for the stdlib-syntax-quick-bench-math gate failure: a package
`__init__.mojo` that re-exports a name via `from .mod import (..., name, ...)`
declares that name for callers, but the declaration-only scan missed it and
the compiler then rejected `pkg.name(...)` as "no declaration". The real case
was `std.math.exp` re-exported by `std/math/__init__.mojo`.
"""

import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from mojo.backend_gimple.emit_methods import _mojo_declares


class TestMojoDeclaresReexport(unittest.TestCase):
    def _check(self, src, name):
        fd, path = tempfile.mkstemp(suffix='.mojo')
        try:
            with os.fdopen(fd, 'w') as f:
                f.write(src)
            return _mojo_declares(path, name)
        finally:
            os.unlink(path)

    def test_direct_def(self):
        self.assertTrue(self._check('def exp(x: Int) -> Int:\n    return x\n', 'exp'))

    def test_direct_struct(self):
        self.assertTrue(self._check('struct Foo:\n    var x: Int\n', 'Foo'))

    def test_multiline_reexport(self):
        # The std/math/__init__.mojo shape: a parenthesized re-export list.
        src = (
            'from .math import (\n'
            '    acos,\n'
            '    exp,\n'
            '    exp2,\n'
            ')\n'
        )
        self.assertTrue(self._check(src, 'exp'))
        self.assertTrue(self._check(src, 'exp2'))
        self.assertTrue(self._check(src, 'acos'))

    def test_single_line_reexport(self):
        self.assertTrue(self._check('from .math import exp, sin, cos\n', 'exp'))
        self.assertTrue(self._check('from .math import exp\n', 'exp'))

    def test_aliased_reexport(self):
        self.assertTrue(self._check('from .math import exp as my_exp\n', 'my_exp'))

    def test_absent_name(self):
        src = 'from .math import (\n    acos,\n    exp2,\n)\n'
        self.assertFalse(self._check(src, 'exp'))

    def test_no_prefix_false_positive(self):
        # `exp` must not match inside `exp2`.
        src = 'from .math import (\n    exp2,\n    expm1,\n)\n'
        self.assertFalse(self._check(src, 'exp'))

    def test_missing_file(self):
        self.assertFalse(_mojo_declares('/no/such/file.mojo', 'exp'))


if __name__ == '__main__':
    unittest.main()
