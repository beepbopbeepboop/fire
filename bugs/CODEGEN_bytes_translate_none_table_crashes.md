# CODEGEN: `bytes.translate` with a `None` table or a `delete` argument crashes the binary

Found 2026-12-10 while running the covering file `test_gimple_runner.py`
for the `List[Double]` fix. The failing case is `gimple_bytes_translate_delete_set`.
Pre-existing: measured identical on a clean checkout of `HEAD`.

## Repro

    def main():
        print(b'hello'.translate(None, b'l'))

Actual: the binary exits 1 with no stdout (a crash backtrace on stderr).
Expected: `b'heo'`.

The test covers the `delete` set forms (`translate(None, b'l')`,
`translate(bytes(range(256)), b'l')`, `translate(None, b'')`) and the one-argument
`translate(table)` form. Every line of the test body fails, because the first
statement crashes.

## Next step

Find the `bytes.translate` lowering and its runtime helper and check the
`None`-table path: the table argument is `None` and the runtime is not expecting a
null table. Next: make the `None` table skip the table lookup and apply only the
delete set, then rerun `gimple_bytes_translate_delete_set`.
