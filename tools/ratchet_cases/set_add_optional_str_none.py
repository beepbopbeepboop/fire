# A `None` returned as `str | None` and added to a set is the None member,
# not the empty string.
def kind_of(v) -> str | None:
    if v > 0:
        return 'p'
    return None


def check(vals):
    kinds = set()
    for v in vals:
        k = kind_of(v)
        kinds.add(k)
    print(None in kinds, len(kinds - {None, 'i'}))
    if None in kinds and (kinds - {None, 'i'}):
        return 'refused'
    return 'ok'


def main():
    print(check([0, 1]))
    print(check([1, 0]))


main()
