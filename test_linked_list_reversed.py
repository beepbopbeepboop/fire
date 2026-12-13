#!/usr/bin/env python3
"""Regression: `for x in reversed(linked_list)` iterates BACKWARD.

Three defects stacked (all link mode, all element types):

1. No dispatch: `_lower_builtin_reversed` fell through unchanged for
   struct arguments, so the consuming `for` drove `__iter__` and a
   reversed loop silently printed FORWARD (`1 2 3` / `a b c`).
2. No instantiation: `LinkedList.__reversed__`'s return annotation
   (`_LinkedListIter[..., forward=False,]`) is a DIRECT generic mention,
   not a `Self.<alias>`; elaboration never enqueued it (and its trailing
   comma + `forward=False` kwarg spelling defeated the by-position
   binder), so no `forward=False` iterator existed in the TU and the
   signature's `ret_type` erased to `int64_t`. `elab_intu` now evaluates
   direct annotation mentions (`_eval_direct_annotation_mentions`).
3. Brace-init: `__reversed__`'s body is `return {Pointer(to=self)}` —
   Mojo's elided-ctor brace literal for its declared struct return —
   which lowered as a SET literal (`mojo_set_new` in every
   `___reversed__` body). Return-position brace-init now lowers as the
   constructor call it denotes (`emit_stmts._gen_stmt_ReturnStmt`).

Fourth, found once the first three landed: driving the returned
iterator through `_LinkedListIter.__iter__` (`return self.copy()`)
crashed — `copy()` deep-copies pointer fields with no NULL guard and
walked `curr._prev` past the head. A loop over a self-iterator now
drives the receiver directly (`emit_loops._gen_for_struct_iter`).

FAILS before the fix (forward output) and passes after it. The
re-iteration-of-one-iterator-variable divergence the drive-self change
introduces (exhausted instead of copy-restart) is documented there and
deliberately not pinned here.

Run: `python3 test_linked_list_reversed.py`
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
    var i = LinkedList[Int](1, 2, 3)
    for x in i:
        print(x)
    print("rev")
    for x in reversed(i):
        print(x)
    var total = 0
    for x in reversed(i):
        total += x
    print(total)
    var it = reversed(i)
    for x in it:
        print(x)
    var e = LinkedList[Int]()
    for x in reversed(e):
        print("never")
    print("empty-ok")
    var f = LinkedList[Float64](1.5, 2.5)
    for x in reversed(f):
        print(x)
    var s = LinkedList[String]("x", "y")
    for x in reversed(s):
        print(x)
    print(len(i))
'''
EXPECTED_STDOUT = (
    '1\n2\n3\n'
    'rev\n'
    '3\n2\n1\n'
    '6\n'
    '3\n2\n1\n'
    'empty-ok\n'
    '2.5\n1.5\n'
    'y\nx\n'
    '3\n')


def build_and_run(src_text: str, tag: str):
    import driver

    td = tempfile.mkdtemp(prefix=f'll_rev_{tag}_')
    src_path = os.path.join(td, 'prog.mojo')
    with open(src_path, 'w') as f:
        f.write(src_text)
    out = os.path.join(td, 'prog')
    cwd = os.getcwd()
    os.chdir(td)
    try:
        try:
            rc = driver.compile_program(src_path, src_text, output=out,
                                        run=False)
        except driver.BuildFailed as e:
            print(f'FAIL  [{tag}] link-mode build failed:\n{str(e)[:2000]}')
            return None
        if rc != 0 or not os.path.exists(out):
            print(f'FAIL  [{tag}] compile_program rc={rc}, '
                  f'binary exists={os.path.exists(out)}')
            return None
        return run_captured([out])
    finally:
        os.chdir(cwd)


def main() -> int:
    ran = build_and_run(SOURCE, 'std')
    if ran is None:
        return 1
    if 'unavailable in compiled mode' in ran.stdout \
            or 'unavailable in compiled mode' in ran.stderr:
        print(f'FAIL  stub text leaked: stdout={ran.stdout!r} '
              f'stderr={ran.stderr!r}')
        return 1
    if ran.returncode != 0 or ran.stderr != '':
        print(f'FAIL  rc={ran.returncode} stderr={ran.stderr!r}, '
              f'stdout={ran.stdout!r}')
        return 1
    if ran.stdout != EXPECTED_STDOUT:
        print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED_STDOUT!r}')
        return 1

    print('PASS  reversed(LinkedList) iterates backward for Int/Float64/'
          'String, empty is silent, forward intact')
    return 0


if __name__ == '__main__':
    sys.exit(main())
