# A set-valued slot of a returned tuple is unpacked as `int64_t`

Status 2026-12-02, found while verifying the stage-2 dump fix. Regression from `c9f9094f1`
("returned-tuple slot kinds are joined across returns").

## Symptom

HEAD cannot build `stage2/mojo`. The C compile of `stage1/fire.ci` fails with:

    ownership_destruct.py:1446: error: cannot convert to a pointer type
        names |= n

Measured: a clean export of `f602ea9` (which contains `c9f9094f1`) fails with these two
errors. A clean export of the parent of `c9f9094f1` (`bef5e4339`), plus the stage-2 fixes from
`f602ea9`, builds and passes the full `myinterpreter.py` dump. The commit is the cause as far
as bisecting by commit shows; reverting it on top of HEAD was not tried.

## Repro (Python reference, seconds)

    def g(node):
        if node:
            return False, {'a'}
        return True, {'b'}

    def f(node):
        names = set()
        c, n = g(node)
        names |= n
        return names

`python3 fire.py --dump t.py` writes `t.ci` in which

    MojoList * g_9f63a2 (int64_t node)         # the tuple is a list of words
    int64_t n;                                 # the set slot is unpacked as a word
    names |= n  ->  ... cannot convert to a pointer type

HEAD still produces this (checked at the current HEAD).

## Mechanism (from reading the `.ci`, not yet confirmed in code)

`g` returns a `MojoList *` whose slots are words. A set is stored as a raw word
(`_t7 = (int64_t)_t8` where `_t8 = (void *)_t4`). The unpack in `f` reads slot 1 as `int64_t`.
The slot-type record (`gen._tuple_slot_types` / `gen._return_slot_types`) is written only on
the typed tuple path in `emit_stmts`, around the `_fk_slots` join (`emit_stmts.py`, the
"same per-slot types" comment), so a word-list tuple gives the unpack no record to read.
That the set slot falls to `int64_t` rather than `MojoSet *` is the part to confirm.

## Next step

1. Confirm which record is missing for `g`: print `gen._tuple_slot_types` and
   `gen._return_slot_types` for `g` in the repro.
2. Fix the unpack so a slot whose value is a set/list/dict/str is read by its ctype, not as
   `int64_t`. Either record the slot types for word-list tuples too, or box the set in the word
   form and unbox it at the unpack.
3. Test: the repro above must compile under `gcc -fgimple`, and `test_gimple_runner` must gain
   a case that prints `len(n)` and `'a' in n` from the unpacked slot. Then rerun
   `bootstrap-stage2-dumps`.

Owner: the lane that landed `c9f9094f1`, which is editing `emit_stmts.py` and `emit_calls.py`
right now, so the fix should go through them.
