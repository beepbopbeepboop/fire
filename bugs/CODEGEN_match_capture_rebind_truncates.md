# CODEGEN: a match capture rebind to a wider type truncates (declared with the subject type only)

## Symptom

```python
def f():
    match 7:
        case v:
            v = 3000000000
            print("v", v)
f()
```

- Interpreter (`python3 fire.py run`): `v 3000000000`.
- Compiled path: `v -1294967296` (the capture is a C `int`; the store
  truncates to 32 bits).

## Measured (2026-12-14, this worktree)

Reference-compiled (`test_gimple_runner.compile_mojo_to_gimple_exe`)
vs the interpreter; the plain-assignment control is correct in every
row:

- `match 7: case v: v = 3000000000; print(v)` -- compiled
  `v -1294967296`.
- `match 7: case v: v = "hi"; print(v)` -- compiled `v 15604936`
  (the pointer truncated into the int slot, printed as a decimal).
- `b = True; match b: case v: v = 5; print(v)` -- compiled `v True`
  (capture declared `_Bool` from the bool-local subject; the int
  store truncates to 1).
- `b = True; match b: case v: v = "hi"; print(v)` -- compiled
  `v True`.
- Controls (plain locals, no capture): `b = True; b = 5`,
  `b = True; b = "hi"` -- compiled correctly (`v 5`, `v hi`).

Pre-existing for every subject type, not introduced by the
bool-literal capture fix (the bool-literal-subject match repr bug,
fixed 2026-12-14 in commit 8440cb229): that fix kept the capture's
lowered declaration type and recorded bool evidence on the name, so
the int-literal capture still fits a small int rebind (pinned there)
but nothing here changed.

## Mechanism

The bare-capture arm of `_gen_stmt_MatchStmt`
(`mojo/backend_gimple/emit_stmts.py`) declares the capture variable
with the subject's lowered type (`gen._declare_var(pattern.name,
subj_type)`) at the capture site, and that declaration is final: a
later assignment store coerces into it (`_safe_coerce_emit` to the
declared C type), truncating whatever does not fit.

A plain local gets a joined declaration instead:
`_infer_local_var_types_core` (`mojo/middle/resolve_shared.py`) scans
ALL assignments in the function body and joins their types, so
`b = True; b = "hi"` declares `b` wide enough for both stores
(measured: `int64_t b`). Match captures are not AssignStmt/VarDecl
bindings, so the scan never sees them -- neither the capture binding
itself (subject type) nor does its joined result include the arm
body's later rebinds of the capture name.

## Exact next step

1. Include match captures in `_infer_local_var_types_core`'s scan:
   for a bare capture, join `_quick_type(node.subject)` (the same
   estimate an assignment of the subject would contribute); for a
   class-pattern positional capture, join the matched attribute's
   type. The scan already walks MatchStmt bodies for their inner
   assignments, so the capture name's later rebinds join on the same
   terms as any local's.
2. The capture arm already skips `_declare_var` when the name is in
   `gen.var_types`, so a pre-pass declaration is picked up without
   changing the arm; verify the class-pattern arm's
   `_declare_var(cname, at)` likewise yields to the joined type.
3. Pin next to `test_match_comptime_fastpath.py`: the programs above
   (bigint and str rebinds over an int capture, int and str rebinds
   over a bool-local capture), expecting the interpreter's answers.
4. Byte-compare generated C for capture programs whose rebinds all
   fit the subject type (must be identical), and run the existing
   match pins (`test_match_comptime_fastpath.py`,
   `test_match_class_pattern_positional.py`,
   `test_dict_read_source_propagation.py` tests 15-16).
