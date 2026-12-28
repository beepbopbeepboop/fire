# CODEGEN: a bytes dict key stored through an untyped variable is keyed by its repr TEXT, unreadable by the bytes-literal read

Found 2026-12-28 while fixing the tuple-dict-key gap of the self-host
dump-match work's compiled-path gaps (tuple dict keys through untyped
variables). The tuple case is fixed; BYTES keys through the same word path
are a separate, pre-existing domain mismatch — verified identical before and
after that fix, so it is this doc's.

## What was run

```python
def store_word(d, k, v):
    d[k] = v

def main():
    db = {}
    store_word(db, None, 'nx')   # forces the word slot (mixed kinds)
    store_word(db, b'bk', 'bv')
    print(db[b'bk'])             # CPython: bv

main()
```

Compiled (GIMPLE backend), on the fixed tree AND on a clean HEAD snapshot:

    Unhandled exception: KeyError: b'bk'

CPython prints `bv`. The isolated bytes-only shape (every call site passes
bytes, so inference types the parameter `MojoBytes *` and the store lowers to
the typed `mojo_dict_set_bytes_str`) works — the mismatch needs the word
slot, which mixed-kind call sites force.

## Why

Three key spellings for one bytes value:

* the TYPED bytes path stores under the keykind-1 domain (`mojo_dict_set_bytes_*`,
  the slot's `keyobj` holding the bytes object; `_dict_slot_key` renders it
  back through `mojo_bytes_repr`);
* the WORD path (`_kw_kind`'s bytes arm, and `mojo_dict_key_word` ->
  `mojo_cstr_or_int_str` -> `mojo_bytes_repr`) stores the repr TEXT `b'bk'`
  in the plain str domain;
* the bytes-LITERAL read (`db[b'bk']`, statically bytes-typed) probes the
  keykind-1 domain — which the word-path store never wrote.

So the store and the read disagree on the domain. (The item-3 fix made the
word path's spelling CONSISTENT with itself — `_kw_kind`'s bytes arm produces
the same repr text `mojo_dict_key_word` always did — but the typed read was
never in the text domain to begin with.)

## Expected

CPython's `bv`: one bytes key, keyed by content, readable by both spellings.

## Exact next step

Make the word path join the keykind-1 domain instead of inventing a text
spelling:

1. `_kw_kind` (runtime/fire_runtime.c): the `mojo_is_registered_bytes(kw)`
   arm must NOT return fresh repr text — bytes keys need the typed path's
   storage. Check how the typed bytes-key store records (keykind 1 +
   `_dict_note_key_object(d, ck, 1, kw)` sharing the bytes object) and give
   the `_kw` twins' CONT arm a bytes case that stores into keykind 1 — or,
   simpler, have `_kw_kind` route bytes words to a `mojo_dict_set_*_bytes_kw`
   spelling if one exists (`mojo_dict_set_bytes_*` are the typed stores; a
   word-key twin may need adding — the `_kw` family's own comment names
   "a MISSING arm at every site" as the failure mode to avoid).
2. `mojo_dict_key_word`'s bytes handling (via `mojo_cstr_or_int_str` ->
   `mojo_bytes_repr`) must agree with whichever domain the store lands in;
   today's repr-text spelling is the odd one out.
3. Test: the program above (word slot forced by a mixed call site) plus the
   isolated typed shape (must keep working), each compared with CPython; pin
   as a `tools/ratchet_cases/` entry. Also check the None-box and str-box
   arms are unaffected (item 3's fix pinned those domains —
   `test_dict_tuple_key_word.py` is the regression net).