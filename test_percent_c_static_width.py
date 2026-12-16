"""Regression tests for `%c`: widths are applied, and non-ASCII code points
render as UTF-8 with code-point padding (CPython parity).

`"%5c" % 72` must print `    H` (CPython does). A static width lives in the
spec text rather than in `width_ints` (the `*`/`.*` operands), and the old
`%c` arm of `emit_resolve._format_percent_spec` dropped it on both the str and
int paths. A later fix routed every non-bare `%c` through C `sprintf`, which
handled ASCII widths but wrote ONE byte for an int operand and padded by byte
rather than code point: `"%c" % 233` was raw E9 instead of C3 A9 and
`"%5c" % 233` was padded against a one-byte body, and out-of-range/float
operands silently printed a truncated byte instead of raising.

The arm now lowers every str-formatting `%c` to the runtime helpers
(`mojo_percent_c_word` for an int/word operand, `mojo_percent_c_str` for a
statically-typed str), which encode UTF-8, pad by code point, and raise
CPython's OverflowError/TypeError. Bytes `%`-formatting has its own
byte-oriented helpers (`mojo_percent_c_bytes` for a statically-typed bytes
operand, `mojo_percent_c_bytes_word` for an int/word): `b"%c" % 233` is raw
E9, `b"%c" % b"\\xe9"` is that operand's one byte (not the low byte of its
pointer), an out-of-range int raises OverflowError, and a str or a
multi-byte bytes operand raises TypeError.

Built on `gimple_codegen.compile_to_gimple(src)` for the shape assertions and
on compiled-vs-CPython byte comparisons for the runtime checks.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gimple_codegen import compile_to_gimple
from test_repr_frees_fresh_operand import _lines


def _compile(src):
    return compile_to_gimple(src, do_imports=False)


def _call_specs(lines, fname):
    """The C spec string of every `fname (<spec>, ...)` call.

    The spec is a `static char * _slit_N = "...";` literal copied into a
    temp (`_t1 = _slit_N;`) before the call, so resolve both hops."""
    literals = {}
    alias = {}
    lit_pat = re.compile(r'static char \* (\w+) = "([^"]*)";')
    assign_pat = re.compile(r'\s*(\w+) = (\w+);')
    call_pat = re.compile(r'\b%s \((\w+),' % re.escape(fname))
    calls = []
    for line in lines:
        m = lit_pat.search(line)
        if m:
            literals[m.group(1)] = m.group(2)
            continue
        m = assign_pat.match(line)
        if m:
            alias[m.group(1)] = m.group(2)
        m = call_pat.search(line)
        if m:
            calls.append(m.group(1))
    out = []
    for name in calls:
        seen = 0
        while name in alias and seen < 8:
            name = alias[name]
            seen += 1
        out.append(literals.get(name, name))
    return out


def test_static_width_int_code_renders_through_percent_c_word():
    # `%5c` on an int code reaches the runtime helper with the width in the
    # spec, not sprintf or the byte-level char table.
    lines = _lines(_compile(
        'def f(n: int) -> str:\n'
        '    return "%5c" % n\n'))
    fmts = _call_specs(lines, "mojo_percent_c_word")
    assert "%5c" in fmts, "\n".join(lines)
    assert not any("mojo_char_to_str" in line for line in lines), "\n".join(lines)
    assert not any("sprintf (" in line for line in lines), "\n".join(lines)


def test_static_width_str_operand_renders_through_percent_c_str():
    # `%5c` on a one-character str: the operand is a statically-typed char*,
    # so it takes the _str entry point with the same spec.
    lines = _lines(_compile(
        'def f(s: str) -> str:\n'
        '    return "%5c" % s\n'))
    fmts = _call_specs(lines, "mojo_percent_c_str")
    assert "%5c" in fmts, "\n".join(lines)
    assert not any("sprintf (" in line for line in lines), "\n".join(lines)


def test_bare_percent_c_renders_through_percent_c_word():
    # The bare form also goes through the UTF-8 runtime helper (the old
    # char_to_str table was the non-ASCII truncation), with no sprintf.
    lines = _lines(_compile(
        'def f(n: int) -> str:\n'
        '    return "%c" % n\n'))
    assert "%c" in _call_specs(lines, "mojo_percent_c_word"), "\n".join(lines)
    assert not any("mojo_char_to_str" in line for line in lines), "\n".join(lines)
    assert not any("sprintf (" in line for line in lines), "\n".join(lines)


def test_runtime_static_width_percent_c_matches_cpython():
    # CPython: "%5c" % 72 -> "    H"; "%5c" % "i" -> "    i". Lengths are 5,
    # and a 1000-iteration loop checks the render is stable as well as right.
    from test_gimple import program_stdout_linked
    src = ('def main():\n'
           '    total = 0\n'
           '    for i in range(1000):\n'
           '        total = total + len("%5c" % 72) + len("%5c" % "i")\n'
           '    print(total)\n'
           '    print("[%5c]" % 72)\n'
           '    print("[%5c]" % "i")\n')
    stdout, _c_src, error = program_stdout_linked(src)
    assert not error, error
    assert stdout.splitlines() == [str(1000 * 10), "[    H]", "[    i]"], stdout


# ---------------------------------------------------------------------------
# Non-ASCII `%c`: the conversion is a Unicode CODE POINT rendered as UTF-8 and
# padded by code point, matching CPython. Before the fix the bare `%c` called
# `mojo_char_to_str((char)n)` and every width/prefixed form went through C
# `sprintf("%c")`, so 233 came out as the raw byte E9 and 0x1f600 came out
# empty.
# ---------------------------------------------------------------------------

def _cpython_stdout_bytes(src):
    import tempfile
    from exec_budget import run_captured
    with tempfile.TemporaryDirectory(prefix="pct_c_py_") as d:
        path = os.path.join(d, "prog.py")
        with open(path, "w") as f:
            f.write(src + "\nmain()\n")
        res = run_captured([sys.executable, "-I", path], text=False)
        assert res.returncode == 0, res.stderr
        return res.stdout


def _gimple_stdout_bytes(src):
    from exec_budget import run_captured
    from test_gimple_runner import compile_mojo_to_gimple_exe
    exe = compile_mojo_to_gimple_exe(src + "\nmain()\n", filename="prog.py")
    try:
        res = run_captured([exe], text=False)
        assert res.returncode == 0, (res.returncode, res.stdout, res.stderr)
        return res.stdout
    finally:
        try:
            os.unlink(exe)
        except OSError:
            pass


_PERCENT_C_NON_ASCII_SRC = """\
def main():
    print("[%c]" % 233)
    print("x=%c" % 233)
    print("[%5c]" % 233)
    print("[%-5c]" % 233)
    print("[%*c]" % (5, 233))
    print("%c-%c" % (72, 233))
    print(ord("%c" % 233))
    print(len("%c" % 233))
    print("%c" % 0x1f600)
    print("%c" % "é")
    print("[%5c]" % "é")
    print("5.2:[%5.2c]" % 233)
    print("%(x)c" % {"x": 233})
    print("[%(x)5c]" % {"x": 233})
    print("%(x)c" % {"x": "é"})
"""


def test_percent_c_non_ascii_matches_cpython_bytes():
    want = _cpython_stdout_bytes(_PERCENT_C_NON_ASCII_SRC)
    got = _gimple_stdout_bytes(_PERCENT_C_NON_ASCII_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


_PERCENT_C_ERRORS_SRC = """\
def main():
    try:
        "%c" % -1
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        "%c" % 0x110000
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        "%c" % (2 ** 100)
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        "%c" % 233.5
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        "%c" % "ab"
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        "%(x)c" % {"x": -1}
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        "%(x)c" % {"x": 233.5}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        "%(x)c" % {"x": "ab"}
    except TypeError as e:
        print("TypeError: " + str(e))
"""


def test_percent_c_error_contract_matches_cpython():
    want = _cpython_stdout_bytes(_PERCENT_C_ERRORS_SRC)
    got = _gimple_stdout_bytes(_PERCENT_C_ERRORS_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


_BYTES_PERCENT_C_SRC = """\
def main():
    print(b"[%5c]" % 65)
    print(b"%c" % 233 == b"\\xe9")
    print(b"%c" % b"\\xe9")
    print(b"[%5c]" % b"a")
    print(b"[%-5c]" % b"a")
    print(b"%c%c" % (65, b"b"))
    print(b"%c" % True)
    print(len(b"%c" % 0))
    print(b"[%c]" % 0)
    print(b"[%-5c]" % 0)
    print(b"%5c" % 0)
    print(b"%c" % b"\\x00" == b"\\x00")
    print(b"%5.2c" % 65)
    print(b"%*c" % (5, 65))
    print(b"%*c" % (5, b"a"))
    print(b"%-*c" % (5, b"a"))
    print(b"%*c" % (-5, 65))
"""


def test_bytes_percent_c_keeps_single_byte_semantics():
    # The str helper must not change bytes `%`-formatting's raw-byte `%c`.
    want = _cpython_stdout_bytes(_BYTES_PERCENT_C_SRC)
    got = _gimple_stdout_bytes(_BYTES_PERCENT_C_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


def test_bytes_percent_c_bytes_operand_renders_through_percent_c_bytes():
    # A statically-typed bytes operand is a `MojoBytes *`: it must reach the
    # byte-oriented runtime helper (which reads its one byte), never the int
    # pointer cast + `mojo_char_to_str` that printed the address low byte.
    lines = _lines(_compile(
        'def f(x: bytes) -> bytes:\n'
        '    return b"[%5c]" % x\n'))
    assert "%5c" in _call_specs(lines, "mojo_percent_c_bytes"), "\n".join(lines)
    assert not any("mojo_char_to_str" in line for line in lines), "\n".join(lines)
    assert not any("sprintf (" in line for line in lines), "\n".join(lines)


def test_bytes_percent_c_int_operand_renders_through_percent_c_bytes_word():
    lines = _lines(_compile(
        'def f(n: int) -> bytes:\n'
        '    return b"%c" % n\n'))
    assert "%c" in _call_specs(lines, "mojo_percent_c_bytes_word"), "\n".join(lines)
    assert not any("mojo_char_to_str" in line for line in lines), "\n".join(lines)
    assert not any("sprintf (" in line for line in lines), "\n".join(lines)


_BYTES_PERCENT_C_ERRORS_SRC = """\
def _show_str(s: str):
    return b"%c" % s


def main():
    try:
        b"%c" % 256
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        b"%c" % -1
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        b"%c" % (2 ** 100)
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        b"%c" % b"ab"
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%c" % b""
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%c" % "a"
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        _show_str("a")
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%c" % 233.5
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%c" % None
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%c" % [65]
    except TypeError as e:
        print("TypeError: " + str(e))
"""


def test_bytes_percent_c_error_contract_matches_cpython():
    want = _cpython_stdout_bytes(_BYTES_PERCENT_C_ERRORS_SRC)
    got = _gimple_stdout_bytes(_BYTES_PERCENT_C_ERRORS_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


_BYTES_PERCENT_C_DYN_SRC = """\
def show(x):
    try:
        print(b"[%c]" % x)
    except OverflowError as e:
        print("OverflowError: " + str(e))
    except TypeError as e:
        print("TypeError: " + str(e))


def main():
    show(65)
    show(b"a")
    show(b"ab")
    show("a")
    show(256)
    show(1.5)
    show(None)
    show([65])
    print(b"%c" % bytearray(b"a"))
    try:
        b"%c" % bytearray(b"ab")
    except TypeError as e:
        print("TypeError: " + str(e))
"""


def test_bytes_percent_c_dyn_word_and_bytearray_match_cpython():
    # An unannotated parameter travels as a tagged word: the word helper
    # must dispatch on its runtime kind (bytes/str/float/None/list), and a
    # bytearray operand is accepted for exactly one byte (and names
    # "bytearray", not "bytes", in the length error).
    want = _cpython_stdout_bytes(_BYTES_PERCENT_C_DYN_SRC)
    got = _gimple_stdout_bytes(_BYTES_PERCENT_C_DYN_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


# ---------------------------------------------------------------------------
# Dict-keyed BYTES templates: `b"%(x)s" % {b"x": b"a"}`. `_lower_percent`
# used to dispatch a dict RHS to the STR runtime formatter
# (`mojo_str_format_dict`, returning `char *`) before the bytes-literal
# branch, so every consumer read the char* result as a `MojoBytes *` and
# printed pointer garbage (bugs/CODEGEN_bytes_percent_dict_template_garbage).
# The bytes spelling now has its own runtime formatter
# (`mojo_bytes_format_dict`): bytes-key lookup in the bytes key domain,
# length-aware `%s` splicing, the bytes `%c` contract, and CPython's
# keyed error messages (`format argument b'x': ...`).
# ---------------------------------------------------------------------------

_BYTES_PERCENT_DICT_SRC = """\
def main():
    print(b"%(x)c" % {b"x": b"a"})
    print(b"%(x)c" % {b"x": 65})
    print(b"%(x)s" % {b"x": b"a"})
    print(b"%(x)d" % {b"x": 65})
    print(b"[%(x)5c]" % {b"x": 65})
    print(b"%(x)5s" % {b"x": b"a"})
    print(b"%(x)-5s" % {b"x": b"a"})
    print(b"%(x).2s" % {b"x": b"abcd"})
    print(b"%(x)r" % {b"x": b"a"})
    print(b"%(x)r" % {b"x": "a"})
    print(b"%(x)s" % {b"x": b"a\\x00b"})
    print(b"%%%(x)s" % {b"x": b"a"})
    print(b"%(x)x" % {b"x": 255})
    print(b"%(x)f" % {b"x": 1.5})
    print(b"%(x).1f" % {b"x": 65})
    print(b"%(x)r" % {b"x": 1.5})
    print(b"%(x)r" % {b"x": True})
    print(b"%(x)r" % {b"x": None})
    print(b"%(x)r" % {b"x": b"a'b"})
    print(b"%(x)r" % {b"x": b'a"b'})
    print(b"%(x)d" % {b"x": True})
    print(b"%(x)s" % {b"x": bytearray(b"ab")})
    print(b"%(x)c" % {b"x": bytearray(b"a")})
    d = {b"x": b"a", b"n": 65}
    print(b"%(x)s-%(n)d" % d)
    tmpl = b"%(x)s"
    print(tmpl % {b"x": b"a"})
    print(b"%r" % {b"x": 1})
    try:
        b"%(y)s" % {b"x": b"a"}
    except KeyError as e:
        print("KeyError: " + str(e))
    try:
        b"%(x)s" % {"x": b"a"}
    except KeyError as e:
        print("KeyError: " + str(e))
    try:
        b"%(x)s" % dict(x=b"a")
    except KeyError as e:
        print("KeyError: " + str(e))
"""


def test_bytes_percent_dict_template_matches_cpython():
    want = _cpython_stdout_bytes(_BYTES_PERCENT_DICT_SRC)
    got = _gimple_stdout_bytes(_BYTES_PERCENT_DICT_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


_BYTES_PERCENT_DICT_ERRORS_SRC = """\
def main():
    try:
        b"%(x)c" % {b"x": b"ab"}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)c" % {b"x": 256}
    except OverflowError as e:
        print("OverflowError: " + str(e))
    try:
        b"%(x)c" % {b"x": "a"}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)c" % {b"x": 1.5}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)s" % {b"x": "a"}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)s" % {b"x": 65}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)s" % {b"x": None}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)d" % {b"x": b"a"}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)d" % {b"x": "a"}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)x" % {b"x": 1.5}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)e" % {b"x": b"a"}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%s" % {b"x": 1}
    except TypeError as e:
        print("TypeError: " + str(e))
    try:
        b"%(x)s %r" % {b"x": b"a"}
    except ValueError as e:
        print("ValueError: " + str(e))
"""


def test_bytes_percent_dict_error_contract_matches_cpython():
    want = _cpython_stdout_bytes(_BYTES_PERCENT_DICT_ERRORS_SRC)
    got = _gimple_stdout_bytes(_BYTES_PERCENT_DICT_ERRORS_SRC)
    assert got == want, f"compiled {got!r} != CPython {want!r}"


def test_bytes_percent_dict_does_not_route_through_str_formatter():
    # The shape assertion behind the garbage: a bytes template with a dict
    # RHS must reach the bytes formatter, never `mojo_str_format_dict`
    # (whose char* result every bytes consumer misreads), and the str
    # spelling must keep reaching the str one.
    lines = _lines(_compile(
        'def f() -> bytes:\n'
        '    return b"%(x)s" % {b"x": b"a"}\n'))
    assert any("mojo_bytes_format_dict" in line for line in lines), "\n".join(lines)
    assert not any("mojo_str_format_dict" in line for line in lines), "\n".join(lines)
    lines = _lines(_compile(
        'def f() -> str:\n'
        '    return "%(x)s" % {"x": "a"}\n'))
    assert any("mojo_str_format_dict" in line for line in lines), "\n".join(lines)
    assert not any("mojo_bytes_format_dict" in line for line in lines), "\n".join(lines)
