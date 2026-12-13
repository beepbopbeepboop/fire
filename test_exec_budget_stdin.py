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

Quick test: this file only (a few small child processes, < 0.1 GB).
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import BudgetExceeded, check_files, run_captured  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
