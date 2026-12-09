# CODEGEN: a class whose name collides with a preseeded AST name keeps the compiler's layout when its fields are `__init__`-derived

**Status: open, unclaimed. Found 2026-12-08 by the
LAND-compile-fail-tools-cases-generator-a rescue round (a field-dump-repr
fix in `mojo/backend_gimple/module_gen.py`); it is a struct-layout defect,
not the rescue's, and the rescue did not fix it.**

## What was run

On master `5d7bf71c1`, two minimal sources built with the production
pipeline (`fire.py build`, under the 8 GB memslot wrapper) and run:

Source A — `Token` with annotations AND an `__init__` that assigns them:

    from dataclasses import dataclass

    @dataclass
    class Token:
        kind: str
        text: str

        def __init__(self):
            self.kind = "IDENTIFIER"
            self.text = "x"

        def __repr__(self):
            return self.kind + "(" + repr(self.text) + ")"

    @dataclass
    class EscapingCall:
        call: Token

        def __init__(self):
            self.call = Token()

    def main():
        e = EscapingCall()
        print(repr(e))
        print([e])
    main()

Source B — the same, but `Token` has NO annotations (fields only via
`__init__` assignments).

## What was seen

Both print Token's field dump carrying THREE PHANTOM FIELDS the source
never declares:

    EscapingCall(call=Token(kind='IDENTIFIER', value=None, line=0, col=0, text='x'))
    [EscapingCall(call=Token(kind='IDENTIFIER', value=None, line=0, col=0, text='x'))]

`value`, `line`, `col` are exactly the layout of the COMPILER'S OWN parser
token: `fire_compiler.py`'s AST `Token` is `kind: str, value: str,
line: int = 0, col: int = 0` (fire_compiler.py:1764). The sibling's `Token`
struct merged with the compiler's preseeded AST layout for the bare C name
instead of taking it over — the merged struct also EXPOSES `value`/`line`/
`col` as readable fields of the sibling's instances (`t.value` answers
`None` where CPython raises `AttributeError`).

The control — the annotation-only spelling, which is what the landed
analyzer-fix regression source uses (`test_casesgen_analyzer_p3p2_regressions.py`'s
`Token`, built by its `_build` driver) — does NOT merge: its dump is
`Token(kind='IDENTIFIER', text='x')`, the declared fields only. So the
takeover works on the annotation-derived registration path and fails on the
`__init__`-assignment-derived one. Source B (no annotations at all, `__init__`
only) still merges, so the trigger is the `__init__`-derived registration,
not the annotation+`__init__` combination.

## What was expected

CPython has no phantom fields: a class's layout is its declared fields, and
a name shared with another module's class changes nothing. This is also the
landed preseed-takeover fix's own standard — its regression
(`test_casesgen_preseed_takeover_union_elems.py`, which passes) demands "the
sibling's real layout must take over the bare C name -- no `parsing_IfStmt`
struct minting, and no compiler-layout phantom (`then_body`/`elifs`) left
behind in the generated C" — for `IfStmt` on the `compile_to_gimple` sibling
path. The `__init__`-derived registration path on the `fire.py build`
single-file shape keeps the phantom.

## Exact next step

1. Reproduce with Source B above (`fire.py build`, run): the dump must carry
   only `kind` and `text`.
2. Find where `__init__`-assignment-derived dataclass fields register into
   `struct_field_types` / the struct layout (the path the annotation-derived
   fields do NOT take, since that one takes over cleanly), and why the
   preseed-takeover rule the annotation path applies is not applied there.
3. Proof: Source B's dump shows the declared fields only, and
   `test_casesgen_preseed_takeover_union_elems.py` stays green.

## Notes

- For a struct WITH a user `__repr__`, the field-dump fix landed with this
  round (the dataclass field dump now consults the field's dunder —
  `gimple_dataclass_field_dump_consults_the_field_dunder` in
  `test_gimple_runner.py`) HIDES the phantom in repr: the dunder renders,
  the layout does not. The phantom is still visible in the field dump of a
  non-dundered collision class, and the layout still carries the extra
  fields for every structural use.
- The preseed-takeover regression's fixture set is the natural home for a
  pin once the registration path is fixed; this round did not touch it.
- Unrelated to `bugs/CODEGEN_globals_subscript_store_new_module_global.md`
  (filed by the same round, different defect); both were found while running
  the compiled-analyzer family's tests on master.