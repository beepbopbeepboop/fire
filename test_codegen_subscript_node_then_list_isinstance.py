#!/usr/bin/env python3
"""A local bound to a subscript of a list of structs AND later to a list
literal: the subscript's element type must resolve during the local-type
scan, so the two bindings disagree and the name is boxed -- not declared the
list's C type with the node stored into it.

Item 7 of bugs/mid/CODEGEN_selfhost_workarounds_hide_compiler_gaps.md.
`x = nodes[0]` (a `Node`, from a subscript) then `x = [9]` (a list) used to
declare `x` the `MojoList *`: the subscript fell to the int64_t unknown
fallback in the declaration inference (the container-elem table is emptied
per function by `_reset_func`), so the struct/container conflict was never
seen and the node was stored into the list slot. `isinstance(x, Node)` then
answered False through the list-subclass arm (`mojo_listsub_isinst`). The fix
seeds the body's own container element types during the local-type scan, so
the subscript resolves and the name is boxed like every other multi-kind
pointer.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_codegen_subscript_node_then_list_isinstance.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

CASES = {
    # The doc's item-7 shape: a node read out of a list, then the name
    # rebound to a list literal. `isinstance(x, Node)` was False before the
    # fix (x declared the list type), True in CPython.
    'subscript_node_then_list_isinstance': """\
class Node:
    def __init__(self, v):
        self.v = v

def f():
    nodes = [Node(1), Node(2)]
    x = nodes[0]
    print(isinstance(x, Node))
    x = [9]
    print(isinstance(x, list))

f()
""",
    # Same shape, both isinstance checks AFTER the rebind: the node answer is
    # False (it is a list now), the list answer True. Pins that the boxed
    # name dispatches by kind at each read, not just the first.
    'subscript_node_then_list_both_after': """\
class Node:
    def __init__(self, v):
        self.v = v

def f():
    nodes = [Node(1), Node(2)]
    x = nodes[0]
    x = [9]
    print(isinstance(x, Node))
    print(isinstance(x, list))

f()
""",
    # No rebind: the node-only subscript already worked and must keep
    # working (the seed must not regress the single-kind case).
    'subscript_node_alone_isinstance': """\
class Node:
    def __init__(self, v):
        self.v = v

def f():
    nodes = [Node(1), Node(2)]
    x = nodes[0]
    print(isinstance(x, Node))
    print(x.v)

f()
""",
    # A node subscript rebound to a list, read through the list afterwards:
    # the list store must be observable, not a stale node pointer.
    'subscript_node_then_list_len': """\
class Node:
    def __init__(self, v):
        self.v = v

def f():
    nodes = [Node(1), Node(2)]
    x = nodes[0]
    print(isinstance(x, Node))
    x = [7, 8]
    print(len(x))
    print(x[1])

f()
""",
}


def _cpython_stdout(src: str, wd: str) -> str:
    p = os.path.join(wd, 'ref.py')
    with open(p, 'w') as f:
        f.write(src)
    r = run_captured([sys.executable, p])
    if r.returncode != 0:
        raise RuntimeError(f"the CPython reference program failed: {r.stderr}")
    return r.stdout


def _compiled_stdout(src: str) -> str:
    exe = compile_mojo_to_gimple_exe(src)
    r = run_captured([exe])
    if r.returncode != 0:
        raise RuntimeError(f"the compiled program exited {r.returncode}: {r.stderr[:300]}")
    return r.stdout


def main() -> int:
    failed = 0
    with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as wd:
        for name, src in CASES.items():
            try:
                want = _cpython_stdout(src, wd)
                got = _compiled_stdout(src)
            except Exception as e:
                print(f"FAIL  {name}: {str(e)[:400]}")
                failed += 1
                continue
            if got != want:
                print(f"FAIL  {name}: compiled stdout {got!r} != CPython {want!r}")
                failed += 1
            else:
                print(f"PASS  {name}")
    print(f"{len(CASES) - failed}/{len(CASES)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
