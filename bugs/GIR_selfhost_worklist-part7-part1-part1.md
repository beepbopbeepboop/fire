# GIR self-host worklist part 7 part 1 part 1: prove the padding-loop LOOKUP-view fix in the self-hosted binary

Split from `bugs/hard/GIR_selfhost_worklist-part7-part1.md`. The source half of that doc has landed:
`mojo/backend_gimple/emit_stmts.py` `_gen_stmt_ExprStmt` now reads the by-name padding loop's LOOKUP
name as `ggc._ggc_as_str(_kwn_names[_pos])` (line ~7698), the same view as the `kwarg_dict` keys and
the value twin's `emit_calls.py:16099`. It was `_as_str(...)`. The reference side is already correct
(`tools/pydiff.py` on funcs/41 prints `1 programs: OK 1`), so what is still open is the self-hosted
binary's verdict for the two probed programs.

## Goal

Show, against a self-hosted binary built from the current tree, that a statement-level keyword bound to
a DECLARED parameter is observed by the self-hosted `.ci` the same way the reference observes it:
funcs/41 (by-name padding into declared slots) and funcs/26 (`**kwargs` dict packing) both `identical`.

## Acceptance

- The self-hosted `.ci` for `tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` is
  `identical` to the reference's. The reference output is `1 20 30`, `1 20 30`, `1 10 100`,
  `1 20 100`, `1 10 7`, so the self-hosted run must print the same five lines (in particular
  `show(1, b=20)` prints `1 20 100`, not `1 10 100`).
- The self-hosted `.ci` for funcs/26 stays `identical` (the landed 254d330b8 `**kwargs` normalisation
  must not regress).
- If funcs/41 is NOT identical with the landed fix, this part is not done: record the measured
  `.ci` diff in this doc and the lookup shape that still misses, and leave the doc open.

## Done when

With a built self-hosted binary in `<dir>`:

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py

prints `identical` for both funcs/26 and funcs/41 and exits 0. It exits non-zero when `SELFHOST_OUT` is
unset (as it does today), so it cannot pass by skipping.

Caveat, stated plainly: the probe itself is cheap, but the binary it needs is not. Building it is the
one heavy step and it belongs to the integrator, not to a light worker:

    python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>   # ~15 min, ~10 GB
    SELFHOST_OUT=<dir> python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part7.py

The part is proven only when that probe run is green. Until a binary exists, a light worker can only
land the reference half, which already passes.

## Notes

- Do not change the landed `_ggc_as_str` line to make the probe pass. If the probe shows a mismatch,
  the cause is in the lookup or key shape, and that is the finding to record.
- On a green probe, delete this doc with `git rm` in the same commit, and run
  `python3 tools/dangling_doc_refs.py --ratchet`. The original `bugs/hard/GIR_selfhost_worklist-part7-part1.md`
  keeps its SPLIT line and is not deleted by this part.
- The default-name `_as_str` sites (`emit_stmts.py` ~7679 and ~7709) are NOT part of this part; they are
  `GIR_selfhost_worklist-part7-part1-part2`.
