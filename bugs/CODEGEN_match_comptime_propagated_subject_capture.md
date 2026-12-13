# CODEGEN: a capture pattern over a constant-propagated local subject is dropped on the compiled path

## Symptom

The compiled path prints the wildcard arm (or nothing) for a bare capture pattern when the
`match` subject is a plain local assigned a literal, while the interpreter prints the capture:

```python
def f():
    n = 7
    match n:
        case v:
            print("cap", v)
        case _:
            print("rest")

f()
```

- `python3 fire.py run prog.mojo` prints `cap 7` (the interpreter's PEP-634 capture rule).
- The compiled path prints `rest`.
- With only `case v:` and no following case, the compiled path happens to print `cap 7` (the
  fast path finds no wildcard and falls through to the runtime lowering) — the bug needs a
  following case whose body the fallback can pick.

The in-tree record `test_gimple_match_regression.py` (a batch standalone regression record,
registered nowhere in `tools/suite.py`) is exactly this shape and currently prints `rest` /
`rest` on the compiled path vs `cap 7` / `low 5` through `fire.py run`.

## Measured (2026-12-13, this worktree)

- `compile_mojo_to_gimple_exe` + run on the program above: `'rest\n'`, exit 0.
- `python3 fire.py run doc's file`: `cap 7`, `low 5`.
- A traced compile of the same program shows `_gen_stmt_MatchStmt` entering its compile-time
  fast path with `gen._comptime_vals` already holding `n = 7`; the pattern classifies as
  `capture` (`formal.diagnostics.match_pattern_kind` with the live `var_types`).
- Patching only `comptime.eval_const` to refuse that subject (a probe, not a landed change)
  makes the runtime path emit `v = n` and the program prints `cap 7`, which pins the fast path
  as the cause.

## Root cause

`_gen_stmt_MatchStmt` (`mojo/backend_gimple/emit_stmts.py`) opens with "try to resolve as
comptime match first": it calls `mojo.middle.comptime.eval_const(node.subject,
gen._comptime_vals)`, and when that resolves it decides every case at compile time and emits
one body. The fast path knows only wildcard / evaluable-pattern / dotted-enum shapes; a capture
pattern is not matched there, and the "no match found" fallback then emits the next case's
wildcard body — silently choosing a different arm than the runtime lowering would.

The subject resolves because `_gen_stmt_AssignStmt` records every foldable RHS in
`gen._comptime_vals` as a constant-propagation cache and marks the name in
`gen._comptime_propagated` (`BUG-2026-035`: a RUNTIME local, not a `comptime` binding).
`_eval_const_int_fold` deliberately declines names in that set; `_gen_stmt_MatchStmt`'s fast
path passes the raw table and never consults it.

## Next step

1. In `_gen_stmt_MatchStmt`'s fast path, resolve the subject against the comptime bindings
   MINUS `gen._comptime_propagated` (or skip the fast path when the subject is exactly such a
   name), so a runtime local's match uses the runtime lowering like the interpreter does.
2. Pin it with the program above (expected output = the interpreter's `cap 7`, NOT CPython's:
   CPython 3.14 rejects a capture followed by more patterns as unreachable, while this
   compiler deliberately keeps captures reachable for unbound names —
   `fire_compiler.MatchStmt`'s docstring). A compiled-vs-interpreter equality check is the
   right assertion; `test_interp_oracle.py` is the registered home for that class.
3. Re-check `test_gimple_match_regression.py` (unregistered record) after the fix: its two rows
   are this shape.
