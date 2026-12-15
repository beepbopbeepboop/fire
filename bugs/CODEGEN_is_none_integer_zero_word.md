# CODEGEN: `x is None` on an integer element 0 answers yes (plain word compare)

## Symptom

A comprehension over an integer list, with a `None` test on its target, answers yes for the
element `0`:

```python
def probes():
    print("nodict-none:", [1 for n in [0, 7] if n is None])
```

- CPython prints `[]` (neither element is None).
- The compiled path prints `[1]`.

No dict is involved; the program has no dict reads at all.

## Measured (2026-12-13, this worktree)

Lowered with `gimple_codegen.compile_to_gimple_with_cpp` (compile only, peak 0.0 GB):

```c
_t60 = mojo_list_get_int (_t53, _t58);
_shadow1_n = (int64_t) _t60;
_t61 = mojo_box_none ();
_t62 = mojo_box_word (_t61);
_t63 = _shadow1_n == _t62;     /* int64 element vs the None word (0) */
```

The element is an `int64_t`, the None word is `0`, so the integer `0` compares equal to None.
The `is None` consumer picks the plain word compare for a name whose type is a plain int, and
that compare is wrong for the value `0`.

## Expected

An `int64_t` element is never None; `x is None` for it must be false for every value, including
`0`. The runtime already answers None by kind (`mojo_word_is_none`, used by the dict-read
consumers), which is correct for a plain element word.

## Not the cause of

- The dict-read record. The same `[1]` appears with no dict in the program. A comprehension
  target shadowing a dict-read name (`n = d["n"]` then `[1 for n in [5, 7] if n is None]`)
  already prints `[]` on the unchanged compiler, so no stale record leaks into the comprehension
  body in the measured shapes (2026-12-13; the `[0, 7]` case differs only by this bug).

## Next step

1. Find the `is None` lowering for a comprehension/loop target whose type is a plain integer
   (`_shadow*_n == mojo_box_word(mojo_box_none())` above). Its consumer is in the
   `is None` / `== None` arm of the comparison lowering (`_lbt_boxed_none_compare` and its
   plain-word sibling), which compares the word directly when the operand is not marked boxed.
2. For an operand whose C type is `int64_t` (not a boxed or maybe-none word), `is None` should
   lower to a constant false; for a word of unknown kind it should use `mojo_word_is_none`.
3. Pin it with a no-dict case next to `test_dict_read_source_propagation.py` (expected output =
   the CPython lines above), so it fails before the change: `[1 for n in [0, 7] if n is None]`
   prints `[]`.
