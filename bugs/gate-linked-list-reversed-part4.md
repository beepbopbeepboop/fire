# Gate: `for` over a self-iterator drives the receiver directly

Split from `bugs/hard/gate-linked-list-reversed.md` (hard — no slot: opus).
Part 4 of 4: iterating the returned `_LinkedListIter` crashed in `copy()`.

## Goal

Driving the returned backward iterator through `_LinkedListIter.__iter__`
(`return self.copy()`) crashed: codegen's `copy()` deep-copies pointer
fields with no NULL guard and walked `curr._prev` past the head node's NULL.
`_gen_for_struct_iter` in `mojo/backend_gimple/emit_loops.py` always called
`iter_fn` to create a new iterator value.

When `__iter__` returns a SELF-iterator — its registered return type names
the same struct, or is the unresolved `int64_t` spelling (e.g.
`_LinkedListIter.__iter__`'s bare `Self.IteratorType` return), and the
struct itself has a compiled `__next__`/`__has_next__` — drive the receiver
directly (`iter_type = struct_type`, `iter_var = obj_val`,
`iter_base = base`) instead of calling `__iter__`. A `__iter__` that
positively resolves to a DIFFERENT registered struct keeps the call
unchanged.

## Acceptance

- `var it = reversed(LinkedList[Int](1, 2, 3)); for x in it: print(x)`
  prints `3 2 1` without crashing.
- `for x in reversed(i)` sums/prints the reversed elements (`6`) without
  crashing.
- A distinct-iterator `__iter__` still routes through the `__iter__` call.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label llrev-part4 -- python3 test_linked_list_reversed_self_iter.py

It passes with `PASS  for loop over a self-iterator drives the receiver
directly` (exit 0); pre-fix the binary crashed walking `curr._prev` past the
head node (or produced wrong output).
