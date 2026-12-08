# SUITE: `gimplerunner`'s `gimple_boxed_mut_local_survives_try_and_raise` crashes once the accumulator passes 2^32 (`TypeError: ... 'int' and 'int'`)

Status: open, measured 2026-12-08 while running `test_gimple_runner.py` for an
unrelated dict-iteration change. PRE-EXISTING: it reproduces with that
change's `mojo/` diff applied in reverse, i.e. on the merge base, byte for
byte.

## Repro

    python3 test_gimple_runner.py
    # FAIL  gimple_boxed_mut_local_survives_try_and_raise:
    #       expected stdout '5010049700\n2\n106\n', got '' (exit 1)

The case (`test_gimple_runner.py` ~line 6991) is a `var x = n` captured
`nonlocal` by a nested `def bump`, with `try/raise ValueError/except`, called
100000 times from `main()` and summed into `var total`. Its comment says a
thunk miscount there is a double free — that is NOT what fails. Running the
compiled binary directly:

    Unhandled exception: TypeError: unsupported operand type(s) for +: 'int' and 'int'
      mojo_raise
      mojo_raise_type_error
      mojo_add_words + 144
      _gimple_main + 116          <-- the caller's `total += guarded(r)`

## The trigger is the accumulator's MAGNITUDE, not the box/ownership shape

Reducing only the call count (same program otherwise):

| loop bound | `total` | result |
|---|---|---|
| 70000 | 2457034700 | correct, exit 0 |
| 90000 | 4059044700 | correct, exit 0 |
| 95000 | 4510034700 | **TypeError, exit 1** |
| 100000 | 5010049700 | **TypeError, exit 1** (the registered case) |

4059044700 < 2^32 (4294967296) < 4510034700: the failure starts exactly when
the running sum enters the region where the loaded image is mapped (the
symbol detail below), which is why the loop BOUND — not the box or the
try/except — is what the table is varying.

`mojo_add_words`' ONLY `mojo_raise_type_error` is its
`mojo_word_is_text(a) || mojo_word_is_text(b)` arm, and that predicate is
`mojo_is_str_box(v) || mojo_boxed_is_str(v)` — at least one operand is
classified as TEXT at run time. `_mojo_arith_type_name` then names a bare
word `int`, so both sides say 'int': the message reports the misclassification
rather than a real type mix.

Instrumented runtime (`printf` in that arm, same generated C, gcc-mp-15
`-fgimple`), the first failing add is:

    DBG add_words a=4372849571 b=93519 text_a=1 text_b=0

`a` is the accumulator (an integer well under int64), classified as TEXT.
The test binary's own code is at `0x104A…` (the same run's stack shows
`mojo_raise_type_error` at `0x104A16F58`), and 4372849571 is `0x104A….` — the
integer's value falls INSIDE a loaded image's mapped range, and
`mojo_boxed_is_str`'s last-resort arm accepts `_mojo_in_static_image(v, 1)` as
"an unregistered char[N] literal in the image's read-only data". An OBJECT
address is never a bare integer, but this test cannot tell one from the other
by range: any integer that happens to collide with the image is a string.

That is also why the trigger is a MAGNITUDE: the accumulator only collides
once it grows into the image's address span. A standalone probe binary whose
layout puts 4.29e9-5.01e9 outside its image ranges answered those values
`boxed_is_str=0`, which is the same code being right by layout accident — the
registration probe (`_reg_str`, added for `d[3000000000] = 1`) is the sound
half; the image-range fallback is not.


## Next step

1. Reproduce without the box/try machinery at all, to confirm the arithmetic
   helper is the whole story. A word whose value is a runtime fact + that
   value colliding with the binary's image range is the shape; e.g. a mixed
   list (`xs = [1, "a"]` to force the word path, then store a colliding int
   into it) or a function whose return kind is a join. The
   `print(add(2147483648, 1))` shape does NOT reproduce (a known int takes
   the native add, not `mojo_add_words`). Note the collision depends on the
   BINARY's layout, so a reduction must be checked against the same build.
2. Fix `mojo_boxed_is_str`'s image-range fallback: an OBJECT address is never
   a bare integer only because of a range test — the same argument that made
   `_reg_str` the sound half for the literal pool applies here. Either
   register every codegen string literal (`mojo_str_register` already exists;
   the `static char * _slit_N` pool is registered at startup) and drop the
   range fallback, or narrow it to a genuinely distinguishable case (a
   `char[N]` inside loaded image data that has no registration). Measure what
   `_mojo_in_static_image` is still needed for before narrowing it; the
   regression net is `tools/pydiff_corpus` + `test_runtime_diff.py` +
   `test_ptr_registry.py`.
3. `_mojo_arith_type_error_msg` should not name a text operand 'int' in the
   meantime: give the message the kind the PREDICATE used, so the next
   occurrence is readable. Diagnostic only.
4. The existing `gimple_boxed_mut_local_survives_try_and_raise` case is the
   regression test — it asserts the exact totals and is unchanged. A direct
   runtime case belongs in `test_ptr_registry.py` (`mojo_boxed_is_str` on an
   integer inside the image range).

## Done when

`python3 test_gimple_runner.py`'s
`gimple_boxed_mut_local_survives_try_and_raise` prints `PASS`.
