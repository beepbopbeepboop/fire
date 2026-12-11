#!/usr/bin/env python3
"""End-to-end acceptance for the compiled `Tools/cases_generator` analyzer
(the `COMPILE_FAIL_Tools_cases_generator_analyzer` bug: the compiled analyzer
must build and behave like CPython's):

1. `fire.py build` of CPython's Tools/cases_generator/analyzer.py exits 0 with
   no `error:` line (run under the 8 GB memslot reservation);
2. the compiled analyzer's stdout on Python/bytecodes.c is byte-identical to
   CPython running the same analyzer, the binary exits 0, and its peak RSS on
   that input stays within 1 GB (regression for
   CODEGEN_casesgen_analyzer_runtime_footprint: word-append kinds growth leaked
   and copied quadratically, peaking at ~8.6 GB for correct output).

SKIP (exit 0) when the CPython source tree is absent. Locate it with
$PYTHON_SRC, default /Users/mrs/net/Python-3.14.6.

CPU budget: the two program runs are bounded by CPU time (exec_budget.run_captured),
not the default 10 s: CPython's `analyzer.py` on bytecodes.c measured 0.30 s CPU
(2026-12-11, `/usr/bin/time -l`, 34 MB peak RSS), so the runs get `RUN_CPU_S` = 30 s,
about 100x that healthy case. The compiled analyzer's own CPU was not measured
healthy at this date: its run is red, so it has never reached a healthy finish here.

Run: `python3 test_analyzer_build.py`   (~20 s warm; the compiled analyzer
peaks at tens of MB on bytecodes.c)
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)
sys.path.insert(0, os.path.join(HERE, 'tools'))
import memslot  # noqa: E402
from exec_budget import run_captured  # noqa: E402

PY_SRC = os.environ.get('PYTHON_SRC', '/Users/mrs/net/Python-3.14.6')
CG_DIR = os.path.join(PY_SRC, 'Tools', 'cases_generator')
BYTECODES = os.path.join(PY_SRC, 'Python', 'bytecodes.c')
MEMCAP = os.path.join(HERE, 'tools', 'memcap.py')
# The `fire.py build` is a compile: a wall budget on purpose, and it is also
# where the memslot admission queue is excluded from the clock (run_admitted).
# The two program runs below are bounded by CPU time via run_captured.
BUILD_TIMEOUT = 300
# The program runs' CPU bound: ~100x the measured healthy CPython run (0.30 s).
# Not a raise of the global default; see the module docstring.
RUN_CPU_S = 30
MAX_RSS_BYTES = 1024 * 1024 * 1024  # 1 GB: was ~8.6 GB before the fix


def _max_rss_bytes(stderr: str):
    m = re.search(r'^\s*(\d+)\s+maximum resident set size\s*$', stderr, re.MULTILINE)
    return int(m.group(1)) if m else None


def run_admitted(argv, gb, label, timeout):
    """Run `argv` under a `gb` reservation and ceiling; `timeout` clocks only the run.

    The reservation is taken FIRST, in-process (`memslot.Slot`), and the process
    timeout starts only once it is admitted. Wrapping the whole thing in
    `subprocess.run(['memslot.py', ...], timeout=...)` would start the clock while
    the wrapper queues for memory, so a busy machine fails the build as a timeout
    with no compile having run (TEST_analyzer_build_timeout_counts_memslot_queue).
    Raises `subprocess.TimeoutExpired` if the run itself outlives `timeout`.
    """
    with memslot.Slot(gb, label) as slot:
        proc = subprocess.Popen(
            [sys.executable, MEMCAP, '--limit-gb', f'{gb:g}', '--label', label, '--', *argv],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=HERE)
        slot.note_job(proc.pid)
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


def main() -> int:
    if not (os.path.isfile(os.path.join(CG_DIR, 'analyzer.py'))
            and os.path.isfile(BYTECODES)):
        print(f'SKIP  test_analyzer_build: {CG_DIR}/analyzer.py or {BYTECODES} absent')
        return 0

    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        work = os.path.join(tmp, 'cases_generator')
        shutil.copytree(CG_DIR, work, ignore=shutil.ignore_patterns('__pycache__'))
        exe = os.path.join(tmp, 'analyzer-bin')

        try:
            build = run_admitted(
                [sys.executable, os.path.join(HERE, 'fire.py'), 'build',
                 '-o', exe, os.path.join(work, 'analyzer.py')],
                8, 'analyzer-build', BUILD_TIMEOUT)
        except subprocess.TimeoutExpired:
            print(f'FAIL  test_analyzer_build  build did not finish within {BUILD_TIMEOUT}s '
                  f'of starting (time queued for memory is not counted)')
            return 1
        out = build.stdout + build.stderr
        errors = [ln for ln in out.splitlines() if 'error:' in ln]
        if build.returncode != 0 or errors:
            print(f'FAIL  test_analyzer_build  build exit {build.returncode}, '
                  f'{len(errors)} error line(s); first: {errors[:1]}')
            return 1

        # Bytes, not text: a wrong-output build can print non-UTF-8 bytes
        # (CODEGEN_cache_entry_name_garbled_in_analyzer), and that must surface
        # as the FAIL below, not as a UnicodeDecodeError in this harness.
        compiled = run_captured(['/usr/bin/time', '-l', exe, BYTECODES], text=False,
                                cpu_s=RUN_CPU_S)
        compiled_err = compiled.stderr.decode('utf-8', errors='replace')
        if compiled.returncode != 0:
            print(f'FAIL  test_analyzer_build  compiled analyzer exit '
                  f'{compiled.returncode}: {compiled_err[:500]}')
            return 1

        ref = run_captured([sys.executable, 'analyzer.py', BYTECODES], cwd=work, text=False,
                           cpu_s=RUN_CPU_S)
        if ref.returncode != 0:
            print(f'FAIL  test_analyzer_build  CPython analyzer exit {ref.returncode}: '
                  f'{ref.stderr[:500].decode("utf-8", errors="replace")}')
            return 1
        if compiled.stdout != ref.stdout:
            first = next((i for i, (a, b) in enumerate(zip(compiled.stdout, ref.stdout))
                          if a != b), min(len(compiled.stdout), len(ref.stdout)))
            print(f'FAIL  test_analyzer_build  compiled output differs from CPython '
                  f'(first difference at byte {first}; '
                  f'{compiled.stdout.count(b"\n")} vs {ref.stdout.count(b"\n")} lines)')
            return 1

        rss = _max_rss_bytes(compiled_err)
        if rss is None:
            print('FAIL  test_analyzer_build  could not read maximum resident set size')
            return 1
        if rss > MAX_RSS_BYTES:
            print(f'FAIL  test_analyzer_build  compiled analyzer peak RSS {rss} bytes '
                  f'exceeds {MAX_RSS_BYTES} bytes')
            return 1

        print(f'PASS  analyzer.py builds and matches CPython ({rss // (1024 * 1024)} MB peak RSS)')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
