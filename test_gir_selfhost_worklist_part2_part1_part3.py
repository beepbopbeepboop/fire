#!/usr/bin/env python3
"""GIR self-host worklist part 2 part 1 part 3: the unknown-arity pair's producer
and consumer agree on ONE representation.

The arm: `f(*x)` where `x` is a list/tuple VARIABLE of unknown arity (no recorded
slot types, not a literal). The producer (`lower_call_arg_pairs`, the
`out.append((_st, _sv))` pass-through arm) builds the pair and appends it to
`out`; the consumer (`_expand_sole_spread_into_fixed_slots`) reads element `i` of
`arg_pairs` back and reads the pair's `[0]` / `[1]` slots from it. The self-hosted
binary raised `object is not subscriptable` here when the two disagreed on the
pair's representation (the pair was a list the producer stored under a list
kind, but the consumer subscripted a word that was not that list).

This test pins the agreement, read from the C the reference compiler emits for
the file that contains both sides (`mojo/backend_gimple/emit_calls.py`):

  producer  the pass-through pair is built with `mojo_list_new()` (its ctype
            string appended with `mojo_list_append_str`, its value with
            `mojo_list_append_word`, marked a tuple) and appended onto `out`
            under the LIST kind 'l' -- `mojo_list_append_kinded(out, <pair>, 'l',
            ...)`. The pair IS a list, so it is stored as one.
  consumer  element `i` of `arg_pairs` is read inside
            `_expand_sole_spread_into_fixed_slots` with the fused keep-None
            load (`mojo_list_get_untyped_keep_none` +
            `mojo_word_untyped_from_keep` + `mojo_box_word` + a `(MojoList *)`
            cast), and the cast list pointer is read at the pair's `[0]` /
            `[1]` indices through their own typed accessors --
            `mojo_list_get_str_checked` at 0 (the `_at` ctype-string slot)
            and `mojo_list_get_int_fast` at 1 (the `_av` slot). There is no
            `mojo_word_subscript` of the pair word at HEAD: the typed
            accessors on the cast pointer are the read. The consumer half is
            scoped to that function's emitted body (sibling part 2's
            `consumer_slice`, behind the imported `consumer_pair_indices`)
            and requires both per-index
            chains, so an identical read elsewhere in the file cannot
            satisfy it -- the old whole-file anywhere-match is gone.

The two halves are linked: the append this test checks is the one that FOLLOWS
the `(_st, _sv)` pair build (the unknown-arity arm's own append), not some other
arm's. If the producer stored the pair under a non-list kind, the keep-None
read would not hand back the bare pair list pointer the `(MojoList *)` cast
and the typed accessors expect -- a kind-'l' slot is its own answer
(`mojo_list_get_boxed` returns `l->data[idx]` for a list slot; every other
kind is boxed) -- so the pair the consumer reads would not be the pair the
producer stored, and this test would fail.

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

# Sibling part 2 measures the same consumer and already owns the scoped
# per-index patterns (`consumer_slice` + `PAIR_READ_0` / `PAIR_READ_1` behind
# `consumer_pair_indices`). Import them rather than spelling the chain a
# third time; both files sit in `test_suite.py`'s UNREGISTERED table, so the
# import registers no gate job.
from test_gir_selfhost_worklist_part2_part1_part2 import consumer_pair_indices  # noqa: E402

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

# The consumer's scoped per-index reads are imported from sibling part 2
# (`consumer_pair_indices`): the fused keep-None load, `mojo_box_word`
# re-box, `(MojoList *)` cast, and each slot's own typed accessor, searched
# only in `_expand_sole_spread_into_fixed_slots`'s emitted body. No local
# spelling of that chain lives here.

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

    def test_consumer_reads_the_pair_with_the_typed_list_accessors(self):
        indices = consumer_pair_indices(self.c_src)
        self.assertTrue(
            {0, 1} <= indices,
            'no fused keep-None pair read (`mojo_list_get_untyped_keep_none` + '
            '`mojo_word_untyped_from_keep` + `mojo_box_word` + `(MojoList *)` '
            'cast) at both pair indices in '
            '`_expand_sole_spread_into_fixed_slots` in the emitted C '
            '(index 0 via `mojo_list_get_str_checked`, index 1 via '
            '`mojo_list_get_int_fast`; found indices %r)' % (sorted(indices),))


if __name__ == '__main__':
    unittest.main()
