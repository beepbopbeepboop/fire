#!/usr/bin/env python3
"""Run small Python programs through CPython and through the gimple backend,
and report every program whose compiled result differs.

    python3 tools/pydiff.py DIR_OR_FILE... [-j N] [--out DIR] [--show]
                            [--formal [arm64|x86_64]]

Each `.py` file is one program. It must be deterministic, print its results,
read no input and no files, and finish in a few seconds.

Verdicts, one per program:

    OK        same stdout and same exit code as CPython
    WRONG     the compiled program ran to its end and printed something else.
              This is the worst class: nothing told the user.
    CRASH     the compiled program died (signal, or a different exit code)
    GCC       the compiler produced C that gcc rejected
    REFUSED   the compiler said "cannot compile ..." (an honest refusal)
    ERROR     the compiler itself raised some other exception
    TIMEOUT   compile or run took too long
    PYFAIL    CPython itself failed: the program is not a valid test

`--formal` compiles with the formal backend instead (`fire.py build --formal
--no-prove`, arm64 unless `x86_64` follows). GCC cannot occur there, and ERROR
is a build that ended in a traceback rather than a `build:` refusal.

`--out DIR` writes, for each program that is not OK, `NAME.txt` with both
outputs and the compiler's message. `--show` prints them. The exit code is 0
when no program is WRONG, CRASH, GCC, ERROR or TIMEOUT.

`tools/pydiff_corpus/` holds 260 programs (written 2026-11-20, 7 themes; on that
day 60 of the 240 theme programs matched). Run `python3 tools/pydiff.py
tools/pydiff_corpus` to see how many match now; the count of OK is the
progress meter for the CODEGEN_* docs that cite this tool.

This is a finder that is also a gate in one pinned respect:
`test_pydiff_ratchet.py` (the `pydiff-ratchet` suite job) runs every program
in `tools/pydiff_ok.txt` through `run_child` and fails on any verdict but OK.
A program it finds becomes a bug doc in bugs/ and, once fixed, a case in
test_gimple_runner.py.
"""
import json
import os
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# The per-child budgets are the SHARED ones, for the reason `exec_budget.py`
# records: literals sized as "much more than a tiny program needs" fire on a
# loaded machine, and a timeout here is reported as an ordinary FAIL -- as a
# compiler bug. This file kept 20 s / 300 s after that campaign, and the
# 2026-11-21 gate paid for it: four `strings/` programs that run in
# milliseconds were reported TIMEOUT ("the compiled program did not finish")
# while the gate's whole-closure jobs had the box thrashing. Same programs,
# same tree, alone: 111/111 OK. A literal is exactly how that happens.
#
# The two RUNS below (the CPython oracle and the compiled image) are bounded
# by `exec_budget.run_captured` -- a CPU wedge bound with a wall backstop --
# not by a wall `timeout=`: a 120 s WALL budget on a run is reachable by a
# starved child in the full gate (the 2026-12-09 incident recorded in
# `exec_budget.py`, and this file's own 2026-11-21 one above), while no load
# inflates a millisecond program's CPU time. The compile keeps
# `COMPILE_TIMEOUT_S`, which is a compile budget.
if HERE not in sys.path:
    sys.path.insert(0, HERE)
from exec_budget import (  # noqa: E402
    COMPILE_TIMEOUT_S,
    RUN_WALL_BACKSTOP_S,
    BudgetExceeded,
    run_captured,
)

# `--one` is a second child that compiles and then runs, so its wall must
# exceed both inner budgets or this wrapper is killed first and the inner
# budget's own verdict never gets to speak (the same layering rule as
# test_gimple_runner's two-child probe). The inner walls are the compile
# budget plus the two runs' wall backstops; the extra allowance covers
# CPython start-up and the child's teardown after a kill.
ONE_TIMEOUT_S = COMPILE_TIMEOUT_S + 2 * RUN_WALL_BACKSTOP_S + 120

BAD = ('WRONG', 'CRASH', 'GCC', 'ERROR', 'TIMEOUT')


def compile_gimple(src: str, path: str) -> tuple:
    """`(executable, None)`, or `(None, verdict)` when nothing was built."""
    sys.path.insert(0, HERE)
    import test_gimple_runner as R
    try:
        exe = R.compile_mojo_to_gimple_exe(src, filename=path)
        return exe, None
    except RuntimeError as e:
        msg = str(e)
        if 'gcc -fgimple compilation failed' in msg:
            errs = [l for l in msg.splitlines() if 'error' in l]
            return None, {'verdict': 'GCC', 'detail': '\n'.join(errs[:6]) or msg[-600:]}
        if 'cannot compile' in msg:
            return None, {'verdict': 'REFUSED', 'detail': msg[:600]}
        return None, {'verdict': 'ERROR', 'detail': 'RuntimeError: ' + msg[:600]}
    except SyntaxError as e:
        return None, {'verdict': 'REFUSED', 'detail': 'SyntaxError: ' + str(e)[:600]}
    except Exception as e:
        return None, {'verdict': 'ERROR', 'detail': type(e).__name__ + ': ' + str(e)[:600]}


def compile_formal(path: str, arch: str) -> tuple:
    """`(executable, None)`, or `(None, verdict)` when nothing was built."""
    fd, exe = tempfile.mkstemp(prefix='pydiff_')
    os.close(fd)
    os.unlink(exe)
    r = subprocess.run(
        [sys.executable, os.path.join(HERE, 'fire.py'), 'build', '--formal',
         '--no-prove', '--backend=' + arch, '-o', exe, path],
        capture_output=True, text=True, cwd=HERE, timeout=COMPILE_TIMEOUT_S)
    if r.returncode == 0 and os.path.isfile(exe):
        return exe, None
    said = (r.stderr + r.stdout).strip()
    refusal = [l for l in said.splitlines() if l.startswith('build: ')]
    if refusal and 'Traceback (most recent call last)' not in said:
        return None, {'verdict': 'REFUSED', 'detail': refusal[-1][:600]}
    return None, {'verdict': 'ERROR', 'detail': said[-600:]}


def one(path: str, formal: str = None) -> dict:
    """Compile and run one program in THIS process's child; return its verdict."""
    src = open(path).read()
    try:
        py = run_captured([sys.executable, path], cwd=tempfile.gettempdir(),
                          subject='CPython')
    except BudgetExceeded as e:
        return {'verdict': 'TIMEOUT', 'detail': 'CPython oracle: ' + str(e)}
    if py.returncode != 0:
        return {'verdict': 'PYFAIL', 'detail': py.stderr[-600:]}
    exe, failed = (compile_formal(path, formal) if formal
                   else compile_gimple(src, path))
    if failed:
        return failed
    try:
        got = run_captured([exe], subject='the compiled program')
    except BudgetExceeded as e:
        return {'verdict': 'TIMEOUT', 'detail': str(e)}
    finally:
        try:
            os.unlink(exe)
        except OSError:
            pass
    if got.returncode != py.returncode:
        return {'verdict': 'CRASH', 'want': py.stdout, 'got': got.stdout,
                'detail': 'exit %d, CPython exit %d\n%s' % (
                    got.returncode, py.returncode, got.stderr[-400:])}
    if got.stdout != py.stdout:
        return {'verdict': 'WRONG', 'want': py.stdout, 'got': got.stdout, 'detail': ''}
    return {'verdict': 'OK'}


def run_child(path: str, formal: str = None) -> dict:
    """Run `one(path)` in a separate interpreter, so one program's crash or
    leftover compiler state cannot touch the next."""
    try:
        r = subprocess.run([sys.executable, os.path.abspath(__file__), '--one', path]
                           + ([formal] if formal else []),
                           capture_output=True, text=True, timeout=ONE_TIMEOUT_S,
                           cwd=HERE)
    except subprocess.TimeoutExpired:
        return {'verdict': 'TIMEOUT', 'detail': 'the compiler child did not finish'}
    for line in reversed(r.stdout.splitlines()):
        if line.startswith('PYDIFF '):
            return json.loads(line[7:])
    return {'verdict': 'ERROR', 'detail': 'the compiler process died (exit %d)\n%s' % (
        r.returncode, r.stderr[-600:])}


def first_difference(want: str, got: str) -> str:
    w, g = want.splitlines(), got.splitlines()
    for i in range(max(len(w), len(g))):
        a = w[i] if i < len(w) else '<no line>'
        b = g[i] if i < len(g) else '<no line>'
        if a != b:
            return 'line %d\n  CPython : %s\n  compiled: %s' % (i + 1, a[:200], b[:200])
    return 'the outputs differ only in trailing whitespace'


def report(name: str, res: dict) -> str:
    out = ['%s  %s' % (res['verdict'], name)]
    if 'want' in res:
        out.append(first_difference(res['want'], res['got']))
    if res.get('detail'):
        out.append(res['detail'].rstrip())
    return '\n'.join(out)


def main(argv: list) -> int:
    if len(argv) in (2, 3) and argv[0] == '--one':
        try:
            res = one(*argv[1:])
        except (subprocess.TimeoutExpired, BudgetExceeded) as e:
            res = {'verdict': 'TIMEOUT', 'detail': 'CPython or gcc did not finish: ' + str(e)}
        print('PYDIFF ' + json.dumps(res))
        return 0
    jobs, out_dir, show, paths, formal = 8, None, False, [], None
    i = 0
    while i < len(argv):
        if argv[i] == '-j':
            jobs = int(argv[i + 1]); i += 2
        elif argv[i] == '--out':
            out_dir = argv[i + 1]; i += 2
        elif argv[i] == '--formal':
            formal = 'arm64'; i += 1
            if i < len(argv) and argv[i] in ('arm64', 'x86_64'):
                formal = argv[i]; i += 1
        elif argv[i] == '--show':
            show = True; i += 1
        else:
            paths.append(argv[i]); i += 1
    files = []
    for p in paths:
        if os.path.isdir(p):
            for root, _dirs, names in os.walk(p):
                files += [os.path.join(root, n) for n in sorted(names) if n.endswith('.py')]
        else:
            files.append(p)
    files = [os.path.abspath(f) for f in files]
    if not files:
        raise SystemExit(__doc__)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        results = list(ex.map(lambda f: run_child(f, formal), files))
    tally = {}
    for f, res in zip(files, results):
        v = res['verdict']
        tally[v] = tally.get(v, 0) + 1
        if v == 'OK':
            continue
        name = os.path.relpath(f)
        text = report(name, res)
        if show:
            print(text + '\n')
        else:
            print('%-8s %s' % (v, name))
        if out_dir:
            with open(os.path.join(out_dir, os.path.basename(f)[:-3] + '.txt'), 'w') as fh:
                fh.write(text + '\n')
                if 'want' in res:
                    fh.write('\n--- CPython stdout ---\n' + res['want'])
                    fh.write('\n--- compiled stdout ---\n' + res['got'])
    print('%d programs: %s' % (len(files), ', '.join(
        '%s %d' % (k, tally[k]) for k in sorted(tally))))
    return 1 if any(tally.get(k) for k in BAD) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
