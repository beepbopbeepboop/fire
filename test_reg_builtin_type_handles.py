# Regression for the deleted doc CODEGEN_len_type_on_runtime_kinded_word
# (the `type()` half of it): `type(x)` answered the struct TAG for every
# word — `0` for an int, a string, a list — so `print(type(x))` printed
# `0` where CPython prints `<class 'int'>`, and `len(type(x))` read a list
# header out of the tag.
#
# The fix gives each builtin kind a registered type HANDLE: the value
# `type(x)` answers, one per kind, spelling CPython's `<class 'NAME'>`
# through the word renderers and comparing by identity. A kind the compiler
# knows exactly (a literal shape, a C type that names one Python type, a
# recorded bool) asks for that kind's handle directly; a word whose kind is
# a runtime fact (the shared loop variable of an untyped `for`, a parameter,
# a call result) is answered by `mojo_type_of` asking the word itself.
#
# The runtime-kinded LOOP-VARIABLE shapes are pinned in
# test_reg_dispatched_for_loop.py (the doc's named test); this file pins the
# rest of the model: the static shapes, the str/repr/f-string/%s spellings,
# identity, and the len() TypeError's kind name.
#
# Run: python3 test_reg_builtin_type_handles.py   (or pytest)

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_gimple_runner as R  # noqa: E402

# (name, program source, expected stdout == CPython's)
CASES = [
    # Literal shapes: each names one Python type exactly.
    ('int_literal', "print(type(5))\n", "<class 'int'>\n"),
    ('str_literal', "print(type('ab'))\n", "<class 'str'>\n"),
    ('bytes_literal', "print(type(b'ab'))\n", "<class 'bytes'>\n"),
    ('float_literal', "print(type(1.5))\n", "<class 'float'>\n"),
    ('bool_literal', "print(type(True))\n", "<class 'bool'>\n"),
    ('none_literal', "print(type(None))\n", "<class 'NoneType'>\n"),
    ('list_literal', "print(type([1, 2]))\n", "<class 'list'>\n"),
    ('tuple_literal', "print(type((1, 2)))\n", "<class 'tuple'>\n"),
    ('dict_literal', "print(type({1: 2}))\n", "<class 'dict'>\n"),
    ('set_literal', "print(type({1, 2}))\n", "<class 'set'>\n"),
    # A static's C type: a double is a float, a char* a str, a MojoList* a
    # list (the runtime's tuple marker tells list from tuple).
    ('double_local', "x = 1.5\nprint(type(x))\n", "<class 'float'>\n"),
    ('str_local', "x = 'ab'\nprint(type(x))\n", "<class 'str'>\n"),
    ('list_local', "x = [1, 2]\nprint(type(x))\n", "<class 'list'>\n"),
    ('tuple_local_is_tuple',
     "x = (1, 2)\nprint(type(x))\n", "<class 'tuple'>\n"),
    # A bool NAME: its word is the plain integer 1, so the answer comes from
    # the recorded bool, not the word.
    ('bool_local', "x = True\nprint(type(x))\n", "<class 'bool'>\n"),
    # A parameter: the word's kind is a runtime fact.
    ('param_int',
     "def f(v):\n    print(type(v))\nf(5)\n", "<class 'int'>\n"),
    # The spellings: str, repr, an f-string and %s all print the handle the
    # same way (CPython's type objects have one spelling).
    ('str_repr_fstring_percent',
     "print(str(type(5)), repr(type(5)), f'{type(5)}', '%s' % (type(5),))\n",
     "<class 'int'> <class 'int'> <class 'int'> <class 'int'>\n"),
    # Identity: one handle per kind. `type(x) == type(y)` is the word
    # comparison; a list and its tuple marker are different kinds.
    ('type_identity',
     "print(type(5) == type(6), type(5) == type('a'), "
     "type([1]) == type((1,)), type('a') == type('b'))\n",
     "True False False True\n"),
    # A builtin NAME bound to a variable: the name's value IS the kind's
    # handle (the constructor's address), so the comparison is identity.
    ('type_eq_builtin_variable',
     "x = 5\nT = int\nprint(type(x) == T, type(x) == str)\n",
     "True False\n"),
    ('type_eq_builtin_variable_str',
     "x = 'ab'\nT = str\nprint(type(x) == T, type(x) == int)\n",
     "True False\n"),
    # `type(type(x))` is `type`: the handle of a handle names itself.
    ('type_of_type', "print(type(type(5)))\n", "<class 'type'>\n"),
    # `type(x).__name__` keeps answering by kind (the tag path for structs,
    # the word path for everything else).
    ('type_name_static', "print(type(5).__name__)\n", "int\n"),
    ('type_name_struct_unchanged',
     "class P:\n    def __init__(self):\n        self.v = 1\n"
     "p = P()\nprint(type(p).__name__)\n", "P\n"),
]

# The TypeErrors CPython raises, with the kind named in the message (the
# first fix's generic "object has no len()" did not name it).
# (name, program source, the TypeError text CPython raises)
RAISE_CASES = [
    # `len` of a type: a type is not a container.
    ('len_of_type',
     "print(len(type(5)))\n",
     "object of type 'type' has no len()"),
    # `len` of an int word that is not a loop variable: the same runtime
    # answer the dyn-word arm gives, from the `_len_of_boxed` chain's final
    # arm (which used to read a list header out of the int).
    ('len_of_int_local',
     "x = 5\nprint(len(x))\n",
     "object of type 'int' has no len()"),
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


def test_builtin_type_handles_match_cpython():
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


def test_builtin_type_handle_type_errors_name_the_kind():
    """A len() CPython refuses must raise with the kind in the message."""
    failures = []
    for name, src, want in RAISE_CASES:
        exe = R.compile_mojo_to_gimple_exe(src)
        try:
            p = subprocess.run([exe], capture_output=True, text=True)
            if p.returncode == 0:
                failures.append(f"{name}: exited 0 (stdout {p.stdout!r}); "
                                f"CPython raises {want}")
            elif want not in p.stderr:
                failures.append(f"{name}: exited {p.returncode}, stderr lacks "
                                f"{want!r}")
        finally:
            try:
                os.unlink(exe)
            except OSError:
                pass
    assert not failures, "\n".join(failures)


# A builtin NAME used as a VALUE is the constructor's address, which is the
# kind's handle: every renderer of a function word spells it CPython's
# `<class 'NAME'>`. (The handle registry is filled on first use, so the
# print below is the first thing that asks it -- no `type(x)` precedes it.)
BUILTIN_VALUE_CASES = [
    ('print_int', "print(int)\n", "<class 'int'>\n"),
    ('print_type', "print(type)\n", "<class 'type'>\n"),
    ('print_str', "print(str)\n", "<class 'str'>\n"),
    ('print_alias', "T = int\nprint(T)\n", "<class 'int'>\n"),
    ('str_of_int', "print(str(int))\n", "<class 'int'>\n"),
    ('percent_int', "print('%s' % (int,))\n", "<class 'int'>\n"),
    ('fstring_int', "print(f'{int}')\n", "<class 'int'>\n"),
]

# Function values that are NOT builtin kinds keep their `<function NAME at
# 0x...>` spelling; the address is the run's own, so the check is the shape.
FUNCTION_VALUE_CASES = [
    ('print_len', "print(len)\n", "<function len at "),
    ('print_user_def', "def step():\n    return 1\nprint(step)\n",
     "<function step at "),
    ('str_user_def', "def step():\n    return 1\nprint(str(step))\n",
     "<function step at "),
]


def test_builtin_name_values_spell_their_handle():
    failures = []
    for name, src, want in BUILTIN_VALUE_CASES:
        try:
            got = _run(src)
        except AssertionError as e:
            failures.append(f"{name}: {e}")
            continue
        if got != want:
            failures.append(f"{name}: expected {want!r}, got {got!r}")
    assert not failures, "\n".join(failures)


def test_function_values_keep_function_spelling():
    failures = []
    for name, src, prefix in FUNCTION_VALUE_CASES:
        try:
            got = _run(src)
        except AssertionError as e:
            failures.append(f"{name}: {e}")
            continue
        if not (got.startswith(prefix) and got.endswith(">\n")
                and " at 0x" in got):
            failures.append(f"{name}: expected {prefix}0x...>, got {got!r}")
    assert not failures, "\n".join(failures)


if __name__ == '__main__':
    test_builtin_type_handles_match_cpython()
    test_builtin_type_handle_type_errors_name_the_kind()
    test_builtin_name_values_spell_their_handle()
    test_function_values_keep_function_spelling()
    print("PASS test_reg_builtin_type_handles")
