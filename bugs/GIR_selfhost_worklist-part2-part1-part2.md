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
