#!/usr/bin/env python3
"""First divergence between the Python compiler and a self-hosted binary.

Runs ONE input through two compilers that must agree — `python3 fire.py
--dump X` (the reference) and a self-hosted binary (`stage2/mojo --dump X`) —
with the determinism trace (`determinism_trace.py`) and its TEXT sidecar on,
then prints the first step at which the two streams differ, with the text each
side logged at that step. See tools/SELFHOST_TRACE_DIFF.md for the workflow.

    tools/selfhost_trace_diff.py INPUT.py --binary build/stage2/mojo
    tools/selfhost_trace_diff.py INPUT.py --binary ./mojo --context 4 --keep

Exit codes: 0 streams identical, 1 first divergence found (printed), 2 a run
could not be started or produced no trace (so nothing was compared).
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from detrace_diff import load  # the shared `<iota> <hash>` stream reader


def load_text(path):
    """{iota: text} from a sidecar of `<iota> <text...>` lines."""
    out = {}
    if not os.path.exists(path):
        return out
    with open(path, errors='replace') as f:
        for line in f:
            line = line.rstrip('\n')
            head, _, rest = line.partition(' ')
            if head.isdigit():
                out[int(head)] = rest
    return out


def run_side(name, argv, workdir, input_name, python_path):
    """Run one compiler in its own scratch dir so its `--dump` artifacts do not
    collide. Returns (returncode, hash_file, text_file, log_file)."""
    hash_file = os.path.join(workdir, 'trace.txt')
    text_file = os.path.join(workdir, 'trace_text.txt')
    log_file = os.path.join(workdir, 'run.log')
    for p in (hash_file, text_file):
        if os.path.exists(p):
            os.remove(p)
    env = dict(os.environ)
    env.update({'MOJO_TRACE': '1', 'MOJO_TRACE_FILE': hash_file,
                'MOJO_TRACE_TEXT': '1', 'MOJO_TRACE_TEXT_FILE': text_file})
    if python_path:
        env['PYTHONPATH'] = ROOT + os.pathsep + env.get('PYTHONPATH', '')
    with open(log_file, 'w') as log:
        rc = subprocess.run(argv, cwd=workdir, env=env, stdout=log,
                            stderr=subprocess.STDOUT).returncode
    return rc, hash_file, text_file, log_file


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('input', help='the source file both compilers dump')
    ap.add_argument('--binary', required=True,
                    help='self-hosted binary to compare (stage2/mojo)')
    ap.add_argument('--python', default=sys.executable,
                    help='interpreter for the reference (default: this one)')
    ap.add_argument('--context', type=int, default=3,
                    help='steps of context either side of the divergence')
    ap.add_argument('--keep', action='store_true',
                    help='keep the scratch dirs and print their paths')
    args = ap.parse_args()

    src = os.path.abspath(args.input)
    if not os.path.exists(src):
        print(f"no such input: {src}", file=sys.stderr)
        return 2
    binary = os.path.abspath(args.binary)
    if not os.path.exists(binary):
        print(f"no such binary: {binary}", file=sys.stderr)
        return 2

    base = tempfile.mkdtemp(prefix='selfhost_trace_')
    sides = {}
    for name, argv, pypath in (
            ('ref', [args.python, os.path.join(ROOT, 'fire.py'), '--dump', src], True),
            ('nat', [binary, '--dump', src], False)):
        wd = os.path.join(base, name)
        os.makedirs(wd)
        sides[name] = (wd,) + run_side(name, argv, wd, os.path.basename(src), pypath)
        print(f"{name}: rc={sides[name][1]}  log={sides[name][4]}")

    ref = load(sides['ref'][2]) if os.path.exists(sides['ref'][2]) else []
    nat = load(sides['nat'][2]) if os.path.exists(sides['nat'][2]) else []
    if not ref or not nat:
        print("a side produced no trace (is MOJO_TRACE support compiled into "
              "the binary? rebuild it from a closure that carries the hooks)",
              file=sys.stderr)
        return 2
    ref_text = load_text(sides['ref'][3])
    nat_text = load_text(sides['nat'][3])

    n = min(len(ref), len(nat))
    first = next((i for i in range(n) if ref[i] != nat[i]), None)
    if first is None and len(ref) == len(nat):
        print(f"streams identical ({n} steps)")
        rc = 0
    else:
        if first is None:
            first = n
            longer = 'ref' if len(ref) > len(nat) else 'nat'
            print(f"streams agree for {n} steps, then {longer} continues "
                  f"({abs(len(ref) - len(nat))} more)")
        else:
            print(f"first divergence at step index {first} "
                  f"(iota {ref[first][0]}):")
        lo = max(0, first - args.context)
        for j in range(lo, min(first + args.context + 1, max(len(ref), len(nat)))):
            ri = int(ref[j][0]) if j < len(ref) else None
            ni = int(nat[j][0]) if j < len(nat) else None
            mark = '   <<< first difference' if j == first else ''
            print(f"--- step {j}{mark}")
            print(f"  ref: {ref_text.get(ri, '<no text>') if ri else '<end>'}")
            print(f"  nat: {nat_text.get(ni, '<no text>') if ni else '<end>'}")
        rc = 1

    if args.keep:
        print(f"scratch kept: {base}")
    else:
        shutil.rmtree(base, ignore_errors=True)
    return rc


if __name__ == '__main__':
    sys.exit(main())
