# LinkedList[T]: Optional carrier, custom Hasher and other remainders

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

## Remaining, with what was measured 2026-12-28

(Numbered from 2; item 1 is fixed.)

2. **`repr` of an element with `write_to` and no `write_repr_to`** (and of a
   `Float32` element) writes `<T: formatting unavailable in compiled mode>`;
   real Mojo formats a struct reflectively.
3. **`write_sequence_to` with a `String` writer** still prints nothing: the
   generic body is instantiated with a `char *` writer passed by value, so
   `writer.write_string` is stubbed and `Pointer(to=writer)` casts the value
   instead of taking its address.
4. **Large `UInt64` literals** (not list-specific):
   `print(UInt64(18446744073709551615))` prints a pointer-sized number.
5. **Erased-Optional carrier.** Empty `maybe_pop()` prints `0`, real Mojo
   prints `None`. Plan below.
6. **True `Some[Hasher]` monomorphization.** A custom hasher with a scalar
   `update(value)` is honored by scalar `__hash__`; one passed as an erased
   `Some[Hasher]` is not (`LinkedList.__hash__(h)` leaves a custom `h`
   untouched), and `_update_with_simd` / `update(Span[UInt8, _])` are never
   dispatched. Steps: (1) give a `Some[Trait]` parameter the concrete type the
   call site supplies (`mojo/middle/exprtypes.py`, `types.py`); (2) lower scalar
   `__hash__` to the hasher struct's own method (replace the runtime
   replication arm in `emit_methods.py`); (3) resolve `update` through the
   method table (`emit_resolve.py`); (4) measure whether
   `AHasher[key: SIMD[uint64, 4](0)]` materializes.
7. **Interpreter.** `fire.py run` uses a Python-list-backed `LinkedList` shim,
   not the stdlib source. `test_linked_list_hash_equality.py` fails there with
   `unhashable type: '_MojoLinkedListValue'`.

### Erased-Optional carrier: the 6-step unit (read 2026-12-25; line numbers are from then)

Removing `Optional`/`OptionalReg` from
`ERASED_WORD_STRUCTS` alone is not a safe partial -- it flips every
`NEVER_MATERIALIZED_STRUCTS` gate at once while the method/print/alias paths
still assume the erased-word representation. The 6 steps must land as one
verified unit.

**Correction to the existing 6-step sketch (step 2):** the real stdlib layout is
NOT `{_has_value: _Bool, value: T}`. `std/collections/optional.mojo` defines
`Optional[T]` as `var _value: Self._type` where
`comptime _type = Variant[_NoneType, Self.T]` (with niche optimization /
`DevicePassable` / `EnumLike` / trait conformance). "Materialize Optional[T]"
therefore means letting the compiler compile the REAL Optional struct/Variant
layout like any other generic struct, not inventing a fake layout. This is why
the blast radius is unbounded: materialization must satisfy the real Optional
methods and the Variant/niche machinery the stdlib Optional is built on.

**Exact touchpoints per step (read, not changed):**

- Step 1 (remove Optional/OptionalReg from erased set):
  - `mojo/middle/types.py:1305` `ERASED_WORD_STRUCTS = frozenset(('Optional','OptionalReg','Pointer','UnsafePointer'))`
    -> drop Optional/OptionalReg (keep Pointer/UnsafePointer). This also changes
    `NEVER_MATERIALIZED_STRUCTS` at `:1327` (union) and every gate that reads it.
  - `mojo/backend_gimple/module_gen.py:33360` util decl
    `('Optional', 'int64_t Optional(...);')` becomes invalid once Optional is a
    real struct (must be removed/reworked with the util table).
- Step 2 (materialize real Optional[T]):
  - `mojo/backend_gimple/emit_resolve.py:6206` `_materialize_generic_struct_mentions`
    declines `NEVER_MATERIALIZED_STRUCTS` bases; removing Optional from the set
    lets it through, but the real Optional generic body (Variant, niche, trait
    impls) must then compile. This is the likely source of the 2026-12-24
    stdlib-compile break (`cannot synthesize move constructor because field
    '_inner' has non-movable and non-implicitly-copyable type` in
    `test_optional.mojo` / `test_device_passable.mojo`).
  - `mojo/backend_gimple/elab_intu.py`: many erased-Optional assumptions (e.g.
    bounds-tuple `Optional(remaining)` modeled as raw payload word at ~2940-3020,
    alias materialization gates at ~3641-3665/3691-3700/3874/3925-3950/4039/4303-4335,
    NULL-word-0 alias sites). Every `Optional`-specific erased path must be
    audited against the real struct layout.
- Step 3 (retire NULL-word-0 alias sites in elab_intu):
  - `elab_intu.py` sites that build/assume erased Optional/Pointer zero words for
    `Optional[Pointer[...]]` / `Pointer[...]` aliases (see ~3863-3874, ~3925-3950,
    ~4039, ~4303-4335). Once Optional is a real struct, "empty Optional" is a
    default-constructed struct, not word 0.
- Step 4 (retype `.value()`/`.unsafe_value()`/`or_else`/`take` in emit_methods):
  - `mojo/backend_gimple/emit_methods.py:8832-8875` non-struct-pointer `.value()`
    identity for `Optional[Pointer[T]]` (erased-pointer fast path) and the
    generic raw-pointer method gate.
  - `emit_methods.py:9185-9245` struct-pointer receiver identity for
    `value/unsafe_value/take_pointee/unsafe_take_pointee` when no method exists
    (the erased `Optional[Pointer[S,o]]`-as-`S*` unwrap). This is the hottest
    semantic coupling: with a real Optional struct, these become real method
    calls / field reads, not pointer identity.
  - `emit_methods.py:2914-2945` `unsafe_take` consume-zero + tagged-Optional
    side-band clear (`_is_some` field) for field receivers.
  - `emit_methods.py:4153/12570` tagged-Optional side-band / Optional-parameter
    positional-slot handling.
  - Also audit `emit_funcs.py` (`_solver_erased_word` ~5975) and any codegen path
    that treats Optional as a word.
- Step 5 (print/repr: `None` when empty, else value):
  - `mojo/backend_gimple/emit_resolve.py` print/repr paths (see `_mojo_repr_*`
    / print formatting around Optional-word handling); currently an empty erased
    Optional prints as `0` because the word is 0. With a real struct, printing
    must consult the real Optional representation (or a dedicated Optional repr
    hook) rather than the word.
  - Pin to update: `test_linked_list_pop_values.py` (currently expects the empty
    `maybe_pop()` to print `0`, with a comment documenting erased-Optional
    semantics). Step 6 flips that to `None`.
- Step 6 (tests/verification, only as part of the same landing):
  - Update `test_linked_list_pop_values.py` expected empty-`maybe_pop()` output to
    real-Mojo `None` (and remove/update its "erased Optional word (0)" comment).
  - The doc references `test_erased_word_structs_not_materialized` -- no such
    test file exists in this worktree (`ls test_*erased*word*` empty); confirm
    the intended pin name/location before inverting it.
  - Run `python3 compile_stdlib.py -j8` and `python3 build_stdlib_dylib.py` and
    targeted Optional/linked-list quick tests. Full gate/bootstrap are owner-run.

**Safe landing sequence (recommended):** do NOT flip step 1 globally first.
Instead (a) prototype materialization of Optional[T] behind a narrow path while
keeping Pointer/UnsafePointer erased and while Optional is still in the erased
set for existing paths; (b) make the real Optional struct compile in isolation
(resolve the move-ctor/Variant/niche blocker the 2026-12-24 note hit); (c) only
then switch the method/print/alias consumers (steps 3-5) and flip the set
(step 1) together; (d) update pins (step 6) and run stdlib compile+dylib+quick
tests. Because (a)-(c) change representation, they are not individually
semantics-preserving; the "unit" is (c)+(1)+(3)+(4)+(5)+(6) landing together
with (b) proven first. If (b) cannot be made to compile, the carrier change is
blocked on Variant/niche/move-ctor support for Optional's real layout.

Evidence gathered by reading
`mojo/middle/types.py`, `mojo/backend_gimple/{emit_methods,emit_resolve,elab_intu,module_gen,emit_funcs}.py`,
`std/collections/optional.mojo` (stdlib), and `test_linked_list_pop_values.py`.
