# CODEGEN: a word-op result rebound to a guessed-int64 local double-boxes (nondeterministic wrong answers)

## Status (2026-12-12 — filed from rustbench Phase 0; not fixed)

A masked-recurrence loop gives **nondeterministic wrong answers** in
compiled programs in one specific typing context, and correct answers
in a near-identical one. Measured 2026-12-12 (`fire.py build -O2`,
gcc-mp-15, arm64):

```python
def run_batch(n, reps):        # called from a harness main (argv ints)
    acc = 0
    while r < reps:
        i = 0
        while i < n:
            x = i * 3 + 1
            acc = ((acc + x) ^ (acc * 2)) & 18446744073709551615
            i = i + 1
    return acc
```

- n=16, 100, 200, 400, 800: correct (matches CPython/Rust sim).
- n=1024: wrong, and *different on every run* —
  `532719525184`, `523068402592`, `514403625888`, `518564244256`…
  (heap-address-shaped values; CPython sim: `11889815269302068736`).
- The same loop in a standalone probe (`main()` body, and a plain
  `f(n)` called with a literal) prints the correct answer repeatably.

Generated C for the failing shape (`--dump-full`, run_batch with
guessed `int64_t` locals):

```c
_t12 = mojo_xor_word (_t9, _t11);
_t14 = mojo_make_int_base (_slit, 10);      /* 18446744073709551615 */
_t16 = mojo_and_word (_t12, _t14);          /* returns a WORD ('I' box if big) */
_t17 = mojo_box_word (_t16);                /* <-- boxes the word again */
acc = _t17;
```

`mojo_and_word` already returns a word; `mojo_box_word` on that word
wraps the *pointer-shaped payload* as a plain integer, after which
`mojo_mul_word(acc, 2)` happily multiplies a heap address. The
standalone probes do not take this store shape (their locals are not
guessed `int64_t` in the same way), which is why they pass — the
trigger is the guessed-int64 local being rebound from a word-op
result (`x = box_word(word_op(...))`).

Suspected family: any guessed-int64 local rebound from
`& | ^` (and possibly other `_bi_`-family word ops) whose result can
be an `'I'` box. The runtime helpers themselves look correct
(`_bi_bit_word` in `runtime/fire_runtime.c`).

## Next step

1. In the `& | ^ ~` lowering for a guessed-int64 target local, drop
   the `mojo_box_word` re-box (store the word-op result directly), or
   prove the result plain before boxing — mirror whichever arm the
   working standalone shape takes in the dump.
2. Pin: this recurrence at n=1024 run 20× must be deterministic and
   equal to the CPython sim; add the loop to
   `test_regress_int64_native_arith.py` (or a bitwise-bignum sibling).
3. Audit the other word-op arms (`mojo_add_words` result rebound to
   guessed locals is older and presumably sound — confirm by the same
   determinism pin, since a silent variant may already exist).
