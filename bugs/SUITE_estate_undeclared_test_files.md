# SUITE estate check: `suite-self-test` is red — 12 test files are declared nowhere

**Job:** `suite-self-test` (registered clean in `tools/suite.py` — no `expect=`, no `disabled=`; it runs and is RED on master).
Filed 2026-12-13 by the replan of `bugs/hard/QA_formal_postcheckin.md`, which ran the check and did not fix it: the named files belong to other lanes, and fixing them is outside that replan's scope.

## What was run, what was seen

On master `b48c18f3b`, 2026-12-13:

    python3 -c "import test_suite; test_suite.test_every_test_file_is_registered()"

prints

    FAIL  the estate: every test file is run by something, or says why not: not run by any registered spec, not in UNREGISTERED, and in no declared family: test_ab_native_registration.py, test_async_gen_runtime_include.py, test_bytes_subscript_concat_frees.py, test_codegen_async_inherited_closure_factory_call.py, test_dict_spread_tagged_default.py, test_dict_spread_zero_param_callee.py, test_fw_walker_scalar_entries.py, test_gir_part8_vararg_slot_empty_pack.py, test_gir_selfhost_worklist_part2_part4_part1.py, test_gir_selfhost_worklist_part4_part3_part3.py, test_returns_fresh_bytes_credit.py, test_scalar_conv_frees_fresh_operand.py

and the tally line reads `985 test files, 402 of them run by a registered spec, 351 declared one by one, 284 by a declared family, 12 undeclared, 0 dangling`.

Expected: `0 undeclared`. The estate check's contract (top of `test_suite.py`): every `test_*.py` on disk is named by a registered spec, listed in `test_suite.py`'s `UNREGISTERED` with a real reason, or covered by a declared family whose reason is true for it.

## Exact next step

Re-run the command above FIRST — lanes keep landing pins, so the 12 names are the 2026-12-13 snapshot, not a permanent list (master already moved once during the replan's session: a20n96 declared its own pin in the same dict, and later landings may have added or declared files since — the re-run is the authority). Then for each file the check names: register it if it wants a bucket, add an `UNREGISTERED` entry with a reason naming its subject, or let a declared family cover it where the family's reason is actually true for the file (the `^test_formal_...` family's reason is about Mach-O build-and-run suites — do not let it absorb a table pin or a text pin). `test_ab_native_registration.py` arrived with the gate-ab-native replan (its part doc says "not registered in any gate bucket" — the estate declaration was simply missed). Do NOT delete test files to make the check quiet.

The `suite-self-test` job is red for a second, unrelated cause on the same date — the stale formal doc index — filed separately as the stale-formal-doc-index bug (fixed by regenerating the generated block in `bugs/OPEN_WORK.md` with `tools/formal_doc_index.py --write`). This doc is only the estate row; the job goes green when both land.

## Done when

`python3 -c "import test_suite; test_suite.test_every_test_file_is_registered()"` prints no `FAIL` line and its tally reads `0 undeclared`.
