#!/usr/bin/env python3
"""Build the self-hosted compiler once and compare its output with the reference's.

`test_selfhost.py` builds the binary into a temp dir and deletes it, so a failing
check says only "exit=1". This keeps the binary, then runs it on small probes and
diffs each `.ci` against `python3 fire.py --dump-full` of the same file, which is
how every startup crash and every wrong-output defect of the self-hosted compiler
was found (the self-host closure notes). Typical use:

    python3 tools/memcap.py --limit-gb 30 -- python3 tools/selfhost_probe.py build <dir>
    python3 tools/memcap.py --limit-gb 24 -- python3 tools/selfhost_probe.py probe <dir> prog1.mojo
    python3 tools/memcap.py --limit-gb 24 -- python3 tools/selfhost_probe.py probe <dir> corpus pydiff:40
    python3 tools/memcap.py --limit-gb 24 -- python3 tools/selfhost_probe.py chain <dir> digits:acc [--file prog.mojo]
    # a crash: ASLR matters, lldb must run with it ON
    lldb -b -o 'settings set target.disable-aslr false' \
         -o 'run --dump-full prog.mojo' -o 'bt 12' /tmp/shb/mojo_selfhost
    # an AttributeError: break where it is raised
    lldb ... -o 'breakpoint set -n mojo_raise_attribute_error' ...

`SELFHOST_PROBE_DEBUG=1` on `build` keeps the debug info (dsymutil) so lldb shows `file.py:line` and locals.
`SELFHOST_PROBE_KEEP=1` on `build` puts the work dir at `<dir>/work`, kept; add `FIRE_KEEP_BUILD_SCRATCH=1` and a failed build
leaves `<dir>/work/.fire.build/fire.ci` (the file a gcc error names).
`build` takes about 15 minutes and 10 GB; `probe` takes seconds per file. ALWAYS run under tools/memcap.py
(above), and ONE build or probe at a time: a reboot on 2026-11-27 followed several builds and a
probe run going at once.

On top of memcap, every run of the built binary is bounded here too: a wall-clock limit and a
resident-set limit, and a child that passes either is stopped with a plain SIGTERM (this tool's own
child) and reported as TIMEOUT / RSS-LIMIT. memcap is the machine-wide guard; this one just makes
the verdict say which run was the runaway.

Program sets: `corpus` is tools/selfhost_programs/*.mojo (small programs, one defect class each);
`pydiff:N` is the first N programs of tools/pydiff_ok.txt.

Each probe's verdict is `identical` (both wrote the same `.ci`), `refused` (the
reference declined to make a single `.ci` and the binary declined with the same
sentence and exit code — agreement, not a divergence; see `classify`), or
`DIFFERENT`. Only the last counts against the run.

`chain <dir> <fn:param> [...] [--file <prog.mojo>]` (GIR self-host worklist part 9 part 1)
runs ONE program through the reference and through `<dir>/mojo_selfhost` with
`GMH_PARAM_CHAIN` set to the pairs, parses the `PARAM-CHAIN` stderr lines the compiler
prints (`_gmh_trace_param_chain`), and prints the four steps of each pair from each side.
For each pair it names the FIRST step, in chain order, whose value differs. Exit 0 only
when every pair matches on all four steps. The default program is
`tools/pydiff_corpus/funcs/32_recursion_accumulator.py`. It needs the binary built by
`build` and does not build one itself; it refuses, naming the path, when it is absent.
"""
import difflib
import os
import re
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


import contextlib


@contextlib.contextmanager
def _build_workdir(out_dir: str):
    """The directory `build` compiles in.

    A fresh temp dir that is deleted afterwards, as before; with `SELFHOST_PROBE_KEEP=1` it is
    `<out_dir>/work` and is KEPT, so a failed build leaves its `.fire.build/fire.ci` (and the
    gcc client unit) to read. A failed link used to leave nothing but the one-line gcc message,
    and `/tmp` is cleared about daily on this machine, so a kept dir belongs under the artifact
    directory, never `/tmp`."""
    if os.environ.get('SELFHOST_PROBE_KEEP'):
        td = os.path.join(os.path.abspath(out_dir), 'work')
        shutil.rmtree(td, ignore_errors=True)
        os.makedirs(td)
        yield td
        return
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        yield td


def build(out_dir: str) -> int:
    sys.path.insert(0, ROOT)
    import tempfile
    import test_selfhost as T
    if os.environ.get('SELFHOST_PROBE_DEBUG'):
        # The build's own defaults are `-O0 -g2`, which is what lldb needs to show
        # LOCALS (`frame variable`) as well as `file.py:line` through the `#line`
        # directives; `-g1 -O1` had only the line tables ("variable not available").
        sys.path.insert(0, ROOT)
        import fire
        # macOS keeps DWARF in the .o files, which `build_executable` deletes after
        # linking; `dsymutil` right after the link folds it into `<exe>.dSYM`.
        _real_run = fire.subprocess.run

        def _run_with_dsym(cmd, *a, **k):
            r = _real_run(cmd, *a, **k)
            if (isinstance(cmd, list) and '-o' in cmd and r.returncode == 0
                    and os.path.basename(cmd[cmd.index('-o') + 1]) == 'mojo_selfhost'):
                _real_run(['dsymutil', cmd[cmd.index('-o') + 1]], capture_output=True)
            return r
        fire.subprocess.run = _run_with_dsym
    out_dir = os.path.abspath(out_dir)  # the build runs from the work directory
    os.makedirs(out_dir, exist_ok=True)
    with _build_workdir(out_dir) as td:
        cwd = os.getcwd()
        os.chdir(td)
        try:
            exe = T.build(td)
            if not exe:
                print('build failed')
                return 1
            shutil.copy(exe, os.path.join(out_dir, 'mojo_selfhost'))
            if os.path.isdir(exe + '.dSYM'):
                dst = os.path.join(out_dir, 'mojo_selfhost.dSYM')
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(exe + '.dSYM', dst)
        finally:
            os.chdir(cwd)
    print('built', os.path.join(out_dir, 'mojo_selfhost'))
    return 0


MAX_SECONDS = 120
MAX_RSS_GB = 12


def _rss_gb(pid: int) -> float:
    r = subprocess.run(['ps', '-o', 'rss=', '-p', str(pid)], capture_output=True, text=True)
    try:
        return int(r.stdout.strip()) / (1024.0 * 1024.0)
    except ValueError:
        return 0.0


def run_bounded(cmd: list, cwd: str, env: dict = None) -> tuple:
    """`(returncode, stderr, note)` for one run of `cmd`, stopped with SIGTERM if it passes
    MAX_SECONDS of wall clock or MAX_RSS_GB of resident memory (polled every 0.1 s). Output goes
    to files, not pipes, so a chatty child cannot block on a full pipe while it is being watched.
    `env=None` inherits this process's environment."""
    import tempfile
    import time
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=err, env=env)
        start = time.time()
        note = ''
        while p.poll() is None:
            if time.time() - start > MAX_SECONDS:
                note = 'TIMEOUT'
            elif _rss_gb(p.pid) > MAX_RSS_GB:
                note = 'RSS-LIMIT'
            if note:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
                break
            time.sleep(0.1)
        err.seek(0)
        return p.returncode if p.returncode is not None else -1, err.read().decode('utf8', 'replace'), note


def expand(files: list) -> list:
    """`corpus` and `pydiff:N` stand for the durable program sets (see the module docstring)."""
    out: list = []
    for f in files:
        if f == 'corpus':
            d = os.path.join(HERE, 'selfhost_programs')
            out += [os.path.join(d, n) for n in sorted(os.listdir(d)) if n.endswith('.mojo')]
        elif f.startswith('pydiff:'):
            names = [ln.strip() for ln in open(os.path.join(HERE, 'pydiff_ok.txt'))
                     if ln.strip() and not ln.startswith('#')]
            import tempfile
            stage = tempfile.mkdtemp(prefix='pydiff_probe_')
            for n in names[:int(f.split(':')[1])]:
                dst = os.path.join(stage, n.replace('/', '_')[:-3] + '.mojo')
                shutil.copy(os.path.join(HERE, 'pydiff_corpus', n), dst)
                out.append(dst)
        else:
            out.append(f)
    return out


REFUSAL = 'cannot compile this program to a single .ci'


def classify(ref_rc: int, ref_out: str, ref_has_ci: bool,
             got_rc: int, got_out: str, got_has_ci: bool, diff: list) -> str:
    """One probe's verdict: 'identical', 'refused', or 'DIFFERENT'.

    'refused' is the second honest answer, not a divergence. Some programs in
    the durable sets are ones the REFERENCE declines to turn into a single
    `.ci`: a generator whose definitions live in the companion `.cpp` the
    one-string entry point cannot return makes it exit 1 saying "cannot
    compile this program to a single .ci: ...". The binary answering the same
    way — exit 1, that same sentence, no artifact — is the binary being RIGHT.
    It used to be reported as DIFFERENT because the only test was `rc == 0`,
    and that is how `params/41` was triaged as a self-host crash and filed as
    a worklist bug whose subject refuses exactly like the reference.

    Agreement has to be semantic, because a crash can look like a non-zero
    exit: the runtime's signal handler prints `BACKTRACE signal=` and exits
    `128 + sig`, so a crash is excluded on its exit code AND on that line.
    Anything either side wrote to a `.ci` is an artifact, not a refusal.
    """
    if not diff and ref_rc == 0 and got_rc == 0:
        return 'identical'
    if (ref_rc == 1 and got_rc == 1 and not ref_has_ci and not got_has_ci
            and REFUSAL in ref_out and REFUSAL in got_out
            and 'BACKTRACE signal=' not in got_out):
        return 'refused'
    return 'DIFFERENT'


def run_reference(src: str, cwd: str, env: dict = None):
    """`fire.py --dump-full` on the reference path, captured. The one reference runner: `probe`
    compares its `.ci` and refusal, `chain` reads its `PARAM-CHAIN` stderr."""
    return subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full', src],
                          cwd=cwd, env=env, capture_output=True, text=True)


CHAIN_STEPS = ('container_obs', 'noncontainer_obs', 'container_types', 'inferred')
# One `PARAM-CHAIN` line as `_gmh_trace_param_chain` prints it. Every step value is kept as the
# raw repr text, so two sides are compared exactly as printed.
CHAIN_LINE = re.compile(r'^PARAM-CHAIN (\S+) container_obs=(.*?) noncontainer_obs=(.*?)'
                        r' container_types=(.*?) inferred=(.*)$')
DEFAULT_CHAIN_PROGRAM = os.path.join(HERE, 'pydiff_corpus', 'funcs', '32_recursion_accumulator.py')


def parse_param_chain(text: str) -> dict:
    """`{'fn.param': {step: raw repr text}}` for every `PARAM-CHAIN` line in `text`; other lines
    are ignored."""
    rows = {}
    for ln in text.splitlines():
        m = CHAIN_LINE.match(ln)
        if m:
            rows[m.group(1)] = dict(zip(CHAIN_STEPS, m.groups()[1:]))
    return rows


def chain_key(pair: str) -> str:
    """`digits:acc` -> `digits.acc`, the name the trace prints."""
    fn, _, param = pair.partition(':')
    return fn.strip() + '.' + param.strip()


def chain_verdict(ref_row, got_row) -> tuple:
    """`(ok, text)` for one pair: the first step, in CHAIN_STEPS order, whose raw value differs,
    or a missing side. `ref_row` / `got_row` are the parsed rows, or None when that side printed
    no line for the pair."""
    missing = [name for name, row in (('reference', ref_row), ('self-hosted', got_row)) if row is None]
    if missing:
        return False, 'no PARAM-CHAIN line on the ' + ' or '.join(missing) + ' side'
    for step in CHAIN_STEPS:
        if ref_row[step] != got_row[step]:
            return False, 'first differing step: ' + step
    return True, 'all four steps identical'


def chain_main(args: list) -> int:
    """`chain <dir> <fn:param> [...] [--file <prog.mojo>]`. See the module docstring."""
    program = DEFAULT_CHAIN_PROGRAM
    if '--file' in args:
        i = args.index('--file')
        if i + 1 >= len(args):
            print('chain: --file needs a path', file=sys.stderr)
            return 2
        program = args[i + 1]
        del args[i:i + 2]
    if len(args) < 2 or any(':' not in a for a in args[1:]):
        print('usage: selfhost_probe.py chain <dir> <fn:param> [...] [--file <prog.mojo>]',
              file=sys.stderr)
        return 2
    # Absolute: the binary runs with cwd=work, so a relative path would resolve twice.
    out_dir, pairs = os.path.abspath(args[0]), args[1:]
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        print('chain: no self-hosted binary at ' + exe + ' (run `build` first)', file=sys.stderr)
        return 2
    if not os.path.isfile(program):
        print('chain: no program at ' + program, file=sys.stderr)
        return 2
    spec = ','.join(pairs)
    env = dict(os.environ, GMH_PARAM_CHAIN=spec)
    work = os.path.join(out_dir, 'chain')
    os.makedirs(work, exist_ok=True)
    src = os.path.join(work, os.path.basename(program))
    if os.path.abspath(program) != os.path.abspath(src):
        shutil.copy(program, src)
    ref = run_reference(src, work, env)
    ref_rows = parse_param_chain(ref.stdout + ref.stderr)
    rc, stderr, note = run_bounded([exe, '--dump-full', src], work, env)
    got_rows = parse_param_chain(stderr)
    print('program: ' + program)
    print('reference rc=%d, self-hosted rc=%d%s' % (ref.returncode, rc, ' ' + note if note else ''))
    bad = 0
    for pair in pairs:
        key = chain_key(pair)
        ref_row, got_row = ref_rows.get(key), got_rows.get(key)
        ok, text = chain_verdict(ref_row, got_row)
        bad += 0 if ok else 1
        print('\n%s' % pair)
        print('  %-18s %-34s %s' % ('step', 'reference', 'self-hosted'))
        for step in CHAIN_STEPS:
            r = ref_row[step] if ref_row else '-'
            g = got_row[step] if got_row else '-'
            mark = '' if r == g else '   <-- differs'
            print('  %-18s %-34s %s%s' % (step, r, g, mark))
        print('  ' + text)
    if bad:
        print('\n%d pair(s) differ or are missing' % bad)
    return 1 if bad else 0


def probe(out_dir: str, files: list) -> int:
    files = expand(files)
    out_dir = os.path.abspath(out_dir)   # the binary runs with cwd=work (see chain_main)
    exe = os.path.join(out_dir, 'mojo_selfhost')
    work = os.path.join(out_dir, 'probe')
    os.makedirs(work, exist_ok=True)
    bad = 0
    for f in files:
        name = os.path.splitext(os.path.basename(f))[0]
        src = os.path.join(work, name + '.mojo')
        if os.path.abspath(f) != os.path.abspath(src):    # already in the work dir: re-probe in place
            shutil.copy(f, src)
        ref_path = os.path.join(work, name + '.ci')
        # A re-probe in this work dir would otherwise credit a stale `.ci`
        # (left by the previous binary run) to a reference that refuses and
        # writes nothing this time.
        if os.path.exists(ref_path):
            os.unlink(ref_path)
        ref_run = run_reference(src, work)
        # The reference's own refusal is the answer the binary is compared
        # against (see classify), so its message has to be kept.
        ref_out = (ref_run.stdout or '') + (ref_run.stderr or '')
        ref_has_ci = os.path.exists(ref_path)
        ref = open(ref_path, encoding='utf8', errors='replace').read() if ref_has_ci else ''
        if ref_has_ci:
            os.replace(ref_path, os.path.join(work, name + '.ref'))
        rc, stderr, note = run_bounded([exe, '--dump-full', src], work)
        got_has_ci = os.path.exists(ref_path)
        got_b = open(ref_path, 'rb').read() if got_has_ci else b''
        try:
            got_b.decode()
            utf8 = 'utf8-ok'
        except UnicodeDecodeError:
            utf8 = 'BAD-UTF8'
        got = got_b.decode('utf8', errors='replace')
        diff = list(difflib.unified_diff(ref.split('\n'), got.split('\n'), 'ref', 'self',
                                         lineterm='', n=0))
        verdict = classify(ref_run.returncode, ref_out, ref_has_ci,
                           rc, stderr, got_has_ci, diff)
        if verdict == 'DIFFERENT' or utf8 != 'utf8-ok':
            bad += 1
        print('%-28s rc=%-4d %s %s (%d diff lines)%s' % (name, rc, utf8, verdict, len(diff),
                                                   ' ' + note if note else ''))
        if diff and '-v' in sys.argv:
            print('\n'.join(diff[:60]))
        if rc != 0:
            print('   stderr:', stderr.strip()[:200])
    return 1 if bad else 0


def main() -> int:
    if len(sys.argv) >= 3 and sys.argv[1] == 'build':
        return build(sys.argv[2])
    if len(sys.argv) >= 4 and sys.argv[1] == 'probe':
        return probe(sys.argv[2], [a for a in sys.argv[3:] if a != '-v'])
    if len(sys.argv) >= 3 and sys.argv[1] == 'chain':
        return chain_main(sys.argv[2:])
    print(__doc__)
    return 2


if __name__ == '__main__':
    sys.exit(main())
