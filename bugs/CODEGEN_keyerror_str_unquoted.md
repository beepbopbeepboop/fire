# CODEGEN: `str(KeyError)` in the compiled path drops the repr quotes

**Status: open. Found 2026-12-09 while fixing `CODEGEN_globals_del_item_ignored`.**

## What was run

    DELETE_PROGRAM in test_module_globals_compiled.py (before its KeyError
    line was changed to print a fixed string):
        try:
            del globals()["absent"]
        except KeyError as e:
            print("KeyError:", str(e))

`python3 <prog>` (CPython) and `python3 fire.py build -o <bin> <prog>`.

## What was seen

CPython: `KeyError: 'absent'` (str(KeyError) is the repr of the key).
Compiled binary: `KeyError: absent`.

Both exit 0; only the message text differs.

## What was expected

`str(e)` for a KeyError equals CPython's `repr(key)` form: the key is quoted.

## Where it comes from

`mojo_dict_del_item` -> `_dict_del_k` (`runtime/fire_runtime.c`, ~19227) calls
`mojo_raise_key_error(key)`, which stores the bare key string as the message
(`runtime/fire_runtime.c`, near `mojo_raise_key_error`). The message is not
repr-quoted there. Not yet measured: whether the plain read path `d[k]` on a
missing key (also `mojo_raise_key_error`) has the same text. Expected to, since
it is the same function.

## Exact next step

1. Confirm with `try: d = {}; d["x"] except KeyError as e: print(str(e))`
   built with `fire.py build` (expect `x`, CPython gives `'x'`).
2. Make `mojo_raise_key_error` store the repr of the key (quoted, with CPython's
   escaping for a key containing quotes or backslashes), matching
   `KeyError.__str__`. Check every caller of `mojo_raise_key_error` in
   `runtime/` that already pre-quotes its key, so none is double-quoted.
3. Test: a case in `test_module_globals_compiled.py` or the exception-tests
   file that prints `str(e)` for a missing dict key and compares to CPython.
