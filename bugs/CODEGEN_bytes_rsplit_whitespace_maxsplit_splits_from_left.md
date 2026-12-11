# CODEGEN: `bytes.rsplit(None, maxsplit)` splits from the left

Found 2026-12-10 while fixing `split(None)` (commit that added
`gimple_bytes_split_none_sep_is_whitespace`).

## Repro

    def main():
        print(b'a b c'.rsplit(None, 1))

Actual: `[b'a', b'b c']` (exit 0).
Expected (CPython): `[b'a b', b'c']`.

`b'a b c'.rsplit(None, 1)` is the only form affected: `rsplit()` with no
maxsplit (`[b'a', b'b', b'c']`) is correct, and so is `split(None, 1)`.

## Cause

`mojo_bytes_split_max` (`runtime/fire_runtime.c`) has a whitespace branch
(`sn == 0`) that ignores `from_right`: it always scans left to right, so a
maxsplit bound keeps the LEFTMOST pieces. The non-whitespace branch does honour
`from_right`. The fix is a right-to-left whitespace scan for `from_right`
(strip trailing whitespace, take runs from the right, stop after `maxsplit`
cuts, then reverse), mirroring the separator branch below it.

## Next step

In `mojo_bytes_split_max`'s `sn == 0` branch, add a `from_right` path. Add a
regression case next to `gimple_bytes_split_none_sep_is_whitespace` in
`test_gimple_runner.py` with `print(b'a b c'.rsplit(None, 1))` expecting
`[b'a b', b'c']`, and a `rsplit(None, 2)` case on `b'  a  b  c '` whose
expected output must be taken from real CPython 3 (not from memory) before it
is pinned. Run the cases through `test_gimple_stdout`.
