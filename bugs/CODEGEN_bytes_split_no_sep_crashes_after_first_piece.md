# CODEGEN: `bytes.split()` with no separator stops after the first piece and crashes

Found 2026-12-10 while running the covering file `test_gimple_runner.py`
for the `List[Double]` fix. The failing case is `gimple_bytes_split_no_sep_is_whitespace`.
Pre-existing: measured identical on a clean checkout of `HEAD`.

## Repro

    def main():
        print(b'a b'.split())

Actual: the program prints `[b'a', b'b']` for the first case and then the
binary exits 1 with a crash backtrace; the remaining cases in the test body do not
print.
Expected: every line of the test's expected stdout (whitespace splitting with no
separator, and the `sep=` forms).

## Next step

The no-separator (whitespace) branch of the `bytes.split` lowering appears to
stop after its first piece and then read past the end of the piece list. Next:
read the whitespace split helper in the bytes runtime, make it advance past each
piece and terminate at the end of the input, then rerun
`gimple_bytes_split_no_sep_is_whitespace`.
