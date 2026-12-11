#!/usr/bin/env python3
"""A subscript read of a heterogeneous list after an in-place mutation picks
the slot's accessor from the LIVE kinds row, not from a compile-time snapshot.

A heterogeneous scalar literal records its per-slot kinds twice: on the VALUE
(`mojo_list_set_kinds`, which every in-place mutator keeps in step with the
slots) and as a compile-time entry in `gen._struct_slot_kinds`. The snapshot
cannot see a `sort` / `reverse` / `del` / `pop`, so a literal-index read after
one used the accessor the slot USED to need: `ys = [1, 2.5]; ys.reverse();
print(ys[0])` printed the double's IEEE bits as an integer, and `del zs[0]`
read the plain int 3 as a double. The fix (`_ls_list` in emit_calls.py) lets
a value with a live row skip the static entry and read through the runtime.

Each case is a function body run TWICE: compiled through the GIMPLE backend,
and by CPython on the same text. stdout must agree, and CPython is the oracle,
so a divergence is the compiler's, not the test's.

Run:  python3 test_container_subscript_static_kinds.py [-v]
"""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from exec_budget import run_captured  # noqa: E402
RUNTIME = os.path.join(HERE, 'runtime')

COMPILE_TIMEOUT_S = 300

# (name, body). Each body is a list of statements run inside `def f():`.
CASES = [
    # The doc's measured rows (the reads after the mutation).
    ('reverse_mixed', [
        'ys = [1, 2.5]', 'ys.reverse()', 'print(ys[0])']),
    ('del_mixed', [
        'zs = [1, 2.5, 3]', 'del zs[0]', 'print(zs[1])']),
    ('sort_mixed', [
        'ws = [3, 2**100, 2.5]', 'ws.sort()', 'print(ws[0])', 'print(ws[2])']),
    # One shape per other in-place mutator, each with a read AFTER it.
    ('pop_mixed', [
        'vs = [3, 2**100, 2.5]', 'vs.pop(0)', 'print(vs[0])', 'print(vs[1])']),
    ('append_mixed', [
        'a = [1, 2.5]', 'a.append(7)', 'print(a[2])', 'print(a[1])']),
    ('insert_mixed', [
        'b = [1, 2.5]', 'b.insert(0, 2.5)', 'print(b[0])', 'print(b[1])']),
    # An int needle. (`remove` with a FLOAT needle truncated the needle to
    # int64_t and raised; it has its own cases in test_container_membership.py.)
    ('remove_mixed', [
        'c = [1, 2.5, 3]', 'c.remove(3)', 'print(c[0])', 'print(c[1])']),
    ('extend_mixed', [
        'd = [1, 2.5]', 'd.extend([9, 8.5])', 'print(d[3])', 'print(d[2])']),
    # `mojo_list_extend` used to double-stamp the kinds row when both lists
    # had one (one 'i' byte per appended slot from the plain append, then
    # the source's whole row on top), so slot 3 above read as 'i' and
    # printed 8.5's IEEE bits as an integer. Fixed upstream in 87bc29eb8
    # (per-slot kinded push, bulk inherit removed); `extend_mixed` is its
    # pinning case -- it fails against the pre-fix runtime with exactly
    # that decimal. These three shapes pin the same invariant from the
    # other sides the fix had to keep: a str slot carried under its own
    # kind, self-alias (the copy path), and `[0, *s]` (fresh dst built by
    # spread onto an int head).
    ('extend_mixed_str', [
        'd = [1, 2.5]', 'd.extend([9, "x"])',
        'print(d[3])', 'print(d[2])', 'print(d[1])']),
    ('extend_self_alias', [
        'ys = [1, 2.5]', 'ys.extend(ys)',
        'print(ys[0])', 'print(ys[1])', 'print(ys[2])', 'print(ys[3])']),
    ('spread_onto_int', [
        's = [1, 2.5]', 'e = [0, *s]',
        'print(e[0])', 'print(e[1])', 'print(e[2])']),
    # The three repros of the extend-gained-row subscript bug (a list that
    # GAINED its kinds row via extend/spread/concat was read through one
    # static accessor; fixed by the fold-mark propagation in
    # `emit_infra.fold_kinds_may_mix`). The runtime row was correct in all
    # three (`print(xs)` was already right); the codegen never marked the
    # destination/result as row-carrying, so `_ls_list` never asked it.
    ('extend_float_onto_rowless', [
        'xs = [1, 2]', 'xs.extend([3.5])',
        'print(xs[0])', 'print(xs[2])', 'print(xs)']),
    ('spread_fresh', [
        's = [1, 2.5]', 'e = [*s]',
        'print(e[0])', 'print(e[1])', 'print(e)']),
    ('concat_mixed', [
        'xs = [1, 2]', 'ys = xs + [3.5]',
        'print(ys[0])', 'print(ys[2])', 'print(ys)']),
    # The same fold, two more kind mixes the shared predicate answers: a
    # string source beside ints (the element-type question) and a bool
    # source beside ints (the same 0/1 word, told apart only by the row's
    # 'b' byte -- the question the append arm's bool path exists for).
    ('extend_str_onto_int', [
        'xs = [1]', 'xs.extend(["a"])',
        'print(xs[1])', 'print(xs[0])']),
    ('extend_bool_onto_int', [
        'xs = [1, 2]', 'xs.extend([True])',
        'print(xs[0])', 'print(xs[2])', 'print(xs)']),
    ('slice_assign_mixed', [
        'e = [1, 2.5, 3]', 'e[0:1] = [7.5]', 'print(e[0])', 'print(e[2])']),
    # The replacement is itself a mixed literal, so its own row describes it.
    ('slice_assign_mixed_rhs', [
        'e = [1, 2.5, 3]', 'e[0:2] = [7.5, "x"]',
        'print(e[0])', 'print(e[1])', 'print(e[2])']),
    # Self-aliasing: the RHS row is the target's own row.
    ('slice_assign_self_alias', [
        'g = [1, 2.5]', 'g[0:1] = g', 'print(g[0])', 'print(g[2])']),
    ('del_slice_mixed', [
        'zs = [1, 2.5, 3]', 'del zs[0:2]', 'print(zs[0])']),
    # A slice whose SOURCE is runtime-kinded (`_slice_slot_kinds`'s
    # runtime-kind leaves, part4-part1-part2): the result keeps the source's
    # own kinds row, so every read and the repr must answer per slot, not
    # through the int fallback. Both the plain and the stepped runtime slice
    # go through those leaves.
    ('slice_runtime_kinded', [
        'xs = [1, 2.5, "a"]', 'ys = xs[1:]',
        'print(ys[0])', 'print(ys[1])', 'print(ys)']),
    ('slice_runtime_kinded_step', [
        'xs = [1, 2.5, "a", 4]', 'ys = xs[::2]',
        'print(ys[0])', 'print(ys[1])', 'print(ys)']),
    # Controls: must keep their current answers.
    ('reverse_uniform_control', [
        'u = [1, 2, 3]', 'u.reverse()', 'print(u[0])', 'print(u[2])']),
    # A homogeneous extend gains no row (the runtime's all-int fast path
    # keeps it allocation-free), so its reads stay on the static accessor --
    # and arithmetic on such a read keeps working. Pins the boundary the fix
    # must NOT cross: marking every extend would route plain-int reads
    # through the boxed reader.
    ('extend_uniform_control', [
        'xs = [1, 2]', 'xs.extend([3])',
        'print(xs[0])', 'print(xs[0] + 1)', 'print(xs[2])']),
    ('tuple_control', [
        't = (1, 2.5)', 'print(t[0])', 'print(t[1])']),
    ('pre_mutation_control', [
        'ys = [1, 2.5]', 'print(ys[0])', 'print(ys[1])']),
]


def _program(body):
    """The Mojo/Python text: `body` inside a function, called once."""
    lines = ['def f():'] + ['    ' + s for s in body] + ['f()', '']
    return '\n'.join(lines)


def _cpython(src, tmp):
    path = os.path.join(tmp, 'ref.py')
    with open(path, 'w') as f:
        f.write(src)
    p = run_captured([sys.executable, path])
    if p.returncode != 0:
        raise RuntimeError('CPython failed:\n' + p.stderr[-2000:])
    return p.stdout


def _compiled(src, tmp):
    """stdout of the program compiled through the GIMPLE backend."""
    from build_config import find_gcc
    from gimple_codegen import compile_to_gimple

    c_file = os.path.join(tmp, 'prog.c')
    exe = os.path.join(tmp, 'prog')
    with open(c_file, 'w') as f:
        f.write(compile_to_gimple(src))
    r = subprocess.run([find_gcc(), '-fgimple', '-I' + RUNTIME, '-o', exe,
                        c_file, os.path.join(RUNTIME, 'fire_runtime.c'),
                        '-lm'],
                       capture_output=True, text=True,
                       timeout=COMPILE_TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError('generated C rejected by gcc -fgimple:\n'
                           + r.stderr[-3000:])
    p = run_captured([exe])
    if p.returncode != 0:
        raise RuntimeError('compiled program exited %d:\n%s'
                           % (p.returncode, p.stderr[-2000:]))
    return p.stdout


def run_case(name, body):
    """(ok, detail) for one case: compiled stdout must equal CPython's."""
    src = _program(body)
    tmp = tempfile.mkdtemp(prefix='subscr_kinds_', dir=os.environ.get('TMPDIR'))
    try:
        want = _cpython(src, tmp)
        got = _compiled(src, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if got == want:
        return True, want
    return False, 'compiled:\n%s\ncpython:\n%s' % (got, want)


def test_subscript_after_mutation_matches_cpython():
    """Pytest-style entry: every case must match CPython."""
    failures = []
    for name, body in CASES:
        ok, detail = run_case(name, body)
        if not ok:
            failures.append('%s:\n%s' % (name, detail))
    assert not failures, '\n\n'.join(failures)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('-v', '--verbose', action='store_true')
    args = ap.parse_args()
    passed = failed = 0
    for name, body in CASES:
        try:
            ok, detail = run_case(name, body)
        except Exception as e:  # harness/compile failure is a FAIL, not a skip
            ok, detail = False, 'ERROR: %s' % e
        if ok:
            passed += 1
            if args.verbose:
                print('PASS %s' % name)
        else:
            failed += 1
            print('FAIL %s\n%s' % (name, detail))
    print('PASS=%d FAIL=%d of %d' % (passed, failed, len(CASES)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
