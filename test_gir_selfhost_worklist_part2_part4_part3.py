"""GIR self-host worklist part 2 part 4 part 3: the binder-DEClINE path.

When `_try_lower_call_with_dict_spreads` declines a `**` call (returns None:
a non-literal `*` beside the `**`, a `double` parameter, unknown parameter
names, more positionals than named slots), the call falls to
`lower_call_args` and `_expand_sole_spread_into_fixed_slots` sets the `**`
pair aside as `_kwp` and reads it by parameter name. That read owned three
defects, measured on the reference compiler before the fix (each shape below
printed a heap pointer, a wrong value, or no TypeError where CPython prints
a value or raises):

- the `is_dict(_kwp[0])` gate declined the common dict-VARIABLE operand
  (`kwargs = {...}` lowers to a word, not a `MojoDict *`), so the args list
  and the dict itself went in as positional arguments;
- only the LAST of several `**` spreads was set aside, the earlier ones
  packed as positional elements;
- a `**`-only decline (`double` parameter) never reached the `_kwp` fill
  at all (`if not _has_star: return`), so the dict pointer bound the
  `double` parameter.

The fix stays in the decline path (`_decline_spread_dict_pair` +
`_expand_sole_spread_into_fixed_slots`, with a `binder_bound` provenance
flag so binder-produced pairs are never re-read as operands); the binder
itself is unchanged.

The keyword-only round (2026-12-22, measured on master after that fix
landed) added more shapes to the decline battery: a keyword-only
parameter's default aligned POSITIONALLY against the slot run, so a
`**kwargs` slot after it shifted the run and the keyword-only parameter
read as REQUIRED (`def g2(a, *, b=1, **kw)` + `g2(*args, **{"z": 1})`
raised where CPython prints `1|1|1`), and the `**kwargs` slot received
the WHOLE spread dict instead of the keys no fixed parameter consumed
(`len(kw)` printed 2 for CPython's 1). Defaults are now found BY NAME,
and the slot's copy deletes the consumed names from the leftover it is
given. The same round's static-check shapes: a required keyword-only
parameter the `**` mapping supplies was refused by `_lnc_keyword_only_check`
before the mapping could bind its own key (`g(*args, **{"b": 5})` raised
where CPython prints `1|5`), and the run-time raise for a name the mapping
genuinely lacks now carries CPython's keyword-only wording ("missing 1
required keyword-only argument: 'b'", not the positional one).

Three halves, as in `test_gir_selfhost_worklist_part2_part4.py`:

1. Reference: `python3 fire.py run` on the doc's six `funcs/28` shapes
   must equal `python3` on the same file.
2. Compiler: `python3 fire.py build` + run on the six shapes plus the
   DECLINE_PROGRAMS below must equal `python3`. Two of the decline shapes
   (`binder_bound_*`) are binder-BOUND guards: they pin that binder output
   is never re-cleaned as a spread operand.
3. Self-hosted: `SELFHOST_OUT=<dir>` must hold `mojo_selfhost`. Every
   program (the six plus the decline shapes -- the doc's Acceptance is
   about shapes that decline, which the six never do) is probed and must
   report rc=0 and `identical`, and its binary .ci must classify (part1's
   classify_ci) as part1's EXPECTED class. One line per shape is printed
   so a green run is itself the per-shape rc/verdict/class record.
   FAILS (does not skip) when unset.

    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part4_part3.py
"""
import importlib.util
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

PROGRAMS = {
    'spread_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(**kwargs))\n'
    ),
    'empty_star_literal_plus_dict_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'kwargs = {"a": 1, "b": 2, "c": 3}\n'
        'print(add3(*[], **kwargs))\n'
    ),
    'dict_literal_only': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(**{"name": "x"}))\n'
    ),
    'positional_plus_dict_literal': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label("n", **{"tail": "t"}))\n'
    ),
    'literal_star_plus_dict_literal': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        '\n'
        'print(label(*["a", "-"], **{"tail": ""}))\n'
    ),
    'positional_literal_star_dict_literal': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        '\n'
        'print(add3(0, *[0], **{"c": 0}))\n'
    ),
}

# Shapes that reach the decline path (the binder returns None), one defect
# class each. Measured BEFORE the fix on the reference compiler: the dict-
# variable, two-spread, statement-level, non-mapping and double shapes
# printed a heap pointer or a wrong value (see the module docstring).
DECLINE_PROGRAMS = {
    # Non-literal `*` + dict VARIABLE: the `is_dict` gate declined the
    # word-typed dict var and the list/dict went in as positionals (a heap
    # pointer printed for `a`).
    'nonlit_star_dstar_var': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1, 2]\n'
        'kwargs = {"c": 3}\n'
        'print(add3(*args, **kwargs))\n'
    ),
    'nonlit_star_dstar_lit': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1, 2]\n'
        'print(add3(*args, **{"c": 3}))\n'
    ),
    'pos_nonlit_star_dstar': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'rest = [1]\n'
        'print(add3(0, *rest, **{"c": 3}))\n'
    ),
    # SEVERAL `**` spreads on the decline path: only the last was set
    # aside; the binder's merge now owns the bound path, the decline path
    # unions copies the same way.
    'nonlit_star_two_dstar': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1]\n'
        'print(add3(*args, **{"b": 2}, **{"c": 3}))\n'
    ),
    'nonlit_star_dstar_str': (
        'def label(name, sep="", tail=""):\n'
        '    return name + sep + tail\n'
        'parts = ["n", "-"]\n'
        'print(label(*parts, **{"tail": "!"}))\n'
    ),
    # The forwarding idiom: `**kwargs` arrives typed `MojoDict *`.
    'forward_wrap': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'def wrap(*args, **kwargs):\n'
        '    return add3(*args, **kwargs)\n'
        'print(wrap(*[1, 2], **{"c": 3}))\n'
        'print(wrap(1, 2, c=3))\n'
    ),
    # A `double` parameter is the binder's pure-`**` decline: no `*` at all,
    # so the old `if not _has_star` gate handed the dict to slot 0.
    'double_pure_dstar': (
        'def f(a: float, b: int):\n'
        '    return int(a) + b\n'
        'print(f(**{"a": 1.5, "b": 2}))\n'
    ),
    'double_pos_pure_dstar': (
        'def f(a: float, b: int):\n'
        '    return int(a) + b\n'
        'print(f(1.5, **{"b": 2}))\n'
    ),
    'double_nonlit_star_dstar': (
        'def f(a: float, b: int):\n'
        '    return int(a) + b\n'
        'args = [1.5]\n'
        'print(f(*args, **{"b": 2}))\n'
    ),
    # Statement-level twin (`_gen_stmt_ExprStmt` shares the expander).
    'stmt_nonlit_star_dstar': (
        'def add3(a=0, b=0, c=0):\n'
        '    print(a + b + c)\n'
        'args = [1, 2]\n'
        'kwargs = {"c": 3}\n'
        'add3(*args, **kwargs)\n'
    ),
    'stmt_double_pure_dstar': (
        'def f(a: float, b: int):\n'
        '    print(int(a) + b)\n'
        'f(**{"a": 2.5, "b": 1})\n'
    ),
    # The caller's dict survives the decline path (reads, never pops; a
    # merged working dict is a copy).
    'dstar_reused': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1, 2]\n'
        'kwargs = {"c": 3}\n'
        'print(add3(*args, **kwargs))\n'
        'print(add3(*args, **kwargs))\n'
        'print(len(kwargs))\n'
    ),
    # A non-mapping spread operand on the decline path is CPython's
    # TypeError, not the operand bound as a positional.
    'nonmap_list_operand_declines_raises': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1, 2]\n'
        'try:\n'
        '    print(add3(*args, **[1, 2]))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    'word_nonmap_double_raises': (
        'def f(a: float):\n'
        '    return int(a)\n'
        'n = 5\n'
        'try:\n'
        '    print(f(**n))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    # A key repeated ACROSS two declining spreads: the union raises.
    'dup_key_across_decline_spreads': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1]\n'
        'try:\n'
        '    print(add3(*args, **{"b": 2}, **{"b": 3, "c": 4}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    # Controls: shapes that already worked through this path must not move.
    'star_only_nonlit': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1, 2, 3]\n'
        'print(add3(*args))\n'
    ),
    'nonlit_star_dstar_missing_default': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'args = [1]\n'
        'print(add3(*args, **{}))\n'
    ),
    'str_kwonly_decline': (
        'def f(a, *, sep="-"):\n'
        '    return a + sep\n'
        'args = ["x"]\n'
        'print(f(*args, **{"sep": "+"}))\n'
    ),
    # The keyword-only round: a keyword-only default BEHIND a `**kwargs`
    # slot (the positional default run counted the dict slot and read `b`
    # as required -- the second call raised where CPython prints `1|1|1`),
    # and the `**kwargs` slot holding the WHOLE spread dict instead of the
    # leftover keys (the first call printed len(kw)==2 for CPython's 1).
    # The second program's pure `*` call pins the default-without-mapping
    # arm of the same by-name read.
    'star_kwonly_default_from_dict': (
        'def g(a, *, b=7):\n'
        '    return str(a) + "|" + str(b)\n'
        'args = [1]\n'
        'print(g(*args, **{"b": 9}))\n'
        'print(g(*args))\n'
    ),
    'star_kwonly_default_and_leftover': (
        'def g2(a, *, b=1, **kw):\n'
        '    return str(a) + "|" + str(b) + "|" + str(len(kw))\n'
        'args = [1]\n'
        'empty = []\n'
        'print(g2(*args, **{"b": 7, "z": 1}))\n'
        'print(g2(*args, **{"z": 1}))\n'
        'print(g2(*empty, **{"a": 2}))\n'
        'print(g2(*args, **{"b": 7}))\n'
    ),
    # The static keyword-only check stood down for a `**` spread: a
    # required keyword-only parameter the mapping supplies used to be
    # refused before the mapping could bind its own key (the compiled call
    # raised "missing required keyword-only argument: 'b'" where CPython
    # prints `1|5`). The absent twin pins the run-time raise's CPython
    # keyword-only WORDING ("missing 1 required ...", not the positional
    # one) for a name the mapping genuinely lacks.
    'star_kwonly_from_dict': (
        'def g(a, *, b):\n'
        '    return str(a) + "|" + str(b)\n'
        'args = [1]\n'
        'print(g(*args, **{"b": 5}))\n'
    ),
    'star_kwonly_dict_missing': (
        'def g(a, *, b):\n'
        '    return str(a) + "|" + str(b)\n'
        'args = [1]\n'
        'try:\n'
        '    print(g(*args, **{}))\n'
        'except TypeError as e:\n'
        '    print("TypeError:", e)\n'
    ),
    'surplus_pure_dstar_raises': (
        'def add3(a, b, c):\n'
        '    return a + b + c\n'
        'try:\n'
        '    print(add3(1, 2, 3, 4, **{"c": 4}))\n'
        'except TypeError:\n'
        '    print("TypeError")\n'
    ),
    # Binder-BOUND guards (the binder owns these; the expander must leave
    # the bound pairs exactly alone -- aligned counts used to be the trap):
    'binder_bound_1param_pure': (
        'def f(a):\n'
        '    return a + 1\n'
        'print(f(**{"a": 41}))\n'
    ),
    'binder_bound_dict_param': (
        'def f(d):\n'
        '    return len(d)\n'
        'print(f(**{"d": {"x": 1}}))\n'
    ),
    'binder_bound_coincide_counts': (
        'def add3(a=0, b=0, c=0):\n'
        '    return a + b + c\n'
        'print(add3(0, *[0], **{"c": 0}))\n'
    ),
}


def reference_half(scratch: str) -> list:
    """Return a list of failure messages; empty when every shape matches CPython."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in PROGRAMS.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        ref = subprocess.run([sys.executable, fire, 'run', path],
                             cwd=scratch, capture_output=True, text=True)
        py = subprocess.run([sys.executable, path],
                             cwd=scratch, capture_output=True, text=True)
        if (ref.stdout, ref.returncode) != (py.stdout, py.returncode):
            fails.append('%s: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, ref.stdout, ref.returncode, py.stdout, py.returncode))
    return fails


def compiler_half(scratch: str) -> list:
    """Return a list of failure messages; empty when the REFERENCE
    COMPILER's executable matches CPython on the six shapes plus the
    decline-path shapes."""
    fails = []
    fire = os.path.join(HERE, 'fire.py')
    for name, src in list(PROGRAMS.items()) + list(DECLINE_PROGRAMS.items()):
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        py = subprocess.run([sys.executable, path],
                             cwd=scratch, capture_output=True, text=True)
        exe = os.path.join(scratch, name + '.exe')
        bld = subprocess.run([sys.executable, fire, 'build', '-o', exe, path],
                             cwd=scratch, capture_output=True, text=True)
        if bld.returncode != 0:
            tail = (bld.stderr or bld.stdout).strip().splitlines()
            fails.append('%s: fire.py build failed rc=%d: %s'
                         % (name, bld.returncode, tail[-1] if tail else ''))
            continue
        run = subprocess.run([exe], cwd=scratch, capture_output=True, text=True)
        if (run.stdout, run.returncode) != (py.stdout, py.returncode):
            fails.append('%s: compiled gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                         % (name, run.stdout, run.returncode, py.stdout, py.returncode))
    return fails


def _part1_classification():
    """part1's classify_ci + EXPECTED table, loaded lazily: part1 imports
    this module for PROGRAMS/DECLINE_PROGRAMS, so a top-level import of
    part1 here would cycle. The binary .ci classification below is part1's
    single definition, not a second copy of the pop/get discriminator."""
    spec = importlib.util.spec_from_file_location(
        't_p243_p1', os.path.join(
            HERE, 'test_gir_selfhost_worklist_part2_part4_part3_part1.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.classify_ci, mod.EXPECTED


def selfhost_half(out_dir: str, scratch: str, probe_tool: str = None) -> list:
    """Return a list of failure messages; empty when every shape probes clean.

    Beyond rc/verdict (and the probe's per-shape UTF-8 token, which the
    probe counts a failure whatever the verdict), each shape's BINARY
    .ci (<out>/probe/<name>.ci,
    written by the probe) is classified with part1's classify_ci and must
    match part1's EXPECTED class -- a binary that prints `identical`
    while taking the wrong arm (decline read for a binder shape, or
    pop+get AMBIG) must fail here, not pass silently. One line per shape
    (rc, verdict, binary class, expected class, pop/get/extend markers)
    is printed so the green run itself is the per-shape record the
    parent doc's Acceptance requires. probe_tool defaults to the real
    tools/selfhost_probe.py; test_..._part3_part2.py injects a fake one.
    """
    exe = os.path.join(out_dir, 'mojo_selfhost')
    if not os.path.isfile(exe):
        return ['no self-hosted binary at %s' % exe]
    classify_ci, expected = _part1_classification()
    all_programs = dict(PROGRAMS)
    all_programs.update(DECLINE_PROGRAMS)
    paths = []
    for name, src in all_programs.items():
        path = os.path.join(scratch, name + '.mojo')
        with open(path, 'w') as f:
            f.write(src)
        paths.append(path)
    probe = subprocess.run(
        [sys.executable,
         probe_tool or os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir] + paths,
        capture_output=True, text=True)
    verdicts = {}
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+(\S+)\s+(identical|DIFFERENT)',
                     line)
        if m:
            verdicts[m.group(1)] = (int(m.group(2)), m.group(3), m.group(4))
    fails = []
    for name in all_programs:
        if name not in verdicts:
            fails.append('%s: probe reported no verdict line' % name)
            continue
        rc, utf8, verdict = verdicts[name]
        ci_path = os.path.join(out_dir, 'probe', name + '.ci')
        if os.path.isfile(ci_path):
            with open(ci_path, encoding='utf8', errors='replace') as f:
                ci = f.read()
            cls = classify_ci(ci)
            markers = 'pop=%s get=%s ext=%s' % (
                'mojo_dict_pop_' in ci, 'mojo_dict_get_' in ci,
                'mojo_args_extend_word' in ci)
        else:
            cls = 'MISSING-CI'
            markers = 'pop=? get=? ext=?'
        print('%-42s rc=%d %s %s class=%s expected=%s %s'
              % (name, rc, utf8, verdict, cls, expected[name], markers))
        if rc != 0 or verdict != 'identical':
            fails.append('%s: rc=%d verdict=%s' % (name, rc, verdict))
        if utf8 != 'utf8-ok':
            # The probe counts BAD-UTF8 a failure whatever the verdict
            # (selfhost_probe.py: `verdict == 'DIFFERENT' or utf8 !=
            # 'utf8-ok'`), so the token is checked per shape here rather
            # than left to the probe's exit code: the shape-less rc check
            # below is suppressed whenever any other shape already
            # failed, which would hide this shape's BAD-UTF8 entirely.
            fails.append('%s: binary .ci is %s, expected utf8-ok'
                         % (name, utf8))
        if cls != expected[name]:
            fails.append('%s: binary .ci classified %s, expected %s (%s)'
                         % (name, cls, expected[name], markers))
    # The real probe also refuses (rc=1) on bad UTF-8, which no verdict
    # line above names; keep a shape-less failure for that case only.
    if probe.returncode != 0 and not fails:
        fails.append('probe rc=%d with no failing shape:\n%s'
                     % (probe.returncode, probe.stdout + probe.stderr))
    return fails


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as d:
        fails = reference_half(d)
        if fails:
            print('FAIL (reference, fire.py run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: reference, %d shapes match CPython' % len(PROGRAMS))

        fails = compiler_half(d)
        if fails:
            print('FAIL (compiler, fire.py build + run vs CPython):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: compiler, %d shapes match CPython'
              % (len(PROGRAMS) + len(DECLINE_PROGRAMS)))

        out_dir = os.environ.get('SELFHOST_OUT', '')
        if not out_dir:
            print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
                  'mojo_selfhost built by tools/selfhost_probe.py build')
            return 1
        fails = selfhost_half(os.path.abspath(out_dir), d)
        if fails:
            print('FAIL (self-hosted):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: self-hosted, %d shapes identical, rc=0, '
              'binary .ci classes as expected'
              % (len(PROGRAMS) + len(DECLINE_PROGRAMS)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
