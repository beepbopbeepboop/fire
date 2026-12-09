# GIR_selfhost_compiled_output_diverges-part1: a list's recorded slot kinds must beat a static nested-element guess

## Goal

`mojo/backend_gimple/emit_infra.py::_list_repr_fn` (line 8055) picks the
`mojo_repr_list_*` helper that prints a `MojoList *`. Its nested-element
branches (lines 8091-8114) run BEFORE the value's own recorded slot kinds
(line 8133, `gen._word_has_slot_kinds(rav)`). `_nested_elem_types` is a guess
taken when a literal was built; the runtime kinds row (`mojo_list_set_kinds`)
describes what the list holds NOW. `containers/07_list_append_extend.py` is
the measured case: `nums = [1, 2]; nums += [3]; nums.append([]); print(nums)`.

The reference (verified on this tree with
`python3 tools/pdump.py tools/pydiff_corpus/containers/07_list_append_extend.py`)
emits

    _t75 = mojo_list_get_kinds (nums);
    _t76 = mojo_repr_list_kinds (nums, _t75);

for that last print, and `mojo_repr_list_ints` for the earlier one. The
self-hosted compiler instead takes the intlists branch for the mutated list
and the program differs in ~24 lines (parent doc, Status 2026-12-05).

Land this rule: when `gen._word_has_slot_kinds(rav)` is true the answer is
`mojo_repr_list_kinds`, decided BEFORE any branch that reads
`_elem_types`/`_nested_elem_types` — the recorded per-slot kinds describe the
list's current state, and `mojo_repr_list_kinds` already falls back to the int
accessor for a slot the kinds string does not cover. The static branches stay
for values that carry no recorded kinds. (The existing kinds arm at line 8133
is additionally gated on `is_word(et) or is_double(et)`. For the observed
intlists answer `_elem_stored(rav)` must be a list in the self, which fails
that gate too — so the gate is why the kinds that ARE recorded do not win; the
test below pins the ungated rule either way.)
While there, every `_nested_elem_types` read used by this decision becomes a
presence test + indexed read: an untyped `.get()` miss in the compiled
compiler is the truthy None box, which the decision then treats as a value
(the parent doc's repeated rule). The same correction applies to the two
reads in `mojo/middle/resolve_shared.py:1425-1427`
(`gen._elem_types.get(...)` / `gen._nested_elem_types.get(...)` followed by
`if e:`) and `mojo/middle/loops_shared.py:228`.

## Acceptance

- In `_list_repr_fn`, `gen._word_has_slot_kinds(rav)` is consulted before any
  other branch; a value carrying kinds answers `mojo_repr_list_kinds`.
- The reference's generated C for `containers/07_list_append_extend.py` is
  unchanged at every print (the helper per print stays what it is today), so
  this part cannot move the reference's output.
- The self-hosted binary's `.ci` for that program is identical to the
  reference's. Measured by the integrator:
  `python3 tools/selfhost_probe.py probe <dir> pydiff:40`; the small corpus
  stays 18/18 identical.
- The `_nested_elem_types` / `_elem_types` reads above cannot mistake an
  absent key for a value in the compiled compiler.

## Done when

`python3 test_gimple_list_repr_precedence.py`

New file. It drives `_list_repr_fn` directly with a `types.SimpleNamespace`
gen carrying `_struct_slot_kinds`, `_nested_elem_types`, `_elem_types`,
`_tuple_slot_types` and a `_word_has_slot_kinds` predicate, and asserts:

- (a) `_elem_types['xs'] = 'MojoList *'` (or `'int64_t'`),
  `_nested_elem_types['xs'] = 'int64_t'`, `_word_has_slot_kinds('xs') ==
  True` ⇒ `mojo_repr_list_kinds`. This assertion FAILS on the unfixed tree
  (it answers `mojo_repr_list_intlists`);
- (b) the same inputs without the kinds flag ⇒ `mojo_repr_list_intlists`, so
  the static branch still works when it is the only information;
- (c) a mapping whose `.get()` answers a truthy non-`Type` sentinel for a
  missing key ⇒ no pairs/intlists/slotkinds answer;
- (d) a reference-path check: `gimple_codegen.compile_to_gimple(src)` on the
  `containers/07` source still routes the last `print(nums)` through
  `mojo_repr_list_kinds` (regex over the returned C), so the precedence is
  pinned on the reference too.

Case (a) is the case that must be red before the fix; (d) is the guard that
the fix did not change the reference.

## Notes

- `_list_repr_fn`'s helpers are described in `mojo/middle/types.py`
  (`_elem_stored` line 47, `_elem_name` line 197) — read element types through
  those, not a raw `gen._elem_types[...]`.
- If (a)-(d) pass but the self-hosted probe still differs, do NOT widen this
  part in the dark: measure whether `gen._word_has_slot_kinds(rav)` is true in
  the compiled engine at that call site (`WordFacts.has_slot_kinds`,
  `gimple_codegen.py:6650`) and record that measurement in this doc's Status.
  A false there is a `WordFacts` propagation bug and its own round.
- The self-host probe needs a built binary (15 min / 10 GB), so it is the
  integrator's run, not this part's test.
