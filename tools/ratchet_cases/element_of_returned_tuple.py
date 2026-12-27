def lower_pairs(args: list) -> tuple:
    out: list = []
    kinds: list = []
    for a in args:
        out.append(('int64_t', str(a)))
        kinds.append('pos')
    return out, kinds


def use(args: list, spread: bool) -> str:
    if spread:
        pairs = []
    else:
        got = lower_pairs(args)
        pairs = got[0]
    ap: list = pairs[0]
    t = ap[0]
    v = ap[1]
    return f"({t}){v}"


def main():
    print(use([3], False))
    print(use([7], False))


main()
