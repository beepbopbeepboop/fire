# GIR self-host worklist part 8 part 1: `_pack_vararg_trailing_params` binds fixed and trailing slots by position, not by name

Part 1 of `bugs/hard/GIR_selfhost_worklist-part8.md` (see that doc's SPLIT line);
part 8 is itself part of the `GIR_selfhost_worklist` parent. This part takes only
the ordinary-call (no spread) path for a callee that declares `*extra` followed
by keyword-only parameters but **no** `**kwargs`. Spread calls are
`-part8-part2`; method calls are `-part8-part3`; the self-hosted end-to-end
verdict stays with the hard original (see Notes).

## Goal

In `_pack_vararg_trailing_params` (`mojo/backend_gimple/emit_calls.py:13785-13874`,
as read 2026-12-10), bind every slot by parameter NAME:

- omitted fixed parameters before the `*extra` sentinel are filled first —
  from the call's keyword of that name, else from that parameter's own default
  in `_pdefs_for(gen, fname, fname_raw)` (`emit_calls.py:13546`) — before the
  `arg_pairs[:_n_fixed2]` slice at line 13850 is taken as "the fixed prefix";
- each trailing keyword-only slot (after the sentinel) takes the keyword that
  names IT, else its own default by name, instead of the entry at the
  same index of `_trailing_dflts[-len(_trailing_ptypes):]` (lines 13847-13849).

Names aligned with the C slots, star slot included, are available from
`_callee_slot_layout(gen, fname_raw, n)` (`emit_calls.py:14071`); it returns
`(None, -1)` when the callee's root `FunctionDef` is not in this compile or the
lists disagree in length, and in that case keep today's behaviour exactly.
`_fill_named_slots_before_kwargs` (`emit_calls.py:14108`) is the existing
by-name filler for `**kwargs` callees — reuse its shape, do not grow a second
convention beside it. Update the docstring's tail claim (lines 13810-13813:
"the trailing keyword-only slots are always exactly its LAST
`len(_trailing_ptypes)` entries") — it is the assumption being removed.

## Measured (2026-12-10, reference `compile_to_gimple(src, do_imports=False)`)

The reference path DOES reproduce this family (the hard original measured only
`params/30`, whose `**options` routes it through `_pack_kwargs_slot_call`):

- `def g(name, retries=3, *extra, verbose=False)` called `g("a")` generates
  `g (_t1, _t8, _t6, _t10)` with `_t8 = (int64_t)(void *)_t2` where
  `_t2 = mojo_list_new()` — `retries` receives the empty extra list's bits,
  `extra` receives `[box(False)]`, `verbose` receives literal `0`. CPython:
  `retries=3, extra=(), verbose=False`. The calls `g("b", 5)` and
  `g("c", 5, 9, 10)` in the same program bind correctly, because the fixed
  prefix happens to be full.
- `def f(first=111, *extra, need, flag=False)` called `f(7, need=222)`
  generates the `need` slot as `mojo_box_from_bool((int64_t)111)` — `first`'s
  default, boxed as a bool — and the written `need=222` is dropped entirely.
  `f(7, 8, need=333, flag=True)` does the same (`need` = box(111), `flag`
  correct by luck). CPython: `need=222` / `need=333`.
- `g(name="a", verbose=True)` (all-keyword call) generates
  `g (_t5, _t7, _t4, _t3)` = (list bits, `1`, empty list, box("a")) — every
  slot shifted; CPython: `name="a", retries=3, extra=(), verbose=True`.

Root cause by reading: `_fixed2 = arg_pairs[:_n_fixed2]` assumes `arg_pairs`
already fills every pre-sentinel slot (it does not when a defaulted fixed
parameter is omitted or supplied by keyword), and the trailing window
`_trailing_dflts[-len(_trailing_ptypes):]` pulls a pre-star default into the
trailing run whenever a trailing keyword-only parameter has no default of its
own (`need` in the `f` shape). The trailing `(_tpt, '0')` fallback at line
13872 is then reached for the wrong reason; keep a typed fallback only for a
slot with no name and no default (a genuinely missing required keyword-only
argument is the arity check's business, not this function's).

## Acceptance

Compile-and-run stdout equals CPython's for all three shapes (expected text
verified against CPython 2026-12-10):

- the `g` program: `g("a")`, `g("b", 5)`, `g("c", 5, 9, 10)` print
  `a/3/0/False/None`, `b/5/0/False/None`, `c/5/2/False/None` (one value per
  line, `print(g(...))`'s `None` included);
- the `f` program: `f(7, need=222)` prints `7/0/222/False`;
  `f(7, 8, need=333, flag=True)` prints `7/1/333/True`;
- `g(name="a", verbose=True)` prints `a/3/0/True/None`;
- no regression on the `**kwargs` shape: `compile_to_gimple` on
  `tools/pydiff_corpus/params/30_kwargs_dict_collect.py` still passes a
  `mojo_list_new()` (never a bare `0`) as `configure`'s `extra` slot for every
  call, with `retries` defaulting to `3` on `configure("a")` (measured today:
  extra temp `_t3 = mojo_list_new()`, retries temp `(int64_t)3`).

## Done when

New test `test_gir_selfhost_worklist_part8_part1.py` (added by this part),
following the compile-and-run pattern of `test_dict_slot_read_bug.py:14`
(`test_gimple_runner.compile_mojo_to_gimple_exe` + running the exe): it builds
the three programs above (each `g`/`f` prints its parameters), asserts the
exact stdout listed under Acceptance, and text-checks the `params/30`
`compile_to_gimple` output for the empty-list extra. Run:

    python3 test_gir_selfhost_worklist_part8_part1.py

Pre-fix it is red on all three programs (measured generated calls above).
Cost: three one-program `gcc -fgimple` builds plus one text compile — seconds,
well under 8 GB.

## Notes

- Out of scope: calls containing a `*`/`**` spread (`-part8-part2`), method
  calls (`-part8-part3`), and callees declaring `**kwargs`, which already bind
  by name through `_pack_kwargs_slot_call`/`_fill_named_slots_before_kwargs`
  (`params/30` measures correct on the reference today).
- `params/31_varargs_sum.py` (the hard original's Notes comparison) measures
  correct on the reference today: every `total()`/`count_args()` call passes a
  `mojo_list_new()` — its `*args` is the LAST parameter, so the sentinel-last
  guard at line 13842 keeps it out of this function entirely. Nothing to do
  there on the reference path; the self-hosted comparison stays with the hard
  original.
- The self-hosted probe (`test_gir_selfhost_worklist_part8.py`, needs
  `SELFHOST_OUT`, a ~15 min/~10 GB build) is deliberately NOT this part's
  Done-when: it is the integrator's end-to-end verdict on the hard original
  once parts 1-3 have landed.
