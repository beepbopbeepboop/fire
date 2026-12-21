"""Regression test: a fresh string/list receiver of a slice is freed after it.

`s.upper()[1:3]`, `s.replace("a", "b")[::2]` and `s[1:4][1:2]` each build a
string temp that exists only to be sliced. The slice reads the temp and
returns a NEW string (`mojo_cstr_slice_cp` / `mojo_cstr_slice_step` always
malloc their result, never their receiver), so the receiver temp was leaked
on every evaluation -- the containers-and-strings live set of the 2026-12-08c
census (the fresh-operand free census (commit history, 2026-12-08), design (1)).

The list twin (a20n456): `[1, 2, 3, 4, 5][1:4][1:2]` leaked its inner slice
temp the same way (`mojo_list_slice` copies the element words into a new
list and never aliases its receiver, in both the plain and stepped arms).
The list free is the PLAIN `mojo_list_free` only: a receiver marked as
owning its string elements (`s.split(",")`, the `_owned_str_elem_vals`
set) declines, because the outer slice borrows those element pointers and
an owned-strings teardown would free them under the result.

The free goes through `emit_infra.free_fresh_read_operand`, the same predicate
every other read-and-discard consumer uses: a named receiver
(`t = s.upper(); t[1:3]`) keeps its owner, and the free lands after the slice
call that reads it.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link) for the
shape assertions, and on `test_gimple.program_stdout_linked` for the runtime
check that the freed receivers are read correctly across a loop.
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


def _slice_receivers(lines, producer="mojo_cstr_slice_cp"):
    """The receiver temp of each `producer (recv, ...)` slice call, in order."""
    pat = re.compile(r"= %s \((\w+),"  % re.escape(producer))
    out = []
    for line in lines:
        m = pat.search(line)
        if m:
            out.append(m.group(1))
    assert out, "no %s in:\n%s" % (producer, "\n".join(lines))
    return out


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


def test_slice_of_upper_frees_the_receiver_after_the_slice():
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s.upper()[1:3]\n'))
    (recv,) = _slice_receivers(lines)
    _assert_freed_once_after_read(lines, recv)


def test_stepped_slice_of_replace_frees_the_receiver_after_the_slice():
    # The stepped arm (`mojo_cstr_slice_step`) is a separate call and needs
    # the same free.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s.replace("a", "b")[::2]\n'))
    (recv,) = _slice_receivers(lines, producer="mojo_cstr_slice_step")
    _assert_freed_once_after_read(lines, recv)


def test_slice_of_slice_frees_the_inner_slice_after_the_outer_slice():
    # Receivers in call order: `s` (the parameter, owned by the caller), then
    # the inner slice's result, which only the outer slice reads.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return s[1:4][1:2]\n'))
    recvs = _slice_receivers(lines)
    assert len(recvs) == 2, "\n".join(lines)
    assert _free_indices(lines, recvs[0]) == [], "\n".join(lines)
    _assert_freed_once_after_read(lines, recvs[1])


def test_slice_of_named_receiver_is_not_freed():
    # A name owns its value: the slice must not free `t` itself. Its one free
    # is the local's own cleanup (ownership_destruct), so a second free here
    # is the double free this guards against.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    t = s.upper()\n'
        '    return t[1:3]\n'))
    (recv,) = _slice_receivers(lines)
    assert len(_free_indices(lines, recv)) == 1, "\n".join(lines)


def test_list_slice_of_slice_frees_the_inner_slice_after_the_outer_slice():
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return len([1, 2, 3, 4, 5][1:4][1:2])\n'))
    recvs = _slice_receivers(lines, producer="mojo_list_slice")
    assert len(recvs) == 2, "\n".join(lines)
    _assert_freed_once_after_read(lines, recvs[1], fn="mojo_list_free")


def test_stepped_list_slice_frees_a_fresh_receiver_after_the_slice():
    lines = _lines(_compile(
        'def g(x: list) -> list:\n'
        '    return [x, x]\n'
        '\n'
        'def f() -> int:\n'
        '    return len(g(1)[::2])\n'))
    (recv,) = _slice_receivers(lines, producer="mojo_list_slice_step")
    # The stepped arm materializes its receiver (`_t9 = _t1` for the call
    # argument); the freed temp is that copy's SOURCE, the call result.
    _src = None
    for line in lines:
        _m = re.match(r"\s*%s = (\w+);" % re.escape(recv), line)
        if _m:
            _src = _m.group(1)
    assert _src is not None and _src != recv, "\n".join(lines)
    _assert_freed_once_after_read(lines, _src, fn="mojo_list_free")


def test_list_slice_of_slice_frees_only_the_inner_list_buffer():
    # String elements are borrowed by the outer slice: the inner temp is
    # torn down with the PLAIN list free, never the owned-strings teardown.
    lines = _lines(_compile(
        'def f() -> int:\n'
        '    return len(["a", "bb", "ccc", "dddd"][1:3][0:1])\n'))
    recvs = _slice_receivers(lines, producer="mojo_list_slice")
    assert len(recvs) == 2, "\n".join(lines)
    _assert_freed_once_after_read(lines, recvs[1], fn="mojo_list_free")
    assert not any("mojo_list_free_owned_strs" in line for line in lines), \
        "\n".join(lines)


def test_list_slice_of_named_receiver_frees_only_the_inner_slice():
    lines = _lines(_compile(
        'def f(x: list) -> int:\n'
        '    return len(x[1:3][0:1])\n'))
    recvs = _slice_receivers(lines, producer="mojo_list_slice")
    assert len(recvs) == 2, "\n".join(lines)
    # The parameter itself is never freed by a slice; the inner slice temp
    # (the outer slice's receiver) is freed once, after the outer read.
    assert _free_indices(lines, recvs[0], fn="mojo_list_free") == [], "\n".join(lines)
    _assert_freed_once_after_read(lines, recvs[1], fn="mojo_list_free")


def test_list_slice_of_split_result_declines_the_receiver_free():
    # A `split` result sole-owns its strings (`_owned_str_elem_vals`); the
    # outer slice borrows them, so neither free flavour may touch the
    # receiver here (leaking it is the safe direction).
    lines = _lines(_compile(
        'def f(s: str) -> int:\n'
        '    return len(s.split(",")[1:3])\n'))
    (recv,) = _slice_receivers(lines, producer="mojo_list_slice")
    assert _free_indices(lines, recv, fn="mojo_list_free") == [], "\n".join(lines)
    assert _free_indices(lines, recv, fn="mojo_list_free_owned_strs") == [], \
        "\n".join(lines)


def test_runtime_list_slice_of_slice_reads_are_unchanged_by_the_free():
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len([1, 2, 3, 4, 5][1:4][1:2])\n'
           '        total = total + len(["a", "bb", "ccc", "dddd"][1:3][0:1])\n'
           '        total = total + len("a,b,c".split(",")[1:3])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # Per iteration: [2,3,4][1:2] is 1 element, ["bb","ccc"][0:1] is 1,
    # and the split slice is 2 elements.
    assert stdout.strip() == str(1000 * (1 + 1 + 2)), stdout


def test_runtime_slice_reads_are_unchanged_by_the_free():
    # The freed receiver is read by the slice before the free: the linked
    # program's slices match CPython's across a loop.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    s = "abcdef"\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len(s.upper()[1:3])\n'
           '        total = total + len(s.replace("a", "b")[1:3])\n'
           '        total = total + len(s.upper()[::2])\n'
           '    print(total)\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    # "BC", "cd" and "ACE" are 2 + 2 + 3 characters per iteration.
    assert stdout.strip() == str(1000 * (2 + 2 + 3)), stdout
