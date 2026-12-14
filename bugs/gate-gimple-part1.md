# gate-gimple part1: make the `gimple` job green and retire the gate doc

Parent: `bugs/hard/gate-gimple.md` (its SPLIT line names this part).

## Goal

The `gimple` gate job (`tools/suite.py`'s `test('gimple', [PY, 'test_gimple.py'], ...)`, ~line 1869) has been red
since `8bc7bb14af` and is switched off with `disabled='bugs/hard/gate-gimple.md'`. Every red this doc tracked is
fixed: the ten baseline failures, the four stale pins (`b3de56e83`), and the last one,
`flagged_re_compile_is_not_lowered_as_the_bare_pattern`, which was masked by the stdlib-dylib `_colorize` startup
failure. That failure's successor defect — compiled dataclasses not answering `__dataclass_fields__` — was fixed
in a20n91 (`fbd90085e` code, `d4b552490` status, landed `1c1b478ff`): `_colorize` and `_warnings` toplevels complete
at load, and a hello-world linked against a fresh dylib loads and prints.

Close the job out:

1. Run `test_gimple.py` (the job's own argv) and record its tally. If it is red, fix the cause at source — do not
   re-disable the job and do not delete or skip a failing case. Any failure that is genuinely another bug gets its
   own doc and is named in this doc's Status.
2. When the file is green, remove the `disabled='bugs/hard/gate-gimple.md'` argument from the registration.
3. Delete `bugs/hard/gate-gimple.md` in the SAME commit. `tools/suite.py` refuses to load while a disabled test's
   doc is gone, so marker removal and doc deletion cannot be separate commits. Delete this part doc
   (`bugs/gate-gimple-part1.md`) in that commit too: a landed part's doc is deleted, and this doc cites the parent
   by path itself.
4. Fix every real citation of the doc in that commit:
   - `bugs/hard/GIR_selfhost_worklist-part2-part4-part3.md` (~line 316) cites `bugs/hard/gate-gimple.md` and says
     the colorize startup death is this doc's remainder. Name the defect instead (the compiled-dataclass
     `__dataclass_fields__` registration, fixed by `fbd90085e`/`1c1b478ff`).
   - `bugs/hard/GIR_selfhost_worklist-part2-part4-part1.md` (~line 193) and
     `bugs/CODEGEN_linked_list_reflection_and_struct_elements.md` (~line 372) cite the old `xhard/` spelling of
     this gate doc's path, which is already dangling; rewrite them to name the symptom or the fix commit at the
     same time so the citation campaign stops carrying them.
   - `tools/test_gate_doc.py` and `test_suite.py` mentions are synthetic fixtures (they fabricate a file under a
     temporary `bugs/` directory), not citations — leave them.
5. Run `python3 tools/dangling_doc_refs.py --ratchet` and make sure no file's dangling count rises because of this
   change. It is already red on master for unrelated pre-existing citations (36 files over `BASELINE`); this part
   must not add one. `--write-baseline` is not the answer here.
6. If the job's run reports `PEAK DRIFT`, refresh the registration's `MEASURED_PEAK_GB` from `build/suite.log` with
   `python3 tools/suite.py --apply-peaks build/suite.log` in the same commit.

## Acceptance

- `python3 tools/suite.py --list` shows `gimple` enabled: its line carries neither `disabled=` nor `expect=`.
- `python3 tools/suite.py gimple` reports the job `PASS`, not `DISABLED`, and the tally says 0 failed.
- `bugs/hard/gate-gimple.md` does not exist. `git grep -n 'gate-gimple\.md'` finds no real citation: only the two
  synthetic-fixture lines in `tools/test_gate_doc.py`/`test_suite.py` may remain.
- `python3 tools/dangling_doc_refs.py --ratchet` does not name any file at a count above its baseline because of
  this change. (It is red at HEAD for unrelated pre-existing citations; the two `xhard/gate-gimple.md` citations
  above were listed at the time of this filing and should be rewritten, not left.)
- `python3 tools/test_gate_ledger.py` exits 0 (the registry/doc consistency tests).

## Done when

Test: `test_gimple.py`.
Command: `python3 tools/suite.py gimple`

exits 0 and reports the job `PASS` (not `DISABLED`) with the suite's own tally at 0 failed. The job is a member of
the `check` bucket (`BUCKETS['check']`), i.e. the gate's own everyday tier, and is measured at 0.5 GB; it is long
because it is the file's whole compile/build/run corpus, which is why the runner admits it and the worker runs it
once, after the text edits. Do not run the file bare: the suite supplies the memory wrapper. For the pre-enable
measurement (the marker still present), run the job's argv under the tool instead:
`python3 tools/memslot.py --gb 8 --minutes 180 --label gate-gimple-part1 -- python3 test_gimple.py`.

## Status

Created 2026-12-13 by the replan of `bugs/hard/gate-gimple.md`. Nothing landed yet.
