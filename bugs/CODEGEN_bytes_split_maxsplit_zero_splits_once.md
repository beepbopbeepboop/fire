# CODEGEN: `bytes.split`/`rsplit` with `maxsplit=0` still splits once

Found 2026-12-11 while fixing `rsplit(None, maxsplit)` in
`mojo_bytes_split_max` (runtime/fire_runtime.c).

## Repro

    def main():
        print(b'a b'.split(None, 0))
        print(b'a,b'.split(b',', 0))
        print(b'a,b'.rsplit(b',', 0))
        print(b'a b c'.split(None, 1))

Actual (probed through `test_gimple_stdout`, exit 0):

    [b'a', b'b']
    [b'a', b'b']
    [b'a', b'b']
    [b'a', b'b c']

Expected (CPython 3):

    [b'a b']
    [b'a,b']
    [b'a,b']
    [b'a', b'b c']

The last line is correct; only `maxsplit=0` is wrong.

## Cause

`mojo_bytes_split_max` checks the bound AFTER it has pushed a piece:

- whitespace forward branch: pushes the first piece, then
  `if (len >= maxsplit)` takes the rest, so `maxsplit=0` yields one split.
- separator forward branch: `if (++done >= maxsplit) break;` runs after the
  first push, so one split happens before the bound is seen.
- separator reverse branch: same post-push check.

The rsplit whitespace path added with the fix for this doc's sibling
(`CODEGEN_bytes_rsplit_whitespace_maxsplit_splits_from_left`) checks the bound
before pushing, which is the correct shape.

## Next step

Move the bound check ahead of the push in the three branches above (or, for
the forward/reverse separator loops, test `done >= maxsplit` before each cut).
Quick test: add `print(b'a b'.split(None, 0))` and the two `b','` forms to a
regression case next to `gimple_bytes_rsplit_none_sep_maxsplit_takes_right`
in `test_gimple_runner.py`, expected values taken from CPython 3 as above.
