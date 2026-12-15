# step-22 verdicts (chunk b)

| # | file | verdict | message (first 100 chars) | reason / fix | commit |
|---|------|---------|---------------------------|-------------|--------|
| 12 | test_formal_hostmods_conformance.py | T | build: test_formal_hostmods_conformance.py imports 'exec_budget', which is a module whose file (`exe | Was a parser bug (see Status 2026-12-13): parses now; refusal now names the skipped source — `exec_budget.py` exists but is in SKIP_FILES in `tools/formal_sweep.py`, so the resolver declines it (round 2, see Status). | 96ab5174c |
| 13 | test_formal_interop.py | T | build: test_formal_interop.py imports 4 modules this backend cannot build, and every one of them | Was a parser bug (see Status 2026-12-13): parses now; all four blockers are named skipped sources (SKIP_FILES): `exec_budget`, `fire_compiler`, `formal.imports`, `reflect`. | 96ab5174c |
| 14 | test_formal_os_backing.py | T | build: test_formal_os_backing.py imports 2 modules this backend cannot build, and every one of them | Was a parser bug (see Status 2026-12-13): parses now; blockers named: `exec_budget` (SKIP_FILES skipped source) and `socket` (host module, unreachable tier). | 96ab5174c |
| 15 | test_formal_shlex.py | T | build: test_formal_shlex.py imports 2 modules this backend cannot build, and every one of them i | Was a parser bug (see Status 2026-12-13): parses now; both blockers named skipped sources (SKIP_FILES): `exec_budget`, `formal.imports`. | 96ab5174c |
| 16 | test_formal_str_methods.py | T | build: test_formal_str_methods.py imports 'exec_budget', which is a module whose file (`exec_budget. | Was a parser bug (see Status 2026-12-13): parses now; refusal now names the skipped source (`exec_budget.py`, SKIP_FILES; round 2, see Status). | 96ab5174c |
| 17 | test_llm/dumb_gemm.mojo | T | build: `Float32(...) * FloatLiteral - FloatLiteral` mixes types this path does not promote: one side | Fold-locals landed 2026-12-15 (round 8, `eb82935c5`): `[0.0]*(m*k)` over once-bound literal locals folds on both backends. arm64 now refuses at the `Float32` mixing refusal in the value-fill loop; x86_64 refuses at the frame blob budget. Dynamic counts still refuse (no dynamic frame slots). | 3484a6f6e |
| 18 | test_pin_FORMAL_declared_parameter.py | T | build: test_pin_declared_param_fix_present: 'os' has no home: the reading function binds that spelli | Still refused 2026-12-13 round 3, now honestly: `os` is bound only by the function-local `import ast, sys, os`, and the refusal names that local import instead of claiming no local `os` exists (see Status round 3). | 2201eacd9 |
| 19 | test_regress_callable_ctype_param.py | T | build: test_regress_callable_ctype_param.py imports 'mojo.middle', which is a module whose file (`mo | `middle` is in SKIP_DIRS in `tools/formal_sweep.py`, so the resolver deliberately does not resolve compiler-internal packages — and the refusal now says so, naming `mojo/middle/__init__.py` (round 2, see Status). | 96ab5174c |
| 20 | test_regress_gencodec_pinned.py | T | build: sys.path.insert(): `sys.path` is not a module with a library on this link line — `path` is a | Formal path refuses a call through a value a module hands back (`sys.path.insert()`); refusal now honest (round 4): `sys` publishes `path_get` and no `path_insert`, so no published `path_*` function spells `insert` (see Status round 4). | 4c8bc9e7f |
| 21 | test_regress_split_coro.py | T | build: test_regress_split_coro.py imports 'mojo.backend_gimple', which is a module whose file (`mojo | `backend_gimple` is in SKIP_DIRS in `tools/formal_sweep.py`, so the resolver deliberately does not resolve compiler-internal packages — and the refusal now says so, naming `mojo/backend_gimple/__init__.py` (round 2, see Status). | 96ab5174c |
| 22 | test_regress_stale_budget_literal_fix.py | T | build: `isinstance(...)` is not lowered on this path, and the reason is a property of the NAME r | Literal-receiver fold landed 2026-12-15 (round 8, `260c9cc8e`): a pure literal against a plain builtin type folds at build time. This file's calls still refuse — walk-value receivers and `ast.*` type arguments are the run-time question the row describes (table row amended to say so). Next wall behind it, measured: the local-import refusal, then tree-valued `ast`. | 2c0f32aaf |

T=11 M=0 S=0 C=0

## 2026-12-13: rows 12-16 were a parser bug, now fixed; all rows re-measured

Branch `work/a20n03-step-22-verdicts-b`, fix commit `afe54a437` (this doc's
update rides its own commit on the same branch). All eleven files were
rebuilt directly with `fire.py build --formal --no-prove` on 2026-12-13;
the messages above are the current first-100-chars. None of the eleven
builds. The sweep itself no longer contains ten of them: root `test_*.py`
drivers are out of sweep scope (`skip_root_tests` in
`tools/formal_sweep.py`'s `find_source_files`, since `e66a345f1`), and
row 17's `test_llm/` is in `formal/imports.py`'s SKIP_DIRS.

Rows 12-16 (the five `Expected ASSIGN got COLON` parse errors) shared one
root cause that the November reason ("Not Mojo source (Python test file
swept as Mojo)") misnamed — the same misnomer chunk a corrected on
2026-11-22 for its rows 2, 7 and 11. Each file's first `if case...:` (a
variable literally named `case`: `if case.oracle[0] != "value":`,
`if case == "":`, `if case.refusal:`, ...) was taken by `_parse_if_cond`
for Mojo's `if case <pattern> = <value>:` form on the name alone, and
refused at the header colon. `_is_match_case_if` in `fire_compiler.py`
now discriminates on a depth-0 `ASSIGN` before the depth-0 `COLON`, so
ordinary `case`-variable conditions parse as expressions in `if`/`elif`/
`while`/`comptime if` alike, and the genuine pattern form still binds as
`MatchCaseIf`. Regression cases `case_named_variable_in_conditions` and
`match_case_if_wildcard_still_parses` in `test_interp_oracle.py` (34
passed). After the fix all five files parse and stop at import
resolution on `exec_budget`, a driver helper in SKIP_FILES — an
unresolved-import verdict, not a parse verdict.

What remains, unchanged in substance: row 17 (runtime repetition counts
need dynamic frame slots on the formal path — a programme-sized piece of
formal/model list handling, not attempted here) and rows 18/20/22 (the
formal path refusing Python-test-body constructs: a homeless module
name, a call through a module value, `isinstance`). Rows 12/13/14/15/16,
18, 19, 20, 21 and 22 only re-enter any census if root test drivers are
re-scoped into the sweep, which `e66a345f1` deliberately ended.

## 2026-12-13 round 2: rows 19/21 (and 12–16's blockers) named as skipped sources, not missing files

Branch `work/a20n124-step-22-verdicts-b`, code commit `96ab5174c` (this
doc's update rides its own commit on the same branch). All eleven rows
were rebuilt directly with `fire.py build --formal --no-prove
--backend=arm64` on 2026-12-13; the messages above are the current
first-100-chars. None of the eleven builds; T=11 is unchanged.

Rows 19/21 refused with "not a stdlib or sibling module, and no such file
exists" about `mojo/middle/__init__.py` and `mojo/backend_gimple/__init__.py`
— files sitting in the tree that `resolve_module_path` finds and then
declines, because `middle` and `backend_gimple` are in SKIP_DIRS in
`tools/formal_sweep.py`. Rows 12–16's `exec_budget` blocker was the same
shape one listing over (SKIP_FILES). `96ab5174c` adds the fourth arm to
`formal/imports.py::unresolvable_import_error`: `_skipped_import_candidate`
re-asks the resolver's own candidate question (importer directory and
repository root, spelled before leaf, `.mojo` before `.py`) and, only when
the found file is skipped and no earlier arm (front-end-provided, host
tier, constants-only hostmod, untiered CPython) applies, the refusal names
the file and the SKIP_DIRS/SKIP_FILES entry that declined it. A name
nothing spells keeps the plain-missing sentence verbatim.
`tools/formal_sweep.py` gains the matching fourth marker and files the arm
as not-answerable/unresolved-import in both the single- and multi-import
shapes, so no row moves class — rows 13/14/15 keep their lead lines and
their blockers are now each named with its reason (`exec_budget` skipped,
`socket` host-unreachable, and so on). Tests: `test_formal_imports.py`
84 PASS with the same 14 FAILs as the unmodified tree at `d690bfbb0`
(identical fail set on a baseline worktree; the new skipped-source test
passes), `test_formal_sweep.py` 143/143, `test_formal_sweep_truth.py`
wording and several-imports classes 16/16, `test_formal_host_import_wall.py`
19/19, `test_refusal_taxonomy.py` 366/366.

What remains, unchanged in substance: row 17 — re-measured, still refused
at `[0.0] * (m * k)`. Dynamic frame-slot allocation for a runtime
repetition count remains programme-sized and was not attempted: the
reservation is made before anything runs (`formal/model/values.py`'s
`list_repeat_count_refusal`, both backends' `_emit_list_repeat`), and even
reading the count as 4096 from the literal assignments above it,
three such lists are 96 KiB of frame blobs against x86-64's 16 KiB blob
region, so folding locals would move this refusal rather than close the
row. Rows 18/20/22 are standing formal refusals on Python-test-body
constructs, re-measured unchanged. Rows 12–16, 19 and 21 are now honestly
classified skipped-source refusals, but still T: they only re-enter any
census if root test drivers are re-scoped into the sweep, which
`e66a345f1` deliberately ended.

## 2026-12-13 round 3: row 18's refused unplaced value now names the local import (partial)

Branch `work/a20n190-step-22-verdicts-b`, code commit `2201eacd9` (this
doc's update rides its own commit on the same branch). This landed a
stranded uncommitted slice found on arrival and checkpointed first;
rows 17+ remain, so this is a partial round, not the whole doc.

Row 18's file still refuses (T unchanged), but its refusal was false:
it claimed the reading function declared no local `os` and the
module-level symbol table was empty, while the test function plainly
does `import ast, sys, os` in its own body. `formal/build.py`'s
`_why_unplaced` now checks `_local_import_spelling` — a reader over
the function's own body only (nested `def` scopes excluded), covering
both `import a, b as c` (via `ImportStmt.extra`) and
`from m import x as y` (`FromImportStmt.names`) — and when such an
import binds the name, the refusal says the name is bound only by
that local import, which this path does not honour (the emitters
accept and ignore a local import; it declares no register, spill
slot or folded constant). A genuinely unplaced name keeps the
previous storage story verbatim. Tests:
`refuse_a_locally_imported_name_says_the_local_import` and
`refuse_a_from_imported_name_says_the_local_import` in
`test_formal_run.py`, plus the neighbouring
`refuse_an_unplaced_value_keeps_the_storage_story`: the named pins
under `tools/memslot.py --gb 8` report PASS=123 FAIL=0.
`test_pin_FORMAL_declared_parameter.py` re-built with
`fire.py build --formal --no-prove` on both arm64 and x86_64 refuses
identically with the new wording (no build on either backend).

What remains, unchanged in substance: row 17 (runtime repetition
counts need dynamic frame slots on the formal path — programme-sized,
see round 2) and rows 20/22 (standing formal refusals on
Python-test-body constructs). Rows 12–16, 18, 19 and 21 are honestly
classified refusals but still T, and only re-enter any census if root
test drivers are re-scoped into the sweep, which `e66a345f1`
deliberately ended.

## 2026-12-14 round 4: row 20's repair no longer names `path_get` as the `insert` (partial)

Branch `work/a20n249-step-22-verdicts-b`, code commit `4c8bc9e7f` (this
doc's update rides its own commit on the same branch). Rows 17, 20 and
22 were rebuilt with `fire.py build --formal --no-prove` on 2026-12-14
under `tools/memslot.py --gb 8`; row 20 on both backends, rows 17/22 on
arm64 before and after the change (byte-identical refusal text in both
re-measurements). None builds; T=11 is unchanged.

Row 20's file still refuses, but its repair was false: `sys.path.insert`
was told to call `path_get`, "passing whatever the `path`-returning
function hands back". `sys` publishes exactly one `path_*` function,
`path_get` — a zero-argument reader returning the admitted empty list
(the formal target has no module search path) — and no `path_insert`,
so no published function spells `insert`, and `path_get` cannot perform
one. `_value_operations_repair` in `formal/model/calls.py` now asks the
sharper question when the member is known: is `attr_leaf` itself
published? When it is (`os.environ.get`/`environ_get`,
`mylib.thing.get`/`thing_get`) the previous "call one of those" wording
is verbatim; when a non-empty `attr_*` list does not include it, the
message lists what is published and says none of them spells the member
and there is no spelling of it for this path. The imported spelling
(`from os import environ; environ.…`) does not know the member at that
chokepoint, so it passes `leaf=None` and keeps the generic list. The
dead duplicate repair computation in `dylib_value_member_refusal`
(computed, then unconditionally overwritten by the shared helper) is
removed. Tests: new pin
`test_a_value_whose_published_operations_do_not_spell_the_member_says_so`
in `test_formal_module_attr.py` (both architectures; asserts no
`thing_insert`, no spelling of `insert`, no "call one of those, passing
whatever", while still listing `thing_get`/`thing_len`); the full file
under memslot gb8 reports PASS=35 FAIL=2 against a baseline temp
worktree at the branch point reporting PASS=34 FAIL=2 — the same two
mutable-global (`mylib.G` / global container) failures, identical fail
set, pre-existing and untouched by this change (the new pin is the +1
PASS). `test_formal_run.py`'s named row-18 neighbours under memslot
gb8: PASS=123 FAIL=0. `test_regress_gencodec_pinned.py` re-built on
arm64 and x86_64 refuses identically with the new wording.

What remains, unchanged in substance: row 17 (runtime repetition
counts need dynamic frame slots on the formal path — programme-sized,
see round 2; not half-built here) and row 22 (standing refusal on
`isinstance`, a run-time type question against a type object; the
measured message is true and no bounded honest-classification slice
was found — lowering it needs type identity carried in values, which
the one-word model does not have). Row 20 remains T beyond honesty:
building it would need a mutable search path with storage across the
dylib boundary (the module-state programme), which the admitted empty
`sys.path` explicitly does not have. Rows 12–16, 18, 19 and 21 are
honestly classified refusals but still T, and only re-enter any census
if root test drivers are re-scoped into the sweep, which
`e66a345f1` deliberately ended.

## 2026-12-14 round 5: rows 17/22 re-measured both backends; both programmes, plan below (planning round)

Branch `work/a20n316-step-22-verdicts-b` at `8ee46cfac`; no code change
this round (this doc's update rides its own commit on the same branch).
Rows 17 and 22 were rebuilt with `fire.py build --formal --no-prove` on
2026-12-14 under `tools/memslot.py --gb 8`, arm64 and x86_64 each: both
refuse (exit 1), byte-identical text across backends, and the table's
first-100 messages are unchanged. T=11 is unchanged. Neighbours under
the same reservation: `test_formal_run.py` subset
(`repeat_refuses_a_count_it_cannot_read`,
`repeat_refuses_two_containers`,
`byref_refuse_getattr_names_the_builtin`) PASS=123 FAIL=0;
`test_formal_builtin_refusal_wording.py` 5 tests OK.
`tools/dangling_doc_refs.py --ratchet` exit 0 before and after.

No bounded honest-classification slice was taken, for measured reasons.

Row 17: both backends ask the same syntactic reader — arm64's repetition
arm (`formal/arm64_codegen.py:10748`) and x86_64's
(`formal/x86_64_codegen.py:10934`) call `_static_int`, which is
`model.integer_literal_value` (`formal/model/types.py:2868`), documented
syntactic-only ("`n - 1` is not a literal even when `n` is a constant").
Folding the literal assignments at `dumb_gemm.mojo:45-47` into `m * k`
therefore needs a new control-flow-sound constant environment (invalidated
by any write, loop entry or call), not a wording repair — and it would
not close the row: three 4096-element lists are 96 KiB plus count words
against `X86_64_CONTAINER_BUDGET` 16 KiB (`formal/model/values.py:235-239`),
so x86_64 would next refuse at `frame_blob_refusal`
(`formal/model/values.py:268`); arm64's 128 KiB scratch might fit, spill
bytes included (`_blob_cap`, `formal/arm64_codegen.py:1809`), which a
future round must measure rather than assume. The true close is dynamic
frame slots: reservations are build-time today (`_reserve_blob` at
`formal/arm64_codegen.py:14159` / `formal/x86_64_codegen.py:4695`, the
`_list_cursor` ledger), and the Lean frame-bound/stack-floor lemmas are
stated over those static budgets.

Row 22: the message was re-verified true against its producer — the
`NOT_LOWERED_BUILTINS` row (`formal/model/builtins.py:146-149`) quoted
verbatim by the `not_lowered_builtin_refusal` pre-pass
(`formal/model/builtins.py:532-541`) — and its wording is already pinned
for EVERY row including `isinstance` by
`test_formal_builtin_refusal_wording.py:115-132` (5 tests OK above), so
there is no pin gap to close. Lowering it is the type-identity programme:
values are one word with no type tag (`FORMAL_the_value_model_is_one_word`,
cited at `formal/model/builtins.py:102`), and this file needs three
measured impossibilities at once, documented in
`formal/hostmods/ast.mojo:28-62` — a tree is not a value, a type object
has no storage, attribute access on a word is refused — while the hostmod
provides only the tokenizer/syntax-check subset (`parse(src)` returns
0/1, no tree, no `walk`). A build-time fold for literal receivers
(`isinstance(3, int)`) would not move this file: its receiver is `node`
from `ast.walk(tree)`, heterogeneous by construction.

Decisions needed before either programme starts, with the exact sequence
for whoever takes it:

- Row 17: choose (a) the fold-locals slice first, or (b) the
  dynamic-slots programme proper. Recommend (a) only if a census-visible
  file needs it (measure with `tools/formal_sweep.py` first); (a) must
  not be claimed as closing this row. Sequence for (a): one shared reader
  in `formal/model/` beside `integer_literal_value`, asked by BOTH
  `_static_int` copies (never a per-backend spelling); emitter-side
  constant environment invalidated at writes, loop entries and calls;
  pins beside `REPEAT_REFUSALS` (`test_formal_run.py:19207`) — a parameter
  count still refuses (existing pin), a literal-assigned count
  builds+runs vs CPython on both architectures, an oversized folded
  count refuses at `frame_blob_refusal`; then re-measure `dumb_gemm` on
  both backends, arm64 spill bytes included, before claiming any verdict
  change. Sequence for (b): model statement of the dynamic reservation
  and its run-time guard, then both `_emit_list_repeat` arms
  (`formal/arm64_codegen.py:16533`, `formal/x86_64_codegen.py:9206`)
  growing the frame at run time, then the Lean frame lemmas, then the
  same pins plus a `dumb_gemm` checksum against the interpreter.
- Row 22: first measure whether any census-visible file refuses on
  `isinstance` (`tools/formal_sweep.py` census) — this file is a root
  test driver, out of sweep scope since `e66a345f1`, so a fold landed
  for it alone serves no census row. If a consumer exists, the build-time
  fold is the first slice: prove the receiver's source classification
  single-valued at the call (the build already classifies from
  annotations/literals/constructions) and the type argument a plain
  builtin name resolved at build time — no type-object storage is needed
  when both sides are build facts — and refuse with today's sentence
  otherwise; pins in `test_formal_run.py`: literal-receiver positives
  build+run on both architectures, parameter/walk receivers keep the
  refusal. Tree-valued `ast` (parse/walk) is the later, larger half and
  is what this file would still need after any fold.

What remains, unchanged in substance: rows 17 and 22 as planned above.
Rows 12–16, 18, 19, 20 and 21 are honestly classified refusals but still
T, and only re-enter any census if root test drivers are re-scoped into
the sweep, which `e66a345f1` deliberately ended.

## 2026-12-14 round 6: census measured — no consumer for row 22's fold or row 17's fold-locals (planning round)

Branch `work/a20n404-step-22-verdicts-b` at `9578ffd2e`; no code change
this round (this doc's update rides its own commit on the same branch).
`bugs/focus/step-22-verdicts-b.md` rows 17 and 22 were rebuilt with
`fire.py build --formal --no-prove` on 2026-12-14 under
`tools/memslot.py --gb 8`, arm64 and x86_64 each: both refuse (exit 1),
byte-identical text across backends, and the table's first-100 messages
are unchanged. T=11 is unchanged. No `--no-cache` was used anywhere.

Row 22 census (round 5's sequenced first step, now executed):
`tools/formal_sweep.py`'s `default_roots()` + `find_source_files()`
enumerate 379 census files (129 repo + 250 stdlib `std/`). Neither row
file is among them: row 22 is a root `test_*.py` dropped by
`skip_root_tests`, and row 17's `test_llm/` is in `SKIP_DIRS`. A lexical
scan for the word `isinstance` over all 379 finds exactly three files —
`formal/hostmods/ast.mojo:31,43` (its module docstring),
`formal/hostmods/html.mojo:108` (a comment) and
`formal/hostmods/types.mojo:11` (a comment) — and the only
`isinstance(` spellings are the docstring examples at `ast.mojo:31,43`:
no census file calls it in code. The sweep tool itself over those three
files (arm64, `-j1`) reports PASS=2 plus one
`built-with-admitted-contracts` (`types.mojo`, 33 admitted contracts),
0 codegen and 0 codegen/dependency, exit 0; direct arm64 builds of all
three also build. Grep of the committed sweep outputs
(`bugs/sweeps/*.txt`) for "`isinstance(...)` is not lowered" finds zero
hits. The nearest non-census user, the root test
`test_regression_bool_isinstance.py` (also out of census), still refuses
with the same sentence arm64 (fresh, round 6) and additionally calls
`type(v)`, whose `NOT_LOWERED_BUILTINS` row is likewise not lowered
(`formal/model/builtins.py:225`), so a receiver fold alone would not
close it either — and its receiver is a parameter, the shape round 5
keeps refusing anyway. Conclusion: no census-visible file refuses on
`isinstance`, so per round 5's sequence the literal-receiver fold is
NOT built here (it would serve no census row). The sequence is kept
verbatim: if a census file later refuses on `isinstance`, first slice =
build-time fold proving the receiver single-valued (annotations,
literals, constructions) with the type argument a plain builtin name
resolved at build time, refusing with today's sentence otherwise, pins
in `test_formal_run.py` (literal-receiver positives build+run both
architectures; parameter/walk receivers keep the refusal); tree-valued
`ast` is the later, larger half.

Row 17 census (the precondition round 5 put on fold-locals slice (a)):
a scan of the same 379 files for `]\s*\*` finds no list-repetition
code — the hits are subscript multiplies (`a[i][k] * b[k][j]` and the
like), comments, and the literal-count `[0] * 624` example in a
`formal/hostmods/random.mojo` comment (lines 57-62) — and every
"is a REPETITION" hit in the committed sweep outputs is
`test_llm/dumb_gemm.mojo` itself, which is now in `SKIP_DIRS` and out
of census. So (a) has no census consumer either and remains, with (b),
the dynamic-slots programme; no genuinely small slice appeared and
neither was half-built.

Tests under `tools/memslot.py --gb 8`: `test_formal_run.py` subset
(`repeat_refuses_a_count_it_cannot_read`,
`repeat_refuses_two_containers`,
`byref_refuse_getattr_names_the_builtin`) PASS=123 FAIL=0;
`test_formal_builtin_refusal_wording.py` 5 tests OK;
`test_refusal_taxonomy.py` PASS (366/366 checks, 55 families, 73
causes); `tools/dangling_doc_refs.py --ratchet` exit 0 (see this
round's commit).

What remains, unchanged in substance: rows 17 and 22 as planned in
round 5, now with their census preconditions measured and answered
"no consumer today" for both first slices. Rows 12-16, 18, 19, 20 and
21 are honestly classified refusals but still T, and only re-enter any
census if root test drivers are re-scoped into the sweep, which
`e66a345f1` deliberately ended.

## 2026-12-15 round 7: census at master `077615337` — ancestry verified, all 11 rows re-measured, knock-on walls probed (census round, commits before any code)

Branch `work/a20n455-step-22-verdicts-b` at `077615337`. Every
prerequisite commit this doc names is an ancestor of this base:
`afe54a437` (round 1 parser), `96ab5174c` (round 2 skipped sources),
`2201eacd9` (round 3 local import), `4c8bc9e7f` (round 4 `path_get`),
`3484a6f6e` / `2c0f32aaf` (original verdict rows), `e66a345f1` (root
tests out of sweep scope) — and the round 5/6 doc commits. Nothing
below redoes them. Sibling chunk a (lane a20n450, not edited here):
its census commit `a14737672` is an ancestor; its locus-1
(`f6b62cce0`) and locus-3 (`8bd16be82`) commits are not ancestors of
this base — lane a is in flight on its own branch, and no locus
below depends on it.

Known external block, pre-registered: gb30 self-host builds fail at
link on undefined `__mojo_dispatch_*`/`__mojo_repr_*`/
`__mojo_elem_repr_*` prelude symbols (67 undefined, from `fire.o`;
`ec65f01d9c` merge-resolution regression, mechanism pinned by
a20n449). The fix commits `b563ef100` + `b1931a1a9` (lane a20n446)
are NOT ancestors of this base and are not duplicated here. This
doc's loci are interpreter-driven formal builds
(`fire.py build --formal --no-prove`), which need no self-host
binary, so the block touches no locus below. If a future locus grew
a binary-probe clause, its closing sequence is: re-check ancestry
of `b563ef100`/`b1931a1a9` → sole gb30 fleet-form build
(`tools/memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py
build <abs out_dir>`, no nested memcap, sibling/CAS binaries never
proof) → probe `identical` → Done-when → delete doc + ratchet.

Re-measured today (all 11 rows × arm64+x86_64, one gb8 reservation,
peak 0.2 GB): every row still refuses (exit 1) on both
architectures, and every measured message has the table's string as
a prefix — T=11 M=0 S=0 C=0 unchanged. Full texts captured for rows
13/14/15/17/20 and audited against their producers: row 13's four
blockers (`exec_budget.py`, `fire_compiler.py`, `imports.py`,
`reflect.py`) are each in `SKIP_FILES` (verified by membership);
row 14's second blocker is `socket`, named as a host module needing
a host process this image does not have; row 20's tail still lists
exactly `path_get` among `path_*` (round 4's wording; `sys.mojo`
publishes no `path_insert`); row 17's tail still offers literal /
run-time-append / split-function. No remaining false sentence was
found in any measured message.

Census re-run (round 6's scan, same method): `default_roots()` +
`find_source_files()` enumerate 379 files; no row file is among
them. `isinstance(` appears only in `formal/hostmods/ast.mojo`'s
docstring (lines 31, 43 — examples of what the hostmod cannot do);
the exact sentence "`isinstance(...)` is not lowered" has zero hits
in `bugs/sweeps/*.txt`. `]\s*\*` candidates: 16 lines, all subscript
multiplies, comments or docstring examples — no census file writes
a list repetition. Both round-5 preconditions still answer "no
census consumer today".

Behind-the-wall probes (temp copies, both architectures, gb8): row
17 with its three counts written as literals — at 4096, arm64
advances past the repetition to a `Float32(...)` mixing refusal in
the value-fill loop and x86_64 refuses at the frame blob budget;
at 4, both architectures refuse at the same `Float32` mixing. So
the fold-locals slice would move row 17's refusal, not close it
(measured, not assumed — round 5's arm64 spill question answered:
arm64 admits the 4096 reservations and stops later). Row 22 with
its `isinstance` calls replaced by `True` refuses next at the
local-import refusal for `os` (row 18's shape), before any
tree-valued `ast` question is reached. Neither file is one slice
from building.

Remaining loci, in the order this lane attacks them: (1) row 22's
sequenced first slice — build-time `isinstance` fold for a
receiver proven single-valued at the call with the type argument a
plain builtin name, refusing with today's sentence otherwise
(round 5's sequence, pins in `test_formal_run.py`); it moves row
22's first wall (measured above: local imports, then tree-valued
`ast`) and is not claimed to close the row. (2) Row 17's
fold-locals reader — one shared reader in `formal/model/` beside
`integer_literal_value`, asked by both repetition arms, with a
conservative literal-assignment environment (round 5's sequence);
measured above to advance arm64 to the `Float32` wall and to refuse
at x86_64's blob budget at 4096 — not claimed to close the row.
Rows 12-16, 18, 19, 20, 21 stand as rounds 1-4 left them: honestly
classified refusals, out of sweep scope since `e66a345f1`.

## 2026-12-15 round 8: both sequenced first slices landed — row 22 fold (`260c9cc8e`), row 17 fold-locals (`eb82935c5`) (partial)

Branch `work/a20n455-step-22-verdicts-b` on the round-7 census
(`1af3867c5`). Both round-5 first slices executed locus-by-locus;
neither closes its row file (round 7's probes measured both walls
in advance), so T=11 is unchanged and this doc stays open for the
two programmes below.

### Row 22 slice 1: literal `isinstance` folds (`260c9cc8e`)

`model.isinstance_literal_answer` (`formal/model/builtins.py`)
accepts exactly: callee `isinstance`, two positional args, receiver
a PURE literal (scalar, or container whose every element is pure —
folding drops the call, so anything with an evaluation effect,
a call inside a list literal or an interpolated field, keeps the
refusal), type argument a plain builtin name not bound by the
function (`callee_is_a_bound_value`) or the module. Matching is
CPython's: `bool` is an `int`, `object` matches everything.
The refusal pre-pass steps aside for exactly these calls (the
`getattr` shape, same predicate), and `formal/build.py` rewrites
them to `BoolLiteral` beside the `getattr` erase. The table row is
amended to say the literal shape is not refused; name/call
receivers, tuple type arguments and bound type names keep the
refusal verbatim. Conformance flips: `isinstance_of_an_int_literal`
and `isinstance_of_a_string_literal` are now run cases CPython
decides; `isinstance_of_a_name` still refuses. Row 22's file still
refuses at `isinstance` on both architectures — its receivers are
`ast.walk` values and its type arguments are `ast.Call` members,
neither foldable — so its table message is unchanged in its first
100 chars; the refusal now carries the appended caveat sentence.
Pins: 15 cases in `ISINSTANCE_LITERAL_CASES` (`test_formal_run.py`,
both architectures — int/str/bool/float/list/dict/None/object
positives, name/call/impure/tuple/bound-type refusals) plus the
conformance group (2 answered, 4 refused; harvested bucket 0
failed over CPython's own 164 calls).

### Row 17 slice (a): fold-locals repetition counts (`eb82935c5`)

`model.folded_repetition_count` (`formal/model/types.py`, beside
`integer_literal_value`) is asked by both backends' repetition arms
only (`_static_int` stays syntactic for its other questions). A
name qualifies iff its ONLY binding occurrence in the whole
subtree (parameters of any nested def/lambda, loop and comprehension
targets, walruses, imports, augmented/multi writes all counted) is
one direct `fn.body` statement with a literal-only RHS, and every
read sits at a later, known source line. The count then folds over
`+`/`-`/`*` and qualified names. Pins: 7 cases in
`REPEAT_FOLD_CASES` (literal/product/`var` assignments build+run
both architectures; reassigned/branch/for-target/augmented counts
keep the REPETITION refusal beside the round-2 parameter pin).
Re-measured after: `dumb_gemm` on arm64 advances past the
repetition to the `Float32(...)` mixing refusal in the value-fill
loop (byte-identical to round 7's literal-count probe); on x86_64
it refuses at the frame blob budget (4096-element lists against
the shared container budget), also as probed. Table row 17 now
carries the arm64 message; the architectures diverge here.

### Verification (all under `tools/memslot.py`, final code)

`test_formal_run.py` FULL: PASS=1434 FAIL=0 (includes all 22 new
pins). `test_refusal_taxonomy.py`: PASS (366/366 checks, 55
families, 73 causes). `test_formal_value_model.py`: PASS=158
FAIL=0. `test_formal_builtin_refusal_wording.py`: 5 tests OK.
Conformance `runtimetype` + harvested: 0 failed (above).
`test_gimple.py` (gb16): 499 passed / 19 failed — zero delta
against the master baseline of 499/19; no gimple-path file is
touched by either slice (visible failures are the ec65 undefined
`__mojo_dispatch_*` class). `tools/dangling_doc_refs.py --ratchet`
exit 0 after the census commit; re-run with this Status. No
gate/bootstrap/native/full-check run (lane rules); the ec65/gb30
block registered in round 7 touches neither slice (interpreter-
driven formal builds).

### What remains — the two programmes, with closing sequences

- Row 17: (i) the `Float32` mixing refusal — an explicit-conversion
  programme on the formal path (`Float32(x) * 0.0625 - 0.5` mixing
  an unestablished kind with a double; the refusal's own remedy is
  `float(n)`/`Int(x)`, i.e. typed conversion nodes the value model
  must classify), then (ii) x86_64's blob budget for
  runtime-sized reservations (dynamic frame slots, round 5 (b):
  model statement + run-time guard, both `_emit_list_repeat` arms
  growing the frame, Lean frame lemmas), then (iii) whatever
  `List[Float32]` parameters and `_mojo_gpu_*` intrinsics refuse
  behind those. Closing test per step: re-build `dumb_gemm` (both
  architectures) and advance the named refusal, with
  `test_formal_run.py` pins beside `REPEAT_*`.
- Row 22: (i) function-local imports declaring homes (the measured
  next wall: `import ast, os` inside the test body refuses as
  row 18's shape does), then (ii) tree-valued `ast`
  (`parse` returning a walkable tree, `walk`, node fields as
  values — the hostmod impossibility list at
  `formal/hostmods/ast.mojo:28-62`), then (iii) `isinstance`
  against a member type (`ast.Call`) once values carry kinds the
  walk can return. Closing test per step: re-build
  `test_regress_stale_budget_literal_fix.py` (both architectures)
  and advance the named refusal; the fold above already covers
  any literal-receiver call such a tree would produce.

Rows 12-16, 18, 19, 20, 21 unchanged: honestly classified refusals,
out of sweep scope since `e66a345f1`.

## 2026-12-15 round 9: census at `95fcf54a0` — ancestry verified, all 11 rows re-measured both architectures in one gb8 (census before code)

Branch `work/a20n476-step-22-verdicts-b` at `95fcf54a0`. Ancestry
re-checked this round: round 1–8 prerequisite commits named above
(`afe54a437`, `96ab5174c`, `2201eacd9`, `4c8bc9e7f`, `eb82935c5`,
`260c9cc8e`, `1af3867c5`/`3dc64904d`, original rows `3484a6f6e`/
`2c0f32aaf`, sweep-scope `e66a345f1`) are all ancestors. Sibling
chunk a is FULL-closed: `655220dd7` (landing `6593ffd46`) is an
ancestor and the chunk-a doc was DELETED with its full close — not
duplicated here. Siblings c/d partials are landed ancestors and
their docs stay open on their own programmes: c `a0176c67f`
(loci 1-2 landed, loci 3-5 measured), d `062b36fa2`/`f1ae5b196`
(loci 1/2/5-classification landed); neither is a prerequisite of
rows 17/22 below. The round-7 external block commits `b563ef100`
+ `b1931a1a9` are now ancestors; the ec65 merge commit is an
ancestor too. No locus below needs a self-host binary.

Re-measured today (all 11 rows x arm64+x86_64 =
`fire.py build --formal --no-prove --backend=<arch>` in ONE
`tools/memslot.py --gb 8` reservation, peak 0.3 GB, no
`--no-cache`): every row still refuses (exit 1) on both
architectures, T=11 M=0 S=0 C=0 unchanged at the table's
first-100 level except row 17's known architectural divergence
(round 8): arm64 refuses at the `Float32(...) * FloatLiteral -
FloatLiteral` mixing refusal (table row 17's current message),
x86_64 refuses at the frame blob budget — now worded "a list
repetition does not fit in the frame: it needs 16 bytes and this
function has 0 left for containers" (the 16-byte element-blob
ask against an already-exhausted shared budget in that body).
Rows 12-16, 18-22 measure byte-identical first lines on both
architectures to round 8's captured texts (row 22 still carries
the literal-fold caveat sentence). No new false sentence found.

Remaining loci, in round 8's recorded order, attacked this round
as far as closable with a pin per locus: row 17 (i) `Float32`
explicit conversion, (ii) x86_64 dynamic frame slots, (iii)
`List[Float32]`/`_mojo_gpu_*` walls behind those; row 22
(i) function-local imports declaring homes, (ii) tree-valued
`ast`, (iii) member-type `isinstance`. Rows 12-16, 18, 19, 20, 21
stand as rounds 1-4 left them.

