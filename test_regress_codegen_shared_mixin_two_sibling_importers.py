"""Regression: a mixin base imported by TWO sibling modules reaches both
subclasses' inherited methods (the Metal/Nvidia `Float8DeviceRefusals` shape).

A module is compiled once per closure, so a module imported by two siblings
contributes its StructDefs only to the importer that compiled it first.  The
second sibling's `_merge_struct_inheritance` then found no base in its view
and silently dropped every inherited method: `mb_EB__f8_init` was an implicit
declaration in the client unit (gcc error), which broke
`python3 fire.py build fire.py` (emit_nvidia.py after emit_metal.py).

Fix: `_merge_struct_inheritance(..., base_pool)` -- structs of modules compiled
earlier in the closure answer a base lookup the module's own view cannot.

Run:  python3 test_regress_codegen_shared_mixin_two_sibling_importers.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

FILES = {
    'mixm.py': '''class Mix:
    _backend = 'device'
    def _f8_init(self) -> None:
        self.params: dict = {}
    def _f8_check(self, x) -> bool:
        return x > 1
''',
    'ma.py': '''from mixm import Mix
class EA(Mix):
    def __init__(self):
        self.name = 'a'
        self._f8_init()
    def go(self, v):
        return self._f8_check(v)
''',
    'mb.py': '''from mixm import Mix
class EB(Mix):
    def __init__(self):
        self.name = 'b'
        self._f8_init()
    def go(self, v):
        return self._f8_check(v)
''',
    'main.py': '''from ma import EA
from mb import EB
a = EA()
b = EB()
print(a.go(3), b.go(0))
''',
}


def main() -> int:
    wd = tempfile.mkdtemp(prefix='mojo_mixin_siblings_')
    for n, t in FILES.items():
        with open(os.path.join(wd, n), 'w') as f:
            f.write(t)
    out = os.path.join(wd, 'main.out')
    r = subprocess.run([sys.executable, os.path.join(HERE, 'fire.py'), 'build',
                        os.path.join(wd, 'main.py'), '-o', out],
                       capture_output=True, text=True, timeout=900)
    log = (r.stdout or '') + (r.stderr or '')
    if r.returncode != 0 or 'implicit declaration' in log:
        print(f'FAIL  build rc={r.returncode}\n{log[-1500:]}')
        return 1
    run = subprocess.run([out], capture_output=True, text=True, timeout=60)
    if run.returncode != 0 or run.stdout.strip() != 'True False':
        print(f'FAIL  run rc={run.returncode} out={run.stdout!r}')
        return 1
    print('PASS  mixin inherited by classes in two sibling importers builds and runs')
    return 0


if __name__ == '__main__':
    sys.exit(main())
