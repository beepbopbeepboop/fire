# GIR self-host worklist part 4, part 3: `b`/`n` slot-kind bytes and the runtime kinds row (strings/19)

Split from `GIR_selfhost_worklist-part4` (hard): containers holding `None`/`bool` take the
generic repr path in the self-hosted compiler. Parts 1–2 own the `_RuntimeKinded` tag at
the literal producers; this part owns the OTHER half of the same literals — the per-slot
kind BYTES (`'b'` bool, `'n'` None) recorded on the runtime row and the static long-form
tables — and only `strings/19`, whose shapes reach the repr through those bytes.

## Goal

Make the self-hosted compiler emit the same per-slot kind bytes and runtime kinds row for
a mixed/None-bearing literal as the reference (`mojo_list_set_kinds` with `'b'`/`'n'`
bytes in slot order), so `repr([1, "two", None, True])` and a dict-nested
`{"outer": {"inner": [None]}}` print what CPython prints.

## Measured (2026-12-10, reference `compile_to_gimple`)

- `repr([1, "two", None, True])`: kinds string is `ipnb` (`_literal_slot_kinds`,
  `emit_exprs.py` ~12515, over `_list_literal_slot_kind` ~12189: `None` → `'n'` via
  `_is_none_literal`, bool → `'b'` via `is_python_bool_expr`, str → `'p'`); the row is
  emitted because `_literal_needs_kinds` (~12391) fires on heterogeneity; the repr routes
  via `_list_repr_fn`'s first branch (`_elem_stored == 'char *'`).
- `repr({"outer": {"inner": [None]}})`: `_list_repr_fn` is never called for the inner
  `[None]` — printing goes through the runtime generic walker (`_mojo_repr_dict` →
  `_mojo_generic_elem_repr` → `_mojo_repr_list`), which delegates to
  `mojo_repr_list_kinds(l, NULL)` ONLY when the value carries its own kinds row. The
  inner list's row therefore has to be emitted (and be `'n'`, not the `'i'` fallback) by
  the compiled literal lowering.
- The static long-form tables have NO `b`/`n` entries: `_LITERAL_SLOT_KIND_LONG`
  (`emit_exprs.py` ~12512: `i/d/s/p` only — so the `set(_kinds) <= ...` gate at ~11778
  gives every `b`/`n` literal NO `_struct_slot_kinds` static row) and `_STRUCT_KIND_BYTE`
  (`emit_infra.py` ~9029: `int/double/bytes/str/none` — no `bool`). Whether the compiled
  path needs those entries, or needs the byte detection fixed, is a measurement question:
  `_is_none_literal` is an `isinstance(e, NoneLiteral)` test and `is_python_bool_expr`
  walks expression shape — exactly the class of test that degrades when AST nodes arrive
  boxed in the compiled compiler (cf. the presence-test lesson documented in
  `mojo/middle/valueinfo.py` ~124).

## Acceptance

- `strings/19_repr_containers.py` is `identical` under
  `tools/selfhost_probe.py probe <SELFHOST_OUT>`.
- The self-hosted `.ci` contains `mojo_list_set_kinds` with the correct bytes in slot
  order for the measured literals — including `'n'` for the inner `[None]` inside the
  dict display and `ipnb` for `[1, "two", None, True]` — and no `'i'` substituted for a
  `None`/`bool` slot.
- The doc's Status records, per literal shape, the emitted `set_kinds` string before and
  after (the measurement that decides whether the fix is detection, the long-form
  tables, or both). No second repr dispatch path beside the existing one.

## Done when

New test `test_gir_selfhost_worklist_part4_part3.py` (added by this part). It runs
`python3 tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/strings/19_repr_containers.py`,
asserts the verdict for `19_repr_containers` is `identical` (exit 0), and asserts the
probe's `.ci` contains `mojo_list_set_kinds` calls carrying `'n'` (inner `[None]`) and
`ipnb` (`[1, "two", None, True]`). Run:
`SELFHOST_OUT=<built self-host dir> python3 test_gir_selfhost_worklist_part4_part3.py`.
It fails (not skips) when `SELFHOST_OUT` is unset.

## Notes

- Scope is the byte/row half only: `_list_literal_slot_kind`, `_literal_slot_kinds`,
  `_literal_needs_kinds`, `_LITERAL_SLOT_KIND_LONG` (all `emit_exprs.py`) and, if the
  measurement calls for it, `_STRUCT_KIND_BYTE` (`emit_infra.py` ~9029). The
  `_RuntimeKinded` placeholder pairing is parts 1–2; do not re-fix it here.
- Read `test_ptr_registry.py --group kinds_table`,
  `test_mixed_kind_name_representation.py` and `test_rowless_list_repr.py` first (named
  in the hard doc): they pin the runtime table and the rowless-list behaviour this part
  must not regress.
- Extend a long-form table only on measured need: a static row spelling `'none'`/`'bool'`
  changes what `_struct_slot_kind_bytes` can answer, so if the probe shows the runtime
  row alone carries these shapes, fix detection and leave the tables alone.
