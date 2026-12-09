# CODEGEN: a set comprehension over a bytes set loses its bytes elements

Status: open, measured 2026-12-09 on `work/bug-codegen-bytes-set-element-repr-diver`
while writing the regression test for `CODEGEN_bytes_set_element_repr_diverges`
(that doc is fixed; its repr path now renders `b'...'` correctly, so this is not
the repr bug). Found, not investigated.

## What was run

```
def main():
    g = {b'k', b'z'}
    k = {x for x in g if x == b'k'}
    print(len(k))
    print(len({x for x in g}))
    print(len({x for x in g if x == b'k'}))

main()
```

- `python3 fire.py run .tmp/setcomp_probe.mojo` -> `1`, `2`, `1` (CPython semantics)
- `python3 fire.py --jit .tmp/setcomp_probe.mojo` -> `0`, `1`, `0` (DIVERGES)

Also seen in the same probe family: a 21-element bytes set built with `add`
reports `b'k' in g` as True, but `{x for x in g if x == b'k'}` prints `set()`.

## What was expected

The comprehension yields every bytes element of `g` (`{b'k', b'z'}` filtered as
written), so the lengths are `1`, `2`, `1`.

## Exact next step

1. Dump the generated C for the comprehension (`python3 fire.py --jit` with the
   dump flag, or the `gimple_codegen` path) and find which arm the set-comp
   element add takes for a bytes element. The loop-variable read for a tag-2 slot
   is `mojo_set_val_bytes` (`mojo/backend_gimple/emit_loops.py`, the set-iteration
   block near line 3897); check whether the comprehension path uses that read or
   an int/str read, and whether its `add` is `mojo_set_add_bytes` or an int/str add.
2. Pin with a `test_gimple_runner.py` case using `test_gimple_matches_cpython`
   on the probe above, using only single-element or length-based output (set
   iteration order is `PYTHONHASHSEED`-dependent on the CPython side).
