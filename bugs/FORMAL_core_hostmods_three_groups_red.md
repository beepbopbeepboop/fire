# FORMAL: three `test_formal_core_hostmods.py` groups are red on HEAD

Found 2026-12-10 while converting the file's run sites
(`GATE_run_wall_budget_still_load_reachable`). Not caused by that conversion:
the same three groups fail identically on HEAD's copy of the file.

## What I ran and saw

`python3 test_formal_core_hostmods.py` under `python3 tools/memslot.py --gb 8`
on the arm64 host: 13/16 groups pass. The three failures:

* `enum-shape`: `type_system.py` still refuses on `import enum` after the
  module landed (the module exists to stop exactly that refusal).
* `ctx`: `[x86_64] build failed` on the `contextlib` host module. The call has
  no symbol to bind; the module exports `nullcontext___enter__` and
  `nullcontext___exit__`, and the excluded-name rule in `doc/ABI.md` leaves the
  name uncallable.
* `op`: the image exits 1 on an `operator` integer that CPython answers exactly
  and the formal word wraps (`int` is 64-bit here; the module refuses rather
  than report the wrapped value).

## Expected

All 16 groups pass, or the groups that encode a known limit say so with the
limit's own doc. Each failure is a refusal or a width gap, not a run timeout.

## Exact next step

Per group, against HEAD's file (`git show HEAD:test_formal_core_hostmods.py`):

1. `enum-shape`: find where `type_system.py` refuses `import enum` after the
   module landed (grep the refusal text), and decide whether the refusal or the
   module's registration is the stale side.
2. `ctx`: decide whether `contextlib.nullcontext` should export a callable
   name (the `ABI.md` rule) or the group should assert the refusal explicitly.
3. `op`: the 64-bit wrap of `operator`'s integer answer is a known width gap;
   either widen the answer or make the group assert the refusal.
