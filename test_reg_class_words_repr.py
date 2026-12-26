# Regression for the deleted doc CODEGEN_class_words_in_repr_are_integers:
# `print([type(1), type("a")])` printed two integers and `print(object)`
# printed a number, because class words (builtin type handles, run-time
# class-object handles, and static class-table tags) fell through to the
# integer spelling in the list repr walkers and the scalar word renderer.
#
# CPython prints `<class 'NAME'>` for every class word, standalone or inside
# a container. The class-table spelling carries the simple registered class
# name here (this runtime's table has no module-qualified name).
#
# Run:  python3 tools/memslot.py --gb 8 --label test -- python3 test_reg_class_words_repr.py  (or pytest)

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_gimple_runner as R  # noqa: E402

# (name, program source, expected stdout == CPython's except user-class module
# qualification, which the class table does not carry)
CASES = [
    ('list_of_type_handles',
     'print([type(1), type("a")])\n',
     "[<class 'int'>, <class 'str'>]\n"),
    ('single_type_handle_in_list',
     'print([type(1)])\n',
     "[<class 'int'>]\n"),
    ('list_of_builtin_names',
     'print([int, str])\n',
     "[<class 'int'>, <class 'str'>]\n"),
    ('tuple_of_type_handles',
     'print((type(1), type("a")))\n',
     "(<class 'int'>, <class 'str'>)\n"),
    ('scalar_object',
     'print(object)\n',
     "<class 'object'>\n"),
    ('scalar_object_spellings',
     "print(str(object), repr(object), f'{object}', '%s' % (object,))\n",
     "<class 'object'> <class 'object'> <class 'object'> <class 'object'>\n"),
    ('static_class_scalar_and_list',
     'class Foo:\n    pass\nprint(Foo)\nprint([Foo])\n',
     "<class 'Foo'>\n[<class 'Foo'>]\n"),
    ('runtime_class_scalar_and_list',
     'Foo = type("Foo", (object,), {})\nprint(Foo)\nprint([Foo])\n',
     "<class 'Foo'>\n[<class 'Foo'>]\n"),
    ('builtin_exception_classes',
     'print(ValueError)\nprint([Exception, ValueError])\n',
     "<class 'ValueError'>\n[<class 'Exception'>, <class 'ValueError'>]\n"),
    ('type_of_class_word',
     'class Foo:\n    pass\nprint(type(object), type(Foo))\n',
     "<class 'type'> <class 'type'>\n"),
    ('class_words_as_dict_key_and_value',
     'print({object: type(1)})\n',
     "{<class 'object'>: <class 'int'>}\n"),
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


def test_class_words_render_as_class_repr():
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
    test_class_words_render_as_class_repr()
    print("PASS test_reg_class_words_repr")
