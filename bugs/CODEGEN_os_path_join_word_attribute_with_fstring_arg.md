# CODEGEN: `os.path.join(self.attr, f"{x}.c")` drops the first operand when `self.attr` is a word

Found 2026-12-10 while running the covering file `test_gimple_runner.py` for the
`List[Double]` fix. The failing case is
`gimple_os_path_join_of_a_word_attribute_and_an_fstring`.

## Repro

    import os

    class J:
        def __init__(self):
            self.temp_dir = None
        def go(self, so_name: str) -> bool:
            if self.temp_dir is None:
                self.temp_dir = os.path.join("/t", "d")
            c_file = os.path.join(self.temp_dir, f"{so_name}.c")
            print(c_file)
            return len(c_file) > 0

    def main():
        j = J()
        print(j.go("abc"))

    main()

Actual: `\x01/abc.c` (the first operand is a word, and the join emits its
value as a control byte rather than the path `/t/d`).
Expected: `/t/d/abc.c` then `True`.

## Not caused by the Double/Float change

Measured on a clean checkout of `HEAD` (before the `_TYPE_MAP` fix): the same
program prints `\x01/abc.c`.

## Next step

`self.temp_dir` is typed as a word because it starts `None` and is later bound
from a call. `os.path.join`'s lowering takes the word-typed operand as a
single-character value instead of a `char *` path. Next: find where the
`os.path.join` lowering picks the operand's C type, and make a word-typed
attribute that is later bound from a `str`-returning call resolve to `char *`
before the join (or make the join refuse a word operand loudly instead of
truncating it), then rerun `gimple_os_path_join_of_a_word_attribute_and_an_fstring`.
