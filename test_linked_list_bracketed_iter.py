#!/usr/bin/env python3
"""Regression: BRACKETED construction of `_LinkedListIter[...]` in user
code links and steps backward in link mode (`fire.py build`), for an
`Int` list, a `String` (struct) element list, a local-struct element
list, and an `Optional[Int]` element list.

Pre-fix (measured): the graft walked `_LinkedListIter`'s sites and
enqueued the `__init__` parameter mention
`Pointer[LinkedList[Self.Element], MutAnyOrigin]` -- the plain
`comptime Element = Int` alias evaluation leaves `Self.Element`
standing, `_is_concrete` passes it (it only inspects the head before
`[`), and `Pointer` is imported by the user program, so a bogus
`Pointer[LinkedList[Self.Element]]` instance (1304 mangled mentions)
was grafted; its bodies reference undefined `___get_litref_as_mvalue`
helpers and the link died. The direct-`__reversed__()` program never
hit it (no explicit `Pointer` import in the main module, so the gate
stayed closed).

Fix (`elab_intu._collect_inner` enqueue gate): skip NEVER-materialized
bases (`Pointer`/`Optional`/... -- the sibling route in
`emit_resolve` already declines them) and any argument still carrying
a residual `Self.` mention (unresolvable at this locus; alias pairing
enqueues its own resolved keys and the annotation resolvers read
`Self.<alias>` through `comptime_aliases`). Decline = do not enqueue;
the mention keeps its existing erased/resolver path, exactly as in
the direct-`__reversed__` program that already worked.

Struct elements (`String`, a local struct `Ctr` defined in the
program, `Optional[Int]`) are covered below: `_erased_pointee_struct`
now accepts a concrete struct type argument (capitalized head), not
only `_TYPE_MAP` scalars -- the scalar-only gate left
`LinkedList[Ctr]`'s `_head`/`_tail` erased to `int64_t *`, so
`current.unsafe_value()` in `index()` composed the undefined extern
`_int64_t_unsafe_value` at link (measured identical at the round-2
baseline and on current master with the round-1..3 commits). Still
NOT covered, measured pre-existing: `CopyCounter` elements -- link
mode cannot locate `std.datatypes` at all, and single-TU its bare
inferred construction `CopyCounter(10)` lowers to an undefined bare
extern (no `CopyCounter_1_T_3_Int` instance is materialized).

The CPython twin mirrors the shapes (a list-backed class; bracketed
construction simulated by constructing its reversed iterator
directly); compiled stdout must equal both the pinned text and the
twin's.

Gate history: the registry job `linked-list-bracketed-iter` went red at
288caa85c6 together with nine other link-mode linked-list jobs, because
46f5d4e359's stdlib dylib unit list named CUDA/ncurses/zlib runtime units,
so every link-mode binary died at a missing cuda.h; 304d2788b/6a7703f4a
fixed that. The job was disabled while red and is re-enabled now: this
test passes on the current tree (exit 0, peak 1.1 GB under memslot --gb 8).

FAILS before the fix (link: undefined `___get_litref_as_mvalue`) and
passes after it. Run: `python3 test_linked_list_bracketed_iter.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList
from std.collections.linked_list import _LinkedListIter
from std.memory import Pointer

struct Ctr(ImplicitlyCopyable, Movable, Deinitable, Writable):
    var value: Int

    def __init__(out self, v: Int):
        self.value = v

    def write_to(self, mut writer: Some[Writer]):
        writer.write(self.value)

def main():
    var l = LinkedList[Int](1, 2, 3)
    var it = _LinkedListIter[Int, MutAnyOrigin, forward=False](Pointer(to=l))
    print(it.__next__())
    for x in it:
        print(x)
    var it2 = _LinkedListIter[True, Int, MutAnyOrigin, False](Pointer(to=l))
    for x in it2:
        print(x)
    var itf = _LinkedListIter[Int, MutAnyOrigin](Pointer(to=l))
    print(itf.__next__())
    var s = LinkedList[String]("a", "b", "c")
    var sit = _LinkedListIter[String, MutAnyOrigin, forward=False](
        Pointer(to=s)
    )
    print(sit.__next__())
    for x in sit:
        print(x)
    var c = LinkedList[Ctr](Ctr(10), Ctr(20))
    var cit = _LinkedListIter[Ctr, MutAnyOrigin, forward=False](
        Pointer(to=c)
    )
    print(cit.__next__().value)
    for x in cit:
        print(x.value)
    var o = LinkedList[Optional[Int]](Optional(10), Optional(20))
    var oit = _LinkedListIter[Optional[Int], MutAnyOrigin, forward=False](
        Pointer(to=o)
    )
    print(oit.__next__().value())
    for x in oit:
        print(x.value())
'''
EXPECTED = (
    '3\n2\n1\n'
    '3\n2\n1\n'
    '1\n'
    'c\nb\na\n'
    '20\n10\n'
    '20\n10\n'
)

TWIN = '''\
class LL:
    def __init__(self, xs):
        self.xs = list(xs)
    def __iter__(self):
        return iter(self.xs)
    def __reversed__(self):
        return reversed(self.xs)

class Ctr:
    def __init__(self, v):
        self.value = v

def main():
    l = LL([1, 2, 3])
    it = reversed(l.xs)
    print(next(it))
    for x in it:
        print(x)
    for x in reversed(l.xs):
        print(x)
    print(next(iter(l.xs)))
    s = LL(["a", "b", "c"])
    sit = reversed(s.xs)
    print(next(sit))
    for x in sit:
        print(x)
    c = LL([Ctr(10), Ctr(20)])
    cit = reversed(c.xs)
    print(next(cit).value)
    for x in cit:
        print(x.value)
    o = LL([10, 20])
    oit = reversed(o.xs)
    print(next(oit))
    for x in oit:
        print(x)

main()
'''


def main() -> int:
    import driver

    twin = run_captured([sys.executable, '-c', TWIN])
    if twin.returncode != 0 or twin.stdout != EXPECTED:
        print(f'FAIL  CPython twin rc={twin.returncode} stdout={twin.stdout!r} '
              f'stderr={twin.stderr[:500]!r}, want {EXPECTED!r}')
        return 1

    td = tempfile.mkdtemp(prefix='ll_bracket_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(SOURCE)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, SOURCE, output=out, run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  link-mode build failed:\n{str(e)[:2000]}')
            return 1
        if rc != 0 or not os.path.exists(out):
            print(f'FAIL  compile_program rc={rc}, binary exists={os.path.exists(out)}')
            return 1
        ran = run_captured([out])
        if ran.returncode != 0:
            print(f'FAIL  binary exit {ran.returncode}: {ran.stderr[:500]}')
            return 1
        if ran.stdout != EXPECTED:
            print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED!r}')
            return 1
    finally:
        os.chdir(cwd)

    print('PASS  bracketed _LinkedListIter[...] construction steps backward (Int + String struct element)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
