#!/usr/bin/env python3
"""Pins for `exec_budget.run_captured`'s child-visible run shape and for the
run-budget pin over the batches of files the wall-budget campaign converted.

- `input=` is how a converted run site feeds stdin (the socket regression
  used `subprocess.run(input=...)`); it must reach the child intact, and a
  str must be sent as UTF-8.
- With no `input=`, the child's stdin is /dev/null, not the parent's terminal.
- `new_session=False` is how a run site that ASSERTS what a child inherits
  (`test_formal_os.py`'s `getpgid` row: the image must report its parent's
  process group) keeps that property under the CPU bound. The default gives
  the child a session of its own, which is what the tree-kill needs; the
  opt-out must land the child in THIS process's group, and a breach on it must
  still stop the child without signalling this process or its neighbours —
  that is what `killpg` there would do, so the kill is a pid walk instead.
- `on_start=` is how such a site names the child it spawned (a `getpid` row
  compares the image's answer with the real pid) without a second spawn.
- Each batch's files must carry no run-budget wall `timeout=` site, which is
  what `exec_budget.py --check` reports. At HEAD they did, so this test fails
  there and passes after the conversion.
- `exec_budget.check_tree` is the tree-wide pin the registered
  `exec-budget-check` job runs: planted run sites fail it (named and
  param-threaded), planted compile budgets and gcc argvs pass it, an
  unparsable file is exit 2 rather than a silent pass, and the real tree is
  at 0 sites.
- `tools/swarm.py`'s supervisor steps (`ctl`/`ctl_script`) run through
  `run_captured` at their `CTL_TIMEOUT_S` bound (wall kept, CPU sized to
  match): the pin case fails while they spell a wall `timeout=`, and the
  `ctl` cases pin the argv/cwd/bounds and the logged-and-go-on breach.

Quick test: this file only (a few small child processes, < 0.1 GB).
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import BudgetExceeded, check_files, check_tree, run_captured  # noqa: E402

PART21_FILES = (
    "test_regress_gpu_offload_validation_modular_part5.py",
    "test_regress_gpu_offload_validation_modular_part6.py",
    "test_regress_gpu_offload_validation_modular_part7.py",
    "test_regress_none_false.py",
    "test_regression_fire_tag_string.py",
    "test_regression_socket_request_for_member.py",
    "test_runtime_template.py",
)

# The part23-part9 batch: 31 run sites were bounded by a wall clock
# (`timeout=RUN_TIMEOUT[_S]`). `tools/pydiff.py`'s two were already converted by
# the pydiff-ratchet lane and are pinned here so they stay converted.
PART23_PART9_FILES = (
    "test_formal_os.py",
    "test_formal_optional.py",
    "test_formal_time.py",
    "test_formal_receiver_position.py",
    "test_gimple_generator_runner.py",
    os.path.join("tools", "pydiff.py"),
)

ECHO_STDIN = "import sys; sys.stdout.write(sys.stdin.read())"

# The bound passed INTO swarm.ctl/ctl_script by TestSwarmCtlBound: a value
# deliberately unlike CTL_TIMEOUT_S (900), so the cases prove the argument is
# threaded to run_captured rather than the default showing through. Named
# rather than spelled `timeout=7` at the call sites because this file imports
# exec_budget, and test_suite.py's budgets walk forbids a `timeout=<literal>`
# in an adopted file outright -- this is ctl's bound argument under test, not
# a per-child budget of this file's own, and the name says so.
SWARM_CTL_TEST_BOUND_S = 7

# pid and process group, as the CHILD sees them.
PID_PGID = "import os; print(os.getpid(), os.getpgid(0))"


class TestRunCapturedInput(unittest.TestCase):
    def test_bytes_input_reaches_child_stdin(self) -> None:
        r = run_captured([sys.executable, "-c", ECHO_STDIN], input=b"abc\x00def")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "abc\x00def")

    def test_str_input_is_sent_as_utf8(self) -> None:
        r = run_captured([sys.executable, "-c", ECHO_STDIN], input="héllo\n")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, "héllo\n")

    def test_large_input_does_not_deadlock(self) -> None:
        # Bigger than a pipe buffer: a pipe-based feed that wrote before the
        # child read would hang here. A spooled temp file cannot.
        payload = b"x" * (1 << 20)
        r = run_captured([sys.executable, "-c", ECHO_STDIN], input=payload,
                         text=False)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, payload)

    def test_no_input_gives_child_devnull_stdin(self) -> None:
        probe = ("import sys; data = sys.stdin.read(); "
                 "sys.stdout.write(repr(data))")
        r = run_captured([sys.executable, "-c", probe])
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, repr(""))


class TestPart21RunBudgetPin(unittest.TestCase):
    def test_converted_files_have_no_run_wall_timeout(self) -> None:
        paths = [os.path.join(HERE, p) for p in PART21_FILES]
        self.assertEqual(check_files(paths), 0,
                         "a run site in part21 still carries a wall timeout= "
                         "(run `python3 exec_budget.py --check` on them)")


class TestRunCapturedProcessGroup(unittest.TestCase):
    """`new_session=` and `on_start=`: the child's process GROUP, as it sees it.

    The default is the tree-kill's: a child in a session of its own, so a breach
    can signal its whole group. A run site that asserts INHERITANCE (the image's
    `getpgid(0)` is its parent's group) has to opt out, and the opt-out has to
    stay killable without signalling the caller.
    """

    def test_default_child_is_a_session_leader(self) -> None:
        r = run_captured([sys.executable, "-c", PID_PGID])
        pid, pgid = (int(v) for v in r.stdout.split())
        self.assertEqual(pid, pgid,
                         "the default must put the child in its own session "
                         f"(pid {pid}, pgid {pgid})")

    def test_new_session_false_child_inherits_this_group(self) -> None:
        r = run_captured([sys.executable, "-c", PID_PGID], new_session=False)
        pid, pgid = (int(v) for v in r.stdout.split())
        self.assertNotEqual(pid, os.getpid())
        self.assertEqual(pgid, os.getpgid(0),
                         "the child must inherit THIS process's group")

    def test_on_start_names_the_spawned_child(self) -> None:
        spawned: list[int] = []
        r = run_captured([sys.executable, "-c", "import os; print(os.getpid())"],
                         on_start=spawned.append)
        self.assertEqual([int(r.stdout)], spawned)

    def test_new_session_false_child_is_still_cpu_killable(self) -> None:
        # A spin reaches the 1 s CPU budget. `stop()` must walk the child's tree
        # instead of calling `killpg`: the child is in OUR group, so a group
        # kill would signal this test process (and its neighbours) instead.
        with self.assertRaises(BudgetExceeded) as caught:
            run_captured([sys.executable, "-c", "while True: pass"],
                         cpu_s=1, new_session=False)
        self.assertEqual(caught.exception.kind, "cpu")

    def test_new_session_false_child_is_still_wall_killable(self) -> None:
        with self.assertRaises(BudgetExceeded) as caught:
            run_captured([sys.executable, "-c", "import time; time.sleep(30)"],
                         wall_s=0.5, new_session=False)
        self.assertEqual(caught.exception.kind, "wall")


class TestPart23Part9RunBudgetPin(unittest.TestCase):
    def test_converted_files_have_no_run_wall_timeout(self) -> None:
        paths = [os.path.join(HERE, p) for p in PART23_PART9_FILES]
        self.assertEqual(check_files(paths), 0,
                         "a run site in part23-part9 still carries a wall "
                         "timeout= (run `python3 exec_budget.py --check` on them)")


def _fixture_tree(files):
    """A tempdir shaped like a repo root: `files` maps relpath -> source."""
    root = tempfile.mkdtemp(prefix="exec-budget-tree-")
    for rel, source in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(source)
    return root


class TestCheckTreePin(unittest.TestCase):
    """`check_tree`: the strict tree-wide pin behind `exec-budget-check`.

    The planted sources are strings, so this file's own AST (which
    test_suite.py's budgets walk reads literally) never carries the sites
    they describe.
    """

    def run_tree(self, files):
        root = _fixture_tree(files)
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = check_tree(root)
        return rc, out.getvalue(), err.getvalue()

    def test_a_named_run_budget_site_fails(self) -> None:
        rc, out, _err = self.run_tree({
            "test_planted.py": (
                "import subprocess\n"
                "from exec_budget import RUN_TIMEOUT_S\n"
                "subprocess.run(['./prog'], timeout=RUN_TIMEOUT_S)\n"),
        })
        self.assertEqual(rc, 1, out)
        self.assertIn("test_planted.py:3:", out)
        self.assertIn("timeout=RUN_TIMEOUT_S", out)

    def test_a_param_threaded_sys_executable_run_fails(self) -> None:
        # The shape the census grew to count (f8cc77a54): the budget's name
        # is a helper parameter, so only the argv says the child is a run.
        rc, out, _err = self.run_tree({
            "tools/planted.py": (
                "import subprocess, sys\n"
                "def go(timeout):\n"
                "    return subprocess.run([sys.executable, 'ref.mojo'],"
                " timeout=timeout)\n"),
        })
        self.assertEqual(rc, 1, out)
        self.assertIn(os.path.join("tools", "planted.py") + ":3:", out)

    def test_a_named_compile_budget_on_a_python_compiler_passes(self) -> None:
        rc, out, _err = self.run_tree({
            "test_planted.py": (
                "import subprocess, sys\n"
                "from exec_budget import BUILD_TIMEOUT\n"
                "subprocess.run([sys.executable, 'fire.py'],"
                " timeout=BUILD_TIMEOUT)\n"),
        })
        self.assertEqual(rc, 0, out + _err)

    def test_a_param_threaded_gcc_argv_passes(self) -> None:
        # A parameter budget on a gcc argv bounds the compiler, not a run.
        rc, out, _err = self.run_tree({
            "test_planted.py": (
                "import subprocess\n"
                "def go(timeout):\n"
                "    return subprocess.run(['gcc', '-c', 'x.c'],"
                " timeout=timeout)\n"),
        })
        self.assertEqual(rc, 0, out + _err)

    def test_an_unparsable_file_is_exit_2_not_a_pass(self) -> None:
        rc, _out, err = self.run_tree({
            "test_broken.py": "def go(:\n",
        })
        self.assertEqual(rc, 2)
        self.assertIn("test_broken.py", err)

    def test_this_tree_is_at_zero(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = check_tree(HERE)
        self.assertEqual(rc, 0, out.getvalue() + err.getvalue())
        self.assertTrue(out.getvalue().startswith("0 wall "), out.getvalue())


def _swarm_module():
    tools = os.path.join(HERE, "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    import swarm
    return swarm


class TestSwarmCtlBound(unittest.TestCase):
    """`tools/swarm.py`'s supervisor steps run through `run_captured`.

    `ctl`/`ctl_script` are the swarm pass's own steps (`control.py`
    subcommands, `cpu_cap.py`): their bound is a wedge detector (2026-11-20:
    a step wedged on I/O held the whole pass), so the conversion keeps the
    WALL bound at exactly the value it had and sizes the CPU bound to the
    same value -- the wall bound remains the detector, and no legitimate
    step is cut earlier than the bound that governed it. A breach is logged
    with the step and the bound and the pass goes on without that step,
    which is the `TimeoutExpired` behaviour this replaces; the synthesized
    failure is the same `CompletedProcess(args, 1, "", "")`.
    """

    def test_swarm_ctl_steps_are_not_wall_run_sites(self) -> None:
        path = os.path.join(HERE, "tools", "swarm.py")
        self.assertEqual(check_files([path]), 0,
                         "tools/swarm.py still carries a wall-clock run site "
                         "(run `python3 exec_budget.py --check tools/swarm.py`)")

    def test_ctl_runs_through_run_captured_at_the_ctl_bound(self) -> None:
        S = _swarm_module()
        self.assertTrue(hasattr(S, "run_captured"),
                        "ctl must run through exec_budget.run_captured, not "
                        "a wall-clock subprocess.run(timeout=...)")
        seen = {}

        def fake(argv, **kw):
            seen['argv'] = list(argv)
            seen.update(kw)
            return subprocess.CompletedProcess(argv, 0, "out", "")

        original = S.run_captured
        S.run_captured = fake
        try:
            r = S.ctl(["cleanup"], timeout=SWARM_CTL_TEST_BOUND_S)
        finally:
            S.run_captured = original
        self.assertEqual((r.returncode, r.stdout), (0, "out"))
        self.assertEqual(seen['argv'][0], sys.executable)
        self.assertTrue(seen['argv'][1].endswith("control.py"), seen['argv'])
        self.assertEqual(seen['argv'][2:], ["cleanup"])
        self.assertEqual(seen['cwd'], S.C.MAIN)
        self.assertEqual(seen['wall_s'], SWARM_CTL_TEST_BOUND_S)
        self.assertEqual(seen['cpu_s'], SWARM_CTL_TEST_BOUND_S)
        self.assertNotEqual(seen['wall_s'], S.CTL_TIMEOUT_S)

    def test_a_walled_ctl_step_is_logged_and_the_pass_goes_on(self) -> None:
        S = _swarm_module()
        self.assertTrue(hasattr(S, "run_captured"),
                        "ctl must run through exec_budget.run_captured, not "
                        "a wall-clock subprocess.run(timeout=...)")

        def fake(argv, **kw):
            raise BudgetExceeded('wall', 'still alive')

        original = S.run_captured
        S.run_captured = fake
        S._SEEN.clear()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                r = S.ctl(["cleanup"], timeout=SWARM_CTL_TEST_BOUND_S)
        finally:
            S.run_captured = original
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", ""))
        self.assertEqual(list(r.args), ["cleanup"])
        self.assertIn("control cleanup", out.getvalue())
        self.assertIn("%d s" % SWARM_CTL_TEST_BOUND_S, out.getvalue())
        self.assertIn("the pass goes on without it", out.getvalue())

    def test_a_walled_ctl_script_step_is_logged_and_the_pass_goes_on(self) -> None:
        S = _swarm_module()
        self.assertTrue(hasattr(S, "run_captured"),
                        "ctl_script must run through exec_budget.run_captured, "
                        "not a wall-clock subprocess.run(timeout=...)")

        def fake(argv, **kw):
            raise BudgetExceeded('cpu', 'burned its CPU without finishing')

        original = S.run_captured
        S.run_captured = fake
        S._SEEN.clear()
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                r = S.ctl_script("cpu_cap.py", ["ratchet"],
                                 timeout=SWARM_CTL_TEST_BOUND_S)
        finally:
            S.run_captured = original
        self.assertEqual((r.returncode, r.stdout, r.stderr), (1, "", ""))
        self.assertEqual(list(r.args), ["ratchet"])
        self.assertIn("cpu_cap.py ratchet", out.getvalue())
        self.assertIn("%d s" % SWARM_CTL_TEST_BOUND_S, out.getvalue())
        self.assertIn("cpu bound", out.getvalue())


if __name__ == "__main__":
    unittest.main()
