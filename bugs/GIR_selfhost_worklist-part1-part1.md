# GIR self-host worklist part 1 part 1: exception-descendant tables must be lists, not sets

Split from `GIR_selfhost_worklist-part1` (hard). That doc's crash, `containers/34` in the
self-hosted binary, reaches `mojo_set_sorted(NULL)` from a typed `except`. The reference
compiler does not reproduce it: `compile_to_gimple` on a three-level exception hierarchy emits
no `mojo_set_sorted` at all. The set-typed data is still the root of the hazard, because
`_compute_exc_descendants` returns sets, and every consumer of that table has to know that a
set is a container that `sorted()` and iteration handle differently.

## Goal

`_compute_exc_descendants` (`mojo/middle/types.py`, ~3629) returns, for each struct or builtin
exception name, a deduplicated, deterministically sorted `list[str]` instead of a `set[str]`.
The typed-except emitter (`mojo/backend_gimple/emit_stmts.py`, ~8790-8815) and every other reader
of `_exc_descendants` iterate a list. No set reaches `sorted()` on the exception path.

## Acceptance

- `_compute_exc_descendants([...])` for a two-level user hierarchy plus a builtin
  `FileNotFoundError -> OSError` returns `dict[str, list[str]]`, each list sorted, no duplicates,
  containing the name itself.
- `compile_to_gimple` of a typed `except BaseError:` over a `SubError(BaseError)` raise emits
  no `mojo_set_sorted(` call on the exception path, and the descendant tag comparison still
  matches the subclass at runtime (same stdout as `python3 fire.py run` on the same file).
- Readers in `mojo/` that call `.get(...)` on `_exc_descendants` keep working unchanged apart
  from the type; no reader keeps a parallel set-building copy.

## Done when

New test `test_gir_selfhost_worklist_part1_part1.py` (added by this part, at the worktree root
next to `test_gir_selfhost_worklist_part9.py`). It fails before the change, because the values
are sets. It asserts the list shape above and the absence of `mojo_set_sorted(` in the
`compile_to_gimple` output of the probe. Run:

    python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part1_part1.py

The test is reference-side only (no self-hosted binary), so it is cheap: about 0.2 s compile
and under 0.1 GB measured for a probe of this size.

## Notes

- Set construction in `_compute_exc_descendants` is `descendants = {name: {name} ...}` plus
  `.add(...)` in three loops (~3640, ~3650, ~3660, ~3680). Convert to lists with an
  `if x not in lst: lst.append(x)` helper, written as plain loops (the file is self-compiled, so
  no comprehensions; see the comment at ~3657).
- The emitter already builds a de-duplicated `descendant_list` (emit_stmts.py ~8804). After this
  part the `sorted(descendant_list)` call receives a list from both sides, so the separate
  `.get(_hn, [_hn])` fallback stays valid.
- Do not touch `mojo/backend_gimple/emit_calls.py:9700` (general `sorted(set)` lowering) here:
  it is correct for user-level sets and is a separate concern.
- The final `containers/34` check (`tools/selfhost_probe.py probe`) needs a self-hosted binary and
  is an integrator job, not part of this part's quick test.
