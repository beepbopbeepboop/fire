# `await <callable-word param>()` stubs in the stack-switch (GIMPLE) backend

Filed 2026-12-12 from `bugs/hard/GATE_red_recover-land_2026-11-02-part5.md`:
the stage-1 closure dump is stub-free except for this one symbol, so
`bootstrap-stage1-transitive` cannot be turned back on until this is fixed.
That doc's rule applied here: this is **not** a one-symbol registration, so
part 5's jobs stay OFF and the fix gets its own doc.

## Symptom (measured 2026-12-12, HEAD `bdc029cd8`)

`python3 tools/suite.py --timeout 14400 bootstrap-stage1-transitive`
(deps `bootstrap-stage1-dumps` 42/42 ok):

```
FAIL bootstrap-stage1-transitive (1488s, peak 15.4 GB)
  exit 0, but the output contains
  '# ERROR: compiling imported module|unavailable in compiled mode'
```

No `# ERROR: compiling imported module` line occurs. The reject is the
dump's own stub report (`fire.py:2130-2132`). Enumerating stub
*definitions* in the produced `stage1/fire.ci` (the detector in
`fire.py:closure_has_stub_definition`) gives exactly **2 definitions of
1 name**:

```
__attribute__((weak)) int64_t __mgco_contextlib_w_start ()
  { mojo_print ((char *)"__mgco_contextlib_w_start: unavailable in compiled mode"); ... }
__attribute__((weak)) int64_t __mgco_contextlib_w_start (...)
  { ... same ... }
```

The only call site is in `__mgco_contextlib__run_word_body`
(`stage1/fire.ci` from `runtime/host_shims/contextlib.mojo:87-95`):

```mojo
async def _run_word(w):
    """Await one stored zero-argument async callback word..."""
    await w()
```

i.e. `_t4 = __mgco_contextlib_w_start ();` — the await drive calls a
trampoline for a generator named `w` in module `contextlib`. There is no
such generator; `w` is a parameter.

## Minimal probe (measured 2026-12-12)

`gimple_codegen.compile_to_gimple(src, do_imports=False)` (stack-switch,
the default), counting weak stub definitions in the output:

| source shape | stub definitions |
|---|---|
| `async def run_word(w): await w()` | 2 — `__mgco_w_start` |
| `async def run_word(cb): await cb()` | 2 — `__mgco_cb_start` |
| `async def run_word(w): f = w; await f()` | 2 — `__mgco_f_start` |
| `async def cb(): ...; async def run_word(): await cb()` | 0 |

So the defect is exactly *awaited callee is a bare name bound to a
callable value (parameter or local alias), not to a defined async def*.

## Root cause

* `mojo/middle/coro.py:_await_drive_stmts` (the stack-switch await
  rewrite) at its fresh-call branch unconditionally builds
  `h = {base}_start(args)` via `_drive_callee_base(name, scope, nested)`
  → `generator_base_name(name, _MODULE_QUALIFIER)`. For a parameter name
  that manufactures `__mgco_<module>_<param>_start`, which nothing
  defines; the emitter weak-stubs it and the await drives a no-op.
  Called from `_rewrite_async_stmts`, itself called by
  `_lower_one_async` / `_lower_one_async_gen` (which know `fn.params`
  but do not thread them into the rewrite).
* The C++ backend (`MOJO_CORO=cpp`) handles this shape correctly and
  separately: `lower()` returns before the stack-switch lowering
  (`coro.py` ~8704), and the cpp emitter's `_cpp_dyn_call_expr` /
  `_cpp_callee_is_dynamic_word` (`mojo/backend_gimple/cpp_core.py:2901,2949`)
  packs the call for `mojo_dyn_call` and drives the result with the
  type-erased DynAwaiter. `test_await_callable_param.py` pins that
  backend only (it pins `MOJO_CORO=cpp` at import, lines 29-33);
  `test_await_imported_class_ctor.py` (the `AsyncExitStack` end-to-end
  pin) likewise builds with `MOJO_CORO=cpp`. Neither pins stack-switch.
* Mixed-backend smell in the same shim: the nested
  `async def _run` in `push_async_callback` is lowered on the cpp side
  (`_mojoasync_..._run_make_closure` extern, defined only in a cpp TU —
  `mojo/backend_gimple/cpp_async.py:3923-3995`), while `_run_word` is
  lowered as `__mgco_`. In the pure-C stage-1 artifact the
  `_make_closure` symbol is an undefined extern (stage-2-cc's problem,
  part 2 of part 5), and a cpp closure word is a bound-method/vararg
  word whose call returns a `MojoAsync *`, **not** the
  `MojoGenerator *` the `__mgco` drive loop (`__mojo_gen_resume` /
  `_value` / `_destroy`) consumes. So "just call `mojo_dyn_call(w,...)`
  and keep the existing loop" would be type-confused; the loop itself
  must go through the dyn-async ops registry
  (`mojo/backend_gimple/module_gen.py` ~7608, `mojo_dyn_async_lookup`)
  or `_run_word` must be codegen'd on the same backend as `_run`.
* Adjacent, same shim, same mixed-backend cause (not the stage-1
  reject, recorded so it is not lost): `AsyncExitStack.callback`
  (sync twin) appends `0` for its nested `_run`
  (`stage1/fire.ci`: `_t3 = (int64_t)0; /* ct param or undeclared: _run */`)
  instead of the closure word `push_async_callback` gets.

## Fix plan (in order; stop at the first that proves out)

1. **Probe test first.** Add `test_await_callable_param_gimple.py`
   modelled on `test_await_callable_param.py` but *without* pinning
   `MOJO_CORO=cpp` (stack-switch is the default): build-and-run
   `await cb(1)` through a parameter, a word local (`w = mul; await w(..)`),
   and the shim shape (`AsyncExitStack.push_async_callback` + `async with`),
   each stdout-compared against CPython. Today the parameter/local
   cases print the stub text / nothing where CPython prints the value.
2. **Preferred: backend-consistency routing.** Find the per-function
   eligibility split that sent `_run` to cpp and `_run_word` to
   `__mgco` in the same compile (search the eligibility/pass code
   reached from `coro.py:lower` and `cpp_async.py` for where an async
   unit becomes `_mojoasync_*` vs `__mgco_*`). If routing
   await-of-dynamic-word units to the cpp companion is an existing
   predicate away, add the shape there: `_lower_one_async`'s rewrite
   input is where the awaited-name-is-a-parameter fact is knowable
   (thread `fn.params` + a `_scan_task_vars`-shaped local-alias scan
   into `_rewrite_async_stmts`, mirroring `_TASK_VARS` at
   `coro.py:5613`). The shim then lowers consistently and both
   `test_await_callable_param.py` shapes work by construction.
3. **Fallback: dyn-drive in the `__mgco` loop.** In
   `_await_drive_stmts`, when the callee name is a callable-word
   parameter/local (same threaded evidence as step 2) rather than a
   known async def (module `_ASYNC_FN_NAMES` / nested set / imported
   binding), pack args/kwargs (`mojo_list_new` + kinded appends +
   `mojo_args_extend_word`/`mojo_kwargs_merge_word` for spreads, as
   `_cpp_dyn_call_expr` does) and construct the handle with
   `mojo_dyn_call(word, list, dict)`; drive it through
   `mojo_dyn_async_lookup` ops instead of `__mojo_gen_resume`.
   Refuse (honest `_UnsupportedGeneratorShape`, never a stub) any
   argument shape the packing cannot type. This is the bigger change;
   do not land a zero-arg-only special case.
4. **Shim tail.** With either route, check the sync
   `AsyncExitStack.callback` `_run`-as-`0` emission above and fix or
   split it into its own probe if it survives.

Whichever route lands, the fix is done only when all of these pass
with the reject regexes in `tools/suite.py` unchanged:

* the new probe test (stack-switch build-and-run == CPython);
* `python3 test_await_callable_param.py` and
  `python3 test_await_imported_class_ctor.py` (cpp pins unregressed);
* the async suites that cover the touched rewrite
  (`test_gimple_async_runner.py`, `test_coro_*` targeted cases);
* `python3 tools/suite.py bootstrap-stage1-transitive` — PASS line in
  `build/suite.log`, and `stage1/fire.ci` has zero stub definitions
  by `fire.py:closure_has_stub_definition`.

Then part 5 re-enables: remove `disabled='bugs/gate-bootstrap-stage1-transitive.md'`
from `bootstrap-stage1-transitive` in `tools/suite.py`, delete that gate
doc, and take `bootstrap-stage1-transitive` out of both
`expected_disabled` censuses in `test_suite.py` (twelve → eleven).
Stage-2/3 remain part 5-part2's work.
