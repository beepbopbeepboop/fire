# CODEGEN: a `None` read out of a dict loses its identity when passed to an untyped parameter

Found 2026-12-14 while measuring the dict-read ESCAPE path for the GIR
part 7 chain's dict-read record propagation (eleventh round). Pre-existing:
the same program answers False before and after that round's
`_box_escaping_dict_slot_read` fix.

## What I ran

A pydiff program (`tools/pydiff.py`, reference-compiled vs CPython):

```python
def take_none(x):
    print(x is None)

d = {"n": None}
take_none(None)            # CPython True
n = None
take_none(n)               # CPython True
take_none(d["n"])          # CPython True
```

## What I saw

```
True
True
False        <- the dict read
```

The compiled C for the failing call:

```
_t13 = mojo_dict_subscript_boxed (_t11, _t10);
_t14 = mojo_box_int (_t13);          # <-- flattens the kind-'n' box to its bits (0)
take_none_9f63a2 (_t14);
```

and the callee's body is `mojo_word_is_none(x)` over the flattened word,
which answers False for the plain integer 0. The `None` literal and the
local `None` reach the parameter as the box itself (no `mojo_box_int`), so
they answer True.

## What I expected

CPython's answer: `None is None` is True for all three call shapes. The
box's kind must survive the argument boundary the same way a `bool` and a
`double` read out of a dict now do (both print correctly through an untyped
parameter after the part7-part3 round: `False` and `0.5`).

## Exact next step

The `mojo_box_int` is `_to_int64`'s may-be-box arm
(`mojo/backend_gimple/emit_infra.py`, `_to_int64`), reached from the
argument coercion of `_emit_call`. Two candidate fixes, both at the
argument boundary, not in the callee:

1. A plain-word parameter that the callee reads through `mojo_word_is_none`
   should keep a `None`-kind box: reuse the `mojo_unbox_keep_none_bool`
   spelling `_emit_call` already has for `_keep_none_unbox_vals` tuple slots
   (or register the dict-read box in `gen._tagged_call_arg_vals` /
   `_keep_none_unbox_vals` where the escape is built), or
2. `_to_int64` should not flatten a box whose runtime kind is `None` for a
   parameter the callee will identity-test; the callee's `_cur_untyped_params`
   `is None` path is already `mojo_word_is_none`, so the input word only has
   to stay the box.

Do not change `mojo_box_int`'s int result: it is the correct truncation for
every arithmetic consumer. The bug is choosing it for a value that is
escaping *as the value*, not for an arithmetic operand.

Pin suggestion: extend test 19 in `test_dict_read_source_propagation.py`
(the escaping-read case) with the `take_none(d["n"])` line once the fix
lands — it is deliberately not in that pin today because it fails for this
separate mechanism.
