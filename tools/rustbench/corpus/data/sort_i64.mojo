def setup(size: UInt64, seed: UInt64) -> List[Int64]:
    # Typed spelling (mirrors the Rust i64 setup in sort_i64.rs): the
    # splitmix64 runs in wrapping UInt64 locals with the constants
    # spelled as their signed int64 bit patterns (u64 const - 2**64;
    # a literal above int64max does not fold and lowers through the
    # double path -- measured), and each value is appended as Int64(z),
    # the same bit reinterpretation as Rust's `v as i64`. The plain-
    # Python spelling stored every element as an 'I' box (the & mask
    # with a >int64max literal), so the sort compared limbs per compare.
    var st: UInt64 = seed
    var out: List[Int64] = []
    var i: UInt64 = 0
    while i < size:
        st = st + -7046029254386353131
        var z: UInt64 = st
        z = (z ^ (z >> 30)) * -4658895280553007687
        z = (z ^ (z >> 27)) * -7723592293110705685
        z = z ^ (z >> 31)
        out.append(Int64(z))
        i = i + 1
    return out


def run_batch(inp: List[Int64], reps: UInt64) -> UInt64:
    var acc: UInt64 = 0
    var r: UInt64 = 0
    while r < reps:
        var v: List[Int64] = sorted(inp)
        var i: UInt64 = 0
        var n: UInt64 = len(v)
        while i < n:
            acc = acc ^ (UInt64(v[i]) * (i + 1))
            i = i + 1
        r = r + 1
    return acc
