# CODEGEN: a `None`-held local beside an unproven binding keeps a half-boxed word

**State: OPEN, found 2026-12-11.** The `None`-in-a-local family was re-measured
on master while rescuing the `CODEGEN_a_none_held_...` work; the scalar and
container shapes are fixed (see below), this shape is not.

Repro (compiled vs CPython, via `test_gimple_matches_cpython`):

    def f(x):
        return x

    def main():
        n = None
        if len("ab") > 5:      # not taken: n stays None
            n = f(1)           # a call this compile cannot type
        print(n in [1, None])
    main()

- CPython: `True`
- compiled: `False`

The same program with `n = 1` (a literal) or `n = [1]` (a container literal)
prints `True`; both of those are box-holding words now. The unproven binding (a
call whose return type the compiler cannot prove) leaves the name OUT of
`mixed_value_locals`, but the read side is still marked boxed/tagged: the
`None` store goes through the ordinary word-bind arm, which flattens the shared
None box to its bits — the bare word 0 — and then marks the name
boxed/tagged (`emit_stmts`/`stmts_shared`'s `_word_bind_box` path). The
membership lowering then takes the word-aware `mojo_in_dispatch_int` (its box
fact says so) with a needle word of 0, which is classified as the INTEGER 0:
`0 in [1, None]` is False, where the value was None and `None in [1, None]` is
True.

Cause, precisely: `emit_infra.mixed_value_locals` boxes `None` beside a
provable scalar and beside a provable container, but its `{'none'}` arm
excludes any name with an UNPROVEN binding (`_n not in unproven`). The reason
is the declaration pass, not the reads: the local's C slot is chosen
first-decl-wins, and for `n = None; n = f()` the pre-pass cannot prove the
second kind, so (with the call's binding first) the name can be declared a
container/pointer while the None store is a box. Until the declaration is
forced to the `int64_t` box for these names, making the name box-holding would
give it a box store into a pointer slot on that ordering.

Exact next step:

1. Make the local-declaration inference treat `None` + an unproven binding as
   the `int64_t` box (the `mixed_box_name` question asked during declaration,
   not only during emission), so the slot is never declared a pointer for a
   name that also stores `None`.
2. Then include `_ks == {'none'}` names in `mixed_value_locals` regardless of
   `unproven` (the two existing arms' shape), leaving the `{'none'}`-only
   exclusion for module globals and annotated locals. That makes the None
   store `mojo_box_none()` directly and removes the stale box fact on the
   flattened word.
3. Re-measure this repro (both branch directions), and
   `n = None; n = f(); print(d[n])` for the dict-key path. The scalar and
   container tests in `test_gimple_runner.py`
   (`test_none_held_in_a_reassigned_local_is_a_needle_by_value`,
   `test_none_held_in_a_reassigned_local_keys_a_dict_by_value`,
   `test_none_held_in_local_with_if_join_is_none_needle`) are the regression
   net, and the new case belongs beside them.

## Done when

`test_gimple_runner.py::test_none_held_beside_an_unproven_binding_is_a_needle_by_value`
passes: the repro, both directions of the if, the reverse binding order, the
`d[n]` key path, a bool-typed call, and the struct-pointer binding that keeps
its pointer slot.

## What landed for this family (2026-12-11)

A local bound to `None` beside a provable scalar or container is a box-holding
word: the None store is the shared None box, the other store is that kind's box
(a container is its bare pointer word), and every read dispatches on the
runtime kind. So `n in ["a", 1]`, `n in s`, `n in d` and `d[n]` answer by VALUE
on both paths of an if/while/try join. `mojo_dict_key_word` spells the None
box as a static sentinel that every dict probe recognises by address (the
keykind-3 None-key domain), and `_dict_remove_slot` hashes a keykind-3 slot
with the same `_ik_hash(0)` its probe uses (it used `_str_hash` of the empty
lazy key, so a present None key became unreachable after any other entry was
removed). Pinned by the two tests named above.
