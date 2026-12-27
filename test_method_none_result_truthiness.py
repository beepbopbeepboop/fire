#!/usr/bin/env python3
"""Regression: `if not v` on an unannotated method result holding `None`.

`v = s.stored(k)` where `stored` is an unannotated method whose body is
`return self.d.get(k)` can hold the shared None BOX (the get's miss, or a
stored `None`): the boxed get answers a hit with the slot's own kind and a
miss with the box. The method's return slot is the word, and the method
call site never consulted the record the callee's own return handler had
already written (`_ret_boxed_word_funcs` — emit_stmts records a function
whose returned word is a BOX/DYN, and the FREE-function call site reads it
in emit_calls' `_lnc_boxed_word_ret`), so `v` arrived UNMARKED and every
raw-compare consumer answered off the word bits: `if not v` lowered to
`v == 0`, and the None box is a non-zero pointer, so the condition read
truthy where CPython reads falsy (`bool(v)` / `while v:` / `v is None`
disagreed the same way). The bug:
CODEGEN_not_on_unannotated_none_typed_as_int (fixed 2026-12-27 -- the doc
is deleted with the fix).

The fix: the method-call path (`emit_methods._lower_struct_method_call`)
asks the same record, under both the bare `Struct_method` key the return
handler records and the qualified C symbol, and marks the result
`maybe_none` -- the narrow fact whose whole contract is "only the None
question asks the box". The three truth-test consumers (`_ensure_bool_cond`
for `if`/`while`, the `not` arm of `_lower_UnaryOp`, the `bool()` builtin)
then answer through `mojo_truthy_word` (the None box, the refs bare 0 and
every other kind alike), and `_lbt_boxed_none_compare` reads the box's
kind for `is None`/`== None`. The mark travels with the bind (`carry`
moves FLAG_MAYBE_NONE) and through the module-global store/read hop
(`_note_global_store_types` / `_lie_global_window`), so a local or a
module-level `v` keeps it to its consumers.

NOT the free channel's boxed+tagged triple: `mark_boxed` sets the BIND-side
flag, and a bind of a BIND-box word takes the unwrap path (`mojo_box_word`),
which turns the None box into its bare 0 bits -- the very conflation this
mark exists to avoid, for `is None` this time.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_method_none_result_truthiness.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

WRAPPER = """\
class Store:
    def __init__(self):
        self.d = {}
    def stored(self, k):
        return self.d.get(k)
"""

CASES = {
    # The bug doc's repro verbatim: an unannotated method (the `dict.get`
    # behind it) holds a stored `None`; `if not v` used to lower to `v == 0`
    # and the None box's non-zero address read truthy ('BAD').
    'doc_repro': WRAPPER + """
s = Store()
s.d['a'] = None
v = s.stored('a')
if not v:
    print('not-v-ok')
else:
    print('BAD')
""",
    # The miss convention beside the stored-None one: a key the dict never
    # saw answers the same shared box, and both arms of `is` must read it.
    'is_none': WRAPPER + """
s = Store()
s.d['a'] = None
print(s.stored('a') is None)
print(s.stored('zz') is None)
print(s.stored('a') is not None)
s.d['a'] = 5
print(s.stored('a') is None)
print(s.stored('zz') is None)
""",
    # The other two truth-test consumers: `bool()` and the `while` condition
    # are the same `_ensure_bool_cond` answer the `if` above gets.
    'bool_and_while': WRAPPER + """
s = Store()
s.d['a'] = None
v = s.stored('a')
print(bool(v))
print(not v)
n = 0
while v:
    n += 1
    if n > 2:
        break
print(n)
""",
    # The mark must not lie about the OTHER kinds: a hit is the slot's own
    # kind (a bare word for an int slot, a box for the rest), and every
    # answer must still be CPython's. 0 is falsy, 5 and '' ... '' is a box
    # here, truthy by its own kind; None is falsy again.
    'hit_kinds': WRAPPER + """
s = Store()
s.d['a'] = 0
print(bool(s.stored('a')))
s.d['a'] = 5
print(bool(s.stored('a')))
s.d['a'] = ''
print(bool(s.stored('a')))
s.d['a'] = None
print(bool(s.stored('a')))
""",
    # The binding INSIDE a method: the mark travels through the store's
    # carry to the local name, not only through the module-global hop.
    'method_local': WRAPPER + """
def main():
    s = Store()
    s.d['a'] = None
    v = s.stored('a')
    if not v:
        print('not-v-ok')
    else:
        print('BAD')
    print(v is None)
main()
""",
    # No binding at all: the call result straight into the condition.
    'direct_in_condition': WRAPPER + """
s = Store()
s.d['a'] = None
if not s.stored('a'):
    print('not-v-ok')
else:
    print('BAD')
""",
    # Rebindings across kinds: the fact is about the return SLOT (a word of
    # unknown kind whose None arm is the box), so each read answers by the
    # runtime's kind dispatch -- 5 truthy, 0 falsy, the miss falsy.
    'rebind': WRAPPER + """
s = Store()
s.d['a'] = 5
v = s.stored('a')
print(bool(v))
s.d['a'] = 0
v = s.stored('a')
print(bool(v))
v = s.stored('zz')
print(bool(v))
""",
    # A dict whose value domain the stores prove is int: the hit is the bare
    # word and the miss is still the box -- `not` answers both by kind.
    'known_int_dict': WRAPPER + """
s = Store()
s.d['a'] = 0
v = s.stored('a')
if not v:
    print('zero-falsy-ok')
else:
    print('BAD')
""",
    # The direct `.get()` binding beside the wrapper: already answered by
    # the get lowering's own dyn mark before this fix; pinned so the
    # call-site marking cannot regress it.
    'direct_get': """
d = {}
d['a'] = None
v = d.get('a')
if not v:
    print('not-v-ok')
else:
    print('BAD')
""",
    # A call through a BOUND METHOD VALUE (`f = s.stored; f('a')`): the
    # value-call path must consult the same _ret_boxed_word_funcs record
    # the named method-call path does, or the result stays an unmarked
    # word and `not v` tests the box pointer bits (truthy for a boxed
    # None). The callee is recorded; only the value-call path missed it.
    # (CODEGEN_bound_method_call_result_unmarked, 2026-12-27)
    'bound_method_value': WRAPPER + """
s = Store()
s.d['a'] = None
f = s.stored
v = f('a')
if not v:
    print('not-v-ok')
else:
    print('BAD')
print(v is None)
print(not v)
""",
    # The miss convention through a bound method value: same path, miss
    # (not a stored None) must also read as None.
    'bound_method_value_miss': WRAPPER + """
s = Store()
f = s.stored
v = f('zz')
print(v is None)
if not v:
    print('miss-falsy-ok')
else:
    print('BAD')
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