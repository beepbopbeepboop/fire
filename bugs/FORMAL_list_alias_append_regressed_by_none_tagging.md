# FORMAL: a list grown through a second name refuses list.append() again (regressed on master)

Found 2026-12-25 while assessing the finished branch
`work/fix-proof-bug-land-formal-a-structs-method-is-not-6`. Its code fix (671708bcb)
was ADAPTed onto master in e2d1493f5, which passed the named test at that commit. Master
since then fails it.

## What I ran

    python3 test_formal_structs_asked.py list_alias_object

The case (`test_formal_structs_asked.py`, `"list_alias_object"`):

    class R: ... (__bool__ returns self.n > 3)
    def f():
        xs = [1]
        ys = xs
        ys.append(R(1))
        return [1 if x else 0 for x in xs]
    print(f())

Bisect, between e2d1493f5 (good, PASS=2 FAIL=0) and da8798df0 (bad, PASS=0 FAIL=2), run in a
detached worktree with `git bisect run`:

    50f326f13 FORMAL: a conditional None keeps a stored zero distinct   <- first bad commit

## What I saw

    FAIL  list_alias_object [arm64]: did not build: error: list.append() is not lowered on the
    formal arm64 path: a list blob lives in the frame, so the room an append needs has to be known
    when the list is built. This one is not (the receiver is not a list literal this function
    appends to, or it is also bound to something that is not a list)
    (same on x86_64)
    formal structs asked: PASS=0 FAIL=2

## What I expected

PASS=2 FAIL=0, output `[1, 0]`, as at e2d1493f5.

## Why this is a real regression, not a stale test

Commit 50f326f13 changed `formal/true_division.py` (`rep`/`_tagged_none`, a new
`foreign_none` flag, `_has_none_compare`, `_converts`) and `formal/number_rewrite.py` (`is`/`is not`
lowering) so that a name holding `int | None` gets a TAGGED word. The list-alias path in
`formal/paths.py` (`check_list` over `scope.aliases(name)`, shared kind refs) and
`formal/model/values.py` (`blob_nodes_bound_to`) now sees the aliased receiver as bound to
something that is not a list, and refuses. The regression is in the 50f326f13 change, not in the
alias code.

## Next step

1. Print what the unit assigns to `xs` and `ys` after the 50f326f13 change (the type set that
   `rep()`/`_tagged_none()` see for each name in `f`), and confirm which of them is not
   `list`. Compare with the same program at e2d1493f5.
2. Decide the correct fix: the list-alias group should not be classed as `int | None` by a
   None-comparison that is not on the list. Most likely `_has_none_compare` or `_tagged_none` is
   reading the `[1 if x else 0 for x in xs]` comprehension, or the list's element type, as a
   `None` operand. Fix there, keeping 50f326f13's `stored_zero_is_none` behaviour.
3. Verify: `python3 test_formal_structs_asked.py list_alias_object` -> PASS=2 FAIL=0, plus
   `python3 test_formal_word_said.py stored_zero_is_none` and
   `python3 test_formal_printed_kinds.py` (both must stay green).

Note: `formal/true_division.py` and `formal/number_rewrite.py` are in the area claimed by the
"a word does not say what it is" lane (`bugs/FORMAL_a_word_does_not_say_what_it_is-part14`), so
this is filed rather than fixed from the LAND-6 worker.

Related: `bugs/hard/FORMAL_a_structs_method_is_not_asked.md` (the parent bug whose part 9 this
test covers), `bugs/FORMAL_module_list_aliased_append_refused.md` (the module-scope alias, still open).
