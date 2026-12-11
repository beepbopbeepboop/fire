# GIR self-host worklist part4-part3, part 3: self-hosted `None`/bool slots emit `'i'` instead of `'n'`/`'b'`

Split from `GIR_selfhost_worklist-part4-part3` (hard).

## Goal

In the self-hosted compiler, a list literal whose slots include `None` or a bool records
`'i'` for those slots, so `repr([1, "two", None, True])` and the dict-nested
`{"outer": {"inner": [None]}}` print the wrong thing. The reference records `ipnb` and `n`.
Make the self-hosted `.ci` emit the same kind bytes in slot order as the reference.

The leading hypothesis is in the hard doc's Status (2026-12-11): the `None` arm of
`_list_literal_slot_kind` rests on `_is_none_literal`'s `IdentExpr` test
(`gimple_ctypes.TypeLattice.is_none_type(e.name)`), and a boxed AST node in the compiled
compiler may fail it. The bool arm rests on `is_python_bool_expr`, which walks expression
shape and may fail the same way. **This is a hypothesis. Measure it before you change code.**

## Measure first (the blocker is the build, not the code)

1. Build the self-hosted compiler once: `python3 tools/selfhost_probe.py build <dir>`
   (about 15 min, about 10 GB; wrap in `python3 tools/memslot.py --gb 8 --label selfhost-build
   -- <cmd>` only if the budget allows, otherwise hand this step to the integrator).
2. Probe the two literals and read the `set_kinds` string for each slot:
   `python3 tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/strings/19_repr_containers.py`
   and inspect the probe's `.ci` for `mojo_list_set_kinds`.
3. Record the before strings in this doc's Status, per literal shape.
4. Confirm which arm fails with a single-literal probe on `[None]` before touching code.

Parts 1 and 2 are prerequisites: part 1 gives one predicate to fix, part 2 pins the
reference strings so a fix is measured against the right answer.

## Acceptance

- `strings/19_repr_containers.py` is `identical` under `tools/selfhost_probe.py probe`.
- The self-hosted `.ci` has `mojo_list_set_kinds` with `ipnb` for `[1, "two", None, True]` and
  `n` for the inner `[None]`, and no `'i'` in a `None` or bool slot.
- The Status records the emitted string before and after, per literal shape.
- The fix is a detection fix in `_is_none_literal` / `_list_literal_slot_kind` /
  `is_python_bool_expr` (or the long-form tables, only if the measurement shows the runtime
  row alone does not carry the shape). No second repr dispatch path.

## Done when

The existing test `test_gir_selfhost_worklist_part4_part3.py` (already on disk, landed
2026-12-10) is this part's test. It runs the probe on `19_repr_containers.py`, asserts the
verdict is `identical`, and asserts the `.ci` contains `'n'` and `ipnb`. Run:

    SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part3.py

It fails (not skips) when `SELFHOST_OUT` is unset. **Cost caveat:** this test needs a built
self-hosted binary, so it is NOT a cheap fast-tier test. It is the one part whose proof is a
self-host run. If the controller will not accept that, the part must be re-split so its
detection change is proven by a reference-path test; do not weaken the assertion to pass.

## Notes

- Do not change `_STRUCT_KIND_BYTE` (`emit_infra.py` ~9126, which has no `bool`) or
  `_LITERAL_SLOT_KIND_LONG` (`emit_exprs.py` ~12549) unless the measurement shows the runtime
  row alone cannot carry the shape. Those tables are a fallback, and a `'none'`/`'bool'` row
  changes what `_struct_slot_kind_bytes` answers.
- Keep the `_RuntimeKinded` placeholder pairing out of scope: it is the other half, already
  handled by the sibling parts of the original worklist.
- The rowless-list tests (`test_rowless_list_repr.py`, `test_mixed_kind_name_representation.py`,
  `test_ptr_registry.py --group kinds_table`) must not regress; run them with the fix.

## Status (2026-12-11, worker bug-gir-selfhost-worklist-part4-part3-pa-3)

Nothing landed this round. No code changed; this entry is the blocker and the next step.

- **Prerequisites not on master.** Part 1 (`bugs/GIR_selfhost_worklist-part4-part3-part1.md`,
  one shared `is_none_literal_expr` predicate) and part 2 (`...-part2.md`, reference-path
  pin of `ipnb`/`n`/`bb`/`ii`) are both still open docs, claimed by other workers
  (`bug:GIR_selfhost_worklist-part4-part3-part1`, `-part2`). Do not edit them from here.
- **Measurement not run.** The doc's step 1 is `tools/selfhost_probe.py build <dir>`, a
  self-host build of roughly 10 GB and 15 minutes. The light-worker wrapper caps at 8 GB, so
  the build would be killed before it finished. The measurement belongs to the integrator.
- **Hypothesis still unmeasured.** `_is_none_literal` (emit_exprs / resolve_shared) and
  `is_python_bool_expr` (`mojo/middle/exprtypes.py:1013`) are unchanged. Nothing here shows
  which arm fails in the compiled compiler.
- **Done-when test unchanged.** `test_gir_selfhost_worklist_part4_part3.py` still needs
  `SELFHOST_OUT`, so it cannot be the quick test this worker can run.

**Next step (for the integrator or a worker holding the build):** build once with
`python3 tools/selfhost_probe.py build <dir>`, then run
`python3 tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/strings/19_repr_containers.py`
and read `mojo_list_set_kinds` in `<dir>/probe/19_repr_containers.ci`. Record the strings
for `[None]`, `[True]` and `[1, "two", None, True]` here. If `[None]` gives `i`, the
`_is_none_literal` IdentExpr test is the failing arm. If `[True]` gives `i`, look at
`is_python_bool_expr`. Land part 1 before changing either.
