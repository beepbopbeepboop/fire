# CODEGEN: an async GENERATOR read as a value inside a compiled async body still spells `_root_globals.<name>`

Filed 2026-12-08 from the coroutine-body value-read fix for a plain async
function (the companion `.cpp` used to emit `f = _root_globals.known_cb;` for
`f = known_cb` inside another async body, fixed the same day: the body read
now answers `<base>_start` through a deferred `@@FNVALUE` placeholder). Async
GENERATORS were deliberately left out of that fix and still emit the same
broken spelling.

## Measured state (2026-12-08, this tree, MOJO_CORO=cpp)

Repro:

```python
import asyncio

async def agen(x):
    yield x

async def caller():
    a = agen
    return 1

def main():
    print(asyncio.run(caller()))
```

`gimple_codegen.compile_to_gimple_with_cpp` emits

```cpp
typedef struct _root_toplev {
  int64_t asyncio;
} _root_toplev;
...
    a = _root_globals.agen;
```

— a read of a field the module-globals mirror never carries (the async
generator is not a global variable), so the companion `.cpp` fails to compile
with `'struct _root_toplev' has no member named 'agen'`, exactly the error the
plain-async fix removed. The correct value word is
`(int64_t)(intptr_t)(void *)_mojoasyncgen_agen_start`.

Source: `cpp_core._cpx_ident_expr`'s async-value arm is gated on the early AST
set `_cpp_async_value_names`, which module_gen fills from `_async_fns` while
skipping `is_generator` nodes. Async generators are registered in
`_async_gen_api` (not `_async_api`/`_nested_async_api`), and their value
constructor has a different signature (`int64_t <base>_start(...)`, backed by
`_cpp_agen_start_refs`), which is why they were excluded from the plain-async
`MojoAsync *` extern path.

## Next step

1. Teach `module_gen._async_value_api` to scan `_async_gen_api` as a fourth
   registration map, returning its base/params (its `params` are already
   `(name, ctype)` pairs, unlike the plain-async maps' ctype strings).
2. Include async generators in `_cpp_async_value_names` (drop the
   `is_generator` skip) and have `_cpp_resolve_fnvalue_word` register an async
   generator's extern through `_cpp_agen_start_refs` (which already emits
   `extern "C" int64_t <base>_start (...)`) rather than the
   `MojoAsync *` `_cpp_fnvalue_start_refs` block.
3. Audit the C-side `_funcptr_` table (`_funcptr_target`, which shares
   `_async_value_api`) for the same shape: an async generator used as an
   ordinary function value currently gets its bare csym, which is defined
   nowhere.
4. Pin with a build+run case next to `test_async_fn_as_value.py`'s
   `coroutine_body_async_fn_value_builds_and_runs`: a parameter-less async
   body doing `a = agen; return a` driven by `asyncio.run(...)`, printing
   `a != 0`.

## Done when

The repro's companion `.cpp` stores `_mojoasyncgen_agen_start` (no
`_root_globals.agen` read), the generated program builds, links and runs, and
a build+run test pins it.
