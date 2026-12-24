# CODEGEN: None passed to an imported function parameter answers is None False

**Area:** per-file parameter boxing across the module boundary. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (row 11).

## Goal

A Python module `helper.py` defines a dataclass `D` with a `None`-able field and a function whose
unannotated parameter is tested with `is None`:

    @dataclass
    class D:
        x: int
        y: int | None = None

    def show_none(v):
        print(v is None)

`main.py` imports both, takes `v = d.y` (None) and calls `show_none(v)`, `show_none(0)` and
`show_none(None)`. CPython prints `True`, `False`, `True`. On this tree the per-file build prints
`True`, `False`, `False`: a literal `None` argument reaches the imported callee as the bare word
`0`, while the callee's tagged parameter tests `mojo_word_is_none` and the shared None box is what
answers True. (Measured on the hard doc's date, the `d.y` value itself also failed; the fix must
hold for both the field-read value and a literal `None`.)

`infra_infer.param_none_test_names` / `param_boxed_names` tag the defining unit's parameter, and
`module_gen._gmh_record_param_box_names` fills `gen._param_box_names` for calls within that unit.
What is missing across a per-file compile is the call-site half in the importer:
`_box_param_call_args` does not know the imported callee's parameter is tagged, so a literal
`None` is lowered as/kept as 0 and not boxed to `mojo_box_none()`. Publish the imported Python
callee's tagged-parameter facts in the cross-module evidence (the snapshot the importer is seeded
from), and box a `None` argument to such a parameter; preserve the reference-word exception in
`param_none_test_names` so a parameter used as a reference still gets NULL/0 and is not boxed.

## Acceptance

- The per-file two-module program above prints `True`, `False`, `True`, matching CPython.
- `show_none(0)` remains False (an integer 0 is not None), and passing a reference-valued None
  still dereferences/compares as NULL as before.
- The existing imported-method None tests (`test_codegen_imported_method_none_return.py`) stay green.

## Done when

Run the one quick case (currently `FAIL ... printed 'True\nFalse\nFalse\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part6 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case imported_function_none_argument

The test file is `test_codegen_dataclass_defaults_remainder.py`.
