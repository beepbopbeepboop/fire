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
ELEMENT_READ = re.compile(r'(_t\d+) = mojo_list_get_untyped \(arg_pairs, _t\d+\);')


def producer_shape_present(c_src):
    return bool(PAIR_BUILD.search(c_src)) and bool(PAIR_APPEND.search(c_src))


def consumer_shape_present(c_src):
    for m in ELEMENT_READ.finditer(c_src):
        word = m.group(1)
        if re.search(r'mojo_word_subscript \(' + re.escape(word) + r', ', c_src):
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

    def test_consumer_reads_element_i_and_subscripts_the_word(self):
        self.assertTrue(ELEMENT_READ.search(self.c_src),
                        'no `mojo_list_get_untyped(arg_pairs, i)` read in the emitted C')
        self.assertTrue(consumer_shape_present(self.c_src),
                        'the element read from `arg_pairs` is not subscripted by '
                        '`mojo_word_subscript`')


if __name__ == '__main__':
    unittest.main()
