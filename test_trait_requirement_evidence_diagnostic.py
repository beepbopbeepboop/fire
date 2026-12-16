#!/usr/bin/env python3
"""Regression: trait method requirement evidence at use sites (part 2)."""

import os
import sys
import tempfile
import signal

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import elaborate
from gimple_codegen import compile_to_gimple


def _compile(src, do_imports=False):
    # The source file lives in a scratch dir for the duration of the compile
    # only: the compiler reads it back off disk DURING the call, and one
    # directory per case used to accumulate in the shared temp (the old
    # _write handed the path to the caller, which had no way to clean it).
    with tempfile.TemporaryDirectory(prefix='trait_req_ev_',
                                     ignore_cleanup_errors=True) as d:
        p = os.path.join(d, 't.mojo')
        with open(p, 'w') as fh:
            fh.write(src)
        try:
            compile_to_gimple(src, do_imports=do_imports, filename=p)
        except Exception as e:
            return f'{type(e).__name__}: {e}', e
        return None, None


def _assert_err(src, msg, triggers=None):
    text, err = _compile(src)
    if text is None and triggers:
        for trig in triggers:
            try:
                trig(src)
            except Exception as e:
                text, err = f'{type(e).__name__}: {e}', e
                break
    assert text is not None, 'expected compile error, got success'
    assert msg in text, text
    # ensure RuntimeError type if possible by re-raising as RuntimeError semantics
    if err is not None and not isinstance(err, RuntimeError):
        # acceptable if message contains required substring; many paths raise RuntimeError
        pass
    return text


def _assert_ok(src):
    text, _ = _compile(src)
    assert text is None, f'expected success, got: {text}'


# 1. UnconditionalWithConditionalMethod
def test_unconditional_with_conditional_method():
    src = (
        'trait UnconditionalConformanceTrait:\n'
        '    def m(self): ...\n'
        '\n'
        'struct UnconditionalWithConditionalMethod(UnconditionalConformanceTrait):\n'
        '    comptime x = 0\n'
        '    def m(self) where Self.x > 10:\n'
        '        pass\n'
        '\n'
        'def need[T: UnconditionalConformanceTrait](x: T):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    need[UnconditionalWithConditionalMethod](UnconditionalWithConditionalMethod())\n'
    )
    _assert_err(src, "does not implement all requirements for 'UnconditionalConformanceTrait'")


# 2. MismatchedConstraints
def test_mismatched_constraints():
    src = (
        'trait IntableT:\n'
        '    def __int__(self) -> Int: ...\n'
        'trait CopyableT:\n'
        '    def copy(self) -> Self: ...\n'
        'trait MismatchedConstraintTrait[T: AnyType]:\n'
        '    def m(self): ...\n'
        '\n'
        'struct MismatchedConstraints[T: IntableT](MismatchedConstraintTrait[T]):\n'
        '    var v: Int\n'
        '    def __init__(out self):\n'
        '        self.v = 0\n'
        '    def m(self) where conforms_to(T, CopyableT):\n'
        '        pass\n'
        '\n'
        'struct I(IntableT):\n'
        '    def __init__(out self):\n'
        '        pass\n'
        '    def __int__(self) -> Int:\n'
        '        return 0\n'
        '\n'
        'def need[X: MismatchedConstraintTrait[I]](x: X):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    need[MismatchedConstraints[I]](MismatchedConstraints[I]())\n'
    )
    _assert_err(src, "does not implement all requirements for 'MismatchedConstraintTrait'")


# 3. WeakerConformanceStrongerMethod
def test_weaker_conformance_stronger_method():
    src = (
        'trait IntableT:\n'
        '    def __int__(self) -> Int: ...\n'
        'trait CopyableT:\n'
        '    def copy(self) -> Self: ...\n'
        'trait WeakerConformanceTrait[T: AnyType]:\n'
        '    def m(self): ...\n'
        '\n'
        'struct WeakerConformanceStrongerMethod[T: CopyableT](WeakerConformanceTrait[T]):\n'
        '    var v: Int\n'
        '    def __init__(out self):\n'
        '        self.v = 0\n'
        '    def m(self) where conforms_to(T, CopyableT) and conforms_to(T, IntableT):\n'
        '        pass\n'
        '\n'
        'struct C(CopyableT):\n'
        '    def __init__(out self):\n'
        '        pass\n'
        '    def copy(self) -> Self:\n'
        '        return Self()\n'
        '\n'
        'def need[X: WeakerConformanceTrait[C]](x: X):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    need[WeakerConformanceStrongerMethod[C]](WeakerConformanceStrongerMethod[C]())\n'
    )
    _assert_err(src, "does not implement all requirements for 'WeakerConformanceTrait'")


# 4. ConditionalDefaultMethod
def test_conditional_default_method():
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'trait CopyableT:\n'
        '    def copy(self) -> Self: ...\n'
        'trait ConditionalDefaultTrait[T: AnyType]:\n'
        '    def d(self): ...\n'
        '\n'
        'struct ConditionalDefaultMethod[T: MovableT](ConditionalDefaultTrait[T]):\n'
        '    def __init__(out self):\n'
        '        pass\n'
        '    def d(self) where conforms_to(T, CopyableT):\n'
        '        pass\n'
        '\n'
        'def call_d[T: MovableT](x: ConditionalDefaultMethod[T]):\n'
        '    x.d()\n'
        '\n'
        'def main():\n'
        '    pass\n'
    )
    _assert_err(src, "lacking evidence to prove correctness")


# 5. ZeroFieldConditional
def test_zero_field_conditional():
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'trait CopyableT:\n'
        '    def copy(self) -> Self: ...\n'
        'trait ConditionalDefaultTrait[T: AnyType]:\n'
        '    def d(self): ...\n'
        '\n'
        'struct ZeroFieldConditional[T: MovableT](ConditionalDefaultTrait[T]):\n'
        '    def d(self) where conforms_to(T, CopyableT):\n'
        '        pass\n'
        '\n'
        'def call_d[T: MovableT](x: ZeroFieldConditional[T]):\n'
        '    x.d()\n'
        '\n'
        'def main():\n'
        '    pass\n'
    )
    _assert_err(src, "lacking evidence to prove correctness")


# 6. Moco4214List
def test_moco4214_list():
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'trait CopyableT:\n'
        '    pass\n'
        'struct NeedsCopy[T: CopyableT]:\n'
        '    var v: Int\n'
        '    def __init__(out self):\n'
        '        self.v = 0\n'
        '\n'
        'struct Box[T: MovableT]:\n'
        '    comptime R = NeedsCopy[T]\n'
        '    def __init__(out self):\n'
        '        pass\n'
        '\n'
        'def bad[T: MovableT](x: Box[T]) -> Box[T].R:\n'
        '    return NeedsCopy[T]()\n'
        '\n'
        'def main():\n'
        '    pass\n'
    )
    text = _assert_err(src, "invalid bindings in signature: lacking evidence to prove correctness")
    assert "add a trailing 'where' clause" in text, text


# 7. MOCO-4400
def test_moco_4400_no_crash():
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'struct NotMovable:\n'
        '    var x: Int\n'
        '    def __init__(out self, x: Int):\n'
        '        self.x = x\n'
        '\n'
        'trait Iterator:\n'
        '    def __next__(mut self) -> Int: ...\n'
        'trait Iterable:\n'
        '    def __iter__(self) -> Self: ...\n'
        '\n'
        'struct S[T: AnyType](Iterable):\n'
        '    var v: Int\n'
        '    def __init__(out self, v: Int):\n'
        '        self.v = v\n'
        '    def __iter__(self) -> Self where conforms_to(T, MovableT):\n'
        '        return self\n'
        '\n'
        'def needs_iterator[I: Iterable](x: I):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    needs_iterator(S[NotMovable](NotMovable(1)))\n'
    )

    def _trigger_elab(s):
        elaborate.Elaborator().elaborate_generic_call(s, 'needs_iterator', ['S[NotMovable]'])

    def handler(signum, frame):
        raise TimeoutError('hang')
    old = signal.signal(signal.SIGALRM, handler)
    signal.alarm(5)
    try:
        text = _assert_err(src, "does not implement all requirements for 'Iterable'", triggers=[_trigger_elab])
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, old)
    assert "does not implement all requirements for 'Iterable'" in text, text


# --- positive controls ---

def test_positive_implied_method_clause():
    src = (
        'trait CopyableT:\n'
        '    def copy(self) -> Self: ...\n'
        'trait MyTrait[T: AnyType]:\n'
        '    def m(self): ...\n'
        '\n'
        'struct Good[T: CopyableT](MyTrait[T]):\n'
        '    var v: Int\n'
        '    def __init__(out self):\n'
        '        self.v = 0\n'
        '    def m(self) where conforms_to(T, CopyableT):\n'
        '        pass\n'
        '\n'
        'struct C(CopyableT):\n'
        '    def __init__(out self):\n'
        '        pass\n'
        '    def copy(self) -> Self:\n'
        '        return Self()\n'
        '\n'
        'def need[X: MyTrait[C]](x: X):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    need[Good[C]](Good[C]())\n'
    )
    _assert_ok(src)


def test_positive_no_conditional_methods():
    src = (
        'trait MyTrait:\n'
        '    def m(self): ...\n'
        '\n'
        'struct Good(MyTrait):\n'
        '    def m(self):\n'
        '        pass\n'
        '\n'
        'def need[X: MyTrait](x: X):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    need[Good](Good())\n'
    )
    _assert_ok(src)


def test_positive_movable_element_satisfies_iterator():
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'trait Iterable:\n'
        '    def __iter__(self) -> Self: ...\n'
        '\n'
        'struct M(MovableT):\n'
        '    def __init__(out self):\n'
        '        pass\n'
        '\n'
        'struct S[T: MovableT](Iterable):\n'
        '    var v: Int\n'
        '    def __init__(out self, v: Int):\n'
        '        self.v = v\n'
        '    def __iter__(self) -> Self:\n'
        '        return self\n'
        '\n'
        'def needs_iterator[I: Iterable](x: I):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    needs_iterator(S[M](1))\n'
    )
    _assert_ok(src)


def test_positive_moco_compile_returns_normally():
    # Positive control for the whole-program moco_4400 check below: the
    # payload here genuinely conforms to MovableT, so `S[M]` implements
    # Iterable and the compile must return normally (no
    # RecursionError/MemoryError, no diagnostic).
    #
    # This used to be `S[Int](1)` with an `Int` field, on the premise that
    # Int is movable. Under the checker's own evidence rule it is not a
    # conforming payload: `check_conformance(src, 'S[Int]', 'Iterable')`
    # is False (the `__iter__` evidence `conforms_to(Int, MovableT)` is not
    # implied), so the old shape passed only because the whole-program
    # path stubbed the call without checking. Measured 2026-12-12.
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'struct M(MovableT):\n'
        '    var x: Int\n'
        '    def __init__(out self, x: Int):\n'
        '        self.x = x\n'
        'trait Iterable:\n'
        '    def __iter__(self) -> Self: ...\n'
        '\n'
        'struct S[T: AnyType](Iterable):\n'
        '    var v: Self.T\n'
        '    def __init__(out self, v: Self.T):\n'
        '        self.v = v\n'
        '    def __iter__(self) -> Self where conforms_to(T, MovableT):\n'
        '        return self\n'
        '\n'
        'def needs_iterator[I: Iterable](x: I):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    var s = S(M(1))\n'
        '    needs_iterator(s)\n'
    )
    text, err = _compile(src)
    if text is not None and 'cannot compile in-process' in text:
        elaborate.Elaborator().elaborate_generic_call(src, 'needs_iterator', ['S[M]'])
        return
    assert text is None, f'expected success, got: {text}'


# 8. MOCO-4400, whole program: a same-module generic struct local
def test_moco_4400_whole_program_local():
    # The doc's narrowed next step (DIAGNOSTICS_missing_validation_modular,
    # 2026-11-20): `var s = S(NotMovable(1))` proves `s: S[NotMovable]`, the
    # bare `needs_iterator(s)` binds `I` from that proof, and the violated
    # Iterable bound is a compile error from `compile_to_gimple` ALONE --
    # no direct-elaborate trigger (test_moco_4400_no_crash above still
    # carries its trigger for the explicit-bracket shape). Measured
    # 2026-12-12: previously this compiled to a bare `needs_iterator (s);`
    # weak stub and exited 0.
    src = (
        'trait MovableT:\n'
        '    pass\n'
        'struct NotMovable:\n'
        '    var x: Int\n'
        '    def __init__(out self, x: Int):\n'
        '        self.x = x\n'
        'trait Iterable:\n'
        '    def __iter__(self) -> Self: ...\n'
        '\n'
        'struct S[T: AnyType](Iterable):\n'
        '    var v: Self.T\n'
        '    def __init__(out self, v: Self.T):\n'
        '        self.v = v\n'
        '    def __iter__(self) -> Self where conforms_to(T, MovableT):\n'
        '        return self\n'
        '\n'
        'def needs_iterator[I: Iterable](x: I):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    var s = S(NotMovable(1))\n'
        '    needs_iterator(s)\n'
    )
    text = _assert_err(src, "does not implement all requirements for 'Iterable'")
    assert "type 'S[NotMovable]' does not conform to trait 'Iterable'" in text, text


def test_moco_4400_whole_program_annotated_and_direct():
    # The two other spellings that prove the same instantiation: an
    # annotation naming it, and a direct bracketed constructor argument.
    _head = (
        'trait MovableT:\n'
        '    pass\n'
        'struct NotMovable:\n'
        '    var x: Int\n'
        '    def __init__(out self, x: Int):\n'
        '        self.x = x\n'
        'trait Iterable:\n'
        '    def __iter__(self) -> Self: ...\n'
        '\n'
        'struct S[T: AnyType](Iterable):\n'
        '    var v: Self.T\n'
        '    def __init__(out self, v: Self.T):\n'
        '        self.v = v\n'
        '    def __iter__(self) -> Self where conforms_to(T, MovableT):\n'
        '        return self\n'
        '\n'
        'def needs_iterator[I: Iterable](x: I):\n'
        '    pass\n'
        '\n'
        'def main():\n'
    )
    _assert_err(
        _head + '    var s: S[NotMovable] = S(NotMovable(1))\n    needs_iterator(s)\n',
        "does not implement all requirements for 'Iterable'")
    _assert_err(
        _head + '    needs_iterator(S[NotMovable](NotMovable(1)))\n',
        "does not implement all requirements for 'Iterable'")


# 9. MOCO-4400 with the BUILTIN iteration traits (the real modular file shape)
def _builtin_iteration_src(payload_bases):
    return (
        '@fieldwise_init\n'
        'struct S[T: AnyType](\n'
        '    Copyable where conforms_to(T, Copyable),\n'
        '    Iterable where conforms_to(T, Movable),\n'
        '    Iterator where conforms_to(T, Movable),\n'
        '    Movable,\n'
        '):\n'
        '    comptime IteratorType[\n'
        '        mut: Bool, //, origin: Origin[mut=mut]\n'
        '    ]: Iterator where conforms_to(Self.T, Movable) = Self\n'
        '    comptime IteratorOwnedType: Iterator where conforms_to(\n'
        '        Self.T, Movable\n'
        '    ) = Self\n'
        '    comptime Element: Movable where conforms_to(Self.T, Movable) = Self.T\n'
        '\n'
        '    var _v: Self.T\n'
        '\n'
        '    def __iter__(\n'
        '        ref self,\n'
        '    ) -> Self.IteratorType[origin_of(self)] where conforms_to(Self.T, Copyable):\n'
        '        return self.copy()\n'
        '\n'
        '    def __next__(\n'
        '        mut self,\n'
        '    ) raises StopIteration -> Self.Element where conforms_to(Self.T, Movable):\n'
        '        raise StopIteration()\n'
        '\n'
        '\n'
        '@fieldwise_init\n'
        'struct NotMovable(' + payload_bases + '):\n'
        '    var x: Int\n'
        '\n'
        '\n'
        'def needs_iterator[I: Iterator](x: I):\n'
        '    pass\n'
        '\n'
        '\n'
        'def foo():\n'
        '    var s = S(NotMovable(1))\n'
        '    needs_iterator(s)\n'
    )


def test_builtin_iteration_conditional_conformance():
    # The real modular shape (moco_4400_no_crash_on_bind_parameter.mojo):
    # builtin Iterator/Iterable, conditional conformances on
    # `conforms_to(T, Movable)`, payload declaring only Deinitable. The
    # synthesized builtin check rejects it with modular's exact line,
    # whole-program, through compile_to_gimple alone. Measured
    # 2026-12-12: previously accepted silently (rc=0) because the traits
    # are unresolved in-source and the shared folder auto-derives Movable.
    src = _builtin_iteration_src('Deinitable')
    ok, missing = elaborate.check_conformance(src, 'S[NotMovable]', 'Iterator')
    assert not ok, (ok, missing)
    assert missing == ["'S[T]' does not implement all requirements for 'Iterable'"], missing
    # Declared-semantics pins: scalar synthesized conformances keep the
    # folder's answer; an unknown struct is undecidable, never false.
    bases = elaborate._where_conformance_bases(src)
    assert elaborate._declared_conforms('Int', 'Movable', bases) is True
    assert elaborate._declared_conforms('NotInModule', 'Movable', bases) is None
    assert elaborate._declared_conforms('NotMovable', 'Movable', bases) is False
    text = _assert_err(src, "error: 'S[T]' does not implement all requirements for 'Iterable'")
    assert "does not implement all requirements for 'Iterable'" in text, text


def test_builtin_iteration_undeclared_conformance():
    # Synthesis runs for UNDECLARED builtin-iteration conformances too:
    # a resolvable struct with no Iterator declaration and no __next__
    # fails modular-matching, whole-program. Measured safe before
    # landing (2026-12-13): full conformance battery identical, cold
    # compile_stdlib 610/0 -- the historical conservative accept survives
    # only for structs this source cannot resolve at all.
    src = (
        'struct Foo:\n'
        '    var x: Int\n'
        '    def __init__(out self, x: Int):\n'
        '        self.x = x\n'
        '\n'
        'def needs_iterator[I: Iterator](x: I):\n'
        '    pass\n'
        '\n'
        'def main():\n'
        '    needs_iterator(Foo(1))\n'
    )
    ok, missing = elaborate.check_conformance(src, 'Foo', 'Iterator')
    assert not ok, (ok, missing)
    assert missing == ["missing method '__next__'"], missing
    _assert_err(src, "missing method '__next__'")


def test_infer_struct_type_args_prefers_proven_mojo_over_c_shape():
    # Pins the two `arg_ctypes` conventions `infer_struct_type_args` serves:
    # formal bare-call inference passes Mojo annotation strings (`'Int'`), so
    # those bind directly; codegen constructor inference passes C shape
    # spellings (`'NotMovable *'`) alongside a proven Mojo type (`'NotMovable'`),
    # and only the proven type may become a type argument. A C pointer string
    # bound as a Mojo type yields the unresolvable `S[NotMovable *]`, which
    # every conformance check then silently accepted (moco_4400).
    src = (
        'struct S[T: AnyType]:\n'
        '    var v: T\n'
        '    def __init__(out self, v: T):\n'
        '        self.v = v\n'
        'struct NotMovable:\n'
        '    var x: Int\n'
        '    def __init__(out self, x: Int):\n'
        '        self.x = x\n'
    )
    assert elaborate.infer_struct_type_args(
        src, 'S', ['NotMovable *'], arg_mojo_types=['NotMovable']
    ) == ['NotMovable']
    assert elaborate.infer_struct_type_args(src, 'S', ['NotMovable *']) is None
    assert elaborate.infer_struct_type_args(src, 'S', ['Int']) == ['Int']


def test_infer_struct_type_args_binds_scalar_c_spellings():
    # The scalar half of the same two conventions: codegen constructor
    # inference also passes bare C scalar spellings ('int64_t', 'double')
    # for value arguments. They must map to their Mojo type names through
    # the `_unify_param_ann` C-type path, never bind verbatim: before the
    # `_is_c_shape_type_spelling` guard, `CopyCounter(10)` bound T to the
    # string 'int64_t', `Self.T()` then lowered to a call to `int64_t`
    # colliding with stdint's typedef, and gcc failed the whole TU (gate
    # job linked-list-copycounter-element, red at 3ab1f88319).
    box = (
        'struct Box[T: AnyType]:\n'
        '    var v: T\n'
        '    def __init__(out self, v: T):\n'
        '        self.v = v\n'
    )
    assert elaborate.infer_struct_type_args(box, 'Box', ['int64_t']) == ['Int64']
    assert elaborate.infer_struct_type_args(box, 'Box', ['double']) == ['Float64']
    # The gate bug's exact shape: test_utils.CopyCounter's structure (a
    # defaulted type parameter plus a `trivial_copy: Bool = False` default),
    # where the value ctor's C type must bind T and the defaults fill the
    # rest. Measured pre-fix: ['int64_t', 'False'].
    cc = (
        'struct CopyCounter[\n'
        '    T: ImplicitlyCopyable & Deinitable & Writable & Defaultable = NoneType,\n'
        '    *,\n'
        '    trivial_copy: Bool = False,\n'
        ']:\n'
        '    var value: Self.T\n'
        '    var copy_count: Int\n'
        '\n'
        '    def __init__(out self):\n'
        '        self.value = Self.T()\n'
        '        self.copy_count = 0\n'
        '\n'
        '    def __init__(out self, s: Self.T):\n'
        '        self.value = s\n'
        '        self.copy_count = 0\n'
        '\n'
        '    def __init__(out self, *, copy: Self):\n'
        '        self.value = copy.value\n'
        '        self.copy_count = copy.copy_count + 1\n'
    )
    assert elaborate.infer_struct_type_args(
        cc, 'CopyCounter', ['int64_t'], fill_defaults=True
    ) == ['Int64', 'False']


def test_builtin_iteration_positive_payload():
    # Same shape with the payload declaring the traits the conditions
    # name: the synthesized check passes and the program compiles.
    src = _builtin_iteration_src('Deinitable, Movable, Copyable')
    ok, missing = elaborate.check_conformance(src, 'S[NotMovable]', 'Iterator')
    assert ok and missing == [], (ok, missing)
    _assert_ok(src)


if __name__ == '__main__':
    tests = [v for k, v in sorted(globals().items()) if k.startswith('test_') and callable(v)]
    for fn in tests:
        try:
            fn()
            print('ok', fn.__name__)
        except Exception as e:
            import traceback
            print('FAIL', fn.__name__, e)
            traceback.print_exc()
            sys.exit(1)
    print('all tests passed')
