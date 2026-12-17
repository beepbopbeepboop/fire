# Land: should finished branch fix-rescue-formal-elf-runtime-not-built-part4-part2-part2-4 land?

**Branch:** `work/fix-rescue-formal-elf-runtime-not-built-part4-part2-part2-4` (task `fix-rescue-formal-elf-runtime-not-built-part4-part2-part2-4`; its tip is also saved as `refs/archive/work/fix-rescue-formal-elf-runtime-not-built-part4-part2-part2-4`, so dropping it loses nothing).
**Age:** last commit 2026-12-15, first unlanded commit 2026-12-14; 18 commit(s) ahead of master, 1861 behind it; task started 2026-12-17 11:42:57
**Original work:** You are RESCUING work a dead attempt left behind: branch work/bug-x86-formal-elf-runtime-not-built-par-2 carries 18 commit(s) master does not (its worktree was /Users/mrs/net/chatgpt/claude/work-11433
**Original claims:** bug:FORMAL_elf_runtime_not_built-part4-part2-part2-part2-part2

This branch holds finished work that is not on master, and nothing is landing or continuing it. Sort it out:
decide what it is worth now, then act on the decision. Use your judgment; landing is one outcome of three.

Assess first (record the findings in Status):
- Does the branch's own test still fail on master and pass on the branch? If master already passes it, the bug
  may be fixed another way.
- Does master now solve the same problem differently or better (same files rewritten, the doc's subject gone,
  the function replaced)? Then the branch is obsolete.
- Is the change still correct and wanted against today's master, or was it written for a design that moved on?
- How stale is it, and how much of it merges cleanly?

Then do ONE of:
- **LAND**: start from master, bring in the NEWEST branch named in Status (`git merge <it>`, or cherry-pick), resolve
  conflicts keeping both sides' intent, make the result coherent, run the narrow tests that cover the files
  involved plus the branch's own tests, and commit.
- **ADAPT**: land only the part that is still right, rewritten against master, and say what you left out and why.
- **DROP**: land nothing. The reason goes in the commit message that deletes this doc.
In every case, `git rm` this doc in your commit (then `python3 tools/dangling_doc_refs.py --ratchet`). If the
original bug is still open, leave its own doc alone.

## Done when

A commit exists that records the decision: the change (LAND/ADAPT) or the reason it was dropped
(DROP), and this doc is gone.

## Status
- 2026-12-17 11:43:13: worker says nothing, not DONE, and no bug doc is left to continue it on (last commit 2026-12-15, first unlanded commit 2026-12-14; 18 commit(s) ahead of master, 1861 behind it; task started 2026-12-17 11:42:57)
  Branch: work/fix-rescue-formal-elf-runtime-not-built-part4-part2-part2-4
- 2026-12-17 (rescue worker, ADAPT decision): assessed the branch against today's
  master (f74020d29). Findings:
  * The branch's own doc chain (FORMAL_elf_runtime_not_built-part4-part2-part2-
    part2-part2 and siblings) was DISCHARGED on master by bae569f18 (2026-12-17):
    the Linux exec refusal was fixed with just the DT_RELAENT tag, and
    test_formal_elf_runtime_bind/run pass on Linux. The original bug is fixed.
  * 3 of the branch's 18 commits already landed on master via other lanes:
    82674c33c (exec-refusal pin) == 874d781f0 (byte-identical patch);
    6c82988c5 (-U Darwin-only) adapted as aa4223885/171632ddc;
    f69534cf3 (host nm classification) adapted as c344d0686 (fix landed, its
    pin test did not).
  * The branch's UNIQUE work is still correct and NOT on master: the ELF writer
    fixes (W^X separate RX/RW PT_LOADs, PT_GNU_STACK, one colon-separated
    DT_RUNPATH, DT_SYMENT, DT_HASH chain[0] incl. STN_UNDEF slot, hash table
    for every dynamic image, R_X86_64_RELATIVE .init_array relocations,
    exported symbols st_shndx=1 not SHN_ABS, .dynstr leading NUL, canonical
    sorted GOT-slot order, omit relocation tags when rela_size==0, ELF64 ABI
    table alignment) and the x86-64 startup-stub stack-alignment fix (frame
    first, sub/add rsp 8 on the ELF arm, floor read inside the frame). Master's
    formal/elf.py differs from the merge-base only by bae569f18's DT_RELAENT
    (subsumed by the branch's _dynamic_tags rewrite); master's x86_64_codegen.py
    stub region is untouched since the merge-base.
  * Decision: ADAPT. Land the branch's unique elf.py + x86_64_codegen.py fixes
    and their pin tests against master's current code; skip build_stdlib_dylib.py
    (both its changes already on master) and the branch's doc updates (doc chain
    deleted on master). This doc is deleted in the landing commit.
