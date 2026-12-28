# Regression for the deleted doc CODEGEN_int_equal_to_class_tag_prints_as_class:
# an integer word equal to a registered struct type tag printed as that
# class (`<class 'AssertStmt'>`) from str/print/repr/f-strings, because the
# runtime's word renderers read ANY integer up to 0x7fffffff as a potential
# class-table tag. The fix boxes the class value: a static class used as a
# value is a shared registered handle (`mojo_class_handle`), never a bare
# integer, so no integer word can be read as a class anywhere.
#
# 1936898126 is `AssertStmt`'s `_struct_type_id` tag (a pure name hash, the
# same in every compile -- the ratchet cases pin it too).
#
# Each case FAILS before the fix (the tag-equal int printed as the class)
# and passes after. The last cases pin the other direction: a class value
# still prints, compares and constructs as the class.
#
# Run:  python3 tools/memslot.py --gb 8 --label test -- python3 test_int_equal_to_class_tag_print.py  (or pytest)

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_gimple_runner as R  # noqa: E402

TAG = '1936898126'          # _struct_type_id('AssertStmt')

# (name, program source, expected stdout == CPython's)
CASES = [
    ('local_variable',
     'class AssertStmt:\n'
     '    pass\n'
     '\n'
     '\n'
     'def main():\n'
     f'    v = {TAG}\n'
     '    print(v)\n'
     '    print(f"{v}")\n'
     '    print(repr(v))\n'
     '    print(str(v))\n'
     '    print("%s" % v)\n'
     '\n'
     '\n'
     'main()\n',
     f'{TAG}\n{TAG}\n{TAG}\n{TAG}\n{TAG}\n'),
    ('struct_field',
     'class AssertStmt:\n'
     '    pass\n'
     '\n'
     '\n'
     'class Holder:\n'
     '    def __init__(self, n):\n'
     '        self.n = n\n'
     '\n'
     '\n'
     'def main():\n'
     f'    h = Holder({TAG})\n'
     '    print(h.n)\n'
     '    print(f"{h.n}")\n'
     '    print(repr(h.n))\n'
     '\n'
     '\n'
     'main()\n',
     f'{TAG}\n{TAG}\n{TAG}\n'),
    ('container_element',
     'class AssertStmt:\n'
     '    pass\n'
     '\n'
     '\n'
     'def main():\n'
     f'    xs = [{TAG}]\n'
     '    print(xs[0])\n'
     '    print(f"{xs[0]}")\n'
     '    print(repr(xs[0]))\n'
     '    d = {"k": ' + TAG + '}\n'
     '    print(d["k"])\n'
     '\n'
     '\n'
     'main()\n',
     f'{TAG}\n{TAG}\n{TAG}\n{TAG}\n'),
    ('int_return',
     'class AssertStmt:\n'
     '    pass\n'
     '\n'
     '\n'
     'def mine() -> int:\n'
     f'    return {TAG}\n'
     '\n'
     '\n'
     'def main():\n'
     '    print(mine())\n'
     '    print(f"{mine()}")\n'
     '    print(repr(mine()))\n'
     '\n'
     '\n'
     'main()\n',
     f'{TAG}\n{TAG}\n{TAG}\n'),
    ('int_param',
     'class AssertStmt:\n'
     '    pass\n'
     '\n'
     '\n'
     'def spell(v: int) -> str:\n'
     '    print(v)\n'
     '    print(repr(v))\n'
     '    return str(v)\n'
     '\n'
     '\n'
     'def main():\n'
     f'    print(spell({TAG}))\n'
     '\n'
     '\n'
     'main()\n',
     f'{TAG}\n{TAG}\n{TAG}\n'),
    # The other direction: the class value itself is unchanged -- a handle
    # prints, compares and constructs as the class.
    ('class_value_still_a_class',
     'class AssertStmt:\n'
     '    def __init__(self):\n'
     '        self.x = 7\n'
     '\n'
     '\n'
     'def main():\n'
     '    print(AssertStmt)\n'
     '    print([AssertStmt])\n'
     '    a = AssertStmt()\n'
     '    print(type(a))\n'
     '    print(type(a) == AssertStmt)\n'
     '    print(a.x)\n'
     '    f = AssertStmt\n'
     '    print(f() .x)\n'
     '\n'
     '\n'
     'main()\n',
     "<class 'AssertStmt'>\n[<class 'AssertStmt'>]\n"
     "<class 'AssertStmt'>\nTrue\n7\n7\n"),
    ('isinstance_and_issubclass',
     'class Base:\n'
     '    pass\n'
     '\n'
     '\n'
     'class Derived(Base):\n'
     '    pass\n'
     '\n'
     '\n'
     'def main():\n'
     '    d = Derived()\n'
     '    print(isinstance(d, Derived))\n'
     '    print(isinstance(d, Base))\n'
     '    print(issubclass(Derived, Base))\n'
     '    print(issubclass(Base, Derived))\n'
     '    print(isinstance(d, type(None)))\n'
     '\n'
     '\n'
     'main()\n',
     'True\nTrue\nTrue\nFalse\nFalse\n'),
    ('classmethod_cls_is_the_class_handle',
     'class Theme:\n'
     '    @classmethod\n'
     '    def get_cls(cls):\n'
     '        return cls\n'
     '\n'
     '\n'
     'def main():\n'
     '    c = Theme.get_cls()\n'
     '    print(c)\n'
     '    print(c is Theme)\n'
     '\n'
     '\n'
     'main()\n',
     "<class 'Theme'>\nTrue\n"),
    ('classmethod_constructs_through_cls',
     'class Theme:\n'
     '    def __init__(self, name):\n'
     '        self.name = name\n'
     '\n'
     '    @classmethod\n'
     '    def named(cls, name):\n'
     '        return cls(name)\n'
     '\n'
     '\n'
     'def main():\n'
     '    seed = Theme("s")\n'
     '    t = Theme.named("x")\n'
     '    print(t.name)\n'
     '\n'
     '\n'
     'main()\n',
     'x\n'),
]


def _run(body: str) -> str:
    exe = R.compile_mojo_to_gimple_exe(body)
    try:
        rc = R.run_executable(exe)
        assert rc == 0, f"compiled program exited {rc} (SIGSEGV is -11)"
        return R.run_executable_stdout(exe)
    finally:
        try:
            os.unlink(exe)
        except OSError:
            pass


def test_int_equal_to_class_tag_prints_as_a_number():
    failures = []
    for name, src, want in CASES:
        try:
            got = _run(src)
        except AssertionError as e:
            failures.append(f"{name}: {e}")
            continue
        if got != want:
            failures.append(f"{name}: expected {want!r}, got {got!r}")
    assert not failures, "\n".join(failures)


if __name__ == '__main__':
    test_int_equal_to_class_tag_prints_as_a_number()
    print("PASS test_int_equal_to_class_tag_print")
