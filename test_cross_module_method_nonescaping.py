"""Regression test: a fresh argument to an IMPORTED struct's method is freed when the method does not keep it.

`c.m(s[1:4])` lowers the slice to a fresh temp and passes it to the static
binding of `Counter.m`. When `Counter` is defined in THIS unit the call-arg
free (`test_call_arg_nonescaping_frees.py`) frees the temp after the call. When
`Counter` is defined in an imported module, the struct is not in this unit's
own `_analysis_structs`, so the free was silently skipped and every such call
leaked one string. Fixed by cab7a9f05 (the imported-struct
non-escaping-method leak filed as gate-native-dumpfull part 7, deleted
with its fix): the callee's escape summary is now read off the imported
struct's own definition
(`emit_infra.imported_struct_method_table`), judged in the imported module's
scope.

Three cases, each in a two-module package written under `.tmp/`:

  * a method that only reads its argument: the importer frees the slice once,
    after the call (red before the change, green after);
  * a method that stores its argument: the importer keeps it (no free), and the
    runtime read after the call is still correct;
  * a method whose body calls a function it cannot see into: its summary is
    unknown, so the argument is not freed. Green before and after.

Shape assertions use `gimple_codegen.compile_linked` on the importer; runtime
assertions use the link-mode harness of `test_link_mode`, against CPython.

Run: `python3 test_cross_module_method_nonescaping.py`
"""
import os
import re
import sys
import tempfile
import traceback

REPO = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, REPO)

import gimple_codegen
import test_link_mode as tlm


_SCRATCH = os.path.join(REPO, '.tmp')


def _scratch_dir():
    os.makedirs(_SCRATCH, exist_ok=True)
    return tempfile.mkdtemp(prefix='xmod_method_', dir=_SCRATCH)


def _lines(c):
    return c.splitlines()


def _producer_temp(lines, producer):
    for line in lines:
        m = re.match(r"\s*(\w+) = %s \(" % re.escape(producer), line)
        if m:
            return m.group(1)
    raise AssertionError("no temp from %s in:\n%s" % (producer, "\n".join(lines)))


def _free_indices(lines, temp):
    needle = "free (%s);" % temp
    return [i for i, line in enumerate(lines) if needle in line]


def _method_call_index(lines, cls, method, temp):
    pat = re.compile(r"\blib_%s_%s \(\w+, %s\);" % (re.escape(cls), re.escape(method), re.escape(temp)))
    hits = [i for i, line in enumerate(lines) if pat.search(line)]
    assert len(hits) == 1, "expected one %s.%s(..., %s) call, found %s in:\n%s" % (
        cls, method, temp, hits, "\n".join(lines))
    return hits[0]


def _link_c(pkg, entry, td):
    """The importer's C, from the same on-disk package the runtime run uses."""
    for rel, src in pkg.items():
        path = os.path.join(td, rel)
        with open(path, 'w') as f:
            f.write(src)
    entry_path = os.path.join(td, entry)
    with open(entry_path) as f:
        src = f.read()
    cwd = os.getcwd()
    os.chdir(td)
    try:
        c_src = gimple_codegen.compile_linked(src, filename=entry_path)[0]
    finally:
        os.chdir(cwd)
    return _lines(c_src)


def _run_matches_cpython(pkg, entry):
    with tempfile.TemporaryDirectory(dir=_SCRATCH) as td:
        rc, stdout = tlm._build_and_run(pkg, entry, td)
        py_rc, py_stdout = tlm._cpython_run(td, entry)
    assert rc == 0, "linked program exited %s (stdout %r)" % (rc, stdout)
    assert stdout == py_stdout, "linked %r != cpython %r" % (stdout, py_stdout)


_COUNTER_READS = (
    'class Counter:\n'
    '    def __init__(self, k: int):\n'
    '        self.k = k\n'
    '\n'
    '    def m(self, s: str) -> int:\n'
    '        return len(s) + self.k\n'
)

_MAIN_CALLS_M = (
    'from lib import Counter\n'
    '\n'
    'def main():\n'
    '    s = "abcdef"\n'
    '    c = Counter(1)\n'
    '    total = 0\n'
    '    for i in range(1000):\n'
    '        total = total + c.m(s[1:4])\n'
    '    print(total)\n'
    '\n'
    'main()\n'
)


def test_imported_method_that_only_reads_frees_the_argument_after_the_call():
    td = _scratch_dir()
    pkg = {'lib.py': _COUNTER_READS, 'main.py': _MAIN_CALLS_M}
    lines = _link_c(pkg, 'main.py', td)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    call = _method_call_index(lines, "Counter", "m", temp)
    frees = _free_indices(lines, temp)
    assert len(frees) == 1 and frees[0] > call, (
        "%s must be freed exactly once, after Counter.m(_, %s) at line %d; frees at %s:\n%s"
        % (temp, temp, call, frees, "\n".join(lines)))
    _run_matches_cpython(pkg, 'main.py')


def test_imported_method_that_stores_its_argument_keeps_it():
    lib = (
        'class Keeper:\n'
        '    def __init__(self):\n'
        '        self.last = ""\n'
        '\n'
        '    def keep(self, s: str) -> int:\n'
        '        self.last = s\n'
        '        return len(s)\n'
    )
    main = (
        'from lib import Keeper\n'
        '\n'
        'def main():\n'
        '    s = "abcdef"\n'
        '    k = Keeper()\n'
        '    n = k.keep(s[1:4])\n'
        '    print(n)\n'
        '    print(k.last)\n'
        '\n'
        'main()\n'
    )
    td = _scratch_dir()
    pkg = {'lib.py': lib, 'main.py': main}
    lines = _link_c(pkg, 'main.py', td)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s is stored by Keeper.keep and must not be freed:\n%s" % (temp, "\n".join(lines)))
    _run_matches_cpython(pkg, 'main.py')


def test_imported_method_with_unknown_summary_is_not_freed():
    # `m` hands its argument to `mystery`, a function this unit cannot see
    # into from the importer, so the argument's summary is unknown: no free.
    lib = (
        'def mystery(s: str) -> int:\n'
        '    return len(s)\n'
        '\n'
        'class Opaque:\n'
        '    def __init__(self, k: int):\n'
        '        self.k = k\n'
        '\n'
        '    def m(self, s: str) -> int:\n'
        '        return mystery(s) + self.k\n'
    )
    main = (
        'from lib import Opaque\n'
        '\n'
        'def main():\n'
        '    s = "abcdef"\n'
        '    o = Opaque(1)\n'
        '    print(o.m(s[1:4]))\n'
        '\n'
        'main()\n'
    )
    td = _scratch_dir()
    pkg = {'lib.py': lib, 'main.py': main}
    lines = _link_c(pkg, 'main.py', td)
    temp = _producer_temp(lines, "mojo_cstr_slice_cp")
    assert _free_indices(lines, temp) == [], (
        "%s goes to an unknown summary and must not be freed:\n%s" % (temp, "\n".join(lines)))
    _run_matches_cpython(pkg, 'main.py')


def _main():
    cases = [(n, f) for n, f in sorted(globals().items())
             if n.startswith('test_') and callable(f)]
    failed = []
    for name, fn in cases:
        try:
            fn()
        except Exception:
            failed.append(name)
            print("FAIL %s" % name)
            traceback.print_exc()
        else:
            print("ok   %s" % name)
    print("%d/%d passed" % (len(cases) - len(failed), len(cases)))
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(_main())
