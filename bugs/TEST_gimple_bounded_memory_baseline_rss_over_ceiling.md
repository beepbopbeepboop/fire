# Eight `test_gimple_bounded_memory` rows fail on a 3 MB baseline RSS, not a leak

`test_gimple_runner.py` run on this tree reports 820 passed, 8 failed (plus one
driver-coverage `ERR` fixed separately). Every failure is the same shape:

```
FAIL  gimple_str_of_container_repr_is_released: stdout '1800000\n'
      (want '1800000\n'), peak RSS 3.3 MB (limit 3)
```

The rows are:

- `gimple_printed_container_repr_is_released`
- `gimple_str_of_container_repr_is_released`
- `gimple_repr_of_container_repr_is_released`
- `gimple_fstring_interpolated_container_is_released`
- `gimple_fstring_two_interpolated_containers_are_released`
- `gimple_percent_s_of_container_repr_is_released`
- `gimple_percent_keyed_of_dict_repr_is_released`
- `gimple_a_literal_and_an_identity_are_not_freed`

All stdout answers match CPython, and the peak is flat at 3.3-3.4 MB rather
than growing with the 200000-iteration loop, so the leak the rows guard against
is NOT present; the process's baseline RSS on this host is simply above the
row's 3 MB ceiling (the row's comment records a 1.69 MB expectation).

Measured on HEAD (`d0066f82e`) runtime, not the working tree's:
compiling the `print(xs)` program from `gimple_printed_container_repr_is_released`
against `git show HEAD:runtime/fire_runtime.c` and running it under
`MallocScribble=1 /usr/bin/time -l` gives `maximum resident set size 3506176`
(3.34 MB), identical to the working tree's runtime (same binary RSS, 304-byte
text-size delta). `resource.getrusage(RUSAGE_CHILDREN).ru_maxrss` in the test's
probe reports the same ~3.3 MB.

## Next step

Re-measure the baseline RSS of a minimal compiled program on this host. If it
is ~3.3 MB with `MallocScribble=1`, raise these rows' 3 MB ceiling to a value
that keeps the leak/no-leak separation (the row comments say the leak is
~16.4 B/iteration, ~4.9 MB at 200000 iterations, so 4 MB would still separate
them on a 3.3 MB baseline; or reduce baseline with a smaller/static runtime).
Do not weaken the stdout check. No code fix is needed in the leak paths.
