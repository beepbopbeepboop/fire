#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 4 part 2 part 1: pin WHICH arm every
literal-`*` shape takes in the binder's expansion decision.

`_try_lower_call_with_dict_spreads` (mojo/backend_gimple/emit_calls.py) turns a
`*` spread whose operand is a literal list/tuple, sitting beside a `**` spread,
into positional argument NODES and binds the call by parameter NAME
(`mojo_dict_pop_*` = `mojo_dict_pop_int` / `mojo_dict_pop_str`). The expansion
block (currently `:511-525`) has one success arm and two declines:

    :516-517   the `*` operand is not a literal list/tuple  -> return None
    :519-520   the literal itself carries a starred element -> return None

A declined call reaches the `_kwp` fallback, which fills by `mojo_dict_get_*`
and packs the spread with `mojo_args_extend_word`. Output equality alone does
not name the arm, and the self-hosted side (part 2) needs the name to classify
a binary `.ci` with the same markers, so this test pins them per shape on the
reference compiler:

    shape                                        arm
    add3(*[], **kwargs)                          binder, 0 positionals
    label(*["a", "-"], **{"tail": ""})           binder, 2 positionals
    add3(0, *[0], **{"c": 0})                    binder, 1 pos + 1 expanded
    label(*("a", "-"), **{"tail": ""})           binder, 2 positionals (tuple)
    add3(*args, **kwargs)                        decline :516, fallback
    add3(*[*args], **kwargs)                     decline :519, fallback

Each program is dumped with `python3 fire.py --dump-full` in its OWN
subdirectory (`--dump-full` writes `<basename>.ci` into the CURRENT directory,
so two shapes sharing one would leave only the last), the three marker families
are counted, and the arm is asserted by PRESENCE, not exact count -- a comment
or an unrelated helper can move a count without moving the arm. The counts
printed per shape re-derive the bug doc's table on every run.

`add3(*[*args], **kwargs)` does NOT assert `mojo_args_extend_word`: the literal
`*` still lowers to a list on the fallback, so its measured count is 0 even
though the arm declined. `mojo_dict_get_*` IS asserted for both decline rows,
because that is what says "fell to the fallback" rather than "bound by name".

Every shape's `python3 fire.py run` stdout and exit code must also equal
`python3` on the same file (the user-visible half).

    python3 test_gir_selfhost_worklist_part2_part4_part2_part1.py

Six `--dump-full` runs and six `fire.py run` runs; no `fire.py build` and no
self-hosted binary (part 2 owns the binary side, so SELFHOST_OUT is not read).
Run under `python3 tools/memslot.py --gb 8 --label <lane> --`.
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

POP = 'mojo_dict_pop'
GET = 'mojo_dict_get'
EXTEND = 'mojo_args_extend_word'

# Expected presence per marker family. `None` = deliberately not asserted.
BINDER = {'pop': True, 'get': False, 'extend': False}
FALLBACK = {'pop': False, 'get': True, 'extend': True}
FALLBACK_NO_EXTEND = {'pop': False, 'get': True, 'extend': None}

SHAPES = [
    # `add3(*[], **kwargs)`: empty list literal `*` beside a dict VARIABLE.
    # The empty literal expands to nothing, so all three names are popped.
    ('empty_star_literal_plus_dict_var',
     'def add3(a=0, b=0, c=0):\n'
     '    return a + b + c\n'
     '\n'
     'kwargs = {"a": 1, "b": 2, "c": 3}\n'
     'print(add3(*[], **kwargs))\n',
     BINDER),
    # `label(*["a", "-"], **{"tail": ""})`: list literal `*` plus a dict
    # literal; the two strings become positional argument nodes.
    ('literal_star_plus_dict_literal',
     'def label(name, sep="", tail=""):\n'
     '    return name + sep + tail\n'
     '\n'
     'print(label(*["a", "-"], **{"tail": ""}))\n',
     BINDER),
    # `add3(0, *[0], **{"c": 0})`: positional plus a one-element list literal
    # `*` plus a dict literal.
    ('positional_literal_star_dict_literal',
     'def add3(a=0, b=0, c=0):\n'
     '    return a + b + c\n'
     '\n'
     'print(add3(0, *[0], **{"c": 0}))\n',
     BINDER),
    # `label(*("a", "-"), **{"tail": ""})`: the success arm's OTHER node kind
    # (`TupleExpr`); `funcs/28` only exercises the list half.
    ('tuple_literal_star_plus_dict_literal',
     'def label(name, sep="", tail=""):\n'
     '    return name + sep + tail\n'
     '\n'
     'print(label(*("a", "-"), **{"tail": ""}))\n',
     BINDER),
    # `add3(*args, **kwargs)`: a non-literal `*` operand -- arity is not a
    # compile-time fact, so the expansion declines at :516 and the `_kwp`
    # fallback packs the variable `*args` (`mojo_args_extend_word`).
    ('nonliteral_star_plus_dict_var',
     'def add3(a=0, b=0, c=0):\n'
     '    return a + b + c\n'
     '\n'
     'args = [1, 2]\n'
     'kwargs = {"c": 3}\n'
     'print(add3(*args, **kwargs))\n',
     FALLBACK),
    # `add3(*[*args], **kwargs)`: the literal carries a starred element, so
    # the expansion declines at :519. The literal `*` still lowers to a list
    # on the fallback, so `mojo_args_extend_word` is not asserted here.
    ('nested_spread_in_literal_star',
     'def add3(a=0, b=0, c=0):\n'
     '    return a + b + c\n'
     '\n'
     'args = [1, 2]\n'
     'kwargs = {"c": 3}\n'
     'print(add3(*[*args], **kwargs))\n',
     FALLBACK_NO_EXTEND),
]


def _count(ci: str, token: str) -> int:
    """Symbol count: lines carrying `token`, the way `grep -c` reports it."""
    return sum(1 for line in ci.splitlines() if token in line)


def _tail(proc) -> str:
    lines = (proc.stderr or proc.stdout or '').strip().splitlines()
    return lines[-1] if lines else ''


def measure(scratch: str) -> tuple:
    """Return (lines, fails): one printed line per shape and any failures."""
    fire = os.path.join(HERE, 'fire.py')
    lines = []
    fails = []
    for name, src, expected in SHAPES:
        # One directory per shape: `--dump-full` writes into the CURRENT
        # directory, so shapes sharing one would overwrite each other's .ci.
        sub = os.path.join(scratch, name)
        os.makedirs(sub)
        path = os.path.join(sub, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)

        dump = subprocess.run(
            [sys.executable, fire, '--dump-full', name + '.mojo'],
            cwd=sub, capture_output=True, text=True, timeout=600)
        ci_path = os.path.join(sub, name + '.ci')
        if dump.returncode != 0 or not os.path.isfile(ci_path):
            fails.append('%s: fire.py --dump-full rc=%d, %s: %s'
                         % (name, dump.returncode,
                            '.ci written' if os.path.isfile(ci_path)
                            else 'NO .ci written', _tail(dump)))
            lines.append('%s: dump failed (reported below)' % name)
            continue
        with open(ci_path) as f:
            ci = f.read()
        counts = {'pop': _count(ci, POP),
                  'get': _count(ci, GET),
                  'extend': _count(ci, EXTEND)}
        if counts['pop'] and not counts['get'] and not counts['extend']:
            arm = 'binder'
        elif counts['get'] and not counts['pop']:
            arm = 'fallback'
        else:
            arm = 'AMBIGUOUS'
        lines.append('%-40s pop=%d get=%d extend=%d  %s'
                     % (name, counts['pop'], counts['get'],
                        counts['extend'], arm))

        for marker, want in expected.items():
            if want is None:
                continue
            got = counts[marker] > 0
            if got != want:
                fails.append(
                    '%s: expected %s %s, measured %d (pop=%d get=%d extend=%d)'
                    % (name, marker, 'present' if want else 'absent',
                       counts[marker], counts['pop'], counts['get'],
                       counts['extend']))

        ref = subprocess.run([sys.executable, fire, 'run', name + '.mojo'],
                             cwd=sub, capture_output=True, text=True,
                             timeout=600)
        py = subprocess.run([sys.executable, name + '.mojo'],
                            cwd=sub, capture_output=True, text=True,
                            timeout=120)
        if (ref.stdout, ref.returncode) != (py.stdout, py.returncode):
            fails.append(
                '%s: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                % (name, ref.stdout, ref.returncode,
                   py.stdout, py.returncode))
    return lines, fails


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        lines, fails = measure(d)
    for line in lines:
        print(line)
    if fails:
        print('FAIL:')
        for f in fails:
            print('  ' + f)
        return 1
    print('PASS: %d shapes: arm pinned by presence and fire.py run == CPython'
          % len(SHAPES))
    return 0


if __name__ == '__main__':
    sys.exit(main())
