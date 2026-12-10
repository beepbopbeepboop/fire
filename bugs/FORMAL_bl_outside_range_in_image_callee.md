# FORMAL: a `bl` to an in-image helper outside the export's range is refused as "OUTSIDE this export's own range"

Filed 2026-12-10, surfaced by the reachability fix for
`FORMAL_conditional_call_after_a_merge_is_falsely_refused` (that fix is correct;
this is the second, separate refusal it unmasked in the same two WIDENING
rows).

## What was run, what was seen

The two merge rows in `test_formal_proof_fuzz.py`'s `WIDENING` —
"a local in a condition" and "a second parameter in a condition" — expect a
proof on arm64 and still refuse, but the refusal is NOT the reachability one
(this doc's sibling).  It is the walk's CFG scope:

    universal theorem: CFG decomposition unsupported for this function shape, ...
    it is the call at 0x1000007d0 in main's own code, targeting 0x1000689dc
    (OUTSIDE this export's own range [#0x100000714, #0x10000092c)).
    The walk's CFG is the export's OWN range and it refuses any block of kind
    `bl`; the callee may well be in the image (measured: both csetval and
    branched call the same helper, outside either export's extent) but it is
    outside the range this walk certificates.

The callee `0x1000689dc` is a runtime helper in the image (same object file /
runtime, linked in), not a true extern/PLT.  It sits outside the export's
extent because the export is one function of several in the image.  The walk
scopes `_cfg_blocks`/`_unfollowable_calls` to `[func_entry, func_end)` and so
classifies the `bl` to it as "opaque" (out of image), refusing.

## Where the refusal lives

`formal/arm64_proof_gen.py`:
- `_bl_is_same_image_call` / `_unfollowable_calls` / `_callee_calls` all
  scope to `[func_entry, func_end)` (the export's range), so a `bl` to an
  in-image callee outside that range is "opaque".
- The refusal text is built at ~line 11421 (`_where` inside the export's
  range vs `OUTSIDE`).

## Expected

The merge rows should prove on arm64.  The walk should walk an in-image
callee outside the export's range (recurse into it, or classify it as
intralocal and model its straight-line leaf), rather than refusing.  The
x86_64 walk already discharges per block and proves these rows; arm64 should
agree.

## Next step

Decide the image scope: either (a) widen the walk's in-image test to the whole
code slice / runtime image (so an in-image callee is intralocal and recursed
into), or (b) keep the export scope but allow a `bl` to a callee that the
linker placed in the same image and that is a straight-line leaf, modelling
it as a leaf step instead of refusing.  Whichever, pin it by turning the two
merge rows green (they are the test) and keeping the `if n > 100: print(1)`
control refusing (its halt is a true extern, not an in-image helper).
