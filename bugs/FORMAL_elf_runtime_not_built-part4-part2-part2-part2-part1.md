# FORMAL ELF: the computed-value case runs on Linux and exits with the oracle's value (Linux x86_64 runner)

Part 1 of the replan of bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md (see its SPLIT line).
Prerequisite already on master: the table-driven harness `test_formal_elf_runtime_run.py` with both cases
(`literal`, and `computed` = `scale("hello")` where `scale(s) = mojo_strlen(s) * 2 + 1`), built by the
2026-12-13 consolidation recorded in the original doc's Status. Measured on darwin/arm64 2026-12-13:
10/10 host-independent checks pass and the execution half prints SKIP — that is NOT this part being done.

## Goal

Get a Linux x86_64 execution verdict for the computed case only: the image built from
`def scale(s): return mojo_strlen(s) * 2 + 1` / `def main(): return scale("hello")` actually runs under
the loader and exits with the value its Python twin prints (11), so a defect in argument passing,
return-value handling or the runtime call ABI cannot hide behind the literal case.

## Acceptance

- On a Linux x86_64 host, run the Done-when command below. The execution half must not print SKIP, and
  every `computed:` check must pass: the image builds, `DT_NEEDED` names the runtime library,
  `DT_RUNPATH` holds each non-libc `DT_NEEDED` file, stderr carries no shared-library load error, the
  exit status is not the loader's 127, and the exit status equals the Python twin's printed value.
- The expected value is the twin's printed output read by the test (`len(s) * 2 + 1` for `"hello"`),
  never a hardcoded 11 asserted in code and never `python3 fire.py run` (measured in the harness
  docstring: it rejects `mojo_strlen` and never carries `main`'s return in its exit code). Do not
  change the oracle to match a wrong image.
- Record in this doc's Status, in the landing commit: host (`uname -srm`), the exact command, and the
  full output tail including the final `N/N checks passed` line. A bare "passed on Linux" is not evidence.
- If any `computed:` check fails, this part is NOT done: record the failure evidence verbatim in Status
  (exit status, stderr, and `readelf -l` output on the produced image if exec is refused), commit that
  evidence, and leave the fix to part2 (exec refusal) or part3 (wrong exit value) of this replan.
- Closure, same commit as the green Linux run (per CLAUDE.md `## Bug docs`): `git rm` the original hard
  doc `bugs/hard/FORMAL_elf_runtime_not_built-part4-part2-part2-part2.md` and this part's doc, delete any
  still-open sibling contingency part of this replan that the green run made void, run
  `python3 tools/dangling_doc_refs.py --ratchet` until clean (rewrite citations to name the bug/fix, do
  not re-add the deleted path), and `python3 tools/formal_doc_index.py --write` if the original doc is
  in the formal index.

## Done when

`test_formal_elf_runtime_run.py` exits 0 on a Linux x86_64 host, its last line is `N/N checks passed`
(the landed harness counts per-check, not the original doc's stale `2/2`), the output contains no
execution-half SKIP line, and the `computed:` checks are among those counted:

    python3 tools/memslot.py --gb 8 --label formal-elf-run -- python3 test_formal_elf_runtime_run.py

On darwin the execution half prints SKIP and adds no checks (measured 10/10, 2026-12-13). That does NOT
count as the part being done. The controller must route this part to a Linux x86_64 runner; do not target
an arm64 Linux host (the arm64 exit-stub half is a separate open problem, per the original doc's Status).

## Status

- Planned 2026-12-13 by the replan of the original doc. No code changed by this replan. Darwin baseline
  (this host, replan round): the Done-when command prints `SKIP ... run it on a Linux runner` then
  `10/10 checks passed`, exit 0 — host-independent half only.
- Next step: run the Done-when command on Linux x86_64 and record the verdict as above.
