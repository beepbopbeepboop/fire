# A tuple returned by a `-> tuple` function and used as the key of a dict
# reached through `getattr` is keyed by its content. It was cast to `char *`,
# which keys it by the bytes of its own address: equal tuples missed, and in
# the self-built compiler an unrelated one could hit.
class Gen:
    def __init__(self):
        self.recs = {}


def key(name: str, line: int) -> tuple:
    return (name, line, ('a',))


def seed(records, name):
    records[key(name, 1)] = name


def look(gen, name):
    k = key(name, 1)
    return getattr(gen, 'recs', {}).get(k)


def main():
    g = Gen()
    seed(g.recs, 'iter')
    wrong = 0
    hits = 0
    for i in range(200):
        if look(g, 'next%d' % i) is not None:
            wrong += 1
        if look(g, 'iter') is not None:
            hits += 1
    print(wrong, hits, len(g.recs))


main()
