# CODEGEN: a generator called through a callable parameter with `suffix=None` is "not iterable"

**Status:** open. Found 2026-12-09 while fixing the fsutil case of
`test_gimple_generator_runner.py` (`cpp_fsutil_iter_files_walk_tree_glob_tree`).
Measured on master on 2026-12-09 (before and after the str-box consumers fix
landed: cpp isinstance / endswith / mojo_str): the repro below still fails with
`TypeError: object is not iterable`, exit 1.

## Repro

    def w(root, *, suffix=None):
        for f in [root + "/a.h", root + "/b.c"]:
            if suffix and not f.endswith(suffix):
                continue
            yield f
    def it(root, suffix=None, *, get=w):
        if suffix and not isinstance(suffix, str):
            suffix = tuple(suffix)
        for f in get(root, suffix=suffix):
            yield f
    def main():
        n = 0
        for f in it("r"):
            n += 1
        print(n)
    main()

Run through `test_gimple_generator_runner._build_generator_program`. Expected
CPython output `2`. Compiled: `Unhandled exception: TypeError: object is not
iterable`, exit 1.

With `it("r", ".h")` (a str suffix) the same program prints `1` correctly, so the
trigger is the `None` value travelling as the keyword `suffix=` through
`mojo_dyn_call` into the generator started from a function value.

## Suspected cause (unverified)

The call `get(root, suffix=suffix)` lowers to `mojo_dyn_call(get, [root], {suffix: None-word})`.
The dyn-call result is then iterated with `mojo_iter_word`, which only drains a
generator handle that `_gen_sig_call` noted. A `None` keyword (a `mojo_box_none`
word, not a str box) appears to make the call take a non-generator path, so the
result is not a noted handle. Start at `mojo_dyn_call` / `_gen_sig_call` in
`runtime/fire_runtime.c` and print which branch `get` takes when `suffix` is None.

## Next step

Instrument the generated `prog_gen.cpp` at the `filenames = ...dyn_call` line
(same technique as the str-box diagnosis: rebuild via
`_build_generator_program_from_code` with an `fprintf` inserted) and print the
kind of the returned word and whether `mojo_is_gen_handle`-style noting happened.
Add the repro above as a `test_generator_matches_cpython` case in
`test_gimple_generator_runner.py`.
