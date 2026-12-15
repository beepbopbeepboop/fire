#!/usr/bin/env python3
"""Regression test: an own-module global whose module-level binding value is
a Python bool prints as True/False when read INSIDE a function.

Bug (its doc is retired with this fix -- an own-module global bool read
inside a function printed 0/1): `g = False` at module level, `print(g)`
inside `f()` printed `0`/`1` on the compiled path while the interpreter
(and the compiled TOPLEVEL print of the same value) said `False`/`True`.
The same loss hit every spelling that reads the global from inside a
function: a direct print, an assignment copy (`v = g`), a match capture
(`match g: case v:`).

Mechanism: a bool's C type is a plain `int` here, so the print dispatch
asks `exprtypes.is_python_bool_expr` whether the VALUE is a bool. For a
bare name the only evidence was `gen._bool_valued`, recorded by
`_record_bool_valued` AT THE BINDING -- and function bodies are lowered
BEFORE `_toplevel`, so at function-lowering time the toplevel `g = False`
store had not run in emission order and the name was not recorded yet.
(The imported-global twin of the evidence already rode in
`_imported_global_bool`, registered by the import scan -- see
test_codegen_module_alias_global_read.py /
test_codegen_imported_global_unannotated_scalar.py.)

Fix: the module-level binding scan seeds `_own_global_bool` (module_gen's
`_gmp_seed_own_global_bools`, last-bind-wins in source order, the
definer-side `py_bool` model: a `BoolLiteral` RHS records the name, every
other bind shape clears it) BEFORE any function body is lowered;
`is_python_bool_expr` grows the arm that consults it for a bare read that
is not a local (the shadow gate is the one `bare_global_read_plan`
decides by -- a same-named local wins, a `global`-declared name does not
shadow because `_gen_stmt_GlobalStmt` seeds `var_types` for type inference
while the read path checks `_func_declared_globals` first); and every
store that writes the globals field (`_mirror_own_global_bool` at the
AssignStmt global-routing branches, plus the toplevel/`global` gate in
`_record_bool_valued`) mirrors its verdict into the record, so a later
rebind clears it the same way it clears `_bool_valued`.

Expected answers are CPython's, computed by running each fixture under the
test's own interpreter -- a fixture that is not valid Python is reported
as a harness mistake, not a compiler verdict.

Residuals (stated, not papered over -- both PRE-EXISTING, identical on the
base tree, measured 2026-12-15):
  * A function that rebinds the global (`global g; g = 7`) and a LATER-
    lowered function or toplevel print of the same name: the record
    follows lowering order, the runtime follows call order, so a static
    format answer cannot match both -- the same residual class the
    `_bool_valued` mechanism itself has (a toplevel `g = False` store
    re-marks the name after an earlier-lowered function unmarked it).
  * A function-scope assignment to a global-shaped name WITHOUT `global`
    (`def f(): g = 5`) writes through to the globals field instead of
    binding a local (bugs/CODEGEN_local_assign_writes_through_global_field).
    The in-function print is still right (the field holds the stored
    value); the global read AFTER the call is not. Not pinned here.

Run: python3 tools/memslot.py --gb 8 --label own-global-bool -- \
     python3 test_codegen_own_global_bool_print.py
"""

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_gimple_runner import (  # noqa: E402
    compile_mojo_to_gimple_exe, run_executable_stdout)

# name -> program source. Every expected answer is CPython's, computed by
# the oracle run below; nothing here hard-codes a value the compiler is
# allowed to disagree with.
CASES = {
    # ── the bug's three symptoms, both polarities ──────────────────────
    'direct_print_false': (
        'g = False\n'
        'def f():\n'
        '    print("direct", g)\n'
        'f()\n'),
    'direct_print_true': (
        'g = True\n'
        'def f():\n'
        '    print("direct", g)\n'
        'f()\n'),
    'assignment_copy': (
        'g = False\n'
        'def f():\n'
        '    v = g\n'
        '    print("copy", v)\n'
        'f()\n'),
    'match_capture': (
        'g = False\n'
        'def f():\n'
        '    match g:\n'
        '        case v:\n'
        '            print("cap", v)\n'
        'f()\n'),
    # The toplevel print of the same value was already correct before the
    # fix; kept so the seed cannot regress the shape that worked.
    'toplevel_control': (
        'g = False\n'
        'print("mod", g)\n'),
    # ── shadowing: a local/param of the same name wins ─────────────────
    'local_shadow': (
        'g = False\n'
        'def f():\n'
        '    g = 5\n'
        '    print("local", g)\n'
        'f()\n'),
    'param_shadow': (
        'g = False\n'
        'def f(g):\n'
        '    print("param", g)\n'
        'f(3)\n'),
    # ── rebinds clear (or set) the record ──────────────────────────────
    'module_rebind_to_int': (
        'g = False\n'
        'g = 5\n'
        'def f():\n'
        '    print(g)\n'
        'f()\n'),
    'global_rebind_to_int': (
        'g = False\n'
        'def f():\n'
        '    global g\n'
        '    g = 7\n'
        '    print(g)\n'
        'f()\n'),
    'global_read_then_rebind': (
        'g = False\n'
        'def f():\n'
        '    global g\n'
        '    print(g)\n'
        '    g = 7\n'
        '    print(g)\n'
        'f()\n'),
    'global_rebind_to_bool': (
        'g = 5\n'
        'def f():\n'
        '    global g\n'
        '    g = True\n'
        '    print(g)\n'
        'f()\n'),
    # ── ordering / annotation / augmented shapes ───────────────────────
    # The function is DEFINED before the binding executes; the read happens
    # at call time, after the binding -- the seed must see the binding
    # regardless of where the function sits in source order.
    'def_before_binding': (
        'def f():\n'
        '    print(g)\n'
        'g = False\n'
        'f()\n'),
    'annotated_bool': (
        'FLAG: bool = False\n'
        'def f():\n'
        '    print(FLAG)\n'
        'f()\n'),
    # An augmented assignment rebinds the global to a non-bool
    # (`False + 0` is the int 0), so the record must clear -- the same rule
    # the definer-side export scan applies ("an augmented name is no longer
    # a bool").
    'augmented_clears': (
        'g = False\n'
        'g += 0\n'
        'def f():\n'
        '    print(g)\n'
        'f()\n'),
    # ── controls: shapes that must not gain a bool answer ──────────────
    'int_global_control': (
        'g = 5\n'
        'def f():\n'
        '    print(g)\n'
        'f()\n'),
    'bool_local_control': (
        'def f():\n'
        '    b = True\n'
        '    print(b)\n'
        'f()\n'),
}


def _cpython_stdout(src):
    r = subprocess.run([sys.executable, '-c', src],
                       capture_output=True, text=True)
    if r.returncode != 0:
        return None, r.stderr[:400]
    return r.stdout, None


def main():
    failures = []
    for name, src in CASES.items():
        want, err = _cpython_stdout(src)
        if want is None:
            failures.append(f"[{name}] the fixture is not valid Python: {err}")
            continue
        exe = None
        try:
            exe = compile_mojo_to_gimple_exe(src, filename=name + '.py')
            out = run_executable_stdout(exe)
        except Exception as e:      # noqa: BLE001 — a refusal is a failure
            failures.append(f"[{name}] did not compile and run: "
                            f"{str(e).splitlines()[0][:200]}")
            continue
        finally:
            if exe:
                try:
                    os.unlink(exe)
                except OSError:
                    pass
        if out != want:
            failures.append(f"[{name}] compiled printed {out!r}; "
                            f"CPython printed {want!r}")

    if failures:
        print("FAILED:")
        for f in failures:
            print("  " + f)
        return 1
    print(f"PASS: an own-module global bool reads as True/False inside a "
          f"function ({len(CASES)} shapes, each matched against CPython "
          "running the same fixture)")
    return 0


if __name__ == "__main__":
    sys.exit(main())