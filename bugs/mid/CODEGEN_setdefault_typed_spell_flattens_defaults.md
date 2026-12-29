# CODEGEN: `setdefault`'s typed spelling flattens a non-int default — no-default and None insert/answer 0, a double inserts/answers a truncated int

## Measured (2026-12-29, after the unknown-domain fix landed)

One unknown-domain dict (`self.u = {}` in `__init__`, read through an
untyped parameter — the self-built compiler's own shape), seven rows:

    print(g.u.setdefault('k'))          # no default argument
    print(g.u['k'] is None)
    print(g.u.setdefault('n', None))    # None default
    print(g.u['n'] is None)
    print(g.u.setdefault('f', 1.5))     # double default
    print(g.u.setdefault('z', 0.0))
    v = g.u.setdefault('w', 0.0)
    print(v is None, v)

CPython: `None / True / None / True / 1.5 / 0.0 / False 0.0`.
Compiled (`fire.py build`, same tree): `0 / False / 0 / False / 1 / 0 / True 0`.

The generated C routes every one of them through `mojo_dict_setdefault_int`
with `_to_int64(dt, dv)`: the None box flattens to 0, the double 1.5
truncates to the integer 1, and the no-argument form is fabricated as
`dt, dv = 'int64_t', '0'` in `_ldm_setdefault` (CPython inserts and answers
None). The last row's `True` is the unmarked-word read-as-None conflation
(the generic identity arm) on top of the truncation.

## Scope note

These shapes are DOMAIN-INDEPENDENT: the typed int spelling is what every
non-cstr default reaches, known domain or not, so `d = {'a': 0};
d.setdefault('f', 1.5)` misbehaves the same way. The 2026-12-29 unknown-domain
fix (its doc deleted with it) added the boxed setdefault for the UNKNOWN
domain's int/bool scalar default only — double and None defaults do not meet
that branch's gate (`is_int_word_or_bool(dt)`, `not _is_none_literal`), and
the no-argument form does not meet `len(args) >= 2` — so all seven rows above
stay on the typed path this doc describes.

## Root cause

`_ldm_setdefault` (mojo/backend_gimple/emit_methods.py) has exactly two
spellings for the default: `mojo_dict_setdefault_str` for a `char *` default,
and `mojo_dict_setdefault_int` + `_to_int64` for everything else. `_to_int64`
is a flatten: a box becomes its bits (None's box → 0) and a double becomes
its truncated integer. The runtime has no `mojo_dict_setdefault_double` and
no None-inserting setdefault at all, and the no-argument fallback fabricates
the int 0 instead of None.

## Next step

Kind-aware default handling, one shape at a time:

* the no-argument form and the None literal: insert and answer None — a
  `mojo_dict_setdefault_none`-shaped helper (the runtime already has
  `mojo_dict_set_none`, a kind-4 store, and the boxed read convention for
  answering), or route through the existing boxed setdefault with a None
  default unboxed to (0, kind 4) at insert time;
* the double default: a `mojo_dict_setdefault_double` spelling that inserts
  a kind-1 slot (`mojo_dict_set_double` exists) and answers a double — under
  the unknown-domain shape, the boxed double;
* the unknown-domain scalar branch can then widen from int/bool to double and
  None by unboxing the defaulted word into (val, kind) inside the runtime
  helper (`mojo_is_boxed` → kind char → the slot kind), so the INSERT records
  the default's kind and later reads answer it by kind.

Each new runtime name follows the registration surface the 2026-12-29 fix
used (worked example, in its docs' next-step section): `runtime/fire_runtime.c`
+ `.h`, `python3 tools/gen_rt_sigs.py`, `gimple_codegen._RUNTIME_FUNCS` +
`._KNOWN_SIGS`, `emit_infra._KW_DICT_FNS` (+ a `_kw` twin), a ladder rung in
`test_runtime_header_scan.py`, then `python3 test_runtime_header_scan.py
--fix`.

## Test

Ratchet case in `tools/ratchet_cases/` carrying the seven rows above (the
ratchet compares stdout and the exit code against CPython, so every row must
print the CPython answer). Run `python3 tools/ratchet.py cases -j 1 <name>`.
