#!/usr/bin/env python3
"""Closure-scale bisect of the S4/S5/S6 solver-adoption switches.

    python3 tools/memslot.py --gb 30 --minutes 120 --label tsolve-bisect -- \
        python3 tools/tsolve_closure_bisect.py <out_dir> [config ...]

A config is `off` (no switch), `all` (params+fields+locals), or any comma list of
`params`, `fields`, `locals` (`params,locals`). For each config this runs the REFERENCE
`python3 fire.py --dump-full fire.py` (the self-host closure) with the matching
`FIRE_TSOLVE_PARAMS/FIELDS/LOCALS=1` set, writes the C to `<out_dir>/<config>.ci`, then
`gcc -fgimple -fsyntax-only` over it and writes the compiler's errors to
`<out_dir>/<config>.err`. The one-line verdict per config is `<config> errors=<n>`.

This is the method doc/TYPE_SOLVER.md used on 2026-12-15 (the corpus runtime harness does not
generalize to the closure: lifted closures, temp-gen layouts and multi-module signature
snapshots only show up here). A flip of a default is safe only when `all` reports 0 errors AND
the fleet build + probe is `identical`. Each dump is ~12-15 GB and several minutes, so run it
under `tools/memslot.py`, one config at a time.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

SWITCHES = {'params': 'FIRE_TSOLVE_PARAMS', 'fields': 'FIRE_TSOLVE_FIELDS',
            'locals': 'FIRE_TSOLVE_LOCALS'}


def config_env(config: str) -> dict:
    env = dict(os.environ)
    for v in SWITCHES.values():
        env.pop(v, None)
    names = list(SWITCHES) if config == 'all' else ([] if config == 'off' else config.split(','))
    for n in names:
        if n not in SWITCHES:
            raise SystemExit(f'unknown switch {n!r} in config {config!r}')
        env[SWITCHES[n]] = '1'
    return env


def run_config(out_dir: str, config: str) -> int:
    from build_config import find_gcc
    ci = os.path.join(out_dir, config.replace(',', '+') + '.ci')
    err = os.path.join(out_dir, config.replace(',', '+') + '.err')
    work = os.path.join(out_dir, 'work_' + config.replace(',', '+'))
    os.makedirs(work, exist_ok=True)
    dump = subprocess.run([sys.executable, os.path.join(ROOT, 'fire.py'), '--dump-full',
                           os.path.join(ROOT, 'fire.py')],
                          cwd=work, env=config_env(config), capture_output=True)
    if dump.returncode != 0:
        print(f'{config} DUMP-FAILED rc={dump.returncode}: '
              f'{dump.stderr.decode("utf8", "replace")[-300:]}')
        return -1
    produced = os.path.join(work, 'fire.ci')  # `--dump-full fire.py` writes <stem>.ci in the cwd
    if not os.path.exists(produced):
        print(f'{config} DUMP-FAILED: no fire.ci in {work}')
        return -1
    os.replace(produced, ci)
    gcc = subprocess.run([find_gcc(), '-fgimple', '-I' + os.path.join(ROOT, 'runtime'),
                          '-fsyntax-only', '-x', 'c', ci],
                         capture_output=True, text=True)
    # gcc -fsyntax-only cannot see a REFUSED unit: the compiler prints `# ERROR: compiling imported
    # module ...` and the dump keeps only an `extern` stub for each function the module defined, which
    # type-checks and fails only at link time (2026-12-21: S6 refused module_shared's
    # `_gmi_collect_return_values` while the syntax check reported 0 errors). So count those lines too.
    refused = [ln for ln in dump.stderr.decode('utf8', 'replace').splitlines()
               if ln.startswith('# ERROR:')]
    with open(err, 'w') as f:
        f.write(gcc.stderr)
        for ln in refused:
            f.write(ln + '\n')
    n = sum(1 for ln in gcc.stderr.splitlines() if ': error:' in ln) + len(set(refused))
    print(f'{config} errors={n} (refused units: {len(set(refused))})  ({err})')
    return n


def main(argv: list) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    out_dir = argv[1]
    os.makedirs(out_dir, exist_ok=True)
    configs = argv[2:] or ['off', 'all']
    worst = 0
    for c in configs:
        n = run_config(out_dir, c)
        worst = max(worst, n)
    return 0 if worst == 0 else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv))
