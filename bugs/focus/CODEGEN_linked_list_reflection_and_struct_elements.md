# LinkedList[T]: Optional carrier and smaller remainders

Split from the (now fixed) `LinkedList[Int]` local-typed-`int64_t` bug. In a
`fire.py build` binary, construction, iteration, `reversed`, `pop`,
`check_bounds`, `hash`, struct elements and `print`/`str`/`repr` work and are
pinned (`test_linked_list_*.py`). Full round-by-round history is in git log of
this file.

## Status

### 2026-12-29: `prepend` / `insert`, and a one-letter element struct

`LinkedList` `prepend`/`insert` died for every element type, `Int` included,
and a `struct P` element did not work at all. Pinned by
`test_linked_list_prepend_insert.py`. What landed: a generic
`out r: Box[T]` result whose last statement assigns it is lowered to a return
(`mojo/middle/out_result.py`); `Pointer.unsafe_*` / `init_pointee_*` on a
struct pointer is never a phantom field or an unmodeled-base method;
`.value()` on an `Optional[...]` parameter carried as one word is the
identity; and a type name spelled like a parameter (`P`) is concrete when it
is a declared struct or a substituted type argument.

### 2026-12-28 (this round): `write_sequence_to` lowered in instantiation TUs

Root cause of the remaining stub in `LinkedList._write_self_to`: the call site is compiled inside an isolated generic instantiation TU where `_imported_generics` did not carry `write_sequence_to`, so `_lower_write_sequence_to` (which runs before the generic arm) was bypassed and the weak stub was emitted. Fix: register `write_sequence_to` as a prelude generic (`gimple_codegen._PRELUDE_GENERICS`, module `std.format._utils`), so `_register_imported_generics` registers it in every TU including instantiation TUs. Verified: `test_linked_list_format.py` PASS (real Mojo output), `compile_stdlib.py` 610/0, `build_stdlib_dylib.py` rc0 (254 modules, 0 skipped). One-line change in `gimple_codegen.py`.

### 2026-12-28: print / str / repr work end to end

Pin `test_linked_list_format.py` (suite `linked-list-format`); output matches
real Mojo except that it spells the parameter `SIMD[DType.int, 1]` for `Int`.
(Earlier entries expected `repr` to read `LinkedList[Int](1, 2, 3)`; real Mojo
prints `LinkedList[Int]([Int(1), Int(2), Int(3)])`.) What landed:

- `write_sequence_to(writer, element_fn, ...)` on the erased writer word is the
  runtime `mojo_write_sequence_to` (`emit_calls._lower_write_sequence_to`). The
  stdlib body's `_SequenceWriter` holds a pointer to the writer, which a FILE*
  word cannot be.
- A materialized struct's function-typed method parameter (`_write_self_to[f]`)
  is threaded: `elab_intu` records the concrete source (`_intu_struct_src`) and
  `_gmp_record_threaded_comptime_params` runs over the materialized structs.
  `self_ptr[].m[...]` resolves to the pointee struct.
- `write_to[T]` / `write_repr_to[T]` have function values
  (`emit_calls._lower_formatter_value`): a struct's own method, or a
  `mojo_fmt_*` runtime formatter.
- `print` / `str` of a `.mojo` struct with `write_to` and no `__str__` /
  `__repr__` use `write_to` (`emit_infra.writable_str_call`).

### 2026-12-30: items 2, 3, 4, 6 and 7 fixed

- Reflective default `write_to` / `write_repr_to` for a `Writable` struct
  (`mojo/middle/writable_defaults.py`; non-generic structs whose fields are
  scalars, `String` or such structs). `Float32` elements format, and a
  `Float32` passed to a function value is no longer truncated to an integer.
  `test_writable_reflective.py`.
- A `String` as a `Writer` (`s.write`, `x.write_to(s)`,
  `write_sequence_to(s, ...)`, `String()`). `test_string_writer.py`.
- `UInt64` literals above `Int64.MAX`, unsigned `//`, and `str` of a
  `UInt64`. `test_uint64_wide_literals.py`.
- A custom `Hasher` through `Some[Hasher]`: the runtime dispatches on the
  word (`mojo_hasher_register`), so no monomorphization was needed.
  `test_custom_hasher.py`, real Mojo's numbers.
- `fire.py run`: `hash()` of a `LinkedList`
  (`test_linked_list_hash_equality.py`).

## Remaining

1. **Erased-Optional carrier.** Empty `maybe_pop()` prints `0`, real Mojo
   prints `None`; `var y: Optional[Int] = 0` is falsy under `if y:`. Plan
   below.
2. Smaller differences seen while measuring, none list-specific:
   a `String` repr quotes like Python (`"a'b"`), Mojo writes `'a\'b'`;
   bare `repr(Float32(2.5))` prints `2.5`, Mojo `Float32(2.5)`; a
   `mut w: String` parameter's `w.write(...)` does not reach the caller;
   the reflective default skips generic structs and container fields.

### Optional carrier plan (2026-12-30)

`Optional[T]` is the word of `T` with 0 for `None`. That is exact when `T` is
pointer-carried (`String`, containers, structs, pointers) and wrong only when
`T` is a value scalar (`Int*`, `UInt*`, `Float*`, `Bool`), where `Some(0)` and
`None` are the same word. So the real `Optional`/`Variant` layout is not
needed; only value-scalar `T` has to change:

- representation: 0 for `None`, else a pointer to a one-word cell holding the
  value. `is None`, `if opt:` and `Optional[T]()` then work unchanged.
- producers (must be complete, a missed one is read as a pointer and
  crashes): every conversion of a `T` to an `Optional[T]` slot -- `return`,
  annotated local, argument to a parameter (imported and instantiated
  callees included), field store (replacing the `_is_some` side-band),
  `Optional[T](x)`, defaults, containers of `Optional[T]`.
- consumers: `value` / `unsafe_value` / `take` / `or_else` load the cell; `==`
  compares values; `print` / `str` / `repr` write `None` or the value.

`_mojo_type` erases `Optional[Int]` to `int64_t`, so the first step is a
single "annotation of this slot" query that all the producer sites above ask;
add the boxing only once it answers for every one of them. Pins to add:
`Some(0)` truthiness, `maybe_pop` on an empty and on a `0`-holding list, and
flip the `0` in `test_linked_list_pop_values.py` to `None`.
