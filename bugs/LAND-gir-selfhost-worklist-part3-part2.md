# LAND gir-selfhost-worklist-part3 part2: pin the reference's refusal of params/41 and retire the params/41 doc

Split from `LAND-gir-selfhost-worklist-part3` (hard). The branch `work/bug-gir-selfhost-worklist-part3`
measured that `params/41` is an honest refusal, not a self-host divergence: the reference
`python3 fire.py --dump-full` exits 1 with `cannot compile this program to a single .ci` and writes
no `.ci`. Its self-hosted half was checked out of band with two binaries. This part keeps the
reference half as a cheap test that runs on every change, and retires `bugs/GIR_selfhost_worklist-part3.md`,
whose refusal half is closed.

## Goal

The reference's refusal of `tools/pydiff_corpus/params/41_mutable_default_beside_module_global.py` is
pinned by a cheap test, and the doc whose subject it was is deleted, so the queue no longer lists a
closed refusal as open work.

## Acceptance

- `test_params41_reference_refusal.py` runs `fire.py --dump-full` on params/41 in an empty temp
  directory and asserts: exit 1, the output contains `cannot compile this program to a single .ci`
  and `companion .cpp that compile_to_gimple cannot return`, and no `.ci` file was written.
- `bugs/GIR_selfhost_worklist-part3.md` is `git rm`'d in the same commit, with the commit message
  recording the measurement that closed it (the reference and the self-hosted `--dump-full` both
  refuse with the same sentence; the self-hosted half was measured on `mojoc31` and `mojoc38`).
- `python3 tools/dangling_doc_refs.py --ratchet` passes after the delete. Any file that cited
  `bugs/GIR_selfhost_worklist-part3.md` is rewritten to name the bug, or the sentence is removed.

## Done when

`python3 test_params41_reference_refusal.py` exits 0. It takes about 1.5 s (measured 2026-12-11,
reference run only), so it fits the fast tier.

## Notes

- The self-hosted half stays a separate, out-of-band check: `test_gir_selfhost_worklist_part3.py`
  on the branch, which needs `SELFHOST_OUT` and a binary built by `tools/selfhost_probe.py build`.
  That is not a fast-tier test. The integrator should run it once, with a built binary, as part of
  the landing; it is not required for this part's Done-when. Do not register it in `tools/suite.py`.
- Do not touch `bugs/hard/GIR_selfhost_worklist.md`'s compile half (the `_mojo_dflt_` cell design);
  that remains open there.
- Part1 (`test_selfhost_probe_verdict.py`) is independent of this part and may land in either order.
