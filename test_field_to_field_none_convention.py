#!/usr/bin/env python3
"""Regression: a field-to-field store transfers the None convention mismatched.

`x.f = y.g` copies the word verbatim. When the two fields spell `None`
differently -- `g`'s None is the bare 0 (a refs field, stage 5c rule 1) and
`f`'s None is the shared box (a word field with None evidence) -- the stored
word is "None" under the source's convention and the integer 0 under the
destination's, so every later reader of `f` misreads it: `ll.head.next is
None` printed False and `print(ll.head.next)` printed 0 where CPython says
True/None. The mirror mismatch (source box / destination bare 0) broke the
same way: a refs destination field with no None store of its own reads by
word compare only, and the None box stored into it answered "not None".
The bug: field-to-field store mixes None conventions
(CODEGEN_field_to_field_store_mixes_none_conventions, fixed 2026-12-24 --
the doc is deleted with the fix).

The fix converts at the store, where the convention mismatch is decided:
`emit_infra.field_store_none_conversion` asks BOTH fields' per-field facts
the read side already uses (`field_value_class`: 'refs' -> the bare 0;
`field_may_hold_none`: a store gives None to the field, so a word field's
None is the box), and only where the two conventions are PROVEN to differ
and both structs are defined in this module (`field_value_class` answers
'unknown' for an imported struct -- silence, not evidence). The source's
bare 0 becomes the box in the destination (`mojo_box_none_if_null`), and
the mirror turns a None box back into the bare 0 (`mojo_none_box_to_null`).
Fields that keep one convention end to end -- the classes/12 refs-none
family's refs-into-refs stores -- answer '' and keep the verbatim copy.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_field_to_field_none_convention.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

CASES = {
    # The bug doc's repro verbatim (plus a trailing print so the comparison
    # is not vacuously empty): `Node.next`'s only store is `= None`, so it
    # is a word field whose None is the shared box; `List.head` takes None
    # AND Node instances, so it is a refs field whose None is the bare 0.
    # `n.next = self.head` copied the bare 0 into the box field, and the
    # read side then answered correctly for the wrong word: `is None`
    # False, print 0 (measured 2026-12-24, reference-compiled vs CPython).
    'doc_repro': """\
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
n = Node(1)
ll.push(n)
print(ll.head.next is None)
print(ll.head.v)
print(ll.head.next)
print(bool(ll.head.next))
""",
    # The mirror: the source field's None is the box (a None-only store),
    # the destination is a refs field with NO None store of its own -- so
    # its read is a word compare with no both-conventions union -- and the
    # store is cross-receiver (`d.item`, a parameter), which the defining
    # module's store census cannot see to re-class the field. The None box
    # stored verbatim answered "not None" (measured: False vs CPython's
    # True); the store now turns the box back into the bare 0.
    'mirror_no_evidence_dst': """\
class Src:
    def __init__(self):
        self.val = None
class Dst:
    def __init__(self, item):
        self.item = item
class Holder:
    def move(self, d, s):
        d.item = s.val
h = Holder()
s = Src()
d = Dst(s)
h.move(d, s)
print(d.item is None)
print(d.item)
""",
    # The forward direction into a MIXED destination (a None literal store
    # beside a scalar store): its reads dispatch on the box's kind, so the
    # refs source's bare 0 must become the box at the store -- stored
    # verbatim it answered "not None" (a bare int 0 is not None under the
    # box convention) while CPython says None.
    'mixed_dest_forward': """\
class Node:
    def __init__(self, v):
        self.v = v
class M:
    def __init__(self):
        self.v = None
    def set5(self):
        self.v = 5
class R:
    def __init__(self, x):
        self.r = x
    def empty(self):
        self.r = None
m = M()
r = R(Node(1))
r.empty()
m.v = r.r
print(m.v is None)
m.set5()
print(m.v)
print(m.v is None)
""",
    # Same-convention pin: a refs field stored into ANOTHER refs field
    # keeps the verbatim copy -- the bare 0 IS None on both sides, and a
    # conversion here would store a box the destination's word-compare
    # readers cannot read (the classes/12 refs-none family's shape).
    'refs_to_refs_no_conversion': """\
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
    def adopt(self, other):
        self.head = other.head
ll = List()
ll.push(Node(1))
ll2 = List()
ll2.adopt(ll)
print(ll2.head is None)
print(ll2.head.v)
print(ll.head.next is None)
print(ll2.head.next is None)
""",
    # Same-convention pin, other side: two box-convention fields (None-only
    # stores on both) keep the box verbatim -- the destination's kind-dispatch
    # reads answer it as None either way, and a conversion would be a word
    # the destination's readers never asked for.
    'box_to_box_no_conversion': """\
class Src:
    def __init__(self):
        self.val = None
class Dst:
    def __init__(self):
        self.item = None
    def set_val(self, s):
        self.item = s.val
d = Dst()
s = Src()
d.set_val(s)
print(d.item is None)
print(d.item)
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