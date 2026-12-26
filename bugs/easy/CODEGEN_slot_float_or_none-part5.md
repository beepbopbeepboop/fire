# CODEGEN: an attribute that is only ever assigned from outside its class

**Area:** exact-solve modelling of an attribute store whose target is not a
`self.<field>` inside the class. Split from
`bugs/hard/CODEGEN_slot_float_or_none.md` (hard — no slot: opus), section 2, the
attribute-set-from-outside bullet.

## Goal

An attribute that a class never stores itself, but that code outside sets to a float
and a method reads, is cut to an int. Measured program:

    class C:
        def get(self):
            return self.n
    c = C()
    c.n = 2.5
    print(c.get())
    c.n = 3
    print(c.get())

CPython prints `2.5` and `3`; compiled prints `2` and `3`.

Cause: `_Summarizer._declare_struct` in `mojo/tsolve/summarize.py` builds
`cs.field_vars` from class-body `VarDecl`s and `_self_field_targets(m.body)` only.
No method of `C` stores `self.n` and there is no class-body declaration, so `n` is
not a field of `C`; the top-level `c.n = 2.5` store flows through
`_member_target_var` to nothing, and the `self.n` read in `get` has no field type.
The slot is left open and keeps the old `int64_t` type.

Next step: when `_assign` handles a `MemberExpr` target whose receiver's class is
known and unique (in the summarizer's scope or the exact scan's class table), register
the missing field variable on that class and flow the assigned value into it; make
`self.n` / `obj.n` reads find it. Keep the store unmodelled (conservatively open) when
the receiver class is ambiguous, and keep duplicated class definitions (`unique` false)
untouched.

## Acceptance

- The program above prints `2.5` and `3` in the whole-program and per-file builds.
- A method that returns an externally-set attribute still works when only ints are
  assigned, and an external store on an unknown-class receiver does not mis-type a
  declared field.

## Done when

Run this one quick test:

    python3 tools/memslot.py --gb 8 --label slot-float-or-none-part5 -- \
      python3 test_codegen_slot_float_or_none.py part5

It currently prints `2` and `3` where CPython prints `2.5` and `3`; it must exit 0.
