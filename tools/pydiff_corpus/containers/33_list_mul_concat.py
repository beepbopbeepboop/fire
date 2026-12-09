def main():
    a = [0] * 3
    print(a)
    b = [None, ""] * 2
    print(b)
    c = [1, 2] + [3]
    print(c)
    print([] + [])
    print([1] * 0)
    print([1] * -2)
    print(["x"] * 2 + ["y"])
    # A `+` whose row-less side is all-int: the all-'i' row invariant stores no
    # row, so each of its slots is derived from the value with prior 'i' — a 0
    # is the integer 0, not the None the OTHER side's row would spell.
    print([0] + [None])
    print([0] + ["a"])
    print([0, 1] + [None])
    print(["a"] + [0])
    print([0] + [1.5])
    grid = [[0] * 2] * 2
    grid[0][0] = 9
    print(grid)
    fixed = [[0] * 2 for _ in range(2)]
    fixed[0][0] = 9
    print(fixed)
    d = [False] * 2
    print(d)
    s = [1, 2] * 2 + [3] * 1
    print(s, len(s))
    print(c + c == c * 2)
    print(len([0] * 1000))
    print(sum([2] * 5))


main()
