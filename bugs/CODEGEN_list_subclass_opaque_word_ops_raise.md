# CODEGEN: a builtin-`list` subclass instance behind an opaque word raises where CPython succeeds

Found 2026-12-24 while landing the list-subclass backing-store fix
(`CODEGEN_list_subclass_has_no_container_backing_store`, doc deleted with
its fix). The static-typed path is fixed; this is the OPAQUE-WORD path
the same fix deliberately did not cover — the dict twin of this gap was
its own bug doc (`CODEGEN_dict_subclass_opaque_word_subscript_crashes`,
fixed by 3ad51ef44) with its own runtime machinery.

```python
class B(list):
    pass

def f(x):
    return len(x)

def main():
    b = B()
    b.append(1)
    b.append(2)
    print(f(b))

main()
```

- CPython: prints `2`.
- Compiled (`gimple_codegen` harness, measured 2026-12-24): exit 1,
  `TypeError: object of type 'B' has no len()` raised from `mojo_raise`
  (the word-dispatch fallback for an unregistered struct tag).

`len()`/subscript/iteration on a list-subclass instance that crossed an
untyped boundary (a plain function parameter — the receiver's C type is
the erased `int64_t` word, so the static `_list_subclass_of` arms never
see it) falls to the runtime word dispatch, which does not know the
struct's tag carries a hidden `_data: MojoList *`.

## Cause / next step

The dict subclass has the machinery this needs, one kind over:

- codegen side (mojo/backend_gimple/module_gen.py,
  `_gmp_emit_struct_accessors`, the `mojo_register_dictsub_data` block):
  for every dict-subclass struct it emits a
  `_mojo_dictsub_data_<S>(void *obj)` getter returning `((S *)obj)->_data`
  and registers it by struct type tag via `mojo_register_dictsub_data`.
- runtime side (runtime/fire_runtime.c): `_dictsub_tab` +
  `_dictsub_unwrap(MojoDict *)` resolve a registered tag's word back to
  its backing dict, and the word-dispatch entry points
  (`mojo_len_word`, `mojo_word_subscript`, the `for x in <word>` dispatch,
  `_dictsub_is_subclass_word` guards) call it before answering.

Mirror it for lists:

1. runtime: a `_listsub_tab`/`mojo_register_listsub_data`/
   `_listsub_unwrap(MojoList *)` pair beside the dictsub ones, and an
   unwrap probe in the word-dispatch len/subscript/iter entry points
   (a registered tag's word unwraps to its backing `MojoList *`; the
   existing `_dictsub_is_subclass_word`-style guard tells the dispatch
   the word is a subclass instance at all).
2. codegen: in `_gmp_emit_struct_accessors`, next to the dictsub
   registration, emit `_mojo_listsub_data_<S>` + the
   `mojo_register_listsub_data` constructor for every struct in
   `self._list_subclass_structs` (same shape, `MojoList *` return).
3. Quick test: the program above expecting `2\n`, next to
   `gimple_dict_subclass_opaque_word_subscript` in test_gimple_runner.py
   (case 21 family), plus a `b[i]`-through-an-untyped-param variant.

Scope note: the static-typed path (`b = B()` in the same function —
`b.append`/`len(b)`/`b[i]`/`for x in b`/`x in b`/`print(b)`) all work
since the backing-store fix; only the erased-word receiver hits this.
