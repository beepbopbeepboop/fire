def setup(size: UInt64, seed: UInt64) -> List[UInt64]:
    # UInt64 wrapping spelling (mirrors the Rust u64 splitmix64 in
    # bench_pre.rs): the three constants below are written as their
    # signed int64 bit patterns (u64 constant minus 2**64) because a
    # literal above int64max does not fold in the compiler and lowers
    # through the double path (measured). Wrapping UInt64 arithmetic
    # makes the bit patterns -- and hence every value -- identical to
    # the Rust constants.
    var st: UInt64 = seed
    var out: List[UInt64] = []
    var i: UInt64 = 0
    while i < size:
        st = st + -7046029254386353131
        var z: UInt64 = st
        z = (z ^ (z >> 30)) * -4658895280553007687
        z = (z ^ (z >> 27)) * -7723592293110705685
        z = z ^ (z >> 31)
        out.append(z)
        i = i + 1
    return out


def run_batch(inp: List[UInt64], reps: UInt64) -> UInt64:
    # int.bit_count() on a UInt64 element: the annotated local keeps the
    # word unsigned (a bare inp[i] read is a signed int64_t word, whose
    # bit_count would take the magnitude of the NEGATIVE reading).
    var acc: UInt64 = 0
    var r: UInt64 = 0
    var n: UInt64 = len(inp)
    while r < reps:
        var i: UInt64 = 0
        while i < n:
            var v: UInt64 = inp[i]
            acc = acc + v.bit_count()
            i = i + 1
        r = r + 1
    return acc
