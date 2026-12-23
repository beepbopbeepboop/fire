# A `bool` returned inside a tuple unpacks as `0` / `1`

`def top(flag): return (None, False) if not flag else ("-", True)`, then `s, o = top(False); print(o)`
prints `0` in a `fire.py build` binary; CPython prints `False`.

Reproducer: `tools/ratchet_cases/mixed_none_str_tuple_unpack.py` (`make ratchet`).
Next step: the returned tuple appends the bool with `mojo_list_append_int` and its
`mojo_list_set_kinds` string does not say the slot is a bool.
