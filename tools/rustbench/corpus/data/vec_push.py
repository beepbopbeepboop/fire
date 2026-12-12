def setup(size, seed):
    return size


def run_batch(inp, reps):
    acc = 0
    r = 0
    while r < reps:
        v = []
        i = 0
        while i < inp:
            v.append(i)
            i = i + 1
        for x in v:
            acc = acc + x
        r = r + 1
    return acc & 18446744073709551615
