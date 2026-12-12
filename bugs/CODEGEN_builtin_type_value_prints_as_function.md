# CODEGEN: a builtin name used as a value prints `<function NAME at 0x...>`, CPython prints `<class 'NAME'>`

## Status (2026-12-12 — filed while landing the runtime-kinded len/type fix; not fixed)

`int`, `str`, `list`, `dict`, `set`, `tuple`, `float`, `bool` and `type`
used as VALUES (`T = int`, `print(int)`, `twice(int, ...)`) lower through
`BUILTIN_VALUE_MAP` to their constructor's function pointer
(`_funcptr_mojo_make_int` holds `(void *)mojo_make_int`), and every
consumer that renders such a word as text takes the function-value arm:

- `print(int)` -> `<function int at 0x100e9e4d8>` (measured 2026-12-12);
  CPython prints `<class 'int'>`.
- `print(type)` -> `<function type at 0x...>`; CPython `<class 'type'>`.
- `str(int)`, `'%s' % (int,)`, `f'{int}'` -- same family, not separately
  measured; the function-value spelling is what each reaches for.

Calling the value works (`f = int; f('7')` reaches `mojo_make_int`), and
after the builtin-type-handle landing the IDENTITY questions work too
(`T = int; type(x) == T` is True -- the handle for a kind IS the
constructor's address, see fire_runtime.c's `_builtin_types_init`). What
is missing is only the SPELLING: a word that is a builtin type handle
renders as the function it happens to be.

## Why it is reachable now

The runtime-kinded len/type fix (this tree's recent landing) gave every
builtin kind a registered type handle -- the constructor's own address
for the nine kinds that have a builtin-name constructor. So the word
`print(int)` renders IS already `mojo_is_builtin_type`-recognisable; the
function-value renderers just never ask.

## Next step

Make the function-value spelling ask the handle registry first:

1. `print`: emit_infra.py `_gen_print`'s output loop has the
   `aval in gen._func_value_names` arm (`<function NAME at %p>` via
   `mojo_sprintf_ptr`). A runtime check -- a helper that answers the
   handle's `<class 'NAME'>` for a builtin-type word and NULL otherwise,
   tried before the function-value literal -- makes `print(int)` print
   `<class 'int'>` and leaves every ordinary function value unchanged.
   The check belongs in the runtime (one function, e.g.
   `mojo_builtin_type_or_func_str(int64_t w, char *fname)`), not in the
   arm's text, so `_gen_print` keeps one call site.
2. The same helper serves `str(int)` / `'%s' % (int,)` / `f'{int}'` if
   `_stringify_value`'s word arms route the function-value words through
   it -- measure which arms a builtin-value word actually reaches before
   editing (the resolution loop's arms differ per static type).
3. Pin `print(int)`, `print(type)`, `print(str)` and an ordinary function
   value (`print(len)` stays `<function len at 0x...>` -- `len` is NOT a
   builtin type) in a test next to test_reg_builtin_type_handles.py.

The class-as-value half of the same gap (a static class name used as a
value prints its type id, a run-time class its handle) is the separate
documented gap pinned by test_function_body_alias_class_import.py's
"value" case; this doc is only about the BUILTIN names, which now have
handles to print.

## Done when

`print(int)` prints `<class 'int'>` (and `print(len)` still prints
`<function len at 0x...>`), pinned in a test, with the existing
function-value tests unchanged.
