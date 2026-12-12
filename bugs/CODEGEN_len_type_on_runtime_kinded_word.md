# CODEGEN: `len()` and `type()` on a runtime-kinded loop variable answer from the wrong representation (int elements)

## Status (2026-12-12 — partial fix landed: `len()` on a runtime-kinded word)

**Landed:** `_lower_builtin_len` (mojo/backend_gimple/emit_calls.py) now routes a
word named in `_dyn_word_locals` (or `_word_is_dyn`) through `mojo_len_word`, the
kind-aware runtime answer, instead of the `_len_of_boxed` chain that ends in
`mojo_list_len`. An int word now raises a TypeError (rc 1) instead of SIGSEGV for
`len(i)` on the list arm and `len(k)` on the int-keyed dict arm. Pinned in
test_reg_dispatched_for_loop.py (`int_list_len`, `int_keyed_dict_len` in
RAISE_CASES; `int_list_type_is`, `str_list_type_is` in CASES — `type(x) == T` already
answers by kind and is now pinned). Before the fix both RAISE cases exited 139.

**Still missing (Done-when not met, so the doc stays):**
- The raise text is `TypeError: object has no len()` from `mojo_len_word`'s generic
  message; CPython says `object of type 'int' has no len()`. Matching it needs the
  kind name threaded into the runtime call (or a kind-specific raise).
- `print(type(x))` prints the struct tag (`0`) for every non-struct value, not only
  runtime-kinded ones (`x = 5; print(type(x))` → `0`). CPython prints
  `<class 'int'>`. This is a general gap in the compiled path's type-object model
  (no printable builtin type handle exists; `mojo_type_of` / `mojo_read_type_tag_safe`
  only know struct tags and run-time classes), not a dyn-word defect. Next step:
  decide the builtin type-handle representation (a registered handle per builtin
  kind that `repr` prints as `<class 'NAME'>` and that `type(x) == T` compares
  against), then route `type(x)` for `_dyn_word_locals` names and for scalar
  statics through it, and pin `print(type(i))` in the test.

## Status (2026-12-11 — filed while fixing the dict-arm key arithmetic bug: `for k in <call result>` over a str/int-keyed dict)

Found when the dict arm's key arithmetic was fixed: `for k in d` over a dict whose
key domain is not tracked (a call result) now iterates the runtime keys view, so
each key arrives as a runtime-kinded word. Arithmetic, `print` and `+`/`*` on that
word now dispatch on its kind and match CPython. `len()` and `type()` do not.

**The same gap exists on the LIST arm, with no dict involved** — so it is not a
dict-arm defect.

### Reproduction (on branch work/bug-codegen-dispatched-for-loop-dict-arm)

Shared head (as in test_reg_dispatched_for_loop.py): `Owner.read()` returns
`Reader(self._items).items`, so the loop's iterable has no tracked type.

- `o = Owner([10, 20])`; `for i in o.read(): print(len(i))`
  - CPython: `TypeError: object of type 'int' has no len()`, rc 1.
  - compiled: SIGSEGV (rc 139) inside `mojo_list_len`, called on the int word.
- `o = Owner([10, 20])`; `for i in o.read(): print(type(i))`
  - CPython: `<class 'int'>` twice.
  - compiled: `0\n0\n` (exit 0, wrong value).
- `o = Owner({1: 'x', 3: 'y'})`; `for k in o.read(): print(len(k), type(k))`
  - CPython: rc 1, `TypeError: object of type 'int' has no len()`.
  - compiled: SIGSEGV via `mojo_list_len` (after the dict fix; before it, the
    key was a `char *` and printed `1 49` / `1 51`).

### Expected

`len(x)` and `type(x)` on a word whose kind is only known at run time must ask
the runtime the way `print(x)` and `x + 1` already do (`_dyn_word_locals`, the
boxed word `mojo_list_get_boxed` answers). An int raises the CPython TypeError
for `len`; `type` names the int.

### Root-cause direction (not yet measured)

`len(...)` and `type(...)` lowering (emit_calls.py, the builtin-call dispatch)
treat a `_dyn_word_locals` / boxed word as a list / string without asking its kind.
Find where `len` lowers to `mojo_list_len` for an untyped name and where `type`
lowers to a constant; route both through the kind-aware path the `print` lowering
uses for the same words.

### Next step

1. Read the `len` and `type` builtin lowering in mojo/backend_gimple/emit_calls.py
   and locate the branch taken for a `_dyn_word_locals` name.
2. Make `len` on a runtime-kinded word raise `TypeError` for an int and answer the
   str/list length for the other kinds.
3. Make `type` on a runtime-kinded word answer by kind.
4. Pin both on the list arm (`o = Owner([10, 20])`, `print(len(i))` → TypeError rc 1;
   `print(type(i))` → `<class 'int'>`) and the dict arm, in
   test_reg_dispatched_for_loop.py.

### Done when

`test_reg_dispatched_for_loop.py` passes with the `len`/`type` cases added, and the
three probes above match CPython.
