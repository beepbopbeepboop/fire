# CODEGEN: `min(d)` / `max(d)` over a dict are wrong (max answers the min) and SIGSEGV on negative integer keys

Status: open, measured 2026-12-08 while checking the consumers of the new
dict-loop key object. PRE-EXISTING: every line below reproduces on the code
before that round (measured by applying the round's `mojo/` diff in reverse).

Measured (`tools/pydiff.py`, one program each):

    d = {1: 10, 2: 20}
    print(min(d))          # CPython 1   compiled 1     (right by luck: the min)
    print(max(d))          # CPython 2   compiled 1     WRONG — max answers the min

    squares = {1: 1, 2: 4, 3: 9}
    print(max(squares))    # CPython 3   compiled 1     WRONG

    squares = {-2: 4, -1: 1, 0: 0, 1: 1, 2: 4, 3: 9}
    print(min(squares))    # CPython -2  compiled: SIGSEGV (exit 139)
    print(max(squares))    # CPython 3   compiled: SIGSEGV (exit 139)

What works, and is the shape to reuse: `min(d.keys())` / `max(d.keys())`
(CPython-correct), `min`/`max` of a dict with STRING keys (e.g.
`min({"a": 1, "b": 2})` is `a`), and `max({1: 10, 2: 20}.keys())`. `min(d)`
itself is fine for the small positive-key dict, so the fault is in the
`min(<dict>)` lowering's key extraction, not in the keys view.

Next step:
1. Find the `min`/`max` dict arm: `emit_calls._lower_builtin_min` /
   `_lower_builtin_max` (the same dispatch `sum`/`any` use). It most likely
   materialises the dict with `mojo_dict_items`/`mojo_dict_values` or reads
   values where Python reads KEYS, and/or sorts the raw words without the
   kinded accessor.
2. Make `min(d)`/`max(d)` iterate `d.keys()` through the same key-domain
   table the round added (`emit_infra.dict_loop_key_domain` +
   `lower_dict_keys_view`), i.e. the int domain compares integers, the str
   domain compares text, and `mixed` compares through the kinds-aware reads
   — never the raw words. That is also what makes negative keys work.
3. Regression case: `test_gimple_matches_cpython` in `test_gimple_runner.py`
   with the four programs above (positive int dict, str dict, negative int
   dict, plus `min(d.keys())` as the control).
