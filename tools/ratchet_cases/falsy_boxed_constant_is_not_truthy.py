# The truth of a folded constant of unknown type (bool, int, str, list or
# None) goes through an `isinstance` test, not a bare `bool(v)`: the latter
# lowered as `v != 0` in the self-hosted compiler, true for a boxed False.
def ev(n):
    if n == 0:
        return False
    if n == 1:
        return True
    if n == 2:
        return None
    if n == 3:
        return "s"
    if n == 4:
        return 5
    if n == 5:
        return 0
    if n == 6:
        return []
    return [1]


def truth(value):
    if isinstance(value, (bool, int, float, str, list, tuple, dict)):
        return 1 if value else 0
    return -1


for n in range(8):
    v = ev(n)
    print(n, isinstance(v, str) or truth(v) == 1)
