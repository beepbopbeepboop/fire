# ABI: the module/dylib boundary contract

> The frozen C ABI for values that cross a module boundary (client ↔ stdlib
> dylib / CAS artifact). Stage 1 of `MODULE_CACHE_DESIGN.md`. Once we link
> against prebuilt artifacts instead of inlining bodies, *both sides must agree
> on this contract exactly* — it is what makes a content-addressed artifact
> reusable and what lets other languages interoperate.

**Last verified 2026-09-27 against `7604105`.** Every claim below was checked
against the tree, not carried forward on trust; four were stale and are fixed
in this revision — the header name at "Library container types" (renamed
`mojo_runtime.h` → `fire_runtime.h`), the self-hosting sibling list
(`mojo_compiler.py` → `fire_compiler.py`), the `Span` row, and the whole
exception-entry-point list. The two names were cosmetic; the last two were
**false**, which is the failure mode that matters: a contract that asserts a
`mojo_try_push` macro and a header-declared `struct Span` sends a C client
looking for declarations that do not exist. Re-verify rather than extend when
touching this file — the renames it missed (`mojo_*` → `fire_*`) are exactly
the kind of change a document at rest does not notice.

**Revised 2026-10-03**, for "The formal backend's receiver convention" only: a
receiver crosses a boundary by pointer for every struct on both formal backends,
which is the row the Methods section above already stated for the compiled
backend. That subsection is the only part of this file added since the
verification above, and it is verified against the tree in the same way — read
`formal/model.py`'s `receiver_writeback_name` for the rule and
`formal/arm64_codegen.py`'s `_allocation_split` for the storage the callee gets.
The verification date above is deliberately NOT restated: the rest of the file
was last checked at `7604105` and has not been re-read since.

The header names, the `mojo_*` ABI prefix, and the `__mojo_reflect` symbol are
load-bearing elsewhere and are **not** candidates for renaming.

## Principle

A boundary symbol is an ordinary C function with a stable, plain-C signature.
No name mangling beyond what is documented here; no hidden arguments. If you can
write the `extern` declaration, you can call it from C, Rust, or anything that
speaks the C ABI. The reflection table (Stage 4) records these signatures so the
declaration can be generated automatically.

## Scalar types

Mojo scalars are newtypes over MLIR builtins (see `mlir.py`); at the ABI they are
the obvious C scalars:

| Mojo | C ABI |
|---|---|
| `Int` | `int64_t` (machine word; = `__mlir_type.index`) |
| `Int8/16/32/64` | `int8_t` / `int16_t` / `int32_t` / `int64_t` |
| `UInt` | `uint64_t` (machine word) |
| `UInt8/16/32/64` | `uint8_t` … `uint64_t` |
| `Bool` | `_Bool` |
| `Float16/32/64` | `__fp16` / `float` / `double` |
| `None` | `void` (return) |

### Integer semantics: what a `Int` is allowed to do

**CPython's `int` is arbitrary precision and a value here is one 64-bit
word.** That is the whole reason this subsection exists: `ADD`, `SUB`, `MUL`,
`LSL`, `SDIV` and `strtoll` all answer their result **modulo 2^64**, and
nothing downstream can tell a wrapped answer from a computed one. The decision
per operation is below; the shared predicates are `formal/model.py`'s
`int_overflow_traps` (which of them must refuse) and the `*_overflow_refusal`
family (the build-time messages), and both backends ask those rather than
writing the rule out, so they cannot word one operation differently.

**A refusal is a build failure carrying CPython's exact value**, never a
silent number and never a fabricated one:

| operation | answer on this target | why |
|---|---|---|
| `a + b`, `a - b`, `a * b` | the exact value, or a **refusal** when it does not fit | `int_overflow_traps` |
| the same on `Int8`…`Int32` | **wraps** | a narrow type is a declared bit width; `x: Int8 = 127; x + 1` is `-128` in every Mojo that has `Int8` |
| the same on `UInt64` | **wraps** | the source spelled the wrap down, and CPython has no unsigned to disagree with |
| the same on a `Pointer[T]` | **wraps** | `p + 1` is an ADDRESS, and a one-past-the-end pointer is not an overflow |
| `a // b`, `a % b` | exact, **flooring** (`-7 // 2` is `-4`, `-7 % 3` is `2`) | `model.division_floors` |
| `a // -1` at `INT64_MIN` | **refused** — the answer is 2^63 | the only division that overflows; A64's `SDIV` answers the dividend and x86-64's `IDIV` raises `#DE` and the image dies on SIGFPE, so one source had one wrong number and one signal |
| `a / b` | **truncates** toward zero (`-7 / 2` is `-3`) | there is no float on this path; `FORMAL.md` §6 Phase 7 |
| `a ** b`, `b ≥ 0` | the exact value, or a **refusal** when it does not fit | `power_overflow_refusal` |
| `a ** b`, `b < 0` | **refused** | CPython answers a **float** (`2 ** -1` is `0.5`) and this target has no float division; the `0` this used to materialise is a number the source never wrote |
| `pow(a, b, m)` | **refused** by arity | a different question — every step reduces modulo `m`, so it cannot overflow |
| `divmod(a, b)` | **refused** | — |
| `x << n`, `n < 64` | the exact value, or a **refusal** when the RESULT does not fit (`1 << 63` is 2^63) | `shift_overflow_refusal`; the immediate form's `0..63` range test is not a safety test |
| `x << n`, `n ≥ 64` | **refused** | CPython's `int` is unbounded, so `1 << 64` is 18446744073709551616. The hardware masks the amount, and the "saturate to 0" rule that answered it was CPython's for `>>` and a fabrication here |
| `x >> n`, `n ≥ 64` | **0** for a non-negative `x`, **-1** for a negative one | Python's `>>` floors and keeps replicating the sign, so saturation IS the answer here; the two cases are why the shift refusal is `<<`-only |
| `a << n`, `a >> n` with `n < 0` | **refused** | CPython raises `ValueError: negative shift count` |
| `a & b`, `a \| b`, `a ^ b`, `~a` | exact | bitwise: the result is in range whenever the operands are, so there is nothing to refuse |
| unary `-a` | exact; `INT64_MIN` is representable | `-(2^63)` is the one value that is its own negation as a word |
| `abs(a)` | **refused** by name | the C library's is `int abs(int)` — 32 bits — and answering it would truncate a word |
| `int(s)`, `int(s, base)` | the exact value, or a **refusal** when it does not fit | `strtoll` CLAMPS to `LLONG_MAX` and sets `errno`; the clamp used to be the answer (`int("9223372036854775808")` printed `-1`) |
| `int(s, base)` with base `0` | **refused** by name | CPython's auto-detection and `strtoll`'s are three different rules |
| `int(x)` on a double | truncation toward zero (`int(2.9)` is `2`) | a conversion, not a parse |
| comparisons | exact, **signed** for an unannotated `int` | `types.DEFAULT_INT_TYPE` is signed, so `-3 < 2` is true |
| `range(a, b, c)`, `len`, `len(x) + k` | exact | a length and a count are words; `len(range(0, 10, 3))` is `4` |
| `(x).bit_length()` | **refused** | no libc binding for it on this link line |

**Reading an integer out is not in this table because it is a separate
question, and `printf` gets it right by construction now.** An `Int` is a
64-bit word, and libc's `%d`/`%u`/`%o`/`%x`/`%X` read a C `int` out of one, so
before 2026-10-05 `printf("%d", 2**62)` printed `0`. Every such conversion that
carries **no** length modifier is now given an `ll` before the format is
interned (`formal/model.py::printf_widened_format`, run by
`formal/build.py::_widen_printf_integer_conversions`), so `%d` renders the whole word
and agrees with `print`. `%ld`/`%lld`/`%zu` were already 64-bit under LP64 and
are untouched; `%c` is untouched because it converts to `unsigned char`.
Measured on both backends over `2**62`, `INT64_MAX`, `INT64_MIN`, `2**32`,
`5e9`, `2**40`, `INT32_MAX`, `INT32_MIN` and `-1`, with CPython's
`format(v, spec)` as the oracle — `test_formal_int_semantics.py`'s
`FORMAT_ROWS`. **A `printf` format held in a NAME is not rewritten**, because a
non-literal cannot be scanned.

**The one row that is a wrong number rather than a refusal.** Every row above
is exact or refused **when the build can fold the operands**. A variable
operand cannot be folded, and the run-time check for it is not landed: `a = n
+ n` with `n = 2^62` answers 0 today. `bugs/FORMAL_integer_overflow_at_run_
time_is_still_untrapped.md` has the measurements, the emitters and instruction
sequences that are written and working, and the one proof-framework obstacle
in front of turning them on;
`test_formal_int_semantics.py`'s `VARIABLE_ROWS` section pins today's answer
so the gap is a row rather than an absence.

## Pointers

| Mojo | C ABI |
|---|---|
| `UnsafePointer[T]` / `OwnedPointer` / `ArcPointer` / `Pointer` | `T *` |
| `OpaquePointer` / `!kgen.pointer<none>` / `!llvm.ptr*` | `void *` |

All address spaces collapse to a plain C pointer at the ABI.

## Aggregates

- **Structs are passed and returned by pointer** (`StructName *`). Allocation is
  via the `_alloc_StructName()` helper the codegen emits; the boundary never
  passes a struct by value. Field layout (name → C type, in declaration order) is
  recorded in the reflection table and must match on both sides.
- **`Span[T, _]` / `StringSlice[…]`** → `Span *`, the fat pointer
  `struct Span { char *_data; int64_t _len; }`. `.unsafe_ptr()` reads `_data`;
  `len()` / `.__len__()` reads `_len`.

  **This one is not yet a usable ABI row, and the gap is deliberate and
  recorded rather than papered over.** The fat pointer is a *hardcoded model
  inside the lowering* — `mojo/backend_gimple/emit_calls.py:5324` ("Span is
  erased to a hardcoded fat-pointer `{_data, _len}` struct") and its siblings
  at `:5864` and `:6022` — not a `struct Span` in `runtime/fire_runtime.h`. So
  unlike every other row here, a C client has nothing to `#include` to write the
  declaration against, which is exactly what the Principle section above
  promises. It is listed because the layout is already load-bearing on both
  sides of an existing boundary (`test_gimple.py:1603` builds a `struct Span` in
  a fixture to test `print`'s bottom layer), not because it is closed. Closing
  it means moving the declaration into the runtime header; that is a change to
  this contract and belongs in the header, not in a client.

## Library container types (current runtime representation)

These cross the boundary as opaque pointers to the runtime types in
`runtime/fire_runtime.h`:

| Mojo | C ABI |
|---|---|
| `String` / `str` | `char *` |
| `Str` | `MojoStr *` |
| `List` / `list` | `MojoList *` |
| `Dict` / `dict` | `MojoDict *` |
| `Set` / `set` | `MojoSet *` |

### A `String` at the boundary holds BYTES, and `len()` counts CODE POINTS

**Revised 2026-10-04** (`work/formal26-unicode`), for the `String` / `str` row
above only. The row is unchanged — a `String` is still `char *` — but a `char *`
is NUL-terminated **bytes** and a Mojo `String` is a sequence of **characters**,
and a client binding this ABI has to know which questions that makes
unanswerable across it. Read `formal/model.py`'s TEXT ENCODING block for the
decision and `test_formal_unicode.py` for the 80 measured rows; the short form:

| on the formal backends | what it is | CPython's is | agree? |
|---|---|---|---|
| `len(s)` | a `strlen` over the bytes, or a folded count of a literal's characters | characters | **only for ASCII** |
| `s.find(p)` | a `strstr` offset in bytes | a character offset | **only for ASCII** |
| `s[i]` | the byte at `s + i` | a one-character `str` | **only for ASCII**, and the types differ even then |
| `printf("%<w>s", s)` | a byte width (C has no characters) | a character width | **only for ASCII** |
| `s == t`, `p in s`, `s.count(p)`, `s.startswith/endswith(p)`, `s.lstrip()`, `bool(s)` | a byte compare / scan | the same question over characters | **yes** — UTF-8 is self-synchronising, so the BOOLEAN, the COUNT and the prefix/suffix answer are the same |

Three rows in that table are a **silent wrong answer** for non-ASCII text and are
now either folded or refused by name rather than answered in bytes; measured
before, on both architectures, all of it building and running with exit 0:
`len("héllo")` was 6 where CPython says 5, `len("日本")` was 6 where CPython says
2, `"héllo".find("llo")` was 3 where CPython says 2, `printf("%6s", "héllo")`
printed `[héllo]` where CPython prints `[ héllo]`, and `s[1]` on `"日本"` produced
one `0x9c` — the second byte of `本`, which is not a character and is not valid
UTF-8 on its own.

**What a client has to know, and it is three rules rather than one:**

1. **A string that can hold non-ASCII text cannot cross this boundary for
   `len`/`find`/indexing.** The formal backends refuse those operations by name
   in any image that contains a non-ASCII string literal, and a literal's own
   `len()`/`find()` is answered at compile time from its text. So the encoding is
   a property of the **unit**, not of the value: an all-ASCII image lowers all of
   them with `strlen`/`strstr`/pointer arithmetic, and one accented literal
   anywhere in the module changes the answer for strings whose text the build
   cannot see. That is the sound reading of the representation — every string
   value is a literal's interned bytes or an interior pointer into them — and it
   is the reason this row is about the ABI and not about one function.
2. **A `%s` at this boundary copies bytes, which is what it should do.** It is
   CPython's `sys.stdout` behaviour too; the divergence is the WIDTH and the
   PRECISION, which `printf` measures in bytes and `%` in Python measures in
   characters. Use no width for text that is not ASCII.
3. **A NUL cannot appear in a `String` here.** It ends the object, so `len`
   truncates at it and `==` compares only up to it. Latent — nothing lowered
   today can produce one — and recorded here because it is an ABI fact a client
   can hit, not because a program in this repository has.

**What is NOT decided here, deliberately.** `upper`/`lower`/`strip`/`replace`/
`join`/`split`/`reverse` and f-string composition are refused, for one reason
that is not about encoding: a composed string is a NEW buffer, and a `String`
value here is a pointer into an image section mapped read+execute. The full
missing-capability list is `formal/model.py::LENGTH_DEPENDENT_METHODS` and
`bugs/FORMAL_string_composition_has_no_buffer.md`; the encoding question is
downstream of both and is the easier half.

**Three text builtins, one of which has an answer here.** `ord` folds for a
one-character string LITERAL — the character is known at compile time and a code
point is one word, so `ord("é")` is 233 and `ord("\U0001F600")` is 128512 with no
machine instruction at all. That is the only direction with an answer: `chr`'s
is a NEW one-character object, which is rule 3's missing buffer reached from the
other side, and `hash`'s is not an answer at all because CPython randomises a
`str` hash per process unless `PYTHONHASHSEED` is fixed. Before this row, all
three reached the LINKER as "the image would bind 1 symbol(s) that nothing
provides: ord" — including the ASCII `ord("A")` — which is a statement about the
link line produced four stages after the one that could have named the construct.
The three refusals are `formal/model.py::text_builtin_refusal`, and they are
three messages because the three reasons have nothing in common.

**And the escape spellings are a front-end concern, not an ABI one.** `\uXXXX`,
`\UXXXXXXXX`, `\N{…}` and multi-digit octal escapes were not decoded by any
engine before 2026-10-07, so a Mojo literal `"\u00e9"` was a six-character string
where CPython's is one. `fire_compiler.decode_c_escapes` (the one decoder every
engine shares) now decodes all four, so a literal's TEXT is the same on the
interpreter, the compiled path and both formal backends. What still differs by
engine is the LENGTH reported for non-ASCII text: the compiled path's `len` is a
`strlen` (bytes) where the interpreter and the formal backends count code points.

### A formal boundary is one 64-bit WORD: `Float64` is not a `double`, and a narrow integer is not a narrow register

**Revised 2026-10-05** (`work/formal30-interop`), for the whole **Scalar types**
section above — the table there is the COMPILED (GIMPLE) path's, where a
`Float64` really is a C++ `double` and clang puts it in the platform's FP
register file. This section is the formal backends' row for the same values, and
before it was written the formal backends published the table above UNCHANGED, so
a client that generated its declaration from a formal dylib's own manifest got
one the library does not implement.

| on the formal backends | what it is at the boundary | agrees with the table above? |
|---|---|---|
| `Int`, `Int64`, `UInt`, `UInt64` | one 64-bit word in a general-purpose register | **yes** |
| `Int8/16/32`, `UInt8/16/32` | one 64-bit word whose low `w` bits carry the value; the callee SIGN-extends a signed one (`sxtw x19, w19`) and ZERO-extends an unsigned one (`and x19, x19, #0xffffffff`) | **yes** — the platform ABI's own rule for a `w`-bit integer in a register is to use its low `w` bits |
| `Bool` | one word holding 0 or 1 | **yes** |
| `String` / `str` | `char *` | **yes** |
| `Float64` | **one 64-bit word holding the IEEE-754 bit pattern, in a GENERAL-PURPOSE register** — not a `double` in an FP register | **NO.** This is the row that was false. |
| `Float32`, `Float16` | a word, by the same rule; the rewrite in `formal_boundary_signature` is uniform over the C float types | no — and neither is there a `Float32` to measure yet (`bugs/FORMAL_float_binary64_only.md`) |

**So a client sends and receives a `Float64` as a word and converts it itself**
(`memcpy` to and from a `double`, or a union), and the manifest now says so:
`formal/model.py`'s `formal_boundary_signature` rewrites the published
declaration, and `double fadd (double, double)` became
`int64_t fadd (int64_t, int64_t)`.

**Measured, both architectures, on a library whose whole source is three lines**
(`def fadd(a: Float64, b: Float64) -> Float64: return a + b`), called from a C
program linked against it and from `ctypes`:

| | arm64 | x86-64 |
|---|---|---|
| declared `double fadd (double, double)`, args in the FP registers | `2.14e-314` | `6.42e-314` |
| declared `int64_t fadd (int64_t, int64_t)`, args as bit patterns | `3.75` | `3.75` |
| what CPython says | `3.75` | `3.75` |

**The callee is not wrong about the arithmetic, and the disassembly says exactly
where the word becomes a float** — inside the callee, and not at the boundary:

```console
$ otool -tv lib.dylib            # _p2_fadd_17720c, arm64
1000002c4:  add  x19, x0          # argument 0 arrives in a GENERAL register
1000002c8:  add  x20, x1          # argument 1 too
1000002e4:  fmov d0, x0           # …and only now becomes an FP register
1000002e8:  fmov d1, x1
1000002ec:  fadd d0, d0, d1
1000002f0:  fmov x0, d0           # and the answer goes back to a GENERAL one
100000300:  ret
```

**On arm64 the two register classes are not interchangeable, which is why a
client cannot make the two conventions work by relying on the aliasing it would
need.** Measured directly, on this host: a callee handed `bits(1.5)` in `d0` and
`bits(2.25)` in `d1` read `x0` and `x1` and got the numbers the PREVIOUS call left
there, and `fmov d1, x2` left `x1` at its old value while `d1` changed. So `D0`
and `X0` are separate storage, and `fmov` between them is a move rather than a
reinterpretation — which is why this is a contract row and not a caveat.

**What is deliberately NOT rewritten, and each exclusion is a reason:**

* **A POINTER keeps its spelling.** A pointer is already a word, and its pointee
  is information a client needs: `uint8_t *` is what
  `formal/model.py::dylib_export_pointer_pointee` reads to know that a result is
  a subscriptable buffer rather than an opaque blob, so `Pointer[UInt8]`
  publishing `int64_t *` would have thrown that away.
* **`void` is not a value.** It is also how an unannotated function's "returns
  nothing" is spelled (`reflect._c_signature`), and both backends' emitters read
  it (`formal/arm64_codegen.py`'s and `formal/x86_64_codegen.py`'s
  `_callee_returns_nothing`), so it has to survive the rewrite.
* **A METHOD's `signature` is a lookup key, not a declaration** — it is
  `Struct.method`, and `formal/imports.py::linked_struct_owners` reads the struct
  name out of it, so it stays that string. **The declaration is a second,
  additive manifest field, `declaration`** (`formal/model.py`'s
  `method_boundary_declaration`, published by `formal/build.py`'s
  `_formal_exports`), spelled with the receiver convention below applied to
  argument 0 — `int64_t Point_sum (struct Point *)` for a frame receiver,
  `int64_t Cell_get (int64_t)` for a one-field struct's plain `self`. A client
  reads `declaration` when it is there and `signature` otherwise; the field is
  absent for an export whose receiver convention cannot be resolved, which is
  the honest absent answer rather than a wrong declaration. Checked by
  `test_formal_interop.py`, which generates a C client's declaration from it and
  requires the library to compute what CPython computes. The method ROW itself —
  `R Struct_method (Struct *self, args…)` — is real for the compiled path and
  needs the receiver convention below on a formal one.

**Why a narrow integer's word matters even though the low bits are all the
callee reads.** `sxtw`/`and` means a `w`-bit argument can be passed in a `w`-bit
register field exactly as the platform ABI passes it, so a plain `Int32` works
under either declaration. The case that cannot is an **`Optional[Int32]`**: its
empty word is `1 << 32` (below), which is 33 bits, so a declaration that reads
`w0` returns `0` where the empty case is `4294967296` — and `Some(0)` and `None`
are one value again, which is the exact defect the niche word was introduced to
remove. That is why the manifest's word is 64 bits wide rather than the type's.

**Checked by `test_formal_interop.py`**, which builds a real dylib per
architecture, generates its C declarations from the manifest, and calls every
export from a C program and from `ctypes` against CPython's answer. The
`Optional` word table below is asked of `formal/model.py::optional_none_word` by
`test_the_optional_niches_are_the_documented_words`, and the receiver table in
"the formal backend's receiver convention" is re-derived from `reflect`'s own
method signature and from the emitter's own receiver rule.

### `Optional[T]` on the formal backends: the payload word, and a NICHE for `None`

**A formal value is one 64-bit word, so an `Optional[T]` is one word: the
payload. `None` is a word `T` cannot produce.** That word is decided by
`formal/model.py`'s `optional_none_word`, mirrored in `lib/ProofLib.lean` as
`optionalNoneWord`, and it is per payload type rather than per `Optional`:

| Mojo `T` | the word `None` is |
|---|---|
| `String`, `Pointer[T]`, a container, a frame address, any struct of the module | `0` — an address, and no address a program can hold is 0 |
| `Bool` | `2` — a `Bool` is a word holding 0 or 1 |
| `Int8`/`Int16`/`Int32`, `UInt8`/`UInt16`/`UInt32` | `1 << w` — a `w`-bit value is sign-extended into a 64-bit register, so `2^w` is outside its range |
| `Int`, `Int64`, `UInt`, `UInt64`, `Float64` | none: every word is a value. See "cells" below |
| `Float32`, `DType`, an unstated payload, a struct of another module | **refused** — nothing here says what a value of it is |

So the boundary spellings are:

| Mojo | at the ABI |
|---|---|
| `Some(v)` / `Optional[T](v)` | the word `v` — the constructor is the IDENTITY |
| `None` / `Optional[T]()` | the niche word |
| `x is None`, `x == None` | `x == niche` — the same question, the same word |
| `x != None`, `x is not None` | `x != niche` |
| `x.or_else(d)`, `x.value_or(d)`, `x.or(d)` | `x == niche ? d : x` |
| `x.unsafe_value()` | `x` — there is no second word to unwrap |
| `bool(x)`, `if x:` | `x != niche` (`Optional.__bool__` is "does this Optional HAVE a value") |

**Nothing above needs a second register, a hidden word, or a frame**, which is
the whole reason it is a niche and not a tagged pair: a `w`-bit scalar's niche
is a word it cannot produce, so the value stays one word and crosses a
function boundary, a module dylib and a frame slot in the return register like
any other value.

**Cells: a payload that fills the word.** A program that never needs a `None` of
such a type keeps the plain payload word. One that does is built again with
cells (`formal/optional_cells.py`), and so is every library it links:

| Mojo | at the ABI, with cells |
|---|---|
| `Some(v)` | the address of an 8-byte cell holding `v`; it is never changed and never freed |
| `None` | `0` |
| `x.value()`, `x.unsafe_value()` | the word at `x`; the program aborts when `x` is 0 |

The two forms cannot be mixed, because a payload read as an address is a wrong
answer. A library built with cells is a separate file (`….cells.dylib`), its
manifest says `"optional_words": "cell"` (otherwise `"payload"`), and a link of
the two is refused. The conversions are made by type, so a value whose type is not
stated is refused by name instead of being guessed at. In a `.py` file `if x:` and
the operators follow CPython (a present 0 is false, `x + 1` uses the value and
aborts on `None`); in a `.mojo` file they follow `std/collections/optional.mojo`.

**`OptionalReg[T]` is NOT in that table and is refused by name.** It was, on the
strength of the spelling, and that was a wrong answer rather than a missing one:
the register-passable sibling's storage is a PAIR — `std/collections/optional.mojo`
picks `_NicheableOptionalRegStorage[T]` (a `StaticTuple[T, 1]`) or
`_DefaultOptionalRegStorage[T]` (a `!kgen.variant<T, i1>`) through
`_OptionalRegStorageFor[T]`, so `x is None` here would compare against a niche
the value does not have. Which of the two applies is a `conforms_to(T,
UnsafeNicheable)` decided inside the stdlib module, and a build reads
declarations rather than resolving conformances, so `formal/build.py`'s
`refuse_optional_reg_annotations` refuses every annotation of it — parameter,
field, local or return — and names the two storages. A client that wants the
two-word form for `OptionalReg` is asking for the same project as the next
paragraph.

**A client binding one of these symbols needs to know the niche only if it
hand-builds the value.** For a payload whose niche is 0 — every
reference-shaped one — a client cannot tell the two apart by construction either,
which is why the table's word is 0 for exactly that family: an `Optional[String]`
crossing this boundary uses the same null convention a bare `String` does, and
one convention is better than two that agree today.

**This row changed an existing contract, and it is a fix rather than a break for
the same reason the receiver section is.** Before it, `None` was the word 0 for
EVERY payload, so `Some(0)` and `None` were one word: `if z is None` on
`var z: Optional[Int] = 0` took the empty branch on both architectures, with no
diagnostic. Cached artifacts built against the old convention are invalidated by
the `Stability` section below (their content hash covers the ABI), and a client
that hard-coded "0 means empty" for a `Bool` or narrow-integer payload needs the
table above.

## Functions and methods

- **Free function** `fn name(a: A, b: B) -> R` →
  `R name (A_abi a, B_abi b);` (C-keyword names get the documented `mojo_` prefix).
  If `name` is overloaded (2+ definitions with the same name, different
  signatures), the emitted symbol is `name` plus a 6-hex-digit suffix hashed
  from the C parameter types (`_func_csym`/`overload_suffix_for` in
  gimple_codegen.py) — e.g. `abs_a1b2c3`. Non-overloaded names, entry points,
  `@export`-decorated functions, and libc names are never mangled this way.
  An overload has no symbol of its own when it is a template, takes a `*rest`
  or takes a `Some[…]` (one symbol per instantiation, see Generics), or when
  another overload has the same C parameter types.
  - **Formal module dylibs** publish each public overload that does have one. The
    export table's row is named `<name>__ov<suffix>` (`__ov0` for the
    zero-parameter overload, whose symbol is the bare one) and its `symbol` is
    the ABI symbol above. The bare name is never a row, so a call that selects
    no overload binds nothing. Library and importer compute the name with one
    function over the defining module's source (`reflect.overload_rows`).
  - **Selection** (`formal/overloads.py`): a call binds an overload when its
    argument count, keywords and literal kinds fit no other, or when on every
    argument that overload is declared like each other candidate or matches the
    argument's known type exactly where that one does not. Any other call is
    refused.
  - **Formal functions returning a struct of two or more fields** take one more
    word after their arguments: the address of a block the caller reserved,
    which the callee fills and returns. The export table's `returns_frame` row
    names the struct, the file that declares it and its layout (`bytes`, `slots`
    in order, `nested` frames), and an importer whose own reading of the struct
    differs refuses the call (`model.imported_returned_struct`).
- **Struct method** `Struct.method(self, args…)` →
  `R Struct_method (Struct *self, args…);` (self first, by pointer), plus the
  same overload-hash suffix as above when the method is overloaded within its
  struct (`_method_overload_id`).
- **Module-qualified struct method symbols** (v2, this section supersedes the
  bare form above whenever a real module identity applies): a struct's method
  symbol is prefixed with its **home module's qualifier** —
  `<module-qualifier>_Struct_method<overload-suffix>` — computed as
  `module_loader.module_name_for_path(path)` on the struct's defining source
  file (path-relative to `STDLIB_PATH`; falls back to the file's own basename
  outside `STDLIB_PATH`, e.g. a test fixture). Example: `std/utils/_ansi.mojo`'s
  `struct Color` and `std/gpu/host/_tracing.mojo`'s `struct Color` — both
  compiled into one `libmojostdlib.dylib` — become `std_utils__ansi_Color_*`
  and `std_gpu_host__tracing_Color_*` respectively, never colliding at the
  linker regardless of how many unrelated modules define a same-named struct
  (see STDLIB-BUGS.md and `GimpleGen._struct_method_qualifier`/
  `_struct_method_csym`/`_struct_method_csym_static`).
  - **No qualifier** (bare form) applies to: the root module of an ordinary
    `mojo build`/`mojo run` invocation (never compiled alongside another
    module in the same dylib, so no collision risk), and this compiler's own
    self-hosting compiles of its `.py` sources (`gimple_codegen.py`,
    `fire_compiler.py`, `myinterpreter.py`, `module_loader.py`, …) — their
    bootstrap structs (`Scope`, `Parser`, `Interpreter`, …) are exempt by a
    dedicated file-identity gate (current file is a `.py` source under this
    repo's own directory), independent of whether `module_name` happens to
    be set for that particular compile.
  - **Reflection table entries** (`__mojo_reflect`, Stage 4) advertise the
    same qualified symbol the defining module actually emits
    (`reflect.collect_exports`'s `module_prefix` parameter) — a cross-module
    importer that only sees a struct via dylib reflection (no source
    available) derives its home-module qualifier directly from the
    already-qualified symbol string the reflection table provides,
    guaranteeing the client's call site and the dylib's real definition
    always agree.
- **`external_call["sym", Ret](args…)`** → a direct call to the C symbol `sym`
  with `Ret`/arg C types as lowered; one `extern` prototype per symbol is emitted
  (libc names already in our headers are not re-declared). This is the escape
  hatch to libc / OS syscalls (e.g. `write`).
- Functions are forward-declared so mutual recursion and cross-module calls work.

  **Import cycles, formal path.** A library links the ones built before it, so
  the edge back to a module further up the build has no library to link. A
  function across it is bound at load time instead (`formal/back_edges.py`,
  `-U` on the Mach-O link) when its parameters and result are plain words
  (`Int`, `Bool`, a scalar, `String`) and it is concrete;
  the program's link line carries both libraries. If the defining module turns
  out to be compiled without it, the build denies the symbol and starts again,
  so the caller is refused by name rather than failing to load. Any other
  definition across a back edge (a type, a template, a frame-returning
  function) is still not bound.

### The formal backend's receiver convention

**Every method's receiver crosses a boundary by POINTER, on both formal
backends, for every struct.** This section is that rule; the row above it
(`R Struct_method (Struct *self, args…)`) is the same rule, and the formal
backend used to disagree with it on exactly one shape.

| struct | receiver at the boundary | who owns the storage |
|---|---|---|
| two or more fields | the address of a frame of 8-byte slots, one per field, in declaration order | the caller, for the whole call |
| exactly one field | the address of a **one-word cell** | the caller, for the whole call |
| a method with no mutating convention (`self`) | the value, by register | the callee's copy |

So `self.f = x` in a method of either shape writes into storage the caller still
owns, and the write is visible without a convention of its own. Two consequences
are worth stating because they are what a client has to know:

- **A mutating method's return register carries the DECLARED return value and
  nothing else.** `def pop(mut self) -> Int` is one function with two effects:
  the receiver is updated through the pointer, and the popped element comes back
  in the return register. It used not to be lowerable — the return register was
  the receiver, so a method that both changed the receiver and produced a value
  had nowhere to put the value — which is why `std/collections/binary_heap.mojo`
  did not build and why 165 files behind it did not either.
- **The mutating conventions are `mut self`, `out self` and `inout self`.**
  `inout self` names the same convention as `out self` here; it is a different
  spelling, not a different ABI.

A receiver that is a method of a one-field struct is the case worth reading twice,
because the struct's *whole state* is one word: `self._value` and `self` are the
same storage (`formal/build.py`'s `_rewrite_self_fields`), which is why passing
the receiver by pointer is the only way a store to it can reach the caller at
all. A receiver passed by value there would be a copy, and the caller would keep
the old word.

**This is a change to a boundary contract, and the reason it is a fix rather than
a break is that the old convention was not describable in one.** It only worked
for a call in statement position: `c.bump(5)` became `c = Cell_bump(c, 5)`, and a
mutator call in an argument position (`sink(c.bump(5))`) or a call into another
module had nowhere to put that store and silently dropped it — the callee
computed the new value, the caller kept the old one, and both architectures
agreed on the wrong answer. See `bugs/FORMAL_binary_heap_mojo_after_the_len_value.md`
and the commit on `work/formal15-mutator-return-abi`.

**A client calling one of these symbols from C needs no declaration of its own**
if it follows the row above: `int64_t pop(struct Cell *cell)` for
`def pop(mut self) -> Int`, with `*cell` the receiver's current value on entry
and the updated value on exit. A C client that wants the receiver's value
*returned* instead — which is what a caller written against the old convention
was effectively doing — is reading a register the callee never promised.

### Exception-handling entry points

**There is no `mojo_try_push` macro.** An earlier version of this document
specified one, and it was wrong about the current design: `setjmp` is emitted
**directly into the generated function** by the try lowering
(`mojo/backend_gimple/emit_stmts.py` sets `gen._func_used_setjmp` and emits the
region there — `runtime/fire_runtime.h:973` says so in as many words: *"setjmp
is emitted directly in generated functions"*). That is why
`_mojo_exc_stack` and `_mojo_exc_top` are exported `extern` globals rather than
reached through an accessor: the generated code indexes them itself. A client
that wants to establish a catch point increments `_mojo_exc_top` and calls
`setjmp(_mojo_exc_stack[_mojo_exc_top])` in its *own* frame, for the same reason
the old macro had to be a macro.

- **`mojo_exc_pop()`** — pops the topmost frame (`void`).
- **`mojo_raise()`** — `longjmp`s to the current frame (`void`). A real function
  with no `setjmp` of its own, so it is safe to call from a wrapper — the header
  says so beside its own declaration (`runtime/fire_runtime.h:974`, and the
  declaration itself at `runtime/fire_runtime.h:981`).
- **`mojo_exc_msg_set` / `mojo_exc_msg_get`** — set/get the string payload of a `raise` (`void` / `char *`).
- **`mojo_exc_obj_set` / `mojo_exc_obj_get`** — set/get the opaque typed exception object (`void *`).
- **`mojo_exc_type_set` / `mojo_exc_type_get`** — set/get the exception type tag
  (`void` / `int64_t`, over `extern int64_t _mojo_exc_type`;
  `runtime/fire_runtime.h:995-997`, and named in the header comment at lines 10-11). Added since this section was first
  written and load-bearing for typed exceptions.

**Cleanup-thunk registry.** `mojo_raise`'s `longjmp` skips every C statement
between the raise site and the catching `setjmp`, including any `mojo_*_free`
call the codegen emitted for an owned local — those sit at the function's
return/fallthrough points, not on the exception path. This registry is a
userland stand-in for what a real unwinder's landing pads provide: codegen
pushes a thunk after constructing an owned local, and cancels it at the same
free call it already emits on the normal path. `mojo_raise` walks and invokes
every still-live thunk back down to the catching try's checkpoint before it
`longjmp`s, so an owned local is freed exactly once on whichever path actually
runs. **Every entry point in the registry returns `void`** — including
`mojo_cleanup_cancel_n`, whose `int64_t` is its *argument* and not its return
type; all of them are declared in `runtime/fire_runtime.h` beside the comment
quoted above, with the rationale in the same header and in
`doc/OWNERSHIP_MODEL.md`. **The list below is the whole registry** — the depth counter `extern int _mojo_cleanup_top` is exported
beside it — and it is pinned by name against the header rather than against this
paragraph, so a push family added to the runtime fails here rather than
silently going undocumented:

- **`mojo_cleanup_push_dict`** / **`mojo_cleanup_push_list`** /
  **`mojo_cleanup_push_set`** — push a heap-owning thunk (`void *`).
- **`mojo_cleanup_push_dict_stack`** / **`mojo_cleanup_push_list_stack`** /
  **`mojo_cleanup_push_set_stack`** — push a *stack*-allocated thunk. Distinct
  from the above because an unwind past one of these must call `mojo_*_destroy`
  (buffer-only teardown) and never `mojo_*_free`, which would `free()` a stack
  address.

  **Spelled out in full rather than as `` `head` / `_tail` `` shorthand**, and
  that is deliberate in a contract document rather than a style note: the
  shorthand is ambiguous about where the shared prefix ends —
  `` `mojo_cleanup_push_dict_stack` / `_list_stack` `` reads as prefix
  `mojo_cleanup_push_` and as prefix `mojo_cleanup_push_dict_` equally well — so
  a reader, and `test_formal_doc_truth.py`'s registry check, has to guess. Every
  name in the registry above is written out.
- **`mojo_cleanup_push_ptr(void *p)`** — a struct instance: the unwind
  `free()`s the whole block. It is a heap family, not a stack one, despite the
  bare spelling.
- **`mojo_cleanup_push_list_strs(void *p)`** — a list that **solely owns** its
  string elements (every one freshly allocated by the runtime function that
  built it; see `mojo_list_free_owned_strs`). A list of strings is usually
  *borrowed*, so this is chosen by the owner and never inferred from the
  element type — which makes it the one entry in this registry a caller can get
  wrong by inference rather than by omission.
- **`mojo_cleanup_push_closure(void *p)`** — a closure's bound method and its
  environment are one allocation unit (see `mojo_closure_free`), and this frees
  both.
- **`mojo_cleanup_push_cattr(void **slot, void *saved)`** — a class-attribute
  cell global (codegen's `_cattr_restore_begin`): `slot` is the global's
  address and `saved` the cell it held on entry to the function. The unwind
  writes `saved` back, so a function that never restores the cell itself does
  not leave the global on the inner cell when an exception is caught further
  up. Normal exits pop the record instead of running it.
- **`mojo_cleanup_cancel_n(int64_t n)`** — pop the `n` most-recently-pushed
  thunks **without invoking them**; called immediately before the inline frees
  they duplicate.
- **`mojo_cleanup_checkpoint_save()`** — record the current depth as the
  catching try's checkpoint.
- **`mojo_cleanup_pad_checkpoint(int lvl, int nc)`** — record the checkpoint for
  exception level `lvl` as the depth `nc` records below the current depth, for a
  level the *runtime* pushed (a coroutine resume pad, a generator close pad)
  rather than one generated code entered. `mojo_cleanup_checkpoint_save` records
  the whole current depth, which is right on the frame that owns the locals about
  to be pushed; a runtime pad is pushed from the resumer's context and the
  resumed body's records are re-pushed above it afterwards, so the pad's
  checkpoint has to leave exactly those out. A stale slot would make the pad's
  unwind free live owned locals of the outer frames.

**Coroutine boundary.** `extern int _mojo_exc_pending` with
`mojo_exc_pending_set` / `mojo_exc_pending_get`
(`runtime/fire_runtime.h:1103-1105`). This is the one entry set a client must not
guess at: the generated C++ generator body calls it at the `extern "C"
_resume()` boundary, because an ordinary `yield from` delegation loop re-throws
as a C++ exception and gets unwound for real, while GIMPLE C code calls
`mojo_raise()` itself. A callee on that boundary that is not a live GIMPLE C
frame must not have its `longjmp` cross ordinary live C frames — the header's
own comment on the set explains why in terms of a suspended frame no longer
existing (`runtime/fire_runtime.h:1076-1102`).

### A `*rest` parameter: a fixed-arity SPECIALIZATION per call site, and no
### new calling convention

**Decided 2026-10-05 (`work/formal59-docs`), for the formal dylib path.**
`bugs/FORMAL_a_variadic_parameter_read_has_no_abi.md` §5 step 1 asks for this
decision to be written here before any emitter moves, and this is it.

**The decision: `def f(head, *rest)` called with N extras becomes an ordinary
fixed-arity function `f_<N>(head, r0, …, r<N-1>)`, one per distinct N, produced
by the SAME demand mechanism `Generics` below already uses for a type argument.**
No calling convention changes, no frame changes, no `lib/ProofLib.lean` change,
and therefore no ABI break: a specialized function is a function, and everything
downstream of this document — both emitters, the frame analysis, the contract
ladder, the value-flow model — already knows what a function is.

**Why not the other two shapes the bug doc lists.** A *packed heap block the
callee owns* needs somewhere to put a count and a base, which is two words where
the value model has one, plus a free/entry discipline at every `return`, plus the
block's layout in the value model — so it is the one shape that costs an ABI row
AND a memory argument. *Refusing at the declaration* is what the tree does today
and it loses the seven files the bug doc measured, five of which are
`std/algorithm/backend/tile.mojo`'s two `tile(…)` overloads iterating
`*tile_size_list` and indexing `*primary_tile_size_list[i]`.

**Why this shape and not the other one that needs no ABI change.** Because the
demand mechanism is already the answer to the problem that makes this hard, and
that problem is not "how do I pass a variable number of arguments" — it is "the
count is knowable only per CALL SITE, and one function is reached from many call
sites". `Generics` below already carries a specialization key from an importer
across the dylib boundary into the *defining* module's own build
(`build_module_dylib`'s `demands`), already keys the resulting artifact's
identity on it so two specializations are two artifacts, and already forbids
exporting a specialization under its base name. An arity is one more key on that
machinery. The alternative — passing the count in a register — is exactly what
the bug doc rules out, and it is what would need a value-model change.

Five properties are load-bearing, and the failure mode in each is a program that
builds and computes the wrong answer rather than one that fails:

* **The BODY is rewritten, not just re-declared.** A read of `*rest` is a read
  of the sequence the extras form, so `len(rest)` becomes a constant, `rest[i]`
  becomes the named parameter, and `rest[0]` on an empty specialization is a
  refusal rather than a subscript into nothing. Re-declaring the parameters while
  leaving the body reading a name that no longer exists is the miscompile.
* **An arity that is not statically known cannot be specialized and is refused
  by name.** A call through a function value, and `f(*args)` forwarding another
  function's extras, are the two shapes; both already have a refusal and both
  keep it.
* **`**kwargs` is NOT this.** A keyword collection's KEYS are not knowable at
  the call site, so there is no arity to specialize on; `**kwargs` spread
  construction/call paths through literals/locals are answered in the shared
  model (commit 4e0e6d3bd), and a `**` parameter that a callee would need to read
  remains a separate question (`bugs/FORMAL_a_variadic_parameter_read_has_no_abi.md`),
  with the two refusers separate for that reason.
* **The mangling is `monomorphize.mangle`'s, not a new spelling.** It is
  INJECTIVE, and `test_formal_monomorph.py::a_stated_mangled_spelling_is_the_one_
  the_mangler_produces` reads every `doc/` and `bugs/` file for a stated
  mangled spelling — so this section states no spelling of its own, on purpose.
* **A specialization is never exported under its base name.** The trie rule
  below says why for a template; an arity specialization is the same statement.

**What this does not decide, and it is not small:** a `*rest` whose extras must
be passed ON to another `*rest` (the forwarding case above), and the byte
identity of the demand key — `demands_key` currently digests type arguments, and
an arity has to join that digest rather than sit beside it.

## Generics

A leading underscore keeps a name out of a module's exports, but not a template
out of instantiation: an instantiation is compiled because an importer asked for
it by name, so `_pick[Int]` is exported as `_pick_1_T_3_Int` exactly as `pick`'s
would be.

A generic is not a single symbol; each instantiation is. The boundary symbol for
`Generic[Args]` is the **monomorphized** function, mangled as
`Generic__method__<mangled-type-args>`, keyed in the CAS by `hash(template-id,
concrete type args, comptime params)`. The reflection table exposes the generic
*template* plus a C-ABI `instantiate` entry point so a client (or another
language) can request an instantiation that is then published into the shared
CAS.

**Implemented, 2026-10-03, on the formal dylib path** (`formal/monomorph.py`).
A module dylib is compiled for the instantiations its importers ask for, each as
a CONCRETE declaration under the mangled name — `struct Pair[Int]` becomes
`struct Pair_1_T_3_Int` — compiled into that module's own library and exported
with that module's qualifier, so the boundary symbols are
`<module>_Pair_1_T_3_Int` and `<module>_Pair_1_T_3_Int_<method>`. Everything the
export rule already knew how to say is unchanged; what changed is that a module
declaring only a template now HAS something to export, and
`formal/build.py::no_public_api_reason`'s "a parametric type has no single
boundary layout either" no longer describes a module whose instantiations are
known.

Three properties are load-bearing and are worth stating here because the failure
mode in each case is a program that builds and computes the wrong answer:

* **A type argument must be a TYPE, and a name the reading scope does not bind
  as a value.** `Pair[t]()` with `var t = Float64` is not an instantiation of
  anything: the substitution would produce `var first: t` in a module that does
  not declare `t`, and the build would not notice — a field's declared type is
  not read by the framing decision — so `first + second` would compile as
  integer addition and print `3` where the source says `4.0`. The demand is
  dropped instead, and the call site keeps its brackets.
* **The demand set is part of the artifact's identity**, in the cache key and in
  the file name, for the same reason `arch` is: `Pair[Int]` and `Pair[String]`
  are two different libraries, and a program handed the wrong one binds a
  symbol it did not ask for.
* **A template is never exported under its base name.** One trie entry cannot be
  two instantiations.

**A template need not be written with a bracket list** (2026-12-21). A
parameter annotated `Some[Writer]`, or with a parametric type left unbound
(`Scalar`, `SIMD`, `SIMD[dtype, _]`), leaves a type for the CALL to supply, so
its function or method is a template too. A module library leaves out the
uninstantiated original of a function or non-dunder method that is a template,
in either spelling, unless the library's own concrete code reaches it. What an
importer gets depends on its call:

* a call with a concrete witness publishes the instantiation in the importer's
  own image, since the witness may be the importer's own type;
* a call that states none (`g(3)`, or a forwarder whose own parameter is an
  existential) demands the ORIGINAL (`formal/monomorph.py::original_demands`).
  That demand is part of the library's identity like any other, and the
  library then compiles the body. A demand can be wrong: `x.write_to(w)` with an
  `x` of unknown type asks every struct that declares a `write_to`. So when the
  demanded originals do not compile, the library is built without them, under a
  name of its own, and its manifest's `withheld` maps each to the reason. The
  image whose call does bind one is refused with that reason
  (`model.withheld_original_refusal`).

A method left out is therefore never silently missing from a program that calls
it: the call is what brings the body, or its refusal, back.

What a left-out body calls is not demanded either: an image's demands are read
from the definitions it carries (`formal/monomorph.py::without_dead_templates`).

**Any definition the formal path cannot compile is left out in the same way**
(2026-12-22, `formal/uncompiled.py`). The library is compiled again without the
body, or the module-level `comptime` name, that its refusal is about. The
declaration stays, so dispatch and field layout read what the source says and no
other definition takes the name over. The manifest's `uncompiled` maps each name
to the reason, and the library's path says that it lacks them. A use is refused
with that reason: a call, a function passed as a value, a method, an operator,
`len`, a name a package forwards, and for a type every signature, local and
field written with it. In the library, a definition that uses one is left out in
its turn. The file being built is not a library: a refusal in it stands.

The mangling is `monomorphize.mangle`, and `Pair[Int]` is `Pair_1_T_3_Int` — not
`Pair_Int`, and the difference is load-bearing: `mangle` is INJECTIVE, each
argument emitted as `{len(name)}_{name}_{len(value)}_{value}` under the base
name, so a name cannot be read back ambiguously and two instantiations cannot
collide (`monomorphize.py`'s `mangle` and `_fields` state both, and
`bugs/imported-generic-elaboration-defect` is why
the flat spelling was replaced). It is what the compiled path's `Elaborator`
computes and what its objects are named.

That is the one place where this section's illustrative spelling
(`Generic__method__<mangled-type-args>`) is not what is emitted, and it is
spelled out here rather than left for a reader to discover: one mangling in the
tree, two sections that could each be read as mandating their own, and a
consumer that computed the other one would bind nothing. **A document that
states a mangled spelling states THIS one, and says where it comes from** — the
stale spelling is a defect in the CONTRACT, not only in a test, so
`test_formal_monomorph.py::a_stated_mangled_spelling_is_the_one_the_mangler_produces`
reads every `doc/` and `bugs/` file and fails on any mangled spelling
`monomorphize.mangle` does not produce.
`bugs/FORMAL_generic_monomorph_scope.md` records what the mechanism does not yet
cover.

The compiled (GIMPLE) path continues to monomorphize generics inline in its
codegen rather than through this module's demand set; the two are different
engines on different backends and share the mangling and the substitution.

### When a module dylib is built at all: per EDGE, not per module

**2026-10-04, `formal/imports.py::library_free_edges`.** A module dylib exists
so that something on an import edge can bind a symbol in it, so whether it is
built is a question about the EDGE and not about the module. An edge that binds
no name the dependency could publish as one boundary symbol gets no library:
`from .binary_heap import BinaryHeap` binds a template, and since a template is
never published under its base name (above), that edge cannot bind a symbol
whatever `binary_heap.mojo` exports. Measured cost of asking per module instead:
163 swept files, 162 of which named nothing the refusing module declares — they
import a package that re-exports one template.

Four things keep a library on an edge, and each is a binder the import statement
does not enumerate: a bare `import m` (so `m.f(…)` is possible), `from m import *`
(the export set is a fact about a library that does not exist yet), a `from m
import …` inside a function body, and a **demanded instantiation** — that last
one is why `Pair[Int]()` still builds the library that publishes
`Pair_1_T_3_Int`.

A bare call to one of these names is still a refusal, and it is refused at the
call: `widen(3)` names no instantiation, so no spelling of it has a callee.
Naming the callee and the rule is the message's job
(`formal/model.py::imported_callee_refusal`), because the alternative — a
library that was never built — leaves the link-time bind audit to explain it.

## Stability

This contract is versioned with the reflection-table schema. A change to any row
above is an ABI break and invalidates cached artifacts (their content hash
includes the ABI/target, so stale artifacts are simply never matched — they are
not silently mis-linked).
