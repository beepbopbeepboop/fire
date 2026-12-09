# CODEGEN: compiled async methods are named by bare method name, so two classes collide

Found while fixing the contextlib part1 await-of-method defect (commit 753f91c87).

## Reproducer (measured 2026-12-08)

```python
class A:
    async def m(self, x: Int) -> Int:
        return x + 1

class B:
    async def m(self, x: Int) -> Int:
        return x + 100

async def main_async() -> Int:
    a = A()
    b = B()
    p = await a.m(1)
    q = await b.m(1)
    return p + q
```

`compile_to_gimple_with_cpp` returns OK, but the companion C++ defines
`static _mojoasync_m_Task _mojoasync_m_impl (int64_t self, int64_t x)` TWICE, with
different bodies (`+1` and `+100`). The module therefore fails to build as C++
(a redefinition), and both awaits resolve to the same unit name.

## Cause

Pass 2 of module_gen registers each async method as `_async_api[s.name]`, the
bare method name, and `_gen_cpp_async_unit` derives the C symbol base
(`_mojoasync_<name>`) from that bare name too. The second class overwrites the
first's registration, and its unit name collides at the C level. The same
bare-name key is what `await <recv>.<method>(...)` resolves through
(cpp_core `_cpx_await_expr`, the MemberExpr arm), so a call on `a` cannot be
told apart from a call on `b` by the registry alone.

## Expected

Each method gets a unit named by its receiver struct, e.g.
`_mojoasync_A_m` / `_mojoasync_B_m`, registered under `(struct, name)` (or a
qualified key), and the await resolves the receiver's static struct type to
that key. Until then the module should be refused rather than emitted with a
duplicate symbol.

## Next step (exact)

1. In module_gen's async pass 2 (`for _gm_id, s in sorted(_async_fns...)`),
   key method units by `<Struct>.<name>` and derive the base from the struct
   name, the way `_async_method_setup` already does for `__mgco_<Struct>_<name>`
   on the middle tier.
2. In cpp_core `_cpx_await_expr` MemberExpr arm, resolve the receiver's struct
   from `_infer_simple_expr_ctype(target.func.obj, ...)` (a `<Struct> *`) and
   look up the qualified key first; refuse (`_UnsupportedAsyncShape`) when the
   receiver type is unknown and the bare name is ambiguous.
3. Regression test next to `test_regress_codegen_async_aexit_vararg_call.py`:
   the reproducer above must compile to TWO distinct `_impl` symbols, and the
   ambiguous-receiver case must refuse rather than emit a duplicate.

## Second symptom: an async method's `self` is an untyped word (2026-12-08)

Found while landing part 2 of the contextlib split
(`bugs/CODEGEN_contextlib_aexit_dynamic_await_on_async_generator-part2.md`).
An async method's coroutine unit is built from a FunctionDef whose `self`
parameter carries no struct type (`fn.params == [('self', None)]`), so the unit
declares `self` as `int64_t` and every field read goes through the dynamic
`mojo_getattr_any`, which raises at run time:

```python
class AGCM:
    def __init__(self):
        self.gen = agen()          # a real value word since part 2
    async def first(self) -> Int:
        return await anext(self.gen)
```

Part 2 refuses the `await anext(self.gen)` line honestly
(`cpp_core._cpx_await_expr`), so the module falls back rather than miscompiling;
a plain field read `return self.x` in an async
method is refused by return-type inference for the same reason.

Fix: the same receiver-keying as above. Once the unit knows its struct, seed
`gen._cpp_gen_self_struct` / `_cpp_gen_self_fields` as
`_gen_cpp_generator_unit` does, and declare `self` as `<Struct> *`. Then drop
the part-2 guard and flip the test `test_field_held_generator_is_refused_not_miscompiled`
in `test_codegen_dyn_await_anext.py` to a compile-and-run check.
