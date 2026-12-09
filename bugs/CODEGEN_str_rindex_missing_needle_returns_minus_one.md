# CODEGEN: `str.rindex` on a MISSING substring answers -1 where CPython raises ValueError

Found 2026-12-09 while fixing `CODEGEN_index_missing_needle_returns_minus_one`
(which made `str.index` / `list.index` / tuple `index` raise on a miss). `rindex`
is the same defect in the same family and was deliberately left out of that fix.

## What is wrong (by reading the dispatch, not yet run)

    def main() -> Int:
        var s = "abc"
        print(s.rindex("z"))

- CPython: raises `ValueError: substring not found` (exit 1).
- Compiled: `mojo/backend_gimple/emit_methods.py` `_lower_str_method`, the
  `method in ('rfind', 'rindex')` branch maps `rindex` to `mojo_str_rfind` /
  `mojo_str_rfind_from`, which answer -1 on a miss. Nothing raises. Expected to
  print `-1`, exit 0.

The in-code comment on that branch says the mapping is "safe" because "this
codebase's index/rindex callers never actually rely on that exception". That
argument is about the compiler's OWN sources and was not measured; it is the
reason this is a separate bug and not a one-line edit made without the gate.

## Why it was not fixed in the index change

- The `index` fix is a single runtime wrapper, `mojo_index_or_raise(at, detail)`,
  composed over the find helper. `rindex` would be the same wrapper over
  `mojo_str_rfind_from` with `detail = "substring not found"`.
- Making `rindex` raise changes behaviour for any Mojo source in this tree that
  calls `.rindex(...)` and expects -1 on a miss. That source has not been
  searched exhaustively, and the self-host gate (bootstrap) has not been run
  against the change.

## Next step

1. Grep the Mojo sources (`std/`, `mojo/`, `tests/`, the stdlib tree) for
   `.rindex(` and check every caller treats a miss as an exception, or guards
   with `in` / a count first. Fix any caller that relies on -1 first.
2. In `_lower_str_method`, split `rindex` out of the `rfind` branch and wrap it
   in `_index_or_raise(gen, ..., '"substring not found"')`, exactly as `index`
   is wrapped in the `find`/`index` branch. `rfind` keeps -1.
3. Quick test: add `rindex` cases to `test_container_membership.py` (a miss
   inside `try`/`except ValueError`, with `rfind` on the same miss printing
   -1) and mirror the `index` pair in `test_interp_oracle.py`'s `CORPUS`.
   Both must fail before the fix and pass after.
4. Run `python3 tools/dangling_doc_refs.py --ratchet` in the same commit that
   deletes this doc.
