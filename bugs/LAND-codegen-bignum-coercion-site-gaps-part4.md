# LAND-codegen-bignum-coercion-site-gaps-part4: struct Int64 field bignum store is pinned lenient (exact round-trip)

Part 4 of 4 of the split replan of
`bugs/hard/LAND-codegen-bignum-coercion-site-gaps.md` (the LAND decision for
branch `work/bug-codegen-bignum-coercion-site-gaps`). The underlying sweep is
`bugs/mid/CODEGEN_bignum_coercion_site_gaps.md`.

## Goal

Record and pin the owner's decision for the struct-field coercion site: a
`struct`-shaped field store of a bignum keeps the **exact** value, and reading
it back returns that exact value — in the compiled path exactly as in CPython
and the interpreter. Nothing is truncated, saturated or refused.

## Current behaviour (measured on master, 2026-12-09)

The lenient behaviour this part pins is already on master (pinned with the
coercion-site fix from `work/bug-codegen-bignum-coercion-site-gaps`, commit
c4e54abe5). Re-measured: the named regression test below passes,
`PASS gimple_struct_field_bignum_lenient`. The sweep called this LENIENT:
real Mojo refuses an out-of-dtype value at the call site, but both engines
here store the exact box and read it back exactly, so nothing corrupts —
`p.f = 2**100` then read back is exact in CPython, the interpreter and the
compiled path. The recorded decision is to KEEP that leniency rather than
enforce a dtype contract that would change what the stdlib may store today;
this part exists so the decision is pinned by a test instead of left as an
accident.

## Acceptance

This program, compiled **and run**, prints exactly what CPython prints:

```python
class P:
    def __init__(self):
        self.f = 0

def main():
    p = P()
    p.f = 2 ** 100
    print(p.f)
    p.f = -(2 ** 100)
    print(p.f)
main()
```

i.e. the 101-digit value and its negation, character for character.

## Done when

`python3 -c "import test_gimple_runner as t; t.test_gimple_struct_int64_field_bignum_store_is_lenient_matches_cpython()"`

prints `PASS  gimple_struct_field_bignum_lenient`. Do **not** run all of
`test_gimple_runner.py`; this single function is the whole subject. Cost about
a few seconds, well under 1 GB. If it is already green the pinned behaviour
holds — delete this doc with a commit saying so; if it goes red, the store
site has started truncating and must be put back to the exact round-trip
below.

## Implementation notes

- The subject is the struct field-store path taken by `p.f = <bignum>` (the
  field is inferred from the `0` initializer, an Int64-shaped slot). The
  store must keep the value's dynamic kind (an 'I' box stays an 'I' box)
  rather than narrowing through an int64 cast; the read must return the same
  box. Look for any arm of the field-store / subscript-store lowering that
  coerces through `int64_t` — that cast is the defect if this ever goes red.
- Enforcing real Mojo's dtype refusal is explicitly NOT the goal here: it
  would break whatever stdlib stores out-of-dtype today, which is why the
  decision recorded with the sweep is lenient. Do not "fix" this into a
  refusal.

## Out of scope

- Any dtype-contract enforcement (deliberately rejected by the recorded
  decision above).
- `xs[0] = 2**100` list store/readback — already exact on all three engines,
  no site to pin.
- The other three coercion sites (parts 1–3 of this replan).

## Status

Filed 2026-12-09 as part 4 of the split replan. Measured green on master
(when this doc was filed); confirm with the Done-when command before closing.
