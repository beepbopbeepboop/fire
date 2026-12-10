# CODEGEN: a `List[String]` filled by `kept.append(e)` from an `except ... as e` binding reads its elements as int

Found 2026-12-10 while pinning the second-call crash of a `return` inside an
`except` handler with a `finally` (fixed: `test_gimple_runner.py`,
`gimple_handler_return_with_finally_repeated_calls`). The original repro's
expected output also reads `kept[1]`, which is where this defect showed. Not caused by the
`finally`/`return` shape: it reproduces with a bare handler and no `return`.

## Repro

    def boom(n: Int) raises:
        raise Error("zero")

    def g(kept: List[String]):
        try:
            boom(0)
        except Error as e:
            kept.append(e)

    def main():
        var kept: List[String] = []
        g(kept)
        g(kept)
        print(kept[0] + "|" + kept[1])

Run through `test_gimple_runner.compile_mojo_to_gimple_exe` (or `fire.py run`).

Actual: `zero|4382839432` (the second element printed as a raw address in
decimal). Expected: `zero|zero`.

A single-element read is fine (`print(kept[0])` prints `zero`). A list appended
from a string literal or a `String` local reads correctly, so the defect is in
how the element type is recorded when the appended value is an `except ... as`
binding.

## What the generated C shows

In `main`, both subscripts lower to `mojo_list_get_int_checked(kept, i)` and
the second is turned into text with `mojo_str_from_int`. The first read is
cast back to `char *` only because the `+` happens to have a str left operand.
So `kept`'s element type is unknown to the subscript lowering and defaults to
int, even though the appends in `g` store `char *` values (`mojo_list_append_str`).

## Next step

1. Find where a `.append(x)` on a list records the element type for the
   receiver (`_elem_types` / `_elem_put`, the list-element tracking in
   `mojo/backend_gimple/emit_calls.py`'s append lowering). Check what type
   `x` reports when `x` is an except-as name: `_except_as_names` marks it, but
   `lower_expr(IdentExpr(e))` reports `var_types[e]` (`char *` for the handler
   body) and the element record may be taken from a different source than the
   value.
2. Confirm by dumping the C for the repro with a `print` of the recorded element
   type at the append site, and check whether `kept.append("x")` in `g` (a
   str-literal append from a callee, which works) takes a different path.
3. Pin with `test_gimple_stdout` next to `gimple_handler_return_with_finally_repeated_calls`
   in `test_gimple_runner.py`, expecting `zero|zero\n`.
