# GATE run-budget part23-part9: convert the six claimed-lane files (blocked until their lanes land)

Part of `GATE_run_wall_budget_still_load_reachable-part23` (hard, replanned 2026-12-11).
Depends on nothing, but this part CANNOT START until the claims below are released.

## Claim keys (the controller holds the part until they are free)

Enqueue this part with `--claim` for each of these, so `control.py refill` does not start it while a lane holds the file:

- `gate:formal-os` — `test_formal_os.py` (7 sites)
- `gate:formal-optional` — `test_formal_optional.py` (3 sites)
- `gate:formal-time` — `test_formal_time.py` (3 sites)
- `gate:formal-receiver-position` — `test_formal_receiver_position.py` (2 sites)
- `gate:gimplegenerators` — `test_gimple_generator_runner.py` (16 sites)
- `gate:pydiff-ratchet` — `tools/pydiff.py` (2 sites)

Check `python3 /Users/mrs/net/chatgpt/claude/mojo-reference/tools/control.py claims` before starting; if any of these keys is still held, stop.

## Goal

Convert the run sites in those six files to `exec_budget.run_captured(...)` (or `run_program`
for a pydiff corpus run), keeping each `CompletedProcess` return so no assertion changes.
Compile and link budgets keep their wall budget.

## Acceptance

- `python3 exec_budget.py --check test_formal_os.py test_formal_optional.py test_formal_time.py test_formal_receiver_position.py test_gimple_generator_runner.py tools/pydiff.py` exits 0.
- The file's own run for each (through `tools/memslot.py --gb 8`) gives HEAD's PASS/FAIL names.
  Any red row on HEAD stays red; record it in the commit, do not change the bound to make it green.

## Done when

`python3 exec_budget.py --check test_formal_os.py test_formal_optional.py test_formal_time.py test_formal_receiver_position.py test_gimple_generator_runner.py tools/pydiff.py` exits 0.
