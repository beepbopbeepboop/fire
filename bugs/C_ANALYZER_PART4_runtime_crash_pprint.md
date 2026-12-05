# PART 4 — runtime crash in `c_common.scriptutil.add_commands_cli` (fixture patched, dict-vs-list inference fixed)

**Parent:** `bugs/C_ANALYZER_REMAINING_PLAN.md`.
**Related bug:** `bugs/hard/COMPILE_FAIL_Tools_c-analyzer_c_analyzer___main__.md`.
**Scope:** one commit. **Depends on:** Part 1 (read_table runtime), Part 2 (parse_table/match_filter_forward runtime).

## Objective

The rebuilt binary from the fixture patch (`commands=COMMANDS` in `.tmp/ca/c_analyzer/__main__.py`) still crashes at runtime with `TypeError: object is not iterable` in `c_common.scriptutil.add_commands_cli`'s `commands` parameter. This is because `commands` was incorrectly inferred as `MojoList *` instead of `MojoDict *` due to missing loop-target tracking in the parameter type inference.

The fix:
1.  Track loop-target names (`str_vars`) in `ForStmt` handling when the iterable is a list of a parameter (e.g., `for cmdname in list(commands):`).
2.  When `param[cmdname]` is subscripted later, `cmdname` being in `str_vars` signals it's a string key, so the parameter must be `MojoDict *`.
3.  This makes `commands` correctly inferred as `MojoDict *`, resolving the `object is not iterable` crash.

## Implementation plan (ordered)

1.  **Capture loop-target names:** In `ForStmt` handling, when the iterable is a parameter or a list of a parameter, add the loop target names to `str_vars` so that later `param[target]` subscripts are recognized as string-keyed dict accesses.

2.  **Track list parameter assignments:** In `analyze_param_usage`, when a local is assigned `list(<param>)` or `<param>` itself, record that in a new `derived_from_list_param` dict so that later `param[target]` subscripts can be traced back to the parameter.

3.  **Track MultiAssignStmt:** Handle chained assignments like `a = b = list(<param>)` or `= <param>` to propagate the `derived_from_list_param` tracking.

4.  **Verify inference flip:** After the fix, `commands` in `add_commands_cli` should be inferred as `MojoDict *` instead of `MojoList *`, and the binary should proceed past `add_commands_cli` instead of crashing.

## Verified facts (measured, not guessed)

- `add_commands_cli` is called with `cmdnames = list(commands)` in the consumer closure (line 11 in the sample source).
- `cmdname` is a loop variable in `for cmdname in cmdnames:`, so it's a string variable that becomes a key via `commands[cmdname]`.
- The current crash occurs because `commands` is inferred as `MojoList *` (int64_t indices), but `commands[cmdname]` requires string keys → `MojoDict *`.

## Implementation plan (ordered)

1.  **Add `derived_from_list_param` dict** to track locals assigned `list(<param>)` or `<param>` itself (line 603-606 in file).

2.  **Add assignment tracking** in `analyze_param_usage` to populate `derived_from_list_param` when `list(<param>)` or `<param>` is assigned (line 1128-1138 in file).

3.  **Add loop-target tracking** in `ForStmt` handling to populate `str_vars` with loop targets (line 1159-1217 in file).

4.  **Add MultiAssignStmt tracking** for chained assignments (line 1233-1251 in file).

5.  **Verify inference:** After the fix, `commands` in `add_commands_cli` should be inferred as `MojoDict *` (not `MojoList *`), and the binary should not crash at `add_commands_cli`.