#!/usr/bin/env python3
"""The builtin refusal WORDING is a contract, and this file pins it at its
source, in milliseconds, instead of only through the end-to-end harness.

    python3 test_formal_builtin_refusal_wording.py [-v]

`model.builtin_binding_refusal` words a builtin refusal two ways, and the two
wordings are a partition with three readers:

  * a `NOT_LOWERED_BUILTINS` name (the table's rows minus `abs`/`pow`/`round`,
    which are in that table too but `FOREIGN_ABI_BUILTINS` is checked FIRST,
    by design):
        "<name>(...) is not lowered on this path: <the table's own reason>."
  * a `FOREIGN_ABI_BUILTINS` name (`abs`, `pow`, `round`):
        "<name>(...) is refused on this path rather than bound to the C
         library's function of that name: <the C signature and the measured
         wrong answer>."

The three readers of the two wordings:

  1. the build's own refusal output — `test_formal_builtins_conformance.py`
     needles the opening clauses ("`max(...)` is not lowered on this path")
     and the C signatures ("int abs(int)"), so a wording change moves whole
     groups of that table at once;
  2. `tools/formal_proof_breadth.py`'s `UNLOWERED_CALLEE_MARKS` — the two
     census markers, "one per emitter of the message, and both are contracts
     rather than wording": a refusal carrying either marker is a fact about
     the PROGRAM and the census gives it a class of its own;
  3. `tools/formal_sweep.py`'s `_EXTERN_BUILD_MARK`, which quotes the first.

WHY A PIN AT THIS LEVEL, and the drift it exists for. On 2026-12-10
162f29ec8 reworded the NOT_LOWERED family's opening to "is refused on this
path: ..." — one-sidedly: the conformance needles still expected "is not
lowered on this path", the x86-64 parity case `an_unlowered_callee_names_the_call`
went red on a registered gate job over a message rather than a behaviour, and
BOTH census markers stopped matching (the drifted sentence carries neither),
so the proof census could no longer classify these refusals at all. 07a33a9d7
restored the wording and the conformance table went green with it (14 of 14
groups). This file is the cheap half of that defense: the conformance harness
measures the table through two full builds per case and is registered nowhere,
so a wording drift is visible in it only when somebody runs it by hand — here
the same contract is asserted over EVERY row of BOTH tables, on the string
producer itself, with no build.

What is pinned, per family, over every name:

  * the canonical opening clause, verbatim;
  * for NOT_LOWERED: the message ends with the table's own reason VERBATIM —
    `not_lowered_builtin_refusal`'s docstring states the contract ("the table
    is what says what lowering each name would take and a second wording would
    be a second answer");
  * for FOREIGN_ABI: the sentence names the C function whose namesake would be
    bound, which is the half of that family's job a reader has to act on;
  * every message carries one of the census's own markers, read from
    `UNLOWERED_CALLEE_MARKS` rather than restated here, so the census and this
    pin cannot drift apart silently;
  * a name in no table is NOT refused here (None), because a refusal from this
    function for a name the build compiles would be the false refusal the
    table's own header says a missing name must not be.

The PRE-PASS message (`not_lowered_builtin_refusal`, "`<name>(...)>` is not
lowered on this path, and the reason is a property of the NAME rather than of
the link line") is the other producer of the first opening, and the
conformance harness needs it end-to-end; pinning it here would mean building
AST fixtures for a string the harness already measures through real builds, so
it is not repeated.
"""
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from formal import model as M                              # noqa: E402
from tools.formal_proof_breadth import UNLOWERED_CALLEE_MARKS  # noqa: E402

# The C signatures the FOREIGN_ABI family must name — the same three the
# conformance table's `foreignabi` group needles, and the measured wrong
# answers each sentence carries live in the message's prose, not here.
_FOREIGN_SIGNATURES = {
    "abs": "int abs(int)",
    "pow": "double pow(double, double)",
    "round": "double round(double)",
}

# The two families' openings, spelled once. The drift made the first family
# wear the second's, which is why both are asserted and the partition is the
# point rather than either sentence alone.
_NOT_LOWERED_OPENING = "is not lowered on this path"
_FOREIGN_OPENING = ("is refused on this path rather than bound to the "
                    "C library's function of that name")


class BuiltinRefusalWording(unittest.TestCase):

    def _not_lowered_names(self):
        """The names `builtin_binding_refusal` REFUSES in the NOT_LOWERED
        family: NOT_LOWERED_BUILTINS minus two partitions of it.

        * `FOREIGN_ABI_BUILTINS` (`abs`/`pow`/`round`) are rows of both tables
          by design, and `builtin_binding_refusal` asks FOREIGN_ABI first (its
          sentence is the strictly better one: it names the C function whose
          namesake would be bound), so those belong to the next test.
        * `LOWERED_CALL_SHAPED_BUILTINS` (`float`) are rows of the table for
          the VALUE model's sake, but their CALL is lowered by the conversion
          path, so `builtin_binding_refusal` returns None for them on purpose
          (see `test_a_call_shaped_lowered_name_is_not_refused_here`). A pin
          that demanded a refusal for them would demand the false refusal the
          table's own header forbids."""
        return [name for name in M.NOT_LOWERED_BUILTINS
                if name not in M.FOREIGN_ABI_BUILTINS
                and name not in M.LOWERED_CALL_SHAPED_BUILTINS]

    def test_every_not_lowered_name_is_worded_the_canonical_way(self):
        """The canonical opening over EVERY row, and the table's own reason
        quoted VERBATIM at the end — the contract the conformance needles and
        the census markers both read. A row's reason may be reworded as the
        measurement behind it sharpens; the opening and the verbatim quote may
        not, because three readers key on them."""
        self.assertTrue(M.NOT_LOWERED_BUILTINS,
                        "the table emptied; the partition moved elsewhere")
        for name in self._not_lowered_names():
            with self.subTest(name=name):
                msg = M.builtin_binding_refusal(name)
                self.assertIsNotNone(msg, name)
                self.assertTrue(
                    msg.startswith(f"{name}(...) {_NOT_LOWERED_OPENING}: "),
                    f"{name}: {msg!r}")
                self.assertTrue(
                    msg.endswith(M.NOT_LOWERED_BUILTINS[name] + "."),
                    f"{name} must quote its table row verbatim: {msg!r}")

    def test_every_refusal_carries_a_census_marker(self):
        """The census contract, asked of the producer: every message this
        function makes carries one of `UNLOWERED_CALLEE_MARKS`' own markers,
        read from the census rather than restated here. This is the assertion
        the drift broke on BOTH families at once — "is refused on this path:
        <reason>" carries neither marker, so every such refusal fell out of
        the census's class of its own and was misread as something about the
        link line."""
        for name in self._not_lowered_names():
            with self.subTest(name=name):
                msg = M.builtin_binding_refusal(name)
                self.assertTrue(
                    any(mark in msg for mark in UNLOWERED_CALLEE_MARKS),
                    f"{name}: no census marker in {msg!r}")
        for name in sorted(M.FOREIGN_ABI_BUILTINS):
            with self.subTest(name=name):
                msg = M.builtin_binding_refusal(name)
                self.assertTrue(
                    any(mark in msg for mark in UNLOWERED_CALLEE_MARKS),
                    f"{name}: no census marker in {msg!r}")

    def test_the_foreign_abi_family_keeps_its_own_sentence(self):
        """`abs`/`pow`/`round` refuse in the OTHER family's words, and that
        is the whole point of the family: the C library DEFINES all three, so
        the sentence has to say the image refused to BOUND a C function of
        that name — "not lowered on this path" would tell a reader the C
        library lacks them, which is the silent absence this family exists to
        name. The measured wrong answers (`pow(10, 2)` answered 0, `round(7)`
        answered 7 on arm64 and 0 on x86-64, `abs(2**40+5)` answered 5) ride
        in the prose; the signature is what is pinned here."""
        for name, sig in sorted(_FOREIGN_SIGNATURES.items()):
            with self.subTest(name=name):
                self.assertIn(name, M.FOREIGN_ABI_BUILTINS)
                msg = M.builtin_binding_refusal(name)
                self.assertIsNotNone(msg, name)
                self.assertTrue(
                    msg.startswith(f"{name}(...) {_FOREIGN_OPENING}: "),
                    f"{name}: {msg!r}")
                self.assertIn(sig, msg, f"{name}: {msg!r}")
                # The partition: this family must not wear the other's
                # opening, the way the drift made the other wear this one's.
                self.assertNotIn(_NOT_LOWERED_OPENING, msg, name)

    def test_a_call_shaped_lowered_name_is_not_refused_here(self):
        """`LOWERED_CALL_SHAPED_BUILTINS` names sit in NOT_LOWERED_BUILTINS
        for the value model's sake, but their CALL is lowered by the
        conversion path (`float(x)` is an integer-to-double conversion that
        both emitters build). This function returning a refusal for them
        would refuse `float(x)` before the conversion could lower it, so the
        contract is None — and the exemption must be a real row, not a stale
        name, or the exemption silently does nothing."""
        self.assertTrue(M.LOWERED_CALL_SHAPED_BUILTINS,
                        "the call-shaped set emptied; the exemption moved")
        for name in sorted(M.LOWERED_CALL_SHAPED_BUILTINS):
            with self.subTest(name=name):
                self.assertIn(name, M.NOT_LOWERED_BUILTINS)
                self.assertIsNone(M.builtin_binding_refusal(name), name)

    def test_a_name_in_no_table_is_not_refused_by_this_function(self):
        """The boundary of the producer: a name in neither table returns
        None, so the normal call lowering handles it. This function refusing
        a name the build compiles or binds would be the false refusal the
        table's own header says a missing name must not be — and the emitters
        ask their own three questions (compiles, binds, imports) before this
        sentence is ever reached for a real program."""
        self.assertIsNone(M.builtin_binding_refusal("no_such_builtin_here"))


if __name__ == '__main__':
    unittest.main()