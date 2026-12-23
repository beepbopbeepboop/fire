# CODEGEN: per file, a slot that holds an int and a float prints the float cut to an int

Found 2026-12-22 while fixing floats that cross files. "Per file" is the build in which each
module is its own object and the importer sees extern declarations only; run two files that way
with `test_codegen_imported_method_none_return.run_per_file(name, {'helper': .., 'main': ..},
want, tmpdir)`, which compares the run with CPython.

## Measured

```python
# helper.py
class Box:
    def __init__(self, w):
        self.w = w
    def get(self):
        return self.w
# main.py
from helper import Box
print(Box(3).get(), Box(2.5).get())     # CPython: 3 2.5    compiled: 3 2
```

Same cause, same loss: a parameter (`def f(x): return x * 2` called with 1.5 and 3 gives `2 6`),
a field that starts as `0` or `None` and is later set to a float, `self.t = 0` then
`self.t += 1.5`, and a function that returns a float or `None` (the float is cut). A union
annotation (`w: int | float`) goes through the same word and prints cut or raw bits. In a
whole-program compile the imported method and loop forms are wrong too (`o.m(1.5, 2.5)` beside
`o.m(3, 4)` gives `3.0` and `7.0`; `h(1.5)` beside `for i in ..: h(i)` gives `1`); an imported
function called with float and int literals or variables is right there.

## Cause

The slot is an `int64_t` word on both sides, which is the right C type, but a `double` stored
into it is converted with a C cast. The word needs the float's box (`mojo_box_from_double`),
which the readers already understand (`mojo_cstr_or_int_str`, `mojo_add_words`).
`mojo/tsolve/exact.py` already names these slots: `param_kinds`, `field_kinds` and `ret_kind`
answer `num` for int beside float. `cross_module._floats` drops that answer.

## Next step

1. Publish `num` in `NUMBER_SLOTS` (it is then in `evidence_text`). A float beside `None` is
   `dyn` in the solve today: give it a kind of its own first.
2. Definer: a store of a `double` into a `num` field boxes it, and reads of the field, parameter
   or return are marked as may-hold-float words. For parameters `_int64_may_hold_float` is that
   mark and `emit_infra._box_float_call_args` the caller's half.
3. Importer: box a `double` argument for a `num` parameter, and mark the results.
4. Unary minus on a may-hold-float word negates the box address (`-x` with x=1.5 printed
   `-4310632992` in a single file): fix it in the same change.

Done when the program above and the shapes listed match CPython as rows of
`test_codegen_imported_float_slots.py`.
