# `discard(None)` on a set built from `str | None` results. Compiled, None was
# stored as "" and survived, so the self-built call-site scan never converged
# and refused every generator parameter (formal/build.py).
def kind(x) -> str | None:
    if x == 1:
        return 'i'
    return None


def pick(xs):
    eks = {kind(e) for e in xs}
    eks.discard(None)
    if len(eks) == 1:
        return ('list', list(eks)[0])
    return None


def main():
    print(pick([2, 3]))
    got = [pick([1, 2]) for _ in range(3)]
    junk = [{'zzzz' + str(i)} for i in range(50)]
    print(got, len(junk))


main()
