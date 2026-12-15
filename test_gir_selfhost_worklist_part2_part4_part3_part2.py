"""Pin for the self-hosted half of
test_gir_selfhost_worklist_part2_part4_part3.py (the binary measurement
part): the probe half must check each shape's BINARY .ci class against
part1's EXPECTED table, not only its rc/verdict line.

The hole this pins: a binary build that prints `identical` for every
shape while taking the wrong arm (e.g. the decline `_kwp` read where the
binder fills by pop, or pop+get AMBIG) passed the probe half silently,
and a green run discarded the probe's per-shape lines, so the per-shape
rc / identical|DIFFERENT / bound-vs-declined record the parent doc's
Acceptance requires could not be read off the test at all.

Exercised with a fake probe tool injected through selfhost_half's
probe_tool parameter (harness exercise only -- the fake writes .ci
files under <out>/probe/ and prints probe-format verdict lines; it is
not binary evidence and no real binary is involved):

- correct classes        -> no failures, per-shape class lines printed
- one BINDER shape get-only (DECLINE bytes) -> failure naming the shape
- one shape pop+get (AMBIG bytes)            -> failure naming the shape
- one shape's verdict line missing           -> failure naming the shape
- one shape DIFFERENT                        -> failure naming the shape
- one shape verdict present but no .ci       -> failure naming the shape
  (MISSING-CI: an identical verdict never substitutes for the binary .ci)
- one shape BAD-UTF8 but identical verdict   -> failure naming the shape
  (the real probe counts BAD-UTF8 a failure whatever the verdict, and
  the test must not rely on the probe's exit code side channel, which
  its shape-less check suppresses whenever any other shape fails)

Run:
    python3 tools/memslot.py --gb 8 --label gir-p243p2-pin -- \\
        python3 test_gir_selfhost_worklist_part2_part4_part3_part2.py
"""
import ast
import importlib.util
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
EMIT_CALLS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_calls.py')


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(HERE, filename))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_part3 = _load('t_p243_for_p2',
               'test_gir_selfhost_worklist_part2_part4_part3.py')
_part1 = _load('t_p243_p1_for_p2',
               'test_gir_selfhost_worklist_part2_part4_part3_part1.py')

# .ci bytes per class, carrying exactly the markers classify_ci keys on.
CI_FOR_CLASS = {
    'BINDER': 'mojo_dict_pop_str(a, b)\n',
    'DECLINE': 'mojo_dict_get_str(a, b)\n',
    'NEITHER': 'no dict fill emitted\n',
}

FAKE_PROBE = '''import os
import sys

EXPECTED = EXPECTED_JSON
CI_FOR_CLASS = CI_JSON


def main():
    out_dir = os.path.abspath(sys.argv[2])
    files = [a for a in sys.argv[3:] if a != '-v']
    case = os.environ.get('FAKE_PROBE_CASE', 'correct')
    work = os.path.join(out_dir, 'probe')
    os.makedirs(work, exist_ok=True)
    for f in files:
        name = os.path.splitext(os.path.basename(f))[0]
        if case == 'missing' and name == 'forward_wrap':
            continue
        cls = EXPECTED[name]
        if case == 'wrongclass' and name == 'spread_dict_var':
            cls = 'DECLINE'
        if case == 'ambig' and name == 'dict_literal_only':
            ci = 'mojo_dict_pop_str(a, b) mojo_dict_get_str(a, b)\\n'
        else:
            ci = CI_FOR_CLASS[cls]
        if not (case == 'noci' and name == 'forward_wrap'):
            with open(os.path.join(work, name + '.ci'), 'w') as fh:
                fh.write(ci)
        verdict = 'DIFFERENT' if (case == 'different'
                                   and name == 'forward_wrap') else 'identical'
        utf8 = 'BAD-UTF8' if (case == 'badutf8'
                               and name == 'forward_wrap') else 'utf8-ok'
        print('%-28s rc=%-4d %s %s (%d diff lines)'
              % (name, 0, utf8, verdict, 0))
    return 0


if __name__ == '__main__':
    sys.exit(main())
'''


def source_shape_failures() -> list:
    """The compiled-expander source pin for the parent doc's still-unmeasured
    self-host-only locus: `_expand_sole_spread_into_fixed_slots` must NOT
    capture a tuple-pair local `_kwp` and later subscript it (`_kwp[0]` /
    `_kwp[1]`), and `_decline_spread_dict_pair` must NOT return a tuple pair
    (the old shape). The compiled compiler reads a pair through the direct
    `arg_pairs[i][0]`/`[1]` typed-accessor spelling that
    test_gir_selfhost_worklist_part2_part1_part2.py pins; storing and
    subscripting the pair as a local is the un-pinned shape that crashed
    funcs/28 with "object is not subscriptable" before `_has_kwp`. The
    capture now takes the pair's ctype and value as scalar strings (`_kwt` /
    `_kwv`) via direct reads, and the decline helper returns the VALUE alone.
    The helper must likewise not destructure a pair out of `arg_pairs`
    (`_spr_t, _spr_v = arg_pairs[i]`, the pre-round-8 spelling): a tuple
    destructure copies each element as a tagged word in the compiled
    compiler (the expander's own layout-tuple comment names the refusal),
    so each pair is read through the direct `arg_pairs[i][0]`/`[1]`
    subscripts instead.
    """
    with open(EMIT_CALLS, encoding='utf8') as f:
        tree = ast.parse(f.read(), EMIT_CALLS)
    by_name = {n.name: n for n in tree.body
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    fails = []
    expand = by_name.get('_expand_sole_spread_into_fixed_slots')
    if expand is None:
        return ['_expand_sole_spread_into_fixed_slots not found in emit_calls.py']
    for node in ast.walk(expand):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) \
                and node.value.id == '_kwp':
            fails.append('_expand_sole_spread_into_fixed_slots subscripts local '
                         '_kwp at line %d' % node.lineno)
        if isinstance(node, ast.Name) and node.id == '_kwp' \
                and isinstance(node.ctx, ast.Store):
            fails.append('_expand_sole_spread_into_fixed_slots binds local _kwp '
                         'at line %d' % node.lineno)
    helper = by_name.get('_decline_spread_dict_pair')
    if helper is None:
        fails.append('_decline_spread_dict_pair not found in emit_calls.py')
    else:
        for node in ast.walk(helper):
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Tuple):
                fails.append('_decline_spread_dict_pair returns a tuple pair at '
                             'line %d' % node.lineno)
            if isinstance(node, ast.Assign) \
                    and any(isinstance(t, ast.Tuple) for t in node.targets) \
                    and isinstance(node.value, ast.Subscript) \
                    and isinstance(node.value.value, ast.Name) \
                    and node.value.value.id == 'arg_pairs':
                fails.append('_decline_spread_dict_pair destructures an '
                             'arg_pairs pair at line %d' % node.lineno)
    return fails


def _run_case(case, scratch):
    case_dir = tempfile.mkdtemp(dir=scratch)
    out_dir = os.path.join(case_dir, 'out')
    os.makedirs(out_dir)
    with open(os.path.join(out_dir, 'mojo_selfhost'), 'w') as f:
        f.write('# fake binary placeholder; the fake probe never runs it\n')
    fake_probe = os.path.join(case_dir, 'fake_probe.py')
    with open(fake_probe, 'w') as f:
        f.write(FAKE_PROBE.replace('EXPECTED_JSON', json.dumps(_part1.EXPECTED))
                          .replace('CI_JSON', json.dumps(CI_FOR_CLASS)))
    os.environ['FAKE_PROBE_CASE'] = case
    return _part3.selfhost_half(out_dir, case_dir, probe_tool=fake_probe)


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    cases = [
        # (case, shape that must be named in a failure, or None for clean)
        ('correct', None),
        ('wrongclass', 'spread_dict_var'),
        ('ambig', 'dict_literal_only'),
        ('missing', 'forward_wrap'),
        ('different', 'forward_wrap'),
        ('noci', 'forward_wrap'),
        ('badutf8', 'forward_wrap'),
    ]
    fails = source_shape_failures()
    if fails:
        for f in fails:
            print('FAIL: ' + f)
    else:
        print('PASS: _kwp capture/read uses scalar ctype/value, no local '
              'tuple-pair subscript in the compiled expander')
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        for case, named in cases:
            got = _run_case(case, d)
            if named is None:
                if got:
                    fails.append('%s: expected clean, got %s' % (case, got))
                else:
                    print('PASS: %s case is clean' % case)
            elif not any(named in g for g in got):
                fails.append('%s: expected a failure naming %s, got %s'
                             % (case, named, got))
            else:
                print('PASS: %s case fails naming %s' % (case, named))
    os.environ.pop('FAKE_PROBE_CASE', None)
    if fails:
        print('FAIL:')
        for f in fails:
            print('  ' + f)
        return 1
    print('PASS: self-hosted probe half checks binary .ci classes, '
          'names missing shapes, and prints per-shape verdicts')
    return 0


if __name__ == '__main__':
    sys.exit(main())
