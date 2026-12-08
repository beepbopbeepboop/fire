# CODEGEN: call to an imported overload set binds to the wrong overload

Found 2026-12-08 while investigating `CODEGEN_adopt_emitted_sig_symbol_collision`.

## Repro

`lib_ov2.mojo`:

```
struct GimpleGen:
    var names: Dict[String, Int]

def adopt_emitted_sig(gen: GimpleGen, fname: String) -> str | None:
    if fname in gen.names:
        return fname
    return None

def adopt_emitted_sig(gen: GimpleGen, fname: Int) -> Int:
    return fname
```

`use_ov2.mojo`:

```
from lib_ov2 import GimpleGen, adopt_emitted_sig

def raw_operand(gen: GimpleGen, ctype: String) -> Int:
    var s = adopt_emitted_sig(gen, 3)
    return s
```

Run: `python3 -I -c` calling `gimple_codegen.compile_to_gimple(src, do_imports=False, filename=...)`
on `use_ov2.mojo`.

## Observed

The call site is `_t1 = lib_ov2_adopt_emitted_sig_74ddf0 (gen, _t3);`, and the only extern is
`extern char * lib_ov2_adopt_emitted_sig_74ddf0 (struct GimpleGen *, char *);`. `74ddf0` is the
`String` overload (`char *` parameter), and the argument is an `Int` literal.

## Expected

The `Int` overload is chosen (`lib_ov2_adopt_emitted_sig_ba2192 (GimpleGen *, int64_t)` returning
`int64_t`). The call is `lib_ov2_..._ba2192 (gen, 3)`.

## Next step

`emit_calls.py` `_choose_overload_symbol` / `_imported_overload_call_symbol` (~14890 / ~14825). Check
why the int-literal argument's ctype is not matched against the `int64_t` candidate before the `char *`
one. Quick test: the repro above, asserting the chosen symbol's suffix matches the Int overload's
parameter tuple. Put it beside the existing overload tests in `test_gimple_*.py`.
