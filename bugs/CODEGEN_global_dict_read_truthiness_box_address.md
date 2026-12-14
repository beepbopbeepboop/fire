# CODEGEN: a module-level global bound from a dict read answers truthiness / `is None` off the box's address

## Symptom

A module-level (toplevel) global whose value is a `d[k]` read, consumed by a
truthiness or `is None` test AT MODULE LEVEL, reads the box's ADDRESS instead
of the value the read produced:

```python
d = {}
d["f"] = False
d["n"] = None
xA = d["f"]
nA = d["n"]
if xA:            # CPython: falsy
    print("truthy")
else:
    print("falsy")
if nA is None:    # CPython: yes
    print("yes")
else:
    print("no")
print(xA)         # CPython: False  (this one is CORRECT)
print(nA is None) # CPython: True   (this one is WRONG)
```

Measured 2026-12-14 (reference-compiled `test_gimple_runner.compile_mojo_to_gimple_exe`
vs CPython, this worktree):

- `if xA:` printed `truthy` for the stored `False` (CPython `falsy`).
- `if nA is None:` printed `no` for the stored `None` (CPython `yes`), and
  `print(nA is None)` printed `False` (CPython `True`).
- `print(xA)` printed `False` and `print(nA)` printed `None` — CORRECT. The
  gap hides behind the correct repr, exactly as the per-name record gaps did
  before the propagate-or-clear fix.

A function-local binding of the same read is correct (the round-3/4/5/6 fixes
propagate the record to the local name and the local's reads present the name),
and the no-mutation direct shape (`if d["f"]:`) is correct. This is specific to
a MODULE-LEVEL global.

## Mechanism

The store and the read present DIFFERENT words, and only the repr/stringify
consumers bridge them:

- The store `xA = d["f"]` runs `_note_dict_read_src(gen, 'xA', <subscript temp>)`
  (`emit_stmts.py` `_gen_stmt_AssignStmt`, the IdentExpr branch): the read-source
  record (`_dict_read_src`) and the slot-read record (`_dict_slot_reads`)
  propagate to the NAME `xA` (and the word a read of it presents,
  `_dict_record_keys`). So the record IS live under `xA`.
- A read of the global `xA` lowers through `_lower_IdentExpr`'s bare-name
  global-read arm to a FRESH TEMP: `_t30 = _root_globals.xA;`. The word handed
  to the consumers is `_t30`, not the name `xA`.
- The word-keyed consumers query the record by the WORD only:
  - `_ensure_bool_cond`'s truthiness arm: `_dict_read_src.get(_as_str(val))`
    with `val = '_t30'` — MISS (the record is under `xA`).
  - `_lbt_boxed_none_compare`'s None-identity arm: `.get(_as_str(_other))`
    with `_other = '_t30'` — MISS.
  - the `==`-double arm: `.get(_as_str(lv))` / `.get(_as_str(rv))` — MISS.
  Each miss falls through to the plain word compare (`_t30 != 0`), and the
  stored `False`/`None` is a BOX whose address is non-zero — so `if xA:` is
  truthy and `xA is None` is "not None". Generated C for the symptom program:
  `_t30 = _root_globals.xA; _t31 = (int64_t)0; _t32 = _t30 != _t31;` — no
  `mojo_truthy_word` / `mojo_word_is_none` call at all.
- The repr and stringify paths DO bridge the gap: they have a name SECOND STAGE
  (`_dsr.get(ev)` miss → `_dsr.get(_as_str(enode.name))` hit), so `print(xA)`
  / `repr(xA)` / `str(xA)` find the record under `xA` and answer off the word's
  kind. That is why the defect is invisible to the repr and shows only in the
  truthiness / `is None` / `==` consumers.

This is the SAME record family as the part7-part3 mutation-consumer fix
(the consumers answer off the read's word, not a re-read), but a DISTINCT
read-side mechanism: there the record reached the consumer and the consumer
re-read the entry; here the record never reaches the word-keyed consumer at all
because a global read presents a temp the record is not keyed under.

## Exact next step

Two candidate fixes; measure which is cleaner before landing:

1. **Carry the records onto the read temp at the global-read site.** In
   `_lower_IdentExpr`'s bare-name global-read arm (the `_root_globals.<name>`
   lowering), when the name has a live `_dict_read_src` / `_dict_slot_reads`
   record, copy it (and the `_word_mark_dyn` / `_word_mark_maybe_none` /
   `_dyn_word_locals` marks the name carries) onto the fresh read temp, so the
   word-keyed consumers find it under the word they query. Sound because the
   record under the name is accurate for the global's CURRENT value (a rebind
   clears it), and after the mutation-consumer fix the consumers use the WORD,
   not the record's (dict, key) payload, so copying the record as a GATE is
   safe. The temp keys orphan (temps are never re-presented — the same rule
   `_dict_record_keys`' docstring already accepts for a redirect). The guard:
   the copy must fire only for a genuine global read (the name not in
   `var_types` — a same-named LOCAL must still win, exactly as the arm's own
   resolution requires), and a global rebound to a non-read value must have
   cleared the record (mirroring `_note_dict_read_src`'s clear).
2. **Give the word-keyed arms the name second stage the repr path has.** Thread
   the source node (or its name) into `_ensure_bool_cond` and
   `_lbt_boxed_none_compare` and the `==`-double arm, and on a word-miss query
   `_as_str(enode.name)`. More invasive (a signature change across call sites)
   but it makes the three arms consistent with the repr/stringify path's
   existing two-stage lookup.

Option 1 is the more local change; option 2 removes the repr/word-keyed
asymmetry at its root. Either way:

- Pin next to `test_dict_read_source_propagation.py`: a module-level
  `xA = d["f"]; if xA:` / `not xA` / `xA == 0`, `nA = d["n"]; if nA is None:`,
  a same-named LOCAL shadowing the global (the local's record must win, the
  global's must not leak), a global rebound to a plain int then tested (the
  record cleared), and the no-mutation + direct-shape guards. Expected answers
  are CPython's.
- Reference identity: byte-compare generated C outside the global-dict-read
  shape (the change is to the global-read arm / the consumer lookup, so every
  other program's C must be unchanged).

## Relation to the part7-part3 chain

Same record family, distinct mechanism, and NOT part of part 7's closure: the
chain's funcs/26 divergence is the `_callee_has_vararg` FUNCTION shape (the
mutation-consumer fix, landed on this branch, addresses it), not a module-level
global. This doc is filed because the measurement that fixed the consumer re-read
also measured the global-read gap and found it broken; it is its own bug with
its own fix.
