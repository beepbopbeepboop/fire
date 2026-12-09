# CODEGEN: a user generic struct passed as a parameter silently prints 0

A user-defined generic struct used as a function parameter compiles and runs, but returns the wrong value (exit 0, no diagnostic).

## Repro

    struct Box[T: AnyType]:
        var v: T
        def __init__(out self, v: T):
            self.v = v
        def get(self) -> T:
            return self.v

    def read(b: Box[Int]) -> Int:
        return b.get()

    def main() raises:
        var b = Box[Int](7)
        print(read(b))

Run through `program_stdout_linked` in `test_gimple.py` (the same link-mode helper the sort tests use).

- Expected: `7`
- Measured on master `bff38c3d4`: `0`, exit 0.

## Why this is not the prelude-sort bug

The prelude `sort` bug (a bare `sort(p)` failing to link, or printing the stub) is closed on master. `test_prelude_sort_without_import_runs_the_real_sort` passes (stdout `5`). This doc is a separate defect in the same area.

Measured on master, with the new tests from the rescued commit `c1694baaa` (`work/bug-codegen-prelude-sort-is-not-resolved-3`):

- `test_generic_struct_enum_default_binds_the_shorthand_bracket`: PASS (master already has the equivalent `_DEFAULT_DOT_MEMBER`).
- `test_elaborated_instance_materializes_a_generic_struct_annotation`: FAIL. An instance annotation resolves to `int64_t`, wanted `Box_1_T_3_Int *`. `Box_1_T_3_Int` has no layout and no `Box_1_T_3_Int_get`.
- `test_overloaded_generic_struct_still_registers_its_layout_and_methods`: FAIL. `_ensure_generic_struct()` has no `allow_overloaded` keyword on master.
- `test_instance_generic_struct_paths_follow_the_callee_modules_imports`: FAIL. `emit_resolve._generic_struct_paths_with_module` does not exist on master.

Master's Span-specific path (`_PRELUDE_STRUCT_MODULES`, `_param_struct_paths`, the Span parameter tests) covers `Span` only. A user generic struct gets none of it, so the parameter's `Box[Int]` erases to a word and `b.get()` reads garbage.

## Next step

1. Read the rescued commit's `mojo/middle/infra_infer.py::_resolve_type` change (`git show c1694baaa -- mojo/middle/infra_infer.py`). It materializes generic-struct mentions in annotations only when `gen._is_elaborated_instantiation` is set. Master has the flag but not that hook.
2. Generalize master's Span-only parameter materialization to any generic struct the callee module declares or imports. Reuse `_module_declares_generic_struct` and `_struct_import_hops`, which master already has. Do not add a second parallel path.
3. Pin with the repro above as a `test_gimple.py` test that fails before and passes after. The rescued commit's three failing tests are the starting point.
4. Also check the callee-module import seeding (`c1694baaa`'s `_generic_struct_paths_with_module`). Without it, an annotation-only import is dropped from the instance TU.

Status: not started. Filed by the `fix-rescue-codegen-prelude-sort-is-not-resolved` round, 2026-12-09.
