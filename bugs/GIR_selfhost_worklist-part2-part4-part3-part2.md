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
   (`bugs/CODEGEN_stdlib_dylib_typing_literal_funcptr_undefined.md`), fixed by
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
  (`7128b505c`) `bugs/CODEGEN_selfhost_build_gcc_failures.md` is unchanged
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
fleet-wide blocker in `bugs/CODEGEN_selfhost_build_gcc_failures.md`; do not
re-bisect it here and never substitute a sibling/CAS binary.

Next step, unchanged: once `CODEGEN_selfhost_build_gcc_failures` lands its
fix, build once under a gb30 memslot (no nested memcap), then require
`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py`
to exit 0 with all 28 probe verdicts `identical` and rc=0; only then delete
this doc in the same commit and run the dangling-refs ratchet so it gains
zero new citations.
