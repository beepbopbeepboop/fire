# Regression for the deleted doc CODEGEN_dispatched_for_loop_shares_one_var_between_dict_and_list_arms
# (codegen half fixed; inference half tracked in PARTIAL_WORK_HANDOFF §2.1)
# and for the deleted doc CODEGEN_generic_iter_for_target_shadow (the
# post-loop half: a pre-declared target force-retyped per dispatch arm left
# `_c_names[target]` naming the LAST arm's `_shadowN_<target>`, so a
# post-loop consumer read a variable the arm that ran never assigned --
# garbage instead of the last element, and garbage instead of the pre-loop
# binding over an empty iterable; see POST_LOOP_CASES below).
#
# `for i in <value whose type is unknown>:` lowers to a runtime dict/set/list
# dispatch in `_gen_for_iter`. The arms used to share ONE C variable, declared
# by the dict arm as `char *`, so a list of ints SIGSEGV'd on `print(i)` and a
# list of doubles or an arithmetic body misbehaved. Each case below is compiled
# through the real gimple path and must print exactly what CPython prints.
#
# Run: python3 test_reg_dispatched_for_loop.py   (or pytest)

import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import test_gimple_runner as R  # noqa: E402

_HEAD = '''
class Reader:
    def __init__(self, items):
        self.items = items
class Owner:
    def __init__(self, items):
        self._items = items
    def read(self):
        return Reader(self._items).items
'''

# (name, loop body inside main(), expected stdout == CPython's)
CASES = [
    ('int_list_print',
     "o = Owner([10, 20])\n    for i in o.read():\n        print(i)\n",
     '10\n20\n'),
    ('str_list_print',
     "o = Owner(['a', 'bb'])\n    for i in o.read():\n        print(i)\n",
     'a\nbb\n'),
    ('dbl_list_print',
     "o = Owner([1.5, 2.25])\n    for i in o.read():\n        print(i)\n",
     '1.5\n2.25\n'),
    ('str_keyed_dict_print',
     "o = Owner({'k1': 1, 'k2': 2})\n    for k in o.read():\n        print(k)\n",
     'k1\nk2\n'),
    ('int_list_arithmetic',
     "o = Owner([3, 4])\n    t = 0\n    for i in o.read():\n        t = t + i * 2\n    print(t)\n",
     '14\n'),
    ('int_list_mod',
     "o = Owner([7, 9])\n    t = 0\n    for i in o.read():\n        t = t + i % 4\n    print(t)\n",
     '4\n'),
    ('int_list_floordiv',
     "o = Owner([7, 9])\n    t = 0\n    for i in o.read():\n        t = t + i // 2\n    print(t)\n",
     '7\n'),
    ('discard_binds_nothing',
     "o = Owner([1, 2])\n    n = 0\n    for i in o.read():\n        _ = i\n        n = n + i\n    print(n)\n",
     '3\n'),
    ('int_set_sum',
     "o = Owner({5, 6})\n    n = 0\n    for i in o.read():\n        n = n + i\n    print(n)\n",
     '11\n'),
    ('str_list_len',
     "o = Owner(['xx', 'y'])\n    for i in o.read():\n        print(len(i), i)\n",
     '2 xx\n1 y\n'),
    # `type(x) == T` on a runtime-kinded word answers by the word's kind.
    ('int_list_type_is',
     "o = Owner([10, 20])\n    for i in o.read():\n        print(type(i) == int, type(i) == str)\n",
     'True False\nTrue False\n'),
    ('str_list_type_is',
     "o = Owner(['xx', 'y'])\n    for i in o.read():\n        print(type(i) == str, type(i) == int)\n",
     'True False\nTrue False\n'),
    # `print(type(x))` on a runtime-kinded word: CPython's `<class 'int'>`,
    # not the struct tag `0` the tag-only lowering used to answer (the bug
    # doc's Done-when probe 2).
    ('int_list_type_print',
     "o = Owner([10, 20])\n    for i in o.read():\n        print(type(i))\n",
     "<class 'int'>\n<class 'int'>\n"),
    ('str_list_type_print',
     "o = Owner(['xx', 'y'])\n    for i in o.read():\n        print(type(i))\n",
     "<class 'str'>\n<class 'str'>\n"),
    # The dict arm's keys answer the same way (probe 3's `type(k)` half; its
    # `len(k)` half raises and is pinned in RAISE_CASES).
    ('int_keyed_dict_type_print',
     "o = Owner({1: 'x', 3: 'y'})\n    for k in o.read():\n        print(type(k))\n",
     "<class 'int'>\n<class 'int'>\n"),
    ('list_of_lists_len',
     "o = Owner([[1, 2], [3]])\n    for row in o.read():\n        print(len(row))\n",
     '2\n1\n'),
    # A dict whose key domain no tracked name describes (a call result) is
    # iterated through the runtime keys view, so each key keeps its own kind:
    # an int key is an integer in arithmetic, not its decimal text.
    ('int_keyed_dict_print',
     "o = Owner({1: 'x', 3: 'y'})\n    for k in o.read():\n        print(k)\n",
     '1\n3\n'),
    ('int_keyed_dict_floordiv',
     "o = Owner({1: 'x', 3: 'y'})\n    t = 0\n    for k in o.read():\n        t = t + k // 2\n    print(t)\n",
     '1\n'),
    ('int_keyed_dict_mod',
     "o = Owner({1: 'x', 3: 'y'})\n    t = 0\n    for k in o.read():\n        t = t + k % 2\n    print(t)\n",
     '2\n'),
    ('int_keyed_dict_mul',
     "o = Owner({1: 'x', 3: 'y'})\n    for k in o.read():\n        print(k * 2)\n",
     '2\n6\n'),
    ('int_keyed_dict_add_int',
     "o = Owner({1: 'x', 3: 'y'})\n    for k in o.read():\n        print(k + 1)\n",
     '2\n4\n'),
    ('str_keyed_dict_mul',
     "o = Owner({'a': 1, 'b': 2})\n    for k in o.read():\n        print(k * 2)\n",
     'aa\nbb\n'),
    ('str_keyed_dict_concat',
     "o = Owner({'a': 1, 'b': 2})\n    for k in o.read():\n        print(k + '!')\n",
     'a!\nb!\n'),
    # Float `//` and `%` on a dispatched list element (the `_float_param_arith`
    # path): each GIMPLE statement is one operator over names.
    ('dbl_list_floordiv',
     "o = Owner([7.5, 9.0])\n    t = 0.0\n    for i in o.read():\n        t = t + i // 2\n    print(t)\n",
     '7.0\n'),
    ('dbl_list_mod',
     "o = Owner([7.5, 9.0])\n    t = 0.0\n    for i in o.read():\n        t = t + i % 4\n    print(t)\n",
     '4.5\n'),
    # The `.items()` form of the dispatched loop (its pair arm), both the
    # print of a pair's halves and a sum over its value slot. Was a SIGSEGV
    # (exit -11, no output) on an unknown receiver's `.items()`.
    ('items_loop_print',
     "o = Owner({'a': 1, 'b': 2})\n    r = Reader(o._items)\n    for item in r.items.items():\n        print(item[0], item[1])\n",
     'a 1\nb 2\n'),
    ('items_loop_sum',
     "o = Owner({'a': 1, 'b': 2})\n    r = Reader(o._items)\n    s = 0\n    for item in r.items.items():\n        s = s + item[1]\n    print(s)\n",
     '3\n'),
]

# CPython refuses arithmetic between a str key and an int, and so must the
# compiled loop: (name, loop body, the TypeError text CPython raises).
RAISE_CASES = [
    ('str_keyed_dict_floordiv',
     "o = Owner({'a': 1, 'b': 2})\n    t = 0\n    for k in o.read():\n        t = t + k // 2\n    print(t)\n",
     "TypeError: unsupported operand type(s) for //: 'str' and 'int'"),
    # `len` of an int word is a TypeError with CPython's exact text (the
    # message names the word's kind); it used to SIGSEGV inside
    # mojo_list_len on the int, and the first fix's message omitted the
    # kind ("object has no len()").
    ('int_list_len',
     "o = Owner([10, 20])\n    for i in o.read():\n        print(len(i))\n",
     "object of type 'int' has no len()"),
    ('int_keyed_dict_len',
     "o = Owner({1: 'x', 3: 'y'})\n    for k in o.read():\n        print(len(k), type(k))\n",
     "object of type 'int' has no len()"),
]


# Post-loop consumers of a generic-dispatch target. Each source is a whole
# program; the expected stdout is CPython's, except `empty_fresh_defined_zero`
# where CPython raises UnboundLocalError and the compiled model answers the
# defined 0 word on every path (the bug doc's step-3 decision: a consistent
# defined value, never the iterable's own word or uninitialized contents).
POST_LOOP_CASES = [
    # E2 verbatim: the recorded read `x = d["f"]` pre-declares the target;
    # over [] the post-loop consumer must answer the pre-loop False, over
    # [5] the last element -- not the never-assigned _shadow2_x.
    ('e2_prebound_from_dict_read',
     'd = {}\n'
     'd["f"] = False\n'
     'd["lst"] = []\n'
     'd["one"] = [5]\n'
     'def run(v):\n'
     '    x = d["f"]\n'
     '    for x in v:\n'
     '        pass\n'
     '    if x:\n'
     '        print("truthy")\n'
     '    else:\n'
     '        print("falsy")\n'
     '    print("repr:", x)\n'
     'run(d["lst"])\n'
     'run(d["one"])\n',
     'falsy\nrepr: False\ntruthy\nrepr: 5\n'),
    # G1: a fresh target on the generic path; the empty call answers the
    # defined 0 word (CPython raises; see the note above), never `[]`.
    ('empty_fresh_defined_zero',
     'def f(v):\n'
     '    for x in v:\n'
     '        pass\n'
     '    if x:\n'
     '        print("truthy")\n'
     '    else:\n'
     '        print("falsy")\n'
     '    print("repr:", x)\n'
     'f([1, 2])\n'
     'f([])\n',
     'truthy\nrepr: 2\nfalsy\nrepr: 0\n'),
    # A prebound target of a DIFFERENT type than the elements, over an empty
    # iterable: the retyped loop variable must still read the pre-loop value.
    ('prebound_str_target_empty',
     'def run(v):\n'
     '    x = "pre"\n'
     '    for x in v:\n'
     '        pass\n'
     '    print("repr:", x)\n'
     'run([])\n',
     'repr: pre\n'),
    ('prebound_double_target_empty',
     'def run(v):\n'
     '    x = 1.5\n'
     '    for x in v:\n'
     '        pass\n'
     '    print("repr:", x)\n'
     'run([])\n',
     'repr: 1.5\n'),
    # Tuple slots on the generic path: prebound slots over [] keep their
    # bindings; over pairs they take the last pair's values.
    ('tuple_prebound_empty_and_last',
     'd = {}\n'
     'd["empty"] = []\n'
     'd["pairs"] = [(1, "x"), (2, "y")]\n'
     'def run(key):\n'
     '    a = 99\n'
     '    b = "pre"\n'
     '    for a, b in d[key]:\n'
     '        pass\n'
     '    print("repr:", a, b)\n'
     'run("empty")\n'
     'run("pairs")\n',
     'repr: 99 pre\nrepr: 2 y\n'),
    # The generator-handle sub-arms retype the target per element kind; the
    # post-loop consumer must see the last drained element.
    ('gen_handle_str_post_loop',
     'def gen(n):\n'
     '    i = 0\n'
     '    while i < n:\n'
     '        yield "s" + str(i)\n'
     '        i = i + 1\n'
     'def run(make):\n'
     '    x = 99\n'
     '    for x in make(3):\n'
     '        pass\n'
     '    print("repr:", x)\n'
     'run(gen)\n',
     'repr: s2\n'),
    # A break on the first iteration still binds the target for the
    # post-loop consumer.
    ('break_first_post_loop',
     'def run(v):\n'
     '    x = 99\n'
     '    for x in v:\n'
     '        break\n'
     '    print("repr:", x)\n'
     'run([7, 8])\n',
     'repr: 7\n'),
]


def _run(body: str) -> str:
    src = _HEAD + "def main():\n    " + body + "main()\n"
    exe = R.compile_mojo_to_gimple_exe(src)
    try:
        rc = R.run_executable(exe)
        assert rc == 0, f"compiled program exited {rc} (SIGSEGV is -11)"
        return R.run_executable_stdout(exe)
    finally:
        try:
            os.unlink(exe)
        except OSError:
            pass


def test_dispatched_for_loop_matches_cpython():
    failures = []
    for name, body, want in CASES:
        try:
            got = _run(body)
        except AssertionError as e:
            failures.append(f"{name}: {e}")
            continue
        if got != want:
            failures.append(f"{name}: expected {want!r}, got {got!r}")
    assert not failures, "\n".join(failures)


def test_dispatched_for_loop_key_type_errors_match_cpython():
    """A key arithmetic CPython refuses must raise, not compute a value."""
    failures = []
    for name, body, want in RAISE_CASES:
        src = _HEAD + "def main():\n    " + body + "main()\n"
        exe = R.compile_mojo_to_gimple_exe(src)
        try:
            p = subprocess.run([exe], capture_output=True, text=True)
            if p.returncode == 0:
                failures.append(f"{name}: exited 0 (stdout {p.stdout!r}); CPython raises {want}")
            elif want not in p.stderr:
                failures.append(f"{name}: exited {p.returncode}, stderr lacks {want!r}")
        finally:
            try:
                os.unlink(exe)
            except OSError:
                pass
    assert not failures, "\n".join(failures)


def test_dispatched_for_loop_post_loop_target():
    """Post-loop consumers resolve the target to the one canonical word:
    the last element when the loop ran, the pre-loop binding when it did
    not (and the defined 0 word when there was no binding)."""
    failures = []
    for name, src, want in POST_LOOP_CASES:
        exe = R.compile_mojo_to_gimple_exe(src)
        try:
            got = R.run_executable_stdout(exe)
        finally:
            try:
                os.unlink(exe)
            except OSError:
                pass
        if got != want:
            failures.append(f"{name}: expected {want!r}, got {got!r}")
    assert not failures, "\n".join(failures)


if __name__ == '__main__':
    test_dispatched_for_loop_matches_cpython()
    test_dispatched_for_loop_key_type_errors_match_cpython()
    test_dispatched_for_loop_post_loop_target()
    print("PASS test_reg_dispatched_for_loop")
