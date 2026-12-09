# CODEGEN: a root-level sibling's class that shares a self-host row's name compiles to no usable layout

**Status: open, found 2026-12-09 while fixing the phantom-field bug
(`CODEGEN_preseed_phantom_fields_on_init_derived_layout`, now deleted).
The compiler-root shape of that bug is still wrong; the rest is fixed.**

## What was run

`fire.py build` (under `tools/memslot.py --gb 8`) of two files placed IN THE
REPOSITORY ROOT, beside `fire_compiler.py`:

    # phantom_probe_tok.py
    class Token:
        def __init__(self):
            self.kind = "IDENTIFIER"
            self.text = "x"

    # phantom_probe_main.py
    from phantom_probe_tok import Token

    def main():
        t = Token()
        print(t.kind, t.text)
    main()

Run: `./phantom_probe_main`.

## What was seen

    Unhandled exception: AttributeError: text

Link mode (`compile_to_gimple_linked`, the path `fire.py build` uses) gives the
main translation unit NO `typedef struct Token` at all after the
`_gmp_selfhost_ast_layouts` rows were stopped from overwriting a foreign
claimant. Before that change the same unit carried the compiler's hardcoded
row `{kind, value, line, col}` (no `text`), and the run failed the same way.
Either way `t.kind` / `t.text` go through `_mojo_dispatch_getattr` and miss.

The same two files with the sibling OUTSIDE the repo root
(`.tmp/phantom/ext/tokmod.py` + `main.py`, built with `fire.py build`) run
correctly: `IDENTIFIER x`.

## Why

`_is_selfhost_source_file` classifies any root-level `*.py` as the compiler's
own source, so the root unit gets the hardcoded self-host layouts
(`mojo/backend_gimple/module_gen.py`, `_gmp_selfhost_ast_layouts`). In link
mode the sibling is an extern: its StructDef does not reach the root unit, so
nothing claims `Token` there, and nothing supplies its real layout either. The
sibling-outside-root case gets its layout from the StructDef it does receive.
A sibling that the root classifies as compiler source appears to be resolved
through the compiler's own layout table instead; the trace that would confirm
this was not run.

## What was expected

The root unit's `Token` is the sibling's class, with fields `kind` and `text`,
as it is for a sibling outside the root.

## Exact next step

1. Find where a link-mode `from <sibling> import Token` takes the layout for a
   root-level sibling: trace `_imported_struct_home['Token']` (recorded at
   `emit_funcs.py` ~5743) and the struct-field registration that a non-root
   sibling gets. Print, for `phantom_probe_tok` at the root, whether
   `_is_selfhost_sibling_alias` or `_resolve_import_module_qualifier` answers
   with the compiler's home.
2. Either make a root-level sibling a non-compiler module for layout purposes
   (its home is its own stem), or make the link-mode import pull its StructDef
   the way the outside-root case does.
3. Quick test: a case in `test_sibling_ast_name_collision.py` that writes the
   sibling beside `fire_compiler.py` and compiles it with `linked`, checking
   `typedef struct Token` carries `kind` and `text`.

Note for the fix: `_gmp_selfhost_ast_layouts` must keep skipping the row for a
name a foreign module claims (`_selfhost_layout_claimed_elsewhere`). Adding the
`_imported_struct_home` check there was tried and made this shape WORSE (no
typedef at all, `AttributeError: kind`), so it was reverted; it is not the fix.
