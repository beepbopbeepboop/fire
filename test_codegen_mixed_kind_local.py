#!/usr/bin/env python3
"""A local bound to a container/pointer value AND to a tagged generator word.

A Mojo name has one C type, so a name bound to a container (`buf = b"abc"`,
a `MojoBytes *`) in one place and to a yield of a mixed-kind generator
(a tagged word, the `int64_t` box) in another used to be refused:
"a name bound to a container or pointer value ... cannot also hold a value of
another C type; no representation holds both; refused".

The fix: such a name is a box-holding local (`mixed_box_name` ->
`tagged_mixed_name`), so its one slot is the tagged word, and the container
lives in that slot as its bare pointer word -- the same representation a
container beside a scalar already has (`mixed_value_locals`, `box_word_value`'s
container arm). Every read dispatches by kind at run time.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_codegen_mixed_kind_local.py
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_gimple_runner import compile_mojo_to_gimple_exe

# Per-subprocess wall bound. 30 s was measured timing out under gate load
# (the compiled exes run in milliseconds; at -j fan-out on a loaded machine
# process startup alone exceeded it) — the bound is a wedge detector, so it
# is sized for a starved machine, not a healthy one.
TIMEOUT_S = 120

CASES = {
    # The shape from the bug doc: bytes in one branch, a generator-tagged value
    # in the other, the name read after the loop as well.
    'bytes_branch_and_tagged_loop': """\
def g():
    yield 1
    yield "x"
    yield 3

def f(flag: Bool):
    if flag:
        buf = b"abc"
        print(len(buf))
        print(buf)
    else:
        for v in g():
            buf = v
            print(v)
        print(buf)

def main():
    f(True)
    f(False)
main()
""",
    # A list in place of the bytes: the same binding pair, one function.
    'list_and_tagged_loop_same_function': """\
def g():
    yield 1
    yield None
    yield 2

def main():
    x = [1, 2]
    print(len(x))
    for v in g():
        x = v
        print(x)
    print(x)
main()
""",
    # Straight-line store of the container after the tagged loop.
    'tagged_loop_then_container_store': """\
def g():
    yield 1
    yield "x"

def main():
    buf = 0
    for v in g():
        buf = v
    buf = b"zz"
    print(len(buf))
    print(buf)
main()
""",
    # The tagged word from a mixed-return CALL (not a generator) beside a
    # plain `None` binding: `compile_info_target`'s `target = None` then
    # `target = _target_of(...)` (a tuple or None), whose whole-closure
    # compile was refused ("also to a tagged generator word here") because
    # `tagged_mixed_name` did not count a `_ret_may_hold_mixed` call as a
    # tagged source. The name is box-holding; each arm renders by kind.
    'mixed_return_call_beside_none': """\
def pick(which: int):
    if which == 0:
        return ['nvidia', 'sm_80']
    if which == 1:
        return True
    return None

def f(which: int):
    target = None
    target = pick(which)
    if target is None:
        print('none')
        return
    print(target)

def main():
    f(0)
    f(1)
    f(2)
main()
""",
    # A name bound to `None` and to a tuple DESTRUCTURE of a call, then copied
    # into a container-declared name. `mixed_value_locals` used to skip the
    # destructure's target (only `a, b = c, d` was visited), so the name looked
    # None-only, was boxed, and the copy of the box into `arg` (a `MojoList *`)
    # was refused: "a name bound to a container or pointer value ... cannot
    # also hold a value of another C type". The destructure target is an
    # unproven binding, so the name stays an ordinary slot.
    'none_then_tuple_destructure_copied_to_container': """\
def split(v: list) -> tuple:
    return (v, 1)

def f(x: list, y: list):
    arg = x
    p = None
    p, k = split(y)
    arg = p
    print(len(arg))
    print(k)

def main():
    f([1, 2], [3])
main()
""",
    # A name bound ONLY to None, copied into a container-declared name. The
    # None-only name `p` is box-holding (its one binding is None, so
    # `mixed_value_locals` boxes it), and `arg = p` used to store that tagged
    # box into `arg` (a `MojoList *`), which was refused. `p` is None on every
    # path, so the copy is the NULL spelling a direct `arg = None` already is.
    # `arg` is rebound before any read, so only the rebound list is observable.
    'none_only_copy_into_container_name': """\
def f(x: list, y: list):
    arg = x
    p = None
    arg = p
    arg = [1] + y
    print(len(arg))

def main():
    f([1, 2], [3])
main()
""",
}


def _cpython_stdout(src: str, wd: str) -> str:
    p = os.path.join(wd, 'ref.py')
    with open(p, 'w') as f:
        f.write(src)
    r = subprocess.run([sys.executable, p], capture_output=True, text=True,
                       timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"the CPython reference program failed: {r.stderr}")
    return r.stdout


def _compiled_stdout(src: str) -> str:
    exe = compile_mojo_to_gimple_exe(src)
    r = subprocess.run([exe], capture_output=True, text=True, timeout=TIMEOUT_S)
    if r.returncode != 0:
        raise RuntimeError(f"the compiled program exited {r.returncode}: {r.stderr[:300]}")
    return r.stdout


def _probe_tagged_mixed_name() -> bool:
    """In-process pin for the predicate itself (the compiled cases above
    cannot force the whole-closure table disagreement that refused
    `compile_info_target`): a name bound to `None` and to a call to a
    `_ret_may_hold_mixed` function is a tagged-mixed (box-holding) name;
    bound ONLY to that call it is purely tagged (not mixed); with no mixed
    callee registered the early exit still answers False."""
    import fire_compiler as N
    from gimple_codegen import GimpleGen
    import mojo.backend_gimple.emit_infra as ginf

    def gen_for(body, mixed):
        gen = GimpleGen()
        gen._cur_func_body = body
        gen._cur_func_params = set()
        gen._local_bindings_cache = {}
        gen._ret_may_hold_mixed = set(mixed)
        gen._generator_api = {}
        return gen

    call = N.CallExpr(func=N.IdentExpr('_target_of'),
                      args=[N.IdentExpr('val')], kwargs=[])
    mixed_body = [
        N.AssignStmt(N.IdentExpr('target'), N.NoneLiteral()),
        N.AssignStmt(N.IdentExpr('target'), call),
    ]
    tagged_only_body = [N.AssignStmt(N.IdentExpr('target'), call)]
    ok = True
    got = ginf.tagged_mixed_name(gen_for(mixed_body, {'_target_of'}), 'target')
    print(f"{'PASS' if got else 'FAIL'}  probe: None beside a mixed-return call is tagged-mixed")
    ok = ok and got
    got = ginf.tagged_mixed_name(gen_for(tagged_only_body, {'_target_of'}), 'target')
    print(f"{'PASS' if not got else 'FAIL'}  probe: a purely tagged name is not tagged-mixed")
    ok = ok and not got
    got = ginf.tagged_mixed_name(gen_for(mixed_body, set()), 'target')
    print(f"{'PASS' if not got else 'FAIL'}  probe: no mixed callee registered stays unclaimed")
    ok = ok and not got
    return ok


def main() -> int:
    failed = 0
    if not _probe_tagged_mixed_name():
        failed += 1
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
