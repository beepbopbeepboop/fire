#!/usr/bin/env python3
"""A no-default `.pop` on a KNOWN- or MIXED-domain dict raises KeyError on a miss.

CPython's `d.pop(k)` without a default is an ERROR on a miss, not the domain's
absent value. The compiled path padded the domain's own zero in as the default
(`mojo_dict_pop_int(d, k, 0)` and friends), so a miss answered a plausible
value with exit 0 where CPython raised -- and a `try`/`except KeyError` never
fired (the no-default pop miss bug, doc deleted with the fix). The unknown
domain took the raising boxed path first; this is the known- and mixed-domain
half.

The fix keeps the hit answer EXACTLY as it was -- the typed spellings answer
the same raw slot word (`mojo_dict_pop_<kind>_raise`), the mixed dict the same
boxed word (`mojo_dict_pop_boxed_raise`) -- and only the miss differs: it
raises the real catchable KeyError the subscript and `del` families raise.
Each case below therefore pins BOTH halves against CPython: the hit row
(unchanged) and the caught miss row (the raise, with `str(e)` CPython's
`repr(key)`).

Run:  python3 test_dict_pop_no_default_miss_raises.py
"""
import sys
import tempfile
import os

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from test_dict_tuple_key import _p, _run_value_case  # noqa: E402


CASES = [
    # The doc's own known-domain repro: a str-keyed int dict. CPython prints
    # `0` for the hit, then raises `KeyError: 'z'` on the miss.
    ("known-int-strkey", _p(
        "def main() raises:",
        "    var d = {\"a\": 0}",
        '    print(d.pop("a"))',
        "    try:",
        '        print(d.pop("z"))',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A str-valued dict: the hit still answers the stored string (the typed
    # `_str` spelling, unchanged), the miss raises.
    ("known-str-strkey", _p(
        "def main() raises:",
        "    var d = {\"a\": \"x\"}",
        '    print(d.pop("a"))',
        "    try:",
        '        print(d.pop("z"))',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A double-valued dict: the hit still answers a C double (1.5, not a box
    # and not a pointer decimal), the miss raises.
    ("known-double", _p(
        "def main() raises:",
        "    var d = {\"a\": 1.5}",
        '    print(d.pop("a"))',
        "    try:",
        '        print(d.pop("z"))',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # An integer word key (the `_kw` twin): the hit answers the raw slot word,
    # the miss raises `KeyError: 7` -- CPython's bare decimal for an int key.
    ("known-int-wordkey", _p(
        "def main() raises:",
        "    var d = {}",
        "    d[1] = 2",
        "    print(d.pop(1))",
        "    try:",
        "        print(d.pop(7))",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A bytes key (its own key domain): the miss raises CPython's
    # `KeyError: b'z'`, the repr spelling the str-key raise has no answer for.
    ("known-byteskey", _p(
        "def main() raises:",
        "    var d = {}",
        '    d[b"k"] = 1',
        '    print(d.pop(b"k"))',
        "    try:",
        '        print(d.pop(b"z"))',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # The None key (keykind 3): the miss raises `KeyError: None`, naming the
    # key object the way CPython does.
    ("known-nonekey", _p(
        "def main() raises:",
        "    var d = {}",
        "    d[None] = 5",
        "    print(d.pop(None))",
        "    try:",
        "        print(d.pop(None))",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # The doc's own mixed-domain repro: `{None: 1, "x": ""}`. The str-key hit
    # answers the boxed empty string; the miss raises where the non-raising
    # `mojo_dict_pop_boxed` answered 0.
    ("mixed-strkey", _p(
        "def main() raises:",
        "    var m = {None: 1, \"x\": \"\"}",
        '    print(m.pop("x"))',
        "    try:",
        '        print(m.pop("zz"))',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        '    print(len(m))',
        "")),

    # The mixed dict's None-key pop: the hit answers the stored value through
    # the raising boxed spelling, the second miss raises `KeyError: None`.
    ("mixed-nonekey", _p(
        "def main() raises:",
        "    var m = {None: 1, \"x\": \"\"}",
        "    print(m.pop(None))",
        "    try:",
        "        print(m.pop(None))",
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A container-valued dict (the raw-word spelling cast back): the hit still
    # answers the list, the miss raises.
    ("container-valued", _p(
        "def main() raises:",
        "    var e = {\"k\": [1, 2]}",
        '    print(e.pop("k"))',
        "    try:",
        '        print(e.pop("zz"))',
        "    except KeyError as e:",
        '        print("KeyError:", str(e))',
        "")),

    # A dict with a default is UNCHANGED by the fix: the miss answers the
    # default, it does not raise (the defaulted spellings keep their shape).
    ("with-default-unchanged", _p(
        "def main() raises:",
        "    var d = {\"a\": 1}",
        '    print(d.pop("a", 9))',
        '    print(d.pop("z", 9))',
        "")),
]


def main() -> int:
    tmp = tempfile.mkdtemp(prefix="pop-miss-", dir=HERE)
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
