#!/usr/bin/env python3
"""Regression for the module-scope `globals()` compile failure in
`Tools/cases_generator/analyzer.py`.

Tools/cases_generator/lexer.py builds its operator table from the module's own
uppercase constants, then rebinds each of those names to its own spelling:

    operators = {op: pattern for op, pattern in globals().items() if op == op.upper()}
    for op in operators:
        globals()[op] = op

Compiled, the `globals()` call is emitted as a weak "globals: unavailable in
compiled mode" stub, so the binary prints that line and then raises. The
program below is that idiom in miniature. It must build with `fire.py build`,
run, and print exactly what CPython prints.

Run: `python3 test_module_globals_compiled.py`   (seconds warm; the first build
in a fresh tree compiles the stdlib dylib on demand, which is minutes, < 1.5 GB)
"""
import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
from exec_budget import run_captured  # noqa: E402
sys.path.insert(0, os.path.join(HERE, 'tools'))
import memslot  # noqa: E402
SCRATCH = os.path.join(HERE, '.tmp')
os.makedirs(SCRATCH, exist_ok=True)

PROGRAM = r'''
ASSIGN = r"="
PLUS = r"\+"
LPAREN = r"\("
not_upper = 1
operators = {op: pattern for op, pattern in globals().items() if op == op.upper()}
for op in operators:
    globals()[op] = op
opmap = {pattern.replace("\\", "") or "\\": op for op, pattern in operators.items()}
print(sorted(operators))
print(ASSIGN, PLUS, LPAREN)
print(sorted(opmap.items()))
for name in ["not_upper"]:
    globals()[name] = 7
print(not_upper)
'''

# The text-into-int `globals()` store: a `globals()[k] = v` store whose value
# is TEXT while the module global it names is an INT. CPython rebinds `N` to
# the string and `print(N)` prints `N`. The compiled path stores each module
# global in a single typed C field that cannot change type, so the store is
# refused when it runs (the run-time key names `N`), not stored where the
# field would keep answering with the old int.
TEXT_INTO_INT = r'''
N = 1
d = {"N": "s"}
for k in d:
    globals()[k] = k
print(N)
'''

# The same store with a LITERAL key naming the int global: the key is known at
# build time, so the store can never succeed and the BUILD is refused.
LITERAL_TEXT_INTO_INT = r'''
N = 1
globals()["N"] = "s"
print(N)
'''

# A run-time store of a NEW name, of three value kinds, read back by bare name
# and enumerated through `globals()`. Before the overflow namespace these
# aborted the binary with "creating a new module global at run time". It also
# covers the two paths the module-scope store alone would not reach: a store
# inside a FUNCTION body (the scan is module-wide, the namespace is the
# module's), and the read of a name nobody created, which must be CPython's
# `NameError` -- catchable, with its message -- and not the codegen's
# placeholder 0.
OVERFLOW_PROGRAM = r'''
N = 1
for k in ["alpha"]:
    globals()[k] = 5
for k in ["beta"]:
    globals()[k] = "text"


def setup():
    for name in ["gamma"]:
        globals()[name] = 2.5


setup()
print(N)
print(alpha + 1)
print(beta)
print(alpha, beta, gamma)
print(sorted(name for name in globals() if name in ("N", "alpha", "beta", "gamma")))
try:
    print(absent_name)
except NameError as e:
    print("NameError:", str(e))
'''

# `del globals()[k]` removes a module name, and nothing else. A name created
# at run time (`a`, `b`) is deleted with a literal and a run-time key; the
# bare read of it is then CPython's NameError. Deleting a name nobody bound
# is KeyError, and the program goes on. Before the fix the deletion went to
# the snapshot dict `globals()` returns, so `a` still read as 1 afterwards.
DELETE_PROGRAM = r'''
N = 1
for k in ["a", "b"]:
    globals()[k] = 1
globals()["lit"] = 7
print(a, b, lit)
del globals()["a"]
try:
    print(a)
except NameError as e:
    print("gone:", str(e))
for k in ["b"]:
    del globals()[k]
try:
    print(b)
except NameError as e:
    print("gone:", str(e))
try:
    del globals()["absent"]
except KeyError:
    print("KeyError caught")
print(lit, N)
# A module-level `del` of an ordinary container: the statement is dropped by
# the same top-level collector, so it stays in this program.
items = [1, 2, 3]
del items[0]
print(items)
print("still here")
'''

# `del globals()["N"]` for a name bound at compile time: that name is one
# typed C field with no presence bit, so there is nothing to unbind. A
# literal key is refused at BUILD time, not silently ignored.
LITERAL_DEL_BOUND_NAME = r'''
N = 1
del globals()["N"]
print(N)
'''

# The same run-time creation in an IMPORTED module: the helper stores a new
# name into `globals()` at import time and reads it back in a function.
# The imported module's `_toplev` struct is emitted by the importing
# fragment's sibling-module preamble (guarded, first emission wins), so the
# overflow field must be declared there as well as in the module's own block;
# when it was not, the build failed with "'struct _<mod>_toplev' has no
# member named '__mojo_globals_overflow'" (the compiled analyzer, whose
# imported `lexer` stores into `globals()`, hit exactly this). The helper's
# name sorts AFTER the entry module's fragment (`zzz_...`), which is what
# puts the importing fragment's preamble first in the assembled file, as in
# the analyzer (`analyzer` < `lexer`); with the helper sorting first, its
# own block wins the guard and the missing preamble field is hidden.
IMPORTED_OVERFLOW_HELPER = r'''
seed = 1
for k in ["made"]:
    globals()[k] = 41


def get_made():
    return made + 1
'''

IMPORTED_OVERFLOW_MAIN = r'''
import zzz_ovhelper

print(zzz_ovhelper.get_made())
print(zzz_ovhelper.seed)
'''

# `file:line:col: error:` — the shape of every gcc/codegen diagnostic that
# carries a location. Used to tell THIS program's diagnostics from the stdlib
# dylib's own fallback blocks; see `_program_errors`.
_LOCATED_ERROR = re.compile(r'\S+:\d+:\d+: error:')
# gcc's source-echo line under a located diagnostic (`  634 |   code`). It repeats
# the offending source text, so it can contain `error:` without being one.
_SOURCE_ECHO = re.compile(r'^\s*\d+\s*\|')


def _program_errors(out: str, src: str) -> list:
    """`error:` lines attributable to THIS program's own translation.

    `fire.py build` compiles the stdlib dylib on demand and streams its
    per-module fallback diagnostics to the same stdout/stderr: a
    `  skip <module>: ... error: ...` line per module that did not compile,
    plus the gcc block that killed it (whose first line is
    `<stdlib path>:<line>:<col>: error: ...`). Those are the `stdlib-dylib`
    job's verdict, which it reaches by comparing that job's skip count -- not
    a verdict on THIS program, which does not import the failing module and
    still builds and runs correctly. Counting them here made this job red
    whenever an unrelated stdlib module regressed (2026-11-15: a `(void)`
    extern for the overloaded `std.time.sleep` made
    `std/testing/assert_aborts.mojo` fall back), so only a diagnostic that
    names THIS program's source, or one carrying no location at all (the
    compiler's own refusals), counts.
    """
    src = os.path.abspath(src)
    errs = []
    for ln in out.splitlines():
        if 'error:' not in ln or _SOURCE_ECHO.match(ln):
            continue
        if src in ln or _LOCATED_ERROR.search(ln) is None:
            errs.append(ln)
    return errs


def _filter_selfcheck(src: str) -> str | None:
    """Pin both directions of `_program_errors`' provenance rule.

    The filter IS part of the guard: widened back to "any line containing
    `error:`", this test goes red whenever the stdlib dylib falls back for a
    module it does not use, which is the `stdlib-dylib` job's verdict and not
    this one's. Narrowed to "only the program's own file", a location-less
    compiler refusal would be missed.
    """
    stdlib_block = (
        '  skip ../new-modular/Mojo/stdlib/std/x.mojo: '
        '/s/stdlib/std/x.mojo:2:0: error: nope\n'
        '/s/stdlib/std/x.mojo:9:3: error: too many arguments\n')
    if _program_errors(stdlib_block, src):
        return 'stdlib fallback diagnostics are attributed to the program'
    own = f'{src}:1:1: error: own program diagnostic\n'
    if _program_errors(own, src) != [own.rstrip('\n')]:
        return 'a program diagnostic carrying its own path is not reported'
    bare = 'error: violated constraint\n'
    if _program_errors(bare, src) != [bare.rstrip('\n')]:
        return 'a location-less compiler refusal is not reported'
    # The gcc source excerpt under a stdlib fallback's located `error:` line
    # echoes the stdlib source line, and that line can contain the word
    # `error:` (std/testing/suite.mojo:634 is `if error:`). It is an echo of
    # the stdlib's text, not a diagnostic, so it must not be attributed here.
    excerpt = (
        '  skip ../new-modular/Mojo/stdlib/std/testing/suite.mojo: '
        '/s/stdlib/std/testing/suite.mojo:634:13: error: bad\n'
        '  634 |             if error:\n'
        '      |             ^~~~~~~~~\n')
    if _program_errors(excerpt, src):
        return 'a stdlib source excerpt containing "error:" is attributed to the program'
    return None


def _slot_covered(request_gb: float, inherited_gb: float) -> str | None:
    """`None` when a `request_gb` build reservation is served out of the
    admission this job already holds, else the failure.

    `tools/memslot.py`'s `covering` serves a request at or below the inherited
    admission (`MEMSLOT_HELD`) with no second reservation; a LARGER one takes a
    machine-wide reservation of its own and queues behind every other job. This
    file builds seven programs inside ONE job, so every oversized request is
    another queue wait: the gate at `48d0d3e7ed` sat `33 ahead in line` at
    `90.0 of 96.0 in use` and killed the job at its 60-minute timeout with
    `exit 124` and no verdict -- on a commit whose tree passed the same job in
    949 s when the machine was free (`35a4d535c`). An unadmitted standalone run
    (`inherited_gb` 0) has nothing to exceed, so it is not a mismatch.
    """
    if inherited_gb and request_gb > inherited_gb + 1e-9:
        return (f'each build asks tools/memslot.py for {request_gb:g} GB, above '
                f'the {inherited_gb:g} GB this job was admitted for: the '
                f'request takes a second machine-wide reservation and queues '
                f'behind every other job, once per build. Size it from '
                f'memslot.inherited_gb(), not a literal.')
    return None


def _slot_selfcheck() -> str | None:
    """The build reservation is the JOB's -- pinned both ways.

    One half is this file's live numbers: under the suite,
    `memslot.inherited_gb()` IS the admission, so a `SLOT_GB` above it fails
    here in milliseconds instead of queueing seven times and dying at the job
    timeout. The other half replays the historical mismatch (8 GB against a
    `tiny` job's 4 GB, the gate at `48d0d3e7ed`) through the same predicate,
    so the guard cannot rot into a no-op that passes because nothing ever
    hands it a bad number.
    """
    if _slot_covered(8.0, 4.0) is None:
        return ('the reservation guard accepts 8 GB against a 4 GB admission; '
                'it no longer detects the timeout bug it exists for')
    if _slot_covered(4.0, 4.0) is not None:
        return 'the reservation guard rejects a request EQUAL to the admission'
    if _slot_covered(4.0, 0.0) is not None:
        return 'the reservation guard rejects a standalone run (nothing inherited)'
    return _slot_covered(SLOT_GB, memslot.inherited_gb())


# How many gigabytes each build reserves. It must NOT exceed the reservation
# the suite has already made for this job: the runner admits the job for its
# memclass (`tiny`, 4 GB) and publishes that in `MEMSLOT_HELD`, and
# `tools/memslot.py`'s `covering` serves a request at or below it out of the
# job's own admission. A request ABOVE it is a second machine-wide reservation
# for a process tree that is already accounted for, so it queues behind every
# other job on the machine -- and this test makes five builds inside one job.
# That is what made the job red in the gate at 48d0d3e7ed: the five 8 GB
# requests, against a 4 GB admission, waited behind 33 jobs with the machine's
# measured use at its cap, and the total outlasted the job's 60-minute timeout
# (`exit 124`, no verdict). Measured peak for a build is 0.1 GB warm and
# 1.1 GB for the cold stdlib dylib rebuild (35a4d535c, base 6ce335f52), so
# 4 GB is the class-sized bound the build actually needs, not a smaller one.
#
# Read the number from memslot rather than restating `tiny`'s 4 GB here: the
# two numbers cannot then drift apart when a registration changes class. Run
# standalone -- `python3 test_module_globals_compiled.py`, nothing has admitted
# this tree, so `inherited_gb()` is 0 -- the class's own 4 GB is the bound.
SLOT_GB = memslot.inherited_gb() or 4.0

# `--minutes` is memcap's wall-clock limit, which starts only after admission.
# 20 is `tools/suite.py`'s `MEMCLASS_MINUTES['tiny']`, the limit the class
# table gives a job of this size; the earlier 15 left 2 minutes of margin
# against the measured 12m56s cold stdlib dylib rebuild (2026-12-13, a loaded
# machine), and a build that legitimately includes that rebuild must not be
# killed as if the build were broken. The runner's own job timeout (60 min)
# stays the outer bound.
SLOT_MINUTES = 20


def _build(src: str, exe: str, label: str):
    """`fire.py build` `src` into `exe`, inside the memory-slot wrapper (the
    same reservation the suite's compile jobs take).

    No `subprocess.run(timeout=...)` here: that clock starts when the wrapper
    is launched, so it would count the memory-queue wait as well as the build.
    On a busy machine a cold build (the stdlib dylib rebuilt on demand after a
    master change) plus its queue wait exceeded a fixed 300 s, and the
    uncaught TimeoutExpired made this job exit 1 at 301 s with no verdict
    (the gate at 709a2ef119). See `SLOT_GB` for the reservation itself.
    """
    return subprocess.run(
        [sys.executable, os.path.join(HERE, 'tools', 'memslot.py'),
         '--gb', f'{SLOT_GB:g}', '--minutes', str(SLOT_MINUTES),
         '--label', label, '--',
         sys.executable, os.path.join(HERE, 'fire.py'), 'build', '-o', exe, src],
        capture_output=True, text=True, cwd=HERE)


def _case_text_into_int_refused_at_run_time(tmp: str) -> str | None:
    """The text-into-int `globals()` store is refused when it RUNS, not stored.

    CPython rebinds `N` to the string (`print(N)` prints `N`). The compiled
    path cannot re-type the single C field that holds `N`, so the store must
    not be written into the overflow namespace (where the field would keep
    answering `1`). The binary must stop with the refusal, before any output.
    Returns None on success, else the failure.
    """
    src = os.path.join(tmp, 'text_into_int.py')
    with open(src, 'w') as f:
        f.write(TEXT_INTO_INT)
    ref = run_captured([sys.executable, src],  text=True)
    if ref.stdout != 'N\n':
        return (f'the CPython reference no longer rebinds N to the text '
                f'(exit {ref.returncode}, stdout {ref.stdout!r}); this case '
                f'is no longer about a text-into-int store')
    exe = os.path.join(tmp, 'text-into-int-bin')
    if os.path.exists(exe):
        os.remove(exe)
    build = _build(src, exe, 'module-globals-text-into-int')
    if build.returncode != 0:
        return (f'the text-into-int globals() store does not BUILD (a run-time '
                f'key is refused when it runs, not at build): '
                f'{(build.stdout + build.stderr)[-400:]!r}')
    got = run_captured([exe],  text=True)
    if got.returncode == 0:
        return ('the text-into-int store ran to completion: it must be refused, '
                f'not stored (stdout {got.stdout!r})')
    if 'rebinding a module global' not in got.stdout + got.stderr:
        return ('the run-time refusal lacks the rebinding message: '
                f'{(got.stdout + got.stderr)[:400]!r}')
    if got.stdout.strip():
        return f'output before the refusal: {got.stdout!r}'
    return None


def _case_literal_text_into_int_build_refused(tmp: str) -> str | None:
    """A LITERAL key naming an int global cannot take a text value: the build
    refuses it, because the store can never succeed. Returns None on success."""
    src = os.path.join(tmp, 'literal_text_into_int.py')
    with open(src, 'w') as f:
        f.write(LITERAL_TEXT_INTO_INT)
    exe = os.path.join(tmp, 'literal-text-into-int-bin')
    if os.path.exists(exe):
        os.remove(exe)
    build = _build(src, exe, 'module-globals-literal-text-into-int')
    out = build.stdout + build.stderr
    if build.returncode == 0:
        return ('the literal-key text-into-int globals() store BUILT; it must '
                'be refused at build time')
    if os.path.exists(exe):
        return 'a binary was produced for a refused program'
    for frag in ('error:', 'globals()', 'cannot be compiled'):
        if frag not in out:
            return (f'the build refusal lacks the {frag!r} fragment: '
                    f'{out[-400:]!r}')
    return None


def _case_del_globals_matches_cpython(tmp: str) -> str | None:
    """`del globals()[k]` deletes the module name: the bare read after it is
    NameError, a missing key is KeyError, and the output equals CPython's.
    Returns None on success, else the failure."""
    src = os.path.join(tmp, 'del_prog.py')
    with open(src, 'w') as f:
        f.write(DELETE_PROGRAM)
    ref = run_captured([sys.executable, src],  text=True)
    if ref.returncode != 0:
        return f'CPython exit {ref.returncode}: {ref.stderr[:500]}'
    exe = os.path.join(tmp, 'del-bin')
    build = _build(src, exe, 'module-globals-del')
    errs = _program_errors(build.stdout + build.stderr, src)
    if build.returncode != 0 or errs:
        return f'del build exit {build.returncode}: {errs[:1]}'
    got = run_captured([exe],  text=True)
    if got.returncode != 0:
        return f'del binary exit {got.returncode}: {(got.stdout + got.stderr)[:500]!r}'
    if got.stdout != ref.stdout:
        return ('del binary output differs from CPython:\n'
                f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
    return None


def _case_literal_del_bound_name_build_refused(tmp: str) -> str | None:
    """`del globals()["N"]` for a compile-time-bound name is refused at BUILD.
    Returns None on success."""
    src = os.path.join(tmp, 'literal_del_bound.py')
    with open(src, 'w') as f:
        f.write(LITERAL_DEL_BOUND_NAME)
    exe = os.path.join(tmp, 'literal-del-bound-bin')
    if os.path.exists(exe):
        os.remove(exe)
    build = _build(src, exe, 'module-globals-literal-del-bound')
    out = build.stdout + build.stderr
    if build.returncode == 0:
        return ('the literal-key del of a bound module global BUILT; it must be '
                'refused at build time')
    if os.path.exists(exe):
        return 'a binary was produced for a refused program'
    for frag in ('error:', 'globals()', 'cannot be compiled'):
        if frag not in out:
            return (f'the build refusal lacks the {frag!r} fragment: '
                    f'{out[-400:]!r}')
    return None


def main() -> int:
    tmp = tempfile.mkdtemp(dir=SCRATCH)
    try:
        # Before the first build, not after five: a reservation above the
        # job's own admission waits in the machine-wide queue, which is the
        # failure mode this whole file's cost section is about.
        bad = _slot_selfcheck()
        if bad:
            print(f'FAIL  test_module_globals_compiled  {bad}')
            return 1

        bad = _case_text_into_int_refused_at_run_time(tmp)
        if bad:
            print(f'FAIL  test_module_globals_compiled  {bad}')
            return 1

        bad = _case_literal_text_into_int_build_refused(tmp)
        if bad:
            print(f'FAIL  test_module_globals_compiled  {bad}')
            return 1

        bad = _case_del_globals_matches_cpython(tmp)
        if bad:
            print(f'FAIL  test_module_globals_compiled  {bad}')
            return 1
        print('PASS  del globals()[k] deletes the module name, matches CPython')

        bad = _case_literal_del_bound_name_build_refused(tmp)
        if bad:
            print(f'FAIL  test_module_globals_compiled  {bad}')
            return 1
        print('PASS  literal del of a compile-time-bound global is refused at build time')

        src = os.path.join(tmp, 'globals_prog.py')
        with open(src, 'w') as f:
            f.write(PROGRAM)

        bad = _filter_selfcheck(src)
        if bad:
            print(f'FAIL  test_module_globals_compiled  {bad}')
            return 1

        ref = run_captured([sys.executable, src],  text=True)
        if ref.returncode != 0:
            print(f'FAIL  test_module_globals_compiled  CPython exit {ref.returncode}: '
                  f'{ref.stderr[:500]}')
            return 1

        exe = os.path.join(tmp, 'globals-bin')
        build = _build(src, exe, 'module-globals-build')
        errs = _program_errors(build.stdout + build.stderr, src)
        if build.returncode != 0 or errs:
            print(f'FAIL  test_module_globals_compiled  build exit {build.returncode}: '
                  f'{errs[:1]}')
            return 1

        got = run_captured([exe],  text=True)
        if got.returncode != 0 or 'unavailable in compiled mode' in got.stdout + got.stderr:
            print(f'FAIL  test_module_globals_compiled  binary exit {got.returncode}: '
                  f'{(got.stdout + got.stderr)[:500]!r}')
            return 1
        if got.stdout != ref.stdout:
            print('FAIL  test_module_globals_compiled  binary output differs from CPython:\n'
                  f'  cpython: {ref.stdout!r}\n  binary:  {got.stdout!r}')
            return 1

        print('PASS  module-scope globals() matches CPython in the compiled path')
        print('PASS  text-into-int globals() store is refused when it runs')
        print('PASS  literal-key text-into-int globals() store is refused at build time')

        # Run-time creation of module names: stored, read back by bare name,
        # enumerated through globals(), with two value kinds.
        ov_src = os.path.join(tmp, 'overflow_prog.py')
        with open(ov_src, 'w') as f:
            f.write(OVERFLOW_PROGRAM)
        ov_ref = run_captured([sys.executable, ov_src], 
                                text=True)
        if ov_ref.returncode != 0:
            print(f'FAIL  test_module_globals_compiled  overflow CPython exit '
                  f'{ov_ref.returncode}: {ov_ref.stderr[:500]}')
            return 1
        ov_exe = os.path.join(tmp, 'overflow-bin')
        ov_build = _build(ov_src, ov_exe, 'module-globals-overflow-build')
        ov_errs = _program_errors(ov_build.stdout + ov_build.stderr, ov_src)
        if ov_build.returncode != 0 or ov_errs:
            print(f'FAIL  test_module_globals_compiled  overflow build exit '
                  f'{ov_build.returncode}: {ov_errs[:1]}')
            return 1
        ov_got = run_captured([ov_exe],  text=True)
        if ov_got.returncode != 0:
            print(f'FAIL  test_module_globals_compiled  overflow binary exit '
                  f'{ov_got.returncode}: {(ov_got.stdout + ov_got.stderr)[:500]!r}')
            return 1
        if ov_got.stdout != ov_ref.stdout:
            print('FAIL  test_module_globals_compiled  overflow binary output differs '
                  f'from CPython:\n  cpython: {ov_ref.stdout!r}\n  binary:  {ov_got.stdout!r}')
            return 1
        print('PASS  run-time globals() store of new names matches CPython')

        # Run-time creation in an imported module: the sibling preamble's
        # `_toplev` typedef must carry the overflow field too.
        imp_dir = os.path.join(tmp, 'imported_overflow')
        os.makedirs(imp_dir)
        with open(os.path.join(imp_dir, 'zzz_ovhelper.py'), 'w') as f:
            f.write(IMPORTED_OVERFLOW_HELPER)
        imp_src = os.path.join(imp_dir, 'main.py')
        with open(imp_src, 'w') as f:
            f.write(IMPORTED_OVERFLOW_MAIN)
        imp_ref = run_captured([sys.executable, imp_src], 
                                 text=True,  cwd=imp_dir)
        if imp_ref.returncode != 0:
            print(f'FAIL  test_module_globals_compiled  imported-overflow CPython '
                  f'exit {imp_ref.returncode}: {imp_ref.stderr[:500]}')
            return 1
        imp_exe = os.path.join(imp_dir, 'imported-overflow-bin')
        imp_build = _build(imp_src, imp_exe, 'module-globals-imported-overflow')
        imp_errs = _program_errors(imp_build.stdout + imp_build.stderr, imp_src)
        if imp_build.returncode != 0 or imp_errs:
            _errlines = [ln for ln in (imp_build.stdout + imp_build.stderr).splitlines()
                         if 'error:' in ln]
            print(f'FAIL  test_module_globals_compiled  imported-overflow build '
                  f'exit {imp_build.returncode}: {_errlines[:3]!r}')
            return 1
        imp_got = run_captured([imp_exe],  text=True,
                                  cwd=imp_dir)
        if imp_got.returncode != 0:
            print(f'FAIL  test_module_globals_compiled  imported-overflow binary '
                  f'exit {imp_got.returncode}: {(imp_got.stdout + imp_got.stderr)[:500]!r}')
            return 1
        if imp_got.stdout != imp_ref.stdout:
            print('FAIL  test_module_globals_compiled  imported-overflow binary '
                  f'output differs from CPython:\n  cpython: {imp_ref.stdout!r}\n'
                  f'  binary:  {imp_got.stdout!r}')
            return 1
        print('PASS  run-time globals() store in an imported module matches CPython')
        return 0
    finally:
        import shutil
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    sys.exit(main())
