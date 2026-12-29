# CODEGEN: a dict read of 0 is still None in four places (compiled path)

## Status (2026-12-29)

Fixed: `.get`/`.get(k, None)`/`.get(k, d)`/`.setdefault`/`.pop` on a dict KNOWN
to hold ints or bools, compared directly, through a local, or through a return
(`tools/ratchet_cases/dict_get_stored_zero_is_not_none.py`). The fact is
`FLAG_INT_READ` (`mojo/middle/valueinfo.py`), set in
`emit_methods._mark_int_dict_read` and read by
`emit_exprs._lbt_is_int_dict_read`.

Still wrong, each measured with a dict `{'a': 0}`:

1. **Unknown value domain.** `self.u = {}; self.u['a'] = 0`, read through an
   untyped parameter (`v = gen.u.get('a'); v is None`) answers True. The
   self-built compiler's own unannotated `dict` attributes are this shape.
2. **Field.** `g.slot = g.d.get('a'); g.slot is None` answers True. A miss
   stored the same way into a field `__init__` does not declare prints an
   address instead of `None` (the second half predates the fix).
3. **Module global.** `top = M.get('a')` at toplevel, then `top is None` inside
   a function, answers True.
4. **`x: int` parameter** handed a missing read: `x is None` folds to False
   (`_lbt_proven_int_is_none`). The annotation is wrong in the source, but
   CPython still answers True.

### Plan

The cause in 1-3 is that `emit_exprs._lbt_boxed_none_compare` asks "None box OR
word 0" of any `.get`-bound word it cannot prove is an int read.

* 1: make every path that stores None or a NULL pointer into a dict record slot
  kind 4 (audit the `mojo_dict_set_int` call sites in
  `mojo/backend_gimple/emit_*.py`: a pointer-typed or `_word_is_refs_none`
  value must go through a setter that records kind 4 when the word is 0). Then
  a boxed get never answers None as the bare 0, and the `== 0` half can go for
  every boxed get (`gen._dict_get_boxed_temps`), known domain or not.
* 2: classify a field store of an int-read word in `ginf._field_store_classes`
  so the member arm of `_lbt_boxed_none_compare` asks only the box kind.
* 3: record in `module_gen` the globals whose every write is a dict read, and
  accept them in `_lbt_is_int_dict_read` (today it asks only the current
  function's bindings).
* 4: do not fold a parameter that some call site passes a boxed word
  (`param_none_default_word_names` is the existing shape).

Tests: extend the ratchet case above with one function per item, then
`compile_stdlib.py` and `tools/gimple_check.py`.

## A separate defect found while measuring

A dict literal in a CLASS BODY is empty at run time:

    class C:
        d: dict[str, int] = {'a': 0, 'b': 2}
    print(len(C.d), C.d['b'])      # CPython: 2 2; compiled: KeyError: 'b'

The generated module init is `_classattr_C__d = mojo_dict_new();` with no
stores (reproduced on master b05647ebe). Next step: find the class-attribute
initialiser in `mojo/backend_gimple/module_gen.py` and lower the literal's
entries there.
