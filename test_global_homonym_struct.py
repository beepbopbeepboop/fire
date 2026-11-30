#!/usr/bin/env python3
"""Two modules declare a module global of the SAME name with DIFFERENT types, and one
imports the other: each module's own global must keep its own type (bugs/GIR_type_solver_precision.md,
step 4b; the same shape as `sty.BOOL` vs `mojo/ir/types.py`'s `BOOL`).

Before the fix, the importing module's owner conclusion for `BOX` deferred to the shared cdecl the
imported module had written (`Tag *`), so the importer's store cast its `Box *` value to `Tag *`
and gcc rejected the translation unit. The check: the built binary prints what `python3 main.py`
prints.

The matrix covers every KIND PAIR a homonym can be, because each one takes a different rule of
`GimpleGen._own_overlay_global_ctype` and the ones left uncovered were the ones that stayed wrong
(bugs/CODEGEN_global_c_type_depends_on_shared_state.md):

    BOX    struct pointer vs struct pointer    (rule 5: the owner's pointer wins)
    NAME   container vs scalar                 (rules 2/4: own scalar wins, own container boxes)
    COUNT  narrow scalar vs struct pointer     (rule 2's 2026-11-30 widening: `int` is not a
                                                py-scalar name, and the fall-through used to
                                                store a `Tag *` into an `int` field)
    GROW   struct pointer vs scalar            (rule 3's 2026-11-30 narrowing: the shared
                                                `int64_t` used to re-type the owner's pointer)

Run directly: python3 test_global_homonym_struct.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = {
    'main.py': ('import a\nimport b\nprint(a.box_n())\nprint(b.box_s())\n'
                'print(a.name_len())\nprint(b.name_text())\n'
                'print(a.count_i())\nprint(b.count_s())\n'
                'print(a.grow_n())\nprint(b.grow_i())\n'),
    # `BOX` (struct) and `NAME` (container) in a; the same names with other types in b.
    # `COUNT` is a narrow `int` here and a struct pointer there; `GROW` the other way round.
    'a.py': ('class Box:\n    def __init__(self, n):\n        self.n = n\n'
             'BOX: Box = Box(1)\nNAME: list = [1, 2]\nCOUNT: int = 3\n'
             'GROW: Box = Box(7)\n'
             'def box_n():\n    return BOX.n\n'
             'def name_len():\n    return len(NAME)\n'
             'def count_i():\n    return COUNT\n'
             'def grow_n():\n    return GROW.n\n'
             'import b\n'),
    'b.py': ('class Tag:\n    def __init__(self, s):\n        self.s = s\n'
             'BOX: Tag = Tag("y")\nNAME: str = "yy"\nCOUNT: Tag = Tag("z")\n'
             'GROW: int = 9\n'
             'def box_s():\n    return BOX.s\n'
             'def name_text():\n    return NAME\n'
             'def count_s():\n    return COUNT.s\n'
             'def grow_i():\n    return GROW\n'),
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
        print('PASS homonym module globals keep their own types '
              '(struct, container, narrow scalar, and the pointer-vs-scalar pair)')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
