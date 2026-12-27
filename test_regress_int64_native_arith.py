#!/usr/bin/env python3
"""Regression for BUG-2026-035 (game tree): plain integer arithmetic lowered
through the dynamic boxed-word ops.

Two codegen changes, one soundness rule each:

1. CONSTANT FOLDING (`_lower_binary`): an arithmetic expression whose
   operands are all compile-time ints (`N - 1` over a comptime binding,
   `5 + 3 * 2`, `2 ** 62`) becomes one literal — folded by the shared
   `eval_const_int`, and DECLINED when the value leaves int64 (`3 ** 40`,
   `2 ** 63`), which must keep the bignum producers (arbitrary-precision
   stages 1-2: flow/19's `3 ** 40 % 1000` printed 185 when a fold truncated
   it).

2. FIXED-WIDTH-EVIDENCED NATIVE ARITHMETIC (`_lower_binary_tail`): `+ - *`
   on two operands PROVEN to be plain int64 words — a compile-time constant
   that fits, or a fixed-width-dtype-annotated parameter (`Int64` etc.)
   uncontradicted by the call-site tables — emits native C instead of
   `mojo_add_words`/`mojo_sub_words`/`mojo_mul_word`. The unbounded rule is
   untouched for every unproven site: an unannotated `x = x * 3` loop still
   boxes on overflow (flow/20), because its literal-initialized `x` is
   statically indistinguishable from a fast counter — the annotation is the
   contract.

Each case asserts the emitted shape (dump) AND the computed value (build +
run), so a fold that truncates or a native op on a bignum fails loudly.
"""
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, 'fire.py')

# (name, source, expected stdout, dump-must-contain, dump-must-NOT-contain)
CASES = [
    ("comptime_fold", '''\
comptime N: Int = 8192

def f(a: Int64, b: Int64) -> Int64:
    return Int64(a & (N - 1))

def main():
    print(f(8192, 0))
    print(N - 1)
''',
     '0\n8191\n', ['8191LL'], ['mojo_sub_words']),
    ("literal_fold", '''\
def main():
    var x = 5 + 3 * 2
    print(x)
''',
     '11\n', ['11LL'], ['mojo_add_words', 'mojo_mul_word']),
    ("annotated_param_native", '''\
def f(a: Int64, b: Int64) -> Int64:
    return a + b

def g(a: Int64, b: Int64) -> Int64:
    return a * b - 1

def main():
    print(f(2, 3))
    print(g(4, 5))
''',
     '5\n19\n', ['_t1 = a + b'], ['mojo_add_words', 'mojo_mul_word']),
    # The unbounded rule MUST survive: a literal-initialized local looping
    # past 2**63 still boxes (flow/20's shape), and a too-large constant
    # fold is declined, not truncated. (`3 ** 40 % 1000` folds to 801 —
    # the compiler is Python, the intermediate is exact there; the FIT
    # check guards the emitted literal, and `2 ** 63` declines to the
    # bignum producer.)
    ("unbounded_loop_survives", '''\
def main():
    x = 1
    for _ in range(40):
        x = x * 3
    print(x)
    print(3 ** 40 % 1000)
    print(2 ** 63)
    print(2 ** 62 + 2 ** 61)
''',
     '12157665459056928801\n801\n9223372036854775808\n'
     '6917529027641081856\n',
     ['mojo_ipow'],
     []),
    # No evidence -> the dynamic op stays (unannotated params).
    ("unannotated_param_dynamic", '''\
def f(a, b):
    return a + b

def main():
    print(f(2, 3))
''',
     '5\n', ['mojo_add_words'], []),
    # One side evidenced, one not -> the dynamic op stays.
    ("mixed_operand_dynamic", '''\
def f(a: Int64, b) -> Int64:
    return a + b

def main():
    print(f(2, 3))
''',
     '5\n', ['mojo_add_words'], []),
    # An Int64-annotated parameter beside a comptime constant is native.
    ("param_times_comptime", '''\
comptime STRIDE: Int = 16

def f(a: Int64, b: Int64) -> Int64:
    return a * STRIDE

def main():
    print(f(3, 0))
''',
     '48\n', ['a * '], ['mojo_mul_word']),
    # --- residual D: local/cast provenance -------------------------------
    # case16's chain: a local bound from an fw temp is itself fw, so the
    # whole chain lowers native.
    ("local_provenance_chain", '''\
def f(a: Int64, b: Int64) -> Int64:
    var x = a + 1
    var y = x * 2
    return y - b

def main():
    print(f(4, 1))
''',
     '9\n', ['a + '], ['mojo_add_words', 'mojo_mul_word', 'mojo_sub_words']),
    # The game's `_idx_slot` shape: the parameter-seeded `h` stays native
    # across loop iterations (the `&` result re-asserts it at the store
    # hook); the literal-initialized counter `i` keeps the helper — that
    # IS flow/20's shape and the unbounded rule owns it.
    ("loop_carried_fw_local", '''\
comptime MASK: Int = 8191

def idx_slot(chunk_key: Int64) -> Int64:
    var h = Int(Int64(chunk_key) & MASK)
    var i = 0
    while i < 16:
        h = (h + 1) & MASK
        i = i + 1
    return Int64(h)

def main():
    print(idx_slot(1695))
''',
     '1711\n', ['h + '], []),
    # An annotation-seeded local (Int64 — the fixed-width dtype; bare `Int`
    # is the interpreter's UNBOUNDED Python-style int and deliberately stays
    # on the helper, pinned by test_gimple's comptime_for_int_list case):
    # `var s: Int64 = 0` seeds provenance, so `s + i` is native.
    ("annotated_local_seed", '''\
def foo() -> Int64:
    var s: Int64 = 0
    comptime for i in [1, 2, 3]:
        s = s + i
    return Int64(s)

def main():
    print(foo())
''',
     '6\n', ['s + i'], ['mojo_add_words']),
    # SOUNDNESS: an fw local REBOUND to a bignum loses provenance (the
    # store hook's discard) — the next add goes through the helper and the
    # bignum answers. If the mark stuck, this is native arithmetic on a box
    # pointer: garbage or a crash.
    ("fw_local_rebound_to_bignum", '''\
def f(a: Int64) -> Int64:
    var x = a + 1
    x = 2 ** 100
    return x + 1

def main():
    print(f(1))
''',
     '1267650600228229401496703205377\n', [], []),
    # SOUNDNESS: a bignum assigned INSIDE a block discards the fw mark
    # permanently (the value lands in the same slot; the central
    # `_write_dest` discard covers it).
    ("block_assign_discards_fw", '''\
def f(a: Int64, c: Bool) -> Int64:
    var m = a + 1
    if c:
        m = 2 ** 100
    return m + 1

def main():
    print(f(1, True))
''',
     '1267650600228229401496703205377\n', [], []),
    # --- residual B: literal-divisor floor div/mod ------------------------
    # All four sign combinations, values AND the emitted shape: the
    # helper (box probes + runtime zero-check) is gone for this shape.
    ("literal_divisor_divmod", '''\
def fdiv(a: Int64) -> Int64:
    return a // 7

def fmod(a: Int64) -> Int64:
    return a % 7

def ndiv(a: Int64) -> Int64:
    return a // -7

def nmod(a: Int64) -> Int64:
    return a % -7

def main():
    print(fdiv(-17), fmod(-17))
    print(ndiv(-17), nmod(-17))
    print(fdiv(17), fmod(17))
    print(ndiv(17), nmod(17))
''',
     '-3 4\n2 -3\n2 3\n-3 -4\n',
     [], ['__mojo_floordiv', '__mojo_floormod']),
    # A zero divisor keeps the helper (it RAISES; native `/0` traps) and a
    # non-literal divisor keeps it (the runtime zero-check is needed).
    ("helper_divisor_shapes_kept", '''\
def z(a: Int64, b: Int64) -> Int64:
    return a // b

def main():
    print(z(-17, 5))
    print(z(17, 5))
''',
     '-4\n3\n', ['mojo_floordiv'], []),
    # SOUNDNESS (the contract rule): a FOLD-derived constant initializer
    # must NOT seed fw provenance into a mutable local — a constant is a
    # value, not a contract. `var x = 1 + 2` then a `x = x * 3` loop must
    # still box on overflow (3^41 = 36472996377170786403, past int64);
    # without the rule the loop's multiply goes native and wraps to
    # -420491770248316829.
    ("const_expr_init_not_fw", '''\
def f() -> Int64:
    var x = 1 + 2
    var i = 0
    while i < 40:
        x = x * 3
        i = i + 1
    return x

def main():
    print(f())
''',
     '36472996377170786403\n', [], []),
    # Nested def lifted INSIDE a block, with a bignum-holding parent local:
    # the whole shape must answer the bignum (2**100 + 1), not garbage and
    # not a wrap — the parent's `m` carries no fw provenance (a bignum
    # store), the inner def's own fw stores die with its function state,
    # and the parent's post-block `m + 1` goes through the helper. (The
    # frame-ownership guard in `_fw_note_vardecl` is defense-in-depth for
    # this invariant: measured, a nested def's body lowers with the parent's
    # block frames already closed — deferred lifting — so the guard is
    # currently unreachable from this shape, but it keeps the record/restore
    # pair correct if lift timing ever changes.)
    ("nested_def_block_frame_ownership", '''\
def f(c: Bool) -> Int64:
    m = 2 ** 100
    if c:
        def inner(q: Int64) -> Int64:
            m = q + 1
            var m: Int = 5
            return Int64(m)
        inner(1)
    return m + 1

def main():
    print(f(True))
    print(f(False))
''',
     '1267650600228229401496703205377\n1267650600228229401496703205377\n',
     [], []),
    # --- shift/div-mod overflow gap, fixed 2026-12-06 ----------------------
    # The shapes that answered WRONG with exit 0: native C `<<` (signed
    # shift overflow is UB; a count >= 64 is hardware-masked — x86 printed
    # 1 for `1 << 64`) and the INT64_MIN / -1 and % -1 UB divisions. They
    # now route through the kind-dispatched shift helpers and the guarded
    # __mojo_floordiv/__mojo_floormod, and two runtime defects found en
    # route are pinned here too: `_bi_to_i64`'s uint64-wraparound guard
    # (print(2 ** 64) printed 0) and `mojo_box_int` unwrapping an 'I' box
    # to its limb-vector pointer (2 ** 200 >> 100 shifted the ADDRESS and
    # printed 0). INT64_MIN is spelled (-9223372036854775807 - 1): the bare
    # literal wraps at parse time in both engines (fixed).
    ("unbounded_shifts_and_div_m1", '''\
def main():
    print(1 << 63)
    print(1 << 64)
    print((-9223372036854775807 - 1) // -1)
    print((-9223372036854775807 - 1) % -1)
    print((-9223372036854775807 - 1) >> 64)
    print(9223372036854775807 >> 64)
    n = 63
    print(1 << n)
    m = 64
    print(1 << m)
    print(2 ** 200 >> 100)
    print(2 ** 64)
''',
     '9223372036854775808\n18446744073709551616\n9223372036854775808\n0\n'
     '-1\n0\n9223372036854775808\n18446744073709551616\n'
     '1267650600228229401496703205376\n18446744073709551616\n',
     ['mojo_shl_word', 'mojo_sar_word'], []),
    # Reusing an unbounded operand after a shift/div-mod, fixed 2026-12-07:
    # the shift/divmod helpers freed the box's OWN limb vector after reading
    # it (`_bi_of_word` borrows the 'I' vector), so the second shift of the
    # same box crashed with "pointer being freed was not allocated" — the
    # helper then reads freed limbs. They now free only what they own, the
    # same rule mojo_add_words already used (`_bi_word_is_big` marks the
    # borrowed 'I' case). Pinned by reusing the operand: the old code could
    # not survive a second `x >> 100` on the same box.
    ("unbounded_shift_reuse", '''\
def main():
    x = 2 ** 200
    print(x >> 100)
    print(x >> 100)
    print(x & 1)
    print(x ^ x)
    print(x // (2 ** 100))
    print(x // (2 ** 100))
    print(x % 7)
    print(x % 7)
    y = x >> 100
    print(y >> 50)
    print(y >> 50)
''',
     '1267650600228229401496703205376\n1267650600228229401496703205376\n0\n0\n'
     '1267650600228229401496703205376\n1267650600228229401496703205376\n4\n4\n'
     '1125899906842624\n1125899906842624\n',
     ['mojo_sar_word', 'mojo_floordiv_word', 'mojo_mod_word'], []),
    # --- the floor-div/mod SIGN RULE, both word arms (fixed 2026-12-16) -----
    # The pydiff-ratchet red at e14037b1ad: flow/19's loop binds its targets
    # through the tagged list reads, so `//`/`%` route to
    # mojo_floordiv_word/mojo_mod_word, and their plain-int arms carried the
    # guard `x >= 0 || y < 0 || x % y == 0` -- which SKIPS the floor
    # correction for a POSITIVE dividend over a NEGATIVE divisor, answering
    # C's truncation: 7 // -2 printed -3 and 7 % -2 printed 1 where CPython
    # answers -4 and -1. The guard is now the sign-differ test
    # __mojo_floordiv already uses (`(x ^ y) < 0`). The shape is flow/19's
    # own: list-of-pairs loop, VARIABLE divisor (a literal divisor would take
    # the _fw_lit_divmod inline path, which was already correct).
    ("word_floordiv_mod_plain_arm_sign_rule", '''\
def main():
    pairs = [(7, 2), (-7, 2), (7, -2), (-7, -2), (0, 5), (-1, 3)]
    for a, b in pairs:
        print(a, b, a // b, a % b)
''',
     '7 2 3 1\n-7 2 -4 1\n7 -2 -4 -1\n-7 -2 3 -1\n0 5 0 0\n-1 3 -1 2\n',
     ['mojo_floordiv_word', 'mojo_mod_word'], []),
    # The SAME contract on the bignum arm, found while fixing the plain one:
    # _bi_divmod gave the remainder the DIVISOR's sign up front and then the
    # floor adjustment added b on top -- double-counted. (2**200) % -7
    # answered -11 and (-2**200) % 7 answered 11; CPython answers -3 and 3.
    # r now carries the DIVIDEND's sign (the truncated C remainder), so the
    # adjustment's r + b lands on the divisor's sign, the floor rule. The
    # quotients were already right; the pins check both halves.
    ("word_floordiv_bignum_mixed_sign_remainders", '''\
def main():
    x = 2 ** 200
    print(x // -7, x % -7)
    y = 0 - x
    print(y // 7, y % 7)
    print(x // 7, x % 7)
    print(y // -7, y % -7)
''',
     '-229562577751284325077423156048737514646028999111827547900197 -3\n'
     '-229562577751284325077423156048737514646028999111827547900197 3\n'
     '229562577751284325077423156048737514646028999111827547900196 4\n'
     '229562577751284325077423156048737514646028999111827547900196 -4\n',
     ['mojo_floordiv_word', 'mojo_mod_word', 'mojo_ipow'], []),
    # The fw CONTRACT: an Int64-annotated parameter keeps NATIVE C on a
    # shift — wrapping is the dtype's semantics there (the same rule `+ - *`
    # follows; real Mojo refuses an out-of-dtype value at the call site),
    # so `1 << 63` answers INT64_MIN on an annotated param and 2**63
    # unannotated. A constant is a value, not a contract: the count `63`
    # alone never qualifies a site (allow_const=False).
    ("fw_shift_contract", '''\
def shl(a: Int64) -> Int64:
    return a << 63

def shr(a: Int64) -> Int64:
    return a >> 2

def main():
    print(shl(1))
    print(shl(-9223372036854775807))
    print(shr(8))
''',
     '-9223372036854775808\n-9223372036854775808\n2\n',
     ['a << ', 'a >> '], ['mojo_shl_word', 'mojo_sar_word']),
    # --- bitwise `& | ^ ~`, the compiled path (fixed 2026-12-07, f0556ffb3) -----
    # CONTRACT: an Int64-annotated parameter keeps NATIVE C on the bitwise
    # operators too — the same rule as `+ - *` and the shifts (wrapping is
    # the dtype's semantics; a contract word is never an 'I' box). The
    # may-be-box routing must not drag a typed operand to the helper. The
    # `|` here is between two typed operands, so it stays native too; the
    # `+` case that would make its operand may-be-box is a separate shape
    # (it legitimately routes, see the `|` in the mixed case below).
    ("bitwise_annotated_param_native", '''\
def f(a: Int64, b: Int64) -> Int64:
    return (a & 255) | (b ^ 0xFF)

def g(a: Int64) -> Int64:
    return ~(a & 0xF)

def main():
    print(f(5, 7))
    print(g(5))
''',
     '253\n-6\n',
     ['_t2 = a & _t1', '_t4 = b ^ _t3', '_t5 = _t2 | _t4', '_t3 = ~_t2'],
     ['mojo_and_word', 'mojo_or_word', 'mojo_xor_word', 'mojo_bnot_word']),
    # The bug: an 'I' operand is the limb vector POINTER to native C, so the
    # measured shapes must route to the kind-dispatched helpers (and answer
    # exactly, exit 0). Negative operands exercise the infinite two's
    # complement sign extension; `~` is `~x == -x - 1`, not `~pointer`.
    ("bitwise_bignum_routes", '''\
def main():
    print((2 ** 100) & 255)
    print((2 ** 100) | 1)
    print((2 ** 100) ^ 255)
    print(~(2 ** 64))
    print(~(2 ** 100))
    print(-2 & 255)
    print(-1 | 0)
    print(-1 ^ -1)
    print(~( -(2 ** 64) ))
    print((2 ** 100) & (2 ** 100 - 1))
    print(-(2 ** 100) & 255)
    print((2 ** 100) ^ -1)
''',
     '0\n1267650600228229401496703205377\n1267650600228229401496703205631\n'
     '-18446744073709551617\n-1267650600228229401496703205377\n'
     '254\n-1\n0\n18446744073709551615\n'
     '0\n0\n-1267650600228229401496703205377\n',
     ['mojo_and_word', 'mojo_or_word', 'mojo_xor_word', 'mojo_bnot_word'], []),
    # Small plain operands stay on the native fast path (the routing keys on
    # the box/dyn fact, not on the operator being bitwise).
    ("bitwise_plain_local_native", '''\
def main():
    x = 12
    y = 10
    print(x & y)
    print(x | y)
    print(x ^ y)
    print(~x)
''',
     '8\n14\n6\n-13\n', ['x & ', 'x | ', 'x ^ ', '~x'],
     ['mojo_and_word', 'mojo_or_word', 'mojo_xor_word', 'mojo_bnot_word']),
    # The coercion the marking exposed: a may-be-box word beside a bitwise op
    # is read as its integer via `mojo_box_int` — and the int-side test must
    # be the WHOLE int family (`_SCALAR_INT_TYPES`). std/collections/string's
    # `_toggle_ascii_case` (`return char ^ (1 << 5)`) is the real shape: the
    # shift result is marked may-be-box, `UInt8` is an int to Python, and the
    # old `is_int_word` (exactly int/int64_t) test fell through to
    # `mojo_box_double` and emitted `double ^ double` — a gcc invalid operand
    # that failed stdlib-syntax AND stdlib-dylib on the real file. The
    # routing now answers this shape with the kind-dispatched
    # `mojo_xor_word` (which handles the shift's box and the UInt8 word
    # between them) instead of a `mojo_box_int` coercion; the pin is the
    # helper and the absence of the double read, not the old spelling.
    ("narrow_bitwise_shift_coercion", '''\
def toggle(char: UInt8) -> UInt8:
    return char ^ (1 << 5)

def main():
    print(toggle(65))
    print(toggle(97))
''',
     '97\n65\n', ['mojo_xor_word', 'mojo_shl_word'], ['mojo_box_double']),
    # --- bignum ordering comparisons (cmp-order fix, 2026-12-06) -------------
    # `2 ** 100 > 2 ** 99` compared the two 'I' box POINTERS as integers
    # (heap-address order, exit 0). The comparison tail routes may-be-box
    # orderings through `mojo_cmp_ord` — exact limb ordering, NaN False for
    # all four operators, exact bigint-vs-double — and min/max's INT fold,
    # the same gap at a second site, rides the same helper. The list-form
    # min/max and sorted() are a filed residual (the runtime's
    # sort/extreme comparisons), not pinned here.
    ("bignum_order_cmp", '''\
def main():
    print(2 ** 100 > 2 ** 99)
    print(2 ** 100 < 2 ** 99)
    x = (-2) ** 101
    print(x < 0)
    print(min(2 ** 100, 2 ** 99))
    print(max(-2 ** 100, -5))
''',
     'True\nFalse\nTrue\n633825300114114700748351602688\n-5\n',
     ['mojo_cmp_ord'], []),
    # --- bignum through an UNANNOTATED PARAMETER -------------------------
    # `cmp2(-2 ** 100, 5)` compared the two words NATIVELY inside cmp2: the
    # 'I' box arriving in the parameter slot was never marked may-be-box
    # (both arguments classify as plain scalars), so the ordering gate
    # never fired and the comparison answered by the box's heap ADDRESS
    # (exit 0) — while arithmetic through `mojo_mul_word` stayed exact.
    # The call-site evidence pass marks such a parameter boxed (free
    # function, method and keyword shapes alike), a FORWARDING call keeps
    # the box verbatim instead of `mojo_unbox_plain`-ing it to its low
    # 64 bits, and the small-int call beside the big one still answers on
    # the plain word.
    ("bignum_param_order_cmp", '''\
def cmp2(a, b):
    return a < b


def ge0(a):
    return a >= 0


def hole(a):
    if a > 100:
        a = 5
    return a * 2


def fwd(a):
    return cmp2(a, 5)


def kw(a=1):
    return a < 0


struct Box:
    def lt(self, other):
        return other < 5


def main():
    print(cmp2(-2 ** 100, 5))
    print(cmp2(5, -2 ** 100))
    print(ge0(-2 ** 100))
    print(ge0(2 ** 100))
    print(hole(-2 ** 100))
    print(hole(4))
    print(fwd(-2 ** 100))
    print(fwd(3))
    print(Box().lt(-2 ** 100))
    print(Box().lt(3))
    print(kw(a=-2 ** 100))
    print(kw(a=7))
''',
     'True\nFalse\nFalse\nTrue\n-2535301200456458802993406410752\n8\n'
     'True\nTrue\nTrue\nTrue\nTrue\nFalse\n',
     ['mojo_cmp_ord'], []),
    # --- int-vs-float ordering: operand order must survive the exact
    # comparison routing (the int-float operand-swap bug). The exact
    # int-vs-float arm swapped a double-left comparison to int-first
    # without flipping the operator, and mojo_cmp_ord's 'd' arm computed
    # int OP double regardless of which side the double box was on, so
    # every double-left ordering answered inverted (`1e-9 > 0` False,
    # `[v for v in values if v < 0]` kept the positives). The rows cover
    # all four ordering ops in both orders, decisive / equal / outside
    # +-2**53 values, the measured corpus shapes, a may-be-box double
    # rebound to a container (the runtime 'd' arm via the may-be-box
    # ordering arm), and boxed equality against a double (the
    # box-vs-box slow path).
    ("int_float_cmp_operand_order", '''\
def first_negative(items):
    for i in range(len(items)):
        if items[i] < 0:
            return i
    return -1


def rebound_len():
    q = 2.5
    if q > 1:
        q = [1, 2]
    return len(q)


def main():
    print(1e-9 > 0)
    print(2.5 < 3)
    print(2.5 <= 2)
    print(3.5 > 4)
    print(3.5 >= 4)
    print(0.5 < 0)
    print(-0.5 < 0)
    print(-0.5 >= 0)
    print(0 < 1e-9)
    print(3 > 2.5)
    print(2 > 3.5)
    print(4 <= 3.5)
    print(2.0 < 2)
    print(2.0 <= 2)
    print(2.0 > 2)
    print(2.0 >= 2)
    print(2 < 2.0)
    print(2 <= 2.0)
    print(2 > 2.0)
    print(2 >= 2.0)
    print(9007199254740993 > 9007199254740992.0)
    print(9007199254740992.0 < 9007199254740993)
    print(9007199254740993 <= 9007199254740992.0)
    print(9007199254740992.0 >= 9007199254740993)
    print(9007199254740993 == 9007199254740992.0)
    print(9007199254740992.0 == 9007199254740993)
    print(9007199254740992 == 9007199254740992.0)
    print(-9007199254740993 < -9007199254740992.0)
    print(9007199254740992.0 > 9007199254740993)
    print(-9007199254740992.0 > -9007199254740993)
    values = [0, -1, 1, 255, -1000, 10 ** 20]
    print([v for v in values if v < 0])
    print([v for v in values if v > 0])
    print(first_negative([3, 0, -2, -9]))
    print(rebound_len())
    mixed = [2, 2.5]
    print(2.5 > mixed[0])
    print(2.5 < mixed[0])
    print(mixed[0] < 2.5)
    print(mixed[1] > 2)
    vals = [9007199254740993, 9007199254740992.0]
    print(vals[0] == vals[1])
    print(vals[1] == vals[0])
    print(vals[0] > vals[1])
    print(vals[1] < vals[0])
    print(vals[0] == 9007199254740992.0)
    print(9007199254740992.0 == vals[0])


main()
''',
     'True\nTrue\nFalse\nFalse\nFalse\nFalse\nTrue\nFalse\nTrue\nTrue\n'
     'False\nFalse\nFalse\nTrue\nFalse\nTrue\nFalse\nTrue\nFalse\nTrue\n'
     'True\nTrue\nFalse\nFalse\nFalse\nFalse\nTrue\nTrue\nFalse\nTrue\n'
     '[-1, -1000]\n[1, 255, 100000000000000000000]\n2\n2\n'
     'True\nFalse\nTrue\nTrue\nFalse\nFalse\nTrue\nTrue\nFalse\nFalse\n',
     ['mojo_cmp_ord'], []),
    # A live-row slot read is MAYBE-NONE (a None box for a None slot, a raw
    # word for an int slot): the exact ordering arm must admit it, and must
    # answer a None slot with the TypeError CPython raises, not a compare
    # against 0. The first two rows are the same mixed-list shape the
    # int-float case pins (2**53 + 1 vs 2.0**53, exact ordering), and the
    # third pins the equality arm's boxed-double compare against the same
    # slot read (rounding the int slot answered True). The two caught rows
    # pin the MESSAGE, not just the type: CPython's ORDERING wording
    # ('<' not supported between instances of 'NoneType' and 'int'), in both
    # operand orders -- the None guard used to answer the arithmetic wording
    # ("unsupported operand type(s) for <: ...") for these comparisons. The
    # `str(e)` is the BARE detail, exactly as CPython's: the runtime
    # stores the detail without its class-name prefix (the prefix lives
    # only in the uncaught "Unhandled exception: TypeError: ..." form,
    # rebuilt from the exception tag by the printer in `mojo_raise`).
    ("maybe_none_slot_ordering", '''\
def main():
    vals = [9007199254740993, 9007199254740992.0, None]
    print(vals[0] > vals[1])
    print(vals[1] < vals[0])
    print(vals[0] == 9007199254740992.0)
    try:
        print(vals[2] < 1)
    except TypeError as e:
        print(str(e))
    try:
        print(1 <= vals[2])
    except TypeError as e:
        print(str(e))


main()
''',
     "True\nTrue\nFalse\n"
     "'<' not supported between instances of 'NoneType' and 'int'\n"
     "'<=' not supported between instances of 'int' and 'NoneType'\n",
     ['mojo_cmp_ord'], []),
    # --- single-store constant locals (the 2026-12-07 fix):
    # a local whose ONLY store in the function is its
    # declaration (or first straight-line assign) IS that constant
    # everywhere, so it seeds fw provenance and the arithmetic goes native.
    # The contract rule is enforced BY the census (boundnames'
    # single_store_names), not bypassed: the forbidding shape is
    # `const_expr_init_not_fw` above (var + reassigning loop = two stores,
    # still boxes), and the three no-seed rows below pin the disqualifiers.
    ("single_store_const_vardecl", '''\
comptime STRIDE: Int = 16

def case04(a: Int64, b: Int64) -> Int64:
    var m = STRIDE
    return Int64(a * m)

def case05(a: Int64, b: Int64) -> Int64:
    var x = 5 + 3 * 2
    return Int64(x) + b

def case04b(a: Int64) -> Int64:
    m = STRIDE
    return Int64(a * m)

def main():
    print(case04(3, 0))
    print(case05(2, 7))
    print(case04b(3))
''',
     '48\n18\n48\n', ['a * m'], ['mojo_mul_word', 'mojo_add_words']),
    # Hole 1 (nested bodies): a store inside a nested def counts against the
    # outer name — fire's current semantics make that store an inner local
    # (the value proves the outer m survives at 16: 5*16=80, matching the
    # interpreter and CPython), but the census is conservative over EVERY
    # nested store: a captured write must disqualify, and so must the
    # over-count of a same-named inner local.
    ("single_store_nested_write_no_seed", '''\
def outer(a: Int64) -> Int64:
    var m = 16
    def inner(q: Int64) -> Int64:
        m = q + 1
        return Int64(m)
    inner(1)
    return Int64(a * m)

def main():
    print(outer(5))
''',
     '80\n', ['mojo_mul_word'], []),
    # Hole 2 (re-declaration): a block-scoped `var` shadow is a second store
    # of the name — the outer m keeps no seed (both reads go through the
    # helpers: 3+5 and -1*16).
    ("single_store_block_shadow_no_seed", '''\
def f(a: Int64) -> Int64:
    var m = 16
    if a > 0:
        var m = 5
        return Int64(a + m)
    return Int64(a * m)

def main():
    print(f(3))
    print(f(-1))
''',
     '8\n-16\n', ['mojo_mul_word', 'mojo_add_words'], []),
    # Expression-position bindings disqualify whatever the statement count
    # says (the census's second accumulator): a walrus rebinds for real
    # (m = 16, so 2*16), a comprehension target is the documented
    # current-scope leak — neither may seed.
    ("single_store_expr_bound_no_seed", '''\
comptime STRIDE: Int = 16

def wshape(a: Int64) -> Int64:
    var m = 1
    q = (m := STRIDE)
    return Int64(a * m)

def cshape(a: Int64) -> Int64:
    var m = 1
    q = [m for m in [5]]
    return Int64(a * m)

def main():
    print(wshape(2))
    print(cshape(2))
''',
     '32\n2\n', ['mojo_mul_word'], []),
    # --- module-global provenance (CODEGEN_fw_provenance_module_globals) --
    # An ANNOTATED fixed-width module global whose every write in the
    # module is fw-preserving goes native on read-modify-write: the
    # annotation is the contract (option (a) of the bug doc), decided by
    # a whole-module scan before any body lowers — not by lowering order.
    ("annotated_global_native", '''\
var g_int: Int64 = 0

def bump(a: Int64, b: Int64) -> Int64:
    g_int = g_int + 1
    return g_int

def main():
    print(bump(1, 2))
    print(bump(1, 2))
    print(g_int)
''',
     '1\n2\n2\n', ['_root_globals.g_int'], ['mojo_add_words', 'mojo_box_word']),
    # Order independence: the seed declaration AFTER the reader in source
    # still qualifies it (the scan is whole-module, before any body
    # lowers) — the property a lowering-order discard could never give.
    ("annotated_global_seed_after_def", '''\
def bump() -> Int64:
    g_int = g_int + 1
    return g_int

var g_int: Int64 = 41

def main():
    print(bump())
''',
     '42\n', [], ['mojo_add_words']),
    # The contract wraps: Int64 overflow on the global is the dtype's
    # semantics, exactly like an annotated parameter.
    ("annotated_global_wraps", '''\
var g_int: Int64 = 9223372036854775807

def bump() -> Int64:
    g_int = g_int + 1
    return g_int

def main():
    print(bump())
''',
     '-9223372036854775808\n', [], ['mojo_add_words']),
    # `+=` on the annotated global goes native too (the augassign reads
    # through the same global window).
    ("annotated_global_augassign_native", '''\
var g_int: Int64 = 40

def bump() -> Int64:
    g_int += 2
    return g_int

def main():
    print(bump())
''',
     '42\n', [], ['mojo_add_words']),
    # SOUNDNESS: a bignum store from a DIFFERENT function (the
    # BUG-2026-018 bare-name shape) disqualifies the global module-wide —
    # the reader's native add must not survive it, so the reader's add stays
    # dynamic (mojo_add_words, the must-have below). The store itself is a
    # bare-name, WRITE-ONLY binding with no `global` declaration, so it binds
    # a LOCAL and never reaches the globals struct (CPython / fire.py
    # semantics: a first-binding write-only assign is a local, pinned by
    # test_codegen_local_assign_writes_through.py); the global stays 0, so the
    # reader answers 0 + 1 = 1 through the dynamic add. CPython itself raises
    # UnboundLocalError on this shape (the reader assigns before it reads), so
    # the bignum is never a printable answer here. The writer is defined FIRST;
    # the scan's order-independence is what makes the reverse order equally
    # sound. The reader-first spelling below declares `global`, so ITS store
    # DOES land on the global and prints the bignum — the two cases differ
    # exactly in the `global` declaration, not in the value's size
    # (`annotated_global_bignum_reader_first`).
    ("annotated_global_bignum_other_fn", '''\
var g_int: Int64 = 0

def poison():
    g_int = 2 ** 100

def bump() -> Int64:
    g_int = g_int + 1
    return g_int

def main():
    poison()
    print(bump())
''',
     '1\n', ['mojo_add_words'], []),
    # SOUNDNESS, the declared-`global` spelling AND reader-first source
    # order: the scan sees the poison write before ANY body lowers, so
    # the earlier-written reader still goes through the helper.
    ("annotated_global_bignum_reader_first", '''\
var g_int: Int64 = 0

def bump() -> Int64:
    g_int = g_int + 1
    return g_int

def poison():
    global g_int
    g_int = 2 ** 100

def main():
    poison()
    print(bump())
''',
     '1267650600228229401496703205377\n', ['mojo_add_words'], []),
    # Corpus case26 AS WRITTEN (unannotated `g_int = 0`) never seeds fw
    # provenance — no annotation, no contract — until the module-wide
    # single-write analysis (option (b)) lands. Pinned by VALUE here: in
    # this standalone context the field types as C `int`, so the add
    # rides the pre-existing plain-C-int arm with or without this fix
    # (measured on pristine master: `_t2 = _t1 + 1`); the doc's
    # stays-dynamic measurement is the corpus context's int64_t field,
    # where the helper answers. What must NOT happen either way is a
    # qualification: the annotated cases above fail on the pre-fix tree,
    # this one passes on both.
    ("unannotated_global_stays_dynamic", '''\
g_int = 0

def case26(a: Int64, b: Int64) -> Int64:
    g_int = g_int + 1
    return g_int

def main():
    print(case26(1, 2))
    print(case26(1, 2))
''',
     '1\n2\n', [], []),
    # A same-named LOCAL shadow must not read as the global (the read
    # plan's ownership gate): the shadow's own annotated-local provenance
    # answers for it, the global keeps its own, and neither leaks.
    ("annotated_global_shadowed_local", '''\
var g_int: Int64 = 10

def bump() -> Int64:
    g_int = g_int + 1
    return g_int

def shadow() -> Int64:
    var g_int: Int64 = 5
    g_int = g_int + 1
    return g_int

def main():
    print(shadow())
    print(bump())
''',
     '6\n11\n', [], ['mojo_add_words']),
    # --- call-result provenance (CODEGEN_fw_provenance_call_returns) ----------
    # The corpus case29 shape: the OUTER `+` of two calls to an `-> Int64`
    # callee whose every return is fw (`x + y` over fw parameters) is native.
    # Only the outer add is at issue, so the row pins "no dynamic add" in the
    # function body; the value pins the arithmetic (3+4)+(4+4).
    ("call_result_fw_native", '''\
def _helper(x: Int64, y: Int64) -> Int64:
    return x + y

def case29_nested_calls(a: Int64, b: Int64) -> Int64:
    return _helper(a, b) + _helper(a + 1, b)

def main():
    print(case29_nested_calls(3, 4))
''',
     '15\n', [], ['mojo_add_words']),
    # SOUNDNESS: the annotation alone is not trusted. `bigret` is annotated
    # `-> Int64` but returns `a + z` where `z` is an unbounded local that grew
    # past 2**63 (a box handle), so it must NOT be registered and the caller's
    # add stays dynamic. Without that the caller would add two box handles
    # natively and print garbage. The caller is unannotated so its own result
    # is not wrapped to int64: the expected value is the exact bignum sum.
    ("call_result_bignum_callee_dynamic", '''\
def bigret(a: Int64) -> Int64:
    var z = 1
    for _ in range(40):
        z = z * 3
    return a + z

def callbig(a: Int64):
    return bigret(a) + bigret(a)

def main():
    print(callbig(5))
''',
     '24315330918113857612\n', ['mojo_add_words'], []),
    # A call-result operand from a method on `self`: the registry key is
    # `Struct_method`, the same key the return-annotation tables use.
    ("call_result_method_native", '''\
struct Acc:
    var k: Int64

    def __init__(out self, k: Int64):
        self.k = k

    def step(self, a: Int64) -> Int64:
        return a + 1

    def twice(self, a: Int64) -> Int64:
        return self.step(a) + self.step(a + 1)

def main():
    var s = Acc(10)
    print(s.twice(1))
''',
     '5\n', [], ['mojo_add_words']),
    # --- BUG CODEGEN_fw_provenance_struct_fields: struct-field reads --------
    # An fw-ANNOTATED field read is fw-evidenced (source 7: the annotation is
    # the field's contract, the same argument annotated parameters make), so
    # `self.blocks_base + k` goes native. These FAIL before the fix (the field
    # read matched none of the earlier evidence sources, so the add paid
    # `mojo_add_words` every iteration) and pass after. The game's `_idx_slot`
    # probe loop is this shape; bare-`Int` fields stay on the helper (the
    # merged f36675051 call: `Int` is the interpreter's unbounded int).
    ("fw_field_read_native", '''\
struct Store:
    var blocks_base: Int64

def probe(self: Store, k: Int64) -> Int64:
    return self.blocks_base + k

def main():
    var s = Store(512)
    print(probe(s, 16))
''',
     '528\n', ['self->blocks_base'], ['mojo_add_words']),
    # A real struct METHOD (not a `self: S`-annotated free function): the read
    # resolves through `_current_struct_name`, same native result. NOTE: a
    # struct method's C body is `__GIMPLE`-prefixed, which this file's
    # function-body regex (must_not's scan) does not capture — so the
    # discrimination here is the must_have native-add spelling `_t1 + k`
    # (the helper form is `mojo_add_words (_t1, k)`, no `+`), not must_not.
    ("fw_field_method_native", '''\
struct Store:
    var blocks_base: Int64

    def probe(self, k: Int64) -> Int64:
        return self.blocks_base + k

def main():
    var s = Store(512)
    print(s.probe(16))
''',
     '528\n', ['self->blocks_base', '_t1 + k'], ['mojo_add_words']),
    # A field stored from an fw-annotated `__init__` parameter keeps its
    # evidence (the store is plain), so a later method's read+add is native.
    ("fw_field_init_native", '''\
struct S:
    var n: Int64

    def __init__(self, n: Int64):
        self.n = n

def add(self: S, k: Int64) -> Int64:
    return self.n + k

def main():
    print(add(S(40), 2))
''',
     '42\n', ['self->n'], ['mojo_add_words']),
    # An augmented assignment with a plain RHS keeps the field native.
    ("fw_field_augassign_native", '''\
struct S:
    var n: Int64

def bump(self: S) -> Int64:
    self.n += 5
    return self.n

def main():
    var s = S(10)
    print(bump(s))
''',
     '15\n', [], ['mojo_add_words']),
    # SOUNDNESS: the demotion set withdraws the evidence when a store writes a
    # non-plain value. A bignum rebound into the field (assign) loses it — the
    # next add goes through the helper and answers the bignum. If the evidence
    # stuck, this is native arithmetic on a box pointer: garbage, not the
    # bignum. The read is in a function DEFINED BEFORE the demoting store's
    # function: the pre-lowering census sees every store before any body is
    # emitted, so the earlier read still sees the demotion (the lowering-time
    # hooks alone could not — they fire in source order).
    ("fw_field_bignum_assign_discards", '''\
struct S:
    var x: Int64

def g(s: S) -> Int64:
    return s.x + 1

def f(s: S):
    s.x = 2 ** 100

def main():
    var s = S(1)
    f(s)
    print(g(s))
''',
     '1267650600228229401496703205377\n', ['mojo_add_words'], []),
    # The same demotion through each other store path: setattr, the
    # constructor, and an augmented bignum. Each routes the add through the
    # helper, which answers the bignum.
    ("fw_field_bignum_setattr_discards", '''\
struct S:
    var x: Int64

def main():
    var s = S(1)
    setattr(s, 'x', 2 ** 100)
    print(s.x + 1)
''',
     '1267650600228229401496703205377\n', ['mojo_add_words'], []),
    ("fw_field_bignum_ctor_discards", '''\
struct S:
    var x: Int64

def main():
    var s = S(2 ** 100)
    print(s.x + 1)
''',
     '1267650600228229401496703205377\n', ['mojo_add_words'], []),
    ("fw_field_bignum_augassign_discards", '''\
struct S:
    var n: Int64

def bump(self: S) -> Int64:
    self.n += 2 ** 100
    return self.n

def main():
    var s = S(10)
    print(bump(s))
''',
     '1267650600228229401496703205386\n', ['mojo_add_words'], []),
    # A bare-`Int` field is NOT evidenced (the contract note): the add keeps
    # the helper. Pinned so a future change does not silently extend source 7
    # to unbounded `Int` fields.
    ("fw_field_bare_int_no_evidence", '''\
struct S:
    var x: Int

def main():
    var s = S(1)
    print(s.x + 1)
''',
     '2\n', ['mojo_add_words'], []),
    # SOUNDNESS: the demotion propagates through a field-to-field store. `b`
    # takes a bignum (demoted); `a = self.b` reads the demoted `b`, so `a` is
    # demoted too (the census's greatest fixed point: a field read is plain
    # only while the field it reads is still a candidate). `a + 1` keeps the
    # helper and answers the bignum. If the propagation missed, `a` would stay
    # native and compute on the box pointer.
    ("fw_field_demoted_read_propagates", '''\
struct S:
    var a: Int64
    var b: Int64

def f(self: S):
    self.b = 2 ** 100
    self.a = self.b

def g(self: S) -> Int64:
    return self.a + 1

def main():
    var s = S(1, 2)
    f(s)
    print(g(s))
''',
     '1267650600228229401496703205377\n', ['mojo_add_words'], []),
    # --- an fw TEMP is contract evidence (the `+ - *` contract gate) --------
    # CODEGEN_fw_contract_gate_excludes_fw_temp: `_fw_fixed_width_evidence`
    # accepted only annotated names / store-proven locals / annotated fields,
    # so `512 + <fw temp>` paid `mojo_add_words`, and the helper's DYN result
    # then poisoned every later add in the chain. An fw temp is recorded ONLY
    # by the native arms (proven-plain operands, never by a constant fold), so
    # it is a contract value by construction — the same argument the bitwise
    # recorder and the int-scalar cast already make with allow_const=False.
    # This is the struct-fields doc's `base` chain, reduced to its arithmetic:
    # `h * 16` was native before the fix, `512 + _t7` was not.
    ("fw_temp_plus_constant_native", '''\
def idx(chunk_key: Int64) -> Int64:
    var h = Int(Int64(chunk_key) & 8191)
    var base = 512 + h * 16
    return base

def main():
    print(idx(1695))
''',
     '27632\n', [], ['mojo_add_words', 'mojo_mul_word']),
    # The struct-fields probe shape end to end: the now-native `base` is a
    # plain word, so it no longer trips the may-hold/dyn intercept and
    # `self.blocks_base + base` goes native too. Before the contract-gate fix
    # the field add paid the helper REGARDLESS of the field-read evidence,
    # because the dyn `base` reached the intercept arm first.
    ("fw_temp_plus_struct_field_probe_native", '''\
struct Store:
    var blocks_base: Int64

def probe(self: Store, chunk_key: Int64) -> Int64:
    var h = Int(Int64(chunk_key) & 8191)
    var base = 512 + h * 16
    return self.blocks_base + base

def main():
    var s = Store(512)
    print(probe(s, 1695))
''',
     '28144\n', ['self->blocks_base'], ['mojo_add_words', 'mojo_mul_word']),
    # SOUNDNESS: the `_fw_evidenced_operand` half is untouched, so a constant
    # beside an UNPROVEN operand keeps the helper (the unbounded rule).
    ("constant_plus_unproven_operand_dynamic", '''\
def main():
    x = 0
    for _ in range(3):
        x = 512 + x
    print(x)
''',
     '1536\n', ['mojo_add_words'], []),
    # SOUNDNESS: the contract WRAPS. `a * 16` is an in-range fw temp; the
    # TEMP (not a stored local, which the contract gate already accepted
    # through `_fw_locals`) beside a constant overflows int64 and must answer
    # the wrap natively (-2**63), not the unbounded bignum. The unannotated
    # callee keeps the distinction visible: before the gate accepted fw temps
    # this printed 9223372036854775808 (the helper's bignum), after it wraps.
    ("fw_temp_plus_constant_wraps", '''\
def f(a: Int64):
    return 16 + a * 16

def main():
    print(f(576460752303423487))
''',
     '-9223372036854775808\n', [], ['mojo_add_words']),
    # Silent wrong answer `None + 1` on a maybe-none list slot (exit 0, `add: 1`): a live-row slot read
    # of a heterogeneous list is maybe-none, and its None box must raise
    # TypeError on `+` as CPython does (the comparison arms already do). The
    # arithmetic arm used to hand the None box's word (0) to `mojo_add_words`
    # and print `add: 1`, exit 0.
    ("maybe_none_slot_add_raises", '''\
def main():
    vals = [9007199254740993, 9007199254740992.0, None]
    try:
        print("add:", vals[2] + 1)
    except TypeError as e:
        print(str(e))
    print("done")
main()
''',
     "unsupported operand type(s) for +: 'NoneType' and 'int'\ndone\n",
     ['mojo_none_arith_guard'], []),
    # A runtime-raised exception's `str(e)` is the bare detail, not the
    # uncaught-traceback "ClassError: detail" form (the bug this pins):
    # the zero-division, unpack and bytes-partition raisers are three
    # different runtime helpers, and each used to store its class name in
    # the message. CPython prints the bare text for all three.
    ("runtime_raised_str_is_bare_detail", '''\
def main():
    x = 1
    y = 0
    try:
        print(x // y)
    except ZeroDivisionError as e:
        print(str(e))
    try:
        a, b = [1]
        print(a, b)
    except ValueError as e:
        print(str(e))
    try:
        print(b'a'.partition(b''))
    except ValueError as e:
        print(str(e))
main()
''',
     "division by zero\n"
     "not enough values to unpack (expected 2, got 1)\n"
     "empty separator\n",
     [], []),
    # The not-implemented raiser behind an uncompiled-module call is the
    # same shape: caught, `str(e)` is the bare detail.
    ("runtime_not_implemented_str_is_bare_detail", '''\
import argparse

def main():
    try:
        p = argparse.ArgumentParser(description="demo")
        print("constructed")
    except NotImplementedError as e:
        print(str(e))
main()
''',
     "argparse.ArgumentParser: module 'argparse' is not compiled into "
     "this binary\n",
     [], []),
    # --- annotated loop-carried locals (CODEGEN_int64_loop_accumulator) --
    # A `var acc: Int64` accumulator whose EVERY store is fw-preserving is
    # fw at every read (the whole-function census, evidence source 8):
    # the loop wraps native instead of boxing through the helpers. The
    # answer is the i64 wrap of (3^100 - 1) / 2.
    ("annotated_loop_accumulator_wraps", '''\
def f(n: Int64) -> Int64:
    var acc: Int64 = 0
    var i: Int64 = 0
    while i < n:
        acc = acc * 3 + 1
        i = i + 1
    return acc

def main():
    print(f(100))
''',
     '-1492311422768772632\n', ['acc *'], ['mojo_mul_word', 'mojo_add_words']),
    # The cast spelling of the same loop: annotated declaration, and every
    # operand an `Int64(...)` cast (a cast of a fitting constant is
    # arithmetic evidence; the census supplies the contract side).
    ("annotated_loop_accumulator_cast_spelling", '''\
def f(n: Int64) -> Int64:
    var acc: Int64 = Int64(0)
    var i: Int64 = Int64(0)
    while i < n:
        acc = acc * Int64(3) + Int64(1)
        i = i + Int64(1)
    return acc

def main():
    print(f(100))
''',
     '-1492311422768772632\n', [], ['mojo_mul_word', 'mojo_add_words']),
    # The Python-style annotation spelling (`acc: Int64 = 0`, an annotated
    # AssignStmt rather than a `var` declaration) seeds the same census.
    ("annotated_assign_loop_accumulator_wraps", '''\
def f(n: Int64) -> Int64:
    acc: Int64 = 0
    i: Int64 = 0
    while i < n:
        acc = acc * 3 + 1
        i = i + 1
    return acc

def main():
    print(f(100))
''',
     '-1492311422768772632\n', [], ['mojo_mul_word', 'mojo_add_words']),
    # SOUNDNESS: an annotated local with ONE unproven store (a call result
    # the census cannot prove plain) is disqualified for the whole
    # function -- the loop after it keeps the helper and answers the
    # bignum exactly instead of wrapping a box pointer.
    ("annotated_local_unproven_store_disqualified", '''\
def big() -> Int64:
    return 2 ** 100

def f(c: Bool) -> Int64:
    var acc: Int64 = 1
    if c:
        acc = big()
    return acc + 1

def main():
    print(f(True))
    print(f(False))
''',
     '1267650600228229401496703205377\n2\n', ['mojo_add_words'], []),
    # SOUNDNESS: the bug doc's plain-locals probe shape is only covered
    # with an annotation or a cast seed -- an unannotated `acc = Int64(0)`
    # IS cast-seeded (the cast is the boundary), so this loops wraps.
    ("cast_seeded_loop_accumulator_wraps", '''\
def f(n: Int64) -> Int64:
    acc = Int64(0)
    i = Int64(0)
    while i < n:
        acc = acc * 3 + 1
        i = i + 1
    return acc

def main():
    print(f(100))
''',
     '-1492311422768772632\n', [], ['mojo_mul_word', 'mojo_add_words']),
    # `"%d" % word` of a may-be-box operand must render the VALUE, not the
    # 'I' box pointer: the plain path sprintf'd the word through %lld,
    # so any %-formatted integer past int64 printed a heap address (the
    # rustbench harness checksum shape -- a masked recurrence over
    # 2**63 -- was wrong and nondeterministic while print() of the same
    # value was exact). `mojo_percent_int_word` reads the limb vector;
    # width/precision/zero-pad/hex follow Python %-spec semantics here.
    ("percent_format_bigint", '''\
def main():
    x = 2 ** 100
    print("%d" % (x,))
    print("%d" % (11889815269302068736,))
    print("%05d" % (x,))
    print("%x" % (x,))
    print("%X" % (x,))
    print("%o" % (x,))
    print("%+d" % (x,))
    print("%5d" % (42,))
    print("%-12d|" % (x,))
    print("%*d" % (12, x))
    print("%d" % (42,))
''',
     '1267650600228229401496703205376\n'
     '11889815269302068736\n'
     '1267650600228229401496703205376\n'
     '10000000000000000000000000\n'
     '10000000000000000000000000\n'
     '2000000000000000000000000000000000\n'
     '+1267650600228229401496703205376\n'
     '   42\n'
     '1267650600228229401496703205376|\n'
     '1267650600228229401496703205376\n'
     '42\n',
     ['mojo_percent_int_word'], []),
    # Census + shift arm: a loop-carried `acc = acc << 1` on an annotated
    # local wraps natively (2^65 mod 2^64 == 0) -- the shift arm's
    # contract-side gate (allow_const=False) admits the census name, and
    # the store re-asserts provenance. No `mojo_shl_word` helper.
    ("census_shift_loop_wraps", '''\
def f(n: Int64) -> Int64:
    var acc: Int64 = 1
    var i: Int64 = 0
    while i < n:
        acc = acc << 1
        i = i + 1
    return acc

def main():
    print(f(65))
''',
     '0\n', [], ['mojo_shl_word']),
    # The AugAssign spelling (`acc <<= 1`) wraps the same way.
    ("census_shift_aug_loop_wraps", '''\
def f(n: Int64) -> Int64:
    var acc: Int64 = 1
    var i: Int64 = 0
    while i < n:
        acc <<= 1
        i = i + 1
    return acc

def main():
    print(f(65))
''',
     '0\n', [], ['mojo_shl_word']),
    # SOUNDNESS (negative-evidence audit, 2026-12-12): an aug-assign of an
    # unproven value (`acc += big()`) disqualifies the census name for the
    # whole function -- the multiply after it keeps the helper and answers
    # the exact bignum 3*(2^100+1)+1, never a wrapped box.
    ("annotated_local_augassign_unproven_disqualified", '''\
def big() -> Int64:
    return 2 ** 100

def f(c: Bool) -> Int64:
    var acc: Int64 = 1
    if c:
        acc += big()
    return acc * 3 + 1

def main():
    print(f(True))
    print(f(False))
''',
     '3802951800684688204490109616132\n4\n', ['mojo_mul_word'], []),
    # SOUNDNESS: a `for`-loop target binding the census name is an
    # unproven store -- disqualified, bignum answered exactly.
    ("annotated_local_for_target_disqualified", '''\
def f() -> Int64:
    var acc: Int64 = 1
    for acc in [2 ** 100]:
        pass
    return acc * 3 + 1

def main():
    print(f())
''',
     '3802951800684688204490109616129\n', ['mojo_mul_word'], []),
    # SOUNDNESS: a tuple-unpack rebinding the census name disqualifies it.
    ("annotated_local_unpack_disqualified", '''\
def f() -> Int64:
    var acc: Int64 = 1
    acc, z = (2 ** 100, 5)
    return acc * 3 + 1

def main():
    print(f())
''',
     '3802951800684688204490109616129\n', ['mojo_mul_word'], []),
    # SOUNDNESS: a nested def's `nonlocal` store of an unproven value
    # disqualifies the enclosing census name (the walk descends into
    # nested bodies) -- bignum answered exactly when the call runs.
    ("annotated_local_nonlocal_store_disqualified", '''\
def big() -> Int64:
    return 2 ** 100

def f(c: Bool) -> Int64:
    var acc: Int64 = 1

    def g():
        nonlocal acc
        acc = big()

    if c:
        g()
    return acc * 3 + 1

def main():
    print(f(True))
    print(f(False))
''',
     '3802951800684688204490109616129\n4\n', ['mojo_mul_word'], []),
    # --- fw-element lists (rustbench index_sum): a subscript read of a
    # census-proven List[Int64] is fw evidence, so the loop-carried
    # annotated accumulator's add is native AND the read goes through
    # the inlinable accessor, never the boxed helpers. The elements
    # near int64max pin the wrap: ACC wraps mod 2^64 signed.
    ("int64_list_param_native_add", '''\
def total(inp: List[Int64]) -> Int64:
    var acc: Int64 = 0
    var i: Int64 = 0
    var n: Int64 = len(inp)
    while i < n:
        acc = acc + inp[i]
        i = i + 1
    return acc

def main():
    var xs: List[Int64] = []
    xs.append(Int64(9223372036854775807))
    xs.append(Int64(10))
    xs.append(Int64(-20))
    print(total(xs))
''',
     '9223372036854775797\n', ['mojo_list_get_int_fast', '= acc +'],
     ['mojo_add_words', 'mojo_list_get_untyped', 'mojo_none_arith_guard']),
    # A plain List[Int] (unbounded) param does NOT qualify: the same
    # shape keeps the boxed read and helper add, and a >int64 element
    # still answers the bignum.
    ("plain_int_list_param_not_fw", '''\
def total(inp: List[Int]) -> Int:
    var acc = 0
    var i = 0
    while i < len(inp):
        acc = acc + inp[i]
        i = i + 1
    return acc

def main():
    var xs: List[Int] = []
    xs.append(2 ** 70 + 5)
    xs.append(7)
    print(total(xs))
''',
     '1180591620717411303436\n', ['mojo_add_words'], []),
    # An unproven append INTO an annotated list demotes the whole list:
    # reads keep the exact bignum answer, never native arithmetic on a
    # box pointer.
    ("int64_list_unproven_append_demoted", '''\
def big():
    return 2 ** 70 + 5

def main():
    var xs: List[Int64] = []
    xs.append(big())
    xs.append(Int64(7))
    var acc: Int64 = 0
    var i: Int64 = 0
    while i < 2:
        acc = acc + xs[i]
        i = i + 1
    print(acc)
    print(xs[0] + xs[1])
''',
     '1180591620717411303436\n1180591620717411303436\n',
     ['mojo_add_words'], []),
    # Escaping the container to an unknown callee demotes its parameter
    # list the same way (the callee may append anything).
    ("int64_list_escape_demoted", '''\
def big():
    return 2 ** 70 + 5

def poison(xs):
    xs.append(big())

def total(inp: List[Int64]) -> Int64:
    var acc: Int64 = 0
    poison(inp)
    var i: Int64 = 0
    while i < len(inp):
        acc = acc + inp[i]
        i = i + 1
    return acc

def main():
    var xs: List[Int64] = []
    xs.append(Int64(10))
    print(total(xs))
''',
     '1180591620717411303439\n', ['mojo_add_words'], []),
    # Binding the container under ANOTHER name is an escape too: the
    # alias appends a bignum the census cannot see through `inp`, so
    # the name demotes (measured pre-fix: the native add read the box
    # pointer and printed garbage). Both spellings pinned: a fresh
    # `var alias = inp` and a plain `alias = inp` rebind.
    ("int64_list_alias_append_demoted", '''\
def big():
    return 2 ** 70 + 5

def total(inp: List[Int64]) -> Int64:
    var alias = inp
    alias.append(big())
    var acc: Int64 = 0
    var i: Int64 = 0
    while i < len(inp):
        acc = acc + inp[i]
        i = i + 1
    return acc

def total2(inp: List[Int64]) -> Int64:
    var alias: List[Int64] = []
    alias = inp
    alias.append(big())
    var acc: Int64 = 0
    var i: Int64 = 0
    while i < len(inp):
        acc = acc + inp[i]
        i = i + 1
    return acc

def main():
    var xs: List[Int64] = []
    xs.append(Int64(10))
    print(total(xs))
    var ys: List[Int64] = []
    ys.append(Int64(20))
    print(total2(ys))
''',
     '1180591620717411303439\n1180591620717411303449\n',
     ['mojo_add_words'], []),
    # Negative indices and lazy ranges still answer through the fast
    # accessor's slow path (values, not shape, pinned here).
    ("int64_list_negative_and_range", '''\
def main():
    var xs: List[Int64] = []
    xs.append(Int64(5))
    xs.append(Int64(-3))
    print(xs[-1])
    print(xs[-2])
    var r = range(3, 30, 3)
    print(r[-1])
    print(r[0])
''',
     '-3\n5\n27\n3\n', [], []),
    ("int_bit_count_plain", '''\
def pop(a: UInt64) -> UInt64:
    return a.bit_count()

def main():
    x = 255
    print(x.bit_count())
    print((-5).bit_count())
    var n: Int8 = -128
    print(n.bit_count())
    var m: Int8 = -5
    print(m.bit_count())
    print(pop(UInt64(-1)))
''',
     '8\n2\n1\n2\n64\n', ['__builtin_popcountll'], []),
    ("int_bit_count_struct_shadow", '''\
class Counter:
    def __init__(self, v):
        self.v = v
    def bit_count(self):
        return 999

def main():
    print(Counter(5).bit_count())
''',
     '999\n', ['Counter_bit_count'], []),
    ("int_bit_count_list_elem", '''\
def total(xs: List[UInt64]) -> UInt64:
    var acc: UInt64 = 0
    var i: UInt64 = 0
    while i < len(xs):
        var v: UInt64 = xs[i]
        acc = acc + v.bit_count()
        i = i + 1
    return acc

def main():
    var xs: List[UInt64] = []
    xs.append(UInt64(255))
    xs.append(UInt64(-1))
    print(total(xs))
''',
     '72\n', ['__builtin_popcountll'], []),
    # Loop-internal reads take the lenient inlinable twin: the element load
    # and the lazy-range test live in the caller's TU instead of an opaque
    # mojo_list_get_int call (a registry hash probe per element). The
    # must_not fragment is anchored by the regex's ` ?\(` tail, so the
    # fast_lenient spelling does not trip it.
    ("for_loop_lenient_fast_typed", '''\
def total(xs: List[UInt64]) -> UInt64:
    var acc: UInt64 = 0
    for v in xs:
        acc = acc + v
    return acc

def main():
    var xs: List[UInt64] = []
    xs.append(UInt64(10))
    xs.append(UInt64(20))
    xs.append(UInt64(30))
    print(total(xs))
''',
     '60\n', ['mojo_list_get_int_fast_lenient'], ['mojo_list_get_int']),
    ("for_enumerate_lenient_fast", '''\
def main():
    var s = 0
    for i, v in enumerate([5, 6, 7]):
        s = s + i * 10 + v
    print(s)
''',
     '48\n', ['mojo_list_get_int_fast_lenient'], ['mojo_list_get_int']),
    ("for_zip_lenient_fast", '''\
def main():
    var s = 0
    for a, b in zip([1, 2, 3], [10, 20, 30]):
        s = s + a + b
    print(s)
''',
     '66\n', ['mojo_list_get_int_fast_lenient'], ['mojo_list_get_int']),
    # Mutation during iteration: the loop caches the length up front and
    # reads past a shrunk list's end through the LENIENT twin, so the
    # stale slots still in the allocation are summed (s = 1+2+3+4 = 10)
    # where CPython's live-length iterator stops at 3. That divergence is
    # the pre-existing cached-length lowering, unchanged by the twin swap;
    # this pin guards against regressing the read to the CHECKED twin,
    # which would raise IndexError mid-loop instead.
    ("for_loop_shrink_lenient_read", '''\
def main():
    var lst = [1, 2, 3, 4]
    var s = 0
    for x in lst:
        s = s + x
        if len(lst) > 2:
            lst.pop()
    print(s)
    print(len(lst))
''',
     '10\n2\n', ['mojo_list_get_int_fast_lenient'], []),
    # A plain-word push (non-word fw value) takes the inlinable
    # mojo_list_append_int_fast: store-in-TU while capacity remains,
    # deferring to mojo_list_append_int at every growth boundary (the
    # list starts at inline capacity 2 and doubles to 100 here).
    ("typed_append_int_fast_grow", '''\
def main():
    var v: List[UInt64] = []
    var i: UInt64 = 0
    while i < UInt64(100):
        v.append(i * UInt64(3))
        i = i + 1
    var s: UInt64 = 0
    for x in v:
        s = s + x
    print(s)
    print(len(v))
    print(v[99])
''',
     '14850\n100\n297\n', ['mojo_list_append_int_fast'], ['mojo_list_append_int']),
    # The fast append's tuple deferral: the IS_TUPLE mirror bit is set on
    # a tuple literal, so the inline declines and the slow path raises
    # the same AttributeError as before (a fast path that stored anyway
    # would print the tuple mutated and no refusal line).
    ("tuple_append_refused_deferred", '''\
def main():
    var t = (1, 2)
    try:
        t.append(3)
    except AttributeError:
        print("tuple append refused")
    print(t)
''',
     'tuple append refused\n(1, 2)\n', [], []),
    # Mixed-kind plain appends are untouched (word values take the kinded
    # arm): kinds-row repr stays exact.
    ("plain_mixed_append_kinds", '''\
def main():
    var xs = []
    xs.append(1)
    xs.append("two")
    xs.append(True)
    xs.append(2.5)
    print(xs)
''',
     "[1, 'two', True, 2.5]\n", [], []),
    # G9 (docs/gcc-limitations.md GCC-LIMIT-1): a tuple loop whose iterable
    # is a runtime word (`getattr`) takes the registry-dispatched list arm
    # of `_gen_for_iter`, which PROVES a real MojoList (a lazy range is
    # never in the list registry), so `_gen_for_list`'s tuple read is the
    # raw `data[idx]` field load (with the len==0 -> 0 select the lenient
    # twin has) instead of the conditional-call lenient twin -- that call
    # is what makes gcc's tree vectorizer refuse the loop. The body pops
    # the list every iteration: cached-length stale-slot semantics are
    # preserved exactly (110 = 11+22+33+44 over the shrinking list, where
    # CPython's live-length iterator stops early).
    ("for_tuple_proven_raw_read", '''\
class C:
    def __init__(self, p):
        self.pairs = p

def total(c):
    lst = c.pairs
    var s = 0
    for a, b in getattr(c, "pairs"):
        s = s + a * 10 + b
        lst.pop()
    return s

def main():
    c = C([(1, 1), (2, 2), (3, 3), (4, 4)])
    print(total(c))
    print(len(c.pairs))
''',
     '110\n0\n', ['->data'], ['mojo_list_get_int_fast_lenient']),
    # The direct site stays lenient: a range VARIABLE reaches
    # `_gen_for_list` lazy (typed `MojoList *`, `data` == MOJO_RANGE_MAGIC),
    # so the raw read must never be emitted there.
    ("for_range_var_stays_lenient", '''\
def main():
    r = range(5)
    var s = 0
    for x in r:
        s = s + x
    print(s)
''',
     '10\n', ['mojo_list_get_int_fast_lenient'], ['->data']),
    # G9 loop shape (docs/gcc-limitations.md GCC-LIMIT-1 remainder): a
    # range-for whose bounds are proven native fixed-width words (an
    # Int64 parameter and literals, `_fw_evidenced_operand`) skips the
    # runtime bignum dispatch entirely -- no `mojo_range_is_big`/
    # `mojo_range_big_more` calls (the two-backedge shape gcc's
    # vectorizer refuses) -- and the loop variable, holding the native
    # counter at body entry, is fw-evidenced during the body, so its
    # arithmetic is native instead of `mojo_mul_word`/`mojo_add_words`.
    ("for_range_plain_no_big_dispatch", '''\
def run_batch(n: Int64) -> Int64:
    var s: Int64 = 0
    for i in range(n):
        s = s + i * 3
    return s

def main():
    print(run_batch(5))
''',
     '30\n', [], ['mojo_range_is_big', 'mojo_range_big_more',
                 'mojo_range_big_next', 'mojo_mul_word', 'mojo_add_words']),
    # The loop-variable fw mark must not survive a demoting store into
    # the NEXT iteration's read: the counter store at the top of every
    # iteration rebinds `i` to the native counter, so the accumulated
    # sum is 0+1+2 even though each iteration ends by demoting `i` to
    # a bignum. A stale mark (or a missing rebind) answers garbage here.
    ("for_range_plain_demote_resets", '''\
def run_batch(n: Int64) -> Int64:
    var s: Int64 = 0
    for i in range(n):
        s = s + i
        i = 340282366920938463463374607431768211456
    return s

def main():
    print(run_batch(3))
''',
     '3\n', [], ['mojo_range_is_big', 'mojo_range_big_more']),
    # An UNPROVEN bound (an unannotated parameter: a word that may be
    # a bignum box) keeps the runtime dispatch exactly -- skipping it
    # would walk box pointers as int64 counters.
    ("for_range_unproven_keeps_big_dispatch", '''\
def run_batch(n):
    var s = 0
    for i in range(n):
        s = s + i
    return s

def main():
    print(run_batch(5))
''',
     '10\n', ['mojo_range_is_big', 'mojo_range_big_more'], []),
]


def main():
    tmp = os.path.join(HERE, '.tmp')
    os.makedirs(tmp, exist_ok=True)
    failures = 0
    for name, src, want, must_have, must_not in CASES:
        before = failures
        drv = os.path.join(tmp, f'int_native_{name}.mojo')
        with open(drv, 'w') as fh:
            fh.write(src)
        # Dump for the emission-shape assertions.
        d = subprocess.run([sys.executable, FIRE, '--dump', drv],
                           capture_output=True, text=True, cwd=tmp)
        if d.returncode != 0:
            print(f'FAIL {name}: dump (exit {d.returncode})\n'
                  f'{(d.stdout + d.stderr)[-800:]}')
            failures += 1
            continue
        ci = os.path.join(tmp, os.path.splitext(os.path.basename(drv))[0] + '.ci')
        try:
            c_src = open(ci).read()
        except OSError:
            print(f'FAIL {name}: no .ci at {ci}')
            failures += 1
            continue
        # must_not scans FUNCTION BODIES only (the corpus harness's own
        # scoping): a stub declaration for an uncalled runtime function must
        # not read as "still emits it".
        bodies = []
        for m in re.finditer(r'^(?:int64_t|void|char \*|_Bool|double) \w+ ?\([^\n]*\)\n\{(.*?)\n\}',
                             c_src, re.M | re.S):
            bodies.append(m.group(1))
        body_src = '\n'.join(bodies)
        for frag in must_have:
            if frag not in c_src:
                print(f'FAIL {name}: emitted C lacks {frag!r}')
                failures += 1
        for frag in must_not:
            if re.search(re.escape(frag) + r' ?\(', body_src):
                print(f'FAIL {name}: emitted C still contains {frag!r}')
                failures += 1
        if failures != before:
            continue
        # Build + run for the value assertions.
        exe = os.path.join(tmp, f'int_native_{name}')
        b = subprocess.run([sys.executable, FIRE, 'build', drv, '-o', exe],
                           capture_output=True, text=True, cwd=tmp)
        if b.returncode != 0 or not os.path.exists(exe):
            print(f'FAIL {name}: build (exit {b.returncode})\n'
                  f'{(b.stdout + b.stderr)[-800:]}')
            failures += 1
            continue
        r = subprocess.run([exe], capture_output=True, text=True)
        if r.returncode != 0 or r.stdout != want:
            print(f'FAIL {name}: stdout {r.stdout!r} (exit {r.returncode}), '
                  f'want {want!r}')
            if r.stderr:
                print(r.stderr[-400:])
            failures += 1
            continue
        print(f'PASS {name}')
    return 1 if failures else 0


if __name__ == '__main__':
    sys.exit(main())