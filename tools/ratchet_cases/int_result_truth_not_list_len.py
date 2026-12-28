# A function whose result is a number must be tested as a number, even when one
# of its never-taken returns hands back a list: the self-hosted compiler read
# the int's truth with mojo_list_len and crashed (comptime's `_eci` and
# `eval_const_int`, while folding `1 and 2 and 3`).


def annotated(v) -> int:
    parts = ["a"]
    if v < 0:
        return parts
    return v


def optional(v):
    if v == -2:
        return None
    if v < 0:
        return ["a"]
    return v


def use_annotated(v):
    r = annotated(v)
    if r:
        return 1
    return 2


def use_optional(v):
    r = optional(v)
    if r:
        return 1
    return 2


print(use_annotated(5), use_annotated(0))
print(use_optional(5), use_optional(0), use_optional(-2), use_optional(-1))
