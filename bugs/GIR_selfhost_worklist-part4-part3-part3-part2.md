# GIR self-host worklist part 4 part 3 part 3, part 2: pin the per-shape kind-row expectations the self-host measurement reads

Split from `bugs/hard/GIR_selfhost_worklist-part4-part3-part3.md` (see its SPLIT line). The parent
doc's measurement reads the `mojo_list_set_kinds` strings out of a self-hosted `.ci` for five shapes and
uses those readings to name the failing arm (`[None]` -> `'n'`, `[True]` -> `'b'`, a name bound to
`True` -> `'b'`, `[1, "two", None, True]` -> `ipnb`, the dict-nested inner `[None]` -> `'n'`). Only two
of those rows are pinned anywhere cheaply: `test_gir_selfhost_worklist_part4_part3_part2.py` pins the
composite (`ipnb`) and the nested `n` (plus `bb`/`ii`), and `test_gir_selfhost_worklist_part4_part3.py`
asserts the same two rows — but only from a built binary. Nothing pins `[None]`, `[True]` or the
name-bound `[x]`, which are precisely the rows whose readings the decision table branches on, and
nothing pins the corpus file's own row *sequence*, which is what the binary `.ci` is compared against.

## Goal

Pin, on the reference path and in the fast tier, the kind rows the measurement must find — one row per
shape plus the corpus file's full sequence — so that (a) the measurement starts from a checked
expectation table instead of an assumption, (b) a reference-side regression of a `'n'`/`'b'` slot in any
of these shapes turns a cheap test red instead of surviving until somebody builds the compiler, and (c)
part 3's `.ci` comparison has a recorded target.

Measured 2026-12-13 on master `416ccecbb`, reference `gimple_codegen.compile_to_gimple` (the same reader
`test_gir_selfhost_worklist_part4_part3_part2.py` uses):

| program | `mojo_list_set_kinds` rows |
|---|---|
| `x = [None]` | `['n']` |
| `x = [True]` | `['b']` |
| `b = True` / `x = [b]` | `['b']` |
| `x = [1, "two", None, True]` | `['ipnb']` |
| `print({"outer": {"inner": [None]}})` | `['n']` |
| `p = None` / `x = [p]` (control: the `'o'` object-word arm) | `['o']` |
| `x = [1, 2]` (control) | `['ii']` |

and for `tools/pydiff_corpus/strings/19_repr_containers.py` as a whole, in order:

    ['ipnb', 'ii', 'il', 'il', 'ii', 'ddd', 'pp', 'n']

## Acceptance

- Every row in the two tables above is asserted by the new test, each shape lowered on its own and the
  corpus file lowered as one unit (the corpus row list is asserted in order, not as a set).
- The reader is not a second copy: the test imports `set_kinds_rows` from
  `test_gir_selfhost_worklist_part4_part3_part2.py` (which already parses `_slit_N` / `_tN` assignments
  and `mojo_list_set_kinds` calls) instead of re-writing the regexes.
- The corpus file's text is NOT changed here: `19_repr_containers.py` is compiled byte for byte by the
  pydiff and self-host probe jobs, and its rows are pinned above instead.
- The new test is declared in `test_suite.py`'s `UNREGISTERED` with a one-line reason (estate contract);
  no bucket registration.

## Done when

New test `test_gir_selfhost_worklist_part4_part3_part3_part2.py`, next to
`test_gir_selfhost_worklist_part4_part3_part2.py`. It lowers each shape and the corpus file with
`compile_to_gimple`, reads the rows with the imported `set_kinds_rows`, and asserts the two tables
(failure messages name the shape, the row index and the expected byte). Run:

    python3 test_gir_selfhost_worklist_part4_part3_part3_part2.py

No build, no `SELFHOST_OUT`, no gcc; the corpus file lowers in ~0.15 s, so the whole test is about a
second (fast tier). All rows above PASS on the unfixed tree: this part adds the pin the measurement
reads, it does not change compiler behaviour.

## Notes

- Independent of parts 1 and 3 (it touches only the new test), but part 3 depends on it: a row that
  moves here means the reference target moved, and part 3 must not measure a binary against a stale
  table.
- The five one-line programs the binary probe needs are the first five rows above, verbatim. Part 3
  materialises them as files and runs
  `python3 tools/selfhost_probe.py probe <dir> <file>` on each, then reads `<dir>/probe/<stem>.ci`
  with the same `kinds_rows` shape (that reader is `test_gir_selfhost_worklist_part4_part3.py`'s
  `kinds_rows`, which is fine to use there — it reads a `.ci`, not reference C).
- Do not weaken a `'n'`/`'b'` row to `'i'` to make a shape "pass": `'i'` in a None or bool slot IS the
  bug the parent doc is about.
