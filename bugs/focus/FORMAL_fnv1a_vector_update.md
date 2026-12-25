# FORMAL: `std/hashlib/_fnv1a.mojo`'s vector update needs lanes and `to_bits`

## Status 2026-12-21: open

`data[i].cast[.uint64]()` in `Fnv1a.update` is lowered (`formal/build.py::
_lower_scalar_casts`). `Fnv1a._update_with_simd(value: SIMD[_, _])` is not, and
three constructs in it stop the build in turn. `reversed.mojo`, `set.mojo` and
`base64/_b64encode.mojo` reach this file through their imports.

| construct | refusal today |
|---|---|
| `size_of[value.dtype]()` | `size_of[…](…) calls a name this unit does not compile` (first wall, through `_b64encode.mojo`) |
| `value.to_bits()` | `value.to_bits() is a method call on a value` (small repro, below) |
| `(v >> type_of(v)(r * 64)).cast[.uint64]()` | a METHOD called with compile-time arguments on a value: `v`'s type is not established |

Built on its own, `_fnv1a.mojo` stops earlier, in a dependency: `std.sys.info`,
`Slice.write_to`, the `FormatStruct` existential.

Repro (arm64, `fire.py build --formal --no-prove`):

    struct H:
        var _value: UInt64
        def __init__(out self):
            self._value = 1
        def up(mut self, value: SIMD[_, _]):
            var bits = value.to_bits()
            comptime for i in range(value.length):
                var v = bits[i]
                self._value ^= (v >> type_of(v)(0)).cast[.uint64]()

The cause is one fact: `SIMD[_, _]` is an UNBOUND element type and lane count,
so the method is a template and the compiled copy has neither.

## Next step

1. Give a method with an unbound `SIMD[_, _]` parameter one instantiation per
   caller's `(dtype, length)`, as an explicit `[T]` method has
   (`formal/monomorph.py`), and compile no unbound copy.
2. With both bound, fold `size_of[value.dtype]()` and `value.length`, and lower
   `to_bits` on an integer vector as the identity (on a float vector it is the
   same bits read as integers).
3. Teach `_scalar_type_of` that a subscript of a bound `SIMD[D, n]` is a
   `Scalar[D]`. The cast then lowers as the first one does.

### 2026-12-24 partial (uncommitted)
- `formal/build.py::_scalar_annotation` now recognizes `SIMD[...]` dtype arg;
  `_scalar_type_of` now returns element scalar type for a subscript of a
  SIMD-typed name. Syntax-checked only; no end-to-end fnv1a proof/run verified yet.

### 2026-12-24 partial (uncommitted, this session)
Targeted bound-SIMD progress (steps 2/3 on a *bound* `SIMD[DType.*, n]`; step 1
unbound-parameter monomorphization still missing):

- `formal/build.py`: added `_simd_annotation` / `_simd_binding_annotation` and
  taught `_scalar_type_of` to resolve `bits[i]` when `bits = value.to_bits()` and
  `value` is a bound SIMD-typed name (identity for integer-vector `to_bits()`).
- `formal/build.py`: taught `_scalar_type_of` to resolve `type_of(v)(x)` when
  `v` has a known scalar type; added `_type_of_ctor_replacement` and
  `_size_of_simd_dtype_replacement` (folds `size_of[value.dtype]()` for a bound
  SIMD name) in the scalar-cast rewrite pass.
- `formal/model/methods.py`: added `simd_annotation_of_name` / `simd_bound_info`
  helpers.
- `formal/arm64_codegen.py` + `formal/x86_64_codegen.py`: lower `value.length`
  as an immediate for a bound SIMD name; lower `value.to_bits()` as identity for
  a bound SIMD name.

Evidence (arm64, `python3 fire.py build --formal --no-prove`):
- Bound repro (no `size_of`, no call) now builds: `/tmp/fnv_bound.mojo` ->
  `Built /tmp/fnv_bound [arm64/macho]` (before: failed at `value.to_bits()` as
  unsupported method call on a value).
- Bound repro including `size_of[value.dtype]()` and `type_of(v)(...)`/cast now
  builds: `/tmp/fnv_bound3.mojo` -> `Built /tmp/fnv_bound3 [arm64/macho]`.
- Unbound original repro still blocked by step 1 (and by SIMD explicit-ctor
  construction syntax in the formal path); not end-to-end runnable because
  constructing a bound SIMD value is separately refused by the formal path.

Still missing / next:
- Step 1: instantiate method per caller's concrete `(dtype, length)` for
  unbound `SIMD[_, _]` params (no monomorphization yet).
- End-to-end proof/run against real `std/hashlib/_fnv1a.mojo` (blocked by step 1
  and by unrelated stdlib deps noted above: `std.sys.info`, `Slice.write_to`,
  `FormatStruct` existential).
- Confirm the bound case on x86_64 codegen by running a built artifact (not run
  here; only arm64 build verified).

Test: hash `SIMD[.uint32, 4](1, 2, 3, 4)` on arm64 and x86_64 and compare with
the value computed by the same loop in CPython.
