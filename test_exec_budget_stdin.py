#!/usr/bin/env python3
"""Pins for `exec_budget.run_captured`'s `input=` and the run-budget pin over
the batch of files converted by GATE_run_wall_budget_still_load_reachable-part21.

- `input=` is how a converted run site feeds stdin (the socket regression
  used `subprocess.run(input=...)`); it must reach the child intact, and a
  str must be sent as UTF-8.
- With no `input=`, the child's stdin is /dev/null, not the parent's terminal.
- The seven files in part21 must carry no run-budget wall `timeout=` site,
  which is what `exec_budget.py --check` reports. At HEAD they did, so this
  test fails there and passes after the conversion.

Quick test: this file only (a few small child processes, < 0.1 GB).
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import check_files, run_captured  # noqa: E402

PART21_FILES = (
    "test_regress_gpu_offload_validation_modular_part5.py",
    "test_regress_gpu_offload_validation_modular_part6.py",
    "test_regress_gpu_offload_validation_modular_part7.py",
    "test_regress_none_false.py",
    "test_regression_fire_tag_string.py",
    "test_regression_socket_request_for_member.py",
    "test_runtime_template.py",
)

ECHO_STDIN = "import sys; sys.stdout.write(sys.stdin.read())"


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


if __name__ == "__main__":
    unittest.main()
