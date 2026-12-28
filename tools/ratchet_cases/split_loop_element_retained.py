"""A loop over a fresh `.split()` list frees the list when it ends. The strings
in it must survive when the body keeps one (appended, stored, returned after
the loop, unpacked by enumerate/zip)."""


def keep(content):
    kept = []
    for line in content.split('\n'):
        kept.append(line)
    return kept


def last(content):
    for w in content.split(' '):
        pass
    return w


def numbered(content):
    kept = []
    for i, part in enumerate(content.split(',')):
        kept.append(part)
    return kept


def paired(a, b):
    kept = []
    for x, y in zip(a.split(','), b.split(',')):
        kept.append(x + y)
        kept.append(y)
    return kept


def only_read(content):
    n = 0
    for line in content.split('\n'):
        if line.startswith('b'):
            n += len(line)
    return n


def main():
    k = keep('alpha one\nbeta two\ngamma three')
    z = last('eta theta iota')
    e = numbered('delta,epsilon,zeta')
    p = paired('pp,qq,rr', 'ss,tt,uu')
    junk = []
    for i in range(50):
        junk.append('x' * 9 + str(i))
    print(k, z, e, p, only_read('a\nbb\nbbb'), len(junk))


main()
