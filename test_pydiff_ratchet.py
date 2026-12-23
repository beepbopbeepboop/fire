#!/usr/bin/env python3
"""Ratchet over tools/pydiff_corpus: every program listed in
tools/pydiff_ok.txt must keep printing exactly what CPython prints.

    python3 test_pydiff_ratchet.py            # check the listed programs
    python3 test_pydiff_ratchet.py --update   # also run the rest of the corpus
                                              # and ADD newly passing programs
    python3 test_pydiff_ratchet.py --formal [--update]
                                              # the same for the formal backend,
                                              # over the whole corpus

The list may only grow. A program that stops matching CPython is a
regression, whoever's change it was; fix the change, or if the program itself
was wrong, remove its line in the same commit and say why.

`--formal` runs every program on both architectures, because that takes about
a minute. Most are refused, which is allowed. What is not: a program in
tools/pydiff_formal_ok.txt that no longer matches, and one outside
`FORMAL_KNOWN` that is built and then prints the wrong thing or dies.

Before any corpus program runs, `_budget_pin` checks the run budgets in
`tools/pydiff.py` structurally (the `test_selfhost_run_budget_pin.py`
pattern): both runs in `one()` -- the CPython oracle and the compiled image
-- go through `exec_budget.run_captured` (CPU-bounded), and the only wall
`timeout=` left in the file is the `--one` wrapper's composite
`ONE_TIMEOUT_S`. A wall-clock run bound reads a loaded gate machine as a
compiler failure (this file's own 2026-11-21 incident, and the red gate at
`6dbfea49f4` this ratchet was disabled for), so a wall run budget creeping
back fails here in milliseconds instead of after a 295-program run.
"""
import os
import sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'tools'))
import pydiff  # noqa: E402

CORPUS = os.path.join(HERE, 'tools', 'pydiff_corpus')
OK_LIST = os.path.join(HERE, 'tools', 'pydiff_ok.txt')
FORMAL_OK_LIST = os.path.join(HERE, 'tools', 'pydiff_formal_ok.txt')
FORMAL_ARCHES = ('arm64', 'x86_64')

# What the formal backend builds and does not get right, and why. A program
# here that stops being wrong fails the run until its line is removed.
_NO_UNWINDER = 'a runtime error exits 1: this path has no except edge'
_PAST_64_BITS = 'stops by name: an integer here is one 64-bit word'
_NO_POW = 'stops by name: a power of a float that needs the C library\'s pow'
FORMAL_KNOWN = {
    'min/try_except.py': _NO_UNWINDER,
    'flow/13_try_except_builtin.py': _NO_UNWINDER,
    'flow/15_try_finally_order.py': _NO_UNWINDER,
    'flow/35_global_constants.py': 'returning `s.upper() + "!"` hands back a '
                                   'dead buffer',
    'min/none_vs_zero.py': 'None and 0 are the same word',
    'params/11_return_int_or_none.py': 'None and 0 are the same word: '
                                       'printing it stops',
    'flow/19_int_floor_mod_negative.py': _PAST_64_BITS,
    'flow/20_big_ints.py': _PAST_64_BITS,
    'min/big_int_bitwise.py': _PAST_64_BITS,
    'min/big_int_sorts.py': _PAST_64_BITS,
    'strings/15_str_repr_ints.py': _PAST_64_BITS,
    'strings/33_int_from_str.py': _PAST_64_BITS,
    'flow/23_mixed_int_float.py': _NO_POW,
    'flow/24_builtin_numeric.py': _NO_POW,
}

# Programs still under active repair that must at least STOP CRASHING. They
# are deliberately NOT in pydiff_ok.txt: their stdout still differs from
# CPython, so adding them there would make the ratchet red. This is the pin
# for the narrower promise "the compiled program reaches its end", which is
# the regression the mixed-return ABI fixes closed.
NO_CRASH = [
    'flow/04_ternary_mixed_types.py',
    'flow/33_mixed_type_variable.py',
    'params/10_none_or_value_arg.py',
    'funcs/30_dispatch_dict_by_string.py',
    'params/40_dispatch_table_of_defs.py',
    'containers/11_in_list_needles.py',
    # These three were removed in a pass that also promoted their siblings,
    # but they still print something other than CPython (measured: WRONG, not
    # OK), so they keep only the narrower promise -- and the crash pin with it.
    'containers/05_mixed_list.py',
    'funcs/37_enumerate_zip_unpack.py',
    'containers/36_dict_membership_views.py',
]


def _budget_pin() -> list:
    """Structural failures in tools/pydiff.py's run budgets ([] = pinned).

    All structural, no child process: `exec_budget.py --check` clean (no
    wall run site), every wall `timeout=` that remains is the `--one`
    wrapper's `ONE_TIMEOUT_S` (it bounds a compile+run child, composed
    above both inner budgets), and `one()` holds exactly two
    `run_captured` calls -- the CPython oracle and the compiled image."""
    import ast
    sys.path.insert(0, HERE)
    from exec_budget import check_files, wall_timeout_lines
    subject = os.path.join(HERE, 'tools', 'pydiff.py')
    fails = []
    if check_files([subject]) != 0:
        fails.append('exec_budget.py --check is red on tools/pydiff.py '
                     '(a wall-clock run bound is back)')
    with open(subject, encoding='utf-8') as f:
        tree = ast.parse(f.read(), filename=subject)
    wall = set(wall_timeout_lines(tree))
    wrapper = 0
    for n in ast.walk(tree):
        if not (isinstance(n, ast.Call) and n.keywords):
            continue
        for k in n.keywords:
            if k.arg == 'timeout' and ast.unparse(k.value) == 'ONE_TIMEOUT_S':
                wrapper += 1
                wall.discard(n.lineno)
    if wall:
        fails.append(f'line(s) {sorted(wall)} pass a wall timeout= that is '
                     f'not the ONE_TIMEOUT_S wrapper; runs go through '
                     f'run_captured (CPU-bounded)')
    if wrapper != 1:
        fails.append(f'{wrapper} timeout=ONE_TIMEOUT_S site(s) in '
                     f'tools/pydiff.py, want exactly 1 (the --one wrapper '
                     f'in run_child)')
    fn = next((n for n in ast.walk(tree)
               if isinstance(n, ast.FunctionDef) and n.name == 'one'), None)
    if fn is None:
        fails.append('no function one() in tools/pydiff.py')
    else:
        nruns = sum(1 for n in ast.walk(fn) if isinstance(n, ast.Call)
                    and ast.unparse(n.func) == 'run_captured')
        if nruns != 2:
            fails.append(f'one() holds {nruns} run_captured call(s), want '
                         f'exactly 2 (the CPython oracle and the compiled '
                         f'image)')
    return fails


def corpus_files() -> list:
    out = []
    for root, _dirs, names in os.walk(CORPUS):
        for n in sorted(names):
            if n.endswith('.py'):
                out.append(os.path.relpath(os.path.join(root, n), CORPUS))
    return sorted(out)


def listed() -> list:
    if not os.path.exists(OK_LIST):
        return []
    return [l.strip() for l in open(OK_LIST) if l.strip() and not l.startswith('#')]


def run_all(rels: list) -> dict:
    jobs = min(8, os.cpu_count() or 2)
    paths = [os.path.join(CORPUS, r) for r in rels]
    with ThreadPoolExecutor(max_workers=jobs) as ex:
        results = list(ex.map(pydiff.run_child, paths))
    return {r: res for r, res in zip(rels, results)}


def _listed_in(path: str) -> list:
    with open(path) as fh:
        return [l.split() for l in fh if l.strip() and not l.startswith('#')]


def formal_main(update: bool) -> int:
    """The whole corpus on both architectures; see the module docstring."""
    rels = corpus_files()
    todo = [(arch, rel) for arch in FORMAL_ARCHES for rel in rels]
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 2)) as ex:
        results = dict(zip(todo, ex.map(
            lambda job: pydiff.run_child(os.path.join(CORPUS, job[1]), job[0]),
            todo)))
    want = {tuple(row) for row in _listed_in(FORMAL_OK_LIST)}
    fails = [f'{arch} {rel}: listed but not in the corpus'
             for arch, rel in sorted(want - set(todo))]
    broken = set()
    for (arch, rel), res in results.items():
        verdict = res['verdict']
        if verdict in ('WRONG', 'CRASH', 'TIMEOUT'):
            broken.add(rel)
        if (arch, rel) in want and verdict != 'OK' or (
                rel in broken and rel not in FORMAL_KNOWN
                and verdict not in ('OK', 'REFUSED', 'ERROR')):
            fails.append(f'{arch} {rel}: {verdict}\n'
                         + pydiff.report(rel, res))
    fails += [f'{rel}: in FORMAL_KNOWN ({why}) but no longer wrong; '
              f'remove its line' for rel, why in FORMAL_KNOWN.items()
              if rel not in broken]
    for f in fails:
        print('  FAIL  ' + f.replace('\n', '\n        '))
    fresh = {job for job, res in results.items()
             if res['verdict'] == 'OK'} - want
    if update and fresh and not fails:
        with open(FORMAL_OK_LIST, 'w') as fh:
            fh.write('# Programs in tools/pydiff_corpus the formal backend '
                     'gets right. May only grow.\n')
            for arch, rel in sorted(want | fresh):
                fh.write(f'{arch} {rel}\n')
    print('%d newly passing%s' % (len(fresh), ', added' if update and fresh
                                  and not fails else ''))
    print('%d listed, %d programs run on %d architectures, %d failure(s)' % (
        len(want), len(rels), len(FORMAL_ARCHES), len(fails)))
    return 1 if fails else 0


def main(argv: list) -> int:
    pin_fails = _budget_pin()
    if pin_fails:
        for f in pin_fails:
            print('  FAIL  pydiff run budget: ' + f)
        print('1 failure(s)')
        return 1
    update = '--update' in argv
    if '--formal' in argv:
        return formal_main(update)
    want = listed()
    missing = [r for r in want if not os.path.exists(os.path.join(CORPUS, r))]
    todo = corpus_files() if update else want
    results = run_all([r for r in todo if r not in missing])
    bad = [r for r in want if r in results and results[r]['verdict'] != 'OK']
    no_crash = [r for r in NO_CRASH if r not in results]
    if no_crash:
        results.update(run_all(no_crash))
    for r in NO_CRASH:
        if results.get(r, {}).get('verdict') == 'CRASH':
            print('  CRASH %s: compiled program still dies' % r)
            bad.append(r)
    for r in missing:
        print('  FAIL  %s: listed but not in the corpus' % r)
    for r in bad:
        print('  FAIL  %s: %s' % (r, results[r]['verdict']))
        print('        ' + pydiff.report(r, results[r]).replace('\n', '\n        '))
    fixed = []
    if update:
        fixed = [r for r in corpus_files() if r not in want
                 and results.get(r, {}).get('verdict') == 'OK']
        if fixed and not bad and not missing:
            with open(OK_LIST, 'w') as fh:
                fh.write('# Programs in tools/pydiff_corpus that match CPython. May only grow.\n')
                for r in sorted(set(want) | set(fixed)):
                    fh.write(r + '\n')
        print('  %d newly passing program(s) %s' % (
            len(fixed), 'added to tools/pydiff_ok.txt' if fixed and not bad else 'found'))
    print('%d listed programs checked, %d failure(s)' % (len(want), len(bad) + len(missing)))
    return 1 if (bad or missing) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
