"""GIR self-host worklist part 6: `!a` / `!r` / `!s` on a literal f-string must lower the same
way in the self-hosted compiler as in the python-hosted reference.

`tools/pydiff_corpus/strings/10_fstring_conversions.py` is the corpus program. The reference
path already honours every conversion (`fire.py --dump-full` lowers `!a` through
`mojo_ascii_escape`); the self-hosted binary dropped them, because the conversion slot of the
`(kind, text, spec, conv)` tuples from `_parse_fstring_parts` is read through an untyped
`gen` and comes back as a boxed word, so `_conv == 'a'` never matches.

Needs the self-hosted binary: `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`, built by
`python3 tools/selfhost_probe.py build <dir>`. It FAILS when SELFHOST_OUT is unset or the
binary is missing; it does not skip. Run under tools/memslot.py --gb 8.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import COMPILE_TIMEOUT_S  # noqa: E402
PROGRAM = os.path.join(HERE, 'tools', 'pydiff_corpus', 'strings', '10_fstring_conversions.py')


def reference_guard() -> str:
    """Always-on guard for the python-hosted reference path, which already honours `!a`.

    Runs `fire.py --dump-full` on a copy of the corpus program in a scratch directory and
    requires one `mojo_ascii_escape` call per `!a` interpolation (two in the corpus file).
    This cannot show the self-hosted bug; it stops the reference path regressing while the
    self-hosted fix is pending. Returns '' on success, else a failure message.
    """
    work = tempfile.mkdtemp(prefix='gir6_ref_', dir=os.environ.get('TMPDIR') or None)
    try:
        src = os.path.join(work, os.path.basename(PROGRAM))
        shutil.copyfile(PROGRAM, src)
        proc = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), '--dump-full', src],
            cwd=work, capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
        if proc.returncode != 0:
            return 'reference dump-full exited %d:\n%s%s' % (proc.returncode, proc.stdout, proc.stderr)
        ci = os.path.join(work, os.path.splitext(os.path.basename(PROGRAM))[0] + '.ci')
        if not os.path.isfile(ci):
            return 'reference dump-full wrote no .ci file:\n' + proc.stdout + proc.stderr
        with open(ci, encoding='utf-8', errors='replace') as fh:
            n = len(re.findall(r'\bmojo_ascii_escape\s*\(', fh.read()))
        if n != 2:
            return 'expected 2 mojo_ascii_escape calls (two !a interpolations), found %d' % n
        return ''
    finally:
        shutil.rmtree(work, ignore_errors=True)


ROW_PROGRAM = '''\
def parts() -> list[tuple[str, str, str, str]]:
    var out: list[tuple[str, str, str, str]] = []
    out.append(("lit", "t", "", "a"))
    out.append(("expr", "x", "", ""))
    return out

def main():
    for kind, text, spec, conv in parts():
        if conv == "a":
            print("ascii", text)
        else:
            print("other", kind)
'''


def row_slot_guard() -> str:
    """Always-on, in-process: a `-> list[tuple[str, str, str, str]]` annotation must reach the
    loop that unpacks its rows. Before the fix the annotation recorded nothing for a list, so
    `for kind, text, spec, conv in parts()` typed every slot as the int64_t pair default and
    `conv` was declared `int64_t`, which is what the self-hosted `!a` arm compared against.
    Returns '' on success, else a failure message.
    """
    sys.path.insert(0, HERE)
    import gimple_codegen
    # The row table is not read here: the pipeline clears every private per-compile
    # accumulator on the generator it returns, so only the emitted C is observable.
    c_code, _gen = gimple_codegen._run_pipeline(ROW_PROGRAM)
    if not re.search(r'\bchar \* conv;', c_code):
        return 'loop slot conv is not declared char *; the row types did not reach the loop'
    return ''


def main() -> int:
    ref_err = reference_guard()
    if ref_err:
        print('FAIL: reference path: ' + ref_err)
        return 1
    row_err = row_slot_guard()
    if row_err:
        print('FAIL: list[tuple] row slots: ' + row_err)
        return 1
    out_dir = os.environ.get('SELFHOST_OUT', '')
    if not out_dir:
        print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
              'mojo_selfhost built by tools/selfhost_probe.py build')
        return 1
    if not os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')):
        print('FAIL: no self-hosted binary at %s' % os.path.join(out_dir, 'mojo_selfhost'))
        return 1
    if not os.path.isfile(PROGRAM):
        print('FAIL: corpus program missing: %s' % PROGRAM)
        return 1

    proc = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', os.path.abspath(out_dir), PROGRAM],
        capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    report = proc.stdout + proc.stderr
    line = next((ln for ln in report.splitlines()
                 if ln.startswith('10_fstring_conversions')), '')
    if not line:
        print('FAIL: probe printed no verdict line for 10_fstring_conversions:\n' + report)
        return 1
    if proc.returncode != 0 or ' identical' not in line or 'DIFFERENT' in line:
        print('FAIL: self-hosted dump differs from the reference:\n' + report)
        return 1
    print('PASS: ' + line)
    return 0


if __name__ == '__main__':
    sys.exit(main())
