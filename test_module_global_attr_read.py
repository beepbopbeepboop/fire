#!/usr/bin/env python3
"""A struct-typed module global read through its module: `print(a.BOX.n)`.

the module-global attribute-read bug (run-time AttributeError). The global's type comes from its annotation
(`BOX: Box = Box(1)`), so the module-attribute read is a static read of the global's field. Before the
fix the global had no type in the importing module and the read fell back to a dynamic getattr that
raised `AttributeError: BOX` at run time.

Run directly: python3 test_module_global_attr_read.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {
    'main.py': 'import a\nprint(a.BOX.n)\nprint(a.X)\n',
    'a.py': ('class Box:\n    def __init__(self, n):\n        self.n = n\n'
             'BOX: Box = Box(1)\nX: int = 5\n'),
}
PY = sys.executable


def _classifier_helper_failures() -> list:
    """Pin the text scan the link-mode classifier uses to decide whether a
    bare `import M` + `M.NAME` read should inline M.

    Annotated globals and unannotated literal globals are decidable DATA
    globals; a factory call (`g = _mk()`) is deliberately not -- that shape
    stays on the loud dispatch refusal pinned in test_link_mode's
    `nested_def_is_not_a_module_level_fn_export`, and inlining for it would
    change that refusal's mechanism without making the read work."""
    from mojo.middle.types import source_declares_global

    cases = [
        ('BOX: Box = Box(1)\n', 'BOX', True),
        ('X: int = 5\n', 'X', True),
        ('X = 5\n', 'X', True),
        ("NAME = 'x'\n", 'NAME', True),
        ('g = _mk()\n', 'g', False),
        ('g = other\n', 'g', False),
        ('    X = 5\n', 'X', False),
        ('X += 1\n', 'X', False),
        ('BOXES = 1\n', 'BOX', False),
        ('X = Nonex\n', 'X', False),
    ]
    failures = []
    for text, name, want in cases:
        got = source_declares_global(text, name)
        if got != want:
            failures.append(
                'source_declares_global(%r, %r) = %r, want %r'
                % (text, name, got, want))
    return failures


def main() -> int:
    failures = _classifier_helper_failures()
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
            if got.returncode != 0 or got.stdout != expected.stdout:
                failures.append('output %r (exit %d), python gives %r' % (got.stdout, got.returncode, expected.stdout))
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS module.GLOBAL.field reads the struct global statically')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
