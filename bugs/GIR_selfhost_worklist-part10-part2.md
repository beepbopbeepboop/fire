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

## Status

### 2026-12-11 — planning round (no code landed; the baking mechanism does not exist yet)

**Measured current state.** `python3 tools/memslot.py --gb 8 --label x -- python3 test_gir_selfhost_worklist_part10_part2.py`
prints `FAIL: compiler_source_dir(<bootstrap>) answered the CWD .../.tmp/part10_part2_*` and exits 1. The
function is still `module_loader.py:30-45` as the Notes describe.

**Why nothing was landed.** The Decisions section makes baking and the raise one commit, and says to land
nothing if baking cannot be done. Baking cannot be done yet, because no build-time mechanism writes a source
directory into a compiled module:
- `_lower_IdentExpr` (`mojo/backend_gimple/emit_exprs.py:1796-1797`, mirrored by
  `mojo/middle/resolve_shared.py:388-395`) lowers every `__file__` to the interned literal `"<bootstrap>"`,
  regardless of the file being compiled.
- `version.py`'s `RELEASE` is a hand-edited constant, not a build-stamped one; it is not a precedent.
- The only build-time directory value is `gen._selfhost_src_dir`, set at `gimple_codegen.py:7744` from the
  real `filename` (`_sh_dir`). Nothing writes it into the emitted module.

**Decision needed (recommendation given).** Where the baked value is injected:
- (A, recommended) **Source-text substitution in the compile driver**, the way `monomorphize.py:876`
  `monomorphize_source` already rewrites source text before parsing. When `compile_to_gimple`
  (`gimple_codegen.py:8447`) is handed `filename` = `<compiler source dir>/module_loader.py`, replace the
  single line `BUILD_SOURCE_DIR = ''` with `BUILD_SOURCE_DIR = '<abs dir>'`. Assert exactly one match and fail
  loudly otherwise, so a reformatted line cannot silently bake nothing.
- (B) Codegen-side: make `_lower_IdentExpr`/global-init lowering emit the directory for that one global. This
  touches every module's lowering and a shared AST-to-GIMPLE path; not recommended.
- Cache: the substituted text is what gets hashed for the CAS key, so the baked dir enters the key. Verify
  this by reading `cas.py`'s key construction before relying on it (not yet checked).

**Implementation plan (once A is chosen).**
1. `module_loader.py`: add `BUILD_SOURCE_DIR = ''` beside `HERE` (line ~33), with a comment that the
   self-host build rewrites it. Change `compiler_source_dir` to: under CPython (`module_file != '<bootstrap>'`)
   keep `dirname(abspath(module_file))`; for `<bootstrap>`, `MOJO_HOME` if set, else `BUILD_SOURCE_DIR` if
   non-empty, else `raise RuntimeError`. Drop the CWD fall-through entirely.
2. Substitution helper (one function, next to `compile_to_gimple`'s filename handling in
   `gimple_codegen.py`), applied only when the filename is the compiler's own `module_loader.py`. No second
   mechanism.
3. Land 1 and 2 in the same commit. Then the existing `test_gir_selfhost_worklist_part10_part2.py` passes
   (CWD case) and the raise is safe.
4. Add a pure-Python test next to the existing one: the substitution helper replaces the placeholder exactly
   once, and raises when the placeholder is absent. Also assert that a `MOJO_HOME` value still wins.
5. Integrator checks (not agent work): the part10 ten-run harness, and `--dump-full` byte-identity on one
   succeeding program from the repo root.

**Open questions for the next round.** Confirm the self-host build compiles `module_loader.py` with its real
path as `filename` (the substitution depends on it); confirm the CAS key covers the substituted text.
