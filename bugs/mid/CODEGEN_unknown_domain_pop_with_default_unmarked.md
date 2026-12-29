# CODEGEN: a with-default `.pop` on an unknown-domain dict answers an UNMARKED word — a 0/NULL literal default reads as None

## Measured (2026-12-29, after the unknown-domain fix landed)

    class Gen:
        def __init__(self):
            self.u = {}

    g = Gen()
    v = g.u.pop('z', 0)          # a MISS: CPython answers the default 0
    print(v is None, v)

CPython: `False 0`.
Compiled (`fire.py build`, same tree): `True 0` — the generic identity arm
(`mojo_none_box_to_null(v) == 0`) reads the answered 0 as None.

The generated C is the typed spelling with a zero-padded default:
`_t4 = mojo_dict_pop_int (_t1, _t2, _t3);` where `_t3` is the lowered `0`.

## Root cause

`_ldm_pop`'s tagged branch requires `val_mixed or dflt_is_none or
gen._word_may_be_box(dflt_val) or cross-domain`. An unknown-domain dict with
an int/bool default in the same domain as the (defaulted) result type is
none of those, so the pop falls to the TYPED arm — and the typed arm's
marking site `_mark_int_dict_read` gates on `gen._dict_val_is_known(ov)`,
which is False here. The result word therefore carries no FLAG_INT_READ, and
`v is None` takes the generic identity arm, which answers True for the bare
0 — the same conflation the no-default arm had before the 2026-12-29
unknown-domain fix (that fix's doc, deleted with it, covers the no-default
shape; this is the with-default sibling).

A second, worse half sits behind it: even a MARKED typed word cannot answer
a HIT on a stored None correctly (a kind-4 slot's raw word IS 0, and the
box-kind arm would say False where CPython says True). The complete fix is
the same shape the no-default arm got: the hit answered by the slot's kind.

## Next step

Route the unknown-domain with-default scalar pop to the TAGGED spelling that
already exists for the cross-domain/None-default shapes:
`mojo_dict_pop_tagged(d, k, boxed_default)` with the default boxed by
`ginf.box_word_value` (the machinery the tagged branch already uses), and put
FLAG_INT_READ on the result word UNCONDITIONALLY — the tagged/boxed
convention says a bare 0 in such a word is a stored value or the answered
default, never None, and a stored None is answered by the shared box (the
reasoning is written at the boxed-`.get` marking site in
`_ldm_get_lookup`: "EVERY boxed read carries FLAG_INT_READ, known value
domain or not"). The `_mark_int_dict_read` call at the tagged branch needs an
unknown-domain sibling, or the marking moves to the branch itself the way the
boxed-get arm marks directly.

Watch the branch's own gate: `dflt_is_none` already routes `d.pop(k, None)`
here, and a None default must stay None (the tagged spelling answers the
caller-boxed default on a miss) — the new routing must not regress that row.

## Test

Ratchet case in `tools/ratchet_cases/`: the miss row above (`False 0`), a
stored-None hit row (`g.u['n'] = None; w = g.u.pop('n', 1); print(w is None,
w)` → `True None` in both engines), a stored-0 hit row (`False 0`), and a
`d.pop(k, None)` row pinned as the guard the gate comment names. Run
`python3 tools/ratchet.py cases -j 1 <name>`.
