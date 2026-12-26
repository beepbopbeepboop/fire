# FORMAL: a list grown with `+=` asks its elements as words again (lost merge)

## What I ran

    python3 test_formal_structs_asked.py list_iadd_object

The case (`test_formal_structs_asked.py`, `"list_iadd_object"`):

    class R:
        def __init__(self, n):
            self.n = n

        def __bool__(self):
            return self.n > 3

    xs = [1]
    xs += [R(1)]
    print([1 if x else 0 for x in xs])

## What I saw

    FAIL  list_iadd_object [arm64]: printed '[1, 1]' (exit 0), want CPython's '[1, 0]' (exit 0)
    FAIL  list_iadd_object [x86_64]: printed '[1, 1]' (exit 0), want CPython's '[1, 0]' (exit 0)

## What I expected

PASS=2 FAIL=0, output `[1, 0]`, as `702d8be18` ("FORMAL: a list grown with
`+=` asks its elements' methods") made it pass.

## Cause / exact next step

Commit `702d8be18` fixed this by adding `Scope._binding_held` and `_in_place`
plus list `+` -> `Items(_join(left.item, right.item))` to `formal/operators.py`,
and `list_aug_writes` plus the `AugAssign` reader to `check_list` in
`formal/paths.py`. The later `e2d1493f5` ADAPT (from the list-alias branch based
on the pre-`702d8be18` files) removed both sets of changes; the `paths.py` half
is restored together with the list-shadow fix this branch lands, but the
`formal/operators.py` half is still missing at HEAD, so `scope.of(xs)` after
`xs += [R(1)]` remains `Items(WORD)` and the comprehension is never dispatched.

Restore `702d8be18`'s `formal/operators.py` changes adapted to the current
alias-aware `Scope.name` (keep the `scope.aliases`/`unit.stored` loop in
`name()`): `_binding_held(name, how, before)` called from `name()`,
`_in_place(op, left, right)`, `_held`'s `AugAssignStmt` calling `_in_place`,
and the list `+` branch in `_operation`. Then verify
`python3 test_formal_structs_asked.py list_iadd_object` -> PASS=2 FAIL=0 and
`python3 test_formal_operators.py` unchanged, and delete this doc in that
commit.
