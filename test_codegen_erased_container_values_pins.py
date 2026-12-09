#!/usr/bin/env python3
"""Regression pins for CODEGEN_simd_and_array_values_erase_to_int64.

Every `test_*` here is the Done-when test of a part that has LANDED: its bug
doc is deleted and the assertion is now a standing pin. This is the registered
`reg-codegen-erased-container-values` job, so it must stay green.

The 2026-11-15 replan's last probes (`p1_alias`, `p2_alias_ctor`,
`p3_comptime`, `ctor_dtype_spelling`, `simd_value_across_return`) moved here
when their parts landed: every part of the bug is now covered by this file, and
the open-probe harness that held them is gone.

They assert on the C of one generated function body, not on the whole module:
the module header already contains `double` and `float` (`extern double
copysign`), so a whole-module substring check passes whether or not the part
is fixed.

Run every pin:  python3 test_codegen_erased_container_values_pins.py
Run one prefix: python3 test_codegen_erased_container_values_pins.py part4_part1
                (the argument is the prefix after `test_`)

The `*_unchanged` functions pin behaviour that must not regress.
"""

import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import build_stdlib_dylib as b
import gimple_codegen as g


def _compile(src, name):
    return b.compile_module_to_c(src, name + '.mojo', name, linkable=False)


def _body(c, fn):
    """The text of the generated `<fn> (void)` definition, and nothing else."""
    m = re.search(r'\n[^\n]*\b' + re.escape(fn) + r' \(void\)\s*\n\{.*?\n\}',
                  c, re.S)
    assert m is not None, 'no generated definition of %s' % fn
    return m.group(0)


def _defn(c, prefix):
    """The text of the generated definition of the function whose C name
    starts with `prefix`, and nothing else. The mangled suffix after the
    name hashes the parameter types, so it changes with the fix and cannot
    be pinned. The parameter list is matched on one line without a `;`, so
    the forward declaration (which ends `;`) can never be the anchor."""
    m = re.search(r'\n[^\n]*\b' + re.escape(prefix) + r'\w* \([^\n;]*\)\s*\n\{.*?\n\}',
                  c, re.S)
    assert m is not None, 'no generated definition of %s*' % prefix
    return m.group(0)


ARRAY_SRC = 'def f():\n    var a = Array[Float32, 4](fill=0.0)\n    print(a[0])\n'
# `{}` is Mojo's default-initializer spelling, and the width here is a
# function-local comptime, so the fill arm only reaches it once the count
# resolves through `_eval_const_int` (b0910af726). It used to fall into the
# numeric append with a `MojoDict *` and emit `(double)<pointer>`, which gcc
# -fgimple rejects as `pointer value use` (test/algorithm/test_vectorize.mojo:109).
ARRAY_DEFAULT_FILL_SRC = (
    'def f():\n'
    '    comptime n = 3\n'
    '    var a = Array[Float32, n](fill={})\n'
    '    var s = Array[String, n](fill={})\n'
    '    var i = Array[Int, n](fill={})\n'
    '    return a[0]\n'
)
SPAN_SRC = ('def f():\n    var a = Array[Float32, 4](fill=0.0)\n'
            '    var s = Span(a)\n    print(s[0])\n')
LIST_SRC = 'def f():\n    var l = List[Int]()\n    l.append(1)\n    print(l[0])\n'
SIMD_CTOR_SRC = 'def f():\n    var v = SIMD[DType.float32, 2](1.0)\n    return v\n'
SIMD_ARG_SRC = (
    'def id_simd(x: SIMD[DType.float32, 2]) -> SIMD[DType.float32, 2]:\n'
    '    return x\n'
    '\n'
    'def f():\n'
    '    var v = SIMD[DType.float32, 2](1.0)\n'
    '    var r = id_simd(v)\n'
    '    return r\n'
)
# No SIMD constructor in this source: every type comes from a PARAMETER or
# RETURN annotation, so the part4-part1 result is independent of part 3
# (the constructor, which another worker carries).
SIMD_SIG_SRC = (
    'def id_simd(x: SIMD[DType.float32, 2]) -> SIMD[DType.float32, 2]:\n'
    '    return x\n'
    '\n'
    'def use_it(x: SIMD[DType.float32, 2]):\n'
    '    var r = id_simd(x)\n'
    '    return r\n'
)
SIMD_INT_SIG_SRC = (
    'def gi(x: SIMD[DType.int32, 2]) -> SIMD[DType.int32, 2]:\n'
    '    return x\n'
)
# part4: an Array/FixedSizeArray parameter keeps the element type its
# annotation declares. The parameter is a tracked `MojoList *` and `a[0]`
# reads the element's own kind, so a Float32 element reads `double` (the
# constructor arm stores Float32 elements as double) and an Int element
# still reads `int64_t`.
P4_CONTAINER_PARAM_SRC = (
    'def take(a: Array[Float32, 4]):\n'
    '    return a[0]\n'
    '\n'
    'def span_take(a: Array[Float32, 4]):\n'
    '    var s = Span(a)\n'
    '    return s[0]\n'
    '\n'
    'def take_fixed(a: FixedSizeArray[Float32, 4]):\n'
    '    return a[0]\n'
    '\n'
    'def take_int(a: Array[Int, 4]):\n'
    '    return a[0]\n'
    '\n'
    'def take_fixed_int(a: FixedSizeArray[Int, 4]):\n'
    '    return a[0]\n'
    '\n'
    'def f():\n'
    '    var a = Array[Float32, 4](fill=0.0)\n'
    '    return take(a)\n'
)


# part1: Array[T, N](...) is a real container with a tracked element type.
def test_part1_array_ctor_is_tracked():
    body = _body(_compile(ARRAY_SRC, 'array'), 'array_f')
    assert 'indirect call via SubscriptExpr' not in body, body
    assert 'mojo_list_get_int' not in body, body


def test_part1_array_default_fill_unchanged():
    body = _body(_compile(ARRAY_DEFAULT_FILL_SRC, 'array_default_fill'),
                 'array_default_fill_f')
    # One zero value per element, of the ELEMENT's own kind, and no pointer
    # cast into a numeric append: `{}` is a default initializer, not a dict.
    assert 'mojo_dict_new' not in body, body
    assert '(double)' not in body, body
    assert body.count('mojo_list_append_double') == 3, body
    assert body.count('mojo_list_append_double (_') == body.count(', 0.0)'), body
    assert body.count('mojo_list_append_str') == 3, body
    assert body.count('mojo_list_append_str (_') == body.count(', "");'), body
    assert body.count('mojo_list_append_int') == 3, body
    assert body.count('mojo_list_append_int (_') == body.count(', 0);'), body


def test_part1_list_ctor_unchanged():
    # The List[Int] construction and element read that work today, pinned so
    # the Array fix cannot change them: inline storage, and the kinded append
    # of the list-kinds design. A list records its own per-slot kinds; an
    # all-int list keeps the bare word, so the boxed read hands the int back
    # unchanged and still raises IndexError out of range.
    body = _body(_compile(LIST_SRC, 'lst'), 'lst_f')
    assert 'mojo_list_init (&_owned_storage1_l)' in body, body
    assert "mojo_list_append_kinded (l, _t2, 'i', 'i')" in body, body
    assert 'mojo_list_get_boxed (l, _t4)' in body, body


# part2: Span(<tracked container>) inherits the element type.
def test_part2_span_over_array_inherits_element_type():
    body = _body(_compile(SPAN_SRC, 'span'), 'span_f')
    assert '_mojo_at_char' not in body, body


# part2 of the 2026-11-15 replan (its doc was deleted with the fix; the
# Done-when probe moved here from the open-probe harness): a `List[T]()`
# constructor's bracket element type is assigned evidence (exactly as a list
# LITERAL's elements are), so a function returning that list hands its element
# kind to the caller across the call boundary.
LIST_ELEM_RETURN_SRC = (
    'def mk_f32() -> List[Float32]:\n'
    '    var l = List[Float32]()\n'
    '    l.append(1.5)\n'
    '    return l\n'
    '\n'
    'def f32():\n'
    '    var a = mk_f32()\n'
    '    return a[0]\n'
    '\n'
    'def mk_int() -> List[Int]:\n'
    '    var l = List[Int]()\n'
    '    l.append(2)\n'
    '    return l\n'
    '\n'
    'def i():\n'
    '    var a = mk_int()\n'
    '    return a[0]\n'
    '\n'
    'def mk_str() -> List[String]:\n'
    '    var l = List[String]()\n'
    '    l.append("x")\n'
    '    return l\n'
    '\n'
    'def s():\n'
    '    var a = mk_str()\n'
    '    return a[0]\n'
)


def test_part2_list_ctor_across_return_keeps_element_type():
    c = _compile(LIST_ELEM_RETURN_SRC, 'list_elem_return')
    fbody = _defn(c, 'list_elem_return_f32')
    assert 'mojo_list_get_int' not in fbody, fbody
    assert 'mojo_list_get_double' in fbody, fbody
    # An int list's element kind is the list's own per-slot evidence, so the
    # caller reads the word untyped instead of assuming the int accessor; the
    # str kind keeps its own typed read.
    ibody = _defn(c, 'list_elem_return_i')
    assert 'mojo_list_get_untyped' in ibody, ibody
    assert 'mojo_list_get_double' not in ibody, ibody
    sbody = _defn(c, 'list_elem_return_s')
    assert 'mojo_list_get_str' in sbody, sbody


# part3: float SIMD constructors keep their scalar dtype.
def test_part3_float_simd_ctor_keeps_dtype():
    body = _body(_compile(SIMD_CTOR_SRC, 'simd_ctor'), 'simd_ctor_f')
    assert 'indirect call via SubscriptExpr' not in body, body
    assert 'int64_t v;' not in body, body


SIMD_LANE_READ_SRC = (
    'def f():\n'
    '    var v = SIMD[DType.float64, 2](2.5)\n'
    '    return v[1]\n'
)
SIMD_LANE_WRITE_SRC = (
    'def f():\n'
    '    var v = SIMD[DType.float32, 4]()\n'
    '    v[2] = 1.5\n'
    '    return v[2]\n'
)


def test_part3_erased_simd_lane_access_uses_the_value():
    # `mlir.py` states the model: every SIMD[dtype, N] value is scalar-erased
    # (width 1 IS the scalar; wider lanes are not stored). A lane of the erased
    # value is therefore the value itself, and a scalar C type has no other
    # legal Mojo subscript. Before 2026-11-12 the lane read emitted
    # `_mojo_at_int64_t (double_value, i)` and the write emitted `v[2] = 1.5;`,
    # both invalid C once a float SIMD constructor started producing its scalar
    # C type, which is how test_simd/test_math failed to compile.
    body = _body(_compile(SIMD_LANE_READ_SRC, 'simd_lane_read'), 'simd_lane_read_f')
    assert '_mojo_at_' not in body, body
    wbody = _body(_compile(SIMD_LANE_WRITE_SRC, 'simd_lane_write'), 'simd_lane_write_f')
    assert '_mojo_at_' not in wbody, wbody
    assert 'v[' not in wbody, wbody
    assert 'v = ' in wbody, wbody


# part4: a float SIMD value keeps its type through a call and a return.
def test_part4_float_simd_survives_call_and_return():
    body = _body(_compile(SIMD_ARG_SRC, 'simd_arg'), 'simd_arg_f')
    assert 'indirect call via SubscriptExpr' not in body, body
    assert 'int64_t r;' not in body, body


def test_part4_container_param_keeps_element_type():
    c = _compile(P4_CONTAINER_PARAM_SRC, 'p4_container_param')
    for fn in ('p4_container_param_take', 'p4_container_param_take_fixed'):
        body = _defn(c, fn)
        assert '(MojoList * a)' in body, body
        assert 'mojo_list_get_int' not in body, body
        assert 'mojo_list_get_double' in body, body
    sbody = _defn(c, 'p4_container_param_span_take')
    assert '_mojo_at_char' not in sbody, sbody
    assert '_mojo_at_double' in sbody, sbody
    # An integer element is read through the runtime's own kind: an
    # `Array[Int, 4]` parameter is a `MojoList *` whose element kind was never
    # recorded statically, so the static int accessor is the wrong answer.
    for fn in ('p4_container_param_take_int',
               'p4_container_param_take_fixed_int'):
        body = _defn(c, fn)
        assert '(MojoList * a)' in body, body
        assert 'mojo_list_get_untyped' in body, body
        assert 'mojo_list_get_double' not in body, body


# part4-part1 (replan of part4, see bugs/mid/CODEGEN_simd_and_array_values_
# erase_to_int64-part4-part1.md): a SIMD[<float dtype>, N] parameter and
# return keep the scalar C type, and the call-result local inherits it.
def test_part4_part1_simd_param_return_keep_ctype():
    c = _compile(SIMD_SIG_SRC, 'simd_sig')
    assert 'indirect call via SubscriptExpr' not in c, c
    idbody = _defn(c, 'simd_sig_id_simd')
    idsig = idbody.splitlines()[1].strip()
    assert idsig.startswith('float ') and idsig.endswith('(float x)'), idbody
    assert re.search(r'^float \S+ \(float\);', c, re.M), c
    ubody = _defn(c, 'simd_sig_use_it')
    assert 'int64_t r;' not in ubody, ubody
    assert 'float r;' in ubody, ubody


def test_part4_part1_int_simd_is_width_true():
    # The float-dtype arm above dispatches on a FLOAT dtype; an integer SIMD
    # value resolves through the same dtype->C type table at its real width
    # (Int32 is int32_t, exactly as Int is int64_t). Only the unannotated
    # signature's return boundary widens to the int64_t word.
    c = _compile(SIMD_INT_SIG_SRC, 'simd_sig')
    idbody = _defn(c, 'simd_sig_gi')
    idsig = idbody.splitlines()[1].strip()
    assert idsig.startswith('int32_t ') and idsig.endswith('(int32_t x)'), idbody


# part5: Scalar[X] / SIMD[X, 1] resolve to the scalar C type of X. Its doc was
# deleted with the fix; the Done-when probe moved here from the open-probe
# harness.
def test_part5_scalar_annotation_resolves_to_scalar_ctype():
    gen = g.GimpleGen()
    expect = {
        'Float32': 'float',
        'Float64': 'double',
        'Scalar[Float32]': 'float',
        'SIMD[Float32, 1]': 'float',
        'Scalar[DType.float32]': 'float',
        'Scalar[Float64]': 'double',
        'Scalar[DType.float64]': 'double',
    }
    bad = {a: (gen._resolve_type(a), want) for a, want in expect.items()
           if gen._resolve_type(a) != want}
    assert not bad, 'annotation -> (got, want): %r' % (bad,)

    # A comptime local `dt` bound to a float dtype must resolve through the
    # comptime binding, not stay erased to int64_t.
    gen._comptime_vals['dt32'] = 'DType.float32'
    gen._comptime_vals['dt64'] = 'DType.float64'
    expect_ct = {
        'Scalar[dt32]': 'float',
        'SIMD[dt32, 1]': 'float',
        'Scalar[dt64]': 'double',
        'SIMD[dt64, 1]': 'double',
    }
    bad = {a: (gen._resolve_type(a), want) for a, want in expect_ct.items()
           if gen._resolve_type(a) != want}
    assert not bad, 'comptime annotation -> (got, want): %r' % (bad,)


# ---------------------------------------------------------------------------
# The probes that lived in test_codegen_erased_container_values.py while their
# parts were open. Every part has landed (each doc was deleted with its fix),
# so they are standing pins here and the registered
# `reg-codegen-erased-container-values` job runs them.
# ---------------------------------------------------------------------------

# part 1 of the 2026-11-15 replan: a module-level `alias` of a type is expanded
# wherever an annotation is resolved -- a parameter, a return, an explicitly
# annotated local, and a container's element type.
P1_ALIAS_SRC = (
    'alias F2 = SIMD[DType.float32, 2]\n'
    'alias F = Float32\n'
    'alias I2 = SIMD[DType.int32, 2]\n'
    '\n'
    'def id_simd(x: F2) -> F2:\n'
    '    return x\n'
    '\n'
    'def use_it(x: F2):\n'
    '    var r = id_simd(x)\n'
    '    return r\n'
    '\n'
    'def use_local(x: F2):\n'
    '    var r: F2 = x\n'
    '    return r\n'
    '\n'
    'def gi(x: I2) -> I2:\n'
    '    return x\n'
    '\n'
    'def arr():\n'
    '    var a = Array[F, 4](fill=0.0)\n'
    '    return a[0]\n'
)


def test_p1_alias_expands_in_annotations():
    c = _compile(P1_ALIAS_SRC, 'p1_alias')
    assert 'indirect call via SubscriptExpr' not in c, c
    idbody = _defn(c, 'p1_alias_id_simd')
    idsig = idbody.splitlines()[1].strip()
    assert idsig.startswith('float ') and idsig.endswith('(float x)'), idbody
    assert re.search(r'^float \S+ \(float\);', c, re.M), c
    ubody = _defn(c, 'p1_alias_use_it')
    assert 'int64_t r;' not in ubody and 'float r;' in ubody, ubody
    lbody = _defn(c, 'p1_alias_use_local')
    assert 'int64_t r;' not in lbody and 'float r;' in lbody, lbody
    # An integer alias feeds the same dtype table at its real width (Int32 is
    # int32_t); expansion does not turn an integer alias into a float.
    gbody = _defn(c, 'p1_alias_gi')
    gsig = gbody.splitlines()[1].strip()
    assert gsig.startswith('int32_t ') and gsig.endswith('(int32_t x)'), gbody
    abody = _defn(c, 'p1_alias_arr')
    assert 'mojo_list_get_int' not in abody, abody
    assert 'mojo_list_get_double' in abody, abody


# part 2 (alias as constructor callee): a module-level `alias` naming a
# constructible type is expanded when it is the CALLEE of a constructor call
# (`F2(1.0)`, `A4(fill=0.0)`), not only in an annotation.
P2_ALIAS_CTOR_SRC = (
    'alias F2 = SIMD[DType.float32, 2]\n'
    'alias A4 = Array[Float32, 4]\n'
    'alias I2 = SIMD[DType.int32, 2]\n'
    '\n'
    'def mk_simd():\n'
    '    var v = F2(1.0)\n'
    '    return v\n'
    '\n'
    'def mk_int():\n'
    '    var v = I2(1)\n'
    '    return v\n'
    '\n'
    'def mk_arr():\n'
    '    var a = A4(fill=0.0)\n'
    '    return a[0]\n'
)


def test_p2_alias_ctor_expands_callee():
    c = _compile(P2_ALIAS_CTOR_SRC, 'p2_alias_ctor')
    assert 'indirect call via SubscriptExpr' not in c, c
    sbody = _defn(c, 'p2_alias_ctor_mk_simd')
    assert 'int64_t v;' not in sbody and 'float v;' in sbody, sbody
    # An integer alias stays on the integer ctor arm, at its real width; the
    # int64_t word appears only at the unannotated return's widening.
    ibody = _defn(c, 'p2_alias_ctor_mk_int')
    assert 'int32_t v;' in ibody and 'int64_t v;' not in ibody, ibody
    abody = _defn(c, 'p2_alias_ctor_mk_arr')
    assert 'mojo_list_get_int' not in abody, abody
    assert 'mojo_list_append_double' in abody, abody
    assert 'mojo_list_get_double' in abody, abody


# part 3: a `comptime` name bound to a float DType resolves in a module-scope
# signature, in a function-scope annotated local, and in the dtype argument of
# a SIMD constructor.
P3_COMPTIME_SRC = (
    'comptime dt = DType.float32\n'
    '\n'
    'def id_simd(x: SIMD[dt, 2]) -> SIMD[dt, 2]:\n'
    '    return x\n'
    '\n'
    'def use_it(x: SIMD[dt, 2]):\n'
    '    var r = id_simd(x)\n'
    '    return r\n'
    '\n'
    'def mk():\n'
    '    var v = SIMD[dt, 2](1.0)\n'
    '    return v\n'
    '\n'
    'def use_local(x: SIMD[DType.float32, 2]):\n'
    '    comptime d2 = DType.float32\n'
    '    var r: SIMD[d2, 2] = id_simd(x)\n'
    '    return r\n'
    '\n'
    'comptime dt64 = DType.float64\n'
    'def id64(x: SIMD[dt64, 2]) -> SIMD[dt64, 2]:\n'
    '    return x\n'
)


def test_p3_comptime_dtype_resolves_in_all_type_positions():
    c = _compile(P3_COMPTIME_SRC, 'p3_comptime')
    idbody = _defn(c, 'p3_comptime_id_simd')
    idsig = idbody.splitlines()[1].strip()
    assert idsig.startswith('float ') and idsig.endswith('(float x)'), idbody
    assert re.search(r'^float \S+ \(float\);', c, re.M), c
    ubody = _defn(c, 'p3_comptime_use_it')
    assert 'int64_t r;' not in ubody and 'float r;' in ubody, ubody
    mbody = _defn(c, 'p3_comptime_mk')
    assert 'int64_t v;' not in mbody and 'float v;' in mbody, mbody
    lbody = _defn(c, 'p3_comptime_use_local')
    assert 'int64_t r;' not in lbody and 'float r;' in lbody, lbody
    # float64 maps to double through the same dtype table.
    dbody = _defn(c, 'p3_comptime_id64')
    dsig = dbody.splitlines()[1].strip()
    assert dsig.startswith('double ') and dsig.endswith('(double x)'), dbody


# part 1 of the 2026-11-15 replan: a float SIMD/Scalar constructor whose dtype
# is written with the SCALAR TYPE NAME (`SIMD[Float32, 4]`, `Scalar[Float32]`)
# keeps that scalar C type, the same way the `DType.float32` / `.float32` /
# `float32` spellings already do.
CTOR_DTYPE_SPELLING_SRC = (
    'def f32():\n'
    '    var v = SIMD[Float32, 4](1.5)\n'
    '    return v\n'
    '\n'
    'def f64():\n'
    '    var w = SIMD[Float64, 2](2.5)\n'
    '    return w\n'
    '\n'
    'def sc():\n'
    '    var x = Scalar[Float32](0.5)\n'
    '    return x\n'
    '\n'
    'def i32():\n'
    '    var i = SIMD[Int32, 4](1)\n'
    '    return i\n'
)


def test_ctor_dtype_spelling_simd_scalar_name_keeps_float_ctype():
    c = _compile(CTOR_DTYPE_SPELLING_SRC, 'ctor_dtype_spelling')
    assert 'indirect call via SubscriptExpr' not in c, c
    for fn, decl in (('f32', 'float v;'), ('f64', 'double w;'),
                     ('sc', 'float x;')):
        body = _defn(c, 'ctor_dtype_spelling_' + fn)
        assert decl in body, (fn, body)
        assert 'int64_t ' + decl.split()[1] not in body, (fn, body)
    # An Int32 dtype resolves to int32_t, its real width; the fix widens the
    # dtype SPELLINGS the constructor arm recognizes, it does not turn every
    # SIMD value into a float.
    ibody = _defn(c, 'ctor_dtype_spelling_i32')
    assert 'int32_t i;' in ibody, ibody


# part 3 of the 2026-11-15 replan: an unannotated function whose return value
# is a local bound to a float SIMD constructor keeps the float's scalar C type
# (a SIMD value is scalar-erased, so `float` IS the value's type). The body's
# local is already float; only the inferred SIGNATURE erases it to int64_t
# today.
SIMD_VALUE_RETURN_SRC = (
    'def mk32():\n'
    '    var v = SIMD[DType.float32, 4](1.5)\n'
    '    return v\n'
    '\n'
    'def mk64():\n'
    '    var w = SIMD[DType.float64, 2](2.5)\n'
    '    return w\n'
    '\n'
    'def mi():\n'
    '    var i = SIMD[DType.int32, 4](1)\n'
    '    return i\n'
    '\n'
    'def use():\n'
    '    var a = mk32()\n'
    '    return a\n'
)


def test_simd_value_across_return_keeps_float_ctype():
    c = _compile(SIMD_VALUE_RETURN_SRC, 'simd_value_return')
    b32 = _defn(c, 'simd_value_return_mk32')
    assert b32.splitlines()[1].strip().startswith('float '), b32
    b64 = _defn(c, 'simd_value_return_mk64')
    assert b64.splitlines()[1].strip().startswith('double '), b64
    # The caller's local inherits the same answer.
    ubody = _defn(c, 'simd_value_return_use')
    assert 'float a;' in ubody, ubody
    assert 'int64_t a;' not in ubody, ubody
    # An integer SIMD value keeps the int64_t word.
    ibody = _defn(c, 'simd_value_return_mi')
    assert ibody.splitlines()[1].strip().startswith('int64_t '), ibody


if __name__ == '__main__':
    part = sys.argv[1] if len(sys.argv) > 1 else ''
    prefix = 'test_%s_' % part if part else 'test_'
    names = sorted(n for n, f in list(globals().items())
                   if n.startswith(prefix) and callable(f))
    if not names:
        sys.exit('no test named with prefix %r' % prefix)
    for name in names:
        globals()[name]()
        print('ok', name)
    print('all tests passed')
