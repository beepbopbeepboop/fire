# CODEGEN: an unknown-domain `.pop` takes the typed path — a miss answers 0 instead of raising, and a stored 0 reads as None

## Measured (2026-12-29)

Found while fixing the four items of
`bugs/mid/CODEGEN_dict_read_of_zero_is_none_remainder` (that doc is deleted
with its fix; this cluster was OUTSIDE its claimed scope — its Status only
claims `.pop`/`.setdefault` fixed on a dict KNOWN to hold ints or bools).

    class Gen:
        def __init__(self):
            self.u = {}
            self.u['a'] = 0

        def miss(self, g):
            v = g.u.pop('z')                # CPython: KeyError: 'z'
            return 'no-raise', v

        def pop_look(self, g):
            v = g.u.pop('a')
            return v is None, v

        def sd_look(self, g):
            v = g.u.setdefault('b', 0)
            return v is None, v

    g = Gen()
    print(g.miss(g))
    print(g.pop_look(g))
    print(g.sd_look(g))

CPython: `miss` raises `KeyError: 'z'` (exit 1); `pop_look` -> `(False, 0)`;
`sd_look` -> `(False, 0)`.
Compiled (same tree, `fire.py build`): `miss` -> `('no-raise', 0)` exit 0;
`pop_look` -> `(True, 0)`; `sd_look` -> `(True, 0)`.

## The two symptoms

1. **A miss silently answers 0.** `d.pop(k)` with NO default on a dict whose
   value domain is UNKNOWN lowers in `_ldm_pop` (mojo/backend_gimple/
   emit_methods.py) to `mojo_dict_pop_int(d, k, 0)` — the typed getter with a
   padded 0 default (the generated C: `_t3 = mojo_dict_pop_int (_t1, _t2, 0);`)
   — where CPython raises KeyError. A program that relies on the raise (a
   `try`/`except KeyError`, or the exit status alone) sees a wrong exit 0 and
   a wrong value.
2. **A stored 0 reads as None.** The popped word is the raw slot word and
   `v is None` on it takes the generic identity arm (`mojo_none_box_to_null(v)
   == 0`), which answers True for the stored 0. The known-domain dict is
   fixed (FLAG_INT_READ via `_mark_int_dict_read`); the unknown domain is not
   marked — and marking it would NOT be enough either: a stored `None` is a
   kind-4 slot the typed pop getter answers with the bare 0, conflated with
   the integer 0, exactly the conflation the boxed `.get` read exists to
   avoid.

## The fix shape (the `.get` precedent)

`_ldm_get_lookup`'s no-default read on a scalar/unknown domain is the BOXED
read (`mojo_dict_get_boxed*`: a hit answered by the slot's own kind, a miss
the shared None box), every such word carries FLAG_INT_READ, and the None
test asks only the box kind (`_lbt_is_int_dict_read`). `.pop`/`.setdefault`
need the same shape on the unknown domain:

* a pop with no default that RAISES on a miss (KeyError — check the runtime
  first: grep `mojo_dict_pop` in runtime/fire_runtime.c for a raising/boxed
  variant before adding one; the defaulted pop already has the raise shape
  the no-default one lost),
* a hit answered by the slot's kind (a kind-4 slot answers the None box, so
  `d.pop('n') is None` is True for a stored None and False for a stored 0),
* FLAG_INT_READ on the result word, so the box-kind arm answers the None test
  (`every_binding_is_dict_read` already accepts `pop`/`setdefault` bindings,
  and `_get_bound`'s binding walk only accepts `get` — extend it to the two
  names the flag's own marking sites cover).

## Test

Add the three functions above to `tools/ratchet_cases/` (or extend
`dict_get_stored_zero_is_not_none.py`, whose header already covers the
family) and run `python3 tools/ratchet.py cases -j 1 <name>`; the miss row
must raise in BOTH engines (the ratchet compares exit code and stdout).