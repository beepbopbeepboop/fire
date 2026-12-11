"""Regression test: the `mojo_bytes_from_cstr` intermediate of `s.as_bytes()[i]` is freed.

`s.as_bytes()[i]` on a C string lowers to `mojo_bytes_from_cstr (s)` (a fresh
NUL-terminated MojoBytes copy) and then `mojo_bytes_get_checked (b, i)`, which
reads one byte and keeps neither the bytes object nor its buffer. The copy was
never released: it leaked on every evaluation. Part 3 of the
`bugs/hard/gate-native-dumpfull.md` split (design (1): a fresh temporary
consumed by a call that does not let it escape is freed after the call).

The runtime had no `mojo_bytes_free` because a bytes object was registered in
`_reg_bytes` and never removed, so an address could never be recycled. The fix
adds `mojo_bytes_free`, which unregisters the object (`_pr_del`) before it
releases the buffer and the header, so a recycled address can never look like a
registered bytes object.

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses: the producer is registered as a
fresh value with `note_fresh_result`, and the free lands after the
`mojo_bytes_get_checked` read it follows.

The ESCAPING case is the `struct.pack("3s", s)` lowering: the bytes copy is
appended into a list (`mojo_list_append_str`), and the list keeps its pointer,
so the copy must NOT be freed there. That case is green before and after.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed copies are read correctly across a loop.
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


def _free_indices(lines, temp, fn):
    pat = re.compile(r"\b%s \(%s\);" % (re.escape(fn), re.escape(temp)))
    return [i for i, line in enumerate(lines) if pat.search(line)]


def _last_read_index(lines, temp):
    """The last line that mentions `temp` other than a free of it."""
    pat = re.compile(r"\b%s\b" % re.escape(temp))
    hits = [i for i, line in enumerate(lines)
            if pat.search(line) and not re.search(r"\w*free\w* \(%s\);" % re.escape(temp), line)]
    assert hits, "no read of %s in:\n%s" % (temp, "\n".join(lines))
    return hits[-1]


def _assert_freed_once_after_read(lines, temp, fn):
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must appear exactly once, found %s:\n%s"
        % (fn, temp, frees, "\n".join(lines)))
    read = _last_read_index(lines, temp)
    assert frees[0] > read, (
        "%s (%s) at line %d precedes the read at line %d:\n%s"
        % (fn, temp, frees[0], read, "\n".join(lines)))


def test_as_bytes_subscript_of_a_name_frees_the_copy_after_the_read():
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return s.as_bytes()[0]\n'))
    tmp = _temp_from(lines, "mojo_bytes_from_cstr")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def test_as_bytes_subscript_of_a_literal_frees_the_copy_after_the_read():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return "abc".as_bytes()[1]\n'))
    tmp = _temp_from(lines, "mojo_bytes_from_cstr")
    _assert_freed_once_after_read(lines, tmp, fn="mojo_bytes_free")


def test_struct_pack_of_a_cstr_keeps_the_copy_its_list_holds():
    # The list appended by struct.pack keeps the copy's pointer, so the copy
    # escapes into the list and nothing here may free it.
    lines = _lines(_compile(
        'import struct\n'
        '\n'
        'def f(s: str) -> int:\n'
        '    return len(struct.pack("3s", s))\n'))
    tmp = _temp_from(lines, "mojo_bytes_from_cstr")
    assert _free_indices(lines, tmp, "mojo_bytes_free") == [], "\n".join(lines)


def test_runtime_as_bytes_reads_are_unchanged_by_the_free():
    # Each copy is read by get_checked before it is freed: the linked
    # program's total matches CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + "abc".as_bytes()[1]\n'
           '        total = total + "xyz".as_bytes()[i % 3]\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # "abc"[1] = 98; "xyz" bytes are 120, 121, 122 cycling with i % 3.
    cycle = [120, 121, 122]
    expected = 1000 * 98 + sum(cycle[i % 3] for i in range(1000))
    assert stdout.strip() == str(expected), stdout
