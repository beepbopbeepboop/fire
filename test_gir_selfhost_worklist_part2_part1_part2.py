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
            appended to `out` with `mojo_list_append_kinded(out, <pair>, 'l', 'i')`
  consumer  element `i` of `arg_pairs` is read with `mojo_list_get_untyped(arg_pairs, i)`,
            and the word read is subscripted with `mojo_word_subscript`

The kinds in the producer's append are `'l', 'i'` as emitted today, not `'l', 'l'` as the
part-2 doc first guessed; the assertion pins what the compiler emits.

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

# The pair's append onto the unknown-arity result list `out`.
PAIR_APPEND = re.compile(r"mojo_list_append_kinded \(out, _t\d+, 'l', 'i'\);")

# The consumer's element read, and the word subscript applied to what it read.
# Since 2026-12-12 (281bd6938, inlinable subscript reads) the read is the
# keep-None load, with the plain untyped word derived by
# `mojo_word_untyped_from_keep` before the subscript — the same read, one
# load. Accept both spellings and follow the derivation to the subscripted
# temp.
ELEMENT_READ = re.compile(r'(_t\d+) = mojo_list_get_untyped(?:_keep_none)? \(arg_pairs, _t\d+\);')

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
    return bool(PAIR_BUILD.search(c_src)) and bool(PAIR_APPEND.search(c_src))


def consumer_shape_present(c_src):
    for m in ELEMENT_READ.finditer(c_src):
        word = m.group(1)
        if re.search(r'mojo_word_subscript \(' + re.escape(word) + r', ', c_src):
            return True
        # The keep-None spelling derives the subscripted word first:
        # `_tX = mojo_word_untyped_from_keep (_tW); ... mojo_word_subscript (_tX, ...)`.
        dm = re.search(r'(_t\d+) = mojo_word_untyped_from_keep \(' + re.escape(word) + r'\);', c_src)
        if dm and re.search(r'mojo_word_subscript \(' + re.escape(dm.group(1)) + r', ', c_src):
            return True
    return False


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
        self.assertTrue(PAIR_APPEND.search(self.c_src),
                        "no `mojo_list_append_kinded(out, <pair>, 'l', 'i')` in the emitted C")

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
        self.assertTrue(ELEMENT_READ.search(self.c_src),
                        'no `mojo_list_get_untyped(arg_pairs, i)` read in the emitted C')
        self.assertTrue(consumer_shape_present(self.c_src),
                        'the element read from `arg_pairs` is not subscripted by '
                        '`mojo_word_subscript`')


if __name__ == '__main__':
    unittest.main()
