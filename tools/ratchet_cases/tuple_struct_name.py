# `Tuple[...]` annotations name a synthesized C struct after a hash of their
# element list; the self-hosted compiler must compute the same name.
def pick(pair: Tuple[int, str]) -> str:
    return pair[1]


def main():
    print(pick((1, 'a')))


main()
