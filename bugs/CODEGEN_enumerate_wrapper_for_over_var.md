# `for <target> in <var>` over a variable holding an enumerate wrapper fails: the local is a boxed word

Found 2026-12-16 while verifying the fix for the `enumerate(s.bytes(),
start)` seed-gate gap (the elab seed now registers `_SIterBytes` /
`_SIterEnumPair` for the optional start argument too; that bug's doc was
deleted with its fix) — the siter 2-arg value form used to fall through to
an eager materialization and now takes the designed pair path, which lands
here.

Repro through `compile_mojo_to_gimple_exe` (run under
`python3 tools/memslot.py --gb 8 --label x -- python3 <mini>`):

```python
x = enumerate(['a', 'b'])
for p in x:
    print(p)
```

```python
s = 'ab'
x = enumerate(s.bytes())
for i, v in x:
    print(i, v)
```

Both fail at gcc (measured 2026-12-16, all four target/inner combinations):

- single target, list inner: `passing argument 1 of
  '_Enumerate_17_InnerIteratorType_86__x005FListIter_...___next__' makes
  pointer from integer without a cast [-Wint-conversion]` — the local `x`
  is an `int64_t` word, the struct method wants the wrapper pointer.
- single target, siter inner: the same int-conversion on
  `_SIterEnumPair___next__`.
- multi target (either inner): the int-conversion PLUS
  `expected ')' before ',' token` on e.g. `MojoList * (i, v);` /
  `int64_t (i, v);` — the tuple target is declared as ONE variable of the
  element type, because the multi-target slot ctypes are looked up from the
  FACTORY RECORD of the iterable CALL (`factory_call_key`), and `x` is an
  IdentExpr with no record.

What was expected: the interpreter runs every one of these
(`python3 fire.py run`: `x = enumerate(['a', 'b'])` + `for i, v in x:`
prints `0 a\n1 b`; `next(x)` prints `(0, 'a')`), and CPython does too. The
direct-call forms compile fine (`for i, v in enumerate(['a', 'b']):` and
`print(list(enumerate(s.bytes(), 2)))` both measured working 2026-12-16),
so the gap is specific to a variable holding the wrapper.

Adjacent symptom, same area: `next(x)` over a list-wrapper variable fails
at link with `Undefined symbols: _next_12_IteratorType_5_Int64` (the
wrapper's `__next__` symbol is never emitted for the word-typed local).

## Root (measured, not guessed)

Two distinct losses at the assignment `x = enumerate(...)`:

1. The local's static type is the boxed `int64_t` word (the `.o`-route
   erasure the factory-record path exists to work around at CALL sites —
   `elab_intu` files a record per call and `_lower_factory_call`
   reconstructs the body; the LOCAL that receives the result gets no such
   seeding), so every struct-method dispatch through `x` passes a word
   where the C signature wants a pointer.
2. The multi-target unpack keys its slot ctypes off the iterable's factory
   record (`emit_loops._gen_for_struct_iter`, `factory_call_key` of the
   call node); a variable-held wrapper has no call node, so the tuple
   target falls to the single-variable declaration.

## Next step

1. Seed the local's static type from the factory record when an assignment's
   RHS is a factory call that has one (the wrapper pointer type, the same
   type `_lower_factory_call` answers at call sites), so the struct-iter
   loop and the method dispatch through `x` see a pointer. Check whether
   the class generalizes beyond `enumerate` (map/zip/take wrappers holding
   in a local — UNMEASURED; the fixer should probe before designing the
   cure, the seed may belong in the assignment lowering generally).
2. For the multi-target shape, let the tuple unpack read the slot ctypes
   from the variable's record/element type instead of only from the
   iterable-call record (or refuse the multi target loudly at the Mojo
   level until then — the gcc syntax error is not a refusal).
3. Quick test: the four repros above plus `next(x)`, exact stdout compare,
   next to `test_gimple_enumerate_single_target.py`.