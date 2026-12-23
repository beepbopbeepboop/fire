#!/usr/bin/env python3
"""CPython-oracle table for what `print` writes, on BOTH formal backends.

`print` is the one output call this path lowers for real: it builds a `printf`
format out of what each operand statically is and passes the operands as
varargs, so what lands on stdout is what the source says. That makes it the
place where every question about FORMATTING becomes observable, and it is why
this file is a table rather than a pile of cases: one row per SHAPE of operand,
each built and RUN on both architectures and compared against CPython running
the same text in this process.

**CPython is the oracle, not a copied expectation.** Every `("value",)` row
computes its own answer by running the same source through `python3` here, so a
row cannot rot into asserting a hand-written number and a fix that changes what
this path prints cannot be satisfied by editing the table. That is the whole
argument for the shape: the expected text is a property of the SOURCE, and the
source is what both sides run.

**How a row is allowed to pass.** Three answers are correct on this path and a
row must say which it expects, so a refusal cannot pass for a rendering and a
rendering cannot pass for a refusal:

  * `("value",)` — the image prints what CPython prints for the same source and
    exits 0. No text is written down, because CPython computes it.
  * `("refuse", substring)` — the BUILD refuses, and the message contains
    `substring`. A substring and not the whole sentence, so a rewording does not
    break every row; but a specific one, so a message that stopped naming the
    thing it is refusing would.
  * `("divergent", here, cpython)` — the image prints `here` where CPython
    prints `cpython`. **The census of what is left**, and it is a separate
    section for the reason `test_formal_int_semantics.py` keeps its own: a
    conformance table that quietly omitted the rows this path gets WRONG would
    be a census with the failures taken out, which is the failure written down
    nowhere. Both texts are asserted, and the CPython one is checked against
    CPython, so the table cannot rot into pinning a stale "correct" answer.

**Both architectures, always.** The worst form of a formatting bug is the two
backends disagreeing about it, so every row is built and run twice. The
formal42 batch measured exactly that class: `-2**63 // -1` was a wrong number on
arm64 and a SIGFPE on x86-64, from one source, and a test that compared only
exit statuses would have called the second "did not crash".

**No row reads a value through `printf("%d", …)`.** Measured on both backends:
`%d` reads a C `int` and prints 0 for `2**62`, where `%lld` and `print` are
right (`FORMAL printf d renders 32 bits`). Every output call here is
`print`, which is also the call under test.

**What this path cannot render is refused, and a refusal is a documented
answer rather than a missing one.** The rows below name, for each shape, what is
missing: a container's brackets and separator (a loop emitting text, not a
conversion of a word), an f-string's buffer (the same missing buffer that
refuses `+`, `upper` and `join`), and `str`/`repr`/`format`/`%`/`.format()` as
names with no lowering. The float was the one of these whose answer the backend
could COMPUTE, so it is a `("value",)` row: CPython's spelling is the shortest
decimal that round-trips, which is not a libc conversion, and the emitter's
float-repr helper is that function. Its former refusal used to be a message
that was FALSE about the source — `print(1.5)` was "cannot tell whether
FloatLiteral is a string or a number" when the model's own `FLOAT_KIND` says it
is a `double` — and the value rows are what keep the correction honest.

Run:  python3 test_formal_format_conformance.py [-v] [-k SUBSTRING] [-m]
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile

from exec_budget import run_captured, wall_run_lines

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 300
BACKENDS = ("arm64", "x86_64")

#: An object address in a pinned answer. CPython writes one for an instance and
#: it is a fact about the allocator, not about the program, so a row that pins
#: one pins where the heap landed; this is what a reader compares instead.
ADDRESS_RE = re.compile(r"0x[0-9a-fA-F]{4,}")


def prog(*lines):
    """A row's source: `lines` as module-level statements.

    Module level rather than a function body because that is the harder of the
    two scopes and the one a script is written in: `formal/build.py`'s
    `_module_body_function` wraps it as `def __module_body__():`, so a
    module-level `print` goes through the same emitter with a different name —
    and, before this file's subject was fixed, a module-level `FLAG = True` lost
    its `bool` to a constant substitution that the function-local spelling never
    went through. Rows that need the other scope say so with `in_main`.
    """
    return "\n".join(lines) + "\n"


def in_main(*lines):
    """The same statements inside a function, which is the other scope.

    A `def` in the row's own source would need its own name in every row and
    would collide with the backend's entry-point conventions; this is the one
    line that says "a local", so a reader can see which scope each row is about.
    """
    return prog(*(["def _fmt_case():"] + ["    " + l for l in lines]
                  + ["", "_fmt_case()"]))


# ── the table ───────────────────────────────────────────────────────────────
#
# (name, source, want).  `want` is one of the three shapes in the module
# docstring.  Nothing here writes down a `("value",)` row's expected text: it is
# CPython's, computed per row.

ROWS = [
    # ── integers: the shape that has always worked, pinned so the other rows'
    #    fixes cannot have broken it ──────────────────────────────────────
    ("int_small", prog('print(42)'), ("value",)),
    ("int_zero", prog('print(0)'), ("value",)),
    ("int_negative", prog('print(0 - 42)'), ("value",)),
    ("int_max", prog('print(9223372036854775807)'), ("value",)),
    ("int_min", prog('print(0 - 9223372036854775807 - 1)'), ("value",)),
    # The unsigned edge, which is the row that decides the SIGNEDNESS of the
    # conversion: `%lld` on a `UInt64` whose top bit is set prints a negative
    # number, so `print` asks the operand's own type.
    ("uint64_max", in_main('a: UInt64 = 18446744073709551615', 'print(a)'),
     ("value",)),
    ("uint32_max", in_main('a: UInt32 = 4294967295', 'print(a)'), ("value",)),
    # A NARROW type, whose word is already sign/zero-extended to the 64-bit one
    # it is stored in — so width is not what decides the conversion.
    ("int8_max", in_main('a: Int8 = 127', 'print(a)'), ("value",)),
    ("int32_min", in_main('a: Int32 = 0 - 2147483647 - 1', 'print(a)'),
     ("value",)),
    ("int_expr", in_main('a = 6', 'b = 7', 'print(a * b)'), ("value",)),

    # `and`/`or` yield an OPERAND, so the text is that operand's: a string
    # printed as its address, and a bool as 0/1.
    ("and_or_of_strings", in_main('s = ""', 't = "ab"',
                                  'print(s or "dflt", t and "x", t or s)'),
     ("value",)),
    # Text built by a function that declares nothing is still text.
    ("concat_returned_undeclared",
     'def label(p):\n    return "[" + p + "]"\n\n\ndef join(parts):\n'
     '    out = ""\n    for p in parts:\n        out = out + p\n    return out\n'
     '\n\ndef main():\n    print(label("ann"), join(["a", "b"]))\n\n\nmain()\n',
     ("value",)),
    # A function that hands an argument back returns what was passed, so two
    # calls of one function can be text and a number.
    ("argument_handed_back",
     "def ident(s):\n    return s\n\n\ndef outer(s):\n    return ident(s)\n\n\n"
     "def pick(c, a, b):\n    if c:\n        return a\n    return b\n\n\n"
     'def main():\n    y = outer("ab")\n    print(ident("x"), ident(3), y)\n'
     '    print(outer("z"), pick(1, "x", "y"), pick(0, 3, 4))\n\n\nmain()\n',
     ("value",)),
    ("text_or_number_handed_back_refused",
     "def pick(c, a, b):\n    if c:\n        return a\n    return b\n\n\n"
     'def main():\n    print(pick(1, "x", 4))\n\n\nmain()\n',
     ("refuse", "cannot tell whether")),
    ("text_or_number_handed_back_to_a_name_refused",
     "def pick(c, a, b):\n    if c:\n        return a\n    return b\n\n\n"
     'def main():\n    v = pick(1, "x", 4)\n    print(v)\n\n\nmain()\n',
     ("refuse", "cannot tell whether")),
    # None is the word 0: a number that is not 0 is printed, and so is None
    # when the other values are text.
    ("value_or_none",
     "def f(n):\n    if n > 3:\n        return n\n    return None\n\n\n"
     'def g(n):\n    if n > 3:\n        return "big"\n\n\n'
     "def main():\n    print(f(5), g(1), g(9))\n\n\nmain()\n", ("value",)),
    ("zero_or_none_stops",
     "def f(n):\n    if n > 3:\n        return n\n    return None\n\n\n"
     "def main():\n    print(f(1))\n\n\nmain()\n",
     ("stops", "the function returned None or 0")),
    # The buffer holds both operands: `strdup` of the left had no room for the
    # right, and the second concatenation wrote over the first one's bytes.
    ("concat_results_do_not_overlap",
     in_main('a = "x"', 'b = a + "0123456789012345678901234567890123456789"',
             'c = a + "abcdefghijabcdefghijabcdefghijabcdefghij"',
             'd = a + "ABCDEFGHIJABCDEFGHIJABCDEFGHIJABCDEFGHIJ"',
             'print(b, c, d)'), ("value",)),
    # A chain compares text by its characters, as a single comparison does.
    ("compare_chain_of_strings",
     in_main('a = "a"', 'b = "a" + ""', 'c = "b"',
             'print(a == b == "a", a == b == c, a != c != a, 1 < 2 < 3)'),
     ("value",)),
    ("compare_chain_of_lists_refused",
     in_main('a = [1, 2]', 'print(a == [1, 2] == [1, 2])'),
     ("refuse", "ADDRESS")),
    # A nested chain tests each operand by its own kind, and evaluates it once.
    ("and_or_nested", in_main('s = ""', 't = "ab"', 'z = 0.0', 'x = 2.5',
                              'print((s and t) or "z", (s or t) and "y")',
                              'print((z or x) and 1.5, -z or 3.5)'),
     ("value",)),
    ("and_or_evaluates_once",
     'def tick(s):\n    print("tick")\n    return s\n\n\ndef main():\n'
     '    a = tick("") or tick("b")\n    print(a)\n    xs = [1, 2]\n'
     '    for y in xs or [3]:\n        print(y)\n\n\nmain()\n', ("value",)),
    ("and_or_of_ints", in_main('a = 0', 'b = 5', 'print(a or b, b and a)'),
     ("value",)),
    ("and_or_of_bools", in_main('a = 1', 'c = a > 0 and a < 9',
                                'print(c, a > 3 or a > 2)'), ("value",)),
    # A bool or a number: printed when the word can only be one of them.
    ("and_or_of_a_bool_and_an_int",
     in_main('a = 1', 'print(a < 3 and 5, a > 3 or 7)'), ("value",)),
    ("and_of_a_bool_and_an_int_stops", in_main('a = 1', 'print(a > 3 and 5)'),
     ("stops", "the value is a bool or a number")),
    # A bool a function returns without declaring it. One that can fall off its
    # end returns None as well, and is not claimed to be a bool.
    ("bool_returned_undeclared",
     "def small(n):\n    return n < 10\n\n\ndef flag(n):\n    if n > 3:\n"
     "        return True\n    return False\n\n\ndef both(n):\n"
     "    return small(n) and flag(n)\n\n\ndef main():\n"
     "    x = flag(5)\n    print(small(3), flag(1), both(5), x)\n\n\nmain()\n",
     ("value",)),

    # ── float: CPython's spelling is the SHORTEST decimal that round-trips,
    #    which is not a libc conversion, so the emitter computes it ─────────
    # The three rows that were the REFUSAL census for this shape, now that the
    # backend's float-repr helper answers them. A plain value, a zero, and a
    # float mixed into a multi-argument print.
    ("float_value", prog('print(1.5)'), ("value",)),
    ("float_zero", prog('print(0.0)'), ("value",)),
    ("float_in_a_print", prog('print("x", 1.5)'), ("value",)),
    # A negative value and the two edges of CPython's fixed/scientific choice:
    # an integer-valued float (the `.0` must survive) and a fraction.
    ("float_negative", prog('print(-1.5)'), ("value",)),
    ("float_int_val", prog('print(123.0)'), ("value",)),
    # Every layout CPython has, on each side of both switch points. arm64 lost
    # the exponent's last digit and never wrote a negative one; x86-64 wrote
    # 100.0 as `1e+02`.
    ("float_layouts_large", in_main(
        'print(100.0, 123000.0, 1e15, 9999999999999998.0)',
        'print(1e16, 1.5e18, 1e22, 1e100, -1e300)'), ("value",)),
    ("float_layouts_small", in_main(
        'print(0.1, 0.0001, 1e-5, 1.25e-7)',
        'print(-2e-300, 5e-324, 1.7976931348623157e308)'), ("value",)),
    # The seventh argument of the printf is x86-64's first stack argument, and
    # the float's buffer was addressed as if there were none.
    ("float_then_five_values", in_main(
        'a = 2.5', 'print(a, a * 2.0, 1.0 - a, 7, a > 2.0, a == 2.5)'),
     ("value",)),
    # A MODULE-level float, which printed as the integer 3 when the folder
    # still truncated one.
    ("float_module_level", prog('x = 3.14159', 'y = -2.5', 'z = 96.0',
                                'print(x, y, z, x > 3)'), ("value",)),
    ("float_module_level_in_a_function",
     "x = 0.5\n\n\ndef f():\n    return x\n\n\ndef main():\n    print(f(), x)\n"
     "\n\nmain()\n", ("value",)),
    ("float_fraction", prog('print(0.1)'), ("value",)),

    # ── bool: CPython prints a WORD, and every one of these used to print the
    #    word's own 0/1 ───────────────────────────────────────────────────
    ("bool_true", prog('print(True)'), ("value",)),
    ("bool_false", prog('print(False)'), ("value",)),
    # A COMPARISON is a bool whatever any declaration says, and it is the shape
    # every `check` helper in this repository's own source writes.
    ("bool_compare_true", in_main('a = 1', 'b = 2', 'print(a < b)'),
     ("value",)),
    ("bool_compare_false", in_main('a = 1', 'b = 2', 'print(a > b)'),
     ("value",)),
    ("bool_eq", in_main('a = "x"', 'b = "x"', 'print(a == b)'), ("value",)),
    ("bool_ne", in_main('a = 1', 'b = 2', 'print(a != b)'), ("value",)),
    ("bool_is", in_main('n2 = None', 'print(n2 is None)'), ("value",)),
    ("bool_in", in_main('xs = [1, 2]', 'print(2 in xs)'), ("value",)),
    ("bool_not", in_main('a = 1', 'print(not a)'), ("value",)),
    # A `Bool` DECLARATION is the evidence a shape cannot supply, so these three
    # are a different reader: a parameter, an annotated local, and a frame field
    # (the last is pinned below rather than here, because it needs a struct).
    ("bool_param", in_main('def show(flag: Bool):', '    print(flag)',
                           'show(True)', 'show(False)'), ("value",)),
    ("bool_local", in_main('b: Bool = True', 'print(b)'), ("value",)),
    ("bool_local_false", in_main('b: Bool = False', 'print(b)'), ("value",)),
    # A `-> Bool` CALLEE, whose declared return type is in the emitter's function
    # table rather than in the model's.
    ("bool_call", prog('def flag() -> Bool:', '    return True',
                       'print(flag())'), ("value",)),
    ("bool_call_local", in_main('def flag() -> Bool:', '    return True',
                                'b = flag()', 'print(b)'), ("value",)),
    # A module-level CONSTANT, which is the shape that needed the substitution
    # fixed as well as the printer: the folded word is 1, and the read used to
    # become an `IntLiteral(1)`.
    ("bool_const", prog('FLAG = True', 'print(FLAG)'), ("value",)),
    ("bool_const_annotated", prog('FLAG: Bool = False', 'print(FLAG)'),
     ("value",)),
    # And the MIXED print, which is the case the render has to get right: one
    # `printf`, five conversions, a literal and a value and a bool and `None`.
    ("print_mixed", prog('print("a", 1, "b", True, None)'), ("value",)),
    ("print_bool_with_text", in_main('a = 1', 'b = 1 + 1',
                                     'print("eq:", a == b, "!")'), ("value",)),

    # ── None: no representation at all, so only a build-time decision is
    #    renderable, and it is the four characters ─────────────────────────
    ("none_literal", prog('print(None)'), ("value",)),
    ("none_name", in_main('n2 = None', 'print(n2)'), ("value",)),
    ("none_const", prog('N = None', 'print(N)'), ("value",)),
    # A name rebound to something else claims NOTHING, which is the rule that
    # keeps the two rows above from being a wrong answer for this one.
    ("none_then_int", in_main('n2 = None', 'n2 = 5', 'print(n2)'),
     ("value",)),

    # ── str: the shape `print` has always had, and the escapes that decide
    #    whether a format string is a format string ───────────────────────
    ("str_plain", prog('print("hi")'), ("value",)),
    ("str_empty", prog('print("")'), ("value",)),
    ("str_double_quote", prog('print("a\\"b")'), ("value",)),
    ("str_single_quote", prog('print("a\'b")'), ("value",)),
    ("str_backslash", prog('print("a\\\\b")'), ("value",)),
    ("str_backslash_n", prog('print("a\\\\nb")'), ("value",)),
    ("str_tab", prog('print("a\\tb")'), ("value",)),
    ("str_newline", prog('print("a\\nb")'), ("value",)),
    ("str_return", prog('print("a\\rb")'), ("value",)),
    # A NUL is the one character this path cannot print at all: the literal is a
    # NUL-terminated table entry and `%s` stops at the first one, so the line
    # would be cut short at offset 1 of 3. Refused rather than truncated.
    ("str_nul_refused", prog('print("a\\x00b")'),
     ("refuse", "print() of text holding a NUL byte is refused")),
    ("str_nul_in_sep_refused", prog('print("a", "b", sep="\\x00")'),
     ("refuse", "print() of text holding a NUL byte is refused")),
    # A `%` is the escape that decides the WHOLE format-string discipline: it
    # has to reach printf doubled or it starts a conversion specification with
    # no argument behind it.
    ("str_percent", prog('print("100% done")'), ("value",)),
    ("str_percent_escape", prog('print("\\\\x25")'), ("value",)),
    # A RAW literal, where the backslash is TEXT and must survive as one.
    ("str_raw", prog('print(r"a\\nb")'), ("value",)),
    # Non-ASCII, which is already in the source text rather than arriving from
    # an escape.
    ("str_non_ascii", prog('print("h\\u00e9llo")'.replace("\\u00e9", "é")),
     ("value",)),
    ("unicode_escape", prog('print("\\u00e9")'), ("value",)),
    ("str_name", in_main('s = "abc"', 'print(s)'), ("value",)),
    ("str_concat_literals", prog('print("a" "b")'), ("value",)),

    # ── bytes: CPython writes `repr(b)`, never the text ───────────────────
    ("bytes_simple", prog('print(b"ab")'), ("value",)),
    ("bytes_empty", prog('print(b"")'), ("value",)),
    # CPython's quote CHOICE, not a fixed quote: `'` unless the bytes hold `'`
    # and not `"`.
    ("bytes_apostrophe", prog('print(b"a\'b")'), ("value",)),
    ("bytes_double_quote", prog('print(b\'a"b\')'), ("value",)),
    # …and its escapes: the four named ones, with the backslash doubled.
    ("bytes_tab", prog('print(b"a\\tb")'), ("value",)),
    ("bytes_newline", prog('print(b"a\\nb")'), ("value",)),
    ("bytes_backslash", prog('print(b"a\\\\b")'), ("value",)),
    # …and the rest of the byte range: CPython escapes everything outside
    # printable ASCII, and the four named escapes are the only ones it names.
    ("bytes_del", prog('print(b"a\\x7fb")'), ("value",)),
    ("bytes_nul", prog('print(b"a\\x00b")'), ("value",)),
    ("bytes_high", prog('print(b"\\xff")'), ("value",)),
    ("bytes_utf8", prog('print(b"\\xc3\\xa9")'), ("value",)),
    ("bytes_control", prog('print(b"\\a\\b\\f\\v")'), ("value",)),
    ("bytes_backslash_t", prog('print(b"a\\\\tb")'), ("value",)),
    ("bytes_raw", prog('print(rb"a\\nb")'), ("value",)),
    ("bytes_space", prog('print(b" ")'), ("value",)),
    # …and the one `bytes` shape that is refused: a NAME. Its spelling is a
    # constant of the BINDING, which this path does not track, so writing the
    # first binding's bytes would be a plausible wrong answer.
    ("bytes_name_refused", in_main('b = b"ab"', 'print(b)'),
     ("refuse", "print() of a `bytes` value is refused")),
    ("bytes_name_rebound_ok", in_main('b = b"ab"', 'b = "ab"', 'print(b)'),
     ("value",)),

    # ── print's own arguments: `sep`, `end`, and the two that are refused ──
    ("print_two", prog('print("a", "b")'), ("value",)),
    ("print_three", prog('print("a", "b", "c")'), ("value",)),
    ("print_sep", prog('print("a", "b", sep="-")'), ("value",)),
    ("print_sep_empty", prog('print("a", "b", sep="", end="")'), ("value",)),
    ("print_sep_multi", prog('print("a", "b", "c", sep="")'), ("value",)),
    ("print_end", prog('print("a", "b", end="!")'), ("value",)),
    ("print_end_empty", prog('print("a", end="")'), ("value",)),
    ("print_no_args", prog('print()'), ("value",)),
    ("print_sep_only", prog('print(sep="-")'), ("value",)),
    ("print_end_only", prog('print(end="")'), ("value",)),
    ("print_flush", prog('print("a", flush=True)'), ("value",)),
    ("print_flush_false", prog('print("a", flush=False)'), ("value",)),
    ("print_sep_mixed", prog('print(1, 2, sep=",")'), ("value",)),

    # ── containers: the text loop, per syntax and through a name ──────────
    # The loop renders the literal's own brackets and the name's, from the
    # binding's tables, and the element separator is CPython's ", " at every
    # nesting — not the call's own `sep`, which joins this container to its
    # siblings and never enters the brackets.
    ("list_render", prog('print([1, 2])'), ("value",)),
    ("tuple_render", prog('print((1, 2))'), ("value",)),
    ("dict_render", prog('print({1: 2})'), ("value",)),
    ("set_render", prog('print({1, 2})'), ("value",)),
    ("list_name_render", in_main('xs = [1, 2]', 'print(xs)'), ("value",)),
    ("nested_list_render", prog('print([[1], [2]])'), ("value",)),
    ("empty_list_render", prog('print([])'), ("value",)),
    ("empty_dict_render", prog('print({})'), ("value",)),
    ("one_tuple_render", prog('print((5,))'), ("value",)),
    ("bool_list_render", prog('print([True, False])'), ("value",)),
    ("mixed_line_render", prog("print('a', [1, 2], 'b')"), ("value",)),
    ("sep_end_render", prog("print([1, 2], sep='X', end='!')"), ("value",)),
    ("dict_name_render", in_main('m = {2: 7}', 'print(m)'), ("value",)),
    ("compr_name_render", in_main('ys = [1, 2, 3]', 'print([x for x in ys])'),
     ("value",)),
    # And the shapes the loop REFUSES, one row each with its precise reason:
    # an element's class (a string, a float), an element reached through a
    # name, a dict comprehension's pairs, a shape the source does not name,
    # and the bare `list` whose element kind nothing states.
    ("str_elem_refused", prog("print(['a', 'b'])"),
     ("refuse", "its elements hold(s) a string")),
    ("float_elem_refused", prog('print([1.5, 2.5])'),
     ("refuse", "its elements hold(s) a float")),
    ("name_elem_refused", in_main('xs = [1, 2]', 'print([xs, 5])'),
     ("refuse", "reached through a name")),
    ("name_nested_refused", in_main('xs = [[1], [2]]', 'print(xs)'),
     ("refuse", "reached through a name")),
    ("dict_compr_refused", prog('print({i: i for i in [1, 2]})'),
     ("refuse", "its pairs are built in a loop")),
    ("call_result_refused", prog('print(set())'),
     ("refuse", "print() of a CallExpr is refused")),
    ("bare_list_elem_refused", prog('print([x * 10 for x in [1, 2]])'),
     ("refuse", "bare `list`")),
    ("bytearray_name_refused", in_main("b = bytearray(b'ab')", 'print(b)'),
     ("refuse", "bytearray")),
    # The formatting MINI-LANGUAGE: the format spec, `%`, `.format()`, the
    # conversions, `!r`/`!s`/`!a`, and `str()`/`repr()`/`format()` by name.
    # Each is a distinct missing thing and each row names its own.
    # `print` writes an f-string's pieces one after another, so it needs no
    # buffer. A literal's format spec is CPython's own `format`; any other
    # value's is printf's, where the two agree.
    ("fstring_int", prog('print(f"{1}")'), ("value",)),
    ("fstring_literal_specs", prog(
        'print(f"{1:5d}|{-3:^5}|{255:#x}|{1234567:,}|{2.5:8.2f}|{\'ab\':*^6}")'),
     ("value",)),
    ("fstring_conversions", prog('print(f"{1!r} {1!s} {1!a} {\'a\'!r}")'),
     ("value",)),
    ("fstring_kinds", in_main('s = "ab"', 'x = 2.5', 'n = -3', 'b = n < 0',
                              'print(f"{s} {x} {n} {b} {None} {n + 1}")'),
     ("value",)),
    ("fstring_string_specs", in_main(
        's = "ab"', 'print(f"[{s:<5}][{s:>5}][{s:5}][{s:.1}][{s:s}]")'),
     ("value",)),
    ("fstring_int_specs", in_main(
        'n = -3', 'print(f"[{n:<5}][{n:>5}][{n:5}][{n:04d}][{n:+d}][{n: d}]")'),
     ("value",)),
    ("fstring_float_specs", in_main(
        'x = 3.14159', 'print(f"[{x:.2f}][{x:8.3f}][{x:<8.1f}][{x:.3e}]")'),
     ("value",)),
    ("fstring_nested_spec", in_main('v = 7', 'print(f"{v:>{4}}|")'),
     ("value",)),
    ("fstring_beside_other_arguments", in_main(
        'n = 3', 'print("a", f"{n}%", "b", f"x{n}", sep="-", end="!\\n")'),
     ("value",)),
    ("fstring_hex_of_a_signed_refused", in_main('n = -5', 'print(f"{n:x}")'),
     ("refuse", "the value may be negative")),
    ("fstring_centre_refused", in_main('s = "ab"', 'print(f"{s:^6}")'),
     ("refuse", "printf has no `^` alignment")),
    ("fstring_fill_refused", in_main('n = -3', 'print(f"{n:0>5}")'),
     ("refuse", "printf pads with spaces")),
    ("fstring_group_refused", in_main('n = 1234', 'print(f"{n:,}")'),
     ("refuse", "printf does not group digits")),
    ("fstring_repr_of_a_string_refused", in_main('s = "ab"', 'print(f"{s!r}")'),
     ("refuse", "the repr of a string is quoted")),
    # Not an argument of `print`: these printed the text and went on.
    ("fstring_return_refused",
     "def f(n):\n    return f\"n={n}\"\n\n\ndef main():\n    print(f(1))\n\n\n"
     "main()\n",
     ("refuse", "an f-string literal on line 2 is refused")),
    ("percent_refused", prog('print("%d" % 1)'),
     ("refuse", "print() cannot tell whether BinaryOp")),
    ("dot_format_refused", prog('print("{}".format(1))'),
     ("refuse", "print() cannot tell whether CallExpr")),
    ("format_call_refused", prog('print(format(1, "d"))'),
     ("refuse", "format")),
    ("str_call_refused", prog('print(str(1))'),
     ("value",)),
    ("repr_call_refused", prog('print(repr(1))'),
     ("value",)),
    # …and the two `print` keywords whose value must be a literal, which are
    # refused because they are BAKED INTO the format string.
    ("sep_not_a_literal", prog('print("a", "b", sep=1)'),
     ("refuse", "print(sep=...) must be a string literal")),
    ("flush_not_a_literal", prog('print("a", flush=1)'),
     ("refuse", "print(flush=...) must be True or False")),
    ("unknown_kwarg", prog('print("a", end2="x")'),
     ("refuse", "print() has no keyword argument 'end2'")),
    # `file=sys.stdout` — the one value CPython's own most ordinary print uses.
    # The `sys` MODULE is not a value this path can place, which is a module
    # boundary and not a formatting question, so the row names that.
    ("file_sys_stdout", prog('import sys', 'print("a", file=sys.stdout)'),
     ("refuse", "a module is not a value this path can place")),

    # ── `/` of two integers is a float (formal/true_division.py) ──────────
    ("div_literals", prog("print(9 / 2, 8 / 2, 1 / 3, -7 / 2, 0 / 5, 0 / -5)"),
     ("value",)),
    ("div_names", prog("a = 9", "b = 2", "x = a / b", "print(x, a / b * b)",
                       "print(int(x), int(-a / b), x > 4, x == 4.5, 1 < x < 5)",
                       "a /= b", "print(a, f'{a:.3f}')"), ("value",)),
    ("div_params_and_returns",
     "SCALE = 1 / 4\n\n\ndef f(a, b=2):\n    return a / b\n\n\n"
     "def g(n):\n    x = n\n    x = x / 2\n    return x + 1\n\n\n"
     "def outer(n):\n    def inner(k):\n        return k / 2\n"
     "    return inner(n)\n\n\ndef main():\n"
     "    print(f(9), f(8, 4), g(5), outer(3), f(3) * SCALE)\n"
     "    half = lambda n: n / 2\n    print(half(5), 3 if half(4) > 1 else 4)\n"
     "    for v in [i / 2 for i in range(3)]:\n        print(v)\n\n\nmain()\n",
     ("value",)),
    ("div_fields_and_containers",
     "class A:\n    def __init__(self):\n        self.t = 0\n"
     "        self.last = 0.0\n\n    def add(self, v):\n        self.t += v\n"
     "        self.last = v / 3\n\n    def mean(self, n):\n"
     "        return self.t / n\n\n\ndef main():\n    a = A()\n    a.add(3)\n"
     "    a.add(4)\n    print(a.mean(2), a.last)\n"
     '    d = {"a": 1 / 2, "b": 3 / 2}\n    d["a"] += 1\n'
     '    print(d["a"], d["b"])\n    p, q = 1 / 4, 3\n    p, q = q, p / 2\n    print(p, q)\n\n\n'
     "main()\n", ("value",)),
    ("div_mixed_with_floats",
     in_main("n = 9", "print(n / 2.0, 2.5 / n, n + 0.5, 3 * 1.5, 2 - 0.5)",
             "s = 0.0", "while n > 0:", "    s = s + 1 / n", "    n -= 1",
             "print(s, +s)"), ("value",)),
    # Correct rounding where an operand is not a double: dividing the two
    # nearest doubles is wrong in the last place.
    ("div_above_2_53",
     "def f(a, b):\n    print(a / b, b / a, a / -b)\n\n\n"
     "f(9007199254740993, 3)\nf(9223372036854775807, 9007199254740993)\n"
     "f(9223372036854775807, 9223372036854775806)\n"
     "f(1234567890123456789, 987654321)\nf(4611686018427387905, 7)\n"
     "f(-9223372036854775807 - 1, 9007199254740995)\n"
     "f(-9223372036854775807, -9223372036854775807)\n", ("value",)),
    # A float and an integer compare exactly, not after rounding.
    ("div_compared_with_large_ints",
     "def f(a, b):\n    x = a / 1\n"
     "    print(x == b, x != b, x < b, x <= b, x > b, x >= b)\n"
     "    print(b == x, b != x, b < x, b <= x, b > x, b >= x)\n\n\n"
     "f(9007199254740992, 9007199254740993)\n"
     "f(9007199254740992, 9007199254740991)\n"
     "f(9007199254740992, 9007199254740992)\n"
     "f(9223372036854775807, 9223372036854775807)\n"
     "f(-9223372036854775807 - 1, -9223372036854775807 - 1)\n"
     "f(-9223372036854775807 - 1, -9223372036854775807)\nf(3, 4)\n",
     ("value",)),
    ("div_compared_with_inf_and_nan",
     "def f(x, n):\n    print(x == n, x != n, x < n, x >= n, 0.5 < n)\n\n\n"
     "inf = 1e308 * 10.0\nf(inf, 9223372036854775807)\nf(-inf, 5)\n"
     "f(inf - inf, 5)\nf(1e19, 9223372036854775807)\nf(5e-324, 0)\n"
     "f(0.0, 0)\n", ("value",)),
    # A name that is an int on one path and a float on another prints as the one
    # it is, and an int stays exact.
    ("div_called_both_ways",
     "def f(a, b):\n    return a / b\n\n\nprint(f(9, 2), f(9.5, 2))\n",
     ("value",)),
    ("div_accumulated_from_an_int",
     "def f(n):\n    t = 0\n    for i in range(n):\n        t += i / 2\n"
     "    print(t, t == 0, int(t), t or 7)\n\n\nf(0)\nf(4)\n"
     "t = 0\nfor i in range(1, 4):\n    t += i * 4 / 2\nprint(int(t))\n",
     ("value",)),
    ("div_arms_differ",
     "def f(a, b):\n    return a / b if b else 0\n\n\n"
     "print(f(1, 2), f(1, 0), int(f(8, 2)))\n"
     "g = lambda a, b: a / b if b else a\nprint(g(8, 2), g(3, 0))\n",
     ("value",)),
    ("div_int_kept_exact",
     "def f(a, c):\n    if c:\n        return a\n    return a / 2\n\n\n"
     "print(f(9007199254740993, 1), f(-9007199254740993, 1) - 1)\n"
     "print(f(9007199254740993, 1) == 9007199254740992.0, f(5, 0) * 2)\n"
     "print(f(9007199254740993, 1) > f(18014398509481984, 0))\n"
     "print(f(7, 1) // 2, f(7, 0) // 2, f(-7, 0) % 2, f(3, 1) ** 2)\n",
     ("value",)),
    ("div_floor_mod_and_power",
     "def f(a, b):\n    print(a / 2 // b, a / 2 % b, (a / 2) ** 2)\n\n\n"
     "f(9, 2)\nf(-9, 2)\nf(9, -2)\nf(0, -3)\nf(12, 3)\n", ("value",)),
    ("div_or_none",
     "def f(n):\n    if n >= 0:\n        return n / 2\n\n\n"
     "print(f(0) is None, f(-1) is None, f(0) == 0, f(-1) == None)\n"
     "print(f(3), f(-1))\nx = f(0)\nif not x and x is not None:\n"
     "    print('zero', x)\n"
     "def best(xs):\n    m = None\n    for v in xs:\n"
     "        if m is None or v / 2 < m:\n            m = v / 2\n"
     "    return m\n\n\nprint(best([8, 3, 6]), best([]))\n", ("value",)),
    ("div_or_text",
     "def f(n):\n    return n / 2 if n else 'none'\n\n\n"
     "print(f(0), f(3))\nprint(f(0) == 'none', f(3) == 'none')\n",
     ("value",)),
    ("div_mixed_in_a_list",
     "def f(n):\n    xs = [1, n / 2, 3]\n    xs[0] = n\n    t = 0\n"
     "    for x in xs:\n        t += x\n    print(xs, t, 3 in xs, 4 in xs)\n"
     "    print((n / 2, 1, 2), len(xs), xs[2] + 1)\n\n\nf(8)\nf(9)\n",
     ("value",)),
    ("div_mixed_attribute",
     "class S:\n    def __init__(self):\n        self.n = 0\n"
     "        self.t = 0\n    def add(self, x):\n        self.n += 1\n"
     "        self.t += x\n    def mean(self):\n        if self.n == 0:\n"
     "            return 0\n        return self.t / self.n\n\n\n"
     "def run():\n    s = S()\n    print(s.mean())\n    s.add(4)\n"
     "    s.add(9)\n    print(s.mean(), s.n, s.t)\n    s.add(s.mean())\n"
     "    print(s.t)\n\n\nrun()\n", ("value",)),
    ("div_mixed_global",
     "best = 0\ndef f(n):\n    global best\n    if n / 2 > best:\n"
     "        best = n / 2\n\n\nprint(best)\nf(9)\nf(4)\nprint(best)\n",
     ("value",)),
    ("div_as_a_key",
     "def f(n):\n    d = {4: 6, 9: 1}\n    print(d[n / 2], n / 2 in d, n / 3 in d)\n"
     "    d[n / 4] = 8\n    d[4] = 7\n    print(len(d), d[2], d[n / 2])\n"
     "    s = {n / 2, 4, 5}\n    s = s | {n / 8, 1}\n"
     "    print(len(s), 4 in s, 1 in s)\n"
     "    e = {n / 2: 1, 4: 2, n: 3}\n    print(len(e), e[4], e[8.0])\n"
     "    del e[n / 2]\n    print(len(e))\n\n\nf(8)\n", ("value",)),
    ("div_min_max_match_and_print_options",
     "def f(n):\n    x = n / 2\n    print(max(x, 3), min(x, 3), max(n, x, 1))\n"
     "    match x:\n        case 4:\n            print('four')\n"
     "        case _:\n            print('other')\n"
     "    y = n if n > 8 else x\n"
     "    print('a', y, 'b', sep='-', end='!\\n')\n"
     "    print(f'[{y}] {y:.2f} {n}')\n\n\nf(8)\nf(9)\n", ("value",)),
    # What CPython raises for stops the run, and only where it is reached.
    ("div_unreached_type_errors",
     "def f(n):\n    xs = [1, 2, 3]\n    if n > 100:\n"
     "        return xs[n / 2]\n    if n > 50:\n        return n / 2 & 1\n"
     "    return xs[0]\ndef g(n):\n    for i in range(n / 2):\n"
     "        print(i)\n\n\nprint(f(3))\n", ("value",)),
    ("div_beside_a_contract",
     "# requires: n / 2 > 0\ndef f(n: int) -> int:\n    return n\n\n\n"
     "print(f(8))\n", ("value",)),
    ("float_seventeen_digits",
     prog("print(27021597764222976.0, 9999999999999998.0)",
          "print(123456789012345680.0, -12345678901234568.0)"), ("value",)),
    ("div_after_none", in_main("x = None", "x = 3 / 2",
                               "if x is not None:", "    print(x)"),
     ("value",)),
    ("div_captured_and_nested_calls",
     "def f(n):\n    x = n / 2\n    def g():\n        return x + 1\n"
     "    return g()\n\n\ndef rec(n):\n    if n == 0:\n        return 1.0\n"
     "    return rec(n - 1) / 2\n\n\ndef a(n):\n    return rec(n) + 1\n\n\n"
     "def b(n):\n    return a(n) + 1\n\n\ndef c(n):\n    return b(n) + 1\n\n\n"
     "def d(n):\n    t = (c(n) + 1, n)\n    return t\n\n\n"
     "p, q = d(3)\nprint(f(9), p, q)\n", ("value",)),
    ("div_as_an_index", in_main("xs = [1, 2]", "print(xs[2 / 2])"),
     ("stops", "TypeError: a float is the index of a sequence")),
    ("div_of_text",
     'def f(s):\n    return s / 2\n\n\nprint(f("a"))\n',
     ("stops", "`s` is a str")),
    ("div_through_truediv",
     "class P:\n    def __init__(self, x):\n        self.x = x\n\n"
     "    def __truediv__(self, k):\n        return self.x / k\n\n\n"
     "p = P(5)\nprint(p / 3, p / 5)\n", ("value",)),
    # `zip` has no lowering here. Reading the kinds of the pair's two halves
    # did not end, so the build did not get as far as saying so.
    ("div_a_pair_walked_is_refused",
     "def f(xs):\n    for p in zip([1, 2], xs):\n        for v in p:\n"
     "            print(v)\n\n\nf([5 / 2, 1 / 2])\n",
     ("refuse", "`zip(...)` is not lowered")),
]

# ── the rows that PIN what is still wrong ───────────────────────────────────
#
# Everything above is either right or refused with a sentence that says what is
# missing. These are neither, and a conformance table that left them out would
# be reporting the subject without its failures — the failure written down
# nowhere. Each asserts the CURRENT answer, states CPython's beside it, and
# names the bug doc; when the doc's fix lands the row becomes `("value",)` and
# the doc is deleted with it.
DIVERGENT_ROWS = [
    # A TYPE VALUE is a 64-bit tag on this path and `is_number_kind` says a tag
    # prints as a number, DELIBERATELY (`formal/model.py`'s `TYPE_KIND`, and
    # `test_formal_run.py`'s `TYPE_VALUE_NUMBER_CASES` pins the tag). CPython's
    # `<class 'int'>` is a NAME chosen by the tag, which is a table this path
    # does not have — a deliberate divergence pinned here, beside the instance
    # row below it, for the same reason.
    ("type_value", prog('print(int)'),
     ("divergent", "3143511548502526014\n", "<class 'int'>\n")),
    # A class INSTANCE is one word here, and for a one-field struct that word is
    # its only field, so `print(p)` renders the field.
    # CPython's answer carries an ADDRESS, which is a fact about the allocator —
    # `judge` masks both sides rather than pinning one machine's heap.
    ("instance", prog('class P:', '    def __init__(self):',
                      '        self.x = 1', 'p = P()', 'print(p)'),
     ("divergent", "1\n", "<__main__.P object at 0x__addr__>\n")),
    # A `bytes` NAME is a REFUSAL and not a row of its own, so it is with the
    # other refusals: `b = b"ab"; print(b)` printed `ab` before this file's
    # subject was fixed, and CPython prints `b'ab'`. The spelling is a constant
    # of the LITERAL and this path does not track which literal a name was last
    # bound to, so it says so rather than writing the first binding's bytes.
]

# ── the shared readers, with no build at all ────────────────────────────────
#
# Four checks on `formal/model.py`'s own predicates, and they are here for the
# reason `test_formal_value_model.py` measures in its 19 cases: the RULES are
# what both backends read, so a row that pins a rule costs no image and catches
# a change to the table itself rather than to one lowering of it. Each answer is
# CPython's own, computed here.
UNIT_CHECKS = []


def unit(name, got, want):
    UNIT_CHECKS.append((name, got, want))


def _unit_checks():
    """Fill `UNIT_CHECKS` — split out so the table above stays readable."""
    import fire_compiler as F                                    # noqa: E402
    from formal import model as M                                # noqa: E402

    def lit(text, **kw):
        return F.Parser(F.py_tokenize("print(%s)" % text)).parse_module()[0] \
            .value.args[0]

    # CPython's own `repr` of each `bytes`, which is what `bytes_repr_body` has
    # to reproduce — computed here rather than written down. `repr(b)` is the
    # `b` PREFIX and then the quoted body, so the body is everything after it:
    # `[1:]`, which keeps the quotes the function is asked to choose.
    #
    # Every spelling is here, including the three that pin the reader: the value
    # is `lit.value` and NOT `decoded_literal(lit)` (`b"a\\tb"` would decode a
    # second time to a TAB), it is one character per BYTE (`b"\xff"` is U+00FF),
    # and a raw literal is already undecoded (`rb"a\nb"` holds the backslashes).
    for text, value in [("b\"ab\"", b"ab"), ("b\"a'b\"", b"a'b"),
                         ("b'a\"b'", b'a"b'), ("b\"a\\tb\"", b"a\tb"),
                         ("b\"a\\nb\"", b"a\nb"), ("b\"\"", b""),
                         ("rb\"a\\nb\"", b"a\\nb"),
                         ("b\"a\\\\tb\"", b"a\\tb"),
                         ("b\"a\\x00b\"", b"a\x00b"),
                         ("b\"\\x7f\"", b"\x7f"), ("b\"\\xff\"", b"\xff"),
                         ("b\"\\xc3\\xa9\"", b"\xc3\xa9"),
                         ("b\"\\a\\b\\f\\v\"", b"\a\b\f\v"),
                         ("b\" \"", b" ")]:
        got = M.bytes_repr_body(lit(text).value)
        unit("bytes_repr_body(%s)" % text, got, repr(value)[1:])
    # The two texts a bool prints as, from CPython.
    for text, value in [("True", True), ("False", False)]:
        unit("print_constant_text(%s)" % text,
             M.print_constant_text(lit(text)), str(value))
    unit("print_constant_text(None)", M.print_constant_text(lit("None")),
         "None")
    unit("print_constant_text(1)", M.print_constant_text(lit("1")), None)

    # Which shapes are bools whatever any declaration says, and which are not:
    # the second list is the half that matters, because an `and`/`or` yields
    # one of its OPERANDS and an arithmetic result is a number.
    for text, want in [("True", True), ("False", True),
                       ("1 < 2", True), ("1 is None", True),
                       ("2 in [1]", True), ("not 1", True)]:
        unit("bool_valued_shape(%s)" % text,
             M.bool_valued_shape(lit(text)), want)
    for text in ["1 + 1", "1 & 1", "[1, 2]", "'a'"]:
        unit("bool_valued_shape(%s) is not" % text,
             M.bool_valued_shape(lit(text)), False)


# ── the runner ──────────────────────────────────────────────────────────────

RESULTS = []


def check(ok, what, detail=""):
    RESULTS.append((bool(ok), what))
    if not ok:
        print("FAIL  %s" % what + ((": " + detail) if detail else ""),
              flush=True)
    return bool(ok)


#: The names CPython has to be able to RESOLVE for a row's source, and nothing
#: else. A `def`'s parameter and return annotations are evaluated when the `def`
#: runs (PEP 3107), so `def flag() -> Bool:` is a `NameError` under CPython
#: while the formal path reads `Bool` as a type declaration and is right about
#: it — and a LOCAL annotated assignment is not evaluated at all (PEP 526),
#: which is why `a: Int8 = 127` needs nothing here.
#:
#: Defining them changes no printed value: they are classes nothing constructs
#: and nothing prints, and a row that printed one of them would be testing the
#: annotation rather than the rendering. The image is built from the row's
#: source ALONE, so this text reaches CPython and not the backends — which is
#: the right way round, because it is CPython that needs the help.
ORACLE_PREAMBLE = "\n".join(
    "class %s: pass" % n for n in
    ("Bool", "Int", "Int8", "Int16", "Int32", "Int64",
     "UInt8", "UInt16", "UInt32", "UInt64", "Float64", "String", "DType")) + "\n"


def cpython(source):
    """Run `source` under this interpreter. Returns (rc, stdout)."""
    with tempfile.TemporaryDirectory(dir=os.path.join(HERE, "build")) as td:
        path = os.path.join(td, "oracle.py")
        with open(path, "w") as f:
            f.write(ORACLE_PREAMBLE)
            f.write(source)
        r = run_captured([sys.executable, path])
    return r.returncode, r.stdout


def build_run(tmpdir, name, source, backend, first=False):
    """Build `source` for `backend` and RUN the image. Returns (rc, out, err).
    `first` takes `formal/first_build.py` alone."""
    src = os.path.join(tmpdir, "%s_%s.py" % (name, backend))
    out = os.path.join(tmpdir, "%s_%s.bin" % (name, backend))
    with open(src, "w") as f:
        f.write(source)
    argv = [sys.executable, FIRE, "build", "--formal", "--no-prove",
            "--backend=%s" % backend, "-o", out, src]
    if first:
        argv = [sys.executable, "-m", "formal.first_build", backend, out, src]
    r = subprocess.run(argv, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT, cwd=HERE)
    if r.returncode != 0:
        return ("BUILD-FAIL", (r.stderr or r.stdout), r.returncode)
    run = run_captured([out])
    return ("RAN", run.stdout, run.returncode, run.stderr.strip())


def judge(row_name, backend, res, want, oracle=None):
    """One (row, backend) verdict. Returns True when it is what the row wants."""
    tag = "[%s] %s" % (backend, row_name)
    kind = res[0]
    if kind == "BUILD-FAIL":
        text = res[1]
        if want[0] != "refuse":
            return check(False, tag + " builds", text.strip()[-300:])
        return check(want[1] in text, tag + " refuses naming %r" % want[1],
                     text.strip()[-300:])
    _, out, rc, err = res
    if want[0] == "refuse":
        return check(False, tag + " is refused, not answered",
                     "it printed %r and exited %d" % (out, rc))
    if want[0] == "stops":
        return check(rc == 1 and out == "" and want[1] in err,
                     tag + " stops naming %r" % want[1],
                     "exit %d, printed %r, stderr %r" % (rc, out, err))
    if rc != 0:
        return check(False, tag + " exits 0", "exit %d, stderr %r" % (rc, err))
    if want[0] == "value":
        want_text = oracle[1]
        return check(out == want_text, tag + " prints %r" % want_text,
                     "printed %r" % out)
    here, cpython_text = want[1], want[2]
    # Both texts, and the TABLE'S CPython answer first: a row whose "correct"
    # answer has gone stale must fail as a stale oracle rather than as a wrong
    # image, or the fix that makes the image right also silently rewrites the
    # claim about CPython.
    #
    # An OBJECT ADDRESS is masked on both sides (`ADDRESS_RE`): CPython writes
    # one for an instance and it is a fact about the allocator, not about the
    # program, so a row that pinned it literally could only ever pass on the
    # machine that wrote it. `here` is never masked — it is what THIS path
    # prints, and it is not an address.
    def mask(t):
        return ADDRESS_RE.sub("0x__addr__", t)
    if mask(oracle[1]) != mask(cpython_text):
        return check(False, tag + " the CPython answer in the table",
                     "this process printed %r, the table says %r"
                     % (oracle[1], cpython_text))
    return check(out == here,
                 tag + " prints the pinned %r (CPython: %r)"
                 % (here, cpython_text), "printed %r" % out)


def run_table(tmpdir, rows, want_index):
    for row in rows:
        name, source = row[0], row[1]
        want = row[2] if want_index == 2 else row[3]
        oracle = cpython(source)
        if want[0] not in ("refuse", "stops") and oracle[0] != 0:
            check(False, "[oracle] %s runs under CPython" % name,
                  "exit %d" % oracle[0])
            continue
        for backend in BACKENDS:
            res = build_run(tmpdir, name, source, backend)
            if want[0] in ("refuse", "stops") and res[0] == "RAN" \
                    and (res[2], res[1]) == oracle:
                # Answered as CPython does, by the second build. What the first
                # one says is still what a `.mojo` file or a proof build gets.
                res = build_run(tmpdir, name, source, backend, first=True)
            judge(name, backend, res, want, oracle)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("-k", dest="substring", default=None,
                    help="run only the rows whose name contains this")
    ap.add_argument("-m", "--models-only", action="store_true",
                    help="run only the no-build checks on formal/model.py")
    args = ap.parse_args()

    _unit_checks()
    if not args.models_only:
        rows = [r for r in ROWS if not args.substring or args.substring in r[0]]
        if not args.substring:
            rows += list(DIVERGENT_ROWS)
        else:
            rows += [r for r in DIVERGENT_ROWS if args.substring in r[0]]
        # Under `build/` rather than the system temp: the images are ~100 KB
        # each and a few hundred of them land in one directory, and `build/` is
        # the tree's own scratch (and already git-ignored), so a run leaves
        # nothing anywhere else.
        with tempfile.TemporaryDirectory(dir=os.path.join(HERE, "build")) as td:
            run_table(td, rows, 2)

    for name, got, want in UNIT_CHECKS:
        if args.substring and args.substring not in name:
            continue
        check(got == want, "model: " + name, "got %r, CPython says %r"
              % (got, want))

    npass = sum(1 for ok, _ in RESULTS if ok)
    nfail = len(RESULTS) - npass
    print("\n%d/%d checks passed%s"
          % (npass, len(RESULTS),
             " (models only)" if args.models_only else ""))
    if args.verbose:
        for ok, what in RESULTS:
            print("  %s  %s" % ("PASS" if ok else "FAIL", what))
    sys.exit(1 if nfail else 0)


def every_run_is_cpu_bounded():
    """No child run in this file may be bounded by a wall `timeout=` keyword.

    A wall budget reads a loaded machine as a compile bug (2026-12-09), so every
    run goes through `exec_budget.run_captured`, which bounds it by CPU time. A
    compile keeps its wall budget (`BUILD_TIMEOUT`), which is exempt. Reads this
    file's own AST, so it cannot drift from the call sites it pins.
    """
    wall = wall_run_lines(__file__)
    if wall:
        print(f"FAIL  every_run_is_cpu_bounded: wall-clock timeout= at line(s) "
              f"{wall}; route the run through exec_budget.run_captured")
        return False
    return True


if __name__ == "__main__":
    if not every_run_is_cpu_bounded():
        sys.exit(1)
    main()