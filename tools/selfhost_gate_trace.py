#!/usr/bin/env python3
"""Run ONE input through the Python reference and a self-hosted binary with the same
env-gated trace on, and diff the trace lines.

The tree carries NO trace lines at rest (tools/strip_temp_trace.py removes them all); add them
for one investigation, and strip them again, rebuilding and probing before the strip is
committed (an extra field read can change what the compiled compiler infers: see the
`fn_node` note in doc/SELFHOST_DIVERGENCE_WORKFLOW.md). A trace line has the form

    if os.environ.get('GIR_TRACE_T6'):  # TEMP-TRACE
        _t3w('T6 label field=' + str(x) + ...)

that write to `$GIR_TRACE_OUT` only when the gate variable is set. Put one at the
decision the first C hunk implies (see tools/selfhost_cdiff.py), build the binary, then:

    tools/selfhost_gate_trace.py X.mojo --binary gir-artifacts/sh40/mojo_selfhost --gate GIR_TRACE_T6
    tools/selfhost_gate_trace.py X.mojo --binary ./mojo_selfhost --gate GIR_TRACE_T6 --prefix 'T6 copy'

Prints the lines only the reference wrote (`-`) and only the binary wrote (`+`), as
sorted-unique sets: the first differing field names the cause. Lines are decoded with
errors=replace because a binary that reads a pointer as text writes non-UTF8.
Exit: 0 same, 1 differ, 2 a run wrote no trace (nothing compared).
See doc/SELFHOST_DIVERGENCE_WORKFLOW.md.
"""
import argparse
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def run(cmd, gate, out, timeout):
    env = dict(os.environ)
    env[gate] = '1'
    env['GIR_TRACE_OUT'] = out
    if os.path.exists(out):
        os.remove(out)
    subprocess.run(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                   timeout=timeout)
    if not os.path.exists(out):
        return None
    with open(out, 'rb') as f:
        return {line.decode('utf-8', 'replace').rstrip('\n') for line in f}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('input')
    ap.add_argument('--binary', required=True, help='self-hosted compiler (mojo_selfhost)')
    ap.add_argument('--gate', default='GIR_TRACE_T3', help='env var that enables the trace')
    ap.add_argument('--prefix', default='', help='only lines starting with this')
    ap.add_argument('--timeout', type=int, default=600)
    ap.add_argument('--max', type=int, default=30)
    a = ap.parse_args()
    inp = os.path.abspath(a.input)
    name = os.path.basename(inp)
    with tempfile.TemporaryDirectory(prefix='gate_trace_') as td:
        ref_dir = os.path.join(td, 'ref')
        bin_dir = os.path.join(td, 'bin')
        os.makedirs(ref_dir)
        os.makedirs(bin_dir)
        for d in (ref_dir, bin_dir):
            with open(inp, 'rb') as s, open(os.path.join(d, name), 'wb') as t:
                t.write(s.read())
        ref = run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full',
                   os.path.join(ref_dir, name)], a.gate, os.path.join(td, 'ref.trace'),
                  a.timeout)
        got = run([os.path.abspath(a.binary), '--dump-full', os.path.join(bin_dir, name)],
                  a.gate, os.path.join(td, 'bin.trace'), a.timeout)
    if ref is None or got is None:
        who = 'reference' if ref is None else 'binary'
        print('selfhost_gate_trace: %s wrote no trace (does that build read %s?)'
              % (who, a.gate), file=sys.stderr)
        return 2
    ref = {line for line in ref if line.startswith(a.prefix)}
    got = {line for line in got if line.startswith(a.prefix)}
    only_ref = sorted(ref - got)
    only_bin = sorted(got - ref)
    if not only_ref and not only_bin:
        print('traces identical (%d unique lines)' % len(ref))
        return 0
    for tag, lines in (('-', only_ref), ('+', only_bin)):
        for line in lines[:a.max]:
            print(tag + ' ' + line[:220])
        if len(lines) > a.max:
            print('%s ... %d more' % (tag, len(lines) - a.max))
    return 1


if __name__ == '__main__':
    sys.exit(main())
