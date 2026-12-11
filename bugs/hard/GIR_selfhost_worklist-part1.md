SPLIT: GIR_selfhost_worklist-part1-part1, GIR_selfhost_worklist-part1-part2

# GIR self-host worklist part 1: containers/34 segfaults the self-hosted compiler

Split from `GIR_selfhost_worklist` (hard). Its open crash: `containers/34` segfaults in the
self-hosted binary with `mojo_set_sorted(NULL)` reached from a typed `except`.

## Goal

Make `tools/pydiff_corpus/containers/34_list_copy_independent.py` compile and run under the
self-hosted compiler with the same stdout and exit code as CPython, by removing the NULL
`mojo_set_sorted` call that the typed-except path emits.

## Acceptance

- The self-hosted binary, run on `containers/34_list_copy_independent.py`, exits 0 and prints
  what CPython prints (no SIGSEGV, no `mojo_set_sorted` NULL dereference).
- The worklist's earlier "descendant-list fix" is re-traced on the current binary; the doc
  records where the NULL comes from (which dict/list slot is unset) rather than assuming it.

## Done when

New test `test_gir_selfhost_worklist_part1.py` (added by this part). It runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/containers/34_list_copy_independent.py`
against the binary that `tools/selfhost_probe.py build` produces in `SELFHOST_OUT`, and asserts the
verdict is OK. Run it under `python3 tools/memcap.py --limit-gb 8 -- ...`. The test skips
nothing silently: if `SELFHOST_OUT` is unset it fails with a message saying which env var to set.

## Notes

- Re-trace first with lldb (the probe's documented recipe, ASLR left ON). Do not trust the
  earlier trace: the worklist says it still crashes on mojoc31 after the source fix.
- The fix belongs in the generator path that lowers typed `except`; do not special-case the
  test program.
- Source of truth for the worklist line: `bugs/hard/GIR_selfhost_worklist.md` (SPLIT line names
  this part).
