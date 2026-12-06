#!/usr/bin/env python3
"""Regression for bugs/BUG-2026-037 (game tree): a top-level `var` declaration
of a module global resolved to an UNINITIALIZED LOCAL SHADOW on the read side.

`var g: List[Int] = List[Int]()` at module scope emitted a `_toplevel` local
`MojoList * g;` that was never assigned (the constructor result went to
`_root_globals.g` via `_write_dest`), and the next top-level statement
(`g.append(5)`) read the local — a garbage/NULL pointer dereferenced inside
`_list_word_push`, SIGSEGV during module init on BOTH the `fire build` and
`fire dylib` (dlopen) paths.

Root cause: `_gen_stmt_VarDecl` declared the local unconditionally, while the
plain-AssignStmt top-level arm declares nothing; `bare_global_read_plan`'s
gate (`name not in var_types`) then failed and every later read resolved to
the shadow instead of the globals struct. The fix declines the local
declaration for a top-level `var` of this module's own global, so reads and
writes stay on the same storage (the field), and carries the value's type
knowledge onto the global's NAME via `_note_global_store_types` (the same
helper both AssignStmt global arms use).

Each case is a whole program: build it, run it, and require the exact
expected stdout. Case 4 guards the other direction — an ordinary FUNCTION-LOCAL
`var` (and a function local shadowing a same-named module global) must keep
declaring and reading its local, exactly as before.
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

CASES = {
    # The bug's exact shape: top-level container mutation + a function read.
    "list_global_append": (
        '''\
var g: List[Int] = List[Int]()
g.append(5)
g.append(6)

def probe_len(a: Int64, b: Int64) -> Int64:
    return Int64(len(g))

def main():
    print("len", probe_len(0, 0))
    print("g0", g[0])
''',
        'len 2\ng0 5\n',
    ),
    # The dict twin the bug doc names but did not re-verify.
    "dict_global_setitem": (
        '''\
var d: Dict[String, Int] = Dict[String, Int]()
d["k"] = 1

def probe_val(a: Int64, b: Int64) -> Int64:
    return Int64(d["k"])

def main():
    print("dict", probe_val(0, 0))
''',
        'dict 1\n',
    ),
    # No-initializer declaration: the auto-alloc branch must write the fresh
    # container to the FIELD, not to a shadow local.
    "list_global_no_init": (
        '''\
var g: List[Int]
g.append(3)
var n: Int = 7
n = n + 1

def probe(a: Int64, b: Int64) -> Int64:
    return Int64(len(g)) + Int64(n)

def main():
    print("probe", probe(0, 0))
    print("g", g[0], "n", n)
''',
        'probe 9\ng 3 n 8\n',
    ),
    # Guard: function-local `var` (and a local shadowing a module global of
    # the same name) is untouched — the local declaration stands and the
    # global field stays zero.
    "function_local_var_unchanged": (
        '''\
var g: List[Int] = List[Int]()
g.append(1)

def f(a: Int64) -> Int64:
    var g: List[Int] = List[Int]()
    g.append(Int(a))
    return Int64(len(g))

def main():
    print("local", f(9))
    print("global", len(g))
''',
        'local 1\nglobal 1\n',
    ),
}


def main():
    tmp = os.path.join(HERE, '.tmp')
    os.makedirs(tmp, exist_ok=True)
    failures = 0
    for name, (src, want) in CASES.items():
        drv = os.path.join(tmp, f'toplevel_var_{name}.mojo')
        with open(drv, 'w') as fh:
            fh.write(src)
        exe = os.path.join(tmp, f'toplevel_var_{name}')
        if os.path.exists(exe):
            os.remove(exe)
        b = subprocess.run(
            [sys.executable, os.path.join(HERE, 'fire.py'), 'build', drv, '-o', exe],
            capture_output=True, text=True)
        if b.returncode != 0 or not os.path.exists(exe):
            print(f'FAIL {name}: build (exit {b.returncode})\n',
                  (b.stdout + b.stderr)[-1500:])
            failures += 1
            continue
        run = subprocess.run([exe], capture_output=True, text=True)
        if run.returncode != 0 or run.stdout != want:
            print(f'FAIL {name}: stdout {run.stdout!r} (exit {run.returncode}), '
                  f'want {want!r}')
            if run.stderr:
                print(run.stderr[-500:])
            failures += 1
            continue
        print(f'PASS {name}')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())