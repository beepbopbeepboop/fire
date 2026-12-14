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
