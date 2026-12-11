# FORMAL: a call after an `if`/`else` MERGE is refused as "behind a CONDITIONAL"

Filed 2026-12-09 while fixing the two-out-of-image-call count refusal (its doc
is deleted with that fix; the fix is the halt-at-the-first-call rule, and the
count is no longer a refusal). This is a different refusal, hit by that fix's
test run: the generator refuses a program whose out-of-image call is reached
for EVERY input, because the path to it crosses a source conditional that both
arms rejoin before the call.

## What was run, what was seen

`test_formal_proof_fuzz.py`'s `WIDENING` campaign, two rows it expects to be
PROVED on arm64:

    "a local in a condition":
        def main(n) -> Int:
            a = (n & 0xFFFF)
            b = (a + 3) & 0xFFFF
            if b > 100:
                c = b * 2
            else:
                c = b - 7
            print(c)
            return 0

    "a second parameter in a condition": the same shape with `m`.

Both refuse, and the refusal is the reachability one:

    universal theorem: the call at 0x… -> 0x… is the halt address, and it is
    behind a CONDITIONAL, so whether the run reaches it is a fact about the
    test input rather than about the CFG. …

The `print(c)` is AFTER the merge and runs on every input; the refusal is
false. `check_widening` reports `FAIL=2`, and it is reproducible on master
without this session's change — the two rows fail in
`_reached_without_a_condition`, which is unchanged here. (It was added by
`2b7e5ec86`; the rows predate it, in `05d95a441`.)

## Where the refusal lives

`formal/arm64_proof_gen.py::_reached_without_a_condition`. Its BFS carries
`(block, crossed)` and returns True only when the call's block is reachable on
a path that crosses NO source conditional. For an if/else merge that is
unsatisfiable: the condition's `cbz` sets `crossed` on BOTH edges, and the
merge is reached only from them. But the question the theorem's premise asks is
"does the run reach the call for every input?", and a merge block is reached
whatever way the condition goes.

## Expected

The two `WIDENING` rows generate an arm64 proof (`reaches_call_at_…`), as the
campaign says they should. Control: the conditional shapes the check is FOR —
`if n > 100: print(1)` and the two arms of `TWO_OPAQUE_CALLS` — must still
refuse, because there the call really is reached on only one path.

## Status (this session)

The reachability half is FIXED and committed (`155e48c59`, post-dominance in
`_reached_without_a_condition`).  Verified: the control `if n > 100: print(1)`
(with nothing after it) still refuses — the halt *is* `print(1)`, reached on
one path only — and `two calls out of the image` now proves on arm64 (the
halt is the first out-of-image call in address order, the runtime `getrlimit`
emitted before the conditional, reached on every path; the `print(1)` behind
the branch is past the halt).  `check_widening` went from FAIL=3 to FAIL=2.

The remaining 2 are the two merge rows themselves, and they refuse by a
*separate, pre-existing* limitation, not the reachability: the walk's CFG is
the export's OWN range and it refuses any block of kind `bl` whose callee is
in the image but outside the export's extent (the runtime helper the compiler
emits for the overflow check, outside either export's range).  The
reachability fix unmasked that second refusal; it was not the bug filed here.
That barrier has no bug doc of its own and needs its own fix (let the walk
walk an in-image callee outside the export's range, or scope the callee as
intralocal).  This doc should not be called closed until that barrier is
also gone, because the merge rows' expected "proof" is what this doc names.

## Next step

Replace "a path crosses no source conditional" with "every path reaches it":
a block post-dominates the entry when every path from the entry to a terminal
(RET / the halt address / a bounded stop) passes through it, and that is the
premise the `native_decide`'d theorem needs. Two cheap implementations, both
reusing the existing CFG:

1. reverse-CFG post-dominator sets over `_cfg_blocks` (intersection of
   successors' sets, iterated to a fixpoint), the call's block in it; or
2. keep the forward walk but carry, per block, whether it has been reached with
   `crossed` both False and True — a block reached on a condition-free path is
   the current yes, and the merge case needs the second half: every successor of
   every cbz that can reach the block still reaches it.

The false-refusal direction is permissive for soundness, so the fix can land
without touching the generated-proof shape: the answer only decides whether the
walk runs. Pin it by turning the two `WIDENING` rows green (they are the test),
and add a control that `if n > 100: print(1)` still refuses.
