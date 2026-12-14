# FORMAL ELF: fix a wrong exit value from the computed-case image in return handling (Linux x86_64 runner)

Part 3 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md (see its SPLIT line).
Contingency part: it activates only on part1's recorded evidence (`...-part2-part2-part2-part1.md`) that
the Linux run executes the computed-case image but it exits with the wrong value (exit status differs
from the Python twin's printed 11), not on an exec/loader refusal before `main` (that is part2).

## Goal

If the computed-case image runs on Linux x86_64 but exits with a value other than its Python twin's
printed output, trace the value through the ordinary-function call (`scale`), the `* 2 + 1` arithmetic
and the startup stub's exit tail, and fix the defect so the image exits with the oracle's value (11) —
a defect in return-value handling or the runtime call ABI must not hide behind the literal case.

## Acceptance

- Start only from part1's recorded failure evidence in its Status (command, host, exit status, stderr).
  Re-run the Done-when command on Linux x86_64 and reproduce the wrong exit before changing code;
  record in this doc's Status: actual exit status vs the twin's printed value, and which `computed:`
  check failed.
- Localize in this order, by evidence not by guess: (1) startup-stub exit tail — decode it against the
  convention `test_formal_elf_exit_status.py` pins (return register parked across the flush, status
  register, `exit_group` syscall 231, no `ret`); (2) the `mojo_strlen` call ABI / GOT binding in
  `formal/build.py` and `formal/elf.py`; (3) `scale`'s argument/return handling and arithmetic in the
  x86_64 codegen path (`formal/x86_64_codegen.py`). Fix only at the locus the evidence implicates.
- Fix in the same commit, with a regression pin next to the existing tests for that locus
  (`test_formal_elf_runtime_run.py` for the linked-image tail, `test_formal_elf_exit_status.py` for the
  stub chain, `test_formal_elf_needed_roundtrip.py` for file properties) — host-independent where the
  defect is decodable from the produced code/file, so it is caught on darwin too.
- The expected value stays the Python twin's printed output (`len(s) * 2 + 1` for `"hello"`, computed by
  running the twin, never hardcoded). Never change the oracle, the `CASES` table shape, or an expected
  value to match a wrong image; never special-case the input string.
- If part1's (or part2's) Linux run passes clean, this part is void: do not invent a fix. The worker
  landing that green verdict deletes this doc in the same commit (with the ratchet below) instead of
  working it.
- Closure, same commit as the green Linux run (per CLAUDE.md `## Bug docs`): `git rm` the original hard
  doc `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md`, this part's doc, and any
  still-open sibling contingency part of this replan that the green run made void; run
  `python3 tools/dangling_doc_refs.py --ratchet` until clean (rewrite citations to name the bug/fix, do
  not re-add deleted paths); `python3 tools/formal_doc_index.py --write` if the original doc is indexed.

## Done when

`test_formal_elf_runtime_run.py` exits 0 on a Linux x86_64 host, its last line is `N/N checks passed`,
the output contains no execution-half SKIP line, and the previously failing `computed:` exit-value
check passes against the twin's printed value:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the execution half prints SKIP (measured 10/10 host-independent checks, 2026-12-13). That does
NOT count as the part being done, even with a new host-independent pin green. The controller must route
this part to a Linux x86_64 runner; do not target an arm64 Linux host (the arm64 exit-stub half is a
separate open problem).

## Status

- Planned 2026-12-13 by the replan of the original doc. No code changed by this replan; no wrong exit
  has been observed yet — part1's verdict decides whether this part activates or is deleted as void.
- Next step: take part1's recorded evidence; if it shows a wrong exit value, reproduce and fix as above.
