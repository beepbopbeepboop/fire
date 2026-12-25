# TEST: test_gimple_module_passes pins a stale `_gmp_emit_main_statement_loop` signature

Found 2026-12-25 while running the narrow tests for the list-subclass
opaque-word fix. Unrelated to that change: the pin is stale on master.

## What I ran

    python3 tools/memslot.py --gb 8 --label module-passes -- python3 test_gimple_module_passes.py

## What I saw

    FAIL: _gmp_emit_main_statement_loop: signature is not 'def _gmp_emit_main_statement_loop(self, stmts: list, _device_explicit: set[str], _device_fallbacks: list, _device_kinds: dict, _device_parts: list[str], _emitted_closures: set[str], _emitted_env_allocs: set[str], func_parts: list[str], toplevel_stmts: list) -> None:'
    48 pass(es) pinned, gen_module_impl 8332/8337 lines, 1 failure(s)

## What I expected

The pinned signature in `test_gimple_module_passes.py` (`ROUND_2026_12_23`,
line 157) matches the real definition in `mojo/backend_gimple/module_gen.py`
(line 25280), which has two more parameters:

    _nvidia_ci_kernels: set, _device_exported: set

## Exact next step

Update the `_gmp_emit_main_statement_loop` tuple in
`test_gimple_module_passes.py`'s `ROUND_2026_12_23` to include
`_nvidia_ci_kernels: set, _device_exported: set` before `-> None`, then rerun
`python3 test_gimple_module_passes.py`.
