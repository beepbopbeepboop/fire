# `bool()` of an int64 word with zero low-32 bits answers False (compiled), True (CPython)

`bool(x)` where `x` is a statically `int64_t` word lowers to
`mojo_make_bool((int)x)` -- a 32-bit truncation -- so any word whose low
32 bits are zero reads as falsy. CPython answers by the word's full value:
a nonzero integer is True whatever its low bits are.

    x = 2**32
    if x:
        print('if-truthy')
    print('bool:', bool(x))

Measured 2026-12-24 (reference-compiled vs CPython, single file, no imports):

    compiled: if-truthy / bool: False
    CPython:  if-truthy / bool: True

The two truth-test paths disagree on the SAME value: `if x:` goes through
`_ensure_bool_cond`'s static-word arm (emit_stmts.py, the full-width
`x != 0` comparison) and answers True, while `bool(x)` never reaches it.

The lowering: `_lnc_bool` (mojo/backend_gimple/emit_calls.py) answers the
container shapes (`len(x) != 0`), `char *`/double/float, words of UNKNOWN
kind (`_word_is_dyn`/`_dyn_word_locals`/maybe-none -> `_ensure_bool_cond`
-> `mojo_truthy_word`) and struct pointers (`ends_in_star` -> the object
protocol), then returns None for a plain `int64_t` word. None falls
through to the generic call at the end of `_lower_named_call`:
`t = mojo_make_bool((int)v)` -- and `mojo_make_bool` takes an `int`
(fire_runtime.c: `int mojo_make_bool(int val) { return val ? 1 : 0; }`),
so the argument coercion casts the word to 32 bits first.

The same truncation covers pointer-shaped words: an int64 word holding a
heap address answers `bool()` off its low 32 bits, so an address that
lands on a 4 GiB boundary reads False. Found while fixing
CODEGEN_object_call_lowers_to_zero_word (that doc is deleted with its
fix): the `object()` sentinel's DIRECT `bool(object())` form is fixed
there (the arm dyn-marks its result, so `bool()` asks `mojo_truthy_word`),
but a store/read round-trip (`o = object()` then `bool(o)`) presents a
static `int64_t` read and reaches this truncating arm -- whether it
answers False depends on where the allocator placed the block, while
`bool(2**32)` reaches the same arm and answers False deterministically.

## Next step

Make `bool(<plain int64 word>)` agree with `if <word>:`: add an arm to
`_lnc_bool` BEFORE its `return None` that routes a plain word
(`TypeLattice.is_word(_bt)`, none of the dyn/maybe-none conditions above
already matched) through `gen._ensure_bool_cond(_bt, _bv)` -- the same
call the dyn arm makes, whose static-word branch is the full-width
`val != 0`. The result is a `_Bool` temp exactly as the dyn arm returns,
so every consumer (`print(bool(x))`, `x = bool(y)`, comparison chains)
sees the same shape it sees from the dyn arm today. For ordinary small
ints the answer is unchanged (`5 != 0` is True, `0 != 0` is False -- the
same as `mojo_make_bool((int)v)` gave); only the truncated-to-zero words
change, and they change to CPython's answer.

Quick test: the repro above (`bool(2**32)` must be True, and `if x:` /
`bool(x)` must agree), compiled vs `python3 fire.py run` / CPython on the
same text. A second case worth pinning beside it: `bool(0)` stays False
and `bool(5)` stays True (the arm must not regress ordinary ints).
