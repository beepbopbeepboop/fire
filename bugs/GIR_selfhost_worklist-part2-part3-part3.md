# GIR self-host worklist part 2 part 3 part 3: a bare-statement call must expand a spread with the same element pairs as an expression call

Split from `bugs/hard/GIR_selfhost_worklist-part2-part3.md` (hard), which owns the tuple-slot spread arm
of `lower_call_args`. The parent cannot be served by the pool. This part takes the DUPLICATE
IMPLEMENTATION beside that arm: the statement-level call path, which re-implements the expansion and
gets it observably wrong.

## Goal

A call whose value is discarded must lower its arguments through the same spread expansion as a call
whose value is used. Today `_gen_stmt_ExprStmt` builds one pair per source argument
(`mojo/backend_gimple/emit_stmts.py:7440`, `arg_pairs = [_lower_stmt_arg(gen, a) for a in
node.value.args]`) and leaves a `*spread` as the whole container; `_expand_sole_spread_into_fixed_slots`
(`emit_calls.py:13431`) then packs the values into a fresh list and reads them back by parameter type.
The expression path goes through `lower_call_args`'s tuple-slot arm, which expands a recorded tuple
into per-slot pairs with `_tuple_elem_value`.

The two disagree observably:

    def f(a: Dict[String, Int], b: Int):
        print(a, b)

    def h():
        t = ({"k": 1}, 3)
        return f(*t)          # expression twin: CPython {'k': 1} 3 — already OK

    def h2():
        t = ({"k": 1}, 3)
        f(*t)                 # bare statement: prints garbage {'0<byte>': 3, '0<byte>': 3} 0

The statement must reach the same element pairs as the expression twin (one expansion is the rule),
and the all-int statement spreads that already work must keep working.

## Measured (2026-12-11, this worktree)

`python3 tools/pydiff.py <file>`:

- bare `f(*t)` with `t = ({"k": 1}, 3)` and the annotated callee above — WRONG: CPython
  `{'k': 1} 3`, compiled `{'0<0x03 0x01>': 3, '0<0x03 0x01>': 3} 0` (a literal spread `f(*({"k": 1},
  3))` is WRONG the same way).
- CONTROL the expression twin `return f(*t)` / `print(f(*({"k": 1}, 3)))` — OK.
- CONTROL bare `add3(*t)` with `t = (1, 2, 3)` — OK.
- The emitted C for the failing shape shows the packing path: `mojo_args_extend_word (_t9, _t10)`, then
  `mojo_list_get_int (_t9, ...)` for the first parameter and `mojo_list_get_int (_t9, ...)` for the
  second, i.e. the dict was packed as a word and is read back as the dict's element type.

## Acceptance

- Both failing shapes print CPython's stdout and exit code on the compiled path.
- The expression twin and the all-int statement control still match CPython.
- The statement path no longer has its own copy of the spread expansion: the emitted element pairs for
  a spread call are the ones `lower_call_args` (`gen._lower_call_args` / `lower_call_args`) produces,
  or the packing path runs only when that arm has no evidence (its documented unknown-arity job).
- `fire.py run` (the reference) output is unchanged for every shape.

## Done when

`python3 test_gir_stmt_spread_expansion.py` passes. The test exists; it writes the two failing
statement programs plus the expression and all-int controls into `.tmp/`, runs each through
`tools/pydiff.py`'s `run_child`, and fails today on the statement group with the exact output above.
`~4 s`, no self-hosted binary.

## Notes

- The general bare-call path is `emit_stmts.py:7440`. Two other `[_lower_stmt_arg(gen, a) ...]` sites
  (`7157`, `7262`) are the async-closure and recursive-self-call special branches; they are NOT this
  part's target, and a spread cannot reach them through ordinary call syntax.
- The sibling parts of this split: `...-part1` (None/bool slot kinds), `...-part2` (dict slot through
  the untyped parameter), `...-part4` (module-scope tuple variable facts). After this part's
  consolidation, the statement twin of part 1's and part 2's shapes follows from their fixes; do not
  add a second kind-preservation fix here.
- `_expand_sole_spread_into_fixed_slots` keeps its unknown-arity/vararg job; the part is to stop it
  re-expanding a tuple the arm already expanded, not to delete it.
