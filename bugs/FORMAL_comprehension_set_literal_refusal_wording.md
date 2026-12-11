# formal-run: set-literal comprehension element refusal has drifted wording

## Symptom, measured 2026-12-11 on master (3b96e012d)

    python3 test_formal_run.py a_comprehension_element_that_is_a_set_literal_is_per_iteration
    FAIL  a_comprehension_element_that_is_a_set_literal_is_per_iteration:
      --backend=arm64 refused, but not with the expected words 'needs runtime dedup':
      that is not a literal may be a computed (non-interned) string, and a float's
      `==` is not bit equality (-0.0, nan). The word kind seen here is None; this
      path refuses it rather than answering wrongly.

Reproduced on a clean `git worktree` of master, so it is not caused by any branch.
It is NOT one of the nine reds in the formal-run queue; it appeared after them.

## What is expected

`test_formal_run.py` (the `a_comprehension_element_that_is_a_set_literal_is_per_iteration`
row, near line 19159) expects `refuse:needs runtime dedup`: a set literal whose
members are not all constants is refused, not lowered to a list blob.

## What is wrong

The arm64 build still REFUSES the program, which is the safe outcome. Only the
wording differs: the refusal now says `that is not a literal may be a computed
(non-interned) string, ...` and the word kind is `None`. So the test's needle is
stale, or the refusal lost the set-literal sentence it used to carry. Nothing in
the refusal is wrong-but-exit-0.

## Next step

1. Find the emitter that produces `that is not a literal may be a computed
   (non-interned) string` (`grep -rn "non-interned" formal/`) and decide which
   refusal fires for a set-literal element: the dedup one or the string/float one.
2. If the set-literal refusal lost its `needs runtime dedup` sentence, restore it
   at its source. If the new sentence is the right one, change the row's needle to
   the sentence the refusal actually carries, and say why in the row's comment.
3. Quick test: `python3 test_formal_run.py a_comprehension_element_that_is_a_set_literal_is_per_iteration`
   must pass, and the whole `test_formal_run.py` must show FAIL=0.
