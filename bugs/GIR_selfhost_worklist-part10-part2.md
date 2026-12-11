# GIR self-host worklist part 10 part 2: `compiler_source_dir('<bootstrap>')` answers the CWD

Split from `GIR_selfhost_worklist-part10` (hard). This is the root of the cwd dependence the parent
names: in the self-hosted binary `__file__` is the `<bootstrap>` placeholder, and
`module_loader.compiler_source_dir` then returns `dirname(abspath('<bootstrap>'))`, which is the
process CWD whenever `MOJO_HOME` is unset. `gimple_codegen._SELFHOST_DIR` is built from it
(`gimple_codegen.py:444-449`), and every reader of that global (`module_gen.py` seeders,
`emit_infra.py:2153-2217`, `methods_shared.py`, `funcs_shared.py`) then treats the program's
directory as the compiler's source. This part changes the one function that decides the answer.

## Goal

`module_loader.compiler_source_dir('<bootstrap>')`, with `MOJO_HOME` unset, never returns the process
CWD. It returns the compiler source directory recorded at build time, or raises if none was recorded.

## Decisions (made here, not deferred)

- **Source of truth.** `module_loader.py` gets one module-level constant, `BUILD_SOURCE_DIR`, which is
  empty under CPython (where `__file__` is real and the existing `dirname(abspath(module_file))` path is
  correct). The self-hosted build writes it with the real compiler source directory, the same value
  `gimple_codegen.py:7684` (`gen._selfhost_src_dir`) already resolves at build time.
- **Order.** `MOJO_HOME` (unchanged) > `BUILD_SOURCE_DIR` > raise `RuntimeError`. The CWD answer is
  removed entirely, not demoted to a last resort.
- **Raise, don't guess.** A binary that has neither `MOJO_HOME` nor a baked directory is a binary built
  wrong; a loud failure is the production behaviour, a silent CWD answer is the bug.
- **Baking and the raise land in the same commit.** If baking cannot be done in this round, do NOT land
  the raise: the binary would then refuse to start without `MOJO_HOME`. Land nothing and file the
  baking gap as the next step in this doc's Status.

## Acceptance

- With `MOJO_HOME` unset and the CWD holding a `gimple_codegen.py`,
  `compiler_source_dir('<bootstrap>')` does not return that CWD (it returns `BUILD_SOURCE_DIR`, or
  raises when it is empty).
- `compiler_source_dir(<real file path>)` returns that file's directory exactly as before, under
  CPython.
- `MOJO_HOME`, when set, still wins.

## Done when

`python3 test_gir_selfhost_worklist_part10_part2.py` prints `PASS: part 10 part 2` and exits 0.
The test (`test_gir_selfhost_worklist_part10_part2.py`, added by this part) is pure Python, needs no
binary, and runs in well under a second. It FAILS on the current tree: `compiler_source_dir('<bootstrap>')`
answered the CWD (measured 2026-12-11).

## Notes

- Edit `module_loader.py:30-50` (`compiler_source_dir` and its docstring) and add `BUILD_SOURCE_DIR`
  beside `HERE`. Find where the self-host build emits module-level constants for `module_loader`, and
  write `BUILD_SOURCE_DIR` there; do not add a second mechanism.
- Once this lands, `emit_infra.py`'s `_cand`/`_is_py_sibling` and the `module_gen.py` seeders are correct
  without edits, because they read `_SELFHOST_DIR`, which now carries the real directory. Verify that by
  reading, not by editing.
- The binary-level confirmation (the ten-run harness `test_gir_selfhost_worklist_part10.py`, and the lldb
  backtrace) is NOT part of this part: it needs a built `mojo_selfhost` and belongs to the integrator. It
  stays in the parent doc.
- Byte-identical `--dump-full` output before/after on one succeeding program is the behaviour check for
  the integrator, since nothing here should change a compile that already works from the repo root.
- Follow `CLAUDE.md`: no `git checkout`/`restore` on paths; no `git stash`.
