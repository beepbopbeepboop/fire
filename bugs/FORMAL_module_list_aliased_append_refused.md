# FORMAL: a module-level list grown through a second name refuses list.append()

## What I ran

    class R:
        def __init__(self, n):
            self.n = n

        def __bool__(self):
            return self.n > 3

    xs = [1]
    ys = xs
    ys.append(R(1))
    print([1 if x else 0 for x in xs])

    python3 -m formal.first_build arm64 out.py p.py

## What I saw

The typed build refuses the program with:

    error: __module_body__: 'ys' is a module-level name of this module, so its
    value lives in the image's `__DATA` and not in this function's frame. A
    METHOD call on a module global is not lowered on this path: `ys.append(...)`
    has no receiver in a frame and no symbol in any library...

The direct spelling `xs = [1]; xs.append(R(1)); print([1 if x else 0 for x in xs])`
builds and prints `[1, 0]`. The local alias spelling inside `def f():` is fixed by
the part 9 change and prints `[1, 0]` on both architectures.

## What I expected

The module-level alias builds and prints `[1, 0]`, the same as the direct module
variable append and the local alias append.

## Exact next step

`formal/module_variables.py`'s `_displays` / `_bound_displays` for a list
(`kind=F.ListExpr`) and `_annotation` / `_kind` stop at `ys = xs` because the
value is an `IdentExpr` rather than a `ListExpr`. Follow direct module-variable
aliases to the display so `formal/list_methods.py`'s `appends` lowers
`ys.append(v)` to `_fire_list_add` with the room noted on the shared literal,
and check the element-kind path for the comprehension over `xs` still sees the
`R` element added through `ys`. Verify the program above with
`formal.first_build` and the native compiler on both architectures.
