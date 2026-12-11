SPLIT: part1 (reference oracle for the list-variable spread, pinned by test_gir_selfhost_worklist_part2_part1_part1.py, landed), GIR_selfhost_worklist-part2-part1-part2, GIR_selfhost_worklist-part2-part1-part3

# GIR self-host worklist part 2 part 1: the unknown-arity `*args` pair in `lower_call_args`

Split from `GIR_selfhost_worklist-part2` (hard). `funcs/28` crashes the self-hosted compiler with
`object is not subscriptable`, and the worklist names the one-pair path of `lower_call_args` as the
next suspect. That path has three SPREAD arms — tuple-slots, list/tuple-literal, and unknown-arity
— plus a pointer-deref arm (`f(*p)` for a Mojo pointer, `emit_calls.py:13157-13161`) that
`funcs/28` does not use, and the `**` family (part 4). This part takes the arm the worklist names:
a single `*x` whose arity is not statically known (a list/tuple variable), the arm that appends
the pass-through pair `out.append((_st, _sv))` at
`mojo/backend_gimple/emit_calls.py:13197`.

The other arms are separate parts and must not be touched here:
`GIR_selfhost_worklist-part2-part2.md` (list-LITERAL spreads, `emit_calls.py:13184-13193`),
`GIR_selfhost_worklist-part2-part3.md` (tuple-slot spreads, `emit_calls.py:13168-13175`) and
`GIR_selfhost_worklist-part2-part4.md` (the `**dict` binder, `emit_calls.py:331`).

## Goal

Make `add3(*args)` with `args` a list variable of unknown arity compile and run under the
self-hosted compiler with CPython's stdout and exit code, by fixing (or clearing) the pair that
`lower_call_args` builds at `emit_calls.py:13197` and that the spread consumer
`_expand_sole_spread_into_fixed_slots` reads back.

## Measured (2026-12-10, this worktree)

- The reference path is already correct and is the oracle:
  `python3 fire.py run tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` exits 0 and its
  output is `diff`-clean against `python3` on the same file. The single-shape probe
  (`args = [1, 2, 3]; print(add3(*args))`) is also `SAME` under `fire.py run`.
- The emitted C for the arm, from one module compile
  (`gimple_codegen.compile_to_gimple(src, do_imports=False)` on
  `mojo/backend_gimple/emit_calls.py`; 0.5 GB peak, 20 s, 487,384 lines — cheap enough to repeat):
  the pair is a `mojo_list_new()` tuple with kinds `"pi"`, appended to `out` with
  `mojo_list_append_kinded(out, <pair>, 'l', 'l')`; the consumer then reads element `i` with
  `mojo_list_get_untyped(arg_pairs, i)` and subscripts that WORD
  (`mojo_word_subscript(word, 0)` / `(word, 1)`, source lines 13359-13360).
- `mojo_word_subscript` (`runtime/fire_runtime.c:13857`) raises exactly
  `object is not subscriptable` for a word that is not a box of a subscriptable kind, a lazy
  range, a registered list/bytes, a registered dict read with a str key, or a str. So the
  worklist's message names a word that reached a `mojo_word_subscript` read and was none of those;
  in the spread path the only such reads are the pair reads at source lines 13359-13360 (part 4
  owns the `_kwp[0]` read at 13353).
- There is no self-hosted binary in this worktree and none in `SELFHOST_OUT`; building one is
  ~15 min / ~10 GB (`tools/selfhost_probe.py`), which is an integrator job for a light worker.
- The earlier `_kwp is not None` failure of the same class is already fixed (commit fca35dff2,
  `_has_kwp`); this part is the remaining pass-through pair only.

## Acceptance

- The arm's program and `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` are OK under the
  self-hosted binary (probe verdict OK, exit 0, CPython's output), once parts 2, 3 and 4 cover
  their arms too.
- The doc records which value was being subscripted and why it was not a live pair — measured on
  the binary (a print of the pair word's runtime kind at the read, or an lldb breakpoint on
  `mojo_word_subscript`), not guessed.
- Reference behaviour is unchanged: `fire.py run` on the arm's program and on `funcs/28` still
  prints CPython's output.

## Done when

New test `test_gir_selfhost_worklist_part2_part1.py` (added by this part). It writes the arm's
program (`def add3(a, b, c)`, `args = [1, 2, 3]`, `print(add3(*args))`) into a scratch directory,
asserts `python3 fire.py run` on it equals `python3` on it, and then runs
`tools/selfhost_probe.py probe <SELFHOST_OUT> <program>` and asserts the verdict is OK. It FAILS
(does not skip) when `SELFHOST_OUT` is unset, so an unbuilt binary cannot read as a pass.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1.py

The self-hosted half costs seconds per run; the one ~15-minute build behind `SELFHOST_OUT` is the
integrator's, exactly as for `test_selfhost.py`.

## Notes

- Measure before changing anything: reproduce the arm on the binary, then print the pair word and
  its kind at the consumer's read. The fix belongs where the pair is built or read, in
  `lower_call_args`/its consumer — not a `funcs/28` special case.
- `arg_pairs` is a `MojoList *` of pairs; a pair is `(ctype, value)`. If the word at element `i` is
  not the pair, find who wrote that slot: this arm (13197), the slots/literal arms (parts 2/3), the
  pointer-deref arm (13159-13161, unused by `funcs/28`) or the `**` branch (part 4).
- Do not add a second pair representation beside the existing one; if a typed carry is needed,
  reuse `_tuple_elem_value`'s accessor choice rather than inventing a parallel reader.
