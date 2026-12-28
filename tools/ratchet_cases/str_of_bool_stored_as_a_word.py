def mangle(args: dict) -> str:
    return '_'.join(f"{k}={v}" for k, v in args.items())


def spell(names: list, flags: list, mut: bool):
    out = []
    for nm in names:
        out.append(str(mut) if nm in flags else 'ImmOrigin')
    print(mangle(dict(zip(names, out))))


def main():
    spell(["mut", "origin"], ["mut"], False)
    spell(["mut", "origin"], ["mut"], True)


main()
