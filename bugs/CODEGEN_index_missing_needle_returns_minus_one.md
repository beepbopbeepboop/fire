# CODEGEN: `list.index` / `str.index` on a MISSING needle answer -1 where CPython raises ValueError

Status: open. Found 2026-12-08 while fixing `CODEGEN_list_count_index_float_needle`
(fixed: `mojo_list_count_double` / `mojo_list_index_double`); the float-needle work
needed a missing-needle test case and the CPython reference would not run, which is
how this surfaced.

## What was run

    def main() -> Int:
        var m = [1, 2, 3]
        print(m.index(9))
        return 0

- CPython: raises `ValueError: list.index(x): x not in list` (exit 1).
- Compiled (`compile_to_gimple` -> `gcc -fgimple` -> run): prints `-1`, exit 0.
- `python3 fire.py run` on the same text (the interpreter): raises the ValueError,
  like CPython. So the two engines in this tree disagree — an interp-oracle class
  divergence (`test_interp_oracle.py` would catch it if any corpus program called
  `index` on a miss; none does yet).

Same for strings:

    var s = "abc"
    print(s.index("z"))

- CPython: raises `ValueError: substring not found`.
- Compiled: prints `-1`, exit 0.

## Mechanism (measured)

- list: the `method == 'index'` arm in `mojo/backend_gimple/emit_methods.py`
  (~line 8500, the arm that now routes float needles to `mojo_list_index_double`)
  returns the helper's result verbatim. Every index helper returns -1 on a miss
  (`mojo_list_index_int` / `_str` / `_double` / `_none` / `_value` in
  `runtime/fire_runtime.c`) and nothing at the call site turns the -1 into a
  raise. Contrast the two families that already get this right: `remove` raises
  (`mojo_raise_value_error("list.remove(x): x not in list")`), and the bytes
  arm splits `find` (answers -1) from `index` (raises) on purpose — see the
  comment above `mojo_bytes_index_int`'s dispatch in the same file ("find/rfind
  answer -1 when absent; index/rindex RAISE").
- str: the dispatch table maps BOTH names to the find helper —
  `{'find': 'mojo_str_find', 'index': 'mojo_str_find'}[method]`
  (`mojo/backend_gimple/emit_methods.py` ~line 9380) — so `index` literally IS
  `find` in the compiled path.

## Next step

1. list: make the `index` arm raise on a miss. Either a checked runtime helper
   (`mojo_list_index_checked`, raising
   `mojo_raise_value_error("list.index(x): x not in list")` — CPython's exact
   message) used by all five needle domains, or a -1 test at the call site that
   branches to a raise. `find` does not exist on lists, so there is no -1
   consumer to preserve: no valid program can observe the -1 (CPython raises),
   so nothing correct depends on the current answer.
2. str: give `index` its own helper (or call-site check) raising
   `"substring not found"`; `find` must KEEP answering -1.
3. Check the sibling families while there: bytes already splits find/index
   correctly; tuple `index` is unmeasured here.
4. Quick test: a program whose missing-index call is wrapped in
   `try`/`except ValueError` (the compiler has try/raise support — see
   `CODEGEN_boxed_mut_local_try_raise_add_words_typeerror`), diffed against
   CPython on the same text; plus an `test_interp_oracle.py` case, since the
   interpreter already answers correctly and this is exactly an
   engine-divergence bug.