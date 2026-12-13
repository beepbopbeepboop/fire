def setup(size: UInt64, seed: UInt64) -> UInt64:
    return size


def run_batch(inp: UInt64, reps: UInt64) -> UInt64:
    # Typed spelling (mirrors the Rust Vec<u64> in vec_push.rs): the
    # plain-Python spelling dispatched mojo_list_append_kinded (kind
    # bookkeeping per push) and the untyped element read; the typed
    # List[UInt64] dispatches mojo_list_append_int + get_int.
    var acc: UInt64 = 0
    var r: UInt64 = 0
    while r < reps:
        var v: List[UInt64] = []
        var i: UInt64 = 0
        while i < inp:
            v.append(i)
            i = i + 1
        for x in v:
            acc = acc + x
        r = r + 1
    return acc
