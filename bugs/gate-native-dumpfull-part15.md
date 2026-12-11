# `assert <fresh>` leaks the condition temp on the passing path

Part 15 of `bugs/hard/gate-native-dumpfull.md` (see that doc's SPLIT line). Design (1) of the hard doc: a fresh
temporary that has been read and discarded must be freed — including when the discarding happens on a
statement's success edge.

## Goal

Measured with `compile_to_gimple` on the current tree: `assert s[1:4]` lowers to
`_t3 = mojo_cstr_slice_cp (s, ...)`, `if (_t3) goto bb_4; else goto bb_3`, where `bb_3` prints and calls
`__builtin_trap ()` and `bb_4` (the passing path) falls through with no `free (_t3)`. Every passing assertion
over a fresh condition leaks it. (`bool(<fresh>)` and `if <fresh>:` already free theirs — see
`test_truthiness_frees_fresh_temp.py`; only the `assert` lowering in `emit_stmts._gen_stmt_AssertStmt` misses
the free.)

Free the fresh condition temp on the passing edge, after the truthiness test has read it, using the same
freshness predicate as the truthiness arms (`emit_infra.free_fresh_read_operand` judges the operand; the
placement here is conditional on the edge). The trap edge needs no free — `__builtin_trap` never returns, so
nothing runs there; confirm that from the generated body rather than assuming it. A named condition
(`assert t`) keeps its owner. Measure a fresh list-display condition (`assert [x]`) as well as the slice shape
and free it at the same site if it leaks the same way.

Measure first with `compile_to_gimple` on `assert s[1:4]` and `assert [x]` before changing anything.

## Acceptance

- The generated C frees the slice temp on the assert's passing path; a failing assert keeps its current trap
  behaviour and diagnostics.
- A named condition is not freed.
- A 1000-iteration linked run whose asserts pass prints the CPython answer.

## Done when

Test: `test_assert_frees_fresh_condition.py` (new; `compile_to_gimple` shape assertions plus a linked
1000-iteration passing run, following `test_truthiness_frees_fresh_temp.py`).
Command: `python3 test_assert_frees_fresh_condition.py`
Red before the change on the leak case, green after.

Pins that must stay green: `test_truthiness_frees_fresh_temp.py`.

Not owed here: stdlib compile and the self-host build (the integrator's).
