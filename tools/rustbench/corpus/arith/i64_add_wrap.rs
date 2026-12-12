type Input = u64;

fn setup(size: u64, _seed: u64) -> Input {
    size
}

fn run_batch(inp: &Input, reps: u64) -> u64 {
    let mut acc: i64 = 0;
    for _ in 0..reps {
        let mut i: i64 = 0;
        while i < *inp as i64 {
            // Non-summable recurrence (bench_post calibration relies on
            // it): a plain sum is closed-formed away by LLVM/gcc.
            let x = i.wrapping_mul(3).wrapping_add(1);
            acc = acc.wrapping_add(x) ^ acc.wrapping_mul(2);
            i += 1;
        }
        acc = std::hint::black_box(acc);
    }
    acc as u64
}
