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

    # The doc's two EARLY_EXIT shapes, measured against `tools/mojo run`:
    # with no use of the value on the exit path it dies at the START of the
    # arm that leaves (`9, 1`, before the arm's own `print`); with a use on
    # the path, after the arm's read and before the `return` (`3, 9`).
    ("early_return_no_use_on_exit_path",
     _D + "def f(c: Bool):\n"
          "    var d = D(3)\n"
          "    if c:\n        print(1)\n        return\n"
          "    print(d.a)\n    print(7)\n"
          "def main():\n"
          "    f(True)\n    f(False)\n",
     "9\n1\n3\n9\n7\n"),

    ("early_return_use_on_exit_path",
     _D + "def g(c: Bool):\n"
          "    var d = D(3)\n"
          "    if c:\n        print(d.a)\n        return\n"
          "    print(d.a)\n    print(7)\n"
          "def main():\n"
          "    g(True)\n",
     "3\n9\n"),

    # Reverse declaration order across nesting levels: the arm-local dies
    # FIRST (`20`), the outer local after it (`1`). Measured.
    ("nested_reverse_declaration_order",
     "struct A:\n"
     "    var a: Int\n"
     "    def __init__(out self, a: Int):\n"
     "        self.a = a\n"
     "    def __del__(deinit self):\n"
     "        print(self.a)\n"
     "\n"
     "struct Z:\n"
     "    var a: Int\n"
     "    def __init__(out self, a: Int):\n"
     "        self.a = a\n"
     "    def __del__(deinit self):\n"
     "        print(self.a * 10)\n"
     "\n"
     "def f(c: Bool):\n"
     "    var a1 = A(1)\n"
     "    if c:\n"
     "        var z1 = Z(2)\n"
     "        print(a1.a, z1.a)\n"
     "        return\n"
     "    print(a1.a)\n"
     "def main():\n"
     "    f(True)\n",
     "1 2\n20\n1\n"),

    # An unreachable mention after a top-level return is dead code, not a live
    # use (measured: the real compiler prints `9`, then returns). The destructor
    # runs at the last LIVE use — here, the declaration — so it is not delayed
    # by the unreachable tail.
    ("unused_destroyed_before_return_unreachable_mention_after",
     _D + "def f():\n"
          "    var d = D(3)\n"
          "    return\n"
          "    print(d.a)\n"
          "def main():\n"
          "    f()\n",
     "9\n"),

    # The doc's EARLY_EXIT shapes, measured against `tools/mojo run`: a nested
    # exit inside an arm that already has its own exit is PLACED (2026-12-25),
    # in the three measured forms below plus the refusal boundary after them.
    ("nested_exit_no_read_in_exiting_arm",
     _D + "def f(c: Bool, x: Bool):\n"
          "    var d = D(3)\n"
          "    if c:\n        if x:\n            return\n"
          "        print(1)\n        return\n"
          "    print(d.a)\n    print(7)\n"
          "def main():\n"
          "    f(True, True)\n    f(True, False)\n    f(False, False)\n",
     "9\n9\n1\n3\n9\n7\n"),

    ("nested_exit_read_then_exit_in_exiting_arm",
     _D + "def f(c: Bool, x: Bool):\n"
          "    var d = D(3)\n"
          "    if c:\n        if x:\n            return\n"
          "        print(d.a)\n        return\n"
          "    print(d.a)\n"
          "def main():\n"
          "    f(True, True)\n    f(True, False)\n    f(False, False)\n",
     "9\n3\n9\n3\n9\n"),

    ("nested_read_and_exit_compound_before_arm_exit",
     _D + "def f(c: Bool, x: Bool):\n"
          "    var d = D(3)\n"
          "    if c:\n        if x:\n            print(d.a)\n            return\n"
          "        return\n"
          "    print(7)\n    print(d.a)\n"
          "def main():\n"
          "    f(True, True)\n    f(True, False)\n    f(False, False)\n",
     "3\n9\n9\n7\n3\n9\n"),

    ("two_nested_exit_arms_in_an_exiting_arm",
     _D + "def f(c: Bool, x: Bool, y: Bool):\n"
          "    var d = D(3)\n"
          "    if c:\n        if x:\n            return\n"
          "        if y:\n            return\n"
          "        print(d.a)\n        return\n"
          "    print(d.a)\n"
          "def main():\n"
          "    f(True, True, False)\n    f(True, False, True)\n"
          "    f(True, False, False)\n    f(False, False, False)\n",
     "9\n9\n3\n9\n3\n9\n"),

    # The live use before the return is the last use; the unreachable mention
    # after the return must not extend the lifetime (measured: `3, 9`).
    ("live_use_before_return_ignores_unreachable_mention_after",
     _D + "def f():\n"
          "    var d = D(3)\n"
          "    print(d.a)\n"
          "    return\n"
          "    print(d.a)\n"
          "def main():\n"
          "    f()\n",
     "3\n9\n"),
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
        if _is_dtor(s):
            calls.append((s.value.func.obj.name, i))
    return fn.body, refused, calls


def _is_dtor(stmt, name=None):
    """True if `stmt` is a `__del__()` call statement — for `name` given, on
    that local specifically."""
    return (isinstance(stmt, F.ExprStmt)
            and isinstance(stmt.value, F.CallExpr)
            and isinstance(stmt.value.func, F.MemberExpr)
            and stmt.value.func.member == DS.DESTRUCTOR
            and (name is None or stmt.value.func.obj.name == name))


def _dtor_names(stmts):
    """The locals destroyed by the destructor-call statements in `stmts`, in
    order."""
    return [s.value.func.obj.name for s in stmts if _is_dtor(s)]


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

    def test_early_return_before_the_last_use_is_placed_at_the_arm_start(self):
        # Measured (`tools/mojo run`): with no use of the value on the exit
        # path it dies at the START of the arm that leaves — `9` prints
        # before `1`, not after the arm's last statement. The `return` is
        # left as written, and the fall-through call still goes after the
        # last use.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    if c:\n        return\n    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        then = body[1].then_body
        self.assertEqual(_dtor_names(then), ["d"])
        self.assertIsInstance(then[-1], F.ReturnStmt)

    def test_exit_path_read_is_destroyed_after_the_last_read_in_the_arm(self):
        # Measured: `g(True)` prints `3, 9` — the destructor runs after the
        # arm's read and before the `return`, not at the arm's start and not
        # only after the function's last use.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    if c:\n        print(d.a)\n        return\n"
                         "    print(d.a)\n    print(7)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        then = body[1].then_body
        self.assertIsInstance(then[0], F.ExprStmt)      # the read comes first
        self.assertEqual(_dtor_names(then), ["d"])
        self.assertIsInstance(then[-1], F.ReturnStmt)

    def test_exit_after_the_last_use_leaves_the_placement_unchanged(self):
        # Measured: `3, 9, 5, 1` — the value ends at its last use even though
        # an exit follows it; the call stays after the last use and the exit
        # is outside the region the scan covers.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n    print(d.a)\n"
                         "    print(5)\n    if c:\n        print(1)\n"
                         "        return\n    print(7)\n")
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 2)])

    def test_nested_exit_arm_inside_a_falling_through_arm_is_placed(self):
        # Measured: the nested arm that leaves without reading gets the call
        # at its start (`9`), while the outer arm falls through to the last
        # use untouched.
        src = _STRUCT + ("def f(c: Bool, x: Bool):\n    var d = D(3)\n"
                         "    if c:\n        if x:\n            return\n"
                         "        print(1)\n    print(d.a)\n    print(7)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        outer = body[1].then_body            # [IfStmt, print(1)]
        inner = outer[0]
        self.assertEqual(_dtor_names(inner.then_body), ["d"])
        self.assertIsInstance(inner.then_body[-1], F.ReturnStmt)
        self.assertIsInstance(outer[1], F.ExprStmt)   # the outer print, untouched

    def test_exit_arm_inside_a_loop_body_is_placed(self):
        # Measured: `m9(True)` prints `9` — the call lands at the start of
        # the arm inside the loop body; the fall-through call stays after
        # the last use, past the loop.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    for i in range(2):\n        if c:\n"
                         "            return\n        print(1)\n"
                         "    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        inner = body[1].body[0]              # the `if c:` inside the loop body
        self.assertEqual(_dtor_names(inner.then_body), ["d"])
        self.assertIsInstance(inner.then_body[-1], F.ReturnStmt)

    def test_break_inside_a_loop_does_not_refuse(self):
        # A `break` ends an iteration, not the value: the call stays after
        # the last use, past the loop.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    for i in range(2):\n        if c:\n"
                         "            break\n        print(1)\n"
                         "    print(d.a)\n")
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])

    def test_declaration_inside_a_loop_body_with_a_returning_arm(self):
        # Measured: `m14(True)` prints `9`, `m14(False)` prints `3, 9, 3, 9`
        # — the scan runs inside the loop body's own block, so the
        # arm-start call and the after-last-use call both land there, per
        # iteration.
        src = _STRUCT + ("def f(c: Bool):\n"
                         "    for i in range(2):\n        var d = D(3)\n"
                         "        if c:\n            return\n"
                         "        print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [])          # nothing at the function's top level
        loop_body = body[0].body
        self.assertEqual(_dtor_names(loop_body), ["d"])   # after the last use
        inner = loop_body[1]
        self.assertEqual(_dtor_names(inner.then_body), ["d"])
        self.assertIsInstance(inner.then_body[-1], F.ReturnStmt)

    def test_raise_in_an_exiting_arm_is_placed_like_a_return(self):
        # Measured (`m8d`): the destructor runs before the raise propagates
        # — `9`, then the exception. A `raise` with no read on the path gets
        # the call at the arm's start, exactly like a `return`.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    if c:\n        raise\n    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        then = body[1].then_body
        self.assertEqual(_dtor_names(then), ["d"])
        self.assertIsInstance(then[-1], F.RaiseStmt)

    def test_two_locals_dying_at_one_statement_in_an_arm_keep_reverse_declaration_order(self):
        # Measured: the arm-local dies FIRST — reverse declaration order
        # holds across nesting levels, not just within one block.
        src = _STRUCT + ("def f(c: Bool):\n    var x = D(1)\n"
                         "    if c:\n        var y = D(2)\n"
                         "        print(x.a, y.a)\n        return\n"
                         "    print(x.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("x", 3)])
        then = body[1].then_body
        self.assertEqual(_dtor_names(then), ["y", "x"])
        self.assertIsInstance(then[0], F.VarDecl)
        self.assertIsInstance(then[-1], F.ReturnStmt)

    def test_return_whose_value_reads_the_local_is_refused(self):
        # The exit's value is evaluated before any call this pass could
        # place, and that order is unmeasured, so the shape stays refused.
        src = _STRUCT + ("def f(c: Bool):\n    var d = D(3)\n"
                         "    if c:\n        return d.a\n    print(d.a)\n")
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("d", "D", DS.EARLY_EXIT)])
        self.assertEqual(calls, [])

    def test_nested_exit_inside_an_exiting_arm_is_placed(self):
        # Measured (`tools/mojo run`): h(True, True) prints `9` — the nested
        # arm that leaves without reading gets the call at its START;
        # h(True, False) prints `3, 9` — the arm's own read destroys after the
        # read, before the arm's return. The top-level last use still gets the
        # call after it.
        src = _STRUCT + ("def f(c: Bool, x: Bool):\n    var d = D(3)\n"
                         "    if c:\n        if x:\n            return\n"
                         "        print(d.a)\n        return\n    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        arm = body[1].then_body               # [IfStmt, print, dtor, return]
        self.assertEqual(_dtor_names(arm), ["d"])
        self.assertIsInstance(arm[2], F.ExprStmt)   # after the arm's read
        self.assertIsInstance(arm[-1], F.ReturnStmt)
        nested = arm[0].then_body             # [dtor, return]
        self.assertEqual(_dtor_names(nested), ["d"])   # the nested arm's own

    def test_nested_exit_in_an_arm_that_never_reads_is_placed_once_at_the_arm_start(self):
        # Measured: g(True, True) prints `9` and g(True, False) prints `9, 1`
        # — the arm never reads the name, so the value is dead at the arm's
        # start on EVERY path inside it: the one call there covers the nested
        # exit arm too (a second call inside the nested arm would destroy
        # twice), and it prints before the arm's own `print(1)`.
        src = _STRUCT + ("def f(c: Bool, x: Bool):\n    var d = D(3)\n"
                         "    if c:\n        if x:\n            return\n"
                         "        print(1)\n        return\n"
                         "    print(d.a)\n    print(7)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        arm = body[1].then_body               # [dtor, IfStmt, print(1), return]
        self.assertEqual(_dtor_names(arm), ["d"])
        self.assertIsInstance(arm[0], F.ExprStmt)   # at the arm's START
        nested = arm[1].then_body             # [return] — untouched
        self.assertEqual(_dtor_names(nested), [])

    def test_last_read_inside_a_compound_that_exits_is_placed_after_it(self):
        # Measured: n(True, True) prints `3, 9` — the read inside the compound
        # destroys there, mid-compound at the last use; n(True, False) prints
        # `9` — the fall-through path destroys after the compound, before the
        # arm's return; n(False, False) prints `7, 3, 9` — the top-level last
        # use. The after-compound call runs only on paths that never read.
        src = _STRUCT + ("def f(c: Bool, x: Bool):\n    var d = D(3)\n"
                         "    if c:\n        if x:\n            print(d.a)\n"
                         "            return\n        return\n"
                         "    print(7)\n    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 4)])
        arm = body[1].then_body               # [IfStmt, dtor, return]
        self.assertEqual(_dtor_names(arm), ["d"])
        self.assertIsInstance(arm[0], F.IfStmt)    # the call is AFTER the compound
        nested = arm[0].then_body             # [print, dtor, return]
        self.assertEqual(_dtor_names(nested), ["d"])

    def test_two_nested_exit_arms_in_an_exiting_arm_are_each_placed(self):
        # Measured: p(True, True, _) prints `9` and p(True, False, True)
        # prints `9` — each nested arm that leaves without reading gets the
        # call at its start; p(True, False, False) prints `3, 9` — the arm's
        # read destroys after the read, before the arm's return.
        src = _STRUCT + ("def f(c: Bool, x: Bool, y: Bool):\n    var d = D(3)\n"
                         "    if c:\n        if x:\n            return\n"
                         "        if y:\n            return\n"
                         "        print(d.a)\n        return\n"
                         "    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 3)])
        arm = body[1].then_body               # [if x:, if y:, print, dtor, return]
        self.assertEqual(_dtor_names(arm), ["d"])
        self.assertEqual(_dtor_names(arm[0].then_body), ["d"])   # x arm start
        self.assertEqual(_dtor_names(arm[1].then_body), ["d"])   # y arm start

    def test_compound_read_that_falls_through_is_still_refused(self):
        # Measured: the real compiler destroys at the read, MID-compound —
        # `if x: print(d.a)` inside the arm prints 3 then 9 before the arm's
        # return — which this pass cannot place, so the arm's own exit keeps
        # the candidate refused even though a later top-level use exists.
        # (The refusal boundary of the placement above: the compound's arm has
        # no top-level exit, so a fall-through path reads.)
        src = _STRUCT + ("def f(c: Bool, x: Bool):\n    var d = D(3)\n"
                         "    if c:\n        if x:\n            print(d.a)\n"
                         "        return\n    print(7)\n    print(d.a)\n")
        _, refused, calls = _run(src, "f")
        self.assertEqual(refused, [("d", "D", DS.COMPOUND_LAST_USE)])
        self.assertEqual(calls, [])

    def test_unreachable_mention_after_a_top_level_return_is_ignored(self):
        # Measured (`tools/mojo run`, m10/m10c): an unreachable mention after a
        # return is not a live use — the real compiler destroys at the last LIVE
        # use. m10 (`return` then a dead `print(d.a)`) has no live use at all, so
        # the destructor runs right after the declaration; the unreachable tail is
        # left alone.
        src = _STRUCT + "def f():\n    var d = D(3)\n    return\n    print(d.a)\n"
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 1)])
        self.assertIsInstance(body[2], F.ReturnStmt)

    def test_unused_before_return_with_unreachable_mention_after(self):
        # Measured (m10b shape): the value is never used live, so it is destroyed
        # at the declaration — before the live code that follows, not at the
        # unreachable mention after the return.
        src = _STRUCT + ("def f():\n    var d = D(3)\n    print(1)\n"
                         "    return\n    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 1)])
        self.assertIsInstance(body[3], F.ReturnStmt)

    def test_live_use_before_return_ignores_unreachable_mention_after_it(self):
        # Measured (m10c): `3, 9` — the destructor runs after the last live use,
        # before the return; the unreachable mention after the return does not
        # extend the lifetime.
        src = _STRUCT + ("def f():\n    var d = D(3)\n    print(d.a)\n"
                         "    return\n    print(d.a)\n")
        body, refused, calls = _run(src, "f")
        self.assertEqual(refused, [])
        self.assertEqual(calls, [("d", 2)])
        self.assertIsInstance(body[3], F.ReturnStmt)

    def test_python_source_is_not_handled(self):
        src = _STRUCT + "def f():\n    var d = D(3)\n    print(d.a)\n"
        stmts = F.parsed_source(src)
        destructible = DS.destructible_structs(
            [s for s in stmts if isinstance(s, F.StructDef)])
        fn = _function(src, "f")
        before = len(fn.body)
        DS.insert_destructor_calls(fn.body, destructible, enabled=False)
        self.assertEqual(len(fn.body), before)


# ── Python (.py) sources: CPython's frame-end rule ────────────────────────────

class PythonSourceTests(unittest.TestCase):
    def _build_and_run_py(self, src, backend="arm64"):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as td:
            path = os.path.join(td, "prog.py")
            with open(path, "w") as f:
                f.write(src)
            out = os.path.join(td, "prog")
            cmd = [sys.executable, FIRE, "build", "--formal", "--no-prove",
                   f"--backend={backend}", "-o", out, path]
            p = subprocess.run(cmd, capture_output=True, text=True,
                               timeout=BUILD_TIMEOUT, cwd=HERE)
            if p.returncode != 0:
                return None, (p.stderr or p.stdout or "")
            r = subprocess.run([out], capture_output=True, text=True, timeout=60)
            return r.stdout, f"exit {r.returncode}"

    def test_python_simple_case_runs_destructor_at_frame_end(self):
        src = (
            "class D:\n"
            "    def __init__(self, a):\n"
            "        self.a = a\n"
            "    def __del__(self):\n"
            "        print('del')\n"
            "\n"
            "def main():\n"
            "    d = D(3)\n"
            "    print(d.a)\n"
        )
        got, note = self._build_and_run_py(src)
        self.assertIsNotNone(got, f"build refused: {note}")
        self.assertEqual(got, "3\ndel\n", note)

    def test_python_trailing_statement_runs_destructor_after_it(self):
        src = (
            "class D:\n"
            "    def __init__(self, a):\n"
            "        self.a = a\n"
            "    def __del__(self):\n"
            "        print('del')\n"
            "\n"
            "def main():\n"
            "    d = D(3)\n"
            "    print(d.a)\n"
            "    print(7)\n"
        )
        got, note = self._build_and_run_py(src)
        self.assertIsNotNone(got, f"build refused: {note}")
        self.assertEqual(got, "3\n7\ndel\n", note)


if __name__ == "__main__":
    unittest.main(verbosity=2)
