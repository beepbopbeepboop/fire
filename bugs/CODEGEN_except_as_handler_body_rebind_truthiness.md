# CODEGEN except-as handler-body rebind: truthiness reads the forced exception type, not the rebound value

Found 2026-12-13 while measuring the binding shapes named by
`bugs/GIR_selfhost_worklist-part7-part3.md` item 3 (comptime-for targets /
with-aliases / except-handler targets), reference-compiled
(`test_gimple_runner.compile_mojo_to_gimple_exe`) vs CPython on this tree.
PRE-EXISTING and independent of the dict-record staleness class that doc's
fix landed: the record now travels correctly (see below), but the
truthiness consumer never consults it for a handler-bound name.

## What I ran

```python
d = {}
d["f"] = False
d["n"] = None

def probes():
    try:
        raise ValueError("boom")
    except ValueError as e:
        e = d["f"]
        if e:
            print("exc-rebind: truthy")
        else:
            print("exc-rebind: falsy")
        print("exc-rebind-repr:", e)
        if e is None:
            print("exc-rebind-isnone: yes")
        else:
            print("exc-rebind-isnone: no")
    try:
        raise ValueError("boom")
    except ValueError as e:
        v = d["f"]
        e = v
        if e:
            print("exc-chain: truthy")
        else:
            print("exc-chain: falsy")

probes()
```

Measured (identical before and after the part7-part3 fifth-round fix):
`exc-rebind: truthy` (CPython: falsy), `exc-rebind-repr: False` (correct),
`exc-rebind-isnone: no` (correct), `exc-chain: truthy` (CPython: falsy).

The bind itself is measured CORRECT — consuming the caught object in its
own handler answers off the exception (`if e:` truthy, `print(e)` prints
the message, `e is None` no), including when the same name carried a dict
record before the try. Only a handler-BODY rebind of the name (to a dict
read, directly or through a chain) breaks, and only its truthiness.

## Mechanism (measured at the consumer level)

- `_emit_except_handler` (`mojo/backend_gimple/emit_stmts.py`) FORCE-binds
  `var_types[bind_name]` to the exception ctype (`char *` for builtin
  exceptions) for the handler body's extent, saving/restoring the prior
  type around the body. An assignment to the name inside the body does not
  retype it, so reads of `e` keep reporting `char *`.
- `_ensure_bool_cond` (`emit_stmts.py`) takes its `char *` arm
  (`mojo_truthy_cstr`) BEFORE the dict-read-source arm, which is gated on
  `is_word(ctype)` (line ~5240). A rebound `e` holding a bool BOX pointer
  is therefore truth-tested as a C string: non-NULL, non-empty bytes read
  truthy. The read-source record itself is now keyed by the presented
  word (the handler's bound temp) as well as the name — the fifth round's
  `_dict_record_keys` — but no consumer reaches it on this path.
- The repr answers correctly through the slot-reads name second-stage
  lookup, and `is None` correctly through the pointer compare, which is
  why only truthiness (and presumably `not`, unmeasured — it routes
  through the same condition arm) shows the defect.

## Exact next step

Pick with a measurement, in `_ensure_bool_cond`'s consumer order:

1. An assignment inside a handler to the forced name retypes
   `var_types[bind_name]` to the assigned value's type for the rest of
   the body (the existing save/restore around the body already restores
   the pre-handler type afterwards, so this composes). Then the
   dict-source arm is reachable and answers by kind.
2. Or: hoist the dict-read-source arm above the `char *` / pointer arms
   when the operand word carries a record (it is already keyed by the
   presented word). Blast radius to measure: every `char *`-typed name
   bound from a dict read anywhere, not just handlers.

Prove with the program above (all four lines CPython's) plus the
bind-consumers guard in `test_dict_read_source_propagation.py` test 12
(caught-object consumption unchanged), and a byte-identical corpus dump
outside the handler-rebind shape.
