SPLIT: GIR_selfhost_worklist-part4-part3-part3-part1, GIR_selfhost_worklist-part4-part3-part3-part2, GIR_selfhost_worklist-part4-part3-part3-part3
# GIR self-host worklist part4-part3, part 3: self-hosted `None`/bool slots emit `'i'` instead of `'n'`/`'b'`

Split from GIR self-host worklist part 4, part 3 (hard) — that part closed
2026-12-14 (a20n414 lane): `strings/19` probed `identical` from a from-tree
gb30 build, the self-hosted `.ci` carrying kinds rows `ipnb` and `n`, and its
doc was deleted in that commit. This part stays open on its own Done-when;
no verdict for its shapes is claimed here.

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

- **Prerequisites not on master.** Part 1 (`GIR_selfhost_worklist-part4-part3-part1`,
  deleted — landed; one shared `is_none_literal_expr` predicate) has landed since this
  entry. Part 2 (`...-part2.md`, reference-path pin of `ipnb`/`n`/`bb`/`ii`): check its
  current state on master before editing from here.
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

## Status (2026-12-11, worker bug-gir-selfhost-worklist-part4-part3-pa-4) — planning round

No code changed this round. The measurement is still not run: it needs a self-host build
(`tools/selfhost_probe.py build`, ~10 GB, ~15 min), which a light worker may not run, so
the controller or integrator must run it. What this round did land is the decision guide below.

### Findings from reading the tree

- **Branch is behind master.** This branch (`...-pa-4`, from `-pa-3`) does not contain part 1.
  Part 1 is on master as `d6c9a9042` (one `is_none_literal_expr` in
  `mojo/middle/exprtypes.py`, `_is_none_literal` in `emit_exprs.py` aliased to it). Master is
  35 commits ahead. Measure on master, not on this branch.
- **The None arm already carries the boxed-name guard on master.** `is_none_literal_expr`
  there tests `TypeLattice.is_none_type(_as_str(e.name))`. The pre-part-1 predicate in
  `emit_exprs.py` tested `is_none_type(e.name)` with no `_as_str`, which is the leading
  hypothesis. So on master the `[None]` -> `'i'` failure is either already gone or sits
  somewhere else. The measurement has to say which.
- **The `'n'` arm is the first check in `_list_literal_slot_kind`** (`emit_exprs.py` ~12227),
  so a `None` slot that fails it falls through to `'o'` (only for a word-typed local in
  `none_bound_locals`), then to `is_python_bool_expr`, then to `slot_kind_byte(et)`, which
  gives `'i'` for an `int64_t`. That is exactly the observed symptom, so a `None` slot that
  reads `'i'` means the `'n'` arm answered False.
- **The bool arm** is `is_python_bool_expr` (`exprtypes.py` ~1026). A `BoolLiteral` returns
  True on the first `isinstance` test after the `and`/`or` branch. It only fails if the
  boxed literal is not a `BoolLiteral` instance in the compiled compiler, so `[True]` giving
  `'i'` would point at the node class, not at the predicate's logic.
- **Tables are not involved for list literals.** `_LITERAL_SLOT_KIND_LONG` (~12549) is used
  only by `_struct_slot_kinds` (~11817), and `_STRUCT_KIND_BYTE` is a struct-field table.
  Neither is on the list-literal path, so the Notes' "do not change them" still holds.

### Decision the measurement must settle

Build master once, then read `mojo_list_set_kinds` for three literals:

| literal | expected | `'i'` in a None/bool slot means |
|---|---|---|
| `[None]` | `n` | `_is_none_literal` answered False in the compiled compiler (node/name boxing, or the `et` path ahead of it) |
| `[True]` | `b` | `is_python_bool_expr` answered False (boxed `BoolLiteral` not seen as an instance) |
| `[1, "two", None, True]` | `ipnb` | the composite of the two above |

Branches after the reading:

1. `[None]` and `[True]` both correct on master, `[1, "two", None, True]` still wrong:
   the slot-order or `_literal_slot_kinds` loop is at fault, not the predicates. Fix there.
   Still no table change.
2. `[None]` gives `'i'`: fix the `'n'` arm's detection in `_list_literal_slot_kind` so it
   does not depend on the node's runtime class. Prefer checking the `name` via `_as_str` on
   the node (the pattern `none_bound_locals` already uses via `_as_ident_node`), which keeps
   one predicate. Do not add a second dispatch path.
3. `[True]` gives `'i'`: fix `is_python_bool_expr`'s `BoolLiteral` test the same way (name or
   class read through the boxing-safe helper), in `exprtypes.py`, not in the list code.
4. Only if the runtime row alone cannot carry a shape (for example a `'none'` row that the
   repr walker needs): then and only then touch `_LITERAL_SLOT_KIND_LONG`.

### Tests that prove it

- Quick and fast-tier: none of the above needs a self-host build for its code change; the
  reference-path pin is part 2 (`test_gir_selfhost_worklist_part4_part3_part2.py`). Land
  part 2 with it so the reference `ipnb`/`n` strings are guarded.
- Done-when (this part): `SELFHOST_OUT=<built dir> python3 test_gir_selfhost_worklist_part4_part3.py`.
  It needs a built binary and cannot be the quick test here. If the controller will not accept
  that, split the detection change into a reference-path test (boxed-name `IdentExpr`
  and `BoolLiteral` through `_list_literal_slot_kind`) and keep the self-host run as the
  integrator's check. Do not weaken the assertion.
- Regression guard: `test_rowless_list_repr.py`, `test_mixed_kind_name_representation.py`,
  `test_ptr_registry.py --group kinds_table` (named in the hard doc's Notes).

### Next step

Next worker, starting from master (not from this branch): run the build and the three-literal
probe above under the integrator's budget, record the three strings here before and after,
and apply the branch that matches. Part 2 is the reference-path test to land with it.

## Status (2026-12-11, worker bug-gir-selfhost-worklist-part4-part3-pa-5) — planning round, master read

No code changed. Still no measurement: the build is ~10 GB, over the 8 GB light-worker cap,
and this branch cannot be rebuilt usefully because it lacks part 1 (rebasing is not allowed
for a worker). Two new readings from master (`8e6c69040`) narrow the next round:

- **The `None` arm is already boxing-safe on master.** `is_none_literal_expr`
  (`mojo/middle/exprtypes.py:1013`) tests `isinstance(e, NoneLiteral) or (isinstance(e, IdentExpr)
  and TypeLattice.is_none_type(_as_str(e.name)))`. The leading hypothesis (unwrapped `e.name`)
  describes the pre-part-1 code, so `[None]` -> `'i'` on master would need a cause other than
  the name test: most likely the `'n'` arm is fine and the wrong byte comes from the
  `_literal_slot_kinds` loop or the `et` path, which the measurement must confirm.
- **The bool arm has two unguarded spots.** In `is_python_bool_expr` (`exprtypes.py` ~1075+):
  (a) `isinstance(node, BoolLiteral)` is a bare node-class test, the only arm of the predicate
  for a `[True]` literal, and it is the one that would fail if boxed literals are not the
  `BoolLiteral` class in the compiled compiler; (b) `node.name in getattr(gen, '_bool_valued', ())`
  uses the raw name while the adjacent `bool_param_in_scope` / `bool_default_param_in_scope` /
  `_imported_global_bool` lines use `_as_str(node.name)`. (b) is not on the `[True]` literal path,
  but it is the same boxed-name defect class and should be fixed in the same predicate if the
  measurement shows boxed names reach it.

### Decision table (unchanged from pa-4, plus the two spots above)

Read `mojo_list_set_kinds` for `[None]`, `[True]`, `[1, "two", None, True]` on a master build:

1. `[None]` = `n` and `[True]` = `b`, composite wrong: fault is slot order in the
   `_literal_slot_kinds` loop. Fix there; no predicate change.
2. `[None]` = `i`: the `'n'` arm answered False. Re-measure with `[None]` alone and read the
   `el` node class in lldb (`SELFHOST_PROBE_DEBUG=1` build). Fix the detection, not the table.
3. `[True]` = `i`: `is_python_bool_expr` answered False. If `type(el)` is not `BoolLiteral` in the
   compiled compiler, the fix is a name/shape check on the boxing-safe helper, in `exprtypes.py`.
   Also apply the `_as_str` fix to the `_bool_valued` line (b) above when the same boxed node is
   reached.
4. Tables (`_LITERAL_SLOT_KIND_LONG`, `_STRUCT_KIND_BYTE`): only if the runtime row cannot carry
   the shape. Not on the list-literal path.

### Precondition for the next round

Start from master, not from `work/bug-gir-selfhost-worklist-part4-part3-pa-*` (both lack part 1 and
part 2's pin). The Done-when test needs `SELFHOST_OUT`, so it cannot be this worker's quick test;
the controller should either accept it as the integrator's self-host check, or re-split the detection
change into a reference-path test (boxed-name `IdentExpr('None')` and `BoolLiteral` through
`_list_literal_slot_kind` and `is_python_bool_expr`) that runs without a build.

## Status (2026-12-11, worker bug-gir-selfhost-worklist-part4-part3-pa-2) — planning round, bool arm narrowed

No commit changes behaviour this round. One candidate edit was made, tested, and reverted
because a reference-path test cannot tell it apart from the unchanged code. The next step is
the self-host probe, not another reference-path check.

### What this round established

- **The None arm is fixed on master, not on this branch.** Part 1 is master `d6c9a9042`
  (`is_none_literal_expr` in `exprtypes.py:1013`, tests `_as_str(e.name)`). This branch is 112
  commits behind master, so its `emit_exprs._is_none_literal` still has the raw `e.name` test.
  Do not re-land that predicate; measure on master.
- **`_as_str` is an identity on the reference path.** `fire_compiler._as_str` returns its
  argument unchanged. It is a static typing view for the compiled backend, not a coercion.
  Consequence: a Python-level test that hands a boxed (non-`str`) name object to
  `is_python_bool_expr` or `_record_bool_valued` cannot show a fix, because the reference path
  keeps the box either way. Any reference-path test that demands a before/after flip here fails
  after the change too. Do not write one; the compiled binary is the only observer.
- **The bool arm has three raw-name spots, all on master too (`exprtypes.py` ~1067, ~1115;
  `emit_stmts.py` `_record_bool_valued`).** The lookups test `node.name in _bool_valued` and
  `node.args[0].name in _bool_valued`, and the record side stores and discards the raw `name`.
  Every other lookup in the same predicate uses `_as_str(...)`. This is the one boxed-name
  defect on the bool path that the `[b]` list-literal slot (`_list_literal_slot_kind` →
  `is_python_bool_expr`) can reach through a NAME, which `[True]` (a `BoolLiteral`) cannot.

### The candidate edit (uncommitted, reverted; saved here so it is not lost)

Apply on master, then run the self-host probe. The edit keys `_bool_valued` by the name's text on
both sides:

```
mojo/middle/exprtypes.py, is_python_bool_expr:
  - if isinstance(node, IdentExpr) and node.name in getattr(gen, '_bool_valued', ()):
  + if isinstance(node, IdentExpr) and _as_str(node.name) in getattr(gen, '_bool_valued', ()):
  - and node.args[0].name in getattr(gen, '_bool_valued', ())):
  + and _as_str(node.args[0].name) in getattr(gen, '_bool_valued', ())):

mojo/backend_gimple/emit_stmts.py, _record_bool_valued (after the __mojo_box_new_i64 unwrap):
  + key = _as_str(name)
  - gen._bool_valued.add(name)      (both add sites)   + gen._bool_valued.add(key)
  - gen._bool_valued.discard(name)                     + gen._bool_valued.discard(key)
```

The full patch is in the worker's worktree as `.tmp/bool_valued_key.patch` (45 lines) for anyone
with the same tree; it is not committed.

### Decision for the self-host probe (replaces the table in pa-4 / pa-5)

Build master once (`tools/selfhost_probe.py build <dir>`), then read `mojo_list_set_kinds` for
`[None]`, `[True]`, `x = True; [x]`, and `[1, "two", None, True]`:

1. `[None]` = `n`, `[True]` = `b`, the NAME-bound `[x]` = `b`, composite = `ipnb`: the boxed-name
   bool arm is not failing. Drop this edit. The `ipnb` failure is elsewhere (slot order in
   `_literal_slot_kinds`).
2. `[x]` (name bound to True) = `i`, `[True]` = `b`: the record/lookup key mismatch is the
   defect. Apply the candidate edit above, rebuild, and re-probe. Keep only if `[x]` becomes `b`
   and the `.ci` for `19_repr_containers.py` still matches `ipnb` / `n`.
3. `[None]` = `i`: the `_is_none_literal` arm fails on master. This is not expected (part 1), so
   re-measure with `SELFHOST_PROBE_DEBUG=1` and read the `el` node class in lldb before editing.

### Done-when status

Unchanged. `test_gir_selfhost_worklist_part4_part3.py` needs `SELFHOST_OUT` and a built binary,
so it is the integrator's check. A reference-path substitute was considered and rejected for the
reason above. `test_rowless_list_repr.py` was run against the unchanged branch and passes
(`PASS rowless_list_repr`), as a baseline only.

## Status (2026-12-12, respin worker a20at-gir-selfhost-worklist-) — partial fix landed, binary proof still open

Real partial fix (outcome 2): the bool-name arm's compiled-path keying defects
identified by the rounds above are fixed on fresh master. The doc stays open
because the Done-when proof still needs a built self-host binary.

Landed, in `is_python_bool_expr` (`mojo/middle/exprtypes.py`) and
`_record_bool_valued` (`mojo/backend_gimple/emit_stmts.py`):

- Both `_bool_valued` lookups (bare-name arm and the `__mojo_box_get_i64` arm)
  go through `_name_set_has(...)` — `_as_str(member) in _as_set(names)` — instead
  of a bare `member in set`, which on the compiled path lowers as a LIST
  membership over the set header (the defect `_name_set_has`'s own docstring
  records). The record side mutates the set through `_as_set(...)` and keys it
  by `_as_str(name)`, so record and lookup agree on one text key.
- The three raw helper-name reads go through `_as_str`: the
  `__mojo_box_new_i64` unwrap in `_record_bool_valued`, and in
  `is_python_bool_expr` the `__mojo_box_get_i64` comparison and the `bool(x)`
  arm's `TypeLattice.is_cpp_bool(...)` lookup (which fed the erased handle
  straight into the type view).

On the reference path `_as_str`/`_as_set` are identities, so reference
behaviour is unchanged (the part 2 pin still reads `ipnb`/`n`/`bb`/`ii`).

New quick test: `test_gir_selfhost_worklist_part4_part3_part3.py` models the
compiled path (a normalizing stand-in for the `_as_str` view plus a recording
`_as_set` view) and runs the REAL record -> lookup round trip. Before this
edit it fails (raw erased handles miss the set; the `bool(x)` arm raises
`AttributeError: '_Erased' object has no attribute 'strip'` in the type view);
after it, all compiled-path cases answer True and the reference controls are
unchanged. Run: `python3 test_gir_selfhost_worklist_part4_part3_part3.py`.

Guards run with the edit: part 2 (`ipnb`/`n`/`bb`/`ii`) PASS;
`test_rowless_list_repr.py` PASS; `python3 tools/suite.py stdlib` exit 0
(stdlib-syntax PASS, stdlib-dylib DISABLED on its own gate doc, peak 3.8 GB).
Part 1's test (`test_gir_selfhost_worklist_part4_part3_part1.py`) still fails
its two identity (`is`) assertions on clean master HEAD `35ecb374c` in a
baseline worktree — pre-existing (the consumers are now wrapper functions),
identical before and after this edit, not a regression here.

Two named guards could not complete on this saturated machine (load average
33-43 during the runs) and both failures reproduce identically on the clean
baseline, so neither is this edit: `test_mixed_kind_name_representation.py`
passes its first nine cases, then a case binary hits the test's 60 s timeout
under load (the same timeout reproduces on clean master for the same first
case; the isolated `list_then_int_print` case builds and runs correctly with
this edit, printing `[1, 2]` then `3`); and
`test_ptr_registry.py --group kinds_table` fails its tripwire static assert
(`sizeof(MojoList) == 40`) identically on clean master — a stale tripwire,
not a kinds regression. Re-run both guards when the machine is quieter
before treating them as evidence against this edit.

Still NOT done (unchanged): the self-host measurement and the Done-when test
`SELFHOST_OUT=<built dir> python3 test_gir_selfhost_worklist_part4_part3.py`.
That build is ~10 GB, over this worker's 8 GB memslot cap, so it belongs to
the integrator. Next step for the build holder: build master once with this
edit, probe `[None]`, `[True]`, `x = True; [x]` and `[1, "two", None, True]`,
record the four `mojo_list_set_kinds` strings here, and delete this doc only
in the commit where `19_repr_containers.py` probes `identical` with `ipnb`
and `n` rows. If `x = True; [x]` still reads `i` there, the remaining suspect
is the `_bool_valued` membership reaching a different set object on the
compiled path than `_record_bool_valued` writes; if `[True]`/`[None]` read
`i`, the literal arms (`isinstance(node, BoolLiteral)` /
`is_none_literal_expr`) are the failing detection, per the decision table
above.

## PARKED (2026-12-13, owner directive — cold resume)

Claim: `a20at-gir-selfhost-worklist-`. Branch: `work/a20at-gir-selfhost-worklist-`
(the claim is not released; resume from this branch, not from a fresh checkout).
This doc was moved from `bugs/mid/` to `bugs/xhard/` by the park commit.

Commits on the branch, in order:

- `7477c2c07` — round-1 partial fix: key `_bool_valued` by name text through
  the `_name_set_has`/`_as_str`/`_as_set` views (both lookups and the record
  side; box-helper names and the `bool(x)` lookup through `_as_str`), plus the
  compiled-path model test `test_gir_selfhost_worklist_part4_part3_part3.py`
  and the 2026-12-12 Status entry above.
- `06829d369` — checkpoint: `_SELFHOST_SIGS['jit_compile_and_execute']` arity
  6 -> 7 in `gimple_codegen.py`, pinned in `test_gimple.py`'s
  handwritten-signature guard (see measured evidence).
- The park commit (immediately after `06829d369`): this doc move + section.
  Accumulated work is landed to master as-is by the landing stack; this doc
  is the resume writeup.

Measured evidence:

- Round 1: part-3 model test fails before `7477c2c07`, passes after; part-2
  pin (`ipnb`/`n`/`bb`/`ii`) PASS; `test_rowless_list_repr.py` PASS;
  `python3 tools/suite.py stdlib` exit 0 (before the sig fix).
- First self-host build attempt (after `7477c2c07`, `--gb 30`): gcc failed
  with `conflicting types for 'jit_compile_and_execute'` — forward declaration
  6 parameters (`_SELFHOST_SIGS`, `gimple_codegen.py`) against the definition's
  7. Root cause is master commit `0380f37fa`, which added `gcc_extra_flags`
  to `fire.py:jit_compile_and_execute` without updating the sig table; the
  `test_gimple.py` guard did not catch it because `jit_compile_and_execute`
  was absent from its `subjects`. Fixed by `06829d369`; after it, an
  `inspect.signature` arity check passes for every `_SELFHOST_SIGS` subject
  (jit 7=7, Parser/Interpreter rows unchanged).
- Pre-existing, baseline-identical on clean master `35ecb374c` (not this
  branch's edits): part-1 test's two identity assertions;
  `test_mixed_kind_name_representation.py` 60 s case timeouts under load
  (first nine cases pass; isolated `list_then_int_print` case correct);
  `test_ptr_registry.py --group kinds_table` tripwire
  `sizeof(MojoList) == 40` assert.

Exact remaining items, in order:

1. Complete one self-host build including `06829d369`:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label a20at-gir-selfhost-worklist- -- python3 tools/selfhost_probe.py build <dir>`
   (a build was queued/running in the background at park time and is
   UNVERIFIED — check for a produced `mojo_selfhost` binary first; one
   earlier attempt was killed before starting when the harness daemon
   stopped, and `--gb 30` builds queue long under sibling-lane contention).
2. Probe the four shapes against the reference and read
   `mojo_list_set_kinds` in each `.ci`: `[None]` -> `n`, `[True]` -> `b`,
   `x = True; [x]` -> `b`, `[1, "two", None, True]` -> `ipnb` (plus the nested
   `{"outer": {"inner": [None]}}` -> `n`). Then run the Done-when test:
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`.
3. If all shapes pass: delete this doc in the same commit and run
   `python3 tools/dangling_doc_refs.py --ratchet` until clean. If `[x]` still
   reads `i`: remaining suspect is `_bool_valued` reaching a different set
   object compiled vs reference. If `[True]`/`[None]` read `i`: the literal
   arms (`isinstance(node, BoolLiteral)` / `is_none_literal_expr` in
   `mojo/middle/exprtypes.py`, `_list_literal_slot_kind` in
   `mojo/backend_gimple/emit_exprs.py`) are the failing detection — use the
   decision table above; do not touch `_LITERAL_SLOT_KIND_LONG` /
   `_STRUCT_KIND_BYTE` unless the runtime row alone cannot carry a shape.
4. Re-verify after any further code change: part-2 pin, part-3 model test,
   `test_rowless_list_repr.py`, the `test_gimple.py` handwritten-signature
   guard, `python3 tools/suite.py stdlib` exit 0 (owed again after
   `06829d369`, which touches `gimple_codegen.py`), and re-run
   `test_mixed_kind_name_representation.py` + `test_ptr_registry.py
   --group kinds_table` when the machine is quieter.

Blockers/caveats: no completed self-host build or probe exists yet for this
branch (item 1-2 unverified); memslot queue contention is the practical
blocker, not code. Do not weaken the Done-when assertions to pass.

## Status (2026-12-13, a20n90-gir-selfhost-worklist-part4-pa resume) — planning round, build admission blocked

Verdict: planning (outcome 3). No code changed this round. The PARKED
enablers are on master and this round re-verified the reference/model
halves on the resumed HEAD, but no self-host binary built from this tree
exists, so NO per-shape probe verdict is claimed. The doc is NOT deleted.

### State on this HEAD (measured)

- Unpark move: `b2497c0c0` (`git mv` bugs/xhard -> bugs/hard, alone).
  Base HEAD before the move: `3f3aefbd2`. Claim
  `a20n90-gir-selfhost-worklist-part4-pa`, branch
  `work/a20n90-gir-selfhost-worklist-part4-pa`.
- `7477c2c07` (bool-name `_bool_valued` text keying + part-3 model test)
  and `06829d369` (`_SELFHOST_SIGS` jit arity 6->7 + `test_gimple.py`
  guard pin) are both ancestors of HEAD (`git merge-base
  --is-ancestor` verified this round). Do not re-land either.
- Current arm locations (supersede the PARKED estimates):
  `_list_literal_slot_kind` `mojo/backend_gimple/emit_exprs.py:13067`
  (`'n'` arm first at `:13068`, bool arm via `is_python_bool_expr` at
  `:13084`, fallthrough `slot_kind_byte(et)` at `:13086`);
  `_literal_slot_kinds` at `emit_exprs.py:13392`;
  `is_none_literal_expr` `mojo/middle/exprtypes.py:1013`;
  `is_python_bool_expr` `exprtypes.py:1026` (bare `BoolLiteral` arm at
  `:1078`); `_record_bool_valued` `mojo/backend_gimple/emit_stmts.py:523`;
  `_SELFHOST_SIGS` at `gimple_codegen.py:554`, jit row at `:672`
  (7 params, `_Bool` return).

### Reference / model halves re-verified this round (on resumed HEAD)

    python3 test_gir_selfhost_worklist_part4_part3_part2.py
    PASS mixed-none-bool ['ipnb'] / nested-none ['n'] / bool-pair ['bb'] / int-control ['ii']
    python3 test_gir_selfhost_worklist_part4_part3_part3.py
    PASS: _bool_valued keys by name text on both sides (compiled-path model flips; reference path unchanged)
    python3 test_gir_selfhost_worklist_part4_part3_part1.py
    PASS: is_none_literal_expr is one definition, consumers agree, truth table holds
    python3 test_rowless_list_repr.py
    PASS rowless_list_repr
    python3 test_ptr_registry.py --group kinds_table
    Results: 4 passed, 0 failed

Two PARKED "pre-existing" failures no longer reproduce on this HEAD and
should not be carried forward as blockers: part-1's two identity
assertions (part-1 test now passes outright, above) and the
`kinds_table` `sizeof(MojoList) == 40` tripwire (now 4/4 PASS, above).
Re-derive from the runs above, not from the PARKED caveats.

Sig-guard arity half re-verified directly (the subjects/table mapping
`test_gimple.py:13930-14011` resolves off the real function objects):
35 subjects, 0 uncovered rows, 0 arity mismatches; jit row 7 params =
`inspect.signature(fire.jit_compile_and_execute)` 7. The return-type
half of that guard (needs generated C via a full `test_gimple.py` run)
was NOT re-run this round and is not claimed.

Done-when test without a binary, by its own design:

    python3 test_gir_selfhost_worklist_part4_part3.py   (SELFHOST_OUT unset)
    FAIL: SELFHOST_OUT is unset...   (exit 1)

`test_mixed_kind_name_representation.py` did not complete this round:
under load averages 18-22 a case binary sat at ~48 s (its per-case
timeout is 60 s), the same documented load-timeout mode as the PARKED
round. This lane's own wrapper tree (bash/timeout/python/case-exe,
each pid identified by `ps` before SIGTERM) was killed and verified
gone; the test is recorded as NOT RUN to completion here, neither
pass nor fail, and should be re-run when the machine is quieter.

### Build admission (measured queue; no probe verdict exists)

- A gb30 `--minutes 240` build from THIS tree was enqueued under
  `tools/memslot.py` (label `a20n90-gir-selfhost-worklist-part4-pa`,
  ticket 2994, absolute out dir under this worktree's `build/`).
  At enqueue the ledger showed 10 tickets ahead in strict FIFO —
  head ticket 2506 (gb30, already waiting ~4.3 h), three gb24 tickets
  of a running gate suite, the queued gb30 sibling builds (#2967,
  #2971), and smaller queued jobs — with system used 106.6 GB rising
  to 117.7 GB against the 120 GB system cap and 0 GB of the 96 GB
  budget reserved, so no gb30 job could admit (admission needs
  system used at or below ~90 GB).
- The queued wrapper (memslot pid 920 under its bash wrapper 917,
  identified by `ps` tree walk) was killed by exact pid (SIGTERM);
  ticket 2994 is gone from the ledger and no `mojo_selfhost` binary
  was produced in the out dir. Queued sibling builds are not proof
  for this tree (the self-host fingerprint folds in the build source
  dir, so a sibling binary is a different key) and were not used. No CAS
  shortcut exists for a fresh worktree path.

### Exact integrator steps (next round, in order)

1. `python3 tools/memslot.py status` until the FIFO head clears
   (system used at or below ~90 GB, gb30 tickets ahead gone). Do not
   jump the queue or raise the cap.
2. Build from this tree with an ABSOLUTE out_dir:
   `python3 tools/memslot.py --gb 30 --minutes 240 --label <label> -- python3 tools/selfhost_probe.py build <abs-dir>`
3. Probe `tools/pydiff_corpus/strings/19_repr_containers.py` and read
   the `mojo_list_set_kinds` rows in its `.ci`; also probe the single
   shapes `[None]` -> `n`, `[True]` -> `b`, `x = True; [x]` -> `b`,
   `[1, "two", None, True]` -> `ipnb` (nested `[None]` -> `n` is in
   the corpus file). Record the four strings per shape here.
4. `SELFHOST_OUT=<abs-dir> python3 test_gir_selfhost_worklist_part4_part3.py`
   must pass in the fixing commit.
5. Branches after the reading (unchanged decision table, current lines):
   - all shapes correct: no code change; delete this doc (from
     `bugs/hard/`) in the same commit and run
     `python3 tools/dangling_doc_refs.py --ratchet` to zero NEW.
   - `[x]` = `i` only: the `_bool_valued` lookup reaches a different
     set object on the compiled path than `_record_bool_valued`
     writes (`exprtypes.py:1080/1128` vs `emit_stmts.py:523`).
   - `[True]` = `i`: the bare `BoolLiteral` arm (`exprtypes.py:1078`)
     is the failing detection.
   - `[None]` = `i`: the `'n'` arm (`emit_exprs.py:13068` ->
     `exprtypes.py:1013`) answered False compiled-only.
   - singles correct, composite wrong: slot order in
     `_literal_slot_kinds` (`emit_exprs.py:13392`).
   Do not touch `_LITERAL_SLOT_KIND_LONG` / `_STRUCT_KIND_BYTE` unless
   the runtime row alone cannot carry a shape.
6. Verification owed for any code change: part-1/part-2/part-3-model
   tests + `test_rowless_list_repr.py` + `test_ptr_registry.py
   --group kinds_table` + `test_mixed_kind_name_representation.py`
   (above) + full `test_gimple.py` sig guard +
   `python3 tools/suite.py stdlib` exit 0 (`MEMLIMIT_GB=8` rerun ok).
   No gate/bootstrap/native/full check by the lane.

This round's own stdlib run (no code changed here; this discharges the
PARKED item-4 stdlib debt owed after `06829d369` on this HEAD):

    MEMLIMIT_GB=8 python3 tools/suite.py stdlib
    exit 0 — 1 passed (stdlib-syntax, 105.6 s, peak 4.4 GB),
    1 disabled (stdlib-dylib, on its own gate doc, not run)

## Status (2026-12-13, a20n227-gir-selfhost-worklist-part4-pa) — reference half fresh; binary probe still owed

Verdict this round: partial (binary-probe part of Done-when not yet
observed). No code changed. This doc is NOT deleted: Done-when requires
`SELFHOST_OUT=<built dir> python3 test_gir_selfhost_worklist_part4_part3.py`
passing against a binary built from this tree, and no such binary was
observed this round. Claim `a20n227-gir-selfhost-worklist-part4-pa`,
branch `work/a20n227-gir-selfhost-worklist-part4-pa`, base HEAD
`c0420eb41` (verified equal to `master` at branch point).

### Ancestor checks against master (measured this round)

All verified ancestors of both HEAD and `master`
(`git merge-base --is-ancestor`):

- `7477c2c07` — bool-name `_bool_valued` text keying + part-3 model test.
- `06829d369` — `_SELFHOST_SIGS` `jit_compile_and_execute` arity 6->7 +
  `test_gimple.py` guard pin. Re-verified directly this round: sig row
  7 params (`_Bool` return) = `inspect.signature(fire.jit_compile_and_execute)`
  7 params.
- `d6c9a9042` — part 1, one shared `is_none_literal_expr` predicate.
- `210674c0d` + landing `4c14a5ecd` — child
  `part3-part3-part2` pin (a20n218, closed full, doc deleted). Its pin
  `test_gir_selfhost_worklist_part4_part3_part3_part2.py` is on disk and
  passes below. Sibling child `part3-part3-part1` is held by lane
  a20n224; untouched here.

Current arm locations on this HEAD (supersede earlier estimates):
`_list_literal_slot_kind` `mojo/backend_gimple/emit_exprs.py:13228`
(`'n'` arm at `:13229`, bool arm via `is_python_bool_expr` at `:13245`,
fallthrough at `:13247`); `_literal_slot_kinds` at `emit_exprs.py:13553`;
`is_none_literal_expr` `mojo/middle/exprtypes.py:1013`;
`is_python_bool_expr` `exprtypes.py:1026`; `_record_bool_valued`
`mojo/backend_gimple/emit_stmts.py:523`; `_SELFHOST_SIGS`
`gimple_codegen.py:554`, jit row at `:672`.

### Reference half, run fresh this round

    python3 test_gir_selfhost_worklist_part4_part3_part1.py
    PASS: is_none_literal_expr is one definition, consumers agree, truth table holds
    python3 test_gir_selfhost_worklist_part4_part3_part2.py
    PASS mixed-none-bool ['ipnb'] / nested-none ['n'] / bool-pair ['bb'] / int-control ['ii']
    python3 test_gir_selfhost_worklist_part4_part3_part3_part2.py
    PASS none-single ['n'] / true-single ['b'] / name-bound-bool ['b'] /
    mixed-none-bool ['ipnb'] / dict-nested-none ['n'] /
    none-name-control ['o'] / int-control ['ii'] /
    corpus-19_repr_containers ['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']
    python3 test_gir_selfhost_worklist_part4_part3_part3.py
    PASS: _bool_valued keys by name text on both sides
    python3 test_rowless_list_repr.py
    PASS rowless_list_repr
    python3 test_ptr_registry.py --group kinds_table
    Results: 4 passed, 0 failed

Reference-vs-CPython on the corpus (programmatic comparison):
`python3 fire.py run tools/pydiff_corpus/strings/19_repr_containers.py`
vs `python3` on the same file — both exit 0, stdout identical, stderr
identical.

Done-when test without a binary, by its own design:

    python3 test_gir_selfhost_worklist_part4_part3.py   (SELFHOST_OUT unset)
    FAIL: SELFHOST_OUT is unset. This test needs a built self-hosted
    compiler (tools/selfhost_probe.py build <dir>) and must not skip.
    exit 1

### Binary probe

One gb30 build attempt was enqueued under `tools/memslot.py`
(label `a20n227-gir-selfhost-worklist-part4-pa`, ticket 3913). At
enqueue the ledger read `reserved 90.0 GB, free 6.0 GB` with three gb30
holds ahead (a sibling build, an unattributed `python3`, and
`a20n221-whole-dump`), so the ticket sat WAIT behind them. Its outcome
is recorded in the follow-up entry on this branch. No sibling or CAS
binary is treated as proof for this tree (the self-host fingerprint
folds in the build source dir). The fleet-wide known blocker
`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` (round 1 landed; round 2
in flight in lane a20n221) is the expected gcc-red locus if admission
produces diagnostics; record the first errors verbatim and do not
delete this doc unless the probe observes `identical` with `ipnb`/`n`
rows.

### Exact remaining steps (unchanged decision table)

1. Admit/build once from this tree: `python3 tools/memslot.py --gb 30
   --minutes 240 --label <label> -- python3 tools/selfhost_probe.py
   build <abs-out-dir>`, then probe `19_repr_containers.py` plus the
   single shapes `[None]` -> `n`, `[True]` -> `b`, `x = True; [x]` -> `b`,
   `[1, "two", None, True]` -> `ipnb`.
2. `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`
   must pass in the fixing commit; then delete this doc in the same
   commit and run `python3 tools/dangling_doc_refs.py --ratchet` to
   zero NEW.
3. Failure branches: `[x]`=`i` only -> `_bool_valued` reach mismatch
   (`exprtypes.py` lookups vs `emit_stmts.py:523` record side);
   `[True]`=`i` -> bare `BoolLiteral` arm in `is_python_bool_expr`;
   `[None]`=`i` -> `'n'` arm (`emit_exprs.py:13229` ->
   `exprtypes.py:1013`); singles right, composite wrong -> slot order
   in `_literal_slot_kinds` (`emit_exprs.py:13553`). Do not touch
   `_LITERAL_SLOT_KIND_LONG` / `_STRUCT_KIND_BYTE` unless the runtime
   row alone cannot carry a shape.

### Build outcome (same round, follow-up to the entry above)

The gb30 attempt above was admitted after its WAIT (ticket 3913;
ceiling 30.0 GB) and ran to completion: `build failed`, child exit 1,
peak 18.1 GB, build exit 1, out dir empty — no `mojo_selfhost` was
produced, so no probe verdict exists and Done-when is NOT met. This
doc stays open. First gcc/g++ diagnostics, verbatim (paths shortened
to file:line form):

    link_inline_module.cpp:376:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope
      376 |         co_await __mgco_contextlib__run_word_Awaiter{__mgco_contextlib__run_word_impl (w).h};

in `_mojoasync_AsyncExitStack___aexit___Task ..._impl(int64_t, int64_t, int64_t, int64_t)`,
from `g++-mp-15` on the link-mode inline-module cpp unit (exit 1).
Subsequent diagnostics in the generated closure, verbatim:

    emit_nvidia.py:110:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_init'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter___init__'? [-Wimplicit-function-declaration]
    emit_nvidia.py:452:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_finish'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter___init__'? [-Wimplicit-function-declaration]
    emit_nvidia.py:1389:10: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_note_param'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__compare'? [-Wimplicit-function-declaration]
    emit_nvidia.py:1389:97: error: unexpected RHS for assignment before ';' token
    emit_nvidia.py:1456:10: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_target_ctype'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__param_type'? [-Wimplicit-function-declaration]
    emit_nvidia.py:1456:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_check_store'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__elem_type'? [-Wimplicit-function-declaration]
    emit_nvidia.py:1478:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_check_operation'; did you mean 'mojo_backend_gimple_emit_metal_MetalEmitter__f8_check_operation'? [-Wimplicit-function-declaration]
    myinterpreter.py:9237:1: error: invalid types in conversion to integer
    myinterpreter.py:9288:1: error: invalid types in conversion to integer
    myinterpreter.py:11983:1: error: invalid types in conversion to integer

These loci belong to the fleet blocker lane
(`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`, round 2 in flight in
lane a20n221), not to this doc: do not fix them here, and do not
treat any sibling binary as proof. Once that blocker lands, redo
step 1 of "Exact remaining steps" from a fresh master and delete this
doc only in the commit where `19_repr_containers.py` probes
`identical`.

## Status (2026-12-14, a20n296-gir-selfhost-worklist-part4-pa ROUND 2) — fresh gb30 build RED at a new locus; doc NOT deleted

Verdict: partial/blocked (build-red round). No code changed. Done-when
is NOT met: no self-host binary was produced from this tree, so no
probe verdict (`identical` or per-shape `mojo_list_set_kinds` reading)
exists and this doc is retained, not deleted. Claim
`a20n296-gir-selfhost-worklist-part4-pa`, branch
`work/a20n296-gir-selfhost-worklist-part4-pa`, base HEAD `828400795`.

### Build (measured, from this tree only)

One fresh build, correct fleet form, absolute out dir under this
worktree's `build/`:

    python3 tools/memslot.py --gb 30 --minutes 60 --label a20n296-gir-selfhost-worklist-part4-pa -- python3 tools/selfhost_probe.py build <abs-out-dir>

Admitted after a WAIT (at enqueue: 96.0 of 96.0 GB in use, 0 ahead in
line; ceiling 30.0 GB). Result: `build failed`, child exit 1, peak
19.6 GB, out dir empty — no `mojo_selfhost` binary. No sibling or CAS
binary was substituted as proof.

This contradicts the green-build state recorded for `879acb224`
(a20n253): on this HEAD the build now fails earlier and elsewhere.
`git log 879acb224..HEAD -- mojo/backend_gimple/emit_calls.py` names
`2e6305b70` (gate pydiff-ratchet three binder fixes) and its landing
`828400795`; the failing locus is in that file, not in the
literal-slot arms this doc owns.

First diagnostics, verbatim (absolute source-dir prefix shortened to
the repo-relative file path; wording otherwise exact):

    # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused

That refusal prints twice, then `Compilation failed:`. Subsequent
gcc diagnostics in the generated closure, verbatim (repo-relative):

    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
    mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4893:10: error: implicit declaration of function 'mojo_middle_resolve_shared__is_none_literal_9f63a2'; did you mean 'mojo_middle_module_shared__gmi_as_str_9f63a2'? [-Wimplicit-function-declaration]

Measured locus in this tree: `_lower_outer_closure_call`
(`mojo/backend_gimple/emit_calls.py:13455`) binds `full_arg_pairs`
both to a list comprehension headed by the env-struct pair
(`[(f'{ci.env_struct} *', ...)] + arg_pairs`) and to bare
`arg_pairs` in the `else` arm.

### Reference half, run fresh this round (exit 0 each)

    python3 test_gir_selfhost_worklist_part4_part3_part2.py
    PASS mixed-none-bool ['ipnb'] / nested-none ['n'] / bool-pair ['bb'] / int-control ['ii']
    python3 test_gir_selfhost_worklist_part4_part3_part3.py
    PASS: _bool_valued keys by name text on both sides (compiled-path model flips; reference path unchanged)
    python3 test_gir_selfhost_worklist_part4_part3_part3_part2.py
    PASS none-single ['n'] / true-single ['b'] / name-bound-bool ['b'] / mixed-none-bool ['ipnb'] / dict-nested-none ['n'] / none-name-control ['o'] / int-control ['ii'] / corpus ['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']

No compiled-path code was touched this round, so no stdlib-syntax /
test_gimple delta is owed by this round; those remain owed by any
future code change below.

### Exact remaining steps (unchanged)

1. Once the fleet self-host build is green again on a fresh master
   (the `emit_calls` locus above belongs to that lane, not this doc;
   do not fix it here), rebuild from that tree: gb30 fleet form above.
2. Probe the four shapes plus the corpus file, read
   `mojo_list_set_kinds` per shape (`[None]` -> `n`, `[True]` -> `b`,
   `x = True; [x]` -> `b`, `[1, "two", None, True]` -> `ipnb`, corpus
   row `n` for the dict-nested inner `[None]`), then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`
   must pass with verdict `identical`.
3. Only in that identical-observed commit: delete this doc, repair
   citations of it, and run the dangling-refs ratchet to zero NEW.
   Failure branches remain the decision table above (`[x]`=`i` ->
   `_bool_valued` reach; `[True]`=`i` -> bare `BoolLiteral` arm;
   `[None]`=`i` -> `'n'` arm; singles right/composite wrong -> slot
   order). Do not touch the long-form slot-kind tables unless the
   runtime row alone cannot carry a shape.

