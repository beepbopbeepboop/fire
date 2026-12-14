# FORMAL ELF: fix exec refusal of the computed-case image at the segment table (Linux x86_64 runner)

Part 2 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md (see its SPLIT line).
Contingency part: it activates only on part1's recorded evidence (`...-part2-part2-part2-part1.md`) that
the Linux loader/kernel refuses the computed-case image at exec (exec failure, loader load error on
stderr, or exit 127), not on a run that reaches `main` and exits with a wrong value (that is part3).

## Goal

If the Linux x86_64 run of `test_formal_elf_runtime_run.py` is refused before `main` executes, find the
segment-table defect from `readelf -l` on the produced image and fix it on the ELF path, so the computed
case (`scale("hello") = mojo_strlen("hello") * 2 + 1`) loads, runs, and exits with its Python twin's
printed value (11).

## Acceptance

- Start only from part1's recorded failure evidence in its Status (command, host, exit status, stderr,
  `readelf -l` output). Re-run the Done-when command on Linux x86_64 and reproduce the refusal before
  changing code; paste the reproduced `readelf -l` segment table into this doc's Status.
- Localize to the segment layout first: `formal/elf.py::_layout` / `_assemble` (PT_LOAD congruence,
  headers mapped, page-aligned globals) is the first suspect for an exec refusal; touch
  `formal/build.py` only if the evidence implicates its runpath/linking threading. Do not start in
  codegen — a kernel/loader refusal is a property of the produced FILE's program headers.
- Fix at that locus in the same commit, with a host-independent regression pin where the defect is a
  file property (in `test_formal_elf_runtime_run.py` or `test_formal_elf_needed_roundtrip.py`, next to
  the existing ELF pins — e.g. a segment-table assertion read back with `formal/elf.py`), so the defect
  is caught on darwin too and not only on the Linux runner.
- The expected value stays the Python twin's printed output. Never change the oracle, the `CASES` table
  shape, or an expected value to match a wrong/refused image.
- If part1's Linux run passes clean, this part is void: do not invent a fix. The worker landing part1's
  green verdict deletes this doc in that same commit (with the ratchet below) instead of working it.
- Closure, same commit as the green Linux run (per CLAUDE.md `## Bug docs`): `git rm` the original hard
  doc `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, this part's doc, and any
  still-open sibling contingency part of this replan that the green run made void; run
  `python3 tools/dangling_doc_refs.py --ratchet` until clean (rewrite citations to name the bug/fix, do
  not re-add deleted paths); `python3 tools/formal_doc_index.py --write` if the original doc is indexed.

## Done when

`test_formal_elf_runtime_run.py` exits 0 on a Linux x86_64 host, its last line is `N/N checks passed`,
the output contains no execution-half SKIP line, and the previously refusing `computed:` checks pass:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the execution half prints SKIP (measured 10/10 host-independent checks, 2026-12-13). That does
NOT count as the part being done, even with a new host-independent pin green. The controller must route
this part to a Linux x86_64 runner; do not target an arm64 Linux host.

## Status

- Planned 2026-12-13 by the replan of the original doc. No code changed by this replan; no Linux refusal
  has been observed yet — part1's verdict decides whether this part activates or is deleted as void.
- Next step: take part1's recorded evidence; if it shows exec refusal, reproduce and fix as above.
