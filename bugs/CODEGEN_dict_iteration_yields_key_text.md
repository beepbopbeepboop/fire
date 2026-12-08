# CODEGEN: `for k in d` yields the key TEXT, so an int-keyed dict disagrees with `d.keys()`

Status: open, measured 2026-12-02, split out of the (now closed) containers
corpus round. `d.keys()` / `d.items()` / `sorted(d)` hand back key OBJECTS —
`mojo_dict_keys` contributes each slot's key under its own kind (`i` for a
`keykind == 2` slot, the None box, the tuple for a container key, the text
otherwise) with a per-slot kinds row, and `gen._dict_key_types` types the
result. Dict ITERATION did not move with them: `_gen_for_dict` lowers
`for k in d` through `mojo_dict_iter_key`, which still returns the key's TEXT.

Measured shape:

    squares = {}
    for i in range(-2, 4):
        squares[i] = i * i
    print(sorted(squares.keys()))   # [-2, -1, 0, 1, 2, 3]   (key objects)
    for k in squares:
        print(k)                    # '-2', '-1', ...        (key text)

CPython prints the integer in both. `_int_keyed_dicts` already names an
ANNOTATED `Dict[Int, V]` local, and `_int_dict_loop_source`
(`emit_loops.py`) uses it to route `d` / `d.keys()` / `d.items()` through the
integer-key runtime entry points (`mojo_dict_items_int`) — but a dict whose
keys the compiler only saw STORED (`squares[i] = i * i`) is not in that set.

Next step: apply the same KEY-DOMAIN table `d.keys()` now uses
(`gen._dict_key_types`, `emit_infra._dict_key_of`) to `_gen_for_dict`'s
`int_keys` decision and to the iterator's key accessor, so a loop over an
int-domain dict binds the integer (a `for` over a STR-domain dict keeps the
text it has always produced). That changes the loop ABI for every dict loop,
so it wants its own round: every consumer of a dict loop target — a dict
lookup key, a stringification, an attribute read — must be checked against
the new kind. The `mojo_dict_order_indices`-based walk and
`mojo_dict_iter_key`'s text spelling stay for the str domain.

Two smaller gaps in the same views, measured on the same round and NOT fixed:

- `{True: 'x'}` reads its key back as `1`: the slot keeps `ikey` with no bool
  tag, so `keys()` cannot tell `True` from `1`. CPython keeps the last key
  OBJECT (`{1: 'a', True: 'b'}` is one entry keyed `True`); the slot has
  `key_from_str` for the same question in the repr domain, and a bool marker
  would be its sibling.
- A bytes key's view yields its TEXT (`['x']` where CPython prints `[b'x']`):
  the slot's `keykind == 1` domain has its content key but no object, the
  same shape the tuple key now answers with `_DictSlot.keyobj`.
