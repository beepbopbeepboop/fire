from math import sqrt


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
        out.append(z & 9007199254740991)
        i = i + 1
    return out


def run_batch(inp, reps):
    s = 0.0
    r = 0
    while r < reps:
        for v in inp:
            s = s + sqrt(float(v))
        r = r + 1
    return int(s)
