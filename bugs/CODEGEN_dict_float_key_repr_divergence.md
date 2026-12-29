# CODEGEN: dict float/bool KEY repr diverges from CPython (compiled path)

Filed 2026-12-29 by the fixer of `CODEGEN_dict_fromkeys_float_key_segfault`
(that doc's crash is fixed and deleted in the same commit; the fixer's test
comments point here for the repr half of the original doc's "secondary
observations"). NOT a crash and NOT a lookup bug: every divergence below
looks up correctly on both engines — only `print`/`repr` of the dict differs.

## Measured (carried over from the deleted doc, 2026-12-29; re-measurable
## with the shapes below against `runtime/fire_runtime.c`)

- `print(dict.fromkeys([2.0], 0))` — compiled says `{2: 0}`, CPython says
  `{2.0: 0}`. An integral float key narrows to the int key (`2.0` IS `2`),
  so the slot stores plain int 2 and the repr has no float spelling to print.
  Lookups `d[2]`/`d[2.0]` work on both.
- `print(dict.fromkeys([True, 2], 0))` — compiled says `{1: 0, 2: 0}`,
  CPython says `{True: 0, 2: 0}`. Measured 2026-12-29: the dict LITERAL
  `{True: 1}` reprs correctly (`{True: 1}` on both), but the two RUNTIME
  store paths that take a bool key from a kinds row drop the bool-ness:
  `_dict_fromkeys_set`'s `kk == MOJO_KIND_BOOL` arm folds the bool into the
  int arm, and `_dict_set_pair_kinded`'s int/bool arm does the same
  (`d.update([(True, 2)])` compiled prints `{1: 2}` where CPython prints
  `{True: 2}`, measured). Both call `_dict_set_ik(..., keybool=0)`, dropping
  the bool-ness the slot's `keybool` mark exists to carry; the codegen's
  literal store goes through the bool-text producer instead, which is why
  only its repr is right.
- Dict LITERALS diverge too (pre-existing, measured in the deleted doc):
  `d = {1.5: "a"}` — compiled `print(d)` says `{'1.5': 'a'}`, CPython says
  `{1.5: 'a'}`; `d[1.5]` finds the entry on both. A non-integral float key is
  coerced to its decimal STRING ("1.5") in the str key domain, and the str
  domain's repr quotes its keys (`key_from_str`). The fromkeys float fix
  (2026-12-29) mirrors exactly this coercion, so fromkeys and literals now
  agree with each other — both diverge from CPython's repr the same way.

## Root cause (reading)

The dict model has three key domains (int/bool-text, bytes, str) plus the
keykind-3 container domain, and NO float key domain or float key spelling:
an integral float must narrow to the int slot (CPython equality: `1.0 == 1`
is one key), and a non-integral float can only live as its decimal string in
the str domain, which reprs quoted. The repr layer (`_mojo_repr_dict`) unquotes
only what `_key_is_bool_text`/int-slot marks say to unquote; nothing records
"this key object was a float".

## Next step

Give the repr layer a float-key spelling without breaking lookup equality:
the slot already carries `keyobj`/`keyid` (the Template/Interpolation
identity-key mechanism in `_dict_set_raw_seq_kind_k`, runtime/fire_runtime.c)
— a float key could record the double (or its `%.17g` spelling) the same way
and `_mojo_repr_dict` print it unquoted with the float spelling, while the
slot's hash domain stays int/str as today. The bool half is smaller: pass
`keybool=1` from the BOOL arms of BOTH runtime store paths (`_dict_fromkeys_set`
and `_dict_set_pair_kinded`, runtime/fire_runtime.c) through `_dict_set_ik`
(the parameter exists; verify the repr then prints `True` and that a later int
key of the same value keeps CPython's first-key-object-wins rule). Both halves
need a `test_gimple_matches_cpython` case with `print(d)` over float/bool
keys; today such a case is red by construction, which is why the fixed
fromkeys regression cases in test_regress_gimple_frozendict.py assert
len/lookups/membership instead of printing the dict.