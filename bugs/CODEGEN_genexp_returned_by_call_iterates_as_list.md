# CODEGEN: a generator expression returned from a call is iterated as a list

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

## Observed

- `python3 fire.py build repro.py -o repro.bin` at `12ce879b62` (last known-working gate commit) builds, and `./repro.bin` prints `-` then `H-`. Wrong output, no crash.
- The same file at HEAD `a32182889` builds, and `./repro.bin` segfaults in `mojo_list_get_str` (backtrace through `_mojogen_gen_impl` and `_mojogen_gen_resume`). Same cause: the loop treats the generator-expression handle as a `MojoList *`.
- Not yet measured: `python3 fire.py run repro.py` (the interpreter path). CPython itself prints the right answer.

## Expected

`entries` holds a generator handle, and `for e in entries` drains it through the generator-handle path (`mojo_iter_word` or the equivalent), not through `mojo_list_get_*`.

## Why this matters

It is the second half of the `globcompiled` failure (see `bugs/gate-globcompiled.md`). Even after the solver-side regression that makes the C compile fail is fixed, `glob.py`'s `_StringGlobber.scandir` has this exact shape, so the job stays red until this is fixed.

## Next step

1. Find where a `for` over a local bound to a call's result picks its C container type (the local-typing path used by the coroutine and generator emitters). Confirm the local is typed `MojoList *` for a callee whose return is a generator expression. Dump the GIMPLE / C++ for `repro.py` to see the declaration.
2. Make a generator-expression return type a generator handle (the same handle a `def` generator returns), so `for` over it takes the iterator path.
3. Quick test: a new `test_genexp_return_iter.py` that builds the repro and requires its output to equal CPython's (`ab-` / `abx-`). It fails today (wrong output at `12ce879b62`, segfault at HEAD) and passes after the fix.
