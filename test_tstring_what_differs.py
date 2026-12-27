#!/usr/bin/env python3
"""Per-part quick tests for `bugs/hard/TSTRING_what_differs_from_the_languages.md`.

Each non-formal part split from that doc names one case here:

    python3 test_tstring_what_differs.py mojo_interpreter
    python3 test_tstring_what_differs.py mojo_gimple
    python3 test_tstring_what_differs.py templatelib_names
    python3 test_tstring_what_differs.py rebind_template_then_number
    python3 test_tstring_what_differs.py template_dict_key
    python3 test_tstring_what_differs.py template_or_int_conditional

A part's command compiles the doc's measured program on the compiled (gimple)
path, or runs it through `fire.py run` for the interpreter case, and compares
the observable result with CPython (or the hardcoded Mojo-language text where
CPython's `t"..."` is a Template and Mojo's is rendered text).

Run under the memory slot like every other quick test:

    python3 tools/memslot.py --gb 8 --label tstring-what-differs -- \\
        python3 test_tstring_what_differs.py <case>
"""
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402
from test_gimple_runner import compile_mojo_to_gimple_exe  # noqa: E402

FIRE_PY = os.path.join(HERE, 'fire.py')
INTERP_CPU_S = 20

#: Mojo source: the literal is rendered text (the stdlib TString is Writable),
#: both through `print` and through `String(t"...")`.
MOJO_SOURCE = '''\
def main():
    x = 3
    print(t"v={x}!")
    print(String(t"v={x}!"))
'''
MOJO_WANT = "v=3!\nv=3!\n"


def _cpython(src: str) -> tuple[int, str]:
    r = subprocess.run([sys.executable, '-c', src], capture_output=True,
                       text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr
    return r.returncode, r.stdout


def _case_mojo_interpreter() -> str | None:
    with tempfile.TemporaryDirectory(prefix='tstring_mojo_', dir=os.path.join(HERE, '.tmp')) as td:
        src = os.path.join(td, 'prog.mojo')
        with open(src, 'w') as f:
            f.write(MOJO_SOURCE)
        r = run_captured([sys.executable, FIRE_PY, 'run', src],
                         cwd=HERE, text=True, cpu_s=INTERP_CPU_S)
        if r.returncode != 0 or r.stdout != MOJO_WANT:
            return (f"fire.py run exited {r.returncode}, printed "
                    f"{r.stdout!r}, stderr {r.stderr[-400:]!r}; want {MOJO_WANT!r}")
    return None


def _case_mojo_gimple() -> str | None:
    try:
        exe = compile_mojo_to_gimple_exe(MOJO_SOURCE,
                                         filename='tstring_mojo_prog.mojo')
        r = run_captured([exe], text=True)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {str(e)[:600]}"
    if r.returncode != 0 or r.stdout != MOJO_WANT:
        return (f"compiled program exited {r.returncode}, printed "
                f"{r.stdout!r}, stderr {r.stderr[-400:]!r}; want {MOJO_WANT!r}")
    return None


PYTHON_CASES = {
    # The imported names must be the runtime's Template/Interpolation types,
    # not the CPython `string.templatelib` source compiled as ordinary Python.
    # The compiled runtime spells their type names as the C structs.
    'templatelib_names': ('''\
from string.templatelib import Template, Interpolation, convert
t = t"n={1}"
print(isinstance(t, Template))
print(Interpolation(1))
try:
    print(Interpolation.__match_args__)
except Exception as e:
    print(type(e).__name__)
print(type(t).__name__)
print(type(Interpolation(1)).__name__)
print(convert(1, "r"))
''', "True\nInterpolation(1, '', None, '')\n"
     "('value', 'expression', 'conversion', 'format_spec')\n"
     "MojoTStrTemplate\nMojoTStrInterpolation\n1\n"),
    # A name first bound to a t-string then to a number must not keep the
    # C type `MojoTStrTemplate *` and crash printing the number.
    'rebind_template_then_number': ('''\
def main():
    x = t"a"
    x = 1
    print(x)
main()
''', None),
    # A Template dict key is the object itself, not its rendered text:
    # a distinct Template with the same text must not find the entry.
    'template_dict_key': ('''\
t = t"a"
d = {t: 1}
print(d[t])
same = t"a"
print(1 if same in d else 0)
''', None),
    # A Template dict key must read back as the Template object (identity),
    # not as its pointer-decimal spelling or its rendered text.
    'template_dict_key_readback': ('''\
t = t"a"
d = {t: 1}
for k in d:
    print(type(k).__name__ == type(t).__name__)
print(len(d))
print(type(list(d.keys())[0]).__name__ == type(t).__name__)
print(type(list(d.items())[0][0]).__name__ == type(t).__name__)
''', None),
    # `t"..." if c else 1` is a value that can be either Template or int;
    # taking the int arm must print 1, not crash reading a Template.
    'template_or_int_conditional': ('''\
def main(c):
    x = t"a" if c else 1
    print(x)
main(0)
main(1)
''', None),
}


def _case_python(name: str) -> str | None:
    src, expected = PYTHON_CASES[name]
    if expected is None:
        try:
            _, expected = _cpython(src)
        except Exception as e:  # noqa: BLE001
            return f"CPython oracle failed: {e}"
    try:
        exe = compile_mojo_to_gimple_exe(src, filename=name + '.py')
        r = run_captured([exe], text=True)
    except Exception as e:  # noqa: BLE001
        return f"{type(e).__name__}: {str(e)[:600]}"
    if r.returncode != 0 or r.stdout != expected:
        return (f"compiled program exited {r.returncode}, printed "
                f"{r.stdout!r}, stderr {r.stderr[-400:]!r}; want {expected!r}")
    return None


def main() -> int:
    cases = {
        'mojo_interpreter': _case_mojo_interpreter,
        'mojo_gimple': _case_mojo_gimple,
    }
    for name in PYTHON_CASES:
        cases[name] = (lambda n=name: _case_python(n))
    wanted = sys.argv[1:] or list(cases)
    unknown = [n for n in wanted if n not in cases]
    if unknown:
        print(f"unknown case(s): {unknown}", file=sys.stderr)
        return 2
    os.makedirs(os.path.join(HERE, '.tmp'), exist_ok=True)
    failed = 0
    for name in wanted:
        why = cases[name]()
        if why:
            failed += 1
            print(f"FAIL {name}: {why}")
        else:
            print(f"PASS {name}")
    print(f"tstring what differs: PASS={len(wanted) - failed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
