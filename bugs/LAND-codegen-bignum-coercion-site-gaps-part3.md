# LAND-codegen-bignum-coercion-site-gaps-part3: `range(2**100)` refuses with `OverflowError` instead of materializing

Part 3 of 4 of the split replan of
`bugs/hard/LAND-codegen-bignum-coercion-site-gaps.md` (the LAND decision for
branch `work/bug-codegen-bignum-coercion-site-gaps`). The underlying sweep is
`bugs/CODEGEN_bignum_coercion_site_gaps.md`.

## Goal

In the compiled path, a `range(...)` VALUE whose bound cannot be materialized
answers a **catchable**
`OverflowError("Python int too large to convert to C ssize_t")` — the exact
error CPython raises when such a range *is* materialized — instead of being
OOM-killed or hanging. Ordinary ranges keep working, and a bignum **step**
still yields its exact, answerable elements.

## Current behaviour (measured on master, 2026-12-09)

The refusal this part pins is already on master (landed from
`work/bug-codegen-bignum-coercion-site-gaps`, commit c4e54abe5). Re-measured:
the named regression test below passes, `PASS gimple_range_bignum_bound_refuses`.
Before the fix `mojo_range` built a real list and read a bignum bound's 'I' box
ADDRESS as the stop, then started appending ~10^17 elements: `range(2 ** 100)`
was OOM-killed pre-merge and still running at a 20 s timeout after it — no
output at all, the machine paying for the attempt. This cannot be a
CPython-oracle row on the same source: CPython's range is lazy and does not
raise until materialized, so the refusal semantics are pinned directly.

## Acceptance

This program, compiled **and run**, prints exactly:

```
OverflowError caught
start OverflowError caught
[0, 1, 2, 3, 4]
[10, 7, 4, 1]
[0]
[10]
[-9223372036854775808, 0]
```

for

```python
def main():
    try:
        r = range(2 ** 100)
        print("no raise", len(r))
    except OverflowError:
        print("OverflowError caught")
    try:
        r = range(2 ** 100, 2 ** 100 + 5)
        print("no raise", len(r))
    except OverflowError:
        print("start OverflowError caught")
    print(list(range(5)))
    print(list(range(10, 0, -3)))
    print(list(range(0, 10, 2 ** 100)))
    print(list(range(10, 0, -(2 ** 100))))
    print(list(range(-2**63, 2**63-1, 2**63)))
main()
```

The step shapes matter: a bignum STEP still has an answerable, exact count
(`list(range(0, 10, 2**100))` is `[0]`), and `range(-2**63, 2**63-1, 2**63)` is
the two-element case that proves the 128-bit walk. The process must survive
inside its memclass — no SIGKILL — and the ordinary corpus `for i in range(n)`
loops stay green.

## Done when

`python3 -c "import test_gimple_runner as t; t.test_gimple_range_bignum_bound_refuses_instead_of_materializing()"`

prints `PASS  gimple_range_bignum_bound_refuses`. Do **not** run all of
`test_gimple_runner.py`; this single function is the whole subject. Cost about
a few seconds, well under 1 GB. If it is already green the fix is upstream —
delete this doc with a commit saying so; if it goes red, fix it at the root
cause below.

## Implementation notes

- `mojo_range`/`mojo_range3` (`runtime/fire_runtime.c`, declared
  `runtime/fire_runtime.h`) build a real `MojoList`, so a range VALUE is
  materialized at construction. The guard is at that materialization site: a
  bound whose magnitude cannot be materialized refuses with the
  CPython-materialization `OverflowError` above rather than walking the
  bound. The magnitude must be measured on the VALUE (unbox through the kind
  dispatch), never by reading an 'I' box's address as a length.
- Direction 1 (this refusal) is the landed semantics. Direction 2 — lazy
  range objects, where `r = range(2**100); r[0]` answers `0 1` as CPython
  does — is a separate, owner's feature decision tracked in
  `bugs/CODEGEN_bignum_coercion_site_gaps.md` ("Still open: direction 2");
  it is not this part.

## Out of scope

- Lazy range objects (direction 2) — see above; a feature decision, not
  started, and not easy-class-sized.
- The other three coercion sites (parts 1, 2, 4 of this replan).

## Status

Filed 2026-12-09 as part 3 of the split replan. Measured green on master
(when this doc was filed); confirm with the Done-when command before closing.
