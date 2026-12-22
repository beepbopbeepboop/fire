"""GIR self-host worklist part2-part4-part3-part1: bound-vs-declined
classification of the 32 `**`-spread shapes ON THE REFERENCE COMPILER.

This is the checked replacement for the scratch recorder
`record_binary_shapes.py` (deleted with this test): that script read a
built binary's `--dump-full` .ci; this test dumps each shape's .ci with
the reference compiler (`python3 fire.py --dump-full <file>`) instead.
The reference compiler runs the same `mojo/backend_gimple/emit_calls.py`
the self-hosted build runs, so its markers classify the shapes the same
way. This part does NOT claim the binary agrees -- the binary verdict
is the sibling part2 doc's measurement.

Markers, measured on the reference .ci for all 32 shapes:

- BINDER: `mojo_dict_pop_` present, `mojo_dict_get_` absent. The binder
  (`_try_lower_call_with_dict_spreads`) fills named slots by popping.
- DECLINE: `mojo_dict_get_` present, `mojo_dict_pop_` absent. The
  decline path (`_expand_sole_spread_into_fixed_slots` `_kwp` read)
  fills by `mojo_dict_contains` + `mojo_dict_get_*`, never popping.
- NEITHER: neither pop nor get -- no `**` fill was emitted at all.
  Exactly two shapes, each verified in its .ci: `star_only_nonlit`
  has no `**` operand, and `surplus_pure_dstar_raises` builds the
  dict then raises TypeError ("takes 3 positional arguments but 4
  were given") before any fill.
- AMBIG: both pop and get present -- fails the test.

The scratch script additionally required `mojo_args_extend_word` for
DECLINE. Measured here, that condition is positional packing, not the
fill: it is present only when a `*` operand packs positionally, and
absent on the four pure-`**` declines (`double_pure_dstar`,
`double_pos_pure_dstar`, `stmt_double_pure_dstar`,
`word_nonmap_double_raises`), whose .ci carries the contains+get fill
with no extend. Pop-vs-get is the discriminator; extend is recorded
in the output as corroboration only.

Run (doc's Done-when form):
    python3 tools/memslot.py --gb 8 --label gir-part2-4-3-p1 -- \\
        python3 test_gir_selfhost_worklist_part2_part4_part3_part1.py
"""
import importlib.util
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

_spec = importlib.util.spec_from_file_location(
    't_p243', os.path.join(HERE, 'test_gir_selfhost_worklist_part2_part4_part3.py'))
_part3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_part3)

ALL_PROGRAMS = dict(_part3.PROGRAMS)
ALL_PROGRAMS.update(_part3.DECLINE_PROGRAMS)

# Expected classification per shape, measured on the reference compiler
# at the base this test landed against (see the parent doc's dated
# Status for the table with marker counts). The six funcs/28 shapes and
# the three binder_bound_* guards are BINDER; the decline shapes are
# DECLINE; the two no-fill controls above are NEITHER.
EXPECTED = {
    # PROGRAMS: the six funcs/28 shapes bind by name.
    'spread_dict_var': 'BINDER',
    'empty_star_literal_plus_dict_var': 'BINDER',
    'dict_literal_only': 'BINDER',
    'positional_plus_dict_literal': 'BINDER',
    'literal_star_plus_dict_literal': 'BINDER',
    'positional_literal_star_dict_literal': 'BINDER',
    # DECLINE_PROGRAMS: shapes that decline to the `_kwp` read.
    'nonlit_star_dstar_var': 'DECLINE',
    'nonlit_star_dstar_lit': 'DECLINE',
    'pos_nonlit_star_dstar': 'DECLINE',
    'nonlit_star_two_dstar': 'DECLINE',
    'nonlit_star_dstar_str': 'DECLINE',
    'forward_wrap': 'DECLINE',
    'double_pure_dstar': 'DECLINE',
    'double_pos_pure_dstar': 'DECLINE',
    'double_nonlit_star_dstar': 'DECLINE',
    'stmt_nonlit_star_dstar': 'DECLINE',
    'stmt_double_pure_dstar': 'DECLINE',
    'dstar_reused': 'DECLINE',
    'nonmap_list_operand_declines_raises': 'DECLINE',
    'word_nonmap_double_raises': 'DECLINE',
    'dup_key_across_decline_spreads': 'DECLINE',
    'star_only_nonlit': 'NEITHER',
    'nonlit_star_dstar_missing_default': 'DECLINE',
    'str_kwonly_decline': 'DECLINE',
    'star_kwonly_default_from_dict': 'DECLINE',
    'star_kwonly_default_and_leftover': 'DECLINE',
    'star_kwonly_from_dict': 'DECLINE',
    'star_kwonly_dict_missing': 'DECLINE',
    'surplus_pure_dstar_raises': 'NEITHER',
    # Binder guards: bound pairs are never re-read as spread operands.
    'binder_bound_1param_pure': 'BINDER',
    'binder_bound_dict_param': 'BINDER',
    'binder_bound_coincide_counts': 'BINDER',
}


def classify_ci(ci: str) -> str:
    """Classify one .ci text: BINDER / DECLINE / NEITHER / AMBIG."""
    has_pop = 'mojo_dict_pop_' in ci
    has_get = 'mojo_dict_get_' in ci
    if has_pop and not has_get:
        return 'BINDER'
    if has_get and not has_pop:
        return 'DECLINE'
    if not has_pop and not has_get:
        return 'NEITHER'
    return 'AMBIG'


def main() -> int:
    if set(EXPECTED) != set(ALL_PROGRAMS):
        print('FAIL: EXPECTED table drifted from the 32 programs: '
              'missing=%s extra=%s'
              % (sorted(set(ALL_PROGRAMS) - set(EXPECTED)),
                 sorted(set(EXPECTED) - set(ALL_PROGRAMS))))
        return 1
    fire = os.path.join(HERE, 'fire.py')
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    fails = []
    counts = {}
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        for name, src in ALL_PROGRAMS.items():
            path = os.path.join(d, name + '.mojo')
            with open(path, 'w') as f:
                f.write(src)
            r = subprocess.run([sys.executable, fire, '--dump-full', path],
                               cwd=d, capture_output=True, text=True)
            ci_path = os.path.join(d, name + '.ci')
            if r.returncode != 0 or not os.path.isfile(ci_path):
                tail = (r.stderr or r.stdout).strip().splitlines()
                fails.append('%s: --dump-full rc=%d ci=%s: %s'
                             % (name, r.returncode,
                                'present' if os.path.isfile(ci_path) else 'MISSING',
                                tail[-1] if tail else ''))
                continue
            with open(ci_path) as f:
                ci = f.read()
            verdict = classify_ci(ci)
            counts[verdict] = counts.get(verdict, 0) + 1
            print('%-42s %-8s pop=%s get=%s ext=%s'
                  % (name, verdict,
                     'mojo_dict_pop_' in ci, 'mojo_dict_get_' in ci,
                     'mojo_args_extend_word' in ci))
            if verdict != EXPECTED[name]:
                fails.append('%s: classified %s, expected %s'
                             % (name, verdict, EXPECTED[name]))
    if fails:
        print('FAIL: %d shape(s) misclassified:' % len(fails))
        for f in fails:
            print('  ' + f)
        return 1
    print('PASS: %d shapes classified as expected (%s), none AMBIG'
          % (len(ALL_PROGRAMS),
             ', '.join('%s=%d' % (k, counts[k]) for k in sorted(counts))))
    return 0


if __name__ == '__main__':
    sys.exit(main())
