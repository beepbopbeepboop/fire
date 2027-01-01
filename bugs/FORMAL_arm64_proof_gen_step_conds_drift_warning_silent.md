# FORMAL: check_step_conds's drift WARNING is dead — sorted() over mixed None/int masks raises TypeError, swallowed by the blanket except

Filed 2026-12-31 by the bug-formal-arm64-proof-gen-unclosed-lib lane while
building that lane's regression test for the unclosed `lib/ProofLib.lean`
read in the same function (whose doc was deleted with that fix). That test
first used the drift WARNING as its non-vacuity signal — "the read happened,
because the synthetic drift printed a warning" — and NOTHING printed. The
unclosed-read test now proves the read through a patch-and-restore seam on
`_decoder_branch_conds` instead, and its docstring names this doc; the
WARNING's own fixture (below) is what the next round turns into this bug's
pin.

## What was run

A probe over the generator's own pieces, pure Python, no Lean:

    python3 - <<'EOF'
    import formal.arm64_proof_gen as G
    print("None-mask entries in _STEP_CONDS:",
          [p for p in G._STEP_CONDS if p[0] is None])
    src = ("def arm64_step (insn : UInt32) (s : Arm64State) : "
           "Option Arm64State :=\n"
           "  if (insn &&& 0xfeed0000) = 0xfeed0000 then\n"
           "    some s\n"
           "  else\n"
           "    none\n")
    conds = G._decoder_branch_conds(src)          # parses fine
    want = {(m, b) for m, b in conds}
    have = {(m, b) for m, b in G._STEP_CONDS}
    print("missing sorted:", sorted(want - have))  # fine: one int pair
    try:
        sorted(have - want)
    except TypeError as e:
        print("extra sorted: TypeError:", e)       # <-- the defect
    EOF

and `check_step_conds(path)` on a synthetic model file carrying exactly that
one fabricated branch, under a stdout capture: nothing printed, and the
function returned `None` as if all were well.

## What was seen

    None-mask entries in _STEP_CONDS: [(None, 3596551104)]
    missing sorted: [(4276944896, 4276944896)]
    extra sorted: TypeError: '<' not supported between instances of 'NoneType' and 'int'

So for a model that gained one branch the table does not carry — the exact
drift `check_step_conds` exists to name — the function parses the branch,
computes `missing` fine, then dies in `sorted(have - want)` because
`_STEP_CONDS` always carries the ret entry `(None, 0xd65f03c0)` (3596551104),
which stays in `have - want` unless the model side carries it too. The
function's outer `except Exception: return` swallows the TypeError and the
WARNING never prints: the membership drift is reported by NOTHING, to anyone.

## What was expected

The WARNING prints, naming the missing/extra branches — the function's own
docstring promises it ("Fail loudly if `_STEP_CONDS` has drifted from
`arm64_step`" ... "this turns the second half into one message that names the
branch that is missing"), and `tools/formal_isa_census.py`'s call site says
"Raising here is the point: a drifted `_STEP_CONDS` would answer LEAN from a
table the model no longer has" — though that tool asks for a RAISE this
function was never built to make (it prints and returns).

## The code

`formal/arm64_proof_gen.py`, `check_step_conds` (~line 25918):

    missing = sorted(want - have)
    extra = sorted(have - want)

`want`/`have` are sets of `(mask, base)` pairs whose `mask` is an `int` OR
`None` — the ret branch `insn = 0xd65f03c0` is `(None, 0xd65f03c0)`, spelled
that way by `_decoder_branch_conds` itself and carried in `_STEP_CONDS`.
`sorted()` compares tuples element-wise, and `None < int` is a `TypeError` in
Python 3. Any drift that leaves the None entry in EITHER difference list —
which is every drift that does not touch the ret branch identically on both
sides, i.e. the common case (a branch added to the model, or removed from the
table) — raises inside a `sorted()` call, and the blanket `except Exception`
around the whole body swallows it. The WARNING below is unreachable for that
drift class.

The same file already solves this in the sibling check: `audit_step_table`
(~line 10954) normalizes `None` to the full mask BEFORE comparing —
`model = [(full if m is None else m, b) ...]` with `full = 0xFFFFFFFF`, and
`(w & 0xFFFFFFFF) == b` is exactly `w == b`, so the normalization is
semantics-preserving — and it RAISES on drift. So drift is not entirely
unchecked (`audit_step_table` runs before `test_formal.py` generates
anything); what is dead is `check_step_conds`'s own membership message — the
one that names the branch — and with it the lenient path every
`_generate_arm64_model_proof` run and the ISA census go through.

## Exact next step

Make the two `sorted()` calls None-safe. Two shapes, one rule each — pick
one and keep it:

1. Normalize `None` to the full mask the way `audit_step_table` does, on
   BOTH sides, before the set difference. Note the WARNING's `_fmt` prints
   `"None"` for a None mask, so normalizing changes the message shape
   (`0xffffffff/0xd65f03c0` instead of `None/0xd65f03c0`) — decide whether
   that wording change is wanted, and keep the two checks' normalization the
   SAME rule so they cannot drift apart (that is the file's own stated worry:
   two readers of one model).
2. Keep the raw pairs and sort with a None-safe key, e.g.
   `key=lambda p: (p[0] is not None, p[0] or 0, p[1])`, which preserves the
   `"None"` message shape and orders deterministically.

Then consider the outer `except Exception: return`: it is what made this
silent, and at minimum the compare-and-print must not sit inside it (the
`OSError` guard for a missing model is deliberate and stays).

The pin: a synthetic model file carrying one fabricated branch — the exact
fixture in `test_formal_call_proof_gen.py`'s
`test_check_step_conds_closes_the_model_file_it_reads` part (2)
(`(insn &&& 0xfeed0000) = 0xfeed0000`, with the assert that the pair is
absent from `_STEP_CONDS`) — must produce a WARNING under a stdout capture
naming `0xfeed0000`. That test builds the fixture and asserts the
table-absence today; the new pin drops its patch-and-restore seam and asserts
the printed message instead. Pure Python, no Lean, no build.