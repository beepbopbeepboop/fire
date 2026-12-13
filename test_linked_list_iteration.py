#!/usr/bin/env python3
"""Regression: link mode (`fire.py build`) iterates `LinkedList[T]` with
`for x in l` for every element type, yielding the right values.

Three defects, all in the compiled path's iterator handling and all
pre-existing on the clean tree:

1. Routing. The for-loop dispatch gate (`emit_loops._gen_for_struct_iter`)
   keyed on the BARE `__iter__` name being in `func_return_types`. For a
   generic container the bare alias is absent (only the overload-suffixed
   symbols exist, e.g. `LinkedList_...___iter___0120be` for the var/owned
   overload and `..._2` for the ref one), so the loop fell to the
   `mojo_unsupported_iter` stub and the body never ran. Fix: the gate also
   accepts the signature table (`_struct_method_signatures`), and the
   else-branch resolves the overloaded `__iter__` to the REF overload
   (`self_owned=False`), whose iterator is `_LinkedListIter` (a borrowed
   `curr` walk), not the owned one.

2. Return-position ctor. `LinkedList.__iter__`'s body returns
   `_LinkedListIter(self)` -- the generic BASE name -- and the ctor gate
   (`emit_calls._lower_call`) resolves only materialized names in
   `struct_field_types`, so the call fell through to the weak
   "unavailable in compiled mode" stub, which returned NULL, and
   `__next__` segfaulted on `self->curr`. Fix: resolve the called name
   against the enclosing function's own signature-table `ret_type` (the
   bare `func_return_types` alias points at the WRONG overload), trusting
   only a candidate whose composed symbol round-trips to the current
   function.

3. `Self.Element` return erasure. `_LinkedListIter[T].__next__` is
   annotated `-> Self.Element`; elaboration substitutes type PARAMETERS
   but not comptime MEMBER aliases, so the annotation reached the
   resolvers literally and every one of them (`_resolve_type`,
   `_mojo_type`, and the definition-side `gen._resolve_type` in
   `_gen_struct_method`) erased it to `int64_t`. Declaration, definition
   and caller all agreed on the wrong word, so it linked -- and a
   Float64 list iterated as `1`, `2` for `1.5`, `2.5` (Int/String/Bool
   elements masked it: word-preserving casts). Fix: resolve
   `Self.<alias>` (and `<own name>.<alias>`) through the struct's
   `comptime_aliases` at the three registration/emission sites
   (`module_gen` Pass-2b-bis and `_gmp_register_method_sigs`,
   `emit_funcs._gen_struct_method`, and `elaborate._struct_layout_anns`
   for the object route).

FAILS before the fix (loop body never runs for any element type; with
routing alone, a String list segfaults in `__next__` and a Float64 list
prints truncated integers) and passes after it.

Run: `python3 test_linked_list_iteration.py`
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
    var s = LinkedList[String]("a", "b", "c")
    for x in s:
        print(x)
    var f = LinkedList[Float64](1.5, 2.5)
    for x in f:
        print(x)
    var b = LinkedList[Bool](True, False)
    for x in b:
        print(x)
    var u = LinkedList[UInt64](UInt64(42), UInt64(7))
    for x in u:
        print(x)
    var e = LinkedList[Int]()
    for x in e:
        print(x)
    print(len(e))
    var l = LinkedList[Int](1, 2, 3, 4)
    var total = 0
    for x in l:
        total += x
    print(total)
    for x in l:
        if x == 2:
            continue
        if x == 4:
            break
        print(x)
    for x in l:
        print(x)
'''
EXPECTED = (
    'a\nb\nc\n'
    '1.5\n2.5\n'
    'True\nFalse\n'
    '42\n7\n'
    '0\n'
    '10\n'
    '1\n3\n'
    '1\n2\n3\n4\n'
)


def main() -> int:
    import driver

    td = tempfile.mkdtemp(prefix='ll_iter_')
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

    print('PASS  link-mode LinkedList iteration yields correct values for all element types')
    return 0


if __name__ == '__main__':
    sys.exit(main())
