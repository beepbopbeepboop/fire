#!/usr/bin/env python3
"""Regression test: a function read as a VALUE through a bare
`import MOD as alias`, in the per-file (`do_imports=False`) single-module
compile the bootstrap `--dump` stages use.

Bug (the stage2 binary raised a fatal, uncaught `AttributeError:
_as_comptimevar_node` on every dump; its doc was deleted on the branch this
file pins, and this file is that bug's named quick pin): `_lower_MemberExpr`
answered
"the function `f` as a bare C value" only when `f` was already in
`func_return_types` — a table that holds THIS module's own `def`s plus the
defs of modules a whole-program INLINE compile pulled in. A per-file compile
inlines nothing, so `_as_comptimevar_node = _fc._as_comptimevar_node`
(`import fire_compiler as _fc`) missed that branch and fell through to the
generic dynamic-dispatch fallback:

    _t102 = (void *)_root_globals._fc;          /* module marker: 0 */
    _t104 = _slit_10199;                        /* "_as_comptimevar_node" */
    _t103 = _mojo_dispatch_getattr (_t102, _t104);

which is a NULL receiver, i.e. a fatal, uncaught
`AttributeError: _as_comptimevar_node` the instant the statement runs — for
the stage2 binary that is at startup of EVERY `--dump` (measured: 1-2 s,
exit 1, `bootstrap-stage2-dumps:v.mojo` and siblings). `f(21)` at module
scope and the same read bound inside a function both take this path; the
`from MOD import function` spelling already worked because the import scan
resolves it to a real extern, which is what made the workaround look
correct.

The fix registers the member through the SAME writer the module-qualified
CALL path uses (`funcs_shared.register_module_member_function`), so
`_func_csym` gets the definer's qualifier + overload suffix and the
`_gmp_emit_imported_symbol_stubs` pass emits the matching extern. A member
the aliased module only RE-EXPORTS is resolved through the same hop walk
(`_find_symbol_home_pair`), for both the VALUE and the
CALL spelling, including a re-export that RENAMES
(`from impl import double_it as dt`).

Every case is an end-to-end RUN against CPython's own stdout rather than a
C-text assertion alone, so a value that compiles but calls the wrong address
is a failure too.
"""

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from build_config import find_gcc  # noqa: E402
from build_stdlib_dylib import compile_module_to_c  # noqa: E402
from exec_budget import COMPILE_TIMEOUT_S, run_captured  # noqa: E402

HELPER_SRC = (
    'def double_it(x: int) -> int:\n'
    '    return x * 2\n'
    '\n'
    'def offset(x: int) -> int:\n'
    '    return x + 7\n'
)

ENTRY_SRC = 'int main(void) { return 0; }\n'

# name -> (files, entry module, expected stdout, value_read).
# Each entry module is compiled through `compile_module_to_c` — the
# per-file `do_imports=False` path `fire.py --dump` uses — then every
# module in the case is linked with the runtime and RUN.
CASES = {
    # MODULE-scope and FUNCTION-scope both bind a function VALUE through the
    # alias: the first is the exact shape comptime.py had, the second the same
    # lowering reached from inside a body.
    'value_module_and_function_scope': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     '\n'
                     'f = h.double_it\n'
                     '\n'
                     'def go():\n'
                     '    g = h.offset\n'
                     '    print(f(21))\n'
                     '    print(g(35))\n'
                     '\n'
                     'go()\n')},
        'main', '42\n42\n', True),
    # A re-export that RENAMES: `dt` is bound in helper's namespace but the
    # definition is impl's `double_it`, and the mangled symbol is keyed on
    # the DEFINER's spelling.
    'value_through_renamed_reexport': (
        {'impl.py': HELPER_SRC,
         'helper.py': 'from impl import double_it as dt\n',
         'main.py': 'import helper as h\nf = h.dt\nprint(f(21))\n'},
        'main', '42\n', True),
    # The same renamed re-export, CALLED through the alias (the CALL
    # spelling shares the hop walk).
    'call_through_renamed_reexport': (
        {'impl.py': HELPER_SRC,
         'helper.py': 'from impl import double_it as dt\n',
         'main.py': 'import helper as h\nprint(h.dt(21))\n'},
        'main', '42\n', False),
    # A re-export under its own name, called through the alias.
    'call_through_reexport': (
        {'impl.py': HELPER_SRC,
         'helper.py': 'from impl import double_it\n',
         'main.py': 'import helper as h\nprint(h.double_it(21))\n'},
        'main', '42\n', False),
    # A parameter default bound to a module-alias function value (the
    # default-parameter path reaches `_callable_value_symbol` directly).
    'value_as_parameter_default': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     'def go(g=h.double_it):\n'
                     '    print(g(21))\n'
                     'go()\n')},
        'main', '42\n', True),
    # A function-scoped import whose alias is used as a VALUE.
    'value_function_scoped_import': (
        {'helper.py': HELPER_SRC,
         'main.py': ('def go():\n'
                     '    import helper as h\n'
                     '    f = h.double_it\n'
                     '    return f(21)\n'
                     'print(go())\n')},
        'main', '42\n', True),
    # A class of the IMPORTER named like the module's function. The value form
    # must answer the MODULE's function, not the class typedef that the bare
    # name `double_it` resolves to in this TU (measured before the fix:
    # `f(21)` printed a pointer decimal, `20058832`, different every run).
    'value_class_shadows_module_function': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     'class double_it:\n'
                     '    pass\n'
                     'f = h.double_it\n'
                     'print(f(21))\n')},
        'main', '42\n', True),
    # A same-named LOCAL def beside the alias's value: the value is the
    # module's `double_it`, the local `double_it(21)` is still the local one.
    'value_local_def_shadows_module_function': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     'def double_it(x: int) -> int:\n'
                     '    return 0\n'
                     'f = h.double_it\n'
                     'print(f(21))\n'
                     'print(double_it(21))\n')},
        'main', '42\n0\n', True),
    # A class-body attribute bound to a module-alias function value, then
    # CALLED through the class. The class body's store writes the function's
    # address into the attribute's `_classattr_` global; the call reads it
    # (before the fix the call went to a dynamic getattr on the class's type
    # tag, which raised `AttributeError: f`).
    'class_attr_module_function_value': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     'class C:\n'
                     '    f = h.double_it\n'
                     'print(C.f(21))\n')},
        'main', '42\n', True),
    # The same class-body shape with a function of the SAME module: a function
    # value that reads no module global, so only the callable-value rule can
    # store it (before the fix it was never stored and `C.f(21)` segfaulted).
    'class_attr_local_function_value': (
        {'main.py': ('def double_it(x: int) -> int:\n'
                     '    return x * 2\n'
                     'class C:\n'
                     '    f = double_it\n'
                     'print(C.f(21))\n')},
        'main', '42\n', False),
    # A `from M import f` of a DEF-ONLY module (no top-level statements). The
    # importer calls `M_init()` for every local sibling it imports from, so the
    # definer must emit that init even when it has nothing to run. Before the
    # fix the link failed with `undefined reference to helper_init`.
    'from_import_def_only_module': (
        {'helper.py': HELPER_SRC,
         'main.py': 'from helper import double_it\nprint(double_it(21))\n'},
        'main', '42\n', False),
    # The same shape with a definer that DOES have top-level code: its init
    # already existed; pins that the importer's call still runs that code once.
    'from_import_module_with_toplevel': (
        {'helper.py': 'print(5)\n' + HELPER_SRC,
         'main.py': 'from helper import double_it\nprint(double_it(21))\n'},
        'main', '5\n42\n', False),
    # The CALL spelling `h.double_it(21)` with a class of the IMPORTER of the
    # same name. The call used to re-dispatch on the bare name, which the
    # importer's class answered: the constructor arm built the class instead
    # of calling the function (measured: a pointer decimal, not 42).
    'call_class_shadows_module_function': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     'class double_it:\n'
                     '    pass\n'
                     'print(h.double_it(21))\n')},
        'main', '42\n', False),
    # The CALL spelling with a same-named LOCAL def beside it: the module's
    # call answers the module, the local `double_it(5)` is still the local one
    # (measured before the fix: `h.double_it(21)` printed 0).
    'call_local_def_shadows_module_function': (
        {'helper.py': HELPER_SRC,
         'main.py': ('import helper as h\n'
                     'def double_it(x: int) -> int:\n'
                     '    return 0\n'
                     'print(h.double_it(21))\n'
                     'print(double_it(5))\n')},
        'main', '42\n0\n', False),
    # A keyword-only parameter passed BY NAME through the module alias. The
    # call is re-dispatched on the module-qualified C symbol, and its keyword
    # arguments must still land in the slots they name. Before the fix they
    # padded by position, so `b=2` was bound to `a`.
    'call_module_function_keyword_only': (
        {'helper.py': ('def pick(p: int, *, a: int = 0, b: int = 0) -> int:\n'
                       '    return a * 10 + b\n'),
         'main.py': ('import helper as h\n'
                     'print(h.pick(1, b=2))\n'
                     'print(h.pick(1, a=3))\n')},
        'main', '2\n30\n', False),
    # A class of the module, bound through the alias as a VALUE. Modeling a
    # class as a value is a separate, larger feature (documented as a stub in
    # `_lower_MemberExpr`), so the assertion here is narrower: the alias read
    # must not fall through to a dynamic getattr of the class's name on the
    # module marker, which raised `AttributeError: Widget` at run time. The
    # program does not print the class value.
    'class_value_through_alias_does_not_raise': (
        {'helper.py': 'class Widget:\n    pass\n',
         'main.py': 'import helper as h\nW = h.Widget\nprint(21)\n'},
        'main', '21\n', False),
    # An UNANNOTATED parameter the definer types from its OWN body (`p` is a
    # list: `for c in p`) called with a differently inferred value (a string
    # literal). Each module compiles in its own GimpleGen, so the definer's
    # committed `_home_def_param_types` entry (suffix of the emitted
    # `helper_f_815e8f (MojoList * p)`) used to die with its instance and the
    # importer hashed its OWN view of the parameter list (int64_t default) —
    # `undefined symbol _helper_f_9f63a2` at link. The definer's committed
    # signature is now published to the process-wide registry the export
    # resolution reads, so the call names the symbol the definition emits.
    'call_unannotated_param_definer_types_from_body': (
        {'helper.py': ('def f(p):\n'
                       '    for c in p:\n'
                       '        pass\n'
                       '    return 42\n'),
         'main.py': 'import helper as h\nprint(h.f("abc"))\n'},
        'main', '42\n', False),
    # The same definer reached through the BARE spelling `from helper import
    # f`: the call's suffix comes from `_imported_def_pts`'s tier order rather
    # than `module_member_function_csym`, but the same committed signature
    # must win over the importer's registration-time snapshot, and the extern
    # prototype the preamble rebuilds from `_effective_param_types` must say
    # `MojoList *`, the type the definition emits.
    'from_import_unannotated_param_definer_types_from_body': (
        {'helper.py': ('def f(p):\n'
                       '    for c in p:\n'
                       '        pass\n'
                       '    return 42\n'),
         'main.py': 'from helper import f\nprint(f("abc"))\n'},
        'main', '42\n', False),
    # A DIRECT call through a function-scoped `from PKG import submodule`
    # alias inside a NESTED closure. The nested body is emitted (lifted)
    # before the enclosing body, so the alias registration the body pass
    # performs (`_gen_stmt_FromImportStmt`'s submodule branch) has not run
    # yet when the nested call lowers: the call fell through to dynamic
    # getattr on the captured alias word and raised
    # `AttributeError: _fwg_children` at run time. This is the exact shape
    # `module_gen._gmp_seed_own_global_bools`'s `_walk_b` had (418c53a7e),
    # which made the self-hosted binary fail every compile; the plain
    # `import` spelling already worked because the import pre-scan
    # registers that alias before any body is emitted. The deferee is
    # unannotated like `_fwg_children` itself (`node: object`, no return
    # annotation).
    'call_from_import_submodule_alias_in_nested_closure': (
        {'pkg/__init__.py': '',
         'pkg/helper.py': ('def _fwg_children(node: object):\n'
                           '    return [node, node]\n'),
         'main.py': ('class Gen:\n'
                     '    def seed(self, stmts):\n'
                     '        from pkg import helper as _gex\n'
                     '        def walk(n):\n'
                     '            total = 0\n'
                     '            for c in _gex._fwg_children(n):\n'
                     '                total += 1\n'
                     '            return total\n'
                     '        return walk(stmts)\n'
                     '\n'
                     'print(Gen().seed(21))\n')},
        'main', '2\n', False),
    # The same direct call in a nested closure with the alias bound at
    # MODULE scope (the spelling that already worked): the guard that the
    # nested-closure fix above does not regress the module-scope registration.
    'call_from_import_submodule_alias_module_scope_in_nested_closure': (
        {'pkg/__init__.py': '',
         'pkg/helper.py': ('def _fwg_children(node: object):\n'
                           '    return [node, node]\n'),
         'main.py': ('from pkg import helper as _gex\n'
                     '\n'
                     'class Gen:\n'
                     '    def seed(self, stmts):\n'
                     '        def walk(n):\n'
                     '            total = 0\n'
                     '            for c in _gex._fwg_children(n):\n'
                     '                total += 1\n'
                     '            return total\n'
                     '        return walk(stmts)\n'
                     '\n'
                     'print(Gen().seed(21))\n')},
        'main', '2\n', False),
}


def _run_case(files, entry, want, value_read, gcc):
    failures = []
    with tempfile.TemporaryDirectory() as td:
        paths = {}
        for rel, src in files.items():
            path = os.path.join(td, rel)
            if os.path.dirname(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as fh:
                fh.write(src)
            paths[rel] = path
        entry_rel = entry + '.py'

        # Oracle: the fixture must be a valid program, or a compile refusal
        # below would be a harness mistake rather than a compiler bug.
        py = run_captured([sys.executable, paths[entry_rel]], cwd=td,
                          env=dict(os.environ, PYTHONPATH=td))
        if py.returncode != 0:
            failures.append(f"CPython on the fixture exited {py.returncode} "
                            f"({py.stderr[:400]}) — the fixture itself is wrong")
            return failures
        if py.stdout != want:
            failures.append(f"CPython printed {py.stdout!r}, expected "
                            f"{want!r} — the fixture is not the shape this "
                            "test pins")
            return failures

        objs = []
        order = ([r for r in paths
                  if r.endswith('.py') and r != entry_rel] + [entry_rel])
        for rel in order:
            module = rel[:-3].replace(os.sep, '.')
            try:
                c_text = compile_module_to_c(open(paths[rel]).read(),
                                             paths[rel], module)
            except Exception as e:  # noqa: BLE001 — reported, not swallowed
                failures.append(f"compile_module_to_c({module}) raised "
                                f"{type(e).__name__}: {e}")
                continue
            if not c_text or not c_text.strip():
                failures.append(f"compile_module_to_c({module}) produced no C")
                continue
            if rel == entry_rel:
                # The defect itself: a function VALUE must be the registered
                # function's address, not a runtime attribute read on the
                # alias's placeholder module marker.
                #
                # The check is on a dispatch-getattr CALL SITE carrying the
                # member name, not on co-presence in the TU: the prelude
                # always defines `_mojo_dispatch_getattr`, `mojo_class_register`
                # legitimately names a class the importer defines, and since
                # `ffe8f6b5d` a function value stored anywhere (a class body
                # included) is noted with `mojo_func_note(word, "double_it")`
                # — a string literal `_slit_N = "double_it"` that has nothing
                # to do with a getattr. The old co-presence check failed
                # `class_attr_local_function_value` on that note alone (the
                # program itself printed CPython's answer). Resolve the
                # emitted temps (`_t104 = _slit_10199;`) so the two-step
                # shape the defect actually emitted —
                # `_t103 = _mojo_dispatch_getattr (_t102, _t104)` — is caught.
                _member_names = ('double_it', 'dt', 'Widget')
                _slit_names = {}
                for _m in re.finditer(r'(_slit_\d+)\s*=\s*"([^"]*)"', c_text):
                    _slit_names[_m.group(1)] = _m.group(2)
                _temp_slits = {}
                for _ln in c_text.splitlines():
                    _tm = re.match(r'\s*(_t\d+)\s*=\s*(_slit_\d+)\s*;', _ln)
                    if _tm:
                        _temp_slits[_tm.group(1)] = _tm.group(2)
                _dyn_call = False
                for _ln in c_text.splitlines():
                    if 'mojo_register_getattr_dispatch' in _ln \
                            or re.search(r'static\s+int64_t\s+_mojo_dispatch_getattr\b', _ln):
                        continue
                    for _cm in re.finditer(r'_mojo_dispatch_getattr\s*\(([^)]*)\)', _ln):
                        _args = _cm.group(1)
                        if '"double_it"' in _args or '"dt"' in _args \
                                or '"Widget"' in _args:
                            _dyn_call = True
                        for _tok in re.findall(r'[_a-zA-Z]\w*', _args):
                            _slit = _tok if _tok in _slit_names \
                                else _temp_slits.get(_tok)
                            if _slit and _slit_names.get(_slit) in _member_names:
                                _dyn_call = True
                if _dyn_call:
                    failures.append(
                        "the importer's C still carries a member NAME as a "
                        "dynamic-getattr string — the read fell through to "
                        "the runtime dispatch that raises AttributeError on "
                        "the NULL module marker")
                if value_read and not re.search(
                        r'_funcptr_\w*double_it_\w+', c_text):
                    failures.append(
                        "the importer's C has no `_funcptr_*double_it_*` — "
                        "the function VALUE was not lowered to a function")
            c_file = os.path.join(td, rel.replace(os.sep, '_') + '.gen.c')
            obj = c_file + '.o'
            with open(c_file, 'w') as fh:
                fh.write(c_text)
            cc = subprocess.run(
                [gcc, '-fgimple', '-I', str(ROOT / 'runtime'), '-c',
                 c_file, '-o', obj],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if cc.returncode != 0:
                failures.append(f"gcc -fgimple rejected {module}'s C:\n"
                                f"{cc.stderr[:2000]}")
            else:
                objs.append(obj)

        if len(objs) == len(order):
            entry_c = os.path.join(td, 'entry.c')
            with open(entry_c, 'w') as fh:
                fh.write(ENTRY_SRC)
            exe = os.path.join(td, 'prog')
            link = subprocess.run(
                [gcc, '-o', exe, *objs, entry_c,
                 str(ROOT / 'runtime' / 'fire_runtime.c')],
                capture_output=True, text=True, timeout=COMPILE_TIMEOUT_S)
            if link.returncode != 0:
                failures.append("link failed (the registered symbol and the "
                                f"emitted extern disagree):\n{link.stderr[:2000]}")
            else:
                # The module's own top-level runs from a loader constructor,
                # which fires before the trivial `main` the entry supplies.
                run = run_captured([exe])
                if run.returncode != 0:
                    failures.append(
                        f"the built program exited {run.returncode}; stderr: "
                        f"{run.stderr[:800]!r}")
                elif run.stdout != want:
                    failures.append(
                        f"the built program printed {run.stdout!r}; CPython "
                        f"printed {want!r}")
    return failures


def main() -> int:
    gcc = find_gcc()
    failures = []
    for name, (files, entry, want, value_read) in CASES.items():
        for failure in _run_case(files, entry, want, value_read, gcc):
            failures.append(f"[{name}] {failure}")

    if failures:
        print("FAILED:")
        for failure in failures:
            print("  " + failure)
        return 1

    print(f"PASS: a function VALUE read through a module alias is a real "
          f"function value in the per-file compile ({len(CASES)} shapes); "
          "each program runs and prints CPython's answer")
    return 0


if __name__ == '__main__':
    sys.exit(main())
