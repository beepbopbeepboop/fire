# GIR self-host worklist part 2 part 2 part 1: `print(*[1, 2, 3])` lowers to a list repr

Split from `GIR_selfhost_worklist-part2-part2` (hard). Its print-builtin shape is the one place
where the compiled path's OUTPUT is wrong on the reference side, not just unverified on the binary.

## Goal

`print(*[1, 2, 3])` prints `1 2 3` (CPython's output) through the compiled path, not `[1, 2, 3]`.

## Acceptance

- The `fire.py --dump-full` of `def main(): print(*[1, 2, 3])` emits no `mojo_repr_list_ints` call.
  The starred list literal becomes separate element prints, joined by a space, as CPython does.
- `python3 fire.py run` on the same file still prints `1 2 3`, exit 0 (reference unchanged).

## Done when

Test `test_gir_selfhost_worklist_part2_part2_part1.py` (added by this part, in the tree). It dumps
the one-line program with `fire.py --dump-full` (a few seconds, no binary) and FAILS if the emitted
C contains `mojo_repr_list_ints`.

    python3 test_gir_selfhost_worklist_part2_part2_part1.py

Exit 0 means the lowering has no list repr. It fails now.

## Status (2026-12-12): found by the replan round; test added; fix not started

Measured (this worktree, reference codegen, no binary):

- `fire.py run` on the shape prints `1 2 3`, exit 0. CPython prints `1 2 3`.
- `fire.py --dump-full` on the same file emits, in `main`:
  `_t1` is a MojoList; three `mojo_list_append_int` calls append `1`, `2`, `3`; then
  `mojo_list_set_kinds (_t1, _slit_10000)` with `_slit_10000 = "iii"`; then
  `_t6 = mojo_repr_list_ints (_t1); mojo_print (_t6); free (_t6);`; then
  `mojo_print (_slit_10001)` with `_slit_10001 = "\n"`.
  So the starred literal is packed into ONE list argument, and the print builtin prints that list's
  repr. `mojo_repr_list_ints` (`runtime/fire_runtime.c:15752`) renders a list as `[1, 2, 3]`.
- Consequence: the compiled path prints `[1, 2, 3]` where CPython prints `1 2 3`. The dump is the
  same codegen the self-hosted binary runs (the binary compiles `emit_calls.py` with itself), so the
  binary inherits this lowering.

Not yet measured: the RUN output of the compiled program. A `fire.py build` of this file under
`tools/memslot.py --gb 8` was started, queued behind other lanes' reservations, and then stopped by
its owner after it ran past 90 s without finishing. So `[1, 2, 3]` is what the runtime's repr
produces from the dump, not an observed program output. The fixing round must confirm the run output
before and after the change. The dump check in the Done-when test is enough to fix the lowering.

Next step for the fixing round:

1. Find the print-builtin lowering that takes a single starred `ListExpr` argument. It is the
   `print` arm reached from `_lower_named_call` / the builtin table, which packs the spread into one
   list (see `_expand_sole_spread_into_fixed_slots`, `emit_calls.py:13283`, and the list-literal arm,
   `emit_calls.py:13184-13200`). Read it first; do not assume which function it is.
2. Make a starred argument to `print` expand to one print per element, with `sep=" "` semantics
   and the trailing newline, matching the reference interpreter (`myinterpreter.py` print path is
   the oracle: `python3 fire.py run` already prints `1 2 3`).
3. Re-run `python3 test_gir_selfhost_worklist_part2_part2_part1.py` (must exit 0) and
   `python3 test_gir_selfhost_worklist_part2_part2.py`'s reference half (the `fire.py run` vs CPython
   comparison, which passes now and must keep passing).
4. Byte-compare the dump before and after for an unrelated program if the change touches shared
   lowering; only the `print(*[...])` shape should differ.

Related: `GIR_selfhost_worklist-part2-part2-part2.md` covers the `add3(*[...])` shapes (correct on
the reference, binary unmeasured). This doc is only the print builtin.
