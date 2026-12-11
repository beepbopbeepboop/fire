# GIR self-host worklist part 2 part 1 part 2: measure the unknown-arity pair's construction and read sites

Split from `GIR_selfhost_worklist-part2-part1` (hard). The parent names one suspect: the pass-through
pair `out.append((_st, _sv))` at `mojo/backend_gimple/emit_calls.py:13197`, which the spread consumer
reads back at source lines 13359-13360 and subscripts as a WORD (`mojo_word_subscript`), where the
binary raises `object is not subscriptable`. Before a fix can be chosen, the parent's measurement
plan needs two facts recorded: the static shape of that producer and consumer in the emitted C,
and the runtime kind of the word read (the second needs the binary; see Acceptance).

## Goal

Land the static half of the measurement as a test, and record in this doc's Status (below) the
runtime half, measured on the self-hosted binary by the integrator, so that part 3 chooses its fix
from readings and not from a guess.

## Acceptance

- The emitted C for the unknown-arity arm, from `gimple_codegen.compile_to_gimple(<emit_calls.py>,
  do_imports=False)`, is recorded in the test's assertions: the pair is built with
  `mojo_list_new()` and appended with `mojo_list_append_kinded(out, <pair>, 'l', 'l')`; the
  consumer reads element `i` with `mojo_list_get_untyped(arg_pairs, i)` and subscripts the word with
  `mojo_word_subscript`.
- Runtime half (integrator, not this part's test): on the self-hosted binary built with
  `tools/selfhost_probe.py build`, run `probe` on `def add3(a, b, c)` / `args = [1, 2, 3]` /
  `print(add3(*args))` under lldb with a breakpoint on `mojo_word_subscript`, and print the runtime
  kind of the word it raises on. Record the kind, the element index, and whether the word is the
  pair or a list that holds it, in the Status section of this doc.

## Done when

New test `test_gir_selfhost_worklist_part2_part1_part2.py` (added by this part). It runs
`gimple_codegen.compile_to_gimple` on `mojo/backend_gimple/emit_calls.py` with `do_imports=False`
(about 20 s, 0.5 GB) and asserts the three facts in Acceptance hold in the emitted C. It FAILS if
any of them is absent, so a rename of the arm cannot silently make the test vacuous.

    python3 tools/memslot.py --gb 8 --label part2-part1-part2 -- python3 test_gir_selfhost_worklist_part2_part1_part2.py

## Status

- Not yet measured on the binary. The integrator's lldb reading goes here when it lands.
