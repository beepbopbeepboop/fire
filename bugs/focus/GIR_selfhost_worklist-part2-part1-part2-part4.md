# GIR self-host worklist part 2 part 1 part 2 part 4: record the runtime word reading on the self-hosted binary (`add3(*args)`)

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). This part is the
parent doc's runtime half — the measurement every earlier round left
unmeasured because it needs a self-hosted binary (~15-30 min, 16-30 GB
build; an integrator/fleet job, never a light worker's). The parent doc's
static half (sibling parts 2-3 in this split) predicts a healthy pair: the
producer stores the pair under kind `'l'` (`lower_call_arg_pairs`,
`emit_calls.py:15679` at replan measure) and the consumer reads it back as
the bare list pointer through the typed-accessor chain (16093-16094). That
prediction is a code reading, not a measurement; this part turns it into
one, or records exactly how it fails.

Prerequisites, in order: sibling part 1 (the `full_arg_pairs` refusal that
currently stops even the reference whole-file compile, and with it the
self-host build — see `bugs/focus/GIR_selfhost_worklist-part4-part3-part3.md`'s
first diagnostics), then a green fleet self-host build. The two stage1 gcc
loci the parent doc's top note records as closed
(`test_gir_selfhost_stage1_parse_stmt_gcc.py`,
`test_gir_selfhost_stage1_binder_bound_gcc.py`, fix `fcd1628a9`) are NOT
this part's work; both pass at HEAD (verified 2026-12-14).

## Goal

Land the turnkey runtime apparatus in-tree (so the next attempt does not
recreate scratch files in a temp dir, as three rounds already have), and
record on a built binary, in the parent doc's Status: the `selfhost_probe`
verdicts and the consumer's runtime reading — the word, its kind/header at
the first pair read, and whether the fault (if any) is `w == 0`, a boxed
kind other than `'l'`, or a bare unregistered word.

## Acceptance

- New test `test_gir_selfhost_worklist_part2_part1_part2_part4.py` embeds:
  the `add3` program (`def add3(a, b, c)` / `args = [1, 2, 3]` /
  `print(add3(*args))`), an lldb batch + python callback generated into
  `.tmp/` at run time, with breakpoints filtered to the
  `_expand_sole_spread_into_fixed_slots` caller on the HEAD accessors
  (`mojo_list_get_str_checked` for slot 0 is the first pair read; keep
  `mojo_word_subscript` too — it may simply never hit on the HEAD chain)
  plus `mojo_raise_type_error`/`mojo_raise_index_error`, printing
  `x0`/`x1` and the `MojoList` header (`data,len,cap`, first elements) at
  `x0`. Breakpoints are re-derived from sibling part 2's HEAD chain, not
  copied blindly from the parent doc's 2026-12-11 Acceptance.
- On the integrator-built binary (exact commands in the parent doc's last
  Status, steps 2-4): `tools/selfhost_probe.py probe <dir>` verdicts for
  the `add3` program and `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py`,
  recorded verbatim in the parent doc; and the lldb reading (`w`, `i`,
  len-2 header with element 0 the ctype string = healthy pair, or the
  raised message), recorded in the parent doc.
- Disposition recorded, branch chosen by the reading, not guessed here:
  healthy (`identical` + len-2 header) — the parent doc closes per its
  step 5 (delete + `python3 tools/dangling_doc_refs.py --ratchet`, parent
  part 3 close-out alongside); raises — the reading names the locus
  (producer 15679 or consumer 16093-16094 at replan measure) for the
  parent part 3 fix. No fix is chosen in this part.

## Done when

    python3 tools/memslot.py --gb 8 --label part2-part1-part2-part4 -- python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py

The test's reference half (seconds, no binary): the embedded `add3` program
under `fire.py run` equals CPython on the same text, and the generated lldb
apparatus contains the filtered breakpoints above. Like its sibling part
tests it stays unregistered in the gate (the `SELFHOST_OUT` class in
`test_suite.py`'s UNREGISTERED table); the binary half is the integrator
commands in Acceptance, whose output is recorded in the parent doc — an
unset `SELFHOST_OUT` must not read as a pass for that half.

## Status (2026-12-14, a20n352 round 1) — turnkey apparatus landed, reference half fresh-green, binary half pending fleet confirmation; doc stays

Branch `work/a20n352-gir-selfhost-worklist-part2-pa`, base `f4411f314`.
Verdict this round: partial. The Goal's in-tree apparatus (Acceptance
bullet 1) landed and its reference half is fresh-green; the binary half
(Acceptance bullet 2) is unmeasured because no fleet-green binary exists
to measure on yet, so this doc is NOT deleted. No production code was
touched, so no compiled-path gate (stdlib-syntax / test_gimple baseline)
is triggered by this round.

Regression check first: the scan fix `b4c7e0669` (landed `237042a19`)
is an ancestor of HEAD (`git merge-base --is-ancestor` verified). The
regression lane's latest Status reports that bounded fix landed,
per-module refusal gone, pin/neighbours/stdlib-syntax green, and the
fleet gb30 confirmation still pending — it does not report fleet green
on master. At check time the a20n320 confirmation build was in flight
(probe process running, no binary produced yet); a second gb30 build
(a20n303) was also running. No gb30 build was duplicated here, and no
sibling/CAS binary was substituted as proof.

Landed this round: the new test
`test_gir_selfhost_worklist_part2_part1_part2_part4.py`, with an
UNREGISTERED entry in `test_suite.py` under `_GIR_WORKLIST_PART_REASON`
(the SELFHOST_OUT class, like its siblings). It embeds the `add3`
program, generates the lldb batch + python callback into `.tmp/` at run
time with breakpoints filtered to the `_expand_sole_spread_into_fixed_slots`
caller on `mojo_list_get_str_checked` (slot 0, first pair read) and
`mojo_word_subscript` (kept; may never hit on the HEAD chain), plus
`mojo_raise_type_error`/`mojo_raise_index_error`, printing `x0`/`x1` and
the MojoList header (`data`/`len`/`cap`, first element) at `x0`. The
chain was re-derived from sibling part 2's HEAD measurement and
re-checked at this HEAD (producer pair arm `emit_calls.py:15679`,
consumer def 15906, pair reads 16093-16094, slot 0 via
`mojo_list_get_str_checked`), not copied from the parent's older
`mojo_word_subscript` spelling. The binary half requires
`selfhost_probe probe` verdicts `identical`/rc=0 for `add3` and
funcs/28, and an lldb reading of `len == 2` with no `RAISED` line; any
other reading fails with the word/index/message named.

Measured fresh on this tree today:

- Done-when command under an 8 GB memslot: `PASS: reference, add3
  matches CPython; generated lldb apparatus holds the filtered
  breakpoints`, then `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by
  design, peak 0.1 GB) — the reference half passes, the unset variable
  does not read as a binary pass.
- pydiff vs CPython for funcs/28 under an 8 GB memslot:
  `1 programs: OK 1`, peak 0.2 GB, exit 0.
- Sibling static test (`test_gir_selfhost_worklist_part2_part1_part2.py`)
  under an 8 GB memslot: the whole-file `emit_calls.py` compile
  succeeded (26.3 s, 0.7 GB, no `full_arg_pairs` refusal) and the
  producer/consumer assertions passed; its `_var_slot` companion
  assertion FAILS at HEAD. That companion drift is sibling part 2's
  re-pin to make, not this part's; the pair chain this apparatus
  breaks on is the part that passed.
- `python3 tools/dangling_doc_refs.py --ratchet`: exit 0, zero NEW
  citations.

No gb30 build and therefore no first gcc errors this round: the gate
for building is the regression lane reporting fleet green on master,
and it reports confirmation pending with the a20n320 build already
running. There are no probe verdicts and no lldb word reading to record
yet, in this doc or the parent. Caveat: the generated callback/batch
has been compiled and text-checked, never run against a real binary —
the first binary run is the measurement, and a callback/API surprise
there is part of what it will reveal.

Exact next steps (integrator, in order):

1. When the regression lane reports fleet green on master (a20n320 or a
   successor build), build once from this tree in fleet form
   (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out-dir>`,
   no nested memcap), then run
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py`
   and require both probe verdicts `identical` and the lldb `PAIR-READ`
   `len=2` reading with no `RAISED` line. Record the verdicts and the
   reading verbatim in the parent doc's Status (the
   `GIR_selfhost_worklist-part2-part1-part2` hard doc).
2. Disposition only after step 1: healthy (`identical` + len-2 header)
   — the parent closes per its step 5; delete this doc in that same
   commit (removing its UNREGISTERED entry with it) and keep
   `python3 tools/dangling_doc_refs.py --ratchet` at zero NEW. Raises —
   the reading names the locus for the parent part-3 fix; this doc
   stays until that fix lands and step 1 is re-run.

## Status (2026-12-14, a20n361 round 2) — reference half fresh-green again, binary half still pending fleet confirmation; doc stays

Branch `work/a20n361-gir-selfhost-worklist-part2-pa`, base `15351963b`.
Verdict this round: partial, same shape as round 1 refreshed at this
HEAD. The in-tree apparatus landed in round 1 (`f39116fcf`) is
unchanged and its reference half is fresh-green; the binary half is
still unmeasured because no fleet-green build on master has been
reported yet, so this doc is NOT deleted. No production code was
touched, so no compiled-path gate is triggered by this round.

Regression check first: the scan fix `b4c7e0669` (landed `237042a19`)
is an ancestor of HEAD (`git merge-base --is-ancestor` verified).
The regression lane's latest recorded Status still reports fleet
confirmation pending, not fleet green on master. The confirmation
lane's branch tip is still `237042a19`; at check time its worktree
carried an uncommitted fix-forward in `module_gen.py` and its gb30
fleet-form build was still running (admission lines only in its log,
no binary produced yet), so building again from this tree would
duplicate that sibling same-base build. No gb30 build was run here,
and no sibling/CAS binary was substituted as proof.

Measured fresh on this tree today:

- Done-when command under an 8 GB memslot: `PASS: reference, add3
  matches CPython; generated lldb apparatus holds the filtered
  breakpoints`, then `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by
  design, peak 0.1 GB) — the reference half passes, the unset variable
  does not read as a binary pass.
- pydiff vs CPython for funcs/28 under an 8 GB memslot:
  `1 programs: OK 1`, peak 0.2 GB, exit 0.
- `python3 tools/dangling_doc_refs.py --ratchet`: exit 0, zero NEW
  citations.

No gb30 build and therefore no first gcc errors, probe verdicts or
lldb word reading from this tree this round: the gate for building
is the regression lane reporting fleet green on master, and it still
reports confirmation pending with the sibling build in flight.
Caveat unchanged: the generated callback/batch has been compiled and
text-checked, never run against a real binary — the first binary run
is the measurement.

Exact next steps unchanged (integrator, in order):

1. When the regression lane reports fleet green on master, build
   once from this tree in fleet form
   (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out-dir>`,
   no nested memcap), then run
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py`
   and require both probe verdicts `identical`/rc=0 (`add3` and
   funcs/28) and the lldb `PAIR-READ` `len=2` reading with no `RAISED`
   line. Record the verdicts and the reading verbatim in the parent
   doc's Status.
2. Disposition only after step 1: healthy (`identical` + len-2
   header) — the parent closes per its step 5; delete this doc in
   that same commit (removing its UNREGISTERED entry with it) and
   keep `python3 tools/dangling_doc_refs.py --ratchet` at zero NEW.
   Raises — the reading names the locus for the parent part-3 fix;
   this doc stays until that fix lands and step 1 is re-run.

## Status (2026-12-14, a20n362 round 3) — reference half fresh-green again, per-module dump clean at this HEAD, binary half still pending fleet confirmation; doc stays

Branch `work/a20n362-gir-selfhost-worklist-part2-pa`, base `fe8309280`.
Verdict this round: partial, same shape as rounds 1-2 refreshed at this
HEAD. The in-tree apparatus landed in round 1 (`f39116fcf`) is
unchanged and its reference half is fresh-green; the binary half is
still unmeasured because no fleet-green build on master has been
reported yet, so this doc is NOT deleted. No production code was
touched, so no compiled-path gate is triggered by this round.

Regression check first: the scan fix `b4c7e0669` (landed `237042a19`)
is an ancestor of HEAD (`git merge-base --is-ancestor` verified for
both hashes). The regression lane's latest recorded Status still
reports fleet confirmation pending, not fleet green on master. The
confirmation lane's branch tip is still `237042a19`; at check time its
worktree carried an uncommitted fix-forward in `module_gen.py` and its
gb30 fleet-form build was still running (about 9.5 minutes elapsed on
the identified probe process, its log holding only the admission
lines `memslot: python3 wants 30.0 GB; ... waiting` and
`memcap: python3 -- ceiling 30.0 GB across the process tree, time limit 60.0 min`,
its output directory empty, no binary produced yet), so building
again from this tree would duplicate that sibling build. No gb30
build was run here, and no sibling/CAS binary was substituted as
proof. There are therefore no first gcc errors from this tree this
round to record verbatim: the sibling build has produced none yet.

Measured fresh on this tree today:

- Done-when command under an 8 GB memslot: `PASS: reference, add3
  matches CPython; generated lldb apparatus holds the filtered
  breakpoints`, then `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by
  design, peak 0.2 GB) — the reference half passes, the unset variable
  does not read as a binary pass.
- pydiff vs CPython for funcs/28 under an 8 GB memslot:
  `1 programs: OK 1`, peak 0.2 GB, exit 0.
- Per-module dump of `emit_calls.py` under an 8 GB memslot: exit 0,
  peak 0.7 GB, no `full_arg_pairs` refusal — the scan fix `b4c7e0669`
  still holds at this HEAD, so the remaining blocker is the fleet
  binary half, not the reference refusal locus.
- `python3 tools/dangling_doc_refs.py --ratchet`: exit 0, zero NEW
  citations.

No probe verdicts and no lldb word reading exist yet, in this doc or
the parent: the gate for building is the regression lane reporting
fleet green on master, and it still reports confirmation pending with
the sibling build in flight. Caveat unchanged: the generated
callback/batch has been compiled and text-checked, never run against
a real binary — the first binary run is the measurement.

Exact next steps unchanged (integrator, in order):

1. When the regression lane reports fleet green on master, build
   once from this tree in fleet form
   (`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build <absolute out-dir>`,
   no nested memcap), then run
   `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py`
   and require both probe verdicts `identical`/rc=0 (`add3` and
   funcs/28) and the lldb `PAIR-READ` `len=2` reading with no `RAISED`
   line. Record the verdicts and the reading verbatim in the parent
   doc's Status.
2. Disposition only after step 1: healthy (`identical` + len-2
   header) — the parent closes per its step 5; delete this doc in
   that same commit (removing its UNREGISTERED entry with it) and
   keep `python3 tools/dangling_doc_refs.py --ratchet` at zero NEW.
   Raises — the reading names the locus for the parent part-3 fix;
   this doc stays until that fix lands and step 1 is re-run.
