# GIR self-host worklist part 10 part 1: `_selfhost_load_gimplegen_class` reads the CWD

Split from `GIR_selfhost_worklist-part10` (hard). The self-hosted `mojoc` depends on its cwd, and
one of the places that decides it is `gimple_codegen._selfhost_load_gimplegen_class`, which looks
for `gimple_codegen.py` in `(_src_dir, _SELFHOST_DIR, '.', '..')`. The two relative entries are
the process CWD and its parent: a directory that happens to hold a `gimple_codegen.py` gets parsed
as the compiler's GimpleGen source. This part removes those two entries. It does not touch the
other cwd readers (`part2` and the unplanned rest stay with the parent).

## Goal

`_selfhost_load_gimplegen_class` consults only the source directory the caller resolved
(`_src_dir`) and the compiler's own directory (`_SELFHOST_DIR`). Its CWD and parent-of-CWD
candidates are deleted, not reordered.

## Acceptance

- With `_src_dir=None`, `_SELFHOST_DIR` pointing at a directory with no `gimple_codegen.py`, and the
  process CWD (or its parent) holding a copy of `gimple_codegen.py`, the function returns `None`.
- Behaviour is unchanged for every caller that passes a real `_src_dir` or runs from the repo root:
  under CPython `_SELFHOST_DIR` is already the repo directory, so the removed entries were never the
  ones that answered.

## Done when

`python3 test_gir_selfhost_worklist_part10_part1.py` prints `PASS: part 10 part 1` and exits 0.
The test (`test_gir_selfhost_worklist_part10_part1.py`, added by this part) runs in a few seconds, needs no
binary, and is pure Python. It FAILS on the current tree with both `'.'` and `'..'` reported as
"loaded from the CWD-relative decoy" (measured 2026-12-11).

## Notes

- Edit `gimple_codegen.py` only at the `for _cand_dir in (...)` loop and its docstring
  (`gimple_codegen.py:7064-7086`). Do not change `_SELFHOST_DIR` itself: that is `part2`'s
  territory.
- The `_sh_sibling` check at `gimple_codegen.py:7731-7732` (bare `os.path.isfile('fire_compiler.py')`
  when `filename` has no directory) is the same class of bug but is NOT this part; it is not
  reachable from the harness program (`part10_prog.mojo` is not in the basename allowlist), and it
  is tested only through a full compile. It stays with the parent doc.
- Follow `CLAUDE.md`: no `git checkout`/`restore` on paths; no `git stash`.
