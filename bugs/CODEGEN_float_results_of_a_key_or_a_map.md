# CODEGEN: a float a key function or a `map` lambda returns is read as an integer in three shapes

Found 2026-12-23 beside the keyed sort of a `double` lambda (pinned as
`lambda_double_key` in `test_codegen_float_function_value.py`). The compiled
program against CPython, exit 0 each time:

    def neg(x): return -x * 1.0
    xs = [0.9, 0.1, 0.5]
    sorted(xs, key=neg)                       # [0.9, 0.1, 0.5], not [0.9, 0.5, 0.1]
    ts = [("a", 2.5), ("b", 0.5), ("c", 1.5)]
    sorted(ts, key=lambda t: t[1])            # the input order; min and max alike
    list(map(lambda x: x * 2.0, xs))          # [1, 0, 1], not [1.8, 0.2, 1.0]

- The keys: `_build_sort_keys` in `mojo/backend_gimple/emit_calls.py` appends a
  word that may be a box with its own kind (`mojo_list_append_word`). The word
  of these two carries no such mark, so what is missing is at the call: a named
  function with an unannotated parameter, and a slot read of a tuple.
- `map`: `_build_per_element_list` in the same file appends the result of the
  lambda as an integer.

Each goes with a row in `CASES` of `test_codegen_float_function_value.py`.
