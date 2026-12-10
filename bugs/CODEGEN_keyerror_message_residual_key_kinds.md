# CODEGEN/RUNTIME: remaining KeyError messages that are not CPython's `repr(key)`

**Status: open, found by reading. Not reproduced.** Filed 2026-12-10 alongside
the str-key fix (`mojo_raise_key_error_str`, which made a str-key miss print
`'x'` and not `x`). Covered by `test_dict_keyerror_message.py`.

The str-domain dict and set raises now go through `_raise_key_error_text`,
which quotes a key unless its text is an int-key block (`_key_is_int_text`).
These raise sites were NOT changed by that fix:

1. **Bytes keys.** `_dict_subscr_slot_bytes` (`runtime/fire_runtime.c`, near
   `mojo_bytes_cstr_key`) raises the key's text bare. CPython's message is
   `repr(bytes)`, i.e. `KeyError: b'x'`. Expected fix: prefix `b` to
   `mojo_repr_str` of the text, through `_raise_key_error_owned`. Not measured.
2. **Struct elements of a set.** `mojo_set_remove_struct` raises the struct's
   TYPE NAME, not its repr. CPython's `set.remove(obj)` names the object's
   repr. The codegen passes the type, not the value, so this needs the repr
   from the codegen side. Not measured.
3. **Word-keyed set removal.** `mojo_set_remove_word` spells its key through
   `mojo_cstr_or_int_str`, bypassing `_raise_key_error_text`, so a str element
   in a word-keyed set is printed bare. Check which domain reaches it before
   deciding. Not measured.

**Exact next step:** write one case per item in `test_dict_keyerror_message.py`
(`d[b"x"]` miss, a struct set `remove`, a word-keyed set `remove` of a str),
diff each against CPython, then fix in order of what reproduces. Item 2 is the
largest; it may need the codegen to pass a repr instead of a type name.
