# A call result PROVEN to be a plain integer is never None: its returned 0
# must not read as None. The `is None` test on an unmarked call result
# compared the word with 0 (`mojo_box_word(mojo_box_none())`), so a
# function returning the integer 0 answered None — CPython 2, compiled 3.
# The callee's own body (every arm a plain int, no bare return, no
# fall-through) or its declared `-> Int` annotation is now the positive
# plain-integer evidence the fold asks for.
def pick_no_none(n):
    if n > 0:
        return 0
    return 1


def pick_ternary(n):
    return 0 if n else 1


def pick_annotated(n) -> Int:
    if n > 0:
        return 0
    return 1


def inner(n):
    return 0


def pick_forward(n):
    return inner(n)


def pick_none_or_int(n):
    if n:
        return None
    return 0


def main():
    v = pick_no_none(1)
    print(9 if v is None else 2)
    v = pick_ternary(1)
    print(9 if v is None else 8)
    v = pick_annotated(1)
    print(9 if v is None else 8)
    v = pick_forward(1)
    print(9 if v is None else 8)
    # The None side still reads as None: a callee that CAN return None is
    # marked maybe-none, and the kind read answers both arms.
    w = pick_none_or_int(1)
    print(9 if w is None else 8)
    z = pick_none_or_int(0)
    print(9 if z is None else 8)


main()