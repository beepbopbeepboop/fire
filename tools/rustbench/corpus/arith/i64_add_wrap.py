def setup(size, seed):
    return size


def run_batch(n, reps):
    # Explicit 62-bit mask spelling. Full 64-bit wrapping needs the
    # masked form to stay plain-word (bugs/..._rebound_to_guessed_
    # int64_local.md at >=2^63 intermediates, and G7 no native
    # wrapping accumulator spelling).
    acc = 0
    r = 0
    while r < reps:
        i = 0
        while i < n:
            x = i * 3 + 1
            acc = ((acc + x) ^ (acc * 2)) & 4611686018427387903
            i = i + 1
        r = r + 1
    return acc
