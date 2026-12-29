#!/usr/bin/env python3
"""The dict displays a module variable keeps when a copied function replaces
it, pinned against the synthetic setter `extended()` writes for that variable.

    python3 test_formal_module_variables.py [-v]

A library function that could be handed a struct and rebinds a module dict
(`global D; D = {...}` inside `ask(x)`) gets a `_fire_set_D` accessor from
`formal/module_variables.py::extended`, so the copy of `ask` in the caller's
unit and the library share one `D`. That accessor binds `D` to its parameter —
a name, not a display — and `_displays` scans every function that names `D`
for the displays `D` is bound to, `whole` meaning a binding to anything other
than a display gives up. The accessor's binding made the scan give up, so
`note_room` saw no displays and left the block with no room behind it: a
spelled new key stored elsewhere (`D["new"] = 1` in a `put()` that never
rebinds) was refused at build time with a no-room message, where CPython
builds and prints. The end-to-end case for that symptom is
`dict_add_key_after_replace` in `test_formal_structs_asked.py`; this file
pins the mechanism underneath it — the one function the fix changed — with no
build, so the pin runs in milliseconds and names the cause rather than the
printout.

The pin is honest in both directions. The first test says the scenario really
does produce the setter that names `D`: a variant that quietly stopped
getting one would pass the display assertion for the wrong reason, and the
accessor is exactly what the scan used to trip on. The second test says the
displays are the two the user wrote — not zero (the setter poisoning the
scan, the bug) and not one (a filter that also dropped the user's own
rebinding inside `ask`).
"""
import argparse
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import fire_compiler as F                                # noqa: E402
from formal import module_variables as MV                # noqa: E402
from formal import truth_only as TRUTH                   # noqa: E402

#: The library shape the end-to-end case builds: a module dict, and a function
#: that could be copied and replaces the dict with its own literal.
LIB = '''D = {"a": 1}


def ask(x):
    global D
    if x:
        D = {"a": 1, "b": 2}
    return 1 if x else 0
'''


def _extended():
    """`(text, stmts)` of LIB as `extended()` hands it to every reader in
    `formal/imports.py`: the module's own text plus the accessors it makes."""
    made = MV.extended("lib.py", LIB.encode()).decode()
    stmts = F.Parser(F.py_tokenize(made)).with_filename("lib.py").parse_module()
    return made, stmts


class TestTheSetterNamesTheDict(unittest.TestCase):
    """The precondition of the pin: the scan really did meet the setter."""

    def test_extended_writes_a_setter_that_names_D(self):
        _, stmts = _extended()
        setter = MV.SET + "D"
        fns = [f for f in stmts if isinstance(f, F.FunctionDef)]
        self.assertIn(setter, [f.name for f in fns],
                      "the scenario must produce the setter, or the display "
                      "assertion below passes for the wrong reason")
        self.assertTrue(MV.is_accessor(setter))
        fn = next(f for f in fns if f.name == setter)
        self.assertIn("D", MV.globals_of([fn]),
                      "the setter must name D in its globals, the only way "
                      "it could enter the _displays scan and poison it")


class TestDisplaysSurviveTheSetter(unittest.TestCase):
    """The regression pin: `_displays` skips the accessor's binding and
    still reports every display the user wrote."""

    def test_displays_are_the_two_the_user_wrote(self):
        _, stmts = _extended()
        displays = MV._displays(stmts, "D")
        self.assertTrue(all(isinstance(d, F.DictExpr) for d in displays))
        # The module-level `D = {"a": 1}` and `ask`'s replacement
        # `D = {"a": 1, "b": 2}`. Zero is the bug (the setter's `D = v`
        # made the whole=True scan give up); one would mean the user's own
        # rebinding was filtered out too.
        self.assertEqual(sorted(len(d.pairs) for d in displays), [1, 2])


class TestATruthOnlyModuleVariable(unittest.TestCase):
    """A parameter stored in a module variable whose every use is a truth
    test is all that is asked of it, so the caller may hand over the truth."""

    LIB = '''LAST = None


def keep(x):
    global LAST
    LAST = x


def kept():
    return 1 if LAST else 0
'''

    def _asked(self, text):
        made = MV.extended("lib.py", text.encode()).decode()
        stmts = F.Parser(F.py_tokenize(made)).with_filename(
            "lib.py").parse_module()
        keep = next(f for f in stmts
                    if isinstance(f, F.FunctionDef) and f.name == "keep")
        return TRUTH.is_all_that_is_asked(keep, "x", stmts)

    def test_stored_in_truth_tested_variable_is_asked(self):
        self.assertTrue(self._asked(self.LIB))

    def test_returned_variable_is_a_value_use(self):
        text = self.LIB + "\ndef get():\n    return LAST\n"
        self.assertFalse(self._asked(text))

    def test_variable_storing_a_struct_is_not_told(self):
        text = ("class T:\n    def __init__(self, n):\n        self.n = n\n"
                "    def __bool__(self):\n        return self.n > 3\n\n"
                + self.LIB + "\ndef put():\n    global LAST\n"
                "    LAST = T(1)\n")
        self.assertFalse(self._asked(text))


class TestDirectModuleVariableAlias(unittest.TestCase):
    """A direct `ys = xs` alias resolves to the same display for the module
    variable it names, so list_methods can lower `ys.append(...)` on the
    shared literal and the annotation follows the alias too."""

    TEXT = ("xs = [1]\n"
            "ys = xs\n"
            "zs = ys\n"
            "ys.append(2)\n")

    def _stmts(self):
        return F.Parser(F.py_tokenize(self.TEXT)).with_filename(
            "p.py").parse_module()

    def test_displays_follow_the_alias_chain_to_one_literal(self):
        stmts = self._stmts()
        xs = MV._displays(stmts, "xs", kind=F.ListExpr)
        ys = MV._displays(stmts, "ys", kind=F.ListExpr)
        zs = MV._displays(stmts, "zs", kind=F.ListExpr)
        self.assertEqual(len(xs), 1)
        self.assertIs(ys[0], xs[0])
        self.assertIs(zs[0], xs[0])

    def test_annotation_follows_the_alias(self):
        stmts = self._stmts()
        self.assertEqual(MV._annotation(stmts, "xs"), "list[int]")
        self.assertEqual(MV._annotation(stmts, "ys"), "list[int]")
        self.assertEqual(MV._annotation(stmts, "zs"), "list[int]")

    def test_an_alias_cycle_is_not_followed_forever(self):
        text = "a = b\nb = a\n"
        stmts = F.Parser(F.py_tokenize(text)).with_filename(
            "p.py").parse_module()
        self.assertEqual(MV._displays(stmts, "a", kind=F.ListExpr), [])

    def test_dict_alias_annotation_counts_both_names(self):
        text = 'D = {"a": 1}\nE = D\nE["b"] = 2\n'
        stmts = F.Parser(F.py_tokenize(text)).with_filename(
            "p.py").parse_module()
        self.assertEqual(MV._annotation(stmts, "E"), "dict[str, int]")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    if args.verbose:
        unittest.main(argv=[__file__, "-v"])
        return 0
    result = unittest.main(argv=[__file__], exit=False).result
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
