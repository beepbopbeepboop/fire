#!/usr/bin/env python3
"""`alias.GLOBAL.method()` in the compiler's own sources reads the global.

The self-host sibling-alias rewrite drops the qualifier because the middle name
is usually a module or class. A global variable has no bare name in the
importing module, so it was read as a constant 0 (`_mlmod._module_loader
.resolve_module_path(mod)`, `_coro._CALLSITE_PARAM_KINDS.get(...)`).

The rewrite applies only inside a tree holding `fire_compiler.py` and only to
the compiler's module names, so a three-file fake tree reproduces it without
compiling the compiler."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))

LOADER = '''\
class Loader:
    def path(self, m):
        return m + ".py"


_loader = Loader()
_TABLE = {"a": 1}
'''

MAIN = '''\
def f(mod):
    import module_loader as _h
    return _h._loader.path(mod), _h._TABLE.get("a", 0)


def main():
    print(f("q"))


main()
'''


class AliasGlobalMethodCall(unittest.TestCase):
    def test_no_global_is_read_as_zero(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in (('fire_compiler.py', ''), ('module_loader.py', LOADER),
                               ('m.py', MAIN)):
                with open(os.path.join(d, name), 'w') as f:
                    f.write(text)
            r = subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full', 'm.py'],
                               cwd=d, capture_output=True, text=True, timeout=600)
            with open(os.path.join(d, 'm.ci')) as f:
                c_code = f.read()
            self.assertEqual(r.returncode, 0, r.stderr[-2000:])
            self.assertNotIn('ct param or undeclared', c_code)
            self.assertIn('_module_loader_globals._loader', c_code)
            self.assertIn('_module_loader_globals._TABLE', c_code)


if __name__ == '__main__':
    unittest.main()
