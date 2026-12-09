# CODEGEN: a dict slot loses the key's OBJECT/domain for BOOL, BYTES and a BOXED integer key

Status: open, measured 2026-12-08, split out of the now-closed round that made
`for k in d` bind the key OBJECT (the fix is the commit that added
`test_gimple_runner.py`'s `gimple_dict_iteration_yields_key_objects`). Every
view (`d.keys()`, `d.items()`, `sorted(d)`, `for k in d`) now agrees with every
other about what a key is — but the SLOT only carries an object/domain for
str, int and tuple keys. Three shapes do not, all measured on that round:

- `{True: 'x'}` reads its key back as `1`. CPython keeps the last key OBJECT
  (`{1: 'a', True: 'b'}` is ONE entry keyed `True`) and prints `[True]`; this
  prints `[1]`. `_dict_set_ik` files a bool key under `keykind == 2` with
  `ikey == 1`, so the bool-ness is gone.
- A bytes key's view yields its TEXT: `{b'x': 1}` gives `['x']` where CPython
  prints `[b'x']`. The slot's `keykind == 1` domain has its content key but no
  object, so `mojo_dict_keys` falls to
  `mojo_list_append_str_kinded(_slot_key(sl))`.
- A BOXED integer word used as a key files a TEXT entry. `mojo_list_get_boxed_tagged`
  boxes the integer 0 (a `'v'` box) and leaves any other int bare; a `'v'` box
  is pointer-shaped, so `_kw_kind` classifies it `_KW_STR` and the store lands
  in the str domain. Result, inside one dict: the keys `-2, -1, 1, 2, 3` are
  integer slots and `0` is the string `'0'` —
  `[(-2, -20), (-1, -10), (1, 10), ... ('0', 0)]`.

Measured (each is a one-file `tools/pydiff.py` run):

    def main():
        d = {True: "x"}
        print(list(d.keys()))          # CPython [True]     compiled [1]

        b = {b"x": 1}
        print(list(b.keys()))          # CPython [b'x']     compiled ['x']

        squares = {}
        for i in range(-2, 4):
            squares[i] = i * i
        e = {}
        for k in squares.keys():
            e[k] = k * 10
        print(sorted(e.items()))
        # CPython [(-2, -20), (-1, -10), (0, 0), (1, 10), ...]
        # compiled [(-2, -20), (-1, -10), (1, 10), ... ('0', 0)]

All three are PRE-EXISTING: the third reproduces with `for k in
squares.keys()`, which the closing round did not touch (the same boxed-0 word
reaches it from the `keys()` view). The closing round only made the shape
reachable from `for k in d` too.

Next step:
1. Bytes: the `keykind == 1` store path should record the `MojoBytes` object
   in the slot the way a tuple key does (`_DictSlot.keyobj`, set by
   `_dict_note_key_object` from the `_KW_CONT` setter arm in
   runtime/fire_runtime.c), so `mojo_dict_keys`/`mojo_dict_items` append a
   bytes object. They already check `keyobj` FIRST.
2. Bool: the slot needs a bool MARKER, because the word is the same `1` an
   int key has. Either a `keybool` flag beside `keykind` (set by
   `mojo_dict_set_bool_kw`'s `_KW_INT` arm) that `mojo_dict_keys` /
   `mojo_dict_items` / `_slot_key_kind` consult, or a `keyobj` holding the
   shared bool box — the flag is cheaper and keeps `_ikey_lazy`'s promise that
   an integer key allocates nothing.
3. Boxed int: `_kw_kind` must recognise a `'v'`/`'i'` int box and hand the
   callers its PAYLOAD (`_int_slot_word` already does exactly that extraction),
   so the store takes `_dict_set_ik` instead of the strcmp path. A zero int
   key then stays one entry with the other integer keys.
4. All three are the one rule "the slot keeps the key OBJECT and its domain",
   so cover them with one `test_gimple_matches_cpython` case in
   `test_gimple_runner.py` beside `gimple_dict_iteration_yields_key_objects`.

## Done when

A `test_gimple_matches_cpython` case comparing, against CPython, the three
programs above (`list({True: 'x'}.keys())`, `list({b'x': 1}.keys())`, the
boxed-0 key store) passes, and `tools/pydiff.py` on that file is OK.
