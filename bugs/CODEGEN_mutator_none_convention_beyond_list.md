# CODEGEN: the mutator-None convention covers the list/deque family only; dict/set/... mutators still fold `is None` to False

## Symptom

A method whose return value is `None` in CPython, OUTSIDE the list/deque
mutator family, answers `is None` False on the compiled path where CPython
answers True -- the plain-int fold (`_lbt_boxed_none_compare`) reads the
unmarked int-0 mutator convention as a plain integer.

```python
def upd_none(items):
    d = {}
    return d.update(items)


def main():
    r = upd_none({"a": 1})
    print(r is None)      # CPython True; compiled False
    s = {1}
    print(s.add(2) is None)   # CPython True; compiled False
    x = [1]
    print(x.clear() is None)  # CPython True; compiled True (list family,
                              # marked by _mutator_none_value -- correct)
```

`python3 tools/pydiff.py --one <the file above>` reports `WRONG`, want
`True\nTrue\nTrue\n`, got `False\nFalse\nTrue\n` (measured 2026-12-15, this
worktree, after the fix that re-enabled pydiff-ratchet).

## Why the list family is already closed

The 2026-12-15 fix (the commit that re-enabled pydiff-ratchet) marks the
list/deque mutator convention's value refs-none (`_mutator_none_value` in
emit_methods -- `append`/`extend`/`insert`/`appendleft`/`sort`/`reverse`/
`clear`), so the fold excludes it and the word compare answers True; and a
function whose return arm is one of those calls records its return slot as a
rule-1 word (`_MUTATOR_NONE_METHODS` in module_gen), so the CALL SITE marks
the result too. The vocabulary is the list/deque family only.

## Next step

1. Measure each remaining None-returning family BEFORE extending the set:
   the mark changes the print spelling too (`print(d.update(x))` must become
   `None`, which `mojo_word_str_or_none` already does for refs-none words)
   and the return-slot channel's blast radius (every call site of such a
   function). Families to measure: dict (`update`, ...), set (`add`,
   `update`, `clear`, `discard`, `remove`, ...), bytearray, the logging
   handler methods (emit_methods' `addHandler`/`setLevel`/`log`/...), file
   handles, and the `is_void(ret_type)` call-value arms (emit_methods ~995/
   ~1427/~1473/~1490 -- a void-registered function called as a value).
2. For each measured family: route its convention arms through
   `_mutator_none_value` (or an equivalent marked temp) and add the method
   names to `_MUTATOR_NONE_METHODS` (or a sibling set the return-slot arm
   consults).
3. Pin each family next to `test_mutator_value_is_none_word_convention` in
   test_gimple.py (the program above extended per family, expected vs
   CPython); verify the pre-fix False reproduces before the change.