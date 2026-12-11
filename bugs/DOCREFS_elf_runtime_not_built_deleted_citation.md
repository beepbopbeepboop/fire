# doc-refs ratchet red on master: FORMAL_elf_runtime_not_built-part4-part1-part3 cites a deleted doc

**Found:** 2026-12-11, while landing a DROP (the rescued `bootstrap-test-expressions` land doc).
**Command:** `python3 tools/dangling_doc_refs.py --ratchet` (exit 1, on the unmodified master state).
**Output:**

    ratchet: 1 file(s) cite MORE deleted docs than tools/dangling_refs_baseline.py allows:
      bugs/FORMAL_elf_runtime_not_built-part4-part1-part3.md: 1 (baseline 0) — FORMAL_elf_exe_deps_dropped_without_externs.md

**Cause:** line 100 of `bugs/FORMAL_elf_runtime_not_built-part4-part1-part3.md` says the no-externs
deps-dropped case is `bugs/FORMAL_elf_exe_deps_dropped_without_externs.md`. That doc no longer exists,
and the baseline for this file is 0, so the ratchet flags it.

**Expected:** the ratchet is green. The sentence should name the BUG (its symptom or the fixing commit)
rather than the deleted path, per the tool's own advice. Alternatively, if the no-externs case is still
open, file it as its own doc and cite that.

**Next step:** find the commit that deleted `FORMAL_elf_exe_deps_dropped_without_externs.md`
(`git log --oneline --diff-filter=D -- 'bugs/FORMAL_elf_exe_deps_dropped*'`), rewrite
line 100 to name that bug or commit, then run `python3 tools/dangling_doc_refs.py --ratchet` and expect exit 0.
This is a one-line doc edit in the FORMAL lane, which was not claimed by this worker, so it was not edited here.
