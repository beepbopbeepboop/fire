# CODEGEN: default-backend cases of test_await_callable_param.py are red on master

## What I ran / saw (2026-12-13)

`python3 tools/memslot.py --gb 8 --label x -- python3 test_await_callable_param.py`
on master 7b30647ed (before the eligibility fix in this branch's commit):

    9 passed, 3 failed
    FAIL default_backend_param_await_chain:  emission mismatch: ['__mgco_run_word_st...']
    FAIL default_backend_nested_async_noawait: compile raised RuntimeError: cannot compile module:
         function(s) _run ... Unsupported shape(s): _run: calling captured function 'callback':
         argument must be a scalar int64_t/double/_Bool/char* expression.
    FAIL default_backend_async_with_pair:    emission mismatch: ['__mgco_CM___aexit___start',
         '__mgco_CM___aenter___start', '_mojoasync_CM']

After the eligibility fix (`_await_stmt_ok` accepts callable-word callees, see the commit
that adds this doc): `default_backend_param_await_chain` PASSES, no new failure. The other two
remain red; `default_backend_async_with_pair` now reports only `['_mojoasync_CM']`.

Also red on the same base, unrelated to the callable-word path:
`python3 test_await_imported_class_ctor.py` -> `imported AsyncExitStack constructed in
coroutine body: expected 'body\nexited x 7\n', got ''`.

## What I expected

All cases of `test_await_callable_param.py` green on the default (stack-switch) backend, and
`test_await_imported_class_ctor.py` green.

## Next step

1. `default_backend_nested_async_noawait`: the stack-switch eligibility judges `_run` ok but the
   lowering refuses the captured-function call `callback(...)` (argument must be a scalar). Decide
   whether the captured-callable argument should be lowered (the dyn-word path) or the function
   refused cleanly for the C++ backend; then make the judge and the lowering agree.
2. `default_backend_async_with_pair`: the `async with` manager `CM` emits `_mojoasync_CM` where the
   stack-switch drive loop expects `__mgco_CM___aenter___start`/`__aexit___start`. Find which
   pass claims `CM` (the `_async_with_check_struct_manager` / `_ASYNC_CM_STRUCTS` fixpoint) and
   make the claim and the emitted symbols agree.
3. `test_await_imported_class_ctor.py`: reproduce `AsyncExitStack` construction inside a coroutine
   body with `python3 tools/memslot.py --gb 8 -- python3 test_await_imported_class_ctor.py`.
