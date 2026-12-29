# A `str`-returning callee reached indirectly hands back its None as the word 0,
# which `set.add` must store as None, not the integer 0.
def dk(x):
    if x > 5:
        return 'q'
    return None

def sk(x):
    return 'p'

def f(xs, delegated=None):
    kinds = set()
    for n in xs:
        if n:
            k = 'p'
            kinds.add(k)
        else:
            d = delegated(n) if delegated is not None else None
            kinds.add(d)
    print(None in kinds, len(kinds), bool(kinds - {None, 'i'}))

def main():
    f([1, 0], dk)
    f([0, 1], dk)
    f([1, 0], sk)

main()
