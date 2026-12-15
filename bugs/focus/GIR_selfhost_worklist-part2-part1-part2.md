SPLIT: part1 (a20n353, fix `b4c7e0669`); part2 (a20n349); part3 (a20n351); the runtime-reading part (a20n410 — healthy pair, both probes `identical`, see the a20n410 Status below)
SPLIT loci closed: the `return self._parse_funcdef([])` /
`return self._parse_assert()` stage1 gcc locus and the binder_bound
delegating-wrapper gcc locus split off here are closed: fix `fcd1628a9`,
pinned by `test_gir_selfhost_stage1_parse_stmt_gcc.py` and
`test_gir_selfhost_stage1_binder_bound_gcc.py`

# GIR self-host worklist part 2 part 1 part 2: measure the unknown-arity pair's construction and read sites

Split from `GIR_selfhost_worklist-part2-part1` (hard). The parent names one suspect: the pass-through
pair `out.append((_st, _sv))` at `mojo/backend_gimple/emit_calls.py:13197`, which the spread consumer
reads back at source lines 13359-13360 and subscripts as a WORD (`mojo_word_subscript`), where the
binary raises `object is not subscriptable`. Before a fix can be chosen, the parent's measurement
plan needs two facts recorded: the static shape of that producer and consumer in the emitted C,
and the runtime kind of the word read (the second needs the binary; see Acceptance).

## Goal

Land the static half of the measurement as a test, and record in this doc's Status (below) the
runtime half, measured on the self-hosted binary by the integrator, so that part 3 chooses its fix
from readings and not from a guess.

## Acceptance

- The emitted C for the unknown-arity arm, from `gimple_codegen.compile_to_gimple(<emit_calls.py>,
  do_imports=False)`, is recorded in the test's assertions: the pair is built with
  `mojo_list_new()` and appended with `mojo_list_append_kinded(out, <pair>, 'l', 'i')` (the kinds
  the compiler actually emits; the original `'l', 'l'` was a guess, corrected by measurement, see
  Status); the consumer reads element `i` with `mojo_list_get_untyped(arg_pairs, i)` and subscripts
  the word with `mojo_word_subscript`.
- Runtime half (integrator, not this part's test): on the self-hosted binary built with
  `tools/selfhost_probe.py build`, run `probe` on `def add3(a, b, c)` / `args = [1, 2, 3]` /
  `print(add3(*args))` under lldb with a breakpoint on `mojo_word_subscript`, and print the runtime
  kind of the word it raises on. Record the kind, the element index, and whether the word is the
  pair or a list that holds it, in the Status section of this doc.

## Done when

New test `test_gir_selfhost_worklist_part2_part1_part2.py` (added by this part). It runs
`gimple_codegen.compile_to_gimple` on `mojo/backend_gimple/emit_calls.py` with `do_imports=False`
(about 20 s, 0.5 GB) and asserts the three facts in Acceptance hold in the emitted C. It FAILS if
any of them is absent, so a rename of the arm cannot silently make the test vacuous.

    python3 tools/memslot.py --gb 8 --label part2-part1-part2 -- python3 test_gir_selfhost_worklist_part2_part1_part2.py

## Status

Static half (2026-12-11, worker `bug-gir-selfhost-worklist-part2-part1-pa-2`, then
`-pa-4`): the test is in `test_gir_selfhost_worklist_part2_part1_part2.py`. Under `-pa-4` the whole-file
compile of `emit_calls.py` was unblocked by a fix to the mixed-name classifier (see the blocker below),
and BOTH tests now pass (`python3 test_gir_selfhost_worklist_part2_part1_part2.py`, 2 tests OK, 26 s,
0.6 GB). The static Acceptance facts hold in the emitted C.

This doc stays open because the Goal's RUNTIME half is not measured. The Done-when test is the static
half only; the binary reading is still needed to pick part 3's fix.

Measured on the reference compiler, at 0960086de:

- **Line numbers have moved.** The producer `out.append((_st, _sv))` is at `emit_calls.py:13375`, in
  `lower_call_arg_pairs` (13298). The consumer reads `arg_pairs[_ai][0]` / `[1]` at 13603-13604, in
  `_expand_sole_spread_into_fixed_slots` (13471). 13197 and 13359 are stale.
- **Producer C** (`lower_call_arg_pairs` compiled alone; the arm is its `#line 78`): `_t = mojo_list_new();
  mojo_list_append_str(_t, _st); mojo_list_append_word(_t, _sv); mojo_mark_as_tuple(_t);
  mojo_list_set_kinds(_t, <kinds slit>); ... mojo_list_append_kinded(out, _t<cast>, 'l', 'i');`. The
  kinds are `'l', 'i'`, not `'l', 'l'`. The second slot is written as a WORD (`append_word`), so the
  pair's value slot holds whatever `_sv` is boxed as.
- **Consumer C** (`_expand_sole_spread_into_fixed_slots` compiled alone): `_t356 =
  mojo_list_get_untyped(arg_pairs, _t355); _t359 = mojo_word_subscript(_t356, _t358);`. So the read and
  the word subscript are as the acceptance says.
- **Blocker (fixed 2026-12-11, `-pa-4`).** `gimple_codegen.compile_to_gimple` on the WHOLE `emit_calls.py`
  raised the mixed-name refusal (`'arg_pairs': ... cannot also hold a value of another C type`) from
  `_lower_named_call` (emit_calls.py:16211). Root cause: `mixed_value_locals` in
  `mojo/backend_gimple/emit_infra.py` never recorded a tuple destructure of a call (`p, k = f(y)`) as a
  binding, so `_pre_args` (`= None`, then `_pre_args, _pre_kinds = lower_call_arg_pairs(...)`) looked
  None-only and was boxed; its copy into `arg_pairs` (a container) was then refused. The classifier now
  records each such target as an unproven binding. Regression case:
  `none_then_tuple_destructure_copied_to_container` in `test_codegen_mixed_kind_local.py`. The blocker
  doc is deleted. A separate, still-refused shape (a None-only copy into a container name with no
  destructure) is fixed by the `none_only_copy_into_container_name` case in the same test file: a
  copy from a name every binding of which is None stores the NULL word a pointer slot holds for None.

Runtime half (integrator, not yet measured): the binary's rejected word, its kind, and its element
index. This is still the part that picks part 3's fix.

## Status update (2026-12-11, worker `bug-gir-selfhost-worklist-part2-part1-pa-2`, `-pa-2` round)

Re-ran the Done-when test on this branch: `test_gir_selfhost_worklist_part2_part1_part2.py` 2 tests OK
(45 s, 0.6 GB peak, under `memslot --gb 8`), and `test_codegen_mixed_kind_local.py` 5/5 OK. The static
half stands. The doc stays open because the runtime half is still unmeasured; the bug is not fixed.

Runtime half is still unmeasured. The probe needs a self-hosted binary, which this round does not build.

What the runtime code predicts, for the integrator to check (not verified here):

- `mojo_list_get_untyped` (`runtime/fire_runtime.c:2816`) unwraps a None box and a bool box to the raw
  word 0 / 0-1. If `arg_pairs[_ai]` holds a None (or False) element at the spread's index, the consumer
  receives the word `0`.
- `mojo_word_subscript` (`runtime/fire_runtime.c:14005`) on a word that is not a box, not a lazy range,
  not a registered list / bytes / dict, and not a str pointer, falls through to
  `mojo_raise_type_error("object is not subscriptable")`. The word `0` takes that path.
- So the prediction: the raised word is `0` (kind None/int, not a pair box), and the element index is the
  spread's slot. If the probe instead shows a boxed `'l'` kind holding a list, the pair is present and the
  fault is elsewhere; if it shows a bare non-zero word, the pair was stored unboxed.

Next step for the integrator: build the binary with `tools/selfhost_probe.py build`, run
`probe` on `def add3(a, b, c)` / `args = [1, 2, 3]` / `print(add3(*args))` with a breakpoint on
`mojo_word_subscript`, and print `w`, `i`, and the box kind of `w` (if boxed). Record the three values
in this Status section, then pick part 3's fix from them.

## Status update (2026-12-11, worker `bug-gir-selfhost-worklist-part2-part1-pa-3`)

Re-ran the Done-when test on this branch: `test_gir_selfhost_worklist_part2_part1_part2.py` 2 tests OK
(20 s, 0.6 GB, `memslot --gb 8`). `test_codegen_mixed_kind_local.py` 5/5 OK. The static half holds.
The doc stays open: the runtime half is still unmeasured, and the bug is not fixed. This doc is not
deleted on the strength of the static test alone, because deleting it would drop the one open
measurement part 3 depends on.

Read-through of the runtime prediction above (no binary built; the build is ~15 min and 10 GB, outside a
light worker's budget). Two corrections for the integrator:

- The pair is stored under kind `'l'`. `mojo_list_get_boxed` returns a `MOJO_KIND_LIST` slot as the BARE
  list pointer, not a box (`runtime/fire_runtime.c:2710-2721`). So `mojo_list_get_untyped` on a pair slot
  returns that pointer, and `mojo_word_subscript` takes it through `mojo_is_registered_list`
  (`fire_runtime.c:14022`). A healthy pair does not raise.
- The word `0` is raised only if `arg_pairs[_ai]` is itself a None or False element. The producer appends
  only pairs, so a None there must come from another append or store into the same list. The prediction
  is therefore not confirmed. A second route also raises: a non-zero bare word that is not a registered
  list, bytes, dict, lazy range, or str falls through to `object is not subscriptable`
  (`fire_runtime.c:14030`). A probe must print the raised word `w` and test which of these it is:
  `w == 0`, `mojo_is_registered_list(w)` false, or a box with kind other than `'l'`.

Next step (unchanged, integrator): `tools/selfhost_probe.py build`, then `probe` on the `add3` program with
a breakpoint on `mojo_word_subscript`. Record `w`, `i`, and, for each of the three cases above, which one
holds.

## PARKED (2026-12-13, worker `a20-gir-selfhost-worklist-part2-part1-`, owner park directive)

Cold-resume state. Read this section first; everything above it is intact history.

- **Branch / worktree / claim**: branch `work/a20-gir-selfhost-worklist-part2-part1-`, worktree
  `work/a20-gir-selfhost-worklist-part2-part1-`, claim
  `a20-gir-selfhost-worklist-part2-part1-` (registered by parent for 24h; NOT released by this worker).
  Base at branch creation: `cf4aa5a36` (master HEAD then). This doc was moved
  from `bugs/hard/` to `bugs/xhard/` by the park commit (see below; resumed to
  `bugs/hard/` by `de50a27ed`); no README/index/citations/registry were touched
  (landing stack regenerates).
- **Commits on this branch**:
  1. `11ddd47ed` — "GIR part2-part1-part2: pin current pair shapes (linked 'l','l' append, fused
     keep-none consumer read)". The only code/test change of this round (see next bullet).
  2. The park commit containing this section + the doc move (its hash is the commit that adds this
     text; `git log --oneline -3` on the branch names it). No other commits.
- **What landed (this round, `11ddd47ed`)**: a real partial fix to the static half. At HEAD
  (`cf4aa5a36`) the doc's named quick test **failed**: `test_consumer_reads_element_i_and_subscripts_the_word`
  asserted the old `mojo_list_get_untyped(arg_pairs, i)` read, but the emitted consumer now uses the
  fused load `mojo_word_untyped_from_keep(mojo_list_get_untyped_keep_none(arg_pairs, i))`
  (`runtime/fire_runtime.c:2986` `mojo_list_get_untyped_keep_none`; `runtime/fire_runtime.h:1062`
  `mojo_word_untyped_from_keep` inline; same None->0 / bool->bits / else-unchanged semantics as the old
  read, one load instead of two). Separately, the producer test had gone **vacuous**: its anywhere-match
  for `mojo_list_append_kinded(out, <pair>, 'l', 'i')` matched other arms' appends, because the pair
  arm's own append is now `('l', 'l')` (pair internal kinds `mojo_list_set_kinds(pair, "pi")`;
  emit_calls.py:13828 `out.append((_st, _sv))` in `lower_call_arg_pairs`, now at 13751). The test now
  (a) links the append to the arm — first `out` append within 2000 chars after the `(_st, _sv)` build,
  asserted exactly `('l', 'l')` (first byte load-bearing: consumer reads a kind-'l' slot back as the
  bare list pointer; second byte is the prior-kind, `'i'` at the 2026-12-11 measurement, `'l'` now);
  (b) scopes the consumer assertion to the emitted body of
  `_expand_sole_spread_into_fixed_slots` (`mojo/backend_gimple/emit_calls.py:13926`; pair reads
  `arg_pairs[_ai][0]`/`[1]` at 14060-14061) and requires fused-read subscript indices `{0, 1}`;
  (c) leaves the `_var_slot = -1` companion test untouched. No production code was changed (no
  `fire_compiler.py`/`gimple_codegen.py`/`module_loader.py`/`mojo/backend_gimple/*`/`mojo/middle/*`
  edits), so no stdlib-suite run was owed for this change.
- **Measured evidence (this round)**:
  - `python3 test_gir_selfhost_worklist_part2_part1_part2.py` under
    `tools/memslot.py --gb 8 --label a20-gir-selfhost-worklist-part2-part1-`: **3/3 OK** (50.5 s,
    0.6 GB peak). Before the fix it was 2 passed / 1 failed (consumer assertion) on the same command.
  - `python3 test_gir_selfhost_worklist_part2_part1_part1.py` (reference oracle, part1): **OK**,
    2 shapes agree with CPython.
  - `python3 test_codegen_mixed_kind_local.py` (blocker regression file named above): **6/6 passed**.
  - `python3 test_gir_selfhost_worklist_part2_part1_part3.py` (sibling part3 test, NOT this doc's):
    **FAILS at HEAD** (1 of 2) for the same accessor evolution — its `ELEMENT_READ` still expects plain
    `mojo_list_get_untyped`. Not fixed here (separate part/owner); its update should mirror (b) above.
  - Emitted-C facts were read from a full `gimple_codegen.compile_to_gimple(emit_calls.py,
    do_imports=False)` dump at HEAD (502,095 lines): producer `_t600 = mojo_list_new(); ...;
    mojo_list_append_kinded(out, _t602, 'l', 'l')` (#line 13828); consumer
    `_t211 = mojo_list_get_untyped_keep_none(arg_pairs, _t210); _t212 =
    mojo_word_untyped_from_keep(_t211); ... _t214 = mojo_word_subscript(_t212, _t213)` with index
    temps 0 and 1 (#line 14060/14061).
  - **Runtime half: NOT measured (unverified/pending).** Two build attempts failed before any probe:
    (i) sibling lane's `tools/selfhost_probe.py build` was killed at its 20-min memcap wall under
    load ~47 (peak only 3.5 GB, no binary); (ii) this worker's own build
    (`SELFHOST_PROBE_DEBUG=1 tools/memslot.py --gb 30 --minutes 240 -- python3
    tools/selfhost_probe.py build <scratch>/a20_selfhost`) completed with **"build failed", exit 1,
    peak 16.1 GB** (gcc stage; ~582k-line log in scratch `a20_selfhost-build.log`, actual first gcc
    error not triaged) and the shell wrapper was then cancelled by a server restart on 2026-12-13.
    No self-hosted binary was ever produced in this round, so no `probe` verdict and no lldb word
    reading exist. Scratch artifacts (outside the repo, may not survive): probe program
    `add3.mojo` (`def add3(a,b,c)` / `args=[1,2,3]` / `print(add3(*args))`), lldb python callback
    `a20cb.py` (stops only when `mojo_word_subscript`'s caller symbol contains
    `_expand_sole_spread_into_fixed_slots`, prints x0=`w`, x1=`i`) and batch script `run.lldb`
    (4 hit/continue cycles, `memory read` at `$x0` to distinguish a MojoList header from
    `MOJO_BOX_MAGIC`), all under the opencode temp dir `a20_probe/`.
  - Updated static runtime prediction (supersedes pa-2/pa-3 above, still **unverified on a binary**):
    a healthy pair slot reads back as the bare pair list pointer — producer appends under kind `'l'`;
    `mojo_list_get_boxed` returns `l->data[idx]` for `MOJO_KIND_LIST` (`fire_runtime.c:2847-2848`);
    `mojo_list_get_untyped_keep_none` passes it through (not a None/bool box) and
    `mojo_word_untyped_from_keep` returns it unchanged (`.h:1062-1070`);
    `mojo_word_subscript` then takes the registered-list arm (`fire_runtime.c:14256`) and reads
    pair[0]/pair[1]. The word-0 route needs `arg_pairs[_ai]` itself to be a None/False element (the
    producer appends only pairs), and the absent-`_kwp` route is already guarded by `_has_kwp`
    (`emit_calls.py:14042-14046`). If the binary still raises, the probe must print `w`/`i` and
    discriminate: `w == 0`, `w` boxed with kind != 'l', or `w` a bare unregistered word.
- **Exact remaining items, in order**:
  1. Build a self-hosted binary at current master: `tools/memslot.py --gb 30 --minutes 240 --label
     <claim> -- python3 tools/selfhost_probe.py build <dir>` (the earlier failure at `cf4aa5a36` —
     first gcc error in the scratch build log — may need triage if it reproduces; check whether it is
     HEAD breakage or load/restart fallout before blaming this arm).
  2. `python3 tools/selfhost_probe.py probe <dir> <add3.mojo>` and on
     `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`; record verdicts. If `identical`/rc 0,
     the runtime fault no longer reproduces at HEAD.
  3. lldb: breakpoint on `mojo_word_subscript` filtered to the `_expand_sole_spread...` caller
     (prepared callback above; recreate if scratch is gone), `--dump-full` on the add3 program;
     record `w`, `i`, and whether `w` is the pair (MojoList header, len 2) or a list holding it; if it
     raises instead, break on `mojo_raise_type_error` and read frame-1 `x0`/`x1`. Record all three in
     this doc's Status (this is the Acceptance runtime half).
  4. Only then choose part 3's fix (parent `bugs/focus/GIR_selfhost_worklist-part2-part1.md`): if the
     probe passes, part 3 is a no-code-change close-out plus updating
     `test_gir_selfhost_worklist_part2_part1_part3.py`'s stale `ELEMENT_READ` to the fused load; if it
     raises, fix at the producer (`lower_call_arg_pairs`, emit_calls.py:13828) or consumer
     (`_expand_sole_spread_into_fixed_slots`, emit_calls.py:14060) per the measured word — not a
     `funcs/28` special case — and re-run steps 2-3 plus `python3 tools/suite.py stdlib` if
     `mojo/backend_gimple/*` is touched.
  5. Doc disposition on resume: this doc (now in `bugs/xhard/`) closes only when item 3's reading is
     recorded; the named test already passes, so do not delete on the static test alone. On full
     completion, move/delete per landing-stack rules and run `python3 tools/dangling_doc_refs.py
     --ratchet` (the parent hard doc's SPLIT line still cites this stem).
- **Blockers**: machine load + memslot contention (96 GB budget fully held, load ~47 during attempts;
  a 30 GB build queues at the FIFO head and its gcc stage failed once, untriaged); server restart
  cancelled the wrapper. Nothing in the tree blocks resuming.
- **Caveats**: the `'l', 'l'` prior byte and fused-load spelling are HEAD measurements and will drift
  again (they already drifted twice in two days) — the test is meant to fail loudly then. The runtime
  prediction above is a code reading, not a measurement.

## Status update (2026-12-13, xhard-resume worker `a20n81-gir-selfhost-worklist-part2-pa`)

Branch `work/a20n81-gir-selfhost-worklist-part2-pa`. Commits on this branch:
`de50a27ed` (doc moved `bugs/xhard/` -> `bugs/hard/`, alone) and `0d2c817e1`
(static re-pin, below). No production code touched (`git diff --stat` against
the branch base: the doc rename + `test_gir_selfhost_worklist_part2_part1_part2.py`
only), so no stdlib-suite run was owed for this round's change.

**Static half: re-pinned and passing (real partial).** At current HEAD the named
test failed again on the consumer assertion (2 passed / 1 failed, found indices
`[]`): the pair reads at `emit_calls.py:15511-15512` (`_at = _as_str(arg_pairs[_ai][0])`,
`_av = _as_str(arg_pairs[_ai][1])`, in `_expand_sole_spread_into_fixed_slots` at
15344; producer pair arm now at 15159 in `lower_call_arg_pairs` at 15077) no
longer lower to `mojo_word_subscript`. The emitted chain in a full
`compile_to_gimple(emit_calls.py, do_imports=False)` dump at HEAD is, per slot:
`mojo_list_get_untyped_keep_none(arg_pairs, i)` ->
`mojo_word_untyped_from_keep` -> `mojo_box_word` -> `(int64_t)` -> `(MojoList *)`
cast -> literal index -> typed accessor, namely `mojo_list_get_str_checked`
at index 0 (`_at`) and `mojo_list_get_int_fast` at index 1 (`_av`). The producer
arm's own append is still `('l', 'l')` (first byte load-bearing, as before) and
the `_var_slot = -1` companion pin still holds. `0d2c817e1` re-pins the consumer
assertion to exactly that chain (scoped to the consumer body, per-accessor, so
neither slot can satisfy the other). Measured: named test under
`tools/memslot.py --gb 8` **3/3 OK** (26.8 s, 0.7 GB peak); before the re-pin
the same command failed the consumer test alone. Sibling note (not run this
round): part3's helpers evaluated offline against the same HEAD dump still
return producer `('l', 'l')` and consumer `True`, but only via its whole-file
anywhere-match for a subscripted `arg_pairs` read, not the scoped pair reads
above; part3's own re-pin should mirror this round when it resumes.

**Runtime half: still NOT measured — blocked on the stage1 build at HEAD.**
One build attempt this round, from this tree:
`tools/memslot.py --gb 30 --minutes 240 --label a20n81-gir-part2p1p2 --
python3 tools/selfhost_probe.py build <scratch-dir>` (absolute out dir, debug
info on). It queued behind other lanes, then completed `build failed`, exit 1,
memcap peak 17.6 GB at the gcc stage. No binary was produced, so there is **no**
probe verdict and **no** lldb word reading this round; nothing below claims one.
The first real gcc errors (`: error:` lines in the scratch build log; the many
other `error:`-looking lines are quoted source text) are the same family the
parent doc parked, line-shifted:

- `fire_compiler.py:10841,10843,10967,11104` — `expected expression before '('
  token` in `Parser._parse_stmt` (`self._advance(); return
  self._parse_funcdef([])`, `return self._parse_assert()`), plus `:11241`
  `invalid argument to gimple call`;
- `gimple_codegen.py:5696` — `expected expression before '-' token` in the
  delegating `_expand_sole_spread_into_fixed_slots` wrapper
  (`binder_bound=binder_bound` call), plus `:5697` `non-trivial conversion in
  'integer_cst'` (a stray `_t3 = -2;` diagnostic follows it);
- `myinterpreter.py` — `'_MojoFloatLiteralType' has no member named
  '_clscell_infinity'` etc. at `:1504-1507`, `'_clscell___slots__'` at
  `:2608/:2634`, and a further `expected expression before '('` cluster at
  `:9019/:9028/:9407ff/:11875`.

Because this branch's diff contains no production files (above), this is a
failure of the tree at the branch base, not of this round's change; it matches
the parent doc's parked stage1 gcc failures, which remain unbisected there.

The runtime prediction is unchanged from the PARKED section and remains a code
reading, not a measurement: a healthy pair slot (kind `'l'`) is read back as
the bare pair list pointer through the chain above, and the absent-`_kwp` route
is guarded by `_has_kwp` (`emit_calls.py:15480-15484`, whose comment names this
exact `add3(*args)` subscript fault). Prepared and ready in scratch for the
next attempt (outside the repo, may not survive): the `add3` probe program
(`def add3(a,b,c)` / `args=[1,2,3]` / `print(add3(*args))`) and an lldb
callback adapted to HEAD — breakpoints on `mojo_list_get_str_checked` and
`mojo_word_subscript` filtered to the `_expand_sole_spread_into_fixed_slots`
caller (prints `x0`/`x1` plus the MojoList header `data,len,cap` and the first
elements at `x0`), and on `mojo_raise_type_error`/`mojo_raise_index_error`
(printing the message at `x0`).

**Exact integrator steps, in order:**

1. Fix the stage1 gcc failures at HEAD in the parent programme
   (`bugs/focus/GIR_selfhost_worklist-part2-part1.md` PARKED item 1 is the
   owner; its decisive first step is a stage1-only `fire.py build fire.py` on
   clean master vs the suspect emission changes, then bisect). Do not start
   from this doc's test file.
2. Rebuild: `tools/memslot.py --gb 30 --minutes 240 --label
   a20n81-gir-part2p1p2 -- python3 tools/selfhost_probe.py build <dir>` with an
   absolute `<dir>`; record exit/peak and the first `: error:` lines if it
   fails again.
3. `python3 tools/selfhost_probe.py probe <dir> <add3.mojo>` and on
   `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`; record each
   verdict (`identical`/`refused`/`DIFFERENT`) verbatim.
4. lldb (ASLR on, debug binary): filtered breakpoints as prepared above;
   record `x0`/`x1`, the MojoList header (`len==2` with element 0 the ctype
   string is the healthy-pair reading), or the raised message if it raises.
   Append all three (verdicts, word, index) to this Status — that is the
   Acceptance runtime half.
5. Disposition only after step 4: if the probe is `identical` and the header
   reading is the healthy pair, this doc's Done-when is fully met — delete it
   in the same commit as the recording change and run
   `python3 tools/dangling_doc_refs.py --ratchet` (at last measure the only
   other citer of this stem is the parent xhard doc's SPLIT line). If it
   raises, fix at the producer (15159) or consumer (15511-15512) per the
   measured word — not a funcs/28 special case — rebuild, re-run steps 3-4,
   and `python3 tools/suite.py stdlib` if `mojo/backend_gimple/*` is touched.

## Status update (2026-12-14, runtime-reading round a20n410) — runtime half MEASURED healthy; runtime-reading part closes

Branch `work/a20n410-gir-selfhost-worklist-part2-pa`, base `70734214e`
(the fleet-green master `3169f082c` and the scan fix `b4c7e0669` are both
ancestors of HEAD, `git merge-base --is-ancestor` verified). One sole
fleet-form build from this tree
(`tools/memslot.py --gb 30 --minutes 240 -- tools/selfhost_probe.py build <out-dir>`,
no nested memcap; no sibling/CAS binary used): exit 0, memcap peak 17.4 GB.
No production code was touched by this round, so no compiled-path gate is
triggered.

Reference half fresh (done-when command under an 8 GB memslot, no binary):
`PASS: reference, add3 matches CPython; generated lldb apparatus holds the
filtered breakpoints`, then `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by
design, peak 0.1 GB).

Full done-when on the from-tree binary (`SELFHOST_OUT=<out-dir>`): exit 0,
peak 1.2 GB:

- `PASS: reference, add3 matches CPython; generated lldb apparatus holds the filtered breakpoints`
- `PASS: self-hosted probe, add3 and funcs/28 identical, rc=0`
- `PASS: self-hosted lldb reading, filtered pair read len=2, no raise`

Probe verdicts verbatim (`tools/selfhost_probe.py probe <out-dir> <add3> <funcs/28>`):

- `add3                         rc=0    utf8-ok identical (0 diff lines)`
- `28_star_double_star_unpack   rc=0    utf8-ok identical (0 diff lines)`

Lldb reading verbatim (filtered hits from
`_expand_sole_spread_into_fixed_slots`; no `RAISED` line):

- `PAIR-READ sym=mojo_list_get_str_checked x0=0x7762115080 x1=0 caller=mojo_backend_gimple_emit_calls__expand_sole_spread_into_fixed_slots_506675 data=0x7762115098 len=2 cap=2 elem0=0x105ad0f60 elem0_str='int64_t'`
- `PAIR-READ sym=mojo_list_get_str_checked x0=0x7762115080 x1=1 caller=mojo_backend_gimple_emit_calls__expand_sole_spread_into_fixed_slots_506675 data=0x7762115098 len=2 cap=2 elem0=0x105ad0f60 elem0_str='int64_t'`
- `PAIR-READ sym=mojo_word_subscript x0=0x7762ff8fc0 x1=0 caller=mojo_backend_gimple_emit_calls__expand_sole_spread_into_fixed_slots_506675 data=0x7762ff8fd8 len=2 cap=2 elem0=0x7762c66310 elem0_str='a'`

Reading: the pair is healthy — slot 0 reads back through
`mojo_list_get_str_checked` as a len-2/cap-2 pair list whose element 0 is the
ctype string `'int64_t'`; nothing raises (`w == 0`, a boxed kind other than
`'l'`, and a bare unregistered word are all ruled out). The runtime fault
does not reproduce at this HEAD, so no producer/consumer fix is chosen or
needed from this reading.

Disposition: the runtime-reading part's doc is deleted in the closing
commit of this round (its test and UNREGISTERED entry stay as the pin, the
sibling-part precedent); this parent's SPLIT line is repaired in the same
commit to name this round instead of the deleted stem. The closing commit
hash is named in a follow-up parent-only commit on this branch.
