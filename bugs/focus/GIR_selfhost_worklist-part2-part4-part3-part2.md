# GIR self-host worklist part 2 part 4 part 3 part 2: measure the 28 `**`-spread shapes on the self-hosted binary

Split from `GIR_selfhost_worklist-part2-part4-part3` (hard, replanned 2026-12-13).
The decline-path fix is in `mojo/backend_gimple/emit_calls.py` and is an ancestor
of HEAD. What remains is the self-hosted verdict: every shape in
`test_gir_selfhost_worklist_part2_part4_part3.py` (6 `funcs/28` shapes plus the
decline shapes, 28 total) must print the same stdout and exit code on the
self-hosted binary as on CPython. Nothing has been measured on a binary yet.

## Goal

Get a self-hosted binary built from the current master and record per shape
`rc` and `identical` / `DIFFERENT` on it. If a shape diverges, the divergence is
the next part; this part's output is the measurement, and a fix only if the
measured divergence is the decline path already named in the parent doc.

## Blockers (check first, in this order)

1. **Colorize startup death.** On this tree a hello-world `print(1+2)` built with
   `fire.py build` dies at startup with `AttributeError: __dataclass_fields__` in
   the stdlib `colorize` toplevel, before any program code runs. The cause is
   the compiled-dataclass `__dataclass_fields__` registration defect
   (`bugs/focus/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md`), fixed by
   `fbd90085e` (landed `1c1b478ff`). Until that fix lands on this tree, every
   probe verdict is masked by the startup death and says nothing about the decline
   path. Re-run the hello-world control on the merged tree first. If it still
   dies, stop and report; do not record shape verdicts.
2. **Build admission.** The self-host build needs a 30 GB memslot reservation
   (`tools/memslot.py --gb 30 --minutes 240`). The queue can be hours deep; that is
   the queue working, not a stall. Do not shrink the reservation.

## Acceptance

- A binary `<dir>/mojo_selfhost` exists, built from the tree that carries
  `_decline_spread_dict_pair`. A sibling binary is not proof.
- `SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
  passes all three halves (reference, compiler, self-hosted probe).
- The parent doc's Status records, per shape: rc, `identical`/`DIFFERENT`, and
  the bound-vs-declined class from part1's classification.

## Done when

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py

exits 0 with all 28 probe verdicts `identical` and rc=0. The test itself costs
seconds per program; the build behind `<dir>` is the expensive part, and it
needs the 30 GB reservation, so it is not a light-worker run. A worker that
takes this part must not run the build under the 8 GB limit. If the build is
still queued at the end of its round, it records the build command, the queue
state and whatever verdicts it has, and reports PARTIAL.

## Notes

- Build with `python3 tools/selfhost_probe.py build <absolute-out-dir>`. Use an
  absolute path.
- Do not use `record_binary_shapes.py` as the classifier once part1 deletes it;
  use the classification test from part1.
- If a shape diverges on the binary, file the divergence as a new `-part3` doc
  with the shape name, the expected and actual output, and the `.ci` region for
  the first wrong operation. Do not patch `emit_calls.py` from this part unless
  the divergence is the `_kwp` capture/read in
  `_expand_sole_spread_into_fixed_slots` and the fix is confined to it.
- Unknown-parameter-names decline (`_kwnames` None) is deliberately left as the
  visible gcc arity error. No `funcs/28` shape reaches it, so it is not a part.

## Status 2026-12-13 (a20n211 lane — reference green, single build attempt red in the known fleet gcc family, nothing deleted)

Branch `work/a20n211-gir-selfhost-worklist-part2-pa`, base `15c70a22a`. No code
touched this round (Status only), so no compiled-path gate (stdlib-syntax /
test_gimple baseline) is triggered. The doc's Done-when still binds: no probe
has recorded `identical`, so this doc is NOT deleted.

Measured fresh on this tree today:

- Reference/compiler halves of the named test, `SELFHOST_OUT` unset, under an
  8 GB memslot: `PASS: reference, 6 shapes match CPython`,
  `PASS: compiler, 28 shapes match CPython` (the 6 `funcs/28` shapes plus the
  22 decline shapes), then `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by
  design) — not evidence about a binary.
- pydiff vs CPython: `python3 tools/pydiff.py
  tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` under an 8 GB
  memslot: `1 programs: OK 1`, peak 0.3 GB, exit 0.
- Blocker check first, per instructions: on master at measurement time
  (`7128b505c`) `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` is unchanged
  (no fix landed, no Status superseding it); the a20n196 lane still owns it.
  Two other gb30 builds (including the blocker owner's) were already running
  on this machine during this round.

One build attempt this round (the only one; reference was green first), with
an honest provenance note: this lane first invoked
`tools/selfhost_probe.py build --help` (the probe has no `--help`; `--help`
was taken as the out-dir), which started an unreserved dump. It was
identified by a `ps` tree walk and stopped by SIGTERM on its exact pids
(own wrapper only); no `mojo_selfhost` was produced and its output is not
gb30 evidence. Its captured output did reach gcc and showed, verbatim, the
same first error of the tracked family:

    link_inline_module.cpp:374:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope

No second attempt was made: a further gb30 build would have been a second
build this round and a third simultaneous 30 GB reservation. This is the
fleet-wide blocker in `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`; do not
re-bisect it here and never substitute a sibling/CAS binary.

Next step, unchanged: once `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` lands its
fix, build once under a gb30 memslot (no nested memcap), then require
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
to exit 0 with all 28 probe verdicts `identical` and rc=0; only then delete
this doc in the same commit and run the dangling-refs ratchet so it gains
zero new citations.

## Status 2026-12-13 (a20n238 lane, round 3 — reference green again, single gb30 build red in the known fleet families, nothing deleted)

Branch `work/a20n238-gir-selfhost-worklist-part2-pa`, base `0cb742e36`.
No code touched this round (Status only), so no compiled-path gate
(stdlib-syntax / test_gimple baseline) is triggered. The doc's Done-when
still binds: no probe has recorded `identical`, so this doc is NOT deleted.

Measured fresh on this tree today:

- Reference/compiler halves of the named test, `SELFHOST_OUT` unset, under
  an 8 GB memslot: `PASS: reference, 6 shapes match CPython`,
  `PASS: compiler, 28 shapes match CPython` (the 6 `funcs/28` shapes plus
  the 22 decline shapes), then `FAIL: SELFHOST_OUT is unset; ...` (exit 1
  by design) — not evidence about a binary. Peak 1.0 GB.
- pydiff vs CPython: `python3 tools/pydiff.py
  tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` under an 8 GB
  memslot: `1 programs: OK 1`, peak 0.2 GB, exit 0.
- Blocker check first, per instructions: on this tree
  `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` latest Status is the
  a20n221 round-2 entry (base `3a5761940`, an ancestor): locus (1) 5696
  verified fixed upstream, remaining loci named as (1) emit_nvidia `_f8_*`
  base-class resolution, (2) the `(void *)value` double conversion in
  `_declared_conversion`'s callers, (3) the link-mode inline-module cpp
  note (`__mgco_contextlib__run_word_Awaiter` not declared). No fix for
  those loci is in this tree's base `0cb742e36`; a sibling/CAS binary is
  not proof and was not substituted.

One build attempt this round (the only one; reference was green first):
`tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py
build <absolute-out-dir>` (no nested memcap). Result: `build failed`,
exit 1, peak 18.0 GB, no `mojo_selfhost` produced in the out-dir. The
first gcc errors, verbatim (temp-dir prefixes stripped):

    link_inline_module.cpp:376:18: error: '__mgco_contextlib__run_word_Awaiter' was not declared in this scope
    mojo/backend_gimple/emit_nvidia.py:110:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_init'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter___init__'?
    mojo/backend_gimple/emit_nvidia.py:452:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_finish'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter___init__'?
    mojo/backend_gimple/emit_nvidia.py:1389:10: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_note_param'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__compare'?
    mojo/backend_gimple/emit_nvidia.py:1389:97: error: unexpected RHS for assignment before ';' token
    mojo/backend_gimple/emit_nvidia.py:1456:10: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_target_ctype'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__param_type'?
    mojo/backend_gimple/emit_nvidia.py:1456:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_check_store'; did you mean 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__elem_type'?
    mojo/backend_gimple/emit_nvidia.py:1478:3: error: implicit declaration of function 'mojo_backend_gimple_emit_nvidia_NvidiaEmitter__f8_check_operation'; did you mean 'mojo_backend_gimple_emit_metal_MetalEmitter__f8_check_operation'?
    myinterpreter.py:9237:1: error: invalid types in conversion to integer
    myinterpreter.py:9288:1: error: invalid types in conversion to integer
    myinterpreter.py:11983:1: error: invalid types in conversion to integer

These are exactly the a20n221 remaining families (emit_nvidia `_f8_*`,
myinterpreter void* conversion, link_inline cpp contextlib Awaiter — now
at cpp line 376, was 374 in round 2); the 5696 / expected-expression
families do not reappear. They belong to
`CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)`; do not re-bisect them here.

Next step, unchanged: once `CODEGEN_selfhost_build_gcc_failures (deleted; fixed in 0df15425b)` lands its
fix, build once under a gb30 memslot (no nested memcap), then require
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
to exit 0 with all 28 probe verdicts `identical` and rc=0; only then delete
this doc in the same commit and run the dangling-refs ratchet so it gains
zero new citations.

## Status 2026-12-14 (a20n299 lane, round 4 — fresh gb30 build red at a new locus, nothing deleted)

Branch `work/a20n299-gir-selfhost-worklist-part2-pa`, base `756dfcf8e`.
No code touched this round (Status only), so no compiled-path gate
(stdlib-syntax / test_gimple baseline) is triggered. The doc's Done-when
still binds: no `mojo_selfhost` was produced, so no probe has recorded
`identical`, and this doc is NOT deleted.

Breakthrough check first: `879acb224` (the commit at which the self-host
build was measured green) is an ancestor of this tree's HEAD
`756dfcf8e` (`git merge-base --is-ancestor` true). The fresh build from
THIS tree is nevertheless red, at a locus that is not any family named
in round 3: the contextlib Awaiter name from rounds 2-3 does not appear
in this build's output at all (count 0).

One build attempt this round (the only one):
`tools/memslot.py --gb 30 --minutes 60 -- python3 tools/selfhost_probe.py
build <absolute-out-dir>` (no nested memcap, out-dir absolute).
Result: `build failed`, exit 1, peak 20.0 GB, no `mojo_selfhost`
produced in the out-dir. The first errors, verbatim (path prefixes
stripped):

    # ERROR: compiling imported module 'mojo.backend_gimple.emit_calls' from mojo/backend_gimple/emit_calls.py: 'full_arg_pairs' (in _lower_outer_closure_call, line 13455): a name bound to a container or pointer value (container value of C type 'MojoList *') elsewhere in this function and also to a tagged generator word here cannot also hold a value of another C type; no representation holds both; refused

The same refusal is then reported again identically, after which the
gcc stage cascades from the missing `emit_calls` module. First gcc
errors, verbatim (path prefixes stripped):

    mojo/backend_gimple/cpp_core.py:7835:12: error: implicit declaration of function 'mojo_backend_gimple_emit_funcs__effective_param_types_74ddf0' [-Wimplicit-function-declaration]
    mojo/backend_gimple/cpp_core.py:7835:10: error: assignment to 'MojoList *' from 'int' makes pointer from integer without a cast [-Wint-conversion]
    mojo/backend_gimple/emit_resolve.py:4418:10: error: implicit declaration of function 'mojo_backend_gimple_emit_exprs__target_names_9f63a2'; did you mean 'mojo_backend_gimple_emit_resolve__bare_name_target_names_9f63a2'? [-Wimplicit-function-declaration]
    mojo/backend_gimple/emit_resolve.py:4418:8: error: assignment to 'MojoSet *' from 'int' makes pointer from integer without a cast [-Wint-conversion]

Locus, read (not bisected this round): `full_arg_pairs` in
`_lower_outer_closure_call` (`mojo/backend_gimple/emit_calls.py:13453-13455`)
is bound to a list concatenation
`[(<env_struct> *, _build_outer_closure_env(gen, ci))] + arg_pairs` on
the env branch and to plain `arg_pairs` on the other branch. Between
the green `879acb224` and HEAD `756dfcf8e` the commits touching the
compiled call path include `2e6305b70` (landed as `828400795`;
`emit_calls.py` +8 lines in `_pop_spread_param`, plus changes in
`emit_funcs.py` / `emit_infra.py` / `emit_methods.py`) — causation is
NOT established here; the 13455 refusal itself is not in that commit's
`emit_calls.py` hunk. No sibling/CAS binary was substituted.

Next step: discriminate the `full_arg_pairs` type refusal at
`emit_calls.py:13455` in `_lower_outer_closure_call` (whether it is new
at HEAD vs `879acb224`, and which inference change between them binds
`arg_pairs`/`full_arg_pairs` to both `MojoList *` and a tagged
generator word), fix it on the compiled path with the stdlib-syntax +
test_gimple baseline checks that a compiled-path touch owes, then
rebuild once under a gb30 memslot (no nested memcap) and require
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
to exit 0 with all 28 probe verdicts `identical` and rc=0; only then
delete this doc in the same commit and run the dangling-refs ratchet
so it gains zero new citations.

## Status 2026-12-14 (a20n347 lane, round 5 — reference green fresh, refusal locus gone per-module, fleet gb30 confirmation still in flight on a20n320, no build duplicated, nothing deleted)

Branch `work/a20n347-gir-selfhost-worklist-part2-pa`, base `167ee76d1`
(= master at measurement time). No code touched this round (Status
only), so no compiled-path gate (stdlib-syntax / test_gimple baseline)
is triggered. The doc's Done-when still binds: no `mojo_selfhost` was
produced from this tree, so no probe has recorded `identical`, and
this doc is NOT deleted.

Regression check first: `879acb224` (green baseline) and the scan fix
`b4c7e0669` (landed `237042a19`) are both ancestors of HEAD. The
a20n304 regression lane's latest Status reports the bounded scan fix
landed, per-module refusal gone, pin/neighbours/stdlib-syntax green,
and the fleet gb30 confirmation still pending — it does not report
fleet green on master. The a20n320 confirmation branch tip is exactly
`237042a19` (no commits beyond that landing). At check time its fleet
gb30 build was live (probe process running ~21 min, out-dir empty,
log containing no error lines — only the memslot-wait and memcap
ceiling lines); a second gb30 build (a20n303) was also running.
Sibling/CAS binaries are not proof and none was substituted.

Measured fresh on this tree today:

- Reference/compiler halves of the named test, `SELFHOST_OUT` unset,
  under an 8 GB memslot: `PASS: reference, 6 shapes match CPython`,
  `PASS: compiler, 28 shapes match CPython`, then
  `FAIL: SELFHOST_OUT is unset; ...` (exit 1 by design) — not evidence
  about a binary. Peak 1.0 GB.
- pydiff vs CPython: `python3 tools/pydiff.py
  tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` under an
  8 GB memslot: `1 programs: OK 1`, peak 0.2 GB, exit 0.
- Cheap locus check at the round-4 site: per-module dump of
  `mojo/backend_gimple/emit_calls.py` under an 8 GB memslot exits 0,
  peak 0.7 GB, with no `full_arg_pairs` refusal and no `# ERROR`
  lines. The downstream gcc implicit-declaration cascade was only
  ever measured behind that refusal, so the fleet verdict is still
  owed by the in-flight confirmation build, not by this check.

No gb30 build this round: the gate for building is the regression
doc reporting fleet green on master, and it reports confirmation
pending while the a20n320 same-purpose build is already running.
Duplicating it would add a further simultaneous 30 GB reservation
answering the same question. There are therefore no first gcc errors
from this lane to record (no build was run; the in-flight build's
log had none at check time).

Next step, unchanged: once the a20n320 fleet build reports green (or
red at a new locus, whose first errors then become the next doc),
build once from this tree under a gb30 memslot (no nested memcap)
if that verdict is still owed, then require
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
to exit 0 with all 28 probe verdicts `identical` and rc=0; only then
delete this doc in the same commit and run the dangling-refs ratchet
so it gains zero new citations.
