# GIR self-host worklist part 1 part 2: no set-bound name reaches `sorted()` in the typed-except lowering

Split from `GIR_selfhost_worklist-part1` (hard). The `containers/34` crash is `mojo_set_sorted(NULL)`
in the self-hosted binary. The compiled compiler lowers an empty `set()` local to a NULL pointer
(the comment at `mojo/backend_gimple/emit_stmts.py` ~8804 records this), and `sorted()` of that
NULL segfaults. The reference compiler lowers the same source to `mojo_set_new()`, so only the
self-hosted build shows the defect. The part that can be checked without a binary is the SOURCE
shape that makes it possible: a `sorted(...)` call inside the typed-except lowering whose argument
is a name bound to a set in the same function. This part removes every such call and pins the
rule with a test that reads the emitter's own AST.

## Goal

In `mojo/backend_gimple/emit_stmts.py`, the typed-except lowering (`_gen_stmt_TryStmt` and the
helpers it calls in that file) never calls `sorted()` on a name bound to `set(...)`, a set
literal, or a set comprehension. Every such call sorts a list built explicitly (as the
`descendant_list` loop at ~8804 already does).

## Acceptance

- Walking the AST of `mojo/backend_gimple/emit_stmts.py`, no `sorted(<Name>)` call inside a
  function that handles `TryStmt` has a `<Name>` assigned from `set(...)`, `{...}` or a set
  comprehension in that same function.
- Any existing violation is rewritten as an explicit list (`lst = []`, `if x not in lst:
  lst.append(x)`), not as `sorted(list(s))`, so the sort input is never a set.
- The emitted C for a typed `except` with a `SubError(BaseError)` raise is unchanged for a
  program that does not use sets (byte-identical `compile_to_gimple` output before and after on
  `tools/pydiff_corpus/containers/34_list_copy_independent.py`).

## Done when

New test `test_gir_selfhost_worklist_part1_part2.py` (added by this part, at the worktree root).
It parses `mojo/backend_gimple/emit_stmts.py` with the `ast` module, finds every function that
contains a `TryStmt`-handling reference or whose name contains `TryStmt`, and fails if any
`sorted(Name)` call there has a set-bound `Name`. It also asserts that
`compile_to_gimple` of `containers/34_list_copy_independent.py` contains no `mojo_set_sorted(`.
Run:

    python3 tools/memcap.py --limit-gb 8 -- python3 test_gir_selfhost_worklist_part1_part2.py

## Notes

- This may already pass on the current source, because `descendant_list` was already rewritten.
  If it passes before any edit, do not invent a change: say so in the doc's Status, and widen the
  AST walk to every `emit_*.py` file for `sorted(<set-bound Name>)` in a function that touches
  `_exc_`. The widened test then becomes the real guard.
- The empty-set NULL itself is a self-hosted-only defect. Its end-to-end proof is
  `tools/selfhost_probe.py probe <SELFHOST_OUT> tools/pydiff_corpus/containers/34_list_copy_independent.py`,
  which needs a built binary. That is an integrator job and is not part of this part's test.
- Coordinate with `GIR_selfhost_worklist-part1-part1.md`: that part changes what
  `_compute_exc_descendants` returns, so this part's AST walk should run after it lands.
