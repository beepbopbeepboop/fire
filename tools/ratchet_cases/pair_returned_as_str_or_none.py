# `lk[1]` on a `str | None`-declared pair reads a byte; a list-typed name does not.
def literal_kind(n: int) -> str | None:
    if n == 0:
        return 'i'
    if n == 1:
        return ('list', 'p')
    return None


def elem(n: int):
    ek = None
    lk = literal_kind(n)
    if lk:
        if isinstance(lk, tuple):
            pair: list = lk
            ek = pair[1]
        elif lk == 'i':
            ek = 'i'
    return ek


env = {}
for k in range(3):
    ek = elem(k)
    if isinstance(ek, str):
        env["k" + str(k)] = ek
v0: str = env["k0"]
v1: str = env["k1"]
print(v0, v1)
