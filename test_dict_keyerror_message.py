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
