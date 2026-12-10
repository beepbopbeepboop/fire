#!/usr/bin/env python3
"""`str(KeyError)` on the compiled path is CPython's `repr(key)`.

CPython's `KeyError.__str__` is the repr of the missing key, so a str key is
quoted: `str(e)` for `d["x"]` is `'x'`. The runtime's `mojo_raise_key_error`
stored the BARE key text, so the compiled binary printed `x`. Every str-domain
raise site (subscript, `del d[k]`, `set.remove(k)`, `%`-formatting by name)
went through it without quoting.

The runtime's one-domain dict model cannot tell an int key from a str key by
its text alone, so the provenance is taken from the text's block:
`_key_is_int_text` is true only for the pool block the codegen's int-to-key
conversion (`mojo_int_str_transient`) produced. An int key therefore keeps its
bare spelling (`KeyError: 5`), and every other key text is a str key and is
quoted. Both halves are pinned here, against CPython, on the same text.

The other key DOMAINS raise through their own spelling, and each has its own
cases here: a bytes key is `repr(key)` (`b'y'`), a struct set element is the
repr of the value asked for, and a word-keyed set element (an untyped
parameter) is quoted or bare by its text. `del d[b'k']` on a PRESENT bytes key
must delete it, not miss.

Each program prints `str(e)` for one miss; stdout and exit status must equal
CPython's. Run:  python3 test_dict_keyerror_message.py
"""
import sys
import tempfile
import os

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_dict_tuple_key import _p, _run_value_case  # noqa: E402


CASES = [
    # The doc's own repro: a str subscript miss. CPython: `KeyError: 'y'`.
    ("subscript-str-miss", _p(
        "def main() raises:",
        "    var d = {}",
        '    d["x"] = 1',
        "    try:",
        '        print(d["y"])',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # An int key keeps its bare spelling: CPython `KeyError: 7`.
    ("subscript-int-miss", _p(
        "def main() raises:",
        "    var d = {}",
        "    d[1] = 2",
        "    try:",
        "        print(d[7])",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # `del d[k]` on a missing str key is the same CPython KeyError.
    ("del-str-miss", _p(
        "def main() raises:",
        "    var d = {}",
        '    d["x"] = 1',
        "    try:",
        '        del d["z"]',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A key containing a quote: CPython picks double quotes, `"it's"`.
    ("subscript-quote-miss", _p(
        "def main() raises:",
        "    var d = {}",
        '    d["x"] = 1',
        "    try:",
        "        print(d[\"it's\"])",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # `set.remove` of a missing str element: CPython `KeyError: 'b'`.
    ("set-remove-str-miss", _p(
        "def main() raises:",
        '    var s = {"a"}',
        "    try:",
        '        s.remove("b")',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # `set.remove` of a missing struct element: CPython names the VALUE asked
    # for, its repr `Pair(x=2, y='b')`. It used to name the type, `Pair`.
    ("set-remove-struct-miss", _p(
        "from dataclasses import dataclass",
        "",
        "@dataclass(frozen=True)",
        "class Pair:",
        "    x: int",
        "    y: str",
        "",
        "def main() -> None:",
        "    s = {Pair(1, 'a')}",
        "    try:",
        "        s.remove(Pair(2, 'b'))",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # `set.remove` through an UNTYPED parameter: the element is a word, and
    # only its text says whether it is a str (quoted, CPython `KeyError: 'b'`)
    # or an int (bare, CPython `KeyError: 2`). The str case printed `b`.
    ("set-remove-word-str-miss", _p(
        "def rm(s, x):",
        "    s.remove(x)",
        "",
        "def main() raises:",
        '    var s = {"a"}',
        '    var t = ["b", 2]',
        "    try:",
        "        rm(s, t[0])",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    ("set-remove-word-int-miss", _p(
        "def rm(s, x):",
        "    s.remove(x)",
        "",
        "def main() raises:",
        "    var s = {1}",
        '    var t = ["b", 2]',
        "    try:",
        "        rm(s, t[1])",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A bytes key is its own domain, so its miss is `repr(key)`: CPython
    # `KeyError: b'y'`. It used to print the bare text `y`.
    ("subscript-bytes-miss", _p(
        "def main() raises:",
        "    var d = {}",
        '    d[b"x"] = 1',
        "    try:",
        '        print(d[b"y"])',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # `del d[b'y']` on a missing bytes key: CPython `KeyError: b'y'`. It used
    # to print `"b'y'"` (the repr spelled as text, then quoted as a str key).
    ("del-bytes-miss", _p(
        "def main() raises:",
        "    var d = {}",
        '    d[b"x"] = 1',
        "    try:",
        '        del d[b"y"]',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # `del d[b'x']` on a PRESENT bytes key must delete it. It used to raise
    # KeyError: the deletion probed the str domain, which never holds it.
    ("del-bytes-hit", _p(
        "def main() raises:",
        "    var d = {}",
        '    d[b"x"] = 1',
        '    d[b"z"] = 2',
        '    del d[b"x"]',
        '    print(len(d), d[b"z"])',
        "")),
]


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="kerr-msg-", dir=HERE)
    passed = failed = 0
    try:
        for name, src in CASES:
            ok, note = _run_value_case(name, src, tmp)
            passed += ok
            failed += not ok
            print("%-6s %-24s %s" % ("PASS" if ok else "FAIL", name, note))
    finally:
        for f in os.listdir(tmp):
            os.unlink(os.path.join(tmp, f))
        os.rmdir(tmp)
    print("PASS=%d FAIL=%d of %d" % (passed, failed, len(CASES)))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
