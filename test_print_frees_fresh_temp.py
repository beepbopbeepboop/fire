"""Regression test: `print(<fresh temp>)` must free that temp after printing.

`_gen_print` released the transient decimals it borrowed
(`mojo_cstr_or_int_release`) and the repr-walker buffers it built
(`_owned_reprs`), but never the printed argument's OWN temp when that temp
was a fresh allocation whose only consumer is the print: a string slice, a
`str(...)` conversion, an f-string's final `mojo_str_cat`, a `str.replace`
result, a list literal. Strings were 135M of the live set at the
2026-12-08c census of the self-hosted compile ("print(x) frees a fresh
argument temp", the GIR self-host divergence work (doc/SELFHOST_DIVERGENCE_WORKFLOW.md) part 5).

The slice producers were also never MARKED fresh (`mojo_cstr_slice_cp` /
`mojo_cstr_slice_step` / `mojo_cstr_slice_n` were absent from
`_FRESH_STRING_RETURNS`, unlike `mojo_cstr_slice`), so no consumer could
have freed them even if it had asked.

Built on `gimple_codegen.compile_to_gimple(src)` (no build, no link): each
case compiles a snippet and asserts on the emitted C lines.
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


def _producer_temps(lines, producer):
    """Temps assigned from `producer (...)`, in emission order."""
    out = []
    for line in lines:
        m = re.match(r"\s*(\w+) = %s \(" % re.escape(producer), line)
        if m:
            out.append(m.group(1))
    return out


def _print_index(lines, temp):
    needle = "mojo_print (%s)" % temp
    for i, line in enumerate(lines):
        if needle in line:
            return i
    raise AssertionError("no mojo_print of %s in:\n%s" % (temp, "\n".join(lines)))


def _free_indices(lines, temp, fn="free"):
    needle = "%s (%s)" % (fn, temp)
    return [i for i, line in enumerate(lines) if needle in line]


def _assert_freed_after_print(lines, temp, fn="free"):
    """`temp` is read by a mojo_print and freed by `fn` exactly once, after
    that print (never before it, never twice)."""
    p = _print_index(lines, temp)
    frees = _free_indices(lines, temp, fn)
    assert len(frees) == 1, (
        "%s (%s) must be freed exactly once after its print, found %d at "
        "%s (print at line %d):\n%s"
        % (fn, temp, len(frees), frees, p, "\n".join(lines)))
    assert frees[0] > p, (
        "%s (%s) at line %d frees the temp BEFORE the mojo_print that "
        "reads it at line %d:\n%s"
        % (fn, temp, frees[0], p, "\n".join(lines)))


def _printed_producer_temp(lines, producer, occurrence=-1):
    """The temp a `producer` call assigned that is actually printed: for an
    f-string there are several `mojo_str_cat` temps and only the final one
    reaches `mojo_print`."""
    for temp in _producer_temps(lines, producer):
        try:
            _print_index(lines, temp)
        except AssertionError:
            continue
        return temp
    raise AssertionError("no printed temp from %s in:\n%s"
                         % (producer, "\n".join(lines)))


def test_print_frees_string_slice_temp():
    c = _compile('def main():\n    s = "abcdef"\n    print(s[1:4])\n')
    lines = _lines(c)
    temp = _printed_producer_temp(lines, "mojo_cstr_slice_cp")
    _assert_freed_after_print(lines, temp)


def test_print_frees_stepped_string_slice_temp():
    c = _compile('def main():\n    s = "abcdef"\n    print(s[::-1])\n')
    lines = _lines(c)
    temp = _printed_producer_temp(lines, "mojo_cstr_slice_step")
    _assert_freed_after_print(lines, temp)


def test_print_frees_str_conversion_temp():
    # A literal int is a proven-plain number: _stringify_value spells it via
    # mojo_str_from_int (not the word-fresh discriminator path). The fresh
    # decimal temp is still owned by the print and must be freed once, after.
    c = _compile("def main():\n    print(str(12))\n")
    lines = _lines(c)
    temp = _printed_producer_temp(lines, "mojo_str_from_int")
    _assert_freed_after_print(lines, temp)


def test_print_frees_str_word_fresh_temp():
    # An int-typed parameter is an int-word that is NOT proven plain at the
    # print site, so _stringify_value routes it through mojo_str_word_fresh
    # (the discriminator path). Pin that this producer's temp is also freed
    # exactly once after the print.
    c = _compile("def f(x: int):\n    print(str(x))\ndef main():\n    f(12)\n")
    lines = _lines(c)
    temp = _printed_producer_temp(lines, "mojo_str_word_fresh")
    _assert_freed_after_print(lines, temp)


def test_print_frees_fstring_final_temp():
    c = _compile('def main():\n    s = "abcdef"\n    print(f"v={s}!")\n')
    lines = _lines(c)
    temp = _printed_producer_temp(lines, "mojo_str_cat")
    _assert_freed_after_print(lines, temp)


def test_print_frees_replace_temp():
    c = _compile('def main():\n    s = "abcdef"\n    print(s.replace("a", "z"))\n')
    lines = _lines(c)
    (impl_temp,) = _producer_temps(lines, "_char_replace_impl")
    # The printed value is the `char *` cast of the impl's int64_t result.
    cast_temp = None
    for line in lines:
        m = re.match(r"\s*(\w+) = \(char \*\)%s;" % re.escape(impl_temp), line)
        if m:
            cast_temp = m.group(1)
    assert cast_temp is not None, (
        "no (char *) cast of the _char_replace_impl result in:\n%s"
        % "\n".join(lines))
    _assert_freed_after_print(lines, cast_temp)


def test_print_frees_list_literal_temp():
    c = _compile("def main():\n    print([1, 2])\n")
    lines = _lines(c)
    (list_temp,) = _producer_temps(lines, "mojo_list_new")
    # The list itself is printed through its repr temp; the list temp must
    # be freed after that print, exactly once.
    created = next(i for i, line in enumerate(lines)
                   if "mojo_list_new (%s" % "" in line or
                   re.match(r"\s*%s = mojo_list_new \(" % list_temp, line))
    printed = next(i for i in range(created, len(lines))
                   if "mojo_print (" in lines[i])
    frees = _free_indices(lines, list_temp, "mojo_list_free")
    assert len(frees) == 1 and frees[0] > printed, (
        "mojo_list_free (%s) must appear exactly once after the print at "
        "line %d, found %s:\n%s"
        % (list_temp, printed, frees, "\n".join(lines)))


def test_print_frees_only_after_the_last_argument():
    # Multi-argument print: the separator prints between arguments read the
    # PREVIOUS argument's buffer, so no argument temp may be freed until
    # every argument (and separator) has been printed.  The middle argument
    # is a literal-int str() conversion, which the proven-plain gate spells
    # via mojo_str_from_int.
    c = _compile(
        'def main():\n'
        '    s = "abcdef"\n'
        '    print(s[1:4], str(12), s[::-1])\n')
    lines = _lines(c)
    temps = [
        _printed_producer_temp(lines, "mojo_cstr_slice_cp"),
        _printed_producer_temp(lines, "mojo_str_from_int"),
        _printed_producer_temp(lines, "mojo_cstr_slice_step"),
    ]
    last_print = max(_print_index(lines, t) for t in temps)
    for temp in temps:
        frees = _free_indices(lines, temp)
        assert len(frees) == 1 and frees[0] > last_print, (
            "free (%s) at %s must come after the last argument print at "
            "line %d:\n%s" % (temp, frees, last_print, "\n".join(lines)))


def test_print_frees_only_after_the_last_argument_word_fresh():
    # Same multi-argument ordering property, but with a str() conversion that
    # takes the word-fresh (unproven-plain int word) producer rather than the
    # literal-int mojo_str_from_int producer.
    c = _compile(
        'def f(x: int):\n'
        '    s = "abcdef"\n'
        '    print(s[1:4], str(x), s[::-1])\n'
        'def main():\n'
        '    f(12)\n')
    lines = _lines(c)
    temps = [
        _printed_producer_temp(lines, "mojo_cstr_slice_cp"),
        _printed_producer_temp(lines, "mojo_str_word_fresh"),
        _printed_producer_temp(lines, "mojo_cstr_slice_step"),
    ]
    last_print = max(_print_index(lines, t) for t in temps)
    for temp in temps:
        frees = _free_indices(lines, temp)
        assert len(frees) == 1 and frees[0] > last_print, (
            "free (%s) at %s must come after the last argument print at "
            "line %d:\n%s" % (temp, frees, last_print, "\n".join(lines)))


def test_print_does_not_free_a_named_temp():
    # `t = s[1:4]; print(t)`: the slice temp is bound to the NAME t, so the
    # print must not free anything -- the name's owner frees it (here: not
    # at the print at all). This is what stops the fix passing by freeing
    # every printed argument.
    c = _compile(
        'def main():\n'
        '    s = "abcdef"\n'
        '    t = s[1:4]\n'
        '    print(t)\n')
    lines = _lines(c)
    p = _print_index(lines, "t")
    # The print "neighbourhood": from the argument print through the
    # trailing newline print that ends this print statement.
    end = next(i for i in range(p + 1, len(lines)) if "mojo_print (" in lines[i])
    window = lines[p:end + 1]
    assert not any("free (" in line for line in window), (
        "print(t) freed a temp inside its own print neighbourhood "
        "(lines %d..%d):\n%s" % (p, end, "\n".join(window)))
    (slice_temp,) = _producer_temps(lines, "mojo_cstr_slice_cp")
    assert slice_temp not in [l.split("(")[-1].rstrip(");")
                              for l in window if "free (" in l], (
        "print(t) freed the slice temp %s that is bound to t:\n%s"
        % (slice_temp, "\n".join(lines)))


def test_print_int_literal_frees_fresh_temp_and_literal_never_freed():
    # `print(12)`: a literal int is a proven-plain number, so the print path
    # spells it via mojo_str_from_int (a fresh decimal temp). That temp is
    # owned by the print and must be freed exactly once, after it — the same
    # property as print(str(12)), reached via the direct-int print path rather
    # than an explicit str() conversion.
    # `print("literal")`: a pooled string literal is never freed.
    c = _compile('def main():\n    print(12)\n    print("literal")\n')
    lines = _lines(c)
    temp = _printed_producer_temp(lines, "mojo_str_from_int")
    _assert_freed_after_print(lines, temp)
    # The literal reaches mojo_print through a temp loaded from the pool;
    # that temp must never be freed.
    lit_prints = [line for line in lines if "mojo_print (_slit" in line]
    assert lit_prints == [], "unexpected direct literal print: %s" % lit_prints
    for line in lines:
        m = re.match(r"\s*(\w+) = _slit_\d+;", line)
        if m:
            # Only the "literal" pool entry: the newline temps are _slit too,
            # and none of them may be freed either.
            assert _free_indices(lines, m.group(1)) == [], (
                "pooled literal temp %s was freed:\n%s"
                % (m.group(1), "\n".join(lines)))


if __name__ == "__main__":
    test_print_frees_string_slice_temp()
    test_print_frees_stepped_string_slice_temp()
    test_print_frees_str_conversion_temp()
    test_print_frees_str_word_fresh_temp()
    test_print_frees_fstring_final_temp()
    test_print_frees_replace_temp()
    test_print_frees_list_literal_temp()
    test_print_frees_only_after_the_last_argument()
    test_print_frees_only_after_the_last_argument_word_fresh()
    test_print_does_not_free_a_named_temp()
    test_print_int_literal_frees_fresh_temp_and_literal_never_freed()
    print("PASS")
