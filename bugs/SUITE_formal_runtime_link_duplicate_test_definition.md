# SUITE: `test_formal_runtime_link.py` defines `test_optional_unit_word_call_links_and_runs` twice; the first definition is dead

Found 2026-12-10 while landing the FORMAL ELF pa-7 LAND doc (the branch
`work/bug-land-formal-elf-runtime-not-built-pa-7`, tip `fa50733dc`, filed this;
that filing lands here, re-measured against master `04a551cf7`). The ELF work
does not touch this file: `test_formal_runtime_link.py` is byte-identical
between that branch and master.

## What I ran

    python3 tools/memslot.py --gb 8 --label pa3-resume-runtime-link -- python3 test_formal_runtime_link.py

on master `04a551cf7` (macOS arm64 host): **210 passed, 20 failed, 230 checks**
— the same totals measured on master `d00112f39` when the pa-7 branch filed
this. No failure is in the ELF section
(`test_elf_runtime_library_offered_in_the_host_container`, re-measured today
at 12/12 under memslot, label `pa3-resume-elfsection`).

## What I saw

`test_formal_runtime_link.py` has the same function name at two places:

    218: def test_optional_unit_word_call_links_and_runs():   <- never runs
    1122: def test_optional_unit_word_call_links_and_runs():   <- runs, twice
    1266:     test_optional_unit_word_call_links_and_runs()        # main(), 1st call
    1276:     test_optional_unit_word_call_links_and_runs()        # main(), 2nd call

Python binds the name at import, so both `main()` calls run the SECOND (line
1122) body; the first (line 218), whose docstring says it is the "19c"
word-shaped sqlite case (and which alone uses the `SQLITE_CALL` constant at
line 209), is shadowed and never executes. The visible signature of the bug is
that its two failing checks are reported twice in one run today
(`sqlite + box call is refused` and `box message names the box-shaped entry
point` each appear twice in the log). An AST count of the file's top-level
definitions confirms exactly one duplicated name, defined at 218 and 1122.

## Expected

One definition, called once, or two distinctly named tests both called once.
The two bodies cover almost the same ground, so nothing asserts both
intentions as written: the line-218 body checks, per architecture, that core
+ sqlite3 unit link, that the second library is the sqlite3 unit, and that the
call runs with exit 7 (3 checks/architecture); the line-1122 body checks the
same three (worded differently) plus an `otool -L` naming check, and adds the
sqlite-box refusal pair (4 checks/architecture + 2 = 10 per call). Either the
line-218 body is intended (it carries the docstring) or it is a leftover from
a merge and line 1122 — the broader body, and the only one that runs — is the
replacement.

## Next step

Decide which body is intended (compare with the 19c/optional-unit history in
`bugs/FORMAL_runtime_link_suite_red_on_head.md` and the sqlite optional-unit
work), delete the other, and make `main()` call it once. Removing the
duplicated call takes the file from 230 to **220** checks and removes one
duplicate pair of failures from the job's red count (20 → 18 on today's
measurement, since those two checks currently fail); whoever lands this must
update the 230/20 figures in
`bugs/FORMAL_runtime_link_suite_red_on_head.md` in the same commit, as that
doc's census re-measurement owns this file's totals. Pre-existing: the
duplicate is present at the pa-2 branch's merge base `dfe89266e`, on master
`d00112f39`, and on master `04a551cf7`, so it was not introduced by the ELF
work; it is filed rather than fixed here because which body is intended is a
decision for that census owner, and the fix changes the check count that
doc's figures describe.
