# A generator expression over a literal that names locals, unpacked: the literal
# is not inlined into a hoisted function, where the names would be unbound.

def doubled(a, b):
    x, y = (v * 2 for v in (a, b))
    return x + y


print(doubled(3, 4))
