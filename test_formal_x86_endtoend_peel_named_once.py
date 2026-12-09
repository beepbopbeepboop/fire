#!/usr/bin/env python3
"""Each distinct peel fact for `list_literal_index` is named ONCE.

Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB (part 2).

`emit_value_facts` peels THIS step's store off every tracked cell with the
library's `mem_read_bytes_write_same` / `_above` / `_below` lemmas.  Spelled
inline, the same (kind, store address, cell) triple is re-elaborated at every
store step that repeats it: 108 above/below applications for 81 distinct
triples on `list_literal_index`, each carrying its own `(by decide)` side
condition.  This test emits the proof text (no Lean) and pins the dedup:
every distinct triple is exactly one named quantified `hpeel<j>` fact,
proved once, and every peel `rw` cites the name.

Fails before the fix (108 inline peel applications, 81 distinct, no named
peel facts) and passes after.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import formal.x86_64_endtoend_test as E


STEM = os.path.join(E.HERE, "examples", "list_literal_index.mojo")

#: The two above/below figures the part-1 baseline pins (above|below only),
#: and the `_same` figures it pins separately.  After the dedup the CITED
#: totals stay 108 / 12, the distinct triples stay 81 / 9, and each distinct
#: triple is spelled once, in its named fact's proof.
WANT_ABOVE_BELOW_TOTAL = 108
WANT_ABOVE_BELOW_DISTINCT = 81
WANT_SAME_TOTAL = 12
WANT_SAME_DISTINCT = 9
WANT_HVAL = 94
WANT_CELLS_HVAL = 940

_ABOVE_BELOW_FACT = re.compile(
    r"^\s*have (hpeel\d+) : ∀ \(m : Nat → UInt8\) \(v : UInt64\), "
    r"mem_read_bytes \(mem_write_bytes m (\d+) v 8\) (\d+) 8 "
    r"= mem_read_bytes m (\d+) 8 "
    r":= fun m v => mem_read_bytes_write_(above|below) m (\d+) v 8 8 (\d+) "
    r"\(by decide\)$")
_SAME_FACT = re.compile(
    r"^\s*have (hpeel\d+) : ∀ \(m : Nat → UInt8\) \(v : UInt64\), "
    r"mem_read_bytes \(mem_write_bytes m (\d+) v 8\) (\d+) 8 "
    r"= v &&& lowMask 8 "
    r":= fun m v => mem_read_bytes_write_same m (\d+) v 8$")
_INLINE_PEEL = re.compile(r"mem_read_bytes_write_(?:same|above|below)\b")


def _peel_facts(lines):
    """`[(name, kind, addr, cell, line)]` for every named peel fact, in order.

    A fact whose statement and proof disagree about its own address pair is
    not returned under either regex's triple: the captures are checked here,
    so a mismatched pair fails the test that reads the fact rather than
    silently counting as a different triple.
    """
    out = []
    for line in lines:
        m = _ABOVE_BELOW_FACT.match(line)
        if m:
            name, addr_s, cell_s, cell_s2, kind, addr_p, cell_p = m.groups()
            assert addr_s == addr_p and cell_s == cell_s2 == cell_p, line
            addr, cell = int(addr_s), int(cell_s)
            if kind == "above":
                assert addr + 8 <= cell, line
            else:
                assert cell + 8 <= addr, line
            out.append((name, kind, addr, cell, line))
            continue
        m = _SAME_FACT.match(line)
        if m:
            name, addr_s, cell_s, addr_p = m.groups()
            assert addr_s == cell_s == addr_p, line
            out.append((name, "same", int(addr_s), int(cell_s), line))
    return out


def _peel_cites(lines):
    """Every `hpeel<j>` cited by a peel `rw`, in emission order.

    The peel is the one `rw` the emitter writes as `<;> rw [hpeel…, …]`;
    restricting to that shape keeps a fact's own `have hpeel<j>` line and
    the closing multi-line `rw […]` out of the count.
    """
    out = []
    for line in lines:
        if "<;> rw [" in line:
            out.extend(re.findall(r"\bhpeel\d+\b", line))
    return out


def _hval_statements(lines):
    """The text of every `have hval{k} : …` statement, up to `:= by`."""
    out = []
    for i, line in enumerate(lines):
        if not re.match(r"\s*have hval\d+ :", line):
            continue
        body = []
        for j in range(i, len(lines)):
            body.append(lines[j])
            if ":= by" in lines[j]:
                break
        out.append("\n".join(body))
    return "\n".join(out)


class TestPeelsNamedOnce(unittest.TestCase):
    """`list_literal_index`: each distinct peel triple named exactly once."""

    @classmethod
    def setUpClass(cls):
        cls.text = E.emit_terminates(STEM)
        cls.lines = cls.text.split("\n")
        cls.facts = _peel_facts(cls.lines)
        cls.by_name = {name: (kind, addr, cell)
                       for name, kind, addr, cell, _line in cls.facts}
        cls.cites = _peel_cites(cls.lines)

    def test_each_distinct_triple_is_one_named_fact(self):
        names = [name for name, _k, _a, _c, _l in self.facts]
        self.assertEqual(
            names, ["hpeel%d" % i for i in range(len(names))],
            "named peel facts are not hpeel0.. in first-use order:\n  %s"
            % ", ".join(names[:5]))
        triples = [(kind, addr, cell)
                   for _n, kind, addr, cell, _l in self.facts]
        self.assertEqual(
            len(triples), len(set(triples)),
            "a peel triple is spelled by more than one named fact")
        above_below = [t for t in triples if t[0] != "same"]
        same = [t for t in triples if t[0] == "same"]
        self.assertEqual(len(above_below), WANT_ABOVE_BELOW_DISTINCT,
                         "above/below named facts: want %d distinct triples"
                         % WANT_ABOVE_BELOW_DISTINCT)
        self.assertEqual(len(same), WANT_SAME_DISTINCT,
                         "`same` named facts: want %d distinct triples"
                         % WANT_SAME_DISTINCT)

    def test_no_peel_is_spelled_inline_in_a_rw(self):
        inline = [line.strip() for line in self.lines
                  if "rw [" in line and _INLINE_PEEL.search(line)]
        self.assertEqual(
            inline, [],
            "a peel lemma is still spelled inline in a `rw` instead of "
            "citing its named fact:\n  %s" % "\n  ".join(inline[:3]))
        # The (by decide) side condition lives in the named fact, once per
        # distinct above/below triple, and on no peel `rw` line.
        rw_decides = sum(line.count("(by decide)") for line in self.lines
                         if "<;> rw [" in line and "hpeel" in line)
        self.assertEqual(rw_decides, 0,
                         "peel `rw` lines still carry a `(by decide)`")
        fact_decides = sum(line.count("(by decide)")
                           for _n, kind, _a, _c, line in self.facts
                           if kind != "same")
        self.assertEqual(fact_decides, WANT_ABOVE_BELOW_DISTINCT,
                         "above/below peel side conditions: want one "
                         "`(by decide)` per distinct triple (%d), proved "
                         "inside its named fact"
                         % WANT_ABOVE_BELOW_DISTINCT)

    def test_every_cite_names_a_fact_and_every_fact_is_cited(self):
        above_below_cites = [n for n in self.cites
                             if self.by_name.get(n, ("?",))[0] != "same"]
        same_cites = [n for n in self.cites
                      if self.by_name.get(n, ("?",))[0] == "same"]
        self.assertEqual(len(above_below_cites), WANT_ABOVE_BELOW_TOTAL,
                         "above/below peel cites: want the pre-dedup total "
                         "(%d applications), now citing names"
                         % WANT_ABOVE_BELOW_TOTAL)
        self.assertEqual(len(set(above_below_cites)),
                         WANT_ABOVE_BELOW_DISTINCT)
        self.assertEqual(len(same_cites), WANT_SAME_TOTAL)
        self.assertEqual(len(set(same_cites)), WANT_SAME_DISTINCT)
        undefined = sorted({n for n in self.cites if n not in self.by_name})
        self.assertEqual(undefined, [],
                         "peel `rw`s cite undefined facts: %s" % undefined)
        uncited = sorted(set(self.by_name) - set(self.cites))
        self.assertEqual(uncited, [],
                         "named peel facts no `rw` cites: %s" % uncited)

    def test_hval_facts_unchanged(self):
        hval = sum(1 for line in self.lines
                   if re.match(r"\s*have hval\d+ :", line))
        self.assertEqual(hval, WANT_HVAL)
        cells = len(re.findall(r"mem_read_bytes\b",
                                _hval_statements(self.lines)))
        self.assertEqual(cells, WANT_CELLS_HVAL,
                         "cell conjuncts in `hval` statements moved; this "
                         "part changes how peels are cited, not what is "
                         "stated")


if __name__ == "__main__":
    unittest.main()
