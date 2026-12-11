# FORMAL: a `bl` to an in-image helper outside the export's range is refused as "OUTSIDE this export's own range"

Filed 2026-12-10, surfaced by the reachability fix for the
call-after-an-if/else-merge refusal (commit `155e48c59`; that fix is correct;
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

## Verified 2026-12-10 (the precise blocker, measured)

The callee `0x1000689dc` is **not** in the compiled object's code slice at all.
On the two merge-row fixtures (`a local in a condition`, `a second parameter in
a condition`), the object slice is only `0xa64` bytes (`0x100000680` +
`0xa64`); the callee sits at `base + 0x6835c` = `0x1000689dc`, i.e. it lives in
the **linked runtime image**, not the compiled object.  It is not in
`extern_calls` (those are the true externs `printf`/`fflush`/`getrlimit`), so it
is not a PLT/extern — it is a runtime helper the linker resolved into the image.
The walk (`_same_image_call_plan` → `_unfollowable_calls` → `_bl_is_same_image_call`)
scopes to `[func_entry, _walk_range(...))`, and `_walk_range` ends at the last
`RET` in the object slice (`0x10000092c`), so the callee is outside the range
the walk decomposes and is classified "opaque".  There is no runtime-helper
model and no runtime code available to the walk (the runtime library is not a
separate disassemblable file in this setup), so the doc's option (b) "model a
straight-line leaf" needs either the runtime image or a runtime-helper model —
both are outside what the walk currently has.  This is why the two merge rows
still refuse by *this* bug and not by the reachability one, and why the
reachability fix (committed) is correct while these two rows remain blocked.
