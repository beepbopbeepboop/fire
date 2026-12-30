# A local bound to None, a str and a tuple has no one C type: declared `char *` its
# `ek[0]` read one character and never matched the tuple tag.
def kind_of(x):
    if x == 1:
        return 'p'
    return None

def classify(x):
    ek = None
    if x == 0:
        ek = 'p'
    elif x == 1:
        ek = kind_of(x)
    elif x == 2:
        ek = ('tuple', ('p', 'i'))
    else:
        lk = 'i'
        ek = ('list', lk)
    if isinstance(ek, str):
        return 'scalar ' + ek
    elif isinstance(ek, tuple) and len(ek) == 2 and ek[0] == 'tuple':
        return 'tup'
    elif isinstance(ek, tuple) and ek[0] == 'list':
        return 'lst ' + ek[1]
    return 'none'

def main():
    for i in range(4):
        print(classify(i))

main()
