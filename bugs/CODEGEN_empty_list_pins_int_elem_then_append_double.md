# CODEGEN: `[]` pins the list's element type to `int64_t`, so a later float `.append()` leaves `in` answering from the int view

Status: open, measured 2026-12-09 on work/bug-codegen-in-membership-ignores-row-on.

## Repro (compiled path: `compile_to_gimple` + `gcc -fgimple` against
## `runtime/fire_runtime.c`; CPython is the oracle)

    ds = []
    ds.append(1.0)
    print(1.0 in ds)   # CPython True;  compiled True
    print(1 in ds)     # CPython True;  compiled False

The float needle is right and the int needle is wrong, on the same list.

## Mechanism (measured in the generated C)

    _t1 = mojo_list_new ();
    mojo_list_append_double_kinded (ds, 1.0, 'i');
    _t4 = mojo_list_contains_int (ds, _t5);      /* `1 in ds`   -> word compare: False */
    _t10 = mojo_list_contains_mixed_double (ds, 1.0);  /* `1.0 in ds` -> True */

The list's recorded element type stays `int64_t`: the empty literal's
`_infer_list_elem_type` answer is indistinguishable from "no information"
(see the comment in `_lower_binary_tail`'s `in` arm, `emit_exprs.py`), and
nothing widens it when a `double` is appended. So the `in` lowering picks the
int-element helper for an int needle, which compares the slot's double bits
against the needle as a word.

This is the same defect class as `CODEGEN_in_membership_ignores_row_on_double_elem_list`
(fixed; the membership arm now answers from a `double` element type), but the
element type is wrong at its source here, so the membership arm never sees a
double list.

## Next step

Decide where the element type should come from for `[]` + `append(<float>)`.
Two readings:

1. An empty literal should record NO element type (not `int64_t`), so the
   first `append` establishes it. `_infer_list_elem_type` / the list-literal
   lowering is where the empty case is pinned; the `.append` lowering must then
   record `double` on the first float append, and `_elem_put` is the recorder.
   Check the existing `buf = []` comment in `emit_exprs.py` (the `char *`
   needle note) first: it depends on the int64_t pin, so the replacement must
   keep that case working.
2. Keep the pin and widen on a double append into an int-element list: the
   `.append` arm would call `_elem_put(gen, ds, 'double')` when the appended
   value is double and the list is still int-typed. This matches what
   `extend` already does (`xs = [1, 2]; xs.extend([3.5])` widens), so it is
   the smaller change, but it has to be checked against a list that later
   holds ints again.

Either way the quick test is a new case in `test_container_membership.py`
(`int-needle-empty-then-append-double`: `ds = []; ds.append(1.0); print(1 in ds)`
must print `True`), next to the `int-needle-*` cases that already pin the
promoted and extend-widened shapes.
