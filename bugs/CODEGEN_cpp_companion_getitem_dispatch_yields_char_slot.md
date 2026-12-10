# CODEGEN: the cpp companion's `__getitem__` dispatch emits an int64_t call into a char*-typed yield slot (invalid C++)

**Symptom:** a generator that yields `v["key"]` where `v` is a user struct
defining `__getitem__` (the gdb.Value shape of Tools/gdb/libpython.py) fails
to build through the C++20 companion path with a g++ type error:

    co_yield /*Y:str*/ (Value___getitem__(v, (char *)("me_key")));
                                     ^ int64_t
    error: invalid conversion from 'int64_t' {aka 'long long int'} to 'char*' [-fpermissive]
    note: initializing argument 1 of '..._mojogen_gen_promise::yield_value(char * v)'

The `__getitem__` dispatch (6ed76a261, "cpp coroutine: dispatch str-keyed
subscript on a struct's `__getitem__`", `mojo/backend_gimple/cpp_core.py`'s
`_cpx_subscript_expr`) emits the method call — which returns the method's
declared type (`-> Int` = int64_t) — but the surrounding yield site keeps
the str-keyed subscript convention's static type (char*, the `/*Y:str*/`
yield kind), so the call lands in a `yield_value(char *)` slot.

## Measured (2026-12-09, master @ 0494f57b1, `fire.py build` + `g++ -fsyntax-only`, under memslot 8 GB)

1. **Struct-typed generator PARAMETER** — the libpython family shape.
   Stack-switch refuses struct-typed params (bugs/COMPILE_FAIL_Tools_gdb_libpython.md
   remaining-work item 2), so the companion is what runs:

   ```python
   struct Value:
       var _k: Int
       def __init__(out self, k: Int):
           self._k = k
       def __getitem__(self, name: String) -> Int:
           return self._k

   def gen(v: Value):
       yield v["me_key"]

   def main():
       v = Value(7)
       for x in gen(v):
           print(x)
   ```

   `python3 fire.py build` → the g++ error above. The equivalent Python
   program prints `7` (the value the rescue branch's build-and-run pin
   recorded for this shape, measured there).

2. **The LOCAL-struct shape** that `test_gimple.py`'s
   `generator_struct_getitem_dispatch_via_cpp_path` pins (under
   `_force_cpp_coro()`): that test asserts the call TEXT only
   (`"Value___getitem__(v, " in cpp_code`) and PASSES — but compiling that
   test's own generated .cpp with `g++ -std=c++20 -fsyntax-only` fails with
   the same invalid conversion (measured). The sibling
   `generator_struct_int_dispatch_via_cpp_path` DOES run a g++ syntax check;
   the getitem one does not, which is how the invalid C++ stayed unseen
   behind a green text pin.

A struct-param generator yielding a FIELD read (`yield v._k`) builds and
runs fine (prints 7, measured) — the mismatch is specific to the dispatched
subscript: the dispatch changes the emitted CALL's type but not the site's
static type.

## Expected

The dispatched call's declared return type flows into the yield/slot typing
(so the companion's .cpp compiles), and the program prints the method's
value — `7` — or, failing that, an honest refusal instead of a g++ internal
type error.

## Exact next step

In `mojo/backend_gimple/cpp_core.py`'s `_cpx_subscript_expr`, the
`__getitem__` dispatch arm (the `_cpp_struct_ptr_local` +
`_struct_defines_method(_getitem_struct, '__getitem__')` check, before the
str-key refusal): make the subscript expression's static type the method's
declared return ctype (resolved the way `_struct_method_csym`/
`_cpp_pad_struct_method_call_args` already resolve the method), so the
consumer — the coroutine yield-slot typing that produced `/*Y:str*/` here —
types the slot from the dispatch, not from the str-key convention. Then:

- extend `generator_struct_getitem_dispatch_via_cpp_path` to compile the
  generated .cpp with g++ the way the sibling int test already does, so the
  pin catches invalid C++;
- add a build-and-run case (the param shape above, prints 7) next to it.

## Why it matters

This is the companion path's verdict on the libpython.py family's core
shape (`ep['me_key']` on a gdb.Value entry): every struct-typed-parameter
generator of that shape reaches the companion (stack-switch refuses the
param), and today it fails the build with a confusing g++ conversion error
instead of producing a value or an honest refusal. Found while assessing the
unlanded branch `work/bug-compile-fail-tools-gdb-libpython-2` (the libpython
rescue) for landing; the assessment is recorded in
bugs/COMPILE_FAIL_Tools_gdb_libpython.md's Status.

Cross-reference: bugs/hard/COMPILE_FAIL_Lib_contextlib_request_for_member_module_in_something_not_a_structure_or_union.md
mentions a DIFFERENT `yield_value(char *)` mismatch (a str-field subscript's
render, fixed in an earlier round); this is the int64_t dispatch variant,
filed separately because the subject and fix site differ.