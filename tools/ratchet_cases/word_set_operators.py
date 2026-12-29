# Set operators on sets held as untyped words (`d["k"] - d["j"]`).
def close(cand, bound):
    changed = True
    while changed:
        changed = False
        for nm, c in cand.items():
            for other in c['calls']:
                extra = cand[other]['caps'] - c['caps']
                if extra & bound:
                    c['caps'] |= (extra & bound)
                    changed = True


def main():
    cand = {'a': {'calls': ['b'], 'caps': set()},
            'b': {'calls': [], 'caps': {'x', 'y', 'z'}}}
    close(cand, {'x', 'y'})
    print(sorted(cand['a']['caps']))
    words = {'l': {1, 2, 3}, 'r': {3, 4}}
    print(sorted(words['l'] - words['r']), sorted(words['l'] | words['r']),
          sorted(words['l'] & words['r']), sorted(words['l'] ^ words['r']))


main()
