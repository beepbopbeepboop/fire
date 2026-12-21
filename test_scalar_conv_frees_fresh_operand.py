"""Regression test: a fresh string/bytes operand of a read-once scalar
conversion (`hash`, `int`, `float`) or of `len` is freed after the read.

`hash(s[1:4])`, `int(s[1:4])` and `float(s[1:4])` each build a slice temp for
ONE conversion. `mojo_hash_str` / `mojo_make_int` / `mojo_make_int_base` /
`mojo_make_float` read the characters and answer a scalar VALUE copied out of
them, so nothing references the temp once the call has returned: it leaked on
every evaluation -- the small-strings live set of the 2026-12-08c census
(the fresh-operand free census (commit history, 2026-12-08), design (1), consumer
classes `hash(<fresh str>)` / `int(<fresh str>)`).

`len(s.encode())` / `len(bytes(s, "utf-8"))` are the bytes twin: the MojoBytes
temp is read once by `mojo_bytes_len` and retains nothing, but neither the
`str.encode` / `bytes()` producers nor the `len` arm credited or freed it
(the bytes path's `mojo_bytes_from_cstr` intermediate of the 2026-12-10f
still-open list). Both producers now note their result fresh (every arm
allocates a new MojoBytes) and the `len` arm frees a fresh bytes operand
behind the length read, through `mojo_bytes_free`.

The frees go through `emit_infra.free_fresh_read_operand` / the len arm's
`_free_fresh_container`, the same predicate every other read-and-discard
consumer uses, so a named operand (`t = s[1:4]; int(t)`) and a pooled literal
(`int("42")`) keep their owner.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed operands are read correctly across a loop.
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


def _temp_from(lines, producer):
    """The (first) temp assigned from `producer (...)`."""
    pat = re.compile(r"\s*(\w+) = %s \(" % re.escape(producer))
    for line in lines:
        m = pat.match(line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


def _arg_temp(lines, fn):
    """The temp passed as the first argument of `fn (`."""
    pat = re.compile(r"%s \((\w+)" % re.escape(fn))
    for line in lines:
        m = pat.search(line)
        if m:
            return m.group(1)
    raise AssertionError("no %s call in:\n%s" % (fn, "\n".join(lines)))


def _free_indices(lines, temp, fn="free"):
    pat = re.compile(r"\b%s \(%s\);" % (re.escape(fn), re.escape(temp)))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _last_read_index(lines, temp):
    """The last line that mentions `temp` other than a free of it."""
    pat = re.compile(r"\b%s\b" % re.escape(temp))
    hits = [i for i, line in enumerate(lines)
            if pat.search(line) and not re.search(r"\w*free\w* \(%s\);" % re.escape(temp), line)]
    assert hits, "no read of %s in:\n%s" % (temp, "\n".join(lines))
    return hits[-1]


def _assert_freed_once_after_read(lines, temp, fn="free"):
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must appear exactly once, found %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))
    read = _last_read_index(lines, temp)
    assert frees[0] > read, (
        "%s (%s) at line %d precedes the read at line %d:\n%s"
        % (fn, temp, frees[0], read, "\n".join(lines)))


# --- hash(...) ---------------------------------------------------------------

def test_hash_of_slice_frees_it_after_the_hash():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return hash(s[1:4])\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp, fn="free")


def test_hash_of_named_string_is_not_freed():
    # A name owns its value: the slice temp is bound to `t` and the hash must
    # not release it.
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    t = s[1:4]\n'
        '    return hash(t)\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


# --- int(...) / float(...) ---------------------------------------------------

def test_int_of_slice_frees_it_after_the_parse():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return int(s[1:4])\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp, fn="free")


def test_int_of_concat_frees_it_after_the_parse():
    lines = _lines(_compile(
        'def f(a: str, b: str) -> int:\n'
        '    return int(a + b)\n'))
    tmp = _temp_from(lines, "mojo_str_cat")
    _assert_freed_once_after_read(lines, tmp, fn="free")


def test_int_of_fresh_call_frees_it_after_the_parse():
    # `mk` returns a concatenation, so the call-site fresh-returning analysis
    # credits its result temp (a literal return would be pooled, correctly
    # not freed -- see test_int_of_literal_is_not_freed).
    lines = _lines(_compile(
        'def mk() -> str:\n'
        '    return "4" + "2"\n'
        '\n'
        'def f() -> int:\n'
        '    return int(mk())\n'))
    tmp = _arg_temp(lines, "mojo_make_int")
    _assert_freed_once_after_read(lines, tmp, fn="free")


def test_int_of_named_string_is_not_freed():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    t = s[1:4]\n'
        '    return int(t)\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_int_of_literal_is_not_freed():
    # A pooled string literal is a `_slit_` global, never a fresh temp.
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return int("42")\n'))
    tmp = _arg_temp(lines, "mojo_make_int")
    assert _free_indices(lines, tmp) == [], "\n".join(lines)


def test_int_base_of_slice_frees_it_after_the_parse():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return int(s[1:4], 16)\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp, fn="free")


def test_float_of_slice_frees_it_after_the_parse():
    lines = _lines(_compile(
        'def f(s: str) -> float:\n'
        '    return float(s[1:4])\n'))
    tmp = _temp_from(lines, "mojo_cstr_slice_cp")
    _assert_freed_once_after_read(lines, tmp, fn="free")


# --- len(<fresh bytes>) ------------------------------------------------------

def test_len_of_encode_frees_the_bytes_after_the_len():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(s.encode())\n'))
    tmp = _temp_from(lines, "mojo_bytes_from_str")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def test_len_of_bytes_ctor_frees_it_after_the_len():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(bytes(s[1:4], "utf-8"))\n'))
    tmp = _temp_from(lines, "mojo_bytes_from_str")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def test_len_of_fresh_call_bytes_frees_it_after_the_len():
    # `mk` returns a concatenation, so its result temp is credited fresh at
    # the call site (a bytes-literal return is not credited today; see the
    # doc entry -- that analysis gap is out of this change's scope).
    lines = _lines(_compile(
        'def mk() -> bytes:\n'
        '    return b"a" + b"b"\n'
        '\n'
        'def f() -> int:\n'
        '    return len(mk())\n'))
    tmp = _arg_temp(lines, "mojo_bytes_len")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def test_len_of_named_bytes_is_not_freed():
    # A name owns its value: the encode temp is bound to `b`; len must not
    # release it (its one owner free, if any, is the local's own cleanup).
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    b = s.encode()\n'
        '    return len(b)\n'))
    tmp = _temp_from(lines, "mojo_bytes_from_str")
    assert _free_indices(lines, tmp, fn="mojo_bytes_free") == [], "\n".join(lines)


def test_runtime_conversions_reads_are_unchanged_by_the_frees():
    # The freed operands are read by their conversion before the free: the
    # linked program's output matches CPython across a loop, and a named
    # operand still answers after being converted.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "x123y"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + int(s[1:4])\n'
           '        total = total + int(float(s[1:4]))\n'
           '        total = total + len(s.encode())\n'
           '        total = total + len(bytes(s[1:3], "utf-8"))\n'
           '        h = hash(s[1:4])\n'
           '    t = s[1:4]\n'
           '    print(total)\n'
           '    print(int(t))\n'
           '    print(len(s.encode()))\n'
           '    print(len(t))\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # int("123") + int(float("123")) + len(b"x123y") + len(b"x1") per pass.
    expected = 1000 * (123 + 123 + 5 + 2)
    assert stdout.strip().splitlines() == [str(expected), "123", "5", "3"], stdout


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
    print("PASS")
