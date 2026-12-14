# GIR self-host worklist part 9 part 2 part 1: divmod and unknown-declaration ladder on the self-hosted binary

Split from `bugs/hard/GIR_selfhost_worklist-part9-part2.md` (hard). The walker-scalar guard that
the parent's crash locus needed is already on master (`133ac4b3b`, pinned by
`test_fw_walker_scalar_entries.py`). What has not been shown is that the compiled binary built from
master no longer crashes on the shapes that crashed it.

## Goal

Show, on a self-hosted binary built from current master, that the `mojo_is_tuple` segfault and the
"use of unknown declaration" failure are gone for the divmod shapes, and that a genuinely missing
name is still rejected. This is a verification part: if the ladder fails, the failing shape is the
next bug, and it is filed as its own doc at that point.

## Acceptance

- Each program below exits 0 from the binary, twice in a row (deterministic):
  - `n = 12` / `print(n % 10)`
  - `n = 12` / `print(n // 10)`
  - `acc = []` / `acc.append(n % 10)` / `print(acc)`
  - `x = 1` / `print(x)`
  - `print(1)`
- A program that uses a truly undefined name (`print(zzz)`) exits 1 with
  `use of unknown declaration 'zzz'`.
- `python3 tools/selfhost_probe.py chain <dir> digits:acc flatten:acc flatten:items sum_to:acc`
  shows every pair identical (this is the same check part 2 needs; it is listed here because it is
  the first thing that fails if the ladder fails).
- `MEMLIMIT_GB=8 python3 tools/suite.py stdlib` exits 0. This is the compiled-path check owed for
  `133ac4b3b`, which the parent's Status records as not yet run.

## Done when

New test `test_gir_selfhost_worklist_part9_part2_ladder.py` (to be added by this part, next to
`test_gir_selfhost_worklist_part9_funcs32.py`). It takes the binary from `SELFHOST_OUT`, fails naming
the variable when it is unset (same pattern as `test_gir_selfhost_worklist_part9_funcs32.py`), runs
the ladder above through the binary, and asserts the exit codes.
Run: `SELFHOST_OUT=<absolute dir> python3 -m unittest test_gir_selfhost_worklist_part9_part2_ladder`.

The binary is built by the integrator with
`python3 tools/memslot.py --gb 30 --minutes 120 --label <label> -- python3 tools/selfhost_probe.py build <absolute dir>`.
A worker does not run that build (it exceeds the light-worker memory rule).

## Notes

- If a shape segfaults in `mojo_is_tuple`, bisect the failing program by deleting constructs before
  changing code. Read the generated C first. The fix goes at the locus that produced the bad
  dereference, using the same guard style as `_fwg_is_scalar` in `mojo/backend_gimple/emit_exprs.py`.
- Do not reopen parameter-chain steps 1-4; the chain is already measured identical.
- The parent doc and its test stay in place until part 2 lands.
