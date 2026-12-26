# LinkedList[T]: off-path methods still stubbed; no end-to-end run

Split from the (now fixed) `LinkedList[Int]` local-typed-`int64_t` bug: `var l =
LinkedList[Int](1, 2, 3)`, `l.__iter__()` and `it.__next__()` lower to the
materialized structs and real calls (pin `test_generic_struct_local_linked_list.py`).

## Status

### 2026-12-25 partial (4th): scalar `__hash__(hasher)` honors concrete struct hasher with scalar `update` (custom-hasher repro)

**Reproducer (minimal, compiled wrong before):** `/tmp/test_custom_hasher_scalar.mojo`
```mojo
struct MySumHasher:
    var total: Int
    fn __init__(out self): self.total = 0
    fn update(mut self, value: Int): self.total = self.total + value
    fn finish(var self) -> Int: return self.total

fn main():
    var h = MySumHasher()
    var x: Int = 42
    x.__hash__(h)
    print(h.finish())
```
Expected: `42`. Compiled before fix: printed `0` (custom hasher ignored).
`fire.py run` (interpreter): `TypeError: expected 0 arguments, got 1` for this
manual `scalar.__hash__(hasher)` shape (interpreter mismatch; not changed).

**Root cause:** `mojo/backend_gimple/emit_methods.py` (scalar `__hash__` 1-arg
intercept, ~2988-3030) hardcoded AHasher runtime replication
(`mojo_hasher_update_int/double/float/bytes`) and cast the hasher arg to the
`int64_t` runtime-hasher word regardless of the hasher's actual type. So a
concrete custom hasher struct was misinterpreted as a runtime AHasher heap word
(its state never updated); `finish()` read the untouched custom struct field.
This is the same "runtime replication, not true Some[Hasher] monomorphization"
limitation recorded for Decision B.

**Landed (minimal safe partial):** when the lowered hasher arg is a concrete
struct pointer type with a scalar-compatible `update(self, value)` method
(int/float/cstr second param), emit a direct call to that `update` instead of
the runtime replication. Default/erased path unchanged: when the hasher is the
`int64_t` runtime word (`mojo_hasher_new` / `Some[Hasher]` erased to word), the
existing AHasher replication remains.

**Verified:** reproducer now compiles+runs => `42`. `compile_stdlib.py -j8`:
PASSED 610 / FAILED 0 (0 unexpected). `build_stdlib_dylib.py`: built
`build/libmojostdlib.arm64.dylib` (254 modules + runtime), rc0. Targeted pins:
`test_linked_list_hash_values.py` PASS (oracle, matches real Mojo bit-for-bit),
`test_linked_list_hash_step1.py` PASS. `test_linked_list_hash_equality.py`
fails in this worktree under `fire.py run` interpreter with
`TypeError: unhashable type: '_MojoLinkedListValue'` (interpreter path; not
touched by this codegen change).

**Remaining (true Some[Hasher] monomorphization still open):** this does NOT
honor a custom hasher passed as erased `Some[Hasher]` (param still lowered to
`int64_t` dynamic-dispatch word; see `feed(mut a: Some[Accum])` lowering) and
does NOT dispatch the real Hasher trait protocol (`_update_with_simd(SIMD[...])`
/ `update(Span[UInt8, _])`) — only scalar-compatible `update(value)`. Full fix
needs the documented plan: (1) give `Some[Trait]` params a concrete type when
call site supplies one (middle/`exprtypes.py`+`types.py`), (2) lower scalar
`__hash__` to `<hasher>._update_with_simd/update` on monomorphized hasher
struct (replace runtime-replication arm in `emit_methods.py`), (3) resolve
hasher `update` through normal method table (`emit_resolve.py`), (4) materialize
`AHasher[key: SIMD[uint64,4](0)]` (SIMD value-param) through existing generic
instantiation — still unmeasured — and keep default path correct. Item 2
(`Some[Writer]`) reuses step 1.

### 2026-12-25 partial (this session): iterator-form `write_sequence_to` still not usable; param-struct-path discovery fixed

- Reproduced current repro on this tree after a fresh dylib build:
  `/tmp/ll_repr3.mojo` (`repr(LinkedList[Int](1,2,3))`) built+ran and printed `0`
  (exit 0). No `write_sequence_to: unavailable in compiled mode` string was
  present in the rebuilt binary or dylib; the observed failure mode is now a
  wrong/empty repr result rather than the explicit stub message recorded above.
- Minimal isolated repro (`from std.format._utils import write_sequence_to`,
  iterator overload, 2-arg call with a capturing closure) initially printed
  `_SequenceWriter: unavailable in compiled modeNone`, confirming the
  iterator-form generic *was* selected/instantiated but its body could not
  resolve `_SequenceWriter` (same-module generic struct, constructor used
  without explicit brackets) inside the instantiation context.
- Fix landed in `mojo/backend_gimple/emit_resolve.py::_param_struct_paths`:
  also discover bare generic-struct constructor/name uses (`Name(`) in the
  template body, and fall back to checking the callee's own `module_src` via
  `source_declares` when the declaring module name cannot be resolved. This
  makes same-module generic structs like `_SequenceWriter` discoverable for
  generic instantiations.
- After this fix (fresh CAS), the minimal repro no longer emits the
  `_SequenceWriter: unavailable in compiled mode` stub; instead it prints an
  empty/`None` result (`[]` in the wrapped probe). Manual elaboration
  (`elaborate.Elaborator.elaborate_generic_call(..., ['String'], arg_count=2)`)
  shows the iterator overload instantiates as
  `write_sequence_to_1_W_6_String` with params
  `['char *', 'int64_t', 'int64_t', 'int64_t', 'int64_t']` (callable/trait
  element_fn and StaticString defaults erased to `int64_t`), which explains the
  unusable runtime behavior. The indexed overload
  (`write_sequence_to[3](s, element)`) also builds but returns a broken/`None`
  result in a small repro, so the remaining blocker is generic instantiation of
  `write_sequence_to` callable params (not just `_SequenceWriter` discovery).
- Required checks (this session): `python3 compile_stdlib.py -j8` -> PASSED 610
  / FAILED 0 (0 unexpected). `python3 build_stdlib_dylib.py` -> built
  `build/libmojostdlib.arm64.dylib` (254 modules + runtime), rc0.
- Next step: make iterator-form `write_sequence_to` instantiation preserve a
  callable element_fn (and/or lower this call shape safely) so the LinkedList
  `_write_self_to` path actually writes elements; then re-verify
  `LinkedList[Int](1, 2, 3)` repr.

### 2026-12-25 partial: FormatStruct.params renders `TypeNames[...]()` type names (TypeNames/`0` symptom)

`mojo/backend_gimple/emit_methods.py` (`FormatStruct.params()` handler): when a
`params(...)` arg is a `TypeNames[...]()` constructor call, emit the
compile-time type parameter names directly as a string literal instead of
lowering/stringifying the zero-field `TypeNames` value (which rendered as `0`
because `TypeNames.write_to` compiles to an empty no-op and the zero-field struct
lowers to an int word).

Evidence (repro unchanged):
`python3 fire.py build /tmp/ll_repr3.mojo -o /tmp/ll_repr3_bin2 && timeout 5 /tmp/ll_repr3_bin2`
now prints `write_sequence_to: unavailable in compiled modeLinkedList[Int]()`
(was `...LinkedList[0]()`). The type name is correct; elements/brackets are
still missing because the iterator-form `write_sequence_to(writer, element_fn)`
generic overload remains unresolved/uninstantiated (weak stub still called).
The `write_sequence_to` iterator overload resolution/instantiation and the
`TypeNames.write_to` body (size-param overload) remain open.

Checks run (codegen change): `python3 compile_stdlib.py -j8` -> PASSED 610 /
FAILED 0 (0 unexpected). `python3 build_stdlib_dylib.py` -> built
`build/libmojostdlib.arm64.dylib` (254 modules + runtime), rc0.

### 2026-12-25 partial (5th): iterator write_sequence_to diagnosed (no fix landed)

**Repro (both still failing, verified this session):**
- `/tmp/ws_repro.mojo` (direct iterator overload, String writer): builds, prints
  `None` (expected `[0, 1, 2]`). `s` is unchanged after call (`before:` repro).
- `/tmp/ll_repr3.mojo` (`repr(LinkedList[Int](1,2,3))`): builds, prints
  `write_sequence_to: unavailable in compiled modeLinkedList[Int]()`.

**Root cause (ws_repro, confirmed):** the inferred generic instantiation is
`write_sequence_to_1_W_5_Int64` (`nm` shows it). The String local `s` is typed
as `int64_t` in var_types (String is an int64_t word handle per module_gen
`('String', 'int64_t String(...)')`), so
`_inferred_arg_mojo_type`/`elaborate.infer_type_args` binds `W=Int64`.
The instantiated body then dispatches `writer.write_string(...)` on an Int64
word and cannot mutate the actual String handle -> no output, `print(s)` shows
`None` (empty String prints as `None` in this compiled mode). A small
emit_resolve.py probe (fallback to var_types/_actual_types + prefer `String`
over Int64 when provable) does not trigger because the type is erased to
`int64_t` before inference; left as harmless/narrow plumbing only.

**Root cause (ll_repr3, confirmed symptom):** only the weak stub
`_write_sequence_to` is present (`nm`), so the iterator overload was not
instantiated inside `LinkedList._write_self_to` (generic struct method
instantiation context). Manual probe confirms the elaborator CAN instantiate it:
`elaborate.Elaborate().elaborate_generic_call_inferred(src, 'write_sequence_to',
['int64_t','int64_t'], origin_module='std.format._utils')` returns
`write_sequence_to_1_W_5_Int64`. Therefore the failure is in the real compiler
call path (likely _elaborate_generic_call returning None in that instantiation
context / generic not registered in _imported_generics/_sibling_generic_paths,
or elaboration exception swallowed). Not fixed.

**Next step:** (1) for ll_repr3, instrument/trace why `_elaborate_generic_call`
returns None for `write_sequence_to(writer, iterate)` inside instantiated
`_write_self_to` (check _imported_generics/sibling_generic_paths, then catch
the swallowed exception). (2) for the Int64-writer instantiation, make writer
method dispatch work on word-typed writer handles (String/Some[Writer]) so the
instantiated body actually writes; alternatively preserve concrete writer type
through inference. (3) re-test ll_repr3 expecting `LinkedList[Int](1, 2, 3)`.

### 2026-12-25 plan (no code landed): erased-Optional carrier 6-step unit -- concrete touchpoints

No code changes landed (and none attempted). The 2026-12-24 note in this doc is
confirmed by reading the code: removing `Optional`/`OptionalReg` from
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

**Status:** no code landed; plan only. Evidence gathered by reading
`mojo/middle/types.py`, `mojo/backend_gimple/{emit_methods,emit_resolve,elab_intu,module_gen,emit_funcs}.py`,
`std/collections/optional.mojo` (stdlib), and `test_linked_list_pop_values.py`.

### 2026-12-24 diagnosis (no code fix landed): repr end-to-end blockers isolated

Repro (unchanged): `python3 fire.py build /tmp/ll_repr3.mojo -o /tmp/ll_repr3_bin && /tmp/ll_repr3_bin`
with `LinkedList[Int](1,2,3)` prints
`write_sequence_to: unavailable in compiled modeLinkedList[0]()` (wrong).

Evidence (disassembly / symbols of `/tmp/ll_repr3_bin`, arm64):

- `write_sequence_to` exists ONLY as a weak stub:
  `_write_sequence_to` is `mojo_print("write_sequence_to: unavailable in compiled mode"); return 0`.
  So the real iterator overload was never instantiated/emitted.
- `_LinkedList_11_ElementType_3_Int__write_self_to` IS compiled and calls that stub
  (end of the function calls the stub symbol). The nested closure
  `_write_self_to_iterate` IS compiled and its funcptr is taken. The callback
  invocation path runs; it dies at the `write_sequence_to(writer, iterate)` call.
- `_TypeNames_...['Int']_write_to` IS compiled but its body is an empty no-op
  (stores args, returns; no writes). Source needs a nested parametric closure
  `elements[i: Int](mut w: Some[Writer])` plus
  `write_sequence_to[size=Self.Ts.length](writer, elements, open="", close="")`,
  which the codegen does not lower; the broken empty body means the type param
  contributes no text. The `0` in `LinkedList[0]()` comes from that param being
  rendered as an integer `0` through the variadic-pack write path (separate from
  the empty write_to body; a direct `t.write_to(s)` leaves `s` corrupted to
  `None` / later `len` fails with "object of type 'int' has no len()").
- The size-param overload of `write_sequence_to` is also mis-resolved in
  compiled single-TU: `write_sequence_to[size=3](s, el, open="[", close="]")`
  mangled to the `*Ts` variadic-pack overload (`write_sequence_to_8__x002ATs...`)
  and crashed at runtime (recursive `mojo_mark_as_tuple` / SIGSEGV). A direct
  2-arg iterator-form call resolves to the unmangled unknown stub (no
  instantiation). Both point to overload selection/instantiation failure for the
  generic free function (3 overloads in `std.format._utils`; the callable-trait
  / comptime-param shapes are not matched).

Most tractable blocker (assessment): make the iterator-form
`write_sequence_to(writer, element_fn)` resolve+instantiate (or add a narrow
lowering) so `_write_self_to` can actually emit elements. Secondary: make
`TypeNames[*Ts].write_to` emit the compile-time type names (or lower the
size-param `write_sequence_to`) so params render as `Int` not `0`. Neither fix
landed in this session (no code changes).

### 2026-12-24 partial (3rd): FormatStruct `.fields(cb)` callback invocation (mechanism) wired

`mojo/backend_gimple/emit_methods.py` (tracked FormatStruct handle, `fields`
arm): when `fields()` gets exactly 1 arg and that arg is an IdentExpr naming a
nested closure in the current function's `_closure_envs`/`_all_closures`, emit a
direct call to the lifted closure with `(env, writer_word)` instead of
stringifying the closure value. This matches the LinkedList `write_repr_to`
shape (`def write_fields(mut w: Some[Writer]) {self_ptr}: ...;
FormatStruct(...).fields(write_fields)`). A MojoBoundMethod* single-arg value
is also invoked via `mojo_bound_method_call_1`. Normal single-value and
multi-arg `fields(...)` still stringify as before.

Verified (compiled with `fire.py build`, run binaries): simple no-capture
callback `FormatStruct(writer,"P").fields(write_fields)` where `write_fields`
does `w.write("x=", 42)` prints `P(x=42)`. Existing simple value case
`FormatStruct(writer,"P").fields(self.x)` still prints `P(2)`.
`python3 compile_stdlib.py -j8`: PASSED 610 / FAILED 0 (0 unexpected).
`python3 build_stdlib_dylib.py`: built libmojostdlib (254 modules + runtime), rc0.

Remaining / not solved here: the real LinkedList callback body is still not
end-to-end correct. A repro mirroring LinkedList (`write_fields` captures
`self_ptr = UnsafePointer(to=self)` and does
`w.write("x=", self_ptr[].x, ", y=", self_ptr[].y)`) compiles but crashes at
runtime (segfault; generated closure body mis-lowers the captured UnsafePointer
dereference as a list `mojo_list_get_int`, so the pointer/capture typing inside
the lifted closure is wrong). The callback invocation itself is now emitted;
fixing the captured-UnsafePointer / `self_ptr[]` field access inside such
closures is the next blocker for LinkedList `repr`/`write_repr_to` via
FormatStruct.

### 2026-12-24 (interpreter): linked_list import-path/Pointer-shim gaps narrowed; ref-return assignment supported

Reproduced (concrete, `fire.py run` interpreter): `from std.collections.linked_list import LinkedList;
for x in LinkedList[Int](1,2,3): print(x)` printed `0` forever (same symptom
as the 2026-12-13 note) because `std.collections.linked_list` fell through the
`std.*` auto-stub and returned a stub `LinkedList`. Also reproduced a
linked_list-shaped safe-Pointer pattern failing in interpreter:
`alloc[T](n).unsafe_leak()` + `init_pointee_move` / `destroy_pointee` raised
`'_MojoPointer' object has no attribute ...`, and `node.next_ptr() = ...`
(ref-return method assignment) raised `Cannot assign to CallExpr`.

Landed (interpreter-only, `myinterpreter.py`): (1) shim
`std.collections.linked_list` to the same Python-list-backed `LinkedList` as
`std.collections` (AutoStubNamespace with LinkedList/Optional/List bound) so
the real module path no longer auto-stubs to infinite-0 iteration; (2) shim
`std.memory` / `std.memory.alloc` with buffer-backed `alloc`/`dealloc`
(free-function, subscriptable `alloc[T](n)`, tolerant of Layout arg) over
`_MojoPointer`; (3) add `_MojoPointer.unsafe_leak()`, `unsafe_write()`,
`init_pointee_move/copy()`, `destroy_pointee()`, `take_pointee()`,
`move_pointee_into()`; (4) support narrow ref-return method assignment in
`_assign_target` for `obj.m() = v` when `m` is a no-arg BoundMethod whose body
is `return self.<field>` (the linked_list `next()`/`prev()` shape); (5)
`LinkedList` shim repr now includes the captured element type name
(`LinkedList[Int](1, 2, 3)`).

Evidence (targeted): `python3 fire.py run` on the linked_list module-path iter
case prints `1 2 3`; a Pointer+alloc+Optional+ref-return-method chain
(`alloc(...).unsafe_leak()`, `init_pointee_move`, `Optional[Pointer[Node,...]]`,
`value()[]`, ref-getter read/assign, `destroy_pointee/free`) prints `1 2 3`;
`repr(LinkedList[Int](1,2,3))` prints `LinkedList[Int](1, 2, 3)`;
`python3 -m pytest -q test_myinterpreter.py` -> `1 passed`.

Remaining (interpreter): the real stdlib `linked_list.mojo` implementation is
still not end-to-end interpretable (generics/traits/parametric structs/ref
semantics/origins/`alloc(Layout[...].single())` typing patterns beyond these
shims); safe `Pointer` modeling remains incomplete in general (no real memory
model/origins, no full safe-Pointer API surface, no general ref-return lvalues
beyond the `return self.<field>` getter case). The Python-list-backed LinkedList
shim remains the supported interpreter path.

### 2026-12-24 partial (2nd): repr() builtin now renders via write_repr_to/write_to too

`_repr_value` (`mojo/backend_gimple/emit_resolve.py`, `ends_in_star` arm)
now falls back to `mojo_repr_from_method` (new runtime helper in
`runtime/fire_runtime.c`/`.h`) when a struct has `write_to`/`write_repr_to`
but no `__repr__`, so `repr(p)` prints `Point(2, 7)` instead of
`<... object at 0x...>`. A plain struct defining only `write_repr_to`
now renders correctly through both `print()` and `repr()`. stdlib compile
green (610/0), linked_list pins green.

### 2026-12-24 partial: Item 2 reflection step (1)+(2) for plain (non-generic) structs — `_mojo_repr_<S>` now renders via `write_to` through a memory-backed writer word

`_lmc_file_handle` (`mojo/backend_gimple/emit_methods.py`) now answers
`write_string(...)` the same way it answers `write(...)` (route to
`int_write`), so an erased `Some[Writer]` word can accept both spellings.
`_mojo_repr_<S>` (`mojo/backend_gimple/module_gen.py`) for a plain
(non-generic, `_1_T_`-free) struct with no user `__repr__` and no
`@dataclass` but a `write_to` now allocates an `open_memstream` FILE*
(the erased writer word), calls `write_to(obj, word)`, and returns the
accumulated buffer as an owned string — instead of `<... object at 0x...>`.
Multi-argument `writer.write(a, b, ...)` is now lowered argument-by-argument
(int/float scalars go through `mojo_repr_int`/`mojo_repr_float`), so a
compiled struct with `write_to(self, mut w): w.write("Point(", self.x, ", ", self.y, ")")`
prints `Point(2, 7)` (single-TU compiled path verified). Generic
instantiations (e.g. `Span`) are deliberately excluded: their
`write_to`/`write_repr_to` carry a hidden parameter that `func_param_types`
does not record, so calling them as `(obj, writer_word)` would fail to
compile the module. `write_repr_to`-specific rendering (repr semantics,
quotes) is NOT yet wired — `write_to` (str semantics) is used for both —
because `write_repr_to`'s hidden-parameter arity is not yet verified
against the generated C signature. Blast radius verified: `compile_stdlib.py`
PASSED 610 / FAILED 0 (0 unexpected), `build_stdlib_dylib.py` rc0 (254
modules, 0 skipped), linked_list pins green, and the single-TU compiled
binary prints `Point(2, 7)`.

Remaining for Item 2: (a) verify `write_repr_to` arity and wire it for
repr semantics; (b) handle generic instantiations (Span etc.) — likely
needs the FormatStruct builder (step 3) or a per-struct generated shim with
the correct signature; (c) the erased-Optional carrier, true `Some[Hasher]`
monomorphization, and the interpreter path remain open.

### 2026-12-15 locus 1 (a20n474): imported CopyCounter pinned in-tree; inference/materialization verified, location is in-tree-only by design

`test_linked_list_copycounter_element.py` extended with the imported half
(suite job `linked-list-copycounter-element`, unchanged registration):
`from test_utils import CopyCounter` with bare `CopyCounter(10)` /
`CopyCounter(copy=x)` / `LinkedList[CopyCounter]` iteration, compiled
single-TU with the source path anchored under
`STDLIB_PATH/test/collections/` (the `compile_stdlib.py` context; anchor
is a path string, no file created in the stdlib tree -- resolution walks
up from the path in `_resolve_test_relative_module`). Asserts no bare
extern, `_alloc_CopyCounter` materialized, exact stdout `10/1/1/2/2`.
PASS direct under memslot gb8, peak 0.2 GB, both halves. No compiler
change was needed for the in-tree shape: imported-generic materialization
and `_d2_ctor_args` inference already fire there (census probe). The
out-of-tree erasure (same source from a scratch dir: no `_alloc_`,
`AttributeError: value`) is the measured scoping of the stdlib-internal
`test_utils` package -- real Mojo likewise resolves it only in-tree --
recorded, not "fixed" by a global fallback. Remaining loci unchanged:
Item 2 reflection, erased-Optional carrier, true `Some[Hasher]`,
interpreter iteration.

### 2026-12-15 census (a20n474, branch work/a20n474-codegen-linked-list-reflection, base 95fcf54a0): ancestry verified; all loci reproduced verbatim; link-mode _colorize blocker gone on this base

Census only (this commit precedes any code). Ancestry (`git merge-base
--is-ancestor` vs `95fcf54a0`): `bda402f8a` (check_bounds, closed),
`9d908eda8` + `5df4a257a` (a20n58 `_colorize` partial landing),
`0873d9797` (doc move back, a20n97 step0), `4d7a35a9d`/`fdbd89d32`/
`f6149e90b`/`b42032796` (rounds 1-4 fixes), `a13c39616`, `768a778d6`,
`7b096d2b7` (prelude-sort stack), `e8a7135b8` -- ALL ancestors. Pins
present: `test_linked_list_copycounter_element.py`,
`test_linked_list_hash_values.py`, `test_generic_struct_local_linked_list.py`,
`test_linked_list_bracketed_iter.py`, `test_linked_list_iteration.py`,
`test_linked_list_dunder_reversed.py`, `test_linked_list_reversed.py`,
`test_linked_list_pop_values.py`, `test_linked_list_link_mode_builds.py`,
`test_linked_list_check_bounds.py`, all suite-registered in `check`.

Reproductions on this base (memslot gb8, reference/single-TU or link-mode
`driver.compile_program` as stated; verbatim shapes from the pins):

- Local `CopyCounter` pin: PASS (peak 0.3 GB).
- Link-mode blocker UPDATE: `test_linked_list_pop_values.py` PASS in link
  mode (peak 0.8 GB, binary built and ran). The 2026-12-13 entry's
  dylib `_colorize` load crash ("every link-mode binary dies") no longer
  reproduces on this base for this pin; link-mode run pins are therefore
  re-verifiable end-to-end at the reference half. (The gb30 self-host
  binary clause is separate: parent note says gb30 builds are currently
  RED at gcc compile, `_is_instance` int-conversion x7, lane a20n470
  owns -- not re-measured in this census; binary clauses below are
  measured via the fleet-form gb30 route when reached, never assumed.)
- Imported `CopyCounter` (`from test_utils import CopyCounter`, bare
  `CopyCounter(10)`/`CopyCounter(copy=x)`, `LinkedList[CopyCounter]`
  iteration): IN-TREE (probe file placed under the stdlib checkout's
  `test/collections/`, the `compile_stdlib.py` context) materializes
  `_alloc_CopyCounter_1_T_5_Int64_17_trivial_x005Fcopy_5_False`, no bare
  extern, RUNS `10/1/1/2/2` single-TU -- imported-generic materialization
  and `_d2_ctor_args` inference DO fire in-tree. OUT-of-tree (same source
  from a scratch dir): no `_alloc_CopyCounter`, binary dies
  `AttributeError: value` (element erased). So the imported gap is
  location-only (`_resolve_test_relative_module` walk-up <=6 from the
  compiled file, `mojo/middle/funcs_shared.py:2992`), not inference.
  Note the stdlib's own `test/collections/test_linked_list.mojo` uses
  `LinkedList[CopyCounter[]](CopyCounter(), ...)` in-tree.
- Item 2 reflection: `print(Ctr(7))`, `repr`, `print(LinkedList[Int])`,
  `print(LinkedList[Ctr])` all print `<llreflect.<S> object at 0x...>`
  (single-TU run rc 0). `write_to` bodies lower `writer.write(...)` to
  `int_write(writer, ...)` (file-handle arm, `emit_methods._lmc_file_handle`);
  `FormatStruct` path stubs `_write_self_to()`/`params()`/`fields()`
  (3 stub lines per TU). Locus unchanged: `module_gen._emit_reflection_dispatch`
  `_erep` gate (line ~3634) honours only user `__repr__`.
- True `Some[Hasher]`: custom `SumHasher(Hasher)` passed to
  `l.__hash__(h)` -- `h.finish()` prints `0`, `hash(l)` prints the
  replicated-AHasher word (`-2610848379663007685` signed). Reproduced.
- Erased-Optional carrier: empty `LinkedList[Int]().maybe_pop()` prints
  `0` (real Mojo: `None`); `.or_else(-1)` also stubbed/prints `0`
  (`int64_t.or_else() stubbed`). Reproduced single-TU.
- Interpreter: `fire.py run` on `for x in LinkedList[Int](1,2,3): print(x)`
  never advances -- 6,946,816 lines of `0` in 20 s (timeout kill),
  matching the round-4 measurement. `_LinkedListIter.__next__` body
  (`self.curr = self.curr.value()[].next()`, Optional[Pointer] ref
  return) is the suspect shape in `myinterpreter.py`'s pointer/Optional
  handling; its own lane per prior entries.

Order of attack this round (reference-half loci first, pin per locus,
commit per green locus): (1) imported `CopyCounter` location/materialization
in-tree pin at suite level; (2) Item 2 step (1)+(2) for a plain local
`write_to` struct (string-accumulating writer word + `_mojo_repr_<S>`
via `write_to`/`write_repr_to` when no `__repr__`), `FormatStruct`
builder (3) only if (1)+(2) land; (3) interpreter iteration if a bounded
locus presents. Erased-Optional carrier and true `Some[Hasher]`
monomorphization stay as recorded unbounded designs unless a bounded
locus appears during (1)/(2). Binary (self-host) clauses of any pin are
measured via `tools/memslot.py --gb 30 -- tools/selfhost_probe.py build
<ABS>` and reported precisely, per parent note on the current gb30 wall.

### 2026-12-13 resume (a20n97, branch work/a20n97-codegen-linked-list-reflection): CopyCounter narrowed to the IMPORTED struct; new local-shape pin; Item 2 locus pinpointed; link-mode runs blocked upstream

Doc moved back `bugs/xhard/` -> `bugs/` (`0873d9797`, alone). No
compiled-path files touched this round (pin + suite registration + this
doc only), so no stdlib/test_gimple re-measure is owed.

**CopyCounter (item 1) -- misdiagnosed locus corrected, local half pinned.**
Measured on master `a13c39616`: a FAITHFUL LOCAL CopyCounter (generic,
`T = NoneType` + `*trivial_copy: Bool = False` defaults, three `__init__`
overloads incl. the comptime assert over
`Self.T.__copy_ctor_is_trivial`) with BARE `CopyCounter(1)` constructions
in `LinkedList[CopyCounter]` materializes as the plain `CopyCounter`
struct (`_alloc_CopyCounter()` + value overload, no bare extern) and
RUNS correctly single-TU (`10`, copy-count `1`, forward `1,2`, len `2`).
So the bare inferred ctor is NOT the gap for a struct the TU can see --
the comptime assert and overload set do not decline it. The failing
spelling is the IMPORTED one, and there the import itself is wrong/lost:
`from std.datatypes import CopyCounter` (both existing pins) names a
module that does not exist in the current stdlib checkout (the real
definition is `test_utils/types.mojo`, re-exported by
`test/test_utils/__init__.mojo`); that spelling lowers to
`extern int64_t CopyCounter(...)` + `_t1 = CopyCounter (10);` and erases
the element to `int64_t`. `from test_utils import CopyCounter` compiled
from outside the stdlib tree likewise erases (`_t1 = (int64_t)10;`,
`Node` value field `int64_t`): `_resolve_test_relative_module`
(`mojo/middle/funcs_shared.py`) only walks up <=6 dirs from the compiled
file, so `test_utils` is locatable only in-tree. Next step, exact: probe
`LinkedList[CopyCounter]` bare from a file compiled IN the stdlib test
tree (the `compile_stdlib.py` context, where test_utils resolves) and
measure whether imported-generic materialization + `_d2_ctor_args`
inference then fire; `compile_stdlib.py` (product entry, ~(D)) already
records the sibling bare-`CopyCounter(1)` list-literal refusal there.
**Pin:** `test_linked_list_copycounter_element.py` (suite
`linked-list-copycounter-element`, `tiny`, measured 0.2 GB, `check`
bucket), single-TU harness like `linked-list-hash-values`; asserts no
bare extern in the C plus exact stdout. PASS direct and via suite.

**Link-mode run blocker (new, pre-existing on master, not this lane):**
every `driver.compile_program` binary dies at load in the stdlib dylib:
`_colorize_Argparse_no_colors -> _mojo_dispatch_getattr ->
AttributeError: __dataclass_fields__` (dyld toplevel ctor). Verified
identical on unmodified master for `linked-list-bracketed-iter` (direct
and via suite) and `linked-list-iteration`; this is the a20n58 partial
landing (`9d908eda8`, landed `5df4a257a`, "_colorize init unmasked two
defects deeper"). All link-mode run pins are therefore currently
unverifiable end-to-end; TU-only pins still pass
(`test_generic_struct_local_linked_list.py` PASS,
`test_linked_list_hash_values.py` PASS, new copycounter pin PASS).
Re-running the link battery belongs after the `_colorize` lane lands.

**Item 2 (`write_to` dispatch) -- locus pinpointed, still unbounded.**
`print(x)` on a struct: `emit_infra` tries `__str__`/`__repr__` dunders,
else the reflection dump `_mojo_repr_<S>`; `module_gen.
_emit_reflection_dispatch` honours only a user `__repr__` override and
otherwise emits `<module.Name object at 0x...>` for a plain struct --
measured for both `LinkedList[Int]` and a local `Ctr` with only
`write_to`. Mojo `Writable` structs define `write_to`/`write_repr_to`,
never `__repr__`, and this backend has no `write_to` arm at all: a
`write_to` body dispatches `writer.write(...)` through the boxed-object
getattr protocol on the erased writer word, and there is no runtime
string-builder writer to hand it. Even then, `LinkedList.write_to`'s own
body stubs (`_write_self_to`/`params`/`fields`, the `std.format`
`FormatStruct` reflection builder) sit underneath. Needs, in order:
(1) a string-accumulating writer word the boxed dispatch can call;
(2) `_mojo_repr_<S>` rendering via `write_repr_to`/`write_to` when no
`__repr__` exists (`module_gen._emit_reflection_dispatch`, `_erep` gate);
(3) the `FormatStruct` builder lowering for `LinkedList.write_to`.
Not attempted (programme-sized, recorded here as the next round's plan).

**Other remainder, re-measured:** erased-Optional carrier -- design
stands from round 4, not attempted (unbounded; do not special-case
print). True `Some[Hasher]` -- round-4 measurement stands (`finish()` 0
for a custom hasher; no concretization landed on master since).
Interpreter -- `fire.py run` on `for x in LinkedList[Int](1,2,3)` still
does not terminate (15 s wall backstop kill, no advancing output).

**Verification this round:** new pin PASS (direct under memslot gb8 and
as suite job `linked-list-copycounter-element`, peak 0.2 GB);
`test_linked_list_hash_values.py` PASS; `test_generic_struct_local_linked_list.py`
PASS; `linked-list-bracketed-iter` FAIL (dylib `_colorize` load crash,
identical on master -- blocker above); `test_suite.py` 593 passed /
10 failed, all pre-existing categories (disabled-marker census, estate
undeclared-12 not including the new file, budget literals, dangling
refs, formal doc index) -- the new registration is recognized
(`a registered test file with tests has a __main__` PASS, file absent
from the undeclared list).

**Remaining:** imported `CopyCounter` (in-tree probe next, above);
erased-Optional carrier (round-4 design; 2026-12-24 experiment: removing
`Optional`/`OptionalReg` from `ERASED_WORD_STRUCTS` alone breaks stdlib
compile — `cannot synthesize move constructor because field '_inner' has
non-movable and non-implicitly-copyable type` in `test_optional.mojo` and
`test_device_passable.mojo` — confirming the 6-step design is required as a
unit, not piecemeal; reverted); true `Some[Hasher]`
monomorphization; interpreter iteration (2026-12-24 progress: `Optional[T]` is now backed by
a Python value-or-None in the interpreter (`_MojoOptionalType`/`_MojoOptionalValue`),
so `Optional[Int](5)` is truthy and `.value()` returns 5. `LinkedList[T]` is
now backed by a Python list (`_MojoLinkedListType`), so
`for x in LinkedList[Int](1, 2, 3): print(x)` prints `1 2 3` (was infinite
0s). The interpreter path is now functional for the linked_list iteration
symptom. Remaining interpreter gaps: safe `Pointer` modeling (not needed now
that LinkedList is list-backed), and `repr(LinkedList(...))` printing the
Python list repr `[1, 2, 3]` instead of `LinkedList[Int](1, 2, 3)`). Item 2 reflection steps (1)+(2)
landed for plain (non-generic) structs (print + repr via write_to/
write_repr_to through a memory-backed writer word; 2026-12-24 commits).
Step (3) (FormatStruct builder lowering) is the next code locus. Measured:
`LinkedList_..._write_repr_to` lowers `FormatStruct(writer, "LinkedList")`
to the erased word, then stubs `int64_t.params()` and `int64_t.fields()`
(stubbed) — the builder is never emitted. The compiler has no
FormatStruct lowering at all: `params(*args)` erases to one slot while the
call passes two (hence the existing refusal in `_ensure_generic_struct`).
Implementation needs: (a) a runtime FormatStruct builder (open_memstream
writer + a header "LinkedList(...)" + field dump), or reuse the erased-word
int_write path; (b) lower `FormatStruct(writer, name)` to allocate the
builder word; (c) lower `.params(...)` to write the type-name list; (d)
lower `.fields(cb)` to invoke cb (which calls `_write_self_to`) into the
builder; (e) return the accumulated string. The plain-struct `write_to`
path (steps 1+2) is the template; LinkedList's `write_to` uses
`_write_self_to[f=fmt.write_to[...]](writer)` which the compiler must lower
as a method call with a function-pointer argument. This is feature-sized;
start with a single-type-param, single-field struct to pin the lowering
before tackling LinkedList.

Plus, repr semantics for generic instantiations (Span etc., whose
write_to/write_repr_to carry a hidden parameter) is still owed. Plus, upstream: the dylib `_colorize` load crash gating all
link-mode run pins.

### 2026-12-13 partial fix (struct elements link; prelude-lane re-measure; Optional carrier assessed)

**Current-master re-measure** (temp worktree at master `768a778d6` +
this branch's three commits cherry-picked, measured there, temp
removed): (a) `check_bounds` is CLOSED upstream -- landed in
`bda402f8a` ("check_bounds emitted at the call site", in the
prelude-sort stack): master's own `linked-list-check-bounds` pin
passes in that tree and indexed `pop(1)`/`maybe_pop(0)` are silent
with exact stdout. Struck from Remaining below; this branch's base
predates it, so it arrives with master at landing, not from this
branch. (b) Struct elements still failed on current master with the
identical undefined `_int64_t_unsafe_value` (local struct and
`Optional[Int]`, forward and bracketed shapes); `CopyCounter`
additionally cannot be located in link mode (`std.datatypes`
unlocatable, pre-existing on master too).

**Root cause + fix (this round, `elab_intu._erased_pointee_struct`):**
the scalar-only gate `all(a in _TYPE_MAP for a in pargs)` declined
`Node[Ctr]`/`Node[Optional[Int]]`, leaving `LinkedList`'s
`_head`/`_tail` erased to `int64_t *`; `current.unsafe_value()` in
`index()` then composed the undefined extern `_int64_t_unsafe_value`
(`Node[Ctr]` itself grafts fine). The gate now also accepts a
concrete capitalized type-name argument (struct element types);
residual `Self.` arguments still decline (`_is_concrete` rejects the
`Self` head), and the pointee struct itself is still
NEVER-declined. Measured post-fix on current master **and** on this
branch: local-struct forward loop and bracketed backward loop link
and run (`10, 20` / `20, 10`), `Optional[Int]` bracketed links and
runs. `CopyCounter` single-TU: the `_int64_t_unsafe_value` reference
is gone, but its bare inferred construction `CopyCounter(10)` still
lowers to an undefined bare extern (no `CopyCounter_1_T_3_Int`
instance materialized) -- a separate pre-existing gap, recorded
below.

**Pin:** `test_linked_list_bracketed_iter.py` extended (suite
`linked-list-bracketed-iter`): bracketed construction now also steps
backward over a local-struct element and an `Optional[Int]` element
in link mode, CPython-twin checked.
**Verification:** suite battery 10 passed, 0 failed (the round-3
nine plus `linked-list-bracketed-iter`; `stdlib-syntax` at
`MEMLIMIT_GB=12`); standalone generic-struct pin passes; direct
`compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected); direct
`build_stdlib_dylib.py --no-cache` rc 0, skip 0; `test_gimple.py`
486 passed / 10 failed both ways, identical failure sets (this tree
vs temp worktree at round-3 commit `f6149e90b`).

**Erased-Optional carrier -- assessed, NOT attempted (unbounded).**
Enumeration: `ERASED_WORD_STRUCTS` (`mojo/middle/types.py:1240`:
Optional/OptionalReg/Pointer/UnsafePointer) is read by the mention
materializer (`emit_resolve`), the in-TU alias/field routes
(`elab_intu._erased_pointee_struct`/`_is_self`, `_eval_pointer_fields`,
`_comptime_alias_values` erased-ptr NULL-word-0 sites), method unwrap
(`emit_methods` struct-pointer `.value()`/`.unsafe_value()` arm), and
`module_gen`'s util declarations. An empty `maybe_pop()` prints `0`
because the erased word carries no `has_value`: a carrier means
either materializing `Optional[T]` as a real struct (explicitly
guarded against -- `test_erased_word_structs_not_materialized` pins
the measured regression) or a side-band pair return changing every
Optional-returning function's ABI. Implementation-ready design if
pursued: (1) remove Optional/OptionalReg from `ERASED_WORD_STRUCTS`;
(2) materialize `Optional[T]` as `{_has_value: _Bool, value: T}` with
default `has=false`; (3) retire the NULL-word-0 alias sites in
`elab_intu` (erased-ptr zero-arg calls become the default struct);
(4) retype `.value()`/`.unsafe_value()`/`or_else` consumers in
`emit_methods` to field reads; (5) print/repr arm: `None` when
`has=false` else the value (this entry's symptom); (6) invert
`test_erased_word_structs_not_materialized`, update
`test_linked_list_pop_values.py` EXPECTED (empty `maybe_pop()` ->
`None`), `test_optional*` pins, then stdlib + bootstrap
byte-identity re-measure. Blast radius is every Optional site in
stdlib and the compiler's own source -- not bounded, not attempted.

**Next items measured (not fixed):** custom `Hasher` -- a
`SumHasher(Hasher)` passed to `l.__hash__(h)` compiles and runs but
`h.finish()` is 0 (update never dispatched to the custom hasher; the
replicated AHasher word is used, `hash(l)` correct) -- true
`Some[Hasher]` monomorphization still owed (2026-11-01 plan steps
1-4 below). Item 2 -- `print(l)`/`repr(l)` fall back to
`<__main__.LinkedList... object at 0x...>` (the `write_to` reflection
path is not dispatched). Interpreter -- `fire.py run` on a
`LinkedList[Int]` iteration infinite-loops printing `0`
(31M lines in 120 s, timeout kill): the iterator never advances in
`myinterpreter.py`, its own lane.

**Remaining:** `CopyCounter`-class elements (bare inferred ctor
extern, above); erased-Optional carrier (design above); true
`Some[Hasher]` monomorphization; Item 2 reflection dispatch;
interpreter iteration. (`check_bounds` struck -- closed upstream in
`bda402f8a`.)

### 2026-12-13 partial fix (bracketed `_LinkedListIter[...]` construction links)

**Constructing `_LinkedListIter[...](...)` directly in user code now
links and steps backward in link mode** (kwarg short form, full
positional form, and forward-default form; `Int` and `String` struct
elements; `__next__` stepping plus resumed iteration). Measured
pre-fix: the graft walked `_LinkedListIter`'s sites and enqueued its
`__init__` parameter mention `Pointer[LinkedList[Self.Element],
MutAnyOrigin]` -- the plain `comptime Element = Int` alias evaluation
leaves `Self.Element` standing, `_is_concrete` passes it (head before
`[` only), and an explicit user `Pointer` import opened the gate --
grafting a bogus `Pointer[LinkedList[Self.Element]]` instance (1304
mangled mentions) whose bodies reference undefined
`___get_litref_as_mvalue` helpers at link. The direct-`__reversed__()`
program never hit it (no explicit `Pointer` import in its main
module).

Fix (`elab_intu._collect_inner` enqueue gate, same decline discipline
as the round-2 brace arm): skip NEVER-materialized bases
(`Pointer`/`Optional`/... -- the sibling route in `emit_resolve`
already declines them; this gate did not) and any argument still
carrying a residual `Self.` mention (unresolvable at this locus;
alias pairing enqueues its own resolved keys, annotation resolvers
read `Self.<alias>` through `comptime_aliases`). Decline = do not
enqueue; the mention keeps its existing erased/resolver path.

**Pin:** `test_linked_list_bracketed_iter.py` (suite
`linked-list-bracketed-iter`, `tiny`, measured 0.2 GB, `check`
bucket): one combined link-mode program through
`driver.compile_program`; stdout equals both the pinned text and a
CPython twin. Fails pre-fix (link: undefined litref helpers), passes
post-fix.
**Verification:** suite battery 9 passed, 0 failed
(`linked-list-iteration`, `linked-list-pop-values`,
`linked-list-link-mode-builds`, `linked-list-hash-values`,
`linked-list-reversed`, `linked-list-dunder-reversed`, `silentnoop`,
`stdlib-syntax` at `MEMLIMIT_GB=12`, `preflight`); standalone
`test_generic_struct_local_linked_list.py` passes; direct
`compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected); direct
`build_stdlib_dylib.py --no-cache` rc 0, skip 0; `test_gimple.py`
486 passed / 10 failed both ways with identical failure sets (this
tree vs a temp worktree at the round-2 commit `fdbd89d32`).

**Remaining:** a NON-erased struct element (`CopyCounter`, a local
struct, `Optional[Int]`) in `LinkedList[T]` still does not link in
either mode -- measured identical at baseline `fdbd89d32` (undefined
`_int64_t_unsafe_value` from the instance TU's `_mojo_index` helper;
single-TU additionally a bare `_CopyCounter` alloc): the instance-TU
dependency family `CODEGEN_prelude_sort_is_not_resolved` owns, not
duplicated here; the `check_bounds` stub noise on indexed
`pop(i)`/`maybe_pop(i)` (same family, out of scope this round); the
erased-Optional empty `maybe_pop()` print (prints the word `0` where
real Mojo prints `None` -- needs a `has_value` carrier the erased
Optional model deliberately does not materialize, measured regression
guard `test_erased_word_structs_not_materialized`; not a print-site
special case); true `Some[Hasher]` monomorphization; Item 2
(`std.format` reflection stubs); and the interpreter path.

### 2026-12-13 partial fix (direct `l.__reversed__()` works)

**A direct `l.__reversed__()` call now yields a working backward
iterator in link mode for Int, Float64, Float32, String, Bool and
UInt64** (`it.__next__()` stepping, resuming `for x in it` after
stepping, `for x in l.__reversed__()`, empty list, container intact
afterwards). Three defects, measured pre-fix on the single-TU C
(`forward_5_False` 0 occurrences; `__reversed__` returning a `MojoSet *`
cast to `int64_t`):

1. **Materialization.** The `forward=False` instantiation its return
   annotation names was never enqueued: the substituted annotation
   carries a trailing comma (`_LinkedListIter[Int,origin_of(self),
   forward=False,]`) whose empty piece failed the concreteness gate in
   both mention splitters (`elab_intu._mentions`,
   `emit_resolve._materialize_generic_struct_mentions` -- now drop empty
   pieces, as the parser accepts the spelling), AND the bracket kwarg
   bound positionally in `bind_type_args` (`origin='forward=False'`).
   `bind_type_args` now synthesizes the parser's `kw_names` split from
   embedded top-level `name=value` entries naming a declared parameter
   (the compiler path's guard, mirrored at the bind locus; also drops
   empty pieces), and `_deduce_prefix_from_rest` learns `MutAnyOrigin`
   and normalizes an origin EXPRESSION (`origin_of(...)`, `x.origin`)
   to it -- only shapes that previously refused outright are rescued
   (`MutOrigin` still binds as written, measured). Post-fix the mention
   binds `{mut: True, ElementType: Int, origin: MutAnyOrigin,
   forward: False}` on every route, the same instantiation the alias
   route builds.
2. **Body.** `return {Pointer(to=self)}` lowered as a set literal.
   `emit_stmts._lower_return_brace_struct`: a brace literal in return
   position whose declared return type is a registered struct pointer
   constructs that struct (positional `SetExpr` / `field=value`
   `DictExpr` through `_lower_struct_constructor`, gated on a
   resolvable `__init__` overload before any emission). Genuine
   set/dict returns declare `MojoSet *`/`MojoDict *` and are untouched.
3. **Direct-iterator loop.** `for x in l.__reversed__()` refused as
   unsupported -- and so did the control `for x in l.__iter__()`
   (pre-existing): an iterator's own `__iter__` registers an `int64_t`
   return and poisoned `_gen_for_struct_iter`'s `iter_base`. The bare
   branch now requires a struct-pointer return spelling; the receiver's
   own `__next__` drives the loop.
   (Supporting guard: `_bind_simd_mentions` declines on an unparseable
   template instead of crashing the compile -- measured on a `scatter`
   call in a newly grafted body; mirrors the guarded parse beside it.)

**Pin:** `test_linked_list_dunder_reversed.py` (suite
`linked-list-dunder-reversed`, `tiny`, measured 0.3 GB, `check`
bucket): one combined link-mode program through
`driver.compile_program` plus bind-locus unit checks for the bracketed
mention spellings; stdout must equal both the pinned text and a
CPython twin mirroring the shapes. Fails pre-fix (set cast to
`int64_t`, `__next__` prints 0), passes post-fix.
**Verification:** suite battery 8 passed, 0 failed
(`linked-list-iteration`, `linked-list-pop-values`,
`linked-list-link-mode-builds`, `linked-list-hash-values`,
`linked-list-reversed`, `silentnoop`, `stdlib-syntax` at
`MEMLIMIT_GB=12`, `preflight`); standalone
`test_generic_struct_local_linked_list.py` passes; direct
`compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected);
`test_gimple.py` 486 passed / 10 failed both ways with identical
failure sets (this tree vs a temp worktree at the round-1 commit
`4d7a35a9d`).

**Remaining:** constructing `_LinkedListIter[...](...)` directly in
user code still fails to link (measured: a bogus grafted
`Pointer[LinkedList[Self.Element]]` instance references undefined
`___get_litref_as_mvalue`/`___get_mvalue_as_litref`; the same failure
in the single-TU link) -- the bracketed MENTION binds and materializes
(above), the bracketed CONSTRUCTION call does not; the `check_bounds`
stub noise on indexed `pop(i)`/`maybe_pop(i)` (weak stub still in the
C, measured; locus is `CODEGEN_prelude_sort_is_not_resolved` steps
1-2, `links_out`/`_instance_import_text`, whose lane is active -- not
duplicated here); the erased-Optional empty `maybe_pop()` print; true
`Some[Hasher]` monomorphization; Item 2 (`std.format` reflection
stubs); and the interpreter path.

### 2026-12-12 partial fix (`reversed(LinkedList)` iterates backward)

**`for x in reversed(l)` (and `reversed(l)` in value position) now
iterates `LinkedList[T]` BACKWARD for Int, Float64, Float32, String,
Bool and UInt64 in link mode** (empty list, break/continue,
re-iteration, container-not-consumed and a nested reversed-inside-forward
loop all correct). Measured pre-fix: `reversed(LinkedList[Int](1, 2, 3,
4))` printed `1 2 3 4` (likewise `1.5 2.5 3.5`, `a b c`) -- the loop
called the forward `__iter__` overload.

Dispatching to `__reversed__` is not available, measured on the
single-TU C: `LinkedList___reversed__` returns `int64_t` over a body
that builds a `MojoSet *` (the `return {Pointer(to=self)}` brace literal
lowered as a set literal, hashing `self` into it), and
`forward_5_False` occurs 0 times -- the `forward=False` instantiation
its return annotation names is never materialized. Root cause of that,
measured directly on `bind_type_args`: the mention
`_LinkedListIter[Int, origin_of(self), forward=False]` binds
POSITIONALLY to garbage (`mut='Int'`, `ElementType='origin_of(self)'`,
`origin='forward=False'`, `forward='True'` -- the `name=value` bracket
kwarg is never parsed on this route, and the `mut` prefix cannot be
deduced from `origin_of(self)`), so elaboration refuses and the mention
erases to `int64_t`.

Fix (`emit_calls._lower_reversed_struct_iter`, gated on a registered
`__reversed__` in the struct method signature table): the
eagerly-reversed-copy model `_lower_builtin_reversed` already uses for
list/str/bytes, driven through the container's FORWARD iterator -- the
resolution `_gen_for_struct_iter` performs (ref `__iter__` overload
preferred, raise-exhaustion setjmp frame or `__has_next__` loop) --
collecting elements into a `MojoList *` through the accessor `__next__`'s
element type needs, then `mojo_list_reverse`. All checks run before any
emission; an undrivable shape declines to the old fallthrough unchanged.

**Pin:** `test_linked_list_reversed.py` (suite `linked-list-reversed`,
`tiny`, measured 0.7 GB, `check` bucket) builds one combined program
through `driver.compile_program`. Fails pre-fix (forwards above),
passes post-fix. Adjacent pins pass via the suite runner
(`linked-list-iteration`, `linked-list-pop-values`,
`linked-list-link-mode-builds`, `linked-list-hash-values`,
`silentnoop`); the standalone
`test_generic_struct_local_linked_list.py` passes. Stdlib: direct
`compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected); direct
`build_stdlib_dylib.py --no-cache` rc 0, skip count 0 (the
`stdlib-dylib` suite job is disabled under `bugs/gate-stdlib-dylib.md`;
`stdlib-syntax` passed via the suite). `test_gimple.py` (its suite job
was then disabled while the `gimple` gate job was red): 486 passed, 10 failed both
ways, failure sets identical before/after (stash-verified).

**Remaining:** a direct `l.__reversed__()` call is still broken (the
set-literal body and the `forward=False` materialization above -- the
kwarg-binding fix in `bind_type_args` plus its mention routes in
`emit_resolve._materialize_generic_struct_mentions` and
`elab_intu._collect_inner`/`_materialize` is the recorded next step for
it); the `check_bounds` stub noise on indexed `pop(i)`/`maybe_pop(i)`
(the `links_out` gap of `CODEGEN_prelude_sort_is_not_resolved`); the
erased-Optional empty `maybe_pop()` print; true `Some[Hasher]`
monomorphization; Item 2 (`std.format` reflection stubs); and the
interpreter path.

### 2026-12-12 partial fix (`pop`/`maybe_pop` return values)

**`pop()`/`maybe_pop()` (no-arg) now return the popped value for every
element type.** `unsafe_take_pointee` on a struct element lowered to the
pointee's own address in all three arms (`emit_methods`' erased-pointer
guard, `_lmc_pointer_word`, `_lower_pointer_method`) -- "the address IS
the value" -- but take is a move OUT: `pop`/`maybe_pop` do
`var node = nn.unsafe_take_pointee()`, `dealloc(nn)`, then
`return node^._into_value()`, reading freed storage. Measured garbage:
Float64 tail 2.5 printed `5.06e-321` (freed chunk's first word 1024 as
double bits), Int/String tails printed `1024`/`534`. (Not link-mode
specific -- the single-TU C has the identical shape; attribution here
corrects the earlier entries' "in link mode" framing.) Fix: the struct
arm bit-copies the pointee into fresh storage (malloc + memcpy, size via
`_c_sizeof_helper` -- `sizeof` is an invalid GIMPLE operand), as the
scalar arm already loaded a copy. The copy leaks one node allocation per
take (the taken value is consumed by `_into_value`/`deinit` paths that do
not free it in this codegen) -- benign here, noted for honesty.

**Pin:** `test_linked_list_pop_values.py` (suite
`linked-list-pop-values`, `tiny`, measured 0.8 GB, `check` bucket).
Fails pre-fix (garbage above), passes post-fix. Stdlib before/after
counts unchanged (FAILED 0, skip 0 -- measured with the fix; baseline
0/0 was established last round and the pull in between did not move
`test_gimple.py`'s failure set: 503 passed, the same 10 pre-existing
failures, Counter pin still PASS).

**Observed, not fixed here:** indexed `pop(i)`/`maybe_pop(i)` return
correct values but print `check_bounds: unavailable in compiled mode`
(glued, no newline) to stdout -- `_get_node_ptr` calls the generic
`@inline` `check_bounds[...]`, which is not elaborated into the instance
TU (the `links_out` collection gap of
`CODEGEN_prelude_sort_is_not_resolved`); the stub is a weak
`mojo_unavailable_callable`. Empty-list `maybe_pop()` prints the erased
Optional word `0` where real Mojo prints `None` (Optional-of-scalar
erasure drops `has_value`; pre-existing semantics, pinned as-is).
`reversed(LinkedList)` iterates FORWARD: `_lower_builtin_reversed` falls
through unchanged for struct arguments, `__reversed__`'s body
(`return {Pointer(to=self)}`) lowers the struct literal as a set
literal, and the `forward=False` `_LinkedListIter` instantiation is not
materialized. Next round.

### 2026-12-12 partial fix (link-mode iteration `for x in l` works)

**`for x in l` in link mode now iterates `LinkedList[T]` for String,
Float64, Bool, UInt64 and Int (values, empty list, sum, break/continue,
re-iteration all correct).** Four defects, all stash-verified pre-existing:

1. **Routing.** The for-loop dispatch gate in `emit_loops._gen_for_iter`
   keyed on `__has_next__`/`__next__` (or the bare `__iter__`) being in
   `func_return_types`; for a generic container the bare alias is absent --
   only the overload-suffixed symbols exist -- so every loop hit
   `mojo_unsupported_iter` and ran zero times. Fix: the gate also accepts
   the signature table, and `_gen_for_struct_iter` resolves the overloaded
   `__iter__`, preferring the ref overload (`self_owned=False`), confined
   to a different iterator struct whose `__next__`/`__has_next__` is
   compiled.
2. **Return-position generic ctor.** `LinkedList.__iter__`'s body returns
   `_LinkedListIter(self)` (the generic BASE name); the ctor gate resolves
   only materialized names, so the call fell to the weak "unavailable in
   compiled mode" stub, returned NULL, and `__next__` segfaulted on
   `self->curr`. Fix (`emit_calls._lower_call`): resolve the called name
   against the enclosing function's signature-table `ret_type` (the bare
   `func_return_types` alias points at the WRONG overload), trusting only
   a candidate whose composed symbol round-trips to the current function.
   (With a `for` in the program this fired only for String; loop-free
   programs elaborated the body correctly -- measured.)
3. **`-> Self.Element` return erasure.** `_LinkedListIter[T].__next__` is
   annotated `-> Self.Element`; elaboration substitutes type PARAMETERS
   but not comptime MEMBER aliases, so the annotation reached every
   resolver literally and all erased it to `int64_t` -- declaration,
   definition and caller agreed on the wrong word, so it linked, and a
   Float64 list iterated as `1`, `2` for `1.5`, `2.5` (Int/String/Bool
   masked it: word-preserving casts). Fix: resolve `Self.<alias>` (and
   `<own name>.<alias>`) through the struct's `comptime_aliases` at all
   three registration/emission sites (`module_gen` Pass-2b-bis and
   `_gmp_register_method_sigs`, `emit_funcs._gen_struct_method`,
   `elaborate._struct_layout_anns`).
4. **Latent invalid GIMPLE in the no-condition fallback.**
   `_gen_for_struct_iter`'s refusal path emitted `_t = 0;` into a `_Bool`
   temp; GCC's verifier rejects the unconverted `int` constant
   ("non-trivial conversion in 'integer_cst'"). Unreachable for
   gcc-checked TUs until defect 1's widening routed loops whose iterator
   cannot be resolved (e.g. `List[String]`'s in-TU `__eq__`, whose
   `_ListIter` is unmaterialized) into this fallback -- stdlib syntax went
   to 5 unexpected failures and dylib skipped 3 modules. Fix: emit
   `(_Bool)0`. (Materializing `_ListIter` in the inst TU is a separate,
   pre-existing gap; baseline behaviour there was the gate-level refusal,
   which the fixed fallback now reproduces.)

**Pin:** `test_linked_list_iteration.py` (registered as
`linked-list-iteration`, `mem='tiny'`, measured peak 0.5 GB, `check`
bucket) builds one combined program through `driver.compile_program`.
Fails on the clean tree (body never runs), passes with the fix. Stdlib
before/after (stash): `compile_stdlib.py` FAILED 0 (0 unexpected) and
`build_stdlib_dylib.py` skip 0 both ways; `test_gimple.py` failure set
identical (503 passed, 10 pre-existing failures) before/after, including
the pinned user-struct refusal
`next_on_a_user_struct_lowers_and_its_for_loop_says_why_not` (a user
`class Counter` is not in `_intu_prereg_structs`, so its loop still
refuses loudly).

**Remaining:** true `Some[Hasher]` monomorphization, Item 2
(`std.format` reflection stubs), the interpreter path, and the defects
in the entry above (`check_bounds` stub noise, `reversed()`).

### 2026-12-12 partial fix (link-mode builds for non-Int element types)

**Link mode (`fire.py build`) now builds `LinkedList[T]` for String,
Float64, Float32, Bool, Int8, UInt64 and Int32 (and Int as before), and the
hashes print the same real-Mojo values the single-TU oracle pins.** Two
defects, both verified pre-existing by rebuilding on the clean tree:

1. **Duplicate `Node[T]` symbols.** A nested struct elaborated in the client
   TU (`Node[String]` inside an in-TU `LinkedList[String]`) had its bodies
   defined there, yet `_register_generic_struct`
   (`mojo/backend_gimple/emit_resolve.py`) unconditionally appended the
   `monomorphize.instantiate` object for the same instance to the link line --
   five `duplicate symbol '_Node_1_T_6_String_*'` errors (inst `.o` vs client
   `.o`). (`Node[Int]` linked only because the two routes spell the type
   argument differently: `T_3_Int` in-TU vs `T_5_Int64` in the object.) Fix:
   the object appends happen only when that call performed the registration
   (`name not in gen.struct_field_types` at entry).
2. **UInt64 `var_decl` conversion.** `maybe_pop` returns
   `Optional[UInt64](...)` through an `int64_t` word temp; the copy
   `uint64_t -> int64_t` was emitted bare because `copy_needs_cast`
   (`mojo/middle/rt_call.py`) reused the call-argument rule ("same width,
   different signedness = same bits"), but a copy IS verified: GCC rejects
   `int64_t_dst = uint64_t_src;` with "non-trivial conversion in 'var_decl'"
   (build died at linked_list.mojo's `deinit_with` line). Fix: every
   scalar-to-scalar copy between different declared spellings takes the
   bit-preserving cast.

**Pin:** `test_linked_list_link_mode_builds.py` (registered as
`linked-list-link-mode-builds`, `mem='tiny'`, measured peak 0.4 GB) builds
one combined program through `driver.compile_program` and checks len+hash
for seven element types. Fails on the clean tree (duplicate symbols /
`var_decl` error), passes with the fix. Stdlib before/after (stash):
`compile_stdlib.py` FAILED 0 (0 unexpected) and `build_stdlib_dylib.py`
skip 0 both ways; `test_gimple.py` failure set identical (485 passed,
11 pre-existing failures) before/after.

**Observed, not fixed here:** the `check_bounds` stub noise and the
erased-Optional empty print (both in the entry above this one, which
also fixes the `maybe_pop` value itself). Iteration (`for x in l`),
also observed broken here for every element type, is fixed in the entry
above those.

**Remaining:** true `Some[Hasher]` monomorphization (custom `HasherType`
still cannot be honoured), Item 2 (`std.format` reflection stubs), the
`check_bounds`/`reversed()` defects above, and the separately-broken
interpreter path (`fire.py run` prints zeros for this program shape).

### 2026-12-12 partial fix (decision B runtime replication landed)

**Decision B is now implemented as a runtime replication, not as true
`Some[Hasher]` monomorphization.** The hasher word in
`runtime/fire_runtime.c` (signatures in `mojo/middle/rt_sigs.py`, declarations
in `runtime/fire_runtime.h`) now replicates Mojo's default
`AHasher[SIMD[.uint64, 4](0)]` bit-for-bit: zero-key seed constants,
`mojo_hasher_update_int` = `_update`, new `mojo_hasher_update_double` /
`mojo_hasher_update_float` (bit pattern, `-0.0` folded to `0.0`), new
`mojo_hasher_update_bytes` = `AHasher.update(span)`, and
`mojo_hasher_finish` = `finish`. Scalar `__hash__(hasher)` lowering in
`mojo/backend_gimple/emit_methods.py` now dispatches by element type:
doubles/floats use the float updates, `char *` receivers fold their bytes
(the `_lower_method_call` degrade block no longer retags a `char *` receiver
to opaque `int64_t`, and `_lower_str_method` gained a `__hash__` arm), and
integer/`_Bool`/`unsigned int` receivers truncate to the element's own width
then zero-extend (verified against real Mojo: `Int8(-1)` hashes as 255).
Variadic float elements now pack through `mojo_list_append_double`
(bit-pattern slots) in `mojo/backend_gimple/emit_calls.py`
(`_lower_varargs_pack`) instead of truncating to `int64_t`, which had turned
`LinkedList[Float64](1.5)` into the lane 1.

**Oracle pin:** `test_linked_list_hash_values.py` (registered in
`tools/suite.py` as `linked-list-hash-values`, `mem='tiny'`, measured peak
0.3 GB) compiles a 10-element-type program through the single-TU path
(`compile_module_to_c` + `gcc -fgimple` + `runtime/fire_runtime.c` + wrapper
`main`) and compares every printed hash against values measured from real
Mojo (`tools/mojo`, Mojo 1.3.0.dev2026110405), converted to the signed
`int64_t` spelling the compiled binary prints. All 20 values plus the two
equality probes match bit-for-bit.

**New finding (pre-existing, not this round's change):** link mode
(`fire.py build`) still cannot build non-`Int` `LinkedList` instantiations.
Verified by stashing this round's changes and rebuilding on the clean tree:
every non-`Int` element type failed identically before and after -- duplicate
`Node_1_T_*` symbols (instantiation `.o` vs module `.o`) for
String/Float64/Float32/Bool/Int8/Int16/UInt8/Int32, and a
`non-trivial conversion in 'var_decl'` error at `linked_list.mojo:362`
(`def deinit_with(`) for UInt64. Only `Int` links. The oracle test therefore
uses the single-TU harness, which exercises the identical codegen arms and
runtime; fixing link-mode instantiation is separate work.

**Remaining:** true `Some[Hasher]` monomorphization (a custom `HasherType`
still cannot be honoured -- the hasher travels as a heap word replicated in
the runtime), Item 2 (`std.format` reflection stubs:
`int64_t._write_self_to()`, `int64_t.params()`, `int64_t.fields()`; needs the
same `Some[Trait]` instantiation for `Some[Writer]`), and the link-mode
failures above (fixed in the entry above this one). The `_lc_hash` int/str arms (`hash(42)` identity,
`mojo_hash_str`) are deliberately unchanged -- that is the Python-model
builtin lane; decision B's scope is hasher-protocol folding only, so bare
`hash(42)` still differs from Mojo.

Verification this round (before = stashed clean tree, after = this tree):
`compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected) both ways;
`build_stdlib_dylib.py --no-cache` skip count 0 both ways; pins
`test_linked_list_hash_step1.py`, `test_linked_list_hash_equality.py`,
`test_linked_list_link_symbols.py`,
`test_linked_list_struct_element_step4{,b,c}.py` and
`test_generic_struct_local_linked_list.py` (15 pins) pass;
`test_linked_list_hash_values.py` passes (via the suite runner too).
`test_suite.py` still reports its pre-existing disabled-marker reds
(unrelated to this round; the new test is recognised by the estate check).

### 2026-12-12 partial fix (decision B recorded; Item 3 e2e landed)

**Decision on Item 1: B.** The user delegated the call ("I trust you, you
got the wheel", 2026-12-12): monomorphize `Some[Hasher]` to the concrete
hasher type (real `AHasher`) rather than keeping reading A. A is NOT
removed this round -- the `mojo_hasher_update_int` FNV-1a arm stays as the
interim lowering, so compiled hash VALUES still differ from Mojo's AHash
and no test may compare them with real Mojo output. B's implementation
(the 2026-11-01 plan below) is unchanged and still owed, together with
Item 2 (`Some[Writer]` needs the same `Some[Trait]` instantiation).

**Item 3 (e2e) is done.** Three defects blocked any compiled run; all
fixed this round (uncommitted at time of writing, master `ab8dfb538`):

1. `Node.__init__` infinite recursion -> SIGBUS (exit 138). Root cause:
   `Self._PointerType()` / `Self._NodePointer()` -- zero-arg calls of
   erased `Optional[Pointer[...]]` comptime aliases -- were rewritten by
   `elab_intu.py` to the mangled pointee name, becoming constructions
   (`_alloc_Node` + recursive `Node.__init__`). Fix: erased-pointer alias
   calls become `0`, the NULL word of the collapsed `Pointee *`
   representation (a `None` literal would lower to the boxed-None word,
   which every `ptr != 0` test reads as present). Same pattern verified
   clean in `IntervalTree.__init__` (`_root` = NULL, no recursion).
2. `Pointer(to=addr[].value)` answered the honest NULL from the generic
   `to=` arm, so `append`'s `unsafe_write` wrote through address 0.
   `emit_calls.py` now lowers `Pointer(to=recv.field)` to `&recv->field`.
3. Assignments through ref accessors (`addr[].next() = x`) fell through
   the whole `AssignStmt` chain: RHS lowered, store dropped, links left
   at calloc zeros. `emit_stmts.py` stores to the referenced field;
   `module_gen.py` records `ref_field` on the method candidate at
   registration (the parser strips `ref[...]` from `ret_ann`; a
   `return_origin` + single `return self.<field>` body is the recoverable
   shape).
4. `elements^.consume_elements(init_elt)` stubbed to a silent 0 (the
   variadic receiver collapses to `MojoList *`, so dispatch found no
   `VariadicList` method): the variadic ctor built EMPTY lists.
   `emit_methods.py` lowers it as its own body shape -- counted loop,
   `mojo_list_get_*` by the handler's element ctype, call to the lifted
   closure with its env; declines to the old path for other shapes.

Measured e2e (`fire.py build`, link mode, both probes): `1 2 3`, len 3,
`hash(a)==hash(b)` True, `hash(a)==hash(c)` False, nonzero hash (same
value via variadic and manual-append paths, under interim A). Pins:
15/15 in `test_generic_struct_local_linked_list.py` (3 new: Node-init
NULL/no-recursion, append link stores + `&->value`, variadic init
consumes elements); `test_linked_list_hash_step1.py`,
`test_linked_list_link_symbols.py`, struct-element step4 a/b/c pass.

Verification (before = stashed master, after = this round, same
commands): `compile_stdlib.py` FAILED 0 (0 expected, 0 unexpected) both
ways; `build_stdlib_dylib.py --no-cache` skip lines 0 both ways (the
suite's `stdlib-dylib` job itself is disabled under
`bugs/gate-stdlib-dylib.md`, hence the direct runs).

**Remaining:** Item 1 B and Item 2 (below) -- one shared
`Some[Trait]`-instantiation program; `AHasher[key: U256]`
materialization with its SIMD value parameter is still unmeasured, and
the 3 `write_to` reflection stubs remain. Separately, the INTERPRETER
path is wrong-but-exit-0 (`fire.py run` on the manual probe prints
`0 0 0`, len 0, hash 0): `myinterpreter.py` lane, not codegen; recorded
here because it masquerades as the same symptom.

### 2026-12-09 verdict on master (7c1eb3a24)

Rescued from the dead branch `work/bug-codegen-linked-list-reflection-and-s-4444`
(its worktree was `work-3707`). The branch's root-cause commits `f219e1d80`
(struct-valued element gate, multi-line `where` alias regex) and `5fe8da2d6`
(bracketless comptime alias, foreign alias mentions) are NOT on master as
commits, but master already behaves that way: each pin in
`test_generic_struct_local_linked_list.py` passes on master, including
`test_struct_valued_element_refused_by_gate_fixed`,
`test_iterowned_alias_where_clause_matched` and
`test_foreign_alias_mention_resolved`. Re-applying the branch's two commits on
top of master conflicts with master's own versions of the same code and would
add nothing, so they were not cherry-picked.

The one pin that FAILED on master,
`test_owning_iter_is_real_and_names_the_owned_iterator`, failed on its
`__GIMPLE` tag, not on codegen: the owning `__iter__` and the owned `__next__`
are top-level functions, which are emitted untagged by design
(`gen._emitting_plain_func`, `emit_funcs.py` `_sig_kw`). Their bodies are real
(`_alloc__LinkedListIterOwned_1_T_3_Int ()`, no `stubbed`). The test now finds
the definitions by signature with the tag optional (`_fn_definition`). Pinned
state: 12/12 pin functions pass on master.

The dead branch also carries unrelated commits that must NOT be rebased in:
`845493afa` and `91fc56ef4` (generator files), `bc4eb8d42` (removes a
str-encode bug doc), `c1ed9c170` (parser
bracket-default EOF) and `f4a4c7d15` (memcap phys_footprint). They belong to
other lanes.

### Item 1 (`LinkedList.__hash__(hasher)`): decision B landed as runtime replication (2026-12-12), monomorphization remainder open

Master's `mojo/backend_gimple/emit_methods.py` lowers a scalar
`.__hash__(hasher)` through the hasher-word runtime entry points. Reading A
(the FNV-1a `mojo_hasher_update_int` interim) is gone: the hasher word now
replicates Mojo's default `AHasher[SIMD[.uint64, 4](0)]` bit-for-bit, and
`test_linked_list_hash_values.py` pins compiled `LinkedList` hashes against
real-Mojo measurements for ten element types. What remains of B is true
`Some[Hasher]` monomorphization: a custom `HasherType` cannot yet be
honoured, because the hasher travels as a heap word whose behaviour is
replicated in the runtime rather than dispatched on the concrete hasher
type. See the 2026-12-12 entry at the top of Status.

### Item 2 (`std.format` reflection): open, feature-sized

The probe's remaining stubs (`_t7 = _t5; /* int64_t._write_self_to() stubbed */`,
`int64_t.params() stubbed`, `int64_t.fields() stubbed`) are all in the
`write_to`/`write_repr_to` path, which `main` does not reach. They need the
`std.format` builder over `TypeNames[T]()` (`FormatStruct(...).params(...)`,
`fields`, `_write_self_to`). `Some[Writer]` erases to the same word, so this
needs the same `Some[Trait]` instantiation as decision B. Plan it after the
decision; do not start it before.

### Item 3 (end-to-end run): DONE 2026-12-12

Built and ran in link mode (`fire.py build`): correct iteration,
`hash(a)==hash(b)` True, `hash(a)==hash(c)` False, nonzero hash. The
`stdlib-syntax` `U` count (0 before and after) and the `stdlib-dylib`
skip count (0 before and after) were compared this round; see the
2026-12-12 entry above.

## Earlier status (2026-11-01, branch history)

- f219e1d80: struct-valued elements (`LinkedList[CopyCounter]`) pass the ctor
  gate (`elab_intu._positional_bracket_ctor_args`), and the parametrized-alias
  regex skips a multi-line `where` clause.
- 5fe8da2d6: the owning `__iter__` (`var self`) and the owned iterator are real
  code: bracketless `comptime IteratorOwnedType: Iterator where ... = ...` is
  evaluated, bare `Self.<alias>` mentions are rewritten, and
  `LinkedList[Self.T]._NodePointer()` is resolved by
  `_eval_foreign_alias_mentions`.
- The doc was deleted in e7b177a4b on the claim the bug was fixed, and restored
  in bc4eb8d42 because the Remaining list was still open.

## Planning guide (2026-11-01): item 1 design

### Measurements

- Probe (the pin's SRC, `build_stdlib_dylib.compile_module_to_c`,
  `linkable=False`) emitted `_t11 = _t9; /* int64_t.__hash__() stubbed */`.
  That stub is gone on master (see Item 1 above).
- Stdlib source: `std/collections/linked_list.mojo:798-809`,
  `def __hash__(self, mut hasher: Some[Hasher]) where conforms_to(Self.ElementType, Hashable)`.
  `trait Hasher` is in `std/hashlib/hasher.mojo`.
- `Some[...]` parameters are NOT monomorphized: `emit_methods.py` documents that
  `mut writer: Some[Writer]` erases to the same `int64_t` word as a scalar
  receiver; `emit_resolve.py` (~3375) mangles but does not instantiate the
  `Some[def[T:Writer]...]` spelling.

### Plan under B (exact files and order)

1. `mojo/middle/` (`exprtypes.py`, `types.py`): give `Some[Trait]` parameters a
   concrete type when the call site supplies one; keep the erased word only when
   no concrete type is known (report, do not guess).
2. `mojo/backend_gimple/emit_methods.py`: scalar `__hash__` with one argument
   lowers to `<hasher>.update(<self>)` on the monomorphized hasher struct; the
   no-argument PythonObject box arm is untouched. Replace the A arm (~2516) in
   the same commit.
3. `mojo/backend_gimple/emit_resolve.py` (~3375): resolve the hasher's `update`
   through the normal method table, not a name match.
4. Tests (new file `test_linked_list_hash.py`, next to the pin):
   - `hash(LinkedList[Int](1,2,3))` compiles to a call of the monomorphized
     `update`, not `mojo_hasher_update_int`;
   - the hash value is stable within a run and differs for different elements
     (run the compiled binary, not only grep);
   - `test_repro_path_has_no_stub` keeps passing.
5. Item 2 reuses step 1 for `Some[Writer]`; plan it after B lands.

### Next step

Decision B is recorded (2026-12-12). Next: measure step 1's open question --
whether `AHasher[key: U256]` (SIMD value parameter) materializes through
the existing generic-instantiation path when a `Some[Hasher]` argument is
given the concrete type -- then steps 1-4. Item 2 reuses step 1 for
`Some[Writer]`.

## PARKED 2026-12-13 (owner directive: stop fix work; resume from this record)

**Where:** branch `work/a20c-1-codegen`, worktree
`work/a20c-1-codegen` (base `cf4aa5a36`,
which predates the prelude-sort landing on master). Claim
`a20c-1-codegen` (24h, do not release/renew per tasking). This doc was
moved `bugs/` -> `bugs/xhard/` for the park; the landing stack
regenerates the index (README/OPEN_WORK/citations untouched by the
park). Tree was clean at park time except this doc move.

**Commits on the branch (oldest first):**

- `4d7a35a9d` -- `reversed(LinkedList[T])` iterates backward
  (eager-copy struct arm in `emit_calls._lower_reversed_struct_iter`:
  forward-iterator collect + `mojo_list_reverse`, gated on a registered
  `__reversed__` + drivable iterator, decline-to-fallthrough otherwise).
  Pin `test_linked_list_reversed.py` (suite `linked-list-reversed`).
- `fdbd89d32` -- direct `l.__reversed__()` works, all element types:
  bracket-kwarg binding (`bind_type_args` embedded `name=value`
  synthesis mirroring parser `kw_names`; `_deduce_prefix_from_rest`
  learns `MutAnyOrigin` + origin-expression normalization), trailing-
  comma mention pieces dropped (`elab_intu._mentions`,
  `emit_resolve._materialize_generic_struct_mentions`), return-position
  brace-literal struct construction (`emit_stmts._lower_return_brace_struct`),
  direct-iterator-loop bare-`__iter__` gate (`emit_loops`), plus a
  `_bind_simd_mentions` parse-decline guard. Pin
  `test_linked_list_dunder_reversed.py` (+ CPython twin).
- `f6149e90b` -- bracketed `_LinkedListIter[...]` construction links:
  `elab_intu._collect_inner` declines NEVER-materialized bases and
  residual-`Self.` arguments (bogus `Pointer[LinkedList[Self.Element]]`
  graft gone). Pin `test_linked_list_bracketed_iter.py`.
- `b42032796` -- struct-element lists link: `_erased_pointee_struct`
  gate widened from `_TYPE_MAP` scalars to concrete capitalized type
  args (local struct + `Optional[Int]` bracketed/forward link+run).
  Recorded upstream closure of `check_bounds` (`bda402f8a`, arrived on
  master, not this branch). Pin extended in
  `test_linked_list_bracketed_iter.py`.

**Measured evidence (all rounds, honest scope):** every pin above is
build-and-run in link mode via `driver.compile_program` with exact
stdout (dunder pin also CPython-twin compared). Round batteries:
9–10 suite jobs passed 0 failed each round (iteration, pop-values,
link-mode-builds, hash-values, reversed, dunder-reversed,
bracketed-iter from round 3, silentnoop, stdlib-syntax at
`MEMLIMIT_GB=12`, preflight). Direct `compile_stdlib.py` FAILED 0
(0 expected, 0 unexpected) every round; direct
`build_stdlib_dylib.py --no-cache` rc 0, skip 0. `test_gimple.py`
486 passed / 10 failed with **identical failure sets** before/after
each round (temp-worktree baselines at the prior round's commit, no
stash). Current-master re-measure (round 4): temp worktree at master
`768a778d6` + the three pre-round-4 commits cherry-picked -- code
auto-merged; conflicts only in this doc and `tools/suite.py`
(union-resolved in temp only). On that tree: master's
`linked-list-check-bounds` pin PASS; struct elements still failed
solely on `_int64_t_unsafe_value` pre-fix, fixed by the pointee-gate
widening (verified there and on this branch).

**Remaining, in order, with loci and next steps:**

1. **CopyCounter-class bare inferred ctor.** `CopyCounter(10)` lowers
   to an undefined bare extern `CopyCounter(...)` (no
   `CopyCounter_1_T_3_Int` instance materialized; single-TU link
   fails on it), and link mode cannot locate `std.datatypes` at all.
   Loci: inferred-generic-ctor elaboration (`elaborate.py`
   `elaborate_generic_struct_inferred` / `elab_intu._d2_ctor_args`
   bare path) and link-mode module location for `std.datatypes`.
   Next: measure why `_d2_ctor_args`/inferred inference declines for
   `CopyCounter` (its `__init__` overloads + comptime assert), fix
   there; then a build-and-run CopyCounter bracketed pin.
2. **Erased-Optional carrier.** Empty `maybe_pop()` prints `0`, real
   Mojo prints `None`. Assessed round 4: unbounded (materializing
   `Optional` is a measured regression pinned by
   `test_erased_word_structs_not_materialized`; side-band return
   changes every Optional ABI). Full design recorded in the round-4
   Status entry above (model change in `mojo/middle/types.py`
   `ERASED_WORD_STRUCTS`, every consumer site, 6-step migration
   order, pins to invert). Do not special-case the print site.
3. **True `Some[Hasher]` monomorphization.** Measured round 4: a
   custom `SumHasher(Hasher)` passed to `l.__hash__(h)` runs but
   `finish()` is 0 -- update never dispatched to the custom hasher;
   the replicated `AHasher` runtime word is always used (`hash(l)`
   values themselves are bit-correct per decision-B replication).
   Plan is the 2026-11-01 guide above (steps 1-4: concrete-type
   `Some[Trait]` parameters in `mojo/middle`, dispatch in
   `emit_methods`, resolve in `emit_resolve`); first measurement
   owed: whether `AHasher[key: U256]` materializes when the argument
   is given its concrete type.
4. **Item 2 reflection (`write_to` dispatch).** Measured round 4:
   `print(l)`/`repr(l)` fall back to `<__main__.LinkedList...
   object at 0x...>`; the `std.format` builder path
   (`FormatStruct(...).params(...).fields(...)`,
   `_write_self_to`) stubs (round-1 entry). Needs the same
   `Some[Writer]` concrete-type instantiation as item 3.
5. **Interpreter iteration.** Measured round 4: `fire.py run` on
   `for x in LinkedList[Int](1,2,3)` infinite-loops printing `0`
   (31M lines in 120 s, timeout kill) -- the iterator never advances
   in `myinterpreter.py` (its own lane, not codegen).

**Blockers:** none for landed work. **Unverified caveats:** the full
gate/bootstrap/native were NOT run in any round (policy: owner runs
them) -- this branch touches self-host-compiled files
(`elaborate.py`, `mojo/backend_gimple/elab_intu.py`,
`emit_loops.py`, `emit_stmts.py`, `emit_resolve.py`,
`emit_calls.py`), so the landing gate must include bootstrap
byte-identity. This branch's base predates master's prelude-sort
landing (`7b096d2b7` stack incl. `bda402f8a` check_bounds): landing
onto current master needs the doc/`tools/suite.py` union resolutions
measured in the temp cherry-pick (code auto-merged cleanly there).
`linked-list-pop-values` repeatedly reports PEAK DRIFT in suite logs
(pre-existing, machine-load shaped; peak rows not re-applied beyond
each new pin's own run).

### 2026-12-24 planning round: Item 2 step 3 (FormatStruct builder) implementation guide

Goal: make `LinkedList.write_to` (and any struct using `FormatStruct`) lower
end-to-end so `print(LinkedList[Int](1, 2, 3))` prints `LinkedList[Int](1, 2, 3)`
instead of stubbing `int64_t.params()`/`int64_t.fields()`.

Shape of the construct (from stdlib `std/format/_utils.mojo`):
`FormatStruct[T: Writer, o: MutOrigin](writer, name)` is a Movable struct
holding an erased writer word; its methods are
`params(*args)` (writes the type-name list) and
`fields(cb)` (invokes `cb` which calls `_write_self_to` into the builder),
returning the accumulated string via the writer's open_memstream buffer.

Implementation plan (start with a single-type-param, single-field struct
before tackling LinkedList):

1. Runtime helper (reuse the steps 1+2 template):
   - Add `mojo_format_struct_begin(writer_word, name)` in
     `runtime/fire_runtime.c`/`.h` that allocates an `open_memstream` FILE*,
     writes `name + "("` into it, and returns the new writer word (same erased
     word shape as `_lmc_file_handle`'s `int_write` arm). Add
     `mojo_format_struct_end(word)` that closes the stream and returns the owned
     string. Mirror the existing `mojo_repr_from_method` memory-backed writer.
2. Compiler lowering of the constructor:
   - In `mojo/backend_gimple/emit_calls.py::_lower_call` (and the struct-ctor
     arm in `emit_stmts`), recognise a call to `FormatStruct` whose first arg
     is a writer word and second is a string literal; lower it to
     `mojo_format_struct_begin(writer_word, name)`, yielding an erased writer
     word of the same C type. Do NOT require bracket args (inference path).
3. `.params(...)`:
   - Lower `fmt.params(a, b, ...)` to `int_write(fmt_word, a_str)` for each
     argument joined by `", "`, then `int_write(fmt_word, "(")`? Actually
     params writes the type-name list followed by the separator before fields.
     Minimal: write each arg's repr via the existing scalar repr helpers
     (`mojo_repr_int`/`mojo_repr_float`) joined by `", "`.
4. `.fields(cb)`:
   - Lower `fmt.fields(cb)` as a direct call to `cb(fmt_word)` where `cb` is a
     function-pointer argument (`_write_self_to[f=fmt.write_to[...]](writer)`).
     The compiler must resolve the function pointer through the existing
     function-pointer call path (`emit_calls` function-pointer arm) and pass the
     builder word as the writer argument. Decline (old refusal) if the cb is
     not a resolvable function pointer.
5. Return value:
   - `FormatStruct` is used in statement position inside `write_to`; the
     accumulated string is returned by `mojo_format_struct_end` at the end of
     `write_to`'s scope. For the single-struct pin, instead expose
     `fmt.finish()` -> `mojo_format_struct_end(word)`; wire `write_to` to call
     it as the return value.
6. Verification:
   - New pin: a plain struct `Point(x, y)` with
     `def write_to(self, mut w): var f = FormatStruct(w, "Point"); f.params("Int", "Int"); f.fields(self._write_self_to)` (or the LinkedList shape
     `_write_self_to[f=fmt.write_to[...]](writer)`) prints `Point(2, 7)` via
     `print(p)` and `repr(p)`.
   - Run `compile_stdlib.py` (must stay 610/0) and `build_stdlib_dylib.py`
     (rc0, 0 skipped) after any code lands; no change to U count.

Blast radius: `emit_calls.py`, `emit_methods.py`, `emit_stmts.py`,
`runtime/fire_runtime.c`/`.h`, and `mojo/middle/resolve_shared.py` (container
kind for the FormatStruct local). Generic instantiations (Span) remain excluded
until func_param_types records their hidden parameter.

### 2026-12-24 probe (code attempt, reverted): constructor lowering site identified

Attempted a narrow intercept (constructor returns writer word after `int_write`
of name; `.params`/`.fields` handled in `emit_methods` int64_t fallback). The
probe compiled but the intercept did not trigger: generated C still contained
`extern int64_t FormatStruct (...);` and a direct call
`_t3 = FormatStruct (writer, _t2);` followed by `_t3; /* int64_t.fields() stubbed */`.
This means the call was lowered through the plain extern/function-call path, not
`_lower_imported_struct_ctor` (and not the struct-constructor materialization
path). The `.fields` stub came from the scalar-method fallback in
`emit_methods._lmc_scalar_receiver` as expected.

Next concrete step: intercept `FormatStruct` in the plain-call lowering path
(`emit_calls._lower_call` / the name-resolved extern-call arm that emits
`gen._call_expr` for unresolved imported names) before the extern call is
emitted, returning the writer word and emitting the name write. Then handle
`.params`/`.fields` only for tracked FormatStruct-handle temps (avoid regressing
unrelated int64_t method stubs). Also handle the callback form
`fields(self._write_self_to[...])` (function pointer / partially-bound method)
via the existing fnptr call path. Reverted the broken probe; no code landed.

### 2026-12-24 partial: FormatStruct simple fields form lowers (args form)

Intercepted `FormatStruct(writer, name)` at the top of `emit_calls._lower_call`
(IdentExpr callee, >=2 args): emits `int_write(writer, name)` and returns the
writer word, tracked in `gen._format_struct_words`. In
`emit_methods._lmc_scalar_receiver`, tracked-handle `.params(*args)`/`.fields(*args)`
write `[...]`/`(...)` by stringifying each arg (no stub). Verified: a plain
struct with `FormatStruct(writer, "P").fields(self.x)` compiles and prints
`P(2)` (built+run). `compile_stdlib.py` 610/0, `build_stdlib_dylib.py` rc0 (254
modules, 0 skipped), `test_generic_struct_local_linked_list.py` PASS.

Remaining: callback-form `fields(cb)` (LinkedList uses
`self._write_self_to[f=fmt.write_to[Self.Element]](writer)`) is not handled —
current code stringifies the arg; LinkedList/Span-style formatting still not
end-to-end. SubscriptExpr callee `FormatStruct[T](...)` not intercepted.
No regression pin added (would need suite registration).


### 2026-12-24 partial (4th): captured UnsafePointer in closure body keeps pointer type

Root cause of the callback repro crash (SIGSEGV in `mojo_list_get_int` inside
`tmp_..._write_fields`): `var self_ptr = UnsafePointer(to=self)` was captured by
the nested closure as `int64_t` because discover_closures used `_quick_type`
(int64_t for UnsafePointer ctor). The closure then lowered `self_ptr[]` as list
indexing.

Fix (`mojo/middle/closures.py` discover_closures): when an AssignStmt/VarDecl is
initialized from `UnsafePointer/Pointer/OwnedPointer/ArcPointer(to=x)`, resolve
`x`'s pointee type (`Point *` / `self` struct ptr) and record that as the
captured/enriched-scope type.

Verified: repro `Point.write_to` using `FormatStruct(writer,"Point").fields(write_fields)`
with captured `self_ptr` builds and prints `Point(x=2, y=7)` (was SIGSEGV).
`test_generic_struct_local_linked_list.py` PASS, `compile_stdlib.py -j8` 610/0,
`build_stdlib_dylib.py` rc0 (254 modules, 0 skipped).

Remaining: LinkedList's actual `write_repr_to` still needs end-to-end
verification (it also uses TypeNames/parametric callback and may hit other
lowering gaps); SubscriptExpr callee `FormatStruct[T](...)` not intercepted;
no regression pin added.

### 2026-12-25 partial (5th): bare generic-struct path resolves _SequenceWriter but iterator write_sequence_to still wrong
- `emit_resolve._param_struct_paths` now also resolves bare same-module generic struct constructor names (e.g. `_SequenceWriter(...)`) when decl lookup misses but callee module source declares the struct.
- Minimal repro (`write_sequence_to` with local closure iterator) now builds and no longer prints the `_SequenceWriter: unavailable in compiled mode` stub; runtime output is `None` (elements still not written). So instantiation/resolution improved but iterator write_sequence_to semantics remain incorrect.
