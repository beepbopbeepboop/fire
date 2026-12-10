# CODEGEN: `none_module_constant_is_the_word_zero` is red on master — `printf("%d", G)` with module constant `G = None` is refused, the test expects the fold

Found 2026-12-09 by worker `bug-mid-formal-eval-eq-mojo-bridge-red-o-2`
while running `formal-run` as coverage for an unrelated (formal walk) change.
NOT that change's: the identical single failure reproduces on a `git archive`
tree of `5f3d58d38` (the walk branch's base) and the refusal reproduces by
running the program directly on a `git archive master` tree (master tip
`60188e976`).

## What was run

    python3 tools/memslot.py --gb 8 --label formal-run -- python3 test_formal_run.py

=> `formal run: PASS=1360 FAIL=1` — the one failure is
`none_module_constant_is_the_word_zero` (test_formal_run.py:21284, added by
`003053a3f` "formal: `None` is the word 0, and the one comparison it cannot
answer is refused", which is on master).

The test's program:

    G = None

    def main(k: Int) -> Int:
        printf("g=%d", G)
        return 0

expects exit 0 and stdout `g=0` (the module-constant `None` folded to the
word 0 at the printf argument).  Observed instead: the build is REFUSED.
Direct reproduction on the master tree (`compile_formal`, arch arm64):

    REFUSED: FormalBuildError the `%d` conversion in printf's format string
    reads a value that is `None`: CPython evaluates that call to `None`,
    `%d` asks for a number, and CPython's own `"%d" % None` raises TypeError.
    This path has no exception to raise and no word for `None` that is a
    number, so the conversion would render whatever the callee's last
    instruction left in the return register — a number nothing in the source
    wrote. Use `%s` to render the `None` as text, or give the callee a
    `return` ...

## What the siblings say (measured, same run)

- `none_module_constant_arithmetics_as_zero` (`return G + 5` -> 5): PASS —
  the module-constant `None` fold EXISTS and works for arithmetic.
- `none_class_default_is_the_word_zero` (struct field default `None`, printed
  with `%d`): PASS — the fold reaches a `%d` printf argument there.
- `refuse_none_compared_as_a_module_constant`: PASS (refusal by name is the
  intended behaviour for COMPARISONS).

So the fold is present and reaches printf arguments in two of three shapes;
the module-constant-through-printf-argument shape is the one refused, by a
message that argues from CPython's `"%d" % None` — which is the `%` operator,
not Mojo's `printf` conversion.

## Expected / the decision needed

One of the two has to give, and which one is a semantics decision, not a
mechanical fix:

1. The refusal is too wide: the fold (`None` -> word 0) should reach the
   printf argument exactly as it reaches the arithmetic and the struct-field
   default, and the test stands.  Then the refusing site is a gap in the
   `003053a3f` fold series.
2. The refusal is correct (a `%d` conversion reading a `None` is the wrong
   answer the backend exists to prevent): then the TEST is wrong and should
   move to the `refuse:` machinery with the intended message, since a wrong
   expectation in `formal-run` is an undeclared red on the registered job.

## Exact next step

1. Bisect the single test between `003053a3f` (test added; presumably green
   with it) and master: the refusal message text to search for is
   "reads a value that is" under `formal/model/` (today it lives around the
   printf/format-conversion analysis; `formal/model/strings.py` is the hub to
   grep).  `git log -S "reads a value that is" -- formal/` and run
   `python3 test_formal_run.py`'s one row at each candidate.
2. At the bisected commit, read the refusal's rationale against the fold's
   own landing commit message and make the decision 1-or-2 above; if 1,
   extend the fold to the printf-argument site for module-level constants
   (the struct-default path is the working template); if 2, convert the test
   row to the `refuse:` expectation with the message.
3. Re-run `python3 tools/memslot.py --gb 8 --label formal-run -- python3
   test_formal_run.py` => `FAIL=0`, and `make check`'s `formal-run` job.

Not claimed by any worker as of this filing (`python3
/Users/mrs/net/chatgpt/claude/mojo-reference/tools/control.py claims` checked
2026-12-09); it is outside `bug:FORMAL_eval_eq_mojo_bridge_red_on_head-part2`
and was filed, not fixed, by the part2 worker per the task rules.