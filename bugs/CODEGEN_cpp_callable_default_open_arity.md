# CODEGEN: a callable `open` default is called with the wrong C arity (`mode ''`)

**Status 2026-12-10: PARTIAL — the `mode ''` OSError is fixed (commit
`e893f2c1f`); the c-analyzer consumer arm is still red with a different cause.**

Landed in `e893f2c1f`:
- `open` as a callable VALUE is now a variadic callable, `mojo_open_vf`,
  registered as the data word `mojo_open_w` (the same shape as csv.reader's
  `mojo_csv_reader_vf` / `mojo_csv_reader_w`). `mojo_fnptr_call_N` and
  `mojo_dyn_call` reach it with the arguments the call site wrote, and
  `mojo_open_vf` binds `mode` / `newline` by open()'s Python signature. The
  three-argument `mojo_open_default` is gone.
- `cpp_async.py`'s `_RUNTIME_CALLABLE_WORDS` now aliases
  `calls_shared._RUNTIME_CALLABLE_VALUES` (it was a verbatim copy).
- Regression: `test_gimple_generator_runner.py::_regression_callable_open_default_arity`
  (cpp-pinned; `opener(a)`, `opener(a, 'r')`, `opener(a, newline='')`).
  FAILS on pristine HEAD (compiled stdout empty, CPython `4 4 4`), PASSES now.
  `_regression_with_tabled_open_in_generator` and
  `_regression_read_table_callable_reader` still pass.

Still open (re-measured 2026-12-10 after the fix):
- `MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py` →
  `ValueError: bad header ''` raised from the consumer's `read_table`. The
  `open` call now SUCCEEDS (no OSError), so the mode defect is no longer what
  reaches this line. The header read sees an empty stream. Not yet root-caused.
  Suspects, in the order to check them: (1) `with _open(infile, newline='') as
  infile:` followed by `yield from read_table(infile, ...)` inside a generator
  with a `return` in the `with` body, where the file object is the `with`
  alias and the recursive generator reads from a closed or already-drained
  handle; (2) `strutil._iter_significant_lines(infile)` iterating a file
  object that came through the callable-value path (`_open` default) rather
  than a direct `open()`. Next step: a one-file repro of `read_table`'s exact
  shape (string path, `_open=open` default, `yield from` recursion, `with`
  alias) under `coro.pinned('cpp')`, compared against CPython; then the
  narrowest fix for whichever suspect it shows.
- `_get_reader=csv.reader` (the adjacent callable default) was NOT separately
  checked this round; it is already a variadic callable, so it is expected to
  take the same route.

## Symptom

With the C++ coroutine backend, a generator that takes `open` as a callable
default and calls it fails at run time:

    def g(a, *, opener=open):
        fh = opener(a)
        data = fh.read()
        yield data

    def main():
        f = g
        for v in f('/tmp/nd5data.txt'):
            print(len(v))

CPython prints `4` (the file's length). The compiled binary raises

    OSError: [Errno 2] cannot open '/tmp/nd5data.txt' (mode '')
      # mojo_open_default -> mojo_open_file_ex

The same defect makes the real c-analyzer consumer fail:

    MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py
    -> ValueError: bad header ''

`c_common/tables.py::read_table` calls `self._open(infile, newline='')`; with
`_open=open` as its default, the second argument (`newline`) lands in the
runtime wrapper's `mode` slot, so the file is opened with mode `''`.

## Why

`open` as a callable default is registered as one word, `mojo_open_default`
(`cpp_async.py`'s `_BUILTIN_DEFAULT_WORDS`), whose C signature is the full
three-argument form:

    int64_t mojo_open_default(int64_t path, int64_t mode, int64_t newline);
    /* runtime/fire_runtime.c */

The direct `open(...)` lowering pads the Python defaults before that call
(`cpp_core.py`, the `mojo_open_file_ex(path, mode, newline)` assignment at
~11759). A call through a **function value** (`opener(a)`, `_open(infile,
newline='')`) does not: it dispatches by the call's own positional count
through `mojo_fnptr_call_N`, and the wrapper's remaining parameters are
whatever registers hold. So `mode` is the caller's `newline` value (`''`) or
garbage, never Python's `'r'`.

This is the callable-default arm of the ABI problem `mojo_fnptr_call_N`
already has for any builtin whose Python signature is shorter than its C
helper's (the same shape, one argument over).

## Next step (exact)

1. **Where.** The call that fails is lowered as a call to a function VALUE,
   so the padding must happen at the call site, not in `mojo_open_default`:
   find the `open`-default call path beside the direct lowering
   (`cpp_core.py`'s `_BUILTIN_DEFAULT_WORDS['open']` registration and the
   `mojo_fnptr_call_N` dispatch) and bind the call's arguments to `open`'s
   PYTHON signature (`file`, `mode='r'`, `newline=None`) before dispatching,
   exactly as the direct lowering already does with `mojo_open_file_ex`.
   A narrower alternative is a one-word thunk with the Python arity that
   fills the omitted slots itself; either way the direct and callable-value
   paths must share ONE argument-binding rule, not two.
2. **Test.** `test_gimple_generator_runner.py`, cpp-pinned
   (`with coro.pinned('cpp')`): the `opener=open` program above, build+RUN,
   stdout must be CPython's (the file's length); it fails today with the
   `mode ''` OSError. Also turn on the cpp arm of
   `test_gimple_tables_consumer_link.py` (it currently passes only on the
   default A3 backend; `MOJO_CORO=cpp` fails at `bad header ''`).
3. **Adjacent, same family, not this doc:** `_get_reader=csv.reader` as a
   callable default (`_RUNTIME_CALLABLE_WORDS`) has the same arity question;
   check it with the same test rather than inventing a second mechanism.

## Re-measure

    MOJO_CORO=cpp python3 fire.py build -o /tmp/nd5.bin /tmp/nd5.py
    /tmp/nd5.bin            # OSError ... (mode '')  ->  should print 4

    MOJO_CORO=cpp python3 test_gimple_tables_consumer_link.py
    # ValueError: bad header ''  ->  PASS
