#!/usr/bin/env python3
"""Done-when test for the "module-alias call to a sibling module's top-level
function resolves when the caller is compiled first" bug (GATE
red_recover-land 2026-11-02, part 1 — the whole-closure dump's
`CLOSURE_INCOMPLETE`; the parent umbrella doc under `bugs/hard/` names the
remaining parts).

A module-alias call to a top-level function of ANOTHER of this compiler's own
modules must resolve to that function's real mangled symbol regardless of
module generation order, including inside an import cycle. This is the
`emit_infra <-> emit_stmts` / `emit_infra -> emit_calls -> emit_exprs ->
emit_infra` shape the whole-closure dump hits: the caller is compiled before
the defining module, so the member is not in the caller's flat
`func_param_types`/`func_return_types` tables, and the self-host sibling branch
of `_lower_method_call` used to note only the function's HOME module
(`_note_own_func_home`) and re-dispatch the bare name. A bare name is
mangleable only when the SYMBOL itself is registered in `imported_symbols`,
and `import mojo.middle.bb as bb` registers the MODULE, not its members —
so the call lowered to the unqualified bare name and emitted a weak
`...: unavailable in compiled mode` stub that answered 0, exit 0.

The fix registers the member from the defining module's own parsed
FunctionDef (the same `_local_sibling_module_exports` /
`_resolved_export_entry` / `_register_imported_symbol` steps the generic
module-qualified branch already performs, shared through one helper).

The same branch also decides *whether* a plain-name receiver is a module at
all, and it answered yes for locals: a bare `startswith` over the sibling
prefix tuple made `cases`/`casted` match the `cas` module and
`comptime_bindings` the `comptime` module, and a local dict named `mlir`
matched the module of the same name. Their `.append`/`.items` calls were
re-dispatched as calls to module functions that do not exist — the closure's
`append`/`items`/`update` weak stubs. `locals_named_like_modules` in ROOT_SRC
pins that half: the module-name test is boundary-correct and returns False for
a locally bound name.

The probe writes two mutually-importing `mojo/middle/*` modules plus a root
under this checkout (`build/`, git-ignored — NOT `$TMPDIR`), compiles the root
with `compile_to_gimple(..., do_imports=True)`, and compares the built
binary's stdout against CPython's for the same three files.

The fixture MUST live inside a checkout: `_is_selfhost_sibling_alias` gates
the self-host branch on the compiled file sitting under a tree that holds
`fire_compiler.py`. A `$TMPDIR` outside the tree takes the GENERIC
module-qualified branch instead, which already registered the member before
this fix — measured on master with the fixture outside the tree: zero stubs
and a correct binary, so the test would be green over the unfixed bug. That
location-dependence is the same class of flake `test_link_mode.py`'s
`test_bare_submodule_import_call_inside_source_tree` exists to pin, and
`_is_selfhost_source_file`'s docstring records.

Run: python3 test_selfhost_cycle_sibling_call.py
"""
import ast
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from build_config import find_gcc
# A RUN is bounded by CPU time, not a wall clock, so a loaded gate cannot fail
# it as a compiler bug: see `exec_budget.py`'s section "the RUN bound that load
# cannot reach" and `bugs/hard/GATE_run_wall_budget_still_load_reachable.md`.
from exec_budget import COMPILE_TIMEOUT_S, run_captured, wall_timeout_lines

RUNTIME_DIR = os.path.join(HERE, 'runtime')
RUNTIME_C = os.path.join(RUNTIME_DIR, 'fire_runtime.c')

AA_SRC = """\
import mojo.middle.bb as bb


def _apriv(x):
    return x + 1


def a_pub(x):
    return x * 2


def a_use(x):
    return bb._bpriv(x)
"""

BB_SRC = """\
import mojo.middle.aa as aa


def _bpriv(x):
    return x + 2


def b_use(x):
    return aa._apriv(x)
"""

ROOT_SRC = """\
import mojo.middle.aa as aa
import mojo.middle.bb as bb


def locals_named_like_modules():
    # Regression pin for the self-host sibling-alias test itself: a LOCAL
    # whose name matches a sibling module prefix (`cases`/`casted` -> `cas`,
    # `comptime_bindings` -> `comptime`) or a module base name (`mlir`) is
    # NOT that module. It used to re-dispatch `.append`/`.items` as calls to
    # a module function that does not exist, emitting a weak
    # `...: unavailable in compiled mode` stub (a wrong answer, exit 0).
    cases = []
    cases.append(2)
    casted = []
    casted.append(3)
    comptime_bindings = {'a': 1}
    n = 0
    for k, v in comptime_bindings.items():
        n = n + v
    mlir = {'b': 2}
    for k, v in mlir.items():
        n = n + v
    return len(cases) + len(casted) + n


def main():
    print(aa.a_use(2))
    print(bb.b_use(0))
    print(aa.a_pub(4))
    print(locals_named_like_modules())


main()
"""


def _write_tree(td: str) -> str:
    for rel, src in (
            ('mojo/__init__.py', ''),
            ('mojo/middle/__init__.py', ''),
            ('mojo/middle/aa.py', AA_SRC),
            ('mojo/middle/bb.py', BB_SRC),
            ('root.py', ROOT_SRC),
    ):
        path = os.path.join(td, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            f.write(src)
    return os.path.join(td, 'root.py')


def _cpython_stdout(td: str, root: str) -> str:
    env = dict(os.environ)
    env['PYTHONPATH'] = td + (os.pathsep + env['PYTHONPATH']
                              if env.get('PYTHONPATH') else '')
    r = run_captured([sys.executable, root], cwd=td, env=env)
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return r.stdout


def _build_and_run(ci: str, td: str) -> str:
    gcc = find_gcc()
    c_path = os.path.join(td, 'root.ci')
    with open(c_path, 'w') as f:
        f.write(ci)
    c_o = os.path.join(td, 'root.o')
    rt_o = os.path.join(td, 'fire_runtime.o')
    exe = os.path.join(td, 'root.exe')
    r = subprocess.run([gcc, '-O0', '-fgimple', '-x', 'c',
                        f'-I{RUNTIME_DIR}', '-c', '-o', c_o, c_path],
                       capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr + '\n---\n' + ci
    r = subprocess.run([gcc, '-O0', f'-I{RUNTIME_DIR}', '-c', '-o', rt_o,
                        RUNTIME_C],
                       capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr
    r = subprocess.run([gcc, '-o', exe, c_o, rt_o], capture_output=True,
                       text=True, timeout=COMPILE_TIMEOUT_S)
    assert r.returncode == 0, r.stderr + '\n---\n' + ci
    r = run_captured([exe])
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    return r.stdout


def test_every_run_is_cpu_bounded():
    """No run in this file is bounded by a wall clock.

    Regression pin for `bugs/hard/GATE_run_wall_budget_still_load_reachable.md`: the
    CPython oracle and the built image were `timeout=RUN_TIMEOUT_S`, which a
    loaded gate reads as a compiler bug. The shared AST walk over this file must
    find no wall `timeout=` on a call (the compile budgets are exempt).
    """
    with open(os.path.abspath(__file__)) as f:
        wall = wall_timeout_lines(ast.parse(f.read()))
    assert not wall, f'wall-clock timeout= on a run at line(s) {wall}'


def test_selfhost_cycle_sibling_call():
    import gimple_codegen
    # Inside the checkout, deliberately: `_is_selfhost_sibling_alias` only
    # sends this call shape through the SELF-HOST sibling branch (the one
    # this bug is in) when the compiled file sits under a tree holding
    # `fire_compiler.py`. See the module docstring.
    root = os.path.join(HERE, 'build', 'test_selfhost_cycle_sibling_call')
    os.makedirs(root, exist_ok=True)
    td = tempfile.mkdtemp(prefix='probe_', dir=root)
    try:
        assert os.path.isfile(os.path.join(HERE, 'fire_compiler.py'))
        root_file = _write_tree(td)
        expected = _cpython_stdout(td, root_file)
        assert expected == '4\n1\n8\n5\n', expected
        with open(root_file) as f:
            ci = gimple_codegen.compile_to_gimple(
                f.read(), do_imports=True, filename=root_file)
        # No call site may fall back to the weak "unavailable" stub: that
        # stub is what lets the whole-closure dump link and produce a wrong
        # `.ci` (the parent doc's CLOSURE_INCOMPLETE).
        assert 'unavailable in compiled mode' not in ci, ci
        # Both cross-cycle call sites name the DEFINING module's mangled
        # symbol, not the bare name.
        assert 'mojo_middle_aa__apriv_' in ci, ci
        assert 'mojo_middle_bb__bpriv_' in ci, ci
        # A public sibling function keeps its path: one definition only, no
        # `conflicting types` from double registration.
        assert ci.count('mojo_middle_aa_a_pub_') >= 2, ci
        assert _build_and_run(ci, td) == expected
    finally:
        import shutil
        shutil.rmtree(td, ignore_errors=True)


if __name__ == '__main__':
    test_every_run_is_cpu_bounded()
    test_selfhost_cycle_sibling_call()
    print('PASS')
