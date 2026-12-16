# CODEGEN: a toplevel bind from a mixed-domain dict read is declared `char *`, so `x + 1` becomes string concatenation

## Symptom

`test_dict_mixed_join.py`'s `toplevel_str_then_int_arith` case fails
(measured 2026-12-15, on the worktree HEAD with the values()-None fix
reverted — i.e. pre-existing, unrelated to the dict-values None-kind-loss
bug whose doc was deleted with its fix; that one is a different read
path):

```python
d = {'a': 's'}
d['b'] = 2
x = d['b']
print(x + 1)
```

- CPython prints `3`.
- The compiled path prints `1` (the value's word is swallowed: the
  `+` lowered to `mojo_str_cat`, which printed the empty-looking word
  followed by `"1"`).

The function-local sibling (`literal_str_then_int_arith`, one mixed
LITERAL `{"a": "s", "b": 2}` inside a `def main()`) passes — the
divergence needs BOTH the toplevel (global) bind AND a 'mixed' domain
that arrived by joining SEPARATE stores (first store's ctype `char *`,
then an int store joins it to 'mixed').

## Measured (2026-12-15, reference compile)

Generated C for the failing program:

```c
_t17 = mojo_dict_subscript_boxed (_t15, _t14);   /* the accessor is RIGHT */
_t19 = (int64_t)_t17;
_t18 = (char *)_t19;                             /* the bind casts to char * */
_root_globals.x = _t18;
...
_t22 = mojo_str_from_int (_t21);
_t23 = mojo_str_cat (_t20, _t22);                /* x + 1 -> string cat */
```

and the global itself:

```c
char * root__mojo_global_get_x (void) { return _root_globals.x; }
```

The passing local shape binds the boxed word directly (`x = _t8;` with
no char * cast) and the `+` stays integer addition.

So the subscript READ is correct (the mixed domain already routes it
through `mojo_dict_subscript_boxed`); the loss is in the BIND: the
toplevel `x = d['b']` declares/casts the global as `char *` — the first
store's value ctype — instead of the joined domain's answer, and every
later consumer (`+` dispatch above) reads that declared type.

## Suite state

`reg-dict-mixed-join` is in the `regressions` bucket in `tools/suite.py`
with NO `expect=` marker, so this is a red the gate should be seeing —
unless the content-addressed cache replays a stale PASS (the test's own
file is unchanged; the regression lives in compiler files the job's
`extra` list may not name). Whoever picks this up should run the case
with `--no-cache` first.

## Next step

1. Find where the toplevel `x = d['b']` bind chooses the global's C
   type: the `_root_globals` field declaration / `root__mojo_global_get_x`
   spelling and the `(char *)` cast on the read. The function-local path
   (`_gen_stmt_AssignStmt`'s local bind) gets it right for the same
   domain; the toplevel path seeds the global's type from something that
   still answers `char *` for a 'mixed' dict — likely the first store's
   recorded ctype or a first-sample rule, where `_dict_val_of`'s
   'mixed' -> 'int64_t' normalization (or the boxed-word bind) should win.
   `_note_global_store_types` / `_note_global_dict_store` (emit_stmts)
   and the global-read seed path are the places to look.
2. Pin it in `test_dict_mixed_join.py` (the case is already there and
   failing — it just needs the fix, or an `expect=` marker naming this
   doc if the fix is deferred).

## Done when

`python3 test_dict_mixed_join.py` prints 0 failures (all six cases),
including `toplevel_str_then_int_arith` -> `3`.