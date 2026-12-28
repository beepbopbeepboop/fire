# GATE: test_gimple is red on master — three pre-existing failures, none from recent lane work

Found 2026-12-28 while running the test file that covers the code touched by
the compiled-path gap fixes of the self-host dump-match work. The run showed 3
failures; the SAME 3 reproduce on a clean `git archive HEAD` snapshot (538
passed, 3 failed there; 560 passed, 3 failed on the working tree), and none of
the three subjects appears in that lane's diff. They are red on master, so the
`gimple` gate job is red for everyone until they are fixed.

## The three failures (verbatim from the run)

1. `every_lazily_initialised_generator_table_exists`:
   `AssertionError: not declared in GimpleGen.__init__:
   mojo/backend_gimple/emit_calls.py:7390 _format_struct_words`
   (line 7498 in the working tree — the table moved, the violation did not).
   The lazy init `if not hasattr(gen, '_format_struct_words'):
   gen._format_struct_words = set()` came in with 83314a6c7 (2026-12-24,
   "CODEGEN linked-list (partial): lower FormatStruct args-form"); the pinning
   test came in with ed70d5aa0 ("selfhost: declare GimpleGen's lazily-created
   tables in __init__"). Fix: declare `self._format_struct_words: set = set()`
   in `GimpleGen.__init__` (the test also checks the declared container TYPE
   matches the guard's — `set()` here).

2. `func_state_snapshot_covers_reset_func`:
   `_reset_func resets gen._cur_param_defaults but save_func_state does not
   capture it` / `... restore_func_state does not put it back`.
   The snapshot test (e59d2a161, "bootstrap-verify: lambda lifting snapshots
   ALL per-function state") compares `_reset_func`'s resets against
   `save_func_state`/`restore_func_state` in emit_infra.py;
   `_cur_param_defaults` (set at emit_infra.py:182) is missing from both.
   Fix: add the field to the save/restore pair (the test is the spec — it
   enumerates every `_reset_func` field automatically).

3. `every_ast_mutation_site_invalidates_the_walk_memo`:
   `mojo/backend_gimple/emit_funcs.py::_materialize_imported_struct writes an
   AST node's field (6275 `methods`) and never invalidates the memo - either
   call `_walk_ast_invalidate(<the node it wrote>)` there, or add the key to
   `_WALK_AST_MUTATION_ALLOWLIST` with the reason`.
   Fix: one of the two the test names — invalidate the written node, or
   allowlist it with the reason it cannot go stale (the test's message is the
   decision point; a materialized imported struct's `methods` is written once
   per materialization, so the question is whether any cached walk over that
   node predates it).

## What was run

    python3 test_gimple.py                    # working tree: 560 passed, 3 failed
    mkdir .tmp/head-check && git archive HEAD | tar -x -C .tmp/head-check
    cd .tmp/head-check && python3 test_gimple.py   # 538 passed, SAME 3 failed

## Exact next step

Fix the three in one pass (each is a few lines: one `__init__` declaration,
one save/restore pair entry, one invalidate-or-allowlist decision), then
`python3 test_gimple.py` green and the `gimple` gate job green again. Until
then, any lane landing on master inherits a red `gimple` job — it is NOT
evidence against that lane's change (the same 3 fail on clean HEAD).