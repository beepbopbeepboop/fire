# GIR self-host worklist part 7 part 1: the padding loop's keyword LOOKUP name must use the same `str` view as its key

Split from `bugs/hard/GIR_selfhost_worklist-part7.md` (hard). Part 7 normalised the keyword-argument
KEYS of a bare-statement call's `kwarg_dict` and `_kwarg_exprs` with the same-module `str` view
(`ggc._ggc_as_str`, commit 254d330b8, `mojo/backend_gimple/emit_stmts.py` ~7456-7467). The by-name
PADDING loop under it still reads its LOOKUP name through the imported `fire_compiler._as_str`
(`emit_stmts.py:7576`), while the value-receiving twin does that same read with `_ggc_as_str`
(`emit_calls.py:15331`). If `_as_str`'s `-> str` return type does not resolve at a module-level call
site in `emit_stmts.py` — the exact reason `_ggc_as_str` exists (its own docstring,
`emit_calls.py:2037-2044`) — the lookup name is an erased word and `_kwn_here in kwarg_dict` misses
even when the key is correct, so `my_func(5, b=20)` as a statement still passes `b`'s default (10).

The corpus cannot see this today, and part 7's own Done-when target is blind to it:
`tools/pydiff_corpus/funcs/26_kwargs_sorted_items.py` declares only `describe(**kwargs)` and
`keys_of(**kwargs)`, so every statement call in it is a `_pack_kwargs_slot_call` dict-packing call and
none reaches the padding loop. The minimal repro `test_kwargs_stmt.py` (`my_func(x, b=20)`) discards
the call's value and prints only `done`, so a wrong binding has no observable at all (it is an
`UNREGISTERED` estate entry in `test_suite.py` for that reason).

## Goal

Give the by-name padding half an observable corpus case, and make the loop's lookup name and its dict
key agree on one `str` view, so a statement-level call that binds a keyword to a DECLARED parameter
passes the keyword's value (`my_func(5, b=20)` prints 25, not the default's 15).

## Acceptance

- New `tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` binds a keyword to a declared
  parameter at statement level in three shapes (in declaration order, out of order, omitted) and
  prints the bound value from the callee, so the default and the passed value are different lines of
  output. It is listed in `tools/pydiff_ok.txt`.
- `emit_stmts.py`'s padding loop normalises its LOOKUP name the way `emit_calls.py:15331` does
  (`ggc._ggc_as_str`), so key and lookup are one view; the reference output is unchanged (the
  reference's names are already `str`, so the helper is the identity there).
- The built self-hosted binary's `.ci` for funcs/41 is `identical` to the reference's, and funcs/26
  stays `identical`.
- The doc records which half of `_gen_stmt_ExprStmt` funcs/26 covers (dict packing through
  `_pack_kwargs_slot_call` → `_pack_kwargs_dict`) and which half funcs/41 covers (by-name padding
  into declared slots), with the measured verdicts.

## Done when

`SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part7.py` (the existing test, extended by this
part to probe funcs/26 AND funcs/41) prints `identical` for both programs and exits 0. It fails when
`SELFHOST_OUT` is unset, as it does today. The cheap, always-runnable reference half is
`python3 tools/pydiff.py tools/pydiff_corpus/funcs/41_kwargs_statement_fixed_param.py` → `1 programs: OK 1`.
The build the probe needs is the integrator's:
`python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>` (~15 min,
~10 GB); run the probe test under `python3 tools/memcap.py --limit-gb 8 -- ...`.

## Measured 2026-12-11 (this worktree)

- The reference compiled path is already correct for the three shapes: `python3 tools/pydiff.py` on
  the candidate program prints `1 programs: OK 1` (run under `tools/memslot.py --gb 8`, peak 0.2 GB),
  and `python3` on the same text prints `25`, `25`, `15`.
- The statement twin's lookup name is `emit_stmts.py:7576`
  `_kwn_here = _as_str(_kwn_names[_pos])`; the value twin's is `emit_calls.py:15331`
  `_kwn_here = _ggc_as_str(_kwn_names[_pos])`. Same assignment, different view — the asymmetry this
  part removes.
- `grep -rn "file=" tools/pydiff_corpus/` finds no `file=` keyword anywhere; the `print(file=...)`
  shape is part 2's case, not this one.

## Notes

- Keep part 7's funcs/26 probe: funcs/26 covers the `**kwargs` dict-packing half
  (`_pack_kwargs_dict`), and removing it would un-cover the landed 254d330b8 normalisation.
- Do not register `test_kwargs_stmt.py` and do not add it to `pydiff_ok.txt`: it has no observable
  (it prints `done` whatever the binding), which is why `test_suite.py` lists it as unregistered.
- If only the corpus + `_ggc_as_str` half can land here (the probe needs the integrator's binary),
  commit that and finish `CONTROL-STATUS: PARTIAL` naming the probe command above.
