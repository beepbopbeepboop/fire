#!/usr/bin/env python3
"""Regression pin: the comptime match fast path must not guess an arm.

`_gen_stmt_MatchStmt` (`mojo/backend_gimple/emit_stmts.py`) opens with a
compile-time fast path: when the subject folds to a constant it decides
every case at compile time and emits one body. Measured 2026-12-13
(reference-compiled vs the interpreter; the CODEGEN match
comptime-propagated-subject capture bug, filed the same day and fixed
here):

- A bare capture in front of a wildcard printed `rest`: the fast path
  knew only wildcard / evaluable-pattern / dotted-member shapes, a
  capture matched none of them, and its no-match fallback emitted the
  wildcard arm -- so `case v:` never bound and never ran. This held for
  EVERY constant subject spelling: a runtime local constant-propagated
  into `_comptime_vals` (`n = 7`), a literal (`match 7:`), and a true
  comptime binding (`comptime N = 7`) alike.
- A capture after a value alternative (`case 1, other:` over 5) printed
  `rest` for the same reason.
- A bound-name pattern (`case limit:` over a parameter) printed `rest`:
  the pattern does not fold, so the fast path skipped the case instead
  of declining.
- A proven pattern with an undecidable guard (`case 7 if x > 0:`) printed
  `rest` for both guard values: the undecidable-guard break fell into
  the same wildcard fallback.
- A dotted pattern over a dtype subject (`match DType.float32: case
  .float16:` first) printed `f16`: dotted/member patterns matched
  permissively, first case wins, whatever the dtype.

The fix makes the fast path a proof procedure: it resolves the subject
against the comptime bindings MINUS the constant-propagated runtime
locals (`_comptime_propagated`, the BUG-2026-035 record), walks the
cases in order, and either proves the arm the runtime lowering would
take (value patterns decided by the folder's own `subject == pattern`
fold -- the arm that also compares DType spellings by name -- and a
guard proven true), proves no arm matches, or DECLINES and leaves the
match to the runtime lowering. Captures, class patterns, undecidable
patterns/guards and non-dtype dotted patterns all decline.

Each case below FAILS on the pre-fix source with the measured wrong
answer noted above it, and passes after. Expected answers are the
interpreter's (`python3 fire.py run`, measured 2026-12-13) except the
dtype case, whose oracle is dtype identity itself.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

# Pre-fix: `rest`. Expected: the interpreter's `cap 7`.
SRC_PROPAGATED_CAPTURE = '''
def f():
    n = 7
    match n:
        case v:
            print("cap", v)
        case _:
            print("rest")
f()
'''
EXPECT_PROPAGATED_CAPTURE = "cap 7\n"

# Pre-fix: `rest` (same fast-path guess over a literal subject).
SRC_LITERAL_CAPTURE = '''
def f():
    match 7:
        case v:
            print("cap", v)
        case _:
            print("rest")
f()
'''
EXPECT_LITERAL_CAPTURE = "cap 7\n"

# Pre-fix: `rest` (same guess over a true comptime binding's subject).
SRC_COMPTIME_CAPTURE = '''
comptime N = 7
def f():
    match N:
        case v:
            print("cap", v)
        case _:
            print("rest")
f()
'''
EXPECT_COMPTIME_CAPTURE = "cap 7\n"

# Pre-fix: `rest`. The capture is the second alternative; the first
# (value 1) does not match 5, so `other` must bind.
SRC_OR_CAPTURE = '''
def f():
    n2 = 5
    match n2:
        case 1, other:
            print("low", other)
        case _:
            print("rest")
f()
'''
EXPECT_OR_CAPTURE = "low 5\n"

# Pre-fix: `rest`, `rest`. A bound name is a value pattern (compared
# with ==, per `formal.diagnostics.match_pattern_kind`'s "name" kind),
# and the parameter does not fold, so the fast path must decline.
SRC_BOUND_NAME = '''
def f(limit):
    n = 7
    match n:
        case limit:
            print("eq")
        case _:
            print("rest")
f(7)
f(8)
'''
EXPECT_BOUND_NAME = "eq\nrest\n"

# Pre-fix: `rest`, `rest`. The guard does not fold, so the fast path
# must decline rather than fall into its wildcard fallback.
SRC_GUARD_UNDECIDABLE = '''
def f(x):
    match 7:
        case 7 if x > 0:
            print("seven-pos")
        case _:
            print("rest")
f(1)
f(0)
'''
EXPECT_GUARD_UNDECIDABLE = "seven-pos\nrest\n"

# Pre-fix: `f16` (the first dotted case matched permissively).
SRC_DTYPE_DOTTED = '''
def f():
    match DType.float32:
        case .float16:
            print("f16")
        case .float32:
            print("f32")
        case _:
            print("rest")
f()
'''
EXPECT_DTYPE_DOTTED = "f32\n"

# Guards that already answered correctly pre-fix and must not move:
# literal patterns over a propagated local, over a literal, an
# arithmetic value pattern over a comptime binding, a negative literal,
# a capture with a false guard, a lone capture, and no-match-no-wildcard.
SRC_CONTROLS = '''
comptime SHIFT = 6
def f():
    n = 2
    match n:
        case 1:
            print("one")
        case 2:
            print("two")
        case _:
            print("rest")
    match 7:
        case 8:
            print("eight")
        case 7:
            print("seven")
        case _:
            print("rest")
    match 7:
        case SHIFT + 1:
            print("hit")
        case _:
            print("rest")
    match -1:
        case -1:
            print("neg")
        case _:
            print("rest")
    match 7:
        case v if v > 10:
            print("big", v)
        case _:
            print("rest")
    n2 = 7
    match n2:
        case v:
            print("cap", v)
    match 7:
        case 1:
            print("one2")
        case 2:
            print("two2")
    print("after")
f()
'''
EXPECT_CONTROLS = (
    "two\n"
    "seven\n"
    "hit\n"
    "neg\n"
    "rest\n"
    "cap 7\n"
    "after\n"
)

# Tests 9-14: a bool-valued subject captured by a bare `case v:` printed
# as the int `1`/`0` (measured 2026-12-14, reference-compiled vs the
# interpreter; the bool-literal-subject repr bug filed by the fast-path
# round above and fixed here). The capture arm
# declared the variable with the subject's LOWERED type -- plain `int`
# for a bool literal (`_lower_BoolLiteral`) and for a `bool(x)` call --
# and never took the `_bool_valued` record every assignment store takes,
# so the repr consumers saw an int local holding `1`. The fix records
# the capture like any other name binding (`_record_bool_valued`, whose
# quick-type test now also consults the shared `is_python_bool_expr`
# predicate, which is what sees a local rebound from int to a bool).
# The declaration keeps the lowered wide type, so a later rebind of the
# capture to an int widens and clears the mark (test 13), exactly as a
# plain bool local's does. Test 14 pins the same predicate arm at the
# assignment-copy site the helper serves.

# Pre-fix: `cap 1`.
SRC_BOOL_LITERAL_CAPTURE = '''
def f():
    match True:
        case v:
            print("cap", v)
        case _:
            print("rest")
f()
'''
EXPECT_BOOL_LITERAL_CAPTURE = "cap True\n"

# Pre-fix: `cap 0`, `rest`, `cap 0`. A guard on the capture decides on
# the captured value itself. (Distinct capture names per match: a name
# this backend has already bound reads as a value pattern, per test 5.)
SRC_BOOL_LITERAL_FALSE_AND_GUARD = '''
def f():
    match False:
        case a:
            print("capfalse", a)
        case _:
            print("rest")
    match True:
        case b if b:
            print("guard-true", b)
        case _:
            print("rest")
    match False:
        case c if c:
            print("guard-false", c)
        case _:
            print("rest")
f()
'''
EXPECT_BOOL_LITERAL_FALSE_AND_GUARD = "capfalse False\nguard-true True\nrest\n"

# Pre-fix: `cap 1` (a `bool(x)` call lowers to a plain int temp).
SRC_BOOL_CALL_CAPTURE = '''
def f():
    match bool(1):
        case v:
            print("cap", v)
        case _:
            print("rest")
f()
'''
EXPECT_BOOL_CALL_CAPTURE = "cap True\n"

# Pre-fix: `direct True`, `copy True`, `cap 1`. The subject local was
# rebound from int to a bool, so it keeps an `int64_t` slot: its own
# print is right via `_bool_valued`, but the capture lost the mark
# because `_record_bool_valued`'s quick-type test answers `int64_t`
# for the name (the assignment copy already answered correctly).
SRC_REBOUND_BOOL_SUBJECT = '''
def f():
    b = 5
    b = True
    print("direct", b)
    v = b
    print("copy", v)
    match b:
        case w:
            print("cap", w)
f()
'''
EXPECT_REBOUND_BOOL_SUBJECT = "direct True\ncopy True\ncap True\n"

# Pre-fix: `cap 1`, then `rebound 5` was already right (the int
# declaration). The capture must print as a bool AND the rebind to an
# int must clear the mark and keep the value.
SRC_CAPTURE_THEN_REBIND_INT = '''
def f():
    match True:
        case v:
            print("cap", v)
            v = 5
            print("rebound", v)
        case _:
            print("rest")
f()
'''
EXPECT_CAPTURE_THEN_REBIND_INT = "cap True\nrebound 5\n"

# A capture rebind to a wider or different kind must not truncate into
# the subject-typed slot the capture declared (CODEGEN_match_capture_
# rebind_truncates): an int capture rebound to a bigint or a str, a
# bool-local capture rebound to int or str, each read BEFORE the rebind
# as well as after. Pre-fix these printed the 32-bit truncation, a raw
# address, or the bool word for the str value.
SRC_CAPTURE_REBIND_WIDER = '''
def f_bigint():
    match 7:
        case v:
            v = 3000000000
            print("bigint", v)
def f_int_str():
    match 7:
        case v:
            print("cap", v)
            v = "hi"
            print("str", v)
def f_bool_int():
    b = True
    match b:
        case v:
            v = 5
            print("boolint", v)
def f_bool_str():
    b = True
    match b:
        case v:
            print("capb", v)
            v = "hi"
            print("boolstr", v)
f_bigint()
f_int_str()
f_bool_int()
f_bool_str()
'''
EXPECT_CAPTURE_REBIND_WIDER = (
    "bigint 3000000000\n"
    "cap 7\nstr hi\n"
    "boolint 5\n"
    "capb True\nboolstr hi\n"
)

# A plain bool local copied to another local that is then rebound to a str
# printed the int `1` before the rebind (CODEGEN_bool_copy_then_str_rebind_
# prints_int): the copy contributed no scalar kind to `mixed_scalar_locals`
# (only the bool literal did), so the destination read as str-only and the
# bool store was cast to `char *`. The bool-annotated parameter spelling is
# the same defect through the `_Bool` quick-type arm.
# Pre-fix: `cap 1`, `v hi`, `pcap 1`, `pv hi`.
SRC_BOOL_COPY_THEN_STR_REBIND = '''
def f():
    b = True
    v = b
    print("cap", v)
    v = "hi"
    print("v", v)
def g(b: bool):
    v = b
    print("pcap", v)
    v = "hi"
    print("pv", v)
f()
g(True)
'''
EXPECT_BOOL_COPY_THEN_STR_REBIND = "cap True\nv hi\npcap True\npv hi\n"

# Guards that already answered correctly pre-fix and must not move: an
# int-literal capture, `int(True)` (an int, prints `1`), bool local /
# annotated / unannotated-parameter captures (True and False), a dict
# subscript capture (the boxed word's runtime repr decides), and a
# bool-literal subject decided by value patterns.
SRC_BOOL_CAPTURE_CONTROLS = '''
def f_ann(b: bool):
    match b:
        case v:
            print("ann", v)
def f_unann(b):
    match b:
        case v:
            print("unann", v)
def f():
    match 7:
        case i1:
            print("intcap", i1)
    match int(True):
        case i2:
            print("intcall", i2)
    b = True
    match b:
        case lv:
            print("local", lv)
    f_ann(False)
    f_unann(False)
    f_unann(True)
    d = {"k": False}
    match d["k"]:
        case dv:
            print("dictcap", dv)
    match True:
        case 1:
            print("one")
        case _:
            print("rest")
f()
'''
EXPECT_BOOL_CAPTURE_CONTROLS = (
    "intcap 7\n"
    "intcall 1\n"
    "local True\n"
    "ann False\n"
    "unann False\n"
    "unann True\n"
    "dictcap False\n"
    "one\n"
)

# A scalar local copied to another local that is then rebound to a str printed
# the copy wrong (CODEGEN_scalar_local_copy_then_rebind_unboxed): the copy
# `v = n` contributed no scalar kind to `mixed_scalar_locals` because `n`
# quick-typed only as the ambiguous int64_t fallback, so `v` read as str-only,
# was declared `char *`, and the first print read n's integer word as a
# pointer (0 -> None, negative -> SIGSEGV, a rebound bool -> 1).
# Pre-fix: `cap None\nv hi\n`, SIGSEGV (exit 139), `cap 1\nv hi\n`.
SRC_SCALAR_COPY_THEN_STR_REBIND = '''
def f_zero():
    n = 0
    v = n
    print("cap", v)
    v = "hi"
    print("v", v)
def f_neg():
    n = -3
    v = n
    print("cap", v)
    v = "hi"
    print("v", v)
def f_bool():
    b = 5
    b = True
    v = b
    print("cap", v)
    v = "hi"
    print("v", v)
f_zero()
f_neg()
f_bool()
'''
EXPECT_SCALAR_COPY_THEN_STR_REBIND = (
    "cap 0\nv hi\n"
    "cap -3\nv hi\n"
    "cap True\nv hi\n"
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
    ok = run_case("Test 1: capture over a constant-propagated local "
                  "subject, wildcard after", SRC_PROPAGATED_CAPTURE,
                  EXPECT_PROPAGATED_CAPTURE) and ok
    ok = run_case("Test 2: capture over a literal subject, wildcard "
                  "after", SRC_LITERAL_CAPTURE,
                  EXPECT_LITERAL_CAPTURE) and ok
    ok = run_case("Test 3: capture over a comptime-bound subject, "
                  "wildcard after", SRC_COMPTIME_CAPTURE,
                  EXPECT_COMPTIME_CAPTURE) and ok
    ok = run_case("Test 4: capture as a later or-alternative",
                  SRC_OR_CAPTURE, EXPECT_OR_CAPTURE) and ok
    ok = run_case("Test 5: bound-name (value) pattern over a "
                  "constant-propagated subject", SRC_BOUND_NAME,
                  EXPECT_BOUND_NAME) and ok
    ok = run_case("Test 6: proven pattern, undecidable guard",
                  SRC_GUARD_UNDECIDABLE, EXPECT_GUARD_UNDECIDABLE) and ok
    ok = run_case("Test 7: dotted patterns over a dtype subject "
                  "(identity, not first-wins)", SRC_DTYPE_DOTTED,
                  EXPECT_DTYPE_DOTTED) and ok
    ok = run_case("Test 8: controls (literal patterns, arithmetic "
                  "pattern, false-guard capture, lone capture, "
                  "no-match)", SRC_CONTROLS, EXPECT_CONTROLS) and ok
    ok = run_case("Test 9: capture over a bool-literal subject",
                  SRC_BOOL_LITERAL_CAPTURE,
                  EXPECT_BOOL_LITERAL_CAPTURE) and ok
    ok = run_case("Test 10: bool-literal False capture and guards on "
                  "the capture", SRC_BOOL_LITERAL_FALSE_AND_GUARD,
                  EXPECT_BOOL_LITERAL_FALSE_AND_GUARD) and ok
    ok = run_case("Test 11: capture over a bool(x) call subject",
                  SRC_BOOL_CALL_CAPTURE,
                  EXPECT_BOOL_CALL_CAPTURE) and ok
    ok = run_case("Test 12: rebound-bool ident subject (direct, copy, "
                  "capture)", SRC_REBOUND_BOOL_SUBJECT,
                  EXPECT_REBOUND_BOOL_SUBJECT) and ok
    ok = run_case("Test 13: bool-literal capture then rebind to int",
                  SRC_CAPTURE_THEN_REBIND_INT,
                  EXPECT_CAPTURE_THEN_REBIND_INT) and ok
    ok = run_case("Test 14: bool-capture controls (int capture, "
                  "int(True), local/annotated/unannotated params, "
                  "dict subscript, value pattern)",
                  SRC_BOOL_CAPTURE_CONTROLS,
                  EXPECT_BOOL_CAPTURE_CONTROLS) and ok
    ok = run_case("Test 15: capture rebind to a wider/different kind "
                  "(bigint and str over an int capture, int and str "
                  "over a bool-local capture)",
                  SRC_CAPTURE_REBIND_WIDER,
                  EXPECT_CAPTURE_REBIND_WIDER) and ok
    ok = run_case("Test 16: bool copied to a local then rebound to str "
                  "(local and bool-annotated parameter)",
                  SRC_BOOL_COPY_THEN_STR_REBIND,
                  EXPECT_BOOL_COPY_THEN_STR_REBIND) and ok
    ok = run_case("Test 17: scalar local copied to a local then rebound "
                  "to str (int 0, negative int, rebound bool)",
                  SRC_SCALAR_COPY_THEN_STR_REBIND,
                  EXPECT_SCALAR_COPY_THEN_STR_REBIND) and ok
    print("\n" + "=" * 60)
    if ok:
        print("All comptime-match fast-path cases passed.")
    else:
        print("FAILURES: a match case above answered wrong.")
    print("=" * 60)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
