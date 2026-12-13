#!/usr/bin/env python3
"""Regression: a DIRECT `l.__reversed__()` call yields a working backward
iterator in link mode (`fire.py build`), for every element type; the
bracketed `_LinkedListIter[..., forward=False]` MENTION behind it binds
(unit assertions below). Constructing `_LinkedListIter[...](...)`
directly in user code still fails to link on a bogus grafted
`Pointer[LinkedList[Self.Element]]` instance (undefined
`___get_litref_as_mvalue`) -- a separate pre-existing gap, not this
test's subject.

Three defects, measured pre-fix on the single-TU C:

1. Materialization. The `forward=False` instantiation `__reversed__`'s
   return annotation names was never materialized (`forward_5_False`
   occurred 0 times): the substituted annotation carries forms the
   mention routes choked on -- a trailing comma
   (`_LinkedListIter[Int,origin_of(self),forward=False,]`, whose empty
   piece failed the concreteness gate in `elab_intu._mentions` and
   `emit_resolve._materialize_generic_struct_mentions`) and a bracket
   KWARG (`forward=False` bound POSITIONALLY in `bind_type_args` to
   `origin='forward=False'` with `forward` defaulted, because the
   flattened mention text loses the parser's `kw_names` split; and the
   `origin_of(self)`/`MutAnyOrigin` origin spellings deduced no `mut`
   prefix). Fixes: empty pieces dropped in both mention splitters and
   in `bind_type_args`; embedded `name=value` entries synthesized into
   the existing `kw_names` path in `bind_type_args` (mirroring the
   parser split); `_deduce_prefix_from_rest` learns `MutAnyOrigin`
   and normalizes an origin EXPRESSION (`origin_of(...)`, `x.origin`)
   to it -- only shapes that previously refused outright are rescued,
   `MutOrigin` binds as written.

2. Body. `__reversed__`'s `return {Pointer(to=self)}` lowered as a SET
   literal (a `MojoSet *` built by hashing `self`, returned cast to
   `int64_t`). Fix (`emit_stmts._lower_return_brace_struct`): a brace
   literal in return position whose declared return type is a
   registered struct pointer constructs that struct (positional
   `SetExpr` elements / `field=value` `DictExpr` pairs through
   `_lower_struct_constructor`, gated on a resolvable `__init__`
   overload). Genuine set/dict returns declare `MojoSet *`/`MojoDict
   *` and are never diverted.

3. Direct-iterator loop. `for x in l.__reversed__()` (and, pre-existing,
   `for x in l.__iter__()`) refused as unsupported: the iterator's own
   `__iter__` registers an `int64_t` return, and `_gen_for_struct_iter`'s
   bare-name branch took it, poisoning `iter_base`. Fix: the bare
   branch requires a struct-pointer return spelling; otherwise the
   receiver's own `__next__` drives the loop.

The CPython twin below mirrors the Mojo program shape-for-shape (a
list-backed class whose `__reversed__` returns a backward iterator);
compiled stdout must equal both the pinned text and the twin's.

FAILS before the fix (`__reversed__` returns a set cast to int64_t;
`it.__next__()` prints 0 via dynamic dispatch) and passes after it.
Run: `python3 test_linked_list_dunder_reversed.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList

def main():
    var l = LinkedList[Int](1, 2, 3)
    var it = l.__reversed__()
    print(it.__next__())
    print(it.__next__())
    for x in it:
        print(x)
    for x in l.__reversed__():
        print(x)
    var f = LinkedList[Float64](1.5, 2.5, 3.5)
    for x in f.__reversed__():
        print(x)
    var s = LinkedList[String]("a", "b", "c")
    for x in s.__reversed__():
        print(x)
    var b = LinkedList[Bool](True, False)
    for x in b.__reversed__():
        print(x)
    var u = LinkedList[UInt64](UInt64(42), UInt64(7))
    for x in u.__reversed__():
        print(x)
    var f32 = LinkedList[Float32](Float32(1.5), Float32(2.5))
    for x in f32.__reversed__():
        print(x)
    var e = LinkedList[Int]()
    for x in e.__reversed__():
        print(x)
    print(len(e))
    print(len(l))
    for x in l:
        print(x)
'''
EXPECTED = (
    '3\n2\n1\n'
    '3\n2\n1\n'
    '3.5\n2.5\n1.5\n'
    'c\nb\na\n'
    'False\nTrue\n'
    '7\n42\n'
    '2.5\n1.5\n'
    '0\n'
    '3\n'
    '1\n2\n3\n'
)


TWIN = '''\
class LL:
    def __init__(self, xs):
        self.xs = list(xs)
    def __len__(self):
        return len(self.xs)
    def __iter__(self):
        return iter(self.xs)
    def __reversed__(self):
        return reversed(self.xs)

def main():
    l = LL([1, 2, 3])
    it = l.__reversed__()
    print(next(it))
    print(next(it))
    for x in it:
        print(x)
    for x in l.__reversed__():
        print(x)
    f = LL([1.5, 2.5, 3.5])
    for x in f.__reversed__():
        print(x)
    s = LL(["a", "b", "c"])
    for x in s.__reversed__():
        print(x)
    b = LL([True, False])
    for x in b.__reversed__():
        print(x)
    u = LL([42, 7])
    for x in u.__reversed__():
        print(x)
    f32 = LL([1.5, 2.5])
    for x in f32.__reversed__():
        print(x)
    e = LL([])
    for x in e.__reversed__():
        print(x)
    print(len(e))
    print(len(l))
    for x in l:
        print(x)

main()
'''


def _build_and_run(driver, src_text, tag):
    td = tempfile.mkdtemp(prefix=f'll_drev_{tag}_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(src_text)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, src_text, output=out, run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  [{tag}] link-mode build failed:\n{str(e)[:2000]}')
            return None
        if rc != 0 or not os.path.exists(out):
            print(f'FAIL  [{tag}] compile_program rc={rc}, binary exists={os.path.exists(out)}')
            return None
        ran = run_captured([out])
        if ran.returncode != 0:
            print(f'FAIL  [{tag}] binary exit {ran.returncode}: {ran.stderr[:500]}')
            return None
        return ran.stdout
    finally:
        os.chdir(cwd)


def _check_binds() -> bool:
    """The bracketed-mention bindings defect 1 fixes, at the bind locus:
    the kwarg spelling, the origin-expression spelling, the erased-origin
    spelling, and the pre-existing `MutOrigin` spelling (untouched)."""
    import elaborate
    try:
        from module_loader import STDLIB_PATH
        _p = os.path.join(STDLIB_PATH, 'std', 'collections', 'linked_list.mojo')
        src = open(_p).read() if os.path.exists(_p) else None
    except Exception:
        src = None
    if src is None:
        print('SKIP  bind checks: stdlib linked_list.mojo not found')
        return True
    tmpl = elaborate.extract_struct_source(src, '_LinkedListIter')
    want = {'mut': 'True', 'ElementType': 'Int',
            'origin': 'MutAnyOrigin', 'forward': 'False'}
    cases = [
        (['Int', 'origin_of(self)', 'forward=False'], None),
        (['Int', 'MutAnyOrigin', 'forward=False'], None),
        (['Int', 'origin_of(self)', 'False'], [None, None, 'forward']),
        (['Int', 'origin_of(self)', 'forward=False', ''], None),
    ]
    ok = True
    for args, kw in cases:
        got = elaborate.bind_type_args(tmpl, args, kw_names=kw)
        if got != want:
            print(f'FAIL  bind {args} kw={kw} -> {got}, want {want}')
            ok = False
    got = elaborate.bind_type_args(
        tmpl, ['Int', 'MutOrigin', 'False'], kw_names=[None, None, 'forward'])
    if got != {'mut': 'True', 'ElementType': 'Int',
               'origin': 'MutOrigin', 'forward': 'False'}:
        print(f'FAIL  bind MutOrigin spelling -> {got}')
        ok = False
    return ok


def main() -> int:
    import driver

    if not _check_binds():
        return 1

    twin = run_captured([sys.executable, '-c', TWIN])
    if twin.returncode != 0 or twin.stdout != EXPECTED:
        print(f'FAIL  CPython twin rc={twin.returncode} stdout={twin.stdout!r} '
              f'stderr={twin.stderr[:500]!r}, want {EXPECTED!r}')
        return 1

    got = _build_and_run(driver, SOURCE, 'direct')
    if got is None:
        return 1
    if got != EXPECTED:
        print(f'FAIL  [direct] stdout {got!r}, want {EXPECTED!r}')
        return 1

    print('PASS  direct __reversed__() iterates backward for all element types')
    return 0


if __name__ == '__main__':
    sys.exit(main())
