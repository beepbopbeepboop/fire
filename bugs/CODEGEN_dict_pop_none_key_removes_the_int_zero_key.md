# CODEGEN: `d.pop(None)` on a dict with a `None` key pops the int 0 key

Found 2026-12-10 while rescuing `work/bug-codegen-a-none-held-in-an-int64-loca-3679`
(its None-key work is already on master; this gap was not in that branch's tests).

Repro (`test_gimple_matches_cpython`-style source):

    def main():
        d = {None: 1, "a": 2}
        for k in d:
            print(k)
        print(d.pop(None), len(d))
    main()

- CPython: `None`, `a`, then `1 1`
- compiled (master c527bc0bf): `None`, `a`, then `0 2`

So iteration and the stored None key are right, but `pop(None)` does not reach the
None-key domain: it answers the default (0) and leaves the entry in place. The
`None`-key read (`d[None]`, `d.get(None)`) and membership are already correct, which
is why the gap is only visible through `pop`.

Likely cause: the `.pop` lowering (`mojo/backend_gimple/emit_calls.py` ~566-582 and
~771-781, `mojo_dict_pop_int` / `mojo_dict_pop_str`) takes the key as a plain word
and never consults `is_none_needle`, unlike `_lower_subscript` and `.get()` (see
`emit_methods.py`), which route a None key to `mojo_dict_get_none_key_*`. The runtime
side needs a keykind-3 pop (`_dict_pop_k` with keykind 3), which the none-key
domain of `runtime/fire_runtime.c` already provides for find/insert.

Next step: add a None-key pop helper alongside `mojo_dict_pop_int`/`_str` in
`runtime/fire_runtime.c` + `.h`, route `pop` with an `is_none_needle` key to it in
both `emit_calls.py` sites, list it in `emit_infra.py`'s helper table, and pin with
`test_gimple_matches_cpython` using the repro above (expected `None`, `a`, `1 1`).
The test must fail before the fix.
