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

Tests 7-13 (2026-12-13) extend it to the remaining binding shapes item 3 of
the part7-part3 doc named -- comptime-for targets (bind through
`_safe_coerce_emit` per unrolled iteration, bypassing every assignment
chokepoint), `with ... as` aliases (the `_with_bind_leaf` store), and
except-handler targets -- plus the rebind-to-0 `is None` answers the
clearing binding sites shared. Measured pre-fix wrong answers are recorded
above each SRC. The except BIND's own consumers (test 12) were measured
correct before the fix and are pinned as a guard. The handler-body rebind's
truthiness was broken by a separate mechanism (the forced `char *` exception
type outranking the record arm in `_ensure_bool_cond`); test 24 pins it now
that the record arm runs before the cstr/pointer arms for non-float slots.

Test 25 (2026-12-15) pins the no-dict plain-integer `is None` case below,
landed from its finished branch: a comprehension/for/range target over 0
must not answer `is None`.

Tests 15-18 (2026-12-13, eighth round) close the last two unmeasured shapes
the doc's item 3 named -- match-statement capture binds and rebinds under an
`_c_names` redirect -- plus the `with ... as <C keyword>` store that the
redirect shape exposed (it did not compile at all). Measured pre-fix wrong
answers are recorded above each SRC; test 16's propagation half was measured
by neutering only that site's `_note_dict_read_src` call.

Test 19 (2026-12-14) is the ESCAPE half of the same record, in its sibling
`_dict_slot_reads`: `_box_escaping_dict_slot_read` used to RE-READ the dict
entry at the return/call/print point instead of using the value the read
already produced (the `mojo_dict_subscript_boxed` box). That re-read answered
the statically last recorded key, so a conditional assignment mis-read a key
that branch never read, a mutation between read and return changed the answer,
and the box escaped unmarked into `-> bool`/`-> float`/`bool` conversions
(`(_Bool)<box address>` read True). Measuring its pre-fix wrong answers is how
the part7-part3 chain's funcs/26 divergence (`_callee_has_vararg`'s exact
`out = _tbl[_a]` / `elif ... _tbl[_b]` / `return out` shape) reproduced at the
reference level.

Test 20 (2026-12-14) is the MUTATION half at the record's four remaining
CONSUMER sites: the truthiness arm (`_ensure_bool_cond`, and the `not` arm that
delegates to it), the None-identity arm (`_lbt_boxed_none_compare`), the
`==`-double arm, and the repr / stringification arms all RE-READ the entry
through the recorded (dict, key) instead of using the word the read produced,
so a mutation between the read and the consumption changed the answer
(`x = d["f"]; d["f"] = True; if x:` printed truthy for the stored False). The
fix makes every consumer ask the runtime about the read's own word and deletes
the now-dead `_tagged_dict_reread` helper.

Test 21 (2026-12-14) is the MODULE-LEVEL GLOBAL half of the same record: a
toplevel `xA = d["f"]` propagates the record to the NAME, but a read of the
global presents a FRESH TEMP (`_root_globals.xA` -> `_tN`), and the
word-keyed consumers queried the temp only -- so `if xA:` read the False
box's ADDRESS, `nA is None` word-compared the None box, and a global rebound
to 0 answered `is None` yes. The repr path has a name second stage, which
hid the gap behind a correct `print(xA)`. The fix carries the records (and
the clear-path marks) from the global's name onto the read temp at the
global-read site (`_lie_global_window`), the same hop every other per-name
table already makes there. A FUNCTION reading the toplevel global is a
distinct ordering mechanism (functions are lowered before `_toplevel`, so
no store-time record exists in their scope yet) -- test 22 pins it.

Test 22 (2026-12-14) is the FUNCTION-read half: a function reading a
toplevel global bound from a dict read answered truthiness / `not` / `== 0`
/ `is None` / the `-> bool` return off the box's ADDRESS, because at
function-lowering time the toplevel store that propagates the record to the
NAME has not run in emission order (and `FuncState` swaps the records to an
empty per-function table). This is the function-read global dict-read
truthiness bug (filed from the part7-part3 fourteenth round, fixed here, its
doc deleted with the fix). The fix seeds the
dict-read gate records the toplevel `name = d[k]` bind would leave on the
NAME before any function is lowered
(`_gmp_seed_global_dict_read_records`, keyed by module), and
`_lie_global_window` falls back to that seed when the per-scope lookup
misses. The doc's design also cleared the seed on an assignment-store inside
any function body; that clear was MEASURED and DROPPED -- the gate's
consumers answer off the WORD through a TOTAL runtime kind function, so the
gate is correct for whatever word the field holds at call time, and the
call-order-blind clear only LOST fixes (the getter-before-setter shape).

The rebind guards in test 21 exposed a second, independent mechanism on
the same shapes: the toplevel `_comptime_vals` seeding in `gen_module`
`setdefault`ed the first CONSTANT assign to a name and ignored the rest,
while `_flatten_resolved_conditionals` folds a toplevel `if NAME:` by name
alone, position-insensitively. So `xA = d["f"]` followed later by
`xA = 7` seeded xA=7 module-wide, and the `if xA:` BEFORE the rebind folded
to its true arm (measured 2026-12-14: the falsy branch's string was not
even emitted; the same fold fired for any non-constant RHS, e.g.
`xA = getf()`). The seeding now drops any name a later toplevel bind
rebinds (a second constant assign, a non-constant assign, an
augmented/multi/unpack assign); singly-bound names and alias chains fold
exactly as before (byte-identical generated C on those shapes).

Test 26 (2026-12-15) is the dict-VALUES half of the same None-vs-0
question, from the dict-values None-kind-loss bug (its doc was deleted
with the fix): the value list
`d.values()` builds carried no slot-kinds mark for a mixed value domain,
so a comprehension/for over it read every slot with the plain int
accessor and a stored None arrived as the bare 0 -- the same word as the
integer 0. Measured pre-fix: `dictvals: []` and `dictvals-none: [0, 0, 7]`
where CPython prints `[None]` and `[0, 7]`. The fix marks the value list
when the dict's value domain is 'mixed'/'mixedbox'
(`emit_methods._ldm_values`), routing the reads through the boxed/tagged
accessor the way kinded lists do; the homogeneous all-int dict is pinned
as the fix's guard (its single accessor is exact and stays that way).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exec_budget import run_captured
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


# The comptime-for shapes (tests 7-8), measured 2026-12-13
# (reference-compiled vs CPython): the unroll binds its targets through
# `_safe_coerce_emit` directly, so a record the target carried survived
# every arm and re-read the OLD entry after the loop:
#
#     x = d["f"]; comptime for x in range(2): pass
#     if x: ...              # printed falsy; print(x) printed False (x is 1)
#     comptime for b, c in [(0, 9), (3, 4)]: pass   # both printed False
#     comptime for x in reversed(range(3)): pass   # repr False (x is 0)
#
# The empty arms were correct only by the stale record re-reading the
# entry the name still holds -- the same coincidence as the empty
# for-loop, guarded below. The fix clears both records at
# `_gen_stmt_ComptimeForStmt`'s entry (the ForStmt dispatcher's twin).
SRC_CT_RANGE = '''
d = {}
d["f"] = False
d["n"] = None

def probes():
    x = d["f"]
    comptime for x in range(2):
        pass
    if x:
        print("ct-range: truthy")
    else:
        print("ct-range: falsy")
    print("ct-range-repr:", x)
    if x is None:
        print("ct-range-isnone: yes")
    else:
        print("ct-range-isnone: no")
    n = d["n"]
    comptime for n in range(0):
        pass
    if n is None:
        print("ct-empty-none: yes")
    else:
        print("ct-empty-none: no")
    if n:
        print("ct-empty-none-truthy: truthy")
    else:
        print("ct-empty-none-truthy: falsy")
    print("ct-empty-none-repr:", n)
    w = d["f"]
    comptime for w in range(0):
        pass
    if w:
        print("ct-empty-bool: truthy")
    else:
        print("ct-empty-bool: falsy")
    if w is None:
        print("ct-empty-bool-isnone: yes")
    else:
        print("ct-empty-bool-isnone: no")
    print("ct-empty-bool-repr:", w)

probes()
'''

EXPECT_CT_RANGE = (
    "ct-range: truthy\n"
    "ct-range-repr: 1\n"
    "ct-range-isnone: no\n"
    "ct-empty-none: yes\n"
    "ct-empty-none-truthy: falsy\n"
    "ct-empty-none-repr: None\n"
    "ct-empty-bool: falsy\n"
    "ct-empty-bool-isnone: no\n"
    "ct-empty-bool-repr: False\n"
)

SRC_CT_LIST = '''
d = {}
d["f"] = False

def probes():
    x = d["f"]
    comptime for x in [5, 6]:
        pass
    if x:
        print("ct-list: truthy")
    else:
        print("ct-list: falsy")
    print("ct-list-repr:", x)
    a = d["f"]
    comptime for a in []:
        pass
    if a:
        print("ct-list-empty: truthy")
    else:
        print("ct-list-empty: falsy")
    print("ct-list-empty-repr:", a)
    b = d["f"]
    c = d["f"]
    comptime for b, c in [(0, 9), (3, 4)]:
        pass
    if b:
        print("ct-tuple: truthy")
    else:
        print("ct-tuple: falsy")
    print("ct-tuple-repr:", b, c)
    r = d["f"]
    comptime for r in reversed(range(3)):
        pass
    if r:
        print("ct-rev: truthy")
    else:
        print("ct-rev: falsy")
    print("ct-rev-repr:", r)

probes()
'''

EXPECT_CT_LIST = (
    "ct-list: truthy\n"
    "ct-list-repr: 6\n"
    "ct-list-empty: falsy\n"
    "ct-list-empty-repr: False\n"
    "ct-tuple: truthy\n"
    "ct-tuple-repr: 3 4\n"
    "ct-rev: falsy\n"
    "ct-rev-repr: 0\n"
)

# The with-alias shapes (tests 9-10), measured 2026-12-13: `_with_bind_leaf`
# stored through `_safe_coerce_emit` without touching either record, and
# the starred tree slot bypassed the leaf entirely:
#
#     x = d["f"]; with Ctx(7) as x: if x: ...   # printed falsy / False (x is 7)
#     n = d["n"]; with Ctx(0) as n: if n is None: ...  # printed yes (n is 0)
#     with Ctx() as (x, y): ...                 # both re-read their entries
#     with Ctx() as (x, *y): print(y)           # printed False (y is [8, 9])
SRC_WITH = '''
class Ctx:
    def __init__(self, n):
        self.n = n
    def __enter__(self):
        return self.n
    def __exit__(self, a, b, c):
        pass

d = {}
d["f"] = False
d["n"] = None

def probes():
    x = d["f"]
    with Ctx(7) as x:
        if x:
            print("with: truthy")
        else:
            print("with: falsy")
        print("with-repr:", x)
        if x is None:
            print("with-isnone: yes")
        else:
            print("with-isnone: no")
    if x:
        print("with-after: truthy")
    else:
        print("with-after: falsy")
    print("with-after-repr:", x)
    n = d["n"]
    with Ctx(0) as n:
        if n is None:
            print("with-zero-isnone: yes")
        else:
            print("with-zero-isnone: no")
        if n:
            print("with-zero: truthy")
        else:
            print("with-zero: falsy")
    print("with-zero-repr:", n)

probes()
'''

EXPECT_WITH = (
    "with: truthy\n"
    "with-repr: 7\n"
    "with-isnone: no\n"
    "with-after: truthy\n"
    "with-after-repr: 7\n"
    "with-zero-isnone: no\n"
    "with-zero: falsy\n"
    "with-zero-repr: 0\n"
)

SRC_WITH_SHAPES = '''
class CtxT:
    def __enter__(self):
        return (7, 0)
    def __exit__(self, a, b, c):
        pass

class CtxS:
    def __enter__(self):
        return (7, 8, 9)
    def __exit__(self, a, b, c):
        pass

d = {}
d["f"] = False
d["n"] = None

def probes():
    x = d["f"]
    y = d["n"]
    with CtxT() as (x, y):
        if x:
            print("wtuple-x: truthy")
        else:
            print("wtuple-x: falsy")
        print("wtuple-x-repr:", x)
        if y is None:
            print("wtuple-y-isnone: yes")
        else:
            print("wtuple-y-isnone: no")
        print("wtuple-y-repr:", y)
    a = d["f"]
    b = d["f"]
    with CtxS() as (a, *b):
        print("wstar-x:", a)
        print("wstar-y:", b)
        if b:
            print("wstar-y-truthy: truthy")
        else:
            print("wstar-y-truthy: falsy")

probes()
'''

EXPECT_WITH_SHAPES = (
    "wtuple-x: truthy\n"
    "wtuple-x-repr: 7\n"
    "wtuple-y-isnone: no\n"
    "wtuple-y-repr: 0\n"
    "wstar-x: 7\n"
    "wstar-y: [8, 9]\n"
    "wstar-y-truthy: truthy\n"
)

# The rebind-to-0 `is None` answers (test 11), measured 2026-12-13: clearing
# a carried record at the assignment / call-result / augassign binding
# left the `is None` consumer on its plain word compare against the `0`
# None word, so every spelling answered yes for the plain word 0:
# `n = d["n"]; n = 0; if n is None:` printed yes (likewise `n = zero()`
# and `c = d["t"]; c -= 1`). The fix marks a name whose binding clears a
# carried record (`_mark_dict_word_unknown`), so the consumer asks the
# runtime by kind. (The with-alias spelling is test 9's `with-zero`.)
SRC_REBIND_ZERO = '''
d = {}
d["n"] = None
d["t"] = True

def zero():
    return 0

def probes():
    a = d["n"]
    a = 0
    if a is None:
        print("assign0-isnone: yes")
    else:
        print("assign0-isnone: no")
    if a:
        print("assign0: truthy")
    else:
        print("assign0: falsy")
    print("assign0-repr:", a)
    b = d["n"]
    b = zero()
    if b is None:
        print("call0-isnone: yes")
    else:
        print("call0-isnone: no")
    print("call0-repr:", b)
    c = d["t"]
    c -= 1
    if c is None:
        print("aug0-isnone: yes")
    else:
        print("aug0-isnone: no")
    if c:
        print("aug0: truthy")
    else:
        print("aug0: falsy")
    print("aug0-repr:", c)

probes()
'''

EXPECT_REBIND_ZERO = (
    "assign0-isnone: no\n"
    "assign0: falsy\n"
    "assign0-repr: 0\n"
    "call0-isnone: no\n"
    "call0-repr: 0\n"
    "aug0-isnone: no\n"
    "aug0: falsy\n"
    "aug0-repr: 0\n"
)

# The except-bind guard (test 12): consuming the caught object in its own
# handler answers off the exception even when the same name carried a dict
# record before the try. Measured correct BEFORE the fifth-round fix
# (the handler binds through a fresh temp the word-keyed consumers miss
# the stale name record on) -- pinned so the dual-key records change
# cannot regress it. A handler-BODY rebind's truthiness is a different,
# filed defect (see the module docstring).
SRC_EXCEPT_BIND = '''
d = {}
d["f"] = False
d["n"] = None

def probes():
    e = d["f"]
    try:
        raise ValueError("boom")
    except ValueError as e:
        if e:
            print("exc: truthy")
        else:
            print("exc: falsy")
        print("exc-repr:", e)
        if e is None:
            print("exc-isnone: yes")
        else:
            print("exc-isnone: no")
    n = d["n"]
    try:
        raise ValueError("boom2")
    except ValueError as n:
        if n is None:
            print("exc2-isnone: yes")
        else:
            print("exc2-isnone: no")
        print("exc2-repr:", n)

probes()
'''

EXPECT_EXCEPT_BIND = (
    "exc: truthy\n"
    "exc-repr: boom\n"
    "exc-isnone: no\n"
    "exc2-isnone: no\n"
    "exc2-repr: boom2\n"
)

# A renamed-word local bound from a dict read (test 13), measured
# 2026-12-13: a parameter named `int` is declared under `_kw_int`
# (`_param_safe_name`) and every read of it presents that word, while the
# record was keyed by the name `int` alone -- so `if int:` missed the
# record and read the stored False's box as truthy (the repr, with its
# name second-stage lookup, answered correctly). Plain locals named
# `new`/`delete` are NOT renamed (C, not C++, identifiers) and answered
# correctly before the fix as well; the parameter spelling is the
# presented-word shape. The fix keys both records by the name AND the
# presented word (`_dict_record_keys`).
SRC_KW = '''
d = {}
d["f"] = False
d["n"] = None

def probes(int):
    int = d["f"]
    if int:
        print("kwint: truthy")
    else:
        print("kwint: falsy")
    print("kwint-repr:", int)
    if int is None:
        print("kwint-isnone-after-bool: yes")
    else:
        print("kwint-isnone-after-bool: no")
    int = d["n"]
    if int is None:
        print("kwint-none: yes")
    else:
        print("kwint-none: no")
    print("kwint-none-repr:", int)

probes(0)
'''

EXPECT_KW = (
    "kwint: falsy\n"
    "kwint-repr: False\n"
    "kwint-isnone-after-bool: no\n"
    "kwint-none: yes\n"
    "kwint-none-repr: None\n"
)


# A walrus rebind of a recorded name (test 14), measured 2026-12-13
# (reference-compiled vs CPython): `(y := 1)` left the name's OLD dict-read
# record in place, so `if (y := 1):` printed falsy (the stored False's box
# was re-read) and `(n := 0) is None` printed yes against a stored None. The
# walrus is a name binding like `x = <expr>` and takes the same
# propagate-or-clear (`_note_dict_read_src`) in `_lower_WalrusExpr`.
SRC_WALRUS = '''
d = {}
d["f"] = False
d["n"] = None

def probes():
    y = d["f"]
    if (y := 1):
        print("walrus-bool: truthy")
    else:
        print("walrus-bool: falsy")
    print("walrus-repr:", y)
    n = d["n"]
    if (n := 0) is None:
        print("walrus-none: yes")
    else:
        print("walrus-none: no")
    print("walrus-none-repr:", n)

probes()
'''

EXPECT_WALRUS = (
    "walrus-bool: truthy\n"
    "walrus-repr: 1\n"
    "walrus-none: no\n"
    "walrus-none-repr: 0\n"
)


# The match-statement capture shapes (tests 15-16), measured 2026-12-13
# (reference-compiled vs CPython): the capture binds in
# `_gen_stmt_MatchStmt` -- a class pattern's positional capture through
# `_safe_coerce_emit`, a bare capture through `_copy` -- and neither site
# took the propagate-or-clear rule, so a name that carried a record re-read
# the OLD entry:
#
#     x = d["f"]; match o: case C(x): if x: ...   # printed falsy, repr False
#     n = d["n"]; match o: case C(n): if n is None: ...  # printed yes
#
# and a bare capture was not DECLARED at all, so the program did not compile
# (`match o: case y:` -> "'y' undeclared"). Both sites now declare/rename the
# C local and call `_note_dict_read_src`; the measured wrong answers are
# recorded above each SRC.
SRC_MATCH_CAPTURE = '''
class C:
    __match_args__ = ("v",)
    def __init__(self, v):
        self.v = v

d = {}
d["f"] = False
d["n"] = None

def probes(o):
    x = d["f"]
    match o:
        case C(x):
            if x:
                print("cap-truthy: truthy")
            else:
                print("cap-truthy: falsy")
            print("cap-repr:", x)
            if x is None:
                print("cap-isnone: yes")
            else:
                print("cap-isnone: no")
    n = d["n"]
    match o:
        case C(n):
            if n is None:
                print("cap-none: yes")
            else:
                print("cap-none: no")
            print("cap-none-repr:", n)

probes(C(7))
'''

EXPECT_MATCH_CAPTURE = (
    "cap-truthy: truthy\n"
    "cap-repr: 7\n"
    "cap-isnone: no\n"
    "cap-none: no\n"
    "cap-none-repr: 7\n"
)

# A bare capture over a recorded dict-read SUBJECT: the capture name is new
# (an unbound bare name is the only capture kind this path lowers), so the
# record can only reach it from the subject's own read -- exactly the
# propagate half of the rule. Measured by neutering only the capture site's
# `_note_dict_read_src` call: `cap-subj` printed truthy (the box's address)
# with the declaration fix alone, falsy with the propagation.
SRC_MATCH_BARE = '''
d = {}
d["f"] = False
d["t"] = True

def probes():
    match d["f"]:
        case y:
            if y:
                print("cap-subj: truthy")
            else:
                print("cap-subj: falsy")
            print("cap-subj-repr:", y)
    match d["t"]:
        case z:
            if z:
                print("cap-subj-t: truthy")
            else:
                print("cap-subj-t: falsy")
            print("cap-subj-t-repr:", z)

probes()
'''

EXPECT_MATCH_BARE = (
    "cap-subj: falsy\n"
    "cap-subj-repr: False\n"
    "cap-subj-t: truthy\n"
    "cap-subj-t-repr: True\n"
)

# The rebind MARKS under an `_c_names` redirect (test 17), measured
# 2026-12-13: a parameter named after a C keyword is presented as `_kw_int`,
# and the marks a clearing binding writes (`_word_mark_maybe_none`,
# `_dyn_word_locals`) were keyed by the source name only. The consumers ask
# by the presented word, so `def probes(int): int = d["n"]; if (int := 0) is
# None:` printed yes (plain `0` vs the `0` None word; the walrus operand is
# not an IdentExpr, so the untyped-parameter arm does not cover it) and
# `int = d["f"]; for int in []: pass; if int:` printed truthy (the stale
# box's address read by the raw `!= 0`). The assignment-to-0 guard answered
# correctly before and after (its operand is the IdentExpr, covered by the
# untyped-parameter arm). The fix marks every word a read of the name
# presents (`_dict_record_keys`), the same pair the records live under.
SRC_REDIRECT_MARKS = '''
d = {}
d["n"] = None
d["f"] = False

def probes(int):
    int = d["n"]
    if (int := 0) is None:
        print("redir-walrus: yes")
    else:
        print("redir-walrus: no")
    print("redir-walrus-repr:", int)
    int = d["f"]
    for int in []:
        pass
    if int:
        print("redir-for: truthy")
    else:
        print("redir-for: falsy")
    print("redir-for-repr:", int)
    int = d["n"]
    int = 0
    if int is None:
        print("redir-assign: yes")
    else:
        print("redir-assign: no")

probes(0)
'''

EXPECT_REDIRECT_MARKS = (
    "redir-walrus: no\n"
    "redir-walrus-repr: 0\n"
    "redir-for: falsy\n"
    "redir-for-repr: False\n"
    "redir-assign: no\n"
)

# A `with ... as` target whose name is a C keyword (test 18), measured
# 2026-12-13: `_with_bind_leaf` stored through the SOURCE spelling, so
# `with Ctx() as int:` emitted `int = ...` and failed to gimplify
# ("expected identifier or '(' before '='"). The store now goes through
# `_cname`, and the carried record is cleared (with this round's marks) --
# the alias is a rebind, not a copy of the recorded read.
SRC_WITH_KEYWORD = '''
class Ctx:
    def __enter__(self):
        return 0
    def __exit__(self, a, b, c):
        pass

d = {}
d["n"] = None

def probes(int):
    int = d["n"]
    with Ctx() as int:
        if int is None:
            print("redir-with: yes")
        else:
            print("redir-with: no")
    print("redir-with-repr:", int)

probes(0)
'''

EXPECT_WITH_KEYWORD = (
    "redir-with: no\n"
    "redir-with-repr: 0\n"
)


# Test 19, the ESCAPE path (measured 2026-12-14 against the
# part7-part3 doc's own funcs/26 reader shape): the sibling record's
# consumer `_box_escaping_dict_slot_read` re-read the entry at the escape
# point (`mojo_dict_slot_boxed`) even though the read already returned the
# box. A name assigned in a branch was escaped by re-reading the STATICALLY
# LAST recorded key, so on the `primary` branch it read `secondary` -- and a
# missing key answers 0. Measured pre-fix: `flag(tbl, "a", "a", True)` on a
# stored False printed True, `flag(tbl, "nope", "nope", True)` printed False,
# `read_then_mutate` answered the entry's post-mutation value, and the
# boxed word reached the `-> bool`/`-> float`/`bool` conversions unmarked,
# so `(_Bool)<box address>` read True and `(double)<box address>` read
# 4.3e9. After the fix the escape uses the value the read produced and marks
# it a runtime-kind word, so every conversion answers CPython's value.
#
# The `take_none` lines are the 2026-12-15 extension: a stored None
# escaping to an untyped parameter that identity-tests it was flattened by
# `mojo_box_int` in `box_word_value`, because the escape
# marks the read a DYN word and the tagged-parameter boxing only preserved
# words it knew were boxes. `take_none(d["n"])` and `take_none(nn)` (nn bound
# from the read) printed False where CPython says True; the literal and the
# plain-local spellings were correct. The fix never flattens a runtime-kind
# (dyn) word or a recorded dict read into a box-holding slot.
SRC_ESCAPE = '''
def flag(tbl, primary, secondary, default: bool) -> bool:
    out: bool = default
    if primary in tbl:
        out = tbl[primary]
    elif secondary in tbl:
        out = tbl[secondary]
    return out

def read_then_mutate(d) -> bool:
    x = d["k"]
    d["k"] = True
    return x

def ret_double(d) -> float:
    return d["x"]

def take_bool(b: bool):
    print(b)

def take_none(x):
    print(x is None)

def probes():
    tbl = {"a": False, "b": True, "x": 0.5, "n": None}
    print(flag(tbl, "a", "a", True))
    print(flag(tbl, "b", "b", False))
    print(flag(tbl, "nope", "nope", True))
    print(flag(tbl, "nope", "b", False))
    print(flag(tbl, "nope", "nope2", False))
    print(read_then_mutate({"k": False}))
    print(ret_double({"x": 0.5}))
    take_bool(tbl["a"])
    y = tbl["a"]
    print(y)
    z = tbl["n"]
    print(z is None)
    # A stored None escaping to an UNTYPED parameter whose body identity-
    # tests it (`take_none` is a `param_none_test_names` parameter, so the
    # call boxes its argument): the dict read's None box must survive the
    # argument boundary. Measured pre-fix: the direct read and a name bound
    # from it answered False (the argument was flattened with
    # `mojo_box_int`), while the literal and the plain local answered True.
    # The bool/double reads and the plain 0 are the guards: none of them
    # is None, before or after.
    take_none(None)
    take_none(tbl["n"])
    nn = tbl["n"]
    take_none(nn)
    take_none(tbl["a"])
    take_none(tbl["x"])
    take_none(0)

probes()

# The same three spellings at toplevel (the doc's original program): a
# literal, a direct dict read, and a global bound from a dict read.
gd = {"n": None}
take_none(None)
take_none(gd["n"])
gn = gd["n"]
take_none(gn)
'''

EXPECT_ESCAPE = (
    "False\n"
    "True\n"
    "True\n"
    "True\n"
    "False\n"
    "False\n"
    "0.5\n"
    "False\n"
    "False\n"
    "True\n"
    "True\n"
    "True\n"
    "True\n"
    "False\n"
    "False\n"
    "False\n"
    "True\n"
    "True\n"
    "True\n"
)

# Test 20 (2026-12-14) is the MUTATION half of the same record family: the
# consumers of `_dict_read_src` / `_dict_slot_reads` -- the truthiness arm
# (`_ensure_bool_cond`, and the `not` arm that delegates to it), the None-identity
# arm (`_lbt_boxed_none_compare`), the `==`-double arm, and the repr /
# stringification arms -- all RE-READ the dict entry through the recorded
# (dict, key) pair instead of using the word the read already produced. The
# re-read answers the entry's CURRENT value, so a mutation between the read and
# the consumption changed the answer. This is the same unsoundness
# `_box_escaping_dict_slot_read`'s fix (test 19) removed for the escape half,
# at the four remaining consumer sites; the fix makes every one of them ask the
# runtime about the read's own word (`mojo_truthy_word` / `mojo_word_is_none` /
# `mojo_box_eq` / `mojo_repr_word` / `mojo_repr_boxed`), which carries the
# value's kind, and deletes the now-dead `_tagged_dict_reread` helper.
#
# Measured 2026-12-14 (reference-compiled vs CPython), PRE-fix wrong answers:
# `x = d["f"]; d["f"] = True; if x:` printed truthy (stored False); `not x`
# printed false; `str(x)` / `f"{x}"` printed True; `n = d["n"]; d["n"] = 5;
# if n is None:` printed no and `repr(n)` printed 5 (stored None);
# `s = d["s"]; d["s"] = "zz"; f"{s}"` / `str(s)` printed zz (stored "ab");
# `xb = d4["x"]; d4["x"] = 9.0; xb == 1.5` printed false and `xb == 9.0`
# printed true (stored 1.5); `i = d5["i"]; d5["i"] = 99; repr(i)` / `str(i)`
# printed 99 (stored 3 -- an int-domain read is not dyn-marked, so the repr
# kind arm did not fire and the slot re-read fallback did). The no-mutation and
# direct-shape guards passed before and after.
SRC_MUTATION = '''
def probes():
    # bool slot: read, mutate, every consumer answers off the read's value
    d = {}
    d["f"] = False
    x = d["f"]
    d["f"] = True
    if x:
        print("bool-truthy: truthy")
    else:
        print("bool-truthy: falsy")
    if not x:
        print("bool-not: true")
    else:
        print("bool-not: false")
    print("bool-str:", str(x))
    print("bool-fstring:", f"{x}")

    # None slot: read, mutate, `is None`
    d2 = {}
    d2["n"] = None
    n = d2["n"]
    d2["n"] = 5
    if n is None:
        print("none-is: yes")
    else:
        print("none-is: no")
    print("none-repr:", repr(n))

    # str slot: read, mutate, f-string / str
    d3 = {}
    d3["s"] = "ab"
    s = d3["s"]
    d3["s"] = "zz"
    print("str-fstring:", f"{s}")
    print("str-str:", str(s))

    # double slot in a MIXED dict (read recorded): read, mutate, `==` double
    d4 = {}
    d4["x"] = 1.5
    d4["g"] = False
    xb = d4["x"]
    d4["x"] = 9.0
    if xb == 1.5:
        print("eq-dbl: true")
    else:
        print("eq-dbl: false")
    if xb == 9.0:
        print("eq-dbl2: true")
    else:
        print("eq-dbl2: false")

    # int-domain dict (read NOT dyn-marked): read, mutate, repr / str
    d5 = {}
    d5["i"] = 3
    i = d5["i"]
    d5["i"] = 99
    print("int-repr:", repr(i))
    print("int-str:", str(i))

probes()

def guards():
    # no mutation: every consumer already answered correctly -- must stay so
    d = {}
    d["f"] = False
    d["n"] = None
    d["s"] = "ab"
    d["x"] = 1.5
    x = d["f"]
    n = d["n"]
    s = d["s"]
    xb = d["x"]
    if x:
        print("g-bool: truthy")
    else:
        print("g-bool: falsy")
    if not x:
        print("g-not: true")
    else:
        print("g-not: false")
    if n is None:
        print("g-none: yes")
    else:
        print("g-none: no")
    print("g-str:", f"{s}")
    print("g-repr:", repr(x))
    if xb == 1.5:
        print("g-eq-dbl: true")
    else:
        print("g-eq-dbl: false")
    # direct shapes (the operand IS the subscript temp)
    if d["f"]:
        print("g-direct-bool: truthy")
    else:
        print("g-direct-bool: falsy")
    if d["n"] is None:
        print("g-direct-none: yes")
    else:
        print("g-direct-none: no")
    print("g-direct-str:", f"{d['s']}")

guards()
'''

EXPECT_MUTATION = (
    "bool-truthy: falsy\n"
    "bool-not: true\n"
    "bool-str: False\n"
    "bool-fstring: False\n"
    "none-is: yes\n"
    "none-repr: None\n"
    "str-fstring: ab\n"
    "str-str: ab\n"
    "eq-dbl: true\n"
    "eq-dbl2: false\n"
    "int-repr: 3\n"
    "int-str: 3\n"
    "g-bool: falsy\n"
    "g-not: true\n"
    "g-none: yes\n"
    "g-str: ab\n"
    "g-repr: False\n"
    "g-eq-dbl: true\n"
    "g-direct-bool: falsy\n"
    "g-direct-none: yes\n"
    "g-direct-str: ab\n"
)


# Test 21: a module-level global bound from a dict read. The store propagates
# the record to the NAME; a global read presents a fresh temp, so the
# word-keyed consumers (truthiness, `not`, `== 0`, `is None`, `==`-double)
# missed the record and answered off the box's address / a plain word
# compare. Measured 2026-12-14 (reference-compiled vs CPython), PRE-fix
# wrong answers: `if xA:` truthy and `not xA` false and `xA == 0` false for
# the stored False; `nA is None` no (and `print(nA is None)` False) for the
# stored None; `nA = 0` after the None read answered `is None` yes. Guards
# that passed before and must stay correct: the reprs, the True read, the
# double read, the f-string str slot, the same-named LOCAL shadowing the
# global, the plain-int rebind, and the direct shapes.
SRC_GLOBAL_READ = '''
d = {}
d["f"] = False
d["t"] = True
d["n"] = None
d["x"] = 1.5
d["g"] = False
d["s"] = "ab"
xA = d["f"]
tA = d["t"]
nA = d["n"]
xbA = d["x"]
sA = d["s"]
yA = xA

if xA:
    print("xA: truthy")
else:
    print("xA: falsy")
if not xA:
    print("not-xA: true")
else:
    print("not-xA: false")
if xA == 0:
    print("xA-eq0: true")
else:
    print("xA-eq0: false")
if yA:
    print("chain-yA: truthy")
else:
    print("chain-yA: falsy")
if tA:
    print("tA: truthy")
else:
    print("tA: falsy")
if nA is None:
    print("nA-is: yes")
else:
    print("nA-is: no")
print("nA-is-print:", nA is None)
print("xA-repr:", xA)
print("nA-repr:", nA)
print("sA-fstring:", f"{sA}")
if xbA == 1.5:
    print("xbA-eq: true")
else:
    print("xbA-eq: false")
if xbA == 9.0:
    print("xbA-eq9: true")
else:
    print("xbA-eq9: false")

# mutation after the binding: the consumers answer the word the read
# produced (the stored False), not the entry's current value (True)
mA = d["f"]
d["f"] = True
if mA:
    print("mut-mA: truthy")
else:
    print("mut-mA: falsy")

def shadow():
    # a same-named LOCAL: the global's record must not leak into it
    xA = 5
    if xA:
        print("shadow-xA: truthy")
    else:
        print("shadow-xA: falsy")
    print("shadow-xA-repr:", xA)

shadow()

# a plain-int rebind of the global clears the record
xA = 7
if xA:
    print("rebound-xA: truthy")
else:
    print("rebound-xA: falsy")
print("rebound-xA-repr:", xA)
if xA is None:
    print("rebound-xA-is: yes")
else:
    print("rebound-xA-is: no")

# a rebind to 0: the clear's unknown-word marks must reach the read temp
nA = 0
if nA is None:
    print("rebound0-nA-is: yes")
else:
    print("rebound0-nA-is: no")
if nA:
    print("rebound0-nA: truthy")
else:
    print("rebound0-nA: falsy")

# direct-shape guards at module level
d2 = {}
d2["f"] = False
d2["n"] = None
if d2["f"]:
    print("direct: truthy")
else:
    print("direct: falsy")
if d2["n"] is None:
    print("direct-none: yes")
else:
    print("direct-none: no")
'''

EXPECT_GLOBAL_READ = (
    "xA: falsy\n"
    "not-xA: true\n"
    "xA-eq0: true\n"
    "chain-yA: falsy\n"
    "tA: truthy\n"
    "nA-is: yes\n"
    "nA-is-print: True\n"
    "xA-repr: False\n"
    "nA-repr: None\n"
    "sA-fstring: ab\n"
    "xbA-eq: true\n"
    "xbA-eq9: false\n"
    "mut-mA: falsy\n"
    "shadow-xA: truthy\n"
    "shadow-xA-repr: 5\n"
    "rebound-xA: truthy\n"
    "rebound-xA-repr: 7\n"
    "rebound-xA-is: no\n"
    "rebound0-nA-is: no\n"
    "rebound0-nA: falsy\n"
    "direct: falsy\n"
    "direct-none: yes\n"
)

# Test 22 (2026-12-14) is the FUNCTION-read half of the module-level global
# shape test 21 pins: a FUNCTION reading a toplevel global bound from a dict
# read answered truthiness / `not` / `== 0` / `is None` / the `-> bool` return
# off the box's ADDRESS, because functions are lowered BEFORE `_toplevel`, so
# at function-lowering time the toplevel store that propagates the record to
# the NAME has not run in emission order (and `FuncState` swaps the records to
# an empty per-function table). This is the function-read global dict-read
# truthiness bug (filed from the part7-part3 fourteenth round, fixed here,
# its doc deleted with the fix). The fix seeds the
# dict-read gate records the toplevel `name = d[k]` bind would leave on the
# NAME before any function is lowered (`_gmp_seed_global_dict_read_records`),
# and `_lie_global_window` falls back to that seed when the per-scope lookup
# misses. Measured pre-fix wrong answers (with the seed scan temporarily
# disabled, reference-compiled vs
# CPython): `fn-xA: truthy`, `fn-not-xA: false`, `fn-xA-eq0: false`,
# `fn-nA-is: no`, `ret: True`, `setter-before: no` (CPython: falsy / true /
# true / yes / False / yes). The reprs (`fn-xA-repr: False`), the True read
# (`fn-tA: truthy`), the untyped-arg escape (`arg: falsy`), the toplevel-rebind
# guard (`rebound: truthy`), the setter-after guard (`setter-after: no`) and
# the direct shapes were correct before and must keep passing.
#
# The doc's design also cleared the seed on an assignment-store inside any
# function body; that clear was MEASURED and DROPPED -- the gate's consumers
# answer off the WORD through a TOTAL runtime kind function, so the gate is
# correct for whatever word the field holds at call time, and the
# call-order-blind clear only LOST fixes (the getter-before-setter shape
# `setter-before` answered `no` pre-fix and with the clear, `yes` without it).
# Guard (b) pins both orders: the reader before the setter sees the None box
# (yes), the reader after sees the setter's value (no).
SRC_FN_GLOBAL_READ = '''
d = {}
d["f"] = False
d["t"] = True
d["n"] = None
xA = d["f"]
tA = d["t"]
nA = d["n"]

def probes():
    if xA:
        print("fn-xA: truthy")
    else:
        print("fn-xA: falsy")
    if not xA:
        print("fn-not-xA: true")
    else:
        print("fn-not-xA: false")
    if xA == 0:
        print("fn-xA-eq0: true")
    else:
        print("fn-xA-eq0: false")
    if nA is None:
        print("fn-nA-is: yes")
    else:
        print("fn-nA-is: no")
    print("fn-xA-repr:", xA)
    print("fn-nA-repr:", nA)
    if tA:
        print("fn-tA: truthy")
    else:
        print("fn-tA: falsy")

probes()

def ret_bool() -> bool:
    return xA

print("ret:", ret_bool())

def takes(v):
    if v:
        print("arg: truthy")
    else:
        print("arg: falsy")

takes(xA)

# guard (a): a toplevel rebind after the read -- last-bind-wins: the name's
# settled value is the rebind, not a read's word, so it is not seeded and the
# function read answers off the field (the rebind's value at call time)
rB = d["f"]
rB = 7
def read_rB():
    if rB:
        print("rebound: truthy")
    else:
        print("rebound: falsy")
    print("rebound-repr:", rB)
read_rB()

# guard (b): a function that ASSIGNS the global. The seed survives (the
# function-store clear was measured unnecessary), and the gate answers off
# the word the field holds at call time: the reader before the setter sees
# the None box (yes), the reader after sees the setter's value (no).
nB = d["n"]
def setter():
    global nB
    nB = d["t"]
def read_nB():
    if nB is None:
        print("setter-before: yes")
    else:
        print("setter-before: no")
def read_nB2():
    if nB is None:
        print("setter-after: yes")
    else:
        print("setter-after: no")
read_nB()
setter()
read_nB2()

# guard (c): direct shapes at module level (already correct pre-fix)
if d["f"]:
    print("direct: truthy")
else:
    print("direct: falsy")
if d["n"] is None:
    print("direct-none: yes")
else:
    print("direct-none: no")
'''

EXPECT_FN_GLOBAL_READ = (
    "fn-xA: falsy\n"
    "fn-not-xA: true\n"
    "fn-xA-eq0: true\n"
    "fn-nA-is: yes\n"
    "fn-xA-repr: False\n"
    "fn-nA-repr: None\n"
    "fn-tA: truthy\n"
    "ret: False\n"
    "arg: falsy\n"
    "rebound: truthy\n"
    "rebound-repr: 7\n"
    "setter-before: yes\n"
    "setter-after: no\n"
    "direct: falsy\n"
    "direct-none: yes\n"
)

# A handler-BODY rebind of the forced exception binding (test 24), measured
# 2026-12-13/15 (reference-compiled vs CPython): `except ... as e:` forces
# `e`'s static type to `char *` (the caught message) for the handler body's
# extent, and an assignment inside the body does not retype it — so after
# `e = d["f"]` the slot holds the stored False's bool BOX pointer cast to
# `char *`, and truthiness (`if e:`, `not e`) took the `mojo_truthy_cstr` arm
# (non-NULL, non-empty header bytes read truthy) instead of the dict-read
# record's `mojo_truthy_word` dispatch. The repr/`is None` consumers already
# answered correctly, and the caught-object bind itself (test 12) is a guard.
SRC_EXCEPT_REBIND = '''
d = {}
d["f"] = False
d["n"] = None
d["z"] = 0
d["o"] = 1
d["s"] = "nonempty"
d["e"] = ""

def probes():
    try:
        raise ValueError("boom")
    except ValueError as e:
        e = d["f"]
        if e:
            print("exc-rebind: truthy")
        else:
            print("exc-rebind: falsy")
        print("exc-rebind-repr:", e)
        if e is None:
            print("exc-rebind-isnone: yes")
        else:
            print("exc-rebind-isnone: no")
        if not e:
            print("exc-rebind-not: true")
        else:
            print("exc-rebind-not: false")
    try:
        raise ValueError("boom")
    except ValueError as e:
        v = d["f"]
        e = v
        if e:
            print("exc-chain: truthy")
        else:
            print("exc-chain: falsy")
    try:
        raise ValueError("boom")
    except ValueError as e:
        e = d["n"]
        if e:
            print("exc-none: truthy")
        else:
            print("exc-none: falsy")
        if e is None:
            print("exc-none-isnone: yes")
        else:
            print("exc-none-isnone: no")
    try:
        raise ValueError("boom")
    except ValueError as e:
        e = d["z"]
        if e:
            print("exc-zero: truthy")
        else:
            print("exc-zero: falsy")
        e = d["o"]
        if e:
            print("exc-one: truthy")
        else:
            print("exc-one: falsy")
        e = d["s"]
        if e:
            print("exc-str: truthy")
        else:
            print("exc-str: falsy")
        e = d["e"]
        if e:
            print("exc-empty: truthy")
        else:
            print("exc-empty: falsy")

probes()
'''

EXPECT_EXCEPT_REBIND = (
    "exc-rebind: falsy\n"
    "exc-rebind-repr: False\n"
    "exc-rebind-isnone: no\n"
    "exc-rebind-not: true\n"
    "exc-chain: falsy\n"
    "exc-none: falsy\n"
    "exc-none-isnone: yes\n"
    "exc-zero: falsy\n"
    "exc-one: truthy\n"
    "exc-str: truthy\n"
    "exc-empty: falsy\n"
)


# Test 23 (2026-12-15) is the scalar-DOUBLE dict-read global half: a dict
# whose recorded value type is scalar `double` answers a subscript through
# the typed accessor (`mojo_dict_subscript_double`) returning a C `double`,
# but Phase 1.7 typed a module global bound to that read as the `int64_t`
# box slot (the dict value table was filled only after the global scan, and
# `_quick_type` did not consult it there). The store truncated the double to
# an int (`(int64_t)1.5` = 1), so print spelled `1`, `== 1.5` was false at
# module level and in a function. The bind is now deferred until the dict
# value table is filled, and a global double field survives the read. The
# direct-double-literal guard and the mixed-domain boxed-path guard (test 21
# covers the same shape) pin the boundaries; expected answers are CPython's.
SRC_DOUBLE_GLOBAL_READ = '''
d = {}
d["x"] = 1.5
xA = d["x"]
print(xA)
if xA == 1.5:
    print("eq: true")
else:
    print("eq: false")
if xA == 9.0:
    print("eq9: true")
else:
    print("eq9: false")
def f():
    if xA == 1.5:
        print("fn-eq: true")
    else:
        print("fn-eq: false")
    print("fn-x:", xA)
f()
yA = xA
print("yA:", yA)
if yA == 1.5:
    print("yA-eq: true")
else:
    print("yA-eq: false")

# function-filled dict: the store-hit join reaches the deferred bind too
df = {}
def fill():
    df["x"] = 2.5
fill()
zA = df["x"]
print("zA:", zA)
if zA == 2.5:
    print("zA-eq: true")
else:
    print("zA-eq: false")
def fz():
    if zA == 2.5:
        print("fz-eq: true")
    else:
        print("fz-eq: false")
fz()

# direct double-literal global guard
litA = 1.5
print("lit:", litA)
if litA == 1.5:
    print("lit-eq: true")
else:
    print("lit-eq: false")
def flit():
    if litA == 1.5:
        print("flit-eq: true")
    else:
        print("flit-eq: false")
flit()

# mixed-domain dict takes the boxed path and stays correct
dm = {}
dm["f"] = False
dm["x"] = 1.5
xm = dm["x"]
print("xm:", xm)
if xm == 1.5:
    print("xm-eq: true")
else:
    print("xm-eq: false")
'''

EXPECT_DOUBLE_GLOBAL_READ = (
    "1.5\n"
    "eq: true\n"
    "eq9: false\n"
    "fn-eq: true\n"
    "fn-x: 1.5\n"
    "yA: 1.5\n"
    "yA-eq: true\n"
    "zA: 2.5\n"
    "zA-eq: true\n"
    "fz-eq: true\n"
    "lit: 1.5\n"
    "lit-eq: true\n"
    "flit-eq: true\n"
    "xm: 1.5\n"
    "xm-eq: true\n"
)

# Test 25 (2026-12-15) is the no-dict integer-None case:
#   [1 for n in [0, 7] if n is None]
# measured `[1]` where CPython prints `[]`. The comprehension/loop target is
# a plain integer word, and the `is None` lowering had no box or maybe-none
# fact for it, so it fell to the generic word compare against
# `mojo_box_word(mojo_box_none())` -- the bare 0 -- making the integer 0
# equal to None. Pinned on the comprehension target, the `for` target, a
# range target and a bound integer list, with the is-not-None direction too.
SRC_INT_ZERO_NONE = '''
def probes():
    print("nodict-none:", [1 for n in [0, 7] if n is None])
    print("nodict-not-none:", [1 for n in [0, 7] if n is not None])
    print("for-none:", [n is None for n in [0, 7]])
    print("range-none:", [1 for i in range(3) if i is None])
    xs = [0, 7]
    print("named-list-none:", [1 for n in xs if n is None])
    print("named-list-not-none:", [1 for n in xs if n is not None])
    print("enum-none:", [i is None for i, v in enumerate(xs)])
    for i, v in enumerate(xs):
        print("enum-stmt:", i is None)
    for i in range(3):
        print("range-stmt:", i is None)
probes()
'''

EXPECT_INT_ZERO_NONE = (
    "nodict-none: []\n"
    "nodict-not-none: [1, 1]\n"
    "for-none: [False, False]\n"
    "range-none: []\n"
    "named-list-none: []\n"
    "named-list-not-none: [1, 1]\n"
    "enum-none: [False, False]\n"
    "enum-stmt: False\n"
    "enum-stmt: False\n"
    "range-stmt: False\n"
    "range-stmt: False\n"
    "range-stmt: False\n"
)

# Test 27 (2026-12-15) is the globcompiled gate job's exact shape: a local
# bound from an erased-pointer call result (`m = rx.search(s)`), whose None
# is the bare NULL word. The integer fold took the C type `int64_t` as
# plain-integer proof and answered "not None" for the NULL match, so every
# recursive glob came back empty; the dyn-word kind read then answered the
# same on the carried record. Both must keep the word compare.
SRC_ERASED_CALL_NONE = '''
import re

def search_of(p, s):
    if s == "x":
        return None
    return p

def probes():
    rx = re.compile("a")
    m = rx.search("b")
    print("re-local-none:", m is None)
    m2 = rx.search("a")
    print("re-local-hit:", m2 is None)
    mu = search_of(rx, "x")
    print("ut-local-none:", mu is None)

probes()
'''

EXPECT_ERASED_CALL_NONE = (
    "re-local-none: True\n"
    "re-local-hit: False\n"
    "ut-local-none: True\n"
)

# Test 26 (2026-12-15) is the dict-values None-kind loss
# (its doc was deleted with this fix): a comprehension/for over
# `d.values()` of a mixed dict read each slot with the plain int accessor
# -- the value-list temp carried no slot-kinds mark -- so a stored None
# arrived as the bare 0, the same word as the integer 0, and the iteration
# could not tell them apart. Measured pre-fix (reference-compiled):
# `dictvals: []` and `dictvals-none: [0, 0, 7]` where CPython prints
# `[None]` and `[0, 7]`; the `for` statement over the same list missed the
# None too (`forvals: []`). The all-int `h = {...}` block is the fix's own
# guard: a homogeneous domain's single accessor is exact and must stay
# that way (the containers/19 paths depend on it).
SRC_DICT_VALUES_NONE = '''
def probes():
    d = {"a": 0, "b": None, "c": 7}
    print("dictvals:", [v for v in d.values() if v is None])
    print("dictvals-none:", [v for v in d.values() if v is not None])
    got = []
    for v in d.values():
        if v is None:
            got.append("GOTNONE")
    print("forvals:", got)
    h = {"p": 3, "q": 0, "r": 7}
    print("homo-none:", [v for v in h.values() if v is None])
    print("homo-not-none:", [v for v in h.values() if v is not None])
probes()
'''

EXPECT_DICT_VALUES_NONE = (
    "dictvals: [None]\n"
    "dictvals-none: [0, 7]\n"
    "forvals: ['GOTNONE']\n"
    "homo-none: []\n"
    "homo-not-none: [3, 0, 7]\n"
)


def run_case(name: str, src: str, expected: str) -> bool:
    print(f"{name}:")
    try:
        exe = compile_mojo_to_gimple_exe(src)
    except Exception as e:
        print(f"  FAIL: compilation raised: {str(e)[:300]}")
        return False
    try:
        r = run_captured([exe])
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
    ok = run_case("Test 7: the comptime-for range rebind (executed loop "
                  "off the element, empty loops off the stale word)",
                  SRC_CT_RANGE, EXPECT_CT_RANGE) and ok
    ok = run_case("Test 8: the comptime-for list / tuple-unpack / "
                  "reversed-range rebinds",
                  SRC_CT_LIST, EXPECT_CT_LIST) and ok
    ok = run_case("Test 9: the with-alias rebind (inside the block, "
                  "after it, and the bound-0 `is None`)",
                  SRC_WITH, EXPECT_WITH) and ok
    ok = run_case("Test 10: the with tuple-target and starred-slot "
                  "rebinds",
                  SRC_WITH_SHAPES, EXPECT_WITH_SHAPES) and ok
    ok = run_case("Test 11: the rebind-to-0 `is None` (assignment, "
                  "call result, augassign)",
                  SRC_REBIND_ZERO, EXPECT_REBIND_ZERO) and ok
    ok = run_case("Test 12: the except-bind guard (caught-object "
                  "consumers over a previously recorded name)",
                  SRC_EXCEPT_BIND, EXPECT_EXCEPT_BIND) and ok
    ok = run_case("Test 13: a renamed-word parameter (`int` -> `_kw_int`) "
                  "bound from dict reads",
                  SRC_KW, EXPECT_KW) and ok
    ok = run_case("Test 14: a walrus rebind of a dict-read name (truthiness, "
                  "repr, `is None` after rebind-to-0)",
                  SRC_WALRUS, EXPECT_WALRUS) and ok
    ok = run_case("Test 15: a match class-pattern positional capture that "
                  "rebinds a dict-read name (truthiness, repr, `is None`)",
                  SRC_MATCH_CAPTURE, EXPECT_MATCH_CAPTURE) and ok
    ok = run_case("Test 16: a bare match capture over a recorded dict-read "
                  "subject (declaration and record propagation)",
                  SRC_MATCH_BARE, EXPECT_MATCH_BARE) and ok
    ok = run_case("Test 17: the rebind marks under a `_c_names` redirect "
                  "(walrus, empty for-loop, assignment guard)",
                  SRC_REDIRECT_MARKS, EXPECT_REDIRECT_MARKS) and ok
    ok = run_case("Test 18: a `with ... as <C keyword>` alias store "
                  "(rename and record clear)",
                  SRC_WITH_KEYWORD, EXPECT_WITH_KEYWORD) and ok
    ok = run_case("Test 19: a recorded read ESCAPING (conditional return, "
                  "typed call argument, post-mutation) answers the value the "
                  "read produced",
                  SRC_ESCAPE, EXPECT_ESCAPE) and ok
    ok = run_case("Test 20: a recorded read's CONSUMERS (truthiness, `not`, "
                  "`is None`, `==`-double, repr, str) after the entry is "
                  "mutated answer the value the read produced, not the "
                  "entry's current one",
                  SRC_MUTATION, EXPECT_MUTATION) and ok
    ok = run_case("Test 21: a MODULE-LEVEL global bound from a dict read "
                  "(truthiness, `not`, `== 0`, `is None`, chain, mutation, "
                  "shadow-local and rebind guards)",
                  SRC_GLOBAL_READ, EXPECT_GLOBAL_READ) and ok
    ok = run_case("Test 22: a FUNCTION reading a toplevel global bound from "
                  "a dict read (truthiness, `not`, `== 0`, `is None`, the "
                  "`-> bool` return, the untyped-arg escape, the toplevel-"
                  "rebind and function-assign guards)",
                  SRC_FN_GLOBAL_READ, EXPECT_FN_GLOBAL_READ) and ok
    ok = run_case("Test 23: a single-double-value dict read bound to a "
                  "module global (print, `==`, function read, alias and "
                  "function-filled dict, plus the literal and mixed guards)",
                  SRC_DOUBLE_GLOBAL_READ, EXPECT_DOUBLE_GLOBAL_READ) and ok
    ok = run_case("Test 24: a handler-BODY rebind of the forced exception "
                  "binding (truthiness, `not`, repr, `is None`, chain, "
                  "None/0/1/str/empty rebinds)",
                  SRC_EXCEPT_REBIND, EXPECT_EXCEPT_REBIND) and ok
    ok = run_case("Test 25: a plain integer loop/comprehension target "
                  "(`is None` / `is not None` over 0 and 7, no dict)",
                  SRC_INT_ZERO_NONE, EXPECT_INT_ZERO_NONE) and ok
    ok = run_case("Test 26: `d.values()` over a mixed dict keeps the None "
                  "slot's kind (comprehension, for statement, and the "
                  "homogeneous all-int guard)",
                  SRC_DICT_VALUES_NONE, EXPECT_DICT_VALUES_NONE) and ok
    ok = run_case("Test 27: a local bound from an erased-pointer call "
                  "result (`m = rx.search(s)`) keeps the word compare for "
                  "`is None` (globcompiled)",
                  SRC_ERASED_CALL_NONE, EXPECT_ERASED_CALL_NONE) and ok
    print("\n" + "=" * 60)
    if ok:
        print("All read-source propagation cases passed.")
    else:
        print("FAILURES: the read-source record did not reach the bound name.")
    print("=" * 60)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())