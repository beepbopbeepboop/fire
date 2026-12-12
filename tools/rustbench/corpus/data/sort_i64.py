def setup(size, seed):
    st = seed
    out = []
    i = 0
    while i < size:
        st = (st + 11400714819323198485) & 18446744073709551615
        z = st
        z = ((z ^ (z >> 30)) * 13787848793156543929) & 18446744073709551615
        z = ((z ^ (z >> 27)) * 10723151780598845931) & 18446744073709551615
        z = z ^ (z >> 31)
        if z >= 9223372036854775808:
            z = z - 18446744073709551616
        out.append(z)
        i = i + 1
    return out


def run_batch(inp, reps):
    acc = 0
    r = 0
    while r < reps:
        v = sorted(inp)
        i = 0
        while i < len(v):
            acc = acc ^ ((v[i] & 18446744073709551615) * (i + 1))
            i = i + 1
        r = r + 1
    return acc & 18446744073709551615
