# CODEGEN: a no-default `.pop` on a KNOWN- or MIXED-domain dict answers the domain's zero on a miss instead of raising KeyError

## Measured (2026-12-29, after the unknown-domain fix landed)

    d = {'a': 0}
    print(d.pop('a'))     # hit
    print(d.pop('z'))     # CPython: KeyError: 'z'

CPython: prints `0`, then `KeyError: 'z'`, exit 1.
Compiled (`fire.py build`, same tree): prints `0` and `0`, exit 0.

Mixed domains take the same silent path (`mojo_dict_pop_boxed`, the no-default
spelling for a dict whose stores DISAGREE):

    m = {None: 1, "x": ""}
    print(m.pop("zz"))    # CPython: KeyError: 'zz'
    print(len(m))

CPython raises (exit 1); compiled prints `0` and `2`, exit 0.

## Root cause

`_ldm_pop`'s no-default arm (mojo/backend_gimple/emit_methods.py) passes the
domain's own absent value (0 / NULL / 0.0) to the typed pop family, and
`_dict_pop_k` answers `dflt` on a miss. The arm's comment claims "The
no-default spelling raises KeyError in CPython; this model has no such error"
— that claim is STALE: the runtime has carried a full catchable KeyError
mechanism for a long time (`_raise_key_error_text` / `_raise_key_error_bytes`,
`mojo_raise_key_error_int` / `_none` / `_str`, used by every subscript read
and by `_dict_del_k` — `del d[k]` raises exactly this KeyError and
`try`/`except KeyError` catches it), and the 2026-12-29 unknown-domain fix
added the raising no-default pop spellings for the unknown domain
(`mojo_dict_pop_boxed_raise` / `_bytes_boxed_raise` /
`_none_key_boxed_raise` / `_boxed_raise_kw` in runtime/fire_runtime.c, that
fix's doc deleted with it). The known/mixed-domain arms still pass the padded
zero.

The raise was deliberately left out of that fix: the doc being fixed scoped
the unknown-domain cluster, and flipping EVERY known-domain no-default pop to
raise is a behaviour change for every dict whose value domain is recorded
(literal, annotated or stored-into), which wants its own round.

## Closure risk, measured

Every single-argument dict `.pop(` in fire.py's import closure (123 files,
AST walk over `Call` nodes with one positional arg and no keywords) is a
GUARDED hit: an `in` test before the pop (`mojo/middle/calls_shared.py`'s
kwarg binding, `emit_calls.py`'s kwarg_dict consumers,
`formal/arm64_proof_gen.py`'s register re-key) or a cache+order mirror whose
eviction always hits (`elaborate.py`'s `_BRACKET_DEPTH_CACHE` /
`_FN_HEADER_CACHE`, `fire_compiler.py`'s `_PARSED_SOURCES` — the order list
is appended exactly when the cache is written, and the only removal is the
eviction itself). The rest are list `.pop(0)` calls. So the self-host build
does not depend on the silent 0; the stdlib modules `compile_stdlib.py`
sweeps should be re-measured the same way before the flip lands.

## Next step

Route the known- and mixed-domain no-default pops to a raising spelling. One
decision to make first, with the readings laid out:

* (a) KEEP the typed hit answer (the raw slot word plus the existing
  FLAG_INT_READ marking — the shape the dict-read-of-zero fix established) and
  add ONLY the raise: a `_dict_pop_raise_k`-shaped family (or a `miss_raise`
  flag on `_dict_pop_k`) per value domain (`_int`/`_str`/`_double`/`_bytes_*`/
  `_none_key_*`) plus the `_kw` twins. The hit word is unchanged by
  construction; the diff is the raise and the dispatch.
* (b) Switch the known/mixed no-default pops to the EXISTING boxed raising
  family (the four spellings the 2026-12-29 fix added). Fewer new runtime
  names, but the hit answer changes shape for the slots the typed spelling
  reads raw: a double slot answers a double BOX (consumers unbox by kind —
  the model's convention — but the blast radius is every `d.pop(k)` on a
  float dict), and a bool slot answers a bool box.

(b) is the smaller diff and the one the boxed convention was built for; (a)
is the smaller behaviour change. Measure both against the ratchet corpus
before choosing.

Registration surface for any new runtime name (the 2026-12-29 fix is the
worked example): `runtime/fire_runtime.c` + `.h`, `python3
tools/gen_rt_sigs.py`, `gimple_codegen._RUNTIME_FUNCS` + `._KNOWN_SIGS`,
`emit_infra._KW_DICT_FNS` (+ a `_kw` twin), a ladder rung in
`test_runtime_header_scan.py`, then `python3 test_runtime_header_scan.py
--fix` for the census quotes.

## Test

Ratchet case in `tools/ratchet_cases/`: the two programs above — the hit
row, the miss row (must RAISE in both engines: the ratchet compares exit
code and stdout, and a raise after the hit row still compares equal), a
mixed-dict miss row, and a `try`/`except KeyError` row pinning the catch.
Run `python3 tools/ratchet.py cases -j 1 <name>`.
