def setup(size, seed):
    return size


def run_batch(n, reps):
    # Wrapping i64 spelling: the compiler's whole-function census
    # (CODEGEN_int64_loop_accumulator, fixed) proves every store of these
    # annotated locals fw-preserving, so each op is native C; overflow
    # wraps exactly like the Rust wrapping_* ops.
    var acc: Int64 = 0
    var r: Int64 = 0
    while r < reps:
        var i: Int64 = 0
        while i < n:
            x = i * 3 + 1
            acc = (acc + x) ^ (acc * 2)
            i = i + 1
        r = r + 1
    return acc
