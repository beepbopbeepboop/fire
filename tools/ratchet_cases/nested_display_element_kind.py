# The element kind of a display of lists is read back from an element, not
# as the second slot of the ('list', kind) pair: compiled, that slot reads as a
# string whatever it holds, so the self-hosted compiler typed a generator's
# yield of such a loop variable int64_t.
def lk(e):
    if isinstance(e, str):
        return 'p'
    if isinstance(e, list):
        eks = {lk(x) for x in e}
        eks.discard(None)
        print(' n', len(eks))
        if len(eks) == 1:
            k = list(eks)[0]
            if isinstance(k, str):
                return ('list', k)
            if (isinstance(k, tuple) and len(k) == 2 and k[0] == 'list'
                    and isinstance(k[1], str)):
                return ('list', k)
    return None

def main():
    r = lk([['a', 'b', 'c'], ['d']])
    print(r)
    if r:
        if isinstance(r, tuple):
            ek = None
            for x in [['a', 'b', 'c'], ['d']]:
                k = lk(x)
                if k:
                    ek = k
                    break
            print(ek)
            if (isinstance(ek, tuple) and len(ek) == 2 and ek[0] == 'list'
                    and isinstance(ek[1], str)):
                print('set', ek[0], ek[1])
                env = {}
                env['p'] = ek
                v = env.get('p')
                if isinstance(v, tuple) and v[0] == 'list':
                    print('elem', v[1])

main()
