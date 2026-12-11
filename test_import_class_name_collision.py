#!/usr/bin/env python3
"""An imported name must resolve to the class the FROM-IMPORT brought in, not to
a same-named class in another module (bugs/CODEGEN_import_name_resolves_to_a_
same_named_class_elsewhere.md).

Two modules each define `class K` with different constructors. `main.py` does
`import m1` and `from m2 import K`, then calls the BARE `K(1, 2)`. The bare name
resolved through the shared, name-keyed struct tables, where `import m1` had
already registered `K` as m1's class (first-wins), so the call bound m1's
one-argument `__init__` and gcc rejected the unit:

    main.py:3:3: error: too many arguments to function 'm1_K___init__';
    expected 2, have 3

The fix records THIS module's own from-import homes
(`GimpleGen._own_imported_struct_home`) and resolves a bare constructor through
them, so `K` is m2's class and `m1.K` stays m1's. The check is behavioural:
the built binary must print what CPython prints.

Run directly: python3 test_import_class_name_collision.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {
    'm1.py': ('class K:\n    def __init__(self, a):\n        self.a = a\n'
              '\n\ndef make():\n    return K(7).a\n'),
    'm2.py': ('class K:\n    def __init__(self, a, b):\n        self.a = a\n'
              '        self.b = b\n'),
    'main.py': ('import m1\nfrom m2 import K\n'
                'print(K(1, 2).b)\n'
                'print(m1.K(5).a)\n'
                'print(m1.make())\n'),
}
PY = sys.executable


def main() -> int:
    failures = []
    with tempfile.TemporaryDirectory() as d:
        for name in FILES:
            with open(os.path.join(d, name), 'w') as f:
                f.write(FILES[name])
        expected = subprocess.run([PY, 'main.py'], cwd=d, capture_output=True, text=True)
        build = subprocess.run([PY, os.path.join(HERE, 'fire.py'), 'build', '-o', 'prog', 'main.py'],
                               cwd=d, capture_output=True, text=True)
        if build.returncode != 0:
            failures.append('build failed: ' + build.stderr[-800:])
        else:
            got = subprocess.run([os.path.join(d, 'prog')], capture_output=True, text=True)
            if got.stdout != expected.stdout:
                failures.append('output %r, python gives %r' % (got.stdout, expected.stdout))
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS a bare imported class name constructs the class the from-import bound')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
