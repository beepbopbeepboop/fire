"""Regression test: fresh bytes receivers/operands of subscript, slice,
concat and repeat are freed after the copy/read that consumes them, and
`bytearray(...)` results are credited fresh like `bytes(...)`.

Measured leaks (`compile_to_gimple` probes, zero frees emitted):

  - `s.encode()[0]` -- the general bytes subscript arm read the byte and
    kept (leaked) the fresh encode temp; only the `as_bytes()` shape freed
    its copy (`test_bytes_frees_cstr_intermediate.py`).
  - `len(b[1:3])` -- the bytes slice result was never noted fresh, so the
    `len` arm could not release it; and `len(s.encode()[1:3])` leaked the
    encode temp the slice copied out of, too.
  - `len(s.encode() + b"x")` / `len(s.encode() * 2)` -- `mojo_bytes_concat`
    / `mojo_bytes_repeat` copy their operand, but neither the operand nor
    the result was credited or freed (the string twins free both through
    `_emit_str_cat` / the repeat arm).
  - `len(bytearray(s, "utf-8"))` -- `bytearray()` results allocated fresh
    (`mojo_bytearray_mark` returns the same allocation) but were not
    credited, unlike the `bytes()` ctor.

The frees go through `emit_infra.free_fresh_read_operand`, the same
predicate every other read-and-discard consumer uses, so a named bytes
operand (`len(b + b"x")`, `b[0]`) keeps its owner and a bytes literal
(`b"ab"[0]`, never noted fresh) is left alone. In the mixed
`bytes + X` arm the `_as_bytes` intermediates built for the concat alone
are noted fresh at build and released behind the concat by membership.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for
the shape assertions, and on `test_gimple.program_stdout_linked` for the
runtime check over a loop.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_scalar_conv_frees_fresh_operand import (
    _arg_temp,
    _assert_freed_once_after_read,
    _compile,
    _free_indices,
    _lines,
    _temp_from,
)


def _assert_freed(src, producer, fn="mojo_bytes_free"):
    lines = _lines(_compile(src))
    tmp = _temp_from(lines, producer)
    _assert_freed_once_after_read(lines, tmp, fn=fn)
    return lines, tmp


# --- subscript receiver ---------------------------------------------------------

def test_encode_subscript_frees_the_encode_temp():
    _assert_freed(
        'def f(s: str) -> int:\n'
        '    return s.encode()[0]\n',
        "mojo_bytes_from_str")


def test_slice_subscript_frees_the_slice_temp():
    _assert_freed(
        'def f(b: bytes) -> int:\n'
        '    return b[1:3][0]\n',
        "mojo_bytes_slice")


def test_named_bytes_subscript_is_not_freed():
    lines = _lines(_compile(
        'def f(b: bytes) -> int:\n'
        '    return b[0]\n'))
    assert _free_indices(lines, "b", fn="mojo_bytes_free") == [], "\n".join(lines)


def test_literal_subscript_is_not_freed():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return b"ab"[0]\n'))
    tmp = _temp_from(lines, "mojo_bytes_new_lit")
    assert _free_indices(lines, tmp, fn="mojo_bytes_free") == [], "\n".join(lines)


# --- slice result + receiver -----------------------------------------------------

def test_len_of_param_slice_frees_the_slice_result():
    _assert_freed(
        'def f(b: bytes) -> int:\n'
        '    return len(b[1:3])\n',
        "mojo_bytes_slice")


def test_len_of_encode_slice_frees_both_temps():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(s.encode()[1:3])\n'))
    enc = _temp_from(lines, "mojo_bytes_from_str")
    slc = _temp_from(lines, "mojo_bytes_slice")
    _assert_freed_once_after_read(lines, enc, fn="mojo_bytes_free")
    _assert_freed_once_after_read(lines, slc, fn="mojo_bytes_free")


# --- concat / repeat -------------------------------------------------------------

def test_len_of_concat_frees_operand_and_result():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(s.encode() + b"x")\n'))
    enc = _temp_from(lines, "mojo_bytes_from_str")
    res = _temp_from(lines, "mojo_bytes_concat")
    _assert_freed_once_after_read(lines, enc, fn="mojo_bytes_free")
    _assert_freed_once_after_read(lines, res, fn="mojo_bytes_free")


def test_len_of_concat_with_named_operand_frees_only_the_result():
    lines = _lines(_compile(
        'def f(b: bytes) -> int:\n'
        '    return len(b + b"x")\n'))
    res = _temp_from(lines, "mojo_bytes_concat")
    _assert_freed_once_after_read(lines, res, fn="mojo_bytes_free")
    assert _free_indices(lines, "b", fn="mojo_bytes_free") == [], "\n".join(lines)


def test_len_of_repeat_frees_operand_and_result():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(s.encode() * 2)\n'))
    enc = _temp_from(lines, "mojo_bytes_from_str")
    res = _temp_from(lines, "mojo_bytes_repeat")
    _assert_freed_once_after_read(lines, enc, fn="mojo_bytes_free")
    _assert_freed_once_after_read(lines, res, fn="mojo_bytes_free")


def test_mixed_concat_frees_the_as_bytes_intermediate():
    # Compile-shape pin for the mistyped-operand arm (`bytes + X` where X
    # is not statically bytes): the `mojo_bytes_from_cstr` temp built for
    # this concat alone is released behind the concat copy; the named
    # char* operand it was built from is not freed.
    lines = _lines(_compile(
        'def f(b: bytes, s: str) -> int:\n'
        '    return len(b + s)\n'))
    built = _temp_from(lines, "mojo_bytes_from_cstr")
    _assert_freed_once_after_read(lines, built, fn="mojo_bytes_free")
    assert _free_indices(lines, "s", fn="mojo_bytes_free") == [], "\n".join(lines)
    assert _free_indices(lines, "b", fn="mojo_bytes_free") == [], "\n".join(lines)


# --- bytearray() credit ----------------------------------------------------------

def test_len_of_bytearray_ctor_frees_it_after_the_len():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(bytearray(s, "utf-8"))\n'))
    tmp = _arg_temp(lines, "mojo_bytes_len")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def test_len_of_empty_bytearray_frees_it_after_the_len():
    _assert_freed(
        'def f() -> int:\n'
        '    return len(bytearray())\n',
        "mojo_bytearray_new")


def test_runtime_bytes_reads_are_unchanged_by_the_frees():
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len("abcd".encode()[1:3])\n'
           '        total = total + "abcd".encode()[0]\n'
           '        total = total + len(b"x" + "abcd".encode())\n'
           '        total = total + len(bytearray("abc", "utf-8"))\n'
           '    b = b"xyz"\n'
           '    print(total)\n'
           '    print(len(b))\n'
           '    print(b[0])\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per pass: len(b"bc") + 97 + len(b"xabcd") + len(bytearray(b"abc")).
    expected = 1000 * (2 + 97 + 5 + 3)
    assert stdout.strip().splitlines() == [str(expected), "3", "120"], stdout


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("PASS")
