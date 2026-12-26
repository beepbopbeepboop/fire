#!/usr/bin/env python3
"""Pin the generated-text cost shape of the two over-ceiling x86 end-to-end proofs.

Bug: FORMAL_x86_endtoend_memory_ceiling_over8GB (parts 1-3; part 2 named
each distinct peel fact once, part 3 each register-only form's memory fact).

`wide_expr` and `list_literal_index` each exceed the 8192 MB ceiling when Lean
elaborates their generated proofs, and a real peak measurement costs ~25-40
minutes of wall time (`formal/proof_memory_peaks.json`).  No fast test can use
the peak as its signal.  This test instead pins the *text* the emitter
produces for both stems, so the reductions in parts 2 and 3 can be iterated
and regression-checked without running Lean, and part 4 can tell whether a
text reduction coincided with a peak reduction.

The emitter is `formal.x86_64_endtoend_test.emit_terminates`; nothing here
builds a proof or runs Lean.  Every count below is a regex over that text, and
the helpers that do the counting are the definition of each number.

When a reduction lands, its commit updates the pinned numbers in `PINNED`
below in the same change.  A count that moves without a pin update fails
here on purpose.
"""
import os
import re
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "tools"))

import formal.build as B
import formal.x86_64_endtoend_test as E


STEMS = ("wide_expr", "list_literal_index")

#: Measured 2026-12-08 (text-only emission).  Keys match the helpers below.
#: Parts 2+3 (named peels and named per-form memory facts, same day, landed
#: together): `list_literal_index` chars and `by_decide` move with the named
#: facts, and each peel total drops to its distinct count (108 -> 81
#: above/below, 12 -> 9 same) because each triple is now spelled once, in its
#: `hpeel<j>` fact's proof; every structural count is unchanged.  `wide_expr`
#: has no peels, so its peel counts stay 0 and its numbers are part 3's.
#:
#: 2026-12-10, the shift-count fact (the `list_literal_index` free-variable
#: bug; the doc that names it is the one this change's follow-up measurement
#: deletes): `list_literal_index`'s three `shl` steps gain an
#: `hcnt{k}` fact and one more `rw` line in each of their `hs` proofs, so its
#: chars move and `hcnt` is 3.  `by_decide` does NOT move: the fact is proved
#: by `_BYTES` (`native_decide`), like every other closed fact about `rc`.
#: `wide_expr` has no shift step at all, which its 0 pins.
#: 2026-12-10, the per-path step macros (`_step_simp` in
#: `formal/x86_64_endtoend_test.py`, split form only): each step's `simp` list
#: no longer spells its path's definition names, which move into one macro per
#: distinct tuple. `wide_expr`'s text shrinks 525226 -> 423108 chars
#: (measured on master 2026-12-12, one char above the subject branch's
#: hand-read 525225 -> 423107; the `list_literal_index` pin's own one-char
#: drift is a separate, already-filed correction and is not this change), and
#: `x86_eff_addr` (a definition in every such list) drops 1075 -> 190 because
#: its occurrences are now in the macro bodies. Every other pin is unchanged.
#: 2026-12-19, heartbeat budget (`FORMAL_x86_endtoend_list_literal_index_
#: heartbeat_timeout`): both stems are longer than one `_HEARTBEAT_CHUNK`, so
#: the file's own `set_option maxHeartbeats` is priced from the emitted step
#: count instead of the flat 20,000,000.  That one line is the whole text
#: difference from the pre-fix emission, so the chars move by the extra digits
#: only: `wide_expr` 20,000,000 -> 1,200,000,000 (+2) and `list_literal_index`
#: 20,000,000 -> 180,000,000 (+1).  No structural count moves -- the budget is
#: one option line, not a fact.
#:
#: 2026-12-21, sequential step emission: each step's `x86_exec_go_exit_step`
#: rewrite is emitted immediately after its facts (one `rw` or `simp +decide
#: only` per step, plus `clear` of dead hypotheses) instead of being kept for
#: one closing rewrite over the whole path.  `wide_expr` is the lockstep
#: multi-disjunct case: `by_decide` drops 914 -> 11 because the rule itself
#: carries `decide` and a `simp +decide only` rewrites all eleven disjuncts at
#: once, while `x86_eff_addr` rises 194 -> 360 because each step's local
#: `simp` set now names the definitions it needs instead of sharing one hoisted
#: path bundle.  Every other structural count stays put; on this Linux ELF
#: host the measured `chars` are `wide_expr` 382632 and `list_literal_index`
#: 309398 (the Mach-O `PINNED` values keep the measured 3027/1998-char format
#: deltas: 385659 / 311396).
#:
#: **The image-dependent two fields are per HOST FORMAT.**  `compile_formal`
#: defaults to `default_format` (Mach-O on macOS, ELF on Linux), and the two
#: containers have different byte/shape text: the image bytes and their
#: `native_decide` byte facts differ (extern calls are stubs on Mach-O and
#: GOT slots on ELF).  Every OTHER field is identical on both -- verified by
#: the ELF measurements below against the Mach-O pins.  `PINNED` is the
#: Mach-O shape (the 2026-12-08..12 values plus this budget line's +2/+1
#: chars); `_ELF_PINS` is the same two stems measured on Linux x86-64 ELF
#: 2026-12-19 (with the budget line emitted): image chars 405806 / 306165,
#: max native_decide on a line 1253 / 799.  A host of neither format refuses
#: rather than guessing.
#: 2026-12-23, Mach-O char refresh (`FORMAL_x86_endtoend_cost_baseline_pins_
#: stale`): the Mach-O text of both stems moved after the pins were set
#: (`wide_expr` 385659 -> 385818, `list_literal_index` 311396 -> 311393).  Every
#: structural count is unchanged and the ELF text is unchanged (`_ELF_PINS`
#: still matches it exactly).  The move comes from the x86-64 codegen churn
#: since the pins (`formal/x86_64_codegen.py` and the Python-program lane); it
#: is intended, not a regression: the current texts were proved by Lean 4.32.2
#: on arm64-darwin, returncode 0, 2026-12-23 (`formal/proof_memory_peaks.json`:
#: `wide_expr` sha256 3015a501..., `list_literal_index` sha256 722eefc0...).
PINNED = {
    "wide_expr": {
        "chars": 385817,
        "hval": 5,
        "hmem": 155,
        "hs": 178,
        "hstep": 178,
        "hdec": 1,
        "hcnt": 0,
        "cells_hval": 35,
        "peel_above_below_total": 0,
        "peel_above_below_distinct": 0,
        "peel_same_total": 0,
        "peel_same_distinct": 0,
        "by_decide": 11,
        "x86_eff_addr": 360,
        "hmem_simp_only_total": 0,
        "hmem_simp_only_distinct": 0,
        "mem_fact_theorems": 16,
        "mem_fact_simp_only": 16,
        "native_decide_max_line": 1231,
    },
    "list_literal_index": {
        "chars": 311392,
        "hval": 94,
        "hmem": 86,
        "hs": 98,
        "hstep": 98,
        "hdec": 9,
        "hcnt": 3,
        "cells_hval": 940,
        "peel_above_below_total": 81,
        "peel_above_below_distinct": 81,
        "peel_same_total": 9,
        "peel_same_distinct": 9,
        "by_decide": 180,
        "x86_eff_addr": 228,
        "hmem_simp_only_total": 0,
        "hmem_simp_only_distinct": 0,
        "mem_fact_theorems": 17,
        "mem_fact_simp_only": 17,
        "native_decide_max_line": 787,
    },
}

#: Image-dependent pins per non-default host format, keyed by
#: `formal.build.default_format("x86_64")`.  Only the fields whose value is a
#: property of the emitted container's bytes differ from `PINNED` (Mach-O).
_ELF_PINS = {
    "wide_expr": {
        "chars": 382632,
        "native_decide_max_line": 1253,
    },
    "list_literal_index": {
        "chars": 309398,
        "native_decide_max_line": 799,
    },
}

_PEEL_ABOVE_BELOW = re.compile(r"mem_read_bytes_write_(?:above|below)\b")
_PEEL_SAME = re.compile(r"mem_read_bytes_write_same\b")
_PEEL_ANY = re.compile(r"mem_read_bytes_write_(?:same|above|below)\b")


def _lines(text):
    return text.split("\n")


def _count_lines(lines, pattern):
    return sum(1 for line in lines if re.match(pattern, line))


def _hval_statements(lines):
    """The text of every `have hval{k} : …` statement, up to its `:= by`.

    A statement can span many lines (the conjunction of every tracked field),
    so it is collected from the `have` line down to the first line carrying
    `:= by`.
    """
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


_PEEL_FACT_APP = re.compile(r":= fun m v => (mem_read_bytes_write_.*)$")


def _peel_items(lines):
    """Every spelled `mem_read_bytes_write_*` peel application, wherever it lives.

    Two spellings, one count.  Inline (the pre-part-2 shape): the peel is
    emitted as `<;> rw [a, b, c, …]`, one application per top-level item, and
    splitting on top-level commas (not on every occurrence of the name) keeps
    a `(by decide)` argument inside its own item.  Named (part 2): each
    distinct triple is spelled once, as the proof application of its
    `have hpeel<j> : ∀ m v, … := fun m v => mem_read_bytes_write_…` fact, and
    the `rw` cites the name — so the total drops to the distinct count while
    the distinct count itself is unchanged.  Counting both spellings keeps
    the pinned numbers comparable across the change, and a regression to
    either spelling moves them.
    """
    items = []
    for line in lines:
        m = _PEEL_FACT_APP.search(line)
        if m and re.match(r"\s*have hpeel\d+ :", line):
            items.append(m.group(1).strip())
            continue
        if "rw [" not in line:
            continue
        s = line[line.index("rw [") + len("rw ["):]
        depth = 0
        cur = ""
        for ch in s:
            if ch in "([":
                depth += 1
            elif ch in ")]":
                if depth == 0:
                    break
                depth -= 1
            if ch == "," and depth == 0:
                items.append(cur.strip())
                cur = ""
            else:
                cur += ch
        items.append(cur.strip())
    return [it for it in items if it.startswith("mem_read_bytes_write_")]


def _hmem_proof_lines(lines):
    """The proof lines of every `have hmem{k} :` fact, its OWN block only.

    A block runs from the `have` to the next line at its indentation, so a
    `simp only [` in the NEXT step's proof is not read as this fact's.
    """
    out = []
    for i, line in enumerate(lines):
        m = re.match(r"(\s*)have hmem\d+ :", line)
        if not m:
            continue
        indent = len(m.group(1))
        block = []
        for nxt in lines[i + 1:]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= indent:
                break
            block.append(nxt.strip())
        out.append(block)
    return out


def _hmem_simp_only_lines(lines):
    """The `simp only [` lines inside `have hmem{k}` proofs.  Zero once each
    hmem is a one-line application of its form's named fact."""
    return [b for block in _hmem_proof_lines(lines) for b in block
            if "simp only [" in b]


def _mem_fact_simp_lines(lines):
    """The `_MEM_LEMMAS` simp of each named register-only memory fact, one per
    distinct form: the only place the memory lemmas are spelled."""
    return [l.strip() for l in lines if "first | rfl | simp only [" in l]


def _measure(stem):
    text = E.emit_terminates(os.path.join(E.HERE, "examples", stem + ".mojo"))
    lines = _lines(text)
    hval_text = _hval_statements(lines)
    peel_items = _peel_items(lines)
    above_below = [p for p in peel_items if not p.startswith("mem_read_bytes_write_same")]
    same = [p for p in peel_items if p.startswith("mem_read_bytes_write_same")]
    simp = _hmem_simp_only_lines(lines)
    return {
        "chars": len(text),
        "hval": _count_lines(lines, r"\s*have hval\d+ :"),
        "hmem": _count_lines(lines, r"\s*have hmem\d+ :"),
        "hs": _count_lines(lines, r"\s*have hs\d+ "),
        "hstep": _count_lines(lines, r"\s*have hstep\d+ "),
        "hdec": _count_lines(lines, r"\s*have hdec\d+ "),
        # The per-shift-step image byte the successor's `if` reads; see
        # `_shift_count_fact` in the emitter and the pin's own note above.
        "hcnt": _count_lines(lines, r"\s*have hcnt\d+ :"),
        # Memory-cell conjuncts: every `mem_read_bytes <recv>.mem …` inside an
        # hval statement (`s{k}.mem` cells and the `i0.mem` initial cells).
        "cells_hval": len(re.findall(r"mem_read_bytes\b", hval_text)),
        "peel_above_below_total": len(above_below),
        "peel_above_below_distinct": len(set(above_below)),
        "peel_same_total": len(same),
        "peel_same_distinct": len(set(same)),
        "by_decide": text.count("(by decide)"),
        "x86_eff_addr": text.count("x86_eff_addr"),
        "hmem_simp_only_total": len(simp),
        "hmem_simp_only_distinct": len(set(simp)),
        "mem_fact_theorems": _count_lines(lines, r"theorem x86_mem_fact_\w+ "),
        "mem_fact_simp_only": len(_mem_fact_simp_lines(lines)),
        "native_decide_max_line": max(
            (line.count("native_decide") for line in lines), default=0),
    }


_CACHE = {}


def _measured(stem):
    if stem not in _CACHE:
        _CACHE[stem] = _measure(stem)
    return _CACHE[stem]


class TestCostBaseline(unittest.TestCase):
    """Each stem's generated text matches the pinned shape, field by field."""

    def _check(self, stem):
        fmt = B.default_format("x86_64")
        self.assertIn(fmt, ("elf", "macho"),
                      "no cost-baseline pins for host format %r" % (fmt,))
        got = _measured(stem)
        want = dict(PINNED[stem])
        if fmt == "elf":
            want.update(_ELF_PINS[stem])
        self.assertEqual(sorted(got), sorted(want),
                         "%s: pin and measurement name different fields" % stem)
        diffs = ["  %s: pinned %d, measured %d" % (k, want[k], got[k])
                 for k in sorted(want) if got[k] != want[k]]
        self.assertEqual(
            diffs, [],
            "%s: generated text no longer matches the pinned cost shape.  If the "
            "change is deliberate, update PINNED in test_formal_x86_endtoend_"
            "hval_cost_baseline.py in the same commit:\n%s"
            % (stem, "\n".join(diffs)))

    def test_wide_expr(self):
        self._check("wide_expr")

    def test_list_literal_index(self):
        self._check("list_literal_index")


if __name__ == "__main__":
    unittest.main()
