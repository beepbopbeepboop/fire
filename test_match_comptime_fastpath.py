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

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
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
    print("\n" + "=" * 60)
    if ok:
        print("All comptime-match fast-path cases passed.")
    else:
        print("FAILURES: the comptime match fast path guessed an arm.")
    print("=" * 60)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
