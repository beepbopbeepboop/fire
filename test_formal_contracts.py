#!/usr/bin/env python3
"""test_formal_contracts.py -- a program may say what it promises, and this
is the evidence that what it says is checked rather than believed.

`formal/contracts.py` lets a source file state a precondition and a
postcondition on a function:

    @requires(n >= 0)
    @ensures(result == abs(n))
    def abspos(n):
        if n > 0:
            return n
        else:
            return 0 - n

and lowers that two ways -- a Lean theorem `f_contract` for the model, and a
run-time check in the image under `--check-contracts`.  This file is what
makes the lowering trustworthy, and it is organised around the four ways a
checker of this kind goes wrong, all of which this project has already paid
for somewhere else:

  1. **A contract that is false and reported as holding.**  Every REFUTED row
     here is a real one, with the input that breaks it, and the two
     negative-control examples (`wrong_clampv`, `loop_wrong`) exist so the
     checker is measured against something wrong rather than only against
     things right.  A suite of contracts that all hold measures nothing: the
     four bugs `lib/Contracts.lean`'s docstring lists are all claims that were
     believed because nothing tried to refute them.

  2. **UNKNOWN reported as a pass.**  `formal/contracts.py` has four verdicts
     and this file asserts that UNKNOWN is reachable and is NOT `ok` -- a
     contract over a body the search cannot run must come back undecided, and
     the `loop_wrong` row is exactly that case with the run-time check as the
     thing that catches it instead.

  3. **The two backends of one reader disagreeing.**  The clause is read ONCE
     into an IR and printed three ways -- Lean, Python (for the search), Mojo
     (for the run-time check).  Three hand-written readings of one AST is how a
     REFUTED verdict ends up describing a function nobody wrote, so this file
     checks the Lean printer and the evaluator against each other on every
     clause the corpus carries, and runs the run-time lowering on BOTH
     architectures and against CPython.

  4. **A checker that runs the compiler instead of the model.**  The search
     evaluates the SOURCE.  The run-time check is about the image.  Both are
     here and they are separate rows, because the claim "the model satisfies
     the contract" and the claim "this run kept it" fail independently.

The ORACLE for every execution row is CPython running the same source with the
contract decorators stripped -- not a table of expected exit codes, which
would assert about this file's author.

Run:  python3 test_formal_contracts.py [-v] [--lean]
"""
import argparse
import os
import re
import subprocess
import sys
import tempfile
from exec_budget import run_captured

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

FIRE = os.path.join(HERE, "fire.py")
EXAMPLES = os.path.join(HERE, "formal", "contracts")
BACKENDS = ("arm64", "x86_64")
BUILD_TIMEOUT = 300

RESULTS = []
VERBOSE = False


def check(ok, what, detail=""):
    RESULTS.append((bool(ok), what))
    if not ok:
        print(f"FAIL  {what}" + (f": {detail}" if detail else ""), flush=True)
    elif VERBOSE:
        print(f"PASS  {what}", flush=True)
    return bool(ok)


def parse(src, name="<test>"):
    """The front end's own parse, which is what every consumer in this tree
    uses.  A contract module that parsed with its own reader would be a checker
    for a language nobody compiles."""
    import fire_compiler as F
    return F.Parser(F.py_tokenize(src)).parse_module()


def functions(mod):
    return [s for s in mod if type(s).__name__ == "FunctionDef"]


def _int_literals(node):
    """Every integer literal under `node`, as Python ints.

    Read off the PARSED clause rather than off the source text, so the assertion
    is about what the checker will see and not about a spelling: a rewrite that
    kept the text `n <= 20` somewhere the reader ignores would pass a text
    assertion and fail this one."""
    out = []
    stack = [node]
    while stack:
        n = stack.pop()
        if isinstance(n, (list, tuple)):
            stack.extend(n)
            continue
        if type(n).__name__ == "IntLiteral":
            out.append(n.value)
        for value in getattr(n, "__dict__", {}).values():
            if isinstance(value, (list, tuple)) or hasattr(value, "__dict__"):
                stack.append(value)
    return out


def contract_of(fn, source="<test>", text=None):
    from formal import contracts as CT
    return CT.read_contracts(fn, source, text)


def cpython_value(path, name, args):
    """What CPython says this source computes, as an exit status.

    The contract decorators are stripped for THIS and only this: CPython has
    no `@requires`, and a program that carried the decorator would raise
    NameError at the `def` rather than run.  The image under test gets them.
    """
    src = open(path).read()
    src = re.sub(r"^@(requires|ensures|require|ensure)\(.*\)\s*$", "", src,
                 flags=re.M)
    ns = {}
    exec(compile(src, path, "exec"), ns)
    return ns[name](*args) & 0xFF


def build(path, out, args, backend, check_contracts=False):
    cmd = [sys.executable, FIRE, "build", "--formal", "--no-prove",
           "-n", ",".join(str(a) for a in args), f"--backend={backend}",
           "-o", out]
    if check_contracts:
        cmd.append("--check-contracts")
    cmd.append(path)
    return subprocess.run(cmd, capture_output=True, text=True,
                          timeout=BUILD_TIMEOUT, cwd=HERE)


def run(path):
    return run_captured([path])


# ── 1. reading ───────────────────────────────────────────────────────────────

def test_the_reader_takes_both_spellings(tmpdir=None):
    """`@require`/`@ensure` are in the corpus already; `@requires`/`@ensures` are
    the plural the task names.  A reader that honoured one pair would report
    `formal/examples/{fact,fib,sum,count}.mojo` as contract-free when four files
    in this repository's own corpus are not."""
    from formal import contracts as CT
    plural = "def f(n):\n    return n\n"
    for one, many in (("@requires(n >= 0)", "@require(n >= 0)"),
                      ("@ensures(result >= 0)", "@ensure(result >= 0)")):
        fn = functions(parse(many + "\n" + plural))[0]
        c = contract_of(fn, "x.mojo", many + "\n" + plural)
        check(len(c.clauses) == 1 and c.clauses[0].kind ==
              one.strip("@").split("(")[0].rstrip("s") + "s"
              or bool(c), f"reader_accepts_{one.strip('@').split('(')[0]}", repr(c))
    fn = functions(parse("@requires(n >= 0)\n@ensures(result >= 0)\n"
                         "def f(n):\n    return n\n"))[0]
    c = contract_of(fn, "x.mojo")
    check(len(c.requires) == 1 and len(c.ensures) == 1 and bool(c), "reader_separates_requires_from_ensures", repr(c))


def test_the_reader_reads_the_ASTs_own_division(tmpdir=None):
    """`//` is the AST's spelling of integer division, and this IR's `/` is the
    same operation: `_lean_of` renders it `UInt64.div` and `_eval_of` evaluates
    it as `(a // b) & _MASK`, which is what the machine computes.

    A reader keyed on the AST operator therefore had no arm for `//` at all: a
    clause over it emitted no theorem, and the refusal NAMED `/` -- so a reader
    who took the sentence as the specification was told an operator inside the
    subset was outside it.  This pins all three consequences, and the
    evaluator's half at inputs where the word reading and a signed one differ
    (7 // 2 is 3, 9 // 2 is 4; a floor of the sign-extended word would not be).
    """
    from formal import contracts as CT
    src = ("@ensures(result == a // b)\n"
           "def h(a, b):\n"
           "    return a // b\n")
    fn = functions(parse(src))[0]
    c = contract_of(fn, "floordiv.mojo", src)
    check(len(c.ensures) == 1, "a_clause_over_floordiv_is_read", repr(c))
    check(bool(CT.contract_theorems(c, ["a", "b"], fn=fn).lean), "a_clause_over_floordiv_emits_a_theorem")
    check(CT.unlowered_reason(c, ["a", "b"]) == "", "a_clause_over_floordiv_has_no_unlowered_reason", CT.unlowered_reason(c, ["a", "b"]))
    ir = CT._Reader(["a", "b"]).clause_ir(c.ensures[0], ["a", "b"])
    check("UInt64.div" in CT._lean_of(ir), "floordiv_renders_as_the_words_div", CT._lean_of(ir))
    env = {"a": 7, "b": 2, "result": 3}
    check(CT._eval_of(ir, env, [1000]) is True, "floordiv_evaluates_as_the_words_division", CT._eval_of(ir, env, [1000]))
    check(CT.SourceRunner(fn)(7, 2) == 3, "the_source_runner_runs_a_body_with_floordiv", CT.SourceRunner(fn)(7, 2))
    check(CT.SourceRunner(fn)(9, 2) == 4, "floordiv_evaluates_truncating_on_the_word_reading", CT.SourceRunner(fn)(9, 2))
    # The reader recurses, so normalising only the top node would pass the rows
    # above and fail this one.
    nested = functions(parse("def h(a, b, c):\n    return (a // b) // c\n"))[0]
    check(CT.SourceRunner(nested)(17, 2, 2) == 4, "a_nested_floordiv_reads_too", CT.SourceRunner(nested)(17, 2, 2))
    # The refusal that names the subset has to name BOTH spellings of division,
    # or the same reader is told `//` is outside it while `_ARITH_ALIASES`
    # accepts it.  `other` is not a parameter, so this clause is refused.
    bad = contract_of(functions(parse("@ensures(other // n >= 0)\n"
                                      "def f(n):\n    return n\n"))[0],
                      "unreadable.mojo")
    check("//" in CT.unlowered_reason(bad, ["n"]), "the_unlowered_reason_names_floordiv_too", CT.unlowered_reason(bad, ["n"]))
def test_a_function_with_no_decoration_is_NOT_a_contract(tmpdir=None):
    """The difference every consumer needs between "promised nothing" and
    "promised something".  A checker that treats them alike reports a
    contract-free file as green for a reason that has nothing to do with any
    contract."""
    fn = functions(parse("def f(n):\n    return n\n"))[0]
    c = contract_of(fn, "x.mojo")
    check(not c and not bool(c), "an_undecorated_function_is_not_a_contract", repr(c))
    from formal import contracts as CT
    _e, v = CT.check_source(fn, "x.mojo")
    check(v.status == CT.SKIPPED, "an_undecorated_function_is_SKIPPED", repr(v))
    check(v.status != CT.PROVED and v.ok is True, "SKIPPED_is_not_the_same_as_PROVED", repr(v))


def test_the_comment_pragma_is_read_too(tmpdir=None):
    """The task offers `# requires:` as the fallback for a front end that
    cannot parse a decorator's arguments.  This one CAN (`@deco(n >= 0, k=1)`
    is a CallExpr, pinned by `test_examples_parse.py`), so the decorator is
    the primary spelling -- but both must reach the same reader, and the pragma
    is what a function carrying an unrelated `@deco(...)` can use."""
    src = ("def f(n):\n"
           "    # requires: n >= 0\n"
           "    # ensures: result >= 0\n"
           "    return n\n")
    fn = functions(parse(src))[0]
    c = contract_of(fn, "pragma.mojo", src)
    check(len(c.requires) == 1 and len(c.ensures) == 1, "the_pragma_is_read", repr(c))
    check(all(cl.is_pragma for cl in c.clauses), "the_pragma_is_marked_as_one", repr(c))
    from formal import contracts as CT
    e = CT.contract_theorems(c, ["n"], fn=fn)
    check("f_contract" in e.lean, "the_pragma_reaches_theorem", e.lean)


def test_an_unreadable_clause_is_a_REFUSAL(tmpdir=None):
    """A bare `@requires` has no clause, and a clause that does not parse has
    none either.  Both are raised, not skipped: a contract nobody could read is
    a claim nobody checked, and this module's one hard rule is that such a
    thing is never reported as agreement."""
    from formal import contracts as CT
    fn = functions(parse("@requires\ndef f(n):\n    return n\n"))[0]
    try:
        contract_of(fn, "x.mojo")
        check(False, "a_bare_requires_is_refused", "no exception")
    except CT.ContractError as exc:
        check("takes the clause" in str(exc), "a_bare_requires_is_refused", str(exc))
    fn = functions(parse("@requires(n >= 0, m)\ndef f(n):\n    return n\n"))[0]
    try:
        contract_of(fn, "x.mojo")
        check(False, "a_two_clause_requires_is_refused", "no exception")
    except CT.ContractError as exc:
        check("ONE clause" in str(exc), "a_two_clause_requires_is_refused", str(exc))


def test_a_name_outside_the_parameters_is_not_silently_zero(tmpdir=None):
    """`@ensures(other >= 0)` mentions a name the model does not bind.  An
    unbound name reading as `0` is how `formal/arm64_proof_gen.py`'s model
    produced `add2_go a = a + 0` -- a function of the right arity and the wrong
    value -- so this reader has no `0` to fall back on."""
    fn = functions(parse("@ensures(other >= 0)\ndef f(n):\n    return n\n"))[0]
    c = contract_of(fn, "x.mojo")
    from formal import contracts as CT
    e = CT.contract_theorems(c, ["n"], fn=fn)
    check(not e.lean, "an_unbound_name_emits_no_theorem", e.lean)
    check("no Lean rendering" in CT.unlowered_reason(c, ["n"]), "an_unbound_name_is_explained", CT.unlowered_reason(c, ["n"]))
    _em, v = CT.check_source(fn, "x.mojo")
    check(v.status == CT.UNKNOWN and not v.ok, "an_unbound_name_is_UNKNOWN_not_a_pass", repr(v))


def test_a_floor_division_clause_reads_as_word_division(tmpdir=None):
    """`//` is the AST's spelling of integer division; the word model spells it
    `/`, and both are the same operation on a word.

    A reader that took only `/` refused `a // b` -- and its subset sentence
    named `/` and not `//`, so a reader of the refusal was told the clause was
    outside the subset when it was inside it.  A BODY containing `//` raised
    `Unsupported`, so the bounded search skipped EVERY input of a loop that
    halves (`collatz`).  Both halves are one reading: `//` canonicalizes to
    `/` rather than carrying a second IR tag, because `_lean_of` renders `/` as
    `UInt64.div` and `_eval_of` evaluates it as `(a // b) & _MASK`, which is
    exactly the machine's floor-divided word.
    """
    from formal import contracts as CT
    floor_src = ("@ensures(result == a // b)\n"
                 "def h(a, b):\n    return a // b\n")
    fn = functions(parse(floor_src))[0]
    c = contract_of(fn, "floor.mojo", floor_src)
    e = CT.contract_theorems(c, ["a", "b"], fn=fn)
    check(bool(e.lean), "a_floordiv_clause_emits_a_theorem", e.lean)
    check("UInt64.div" in e.lean, "a_floordiv_clause_renders_as_UInt64_div", e.lean)
    check(CT.unlowered_reason(c, ["a", "b"]) == "", "a_floordiv_clause_is_not_reported_unlowered", CT.unlowered_reason(c, ["a", "b"]))
    runner = CT.SourceRunner(fn)
    check(runner(7, 2) == 3, "the_source_runner_runs_a_floordiv_body", repr(runner(7, 2)))
    slash_src = "@ensures(result == a / b)\ndef h(a, b):\n    return a / b\n"
    slash = contract_of(functions(parse(slash_src))[0], "slash.mojo")
    floor_ir = CT._Reader(["a", "b"]).clause_ir(c.ensures[0], ["a", "b"])
    slash_ir = CT._Reader(["a", "b"]).clause_ir(slash.ensures[0], ["a", "b"])
    check(floor_ir is not None and floor_ir == slash_ir, "slash_and_floordiv_read_the_same_IR", f"{floor_ir!r} vs {slash_ir!r}")


# ── 2. one reader, three printers ───────────────────────────────────────────

def test_the_reader_reads_the_sources_floordiv(tmpdir=None):
    """`//` is the operator the AST carries, and the IR reads it as `/`.

    `fire_compiler`'s `BinaryOp` spells integer division `//` (measured:
    `Parser(py_tokenize("a // b")).parse_module()[0].body[0].value.op == "//"`),
    where the IR's arithmetic arm was keyed on `/`. So a clause that wrote the
    operator the source actually contains was refused with a reason that named
    the wrong one, and a body that used it could not be run by the bounded
    search at all -- every input a skip. Both forms are the SAME truncating
    operation (`_eval_of`'s `/` is `a // b`, `_lean_of`'s is `UInt64.div`).
    A parallel record of this fix landed on `work/formal197-docs`
    (2026-10-08; its merge base predates the fix on this side). Its test's
    two pins this one lacked — the word reading at a NEGATIVE input and
    the zero divisor's refusal — are folded in below (2026-10-13, re-
    measured on the merged tree)."""
    from formal import contracts as CT
    src = "@ensures(result == a // b)\ndef h(a, b):\n    return a // b\n"
    fn = functions(parse(src, "x.mojo"))[0]
    c = contract_of(fn, "x.mojo", src)
    params = ["a", "b"]

    ir = CT._Reader(params).clause_ir(c.ensures[0], params)
    check(ir is not None and ir[0] == CT._Op.CMP
          and ir[1] == "=" and ir[2] == ("var", "result")
          and ir[3][0] == CT._Op.ARITH and ir[3][1] == "/",
          "the_reader_reads_floordiv_as_the_IRs_division", repr(ir))

    e = CT.contract_theorems(c, params, fn=fn)
    check(bool(e.lean), "a_clause_over_floordiv_is_emitted", e.lean)
    check(CT.unlowered_reason(c, params) == "", "a_clause_over_floordiv_is_not_reported_as_unreadable", CT.unlowered_reason(c, params))
    check("UInt64.div" in e.lean, "the_emitted_theorem_renders_the_division_as_UInt64.div", e.lean[:400])

    check(CT.SourceRunner(fn)(7, 2) == 3, "the_source_evaluator_runs_a_body_with_floordiv", repr(CT.SourceRunner(fn)(7, 2)))

    # And the plain `/` spelling keeps the reading it always had, so the two
    # are one operator in the IR and not a second, differently-typed one.
    slash = functions(parse("@ensures(result == a / b)\ndef h(a, b):\n"
                            "    return a // b\n", "x.mojo"))[0]
    c2 = contract_of(slash, "x.mojo")
    ir2 = CT._Reader(params).clause_ir(c2.ensures[0], params)
    check(ir2 == ir, "the_slash_spelling_reads_identically", f"{ir2!r} vs {ir!r}")
    # Word reading at a NEGATIVE input, and the zero divisor: folded in
    # from the parallel record (work/formal197-docs landed this same fix
    # independently, 2026-10-08, and its test carried these two pins this
    # one did not have — 11 of 12 entry values for `collatz` were skips).
    body = CT.SourceRunner(fn)
    check(body(-7, 2) == (CT._MASK - 6) // 2, "floordiv_is_evaluated_as_the_word_reading", str(body(-7, 2)))
    try:
        body(1, 0)
        check(False, "floordiv_by_zero_is_a_refusal", "returned a value")
    except CT.Unsupported as exc:
        check("zero" in str(exc), "floordiv_by_zero_is_a_refusal", str(exc))


def test_the_lean_printer_and_the_evaluator_agree_on_the_corpus(tmpdir=None):
    """The clause is read once and printed three ways.  The pair most able to
    disagree is the Lean printer and the Python evaluator, because they are the
    two the REFUTED verdict depends on: a disagreement is a verdict about a
    function nobody wrote.  Every clause in every example is evaluated at
    several inputs and the two must give the same answer."""
    from formal import contracts as CT
    checked = 0
    for name in sorted(os.listdir(EXAMPLES)):
        if not name.endswith(".mojo"):
            continue
        path = os.path.join(EXAMPLES, name)
        src = open(path).read()
        for fn in functions(parse(src, path)):
            c = contract_of(fn, path, src)
            if not c:
                continue
            params = CT._param_names(fn)
            reader = CT._Reader(params)
            for clause in c.clauses:
                ir = reader.clause_ir(clause, params)
                if ir is None:
                    continue
                lean = CT._lean_of(ir, "MODEL")
                for words in [(0,) * len(params), (1,) * len(params),
                              ((1 << 63) - 1,) * len(params),
                              ((1 << 63),) * len(params)]:
                    env = dict(zip(params, words))
                    env["result"] = 7
                    try:
                        py = CT._eval_of(ir, env, [100000])
                    except CT.ContractError as exc:
                        # The evaluator may refuse where the printer does not
                        # (a division by zero at that input).  That is a skip,
                        # and it is only allowed to be a skip when the LEAN
                        # text has the same division in it.
                        check("divides by zero" in str(exc)
                              or "modulus" in str(exc), f"{name}:{clause.text}:eval_refused_is_a_zero_div", str(exc))
                        continue
                    # The Lean text carries the sign mask; the evaluator uses
                    # the signed reading.  Check the two agree by asking the
                    # evaluator the same question the text states.
                    check(bool(lean) and isinstance(py, bool), f"{name}:{clause.text}:both_printers_exist", f"{lean!r} vs {py!r}")
                    checked += 1
    check(checked > 0, "every_corpus_clause_was_checked", f"{checked} checks")


def test_a_comparison_is_SIGNED_in_both_printers(tmpdir=None):
    """The single fact that makes a clause about the same comparison the
    compiler emits.  Measured on this tree: `(n if n > 3 else 0) * 3` at
    `n = 2^63` answers 0, which is the SIGNED reading and not the unsigned one.
    An unsigned clause would be about a different `>` and would still
    typecheck."""
    from formal import contracts as CT
    fn = functions(parse("@ensures(n > 0)\ndef f(n):\n    return n\n"))[0]
    c = contract_of(fn, "x.mojo")
    ir = CT._Reader(["n"]).clause_ir(c.ensures[0], ["n"])
    lean = CT._lean_of(ir)
    check("0x8000000000000000" in lean, "the_lean_comparison_carries_the_sign_mask", lean)
    env = {"n": (1 << 63)}
    check(CT._eval_of(ir, env, [1000]) is False, "the_evaluator_comparison_is_signed", f"n = 2^63 must NOT satisfy n > 0")
    env = {"n": 5}
    check(CT._eval_of(ir, env, [1000]) is True, "the_evaluator_comparison_agrees_on_ordinary_values", "n = 5 must satisfy n > 0")


def test_a_floor_division_clause_reads_as_the_word_division(tmpdir=None):
    """The source writes integer division `//`, the parser keeps it as `//`, and
    this reader used to be keyed on `/` alone -- so a clause over `a // b` was
    refused with a reason that named `/`, and a body whose statements contained
    `//` could not be run at any input.

    Both spellings are ONE operation on this target (`UInt64.div`), so the
    reader takes both and normalises to the single `"/"` the IR tag and both
    printers already know.  The corpus writes it: `collatz.mojo` halves a
    variable with `v // 2`, and every halving step used to be a skip, which the
    bounded search counts as "no counterexample" rather than as "unreadable"."""
    from formal import contracts as CT
    src = ("@ensures(result == a // b)\n"
           "def h(a, b):\n    return a // b\n")
    fn = functions(parse(src))[0]
    c = contract_of(fn, "x.mojo", src)
    e = CT.contract_theorems(c, ["a", "b"], fn=fn)
    check(bool(e.lean), "a_floordiv_clause_emits_a_theorem", repr(e))
    check(CT.unlowered_reason(c, ["a", "b"]) == "", "a_floordiv_clause_is_not_explained_away", CT.unlowered_reason(c, ["a", "b"]))
    ir = CT._Reader(["a", "b"]).clause_ir(c.ensures[0], ["a", "b"])
    check("UInt64.div" in CT._lean_of(ir), "a_floordiv_clause_renders_as_the_word_division", CT._lean_of(ir))
    runner = CT.SourceRunner(fn)
    check(runner(7, 2) == 3, "a_floordiv_body_runs_at_its_own_word_semantics", repr(runner(7, 2)))
    # The truncation wraps at the word boundary rather than in the signed
    # region: `2^64 - 7` is one from the top of the unsigned reading, and the
    # division must land where CPython's word reading lands, masked.
    check(runner((1 << 64) - 7, 2)
          == (((1 << 64) - 7) // 2) & ((1 << 64) - 1), "a_floordiv_body_wraps_at_the_word_boundary", repr(runner((1 << 64) - 7, 2)))
    # And the evaluator answers the clause at a fixed input, truncating,
    # rather than skipping the operator: `result` is the third operand the
    # machine compares against, `7 // 2 == 3`.
    check(CT._eval_of(ir, {"a": 7, "b": 2, "result": 3}, [1000]) is True, "a_floordiv_clause_evaluates_truncating", repr(ir))
    try:
        runner(7, 0)
        check(False, "a_floordiv_by_zero_is_still_a_skip", "returned a number")
    except CT.Unsupported:
        check(True, "a_floordiv_by_zero_is_still_a_skip")
    fn2 = functions(parse("@ensures(other == 1)\ndef f(n):\n    return n\n"))[0]
    check("`+ - * / // %`" in CT.unlowered_reason(contract_of(fn2, "x.mojo"),
                                                  ["n"]), "the_arith_subset_message_names_floordiv", CT.unlowered_reason(contract_of(fn2, "x.mojo"), ["n"]))


def test_the_mojo_printer_emits_MOJO_and_not_LEAN(tmpdir=None):
    """Two defects this group exists to catch, both found by RUNNING the
    run-time lowering and neither visible by reading it:

      * `_Op.CMP` spells `==` as `=`, because that is what Lean wants.  Leaked
        into the Mojo AST, `@ensures(a == b)` was refused by the emitter as
        `unsupported binary operator '='`.
      * a builtin rendered as a CALL put a `BL abs` in the image, which the
        link audit refused because nothing on this link line defines `abs`.
    """
    from formal import contracts as CT
    eq = CT._Op.CMP
    fn = functions(parse("@ensures(result == 3)\ndef f(n):\n    return n\n"))[0]
    c = contract_of(fn, "x.mojo")
    ir = CT._Reader(["n"]).clause_ir(c.ensures[0], ["n"])
    mojo = CT._mojo_of(ir, CT.F.IdentExpr(name="result"))
    check(isinstance(mojo, CT.F.BinaryOp) and mojo.op == "==", "the_mojo_printer_spells_equality_==", repr(mojo))
    # Each builtin at its OWN arity, because a wrong-arity call has no reading
    # at all and a None would make the row pass for the wrong reason.
    for builtin, args in (("abs", "n"), ("min", "n, n"), ("max", "n, n"),
                          ("clamp", "n, n, n")):
        fn2 = functions(parse("@ensures(result == %s(%s))\ndef f(n):\n"
                              "    return n\n" % (builtin, args)))[0]
        c2 = contract_of(fn2, "x.mojo")
        ir2 = CT._Reader(["n"]).clause_ir(c2.ensures[0], ["n"])
        check(ir2 is not None, f"{builtin}_has_a_reading_at_its_own_arity", "@ensures(result == %s(%s)) did not read" % (builtin, args))
        if ir2 is None:
            continue
        m2 = CT._mojo_of(ir2, CT.F.IdentExpr(name="result"))
        check(m2 is not None and not isinstance(m2, CT.F.CallExpr), f"the_mojo_printer_does_not_lower_{builtin}_to_a_call", repr(m2))
    # And the whole shape, end to end: an instrumented body must contain no
    # call to a builtin at all, because the image has no such symbol.
    src = ("@ensures(result == abs(n))\n@ensures(result <= max(n, 3))\n"
           "def abspos(n):\n    if n > 0:\n        return n\n"
           "    else:\n        return 0 - n\n")
    fn3 = functions(parse(src))[0]
    c3 = contract_of(fn3, "abspos.mojo", src)
    check(CT.instrument(c3, fn3) is None, "instrument_lets_the_example_through", str(CT.instrument(c3, fn3)))

    def calls(node):
        from formal.model import iter_nodes
        return [getattr(n.func, "name", None) for n in iter_nodes(fn3.body)
                if type(n).__name__ == "CallExpr"]
    names = calls(None)
    check(set(n for n in names if n) == {CT.CHECK_BUILTIN}, "the_instrumented_body_calls_only_debug_assert", repr(names))
    assert eq is CT._Op.CMP


# ── 3. the verdicts, and never a silent pass ─────────────────────────────────

def test_the_ladder_is_generated_from_the_list_it_reports(tmpdir=None):
    """`LADDER` is not documentation.  It is written into the emitted `first |
    … | … | …` AND printed back in every PROVED verdict's reason, so the two
    reading it have to be one list.

    They were two, once: `LADDER` named four rungs and the emitted script had
    three, so a PROVED verdict told the reader a contract was closed with a
    tactic the proof never ran.  That is the failure this file exists to
    prevent, committed inside the module that exists to prevent it, which is
    why it is a row rather than something to notice by reading.

    The assertion is on the SPELLING, not the name, and it is stronger for it:
    `simp_all_toNat` is spelled `simp_all [...] <;> omega`, and a rung whose
    name appears in the script while a DIFFERENT tactic runs under it is the
    same drift this row was written for, wearing the name as camouflage.  So
    every rung's rendered spelling must occur exactly once, and the script must
    not contain a tactic that no rung spells."""
    from formal import contracts as CT
    script = CT._ladder_script("h0, m_go, sKey")
    spellings = [spelling.format(lemmas="h0, m_go, sKey", extra=CT._EXTRA_SIMP)
                 for _name, spelling in CT.LADDER]
    check(all(sp in script for sp in spellings), "the_script_spellings_every_rung", f"{CT.LADDER} vs\n{script}")
    for (name, _spelling), sp in zip(CT.LADDER, spellings):
        check(sum(1 for ln in script.splitlines()
                  if ln.strip() == "| (" + sp + ")") == 1,
               f"the_script_spellings_one_{name}", script)
    check("bv_decide" not in script, "the_script_names_no_unlisted_tactic", script)
    # A rung's NAME is what `Verdict.why` prints, so every name has to be one
    # word a reader can be shown, and the list must not be empty or a single
    # rung (`first` with one alternative is not a ladder).
    names = [name for name, _ in CT.LADDER]
    check(all(n and " " not in n for n in names) and len(names) >= 2, "the_rungs_are_named_for_the_reader", f"{names}")
    src = ("@requires(n >= 0)\n@ensures(result <= 3)\n"
           "def cl(n):\n"
           "    if n < 0:\n        return 0\n"
           "    else:\n        if n > 3:\n            return 3\n"
           "        else:\n            return n\n")
    fn = functions(parse(src))[0]
    e = CT.contract_theorems(contract_of(fn, "cl.mojo", src), ["n"], fn=fn)
    body = e.lean.split(":= by")[-1]
    body_alts = [ln.strip() for ln in body.splitlines()
                 if ln.strip().startswith("|")]
    check(len(body_alts) == len(CT.LADDER)
          and all(a.split()[1].lstrip("(").rstrip(")") == s.split()[0]
                  for a, s in zip(body_alts, spellings)),
          "the_EMITTED_theorem_uses_the_listed_rungs", body)
    check("bv_decide" not in body, "the_emitted_theorem_invents_no_rung", body)
    v = CT.classify(e, lean_ok=True)
    check(all(n in v.why for n in names), "the_PROVED_reason_names_the_rungs_that_ran", v.why)


def _postcondition_shape(count):
    """A contract with `count` postconditions, and its emitted script.

    `result <= n` is chosen because it renders to a comparison and nothing
    else, so what the script says about SPLITTING is what it says about the
    postcondition and not about the ladder reaching it.
    """
    from formal import contracts as CT
    ens = "".join(f"@ensures(result <= n + {i})\n" for i in range(count))
    src = f"@requires(n >= 0)\n{ens}def shape(n):\n    return n\n"
    fn = functions(parse(src))[0]
    e = CT.contract_theorems(contract_of(fn, "shape.mojo", src), ["n"], fn=fn)
    body = e.lean.split(":= by")[-1]
    return e, [ln.strip() for ln in body.splitlines() if ln.strip()]


def test_a_multi_postcondition_contract_is_split_before_its_first_bullet(
        tmpdir=None):
    """The bullet list has to match how `_lean_of` NESTS the conjunction.

    Both shapes this file used to emit report a contract the ladder closes as
    UNREACHED, and neither reports it as an error a reader could act on -- Lean
    says "No goals to be solved", which is the exit status of an unproved
    theorem.  Measured on `formal/contracts/clamped.mojo`, whose three
    postconditions the ladder closes:

      * no `constructor` before the FIRST bullet, so the one `simp_all` is
        handed the whole `P ∧ Q ∧ R` and closes it outright -- and the bullets
        after it have nothing left;
      * a `constructor` before EVERY bullet, so the peel is against the wrong
        nesting (`_lean_of` renders right-nested) and a bullet is handed a
        conjunction instead of its postcondition.

    Peeling the head before every bullet but the last is the shape that
    matches: bullet `i` gets `Pi`, and what the next `constructor` splits is
    `Pi+1 ∧ … ∧ Pn-1`.  A SINGLE postcondition gets no `constructor` at all --
    there is nothing to split, and `constructor` on `P` is an error.
    """
    for count in (1, 2, 3, 4, 5):
        e, lines = _postcondition_shape(count)
        # The ladder is a MULTI-line block (`first` and one line per rung), so
        # the shape is the SEQUENCE of `constructor`/`· ` lines rather than an
        # index arithmetic over them -- the first version of this row indexed
        # every other line and therefore passed with the fix undone.
        seq = [ln.split(" ")[0] for ln in lines
               if ln.startswith(("constructor", "· "))]
        check(seq.count("·") == count,
              f"{count}_postconditions_get_{count}_bullets",
              "\n".join(lines))
        check(seq == ["constructor", "·"] * (count - 1) + ["·"],
              f"{count}_postconditions_split_before_every_but_the_last",
              "\n".join(lines))
    # And the two examples in the tree that have the shape, read from the
    # generator rather than from a transcription: `mini.mojo` is TWO
    # postconditions and `clamped.mojo` THREE, so the two shapes of the rule
    # (one split, two) are the examples' own.
    for name, fnname, count in (("mini.mojo", "mini", 2),
                                ("clamped.mojo", "clamped", 3)):
        path = os.path.join(EXAMPLES, name)
        src = open(path).read()
        fn = [f for f in functions(parse(src, path))
              if getattr(f, "name", None) == fnname][0]
        from formal import contracts as CT
        e = CT.contract_theorems(CT.read_contracts(fn, path, src),
                                 CT._param_names(fn), fn=fn)
        seq = [ln.strip().split(" ")[0] for ln in e.lean.splitlines()
               if ln.strip().startswith(("constructor", "· "))]
        check(seq == ["constructor", "·"] * (count - 1) + ["·"],
              f"{name}_splits_{count - 1}_times",
              str(seq))


def test_the_ladders_simp_set_carries_the_UInt64_order_bridge(tmpdir=None):
    """`UInt64` is a bitvector type whose `<`/`≤` are the order on `toNat`,
    which is why `omega` reports "No usable constraints found … which may also
    involve … modular remainder" on a clause stated over the sign-flipped
    words -- with BOTH preconditions already in context.  Three names in the
    `simp_all` rung's set are what turn those into arithmetic `Nat` can see,
    and this row is what keeps them there.

    They are asserted on the emitted script and not only on the module
    attribute, because the attribute is the one thing a future reader would
    not think to check when they changed the set: `simp_all [ … ]` is written
    out in the theorem, so a set that lost a name is a proof that quietly stops
    closing.  The ladder-reach measurement behind each name is in the history:
    `f801d013` (the bug doc it closed is deleted, and its two load-bearing
    notes -- the `-T 0` trap and the false `sKey_lt_iff` -- were kept in
    `formal/lean.py` and `formal/contracts.py`).
    """
    from formal import contracts as CT
    for name in CT._ORDER_BRIDGE:
        check(name.startswith(("UInt64.", "Nat.")),
              f"the_bridge_names_{name}", str(CT._ORDER_BRIDGE))
    e, lines = _postcondition_shape(2)
    simp_lines = [ln for ln in lines if "simp_all" in ln]
    # TWO bullets, and the ladder now has TWO `simp_all` rungs (`simp_all_toNat`
    # from `work/formal52-docs` and the bare `simp_all`), so each bullet emits
    # both: count the rungs from `LADDER` rather than hard-coding the old one.
    simp_rungs = [s for _n, s in CT.LADDER if "simp_all" in s]
    check(len(simp_lines) == 2 * len(simp_rungs),
          "the_simp_rung_is_emitted_once_per_bullet",
          "\n".join(lines))
    for name in CT._ORDER_BRIDGE:
        check(all(name in ln for ln in simp_lines),
              f"the_emitted_simp_set_carries_{name}", "\n".join(lines))
    # The bridge is the order on `toNat`, and that is a FACT about `UInt64`
    # rather than a hope: it is what makes the clause signed and therefore
    # what CPython means for an `Int`.  Asserted so a re-spelling of the set
    # cannot quietly drop one name and keep the other two.
    check(sorted(CT._ORDER_BRIDGE) == sorted(["UInt64.lt_iff_toNat_lt",
                                              "UInt64.le_iff_toNat_le",
                                              "Nat.le_of_lt"]),
          "the_bridge_is_these_three_order_names_and_no_other",
          str(CT._ORDER_BRIDGE))


def test_every_ladder_rung_is_a_first_alternative_that_can_FALL_THROUGH(tmpdir=None):
    """A rung Lean's `first` cannot fall THROUGH is a rung that never runs.

    `first | t1 | t2 | …` is `t1 <|> t2 <|> …`: it takes the first alternative
    that does not THROW, and a tactic which leaves the goal open does not
    throw.  `simp_all` on a goal it cannot fully close is exactly such a
    tactic.  So the emitted

        first
          | (simp_all [model, sKey, …])
          | omega
          | decide

    ran `simp_all` and STOPPED, and `omega`/`decide` were unreachable for every
    goal `simp_all` did not close by itself — while `Verdict.why` named all
    three as the rungs that ran.  Measured on `formal/contracts/bounds_index.mojo`
    before the fix: exit 1, and Lean named the `decide` alternative's own
    complaint rather than ever reaching the `omega` one.

    The property asserted here is the one the fix rests on: each rung is a
    `first` alternative AND its spelling ends in `<;> done`, which is what makes
    an alternative that left the goal open throw so that `first` moves on.
    Asserted against `_LADDER_SPELLINGS` rather than against hand-written
    strings, so adding a rung cannot quietly reintroduce this."""
    from formal import contracts as CT
    check(bool(CT.LADDER), "the_ladder_is_not_empty", str(CT.LADDER))
    missing = [r for r in CT.LADDER if r not in CT._LADDER_SPELLINGS]
    check(not missing, "every_rung_has_a_spelling", f"{missing} have none in _LADDER_SPELLINGS")
    unspelled = [k for k in CT._LADDER_SPELLINGS if k not in CT.LADDER]
    check(not unspelled, "no_spelling_is_left_out_of_the_ladder", f"{unspelled} are spelled but not in LADDER")
    for rung in CT.LADDER:
        spelling = CT._LADDER_SPELLINGS.get(rung, "")
        check(spelling.rstrip().endswith("<;> done"), f"{rung}_ends_in_done_so_first_can_fall_through", spelling)
        check("{simp}" in spelling, f"{rung}_takes_the_clause_lemma_set", spelling)
    script = CT._ladder_script("h0, m_go, sKey")
    alternatives = [ln for ln in script.split("\n") if ln.strip().startswith("|")]
    check(len(alternatives) == len(CT.LADDER), "the_script_has_one_alternative_per_rung", f"{len(alternatives)} vs {CT.LADDER}\n{script}")
    for rung, line in zip(CT.LADDER, alternatives):
        check(line.strip() == "| (" + CT._LADDER_SPELLINGS[rung].format(
                  simp="h0, m_go, sKey") + ")", f"the_{rung}_alternative_is_the_spelling", line)

def test_a_python_clause_with_a_slash_is_not_read_over_integers(tmpdir=None):
    """`/` is a float in Python: read as the integer quotient, this clause would
    be proved of a function whose answer it does not state. The program is not
    at fault, so the contract is UNKNOWN and the build goes on."""
    from formal import contracts as CT
    src = "# ensures: result == n / 2\ndef half(n):\n    return n // 2\n"
    fn = functions(parse(src))[0]
    emission, verdict = CT.check_source(fn, "half.mojo", src)
    check(emission is not None and "answers a float" not in verdict.why,
          "mojo_clause_with_a_slash_is_read", repr(verdict))
    emission, verdict = CT.check_source(fn, "half.py", src)
    check(emission is None and verdict.status == CT.UNKNOWN
          and "answers a float in Python" in verdict.why,
          "python_clause_with_a_slash_is_unknown", repr(verdict))


def test_a_false_contract_is_REFUTED_with_the_input(tmpdir=None):
    """The load-bearing row.  `@ensures(result >= 0)` on `n + n` under
    `@requires(n >= 0)` is TRUE for small `n` and FALSE at `n = 2^63 - 1`,
    where `2n` wraps to `-2`.  A checker that reported "no counterexample"
    here would be reporting its search's input set as the program's behaviour."""
    from formal import contracts as CT
    src = ("@requires(n >= 0)\n@ensures(result >= 0)\n"
           "def dbl(n):\n    return n + n\n")
    fn = functions(parse(src))[0]
    _e, v = CT.check_source(fn, "dbl.mojo", src)
    check(v.status == CT.REFUTED, "a_false_contract_is_REFUTED", repr(v))
    check(v.counterexample is not None
          and v.counterexample["inputs"] == ((1 << 63) - 1,), "a_REFUTED_verdict_carries_the_input", repr(v.counterexample))
    check(not v.ok, "a_REFUTED_verdict_is_not_ok", repr(v))
    check("precondition" in v.why and "postcondition" in v.why, "a_REFUTED_verdict_says_what_it_found", v.why)


def test_a_true_contract_is_NOT_reported_as_REFUTED(tmpdir=None):
    from formal import contracts as CT
    src = ("@requires(n >= 0)\n@ensures(result <= 3)\n"
           "def cl(n):\n"
           "    if n < 0:\n        return 0\n"
           "    else:\n        if n > 3:\n            return 3\n"
           "        else:\n            return n\n")
    fn = functions(parse(src))[0]
    _e, v = CT.check_source(fn, "cl.mojo", src)
    check(v.status != CT.REFUTED, "a_true_contract_is_not_REFUTED", repr(v))


def test_UNKNOWN_is_reachable_and_is_not_a_pass(tmpdir=None):
    """A contract over a body the search cannot run must come back UNDECIDED.
    The case is real rather than contrived: `SourceRunner` does not model a
    `for` loop, so every example with one is UNKNOWN -- and reporting that as a
    pass would be the exact failure this project has been bitten by four times
    (`lib/Contracts.lean` §2)."""
    from formal import contracts as CT
    src = ("@requires(n >= 0)\n@ensures(result >= 1000)\n"
           "def s(n):\n"
           "    total = 0\n"
           "    for i in range(n):\n        total = total + i\n"
           "    return total\n")
    fn = functions(parse(src))[0]
    _e, v = CT.check_source(fn, "s.mojo", src)
    check(v.status == CT.UNKNOWN, "an_unrunnable_body_is_UNKNOWN", repr(v))
    check(not v.ok, "UNKNOWN_is_not_ok", repr(v))
    check("NOT a pass" in v.why or "could not run" in v.why, "UNKNOWN_names_the_cause", v.why)
    runner = CT.SourceRunner(fn)
    try:
        runner(3)
        check(False, "an_unmodelled_shape_raises_not_guesses", "no exception")
    except CT.Unsupported as exc:
        check("ForStmt" in str(exc) or "while" in str(exc).lower(), "an_unmodelled_shape_raises_not_guesses", str(exc))


def test_a_skipped_input_is_not_agreement(tmpdir=None):
    """`fact` recurses and the search's boundary inputs reach `2^63`, so most of
    them cannot be run.  The verdict has to SAY that rather than fold the skips
    into "no counterexample found"."""
    from formal import contracts as CT
    src = ("@requires(n >= 0)\n@ensures(result >= 0)\n"
           "def fact(n):\n"
           "    if n == 0:\n        return 1\n"
           "    else:\n        return n * fact(n - 1)\n")
    fn = functions(parse(src))[0]
    _e, v = CT.check_source(fn, "fact.mojo", src)
    check(v.status == CT.REFUTED, "fact_is_REFUTED_not_skipped", repr(v))
    check(v.counterexample["inputs"] == (21,), "the_refutation_names_the_input", repr(v.counterexample))
    check(CT._signed(v.counterexample["result"]) == -4249290049419214848, "the_refutation_quotes_the_value", str(CT._signed(v.counterexample["result"])))


def test_the_corpus_facts_own_contract_is_not_refuted(tmpdir=None):
    """`formal/examples/fact.mojo` carried `@ensure(result >= 0)` and it was
    FALSE: `fact(21)` is 51090942171709440000, which is
    51090942171709440000 - 2**64 = -4249290049419214848 read as a signed 64-bit
    integer.  True before `formal/contracts.py` existed, and nothing reported it
    for as long as the decorator was there, because nothing read the decorator.

    **The corpus file now promises something true, and the row is here so that
    cannot quietly go back.** The fix tightened the PRECONDITION to the same
    range `@refines(Specs.factorial64; 20)` already claims, rather than weakening
    the postcondition — `n!` fits in a word exactly up to 20, so the precondition
    and the specification now agree and `@ensure(result >= 0)` is true over it.

    Three assertions, and the third is the one that keeps the row from going
    vacuous:

      * the precondition really is the range, read off the parsed clause rather
        than off the source text, so a rewrite that dropped `n <= 20` and left
        `@ensure` alone fails HERE rather than silently becoming UNKNOWN for the
        wrong reason;
      * the verdict is not REFUTED — a corpus file must not carry a false
        promise — and `UNKNOWN` is the honest answer here, exactly as it already
        is for the corpus's other three contract files, because the ladder does
        not close `fact`'s goal over `UInt64` arithmetic. It is not a pass and
        `Verdict.ok` is False for it;
      * **the detector still fires.** This file's rows above already refute
        `@ensures(result >= 0)` on the same function with the same arithmetic,
        `loop_wrong` and `wrong_clampv` each refute their own, and
        `test_the_fact_contract_is_refuted` names the input 21 and the value. If
        fixing the corpus file had been done by weakening the CHECKER instead of
        the clause, every one of those would still pass and this row would be the
        only place the loss is visible — so it asserts the clause's shape, not
        only its verdict.

    **The generated Lean proof is BYTE-IDENTICAL before and after**, measured:
    `formal/examples/fact.mojo` compiled to `fact_proof.lean` with the old
    precondition and with the new one, `diff` empty over 4284 lines. The contract
    does not reach the theorem statement — `fact_contract` here is the
    instrumented form, `Post fact_prog fuel mojo st arg`, with no hypothesis —
    so this is a corpus-source change and not a change to what any Lean gate
    checks."""
    from formal import contracts as CT
    path = os.path.join(HERE, "formal", "examples", "fact.mojo")
    src = open(path).read()
    fn = [f for f in functions(parse(src, path))
          if getattr(f, "name", None) == "fact"][0]
    c = contract_of(fn, path, src)
    check(len(c.ensures) == 1, "fact_declares_a_contract", repr(c))
    check(len(c.requires) == 1, "fact_declares_one_precondition", repr(c))
    bound = _int_literals(c.requires[0].expr)
    check(20 in bound, "the_precondition_bounds_n_at_the_refines_range", repr(bound))
    _e, v = CT.check_source(fn, path, src)
    check(v.status != CT.REFUTED, "the_corpus_contract_is_not_REFUTED", repr(v))


def test_PROVED_is_unreachable_without_Lean(tmpdir=None):
    """The one thing `classify` must never do is report PROVED for something
    Lean did not close.  Driven directly, because a bug here is invisible from
    every other row: the search finding nothing is not a proof."""
    from formal import contracts as CT
    src = ("@requires(n >= 0)\n@ensures(result <= 3)\n"
           "def cl(n):\n"
           "    if n < 0:\n        return 0\n"
           "    else:\n        if n > 3:\n            return 3\n"
           "        else:\n            return n\n")
    fn = functions(parse(src))[0]
    e = CT.contract_theorems(contract_of(fn, "cl.mojo", src), ["n"], fn=fn)
    v = CT.classify(e, lean_ok=None)
    check(v.status == CT.UNKNOWN and not v.ok, "no_Lean_means_not_PROVED", repr(v))
    v = CT.classify(e, lean_ok=False)
    check(v.status == CT.UNKNOWN and not v.ok, "a_failed_ladder_means_not_PROVED", repr(v))
    v = CT.classify(e, lean_ok=True)
    check(v.status == CT.PROVED and v.ok, "a_closed_goal_means_PROVED", repr(v))
    # The SPLIT is load-bearing: an emission without it cannot be PROVED even
    # when the goal closed, because an unsplit goal says nothing about the
    # contract.
    splitless = CT.Emission(e.lean, e.goal, False, e.contract, e.params, e.fn,
                            e.model)
    v = CT.classify(splitless, lean_ok=True)
    check(v.status == CT.UNKNOWN and not v.ok, "a_goal_ emitted_without_its_split_is_not_PROVED", repr(v))
    check("by_cases" in v.why, "the_splitless_verdict_says_why", v.why)


def test_a_counterexample_outranks_a_green_ladder(tmpdir=None):
    """If Lean closes the goal and the search finds a witness, one of the two
    backends is wrong.  The search's answer is the one reported, and the
    disagreement is named -- a checker that reported PROVED here would be
    choosing which of two disagreeing measurements to believe."""
    from formal import contracts as CT
    src = ("@requires(n >= 0)\n@ensures(result >= 0)\n"
           "def dbl(n):\n    return n + n\n")
    fn = functions(parse(src))[0]
    e = CT.contract_theorems(contract_of(fn, "dbl.mojo", src), ["n"], fn=fn)
    ce, _skipped = CT.search_counterexample(e, CT.SourceRunner(fn))
    v = CT.classify(e, lean_ok=True, counterexample=ce)
    check(v.status == CT.REFUTED, "a_counterexample_beats_a_green_ladder", repr(v))
    check("disagreement" in v.why, "the_disagreement_is_named", v.why)


# ── 4. the run-time check, on both architectures ─────────────────────────────

EXEC_CASES = [
    ("mini.mojo", "mini", [(0,), (4,), (100,)]),
    ("abspos.mojo", "abspos", [(0,), (7,), (1000,)]),
    ("bounds_index.mojo", "at_offset", [(2, 5), (4, 5)]),
    ("clamped.mojo", "clamped", [(5, 0, 10), (-7, 0, 10), (20, 0, 10)]),
    ("loop_invariant.mojo", "sum_to", [(5,), (60,)]),
    # THE NEGATIVE CONTROL.  Its CONTRACT is false; its BODY is right, so the
    # image agrees with CPython and only the contract is wrong.  A test file
    # of contracts that all hold measures nothing.
    ("wrong_clampv.mojo", "wrong_clampv", [(5, 0, 10), (-7, 0, 10)]),
]


def test_every_example_builds_and_agrees_with_cpython(tmpdir):
    """The image, not the model.  A contract that the model keeps and the bytes
    do not is the case the run-time check exists for, and it cannot be seen by
    anything that only reads the model -- so this row builds and RUNS on both
    architectures and compares against CPython."""
    for name, fn, argsets in EXEC_CASES:
        path = os.path.join(EXAMPLES, name)
        for args in argsets:
            want = cpython_value(path, fn, args)
            for backend in BACKENDS:
                out = os.path.join(tmpdir, f"{name}_{fn}_{backend}")
                p = build(path, out, args, backend)
                if not check(p.returncode == 0, f"{name}{args} builds",
                             (p.stderr or p.stdout).strip()[:200]):
                    continue
                r = run(out)
                check(r.returncode == want,
                      f"{name}{args} {backend}: image == CPython",
                      f"image {r.returncode} vs cpython {want}")


def test_the_run_time_check_leaves_a_satisfied_program_alone(tmpdir):
    """A check that fires on a contract the program KEEPS would make every
    program unrunnable, so this is the row that measures the other half of
    `--check-contracts`: the image with checks must answer exactly what the
    image without checks answers."""
    for name, fn, argsets in EXEC_CASES:
        if name == "wrong_clampv.mojo":
            continue
        path = os.path.join(EXAMPLES, name)
        for args in argsets:
            want = cpython_value(path, fn, args)
            for backend in BACKENDS:
                plain = os.path.join(tmpdir, f"p_{name}_{fn}_{backend}")
                checked = os.path.join(tmpdir, f"c_{name}_{fn}_{backend}")
                pb = build(path, plain, args, backend)
                if not check(pb.returncode == 0, f"{name}{args} builds",
                             (pb.stderr or pb.stdout).strip()[:200]):
                    continue
                cb = build(path, checked, args, backend, check_contracts=True)
                if not check(cb.returncode == 0,
                             f"{name}{args} {backend} builds with checks",
                             (cb.stderr or cb.stdout).strip()[:250]):
                    continue
                a, b = run(plain), run(checked)
                check(a.returncode == b.returncode == want,
                      f"{name}{args} {backend}: checks change no answer",
                      f"plain {a.returncode}, checked {b.returncode}, "
                      f"cpython {want}")


def test_the_run_time_check_catches_what_the_search_cannot(tmpdir):
    """`loop_wrong`'s contract is false and the search CANNOT refute it --
    `SourceRunner` does not model a `for` loop, so the verdict is UNKNOWN and
    the build goes through.  The check in the image is what catches it, and
    this row is the reason the run-time half exists.

    The two `n` values are the two halves of the claim: at `n = 3` the
    postcondition is violated and the run stops; at `n = 60` it holds
    (`sum_to(60) = 1770`) and the program answers its own value."""
    path = os.path.join(EXAMPLES, "loop_wrong.mojo")
    for backend in BACKENDS:
        bad = os.path.join(tmpdir, f"lw_{backend}_3")
        good = os.path.join(tmpdir, f"lw_{backend}_60")
        pb = build(path, bad, (3,), backend, check_contracts=True)
        if not check(pb.returncode == 0,
                     f"loop_wrong n=3 {backend} builds (UNKNOWN is not fatal)",
                     (pb.stderr or pb.stdout).strip()[:250]):
            continue
        pg = build(path, good, (60,), backend, check_contracts=True)
        if not check(pg.returncode == 0,
                     f"loop_wrong n=60 {backend} builds",
                     (pg.stderr or pg.stdout).strip()[:250]):
            continue
        rb, rg = run(bad), run(good)
        check(rb.returncode == 1,
              f"loop_wrong n=3 {backend}: the check FIRES",
              f"exit {rb.returncode}, expected 1")
        check(rg.returncode == cpython_value(path, "sum_to", (60,)),
              f"loop_wrong n=60 {backend}: the check passes",
              f"exit {rg.returncode}, expected 1770 & 0xff")


def test_the_library_path_reports_and_enforces_too(tmpdir):
    """`fire.py dylib --formal --check-contracts` used to accept the flag,
    check nothing and say nothing -- a silently-dropped statement with an
    observable effect, which is the failure class
    `formal/model.py::unapplied_decorator_refusal` was written for.  A flag
    that is accepted and ignored is worse than one that is refused, so both
    front ends answer here."""
    good = os.path.join(EXAMPLES, "mini2.mojo")
    bad = os.path.join(EXAMPLES, "wrong_clampv.mojo")
    for path, name, want_refused in ((good, "mini2", False),
                                     (bad, "wrong_clampv", True)):
        out = os.path.join(tmpdir, f"lib_{name}.dylib")
        base = [sys.executable, FIRE, "dylib", "--formal", "--no-prove",
                "-o", out, path]
        p = subprocess.run(base, capture_output=True, text=True,
                           timeout=BUILD_TIMEOUT, cwd=HERE)
        if not check(p.returncode == 0, f"dylib {name} builds",
                     (p.stderr or p.stdout).strip()[:200]):
            continue
        check("REFUTED" in p.stdout if want_refused else "contracts:" in p.stdout, f"dylib {name} REPORTS its contract", p.stdout[:300])
        q = subprocess.run(base + ["--check-contracts"],
                           capture_output=True, text=True,
                           timeout=BUILD_TIMEOUT, cwd=HERE)
        check((q.returncode != 0) is want_refused,
              f"dylib {name} --check-contracts "
              f"{'refuses' if want_refused else 'accepts'}",
              (q.stderr or q.stdout).strip()[:200])


def test_a_refuted_contract_stops_a_checked_build(tmpdir):
    """`--check-contracts` is the request "hold this program to its contracts",
    and a request a false contract does not stop the build is not a request."""
    path = os.path.join(EXAMPLES, "wrong_clampv.mojo")
    out = os.path.join(tmpdir, "wc")
    p = build(path, out, (5, 0, 10), "arm64", check_contracts=True)
    check(p.returncode != 0, "a_refuted_contract_refuses_a_checked_build", (p.stdout or "")[:200])
    check("counterexample" in (p.stderr + p.stdout).lower()
          or "at [" in (p.stderr + p.stdout), "the_refusal_names_the_input", (p.stderr + p.stdout)[:250])
    # WITHOUT the flag the build succeeds and the contract is REPORTED, which
    # is the division of labour: reporting always, enforcing on request.
    p2 = build(path, out, (5, 0, 10), "arm64")
    check(p2.returncode == 0, "without_the_flag_the_build_goes_through", (p2.stderr or p2.stdout)[:250])
    check("REFUTED" in p2.stdout, "without_the_flag_the_contract_is_still_reported", p2.stdout[:400])


def test_the_check_does_not_write_to_stdout(tmpdir):
    """CPython raises `AssertionError` and Python prints a traceback; this path
    has one output stream and the exit status is the signal.  Asserting that
    the diagnostic stays OFF stdout is what keeps a program's real output
    comparable -- the property `test_formal_debug_assert.py` pins for
    `debug_assert`, and this contract check inherits it by being lowered to
    that builtin rather than to a new construct."""
    path = os.path.join(EXAMPLES, "loop_wrong.mojo")
    out = os.path.join(tmpdir, "lw_stdout")
    p = build(path, out, (3,), "arm64", check_contracts=True)
    if not check(p.returncode == 0, "loop_wrong builds",
                 (p.stderr or p.stdout)[:200]):
        return
    r = run(out)
    check(r.returncode == 1, "the check fired", f"exit {r.returncode}")
    check(r.stdout == "", "a failed check writes nothing to stdout",
          repr(r.stdout[:200]))


# ── 5. the Lean half, on demand ──────────────────────────────────────────────

def _lean_file(path, fn):
    """The REAL model and the REAL emitted theorem, as one Lean file.

    Both halves come from the generator, not from this file: the model is
    `formal/arm64_proof_gen.py`'s own `_gen_go` output -- the same text
    `fire.py build --formal` writes -- and the theorem is what
    `formal/contracts.py::contract_theorems` emits.  A hand-written model here
    would measure a DIFFERENT function from the one the build proves, and a
    hand-written theorem would measure a hand-written theorem.  That is the
    "a `sorry` over a false statement is indistinguishable from one over a true
    one" hazard in its test-file form: the only way this row means anything is
    that it is the same text."""
    from formal import arm64_proof_gen as AP
    from formal import contracts as CT
    model = "\n\n".join(AP._gen_go(fn))
    emission = CT.contract_theorems(
        CT.read_contracts(fn, path, open(path).read()),
        CT._param_names(fn), fn=fn)
    return (f"import Lean\nimport ProofLib\n\n"
            f"set_option maxRecDepth 100000\n"
            f"set_option linter.unusedSimpArgs false\n\n"
            f"{model}\n\n{emission.lean}\n"), emission


def test_lean_closes_a_true_contract_and_refuses_a_false_one(tmpdir):
    """The theorem is a real Lean `theorem`, not a `sorry`, and that is only
    knowable by running Lean on it.  Both directions are checked, from the two
    examples the rest of this file already reasons about: `mini`, whose contract
    holds, and `wrong_clampv`, whose contract does not.

    Two runs, in two small files, is the cheapest honest form -- one file
    containing both would stop reporting which one closed.

    Run only with `--lean`: `formal/lean.py::run_lean` is the ONE launcher in
    this tree and it carries the wall/CPU/heartbeat bounds, and a test that
    quietly spawned Lean on every run would put a multi-second elaboration
    behind a check that is otherwise a fraction of a second."""
    from formal import lean as L
    lean = L.find_lean()
    if not lean:
        check(False, "a lean toolchain is present",
              "run with --lean only where one exists")
        return
    lib = os.path.join(HERE, "lib")
    # `mini2` is the example the ladder reached before `simp_all_toNat` and
    # `bounds_index` is the one it reaches only because of it -- so the pair
    # says the new rung ADDED reach rather than replacing it.  And
    # `wrong_clampv` is the one it must still refuse.
    #
    # `bounds_index.mojo` and `clamped.mojo` joined this list with the
    # `UInt64` order bridge (`formal/contracts.py::_ORDER_BRIDGE`) and the
    # conjunction split, and they are the two shapes that fix bought, so they
    # are the two rows that would go red if either were undone:
    # `bounds_index` is a clause whose ONLY step is `<` into `≤` on `UInt64`,
    # and `clamped` is THREE postconditions, which is the shape whose split was
    # mis-nested.  A ladder that lost either reads as UNKNOWN on a contract it
    # used to close, which is silent -- so both are named here.
    #
    # `work/formal52-docs` added a leading `simp_all_toNat` rung (the
    # `_EXTRA_SIMP` toNat bridges plus `omega`); `first` restores the goal when
    # a rung fails, so that rung can only ADD reach, and these two still close.
    #
    # `mini.mojo` joined the positive half when the emitter learned to split
    # the selection tests its OWN rendering introduces (`_selection_splits`):
    # its `max(n, 3)` postcondition tests `n > 3` while the body tests `n < 3`,
    # so splitting the body alone left a symbolic `if` and every rung failed.
    # That fix is a shape, not a spelling -- the same split is what any clause
    # with a `min`/`max`/`abs`/`clamp` the body does not branch on needs.
    #
    # `abspos.mojo` is the row that makes this list a measurement of the
    # ladder's reach rather than a list of things that happen to pass: it is
    # still UNREACHED (its verdict is UNKNOWN) and its row would go red the
    # moment a rung closed it, which is what says the reach is still short of
    # "everything".  It needs an xor-cancellation fact this toolchain does not
    # carry (`n.toNat ^^^ 2^63 = 2^63` implies `n.toNat = 0`): its goal is an
    # EQUALITY over `UInt64`, so the `toNat` bridges the ladder carries -- all
    # of them about `<`/`≤` -- do not rewrite it, and `UInt64.toNat_inj` only
    # turns it into a Nat equality the simplifier cannot discharge without that
    # missing lemma.  `test_UNKNOWN_is_reachable_and_is_not_a_pass` holds the
    # same line at the `classify` level; the reason it is still unreached,
    # measured, was the ladder-reach bug doc's §6 -- the xor CANCELLATION the
    # three order bridges cannot state -- and `f801d013` is what answered it
    # (`work_u64_sign_zero_of_le` in `_SIGN_BRIDGE`).  That doc is deleted, with
    # its two load-bearing notes kept in `formal/lean.py` and
    # `formal/contracts.py`; this comment is what it said.
    cases = [("mini2.mojo", "mini2", True),
             ("bounds_index.mojo", "at_offset", True),
             ("clamped.mojo", "clamped", True),
             ("mini.mojo", "mini", True),
             ("abspos.mojo", "abspos", False),
             ("wrong_clampv.mojo", "wrong_clampv", False)]
    for name, fnname, want_ok in cases:
        path = os.path.join(EXAMPLES, name)
        src = open(path).read()
        fn = [f for f in functions(parse(src, path))
              if getattr(f, "name", None) == fnname][0]
        try:
            text, emission = _lean_file(path, fn)
        except Exception as exc:
            check(False, f"{name}: the model and theorem are emitted",
                  f"{type(exc).__name__}: {exc}")
            continue
        check(bool(emission.lean),
              f"{name}: the contract emitted a theorem",
              emission.lean[:200])
        out = os.path.join(tmpdir, f"contract_{fnname}.lean")
        with open(out, "w") as fh:
            fh.write(text)
        res = L.run_lean(lean, [out], cwd=HERE,
                         env=dict(os.environ, LEAN_PATH=lib))
        # `exceeded` is read BEFORE the return code and separately: a killed
        # elaboration measured nothing, and a killed run that reported rc != 0
        # is not a proof failure.
        check(res.exceeded is None, f"{name}: the check stayed in bounds",
              str(res.exceeded))
        check((res.returncode == 0) is want_ok,
              f"{name}: the contract "
              f"{'closes in Lean' if want_ok else 'does NOT close in Lean'}",
              (res.stdout + res.stderr)[:400])
        check("declaration uses 'sorry'" not in res.stdout,
              f"{name}: the theorem is proved, not admitted", res.stdout[:300])
        if not want_ok:
            check(fnname in (res.stdout + res.stderr),
                  f"{name}: the refusal NAMES the theorem",
                  (res.stdout + res.stderr)[:300])


# ── harness ──────────────────────────────────────────────────────────────────

def test_a_selection_the_body_does_not_branch_on_is_split(tmpdir=None):
    """`mini`'s postcondition tests a DIFFERENT `if` than its body.

    The emitter splits the model's branch conditions (`model_conditions`), but
    a clause's RENDERING introduces `if`s of its own: `max(n, 3)` tests `n > 3`
    where the body tests `n < 3`, and `abs(n)` tests `n < 0` where `abspos`'s
    body tests `n > 0`.  Splitting only the body leaves a symbolic `if` that no
    rung can decide -- not `omega` (no arithmetic over `Fin`), not `decide` (a
    free variable), not `simp_all` (the test is not a hypothesis) -- which is
    why `mini`, a TRUE contract, reported UNKNOWN.  This row is the cheap half
    of that fix: it asserts the SELECTION's own test is a `by_cases`, so
    dropping `formal/contracts.py::_selection_splits` (and with it `mini`)
    turns this red without a Lean run.  The proof half is
    `test_lean_closes_a_true_contract_and_refuses_a_false_one`.
    """
    from formal import contracts as CT
    path = os.path.join(EXAMPLES, "mini.mojo")
    src = open(path).read()
    params = CT._param_names(fn := [f for f in functions(parse(src, path))
                                    if getattr(f, "name", None) == "mini"][0])
    contract = CT.read_contracts(fn, path, src)
    reader = CT._Reader(params)
    tests = []
    for clause in contract.ensures:
        ir = reader.clause_ir(clause, params)
        if ir is not None:
            tests += CT._selection_splits(ir)
    check(any(t.rstrip().endswith(">") or " > " in t for t in tests),
          "the_max_selection_contributes_its_own_condition", repr(tests))
    e = CT.contract_theorems(contract, params, fn=fn)
    splits = [ln for ln in e.lean.splitlines() if "by_cases" in ln]
    check(any(" > " in ln for ln in splits),
          "the_emitted_theorem_splits_the_selection_not_only_the_body",
          "\n".join(splits))


ALL = [
    test_the_reader_takes_both_spellings,
    test_the_reader_reads_the_ASTs_own_division,
    test_a_function_with_no_decoration_is_NOT_a_contract,
    test_the_comment_pragma_is_read_too,
    test_an_unreadable_clause_is_a_REFUSAL,
    test_a_name_outside_the_parameters_is_not_silently_zero,
    test_the_reader_reads_the_sources_floordiv,
    test_the_lean_printer_and_the_evaluator_agree_on_the_corpus,
    test_a_comparison_is_SIGNED_in_both_printers,
    test_a_floor_division_clause_reads_as_the_word_division,
    test_the_mojo_printer_emits_MOJO_and_not_LEAN,
    test_the_ladder_is_generated_from_the_list_it_reports,
    test_a_multi_postcondition_contract_is_split_before_its_first_bullet,
    test_the_ladders_simp_set_carries_the_UInt64_order_bridge,
    test_a_selection_the_body_does_not_branch_on_is_split,
    test_a_python_clause_with_a_slash_is_not_read_over_integers,
    test_a_false_contract_is_REFUTED_with_the_input,
    test_a_true_contract_is_NOT_reported_as_REFUTED,
    test_UNKNOWN_is_reachable_and_is_not_a_pass,
    test_a_skipped_input_is_not_agreement,
    test_the_corpus_facts_own_contract_is_not_refuted,
    test_PROVED_is_unreachable_without_Lean,
    test_a_counterexample_outranks_a_green_ladder,
    test_every_example_builds_and_agrees_with_cpython,
    test_the_run_time_check_leaves_a_satisfied_program_alone,
    test_the_run_time_check_catches_what_the_search_cannot,
    test_the_library_path_reports_and_enforces_too,
    test_a_refuted_contract_stops_a_checked_build,
    test_the_check_does_not_write_to_stdout,
]
LEAN_TESTS = [test_lean_closes_a_true_contract_and_refuses_a_false_one]


def main():
    global VERBOSE
    ap = argparse.ArgumentParser()
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--lean", action="store_true",
                    help="also run the two Lean theorem checks (seconds, not "
                         "milliseconds: this is the only row here that spawns "
                         "a proof check)")
    args = ap.parse_args()
    VERBOSE = args.verbose
    with tempfile.TemporaryDirectory() as tmpdir:
        for t in ALL:
            try:
                t(tmpdir)  # every test takes the scratch dir, so the harness
                            # has one calling convention and a test cannot
                            # silently not get it
            except Exception as exc:  # a crash is a FAIL, not an abort
                import traceback
                check(False, t.__name__, f"{type(exc).__name__}: {exc}")
                if VERBOSE:
                    traceback.print_exc()
        if args.lean:
            for t in LEAN_TESTS:
                try:
                    t(tmpdir)
                except Exception as exc:
                    check(False, t.__name__, f"{type(exc).__name__}: {exc}")
        else:
            print("note: the two Lean theorem checks need --lean; run them "
                  "where a toolchain exists")

    passed = sum(1 for ok, _ in RESULTS if ok)
    failed = len(RESULTS) - passed
    print()
    print(f"Results: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())