from math import sqrt


def setup(size: UInt64, seed: UInt64) -> List[UInt64]:
    # UInt64 wrapping spelling (mirrors the Rust u64 splitmix64 in
    # bench_pre.rs; signed-bit constants as in index_sum), elements
    # masked to 53 bits so each converts to f64 exactly.
    var st: UInt64 = seed
    var out: List[UInt64] = []
    var i: UInt64 = 0
    while i < size:
        st = st + -7046029254386353131
        var z: UInt64 = st
        z = (z ^ (z >> 30)) * -4658895280553007687
        z = (z ^ (z >> 27)) * -7723592293110705685
        z = z ^ (z >> 31)
        out.append(z & 9007199254740991)
        i = i + 1
    return out


def run_batch(inp: List[UInt64], reps: UInt64) -> UInt64:
    var s: Float64 = 0.0
    var r: UInt64 = 0
    var n: UInt64 = len(inp)
    while r < reps:
        var i: UInt64 = 0
        while i < n:
            s = s + sqrt(Float64(inp[i]))
            i = i + 1
        r = r + 1
    return UInt64(s)
