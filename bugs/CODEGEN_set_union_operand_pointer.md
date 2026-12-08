# CODEGEN: `set |= x` / `set & y` lowered as a pointer operation

Filed 2026-12-03. Duplicate in part of `bugs/gate-bootstrap-stage2-dumps.md` (kept there too,
as the user asked: duplicates for distinct cases are fine).

## Symptom (from the user's `fire.py` whole-closure build at HEAD)

```
mojo/ownership_destruct.py:1446:3: error: cannot convert to a pointer type
    names |= n
mojo/ownership_destruct.py:1537:3: error: cannot convert to a pointer type
    if names & _captured:
```

`ownership_destruct.py` is `ownership_destruct__nested_capture_names_9f63a2` (line 1446) and
`ownership_destruct_analyze_returns_fresh_353b8d` (line 1537).

## Relationship to earlier fix

`bugs/gate-bootstrap-stage2-dumps.md` records this exact error as FIXED in `9964e2c74` ("a pointer
slot of a destructured tuple is read as its own type"). `9964e2c74` is an ancestor of HEAD, and
the user's build at HEAD still reports it. So either that fix does not cover these shapes, or it
regressed.

In `_nested_capture_names`, `c, n = _nested_capture_names(...)` destructures a `(bool, set)` tuple,
so `n` must be typed `set`. The reported error suggests the lowering treats the set operand as a
pointer slot and applies a C bitwise operator to it.

## Quick test (to add)

Two-function repro: a function that returns `(bool, set[str])`, and a caller that unpacks it and
does `names |= n` and `if names & other:`. Compile with `--dump-full` and gcc `-fgimple`. The test
passes when both lines lower to set operations and gcc accepts the output.

## Status

### 2026-12-03: filed, not reproduced in isolation. Next step: reproduce the two-function shape
above; if it compiles, reproduce the full `ownership_destruct.py` function.

### 2026-12-03: confirmed by the typed-IR checker

On the whole closure the checker reports `cast-illegal` ("double cast to MojoSet *") at
`ownership_destruct.py:1446` (`names |= n`) and `:1537` (`names & _captured`). So the set operands
are lowered as a double-to-pointer cast. The 2026-12-02 fix (`9964e2c74`) does not cover them.
