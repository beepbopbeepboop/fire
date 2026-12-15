# Gate: globcompiled is red on master

**Job:** `globcompiled`. Filed by the full gate at `bec8246dbd`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py globcompiled`), then fix the cause.

## Gate ledger

- **Last known working:** `1c0c4660ce` integrate bug-land-codegen-except-as-handler-body
- **First known not working:** `f6373a6080` integrate bug-land-codegen-is-none-integer-zero-wo
- **Seen red in the full gate at:** `bec8246dbd` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-bec8246d.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-globcompiled.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Status

- 2026-12-15: the codegen cause that made the job red at `bec8246dbd`
  (the plain-int `is None` fold in `_lbt_boxed_none_compare` answering
  "not None" for an erased-pointer NULL word, `m = rx.search(s)`) is fixed on
  this branch (`work/fix-gate-globcompiled`, landed): the fold now requires
  positive plain-integer evidence and the dyn-word kind read skips a name
  whose own word record is DYN; range/enumerate index slots carry the scoped
  KIND_INT mark. Pins: `test_dict_read_source_propagation.py` Tests 25-26.
  Verified via the inline build of `glob.py` + `fnmatch.py` + `drv.py`
  (`fire.build_executable`): output identical to CPython (13 lines).
- The job stays **disabled** here because `python3 test_glob_compiled.py`
  currently aborts pre-main on this base: `fire.py build` links
  `build/libmojostdlib.arm64.dylib`, which has undefined `_mojo_dup`/`_mojo_dup2`
  (`dyld: symbol not found in flat namespace '_mojo_dup'`, rc 134). That is
  the separate `_mojo_dup` dylib-load wall owned by lane a20n503 (see
  `bugs/focus/GIR_selfhost_worklist-part2-part4.md`) and is not caused by the
  codegen fix. Re-enable this job and delete this doc once that wall is fixed
  and the job is observed green.
