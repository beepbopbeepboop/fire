# CODEGEN: helper.D(1) on an imported dataclass raises module-not-compiled

**Area:** module-marker constructor path for an imported dataclass. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (row 9).

## Goal

In a per-file (dylib) build, with `helper.py` defining `@dataclass class D: x: int; y: int = 7`
and `main.py` writing

    import helper
    d = helper.D(1)
    print(d.x, d.y)

the compiled program raises `NotImplementedError: helper.D: module 'helper' is not compiled into
this binary`; CPython prints `1 7`.

In `mojo/backend_gimple/emit_methods.py`, the capitalized-member branch of the module-marker call
path (around line 2735) allocates the struct by type tag and then looks up a bound `__init__`
method through `mojo_getattr_default`; if there is none it falls to the
`mojo_module_not_compiled` raise. A dataclass has no emitted `__init__` method — the defining unit
constructs it through `_init_<S>` / `_store_dataclass_defaults` (and `__post_init__` when present).

Give a dataclass home unit a way to construct by type tag (for example a registered builder the
constructor path calls before the `__init__` lookup) that runs the same field/default/post-init
construction as a local `D(...)` call, and have the importer's marker call use it when registered.
Keep the old `__init__` lookup and raise for classes that genuinely have no builder.

## Acceptance

- The per-file two-module build above prints `1 7` and exits 0, matching CPython, with the
  defaulted field `y` taking `7`.
- Ordinary non-dataclass imported classes keep their existing module-marker constructor path and
  an actually unavailable module still raises.

## Done when

Run the one quick case (currently `FAIL ... NotImplementedError: helper.D: module 'helper' is not
compiled into this binary`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part4 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case imported_dataclass_module_alias_ctor

The test file is `test_codegen_dataclass_defaults_remainder.py`.
