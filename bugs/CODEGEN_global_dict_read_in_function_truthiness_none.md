# CODEGEN: a function reading a module-level global bound from a dict read answers truthiness / `is None` off the box's address

## Symptom

A module-level global whose value is a `d[k]` read, consumed by a truthiness
or `is None` test INSIDE A FUNCTION, reads the box's ADDRESS instead of the
value the read produced:

```python
d = {}
d["f"] = False
d["n"] = None
xA = d["f"]
nA = d["n"]

def read_globals():
    if xA:            # CPython: falsy
        print("fn truthy")
    else:
        print("fn falsy")
    if nA is None:    # CPython: yes
        print("fn yes")
    else:
        print("fn no")
    print(xA)         # CPython: False  (this one is CORRECT)
```

Measured 2026-12-14 (reference-compiled vs CPython, this worktree, AFTER the
module-level half was fixed in the part7-part3 fourteenth round):

- `if xA:` inside the function printed `truthy` for the stored `False`
  (CPython `falsy`); `if nA is None:` printed `no` for the stored `None`
  (CPython `yes`).
- `print(xA)` inside the function printed `False` — CORRECT, again hiding
  behind the repr path's name second stage.

The same program read at MODULE LEVEL is correct (fixed by
`_lie_global_window` carrying the records onto the read temp, part7-part3
round 14), a function-local binding of the same read is correct (rounds
3-6), and a same-named LOCAL shadowing the global is correct. This is
specific to a FUNCTION-scope read of a toplevel global.

## Mechanism

An ordering problem, distinct from the temp-key miss the module-level fix
addressed:

- Functions are lowered BEFORE the `_toplevel` body is emitted, so at
  function-lowering time no store-time record exists yet: the toplevel store
  `xA = d["f"]` (which propagates `_dict_read_src` / `_dict_slot_reads` to
  the NAME `xA` via `_note_dict_read_src`) has not run in emission order.
- The per-function state save/restore (`FuncState` in
  `mojo/backend_gimple/emit_infra.py`: `save_func_state` /
  `restore_func_state`) swaps `_dict_read_src` / `_dict_slot_reads` and the
  word marks per function, so the function's scope starts with empty
  records — the global-read temp copy in `_lie_global_window` finds nothing
  under the name and copies nothing.
- The word-keyed consumers then miss exactly as the module-level shape did
  and fall to the plain word compare (`_tN != 0`) on the box's address. The
  repr/stringify name second stage answers correctly, hiding the gap.

This is the same ordering problem `_box_global_names` solves for box
globals: `module_gen._gmp_seed_box_global_names` pre-scans the toplevel
statements and seeds the name set BEFORE any function is lowered, because
a store-time fact cannot reach an earlier-lowered function.

## Exact next step

Seed the global's dict-read facts before function lowering, mirroring
`_gmp_seed_box_global_names`, and consult that seed at the global-read site
when the per-scope record misses:

1. A module-level pre-scan (in `gen_module`, next to
   `_gmp_seed_box_global_names`) over the toplevel statements: a name whose
   LAST toplevel bind is `name = d[k]` (a subscript read the store path
   would record) seeds a persistent global record — the gate payload
   (dict, key) plus the maybe-none / dyn marks the read's word carries.
   ANY later toplevel rebind of the name (const, call, augassign, unpack)
   clears the seed, exactly as `_note_dict_read_src` clears a name record
   on rebind; a name assigned by ANY function body (a `global` store, or a
   store to a where-the-global-wins name) must also clear it, since the
   call-time value is then not the toplevel read's word.
2. At `_lie_global_window` (and only there — the arm already requires the
   name not in `var_types`, so a same-named LOCAL still wins), when the
   per-scope lookup misses, fall back to the seed: copy the gate record and
   marks onto the read temp. Sound for the same reason the module-level
   copy is: after the mutation-consumer fix the consumers answer off the
   WORD, not the record's (dict, key) payload, so the record is a gate;
   the seed's job is only to prove the word the global holds at call time
   is the box that read produced — which the scan's clear rules establish.
3. Pin next to test 21 in `test_dict_read_source_propagation.py` (the
   function-read shapes above, plus guards: the global rebound at toplevel
   after the read, the global assigned inside another function, the
   shadow-local case already pinned module-level). Expected answers are
   CPython's.
4. Byte-compare generated C outside the global-dict-read shape.

Measure before landing: whether the seed needs the clear-on-function-store
rule in practice (a global rebound inside a function is the shape that
decides it) — the scan must not guess on that shape.

## Relation to the part7-part3 chain

Same record family, distinct ordering mechanism, and NOT part of part 7's
closure. Filed from the part7-part3 fourteenth round, which fixed the
module-level read (`CODEGEN_global_dict_read_truthiness_box_address`,
deleted with its fix) and measured this function-read remainder still
wrong in the same program.
