# FORMAL ELF: a computed value returned through an ordinary formal function from a word-shaped helper exits with the interpreter's value (Linux runner)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2.md (see its SPLIT line).
Depends on FORMAL_elf_runtime_not_built-part4-part2-part2-part1 (the harness `test_formal_elf_runtime_run.py`
and its literal-return case, which must be landed first).

## Goal

The exit-value proof must hold for a value that is computed, not only a literal. Part1 proves
`def main(): return mojo_strlen("hello")`. This part adds a case in which the helper's result flows through
an ordinary (non-`mojo_*`) formal function and through arithmetic before reaching the return register, so a
defect in return-value handling or the runtime call ABI cannot hide behind a value that happens to be right.

## Acceptance

- `test_formal_elf_runtime_run.py` gains a second program in its table of cases, for example:

      def scale(s):
          return mojo_strlen(s) * 2 + 1

      def main():
          return scale("hello")

  (expected exit value 11, computed by the interpreter, not hardcoded).
- For that case the same checks as part1 hold: `DT_NEEDED` names the runtime library, the loader does not
  fail, and the image's exit code equals the `python3 fire.py run` exit code of the same source.
- The table-driven structure is kept: the case is one more entry, not a copied test body.
- Any defect the run exposes is fixed on the ELF path of `formal/build.py` or `formal/elf.py` in the same
  commit, with the case covering it. A defect too large for an easy part is filed under `bugs/` and this part
  is PARTIAL; the expected value is never changed to match a wrong image.

## Done when

The same test file, `test_formal_elf_runtime_run.py`, now runs two cases and exits 0 on a Linux host, with
its last line `2/2 checks passed` (or the N/N count for its full case set):

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the test prints SKIP and exits 0 with 0 checks. That does NOT count as the part being done. The
controller must route this part to a Linux runner.

## Status

- Planned 2026-12-11 by the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2.md. Nothing
  run on Linux yet; no code changed.
