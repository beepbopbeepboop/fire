"""Fixture-driven accept/reject tests for ownership_check.py (Phases 1-2 of
doc/OWNERSHIP_MODEL.md: move tracking + single-call borrow exclusivity).

Each case is a small .mojo-shaped snippet expected to either produce ZERO
diagnostics ("accept") or at least one ("reject"). Mirrors
test_type_system.py's fixture-list structure per the design doc's own
Phase 1 test plan.
"""

import fire_compiler as N
from ownership_check import check_module_ownership as check_module


def _diags(src):
    tokens = N.py_tokenize(src)
    stmts = N.Parser(tokens).with_filename("<test>").parse_module()
    return check_module(stmts)


ACCEPT = [
    ("plain_use", """
def main():
    x = 1
    print(x)
"""),
    ("transfer_then_no_more_use", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
"""),
    ("reassign_after_move_is_fine", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
    x = 2
    print(x)
"""),
    ("moved_in_both_branches_then_reassigned", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    if True:
        consume(x^)
    else:
        consume(x^)
    x = 2
    print(x)
"""),
    ("read_param_never_moved", """
def peek(read x: Int):
    print(x)

def main():
    x = 1
    peek(x)
    peek(x)
    print(x)
"""),
    ("loop_reassigns_each_iteration", """
def consume(owned x: Int):
    print(x)

def main():
    for i in range(10):
        x = i
        consume(x^)
"""),
    ("struct_method_owned_self_transfer", """
struct Box:
    fn consume(owned self):
        pass

def main():
    b = Box()
    b.consume()
"""),
    ("unrelated_names_not_confused", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    y = 2
    consume(x^)
    print(y)
"""),
    ("comptime_member_access_after_move", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
    y: Int = x.type
"""),
    ("type_of_after_move", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
    y = type_of(x)
"""),
    ("returning_branch_excluded_from_merge", """
def consume(owned x: Int):
    print(x)

def pick(found: Bool) -> Int:
    x = 1
    if found:
        consume(x^)
        return 0
    return x
"""),
    ("try_except_handler_sees_pre_try_state", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    try:
        consume(x^)
        raise "boom"
    except:
        print(x)
"""),
    ("owned_arg_without_caret_is_a_copy_not_a_move", """
# Real Mojo semantics: passing a bare identifier to an `owned` parameter
# WITHOUT `^` is an implicit COPY (for a Copyable type), not a move — `^`
# is the only real move trigger, always. An earlier version of this
# checker got this backwards and rejected exactly this shape, which is
# valid, common code (found via a false-positive sweep against Modular's
# actual std/os/path.mojo, std/runtime/asyncrt.mojo, std/iter/__init__.mojo).
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x)
    print(x)
"""),
    ("distinct_names_to_two_mut_params_fine", """
def swap(mut a: Int, mut b: Int):
    pass

def main():
    x = 1
    y = 2
    swap(x, y)
"""),
    # `imm` is a fourth spelling of "immutable borrow" alongside `read` and
    # `ref`, so it must be read-only for the same reason they are: two `imm`
    # borrows of one binding are two shared reads, not an exclusivity
    # violation. This is `conv_is_read_only`, not an `imm != 'mut'` accident.
    ("same_name_aliases_two_imm_params_is_not_exclusive", """
def peek(imm a: Int, imm b: Int):
    pass

def main():
    x = 1
    peek(x, x)
"""),
    ("same_name_aliases_imm_and_ref_params_is_not_exclusive", """
def peek(imm a: Int, ref b: Int):
    pass

def main():
    x = 1
    peek(x, x)
"""),

    ("same_name_to_two_read_params_fine", """
def combine(read a: Int, read b: Int) -> Int:
    return a + b

def main():
    x = 1
    combine(x, x)
"""),
    ("unresolvable_callee_not_flagged", """
def main(fn):
    x = 1
    fn(x, x)
"""),
    # Triviality gate (2026-11-06): real Mojo's lifetime checker does NOT
    # liveness-track a value whose type is trivially register-passable, so a
    # use after `x^` is legal for those. Every case below is ACCEPTED by the
    # real compiler (the first mirrors Modular's own positive parser test
    # mojo/test/mojo-parser/decls/structs.mojo::testCopyMoveSynth verbatim)
    # but was REJECTED by this pass before the gate (regression fixtures for
    # the triviality false positive; the bugs doc that tracked it was
    # deleted when this fix landed).
    ("trivial_struct_copy_after_move", """
struct IntPair:
    a: Int
    b: Int

def main():
    var a: IntPair
    var aMove = a^
    var aExCopy = a.copy()
"""),
    ("declared_scalar_param_use_after_move", """
def main(p: Int):
    q = p^
    print(p)
"""),
    ("declared_scalar_vardecl_use_after_move", """
def main():
    var a: Int
    t = a^
    print(a)
"""),
    ("declared_pointer_typed_use_after_move", """
def main():
    var p: Pointer[Int]
    m = p^
    print(p)
"""),
    ("struct_with_pointer_field_use_after_move", """
struct PtrBox:
    p: Pointer[Int]

def main():
    var b: PtrBox
    m = b^
    print(b)
"""),
    ("nested_trivial_struct_use_after_move", """
struct Inner:
    x: Int

struct Outer:
    inner: Inner
    y: Int

def main():
    var o: Outer
    m = o^
    print(o)
"""),
]

REJECT = [
    ("use_after_transfer", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
    print(x)
"""),
    ("double_transfer", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
    consume(x^)
"""),
    ("moved_in_one_branch_only", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    if True:
        consume(x^)
    print(x)
"""),
    ("moved_in_if_not_else", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    if True:
        consume(x^)
    else:
        pass
    print(x)
"""),
    ("moved_before_loop_used_inside", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    consume(x^)
    for i in range(10):
        print(x)
"""),
    ("moved_at_bottom_of_loop_used_at_top_next_iteration", """
def consume(owned x: Int):
    print(x)

def main():
    x = 1
    for i in range(10):
        print(x)
        consume(x^)
"""),
    ("same_name_aliases_two_mut_params", """
def swap(mut a: Int, mut b: Int):
    pass

def main():
    x = 1
    swap(x, x)
"""),
    ("same_name_aliases_mut_and_read_params", """
def transfer(mut dst: Int, read src: Int):
    pass

def main():
    x = 1
    transfer(x, x)
"""),

    # `out` is exclusive like `mut` (the callee writes through it), so it must
    # be flagged — it is in `_CONV_EXCLUSIVE` now rather than only `mut` being.
    #
    # These shapes are not expressible as parsed call sites anymore: an `out`
    # argument is initialised by the callee and is not passed positionally (so
    # `fill(x, x)` against `fill(out a, out b)` is a parser refusal, not an
    # ownership diagnostic). Ownership checking still models `out` as exclusive,
    # though, so assert that directly on a constructed call that the parser
    # cannot accept.
    #
    # (Parser-unreachable; exercised by _out_aliasing_reject_cases() below.)
    # Triviality gate: the suppression must never leak past decided-trivial
    # types. Each case below must STAY flagged — a too-eager gate (e.g. one
    # that treats a `**` parameter's element type as the binding's type, or
    # that suppresses on a non-trivial struct) would silence these.
    ("struct_with_string_field_use_after_move", """
struct Box:
    s: String

def main():
    var b: Box
    m = b^
    print(b)
"""),
    ("struct_with_user_deinit_use_after_move", """
struct Box:
    x: Int
    def __deinit__(deinit self):
        pass

def main():
    var b: Box
    m = b^
    print(b)
"""),
    ("struct_with_user_copy_ctor_use_after_move", """
struct Box:
    x: Int
    def __init__(out self, *, copy: Self):
        pass

def main():
    var b: Box
    m = b^
    print(b)
"""),
    ("struct_with_user_move_ctor_use_after_move", """
struct Box:
    x: Int
    def __init__(out self, *, deinit move: Self):
        pass

def main():
    var b: Box
    m = b^
    print(b)
"""),
    ("nested_nontrivial_struct_field_use_after_move", """
# Decided (not merely unresolved) non-trivial: Holder's field type resolves
# to a same-module struct with a user __deinit__, so Holder is decided
# non-trivial, exactly as the real compiler would track it.
struct NonTrivial:
    def __deinit__(deinit self):
        pass

struct Holder:
    nt: NonTrivial
    x: Int

def main():
    var h: Holder
    m = h^
    print(h)
"""),
    ("variadic_pack_double_move_still_flagged", """
# A `**` parameter's annotation ('Int' here) names the pack's ELEMENT type;
# the binding is the pack itself, which real Mojo tracks. Mirrors Modular's
# mojo-parser test decls/pack_errors.mojo::test_two_kwargs_unpacks — the
# genuine double-move the element-type mistake would have silenced.
def forward(**kwargs: Int):
    pass

def main(**kwargs: Int):
    forward(**kwargs^)
    forward(**kwargs^)
"""),
]


def _out_aliasing_reject_cases():
    """`out` parameters are exclusive borrows, but a call that aliases two of
    them (or an `out` and another borrow) cannot be written as parsed source
    anymore because `out` arguments are not passed at the call site. The
    ownership checker must still treat `out` as exclusive, so assert the
    aliasing diagnostic on a constructed call the parser cannot accept."""
    cases = []

    fill = N.FunctionDef(
        name='fill', params=[('a', 'Int'), ('b', 'Int')], return_type=None,
        body=[N.PassStmt(line=3, col=5)], decorators=[],
        param_convs={'a': 'out', 'b': 'out'}, param_has_default={},
        param_defaults={}, kwonly=[], comptime_params=[],
        comptime_param_defaults={}, comptime_param_annotations={},
        variadic_bracket_params=[], is_generator=False, is_async=False,
        where_clause=None, where_else=None, captures=[],
        has_capture_list=False, return_origin='', line=2, col=0)
    main = N.FunctionDef(
        name='main', params=[], return_type=None,
        body=[
            N.AssignStmt(target=N.IdentExpr(name='x', line=6, col=5),
                         value=N.IntLiteral(value=1, line=6, col=9, raw='1'),
                         line=6, col=5, type_ann=None),
            N.ExprStmt(value=N.CallExpr(
                func=N.IdentExpr(name='fill', line=7, col=5),
                args=[N.IdentExpr(name='x', line=7, col=10),
                      N.IdentExpr(name='x', line=7, col=13)],
                kwargs=[], line=7, col=9), line=7, col=5),
        ],
        decorators=[], param_convs={}, param_has_default={}, param_defaults={},
        kwonly=[], comptime_params=[], comptime_param_defaults={},
        comptime_param_annotations={}, variadic_bracket_params=[],
        is_generator=False, is_async=False, where_clause=None, where_else=None,
        captures=[], has_capture_list=False, return_origin='', line=5, col=0)
    cases.append(("same_name_aliases_two_out_params_is_exclusive", [fill, main]))

    fill = N.FunctionDef(
        name='fill', params=[('dst', 'Int'), ('src', 'Int')], return_type=None,
        body=[N.PassStmt(line=3, col=5)], decorators=[],
        param_convs={'dst': 'out', 'src': 'imm'}, param_has_default={},
        param_defaults={}, kwonly=[], comptime_params=[],
        comptime_param_defaults={}, comptime_param_annotations={},
        variadic_bracket_params=[], is_generator=False, is_async=False,
        where_clause=None, where_else=None, captures=[],
        has_capture_list=False, return_origin='', line=2, col=0)
    main = N.FunctionDef(
        name='main', params=[], return_type=None,
        body=[
            N.AssignStmt(target=N.IdentExpr(name='x', line=6, col=5),
                         value=N.IntLiteral(value=1, line=6, col=9, raw='1'),
                         line=6, col=5, type_ann=None),
            N.ExprStmt(value=N.CallExpr(
                func=N.IdentExpr(name='fill', line=7, col=5),
                args=[N.IdentExpr(name='x', line=7, col=10),
                      N.IdentExpr(name='x', line=7, col=13)],
                kwargs=[], line=7, col=9), line=7, col=5),
        ],
        decorators=[], param_convs={}, param_has_default={}, param_defaults={},
        kwonly=[], comptime_params=[], comptime_param_defaults={},
        comptime_param_annotations={}, variadic_bracket_params=[],
        is_generator=False, is_async=False, where_clause=None, where_else=None,
        captures=[], has_capture_list=False, return_origin='', line=5, col=0)
    cases.append(("same_name_aliases_out_and_imm_params_is_exclusive", [fill, main]))
    return cases


def run():
    failures = []
    for name, src in ACCEPT:
        d = _diags(src)
        if d:
            failures.append(f"ACCEPT case {name!r} unexpectedly flagged: "
                             + "; ".join(str(x) for x in d))
    for name, src in REJECT:
        d = _diags(src)
        if not d:
            failures.append(f"REJECT case {name!r} was NOT flagged (expected a diagnostic)")
    for name, stmts in _out_aliasing_reject_cases():
        d = check_module(stmts)
        if not d:
            failures.append(f"REJECT case {name!r} was NOT flagged (expected a diagnostic)")

    total = len(ACCEPT) + len(REJECT) + len(_out_aliasing_reject_cases())
    passed = total - len(failures)
    for f in failures:
        print("FAIL:", f)
    print(f"{passed}/{total} ownership_check fixture cases passed")
    return 0 if not failures else 1


if __name__ == '__main__':
    import sys
    sys.exit(run())
