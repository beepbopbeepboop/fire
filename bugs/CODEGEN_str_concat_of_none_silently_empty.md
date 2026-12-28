# CODEGEN: `s + '!'` on a forwarded None concatenates "" — CPython raises TypeError

Found 2026-12-28 while checking the sibling consumers of a NULL `char *` after
the `str()` identity-fold fix (`test_str_of_forwarded_none.py`). The `str()`
bug is resolved: `str(s)`, f-strings and `%s` now spell None. This is the one
consumer that does not go through the `str()` chokepoint.

## What was run

```python
def g(s):
    return s + '!'

def f(x=None):
    return g(x)

def main():
    print(f('fwd'))
    print(f(None))

main()
```

CPython (exit 1):

    fwd!
    Traceback ... TypeError: unsupported operand type(s) for +: 'NoneType' and 'str'

Compiled (GIMPLE backend, link mode via `driver.compile_program`), exit 0:

    fwd!
    !

## Why (suspected, not yet read)

The `+` lowering for a `char *` operand emits `mojo_str_cat`, and
`mojo_str_cat` treats a NULL operand as the empty string. A forwarded None
reaches `s` as NULL (`mojo_word_cstr_value` answers NULL for the None box), so
the operation silently succeeds. The `str()` route is fixed by
`mojo_cstr_str_or_none`; this route has no such check, and CPython's answer is
an exception, not a spelling.

## Expected

CPython's behaviour: a `TypeError` at the `+`, exit 1, nothing printed for the
`f(None)` line.

## Exact next step

1. Read `gen._emit_str_cat` (emit_exprs.py / emit_infra.py) and the `+`
   operator's `char *` arm. Decide the fix at the chokepoint, not per call
   site: for an operand that may be NULL, raise a Python `TypeError` through
   the runtime's existing raise path (see how `_raise_no_len` raises for
   `len(None)`) instead of concatenating "". Check that the operand-may-be-None
   decision does not regress the common non-NULL path's generated C
   (byte-identical on a large succeeding case, per the CLAUDE.md standard, or
   a documented, justified diff).
2. Quick test: a `test_*.py` case like `test_str_of_forwarded_none.py`, the
   program above, expecting CPython's stdout (`fwd!`) and a non-zero exit with
   the TypeError on stderr. Pin the exit code, not just the stdout.
3. Sibling check already done 2026-12-28, matching CPython: `len(s)` on a
   forwarded None raises TypeError in both (message text differs: compiled
   says `object of type 'int' has no len()`, CPython says `'NoneType'`; a
   message-only difference, low priority); `s == 'x'` is False in both;
   `'%s' % (s,)` is `None` in both.
