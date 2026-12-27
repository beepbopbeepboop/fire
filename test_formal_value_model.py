#!/usr/bin/env python3
"""The formal value model's shapes, measured against CPython rather than pinned.

Two families, both of which were wrong on at least one of the two architectures
and neither of which any existing suite could see:

  * `a == b` did not reach the struct's OWN `__eq__`.  On two struct receivers it
    was one flag-setting compare of two WORDS, and for a multi-field struct a
    word is the ADDRESS of a frame of 8-byte slots — so the operator answered
    "are these the same object", which is CPython's INHERITED `__eq__` and is
    correct for a struct that declares none, and a silent bypass of the one it
    does.  The method was found, called and ignored: a class whose `__eq__`
    returned unconditionally True gave `eq=0 direct=1` against CPython's
    `eq=1 direct=1`, so a program took the wrong branch and said nothing about
    it, on both architectures.
  * `h.a, h.b = x, y` was refused on x86-64 while arm64 lowered it, which is the
    one thing two architectures of one language implementation are not allowed to
    do about a legitimate program.  See `TUPLE_STORE_CASES`.
  * `a, b, c = t` bound every name to the CONTAINER's kind, so the ordinary
    unpack was refused by `print` on both architectures — a sentence false
    about a source that says twice what each name holds.  Found by
    `tools/formal_fuzz.py` widening its corpus to tuple unpacking; see the five
    `a_tuple_unpack*` cases in `CASES` and the mixed-kind refusal beside them.

    python3 test_formal_value_model.py [-v] [case ...]

**Why this file exists separately from `test_formal_run.py`**, which also builds
and runs and also covers these programs with fixed expected values: this one
holds no expectations of its own.  It derives the CPython program from the SAME
text, runs it, and requires the image's stdout and exit status to be identical —
so a case cannot be pinned to a value that was wrong in the first place, which is
exactly the failure mode of the bugs it guards (a hardcoded `1` where the source
says `1` and the image says `0` reads as a regression in the image, not as the
pre-existing wrong answer it is).  The split is the one `test_runtime_diff.py`
and `test_interp_oracle.py` already make: fixed expectations in the suite that
gates every commit, an oracle in a file that is run when the construct changes.

The `printf` shim is the one line that makes the two texts runnable by both
engines, and it is deliberately `sys.stdout.write(fmt % a)` rather than
`print`: this backend's string literals do not process `\\n` (measured — a
`printf("A[%d]\\n", 7)` image writes a literal backslash and an `n`, 12 bytes,
no newline), so a format string carrying an escape would make the two engines
disagree about bytes that have nothing to do with the construct under test.
Every case here prints one line with no escape in it, and the two outputs are
compared byte for byte, exit status included.
"""
import argparse
import os
import platform
import re
import subprocess
import sys
import tempfile

import fire_compiler as F
from formal import model as M
# Every image and CPython-oracle run goes through `run_captured` with the default
# CPU budget (`RUN_CPU_BUDGET_S`). Measured 2026-12-11: 274 runs, worst healthy
# child 0.022 s CPU (0.1 s is the threshold for a per-file `cpu_s`), so the
# default stands. `BUILD_TIMEOUT` is a compile budget and keeps its wall clock.
from exec_budget import BudgetExceeded, run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
FIRE = os.path.join(HERE, "fire.py")
BUILD_TIMEOUT = 180   # a compile budget: keeps its wall clock; runs go through run_captured

# The CPython translation of a case: a `printf` shim, the same text with the
# `var` declaration keyword dropped (fire_compiler parses both spellings and
# CPython only one), and the call that starts `main`.
_SHIM = ("import sys\n"
         "def printf(fmt, *a):\n"
         "    sys.stdout.write(fmt % a)\n")
_VAR = re.compile(r"^(\s*)var (\w)", re.M)


def cpython_source(source: str) -> str:
    return _SHIM + _VAR.sub(r"\1\2", source) + "\nsys.exit(main(1))\n"


# (name, source, expected stdout)
#
# `expected` is what CPython prints, and it is asserted against CPython as well
# as against both images: a case whose expectation does not match CPython is a
# case whose expectation is wrong, and saying so is more useful than reporting
# the image.
#
# ── the comparison dunders ──
CASES = [
    # A dict subscript's kind is THE KIND OF THE PAIR UNDER THAT KEY, and this
    # is where a refusal became an answer. It used to be
    # `a_dict_whose_values_disagree_is_refused` and the source is this one:
    # `{"a": 10, "b": "text"}` states two kinds for the TABLE, and the old rule
    # wanted them unanimous, so every subscript of it was unclassified.
    #
    # A subscript is a key scan and its answer is ONE element word, so
    # unanimity is required over the pairs carrying that key and not over the
    # whole table — and the source says exactly which word each key holds. So
    # the program is answerable, CPython agrees, and the case is an ORACLE row
    # (`expected` is what CPython prints for the same text) rather than a
    # refusal: the old refusal was true about the old rule and false about the
    # program. The two shapes the gate still refuses are in `REFUSALS`, and one
    # of them is the same dict with one key spelled twice.
    ("a_dict_subscript_is_the_kind_of_the_pair_under_that_key",
     "def main(n):\n"
     "    var d = {\"a\": 10, \"b\": \"text\", \"c\": [1, 2, 3]}\n"
     "    print(\"v:\", d[\"a\"], \"w:\", d[\"b\"], \"n:\", len(d[\"c\"]))\n"
     "    return 0\n",
     "v: 10 w: text n: 3\n"),
    # …and the WRITE side of the same gate, which the per-key reader cannot
    # see: an EMPTY literal states no value kind, so `d[k] = "big"` followed
    # by `print(d[k])` used to refuse with "cannot tell whether
    # SubscriptExpr is a string or a number" — false about a word whose only
    # writer in the function is that one store. The store-kind reader claims
    # the kind only on unanimity over every pair and every store, with the
    # escape retractions in `_dict_store_evidence`; the disagreeing-stores
    # shape stays refused in `REFUSALS`. The integer row is the
    # `test_char_star_local_regress.py` shape (a large int key, rebound to a
    # string before the read) with the read key the one that was stored, so
    # CPython answers instead of raising KeyError.
    ("a_dict_subscript_of_a_stored_string_prints_as_a_string",
     "def main(n):\n"
     "    var d = {}\n"
     "    d[\"k\"] = \"big\"\n"
     "    print(d[\"k\"], len(d))\n"
     "    return 0\n",
     "big 1\n"),
    ("a_dict_subscript_of_a_stored_int_prints_as_a_number",
     "def main(n):\n"
     "    var d = {}\n"
     "    var k = 3000000000\n"
     "    d[k] = 7\n"
     "    print(d[k])\n"
     "    return 0\n",
     "7\n"),
    # Literal pairs and stores in ONE unanimity: the literal says `str`, the
    # store says `str`, so a subscript under either key answers `str` — the
    # per-key reader alone covers `d["a"]` here and the store reader is what
    # covers `d[k]`, in the same print.
    ("a_dict_subscript_key_from_a_store_agrees_with_the_literal_pairs",
     "def main(n):\n"
     "    var d = {\"a\": \"x\"}\n"
     "    var k = \"b\"\n"
     "    d[k] = \"y\"\n"
     "    print(d[k], d[\"a\"])\n"
     "    return 0\n",
     "y x\n"),
    # THE REPRODUCER.  A class whose `__eq__` ignores its argument, compared
    # through the operator and through the explicit spelling, in one printf: the
    # two numbers are the same question asked twice and CPython makes them equal.
    ("operator_reaches_a_declared_eq",
     "class Plain:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "    def __eq__(self, other):\n"
     "        return True\n"
     "\n"
     "def eq(a, b):\n"
     "    if a == b:\n"
     "        return 1\n"
     "    return 0\n"
     "\n"
     "def main(n):\n"
     "    var a = Plain(1, 2)\n"
     "    var b = Plain(3, 4)\n"
     "    printf(\"eq=%d direct=%d\", eq(a, b), 1 if a.__eq__(b) else 0)\n"
     "    return 0\n",
     "eq=1 direct=1"),
    # `!=` is the SECOND spelling of one question, and the language reaches it
    # through `__ne__` when there is one and through the negation of `__eq__`
    # when there is not.  Both halves, because "reached through `__eq__`" and
    # "reached through `__ne__`" are different callables and a rewrite that
    # spelled the callee from the operator would call the wrong one for `HasNe`.
    ("ne_prefers_a_declared_ne_and_negates_a_declared_eq",
     "class Yes:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "    def __eq__(self, other):\n"
     "        return True\n"
     "\n"
     "class HasNe:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "    def __eq__(self, other):\n"
     "        return True\n"
     "    def __ne__(self, other):\n"
     "        return False\n"
     "\n"
     "def main(n):\n"
     "    var a = Yes(1, 2)\n"
     "    var b = Yes(3, 4)\n"
     "    var c = HasNe(1, 2)\n"
     "    var d = HasNe(3, 4)\n"
     "    printf(\"eq=%d ne=%d hne=%d same=%d\",\n"
     "           1 if a == b else 0, 1 if a != b else 0,\n"
     "           1 if c != d else 0, 1 if a == a else 0)\n"
     "    return 0\n",
     "eq=1 ne=0 hne=0 same=1"),
    # THE GUARD, and it is the direction the fix must NOT move: a struct that
    # declares no `__eq__` keeps CPython's INHERITED identity comparison, which
    # on this path is the address compare that was always there.  `a == a` is
    # True, `a == b` is False for two live objects (their frames are at
    # different addresses), and `a == c` is False for two objects that hold the
    # same field values — which is what Python says too, and what a
    # field-wise `__eq__` would get wrong.  A rewrite that fired on every
    # comparison rather than on a declared dunder would break all three.
    ("no_declared_eq_stays_an_identity_compare",
     "class Bare:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "\n"
     "def main(n):\n"
     "    var a = Bare(1, 2)\n"
     "    var b = Bare(3, 4)\n"
     "    var c = Bare(1, 2)\n"
     "    printf(\"same=%d diff=%d cross=%d\",\n"
     "           1 if a == a else 0, 1 if a == b else 0, 1 if a == c else 0)\n"
     "    return 0\n",
     "same=1 diff=0 cross=0"),
    # A CHAIN is one `CompareChain` in the AST and `a AND b AND c` in the
    # language, so it lowers as the `and` of its pairwise comparisons and
    # short-circuits on the first false one.  It also needs the SECOND
    # parameter of the dunder to be a frame the method can read a field
    # through: `self.x == other.x` is the reason an equality method exists, and
    # it was refused by name ("`other.x` is a field access through `other`")
    # until the rewritten call's argument was followed into the callee's
    # parameter list by the holder fixpoint.
    ("chain_of_two_comparisons",
     "class Tri:\n"
     "    x: int\n"
     "    y: int\n"
     "    z: int\n"
     "    def __init__(self, p, q, r):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "        self.z = r\n"
     "    def __eq__(self, other):\n"
     "        return self.x == other.x\n"
     "\n"
     "def main(n):\n"
     "    var a = Tri(1, 2, 3)\n"
     "    var b = Tri(1, 5, 6)\n"
     "    var c = Tri(9, 5, 6)\n"
     "    printf(\"chain=%d same=%d\", 1 if a == b == c else 0, 1 if a == a else 0)\n"
     "    return 0\n",
     "chain=0 same=1"),
    # The `__eq__` RESULT is a value, and it has to survive being stored,
    # returned and tested — the three positions a rewritten call can land in.
    # A rewrite that produced a boolean only in a condition would pass every
    # case above and fail this one.
    ("the_result_is_an_ordinary_value",
     "class Flag:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "    def __eq__(self, other):\n"
     "        return self.x < other.x\n"
     "\n"
     "def is_less(a, b):\n"
     "    return 1 if a == b else 0\n"
     "\n"
     "def main(n):\n"
     "    var a = Flag(1, 2)\n"
     "    var b = Flag(9, 9)\n"
     "    var r = is_less(a, b)\n"
     "    printf(\"r=%d back=%d\", r, 1 if is_less(b, a) else 0)\n"
     "    return 7\n",
     "r=1 back=0"),
    # ── what a SUBSCRIPT yields ──
    #
    # A container's ELEMENT kind is a fact the literal states and the use site
    # was not asking.  `print()` is where it is first demanded, because `print`
    # is the one builtin that must decide between two renderings before it emits
    # anything, and refusing it was the visible half of a gap that also made
    # `printf`'s classification and every other pre-emit decision unanswerable
    # for the same expression.
    #
    # A DICT is the case that was missing, and the reason is visible in the kind
    # table rather than in the emitter: a list literal classified as
    # `list:<elem>` and a dict literal as a bare `list`, so `list_elem_kind` had
    # nothing to hand a subscript of one and every use site had to refuse.
    # Measured before the fix, on both architectures, for all three of these:
    #
    #     build: print() cannot tell whether SubscriptExpr is a string or a
    #     number on the formal arm64 path
    ("a_local_dict_element_prints",
     "def main(n):\n"
     "    var d = {\"a\": 10, \"b\": 20}\n"
     "    print(\"v:\", d[\"a\"])\n"
     "    return 0\n",
     "v: 10\n"),
    # The SAME literal at MODULE level, which is a different reader of it: the
    # kind comes from the `__DATA` slot's initializer rather than from the
    # function's flow.  One spelling working and the other refusing would make
    # the answer depend on where a name was spelled, which is the one thing a
    # value model exists to prevent.
    ("a_module_global_dict_element_prints",
     "D = {\"a\": 10, \"b\": 20}\n"
     "\n"
     "def main(n):\n"
     "    print(\"v:\", D[\"a\"])\n"
     "    return 0\n",
     "v: 10\n"),
    # And the STRING row, because the two kinds are what `print` is choosing
    # between and a fix that only answered the integer one would have narrowed
    # a refusal rather than removed it.  The element is a `char *` to interned
    # bytes (`GlobalDataImage.string_cells`), so the `%s` conversion is the
    # whole of what the word is.
    ("a_module_global_list_of_strings_element_prints",
     "L = [\"x\", \"y\"]\n"
     "\n"
     "def main(n):\n"
     "    print(\"v:\", L[0])\n"
     "    return 0\n",
     "v: x\n"),
    # ── what a CONSTRUCTION puts in a field ──
    #
    # The same shape of question as the two above, one level down: a field's
    # kind, where the DECLARATION is usually silent.  `class_jit.mojo` is this
    # case exactly — a two-field class whose fields are annotated nowhere, built
    # from literals, and read through `print`.
    #
    # The evidence is the construction, because that is where the VALUE is: the
    # store `init_body_stores` is going to perform is what the kind is read off,
    # so the two cannot disagree.  `struct_field_kind`'s own gate — a kind is a
    # claim about the VALUE in the slot, and `S()` leaves every slot at its
    # class default — is right about `S()` and irrelevant about a frame this
    # function built with arguments.  Measured before this, on both
    # architectures: refused with "print() cannot tell whether MemberExpr is a
    # string or a number".
    ("a_constructed_field_prints",
     "class Point:\n"
     "    def __init__(self, x, y):\n"
     "        self.x = x\n"
     "        self.y = y\n"
     "\n"
     "def main(n):\n"
     "    var p = Point(3, 4)\n"
     "    print(\"p:\", p.x, p.y)\n"
     "    return 0\n",
     "p: 3 4\n"),
    # AND THE STRING ROW, which is the dangerous direction and so the one that
    # has to be in the oracle's file rather than only in a suite: a kind claimed
    # for a field that holds a `char *` is what `%s` dereferences, so a wrong
    # one here is a fault or an address printed as text rather than a wrong
    # number.  Both fields in one `print` so the two conversions are in the same
    # image and the integer half cannot be quietly rendering the string one.
    ("a_constructed_string_field_prints",
     "class Pair:\n"
     "    def __init__(self, s, n):\n"
     "        self.s = s\n"
     "        self.n = n\n"
     "\n"
     "def main(n):\n"
     "    var p = Pair(\"hi\", 7)\n"
     "    print(\"p:\", p.s, p.n)\n"
     "    return 0\n",
     "p: hi 7\n"),
    # ── what a TUPLE UNPACK binds, which is an ELEMENT and not the container ──
    #
    # `a, b, c = t` binds three names and each holds one element of `t`.  The
    # scan that decides what a name holds bound every one of them to the
    # CONTAINER's kind instead, and `list:int` is not one of the two kinds
    # `print` chooses between, so the ordinary unpack was refused on both
    # architectures:
    #
    #     t = (1, 2, 3)
    #     a, b, c = t
    #     print(a)     # print() cannot tell whether IdentExpr is a string or a
    #                  # number on the formal arm64/x86-64 path
    #
    # A sentence false about the source, and the whole construct unreachable
    # from `print` while every other binding shape in this file answers.  The
    # fix is `ValueKinds._unpacked_element_kind`, which asks the element kind
    # the same way `_iterable_kind` asks it for a `for` over the same container.
    #
    # Found by `tools/formal_fuzz.py` widening its corpus to tuple unpacking
    # (see `bugs/FORMAL_fuzz_ledger.md` §3).
    ("a_tuple_unpack_target_holds_an_element",
     "def main(n):\n"
     "    var t = (3, 4, 5)\n"
     "    var a = 0\n"
     "    var b = 0\n"
     "    var c = 0\n"
     "    a, b, c = t\n"
     "    print(\"v:\", a, b, c)\n"
     "    return 0\n",
     "v: 3 4 5\n"),
    # The SWAP, which is the second shape and the one whose element kind a
    # container literal cannot carry: `_kind_of_simple` classifies a literal
    # and nothing else, so `e, f = f, e` — a tuple of two NAMES — has no
    # element kind to inherit and needs the elements asked through `kind_of`.
    ("a_tuple_swap_binds_each_elements_kind",
     "def main(n):\n"
     "    var e = 1\n"
     "    var f = 2\n"
     "    e, f = f, e\n"
     "    print(\"v:\", e, f)\n"
     "    return 0\n",
     "v: 2 1\n"),
    # A LIST on the right, so the fix is not a tuple-literal special case: the
    # blob layout is the same `[count][e0][e1]` and the element kind is read the
    # same way.
    ("a_list_unpacks_into_element_kinds",
     "def main(n):\n"
     "    var xs = [7, 9]\n"
     "    var a = 0\n"
     "    var b = 0\n"
     "    a, b = xs\n"
     "    print(\"v:\", a, b)\n"
     "    return 0\n",
     "v: 7 9\n"),
    # A NESTED group, because `_bind_target` recurses and the recursion has to
    # carry the element kind rather than the container's — `a, (b, c) = t`
    # binds three elements and CPython agrees they are 1, 2 and 3.
    ("a_nested_unpack_binds_elements",
     "def main(n):\n"
     "    var t = (1, (2, 3))\n"
     "    var a = 0\n"
     "    var b = 0\n"
     "    var c = 0\n"
     "    a, (b, c) = t\n"
     "    print(\"v:\", a, b, c)\n"
     "    return 0\n",
     "v: 1 2 3\n"),
    # And a SUBSCRIPT on the right, whose element kind comes from the SUBSCRIPT
    # and not from the container: `a, b = xs[0], xs[1]` is two elements of `xs`
    # written out, which is a different node shape again.
    ("a_tuple_unpack_of_two_subscripts",
     "def main(n):\n"
     "    var xs = [5, 6, 7]\n"
     "    var a = 0\n"
     "    var b = 0\n"
     "    a, b = xs[0], xs[1]\n"
     "    print(\"v:\", a, b)\n"
     "    return 0\n",
     "v: 5 6\n"),
    # ── a LIST OF LISTS: the element word is itself a blob ──
    #
    # `len()` OF A SUBSCRIPT OF A LIST OF LISTS was a REFUSAL on both
    # architectures — "len(inner) is len() of a value classified as 'int', and an
    # integer has no length" — until `formal/model.py::_list_literal_elem_kind`
    # landed (2026-10-05). The cause was that the kind table FLATTENED a blob
    # layout it nests: `rows` classified as a bare `list`, so `rows[0]`'s kind
    # was `list_elem_kind("list")` = None, and the name the subscript was bound
    # to fell to this file's own "a word is an integer" default — about a blob
    # whose count field was sitting at offset 0 of a live heap address. The doc
    # that measured it is deleted with its fix; this row is what it left behind.
    #
    # `expected` is what CPython prints, so the row cannot be pinned to a wrong
    # number: the old failure mode for this construct was a plausible number,
    # which is exactly what a hardcoded expectation would have hidden.
    ("a_subscript_of_a_list_of_lists_is_a_blob",
     "def main(n):\n"
     "    var rows = [[1, 2], [3, 4]]\n"
     "    var inner = rows[0]\n"
     "    print(\"n:\", len(inner), \"v:\", inner[1])\n"
     "    return 0\n",
     "n: 2 v: 2\n"),
    # The NESTED SUBSCRIPT straight into `print`, which the same doc measured as
    # a second refusal ("cannot tell whether SubscriptExpr is a string or a
    # number") and which is the reason that doc's "Why the corpus does not
    # generate it" section had to route the corpus's read through a second
    # local: `print(R[0][1])` needs `kind_of` to reach the element's element
    # twice, and it now does.
    ("a_nested_subscript_of_a_list_of_lists_is_a_number",
     "def main(n):\n"
     "    var R = [[1, 2], [3, 4]]\n"
     "    print(\"v:\", R[0][1], R[1][0])\n"
     "    return 0\n",
     "v: 2 3\n"),
    # …and the OTHER side of the same shape, which is what keeps the subscript
    # refusal from being an arm keyed on the literal's element kind alone:
    # `v` starts as `[1]` and `append` puts a `[2]` in it, so `v[1][0]` is a
    # subscript of a LIST and must answer 2.  `own_shape_kind("v")` still says
    # `list:int` — the literal said so and the append never retracted it — so a
    # refusal that read only the kind would refuse this correct program.  The
    # append scan (`ValueKinds.appended_names`) is the second half of the
    # question, and this row is why it is not optional.
    ("a_subscript_of_a_list_that_was_appended_to_is_a_number",
     "def main(n):\n"
     "    var v = [1]\n"
     "    v.append([2])\n"
     "    var s = v[1][0]\n"
     "    printf(\"%d\", s)\n"
     "    return 0\n",
     "2"),
    # The MODULE-GLOBAL spelling of the same literal, which is a DIFFERENT
    # reader (`formal/model.py::global_slot_kind` →
    # `container_literal_elem_kind`) and refused identically before the change.
    # Two readers of one question is the defect this repository keeps paying
    # for, so it is a row rather than a comment.
    ("a_module_global_list_of_lists_subscript_is_a_blob",
     "L = [[1, 2], [3, 4]]\n"
     "\n"
     "def main(n):\n"
     "    var inner = L[0]\n"
     "    print(\"n:\", len(inner), \"v:\", L[1][0])\n"
     "    return 0\n",
     "n: 2 v: 3\n"),
    # A TUPLE of tuples, so the rule is not a list-literal special case: the
    # blob layout is `[count][e0][e1]` for all three container literals.
    ("a_subscript_of_a_tuple_of_tuples_is_a_blob",
     "def main(n):\n"
     "    var t = ((1, 2), (3, 4))\n"
     "    print(\"n:\", len(t[0]), \"v:\", t[1][0])\n"
     "    return 0\n",
     "n: 2 v: 3\n"),
    # And THREE deep, which is what makes it a rule about the LAYOUT rather
    # than about one subscript: the kind is `list:list:list:int` and every
    # reader peels one element at a time.
    ("a_subscript_of_a_list_of_lists_of_lists_is_a_blob",
     "def main(n):\n"
     "    var r = [[[1, 2]], [[3, 4]]]\n"
     "    print(\"n:\", len(r[0][0]), \"v:\", r[0][0][1])\n"
     "    return 0\n",
     "n: 2 v: 2\n"),
    # ── the OTHER TWO walks that yield one thing per count ──
    #
    # The `for`-in walk and the membership needle both ask
    # `model.walk_stride` whether the container is a dict pair blob, and both
    # were fixed together when `for k in d` read `k0, v0, k1` (the
    # `FIXED_CASES` group "walking a DICT, which is not walking a list").  A
    # comprehension generator and a `*` splice yield one thing per count in
    # exactly the same way and were hardcoded to the ELEMENT stride on both
    # backends, so they read the same `k0, v0, k1` and exited 0.
    #
    # **These are ORACLE rows and the reason is the measurement.**  The count of
    # the result was RIGHT: three PAIRS and three WORDS are the same number, so
    # `len([k for k in d])` answered 3 and agreed with CPython on the buggy
    # program.  What disagreed was the CONTENT, and a suite that measured only
    # the count — which is what `tools/formal_fuzz.py`'s `dict_comp_count`
    # family did, over 100-program sweeps — cannot see a content defect at all.
    # So the observations below are `for` loops over the RESULT, not its `len`.
    #
    # Keys and values differ by magnitude in every table, so a value cannot pass
    # for a key: the buggy walk printed `1` in the second column.
    ("comprehension_over_a_dict_yields_keys_not_values",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    var ks = [k for k in d]\n"
     "    for k in ks:\n"
     "        print(\"k:\", k)\n"
     "    return 0\n",
     "k: 10\nk: 20\nk: 30\n"),
    # The same walk ACCUMULATED, which is the shape that turns a read value
    # into a wrong number rather than a wrong line.
    ("comprehension_over_a_dict_sums_the_keys",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    var s = 0\n"
     "    var ks = [k for k in d]\n"
     "    for k in ks:\n"
     "        s = s + k\n"
     "    printf(\"s=%d\", s)\n"
     "    return 0\n",
     "s=60"),
    # A CONDITION on the generator, which is where the wrong stride is not even
    # a wrong ANSWER to the count: it filters a word sequence that alternates
    # keys and values, so the rejection decision is made about values too and
    # the result can be short by more than one.  Measured before the fix on both
    # architectures: `2` where CPython prints `2` is the lucky case, and
    # `{10: 1, 20: 2, 30: 3}` with `k > 15` answered `len` 1 and iterated
    # `[20]` — one of the two keys it should have kept.
    ("comprehension_over_a_dict_with_a_condition_keeps_every_key",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    var ks = [k for k in d if k > 15]\n"
     "    var s = 0\n"
     "    for k in ks:\n"
     "        s = s + k\n"
     "    printf(\"n=%d s=%d\", len(ks), s)\n"
     "    return 0\n",
     "n=2 s=50"),
    # A dict comprehension over the same iterable: the generator walk is the
    # same code and the result is a pair blob, so a fix that taught only the
    # LIST comprehension's arm would leave this one reading values.
    ("dict_comprehension_over_a_dict_yields_every_key",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    var e = {k: 1 for k in d}\n"
     "    for k in e:\n"
     "        print(\"k:\", k)\n"
     "    return 0\n",
     "k: 10\nk: 20\nk: 30\n"),
    # STRING keys, through BOTH comprehension spellings, and this is the pair
    # that used to be a `REFUSALS` row — a build-time refusal whose sentence was
    # false about the reader's own source, because `len()` of the walk's target
    # came back "an integer has no length" on both architectures while the source
    # plainly wrote string keys.  `for_in_a_dict_of_strings_binds_a_string_target`
    # answered the same walk's key spelling, so two walks over one dict disagreed.
    #
    # What was missing was not the STRIDE (the rows above) and not
    # `_iterable_dict_key_kind` (which is asked for a `for` target and was
    # already right); it was that a comprehension's ELEMENT is evaluated inside
    # its own generators' scope, and `kind_of` read it with the module-level
    # `_kind_of_simple`, which cannot resolve a NAME.  So `[k for k in d]` bound
    # `ks` to a blob of unstated elements, the walk over `ks` fell to the word
    # default, and `k` became an integer.  The rule that fixes it is about the
    # comprehension's ITERABLE, which is why the dict comprehension below — one
    # step later and through a blob the comprehension BUILT — is the row that
    # says so rather than the row that says it happened once.
    ("comprehension_over_a_string_keyed_dict_yields_string_targets",
     "def main(n):\n"
     "    var d = {\"ab\": 100, \"cde\": 200}\n"
     "    var ks = [k for k in d]\n"
     "    for k in ks:\n"
     "        print(\"n:\", len(k))\n"
     "    return 0\n",
     "n: 2\nn: 3\n"),
    ("dict_comprehension_over_a_string_keyed_dict_yields_string_targets",
     "def main(n):\n"
     "    var d = {\"ab\": 100, \"cde\": 200}\n"
     "    var e = {k: 1 for k in d}\n"
     "    for k in e:\n"
     "        print(\"n:\", len(k))\n"
     "    return 0\n",
     "n: 2\nn: 3\n"),
    # And a walk of a string-keyed comprehension's result ACCUMULATED, which is
    # the shape that turns the refused read into a wrong NUMBER rather than a
    # wrong line — the difference between a diagnostic and a silent fault, and
    # the reason the group above measures sums as well as prints.
    ("comprehension_over_a_string_keyed_dict_sums_the_key_lengths",
     "def main(n):\n"
     "    var d = {\"ab\": 100, \"cde\": 200}\n"
     "    var s = 0\n"
     "    var ks = [k for k in d]\n"
     "    for k in ks:\n"
     "        s = s + len(k)\n"
     "    printf(\"n=%d s=%d\", len(ks), s)\n"
     "    return 0\n",
     "n=2 s=5"),
    # The other direction, and the one that was SILENT rather than refused: an
    # element that is a NAME none of the generators bind is a read of the
    # ENCLOSING scope, and it used to be classified as nothing, so `k` became
    # the word default and `print(k)` wrote the interned string's ADDRESS twice
    # (`4299818428`) with exit 0 and nothing on stderr.  Both rows above are the
    # wrong-scope defect too — one asked the generators for a name they own, the
    # other refused to ask anyone for a name they do not — so they are one fix
    # and this is the row that says a narrower fix would not have been one.
    ("a_comprehension_element_named_by_nothing_it_generates_reads_its_own_scope",
     "def main(n):\n"
     "    var out = \"zz\"\n"
     "    var ks = [out for i in range(2)]\n"
     "    for k in ks:\n"
     "        print(\"v:\", k)\n"
     "    return 0\n",
     "v: zz\nv: zz\n"),
    # A name the generators own AND the enclosing scope also binds, with the two
    # bindings of DIFFERENT kinds: the comprehension's own wins, which is
    # Python's rule and the reason `scope_lookup` answers a name it has rather
    # than falling through to the enclosing map.  `len` over the walk's result is
    # what observes it — the enclosing `k` is an integer, so a fall-through would
    # classify the comprehension as a blob of integers and refuse.
    ("a_comprehension_target_shadows_the_enclosing_binding_of_its_own_name",
     "def main(n):\n"
     "    var k = 5\n"
     "    var ks = [k for k in [\"ab\", \"cde\"]]\n"
     "    for j in ks:\n"
     "        print(\"n:\", len(j))\n"
     "    return 0\n",
     "n: 2\nn: 3\n"),
    # The `*` splice, whose loop is a different emitter entirely
    # (`_emit_star_splice`) with the same one-thing-per-count contract.
    ("star_splice_of_a_dict_yields_keys_not_values",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    var xs = [*d]\n"
     "    var s = 0\n"
     "    for x in xs:\n"
     "        s = s + x\n"
     "    printf(\"n=%d s=%d\", len(xs), s)\n"
     "    return 0\n",
     "n=3 s=60"),
    # A dict that arrives as an ANNOTATED PARAMETER, where the pair-ness is
    # stated by the signature and not by any binding statement in the function
    # that walks it — the shape `_is_dict_subscript`'s `ValueKinds` arm exists
    # for, and the one where a fix that only taught the literal case would pass
    # every row above.
    ("comprehension_over_a_dict_parameter_yields_every_key",
     "def keys(d: dict):\n"
     "    var ks = [k for k in d]\n"
     "    var s = 0\n"
     "    for k in ks:\n"
     "        s = s + k\n"
     "    return s\n"
     "\n"
     "def main(n):\n"
     "    printf(\"s=%d\", keys({10: 100, 20: 200, 30: 300}))\n"
     "    return 0\n",
     "s=60"),
    # A STRING-keyed dict, and it is HERE rather than in `REFUSALS` because the
    # rule is now the same one a `for`-in target goes through.  `for k in
    # {"ab": 1, "cde": 2}` binds a STRING (`model._iterable_dict_key_kind`
    # reads the keys out of the literal) and a comprehension's target asked
    # `_kind_of_simple`, which classifies a LITERAL and has no arm for a name —
    # so `[k for k in d]`'s result classified as the bare `list`, the walk over
    # it fell back to "a word is an integer", and `len(k)` was refused with
    # "an integer has no length" about a string the source plainly wrote, on both
    # architectures.  The kind is now asked in the comprehension's OWN generator
    # scope (`ValueKinds.kind_of`'s `Comprehension` arm, over
    # `comprehension_generator_scopes`), which is where the names its element
    # mentions are bound; the generator scope already said `str`, and the loss
    # was on the way out.  An ORACLE row because `len(k)` over string keys is a
    # construct CPython runs verbatim: 2 then 3.
    ("comprehension_over_a_string_keyed_dict_binds_a_string_target",
     "def main(n):\n"
     "    var d = {\"ab\": 100, \"cde\": 200}\n"
     "    var ks = [k for k in d]\n"
     "    for k in ks:\n"
     "        print(\"n:\", len(k))\n"
     "    return 0\n",
     "n: 2\nn: 3\n"),
    # The second-order shape the doc filed separately and this fix covers too,
    # because the rule is about the ITERABLE and not about the container's
    # spelling: `{k: 1 for k in d}` builds a pair blob, and the walk over THAT
    # has to bind the same string.  It was not reachable by fixing the literal
    # comprehension's arm alone, and it is the row that says so.
    ("dict_comprehension_over_a_string_keyed_dict_binds_a_string_target",
     "def main(n):\n"
     "    var d = {\"ab\": 100, \"cde\": 200}\n"
     "    var e = {k: 1 for k in d}\n"
     "    for k in e:\n"
     "        print(\"n:\", len(k))\n"
     "    return 0\n",
     "n: 2\nn: 3\n"),
    # The control that says the scope is not over-reaching: an element that is
    # NOT the generator's own target still classifies as itself, and a
    # comprehension over a list of ints is still `list:int` rather than the bare
    # `list` the string-keyed shape used to produce.
    ("a_comprehension_element_that_is_not_a_target_keeps_its_own_kind",
     "def main(n):\n"
     "    var xs = [10, 20, 30]\n"
     "    var ys = [x + 1 for x in xs]\n"
     "    printf(\"n=%d s=%d\", len(ys), ys[0] + ys[2])\n"
     "    return 0\n",
     "n=3 s=42"),   # 11 + 31
    # A LIST is the control for all three walks, and it is what a fix that moved
    # the stride unconditionally to the pair would break: the walk over a
    # one-word-per-count blob steps one word, and at the pair stride this reads
    # past the end of the table into whatever the frame holds next.
    ("comprehension_over_a_list_still_steps_one_word",
     "def main(n):\n"
     "    var xs = [10, 20, 30]\n"
     "    var ks = [k for k in xs]\n"
     "    var s = 0\n"
     "    for k in ks:\n"
     "        s = s + k\n"
     "    printf(\"n=%d s=%d\", len(ks), s)\n"
     "    return 0\n",
     "n=3 s=60"),
    ("star_splice_of_a_list_still_steps_one_word",
     "def main(n):\n"
     "    var xs = [10, 20, 30]\n"
     "    var ys = [*xs]\n"
     "    var s = 0\n"
     "    for y in ys:\n"
     "        s = s + y\n"
     "    printf(\"n=%d s=%d\", len(ys), s)\n"
     "    return 0\n",
     "n=3 s=60"),
    # The CONSERVATIVE DIRECTION of the return-less refusal, and the row that
    # says the evidence is about a NAME and not about a function: `v` is bound to
    # a call that produces no value and then to a number, so it holds the number
    # and CPython prints 5. First-wins would have kept the earlier claim and
    # refused a program CPython runs, which is the failure the rest of this file's
    # kind tables are built to avoid — one binding statement is a retraction, and
    # a retraction always wins.
    ("a_local_rebound_after_a_return_less_call_prints_its_own_value",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def main(n):\n"
     "    v = g(1, 2)\n"
     "    v = 5\n"
     "    print(\"v:\", v)\n"
     "    return 0\n",
     "v: 5\n"),
    # ── a comprehension whose ELEMENT builds a container ──
    #
    # Every row here used to answer CPython's number times THREE, or times the
    # last iteration: the element site is reserved ONCE, so every iteration of
    # the generator overwrote one blob and the append copied one ADDRESS, and
    # every element of the result was the same container holding the LAST
    # iteration's contents.  Exit 0, nothing on stderr, and a number no reader
    # could tell from a right one.
    #
    # The measure is a SUM of `v[0]` rather than a print of it, and that is the
    # load-bearing choice: three copies of one container and three distinct
    # containers have the same COUNT, so a suite that measured `len` would not
    # have seen this at all.
    ("a_comprehension_whose_element_is_a_list_display_gives_each_one",
     "def main(n):\n"
     "    var ys = [10, 20, 30]\n"
     "    var vs = [[y] for y in ys]\n"
     "    var s = 0\n"
     "    for v in vs:\n"
     "        s = s + v[0]\n"
     "    printf(\"n=%d s=%d\", len(vs), s)\n"
     "    return 0\n",
     "n=3 s=60"),
    # A TUPLE display, because a fix scoped to `F.ListExpr` alone would leave it:
    # a tuple display is not a list node and it aliased exactly the same way.
    ("a_comprehension_whose_element_is_a_tuple_display_gives_each_one",
     "def main(n):\n"
     "    var ys = [10, 20, 30]\n"
     "    var vs = [(y, y + 1) for y in ys]\n"
     "    var s = 0\n"
     "    for v in vs:\n"
     "        s = s + v[1]\n"
     "    printf(\"n=%d s=%d\", len(vs), s)\n"
     "    return 0\n",
     "n=3 s=63"),
    # A NESTED comprehension as the element, which is the shape the whole bug
    # report was written about and the one where "it is materialised once, at
    # the element site" is most obviously true: the inner comprehension's blob
    # is a site of its own, inside the outer generator's loop.
    ("a_comprehension_whose_element_is_a_comprehension_gives_each_one",
     "def main(n):\n"
     "    var ys = [10, 20, 30]\n"
     "    var vs = [[x + y for x in [1, 2]] for y in ys]\n"
     "    var s = 0\n"
     "    for v in vs:\n"
     "        s = s + v[0]\n"
     "    printf(\"n=%d s=%d\", len(vs), s)\n"
     "    return 0\n",
     "n=3 s=63"),
    # A CALL that returns a container, which is the same per-site aliasing by a
    # different mechanism: `container_returned_blob_sites` parks the callee's
    # block at the CALL's own site, so one block is rewritten per iteration and
    # the append copies one address.  It is in this list because the fix's rule
    # is "did the element reserve anything here", and a returned block does not
    # move the blob cursor — so a rule that only watched the cursor would have
    # left this row wrong while fixing the four above it.
    ("a_comprehension_whose_element_is_a_call_returning_a_container_gives_each_one",
     "def mk(n):\n"
     "    return [n]\n"
     "\n"
     "def main(n):\n"
     "    var ys = [10, 20, 30]\n"
     "    var vs = [mk(y) for y in ys]\n"
     "    var s = 0\n"
     "    for v in vs:\n"
     "        s = s + v[0]\n"
     "    printf(\"n=%d s=%d\", len(vs), s)\n"
     "    return 0\n",
     "n=3 s=60"),
    # A CONCAT whose operands are displays.  Its result blob holds their WORDS
    # and not their addresses, so a word copy of it is the whole of the fix —
    # which is why this shape is a row and not a refusal, and why
    # `model.comprehension_element_borrowes_inner_container` asks about element
    # positions rather than about operands.
    ("a_comprehension_whose_element_is_a_concat_of_displays_gives_each_one",
     "def main(n):\n"
     "    var ys = [10, 20, 30]\n"
     "    var vs = [[0] + [y] for y in ys]\n"
     "    var s = 0\n"
     "    for v in vs:\n"
     "        s = s + v[1]\n"
     "    printf(\"n=%d s=%d\", len(vs), s)\n"
     "    return 0\n",
     "n=3 s=60"),
    # THE DIRECTION THAT MUST NOT CHANGE, and the row that says so: a bare NAME
    # as the element is three references to ONE list in CPython, so aliasing it
    # is the right answer and a per-iteration copy would be the bug in the other
    # direction.  `is` is this path's unboxed integer equality, so it reads the
    # two addresses — which is the observation that separates the two rules
    # rather than a sum that would agree either way.
    ("a_comprehension_whose_element_is_a_bare_name_still_aliases_it",
     "def main(n):\n"
     "    var one = [7]\n"
     "    var vs = [one for y in range(3)]\n"
     "    printf(\"same=%d\", 1 if vs[0] is vs[1] else 0)\n"
     "    return 0\n",
     "same=1"),
    # The row that says the two backends SIZE ONE COMPREHENSION IDENTICALLY,
    # which `_compr_cap`'s own docstring claimed and which was false: x86-64's
    # reaches its bound through `_blob_est`, which had no `range` arm at all, so
    # every `range` iterable was `BLOB_ESTIMATE_FALLBACK` there and arm64 read
    # the literal. Measured on this source before the fix: arm64 reserved a
    # 20-element result and x86-64 a 64-element one, for the same program — and
    # because the per-iteration element copy (the row group above) is
    # `cap * span`, the 3.2x over-estimate was the difference between answering
    # and REFUSING on x86-64's 16 KiB blob region:
    #
    #     build: a comprehension's own copy of its element does not fit in the
    #     frame: it needs 35328 bytes and this function has 15144 left
    #
    # It is pinned as an ORACLE row rather than as a reservation number because
    # a reservation is not observable at run time and this difference IS: the
    # frame runs out.
    ("a_comprehension_over_a_range_iterable_is_answered_on_both_architectures",
     "def main(n):\n"
     "    var vs = [[j + i for j in range(3)] for i in range(20)]\n"
     "    var s = 0\n"
     "    for v in vs:\n"
     "        s = s + v[0]\n"
     "    printf(\"n=%d s=%d\", len(vs), s)\n"
     "    return 0\n",
     # The inner generator's target is `j`, NOT `i`: with `i` shadowed the
     # element does not depend on the outer loop variable, the shared blob
     # happens to hold the right value, and the row would pass with the
     # aliasing defect in place — which is the coincidence control this
     # document's own §1 exists to warn about.
     "n=20 s=190"),
]

# ── the rule the return-less refusal is decided by, asked directly ──
#
# `model.function_returns_a_value` is the ONE reader of "does a call to this
# produce a value", both emitters ask it through `_callee_returns_value`, and
# `tools/formal_returnless_census.py` asks the same function — so every rule that
# decides whether a build is refused lives in one place, and it is pinned here as
# a call rather than as a build.
#
# It is a unit table because its interesting rows are ones no image can show: a
# generator's value cannot be printed (`print(gen())` is an address on both
# sides), a generator cannot be ITERATED on this path yet — `for c in gen()`
# SIGSEGVs on arm64, measured with the refusal's reader neutered, so it is not
# this row's business — and a function that returns a value on one path prints
# differently depending on the path. A build-and-run row for any of those would
# be pinning something other than the rule. Each row is
# `(name, source, the function to ask about, expected)`.
MODEL_RULES = [
    ("a_return_less_function_returns_nothing",
     "def g(a, b):\n"
     "    w = 1\n", "g", True),
    # Now returns None as a value
    ("a_function_declared_none_returns_nothing",
     "def g(a) -> None:\n"
     "    w = 1\n", "g", True),
    # …and a DECLARED type of any other spelling is the source saying a value is
    # coming, which keeps `def quiet(n) -> Int: w = 1; return 0` out of the
    # refusal. Measured over this repository, `formal/hostmods/` and 252 stdlib
    # files, that half of the rule is exactly ONE observation site
    # (`scripts/stage2_mojo_interpreter.mojo`'s `stage2_compile`, which declares
    # `-> AnyType`), so it costs one known row.
    ("a_declared_return_type_is_a_value_coming",
     "def g(a) -> Int:\n"
     "    w = 1\n", "g", True),
    # A `yield`'s value is the GENERATOR OBJECT, so a generator is not a function
    # that returns nothing: reading one as return-less would refuse every
    # `for x in f(y)` in the corpus.
    # `test_formal_returnless_census.py`'s
    # `a_generator_is_not_a_function_that_returns_nothing` pins the same rule
    # through the census's use of this reader.
    ("a_generator_returns_a_value",
     "def g():\n"
     "    yield 4\n", "g", True),
    # A NESTED definition is a different frame with its own returns, so its
    # `return` is not this function's. Without this row the reader would say a
    # closure that returns nothing returns a value, and the refusal would never
    # fire for one.
    ("a_nested_defs_return_is_not_this_functions",
     "def g():\n"
     "    def h():\n"
     "        return 1\n"
     "    w = 1\n", "g", True),
    # …and the DEPTH-not-control-flow rule, which is a limitation rather than a
    # choice: CPython returns `None` on the path that falls off the end and this
    # path has no word for it there either, but the function plainly intends a
    # value and a declared return type usually says so. Pinned so that widening
    # the rule later is a visible change to this row rather than a silent one.
    ("a_return_on_one_path_only_still_reads_as_returning",
     "def g(n):\n"
     "    if n:\n"
     "        return 1\n", "g", True),
    # A FUNCTION THAT RETURNS A RETURN-LESS CALL'S RESULT PRODUCES NOTHING
    # EITHER, and this is the transitive half of the rule. `h` has a `return`
    # with an expression, so the source-only reader answers True; the expression
    # is `g(…)` and `g` produces no value, so the `return` hands back the very
    # word this path cannot carry. CPython's `h(1, 2)` is `None`, so
    # `print(h(1, 2))` has to be the same refusal `print(g(1, 2))` is, and the
    # resolver is what carries it — see `function_returns_a_value`'s
    # `callee_returns_value`.
    ("a_functions_only_return_a_return_less_call_yields_nothing",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def h(a, b):\n"
     "    return g(a, b)\n", "h", True),
    # …and the direction that keeps the transitive half from becoming a licence:
    # the same shape over a callee that DOES return a value is a function whose
    # result is a value, so a call to it stays printable.
    ("a_functions_return_of_a_value_returning_call_still_yields",
     "def g(a, b):\n"
     "    return a + b\n"
     "\n"
     "def h(a, b):\n"
     "    return g(a, b)\n", "h", True),
    # A cycle answers True, which is the safe direction: nothing here can decide
    # what two mutually-recursive functions produce, and a wrong "no value" would
    # refuse a program CPython runs.
    ("a_cycle_of_returns_still_reads_as_returning",
     "def g(n):\n"
     "    return h(n)\n"
     "\n"
     "def h(n):\n"
     "    return g(n)\n", "g", True),
]


# `__DATA`'s layout, as a model question with no image. The four
# `MODULE_GLOBAL_CASES` rows measure the same property the expensive way — two
# architectures, an image each — and this is the one that says it in 0.1 s, so a
# layout regression is a fast red rather than a four-image one. `run_layout`'s
# docstring has the measurement and the shape of the failure.
LAYOUT_CASES = [
    ("a_container_globals_words_are_outside_the_reserved_area",
     "D = {\"a\": 10, \"b\": 20}\n"
     "\n"
     "def main(n):\n"
     "    print(\"v:\", D[\"a\"])\n"
     "    return 0\n",
     "main", None),
    ("a_list_globals_words_are_outside_the_reserved_area",
     "L = [1, 2]\n"
     "\n"
     "def main(n):\n"
     "    print(\"v:\", L[0])\n"
     "    return 0\n",
     "main", None),
]

# ── the static-initializer walk, at the MODEL level and with no image ───────
#
# `model._static_container_words` is the reader that decides a module-level
# container literal's blob, and `model.container_element_without_a_word` asks it
# WHICH element it could not answer so the refusal can quote it.  Both are pure
# functions over an AST node, so they are checked here without a build: the
# bug this pins was a `NameError` out of the reader (the two arms appended to a
# local `missing` that stopped existing when the walk became a `ContextVar`),
# which no build-and-run row can see — the reader raises before anything is
# compiled, and the only caller that can reach it was added with the variable.
UNIT_CHECKS = [
    ("a_list_element_the_build_cannot_fold_is_NAMED_not_a_traceback",
     lambda: _missing_element_named(
         F.ListExpr(elements=[F.IntLiteral(value=1), F.IdentExpr(name="q")])),
     "q"),
    ("a_dict_key_the_build_cannot_fold_is_NAMED_not_a_traceback",
     lambda: _missing_element_named(
         F.DictExpr(pairs=[[F.IntLiteral(value=1), F.IdentExpr(name="q")]])),
     "q"),
    ("a_dict_key_that_IS_a_word_is_no_missing_element",
     lambda: _missing_element_named(
         F.DictExpr(pairs=[[F.IntLiteral(value=1), F.IntLiteral(value=2)]])),
     None),
    ("the_walk_is_still_None_with_no_reporter_listening",
     lambda: _static_words(F.ListExpr(
         elements=[F.IntLiteral(value=1), F.IdentExpr(name="q")])),
     None),
    ("the_walk_still_lays_out_an_all_word_literal",
     lambda: _static_words(F.ListExpr(elements=[F.IntLiteral(value=1),
                                               F.IntLiteral(value=2)])),
     [2, 1, 2]),
    # `_scalar_annotation` is what SHOWS a `.cast[.D]()` receiver is one
    # scalar, and a wider vector is not: `SIMD[DType.uint8, 4]`'s
    # `v.cast[.uint64]()` BUILT as `UInt64(v)` because the proof answered
    # `UInt8` for the vector ITSELF — the element's type is not the
    # vector's type. One lane IS `Scalar[D]` and stays the scalar its
    # element spells; an element of a wider vector is a scalar too, but
    # that is `_scalar_type_of`'s subscript arm (`x[i]` of a `SIMD[D, n]`
    # name), not this table. The build these answer is
    # `SCALAR_CAST_REFUSALS`' first row.
    ("a_wider_vector_is_not_the_scalar_its_element_type_is",
     lambda: _scalar_annotation_of("SIMD[DType.uint8, 4]"),
     None),
    ("a_one_lane_vector_is_the_scalar_its_element_type_is",
     lambda: _scalar_annotation_of("SIMD[DType.uint8, 1]"),
     "UInt8"),
    ("a_scalar_declaration_is_the_scalar_it_spells",
     lambda: _scalar_annotation_of("Scalar[DType.uint8]"),
     "UInt8"),
    ("a_plain_scalar_declaration_is_itself",
     lambda: _scalar_annotation_of("UInt32"),
     "UInt32"),
]


def _scalar_annotation_of(annotation):
    """What `formal.build._scalar_annotation` answers for a declaration."""
    from formal.build import _scalar_annotation
    return _scalar_annotation(annotation)


def _missing_element_named(node):
    """The NAME of the element `container_element_without_a_word` reports."""
    element = M.container_element_without_a_word(node)
    return getattr(element, "name", None)


def _static_words(node):
    """`_static_container_words` with nobody listening, as the hot path calls it."""
    return M._static_container_words(node)

#
# `a, b = rhs` is one construct with four target shapes, and the two
# architectures used to disagree about two of them.  arm64's `_tup_slot` already
# routed a `MemberExpr` element through `_store_var`, which is the frame-slot
# store; x86-64's `_emit_tuple_assign` built a list of NAMES and refused anything
# that was not one, so `h.x, h.y = p, q` was refused by name on x86-64 and
# answered correctly on arm64.  The fix is that the target element becomes
# whatever `_store_var` can store into — the same store, through the same
# function, so a tuple unpack and a plain `h.x = v` cannot disagree about where a
# field's value lands.
#
# The fourth shape is a SUBSCRIPT element (`a[0], b = 1, 2`), and it is the one
# that is not a `_store_var` key at all: an element of a blob has no frame home to
# name.  x86-64 refused it by node type (`got SubscriptExpr`) while arm64 routed
# it to its own `_emit_subscript_store_reg`, so one machine answered the program
# and the other declined it — and nothing in the suite exercised the shape, which
# is why it survived every merge that touched either half of the table.  It is
# now the same `("sub", el)` tag and the same store on both, so the tuple target's
# out-of-range index also exits(1) on both.

TUPLE_STORE_CASES = [
    # A receiver-relative field target OUTSIDE any constructor, which is the
    # reproducer the filing used and the shape `_store_var`'s frame-slot arm is
    # for.  Three targets so an off-by-one in the element pairing would show: the
    # answer is 3 + 4 + 7 and nothing else.
    ("tuple_store_to_receiver_fields",
     "class Tail:\n"
     "    x: int\n"
     "    y: int\n"
     "    z: int\n"
     "    def __init__(self):\n"
     "        self.x = 0\n"
     "        self.y = 0\n"
     "        self.z = 0\n"
     "    def total(self):\n"
     "        return self.x + self.y + self.z\n"
     "def main(n):\n"
     "    var t = Tail()\n"
     "    t.x, t.y, t.z = 3, 4, 7\n"
     "    printf(\"total=%d\", t.total())\n"
     "    return 0\n",
     "total=14"),
    # The same statement with `self` as the receiver, which is the spelling in
    # this repository's own code (`tools/procrun.py` has
    # `self.limit, self._chunks, self._size = limit, [], 0`) and which reaches a
    # DIFFERENT store: the method's own receiver frame rather than a local
    # holder's.  Pair it with a field target on a local too, so a pass that
    # handled only one of the two receiver shapes would answer one and not the
    # other.
    ("tuple_store_to_self_and_to_a_local",
     "class Pair:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "    def swap(self, p, q):\n"
     "        self.x, self.y = p, q\n"
     "    def total(self):\n"
     "        return self.x + self.y\n"
     "def main(n):\n"
     "    var a = Pair(1, 2)\n"
     "    a.swap(9, 8)\n"
     "    var b = Pair(0, 0)\n"
     "    b.x, b.y = 5, 6\n"
     "    printf(\"a=%d b=%d\", a.total(), b.total())\n"
     "    return 0\n",
     "a=17 b=11"),
    # A MIXED target: one field and one plain name.  The two shapes have
    # different homes (a frame slot and a register) and the pairing has to hold
    # across them, which is the case that would catch a rewrite that turned every
    # element into a field store.
    ("tuple_store_mixes_a_field_and_a_name",
     "class Pair:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "    def total(self):\n"
     "        return self.x + self.y\n"
     "def main(n):\n"
     "    var a = Pair(0, 0)\n"
     "    var b = 0\n"
     "    a.x, b = 7, 8\n"
     "    printf(\"a=%d b=%d\", a.total(), b)\n"
     "    return 0\n",
     "a=7 b=8"),
    # A NESTED group, which is the third shape and the one that was silently
    # miscounted rather than refused: x86-64 flattened it, so the outer arity
    # check compared the RHS blob's count (2) against a target count that
    # included the group's own elements (3) and the image exited(1) with nothing
    # printed — where arm64 and CPython both answer a=1 b=2 c=3.  Now the group
    # is a second unpack against the element at its position, and the arity
    # check at each level counts that level's elements and no other.
    ("tuple_store_to_a_nested_group",
     "def main(n):\n"
     "    var a = 0\n"
     "    var b = 0\n"
     "    var c = 0\n"
     "    a, (b, c) = 1, (2, 3)\n"
     "    printf(\"a=%d b=%d c=%d\", a, b, c)\n"
     "    return 0\n",
     "a=1 b=2 c=3"),
    # A DICT on the right, which is the fifth shape and the only one whose blob
    # is a PAIR blob.  CPython unpacks a mapping's KEYS, so `k, v = d` binds
    # `"ab"` and `"cde"` — and before this fix the images bound the key and then
    # the VALUE (`v` printed 100 where CPython prints `cde`), because both
    # emitters' blob unpack stepped at the ELEMENT stride: the same
    # `model.walk_stride` question `for k in d` already asked, in the one
    # construct that walks a dict without a `for`.  Measured before the fix, on
    # both architectures: `k` printed an interned string's ADDRESS (and a
    # DIFFERENT one per architecture), because the name's value kind was the
    # container's and `print` had no kind to choose a conversion from.
    #
    # So this one case pins both halves — the stride (the emitters) and the kind
    # (`ValueKinds._unpacked_element_kind`'s dict arm) — because either alone
    # leaves a wrong answer: the stride fix reads the right words into names
    # nothing can classify, and the kind fix alone prints the key correctly and
    # the value as an address.
    ("tuple_store_from_a_dict_binds_keys",
     "def main(n):\n"
     "    var d = {\"ab\": 100, \"cde\": 200}\n"
     "    var k = \"\"\n"
     "    var v = \"\"\n"
     "    k, v = d\n"
     "    print(\"k=\", k, \"v=\", v)\n"
     "    return 0\n",
     "k= ab v= cde\n"),
    # A SUBSCRIPT element target, the FOURTH shape and the one this backend used
    # to refuse by node type (`got SubscriptExpr`) while arm64 lowered it.  Two
    # targets on purpose, and in this order: the subscript store computes an
    # address through R10, which is the register this loop is walking the RHS
    # blob with, so `b` — read from `R10 + 8` AFTER the subscript store — is the
    # assertion that R10 survived it.  A version that stored the subscript
    # element's ADDRESS (the value-clobbering bug `_emit_subscript_store_reg`
    # exists for) still prints `a0=0`; a version that let the address
    # computation take R10 prints `b` as something else entirely.
    ("tuple_store_to_a_subscript_element_and_a_name",
     "def main(n):\n"
     "    var a = [0]\n"
     "    var b = 0\n"
     "    a[0], b = 1, 2\n"
     "    printf(\"a0=%d b=%d\", a[0], b)\n"
     "    return 0\n",
     "a0=1 b=2"),
    # Two subscript targets in ONE statement, out of order, with a plain name
    # after them: the second store's address computation reads a second base and
    # writes a second element, and the name after it is still read out of the
    # same blob — so this pins that the target loop's bookkeeping is per-element
    # and not per-statement, and that a swap is a swap (`a[1], a[0], b = 1, 2, 3`
    # leaves the list REVERSED, which is what CPython's parallel assignment
    # does and what a store that read the index first would not).
    ("tuple_store_to_two_subscript_elements_out_of_order",
     "def main(n):\n"
     "    var a = [0, 0]\n"
     "    var b = 0\n"
     "    a[1], a[0], b = 1, 2, 3\n"
     "    printf(\"a0=%d a1=%d b=%d\", a[0], a[1], b)\n"
     "    return 0\n",
     "a0=2 a1=1 b=3"),
    # A subscript target INSIDE a nested group, with a CALL in the index.  Both
    # halves are there for a reason: the group makes the outer unpack recurse,
    # and the recursion is the arm that has to save R10 across code that can
    # call — so this is the case that catches a bare `push %r10` there (RSP at 8
    # mod 16 at the call, which `otool -tvV` shows and no callee measured here
    # faulted on) as well as a store that loses either the value or the blob base.
    ("tuple_store_subscript_target_inside_a_nested_group",
     "def pick():\n"
     "    return 1\n"
     "def main(n):\n"
     "    var a = [0, 0]\n"
     "    var b = 0\n"
     "    var c = 0\n"
     "    var d = 0\n"
     "    a[pick()], (b, c) = 7, (2, 3)\n"
     "    d = 4\n"
     "    printf(\"a0=%d a1=%d b=%d c=%d d=%d\", a[0], a[1], b, c, d)\n"
     "    return 0\n",
     "a0=0 a1=7 b=2 c=3 d=4"),
]

# ── the GUARD for a refusal that is about a name, not about a construct ──
#
# `String()` on its own IS correct on this path — it is the address of an
# interned empty `char *`, and `printf("[%s]", a)` prints `[]` — so only a name
# that is ALSO used as a receiver can be refused.  A check that fired on the
# construction alone would refuse 11 stdlib files for binding a `char *`.
#
# **No CPython oracle for this one, and the reason is the point**: `String` is a
# builtin this path defines and CPython does not, so the oracle program is a
# different program.  That is why the expected value is pinned instead — the
# assertion is "this builds and prints the empty string", which is a fact about
# the REPRESENTATION and not about the language, and there is no CPython run that
# could confirm it.  It is a separate group rather than a `want_stdout` on an
# oracle case so the difference is visible in the file rather than hidden in a
# flag.
FIXED_CASES = [
    # A dict literal that spells one key twice keeps the LAST pair, so `d["a"]`
    # is the list.  Both of these were refused until string keys were compared
    # by text.
    ("a_dict_whose_one_key_holds_two_kinds_keeps_the_last",
     "def main(n):\n"
     "    var d = {\"a\": 1, \"a\": [2, 3]}\n"
     "    printf(\"%d %d\", len(d[\"a\"]), len(d))\n"
     "    return 0\n",
     "2 1"),
    # A string index says its base is a dict, whatever the parameter declares.
    ("a_string_index_against_an_undeclared_parameter",
     "def show(d):\n"
     "    printf(\"%d|\", d[\"a\"])\n"
     "    return 0\n"
     "\n"
     "def main(n):\n"
     "    show({\"b\": 5, \"a\": 1})\n"
     "    show({\"a\": 7})\n"
     "    return 0\n",
     "1|7|"),
    # `a == b` where only the RIGHT operand's struct declares `__eq__`: CPython
    # asks the reflected method, `B.__eq__(b, a)`.
    ("two_structs_only_the_right_one_with_an_eq",
     "class A:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "\n"
     "class B:\n"
     "    x: int\n"
     "    y: int\n"
     "    z: int\n"
     "    def __init__(self, p, q, r):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "        self.z = r\n"
     "    def __eq__(self, other):\n"
     "        return self.z == 3\n"
     "\n"
     "def main(n):\n"
     "    var a = A(1, 2)\n"
     "    var b = B(1, 2, 3)\n"
     "    var c = B(1, 2, 4)\n"
     "    printf(\"%d%d%d%d\", 1 if a == b else 0, 1 if a == c else 0,\n"
     "           1 if a != b else 0, 1 if a != c else 0)\n"
     "    return 0\n",
     "1001"),
    ("a_conversion_is_fine_until_something_writes_a_field_through_it",
     "def main(n):\n"
     "    var a = String()\n"
     "    printf(\"[%s]\", a)\n"
     "    return 0\n",
     "[]"),
    # ── a container in a field, put there by the CONSTRUCTOR ──
    #
    # The container row of the same question.  A container has no LITERAL
    # class-level default on this path (`struct_frame_representable` refuses one
    # by name: "the default is not a literal"), so the CONSTRUCTOR is the only
    # thing that can give the slot a value, and for a long time that door was
    # shut: `len(self._data)` was refused with "this slot's DECLARED type is
    # 'List[Int]' … what is missing is the VALUE", which is TRUE of a struct with
    # no constructor and FALSE of this one, whose `__init__` is inlined at the
    # construction site and stores `[1, 2, 3]`.
    #
    # `std/collections/binary_heap.mojo` is the shape this was found on, and its
    # two halves are the two halves of the value: `len(self._data)` through a
    # `__len__` (the receiver IS the one field), and `len(b)` through a bare
    # name.  Both are here, and BOTH containers are in ONE image, so a
    # classification that answered one and not the other would show up as two
    # numbers that must agree.
    #
    # A PINNED expectation rather than the oracle the cases above carry, and
    # the reason is the one `a_conversion_is_fine_until_something_writes_a_field_
    # through_it` gives for being in FIXED_CASES: the program uses constructs
    # CPython cannot parse at all (`struct`, `out self`, `List[Int]()`), so there
    # is no oracle text to derive.  4 and 0 are what the SOURCE says — four
    # elements and an empty container — and both architectures were measured to
    # return them.
    ("a_one_field_container_struct_measures_its_own_len",
     "struct Sized:\n"
     "    var _data: List[Int]\n"
     "\n"
     "    def __init__(out self):\n"
     "        self._data = [1, 2, 3, 4]\n"
     "\n"
     "    def size(self) -> Int:\n"
     "        return len(self._data)\n"
     "\n"
     "    def __len__(self) -> Int:\n"
     "        return len(self._data)\n"
     "\n"
     "def main(n):\n"
     "    var s = Sized()\n"
     "    printf(\"m=%d l=%d\", s.size(), len(s))\n"
     "    return 0\n",
     "m=4 l=4"),
    # The EMPTY container, which is the same program with a different blob: a
    # zero-operand construction rather than a display.  It is here because
    # `BinaryHeap.__init__` is `self._data = List[Self.T]()` and not a display,
    # and because the two are lowered by DIFFERENT emitters (`_emit_empty_blob`
    # and `_emit_list`) — a kind claimed for one says nothing about the other.
    # 0 rather than 4 is the whole difference between the cases.
    # The RESERVATION spelling, which is `std/collections/binary_heap.mojo`'s
    # second constructor and the one store that was keeping the value model shut
    # for that whole file: `self._data = List[Self.T](capacity=capacity)`. A
    # capacity is a request for room, not a statement about contents, so the
    # container it builds is empty — 0 — and the answer is the same blob the
    # zero-operand form builds. Both forms are in this ONE program, and the
    # local is the second reader of the same value, so a classification that
    # answered the field and not the local (which is what happened: the local
    # was classified an integer and `len(d)` said "an integer has no length")
    # shows up as two numbers that must agree.
    ("a_reserved_container_measures_zero_and_is_not_an_integer",
     "struct Cap:\n"
     "    var _data: List[Int]\n"
     "\n"
     "    def __init__(out self):\n"
     "        self._data = List[Int](capacity=8)\n"
     "\n"
     "    def size(self) -> Int:\n"
     "        return len(self._data)\n"
     "\n"
     "def main(n):\n"
     "    var c = Cap()\n"
     "    var d = List[Int](capacity=4)\n"
     "    printf(\"f=%d l=%d\", c.size(), len(d))\n"
     "    return 0\n",
     "f=0 l=0"),
    ("a_one_field_container_struct_built_empty_measures_zero",
     "struct Sized:\n"
     "    var _data: List[Int]\n"
     "\n"
     "    def __init__(out self):\n"
     "        self._data = List[Int]()\n"
     "\n"
     "    def size(self) -> Int:\n"
     "        return len(self._data)\n"
     "\n"
     "def main(n):\n"
     "    var s = Sized()\n"
     "    printf(\"z=%d\", s.size())\n"
     "    return 0\n",
     "z=0"),
    # ── a one-word struct a CALL hands back ──
    #
    # A local bound from a call whose declared `-> T` names a one-field struct
    # holds that struct's sole field, exactly as a construction does — and it
    # did not: `r = Box(41)` lowered and `r = make(41)` was refused
    # ("'r.n' is a field access through 'r', and this path has no way to say what
    # 'r' holds"), while `make(41).get()` lowered because the method lift reads
    # the declared return type and the field read had no reader for it. The same
    # call result was classified by one lowering and not the other.
    #
    # Both spellings are in ONE image and every number is distinct, so a
    # classification that answered one and not the other shows up as two numbers
    # that must agree. `make(7).get()` is the method-lift control: it passed
    # before this change, so it is the guard that the field-read fix did not
    # disturb the path that already worked.
    ("a_call_result_bound_to_a_local_reads_its_sole_field",
     "struct Box:\n"
     "    var n: Int\n"
     "\n"
     "    def get(self) -> Int:\n"
     "        return self.n\n"
     "\n"
     "def make(k: Int) -> Box:\n"
     "    return Box(k)\n"
     "\n"
     "def main(n):\n"
     "    var a = Box(41)\n"
     "    var b = make(41)\n"
     "    printf(\"ctor=%d call=%d m=%d\", a.n, b.n, make(7).get())\n"
     "    return 0\n",
     "ctor=41 call=41 m=7"),
    ("a_call_result_field_access_direct",
     "struct Box:\n"
     "    var n: Int\n"
     "\n"
     "def make(k: Int) -> Box:\n"
     "    return Box(k)\n"
     "\n"
     "def main(n):\n"
     "    printf(\"d=%d\", make(41).n)\n"
     "    return 0\n",
     "d=41"),
    ("a_call_result_field_access_direct_chained",
     "struct Box:\n"
     "    var n: Int\n"
     "\n"
     "def make(k: Int) -> Box:\n"
     "    return Box(k)\n"
     "\n"
     "def add1(k: Int) -> Int:\n"
     "    return k + 1\n"
     "\n"
     "def main(n):\n"
     "    printf(\"d=%d\", add1(make(40).n))\n"
     "    return 0\n",
     "d=41"),
    ("a_call_result_field_access_from_module_func",
     "struct Box:\n"
     "    var n: Int\n"
     "\n"
     "def make(k: Int) -> Box:\n"
     "    return Box(k)\n"
     "\n"
     "def main(n):\n"
     "    printf(\"d=%d\", make(41).n)\n"
     "    return 0\n",
     "d=41"),
    # ── walking a DICT, which is not walking a list ──
    #
    # A dict is a PAIR blob: `[count][k0][v0][k1][v1]…`, one COUNT per PAIR.
    # A list is `[count][e0][e1]…`, one COUNT per WORD, and every walk over a
    # blob until now stepped one word — so `for k in d` read `k0, v0, k1`,
    # bound half the values, skipped half the keys, and exited 0. Measured on
    # both architectures for `{10: 100, 20: 200}`: `10 100` where CPython
    # prints `10 20`; and for `{30: 1, 10: 2, 20: 3}`, `30 1 10`. The keys
    # are printed, so the values cannot pass for them.
    #
    # Keys AND values are made distinguishable by magnitude: the old walk
    # printed a value in the second slot of a table, so a table whose values
    # equal their keys would hide it. This one cannot.
    ("for_in_a_dict_yields_every_key_and_no_value",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    for k in d:\n"
     "        print(\"k:\", k)\n"
     "    return 0\n",
     "k: 10\nk: 20\nk: 30\n"),
    # The same walk with the keys ACCUMULATED rather than printed: a body that
    # only counts cannot see which keys it saw, so this is the shape that turns
    # a skipped key into a wrong number instead of a wrong line — and a
    # three-pair table is where the element stride reads `k0, v0, k1` and the
    # pair stride reads `k0, k1, k2`.
    ("for_in_a_dict_summed_over_keys_is_the_key_sum",
     "def main(n):\n"
     "    var d = {10: 100, 20: 200, 30: 300}\n"
     "    var s = 0\n"
     "    for k in d:\n"
     "        s = s + k\n"
     "    printf(\"s=%d\", s)\n"
     "    return 0\n",
     "s=60"),
    # A STRING-keyed dict, which is the SECOND half of the same fix and was
    # wrong in its own way. The target's kind came from the container's element
    # kind, and a dict classifies as a bare `list`, so a loop target was an
    # INTEGER: `print(k)` printed the key's own `char *` as a plausible ten-digit
    # address, and `len(k)` was refused as "an integer has no length" about a
    # string the source plainly wrote. Measured before the fix on both
    # architectures: `4329047400` where CPython prints `bb`.
    #
    # `len` is the observation rather than `print` because it is the stronger
    # one — it needs the target's kind to be a string, and a fix that only
    # taught `print` to guess would leave it refused.
    ("for_in_a_dict_of_strings_binds_a_string_target",
     "def main(n):\n"
     "    var d = {\"ab\": 1, \"cde\": 2}\n"
     "    for k in d:\n"
     "        print(\"n:\", len(k))\n"
     "    return 0\n",
     "n: 2\nn: 3\n"),
    # The dict as a LITERAL iterable, which is a different reader of the same
    # question (no binding statement at all) and a different spelling of it.
    ("for_in_a_dict_literal_binds_a_string_target",
     "def main(n):\n"
     "    for k in {\"ab\": 1, \"cde\": 2}:\n"
     "        print(\"s:\", k)\n"
     "    return 0\n",
     "s: ab\ns: cde\n"),
    # And a dict that arrives as a PARAMETER, where the shape is stated by an
    # annotation rather than by a literal: the one case `_iterable_dict_key_kind`
    # deliberately answers nothing for (no initializer to read keys out of),
    # and the one where the STRIDE still has to be right — a wrong stride over
    # an annotated parameter is the same silent wrong answer as over a literal.
    ("for_in_a_dict_parameter_yields_every_key",
     "def total(d: dict):\n"
     "    var s = 0\n"
     "    for k in d:\n"
     "        s = s + k\n"
     "    return s\n"
     "\n"
     "def main(n):\n"
     "    printf(\"t=%d\", total({10: 1, 20: 2}))\n"
     "    return 0\n",
     "t=30"),
    # A LIST is the control: the walk over a one-word-per-count blob steps one
    # word, and a fix that moved it to the pair stride would read past the end
    # of this table and print whatever the frame holds next.
    ("for_in_a_list_still_steps_one_word",
     "def main(n):\n"
     "    var xs = [10, 20, 30]\n"
     "    var s = 0\n"
     "    for x in xs:\n"
     "        s = s + x\n"
     "    printf(\"s=%d\", s)\n"
     "    return 0\n",
     "s=60"),
    # ── a membership test, which is the same walk with a needle ──
    #
    # `k in haystack` scans the blob the same way a `for` does, and it had its
    # OWN two defects, both of them silent on arm64 and both measured on x86-64
    # — which is why these cases check BOTH backends: one architecture being
    # right is not a passing row.
    #
    # THE REGISTER CLOBBER. The scan held the COUNT in R10 and reloaded the
    # needle into R10 inside the loop, so from the second iteration the bound
    # was the needle's own value: `i >= needle` is false for every index a blob
    # has, and a MISS walked straight out of the blob into the frame. Measured
    # on x86-64 with arm64 answering the same text correctly: this case died
    # with SIGSEGV (exit 139) on the FIRST test and printed nothing.
    #
    # The needle is a string here, so the runaway bound is an address — the scan
    # had to walk four billion words before it could stop, and it faulted long
    # before that. A HIT was right by luck, because the runaway scan reaches
    # the NEXT element on the way past the end; that is why this case is a
    # MISS and why the hit/miss pair is the shape that shows the defect.
    ("membership_a_missing_string_needle_in_a_list",
     "def main(n):\n"
     "    var xs = [\"ab\", \"cde\"]\n"
     "    print(\"hit:\", 1 if \"ab\" in xs else 0)\n"
     "    print(\"miss:\", 1 if \"zz\" in xs else 0)\n"
     "    return 0\n",
     "hit: 1\nmiss: 0\n"),
    # …and over a DICT, which is the same bound bug reached through a pair blob.
    # arm64 had the pair stride here from the start and answered both lines.
    ("membership_a_missing_string_needle_in_a_dict",
     "def main(n):\n"
     "    var d = {\"a\": 10, \"b\": 20}\n"
     "    print(\"hit:\", 1 if \"b\" in d else 0)\n"
     "    print(\"miss:\", 1 if \"zz\" in d else 0)\n"
     "    return 0\n",
     "hit: 1\nmiss: 0\n"),
    # THE INTEGER NEEDLE, and the half of the clobber that is a WRONG ANSWER
    # rather than a crash: the bound became the needle's value, so a miss read
    # that many words of adjacent frame and called the result "not found" —
    # which is only right while none of them equals the needle. Measured on
    # x86-64 before the fix: `999 in [10, 20]` returned 0 having read 999
    # words past the end. The needle is 99 here and the table is longer, so the
    # scan cannot stop early even by accident.
    ("membership_a_missing_integer_needle_in_a_list",
     "def main(n):\n"
     "    var xs = [10, 20, 30]\n"
     "    print(\"hit:\", 1 if 30 in xs else 0)\n"
     "    print(\"miss:\", 1 if 99 in xs else 0)\n"
     "    return 0\n",
     "hit: 1\nmiss: 0\n"),
    # `not in` over the same blobs, because the inversion is applied at the two
    # exits and a scan that leaves the loop the wrong way shows up in exactly
    # one of them.
    ("membership_not_in_over_a_list_and_a_dict",
     "def main(n):\n"
     "    var xs = [\"ab\", \"cde\"]\n"
     "    var d = {\"a\": 1, \"b\": 2}\n"
     "    print(\"a:\", 1 if \"zz\" not in xs else 0)\n"
     "    print(\"b:\", 1 if \"ab\" not in xs else 0)\n"
     "    print(\"c:\", 1 if \"zz\" not in d else 0)\n"
     "    print(\"d:\", 1 if \"a\" not in d else 0)\n"
     "    return 0\n",
     "a: 1\nb: 0\nc: 1\nd: 0\n"),
    # A membership test over a dict whose VALUES are what the element stride
    # would compare: at the element stride this scan reads `k0, v0, k1`, so it
    # answers for a key that is not there whenever a VALUE matches the needle,
    # and misses a key that is there whenever the value in front of it does not
    # match. Values are chosen to collide with the key set on purpose.
    ("membership_over_a_dict_compares_keys_and_not_values",
     "def main(n):\n"
     "    var d = {10: 20, 30: 40}\n"
     "    print(\"key:\", 1 if 30 in d else 0)\n"
     "    print(\"value:\", 1 if 40 in d else 0)\n"
     "    print(\"absent:\", 1 if 20 in d else 0)\n"
     "    return 0\n",
     "key: 1\nvalue: 0\nabsent: 0\n"),
    # A TUPLE haystack, so the fix is not a list-only one: a tuple is the same
    # one-word-per-count blob spelled differently.
    ("membership_over_a_tuple",
     "def main(n):\n"
     "    var t = (4, 5, 6)\n"
     "    print(\"hit:\", 1 if 5 in t else 0)\n"
     "    print(\"miss:\", 1 if 99 in t else 0)\n"
     "    return 0\n",
     "hit: 1\nmiss: 0\n"),
]

# ── what a holder MAY be assigned, which is what the refusal above is about ──
#
# The check exists because a name that holds a frame address is never removed
# from the holder set, so a later store of a plain word leaves every field access
# through it reading `[word + 8·slot]`.  These three are the shapes that must
# keep working, and each is one of the three the refusal names: a CONSTRUCTION
# under a branch (a frame the analysis cannot see the path to, so it must be
# accepted on both paths), a COPY under a different name, and a field write
# through a method's own `self` — which is a `self.x` store and not a rebinding
# of `self`, and is the shape a too-eager check would break first.
HOLDER_ASSIGN_CASES = [
("holder_may_be_construction_copy_and_self_write",
     "class R:\n"
     "    def __init__(self, v):\n"
     "        self.a = v\n"
     "        self.b = 0\n"
     "    def get(self):\n"
     "        return self.a\n"
     "    def swap(self, other):\n"
     "        self.a = other.a\n"
     "        self.b = other.b\n"
     "    def total(self):\n"
     "        return self.a + self.b\n"
     "\n"
     "def pick(r, n):\n"
     "    if n:\n"
     "        var r2 = R(9)\n"
     "        return r2.get()\n"
     "    return r.get()\n"
     "\n"
     "def main(n):\n"
     "    var r = R(7)\n"
     "    var s = R(3)\n"
     "    t = s\n"
     "    r.swap(s)\n"
     "    printf(\"a=%d b=%d c=%d\", pick(r, n), t.get(), r.total())\n"
     "    return 0\n",
     "a=9 b=3 c=3"),
]

# ── a module-level STORE, which is the position a measurement got wrong ──
#
# These four rows are `MODULE_GLOBAL_CASES` rather than a group of their own
# because they are module-global cases: a name bound at file level, read from
# somewhere else. What makes them a group is the POSITION of the store.
#
# A module-level store is compiled as an ordinary store in the synthetic
# `__module_body__` (`_module_body_function`), the name gets the module's
# `__DATA` slot (`module_body_store_names`), and both emitters' `AssignStmt`
# arm lowers whatever expression it is handed. A doc once recorded the opposite
# — that `TOP = 9 if 1 else 3` at file level "answers 0 on arm64 and 0 on
# x86-64" — and a fence was built on it that REFUSED every `max`/`min` written
# at module level. The measurement was wrong at its root: it read the image's
# `$?` (the process exit status, 0 for a module that stores a name and calls
# nothing — in CPython too) against `python3 -c 'print(9 if 1 else 3)'`, a
# DIFFERENT program. Reading the value observably instead answers 9.
#
# So the read has to be observable here, which shapes the cases twice over.
# `print(TOP)` of a module global is REFUSED ("cannot tell whether IdentExpr is
# a string or a number"), so each case binds the name to an annotated local
# first; and the read is in the MODULE BODY rather than in a `def`, because a
# module with a body enters at the body (`entry_function` rule 1) and the
# harness's own `sys.exit(main(1))` would be the only thing calling `main` —
# which CPython also does, and which would leave the store unread in the image.
# Reading in the body is the same position the store is in, which is the
# position under test. The annotation is a read of the module's slot and
# nothing else — it does not fold, because the value it reads is not a literal.
#
# `a_module_level_store_of_a_conditional_expression_is_the_arm_it_took` is the
# row that would have caught the fence, and the other three are the neighbours
# that show the store path is not special-casing anything: arithmetic over a
# ternary, a `max` the rewrite lowers, and a store whose value is a call (which
# needs a `__DATA` slot rather than a folded literal, so it exercises the other
# half of the same path). Each carries a trivial `main` because the harness
# appends the call to it.
MODULE_BODY_STORE_CASES = [
    # No store at all: the body's only effect is the print. This is the root
    # cause the four store rows below sit on top of. A program's body is
    # entered by the startup stub, and it was ALSO registered as a load-time
    # initializer (`__mod_init_func` / `__init_offsets`), so dyld ran it once
    # before `main` and the stub ran it again. Measured 2026-12-10: `printf`
    # at file level printed twice on both architectures.
    ("a_module_body_that_only_prints_runs_once",
     "printf(\"v=%d\", 9)\n"
     "\n"
     "def main(n):\n"
     "    return 0\n",
     "v=9"),
    ("a_module_level_store_of_a_conditional_expression_is_the_arm_it_took",
     "TOP = 9 if 1 else 3\n"
     "v: Int = TOP\n"
     "printf(\"v=%d\", v)\n"
     "\n"
     "def main(n):\n"
     "    return 0\n",
     "v=9"),
    ("a_module_level_store_of_arithmetic_over_a_conditional_expression",
     "TOP = (9 if 1 else 3) + 1\n"
     "v: Int = TOP\n"
     "printf(\"v=%d\", v)\n"
     "\n"
     "def main(n):\n"
     "    return 0\n",
     "v=10"),
    ("a_module_level_store_of_an_extremum_is_the_select_it_is",
     "TOP = max(3, 9)\n"
     "v: Int = TOP\n"
     "printf(\"v=%d\", v)\n"
     "\n"
     "def main(n):\n"
     "    return 0\n",
     "v=9"),
    ("a_module_level_store_of_a_call_needs_the_slot_rather_than_a_fold",
     "def g() -> Int:\n"
     "    return 7\n"
     "\n"
     "TOP = g() * 3\n"
     "v: Int = TOP\n"
     "printf(\"v=%d\", v)\n"
     "\n"
     "def main(n):\n"
     "    return 0\n",
     "v=21"),
]

# ── what a module-level binding may be used for, which is what the two
#    read/assign refusals below are about ──
#
# Both refusals are about a function and a module-level name COLLIDING, and a
# check that fired on the collision rather than on the shape would refuse the
# case CPython is happy with: a local that shadows a module global without
# writing it.  That is the one the path already gets right — a folded module
# constant is SUBSTITUTED at every read, and a local that shadows it never
# reaches the module's storage — so it is pinned here, together with the
# shadow-free read beside it.
MODULE_GLOBAL_CASES = [
    ("a_local_may_shadow_a_module_global_and_the_module_keeps_its_value",
     "G = 5\n"
     "\n"
     "def shadow():\n"
     "    G = 99\n"
     "    return G\n"
     "\n"
     "def rd():\n"
     "    return G\n"
     "\n"
     "def main(n):\n"
     "    printf(\"s=%d r=%d g=%d\", shadow(), rd(), G)\n"
     "    return 0\n",
     "s=99 r=5 g=5"),
    # THE SAME NAME, WRITTEN through a `global` declaration — which the
    # language allows and which used to have nowhere to live.
    #
    # This case was a REFUSAL (`REFUSALS`, below, with the needle "G is
    # declared `global` in bump() and assigned there") and it moved HERE
    # because the refusal became the wrong answer, not because the test grew
    # tired of it. Two branches fixed the same construct in the same batch
    # without ever meeting (`git merge-base` of `81b6d101` and `4b5629aa` is
    # `a0c09694`, and neither is an ancestor of the other):
    #
    #   * `formal-value-model` added `mutated_module_global_refusal` and this
    #     case with it. Its measurement is in that function's docstring and is
    #     still exactly right about the tree IT saw: CPython answers 6 and 6,
    #     and this path answered 10601485 and 5 on arm64, 11 and 5 on x86-64.
    #   * `formal-module-globals` gave every name a function writes a real
    #     `__DATA` slot, and its own `formal/build.py` comment says what that
    #     does to this check: "`formal-module-globals` landed the slot, so
    #     refusing it now refuses a program this path computes exactly".
    #
    # So the storage arrived, the refusal's premise went with it, and the
    # refusal itself was narrowed to `declared_globals & assigned -
    # module_slots()` — which is right, and which makes this case a program the
    # path now computes. Measured on the merged tree, both architectures, the
    # image built and printed `bump=6 read=6`, which is what CPython prints.
    #
    # It is here rather than deleted because a wrong answer is worse than no
    # answer and the fix is exactly the kind one regression undoes: pin what
    # the path computes now, so the day a `global` write stops reaching its
    # slot this reads as `bump=<garbage> read=5` against CPython instead of
    # passing.
    ("a_module_global_a_function_declares_global_and_assigns_it",
     "G = 5\n"
     "\n"
     "def bump():\n"
     "    global G\n"
     "    G = G + 1\n"
     "    return G\n"
     "\n"
     "def rd():\n"
     "    return G\n"
     "\n"
     "def main(n):\n"
     "    printf(\"bump=%d read=%d\", bump(), rd())\n"
     "    return 0\n",
     "bump=6 read=6"),
    # ── a dict that arrives from a CALL, and a string subscript over it ──
    #
    # `d["a"]` has two readings on this path and the INDEX chooses neither of
    # them: a dict KEY scan or a byte offset into a `char *`, and which one it
    # is comes from the BASE. Every container is one word with an 8-byte count
    # header here, so the KIND of the base cannot say — which is why
    # `_is_dict_subscript` is a separate question from `kind_of`, and why the
    # three spellings below were three separate faults:
    #
    #   * `D = {"a": 1}` at module level  — worked (the slot's initializer)
    #   * `D = mk()` at module level       — fixed 2026-10-02 (the callee's
    #                                          declared return type)
    #   * `d = mk()` as a LOCAL, and `def show(d: dict)` — BOTH exited 1 with
    #     nothing printed, from a green build, on both architectures: the
    #     binding held no dict literal for `_note_binding` to see, so the
    #     subscript took the SEQUENCE path and read the key's interned ADDRESS
    #     as an element offset.
    #
    # The two value cases are the two halves of that, and the second one is the
    # row that says the fix is not annotation-only: an UNANNOTATED callee whose
    # `return` states a dict literal has as much evidence as an annotated one.
    ("a_dict_from_a_call_with_a_declared_return_type",
     "def mk() -> dict:\n"
     "    var d = {\"a\": 1}\n"
     "    return d\n"
     "\n"
     "def main(n):\n"
     "    var d = mk()\n"
     "    printf(\"%d|\", d[\"a\"])\n"
     "    return 0\n",
     "1|"),
    ("a_dict_from_an_unannotated_call_whose_return_states_one",
     "def mk():\n"
     "    var d = {\"a\": 1}\n"
     "    return d\n"
     "\n"
     "def main(n):\n"
     "    var d = mk()\n"
     "    printf(\"%d|\", d[\"a\"])\n"
     "    return 0\n",
     "1|"),
    # A PARAMETER, which is the spelling with no BINDING statement at all:
    # `_note_binding` never sees it, so the annotation is the only evidence
    # there is. This is the row `declared_type_is_dict` exists for.
    ("a_dict_subscript_through_a_dict_annotated_parameter",
     "def show(d: dict):\n"
     "    printf(\"%d|\", d[\"a\"])\n"
     "    return 0\n"
     "\n"
     "def main(n):\n"
     "    show({\"a\": 1})\n"
     "    return 0\n",
     "1|"),
    # ── a DICT FIELD, which is the one base shape no BINDING statement reaches ──
    #
    # `self.seen` is not a name this function bound and not a parameter, so
    # `_dict_names` has nothing to say about it and the emitter's dict dispatch
    # fell through to the blob walk: the string index became an ELEMENT OFFSET,
    # the bounds check failed, and the build was REFUSED with "the INDEX is a
    # string and nothing in the source says what `self.seen` holds" — a sentence
    # about a declaration (`var seen: dict`) that is right there on
    # the struct. Both architectures, and `model.frame_slot_field_is_dict` is the
    # twin of `model.frame_slot_field_kind` that reads it.
    #
    # Two rows and both are needed, because they are the two ways the field's
    # value gets there: a MODULE-LEVEL frame's slots are laid out in `__DATA` by
    # `model.module_frame_slot_initializer`, and a LOCAL's are inlined from the
    # constructor's own body at the construction site (`init_body_stores`). A
    # rule that only knew the first would be green here and wrong on the shape
    # most real code writes.
    #
    # `{"a": 7, "b": 9}` rather than `{}` because the READ is the capability
    # this row is about. A dict STORE of a key the blob does not hold used to
    # be a separate wall; it is not any more — that is CPython's INSERT, the
    # pair blob is reserved for it (`formal/model.py`'s `dict_store_capacity`)
    # and `test_formal_run.py` carries the cases — so the spelling here is
    # chosen for the read and not to dodge a store.
    ("a_dict_field_read_through_its_method",
     "class Loader:\n"
     "    seen: dict\n"
     "    hits: int\n"
     "\n"
     "    def __init__(self):\n"
     "        self.seen = {\"a\": 7, \"b\": 9}\n"
     "        self.hits = 0\n"
     "\n"
     "    def get(self, k):\n"
     "        return self.seen[k]\n"
     "\n"
     "_loader = Loader()\n"
     "\n"
     "def main(n):\n"
     "    printf(\"%d %d\", _loader.get(\"a\"), _loader.get(\"b\"))\n"
     "    return 0\n",
     "7 9"),
    ("a_dict_field_read_through_its_method_on_a_local",
     "class Loader:\n"
     "    seen: dict\n"
     "    hits: int\n"
     "\n"
     "    def __init__(self):\n"
     "        self.seen = {\"a\": 7, \"b\": 9}\n"
     "        self.hits = 0\n"
     "\n"
     "    def get(self, k):\n"
     "        return self.seen[k]\n"
     "\n"
     "def main(n):\n"
     "    l = Loader()\n"
     "    printf(\"%d %d\", l.get(\"a\"), l.get(\"b\"))\n"
     "    return 0\n",
     "7 9"),
]

# (name, source, needle the refusal must contain)
#
# AGREE-OR-REFUSE, and the two rows are now TWO DIFFERENT REFUSALS rather than
# one — which is what their needles are for, because they are the two halves of
# the split and a rule that answered either shape with the other's message would
# pass the looser of the pair.
#
#   * `one_name_two_candidate_structs`: the NAME holds a different frame on each
#     path that binds it and only ONE candidate declares a dunder, so which call
#     the comparison lowers to depends on the path and this analysis has no path
#     sensitivity. The needle is that clause.
#   * Its old partner, `a == b` where only the RIGHT operand's struct declares
#     `__eq__`, was refused here until the reflected method was called for it
#     (`formal/operators.py`); it is a row of FIXED_CASES now.
#
# **The pre-change tree answered `cross_struct` with a flag-setting compare of
# two addresses and NO DIAGNOSTIC**, and that was a wrong answer rather than an
# absent one; the refusal above replaced it, and its REASON was a half-written
# paragraph until 2026-10-05 — it told a reader to "give each name one binding,
# or give every candidate the same `__eq__`", neither of which can fix a program
# whose names are already bound once each. See
# eq dispatch behavior is covered by tests.


REFUSALS = [
    # THE GENERAL RULE, with NO module-level binding of the name anywhere, and
    # its sibling two entries below this list apart is the case where there IS
    # one (`a_local_read_before_its_first_assignment_is_refused`, which reads the
    # module's `G`).  Both are here because they are two DIFFERENT rules and a
    # test that pins only the narrower one cannot tell which of them fired: the
    # narrow rule's message names the module-level binding and the general one's
    # does not, so this case's needle is a clause the narrow message does not
    # contain.
    #
    # It is the case that was open for years as a QUESTION rather than a defect:
    # a syntactic scan measured the general rule at 233 sites in 57 files and
    # concluded that enforcing it was "a coverage cost of a different order
    # from the one site the module-global rule fixes", so only the narrow rule
    # shipped. That scan was a FLOOR produced by a different, weaker algorithm:
    # the rule is
    # enforced by `formal/model.py::read_before_store`, a "definitely stored"
    # FIXPOINT over the function's CFG, so a store in every arm of a conditional
    # dominates a read and no syntactic ordering can see that. Measured on this
    # tree 2026-10-05 through `formal/build.py::_unstored_read` — the
    # implementation's own reader, not a re-derivation — over the 975 functions
    # of `formal/hostmods/`, the modules the gate compiles: **0 findings**, and
    # the sweep's ranked-cause table has no read-before-store row at three files
    # or more. `test_formal_read_before_store.py` now reports that number as a
    # case so it cannot rot silently, which is what the old figure did.
    #
    # The message matters as much as the refusal: it says CPython raises
    # `UnboundLocalError` for this program, and it says WHY this path cannot
    # (the allocator gives `x` a home because the function assigns it somewhere,
    # and the image has no way to mean "unbound"). A refusal that named only the
    # local would be a sentence about register allocation for what is a
    # statement about the language.
    ("a_local_read_before_its_first_store_is_refused_with_no_module_binding",
     "def bump(n):\n"
     "    x = x + n\n"
     "    return x\n"
     "\n"
     "def main(n):\n"
     "    printf(\"r=%d\", bump(n))\n"
     "    return 0\n",
     "before anything in this function stores it"),
    # …and the same rule at a position that is neither a `return` nor an
    # assignment's right-hand side, because the analysis is a dominance question
    # over the CFG and a rule that only fired on straight-line code would have
    # been the syntactic scan all over again. `p` is stored in ONE arm of the
    # `if` and read in the `print` below it: CPython raises whenever `n` is
    # falsey, and the read is the only use of the name.
    ("a_local_read_in_one_arm_then_read_after_the_if_is_refused",
     "def pick(n):\n"
     "    if n > 2:\n"
     "        p = n * 2\n"
     "    print(p)\n"
     "    return 0\n"
     "\n"
     "def main(n):\n"
     "    return pick(n)\n",
     "before anything in this function stores it"),
    # A `DType`-ANNOTATED FRAME SLOT is a TYPE, and the kind table now says so.
    # `S` has ONE field, so `self` IS `self.d` (`one_word_receiver_kind`), and
    # `len(self)` is `len()` of a type tag. Before the `DType` row this was
    # "classified as 'int', and an integer has no length" -- a sentence about a
    # value the declaration says is a type, on both architectures. Nothing is
    # newly refused: `len()` of a tag has no answer either way, and the two
    # rows that exist for it (`len_refusal`'s TYPE_KIND row and
    # `frame_slot_value_refusal`'s) are both about the same refusal.
    #
    # The default is the literal `5` rather than `DType.int32` on purpose: a
    # field with no materializable class-level default gets no kind at all
    # (`struct_field_kind`'s gate), so the row has to be one the gate opens.
    #
    # The needle is the new `frame_slot_value_refusal` row rather than
    # `len_refusal`'s, because this spelling is read as a FRAME SLOT (`self.d`
    # is a load at `base + 8k`) and so goes through the slot table. The sentence
    # names the DECLARED type, which is the whole of what the row adds: the
    # integer row used to answer here, and it is about a value the declaration
    # says is a type.
    ("a_dtype_annotated_field_is_not_an_integer",
     "struct S:\n"
     "    var d: DType = 5\n"
     "\n"
     "    def size(self) -> Int:\n"
     "        printf(\"len=%d\", len(self.d))\n"
     "        return 0\n"
     "\n"
     "def main(n):\n"
     "    var s = S()\n"
     "    s.size()\n"
     "    return 0\n",
     "is not a string and not a container, so there is no length of it"),
    # …and the two shapes the gate exists for. A dict subscript whose element
    # word no store wrote is a count read from address 0, so a key the literal
    # does not contain, and a key this path cannot COMPARE with the literal's,
    # both stay refused. Measured in the field spelling of this as a build that
    # ran and died with SIGSEGV — `struct_field_kind`'s docstring has it.
    ("a_dict_subscript_of_a_key_the_literal_lacks_is_refused",
     "def main(n):\n"
     "    var d = {\"a\": [1, 2]}\n"
     "    print(\"n:\", len(d[\"b\"]))\n"
     "    return 0\n",
     "the source does not say what this operand holds"),
    ("a_dict_subscript_of_a_name_key_is_refused",
     "def main(n):\n"
     "    var d = {\"a\": [1, 2]}\n"
     "    var k = \"a\"\n"
     "    print(\"n:\", len(d[k]))\n"
     "    return 0\n",
     "the source does not say what this operand holds"),
    # The store reader's OWN gate, beside the two no-store rows above: two
    # stores of two kinds leave every key undecided, because a subscript
    # under a name key can name either word. Unanimity is over the stores
    # exactly as it is over the pairs under one literal key, so the refusal
    # is the print gate's unclassified sentence, not a guessed conversion.
    ("a_dict_whose_stores_disagree_is_still_refused",
     "def main(n):\n"
     "    var d = {}\n"
     "    d[\"a\"] = 1\n"
     "    d[\"b\"] = \"text\"\n"
     "    var k = \"a\"\n"
     "    print(d[k])\n"
     "    return 0\n",
     "cannot tell whether SubscriptExpr is a string or a number"),
    # THE SAME GATE reached through a FIELD rather than a local, and the shape
    # three sweep files were refused for: `len(self.sections["text"])` where
    # `self.sections` is a DECLARED FIELD of a declared container type.
    #
    # The per-key reader answers a dict LITERAL, because a literal's pairs are
    # the evidence that a word was written; a field's slot has no such writer on
    # this path. `S()` does not run `__init__` (premise B2), so a fresh
    # instance's slot holds the class-level default, and a container-annotated
    # field with no default is a word of zeros — so `len` of that subscript is a
    # count read from address 0, which is a SIGSEGV rather than a wrong number.
    #
    # **It stays refused, and this row is what says so.** The capability the
    # local spelling earned is a per-key answer where the write is EVIDENCED, and
    # widening it to the field spelling would extend a plausible-wrong-number
    # into a plausible-wrong-number-that-is-also-a-null-dereference. The hook
    # that would answer it soundly is the field's own default initializer, which
    # no file in the corpus spells — and what is missing underneath is a dict
    # FIELD with a value at all, which is the module-state question
    # (`FORMAL_module_state_no_storage.md (deleted)`), not this one.
    #
    # The needle is the unclassified-operand sentence because that is what the
    # build produces: the slot has no kind to classify the subscript with, so the
    # question never becomes a length question. `frame_slot_value_refusal`'s
    # rows are `len_refusal`'s and are asked once a kind EXISTS; there is none
    # here, so asking them would be a different program.
    ("a_dict_subscript_of_a_declared_field_is_still_refused",
     "struct Sections:\n"
     "    var sections: Dict[String, List[Int]]\n"
     "\n"
     "    def total(self) -> Int:\n"
     "        return len(self.sections[\"text\"])\n"
     "\n"
     "def main(n):\n"
     "    var s = Sections()\n"
     '    printf("t=%d", s.total())\n'
     "    return 0\n",
     "the source does not say what this operand holds"),
    ("one_name_two_candidate_structs_is_refused",
     "class A:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, p, q):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "\n"
     "class B:\n"
     "    x: int\n"
     "    y: int\n"
     "    z: int\n"
     "    def __init__(self, p, q, r):\n"
     "        self.x = p\n"
     "        self.y = q\n"
     "        self.z = r\n"
     "    def __eq__(self, other):\n"
     "        return True\n"
     "\n"
     "def main(n):\n"
     "    var v = A(1, 2)\n"
     "    if n:\n"
     "        v = B(1, 2, 3)\n"
     "    printf(\"r=%d\", 1 if v == v else 0)\n"
     "    return 0\n",
     # The PATH-SENSITIVITY clause, and it is this row's needle rather than the
     # shared opening one because the two rows here share that opening and the
     # SPLIT is what this pair exists to pin.
     "no path sensitivity to say which one is live at"),
    # A NAME THAT STOPS BEING A FRAME.  The holder set is additive — nothing
    # ever removes a name from it — so `r = 5` after `r = R()` leaves every
    # `r.<field>` lowered as a load at `[5 + 8·slot]`.  Measured on both
    # architectures from a green build: SIGSEGV, exit 139, where the source says
    # 5.  Refused, by name, with the binding that disagrees in the message.
    #
    # The CONDITIONAL form is in the same case on purpose: `if n: r = 5` is the
    # same finding, because the analysis has no path sensitivity and the whole
    # refusal family rests on that rather than on it.
    ("holder_rebound_from_a_word_is_refused",
     "class R:\n"
     "    def __init__(self):\n"
     "        self.a = 0\n"
     "        self.b = 0\n"
     "def main(n):\n"
     "    var r = R()\n"
     "    r.a = 7\n"
     "    r = 5\n"
     "    printf(\"a=%d\", r.a)\n"
     "    return 0\n",
     "r is assigned 5 in main()"),
    ("holder_rebound_under_a_condition_is_refused",
     "class R:\n"
     "    def __init__(self):\n"
     "        self.a = 0\n"
     "        self.b = 0\n"
     "def main(n):\n"
     "    var r = R()\n"
     "    r.a = 7\n"
     "    if n:\n"
     "        r = 5\n"
     "    printf(\"a=%d\", r.a)\n"
     "    return 0\n",
     "r is assigned 5 in main()"),
    # A NAME THAT IS BOTH A LOCAL FRAMED STRUCT AND A TYPE CONVERSION.  The
    # emitters intercept `String()` as a string CONVERSION before
    # `_emit_struct_constructor` is reached, so the value is the address of an
    # interned `char *`, while the build pass's constructor-binding recognition
    # saw a call to a name in `framed_struct_names` and made the local a
    # three-slot frame HOLDER — and the field store landed in read-only `__TEXT`.
    # Measured before the fix on both architectures: SIGBUS, exit 138, from a
    # green build, on the stdlib's own three-field `String` verbatim.  With
    # the frame-reading exception only applied to zero-argument String() used
    # as a receiver, a one-argument conversion must remain a TEXT conversion.
        ("a_one_argument_string_conversion_written_through_is_refused",
     "struct String:\n"
     "    var _ptr_or_data: Pointer[UInt8]\n"
     "    var _len_or_data: Int\n"
     "    var _capacity_or_data: Int\n"
     "    def size(self) -> Int:\n"
     "        return self._len_or_data\n"
     "def main(n: Int) -> Int:\n"
     "    var a = String(\"x\")\n"
     "    a._len_or_data = 5\n"
     "    return a.size()\n",
     "a = String(...) binds a to a value this path holds as TEXT"),
    # A LOCAL READ BEFORE IT HAS BEEN ASSIGNED, where the name is also a
    # module-level binding.  The right-hand `G` does NOT resolve in module
    # scope: a name assigned anywhere in a function body is local to that body
    # from its first line, so CPython raises UnboundLocalError and the program
    # has no number.  What this path did was read the local's register, which
    # holds whatever the allocator left there — 11 on x86-64 and 78152773 on
    # arm64 from identical source.  The refusal is also where the filing's
    # proposed fix is corrected: making the gate order-dependent would answer 6,
    # which is a number CPython never produces.
    ("a_local_read_before_its_first_assignment_is_refused",
     "G = 5\n"
     "\n"
     "def bump():\n"
     "    G = G + 1\n"
     "    return G\n"
     "\n"
     "def main(n):\n"
     "    printf(\"local=%d global=%d\", bump(), G)\n"
     "    return 0\n",
     "G is read in bump() at `G + 1`"),
    # A `global G; G = G + 1` was HERE, next to the read-before-assign case
    # above, with the needle "G is declared `global` in bump() and assigned
    # there". It moved to `MODULE_GLOBAL_CASES` — same program, now pinned for
    # what it computes rather than for a refusal that stopped being the right
    # answer when `formal-module-globals` gave the name a real `__DATA` slot.
    # That comment, and the measurement behind the move, are on the case.
    # AN ELEMENT OF AN INTEGER.  Every container lowering reads the blob's count
    # from offset 0 of its base and then reads or writes at `base + 8 + 8k`, so
    # for `a = 5` the element address is 13 and the image faults: measured on
    # both architectures from a GREEN build, SIGSEGV, exit 139.  This is here
    # and not only in `test_formal_run.py` because `run_refusal` builds BOTH
    # architectures and requires the identical message from each, and for this
    # refusal "identical on both" is the whole assertion — the defect is SHARED
    # by the two backends, so a two-architecture comparison cannot see it.
    ("an_element_of_an_integer_is_refused",
     "def main(n):\n"
     "    var a = 5\n"
     "    a[0] = 1\n"
     "    printf(\"a=%d\", a)\n"
     "    return 0\n",
     "asks for a container element"),
    # …and the same fault with the base written as a SUBSCRIPT, which is the one
    # base shape the scalar evidence did not ask about: `v = [1]` gives `v[0]`
    # the kind `int` (from the literal's element kind), and the element address
    # is then that word plus 8.  Measured on both architectures from a GREEN
    # build: SIGSEGV, exit 139, nothing on stderr.  The needle is the named-base
    # sentence's own clause, so this cannot pass by refusing something else; the
    # append-corrected row beside it in `CASES` is what stops the fix from being
    # an arm that reads the literal's kind without asking whether the list grew.
    ("an_element_of_a_subscript_of_a_list_of_integers_is_refused",
     "def main(n):\n"
     "    var v = [1]\n"
     "    var s = v[0][0]\n"
     "    printf(\"%d\", s)\n"
     "    return 0\n",
     "asks for a container element"),
    # `%s` OF AN INTEGER, and the same argument for putting it here: the
    # defect is SHARED by the two backends, so only a refusal that is required
    # to read identically from each can see it.  `%s` is the one printf
    # conversion that dereferences its argument — every other one renders the
    # word — so `a = 5; printf("[%s]", a)` walked bytes at address 5 looking
    # for a NUL.  Measured on both architectures from a GREEN build: nothing
    # printed, SIGSEGV, exit 139.  The evidence is the same
    # `ValueKinds.own_shape_kind` the container-element refusal above asks,
    # which is why one predicate answers both.
    ("a_percent_s_of_an_integer_is_refused",
     "def main(n):\n"
     "    var a = 5\n"
     "    printf(\"[%s]\", a)\n"
     "    return 0\n",
     "conversion in printf's format string reads"),
    # `%s` OF A ONE-FIELD STRUCT, the same fault through the one shape that has
    # no frame for a frame check to refuse. `P(7)` binds a word that IS `P`'s
    # only field, so `%s` walked bytes at address 7: SIGSEGV, exit 139, on both
    # architectures from a green build. The needle is the DECLARATION the
    # refusal quotes rather than the generic clause, because the evidence here
    # is a declaration and not a statement — `model.one_word_value_text_evidence`
    # — and a needle the two evidences share would let one of them regress into
    # the other's message.
    ("a_percent_s_of_a_one_field_struct_is_refused",
     "struct One:\n"
     "    var x: Int\n"
     "\n"
     "def main(n):\n"
     "    var c = One(7)\n"
     "    printf(\"[%s]\", c)\n"
     "    return 0\n",
     "struct of ONE field has no frame at all"),
    # ORDERING A FRAME ADDRESS, and the reason a wrong BRANCH belongs in the
    # oracle's file rather than only in the suite:  `x < y` on two multi-field
    # structs reached the flag-setting compare of two ADDRESSES, so which way it
    # went was decided by where the allocator put them.  Measured on both
    # architectures for two objects holding EQUAL field values: `lt=1 gt=0
    # le=1 ge=0`.  Both backends agreed, so a two-architecture comparison
    # cannot see it and only a CPython oracle can — CPython raises
    # `TypeError: '<' not supported between instances`, which is the answer
    # this path now gives as a build error.
    ("ordering_a_frame_address_is_refused",
     "class Pair:\n"
     "    x: int\n"
     "    y: int\n"
     "    def __init__(self, a, b):\n"
     "        self.x = a\n"
     "        self.y = b\n"
     "    def __eq__(self, other):\n"
     "        return self.x == other.x and self.y == other.y\n"
     "\n"
     "def main(n):\n"
     "    var p = Pair(1, 2)\n"
     "    var q = Pair(1, 2)\n"
     "    printf(\"lt=%d\", 1 if p < q else 0)\n"
     "    return 0\n",
     "orders the ADDRESS of a Pair FRAME"),
    # A DICT WHOSE VALUES DISAGREE, and the case is here rather than only in
    # the passing ones because it is the SAFETY PROPERTY of the element kind
    # they carry: `{"a": 10, "b": "text"}` states two kinds, and a kind table
    # that picked either one would print an interned address as a number or a
    # number as text — the failure mode the whole element-kind work is arranged
    # to prevent.  `run_refusal` is the instrument for the rows below, because a
    # defect in that table would be SHARED by the two backends (they read one
    # table) and so cannot be seen by requiring them to agree.
    # ── the four gates on a field kind read off a construction ──
    #
    # Each of these is a case where claiming a kind from `p = S(args)` would be
    # a claim the source does not support, and each is a REFUSAL rather than a
    # number because the wrong answer is a fault: `run_refusal` builds BOTH
    # architectures and requires the identical message from each, and that is
    # the only instrument that can see a defect both backends share.
    #
    # The one that is not theoretical is the first.  The construction says what
    # went into the slot WHEN THE OBJECT WAS BUILT, and a statement after it in
    # the same function puts something else there; measured on both
    # architectures from a GREEN build, with the classification claiming a
    # string and the store making it the integer 5:
    #
    #     p = P("hi", 7)
    #     p.s = 5
    #     print("s:", p.s)        ->  SIGSEGV, exit 139
    #
    # which is the same fault `a_percent_s_of_an_integer_is_refused` exists to
    # keep out, reached through a field rather than through a name.
    ("a_field_written_after_its_construction_is_refused",
     "class P:\n"
     "    def __init__(self, s, n):\n"
     "        self.s = s\n"
     "        self.n = n\n"
     "\n"
     "def main(n):\n"
     "    var p = P(\"hi\", 7)\n"
     "    p.s = 5\n"
     "    print(\"s:\", p.s)\n"
     "    return 0\n",
     "cannot tell whether MemberExpr"),
    # The argument is one of this function's own unannotated PARAMETERS: a word
    # arriving from a caller, which this model calls an integer everywhere else
    # but which says nothing about what `p.s` holds, and the two hops from the
    # caller to a struct field are exactly where a "a word is an integer"
    # default becomes a wrong number rather than a harmless one.
    ("a_field_built_from_an_unannotated_parameter_is_refused",
     "class P:\n"
     "    def __init__(self, s, n):\n"
     "        self.s = s\n"
     "        self.n = n\n"
     "\n"
     "def main(q):\n"
     "    var p = P(q, 7)\n"
     "    print(\"s:\", p.s)\n"
     "    return 0\n",
     "cannot tell whether MemberExpr"),
    # A METHOD writes the field, so the constructor's argument is a statement
    # about the past.  `ValueKinds` is flow-INsensitive by construction, so
    # without this gate `p.s` would answer the same everywhere in the function
    # including after the setter ran.
    ("a_field_written_by_another_method_is_refused",
     "class P:\n"
     "    def __init__(self, s, n):\n"
     "        self.s = s\n"
     "        self.n = n\n"
     "    def set_s(self, v):\n"
     "        self.s = v\n"
     "\n"
     "def main(n):\n"
     "    var p = P(\"hi\", 7)\n"
     "    p.set_s(\"bye\")\n"
     "    print(\"s:\", p.s)\n"
     "    return 0\n",
     "cannot tell whether MemberExpr"),
    # TWO constructions that disagree, on two arms of the same `if`.  Flow
    # insensitivity is what makes this the right question: one name, one slot,
    # two stated kinds, so the slot is undecided rather than whichever arm the
    # reader happened to look at first.
    ("a_field_whose_constructions_disagree_is_refused",
     "class P:\n"
     "    def __init__(self, s, n):\n"
     "        self.s = s\n"
     "        self.n = n\n"
     "\n"
     "def main(k):\n"
     "    if k:\n"
     "        var p = P(\"hi\", 7)\n"
     "    else:\n"
     "        var p = P(3, 7)\n"
     "    print(\"s:\", p.s)\n"
     "    return 0\n",
     "cannot tell whether MemberExpr"),
    # The CONSERVATIVE DIRECTION of the tuple-unpack fix, and the half that
    # would be a wrong answer rather than a refusal if it were left open.  A
    # tuple whose elements DISAGREE has no element kind, so `_kind_of_elements`
    # claims nothing, so `a` and `b` keep whatever the container said — which is
    # not one of the two kinds `print` chooses between, and the refusal is
    # right.  Unanimity is the whole rule the rest of the kind table is built
    # on (`dict_literal_key_value_kind`, `own_shape_kind`): a name two
    # statements bind two ways is a conflict and claims nothing, and a
    # container whose elements disagree is the same fact one level down.
    ("a_tuple_whose_elements_disagree_stays_refused",
     "def main(n):\n"
     "    var t = (1, \"ab\")\n"
     "    var a = 0\n"
     "    var b = 0\n"
     "    a, b = t\n"
     "    print(\"v:\", a)\n"
     "    return 0\n",
     "cannot tell whether IdentExpr"),
    # NOT HERE: `a_comprehension_target_over_a_string_keyed_dict_is_an_int` was
    # pinned in `REFUSALS` with the message "an integer has no length", and it is
    # an ORACLE row in `CASES` now
    # (`comprehension_over_a_string_keyed_dict_binds_a_string_target`).  The
    # refusal was never right about the source — the keys are strings and the
    # `for`-in walk over the same literal already said so — and a `REFUSALS` row
    # asserting a false message is a row that would have held the defect in
    # place, so it is deleted rather than reworded.
    # A NUMBER conversion of a value known to be `None`: `%s` renders the four
    # characters (the ORACLE rows above), and every other conversion asks for a
    # number CPython does not have — `"%d" % None` raises TypeError. This path
    # has no exception to raise, so it refuses rather than printing the word the
    # callee never wrote.
    ("a_number_conversion_of_a_return_less_call_is_refused",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def main(n):\n"
     "    printf(\"%d\", g(1, 2))\n"
     "    return 0\n",
     "CPython's own `\"%d\" % None` raises TypeError"),
    # A `del` of a tuple/range element or slice is a TypeError in CPython:
    # the base is immutable and there is no count to shift.  The typed path
    # used to lower it as a list deletion anyway, corrupting the tuple/range
    # blob (a tuple's count came down and its read faulted; a range's
    # start/stop/step words were overwritten and read back as a list).  The
    # shape check names the base so both backends refuse it the same way.
    ("del_of_a_tuple_element_is_refused",
     "def main(n):\n"
     "    xs = (1, 2)\n"
     "    del xs[0]\n"
     "    print(xs)\n"
     "    return 0\n",
     "the base is a TUPLE"),
    ("del_of_a_tuple_slice_is_refused",
     "def main(n):\n"
     "    xs = (1, 2)\n"
     "    del xs[0:1]\n"
     "    print(xs)\n"
     "    return 0\n",
     "the base is a TUPLE"),
    ("del_of_a_range_element_is_refused",
     "def main(n):\n"
     "    xs = range(3)\n"
     "    del xs[0]\n"
     "    print(xs)\n"
     "    return 0\n",
     "the base is a RANGE"),
    ("del_of_a_range_slice_is_refused",
     "def main(n):\n"
     "    xs = range(3)\n"
     "    del xs[0:1]\n"
     "    print(xs)\n"
     "    return 0\n",
     "the base is a RANGE"),


]

# ── the builtin allow-list, one differential case per name ──
#
# `tools/formal_proof_breadth.py`'s `BUILTIN_NAMES` is "the names a synthesised
# `main` is allowed to have in reach", and for a long time nothing checked that
# claim against the backend — the allow-list was an assertion, and three names in
# it were not true:
#
#   `abs`, `pow`, `round`   the C library DEFINES all three, so a call to one
#                           bound libSystem's function and answered a different
#                           value.  `pow(10, 2)` answered 0, `round(7)` answered
#                           7 on arm64 and 0 on x86-64, `abs(2**40+5)` answered
#                           5 on both — where CPython answers 100, 7 and
#                           1099511627781.  Now refused by name, identically on
#                           both architectures (`model.FOREIGN_ABI_BUILTINS`).
#   `str`                   an IDENTITY type constructor applied to every
#                           operand, so `str(n)` handed an INTEGER to everything
#                           downstream: `len(str(n))` built, ran and died of
#                           SIGSEGV (exit -11) on both, inside `strlen` walking
#                           the bytes at address 10.  Now refused when the
#                           operand is not text (`model.string_conversion_refusal`).
#
# **These are ORACLE cases and REFUSAL cases rather than pinned expectations**,
# for the reason this file exists: the same text runs under CPython, so a
# program that used to be wrong here and right there cannot be pinned to a
# wrong value.  The refusal half is pinned by name — a refusal that stops naming
# the builtin, or that starts applying to `str` of a STRING, is a regression in
# either direction, and the direction that matters is the second one, so
# `a_string_conversion_of_text_still_compiles` is here as an ORACLE row and not
# as an afterthought.
BUILTIN_REFUSALS = [
    ("a_pow_call_is_refused_rather_than_bound_to_libm",
     "def main(n):\n"
     "    print(\"v:\", pow(n, 2))\n"
     "    return 0\n",
     "double pow(double, double)"),
    ("a_round_call_is_refused_rather_than_bound_to_libm",
     "def main(n):\n"
     "    print(\"v:\", round(n))\n"
     "    return 0\n",
     "double round(double)"),
    # `abs` is the one whose absence was silent on BOTH architectures and for
    # every input, because libSystem's is `int abs(int)`: the image was right
    # for |n| < 2**31 and wrong above it, which is the shape a corpus of small
    # integers never sees.  The needle is the 32-BIT argument, because that is
    # the fact rather than the name.
    ("an_abs_call_is_refused_rather_than_bound_to_a_32_bit_c_abs",
     "def main(n):\n"
     "    print(\"v:\", abs(n))\n"
     "    return 0\n",
     "int abs(int)"),
    ("a_string_conversion_of_an_integer_is_refused",
     "def main(n):\n"
     "    print(\"v:\", len(str(n)))\n"
     "    return 0\n",
     "str(n) is refused on this path"),
    # `sorted` and `zip` are refused by the pre-pass sentence, by name. The
    # sorted row pins the deletion of the qsort rewrite in
    # `rewrite_interpolated_literals_to_printf`: that pass hid the call from
    # this pre-pass and emitted a call to a symbol nothing provides, so the
    # refusal arrived as a link-audit sentence (or as `len()` of an `int`)
    # rather than naming `sorted`. `zip` is the same shape as `enumerate` /
    # `reversed`, already in the table; it was simply missing from it.
    ("a_sorted_call_is_refused_by_name",
     "def main(n):\n"
     "    print(\"v:\", len(sorted([3, 1, 2])))\n"
     "    return 0\n",
     "`sorted(...)` is not lowered on this path"),
    ("a_zip_call_is_refused_by_name",
     "def main(n):\n"
     "    print(\"v:\", len(zip([1, 2], [3, 4])))\n"
     "    return 0\n",
     "`zip(...)` is not lowered on this path"),
]

# The direction that must NOT move: `str` of something that IS text is the
# identity and compiles, and `len` of the result is `strlen` over a literal.
# CPython agrees, so this is an oracle case and the two engines must print the
# same bytes.
BUILTIN_CASES = [
    ("a_string_conversion_of_text_still_compiles",
     "def main(n):\n"
     "    var s = \"abcd\"\n"
     "    print(\"v:\", len(str(s)))\n"
     "    return 0\n",
     "v: 4\n"),
]

# ── `max` / `min`: the two builtins whose ordinary call is a SELECT ───────────
#
# `formal/model.py::NOT_LOWERED_BUILTINS` measured both of these on 2026-10-04 and
# wrote down what lowering each takes — "a compare and a select; both emitters
# already have the select" — and `formal/build.py::_lower_builtin_extremum` is
# that sentence cashed, so these rows are the MEASUREMENT of it: every one is an
# oracle case (the same text runs under CPython and `run_case` requires the same
# bytes from both images), which is the only kind of row that can catch an
# image answering a different number — the failure `formal_sweep_causes.py`'s own
# docstring calls worse than a refusal.
#
# **THE COMPARISON IS ON THE SECOND OPERAND and these rows are what pin it.**
# CPython's `max(a, b)` keeps the first as the largest and replaces it only when
# `b > a`, so the left fold is `b > a ? b : a` and NOT `a < b ? b : a`. The two
# agree on every total order over integers, so a tie and an ordinary comparison
# cannot tell them apart — only a NaN can, because IEEE `>` is false against one
# and this path holds a double's bit pattern in an integer word. The tie row is
# here anyway, because "returns the FIRST on a tie" is a real property of the
# answer and a rewrite that returned the second would agree with CPython on
# `max(5, 5)` and nowhere else worth looking.
BUILTIN_EXTREMUM_CASES = [
    ("max_of_a_name_and_a_literal_is_a_compare_and_a_select",
     "def main(n):\n"
     "    var a = 3\n"
     "    print(\"v:\", max(a - 1, 0))\n"
     "    return 0\n",
     "v: 2\n"),
    ("min_of_a_name_and_a_literal_is_a_compare_and_a_select",
     "def main(n):\n"
     "    var b = 9\n"
     "    print(\"v:\", min(b, 100), min(100, b))\n"
     "    return 0\n",
     "v: 9 9\n"),
    ("a_three_argument_extremum_is_the_same_select_folded",
     "def main(n):\n"
     "    var a = 3\n"
     "    var b = 9\n"
     "    print(\"v:\", max(a, b, 5), min(4, b, a))\n"
     "    return 0\n",
     "v: 9 3\n"),
    ("an_extremum_over_negatives_and_a_tie",
     "def main(n):\n"
     "    var a = 3\n"
     "    print(\"v:\", max(5, 5), min(0 - 9, 3), max(0 - 9, 3))\n"
     "    return 0\n",
     "v: 5 -9 3\n"),
    ("an_extremum_of_arithmetic_over_names_and_a_literal",
     "def main(n):\n"
     "    var a = 3\n"
     "    var b = 9\n"
     "    print(\"v:\", max(a - 1, b + 1, 0))\n"
     "    return 0\n",
     "v: 10\n"),
    # No literal among the operands. What says one of them is a number is the
    # name's own bindings, a declaration, or `len` — the last being
    # `std/base64/_b64encode.mojo`'s `min(width, input_len - index)`.
    ("an_extremum_of_two_names_bound_to_integers",
     "def main(n):\n"
     "    var a = 3\n"
     "    var b = 9\n"
     "    b += 1\n"
     "    print(\"v:\", max(a, b), min(a, b), max(a - 1, b + 1))\n"
     "    return 0\n",
     "v: 10 3 11\n"),
    ("an_extremum_over_a_length_and_an_unestablished_name",
     "def chunk(xs, width, at):\n"
     "    var total = len(xs)\n"
     "    return min(width, total - at)\n"
     "def main(n):\n"
     "    var xs = [1, 2, 3, 4, 5]\n"
     "    print(\"v:\", chunk(xs, 4, 0), chunk(xs, 4, 3))\n"
     "    return 0\n",
     "v: 4 2\n"),
    ("an_extremum_of_declared_integers",
     "def low(a: Int, b: Int) -> Int:\n"
     "    return min(a, b)\n"
     "def main(n):\n"
     "    print(\"v:\", low(4, 0 - 2), low(0 - 7, 2))\n"
     "    return 0\n",
     "v: -2 -7\n"),
]

# The shapes the rewrite DECLINES, and each one's needle says which refusal
# answered it. Most are the table row's own sentence; one is the blob refusal,
# and it is here rather than only in `test_formal_run.py`'s operator group
# because it is the shape this guard exists for: with nothing in the source that
# says one operand is a number, the compare could be of two blobs' addresses,
# and that answers a different number on each architecture (measured, and the
# message quotes it).
BUILTIN_EXTREMUM_REFUSALS = [
    ("max_of_one_argument_is_refused_rather_than_folded_over_a_sequence",
     "def main(n):\n"
     "    var xs = [1, 5, 2]\n"
     "    print(\"v:\", max(xs))\n"
     "    return 0\n",
     "`max(...)` is not lowered on this path"),
    ("max_with_a_key_is_refused_rather_than_calling_through_a_value",
     "def main(n):\n"
     "    var a = 3\n"
     "    var b = 9\n"
     "    print(\"v:\", max(a, b, key=lambda v: 0 - v))\n"
     "    return 0\n",
     "`max(...)` is not lowered on this path"),
    ("max_of_two_containers_is_refused_rather_than_comparing_two_addresses",
     "def main(n):\n"
     "    var a = [9]\n"
     "    var b = [1]\n"
     "    print(\"v:\", len(max(a, b)))\n"
     "    return 0\n",
     "`max(...)` is not lowered on this path"),
    ("max_of_two_undeclared_parameters_is_refused",
     "def top(a, b):\n"
     "    return max(a, b)\n"
     "def main(n):\n"
     "    print(\"v:\", top(3, 9))\n"
     "    return 0\n",
     "`max(...)` is not lowered on this path"),
    ("max_of_a_name_rebound_to_a_container_is_refused",
     "def main(n):\n"
     "    var a = 3\n"
     "    a = [9]\n"
     "    var b = [1]\n"
     "    print(\"v:\", len(max(a, b)))\n"
     "    return 0\n",
     "`max(...)` is not lowered on this path"),
    ("max_of_a_repeated_list_is_refused",
     "def main(n):\n"
     "    var b = [1]\n"
     "    print(\"v:\", len(max(2 * b, b)))\n"
     "    return 0\n",
     "`max(...)` is not lowered on this path"),
    ("an_extremum_of_a_container_and_a_literal_is_refused_by_the_blob_table",
     "def main(n):\n"
     "    var a = [1, 2]\n"
     "    print(\"v:\", len(max(a, 0)))\n"
     "    return 0\n",
     "'>' is refused when the right operand is a list"),
]


# ── `x.cast[.uint64]()` over one scalar is the conversion `UInt64(x)` ─────────
#
# `Scalar[D]` is `SIMD[D, 1]`, so std converts integers with a method:
# `data[i].cast[.uint64]()` in `std/hashlib/_fnv1a.mojo`. The bracketed-callee
# scan read the bracket as a template of a module and refused `...` as the
# module's name. Fixed answers rather than CPython's: an `int` has no `cast`.
SCALAR_CAST_CASES = [
    ("a_cast_of_an_element_is_a_conversion",
     "struct H:\n"
     "    var _value: UInt64\n"
     "    def __init__(out self):\n"
     "        self._value = 7\n"
     "    def update(mut self, data: List[Int]):\n"
     "        for i in range(len(data)):\n"
     "            self._value ^= data[i].cast[.uint64]()\n"
     "            self._value *= 3\n"
     "\n"
     "def main():\n"
     "    var h = H()\n"
     "    var xs = [1, 2, 3]\n"
     "    h.update(xs)\n"
     "    print(h._value)\n",
     "153\n"),
    ("a_cast_truncates_and_extends_as_the_conversion_does",
     "struct Vec:\n"
     "    var a: Int8\n"
     "    def __init__(out self, a: Int8):\n"
     "        self.a = a\n"
     "    def wide(self) -> UInt64:\n"
     "        return self.a.cast[.uint64]()\n"
     "\n"
     "def f(v: UInt64) -> UInt8:\n"
     "    return v.cast[.uint8]()\n"
     "def g(v: Int) -> UInt8:\n"
     "    return v.cast[DType.uint8]()\n"
     "def h(v: UInt32, r: Int) -> UInt64:\n"
     "    var w = v >> 4\n"
     "    return (w ^ 3).cast[.uint64]()\n"
     "def k(v: Scalar[DType.int8]) -> Int32:\n"
     "    return v.cast[DType.int32]()\n"
     "def m(v: Int32) -> Float64:\n"
     "    return v.cast[.float64]()\n"
     "def main():\n"
     "    print(f(800))\n"
     "    print(g(801))\n"
     "    print(h(800, 1))\n"
     "    print(k(Int8(-5)))\n"
     "    print(m(3))\n"
     "    var x = Vec(Int8(-1))\n"
     "    print(x.wide())\n",
     "32\n33\n49\n-5\n3.0\n18446744073709551615\n"),
]
SCALAR_CAST_REFUSALS = [
    ("a_cast_of_a_wider_vector_is_not_one_conversion",
     "def f(v: SIMD[DType.uint8, 4]) -> UInt64:\n"
     "    return v.cast[.uint64]()\n"
     "def main():\n"
     "    print(1)\n",
     "v.cast[…](…) is a METHOD called with compile-time arguments on a value"),
    ("a_cast_of_an_expression_of_unknown_type_is_a_method_of_a_value",
     "def f(v, r: Int) -> UInt64:\n"
     "    return (v >> r).cast[.uint64]()\n"
     "def main():\n"
     "    print(1)\n",
     ".cast[…](…) is a METHOD called with compile-time arguments on a value"),
    ("a_cast_of_an_undeclared_name_is_refused",
     "def f(v):\n"
     "    return v.cast[.uint64]()\n"
     "def main():\n"
     "    print(f(3))\n",
     "declare it (`var x: UInt32 = …`)"),
]


def run_cpython(source, tmpdir, verbose):
    path = os.path.join(tmpdir, "oracle.py")
    with open(path, "w") as f:
        f.write(cpython_source(source))
    proc = run_captured([sys.executable, path])
    if verbose:
        print(f"      cpython: {proc.stdout!r} exit={proc.returncode}"
              + (f" stderr={proc.stderr.strip()[:200]}" if proc.stderr else ""))
    return proc.returncode, proc.stdout


def build_formal(src, out, backend):
    proc = subprocess.run(
        [sys.executable, FIRE, "build", "--formal", "--no-prove",
         f"--backend={backend}", "-o", out, src],
        capture_output=True, text=True, timeout=BUILD_TIMEOUT, cwd=HERE)
    return proc.returncode, (proc.stdout + proc.stderr)


def run_case(name, source, want_stdout, tmpdir, verbose):
    src = os.path.join(tmpdir, name + ".mojo")
    with open(src, "w") as f:
        f.write(source)
    want_exit, want_out = run_cpython(source, tmpdir, verbose)
    if want_out != want_stdout:
        return False, (f"the case's own expectation ({want_stdout!r}) is not "
                       f"what CPython prints ({want_out!r}); the expectation is "
                       f"the wrong half, not the image")
    for backend in ("arm64", "x86_64"):
        exe = os.path.join(tmpdir, f"{name}.{backend}")
        rc, text = build_formal(src, exe, backend)
        if rc != 0:
            return False, f"--backend={backend} refused: {text.strip()[-300:]}"
        proc = run_captured([exe])
        if proc.stdout != want_out or proc.returncode != want_exit:
            return False, (
                f"--backend={backend} answered {proc.stdout!r} exit="
                f"{proc.returncode} where CPython answers {want_out!r} exit="
                f"{want_exit}"
                + (f" (stderr {proc.stderr.strip()[:160]})" if proc.stderr
                   else ""))
        if verbose:
            print(f"      {backend}: {proc.stdout!r} exit={proc.returncode}")
    return True, ""


def run_fixed_case(name, source, want_stdout, tmpdir, verbose):
    """Build and run both architectures, against a PINNED expectation.

    The only difference from `run_case` is that there is no oracle, and the only
    member of FIXED_CASES that needs one is there because the program uses a
    builtin this path defines and CPython does not.  Everything else — the
    comparison, the exit status, the refusal-is-a-failure rule — is identical,
    so a second code path would be a second thing to keep right."""
    src = os.path.join(tmpdir, name + ".mojo")
    with open(src, "w") as f:
        f.write(source)
    for backend in ("arm64", "x86_64"):
        exe = os.path.join(tmpdir, f"{name}.{backend}")
        rc, text = build_formal(src, exe, backend)
        if rc != 0:
            return False, f"--backend={backend} refused: {text.strip()[-300:]}"
        proc = run_captured([exe])
        if proc.stdout != want_stdout:
            return False, (f"--backend={backend} answered {proc.stdout!r} "
                           f"where this case pins {want_stdout!r}")
        if verbose:
            print(f"      {backend}: {proc.stdout!r}")
    return True, ""


def run_model_rule(name, source, fn_name, want, verbose):
    """Ask `model.function_returns_a_value` about one definition, no build.

    The reader is what both emitters' `_callee_returns_value` and the return-less
    census call, so a row here is a row about the DECISION rather than about an
    image — which is the only way several of these rules can be pinned at all.
    The function is looked up BY NAME rather than taken as the first definition,
    so a source may carry a helper above the one under test.

    **The resolver the emitters pass is built here too**, by the SAME
    `model.function_returns_a_value_resolver` they call, over the module's own
    definitions rather than over `self._functions`: the transitive half of the
    rule (`def h(): return g()` with a return-less `g`) is a fact about the
    DEFINITION SET, and a row that asked without it could not pin the rule the
    emitters actually run.
    """
    import formal.model as M
    from formal.build import parse_module
    stmts = parse_module(source, filename=name + ".mojo")
    fns = {getattr(st, "name", None): st for st in stmts
           if isinstance(st, F.FunctionDef)}
    fn = fns.get(fn_name)
    if fn is None:
        return False, f"no `def {fn_name}` in the case's own source"
    got = M.function_returns_a_value(fn, M.function_returns_a_value_resolver(fns))
    if got is not want:
        return False, (f"function_returns_a_value({fn_name}) answered {got} "
                       f"where the row says {want}")
    if verbose:
        print(f"      {fn_name}: returns a value = {got}")
    return True, ""


def run_returnless_chain(name, source, want, verbose):
    """Ask `model.returnless_function_names` about a whole source, no build.

    The transitive reader both emitters' `_callee_returns_value` now asks, and
    the cycle row it carries is one no image can show: a cycle BUILDS (the
    functions are read as returning a value), so the least-fixed-point direction
    is only observable as this set.
    """
    import formal.model as M
    from formal.build import parse_module
    stmts = parse_module(source, filename=name + ".mojo")
    fns = [st for st in stmts if isinstance(st, F.FunctionDef)]
    got = M.returnless_function_names(fns)
    if got != set(want):
        return False, (f"returnless_function_names answered {sorted(got)} "
                       f"where the row says {sorted(set(want))}")
    if verbose:
        print(f"      returnless: {sorted(got)}")
    return True, ""


def run_refusal(name, source, needle, tmpdir, verbose):
    src = os.path.join(tmpdir, name + ".mojo")
    with open(src, "w") as f:
        f.write(source)
    for backend in ("arm64", "x86_64"):
        exe = os.path.join(tmpdir, f"{name}.{backend}")
        rc, text = build_formal(src, exe, backend)
        if rc == 0:
            return False, (f"--backend={backend} BUILT a comparison whose "
                           f"answer depends on which of two structs the name "
                           f"holds at run time; the binary is the real answer "
                           f"here")
        if needle not in text:
            return False, (f"--backend={backend} refused, but not naming "
                           f"{needle!r}: {text.strip()[-300:]}")
    if verbose:
        print(f"      refused identically on both architectures, naming "
              f"{needle!r}")
    return True, ""


def run_layout(name, source, fn_name, want, verbose):
    """`__DATA`'s layout: the RESERVED words and a container's own, disjoint.

    A model question with no image and no Lean, and the cheap half of what the
    four `MODULE_GLOBAL_CASES` rows above measure the expensive half of: those
    build two architectures to notice that a module-global container's words and
    the `getrlimit` scratch are the same bytes, and this asks the layout
    directly.

    **The invariant is that nothing a program's own value needs is inside the
    area the backend reserves for itself** — the initializer flag, the stack
    floor, the cached `RLIMIT_STACK` and the 16-byte scratch `getrlimit` writes
    into. It was violated by a count spelled twice and disagreed with itself:
    the image reserved five words and the trailing area started after two, so
    every container global's words began on the floor. `getrlimit` then wrote 16
    bytes of a limit over the container's elements, once per process, and the
    measured result was an image that built, printed nothing and exited 1.

    So the rows are: the reserved area ends where the first container word
    begins, and the scratch's 16 bytes are inside the reserved area rather than
    past the end of the image.
    """
    import formal.model as M
    from formal.build import _prepare_functions, parse_module
    stmts = parse_module(source, filename=name + ".mojo")
    prepared = _prepare_functions(stmts, synthetic=True, source_path=name)
    functions, structs = prepared[0], prepared[1]
    structs_by_name = {st.name: st for st in structs}
    frame_slots = M.prepare_module_frame_slots(stmts, functions,
                                               structs_by_name)
    table = M.collect_global_slots(stmts, functions, frame_slots=frame_slots)
    base = 0x100000000
    image = M.build_data_image(table, base)
    reserved_end = (image.init_flag_offset
                    + M.GLOBAL_RESERVED_WORDS * M.GLOBAL_SLOT_BYTES)
    scratch_end = image.stack_scratch_offset + 16
    blob_slots = [s for s in table.values() if s.init[0] in ("blob", "frame")]
    if not blob_slots:
        return False, ("the case declares no container global, so the layout "
                       "question is not exercised")
    by_offset = {slot.index * M.GLOBAL_SLOT_BYTES: name
                 for name, slot in table.items()}
    offenders = [(by_offset.get(at, "slot@%d" % at), t)
                 for at, t in image.fixups if t < reserved_end]
    if offenders:
        return False, (
            "%d container slot(s) point inside the reserved area (which ends at "
            "%d): %s — `getrlimit` writes 16 bytes of limit over the words the "
            "first of those addresses"
            % (len(offenders), reserved_end, offenders[:4]))
    if scratch_end > len(image.blob):
        return False, ("the getrlimit scratch ends at %d and the image is %d "
                       "bytes, so the call writes past it"
                       % (scratch_end, len(image.blob)))
    if verbose:
        print("      reserved ends at %d, scratch ends at %d, image is %d bytes"
              % (reserved_end, scratch_end, len(image.blob)))
    return True, ""


RETURNLESS_CHAINS = [
    ("a_return_chain_is_closed_over_every_hop",
     "def h(a):\n"
     "    w = 1\n"
     "\n"
     "def f(a):\n"
     "    return h(a)\n"
     "\n"
     "def g(a):\n"
     "    return f(a)\n",
     set()),
    ("a_real_value_breaks_the_chain",
     "def h(a):\n"
     "    w = 1\n"
     "\n"
     "def f(a):\n"
     "    return 5\n"
     "\n"
     "def g(a):\n"
     "    return f(a)\n",
     set()),
    ("a_cycle_is_not_provably_return_less",
     "def f(a):\n"
     "    return g(a)\n"
     "\n"
     "def g(a):\n"
     "    return f(a)\n",
     set()),
    ("a_declared_return_type_keeps_a_name_out",
     "def h(a):\n"
     "    w = 1\n"
     "\n"
     "def f(a) -> Int:\n"
     "    return h(a)\n",
     set()),
]


# ── a return-less call's value, rendered as `None` ───────────────────────────
#
# Direction (b): a function that falls off its end (or whose every `return` is
# `None` or a call to one that answers `None`) is statically `None`, and the only
# honest rendering this path has for it is the four characters, written into the
# format string at build time. These are ORACLE rows — `expected` is asserted
# against CPython as well as against both images — so the row cannot be pinned to
# a value that was wrong in the first place. The three `print` spellings are the
# direct call, the same through a LOCAL binding, and the same through an
# intermediate `return g(…)`; the two `printf` rows are `%s`, the one conversion
# that renders text.
RETURNLESS_NONE_CASES = [
    ("a_printed_call_of_a_return_less_function_prints_none",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def main(n):\n"
     "    print(g(1, 2))\n"
     "    return 0\n",
     "None\n"),
    # …through a LOCAL, which is the shape a test on the operand alone cannot
    # see: the print's operand is a NAME and the evidence is the binding above
    # it (`ValueKinds.is_none_value` reading `_none_of`).
    ("a_printed_local_bound_to_a_return_less_call_prints_none",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def main(n):\n"
     "    v = g(1, 2)\n"
     "    print(v)\n"
     "    return 0\n",
     "None\n"),
    # …and one hop out: `h` has a `return` WITH an expression, so a reader that
    # stopped at `h`'s own body would call it a value; the expression is `g(…)`,
    # and `g` answers `None`, so `h` does too.
    ("a_printed_return_of_a_return_less_call_prints_none",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def h(a, b):\n"
     "    return g(a, b)\n"
     "\n"
     "def main(n):\n"
     "    print(h(1, 2))\n"
     "    return 0\n",
     "None\n"),
    # `printf`'s `%s` is the other position where the value becomes TEXT. The
    # oracle's `printf` shim is `fmt % a`, so CPython writes `[None]` for the
    # same source and the row is a comparison rather than a pin.
    ("a_printf_text_conversion_of_a_return_less_call_prints_none",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def main(n):\n"
     "    printf(\"[%s]\", g(1, 2))\n"
     "    return 0\n",
     "[None]"),
    ("a_printf_text_conversion_named_by_a_return_less_local_prints_none",
     "def g(a, b):\n"
     "    w = 1\n"
     "\n"
     "def main(n):\n"
     "    v = g(1, 2)\n"
     "    printf(\"[%s]\", v)\n"
     "    return 0\n",
     "[None]"),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("cases", nargs="*", help="subset of case names")
    args = ap.parse_args()

    if platform.machine() not in ("arm64", "aarch64"):
        print(f"SKIP: formal output is arm64-only, host is "
              f"{platform.machine()}")
        return 0

    everything = ([(c, False) for c in CASES]
                  + [(c, False) for c in RETURNLESS_NONE_CASES]
                  + [(c, False) for c in TUPLE_STORE_CASES]
                  + [(c, False) for c in HOLDER_ASSIGN_CASES]
                  + [(c, False) for c in MODULE_GLOBAL_CASES]
                  + [(c, False) for c in MODULE_BODY_STORE_CASES]
                  + [(c, False) for c in BUILTIN_CASES]
                  + [(c, False) for c in BUILTIN_EXTREMUM_CASES]
                  + [(c, True) for c in BUILTIN_EXTREMUM_REFUSALS]
                  + [(c, "fixed") for c in FIXED_CASES]
                  + [(c, "fixed") for c in SCALAR_CAST_CASES]
                  + [(c, True) for c in SCALAR_CAST_REFUSALS]
+ [(c, True) for c in REFUSALS]
                  + [(c, True) for c in BUILTIN_REFUSALS]
                  + [(c, "model") for c in MODEL_RULES]
                  + [(c, "chain") for c in RETURNLESS_CHAINS]
                  + [(c, "layout") for c in LAYOUT_CASES])
    selected = [c for c in everything if not args.cases or c[0][0] in args.cases]
    known = {c[0][0] for c in everything}
    if args.cases and len(selected) != len(args.cases):
        print(f"ERROR: unknown case(s): "
              f"{sorted(set(args.cases) - known)}", file=sys.stderr)
        return 2

    passed = failed = 0
    # The model-level rows first, and they are the only ones that need no image:
    # a reader that raises cannot be reached by a build, which is the whole point
    # of the first two rows.
    for name, thunk, want in UNIT_CHECKS:
        try:
            got = thunk()
        except Exception as e:
            got, want = f"{type(e).__name__}: {e}", "<no exception>"
        if got == want:
            passed += 1
            if args.verbose:
                print(f"  PASS  {name}")
        else:
            failed += 1
            print(f"  FAIL  {name}: got {got!r}, want {want!r}")
    with tempfile.TemporaryDirectory() as tmpdir:
        for entry, kind in selected:
            try:
                if kind == "model":
                    ok, detail = run_model_rule(entry[0], entry[1], entry[2],
                                                entry[3], args.verbose)
                elif kind == "chain":
                    ok, detail = run_returnless_chain(entry[0], entry[1],
                                                      entry[2], args.verbose)
                elif kind == "layout":
                    ok, detail = run_layout(entry[0], entry[1], entry[2],
                                            entry[3], args.verbose)
                elif kind == "fixed":
                    ok, detail = run_fixed_case(entry[0], entry[1], entry[2],
                                                tmpdir, args.verbose)
                elif kind:
                    ok, detail = run_refusal(entry[0], entry[1], entry[2],
                                             tmpdir, args.verbose)
                else:
                    ok, detail = run_case(entry[0], entry[1], entry[2], tmpdir,
                                          args.verbose)
            except (subprocess.TimeoutExpired, BudgetExceeded):
                ok, detail = False, "timed out"
            except Exception as e:  # unexpected: report, do not mask
                ok, detail = False, f"{type(e).__name__}: {e}"
                if args.verbose:
                    import traceback
                    traceback.print_exc()
            if ok:
                passed += 1
                print(f"  PASS  {entry[0]}")
            else:
                failed += 1
                print(f"  FAIL  {entry[0]}: {detail}")

    print(f"\nformal value model: PASS={passed} FAIL={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
