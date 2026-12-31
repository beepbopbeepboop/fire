"""Run one part of a many-part job under its own small memory reservation.

A sweep that reserves memory for all its workers at once holds that much for as
long as the whole sweep runs, and every other job on the machine waits behind
it. Here each part (one module's compile) reserves for itself, small first:
requests this size are admitted at once while memory is really free
(memslot.py's backfill), and are given back within minutes. Only a part that
runs out of memory is run again with the larger limit.
"""
import os
import subprocess
import sys

import memslot

HERE = os.path.dirname(os.path.abspath(__file__))
SMALL_GB = 4
_BREACH = 125          # memcap's exit status for "killed for memory"


def run(argv, label, big_gb, minutes, cwd=None, env=None):
    """`argv` under `SMALL_GB`, then under `big_gb` if that was not enough.

    Returns the CompletedProcess of the last attempt (stdout/stderr as bytes).
    `minutes` starts after admission, and memcap enforces it: a timeout here
    would kill only memcap and leave the job running."""
    tiers = sorted({min(SMALL_GB, big_gb), big_gb})
    for gb in tiers:
        with memslot.Slot(gb, f'{label} <={gb:g}GB') as slot:
            proc = subprocess.Popen(
                [sys.executable, os.path.join(HERE, 'memcap.py'), '--limit-gb', str(gb),
                 '--time-limit-min', str(minutes), '--', *argv],
                cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            slot.note_job(proc.pid)
            out, err = proc.communicate()
        if proc.returncode != _BREACH:
            break
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)
