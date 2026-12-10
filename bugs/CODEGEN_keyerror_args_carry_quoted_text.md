# CODEGEN: a caught `KeyError`'s `e.args` carries the quoted text, not the key

Found 2026-12-10 while probing the engines' `except ... as e` bindings
(the interpolation side of that divergence is fixed; this compiled-side
residual is not).

## Repro

    def main():
        d = {"a": 1}
        try:
            print(d["k"])
        except KeyError as e:
            print(e)        # both engines: 'k'
            print(e.args)   # interpreter: ('k',)   compiled: ("'k'",)

Interpreter (`python3 fire.py run`): `('k',)`. Compiled
(`test_gimple_runner.compile_mojo_to_gimple_exe` / `fire.py build`):
`("'k'",)` — the args element is the repr-quoted message text, quotes
included, so `e.args[0]` and `len(e.args[0])` also differ between the
engines. CPython: `('k',)` (`KeyError.args` is `(key,)`; only `str(e)`
spells the key repr-quoted).

## Root cause

`_raise_key_error_owned` in `runtime/fire_runtime.c` sets both the
message slot and the exception-object slot to the single `heap_msg`,
which for a str key is `mojo_repr_str(key)` — quoted (`_raise_key_error_str`).
A handler binds that object text, and `e.args` on a header-less text
falls back in `mojo_exc_args` to `(msg,)`, i.e. the quoted spelling.
CPython separates the two: `args == (key,)`, `str(e) == repr(key)`.

## Next step

Build the KeyError object the way `_gen_stmt_RaiseStmt` builds a user
raise: `mojo_exc_text_new(_MOJO_EXC_TAG_KEYERROR, repr_text, args)`
with an args list holding the UNQUOTED key (and the as-given spelling
for `mojo_raise_key_error`'s int/None/struct keys), set that text block
as both slots in `_raise_key_error_owned`, and keep `_mojo_exc_msg`
the repr text so `print(e)`/`str(e)` stay `'k'`. Pin with a
`test_runtime_diff.py` case (both engines) beside
`except_as_binding_is_message_text`, plus the int-key spelling.
