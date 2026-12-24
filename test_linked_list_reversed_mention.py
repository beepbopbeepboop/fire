#!/usr/bin/env python3
"""Regression (part 2): `LinkedList.__reversed__`'s direct return
annotation mention `_LinkedListIter[Int, origin_of(self), forward=False,]`
is materialized as the backward (`forward=False`) iterator instantiation.

Two checks, both fast:
  1. `elaborate.bind_type_args` binds the trailing-comma and bracket-kwarg
     spellings of the mention with `forward='False'` (and still binds the
     positional/kw_names and legacy `MutOrigin` spellings).
  2. The linked client C produced by `driver.compile_linked` defines the
     `forward=False` `_LinkedListIter` instantiation (pre-fix:
     `forward_5_False` occurred 0 times in the TU).

Run: `python3 test_linked_list_reversed_mention.py`
"""
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

SOURCE = '''\
from std.collections import LinkedList

def main():
    var i = LinkedList[Int](1, 2, 3)
    var it = reversed(i)
    print(it.__next__())
'''


def _check_binds() -> bool:
    import elaborate
    try:
        from module_loader import STDLIB_PATH
        p = os.path.join(STDLIB_PATH, 'std', 'collections', 'linked_list.mojo')
        src = open(p).read() if os.path.exists(p) else None
    except Exception:
        src = None
    if src is None:
        print('FAIL  stdlib linked_list.mojo not found for bind checks')
        return False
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
    return ok


def _check_materialized() -> bool:
    import driver
    c_code, _dylibs, _objects, _cpp, _needs = driver.compile_linked(
        SOURCE, filename='prog.mojo', auto_gpu=False, gpu_target='metal')
    if not re.search(r'_LinkedListIter\w*_forward_\d+_False\w*___next__\b',
                     c_code):
        print('FAIL  no materialized forward=False _LinkedListIter in the TU')
        return False
    return True


def main() -> int:
    if not _check_binds():
        return 1
    if not _check_materialized():
        return 1
    print('PASS  direct forward=False _LinkedListIter mention binds and '
          'materializes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
