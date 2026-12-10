# CODEGEN: a bool captured by a moved nested generator prints as 0

Found while pinning `test_nested_generator_str_capture.py` (str fix, branch
work/fix-rescue-compile-fail-tools-c-analyzer-c-common-scriptutil).

## Repro

    def outer(showtb):
        label = "L"
        def gen():
            yield 0
            print("restore", label, showtb)
        for v in gen():
            print(v)

    outer(False)

CPython prints `restore L False`. The compiled build prints `restore L 0`.
Exit 0, so it is a silent wrong output.

## What is known

- Not a print bug in general: `def show(b): print("b", b)` / `show(False)`
  builds and prints `b False` (checked on this branch).
- The enclosing `showtb` is an UNTYPED parameter. `_lower_escaping_generators`
  (`mojo/middle/coro.py`) gives it a moved-generator capture type of `object`
  unless `_evidently_int_name` says int. A bool passed as `object` is then
  printed through the integer path.
- The str capture (`label`) is fixed by `_is_str_capture`; a bool capture has
  no equivalent treatment.

## Next step

In `_lower_escaping_generators`, type a capture whose enclosing binder is a
bool literal (or an annotated `bool` parameter) as `bool`, the same way
`_is_str_capture` types str captures; then pin with a test next to
`test_nested_generator_str_capture.py` that compares a `False` and a `True`
capture against CPython. Check the direct-call and escaping shapes both.
