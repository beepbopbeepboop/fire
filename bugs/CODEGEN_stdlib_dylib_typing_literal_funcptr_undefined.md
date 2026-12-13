# Stdlib dylib exports an undefined `_typing_Literal`; every program aborts at load

Filed 2026-12-13 by the rescue lane `fix-rescue-codegen-nested-bracket-generic-call-stubs-to-zero`.

## Symptom

The nested-bracket regression test `test_elaboration_recursion_diagnostic.py::
test_nested_bracketed_call_in_instantiation_is_materialized` fails on current
master. The build succeeds (rc 0), but the produced binary aborts at load:

    dyld[...]: symbol not found in flat namespace '_typing_Literal'
    Abort trap: 6        (exit 134)

Repro (`.tmp/repro/t.mojo`, the test's own source):

    def ident[n: Int](x: Int) -> Int:
        return x + n

    def wrap[i: Int](x: Int) -> Int:
        return ident[7](x) + i

    def main():
        print(wrap[1](5))

    python3 fire.py build t.mojo -o t && ./t     # expect 13

## Measured

| tree | `fire.py build` | run |
|---|---|---|
| master `764f7f2ae` (fresh detached checkout) | rc 0 | prints `13`, exit 0 |
| master `eb9d35f3d` (fresh detached checkout) | rc 0 | aborts, `_typing_Literal` not found |
| master tip `beca55934` | not re-measured | the `eb9d35f3d` result was measured at the time of writing; re-check before fixing |
| branch `8dc2b48b6` (pre-reset rescue tip) | rc 0 | prints `13`, exit 0 |
| master `7db3febb0` (fresh worktree; re-measured 2026-12-13, lane a20n28) | rc 0 | aborts, `_typing_Literal` not found (exit 134); with the 2026-12-12 `build/` dylib from the main tree swapped in after the build, the same binary prints `13`, and the two-level / concrete cases print `37` / `121` |

The named nested-bracket test passes at `764f7f2ae` and fails at `eb9d35f3d`
and at `7db3febb0` — at the run step only (build rc 0). So the nested-bracket
code path is not the regression: with a pre-regression dylib the HEAD-built
binaries print `13` / `37` / `121`, exactly the CPython answers (stub-to-zero
would print `1` in each case). The failure is a link-time symbol problem in
the stdlib dylib that every program binds to.

## Where the undefined symbol lives

In the `eb9d35f3d` checkout — and identically in the freshly built dylib at
`7db3febb0` (`nm -u` shows `U _typing_Literal`; `nm` shows
`d __funcptr_typing_Literal`; the 2026-12-12 main-tree dylib has neither) —
`build/libmojostdlib.arm64.dylib` (rebuilt by the build) contains:

    U _typing_Literal                       (undefined reference)
    d __funcptr_typing_Literal              (defined data: a function pointer)

The binary's rpath points at that dylib, so the flat-namespace bind fails
when the program loads. The `build/` dylib from the branch tree (older base,
which predates `ffedede62`) has neither symbol. The name is the mangled form
of a Python-level `typing.Literal` that the monolithic dylib references as a
value. I have not yet traced which compiled module emits that reference; the
bisect below is meant to find it.

## Bisect status (NOT yet closed)

- Known good: `764f7f2ae` (repro prints 13).
- Known bad: `eb9d35f3d` (aborts).
- Candidate: `ffedede62` "COMPILE_FAIL summarize_stats round 7 checkpoint
  (PARKED): argparse into monolithic dylib" lies between them and touches
  `build_stdlib_dylib.py`, `mojo/middle/types.py`, `emit_resolve.py`.
- The build at `ffedede62` did not finish inside a 580 s cap on a loaded
  machine, so the candidate is UNPROVEN. Do not treat it as the culprit
  until a longer build confirms it.

## Ruled out

- The nested-bracket fix. It is present and passing at `764f7f2ae`, and at
  `7db3febb0` the HEAD-built binaries print `13` / `37` / `121` once bound to
  the pre-regression (2026-12-12) dylib (lane a20n28, 2026-12-13).
- A stale or shared cache. Both trees were built fresh in detached
  checkouts with separate `build/` dirs. (The `.gmojo` CAS is shared, but
  content-keyed.)

## Exact next step

1. Build the repro at `ffedede62` with a longer timeout, run in the
   background, under `tools/memslot.py --gb 8`:
   `git worktree add --detach .tmp/bisect ffedede62`, then
   `python3 fire.py build t.mojo -o t && ./t`.
2. If it aborts with `_typing_Literal`, build `ffedede62^` the same way.
   If that one prints `13`, `ffedede62` is the culprit: then inspect
   `build_stdlib_dylib.py`'s argparse path and the `mojo/middle/types.py`
   change in that commit.
3. Fix at the cause: a `typing.Literal` value inside the monolithic dylib
   must either be defined or not referenced as a function pointer. Do not
   stub the symbol or drop `argparse` from the dylib to make the test pass.
4. Pin with the named test, which fails before the fix and passes after.

Related but NOT the same bug: the stdlib-dylib lazy-undefined-references
work is claimed by lane `a20c-8`. Coordinate with it before editing the dylib
link path, since both concern undefined references from the stdlib dylib.

## Status

- 2026-12-13 (lane a20n28, LAND disposition of the rescue branch): the
  nested-bracket branch code is superseded on master (the fix landed as
  `c69448afe`; the branch-only tests were pinned by `9db1f25d6`) and is
  dropped; this doc — the rescue tip's only unlanded content — is landed by
  ADAPT so the `_typing_Literal` regression record survives. Re-measured at
  master `7db3febb0` in a fresh worktree: `test_elaboration_recursion_diagnostic.py::test_nested_bracketed_call_in_instantiation_is_materialized`
  builds rc 0 and aborts at run with `_typing_Literal` not found; the dylib
  built at HEAD carries `U _typing_Literal` + `d __funcptr_typing_Literal`;
  HEAD-built repros print `13` / `37` / `121` with the pre-regression dylib
  swapped in. The bisect above is still the next step; this bug remains open
  and is NOT fixed by the commit that lands this doc.
