# GATE run-budget: a test file landed after the strict pin with two wall-bounded runs, so `--check-tree` is red on master

The strict tree-wide run-budget pin landed on 2026-12-12 (`4c25d0e55`, with
`64d5d7d9c` deleting the `part23-part10` doc). Its census was 0 then. On master
today it is 2, both in a test file added later, so `exec-budget-check` (a plain
`check`-bucket member, no marker) fails and the everyday gate is red.

This is the outstanding piece of the part23-part10 acceptance. The rescue
branch `work/bug-gate-run-wall-budget-still-load-reac` (3 commits, worktree
`work-10731`) is already superseded by `4c25d0e55` and carries nothing this
needs: its `RUN_BUDGET_RESIDUE` ratchet is exactly what that commit removed.

## What I ran, and what it showed

```
$ python3 exec_budget.py --check-tree
test_formal_elf_runtime_run.py:134: subprocess.run(timeout=RUN_TIMEOUT_S)
test_formal_elf_runtime_run.py:339: subprocess.run(timeout=RUN_TIMEOUT_S)
2 wall `timeout=` site(s) in 1 file(s)
[exit 1]

$ python3 exec_budget.py --census --run-budget
   2  test_formal_elf_runtime_run.py
2 wall `timeout=` site(s) in 1 file(s)

$ python3 test_exec_budget_stdin.py        # under tools/memslot.py --gb 8
Ran 21 tests ... FAILED (failures=1)
FAIL: test_this_tree_is_at_zero
  AssertionError: 1 != 0 : test_formal_elf_runtime_run.py:134: ...
```

`test_gpu_offload_validation_nvidia_ptx_endtoend.py` and every other file the
pin walks are clean; `test_gpu...py` runs 4 tests OK (1 CUDA skip).

## Root cause

`test_formal_elf_runtime_run.py` was added by `6f3f0f0af` (2026-12-12) and
rewritten by `e78b63a2a` / `182972f06` (2026-12-13 17:48), i.e. after the
campaign's census reached 0. It runs two children with `timeout=RUN_TIMEOUT_S`
(`RUN_TIMEOUT_S = 60`, line 83), and `RUN_TIMEOUT_S` is a name in
`exec_budget.RUN_BUDGET_NAMES`:

- line 134 (the `timeout=` keyword is on 135): the CPython twin oracle,
  `subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=RUN_TIMEOUT_S)`;
- line 339 (the keyword is on 340): the built ELF image,
  `subprocess.run([r["path"]], capture_output=True, timeout=RUN_TIMEOUT_S)`.

The pin prints the CALL's first line (`node.lineno`), which is why it says 134
and 339 while `grep -n` finds the keyword on 135 and 340.

Both are RUNS, so the census is correct to count them. The file also lacks the
per-file `test_every_run_is_cpu_bounded` pin the converted test files carry, so
nothing inside the file forced the conversion when it was written.

## Why this doc and not a fix here

The file is the execution half of `bug:FORMAL_elf_runtime_not_built` and is
under a LIVE external claim: `a20n195-formal-elf-runtime-not-built` holds
`bug:FORMAL_elf_runtime_not_built` (started 2026-12-13 20:13, live until
2026-12-14 20:13). Its own part doc `FORMAL_elf_runtime_not_built-part4-part2-
part2-part1` was last held by `a20-formal-elf-runtime-not-built-part4`
(exited-ok PARTIAL). Editing the file from here would be working inside another
lane's claim (worker rule 5), so the conversion below is filed for that owner.

## Exact fix (mirror `test_formal_os.py`, the converted sibling)

1. After `sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))`, add

   ```python
   from exec_budget import BudgetExceeded, run_captured, wall_run_lines  # noqa: E402
   ```

2. `expected_exit` (line ~134):

   ```python
   p = run_captured([sys.executable, path], text=True)
   ```

   There is no `except` at that site today, so a breach propagates exactly as
   the old `TimeoutExpired` did; no behaviour change beyond the bound.

3. The image run (line ~339):

   ```python
   try:
       p = run_captured([r["path"]], text=False)
   except BudgetExceeded as e:
       check(False, f'{name}: the image runs to completion within the '
             'budget', f'{e}')
       continue
   except OSError as e:
       check(False, f'{name}: the image can be executed', str(e))
       continue
   ```

   `text=False` keeps `p.stderr` as bytes, which the existing
   `p.stderr.decode('utf-8', 'replace')` needs. `run_captured` applies
   `RUN_CPU_BUDGET_S` (10 s CPU against an image that executes in
   milliseconds) and a wall backstop, which is the same bound `test_formal_os.py`
   uses for its image runs.

4. Delete `RUN_TIMEOUT_S = 60` (line 83); it has no other use after step 3.

5. Add the file's own pin, the shape the other converted files use:

   ```python
   def test_every_run_is_cpu_bounded():
       wall = wall_run_lines(__file__)
       check(not wall, 'every run is CPU-bounded',
             f'wall timeout= at line(s) {wall}; route the run through run_captured')
   ```

## Test that fails before the fix and passes after

- `python3 exec_budget.py --check-tree`: rc 1 (2 sites) before, rc 0 after.
- `python3 test_exec_budget_stdin.py`: `test_this_tree_is_at_zero` fails (1 !=
  0) before, file runs 21/21 after.

The census is a static AST walk, so the red reproduces on every host; the
image-run path itself is SKIP on a non-ELF host by design, which does not
matter to the pin.

## Next step

The FORMAL ELF owner applies the conversion above (or the run-budget lane does,
once the claim is released). The pin returns to green and the everyday gate
stops failing on this file. Do not add a `STALE_PER_CHILD_BUDGETS` row for it:
that ratchet is for numeric `timeout=` literals, and these are name-classified
run budgets the census already sees.
