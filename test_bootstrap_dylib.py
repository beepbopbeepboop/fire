#!/usr/bin/env python3
"""tools/bootstrap_dylib.py on a toy closure: closure walk, the per-module
verdicts of `use` (SAME / DIFF / ERROR, never an opaque failure), report.json,
and the exit status. The real closure takes ~25 minutes; this takes seconds
because the stage binaries are stand-in shell scripts driven through the
script's own --ref-cmd/--stage-cmd/`build` argv seam."""
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
TIMEOUT_S = 120  # a hang is a failure; the toy runs in seconds
TOOL = os.path.join(HERE, 'tools', 'bootstrap_dylib.py')

# `dump <file>` writes <basename>.out holding the file's text with `MARK`
# applied: the "reference" and the stand-in stage binaries differ only in MARK.
DUMPER = '''#!/bin/sh
# usage: dumper MARK [build ENTRY -o OUT | --dump FILE]
mark="$1"; shift
case "$1" in
  build) shift; out=""; while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done
         mkdir -p "$(dirname "$out")"
         printf '#!/bin/sh\\nexec "%s" "%s" "$@"\\n' "$0" "$mark" > "$out"
         chmod +x "$out" ;;
  --dump) f="$1"; shift; f="$1"
          case "$f" in *c.py) echo boom >&2; exit 3;; esac
          b=$(basename "$f" .py)
          { cat "$f"; echo "# $mark"; case "$f" in *b.py) echo "# $mark-extra";; esac; } > "$b.out" ;;
esac
'''


def run(args, cwd):
    return subprocess.run([sys.executable, TOOL] + args, cwd=cwd,
                          capture_output=True, text=True, timeout=TIMEOUT_S)


def make_tree(d):
    for name, src in {
        'app.py': 'import a\nfrom b import x\nimport c\nimport jit.skipme\n',
        'a.py': 'import b\n', 'b.py': 'x = 1\n', 'c.py': 'y = 2\n',
        'jit/skipme.py': 'z = 3\n', 'unrelated.py': 'import os\n',
    }.items():
        p = os.path.join(d, name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, 'w') as f:
            f.write(src)


def test_closure_walk():
    with tempfile.TemporaryDirectory() as d:
        make_tree(d)
        r = run(['closure', '--root', d, '--entry', 'app.py'], d)
        assert r.returncode == 0, r.stderr
        assert r.stdout.split() == ['app.py', 'a.py', 'b.py', 'c.py'], r.stdout
        r = run(['closure', '--root', d, '--entry', 'app.py', '--exclude', ''], d)
        assert 'jit/skipme.py' in r.stdout.split(), r.stdout


def test_use_reports_per_module_verdicts():
    with tempfile.TemporaryDirectory() as d:
        make_tree(d)
        dumper = os.path.join(d, 'dumper.sh')
        with open(dumper, 'w') as f:
            f.write(DUMPER)
        os.chmod(dumper, 0o755)
        work = os.path.join(d, 'work')
        # stage A is a stand-in that marks its dumps "A"; the reference marks "R",
        # so every module that dumps at all must be reported as a divergence.
        stage_a = os.path.join(work, 'stageA', 'mojo')
        os.makedirs(os.path.dirname(stage_a))
        with open(stage_a, 'w') as f:
            f.write(f'#!/bin/sh\nexec {dumper} A "$@"\n')
        os.chmod(stage_a, 0o755)
        r = run(['use', '--root', d, '--entry', 'app.py', '--work', work, '-j', '2',
                 '--ref-cmd', f'{dumper} R --dump {{file}}',
                 '--stage-cmd', '{bin} --dump {file}'], d)
        assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
        rep = json.load(open(os.path.join(work, 'report.json')))
        rows = {m['path']: m for m in rep['modules']}
        assert set(rows) == {'app.py', 'a.py', 'b.py', 'c.py'}, rows.keys()
        assert rows['b.py']['ref_vs_A'][0] == 'DIFF', rows['b.py']
        assert 'b.out' in rows['b.py']['ref_vs_A'][1], rows['b.py']
        # c.py's dump exits 3 on both sides: an ERROR naming the exit code, not a crash.
        assert rows['c.py']['ref_vs_A'][0] == 'ERROR', rows['c.py']
        assert 'exit 3' in rows['c.py']['ref_vs_A'][1], rows['c.py']
        assert 'DIVERGES b.py' in r.stdout, r.stdout


def test_use_without_stage_a_is_a_clear_error():
    with tempfile.TemporaryDirectory() as d:
        make_tree(d)
        r = run(['use', '--root', d, '--entry', 'app.py', '--work', os.path.join(d, 'w')], d)
        assert r.returncode == 2 and 'run `build` first' in r.stderr, (r.returncode, r.stderr)


def test_use_identical_modules_exit_zero():
    with tempfile.TemporaryDirectory() as d:
        make_tree(d)
        os.remove(os.path.join(d, 'c.py'))
        with open(os.path.join(d, 'app.py'), 'w') as f:
            f.write('import a\nfrom b import x\n')
        dumper = os.path.join(d, 'dumper.sh')
        with open(dumper, 'w') as f:
            f.write(DUMPER.replace('*b.py) echo "# $mark-extra";;', '*never) :;;'))
        os.chmod(dumper, 0o755)
        work = os.path.join(d, 'work')
        stage_a = os.path.join(work, 'stageA', 'mojo')
        os.makedirs(os.path.dirname(stage_a))
        with open(stage_a, 'w') as f:
            f.write(f'#!/bin/sh\nexec {dumper} R "$@"\n')
        os.chmod(stage_a, 0o755)
        # `{bin} build ...` of the stand-in rewrites stage B as another stand-in
        # that dumps with the same mark, so all three agree.
        r = run(['use', '--root', d, '--entry', 'app.py', '--work', work, '-j', '2',
                 '--ref-cmd', f'{dumper} R --dump {{file}}',
                 '--stage-cmd', '{bin} --dump {file}'], d)
        assert r.returncode == 0, (r.stdout, r.stderr)
        rep = json.load(open(os.path.join(work, 'report.json')))
        assert all(m['ok'] for m in rep['modules']), rep


if __name__ == '__main__':
    for n, f in sorted(globals().items()):
        if n.startswith('test_') and callable(f):
            f()
            print('ok', n)
