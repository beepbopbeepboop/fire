# GIR self-host worklist part 8 part 3: method calls pad the `*extra` slot with literal `0` and shift the defaults

Part 3 of `bugs/hard/GIR_selfhost_worklist-part8.md` (see that doc's SPLIT
line). This part takes the method-call twin of the same defect: a method
declaring `*extra` between defaulted parameters, called with arguments
omitted. Free-function calls are fixed separately (ordinary, by name) and
`-part8-part2` (spread).

## Goal

`_lsmc_pad_defaults` (`mojo/backend_gimple/emit_methods.py:10825-10872`, as
read 2026-12-10) — and any method arg-building/packing arm feeding it —
resolves each omitted slot's default BY PARAMETER NAME, and pads the concrete
`*extra` slot with an empty marked tuple list, never a bare `0`:

- the caller already builds the by-name map `_method_dflt_map`
  (`emit_methods.py:11403-11408`, from `_func_param_defaults[mangled]` at
  lines 11395-11400); the pad loop currently receives only the ordered
  `_method_dflts` list and indexes it by the tail offset `_first_dflt`
  (line 10836, used at lines 10862-10863). Thread the by-name map (or the
  slot-aligned parameter names) into `_lsmc_pad_defaults` instead of adding
  a second lookup beside it.
- the `*extra` slot pads with `gen._rt_call('MojoList *', 'mojo_list_new',
  [])` completed by `ggc._mark_varargs_pack(gen, lst)`
  (`mojo/backend_gimple/emit_calls.py:13530`; `emit_methods.py:48` already
  imports that module as `ggc`), marked AFTER the fills — never the
  `(_pct, '0')` / `('int', '0')` arms at lines 10867-10870 for that slot.

## Measured (2026-12-10, reference `compile_to_gimple(src, do_imports=False)`)

For

    class C:
        def m(self, first=111, *extra, need=222, flag=False): ...

the emitted signature is `C_m (C * self, int64_t first, MojoList * extra,
int64_t need, int64_t flag)`, and:

- `c.m()` generates `C_m (c, _t5, 0, _t4, _t6)` with `_t5 = (int64_t)0`
  (`first` should be `111`), the `extra` slot a literal `0` (should be an
  empty list; a `MojoList *` NULL reads as a one-element/garbage pack
  downstream), `_t4 = mojo_box_from_bool(0)` (`need` should be `222`), `_t6 =
  (int64_t)0`. CPython prints `111/0/222/False`.
- `c.m(7, 8, flag=True)` generates `C_m (c, _t13, _t9, _t12, _t14)` with
  `_t13 = 7`, `_t9` a correctly packed marked `[8]`, but `_t12 =
  mojo_box_from_bool(0)` — `need` is `False`, not its default `222` — and
  `_t14 = 1` correct. CPython prints `7/1/222/True`.

Root cause by reading: `_first_dflt = expected_non_self - len(_method_dflts)`
(line 10836) counts the star slot among `expected_non_self` (4 here) while
`_method_dflts` holds only the 3 defaulted ordinary parameters, so slot 0
(`first`) indexes at `-1` and pads `0`, and every later slot shifts by one.
The `'...'` skip at line 10859 does not fire because the emitted signature
carries the concrete `MojoList *` type, not the sentinel. The second call's
wrong `need` arrives already filled (length matches, so the pad loop is not
entered) — worker first confirms which method arg-building arm fills trailing
keyword-only slots there (`ggc._build_call_args_for_candidate`,
`emit_methods.py:11410-11411`, is the named candidate) and applies the same
by-name rule there if it is the filler.

## Acceptance

Compile-and-run stdout equals CPython's (verified against CPython
2026-12-10) for the program above:

- `c.m()` prints `111/0/222/False`;
- `c.m(7, 8, flag=True)` prints `7/1/222/True`;
- in the generated C, no `C_m` call passes a bare `0` for the `extra` slot
  (stdout equality is the proof; the text check guards a vacuous pass);
- `c.m(7, need=5)` prints `7/0/5/False` — the keyword fill with `extra`
  empty (`need` is keyword-only, so no third positional call exists).

## Done when

New test `test_gir_selfhost_worklist_part8_part3.py` (added by this part),
compile-and-run via `test_gimple_runner.compile_mojo_to_gimple_exe` (the
pattern of `test_dict_slot_read_bug.py:14`): it builds the `C` program with
the three calls under Acceptance and asserts the exact stdout. Run:

    python3 test_gir_selfhost_worklist_part8_part3.py

Pre-fix it is red on the first two calls (measured generated calls above).
Cost: one one-program `gcc -fgimple` build — seconds, well under 8 GB.

## Notes

- Out of scope: free-function calls (ordinary: fixed separately; spread: `-part8-part2`) and
  struct-constructor calls (a separate binding path). If fixing the method
  filler turns out to share a helper with either, land the shared helper
  once and pin both callers — do not copy the by-name lookup into a third
  place (see `CLAUDE.md` on consolidating duplicates).
- The receiver shift (`_recv_shift`, `emit_methods.py:10840`) is existing
  behaviour for `full_param_list` typing; the by-name resolution must compose
  with it for both instance and class-reference (`is_class_ref`) calls — the
  test's instance calls pin the common case.
- The self-hosted probe stays with the hard original (see the hard original's
  Notes, `bugs/hard/GIR_selfhost_worklist-part8.md`); it is not this part's Done-when.
