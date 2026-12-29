# `next(iter(x))` where `x` is an untyped word holding a set or a list:
# `iter` is the identity there, so `next` found no iterator.
def pick(ctors, bad):
    return {name: next(iter(cts)) for name, cts in ctors.items()
            if name not in bad and len(cts) == 1}


def main():
    d = {}
    d.setdefault('a', set()).add('X')
    d.setdefault('b', set()).add('Y')
    print(pick(d, {'b'}))
    w = {'l': [3, 4], 's': {5}}
    print(next(iter(w['l'])), next(iter(w['s'])))


main()
