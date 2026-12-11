# LAND gir-selfhost-worklist-part3 part1: the self-host probe must call a matching refusal `refused`, not DIFFERENT

Split from `LAND-gir-selfhost-worklist-part3` (hard). The branch `work/bug-gir-selfhost-worklist-part3`
found that `params/41` is not a self-host divergence: the reference and the self-hosted
`--dump-full` both refuse it with the same sentence and exit 1. The part of that branch that is
still right is the probe change that stops `tools/selfhost_probe.py` from filing such an agreement
as DIFFERENT. This part lands that change, adapted to master.

## Goal

`tools/selfhost_probe.py` gains a `REFUSAL` constant and a pure `classify(...)` function that returns
`identical`, `refused`, or `DIFFERENT`. `probe()` uses `classify` for its verdict, and a probe in which
both sides refuse the same way counts as agreement.

## Source

- The branch's probe change: `git diff master work/bug-gir-selfhost-worklist-part3 -- tools/selfhost_probe.py`
  (commit `cc0e1d791` and its parent `5b762240a`). Master's `tools/selfhost_probe.py` has not moved
  since `ddcc3b9c2`, so the diff should apply cleanly; re-read it before applying.
- The branch's verdict test, which is new on the branch and not on master:
  `git show work/bug-gir-selfhost-worklist-part3:test_selfhost_probe_verdict.py`.
  Copy it to the repo root as `test_selfhost_probe_verdict.py`.
- Do NOT carry over the branch's `bugs/hard/GIR_selfhost_worklist.md` edit or its deletion of the
  params/41 refusal-half doc (the GIR self-host worklist part3 doc). Those belong to part2 and to the original worklist doc.

## Acceptance

- `classify(1, REFUSAL-bearing out, False, 1, REFUSAL-bearing out, False, [])` returns `refused`.
- A run where the self-hosted side prints `BACKTRACE signal=` is never `refused`, even with exit 1.
- Any side that wrote a `.ci` is never `refused`.
- Identical output with both exits 0 is still `identical`; anything else is `DIFFERENT`.
- `probe()` no longer hard-codes `identical if not diff and rc == 0`.

## Done when

`python3 test_selfhost_probe_verdict.py` exits 0. This is pure Python; it needs no self-hosted binary
and no memslot wrapper.

## Notes

- The branch test's cases are the shapes of real runs recorded from `params/41`. If master's
  refusal sentence has drifted from `cannot compile this program to a single .ci`, update the test
  to match the message `fire.py` actually prints, and say so in the commit.
- Delete nothing in this part except what it supersedes; the original `LAND` doc is deleted only by
  the controller's decision commit, not here.
