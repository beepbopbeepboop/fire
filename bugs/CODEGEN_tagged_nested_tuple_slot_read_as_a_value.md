# CODEGEN: a generator's nested-tuple slot read as a value prints the flat tag list (and destructuring it fails)

**Status:** open, not started. Found 2026-12-09 while fixing the sibling
loop-target retype in `_emit_generator_tuple_unpack` (the c-analyzer
consumer-path round's loop-target finish). It is NOT a regression from that
change: it reproduces on the unmodified tree, without any reused loop
target, and its two symptoms are both pre-existing. Re-verified still-open
2026-12-09 against master at the ADAPT landing of the c-analyzer
remaining-plan branch: the print repro outputs the flat tag list
(`[0, 1, 0, 2] f1` where CPython prints `(1, 2) f1`) and the destructuring
repro exits 1 with no output, exactly as described.

## Symptom

A tuple-yielding generator whose slot is itself a tuple is boxed by the A3
path as a TAGGED flat list — `[tag0, word0, tag1, word1, ...]`
(`runtime/fire_coro_gen.c`'s `tuple_box_tagged` and the `MOJO_TAG_*`
constants in `runtime/fire_coro.h`). The consumer side
(`_emit_generator_tuple_unpack`'s nested-slot arm, `emit_loops.py`) binds
the slot to that tagged list and records the name in
`_tagged_gen_tuple_locals`, so `a, b = <name>` is supposed to read it
through `mojo_tagged_*`.

Two things that should work do not:

1. **Printing the value** (or any other ordinary use of it as a Python
   tuple) prints the RAW TAG LIST, not the tuple:

       def gen():
           yield ((1, 2), 'f1')

       def main():
           for row, fname in gen():
               print(row, fname)
       main()

   CPython: `(1, 2) f1`
   compiled: `[None, 1, None, 2] f1` (exit 0, no diagnostic). The same
   program with an earlier `for row in ...:` binding the name prints
   `[0, 1, 0, 2] f1` — the tag word 0 prints as an int or as None depending
   on the list's recorded kind byte.

2. **Destructuring the tagged slot inside the loop body** exits 1 with no
   output (an exception inside the compiled program):

       def main():
           for row, fname in gen():
               a, b = row
               print(a, b)
       main()

   CPython: `1 2`. This is the same shape as the standing-failing
   `scan_opcodes_nested_tuple_slot` case of `test_gimple_generator_runner.py`
   (that test destructures `args` and dies the same way). The suite's red
   state is ledgered in `bugs/SUITE_gimple_generator_runner_4_failing.md`
   (case 2) and the hard contextlib compile-fail doc's verification note;
   THIS doc owns the root-cause work for the shape — whoever fixes
   `scan_opcodes_nested_tuple_slot` should start here, not re-diagnose it.

## Why it matters

A consumer cannot use the nested tuple for anything but its destructuring
form, and even that form currently raises. The c-analyzer consumer program
is not affected (its `parse_table` nested tuples come through the cpp path
and are ordinary `MojoList *` tuples), which is why the pinned consumer test
stays green while this shape is broken.

## Root cause / next step

The nested slot's runtime representation is a private tagged pair-list, and
nothing gives it a Python-value view:

* `print(row)` lowers through `_mojo_repr_list` (`runtime/fire_runtime.c`,
  the emitted repr for a `MojoList *`), which walks the pair list as
  elements — it does not know the tagged layout. A repr for a tagged list
  (walk `2*i`/`2*i+1`, dispatch on `MOJO_TAG_*`, print a tuple) is missing.
* the destructuring path (`emit_stmts.py`'s tuple-target branch reading
  `_tagged_gen_tuple_locals` / `_tagged_dyn_src`) is supposed to handle it
  and does not; find the exception it raises with a debug build of the
  failing program.

The cleanest shape is probably to stop exposing the tagged pair-list as the
slot's value: bind the tagged list to an internal name and give the loop
target a real `MojoList *` tuple (converted once at the unpack site), so
every existing consumer of a tuple value works unchanged. That is a
design decision for the generator-tuple owner, not a local fix.

## Quick test

`test_gimple_generator_runner.py`'s `scan_opcodes_nested_tuple_slot` already
fails on this (destructuring half). Add the print half next to it:

    python3 test_gimple_generator_runner.py  # the case prints PASS only
                                             # once the value view exists

wrapped in `python3 tools/memslot.py --gb 8 --label x --`.
