#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 1 part 2: the static shape of the unknown-arity
`add3(*args)` pair, read from the emitted C of `mojo/backend_gimple/emit_calls.py`.

The parent arm (`GIR_selfhost_worklist-part2-part1`) is a pass-through pair built for a
`*x` spread of unknown arity: `lower_call_arg_pairs` appends `(_st, _sv)` to `out`, and
`_expand_sole_spread_into_fixed_slots` reads element `i` back and subscripts the word it
gets. The self-hosted binary raises `object is not subscriptable` there. Before a fix is
chosen, the producer's construction and the consumer's read are measured from the C the
reference compiler emits for the file that contains them:

  producer  the pair is built with `mojo_list_new()`, its two slots are written, and it is
            appended to `out` with `mojo_list_append_kinded(out, <pair>, 'l', <prior>)`.
            The append checked is the pair arm's OWN append (the first `out` append
            after the `(_st, _sv)` build), not any other arm's.
  consumer  element `i` of `arg_pairs` is read with the fused untyped load
            `mojo_word_untyped_from_keep(mojo_list_get_untyped_keep_none(arg_pairs, i))`
            (the codegen's current spelling of the old `mojo_list_get_untyped` read:
            keep-None load, then None box -> 0 / bool box -> bits / anything else
            unchanged), and the word read is subscripted with `mojo_word_subscript`
            at indices 0 and 1 (the pair's `[0]` / `[1]` reads).

The producer's slot kind in the append is `'l'` (the pair IS a list, stored as one);
the prior byte is `'l'` as emitted at HEAD (2026-12-12; it was `'i'` at the
2026-12-11 measurement, and `'l', 'l'` before that -- the slot kind, its first
byte, is the load-bearing one: it is what makes the consumer's read hand back the
bare list pointer). The assertions pin what the compiler emits now, linked to the
arm, so a rename of the arm cannot silently make the test vacuous.

The third test pins the companion None-sentinel site in the same file's `**dict` binder
(`_try_lower_call_with_dict_spreads`): its `_var_slot` ("the callee's `*args` slot") must be
the integer -1, never a None initialiser, because a compiled local erases None to the bare
word 0 and `is None` then answers false for a box-only test, so `_i != _var_slot` read slot 0
as the pack and dropped slot 0's missing-required check (`add3(**kwargs)` in funcs/28, measured
on mojoc73 by the branch this pin was adapted from). Master landed that fix in evolved form
(the layout-led `_star_slot_b` derivation feeding `_var_slot = -1`), so this test pins the
sentinel on today's code rather than changing it.

Reference-side only: no self-hosted binary. The runtime half (the kind of the word
`mojo_word_subscript` rejects on the binary) is the integrator's, recorded in the doc.

Run:  python3 test_gir_selfhost_worklist_part2_part1_part2.py
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gimple_codegen  # noqa: E402

EMIT_CALLS = os.path.join(HERE, 'mojo', 'backend_gimple', 'emit_calls.py')

# `#line N "x.py"` directives may sit between any two emitted statements.
_LINE = r'(?:\s*#line[^\n]*\n)*\s*'

# The pass-through pair: a fresh list, the ctype string and the value word written into it.
PAIR_BUILD = re.compile(
    r'(_t\d+) = mojo_list_new \(\);' + _LINE
    + r'mojo_list_append_str \(\1, _st\);' + _LINE
    + r'mojo_list_append_word \(\1, _sv\);')

# The pair arm's OWN append onto the unknown-arity result list `out`, capturing
# its (kind, prior) bytes. Searched only in the window after the pair build, so
# another arm's append cannot satisfy it (the old anywhere-match for
# `'l', 'i'` went vacuous when the emitted prior byte changed to `'l'`).
PAIR_APPEND = re.compile(
    r"mojo_list_append_kinded \(out, _t\d+, '([^']+)', '([^']*)'\);")

# How far past the pair build to look for its own append (the build's
# set_kinds and pointer->int casts sit between; ~600 chars at HEAD).
_APPEND_WINDOW = 2000

# The consumer's element read in `_expand_sole_spread_into_fixed_slots`: the
# keep-None untyped load, the word derived from it, the literal index, and the
# word subscript applied to the derived word. Groups: 1 = keep-None temp,
# 2 = derived word temp, 3 = subscript index.
ELEMENT_READ = re.compile(
    r'(_t\d+) = mojo_list_get_untyped_keep_none \(arg_pairs, _t\d+\);' + _LINE
    + r'(_t\d+) = mojo_word_untyped_from_keep \(\1\);' + _LINE
    + r'_t\d+ = \(int64_t\)(\d+);' + _LINE
    + r'_t\d+ = mojo_word_subscript \(\2, _t\d+\);')

# The consumer function definition (`_expand_sole_spread_into_fixed_slots` in
# emitted C, mangled suffix and all). The consumer assertion is scoped to its
# body so another function's identical pair-read idiom cannot satisfy it.
CONSUMER_DEF = re.compile(
    r'\nMojoList \* _expand_sole_spread_into_fixed_slots_\w+ \(int64_t gen,')
NEXT_DEF = re.compile(r'\n(?:MojoList|char|int64_t|void|MojoDict|double|_Bool) \*?\s*_\w+ \(')

# The `**dict` binder's `*args` slot (`_var_slot`) initialised to the integer -1.
# A None initialiser is the bare word 0 in the compiled compiler, where
# `mojo_word_is_none` (box-only) answers false, so slot 0 was read as the pack.
VAR_SLOT_INIT = re.compile(r'(_t\d+) = -1;' + _LINE + r'_var_slot = \(int64_t\)\1;')
VAR_SLOT_IS_NONE = re.compile(r'mojo_word_is_none \(_var_slot\)')
# Master's `_i == _var_slot` / `_i != _var_slot` tests lower to `mojo_box_eq`
# (the loop variable `_i` is word-typed in the emitted C), but only under the
# `_var_slot >= 0` / `_var_slot < 0` short-circuit guard, and `mojo_box_eq`
# answers a bare-word equality first (`if (a == b) return 1`), so the boxed
# form is sound there; the branch's blanket `mojo_box_eq` ban is not ported.


def producer_shape_present(c_src):
    return pair_append_kinds(c_src) is not None


def pair_append_kinds(c_src):
    """The (kind, prior) the unknown-arity pair is appended onto `out` under:
    finds the `(_st, _sv)` pair build, then the first append onto `out` that
    follows it -- the pair's own append. None when either is absent."""
    m = PAIR_BUILD.search(c_src)
    if not m:
        return None
    am = PAIR_APPEND.search(c_src[m.end():m.end() + _APPEND_WINDOW])
    if not am:
        return None
    return am.group(1), am.group(2)


def consumer_slice(c_src):
    """The emitted body of `_expand_sole_spread_into_fixed_slots`, or '' when
    the definition is not found."""
    m = CONSUMER_DEF.search(c_src)
    if not m:
        return ''
    nxt = NEXT_DEF.search(c_src, m.end() + 1000)
    return c_src[m.start():nxt.start()] if nxt else c_src[m.start():]


def consumer_pair_indices(c_src):
    """The subscript indices of the fused pair reads in the consumer body."""
    return {int(m.group(3)) for m in ELEMENT_READ.finditer(consumer_slice(c_src))}


class UnknownArityPairShape(unittest.TestCase):
    """Compile emit_calls.py and assert the producer and consumer facts of the arm."""

    @classmethod
    def setUpClass(cls):
        with open(EMIT_CALLS) as fh:
            src = fh.read()
        cls.c_src = gimple_codegen.compile_to_gimple(
            src, do_imports=False, filename='mojo/backend_gimple/emit_calls.py')

    def test_producer_builds_and_appends_the_pass_through_pair(self):
        self.assertTrue(PAIR_BUILD.search(self.c_src),
                        'no `mojo_list_new()` pair built from (_st, _sv) in the emitted C')
        self.assertEqual(
            pair_append_kinds(self.c_src), ('l', 'l'),
            "the (_st, _sv) pair's own append onto `out` is not "
            "`mojo_list_append_kinded(out, <pair>, 'l', 'l')` in the emitted C "
            "(slot kind 'l' is load-bearing: the consumer reads a kind-'l' slot "
            "back as the bare list pointer)")

    def test_dict_binder_var_slot_is_an_integer_sentinel(self):
        """The `**dict` binder's `_var_slot` is -1, never a None local.

        `_var_slot` is -1 when the callee has no `*args` slot and a slot index
        otherwise. A None initialiser is the bare word 0 in the compiled
        compiler, so `is None` answered false and slot 0 lost its
        missing-required check (`add3(**kwargs)` in funcs/28). Pin the integer
        form: the -1 initialiser present, and no `is None` test of the name in
        the emitted C.
        """
        self.assertTrue(VAR_SLOT_INIT.search(self.c_src),
                        'no `_var_slot = -1` initialiser in the emitted C')
        self.assertFalse(VAR_SLOT_IS_NONE.search(self.c_src),
                         '`_var_slot` is tested with `is None` in the emitted C; '
                         'it must be an integer (-1) compared numerically')

    def test_consumer_reads_element_i_and_subscripts_the_word(self):
        indices = consumer_pair_indices(self.c_src)
        self.assertTrue(
            {0, 1} <= indices,
            'no fused keep-None pair read (`mojo_list_get_untyped_keep_none` + '
            '`mojo_word_untyped_from_keep` + `mojo_word_subscript`) at indices '
            '0 and 1 in `_expand_sole_spread_into_fixed_slots` in the emitted '
            'C (found indices %r)' % (sorted(indices),))


if __name__ == '__main__':
    unittest.main()
