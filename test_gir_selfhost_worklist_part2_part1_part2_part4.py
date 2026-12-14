#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 1 part 2 part 4: the runtime reading of the
unknown-arity `add3(*args)` pair on a self-hosted binary, as turnkey apparatus.

Split from `GIR_selfhost_worklist-part2-part1-part2` (hard). The parent's static
half (sibling part 2, `test_gir_selfhost_worklist_part2_part1_part2.py`) predicts a
healthy pair at HEAD: the producer in `lower_call_arg_pairs`
(`mojo/backend_gimple/emit_calls.py`, pair arm `out.append((_st, _sv))`) stores the
pair under kind `'l'`, and the consumer in `_expand_sole_spread_into_fixed_slots`
(pair reads `arg_pairs[_ai][0]` / `[1]`) reads it back, per slot, through the fused
keep-None load + `mojo_word_untyped_from_keep` + `mojo_box_word` + `(MojoList *)`
cast chain -- slot 0 (the `_at` ctype string) via `mojo_list_get_str_checked`,
slot 1 (`_av`) via `mojo_list_get_int_fast`. That prediction is a code reading, not
a measurement. This file lands the measurement apparatus in-tree so the next
attempt does not recreate scratch files:

  * the embedded `add3` program (`def add3(a, b, c)` / `args = [1, 2, 3]` /
    `print(add3(*args))`);
  * an lldb batch + python callback generated into `.tmp/` at run time, with
    breakpoints on the HEAD accessors -- `mojo_list_get_str_checked` (slot 0, the
    first pair read) and `mojo_word_subscript` (kept; on the HEAD typed-accessor
    chain it may simply never hit) -- filtered in the callback to the
    `_expand_sole_spread_into_fixed_slots` caller, plus unfiltered
    `mojo_raise_type_error` / `mojo_raise_index_error` breakpoints. A filtered hit
    prints `x0`/`x1` and the `MojoList` header (`data`, `len`, `cap`, first
    elements) at `x0`. A healthy pair reads `len == 2` with element 0 the ctype
    string; a raise prints the raised message instead.

Three halves, in the sibling SELFHOST_OUT shape:

1. Reference (runs here, seconds, no binary): the embedded `add3` program under
   `fire.py run` equals CPython on the same text (stdout and exit code), and the
   generated lldb apparatus contains the filtered breakpoints above (and the
   callback source compiles).
2. Self-hosted probe (needs the binary): `SELFHOST_OUT=<dir>` must hold
   `mojo_selfhost`, built by `tools/selfhost_probe.py build <dir>`. The `add3`
   program and `tools/pydiff_corpus/funcs/28_star_double_star_unpack.py` are each
   probed with `tools/selfhost_probe.py probe` and must report rc=0 `identical`.
3. Self-hosted lldb reading (needs the same binary): the generated batch runs
   the binary `--dump-full` on the `add3` program; the reading must show a
   filtered pair-read header with `len == 2` and no `RAISED` line. A raise, a
   wrong length, or no filtered hit FAILS with the reading printed, naming the
   locus variables (`w` at `x0`, `i` at `x1`, the raised message) for the parent
   part-3 fix. No fix is chosen here.

The self-hosted halves FAIL when `SELFHOST_OUT` is unset or the binary is
missing; they do not skip, so an unset variable never reads as a pass. This file
stays unregistered in the gate (`test_suite.py`'s UNREGISTERED table, SELFHOST_OUT
class), like its siblings.

    python3 tools/memslot.py --gb 8 --label part2-part1-part2-part4 -- python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py
    SELFHOST_OUT=<dir> python3 test_gir_selfhost_worklist_part2_part1_part2_part4.py
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))

ADD3_PROGRAM = (
    'def add3(a, b, c):\n'
    '    return a + b + c\n'
    '\n'
    'args = [1, 2, 3]\n'
    'print(add3(*args))\n'
)

FUNCS28 = os.path.join(HERE, 'tools', 'pydiff_corpus', 'funcs',
                       '28_star_double_star_unpack.py')

# The HEAD consumer chain this apparatus is derived from (sibling part 2): the
# first pair read is slot 0 through `mojo_list_get_str_checked`; keep
# `mojo_word_subscript` too -- the pre-typed-accessor chain subscripted the word,
# and on the HEAD chain it may simply never hit. The raise breakpoints print the
# raised message when the fault is a raise instead of a pair read.
PAIR_READ_SYMBOLS = ('mojo_list_get_str_checked', 'mojo_word_subscript')
RAISE_SYMBOLS = ('mojo_raise_type_error', 'mojo_raise_index_error')
CONSUMER_SUBSTRING = '_expand_sole_spread_into_fixed_slots'
CALLBACK_MODULE = 'gir_pair_cb'

# The generated lldb python callback. `lldb` is imported at the top because lldb
# provides it when it runs the file; the reference half only compiles this text.
# Each breakpoint callback prints one line and returns False (continue), so a
# single `--dump-full` run runs to completion and every filtered hit is recorded:
#   PAIR-READ sym=<name> x0=0x.. x1=<i> caller=<name> data=0x.. len=<n> cap=<n> ...
#   RAISED sym=<name> x0=0x.. x1=<n> caller=<name> msg=<repr>
# (-1 stands for a word/header field that could not be read, e.g. `w == 0`.)
CALLBACK_SOURCE = '''\
import lldb

_CONSUMER = '_expand_sole_spread_into_fixed_slots'


def _reg(frame, name):
    r = frame.FindRegister(name)
    if r is None or not r.IsValid():
        return 0
    return r.GetValueAsUnsigned()


def _caller(frame):
    thread = frame.GetThread()
    if thread is None:
        return ''
    caller = thread.GetFrameAtIndex(1)
    if caller is None:
        return ''
    sym = caller.GetSymbol()
    if sym is not None and sym.GetName():
        return sym.GetName()
    return caller.GetFunctionName() or ''


def _read_u64(proc, addr):
    if not addr:
        return None
    err = lldb.SBError()
    val = proc.ReadUnsignedFromMemory(addr, 8, err)
    return None if err.Fail() else val


def _read_cstring(proc, addr):
    if not addr:
        return None
    err = lldb.SBError()
    s = proc.ReadCStringFromMemory(addr, 256, err)
    return None if err.Fail() else s


def _pair_read(frame, sym_name):
    caller = _caller(frame)
    if _CONSUMER not in caller:
        return False
    x0 = _reg(frame, 'x0')
    x1 = _reg(frame, 'x1')
    proc = frame.GetThread().GetProcess()
    # MojoList header at x0: data (int64_t *), len, cap, then the inline slots.
    data = _read_u64(proc, x0)
    length = _read_u64(proc, x0 + 8)
    cap = _read_u64(proc, x0 + 16)
    elem0 = _read_u64(proc, data) if data else None
    elem0_str = _read_cstring(proc, elem0) if elem0 else None
    def _fmt(v):
        return -1 if v is None else v
    print('PAIR-READ sym=%s x0=0x%x x1=%d caller=%s data=0x%x len=%d cap=%d '
          'elem0=0x%x elem0_str=%r' % (
              sym_name, x0, x1, caller, data or 0, _fmt(length), _fmt(cap),
              elem0 or 0, elem0_str))
    return False


def _raised(frame, sym_name):
    x0 = _reg(frame, 'x0')
    x1 = _reg(frame, 'x1')
    proc = frame.GetThread().GetProcess()
    msg = _read_cstring(proc, x0)
    print('RAISED sym=%s x0=0x%x x1=%d caller=%s msg=%r' % (
        sym_name, x0, x1, _caller(frame), msg))
    return False


def pair_read_str_checked(frame, bp_loc, extra_args, internal_dict):
    return _pair_read(frame, 'mojo_list_get_str_checked')


def pair_read_word_subscript(frame, bp_loc, extra_args, internal_dict):
    return _pair_read(frame, 'mojo_word_subscript')


def raised_type_error(frame, bp_loc, extra_args, internal_dict):
    return _raised(frame, 'mojo_raise_type_error')


def raised_index_error(frame, bp_loc, extra_args, internal_dict):
    return _raised(frame, 'mojo_raise_index_error')
'''

# Breakpoint set order in the generated batch, hence the ids 1..4 the
# `breakpoint command add` lines bind. Kept next to the generator so a reorder
# there cannot silently rebind a callback to the wrong symbol.
_BATCH_PLAN = (
    ('mojo_list_get_str_checked', 'pair_read_str_checked'),
    ('mojo_word_subscript', 'pair_read_word_subscript'),
    ('mojo_raise_type_error', 'raised_type_error'),
    ('mojo_raise_index_error', 'raised_index_error'),
)


def generate_lldb_apparatus(work, exe=None, program=None):
    """Write the lldb callback and batch into ``work`` (a `.tmp/` dir at run
    time) and return ``(batch_path, callback_path)``. ``exe``/``program`` are
    baked into the batch's `run` line when given; the reference half passes the
    paths it is about to probe with. The batch text is the apparatus: it sets
    the four breakpoints above and binds each to its filtered callback."""
    callback_path = os.path.join(work, CALLBACK_MODULE + '.py')
    with open(callback_path, 'w') as f:
        f.write(CALLBACK_SOURCE)
    lines = [
        'settings set target.disable-aslr false',
        'command script import ' + callback_path,
    ]
    for bp_id, (symbol, callback) in enumerate(_BATCH_PLAN, start=1):
        lines.append('breakpoint set -n ' + symbol)
        lines.append('breakpoint command add -F %s.%s %d'
                     % (CALLBACK_MODULE, callback, bp_id))
    if exe is not None and program is not None:
        lines.append('run --dump-full ' + program)
    batch_path = os.path.join(work, 'part2p1p2p4.lldb')
    with open(batch_path, 'w') as f:
        f.write('\n'.join(lines) + '\n')
    return batch_path, callback_path


def apparatus_failures(batch_path, callback_path):
    """Return failure messages when the generated apparatus lacks any required
    filtered breakpoint, register print, or header field, or the callback does
    not compile. Empty means the apparatus is the one the Acceptance names."""
    fails = []
    with open(batch_path) as f:
        batch = f.read()
    with open(callback_path) as f:
        callback = f.read()
    for symbol in PAIR_READ_SYMBOLS + RAISE_SYMBOLS:
        if ('breakpoint set -n ' + symbol) not in batch:
            fails.append('batch lacks `breakpoint set -n %s`' % symbol)
    for token in (CONSUMER_SUBSTRING, 'x0', 'x1', 'len', 'cap', 'data',
                  'elem0_str'):
        if token not in callback:
            fails.append('callback lacks %r' % token)
    for symbol, callback_name in _BATCH_PLAN:
        if ('%s.%s' % (CALLBACK_MODULE, callback_name)) not in batch:
            fails.append('batch does not bind %s to %s.%s'
                         % (symbol, CALLBACK_MODULE, callback_name))
        if ('def %s(' % callback_name) not in callback:
            fails.append('callback lacks `def %s(`' % callback_name)
    try:
        compile(callback, callback_path, 'exec')
    except SyntaxError as e:
        fails.append('callback does not compile: %s' % e)
    return fails


def reference_half(work):
    """Return failure messages; empty when `fire.py run` on the embedded `add3`
    program equals CPython on the same text and the generated apparatus holds
    the filtered breakpoints."""
    fails = []
    mojo = os.path.join(work, 'add3.mojo')
    with open(mojo, 'w') as f:
        f.write(ADD3_PROGRAM)
    fire = os.path.join(HERE, 'fire.py')
    mine = subprocess.run([sys.executable, fire, 'run', mojo],
                          cwd=work, capture_output=True, text=True)
    ref = subprocess.run([sys.executable, mojo],
                         cwd=work, capture_output=True, text=True)
    if (mine.stdout, mine.returncode) != (ref.stdout, ref.returncode):
        fails.append('add3: fire.py run gave (%r, rc=%d), CPython gave (%r, rc=%d)'
                     % (mine.stdout, mine.returncode, ref.stdout, ref.returncode))
    exe = os.path.join(work, 'mojo_selfhost')
    batch_path, callback_path = generate_lldb_apparatus(work, exe, mojo)
    fails += apparatus_failures(batch_path, callback_path)
    return fails, batch_path, callback_path, mojo


def probe_half(out_dir, work, add3_path):
    """Return failure messages; empty when `selfhost_probe probe` reports rc=0
    `identical` for both the `add3` program and funcs/28."""
    fails = []
    probe = subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'selfhost_probe.py'),
         'probe', out_dir, add3_path, FUNCS28],
        capture_output=True, text=True)
    seen = {}
    for line in probe.stdout.splitlines():
        m = re.match(r'^(\S+)\s+rc=(-?\d+)\s+\S+\s+(identical|DIFFERENT|refused)', line)
        if m:
            seen[m.group(1)] = (int(m.group(2)), m.group(3))
    for name in ('add3', '28_star_double_star_unpack'):
        if name not in seen:
            fails.append('probe reported no verdict for %s:\n%s'
                         % (name, probe.stdout + probe.stderr))
        elif seen[name] != (0, 'identical'):
            fails.append('%s: rc=%d verdict=%s (want rc=0 identical)'
                         % (name, seen[name][0], seen[name][1]))
    return fails


PAIR_READ_LINE = re.compile(
    r'PAIR-READ sym=(\S+) x0=0x([0-9a-fA-F]+) x1=(-?\d+) caller=(\S+) '
    r'data=0x([0-9a-fA-F]+) len=(-?\d+) cap=(-?\d+) elem0=0x([0-9a-fA-F]+) '
    r'elem0_str=(.*)')
RAISED_LINE = re.compile(
    r'RAISED sym=(\S+) x0=0x([0-9a-fA-F]+) x1=(-?\d+) caller=(\S+) msg=(.*)')


def lldb_half(out_dir, work, add3_path):
    """Return failure messages; empty when the generated lldb batch, run on the
    from-tree binary `--dump-full`-ing the `add3` program, records a filtered
    pair read with `len == 2` and no raise. The reading is named in every
    failure so the integrator records the locus, not a guess."""
    exe = os.path.join(out_dir, 'mojo_selfhost')
    lldb = shutil.which('lldb')
    if not lldb:
        return ['lldb not found on PATH; the runtime reading cannot be taken']
    batch_path, _ = generate_lldb_apparatus(work, exe, add3_path)
    run = subprocess.run([lldb, '-b', '-s', batch_path, exe],
                         cwd=work, capture_output=True, text=True)
    out = run.stdout + run.stderr
    fails = []
    healthy = False
    for line in out.splitlines():
        m = PAIR_READ_LINE.search(line)
        if m:
            sym, _x0, _x1, _caller, _data, length, _cap, _elem0, elem0_str = m.groups()
            if int(length) == 2:
                healthy = True
            else:
                fails.append('pair read via %s has len=%s, elem0_str=%s '
                             '(healthy pair: len=2, element 0 the ctype string): %s'
                             % (sym, length, elem0_str, line.strip()))
            continue
        m = RAISED_LINE.search(line)
        if m:
            fails.append('raised instead of reading the pair: %s' % line.strip())
    if not healthy:
        fails.append('no filtered `PAIR-READ` with len=2 recorded; lldb output:\n%s'
                     % out[-3000:])
    return fails


def main() -> int:
    scratch = os.path.join(HERE, '.tmp')
    os.makedirs(scratch, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as work:
        fails, _batch, _callback, add3_path = reference_half(work)
        if fails:
            print('FAIL (reference, fire.py run vs CPython + generated lldb apparatus):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: reference, add3 matches CPython; generated lldb apparatus '
              'holds the filtered breakpoints')

        out_dir = os.environ.get('SELFHOST_OUT', '')
        if not out_dir:
            print('FAIL: SELFHOST_OUT is unset; point it at a directory holding a '
                  'mojo_selfhost built by tools/selfhost_probe.py build')
            return 1
        out_dir = os.path.abspath(out_dir)
        if not os.path.isfile(os.path.join(out_dir, 'mojo_selfhost')):
            print('FAIL: no mojo_selfhost in SELFHOST_OUT=%s' % out_dir)
            return 1

        fails = probe_half(out_dir, work, add3_path)
        if fails:
            print('FAIL (self-hosted probe):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: self-hosted probe, add3 and funcs/28 identical, rc=0')

        fails = lldb_half(out_dir, work, add3_path)
        if fails:
            print('FAIL (self-hosted lldb reading):')
            for f in fails:
                print('  ' + f)
            return 1
        print('PASS: self-hosted lldb reading, filtered pair read len=2, no raise')
    return 0


if __name__ == '__main__':
    sys.exit(main())
