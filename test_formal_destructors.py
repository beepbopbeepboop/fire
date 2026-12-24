#!/usr/bin/env python3
"""A struct's `__del__` runs at its local's last use on the formal path.

Before this change nothing called `__del__` on the formal path at all: the
program printed what it printed without the destructor's effect and exited 0.
`formal/destructors.py` places the call after the last use.

    python3 test_formal_destructors.py [-v] [name ...]

Two kinds of test, and they answer different questions:

* END-TO-END (`EXPECTED_OUTPUT` below): a Mojo program is built through
  `fire.py build --formal` for both architectures, run, and its stdout compared
  with a hand-written expectation. The expectation is Mojo's, NOT CPython's: CPython
  keeps a local alive until its frame ends, which is a different rule, so a
  CPython oracle would be wrong here. Every expectation was checked against
  `tools/mojo run` (the real compiler) when it was written.

* AST (`RefusalTests`): `insert_destructor_calls` on parsed source. These pin
  which candidates are placed and which are refused and WHY, so a refusal cannot
  silently become a placement, or a placement a refusal, without this file
  noticing. The refused shapes are not built end-to-end because they are wrong
  today and that is the open work `bugs/mid/FORMAL_del_is_never_run.md` names.
"""
import os
import platform
import subprocess
import sys
import tempfile
import unittest

import fire_compiler as F
from formal import destructors as DS

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 300
BACKENDS = ("arm64", "x86_64")

# ── end-to-end ────────────────────────────────────────────────────────────────

_D = (
    "struct D:\n"
    "    var a: Int\n"
    "    def __init__(out self, a: Int):\n"
    "        self.a = a\n"
    "    def __del__(deinit self):\n"
    "        print(9)\n"
    "\n"
)

_P = (
    "struct P:\n"
    "    var a: Int\n"
    "    var b: Int\n"
    "    def __init__(out self, a: Int, b: Int):\n"
    "        self.a = a\n"
    "        self.b = b\n"
    "    def __del__(deinit self):\n"
    "        print(self.a + self.b)\n"
    "\n"
)

# (name, mojo source, Mojo's stdout)
EXPECTED_OUTPUT = [
    # The bug report's own program: the destructor runs after the last use.
    ("doc_example",
     _D + "def main():\n"
          "    var d = D(3)\n"
          "    print(d.a)\n",
     "3\n9\n"),

    # ASAP, not scope end: the destructor is BEFORE the statement after the last
    # use. Scope-end destruction would print 3, 7, 9.
    ("asap_after_last_use",
     _D + "def main():\n"
          "    var d = D(3)\n"
          "    print(d.a)\n"
          "    print(7)\n",
     "3\n9\n7\n"),

    # A value no statement uses is destroyed straight after its declaration.
    ("unused_local_destroyed_at_declaration",
     _D + "def main():\n"
          "    var u = D(1)\n"
          "    print(5)\n",
     "9\n5\n"),

    # Two locals that both end at one statement are destroyed in reverse order of
    # declaration (`y` before `x`), after the statement's own output.
    ("two_locals_end_together_reverse_order",
     "struct Q:\n"
     "    var a: Int\n"
     "    def __init__(out self, a: Int):\n"
     "        self.a = a\n"
     "    def __del__(deinit self):\n"
     "        print(self.a)\n"
     "\n"
     "def main():\n"
     "    var x = Q(1)\n"
     "    var y = Q(2)\n"
     "    print(x.a, y.a)\n"
     "    print(4)\n",
     "1 2\n2\n1\n4\n"),

    # A two-field struct is a FRAME on this path, and its destructor reads its
    # fields through the frame address.
    ("framed_struct_destructor",
     _P + "def main():\n"
          "    var p = P(2, 5)\n"
          "    print(p.a)\n"
          "    print(8)\n",
     "2\n7\n8\n"),
]


def _build_and_run(src, backend, tmpdir):
    path = os.path.join(tmpdir, "prog.mojo")
    with open(path, "w") as f:
        f.write(src)
    out = os.path.join(tmpdir, f"prog_{backend}")
    cmd = [sys.executable, FIRE, "build", "--formal", "--no-prove",
           f"--backend={backend}", "-o", out, path]
    p = subprocess.run(cmd, capture_output=True, text=True,
                       timeout=BUILD_TIMEOUT, cwd=HERE)
    if p.returncode != 0:
        return None, (p.stderr or p.stdout or "")
    r = subprocess.run([out], capture_output=True, text=True, timeout=60)
    return r.stdout, f"exit {r.returncode}"


class EndToEnd(unittest.TestCase):
    def setUp(self):
        if platform.machine() not in ("arm64", "aarch64"):
            self.skipTest(f"formal output is arm64-only, host is {platform.machine()}")


def _make_e2e(name, src, expected):
    def test(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
            for backend in BACKENDS:
                got, note = _build_and_run(src, backend, td)
                self.assertIsNotNone(got, f"{backend}: build refused: {note}")
                self.assertEqual(got, expected, f"{backend}: {note}")
    return test


for _name, _src, _expected in EXPECTED_OUTPUT:
    setattr(EndToEnd, f"test_{_name}", _make_e2e(_name, _src, _expected))


# ── AST: what is placed, and what is refused, and why ─────────────────────────

def _function(src, name):
    for node in F.parsed_source(src):
        if isinstance(node, F.FunctionDef) and node.name == name:
            return node
    raise KeyError(name)


def _run(src, fn_name):
    """Parse `src`, run the pass on `fn_name`, and return (body, refusals,
    the destructor calls the pass wrote, as (local, statement index))."""
    stmts = F.parsed_source(src)
    structs = [s for s in stmts if isinstance(s, F.StructDef)]
    destructible = DS.destructible_structs(structs)
    fn = _function(src, fn_name)
    refused = DS.insert_destructor_calls(fn.body, destructible)
    calls = []
    for i, s in enumerate(fn.body):
        if isinstance(s, F.ExprStmt) and isinstance(s.value, F.CallExpr) \
                and isinstance(s.value.func, F.MemberExpr) \
                and s.value.func.member == DS.DESTRUCTOR:
            calls.append((s.value.func.obj.name, i))
    return fn.body, refused, calls


_STRUCT = (
    "struct D:\n"
    "    var a: Int\n"
    "    def __init__(out self, a: Int):\n"
    "        self.a = a\n"
    "    def __del__(deinit self):\n"
    "        print(9)\n"
    "    def get(self) -> Int:\n"
    "        return self.a\n"
    "    def eat(deinit self) -> Int:\n"
    "        return self.a\n"
    "\n"
    "struct N:\n"
    "    var a: Int\n"
    "    def __init__(out self, a: Int):\n"
    "        self.a = a\n"
    "\n"
)


class RefusalTests(unittest.TestCase):
    def test_last_use_as_borrowed_argument_is_placed_after_it(self):
        src = _STRUCT + "def f():\n    var d = D(3)\n    print(d.a)\n    print(7)\n"
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 2)])

    def test_unused_local_is_placed_straight_after_declaration(self):
        src = _STRUCT + "def f():\n    var u = D(1)\n    print(5)\n"
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("u", 1)])

    def test_struct_without_destructor_is_not_a_candidate(self):
        src = _STRUCT + "def f():\n    var n = N(1)\n    print(n.a)\n"
        _, refused, calls = _run(src, "f")
        self.assertEqual((refused, calls), ([], []))

    def test_move_is_refused(self):
        src = _STRUCT + "def f():\n    var d = D(3)\n    var e = d^\n    print(e.a)\n"
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("d", "D", DS.BARE_USE)])
        self.assertEqual(calls, [])

    def test_consuming_method_is_refused(self):
        src = _STRUCT + "def f():\n    var d = D(3)\n    print(d.eat())\n"
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("d", "D", DS.CONSUMING_METHOD)])
        self.assertEqual(calls, [])

    def test_last_use_inside_a_temporary_is_refused(self):
        # Measured against `tools/mojo run`: the destructor runs before the print,
        # so statement-end placement would print the answers in the wrong order.
        src = _STRUCT + "def f():\n    var q = D(6)\n    print(q.get())\n"
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("q", "D", DS.MID_STATEMENT_END)])
        self.assertEqual(calls, [])

    def test_last_use_inside_a_compound_statement_is_refused(self):
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    if c:\n        print(d.a)\n")
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("d", "D", DS.COMPOUND_LAST_USE)])
        self.assertEqual(calls, [])

    def test_early_return_before_the_last_use_is_refused(self):
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    if c:\n        return\n    print(d.a)\n")
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("d", "D", DS.EARLY_EXIT)])
        self.assertEqual(calls, [])

    def test_python_source_is_not_handled(self):
        src = _STRUCT + "def f():\n    var d = D(3)\n    print(d.a)\n"
        stmts = F.parsed_source(src)
        destructible = DS.destructible_structs(
            [s for s in stmts if isinstance(s, F.StructDef)])
        fn = _function(src, "f")
        before = len(fn.body)
        DS.insert_destructor_calls(fn.body, destructible, enabled=False)
        self.assertEqual(len(fn.body), before)


if __name__ == "__main__":
    unittest.main(verbosity=2)
