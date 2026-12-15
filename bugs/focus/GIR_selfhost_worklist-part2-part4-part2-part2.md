# GIR self-host worklist part 2 part 4 part 2 part 2: the self-hosted verdict for the three literal-`*` shapes

Split from `bugs/focus/GIR_selfhost_worklist-part2-part4-part2.md` (see its SPLIT line). That doc owns
the literal-`*` expansion inside `_try_lower_call_with_dict_spreads`
(`mojo/backend_gimple/emit_calls.py:511-525`) for three `**dict` shapes whose `*` operand is a literal
list:

    add3(*[], **kwargs)                  empty list literal `*` + dict variable
    label(*["a", "-"], **{"tail": ""})   list literal `*` + dict literal
    add3(0, *[0], **{"c": 0})            positional + list literal `*` + dict literal

This part is the binary half: get the self-hosted compiler's verdict on those three shapes and, when it
is not `identical`, make the expansion take the binder arm there. The reference half (which arm the
expansion takes, and that it is not a decline) is pinned by
`test_gir_selfhost_worklist_part2_part4_part2_part1.py` and does not need a binary.

## Goal

Every one of the three shapes runs under a built `mojo_selfhost` to a `--dump-full` `.ci` identical to
the reference's (`tools/selfhost_probe.py probe` verdict `identical`, rc=0), and the doc records, per
shape, whether the binary took the binder arm or declined to the fallback. The tuple-literal sibling
`label(*("a", "-"), **{"tail": ""})` — the same success arm's other node kind (`TupleExpr`) — is
probed too; it costs one more `probe` line.

## Measured (2026-12-13, reference only; no binary available in this worktree)

- **The reference takes the binder for all three shapes** (part 1's pin): `mojo_dict_pop_*` present,
  `mojo_dict_get_*` and `mojo_args_extend_word` absent. `fire.py run` equals CPython on all three.
  Prior evidence from the parked round (2026-12-12, older tree) was the same for the reference and for
  `fire.py build` of the three shapes; the binary was never measured.
- **The parent doc's first hypothesis has lost its stated premise at HEAD.** The compiled path no
  longer stubs `isinstance(x, (A, B))` to 0: `_lower_builtin_isinstance` (`emit_calls.py:9582-9606`)
  ORs a per-alternative check for a `TupleExpr` type argument ("Previously stubbed to always-False"),
  so the `doc/BUGS-AST.md` BUG-028 text describes an older codegen. Whether that OR chain evaluates
  correctly in a self-hosted binary is still unmeasured; what is gone is the documented
  always-False stub, so do not treat the tuple-`isinstance` form as a known decline on that evidence
  alone.
- **The second hypothesis is still open, but its measured precedent is narrower than it reads.**
  `_call_has_star_spread` (`emit_calls.py:175-198`) was rewritten from an `any(... _a.op in ('*','**')
  for ...)` generator to an explicit `==` chain because the generator form mis-evaluated self-hosted.
  The remaining `_as_str(_el.op) in ('*', '**')` at `:519` is a tuple-membership test, not that
  generator form; nothing has measured it. The probe decides.
- **`fire.py build` is red on master for an unrelated, documented reason.** `fire.py build` uses the
  link-mode pipeline and currently fails compiling the stdlib dylib at
  `_mojo_cb_python3_15_argparse_*__expand_help_colorize undeclared`
  (`bugs/focus/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md`, pre-existing at its base). That
  blocks the existing test's COMPILER half, not this part: `tools/selfhost_probe.py build` goes
  through `test_selfhost.build` → `fire.build_executable` (`do_imports=True`, one translation unit),
  not the dylib. Do not chase the dylib here; do not weaken the existing test to get past it.
- **That one-translation-unit build is itself known to have failed recently, for a separate reason.**
  On 2026-12-13 at `269636925` it died at the gcc stage with 34 errors in the generated GIMPLE (see
  `bugs/focus/GIR_selfhost_worklist-part2-part2-part2.md`'s Status). HEAD's state is unmeasured. If the
  build fails, record that failure and its exact gcc errors as the blocker (it is another lane's
  bug, not this doc's arm) and report PARTIAL; do not patch the binder to work around a build break.

## Acceptance

- `test_gir_selfhost_worklist_part2_part4_part2_selfhost.py` (NEW; written by this part) exits 0 with
  `SELFHOST_OUT` set: every shape (the three list-literal shapes and the tuple-literal sibling)
  `identical`, rc=0.
- The doc's Status records the per-shape verdict AND the arm the binary took, read from the binary's
  own `.ci` markers (the table in part 1), not inferred from the verdict.
- If `mojo/backend_gimple/emit_calls.py` changes: the reference `--dump-full` for all six shapes of
  part 1 is byte-identical before vs after (the change is CPython-semantics-preserving, so any C diff
  is a finding), part 1's marker test still passes, and `python3 tools/suite.py stdlib` is left to the
  integrator/owner with its result reported, per `CLAUDE.md`.
- The by-name binding core (parent part 1, `GIR_selfhost_worklist-part2-part4-part1.md`) and the
  `_kwp` fallback (parent part 3, `GIR_selfhost_worklist-part2-part4-part3.md`) are not touched here.

## Done when

`test_gir_selfhost_worklist_part2_part4_part2_selfhost.py` (NEW; written by this part) imports
`PROGRAMS` from `test_gir_selfhost_worklist_part2_part4_part2.py` (one source of truth for the three
program texts), adds the tuple-literal sibling above, copies all four into a scratch directory, runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> <the four files>`, and requires rc=0 and verdict
`identical` for every line. It FAILS (does not skip) when `SELFHOST_OUT` is unset or
`<SELFHOST_OUT>/mojo_selfhost` is missing.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part2_selfhost.py

The self-hosted half costs seconds per program; the ~15-minute build behind `SELFHOST_OUT` is the
integrator's (`python3 tools/selfhost_probe.py build <absolute-out-dir>` under `tools/memslot.py`; an
absolute out-dir, because a relative one resolves inside the probe's temp build dir and is deleted
with it). A lane without a binary is not done: land the test, record the build as the blocker, and
report PARTIAL with this exact command.

## Notes: the measurement, then the decision

1. Build/obtain the binary, then run the named test **before touching `emit_calls.py`** and keep its
   output. `probe` leaves two artifacts per program in `<SELFHOST_OUT>/probe/`: `<name>.ci` is the
   BINARY's dump and `<name>.ref` is the reference's (the reference's `.ci` is renamed before the
   binary runs). That pair is the measurement; cite both paths in the Status.
2. Classify each binary `<name>.ci` with part 1's markers:
   - `mojo_dict_pop_*` present (and `mojo_dict_get_*` / `mojo_args_extend_word` absent): the binder
     ran. A DIFFERENT verdict is then NOT an expansion decline — record the first differing line of
     `probe -v`, and file ONE doc for that measured difference rather than patching speculation.
   - `mojo_dict_pop_*` absent with `mojo_dict_get_*` present: the binary DECLINED the literal `*` and
     fell to the `_kwp` fallback. That is this part's case; apply the patch in step 4.
   - no binary `.ci` at all and rc != 0: the binary crashed before emitting. Record rc and stderr;
     reproduce with `lldb -b -o 'settings set target.disable-aslr false' -o 'run --dump-full prog.mojo'
     -o 'bt 12' <SELFHOST_OUT>/mojo_selfhost` (the recipe in `tools/selfhost_probe.py`'s docstring)
     and file the measured crash as its own doc if it is not the expansion.
3. A non-literal `*` (`add3(*args, **kwargs)`) still declines and is correct; it is a CONTROL here,
   not a shape to fix (`bugs/focus/GIR_selfhost_worklist-part2-part1.md` owns unknown-arity `*x`).
4. If the markers say the binary DECLINED: name the decline site BEFORE patching. Add a temporary
   stderr print at each of the two decline `return None` sites (`:516-517` non-literal operand,
   `:519-520` starred element in the literal), rebuild a scratch binary, re-probe, and read which one
   fires. Then make that one test explicit — both are CPython-semantics-preserving rewrites, so patch
   only the form the print names, and only both if both fire:

   ```python
   # :516 — the operand check
   if not isinstance(_op, gimple_ctypes.ListExpr) \
           and not isinstance(_op, gimple_ctypes.TupleExpr):
       return None
   # :519 — the nested-star element check
   if isinstance(_el, gimple_ctypes.UnaryOp) \
           and (_as_str(_el.op) == '*' or _as_str(_el.op) == '**'):
       return None
   ```

   Rebuild, re-probe, repeat until all four are `identical` rc=0. If the decline persists with the
   explicit form, the print has already told you the site — investigate that one construct, do not
   broaden the patch, and do not change the binding core or the fallback in the same commit.
5. When all four are `identical` AND part 1's pin is green
   (`test_gir_selfhost_worklist_part2_part4_part2_part1.py`): the parent's remaining question is
   answered. Close `bugs/focus/GIR_selfhost_worklist-part2-part4-part2.md` in that commit (delete it,
   rewrite its citers — the SPLIT line of
   `bugs/focus/GIR_selfhost_worklist-part2-part4.md`, and
   the strings/20 tuple runtime-kinded part (closed 2026-12-14, lane a20n417,
   closing commit `a8f8df18b`) — the way that part's own closing step
   describes) and run `python3 tools/dangling_doc_refs.py --ratchet` clean.

## Status — 2026-12-14 (lane a20n246-gir-selfhost-worklist-part2-pa, branch `work/a20n246-gir-selfhost-worklist-part2-pa`, base `2843da910`): test landed; binary half still blocked on the gcc-red self-host build (PARTIAL)

This doc stays open. The Done-when test is written and landed, but no
self-hosted binary verdict has been observed, so — per the Done-when's own
rule — a lane without a binary is not done.

Landed this round (commit `96ee969fd`):
`test_gir_selfhost_worklist_part2_part4_part2_selfhost.py` (NEW), exactly as
the Done-when specifies: it imports `PROGRAMS` from
`test_gir_selfhost_worklist_part2_part4_part2.py`, adds the tuple-literal
sibling `label(*("a", "-"), **{"tail": ""})`, copies all four into a scratch
directory, runs `tools/selfhost_probe.py probe <SELFHOST_OUT> <the four
files>`, and requires rc=0 and verdict `identical` for every line (plus probe
rc=0). It FAILS (exit 1, no skip) when `SELFHOST_OUT` is unset and when
`<SELFHOST_OUT>/mojo_selfhost` is missing — both verified fresh this round,
including against a real (empty) build out-dir. No compiler source was
touched, so the Acceptance byte-identical/stdlib conditions for an
`emit_calls.py` change do not arise.

Reference half, re-measured fresh this round on all four shapes:
`fire.py run` equals CPython (stdout and rc) on each; `--dump-full` takes
the binder arm on each — `mojo_dict_pop_*` present (counts 3/1/1/1 in table
order), `mojo_dict_get_*` absent (0), `mojo_args_extend_word` absent (0).
This re-derives part 1's pin for the three list shapes and extends it to the
tuple sibling; it says nothing about the binary.

Build attempt (the one gb30 attempt this lane is owed): `python3
tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py
build <abs-out-dir>` — peak 18.5 GB, exit 1, `build failed`, no
`mojo_selfhost` produced. First gcc errors verbatim (relative loci):

    link_inline_module.cpp:376:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope
    mojo/backend_gimple/emit_nvidia.py:110:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_init'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter___init__'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_nvidia.py:452:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_finish'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter___init__'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_nvidia.py:1389:10: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_note_param'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__compare'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_nvidia.py:1389:97: error: unexpected RHS for assignment before ';' token
    myinterpreter.py:9285:1: error: invalid types in conversion to integer

These are the same remaining families recorded in
(the deleted CODEGEN self-host gcc-failures bug doc; fixed in 0df15425b)'s latest Status (lane a20n221:
the link-inline cpp `__mgco_contextlib__run_word_Awaiter` note, the
`emit_nvidia` `_f8_*` implicit declarations, and the `myinterpreter`
`(void *)` conversion) — this build is blocked by that doc, not by this
part's expansion. No sibling/CAS binary was substituted.

Not done: no shape has a binary verdict, and no per-shape arm classification
from a binary `.ci` exists. Next round, once that blocker lands: build with
the command above, then run

    SELFHOST_OUT=<abs-out-dir> python3 test_gir_selfhost_worklist_part2_part4_part2_selfhost.py

before touching `emit_calls.py`; classify each binary `.ci` in
`<abs-out-dir>/probe/` with part 1's markers and follow Notes steps 2–5 (only
patch the decline site a marker/temporary print actually names). Close this
doc and its parent only when all four lines report `identical`, rc=0.

## Status — 2026-12-14 (lane a20n315-gir-selfhost-worklist-part2-pa, round 2, branch `work/a20n315-gir-selfhost-worklist-part2-pa`, base `febf43aff`): reference half fresh-green; self-host build still regressed on master, no gb30 build attempted (PARTIAL, doc stays)

Regression check first (before any build decision): the a20n304 bisect
lane's latest Status is `3e199e994` on its own branch
`work/a20n304-codegen-selfhost-build-regressed` (not on master): its scan
fix `b4c7e0669` landed there with the per-module `full_arg_pairs`
refusal gone and pin/neighbours/stdlib-syntax green, but the fleet-form
gb30 confirmation is still pending. On this tree `b4c7e0669` is NOT an
ancestor (`git merge-base --is-ancestor` false), while the green
baseline `879acb224` and its fix `0df15425b` ARE ancestors — the build
regressed after that green and master has not regained it. Since the
regression lane does not report the build green again on master, no
gb30 build was attempted this round (a duplicate would only re-answer
the sibling logs below; sibling a20n309, `179ed55de`, took the same
decision on the same evidence).

Master-landed same-family gb30 evidence (no new build taken):
a20n299 (`8fb5eb2d0`, base `756dfcf8e`) — fresh fleet gb30 red, peak
20.0 GB, `build failed`, no `mojo_selfhost`; a20n298 (`14cf9ed7a`,
base `ca8f5f81c`) — fresh fleet gb30 red, peak 19.5 GB, 137 gcc
`error:` diagnostics. First errors verbatim (path prefixes stripped):

    # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused
    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
    mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]

Reference half, re-run fresh this round (gb8 `tools/memslot.py`,
peak 0.2 GB): `test_gir_selfhost_worklist_part2_part4_part2_part1.py`
PASS, exit 0, all 6 shapes arm-pinned and `fire.py run` == CPython —
binder counts (pop/get/extend) 3/0/0, 1/0/0, 1/0/0, 1/0/0 for the
empty-list, list-literal, positional+list-literal and tuple-literal
shapes, fallback 0/3/1 and 0/3/0 for the two decline controls. The
self-host test `test_gir_selfhost_worklist_part2_part4_part2_selfhost.py`
fails as designed with no binary: `SELFHOST_OUT` unset -> exit 1
`SELFHOST_OUT is unset`, and against an empty out-dir -> exit 1
`no self-hosted binary at .../mojo_selfhost` (no skip). No code was
touched this round, so no compiled-path stdlib-syntax/test_gimple
baseline is owed. No sibling/CAS binary was substituted.

Not done (unchanged next step): once the a20n304 scan fix lands on
master and its fleet gb30 confirmation reports green, build once with
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build
<absolute-out-dir>` (no nested memcap), then run
`SELFHOST_OUT=<abs-out-dir> python3 test_gir_selfhost_worklist_part2_part4_part2_selfhost.py`
before touching `emit_calls.py`; classify each binary `.ci` with
part 1's markers and follow Notes steps 2–5 (only patch the decline
site a marker/temporary print actually names). Delete this doc only
when all four lines report `identical`, rc=0, with the
dangling-refs ratchet at zero NEW citations.

## Status — 2026-12-14 (lane a20n369-gir-selfhost-worklist-part2-pa, round 3, branch `work/a20n369-gir-selfhost-worklist-part2-pa`, base `08487bc26` == master): reference half fresh-green; scan fix on master but fleet gb30 green still unreported, sibling confirmation build in flight, no gb30 taken (PARTIAL, doc stays)

Regression check first (before any build decision): unlike round 2,
the a20n304 scan fix `b4c7e0669` is now landed on master and IS an
ancestor of this tree (`git merge-base --is-ancestor` true, via
landing `237042a19`; green baseline `879acb224` also an ancestor).
The regression lane's master Status still ends with the fleet-form
gb30 confirmation pending — it does not report the build green again
on master — so no gb30 build was attempted this round. The a20n320
confirmation lane's branch tip is still `237042a19` (no green commit
beyond that landing), and a live fleet-form gb30 build from that lane
was observed in flight during this round (gb30 memslot wrapper,
~36 min elapsed at last check): duplicating it here would only
re-answer the same pending question and queue behind its
reservation, so none was taken. The per-module `emit_calls` dump is
already recorded clean post-fix by a20n347 (`78c2cf75e`, landed
`eca2a06f1`). No sibling/CAS binary was substituted.

First diagnostic verbatim (regression lane a20n296, base
`828400795`; this is the locus the landed scan fix addresses at the
generating scan, quoted here as the still-fleet-unconfirmed
regression's first error):

    # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused
    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]

Reference half, re-run fresh this round (gb8 `tools/memslot.py`,
peak 0.2 GB): `test_gir_selfhost_worklist_part2_part4_part2_part1.py`
PASS, exit 0, all 6 shapes arm-pinned and `fire.py run` == CPython —
binder counts (pop/get/extend) 3/0/0, 1/0/0, 1/0/0, 1/0/0 for the
empty-list, list-literal, positional+list-literal and tuple-literal
shapes, fallback 0/3/1 and 0/3/0 for the two decline controls. The
self-host test `test_gir_selfhost_worklist_part2_part4_part2_selfhost.py`
fails as designed with no binary: `SELFHOST_OUT` unset -> exit 1
`SELFHOST_OUT is unset`, and against an empty out-dir -> exit 1
`no self-hosted binary at .../mojo_selfhost` (no skip). No code was
touched this round, so no compiled-path stdlib-syntax/test_gimple
baseline is owed.

Not done (unchanged next step): once the a20n320 fleet gb30
confirmation reports green on master, build once with
`tools/memslot.py --gb 30 --minutes 60 -- tools/selfhost_probe.py build
<absolute-out-dir>` (no nested memcap), then run
`SELFHOST_OUT=<abs-out-dir> python3 test_gir_selfhost_worklist_part2_part4_part2_selfhost.py`
before touching `emit_calls.py`; classify each binary `.ci` with
part 1's markers and follow Notes steps 2–5 (only patch the decline
site a marker/temporary print actually names). Delete this doc only
when all four lines report `identical`, rc=0, with the
dangling-refs ratchet at zero NEW citations.
