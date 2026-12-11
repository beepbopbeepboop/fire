#!/usr/bin/env python3
"""A lambda that captures an enclosing function's local is refused IN THE LIFT.

The formal path lifts a lambda to a module-level function of the lambda's OWN
declared parameters (`formal/build.py`'s `_lift_lambdas`); no call site passes
an environment, so a name the enclosing function binds has nowhere to live in
the lifted body. Before the fix the capture check ran after (or not at all on)
the paths a lambda passed as an argument or handed back takes, so those two
shapes BUILT a binary that answered something else, and the loop-variable and
default-argument shapes were refused with the print-kind sentence
(`print() cannot tell whether CallExpr is a string or a number`) instead of
the lambda-environment sentence.

`test_formal_closures.py` pins the same four shapes end to end on both
backends; this file pins the root cause at the lift itself, in milliseconds
and with no image build: `_lift_lambdas` must raise the capture refusal —
naming the captured name and the missing environment, never the print-kind
sentence — for every shape, and must NOT raise it for a lambda that captures
nothing or that reads only a module-level name (not a local of the enclosing
function).

    python3 test_formal_lambda_capture_refusal.py
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import fire_compiler as F  # noqa: E402
import formal.build as fb  # noqa: E402


def _functions_of(source):
    stmts = fb.parse_module(source, filename="<lambda-capture-refusal-test>")
    return [s for s in stmts if isinstance(s, F.FunctionDef)]


# (case name, source, captured name the refusal must name)
CAPTURING = [
    ("passed_as_an_argument_captures_a_local",
     "def apply2(f, x):\n"
     "    return f(x)\n"
     "def main():\n"
     "    m = 4\n"
     "    print(apply2(lambda v: v * m, 7))\n"
     "    return 0\n",
     "m"),
    ("handed_back_from_a_function",
     "def mk(m):\n"
     "    return lambda v: v + m\n"
     "def main():\n"
     "    f = mk(4)\n"
     "    print(f(6))\n"
     "    return 0\n",
     "m"),
    ("closing_over_a_loop_variable_binds_late",
     "def main():\n"
     "    fs = []\n"
     "    for i in range(3):\n"
     "        fs.append(lambda: i)\n"
     "    print(fs[0](), fs[1](), fs[2]())\n"
     "    return 0\n",
     "i"),
    ("default_argument_binds_early",
     "def main():\n"
     "    fs = []\n"
     "    for i in range(3):\n"
     "        fs.append(lambda k=i: k)\n"
     "    print(fs[0](), fs[1](), fs[2]())\n"
     "    return 0\n",
     "i"),
]

# Shapes the refusal must not touch: the first is the non-capturing lambda in
# argument position (the answered control in test_formal_closures.py), the
# second reads a MODULE-level name, which is not a local of the enclosing
# function and keeps the path it has always taken.
NON_CAPTURING = [
    ("passed_as_an_argument_without_a_capture",
     "def apply2(f, x):\n"
     "    return f(x)\n"
     "def main():\n"
     "    print(apply2(lambda v: v * 3, 7))\n"
     "    return 0\n"),
    ("reads_a_module_level_name",
     "G = 5\n"
     "def main():\n"
     "    print(apply2(lambda v: v + G, 7))\n"
     "    return 0\n"),
]


class LambdaCaptureRefusalTest(unittest.TestCase):
    def test_capturing_lambdas_are_refused_in_the_lift(self):
        for name, source, captured in CAPTURING:
            with self.subTest(case=name):
                with self.assertRaises(fb.CodegenError) as cm:
                    fb._lift_lambdas(_functions_of(source))
                message = str(cm.exception)
                self.assertIn(f"`{captured}`", message)
                self.assertIn(
                    "a lambda has no environment to be given them", message)
                # The shadowing sentence: the refusal must be about the
                # lambda, not about print() classifying the call through it.
                self.assertNotIn("cannot tell whether", message)

    def test_non_capturing_lambdas_still_lift(self):
        for name, source in NON_CAPTURING:
            with self.subTest(case=name):
                functions = _functions_of(source)
                lifted = fb._lift_lambdas(functions)
                # The lift appended at least one module-level def: proof the
                # lambda was lifted rather than silently dropped or refused.
                self.assertGreater(len(lifted), len(functions))


if __name__ == "__main__":
    unittest.main()
