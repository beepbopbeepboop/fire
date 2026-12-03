# CODEGEN: Python integers are int64_t, so values past 2**63 wrap

Status: open. Measured 2026-12-03 as the last four non-design rows of
`tools/pydiff_corpus/` (plus they are the only reason `flow/19`, `flow/20`,
`strings/15` and `strings/33` differ).

## Measured state

Reproduce one: `python3 tools/pydiff.py tools/pydiff_corpus/flow/20_big_ints.py --show`.

| verdict | program | first differing line | CPython | compiled |
|---|---|---|---|---|
| WRONG | `flow/19_int_floor_mod_negative` | 15 | `801` | `185` |
| WRONG | `flow/20_big_ints` | 11 | `12157665459056928801` | `-6289078614652622815` |
| WRONG | `strings/15_str_repr_ints` | 11 | `100000000000000000000` | `7766279631452241920` |
| WRONG | `strings/33_int_from_str` | 16 | `99999999999999999999` | `7766279631452241919` |

Each is a Python `int` outside int64_t: `3 ** 40` (the row reaches it through
`3 ** 40 % 1000`), a literal `12157665459056928801`, and `int("1" + "0"*20)`.
The compiler's `int` is the C `int64_t` everywhere (the value model is "one
64-bit word"), so these wrap modulo 2**64 in arithmetic and in `int(str)`.

## The decision this needs

Python semantics require unbounded `int`. Three shapes are on the table, and
the choice decides the whole implementation. It is an owner-level decision
because it changes the value model, not one code path:

1. **Heap BigInt with a tagged word (recommended).** `int` stays a word; a
   value that does not fit becomes a heap `MojoBigInt` box (a new box kind
   `'I'`, beside the existing `'v'`/`'b'`/`'d'`). Arithmetic, comparisons,
   hashing, `repr`/`str`, `int(str)`, `int(float)` and the int/float
   coercion sites dispatch on the box. Small ints stay allocation-free, which
   is what keeps the compiler's own speed and the memory tripwires green.
2. `__int128` only: fixes the corpus rows but still wraps above ~1.7e38, so it
   is a stopgap, not Python semantics. Rejected unless the goal is narrowed.
3. Refuse at compile time: honest but does not close the rows.

The plan below assumes (1). It is deliberately staged so each stage is
independently green.

## Implementation plan (stage 1: representation and the arithmetic core)

Files, in order:

1. `runtime/fire_runtime.{c,h}`
   - `typedef struct { int64_t sign; int64_t n; uint32_t *limb; } MojoBigInt;`
     (base 2**32 limbs, little-endian; `sign` ∈ {-1, 0, 1}; `n == 0` is never
     allocated).
   - Constructors: `mojo_bigint_from_int64`, `mojo_bigint_from_str`,
     `mojo_bigint_from_double_bits` (truncate toward zero, raise on inf/nan as
     CPython does).
   - Arithmetic: `mojo_bigint_add/sub/mul/divmod/pow` (schoolbook is enough;
     `divmod` needs only `//` and `%` with Python's floor rule, which is the
     same sign correction the runtime's int `mojo_py_floordiv` already applies).
   - Comparison, `mojo_bigint_repr` (decimal by repeated division by 1e9),
     `mojo_bigint_hash` (CPython's own `mod 2**61 - 1` rule is not required for
     this tree; a stable hash over the decimal limbs is).
   - A box kind `'I'` holding `MojoBigInt *`. `mojo_is_boxed`, `_box_spelled_by_kind`,
     `mojo_box_int`, `mojo_box_word`, `mojo_isinstance_p` (type_id 2) and
     `mojo_repr_boxed` each get their `'I'` arm; `_int_slot_word` keeps the
     pointer (a big int has no 64-bit spelling, exactly like a double box).
   - `mojo_int_of_word` gains the `'I'` arm (its result is a word; a big value
     cannot be one — it must stay the box, so the signature needs the same
     "returns a word OR a box" contract `mojo_add_words` already has).

2. `mojo/backend_gimple/emit_exprs.py` + `emit_calls.py`
   - The arithmetic arms for `+ - * // % **` on `int`/`int` and the mixed
     int/word cases call new runtime entry points `mojo_int_add_words` etc.
     that do the int64 fast path first and fall back to BigInt on overflow
     (`__builtin_add_overflow`), returning a plain word or an `'I'` box.
   - Mark the result as a possible box (`_word_mark_dyn` / `_word_mark_boxed`)
     so every consumer's existing dyn-word dispatch handles it. This is the
     same contract the double box already has, and it is why the stage can be
     landed without touching most consumers.
   - `print`/`str`/`repr` already route a dyn word through
     `mojo_cstr_or_int_str` / `_mojo_type_name_word`; the `'I'` arms make them
     print the decimal.

3. `runtime` + codegen: `int(str)` and `int(float)`.
   - `mojo_int_of_word` currently parses with `strtoll` (wraps). Parse into a
     BigInt when the digit string does not fit (`mojo_bigint_from_str`), and
     return the `'I'` box.

4. Coercion sites that must refuse or convert rather than truncate:
   `range(x)`, list indices, `ord`/`chr` bounds checks, struct field stores of
   `int64_t`, `mojo_list_get_int` slots. Each already has an int64_t contract;
   the plan is to make the *conversion* sites raise `OverflowError` (CPython
   does for `len`/index) and keep the value boxes only where Python keeps ints.

## Tests that prove each stage

- `python3 tools/pydiff.py tools/pydiff_corpus/flow/19_int_floor_mod_negative.py tools/pydiff_corpus/flow/20_big_ints.py tools/pydiff_corpus/strings/15_str_repr_ints.py tools/pydiff_corpus/strings/33_int_from_str.py --show` — all four OK.
- A new `test_gimple_runner.py` case per operation at the boundary
  (`2**63 - 1 + 1`, `(2**64) // 3`, `-(2**70) % 7`, `int("9"*30)`, `str(2**100)`).
- `compile_stdlib.py` (610 passed, 0 unexpected, 0 skips) and
  `build_stdlib_dylib.py` (0 skips) — the compiler's own int arithmetic is the
  hottest path in the tree, so a slow box would show up in the runner wall
  time and in the memory tripwires.

## Why this is a project, not a row

The compiler compiles itself with these arithmetic paths. Every stage has to
keep the self-host chain green (the 3-stage bootstrap compares generated C byte
for byte), so the box kind and the overflow-only fallback must be introduced
before any op switches to them.
