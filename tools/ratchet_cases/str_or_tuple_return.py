# `-> str | tuple | None` is not `char *`: the tuple arm is indexed by slot.
def kind_of(x) -> str | tuple | None:
    if x == 0:
        return 'p'
    if x == 2:
        return ('list', 'i')
    return None

def main():
    for i in range(4):
        k = kind_of(i)
        if isinstance(k, tuple) and len(k) == 2 and k[0] == 'list':
            print('lst', k[1])
        elif k:
            print('s', k)
        else:
            print('n')

main()
