#!/usr/bin/env python3
"""Regression: BRACKETED construction of `_LinkedListIter[...]` in user
code links and steps backward in link mode (`fire.py build`), for an
`Int` list and a `String` (struct) element list.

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

NOT covered, measured pre-existing at baseline (identical failure with
and without this fix): a NON-erased struct element (`CopyCounter`,
a local struct, `Optional[Int]`) in `LinkedList[T]` does not link in
either mode -- its instance TU's `_mojo_index` references undefined
`_int64_t_unsafe_value` (and single-TU a bare `_CopyCounter` alloc);
the instance-TU dependency family the prelude lane owns. `String` is
the struct element that links today.

The CPython twin mirrors the shapes (a list-backed class; bracketed
construction simulated by constructing its reversed iterator
directly); compiled stdout must equal both the pinned text and the
twin's.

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
'''
EXPECTED = (
    '3\n2\n1\n'
    '3\n2\n1\n'
    '1\n'
    'c\nb\na\n'
)

TWIN = '''\
class LL:
    def __init__(self, xs):
        self.xs = list(xs)
    def __iter__(self):
        return iter(self.xs)
    def __reversed__(self):
        return reversed(self.xs)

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
