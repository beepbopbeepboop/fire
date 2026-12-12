# Rustbench Fire harness main (plan SS6.1): mirror of bench_post.rs.
# run.py concatenates: <case>.py + this file.
#
# Timing is RUNNER-driven, not in-process: compiled-mode clocks
# (time.perf_counter_ns etc.) are unavailable in fire-compiled programs
# (measured 2026-12-12: they return 0 with a warning) -- a gap row for
# the compiler, worked around here. argv: size seed reps. The runner
# calibrates reps per case/profile/size and subtracts a reps=0 baseline
# (process startup + setup). Case provides:
#   setup(size: int, seed: int) and run_batch(inp, reps: int) -> int
import sys as _sys


def _rb_main():
    _args = _sys.argv
    _size = int(_args[1]) if len(_args) > 1 else 1024
    _seed = int(_args[2]) if len(_args) > 2 else 12648430
    _reps = int(_args[3]) if len(_args) > 3 else 0
    _inp = setup(_size, _seed)
    # Correctness checksum from ONE rep: reps-independent (see bench_post.rs).
    _checksum = run_batch(_inp, 1) & 18446744073709551615
    if _reps > 0:
        run_batch(_inp, _reps)
    print(
        "RESULT checksum=%d ns_per_rep=-1.0000 reps=%d allocs_total=-1 bytes_total=-1"
        % (_checksum, _reps)
    )


_rb_main()
