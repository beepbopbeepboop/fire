"""Regression test: a unit whose companion .cpp references the dyn-async
runtime symbols must have `#include <fire_async_runtime.h>` in its main C.

`fire.py build_executable` and `driver.compile_program` decide whether to
link `runtime/fire_async_runtime.cpp` by the textual check
`'fire_async_runtime.h' in c_code` on the generated main C. The companion
.cpp preamble (which emits the DynAwaiter/SleepAwaiter machinery calling
`mojo_dyn_async_*`/`mojo_async_schedule_*`) was conditioned on
`_supported_async or _supported_async_gen or ...`, but the main-C prelude
(`_gmp_emit_agen_word_prelude` in module_gen.py) omitted
`_supported_async_gen` -- and a struct-yielding async generator has
`agen_word` false, so `_has_agen_word` missed it too. Such a unit's .cpp
referenced runtime symbols its .c never asked the linker for: the
self-host build died at link with undefined `_mojo_dyn_async_lookup` /
`_mojo_async_schedule_ready` (measured on the struct-yielding agen below,
and reached by the self-host closure's contextlib async generators).

The fix keys the main-C prelude on the same condition as the .cpp
preamble. This pins the invariant both link routes rely on: dyn-async
references in the .cpp imply the include (and exactly one MojoAsync
typedef) in the .c.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# The C++20-coroutine companion is the path that references the runtime;
# pin it before importing the codegen (same pin as
# test_await_callable_param.py).
os.environ.setdefault('MOJO_CORO', 'cpp')

from gimple_codegen import compile_to_gimple_with_cpp


def _check(name, src, max_typedefs=2):
    c, cpp = compile_to_gimple_with_cpp(src, do_imports=False)
    references_runtime = ('mojo_dyn_async' in cpp
                          or 'mojo_async_schedule' in cpp)
    if references_runtime:
        assert 'fire_async_runtime.h' in c, (
            f"{name}: companion .cpp references the dyn-async runtime but "
            f"the main C lacks <fire_async_runtime.h> (the link routes key "
            f"on that include):\n{c[:800]}")
    # Two prelude sites can both emit the typedef for a plain-async unit
    # (pre-existing, legal C); the agen-only case must emit it exactly
    # once (prelude yes, narrow block no -- see module_gen.py).
    typedefs = c.count('typedef struct MojoAsync MojoAsync;')
    assert typedefs <= max_typedefs, (
        f"{name}: MojoAsync typedef emitted {typedefs} times:\n{c[:800]}")
    print(f"PASS  {name}")


def main():
    _check("struct_yielding_agen", """\
class P:
    def __init__(self, x: int):
        self.x = x

async def agen(p: P):
    yield p
""", max_typedefs=1)
    _check("int_yielding_agen", """\
async def agen():
    yield 1
""")
    _check("plain_async", """\
async def f():
    return 1
""")
    print("ALL PASSED")


if __name__ == "__main__":
    main()
