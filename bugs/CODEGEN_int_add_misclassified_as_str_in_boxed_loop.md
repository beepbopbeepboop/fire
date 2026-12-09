# CODEGEN: the boxed-mut-local loop raises `TypeError: unsupported operand
# type(s) for +: 'int' and 'int'` once the running total is large (the
# `gimple_boxed_mut_local_survives_try_and_raise` case)

Status: open. Measured 2026-12-08 on master (`a4557d7ef`) while verifying the
coercion-site fix (bug:CODEGEN_bignum_coercion_site_gaps, whose doc was deleted
with its fix). Reproduced with that fix REVERTED (`git apply -R` of only
`runtime/`, `emit_calls.py`, `gimple_codegen.py`), so it is pre-existing and not
that landing's.

## Measured

`python3 test_gimple_runner.py` reports **732 passed, 4 failed**; three of the
four are the int-vs-float operand-swap sites (`1e-9 > 0` inverted,
`d["b"] == 1.5` False, `d[key+1] == 1.5` False) — that bug was FIXED
2026-12-08 (commit 0e882489f; its doc is deleted). The
fourth is this one, and it is NOT that family:

    FAIL  gimple_boxed_mut_local_survives_try_and_raise:
          expected stdout '5010049700\n2\n106\n', got '' (exit 1,
          stderr ... _gimple_main + 116 ...)

Full stderr from the compiled binary:

    Unhandled exception: TypeError: unsupported operand type(s) for +: 'int' and 'int'
    0 mojo_raise + 84
    1 mojo_raise_type_error + 24
    2 mojo_add_words + 144
    3 run_9f63a2 + 104
    4 _gimple_main + 260
    5 main + 32

The raise is `mojo_add_words`' STRING arm (`runtime/fire_runtime.c`, the
`if (mojo_word_is_text(a) || mojo_word_is_text(b)) mojo_raise_type_error(...)`
just below the `mojo_word_is_text(a) && mojo_word_is_text(b)` concat arm). The
message names both operands 'int' because `_mojo_arith_type_name` answers
`"int"` for any BARE word — so one operand is a bare pointer the STRING
predicate accepted (`mojo_boxed_is_str`), not a box.

## Reduced

The same source, split into `run(1)`, `run(1000)`, `run(10000)`,
`run(100000)` calls in one compiled program:

    run(1)     -> 1            correct
    run(1000)  -> 600200       correct
    run(10000) -> 51004700     correct
    run(100000)-> CRASH, the TypeError above, at `total += guarded(r)`

So the answer is right until some iteration count between 10,000 and 100,000;
the failing `+` is the running-total add in `run`, and the value there is
~5.0e9 (the 100k total is 5,010,049,700). `total + 1` with a 5010049700
LITERAL and with a plain loop-free int add works, so it is not simply "an int
in this range is misread": the misclassification needs the state the loop
builds (or the specific value the loop reaches).

## Leading direction (not yet measured)

`mojo_boxed_is_str` (`runtime/fire_runtime.c`, just above
`mojo_word_is_text`) classifies a bare word as text when it is a registered
string, inside the static image (`_mojo_in_static_image`), or a live heap
block (`_mojo_heap_block_size > 0`). The word here is a plain integer that one
of those three predicates accepted, so the next step is to instrument the
STRING arm of `mojo_add_words` to print `a`, `b`, `mojo_is_boxed`/kind of
each, the three predicate results, and the loop index at failure:

    fprintf(stderr, "ADD TEXT a=%lld b=%lld boxed=%d/%d reg=%d img=%d heap=%zu\n", ...);

Then decide between (a) `mojo_boxed_is_str` being too wide for an
arbitrary-word argument, and (b) the boxed mut local storing a str-shaped
value into the running total (`x` / the closure box) and reading it back as a
non-text integer on the next iteration — `_mojo_arith_type_name` cannot tell
those apart, which is why the message is uninformative.

The test to keep is `gimple_boxed_mut_local_survives_try_and_raise` in
`test_gimple_runner.py` (it is currently the gimplerunner job's 4th failure,
and the job carries no `expect=` marker, so it is red on the tree).
