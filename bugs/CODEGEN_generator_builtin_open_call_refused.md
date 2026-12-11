# CODEGEN: a builtin `open(...)` call in a compiled generator refuses the whole module, and the stub silently empties its sibling generators

Found while working CODEGEN_cpp_callable_default_open_arity (round 4, 2026-12-10).

**Status 2026-12-10 (round 7): the refusal is LANDED and the consumer is
GREEN; only the silent-generator-stub question is still open.**

- A direct builtin `open(...)` in a compiled generator body lowers
  (`cpp_core.py::_cpp_builtin_open_call_ex`; `x = open(...)` registers a word
  local). Quick test `_regression_builtin_open_call_in_generator`
  (test_gimple_generator_runner.py) fails with the arm disabled and passes
  after.
- The consumer and the sibling-generator half are FIXED:
  `MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py` prints PASS, and
  the quick test `_regression_cross_module_iteration_only_param` (same file)
  builds the exact `c_common/strutil.py` shape across two modules and compares
  it with CPython. The cause was the iteration-only `lines` parameter staying
  `MojoList *` because the definer's own module proves a list at its own call
  site; `module_gen._gmh_demote_unproven_iteration_lists` now demotes it to
  the kind-neutral word unless a call site proves BOTH a container and a
  scalar (the mixed-evidence refusal), and retracts the resolved container
  contract so the contract rounds cannot re-promote it. That fix lives in the
  callable-open-default bug's final round (the bug itself is fixed; its doc is
  deleted).

Still OPEN (this is why the doc is kept):

1. `module_gen.py::_gmp_refuse_or_stub_generators` still turns any OTHER
   refused generator in a relaxed-imports module into a weak stub whose call
   path yields nothing, silently emptying a compilable sibling. Decide and
   fix: refuse the module (interpreter fallback) or keep the sibling's real
   body. The `open(...)` trigger that found it is gone, so this now needs a
   reproducer with some other refused generator in a module that also defines
   a compilable sibling; none is on file.

The Expected-fix/Next-step sections below describe the original plan. Step 2
of Next step (the `open(...)` lowering) is done, and step 4 (the consumer) is
proven.

## Repro (measured)

`.tmp/rt/ca` is a copy of `Tools/c-analyzer/c_common`. Its `strutil.py` contains:

    def parse_entries(entries, *, ignoresep=None):
        for entry in entries:
            ...
            if item.startswith('+'):
                ...
                infile = open(filename)       # builtin open, inside a generator
                ...
                for line in _iter_significant_lines(lines):
                    yield line, filename
            ...

and `_iter_significant_lines` is a second generator in the same module:

    def _iter_significant_lines(lines):
        for line in lines:
            line = line.partition('#')[0]
            if not line.strip():
                continue
            yield line

`_check_s.py`:

    from c_common import strutil
    def main():
        for line in strutil._iter_significant_lines(open('data.tsv', newline='')):
            print(repr(line))
    main()

`MOJO_CORO=cpp python3 fire.py build -o _check_s _check_s.py`

- Observed: build exits 0, the binary prints NOTHING and exits 0. Its
  `c_common.tables.read_table` consumer then raises `ValueError: bad header ''`.
- Build log (`fire.py build`): `cannot compile module: function(s) parse_entries
  (generator function(s), ...)` and `Unsupported shape(s): parse_entries: a call
  to unresolved callee 'open(...)' is not supported in a compiled generator/coroutine
  body`.
- Expected: `'a\tb\n'`, `'1\t2\n'`, `'3\t4\n'` (CPython's output).
- Control: the same file with `parse_entries` deleted builds and prints the three
  lines correctly (measured, `.tmp/rt/ca/c_common/strutil.py` bisect).

## Where it comes from

1. `mojo/backend_gimple/cpp_core.py`, the final refusal in `_cpp_call_expr`'s
   unresolved-callee path (~L7160): a call whose callee is the builtin `open` and
   which is not the `with open(...) as f` manager form (that one is lowered in
   `_cpp_with_stmt`, ~L12104 via `mojo_open_file_ex`) is refused.
2. `mojo/backend_gimple/module_gen.py::_gmp_refuse_or_stub_generators`: an
   unsupported generator in a module compiled with `relaxed_imports` is replaced
   by a WEAK stub `int64_t <sym>(...) { mojo_print("...unavailable in compiled
   mode..."); return 0; }`. Measured: the stub's message never appears, so the
   caller reaching `_iter_significant_lines` does not reach the stub; the
   generator-handle path yields an empty iteration and the program exits 0.
   That is a silent miscompile: a sibling generator that CAN compile is emptied.

## Expected fix

- Lower a direct builtin `open(path[, mode[, newline]])` call in a generator
  body to the same runtime entry the `with` form and the `_open` callable use
  (`mojo_open_file_ex`, positional/keyword binding as `mojo_open_vf` does). Do
  not special-case `open` by name in the caller; route it through the existing
  callable-word table (`_BUILTIN_DEFAULT_WORDS` in `cpp_async.py`) or one shared
  lowering.
- Separately, a generator stub must not make a COMPILABLE sibling yield nothing.
  Either refuse the module (so `fire build` falls back to the interpreter) or
  keep the sibling's real definition. Decide which; the current behaviour is the
  silent one.

## Next step

1. Reproduce with `_check_s.py` above (copy the c_common dir, or write the two
   functions into one file).
2. Add the `open(...)` direct-call lowering in `cpp_core.py::_cpp_call_expr`
   beside the `_PENDING_RAISERS` / `_BUILTIN_DEFAULT_WORDS` arms.
3. Re-run the stub check: the program in step 1 must print the three lines.
4. Done, and the consumer test `MOJO_CORO=cpp python3
   test_gimple_tables_consumer_link.py` -> PASS is its proof; the consumer
   also needed `with infile:` on a file word, `.read().splitlines()`,
   `try/except FileNotFoundError` and `logger.debug(f'')` inside a generator,
   each checked the same way. The remaining work is item 1 of the Status
   above (the stub's silent sibling), not this repro.
