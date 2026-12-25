# TEST: two dict-subclass standalone regression tests are defined but never invoked

Found 2026-12-24 while landing the list-subclass backing-store fix
(`CODEGEN_list_subclass_has_no_container_backing_store`, doc deleted with
its fix), in the same file (`test_gimple_runner.py`).

`test_dict_subclass_missing_value_not_reread_as_zero` (line ~20535) and
`test_dict_subclass_bool_key_iteration_preserves_boolness` (line ~20552)
are module-level `def`s that no code ever calls:

- `run_tests()` does not call them (it calls the ~600 inline helper cases
  and a dozen OTHER standalone functions, but not these two);
- the `if __name__ == '__main__':` driver block does not call them either
  (that block is where the standalone `test_*` functions get their
  try/except invocations — these two were never added);
- a whole-tree grep for both names finds only the two `def` lines.

So the two regressions they pin — a dict-subclass `__missing__` result
re-read as 0 by escaping consumers, and a bool key losing its boolness
across `for k in d` / `d.keys()` — have NO executable coverage. The
gimplerunner job runs `python3 test_gimple_runner.py`, which never
reaches them; if the file is ever run through a different driver that
only calls `run_tests()`, same story.

## What I ran / saw / expected

Ran both directly on this tree (2026-12-24, after the list-subclass fix):

    python3 -c "import test_gimple_runner as t; \
      t.test_dict_subclass_missing_value_not_reread_as_zero(); \
      t.test_dict_subclass_bool_key_iteration_preserves_boolness()"

Both PASS (2/2). So the pins themselves are sound — the wiring is the
whole gap, not a failing test hiding behind the omission. Expected: a
regression test that is never invoked protects nothing; the file's own
convention (every standalone `test_*` at the bottom has a try/except
call in the `__main__` block) was not followed when they were added.

## Next step

Wiring only — add the two invocations to the `if __name__ == '__main__':`
block next to the other standalone calls (they go immediately before the
final `main()`), matching the surrounding try/except shape:

    try:
        test_dict_subclass_missing_value_not_reread_as_zero()
    except Exception as e:
        print(f"ERR: {e}")
    try:
        test_dict_subclass_bool_key_iteration_preserves_boolness()
    except Exception as e:
        print(f"ERR: {e}")

Then verify: the one-liner above still prints 2 PASS / 0 FAIL, and a
full-file run (`python3 test_gimple_runner.py`, i.e. the gimplerunner
job once its own red is fixed — see `bugs/gate-gimplerunner.md`) shows
`gimple_dict_subclass_missing_value` and `gimple_dict_subclass_bool_key_iter`
among the PASS lines. Both pass at the time of writing, so this is not
expected to surface a red.

Note: the list-subclass fix (same day) added two standalone tests with
their driver invocations right before the final `main()` — this doc's two
calls land in the same spot, so a merge between the two edits is
textual; resolve by keeping all four calls.
