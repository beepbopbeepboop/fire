def rewrite(base, concrete):
    pairs = {
        'a': (('x[off=i]', 'x[i]'), ('(n, {n})', '(n, n)')),
        'b': (('q', 'r'),),
    }[base]
    for old, new in pairs:
        if concrete.count(old) != 1:
            return None
        concrete = concrete.replace(old, new)
    return concrete


def main():
    print(rewrite('a', 'x[off=i] (n, {n})'))
    print(rewrite('b', 'q!'))


main()
