#!/usr/bin/env python3
"""An imported class is constructed as itself, through either spelling.

Case 1 (`collision`): an imported name must resolve to the class the FROM-IMPORT
brought in, not to a same-named class in another module (the `from m2 import K`
beside `import m1` constructor bug).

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

Case 2 (`module_attr_global`): the module-attribute spelling, `q = a.Queue()`,
must keep the constructor's STRUCT POINTER type when the result is bound to a
module global (doc/TYPE_SOLVER.md, the 2026-12-10 S3-methods Status).
`_quick_type` had no answer for a `mod.Class(...)` callee (`_module_attr_call_
return_type` only resolved module FUNCTIONS), so the global's declared C field
was `int64_t` even though the constructor itself lowered correctly. `q.add("a")`
then read a word receiver, and `emit_methods._lower_method_call`'s int-word
container arm coerced it to `MojoSet *` by the method NAME (`add` is in its
int-word container list), calling `mojo_set_add_str` on a `Queue *`: the binary
aborted with exit 134
(`BUG_IN_CLIENT_OF_LIBMALLOC_POINTER_BEING_FREED_WAS_NOT_ALLOCATED`) before
printing anything. The estimator now types the constructor through the same
class test the lowering uses, and the program prints what CPython prints.

Case 3 (`dyn_join_method`): a dyn word, a join of two class pointers, is not a
container just because a method is NAMED like one. `x.add("z")` on the join
dispatches on the word's runtime kind (`_lmc_dyn_word_container_split`), so the
instance's own method runs.

Case 4 (`dyn_join_set`): the container side of that split. A dyn word whose
runtime kind is a set still reaches the set's methods.

Run directly: python3 test_import_class_name_collision.py
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

COLLISION_FILES = {
    'm1.py': ('class K:\n    def __init__(self, a):\n        self.a = a\n'
              '\n\ndef make():\n    return K(7).a\n'),
    'm2.py': ('class K:\n    def __init__(self, a, b):\n        self.a = a\n'
              '        self.b = b\n'),
    'main.py': ('import m1\nfrom m2 import K\n'
                'print(K(1, 2).b)\n'
                'print(m1.K(5).a)\n'
                'print(m1.make())\n'),
}

MODULE_ATTR_GLOBAL_FILES = {
    'a.py': ('class Queue:\n'
             '    def __init__(self):\n'
             '        self.items = []\n'
             '    def add(self, x):\n'
             '        self.items.append(x)\n'
             '    def dequeue(self):\n'
             '        if not self.items:\n'
             '            return "<empty>"\n'
             '        return self.items.pop(0)\n'),
    'main.py': ('import a\n'
                'q = a.Queue()\n'
                'q.add("a")\n'
                'q.add("b")\n'
                'print(q.dequeue())\n'
                'print(q.dequeue())\n'
                'print(q.dequeue())\n'),
}

DYN_JOIN_METHOD_FILES = {
    # `pick` may return either class, so `x` is a dyn word (a join of two class
    # pointers). `x.add` must dispatch on the runtime tag, not coerce the word to
    # a MojoSet by the method name `add` (which aborted with exit 134).
    'main.py': ('class Box:\n'
                '    def __init__(self):\n'
                '        self.v = 1\n'
                '    def add(self, x):\n'
                '        print("Box.add")\n'
                '        print(x)\n'
                '\n'
                'class Bag:\n'
                '    def __init__(self):\n'
                '        self.v = 2\n'
                '\n'
                'def pick(flag):\n'
                '    if flag:\n'
                '        return Box()\n'
                '    return Bag()\n'
                '\n'
                'def main():\n'
                '    x = pick(True)\n'
                '    x.add("z")\n'
                '\n'
                'main()\n'),
}

DYN_JOIN_SET_FILES = {
    # The container side of the same split: `pick` returns a class instance or a
    # real set, so `y` is a dyn word whose runtime kind is a set. `y.add` must
    # still reach the set, not the class's method table.
    'main.py': ('class Box:\n'
                '    def __init__(self):\n'
                '        self.v = 1\n'
                '    def add(self, x):\n'
                '        print("Box.add")\n'
                '\n'
                'def pick(flag):\n'
                '    if flag:\n'
                '        return Box()\n'
                '    return set()\n'
                '\n'
                'def main():\n'
                '    y = pick(False)\n'
                '    y.add(3)\n'
                '    y.add(3)\n'
                '    print(len(y))\n'
                '\n'
                'main()\n'),
}

SAME_NAMED_DATACLASS_FILES = {
    # Two imported dataclasses share the name `K`. `K()` must take the defaults
    # of the class `from b import K` bound (b's `name`, `x: float`, `z`), not a
    # field table keyed by the bare name that `import a` filled first.
    'a.py': ('from dataclasses import dataclass\n'
             '@dataclass\n'
             'class K:\n'
             '    x: int = 1\n'
             '    y: float = 0.5\n'),
    'b.py': ('from dataclasses import dataclass\n'
             '@dataclass\n'
             'class K:\n'
             '    name: str = "b"\n'
             '    x: float = 9.5\n'
             '    z: int = 4\n'),
    'main.py': ('import a\n'
                'from b import K\n'
                'k = K()\n'
                'print(k.name, k.x, k.z)\n'),
}

ALIASED_IMPORT_BESIDE_LOCAL_FILES = {
    # `from h import K as Q` beside a local `class K`. The aliased constructor
    # must link to h's K (its __init__ takes two arguments), and the local K
    # must keep its own `z`; the unit used to fail to link on an undefined symbol.
    'h.py': ('class K:\n'
             '    def __init__(self, a, b=2.5):\n'
             '        self.a = a\n'
             '        self.b = b\n'
             '    def tot(self):\n'
             '        return self.a + self.b\n'),
    'main.py': ('from h import K as Q\n'
                'class K:\n'
                '    def __init__(self):\n'
                '        self.z = 1\n'
                'print(Q(1.5).tot(), K().z)\n'),
}

CASES = (
    ('same_named_dataclass', SAME_NAMED_DATACLASS_FILES,
     'two imported dataclasses of one name keep their own field defaults'),
    ('aliased_import_beside_local', ALIASED_IMPORT_BESIDE_LOCAL_FILES,
     'an aliased import of a class beside a local class of the same name links '
     'and each constructor binds its own class'),
    ('collision', COLLISION_FILES,
     'a bare imported class name constructs the class the from-import bound'),
    ('module_attr_global', MODULE_ATTR_GLOBAL_FILES,
     'a module global bound to an imported class constructor keeps its struct '
     'pointer, so a method named `add` dispatches to the class'),
    ('dyn_join_method', DYN_JOIN_METHOD_FILES,
     'a dyn word (a join of two class pointers) dispatches `add` on its runtime '
     'tag instead of coercing to a set by name'),
    ('dyn_join_set', DYN_JOIN_SET_FILES,
     'a dyn word whose runtime kind is a set still reaches the set, not a class '
     'method table'),
)
PY = sys.executable


def _run_case(name: str, files: dict) -> list:
    failures = []
    with tempfile.TemporaryDirectory() as d:
        for fname in files:
            with open(os.path.join(d, fname), 'w') as f:
                f.write(files[fname])
        expected = subprocess.run([PY, 'main.py'], cwd=d, capture_output=True, text=True)
        build = subprocess.run([PY, os.path.join(HERE, 'fire.py'), 'build', '-o', 'prog', 'main.py'],
                               cwd=d, capture_output=True, text=True)
        if build.returncode != 0:
            failures.append(name + ': build failed: ' + build.stderr[-800:])
        else:
            got = subprocess.run([os.path.join(d, 'prog')], capture_output=True, text=True)
            if got.stdout != expected.stdout:
                failures.append(name + ': output %r, python gives %r'
                                % (got.stdout, expected.stdout))
            if got.returncode != 0:
                failures.append(name + ': program exited %d (python exits 0)'
                                % got.returncode)
    return failures


def main() -> int:
    failures = []
    passed = []
    for name, files, message in CASES:
        case_failures = _run_case(name, files)
        failures.extend(case_failures)
        if not case_failures:
            passed.append(message)
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS ' + '; '.join(passed))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())
