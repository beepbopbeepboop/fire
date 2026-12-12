type Input = u64;

fn setup(size: u64, _seed: u64) -> Input {
    size
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    const MASK: u64 = (1u64 << 62) - 1;
    let mut acc: u64 = 0;
    for _ in 0..reps {
        let mut i: u64 = 0;
        while i < *inp {
            // Non-summable recurrence (bench_post calibration relies on
            // it): a plain sum is closed-formed away by LLVM/gcc.
            // Masked to 62 bits so every intermediate stays in i64
            // range on the fire side (see case .toml note).
            let x = i.wrapping_mul(3).wrapping_add(1);
            acc = (acc.wrapping_add(x) ^ acc.wrapping_mul(2)) & MASK;
            i += 1;
        }
        acc = std::hint::black_box(acc);
    }
    acc
}
