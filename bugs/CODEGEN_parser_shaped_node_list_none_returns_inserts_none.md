# CODEGEN: a parser-shaped method returning `None`/a list inserts a spurious `None` into the node list

Found 2026-12-10 while running the covering file `test_gimple_runner.py` for the
`List[Double]` fix. The failing case is `gimple_parser_shaped_node_list_none_returns`.
Pre-existing: measured identical on a clean checkout of `HEAD`.

## Repro

The test in test_gimple_runner.py (dataclass `Leaf`/`Node`, class `P` whose
`stmt()` returns a `Node`, a list of `Leaf`, or `None` depending on a counter).

Actual (compiled): the list has an extra `None` entry, and `len` is 6, not 5:
`[Node(...), Leaf('x'), Leaf('y'), None, Leaf('z'), Leaf('z')]` then `6`.
Expected (CPython): `[Node(...), Leaf('x'), Leaf('y'), Leaf('z'), Leaf('z')]` then `5`.

## Next step

When a method that returns `None` on one path and a list on another is
extended into the node list, the `None` return is appended as an element rather
than being skipped. Next: find the code that handles the `None`-returning arm
of the extend/flatten (the list-extend lowering for a `stmt()` result of
`object` type) and make a `None` return contribute no elements, then rerun
`gimple_parser_shaped_node_list_none_returns`.
