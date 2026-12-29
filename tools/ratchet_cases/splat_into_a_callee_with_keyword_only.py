def c(x):
    return r(*x)


def r(a, b=2, *, d=1):
    return a, b, d


print(c([5]))
print(c([5, 6]))
