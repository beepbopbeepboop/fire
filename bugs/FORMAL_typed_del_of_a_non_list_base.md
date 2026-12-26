# FORMAL: the typed path deletes a slice or an element of a tuple or a range, and answers wrong

The typed path's `del` shape check (`_del_shape` in `formal/model/values.py`,
asked once, in a vocabulary both backends lower) decides by the shape of the
target: it refuses a stepped slice, a pointer base, a string base and an
unnamed base, and takes a slice with no `step` on any base that is a name or
a field, lowering it as the contiguous list deletion (memmove the tail,
`count -= b-a`). It never asks what the base holds. A tuple or a range is not
a list, and the lowering writes a list's count into their blobs:

    xs = (1, 2)
    del xs[0]
    print(xs)

The image answers `IndexError: list index out of range` on BOTH architectures
(the tuple's count comes down, the items block is read past its end); CPython
stops with `TypeError: 'tuple' object doesn't support item deletion`. The same
program with a slice (`del xs[0:1]`) answers the same IndexError.

    xs = range(3)
    del xs[0:1]
    print(xs)

The x86_64 image prints `[1, 2]` and exits 0 — the range's start/stop/step
blob read as a list's count/room/items, the "deleted" element gone and the
rest misrendered; CPython stops with `TypeError: 'range' object does not
support item deletion`. arm64's typed path refuses this one instead (its
`print(xs)` of a blob that classifies as `'list:int'` after the deletion is
refused by name), so the two architectures disagree about whether the program
has an answer — the same disagreement the dispatch comment in
`formal/model/values.py` records for the earlier `del` no-op bug. `del xs[0]`
on a range is built by x86_64's typed path too (arm64 refuses it).

## What I ran

    python3 fire.py build --formal --backend=<arch> --no-prove -o out prog.py

with the three programs above, and the typed build alone (the decorator chain
of `formal/build.py`'s `compile_formal` unwrapped to its innermost), on both
architectures. What was measured, 2026-12-24:

| program | arm64 typed | x86_64 typed | CPython |
|---|---|---|---|
| `del (1, 2)[0]` | builds, `IndexError` | builds, `IndexError` | TypeError |
| `del (1, 2)[0:1]` | builds, `IndexError` | builds, `IndexError` | TypeError |
| `del range(3)[0]` | refuses | builds, `[1, 2]` | TypeError |
| `del range(3)[0:1]` | refuses | builds, `[1, 2]` | TypeError |
| `del 'abc'[0]`, `del b'ab'[0:1]` | refuses | refuses | TypeError |

The strings are refused because the shape check knows them (`string_index`);
the tuple and the range pass every shape test and reach the list lowering.

## What a fix needs

The base's kind has to be asked where the shape check asks the rest, the way
the read path asks it — `subscript_base_lowering` and `_is_string_subscript`,
which the same function's docstring already names as the read path's answers
to "what does this base hold". A base that is not a list is refused by name,
the way `string_index` and `pointer_base` are, with the reason: there is no
count to shift and the blob is another shape's. The check is in
`formal/model/values.py` so both backends go through it, and the refusal has
to land on both: x86_64 built programs arm64 refuses, so a fix measured on
one architecture alone would leave the other answering wrong.

The object words' second build already answers all of these correctly
(`P_delete_slice` in `formal/object_runtime.py` stops with CPython's
TypeError for a tuple, a range, bytes and a str; `test_formal_python_objects.py`'s
`slice_stop_4`..`slice_stop_8` pin it, the range one through a program of
several kinds so both architectures reach it). What is missing is the typed
path's own refusal, so a program it builds alone — not retried — stops.

## Tests

A typed-path case per row of the table above, next to the other `del` cases
of `test_formal_value_model.py`: the program must be refused, by name, on
both architectures. `test_formal_python_objects.py`'s slice cases stay as
they are; they cover the second build's answer.

## Done when

`del (1, 2)[0]`, `del (1, 2)[0:1]`, `del range(3)[0]` and `del range(3)[0:1]`
are refused by the typed path on both architectures with the reason naming
the base, and the cases above are in the suite.