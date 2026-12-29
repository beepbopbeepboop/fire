# comptime `len` of a folded string: a typed view counts code points and NULs.
def fold(n):
    if n == 0:
        return 'a\x00b'
    if n == 1:
        return '\xe9ab'
    if n == 2:
        return [1, 2]
    return 3


def length(v):
    if isinstance(v, str):
        s = str(v)
        return len(s)
    if isinstance(v, list):
        return len(v)
    return None


for i in range(4):
    print(length(fold(i)))
