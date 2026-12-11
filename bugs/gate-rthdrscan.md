# Gate: rthdrscan is red on master

**Job:** `rthdrscan`. Filed by the full gate at `688759c0fc`.
**Two states:** this doc exists = the job is red and this is the work. Delete it when the job is green on master.

Reproduce on master (`python3 tools/suite.py rthdrscan`), then fix the cause.

## Gate ledger

- **Last known working:** `6239255672` integrate bug-land-type-string-ratchet-2-2
- **First known not working:** `9f94e7ad95` integrate bug-codegen-keyerror-args-carry-quoted-t
- **Seen red in the full gate at:** `688759c0fc` (log `/Users/mrs/net/chatgpt/claude/work-verify/verify-688759c0.log`)
- **Skipped:** the job's registration in `tools/suite.py` carries `disabled='bugs/gate-rthdrscan.md'`, so the gate spends no time on it. To fix it: remove the `disabled=` argument, make the job pass, and delete this doc in the same commit.

## Same drift, outside this job (measured 2026-12-11 at `ef23434fa`)

`formal-runtime-link` (`python3 test_formal_runtime_link.py`) is red for the
same census drift — 225 passed, 8 failed — and is NOT disabled, so the fix
above has to cover it too:

- `test_runtime_header_scan.py` reports 77 passed / 25 failed: the prose
  figures are stale (`runtime_abi()` now says total 1187 / word 578 /
  export_gap 82, quoted 1174 / 575 / 79; `fire_runtime.h` 1067 vs 1054;
  `fire_runtime.c` 1239 vs 1224 KB). `--fix` rewrites those places and
  `FORMAL.md` §6 phase 2's **word** row (575 -> 578).
- §6 phase 2's `exported`/`reachable` rows are deliberately NOT written by
  `--fix` (they need a built dylib), so update them by hand from
  `formal-runtime-link`'s `report` lines: 496 -> **499** exported,
  426 -> **428** reachable, per arch.
- `test_formal_runtime_link.py`'s `expected_extra` gained one name that is
  not classified yet: **`mojo_open_w`**, the data symbol of the variadic
  open() callable (`e893f2c1f`), the same class as `mojo_csv_reader_w`
  (a variable in `fire_runtime.h` a function scanner cannot see). Add it
  beside `mojo_csv_reader_w` before the export-set check can pass.

The `word` row and §2.2's copy are the only figures `--fix` moves; nothing
does the other two rows or the class list, which is how they drifted a day
after the 2026-12-10 census repair (`cd8265f2c`).
