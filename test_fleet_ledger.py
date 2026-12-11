#!/usr/bin/env python3
"""Tests for tools/fleet_ledger.py refusal logging (bug:ORCHESTRATION_kills_log_refused_flood).

A kill that is REFUSED (the recorded leader is gone or is not the recorded process) is the safe behaviour, but it
used to be logged on every pass of the control loop, so kills.log grew by thousands of identical lines and hid the
real kill events. A refusal must be logged once per (task, pgid, leader pid), and the refused group must never be
signalled. These tests use a real, unrelated process group that the ledger must leave alone.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tools"))
import fleet_ledger  # noqa: E402


def _refused_lines(ctl_dir):
    path = os.path.join(ctl_dir, fleet_ledger.KILL_LOG)
    if not os.path.exists(path):
        return []
    return [l for l in open(path) if "REFUSED" in l]


def _with_unrecognised_leader(ctl_dir, task, proc):
    """Record `proc` as a worker leader whose start time does not match the live process, so the ledger refuses
    to signal its group (the same state as a leader that exited and whose pid was reused)."""
    entry = {"task": task, "pid": proc.pid, "pgid": os.getpgid(proc.pid), "lstart": "not the real start time",
             "worktree": ctl_dir, "argv": ["sleep"], "at": "0"}
    with open(os.path.join(ctl_dir, fleet_ledger.SPAWN_LEDGER), "a") as f:
        f.write(json.dumps(entry) + "\n")


def test_refusal_is_logged_once_and_group_is_left_alone():
    ctl_dir = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
    proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        _with_unrecognised_leader(ctl_dir, "bug-x", proc)
        for _ in range(5):                       # five control-loop passes over the same unchanged state
            assert fleet_ledger.kill_group(ctl_dir, "bug-x", "test", grace=0) == []
        assert len(_refused_lines(ctl_dir)) == 1, _refused_lines(ctl_dir)
        assert proc.poll() is None, "a refused group must not be signalled"
    finally:
        proc.terminate()                         # our own child, started by this test
        proc.wait()
        shutil.rmtree(ctl_dir, ignore_errors=True)


def test_same_refused_leader_recorded_twice_logs_once():
    """The dedupe is keyed on (task, pgid, pid): a repeated record of the same refused leader is one state."""
    ctl_dir = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
    proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        _with_unrecognised_leader(ctl_dir, "bug-x", proc)
        _with_unrecognised_leader(ctl_dir, "bug-x", proc)
        fleet_ledger.kill_group(ctl_dir, "bug-x", "test", grace=0)
        assert len(_refused_lines(ctl_dir)) == 1
        assert proc.poll() is None
    finally:
        proc.terminate()
        proc.wait()
        shutil.rmtree(ctl_dir, ignore_errors=True)


def test_dedupe_is_what_stops_the_flood():
    """Pins the mechanism: with the dedupe bypassed, every pass logs (the reported bug)."""
    ctl_dir = tempfile.mkdtemp(dir=os.environ.get("TMPDIR"))
    proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        _with_unrecognised_leader(ctl_dir, "bug-x", proc)
        with mock.patch.object(fleet_ledger, "_first_refusal", return_value=True):
            for _ in range(3):
                fleet_ledger.kill_group(ctl_dir, "bug-x", "test", grace=0)
        assert len(_refused_lines(ctl_dir)) == 3
    finally:
        proc.terminate()
        proc.wait()
        shutil.rmtree(ctl_dir, ignore_errors=True)
