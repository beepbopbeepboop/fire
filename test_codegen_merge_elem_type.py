#!/usr/bin/env python3
"""An `or`/`and`/ternary MERGE temp must not inherit one branch's container
element type: the temp holds whichever branch was selected, so the element
type is a fact only when both branches agree.

Item 6 of bugs/mid/CODEGEN_selfhost_workarounds_hide_compiler_gaps.md.
`list(x) == ['Enum']` on an untyped x was always False in compiled code. The
naive untyped-param shape passed; the real trigger is the MERGE: each merge
edge stores its branch through `_safe_coerce_emit`/`_copy`, and
`carry_value_info` carries the source's element record into the merge temp.
An empty-list literal's `int64_t` STORAGE default (`_lower_list_literal`:
"that is a STORAGE default, not evidence") then lands on the merge temp, and
`==` reads the table as its element code: `(x or []) == ['Enum']` became
`mojo_list_eq(a, b, MOJO_EQ_INT, MOJO_EQ_STR)`, whose per-slot arm answers
`ea != eb` for EVERY slot — False for every list. The self-built compiler's
own `_plain_enum_members` spelled exactly that (`list(sd.bases or []) !=
['Enum']`), so it rejected every enum; the element-by-element comparison in
ast_rewriter.py is the workaround this fix makes unnecessary.

The fix (`_merge_forget_disagreeing_elem`) drops the merge temp's element
records when the two branches disagree (or one has none), so consumers read
the runtime's per-slot kinds — the answer a direct attribute read (no merge)
already gave, and the shape that always matched CPython.

Each case is compiled through the real GIMPLE pipeline and its stdout must
equal CPython's on the same text. Exit 0 when every case matches.

Usage:  python3 test_codegen_merge_elem_type.py
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from exec_budget import run_captured
from test_gimple_runner import compile_mojo_to_gimple_exe

# A parser-shaped builder: a list grown by `append` of an untyped value,
# stored in a struct field and read back — the shape the compiler's own
# parser feeds to `list(sd.bases or [])`.
_BUILDER = """\
class SD:
    def __init__(self, bases):
        self.bases = bases

def build(s):
    bases = []
    bases.append(s)
    return SD(bases)

"""

CASES = {
    # The doc's headline shape over the merge: `(x or []) == ['Enum']`.
    # Compiled False before the fix (the merge temp inherited the empty
    # list's int64_t storage default; INT vs STR answers unequal per slot).
    'or_empty_default_eq': _BUILDER + """\
print((build('Enum').bases or []) == ['Enum'])
""",
    # The exact expression the compiler source avoids: the `!=` form.
    'or_empty_default_ne': _BUILDER + """\
def plain_enum_members(sd):
    if list(sd.bases or []) != ['Enum']:
        return 'rejected'
    return 'enum'

print(plain_enum_members(build('Enum')))
print(plain_enum_members(build('object')))
""",
    # Falsy left, string right: the carry fills from the LEFT branch first,
    # so the empty list's int64_t won even though the SELECTED value is the
    # string list. `[] or ['a']` is `['a']` in CPython.
    'or_falsy_left_str_right': """\
print(([] or ['a']) == ['a'])
""",
    # The merge result assigned to a local, then compared.
    'or_then_local_eq': _BUILDER + """\
x = build('Enum').bases or []
print(x == ['Enum'])
print(len(x))
""",
    # The merge result returned from a function, then compared.
    'or_returned_eq': _BUILDER + """\
def pick(s):
    return build(s).bases or []

print(pick('Enum') == ['Enum'])
""",
    # Nested merge: the inner temp's (wrong) record must not survive into
    # the outer one either.
    'nested_or_eq': _BUILDER + """\
print(((build('Enum').bases or []) or []) == ['Enum'])
""",
    # The ternary merge, same mechanism: `x if True else []`.
    'ternary_merge_eq': _BUILDER + """\
print((build('Enum').bases if True else []) == ['Enum'])
""",
    # The classmethod-decorator shape infra_infer.py avoids:
    # `list(getattr(func, 'decorators', None) or []) == ['classmethod']`.
    'classmethod_deco_eq': """\
class Fn:
    def __init__(self, decorators):
        self.decorators = decorators

def make(decos):
    d = []
    for x in decos:
        d.append(x)
    return Fn(d)

def is_classmethod(func):
    decos = getattr(func, 'decorators', None) or []
    return list(decos) == ['classmethod']

print(is_classmethod(make(['classmethod'])))
print(is_classmethod(make(['staticmethod'])))
print(is_classmethod(make([])))
""",
    # CONTROL: no merge — a direct attribute read. This shape always worked
    # (no element record, so `==` derived STR from the runtime kinds); the
    # fix must not regress it.
    'direct_read_control': _BUILDER + """\
print(build('Enum').bases == ['Enum'])
""",
    # CONTROL: a non-empty list default on the right. Both branches carry
    # real records before the fix and the comparison answered by the
    # runtime kinds; it must keep answering True.
    'or_nonempty_default_eq': _BUILDER + """\
print((build('Enum').bases or ['Z']) == ['Enum'])
""",
    # CONTROL: both branches agree on the element type (int list beside the
    # empty list's int64_t default) — the record IS a fact and stays, so
    # `==` still compares ints by value.
    'or_agreeing_int_lists_eq': """\
def ints():
    out = []
    out.append(1)
    out.append(2)
    return out

x = ints() or []
print(x == [1, 2])
print(x == [1, 3])
""",
    # CONTROL: `and` over the same merge — the selected value is the RIGHT
    # operand when the left is truthy; the reconciliation must not change
    # the answer.
    'and_merge_control': _BUILDER + """\
print((build('Enum').bases and ['Enum']) == ['Enum'])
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