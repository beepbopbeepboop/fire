# Gate: reversed(struct) dispatches to __reversed__

Split from `bugs/hard/gate-linked-list-reversed.md` (hard — no slot: opus).
Part 1 of 4: `for x in reversed(linked_list)` silently iterated FORWARD.

## Goal

`_lower_builtin_reversed` in `mojo/backend_gimple/emit_calls.py` had no arm
for a struct argument, so `reversed(struct)` fell through unchanged and the
consuming `for` drove the struct's `__iter__` instead of its `__reversed__`.

Add the dispatch arm for a struct that has its own `__reversed__` method
(registered in `gen._struct_method_signatures` under key
`(_sms_key(base, '__reversed__'))`), preferring the ref-self overload
(`self_owned=False`) so `reversed(x)` does not consume `x`. Only dispatch when
the chosen overload's `ret_type` names a materialized struct OTHER than the
container itself (the iterator struct, present in `gen.struct_field_types`).

## Acceptance

- `for x in reversed(linked_list)` drives `LinkedList.__reversed__` (not
  `__iter__`), returning the iterator struct rather than the list itself.
- The ref-self `__reversed__` overload is preferred over the owned one.
- A same-struct return still falls through to the container protocol, as
  before.
- The new pin `test_linked_list_reversed_dispatch.py` prints the reversed
  element order for a struct whose `__reversed__` returns an iterator.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label llrev-part1 -- python3 test_linked_list_reversed_dispatch.py

It passes with `PASS  reversed(struct) dispatches to __reversed__` (exit 0);
before the fix `reversed(Countdown(3))` does not dispatch to `__reversed__`
and the program fails to produce `3 2 1`.
