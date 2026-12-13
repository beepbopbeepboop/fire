#!/usr/bin/env python3
"""Regression: indexed LinkedList access produces NO stub noise, and an
out-of-bounds index actually traps.

`LinkedList._get_node_ptr` and `insert` call stdlib `check_bounds` -- a
generic `@inline(.always)` helper whose body is one
`debug_assert[assert_mode=_AssertMode[cpu_default]]`. Neither the generic
instantiation nor the comptime-conditional mode is elaborated into an
importing instance TU (the `links_out` gap behind the prelude-sort bug,
fixed upstream in 7b096d2b7 and its doc deleted), so every indexed access
(`pop(i)`, `maybe_pop(i)`, `insert`, `__getitem__`) bound to the weak stub
that printed `check_bounds: unavailable in compiled mode` (stdout, no
newline, glued to the next output) and checked NOTHING -- a valid index
and a wild one behaved identically. The check is now emitted at the call
site (`emit_calls._lower_check_bounds_call`, plus its statement-level twin
in `_gen_stmt_ExprStmt`): the source's own unsigned compare
`UInt(idx) < UInt(size)`, trap on failure. `check_bounds[cpu_default=False]`
sites (List/Span internals) evaluate their arguments and emit nothing.

Program 1 exercises, in link mode: `maybe_pop(1)`, `pop(0)`, `insert`,
`pop()`, `pop(1)`, a direct `check_bounds(1, 3)` call from user code, and
finally `pop(5)` on a 1-element list, which must TRAP with the bounds
message on stderr and no stub text anywhere. Program 2 pins the guard: a
program's OWN top-level `def check_bounds` is never hijacked.

FAILS before the fix (stub text on stdout, `pop(5)` silently returning
via the "Invalid index" raise instead of trapping) and passes after it.

Run: `python3 test_linked_list_check_bounds.py`
"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import run_captured

SOURCE = '''\
from std.collections import LinkedList, check_bounds

def main():
    var i = LinkedList[Int](10, 20, 30)
    print(i.maybe_pop(1))
    print(i.pop(0))
    print(len(i))
    var s = LinkedList[String]("a", "b", "c")
    s.insert(1, "x")
    print(s.pop())
    print(s.pop(1))
    print(len(s))
    check_bounds(1, 3)
    print("bounds ok")
    print(i.pop(5))
'''
EXPECTED_STDOUT = '20\n10\n1\nc\nx\n2\nbounds ok\n'
EXPECTED_STDERR = 'Assert Error: index 5 is out of bounds, valid range is 0 to 0\n'

SHADOW_SOURCE = '''\
def check_bounds(idx: Int, size: Int):
    print("mine", idx, size)

def main():
    check_bounds(7, 9)
    print("done")
'''
SHADOW_EXPECTED = 'mine 7 9\ndone\n'


def build_and_run(src_text: str, tag: str):
    import driver

    td = tempfile.mkdtemp(prefix=f'll_cb_{tag}_')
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
    if ran.stdout != EXPECTED_STDOUT:
        print(f'FAIL  stdout {ran.stdout!r}, want {EXPECTED_STDOUT!r}')
        return 1
    if ran.returncode == 0:
        print('FAIL  pop(5) on a 1-element list did not trap')
        return 1
    if ran.stderr != EXPECTED_STDERR:
        print(f'FAIL  stderr {ran.stderr!r}, want {EXPECTED_STDERR!r}')
        return 1

    shadow = build_and_run(SHADOW_SOURCE, 'shadow')
    if shadow is None:
        return 1
    if shadow.returncode != 0 or shadow.stdout != SHADOW_EXPECTED \
            or shadow.stderr != '':
        print(f'FAIL  user-defined check_bounds hijacked: rc='
              f'{shadow.returncode} stdout={shadow.stdout!r} '
              f'stderr={shadow.stderr!r}, want rc=0 '
              f'stdout={SHADOW_EXPECTED!r}')
        return 1

    print('PASS  indexed access is silent, out-of-bounds traps, '
          'user check_bounds untouched')
    return 0


if __name__ == '__main__':
    sys.exit(main())
