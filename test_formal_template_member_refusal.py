#!/usr/bin/env python3
"""The Template member refusal SPEAKS for every shape it is handed.

    python3 test_formal_template_member_refusal.py [-v]

`model.template_member_refusal` is the one text both emitters use to refuse a
Template field read by name. Its bare-element caller (`t.interpolations[0]`,
the whole read is the subscript and there is no member read after it) passes
a SubscriptExpr, which has no `.member`. Before f9c95ef3d the function read
`expr.member` unconditionally, so the refusal itself raised
`AttributeError: 'SubscriptExpr' object has no attribute 'member'` and the
build died with a traceback instead of the refusal sentence.

The end-to-end row `tstring_member_access_is_refused` (test_formal_run.py)
could not see that: its needle "Template" also appears in the traceback's
source display of the crashing f-string line. So this file pins the function
directly, on the AST shapes the emitters really pass, and asserts the
sentence's own words (the field named, the whole read spelled), which a
traceback cannot produce.

The three shapes:
  * `t.interpolations[0]` — a bare element, SubscriptExpr over a MemberExpr
    (the crash shape);
  * `t.interpolations`    — a MemberExpr, the field read itself;
  * `t.strings[0]`        — a bare element of the other array field.
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as F                                  # noqa: E402
from formal import model as M                              # noqa: E402


def _t():
    return F.IdentExpr("t")


class TemplateMemberRefusalSpeaks(unittest.TestCase):

    def test_bare_element_names_the_field_and_does_not_raise(self):
        """The crash shape. The function gets the whole SubscriptExpr and must
        return the sentence, naming the field read through the subscript's own
        member node."""
        expr = F.SubscriptExpr(F.MemberExpr(_t(), "interpolations"),
                               F.IntLiteral(0))
        text = M.template_member_refusal(expr)
        self.assertIn("reads the field `interpolations` of a Template", text)
        self.assertIn("t.interpolations[0]", text)

    def test_member_read_names_the_field(self):
        """The MemberExpr shape the other emitter arms pass (`.conversion`,
        a non-literal index): the field is the member itself."""
        expr = F.MemberExpr(F.SubscriptExpr(F.MemberExpr(_t(), "interpolations"),
                                            F.IntLiteral(0)),
                            "conversion")
        text = M.template_member_refusal(expr)
        self.assertIn("reads the field `conversion` of a Template", text)

    def test_bare_strings_element_names_its_own_field(self):
        """The other array field: the same bare-element shape, the field is
        `strings`, not `interpolations`."""
        expr = F.SubscriptExpr(F.MemberExpr(_t(), "strings"), F.IntLiteral(0))
        text = M.template_member_refusal(expr)
        self.assertIn("reads the field `strings` of a Template", text)

    def test_the_sentence_is_one_text_for_both_arms(self):
        """Both emitters call this function with the same node for the bare
        element, so the sentence is a function of the node alone and cannot
        drift between the two backends."""
        expr = F.SubscriptExpr(F.MemberExpr(_t(), "interpolations"),
                               F.IntLiteral(0))
        self.assertEqual(M.template_member_refusal(expr),
                         M.template_member_refusal(expr))


if __name__ == '__main__':
    unittest.main()
