SPLIT: GATE_run_wall_budget_still_load_reachable-part1, GATE_run_wall_budget_still_load_reachable-part2, GATE_run_wall_budget_still_load_reachable-part3, GATE_run_wall_budget_still_load_reachable-part4, GATE_run_wall_budget_still_load_reachable-part5, GATE_run_wall_budget_still_load_reachable-part6, GATE_run_wall_budget_still_load_reachable-part7, GATE_run_wall_budget_still_load_reachable-part8, GATE_run_wall_budget_still_load_reachable-part9, GATE_run_wall_budget_still_load_reachable-part10, GATE_run_wall_budget_still_load_reachable-part11, GATE_run_wall_budget_still_load_reachable-part12, GATE_run_wall_budget_still_load_reachable-part13, GATE_run_wall_budget_still_load_reachable-part14, GATE_run_wall_budget_still_load_reachable-part15, GATE_run_wall_budget_still_load_reachable-part16, GATE_run_wall_budget_still_load_reachable-part17, GATE_run_wall_budget_still_load_reachable-part18, GATE_run_wall_budget_still_load_reachable-part19, GATE_run_wall_budget_still_load_reachable-part20, GATE_run_wall_budget_still_load_reachable-part21, GATE_run_wall_budget_still_load_reachable-part22, GATE_run_wall_budget_still_load_reachable-part23

# GATE: a run bounded by wall clock is still reachable by gate load

**Filed 2026-12-09 by worker `bug-gate-runner-2`, after fixing the `runner`
instance.** This is the residual class, not the `runner` bug (whose doc was
deleted by its fix: `31656bd54`, `86da920f4`).

## What I ran and saw

The full gate at `8676ef1bd6` reported `runner`'s `test_simple_mojo` as
`timed out after 120 seconds`; that program runs in 0.15 s and the job passed
17/17 alone in 102 s. The budget that fired was `exec_budget.RUN_TIMEOUT_S`
(120 s), a wall clock. The same gate ran `runner` for 726 s against 102 s
healthy, and `pydiff-ratchet` 1373 s / `runtimediff` 21:48, so the whole timing
table moves with the box's load (96/96 GB reserved, 18 whole-closure compiles
at once). A wall budget is a claim about the machine as well as the program,
and no constant chosen from healthy-machine numbers is a bound on how bad the
load can get.

`runner` no longer has this problem: `exec_budget.run_program` bounds a child
by `RLIMIT_CPU` (a starved child cannot reach it, a spinning one does) and
keeps the wall clock only as a backstop for a child that consumes no CPU at
all. See `exec_budget.py`'s section "the RUN bound that load cannot reach".

**Still on a wall clock:** 183 files reference `RUN_TIMEOUT_S`/`RUN_TIMEOUT`
(611 call sites), 124 of them through `exec_budget`. Any of them can be the
next `runner`: same symptom (a `timed out after N seconds` FAIL from
`subprocess`), same wrong verdict (a machine fact printed as a compile bug),
and it will look like a regression in whatever module that suite covers.

## Expected

A run bound that separates the two states a harness has to tell apart:

* a child that is alive but not scheduled (starved) is a fact about the
  machine and must not fail the test, whatever the machine's load;
* a child that is spinning is a verdict on the image and must fail quickly.

CPU time is the axis that separates them; see `run_program` and its three
self-tests in `test_runner.py` (a `SIGSTOP`ped child passes, a spinner is
caught by CPU in ~1 s, a blocked child is stopped by the wall backstop).

## Exact next step

Per suite, not tree-wide, because the CPU budget must be sized from that
suite's own worst healthy case (a compiled snippet is 0.01-0.15 s; a formal
hostmod run is not):

1. Pick a suite that runs compiled images (`modcache`, `gimplegenerators`,
   `gimple-async-runner`, the pydiff corpora, the formal hostmods).
2. Time its slowest healthy execution on an idle box. Set `cpu_s` to ~100x
   that, and a `wall_s` backstop above the worst load the gate has shown for
   that job and below its job timeout.
3. Replace the `subprocess.run(..., timeout=RUN_TIMEOUT)` call sites with
   `exec_budget.run_program(...)`; the failure message then says which bound
   fired and whether it is a verdict on the image or on the machine.
4. Do NOT "fix" it by raising `RUN_TIMEOUT_S` globally: that trades every
   suite's wedge detection for a larger guess about the machine's load.

Separately, the gate's own oversubscription (memslot bounds memory, not CPU;
`-j18` plus fanout children can be more runnable processes than cores) is
nobody's lane yet. Until that is bounded, every wall-clock budget in the tree
is a load-reachability bet; the CPU-bound run is the local answer.

## Status (2026-12-10, second round)

**Partial, still open. Three suites now CPU-bounded.**

Landed this round:

* `exec_budget.run_captured(argv, *, env, cwd, cpu_s, wall_s, subject)` is the
  one place a run is captured under the CPU bound and returned as a
  `subprocess.CompletedProcess` with decoded streams. It replaces the local
  `run_bounded` that `test_formal_argparse.py` had, so there is one helper and
  not two.
* `test_formal_imports.py` (suite `formal-imports`): all 5 wall run sites
  (`RUN_TIMEOUT_S` on `subprocess.run`, the CPython oracle, and the `git`
  reference read) now go through `run_captured`. Pin
  `test_every_run_is_cpu_bounded`, registered in `TESTS`. Measured: HEAD's file
  has 5 wall run sites (AST, lines 242, 2855, 2911, 4525, 5510); the worktree
  has 0, and the pin reports PASS.
* `python3 test_formal_imports.py` under `memslot --gb 8`: PASS=82 FAIL=14.
  Those 14 are build and classification assertions on the formal backend, and
  `test_formal_time.py`'s stale closure row, not run timeouts. Not measured
  against HEAD in this round, so they are recorded as pre-existing by
  inspection, not by baseline run.
* `test_formal_argparse.py` still 11/0 after the helper moved (peak under
  `memslot --gb 8`).

Remaining, AST count at HEAD + this round (`timeout=RUN_TIMEOUT_S`/`RUN_TIMEOUT`
keyword, any call): **360 sites across 162 files.** Largest:

    test_gimple.py                          59
    test_gimple_generator_runner.py         12   (suite gimplegenerators; gate-claimed)
    test_gimple_runner.py                   11   (suite gimplerunner; SUITE_gimplerunner claimed)
    test_formal_run.py                      10
    test_formal_os.py                        7
    test_formal_admitted.py                  4
    test_formal_bracketed_method_field_set.py 4
    test_link_mode.py                        4

Not wall-bounded at all (a separate gap, not counted above): unbounded
`subprocess.run(["otool", ...])`, `codesign`, and `Popen` sites in
`test_formal_imports.py` that have no `timeout=`. Those are short host tools,
not compiled images, but a wedged one has no bound either.

Next step: convert the next file in the list above, then the rest, each sized
from its own worst healthy case. Then the tree-wide pin.


### Third round (2026-12-10): `test_link_mode.py` converted, shared pin walker

Landed:

* `exec_budget.wall_timeout_lines(tree, exempt=NON_RUN_BUDGET_NAMES)` is the
  one AST walk behind the per-file pins: the line numbers of every call that
  passes a wall `timeout=` (a bare name in `exempt`, i.e. a compile/link
  budget, is not counted). `test_formal_argparse.py`'s pin now calls it
  instead of its own copy of the walk.
* `test_link_mode.py` (suite `linkmode`): all 4 wall run sites (the linked
  program twice, the CPython baseline, and one more linked-program run) now go
  through `run_captured`. Pin `test_every_run_is_cpu_bounded` registered in
  `CASES`. The walk on HEAD's file returns lines `[74, 104, 2690, 2945]` (FAIL);
  the worktree returns `[]` (PASS).
* Measured, quick tests only: `python3 test_link_mode.py` under
  `memslot --gb 8`: 66 passed, 0 failed, peak 0.9 GB. `python3
  test_formal_argparse.py` under the same: 11/0, peak 0.7 GB.

Not done, and the reason the doc stays: the tree-wide pin is not yet green.
`wall_timeout_lines` over `test_*.py` and `tools/*.py` finds 685 `timeout=`
keywords in 304 files, a broader count than the run-only count above because
it also catches waits and any non-named budget. Largest, for the next session:
`test_gimple.py` 59, `test_gimple_runner.py` 20 (`gimplerunner`, claimed),
`test_formal_core_hostmods.py` 17, `tools/suite.py` 16 (the suite's own job
timeouts; review before converting), `test_gimple_generator_runner.py` 12
(`gimplegenerators`, claimed), `test_module_globals_compiled.py` 10,
`test_formal_run.py` 10, `test_metal_codegen.py` 9. Files whose run sites are
claimed by another gate lane (`formal-os`, `formal-time`, the `gimple*` suites)
were left alone. `test_formal_imports.py`'s pin keeps its own
`wait()`-exempting rule and was not switched to the shared walk, for that
reason.

### Fourth round (2026-12-10): four suites, and `run_captured` in BYTES too

Landed:

* `exec_budget.run_captured(..., text=False)` keeps both streams as BYTES, the
  way `subprocess.run(text=False)` does, so a row that decodes a stream ITSELF
  can move under the CPU bound. That row is `test_formal_run.py`'s
  invalid-UTF-8 `write` case: `text=True` decodes with `'replace'`, which
  substitutes U+FFFD for exactly the byte that case exists to find, so the
  conversion had to preserve the policy and not just the return type.
  `test_runner.py` pins both policies in
  `budget_run_captured_returns_the_subprocess_shape` (the 22nd harness case).
* `SWEEP_TIMEOUT_S` joined `NON_RUN_BUDGET_NAMES`: it bounds a whole-tree
  compile (the stdlib sweep), so the pin must not read a call carrying it as a
  run site.
* `python3 exec_budget.py --census [--run-budget] [--sites]` is the campaign's
  census, built on the same AST walk (`wall_timeout_sites`) the per-file pins
  use. Every earlier round recounted the tree by hand and this doc carries three
  different totals for that reason. At this commit the broad walk is **660 wall
  `timeout=` sites in 299 files** and the run-budget-named subset -- the
  tree-wide pin's definition, see below -- is **346 in 161 files**.

Suites converted this round, each with its own `test_every_run_is_cpu_bounded`
(HEAD = the shared walk over the file before this round, worktree = after):

| file | suite | run sites | the walk, HEAD -> worktree | measured |
|---|---|---|---|---|
| `test_module_cache.py` | `modcache` (check, gate) | 6 | `[72, 1460, 1527, 1534, 1618, 1621]` -> `[]` | 189/0 before, 190/0 after (the pin); 1.1 GB / 435 s before, 0.5 GB / 94 s after (load differs; neither bound fired) |
| `test_formal_run.py` | `formal-run` (proofs) | 10 | `[5795, 16483, 16647, 16759, 16852, 16928, 16970, 16982, 20573, 20588]` -> `[]` | 1352 PASS / **11 FAIL** before, 1353 PASS / the same 11 after (the extra PASS is the pin; the failure lines are byte-identical), 770 s / 1.2 GB before, 854 s / 1.0 GB after |
| `test_comptime_parity.py` | `comptime-parity` (proofs) | 3 | `[86, 114, 136]` -> `[]` | 9/9 checks before and after, 5.3 s, 0.1 GB |
| `test_formal_bracketed_method_field_set.py` | `formal-bracketed-method-field-set` (check) | 4 | `[1257, 1283, 1384, 1416]` -> `[]` | 26/0 before, 27/0 after (the pin), 5.5 s, 0.2 GB |

The compiles in those files were left alone, and deliberately: `modcache`'s
four `fire.py build` children and its `--dump-full` keep `COMPILE_TIMEOUT_S` /
`SWEEP_TIMEOUT_S`, and the formal files keep `BUILD_TIMEOUT`. A compile is a
wall budget on purpose (gcc cannot be CPU-starved into a wedge), which is the
same line `NON_RUN_BUDGET_NAMES` draws for the pins.

`test_formal_run.py` also catches `BudgetExceeded` explicitly around each case
(beside the existing `subprocess.TimeoutExpired`, which is still what a BUILD
raises), so a wedge prints the bound's own message -- "burned 10s of CPU without
finishing ... that is a wedge, not load" -- instead of a bare traceback.

Its 11 red cases are PRE-EXISTING and not from this conversion: the same eleven
names, with byte-identical failure lines, fail on HEAD's file and on the
converted one (`formal-run` is in `proofs` only, so they do not reach the gate).
They are a codegen backlog -- three arm64 `float_of_*` builds, two stale
"refusal" rows that now build, a comprehension/site-refusal wording mismatch, an
x86_64 SIGSEGV in `byref_cross_module_one_field_mutator`, and three more -- and
they are recorded here rather than filed as a new doc because the formal lane
already has 31 documents and this round did not determine whether any of the 11
is one of them. Whoever owns that lane should sweep them; this round measured
that the run-budget conversion changed none of them.

#### The tree-wide pin's definition, before anyone counts again

The tracked number is the **run-budget-named** sites, not every `timeout=`
keyword. `tools/suite.py`'s job timeouts are wall clocks on purpose (the
harness's own last resort), `test_memslot.py`'s are lock waits, and
`wall_timeout_lines` counts those too. So the tree-wide pin is a name-based
walk -- a call whose `timeout=` value's last component is in `RUN_BUDGET_NAMES`
-- composed with `test_suite.py`'s existing `STALE_PER_CHILD_BUDGETS` ratchet,
which already owns the sites that spell their budget as a number. That split is
what makes the pin checkable without a subprocess-vs-wait classifier: the
budget's NAME is the file's statement that the child is a program.
`exec_budget.py --census --run-budget` is that walk.

Remaining after this round, largest first (`--census --run-budget`):

    test_gimple.py                          59   (suite `gimple`; claimed)
    test_gimple_generator_runner.py         12   (`gimplegenerators`; claimed)
    test_gimple_runner.py                   11   (`gimplerunner`; claimed)
    test_formal_os.py                        7   (`formal-os`; claimed)
    test_formal_admitted.py                  4   (`formal-admitted`; claimed)
    test_casesgen_analyzer_p3p2_regressions_build.py 3
    test_casesgen_dataclass_ctor_literal_union_build.py 3
    test_formal_core_hostmods.py             3
    test_formal_dylib.py                     3   (`formal-dylib`)
    test_formal_interop.py                   3
    test_formal_monomorph.py                 3
    test_formal_optional.py                  3   (`formal-optional`; claimed)
    test_formal_returned_frame.py            3
    test_formal_sweep.py                     3
    ... then 2s and 1s, 161 files in all.

The claimed rows are the blocker for the tree-wide pin going green, not for this
campaign's method: each name above is a suite whose files another lane is
editing, and converting a file under another lane's uncommitted edits is how a
merge conflict becomes a silent revert of one side's conversion. The passed
files (`modcache` and `linkmode` in `check`, this round's two formal suites) are
the ones no other worker claimed.

Next step: `test_formal_core_hostmods.py` (3 named run sites, 17 on the broad
walk) and then the `test_formal_*` 3s, each with its pin and a measured run;
the claimed rows land when their lanes do.

### First round (earlier 2026-12-10)

**Two suites converted (`gimple-async-runner`, `formal-argparse`), the rest still open.**

Landed:

* `exec_budget.run_program` takes `pass_fds=`, forwarded to `Popen`, and an
  `on_start` that raises now kills the child rather than leaving it running.
  Both are needed to run the socket-driven async rows through the CPU-bounded
  path (the child must inherit an fd, and a delayed write has to happen after
  the child is live and before it is waited on).
* `test_gimple_async_runner.py` (suite `gimple-async-runner`): all 7 run sites
  that passed `timeout=RUN_TIMEOUT_S` to `subprocess.run` / `communicate` now
  go through `run_program`. Its header comment says so.
* Regression pin `_run_children_are_cpu_bounded` in that file. It walks the
  file's own AST and fails on any call passing a run budget as a wall
  `timeout=`. Measured: HEAD version 7 sites (FAIL), worktree 0 (PASS).

* `test_formal_argparse.py` (suite `formal-argparse`): all 6 child runs (the
  compiled argparse images and the CPython oracle) go through a local
  `run_bounded` -> `exec_budget.run_program`, which returns the same
  `CompletedProcess` shape so no assertion changed. Pin
  `test_every_run_is_cpu_bounded` (AST walk; the only wall `timeout=` allowed is
  `COMPILE_TIMEOUT_S`). Measured: the pin on HEAD's file reports 6 wall run
  sites (FAIL); the worktree reports 0. `python3 test_formal_argparse.py`
  under `memslot --gb 8`: 11 PASS, 0 FAIL, peak 0.7 GB.

Still open (AST count, `timeout=RUN_TIMEOUT_S`/`RUN_TIMEOUT` as a keyword,
recounted 2026-12-10 after the argparse conversion): 365 sites across 163
files. The largest:

    test_gimple.py                          59
    test_gimple_generator_runner.py         12   (suite gimplegenerators; gate-claimed, not touched)
    test_gimple_runner.py                   11   (suite gimplerunner)
    test_formal_run.py                      10
    test_formal_os.py                        7
    test_formal_imports.py                   5
    test_formal_admitted.py                  4

Each file must be sized from its own healthy worst case (the CPU budget is
still the shared `RUN_CPU_BUDGET_S`, 10 s, which the async rows fit with a wide
margin, but has not been measured per suite on an idle box).

Measured on the same tree: two runs of `test_gimple_async_runner.py`. The
run that finished 41/0 is the one this commit describes. The other 39/2 run
(its process started after the edit) failed two rows that are not run
timeouts: `three_level_composition_chain_timing_is_additive` measured 86 s
against a `[0.05, 1.5]` s window, and `await_forward_reference_now_supported_
via_second_pass` measured 57 s against `[0.045, 1.0]` s. Those rows assert
an ELAPSED WALL WINDOW of their own, so converting the run to `run_program`
does not make them load-proof. They are the same defect in a second place:
the upper bound of a timing assertion is a claim about the machine. Not fixed
here; the next step for those rows is to assert the timer's lower bound
(the await really suspended) and drop the load-sensitive upper bound, or
bound it by CPU time. Recorded so the next session does not read a red there
as a compile bug.

### Seventh round (2026-12-10): `test_formal_interop.py` (suite `formal-interop`)

Landed:

* `test_formal_interop.py`: its 3 run sites (the C client built against each
  library, the x86-64 interpreter probe in `x86_64_python`, and the ctypes
  client) now go through `exec_budget.run_captured`. The link of the C client
  keeps `LINK_TIMEOUT_S` (a compile/link is a wall budget on purpose).
* Pin `test_every_run_is_cpu_bounded` (first entry in `TESTS`), the same AST
  walk as the other per-file pins. HEAD's file: `wall_timeout_lines` returns
  `[884, 1110, 1134]` (FAIL). This tree: `[]` (PASS).

Measured (quick tests only, `memslot --gb 8`): `python3 test_formal_interop.py`
PASS=9 FAIL=0, peak 0.2 GB, 7 s. Both the C-client and ctypes-client run paths
executed for arm64 and x86_64 (the file reports `libraries: arm64, x86_64`).

Tree-wide count not recounted this round; the previous round's figure was 340
run-budget sites in 159 files, and this file accounts for three of them. Next
unclaimed candidates, same conversion plus pin: `test_formal_monomorph.py`,
`test_formal_returned_frame.py`, `test_formal_sweep.py`.

### Ninth round (2026-12-10): `test_formal_returned_frame.py` (suite `formal-returned-frame`)

Landed:

* `test_formal_returned_frame.py`: its 3 image/oracle runs (`run_cpython`, and
  the image runs in `run_diff_case` and `run_case`) now go through
  `exec_budget.run_captured` at the default `RUN_CPU_BUDGET_S`. The local
  `RUN_TIMEOUT = 60` is gone (no importer used it). Its `fire.py` build keeps
  `BUILD_TIMEOUT` (a compile is a wall budget on purpose). `main` now catches
  `BudgetExceeded` explicitly, so a wedge prints the bound's own message.
* Pin `check_every_run_is_cpu_bounded`, run by `main` beside the two existing
  structural checks (it is not a `TESTS` table; this file has none). HEAD's
  file: `wall_timeout_lines` returns `[1652, 1704, 1747]` (FAIL). This tree:
  `[]` (PASS).

Measured (quick, `memslot --gb 8`): the pin PASS; `returned_frame_three_fields`
(`ok` mode: CPython oracle plus both backends' images) PASS, peak 0.2 GB;
`received_frame_handed_back_through_a_specialized_parameter` (differential
mode) PASS, peak 0.1 GB. The HEAD file's verdicts were not re-run for these two
cases; the conversion changes only the bound on the child, and both cases
passed on the converted file.

Tree-wide count after this round (`exec_budget.py --census --run-budget`):
**331 run-budget sites in 156 files** (was 334 in 157).

Next step, unchanged: `test_formal_sweep.py` (3 named run sites, the same
conversion plus its pin). The tree-wide pin still waits on the claimed `gimple*`
/ `formal-os` / `formal-admitted` / `formal-optional` files, which other lanes
own.

### Tenth round (2026-12-10): `test_formal_sweep.py` (suite `formal-sweep`)

Landed:

* `test_formal_sweep.py`: its 3 run sites now go through
  `exec_budget.run_captured` at the default `RUN_CPU_BUDGET_S`: the `codesign`
  and image run in `TestDyldProbe._runs`, and the image run in
  `TestLibSystemBindSpelling._runs` (the `arch -x86_64` path included). Its
  `fire.py build` compiles keep `COMPILE_TIMEOUT_S`. The `RUN_TIMEOUT_S` import
  is gone (no importer used it).
* Pin `TestRunsAreCpuBounded.test_every_run_is_cpu_bounded`, a new `TestCase`
  with no build, so it runs in `formal-sweep` as a plain unit test. The walk is
  the shared `wall_timeout_lines`, exempting `NON_RUN_BUDGET_NAMES` and the two
  SIGTERM waits (`SIGTERM_DRAIN_S`, `SIGTERM_REAP_S`), which bound a
  `communicate()` on a memcap wrapper already signalled, not a run. HEAD's file
  reports `[619, 621, 2998]` as run sites (FAIL); this tree reports `[]`
  (PASS).

Measured (quick, `memslot --gb 8`):

* `TestRunsAreCpuBounded`: OK, 1 test.
* `TestDyldProbe` + `TestLibSystemBindSpelling` (the two classes that run the
  converted sites): 21 run, 3 FAIL + 1 ERROR. The same four names fail with
  the same messages on HEAD's file (run as a copy, then deleted), so they are
  pre-existing, not from the conversion. They are dyld-probe verdicts, not run
  timeouts: `Symbol not found` absent from an empty stderr, and
  `__DefaultRuneLocale` not reported as unresolved. Not filed here; the
  formal-sweep lane owns them.
* Census: `python3 exec_budget.py --census --run-budget` is now **328 run-budget
  sites in 155 files** (was 331 in 156).

Next step, unchanged: the tree-wide pin still waits on the claimed `gimple*` /
`formal-os` / `formal-admitted` / `formal-optional` files. The largest unclaimed
rows left are the 2s and 1s in the `--census --run-budget` list.

### Eleventh round (2026-12-10): `test_star_reexport_resolution.py` (suite `reg-star-reexport-resolution`)

Landed:

* `test_star_reexport_resolution.py`: its 2 run sites (the CPython oracle in
  `_cpython_stdout`, and the built image in `_build_and_run`) now go through
  `exec_budget.run_captured` at the default `RUN_CPU_BUDGET_S`. Its gcc
  compiles and link keep `COMPILE_TIMEOUT_S`. The `RUN_TIMEOUT_S` import is
  gone.
* Pin `test_every_run_is_cpu_bounded`, run by `__main__` ahead of the test and
  collected by pytest. HEAD's file: `wall_timeout_lines` returns `[49, 74]`
  (FAIL). This tree: `[]` (PASS).

Measured (quick, `memslot --gb 8`): `python3 test_star_reexport_resolution.py`
PASS, peak 0.3 GB. The fixture is a two-module star re-export and the image
runs in milliseconds, so the 10 CPU-second bound is well over 100x its healthy
cost, as the other converted suites' sizing argues.

Census after this round: **326 run-budget sites in 154 files** (was 328 in 155).

Next step, unchanged: the unclaimed 2-site files (`test_string_literal_lexing.py`,
`test_selfhost_cycle_sibling_call.py`), then the 1s. `test_selfhost.py` and
`tools/pydiff.py` are in claimed gate lanes (`selfhost`, `pydiff-ratchet`) and
were left alone.

### Twelfth round (2026-12-10): the two 2-site files (`test_string_literal_lexing.py`, `test_selfhost_cycle_sibling_call.py`)

Landed:

* `test_string_literal_lexing.py`: its arm64 image run and its CPython
  cross-check now go through `exec_budget.run_captured` (CPU-bounded). The
  build keeps `BUILD_TIMEOUT`. The local `RUN_TIMEOUT = 60` is gone.
  `check_every_run_is_cpu_bounded` is a new check in `main`, using the shared
  `wall_timeout_lines` walk. HEAD: `[1079, 1090]` (FAIL). This tree: `[]` (PASS).
* `test_selfhost_cycle_sibling_call.py`: its CPython oracle and built image now
  go through `run_captured`. Its gcc compiles keep `COMPILE_TIMEOUT_S`. Pin
  `test_every_run_is_cpu_bounded`, run by `__main__` ahead of the test. HEAD:
  `[152, 177]` (FAIL). This tree: `[]` (PASS).

Measured (quick, `memslot --gb 8`): `python3 test_string_literal_lexing.py`
PASS=116 FAIL=0, peak 0.2 GB. `python3 test_selfhost_cycle_sibling_call.py`
PASS, peak 0.2 GB.

Pre-existing, not changed here: `test_string_literal_lexing.py`'s `main` adds a
hard-coded `+ N` to its PASS total. At HEAD it had six non-loop checks with
`+ 7`; this round adds one check and bumps the constant to `+ 8`, so the offset
is preserved, not corrected. Deriving the total from a counter would remove the
hand-count.

Census after this round: **322 run-budget sites in 152 files** (was 326 in 154).

Next step: the 3-site and larger files in the census above, one suite at a
time, each sized from its own worst healthy case. `test_gimple.py` (59 sites)
is the largest; it is a whole-compiler suite, so its CPU budget needs its own
measurement, not a copy of a smaller file's number.

## Done when

The pin in `test_gimple_async_runner.py` generalises: a tree-wide version of
`_run_children_are_cpu_bounded` (AST walk over every `test_*.py` and
`tools/*.py`, zero wall run sites) passes. Only then is this doc deleted.

"Run sites" is the **run-budget-named** count, not every `timeout=` keyword
(see "The tree-wide pin's definition" above): `python3 exec_budget.py --census
--run-budget` must end with `0 wall `timeout=` site(s) in 0 file(s)`, and
`test_suite.py`'s `STALE_PER_CHILD_BUDGETS` ratchet must be empty for the sites
that spell their budget as a number. The broad walk (`--census` without
`--run-budget`) is a census, not the criterion: it also holds `tools/suite.py`'s
job timeouts and the lock waits, which are wall clocks on purpose.

### Fifth round (2026-12-10): `test_formal_core_hostmods.py`, and the walker's module-attribute gap

Landed:

* `test_formal_core_hostmods.py` (suite `formal-core-hostmods`): its 3 run
  sites (`run`, `run_streams`, `functools-buildable`) now go through
  `exec_budget.run_captured(..., text=False)`. Its compiles keep `J.BUILD_TIMEOUT`
  on purpose (a compile is a wall budget).
* `exec_budget.wall_timeout_sites` matched only a BARE name against the exempt
  list, so `timeout=J.BUILD_TIMEOUT` (a constant reached through a module) was
  counted as a wall run site: the pin would have failed on every compile in
  this file. The walker now matches the budget's last name component
  (`_budget_name`), which is what the census's name-based definition already
  meant. No behaviour change for bare names.
* New group `run-cpu-bounded` (AST pin, same shape as `test_formal_argparse.py`'s
  `test_every_run_is_cpu_bounded`). Measured on HEAD's file the walk returns
  `[117, 137, 1301]` (FAIL); the worktree returns `[]` (PASS).
* `--census --run-budget` is now 343 sites in 160 files (was 346 in 161).

Measured (quick tests only, `memslot --gb 8`):

* `test_runner.py` (exec_budget's own self-tests): 22 passed, 0 failed.
* `test_formal_core_hostmods.py`, all groups: 13/16 PASS. The 3 reds
  (`enum-shape`, `ctx`, `op`) are byte-identical on HEAD's file
  (run as a copy with the same groups): a `type_system.py` refusal on
  `import enum`, an x86_64 build symbol-binding refusal for `contextlib`, and
  an integer-width wrap in `op`. They are not run timeouts; they were filed as
  the "three `test_formal_core_hostmods.py` groups are red on HEAD" document,
  and all three have since been fixed (the last, `op`, was the host module's
  repeated-squaring loop squaring past an answer that fits and tripping the
  run-time overflow check).

Still open: the tree-wide pin (343 run-budget sites in 160 files). Next
largest unclaimed files are the `test_formal_*` 3s (`test_formal_dylib.py`,
`test_formal_interop.py`, `test_formal_monomorph.py`, `test_formal_returned_frame.py`,
`test_formal_sweep.py`), each with the same pin and a measured run.

### Sixth round (2026-12-10): `test_formal_dylib.py` (suite `formal-dylib`)

Landed:

* `test_formal_dylib.py`: its 3 image runs (the `build_and_run` child, and the
  `deep` shallow/past-budget children of the stack-floor test) now go through
  `exec_budget.run_captured`. Its 2 `fire.py` compiles (`run_fire`, and the
  `cli` helper in the x86_64 refusal row) keep a wall budget, but now name it
  `BUILD_TIMEOUT = 600` (a compile is a wall budget on purpose; the same line
  `NON_RUN_BUDGET_NAMES` draws). The local `RUN_TIMEOUT = 300` is gone: no
  importer used it.
* Pin `test_every_run_is_cpu_bounded` (first entry in `TESTS`), the same AST
  walk as the other per-file pins. HEAD's file: `wall_timeout_lines` returns
  `[241, 374, 1565, 2700, 2706]` (FAIL). This tree: `[]` (PASS).

Measured (quick tests only, `memslot --gb 8`, peak 0.2 GB): the pin PASS;
`test_exported_functions_execute` PASS and
`test_a_dylib_export_traps_at_its_stack_floor` PASS, which are the two tests
whose child runs now go through `run_captured`. The rest of the file was not
run: it is 263 s and carries a Lean proof run, which is outside a quick test.

Tree-wide count after this round (`exec_budget.py --census --run-budget`):
**340 run-budget sites in 159 files** (was 343 in 160).

Next step, unchanged: `test_formal_interop.py`, `test_formal_monomorph.py`,
`test_formal_returned_frame.py`, `test_formal_sweep.py` (each 3 named run
sites, each the same conversion plus its pin). The tree-wide pin still waits on
the claimed `gimple*` / `formal-os` / `formal-admitted` / `formal-optional`
files, which other lanes own.

### Eighth round (2026-12-10): `test_formal_monomorph.py` (suite `formal-monomorph`)

Landed:

* `test_formal_monomorph.py`: its 3 child runs (the CPython reference and the
  compiled image in `run_pair_case`, and the compiled image in the
  instantiation-agreement row) now go through `exec_budget.run_captured` at the
  default `RUN_CPU_BUDGET_S`. The local `RUN_TIMEOUT = 120` is gone (no importer
  used it). Its 2 compiles keep `BUILD_TIMEOUT` (a compile is a wall budget on
  purpose).
* Pin `test_every_run_is_cpu_bounded`, first entry in `TESTS`, the same AST
  walk as the other per-file pins. HEAD's file: `wall_timeout_lines` returns
  `[207, 212, 1296]` (FAIL). This tree: `[]` (PASS).

Measured (quick tests, `memslot --gb 8`, whole file):

* HEAD's file: PASS=68 FAIL=4, peak 0.3 GB.
* This tree: PASS=69 FAIL=4 (the extra PASS is the pin), peak 0.3 GB. The
  four failures are the same four names with the same verdicts on HEAD:
  `a package re-export attributes the demand to the defining module`,
  `a bare call with a non-conforming struct is refused`,
  `a constants-only module builds and its constants read back`, and
  `a module called through its \`import … as\` alias loweres to that module`
  (an x86_64 build refusal). They are codegen/refusal reds, not run timeouts,
  and the conversion changed none of them. Pre-existing; not filed here.

Caveat on sizing: the file's compiled images are small (each prints one line),
so the default 10 s CPU budget was not measured per-suite on an idle box, as
the Exact next step asks. Recorded so the next session that tightens it knows
it was not measured.

Tree-wide count after this round (`exec_budget.py --census --run-budget`):
**334 run-budget sites in 157 files** (was 340 in 159 at the sixth round; the
interop and monomorph conversions account for the difference).

Next step, unchanged: `test_formal_returned_frame.py` and `test_formal_sweep.py`
(each 3 named run sites, the same conversion plus its pin), then the claimed
rows once their lanes land.
