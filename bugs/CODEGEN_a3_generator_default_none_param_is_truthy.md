# CODEGEN: an A3 generator's `None`-defaulted parameter is taken as truthy in `if a and b`

**Status:** open. Found 2026-12-09 while adding the regression test for
the "object is not iterable" a `suffix=None` generator raised (its `and`/`or` truthiness fix in
`mojo/backend_gimple/cpp_core.py`). Not covered by that fix: this shape goes through the
A3 gimple backend, and the wrong answer is already present before any `and` lowering.

## Repro

    def g(a=None, b=None):
        if a and b:
            yield "both"
        else:
            yield "not-both"
        if b or a:
            yield "either"
        else:
            yield "neither"
    def main():
        for v in g():
            print(v)
        for v in g(1, 2):
            print(v)
    main()

Run through `test_gimple_generator_runner._build_generator_program`.
CPython: `not-both`, `neither`, `both`, `either`.
Compiled (measured 2026-12-09): `both`, `either`, `both`, `either`.

So `g()` with both parameters defaulted to `None` takes the `a and b` true branch, and
`b or a` is also wrong for the default call's `neither` answer.

## What is established

- The generated gimple for the `if` is correct in shape: `_t5 = a; _t6 = mojo_truthy_word(_t5)`.
- `mojo_truthy_word(0)` returns 0 (`runtime/fire_runtime.c`, the `w == 0` arm), and
  `mojo_box_none()` is handled in the box arm. So the truthiness helper is not the defect
  on its own.
- The defaulted argument reaches the body as `_t2 = (int64_t)0; _t1 = __mojo_gen_arg(__c, _t2); a = _t1;`
  (the `#line 1` block of the emitted C). The `None` default is lowered as a raw `0`, and
  the value the body then reads back is evidently not `0`.

## What is NOT established

The mechanism by which `__mojo_gen_arg` (`runtime/fire_coro_gen.c`) turns the raw default
into the value `a` holds is not read yet. The next step below establishes it.

## Next step

1. Read `__mojo_gen_arg` in `runtime/fire_coro_gen.c` and find how a call-site default word
   reaches the body. Check whether a raw `0` default for a parameter whose Python default is
   `None` is being read as the integer 0 or as some other word.
2. Add the repro above as a `test_generator_matches_cpython` case in
   `test_gimple_generator_runner.py` (the `_regression_untyped_and_or_none_word_truth` helper
   next to the dyn-call case is the place).
3. Fix at the defaulting site, so a `None` default is a `None` word for an A3 generator
   parameter, the way the cpp path already does it.
