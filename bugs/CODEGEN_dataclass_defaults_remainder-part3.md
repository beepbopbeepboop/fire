# CODEGEN: a class attribute rebound in another module is still copied by the dataclass constructor

**Area:** cross-module dataclass default seeding. Split from
`bugs/hard/CODEGEN_dataclass_defaults_remainder.md` (row 4).

## Goal

In a whole-program build, with

    helper.py:  @dataclass class D: x: int; y: int = 7
    main.py:    from helper import D
                D.y = 9
                print(D(1).y)

CPython prints `7`: a dataclass field's default is the value the class statement saw, not a later
rebinding of the class attribute. The compiled whole-program build prints `9`.

`mojo/backend_gimple/emit_calls.py::_class_attr_rebound(gen, struct_name, attr)` (near line 21528)
decides whether `_init_<S>` may copy the field from its class-attribute global. It caches a map
built only from `gen._stmts` — one unit's statements — so the `D.y = 9` assignment that lives in
another module's statements of the whole program is invisible, `class_attr_seeds_default` returns
True, and the constructor copies the rebound class attribute `9` instead of the default `7`.

Make the rebound question see every module of the compile (scan all module statements of the whole
program, or publish each module's `<Class>.<attr>` assignment set through the cross-module
evidence). Keep the existing one-file behaviour and do not treat the class attribute's own initial
seeding as a rebinding.

## Acceptance

- The whole-program two-file build above prints `7` (not `9`), matching CPython.
- The one-file `D.y = 9` case in `test_codegen_dataclass_defaults.py` (`rebound` row) still prints
  `7`, and an unrebound cross-file dataclass default still prints its declared value.

## Done when

Run the one quick case (currently `FAIL ... want '7\n', got '9\n'`):

    python3 tools/memslot.py --gb 8 --label dc-rem-part3 -- \
        python3 test_codegen_dataclass_defaults_remainder.py --case cross_module_class_attr_rebound

The test file is `test_codegen_dataclass_defaults_remainder.py`.
