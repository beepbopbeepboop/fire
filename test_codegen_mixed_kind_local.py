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
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured, wall_run_lines
from test_gimple_runner import compile_mojo_to_gimple_exe

# Every child run below (the CPython reference and each compiled exe) goes
# through `exec_budget.run_captured`, bounded by CPU time, never a wall
# `timeout=`. A wall budget reads a loaded machine as a program bug: this
# file's compiled exes execute in ~8 ms of CPU, yet one was reported
# `timed out after 120 seconds` in the full gate at d688f4bd33 while the
# job passed alone — the same measured failure class `exec_budget.py`
# documents for `runner` (2026-12-09). The CPU bound is the wedge
# detector (a spinning exe is killed at its CPU budget and reported as
# FAIL); the wall clock survives only as `run_captured`'s backstop for a
# child that consumes no CPU at all. Raising the wall number (30 s, then
# 120 s) only moved the starvation threshold; it did not remove it.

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
    # The Lib/http/client.py `_send_output` shape (the stdlib-closure umbrella,
    # CODEGEN_python_stdlib_closure_compilation): `chunks` bound to a
    # generator-method call, to `iter(message_body)` and to `(message_body,)`
    # in one function whose `message_body=None` parameter reads are seeded
    # bind-tagged by `_reset_func`, so `iter()`'s identity lowering carried a
    # tagged word into the `MojoList *` the tuple binding declared — refused
    # ("also to a tagged generator word here"). `tagged_mixed_name` now counts
    # the copy/`iter()` of a default-None parameter as a tagged binding, so
    # the name is box-holding and every arm reads back by kind.
    'http_send_output_chunks_shape': """\
class C:
    def _read(self, r):
        d = r.read(3)
        if d:
            yield d
    def send(self, mb=None):
        if hasattr(mb, 'read'):
            chunks = self._read(mb)
        else:
            try:
                chunks = iter(mb)
            except TypeError:
                chunks = (mb,)
        for c in chunks:
            print(c)
def main():
    c = C()
    c.send(b'xy')
    c.send([b'a', b'bc'])
main()
""",
    # A bare copy of a default-None parameter beside a tuple binding: the same
    # seeded bind-tagged read, without the `iter()` in between.
    'none_default_param_copy_beside_tuple': """\
def f(x, mb=None):
    if x:
        chunks = mb
    else:
        chunks = (mb,)
    for c in chunks:
        print(c)
def main():
    f(True, [b'a', b'bc'])
    f(False, b'xy')
main()
""",
    # The Lib/multiprocessing/shared_memory.py `encoded_value` shape: a
    # ternary whose arms need the word (`_ternary_arms_need_word`: a text arm
    # beside a numeric/word arm) bound beside a bytes declaration. The lowering
    # marks that result bind-tagged; `tagged_mixed_name` asks the SAME
    # predicate (moved to emit_infra so the two readers cannot drift), so the
    # name is box-holding instead of refused.
    'ternary_encode_beside_bytes_binding': """\
def f(value):
    if isinstance(value, (str, bytes)):
        encoded = value
        encoded = value.encode() if isinstance(value, str) else value
    else:
        encoded = b'z'
    print(encoded)
def main():
    f('abc')
    f(b'de')
main()
""",
    # The Lib/tarfile.py _Stream._read shape (stdlib closure, part14):
    # `t` starts as a list of byte chunks and is rebound to the joined
    # bytes; slicing it after the rebind reads back bytes. The join's
    # result type was unanswerable (int64_t fallback) so the name never
    # entered mixed_container_locals and the store refused
    # MojoBytes * -> MojoList *.
    'list_rebound_to_bytes_join_then_sliced': """\
def f(buf):
    t = [buf]
    t.append(buf)
    t = b"".join(t)
    return t[:2]
def main():
    print(f(b"ab"))
main()
""",
    # Container defaults pad with their real shared cell, not a typed
    # zero: a tuple default on a free function and list/tuple defaults on
    # methods arrived as None (tuple defaults were never registered for a
    # cell; method defaults were never registered at all). The
    # Lib/email/message.py get_body shape (`prefs=('related', ...)`)
    # depends on the tuple arm.
    'tuple_default_pads_real_value': """\
def get(prefs=('a', 'ax')):
    print(prefs)
    return prefs[1]
def main():
    print(get())
main()
""",
    'method_container_defaults_pad_real_values': """\
class M:
    def get_list(self, prefs=['a', 'ax']):
        print(prefs)
        return prefs[1]
    def get_tuple(self, prefs=('a', 'ax')):
        print(prefs)
        return prefs[1]
def main():
    m = M()
    print(m.get_list())
    print(m.get_tuple())
main()
""",
    # The `_lower_outer_closure_call` shape (`full = [0] + pairs` beside
    # `full = pairs`, `pairs` a list-or-None call result): the copy target
    # must render the container in one arm and None in the other, by kind,
    # never refuse or print a bare word/address.
    'copy_of_list_or_none_beside_list_concat': """\
def expand(flag):
    if flag:
        return [1, 2]
    return None
def f(flag):
    pairs = expand(flag)
    if flag:
        full = [0] + pairs
    else:
        full = pairs
    print(full)
def main():
    f(True)
    f(False)
main()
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

    def gen_for(body, mixed, dn_params=()):
        gen = GimpleGen()
        gen._cur_func_body = body
        gen._cur_func_params = set()
        gen._local_bindings_cache = {}
        gen._ret_may_hold_mixed = set(mixed)
        gen._generator_api = {}
        gen._cur_default_none_params = set(dn_params)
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
    # `iter(x)` / a bare copy of an unannotated `= None`-default parameter
    # (Lib/http/client.py's `_send_output`): `_reset_func` seeds that
    # parameter's reads bind-tagged and `iter()` is the identity, so both
    # spellings are tagged bindings of the target beside the tuple binding.
    iter_call = N.CallExpr(func=N.IdentExpr('iter'),
                           args=[N.IdentExpr('mb')], kwargs=[])
    tuple_val = N.TupleExpr([N.IdentExpr('mb')])
    iter_body = [
        N.AssignStmt(N.IdentExpr('chunks'), iter_call),
        N.AssignStmt(N.IdentExpr('chunks'), tuple_val),
    ]
    got = ginf.tagged_mixed_name(gen_for(iter_body, set(), {'mb'}), 'chunks')
    print(f"{'PASS' if got else 'FAIL'}  probe: iter() of a default-None param beside a tuple is tagged-mixed")
    ok = ok and got
    got = ginf.tagged_mixed_name(gen_for(iter_body, set()), 'chunks')
    print(f"{'PASS' if not got else 'FAIL'}  probe: iter() of an ordinary name stays unclaimed")
    ok = ok and not got
    copy_body = [
        N.AssignStmt(N.IdentExpr('chunks'), N.IdentExpr('mb')),
        N.AssignStmt(N.IdentExpr('chunks'), tuple_val),
    ]
    got = ginf.tagged_mixed_name(gen_for(copy_body, set(), {'mb'}), 'chunks')
    print(f"{'PASS' if got else 'FAIL'}  probe: a copy of a default-None param beside a tuple is tagged-mixed")
    ok = ok and got
    # A copy of a tagged-MIXED name (the self-host closure's
    # `_lower_outer_closure_call` shape in emit_calls.py: `arg_pairs` is
    # tagged-mixed, so its reads are bind-tagged, and `full_arg_pairs =
    # arg_pairs` beside `full_arg_pairs = [...] + arg_pairs` was refused
    # against the `MojoList *` the list binding declared): the Ident arm
    # asks `tagged_mixed_name` on the source, not only the purely-tagged
    # predicates. Two hops (`arg_pairs = _star_pairs`, `_star_pairs` itself
    # None-beside-mixed-call -- `_lower_closure_call`'s shape) count too.
    chain_body = [
        N.AssignStmt(N.IdentExpr('src'), N.NoneLiteral()),
        N.AssignStmt(N.IdentExpr('src'), call),
        N.AssignStmt(N.IdentExpr('full'), N.IdentExpr('src')),
        N.AssignStmt(N.IdentExpr('full'), N.IntLiteral(0)),
    ]
    got = ginf.tagged_mixed_name(gen_for(chain_body, {'_target_of'}), 'full')
    print(f"{'PASS' if got else 'FAIL'}  probe: a copy of a tagged-mixed name beside a plain binding is tagged-mixed")
    ok = ok and got
    two_hop_body = [
        N.AssignStmt(N.IdentExpr('_star'), N.NoneLiteral()),
        N.AssignStmt(N.IdentExpr('_star'), call),
        N.AssignStmt(N.IdentExpr('arg_pairs'), N.IdentExpr('_star')),
        N.AssignStmt(N.IdentExpr('arg_pairs'), N.IntLiteral(0)),
    ]
    got = ginf.tagged_mixed_name(gen_for(two_hop_body, {'_target_of'}), 'arg_pairs')
    print(f"{'PASS' if got else 'FAIL'}  probe: a two-hop copy of a tagged-mixed name is tagged-mixed")
    ok = ok and got
    # An ordinary source stays unclaimed, and a copy cycle terminates.
    plain_body = [
        N.AssignStmt(N.IdentExpr('src'), N.IntLiteral(1)),
        N.AssignStmt(N.IdentExpr('full'), N.IdentExpr('src')),
        N.AssignStmt(N.IdentExpr('full'), N.IntLiteral(0)),
    ]
    got = ginf.tagged_mixed_name(gen_for(plain_body, {'_target_of'}), 'full')
    print(f"{'PASS' if not got else 'FAIL'}  probe: a copy of an ordinary name stays unclaimed")
    ok = ok and not got
    cycle_body = [
        N.AssignStmt(N.IdentExpr('x'), N.IdentExpr('y')),
        N.AssignStmt(N.IdentExpr('y'), N.IdentExpr('x')),
        N.AssignStmt(N.IdentExpr('x'), N.NoneLiteral()),
    ]
    got = ginf.tagged_mixed_name(gen_for(cycle_body, {'_target_of'}), 'x')
    print(f"{'PASS' if not got else 'FAIL'}  probe: a copy cycle in tagged_mixed_name terminates unclaimed")
    ok = ok and not got
    # A ternary whose arms need the word (text beside numeric), beside a
    # bytes binding (Lib/multiprocessing/shared_memory.py's `encoded_value`):
    # the scan asks `_ternary_arms_need_word`, the same predicate the lowering
    # marks the result with.
    tern = N.TernaryExpr(condition=N.IdentExpr('value'),
                         then_val=N.StringLiteral('a'),
                         else_val=N.IntLiteral(1))
    tern_body = [
        N.AssignStmt(N.IdentExpr('encoded'), tern),
        N.AssignStmt(N.IdentExpr('encoded'),
                     N.StringLiteral('z', is_bytes=True)),
    ]
    got = ginf.tagged_mixed_name(gen_for(tern_body, set()), 'encoded')
    print(f"{'PASS' if got else 'FAIL'}  probe: a word-needing ternary beside a bytes binding is tagged-mixed")
    ok = ok and got
    return ok


def _probe_every_run_is_cpu_bounded() -> bool:
    """Pin: no child run in this file may carry a wall `timeout=` (CPU-bound
    instead), via the one shared walk `exec_budget.wall_run_lines`. This is
    the check that keeps the d688f4bd33 failure from returning silently the
    next time someone sizes a run by the wall clock."""
    wall = wall_run_lines(__file__)
    ok = not wall
    print(f"{'PASS' if ok else 'FAIL'}  probe: every run is CPU-bounded"
          + ("" if ok else f" (wall timeout= at line(s) {wall})"))
    return ok


def main() -> int:
    failed = 0
    if not _probe_tagged_mixed_name():
        failed += 1
    if not _probe_every_run_is_cpu_bounded():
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
