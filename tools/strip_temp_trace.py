#!/usr/bin/env python3
"""Remove the env-gated `# TEMP-TRACE` instrumentation (GIR_TRACE_T1..) from the compiler sources.

Rules: a line tagged `# TEMP-TRACE` is deleted; a `def` whose own line or preceding comment carries the tag
(`_t3w`, `_t1_trace`) is deleted with its whole body; the module docstring of
tools/selfhost_gate_trace.py is the record of how to re-add them. Run with --check to list what it would touch.
"""
import re, sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
TAG = '# TEMP-TRACE'
SRC = ['mojo/middle', 'mojo/backend_gimple', 'mojo/ir', 'gimple_codegen.py']

def files():
    for s in SRC:
        p = ROOT / s
        yield from ([p] if p.is_file() else sorted(p.rglob('*.py')))

def strip(text):
    lines = text.split('\n'); out = []; i = 0
    while i < len(lines):
        ln = lines[i]
        m = re.match(r'(\s*)def (_t\d+w|_t\d+_trace)\b', ln)
        if m:
            ind = len(m.group(1)); i += 1
            while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > ind):
                i += 1
            while out and not out[-1].strip():
                out.pop()
            out.append(''); out.append('')
            continue
        if TAG in ln:
            ind = len(ln) - len(ln.lstrip())
            depth = ln.count('(') + ln.count('[') + ln.count('{') - ln.count(')') - ln.count(']') - ln.count('}')
            i += 1
            while depth > 0 and i < len(lines):          # a statement continued over several lines
                depth += lines[i].count('(') + lines[i].count('[') + lines[i].count('{') \
                    - lines[i].count(')') - lines[i].count(']') - lines[i].count('}')
                i += 1
            if ln.split(TAG)[0].rstrip().endswith(':'):   # a tagged block header takes its whole body
                while i < len(lines) and (not lines[i].strip() or len(lines[i]) - len(lines[i].lstrip()) > ind):
                    i += 1
            continue
        out.append(ln); i += 1
    return '\n'.join(out)

def main():
    check = '--check' in sys.argv
    for f in files():
        t = f.read_text()
        if TAG not in t and 'def _t3w' not in t:
            continue
        n = strip(t)
        print(f.relative_to(ROOT), t.count('\n') - n.count('\n'), 'lines')
        if not check:
            f.write_text(n)
main()
