SPLIT: GIR_selfhost_worklist-part4-part3-part2, GIR_selfhost_worklist-part4-part3-part3 (part 1 landed: the one shared `is_none_literal_expr` predicate in `mojo/middle/exprtypes.py`, pinned by `test_gir_selfhost_worklist_part4_part3_part1.py`; its doc is deleted. The part 3 detection fixes landed too (`d6c9a9042`, `7477c2c07`) and are pinned under the compiled-path model by `test_gir_slot_kind_compiled_model.py`; the five-shape verdict on a from-tree binary remains, in `bugs/focus/GIR_selfhost_worklist-part4-part3-part3-part3.md`, doc retained)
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

## Status

### 2026-12-10 — planning round (no fix landed; self-host build not available to this worker)

Landed: `test_gir_selfhost_worklist_part4_part3.py`, the `## Done when` test, implemented as
specified. Its kinds parser is checked against the reference `.ci` (rows `['ipnb', 'n']`,
`check_ci` returns no problems). Run with `SELFHOST_OUT` unset it FAILS, as required; it has
NOT yet been run against a built self-hosted binary, so it is unproven red-before/green-after.

Measured, reference (`python3 fire.py --dump-full` of `[1, "two", None, True]` and
`{"outer": {"inner": [None]}}`, 2026-12-10):
- `[1, "two", None, True]`: `mojo_list_set_kinds(_t1, _slit "ipnb")`, slot order correct.
- `{"outer": {"inner": [None]}}`: inner list gets `mojo_list_set_kinds(_t14, _slit "n")`.
- No `_struct_slot_kinds` static row is emitted for `ipnb` (`set(_kinds) <= _LITERAL_SLOT_KIND_LONG`
  fails because `b`/`n` are absent from that table). The runtime row alone carries the shape,
  so per the Notes, the long-form tables should be left alone unless the self-host probe shows otherwise.

Not measured (the blocker): the self-hosted binary's `set_kinds` strings for the same two
literals. Building it is ~15 min / ~10 GB (`tools/selfhost_probe.py build`), which a light worker
may not run; the integrator must run it.

Next step (exact):
1. `python3 tools/selfhost_probe.py build <dir>`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`. Record the result.
2. If it fails, the self-hosted `.ci` for `k.mojo`-style probes shows which kinds string is
   produced. Hypothesis to test first: `_is_none_literal` (emit_exprs.py ~11865) is
   `isinstance(e, gimple_ctypes.NoneLiteral)`, and `is_python_bool_expr` walks expression shape. In
   the compiled compiler, if the AST arrives boxed, both return False. A `None` slot then falls to
   `slot_kind_byte(int64_t)` = `'i'` and a `True` slot to `'i'`. The fix is detection (a
   presence test that does not depend on the node's boxing class), not a table change.
3. Confirm the hypothesis with a single-literal probe before changing code, then fix in
   `_is_none_literal` / `_list_literal_slot_kind` only. Do not add a second repr dispatch path.

### 2026-12-11 — re-check of the hypothesis (still no fix; self-host build not run)

Found while re-reading the code for step 2:

- The hypothesis as written is stale. `mojo/backend_gimple/emit_exprs.py:11885`
  `_is_none_literal` is NOT only `isinstance(e, gimple_ctypes.NoneLiteral)`: it also
  accepts `IdentExpr` with `TypeLattice.is_none_type(e.name)`, and the parser gives `None`
  exactly that shape (`fire_compiler.py` has no `None` literal node; `None` is a name). So
  the None arm of `_list_literal_slot_kind` rests on the `IdentExpr` test. Whether THAT test
  survives the compiled compiler's boxing is the open question; the `NoneLiteral` half is
  irrelevant to the probe literal.
- Duplicate detection: `mojo/middle/resolve_shared.py:3462` defines a second
  `_is_none_literal` with only the `IdentExpr` arm and a docstring that says `NoneLiteral` is
  never constructed. Two definitions of one predicate, differing in shape, is the
  CLAUDE.md "consolidate duplicates" case. Consolidate it in the fix round (one predicate,
  imported where both files need it), not as a side change here.
- `is_none_type` (`mojo/middle/types.py:773`) is `_elem_name(t) == 'None'`, a string test on
  a TYPE name. It is reached from the `IdentExpr` arm with `e.name`, which is a plain string
  in the reference; the boxed case must be measured, not assumed.

Test status this round: `env -u SELFHOST_OUT python3 -I test_gir_selfhost_worklist_part4_part3.py`
prints `FAIL: SELFHOST_OUT is unset ...` and exits 1 (fails, does not skip). It is still
unproven red-before/green-after because no self-hosted binary was built.

Next step (unchanged in substance, sharper): run step 1 on the integrator side, then in the
probe's `.ci` for `[1, "two", None, True]` check whether the `None` slot is `'n'` or `'i'`.
If `'i'`, the failing arm is the `IdentExpr` one; add a single-literal probe to isolate
`is_none_type(e.name)` against a boxed `IdentExpr` before touching any code, and fold the
two `_is_none_literal` definitions into one in the same commit as the fix.

### 2026-12-13 — partial/planning round (branch `work/a20n22-gir-selfhost-worklist-part4-pa`; self-host measurement still blocked)

Landed this round (test only, no compiler change):
- `test_gir_selfhost_worklist_part4_part3_part1.py` fixed and green. It FAILED on
  the incoming tree: it pinned part 1's consolidation by callable identity
  (`emit_pred is pred`), but a700544b9 (2026-12-12, see below) deliberately turned
  the consumers into delegating defs. The pin now checks agreement with
  `is_none_literal_expr` on every case plus the union truth table. Run:
  `python3 test_gir_selfhost_worklist_part4_part3_part1.py` → PASS.

Measured this round (reference path, this tree):
- `test_gir_selfhost_worklist_part4_part3_part2.py` PASS: rows `ipnb`, `n`, `bb`, `ii`.
- Whole-file `19_repr_containers.py` through `compile_to_gimple`: kinds rows
  `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']`; this file's `check_ci`
  (the part-3 test's own parser) returns no problems against the reference `.ci`.
- Single-TU compiled run of `19_repr_containers.py` vs CPython (`test_gimple_runner`
  harness): byte-identical stdout, incl. `[1, 'two', None, True]` and
  `{'outer': {'inner': [None]}}`. (The `fire.py build` link-mode exe instead dies
  on a dyld stdlib symbol in this environment — unrelated to kinds.)
- Doc-named neighbours PASS: `test_mixed_kind_name_representation.py` (20/20 vs
  CPython), `test_rowless_list_repr.py`. Interpreter `fire.py run` of 19 also
  matches CPython. `test_ptr_registry.py --group kinds_table` not run this round.

Why the self-hosted half is now expected to differ from the Dec-11 hypothesis:
part 1 landed the shared predicate in `mojo/middle/exprtypes.py` but consumers
reached it via renamed imports (`from ... import is_none_literal_expr as
_is_none_literal`), which the self-hosted compiler lowers to the weak
"unavailable in compiled mode" stub returning 0 — i.e. `_is_none_literal`
answered False for every element when compiled, exactly the boxed-detection
failure hypothesised above. a700544b9 ("Self-host: real defs for
imported-alias None predicates") converted those to real delegating defs in
`emit_exprs.py`, `resolve_shared.py` and `emit_infra.py`, restoring the `'n'`
arm under the compiled compiler. The bool arm needs no equivalent fix on this
reading: `_list_literal_slot_kind` calls `gimple_exprtypes.is_python_bool_expr`
(a module-qualified call to a real def) and its `BoolLiteral` arm is the same
`isinstance` mechanism the bootstrap-green compiled compiler already relies on
for every other AST shape; `slot_kind_byte` is string-based. The long-form
tables stay untouched: the reference `.ci` above carries `ipnb`/`n` with no
`_struct_slot_kinds` row, so the runtime row alone carries these shapes.

Blocker (why the done-when test is still unrun): building a self-host binary
from this tree did not complete this round. `python3 tools/suite.py mojoc`
(cache miss) sat in the memslot queue ~37 min at ticket #2: admission needs
system-used ≤96 GB for a 24 GB reservation, but the machine measured ~109 GB
used (~99 GB wired) throughout, so the queue never moved; killed by exact pid.
Sibling lanes building from near-base trees in the same window also failed
(no binary produced; one enumerated 34 gcc errors in generated C). This is a
machine/build-state blocker, not evidence about the kinds bytes.

Next step (exact, integrator side):
1. When the self-host build is admitted / the tree builds again:
   `python3 tools/selfhost_probe.py build <dir>`, then
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`.
2. Expected: `identical` verdict and rows `ipnb` + `n` in the probe `.ci`
   (the reference rows measured above). If it passes, delete this doc in that
   commit (fix citations in `bugs/hard/GIR_selfhost_worklist-part4.md`'s SPLIT
   line and `bugs/hard/README.md`'s table row; run
   `python3 tools/dangling_doc_refs.py --ratchet`).
3. If a slot comes back `'i'`: isolate with a single-literal probe
   (`x = [None]` / `x = [True]`) through the built binary before touching code;
   the suspect arms in order are `is_none_literal_expr`'s `IdentExpr` test
   (`mojo/middle/exprtypes.py`) and `is_python_bool_expr`'s `BoolLiteral` arm.
   Do not add `b`/`n` to `_LITERAL_SLOT_KIND_LONG` unless the probe shows a
   static row is required.
Proving tests: the done-when test above, plus part 1 (agreement pin) and
part 2 (reference rows) staying green.

### 2026-12-14 — reference-half refresh (a20n324; no gb30 run, doc stays)

Regression status checked first: the self-host build regression doc's
latest Status (a20n304 round 1, fix `b4c7e0669` landed `237042a19`)
still reports the fleet gb30 confirmation pending, so under this
lane's scope no duplicate gb30 build was run (the regression lane
a20n320 holds the same-base confirmation; sibling gb30 builds were
in flight on this machine). The Done-when here is not reference-only,
so the doc is not deleted this round.

Fresh reference measurements at HEAD `0989ef6a0` (unchanged from the
2026-12-13 round, re-derived not copied):
- Done-when test with `SELFHOST_OUT` unset: fails as designed, exit 1.
- `tools/pydiff.py tools/pydiff_corpus/strings/19_repr_containers.py`:
  `1 programs: OK 1`, exit 0 (compiled reference vs CPython).
- Whole-file `compile_to_gimple` of `19_repr_containers.py`: kinds rows
  `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']`; this doc's
  `check_ci` returns no problems (no `'i'` substituted for a `None`/
  `bool` slot; no static `_struct_slot_kinds` row needed).
- Interpreter `fire.py run` of 19 is byte-identical to CPython.
- Neighbours PASS: part 1 agreement pin, part 2 reference rows
  (`ipnb`, `n`, `bb`, `ii`), `test_mixed_kind_name_representation.py`
  (20/20 vs CPython), `test_rowless_list_repr.py`, and
  `test_ptr_registry.py --group kinds_table` (4 passed: gcc -O0/-O2,
  clang ASan; this group was not run in the 2026-12-13 round).

No compiler change landed: the reference already matches CPython and
the owed fix recorded on 2026-12-13 (`a700544b9`'s real delegating defs
restoring the `'n'` arm under the compiled compiler) is already on this
tree. Remaining is exactly step 1–2 of the 2026-12-13 entry: once the
regression doc reports fleet green on master, run the fleet-form gb30
build from this tree, then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`;
on `identical` + rows `ipnb`/`n`, delete this doc in the same commit
and keep `tools/dangling_doc_refs.py --ratchet` at zero NEW citations.
(The earlier green-baseline build fix is `0df15425b`; do not cite its
deleted doc by path.)

### 2026-12-14 — round 2 reference refresh (a20n372; no gb30 run, doc stays)

Regression checked first: the regression doc's latest Status (a20n304
round 1, fix `b4c7e0669` landed `237042a19`) still reports the fleet
gb30 confirmation pending, and no fleet-green report exists on master
or on branch `work/a20n320-codegen-selfhost-build-regressed` (tip
`237042a19`); a recent landed sibling (`9ccd03f7c`) likewise notes that
confirmation build in flight. Under this lane's scope the gb30 build
runs only once the regression doc reports fleet green, so no duplicate
gb30 build was run this round. The recorded pre-fix first diagnostic
(lane a20n296, base `828400795`, quoted from the regression doc, not a
fresh build this round):

    # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused

Fresh reference measurements at HEAD `82928be24` (re-derived this round):
- Done-when test with `SELFHOST_OUT` unset: fails as designed, exit 1.
- `tools/pydiff.py tools/pydiff_corpus/strings/19_repr_containers.py`:
  `1 programs: OK 1`, exit 0 (compiled reference vs CPython).
- Whole-file `compile_to_gimple` of `19_repr_containers.py`: kinds rows
  `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']`; this doc's
  `check_ci` returns no problems; no `_struct_slot_kinds` static row.
- Interpreter `fire.py run` of 19 is byte-identical to CPython, incl.
  `[1, 'two', None, True]` and `{'outer': {'inner': [None]}}`.
- Neighbours PASS: part 1 agreement pin, part 2 reference rows
  (`ipnb`, `n`, `bb`, `ii`), `test_mixed_kind_name_representation.py`
  (20/20 vs CPython), `test_rowless_list_repr.py`, and
  `test_ptr_registry.py --group kinds_table` (4 passed).

No compiler change landed and no compiled-path file was touched this
round; the owed `a700544b9` delegating-defs fix is already on this tree
and `b4c7e0669` is an ancestor via `237042a19`. Remaining is unchanged:
once the regression doc reports fleet green on master, run the
fleet-form gb30 build from this tree, then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`;
on `identical` + rows `ipnb`/`n`, delete this doc in the same commit
and keep `tools/dangling_doc_refs.py --ratchet` at zero NEW citations.
