# CODEGEN: a `for` over a call's returned list reads tuple elements as `str`

**Found by:** `bugs/gate-globcompiled.md` (the `globcompiled` gate job; `CPython`'s `glob._StringGlobber.scandir` returns a generator expression, and the glob selectors iterate it).

## Repro

```python
def scandir(path):
    items = [path, path + "x"]
    return ((it, it + "!") for it in items)


def gen(path, pat):
    entries = scandir(path)
    for e in entries:
        yield e[0] + pat


def main():
    for v in gen("ab", "-"):
        print(v)


main()
```

Expected (CPython, `python3 repro.py`): `ab-` then `abx-`.

## Observed (2026-12-11, measured)

- Built with `fire.py build` on the current branch (after `12f68ec50`, which removed the compile error
  that used to hide this): the program builds and prints bytes, not `ab-` / `abx-`.
- Generated companion C++ (`gimple_codegen.compile_to_gimple_with_cpp`):

  ```
  MojoList * entries;
  entries = _mj_w(scandir_d719e0(_mj_w(path)));
  for (...) { e = mojo_list_get_str((MojoList *)(entries), i); ... mojo_char_at_str_cp(e, 0) ... }
  ```

  The call's result is a bare `MojoList *`. The loop's element is read as `char *` (the default when the
  element type is unknown), so `e[0]` indexes a string instead of a tuple.
- **Not genexp-specific.** The same shape written as a LIST COMPREHENSION (`return [(it, it + "!") for it in items]`)
  generates the identical loop. The genexp is materialised as a `MojoList` by the backend
  (`emit_exprs.py`, `_lower_comprehension`: "convert to list for simplicity"), so there is no separate
  generator-handle defect here.
- **Control, passes:** the same loop over a LOCAL list of tuples
  (`entries = [(it, it + "!") for it in items]` inside the generator, then `for e in entries: yield e[0] + pat`)
  prints `ab-` / `abx-`, matching CPython.
- The solver already has the element type: for the list-comp form, `tsolve` gives `list[tuple[bot, str]]` for
  `scandir`'s return (`test_tsolve._ret`).

## Expected

`for e in scandir(...)` takes `e`'s type from the callee's return element type (`tuple[str, str]`), and
`e[0]` reads the tuple's first slot, as it does for a local list.

## Why this matters

It is the remaining red in `bugs/gate-globcompiled.md`. `glob._StringGlobber.scandir` returns
`((entry, entry.name, entry.path) for entry in entries)` and its callers do `for entry, entry_name, entry_path in entries:`,
a tuple-target loop over a call's returned list.

## Next step

1. In `mojo/backend_gimple/emit_loops.py`, find where a `for` over a call result picks the element ctype (the
   list path near line 2100 keys its read on `elem`). For an unannotated, decidable callee, take the element type
   from the solver's `list[tuple[...]]` answer (`mojo/tsolve`, `ret_sty`).
2. A tuple-typed element must read as a tuple (not `mojo_list_get_str`), and a tuple-target `for a, b in ...` must
   unpack it.
3. Quick test: a `test_*.py` case that builds the repro above and requires `ab-` / `abx-`, and a tuple-target
   variant (`for a, b in scandir(...)`). Both fail today (the repro prints bytes) and pass after.
