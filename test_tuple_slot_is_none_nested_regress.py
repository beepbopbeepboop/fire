#!/usr/bin/env python3
"""Regression for the nested tuple-slot `is None` defect (the bug doc was
deleted with the fix, 2026-12-15): `a is None` on a nested tuple slot
answering True for the integer 0.

A list of tuples records no compile-time per-slot types its binders can
trust: the inner tuples carry runtime kinds rows, the outer list's record
(the all-int shape `_tuple_slot_types_plain_int` names) is the literal's
static storage, and int 0 is the one ambiguous word -- it is also the None
word of an absent optional. The slot binds therefore read through the ONE
shared unknown-kind rule (`loops_shared._emit_boxed_slot_bind`: the tagged
read + the boxed/boxed_container/maybe-none marks), so `is None` asks the
box (`mojo_word_is_none`) instead of comparing the word with 0.

Each case compiles a small program through the gimple runner, runs it, and
compares stdout exactly. The first block is the doc's three repros plus the
variable/statement-zip/enumerate/dict-items shapes the same rule covers;
15 of them fail on the pre-fix source (measured 2026-12-15: the doc's three
repros, both variable forms, the statement zip, the None/bool inner slots,
both dict-items shapes, all three enumerate shapes, `is not None` and the
homogeneous bool tuple). The second block guards the value
consumers of the boxed word (arithmetic, print, equality, append, f-string)
and the adjacent shapes (str/None/bool inner slots, star targets, tuple
returns, rebinds, the empty loop) that passed before and must keep passing.

Run with: python3 tools/memslot.py --gb 8 --label tuple-slot-none -- python3 test_tuple_slot_is_none_nested_regress.py
"""

import subprocess
import sys

sys.path.insert(0, '.')
from test_gimple_runner import compile_mojo_to_gimple_exe

CASES = [
    # --- the doc's three repros ---
    (
        "compr-isnone-lit",
        "print([a is None for a, b in [(0, 10), (7, 20)]])\n",
        "[False, False]\n",
    ),
    (
        "zip-nested-compr",
        "print([(a is None, c is None) for (a, b), c\n"
        "       in zip([(0, 1), (2, 3)], [10, 20])])\n",
        "[(False, False), (False, False)]\n",
    ),
    (
        "stmt-isnone-lit",
        "for a, b in [(0, 10), (7, 20)]:\n    print(a is None)\n",
        "False\nFalse\n",
    ),
    # --- the variable form: the assign carries the record onto the name ---
    (
        "compr-isnone-var",
        "pairs = [(0, 10), (7, 20)]\nprint([a is None for a, b in pairs])\n",
        "[False, False]\n",
    ),
    (
        "stmt-isnone-var",
        "pairs = [(0, 10), (7, 20)]\nfor a, b in pairs:\n    print(a is None)\n",
        "False\nFalse\n",
    ),
    # --- the statement zip's nested arm (the comprehension twin passed) ---
    (
        "stmt-zip-nested",
        "for (a, b), c in zip([(0, 1), (2, 3)], [10, 20]):\n"
        "    print(a is None)\n",
        "False\nFalse\n",
    ),
    # --- the doc's regression guards: str/None/bool inner slots ---
    (
        "none-slot-stmt",
        "for a, b in [(0, None)]:\n    print(a is None, b is None)\n",
        "False True\n",
    ),
    (
        "none-slot-compr",
        "print([b is None for a, b in [(0, None)]])\n",
        "[True]\n",
    ),
    (
        "bool-slot-stmt",
        "for a, b in [(0, False)]:\n    print(a, b, a is None, b is None)\n",
        "0 False False False\n",
    ),
    (
        "str-slot-stmt",
        "for a, b in [('p', 1)]:\n    print(a, b)\n",
        "p 1\n",
    ),
    (
        "str-slot-compr",
        "print([a for a, b in [('p', 1)]])\n",
        "['p']\n",
    ),
    # --- dict-items: the VALUE slot is the same unknown-kind bind ---
    (
        "dict-items-stmt",
        "d = {\"a\": 0, \"b\": 7}\nfor k, v in d.items():\n"
        "    print(k, v, v is None)\n",
        "a 0 False\nb 7 False\n",
    ),
    (
        "dict-items-compr",
        "d = {\"a\": 0}\nprint([v is None for k, v in d.items()])\n",
        "[False]\n",
    ),
    # --- the enumerate twins (statement + comprehension) ---
    (
        "enum-zip-nested",
        "for i, (a, b) in enumerate(zip([0, 7], [10, 20])):\n"
        "    print(i, a, b, a is None)\n",
        "0 0 10 False\n1 7 20 False\n",
    ),
    (
        "compr-enum-nested",
        "print([a is None for i, (a, b) in enumerate([(0, 10), (7, 20)])])\n",
        "[False, False]\n",
    ),
    (
        "stmt-enum-nested",
        "for i, (a, b) in enumerate([(0, 10)]):\n    print(i, a is None)\n",
        "0 False\n",
    ),
    # --- guards: the value consumers of the boxed word keep their answers ---
    (
        "arith",
        "print([a + b for a, b in [(0, 10), (7, 20)]])\n",
        "[10, 27]\n",
    ),
    (
        "print-slots",
        "for a, b in [(0, 10)]:\n    print(a, b)\n",
        "0 10\n",
    ),
    (
        "eq-zero",
        "print([a == 0 for a, b in [(0, 10), (7, 20)]])\n",
        "[True, False]\n",
    ),
    (
        "append-result",
        "print([a for a, b in [(0, 10), (7, 20)]])\n",
        "[0, 7]\n",
    ),
    (
        "is-not-none",
        "print([a is not None for a, b in [(0, 10), (7, None)]])\n",
        "[True, True]\n",
    ),
    (
        "eq-none",
        "print([a == None for a, b in [(0, 10), (7, None)]])\n",
        "[False, False]\n",
    ),
    (
        "fstring",
        "for a, b in [(0, 10)]:\n    print(f\"{a}\")\n",
        "0\n",
    ),
    # --- guards: adjacent kinds keep their storage and accessors ---
    (
        "float-tuple",
        "for a, b in [(1.5, 2.5)]:\n    print(a, b, a is None)\n",
        "1.5 2.5 False\n",
    ),
    (
        "bool-tuple",
        "for a, b in [(True, False)]:\n    print(a, b, a is None, b is None)\n",
        "True False False False\n",
    ),
    (
        "star-target",
        "for a, *rest in [(1, 2, 3)]:\n    print(a, rest, a is None)\n",
        "1 [2, 3] False\n",
    ),
    (
        "str-result-compr",
        "print([a for a, b in [(\"x\", 1)]])\n",
        "['x']\n",
    ),
    (
        "dict-compr",
        "print({k: v for k, v in [(\"a\", 1)]})\n",
        "{'a': 1}\n",
    ),
    (
        "bignum-arith",
        "for a, b in [(3000000000, 10)]:\n    print(a is None, a, a + 1)\n",
        "False 3000000000 3000000001\n",
    ),
    (
        "str-nested-zip-stmt",
        "for (a, b), c in zip([(\"p\", 1)], [10]):\n    print(a, b, c)\n",
        "p 1 10\n",
    ),
    (
        "str-nested-zip-compr",
        "print([a for (a, b), c in zip([(\"p\", 1)], [10])])\n",
        "['p']\n",
    ),
    # --- depth-2 nested tuple targets: the inner tuple's kinds row is a
    # runtime fact, so its non-str slots must box just like the depth-1 arms
    # -- both list-literal shapes plus guards.
    (
        "stmt-depth2-isnone-lit",
        "for (a, b), c in [((0, 1), 2)]:\n    print(a is None, c)\n",
        "False 2\n",
    ),
    (
        "compr-depth2-isnone-lit",
        "print([a is None for (a, b), c in [((0, 1), 2)]])\n",
        "[False]\n",
    ),
    (
        "zip-depth2-isnone",
        "for (a, b), c in zip([((0, 1), 2)], [10]):\n"
        "    print(a is None)\n",
        "False\n",
    ),
    (
        "str-depth2-slots",
        "for (a, b), c in [(('p', 1), 2)]:\n    print(a, b, c)\n",
        "p 1 2\n",
    ),
    # --- guards: the adjacent shapes that passed before the fix ---
    (
        "tuple-return-unpack",
        "def pair():\n    return \"de\", 1\ns, n = pair()\n"
        "print(s, n, s is None)\n",
        "de 1 False\n",
    ),
    (
        "rebind-loops",
        "for i, v in zip([1, 2], [\"a\", \"b\"]):\n    print(i, v)\n"
        "for i, v in zip([1.5], [9]):\n    print(i, v)\n",
        "1 a\n2 b\n1.5 9\n",
    ),
    (
        "empty-loop",
        "for a, b in []:\n    pass\nprint(a)\n",
        "0\n",
    ),
]


def test_tuple_slot_is_none_nested():
    failures = 0
    for name, src, want in CASES:
        try:
            exe = compile_mojo_to_gimple_exe(src)
            r = subprocess.run([exe], capture_output=True, text=True, timeout=10)
        except Exception as e:
            failures += 1
            print(f"FAIL {name}: compile raised: {str(e)[:800]}")
            continue
        if r.returncode != 0 or r.stdout != want:
            failures += 1
            print(f"FAIL {name}: want {want!r} got {r.stdout!r} rc={r.returncode}")
            if r.stderr:
                print(f"  stderr: {r.stderr[:500]}")
        else:
            print(f"OK {name}")
    assert failures == 0, f"{failures} tuple-slot is-None case(s) failed"


if __name__ == "__main__":
    test_tuple_slot_is_none_nested()
    print("tuple-slot is-None regression: all cases pass")
