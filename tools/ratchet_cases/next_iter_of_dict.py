# `next(iter(d))` on a dict is its first key; it had no lowering.
def first(d):
    return next(iter(d), None)


def main():
    d = {}
    d["b"] = 1
    d["a"] = 2
    print(next(iter(d)), next(iter(d), "none"), next(iter({"x": 1}.keys())))
    e = {1: 2}
    print(next(iter(e)))
    print(next(iter(e.items())), next(iter(d.values()), 0))


main()
