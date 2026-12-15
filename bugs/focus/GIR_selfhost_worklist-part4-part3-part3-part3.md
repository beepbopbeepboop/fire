# GIR self-host worklist part 4 part 3 part 3, part 3: the self-hosted binary's verdict for the five shapes, and the doc retired

Split from `bugs/focus/GIR_selfhost_worklist-part4-part3-part3.md` (see its SPLIT line). This is the
compiled-path half, the only half that cannot be shown without a built self-hosted compiler: on the
reference path the lowering already records the right bytes (`test_gir_selfhost_worklist_part4_part3_part2.py`
pins `ipnb`/`n`/`bb`/`ii`, part 2 of this split pins the rest of the measurement table), and `_as_str` /
`_as_set` are identities there, so no reference-path test can observe a compiled-only detection failure.

Everything cheap is in parts 1 and 2. What this part owns is: build the binary once, read the emitted
rows per shape, fix whatever still reads `'i'` per the decision table, prove the corpus file's verdict,
and delete the parent doc and its parts with the fix.

## Goal

On a `mojo_selfhost` built from current master, each of the five shapes records the reference's kind
bytes, and `tools/selfhost_probe.py probe <dir> tools/pydiff_corpus/strings/19_repr_containers.py`
reports `identical` with the `.ci` carrying `ipnb` for `[1, "two", None, True]` and `n` for the
dict-nested inner `[None]`. The per-shape rows are then recorded in this doc's Status, before and
after, and `bugs/focus/GIR_selfhost_worklist-part4-part3-part3.md` plus
`bugs/GIR_selfhost_worklist-part4-part3-part3-part{1,2,3}.md` are deleted in the fixing commit.

## Acceptance

- Status carries the five readings with the shape each belongs to, recorded from the built binary's
  `.ci` (`<dir>/probe/<stem>.ci`), and says which arm each reading blames when a row is `'i'`.
- `19_repr_containers.py` is `identical`; the `.ci` has a `mojo_list_set_kinds` row `ipnb` and a row
  `n`, and no `'i'` in a `None` or bool slot.
- If a shape still reads `'i'`, the fix lands here and obeys the parent's constraints: a DETECTION
  fix in `_is_none_literal` / `_list_literal_slot_kind` / `is_python_bool_expr` (or a
  `_name_set_has`/`_as_str` route, the pattern the 2026-12-12 round landed), a compiled-path model
  test in the style of part 1 for the arm that failed, no second repr dispatch path, and no
  `_LITERAL_SLOT_KIND_LONG` / `_STRUCT_KIND_BYTE` change unless the reading shows the runtime row
  alone cannot carry the shape.
- Guards green in the same round: `test_gir_selfhost_worklist_part4_part3_part1.py` (one predicate,
  consumers agree), `test_gir_selfhost_worklist_part4_part3_part2.py` (`ipnb`/`n`/`bb`/`ii`),
  `test_gir_selfhost_worklist_part4_part3_part3.py` (`_bool_valued` keys by name text),
  `test_gir_selfhost_worklist_part4_part3_part3_part1.py` and `..._part2.py` (this split),
  `test_rowless_list_repr.py`, `test_ptr_registry.py --group kinds_table`; and
  `test_mixed_kind_name_representation.py` when the machine is quiet enough that its per-case 60 s
  timeout is not the thing that fires (under load it is: that is a load timeout, not a kinds answer).
- `python3 tools/dangling_doc_refs.py --ratchet` reports no NEW dangling citation in the deleting
  commit (the parent hard doc's SPLIT line and any doc that cites this one are the places to fix).
  (GIR self-host worklist part 4 part 3 closed separately on 2026-12-14, a20n414 lane: `strings/19`
  probed `identical` from a from-tree gb30 build with kinds rows `ipnb`/`n`, its doc deleted in that
  commit, and this citation rewritten to name the bug — `None`/bool slots losing their `'n'`/`'b'`
  kind bytes on the self-hosted compiled path — instead of the deleted path.)

## Done when

    SELFHOST_OUT=<absolute built dir> python3 test_gir_selfhost_worklist_part4_part3.py

This is the existing test (landed 2026-12-10 with the parent doc): it runs the probe on
`19_repr_containers.py`, requires the verdict `identical`, and requires the `.ci` rows `ipnb` and `n`.
It fails — it does not skip — when `SELFHOST_OUT` is unset.

This is the one part of the split whose proof needs a self-host build, and that is a property of the
bug, not of the split: the defect does not exist on the reference path. **The build is the
integrator's step**, not a light worker's:

    python3 tools/memslot.py --gb 30 --minutes 240 --label <label> -- python3 tools/selfhost_probe.py build <absolute dir>

(about 10-15 GB against the light-worker 8 GB cap; queue behind `python3 tools/memslot.py status`
until the FIFO head clears). The non-build halves of this doc are parts 1 and 2, and both run in the
fast tier.

## Notes

- **Start from master.** Every landed piece of the parent's history is an ancestor of current master
  (`7477c2c07` bool-name text keying + its model test, `06829d369` `_SELFHOST_SIGS` jit arity, part 1
  `d6c9a9042`). Do not resume an old `work/*-pa-*` branch: the parked rounds' branches predate part 1
  and cannot be rebuilt usefully.
- **The five one-line programs** (materialise each as a file, probe it, read the row):

      x = [None]
      print(x)

      x = [True]
      print(x)

      b = True
      x = [b]
      print(x)

      x = [1, "two", None, True]
      print(x)

      print({"outer": {"inner": [None]}})

  The expected rows are part 2's table (`n`, `b`, `b`, `ipnb`, `n`).
- **Decision table (current line numbers, master `416ccecbb`).** `_list_literal_slot_kind`
  `emit_exprs.py:13228` (`'n'` arm first at `:13229`, `'o'` arm at `:13236`, bool arm via
  `is_python_bool_expr` at `:13245`, fallthrough `slot_kind_byte(et)` at `:13247`);
  `_literal_slot_kinds` `:13553`; `is_none_literal_expr` `exprtypes.py:1013`;
  `is_python_bool_expr` `exprtypes.py:1026` (bare `BoolLiteral` arm `:1078`);
  `_record_bool_valued` `emit_stmts.py:523`.

  | reading | meaning | fix |
  |---|---|---|
  | `[None]` = `i` | the `'n'` arm answered False compiled-only | `is_none_literal_expr` (one predicate; `_as_str(e.name)`) |
  | `[True]` = `i` | `is_python_bool_expr` answered False | the bare `BoolLiteral` arm (`:1078`) is the failing detection |
  | `[b]` (name) = `i`, `[True]` = `b` | `_bool_valued` record/lookup disagree | suspect a different set object compiled vs reference (`exprtypes.py:1080/1128` vs `emit_stmts.py:523`) |
  | singles right, composite wrong | slot order | `_literal_slot_kinds` (`:13553`) / `_literal_needs_kinds` (`:13429`) |
  | all right | no code change | delete this doc + its parts in the passing commit |

- **Do not weaken the assertions to pass**, and do not treat a `RESOURCE`/timeout verdict as a pass.
- If the binary fails in a way that is not this bug (a gcc conflict in the self-host build, a crash
  outside the literal lowering), that is a different doc — check `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`
  first, and file only if it is not already covered.

## Status — 2026-12-13 (lane a20n234-gir-selfhost-worklist-part4-pa, branch `work/a20n234-gir-selfhost-worklist-part4-pa`, base `70f644689`)

PARTIAL / BLOCKED: the reference half is green fresh on this tree; the
binary half is blocked by the fleet-wide self-host build failure
(`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`, `link_inline` locus open).
No `identical` probe verdict was observed, so this doc and its parts are
retained, not deleted. No code was changed this round.

Reference half (fresh runs, all exit 0):

- `test_gir_selfhost_worklist_part4_part3_part1.py`: PASS (one predicate,
  consumers agree).
- `test_gir_selfhost_worklist_part4_part3_part2.py`: PASS 4/4 (`ipnb`, `n`,
  `bb`, `ii`).
- `test_gir_selfhost_worklist_part4_part3_part3.py`: PASS (`_bool_valued`
  keys by name text).
- `test_gir_selfhost_worklist_part4_part3_part3_part1.py`: PASS.
- `test_gir_selfhost_worklist_part4_part3_part3_part2.py`: PASS 7/7 +
  corpus (`n`, `b`, `b`, `ipnb`, `n`, control `o`, `ii`; corpus row
  sequence `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']`).
- `test_rowless_list_repr.py`: PASS.
- `test_ptr_registry.py --group kinds_table`: PASS 4/4.
- Pydiff vs CPython: `tools/pydiff.py
  tools/pydiff_corpus/strings/19_repr_containers.py` → `1 programs: OK 1`,
  exit 0.
- Done-when test without `SELFHOST_OUT` fails as designed, not skipped:
  `FAIL: SELFHOST_OUT is unset...`, exit 1.
- `test_mixed_kind_name_representation.py` not run this round: the
  machine was not quiet (other lanes' memslot holds present), and the
  Acceptance above makes that guard conditional on quiet for exactly
  this reason.

One gb30 self-host build attempt (this lane's single attempt,
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <dir>`):
FAILED, child exit 1, peak 18.1 GB, no `mojo_selfhost` produced. First
error, verbatim with temp paths redacted: `failed to compile link-mode
inline-module cpp unit: g++-mp-15 failed on
<tmp>/link_inline_module.cpp (exit 1)`, then
`link_inline_module.cpp:376:18: error:
'__mgco_contextlib__run_word_Awaiter' was not declared in this scope`
(in `_mojoasync_AsyncExitStack___aexit___impl`). This is the known
`link_inline` locus from the blocker doc (measured at :376 here), not a
literal-lowering (`'i'`-slot) reading; no binary `.ci` exists to read
the five shapes from, and no sibling/CAS binary was substituted.

Next step unchanged: when `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`
lands a tree-built `mojo_selfhost`, run the Done-when command above,
record the five binary readings per shape in this Status, and only then
delete this doc plus its parts in the passing commit.

## Status — 2026-12-14 (lane a20n280-gir-selfhost-worklist-part4-pa, branch `work/a20n280-gir-selfhost-worklist-part4-pa`, base `72a82f290`): reference half re-run fresh green; single gb30 build attempt gcc-red, no `mojo_selfhost`

PARTIAL / BLOCKED: no code was
changed this round and no `identical` probe verdict has been observed,
so this doc and its parts are retained, not deleted. The blocker doc's
latest Status (a20n237, 2026-12-14) records the emit_nvidia `_f8_*`
family fixed in `c07ef39f6`, with the funcs_shared `ClosureLoader`
typing locus (1b), the `myinterpreter` `(void *)` double-conversion
locus, and the link_inline cpp `__mgco_contextlib__run_word_Awaiter`
locus (`link_inline_module.cpp:376`) still open; two `ClosureLoader`
fix commits on unlanded branches (`b9d69f86b`, `c81bac610`) are not
ancestors of this base. No sibling/CAS binary is proof.

Reference half (fresh runs on this base, all exit 0):

- `test_gir_selfhost_worklist_part4_part3_part1.py`: PASS (one predicate,
  consumers agree).
- `test_gir_selfhost_worklist_part4_part3_part2.py`: PASS 4/4 (`ipnb`, `n`,
  `bb`, `ii`).
- `test_gir_selfhost_worklist_part4_part3_part3.py`: PASS (`_bool_valued`
  keys by name text).
- `test_gir_selfhost_worklist_part4_part3_part3_part1.py`: PASS.
- `test_gir_selfhost_worklist_part4_part3_part3_part2.py`: PASS 7/7 +
  corpus (`n`, `b`, `b`, `ipnb`, `n`, control `o`, `ii`; corpus row
  sequence `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']`).
- `test_rowless_list_repr.py`: PASS.
- `test_ptr_registry.py --group kinds_table`: PASS (4 passed, 0 failed).
- Pydiff vs CPython: `tools/pydiff.py
  tools/pydiff_corpus/strings/19_repr_containers.py` → `1 programs: OK 1`,
  exit 0.
- Done-when test without `SELFHOST_OUT` fails as designed, not skipped:
  `FAIL: SELFHOST_OUT is unset...`, exit 1.
- `test_mixed_kind_name_representation.py` not run this round: the
  machine was not quiet (memslot budget fully reserved at check time),
  and the Acceptance above makes that guard conditional on quiet for
  exactly this reason.

One gb30 self-host build attempt (this lane's single attempt,
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build
<dir>`, no nested memcap): FAILED, child exit 1, peak 19.4 GB, no
`mojo_selfhost` produced (out dir empty). First error, verbatim with
the tree path redacted to a relative spelling:
`# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls'`
from `mojo/backend_gimple/emit_calls.py`: `'full_arg_pairs' (in
_lower_outer_closure_call, line 13447): a name bound to a container or
pointer value (container value of C type 'MojoList *') elsewhere in
this function and also to a tagged generator word here cannot also
hold a value of another C type; no representation holds both;
refused`. The gcc compile of the generated `.ci` then reported 138
diagnostic lines (`<path>.py:<line>:<col>: error:`; 33 implicit
declaration, 67 int-conversion, 33 conflicting types), first verbatim:
`mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration
of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0'
[-Wimplicit-function-declaration]`, paired at the same line with
`assignment to 'MojoList *' from 'int' makes pointer from integer
without a cast [-Wint-conversion]`. The a20n237 `ClosureLoader` pair
is still present verbatim (`mojo/middle/funcs_shared.py:4050:1: error:
non-trivial conversion in 'var_decl'` and `:4066:1: error:
non-trivial conversion in 'component_ref'`); the emit_nvidia `_f8_*`
family produced no error diagnostic this run, and no `link_inline`
cpp or `myinterpreter` `(void *)` diagnostic was reported before the
`.ci` compile failed. This is the known blocker doc's territory (its
implicit-declaration family, now dominant at this base), not a
literal-lowering (`'i'`-slot) reading; no binary `.ci` exists to read
the five shapes from, and no sibling/CAS binary was substituted.

Next step unchanged: when (the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b)
lands a tree-built `mojo_selfhost`, run the Done-when command above,
record the five binary readings per shape in this Status, and only then
## Status - 2026-12-14 (lane a20n301-gir-selfhost-worklist-part4-pa, branch `work/a20n301-gir-selfhost-worklist-part4-pa`, base `f06e95406`): single gb30 build red at a post-green regression locus; no `mojo_selfhost`

PARTIAL / BLOCKED: no code was changed this round and no `identical`
probe verdict was observed, so this doc and its parts are retained,
not deleted. No sibling/CAS binary was substituted.

Ancestry verified on this tree (`git merge-base --is-ancestor` vs
HEAD `f06e95406`): `879acb224` YES, `0df15425b` YES. HEAD is an
ancestor of master `db613fd63` at check time. The green measurement
at `879acb224` does not transfer to this base: `52c18ea01` is an
ancestor of HEAD but NOT an ancestor of `879acb224` (both verified),
and it closed a `parts.append(...)` in
`mojo/backend_gimple/module_gen.py` `_emit_reflection_dispatch`
(line 3674 here) before the dispatcher strings, leaving the
following `+ (...)` at line 3675 as a unary plus on a string when
`emit_registration_functions` is set. Master's fix `be0babcb7`
(close `parts.append` over the dispatcher strings) is NOT an
ancestor of HEAD (verified) and is on master.

One gb30 self-host build attempt (this lane's single attempt,
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py
build <dir>`, no nested memcap): FAILED, child exit 1, peak
14.3 GB, no `mojo_selfhost` produced (out dir empty). First errors,
verbatim with the tree path redacted to a relative spelling:

`# ERROR: compiling imported module 'mojo.backend_gimple.emit_calls'
from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in
_lower_outer_closure_call, line 13455): a name bound to a container
or pointer value (container value of C type 'MojoList *') elsewhere
in this function and also to a tagged generator word here cannot
also hold a value of another C type; no representation holds both;
refused` (printed twice), then
`Error building: bad operand type for unary +: 'str'`, traceback
`File "mojo/backend_gimple/module_gen.py", line 3675, in
_emit_reflection_dispatch` ending `TypeError: bad operand type for
unary +: 'str'`, then `build failed` /
`memcap: done, peak 14.3 GB across up to 1 procs (ceiling 30.0 GB),
child exit 1`. No binary `.ci` exists to read the five shapes from;
this is not a literal-lowering (`'i'`-slot) reading.

Reference guards fresh on this base, splitting exactly on the same
locus at `module_gen.py:3675`:

- `test_gir_selfhost_worklist_part4_part3_part1.py`: PASS.
- `test_gir_selfhost_worklist_part4_part3_part2.py`: FAIL exit 1,
  `TypeError: bad operand type for unary +: 'str'` at
  `module_gen.py:3675` in `_emit_reflection_dispatch`.
- `test_gir_selfhost_worklist_part4_part3_part3.py`: PASS.
- `test_gir_selfhost_worklist_part4_part3_part3_part1.py`: PASS.
- `test_gir_selfhost_worklist_part4_part3_part3_part2.py`: FAIL
  exit 1, same `TypeError` at `module_gen.py:3675`.
- `test_rowless_list_repr.py`: FAIL exit 1, same `TypeError` at
  `module_gen.py:3675`.
- `test_ptr_registry.py --group kinds_table`: PASS 4/4.
- Done-when test without `SELFHOST_OUT` fails as designed, not
  skipped: `FAIL: SELFHOST_OUT is unset...`, exit 1.
- `test_mixed_kind_name_representation.py` not run this round: the
  machine was not quiet (memslot budget heavily reserved by other
  lanes' builds).

Next step: bring this branch to master at or after `be0babcb7`
(verified on master `db613fd63`, not an ancestor of `f06e95406`),
then rerun the single gb30 build and the Done-when probe, record
the five binary readings per shape in this Status, and only then
delete this doc plus its parts in the passing commit.

## Status — 2026-12-14 (lane a20n341-gir-selfhost-worklist-part4-pa, branch `work/a20n341-gir-selfhost-worklist-part4-pa`, base `96fc009ad`): ancestry verified, reference guards fresh green, no gb30 run (fleet green unreported; sibling confirmation in flight); doc retained

PARTIAL / BLOCKED: no code was changed this round and no
`identical` probe verdict was observed, so this doc and its parts
are retained, not deleted. No sibling/CAS binary was substituted.

Ancestry verified (`git merge-base --is-ancestor` vs HEAD
`96fc009ad`): `0df15425b` YES, `be0babcb7` YES, `b4c7e0669` YES
(also `879acb224` YES, `52c18ea01` YES). The round-3 stale-tree
locus is therefore not present on this base: the paren fix
`be0babcb7` over `52c18ea01` is an ancestor here, unlike the
a20n301 base. The scan fix `b4c7e0669` landed as `237042a19` is
likewise an ancestor.

No gb30 build was run this round. The regression doc's latest
Status (a20n304 round 1) records the scan fix in `b4c7e0669`
with the fleet gb30 confirmation still pending — it does not
report fleet green on master — and the sibling confirmation
lane a20n320 had a gb30 self-host build in flight at
measurement time (memslot budget 84/96 GB reserved; that build's
log showed only the memslot/memcap header, no verdict and no
error yet). Per this round's scope a gb30 build runs only once
fleet green is reported, and an in-flight sibling build is not
duplicated. So no `mojo_selfhost` was produced from this tree,
no five-shape binary readings exist, and there are no new
first errors from this base to quote; the a20n301 first errors
above remain the last measured build errors, on a base without
`be0babcb7`.

Reference guards fresh on this base, all exit 0:

- `test_gir_selfhost_worklist_part4_part3_part1.py`: PASS (one
  predicate, consumers agree).
- `test_gir_selfhost_worklist_part4_part3_part2.py`: PASS 4/4
  (`ipnb`, `n`, `bb`, `ii`).
- `test_gir_selfhost_worklist_part4_part3_part3.py`: PASS
  (`_bool_valued` keys by name text).
- `test_gir_selfhost_worklist_part4_part3_part3_part1.py`: PASS.
- `test_gir_selfhost_worklist_part4_part3_part3_part2.py`: PASS
  7/7 + corpus (`n`, `b`, `b`, `ipnb`, `n`, control `o`, `ii`;
  corpus row sequence `['ipnb', 'ii', 'il', 'il', 'ii', 'ddd',
  'pp', 'n']`).
- `test_rowless_list_repr.py`: PASS.
- `test_ptr_registry.py --group kinds_table`: PASS 4/4.
- Pydiff vs CPython: `tools/pydiff.py
  tools/pydiff_corpus/strings/19_repr_containers.py` →
  `1 programs: OK 1`, exit 0.
- Done-when test without `SELFHOST_OUT` fails as designed, not
  skipped: `FAIL: SELFHOST_OUT is unset...`, exit 1.
- `test_mixed_kind_name_representation.py` not run this round:
  the machine was not quiet (84/96 GB memslot reserved), and
  the Acceptance makes that guard conditional on quiet.

Next step unchanged: when the fleet confirmation (scan fix
`b4c7e0669`, paren fix `be0babcb7`, earlier gcc fix
`0df15425b`) reports a green fleet gb30 build on master, run
the Done-when probe on a from-tree build, record the five
binary readings per shape in this Status, and only then delete
this doc plus its parts in the passing commit.

## Status — 2026-12-14 (lane bug-land-focus-gir-selfhost-worklist-part4-pa): ADAPT — branch pins landed; CAS five-shape evidence recorded; from-tree verdict still the integrator's step

Assessed the unlanded branch `work/bug-focus-gir-selfhost-worklist-part4-pa`
(7 commits, tip `60ca51dba`, no production code) against master `6dd78406a`
and landed the part that is still right; the branch's doc deletions are
left out (see below). Merge conflicts were only the `1863d6031` reorg
rename/delete of these docs (`bugs/hard/` → `bugs/focus/`) and a one-line
test docstring; everything else auto-merged.

What landed from the branch, rewritten against today's master:

- `test_gir_selfhost_worklist_part4_part3.py` extended with `FIVE_SHAPES`:
  the Done-when probe now materialises and row-checks all five shapes
  (`n`/`b`/`b`/`ipnb`/`n`), not just the corpus file's two rows.
- `test_gir_selfhost_worklist_part4_part3_shapes.py` (new): pins the
  row-checking logic itself without a binary (correct rows accepted;
  misrecorded `'i'`, missing rows and the `ipii` composite rejected).
- `test_gir_slot_kind_compiled_model.py` (new): drives the real
  `_list_literal_slot_kind` / `_literal_needs_kinds` / `none_bound_locals`
  arms and the `_record_bool_valued` round trip on erased handles
  (`n`/`b`/`b`/`ipnb`/`o`, recording gate, `[y]` no-over-fire).
- Citation rewrites naming the fix commits `d6c9a9042` / `7477c2c07`
  (already ancestors of master) in the part3/part5/part4 docs and in
  `test_gir_selfhost_worklist_part4_part3_part3.py`; dangling-refs
  baseline entry dropped with its citation.

Fresh evidence on master `6dd78406a` (each under
`tools/memslot.py --gb 8`):

- Both new pins PASS; the model pin's teeth re-verified in scratch —
  dropping the `_as_str` route on the record side flips `[b]` from `b`
  to `i` while the full compiled view reads `b`.
- Reference guards PASS: part3_part1, part3_part2 (4/4),
  part3_part3, part3_part3_part1, part3_part3_part2 (7/7 + corpus),
  `test_rowless_list_repr.py`, `test_ptr_registry.py --group
  kinds_table` (4/4).
- Done-when without `SELFHOST_OUT` still fails as designed (exit 1).
- AST comparison: every named decision-chain body
  (`is_none_literal_expr`, `is_python_bool_expr`, `_name_set_has`,
  `_list_literal_slot_kind`, `_literal_slot_kinds`,
  `_literal_needs_kinds`, `none_bound_locals`, `_record_bool_valued`,
  `is_none_type`, `_elem_name`, `_list_repr_fn`) is byte-identical at
  `76028bc70` (the branch's CAS binary commit) and at master today.

The branch's compiled-path evidence is recorded, not adopted as this
doc's proof: its five shapes read `n`/`b`/`b`/`ipnb`/`n` and the corpus
was `identical` on CAS blob `9fe5129f…` built at `76028bc70`. That is
strong evidence given the byte-identical bodies above, but this doc's
Acceptance requires a `mojo_selfhost` built from current master, and
the branch itself notes shape1's full `.ci` verdict differs at newer
commits in the repr-cluster helpers.

Next step (integrator, gb30 — a light worker must not run it): build
from this tree (`tools/memslot.py --gb 30 --minutes 240 -- python3
tools/selfhost_probe.py build <dir>`), then
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part4_part3.py`.
On PASS, delete this doc plus
`bugs/focus/GIR_selfhost_worklist-part4-part3-part3.md` in the same
commit, fix the SPLIT lines and the `bugs/hard/README.md` row, and run
`python3 tools/dangling_doc_refs.py --ratchet`.
