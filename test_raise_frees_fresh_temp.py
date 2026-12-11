"""Regression test: a fresh call argument on the raise path is freed, unless the exception keeps it.

`raise ValueError(s[1:4])` lowers the slice to a fresh temp, duplicates it
into the exception's registered message, and raises. The exception keeps only
that dup, so the slice temp was never freed on the way to the unwind and
leaked once per raise. Fixed by ea4dba588 (the raise-path fresh-temporary
leak filed as gate-native-dumpfull part 6, whose doc was deleted with
the fix).

The free is the raise path's counterpart of `free_fresh_nonescaping_call_args`
and rests on the same predicate (`is_fresh_container_operand`): the argument
node produces the value and the temp is still in `_fresh_vals`. A struct
exception whose constructor STORES the argument (`LimitError(s[1:4])` with
`self.value = value`) keeps the argument's owner: the temp is passed to the
constructor and must not be freed on the raise path.

Built on `gimple_codegen.compile_to_gimple(src)` for the shape assertions, and
on `test_gimple.program_stdout_linked` for the runtime check that the caught
exception still carries the right message.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _lines(c):
    return c.splitlines()


def _function_body(lines, fname):
    """The lines of the C definition `<ret> fname_<hash> (...) { ... }`."""
    start = None
    for i in range(len(lines) - 1):
        if re.match(r"^\S.* %s_\w+ \(.*\)$" % re.escape(fname), lines[i]) and lines[i + 1] == "{":
            start = i
            break
    assert start is not None, "no definition of %s in:\n%s" % (fname, "\n".join(lines))
    end = start
    while lines[end] != "}":
        end += 1
    return lines[start:end + 1]


def _producer_temp(lines, producer):
    for line in lines:
        m = re.match(r"\s*(\w+) = %s \(" % re.escape(producer), line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


def _indices(lines, needle):
    return [i for i, line in enumerate(lines) if needle in line]


_BUILTIN_RAISE = ('def f(s: str):\n'
                  '    raise ValueError(s[1:4])\n'
                  'def main():\n'
                  '    try:\n'
                  '        f("abcdef")\n'
                  '    except ValueError as e:\n'
                  '        print(e)\n')

_STRUCT_RAISE = ('struct LimitError(Exception):\n'
                 '    var value: str\n'
                 '    def __init__(out self, value: str):\n'
                 '        self.value = value\n'
                 'def f(s: str):\n'
                 '    raise LimitError(s[1:4])\n'
                 'def main():\n'
                 '    try:\n'
                 '        f("abcdef")\n'
                 '    except LimitError as e:\n'
                 '        print(e.value)\n')


def test_raise_frees_the_fresh_argument_before_the_unwind():
    # The slice is copied into the exception's message, then nothing refers
    # to it: it must be freed exactly once, after its producer and before
    # the `mojo_raise` that unwinds out of `f`.
    lines = _lines(_compile(_BUILTIN_RAISE))
    body = _function_body(lines, "f")
    temp = _producer_temp(body, "mojo_cstr_slice_cp")
    frees = _indices(body, "free (%s);" % temp)
    raises = _indices(body, "mojo_raise ();")
    assert len(raises) == 1, "\n".join(body)
    assert len(frees) == 1 and frees[0] < raises[0], (
        "%s must be freed exactly once, before mojo_raise at line %d; frees at %s:\n%s"
        % (temp, raises[0], frees, "\n".join(body)))


def test_raise_keeps_an_argument_the_exception_object_stores():
    # LimitError's constructor stores `value`, so the slice temp belongs to
    # the exception object and must not be freed on the raise path.
    lines = _lines(_compile(_STRUCT_RAISE))
    body = _function_body(lines, "f")
    temp = _producer_temp(body, "mojo_cstr_slice_cp")
    assert _indices(body, "free (%s);" % temp) == [], (
        "%s is stored by LimitError and must not be freed:\n%s"
        % (temp, "\n".join(body)))


def test_runtime_message_survives_the_free():
    # The caught exception carries the slice, freed on the raise path: the
    # linked program prints what CPython prints, across a loop of raises.
    from test_gimple import program_stdout_linked
    src = ('def f(s: str):\n'
           '    raise ValueError(s[1:4])\n'
           'def main():\n'
           '    n = 0\n'
           '    for i in range(1000):\n'
           '        try:\n'
           '            f("abcdef")\n'
           '        except ValueError as e:\n'
           '            n = n + 1\n'
           '            last = str(e)\n'
           '    print(n)\n'
           '    print(last)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.split() == ["1000", "bcd"], stdout


if __name__ == "__main__":
    test_raise_frees_the_fresh_argument_before_the_unwind()
    test_raise_keeps_an_argument_the_exception_object_stores()
    test_runtime_message_survives_the_free()
    print("ok")
