#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 1 part 3: the unknown-arity pair's producer
and consumer agree on ONE representation.

The arm: `f(*x)` where `x` is a list/tuple VARIABLE of unknown arity (no recorded
slot types, not a literal). The producer (`lower_call_arg_pairs`, the
`out.append((_st, _sv))` pass-through arm) builds the pair and appends it to
`out`; the consumer (`_expand_sole_spread_into_fixed_slots`) reads element `i` of
`arg_pairs` back and subscripts the word it gets. The self-hosted binary raised
`object is not subscriptable` here when the two disagreed on the pair's
representation (the pair was a list the producer stored under a list kind, but
the consumer subscripted a word that was not that list).

This test pins the agreement, read from the C the reference compiler emits for
the file that contains both sides (`mojo/backend_gimple/emit_calls.py`):

  producer  the pass-through pair is built with `mojo_list_new()` (its ctype
            string appended with `mojo_list_append_str`, its value with
            `mojo_list_append_word`, marked a tuple) and appended onto `out`
            under the LIST kind 'l' -- `mojo_list_append_kinded(out, <pair>, 'l',
            ...)`. The pair IS a list, so it is stored as one.
  consumer  element `i` of `arg_pairs` is read with `mojo_list_get_untyped` --
            the list accessor that answers a kind-'l' slot as the bare list
            pointer -- and that word is subscripted with `mojo_word_subscript`,
            which reads a registered list. A kind-'l' pair read this way is the
            pair; subscripting it is a list subscript.

The two halves are linked: the append this test checks is the one that FOLLOWS
the `(_st, _sv)` pair build (the unknown-arity arm's own append), not some other
arm's. If the producer stored the pair under a non-list kind, or the consumer
read it through a non-list accessor, the subscripted word would not be the pair
and the binary would raise -- and this test would fail.

Reference-side only: no self-hosted binary. The binary-level acceptance (the
`add3(*args)` program's stdout/exit under `tools/selfhost_probe.py probe`) is
the integrator's, recorded in the round's NOT DONE.

Run:  python3 tools/memslot.py --gb 8 --label x -- python3 test_gir_selfhost_worklist_part2_part1_part3.py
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

# The unknown-arity pass-through pair: a fresh list, the ctype string and the
# value word written into it, marked a tuple. Built ONLY by this arm -- the other
# spread arms call `_box_escaping_dict_slot_read` / `_note_literal_arg_node`
# instead of building the pair inline from `_st` / `_sv`.
PAIR_BUILD = re.compile(
    r'(_t\d+) = mojo_list_new \(\);' + _LINE
    + r'mojo_list_append_str \(\1, _st\);' + _LINE
    + r'mojo_list_append_word \(\1, _sv\);' + _LINE
    + r'mojo_mark_as_tuple \(\1\);')

# An append onto the unknown-arity result list `out`, capturing its kind byte.
PAIR_APPEND = re.compile(
    r"mojo_list_append_kinded \(out, _t\d+, '([^']+)', '([^']*)'\);")

# The consumer's element read of `arg_pairs`. Since 2026-12-12
# (281bd6938, inlinable subscript reads) the read is the keep-None load,
# with the plain untyped word derived by `mojo_word_untyped_from_keep`
# before the subscript — the same read, one load. Accept both spellings
# and follow the derivation to the subscripted temp.
ELEMENT_READ = re.compile(r'(_t\d+) = mojo_list_get_untyped(?:_keep_none)? \(arg_pairs, _t\d+\);')

# How far past the pair build to look for its own append (the build's set_kinds
# and pointer->int casts sit between; the next unrelated `out` append is far
# beyond this window).
_APPEND_WINDOW = 2000


def pair_append_kind(c_src):
    """The (kind, prior) the unknown-arity pair is appended onto `out` under.

    Finds the `(_st, _sv)` pair build, then the first append onto `out` that
    follows it -- the pair's own append. None when either is absent."""
    m = PAIR_BUILD.search(c_src)
    if not m:
        return None
    am = PAIR_APPEND.search(c_src[m.end():m.end() + _APPEND_WINDOW])
    if not am:
        return None
    return am.group(1), am.group(2)


def consumer_subscripts_an_arg_pairs_read(c_src):
    """True when some `mojo_list_get_untyped(arg_pairs, i)` word is subscripted
    by `mojo_word_subscript` (directly, or after the keep-None spelling's
    `mojo_word_untyped_from_keep` derivation)."""
    for m in ELEMENT_READ.finditer(c_src):
        word = m.group(1)
        if re.search(r'mojo_word_subscript \(' + re.escape(word) + r', ',
                     c_src):
            return True
        dm = re.search(r'(_t\d+) = mojo_word_untyped_from_keep \('
                       + re.escape(word) + r'\);', c_src)
        if dm and re.search(r'mojo_word_subscript \(' + re.escape(dm.group(1)) + r', ',
                            c_src):
            return True
    return False


class UnknownArityPairAgreement(unittest.TestCase):
    """The producer's append and the consumer's read use one representation."""

    @classmethod
    def setUpClass(cls):
        with open(EMIT_CALLS) as fh:
            src = fh.read()
        cls.c_src = gimple_codegen.compile_to_gimple(
            src, do_imports=False, filename='mojo/backend_gimple/emit_calls.py')

    def test_producer_stores_the_unknown_arity_pair_under_the_list_kind(self):
        kind = pair_append_kind(self.c_src)
        self.assertIsNotNone(
            kind,
            'no unknown-arity pair (mojo_list_new built from _st/_sv, marked a '
            'tuple) appended onto `out` in the emitted C')
        self.assertEqual(
            kind[0], 'l',
            "the unknown-arity pair is appended onto `out` under kind %r, not "
            "the list kind 'l' the consumer's accessor reads" % (kind[0],))

    def test_consumer_reads_the_pair_with_the_list_accessor(self):
        self.assertTrue(
            ELEMENT_READ.search(self.c_src),
            'no `mojo_list_get_untyped(arg_pairs, i)` read in the emitted C')
        self.assertTrue(
            consumer_subscripts_an_arg_pairs_read(self.c_src),
            'the element read from `arg_pairs` is not subscripted by '
            '`mojo_word_subscript` (the list-level subscript)')


if __name__ == '__main__':
    unittest.main()
