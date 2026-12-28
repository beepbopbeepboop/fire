#!/usr/bin/env python3
"""Regression: the mixed-word str dispatch owns its result on EVERY arm.

`_repr_boxed_container` (emit_infra.py) answers `str(x)` / `repr(x)` for a
box-holding word whose kind only the runtime knows, with a five-arm dispatch:
registered dict -> `_mojo_repr_dict`, registered set -> `_mojo_repr_set`,
registered list -> the list repr walker, `mojo_boxed_is_str` -> the string
itself, else `mojo_repr_boxed`. Every arm ALLOCATES except the fourth, which
used to hand the payload pointer itself -- a BORROWED string: a registered
literal's static storage or a live heap string's payload. The result temp is
nevertheless noted fresh (the `_rt_into` calls of the allocating arms mark it
at emission time, whichever arm runs), so a consumer that frees it once read
-- `+`'s `mojo_str_cat` tail, an f-string, a reassignment -- called `free` on
that borrowed pointer and the process aborted:

    ___BUG_IN_CLIENT_OF_LIBMALLOC_POINTER_BEING_FREED_WAS_NOT_ALLOCATED

The shape that reaches the borrowed arm needs the string to arrive as a BARE
registered word (a literal), not a kind-'p' box (`mojo_boxed_is_str` rejects
boxes), inside a name the codegen treats as box-holding. A parameter declared
`pc=None` is: the None default binds the name to `None`, which joins it to
`mixed_value_locals`, and `str(pc)` then takes the runtime dispatch. Single-
module call sites that let the codegen resolve the parameter's type do not
reach this dispatch -- the crash needs the cross-module call (the re-exported
name hides the signature, so the parameter keeps its None-default binding):
the str-dispatch crash the self-host dump-match work's compiled-path gaps
filed, unreproducible for ~25 guessed shapes because every guess stayed
inside one module. The real program (from the subagent transcript of the
dump-match session, crash reports `prog-2026-12-*.ips`):

    kmc.py: def pair(gen, d, cxx: bool = False, pc=None):
                return ("cxx " if cxx else "c ") + str(pc)
    kmb.py: from kmc import pair
    kma.py: import kmb
            print(kmb.pair(0, 1, pc="int64_t"))   # bare registered literal
            print(kmb.pair(0, 1))                 # the None default

CPython prints `c int64_t` / `c None`; the compiled program aborted (exit
134) inside `pair` before printing anything. The fix makes the str arm copy
through `mojo_str_own` (the runtime's owned-copy helper), so the temp's
contract is uniform -- every arm owns -- and the freeing consumers are right.
Case 3 pins the print route, which re-checked `mojo_boxed_is_str` on the
original word to SKIP the free of the borrowed arm: with every arm owning,
that skip would leak the copy, so the release is unconditional now.

Cases 1 and 2 FAIL before the fix (exit 134, the malloc abort above) and
pass after it; case 3 passes before and after and pins the release contract.
Each case's compiled stdout must equal CPython's on the same text.

Run: python3 test_mixed_word_str_arm_owned.py
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured
import driver

PY = sys.executable

# Case 1: the item-4 crash program, verbatim. A re-exported function whose
# parameter defaults to None, called across the module boundary with a string
# keyword and bare; `str(pc)` is concatenated (the freeing consumer).
REEXPORT_FILES = {
    'kmc.py': 'def pair(gen, d, cxx: bool = False, pc=None):\n'
              '    return ("cxx " if cxx else "c ") + str(pc)\n',
    'kmb.py': 'from kmc import pair\n',
    'kma.py': 'import kmb\n'
              '\n'
              'def main():\n'
              '    print(kmb.pair(0, 1, pc="int64_t"))\n'
              '    print(kmb.pair(0, 1))\n'
              '\n'
              'main()\n',
}
REEXPORT_EXPECTED = 'c int64_t\nc None\n'

# Case 2: the same family through a bound method -- a cross-module helper
# forwards the keyword to `gen.pair(d, pc=t)` (the second crash backtrace of
# the dump-match session: `G_pair` under `mojo_bound_method_call_kw_1`).
BOUND_METHOD_FILES = {
    'kmb.py': 'def pad(gen, d, t):\n'
              '    return gen.pair(d, pc=t)\n',
    'kma.py': 'import kmb\n'
              '\n'
              'class G:\n'
              '    def pair(self, d, cxx: bool = False, pc=None):\n'
              '        return ("cxx" if cxx else "c") + " " + str(pc)\n'
              '\n'
              'def main():\n'
              '    print(kmb.pad(G(), 1, "int64_t"))\n'
              '\n'
              'main()\n',
}
BOUND_METHOD_EXPECTED = 'c int64_t\n'

# Case 3: the print route. A re-exported `show(v=None)` PRINTS its parameter:
# the str call site's bare literal reaches the dispatch's str arm, and the
# print's release of the result must free the (now owned) copy exactly once.
PRINT_FILES = {
    'kmc.py': 'def show(v=None):\n'
              '    print(v)\n',
    'kmb.py': 'from kmc import show\n',
    'kma.py': 'import kmb\n'
              '\n'
              'def main():\n'
              '    kmb.show("text")\n'
              '    kmb.show()\n'
              '    kmb.show([1, 2])\n'
              '\n'
              'main()\n',
}
PRINT_EXPECTED = 'text\nNone\n[1, 2]\n'

CASES = (
    ('reexport_kwarg_str', REEXPORT_FILES, 'kma.py', REEXPORT_EXPECTED,
     'str() of a cross-module None-default parameter, concatenated, owns its '
     'dispatch result (the item-4 crash)'),
    ('bound_method_kw', BOUND_METHOD_FILES, 'kma.py', BOUND_METHOD_EXPECTED,
     'the same through a bound method called with a forwarded keyword'),
    ('print_mixed_param_owned', PRINT_FILES, 'kma.py', PRINT_EXPECTED,
     'print of a mixed-kind parameter frees the dispatch result on every arm'),
)


def _run_case(name: str, files: dict, entry: str, expected: str):
    failures = []
    with tempfile.TemporaryDirectory(prefix=f'mixed_str_{name}_') as d:
        for fname, text in files.items():
            with open(os.path.join(d, fname), 'w') as f:
                f.write(text)
        ref = run_captured([PY, entry], cwd=d)
        if ref.returncode != 0:
            failures.append(f'{name}: CPython itself failed: '
                            f'{ref.stderr[-400:]}')
            return failures
        src_path = os.path.join(d, entry)
        with open(src_path) as f:
            src_text = f.read()
        out = os.path.join(d, 'prog')
        cwd = os.getcwd()
        os.chdir(d)
        try:
            rc = driver.compile_program(src_path, src_text, output=out,
                                        run=False)
        except driver.BuildFailed as e:
            failures.append(f'{name}: link-mode build failed: {str(e)[:1200]}')
            return failures
        finally:
            os.chdir(cwd)
        if rc != 0 or not os.path.exists(out):
            failures.append(f'{name}: compile_program rc={rc}, '
                            f'binary exists={os.path.exists(out)}')
            return failures
        got = run_captured([out], cwd=d)
        if got.stdout != ref.stdout:
            failures.append(f'{name}: stdout {got.stdout!r}, CPython gives '
                            f'{ref.stdout!r} (compiled rc={got.returncode})')
        if got.returncode != 0:
            failures.append(f'{name}: compiled program exited '
                            f'{got.returncode} (CPython exits 0): '
                            f'{got.stderr[-400:]}')
        if got.stdout != expected:
            failures.append(f'{name}: stdout {got.stdout!r}, pinned '
                            f'{expected!r}')
    return failures


def main() -> int:
    failures = []
    passed = []
    for name, files, entry, expected, message in CASES:
        case_failures = _run_case(name, files, entry, expected)
        failures.extend(case_failures)
        if not case_failures:
            passed.append(message)
    for f in failures:
        print('FAIL', f)
    if not failures:
        print('PASS  ' + '; '.join(passed))
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())