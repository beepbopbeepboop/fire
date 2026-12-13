#!/usr/bin/env python3
"""Regression pin: a dict entry read bound to a name keeps its read-source record.

`x = d[k]` binds the entry's value to `x`, and for a kind-1/3/4 slot (double,
bool, None) the value's kind is a runtime fact: the boxed subscript accessor
(`mojo_dict_subscript_boxed`) answers those slots with a BOX, whose address is
non-zero. The backend's read-source record (`_record_dict_read_src`, the
(dict, key) pair the None-identity / double-equality / truthiness consumers
re-read through the tagged twin + `mojo_word_is_none` / `mojo_box_eq` /
`mojo_truthy_word`) was keyed by the subscript's own TEMP, so every consumer
that saw the bound NAME answered off the raw word instead:

    x = d["f"]        # d["f"] is False -- a kind-3 slot, a bool BOX
    if x:             # printed truthy: the box's ADDRESS != 0
    n = d["n"]        # d["n"] is None -- the shared None box
    if n is None:     # printed False: the box's address != 0

Measured 2026-12-12 (reference-compiled vs CPython): `subscript-bool` printed
truthy for a stored False and `none-identity` printed falsy for a stored None,
while the direct shapes (`if d[k]:`, `if d[k] is None:`) were correct -- the
record sat on the subscript's temp, which IS the operand there. The repr of
the same read was always correct because the SIBLING record (`_dict_slot_reads`)
already propagated to the assigned name in `_gen_stmt_AssignStmt`; the fix
propagates `_dict_read_src` the same way, next to it, and clears it on rebind
so a stale record cannot re-read an entry the name has moved off.

Each program FAILS on the pre-fix source (the wrong answers are the measured
pre-fix output) and passes after; the guard cases (rebind, chain, the direct
shapes) passed before and must keep passing.

Tests 4-6 extend the pin to the REBIND shapes the statement-level fix did not
cover -- a for-loop target and an augmented assignment rebinding a recorded
name (measured 2026-12-12: the un-cleared record made every consumer plus the
repr answer off the OLD entry after `for x in [1, 2]` and after `z += 1`;
the empty-loop guards are the stale-word cases). See the comment above
`SRC_FOR_REBIND` for the measured wrong answers.
"""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_gimple_runner import compile_mojo_to_gimple_exe

# The bool class: truthiness, `not`, `== 0`, the chain and rebind guards, and
# the direct-shape guard. Expected answers are CPython's.
SRC_BOOL = '''
d = {}
d["f"] = False
d["t"] = True
d2 = {}
d2["z"] = 0

def probes():
    x = d["f"]
    if x:
        print("subscript-bool: truthy")
    else:
        print("subscript-bool: falsy")
    if not x:
        print("not-bool: true")
    else:
        print("not-bool: false")
    if x == 0:
        print("eq-zero: true")
    else:
        print("eq-zero: false")
    y = d["f"]
    x2 = y
    if x2:
        print("chain: truthy")
    else:
        print("chain: falsy")
    x3 = d["f"]
    x3 = 5
    if x3:
        print("rebind-int: truthy")
    else:
        print("rebind-int: falsy")
    x4 = d["f"]
    x4 = d2["z"]
    if x4:
        print("rebind-read: truthy")
    else:
        print("rebind-read: falsy")
    x5 = d["t"]
    if x5:
        print("true-read: truthy")
    else:
        print("true-read: falsy")
    if d["f"]:
        print("direct: truthy")
    else:
        print("direct: falsy")

probes()
'''

EXPECT_BOOL = (
    "subscript-bool: falsy\n"
    "not-bool: true\n"
    "eq-zero: true\n"
    "chain: falsy\n"
    "rebind-int: truthy\n"
    "rebind-read: falsy\n"
    "true-read: truthy\n"
    "direct: falsy\n"
)

# The None class: `is None` through a local, the direct-shape guard, and a
# function-local dict (the same read shape, a local receiver).
SRC_NONE = '''
d = {}
d["n"] = None

def probes():
    n = d["n"]
    if n is None:
        print("none-identity: yes")
    else:
        print("none-identity: no")
    if d["n"] is None:
        print("direct-none: yes")
    else:
        print("direct-none: no")

def local_probes():
    e = {}
    e["f"] = False
    x = e["f"]
    if x:
        print("local-bool: truthy")
    else:
        print("local-bool: falsy")

probes()
local_probes()
'''

EXPECT_NONE = (
    "none-identity: yes\n"
    "direct-none: yes\n"
    "local-bool: falsy\n"
)

# The tuple-unpack binding: `a, b = d[k1], d[k2]` binds through
# `_assign_target` (mojo/middle/stmts_shared.py), the sibling site the fix
# consolidated into one helper. Measured broken pre-fix the same way:
# `unpack-a` printed truthy for the stored False.
SRC_UNPACK = '''
d = {}
d["f"] = False
d["t"] = True

def probes():
    a, b = d["f"], d["t"]
    if a:
        print("unpack-a: truthy")
    else:
        print("unpack-a: falsy")
    if b:
        print("unpack-b: truthy")
    else:
        print("unpack-b: falsy")

probes()
'''

EXPECT_UNPACK = (
    "unpack-a: falsy\n"
    "unpack-b: truthy\n"
)


# The rebind shapes the statement-level fix did NOT cover, measured 2026-12-12
# (reference-compiled vs CPython): a for-loop target and an augmented
# assignment rebind a name that carries a record, and the un-cleared record
# made every consumer PLUS the repr answer off the OLD entry:
#
#     x = d["f"]             # d["f"] is False -- recorded
#     for x in [1, 2]: pass
#     if x: ...              # printed falsy: the re-read entry, x is 2
#     print(x)               # printed False: the re-read entry
#     n = d["n"]             # d["n"] is None -- recorded
#     for n in [7]: pass
#     if n is None: ...      # printed yes: the re-read entry, n is 7
#     z = d["f"]; z += 1
#     if z: ...              # printed falsy: the re-read entry, z is 1
#     print(z)               # printed False: the re-read entry
#
# The fix clears both records at the rebind (the for dispatcher's one point
# before any path binds; the augassign store chokepoint) and marks a recorded
# name the way the generic for path marks every target (`_dyn_word_locals`,
# MAYBE_NONE for the is-None gate), so the consumers answer off the name's
# own word -- correct for a loop that runs (the element) and one that does
# not (the stale word, read by kind: a stored False is falsy, a stored None
# is None). The empty-loop guards below are the stale-word cases: they pass
# before the fix only by the stale record re-reading the entry the name
# still holds, and must keep passing after it.

# For-target rebind: an executed loop (every consumer off the element), and
# the empty loop (every consumer off the stale word).
SRC_FOR_REBIND = '''
d = {}
d["f"] = False
d["t"] = True
d["n"] = None

def probes():
    x = d["f"]
    for x in [1, 2]:
        pass
    if x:
        print("for-bool: truthy")
    else:
        print("for-bool: falsy")
    print("for-repr:", x)
    n = d["n"]
    for n in [7]:
        pass
    if n is None:
        print("for-isnone: yes")
    else:
        print("for-isnone: no")
    w = d["f"]
    for w in []:
        pass
    if w:
        print("empty-truthy: truthy")
    else:
        print("empty-truthy: falsy")
    if w is None:
        print("empty-isnone: yes")
    else:
        print("empty-isnone: no")
    print("empty-repr:", w)

probes()
'''

EXPECT_FOR_REBIND = (
    "for-bool: truthy\n"
    "for-repr: 2\n"
    "for-isnone: no\n"
    "empty-truthy: falsy\n"
    "empty-isnone: no\n"
    "empty-repr: False\n"
)

# The other for paths (range / enumerate / zip) with an empty loop, and the
# augmented-assignment rebind with its consumers.
SRC_FOR_PATHS = '''
d = {}
d["f"] = False
d["n"] = None

def probes():
    x = d["f"]
    for x in range(0):
        pass
    if x:
        print("empty-range: truthy")
    else:
        print("empty-range: falsy")
    if x is None:
        print("empty-range-isnone: yes")
    else:
        print("empty-range-isnone: no")
    y = d["n"]
    for i, y in enumerate([]):
        pass
    if y is None:
        print("empty-enum-isnone: yes")
    else:
        print("empty-enum-isnone: no")
    w = d["f"]
    for a, w in zip([], []):
        pass
    if w:
        print("empty-zip: truthy")
    else:
        print("empty-zip: falsy")
    z = d["f"]
    z += 1
    if z:
        print("aug-truthy: truthy")
    else:
        print("aug-truthy: falsy")
    print("aug-repr:", z)
    if z is None:
        print("aug-isnone: yes")
    else:
        print("aug-isnone: no")

probes()
'''

EXPECT_FOR_PATHS = (
    "empty-range: falsy\n"
    "empty-range-isnone: no\n"
    "empty-enum-isnone: yes\n"
    "empty-zip: falsy\n"
    "aug-truthy: truthy\n"
    "aug-repr: 1\n"
    "aug-isnone: no\n"
)

# The augmented-assignment rebind's remaining consumers (`not`, `==`, repr).
SRC_AUG_CONSUMERS = '''
d = {}
d["f"] = False

def probes():
    z = d["f"]
    z += 1
    if not z:
        print("aug-not: true")
    else:
        print("aug-not: false")
    if z == 1:
        print("aug-eq: true")
    else:
        print("aug-eq: false")
    print("aug-val:", z)

probes()
'''

EXPECT_AUG_CONSUMERS = (
    "aug-not: false\n"
    "aug-eq: true\n"
    "aug-val: 1\n"
)


def run_case(name: str, src: str, expected: str) -> bool:
    print(f"{name}:")
    try:
        exe = compile_mojo_to_gimple_exe(src)
    except Exception as e:
        print(f"  FAIL: compilation raised: {str(e)[:300]}")
        return False
    try:
        r = subprocess.run([exe], capture_output=True, text=True, timeout=30)
    except Exception as e:
        print(f"  FAIL: run raised: {str(e)[:300]}")
        return False
    if r.returncode != 0:
        print(f"  FAIL: exit {r.returncode}: {r.stderr[:200]}")
        return False
    if r.stdout != expected:
        print(f"  FAIL: expected {expected!r}, got {r.stdout!r}")
        return False
    print("  PASS")
    return True


def main() -> int:
    ok = True
    ok = run_case("Test 1: a bool entry read bound to a name (truthiness, "
                  "`not`, `== 0`, rebind, chain, direct guard)",
                  SRC_BOOL, EXPECT_BOOL) and ok
    ok = run_case("Test 2: a None entry read bound to a name (`is None`), "
                  "the direct guard, and a function-local dict",
                  SRC_NONE, EXPECT_NONE) and ok
    ok = run_case("Test 3: the tuple-unpack binding (`_assign_target`)",
                  SRC_UNPACK, EXPECT_UNPACK) and ok
    ok = run_case("Test 4: the for-target rebind (executed loop off the "
                  "element, empty loop off the stale word)",
                  SRC_FOR_REBIND, EXPECT_FOR_REBIND) and ok
    ok = run_case("Test 5: the other for paths (range/enumerate/zip empty) "
                  "and the augmented-assignment rebind",
                  SRC_FOR_PATHS, EXPECT_FOR_PATHS) and ok
    ok = run_case("Test 6: the augmented-assignment consumers "
                  "(`not`, `==`, repr)",
                  SRC_AUG_CONSUMERS, EXPECT_AUG_CONSUMERS) and ok
    print("\n" + "=" * 60)
    if ok:
        print("All read-source propagation cases passed.")
    else:
        print("FAILURES: the read-source record did not reach the bound name.")
    print("=" * 60)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())