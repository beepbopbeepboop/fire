# GIR self-host worklist part 8 part 2: spread calls to a `*extra` callee without `**kwargs` misbind the defaulted slots

Part 2 of `bugs/hard/GIR_selfhost_worklist-part8.md` (see that doc's SPLIT
line). This part takes the calls that contain a `*` or `**` spread against a
callee declaring `*extra` (with keyword-only parameters after it) but no
`**kwargs`. Ordinary no-spread calls (by-name binding of a `*extra`-then-keyword-only
callee, `_pack_vararg_trailing_params`) are fixed separately; method calls are
`-part8-part3`.

## Goal

A spread call to such a callee binds its slots by name, exactly as
`_bind_vararg_spread_call` already does for a callee declaring BOTH `*args`
and `**kwargs` (`mojo/backend_gimple/emit_calls.py:13563`): positional prefix,
then spread elements, then the pack, then keyword-only defaults — with every
omitted fixed parameter taking its own declared default.

## Measured (2026-12-10, reference `compile_to_gimple(src, do_imports=False)`)

For `def g(name, retries=3, *extra, verbose=False)` (no `**kwargs`):

- `g("a", **{"verbose": True})` generates `g (_t1, _t7, _t6, _t9)` with
  `_t7 = (int64_t)(void *)_t2` where `_t2 = mojo_dict_new()` — `retries`
  receives the forwarded dict's bits — `extra` is a correct empty
  `mojo_list_new()`, and `verbose` is literal `0`: the written `True` (stored
  in that dict) is lost. CPython: `retries=3, extra=(), verbose=True`.
- `g("a", *[])` generates `g (_t1, _t4, _t3, _t5)` with `_t4 = (int64_t)0` —
  `retries` padded with `0` instead of its default `3` — `extra` a correct
  empty marked list, `verbose` `0` (False by luck). CPython: `retries=3`.

Arms by reading (as of 2026-12-10; confirm which one emits the `retries` temp
before editing — a one-line trace in `_lnc_pad_args` settles it):

- `_bind_vararg_spread_call` refuses at `emit_calls.py:13601-13602`
  (`if _kwslot < 0: return None`) — it owns only the both-variadic shape;
- `_pack_vararg_trailing_params` returns unchanged on `call_has_spread`
  (`emit_calls.py:13834`);
- the call then falls to `_bind_spread_vararg_call` (`emit_calls.py:14155`,
  whose default arm at lines 14274-14280 already looks up defaults BY NAME —
  so either it returns `None` here or its `_pdefs_for` table is empty under
  the keys it tries), and/or to the padding loops: `_lnc_pad_args`
  (`emit_calls.py:14902`), whose `_dv` comes from the tail index
  `_pos - _first_dflt` (lines 14929, 14995-14996) while the by-name dict
  `_dflt_by_pos` built at line 14922 is never consulted for `_dv`, and its
  statement twin in `mojo/backend_gimple/emit_stmts.py:7545,7574-7575`
  (`_n_req = len(expected_params) - len(_dflts)`).

## Acceptance

Compile-and-run stdout equals CPython's (expected text verified against
CPython 2026-12-10) for `def g(name, retries=3, *extra, verbose=False)`:

- `print(g("a", **{"verbose": True}))` prints `a/3/0/True/None` — `retries`
  is `3`, not dict bits; `verbose` is the forwarded `True`;
- `print(g("a", *[]))` prints `a/3/0/False/None`;
- the bare-statement form `g("a", *[])` (result discarded, prints inside
  `g`) prints `a/3/0/False` — the statement twin must not reintroduce the
  `0` pad;
- in the generated C for both spread shapes, no integer `retries` slot is a
  bare `0` or a cast of a dict/list temp (stdout equality is the proof; the
  text check is a guard against a vacuous pass).

## Done when

New test `test_gir_selfhost_worklist_part8_part2.py` (added by this part),
compile-and-run via `test_gimple_runner.compile_mojo_to_gimple_exe` (the
pattern of `test_dict_slot_read_bug.py:14`): it builds the three programs
above and asserts the exact stdout listed. Run:

    python3 test_gir_selfhost_worklist_part8_part2.py

Pre-fix it is red (measured generated calls above). Cost: three one-program
`gcc -fgimple` builds — seconds, well under 8 GB.

## Notes

- Fix ONE arm-path, whichever the trace shows actually pads these slots:
  either generalise `_bind_vararg_spread_call` to `_kwslot < 0` (its
  `_slot_pair` at `emit_calls.py:13687` is already by-name; the tail loop at
  line 13739 and the dict append at line 13755 need the no-`**kwargs` form
  `_bind_spread_vararg_call` uses at line 14231), or fix the arm taken today
  plus `_lnc_pad_args`'s tail lookup. In `_lnc_pad_args`, replace the
  `_first_dflt` indexing with the by-name dict it already builds, and make a
  concrete star slot pad with an empty marked list
  (`gen._rt_call('MojoList *', 'mojo_list_new', [])` completed by
  `_mark_varargs_pack`, `emit_calls.py:13530`, AFTER any fills) — never the
  `('int', '0')` / `(_pct, '0')` arms at lines 15011-15014 for that slot.
  Apply the identical correction to the statement twin
  (`emit_stmts.py:7587-7592`) if the bare-statement shape reaches it.
  Per `CLAUDE.md`, consolidate: do not leave a second spread binder beside
  the generalised one.
- Out of scope: ordinary no-spread calls (fixed separately, by name), method calls
  (`-part8-part3`), and spreads against a both-variadic callee, which already
  bind correctly (`params/30`'s `configure("g", *[9, 8], **{"x": 1})`).
- The self-hosted probe stays with the hard original (see the hard original's
  Notes, `bugs/hard/GIR_selfhost_worklist-part8.md`); it is not this part's Done-when.
