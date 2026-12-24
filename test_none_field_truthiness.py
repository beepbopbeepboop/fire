#!/usr/bin/env python3
"""Regression: `if obj.field:` is true while a word-typed field holds `None`.

A field assigned `None` and later a value whose type is unknown stays
`int64_t`, and `None` is stored as the shared box (a non-zero word). The
direct read in a condition compiled to `!= 0`, so the box read as truthy
(`if g.sol: print('BAD')` printed where CPython prints nothing, and
`bool(g.sol)` / `not g.sol` disagreed with CPython too). The bug:
None-in-a-word-field-reads-true (CODEGEN_none_in_word_field_reads_true,
fixed 2026-12-24 -- the doc is deleted with the fix).

The fix marks the field read in `emit_exprs._lme_struct_field` maybe-none
-- for fields that SOME store gives `None` to (the defining module's
stores, `emit_infra.field_may_hold_none`; marking every `int64_t` field
read is too wide) -- and the three truth-test consumers (`_ensure_bool_cond`
for `if`/`while`/`elif`/`assert`/comprehension filters, the `not` arm of
`_lower_UnaryOp`, and the `bool()` builtin) ask `mojo_truthy_word` of such
a word, which answers the None box, the refs bare 0 and every other kind
alike. The mark travels with a copy (`carry` moves FLAG_MAYBE_NONE), so
`x = obj.field` keeps it -- inside a function through the store's `_copy`,
and at module level through the globals store/read hop
(`_note_global_store_types` carries the fact onto the global's NAME, and
`_lower_IdentExpr`'s global-read arm copies the name's marks onto the
fresh read temp).

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_none_field_truthiness.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

CASES = {
    # The bug doc's repro verbatim (plus a trailing print so the comparison
    # is not vacuously empty): CPython prints nothing for the condition, the
    # compiled program printed 'BAD'. The trailing `box = [object(), 3];
    # g.sol = box[0]` store shapes the field's type the way the doc describes
    # (a later value of unproven kind); it is not read again here, so the
    # `object()` lowering gap (filed separately) does not enter the oracle.
    'doc_repro': """\
class G:
    def __init__(self):
        self.sol = None
g = G()
if g.sol: print('BAD')
box = [object(), 3]
g.sol = box[0]
print('done')
""",
    # The same field through `bool()` and `not`: both consumers of the
    # truth test delegate to `_ensure_bool_cond`, and both used to answer
    # off the box's address (`bool(g.sol)` True, `not g.sol` False).
    'bool_and_not': """\
class G:
    def __init__(self):
        self.sol = None
g = G()
print(bool(g.sol))
print(not g.sol)
""",
    # The mark must follow the read into a name: inside a method the binding
    # carries the word facts through the store's `_copy` (FLAG_MAYBE_NONE
    # travels with `carry`), so `x = self.sol` keeps the fact and `if x:`
    # asks the runtime.
    'method_local_copy': """\
class G:
    def __init__(self):
        self.sol = None
    def check(self):
        x = self.sol
        if x:
            print('BAD-x')
        else:
            print('ok-x')
        if self.sol:
            print('BAD-direct')
        else:
            print('ok-direct')
        y = self.sol
        z = y
        if z:
            print('BAD-z')
        else:
            print('ok-z')
g = G()
g.check()
""",
    # The module-level spelling: the store lands in the globals-struct field
    # and the read mints a FRESH temp, so the name carries the fact instead
    # (`_note_global_store_types` -> `_lower_IdentExpr`'s global-read arm).
    'module_global_copy': """\
class G:
    def __init__(self):
        self.sol = None
g = G()
x = g.sol
if x:
    print('BAD-global-x')
else:
    print('ok-global-x')
""",
    # Rebindings: the field takes every kind a word can hold. The mark is a
    # fact about the FIELD (some store gives None to it), not about one
    # value, so each read answers by the runtime's kind dispatch -- 0 and
    # '' falsy, 5 and 'x' truthy, None falsy again.
    'rebindings': """\
class G:
    def __init__(self):
        self.sol = None
g = G()
g.sol = 0
print(bool(g.sol))
g.sol = 5
print(bool(g.sol))
g.sol = ''
print(bool(g.sol))
g.sol = None
print(bool(g.sol))
g.sol = 'x'
print(bool(g.sol))
""",
    # A `=None`-defaulted parameter stored into the field (`self.sol = sol`):
    # the omitted argument pads the shared None box, so the field can hold
    # it whatever the field's other stores classify as.
    'param_default_none': """\
class A:
    def __init__(self, sol=None):
        self.sol = sol
a = A()
if a.sol: print('BAD')
print('done1')
b = A(5)
print(bool(b.sol))
""",
    # `or`/`and` over the field: the and/or operand's truth test already
    # asked `mojo_truthy_word` (the doc records these as right); pinned so
    # the marking change cannot regress them.
    'and_or': """\
class G:
    def __init__(self):
        self.sol = None
g = G()
print(g.sol or 'fallback')
print(g.sol and 'fallback')
""",
    # A `while` over the field: the loop condition is the same truth test.
    # Before the fix the None box held the loop open (the break fired at
    # n=4 and printed 4); CPython never enters.
    'while_loop': """\
class G:
    def __init__(self):
        self.sol = None
g = G()
n = 0
while g.sol:
    n += 1
    if n > 3:
        break
print(n)
""",
    # A MIXED field (a `None` literal store beside a scalar store in the
    # struct's own methods): already box-holding before this fix (its reads
    # are KIND_BOX, which `is_dyn` answers for), pinned so the new marking
    # cannot regress the representation.
    'mixed_field': """\
class M:
    def __init__(self):
        self.v = None
    def set5(self):
        self.v = 5
m = M()
print(bool(m.v))
m.set5()
print(bool(m.v))
print(m.v)
""",
    # A field NO store gives `None` to: unmarked, exactly as before -- the
    # mark is for the None-holding fields only, not every `int64_t` read.
    'never_none_field': """\
class C:
    def __init__(self):
        self.count = 0
    def bump(self):
        self.count = self.count + 1
c = C()
print(bool(c.count))
c.bump()
print(c.count)
if c.count:
    print('truthy')
""",
    # The refs convention beside the box one: a linked list whose `head`
    # takes `None` and Node instances. `bool(ll.head)` and `ll.head is
    # None` must answer off the word's own convention (the read carries
    # refs_none beside maybe_none, and the `is None` compare takes the
    # both-conventions union). The nested `ll.head.next is None` read is a
    # separate pre-existing gap (filed on its own) and is not exercised.
    'refs_head': """\
class Node:
    def __init__(self, v):
        self.v = v
        self.next = None
class List:
    def __init__(self):
        self.head = None
    def push(self, n):
        n.next = self.head
        self.head = n
ll = List()
print(bool(ll.head))
print(ll.head is None)
n = Node(1)
ll.push(n)
print(bool(ll.head))
print(ll.head is None)
print(bool(ll.head.next))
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