#!/usr/bin/env python3
"""Each register-only FORM's memory-invariance fact is stated once, and every
`hmem{k}` applies it.

Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB (part 3).

`wide_expr` has 155 register-only steps, and before this change every one of
them proved `have hmem{k} : s{k}.mem = s{k-1}.mem` with its own
`rw [hs]; all_goals first | rfl | simp only [<the _MEM_LEMMAS>]`: 155 identical
simp-only lines, each re-deriving the same projection through the same
successor wrapper.  The emitter now states ONE quantified fact per distinct
register-only form (`x86_mem_fact_<form>`, over the form's own `_SUCCS`
template), proves it once with the `_MEM_LEMMAS` simp, and makes each `hmem{k}`
a one-line application of its form's fact.

This is a text-only test: it emits `wide_expr.mojo` and checks the shape, and
runs no Lean.  The shape it pins is the one the Lean check needs: every
`hmem` cites a fact that is defined exactly once, the `_MEM_LEMMAS` simp
appears once per fact and never inside an `hmem` proof, and the structural
counts (`hs`, `hstep`, `hval`, `hmem`) are unchanged.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import formal.x86_64_endtoend_test as E


_FACT = re.compile(r"^theorem (x86_mem_fact_\w+) ")
_HMEM = re.compile(r"^\s*have hmem(\d+) : ")
_APPLY = re.compile(r"^\s*all_goals exact (x86_mem_fact_\w+)((?: _)+)\s*$")
_SIMP_ONLY = "first | rfl | simp only ["


def _emitted_lines(stem="wide_expr"):
    text = E.emit_terminates(os.path.join(E.HERE, "examples", stem + ".mojo"))
    return text.split("\n")


def _facts(lines):
    """name -> the lines of its `theorem` block (header through its proof)."""
    out, cur, name = {}, None, None
    for line in lines:
        m = _FACT.match(line)
        if m:
            name, cur = m.group(1), []
            out.setdefault(name, []).append(cur)
            cur.append(line)
            continue
        if cur is not None:
            if line.strip() == "":
                cur, name = None, None
            else:
                cur.append(line)
    return out


def _hmem_applications(lines):
    """For each `have hmem{k}`: (k, the fact it applies, its `_` count), or None."""
    out = []
    for i, line in enumerate(lines):
        m = _HMEM.match(line)
        if not m:
            continue
        app = None
        for j in range(i + 1, min(i + 4, len(lines))):
            a = _APPLY.match(lines[j])
            if a:
                app = (m.group(1), a.group(1), a.group(2).count("_"))
                break
        out.append(app)
    return out


class TestHmemNamedOnce(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lines = _emitted_lines("wide_expr")
        cls.facts = _facts(cls.lines)
        cls.apps = _hmem_applications(cls.lines)

    def test_every_hmem_applies_a_named_fact(self):
        missing = [i + 1 for i, app in enumerate(self.apps) if app is None]
        self.assertEqual(missing, [],
                         "hmem facts whose proof is not a one-line application "
                         "of a named fact (first few): %s" % missing[:5])
        self.assertEqual(len(self.apps), 155)

    def test_every_applied_fact_is_defined_once(self):
        for k, name, _ in filter(None, self.apps):
            self.assertIn(name, self.facts, "hmem%s cites undefined %s" % (k, name))
            self.assertEqual(len(self.facts[name]), 1,
                             "%s is defined more than once" % name)

    def test_one_named_fact_per_distinct_form(self):
        applied = {name for _, name, _ in filter(None, self.apps)}
        self.assertEqual(sorted(self.facts), sorted(applied),
                         "the named facts are not exactly the ones applied")
        self.assertEqual(len(self.facts), 16)

    def test_application_arity_matches_fact(self):
        # `_` count is 1 (the state) + the fact's value binders.
        for k, name, underscores in filter(None, self.apps):
            header = " ".join(self.facts[name][0])
            binders = re.findall(r"\(arg_\w+ : [^)]*\)", header)
            self.assertEqual(underscores, 1 + len(binders),
                             "hmem%s applies %s with %d holes; it takes %d"
                             % (k, name, underscores, 1 + len(binders)))

    def test_memory_lemma_simp_is_spelled_once_per_fact_only(self):
        simp_lines = [line for line in self.lines if _SIMP_ONLY in line]
        self.assertEqual(len(simp_lines), len(self.facts),
                         "the _MEM_LEMMAS simp should be spelled once per named "
                         "fact and nowhere else")
        for i, line in enumerate(self.lines):
            if _HMEM.match(line):
                nxt = self.lines[i + 1:i + 4]
                self.assertFalse(any(_SIMP_ONLY in x or "x86_set_reg_mem" in x
                                     for x in nxt),
                                 "hmem proof at line %d re-lists the memory "
                                 "lemmas" % (i + 1))

    def test_structure_unchanged(self):
        text = "\n".join(self.lines)
        self.assertEqual(len(re.findall(r"^\s*have hs\d+ ", text, re.M)), 178)
        self.assertEqual(len(re.findall(r"^\s*have hstep\d+ ", text, re.M)), 178)
        self.assertEqual(len(re.findall(r"^\s*have hval\d+ ", text, re.M)), 5)
        self.assertEqual(len(re.findall(r"^\s*have hmem\d+ ", text, re.M)), 155)


if __name__ == "__main__":
    unittest.main()
