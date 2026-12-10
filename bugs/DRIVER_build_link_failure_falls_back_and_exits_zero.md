# DRIVER: `fire.py build` reports "Built" and exits 0 after its own link fails

## What was run (on master f66574ae7 and its ancestor b92f324c5)

    printf 'def main():\n    print(1)\n\n\nmain()\n' > .tmp/hello.mojo
    python3 tools/memslot.py --gb 8 -- python3 fire.py build -o .tmp/no_such_dir/hello .tmp/hello.mojo
    echo $?

## What was seen

    link failed: ld: open() failed, errno=2 (No such file or directory) for '.../.tmp/no_such_dir/hello'
    collect2: error: ld returned 1 exit status

    Built: .tmp/no_such_dir/hello
    exit 0

The primary link failed, the failure was printed, and the build still
reported success with exit status 0.

## Mechanism

1. `driver._build` (`driver.py:115`) prints `link failed:` and returns False.
   `compile_program` then does `return None` (`driver.py:383`).
2. `fire.py` (~line 1994-2010, the `build` branch) treats `rc is None` as a
   reason to fall back to `build_executable(...)`. That second pipeline links
   the same output path, succeeds, prints `Built:` (`fire.py:1571`), and
   `rc = 0 if success else 1` gives exit 0.

So a failure of the primary pipeline is masked by a successful run of a
different pipeline. The `--sanitize` branch right next to it already refuses
this exact fallback ("falling back would answer an ASan request with a plain
binary, which is the silent-wrong-answer shape"); the non-sanitize branch does
not apply the same rule.

## Expected

- A link failure is a failed build: exit non-zero, no `Built:` line.
- Or, if the fallback is deliberate for some link failures, it must say so
  (the primary failure printed as a diagnostic, not a `link failed` line
  followed by success) and the reason must be pinned by a test.
- Missing output directory: either `build` creates it, or it fails before
  linking with a message naming the directory.

## Why it matters

The integrator and the swarm read `Built:` plus exit 0 as a green build. Any
binary produced by the fallback comes from a different pipeline than the one
the user asked for, and the primary failure is visible only in scrollback.

## Next step

1. Read `fire.py` `build` branch around the `rc is None` fallback and decide
   whether it may apply to a link failure (compare the `--sanitize` rule).
2. Make a link failure from `compile_program` exit non-zero, or make the
   fallback print the primary failure as a failure.
3. Pin with a test: `fire.py build -o <missing dir>/x hello.mojo` must not
   exit 0 and must not print `Built:` (add next to the existing `build` tests
   in `test_*.py`, a case that is cheap: one `print(1)` program).

Found while rescuing `work/bug-mid-compile-fail-tools-c-analyzer-c-1485`
(task `fix-rescue-compile-fail-tools-c-analyzer-c-common-scriptutil`).
