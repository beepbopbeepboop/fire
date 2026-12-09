# CODEGEN: a bytes element of a SET reprs as an int (the emitted repr reads the slot's never-written `val_i`)

Status: open, measured 2026-12-08 on `work/bug-gir-selfhost-compiled-output-diverge-2`
while verifying the `_SetSlot`/`MojoList` shrink (that shrink is NOT the cause —
it moves `seq`'s offset only; `val_i`/`val_s` keep their offsets, and
`mojo_set_add_bytes` never wrote `val_i` before it either). Sibling of the
dict-key bug fixed by the landing that added `test_gimple_runner.py`'s
`gimple_dict_key_slot_keeps_the_key_object`: there a bytes key's DOMAIN lost
its object on the dict-key side; here a bytes SET element loses its kind
entirely on the repr side.

## What was run

```
def main():
    s = {b'a', b'b'}
    print(s)
```

- `python3 fire.py run .tmp/byteset_probe.mojo`  -> `{b'a', b'b'}` (CPython semantics)
- `python3 fire.py --jit  .tmp/byteset_probe.mojo` -> `{0, 0}`          (DIVERGES)

## What was seen

The emitted `_mojo_repr_set` (the template in `mojo/backend_gimple/module_gen.py`,
`static char * _mojo_repr_set (MojoSet *)`) has no tag-2 arm:

    char *_s = s->slots[_i].tag == 1
        ? mojo_repr_str(s->slots[_i].val_s)
        : (s->slots[_i].tag == 3 ? strdup("None") : mojo_repr_int(s->slots[_i].val_i));

A tag-2 (bytes) slot falls into the `mojo_repr_int(val_i)` arm — and
`mojo_set_add_bytes` (runtime/fire_runtime.c) never writes `val_i`, so an
inline bytes slot's `val_i` is an UNINITIALIZED malloc word (measured as 0 on
fresh pages; after `_set_grow` the replay stamps tag!=0 slots' `val_i` to 0,
so a grown bytes set prints `{0, 0, ...}` deterministically). The element's
own content IS in the slot: `val_s` holds its NUL-terminated copy (the same
lossy storage `mojo_set_val_bytes` re-materializes a `MojoBytes` from).

Two other compiled readers of a tag-2 slot disagree with each other and with
the interpreter:

- the runtime's word-path set repr (the `mojo_is_registered_set` arm of the
  str()/print renderer in fire_runtime.c): `tag == 0 ? mojo_repr_int(val_i)
  : mojo_repr_str(val_s)` — a bytes element prints as a quoted STR (`'a'`,
  not `b'a'`);
- `mojo_set_print` (debug): prints `"%s"` of `val_s` — no `b''` spelling.

## What was expected

`{b'a', b'b'}` from both engines, as the interpreter (real Python bytes) gives.

## Exact next step

1. Give the emitted `_mojo_repr_set` a tag-2 arm that renders the slot's own
   `val_s` copy as bytes: `mojo_bytes_repr(mojo_bytes_from_cstr(sl->val_s))`
   (both functions exist; `mojo_set_val_bytes` already does exactly this
   re-materialization, and embedded-NUL truncation is the slot storage's
   documented lossiness, so the cstr round-trip adds none).
2. Align the runtime's word-path repr arm and `mojo_set_print` the same way,
   so all three compiled readers agree.
3. Pin with a `test_runtime_diff.py` corpus case (`print({b'a', b'b'})` — the
   corpus has NO bytes-in-a-set case today, which is why this lived) and a
   `test_gimple_runner.py` case for the emitted template.