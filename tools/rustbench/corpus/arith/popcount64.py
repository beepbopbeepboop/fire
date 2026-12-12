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
        out.append(z)
        i = i + 1
    return out


def run_batch(inp, reps):
    # SWAR popcount: compiled fire has no int.bit_count (gap G6), so
    # this measures the software spelling against rust count_ones.
    acc = 0
    r = 0
    n = len(inp)
    while r < reps:
        idx = 0
        while idx < n:
            v = inp[idx]
            idx = idx + 1
            v = v - ((v >> 1) & 6148914691236517205)
            v = (v & 3689348814741910323) + ((v >> 2) & 3689348814741910323)
            v = (v + (v >> 4)) & 1085102592571150095
            v = v + (v >> 8)
            v = v + (v >> 16)
            v = v + (v >> 32)
            acc = acc + (v & 127)
        r = r + 1
    return acc & 18446744073709551615
