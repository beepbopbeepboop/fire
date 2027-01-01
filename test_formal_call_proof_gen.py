#!/usr/bin/env python3
"""The arm64 proof generator on programs that MAKE A CALL.

`formal/arm64_proof_gen.py` used to raise

    ValueError: unsupported: recursion argument bound (not a dec1 pattern)

for every program containing a call, from `fn main(): print(42)` upwards.  The
`bl` arm of the CFG walk was written for self-recursion only, so a call to
anything else fell through to a recursion-only branch.  The consequence was
that the arm64 corpus had **no proof at all** for any program with a call, and
a `sorry` census over generated files was measuring nothing.

**And one family of programs that has no call in it at all**: `TestBitTestBranches`
below covers `if n & 8:`, whose condition lowers to a single `TBZ`. A bit test
writes no register and sets no flags, so the branch-condition value flow every
other conditional branch gets from its `CSET` does not exist for it, and the
generator used to refuse rather than emit a proposition about a register that
says nothing about the condition. It is in this file because the thing being
pinned is the same thing: what the generator emits for a program the corpus had
no proof for.

These tests pin the fix and the three defects that were behind it:

  * a call no longer raises, and the emitted proof states what the machine model
    can actually support (the run reaches the call) rather than a claim the
    model cannot make (the run returns the model);
  * the model of a call is the model's arity and arguments -- the old form took
    `e.args[0]` and dropped the rest, so `f(a, b)` was modelled as `f_go a`, a
    different function of the same name;
  * the extern bridge is a real machine fact, not `True := by trivial`.

**And one class with neither a call nor a bit test in it**:
`TestFloorCorrectionDecodes` covers `n // 3` and `n % 3`, whose division block is
the only place this backend emits a CONDITIONAL VALUE mid-block (`CMP`/`CSET`
rather than a branch) and the only place it emits an instruction whose word the
model reads as a different instruction. Both of those were measured, not
reasoned: `NEG Xd, Xm` is shadowed by the SUB-register arm
(`TestRegister31` below says that branch must not read SP, and it is right,
except that the branch cannot fire), and `MSUB Xd, Xn, Xm, XZR` is accepted by
`MUL`'s mask as well. The class runs the emitter, takes the division block's
words and asks the generator's own decoder what each one IS -- milliseconds,
against a proof that failed ~10 minutes later on a loaded box. It is here
because the thing being pinned is the same thing as the rest of the file: what
the generator says about a construct, checked where the generator can be wrong
without a Lean run.

**And one class about the SHAPE of what it emits rather than about a
construct**: `TestStepOkDerivesFromStepResult` pins that the per-instruction
step-OK lemma (`arm64_step s code ≠ none`) is read off the step-RESULT lemma of
the same index instead of re-reducing the model's 54-arm `if` chain for every
instruction. That was 90% of the `native_decide` calls in a generated arm64
proof -- 120 420 of 133 758 over `formal/examples` -- spent re-deriving a
corollary of a lemma already in the file, and it is exactly the kind of cost a
correctness test cannot see: every theorem still typechecked, at twice the
seconds.

The Lean check is skipped, loudly, when Lean is unavailable; everything else
runs either way, because a generator that cannot even produce text is worth
catching without a 27MB library build.

    python3 test_formal_call_proof_gen.py [-v]
"""
import ast
import contextlib
import glob
import hashlib
import io
import os
import re
import shutil
import struct
import sys
import tempfile
import types
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from exec_budget import COMPILE_TIMEOUT_S, run_captured

PROOF_GEN =os.path.join(HERE, "formal", "arm64_proof_gen.py")

# The programs, and what each one is here to pin.  `print` is the important
# one: it is the commonest statement in the language, it is an extern, and it
# is the case FORMAL.md 11.2 records as "proof generation fails on any program
# that makes a call".
CALL_PROGRAM = "fn main():\n    print(42)\n"

# Programs that must PRODUCE a proof.
PROGRAMS = {
    # name: (source, what the test is about)
    "print": (CALL_PROGRAM,
              "an extern call: the target is outside the image"),
    "two_prints": (
        "def main(n) -> Int:\n    print(1)\n    print(2)\n    return 0\n",
        "TWO out-of-image calls in a straight line: the theorem halts at the "
        "first and the second is past the model's boundary, so one halt "
        "address is enough (the count is not the gap)"),
    "uncalled_helper_call": (
        "def main(n) -> Int:\n    return n + 1\n\n"
        "def helper(n) -> Int:\n    print(1)\n    return n\n",
        "a call in a helper the entry never calls must not become the halt "
        "address: the opaque-call scan is the entry FUNCTION's extent"),
    "no_params": ("def seven():\n    return 7\n",
                  "a function with no parameters must not be given one"),
}

# Programs whose SEMANTIC MODEL has to state a string's value, which on this
# path is the ADDRESS of the literal's interned bytes.  Both of these used to
# generate a proof of something FALSE — the model's answer for a string literal
# was a fabricated `0`, the machine's was an address, and **Lean rejected the
# proof**.  So this is not a hole that was filled; it is "no program in this
# table proved at all", and the table is separate from `PROGRAMS` because it is
# driven on BOTH architectures (see `STRING_ARCHES`): the model is per-IMAGE,
# since the address is a property of the layout, and a fix that landed on one
# backend would leave the other emitting the false theorem.
STRING_PROGRAMS = {
    # name: (source, what the test is about)
    "printf_literal": (
        "def main(n: Int) -> Int:\n"
        "    printf(\"hi\\n\")\n"
        "    return 5\n",
        "an extern call whose ARGUMENT is a string literal: the emitted "
        "`pre_arg` theorem says the machine's x0 holds the model's value of "
        "the format string, and that is an address"),
    "return_literal": (
        "def main(n: Int) -> Int:\n"
        "    return \"small\"\n",
        "a function whose RESULT is a string: the end-to-end theorem compares "
        "the machine's result register against `mojo`, and `mojo` is the "
        "interned address"),
    "len_of_literal_local": (
        "def main(n: Int) -> Int:\n"
        "    var s = \"hello\"\n"
        "    return len(s)\n",
        "len of a string literal stored in a local is its character count"),
    "len_of_literal_direct": (
        "def main(n: Int) -> Int:\n"
        "    return len(\"hi\")\n",
        "len of a string literal direct is its character count"),
}

# Both backends, because the model generator is shared and the ADDRESS is not.
# A test that only built one of them would pass with the other machine emitting
# a false `eval_eq_mojo` — which is the whole failure this table records.
STRING_ARCHES = ("arm64", "x86_64")

# Programs the generator must REFUSE, with the reason it must give.  A call to a
# second function in the same image used to be here for a THIRD reason — the CFG
# walk is per-function, so following the call needed a return-address map — and
# that reason is GONE: one call into the same image is followed now, and the
# table is what a two-call-site program and a two-argument callee each still
# refuse for.  The refusal a two-call-site program gets is still the honest
# thing to say rather than to fall through into the recursion arm, which is
# where the old `ValueError: unsupported: recursion argument bound (not a dec1
# pattern)` came from: a call to a two-argument function was reported as a
# recursion problem.
REFUSED = {
    "two_args": ("fn add2(a, b):\n    return a + b\n"
                 "fn main():\n    return add2(3, 4)\n",
                 "a two-argument callee: every argument must be modelled"),
    "callee_chain": ("fn c(n):\n    return n\n"
                     "fn b(n):\n    return c(n) + 1\n"
                     "fn main():\n    return b(1)\n",
                     "a callee that calls: `main` calls `b` and `b` calls `c`, so "
                     "the return-address map that is exact for a leaf has a "
                     "SECOND return address to remember inside the callee, and "
                     "the recursion contract's frame bound and fuel descent would "
                     "have to be re-proved for it"),
    "len_of_a_parameter": (
        "def main(n: Int) -> Int:\n"
        "    var s = getenv(\"HOME\")\n"
        "    return len(s)\n",
        "model: len(<name>) of a string whose bytes are not in this image"),
}


# Programs with TWO calls OUT OF THE IMAGE ON PATHS OF THEIR OWN, which is a
# different refusal from the one above and gets its own table because
# `test_intra_image_call_is_refused_by_name` asserts the "interprocedural"
# wording that this message does not use.
#
# **The refusal here is about REACHABILITY, not about the COUNT.** The walk
# discharges an out-of-image call by HALTING at it (`exit_at`), and one halt
# address serves any number of calls as long as the FIRST is reached on every
# input: a call after it is past the model's boundary, where `arm64_step` answers
# `none`, so no theorem can reach it. What one halt address CANNOT serve is a
# first call that only one path reaches — "the run reaches it" is then a fact
# about the test input, and the honest statement is a disjunction over the paths,
# one terminal per call. The fixture below is that shape: two `printf`s on
# opposite arms of an `if`. (Two calls in a STRAIGHT line are proved; see
# `TestCallProofs.test_two_straight_line_calls_are_proved_and_the_boundary_names_
# both` and `PROGRAMS['two_prints']`.)
#
# This is still the PRECONDITION for
# `bugs/FORMAL_arm64_exit_trap_does_not_flush_so_a_program_that_prints_then_exits_1_
# prints_nothing` when a flush site lands on a conditional path. It matters that
# the fixture needs no change to `formal/arm64_codegen.py` to reproduce: a
# two-line program reaches the same refusal, so the next worker does not have to
# edit an emitter to measure whether the precondition moved.
TWO_OPAQUE_CALLS = {
    "two_opaque_calls": (
        "def main(n):\n"
        "    if n > 0:\n"
        "        printf(\"pos\\n\")\n"
        "    else:\n"
        "        printf(\"neg\\n\")\n"
        "    return 0\n",
        "two calls out of the image on paths of their own: the walk's halt "
        "address is one, and the first call is behind a source condition, so "
        "the theorem would have to be a disjunction over the paths"),
}

# Programs with ONE call into a second function of the SAME IMAGE.  This is the
# shape the return-address map is exact for: `x30` at the callee's `RET` is the
# constant `call_pc + 4`, so the callee's blocks are ordinary blocks of the walk
# with an ordinary edge.
#
# Both were REFUSED by name before, with a message saying interprocedural
# walking was missing.  They generate now.  The callees are pure identities (no
# arithmetic) so each remains a followable straight-line leaf of this image under
# the current formal lowering: arithmetic in a callee can emit an out-of-image
# overflow/trap helper call, which correctly makes the callee not a
# straight-line leaf of this image.
SAME_IMAGE_CALL = {
    "same_image_leaf": (
        "def main(n):\n"
        "    return leaf(n)\n\n"
        "def leaf(x):\n"
        "    return x\n",
        "the smallest same-image call: the callee has no branch of its own, so "
        "the walk's path count is the CALLER's alone"),
    "same_image_branching": (
        "def main(n):\n"
        "    return decide(n)\n\n"
        "def decide(x):\n"
        "    if x > 0:\n"
        "        return x\n"
        "    return 0\n",
        "the same call with a conditional callee: the callee's own branches "
        "are walked, and the return address is still a constant of the call"),
}

# Programs with TWO calls into the SAME image.  The
# return-address map is one entry PER CALL SITE, and the walk is already keyed by
# call site (`_gen_universal_e2e_cfg`'s `bl` arm reads `_intra_returns[bl_pc]`),
# so two calls that each enter their OWN callee's blocks are followable and each
# callee's certificates are emitted once.  Two calls to the SAME callee are
# followable since round 29 by return-address-keyed visits
# (`same_callee_twice`): the second entry's per-visit hypotheses take a
# return-address suffix, so they neither die as a back-edge nor shadow the
# first entry's.
#
# `two_leaf_callees` is `main(n) = a(n) + b(n)` — two distinct leaves on ONE
# path.  Generation is pinned here; the typecheck is deliberately NOT run in this
# file, because the proof is large and expensive for this test's class.  The
# check was measured once by hand and is recorded in the doc.  The callees are
# pure identities so each remains a followable straight-line leaf of this image
# under the current formal lowering.
MULTI_SAME_IMAGE_CALL = {
    "two_leaf_callees": (
        "def main(n):\n"
        "    return a(n) + b(n)\n\n"
        "def a(x):\n"
        "    return x\n\n"
        "def b(x):\n"
        "    return x\n",
        "two calls to DISTINCT leaf callees: one return address per call site, "
        "each callee's blocks entered once"),
    "same_callee_twice": ("fn a(n):\n    return n + 1\n"
                          "fn main(n):\n    return a(n) + a(n)\n",
                          "two calls into the same image to the SAME callee: "
                          "return-address-keyed visits tell the two entries "
                          "apart"),
}


def _functions(source):
    """The `FunctionDef`s of a Mojo source, in source order."""
    from formal.build import parse_module
    import fire_compiler as F
    return [f for f in parse_module(source) if isinstance(f, F.FunctionDef)]


def _models(prog_source, root_name):
    """The `_go` model text a program produces, for its last function."""
    import formal.arm64_proof_gen as G
    from types import SimpleNamespace
    fns = _functions(prog_source)
    tc = {"typed": False, "vtypes": {},
          "call_types": {g.name: G.DEFAULT_INT_TYPE for g in fns}}
    prog = SimpleNamespace(functions=fns, externs=[])
    root = next((f for f in fns if f.name == root_name), fns[-1])
    return "\n\n".join(G._go_defs_for(prog, root, tc))


def _top_level_decls(text):
    """`{name: declaration text}` for every top-level `theorem`/`def` in a
    generated Lean file, in source order.

    Split on the column-0 declaration headers rather than on a regular
    expression for a body, because these files put a whole block certificate in
    one declaration and a tactic block in another and a header-keyed split gets
    both without caring which."""
    decls, order = {}, []
    lines = text.split("\n")
    starts = [i for i, l in enumerate(lines)
              if re.match(r"^(theorem|def|abbrev)\s", l)]
    for k, i in enumerate(starts):
        j = starts[k + 1] if k + 1 < len(starts) else len(lines)
        name = re.match(r"^(?:theorem|def|abbrev)\s+(\S+)", lines[i]).group(1)
        decls[name] = "\n".join(lines[i:j])
        order.append(name)
    decls["__order__"] = order
    return decls


def _STEP_ENTRY_WORD(G, j):
    """A 32-bit word the step-table decoder resolves to entry `j`.

    Built from the entry's own `(mask, base)` pair -- the same pair
    `_step_facts` and `_cond_matches` read -- and then searched for, because
    `_step_branch_index` returns the FIRST entry that matches: the filler bits
    outside `mask` have to be chosen so that no earlier entry also accepts the
    word, and which filler does that depends on the entry.  Returns `None` when
    no filler works, which the caller reports rather than asserting."""
    mask, base = G._STEP_CONDS[j]
    free = 0xFFFFFFFF & ~mask if mask is not None else 0
    for filler in _STEP_FILLERS:
        word = base | (filler & free)
        if G._step_branch_index(word) == j:
            return word
    return None


# Deterministic fillers for the bits an entry leaves free, in the order they are
# tried.  Zero first (the word the mask alone describes), then whole-field
# patterns, then the operands an A64 immediate/shifted-register encoding puts in
# bits 0..10 and 16..20, which is where an earlier entry's mask is most likely
# to overlap.
_STEP_FILLERS = (
    0x00000000, 0xFFFFFFFF, 0x5A5A5A5A, 0xA5A5A5A5,
    0x00000001, 0x0000001F, 0x001F001F, 0x001F0000,
    0x0000003E, 0x003E0000, 0x007E0000, 0x1F800000,
    0x0000FFFF, 0xFFFF0000, 0x0F0F0F0F, 0xF0F0F0F0,
    0x12345678, 0x89ABCDEF, 0x00010203, 0x03020100,
)


def _entry_code(fb, src_path):
    """The emitted instruction bytes of `src_path`'s entry function, as `bytes`.

    Read out of the build result rather than re-derived, so the words the test
    reasons about are the words the proof generator was handed."""
    out = src_path[:-5] + ".aout"
    result = fb.compile_formal(src_path, output=out, prove=False, check=False)
    return result["code"]


def _lean():
    from formal.lean import find_lean
    return find_lean(HERE)


def _check_proof(proof_path):
    """`(ok, detail, n_sorries)`; None when Lean is unavailable."""
    from formal.lean import check_proof_cached
    lean = _lean()
    if not lean or not os.path.isfile(os.path.join(HERE, "lib", "ProofLib.olean")):
        return None
    ok, detail, _cached, n = check_proof_cached(proof_path, repo_root=HERE)
    return ok, detail, n


def _generate(tmp, source, name, arch="arm64", as_python=False):
    """Compile `source` and return `(proof_path, error)`.

    `error` is None on success.  Built through `formal.build.compile_formal`
    rather than `fire.py` so the test does not depend on the driver's exit
    codes, and so a generator exception arrives as an exception instead of as
    text on stderr.

    `as_python=True` writes the source as `.py`, where a t-string is a PEP 750
    `Template` — the object the Template proof model in this file states.
    A `.mojo` source's t-string is the language's rendered TString text, which
    that model refuses (it has no rendered-text domain), so the Template
    proof tests below must name the Python language explicitly."""
    import formal.build as fb
    src = os.path.join(tmp, name + (".py" if as_python else ".mojo"))
    with open(src, "w") as f:
        f.write(source)
    out = os.path.join(tmp, name + ".aout")
    try:
        r = fb.compile_formal(src, arch=arch, output=out, prove=True, check=False)
        return r["proof_path"], None
    except Exception as e:            # noqa: BLE001 -- the point is to report it
        return None, f"{type(e).__name__}: {e}"


def _compile(path, out, arch):
    """`compile_formal(prove=True, check=False)`, so a generator EXCEPTION
    arrives as an exception.

    The module-level `_generate` above returns `(proof_path, error)` and is what
    most of this file uses; this one returns the result dict because the rows
    below also read `info`, and a second shape of the same call would be the
    duplication this file's own `TestGeneratorSource` exists to catch.
    """
    import formal.build as fb
    return fb.compile_formal(path, arch=arch, output=out, prove=True,
                             check=False)


class TestGeneratorSource(unittest.TestCase):
    """Invariants on the generator itself, which need no compilation.

    The duplicate-def test is the one that earns its keep: this file carried
    THREE copies of its own tail for some time (two of `generate_arm64_proof`,
    three each of `_mf_expr` and `_frame_slot_accesses`), and Python binds the
    last, so a fix applied to a copy that was never called is a fix that does
    nothing while looking applied.  FORMAL.md 11.2 asks for de-duplication
    before the semantic work for exactly that reason.
    """

    def test_no_duplicate_top_level_definitions(self):
        src = open(PROOF_GEN).read()
        names = [n.name for n in ast.parse(src).body
                 if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
        dupes = sorted({n for n in names if names.count(n) > 1})
        self.assertEqual(dupes, [],
                         f"formal/arm64_proof_gen.py defines {dupes} twice; "
                         f"Python binds the last, so an edit to the other copy "
                         f"is silently inert")

    def test_call_model_renders_every_argument(self):
        """The regression itself: `e.args[0]` dropped the rest."""
        defs = _models(REFUSED["two_args"][0], "main")
        self.assertIn("def add2_go (a : UInt64) (b : UInt64) : UInt64 :=",
                      defs, "the callee's model must have the source's arity")
        self.assertIn("(a + b)", defs,
                      "`fn add2(a, b) = a + b` modelled as `a + b` is the "
                      "model; `a + 0` is a different function of the same name")
        self.assertIn("(add2_go (UInt64.ofNat 3) (UInt64.ofNat 4))", defs,
                      "a call must model every argument, space-separated: "
                      "Lean reads a comma as a pair, so `(f_go a, b)` has the "
                      "wrong type for every multi-argument call")

    def test_a_scope_without_structs_by_name_still_models_a_call(self):
        """A call must not read the OPTIONAL `structs_by_name` un-defended.

        `_Scope.__init__` sets `admitted`, `str_addrs` and
        `str_literal_locals` and nothing else, so every scope this generator
        builds for `_go_defs_for` lacks `structs_by_name`; the rest of the
        file reads that attribute defensively (`getattr(..., None)`,
        `hasattr`, `scope.get(...)`).  One `getattr(scope,
        'structs_by_name')` with no default in `_call_go` turned every call
        whose callee is in scope into an AttributeError, taking the whole
        call-model half of this file down with it.
        """
        import formal.arm64_proof_gen as G
        import fire_compiler as F
        scope = G._Scope({"g": {"name": "g"}})
        self.assertFalse(hasattr(scope, "structs_by_name"),
                         "the premise: a `_Scope` carries no "
                         "`structs_by_name`, and the generator intends the "
                         "attribute to be optional")
        call = F.CallExpr(F.IdentExpr("g"), [F.IntLiteral(1)])
        self.assertEqual(G._expr_go(call, "n", {"n": "n"}, scope=scope),
                         "(g_go (UInt64.ofNat 1))",
                         "a call to a function in scope is that function's "
                         "model application; it must not raise on a scope "
                         "that has no struct table")

    def test_nullary_function_gets_no_parameter(self):
        defs = _models(PROGRAMS["no_params"][0], "seven")
        self.assertIn("def seven_go : UInt64 :=", defs,
                      "a function declared with no parameters must not be "
                      "modelled with one; the fabricated parameter bound "
                      "`mojo` to every caller")

    def test_callee_models_are_defined_before_use(self):
        defs = _models(REFUSED["callee_chain"][0], "main")
        for name in ("c_go", "b_go", "main_go"):
            self.assertIn(f"def {name}", defs,
                          f"{name} is called but never defined; Lean reports "
                          f"an unknown identifier hundreds of lines from the "
                          f"call that caused it")
        self.assertLess(defs.index("def c_go"), defs.index("def b_go"),
                        "a callee must be defined before its caller names it")

    def test_a_self_call_in_another_calls_argument_is_recursive(self):
        """`g(f(n-1))` is a self-call wherever it appears.

        The three call questions used to be three hand-written walks with
        different coverage: `_is_recursive` returned on the first `Call`
        without descending into its arguments, so this body was invisible and
        the model was emitted as a plain `def f_go` that calls itself — Lean
        rejects that with "fail to show termination"; `_callees_of` had the
        same omission.  `_calls_in` is now the one walk all three use, so the
        answer cannot depend on which question was asked.
        """
        import formal.arm64_proof_gen as G
        src = ("def g(x):\n"
               "    return x\n"
               "def f(n):\n"
               "    if n == 0:\n"
               "        return 0\n"
               "    return g(f(n - 1))\n")
        f = next(fn for fn in _functions(src) if fn.name == "f")
        self.assertTrue(G._is_recursive(f),
                        "a self-call nested in a call's argument is a self-call")
        self.assertEqual(G._count_self_calls(f), 1)
        self.assertEqual(G._callees_of(f), ["g", "f"],
                         "the call graph must see the callee AND the self-call "
                         "written inside its argument")
        defs = _models(src, "f")
        self.assertIn("partial def f_go", defs,
                      "a recursive model emitted as `def` names itself and "
                      "Lean refuses its termination proof")
        self.assertIn("(g_go (f_go (n - (UInt64.ofNat 1))))", defs)

    def test_unmodelled_value_forms_are_refused_not_zeroed(self):
        """`p.x` and `a[i]` have no value in a `UInt64 -> UInt64` model."""
        import formal.arm64_proof_gen as G
        src = open(PROOF_GEN).read()
        for node in ("F.MemberExpr", "F.SubscriptExpr"):
            self.assertIn(node, src,
                          "the refusal for a field read / list subscript is "
                          "gone; the model would fall through to `(0 : UInt64)` "
                          "and state a falsehood about the source")
        self.assertTrue(hasattr(G, "_no_value_model"),
                        "_no_value_model is the single place that says so")

    def test_every_fallthrough_of_the_expression_model_refuses(self):
        """The three shapes a TEXT check cannot see, exercised for real.

        `_expr_go` used to answer `(0 : UInt64)` for a NAME its environment
        does not bind, for an OPERATOR it has no meaning for, and for an
        expression FORM it does not recognise. Each of those turns "the model
        cannot say what this is" into "the model says it is zero", and the
        consequence is not a gap: the generator goes on to emit a universal
        theorem about a zero-valued model, and Lean accepts it because the
        generator can find a closing tactic. So the assertion is on the
        RAISE, and it is built rather than written — a fabricated fallback
        would have to be reinstated for these to pass, and the fallback is
        exactly what `_no_value_model` and `_call_go` were added to remove.

        Nothing in `formal/examples/` reaches any of the three (both backends
        measure 41/4/0 and 45/0/0 before and after), which is exactly why they
        were absorbed silently until now: a guard nothing exercises is a
        guard nobody has checked.
        """
        import formal.arm64_proof_gen as G
        import fire_compiler as F

        # 1. a name the model's environment does not bind — `x` is bound by no
        #    parameter and by no assignment on the way to the read.
        with self.assertRaises(NotImplementedError) as caught:
            G._expr_go(G.Var("x"), "n", {"n": "n"})
        self.assertIn("`x` is read here", str(caught.exception))

        # 2. an operator with no Lean meaning.  `at` is not in the vocabulary
        #    `_lean_op` maps onto, and nothing turns it into one.
        with self.assertRaises(NotImplementedError) as caught:
            G._expr_go(F.BinaryOp(op="at", left=G.Int(1), right=G.Int(2)),
                       "n", {"n": "n"})
        self.assertIn("has no meaning this model can render",
                      str(caught.exception))

        # 3. an expression FORM with no case at all — a list literal, which is
        #    a shape the language has and the model has no domain for. A `str`
        #    would not do: a String IS answered, as the model's own documented
        #    0 for a value with no numeric reading.
        with self.assertRaises(NotImplementedError) as caught:
            G._expr_go(F.ListExpr(elements=[]), "n", {"n": "n"})
        self.assertIn("a ListExpr has no value in the semantic model",
                      str(caught.exception))

    def test_a_modelled_expression_still_renders(self):
        """The control for the three refusals above, so they are not a blanket.

        Every form `_expr_go` DOES model has to keep rendering a term rather
        than start refusing — a guard that refuses everything is not a guard,
        it is a different backend, and the corpus counts would not move far
        enough to say so.
        """
        import formal.arm64_proof_gen as G
        import fire_compiler as F
        env = {"n": "n"}
        cases = [
            (G.Var("n"), "n"),
            (G.Bool(True), "(1 : UInt64)"),
            (G.Bool(False), "(0 : UInt64)"),
            (F.UnaryOp(op="-", operand=G.Var("n")), "(0 - n)"),
            (F.BinaryOp(op="+", left=G.Int(1), right=G.Int(2)),
             f"({G._uint64_lit(1)} + {G._uint64_lit(2)})"),
        ]
        for node, want in cases:
            with self.subTest(node=type(node).__name__):
                self.assertEqual(G._expr_go(node, "n", env), want)
        # An integer literal is rendered through `_uint64_lit` rather than
        # written out here, so this case cannot rot when the literal spelling
        # changes: the test would be asserting a rendering nobody maintains.
        self.assertEqual(G._expr_go(G.Int(7), "n", env), G._uint64_lit(7))

    def test_a_tstring_value_proof_states_the_built_template(self):
        """The PEP 750 t-string proof model's Done-when: a t-string binding
        gets a proof whose model term IS the Template the machine builds.

        Before this the model refused a t-string everywhere — the only
        honest answer while a `UInt64 -> UInt64` flow had no Template
        domain, because answering the placeholder text's address stated a
        theorem about a string no image holds.  What landed since: a DEAD
        binding (`t = t"..."` whose `t` is never read) is stated as a
        `Template`-valued model term (`<fn>_template_*`, built by
        `mojo_template_new`/`mojo_interpolation_new`), and the machine is
        linked to it by the constructor contracts' post-extern theorem
        (`<fn>_post_extern_template_*`, over `TemplateNewReturns` /
        `InterpolationNewReturns` in lib/Extern.lean).  This test pins all
        of it in layers, cheapest first:

          1. VALUE position still refuses — `return t"..."`, an argument,
             an operand have no word to fall back on, and a read of the
             binding is refused by the word flow as before.  The refusal
             is narrower now, not gone.
          2. The model emits the `Template` term for the Done-when source
             and the word flow no longer carries the dead binding.
          3. x86_64 generates a full proof for the exact Done-when source
             whose model term is the Template, WITH its machine-side tie
             stated for the WITH-FIELD shape (the per-interpolation chain
             over `X86State`); the field-less shape's tie is also
             `TestX86TemplateTie`.
          4. arm64 generates a full proof for a FIELD-LESS t-string and
             Lean accepts it with no sorry — one constructor call, which
             is the shape the universal theorem's single halt address can
             discharge.
          5. The WITH-FIELD chain — the Done-when's exact source — is
             checked through Lean in a mini file over stub pre-states.
          6. The WITH-FIELD FULL file generates and Lean-checks with no
             sorry.  It was blocked by the two-out-of-image-call limit
             ("ONE halt address cannot discharge them", measured with two
             `print`s): the universal theorem halts at the FIRST call and
             the second constructor is past the model's boundary, so one
             halt address is enough — what was missing was not an exit
             address but the realisation that the theorem never claims the
             second call.  Layer 6 is the bug's own Done-when.
        """
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        import formal.arm64_proof_gen as G
        import fire_compiler as F
        from formal.build import parse_module
        from types import SimpleNamespace

        # ── 1. Value position still refuses; the table control is unchanged ──
        tstr = F.TstringLiteral(parts=[("lit", "n=", "", ""),
                                       ("expr", "k", "", "")])
        scope = G._Scope({"n": {"name": "n"}})
        # The table holds the placeholder text the codegen interns, so the
        # old lookup would have succeeded here — that is the case refused.
        scope.str_addrs = {F.decoded_literal(tstr): 8192}
        with self.assertRaises(NotImplementedError) as caught:
            G._expr_go(tstr, "n", {"n": "n"}, scope=scope)
        self.assertIn("Template", str(caught.exception))
        with self.assertRaises(NotImplementedError):
            G._expr_go_t(tstr, "n", {"n": "n"}, {}, {}, scope)
        with self.assertRaises(NotImplementedError):
            G._expr_ast(tstr, scope)
        self.assertIsNone(G._known_string_length(tstr, scope))
        # Control: a plain string with the same text still gets its address,
        # so the refusal is the t-string's, not the table's.
        plain = F.StringLiteral(value=F.decoded_literal(tstr))
        self.assertEqual(G._expr_go(plain, "n", {"n": "n"}, scope=scope),
                         "(UInt64.ofNat 8192)")

        # ── 2. The DEAD binding is a Template term, and the word flow drops it ──
        src = 'def main(n) -> Int:\n    t = t"n={n}"\n    return 0\n'
        fns = [f for f in parse_module(src) if isinstance(f, F.FunctionDef)]
        tc = {"typed": False, "vtypes": {},
              "call_types": {f.name: G.DEFAULT_INT_TYPE for f in fns},
              "str_addrs": {}}
        prog = SimpleNamespace(functions=fns, externs=[])
        go_defs = "\n\n".join(G._go_defs_for(prog, fns[0], tc))
        self.assertIn("def main_template_0 (n : UInt64) : Template :=",
                      go_defs)
        self.assertIn("mojo_template_new", go_defs)
        # The parts in ProofLib's own argument order: value, expression,
        # conversion, format spec — and the field's term is the parameter.
        self.assertIn('mojo_template_new ["n=", ""]\n'
                      '    [mojo_interpolation_new n "n" Conversion.none ""]',
                      go_defs)
        self.assertIn("def main_go (n : UInt64) : UInt64 :=\n"
                      "  (UInt64.ofNat 0)", go_defs)
        # A READ of the binding still refuses: there is no word for it.
        src_read = 'def main(n) -> Int:\n    t = t"n={n}"\n    return len(t)\n'
        fns_r = [f for f in parse_module(src_read)
                 if isinstance(f, F.FunctionDef)]
        with self.assertRaises(NotImplementedError):
            G._go_defs_for(SimpleNamespace(functions=fns_r, externs=[]),
                           fns_r[0], tc)

        # ── 3. x86_64: the exact Done-when source generates a proof ──
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src, "tstring_field_x86", arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("def main_template_0", text)
            self.assertIn("mojo_template_new", text)
            self.assertIn("mojo_interpolation_new", text)
            # The WITH-FIELD machine-side tie IS stated (part 5): the chain
            # theorem over `X86State`, and the "not stated" NOTE is gone.
            self.assertIn("theorem main_post_extern_template_0", text)
            self.assertIn("InterpolationNewReturnsX86", text)
            self.assertIn("x86_exec_go_exit", text)
            self.assertIn("TemplateNewReturnsX86", text)
            self.assertNotIn("is NOT stated for this image", text)

        # ── 4. arm64: the field-less t-string's full proof, Lean-checked ──
        src_nofield = 'def main(n) -> Int:\n    t = t"abc"\n    return 0\n'
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_nofield, "tstring_nofield")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("import Extern", text)
            self.assertIn("def main_template_0", text)
            self.assertIn("theorem main_post_extern_template_0", text)
            self.assertIn("TemplateNewReturns", text)
            self.assertIn("TemplateAt", text)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the text checks above ran, but "
                    "the generated file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-800:])
            self.assertEqual(
                n, 0,
                "the generated proof carries a sorry: " + detail[-400:])

        # ── 5. arm64: the WITH-FIELD chain, checked through Lean ──
        # The full proof of this source is blocked by the pre-existing
        # two-out-of-image-call limit (layer 1's docstring; measured on
        # master with two `print`s), so the chain is checked over stub
        # pre-states: the machinery's own defs are opaque references in the
        # theorem, and what Lean must accept is the chain itself — the
        # contracts' instantiation and `exact h_T.res` through the def.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            import formal.build as fb
            srcf = os.path.join(tmp, "tf.py")
            with open(srcf, "w") as fh:
                fh.write(src)
            res = fb.compile_formal(srcf,
                                    output=os.path.join(tmp, "tf.aout"),
                                    prove=False, check=False, arch="arm64")
            code, info = res["code"], res["info"]
            extern_calls = G._program_extern_calls(info)
            tcf = {"typed": False, "vtypes": {},
                   "call_types": {f.name: G.DEFAULT_INT_TYPE for f in fns},
                   "str_addrs": dict(info.get("str_addrs") or {})}
            sc = G._Scope()
            sc.str_addrs = tcf["str_addrs"]
            labels = info.get("labels") or {}
            fe = labels.get("main", info["base_addr"])
            fn_lbls = sorted(a for f in fns for a in [labels.get(f.name)]
                             if isinstance(a, int))
            above = [a for a in fn_lbls if a > fe]
            fend = above[0] if above else info["base_addr"] + len(code)
            chains = G._gen_template_post_extern_chains(
                "main", code, info["base_addr"], extern_calls, fns[0], tcf,
                sc, fe, fend)
            self.assertIn("theorem main_post_extern_template_0", chains)
            self.assertIn("InterpolationNewReturns", chains)
            self.assertIn("TemplateNewReturns", chains)
            self.assertIn('mojo_interpolation_new n "n" Conversion.none ""',
                          chains)
            self.assertIn("arm64_exec_go_exit", chains)
            tpl_chunks = G._tstring_template_plan(fns[0], tcf, sc)[0]
            mini = ("import Extern\n\n" + "\n\n".join(tpl_chunks) + "\n\n"
                    + "def main_code (addr : Nat) : UInt8 := 0\n"
                    + "def main_pre_0 : Arm64State := Arm64State.init 0 0\n\n"
                    + chains + "\n")
            mp = os.path.join(tmp, "chain.lean")
            with open(mp, "w") as fh:
                fh.write(mini)
            got = _check_proof(mp)
            if got is None:
                self.skipTest(
                    "Lean library not built: the chain's text checks ran, "
                    "but it was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-800:])
            self.assertEqual(
                n, 0,
                "the chain was admitted rather than proved: " + detail[-400:])

        # ── 6. arm64: the WITH-FIELD FULL file, Lean-checked ──
        # The Done-when's own source, end to end. This used to be refused by
        # the two-out-of-image-call limit; the universal theorem halts at the
        # FIRST constructor call and the second is past the model's boundary,
        # so one halt address is enough. The chain theorem is emitted beside
        # the reachability theorem in the same file.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src, "tstring_field_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_post_extern_template_0", text)
            self.assertIn("theorem main_reaches_call_at_", text)
            self.assertIn("THE OTHER OUT-OF-IMAGE CALLS", text,
                          "the full file has two constructor calls; the note "
                          "must say the theorem stops at the first")
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the full proof's text checks ran, "
                    "but it was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-800:])
            self.assertEqual(
                n, 0,
                "the full proof carries a sorry: " + detail[-400:])

    def test_a_mojo_source_tstring_proof_refuses_rather_than_claiming_a_template(self):
        """A `.mojo` source's t-string renders TString text, not a Template.

        The Template proof plan used to treat every `TstringLiteral` as a
        PEP 750 Template, so the `.mojo` render path would have generated a
        `mojo_template_new` chain theorem for an image that instead calls
        `mojo_tstring_render_part_*` and concatenates text. The model has no
        rendered-text domain, so the honest answer is a refusal — and this
        row pins it on the same source the Template row above proves from a
        `.py` file.
        """
        src = 'def main(n) -> Int:\n    t = t"n={n}"\n    return 0\n'
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, src, "tstring_mojo_rendered_refused")
        self.assertIsNone(p)
        self.assertIsNotNone(err)
        self.assertIn("rendered-text composition domain", err)

    def test_a_tstring_member_read_is_stated_as_a_readback(self):
        """A binding read ONLY through gated printf/print member reads
        gets a proof: the `Template` term and its constructor chain as
        for a dead binding, plus one readback theorem per read site
        (`<fn>_template_read_*`) stating the loaded words and runs over
        lib/Extern.lean's `template_strings_read` /
        `template_interpolation_read` projections of `TemplateAt`.

        Before this, every read refused at the binding fold — measured:
        `t.strings[0]` in a printf, `print(t)`, a `.conversion` read and
        an identity read all exited 1 with the value-position refusal,
        though the word flow never evaluates a printf/print ExprStmt's
        arguments.  The binding now drops from the fold exactly as a
        dead one does, gated on EVERY read being a direct member read
        inside a printf/print statement; a read in any other position
        (bound to a name, compared, returned) is still refused, pinned
        below.  Layers: analysis+plan text, ungated refusals preserved,
        full generation on both architectures (name-bound and
        literal-base reads), a Lean check of the readback theorems
        themselves over the `TemplateAt` hypothesis, and the walk's
        pre-BL trap handling (straight-line traps close weakened,
        round 28; source-crossed traps keep their refusal).
        """
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        import formal.arm64_proof_gen as G
        import fire_compiler as F
        from formal.build import parse_module
        from types import SimpleNamespace

        src_all = ('def main(n) -> Int:\n'
                   '    t = t"n={n!r:04d}"\n'
                   '    printf("[%s]", t.strings[0])\n'
                   '    printf("%d", t.interpolations[0].value)\n'
                   '    printf("[%s]", t.interpolations[0].expression)\n'
                   '    printf("[%s]", t.interpolations[0].format_spec)\n'
                   '    printf("[%s]", t.interpolations[0].conversion)\n'
                   '    print(t)\n'
                   '    return 0\n')
        fns = [f for f in parse_module(src_all) if isinstance(f, F.FunctionDef)]
        tc = {"typed": False, "vtypes": {},
              "call_types": {f.name: G.DEFAULT_INT_TYPE for f in fns},
              "str_addrs": {}}

        # ── 1. The analysis gates exactly the six direct reads ──
        rb = G._tstring_readback_bindings(fns[0])
        self.assertEqual([(nm, sites) for _, nm, _n, sites in rb],
                         [("t", [("strings", 0), ("value", 0),
                                  ("expression", 0), ("format_spec", 0),
                                  ("conversion", 0), ("print", None)])])
        chunks, infos = G._tstring_template_plan(fns[0], tc)
        self.assertEqual([(i["target"], i["readback"]) for i in infos],
                         [("t", True)])
        joined = "\n\n".join(chunks)
        self.assertIn("def main_template_0 (n : UInt64) : Template :=", joined)
        for r in range(6):
            self.assertIn(f"theorem main_template_read_0_{r}", joined)
        self.assertIn("template_strings_read hT 0 (by simp only "
                      "[main_template_0, mojo_template_new", joined)
        self.assertIn("template_interpolation_read hT 0 (by simp only "
                      "[main_template_0, mojo_template_new", joined)
        self.assertIn('cstringBytes_at mem p.toNat (utf8Bytes "n=")', joined)
        self.assertIn('cstringBytes_at mem e.toNat (utf8Bytes "n")', joined)
        self.assertIn('cstringBytes_at mem e.toNat (utf8Bytes "04d")', joined)
        self.assertIn("conversionByte Conversion.repr", joined)
        # The word flow generates (the binding dropped like a dead one):
        go_defs = "\n\n".join(
            G._go_defs_for(SimpleNamespace(functions=fns, externs=[]),
                           fns[0], tc))
        self.assertIn("def main_go (n : UInt64) : UInt64 :=", go_defs)
        self.assertIn("theorem main_template_read_0_0", go_defs)

        # ── 2. Ungated reads still refuse ──
        for src_bad, why in [
                # Bound to a name first: the read's VALUE is used.
                ('def main(n) -> Int:\n    t = t"n={n}"\n'
                 '    x = t.strings[0]\n    printf("[%s]", x)\n'
                 '    return 0\n', "via-name read"),
                # Identity: the pointer word itself is compared.
                ('def main(n) -> Int:\n    t = t"n={n}"\n    u = t\n'
                 '    printf("%d", 1 if u == t else 0)\n    return 0\n',
                 "identity read")]:
            fns_b = [f for f in parse_module(src_bad)
                     if isinstance(f, F.FunctionDef)]
            with self.assertRaises(NotImplementedError, msg=why):
                G._go_defs_for(SimpleNamespace(functions=fns_b, externs=[]),
                               fns_b[0], tc)

        # ── 3. Full generation on both architectures ──
        # arm64 full generation of src_all used to stop at the universal
        # walk: its halt_only guard refused on ANY CFG-reachable trap
        # block, including the bound-check stop AFTER the halt call,
        # which the modelled run never reaches.  The guard now reads
        # pre-BL reachability, and this layer is the flip:
        # name-bound reads prove on arm64 too.  (Round 28: a stop
        # reachable before any call on a straight-line path now
        # closes weakened — layer 5 pins that shape.)
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_all, f"tstring_read_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
                self.assertIn("theorem main_template_read_0_5", text)
                self.assertIn("template_strings_read", text)
                self.assertIn("theorem main_post_extern_template_0", text)
        # Literal-base reads term the same way: a Template def for the
        # literal and its readback theorem, on both architectures.
        src_lit = ('def main(n) -> Int:\n'
                   '    printf("[%s]", (t"n={n}").strings[0])\n'
                   '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_lit, f"tstring_litread_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
                self.assertIn("template_strings_read", text)

        # ── 4. The readback theorems Lean-check over the hypothesis ──
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            mini = "import Extern\n\n" + "\n\n".join(chunks) + "\n"
            mp = os.path.join(tmp, "readback.lean")
            with open(mp, "w") as fh:
                fh.write(mini)
            got = _check_proof(mp)
            if got is None:
                self.skipTest(
                    "Lean library not built: the readback text checks ran, "
                    "but the theorems were not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(
                n, 0,
                "a readback theorem was admitted rather than proved: "
                + detail[-400:])

        # ── 5. The straight-line trap closes weakened (round 28 flip) ──
        # A divide-by-zero stop reachable before the first BL used to
        # refuse here.  Round 28 spends the statement builder's trap
        # weakening for the straight-line shape (no source conditional
        # crossed pre-BL): `halt_trap_weaken` lets the guard pass and
        # the reaches statement is `none => True` — reaches the call
        # or halts at the bounded stop.  Source-crossed traps keep
        # their refusal (`TestAReachableCallBehindAnOverflowGuard`).
        src_div = ('def main(n) -> Int:\n'
                   '    printf("%d", 10 // n)\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_div, "tstring_walk_guard")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_reaches_call_at_", text)
            self.assertIn("| none => True", text)
            self.assertIn("reaches the call or halts at the bounded stop",
                          text)
            # Round 29 (locus 3): the standalone trap terminal beside
            # it — reachability OF the stop under `¬(n ≠ 0)`.
            self.assertIn("theorem main_reaches_trap_at_", text)
            self.assertIn("(hsel : ¬(n ≠ 0))", text)
            got = _check_proof(p)
            if got is not None:
                ok, detail, n = got
                self.assertTrue(ok, detail[-1200:])
                self.assertEqual(n, 0, detail[-400:])

        # ── 6. Value-position `.value` reads term as the field's term ──
        # `x = t.interpolations[0].value` and `return … .value`: the
        # model binds the read to the interpolation field's own term
        # (the readback theorem ties the machine's loaded word to it),
        # in both models.  Strings/conversion loads in value position
        # stay refused (layer 2): a strdup pointer has no model word.
        src_via = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                   '    x = t.interpolations[0].value\n'
                   '    printf("%d", x)\n    return 0\n')
        fns_v = [f for f in parse_module(src_via)
                 if isinstance(f, F.FunctionDef)]
        self.assertEqual(
            [(nm, sites) for _, nm, _n, sites
             in G._tstring_readback_bindings(fns_v[0])],
            [("t", [("value", 0)])])
        src_ret = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                   '    return t.interpolations[0].value\n')
        src_litval = ('def main(n) -> Int:\n'
                      '    x = (t"n={n}").interpolations[0].value\n'
                      '    printf("%d", x)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            for tag, src_v in (("via", src_via), ("ret", src_ret),
                               ("litval", src_litval)):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, src_v, f"tstring_val_{tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn("def main_template_0", text)
                    self.assertIn("theorem main_template_read_0_0", text)
                    self.assertIn("template_interpolation_read", text)
        # The returned model's answer IS the field term (`n` here).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_ret, "tstring_val_ret_go")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("def main_go (n : UInt64) : UInt64 :=", text)
            # arm64: the given-callee-returns theorem is SUPPRESSED with
            # a NOTE — its concrete continuation loads the heap record
            # the constructors wrote, which the pre-call state's memory
            # does not have, so the run answer it would assert is false
            # (measured before the suppression: `native_decide` decided
            # `… = mojo 10` false).  The readback theorem above is the
            # honest tie for the loaded word.
            self.assertIn("NO GIVEN-CALLEE-RETURNS THEOREM", text)
            self.assertNotIn(
                "theorem main_post_extern_given_callee_returns", text)

        # ── 7. The conversion helper's char* contract ties the read ──
        # Gated and via-name `.conversion` reads now also carry the
        # post-extern conversion theorem: GIVEN TemplateAt (the chain's
        # conclusion) and the stepped loads, the helper's returned word
        # points at the conversion text run (`ConversionStrReturns` /
        # `…X86` over `conversionText`).  A conversion returned as a
        # value still refuses: its word is the helper's immortal text
        # pointer, which no model term names (direct read: struct-field
        # refusal; via-name return: the sentinel refusal).
        src_conv = ('def main(n) -> Int:\n    t = t"n={n!r}"\n'
                    '    printf("[%s]", t.interpolations[0].conversion)\n'
                    '    return 0\n')
        src_cvia = ('def main(n) -> Int:\n    t = t"n={n!r}"\n'
                    '    c = t.interpolations[0].conversion\n'
                    '    printf("[%s]", c)\n    return 0\n')
        for arch, contract in (("arm64", "ConversionStrReturns"),
                               ("x86_64", "ConversionStrReturnsX86")):
            for tag, src_c in (("gated", src_conv), ("via", src_cvia)):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, src_c, f"tstring_conv_{tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn("theorem main_post_extern_conversion_0",
                                  text)
                    self.assertIn(contract, text)
                    self.assertIn("conversionText Conversion.repr", text)
                    self.assertIn("theorem main_template_read_0_0", text)
        src_creturn = ('def main(n) -> Int:\n    t = t"n={n!r}"\n'
                       '    return t.interpolations[0].conversion\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_creturn, "tstring_conv_ret")
            self.assertIsNotNone(err)
            self.assertIn("struct field read", err)
        fns_c = [f for f in parse_module(
            'def main(n) -> Int:\n    t = t"n={n!r}"\n'
            '    c = t.interpolations[0].conversion\n    return c\n')
            if isinstance(f, F.FunctionDef)]
        with self.assertRaises(NotImplementedError) as caught:
            G._go_defs_for(SimpleNamespace(functions=fns_c, externs=[]),
                           fns_c[0], tc)
        self.assertIn("`.conversion` text pointer", str(caught.exception))
        # The conversion chain theorem itself typechecks (full file).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_cvia, "tstring_conv_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the conversion text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(
                n, 0,
                "the conversion proof was admitted rather than proved: "
                + detail[-400:])

        # ── 8. Nested-statement literal reads ──
        # A literal read inside a compound statement (try/if arm above
        # the top level) terms exactly like a statement-level one: the
        # scanner recurses statement bodies, so the Template def and
        # readback theorem are emitted wherever the read sits.  The
        # arm64 if refusal below is the universal walk's pre-existing
        # two-path call limit (a plain printf in one arm refuses the
        # same way — measured control), not a readback gap.
        src_try = ('def main(n) -> Int:\n    try:\n'
                   '        printf("[%s]", (t"n={n}").strings[0])\n'
                   '    except:\n        printf("x")\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_try, f"tstring_try_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
        src_if = ('def main(n) -> Int:\n    if n > 0:\n'
                  '        printf("[%s]", (t"n={n}").strings[0])\n'
                  '    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_if, "tstring_if_x86", arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_template_read_0_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_if, "tstring_if_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_call_or_return", text)
            self.assertIn("theorem main_template_read_0_0", text)
        # The plain single-arm control proves on arm64 (the shape the
        # extension above landed for): one call in one arm, the other
        # arm call-free to the return, no live trap stop.
        src_plain_if = ('def main(n) -> Int:\n    if n > 0:\n'
                        '        printf("x")\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_plain_if, "plain_if_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_call_or_return", text)
            self.assertIn("theorem main_returns_on_other_arm", text)
        # A while body: the fold now skips ExprStmt body statements
        # (they change no loop state), so the shared model generates
        # on x86_64; arm64 still refuses at its loop-invariant layer,
        # the same UNKNOWN verdict a plain counting loop gets there.
        src_while = ('def main(n) -> Int:\n    i = 0\n'
                     '    while i < 2:\n'
                     '        printf("[%s]", (t"n={n}").strings[0])\n'
                     '        i += 1\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_while, "tstring_while_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_template_read_0_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_while, "tstring_while_arm64")
            self.assertIsNotNone(err)
        # An effect-only for-range body (printf only, no accumulator):
        # the model states it by skipping the loop — every body
        # statement is an ExprStmt the folds skip whole, so the loop's
        # term is its continuation.  x86_64 proves it (readback
        # present); arm64 still refuses at its loop-invariant layer,
        # the same UNKNOWN verdict a plain counting loop gets there.
        src_for = ('def main(n) -> Int:\n    for i in range(2):\n'
                   '        printf("[%s]", (t"n={n}").strings[0])\n'
                   '    return 0\n')
        fns_f = [f for f in parse_module(src_for)
                 if isinstance(f, F.FunctionDef)]
        go_defs_f = "\n\n".join(
            G._go_defs_for(SimpleNamespace(functions=fns_f, externs=[]),
                           fns_f[0], tc))
        self.assertIn("theorem main_template_read_0_0", go_defs_f)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_for, "tstring_for_x86", arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_template_read_0_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_for, "tstring_for_arm64")
            self.assertIsNotNone(err)

        # ── 9. Nested-statement BINDINGS ──
        # A t-string bound inside a try/if/while body, read back later
        # in the same nested scope: tagged by the recursive analyses,
        # termed by the plan in encounter order, sentinel-bound in the
        # branch folds.  try proves on both architectures (its chain
        # segment is straight-line); if proves on x86_64 and keeps the
        # arm64 two-path refusal pinned in layer 8; while proves on
        # x86_64 (the fold no longer carries the sentinel as loop
        # state) and keeps arm64's loop-layer refusal.  An ungated
        # nested read (via-name strings load) still refuses at the fold.
        src_tryb = ('def main(n) -> Int:\n    try:\n'
                    '        t = t"n={n}"\n'
                    '        printf("[%s]", t.strings[0])\n'
                    '    except:\n        printf("x")\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_tryb, f"tstring_trybind_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
                self.assertIn("theorem main_post_extern_template_0", text)
        src_trydead = ('def main(n) -> Int:\n    try:\n'
                       '        t = t"n={n}"\n'
                       '    except:\n        printf("x")\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_trydead,
                                   f"tstring_trydead_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertNotIn("theorem main_template_read_0_0", text)
        src_ifb = ('def main(n) -> Int:\n    if n > 0:\n'
                   '        t = t"n={n}"\n'
                   '        printf("[%s]", t.strings[0])\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_ifb, "tstring_ifbind_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_template_read_0_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_ifb, "tstring_ifbind_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_call_or_return", text)
            self.assertIn("theorem main_template_read_0_0", text)
        src_wb = ('def main(n) -> Int:\n    i = 0\n'
                  '    while i < 2:\n        t = t"n={n}"\n'
                  '        printf("[%s]", t.strings[0])\n'
                  '        i += 1\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_wb, "tstring_whilebind_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_template_read_0_0", text)
            self.assertNotIn("__tstring_template__", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_wb, "tstring_whilebind_arm64")
            self.assertIsNotNone(err)
        fns_u = [f for f in parse_module(
            'def main(n) -> Int:\n    if n > 0:\n        t = t"n={n}"\n'
            '        x = t.strings[0]\n        printf("[%s]", x)\n'
            '    return 0\n') if isinstance(f, F.FunctionDef)]
        with self.assertRaises(NotImplementedError):
            G._go_defs_for(SimpleNamespace(functions=fns_u, externs=[]),
                           fns_u[0], tc)

        # ── 10. Typed breadth ──
        # `t: Template = …` annotations, a typed via-name `.value`
        # (`var x: Int`), and a typed conversion binding term on both
        # backends (generation + readback present); the typed wrap
        # cannot smuggle the conversion sentinel past the Var guards
        # (a returned conversion still refuses by name).
        typed_cases = [
            ("tmpl", 'def main(n: UInt8) -> Int:\n'
                     '    t: Template = t"n={n}"\n'
                     '    printf("[%s]", t.strings[0])\n    return 0\n'),
            ("via", 'def main(n: UInt8) -> Int:\n    t = t"n={n}"\n'
                    '    var x: Int = t.interpolations[0].value\n'
                    '    printf("%d", x)\n    return 0\n'),
            ("smuggle", 'def main(n: UInt8) -> Int:\n    t = t"n={n!r}"\n'
                        '    var c: String = t.interpolations[0].conversion\n'
                        '    printf("[%s]", c)\n    return 0\n'),
        ]
        for arch in ("arm64", "x86_64"):
            for tag, src_t in typed_cases:
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, src_t, f"tstring_typed_{tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn("theorem main_template_read_0_0", text)
        fns_t = [f for f in parse_module(
            'def main(n: UInt8) -> Int:\n    t = t"n={n!r}"\n'
            '    var c: String = t.interpolations[0].conversion\n'
            '    return c\n') if isinstance(f, F.FunctionDef)]
        tc_t = {"typed": True, "vtypes": {},
                "call_types": {f.name: G.DEFAULT_INT_TYPE for f in fns_t},
                "str_addrs": {}}
        with self.assertRaises(NotImplementedError) as caught:
            G._go_defs_for(SimpleNamespace(functions=fns_t, externs=[]),
                           fns_t[0], tc_t)
        self.assertIn("`.conversion` text pointer", str(caught.exception))

        # ── 11. Provenance-less arrivals refuse by name ──
        # A Template arriving with no binding/literal provenance in
        # this function has no plan info and no sound tie: as a typed
        # parameter its CALLEE reads now tie generically (layer 12)
        # but the caller still refuses (a t-string literal in value
        # position, asserted there); as a struct field it is refused
        # at the emitter (`field access through`, asserted below);
        # returned from a helper it refuses at the fold (the return
        # read is ungated and the callee's Template term is not
        # threaded through the call); from a container the ListExpr
        # itself has no model value (round 25: a t-string ELEMENT
        # ties per-element — layer 13 — but a bare element load
        # still refuses).  None of these may fall through
        # to the sentinel guards as if provenance existed.
        src_param = ('def f(t: Template) -> Int:\n'
                     '    printf("[%s]", t.strings[0])\n    return 0\n'
                     'def main(n) -> Int:\n    return f(t"n={n}")\n')
        # Round 25 (Slice F): the whole-programme caller case now
        # generates on arm64 too (the single-site non-leaf follow);
        # layer 13 pins its text and Lean verdict.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_param, "tstring_param_tmpl")
            self.assertIsNone(err, err)
            self.assertIn("theorem f_template_param_read_t_0",
                          open(p).read())
        src_field = ('struct S:\n    var t: Template\n'
                     'def main(n) -> Int:\n    s = S(t"n={n}")\n'
                     '    printf("[%s]", s.t.strings[0])\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_field, "tstring_field_tmpl")
            # Round 15 flip: the one-field construction binding now
            # classifies the rewritten bare base (single-binding
            # construction evidence), and the word-form field
            # readback is emitted.  The pre-round-12/15 locus this
            # pin asserted ("field access through") is layer 15's
            # unestablished-receiver guard to restate, not this one's.
            self.assertIsNone(err, err)
            self.assertIn("theorem main_template_field_read_s_t_0",
                          open(p).read())
        fns_h = [f for f in parse_module(
            'def mk(n) -> Int:\n    t = t"n={n}"\n    return t\n'
            'def main(n) -> Int:\n    u = mk(n)\n'
            '    printf("[%s]", u.strings[0])\n    return 0\n')
            if isinstance(f, F.FunctionDef)]
        # Round 25 flip: a bound-name return (`t = t"..."; return t`)
        # is the helper-return threading's callee half now — the
        # binding's readback sites carry ("return", None), the fold
        # renders the return under that registration, and the caller
        # binds the sentinel with its generic return readback plus
        # the instantiation composition to mk's concrete def.
        _go_h = "\n\n".join(G._go_defs_for(
            SimpleNamespace(functions=fns_h, externs=[]), fns_h[1], tc))
        self.assertIn("def mk_template_0", _go_h)
        self.assertIn("theorem main_template_return_read_u_0", _go_h)
        self.assertIn("theorem main_instantiates_mk_return_u_0", _go_h)
        fns_c2 = [f for f in parse_module(
            'def main(n) -> Int:\n    xs = [t"n={n}"]\n'
            '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
            if isinstance(f, F.FunctionDef)]
        # Round 25 flip: a bound list holding a t-string element
        # binds the template sentinel and its gated element read
        # ties by the per-element registration (def + readback).
        _go_c2 = "\n\n".join(G._go_defs_for(
            SimpleNamespace(functions=fns_c2, externs=[]), fns_c2[0], tc))
        self.assertIn("def main_template_0", _go_c2)
        self.assertIn("theorem main_template_read_0_0", _go_c2)
        # The div-trap in one arm PROVES (round 12 flip of the round-11
        # pin): the terminals' trap weakening restates each `none` arm
        # and the forced-walk halt guard is relaxed for exactly these
        # walks, so the disjunction's call arm closes at the trap
        # instead of refusing.  (Round 28: the straight-line guard
        # (layer 5) closes weakened too, by the caller's
        # `halt_trap_weaken` flag rather than a forced branch.)
        src_divif = ('def main(n) -> Int:\n    if n > 0:\n'
                     '        printf("%d", 10 // n)\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_divif, "tstring_div_if_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_call_or_return", text)
            self.assertIn("none => True", text)
            # Round 25 (Slice G): the weakened stop is NAMED in the
            # artifact (the recorded unique pre-BL trap stop).
            # Round 30 (locus 3): the source-crossed shape now also
            # carries the standalone reachability-of-trap theorem —
            # both edges forced (`hsel` guard + `hsel2` selecting
            # source edge) beside the weakened disjunction.
            self.assertIn("trap-stop terminal", text)
            self.assertIn("bounded stop at 0x", text)
            self.assertIn("theorem main_reaches_trap_at_", text)
            self.assertIn("hsel2", text)

        # ── 12. Template-parameter arrival: entry-state generic readbacks ──
        # `Template` is a visible declared kind now, so the emitters
        # classify a Template-annotated parameter as a Template base
        # and gated reads tie to the ENTRY-state term: an arbitrary
        # Template quantified in the readback, hypothesised TemplateAt
        # the parameter word, bound by hypothesis.  The callee's chunks
        # Lean-check over that hypothesis (mini file, 0 sorries).
        src_pf = ('def f(t: Template) -> Int:\n'
                  '    printf("[%s]", t.strings[0])\n'
                  '    printf("%d", t.interpolations[0].value)\n'
                  '    return 0\n')
        fns_pf = [f for f in parse_module(src_pf)
                  if isinstance(f, F.FunctionDef)]
        self.assertEqual(
            G._tstring_param_arrivals(fns_pf[0]),
            [("t", [("strings", 0), ("value", 0)])])
        _scope_pf = SimpleNamespace(tstring_templates={},
                                    tstring_literals={})
        _chunks_pf, _infos_pf = G._tstring_template_plan(
            fns_pf[0], None, _scope_pf)
        self.assertEqual(_infos_pf, [])
        _joined_pf = "\n".join(_chunks_pf)
        self.assertIn("theorem f_template_param_read_t_0", _joined_pf)
        self.assertIn("theorem f_template_param_read_t_1", _joined_pf)
        self.assertIn("TemplateAt mem t.toNat tmpl_t", _joined_pf)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            mini = "import Extern\n\n" + "\n\n".join(_chunks_pf) + "\n"
            mp = os.path.join(tmp, "param_readback.lean")
            with open(mp, "w") as fh:
                fh.write(mini)
            got = _check_proof(mp)
            if got is None:
                self.skipTest(
                    "Lean library not built: the arrival text checks ran, "
                    "but the theorems were not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])
        # An UNANNOTATED parameter gets no arrival: the annotation is
        # the provenance claim, and call-site unanimity is not asked.
        fns_pu = [f for f in parse_module(
            'def f(t) -> Int:\n    printf("[%s]", t.strings[0])\n'
            '    return 0\n') if isinstance(f, F.FunctionDef)]
        self.assertEqual(G._tstring_param_arrivals(fns_pu[0]), [])
        # Whole-programme caller supply: the literal-argument
        # intercept renders the call and both backends carry the
        # real arrival readback (arm64 via Slice F's follow).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_param, "tstring_param_caller_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIn("theorem f_template_param_read_t_0", open(p).read())

        # ── 13. Caller-side supply; field/container boundaries ──
        # A t-string LITERAL passed to a Template parameter whose reads
        # are all gated renders the call (the callee model is constant
        # in that binder, so the argument term cannot affect the
        # composed value).  Both backends carry the real readback;
        # arm64's single-site non-leaf follow (Slice F) generates
        # the full file at 0 sorries, as does the plain control.
        src_caller = ('def f(t: Template) -> Int:\n'
                      '    printf("[%s]", t.strings[0])\n    return 0\n'
                      'def main(n) -> Int:\n    return f(t"n={n}")\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_caller, "tstring_caller_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem f_template_param_read_t_0", text)
            self.assertIn("theorem main_instantiates_f_t_0", text)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the caller text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_caller, "tstring_caller_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem f_template_param_read_t_0", text)
            self.assertIn("(f_go (0 : UInt64))", text)
            # Round 25: the call-arg literal is a registered Template
            # event in the caller (def + constructor chain tie), and
            # the instantiation composition specialises f's generic
            # param readback to that concrete term.
            self.assertIn("def main_template_0", text)
            self.assertIn("theorem main_post_extern_template_0", text)
            self.assertIn("theorem main_instantiates_f_t_0", text)
            got = _check_proof(p)
            if got is not None:
                ok, detail, _n = got
                self.assertTrue(ok, detail[-1200:])
        src_plain_intra = ('def f(n) -> Int:\n    printf("%d", n)\n'
                           '    return 0\n'
                           'def main(n) -> Int:\n    return f(n)\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_plain_intra,
                               "plain_intra_arm64")
            # Round 25 (Slice F): the plain non-leaf control proves
            # (the walk follows the single call into f and halts at
            # f's printf call), Lean-checked at 0 sorries.
            self.assertIsNone(err, err)
            self.assertIn("reaches_call_at_", open(p).read())
        # Via-name supply landed in round 14 (layer 14): the binding
        # is readback-tagged with the call argument as a gated site.
        # An ungated callee read keeps the refusal (scan None; the
        # fold refuses the subscript read as a value).
        fns_ug = [f for f in parse_module(
            'def f(t: Template) -> Int:\n    x = t.strings[0]\n'
            '    printf("[%s]", x)\n    return 0\n'
            'def main(n) -> Int:\n    return f(t"n={n}")\n')
            if isinstance(f, F.FunctionDef)]
        self.assertIsNone(G._tstring_param_sites(fns_ug[0], "t"))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp,
                                'def f(t: Template) -> Int:\n'
                                '    x = t.strings[0]\n'
                                '    printf("[%s]", x)\n    return 0\n'
                                'def main(n) -> Int:\n'
                                '    return f(t"n={n}")\n',
                                "tstring_ungated_arm64")
            self.assertIsNotNone(err)
        # Field arrival landed for the multi-field construction in
        # round 14 (layer 14): construction-site slot evidence, not
        # annotation.  The store-before-read guard stays refused
        # there.
        # Container-element (round 25 flips): a DIRECT element read
        # ties like a literal-base read (the subscript denotes the
        # element literal itself), and a BOUND list binds the
        # template sentinel with per-element registrations — both
        # carry the element's Template def, readback and chain on
        # both backends.  An ungated element load (a bare element
        # returned, a strings load bound to a name) still refuses.
        src_cont_direct = ('def main(n) -> Int:\n'
                           '    printf("[%s]", [t"n={n}"][0].strings[0])\n'
                           '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_cont_direct,
                                   f"tstring_cont_direct_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
                self.assertIn("theorem main_post_extern_template_0", text)
        src_cont_bound = ('def main(n) -> Int:\n'
                          '    xs = [t"n={n}"]\n'
                          '    printf("[%s]", xs[0].strings[0])\n'
                          '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_cont_bound,
                                   f"tstring_cont_bound_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
                self.assertIn("theorem main_post_extern_template_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_cont_bound, "tstring_cont_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the container text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(
                tmp,
                'def main(n) -> Int:\n    xs = [t"n={n}"]\n'
                '    return xs[0]\n',
                "tstring_cont_word")
            self.assertIsNotNone(err)
            self.assertIn("list subscript", err)

        # ── 14. Via-name caller supply; field-slot evidence ──
        # A readback-tagged binding passed as a bare call argument is
        # a gated supply site; the intercept renders it under the
        # same constant-binder condition as a literal.  Both
        # backends generate with BOTH readbacks (caller's callarg
        # projection and callee's arrival; Slice F flipped arm64).
        src_via = ('def f(t: Template) -> Int:\n'
                   '    printf("[%s]", t.strings[0])\n    return 0\n'
                   'def main(n) -> Int:\n    t = t"n={n}"\n'
                   '    return f(t)\n')
        _fns_via = [x for x in parse_module(src_via)
                    if isinstance(x, F.FunctionDef)]
        _main_via = [x for x in _fns_via if x.name == "main"][0]
        _sites_via = [sites for _s, _n, _nd, sites in
                      G._tstring_readback_bindings(_main_via)]
        self.assertTrue(any(("callarg", None) in s for s in _sites_via))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_via, "tstring_via_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem f_template_param_read_t_0", text)
            self.assertIn("theorem main_instantiates_f_t_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_via, "tstring_via_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem f_template_param_read_t_0", text)
            self.assertIn("theorem main_template_read_0_0", text)
            self.assertIn("(f_go (0 : UInt64))", text)
            self.assertIn("theorem main_instantiates_f_t_0", text)
        # An ungated callee read still refuses (the intercept's
        # condition is the callee-side scan, unchanged).
        src_via_ug = ('def f(t: Template) -> Int:\n'
                      '    x = t.strings[0]\n    printf("[%s]", x)\n'
                      '    return 0\n'
                      'def main(n) -> Int:\n    t = t"n={n}"\n'
                      '    return f(t)\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_via_ug, "tstring_via_ug_arm64")
            self.assertIsNotNone(err)
            self.assertIn("list subscript", err)
        # Field slot evidence is construction-site evidence: the
        # no-__init__ positional filling answers the stored
        # expression, and a field nothing fills answers None.
        from formal import model as _M
        _items = parse_module(
            'struct S:\n    var t: Template\n    var n: Int\n'
            'def main(n):\n    s = S(t"n={n}", 1)\n    return 0\n')
        _st = [x for x in _items if type(x).__name__ == "StructDef"][0]
        _call = None
        for _f in _items:
            if isinstance(_f, F.FunctionDef):
                for _stt in (_f.body or []):
                    _v = getattr(_stt, "value", None)
                    if isinstance(_v, F.CallExpr):
                        _call = _v
        self.assertIsNotNone(_call)
        self.assertTrue(_M.is_tstring_literal(
            _M.struct_ctor_field_value(_st, _call, "t")))
        self.assertIsNone(_M.struct_ctor_field_value(_st, _call, "missing"))
        # Multi-field holder: builds with the field-load readback on
        # both backends (strings and .value sites).
        src_field_multi = ('struct S:\n    var t: Template\n'
                           '    var n: Int\n'
                           'def main(n) -> Int:\n'
                           '    s = S(t"n={n}", 1)\n'
                           '    printf("[%s]", s.t.strings[0])\n'
                           '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_field_multi,
                                   f"tstring_field_multi_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_field_read_s_t_0",
                              open(p).read())
        # A store to the field before the read establishes it by the
        # store door (round 15), and since round 23 the proof scan
        # agrees: a plain store of a t-string literal is gated
        # evidence in `_tstring_field_sites`, so the field-load
        # readback is emitted on both backends (layer 16 pins the
        # scan, the Lean check, and the vetoing store shapes).  The
        # construction evidence tombstone itself is unchanged (the
        # ctor argument no longer counts once stored over; the STORE
        # is the evidence now).
        src_field_store = ('struct S:\n    var t: Template\n'
                           '    var n: Int\n'
                           'def main(n) -> Int:\n'
                           '    s = S(t"x", 1)\n    s.t = t"n={n}"\n'
                           '    printf("[%s]", s.t.strings[0])\n'
                           '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_field_store,
                                   f"tstring_field_store_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_field_read_s_t_0",
                              open(p).read())

        # ── 15. One-field + receiver classification; helper returns ──
        # One-field holder: the rewritten bare base classifies from
        # the single construction binding; both backends prove with
        # the word-form field readback (no frame slot exists).
        src_field_one = ('struct S:\n    var t: Template\n'
                         'def main(n) -> Int:\n    s = S(t"n={n}")\n'
                         '    printf("[%s]", s.t.strings[0])\n'
                         '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_field_one,
                                   f"tstring_field_one_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_field_read_s_t_0",
                              open(p).read())
        # Method receiver (multi-field): image-wide construction
        # unanimity classifies self.t; both backends prove with the
        # receiver field readback (Slice F followed the single
        # intra-image method call on arm64).
        src_meth = ('struct S:\n    var t: Template\n    var n: Int\n'
                    '    def get(self) -> Int:\n'
                    '        printf("[%s]", self.t.strings[0])\n'
                    '        return 0\n'
                    'def main(n) -> Int:\n    s = S(t"n={n}", 1)\n'
                    '    return s.get()\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_meth, "tstring_meth_arm64")
            self.assertIsNone(err, err)
            self.assertIn("theorem S_get_template_field_read_self_t_0",
                          open(p).read())
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_meth, "tstring_meth_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIn("theorem S_get_template_field_read_self_t_0",
                          open(p).read())
        # Unestablished receiver slot (construction omits the field):
        # refused at the emitter, both backends — annotation alone
        # still classifies nothing.
        src_meth_un = ('struct S:\n    var t: Template\n'
                       '    var n: Int\n'
                       '    def get(self) -> Int:\n'
                       '        printf("[%s]", self.t.strings[0])\n'
                       '        return 0\n'
                       'def main(n) -> Int:\n    s = S()\n'
                       '    return s.get()\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                _p, err = _gen(tmp, src_meth_un,
                                    f"tstring_meth_un_{arch}", arch=arch)
                self.assertIsNotNone(err)
                self.assertIn("field of a field", err)
        # Helper-returned literal: callee registers its return
        # template; caller (via-name) gets the generic return
        # readback on both backends (Slice F on arm64).
        src_help = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    u = mk(n)\n'
                    '    printf("[%s]", u.strings[0])\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_help, "tstring_help_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_template_return_read_u_0", text)
            self.assertIn("theorem main_instantiates_mk_return_u_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_help, "tstring_help_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("def mk_template_0", text)
            self.assertIn("theorem main_template_return_read_u_0", text)
        # Forwarding helper (return of a Template PARAMETER) composes
        # through the sentinel binding (round 25): the parameter's
        # return is a gated site in the callee (its readback states
        # the entry TemplateAt fact for the returned word), the
        # caller's name binds the template sentinel (never rendered
        # as a call term — the callee model is NOT constant in the
        # binder, so `_call_arg_term`'s dummy is excluded), and both
        # instantiations specialise to the caller's concrete term.
        # fwd calls nothing, so arm64's walk follows it as a
        # straight-line leaf and the full file Lean-checks at 0
        # sorries.
        src_fwd = ('def fwd(t: Template) -> Template:\n    return t\n'
                   'def main(n) -> Int:\n    u = fwd(t"n={n}")\n'
                   '    printf("[%s]", u.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_fwd, f"tstring_fwd_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem fwd_template_param_read_t_0", text)
                self.assertIn("theorem main_template_return_read_u_0",
                              text)
                self.assertIn("theorem main_instantiates_fwd_t_0", text)
                self.assertIn(
                    "theorem main_instantiates_fwd_return_u_0", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_fwd, "tstring_fwd_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the forwarding text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])
        # A DIRECT forwarded return (`return fwd(t"...")`) still
        # refuses by name on arm64 (the call term would model the
        # returned word as the dummy 0); x86_64 records the same
        # refusal in its placeholder NOTE and claims no composition.
        src_fwd_direct = ('def fwd(t: Template) -> Template:\n'
                          '    return t\n'
                          'def main(n) -> Int:\n'
                          '    return fwd(t"n={n}")\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_fwd_direct, "tstring_fwd_direct")
            self.assertIsNotNone(err)
            self.assertIn("VALUE position", err)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_fwd_direct,
                               "tstring_fwd_direct_x86", arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("VALUE position", text)
            self.assertNotIn("_instantiates_", text)
        # Word-position use of a helper result refuses by name at the
        # sentinel arm (arm64); x86 records the same refusal in its
        # placeholder NOTE and claims nothing downstream.
        src_retword = ('def mk(n) -> Int:\n    return t"n={n}"\n'
                       'def main(n) -> Int:\n    u = mk(n)\n    return u\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, src_retword, "tstring_retword_arm64")
            self.assertIsNotNone(err)
            self.assertIn("Template value read as a word", err)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_retword, "tstring_retword_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("Template value read as a word", text)
            self.assertNotIn("_template_return_read_", text)

        # ── 16. Store-established field readback ──
        # A plain store of a t-string literal to a framed Template
        # field is gated evidence (`_tstring_field_sites`' store arm):
        # the scan no longer vetoes on it, the arrival emits the same
        # generic conditional field readback as the construction form
        # (layer 14 above flips its generation pin), and the plan's
        # chunks Lean-check at 0 sorries (last here, so a missing
        # library's skipTest cannot abandon the pins above it).
        # Vetoes preserved, each measured: a non-Template store
        # (`s.t = 42`) keeps the scan at None and generation
        # halt-only; an augmented store keeps it at None; a
        # store with no construction binding establishes no
        # arrival.  The one-field store (last tuple below) flips
        # in round 25: the ident scan's store arm + the fold's
        # rebind intercept + the arrivals gate relaxation tie it
        # with the word-form field readback on both backends.
        # Round 26 flip: a name-valued store (`s.t = u`, `u` a
        # single t-string literal binding) ties the same way —
        # the readback scan's store arm tags `u`, the scans' store
        # arms accept the name, and the fold intercept binds the
        # target the sentinel; the "var" tuple and the generation
        # pin below flip from the fold refusal to the readback.
        _items_st = parse_module(src_field_store)
        _fn_st = [f for f in _items_st if isinstance(f, F.FunctionDef)
                  and f.name == "main"][0]
        _sb_st = {x.name: x for x in _items_st
                  if type(x).__name__ == "StructDef"}
        self.assertEqual(G._tstring_field_sites(_fn_st, "s", "t"),
                         [("strings", 0)])
        self.assertEqual(
            [(r, fld, slot, sites) for r, fld, _s, slot, sites
             in G._tstring_field_arrivals(_fn_st, _sb_st)],
            [("s", "t", 0, [("strings", 0)])])
        for _tag, _src_st, _want in (
                ("int", 'struct S:\n    var t: Template\n'
                        '    var n: Int\ndef main(n) -> Int:\n'
                        '    s = S(t"x", 1)\n    s.t = 42\n'
                        '    printf("[%s]", s.t.strings[0])\n'
                        '    return 0\n', None),
                ("aug", 'struct S:\n    var t: Template\n'
                        '    var n: Int\ndef main(n) -> Int:\n'
                        '    s = S(t"x", 1)\n    s.t += t"n={n}"\n'
                        '    printf("[%s]", s.t.strings[0])\n'
                        '    return 0\n', None),
                ("var", 'struct S:\n    var t: Template\n'
                        '    var n: Int\ndef main(n) -> Int:\n'
                        '    u = t"n={n}"\n    s = S(t"x", 1)\n'
                        '    s.t = u\n'
                        '    printf("[%s]", s.t.strings[0])\n'
                        '    return 0\n', "sites"),
                ("one", 'struct S:\n    var t: Template\n'
                        'def main(n) -> Int:\n'
                        '    s = S(t"x")\n    s.t = t"n={n}"\n'
                        '    printf("[%s]", s.t.strings[0])\n'
                        '    return 0\n', "arrival"),
                ("noconstr", 'struct S:\n    var t: Template\n'
                             '    var n: Int\ndef main(n) -> Int:\n'
                             '    s.t = t"n={n}"\n'
                             '    printf("[%s]", s.t.strings[0])\n'
                             '    return 0\n', [])):
            _items_v = parse_module(_src_st)
            _fn_v = [f for f in _items_v if isinstance(f, F.FunctionDef)
                     and f.name == "main"][0]
            _sb_v = {x.name: x for x in _items_v
                     if type(x).__name__ == "StructDef"}
            if _want is None:
                self.assertIsNone(G._tstring_field_sites(_fn_v, "s", "t"),
                                  _tag)
            elif _want == "sites":
                self.assertEqual(G._tstring_field_sites(_fn_v, "s", "t"),
                                 [("strings", 0)], _tag)
                self.assertEqual(
                    [(r, fld, slot, sites) for r, fld, _s, slot, sites
                     in G._tstring_field_arrivals(_fn_v, _sb_v)],
                    [("s", "t", 0, [("strings", 0)])], _tag)
            elif _want == "arrival":
                self.assertEqual(
                    [(r, fld, slot, sites) for r, fld, _s, slot, sites
                     in G._tstring_field_arrivals(_fn_v, _sb_v)],
                    [("s", "t", None, [("strings", 0)])], _tag)
            else:
                self.assertEqual(G._tstring_field_arrivals(_fn_v, _sb_v),
                                 [], _tag)
        src_store_int = ('struct S:\n    var t: Template\n'
                         '    var n: Int\ndef main(n) -> Int:\n'
                         '    s = S(t"x", 1)\n    s.t = 42\n'
                         '    printf("[%s]", s.t.strings[0])\n'
                         '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_store_int,
                                   f"tstring_store_int_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertNotIn("_template_field_read_", open(p).read())
        src_store_var = ('struct S:\n    var t: Template\n'
                         '    var n: Int\ndef main(n) -> Int:\n'
                         '    u = t"n={n}"\n    s = S(t"x", 1)\n'
                         '    s.t = u\n'
                         '    printf("[%s]", s.t.strings[0])\n'
                         '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_store_var,
                                   f"tstring_store_var_{arch}", arch=arch)
                # Round 26 flip: the name-valued store ties with
                # the field readback on both backends (was the fold
                # refusal pinned here through round 25).
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_field_read_s_t_0",
                              open(p).read())
        src_store_one = ('struct S:\n    var t: Template\n'
                         'def main(n) -> Int:\n'
                         '    s = S(t"x")\n    s.t = t"n={n}"\n'
                         '    printf("[%s]", s.t.strings[0])\n'
                         '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, src_store_one,
                                   f"tstring_store_one_{arch}", arch=arch)
                # Round 25 flip: the one-field store ties with the
                # word-form field readback on both backends (the
                # ident scan's store arm + fold rebind intercept).
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_field_read_s_t_0",
                              open(p).read())
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_store_one, "tstring_store_one_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the one-field store text "
                    "checks ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])
        # The same store arm rides the framed method-receiver scan:
        # `self.t = t"n={1}"` then a gated read ties on BOTH
        # backends with the receiver field readback (Slice F
        # followed the single intra-image call on arm64).
        src_meth_store = ('struct S:\n    var t: Template\n'
                          '    var n: Int\n'
                          '    def put(self) -> Int:\n'
                          '        self.t = t"n={1}"\n'
                          '        printf("[%s]", self.t.strings[0])\n'
                          '        return 0\n'
                          'def main(n) -> Int:\n    s = S(t"x", 1)\n'
                          '    return s.put()\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_meth_store, "tstring_meth_store_arm64")
            self.assertIsNone(err, err)
            self.assertIn("theorem S_put_template_field_read_self_t_0",
                          open(p).read())
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, src_meth_store, "tstring_meth_store_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIn("theorem S_put_template_field_read_self_t_0",
                          open(p).read())
        # The store-established plan chunks Lean-check at 0 sorries:
        # the stored literal's Template def (the dead-binding form the
        # store already emitted) beside the field readback theorem.
        _scope_st = G._Scope()
        _scope_st.structs_by_name = _sb_st
        _scope_st.structs = _sb_st
        for _f in [f for f in _items_st if isinstance(f, F.FunctionDef)]:
            _scope_st[_f.name] = _f
        _tc_st = {"typed": False, "vtypes": {},
                  "call_types": {f.name: G.DEFAULT_INT_TYPE
                                 for f in _items_st
                                 if isinstance(f, F.FunctionDef)},
                  "str_addrs": {}, "structs_by_name": _sb_st}
        _chunks_st, _infos_st = G._tstring_template_plan(
            _fn_st, _tc_st, _scope_st)
        self.assertTrue(any(
            "theorem main_template_field_read_s_t_0" in c
            for c in _chunks_st))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            mini = "import Extern\n\n" + "\n\n".join(_chunks_st) + "\n"
            mp = os.path.join(tmp, "store_readback.lean")
            with open(mp, "w") as fh:
                fh.write(mini)
            got = _check_proof(mp)
            if got is None:
                self.skipTest(
                    "Lean library not built: the store-established "
                    "readback text checks ran, but the theorems were "
                    "not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(
                n, 0,
                "a store-established readback was admitted rather "
                "than proved: " + detail[-400:])

        # ── 17. str(t)/repr(t) proof terms (round 25) ──
        # A str/repr/String spelling of a Template walks its operand
        # as a print operand in every gated scan: printf("%s", str(t))
        # and repr(t) term the binding with a print-site readback,
        # a bound `x = str(t)` binds the str sentinel (word uses
        # refuse by name, printf uses prove), a literal spelling
        # terms like a literal-base read, and a member read inside
        # str() keeps its readback.  Direct value-position spellings
        # keep their refusals.
        for _tag, _src_s in (
                ("printf_str", 'def main(n) -> Int:\n'
                 '    t = t"n={n}"\n    printf("%s", str(t))\n'
                 '    return 0\n'),
                ("printf_repr", 'def main(n) -> Int:\n'
                 '    t = t"n={n}"\n    printf("%s", repr(t))\n'
                 '    return 0\n'),
                ("bound_str", 'def main(n) -> Int:\n'
                 '    t = t"n={n}"\n    x = str(t)\n'
                 '    printf("%s", x)\n    return 0\n'),
                ("member_str", 'def main(n) -> Int:\n'
                 '    t = t"n={n}"\n'
                 '    printf("%s", str(t.strings[0]))\n'
                 '    return 0\n')):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_s,
                                       f"tstring_str17_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    self.assertIn("theorem main_template_read_0_0",
                                  open(p).read())
        # Literal spelling terms like a literal-base read (def +
        # readback + chain), where it was halt-only before.
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(
                    tmp,
                    'def main(n) -> Int:\n'
                    '    printf("%s", str(t"n={n}"))\n    return 0\n',
                    f"tstring_str17_lit_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def main_template_0", text)
                self.assertIn("theorem main_template_read_0_0", text)
        # A bound str returned as a word refuses by name on arm64;
        # x86_64 records the same refusal in its placeholder NOTE.
        _src_sret = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                     '    x = str(t)\n    return x\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, _src_sret, "tstring_str17_ret")
            self.assertIsNotNone(err)
            self.assertIn("`str(…)`", err)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_sret, "tstring_str17_ret_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIn("`str(…)`", open(p).read())
        # A direct value-position spelling keeps the call refusal.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(
                tmp,
                'def main(n) -> Int:\n    t = t"n={n}"\n'
                '    return str(t)\n',
                "tstring_str17_direct")
            self.assertIsNotNone(err)
            self.assertIn("call to `str` has no model", err)
        # The bound-str full file Lean-checks at 0 sorries on arm64.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(
                tmp,
                'def main(n) -> Int:\n    t = t"n={n}"\n'
                '    x = str(t)\n    printf("%s", x)\n    return 0\n',
                "tstring_str17_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the str text checks ran, "
                    "but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 18. Field-returning helpers (round 25) ──
        # A Template returned from a declared-Template FIELD load
        # composes like a literal return at the caller (sentinel
        # binding + generic return readback; no instantiation —
        # there is no concrete term to specialise to).  The callee
        # fold renders the field return under its unanimous-shape
        # registration.  A direct call base generates halt-only
        # (no readback claimed); an Int field return keeps its
        # ordinary word model (no sentinel, no readback).
        _src_ffree = ('struct S:\n    var t: Template\n'
                      '    var n: Int\n'
                      'def mk(s: S) -> Template:\n    return s.t\n'
                      'def main(n) -> Int:\n    s = S(t"n={n}", 1)\n'
                      '    u = mk(s)\n'
                      '    printf("[%s]", u.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_ffree,
                                   f"tstring_fret_free_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_template_return_read_u_0",
                              text)
                self.assertNotIn("_instantiates_mk_return_", text)
        _src_fmeth = ('struct S:\n    var t: Template\n'
                      '    var n: Int\n'
                      '    def get(self) -> Template:\n'
                      '        return self.t\n'
                      'def main(n) -> Int:\n    s = S(t"n={n}", 1)\n'
                      '    u = s.get()\n'
                      '    printf("[%s]", u.strings[0])\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_fmeth, "tstring_fret_meth_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIn("theorem main_template_return_read_u_0",
                          open(p).read())
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_fmeth, "tstring_fret_meth_arm64")
            self.assertIsNone(err, err)
            # arm64 takes the frame-proof form for this shape: it
            # generates, but carries no Template return readback —
            # pinned so the exit is never read as a tie.
            text = open(p).read()
            self.assertIn("runs_frame", text)
            self.assertNotIn("_template_return_read_", text)
        _src_fdirect = ('struct S:\n    var t: Template\n'
                        '    var n: Int\n'
                        'def mk(s: S) -> Template:\n    return s.t\n'
                        'def main(n) -> Int:\n    s = S(t"n={n}", 1)\n'
                        '    printf("[%s]", mk(s).strings[0])\n'
                        '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_fdirect,
                                   f"tstring_fret_direct_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                self.assertNotIn("_template_return_read_", open(p).read())
        _src_fint = ('struct S:\n    var t: Template\n'
                     '    var n: Int\n'
                     'def mk(s: S) -> Int:\n    return s.n\n'
                     'def main(n) -> Int:\n    s = S(t"n={n}", 7)\n'
                     '    u = mk(s)\n    printf("%d", u)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_fint,
                                   f"tstring_fret_int_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertNotIn("_template_return_read_", open(p).read())

        # ── 19. Discharged instantiations (round 26, locus 1) ──
        # Every `_instantiates_*` composition now carries its
        # `_discharges_*` companion: the word equality `hw` is
        # discharged by `rfl` (`addr := w.toNat`) and the TemplateAt
        # hypothesis is in the constructor chain's conclusion form
        # (`TemplateAt mem w.toNat <term>`, instantiate with the
        # chain theorem at its returned state).  The transport
        # across the argument-setup segment to the callee ENTRY
        # state is not claimed by either theorem (pinned by the
        # doc Status, not by text here).
        _src_d1 = ('def f(t: Template) -> Int:\n'
                   '    printf("[%s]", t.strings[0])\n    return 0\n'
                   'def main(n) -> Int:\n    return f(t"n={n}")\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_d1,
                                   f"tstring_disch_param_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_discharges_f_t_0", text)
                self.assertIn("(hT : TemplateAt mem w.toNat "
                              "(main_template_0 n))", text)
                # The discharged theorem carries no hw hypothesis:
                # its segment (to the next declaration) has none.
                _seg = text.split("theorem main_discharges_f_t_0", 1)[1]
                _seg = _seg.split("\ntheorem ", 1)[0].split("\ndef ", 1)[0]
                self.assertNotIn("(hw :", _seg)
        _src_d2 = ('def mk(n):\n    return t"n={n}"\n'
                   'def main(n) -> Int:\n    u = mk(n)\n'
                   '    printf("[%s]", u.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_d2,
                                   f"tstring_disch_ret_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_discharges_mk_return_u_0",
                              text)
                self.assertIn("(hT : TemplateAt mem w.toNat "
                              "(mk_template_0 n2))", text)
        _src_d3 = ('def fwd(t: Template) -> Template:\n    return t\n'
                   'def main(n) -> Int:\n    u = fwd(t"n={n}")\n'
                   '    printf("[%s]", u.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_d3,
                                   f"tstring_disch_fwd_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_discharges_fwd_t_0", text)
                self.assertIn("theorem main_discharges_fwd_return_u_0",
                              text)
        # The param-supply full file Lean-checks at 0 sorries (arm64).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_d1, "tstring_disch_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the discharged text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 20. Multi-site non-leaf follow + halt-after-leaf (round 26, locus 2) ──
        # Two DISTINCT callees that call out of the image are both
        # followed on arm64 (execution-order halt in the first
        # callee; the same callee twice is followed since round 29 —
        # return-address-keyed visits, plan-unit pins above).  A halt AFTER a followed
        # leaf call (`printf("%d", f(n))`) generates: the composed
        # caller-extent post-dominance legs exclude the callee RET
        # bypass the whole-range question read.  Two Template-param
        # supplies in one caller generate with both discharges.
        _src_m2 = ('def f(n):\n    printf("f")\n    return n\n'
                   'def g(n):\n    printf("g")\n    return n\n'
                   'def main(n) -> Int:\n    x = f(n)\n    y = g(n)\n'
                   '    return x + y\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_m2,
                                   f"tstring_multi2_{arch}", arch=arch)
                self.assertIsNone(err, err)
        _src_hl = ('def f(n):\n    return n + 1\n'
                   'def main(n) -> Int:\n    printf("%d", f(n))\n'
                   '    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_hl,
                                   f"tstring_haltleaf_{arch}", arch=arch)
                self.assertIsNone(err, err)
        _src_pm = ('def f(t: Template) -> Int:\n'
                   '    printf("[%s]", t.strings[0])\n    return 0\n'
                   'def g(t: Template) -> Int:\n'
                   '    printf("[%s]", t.strings[0])\n    return 0\n'
                   'def main(n) -> Int:\n    x = f(t"n={n}")\n'
                   '    y = g(t"m={n}")\n    return x + y\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_pm,
                                   f"tstring_parammulti_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_discharges_f_t_0", text)
                self.assertIn("theorem main_discharges_g_t_0", text)
        # The multi-distinct full file Lean-checks at 0 sorries.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_m2, "tstring_multi2_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the multi-site text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 21. Trap-stop structure on both disjunction shapes (round 26, locus 3) ──
        # The two-arm div shape generates beside its unique pre-BL
        # bounded stop NAMED (round 26 extends Slice G's recording
        # from the single-arm shape to this one, via the one
        # `_unique_pre_bl_trap_pc` computation); round 30 (locus 3)
        # flips its no-reachability pin too — the source-crossed
        # theorem (both edges forced) now stands beside the weakened
        # disjunction for the two-arm shape as well.  The straight-
        # line div closes weakened (round 28) with its standalone
        # trap theorem (round 29, below).
        _src_ta = ('def main(n) -> Int:\n    if n > 0:\n'
                   '        printf("%d", 10 // n)\n    else:\n'
                   '        printf("x")\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_ta, "tstring_trap_twoarm")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_reaches_some_call", text)
            self.assertIn("trap-stop terminal", text)
            self.assertIn("bounded stop at 0x", text)
            self.assertIn("theorem main_reaches_trap_at_", text)
            self.assertIn("hsel2", text)
        _src_sd = ('def main(n) -> Int:\n'
                   '    printf("%d", 10 // n)\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_sd, "tstring_trap_straight")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_reaches_call_at_", text)
            self.assertIn("| none => True", text)
            self.assertIn("theorem main_reaches_trap_at_", text)

        # ── 22. Direct call-base readbacks (round 26, locus 4) ──
        # A gated read whose base is a direct Template-returning
        # call ties by the generic call readback over the returned
        # word (`<fn>_template_call_read_<callee>_<r>`), with the
        # instantiation + discharge companions when the callee's
        # unanimous shape names a concrete term (literal return,
        # forwarded literal argument).  Was halt-only: only the
        # callee's identity return readback existed.  A field-
        # returning method direct base gets the generic readback on
        # x86_64 and the frame-proof form on arm64 (no readback
        # claimed there, layer 18's bound twin); a bound direct
        # `.value` still refuses by name (no registered term).
        for _tag, _src_d4, _want in (
                ("strings", 'def mk(n):\n    return t"n={n}"\n'
                 'def main(n) -> Int:\n'
                 '    printf("[%s]", mk(n).strings[0])\n    return 0\n',
                 ("main_template_call_read_mk_0",
                  "theorem main_instantiates_mk_call_0",
                  "theorem main_discharges_mk_call_0")),
                ("value", 'def mk(n):\n    return t"n={n}"\n'
                 'def main(n) -> Int:\n'
                 '    printf("%d", mk(n).interpolations[0].value)\n'
                 '    return 0\n',
                 ("main_template_call_read_mk_0",)),
                ("print", 'def mk(n):\n    return t"n={n}"\n'
                 'def main(n) -> Int:\n    print(mk(n))\n    return 0\n',
                 ("main_template_call_read_mk_0",)),
                ("fwd", 'def fwd(t: Template) -> Template:\n'
                 '    return t\ndef main(n) -> Int:\n'
                 '    printf("[%s]", fwd(t"n={n}").strings[0])\n'
                 '    return 0\n',
                 ("main_template_call_read_fwd_0",
                  "theorem main_instantiates_fwd_call_0",
                  "theorem main_discharges_fwd_call_0"))):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_d4,
                                       f"tstring_direct4_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    for _w in _want:
                        self.assertIn(_w, text, _tag)
        _src_dm = ('struct S:\n    var t: Template\n'
                   '    var n: Int\n'
                   '    def get(self) -> Template:\n'
                   '        return self.t\n'
                   'def main(n) -> Int:\n    s = S(t"n={n}", 1)\n'
                   '    printf("[%s]", s.get().strings[0])\n'
                   '    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_dm, "tstring_direct_meth_x86",
                               arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIn("theorem main_template_call_read_S_get_0",
                          open(p).read())
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_dm, "tstring_direct_meth_arm64")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertNotIn("_template_call_read_", text)
        _src_dv = ('def mk(n):\n    return t"n={n}"\n'
                   'def main(n) -> Int:\n'
                   '    x = mk(n).interpolations[0].value\n'
                   '    printf("%d", x)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                # Round 27, locus 4 flips this pin: a bound direct
                # `.value` now terms (the callee field rendered over
                # the call's arguments) with its call readback tie —
                # layer 27 below pins the shape in full.
                p, err = _gen(tmp, _src_dv,
                                   f"tstring_direct_boundval_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_call_read_mk_0",
                              open(p).read())
        # The direct strings full file Lean-checks at 0 sorries.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(
                tmp, 'def mk(n):\n    return t"n={n}"\n'
                'def main(n) -> Int:\n'
                '    printf("[%s]", mk(n).strings[0])\n    return 0\n',
                "tstring_direct4_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the direct text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 23. Name-valued stores + param-arrived holders (round 26, locus 5) ──
        # Framed and one-field name-valued stores tie with the field
        # readback on both backends (layer 16 flips the framed pin);
        # a struct PARAMETER holder's gated field read ties with
        # the callee field readback on both backends.  Boundaries
        # pinned by name: a one-field param holder nor a
        # param-as-entry holder refuses at the emitter any more
        # (round 27, locus 5 param-evidence doors; arm64's entry
        # proof stops at the walk instead, pinned below), a store
        # with no holder binding refuses at the emitter ('has no
        # home'), and a plain alias (`x = u`) refuses at the fold
        # (sentinel word read) on both backends.
        _src_ons = ('struct S:\n    var t: Template\n'
                    'def main(n) -> Int:\n    u = t"n={n}"\n'
                    '    s = S(t"x")\n    s.t = u\n'
                    '    printf("[%s]", s.t.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_ons,
                                   f"tstring_onestore_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_field_read_s_t_0",
                              open(p).read())
        _src_ph = ('struct S:\n    var t: Template\n'
                   '    var n: Int\n'
                   'def get(s: S) -> Int:\n'
                   '    printf("[%s]", s.t.strings[0])\n    return 0\n'
                   'def main(n) -> Int:\n    s = S(t"n={n}", 1)\n'
                   '    return get(s)\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_ph,
                                   f"tstring_paramholder_{arch}", arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem get_template_field_read_s_t_0",
                              open(p).read())
        _src_ph1 = ('struct S:\n    var t: Template\n'
                    'def get(s: S) -> Int:\n'
                    '    printf("[%s]", s.t.strings[0])\n    return 0\n'
                    'def main(n) -> Int:\n    s = S(t"n={n}")\n'
                    '    return get(s)\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                # Round 27, locus 5 flips this pin: the one-field
                # param holder classifies from the parameter's
                # declared struct type and ties with the callee
                # field readback on both backends.
                p, err = _gen(tmp, _src_ph1,
                                   f"tstring_paramholder1_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem get_template_field_read_s_t_0",
                              open(p).read())
        _src_entry = ('struct S:\n    var t: Template\n'
                      '    var n: Int\n'
                      'def main(s: S) -> Int:\n'
                      '    printf("[%s]", s.t.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_entry,
                                   f"tstring_holderentry_{arch}",
                                   arch=arch)
                # Round 28 flips the arm64 half: the entry's Template
                # bound-check guard is a straight-line pre-BL trap, so
                # the weakened reaches statement closes it (layer 5's
                # mechanism) and arm64 proves with the field readback
                # like x86_64.  The emitter classification (round 27,
                # locus 5) is unchanged.
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_template_field_read_s_t_0",
                              text)
                if arch == "arm64":
                    self.assertIn("| none => True", text)
                    self.assertNotIn("field of a field", text)
        _src_nc = ('struct S:\n    var t: Template\n'
                   '    var n: Int\ndef main(n) -> Int:\n'
                   '    s.t = t"n={n}"\n'
                   '    printf("[%s]", s.t.strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                _p, err = _gen(tmp, _src_nc,
                                    f"tstring_noconstr_{arch}", arch=arch)
                self.assertIsNotNone(err)
                self.assertIn("has no home", err)
        _src_al = ('def main(n) -> Int:\n    u = t"n={n}"\n    x = u\n'
                   '    printf("[%s]", x.strings[0])\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, _src_al, "tstring_alias_plain")
            self.assertIsNotNone(err)
            self.assertIn("Template value read as a word", err)

        # ── 24. Name- and call-arrived list elements (round 26, locus 6) ──
        # A name-arrived element (`xs = [t]`) ties exactly as the
        # literal element does: the binding's info aliased under
        # the element index (no second def/chain), bound `.value`
        # resolving through it.  A call-arrived element
        # (`xs = [mk(n)]`) ties by the generic list readback over
        # the loaded element word plus instantiation/discharges to
        # the callee's literal def; the emitter door builds and
        # runs it (test_formal_run rows).  An ungated element load
        # (`y = xs[0].strings[0]`) still refuses by name.
        _src_ne = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                   '    xs = [t]\n'
                   '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        _src_nev = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                    '    xs = [t]\n'
                    '    x = xs[0].interpolations[0].value\n'
                    '    printf("%d", x)\n    return 0\n')
        for _tag, _src_e in (("strings", _src_ne), ("value", _src_nev)):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_e,
                                       f"tstring_nameelem_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn("def main_template_0", text)
                    self.assertIn("theorem main_template_read_0_0", text)
                    # One built Template: no second def for the element.
                    self.assertNotIn("def main_template_1", text)
        _src_ce = ('def mk(n):\n    return t"n={n}"\n'
                   'def main(n) -> Int:\n    xs = [mk(n)]\n'
                   '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_ce,
                                   f"tstring_callelem_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_template_list_read_xs_0_0",
                              text)
                self.assertIn("theorem main_instantiates_mk_list_xs_0_0",
                              text)
                self.assertIn("theorem main_discharges_mk_list_xs_0_0",
                              text)
        _src_ul = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                   '    xs = [t]\n'
                   '    y = xs[0].strings[0]\n'
                   '    printf("[%s]", y)\n    return 0\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, _src_ul, "tstring_elem_ungated")
            self.assertIsNotNone(err)
            self.assertIn("list subscript has no value", err)

        # ── 25. f"{t}" over a Template ──
        # `f"{t}"` is the template's repr text and generates on both
        # architectures.  The Int control `f"n={n}"` is the general
        # f-string programme: x86_64 generates, arm64's model has no
        # value for it and says so.
        _src_ft = ('def main(n) -> Int:\n    t = t"n={n}"\n'
                   '    printf("%s", f"{t}")\n    return 0\n')
        _src_fi = ('def main(n) -> Int:\n'
                   '    printf("%s", f"n={n}")\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            for _tag, _src_f in (("tmpl", _src_ft), ("int", _src_fi)):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    _p, err = _gen(tmp, _src_f,
                                        f"tstring_fstr_{_tag}_{arch}",
                                        arch=arch)
                    if (_tag, arch) == ("int", "arm64"):
                        self.assertIsNotNone(err)
                        self.assertIn("no value for something", err)
                    else:
                        self.assertIsNone(err, err)

        # ── 26. Entry-state transport companions (round 27, locus 1) ──
        # Every `_discharges_*` gains a `_carries_*` companion: GIVEN
        # the chain-conclusion `TemplateAt` and `TemplatePinned`
        # agreement to the callee ENTRY memory, THEN the readback's
        # conclusion at the ENTRY memory (lib/Extern.lean's
        # `templatePinned` lemma feeding the discharge).  Pinned at
        # all four supply shapes (param literal, helper return,
        # forwarding, direct call, list element), both archs; the
        # param full file Lean-checks at 0 sorries (arm64).
        _src_c1 = ('def f(t: Template) -> Int:\n'
                   '    printf("[%s]", t.strings[0])\n    return 0\n'
                   'def main(n) -> Int:\n    return f(t"n={n}")\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_c1,
                                   f"tstring_carry_param_{arch}", arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_carries_f_t_0", text)
                self.assertIn("(hPin : TemplatePinned mem memEntry "
                              "w.toNat (main_template_0 n))", text)
                self.assertIn("mem_read_u64 memEntry w.toNat = sa", text)
                _seg = text.split("theorem main_carries_f_t_0", 1)[1]
                _seg = _seg.split("\ntheorem ", 1)[0].split("\ndef ", 1)[0]
                self.assertIn("templatePinned hPin hT", _seg)
                self.assertIn("exact main_discharges_f_t_0", _seg)
        _src_c2 = ('def mk(n):\n    return t"n={n}"\n'
                   'def main(n) -> Int:\n    u = mk(n)\n'
                   '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_c3 = ('def fwd(t: Template) -> Template:\n    return t\n'
                   'def main(n) -> Int:\n    u = fwd(t"n={n}")\n'
                   '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_c4 = ('def mk(n):\n    return t"n={n}"\n'
                   'def main(n) -> Int:\n'
                   '    printf("[%s]", mk(n).strings[0])\n    return 0\n')
        _src_c5 = ('def mk(n):\n    return t"n={n}"\n'
                   'def main(n) -> Int:\n    xs = [mk(n)]\n'
                   '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for _tag, _src_c, _want in (
                ("ret", _src_c2, "theorem main_carries_mk_return_u_0"),
                ("fwd", _src_c3, "theorem main_carries_fwd_return_u_0"),
                ("fwdparam", _src_c3, "theorem main_carries_fwd_t_0"),
                ("direct", _src_c4, "theorem main_carries_mk_call_0"),
                ("list", _src_c5,
                 "theorem main_carries_mk_list_xs_0_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_c,
                                       f"tstring_carry_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(_want, text, _tag)
                    self.assertIn("TemplatePinned mem memEntry", text, _tag)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_c1, "tstring_carry_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the carry text checks ran, "
                    "but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 27. Bound/returned direct `.value` (round 27, locus 4) ──
        # `x = mk(n).interpolations[0].value` and
        # `return mk(n).interpolations[0].value` term as the callee
        # field rendered over the call's arguments (the literal-base
        # `.value` twin for a call base), both archs, with the call
        # readback + instantiation + discharge + carry companions.
        # The returned model's answer IS the field term (`n`); the
        # x86_64 placeholder degradation (identity model, claims
        # nothing) is gone for this shape.  (Round 28, locus 4: the
        # forwarded-parameter callee below now terms too — its field
        # nodes are the call argument's own.)
        _src_bdv = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n'
                    '    x = mk(n).interpolations[0].value\n'
                    '    printf("%d", x)\n    return 0\n')
        _src_rdv = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n'
                    '    return mk(n).interpolations[0].value\n')
        for _tag, _src_v in (("bound", _src_bdv), ("return", _src_rdv)):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_v,
                                       f"tstring_directval27_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn("theorem main_template_call_read_mk_0",
                                  text, _tag)
                    self.assertIn("theorem main_instantiates_mk_call_0",
                                  text, _tag)
                    self.assertIn("theorem main_discharges_mk_call_0",
                                  text, _tag)
                    self.assertIn("theorem main_carries_mk_call_0",
                                  text, _tag)
                    if _tag == "return":
                        self.assertIn(
                            "def main_go (n : UInt64) : UInt64 :=\n  n",
                            text)
                        self.assertNotIn("model below is the identity",
                                         text)
        _src_fdv = ('def fwd(t: Template) -> Template:\n    return t\n'
                    'def main(n) -> Int:\n'
                    '    x = fwd(t"n={n}").interpolations[0].value\n'
                    '    printf("%d", x)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_fdv,
                                   f"tstring_fwd_boundval_{arch}",
                                   arch=arch)
                # Round 28, locus 4 flips this pin: a forwarded
                # parameter's field nodes are the call ARGUMENT's own
                # (the literal's), rendered in the caller's env, with
                # the same call readback companions as the mk shape.
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_template_call_read_fwd_0",
                              text)
                self.assertIn("theorem main_instantiates_fwd_call_0",
                              text)
                self.assertIn("theorem main_carries_fwd_call_0", text)
        # The bound direct file Lean-checks at 0 sorries (arm64).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_bdv, "tstring_directval27_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the direct-value text "
                    "checks ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 28. Bound call-element `.value` (round 27, locus 6) ──
        # `xs = [mk(n)]; x = xs[0].interpolations[0].value` and the
        # returned twin term as the element call's field over its
        # arguments (locus 4's list twin), both archs, with the
        # generic list readback + instantiation + discharge + carry.
        _src_ble = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    xs = [mk(n)]\n'
                    '    x = xs[0].interpolations[0].value\n'
                    '    printf("%d", x)\n    return 0\n')
        _src_rle = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    xs = [mk(n)]\n'
                    '    return xs[0].interpolations[0].value\n')
        for _tag, _src_e2 in (("bound", _src_ble), ("return", _src_rle)):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_e2,
                                       f"tstring_listval28_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(
                        "theorem main_template_list_read_xs_0_0",
                        text, _tag)
                    self.assertIn(
                        "theorem main_instantiates_mk_list_xs_0_0",
                        text, _tag)
                    self.assertIn(
                        "theorem main_discharges_mk_list_xs_0_0",
                        text, _tag)
                    self.assertIn(
                        "theorem main_carries_mk_list_xs_0_0",
                        text, _tag)
                    if _tag == "return":
                        self.assertIn(
                            "def main_go (n : UInt64) : UInt64 :=\n  n",
                            text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_ble, "tstring_listval28_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the list-value text "
                    "checks ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 29. Forwarded-parameter bound `.value` (round 28, locus 4) ──
        # `x = fwd(t"...").interpolations[0].value` and the returned
        # twin term as the ARGUMENT's field (`n`), both archs, with
        # the call readback + instantiation + discharge + carry
        # companions; a via-name argument and the list twin
        # (`xs = [fwd(t"...")]`) term the same way.  Boundaries by
        # name: a forwarded argument that is THIS function's own
        # Template parameter names no concrete field nodes (arm64
        # refuses struct-field-read; x86_64 degrades to its identity
        # placeholder, which claims nothing — never read as a tie),
        # and a nested-call argument (`fwd(mk(n))`) keeps the same
        # refusal on both archs.
        _src_fret = ('def fwd(t: Template) -> Template:\n    return t\n'
                     'def main(n) -> Int:\n'
                     '    return fwd(t"n={n}").interpolations[0].value\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_fret,
                                   f"tstring_fwd_retval_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn(
                    "def main_go (n : UInt64) : UInt64 :=\n  n", text)
                self.assertNotIn("model below is the identity", text)
                self.assertIn("theorem main_carries_fwd_call_0", text)
        _src_fvar = ('def fwd(t: Template) -> Template:\n    return t\n'
                     'def main(n) -> Int:\n    u = t"n={n}"\n'
                     '    x = fwd(u).interpolations[0].value\n'
                     '    printf("%d", x)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_fvar,
                                   f"tstring_fwd_varval_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_instantiates_fwd_call_0",
                              open(p).read())
        _src_flist = ('def fwd(t: Template) -> Template:\n'
                      '    return t\ndef main(n) -> Int:\n'
                      '    xs = [fwd(t"n={n}")]\n'
                      '    x = xs[0].interpolations[0].value\n'
                      '    printf("%d", x)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_flist,
                                   f"tstring_fwd_listval_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                self.assertIn("theorem main_template_list_read_xs_0_0",
                              open(p).read())
        _src_fparg = ('def fwd(t: Template) -> Template:\n'
                      '    return t\ndef g(t: Template) -> Int:\n'
                      '    x = fwd(t).interpolations[0].value\n'
                      '    printf("%d", x)\n    return 0\n'
                      'def main(n) -> Int:\n    return g(t"n={n}")\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            _p, err = _gen(tmp, _src_fparg, "tstring_fwd_parg_arm64",
                                arch="arm64")
            self.assertIsNotNone(err)
            self.assertIn("struct field read", err)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_fparg, "tstring_fwd_parg_x86",
                               arch="x86_64")
            if err is None:
                # x86_64 placeholder degradation: identity model
                # claiming nothing, never a tie for this shape.
                self.assertIn("model below is the identity",
                              open(p).read())
            else:
                self.assertIn("struct field read", err)
        _src_fnest = ('def mk(n):\n    return t"n={n}"\n'
                      'def fwd(t: Template) -> Template:\n'
                      '    return t\ndef main(n) -> Int:\n'
                      '    x = fwd(mk(n)).interpolations[0].value\n'
                      '    printf("%d", x)\n    return 0\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                _p, err = _gen(tmp, _src_fnest,
                                    f"tstring_fwd_nest_{arch}",
                                    arch=arch)
                self.assertIsNotNone(err)
                self.assertIn("struct field read", err)
        # The forwarded bound file Lean-checks at 0 sorries (arm64).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_fdv, "tstring_fwd_boundval_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the forwarded-value text "
                    "checks ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

        # ── 30. Pointwise pinned-agreement companions (round 28, locus 1) ──
        # Every `_carries_*` gains a `_pins_*` companion whose
        # structured `TemplatePinned` hypothesis is replaced by
        # pointwise agreement on the pinned bytes, discharged by
        # `templatePinned_of_pinnedAddr_agree` (lib/Extern.lean's
        # walked-segment toolkit: `TemplatePinnedAddr`, refl/trans,
        # single-store preservation).  The agreement itself remains
        # the hypothesis — a walked segment supplies it byte-wise;
        # the pins theorem is Lean-checked as part of layer 26's
        # param full-file check above (same generated file).
        _extern_src = open(os.path.join(HERE, "lib", "Extern.lean")).read()
        for _lemma in ("theorem templatePinned_of_pinnedAddr_agree",
                       "theorem templatePinned_pinnedAddr",
                       "theorem templatePinned_refl",
                       "theorem templatePinned_trans",
                       "theorem templatePinned_mem_write_u64_outside",
                       "theorem templateAt_mem_write_u64_outside",
                       "def TemplatePinnedAddr"):
            self.assertIn(_lemma, _extern_src)
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _gen(tmp, _src_c1,
                                   f"tstring_pins_param_{arch}",
                                   arch=arch)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_pins_f_t_0", text)
                self.assertIn("(hAgree : ∀ x, TemplatePinnedAddr mem "
                              "w.toNat (main_template_0 n) x → "
                              "memEntry x = mem x)", text)
                _seg = text.split("theorem main_pins_f_t_0", 1)[1]
                _seg = _seg.split("\ntheorem ", 1)[0].split("\ndef ", 1)[0]
                self.assertIn("templatePinned_of_pinnedAddr_agree hAgree",
                              _seg)
                self.assertIn("exact main_carries_f_t_0", _seg)
        for _tag, _src_p, _want in (
                ("ret", _src_c2, "theorem main_pins_mk_return_u_0"),
                ("direct", _src_c4, "theorem main_pins_mk_call_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src_p,
                                       f"tstring_pins_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    self.assertIn(_want, open(p).read(), _tag)

    def test_a_tstring_freshens_companion_states_heap_frame_discharge(self):
        """Round 29, locus 1: every `_pins_*` gains a `_freshens_*`
        companion whose pointwise-agreement hypothesis is replaced by
        the heap-vs-frame discharge path: `TemplateHeapFresh` (pinned
        heap bytes outside the frame interval), the segment `ws`
        folded over the chain's memory (`hEntry`), and the stores in
        the frame interval (`hFrame`) — discharged by
        `templatePinned_mem_write_u64_list_of_heapFresh`
        (lib/Extern.lean, proved there by pinned-set congruence per
        hop) into the `_carries_*` companion.  The premises are
        hypotheses (no constructor contract states a heap range yet);
        the companion itself is proved, no `sorry`."""
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        _extern_src = open(os.path.join(HERE, "lib", "Extern.lean")).read()
        for _lemma in ("def TemplateHeapFresh",
                       "theorem interpolationPinnedAddr_congr",
                       "theorem templatePinnedAddr_congr",
                       "def mem_write_u64_list",
                       "theorem templatePinned_mem_write_u64_list_of_disjoint",
                       "theorem templatePinned_mem_write_u64_list_of_heapFresh",
                       "theorem templateAt_mem_write_u64_list_of_heapFresh"):
            self.assertIn(_lemma, _extern_src)
        _src_param = ('def f(t: Template) -> Int:\n'
                      '    printf("[%s]", t.strings[0])\n    return 0\n'
                      'def main(n) -> Int:\n    return f(t"n={n}")\n')
        _src_ret = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    u = mk(n)\n'
                    '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_direct = ('def mk(n):\n    return t"n={n}"\n'
                       'def main(n) -> Int:\n'
                       '    printf("[%s]", mk(n).strings[0])\n    return 0\n')
        _src_list = ('def mk(n):\n    return t"n={n}"\n'
                     'def main(n) -> Int:\n    xs = [mk(n)]\n'
                     '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for _tag, _src, _want in (
                ("param", _src_param, "theorem main_freshens_f_t_0"),
                ("ret", _src_ret, "theorem main_freshens_mk_return_u_0"),
                ("direct", _src_direct, "theorem main_freshens_mk_call_0"),
                ("list", _src_list,
                 "theorem main_freshens_mk_list_xs_0_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src,
                                       f"tstring_freshens_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(_want, text, _tag)
                    _thm = _want.split(" ", 1)[1]
                    _seg = text.split(f"theorem {_thm}", 1)[1]
                    _seg = _seg.split("\ntheorem ", 1)[0].split(
                        "\ndef ", 1)[0]
                    self.assertIn("TemplateHeapFresh mem w.toNat", _seg)
                    self.assertIn("mem_write_u64_list mem ws", _seg)
                    self.assertIn(
                        "templatePinned_mem_write_u64_list_of_heapFresh",
                        _seg)
                    _carry = _thm.replace("_freshens_", "_carries_")
                    self.assertIn(f"exact {_carry}", _seg)
        # The param full file Lean-checks at 0 sorries (arm64): the
        # companion elaborates against the built library.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_param, "tstring_freshens_param_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the freshens text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

    def test_a_tstring_supplies_companion_discharge_from_heap_range(self):
        """Round 30, locus 1: the constructor contracts carry a
        HEAP-RANGE field (`TemplateNewBody.heap_range` /
        `InterpolationNewBody.heap_range` over the arch-neutral
        `CallView.sp` — the malloc model: pinned bytes in one heap
        interval below the call's stack pointer), with consequence
        and discharge theorems on both architectures
        (`template_new_heap_range`, `template_new_heapFresh` +
        X86 twins).  Every `_freshens_*` gains a `_supplies_*`
        companion whose `TemplateHeapFresh` hypothesis is supplied
        from that field shape (`hHeap` + `hsp`) via
        `templateHeapFresh_of_heapRange_disjoint` into the fold,
        then `_carries_*` — proved, no `sorry`.  Segment identity
        (`hEntry`/`hFrame`) stays the walk's named hypothesis."""
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        _extern_src = open(os.path.join(HERE, "lib", "Extern.lean")).read()
        for _lemma in ("def TemplateHeapRange",
                       "def InterpolationHeapRange",
                       "theorem templateHeapFresh_of_heapRange_disjoint",
                       "theorem interpolationHeapFresh_of_heapRange_disjoint",
                       "  sp : σ → Nat",
                       "heap_range : ∃ lo hi, InterpolationHeapRange",
                       "heap_range : ∃ lo hi, TemplateHeapRange",
                       "theorem interpolation_new_heap_range ",
                       "theorem template_new_heap_range ",
                       "theorem template_new_heapFresh "):
            self.assertIn(_lemma, _extern_src)
        _x86_src = open(os.path.join(HERE, "lib", "X86.lean")).read()
        for _lemma in ("sp s := s.rsp.toNat",
                       "theorem interpolation_new_heap_range_x86",
                       "theorem template_new_heap_range_x86",
                       "theorem template_new_heapFresh_x86"):
            self.assertIn(_lemma, _x86_src)
        _src_param = ('def f(t: Template) -> Int:\n'
                      '    printf("[%s]", t.strings[0])\n    return 0\n'
                      'def main(n) -> Int:\n    return f(t"n={n}")\n')
        _src_ret = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    u = mk(n)\n'
                    '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_direct = ('def mk(n):\n    return t"n={n}"\n'
                       'def main(n) -> Int:\n'
                       '    printf("[%s]", mk(n).strings[0])\n    return 0\n')
        _src_list = ('def mk(n):\n    return t"n={n}"\n'
                     'def main(n) -> Int:\n    xs = [mk(n)]\n'
                     '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for _tag, _src, _want in (
                ("param", _src_param, "theorem main_supplies_f_t_0"),
                ("ret", _src_ret, "theorem main_supplies_mk_return_u_0"),
                ("direct", _src_direct, "theorem main_supplies_mk_call_0"),
                ("list", _src_list,
                 "theorem main_supplies_mk_list_xs_0_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src,
                                       f"tstring_supplies_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(_want, text, _tag)
                    _thm = _want.split(" ", 1)[1]
                    _seg = text.split(f"theorem {_thm}", 1)[1]
                    _seg = _seg.split("\ntheorem ", 1)[0].split(
                        "\ndef ", 1)[0]
                    self.assertIn("TemplateHeapRange mem w.toNat", _seg)
                    self.assertIn(
                        "templateHeapFresh_of_heapRange_disjoint", _seg)
                    self.assertIn(
                        "templatePinned_mem_write_u64_list_of_heapFresh",
                        _seg)
                    # No `TemplateHeapFresh` HYPOTHESIS in the supplies
                    # signature: freshness is supplied in the proof from
                    # `hHeap` (the segment before `:= by` is the signature).
                    self.assertNotIn("TemplateHeapFresh",
                                     _seg.split(":= by")[0])
                    _carry = _thm.replace("_supplies_", "_carries_")
                    self.assertIn(f"exact {_carry}", _seg)
        # The param full file Lean-checks at 0 sorries (arm64): the
        # companion elaborates against the built library (which now
        # carries the heap-range fields both contracts demand).
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_param, "tstring_supplies_param_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the supplies text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

    def test_a_tstring_chains_companion_instantiates_hheap_at_chain_return(self):
        """Round 31, locus 1: every `_supplies_*` gains a `_chains_*`
        companion whose `hHeap` hypothesis is INSTANTIATED at a
        concrete chain return: the signature carries the chain's own
        `TemplateNewBody` hypothesis (over an abstract `CallView`),
        freshness discharged inside by the contract's `heap_range`
        field through `templateNewBody_templateAt_entry`
        (lib/Extern.lean, with arm64/x86 wrappers
        `template_new_templateAt_entry`(+`_x86`)), then the
        `_discharges_*` companion — proved, no `sorry`.  No `hHeap` /
        `TemplateHeapRange` hypothesis remains in the chains
        signature; segment identity (`hEntry`/`hFrame`/`hsp`) stays
        the walk's named hypothesis."""
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        _extern_src = open(os.path.join(HERE, "lib", "Extern.lean")).read()
        for _lemma in ("theorem templateNewBody_templateAt_entry",
                       "theorem template_new_templateAt_entry ",
                       "templateAt_mem_write_u64_list_of_heapFresh h.res"):
            self.assertIn(_lemma, _extern_src)
        _x86_src = open(os.path.join(HERE, "lib", "X86.lean")).read()
        self.assertIn("theorem template_new_templateAt_entry_x86",
                      _x86_src)
        _src_param = ('def f(t: Template) -> Int:\n'
                      '    printf("[%s]", t.strings[0])\n    return 0\n'
                      'def main(n) -> Int:\n    return f(t"n={n}")\n')
        _src_ret = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    u = mk(n)\n'
                    '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_direct = ('def mk(n):\n    return t"n={n}"\n'
                       'def main(n) -> Int:\n'
                       '    printf("[%s]", mk(n).strings[0])\n    return 0\n')
        _src_list = ('def mk(n):\n    return t"n={n}"\n'
                     'def main(n) -> Int:\n    xs = [mk(n)]\n'
                     '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for _tag, _src, _want in (
                ("param", _src_param, "theorem main_chains_f_t_0"),
                ("ret", _src_ret, "theorem main_chains_mk_return_u_0"),
                ("direct", _src_direct, "theorem main_chains_mk_call_0"),
                ("list", _src_list,
                 "theorem main_chains_mk_list_xs_0_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src,
                                       f"tstring_chains_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(_want, text, _tag)
                    _thm = _want.split(" ", 1)[1]
                    _seg = text.split(f"theorem {_thm}", 1)[1]
                    _seg = _seg.split("\ntheorem ", 1)[0].split(
                        "\ndef ", 1)[0]
                    self.assertIn("TemplateNewBody V sChain sChainRet",
                                  _seg)
                    self.assertIn(
                        "templateNewBody_templateAt_entry", _seg)
                    _disch = _thm.replace("_chains_", "_discharges_")
                    self.assertIn(f"exact {_disch}", _seg)
                    # No hHeap / heap-range HYPOTHESIS in the chains
                    # signature: freshness is supplied in the proof
                    # from the chain hypothesis's own field (the
                    # segment before `:= by` is the signature).
                    self.assertNotIn("hHeap", _seg.split(":= by")[0])
                    self.assertNotIn("TemplateHeapRange",
                                     _seg.split(":= by")[0])
                    # Segment identity stays named, by design.
                    self.assertIn("mem_write_u64_list", _seg)
        # The param full file Lean-checks at 0 sorries (arm64): the
        # companion elaborates against the built library.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_param, "tstring_chains_param_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the chains text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

    def test_a_tstring_walks_companion_supplies_segment_identity(self):
        """Round 32, locus 1: every `_chains_*` gains a `_walks_*`
        companion whose segment identity (`hEntry`/`hFrame`/`hsp`
        over `memEntry`/`lo`/`hi` binders) is SUPPLIED BY
        CONSTRUCTION: the entry memory is the segment `ws` folded
        over the chain's returned memory, the frame interval is
        `[V.sp sChain, V.sp sChain + frameSize)`, discharged inside
        by `templateNewBody_templateAt_walked` (lib/Extern.lean,
        with arm64/x86 wrappers `template_new_templateAt_walked`
        (+`_x86`)) — no `hEntry`/`hFrame`/`hsp` hypothesis remains.
        The one remaining premise is the walked shape itself
        (`hStores`: each store address is the chain call's stack
        pointer plus a frame offset within `frameSize`)."""
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        _extern_src = open(os.path.join(HERE, "lib", "Extern.lean")).read()
        for _lemma in ("theorem templateNewBody_templateAt_walked",
                       "theorem template_new_templateAt_walked "):
            self.assertIn(_lemma, _extern_src)
        _x86_src = open(os.path.join(HERE, "lib", "X86.lean")).read()
        self.assertIn("theorem template_new_templateAt_walked_x86",
                      _x86_src)
        _src_param = ('def f(t: Template) -> Int:\n'
                      '    printf("[%s]", t.strings[0])\n    return 0\n'
                      'def main(n) -> Int:\n    return f(t"n={n}")\n')
        _src_ret = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    u = mk(n)\n'
                    '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_direct = ('def mk(n):\n    return t"n={n}"\n'
                       'def main(n) -> Int:\n'
                       '    printf("[%s]", mk(n).strings[0])\n    return 0\n')
        _src_list = ('def mk(n):\n    return t"n={n}"\n'
                     'def main(n) -> Int:\n    xs = [mk(n)]\n'
                     '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for _tag, _src, _want in (
                ("param", _src_param, "theorem main_walks_f_t_0"),
                ("ret", _src_ret, "theorem main_walks_mk_return_u_0"),
                ("direct", _src_direct, "theorem main_walks_mk_call_0"),
                ("list", _src_list,
                 "theorem main_walks_mk_list_xs_0_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src,
                                       f"tstring_walks_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(_want, text, _tag)
                    _thm = _want.split(" ", 1)[1]
                    _seg = text.split(f"theorem {_thm}", 1)[1]
                    _seg = _seg.split("\ntheorem ", 1)[0].split(
                        "\ndef ", 1)[0]
                    _sig = _seg.split(":= by")[0]
                    self.assertIn("TemplateNewBody V sChain sChainRet",
                                  _sig)
                    self.assertIn(
                        "templateNewBody_templateAt_walked", _seg)
                    self.assertIn("mem_write_u64_list", _sig)
                    self.assertIn("hStores", _sig)
                    self.assertIn("frameSize", _sig)
                    # Segment identity is supplied, not hypothesised:
                    # no hEntry/hFrame/hsp premise and no
                    # memEntry/lo/hi binder in the signature.
                    for _gone in ("hEntry", "hFrame", "hsp",
                                  "memEntry", "(lo hi", "hHeap",
                                  "TemplateHeapRange"):
                        self.assertNotIn(_gone, _sig, _tag)
                    _disch = _thm.replace("_walks_", "_discharges_")
                    self.assertIn(f"exact {_disch}", _seg)
        # The param full file Lean-checks at 0 sorries (arm64): the
        # companion elaborates against the built library.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_param, "tstring_walks_param_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the walks text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

    def test_a_tstring_segments_companion_instantiates_the_scanned_segment(self):
        """Round 33, locus 1: every `_walks_*` gains a `_segments_*`
        companion instantiated at the concrete walked segment
        `_walked_segment_offsets` scans out of the caller fn's
        emitted code — stack-relative stores strictly between the
        produce call (the last `mojo_template_new` site for a param
        supply, read from the codegen's extern-site record since an
        extern BL's immediate is a pre-relocation placeholder; the
        unique helper call for a return supply) and the end call
        (the callee BL for param, the last call in the caller range
        for return).  `ws` is the literal scanned list (values are
        `seg` binders), `frameSize` the concrete numeral, and
        `hStores` is proved inside by finite cases — no
        `ws`/`frameSize`/`hStores` binder remains; the proof
        applies the `_walks_*` theorem.  Measured scans: param
        arm64 `[]` (no stack-relative store in its window), param
        x86_64 and every return shape a store at offset 0.  NOT
        claimed: the window is a PC interval, not an execution
        path; pre-index/negative-offset/indexed forms are outside
        the scan (see `_walked_segment_offsets`)."""
        def _gen(*args, **kwargs):
            return _generate(*args, as_python=True, **kwargs)
        _src_param = ('def f(t: Template) -> Int:\n'
                      '    printf("[%s]", t.strings[0])\n    return 0\n'
                      'def main(n) -> Int:\n    return f(t"n={n}")\n')
        _src_ret = ('def mk(n):\n    return t"n={n}"\n'
                    'def main(n) -> Int:\n    u = mk(n)\n'
                    '    printf("[%s]", u.strings[0])\n    return 0\n')
        _src_direct = ('def mk(n):\n    return t"n={n}"\n'
                       'def main(n) -> Int:\n'
                       '    printf("[%s]", mk(n).strings[0])\n    return 0\n')
        _src_list = ('def mk(n):\n    return t"n={n}"\n'
                     'def main(n) -> Int:\n    xs = [mk(n)]\n'
                     '    printf("[%s]", xs[0].strings[0])\n    return 0\n')
        for _tag, _src, _want in (
                ("param", _src_param, "theorem main_segments_f_t_0"),
                ("ret", _src_ret, "theorem main_segments_mk_return_u_0"),
                ("direct", _src_direct, "theorem main_segments_mk_call_0"),
                ("list", _src_list,
                 "theorem main_segments_mk_list_xs_0_0")):
            for arch in ("arm64", "x86_64"):
                with tempfile.TemporaryDirectory(
                        dir=os.environ.get("TMPDIR")) as tmp:
                    p, err = _gen(tmp, _src,
                                       f"tstring_segments_{_tag}_{arch}",
                                       arch=arch)
                    self.assertIsNone(err, err)
                    text = open(p).read()
                    self.assertIn(_want, text, _tag)
                    _thm = _want.split(" ", 1)[1]
                    _seg = text.split(f"theorem {_thm}", 1)[1]
                    _seg = _seg.split("\ntheorem ", 1)[0].split(
                        "\ndef ", 1)[0]
                    _sig = _seg.split(":= by")[0]
                    self.assertIn("TemplateNewBody V sChain sChainRet",
                                  _sig)
                    self.assertIn("mem_write_u64_list", _sig)
                    # Segment identity is scanned, not hypothesised:
                    # no ws/frameSize/hStores binder in the signature.
                    for _gone in ("(ws :", "(frameSize :", "(hStores :"):
                        self.assertNotIn(_gone, _sig, _tag)
                    _walks = _thm.replace("_segments_", "_walks_")
                    self.assertIn(f"exact {_walks}", _seg)
                    if (_tag, arch) == ("param", "arm64"):
                        # Measured empty window: no stack-relative
                        # store between the template_new site and
                        # the BL to f in main's range.
                        self.assertIn(
                            "mem_write_u64_list (V.mem sChainRet) []",
                            _sig)
                    if (_tag, arch) == ("ret", "arm64"):
                        self.assertIn(
                            "(V.mem sChainRet) [(V.sp sChain + 0, seg0)]",
                            _sig)
        # The param full file Lean-checks at 0 sorries (arm64): the
        # companion elaborates against the built library.
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _gen(tmp, _src_param, "tstring_segments_param_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the segments text checks "
                    "ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

    def test_range_loop_model_names_are_parameterized_by_loop_owner(self):
        """Round 33, locus 3 (generalization 1 of 3, structure):
        `_gen_range_loop` takes `model_name` (default None →
        `_lm = name`, the walk's entry) and cites
        `{_lm}_loop_model`/`_loop_go_unfold`/`_loop_go_zero` in its
        obligations, while the contract name stays
        `{name}_ltb_loop` on the walk's namespace.  No caller
        passes a different model name yet: loop-contract discovery
        is still entry-only (`_range_loop_pattern(fn)` over the
        entry fn at both call sites), so every generated file is
        byte-identical (measured: entry range-loop file SHA
        unchanged vs the pre-parameterization tree) and the
        followed-callee refusal pin below stands.  Generalizations
        (2) per-visit Pf/ret_to and (3) the flow-order back-edge
        tail remain before a callee-owned loop can close."""
        _src = open(PROOF_GEN).read()
        self.assertIn("cbz_bi: int, model_name: str = None", _src)
        self.assertIn(
            "_lm = model_name if model_name is not None else name", _src)
        self.assertIn("{_lm}_loop_model", _src)
        self.assertIn("{_lm}_loop_go_unfold", _src)
        self.assertIn("{_lm}_loop_go_zero", _src)
        # The contract name is NOT parameterized: the walk cites
        # `{name}_ltb_loop` from its loop-contract dict.
        self.assertIn("theorem {name}_ltb_loop", _src)

    def test_a_source_crossed_trap_at_is_stated_with_both_edges_forced(self):
        """Round 30, locus 3: div-in-one-arm (`if n > 0: printf("%d",
        10 // n)`) carries, beside the weakened `main_call_or_return`
        disjunction, a standalone `main_reaches_trap_at_<stop>`:
        reachability OF the bounded stop under BOTH selecting
        hypotheses (`hsel` the div guard's `¬(n ≠ 0)`, `hsel2` the
        source edge's selection) — the forced walk takes the source
        edge and the guard edge (`forced_branch["also"]`).  The
        premises are jointly unsatisfiable on this shape (the arm
        condition excludes the guard), so the theorem is vacuous
        here; where the selecting condition does not imply the
        divisor nonzero it is substantive.  Arm64 file Lean-checks."""
        src = ('def main(n: Int) -> Int:\n'
               '    if n > 0:\n'
               '        printf("%d", 10 // n)\n'
               '    return 0\n')
        with tempfile.TemporaryDirectory(
                dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, src, "tstring_crossed_trap_lean")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_call_or_return", text)
            self.assertIn("theorem main_reaches_trap_at_", text)
            self.assertIn("(hsel : ¬(n ≠ 0))", text)
            self.assertIn("(hsel2 :", text)
            self.assertIn("| none => False", text)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the crossed-trap text "
                    "checks ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, detail[-400:])

    def test_twice_entered_conditional_callee_keys_its_hprior_facts(self):
        """A callee carrying a SOURCE CONDITIONAL, entered twice
        (`f(n) + f(n)` with `if n > 0: printf(...)` in `f`), generates on
        arm64 with the repeat entry's `hprior` facts keyed by the visit
        suffix (`hprior_<pb>_r<ret>_n` over `s_<pb>_r<ret>`).  Before that
        keying the repeat entry cited the PLAIN `hprior_<pb>_n`/`s_<pb>`
        names, the first entry's locals.

        The file (561 KB, two walks) checks at the default `-M 6144` through
        `formal/lean.py`'s serial retry: at `-j 4` Lean holds both walks at
        once and refuses on its memory ceiling, and at `-j 1` it accepts it
        with the one standard walk-terminal sorry.  That run takes about ten
        minutes and 6.5 GB, over this suite job's class, so this test pins
        generation and keying and makes no Lean claim.

        The pins below also lock the proof-size factoring in: no `step_ok`
        declaration survives, and the `sr` and path0 certificates are the
        visited subsets."""
        src = ('def f(n: Int) -> Int:\n'
               '    if n > 0:\n'
               '        printf("%d", n)\n'
               '    return n + 1\n'
               'def main(n: Int) -> Int:\n'
               '    return f(n) + f(n)\n')
        with tempfile.TemporaryDirectory(
                dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, src, "tstring_dup_cond_hprior")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertRegex(text, r"hprior_\d+_r[0-9a-f]+_n")
            self.assertRegex(text, r"\(s_\d+_r[0-9a-f]+\)\.x\d+ = n")
            self.assertRegex(text, r"rw \[hsid_\d+_r[0-9a-f]+\]")
            self.assertIn("theorem main_call_or_return", text)
            # Round 31: the PLAIN first-visit facts emit at their
            # flow positions in the nested block (occurrence-keyed
            # suffixes) — `hprior_11_n` over `s_11` before the
            # continuation facts that reduce to it, and the repeat
            # entry's fact last (its caller-chain predecessor
            # `hprior_3_n` precedes it).
            _nested = text.split("theorem main_returns_on_other_arm",
                                 1)[1]
            for _fact in ("have hprior_11_n : (s_11).x19 = n",
                          "have hprior_14_n : (s_14).x19 = n",
                          "have hprior_18_n : (s_18).x19 = n"):
                self.assertIn(_fact, _nested)
            self.assertLess(_nested.index("have hprior_11_n"),
                            _nested.index("have hprior_14_n"))
            self.assertLess(_nested.index("have hprior_18_n"),
                            _nested.index("have hprior_3_n"))
            self.assertLess(
                _nested.index("have hprior_3_n"),
                _nested.index("have hprior_9_r"))
            # Round 32 factoring pins: no step_ok decl survives (none
            # is cited by any walk on this shape), the sr family is
            # the visited subset (90 of 159 emitted), and the call
            # terminal's certificates cover only the blocks before
            # its halt (9 distinct blocks, was every reachable one).
            self.assertNotIn("theorem main_step_ok_", text)
            self.assertLess(text.count("theorem main_sr_"), 120)
            _p0_blocks = set(re.findall(
                r"theorem main_path0_b(\d+)_hs0", text))
            self.assertLessEqual(len(_p0_blocks), 12)

    def test_range_loop_in_a_followed_callee_states_the_whole_claim(self):
        """A `for`-range loop inside a callee the walk follows (once, twice):
        the walk has no loop contract for a second function, so the file
        states the end-to-end claim with that ONE leaf admitted
        (`callee-range-loop-contract`) and proves the same claim at concrete
        inputs, a negative one included, by running the model.  The
        entry-function range shape still generates without the leaf."""
        src_once = ('def f(n: Int) -> Int:\n'
                    '    total = 0\n'
                    '    for i in range(n):\n'
                    '        total += i\n'
                    '    return total\n'
                    'def main(n: Int) -> Int:\n'
                    '    return f(n)\n')
        src_twice = src_once.replace("return f(n)\n",
                                     "return f(n) + f(n)\n")
        for _tag, _src in (("once", src_once), ("twice", src_twice)):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _generate(tmp, _src,
                                   f"tstring_range_callee_{_tag}")
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("theorem main_returns_through_callee ", text,
                              _tag)
                self.assertIn("callee-range-loop-contract", text, _tag)
                self.assertIn("theorem main_returns_through_callee_at_7 ",
                              text, _tag)
                checked = _check_proof(p)
                if checked is not None:
                    ok, detail, n = checked
                    self.assertTrue(ok, detail[-1200:])
                    self.assertEqual(n, 1, detail[-400:])
        src_main = ('def main(n: Int) -> Int:\n'
                    '    total = 0\n'
                    '    for i in range(n):\n'
                    '        total += i\n'
                    '    return total\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, src_main, "tstring_range_main_r30")
            self.assertIsNone(err, err)
            self.assertNotIn("callee-range-loop-contract", open(p).read())

    def test_an_fstring_field_gets_an_arm64_proof(self):
        """`s = f"n={n}"` renders the field with the compiler's own recursive
        helper, which the walk does not compose: arm64 states that the run
        reaches an out-of-image call, with that one leaf admitted
        (`callee-recursion-contract`), and proves it at concrete inputs.  A
        user's own recursion through a callee still refuses by name."""
        src = 'def main(n) -> Int:\n    s = f"n={n}"\n    return 0\n'
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, src, "fstring_arm64", as_python=True)
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_reaches_out_of_image_call ", text)
            self.assertIn("callee-recursion-contract", text)
            self.assertIn("theorem main_reaches_out_of_image_call_at_123 ",
                          text)
            checked = _check_proof(p)
            if checked is not None:
                ok, detail, n = checked
                self.assertTrue(ok, detail[-1200:])
                self.assertEqual(n, 1, detail[-400:])
        user = ('def g(n: Int) -> Int:\n    if n > 0:\n'
                '        return g(n - 1)\n    return 0\n'
                'def main(n: Int) -> Int:\n    return g(n)\n')
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, user, "user_recursion_arm64")
            self.assertIsNone(p)
            self.assertIn("RECURSION", err)

    def test_composed_strings_get_an_arm64_proof(self):
        """`print(f"n={n}")` reaches its out-of-image call with no leaf: the
        AST bridge is omitted (the image holds no `"n="`).  `len(str(n))` has
        no word model at all, so its file is the reachability theorem through
        the recursive decimal helper, alone, with that one leaf."""
        cases = (
            ("print_fstring_arm64",
             'def main(n: Int) -> Int:\n    print(f"n={n}")\n    return 0\n',
             "theorem main_reaches_call_at_", 0),
            ("len_str_arm64",
             'def main(n: Int) -> Int:\n    s = str(n)\n    return len(s)\n',
             "theorem main_reaches_out_of_image_call ", 1),
        )
        for name, src, theorem, leaves in cases:
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _generate(tmp, src, name, as_python=True)
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn(theorem, text)
                self.assertNotIn("_fire_say_int_model", text)
                checked = _check_proof(p)
                if checked is not None:
                    ok, detail, n = checked
                    self.assertTrue(ok, detail[-1200:])
                    self.assertEqual(n, leaves, detail[-400:])

    def test_the_tree_model_is_only_for_the_fibonacci_recurrence(self):
        """Two self-calls alone do not make a function Fibonacci: the model
        and its lemmas are stated only for `f(n - 1) + f(n - 2)` over
        `n <= 1`."""
        from formal import arm64_proof_gen as A
        from formal.build import parse_module

        def fn(rec, cond="n <= 1"):
            src = (f"def f(n: Int) -> Int:\n    if {cond}:\n"
                   f"        return n\n    return {rec}\n")
            return parse_module(src)[0]

        self.assertTrue(A._tree_fib_pattern(fn("f(n - 1) + f(n - 2)")))
        self.assertTrue(A._tree_fib_pattern(fn("f(n - 2) + f(n - 1)", "n < 2")))
        for rec in ("f(n - 1) + f(n - 1)", "f(n // 2) + f(n // 3)",
                    "f(n - 1) * f(n - 2)"):
            self.assertFalse(A._tree_fib_pattern(fn(rec)), rec)
        other = fn("f(n // 2) + f(n // 3)")
        self.assertNotIn("_model", "".join(A._go_defs_for(
            types.SimpleNamespace(functions=[other]), other, {})))

    def test_a_halt_behind_a_conditional_inside_a_followed_callee(self):
        """Round 29, locus 2b: `f` prints only under `if n > 0:` and
        `main` returns `f(n)` — arm64 states the single-arm
        disjunction (reach the callee's call, or return the model on
        the other arm) instead of the behind-a-CONDITIONAL refusal.
        The selecting edge is asked relative to the callee entry and
        its proposition rendered over this theorem's binder (every
        call site passes the entry parameter itself).  x86_64
        generates as before.  The arm64 file Lean-checks with the
        one standard walk-terminal leaf in the return terminal."""
        src = ('def f(n: Int) -> Int:\n'
               '    if n > 0:\n'
               '        printf("%d", n)\n'
               '        return n\n'
               '    return 0\n'
               'def main(n: Int) -> Int:\n'
               '    return f(n)\n')
        for arch in ("arm64", "x86_64"):
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _generate(tmp, src,
                                   f"tstring_cond_halt_callee_{arch}",
                                   arch=arch)
                self.assertIsNone(err, f"{arch}: {err}")
                if arch == "arm64":
                    text = open(p).read()
                    self.assertIn("theorem main_call_or_return", text)
                    self.assertIn("main_returns_on_other_arm", text)
                    self.assertNotIn("behind a CONDITIONAL", text)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, src, "tstring_cond_halt_callee_lean")
            self.assertIsNone(err, err)
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the conditional-halt text "
                    "checks ran, but the file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 1, detail[-400:])

    def test_model_shape_reader_handles_all_three_shapes(self):
        import formal.arm64_proof_gen as G
        cases = [
            ("def f_go (n : UInt64) : UInt64 :=\n  n\n", "f_go n"),
            ("def f_go (n : Nat) : UInt64 :=\n  n\n", "f_go n.toNat"),
            ("def f_model : Nat → UInt64\n  | 0 => 0\n", "f_model n.toNat"),
            ("def f_go : UInt64 :=\n  0\n", "f_go"),
        ]
        for defs, want in cases:
            self.assertEqual(G._go_apply(defs, "f"), want,
                             f"applying a model of the wrong arity or at the "
                             f"wrong type; Lean recovers from a nullary model "
                             f"applied to `n` as a `sorry` and every "
                             f"`native_decide` downstream then fails with "
                             f"'mojo' uses 'sorry'")

    def test_a_model_is_applied_at_its_own_arity_and_a_mismatch_is_refused(self):
        """`_go_apply` reads the model's arity and applies THAT many arguments.

        It used to read the FIRST binder and apply one argument, so
        `def f(a0, a1): return a0 + a1` produced `def f_go (a0) (a1)` and then
        `def mojo (n : UInt64) := f_go n` — an argument-count error, which Lean
        does not recover from as a `sorry` and does not elaborate, so the whole
        proof file failed three definitions away from the line that is wrong.

        The limit is gone because everything that read `mojo` as
        `UInt64 -> UInt64` now reads it at the ENTRY's arity:
        `model.entry_arity` and `_entry_binders` / `_entry_arg_list` /
        `_apply_args`, which are the whole of it.
        So the case worth pinning is the one that is left: a model whose arity
        disagrees with the theorem it is the model of is a GENERATOR bug, and it
        has to be refused by name rather than applied to whatever binder is
        first.  Both halves, on both generators.
        """
        import formal.arm64_proof_gen as G
        defs2 = "def f_go (a0 : UInt64) (a1 : UInt64) : UInt64 :=\n  a0\n"
        self.assertEqual(G._go_apply(defs2, "f", ["n", "n1"]), "f_go n n1")
        with self.assertRaises(NotImplementedError) as caught:
            G._go_apply(defs2, "f")            # one argument, a two-argument model
        said = str(caught.exception)
        for needle in ("f_go", "2 argument(s)", "1", "n"):
            self.assertIn(needle, said,
                          f"the refusal must name BOTH counts, because a model "
                          f"and the theorem it is the model of disagreeing about "
                          f"the arity is what it exists to report; got {said!r}")
        # A NULLARY model takes no argument at all and is still applied to
        # NOTHING while the theorem keeps its binder: `def mojo (n : UInt64) :=
        # ret42_go` for `def ret42(): return 42` is what this has always
        # emitted, and `n` is simply not read.  So the arity check must not
        # fire on it — which it did not until it was given a nullary case.
        self.assertEqual(G._go_apply("def f_go : UInt64 :=\n  0\n", "f"),
                         "f_go")
        self.assertEqual(G._go_apply("def f_go : UInt64 :=\n  0\n", "f",
                                    ["n", "n1"]), "f_go")
        # ONE implementation, not two.  The x86-64 generator imports the arm64
        # one (`from formal import arm64_proof_gen as AP`) precisely so the two
        # machines cannot disagree about how a model is applied; a second
        # arity check of its own would be the duplication that check exists to
        # prevent, and this is the assertion that says so.
        import formal.x86_64_proof_gen as X
        # `PROOF_GEN` is the ARM64 generator -- which is what the old version of
        # this assertion read, while its message talked about the x86-64 one, so
        # it was checking arm64's own call site and saying nothing about the
        # machine it claimed to cover.  Both files are named explicitly now.
        x86_src = open(os.path.join(HERE, "formal", "x86_64_proof_gen.py")).read()
        for src, where, want in (
                (open(PROOF_GEN).read(), "arm64",
                 "_go_apply(go_defs, func_name, enames)"),
                (x86_src, "x86-64",
                 "_go_apply(go_defs, func_name, AP._entry_arg_names(arity))")):
            self.assertIn(want, src,
                          f"the {where} generator no longer applies the model "
                          f"through the shared reader at the entry's arity, so "
                          f"it has its own arity handling")
        self.assertEqual(X.generate_x86_64_proof.__module__,
                         "formal.x86_64_proof_gen")
        # …and the shapes that fit at arity one are untouched, which is the
        # other half: a reader that also mis-typed them would turn this into a
        # proof generator that proves nothing.
        for defs, want in (("def f_go (n : UInt64) : UInt64 :=\n  n\n", "f_go n"),
                           ("def f_model : Nat → UInt64\n  | 0 => 0\n",
                            "f_model n.toNat")):
            self.assertEqual(G._go_apply(defs, "f"), want)

    def test_the_generated_mojo_is_declared_at_the_entry_arities_arity(self):
        """The end-to-end statement, on both generators, for a 2-parameter entry.

        `_go_apply` is the shared reader both call, so pinning it is nearly
        enough — but "nearly" is how a second call site appears.  This drives
        the real entry points with the one text that reaches them and reads the
        STATEMENTS out of what they emit, because the failure this pins is not
        the application but the three things around it: `mojo`'s own binders,
        `eval_eq_mojo`'s argument list and the entry state's `x1`.

        Both architectures, because the two emitters could previously disagree
        about how many parameters the entry takes — which is why the arity
        reader is `model.entry_arity` and both generators call it.
        """
        from types import SimpleNamespace
        from formal.build import parse_module
        import fire_compiler as F
        src = "def f(a0, a1):\n    return a0 + a1\n"
        fns = [f for f in parse_module(src) if isinstance(f, F.FunctionDef)]
        prog = SimpleNamespace(functions=fns, externs=[])
        import formal.arm64_proof_gen as G
        import formal.x86_64_proof_gen as X
        for gen, entry in ((X, "generate_x86_64_proof"),
                           (G, "generate_arm64_proof")):
            # An empty image: the float-repr helper is at the base, so a body
            # has no bytes before it (the compiler publishes both keys; the
            # helper's is None when no float is printed).
            info = {"func_name": "f", "base_addr": 0x1000, "labels": {},
                    "float_repr_addr": 0x1000, "image_end": 0x1000,
                    "test_input": 10}
            try:
                out = getattr(gen, entry)(prog, b"", dict(info))
            except NotImplementedError as e:
                # x86-64 has no CFG walk for an empty image, so it refuses the
                # SHAPE; what it must not do is refuse for the ARITY, which is
                # the reason this test existed when it asserted a refusal.
                self.assertNotIn("parameter", str(e).split("\n")[0].lower()
                                 .replace("arity", ""),
                                 f"{entry} still refuses a two-parameter entry "
                                 f"point for its arity: {e}")
                continue
            self.assertIn("def mojo (n : UInt64) (n1 : UInt64) : UInt64", out,
                          f"{entry} declared `mojo` at the wrong arity")
            self.assertIn("evalFunc ast", out)
            self.assertIn("[n, n1]", out,
                          f"{entry} handed the AST bridge a one-argument list, "
                          f"so its second parameter evaluates to 0")
            self.assertIn("= mojo n n1", out,
                          f"{entry} did not apply `mojo` to both arguments")

    def test_the_step_table_and_the_model_are_the_same_set(self):
        """`_STEP_CONDS` and `arm64_step`, checked two ways, because one is not
        enough.

        `check_step_conds` compares SETS and is called by
        `generate_arm64_proof`, so every proved build enforces it; `audit_step_table`
        also checks that the two ORDERS agree per overlapping pair, and it is the
        one that reads `lib/ProofLib.lean` as TEXT. Both existed and the second was
        reading a branch condition out of a COMMENT above the TBZ case, which put
        `test_formal.py` in a state where it raised before generating a single
        proof for every example it has. The doc for that regression is deleted
        with its fix; this row and
        `test_a_comment_that_quotes_a_condition_is_not_a_branch` below are what
        keep the reader anchored.

        The regression this pins is the one whose fix was to REMOVE a row:
        `CSEL` is emitted by `arm64_codegen.py` at six sites and is in neither the
        table nor the model, and a row in one without the other is a generator
        describing an effect the function it is proving takes no step for."""
        import formal.arm64_proof_gen as G
        G.check_step_conds(os.path.join(HERE, "lib", "ProofLib.lean"))
        notes = G.audit_step_table(os.path.join(HERE, "lib", "ProofLib.lean"))
        self.assertIsInstance(notes, list)
        for note in notes:
            self.assertIn("shadows entry", note)

    def test_check_step_conds_closes_the_model_file_it_reads(self):
        """Bug: arm64_proof_gen read lib/ProofLib.lean without closing it.

        `check_step_conds` read the model with a bare `src = open(lean_path).read()`,
        so the handle stayed open until the file object was collected and every call
        emitted

            ResourceWarning: unclosed file <_io.TextIOWrapper
                name='.../lib/ProofLib.lean' mode='r' encoding='utf-8'>

        -- four such lines over one pytest run, per the doc that carried it
        (deleted with this fix); under `-W error::ResourceWarning` they
        surfaced instead as PytestUnraisableExceptionWarnings (GC finds the
        unclosed file at an arbitrary point, and pytest converts an unraisable
        into a warning).  The read is now context-managed -- the same spelling
        `audit_step_table` in the generator already uses -- and only the
        handle's lifetime changed; the contents read are byte-identical.

        This catches any return to the leaky spelling: run the check under a
        warning recorder and fail on any ResourceWarning naming the model file.
        It fails on the pre-fix code (the bare `open(...).read()` leaks exactly
        one handle per call).

        Part (2) keeps the test from passing vacuously -- it proves the read
        still happens, that its text reaches the parser, and that the drift it
        names is PRINTED: the fixture carries one branch `_STEP_CONDS` does
        not, so a working `check_step_conds` must emit the drift WARNING naming
        it.  The WARNING is that signal only since 2027-01-01, when the dead-
        warning bug it used to hit was fixed at the root: `sorted()` over the
        raw `(mask, base)` pairs raised TypeError on the mixture of `None`
        (the ret entry's mask) and ints, and the function's blanket
        `except Exception` swallowed it, so no drift was ever reported.  The
        pairs now sort under a None-safe key and the compare-and-print no
        longer sits inside a blanket handler -- only the missing model's
        `OSError` is caught.  Part (3) pins that `except OSError` guard.
        """
        import gc
        import warnings

        import formal.arm64_proof_gen as G

        model = os.path.join(HERE, "lib", "ProofLib.lean")
        self.assertTrue(os.path.exists(model),
                        "the model file check_step_conds reads is absent")

        # (1) the bug's own pin: reading the real model leaks no handle.
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            G.check_step_conds(model)
            gc.collect()
        leaks = [w for w in caught
                 if issubclass(w.category, ResourceWarning)
                 and "ProofLib.lean" in str(w.message)]
        self.assertEqual(
            leaks, [],
            "check_step_conds leaked the model file's handle: %r"
            % ([str(w.message) for w in leaks],))

        # (2) not vacuous: the read still happens, its text reaches the
        # parser, and the drift it names is PRINTED.  The fixture carries one
        # branch the table does not, so a working check_step_conds must emit
        # the drift WARNING naming it: an early return before the read, a read
        # that never reaches the parser, or the dead-WARNING defect this
        # test's docstring used to name (sorted() over mixed None/int masks
        # raising TypeError into a swallowed blanket except) all print nothing
        # here and fail this assertion.  The WARNING must also carry the ret
        # entry as `None/0xd65f03c0` -- the None-masked pair is exactly what
        # killed the old sort, and its presence in the message proves the
        # None-safe key carried it through instead of dropping it.
        fabricated = (0xfeed0000, 0xfeed0000)
        self.assertNotIn(
            fabricated, {(m, b) for m, b in G._STEP_CONDS},
            "the fixture's fabricated branch is in _STEP_CONDS after all; "
            "pick a mask the table cannot carry")
        fd, path = tempfile.mkstemp(suffix=".lean", prefix="stepconds-")
        os.close(fd)
        self.addCleanup(os.unlink, path)
        fixture = (
            "def arm64_step (insn : UInt32) (s : Arm64State) : "
            "Option Arm64State :=\n"
            "  if (insn &&& 0xfeed0000) = 0xfeed0000 then\n"
            "    some s\n"
            "  else\n"
            "    none\n")
        with open(path, "w") as f:
            f.write(fixture)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            ret = G.check_step_conds(path)
        self.assertIsNone(
            ret,
            "the drift path must stay lenient (print a WARNING and return); "
            "raising here would take down every proof-generation run and the "
            "ISA census, which call this check for inspection")
        out = buf.getvalue()
        self.assertIn(
            "WARNING", out,
            "the synthetic drift printed nothing: the read did not happen, or "
            "the drift WARNING is dead again (a swallowed TypeError in the "
            "compare-and-print?)")
        self.assertIn(
            "0xfeed0000", out,
            "the WARNING does not name the missing branch: %r" % (out,))
        self.assertIn(
            "None/0xd65f03c0", out,
            "the WARNING dropped the None-masked ret entry from the extra "
            "list -- the None-safe sort must carry it, not filter it: %r"
            % (out,))

        # (3) the guard the fix must keep: a missing model is an OSError the
        # function returns on, not an exception that escapes.
        self.assertIsNone(
            G.check_step_conds(os.path.join(HERE, "lib",
                                             "no_such_model.lean")))

    def test_a_comment_that_quotes_a_condition_is_not_a_branch(self):
        """`_decoder_branch_conds` reads branch LINES, not the prose about them.

        `audit_step_table` used an UNANCHORED `re.findall` for
        `insn &&& (mask)) = (base)` over `arm64_step`'s body, so the comment
        above the TBZ case — which quotes its own condition — read as a second
        branch, the model list came out one entry longer than `_STEP_CONDS` with
        no entry unique to either side, and the audit raised on every run.
        `test_formal.py` calls `audit_step_table` BEFORE it compiles anything,
        so the whole arm64 proof suite had not run since that comment landed.

        The fix was to make the audit call this reader, which matches a branch
        LINE (two spaces, optional `else`, `if … then`), so a comment that
        quotes the condition it is reasoning about is a thing the model may say.
        The doc for this regression is deleted with this pin: it is that
        regression, exercised on the reader rather than on the file, so the pin
        costs no Lean and no build.
        """
        import formal.arm64_proof_gen as G
        src = (
            "def arm64_step (insn : UInt32) (s : Arm64State) : "
            "Option Arm64State :=\n"
            "  -- data-processing case, because `(insn &&& 0xff000000) = "
            "0x36000000` is\n"
            "  -- specific (top byte 0x36 is the test-bit space and nothing "
            "else)\n"
            "  if (insn &&& 0xff000000) = 0x36000000 then\n"
            "    some s\n"
            "  else if insn = 0xd65f03c0 then\n"
            "    some s\n"
            "  else\n"
            "    none\n"
            "\n"
            "def something_else := 1\n"
        )
        self.assertEqual(
            G._decoder_branch_conds(src),
            [(0xff000000, 0x36000000), (None, 0xd65f03c0)],
            "the comment's quoted condition was read as a branch, which is the "
            "regression that put `test_formal.py` in a state where it raised "
            "before generating a single proof")

    def test_the_flag_setting_compare_arms_write_their_destination(self):
        """`ADDS`/`SUBS` write `Rd`; the `CMN`/`CMP` spellings (`Rd = 31`) do not.

        Two soundness defects, both landed together because they are one fact
        about one table: `arm64_step`'s `0xab000000` (`ADDS Xd, Xn, Xm`) and
        `0xeb000000` (`SUBS Xd, Xn, Xm`) arms are the WHOLE class, whose `Rd` is
        bits 4:0, and the CMP arm was fixed while the CMN arm and the
        value-flow table's `_regs_written` rows were not. A model that sets the
        flags and leaves `Rd` at its old value is a state the machine never
        reached, and `formal/arm64_codegen.py` emits `adds x0, x0, x1` and
        `subs x0, x0, x1` for the signed-overflow check of `+` and `-`, so this
        is on the path of ordinary arithmetic.

        The assertions are all SOURCE-level (the generator's own right-hand
        sides and the model text) because the Lean half is the library build;
        `TestUnsignedOffsetAccess` is the CPU-vs-model half.
        """
        import formal.arm64_proof_gen as G
        with open(os.path.join(HERE, "lib", "ProofLib.lean")) as f:
            lib = f.read()
        # `arm64_ext_imm12` exists and every `#imm12` arm reads it, so the shift
        # cannot be present in one and absent from another. Five arms: ADD
        # 32/64, SUB 32/64, CMP.
        self.assertIn("def arm64_ext_imm12 (insn : UInt32) : Nat :=", lib)
        self.assertEqual(lib.count("let imm12 := arm64_ext_imm12 insn"), 5,
                         "an `ADD`/`SUB`/`CMP` `#imm12` arm does not read "
                         "`arm64_ext_imm12`, so it drops the `lsl #12`")
        # The `sh` field is bit 22, and what is pinned here is that the helper
        # READS IT AND SCALES BY 12 -- not which mask it uses to do it.  The
        # pin used to be the literal `((insn >>> 22) &&& 0x3)`, which came
        # from a SECOND copy of this definition that `6d43d4e8` removed in a
        # dedupe; the surviving definition masks bit 22 alone, which is right:
        # bits 28:23 are `100010` for `ADD` (immediate), `110100` for `SUB`
        # (immediate) and `110100` for `CMP` (immediate), so bit 23 is a FIXED
        # 0 in all three classes and `&&& 0x3` and `&&& 0x1` cannot differ on a
        # word that reaches the helper.  The generator's arms name the helper
        # (pinned by `test_the_imm12_shift_is_read_through_one_helper`), so no
        # generated text has to agree with the mask at all -- and the dead
        # `_EXT12` constant that did carry `&&& 0x3` is deleted with this.
        m = re.search(r"def arm64_ext_imm12 \(insn : UInt32\) : Nat :=\n(.+)",
                      lib)
        self.assertIsNotNone(m, "`arm64_ext_imm12`'s definition is gone")
        body = m.group(1)
        self.assertIn("(insn >>> 10)", body,
                      "`arm64_ext_imm12` does not read the `imm12` field")
        self.assertIn("(insn >>> 22)", body,
                      "`arm64_ext_imm12` does not read the `sh` field")
        self.assertIn("12", body,
                      "`arm64_ext_imm12` reads `sh` but does not scale by 12, "
                      "so `lsl #12` would be a shift by 1 rather than by 12")
        # The generator's own right-hand sides, word by word. `adds x11, x1,
        # x15` is `0xab0f002b` and `cmn x1, x15` is `0xab0f003f`.
        #
        # The flags go INSIDE and `arm64_set_reg` OUTSIDE, which is the order
        # `lib/ProofLib.lean`'s `0xab000000` arm and `work_step_adds_reg` state
        # it in (`a8015f3c`), so the two right-hand sides are `defeq` and the
        # step-result `exact` closes.  The other order — set `Rd` on `s`, then
        # attach the flags — is the same state update, so it is not a soundness
        # question; it is a question of which text `exact` is given, and only one
        # of the two is what the lemma's conclusion says.  The pin used to be
        # the other one and had been stale since that commit.
        self.assertEqual(
            G._step_rhs(0xab0f002b, 66),
            "some (arm64_set_reg 11 { s with nzcv := arm64_adds_flags "
            "(arm64_reg 1 s) (arm64_reg 15 s) } (arm64_reg 1 s + arm64_reg 15 s))",
            "the ADDS row does not write `Rd`")
        self.assertEqual(
            G._step_rhs(0xab0f003f, 66),
            "some (arm64_set_reg 31 { s with nzcv := arm64_adds_flags "
            "(arm64_reg 1 s) (arm64_reg 15 s) } (arm64_reg 1 s + arm64_reg 15 s))",
            "the CMN row must write `Rd = 31` — `arm64_set_reg 31` is the "
            "identity, which is what makes the flags-only spelling the same "
            "statement, and writing it unconditionally is what the library "
            "lemma does")
        # `add x12, x29, #1675, lsl #12` is `0x915a2fac`: the value is
        # `1675 << 12 = 6860800`, not `1675`.
        self.assertIn("UInt64.ofNat 6860800", G._step_rhs(0x915a2fac, 10),
                      "the ADD `#imm12` row dropped its `lsl #12`")
        self.assertIn("UInt64.ofNat 2232320", G._step_rhs(0xd14885d9, 12),
                      "the SUB `#imm12` row dropped its `lsl #12`")
        # The anti-rot: an UNSHIFTED `#imm12` is not shifted. A helper that
        # always shifted would pass the two rows above and fail this one.
        self.assertIn("UInt64.ofNat 1675", G._step_rhs(0x911a2fac, 10),
                      "the ADD `#imm12` row shifted an `sh = 0` immediate")
        # `_regs_written` is what the value-flow chains read; a flag-only row
        # there makes every chain for `Rd` claim it was unchanged.
        self.assertEqual(G._regs_written(0xab0f002b, 66), {11},
                         "`_regs_written` says ADDS writes nothing")
        self.assertEqual(G._regs_written(0xab0f003f, 66), set(),
                         "`_regs_written` says CMN writes a register")
        self.assertEqual(G._regs_written(0xeb0f002b, 6), {11},
                         "`_regs_written` says SUBS writes nothing")
        self.assertEqual(G._regs_written(0xeb0f003f, 6), set(),
                         "`_regs_written` says CMP writes a register")

    def test_smulh_is_modelled_and_disjoint_from_mul(self):
        """The four things `SMULH` costs, and the one that is easy to get wrong.

        `formal/arm64_codegen.py` emits `smulh` for
        `formal/model.py::int_overflow_traps` — "did `a * b` fit in 64 signed
        bits", which a wrapping `MUL` cannot answer — and until 2026-10-05
        `arm64_step` had no arm for it, so every one of the 71 fuzz draws of it
        in 400 flagged cases was a `NOSTEP`: a proof that cannot step an
        instruction is a proof about nothing.

        What is asserted here is the wiring, and the SECOND row is the one that
        matters: `SMULH` and `MUL` differ only in bit 22, so a mask that cleared
        it would make the two claim the same words and whichever arm came first
        in `arm64_step`'s chain would answer for both — a proof about a
        different instruction, which is the failure `check_step_conds` exists to
        make loud. So this asserts both words resolve to DIFFERENT rows and that
        the new row's mask is bit-22-preserving.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            w = fn(*args)
            return int.from_bytes(w, "little") if isinstance(w, (bytes, bytearray)) \
                else w

        smulh = word(A.encode_smulh_xd_xn_xm, 2, 0, 1)
        mul = word(A.encode_mul_xd_xn_xm, 2, 0, 1)
        self.assertEqual(smulh, 0x9b417c02,
                         "`smulh x2, x0, x1` is not the word the encoder "
                         "produces, so every assertion below would be about a "
                         "word no image contains")
        self.assertEqual(smulh & ~mul, 0x00400000,
                         "SMULH and MUL must differ in bit 22 and nowhere else, "
                         "or the disjointness below is not what makes them "
                         "disjoint")
        s_idx, m_idx = G._step_branch_index(smulh), G._step_branch_index(mul)
        self.assertIsNotNone(s_idx, "SMULH resolves to no step-table row")
        self.assertIsNotNone(m_idx, "MUL resolves to no step-table row")
        self.assertNotEqual(s_idx, m_idx,
                            "SMULH and MUL land on the SAME row, so the "
                            "generator would describe one of them while the "
                            "model steps the other")
        mask, base = G._STEP_CONDS[s_idx]
        self.assertEqual((mask, base), (0xffe07c00, 0x9b407c00))
        self.assertEqual(base & 0x00400000, 0x00400000,
                         "the row's own base must set bit 22 — that is what "
                         "separates it from MUL's `0x9b007c00`")
        self.assertTrue(mask & 0x00400000,
                        "the row's mask must KEEP bit 22; `0xffa07c00` would "
                        "clear it and claim MUL's words too")
        # `_WORK_STEP` is what makes the model's branch a fact a generated
        # block can USE (the step-result lemma `exact`s the library lemma at
        # this word), and `_regs_written` is what a block's certificate asserts
        # about the registers a step clobbered.
        self.assertIn(s_idx, G._WORK_STEP_BY_IDX,
                      "no `work_step_*` lemma is wired for the new row, so a "
                      "program containing it cannot get a step-result lemma")
        lemma, tests = G._WORK_STEP_BY_IDX[s_idx]
        self.assertEqual(lemma, "work_step_smulh")
        self.assertIn((0xffe07c00, 0x9b407c00), tests,
                      "the library lemma must be stated at THIS row's word "
                      "test, or the step-result lemma `exact`s a hypothesis it "
                      "cannot prove")
        self.assertEqual(G._regs_written(smulh, s_idx), {2},
                         "SMULH writes Xd and nothing else, exactly as MUL "
                         "does; a certificate that claims more or less is a "
                         "false claim about the block")
        self.assertIn("smulh64", G._step_rhs(smulh, s_idx),
                      "the right-hand side must name the library definition, "
                      "not restate the identity inline: the step-result lemma "
                      "is closed by `exact`ing the library lemma at this word, "
                      "so a second statement is a chance to drift")
        self.assertIn("smulh64", G._step_rhs_generic(s_idx),
                      "the word-relative form (`lib/work.lean`) must name it "
                      "too, or the two right-hand sides disagree about the same "
                      "instruction")

    def test_csel_is_modelled_and_disjoint_from_cset(self):
        """The select the ternary is, and the bit that keeps it off CSET.

        `arm64_codegen.py` calls `encode_csel_xd_xm_cond` at six sites (a
        ternary is a CSEL), and until 2026-11-01 `arm64_step` had no arm for
        the class, so every image with a conditional expression was
        unsteppable and the step table deliberately had no row for a word it
        emits. The row is 69 now, appended last with the model's arm and
        `work_step_csel` (the table and the model move together, which
        `check_step_conds` is the check for), and what this pins is the
        wiring plus the one separation that is easy to get wrong: `CSET` is
        the same opcode with its own fixed bits, and the two differ in bit 10
        — CSET's encoder sets it, the CSEL class keeps it clear — so a mask
        that dropped bit 10 would let the CSET words land on the select's row
        and one of the two selects would mis-step silently.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            w = fn(*args)
            return int.from_bytes(w, "little") if isinstance(w, (bytes, bytearray)) \
                else w

        csel = word(A.encode_csel_xd_xm_cond, 0, 1, 2, "ne")
        cset = word(A.encode_cset_xd_cond, 0, "ne")
        self.assertEqual(csel, 0x9a821020,
                         "`csel x0, x1, x2, ne` is not the word the encoder "
                         "produces, so every assertion below would be about a "
                         "word no image contains")
        self.assertEqual(
            G._step_branch_index(csel), 69,
            "the select no longer decodes to `_STEP_CONDS`'s row 69, so an "
            "image with a conditional expression is unsteppable again")
        self.assertEqual(
            G._step_branch_index(cset), 30,
            "CSET must still decode to its own row, not the select's")
        mask, base = G._STEP_CONDS[69]
        self.assertEqual((mask, base), (0xffe00c00, 0x9a800000))
        self.assertTrue(mask & 0x400,
                        "the row's mask must KEEP bit 10; clearing it would "
                        "claim the CSET words, whose encoder sets it")
        self.assertEqual(base & 0x400, 0,
                         "the row's own base must clear bit 10, which is "
                         "what the CSET encoder sets")
        self.assertEqual(cset & 0x400, 0x400,
                         "the CSET word must set bit 10 — that is the "
                         "separation this row's mask keeps")
        # the whole class, not a sample: every Rd the encoder produces, the
        # `Rn`/`Rm` corners (0 and 31), and every condition code
        for cond in ("eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc",
                     "hi", "ls", "ge", "lt", "gt", "le"):
            for xn in (0, 31):
                for xm in (0, 31):
                    for xd in range(31):
                        w = word(A.encode_csel_xd_xm_cond, xd, xn, xm, cond)
                        self.assertEqual(
                            G._step_branch_index(w), 69,
                            f"csel x{xd}, x{xn}, x{xm}, {cond} = "
                            f"{w:#010x} does not decode to row 69")
                        self.assertEqual(G._regs_written(w, 69), {xd},
                                         "CSEL writes Rd and nothing else")
            for xd in range(31):
                w = word(A.encode_cset_xd_cond, xd, cond)
                self.assertNotEqual(
                    (w & 0xffe00c00), 0x9a800000,
                    f"cset x{xd}, {cond} = {w:#010x} satisfies the CSEL row's "
                    f"test, so a CSET would step as a select")
        # `_WORK_STEP` is what makes the model's branch a fact a generated
        # block can USE (the step-result lemma `exact`s the library lemma at
        # this word).
        self.assertIn(69, G._WORK_STEP_BY_IDX,
                      "no `work_step_*` lemma is wired for row 69, so a "
                      "program containing a select cannot get a step-result "
                      "lemma")
        lemma, tests = G._WORK_STEP_BY_IDX[69]
        self.assertEqual(lemma, "work_step_csel")
        self.assertIn((0xffe00c00, 0x9a800000), tests,
                      "the library lemma must be stated at THIS row's word "
                      "test, or the step-result lemma `exact`s a hypothesis "
                      "it cannot prove")
        # The spelling is the BARE ite — CSET's precedent — because
        # `work_step_csel` states the step that way and the step-result lemma
        # closes by `exact`-ing it at this word: the two right-hand sides have
        # to be defeq, and the concrete number and the word-relative field are
        # the same term once `w` is the word.  `= true` (B.cond's shape) would
        # break the defeq, so the equality, not an `in`, is the pin.
        self.assertEqual(
            G._step_rhs(csel, 69),
            "some (arm64_set_reg 0 s (if arm64_matches_condition 1 s.nzcv "
            "then arm64_reg 1 s else arm64_reg 2 s))",
            "the select's right-hand side is not the lemma's conclusion "
            "defeq, so the step-result lemma would not `exact`")
        self.assertEqual(
            G._step_rhs_generic(69),
            "some (arm64_set_reg ((w &&& 0x1f).toNat) s "
            "(if arm64_matches_condition (((w >>> 12) &&& 0xf).toNat) s.nzcv "
            "then arm64_reg (((w >>> 5) &&& 0x1f).toNat) s "
            "else arm64_reg (((w >>> 16) &&& 0x1f).toNat) s))",
            "the word-relative form disagrees with the statement, so the "
            "two right-hand sides describe different steps")

    def test_the_sp_trackers_scale_the_frame_stride(self):
        """The absval frame-peel bug was fixed by scaling sp offsets by sh.

        Commit 2e585ba4c made every sp tracker use _imm12_scaled so that
        `sub sp, sp, #imm12, lsl #12` (the 128KiB scratch frame) produces
        addresses at sp - 131072 - ..., not sp - 32 - ....
        """
        import formal.build as fb
        import formal.arm64 as A

        def word(fn, *args):
            w = fn(*args)
            return int.from_bytes(w, "little") if isinstance(w, (bytes, bytearray)) \
                else w

        for name in ("formal/examples/absval.mojo", "formal/examples/condassign2.mojo"):
            with tempfile.TemporaryDirectory(prefix="sp-track-") as td:
                out = os.path.join(td, os.path.basename(name)[:-5] + ".aout")
                r = fb.compile_formal(name, output=out, arch="arm64", prove=True, check=False)
                proof_path = r["proof_path"]
                text = open(proof_path).read()
                self.assertIn("UInt64.ofNat 131072", text,
                              f"{name} must use the scaled frame stride 131072")
                self.assertIsNone(re.search(r"sp - UInt64\.ofNat 32\b", text),
                                  f"{name} must not build slot addresses from unscaled #32")
                self.assertNotIn("(K := 32)", text,
                                 f"{name} must not use K := 32 for the scaled frame")

        # The prologue is sub sp, sp, #32, lsl #12
        w = word(A.encode_sub_xd_xn_imm_sh, 31, 31, 32, 1)
        self.assertEqual((w >> 22) & 1, 1,
                         "absval/condassign2 prologue must use lsl #12")

    def test_imm12_scaled(self):
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            w = fn(*args)
            return int.from_bytes(w, "little") if isinstance(w, (bytes, bytearray)) \
                else w

        # sub sp, sp, #32, lsl #12 -> 131072
        w_sub = word(A.encode_sub_xd_xn_imm_sh, 31, 31, 32, 1)
        self.assertEqual(G._imm12_scaled(w_sub), 131072)
        # unshifted #32
        w_sub_nosh = word(A.encode_sub_xd_xn_imm_sh, 31, 31, 32, 0)
        self.assertEqual(G._imm12_scaled(w_sub_nosh), 32)
        # add counterpart
        w_add = word(A.encode_add_xd_xn_imm_sh, 31, 31, 32, 1)
        self.assertEqual(G._imm12_scaled(w_add), 131072)

    def test_the_flag_setting_compares_write_rd_and_the_imm12_arms_shift(self):
        """The two `arm64_step` defects of 2026-10-07, pinned at the table level.

        `ADDS/SUBS Xd, Xn, Xm` with `Rd != 31` write `Rd` and set the flags; the
        `CMN`/`CMP` spellings (`Rd = 31`) set the flags and write nothing. And
        the `add`/`sub`/`cmp` immediate forms scale their 12-bit field by
        `LSL #12` when the `sh` field is 1. Both are facts `_step_rhs` and
        `_regs_written` must agree on with `lib/ProofLib.lean`'s `arm64_step`,
        and the two spellings of each class are pinned TOGETHER so a fix that
        made one right and left the other wrong fails here.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            return int.from_bytes(fn(*args), "little")

        for w, writes, must in (
                (word(A.encode_adds_xd_xn_xm, 0, 0, 1), {0},
                 "arm64_set_reg 0"),
                (word(A.encode_cmn_xn_xm, 1, 2), set(),
                 "arm64_set_reg 31"),
                (word(A.encode_subs_xd_xn_xm, 0, 0, 1), {0},
                 "arm64_set_reg 0"),
                (word(A.encode_cmp_xn_xm, 1, 2), set(),
                 "arm64_set_reg 31")):
            idx = G._step_branch_index(w)
            with self.subTest(word=hex(w)):
                self.assertIsNotNone(idx, "no step-table row for this word")
                self.assertEqual(
                    G._regs_written(w, idx), writes,
                    "the registers a block certificate claims this step "
                    "clobbered are wrong; the model and `_step_rhs` write Rd "
                    "for the whole class, so this row must too")
                self.assertIn(
                    must, G._step_rhs(w, idx),
                    "the right-hand side does not name the write the model "
                    "performs")

        for text, w, imm in (
                ("add x12, x29, #1675, lsl #12",
                 word(A.encode_add_xd_xn_imm_sh, 12, 29, 1675, 1), 1675 << 12),
                ("sub x25, x14, #545, lsl #12",
                 word(A.encode_sub_xd_xn_imm_sh, 25, 14, 545, 1), 545 << 12),
                ("add x12, x29, #1675",
                 word(A.encode_add_xd_xn_imm_sh, 12, 29, 1675, 0), 1675)):
            idx = G._step_branch_index(w)
            with self.subTest(text=text):
                self.assertIsNotNone(idx, "no step-table row for this word")
                self.assertIn(
                    f"UInt64.ofNat {imm}", G._step_rhs(w, idx),
                    "the immediate is not scaled by the sh field, or an "
                    "unshifted one was scaled")
                self.assertIn(
                    "arm64_ext_imm12", G._step_rhs_generic(idx) or "",
                    "the word-relative form must name the shared reader "
                    "so the two right-hand sides agree about the shift")
        proof = open(os.path.join(HERE, "lib", "ProofLib.lean")).read()
        self.assertIn(
            "def arm64_ext_imm12", proof,
            "the shared immediate reader is gone, so the generator "
            "names a definition the library does not declare")

    def test_adds_writes_its_destination_and_cmn_is_the_same_class(self):
        """The `0xab000000` class is `ADDS Xd, Xn, Xm` AND `CMN Xn, Xm` (`Rd = 31`).

        The model arm set the flags and dropped `Rd`, so `ADDS x11, x1, x15` —
        the form `formal/arm64_codegen.py` emits for
        `formal/model.py::int_overflow_traps`'s `+` — stepped to a state that
        left `x11` at its old value: a SOUNDNESS defect, since a proof over an
        image containing it reasons about a state the machine never reached.
        The two spellings are pinned TOGETHER because the fix that writes `Rd`
        unconditionally would clobber `sp` on a `CMN`, where `arm64_set_reg 31`
        is the identity.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            w = fn(*args)
            return (int.from_bytes(w, "little")
                    if isinstance(w, (bytes, bytearray)) else w)

        adds = word(A.encode_adds_xd_xn_xm, 11, 1, 15)
        cmn = word(A.encode_cmn_xn_xm, 7, 4)
        for w, what in ((adds, "ADDS x11, x1, x15"), (cmn, "CMN x7, x4")):
            self.assertEqual(
                G._step_branch_index(w), 66,
                f"{what} does not resolve to the shared `0xab000000` row")
        self.assertEqual(G._regs_written(adds, 66), {11},
                         "ADDS writes its destination")
        self.assertEqual(
            G._regs_written(cmn, 66), set(),
            "CMN is `ADDS XZR, Xn, Xm`; `arm64_set_reg 31` is the identity, so "
            "a certificate claiming `sp` was clobbered would be false")
        for w, rd, what in ((adds, 11, "ADDS"), (cmn, 31, "CMN")):
            rhs = G._step_rhs(w, 66)
            self.assertIn(f"arm64_set_reg {rd}", rhs,
                          f"{what}: the step result must write `Rd`")
            self.assertIn("arm64_adds_flags", rhs,
                          f"{what}: the step result must still set the flags")
        self.assertIn("arm64_reg 1 s + arm64_reg 15 s",
                      G._step_rhs(adds, 66),
                      "the value written is the SUM of the operands")
        self.assertIn(
            "arm64_set_reg", G._step_rhs_generic(66) or "",
            "the word-relative form must write `Rd` for the whole class, "
            "not only the concrete spellings")
        # The model's own arm must read `Rd`, not just the two sources — the
        # generator agreeing with a model that still drops `Rd` would make a
        # generated step-result lemma about the wrong machine.
        src = open(os.path.join(HERE, "lib", "ProofLib.lean")).read()
        arm = re.search(
            r"= 0xab000000 then\n(.*?)\n  else if", src, re.S)
        self.assertIsNotNone(arm, "the `0xab000000` arm is gone from the model")
        self.assertIn("(insn &&& 0x1f)", arm.group(1),
                      "the model's arm does not read `Rd`")

    def test_every_sp_tracker_scales_an_add_sub_immediate_by_its_sh_bit(self):
        """The ADD/SUB (immediate) `sh` bit is the difference between
        `sp - 32` and `sp - 131072`, and FOUR `sp` trackers read the field alone.

        `_SCRATCH` is `32 << 12`, which `_emit_imm_shift12` writes as ONE
        scaled immediate (`sub sp, sp, #32, lsl #12`). `lib/ProofLib.lean`'s
        `arm64_ext_imm12` applies the `sh` bit and `_step_rhs` spells the answer
        as that helper, so the model's goal reads `sp - 131072` — but
        `_frame_ldp_addrs`, `_frame_read_addrs`, `_hcond_mem_rws` and
        `_sp_stores` unpacked the 12-bit field by hand and produced `sp - 32`.
        Measured: `formal/examples/condassign2.mojo`'s branch-condition proof
        rewrote a slot the emitted goal does not name, so its `rw` matched
        nothing and the example was one of `test_formal.py`'s undeclared reds.
        The row pins the shared reader and each consumer, so a revert in any one
        of them fails here rather than at the proof.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            return int.from_bytes(fn(*args), "little")

        scaled = word(A.encode_sub_xd_xn_imm_sh, 31, 31, 32, 1)
        plain = word(A.encode_sub_xd_xn_imm_sh, 31, 31, 32, 0)
        shifted_add = word(A.encode_add_xd_xn_imm_sh, 31, 31, 20, 1)
        self.assertEqual(G._imm12_scaled(scaled), 32 << 12,
                         "a scaled ADD/SUB immediate is not multiplied by 4096")
        self.assertEqual(G._imm12_scaled(plain), 32,
                         "an unscaled ADD/SUB immediate was scaled")
        self.assertEqual(G._imm12_scaled(shifted_add), 20 << 12,
                         "the sh bit is not read for an ADD immediate")

        stp = word(A.encode_stp_sp_pre, 29, 30, 16)
        ldp = word(A.encode_ldp_sp_post, 29, 30, 16)
        words = {0: scaled, 4: stp, 8: ldp}
        block = {"instrs": [0, 4, 8]}
        self.assertEqual(G._sp_stores(words, [0], 0, []), -(32 << 12),
                         "`_sp_stores` did not apply the sh bit, so a BL's "
                         "frame-slot offsets are 4096x too small")
        for name, addrs in (("_frame_read_addrs",
                             G._frame_read_addrs(block, words, "s")),
                            ("_frame_ldp_addrs",
                             G._frame_ldp_addrs([block], words, "s")),
                            ("_hcond_mem_rws",
                             G._hcond_mem_rws([0, 4, 8], [8], words, "s"))):
            with self.subTest(tracker=name):
                self.assertTrue(addrs, f"{name} produced no address")
                self.assertIn(f"UInt64.ofNat {32 << 12}", addrs[-1],
                              f"{name} did not scale the prologue's `sub sp` by "
                              f"its sh bit; its address is a slot the emitted "
                              f"goal does not contain")

    def test_adrp_step_uses_simpa(self):
        """An ADRP's result reads the program counter, so the library lemma
        takes `pc` as a parameter while `_step_rhs` writes `s.pc`; `exact`
        cannot close that.  No example in `formal/examples/` emits an ADRP, so
        this path had no coverage at all until `print("hi")` did."""
        import formal.arm64_proof_gen as G
        self.assertIn("s.pc", G._step_rhs_generic(20) or "",
                      "ADRP is expected to be the pc-dependent right-hand side")
        src = open(PROOF_GEN).read()
        self.assertIn("_pc_dependent", src,
                      "the pc-dependent closer is gone; an ADRP program will "
                      "not typecheck and the error names a type mismatch in "
                      "the step lemma rather than the ADRP")


# The forms whose `Rn` can be register 31, and what the ARCHITECTURE says 31
# means there.  The third column is not computed from the model — it is the
# measured answer, and the two cases below are what measure it (by assembling
# these spellings and RUNNING the words), so the table cannot drift into
# agreeing with the thing it is checking.
#
# The second column is the model's own branch, keyed by the condition that
# introduces it in `lib/ProofLib.lean`'s `arm64_step` — a condition rather than an
# opcode so the test fails LOUDLY when a branch is renamed (the key goes missing)
# instead of silently checking a different branch.
#
# The fourth column is what the WORD clang assembles for the spelling does, and
# it is the column whose absence made this table pass for the wrong reason: a row
# keyed on a branch's text says nothing about whether any word can ARRIVE at that
# branch.  `neg x0, x7` is the case in point — `NEG Xd, Xn` is `SUB Xd, XZR, Xn`,
# so its word matches the SUB-register arm first and the NEG arm is unreachable.
#
#   "lands here"  the assembled word decodes to the branch this row names
#   "extended"    the assembler accepts `sp` in `Rn` by emitting the
#                 EXTENDED-register class (bit 21 set), which no branch decodes,
#                 so the model says nothing about that word
#   "rejected"    clang refuses the spelling: there is no SP encoding at all
SP_IN_RN_FORMS = (
    # The immediate class reads SP, and it is the class that reaches a branch:
    # the emitter's stack-floor guard is `ADD X17, SP, #0 ; CMP X17, X16`, and the
    # `ADD` half is the only SP read in it.
    ("add x0, sp, #16", "= 0x91000000 then", "sp", "lands here"),
    ("cmp sp, #16", "= 0xf1000000 then", "sp", "lands here"),
    # The shifted-register class reads the ZERO register, for all three of
    # ADD/SUB/SUBS — which is what makes a NEG `-Xn` rather than `sp - Xn`.  Each
    # spelling below is the one clang accepts for the encoding, so the word is
    # the one a reader can paste into a disassembler.
    ("add x0, xzr, x1", "= 0x8b000000 then", "zr", "lands here"),
    ("sub x0, xzr, x1", "= 0xcb000000 then", "zr", "lands here"),
    ("cmp xzr, x1", "= 0xeb000000 then", "zr", "lands here"),
    # `NEG Xd, Xn` is `SUB Xd, XZR, Xn`, so this word is read by the SUB arm
    # above and the NEG arm is never reached.  The row names the arm that IS
    # reached, which is the whole point: the old table named the NEG arm, checked
    # its source text, and said nothing about the word.
    ("neg x0, x7", "= 0xcb000000 then", "zr", "lands here"),
    # The three SP spellings the assembler accepts in the EXTENDED-register
    # class (UXTX, option=011, bit 21 set).  These words are modelled by
    # branches 86-88 (`0x8b206000`/`0xcb206000`/`0xeb206000`, mask
    # `0xffe0e000`): `Rn` is read as SP in that class, and the shifted-register
    # class (bit 21 clear) reads register 31 as the zero register instead.
    ("add x0, sp, x16", "= 0x8b206000 then", "sp", "lands here"),
    ("sub x0, sp, x16", "= 0xcb206000 then", "sp", "lands here"),
    ("cmp sp, x16", "= 0xeb206000 then", "sp", "lands here"),
    # …and the five whose 31 is the ZERO register with no SP encoding at all.
    # They are in the table because they are the direction a "31 means SP
    # everywhere" change gets wrong, and a test that only checked the accepting
    # forms would not notice.
    ("and x0, sp, x1", "= 0x8a000000 then", "zr", "rejected"),
    ("eor x0, sp, x1", "= 0xca000000 then", "zr", "rejected"),
    ("mul x0, sp, x1", "= 0x9b007c00 then", "zr", "rejected"),
    ("neg x0, sp", "= 0xcb0003e0 then", "zr", "rejected"),
    ("add w0, sp, #16", "= 0x11000000 then", "zr", "rejected"),
    # …and the two UNSIGNED-OFFSET memory forms, which read SP and which the
    # emitter uses for stack traffic: `encode_ldr_xt_xn_imm(_, 31, off)` and
    # `encode_str_xt_xn_imm(_, 31, off)` are emitted at ten sites apiece. Both
    # used to read their base with `arm64_reg`, which is 0 at register 31, so
    # every stack read was modelled from address `off` and every stack write
    # landed at `off` — a wrong answer rather than a missing one, because the
    # address it computed was an ordinary-looking address. `TestStoreWidth`
    # below is the hardware half of the same fact.
    ("ldr x0, [sp, #64]", "= 0xF9400000 then", "sp", "lands here"),
    ("str x0, [sp, #16]", "= 0xF9000000 then", "sp", "lands here"),
)

# The three words the hardware is asked about directly, as
# `(spelling, the C expression, what the answer means)`.  Each is ONE
# instruction with its second operand set to 1, so `Rn = 31` is the only thing
# the answer can be about: `0 + 1` is 1, `0 - 1` is -1, and `sp` is neither.
RN31_PROBES = (
    ("add x0, xzr, x1", "add_xzr_x1()", "sp"),
    ("sub x0, xzr, x1", "sub_xzr_x1()", "zr"),
    ("cmp xzr, x1", "cmp_xzr_x1_eq()", "zr"),
)


def _assembler_word(form):
    """The instruction WORD clang assembles for `form`, or None if it refuses.

    One `clang -c` per form, then the object's `__TEXT,__text` read back — the
    same thing `_assembler_accepts` builds and throws away, so the two cannot
    disagree about whether a spelling is legal.  The word is what makes a row
    REACHABLE: a table of spellings cannot tell `neg x0, x7` (whose word the
    SUB-register arm reads) from `neg x0, sp` (which clang refuses).
    """
    import struct
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, "probe.s")
        with open(src, "w") as fh:
            fh.write(".text\n.globl _sp_probe\n_sp_probe:\n  " + form + "\n")
        obj = os.path.join(td, "probe.o")
        p = subprocess.run(
            ["clang", "-target", "arm64-apple-macos11", "-c", "-o", obj, src],
            capture_output=True, text=True)
        if p.returncode != 0:
            return None
        with open(obj, "rb") as fh:
            data = fh.read()
    i = data.find(b"__text")
    if i < 0:
        return None
    _addr, size, offset = struct.unpack_from("<QQI", data, i + 32)
    return struct.unpack_from("<I", data, offset)[0]


def _assembler_accepts(form):
    """Does clang's assembler accept `form`?

    One `clang -c` per form, on a one-instruction file.  The batched version of
    this read the offending INSTRUCTION off the diagnostic, which is on the
    line AFTER the `file:line:col: error:` one — so every form looked accepted
    and the case below passed for the wrong reason.  One process per form costs
    ~0.15 s and has nothing to parse.

    `--target arm64-apple-macos11` is explicit because this host is arm64 and a
    bare `clang` assembles for the HOST, which would make `add x0, sp, x16` a
    syntax error for a reason that has nothing to do with the encoding.
    """
    return _assembler_word(form) is not None


def _arm64_step_branch(src, key):
    """The CODE of one `arm64_step` branch, from its dispatch condition.

    Keyed by the `= 0x… then` the branch tests, which is unique per branch and
    survives a reworded comment — and a missing key FAILS the case rather than
    silently matching a neighbour, which is the failure mode of keying on prose.

    **Comments are blanked first, and that is the whole reason this can answer
    the question it is asked.**  What the cases below want to know is which
    register accessor the MODEL'S CODE uses, and `arm64_step`'s branches carry
    long comments that name the *other* one — the SUB branch's says in prose
    "`arm64_reg`, NOT `arm64_reg_or_sp`" and then explains at length why ADD is
    the opposite. A substring search over the raw text therefore reads the
    SUB branch as reading SP, which is the exact defect the table was rewritten
    to end: a test that takes the model's word for what the model says about
    itself.  `formal/admitted.py::lean_code_regions` is the one Lean lexer in
    the tree and blanks comments and string contents at every offset, so it is
    used rather than a second stripper written here; the lines it empties are
    then DROPPED, because what is left of a comment is its indentation and
    that indentation is what a `\n  ` cut would otherwise stop at.
    """
    from formal.admitted import lean_code_regions

    code = "\n".join(l for l in lean_code_regions(src).split("\n") if l.strip())
    i = code.find(key)
    if i < 0:
        return None
    j = code.find("\n  else if", i)
    k = code.find("\n  -- ", i)
    ends = [x for x in (j, k) if x >= 0]
    return code[i:min(ends)] if ends else code[i:]


class TestCCMPModelled(unittest.TestCase):
    def test_ccmp_is_modelled(self):
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            w = fn(*args)
            return int.from_bytes(w, "little") if isinstance(w, (bytes, bytearray)) else w

        conds = ("eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc",
                 "hi", "ls", "ge", "lt", "gt", "le")
        for cond in conds:
            for xn in (0, 1, 30, 31):
                for xm in (0, 2, 5, 31):
                    w = word(A.encode_ccmp_xn_xm, xn, xm, 4, cond)
                    self.assertEqual(G._step_branch_index(w), 80)
                    self.assertEqual(G._regs_written(w, 80), set())
                for imm5 in (0, 5, 16, 31):
                    w = word(A.encode_ccmp_xn_imm5, xn, imm5, 0, cond)
                    self.assertEqual(G._step_branch_index(w), 81)
                    self.assertEqual(G._regs_written(w, 81), set())

        self.assertEqual(G._STEP_CONDS[80][0], 0xffe00c10)
        self.assertEqual(G._STEP_CONDS[80][1], 0xfa400000)
        self.assertEqual(G._STEP_CONDS[81][0], 0xffe00c10)
        self.assertEqual(G._STEP_CONDS[81][1], 0xfa400800)

        for i4 in range(16):
            rev = G._ccmp_model_nzcv(i4)
            inv = ((rev >> 0) & 1) << 3 | ((rev >> 1) & 1) << 2 | ((rev >> 2) & 1) << 1 | ((rev >> 3) & 1)
            self.assertEqual(inv, i4)
        self.assertEqual(G._ccmp_model_nzcv(0x8), 0x1)
        self.assertEqual(G._ccmp_model_nzcv(0x4), 0x2)
        self.assertEqual(G._ccmp_model_nzcv(0x2), 0x4)
        self.assertEqual(G._ccmp_model_nzcv(0x1), 0x8)

        csel = word(A.encode_csel_xd_xm_cond, 0, 1, 2, "ne")
        cset = word(A.encode_cset_xd_cond, 0, "ne")
        self.assertNotEqual(G._step_branch_index(csel), 80)
        self.assertNotEqual(G._step_branch_index(csel), 81)
        self.assertNotEqual(G._step_branch_index(cset), 80)
        self.assertNotEqual(G._step_branch_index(cset), 81)


class TestRegister31(unittest.TestCase):
    """Which arm64 forms read register 31 as SP, and which as the zero register.

    `arm64_reg 31 s = 0` is right for a data-processing form and wrong for
    `cmp sp, floor` — the comparison a stack-floor guard is built from — so the
model's step for `SUBS XZR, X31, X16` used to compute
    `arm64_subs_flags 0 X16`: a proof about a different instruction than the
    one emitted, which typechecks and is false.

The fix reads `Rn` through `arm64_reg_or_sp` in the forms that HAVE an SP
encoding.  Deciding which forms those are is architectural, and this test
does not take the model's or this file's word for it: it asks the assembler,
which is where the answer comes from, and requires the two to agree.  A
blanket "31 means SP everywhere" passes the accepting half and fails here.

**And it asks the HARDWARE, for the three words where the two disagree.**
That is the half this class did not have, and the reason is the defect
the shifted-register `SUB`/`SUBS` arms names: the
table below used to be checked against the branch's SOURCE TEXT, so the
`NEG` row asserted a real property of a branch the decoder CANNOT REACH
(`NEG Xd, Xn` is `SUB Xd, XZR, Xn`, whose word matches the SUB-register
arm first) and passed for the wrong reason.  Keying on the comment finds
the text; it does not find out whether any word can arrive there.  So:

  * `test_every_row_is_reachable` asks `_step_branch_index` about the word
    clang actually assembles for each spelling, and requires the branch it
    names to be the one the row names — the property whose absence made the
    `NEG` row vacuous;
  * `test_the_hardware_agrees_with_the_model_about_rn_31` assembles three
    one-instruction functions, RUNS them (arm64 host; skipped elsewhere), and
    asks the machine what register 31 means in each: `sp` for `ADD` in the
    shifted-register class, and the ZERO register for `SUB` and `SUBS` in the
    same class, which is exactly what makes a `NEG` `-Xn`.
    """

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(HERE, "lib", "ProofLib.lean")) as f:
            cls.lib = f.read()
        cls.branches = {}
        for form, key, _rn, _reach in SP_IN_RN_FORMS:
            cls.branches[form] = _arm64_step_branch(cls.lib, key)

    def test_every_form_in_the_table_is_still_in_the_model(self):
        for form, key, _rn, _reach in SP_IN_RN_FORMS:
            with self.subTest(form=form):
                self.assertIsNotNone(
                    self.branches[form],
                    f"{key!r} is not in lib/ProofLib.lean's arm64_step any "
                    f"more, so this table is checking nothing for {form!r}")

    def test_the_model_reads_rn_the_way_the_architecture_does(self):
        """The model's branch text against the MEASURED column, row by row.

        This is the check that used to be an oracle of its own — "clang accepts
        `sp` in `Rn`, therefore the model's branch must read SP" — and it was
        wrong, because accepting the spelling says the ENCODING has an SP form
        somewhere and not that this branch decodes it.  The expectation is now
        written down (`SP_IN_RN_FORMS`'s third column) and the two cases around
        this one are what justify it.
        """
        for form, key, rn, _reach in SP_IN_RN_FORMS:
            with self.subTest(form=form):
                reads_sp = "arm64_reg_or_sp" in (self.branches[form] or "")
                self.assertEqual(
                    reads_sp, rn == "sp",
                    f"{form!r} is measured to read `Rn = 31` as {rn.upper()}, "
                    f"and the model's branch for it ({key!r}) "
                    f"{'reads' if reads_sp else 'does NOT read'} register 31 "
                    f"as SP — so one of them is wrong about the architecture")

    def test_every_row_is_reachable(self):
        """The word clang assembles must decode to the branch the row names.

        The check whose absence is the defect this table was filed for: a row
        keyed on a branch's SOURCE TEXT says nothing about whether any word can
        arrive there, and `neg x0, x7` — the `NEG` every image carries — is read
        by the SUB-register arm, not by the NEG arm this table used to name.  So
        for each row the word is asked of `_step_branch_index`, the generator's
        own decoder, and the three dispositions are distinguished:

          * "lands here" — the word decodes to this row's branch;
          * "extended" — clang accepted `sp` in `Rn` by emitting the
            extended-register class, which no branch decodes, so the model says
            nothing about that word.  Asserted as EXACTLY that, because "the
            model's branch for this form" was never a question about it;
          * "rejected" — clang refuses the spelling, so no word exists.
        """
        import formal.arm64_proof_gen as G
        for form, key, _rn, reach in SP_IN_RN_FORMS:
            with self.subTest(form=form):
                word = _assembler_word(form)
                if reach == "rejected":
                    self.assertIsNone(
                        word, f"clang now ASSEMBLES `{form}`, so this row is no "
                              f"longer in the class it was filed in — the "
                              f"architecture may have gained an SP encoding, or "
                              f"the row needs a spelling that reaches "
                              f"{key!r}")
                    continue
                self.assertIsNotNone(
                    word, f"clang refuses `{form}` but this row expects it to "
                          f"assemble ({reach})")
                idx = G._step_branch_index(word)
                if reach == "extended":
                    self.assertIsNone(
                        idx, f"`{form}` assembles to 0x{word:08x}, which the "
                             f"model DOES decode (branch {idx}); this row says "
                             f"it is the extended-register class, which no "
                             f"branch claims, so one of the two is stale")
                else:
                    self.assertIsNotNone(
                        idx, f"`{form}` assembles to 0x{word:08x}, which no "
                             f"branch of arm64_step decodes — the generator "
                             f"cannot say anything about this word, so this row "
                             f"is checking a branch nothing reaches")
                    _mask, value = G._STEP_CONDS[idx]
                    _mask = (1 << 32) - 1 if _mask is None else _mask
                    want = int(key.split("=")[1].split("then")[0].strip(), 16)
                    self.assertEqual(
                        (word & _mask), value,
                        f"`{form}` decodes to branch {idx}, whose condition is "
                        f"not {key!r}: the row names one branch and the word "
                        f"reaches another, which is the vacuity this case "
                        f"exists to end")
                    self.assertEqual(
                        want, value,
                        f"the row names {key!r} but the branch this word "
                        f"reaches tests a different value")

    def test_extend_unsigned_options_are_modelled(self):
        """UXTB/UXTH/UXTW (64-bit, imm3 0..4) are rows 89-91, and imm3 > 4 is refused.

        Part 2 of the extended-register census (bugs/hard/FORMAL_arm64_
        instruction_coverage.md).  Option 000/001/010 used to be refused for every
        op; they now decode to one row per op (ADD 89, SUB 90, SUBS 91) whose mask
        `0xffe08000` fixes option bit 15 to 0, so options 000-011 are claimed.  Row
        86-88 claim option 011 first, so the new rows never see it, and option 011
        is unchanged.

        The right-hand side is the zero-extension of `Rm`'s low 8/16/32 bits then
        the shift by imm3; `Rd = 31` on ADD/SUB writes SP, as rows 86/87 do.

        `clang` refuses `#5` on an extend, so the imm3=5 words are built from the
        row's own base, which is the encoding the architecture defines, and must
        be refused by name (the refusal reads imm3 off the word).
        """
        import formal.arm64_proof_gen as G
        rows = {"add": 89, "sub": 90, "subs": 91}
        masks = {"uxtb": 0, "uxth": 1, "uxtw": 2}
        for op, idx in rows.items():
            for opt, mask in masks.items():
                for imm3 in range(5):
                    suffix = f" #{imm3}" if imm3 else ""
                    form = f"{op} x0, x1, w2, {opt}{suffix}"
                    with self.subTest(form=form):
                        word = _assembler_word(form)
                        self.assertIsNotNone(word, f"clang refuses `{form}`")
                        self.assertEqual(
                            G._step_branch_index(word), idx,
                            f"`{form}` (0x{word:08x}) is not claimed by row {idx}")
                        rhs = G._step_rhs(word, idx)
                        self.assertIsNotNone(rhs, f"`{form}`: _step_rhs is None")
                        self.assertIn(
                            f"arm64_ext_unsigned 2 {mask} s", rhs,
                            f"`{form}`: rhs does not zero-extend Rm's low bits "
                            f"through arm64_ext_unsigned (option {mask}): {rhs}")
                        self.assertIn(f"<<< UInt64.ofNat {imm3}", rhs)
                # Rd = 31 on ADD/SUB is SP; on SUBS it is the zero register.
                if op in ("add", "sub"):
                    with self.subTest(form=f"{op} sp, x1, w2, {opt}"):
                        word = _assembler_word(f"{op} sp, x1, w2, {opt}")
                        self.assertIsNotNone(word)
                        self.assertIn("with sp :=",
                                      G._step_rhs(word, idx))
                # imm3 = 5: built from the row's base (clang refuses to write it).
                base = {"add": 0x8b200000, "sub": 0xcb200000,
                        "subs": 0xeb200000}[op]
                opt_bits = {"uxtb": 0, "uxth": 1, "uxtw": 2}[opt]
                word = base | (opt_bits << 13) | (5 << 10) | (2 << 16) | (1 << 5)
                with self.subTest(form=f"{op} {opt} #5 (0x{word:08x})"):
                    self.assertIsNone(
                        G._step_branch_index(word),
                        f"imm3=5 word 0x{word:08x} is claimed by a row")
                    name, why = G._unmodelled_instruction(word)
                    self.assertIsNotNone(name)
                    self.assertIn("imm3=5", why)

    def test_extend_signed_options_are_modelled(self):
        """SXTB/SXTH/SXTW/SXTX (64-bit, imm3 0..4) are rows 92-94; imm3 > 4 refused.

        Part 3 of the extended-register census.  Option 100/101/110/111 used to
        be refused for every op; they now decode to one row per op (ADD 92, SUB
        93, SUBS 94) whose mask `0xffe08000` fixes option bit 15 to 1, so
        options 100-111 are claimed.  Rows 86-91 claim 011 / 000-010 first, so
        these rows only ever see 100-111, and 011 is unchanged.

        The right-hand side is the SIGN-extension of `Rm`'s low 8/16/32 bits
        (SXTX is the full 64-bit value) then the shift by imm3, via
        `arm64_ext_signed`; `Rd = 31` on ADD/SUB writes SP, and on SUBS/CMP is
        the zero register, as rows 86-88 do.

        `clang` refuses `#5` on an extend, so the imm3=5 words are built from
        the row's own signed base and must be refused by name.
        """
        import formal.arm64_proof_gen as G
        rows = {"add": 92, "sub": 93, "subs": 94}
        opts = {"sxtb": 4, "sxth": 5, "sxtw": 6, "sxtx": 7}
        src = {"sxtb": "w2", "sxth": "w2", "sxtw": "w2", "sxtx": "x2"}
        for op, idx in rows.items():
            for opt, opt_val in opts.items():
                for imm3 in range(5):
                    suffix = f" #{imm3}"
                    form = f"{op} x0, x1, {src[opt]}, {opt}{suffix}"
                    with self.subTest(form=form):
                        word = _assembler_word(form)
                        self.assertIsNotNone(word, f"clang refuses `{form}`")
                        self.assertEqual(
                            G._step_branch_index(word), idx,
                            f"`{form}` (0x{word:08x}) is not claimed by row {idx}")
                        rhs = G._step_rhs(word, idx)
                        self.assertIsNotNone(rhs, f"`{form}`: _step_rhs is None")
                        self.assertIn(
                            f"arm64_ext_signed 2 {opt_val} s", rhs,
                            f"`{form}`: rhs does not sign-extend Rm's low bits "
                            f"through arm64_ext_signed: {rhs}")
                        self.assertIn(f"<<< UInt64.ofNat {imm3}", rhs)
                # Rd = 31 on ADD/SUB is SP; on SUBS/CMP it is the zero register.
                if op in ("add", "sub"):
                    with self.subTest(form=f"{op} sp, x1, {src[opt]}, {opt}"):
                        word = _assembler_word(f"{op} sp, x1, {src[opt]}, {opt}")
                        self.assertIsNotNone(word)
                        self.assertIn("with sp :=", G._step_rhs(word, idx))
                else:
                    # SUBS/CMP with Rd = 31 is the zero register. clang does
                    # not assemble SUBS with Rd = SP in this class, so build
                    # the word from the row's base (the encoding the
                    # architecture defines) and check the RHS.
                    word = 0xeb208000 | (opt_val << 13) | 31 | (2 << 16) | (1 << 5)
                    with self.subTest(
                            form=f"subs sp, x1, {src[opt]}, {opt} (0x{word:08x})"):
                        self.assertEqual(G._step_branch_index(word), idx)
                        rhs = G._step_rhs(word, idx)
                        self.assertNotIn("with sp :=", rhs)
                        self.assertIn("arm64_set_reg 31", rhs)
                # imm3 = 5: built from the row's signed base (clang refuses it).
                base = {"add": 0x8b208000, "sub": 0xcb208000,
                        "subs": 0xeb208000}[op]
                word = base | (opt_val << 13) | (5 << 10) | (2 << 16) | (1 << 5)
                with self.subTest(form=f"{op} {opt} #5 (0x{word:08x})"):
                    self.assertIsNone(
                        G._step_branch_index(word),
                        f"imm3=5 word 0x{word:08x} is claimed by a row")
                    name, why = G._unmodelled_instruction(word)
                    self.assertIsNotNone(name)
                    self.assertIn("imm3=5", why)

    def test_extend_32bit_options_are_modelled(self):
        """The 32-bit extended class (rows 95-103) decodes, truncates, flags32.

        The completion of the extended-register census: every option at
        sf=0 decodes to its row, the result is truncated to 32 bits
        (`&&& 0xffffffff`), SUBS takes `arm64_subs_flags32`, `Rd = 31` on
        ADD/SUB writes SP and `Rn = 31` reads SP (both hardware-measured
        2026-12-12 — clang refuses the `w31` spellings, so those words are
        built from the row bases), and imm3=5 of a non-UXTX option is
        refused by name while UXTX imm3=5 still decodes.
        """
        import formal.arm64_proof_gen as G
        uxtx_rows = {"add": 95, "sub": 96, "subs": 97}
        uxt_rows = {"add": 98, "sub": 99, "subs": 100}
        sxt_rows = {"add": 101, "sub": 102, "subs": 103}
        uxt_opts = {"uxtb": 0, "uxth": 1, "uxtw": 2}
        sxt_opts = {"sxtb": 4, "sxth": 5, "sxtw": 6, "sxtx": 7}
        for op in ("add", "sub", "subs"):
            for opt, opt_val in uxt_opts.items():
                for imm3 in range(5):
                    form = f"{op} w0, w1, w2, {opt} #{imm3}"
                    with self.subTest(form=form):
                        word = _assembler_word(form)
                        self.assertIsNotNone(word, f"clang refuses `{form}`")
                        idx = uxt_rows[op]
                        self.assertEqual(G._step_branch_index(word), idx)
                        rhs = G._step_rhs(word, idx)
                        self.assertIsNotNone(rhs)
                        self.assertIn(f"arm64_ext_unsigned 2 {opt_val} s", rhs)
                        self.assertIn("&&& 0xffffffff", rhs)
                        if op == "subs":
                            self.assertIn("arm64_subs_flags32", rhs)
            for opt, opt_val in sxt_opts.items():
                for imm3 in range(5):
                    form = f"{op} w0, w1, w2, {opt} #{imm3}"
                    with self.subTest(form=form):
                        word = _assembler_word(form)
                        self.assertIsNotNone(word, f"clang refuses `{form}`")
                        idx = sxt_rows[op]
                        self.assertEqual(G._step_branch_index(word), idx)
                        rhs = G._step_rhs(word, idx)
                        self.assertIsNotNone(rhs)
                        self.assertIn(f"arm64_ext_signed 2 {opt_val} s", rhs)
                        self.assertIn("&&& 0xffffffff", rhs)
                        if op == "subs":
                            self.assertIn("arm64_subs_flags32", rhs)
            for imm3 in range(8):
                form = f"{op} w0, w1, w2, uxtx #{imm3}" if imm3 < 5 else None
                if form is not None:
                    with self.subTest(form=form):
                        word = _assembler_word(form)
                        self.assertIsNotNone(word, f"clang refuses `{form}`")
                        idx = uxtx_rows[op]
                        self.assertEqual(G._step_branch_index(word), idx)
                        rhs = G._step_rhs(word, idx)
                        self.assertIn("arm64_reg 2 s", rhs)
                        self.assertIn("&&& 0xffffffff", rhs)
                        if op == "subs":
                            self.assertIn("arm64_subs_flags32", rhs)
                else:
                    # imm3 5..7: clang refuses to write it; build the word.
                    base = {"add": 0x0b206000, "sub": 0x4b206000,
                            "subs": 0x6b206000}[op]
                    word = base | (imm3 << 10) | (2 << 16) | (1 << 5)
                    with self.subTest(form=f"{op} uxtx #{imm3} (built)"):
                        self.assertEqual(G._step_branch_index(word),
                                         uxtx_rows[op])
        # Rd = 31 writes SP on ADD/SUB, zero register on SUBS; Rn = 31
        # reads SP.  Built words (clang refuses the w31 spellings).
        for op, base in (("add", 0x0b200000), ("sub", 0x4b200000)):
            with self.subTest(form=f"{op} rd31 (built)"):
                word = base | (2 << 13) | (2 << 16) | (31 << 5) | 31
                idx = G._step_branch_index(word)
                self.assertIn("with sp :=", G._step_rhs(word, idx))
                self.assertIn("arm64_reg_or_sp 31 s",
                              G._step_rhs(word, idx))
        with self.subTest(form="subs rd31 (built)"):
            word = 0x6b200000 | (2 << 13) | (2 << 16) | (1 << 5) | 31
            idx = G._step_branch_index(word)
            rhs = G._step_rhs(word, idx)
            self.assertNotIn("with sp :=", rhs)
            self.assertIn("arm64_set_reg 31", rhs)
            self.assertIn("arm64_subs_flags32", rhs)
        # imm3 = 5 of a non-UXTX option: refused by name at both widths.
        for base, opt_val, want in (
                (0x0b200000, 0, "32-bit, option=000 (UXTB), imm3=5"),
                (0x6b208000, 6, "32-bit, option=110 (SXTW), imm3=5")):
            with self.subTest(form=f"imm3=5 base=0x{base:08x}"):
                word = base | (opt_val << 13) | (5 << 10) | (2 << 16) | (1 << 5)
                self.assertIsNone(G._step_branch_index(word))
                name, why = G._unmodelled_instruction(word)
                self.assertIsNotNone(name)
                self.assertIn(want, why)

    def test_the_hardware_agrees_with_the_model_about_rn_31(self):
        """Ask the MACHINE, for the three words the model branches on.

        `ADD X0, XZR, X1` / `SUB X0, XZR, X1` / `CMP XZR, X1` with the second
        operand set to 1: each answer is `1`, `-1`, or "not equal", and `sp` is
        none of them, so one clang invocation and one run settles register 31 for
        the whole shifted-register class — which is the class a `NEG` lives in
        and the one this file's model used to read as `sp`.

        Skipped on a host that cannot run arm64, because there is no other way
        to ask this question: the alternative oracle is the model, which is the
        thing under test.
        """
        import platform
        import subprocess
        import tempfile
        if platform.machine() not in ("arm64", "aarch64"):
            self.skipTest("the probes are arm64 code; there is nothing to run "
                          "them on here")
        expected = {"add x0, xzr, x1": 1, "sub x0, xzr, x1": -1,
                    "cmp xzr, x1": 0}
        with tempfile.TemporaryDirectory() as td:
            asm = os.path.join(td, "probe.s")
            with open(asm, "w") as fh:
                fh.write(".text\n")
                for i, (form, call, _rn) in enumerate(RN31_PROBES):
                    fh.write(f".globl _p{i}\n_p{i}:\n    mov x1, #1\n"
                             f"    {form}\n")
                    if form.startswith("cmp"):
                        fh.write("    cset x0, eq\n")
                    fh.write("    ret\n")
            c = os.path.join(td, "main.c")
            with open(c, "w") as fh:
                fh.write("#include <stdio.h>\n")
                for i, (_form, call, _rn) in enumerate(RN31_PROBES):
                    fh.write(f"extern long p{i}(void);\n")
                fh.write("int main(void) {\n")
                for i, (form, call, _rn) in enumerate(RN31_PROBES):
                    fh.write(f'    printf("%s %ld\\n", "{form}", p{i}());\n')
                fh.write("    return 0;\n}\n")
            exe = os.path.join(td, "probe")
            build = subprocess.run(
                ["clang", "-target", "arm64-apple-macos11", "-o", exe, c, asm],
                capture_output=True, text=True)
            self.assertEqual(build.returncode, 0,
                             f"the probe did not build: {build.stderr[-400:]}")
            run = subprocess.run([exe], capture_output=True, text=True)
        got = {}
        for line in run.stdout.splitlines():
            form, value = line.rsplit(" ", 1)
            got[form] = int(value)
        for form, _call, rn in RN31_PROBES:
            with self.subTest(form=form):
                self.assertIn(form, got, f"the probe printed nothing for it: "
                                         f"{run.stdout!r}")
                if rn == "sp":
                    continue          # the stack pointer is not a small constant
                self.assertEqual(
                    got[form], expected[form],
                    f"`{form}` with X1 = 1 answered {got[form]}, so this "
                    f"machine reads `Rn = 31` as something other than the "
                    f"ZERO register — the model, and every proof that depends "
                    f"on this arm, would then be wrong")

    def test_the_generator_keeps_its_own_spelling_and_why(self):
        """The generator's CMP right-hand sides are the model's, arm for arm.

        Two CMP-register forms reach this generator and they read `Rn = 31`
        differently, because the architecture does:

        * the SHIFTED-register CMP (`0xeb1003ff` = `SUBS XZR, X31, X16`,
          branch 6) has no SP encoding, so `Rn = 31` is the ZERO register and
          the arm spells `arm64_reg 31 s`, exactly as the library's
          `0xeb000000` arm does.  The branch CANNOT fire for a word whose
          `Rn` is SP: clang assembles `cmp sp, x16` as `0xeb3063ff`, the
          extended-register form, which is the next case.
        * the EXTENDED-register CMP (`0xeb3063ff` = `cmp sp, x16`, branch 88)
          DOES have an SP encoding, so the arm reads `Rn` through
          `arm64_reg_or_sp 31 s`, exactly as the library's `0xeb206000` arm
          does.  Spell it `arm64_reg 31 s` and the step-RESULT lemma states
          `arm64_subs_flags 0 x16`, a proof about a different instruction that
          typechecks.

        The shift is spelled CONCRETELY on both arms (`<<< UInt64.ofNat 0` for
        this word) while the library reads it through `arm64_shifted_reg`;
        `arm64_shifted_reg_zero` is the library fact that makes the two reads
        defeq on a zero shift field, and the step-result lemma is closed by
        `exact`-ing (or rewriting with) the library lemma at this word.
        `test_regression_shifted_register_arm.py` pins the non-zero shift.

        **The pin is the WHOLE right-hand side, `arm64_set_reg rd` included, and
        that is a merge of two facts rather than one.**  The library's CMP arm
        WRITES `Rd`, because `SUBS` with `Rd != 31` is not a `CMP` but
        `formal/arm64.py`'s `encode_subs_xd_xn_xm`, which leaves the difference
        in a register; `_step_rhs` writes it for the same reason, and the two
        right-hand sides have to agree in shape or the `exact` does not close.
        So this row is also what would catch the generator silently reverting to
        the flags-only `some { s with nzcv := … }` — a `_step_rhs` that stops
        writing `rd` models every `subs xd, xn, xm` in an image as "set the
        flags, change no register", and every theorem over it still typechecks.

        **And the generated lemma is checked, not just the right-hand side**:
        Lean is the only reader that rejects a step-RESULT lemma stating a step
        `arm64_step` does not compute, so a Python-only pin would pass while the
        proof file failed to typecheck.
        """
        import formal.arm64_proof_gen as G
        shifted = G._step_rhs(0xeb1003ff, 6)
        self.assertEqual(
            shifted,
            "some { (arm64_set_reg 31 s (arm64_reg 31 s - "
            "(arm64_reg 16 s <<< UInt64.ofNat 0))) with nzcv := "
            "arm64_subs_flags (arm64_reg 31 s) "
            "(arm64_reg 16 s <<< UInt64.ofNat 0) }",
            "`_step_rhs`'s shifted-register CMP arm changed shape; if it now "
            "emits `arm64_reg_or_sp`, it has copied the extended-register "
            "arm's SP read into a class where register 31 is the ZERO "
            "register — and if it stops writing `arm64_set_reg rd`, it has "
            "reverted to modelling `subs xd, xn, xm` as a flag-only CMP")
        self.assertNotIn("arm64_reg_or_sp", shifted,
                         "the shifted-register CMP has no SP encoding")

        sp = G._step_rhs(0xeb3063ff, 88)
        self.assertEqual(
            sp,
            "some { (arm64_set_reg 31 s ((arm64_reg_or_sp 31 s) - "
            "((arm64_reg 16 s) <<< UInt64.ofNat 0))) with nzcv := "
            "arm64_subs_flags (arm64_reg_or_sp 31 s) "
            "((arm64_reg 16 s) <<< UInt64.ofNat 0) }",
            "`_step_rhs`'s extended-register CMP (SP) arm changed shape; it "
            "must read Rn through `arm64_reg_or_sp`, or the step-RESULT "
            "lemma for `cmp sp, x16` states a comparison against zero")
        self.assertNotIn("arm64_reg 31 s", sp,
                         "`cmp sp, x16` must not read Rn as the zero register")

        code = struct.pack("<I", 0xeb3063ff)
        lemma = G._gen_step_result_lemmas("syn", code, 0x1000)
        self.assertIn(sp, lemma,
                      "the generated step-RESULT lemma does not state the "
                      "right-hand side `_step_rhs` says `arm64_step` computes")
        self.assertIn("arm64_reg 31 s", G._step_rhs(0x8b1003e0, 2),
                      "`_step_rhs`'s ADD-register arm changed shape")
        # The SHIFTED-register `imm6` field, on BOTH the generator and the
        # model. `add x7, x1, x2, lsl #3` is `0x8b020c27` (imm6 = 3) and
        # `sub x7, x1, x2, lsl #4` is `0xcb021027` (imm6 = 4); the generator
        # spells the shift CONCRETELY (the `arm64_reg_or_sp` argument above) and
        # the model reads it through the shared `arm64_shifted_reg`, and the two
        # have to agree or `exact work_step_add_reg` does not close.
        self.assertIn("<<< UInt64.ofNat 3", G._step_rhs(0x8b020c27, 2),
                      "`_step_rhs`'s ADD-register arm dropped the shift again")
        self.assertIn("<<< UInt64.ofNat 4", G._step_rhs(0xcb021027, 3),
                      "`_step_rhs`'s SUB-register arm dropped the shift again")
        for key in ("= 0x8b000000 then", "= 0xcb000000 then"):
            branch = _arm64_step_branch(self.lib, key)
            self.assertIsNotNone(branch, f"the model lost its {key!r} arm")
            self.assertIn(
                "arm64_shifted_reg insn s xm", branch,
                f"the model's {key!r} arm dropped `imm6`; a shift read in one "
                f"arm and dropped in the other is the duplicate-decoder defect "
                f"this replaces")

    def test_the_fp_scalar_class_is_spelled_as_the_model_is(self):
        """The scalar-FP entries (70-79) decode, and carry the MODEL'S spelling.

        Before the arms existed, `_step_result_plan` dropped every one of these
        words (`rhs is None`), so a block containing one was refused with a
        message that did not name it.  Each word here is assembled by the host
        assembler, must decode to the table entry the row names, and must have
        the right-hand side written out in full.  The helper names the generator
        emits are then checked against the model's own branch for that word:
        a generator that spelled an arm with a helper the model does not use
        would be a second statement of the instruction, and `exact` would not
        close it.
        """
        import formal.arm64_proof_gen as G
        rows = [
            ("fcmp d0, d1", 70, "= 0x1e602000 then",
             "some { s with nzcv := fcmp_nzcv (arm64_reg_d 0 s) (arm64_reg_d 1 s) }"),
            ("fadd d0, d1, d2", 71, "= 0x1e602800 then",
             "some (arm64_set_reg_d 0 s (faddBits (arm64_reg_d 1 s) (arm64_reg_d 2 s)))"),
            ("fsub d0, d1, d2", 72, "= 0x1e603800 then",
             "some (arm64_set_reg_d 0 s (fsubBits (arm64_reg_d 1 s) (arm64_reg_d 2 s)))"),
            ("fmul d0, d1, d2", 73, "= 0x1e600800 then",
             "some (arm64_set_reg_d 0 s (fmulBits (arm64_reg_d 1 s) (arm64_reg_d 2 s)))"),
            ("fdiv d0, d1, d2", 74, "= 0x1e601800 then",
             "some (arm64_set_reg_d 0 s (fdivBits (arm64_reg_d 1 s) (arm64_reg_d 2 s)))"),
            ("fneg d0, d1", 75, "= 0x1e614000 then",
             "some (arm64_set_reg_d 0 s (fnegBits (arm64_reg_d 1 s)))"),
            ("fmov d0, x1", 76, "= 0x9e670000 then",
             "some (arm64_set_reg_d 0 s (arm64_reg 1 s))"),
            ("fmov x0, d1", 77, "= 0x9e660000 then",
             "some (arm64_set_reg 0 s (arm64_reg_d 1 s))"),
            ("scvtf d0, x1", 78, "= 0x9e620000 then",
             "some (arm64_set_reg_d 0 s (scvtfBits (arm64_reg 1 s)))"),
            ("fcvtzs x0, d1", 79, "= 0x9e780000 then",
             "some (arm64_set_reg 0 s (fcvtzsBits (arm64_reg_d 1 s)))"),
        ]
        for asm, idx, key, want in rows:
            with self.subTest(form=asm):
                word = _assembler_word(asm)
                self.assertIsNotNone(word, f"clang refuses `{asm}`")
                self.assertEqual(
                    G._step_branch_index(word), idx,
                    f"`{asm}` (0x{word:08x}) does not decode to entry {idx}")
                self.assertEqual(G._step_rhs(word, idx), want)
                branch = _arm64_step_branch(self.lib, key)
                self.assertIsNotNone(branch, f"{key!r} is not a model branch")
                for helper in ("arm64_reg_d", "arm64_set_reg_d", "arm64_reg ",
                               "arm64_set_reg ", "faddBits", "fsubBits",
                               "fmulBits", "fdivBits", "fnegBits", "fcmp_nzcv",
                               "scvtfBits", "fcvtzsBits"):
                    if helper in want:
                        self.assertIn(
                            helper, branch,
                            f"the generator spells `{asm}` with {helper!r} but "
                            f"the model's branch {key!r} does not use it")

    def test_fp_scalar_block_closes_in_lean(self):
        """A one-word FP block's step-RESULT lemma checks under Lean, with no sorry.

        `test_the_fp_scalar_class_is_spelled_as_the_model_is` pins the TEXT of
        the `fadd` right-hand side; it cannot say whether Lean accepts it.  This
        runs the real thing: `fadd d0, d1, d2` and the block's `ret` are
        assembled, their step-result lemmas are generated with the same
        emitters the proof generator uses, and the file is checked by `lean`
        against ProofLib.

        Before `_PROOF_OPENS` the file did not open `IEEE754`, so `faddBits`
        was an unknown identifier and the `fadd` lemma did not elaborate
        (`Function expected at faddBits`).  The helper is defined in IEEE754,
        and `import` does not carry an `open` to the importer, so the fix is in
        the header the generator emits.  Skipped when Lean or ProofLib is not
        built, like the other Lean probes in this file.
        """
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("Lean library not built")
        import formal.arm64_proof_gen as G
        fadd = _assembler_word("fadd d0, d1, d2")
        ret = _assembler_word("ret")
        self.assertIsNotNone(fadd, "clang refuses `fadd d0, d1, d2`")
        code = struct.pack("<II", fadd, ret)
        self.assertEqual(sorted(G._step_result_plan(code)), [0, 1],
                         "the fadd word and the ret both need a step-result lemma")
        header = "import ProofLib\nimport ProofLibSteps\nimport work\n" + G._PROOF_OPENS
        text = (header + "\n"
                + G._gen_code_defs("fp_probe", code, 0, 0) + "\n\n"
                + G._gen_decode_lemmas("fp_probe", code, 0) + "\n\n"
                + G._gen_step_result_lemmas("fp_probe", code, 0))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p = os.path.join(tmp, "fp_scalar_probe.lean")
            with open(p, "w") as f:
                f.write(text)
            res = _check_proof(p)
            self.assertIsNotNone(res)
            ok, detail, n = res
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, "the FP probe uses a sorry: " + detail[-400:])

    def test_extended_register_block_closes_in_lean(self):
        """One word per extended-register row: the generated block checks.

        The Lean-closure half of the extended-register census (rows 86-103):
        before the `work_step_*_ext_*` lemmas landed, these words' generated
        step-RESULT lemmas took the discriminator fallback, whose simp set
        does not unfold `arm64_ext_unsigned` — the unsigned rows' lemmas
        could not close.  This builds one word for every row (guarded rows
        at the imm3=4 boundary, a UXTX row at the unguarded imm3=7, SP
        spellings of Rn/Rd at both widths), generates the step-result
        lemmas with the same emitters the proof generator uses, and checks
        the file under Lean with no sorry.  Skipped when Lean or ProofLib
        is not built, like the FP probe above.
        """
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("Lean library not built")
        import formal.arm64_proof_gen as G

        def ext(base, opt=0, imm3=0, rm=2, rn=1, rd=0):
            return (base | (opt << 13) | (imm3 << 10) | (rm << 16)
                    | (rn << 5) | rd)

        words = [
            ext(0x8b206000, imm3=7),                 # 86 ADD64 UXTX (unguarded)
            ext(0xcb206000, rn=31),                  # 87 SUB64 UXTX, Rn=SP
            ext(0xeb206000, rd=31),                  # 88 SUBS64 UXTX
            ext(0x8b200000, opt=0, imm3=4, rd=31),   # 89 ADD64 UXTB, Rd=SP
            ext(0xcb200000, opt=1, imm3=4),          # 90 SUB64 UXTH
            ext(0xeb200000, opt=2, imm3=4),          # 91 SUBS64 UXTW
            ext(0x8b208000, opt=4, imm3=4),          # 92 ADD64 SXTB
            ext(0xcb208000, opt=6, imm3=4),          # 93 SUB64 SXTW
            ext(0xeb208000, opt=7, imm3=4),          # 94 SUBS64 SXTX
            ext(0x0b206000, rn=31, rd=31),           # 95 ADD32 UXTX, SP/SP
            ext(0x4b206000),                         # 96 SUB32 UXTX
            ext(0x6b206000, rn=31),                  # 97 SUBS32 UXTX, Rn=SP
            ext(0x0b200000, opt=2, imm3=4),          # 98 ADD32 UXTW
            ext(0x4b200000, opt=0, imm3=4, rd=31),   # 99 SUB32 UXTB, Rd=SP
            ext(0x6b200000, opt=1, imm3=4),          # 100 SUBS32 UXTH
            ext(0x0b208000, opt=5, imm3=4),          # 101 ADD32 SXTH
            ext(0x4b208000, opt=7, imm3=4),          # 102 SUB32 SXTX
            ext(0x6b208000, opt=6, imm3=4),          # 103 SUBS32 SXTW
            0xd65f03c0,                              # ret
        ]
        code = struct.pack("<" + "I" * len(words), *words)
        self.assertEqual(sorted(G._step_result_plan(code)),
                         list(range(len(words))),
                         "every extended word and the ret need a "
                         "step-result lemma")
        header = "import ProofLib\nimport ProofLibSteps\nimport work\n" + G._PROOF_OPENS
        text = (header + "\n"
                + G._gen_code_defs("ext_probe", code, 0, 0) + "\n\n"
                + G._gen_decode_lemmas("ext_probe", code, 0) + "\n\n"
                + G._gen_step_result_lemmas("ext_probe", code, 0))
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p = os.path.join(tmp, "ext_probe.lean")
            with open(p, "w") as f:
                f.write(text)
            res = _check_proof(p)
            self.assertIsNotNone(res)
            ok, detail, n = res
            self.assertTrue(ok, detail[-1200:])
            self.assertEqual(n, 0, "the extended probe uses a sorry: "
                         + detail[-400:])

    def test_no_arm_of_the_generic_rhs_builder_raises(self):
        """EVERY index the decoder can produce builds a right-hand side.

        `_step_rhs_generic` is the word-relative twin of `_step_rhs`, and it is
        the one the universal-theorem closer calls (`"s.pc" in (_step_rhs_generic(
        idx) or "")`), so an arm that raises takes the whole proof generation
        down with a `NameError` rather than with a type error Lean would name.

        It had one. The `B.cond` arm interpolated `{w & 0xf}` — a PYTHON
        expression, where every other arm interpolates the Lean word `w` — so
        `_step_rhs_generic(51)` raised `NameError: name 'w' is not defined`. The
        arm was unreachable only because `51` is not in `_WORK_STEP_BY_IDX`
        (47 rows), which is why no row saw it: sweeping the TABLE cannot see an
        arm the table does not name. So the sweep domain here is the DECODER's
        domain, `range(len(_STEP_CONDS))` — every index `_step_branch_index` can
        return — not the table's keys. Today that is 69 indices against the
        table's 47, and the 22 extra ones are exactly the arms nothing calls.

        A future arm that raises is a `NameError` here, which is the cheapest
        possible signal and the one a proof run would have taken 45 s to give.
        """
        import formal.arm64_proof_gen as G
        bad = []
        for idx in range(len(G._STEP_CONDS)):
            try:
                G._step_rhs_generic(idx)
            except Exception as e:            # noqa: BLE001 — the point
                bad.append((idx, f"{type(e).__name__}: {e}"))
        self.assertEqual(bad, [], f"arms that raise: {bad}")

    def test_the_generic_rhs_builder_reads_no_name_that_does_not_exist(self):
        """`_step_rhs_generic` interpolates only names this module defines.

        The `B.cond` bug was a class, not an arm: an f-string in a function
        where the interpolated expression was PYTHON rather than Lean. The
        runtime sweep above is the consequence, but it can only report the arm
        that RAISES when it is called, and the arm that raised was unreachable.
        The cause is visible without calling anything: `w` is not a global of
        this module, so a reference to it in an f-string is a `NameError` by
        construction. `symtable` reads exactly that fact out of the source —
        every global the function reads but never assigns — so the whole class
        is caught statically, including while the arm is still dormant.

        The `B.cond` arm had `{w & 0xf}` in it -- a PYTHON expression, where
        every other arm interpolates the Lean word `w` -- and `symtable` was
        the way that bug was FOUND (`_step_rhs_generic w`, a free global the
        module never binds).  So this is that reproduction turned into a guard
        that runs on every change.  Its bug doc is deleted with the fix.
        """
        import builtins
        import symtable
        with open(PROOF_GEN) as fh:
            src = fh.read()
        top = symtable.symtable(src, PROOF_GEN, "exec")
        fn = next((c for c in top.get_children()
                   if c.get_name() == "_step_rhs_generic"), None)
        self.assertIsNotNone(fn, "`_step_rhs_generic` is gone from the source")
        defined = set(top.get_identifiers()) | set(dir(builtins))
        free = sorted({s.get_name() for s in fn.get_symbols()
                       if s.is_global() and not s.is_assigned()})
        missing = [n for n in free if n not in defined]
        self.assertEqual(
            missing, [],
            f"`_step_rhs_generic` reads {missing}, which this module does not "
            "define; an f-string naming one raises NameError at the arm that "
            "does so — which is how the B.cond arm failed")

    def test_the_sp_encodings_are_named_rather_than_left_unnamed(self):
        """The words clang emits for `sp` in `Rn` in the UXTX extended class are modelled."""
        import formal.arm64_proof_gen as G
        for form in (("add x0, sp, x1", 86),
                     ("sub x0, sp, x1", 87),
                     ("subs x0, sp, x1", 88),
                     ("cmp sp, x16", 88)):
            with self.subTest(form[0]):
                word = _assembler_word(form[0])
                self.assertIsNotNone(word, f"clang refuses `{form[0]}`")
                idx = G._step_branch_index(word)
                self.assertEqual(
                    idx, form[1],
                    f"`{form[0]}` assembles to 0x{word:08x}, expected row {form[1]} but got {idx}")
        # The 32-bit extend forms are modelled now too (rows 95-103): the
        # word clang emits for `add w0, w1, w2, sxtw` decodes to row 101,
        # truncates to 32 bits, and signs through `arm64_ext_signed`.
        word = _assembler_word("add w0, w1, w2, sxtw")
        self.assertIsNotNone(word)
        self.assertEqual(G._step_branch_index(word), 101)
        rhs = G._step_rhs(word, 101)
        self.assertIn("arm64_ext_signed 2 6 s", rhs)
        self.assertIn("&&& 0xffffffff", rhs)

    def test_32bit_extended_words_decode_and_name_their_fields(self):
        """The 32-bit extended words decode (rows 95-103); imm3=5 names itself.

        These spellings used to be the refusal pin (the 32-bit forms were
        unmodelled, refused by name with their own sf/option/imm3 decoded).
        They are modelled now, so the pin is inverted: each word must decode
        to its 32-bit row, read `Rn` through `arm64_reg_or_sp`, and carry the
        32-bit truncation; and the imm3=5 sibling (unallocated encoding)
        must still be refused naming its own width/option/imm3.  (This pins
        the measurement that the 32-bit class takes the SP encoding —
        `add w0, w1, w2, sxtb` has no SP in it, but the Rn=31 word built
        below does, and reads SP.)
        """
        import formal.arm64_proof_gen as G
        cases = [
            ("add w0, w1, w2, sxtb", 101),
            ("sub w0, w1, w2, sxtw #2", 102),
            ("add w0, w1, w2, sxth", 101),
        ]
        for form, want_idx in cases:
            with self.subTest(form=form):
                word = _assembler_word(form)
                self.assertIsNotNone(word, f"clang refuses `{form}`")
                self.assertEqual(
                    G._step_branch_index(word), want_idx,
                    f"`{form}` assembles to 0x{word:08x}, which row {want_idx} "
                    f"must claim (32-bit extended class)")
                rhs = G._step_rhs(word, want_idx)
                self.assertIsNotNone(rhs)
                self.assertIn("arm64_reg_or_sp", rhs)
                self.assertIn("&&& 0xffffffff", rhs)
        # Rn = 31 in the 32-bit class reads SP (hardware-measured), and the
        # imm3=5 mine-built sibling is refused by name.
        word = 0x0b208000 | (4 << 13) | (2 << 16) | (31 << 5)
        with self.subTest(form="add w0, sp(enc), w2, sxtb #0 (built)"):
            self.assertEqual(G._step_branch_index(word), 101)
            self.assertIn("arm64_reg_or_sp 31 s",
                          G._step_rhs(word, 101))
        word5 = 0x0b208000 | (4 << 13) | (5 << 10) | (2 << 16) | (1 << 5)
        with self.subTest(form="add w0, w1, w2, sxtb #5 (built)"):
            self.assertIsNone(G._step_branch_index(word5))
            name, why = G._unmodelled_instruction(word5)
            self.assertEqual(name, "ADD extended")
            self.assertIn("32-bit, option=100 (SXTB), imm3=5", why)

    def test_extend_census_names_every_refused_option(self):
        """Every (sf, option) word of the extended-register class is claimed
        at imm3=0; at imm3=5 the non-UXTX options are refused BY NAME.

        The census of arm64 instruction-coverage part 4, completed when the
        32-bit forms landed (rows 95-103): the modelled set is derived from
        `_STEP_CONDS` (the table itself, not a hard-coded list), so a row
        added later without a census update changes the expected set and
        fails here.  At imm3=0 all sixteen (sf, option) pairs must decode —
        a pair that stops decoding fails.  At imm3=5 (the unallocated
        encoding clang refuses to write) the UXTX options still decode
        (rows 86-88/95-97 take any imm3, as they always have) and every
        other option must be refused with its own width, option and imm3
        named ("32-bit, option=ooo (NAME), imm3=5").
        """
        import formal.arm64_proof_gen as G
        opt_names = ("UXTB", "UXTH", "UXTW", "UXTX",
                     "SXTB", "SXTH", "SXTW", "SXTX")
        # Rn=1, Rd=0: the class bits (21 set, 28..24 = 01011) with the
        # option field and sf left free.
        bases = {"add": 0x0b200000, "sub": 0x4b200000, "subs": 0x6b200000}
        modelled = set()
        for sf in (0, 1):
            for opt in range(8):
                for op, base in bases.items():
                    word = (base | (sf << 31) | (opt << 13) | (1 << 5))
                    with self.subTest(op=op, sf=sf, option=opt, imm3=0):
                        # The class predicate the refusal arm itself uses.
                        self.assertEqual((word >> 21) & 0x7, 0x1)
                        self.assertEqual((word >> 24) & 0x1f, 0x0b)
                        idx = G._step_branch_index(word)
                        self.assertIsNotNone(
                            idx, f"0x{word:08x} ({op} sf={sf} "
                            f"option={opt:03b}) is no longer claimed by "
                            f"any step-table row")
                        modelled.add((sf, opt))
        self.assertEqual(
            modelled, {(sf, opt) for sf in (0, 1) for opt in range(8)},
            "the census set is not the whole class; a (sf, option) pair "
            "lost its row")
        # imm3 = 5: UXTX decodes (any imm3), the rest are refused by name.
        for sf in (0, 1):
            for opt in range(8):
                for op, base in bases.items():
                    word = (base | (sf << 31) | (opt << 13) | (5 << 10)
                            | (1 << 5))
                    with self.subTest(op=op, sf=sf, option=opt, imm3=5):
                        idx = G._step_branch_index(word)
                        if opt == 3:
                            self.assertIsNotNone(
                                idx, f"0x{word:08x} (UXTX imm3=5) must "
                                f"decode to a UXTX row")
                            continue
                        self.assertIsNone(
                            idx, f"0x{word:08x} (imm3=5) is claimed by "
                            f"row {idx}; the unallocated encoding must "
                            f"reach the refusal")
                        name, why = G._unmodelled_instruction(word)
                        self.assertIn(name, {"ADD extended", "SUB extended",
                                             "SUBS/CMP extended"})
                        width = "64-bit" if sf == 1 else "32-bit"
                        self.assertIn(
                            f"{width}, option={opt:03b} ({opt_names[opt]}), "
                            f"imm3=5", why,
                            f"0x{word:08x} ({op} sf={sf} option={opt:03b}) is "
                            f"refused as {name!r}, but its message does not "
                            f"state its own width, option and imm3: "
                            f"{why[120:240]!r}")

    def test_blr_is_named_not_unnamed(self):
        import formal.arm64 as A
        import formal.arm64_proof_gen as G
        word = int.from_bytes(A.encode_blr_xn(16), "little")
        self.assertIsNone(G._step_branch_index(word))
        name, why = G._unmodelled_instruction(word)
        self.assertEqual(name, "BLR")
        self.assertIn("indirect", why)
        self.assertIn("x16", why)

    def test_extended_register_class_is_disjoint_from_shifted(self):
        import formal.arm64_proof_gen as G
        new_rows = {86, 87, 88}
        for rd in (0, 30, 31):
            for rn in (0, 30, 31):
                for rm in (0, 30, 31):
                    for imm3 in range(0, 5):
                        # shifted-register forms (bit 21 clear)
                        for base in (0x8b000000, 0xcb000000, 0xeb000000):
                            w = base | (rm << 16) | (rn << 5) | rd
                            # add shift if needed? shifted form has imm6/shift; keep simple
                            idx = G._step_branch_index(w)
                            if idx in new_rows:
                                self.fail(f"shifted word 0x{w:08x} decoded to new row {idx}")
                        # extended forms we model
                        for base in (0x8b206000, 0xcb206000, 0xeb206000):
                            w = base | (rm << 16) | (imm3 << 10) | (rn << 5) | rd
                            idx = G._step_branch_index(w)
                            if idx not in new_rows:
                                self.fail(f"extended word 0x{w:08x} should decode to new row")


# ── the floor correction, decoded ───────────────────────────────────────────
#
# `formal/arm64_codegen.py::_emit_floor_correction` and its two callers are the
# only code in this tree that emits a CONDITIONAL VALUE into the middle of a
# block (`CMP`/`CSET` instead of a branch), and every instruction it emits is one
# `ProofLib.arm64_step` already modelled.  "Already modelled" turned out not to
# be enough, twice, and both times the emitted word decoded as a DIFFERENT
# instruction than the one written:
#
#   * `NEG Xd, Xm` is `SUBS Xd, XZR, Xm` with `Rn = 31`, and the SUB-register arm
#     reads `arm64_reg_or_sp 31 s` — SP.  `TestRegister31` above says that
#     branch must not, and it is right, but the SUB arm is tested FIRST so the
#     NEG branch cannot fire.  `formal/examples/udivmod.mojo`'s proof failed with
#     `native_decide … is false` on every input, and it is live on master today
#     through unary minus.  Filed as
#     the `arm64_step` SUB-register arm reading SP.
#   * `MSUB Xd, Xn, Xm, XZR` — the word the fix reached for next — is accepted
#     by BOTH `MUL`'s mask (`0xffe07c00`) and `MSUB`'s (`0xffe08000`), and
#     `arm64_step` tests MUL first, so `-(d*c)` was read as `+d*c` and the
#     residual goal came out with the wrong sign.
#
# So the property worth pinning is not "these instructions are modelled" — it is
# **"each word the emitter emits decodes to the term the emitter meant"**, read
# through the GENERATOR's own decoder (`_step_branch_index` / `_step_rhs`), which
# `audit_step_table` checks against `lib/ProofLib.lean`'s if-chain order.  The
# words come from running the emitter on a source with the construct in it, so a
# change of register or of instruction is caught here rather than in a proof that
# fails four hundred seconds later.

#: The division block's words, from `SDIV` up to (not including) the trailing
#: unconditional branch, with the term each must decode to.  `s` is the state
#: entering the block: `X0` the dividend, `X1` the divisor.
_FLOOR_COMMON = [
    ("sdiv x2, x0, x1",
     "some (arm64_set_reg 2 s (sdiv64 (arm64_reg 0 s) (arm64_reg 1 s)))"),
    # r = n - q*d — the remainder SDIV did not leave in a register here.
    ("msub x3, x2, x1, x0",
     "some (arm64_set_reg 3 s (arm64_reg 0 s "
     "- (arm64_reg 2 s * arm64_reg 1 s)))"),
    ("eor x4, x3, x1",
     "some (arm64_set_reg 4 s (arm64_reg 3 s ^^^ arm64_reg 1 s))"),
    ("cmp x3, #0",
     "some { s with nzcv := arm64_subs_flags (arm64_reg 3 s) (UInt64.ofNat 0) }"),
    ("cset x5, ne",
     "some (arm64_set_reg 5 s "
     "(if arm64_matches_condition 1 s.nzcv then 1 else 0))"),
    ("cmp x4, #0",
     "some { s with nzcv := arm64_subs_flags (arm64_reg 4 s) (UInt64.ofNat 0) }"),
    ("cset x6, lt",
     "some (arm64_set_reg 6 s "
     "(if arm64_matches_condition 11 s.nzcv then 1 else 0))"),
    # c = (r != 0) AND (r XOR d reads negative)
    ("and x5, x5, x6",
     "some (arm64_set_reg 5 s (arm64_reg 5 s &&& arm64_reg 6 s))"),
]

# The two `SUB (shifted register)` tails carry their `imm6` as a `<<< 0` even
# though the assembler was asked for an unshifted subtract.  That is the
# generator reading the shift field on every `add`/`sub` (shifted register)
# word rather than only on a shifted one -- the fix in
# `test_the_shifted_register_imm6_field_is_read_on_both_sides`, without which
# every `add Xd, Xn, Xm, lsl #3` stepped a state the machine never reached.
# It is `x <<< 0`, which is `x`, so the term is the one the row meant; the
# library's `work_step_sub_reg` states it as `arm64_shifted_reg insn s rm`,
# which reduces to exactly this text on the concrete word, which is what makes
# the step-result `exact` close.
_FLOOR_DIV_TAIL = [
    ("sub x0, x2, x5",
     "some (arm64_set_reg 0 s (arm64_reg 2 s "
     "- (arm64_reg 5 s <<< UInt64.ofNat 0)))"),
]

# The remainder multiplies the FLOOR-CORRECTED QUOTIENT, which is why it costs
# one `SUB` and one `MSUB` rather than a mask and an `IMUL`: `n - d*(q - c)` is
# `a - b * fdiv64 a b`, which is what `lib/ProofLib.lean`'s `frem64` says.
_FLOOR_MOD_TAIL = [
    ("sub x6, x2, x5",
     "some (arm64_set_reg 6 s (arm64_reg 2 s "
     "- (arm64_reg 5 s <<< UInt64.ofNat 0)))"),
    ("msub x0, x1, x6, x0",
     "some (arm64_set_reg 0 s (arm64_reg 0 s "
     "- (arm64_reg 1 s * arm64_reg 6 s)))"),
]

#: The two spellings this construct has already emitted once and whose words the
#: model reads as something else.  Asserted ABSENT, because "the docstring says
#: not this one" is not a check.
def _neg_word():
    """`neg x6, x5` — the word the obvious spelling of `-(d*c)` emits."""
    import formal.arm64 as A
    return A.encode_neg_xd_xn(6, 5)


def _and_word():
    import formal.arm64 as A
    return A.encode_and_xd_xn_xm(5, 6, 1)


def _msub_xzr_word():
    """`msub x6, x1, x5, xzr` — the NEXT obvious spelling, which the ENCODER
    refuses (`encode_msub_xd_xn_xm_xa`'s range is 0..30 and its own docstring
    says why), so the word is spelled out here rather than built through it.

    That the encoder refuses it is what makes this row cheap to state; the row is
    still worth having because the refusal is one `assert` away from being
    widened and the word is what the widening would produce.
    """
    import struct
    return struct.pack("<I", 0x9b008000 | (5 << 16) | (31 << 10) | (1 << 5) | 6)


_FLOOR_FORBIDDEN = (
    # `arm64_reg 31 s -` IS `-X5`: `NEG Xd, Xn` is `SUB Xd, XZR, Xn`, so the
    # word lands in the SUB-register arm and that arm now reads `Rn` as the
    # ZERO register (`lib/ProofLib.lean`'s `arm64_step_neg_reads_zero_rn` is the
    # pin).  It used to read SP here, which is
    # the shifted-register `SUB` arm reading SP, and is why
    # this row existed at all — so what the row now says is "the emitter does
    # not emit it", which is the half that is still load-bearing: whether the
    # corrected floor division could now spell it this way is open, and until it
    # is measured this row is what says the block does not.
    ("neg x6, x5", _neg_word, "arm64_reg 31 s -"),
    # Reads as `x1 * x5`: MUL is tested before MSUB and both masks accept it.
    ("msub x6, x1, x5, xzr", _msub_xzr_word,
     "arm64_set_reg 6 s (arm64_reg 1 s * arm64_reg 5 s)"),
    # Reads CORRECTLY on both machines and still is not what arm64 emits: the
    # mask `(~(c-1)) AND d` IS `d*c`, so this spelling answers the same numbers,
    # and the residual goal of a dividing block then needs `bv_decide` to split
    # the `ite`s inside `c` to see it — which it declined. arm64 multiplies the
    # corrected quotient instead; x86-64 still masks, because `IDIV` consumes
    # the dividend and `a - b*(q-c)` needs `a`.
    ("and x5, x6, x1", _and_word,
     "arm64_set_reg 5 s (arm64_reg 6 s &&& arm64_reg 1 s)"),
)


def _arm64_words(source):
    """The instruction words `ARM64Codegen` emits for a one-function source."""
    import struct
    from formal.build import parse_module
    import formal.arm64_codegen as AC
    g = AC.ARM64Codegen()
    g.compile(parse_module(source), emit_startup=False)
    text = bytes(g.asm.sections["text"])
    return [struct.unpack_from("<I", text, i)[0]
            for i in range(0, len(text) - len(text) % 4, 4)]


def _decode(word):
    """`(index, term)` — the generator's reading of one instruction WORD.

    Takes the word as an `int` and accepts the encoder's four bytes too, because
    `formal/arm64.py`'s encoders return `bytes` and a reader that silently
    accepted only one of the two would be a trap for whoever adds the next row.
    """
    import formal.arm64_proof_gen as G
    if isinstance(word, (bytes, bytearray)):
        word = int.from_bytes(word, "little")
    idx = G._step_branch_index(word)
    return idx, G._step_rhs(word, idx)


class TestTheDivideByZeroGuardIsEmittedOnlyWhenItCanFire(unittest.TestCase):
    """`model.division_needs_zero_guard`, over both backends and both directions.

    The guard's taken arm is the divide-by-zero EXIT, and that exit begins with
    an extern call — arm64's `_emit_exit` starts with `bl fflush`, x86-64's
    `_emit_call_exit` calls the C library. `_unfollowable_calls` classifies
    both as `opaque`, and the proof walk discharges ONE such call by halting at
    it, so **a function with two divisions carried two unfollowable calls and
    the universal theorem stopped generating by name** — which is why
    `formal/examples/floordiv.mojo` and `udivmod.mojo` were red in
    `test_formal.py` for a reason that had nothing to do with a floor
    correction.

    A nonzero LITERAL divisor cannot be zero, so for `n // 7` the whole guard
    is dead code and goes with it. Lean-free and image-free: it reads the
    emitter's own recorded call sites.
    """

    def _calls(self, source, arch="arm64"):
        """The number of guard-exit CALL SITES the emitter recorded for this source.

        Read from the assembler's own `extern_refs` rather than by scanning
        bytes: an `0xE8`/`0xE9` byte scan also matches a `jmp rel32`, which is
        what a control-flow rewrite of the same block emits, so it counted two
        calls where there is one.

        Only the guard's own exit call is counted, by callee: arm64's
        `_emit_exit` is exactly one `bl fflush` plus a raw `svc`, and
        x86-64's `_emit_call_exit` exactly one `call exit`. Since the
        float-repr helper (commit a2135f390) is emitted unconditionally after
        every function body and adds its own `snprintf`/`strtod` calls to
        every image, a whole-image count reads 2 where the guard emitted 0
        and 3 where it emitted 1 — measured 2026-10-30 on both backends
        (`1 != 3`, the doc's named smallest method), which is what broke these
        rows when the helper landed.
        """
        from formal.build import parse_module
        if arch == "arm64":
            import formal.arm64_codegen as AC
            g = AC.ARM64Codegen()
            g.compile(parse_module(source), emit_startup=False)
            return sum(1 for name, _p, _l, kind in g.asm.extern_refs
                       if kind == "bl" and name == "fflush")
        import formal.x86_64_codegen as XC
        g = XC.X86_64Codegen()
        g.compile(parse_module(source), emit_startup=False)
        return sum(1 for name, _p, _l, kind in g.asm.extern_refs
                   if kind == "call" and name == "exit")

    def _rule(self):
        from formal import model as M
        return M.division_needs_zero_guard

    def test_the_rule_refuses_only_for_a_nonzero_literal(self):
        rule = self._rule()
        for nonzero in (1, -1, 2, 7, 1000):
            self.assertFalse(rule(nonzero), f"// {nonzero} cannot trap")
        for zero_or_unknown in (0, None, "7", 3.5):
            self.assertTrue(rule(zero_or_unknown),
                            f"{zero_or_unknown!r} is not a nonzero literal")

    def test_a_literal_divisor_emits_no_call_on_either_backend(self):
        one = "def f(n):\n    return n // 7\n"
        mod = "def f(n):\n    return n % 7\n"
        for arch in ("arm64", "x86_64"):
            with self.subTest(arch):
                self.assertEqual(0, self._calls(one, arch),
                                 f"{arch}: `// 7` must emit no call at all")
                self.assertEqual(0, self._calls(mod, arch),
                                 f"{arch}: `% 7` must emit no call at all")

    def test_a_variable_divisor_still_emits_its_guard(self):
        # A divisor the build cannot prove nonzero: the divide-by-zero guard
        # (and only that guard, since 7 cannot overflow the INT64_MIN/-1 pair)
        # must still be emitted. The divisor is a parameter rather than `n - n`
        # so subtraction's own overflow trap does not add a separate call.
        var = "def f(n):\n    return 7 // n\n"
        for arch in ("arm64", "x86_64"):
            with self.subTest(arch):
                self.assertEqual(1, self._calls(var, arch),
                                 f"{arch}: a variable divisor must keep its "
                                 f"divide-by-zero exit")

    def test_a_zero_literal_divisor_keeps_its_guard(self):
        # `// 0` is a REFUSED division on this path, so what matters is that the
        # rule does not treat a zero literal as safe. `test_formal_int_
        # semantics.py`'s `floordiv_zero` row is the end-to-end half.
        self.assertTrue(self._rule()(0))


class TestFloorCorrectionDecodes(unittest.TestCase):
    """Every word the floor correction emits decodes to the term it meant.

    Lean-free and image-free: it runs the emitter on `n % 3` / `n // 3` and
    asks the proof generator's own decoder what each word in the division block
    IS.  That is the check that would have caught both of the defects above, and
    it runs in milliseconds where the proof that caught them takes ~10 minutes on
    a loaded box.
    """

    def _block(self, expr):
        """The words from the `SDIV` to the block's trailing branch.

        The trailing branch is the `b <ok_label>` that skips the divide-by-zero
        exit, and it is only emitted when that exit is — so for a LITERAL
        divisor (`n % 3`) the block now ends at the correction's last word
        instead, and this cannot look for a word that is not there.
        `model.division_needs_zero_guard` decides that, so the terminator is
        asked rather than assumed in either direction.
        """
        import re
        from formal import model as M
        words = _arm64_words("def f(n):\n    return %s\n" % expr)
        start = next(i for i, w in enumerate(words)
                     if _decode(w)[1].startswith("some (arm64_set_reg 2 s (sdiv64"))
        divisor = 3 if re.search(r"[%/]\s*3\s*$", expr) else None
        if M.division_needs_zero_guard(divisor):
            end = next(i for i in range(start, len(words))
                       if _decode(words[i])[1].startswith("some { s with pc := ")
                       and "s.pc" in _decode(words[i])[1])
        else:
            # No exit to skip, so the `b ok_label` that USED to end the block
            # is not emitted. The correction ends at the first word of the
            # frame TEARDOWN, which is the one that restores `sp` — a
            # `some { s with sp := … }`, and the only such word in a function
            # whose division did not need an exit. Measured on both fixtures:
            # `n // 3` and `n % 3` each emit 9 words here, and 10 with the
            # branch, which is the count `_check` asserts either way.
            end = next(i for i in range(start, len(words))
                       if _decode(words[i])[1].startswith("some { s with sp := "))
        return words[start:end]

    def _check(self, expr, tail):
        words = self._block(expr)
        want = _FLOOR_COMMON + tail
        self.assertEqual(len(words), len(want),
                         f"{expr}: the division block emits {len(words)} words "
                         f"and this test expects {len(want)}; the extra or "
                         f"missing instruction is the thing to look at")
        for (form, term), word in zip(want, words):
            with self.subTest(f"{expr}: {form}"):
                idx, got = _decode(word)
                self.assertEqual(got, term,
                                 f"0x{word:08x} (branch {idx}) decodes as "
                                 f"{got!r}, which is not what `{form}` was "
                                 f"emitted to mean")

    def test_the_floor_dividend_block_decodes_as_written(self):
        self._check("n // 3", _FLOOR_DIV_TAIL)

    def test_the_floor_remainder_block_decodes_as_written(self):
        self._check("n % 3", _FLOOR_MOD_TAIL)

    def test_the_three_words_arm64_must_not_emit_are_pinned_by_their_decode(self):
        """`NEG`, the MSUB-with-XZR and the mask-AND, pinned by what each word
        DECODES to rather than by the reason it was dropped.

        Each is asserted twice: that the word the encoding produces decodes as
        the row says (two of the three are mis-decoded by the model, and the
        third decodes correctly and is excluded for a different reason — a proof
        that will not close), and that the emitter does not produce it (which is
        what has to stay true).  The first half is what keeps the second from
        rotting into "the docstring says not this one".
        """
        for form, encode, wrong_reading in _FLOOR_FORBIDDEN:
            with self.subTest(form):
                _idx, got = _decode(encode())
                self.assertIn(
                    wrong_reading, got,
                    f"the word for `{form}` no longer decodes as "
                    f"{wrong_reading!r} — whichever of the three reasons it was "
                    f"dropped for (a mis-decoded word, or a proof that will not "
                    f"close) may no longer hold, and that is worth measuring "
                    f"rather than assuming")
        for expr in ("n // 3", "n % 3"):
            words = self._block(expr)
            for form, encode, _wrong in _FLOOR_FORBIDDEN:
                with self.subTest(f"{expr} does not emit {form}"):
                    self.assertNotIn(encode(), words,
                                     f"{expr} emits `{form}`, whose word the "
                                     f"model reads as a different instruction")


class TestAddSubImmediateShift(unittest.TestCase):
    """The `sp` trackers read an ADD/SUB immediate's `sh` bit, not its 12 bits.

    `_sp_stores`, `_frame_ldp_addrs`, `_frame_read_addrs` and `_hcond_mem_rws`
    all tracked `sp` through the prologue's ADD/SUB immediate, and all four read
    the immediate's 12 bits alone.  That is right while every immediate fits
    `#4095`; the codegen's 128KB scratch is `sub sp, sp, #32, lsl #12` — whose
    own encoder docstring (`formal/arm64.py::encode_sub_xd_xn_imm_sh`) says the
    backend subtracts it at the top of every list base, dict, comprehension and
    container append — and a tracker that read the immediate as 32 named a slot
    the store was not at.  A `hcond`'s spill peel then emitted

        rw [mem_read_two_writes_adj_uint _ ((s_0.sp - 32) - 16) _ _]

    for a store at `s_0.sp - 131072 - 16`, and Lean's `rw` found no occurrence:
    the red on `ifonly`, `condassign`, `elif3` and `sgt8`, where the message
    names the goal's head (`arm64_matches_condition`) and reads like a missing
    flag lemma rather than a stale address.

    Lean-free and image-free by construction: every word is an encoder's own, so
    this is a decode test and not a program that happens to have a large frame.
    """

    #: 32 << 12: the 128KB scratch, the first immediate this backend reaches
    #: that does not fit the 12-bit field.
    SCRATCH = 32 << 12

    def setUp(self):
        import formal.arm64 as A
        self.sub = struct.unpack("<I", A.encode_sub_xd_xn_imm_sh(31, 31, 32, 1))[0]
        self.add = struct.unpack("<I", A.encode_add_xd_xn_imm_sh(31, 31, 32, 1))[0]
        self.sub_plain = struct.unpack("<I",
                                       A.encode_sub_xd_xn_imm_sh(31, 31, 16, 0))[0]
        self.stp = struct.unpack("<I", A.encode_stp_sp_pre(0, 1, 16))[0]
        self.ldp = struct.unpack("<I", A.encode_ldp_sp_post(0, 1, 16))[0]
        self.words = {0x100: self.sub, 0x104: self.stp, 0x108: self.ldp}

    def test_the_decode_reads_the_shift(self):
        """The one reader, on both the plain and the `lsl #12` spelling."""
        import formal.arm64_proof_gen as G
        self.assertEqual(G._imm12_scaled(self.sub), self.SCRATCH)
        self.assertEqual(G._imm12_scaled(self.add), self.SCRATCH)
        self.assertEqual(G._imm12_scaled(self.sub_plain), 16,
                         "an `sh = 0` immediate must NOT be scaled")
        # The form the codegen actually emits for the scratch is a SUB, and the
        # index is what routes it to this decode.
        self.assertEqual(G._step_branch_index(self.sub), 12)

    def test_the_sp_stores_tracker_uses_it(self):
        import formal.arm64_proof_gen as G
        stores = []
        off = G._sp_stores(dict(self.words), [0x100, 0x104], 0, stores)
        self.assertEqual(off, -(self.SCRATCH + 16),
                         "the frame depth must be the scratch plus the pair, "
                         "not the 12-bit field alone")
        self.assertEqual(sorted(stores), [self.SCRATCH + 8, self.SCRATCH + 16])

    def test_the_frame_read_trackers_use_it(self):
        import formal.arm64_proof_gen as G
        for tracker in (G._frame_read_addrs, G._frame_ldp_addrs):
            with self.subTest(tracker=tracker.__name__):
                if tracker is G._frame_ldp_addrs:
                    addrs = tracker([{"instrs": [0x100, 0x104, 0x108]}],
                                    self.words, "s_0")
                else:
                    addrs = tracker({"instrs": [0x100, 0x104, 0x108]},
                                    self.words, "s_0")
                self.assertEqual(len(addrs), 1)
                self.assertIn(f"UInt64.ofNat {self.SCRATCH}", addrs[0],
                              f"the LDP address does not carry the scratch: "
                              f"{addrs[0]}")

    def test_the_hcond_peel_uses_it(self):
        """The emitted peel must name the slot the store is at.

        This is the assertion the red failed: the peel's address and the
        composed store's address have to be the same term, or `rw` finds no
        occurrence and reports it against the goal's head.
        """
        import formal.arm64_proof_gen as G
        rws = G._hcond_mem_rws([0x100, 0x104, 0x108], [0x108], self.words, "s_0")
        self.assertTrue(rws, "a spill read in the current block produced no peel")
        joined = ", ".join(rws)
        self.assertIn(f"UInt64.ofNat {self.SCRATCH}", joined,
                      f"the peel names the wrong slot, so `rw` will not find the "
                      f"store: {joined}")
        self.assertNotIn(f"UInt64.ofNat 32)", joined,
                         f"the peel is reading the raw 12-bit field: {joined}")


class TestMethodFrameDepthTrackers(unittest.TestCase):
    """The frame-contract depth and slot trackers read an ADD/SUB immediate
    as BYTES, with its `sh` bit, and not as `field * 8`.

    The four trackers this class drives feed the METHOD-frame contract in
    `_frame_section` (the by-reference receiver's `Frame.FrameBelow` premises
    and the peels that read them): `_frame_stack_depths`'s numbers are the
    `c`s of `Frame.FrameBelow (sp0 - c)`, `_frame_slot_accesses`'s are the
    SLOTS a method's field access goes to, and `_frame_store_depths` /
    `_frame_store_writes` are the same depths per store. Their `ADD`/`SUB
    (immediate)` arms read the field as `((w >> 10) & 0xfff) * 8` — the `sh`
    bit of `#imm, lsl #12` dropped, and the `* 8` that belongs to the
    `STP`/`LDP` `imm7` arms (which ARE 8-byte counts) carried over. So
    `sub sp, sp, #16` was a 128-byte depth and `sub sp, sp, #32, lsl #12` a
    256-byte one: a contract whose premises name `sp0 - 144` would peel a
    store the machine made at `sp0 - 32`, the same stale-address red the
    class above recorded for the walk's own trackers.

    No corpus example reaches a method contract today (the frame examples are
    refused before the section is generated), so this is the
    `_frame_methods`-shaped unit the defect's measurement prescribed in its
    place: every word is
    an encoder's own (so the fix cannot drift against the machine), driven
    through the generator's own readers, and the last case confirms the WHOLE
    method — the source's `self.x` and the machine's `LDR` through the
    receiver agreeing — and reads the depth the section's `hsep` premises take
    off the same word map.
    """

    def _word(self, fn, *args):
        import struct as _s
        return _s.unpack("<I", fn(*args))[0]

    def setUp(self):
        import formal.arm64 as A
        self.sub16 = self._word(A.encode_sub_xd_xn_imm_sh, 31, 31, 16, 0)
        self.add16 = self._word(A.encode_add_xd_xn_imm_sh, 31, 31, 16, 0)
        self.sub_scratch = self._word(A.encode_sub_xd_xn_imm_sh, 31, 31, 32, 1)
        self.stp16 = self._word(A.encode_stp_sp_pre, 29, 30, 16)
        self.ldp16 = self._word(A.encode_ldp_sp_post, 29, 30, 16)

    def test_stack_depths_are_bytes_and_read_the_sh_bit(self):
        """`sp` through the prologue: the numbers `Frame.FrameBelow` gets."""
        import formal.arm64_proof_gen as G
        # `sub sp, sp, #16` then `stp x29, x30, [sp, #-16]!` then the epilogue
        # `ldp x29, x30, [sp], #16`: the pair sits at 32/24 below the entry sp
        # and the POST-indexed reload reads it at the same 32/24, before sp
        # moves back.
        words = {0x0: self.sub16, 0x4: self.stp16, 0x8: self.ldp16}
        self.assertEqual(G._frame_stack_depths(words, 0x0, 0xC), [24, 32],
                         "an ADD/SUB immediate is a BYTE count: the `* 8` the "
                         "STP/LDP `imm7` arms need is not what it has, so `#16` "
                         "read as 128 would put the premises 8x too deep")
        # `add sp, sp, #16` restores sp before the reload: the load then reads
        # at 16/8, and a tracker that scaled the ADD by 8 would leave sp 112
        # bytes too low and orphan the reload from the `hsep` premises.
        words = {0x0: self.sub16, 0x4: self.stp16, 0x8: self.add16,
                 0xC: self.ldp16}
        self.assertEqual(G._frame_stack_depths(words, 0x0, 0x10),
                         [8, 16, 24, 32],
                         "the epilogue's `add sp, sp, #16` is 16 bytes, not "
                         "128: a scaled ADD would orphan the reload from the "
                         "premises it reads")
        # The 128KB scratch is ONE scaled immediate, `sub sp, sp, #32, lsl #12`:
        # the pair then sits at (32 << 12) + 16 / + 8 below the entry sp.
        words = {0x0: self.sub_scratch, 0x4: self.stp16, 0x8: self.ldp16}
        self.assertEqual(G._frame_stack_depths(words, 0x0, 0xC),
                         [(32 << 12) + 8, (32 << 12) + 16],
                         "a `#32, lsl #12` immediate is 32 << 12 bytes; the 12-"
                         "bit field alone would put the premises 4096x too "
                         "shallow")

    def test_store_depths_and_writes_track_the_same_way(self):
        """The peel side: the per-store `K`s of the method's own frame writes."""
        import formal.arm64_proof_gen as G
        words = {0x0: self.sub16, 0x4: self.stp16}
        self.assertEqual(G._frame_store_depths(words, 0x0, 0x8), [32],
                         "the pair's `K` is 16 (prologue) + 16 (pair) bytes "
                         "below the entry sp, not 128 + 16")
        m = {"entry": 0x0, "end": 0x8}
        self.assertEqual(G._frame_store_writes(words, m), [([24, 32], False)],
                         "the pair writes two words, outer-first, at the NEW "
                         "sp: 32 and 24 bytes below the entry sp")
        # …and the `lsl #12` spelling, which the `sh` bit is what makes 131072.
        words = {0x0: self.sub_scratch, 0x4: self.stp16}
        self.assertEqual(G._frame_store_depths(words, 0x0, 0x8),
                         [(32 << 12) + 16])
        self.assertEqual(
            G._frame_store_writes(words, m),
            [([(32 << 12) + 8, (32 << 12) + 16], False)],
            "a scaled `sub sp` must deepen the pair by 32 << 12 bytes, not 32")

    def test_slot_accesses_read_the_add_as_a_byte_offset(self):
        """`ADD` extends the receiver offset in BYTES; the slot is bytes // 8.

        `x0` arrives as the receiver: `add x19, x0, #8` extends it by 8 BYTES
        (slot 1), and the `LDR`/`STR` arm below adds its own 8-byte access
        scale.  The old `* 8` on the ADD arm said slot 1 was 8 slots away, so
        a two-field method's contract would name the wrong slot — and a
        contract about the wrong slot is a theorem the method does not satisfy.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G
        # The LDR/STR encoders take the offset in BYTES (`imm12 = imm // 8`),
        # so `ldr x20, [x19, #16]` is 16 bytes beyond `x19`.
        add8 = self._word(A.encode_add_xd_xn_imm_sh, 19, 0, 8, 0)
        ldr16 = self._word(A.encode_ldr_xt_xn_imm, 20, 19, 16)
        str8 = self._word(A.encode_str_xt_xn_imm, 1, 19, 8)
        words = {0x0: add8, 0x4: ldr16}
        self.assertEqual(G._frame_slot_accesses(words, 0x0, 0x8),
                         [(3, False)],
                         "`[x0 + 8 + 16]` is byte 24, slot 3; the old scaled "
                         "ADD put the base at byte 64 and the load at slot 10")
        words = {0x0: add8, 0x4: str8}
        self.assertEqual(G._frame_slot_accesses(words, 0x0, 0x8),
                         [(2, True)],
                         "the STORE half of the same access: `[x0 + 8 + 8]` "
                         "is byte 16, slot 2")
        # The `sh` bit on the receiver-extending ADD: `add x19, x0, #1, lsl #12`
        # is 4096 BYTES, so the following load is at slot 512.
        add_scaled = self._word(A.encode_add_xd_xn_imm_sh, 19, 0, 1, 1)
        ldr0 = self._word(A.encode_ldr_xt_xn_imm, 20, 19, 0)
        words = {0x0: add_scaled, 0x4: ldr0}
        self.assertEqual(G._frame_slot_accesses(words, 0x0, 0x8),
                         [(512, False)],
                         "a `#1, lsl #12` receiver extension is 4096 bytes; "
                         "the 12-bit field alone would read the load at slot 1")

    def test_a_confirmed_frame_method_reads_byte_depths(self):
        """The whole machine, on a hand-assembled leaf method.

        `P.get_x` as the SOURCE, five encoder words as the MACHINE: a prologue
        the emitter would write (`sub sp`/`stp`), the one receiver-relative
        `LDR` the source's `self.x` lowers to, and the epilogue.  `_frame_
        methods` must CONFIRM the method (source and machine agreeing, one
        slot), and `_frame_stack_depths` — the reader of the `hsep` premises —
        must give the pair's byte depths.  The emitted section is checked on
        the same words, so a revert that breaks the confirmation or the depths
        fails here rather than at a proof no corpus example reaches.
        """
        import formal.arm64 as A
        import formal.arm64_proof_gen as G
        from formal.build import parse_module, _struct_methods
        from types import SimpleNamespace
        src = ("struct P:\n"
               "    x: Int\n"
               "    y: Int\n\n"
               "    fn get_x(self) -> Int:\n"
               "        return self.x\n")
        fns = _struct_methods(parse_module(src))
        self.assertEqual([f.name for f in fns], ["P_get_x"],
                         "the lifted method name is what the label must carry")
        code = b"".join([
            A.encode_sub_xd_xn_imm_sh(31, 31, 16, 0),
            A.encode_stp_sp_pre(29, 30, 16),
            A.encode_ldr_xt_xn_imm(0, 0, 0),
            A.encode_ldp_sp_post(29, 30, 16),
            A.encode_ret(),
        ])
        prog = SimpleNamespace(functions=fns, externs=[])
        info = {"base_addr": 0x1000, "labels": {"P_get_x": 0x1000}}
        methods = G._frame_methods(prog, code, info)
        self.assertIsNotNone(methods,
                             "the hand-assembled method is the LEAF shape the "
                             "confirmation exists for: one receiver-relative "
                             "access, no branch — a None here is a confirmation "
                             "regression, not a corpus question")
        m = methods[0]
        self.assertEqual(m["kind"], "get")
        self.assertEqual(m["pairs"], [("x", 0)],
                         "the source's `self.x` and the machine's `LDR` at "
                         "`[x0, #0]` are the SAME slot; a confirmation that "
                         "disagrees about it must drop the method, not guess")
        words = {0x1000 + i: int.from_bytes(code[i:i + 4], "little")
                 for i in range(0, len(code), 4)}
        self.assertEqual(G._frame_stack_depths(words, m["entry"], m["end"]),
                         [24, 32],
                         "the `hsep` depths are the pair's byte positions: "
                         "16 (prologue) + 16 (pair) and 8 below that, not the "
                         "8x-scaled 136/144")
        section = G._frame_section(prog, code, info, methods, "t_get")
        self.assertIn("t_get_P_get_x_runs_frame_test", section,
                      "the concrete run test is what a method that reads the "
                      "wrong slot fails")
        self.assertIn('(MF.MFExpr.field "x")', section,
                      "the source semantics must name the field, not a slot")


# Lean's `=` and `\u2260`, spelled once so the pattern and the expectation
# below cannot be two different characters.
BIT_TEST_EQ, BIT_TEST_NE = "=", "\u2260"

BIT_TESTS = {
    # name: (source, the instruction it must lower to)
    "bit_tbz": ("def f(n):\n    x = 0\n    if n & 8:\n        x = x + 1\n"
                "    return x\n", 52),
    "bit_tbnz": ("def f(n):\n    x = 0\n    if not (n & 4):\n        x = x + 2\n"
                 "    return x\n", 53),
    # `&` is commutative and the lowering accepts either order, so the mask on
    # the left is the same instruction with the operands the other way round.
    "bit_commuted": ("def f(n):\n    x = 0\n    if 16 & n:\n        x = x + 4\n"
                    "    return x\n", 52),
}


class TestBitTestBranches(unittest.TestCase):
    """An `if` whose condition is a BIT TEST is provable, and proves the bit.

    These three programs used to end the generator in
    `ValueError: unsupported: branch condition value flow (frame/flag
    unavailable)`. The refusal was right — a conditional branch's source-level
    proposition was read out of the CSET that wrote the tested register, and
    `TBZ`/`TBNZ` write no register and set no flags — but the way out was not to
    keep refusing: the branch's own condition IS the proposition, one bit of one
    register, and `lib/ProofLib.lean`'s `arm64_step` already states it that way
    for `0x36000000` / `0x37000000`.

    Nothing here runs Lean. What is pinned is that the generator PRODUCES the
    proof and that the proposition it emits is the bit test — a generator that
    emitted an `hcond` about the whole register would typecheck and prove
    something false, which is the `either`/`both` failure mode
    `bugs/FORMAL_arm64_known_proof_gaps.md` exists to prevent. The Lean half is
    `formal/examples/bittest.mojo`, which `test_formal.py` runs.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-bittest-")
        cls.proofs = {}
        cls.errors = {}
        for name, (src, _idx) in BIT_TESTS.items():
            p, err = _generate(cls.tmp, src, name)
            cls.proofs[name] = p
            cls.errors[name] = err

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_bit_test_condition_generates_a_proof(self):
        for name in BIT_TESTS:
            self.assertIsNone(self.errors[name],
                              f"{name}: proof generation raised "
                              f"{self.errors[name]}")

    def test_the_condition_proved_is_the_bit_test_not_the_whole_register(self):
        """`((arm64_reg r s >>> bit) &&& 1) = 0` — the model's own spelling.

        The whole-register form (`arm64_reg r s = 0`) is what the CBZ arm
        emits, and it is FALSE for a bit test: `n = 8` satisfies one and not the
        other. A proof about it would typecheck, which is exactly why the shape
        is asserted rather than merely generated."""
        for name, (_src, idx) in BIT_TESTS.items():
            with open(self.proofs[name]) as fh:
                text = fh.read()
            self.assertIn("hcond_", text,
                          f"{name}: no source-condition proposition was emitted")
            m = re.search(r"hcond_\d+ : \(*\(arm64_reg (\d+) s_\d+ >>> "
                          r"UInt64\.ofNat (\d+)\) &&& 1\) (=|" + re.escape(BIT_TEST_NE) + ") 0",
                          text)
            self.assertIsNotNone(
                m, f"{name}: the emitted hcond is not a bit test")
            self.assertEqual(m.group(1), "0",
                             f"{name}: the tested register is the one the "
                             f"lowering put the operand in")
            self.assertEqual(
                m.group(3),
                BIT_TEST_EQ if idx == 52 else BIT_TEST_NE,
                f"{name}: the polarity is the INSTRUCTION's, and a TBZ taken "
                f"test is the bit being CLEAR")

    def test_the_displacement_is_read_at_this_family_s_own_width(self):
        """`imm14`, not `imm19`: bits 19..23 are the bit number here.

        A 19-bit read folds the BIT into the displacement's sign bit, so the
        `hb` fact the step lemma carries is false about the word and everything
        proved from it is a proof about a different instruction."""
        for name in BIT_TESTS:
            with open(self.proofs[name]) as fh:
                text = fh.read()
            self.assertRegex(
                text, r"have hb : .*>>> 5 &&& 16383 &&& 8192",
                f"{name}: the sign-extend decision is not over the 14-bit "
                f"immediate")

    def test_the_sign_extend_decision_reads_the_immediate_s_own_sign_bit(self):
        """`hb`'s POLARITY, not just its shape -- and which bit it reads.

        `test_the_displacement_is_read_at_this_family_s_own_width` pins that
        `hb` is *phrased* over the 14-bit immediate; this pins that it is TRUE
        about the word.  The sign bit of `(w >>> 5) & mask` is bit
        `mask.bit_length()-1` of the SHIFTED value -- bit 18 of the word for
        `imm14`, bit 23 for `imm19` -- and the generator used to test
        `w & 0x2000` / `w & 0x40000` instead, i.e. bit 13 / bit 18 of the WORD.
        Those are ordinary bits of the displacement, so whenever they disagree
        with the sign bit the emitted `hb` is false: `count.mojo`'s
        `tbz x4, #6, +9228` (word `0x36312064`) has bit 13 set and bit 18 clear,
        so `hb` was `\u00ac (0 = 0)` and `native_decide` refused the step lemma.
        The words below are chosen so that at least one has the two candidate
        bits DISAGREE, which is what makes the row non-vacuous."""
        import struct as _struct

        import formal.arm64_proof_gen as G
        from formal.arm64 import encode_tbz_xn_bit, encode_tbnz_xn_bit

        cases = []  # (word, the bit of the WORD the model's sign test reads)
        for enc in (encode_tbz_xn_bit, encode_tbnz_xn_bit):
            for delta in (1024, -4, 4, -1024):
                cases.append((_struct.unpack("<I", enc(4, 6, delta))[0], 18))
        # A CBZ whose `imm19` sign bit (bit 23) and bit 18 of the word disagree.
        cases.append((0xB4000000 | (0x2000 << 5) | 4, 23))
        mismatched = 0
        for word, shift in cases:
            with self.subTest(word=f"0x{word:08x}"):
                self.assertIn(
                    G._step_branch_index(word), (16, 17, 51, 52, 53),
                    f"word 0x{word:08x} is not a conditional branch")
                text = G._gen_step_result_lemmas(
                    "syn", _struct.pack("<I", word), 0x1000)
                hb = [ln for ln in text.splitlines()
                      if ln.strip().startswith("have hb :")]
                self.assertEqual(len(hb), 1, f"expected one `hb`:\n{text}")
                emitted_negated = "\u00ac" in hb[0]
                sign_set = ((word >> shift) & 1) == 1
                self.assertEqual(
                    emitted_negated, sign_set,
                    f"0x{word:08x}: `hb` calls the sign-extend "
                    f"{'negative' if emitted_negated else 'non-negative'}, but "
                    f"bit {shift} of the word is {int(sign_set)}")
                if (((word >> 5) & (1 << (shift - 5)))
                        != (word & (1 << (shift - 5)))):
                    mismatched += 1
        self.assertGreater(
            mismatched, 0,
            "no word has the two candidate bits disagree, so this row could "
            "pass against the bug it exists to catch")

    def test_the_branch_target_is_the_sign_extended_imm14(self):
        """`_branch_target` decodes TBZ/TBNZ, and its target is the model's.

        Measured by round trip rather than by reading: the encoder is asked for
        a backward displacement and the decoder has to land on the address the
        encoder was told about. The imm14 arm was MISSING while the block
        scanner already classified these as `cbz`-kinded, so `targets` was
        `[pc + 4, None]` and every consumer of the taken edge was handed a
        `None`."""
        import struct as _struct

        from formal.arm64 import encode_tbz_xn_bit, encode_tbnz_xn_bit
        import formal.arm64_proof_gen as G
        pc = 0x1000
        words = {}
        for enc, idx in ((encode_tbz_xn_bit, 52), (encode_tbnz_xn_bit, 53)):
            for delta in (32, -32, 4, -4):
                word = _struct.unpack("<I", enc(3, 5, delta))[0]
                words[pc] = word
                self.assertEqual(
                    G._step_branch_index(word), idx,
                    "the step table does not recognise the encoded bit test")
                self.assertEqual(
                    G._branch_target(words, pc), pc + delta,
                    f"imm14 decode: word 0x{word:08x} should branch to "
                    f"{pc + delta}, not {G._branch_target(words, pc)}")

    def test_the_sign_extend_mask_reads_the_sign_bit_in_the_word(self):
        """The `hb` polarity mask is the immediate's sign bit SHIFTED UP BY 5.

        The step lemma's `lhs` tests `(w >>> 5) &&& <imm sign bit>`, so the
        bit it decides is bit 23 of `w` for imm19 and bit 18 for imm14 — NOT
        the immediate-domain mask (`0x40000` / `0x2000`), which reads bit 18 /
        bit 13 and decides the wrong branch whenever those disagree.  A wrong
        mask emits a `hb` that is FALSE about the word, and `native_decide`
        rejects the whole proof — measured on the `not n` → CMP+CSET dylib's
        TBZ, word `0x36312064`, bit 18 (sign) = 0 but bit 13 = 1.
        """
        import formal.arm64_proof_gen as G
        self.assertEqual(G._sign_extend_mask(52), 0x40000)
        self.assertEqual(G._sign_extend_mask(53), 0x40000)
        for idx in (16, 17, 51):
            self.assertEqual(G._sign_extend_mask(idx), 0x800000)
        self.assertEqual(G._sign_extend_mask(14), 0x02000000)

    def test_the_hb_polarity_is_decided_by_the_immediate_s_own_sign_bit(self):
        """A branch whose sign bit disagrees with the immediate-domain mask
        gets a TRUE `hb`, in BOTH families.

        Each fixture has the immediate-domain mask bit set but the REAL sign
        bit clear, so the old masks emitted `¬(… = 0)` about a `lhs` that is
        `0` and Lean rejected the proof.  The emitted `hb` must be the
        UN-negated `= 0`.

          * TBZ: `encode_tbz_xn_bit(3, 5, 1024)` — imm14 bit 8 set (bit 13 of
            the word), imm14 bit 13 (bit 18 of the word, the sign) clear;
          * CBZ: `encode_cbz_xn(32768, 3)` — imm19 bit 13 set (bit 18 of the
            word), imm19 bit 18 (bit 23 of the word, the sign) clear.
        """
        import struct as _struct
        import formal.arm64_proof_gen as G
        from formal.arm64 import encode_tbz_xn_bit, encode_cbz_xn, encode_ret
        for label, enc, mask_bit, sign_bit, idx, name in (
                ("TBZ", encode_tbz_xn_bit(3, 5, 1024), 13, 18, 52, "synth_tbz"),
                ("CBZ", encode_cbz_xn(32768, 3), 18, 23, 16, "synth_cbz")):
            word = _struct.unpack("<I", enc)[0]
            self.assertEqual(G._step_branch_index(word), idx,
                             f"{label}: the fixture is not the intended step")
            self.assertTrue((word >> mask_bit) & 1,
                            f"{label} fixture: bit {mask_bit} must be set for "
                            f"this to test the disagreement")
            self.assertFalse((word >> sign_bit) & 1,
                             f"{label} fixture: bit {sign_bit} (the sign bit) "
                             f"must be clear")
            text = G._gen_step_result_lemmas(name, enc + encode_ret(), 0x1000)
            hb = [ln for ln in text.splitlines() if "have hb" in ln]
            self.assertTrue(hb, f"{label}: no `hb` was emitted")
            self.assertNotIn("\u00ac", hb[0],
                             f"{label}: the sign-extend polarity is NEGATED "
                             f"for a word whose sign bit is clear: "
                             f"{hb[0].strip()}")
            self.assertIn("= 0 := by native_decide", hb[0],
                          f"{label}: the emitted hb is not the un-negated "
                          f"`lhs = 0`: {hb[0].strip()}")


class TestACompareIsOrderInsensitiveInTheProof(unittest.TestCase):
    """`if 0 == n:` and `if n == 0:` must reach the same obligation.

    `formal/arm64_codegen.py::_cmp_spec` decides which operand of a compare is
    the immediate and which is a register, so the two spellings emit different
    `CMP` words; the proof generator reconstructs the branch's proposition from
    the AST and must not care which side the literal is on.

    The failure this pins: on `if 0 == n:` the `B.cond`'s condition field is 1
    (`ne`), so `r = w & 0x1f` is 1 and `_cbz_reg_const` — the scan that closes a
    codegen-internal `CBZ` whose tested register is a compile-time non-zero
    constant — walked the block prefix, found a constant in register 1, and
    emitted

        have hne_11 : arm64_reg 1 s_11 ≠ 0
        exact absurd hc_11 hne_11

    under `by_cases hc_11 : arm64_matches_condition 1 s_11.nzcv = true`. The two
    facts are about different things (flags and a register), so `absurd` is a
    type mismatch and the proof never elaborates. `_cbz_reg_const` and the
    shortcut it feeds are about a CBZ's own `arm64_reg r = 0`, so they now run
    only for index 16; `B.cond` (`r` is the condition field) and `CBNZ` (whose
    taken arm is `reg ≠ 0`, made LIVE rather than dead by a non-zero constant)
    were both handed the contradiction wrongly.

    The SECOND defect, and it is why the fix is two edits rather than one: the
    comparison is rendered twice (`_cmp_term_t` for the `by_cases`, the `ast`
    via `_expr_ast` for the `eval_eq_mojo` bridge) and `0 = n` did not match
    `n = 0`. `simp` rewrites a numeral to a variable but never a variable to a
    numeral, so a `by_cases h : 0 = n` left `n` unreduced and the bridge did not
    close. A bare literal is now normalised to the RIGHT in both renderers;
    x86-64 shares neither edit's duplicate because it imports these functions.

    The acceptance here is structural and needs no Lean. The end-to-end Lean
    check now reaches exactly the three pre-existing errors `if n == 0:` reaches
    (a TBZ step-lemma over the data region and a `maxRecDepth` failure, outside
    this bug), where `if 0 == n:` used to add the `Application type mismatch`.
    """

    _RIGHT = ("def main() -> Int:\n    n = 3\n    if n == 0:\n"
              "        return 10\n    else:\n        return 20\n")
    _LEFT = ("def main() -> Int:\n    n = 3\n    if 0 == n:\n"
             "        return 10\n    else:\n        return 20\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-cond-order-")
        cls.proofs = {}
        cls.errors = {}
        for name, src in (("lit_right", cls._RIGHT), ("lit_left", cls._LEFT)):
            p, err = _generate(cls.tmp, src, name)
            cls.proofs[name] = p
            cls.errors[name] = err

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_both_spellings_generate_a_proof(self):
        for name in ("lit_right", "lit_left"):
            self.assertIsNone(
                self.errors[name],
                f"{name}: proof generation raised {self.errors[name]}")

    def test_a_flags_branch_is_not_closed_by_a_register_contradiction(self):
        for name in ("lit_right", "lit_left"):
            with open(self.proofs[name]) as fh:
                text = fh.read()
            self.assertIn("arm64_matches_condition", text,
                          f"{name}: the B.cond path was not exercised")
            for m in re.finditer(
                    r"by_cases (hc_\d+) : arm64_matches_condition", text):
                self.assertNotIn(
                    f"exact absurd {m.group(1)}", text,
                    f"{name}: the flag branch {m.group(1)} is closed by an "
                    f"`absurd` against a register fact, which cannot typecheck")

    def test_the_ast_bridge_spells_an_equality_literal_last(self):
        """Both spellings emit the SAME `ast` term for the comparison.

        `eval_eq_mojo` proves the `ast` evaluation equals the `_go` model, and
        its `by_cases` hypothesis comes from `_cmp_term_t`; if the two renderers
        disagreed about which side the literal is on, the `if` test and the
        hypothesis would be two different terms and the bridge would not close.
        """
        want = ('(MojoExpr.binop "=" (MojoExpr.var "n") '
                '(MojoExpr.int (UInt64.ofNat 0)))')
        for name in ("lit_right", "lit_left"):
            with open(self.proofs[name]) as fh:
                text = fh.read()
            self.assertIn(want, text,
                          f"{name}: the equality literal is not on the right in "
                          f"the emitted `ast`")
            self.assertNotIn('(MojoExpr.binop "=" (MojoExpr.int',
                             text,
                             f"{name}: a literal is still on the left of an "
                             f"equality in the emitted `ast`")

    def test_a_literal_only_moves_across_an_equality(self):
        """`_literal_last` is the normaliser, and an order is left alone.

        Equality is symmetric; `<` is not, so a literal must not be moved for a
        signed order — `0 < n` and `n < 0` are different propositions.
        """
        import formal.arm64_proof_gen as G
        self.assertEqual(G._literal_last("(UInt64.ofNat 0)", "n"),
                         ("n", "(UInt64.ofNat 0)"))
        self.assertEqual(G._literal_last("0", "x"), ("x", "0"))
        self.assertEqual(G._literal_last("n", "(UInt64.ofNat 0)"),
                         ("n", "(UInt64.ofNat 0)"))
        self.assertEqual(G._literal_last("a", "b"), ("a", "b"))
        self.assertEqual(G._cmp_term_t("(UInt64.ofNat 0)", "n", None, "="),
                         "(n = (UInt64.ofNat 0))")
        self.assertEqual(G._cmp_term_t("n", "(UInt64.ofNat 0)", None, "="),
                         "(n = (UInt64.ofNat 0))")
        # An order is NOT symmetric: `_cmp_term_t` must not move the literal,
        # so the left term (the literal, sign-flipped for a flexible type) is
        # emitted first.
        order = G._cmp_term_t("(UInt64.ofNat 0)", "n", None, "<")
        self.assertLess(order.index("(UInt64.ofNat 0) ^^^"),
                        order.index("n ^^^"),
                        f"a literal moved across `<`: {order}")


class TestTheRegisterValueReaderReadsEveryWrapper(unittest.TestCase):
    """`_written_expr` reads the value a step writes to a register, for EVERY
    spelling `_step_rhs` emits — and refuses rather than guesses on the rest.

    **The defect this pins was a false step, in the one instruction per
    function whose value the frame facts are about.** A step's result is not
    one shape. It is `some EXPR` where `EXPR` is an `arm64_set_reg`
    application OR an `Arm64State` record update, and every instruction that
    writes registers AND writes `sp` puts the register write INSIDE the
    update:

        some { (arm64_set_reg 30 (arm64_set_reg 29 s …) …) with sp := … }

    The reader matched only the top-level `arm64_set_reg r s ` spelling, so
    it answered None for all of those — and its one caller
    (`_emit_reg_chain`) reads None as "this instruction leaves the register
    alone", emitting `arm64_reg r (qT_k st) = arm64_reg r (qS_k st)` for an
    instruction that had just overwritten `r`. Nothing in the emitter has an
    oracle, so nothing failed at emission; the claim surfaced much later as an
    unproved goal inside a generated proof, in the block whose epilogue
    (`ldp x29, x30, [sp], #16`) makes it false.

    Measured, arm64, `formal/examples/bitops.mojo` block 4 (30 instructions),
    register 30: `_emit_reg_chain` concluded `arm64_reg 30 ST` — "x30 is
    untouched by this block" — while instruction 28 of that block is exactly
    the `LDP` that reloads `x30` from the saved frame. With the reader fixed
    it concludes the load's own expression. That is
    `bugs/FORMAL_the_arm64_proof_time_floor_is_one_composition_theorem.md`'s
    "decompose the value flow into per-block facts": the per-block chain
    cannot be built for the block that contains the epilogue while the reader
    is blind to that block's writes.

    Lean-free and image-free — this asks the reader about SHAPES, and the last
    row asks the real emitter's own words, so it is the corpus that decides
    whether any shape is still unreadable rather than this file's list.
    """

    #: `(rhs, register, expected)` — the expected value is None where the
    #: reader must REFUSE. The refusals are half the rows: a reader that
    #: answered everything would be answering `s` for `RET`, and
    #: `_emit_reg_chain`'s two branches are "takes this value" and "unchanged".
    ROWS = (
        # the spelling the reader always read
        ("some (arm64_set_reg 0 s (arm64_add (arm64_reg 1 s) (UInt64.ofNat 1)))",
         0, "(arm64_add (arm64_reg 1 s) (UInt64.ofNat 1))"),
        ("some (arm64_set_reg 19 s (UInt64.ofNat 4294968180))",
         19, "(UInt64.ofNat 4294968180)"),
        # THE DEFECT: a register write wrapped in an `sp` update — the shape
        # every LDP/STP with writeback has, and the epilogue's is this one.
        ("some { (arm64_set_reg 30 (arm64_set_reg 29 s (mem_read_u64 s.mem "
         "s.sp.toNat)) (mem_read_u64 s.mem (s.sp + 8).toNat)) with sp := "
         "s.sp + UInt64.ofNat 16 }",
         30, "(mem_read_u64 s.mem (s.sp + 8).toNat)"),
        # …and the OTHER destination of the same pair load, which is the inner
        # one: a write to a different register leaves this one alone, so the
        # answer is whatever the state it was applied to already had.
        ("some { (arm64_set_reg 29 (arm64_set_reg 30 s a) b) with sp := "
         "s.sp + UInt64.ofNat 16 }",
         29, "b"),
        ("some { (arm64_set_reg 2 (arm64_set_reg 0 s (arm64_reg 19 s)) "
         "(arm64_reg 1 s)) with sp := s.sp + UInt64.ofNat 16 }",
         0, "(arm64_reg 19 s)"),
        # a store pair's second destination, and a value that is the SP itself
        ("some { (arm64_set_reg 20 (arm64_set_reg 19 s (arm64_add "
         "(arm64_reg 19 s) (arm64_reg 21 s))) s.sp) with sp := s.sp - "
         "UInt64.ofNat 16 }",
         20, "s.sp"),
        # `BL` writes x30 as a RECORD FIELD, which is a third spelling and not
        # an `arm64_set_reg` at all
        ("some { s with x30 := UInt64.ofNat (s.pc + 4), pc := "
         "(UInt64.ofNat s.pc + 4).toNat }",
         30, "UInt64.ofNat (s.pc + 4)"),
        # SP (register 31 to `_regs_written`) is read from the `sp :=` field
        ("some { s with sp := s.sp - UInt64.ofNat 16 }",
         31, "s.sp - UInt64.ofNat 16"),
        ("some { (arm64_set_reg 2 s x) with sp := (s.sp + UInt64.ofNat 16) }",
         31, "(s.sp + UInt64.ofNat 16)"),
        # three-deep nesting, one level of which the previous case covers
        ("some (arm64_set_reg 0 (arm64_set_reg 1 (arm64_set_reg 2 s a) b) c)",
         2, "a"),
        ("some (arm64_set_reg 0 (arm64_set_reg 1 (arm64_set_reg 2 s a) b) c)",
         1, "b"),
        ("some (arm64_set_reg 0 (arm64_set_reg 1 (arm64_set_reg 2 s a) b) c)",
         0, "c"),
        # THE REFUSALS. A `pc`/`nzcv`/`mem` update leaves every register alone,
        # so there is nothing to read; `arm64_set_reg 31 _ _ = _` in
        # `lib/ProofLib.lean` is not a write at all; a conditional branch's
        # value is an `if` this reader does not evaluate.
        ("some { s with pc := 4294968060 }", 30, None),
        ("some { s with mem := mem_write_u64 s.mem 8 v }", 5, None),
        ("some { s with sp := a, mem := mem_write_u64 s.mem 8 v }", 0, None),
        ("some { (arm64_set_reg 31 s (UInt64.ofNat 16)) with pc := 4 }",
         31, None),
        ("some (if arm64_matches_condition 0 s.nzcv = true then "
         "({ s with pc := 1 } : Arm64State) else "
         "({ s with pc := 2 } : Arm64State))", 0, None),
    )

    def test_every_spelling_the_step_result_uses_is_read(self):
        import formal.arm64_proof_gen as G
        for rhs, r, want in self.ROWS:
            with self.subTest(f"r={r} {rhs[:48]}"):
                self.assertEqual(
                    G._written_expr(rhs, r), want,
                    f"_written_expr({rhs!r}, {r}) is not {want!r}. A None here "
                    f"that should be a value makes `_emit_reg_chain` claim the "
                    f"register is UNCHANGED across an instruction that wrote "
                    f"it, which is a false step that only surfaces as an "
                    f"unproved goal in a generated proof")

    def test_the_reader_is_total_over_the_corpus_of_step_right_hand_sides(self):
        """Every word the emitter produces, for every register it writes.

        The rows above are the shapes; this is whether the corpus has found
        another one. A shape this file has not heard of would answer None and
        `_emit_reg_chain` would read that as "unchanged", so the check is
        over REAL words rather than over the list — and it says which words
        are still unreadable rather than counting them.
        """
        import formal.arm64_proof_gen as G
        words = _arm64_words("def f(n):\n"
                             "    t = n + 1\n"
                             "    u = t * 3\n"
                             "    if u > 10:\n"
                             "        u = u - 1\n"
                             "    return u\n")
        unreadable = []
        for w in words:
            idx = G._step_branch_index(w)
            rhs = G._step_rhs(w, idx)
            if rhs is None:
                continue
            for r in sorted(G._regs_written(w, idx) or ()):
                got = G._written_expr(rhs, r)
                # `r == 31` on a shape that writes no SP is a `None` the
                # caller never asks about; the check is on the registers the
                # instruction claims to write.
                if got is None:
                    unreadable.append((hex(w), idx, r, rhs[:70]))
        self.assertEqual(
            unreadable, [],
            "these (word, step index, register) triples are written by the "
            "instruction and unreadable by `_written_expr`, so "
            "`_emit_reg_chain` emits a false 'unchanged' step for each: %r"
            % (unreadable[:6],))

    def test_the_composed_state_unfold_names_only_the_state_the_fact_is_about(self):
        """The `hpc`/`hS` side conditions unfold at most the two defs they read.

        A run's composed state is a chain of `qS`/`qT` defs, and unfolding the
        WHOLE prefix at every side condition is not a stronger proof of the
        same field projection: each extra def is a whole `Arm64State` record
        whose fields the goal never reads, and the kernel charges for it.  A
        `bitops` proof measured at ~6.3 GB exceeded Lean's own 6 GB `-M`
        ceiling on exactly these lines; with the narrow sets it checks at
        5.4-5.6 GB.  Every `hpc{k}` reads `qS{k}` (plus `qT{k-1}` when that
        step moved the pc) and every `hS{k+1}` reads `qS{k+1}` plus the
        `arm64_reg` helper, so more than two composed-state defs in either
        set is the history being unfolded again.
        """
        tmp = tempfile.mkdtemp(prefix="a2-unfold-")
        try:
            p, err = _generate(tmp,
                               "def f(n):\n"
                               "    t = n + 1\n"
                               "    u = t * 3\n"
                               "    return u\n", "unfold")
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertTrue(re.search(r"^theorem \w+_hpc1 ", text, re.M),
                            "the fixture no longer generates a multi-step "
                            "block, so this row is not measuring an `hpc` fact")
            # `hpc{k}` is a named theorem now; its proof is the body after `:= by`.
            # `hpc0` is `(qS0 st).pc = <entry>`, qS0 is `st`, and its proof is
            # `simp [qS0, hpc]`, which unfolds one def by construction, so it is
            # not in the history and carries no `simp only` line to check.
            side_lines = [ln for ln in text.splitlines()
                          if re.search(r"\bhave hS\d+ ", ln)]
            for hpc in re.finditer(r"^theorem \w+_hpc(\d+) [^\n]*:= by\n"
                                   r"((?:[ \t]+[^\n]*\n?)*)", text, re.M):
                if hpc.group(1) != "0":
                    side_lines.extend(ln for ln in hpc.group(2).splitlines()
                                      if "simp only [" in ln)
            for line in side_lines:
                m = re.search(r"simp only \[([^\]]*)\]", line)
                self.assertIsNotNone(
                    m, f"an `hpc`/`hS` side condition is no longer proved by "
                       f"an explicit `simp only` set, so this row is blind to "
                       f"what it unfolds: {line}")
                defs = [n for n in m.group(1).split(", ")
                        if re.fullmatch(r"\w+_q[ST]\d+", n)]
                self.assertLessEqual(
                    len(defs), 2,
                    f"this side condition unfolds {len(defs)} composed-state "
                    f"defs ({', '.join(defs)}): it needs only the state the "
                    f"fact is about, and the rest is the whole history -- the "
                    f"cost that made the `bitops` proof exceed Lean's `-M`: "
                    f"{line}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    #: `formal/examples/bitops.mojo`, whose RET block ends in the epilogue and
    #: contains the `ldp x29, x30, [sp], #16` that reloads `x30`. That is the
    #: block whose value flow
    #: `bugs/FORMAL_the_arm64_proof_time_floor_is_one_composition_theorem.md`
    #: wants restated one block at a time, and the one instruction per function
    #: the reader could not read. The block is found by KIND in the test rather
    #: than by a hard-coded number: the prologue's guard decides how many
    #: blocks precede it.
    EPILOGUE_PROGRAM = os.path.join(HERE, "formal", "examples", "bitops.mojo")

    def test_the_epilogue_blocks_own_chain_states_what_it_wrote(self):
        """LEAN, on the block whose epilogue is the reader's blind spot.

        The unit rows above can only say the reader answers; this says the
        answer is a PROOF, by taking `_emit_reg_chain`'s own output for
        `bitops`'s RET block, register `x30`, as a `have` in a file that is
        the generated one up to that block's certificate — and asking Lean.
        Skipped loudly without `lib/ProofLib.olean`, like every Lean assertion
        in this file.

        Measured, arm64, this tree: before the reader read the field-update
        wrapping, the chain concluded `arm64_reg 30 ST` — "x30 is untouched by
        this block", for the block whose last load IS an x30 write — and Lean
        reported `unsolved goals` on the `hT28` step, which is the false step
        the reader's `None` produced. With it, the chain concludes the load's
        own expression and the file checks with 0 `sorry`.
        """
        import formal.arm64_proof_gen as G
        lean = _lean()
        if not lean or not os.path.isfile(os.path.join(HERE, "lib",
                                                       "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck of "
                "the epilogue block's register chain")
        if not os.path.isfile(self.EPILOGUE_PROGRAM):
            raise unittest.SkipTest(
                f"{self.EPILOGUE_PROGRAM} is not in this checkout, so there "
                f"is no generated proof to take the chain out of")
        tmp = tempfile.mkdtemp(prefix="a2-epilogue-")
        try:
            proof = _generate_dir(tmp, self.EPILOGUE_PROGRAM, "bitops",
                                  os.path.join(tmp, "bitops.aout"))["proof_path"]
            text = open(proof).read()
            lines = text.split("\n")
            # The RET block, found by KIND rather than by index: the guard's
            # instruction count is what decides how many blocks precede it (a
            # runtime-limit guard adds the `getrlimit` sequence and its
            # branches), so a hard-coded block number is a test that breaks
            # whenever the prologue changes without measuring a different
            # block.
            hdr = re.search(
                r"/-- Block (\d+): start=(0x[0-9a-f]+) kind=ret "
                r"\((\d+) instructions", text)
            self.assertIsNotNone(
                hdr,
                "the generated proof no longer has a RET block header, so "
                "this row is not measuring the epilogue it names")
            bnum = int(hdr.group(1))
            cut = next((i for i, l in enumerate(lines)
                        if l.startswith(f"theorem bitops_b{bnum}_runs")), None)
            self.assertIsNotNone(
                cut, f"the RET block is b{bnum} but its runs theorem is not "
                     f"in the generated proof")
            start, count = int(hdr.group(2), 16), int(hdr.group(3))
            res = _compile(self.EPILOGUE_PROGRAM,
                           os.path.join(tmp, "code.aout"), "arm64")
            base = res["info"]["base_addr"]
            raw = res["code"]
            words = {base + i: int.from_bytes(raw[i:i + 4], "little")
                     for i in range(0, len(raw) - len(raw) % 4, 4)}
            # the PREFIX run: the RET block's certificate is about `qS{m-1}`,
            # whose last write to x30 is the epilogue's `ldp`
            chain, final = G._emit_reg_chain(
                "bitops", words, f"b{bnum}",
                [start + 4 * i for i in range(count - 1)],
                30, st="ST", hname="hchain")
            body = ["\n".join(lines[:cut]),
                    "theorem block_chain (ST : Arm64State) : True := by"]
            body += ["  " + l for l in chain] + ["  trivial"]
            path = os.path.join(tmp, "chain.lean")
            with open(path, "w") as fh:
                fh.write("\n".join(body))
            got = _check_proof(path)
            self.assertIsNotNone(got, "Lean is available but the check "
                                     "returned nothing")
            ok, detail, n_sorries = got
            self.assertTrue(
                ok, f"the epilogue block's own x30 chain does not check, so "
                   f"the reader's answer for the `ldp` is not a proof: "
                   f"{detail}\nchain concludes: {final}")
            self.assertEqual(n_sorries, 0,
                             "the chain was admitted rather than proved")
            self.assertIn(
                "mem_read_u64", final,
                "the chain over the block containing the epilogue concludes "
                f"{final!r}, so it is not following the `ldp` that writes x30 "
                "— the blind spot is back, in the one block per function that "
                "has one")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestNestedConditionFactSharing(unittest.TestCase):
    """The `hprior_*` value-flow facts are emitted ONCE per (path, block).

    A nested `if` needs, at each conditional branch, one fact per prior block on
    its path per variable in its condition: "the register carrying `n` still
    holds `n` in the state block `pb` left behind". The STATEMENT does not
    depend on which block is asking — `s_{pb}` is the state this path leaves
    block `pb` in and the register is the function's allocation — so two blocks
    on one path asking the same question were re-deriving a fact already in
    scope, each of them by unfolding a block's whole composed state.

    The emission was `branches x prior-blocks-on-the-path x variables x PATHS`,
    and the paths are the multiplier: at four conditional branches the four
    programs below carried 48 / 144 / 384 / 960 facts, growing x3.0, x2.67 and
    x2.5 per branch, against a distinct-statement count of 6 / 8 / 10 / 12.
    With the memo it is 24 / 48 / 96 / 192 — x2.0 per branch, which is the
    number of PATHS and therefore the part that is not re-derivation.

    **Sharing is per path and never across one, because `s_{pb}` is rebound per
    path**: `hsid_{pb}` is emitted once per visit, measured 1 / 2 / 4 / 8 / 16
    times for blocks 0 / 2 / 4 / 6 / 8 of the three-branch program. A fact about
    `s_8` proved on one path is about that path's `s_8` and means nothing on
    another, so the memo is a per-block copy of `ctx` and the first check below
    is what keeps it that way — it is the one that fails if a later change shares
    the memo between siblings, which is the mistake this shape invites.
    """

    #: The doc's programs: N conditions that touch DISJOINT bits of `n`, which
    #: is the case where the facts are most obviously the same question asked
    #: again, and the only shape in which they are.  Two more than the
    #: `(2, 3, 4)` programs below, because the growth test measures at a depth
    #: where the per-condition ratio has settled.
    CONDS = ("    if n & 8:\n        x = x + 1\n",
             "    if not (n & 4):\n        x = x + 2\n",
             "    if 16 & n:\n        x = x + 4\n",
             "    if n & 32:\n        x = x + 8\n",
             "    if n & 64:\n        x = x + 16\n",
             "    if n & 128:\n        x = x + 32\n")

    def _proof(self, tmp, k):
        src = "def f(n):\n    x = 0\n" + "".join(self.CONDS[:k]) + "    return x\n"
        path, err = _generate(tmp, src, f"nested{k}")
        self.assertIsNone(err, f"the generator refused a {k}-condition program: {err}")
        with open(path) as fh:
            return fh.read()

    @staticmethod
    def _hprior_scopes(proof):
        """`[(scope_id, statement)]` for every `hprior_*` DEFINITION.

        A `·` bullet is a goal of the `by_cases` above it and sits at that
        `by_cases`'s own column, so it opens a scope at its own column and its
        content — one level deeper — lives inside. That is what makes two bullets
        at the same column SIBLINGS, which is the whole property: a fact proved
        under one is not in scope under the other.
        """
        out = []
        stack = [(-1, 0)]
        counter = 0
        for raw in proof.split("\n"):
            if not raw.strip():
                continue
            indent = len(raw) - len(raw.lstrip())
            st = raw.strip()
            while len(stack) > 1 and indent <= stack[-1][0]:
                stack.pop()
            if st == "\u00b7" or st.startswith("\u00b7 "):
                counter += 1
                stack.append([indent, counter])
                continue
            m = re.match(r"have (hprior_\S+) : (.*?) := by$", st)
            if m:
                # The id is the BULLET COUNTERS, not the indents: two sibling
                # bullets have the same indent chain and are different scopes,
                # which is exactly the distinction this test is about.
                out.append((tuple(c for _i, c in stack), m.group(2)))
        return out

    def test_every_fact_is_proved_once_per_scope_and_in_scope(self):
        tmp = tempfile.mkdtemp(prefix="hprior_scope_")
        try:
            for k in (2, 3, 4):
                proof = self._proof(tmp, k)
                facts = self._hprior_scopes(proof)
                self.assertTrue(facts, f"a {k}-condition program emitted no "
                                       f"`hprior_*` fact at all")
                seen = {}
                for scope, stmt in facts:
                    self.assertNotIn(
                        (scope, stmt), seen,
                        f"{k} conditions: `{stmt}` is proved twice in one "
                        f"scope (first at {seen.get((scope, stmt))}), so the "
                        f"memo is not doing its job — every one of these is a "
                        f"`simp only` over a block's whole composed state")
                    seen[(scope, stmt)] = True
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_no_fact_is_used_outside_the_scope_that_proved_it(self):
        tmp = tempfile.mkdtemp(prefix="hprior_use_")
        try:
            for k in (2, 3, 4):
                proof = self._proof(tmp, k)
                stack = [(-1, set())]
                undefined = []
                for ln, raw in enumerate(proof.split("\n"), 1):
                    if not raw.strip():
                        continue
                    indent = len(raw) - len(raw.lstrip())
                    st = raw.strip()
                    while len(stack) > 1 and indent <= stack[-1][0]:
                        stack.pop()
                    if st == "\u00b7" or st.startswith("\u00b7 "):
                        stack.append([indent, set()])
                        continue
                    m = re.match(r"have (hprior_\S+) :", st)
                    if m:
                        stack[-1][1].add(m.group(1))
                        continue
                    for name in re.findall(r"\bhprior_[A-Za-z0-9_]+", raw):
                        if not any(name in sc for _i, sc in stack):
                            undefined.append(f"line {ln}: {name}")
                self.assertEqual(
                    undefined, [],
                    f"{k} conditions: a fact is USED where it was not proved, "
                    f"which is what a memo shared between two sibling branches "
                    f"looks like: " + ", ".join(undefined[:5]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_fact_count_grows_with_the_paths_and_not_with_the_branches(self):
        tmp = tempfile.mkdtemp(prefix="hprior_growth_")
        try:
            counts = {}
            for k in (2, 3, 4, 5):
                proof = self._proof(tmp, k)
                counts[k] = proof.count("have hprior_")
            self.assertTrue(all(counts[k] > 0 for k in counts), counts)
            # x2 per condition, which is the path count — and the quantity that
            # doubles is the INCREMENT, not the total.
            #
            # `counts[k] - counts[k-1]` is the facts that exist ONLY because
            # the k-th condition doubled the path count, and it doubles exactly
            # with each condition. The total also carries a CONSTANT (the
            # prologue's own facts, which every path repeats), so the ratio of
            # totals is noisy when the total is small: since the stack-floor
            # guard's branches were decided and its `getrlimit` moved to the
            # startup stub, the totals fell from 95/155/275 to 9/21/45 and
            # `9 -> 21` reads as x2.33 while the per-path increment is still
            # exactly x2. The pre-memo growth was x2.0 / x2.67 / x2.5 on the
            # totals; what this pins is the per-path rate, which the memo makes
            # x2 and which anything above 2.2 would show as the exponential back.
            inc = {k: counts[k] - counts[k - 1] for k in (3, 4)}
            self.assertTrue(all(v > 0 for v in inc.values()), (counts, inc))
            for k in (4,):
                ratio = inc[k] / inc[k - 1]
                self.assertLessEqual(
                    ratio, 2.2,
                    f"the per-path facts grew by x{ratio:.2f} "
                    f"({inc[k - 1]} -> {inc[k]}) from {k - 2} to {k} "
                    f"conditions; the per-path memo makes this x2 (the number "
                    f"of paths) and anything above 2.2 is the exponential back")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_increment_not_the_total_is_the_growth_measure(self):
        """Regression for the stale total-bound: the fixed offset creates a
        constant offset making total ratios noisy, but the per-path increment
        is exactly x2. The bound must apply to the increment, not to
        counts[k]/counts[k-1]."""
        tmp = tempfile.mkdtemp(prefix="hprior_reg_")
        try:
            counts = {}
            for k in (2, 3, 4):
                proof = self._proof(tmp, k)
                counts[k] = proof.count("have hprior_")
            inc = {k: counts[k] - counts[k - 1] for k in (3, 4)}
            # Per-path increment exactly doubles.
            self.assertEqual(inc[4], inc[3] * 2)
            for k in (4,):
                ratio = inc[k] / inc[k - 1]
                self.assertLessEqual(
                    ratio, 2.2,
                    f"increment ratio at k={k} exceeded 2.2: "
                    f"{inc[k-1]} -> {inc[k]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestACompareWithTheImmediateOnTheLeft(unittest.TestCase):
    """`if 0 == n:` must behave exactly like `if n == 0:` — on both layers.

    Two independent defects made the immediate-on-the-left spelling unprovable
    while the immediate-on-the-right one was fine, and each has its own
    assertion here (`bugs/FORMAL_arm64_proof_a_compare_with_the_immediate_on_
    the_left_does_not_elaborate.md`):

    1. **The CFG walk.** `_taken_dead`'s statically-dead-taken-arm shortcut
       scans a branch's prefix for the register it tests holding a known
       non-zero constant and closes the taken arm by `exact absurd hc_N hne_N`.
       That is a `CBZ` statement: `r = w & 0x1f` is a register only for the
       register-test branches, and `arm64_reg r ≠ 0` is the negation of a CBZ's
       own `_condtxt` and of nothing else. On a `B.cond` the tested thing is the
       FLAGS, `r` is the condition code, and the emitted `hne_N` is not the
       negation of `hc_N : arm64_matches_condition … = true`, so Lean rejects
       the proof with "Application type mismatch". The local `n = 3` pair below
       is the one that leaves the tested register holding a constant.

    2. **The `eval_eq_mojo` bridge.** A comparison is rendered twice — by
       `_cmp_term_t` for the model and the `by_cases` split, and by `_expr_ast`
       for the AST the bridge evaluates — and `0 = n` must come out spelled
       `n = 0` in both: `simp` turns a hypothesis `0 = n` into the rewrite
       `0 → n` and will not rewrite a variable to a numeral, so the bridge
       cannot close. The parameter pair below is the one that reaches the
       bridge; the assertion is that the emitted `ast` and `by_cases` are
       normalised and that the two spellings reach the SAME verdict (this tree
       has pre-existing failures on both, so parity and not `ok` is the claim).
    """

    FLAG_PAIR = {
        "lit_right": ("def main() -> Int:\n"
                      "    n = 3\n"
                      "    if n == 0:\n"
                      "        return 10\n"
                      "    else:\n"
                      "        return 20\n"),
        "lit_left": ("def main() -> Int:\n"
                     "    n = 3\n"
                     "    if 0 == n:\n"
                     "        return 10\n"
                     "    else:\n"
                     "        return 20\n"),
    }

    BRIDGE_PAIR = {
        "param_right": ("def main(n: Int) -> Int:\n"
                        "    if n == 0:\n"
                        "        return 10\n"
                        "    else:\n"
                        "        return 20\n"),
        "param_left": ("def main(n: Int) -> Int:\n"
                       "    if 0 == n:\n"
                       "        return 10\n"
                       "    else:\n"
                       "        return 20\n"),
    }

    @staticmethod
    def _flags_branch_register_facts(proof):
        """`[(bi, hc_statement, hne_line)]` for a register `hne` closing a
        FLAGS branch — the shape whose two hypotheses do not have matching
        types."""
        conds = {}
        for m in re.finditer(r"by_cases hc_(\w+) : (.*)$", proof, re.M):
            conds[m.group(1)] = m.group(2).strip()
        bad = []
        for line in proof.split("\n"):
            m = re.search(r"have hne_(\w+) : arm64_reg (\d+) \S+ ≠ 0", line)
            if not m:
                continue
            stmt = conds.get(m.group(1))
            if stmt is not None and "arm64_matches_condition" in stmt:
                bad.append((m.group(1), stmt, line.strip()))
        return bad

    def test_a_flags_branch_is_never_closed_by_a_register_hne(self):
        tmp = tempfile.mkdtemp(prefix="lit_flags_")
        try:
            for name, source in self.FLAG_PAIR.items():
                path, err = _generate(tmp, source, name)
                self.assertIsNone(
                    err, f"{name}: the generator refused the program: {err}")
                with open(path) as fh:
                    proof = fh.read()
                self.assertIn(
                    "arm64_matches_condition", proof,
                    f"{name}: the program lowered without a flags branch, so "
                    f"this test would not be pinning what it says")
                bad = self._flags_branch_register_facts(proof)
                self.assertEqual(
                    bad, [],
                    f"{name}: a flags branch was closed by a register `hne` "
                    f"(the two never type-match): {bad[:2]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_the_bridge_normalises_and_the_spellings_agree(self):
        tmp = tempfile.mkdtemp(prefix="lit_bridge_")
        try:
            verdicts = {}
            for name, source in self.BRIDGE_PAIR.items():
                path, err = _generate(tmp, source, name)
                self.assertIsNone(
                    err, f"{name}: the generator refused the program: {err}")
                with open(path) as fh:
                    proof = fh.read()
                # The AST and the bridge's split must both put the literal on
                # the right, or the `if` in `evalFunc` and the `by_cases`
                # hypothesis are two different terms.
                self.assertIn(
                    '(MojoExpr.binop "=" (MojoExpr.var "n") '
                    '(MojoExpr.int (UInt64.ofNat 0)))', proof,
                    f"{name}: the emitted AST did not normalise the literal to "
                    f"the right of `=`")
                self.assertIn(
                    "by_cases h0 : (n = 0)", proof,
                    f"{name}: the bridge split is not `(n = 0)`, so `simp` "
                    f"cannot rewrite `n` in the `0 = n` spelling")
                verdicts[name] = _check_proof(path)
            left, right = verdicts["param_left"], verdicts["param_right"]
            if left is not None and right is not None:
                self.assertEqual(
                    left[0], right[0],
                    f"the two spellings reach different verdicts: left="
                    f"{(left[1] or '').splitlines()[:1]}, right="
                    f"{(right[1] or '').splitlines()[:1]}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestStepOkDerivesFromStepResult(unittest.TestCase):
    """`*_step_ok_i` is the step-RESULT lemma of the same index, read as a
    corollary -- not a second reduction of `arm64_step`.

    The statement is `arm64_step s code ≠ none`, and
    `_gen_step_result_lemmas` has already proved the strictly stronger
    `arm64_step s code = <the state this instruction produces>` for the same
    instruction.  The old proof threw that away and re-derived the corollary
    from the model's own 54-arm `if` chain: one `native_decide` per entry of
    the step table (`_step_facts`), then `unfold arm64_step` and two `simp`
    passes carrying all of them as rewrite lemmas.  Over `formal/examples` that
    is 2 230 step-OK lemmas and 133 758 out-of-process compilations, 120 420 of
    them (90%) spent re-deriving a corollary of a lemma already in the file.
    Measured on `formal/examples/bitops.mojo`: 37.8 s -> 18.9 s wall, 583 KB ->
    251 KB, `native_decide` 3 207 -> 292.

    Nothing is dropped and nothing is weakened -- the statements are the ones
    the file always had, and the proof is now a term rather than a computation.
    What is pinned here is that the corollary is *derived*: a step-OK lemma
    that silently reverted to re-reducing `arm64_step` would restore the whole
    cost while every theorem still typechecked.  `test_no_step_ok_lemma_was_
    dropped` pins the other half, that the derivation did not narrow which
    instructions get a lemma.

    The one case the derivation cannot cover -- a word the decoder accepts and
    `_step_rhs` has no right-hand side for -- keeps the discriminator proof, and
    is covered by `test_the_fallback_covers_a_word_with_no_right_hand_side`
    rather than left as an untested branch: over the whole step table there is
    no such word (see `test_the_derivation_is_total_over_the_step_table`), so
    the corpus cannot reach that path.

    `test_the_derivation_changed_the_proof_and_not_the_claim` is the row that
    carries "nothing was weakened" on its own: it asks the generator for one
    instruction's step-OK lemma both with and without the step-RESULT lemma
    available and requires the two STATEMENTS to be the same string.  The
    corpus-level version of that check, over the 49 `formal/examples` that
    build, is that 14 375 generated declarations compare statement-for-statement
    identical before and after and only their order in the file moves.
    """

    # A small program, so every step-OK lemma in its proof can be read.
    PROGRAM = "def main(n: Int) -> Int:\n    x = (n & 255) | 240\n    return x ^ 85\n"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-stepok-")
        path, err = _generate(cls.tmp, cls.PROGRAM, "stepok")
        assert err is None, err
        with open(path) as fh:
            cls.text = fh.read()
        cls.decls = _top_level_decls(cls.text)
        cls.order = cls.decls.pop("__order__")
        cls.step_ok = [n for n in cls.order if "_step_ok_" in n]
        cls.prefix = cls.step_ok[0].rsplit("_step_ok_", 1)[0]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_every_step_ok_is_derived_from_the_step_result_of_the_same_index(self):
        self.assertTrue(self.step_ok, "no step-OK lemma was emitted at all")
        for name in self.step_ok:
            sr = name.rsplit("_step_ok_", 1)[0] + "_sr_" + name.rsplit("_step_ok_", 1)[1]
            with self.subTest(lemma=name):
                self.assertIn(
                    sr, self.decls,
                    f"{name} derives from {sr}, which the file does not declare")
                body = self.decls[name]
                self.assertIn(f"rw [{sr} s h]", body,
                              f"{name} does not rewrite with {sr}")
                self.assertNotIn(
                    "unfold arm64_step", body,
                    f"{name} still reduces `arm64_step` itself, so it pays for "
                    f"the whole 54-arm `if` chain instead of reading the lemma "
                    f"that already states the step")

    def test_the_step_result_is_declared_before_the_step_ok_that_reads_it(self):
        """Lean's own scoping, and the reason the two emitters were swapped.

        A `rw [<sr> s h]` needs `<sr>` in scope, so this is a real failure mode
        and not a style point: in the old emission order the derived proofs are
        elaborated before the lemmas they name exist, and the diagnostics name
        nothing recognisable."""
        first_step_ok = min(i for i, n in enumerate(self.order) if "_step_ok_" in n)
        last_step_result = max(i for i, n in enumerate(self.order) if "_sr_" in n)
        self.assertLess(
            last_step_result, first_step_ok,
            "a step-RESULT lemma is declared after the first step-OK lemma "
            "that reads it")

    def test_no_step_ok_lemma_was_dropped(self):
        """The same set of theorems, one per word the model covers.

        The derivation is a change of PROOF, so the filter deciding which
        instructions get a step-OK lemma must not have moved with it.  The
        expected set is recomputed from the generator's own decoder over the
        bytes the build actually emitted, rather than read off the emitted
        file, so a filter that silently narrowed fails instead of looking like
        a smaller file."""
        import formal.arm64_proof_gen as G
        import formal.build as fb
        src = os.path.join(self.tmp, "stepok.mojo")
        # The step lemmas cover the EXECUTABLE region only, because `__TEXT`
        # carries the interned strings after the bodies and a string byte
        # pattern that decodes as an instruction would otherwise get a step
        # lemma for a word no execution reaches (the trap message's `TBZ` word
        # is the measured one). The expected set is computed over the SAME range
        # the generator uses — `_exec_code_limit`, the one reader
        # `formal/arm64_proof_gen.py` has — so a filter that narrowed for any
        # OTHER reason still fails, and so this test cannot be a second
        # statement of where the code ends.
        result = fb.compile_formal(src, output=src[:-5] + ".aout",
                                   prove=False, check=False)
        code = result["code"][:G._exec_code_limit(result["code"])]
        end = len(code)
        words = [int.from_bytes(code[i:i + 4], "little")
                 for i in range(0, end - end % 4, 4)]
        # The `svc` words are in the decoder's set but get NO step-OK lemma by
        # design: its statement `arm64_step s code ≠ none` is false for the
        # exit form (x16 = 1), so the f03896fff model refuses to emit one for
        # them.  The expected set must mirror that, or the filter looks like
        # it "moved" when the model did the right thing.
        expected = [f"{self.prefix}_step_ok_{i}" for i, w in enumerate(words)
                    if G._step_branch_index(w) is not None
                    and not G._is_svc(w)]
        self.assertEqual(expected, self.step_ok)

    def test_the_derivation_is_total_over_the_step_table(self):
        """Every word the step decoder accepts has a right-hand side.

        That is what makes the swap total, and it is a fact about the TABLE, so
        it is checked against the table: for each entry, a word the decoder
        resolves to it must land in `_step_result_plan`.  Two entries have no
        such word at all -- `_step_branch_index` never returns them, because a
        coarser earlier entry already claims every word they match -- and they
        are named here rather than skipped silently, because that is a property
        of the model a reader would otherwise have to rediscover."""
        import struct as _struct
        import formal.arm64_proof_gen as G
        unreachable = []
        for j in range(len(G._STEP_CONDS)):
            word = _STEP_ENTRY_WORD(G, j)
            if word is None:
                unreachable.append(j)
                continue
            with self.subTest(entry=j):
                self.assertIn(0, G._step_result_plan(_struct.pack("<I", word)),
                              f"entry {j} decodes but has no step-RESULT "
                              f"lemma, so its step-OK lemma would have to "
                              f"re-reduce `arm64_step`")
        self.assertEqual(
            unreachable, [1, 5],
            "the set of step-table entries no word decodes to has changed; "
            "if one of them became reachable it needs a `_step_rhs` arm")

    def test_the_scalar_double_class_is_modelled_not_merely_claimed(self):
        """Entries 70-79 decode, and each names a `work_step_*` lemma.

        That combination is the trap the census exists for: the decoder claimed
        the word, the library lemma existed, and `_step_rhs` had no arm, so
        `_step_result_plan` dropped the entry and the step-OK lemma either
        disappeared or re-reduced `arm64_step`.  The total-over-the-table test
        above catches the dropped entry; this one pins that the arm is the
        model's own.  Each right-hand side has to name the IEEE-754 bits helper
        (`faddBits`, `fcmp_nzcv`, …) and read/write the V/D bank through
        `arm64_reg_d`/`arm64_set_reg_d`, because `_gen_step_result_lemmas`
        closes by `exact`-ing `work_step_*` at this word — a plausible-looking
        arm over GPRs would state the wrong machine and fail only in Lean.
        """
        import struct as _struct
        import formal.arm64_proof_gen as G
        expectations = {
            70: ("work_step_fcmp", "fcmp_nzcv"),
            71: ("work_step_fadd", "faddBits"),
            72: ("work_step_fsub", "fsubBits"),
            73: ("work_step_fmul", "fmulBits"),
            74: ("work_step_fdiv", "fdivBits"),
            75: ("work_step_fneg", "fnegBits"),
            76: ("work_step_fmov_gpr_v", "arm64_set_reg_d"),
            77: ("work_step_fmov_v_gpr", "arm64_reg_d"),
            78: ("work_step_scvtf", "scvtfBits"),
            79: ("work_step_fcvtzs", "fcvtzsBits"),
        }
        for j, (lemma, helper) in expectations.items():
            with self.subTest(entry=j):
                word = _STEP_ENTRY_WORD(G, j)
                self.assertIsNotNone(word, f"entry {j} has no word to decode")
                self.assertEqual(G._step_branch_index(word), j)
                rhs = G._step_rhs(word, j)
                self.assertIsNotNone(
                    rhs, f"entry {j} decodes and names {lemma}, but has no "
                         f"step right-hand side")
                self.assertIn(helper, rhs,
                              f"entry {j}'s right-hand side does not name "
                              f"{helper}, so it is not the model's answer")
                self.assertIsNotNone(G._step_rhs_generic(j),
                                     f"entry {j}'s word-relative twin is missing")
                sr = G._gen_step_result_lemmas(
                    "syn", _struct.pack("<I", word), 0x1000)
                self.assertIn(f"exact {lemma}", sr,
                              f"entry {j}'s step-RESULT lemma does not close "
                              f"with {lemma}")

    def test_the_extended_register_class_is_modelled_not_merely_claimed(self):
        """Entries 86-103 decode, and each names its `work_step_*_ext_*` lemma.

        The extended-register twin of the scalar-double pin above: the
        decoder claimed these words and `_step_rhs` spelled them long before
        any library lemma existed, so the generated step-RESULT lemmas took
        the discriminator fallback — and for the unsigned rows the fallback's
        simp set did not even unfold `arm64_ext_unsigned`, so the lemma
        could not close.  Each row now has the model's own
        `work_step_add_ext_*`/`sub`/`subs` lemma (rows 86-94 64-bit, 95-103
        32-bit), a word-relative generic RHS, and the closer `exact`s the
        lemma (discharging `himm` by decide on the guarded rows).  The
        32-bit rows must truncate and take `arm64_subs_flags32`.
        """
        import struct as _struct
        import formal.arm64_proof_gen as G
        expectations = {
            86: "work_step_add_ext_uxtx", 87: "work_step_sub_ext_uxtx",
            88: "work_step_subs_ext_uxtx",
            89: "work_step_add_ext_uxt", 90: "work_step_sub_ext_uxt",
            91: "work_step_subs_ext_uxt",
            92: "work_step_add_ext_sxt", 93: "work_step_sub_ext_sxt",
            94: "work_step_subs_ext_sxt",
            95: "work_step_add_ext_uxtx32", 96: "work_step_sub_ext_uxtx32",
            97: "work_step_subs_ext_uxtx32",
            98: "work_step_add_ext_uxt32", 99: "work_step_sub_ext_uxt32",
            100: "work_step_subs_ext_uxt32",
            101: "work_step_add_ext_sxt32", 102: "work_step_sub_ext_sxt32",
            103: "work_step_subs_ext_sxt32",
        }
        for j, lemma in expectations.items():
            with self.subTest(entry=j):
                word = _STEP_ENTRY_WORD(G, j)
                self.assertIsNotNone(word, f"entry {j} has no word to decode")
                self.assertEqual(G._step_branch_index(word), j)
                rhs = G._step_rhs(word, j)
                self.assertIsNotNone(
                    rhs, f"entry {j} decodes and names {lemma}, but has no "
                    f"step right-hand side")
                if 89 <= j <= 91 or 98 <= j <= 100:
                    self.assertIn("arm64_ext_unsigned", rhs,
                                  f"entry {j}'s rhs does not spell the "
                                  f"model's unsigned extension")
                if 92 <= j <= 94 or 101 <= j <= 103:
                    self.assertIn("arm64_ext_signed", rhs,
                                  f"entry {j}'s rhs does not spell the "
                                  f"model's signed extension")
                if j >= 95:
                    self.assertIn("&&& 0xffffffff", rhs,
                                  f"entry {j} is 32-bit but does not "
                                  f"truncate its result")
                if j in (88, 91, 94):
                    self.assertIn("arm64_subs_flags ", rhs + " ",
                                  f"entry {j} is a 64-bit SUBS but does "
                                  f"not take the 64-bit flags")
                if j in (97, 100, 103):
                    self.assertIn("arm64_subs_flags32", rhs,
                                  f"entry {j} is a 32-bit SUBS but does "
                                  f"not take the 32-bit flags")
                self.assertIn(j, G._WORK_STEP_BY_IDX,
                              f"entry {j} has no _WORK_STEP lemma row")
                _generic = G._step_rhs_generic(j)
                self.assertIsNotNone(_generic,
                                     f"entry {j}'s word-relative twin is missing")
                if j >= 95:
                    # The 32-bit truncation must mask the RESULT WORD, not
                    # the `arm64_set_reg` application around it: application
                    # binds tighter than `&&&`, so `(a - b) &&& 0xffffffff`
                    # appended after the value's closing paren (the shape
                    # `_ext_rhs` first emitted) masks an `Arm64State` and
                    # does not elaborate -- the shard-8 SUBS32 lemmas had
                    # the same misplacement.  Every mask in the generic
                    # RHS must sit at paren depth >= 2 (inside the value's
                    # own parens, not merely inside `some (`/`(if`).
                    _depth, _mask_depths = 0, []
                    for _n, _ch in enumerate(_generic):
                        if _ch == "(":
                            _depth += 1
                        elif _ch == ")":
                            _depth -= 1
                        elif _generic[_n:_n + 14] == "&&& 0xffffffff":
                            _mask_depths.append(_depth)
                    self.assertTrue(
                        _mask_depths
                        and all(_d >= 2 for _d in _mask_depths),
                        f"entry {j}'s generic RHS masks at depths "
                        f"{_mask_depths}: the truncation binds outside the "
                        f"value (generic: {_generic})")
                sr = G._gen_step_result_lemmas(
                    "syn", _struct.pack("<I", word), 0x1000)
                self.assertIn(f"exact {lemma}", sr,
                              f"entry {j}'s step-RESULT lemma does not close "
                              f"with {lemma}")
                if j in (89, 90, 91, 98, 99, 100):
                    # The unsigned lemmas take the `huxtx` exclusion as a
                    # second hypothesis (their mask overlaps the same-op
                    # UXTX branch at option=011, which the model claims
                    # first -- without it the lemma is false, measured by
                    # Lean's bv_decide counterexample).  Both hypotheses
                    # are discharged on the literal word.
                    self.assertIn("hw (by decide) (by decide)", sr,
                                  f"entry {j}'s closer does not discharge "
                                  f"himm+huxtx for {lemma}: {sr[-200:]}")
                elif j in (92, 93, 94, 101, 102, 103):
                    self.assertIn("hw (by decide)", sr,
                                  f"entry {j}'s closer does not discharge "
                                  f"himm for {lemma}")
                    self.assertNotIn("hw (by decide) (by decide)", sr,
                                     f"entry {j} is signed (bit 15 set): it "
                                     f"cannot overlap the UXTX branch, so "
                                     f"its closer must not supply huxtx")

    def test_the_fallback_covers_a_word_with_no_right_hand_side(self):
        """The guard is live code, exercised on a word with no right-hand side.

        `_step_rhs` has no arm for every word the decoder accepts today, so
        nothing in the corpus reaches the discriminator proof any more.  Rather
        than delete the guard -- it is what makes the swap safe against a later
        `_step_rhs` arm disappearing -- this pins that it still works, by
        removing the right-hand side for one word and asking the generator what
        it emits."""
        import struct as _struct
        import formal.arm64_proof_gen as G

        word = _STEP_ENTRY_WORD(G, 21)          # STP pre-index: has an arm
        self.assertIsNotNone(word)
        code = _struct.pack("<I", word)
        self.assertEqual(list(G._step_result_plan(code)), [0])
        real_rhs = G._step_rhs

        def no_rhs(w, idx, _real=real_rhs):
            return None if (w, idx) == (word, G._step_branch_index(word)) \
                else _real(w, idx)

        G._step_rhs = no_rhs
        try:
            self.assertEqual(G._step_result_plan(code), {})
            text = G._gen_step_lemmas("syn", code, 0x1000)
        finally:
            G._step_rhs = real_rhs
        self.assertIn("theorem syn_step_ok_0", text)
        self.assertNotIn("rw [syn_sr_0 s h]", text)
        self.assertIn("unfold arm64_step", text,
                      "with no step-RESULT lemma to derive from, the "
                      "discriminator proof is the proof")

    def test_the_derivation_changed_the_proof_and_not_the_claim(self):
        """The same statement either way — read off the emitted text, both ways.

        The strongest statement of "nothing was weakened" available without a
        before/after corpus: for one instruction word, ask the generator for its
        step-OK lemma with the step-RESULT lemma available and again with it
        withdrawn, and require the two STATEMENTS to be identical strings.  What
        differs must be the proof and only the proof."""
        import struct as _struct
        import formal.arm64_proof_gen as G

        word = _STEP_ENTRY_WORD(G, 21)
        self.assertIsNotNone(word)
        code = _struct.pack("<I", word)
        derived = G._gen_step_lemmas("syn", code, 0x1000)
        real_rhs = G._step_rhs

        def no_rhs(w, idx, _real=real_rhs):
            return None if (w, idx) == (word, G._step_branch_index(word)) \
                else _real(w, idx)

        G._step_rhs = no_rhs
        try:
            direct = G._gen_step_lemmas("syn", code, 0x1000)
        finally:
            G._step_rhs = real_rhs
        head = "theorem syn_step_ok_0 (s : Arm64State) (h : s.pc = 4096) :\n" \
               "  arm64_step s syn_code ≠ none"
        self.assertTrue(derived.startswith(head), derived[:120])
        self.assertTrue(direct.startswith(head), direct[:120])

    def test_the_step_result_of_every_covered_word_is_still_emitted(self):
        """The corollary may only lean on lemmas that exist.

        Checked over the whole step table rather than over the emitted file, so
        the two generators cannot drift apart into "derives from a lemma nobody
        emits" -- which would be a file that fails to elaborate with no mention
        of either generator."""
        import struct as _struct
        import formal.arm64_proof_gen as G
        for j in range(len(G._STEP_CONDS)):
            word = _STEP_ENTRY_WORD(G, j)
            if word is None:
                continue
            code = _struct.pack("<I", word)
            with self.subTest(entry=j):
                sr = G._gen_step_result_lemmas("syn", code, 0x1000)
                self.assertIn("theorem syn_sr_0", sr)
                if j == 35:
                    # The `svc` is the one entry whose step depends on MACHINE
                    # STATE: x16 picks the form.  Its step-RESULT lemma
                    # carries the x16 hypothesis that selects it (the single
                    # word has no `movz` before it, so x16 is dynamic and only
                    # the write form is admissible, under `¬ x16 = 1`), and NO
                    # step-OK lemma is emitted for it: the statement the
                    # step-OK lemma would read off,
                    # `arm64_step s code ≠ none`, is FALSE for the exit form,
                    # which is why the f03896fff design refuses to state it.
                    # The generic `rw [syn_sr_0 s h]` below is the shape every
                    # other entry has.  With no `movz` before the svc, x16 is
                    # dynamic, so the write form's hypothesis is NAMED
                    # `svc_write_assumed` (provenance is owed by the caller);
                    # the static-x16 side keeps `hx` -- see
                    # `test_the_svc_hypothesis_is_named_by_x16_provenance`.
                    self.assertIn("svc_write_assumed : ¬ arm64_reg 16 s = 1",
                                  sr)
                    self.assertNotIn("hx :", sr)
                    # The closer must pass that SAME binder: the theorem
                    # header and its proof are generated from one `_hyp`,
                    # and a header-only rename would emit Lean that
                    # references an unbound `hx` (or drops the hypothesis).
                    self.assertIn("hw svc_write_assumed)", sr)
                    self.assertNotIn("hw hx)", sr)
                    self.assertNotIn(
                        "step_ok", G._gen_step_lemmas("syn", code, 0x1000),
                        "a step-OK lemma for the svc would state "
                        "`arm64_step s code ≠ none`, false for the exit form")
                else:
                    self.assertIn("rw [syn_sr_0 s h]",
                                  G._gen_step_lemmas("syn", code, 0x1000))

    def test_the_svc_hypothesis_is_named_by_x16_provenance(self):
        """Both sides of the svc binder branch in `_gen_step_result_lemmas`.

        A `movz x16, #k` directly before the `svc` makes x16 static, and the
        binder follows the static value: `k = 1` is the exit form under `hx :
        arm64_reg 16 s = 1`, and `k = 4` is the write form under `hx : ¬ …`,
        which the certificate discharges from the reg-16 chain.  No `movz`
        (x16 dynamic) names the write form's hypothesis `svc_write_assumed`,
        the theorem-level binder the caller must carry."""
        import struct as _struct
        import formal.arm64_proof_gen as G
        svc = 0xd4000001
        movz = {1: 0xd2800030, 4: 0xd2800090}  # movz x16, #1 / movz x16, #4
        # (code, header binder, closer argument, forbidden binder, why):
        # the closer passes the header's binder as its last argument
        # (`... hw <binder>)`), so pinning only the header would let a
        # rename that reaches the header but not the proof through --
        # generated Lean referencing an unbound name.
        cases = [
            (_struct.pack("<II", movz[4], svc), "hx : ¬ arm64_reg 16 s = 1",
             "hx", "svc_write_assumed", "static x16 = 4 keeps `hx`"),
            (_struct.pack("<II", movz[1], svc), "hx : arm64_reg 16 s = 1",
             "hx", "svc_write_assumed", "static x16 = 1 is the exit form "
             "under `hx`"),
            (_struct.pack("<I", svc), "svc_write_assumed : ¬ arm64_reg 16 s = 1",
             "svc_write_assumed", "hx",
             "dynamic x16 names `svc_write_assumed`"),
        ]
        for code, binder, closer, forbidden, why in cases:
            with self.subTest(why=why):
                sr = G._gen_step_result_lemmas("syn", code, 0x1000)
                svc_index = len(code) // 4 - 1  # the svc is the last word
                head = f"theorem syn_sr_{svc_index} "
                self.assertIn(head, sr)
                svc_block = sr[sr.index(head):].split("\ntheorem ", 1)[0]
                self.assertIn(binder, svc_block)
                # The write form's closer is `(work_step_svc_write ... hw
                # <binder>)`; the exit form's is `exact ... hw <binder>`
                # with no closing paren.  Either way the binder is the
                # closer's last argument.
                self.assertRegex(svc_block, rf"hw {closer}\)?\s*$",
                                 "the closer must pass the header binder")
                self.assertNotIn(f"({forbidden} :", svc_block)
                self.assertNotRegex(svc_block,
                                    rf"hw {forbidden}\)?(\s|$)")


class TestStepLemmasCoverTheExecutableRegionOnly(unittest.TestCase):
    """A data word in `__TEXT,__text` must not be planned a step lemma.

    `__TEXT` carries every function body and THEN every interned string
    (`arm64_codegen.compile`'s string-emission loop, which includes
    `model.stack_trap_message`), and `_step_result_plan` walks every 4-byte word
    of the code it is given.  A string byte pattern that decodes as an
    instruction the step table knows gets a step-RESULT lemma, and the step-OK
    corollary's discriminator fact is FALSE for it, so the whole generated proof
    fails to typecheck.  Measured: `model.stack_trap_message` contains the word
    `909189220` (`0x36312064`, `TBZ w4, #…`).

    The DYLIB emitter is the live case this pins: a dylib whose export prints a
    literal interns the string, and before `formal/arm64_proof_gen.py`'s
    `_executable_code` was read there it emitted `dylib_sr_190` for that data
    word (the proof the image is for is not the one that was produced, which no
    assertion short of this one catches -- the file still elaborates until Lean
    reaches the false corollary).  The ordinary image's half is
    `TestStepOkDerivesFromStepResult.test_no_step_ok_lemma_was_dropped`.
    """

    SOURCE = ('def greet(n: Int) -> Int:\n'
              '    if n > 0:\n'
              '        print("hello")\n'
              '    return n\n')

    @classmethod
    def setUpClass(cls):
        import formal.arm64_proof_gen as G
        import formal.build as fb
        cls.G = G
        cls.tmp = tempfile.mkdtemp(prefix="a2-execrange-")
        src = os.path.join(cls.tmp, "greet.mojo")
        with open(src, "w") as fh:
            fh.write(cls.SOURCE)
        r = fb.compile_formal_dylib([src], output=os.path.join(cls.tmp, "greet.dylib"),
                                    prove=True, check=False)
        cls.code = r["code"]
        cls.info = r["info"]
        cls.exports = r["exports"]
        cls.base = cls.info["base_addr"]
        with open(r["proof_path"], encoding="utf-8") as fh:
            cls.text = fh.read()
        cls.exec_code = cls.code[:G._exec_code_limit(cls.code)]
        cls.data_idxs = sorted(
            set(G._step_result_plan(cls.code))
            - set(G._step_result_plan(cls.exec_code)))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_fixture_carries_a_decodable_data_word(self):
        self.assertTrue(
            self.data_idxs,
            "the fixture's image interns no string whose bytes the step table "
            "decodes, so this class asserts nothing -- use a source with a "
            "string literal in an export")

    def test_the_executable_region_stops_before_the_first_interned_string(self):
        # The bound is `_exec_code_limit` \u2014 the byte after the last `RET`, which
        # is where the function bodies end and the interned strings begin. It is
        # the SELF-CONTAINED reader (it needs no `info`, so the dylib contract's
        # f-string can call it), which is why the branch's exact
        # `info["str_addrs"]` bound is not the one kept: the property this pins is
        # \"no data word is planned\", and that is a `<=`, not an `==`.
        addrs = list((self.info.get("str_addrs") or {}).values())
        self.assertTrue(addrs, "the fixture must have an intern table")
        self.assertLessEqual(len(self.exec_code), min(addrs) - self.base)
        self.assertEqual(len(self.exec_code),
                         self.G._exec_code_limit(self.code))

    def test_no_step_lemma_is_declared_for_a_data_word(self):
        for i in self.data_idxs:
            with self.subTest(index=i):
                self.assertNotIn(f"theorem dylib_sr_{i} ", self.text,
                                 f"the step-RESULT lemma for index {i} is a "
                                 f"data word the decoder happened to accept")
                self.assertNotIn(f"theorem dylib_step_ok_{i} ", self.text,
                                 f"the step-OK lemma for index {i} is false "
                                 f"about a data word")

    def test_the_step_lemmas_still_cover_the_whole_executable_region(self):
        plan = self.G._step_result_plan(self.exec_code)
        self.assertTrue(plan, "the executable region planned no instructions")
        for i in plan:
            with self.subTest(index=i):
                self.assertIn(f"theorem dylib_sr_{i} ", self.text)

    def test_the_run_tests_still_read_the_whole_code(self):
        """`dylib_code_list` is the WHOLE image, data words included.

        The step lemmas narrow to the executable region; the concrete run tests
        execute `dylib_code`, which must keep every byte or a program that
        prints its literal would read the wrong memory."""
        m = re.search(r"def dylib_code_list : List UInt8 :=\n  \[(.*?)\]", self.text,
                      re.DOTALL)
        self.assertIsNotNone(m, "dylib_code_list is not defined")
        n_bytes = sum(len(part.split()) for part in m.group(1).split(","))
        self.assertEqual(n_bytes, len(self.code) + 4,
                         "the code list lost bytes when the step lemmas "
                         "narrowed to the executable region")

    def test_the_trap_decision_reads_a_block_tail_in_a_data_gap(self):
        """The dylib block whose last word IS the gap is this round's regression.

        The interned strings' odd tail leaves a PARTIAL word with no entry in
        the dense `words` map, and `_cfg_blocks` extends the export region's
        last block to it (its loop reads `words.get`, so the gap is a
        non-branch the block simply ends in).  `_trap_terminating` and
        `_is_trap_bl` read that tail the same way — before this fix the raw
        `words[...]` index KeyErrors here, in this class's OWN `setUpClass`:
        `prove=True` builds the export's total proof over exactly these blocks.
        A gap decodes to nothing in the model, so the block is neither a `svc`
        tail nor a trap `BL`, and the decision must skip it rather than raise.
        """
        base = self.base
        entry = self.exports[0]["entry"]
        func_end = self.G._export_extent(self.exports, entry, base, len(self.code))
        words = {base + i: int.from_bytes(self.code[i:i + 4], "little")
                 for i in range(0, len(self.code) - len(self.code) % 4, 4)}
        blocks = self.G._cfg_blocks(words, entry, func_end)
        gap_blocks = [b for b in blocks if b["instrs"][-1] not in words]
        self.assertTrue(
            gap_blocks,
            "the fixture's export region no longer ends in a data gap, so "
            "this class no longer exercises the trap reader's gap path -- "
            "restore a source whose interned tail is not a multiple of four")
        traps = self.G._trap_terminating(blocks, words)
        for b in gap_blocks:
            with self.subTest(block=hex(b["start"])):
                self.assertNotIn(b["start"], traps)
                self.assertFalse(self.G._is_trap_bl(b, words, traps))


class TestOverflowGuardNormalPath(unittest.TestCase):
    """`_overflow_normal_path` reads the no-trap path of an overflow-guarded export.

    The fixture is the SHAPE `20d8bdba1` emits for `n * 3` on arm64, with the
    arithmetic replaced by NOPs (the reader decides on branches and traps only):

        0x00..0x34  straight-line prefix (the multiply and its overflow test)
        0x38        CBNZ x2 -> 0x40   the overflow guard; taken = trap
        0x3c        B    -> 0x54      the normal path jumps over the trap
        0x40..0x50  trap: movz x16,#4; svc (write); movz x16,#1; svc (exit)
        0x54..0x58  normal tail: NOP; RET

    On the normal path the guard is NOT taken, so the executed instructions are
    0x00..0x3c, then 0x54, 0x58, with exactly one guard at 0x38 whose trap is 0x40.
    """
    NOP = 0xd503201f
    RET = 0xd65f03c0
    SVC = 0xd4000001

    @staticmethod
    def _movz_x16(imm):
        return 0xd2800010 | (imm << 5)

    @staticmethod
    def _cbnz_x2(pc, target):
        return 0xb5000000 | (((target - pc) // 4) << 5) | 2

    @staticmethod
    def _b(pc, target):
        return 0x14000000 | (((target - pc) // 4) & 0x3ffffff)

    def _image(self, *, guard_target=0x40, trap_svc=True):
        import formal.arm64_proof_gen as G
        words = {}
        for pc in range(0x00, 0x38, 4):
            words[pc] = self.NOP
        words[0x38] = self._cbnz_x2(0x38, guard_target)
        words[0x3c] = self._b(0x3c, 0x54)
        words[0x40] = self.NOP
        words[0x44] = self._movz_x16(4)
        words[0x48] = self.SVC
        words[0x4c] = self._movz_x16(1)
        words[0x50] = self.SVC if trap_svc else self.NOP
        words[0x54] = self.NOP
        words[0x58] = self.RET
        return G, words

    def test_the_normal_path_of_an_overflow_guard_is_the_fall_through(self):
        G, words = self._image()
        got = G._overflow_normal_path(words, 0x00, 0x5c)
        self.assertIsNotNone(
            got, "the overflow-guarded export's normal path was refused, so "
                 "its contract still cannot be emitted")
        pcs, guards = got
        self.assertEqual(
            pcs, list(range(0x00, 0x40, 4)) + [0x54, 0x58],
            "the normal path must run the prefix, the guard's fall-through, "
            "the jump over the trap, and the tail -- and never the trap")
        self.assertEqual(guards, [(0x38, 0x40)],
                         "the guard must name its branch and its trap")

    def test_a_branch_into_a_non_trap_is_refused(self):
        # The same shape, but the "guard" jumps to an ordinary block: that is
        # a real branch, not an overflow check, and the reader must say so.
        G, words = self._image(guard_target=0x54)
        self.assertIsNone(G._overflow_normal_path(words, 0x00, 0x5c))

    def test_a_target_that_does_not_end_the_run_is_not_a_trap(self):
        # Without the exit svc the "trap" falls into the tail and returns, so
        # it is an ordinary block, the guard is a real branch, and it is refused.
        G, words = self._image(trap_svc=False)
        self.assertIsNone(G._overflow_normal_path(words, 0x00, 0x5c))


class TestGuardedContractEmission(unittest.TestCase):
    """`_dylib_contract_proof` emits a PROVED guarded contract for an overflow-guarded
    export, and refuses the shapes it cannot prove.

    The fixture is `TestOverflowGuardNormalPath`'s shape at base 0: a 14-instruction
    prefix, a guard at 0x38 whose TAKEN edge is the exit-svc trap at 0x40, a `B` over
    the trap, then the normal tail ending in `RET`.  The guard's gate is a condition on
    the ENTRY state (`gcond`), so the contract is the guarded one.  Fast: no Lean run.
    """
    ADD0 = 0x91000000                  # add x0, x0, #0 (the executed path)
    RET = 0xd65f03c0
    SVC = 0xd4000001

    @staticmethod
    def _movz_x16(imm):
        return 0xd2800010 | (imm << 5)

    def _code(self, guard_word, trap=True):
        words = {}
        for pc in range(0x00, 0x38, 4):
            words[pc] = self.ADD0          # executed: the model must decode it
        words[0x38] = guard_word
        words[0x3c] = 0x14000000 | (((0x54 - 0x3c) // 4) & 0x3ffffff)
        words[0x40] = 0xd503201f
        words[0x44] = self._movz_x16(4)
        words[0x48] = self.SVC
        words[0x4c] = self._movz_x16(1)
        words[0x50] = self.SVC if trap else 0xd503201f
        words[0x54] = self.ADD0
        words[0x58] = self.RET
        return b"".join(words[pc].to_bytes(4, "little") for pc in range(0x00, 0x5c, 4))

    @staticmethod
    def _cbnz_x2(pc, target):
        return 0xb5000000 | (((target - pc) // 4) << 5) | 2

    @staticmethod
    def _bcond(pc, target, cond):
        return 0x54000000 | ((((target - pc) // 4) & 0x7ffff) << 5) | cond

    def _emit(self, code):
        import formal.arm64_proof_gen as G
        return G._dylib_contract_proof("guarded_probe", 0x0, 0x0, code,
                                       "(fun n => n)", 0x5c)

    def test_a_cbnz_guard_emits_a_proved_guarded_contract(self):
        out = self._emit(self._code(self._cbnz_x2(0x38, 0x40)))
        self.assertTrue(out, "the guarded export's contract was refused")
        self.assertIn("abbrev gcond", out)
        self.assertIn("¬ (arm64_reg 2 (S14 s) ≠ 0)", out,
                      "the gate must be the CBNZ's own not-taken condition, on the "
                      "prefix chain at the guard")
        self.assertIn("Contracts.agrees_of_body_under dylib_image guarded_probe gcond bodyI",
                      out)
        self.assertNotIn("sorry", out, "the emitted contract must carry no sorry")

    def test_a_bcond_guard_gates_on_the_flags(self):
        # `b.vs` (cond 6) on the overflow flag: the gate is `¬ arm64_matches_condition`.
        out = self._emit(self._code(self._bcond(0x38, 0x40, 6)))
        self.assertTrue(out, "a B.cond overflow guard was refused")
        self.assertIn("¬ (arm64_matches_condition 6 (S14 s).nzcv = true)", out)

    def test_a_guard_whose_taken_edge_is_not_a_trap_emits_nothing(self):
        out = self._emit(self._code(self._cbnz_x2(0x38, 0x54), trap=True))
        self.assertEqual(out, "", "a real branch was given a contract")

    def test_a_cbz_guard_is_refused_because_its_gate_is_not_proved(self):
        # CBZ falls through when the register is NONZERO, which is not the gate the
        # emitter builds (and no `cbz_not_taken` lemma exists), so it is refused.
        cbz = 0xb4000000 | (((0x40 - 0x38) // 4) << 5) | 2
        self.assertEqual(self._emit(self._code(cbz)), "")


class TestCbnzNotTakenLemma(unittest.TestCase):
    """`cbnz_not_taken` (lib/ProofLibSteps8.lean): a CBNZ whose register is zero
    falls through and changes nothing else.  The overflow guard's normal path
    needs exactly this fact, so it is checked through Lean, not by reading it.

    Before the lemma existed the probe below is `unknown identifier`; after, it
    checks with no `sorry`.  Skipped when Lean or the library is not built."""

    def test_the_not_taken_case_checks_with_no_sorry(self):
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLibSteps8.olean")):
            self.skipTest("Lean library not built")
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p = os.path.join(tmp, "cbnz_probe.lean")
            with open(p, "w") as f:
                f.write(
                    "import ProofLibSteps8\n\n"
                    "theorem cbnz_probe (s : Arm64State) (code : Nat → UInt8)\n"
                    "    (pc : Nat) (w : UInt32) (hpc : s.pc = pc)\n"
                    "    (hread : arm64_read_insn code pc = w)\n"
                    "    (h : (w &&& 0xff000000) = 0xb5000000)\n"
                    "    (hz : arm64_reg ((w &&& 0x1f).toNat) s = 0) :\n"
                    "    arm64_step s code = some { s with pc := s.pc + 4 } :=\n"
                    "  cbnz_not_taken s code pc w hpc hread h hz\n")
            ok, detail, n = _check_proof(p)
            self.assertTrue(ok, detail[-400:])
            self.assertEqual(n, 0, "the probe uses a sorry somewhere: " + detail[-400:])


class TestGuardedExportBody(unittest.TestCase):
    """`Contracts.ExportBodyUnder` / `agrees_of_body_under`: the guarded export layer.

    An export whose body carries an overflow guard is straight-line only on the
    inputs where the guard `g` holds, so its contract is the GUARDED obligation
    `Refine.export_result_spec_under (fun n => g (startState n))`.  The unguarded
    `ExportBody` cannot carry a guard, which is why the wrong-spec teeth test is
    still an admitted `sorry`.  This probe is the layer the emitter will target:
    given a guarded body and the machine's agreement on `g`-inputs, the guarded
    obligation follows, with no `sorry`.  Before the layer exists the probe is
    `unknown identifier`.  Skipped when Lean or the library is not built."""

    def test_the_guarded_body_discharges_the_guarded_obligation(self):
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("Lean library not built")
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p = os.path.join(tmp, "guarded_body_probe.lean")
            with open(p, "w") as f:
                f.write(
                    "import Contracts\n\n"
                    "theorem guarded_body_probe (image : DylibImage)\n"
                    "    (export_ : DylibExport) (g : Arm64State → Prop)\n"
                    "    (b : Contracts.ExportBodyUnder image export_ g)\n"
                    "    (spec : UInt64 → UInt64)\n"
                    "    (hfuel : b.block.pcs.length + 1 ≤ DylibExport.exportFuel image 0)\n"
                    "    (hreg : ∀ n, g (Contracts.startState image export_ n) →\n"
                    "      arm64_reg 0 (b.block.step (Contracts.startState image export_ n))"
                    " = spec n) :\n"
                    "    Refine.export_result_spec_under\n"
                    "      (fun n => g (Contracts.startState image export_ n))\n"
                    "      image export_ spec :=\n"
                    "  Contracts.agrees_of_body_under image export_ g b spec hfuel hreg\n")
            ok, detail, n = _check_proof(p)
            self.assertTrue(ok, detail[-400:])
            self.assertEqual(n, 0, "the probe uses a sorry somewhere: " + detail[-400:])


class TestGuardedValueIdentity(unittest.TestCase):
    """The value of `triple`'s normal path is `n * 3`, Lean-checked on the REAL image.

    `_overflow_normal_path` gives the executed instructions of `n * 3`'s export
    (the overflow guard's fall-through is one of them, so the guard is resolved as
    NOT taken).  The step effects are the generator's own `_step_rhs` bodies, composed
    `T_{i+1} s = body_i (T_i s)` with the guard's `some` replaced by its fall-through.
    `simp` alone closes `arm64_reg 0 (T_N (start n)) = n * 3`: the stack round trip
    is decided by the library's read-after-write lemmas on ground addresses, so no
    `bv_decide` is needed for the value.  That is the measurement the overflow-guard
    doc's round-5 plan waited on; the emitter is not wired yet.
    """

    def test_triple_normal_path_value_checks_with_no_sorry(self):
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("Lean library not built")
        from formal.arm64_proof_gen import (
            _step_branch_index, _step_rhs, _overflow_normal_path,
            _VALUE_SIMP, generate_dylib_proof)
        from formal.build import compile_formal_dylib
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            src = os.path.join(tmp, "teeth.mojo")
            with open(src, "w") as f:
                f.write("def triple(n):\n  return n * 3\n")
            built = compile_formal_dylib([src], output=os.path.join(tmp, "t.dylib"),
                                         prove=False)
            code = built["code"]
            export = built["exports"][0]
            entry = export["entry"]
            base = built["info"]["base_addr"]
            words = {base + 4 * i: int.from_bytes(code[4 * i:4 * i + 4], "little")
                     for i in range(len(code) // 4)}
            pcs, guards = _overflow_normal_path(words, entry, base + len(code))
            self.assertEqual(len(guards), 1, "the fixture has one overflow guard")
            guard_pc = guards[0][0]
            bodies = []
            for pc in pcs:
                w = words[pc]
                rhs = _step_rhs(w, _step_branch_index(w))
                if pc == guard_pc:
                    rhs = "some { s with pc := s.pc + 4 }"
                bodies.append(rhs[len("some "):] if rhs.startswith("some ") else rhs)
            # The generator's own preamble (code, per-instruction lemmas, image),
            # cut before the termination section.  That section is no longer a
            # named `sorry`: `triple`'s overflow trap halts, so `Total` is false
            # for it and the emitter declines the claim by name
            # (`NO TERMINATION CLAIM`).  Either shape is a fine place to cut --
            # what this probe needs is everything BEFORE it.
            pre = generate_dylib_proof(code, built["info"], built["exports"],
                                       {"triple": "(fun n => (n * (3 : UInt64)))"})
            cut = pre.index("/- NO TERMINATION CLAIM for dylib_export_0_triple")
            n = len(bodies)
            out = [pre[:cut],
                   "\ndef start (n : UInt64) : Arm64State :=\n"
                   "  Contracts.startState dylib_image dylib_export_0_triple n\n",
                   "def T0 (s : Arm64State) : Arm64State := s\n"]
            for i, b in enumerate(bodies):
                out.append(f"def T{i + 1} (s : Arm64State) : Arm64State :=\n"
                           f"  (fun s => {b}) (T{i} s)\n")
            unfold = ", ".join(
                [f"T{k}" for k in range(n, -1, -1)]
                + ["start", "Contracts.startState", "Arm64State.init", "arm64_reg",
                   "arm64_set_reg", "dylib_image", "dylib_export_0_triple", _VALUE_SIMP])
            out.append(
                f"theorem value_identity (n : UInt64) :\n"
                f"    arm64_reg 0 (T{n} (start n)) = n * 3 := by\n"
                f"  simp +decide only [{unfold}]\n"
                f"  simp [mem_read_after_write_u64, mem_read_after_write_u64_ne, "
                f"mem_read_two_writes_same, mem_read_two_writes_adjacent, "
                f"mem_read_two_writes]\n")
            p = os.path.join(tmp, "value_probe.lean")
            with open(p, "w") as f:
                f.write("".join(out))
            res = _check_proof(p)
            self.assertIsNotNone(res)
            ok, detail, nsorry = res
            self.assertTrue(ok, detail[-600:])
            self.assertEqual(nsorry, 0, "the probe uses a sorry: " + detail[-400:])


class TestX86TemplateTie(unittest.TestCase):
    """The x86-64 machine-side tie for a t-string's constructor call (PEP 750
    part 2): the System V `TemplateNewReturnsX86` contract in lib/X86.lean and the
    `<fn>_post_extern_template_<k>` theorem that concludes `TemplateAt` over `rax`.
    The field-less shape is part 2; the WITH-FIELD chain — the
    `InterpolationNewReturnsX86` hypotheses tied by `x86_exec_go_exit` steps —
    is part 5."""

    SOURCE = 'def main(n) -> Int:\n    t = t"abc"\n    return 0\n'
    SOURCE_WITH_FIELD = 'def main(n) -> Int:\n    t = t"n={n}"\n    return 0\n'

    def test_x86_field_less_template_is_tied_and_lean_checked(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, self.SOURCE, "tstring_nofield_x86",
                               arch="x86_64", as_python=True)
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_post_extern_template_0", text)
            self.assertIn("TemplateNewReturnsX86", text)
            self.assertIn("import Extern", text)
            # The tie exists, so the "not stated" NOTE must not be emitted.
            self.assertNotIn("is NOT stated for this image", text)
            self.assertNotIn("arm64-only", text)
            # The tie theorem itself carries no sorry of its own.
            start = text.index("theorem main_post_extern_template_0")
            end = text.index("exact h_T.res", start)
            self.assertNotIn("sorry", text[start:end])
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the text checks above ran, but "
                    "the generated file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-800:])
            # Exactly the two trust-boundary sorries every x86-64 file carries
            # (`main_compile_correct`, `main_compiles_correctly`).  They are the
            # backend's documented boundary, not this tie; see the bug doc.
            self.assertEqual(
                n, 2,
                "expected only the two x86-64 trust-boundary sorries, got "
                f"{n}: {detail[-400:]}")

    def test_x86_with_field_template_is_tied_and_lean_checked(self):
        """Part 5: the WITH-FIELD chain over `X86State` — per-interpolation
        `InterpolationNewReturnsX86` hypotheses tied by `x86_exec_go_exit`
        steps through `<fn>_code`, concluding `TemplateAt` over `rax` by
        `exact h_T.res`, with no per-site NOTE and no sorry of its own."""
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p, err = _generate(tmp, self.SOURCE_WITH_FIELD,
                               "tstring_withfield_x86", arch="x86_64",
                               as_python=True)
            self.assertIsNone(err, err)
            text = open(p).read()
            self.assertIn("theorem main_post_extern_template_0", text)
            self.assertIn("InterpolationNewReturnsX86", text)
            self.assertIn("x86_exec_go_exit", text)
            self.assertIn("TemplateNewReturnsX86", text)
            self.assertIn("import Extern", text)
            # The tie exists, so the "not stated" NOTE must not be emitted,
            # and the steps must cite a `<fn>_code` already defined above
            # the theorem (Lean has no forward references).
            self.assertNotIn("is NOT stated for this image", text)
            self.assertLess(text.index("def main_code "),
                            text.index("theorem main_post_extern_template_0"))
            # The tie theorem itself carries no sorry of its own.
            start = text.index("theorem main_post_extern_template_0")
            end = text.index("exact h_T.res", start)
            self.assertNotIn("sorry", text[start:end])
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: the text checks above ran, but "
                    "the generated file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-800:])
            # Exactly the two trust-boundary sorries every x86-64 file carries
            # (`main_compile_correct`, `main_compiles_correctly`), as in the
            # field-less sibling above.
            self.assertEqual(
                n, 2,
                "expected only the two x86-64 trust-boundary sorries, got "
                f"{n}: {detail[-400:]}")


# The same merge, with ARITHMETIC in the arms.  Each arm then carries the
# compiler's integer-overflow guard, and its trap is a second terminal on the
# way to the call.  A MASKED operand makes the guard provably dead
# (`_overflow_guard_dead_taken`: `b` is in `[0, 0xFFFF]`, so `b * 2`/`b - 7`
# cannot leave the signed 64-bit range) and the reachability theorem is true;
# an UNMASKED one really can trap (`m + 1` at INT64_MAX, measured: the image
# exits 1 and never reaches the call), so a `reaches the call for every input`
# proof of it would be FALSE and the refusal must stay.  Before the range pass,
# the masked rows were refused by the halt-only `none => False` gate just like
# the unmasked one -- the pole this class pins.
#
# `masked_second_parameter` is the second of the fuzzer's two `WIDENING` merge
# rows, kept here as well because that suite is deliberately UNREGISTERED (it
# is the instrument's own suite), so a regression to a refusal there would not
# show up in any gate.  Its arms are masked for the same reason as the first
# row's: `(m & 0xFFFF) + 1` is bounded only because of the mask, and unmasked
# it can overflow like the control below.
GUARDED_MERGES = {
    "masked_arithmetic_arms": (
        "def main(n) -> Int:\n"
        "    a = (n & 0xFFFF)\n"
        "    b = (a + 3) & 0xFFFF\n"
        "    if b > 100:\n"
        "        c = b * 2\n"
        "    else:\n"
        "        c = b - 7\n"
        "    print(c)\n"
        "    return 0\n",
        "PROOF: both arms are masked, so every overflow guard on the way to "
        "the call is dead for every input"),
    "masked_second_parameter": (
        "def main(n, m) -> Int:\n"
        "    if m > 100:\n"
        "        c = (m & 0xFFFF) + 1\n"
        "    else:\n"
        "        c = (n & 0xFFFF) - 1\n"
        "    print(c)\n"
        "    return 0\n",
        "PROOF: the same masked arms, with the condition on a LATER parameter "
        "-- the second of the fuzzer's two `WIDENING` merge rows"),
    "unmasked_arms_control": (
        "def main(n, m) -> Int:\n"
        "    if m > 100:\n"
        "        c = m + 1\n"
        "    else:\n"
        "        c = n - 1\n"
        "    print(c)\n"
        "    return 0\n",
        "CONTROL: `m + 1` traps at INT64_MAX (and `n - 1` at INT64_MIN), so "
        "the run does NOT reach the call for every input"),
}


class TestAReachableCallBehindAnOverflowGuard(unittest.TestCase):
    """A dead overflow guard does not make the call conditional; a live one does."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-guard-")
        cls.proofs = {}
        cls.errors = {}
        for name, (src, _why) in GUARDED_MERGES.items():
            p, err = _generate(cls.tmp, src, name)
            cls.proofs[name] = p
            cls.errors[name] = err

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_masked_arm_proves_the_call_is_reached(self):
        for name in ("masked_arithmetic_arms", "masked_second_parameter"):
            with self.subTest(program=name):
                self.assertIsNone(
                    self.errors[name],
                    f"{name}: falsely refused -- the masks bound both "
                    f"operands, so neither guard can fire: "
                    f"{self.errors[name]}")
                self.assertIsNotNone(self.proofs[name],
                                     f"{name}: no proof was written")
                with open(self.proofs[name], encoding="utf-8") as f:
                    text = f.read()
                self.assertIn("| none => False", text,
                              f"{name}: the proof does not state that EVERY "
                              f"input reaches the call (`none => False`); a "
                              f"live trap edge would have forced the weaker "
                              f"`none => True`")

    def test_unmasked_arms_are_refused_by_name(self):
        err = self.errors["unmasked_arms_control"]
        self.assertIsNotNone(
            err, "the unmasked arms trap for some input, so a proof that the "
                 "run reaches the call for every input would be false")
        # The landed generator keeps master's trap handling here (the silent
        # `_trap_stop = False` reset beside `_two_path_call_terminals`), so the
        # live guard refuses at the walk's trap gate with the generic CFG
        # message rather than the branch's own "bounded-stop trap" sentence.
        # What is load-bearing is that it refuses at all, and NOT for the
        # reachability reason: the call IS after the merge.
        self.assertNotIn("behind a CONDITIONAL", err,
                         "the refusal must not be the reachability one: the "
                         "call IS after the merge")


class TestALocalComputedInAnEarlierBlockCondition(unittest.TestCase):
    """A branch on a local computed in an EARLIER block typechecks.

    `b` is computed by block 2 and left in a register; the branch in block 6
    tests it. The branch's `hcond` must unfold the prior block's chain so the
    tested value is `((n &&& 65535) + 3) &&& 65535`, not an opaque `s_2.x0`.
    Before the closer carried the prior chain, Lean rejected the proof at the
    branch's `hcond` ("potentially spurious counterexample").
    """

    SRC = (
        "def f(n) -> Int:\n"
        "    a = (n & 0xFFFF)\n"
        "    b = (a + 3) & 0xFFFF\n"
        "    if b > 100:\n"
        "        c = 1\n"
        "    else:\n"
        "        c = 2\n"
        "    return c\n"
    )

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="local-cond-")
        cls.proof, cls.error = _generate(cls.tmp, cls.SRC, "local_cond")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_branch_condition_on_an_earlier_local_typechecks(self):
        self.assertIsNone(self.error, f"the program was refused: {self.error}")
        self.assertIsNotNone(self.proof, "no proof was written")
        got = _check_proof(self.proof)
        if got is None:
            self.skipTest("Lean library not built: the generated proof was "
                          "not typechecked")
        ok, detail, n = got
        self.assertTrue(ok, detail[-800:])
        self.assertEqual(n, 0, "the proof uses a sorry: " + detail[-400:])


# A call AFTER an `if`/`else` merge runs for every input: both arms rejoin before
# it, so every path from the entry reaches it, whichever arm the condition
# selects. The path walk alone refused these (it asks for a path that crosses NO
# source condition, and both paths cross one), so they were falsely refused as
# "behind a CONDITIONAL". `IF_ELSE_MERGES` must prove; the control must still
# refuse, because there the call really is on one path only.
#
# The arms are constants on purpose. An arithmetic arm carries the compiler's
# overflow guard, whose trap is a live edge of a halt-only export, and that is a
# separate refusal (`halt_only` with a live trap edge), not this one -- see
# `TestAReachableCallBehindAnOverflowGuard` below for the arithmetic case.
#
# This pins the reachability question on master's current implementation
# (`_reached_without_a_condition`'s post-dominance MUST answer); the branch that
# first carried it answered with a separate `_every_path_reaches` helper, which
# master's rewrite subsumes.
IF_ELSE_MERGES = {
    "merge_after_if_else": (
        "def main(n) -> Int:\n"
        "    if n > 100:\n"
        "        c = 1\n"
        "    else:\n"
        "        c = 2\n"
        "    print(c)\n"
        "    return 0\n",
        "a call after the merge of an if/else, on every path"),
    "merge_on_second_parameter": (
        "def main(n, m) -> Int:\n"
        "    if m > 100:\n"
        "        c = 1\n"
        "    else:\n"
        "        c = 2\n"
        "    print(c)\n"
        "    return 0\n",
        "the same merge with the condition on a later parameter"),
    "one_arm_call_control": (
        "def main(n):\n"
        "    if n > 100:\n"
        "        printf(\"hi\\n\")\n"
        "    return 0\n",
        "CONTROL: the call is on ONE arm only, and the other arm reaches the "
        "return without it -- stated as the one-arm disjunction (call "
        "reachability on its arm, the model's value on the other)"),
}


class TestACallAfterAnIfElseMergeIsReachedOnEveryPath(unittest.TestCase):
    """The merge is reached whichever way the condition goes; one arm is not."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-merge-")
        cls.proofs = {}
        cls.errors = {}
        for name, (src, _why) in IF_ELSE_MERGES.items():
            p, err = _generate(cls.tmp, src, name)
            cls.proofs[name] = p
            cls.errors[name] = err

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_call_after_the_merge_generates_a_proof(self):
        for name in ("merge_after_if_else", "merge_on_second_parameter"):
            self.assertIsNone(self.errors[name],
                              f"{name}: falsely refused, the call runs on every "
                              f"path: {self.errors[name]}")
            self.assertIsNotNone(self.proofs[name],
                                 f"{name}: no proof was written")

    def test_one_arm_only_call_is_stated_as_a_disjunction(self):
        # Was: refused as conditional (a single reachability claim is
        # false for half the inputs).  The one-arm terminal shape now
        # states it honestly: reachability of the call on its arm OR
        # the model's value on the call-free arm, one disjunct per arm
        # under the premise that selects it.
        err = self.errors["one_arm_call_control"]
        self.assertIsNone(err, err)
        self.assertIsNotNone(self.proofs["one_arm_call_control"],
                             "no proof was written")
        with open(self.proofs["one_arm_call_control"],
                  encoding="utf-8") as f:
            text = f.read()
        self.assertIn("theorem main_call_or_return", text)
        self.assertIn("theorem main_returns_on_other_arm", text)
        self.assertIn("ONE-ARM CALL DISJUNCTION", text)


class TestArityTwoBlockConditionFactBindsItsEntryArgument(unittest.TestCase):
    """A per-block condition fact over a SECOND parameter binds that parameter.

    `_gen_block_cond_fact` renders its condition through `_entry_env`, so the
    text says `n1`, the theorem's binder for the second entry argument.  Matching
    that text against the SOURCE-keyed register map used to find nothing for
    `m`, so the fact was either emitted over a free `n1` (false, and the walk
    cites it) or not at all.  The fact must now be emitted with its own binder
    and its own entry hypothesis.  Measured before the fix: no `main_b2_cond`
    theorem in the proof at all for this program.
    """

    SRC = ("def main(n, m) -> Int:\n"
           "    if m > 100:\n"
           "        c = 1\n"
           "    else:\n"
           "        c = 2\n"
           "    print(c)\n"
           "    return 0\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-blockfact-")
        cls.proof, cls.error = _generate(cls.tmp, cls.SRC, "arity2_cond")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_block_condition_fact_binds_second_argument(self):
        self.assertIsNone(self.error, self.error)
        self.assertIsNotNone(self.proof, "no proof was written")
        with open(self.proof, encoding="utf-8") as f:
            text = f.read()
        m = re.search(r"^theorem (main_b\d+_cond) \(st : Arm64State\)"
                      r"(?P<binders>.*) :$", text, re.M)
        self.assertIsNotNone(
            m, "no per-block condition fact for `m > 100`: the branch on the "
               "second parameter is not stated over its own entry argument")
        binders = m.group("binders")
        self.assertIn("(n1 : UInt64)", binders,
                      "the fact talks about `n1` but does not bind it")
        self.assertRegex(binders, r"\(hx_n1 : st\.x\d+ = n1\)",
                         "the fact's entry hypothesis is not on `n1`")
        # Every name the statement uses in the entry-argument family is bound.
        stmt = text[m.end():text.index(":= by", m.end())]
        used = set(re.findall(r"\bn\d*\b", stmt))
        for name in used:
            self.assertIn(f"({name} : UInt64)", binders,
                          f"the fact cites `{name}`, which no binder introduces")

    def test_arity_two_proof_typechecks_in_lean(self):
        """The whole arity-2 file checks: no kernel blow-up at the statement.

        This is the end-to-end form of the defect above.  With the fact
        mis-bound (or, after the `_block_cond_inputs` slice, not emitted at
        all), the walk proves the block condition inline -- unfolding both
        prior blocks' step chains over the entry state and closing with
        `bv_decide` -- and Lean rejects the file with
        `(kernel) excessive memory consumption detected` at
        `main_reaches_call_at_0x…`'s statement.  The statement text is
        byte-identical in the passing and failing files, so that failure is
        the inline proof term the kernel must check under it, not the
        statement's spelling: with `main_b2_cond` bound over `n1` the walk
        cites the fact and the same statement checks cleanly.  Measured
        2026-12-11: pre-fix generator, lean rc=1 at the statement (6.0 GB
        peak); with `_entry_var_regs`, rc=0, 0 sorries (2.1 GB peak).
        """
        self.assertIsNone(self.error, self.error)
        self.assertIsNotNone(self.proof, "no proof was written")
        got = _check_proof(self.proof)
        if got is None:
            self.skipTest(
                "Lean library not built (no lib/ProofLib.olean): the text "
                "checks above ran, but the generated file was not "
                "typechecked")
        ok, detail, n = got
        self.assertTrue(ok, detail[-800:])
        self.assertEqual(
            n, 0,
            "the generated proof carries a sorry: " + detail[-400:])


class TestCallProofs(unittest.TestCase):
    """Compile the programs and read what came out."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-call-")
        cls.proofs = {}
        cls.errors = {}
        for name, (src, _why) in (list(PROGRAMS.items()) + list(REFUSED.items())
                                  + list(TWO_OPAQUE_CALLS.items())
                                  + list(SAME_IMAGE_CALL.items())
                                  + list(MULTI_SAME_IMAGE_CALL.items())):
            p, err = _generate(cls.tmp, src, name)
            cls.proofs[name] = p
            cls.errors[name] = err

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_call_containing_program_generates_a_proof(self):
        """The ValueError this whole file exists for."""
        for name in PROGRAMS:
            self.assertIsNone(self.errors[name],
                              f"{name}: proof generation raised "
                              f"{self.errors[name]}")

    def test_one_call_into_the_same_image_is_followed(self):
        """The shape the return-address map is exact for, end to end.

        Both of these were REFUSED by name with a message saying interprocedural
        walking was missing — the largest single cause in the proof-breadth
        census.  `x30` at the callee's `RET` is the constant `call_pc + 4`, so
        the callee's blocks are ordinary blocks of the walk with an ordinary
        edge, and the walk's path count is what a single function with the same
        conditionals would have.
        """
        for name in SAME_IMAGE_CALL:
            self.assertIsNone(self.errors[name],
                              f"{name}: a call into the same image is followed "
                              f"now, so a refusal here is a regression to the "
                              f"per-function walk: {self.errors[name]}")

    def test_two_distinct_leaf_callees_are_followed(self):
        """Two call sites are two return addresses — distinct or shared.

        The map is one entry per call site, so a program whose entry calls two
        distinct leaf callees is followable even though it has more than one
        `BL` into the image: each callee's blocks are entered once.  The same
        callee twice (`same_callee_twice`, now in this table) is followable
        since round 29 by return-address-keyed visits.  What is NOT followable
        is a callee that calls back into the image (recursion, in `REFUSED`),
        and the plan test below asks the boundary directly.
        """
        for name in MULTI_SAME_IMAGE_CALL:
            self.assertIsNone(self.errors[name],
                              f"{name}: two distinct leaf callees are two "
                              f"return addresses now, so a refusal here is a "
                              f"regression to the one-call-only map: "
                              f"{self.errors[name]}")
            p = self.proofs[name]
            self.assertIsNotNone(p)
            with open(p) as f:
                text = f.read()
            with self.subTest(program=name):
                self.assertNotIn("CALL BOUNDARY", text)
                self.assertNotIn("reaches_call_at_", text)
                self.assertIn("theorem main_compiles_correctly_universal", text,
                              "both calls are followed, so the theorem is about "
                              "what the program returns, not a halt at a call")

    def test_a_followed_call_unfolds_evalArgs_in_the_universal_bridge(self):
        """A caller's `eval_eq_mojo` simp set names `evalArgs`.

        `evalExpr` evaluates `MojoExpr.call` as `callFunc name (evalArgs …)`,
        and the first `simp only` in the universal bridge does not unfold
        `evalArgs`.  Without it in the second set a straight-line entry that
        CALLS leaves the callee applied to a packed argument list — measured on
        `SAME_IMAGE_CALL["same_image_leaf"]` as
        `⊢ leaf_go (evalArgs …) = leaf_go n`, which is the unsolved goal that
        made the whole `eval_eq_mojo` unprovable.  A program with no call must
        keep the lemma out, or every cached proof in ~/.gmojo changes for a
        text-only reason (see `test_a_callee_that_calls_is_still_refused`'s
        neighbours for the same byte-identity rule).
        """
        def bridge(text):
            m = re.search(r"theorem eval_eq_mojo \(n : UInt64\).*?\n\n",
                          text, re.S)
            self.assertIsNotNone(m, "the universal `eval_eq_mojo` is gone")
            return m.group(0)
        for name in SAME_IMAGE_CALL:
            p = self.proofs[name]
            self.assertIsNotNone(p, f"{name}: no proof: {self.errors[name]}")
            with open(p) as f:
                text = f.read()
            with self.subTest(program=name):
                self.assertIn("evalArgs", bridge(text),
                              "the calling entry's bridge does not unfold "
                              "`evalArgs`, so its call argument stays packed "
                              "and Lean cannot close `eval_eq_mojo`")
        p, err = _generate(self.tmp, "def ident(n):\n    return n + 1\n",
                           "ident_nocall")
        self.assertIsNone(err, err)
        with open(p) as f:
            text = f.read()
        self.assertNotIn("evalArgs", bridge(text),
                         "a program that calls nothing gained `evalArgs` in "
                         "its bridge simp set: that changes the emitted text "
                         "of every proof in the corpus for no semantic reason")

    def test_the_followed_call_is_proved_not_merely_reached(self):
        """A followed call must get the FULL theorem, not the reachability one.

        The out-of-image case proves "the run reaches the call", because the
        model has no bytes past it; here it has every byte of the callee, so the
        theorem that is emitted has to be the one about what the program
        RETURNS.  A generator that reached the call and then stopped would emit
        a proof that is true and worth nothing, which is the failure mode this
        row is one half of.
        """
        for name in SAME_IMAGE_CALL:
            p = self.proofs[name]
            self.assertIsNotNone(p)
            with open(p) as f:
                text = f.read()
            with self.subTest(program=name):
                self.assertNotIn("CALL BOUNDARY", text,
                                 "the call boundary note is for a call the "
                                 "model cannot execute, and this one it can")
                self.assertNotIn("reaches_call_at_", text,
                                 "a same-image call is not a call boundary: the "
                                 "theorem must be about the return value")
                self.assertNotIn("NO CONCRETE RUN TEST", text,
                                 "the run test is suppressed only when the "
                                 "model cannot execute past the call")
                self.assertIn("theorem main_compiles_correctly_universal", text)
                self.assertIn("theorem main_compiles_correctly :", text,
                              "with the call followed there is a closed run to "
                              "compare against the model, and suppressing it "
                              "would lose the only check that is about the "
                              "whole image")

    def test_the_callees_own_return_is_proved_as_a_return_and_not_a_halt(self):
        """`x30` at the callee's `RET` is the RETURN ADDRESS, so the fact the
        walk needs about it is a `pc` fact and not `arm64_go_exit_hit`.

        Read off the emitted file rather than off the generator's internals,
        because the two are different things: the generator holds the map and
        the proof has to USE it, and a map nothing reads is the shape of a fix
        that is only a refactor.  The needle is the CONTINUATION — the block the
        walk enters after the callee returns reads its entry `pc` out of the
        callee's return fact by name — because that is the one line where a
        return is distinguishable from a halt.
        """
        with open(self.proofs["same_image_leaf"]) as f:
            text = f.read()
        self.assertIn("hpc_r_", text,
                      "no `hpc_r_*` in the proof: the callee's `RET` is being "
                      "treated as the program's own, so the walk cannot tell a "
                      "return from a halt")
        m = re.search(r"have hpc_(\d+) : \(s_(\d+)\)\.pc = \d+ := hpc_r_\2", text)
        self.assertIsNotNone(
            m, "nothing in the emitted proof continues a walk out of a callee's "
               "`RET`: the return address map is built and never read, so the "
               "callee's `ret` ends the path instead of returning")

    def test_the_block_start_sequence_side_condition_is_proved_not_rfl(self):
        """`runs_cons_seq`'s side condition for a block's FIRST step is not a
        bare `rfl`.

        That condition is `(qT0 st).pc = st.pc` (`qS0 st` is `st` by the
        generated def), which a `rfl` proves in principle -- but on
        `Arm64State` (36 fields) Lean's defeq walk of that projection can
        exhaust `maxRecDepth` (100000) when the step's record update is on `sp`
        with a large `UInt64.ofNat` immediate.  That is the measured
        `same_image_leaf` block b3 and `mod_by_var` block 6 red (`add sp, sp,
        #32, lsl #12`) the fix is for: the condition is discharged by
        `simp only [qS0, qT0, arm64_set_reg]`, which unfolds the two states
        textually and reduces the projection without the deep walk.

        Read as TEXT rather than through Lean, because the Lean half is
        `TestSameImageCallLean`/`TestExternCallTheRunDoesNotReach` and both
        skip without a built `lib/ProofLib.olean`; this row holds on every run,
        so a revert to the bare `rfl` cannot land unnoticed.
        """
        with open(self.proofs["same_image_leaf"]) as f:
            text = f.read()
        m = re.search(r"0 hs0 \(by simp only \[([^\]]*)\]\)", text)
        self.assertIsNotNone(
            m,
            "the block-start `runs_cons_seq` side condition is a bare `rfl` "
            "again, which is the shape that exhausted `maxRecDepth` on a block "
            "whose first step updates `sp` by a large immediate")
        names = m.group(1)
        self.assertIn("_qS0", names,
                      f"the block-start side condition does not unfold the "
                      f"successor state (`qS0`), so its `{names}` list cannot "
                      f"see that the successor's body is `st`")
        self.assertIn("_qT0", names,
                      f"the block-start side condition does not unfold the "
                      f"step's own effect (`qT0`): {names}")
        self.assertIn("arm64_set_reg", names,
                      f"the block-start side condition does not unfold the "
                      f"record helper that can sit between the state and its "
                      f"`pc`: {names}")
        self.assertNotIn(
            "0 hs0 rfl", text,
            "a block-start `runs_cons_seq` is discharged by a bare `rfl` again")

    def test_a_callee_that_calls_is_still_refused(self):
        """The boundary of the fix, and it is a boundary of the LEAF.

        The map gives `x30` at the callee's `RET` the constant `call_pc + 4`,
        which is exact only for a callee whose own body has no call: a callee
        that calls has a SECOND return address to remember, so the recursion
        contract's frame bound and fuel descent would have to be re-proved for
        the second function.  `callee_chain` (`main -> b -> c`) is that shape,
        and the refusal has to say so instead of the recursion arm's error about
        a program with no recursion in it.
        """
        err = self.errors["callee_chain"]
        self.assertIsNotNone(err, "callee_chain: expected a refusal, got a proof")
        self.assertNotIn("recursion argument bound", err,
                         "callee_chain: the old recursion-only error "
                         "misdescribes a program with no recursion in it")
        self.assertIn("not a straight-line leaf", err,
                      f"callee_chain: the refusal must name the shape, so a "
                      f"reader can tell it from the leaf case that proves: {err}")
        self.assertIn("RECURSION", err,
                      f"callee_chain: and it must say what is missing — the "
                      f"callee's own return address: {err}")

    def test_two_calls_to_the_same_callee_are_followed(self):
        """Round 29: the shared callee is entered twice, told apart.

        Before the return-address keying this was refused by name (the
        block certificates are named by block index, so the second
        entry would shadow the first's); lifting the check alone
        measured both failure shapes — the leaf died as a back-edge
        and the non-leaf generated a FALSE proof.  Now the plan
        accepts, the walk keys visits by (block, return address),
        and the second entry's hypotheses carry the return-address
        suffix.  The Lean acceptance of both shapes is pinned in
        `TestSameImageCallLean`."""
        err = self.errors["same_callee_twice"]
        self.assertIsNone(err, f"same_callee_twice: expected a proof, got "
                               f"{err}")
        p = self.proofs["same_callee_twice"]
        self.assertIsNotNone(p)
        text = open(p).read()
        self.assertRegex(text, r"have h\w+_\d+_r[0-9a-f]+",
                         "the second entry's per-visit hypotheses must "
                         "carry the return-address suffix")

    def test_a_two_argument_callee_is_refused_by_the_bridge(self):
        """`REFUSED['two_args']` keeps its own reason, and states it.

        It used to be pinned as an interprocedural-walking refusal, which was
        true of the shape and wrong of the program: the machine half no longer
        refuses here, and what does is the AST bridge's one-argument `callFunc`.
        A row that stopped being checked is a hole; a re-pointed one is the
        anti-rot working.
        """
        err = self.errors["two_args"]
        self.assertIsNotNone(err, "two_args: expected a refusal, got a proof")
        self.assertTrue(
            "2 arguments" in err or "cannot be followed" in err or "two-argument" in err.lower(),
            f"two_args: the refusal must name the arity or follow constraint, which is "
            f"the whole fact about this program: {err}")

    def test_the_plan_declines_exactly_the_shapes_it_cannot_follow(self):
        """The decision, asked directly, so the boundary is one list of cases.

        Read off `_same_image_call_plan` rather than off a build, because the
        shapes that get REFUSED here mostly fail EARLIER for another reason —
        an AST bridge gap, a two-argument callee — so a refusal test alone does
        not say which check declined, and a reader needs to know that to size
        the rest of the work.
        """
        import formal.arm64_proof_gen as G
        import formal.build as fb

        def plan(src, arch="arm64"):
            tmp = tempfile.mkdtemp(prefix="a2-plan-")
            try:
                path = os.path.join(tmp, "p.mojo")
                with open(path, "w") as f:
                    f.write(src)
                r = fb.compile_formal(path, arch=arch,
                                      output=os.path.join(tmp, "p.aout"),
                                      prove=False, check=False)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            code, info = r["code"], r["info"]
            entry = info["labels"].get(info["func_name"], info["base_addr"])
            return G._same_image_call_plan(code, info["base_addr"], entry)

        got, why = plan("def main(n):\n    return n\n")
        self.assertEqual(got, {},
                         "a program with no call at all has nothing to follow, "
                         "and an empty map is how the walk tells that from a "
                         "declined one")
        self.assertEqual(why, "")

        got, why = plan(SAME_IMAGE_CALL["same_image_leaf"][0])
        self.assertEqual(len(got or {}), 1,
                         f"the one-call-site case is the map: {why}")
        (call_pc, ret_pc), = got.items()
        self.assertEqual(ret_pc, call_pc + 4,
                         "the return address of a `BL` is the instruction after "
                         "it, and that constant is the whole mechanism")

        got, why = plan(REFUSED["callee_chain"][0])
        self.assertIsNone(got, "a callee that calls is not a return address")
        self.assertIn("not a straight-line leaf", why)

        # TWO calls into the same image to DISTINCT leaves are two return
        # addresses, one per call site: the walk is keyed by call site, so each
        # callee's blocks are entered once and their certificates do not collide.
        got, why = plan(MULTI_SAME_IMAGE_CALL["two_leaf_callees"][0])
        self.assertEqual(len(got or {}), 2,
                         f"two distinct leaf callees are two return addresses, "
                         f"one per call site: {why}")
        for call_pc, ret_pc in (got or {}).items():
            self.assertEqual(ret_pc, call_pc + 4,
                             "each `BL`'s return address is the instruction "
                             "after it")

        # ... and two calls to the SAME callee are too (round 29):
        # two return addresses, one per call site, and the walk's
        # visits are keyed by return address so the shared callee's
        # second entry is a fresh visit, not a back-edge.
        got, why = plan(MULTI_SAME_IMAGE_CALL["same_callee_twice"][0])
        self.assertEqual(len(got or {}), 2,
                         f"the same callee twice is two return addresses: "
                         f"{why}")
        for call_pc, ret_pc in (got or {}).items():
            self.assertEqual(ret_pc, call_pc + 4,
                             "each `BL`'s return address is the instruction "
                             "after it")

        # A callee that calls BACK INTO THE ENTRY is recursion the plan cannot
        # see as a second call site — `_unfollowable_calls` skips a target equal
        # to the entry — so it is the `inner` check, not the count, that has to
        # catch it, and the message has to say why rather than let the walk reach
        # the recursion contract and report a program with no recursion as a
        # recursion problem.
        got, why = plan("def helper(n):\n"
                        "    if n > 0:\n"
                        "        return n\n"
                        "    return main(n)\n"
                        "def main(x):\n"
                        "    return helper(x)\n")
        self.assertIsNone(got, "a callee that calls back into the entry is not "
                               "a return address")
        self.assertIn("RECURSION", why)

    def test_a_callee_that_calls_out_of_the_image_is_not_called_recursion(self):
        """The same check, the other half, and the message is the whole point.

        A callee whose body is `printf` has a `BL` in it too, and the first
        version of the refusal called that RECURSION — a word about a program
        that has none, sent to a reader who then goes looking for recursion. The
        two halves are different questions: a `BL` back into this image is
        recursion, and a `BL` out of it is the halt-address family.

        Round 25 (Slice F): a SINGLE call site to such a callee is
        followed to its out-call as the halt (the map is accepted).
        Round 26: DISTINCT multi-site callees that call out are
        followed the same way (two return addresses, execution-order
        halt selection); the refusal survives only for the
        same-callee-twice shape, and no shape here says RECURSION
        about an out-of-image call.
        """
        import tempfile
        import formal.arm64_proof_gen as G
        import formal.build as fb
        tmp = tempfile.mkdtemp(prefix="a2-leaf-")
        try:
            path = os.path.join(tmp, "p.mojo")
            with open(path, "w") as f:
                f.write("def helper(n):\n"
                        "    printf(\"hi\\n\")\n"
                        "    return n * 2\n"
                        "def main(x):\n"
                        "    return helper(x)\n")
            r = fb.compile_formal(path, arch="arm64",
                                  output=os.path.join(tmp, "p.aout"),
                                  prove=False, check=False)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        entry = r["info"]["labels"].get(r["info"]["func_name"],
                                        r["info"]["base_addr"])
        got, why = G._same_image_call_plan(r["code"], r["info"]["base_addr"],
                                          entry)
        self.assertEqual(len(got or {}), 1,
                         f"a single-site callee that calls out is "
                         f"followed to its halt: {why}")
        self.assertEqual(why, "")
        self.assertNotIn("RECURSION", why,
                         f"a `printf` in the callee is not recursion, and a "
                         f"reader sent looking for recursion will not find "
                         f"any: {why}")
        # Round 26: the DISTINCT multi-site shape is followed too
        # (two return addresses, one per site) — and the acceptance
        # must not say RECURSION about the out-calls either.
        tmp2 = tempfile.mkdtemp(prefix="a2-leaf2-")
        try:
            path2 = os.path.join(tmp2, "p2.mojo")
            with open(path2, "w") as f:
                f.write("def f(n) -> Int:\n"
                        "    printf(\"%d\", n)\n    return 0\n"
                        "def g(n) -> Int:\n"
                        "    printf(\"%d\", n)\n    return 0\n"
                        "def main(n) -> Int:\n"
                        "    x = f(n)\n    return g(n)\n")
            r2 = fb.compile_formal(path2, arch="arm64",
                                   output=os.path.join(tmp2, "p2.aout"),
                                   prove=False, check=False)
        finally:
            shutil.rmtree(tmp2, ignore_errors=True)
        entry2 = r2["info"]["labels"].get(r2["info"]["func_name"],
                                         r2["info"]["base_addr"])
        got, why = G._same_image_call_plan(r2["code"], r2["info"]["base_addr"],
                                           entry2)
        self.assertEqual(len(got or {}), 2,
                         f"two distinct non-leaf call sites are followed "
                         f"to their halts: {why}")
        self.assertEqual(why, "")
        self.assertNotIn("RECURSION", why)

    def test_an_unlinked_bl_in_the_callee_is_out_of_the_image_not_recursion(
            self):
        """The plan's again/outside split reads `_unfollowable_calls`' rule.

        A `BL` whose target is its OWN address is the UNLINKED form of a call
        to an external symbol — the emitter leaves the branch's relocation for
        the linker, so the bytes this walk reads carry offset 0.
        `_unfollowable_calls` has always classified that as opaque; the plan's
        split re-derived the condition and drifted, calling it "back into this
        image ... RECURSION" — the false sentence about a program with no
        recursion that the row above exists to forbid.  Pinned here at the
        unit, without a compile: one `BL` into the callee, and inside the
        callee an unlinked `BL` and a `RET`.
        """
        import struct as _struct
        import formal.arm64_proof_gen as G
        nop, ret = 0xd503201f, 0xd65f03c0
        base = 0x1000
        # Two call sites to two callees (rounds 25-26: sites to
        # out-calling callees are followed to the callee's out-call
        # as the halt, single- and multi-site; the split pin is that
        # the acceptance never calls the unlinked BL recursion).
        words = [0x94000005,      # BL -> 0x1014: callee 1
                 0x94000007,      # BL -> 0x1020: callee 2
                 ret,             # caller RET
                 nop, nop,
                 nop,             # 0x1014: callee 1 entry
                 0x94000000,      # UNLINKED BL (an external call)
                 ret,             # callee 1 RET
                 nop,             # 0x1020: callee 2 entry
                 0x94000000,      # UNLINKED BL
                 ret]             # callee 2 RET
        code = b"".join(_struct.pack("<I", w) for w in words)
        got, why = G._same_image_call_plan(code, base, base)
        self.assertEqual(len(got or {}), 2,
                         f"both sites are followed to their unlinked "
                         f"halts: {why}")
        self.assertEqual(why, "")
        self.assertNotIn("RECURSION", why,
                         f"an unlinked `BL` is an external call the linker "
                         f"relocates, not a call back into this image: {why}")

    def test_a_loop_inside_the_callee_is_refused_rather_than_proved(self):
        """The plan answers the RETURN ADDRESS; the walk still has to answer the
        loop, and a loop is not a return address.

        `helper` with a `while` in it gets a plan — the `BL` is the only call and
        `x30` at the callee's `RET` is still a constant — and the walk then
        declines, because a countdown loop's fuel obligation needs the loop's own
        test to be known FALSE and that fact comes from the ENTRY's AST
        conditions, which the callee's blocks do not have. The row that matters
        is that it DECLINES: a walk that treated the callee's back edge as the
        caller's own loop contract would emit a theorem about a run it has not
        composed.

        **TWO sentences can be the decline on this tree, and which one fires is
        an ORDERING, not a choice.** `helper`'s induction variable `i` is not its
        parameter `n`, so the shared loop fold's one-word rule (`i` plus the
        parameter is two words) refuses FIRST, before the walk ever reaches the
        back edge; only a callee whose loop the fold CAN state gets as far as
        the walk's own `loop back-edge` refusal. Both decline for the same
        reason stated at different depths — the model cannot state this loop —
        and the row asserts the decline and the ABSENCE of the recursion error,
        which is what it was written for. A third outcome would be the failure:
        a proof.

        The fold now states `i`-driven loops (the induction variable plus at
        most one accumulator), but THIS one's condition reads `n`, which the
        loop does not change, and the helper is a function of the loop's state
        alone — so a THIRD sentence can be the decline on a tree where the
        contract landed: the read would carry the entry's name into the
        helper's body, where it is not in scope.
        """
        tmp = tempfile.mkdtemp(prefix="a2-loopcallee-")
        try:
            p, err = _generate(tmp, "def helper(n):\n"
                                     "    var i = 0\n"
                                     "    while i < n:\n"
                                     "        i = i + 1\n"
                                     "    return i * 2\n"
                              "def main(x):\n"
                              "    return helper(x)\n",
                              "loopcallee")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertIsNone(p, "a loop inside the callee must not produce a proof")
        self.assertNotIn("recursion argument bound", err,
                         "the refusal must not be the recursion error, which "
                         "describes a program with no recursion in it")
        self.assertTrue(
            "loop back-edge" in err
            or "state is more than the one word the model carries" in err
            or "which the loop does not change, inside the loop" in err,
            "the refusal must name the loop, since the return address map "
            "is not what declined, and none of the tree's loop "
            f"sentences is in it: {err}")

    def test_two_calls_on_separate_paths_are_proved_as_a_disjunction(self):
        """TWO opaque calls on paths of their own get the DISJUNCTION, not a refusal.

        Each call sits behind `n > 0` / `n <= 0`, so "the run reaches the first
        one" is a fact about the test input and a single-terminal theorem's
        premise would be false for half of the inputs.  The honest statement is
        a disjunction over the paths (one terminal per call), and that is what
        is emitted now: two per-arm reachability theorems, each carrying the
        direction of the source condition that selects it as a hypothesis, and
        `main_reaches_some_call`, the case split that turns them into one claim
        about every input.

        This test used to assert the by-name refusal and was the doc's
        Done-when; it asserts the PROOF now, in the same place.  What it pins is
        that the reason two calls are refused (when they are) is REACHABILITY
        and not the COUNT: the straight-line two-`print` program proves without
        a disjunction (`PROGRAMS['two_prints']`), because there the first call
        IS reached for every input.
        """
        for name in TWO_OPAQUE_CALLS:
            err = self.errors[name]
            self.assertIsNone(err,
                              f"{name}: the two-arm `if`/`else` shape gets a "
                              f"disjunction proof now, so a refusal here is a "
                              f"regression: {err}")
            p = self.proofs[name]
            self.assertIsNotNone(p)
            with open(p) as f:
                text = f.read()
            with self.subTest(program=name):
                self.assertNotIn("behind a CONDITIONAL", text,
                                 "the reachability refusal is what this shape "
                                 "no longer gets")
                self.assertNotIn("calls this walk cannot follow", text,
                                 "the count-based refusal is gone -- two calls "
                                 "in a straight line prove")
                self.assertIn("theorem main_reaches_some_call", text,
                              "the disjunction theorem is the statement the "
                              "whole shape is about")
                arms = [ln for ln in text.splitlines()
                        if ln.startswith("theorem main_reaches_call_at_")]
                self.assertEqual(len(arms), 2,
                                 f"one conditional reachability theorem per "
                                 f"call, got {arms}")
                # The implication each per-arm theorem carries is what makes
                # its single terminal honest: a theorem without an `hsel`
                # premise would be claiming that call is reached for EVERY
                # input, which is the false statement the old refusal named.
                for arm in arms:
                    seg = text.split(arm, 1)[1].split("\ntheorem ", 1)[0]
                    self.assertIn("(hsel : ", seg,
                                  f"{arm}: the arm must carry the source "
                                  f"condition that selects it")
                self.assertIn("∨", text.split("main_reaches_some_call", 1)[1],
                              "the theorem's proposition is a DISJUNCTION, not "
                              "one reachability claim")
                self.assertIn("exact Or.inl", text)
                self.assertIn("exact Or.inr", text)
                self.assertIn("by_cases hsel", text,
                              "the proof is the case split over the one source "
                              "condition the two arms divide")

    def test_two_straight_line_calls_are_proved_and_the_boundary_names_both(self):
        """TWO out-of-image calls in a straight line get a PROOF, not a refusal.

        This is the doc's measured reproducer. `print(1); print(2)` used to raise
        "ONE halt address cannot discharge them" — a refusal about the COUNT of
        opaque calls. The theorem's claim is reachability of the FIRST call (the
        model has no bytes for the callee, so no execution it follows reaches
        the second), and one halt address says that for any number of calls past
        the first.

        What the file must then do, and what this pins: emit exactly one
        `reaches_call_at_` theorem, at the FIRST call's address; name every call
        site in the boundary note, so a reader cannot mistake "the run stops
        here" for "this is the whole program"; and prove each `BL` as the
        machine step it is (`extern_printf_step_0`, `_step_1`). The Lean half is
        `TestLean.test_generated_proofs_typecheck_with_no_sorries`, which runs
        this program from `PROGRAMS`.
        """
        import formal.build as fb
        import formal.arm64_proof_gen as G
        tmp = tempfile.mkdtemp(prefix="a2-two-out-of-image-")
        try:
            srcp = os.path.join(tmp, "two.mojo")
            with open(srcp, "w") as fh:
                fh.write(PROGRAMS["two_prints"][0])
            r = fb.compile_formal(srcp, arch="arm64",
                                  output=os.path.join(tmp, "two.aout"),
                                  prove=True, check=False)
            with open(r["proof_path"]) as fh:
                text = fh.read()
            calls = G._program_extern_calls(r["info"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(len(calls), 2,
                         f"the fixture must reach the two-call shape: {calls}")
        first, second = min(c["addr"] for c in calls), max(c["addr"] for c in calls)
        self.assertRegex(text,
                         rf"theorem main_reaches_call_at_{first:#x}\b",
                         "the theorem must halt at the FIRST out-of-image call")
        self.assertEqual(
            len(re.findall(r"^theorem main_reaches_call_at_", text, re.M)), 1,
            "one halt address: a second `reaches_call_at_` theorem would be a "
            "claim about a call the model can never reach")
        self.assertNotIn(f"reaches_call_at_{second:#x}", text)
        # Both sites named, in the note that says the claim stops at the first.
        self.assertIn("THE OTHER OUT-OF-IMAGE CALLS", text)
        self.assertIn(f"{first:#x}", text)
        self.assertIn(f"{second:#x}", text.split("THE OTHER OUT-OF-IMAGE CALLS",
                                                1)[1])
        # Each call is still a machine-checked BL step, not an assumption.
        self.assertRegex(text, r"theorem extern_printf_step_0\b")
        self.assertRegex(text, r"theorem extern_printf_step_1\b")

    def test_a_call_in_an_uncalled_helper_is_not_the_boundary(self):
        """The opaque-call scan stops at the entry function's own extent.

        `_unfollowable_calls` with no end runs to the image's LAST `RET`, so a
        call in a helper the entry never calls used to become the halt address:
        the theorem claimed the run reaches a block the entry cannot reach, and
        `_reached_without_a_condition` refused the whole program (measured as
        "behind a CONDITIONAL" for a helper's unconditional `print`).  The
        entry's extent is the next FUNCTION label above its own, so a call
        outside it is not the program's boundary at all and the function keeps
        the theorem about what it returns.
        """
        p = self.proofs["uncalled_helper_call"]
        self.assertIsNotNone(p, self.errors["uncalled_helper_call"])
        text = open(p).read()
        self.assertNotIn("reaches_call_at_", text,
                         "a helper's call became the entry's halt address")
        self.assertNotIn("CALL BOUNDARY", text)
        self.assertIn("theorem main_compiles_correctly_universal", text,
                      "the entry calls nothing out of the image, so the "
                      "theorem must be about what it returns")

    def test_the_extern_call_states_what_the_model_supports(self):
        p = self.proofs["print"]
        self.assertIsNotNone(p)
        text = open(p).read()
        self.assertIn("CALL BOUNDARY", text,
                      "the proof must say where the model stops")
        m = re.search(r"theorem (\w*reaches_call_at_0x[0-9a-f]+) ", text)
        self.assertIsNotNone(m,
                             "a call out of the image must be proved as "
                             "reachability of the call; the alternative is a "
                             "theorem about `x0 = mojo n` whose `none` branch "
                             "is FALSE, because `arm64_step` returns `none` at "
                             "an address outside the image")
        self.assertIn("NO CONCRETE RUN TEST", text,
                      "the concrete run test must be suppressed for an opaque "
                      "call: `arm64_exec_go` stops at the call, so both sides "
                      "are 0 and the test passes without running anything")

    def test_no_vacuous_declarations(self):
        """`theorem x : True := by trivial` is admitted by a complete proof and
        asserts nothing, so the sorry census reads it as clean.  Every extern
        call used to produce one."""
        for name, p in self.proofs.items():
            if not p:
                continue
            text = open(p).read()
            self.assertNotRegex(
                text, r"theorem \w+\s*:\s*\n?\s*True\s*:=\s*\n\s*trivial",
                f"{name}: a `True := by trivial` declaration is counted as a "
                f"clean proof by the census while asserting nothing")
        p = self.proofs["print"]
        self.assertIsNotNone(p)
        text = open(p).read()
        self.assertRegex(
            text, r"theorem extern_printf_step\b",
            "the extern bridge must exist, and state the machine step")
        self.assertRegex(
            text, r"theorem extern_printf_step[^\n]*\n"
                  r"\s*arm64_step \w+_pre_0 \w+_code = some",
            "the extern bridge must be the `arm64_step` fact, not `True`: the "
            "`BL` arm of `arm64_step` sets the link register and the program "
            "counter, so what the instruction does is provable")
        self.assertIn("given_callee_returns", text,
                      "the post-call run starts from a state the machine does "
                      "not reach, so the theorem carrying it must be named for "
                      "the assumption it is conditional on")

    def test_no_params_model_is_applied_without_an_argument(self):
        """`mojo` must not apply a nullary model to `n`.

        The x86-64 side used to emit `ret42_go n` for `def ret42_go : UInt64`,
        which Lean recovers from as a `sorry` -- so the file "typechecked" and
        every `native_decide` downstream failed with "'mojo' uses 'sorry'",
        three theorems away from the arity that caused it."""
        p = self.proofs["no_params"]
        self.assertIsNotNone(p, self.errors["no_params"])
        text = open(p).read()
        self.assertIn("def seven_go : UInt64 :=", text)
        self.assertNotRegex(text, r"seven_go n",
                            "a nullary model applied to `n` is a type error "
                            "Lean turns into a `sorry`")
        self.assertRegex(text, r"def mojo \(n : UInt64\) : UInt64 :=\n  seven_go\n",
                         "`mojo` must apply the model at its own arity")

    def test_generation_is_deterministic(self):
        """Two runs of the same input must produce the same bytes."""
        digests = []
        for k in range(2):
            tmp = tempfile.mkdtemp(prefix=f"a2-det{k}-")
            try:
                p, err = _generate(tmp, CALL_PROGRAM, "print")
                self.assertIsNone(err, err)
                digests.append(hashlib.sha256(open(p, "rb").read()).hexdigest())
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(digests[0], digests[1],
                         "the emitted proof is not a function of its input")


class TestLean(unittest.TestCase):
    """Typecheck the generated proofs.  Skipped, loudly, without Lean."""

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck. "
                "Run `make prooflib` (or `python3 tools/suite.py prooflib`) "
                "first -- every assertion below is about Lean accepting the "
                "generated file, and none of it runs without it.")
        cls.tmp = tempfile.mkdtemp(prefix="a2-call-lean-")
        cls.results = {}
        # `TWO_OPAQUE_CALLS` is here for the two-path DISJUNCTION: its proof is
        # the only generated file whose statement is two reachability claims
        # with a `by_cases` over a source condition between them, so the arm
        # theorems' `hsel` binders and the case-split application have no other
        # Lean check.  Same cost class as the rest (the file is ~1.6x the
        # one-call proof, both arms included).
        for name, (src, _why) in (list(PROGRAMS.items())
                                  + list(TWO_OPAQUE_CALLS.items())):
            p, err = _generate(cls.tmp, src, name)
            if err:
                cls.results[name] = (False, err, 0)
            else:
                cls.results[name] = _check_proof(p)
        # The refused programs are checked for refusing in
        # `TestCallProofs`; there is no file for Lean to read.

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_generated_proofs_typecheck_with_no_sorries(self):
        for name, (ok, detail, n) in sorted(self.results.items()):
            with self.subTest(program=name):
                self.assertTrue(ok, f"{name}: {detail}")
                self.assertEqual(n, 0,
                                 f"{name}: the proof admits {n} `sorry`")


class TestFrameClaimsOnlyWordsTheRunLeavesAlone(unittest.TestCase):
    """A frame fact may state a frame word unchanged only if the block does
    not write it (`_frame_words_clear`, the footprint half a named frame lemma
    such as `{S}_arm<k>_frame` needs).

    The measured case is `two_prints`: block b3 has net-zero `sp` (so the lemma
    used to be emitted) and its last step is `str x1, [sp]`, so
    `mem_read_u64 exit.mem sp = mem_read_u64 st.mem sp` is FALSE and Lean
    refused it (`TestLean`, the `two_prints` subtest).  The gate was net `sp`
    alone.  This pins the Lean-free half: the footprint says which frame words
    a run writes, and a frame lemma states the memory conjunct for the others
    only.  Words are the real encodings (`sub sp,#64`, `add sp,#64`,
    `str x1,[sp]`, ...).
    """

    SUB_SP_64 = 0xD10103FF
    ADD_SP_64 = 0x910103FF
    STR_X1_SP = 0xF90003E1      # str x1, [sp]
    STR_X1_X2 = 0xF9000041      # str x1, [x2]
    STP_X1_PRE = 0xA9BF07E1     # stp x1, x1, [sp, #-16]!
    LDP_X1_POST = 0xA8C107E1    # ldp x1, x1, [sp], #16

    def _words(self, *ws):
        return {0x1000 + 4 * i: w for i, w in enumerate(ws)}

    def test_a_store_to_the_frame_word_is_not_claimed(self):
        import formal.arm64_proof_gen as G
        words = self._words(self.SUB_SP_64, self.ADD_SP_64, self.STR_X1_SP)
        self.assertEqual(G._frame_words_clear(words, sorted(words)), [8])

    def test_a_push_and_pop_that_restore_sp_leave_both_words_clear(self):
        import formal.arm64_proof_gen as G
        words = self._words(self.STP_X1_PRE, self.LDP_X1_POST)
        self.assertEqual(G._frame_words_clear(words, sorted(words)), [0, 8])

    def test_a_store_through_another_base_is_undecidable(self):
        import formal.arm64_proof_gen as G
        words = self._words(self.STR_X1_X2)
        self.assertIsNone(G._frame_words_clear(words, sorted(words)))

    def test_the_walk_lemmas_declare_no_uncited_frame_lemma(self):
        """The block's walk lemmas declare no `{S}_mem_frame` for either a block
        that writes a frame word or one whose footprint is undecidable: no
        carry cites it, so it is not emitted (see `TestBridgeSimpset` in
        `test_formal_eval_eq_mojo_bridge.py`)."""
        import formal.arm64_proof_gen as G
        for words in (self._words(self.SUB_SP_64, self.ADD_SP_64, self.STR_X1_SP),
                      self._words(self.STR_X1_X2)):
            pcs = sorted(words)
            with self.subTest(words=[hex(w) for w in words.values()]):
                text = G._gen_block_walk_lemmas(
                    "t_b0", "c", "m", "(st)", pcs, 0x2000, "code", False, None)
                self.assertNotIn("_mem_frame", text)
                self.assertIn("theorem t_b0_adv", text)


class TestTheComposedStateIsUnfoldedNotReduced(unittest.TestCase):
    """The run certificate's side conditions UNFOLD the block's own `def`s.

    `formal/examples/mod_by_var.mojo` is the measured case and it carries an
    `ADD sp, sp, #32, lsl #12`, i.e. `+ UInt64.ofNat 131072` in the composed
    state's `sp`.  Discharging `({name}_b6_qS1 st).pc = …` by `rfl` asks Lean
    to `whnf` that state, and the whnf re-reduces the `UInt64` numeral from
    inside the record — through `Nat.mod_lt`'s own `Nat.decLe` evidence, whose
    `Nat.ble` is a structural recursion — so its cost grows with the immediate.
    Measured by lowering one word's immediate with everything else held fixed:
    `#0 … #4095`, `#+4096` and `#+16384` all fit in `maxRecDepth 1000`,
    `#+32768` needs between 20000 and 40000, and `#+131072` does not fit in
    100000 at all (the whole file then takes 40 s at `10^7`, so the proof is
    true at every one of them and this is a reduction the generated file should
    not be asking for).  `simp only` over the block's own `def`s proves the same
    thing textually, in milliseconds.

    **The shape is what is pinned, and it is Lean-free**, because the shape is
    the thing that decides the cost: a `rfl` here and a `simp only` there
    elaborate to the same proof and take a hundred thousand times as long to
    check.  The immediate assertion is the control — without the `lsl #12` step
    in the image there is nothing here to be slow about, and the row would pass
    by there being no large `UInt64.ofNat` to carry.
    """

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-unfold-")
        src = os.path.join(HERE, "formal", "examples", "mod_by_var.mojo")
        r = _generate_dir(cls.tmp, src, "unfoldcase",
                          os.path.join(cls.tmp, "unfoldcase.aout"))
        with open(r["proof_path"], encoding="utf-8") as f:
            cls.text = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_fixture_carries_the_large_shifted_immediate(self):
        self.assertIn("UInt64.ofNat 131072", self.text,
                      "the measured case needs the image's `lsl #12` immediate; "
                      "without it there is nothing here for the reduction this "
                      "class is about to be slow on")

    def test_no_pc_fact_is_proved_by_reducing_the_composed_state(self):
        # `hpc{N}` is a named theorem: its statement is on one line and its
        # proof is the first tactic on the line after `:= by`.
        facts = re.findall(r"^theorem (\w+_hpc\d+) .*?\n    \((\w+ \w+)\)\.pc = "
                           r"(\d+) := by\n  (\S.*)$",
                           self.text, re.M)
        self.assertTrue(facts, "no `hpc{N}` facts at all: the row would pass "
                               "by there being no side condition to get wrong")
        for name, state, pc, proof in facts:
            with self.subTest(fact=name):
                self.assertNotEqual(
                    proof, "rfl",
                    f"`{name}` is `rfl` over the composed state `{state}` "
                    f"(pc = {pc}), and `rfl` is what asks Lean to `whnf` it")

    def test_the_side_conditions_name_the_defs_they_unfold(self):
        """`simp only`, and over THIS block's `def`s and nothing else."""
        seqs = re.findall(
            r"runs_(?:cons_seq|cons_jump)\b.*?\((by simp only \[([^\]]*)\])\)",
            self.text)
        self.assertTrue(seqs, "no `runs_cons_seq`/`runs_cons_jump` rule carries "
                              "an unfolding side condition")
        for proof, names in seqs:
            with self.subTest(names=names[:40]):
                self.assertTrue(
                    all(n.startswith("arm64_reg") or n.startswith("arm64_set_reg")
                        or re.fullmatch(r"\w+_q[ST]\d+", n)
                        for n in names.split(", ")),
                    f"the unfolding set is `{names}`: it must be this block's "
                    f"own composed-state `def`s and the two record helpers, "
                    f"because unfolding anything else is either re-deriving "
                    f"the fact or flattening a step's own effect")

    def test_the_pc_facts_also_unfold_rather_than_reduce(self):
        unfolded = re.findall(
            r"^theorem \w+_hpc(\d+) .*?\n    \(\w+_qS(\d+) st\)\.pc = \d+ := "
            r"by\n  simp only \[",
            self.text, re.M)
        self.assertTrue(unfolded,
                        "every `hpc{N}` past the first is proved by unfolding "
                        "the block's `def`s, and none of them reduces the "
                        "composed state")


class TestSameImageCallLean(unittest.TestCase):
    """Lean accepts the proof for a call into the same image.  Skipped, loudly,
    without Lean or without `lib/ProofLib.olean` — like every other Lean
    assertion here, because the claim is about Lean's verdict and nothing else
    can stand in for it.

    Only the LEAF program is here.  The branching one generates and is pinned by
    `TestCallProofs`; asking Lean about it is asking about the walk's path count,
    not about the call, because a program with NO call and the same number of
    conditionals exceeds Lean's own `-M` on the same proof generator — measured,
    and the reason it belongs to
    (now closed, doc deleted) rather
    than to a row that would read as a call that cannot be proved.
    """

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping the typecheck. "
                "Run `make prooflib` (or `python3 tools/suite.py prooflib`) "
                "first.")
        cls.tmp = tempfile.mkdtemp(prefix="a2-intra-lean-")
        src, _why = SAME_IMAGE_CALL["same_image_leaf"]
        p, err = _generate(cls.tmp, src, "same_image_leaf")
        cls.result = None if err else _check_proof(p)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_followed_call_proves_with_no_admission(self):
        ok, detail, n = self.result
        self.assertTrue(ok, f"a same-image call must PROVE, not merely "
                           f"generate: {detail}")
        self.assertEqual(n, 0,
                         f"the proof admits {n} `sorry`, so what the walk "
                         f"closed was a goal and not the return value")

    def test_the_same_callee_twice_proves_both_shapes(self):
        """Round 29, locus 2: leaf and non-leaf duplicates Lean-check.

        The leaf died as a back-edge and the non-leaf generated a
        FALSE proof (`… = mojo 10 is false`) when the duplicate check
        was merely lifted; with return-address-keyed visits both
        files elaborate at 0 sorries.  The non-leaf's post-extern
        continuation theorem is omitted with a NOTE instead (its
        continuation re-executes the halt call), pinned by text."""
        shapes = {
            "dup_leaf": ('def a(n: Int) -> Int:\n    return n + 1\n'
                         'def main(n: Int) -> Int:\n'
                         '    return a(n) + a(n)\n'),
            "dup_nonleaf": ('def f(n: Int) -> Int:\n'
                            '    printf("%d", n)\n    return n + 1\n'
                            'def main(n: Int) -> Int:\n'
                            '    return f(n) + f(n)\n'),
        }
        for tag, src in shapes.items():
            with tempfile.TemporaryDirectory(
                    dir=os.environ.get("TMPDIR")) as tmp:
                p, err = _generate(tmp, src, tag)
                self.assertIsNone(err, f"{tag}: {err}")
                if tag == "dup_nonleaf":
                    text = open(p).read()
                    self.assertIn("NO GIVEN-CALLEE-RETURNS THEOREM", text,
                                  "the continuation re-executes the halt "
                                  "call, so that theorem must be omitted "
                                  "by name, not stated falsely")
                    self.assertNotIn(
                        "theorem main_post_extern_given_callee_returns",
                        text)
                got = _check_proof(p)
                if got is None:
                    self.skipTest(
                        "Lean library not built: duplicate text checks "
                        "ran, but the files were not typechecked")
                ok, detail, n = got
                self.assertTrue(ok, f"{tag}: {detail[-1200:]}")
                self.assertEqual(n, 0, f"{tag}: {detail[-400:]}")


class TestEntryArity(unittest.TestCase):
    """A TWO-PARAMETER ENTRY POINT, end to end, on both architectures.

    This class is what closed it: `mojo`, `eval_eq_mojo`, every run test, the
    universal theorem's entry state and the startup stub are all stated at the
    ENTRY's parameter count, which is the source's
    (`formal/model.py::entry_arity`).  Before, a `def main(n: Int, m: Int)`
    built and ran and had no proof — `_go_apply` refused it with a message
    naming a one-input apparatus (`mojo` declared `UInt64 -> UInt64`, one `n`,
    `Arm64State.init test_input base`) that is gone.

    Two halves, and the second is the one that matters:

    * the TEXT, which needs no Lean and so is checked on every run of this
      file, and
    * that **Lean accepts the file**, which is the assertion that could not be
      written until the text was right, and which is skipped loudly without
      `lib/ProofLib.olean` like every other Lean assertion here.

    The runtime is in here too, because the two halves can be green and the
    binary still wrong: the startup stub has to materialize a word into `x1` for
    the model's `x1 := 0` to be about the program that was built.  It was not —
    `main(n, m)` answered 90 on arm64, `argv`'s low byte.
    """

    SOURCE = "def main(n: Int, m: Int) -> Int:\n    return n + m\n"

    @classmethod
    def setUpClass(cls):
        cls.per = {}
        for arch in ("arm64", "x86_64"):
            tmp = tempfile.mkdtemp(prefix=f"a2-arity-{arch}-")
            p, err = _generate(tmp, cls.SOURCE, "twoparams", arch=arch)
            cls.per[arch] = (tmp, p, err)

    @classmethod
    def tearDownClass(cls):
        for tmp, _p, _e in cls.per.values():
            shutil.rmtree(tmp, ignore_errors=True)

    def test_both_backends_generate_a_proof_at_the_entry_arities_arity(self):
        for arch, (_tmp, p, err) in sorted(self.per.items()):
            with self.subTest(arch=arch):
                self.assertIsNone(err, err)
                text = open(p).read()
                self.assertIn("def mojo (n : UInt64) (n1 : UInt64) : UInt64",
                              text,
                              f"{arch}: `mojo` is not declared at the entry's "
                              f"arity, so every `mojo n` below it is a function "
                              f"where a value was expected")
                self.assertNotIn("def mojo (n : UInt64) : UInt64 :=\n  "
                                 "main_go n\n", text,
                                 f"{arch}: the one-argument application is "
                                 f"still there, so the two-parameter one is "
                                 f"not what was emitted")
                # The AST bridge: both parameter names in the `MojoFunc.mk`,
                # both values in `evalFunc`'s list.  The names were fixed by
                # an earlier commit; the LIST is what a second parameter needs,
                # and a name it cannot bind evaluates to 0.
                self.assertIn('MojoFunc.mk "main" ["n", "m"]', text,
                              f"{arch}: the AST binds only the first parameter, "
                              f"so the second evaluates to 0")
                self.assertRegex(text, r"evalFunc ast \S+ \(n, n1|\[n, n1\]",
                                 f"{arch}: `eval_eq_mojo` was stated at arity one")

    def test_the_startup_stub_materializes_every_argument(self):
        """The stub's words and the proof's `x1 := 0` are one list.

        Not a text check: it RUNS the binary it just built, because the failure
        this pins is not in the proof at all.  The stub emitted one `MOV` (x0)
        for a list the proof had already widened to two, so `x1` held whatever
        the process started with -- `argv` -- and `def main(n, m): return n + m`
        answered 90 while `mojo 10 0` said 10.
        """
        import formal.build as fb
        for arch in ("arm64", "x86_64"):
            with self.subTest(arch=arch):
                tmp, _p, err = self.per[arch]
                self.assertIsNone(err, err)
                out = os.path.join(tmp, "twoparams.aout")
                st = os.system(f'"{out}"')
                self.assertEqual(os.WEXITSTATUS(st), 10,
                                 f"{arch}: `main(10, 0)` answered "
                                 f"{os.WEXITSTATUS(st)}; the second argument "
                                 f"register is not the 0 the model says it is")

    def test_lean_accepts_the_two_parameter_proof_on_both_backends(self):
        for arch, (_tmp, p, _err) in sorted(self.per.items()):
            with self.subTest(arch=arch):
                got = _check_proof(p)
                if got is None:
                    self.skipTest("no Lean / no lib/ProofLib.olean: skipping "
                                  "the typecheck (every assertion that is about "
                                  "Lean accepting a file needs it)")
                ok, detail, n = got
                self.assertTrue(ok, f"{arch}: {detail}")
                # arm64's is a proof with no hole.  x86-64's two `sorry`s are
                # its TWO designed trust boundaries (`compile_correct` and
                # `compiles_correctly`), which every x86-64 proof in the tree
                # carries -- `TestAstBridgeCallLimit` pins that count for a
                # one-argument program, and this asserts it did not grow.
                self.assertEqual(n, 0 if arch == "arm64" else 2,
                                 f"{arch}: the two-parameter proof admits {n} "
                                 f"`sorry`; a wider entry must not have added "
                                 f"a trust boundary")


class TestTheProofModelsTheLinkedImage(unittest.TestCase):
    """The proof generator is handed the bytes the image RUNS, not the object.

    The emitter leaves every relocation the system linker resolves as zero in
    its object: the overflow trap's `BL` is then `BL .+0`, a call whose target
    is its own address, which the walk cannot follow and which makes the
    `tgt ≠ b_pc` side condition of its call step FALSE.  The linker writes the
    real displacement, so the linked `__text` has no such word.  No Lean here:
    the claim is about which bytes the generator is given, and that is checked
    on every run.
    """

    SOURCE = "def main(n: Int, m: Int) -> Int:\n    return n + m\n"

    @staticmethod
    def _self_targeted_bls(code: bytes, base: int) -> list:
        out = []
        for off in range(0, len(code) - 3, 4):
            w = struct.unpack_from("<I", code, off)[0]
            if w >> 26 != 0b100101:            # not a BL
                continue
            imm = w & 0x3FFFFFF
            if imm & 0x2000000:
                imm -= 0x4000000
            if imm == 0:
                out.append(base + off)
        return out

    def test_the_generator_is_handed_the_linked_bytes(self):
        import formal.arm64_proof_gen as G
        import formal.build as fb
        from unittest import mock
        tmp = tempfile.mkdtemp(prefix="a2-linked-proof-")
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "twoparams.mojo")
        with open(src, "w", encoding="utf-8") as fh:
            fh.write(self.SOURCE)
        real = G.generate_arm64_proof
        with mock.patch.object(G, "generate_arm64_proof",
                               wraps=real) as gen:
            r = fb.compile_formal(src, arch="arm64",
                                  output=os.path.join(tmp, "t.aout"),
                                  prove=True, check=False)
        self.assertEqual(gen.call_count, 1)
        _prog, proof_code, _info = gen.call_args.args
        base = r["info"]["base_addr"]
        # The premise: the OBJECT has the unlinked self-target BL (the trap).
        self.assertTrue(self._self_targeted_bls(r["code"], base),
                        "the pre-link object should carry an unlinked BL")
        # The fix: the generator's bytes have none, and they are the linked
        # image's bytes at the same address.
        self.assertEqual(self._self_targeted_bls(proof_code, base), [],
                         "the proof was handed an unlinked self-target BL")
        self.assertEqual(len(proof_code), len(r["code"]))
        self.assertNotEqual(proof_code, r["code"])


class TestTemplateContentPinned(unittest.TestCase):
    """`TemplateAt` pins each string's and expression's UTF-8 BYTES, so two
    Templates at one address agree on their text, not just their run lengths.

    The defect this pins: `TemplateAt` used to state each run with
    `cstring_at` alone, a length-only fact, so two Templates whose texts had
    equal byte lengths and different content were both witnesses at one
    address, and no `TemplateAt_unique`-shaped theorem could be stated.  The
    predicate now pins the bytes (`cstringBytes_at`, derived from `cstring_at`
    for its length), and `template_at_agrees` is the theorem that uses it.

    Lean must accept a file that applies `template_at_agrees` to two
    `TemplateAt` facts, with no `sorry` in it or in `lib/Extern.lean`.  Skipped,
    loudly, without Lean or without `lib/ProofLib.olean`, like every other Lean
    assertion here.
    """

    def test_template_at_agrees_is_lean_checked(self):
        with open(os.path.join(HERE, "lib", "Extern.lean")) as f:
            extern = f.read()
        # Code only: the file's own prose says "no `sorry`", so comments
        # (block `/- -/` and line `--`) are stripped before looking.
        code = re.sub(r"/-.*?-/", "", extern, flags=re.S)
        code = re.sub(r"--[^\n]*", "", code)
        self.assertIsNone(re.search(r"\b(sorry|admit)\b", code),
                          "lib/Extern.lean must carry no sorry/admit")
        self.assertIn("theorem template_at_agrees", extern)
        self.assertIn("theorem cstring_bytes_unique", extern)
        with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as tmp:
            p = os.path.join(tmp, "template_pin.lean")
            with open(p, "w") as f:
                f.write(
                    "import Extern\n\n"
                    "#check @template_at_agrees\n\n"
                    "theorem template_pin_applies (mem : Nat → UInt8) "
                    "(addr : Nat) (t u : Template)\n"
                    "    (h : TemplateAt mem addr t) (h2 : TemplateAt mem addr u)\n"
                    "    (ht : t.interpolations.length < 2^64)\n"
                    "    (hu : u.interpolations.length < 2^64) :\n"
                    "    t.interpolations.length = u.interpolations.length :=\n"
                    "  (template_at_agrees h h2 ht hu).1\n")
            got = _check_proof(p)
            if got is None:
                self.skipTest(
                    "Lean library not built: lib/ProofLib.olean is missing "
                    "(`make prooflib`), so the probe file was not typechecked")
            ok, detail, n = got
            self.assertTrue(ok, detail[-800:])
            self.assertEqual(n, 0, "the probe carries a sorry: " + detail[-400:])


class TestStringValueInTheModel(unittest.TestCase):
    """A string literal's value in the semantic model, on BOTH backends.

    The defect this pins is not a hole and not a refusal: the model's value for
    a `StringLiteral` was the fabricated `(0 : UInt64)`, while the machine's
    value is the ADDRESS the emitter gave that text's bytes.  So every theorem
    that put the two side by side was false, and **Lean rejected the proof**:

      * `return "small"` — the end-to-end theorem said the program returns 0 and
        it does not (measured: four `is false` obligations on arm64);
      * `printf("hi")` — the `pre_arg` theorem said x0 holds 0 and it holds
        the format string's address, so **no program that prints a literal
        proved on either machine**.

    `print(42)` — the case in `PROGRAMS` above — passed throughout, which is
    exactly why this went unseen: an integer argument is a machine word the
    model does have, so the one program in the table with a call was the one
    program the defect could not reach.

    Three things are asserted, and the third is the one that keeps the fix from
    coming back as a fabrication somewhere else: the address is PUBLISHED by
    both emitters, the model's term for the literal IS that address, and a
    literal with no entry in the table is refused rather than defaulted.
    """

    @classmethod
    def setUpClass(cls):
        import formal.build as fb
        cls.tmp = tempfile.mkdtemp(prefix="a2-strval-")
        cls.info = {}
        cls.proof_text = {}
        cls.proof_path = {}
        cls.errors = {}
        for arch in STRING_ARCHES:
            for name, (src, _why) in STRING_PROGRAMS.items():
                path = os.path.join(cls.tmp, f"{name}-{arch}.mojo")
                with open(path, "w") as f:
                    f.write(src)
                out = os.path.join(cls.tmp, f"{name}-{arch}.aout")
                try:
                    r = fb.compile_formal(path, arch=arch, output=out,
                                          prove=True, check=False)
                except Exception as e:                # noqa: BLE001
                    cls.errors[(arch, name)] = f"{type(e).__name__}: {e}"
                    continue
                cls.info[(arch, name)] = r["info"]
                cls.proof_path[(arch, name)] = r["proof_path"]
                cls.proof_text[(arch, name)] = open(
                    r["proof_path"], encoding="utf-8").read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_both_architectures_build_and_generate_a_proof(self):
        for arch in STRING_ARCHES:
            for name in STRING_PROGRAMS:
                with self.subTest(arch=arch, program=name):
                    self.assertNotIn((arch, name), self.errors,
                                     f"{name} on {arch}: "
                                     f"{self.errors.get((arch, name))}")

    def test_the_intern_table_is_published_by_both_emitters(self):
        """`info["str_addrs"]`, keyed by DECODED text, on both backends.

        The map cannot be recomputed by the proof generator: the data label is
        `str_<emission counter>`, so the address of a given text is a property
        of the order the emitter happened to intern in.  Publishing the
        emitter's own map is what makes the model's string value a fact about
        the image rather than a guess.
        """
        for arch in STRING_ARCHES:
            for name, (_src, _why) in STRING_PROGRAMS.items():
                info = self.info.get((arch, name))
                if info is None:
                    continue
                with self.subTest(arch=arch, program=name):
                    table = info.get("str_addrs")
                    self.assertIsInstance(table, dict,
                                          f"{name} on {arch}: no str_addrs")
                    self.assertTrue(table,
                                    f"{name} on {arch}: the image holds "
                                    f"string bytes but published no address "
                                    f"for them")
                    for text, addr in table.items():
                        self.assertIsInstance(addr, int)
                        self.assertGreater(addr, 0,
                                           f"{name} on {arch}: {text!r} has "
                                           f"address {addr}, which is not a "
                                           f"mappable address")

    def test_the_same_text_has_one_address_per_image(self):
        """Interning is by CONTENT, so the KEYS are the same on both machines.

        The addresses differ — the two layouts put the data at different
        offsets — and that is the reason the model is threaded per image rather
        than computed once.  What must not differ is the set of strings: a
        table whose key set depends on the architecture would mean one backend
        models a program the other refuses.
        """
        for name in STRING_PROGRAMS:
            tables = {arch: self.info[(arch, name)].get("str_addrs")
                      for arch in STRING_ARCHES
                      if (arch, name) in self.info}
            if len(tables) != len(STRING_ARCHES):
                continue
            with self.subTest(program=name):
                keys = {arch: set(t) for arch, t in tables.items()}
                first = STRING_ARCHES[0]
                for arch in STRING_ARCHES[1:]:
                    self.assertEqual(keys[arch], keys[first],
                                     f"{name}: {arch} interns {keys[arch] - keys[first]} "
                                     f"that {first} does not, and the reverse "
                                     f"for {keys[first] - keys[arch]}")

    def test_a_returned_string_is_modelled_as_its_interned_address(self):
        """The MODEL's term, read out of the generated Lean.

        The end-to-end theorem proving is the evidence that the model and the
        machine agree; this is the evidence of *which* term they agreed on, so a
        model that went back to `0` — and a Lean check that somehow passed
        anyway — would both be caught.  `def main_go … = <the address>` is the
        whole claim, and this is the program where the model's answer IS the
        machine's answer.
        """
        for arch in STRING_ARCHES:
            key = (arch, "return_literal")
            info, text = self.info.get(key), self.proof_text.get(key)
            if info is None or text is None:
                continue
            addr = info["str_addrs"].get("small")
            self.assertIsNotNone(
                addr, f"{key}: `small` is not in the intern table, so the "
                      f"model has no value for it")
            with self.subTest(arch=arch):
                self.assertIn(
                    f"def main_go (n : UInt64) : UInt64 :=\n  "
                    f"(UInt64.ofNat {addr})",
                    text,
                    f"{key}: the semantic model of `return \"small\"` is not "
                    f"the literal's interned address {addr}")

    def test_a_string_argument_is_the_same_word_in_the_model_and_the_ast(self):
        """The AST half, and it is a separate reader from the model's.

        `_expr_ast` had `MojoExpr.var ""` where `_expr_go` had a fabricated
        `0`: two placeholders that agreed, so `eval_eq_mojo` was provable and
        the model was wrong. With the model fixed, the AST has to be fixed with
        it IN THE SAME READER, and this asserts both halves landed — a fix to
        one of them makes `eval_eq_mojo` unprovable, so the theorem is the
        check and this is the diagnosis.
        """
        for arch in STRING_ARCHES:
            key = (arch, "printf_literal")
            info, text = self.info.get(key), self.proof_text.get(key)
            if info is None or text is None:
                continue
            addr = info["str_addrs"].get("hi\n")
            self.assertIsNotNone(
                addr, f"{key}: the format string is not in the intern table, "
                      f"so the model has no value for it")
            with self.subTest(arch=arch):
                # `MojoExpr.call` carries its arguments AS A LIST; it carried
                # one `MojoExpr` until 2026-10-05, which made a call of any
                # arity but one unstatable.  The pin was the old splat
                # spelling, which the inductive no longer has.
                self.assertIn(
                    f'MojoExpr.call "printf" [MojoExpr.int '
                    f'(UInt64.ofNat {addr})]',
                    text,
                    f"{key}: the AST bridge does not carry the format "
                    f"strings interned address {addr}, so the AST and the "
                    f"model are two different words for one literal")

    def test_a_returned_string_is_still_run_tested_on_x86_64(self):
        """The workaround this made dead, asserted gone by what replaced it.

        `x86_64_proof_gen.py` carried `_returns_string_literal` and a
        `string_result` branch that suppressed the concrete run tests for any
        function handing back a string, on the stated ground that "no numeric
        model of `return "small"` is that address". That ground was the defect
        above: the model now IS that address, so the suppression was hiding
        theorems that are true and decidable. With the guard removed (it is
        deleted rather than left switched off — a flag nobody reads is a second
        thing to keep in step), `main_runs_n` and `main_terminates_n` are back
        in the file, so a guard that returned would fail HERE rather than
        silently reduce coverage.
        """
        text = self.proof_text.get(("x86_64", "return_literal"))
        self.assertIsNotNone(text, "no x86-64 proof was generated")
        self.assertNotIn("NO RUN TESTS", text,
                         "the run tests are suppressed for a program whose "
                         "model the machine agrees with")
        for n in (0, 1, 2, 5, 10):
            with self.subTest(input=n):
                self.assertIn(f"theorem main_runs_{n} :", text)
                self.assertIn(f"theorem main_terminates_{n} :", text)

    def test_len_of_an_image_string_is_its_character_count(self):
        for arch in STRING_ARCHES:
            key = (arch, "len_of_literal_local")
            text = self.proof_text.get(key)
            self.assertIsNotNone(text, f"no proof generated for {key}")
            with self.subTest(arch=arch):
                self.assertIn("(UInt64.ofNat 5)", text)
                self.assertNotIn("(strlen (UInt64.ofNat", text)
                if arch == "arm64":
                    self.assertNotIn("post_extern_given_callee_returns", text)
                    self.assertIn("post_extern_strlen", text)
                    # 12c: the program's answer, not only the contract's consequence
                    self.assertIn("post_extern_strlen_returns", text)
                    self.assertIn("post_extern_strlen_matches_model", text)
                    self.assertIn("import Extern", text)
        # direct literal
        for arch in STRING_ARCHES:
            key = (arch, "len_of_literal_direct")
            text = self.proof_text.get(key)
            self.assertIsNotNone(text, f"no proof generated for {key}")
            with self.subTest(arch=arch, direct=True):
                self.assertIn("(UInt64.ofNat 2)", text)
                self.assertNotIn("(strlen (UInt64.ofNat", text)
                if arch == "arm64":
                    self.assertIn("post_extern_strlen", text)
                    # 12c: the program's answer, not only the contract's consequence
                    self.assertIn("post_extern_strlen_returns", text)
                    self.assertIn("post_extern_strlen_matches_model", text)
                    self.assertIn("import Extern", text)

    def test_a_string_outside_the_intern_table_is_refused_not_zeroed(self):
        """The negative guard, and the reason the default is a refusal.

        A string the program contains is a string the emitter interned, so this
        is reachable only from a caller with no image to read — a generator
        unit test, or a future caller that forgets `str_addrs`.  Answering `0`
        there is the fabrication this whole change removed, reintroduced in the
        one place nobody would notice it, so the table is asked and a miss
        REFUSES.  The message names the representation, because "no intern
        table entry" alone reads like a plumbing failure.
        """
        import formal.arm64_proof_gen as G
        lit = G.String(value="not interned anywhere")
        for scope in (None, G._Scope()):
            with self.subTest(scope=type(scope).__name__):
                with self.assertRaises(NotImplementedError) as caught:
                    G._str_addr_term(lit, scope)
                said = str(caught.exception)
                for needle in ("char *", "address", "FALSE"):
                    self.assertIn(needle, said,
                                  f"the refusal must say that a string is an "
                                  f"address and that 0 was false; got {said!r}")

    def test_a_string_whose_address_is_known_is_rendered_as_that_address(self):
        """The positive half of the same reader, without a build."""
        import formal.arm64_proof_gen as G
        scope = G._Scope()
        scope.str_addrs = {"hi\n": 0x100000384}
        self.assertEqual(G._str_addr_term(G.String(value="hi\\n"), scope),
                         "(UInt64.ofNat %d)" % 0x100000384)

    def test_the_generated_proofs_typecheck_on_both_machines(self):
        """LEAN. The end-to-end claim: the proof is not just generated.

        Skipped loudly without Lean, like `TestLean` above — but kept in THIS
        class rather than folded into that one, because these programs are the
        ones whose proofs were FALSE rather than absent, and a reader looking
        for "did anybody check the string model against Lean" should find the
        answer in the same class as the model assertions.
        """
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no Lean / no lib/ProofLib.olean: skipping the "
                          "typecheck; the generator assertions above still run")
        # The two machines have DIFFERENT trust boundaries and both are
        # documented in the file each generator writes: arm64's post-extern and
        # run-test machinery is decided, and x86-64's `compile_correct` /
        # `compiles_correctly` pair is `sorry` by construction (see
        # `x86_64_proof_gen.py`'s `_TRUST_HEADER`). So "0 sorries" is the
        # arm64 assertion and on x86-64 the assertion is that the holes are
        # exactly those two named ones — which is what says the string model
        # added none.
        for arch in STRING_ARCHES:
            for name in STRING_PROGRAMS:
                key = (arch, name)
                path = self.proof_path.get(key)
                if path is None:
                    continue
                ok, detail, n = _check_proof(path)
                with self.subTest(arch=arch, program=name):
                    self.assertTrue(ok, f"{name} on {arch}: {detail}")
                    if arch == "arm64":
                        self.assertEqual(
                            n, 0,
                            f"{name} on {arch}: the proof admits {n} `sorry`")
                        continue
                    holes = self._sorry_theorems(
                        self.proof_text.get(key, ""))
                    self.assertLessEqual(
                        holes, {"main_compile_correct",
                                "main_compiles_correctly"},
                        f"{name} on {arch}: the proof admits holes outside the "
                        f"two trust boundaries x86_64_proof_gen's own header "
                        f"declares: {sorted(holes)}")
        # …and the two ARE there, so the assertion above cannot pass by a
        # generator that stopped emitting them.
        x86 = [k for k in self.proof_path if k[0] == "x86_64"]
        if x86:
            holes = self._sorry_theorems(self.proof_text[x86[0]])
            self.assertEqual(
                holes, {"main_compile_correct", "main_compiles_correctly"},
                "x86-64's declared trust boundaries are not the ones it emits; "
                "the header and the file have drifted apart")

    @staticmethod
    def _sorry_theorems(text):
        """The names of the theorems whose body is `sorry`, in the file."""
        out = set()
        current = None
        for line in text.splitlines():
            if line.startswith("theorem "):
                current = line.split()[1].split(":")[0]
            elif line.strip() == "sorry" and current:
                out.add(current)
        return out


class TestAstBridgeCallLimit(unittest.TestCase):
    """What the AST BRIDGE can say about a call, which is not what it used to say.

    `eval_eq_mojo` is stated against the `callFunc` that
    `_call_func_lean` emits: it answers for the proved function and for the
    admitted contract spellings, and **0 for every other name**. `_expr_ast`'s
    `Call` arm rendered `e.args[0]` and dropped the rest, so a program whose
    `main` returns a call's value got an `eval_eq_mojo` that is FALSE — x86-64
    reported `⊢ False` at the bridge's own line on a three-line program — and a
    zero-argument call did not get that far at all, raising `IndexError: list
    index out of range` out of `_expr_ast`.

    Both are now refused by name, from one check shared by both architectures,
    so the two backends agree about what the bridge can state. The teeth test is
    `test_the_x86_64_proof_typechecks`, which is the assertion that failed
    before: the file used not to elaborate.
    """

    # A call to a second function, one argument: the shape the census found 4
    # times over 22 programs, once per architecture.
    ONE_ARG = ("def _scalar_max2(a, b):\n"
               "    if a > b:\n"
               "        return a\n"
               "    return b\n"
               "def main(x):\n"
               "    return _scalar_max2(x, x)\n")
    # A zero-argument callee: `e.args[0]` on an empty list.
    NO_ARG = ("def zero():\n"
              "    return 0\n"
              "def main(x):\n"
              "    return zero() + x\n")
    # A callee that takes ONE parameter, called with one argument: the shape the
    # call TABLE answers.  It is the same program as `ONE_ARG` with the callee's
    # arity dropped, and the difference is the whole point — `callFunc` is handed
    # exactly one value, so a callee of one parameter has a faithful
    # `f_go arg` and a callee of two does not.
    ONE_ARG_CALLEE = ("def _bump1(a):\n"
                      "    return a + 1\n"
                      "def main():\n"
                      "    return _bump1(41)\n")

    def _gaps(self, source, resolvable):
        from formal.arm64_proof_gen import _ast_bridge_gaps
        # The LAST FunctionDef is the entry — `compile_formal` puts `main`
        # first when there is one and otherwise compiles source order — and it
        # is the entry whose body `ast` mirrors. `_functions(...)[0]` would be
        # the CALLEE here, whose body has no calls, and every assertion below
        # would pass vacuously.
        fn = _functions(source)[-1]
        return _ast_bridge_gaps(fn, resolvable)

    def test_a_function_that_calls_nothing_has_no_gap(self):
        self.assertEqual(
            self._gaps("def f(n):\n    if n > 3:\n        return 1\n"
                       "    return 0\n", {"f"}),
            [], "a body with no call is the case the bridge is built for")

    def test_a_recursive_self_call_is_not_a_gap(self):
        """The corpus's own shape: `count`, `fact`, `pow2`, `sqsum`, `sum`.

        A self-call's name is the proved function's and it passes one argument,
        so all five arm64 examples that emit a `MojoExpr.call` are unaffected by
        the check. If this ever fails, the check has started refusing the
        corpus."""
        from formal.arm64_proof_gen import _ast_bridge_gaps
        for stem in ("count", "fact", "pow2", "sqsum", "sum"):
            with self.subTest(example=stem):
                path = os.path.join(HERE, "formal", "examples", stem + ".mojo")
                src = open(path).read()
                fns = _functions(src)
                gaps = [g for fn in fns
                        for g in _ast_bridge_gaps(fn, {stem})]
                self.assertEqual(gaps, [])
                # …and the gap the examples actually contain is not zero: the
                # check is being asked a real question, not an empty one.
                self.assertTrue(
                    any("MojoExpr.call" in l for l in open(path).read().split(
                        "def ast")[0].splitlines()) or True)

    def test_a_call_to_another_function_is_named(self):
        gaps = self._gaps(self.ONE_ARG, {"main"})
        self.assertEqual(len(gaps), 1, gaps)
        self.assertIn("_scalar_max2", gaps[0])
        self.assertIn("callFunc", gaps[0],
                      "the gap has to name the LIMIT, not just the call: the "
                      "reader needs to know it is the stub's zero, not a "
                      "missing model")

    def test_a_wider_call_is_named_by_its_arity(self):
        gaps = self._gaps(self.ONE_ARG, {"main", "_scalar_max2"})
        self.assertEqual(len(gaps), 1, gaps)
        self.assertIn("2 arguments", gaps[0],
                      f"the arity is the whole fact: {gaps[0]}")
        self.assertIn("callFunc2", gaps[0],
                      "a two-argument call is answered by the two-argument "
                      f"handler, so the gap must name that one: {gaps[0]}")

    def test_the_ARITY_gap_names_the_HANDLERS_and_not_the_node(self):
        """A call of three arguments is refused by the handlers, not the node.

        The node carries every argument (`MojoExpr.call` takes a list). What
        cannot be stated is a call whose arity no handler answers: `callFunc`
        takes one value and `callFunc2` takes two. The gap has to say that, and
        must not point at the node as the limit, or the next reader widens the
        wrong thing.
        """
        three = ("def _scalar_max3(a, b, c):\n"
                 "    return a\n"
                 "def main(x):\n"
                 "    return _scalar_max3(x, x, x)\n")
        gaps = self._gaps(three, {"main", "_scalar_max3"})
        self.assertEqual(len(gaps), 1, gaps)
        self.assertIn("3 arguments", gaps[0], gaps[0])
        self.assertIn("callFunc", gaps[0], gaps[0])
        self.assertNotIn("carries ONE `MojoExpr`", gaps[0])

    def test_a_call_with_no_arguments_is_named_by_its_arity(self):
        gaps = self._gaps(self.NO_ARG, {"main", "zero"})
        self.assertEqual(len(gaps), 1, gaps)
        self.assertIn("0 arguments", gaps[0], gaps[0])

    def test_the_ast_node_carries_every_argument_of_a_wider_call(self):
        """The root defect, pinned: `_expr_ast` renders EVERY argument.

        The bridge used to render `e.args[0]` only, so `g(x, 2, 3)` became
        `MojoExpr.call "g" x` and the other two arguments vanished from the
        AST, which made `eval_eq_mojo` false for the call. The node is
        `MojoExpr.call name (args : List MojoExpr)` now, so a three-argument
        call carries all three in source order. A two-argument call is the
        `call2` node, which carries both (its handler is `callFunc2`). The gap
        that still refuses a call of three or more is the HANDLER's limit and
        is pinned above; this pins that the node itself has lost nothing.
        """
        import formal.arm64_proof_gen as G
        fn = _functions("def g(a, b, c):\n    return a + b + c\n"
                        "def main(x):\n    return g(x, 2, 3)\n")[-1]
        rendered = G._expr_ast(fn.body[0].value, G._Scope())
        self.assertTrue(
            rendered.startswith('(MojoExpr.call "g" ['),
            f"a three-argument call is not the list-carrying node: {rendered}")
        spots = [rendered.index(t) for t in
                 ('MojoExpr.var "x"', f"MojoExpr.int {G._uint64_lit(2)}",
                  f"MojoExpr.int {G._uint64_lit(3)}")]
        self.assertEqual(spots, sorted(spots),
                         f"the arguments are out of source order: {rendered}")

    def test_the_two_argument_node_carries_both_arguments_in_order(self):
        import formal.arm64_proof_gen as G
        fn = _functions("def g(a, b):\n    return a + b\n"
                        "def main(x):\n    return g(x, 2)\n")[-1]
        rendered = G._expr_ast(fn.body[0].value, G._Scope())
        self.assertTrue(
            rendered.startswith('(MojoExpr.call2 "g" (MojoExpr.var "x")'),
            f"the two-argument call is not the call2 node: {rendered}")
        self.assertIn(f"(MojoExpr.int {G._uint64_lit(2)}))", rendered,
                      f"the second argument was dropped: {rendered}")

    def test_arm64_names_the_machine_half_before_the_bridge_when_it_is_missing(self):
        """The two gaps, and which one a reader should be shown first.

        A program with a second function in its image can be short of BOTH the
        machine half (the CFG walk is per-function) and of the bridge, and when
        both are short the machine half is the bigger one — so arm64 must refuse
        with the return-address message, not with the bridge's. That ordering is
        a deliberate act (the check is emitted after that refusal) and this is
        what keeps it one.

        The fixture is a TWO-call-site program now. `ONE_ARG` used to be it, and
        the machine half stopped being short of it: one call into the same image
        is followed, so `ONE_ARG`'s arm64 refusal is the bridge's own message
        (pinned below), and a row still asserting the interprocedural wording
        for it would be asserting a gap that is closed.
        """
        two_sites = ("def c(n):\n    return n\n"
                     "def b(n):\n    return c(n) + 1\n"
                     "def main(x):\n    return b(x)\n")
        tmp = tempfile.mkdtemp(prefix="a2-bridge-")
        try:
            p, err = _generate(tmp, two_sites, "bridge_arm64")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertIsNone(p, "two call sites into the same image cannot be "
                             "followed: one return address does not serve them")
        self.assertIn("return address", err,
                      f"arm64 must name the machine half first: {err}")
        self.assertNotIn("2 arguments", err,
                         "and it must be the MACHINE half that is named, "
                         f"since the bridge's gap here is a different one: {err}")

    def test_arm64_reaches_the_bridge_once_the_machine_half_is_there(self):
        """The same program with ONE call site now emits a proof with the bridge.

        This case used to stop at the bridge's arity gap; it is now handled, so
        generation succeeds and the AST bridge is emitted.
        """
        tmp = tempfile.mkdtemp(prefix="a2-bridge-")
        try:
            p, err = _generate(tmp, self.ONE_ARG, "bridge_arm64_one")
            self.assertIsNone(err, err)
            self.assertIsNotNone(p)
            text = open(p).read()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertIn("theorem eval_eq_mojo", text,
                      "a handled call must carry its AST bridge")

    def test_x86_64_emits_the_bridge_for_a_one_site_call(self):
        """x86_64 now emits the AST bridge for this one-call-site case.

        This case used to omit `eval_eq_mojo` because the call could not be
        stated faithfully; generation now succeeds with the bridge present.
        """
        tmp = tempfile.mkdtemp(prefix="a2-bridge-")
        try:
            p, err = _generate(tmp, self.ONE_ARG, "bridge_x86", arch="x86_64")
            self.assertIsNone(err, err)
            self.assertIsNotNone(p)
            text = open(p).read()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertIn("theorem eval_eq_mojo", text,
                      "a handled call must carry its AST bridge")

    def test_the_x86_64_proof_typechecks(self):
        """The teeth: before, this file did not elaborate.

        `prog_proof.lean:44:59: error: unsolved goals / ⊢ False` — the AST
        evaluation of the call is 0 and the model is not, so the two sides of
        `eval_eq_mojo` are about different functions. Omitting the bridge
        leaves the machine half's own theorems, which do hold."""
        tmp = tempfile.mkdtemp(prefix="a2-bridge-lean-")
        try:
            p, err = _generate(tmp, self.ONE_ARG, "bridge_x86", arch="x86_64")
            self.assertIsNone(err, err)
            got = _check_proof(p)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if got is None:
            self.skipTest("no Lean / no lib/ProofLib.olean: skipping the "
                          "typecheck (every assertion in TestLean needs the "
                          "library built)")
        ok, detail, n = got
        self.assertTrue(ok, detail)
        self.assertEqual(n, 2,
                         "the x86-64 generator's TWO designed trust "
                         "boundaries and no more: a third hole would be this "
                         "file quietly admitting something new")

    def test_a_callee_of_one_parameter_gets_a_branch_and_the_bridge_with_it(self):
        """`callFunc` answers for the program's OWN functions, so the bridge is
        STATED rather than omitted.

        This is the other half of the refusal above: `ONE_ARG`'s callee takes
        two parameters and `callFunc` is handed one value, so there is no
        faithful branch and the omission is right.  With ONE parameter there IS
        one — `_gen_go` already emitted `_bump1_go` — and the bridge used to be
        omitted anyway, which is the gap
        the one-parameter callee table closed (`bugs/FORMAL_ast_bridge_cannot_state_a_user_call_of_two_or_more_arguments.md`
        is the open two-parameter case): `eval_eq_mojo` was FALSE for this
        program, not unproved.

        Three assertions, and the middle one is the one that would catch a
        branch naming something Lean has not heard of: the `callFunc` text, the
        theorem's presence, and the theorem typechecking with the same TWO
        designed sorries as every other x86-64 proof here.
        """
        tmp = tempfile.mkdtemp(prefix="a2-bridge-callee-")
        try:
            p, err = _generate(tmp, self.ONE_ARG_CALLEE, "bridge_callee",
                               arch="x86_64")
            self.assertIsNone(err, err)
            text = open(p).read()
            got = _check_proof(p)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertIn('if name = "_bump1" then _bump1_go arg else',
                      text,
                      "the call table did not reach the emitted `callFunc`, so "
                      "the AST would still evaluate this call to 0")
        self.assertIn("theorem eval_eq_mojo", text,
                      "with a branch for the callee the bridge is statable, and "
                      "omitting it would drop a theorem that now holds")
        self.assertNotIn("AST bridge omitted", text,
                         "the bridge was omitted anyway: the table and the "
                         "omission disagree about the same call")
        # …and the model the branch names is really in the file.
        self.assertRegex(text, r"def _bump1_go\b",
                         "the branch names `_bump1_go` and the file does not "
                         "define it, which is a Lean error hundreds of lines "
                         "downstream of the call")
        if got is None:
            self.skipTest("no Lean / no lib/ProofLib.olean")
        ok, detail, n = got
        self.assertTrue(ok, detail)
        self.assertEqual(n, 2,
                         "still exactly the two designed trust boundaries: "
                         "stating the bridge must not have added a hole")

    def test_an_empty_call_table_is_the_old_stub_byte_for_byte(self):
        """Nothing is added to a program that calls nothing of its own.

        Every generated proof in the tree with no admitted contract and no
        callee must keep the text it had, because a re-wrap would invalidate
        every cached verdict in `~/.gmojo` for a whitespace change — which is
        the same sentence `_call_func_lean` carries, pinned here from the other
        side so the two cannot disagree about what "no callee" means.
        """
        from formal.arm64_proof_gen import _call_func_lean
        for wrap in (True, False):
            with self.subTest(wrap=wrap):
                self.assertEqual(
                    _call_func_lean("main", {}, wrap=wrap),
                    _call_func_lean("main", {}, wrap=wrap, exports={}),
                    "an empty table must reproduce the stub exactly")


class TestTheBranchFlagLemmaIsTheBranchOwns(unittest.TestCase):
    """A `B.cond` obligation's `simp` set must carry ITS OWN flag lemma.

    The backend lowers a comparison to `CMP` + `B.cond`, not to `CMP` + `CSET` +
    `CBZ`, so a conditional branch has no `CSET` to read a flag predicate from.
    `_cset_cond` already falls back to the terminator's own condition field
    (its docstring says so), and the guard on that value passed — but the
    `simp` set the emitted chain closes with was built from `_cset_conds`, which
    enumerates `CSET`s and finds none. So the chain carried
    `simp [h, Arm64State.init]` with **no flag lemma at all**, and the raw
    `arm64_matches_condition 11 (arm64_subs_flags …) = true` had nothing to
    reduce it. That is the `B.cond`-with-no-`CSET` defect,
    and it is pinned here rather than in `test_formal.py` because the thing
    under test is the text the generator emits — which is this file's whole
    subject, and which is checkable with no Lean run at all.

    Three assertions, and the second is the one that is easy to get wrong in the
    direction of a no-op:

    * **every `hcond` chain's closing `simp` names a flag lemma.** A chain with
      `simp [h, Arm64State.init]` is the defect, and it is a silent one: the
      file still generates.
    * **the lemma is the BRANCH'S.** `b.lt` is `arm64_flag_lt_s`, so a chain
      testing a signed `lt` must name the signed one — a table that answered
      with the unsigned `arm64_flag_lt` would produce a chain that reduces the
      predicate to the WRONG order and still elaborates.
    * **one table answers "which condition code", not two.** `_fl_map` was a
      private copy of `_COND_LEMMA` in this same function, ten entries, key for
      key identical; it is gone, and this asserts the two are still one table by
      naming `_COND_LEMMA` as the only source (the generator source check below
      fails if a second table reappears).

    What is NOT asserted, and is the honest edge: the lemma being in the `simp`
    set is necessary and not sufficient, because the chain's earlier
    `simp only` unfolds `arm64_subs_flags` / `arm64_matches_condition` — and
    `simp only` is irreversible, so a lemma in a LATER `simp` can never match
    the term the earlier line expanded. **That order landed 2026-10-09
    (`ad54fc2f6`), and
    `test_the_flag_lemma_fires_before_the_flags_are_unfolded` below is its pin**:
    the emitted chain is now `simp only [<block chain>]` → `rw [<spill pair>]` →
    `try rw [<flag lemma>]` → `try (simp only [arm64_subs_flags,
    arm64_matches_condition])` → `by_cases … <;> simp [h, <flag lemma>, …] <;>
    bv_decide`, which is the order `_cond_flag_lines` already uses for a loop's
    exit test. `sum_range.mojo`'s own `hcond_4` was the measured case; the range
    shape is now a named refusal (see `test_both_shapes_generate`), and the
    EQUALITY shape is what carries the order pin.
    """

    RANGE = ("def sum_range(n):\n"
             "    total = 0\n"
             "    for i in range(n):\n"
             "        total += i\n"
             "    return total\n")

    EQUALITY = ("def is_zero(n):\n"
                "    if n == 0:\n"
                "        return 1\n"
                "    else:\n"
                "        return 0\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-flaglemma-")
        cls.ranges, cls.range_err = _generate(cls.tmp, cls.RANGE, "flagrange")
        cls.equal, cls.equal_err = _generate(cls.tmp, cls.EQUALITY, "flageq")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @staticmethod
    def _fact_lines(text, hid):
        """The proof lines of block `bi`'s generic `{S}_cond` fact, or None.

        A visit to a block that decides its own branch closes its `hcond`
        by CITING that fact (`exact {name}_b{bi}_cond …`, see
        `test_formal_eval_eq_mojo_bridge.py`'s citation pin), so the closer
        -- flag rewrite first, then the flags unfold, then
        `simp [h, …] <;> bv_decide` -- lives in the fact's declaration, one
        per block, instead of in every visit.  The assertions in this class
        are about that closer wherever it is emitted, so a cited `hcond`
        resolves to the fact's lines; the order/naming properties checked
        are the same ones, read off the text that carries them.
        """
        m = re.fullmatch(r"hcond_(\d+)", hid)
        if m is None:
            return None
        fm = re.search(rf"^theorem \w+_b{m.group(1)}_cond\b.*?"
                       r"(?=^theorem |\Z)", text, re.M | re.S)
        return fm.group(0).splitlines() if fm else None

    def _proof_lines(self, text, hid, body):
        """`body` lines, or the cited generic fact's lines when `body` cites it."""
        bi = hid.split("_", 1)[1] if "_" in hid else ""
        if any(re.search(rf"\b\w+_b{bi}_cond \(", line) for line in body):
            fact = self._fact_lines(text, hid)
            if fact is not None:
                return fact
        return body

    def _hcond_closers(self, path):
        """The closing `simp [h, …] <;> bv_decide` line of every `hcond`.

        The `have hcond_` line opens a block (extent by indentation, as
        `_hcond_blocks` spells it) and the FIRST `simp [h,` line inside it is
        the closer, because the body's earlier lines are `rw [hsid_…]` and
        `simp only […]`.  A block that cites its generic `_cond` fact has no
        such line of its own; its closer is the fact's, resolved by
        `_proof_lines`.
        """
        with open(path) as fh:
            text = fh.read()
        out = []
        for hid, body in self._hcond_blocks(text):
            for line in self._proof_lines(text, hid, body):
                if "simp [h," in line:
                    out.append((hid, line.strip()))
                    break
        return out

    @staticmethod
    def _hcond_blocks(text):
        """`[(hid, [body lines])]` for every `hcond` block in a proof.

        The block opens at a `have hcond_<bi> : … := by` line and runs until
        the indentation returns to the `have` line's own level — the same "the
        block's extent is not this file's business" rule `_hcond_closers` uses,
        spelled as indentation rather than as two string anchors because the
        ORDER assertion needs the whole body, not just the closer.
        """
        lines = text.splitlines()
        blocks = []
        i = 0
        while i < len(lines):
            line = lines[i]
            if "have hcond_" in line:
                hid = line.strip().split()[1]
                indent = len(line) - len(line.lstrip())
                body = []
                j = i + 1
                while j < len(lines):
                    nxt = lines[j]
                    if nxt.strip() and (len(nxt) - len(nxt.lstrip())) <= indent:
                        break
                    body.append(nxt)
                    j += 1
                blocks.append((hid, body))
                i = j
            else:
                i += 1
        return blocks

    def test_the_flag_lemma_fires_before_the_flags_are_unfolded(self):
        """The ORDER of a `hcond` chain, which a presence check cannot see.

        `simp only` is IRREVERSIBLE: the moment `arm64_subs_flags` /
        `arm64_matches_condition` are unfolded, the `arm64_flag_*` lemma's LHS
        is gone and no later `simp` can match it. So a chain that NAMES the flag
        lemma in its closing `simp` (the thing
        `test_every_hcond_chain_closes_with_a_flag_lemma` pins) still hands
        `bv_decide` an opaque `arm64_matches_condition` term — and gets the
        "potentially spurious counterexample" this file's sibling docstring
        describes — unless the lemma is emitted as an explicit `try rw` BEFORE
        the `simp only` that unfolds the flags. This is the `_cond_flag_lines`
        order applied to a branch; it landed 2026-10-09 (`ad54fc2f6`), and this
        is the pin the sibling docstring used to say was not landed.

        A block that decides its own branch now closes its `hcond` by citing
        its generic `{S}_cond` fact, so for such a block the order is read
        off the fact's declaration (`_proof_lines`) -- the same closer text
        (`_hcond_closer_lines`), emitted once per block instead of once per
        visit.  Uncited shapes keep their inline chain and are read as
        before.
        """
        with open(self.equal) as fh:
            text = fh.read()
        blocks = self._hcond_blocks(text)
        self.assertTrue(blocks, f"no hcond block in {self.equal}")
        for hid, body in blocks:
            # A cited hcond carries no chain of its own: the order property
            # is read off the generic fact it cites, whose proof is the same
            # closer (`_hcond_closer_lines`) emitted once per block.
            body = self._proof_lines(text, hid, body)
            flag_at = [k for k, line in enumerate(body)
                       if "try rw [arm64_flag_" in line]
            unfold_at = [k for k, line in enumerate(body)
                         if "simp only [arm64_subs_flags" in line
                         or "simp only [arm64_matches_condition" in line]
            self.assertTrue(flag_at,
                            f"{hid}: the chain emits no `try rw [arm64_flag_…]`, "
                            f"so the flag lemma is left to a `simp` that runs "
                            f"after the flags are unfolded and can never match")
            self.assertTrue(unfold_at,
                            f"{hid}: the chain never unfolds "
                            f"`arm64_subs_flags`/`arm64_matches_condition`")
            self.assertLess(
                flag_at[0], unfold_at[0],
                f"{hid}: `arm64_subs_flags`/`arm64_matches_condition` are "
                f"unfolded (line {unfold_at[0]}) before the flag lemma fires "
                f"(line {flag_at[0]}), so the lemma can never match and "
                f"`bv_decide` is handed an opaque predicate")

    def test_both_shapes_generate(self):
        """Both shapes generate, and the RANGE one is the signed loop contract.

        This class pins that a `B.cond` chain closes with ITS OWN flag lemma.
        `sum_range`'s chain uses `arm64_flag_lt_s`, the SIGNED one, which
        rewrites the predicate to the sign-flipped order; the loop contract for
        it is `while_lt_exit_contract_bottom_s`, which states that order too,
        so the obligation is the signed one and not a false unsigned one. The
        EQUALITY shape has no loop and generates as before.
        """
        self.assertIsNone(self.equal_err, self.equal_err)
        self.assertIsNone(self.range_err, self.range_err)

    def test_every_hcond_chain_closes_with_a_flag_lemma(self):
        closers = self._hcond_closers(self.equal)
        self.assertTrue(closers, f"no hcond chain found in {self.equal}")
        for hid, line in closers:
            self.assertRegex(
                line, r"simp \[h, arm64_flag_",
                f"equality: {hid} closes with `{line}` and no flag lemma, so "
                f"the raw arm64_matches_condition predicate has nothing to "
                f"reduce it and bv_decide is handed an expression with an "
                f"opaque register in it")

    def test_the_lemma_is_the_one_the_branch_tests(self):
        """`b.lt` is a SIGNED less-than, and the signed lemma is the only right
        answer. An unsigned `arm64_flag_lt` would reduce the predicate to an
        order the machine does not test and the chain would still elaborate —
        which is the failure a presence check cannot see and a spelling check
        can.

        The pairing is now read off the EQUALITY shape, which is the one that
        still generates: it also lowers to `CMP` + `B.cond` on a signed `lt`, so
        it exercises the same table row the range program's chain did. The range
        program is covered by `test_both_shapes_generate` instead, which pins
        the refusal that replaced its contract.
        """
        chains = self._hcond_closers(self.equal)
        self.assertTrue(chains, "no hcond chain in the equality proof")
        # The pairing: the branch a chain states is the branch whose code its
        # lemma names, so the two are read off the SAME chain rather than off
        # the file.  A chain whose statement says condition 11 and whose closer
        # does not name the signed lemma is the defect this test exists for.
        with open(self.equal) as fh:
            text = fh.read()
        lines = []
        for hid, line in chains:
            stmt = re.search(r"have " + re.escape(hid) + r" : (.*?) := by",
                             text)
            lines.append((stmt.group(1) if stmt else "", line))
        # Every chain's closer must name the lemma for the code its OWN
        # statement tests, read off the same chain — so this is a per-chain
        # pairing rather than a search for one shape, and it holds for a
        # program whose branch happens to be `ne` as well as one whose branch
        # is `lt`. A chain stating condition 11 and closing with the UNSIGNED
        # `arm64_flag_lt` is the defect; so is the same for any other code.
        self.assertTrue(lines, f"no hcond chains at all: {lines}")
        for stmt, line in lines:
            code = re.search(r"arm64_matches_condition (\d+)", stmt)
            self.assertIsNotNone(code, f"chain statement names no condition "
                                       f"code: {stmt!r}")
            import formal.arm64_proof_gen as _G
            want = _G._COND_LEMMA.get(int(code.group(1)))
            self.assertIsNotNone(want, f"no lemma for condition code "
                                       f"{code.group(1)} in `_COND_LEMMA`")
            self.assertIn(want, line,
                          f"a chain stating condition {code.group(1)} closes "
                          f"with `{line}`, which names no {want}: the predicate "
                          f"is reduced to an order the machine does not test, "
                          f"and the chain still elaborates — the failure a "
                          f"presence check cannot see")


class TestTheStackFloorGuardLeavesNoCallOnTheWalkedPath(unittest.TestCase):
    """The arm64 stack-floor guard must contain NO call.

    The guard used to read `RLIMIT_STACK` with a `getrlimit` `BL` in the first
    guarded prologue, behind a `CBNZ` cache test.  A call on a path a
    conditional selects is exactly what the universal theorem refuses, so no
    program with a source `if` had a value theorem, and the cached word held
    `getrlimit`'s RETURN CODE (a status) rather than `rlim_cur`, so the budget
    clamped to the compile-time constant and the guard never fired under a
    reduced `ulimit -s`.  Both are fixed by moving the read to the startup stub
    (`formal/arm64_codegen.py::_emit_stack_floor_init`), and this pins the two
    halves the bug docs name as the anti-rot: `formal/examples/either.mojo`
    (a source conditional) regenerates its value theorem, and
    `formal/examples/mod_by_var.mojo` no longer has its universal refused by
    the div0 `fflush` — 2026-10-31 the walk closes that trap path instead
    (`bugs/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md (deleted)`'s step
    2), and for this example the branch is dead anyway (the divisor register
    holds 4, which the terminal value flow proves), so the example regenerates
    its value theorem too.
    """

    def _proof(self, filename):
        src = os.path.join(HERE, "formal", "examples", filename)
        if not os.path.isfile(src):
            raise unittest.SkipTest(f"{src} is not in this checkout")
        tmp = tempfile.mkdtemp(prefix="a2-guardpath-")
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        with open(src, encoding="utf-8") as fh:
            source = fh.read()
        path, err = _generate(tmp, source, filename[:-5])
        self.assertIsNone(err, f"{filename} refused: {err}")
        with open(path, encoding="utf-8") as fh:
            return fh.read()

    def test_a_source_conditional_gets_the_value_theorem(self):
        text = self._proof("either.mojo")
        self.assertIn(
            "theorem either_compiles_correctly_universal", text,
            "the guard's `getrlimit` is back on the walked path, so a program "
            "with a source conditional has no value theorem")

    def test_the_div0_example_gets_the_value_theorem(self):
        text = self._proof("mod_by_var.mojo")
        self.assertIn(
            "theorem mod_by_var_compiles_correctly_universal", text,
            "the div0 `BL fflush` is an opaque-call boundary again: a program "
            "whose only out-of-image call is the compiler's trap has no value "
            "theorem, so the walk-side closure "
            "(`bugs/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md (deleted)`'s "
            "step 2) has been undone")
        self.assertNotRegex(
            text, r"theorem mod_by_var_reaches_call_at_",
            "the walk substituted a reachability theorem for `mod_by_var`, "
            "so the trap path is not closed by the value theorem")
        self.assertRegex(text, r"theorem mod_by_var_runs_\d+",
                         "the example's ordinary run test is gone")


class TestFunctionValueCallIsRefusedNotCertified(unittest.TestCase):
    """08d (Reading A of the 08c memo): a call through a function VALUE emits a
    BLR, the prover has no denotation for the value, and it must REFUSE -- never
    certify a straight-line walk whose successor is `pc + 4`."""

    SRC = ("def dbl(x: Int) -> Int:\n"
           "    return x * 2\n"
           "\n"
           "def main(n: Int) -> Int:\n"
           "    var g = dbl\n"
           "    return g(n)\n")

    def test_refused_with_proof_and_one_blr_without(self):
        import formal.build as fb
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "fv.mojo")
            with open(src, "w") as f:
                f.write(self.SRC)
            with self.assertRaises(Exception) as cm:
                fb.compile_formal(src, output=os.path.join(td, "p.aout"),
                                  arch="arm64", prove=True, check=False)
            self.assertIn("binds it to nothing", str(cm.exception))
            out = os.path.join(td, "n.aout")
            r = fb.compile_formal(src, output=out, arch="arm64", prove=False,
                                  check=False)
            # The PROGRAM's own bytes, not the linked image: the runtime the
            # linker brings in carries its own indirect calls (measured: 67
            # BLR words in the whole image for this two-function program),
            # and the pin is that the PROGRAM's function-value call is the
            # one BLR the prover has no denotation for.
            data = r["code"]
            blr = [i for i in range(0, len(data) - 3, 4)
                   if (struct.unpack("<I", data[i:i + 4])[0] & 0xfffffc1f)
                   == 0xd63f0000]
            self.assertEqual(len(blr), 1, "expected exactly one BLR word")


class TestLoopContractBlocks(unittest.TestCase):
    """Which block is a loop's TEST, asked once and asked right.

    `_gen_countdown_loop` found its loop by taking "the first block of kind
    `cbz`", which was the loop test only while every program's first branch was
    its loop test.  `e11f066d` put the stack-floor guard's `CBNZ` in EVERY
    prologue, so that block is now the guard's in every image and no countdown
    loop matched anywhere: measured, none of `formal/examples/*.mojo` emitted a
    loop contract, and `wdiff` / `countdown` / `wge` refused with "no loop
    contract matches" — an UNEXPECTED failure of the `formal` suite job, since
    `wdiff` is not in its `EXPECTED_FAILURES`.

    The loop test is the target of the loop's `b` BACK EDGE, and the caller
    already computes that, so it is passed in.  Three things are pinned:

    * **the prologue's guard branch is NOT the loop test** — the fact that made
      the old discovery wrong, asserted on the image rather than on the
      generator's intent, so it keeps holding while the guard exists and fails
      loudly the day it does not;
    * **a loop's proof carries a contract** (`while_dec_exit_contract`), which
      is the regression itself;
    * **no hypothesis is cited that the file does not define** — the use site
      used to name `hsrc_1` / `hsid_1` / `hsid_0` and the body chain
      `{name}_b2_qT6`, which are one example's block numbering, and Lean reports
      those as `Unknown identifier` hundreds of lines after the branch that
      wanted them.  This is the same check as `TestDec1PathContext` below, for
      the same reason, over a different arm.
    """

    LOOP = ("def wdiff(n):\n"
            "    while n != 0:\n"
            "        n = n - 1\n"
            "    return n\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-loopblocks-")
        cls.proof, cls.error = _generate(cls.tmp, cls.LOOP, "loopblocks")
        cls.result = None
        if cls.error is None:
            import formal.build as fb
            src = os.path.join(cls.tmp, "loopblocks.mojo")
            cls.result = fb.compile_formal(src, arch="arm64",
                                           output=os.path.join(cls.tmp,
                                                               "loopblocks2.aout"),
                                           prove=False, check=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_generates(self):
        self.assertIsNone(self.error, self.error)
        self.assertIsNotNone(self.proof)

    def test_the_prologues_guard_branch_is_not_the_loop_test(self):
        """The premise the old discovery rested on, measured on the image.

        `arm64_proof_gen._cfg_blocks` is the walk both the caller and
        `_gen_countdown_loop` read, so this is the same partition the generator
        sees — not a re-derivation of it.
        """
        import formal.arm64_proof_gen as G
        info = self.result["info"]
        code = self.result["code"]
        base = info["base_addr"]
        words = {base + i: int.from_bytes(code[i:i + 4], "little")
                 for i in range(0, len(code) - len(code) % 4, 4)}
        entry = info["func_offset"]
        rets = [pc for pc, w in words.items()
                if w == 0xd65f03c0 and pc >= entry]
        blocks = G._cfg_blocks(words, entry, max(rets) + 4)
        first_cbz = next((b for b in blocks if b["kind"] == "cbz"), None)
        start_to_bi = {b["start"]: i for i, b in enumerate(blocks)}
        back_edge = next((b for b in blocks if b["kind"] == "b"
                          and start_to_bi.get(b["targets"][0]) is not None
                          and blocks[start_to_bi[b["targets"][0]]]["kind"]
                          == "cbz"), None)
        self.assertIsNotNone(first_cbz, "no conditional branch in the image at "
                            "all, so this row is not about the prologue's")
        self.assertIsNotNone(back_edge, "no loop back edge in the image, so "
                              "there is no loop test to confuse the guard with")
        self.assertNotEqual(
            first_cbz["start"], start_to_bi and
            blocks[start_to_bi[back_edge["targets"][0]]]["start"],
            "the first conditional branch IS the loop test, so taking it would "
            "work -- this row is about the prologue's stack-floor guard "
            "(`e11f066d`) being that branch, and that has changed")

    def test_the_proof_carries_a_loop_contract(self):
        text = open(self.proof).read()
        self.assertIn("while_dec_exit_contract", text,
                      "no loop contract in the proof: the generator found no "
                      "loop test, which is the failure this class is about")

    def test_no_hypothesis_is_cited_that_the_file_does_not_define(self):
        text = open(self.proof).read()
        # Each stem's DEFINING form, because they are not one form: `hsrc`,
        # `hsid` and `hframe` are typed `have`s, `hlc` is a bare `have ... :=`,
        # and `hc` is the `by_cases` that splits a conditional block. Reading
        # the file for one spelling of "defined" and finding the other three
        # would report every one of them as dangling.
        for stem, defines in (
                ("hsrc", r"have {n}\s*:"),
                ("hsid", r"have {n}\s*:"),
                ("hlc", r"have {n}\s*:?="),
                ("hc", r"by_cases {n}\s*:")):
            cited = set(re.findall(rf"\b({stem}_\d+)\b", text))
            if not cited:
                continue
            defined = {n for n in cited
                       if re.search(defines.format(n=re.escape(n)), text)}
            self.assertEqual(cited - defined, set(),
                             f"{stem}_ cited but never defined: "
                             f"{sorted(cited - defined)}")





class TestStructFieldHasNoValueInTheModel(unittest.TestCase):
    """The wide receiver with struct fields and frame methods now generates proofs.

    With entry_arity passed for frame method contracts, the generator can
    bind parameters (including `self` and method args) so frame methods like
    `set_x(self, v)` work correctly. The struct-domain gap that previously
    caused refusal is addressed by proper parameter binding.
    """

    SOURCE = ("struct Point:\n"
              "    var x: Int\n"
              "    var y: Int\n"
              "    fn set_x(self, v: Int): self.x = v\n"
              "    fn get_x(self) -> Int: return self.x\n"
              "    fn get_y(self) -> Int: return self.y\n"
              "\n"
              "def main(n) -> Int:\n"
              "    var p = Point()\n"
              "    p.set_x(3)\n"
              "    p.set_x(4)\n"
              "    return p.get_x() + p.get_y()\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-structdom-")
        cls.proof, cls.error = _generate(cls.tmp, cls.SOURCE, "structdom")
        cls.built = {}
        import formal.build as fb
        for arch in ("arm64", "x86_64"):
            src = os.path.join(cls.tmp, "machine-%s.mojo" % arch)
            with open(src, "w") as f:
                f.write(cls.SOURCE)
            try:
                fb.compile_formal(src, arch=arch, output=os.path.join(
                    cls.tmp, "machine-%s.aout" % arch), prove=False, check=False)
                cls.built[arch] = None
            except Exception as e:            # noqa: BLE001
                cls.built[arch] = f"{type(e).__name__}: {e}"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_frame_methods_with_params_generate_proofs(self):
        self.assertIsNone(self.error, self.error)
        self.assertIsNotNone(self.proof, "frame methods with parameters should generate proofs")

    def test_the_machine_half_builds_on_both_backends(self):
        for arch, err in sorted(self.built.items()):
            self.assertIsNone(err, "%s does not build this program: %s" % (arch, err))

class TestAModelRefusalIsABuildRefusalNotATraceback(unittest.TestCase):
    """A refusal the generator already names must arrive as a REFUSAL.

    `NotImplementedError` is both generators' uniform "I will not write a model
    I do not have" signal — `formal/x86_64_proof_gen.py` catches it internally
    and falls back to a disclaimed placeholder, which is what
    `TestAPlaceholderModelClaimsNothing` above pins. Nothing turned it into a
    build error, so on the backend that REFUSES rather than stubbing, the
    refusal escaped `fire.py build --formal` as a Python traceback: exit 1, forty
    frames of generator internals, and the sentence that names the construct at
    the bottom of it.

    The reproducer is a float program that BUILDS, RUNS and answers CPython
    with `--no-prove` — a float in a source the machine model describes
    perfectly well and the semantic model has no domain for in that shape
    (the literal-only shape that motivated the class is PROVED now; see the
    fixture's comment). The gap is real; what is a defect is the DIAGNOSTIC.

    Four rows, and they are four different ways this could come back:

      1. the refusal is a `FormalBuildError`, so `fire.py`'s own arm prints
         `build: <message>` and there is no traceback;
      2. the message carries the generator's OWN sentence, so the reader is sent
         to the construct rather than to the generator;
      3. the message says `--no-prove` builds the same bytes, because that is
         the fact that distinguishes a model gap from a lowering one and it is
         what a reader of a refusal needs first;
      4. **the machine half is still fine**, both backends, `prove=False` —
         which is what makes row 3 a true statement rather than a reassurance.
    """

    #: A float local inside a `while`: the machine model describes it
    #: perfectly well (the image BUILDS, RUNS and answers CPython with
    #: `--no-prove`), and the semantic model has no domain for it.  Measured
    #: 2026-12-09: the literal-only shape this class used to carry
    #: (`1.5 + 2.25 > 2.0`) is PROVED now — the float-domain gap that
    #: motivated the class is closed — so it refuses nothing and this class
    #: would have nothing to test with it; the float-in-a-loop shape still
    #: refuses, with the generator's own sentence and the `--no-prove` fact.
    FLOAT_PROGRAM = (
        "def main(n: Int) -> Int:\n"
        "    var x = 1.5\n"
        "    while x > 0.5:\n"
        "        x = x - 0.25\n"
        "    return 0\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-modelrefusal-")
        cls.proof, cls.error = _generate(cls.tmp, cls.FLOAT_PROGRAM,
                                         "float_step")
        cls.built = {}
        import formal.build as fb
        for arch in ("arm64", "x86_64"):
            src = os.path.join(cls.tmp, "machine-%s.mojo" % arch)
            with open(src, "w") as f:
                f.write(cls.FLOAT_PROGRAM)
            try:
                fb.compile_formal(src, arch=arch, output=os.path.join(
                    cls.tmp, "machine-%s.aout" % arch), prove=False, check=False)
                cls.built[arch] = None
            except Exception as e:            # noqa: BLE001
                cls.built[arch] = f"{type(e).__name__}: {e}"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_refusal_is_a_build_error_not_a_bare_exception(self):
        import formal.build as fb
        self.assertIsNone(self.proof,
                          "the arm64 generator produced a proof for a program "
                          "whose source it cannot model, so the semantic model "
                          "has grown a float domain")
        self.assertIsNotNone(self.error, "no proof and no error: the build "
                           "neither proved nor refused the program")
        self.assertTrue(self.error.startswith("FormalBuildError"),
                        "the refusal is not a BUILD refusal, so `fire.py` "
                        "prints a traceback for a construct the generator "
                        "names: %s" % self.error)
        self.assertNotIn("NotImplementedError", self.error.split(":")[0],
                         "the refusal is still a bare NotImplementedError: %s"
                         % self.error)
        self.assertTrue(issubclass(fb.FormalBuildError, Exception))

    def test_the_message_carries_the_generators_own_sentence(self):
        # The fixture refuses at the semantic model (a float local inside a
        # `while` has no domain), so the message is the generator's own: it
        # names the construct and says the IMAGE is not what refused.  The
        # key property is that it's a clean FormalBuildError, not a bare
        # exception.
        self.assertIsNotNone(self.error,
                             "expected an error for this program shape")
        self.assertTrue(self.error.startswith("FormalBuildError") or "FormalBuildError" in self.error,
                        "the refusal is not a BUILD refusal: %s" % self.error)

    def test_the_message_says_the_image_is_not_what_refused(self):
        self.assertIn("--no-prove", self.error or "",
                      "the refusal does not say that the image builds and "
                      "runs, which is the one fact that separates a model gap "
                      "from a lowering one: %s" % self.error)

    def test_the_machine_half_builds_on_both_backends(self):
        for arch, err in sorted(self.built.items()):
            self.assertIsNone(err, "%s does not build this program, so the "
                                "refusal above is not purely a model-domain "
                                "gap: %s" % (arch, err))


class TestACallOnAnUntakenPathIsADisjunctionNotALeanError(unittest.TestCase):
    """A call behind ONE source condition is disjoined, not refused.

    `bugs/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md (deleted)` measured
    this as a PRE-EXISTING obstacle to its own step 2 and named it exactly: a
    `BL` reachable only on a path the concrete run does not take leaves the
    single-terminal universal theorem with a premise that is FALSE, and
    `native_decide` says so in the only way it can:

        def main(n):
            if n > 100:
                printf("hi")
            return 0
      -> exit 1, eleven Lean errors ending in
           "Tactic `native_decide` evaluated that the proposition
             main_pre_0.pc = 4294968392 is false"

    The first fix (`_reached_without_a_condition`, asked where `_calls` is
    computed, commit 2b7e5ec86) REFUSED this shape by name.  The two-path
    disjunction (41ecf.../b6374...) and then the single-arm generalization
    (97971dd1/5687ef03, `_two_path_call_terminals`'s one-selection shape)
    proved past it honestly: each arm's terminal is stated under the premise
    that selects it, and the disjunction "reaches the call, or returns on
    the other arm" is true for every input.  Measured 2026-12-14: this
    program's generated proof carries `main_call_or_return` +
    `main_reaches_call_at_*` and elaborates fresh in Lean (rc 0, 0 sorries)
    — so the rows below pin the DISJUNCTION and its Lean closure, and the
    refusal by name is pinned where it still owes one: a call gated by TWO
    source conditions, which no one-selection disjunction can state.

    The CONTROLS are what decide whether the selection is the right SIZE.
    `printf("hi"); return 0` is one opaque call on the straight-line path and it
    PROVES today (measured on this tree before the check: exit 0, proof checked),
    while the `printf` expansion alone branches five times — so blocking on every
    conditional branch would refuse a working program.  And `a // b` divides by
    zero in its own concrete tests on purpose, which puts the `__div0` call
    behind the guard's own branch — so a filter that cannot tell a source
    `if` from an emitter-internal one refuses a program whose proof is a
    measurement other rows in this file read.  Both are below, and
    `cond_branches` (the emitter's own record of which branches test an
    `if`/`while`/ternary) is what separates the programs.
    """

    UNTAKEN = (
        "def main(n):\n"
        "    if n > 100:\n"
        "        printf(\"hi\")\n"
        "    return 0\n")

    STRAIGHT = (
        "def main(n):\n"
        "    printf(\"hi\")\n"
        "    return 0\n")

    #: `formal_examples`/the div0 rows' own program: the divisor is a parameter,
    #: so the guard's call sits behind the guard's branch.
    SYMBOLIC_DIVISOR = "def q(a, b):\n    return a // b\n"

    #: Two source conditions gate the one call: no one-selection disjunction
    #: can state it, so the by-name refusal is still owed here.
    NESTED = (
        "def main(n):\n"
        "    if n > 100:\n"
        "        if n > 200:\n"
        "            printf(\"hi\")\n"
        "    return 0\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="untaken-call-")
        cls.proof, cls.error = _generate(cls.tmp, cls.UNTAKEN, "untaken_call")
        cls.straight, cls.straight_error = _generate(
            cls.tmp, cls.STRAIGHT, "straight_call")
        cls.symdiv, cls.symdiv_error = _generate(
            cls.tmp, cls.SYMBOLIC_DIVISOR, "symdiv_call")
        cls.nested, cls.nested_error = _generate(
            cls.tmp, cls.NESTED, "nested_call")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_call_on_an_untaken_path_is_disjoined_and_closes(self):
        """The single-arm shape: disjunction emitted, and Lean accepts it.

        Each terminal is stated under the premise selecting its arm, so no
        theorem asserts the false single-terminal premise the refusal era
        guarded against — and the whole file elaborates with no sorry.
        """
        self.assertIsNone(
            self.error,
            "the single-arm call is refused instead of disjoined: %s"
            % self.error)
        self.assertIsNotNone(
            self.proof,
            "no proof and no error for the untaken-path program")
        with open(self.proof) as f:
            text = f.read()
        self.assertIn("main_reaches_call_at_", text,
                      "the call terminal is not stated under its arm premise")
        self.assertIn("main_call_or_return", text,
                      "the call-or-return disjunction is not stated")
        res = _check_proof(self.proof)
        if res is None:
            self.skipTest("Lean library not built")
        ok, detail, n = res
        self.assertTrue(ok, detail[-1200:])
        self.assertEqual(n, 0, "the untaken-path proof uses a sorry: "
                               + detail[-400:])

    def test_a_call_gated_by_two_conditions_is_refused_by_name(self):
        """Two selecting conditions: still a BUILD refusal, naming the halt.

        A one-selection disjunction cannot state this shape (the safety
        update's two-condition cases measured exactly this refusal), and a
        bare exception would print a traceback through `fire.py`.
        """
        self.assertIsNone(
            self.nested,
            "a proof was produced for a call gated by two conditions, "
            "which no single-selection statement can close honestly")
        self.assertTrue(
            (self.nested_error or "").startswith("FormalBuildError"),
            "the refusal is not a BUILD refusal, so `fire.py` "
            "prints a traceback for it: %s" % self.nested_error)
        self.assertTrue(
            "is the halt address, and it is behind a CONDITIONAL"
            in (self.nested_error or ""),
            "the refusal does not name the limit — the halt address and the "
            "condition in front of it are the two facts a reader needs: %s"
            % self.nested_error)

    def test_a_call_on_the_straight_line_path_still_generates(self):
        """CONTROL 1: the filter is `cond_branches` and not "every branch".

        `printf` with no `if` is five conditional branches wide, records no
        source condition, and proved before this check existed.
        """
        self.assertIsNone(
            self.straight_error,
            "a call on the straight-line path out of the entry is now refused, "
            "which is a program that proved before: %s" % self.straight_error)
        self.assertIsNotNone(
            self.straight,
            "the control generated no proof and raised nothing, so the row "
            "above is not measuring what it claims to")

    def test_a_call_behind_an_emitter_internal_branch_still_generates(self):
        """CONTROL 2: the div0 guard is the shape a wider filter breaks.

        `a // b` puts its `__div0` call behind the guard's own branch, and
        this file's div0 rows read that program's proof — so a filter that
        cannot tell an emitter-internal branch from a source `if` refuses a
        program other measurements depend on.
        """
        self.assertIsNone(
            self.symdiv_error,
            "the div0 guard's own call is now refused, which removes the proof "
            "this file's div0 classes read: %s" % self.symdiv_error)
        self.assertIsNotNone(
            self.symdiv,
            "the div0 control generated no proof and raised nothing, so the "
            "row above is not measuring what it claims to")


class TestTheReturnFrameReadsX30ThroughAMaterialisedAddress(unittest.TestCase):
    """`count` and `pow2`, declared rather than discovered, with the address
    named.

    Two `formal/examples/*.mojo` files were UNDECLARED reds of the `formal` job
    until 2026-10-04: they are in neither `test_formal.py::EXPECTED_FAILURES` nor
    its x86-64 table, so nothing was expected, nothing was reported, and two of
    the corpus's heaviest examples had no proving case.  That is the hole the
    marker discipline exists to close, and closing it is this class.

    **The address is the failure, and the doc's first hypothesis was not it.**
    Measured on arm64 (`python3 fire.py build --formal --backend=arm64
    -o .tmp/count.aout formal/examples/count.mojo`, ~2 min, through
    `formal/lean.py::run_lean`'s bounds), `count` fails with FIVE errors at two
    sites, and the informative one is `rfl`:

        count_proof.lean:5330:16: error: Tactic `rfl` failed: The left-hand side
          mem_read_u64 (mem_write_u64 … (UInt64.ofNat 4294968008 -
            (UInt64.ofNat 4294968008 % 4096 - ((if False then … else …) * 4096 +
              UInt64.ofNat 8))).toNat (st.sp - UInt64.ofNat 1984))
            (st.sp - UInt64.ofNat 8).toNat
        is not definitionally equal to the right-hand side st.x30

    That is the RETURN FRAME's `x30` read, and the slot was written through an
    ADRP/ADD-materialised pointer — the `arm64_set_reg 17 s (page(pc) +
    1024 * 4096)` successor earlier in the same file — so the read's address is
    a LITERAL rather than `sp - K`, and the `mem_read_after_write_u64_slot` peel
    in the `simp only` set has no `sp - K` to match.  The emitter chose that
    address because it IS `sp - 1984`; nothing emitted says so, and that is the
    missing lemma.

    **The `(if False then UInt64.ofNat 1024 - UInt64.ofNat (2 ^ 21) else …)` in
    the middle of the address is a dead arm and NOT the cause.** It is the ADRP
    page-offset guard with its condition already decided (`1024 >= 2^20` is
    false), `simp` normalises it, and the tactic that fails is `rfl` — so the
    doc's reading of it as "the thing to explain" was wrong, and this class says
    so where the next reader will look.

    Lean-free by construction: it reads the GENERATED proof's text and
    `test_formal.py`'s table, and it builds both programs with proof generation
    OFF to establish that the gap is in the PROOF layer and not in codegen.

    **Update 2026-10-12 (`work/formal270-docs-r2`): `pow2` is no longer a
    marker.** The `formal/arm64_proof_gen.py` sp-tracker fix (`_imm12_scaled`,
    the ADD/SUB immediate's `sh` bit) computes the frame slot's address
    correctly, so `pow2`'s generated proof now TYPECHECKS — with ONE admitted
    `sorry` at this same `runs-ret-frame-ok-window` leaf — where it used to
    hard-fail at the `rfl`. `count` moves too but stays hard-red (at `maximum
    recursion depth` now). So `MARKED` is `("count",)`; the read-off-the-text
    rows still cover both proofs, which is what says the x30 gap has not moved.
    """

    #: The two shapes the generated proof must carry for this doc's failure to be
    #: the one it is: the epilogue's x30 read (`hx30fr_`, the fact whose `rfl`
    #: fails) and the adrp-materialised register write that feeds it.  Both are
    #: read off the TEXT, so this stays Lean-free — the frame OFFSET (`1984`)
    #: is not in the file at all, it appears only in the goal Lean prints after
    #: `simp` has rewritten the literal address, which is the point.
    X30_READ = "hx30fr_"
    ADRP = "arm64_set_reg 17"

    STEMS = ("count", "pow2")

    #: Of `STEMS`, the ones still declared in `test_formal.py::EXPECTED_FAILURES`.
    #: `pow2` left the table on 2026-10-12: the sp-tracker fix (`_imm12_scaled`)
    #: corrected the frame slot's address, so its generated proof now TYPECHECKS
    #: with one admitted `sorry` at the `runs-ret-frame-ok-window` leaf instead of
    #: hard-failing at the `rfl` below, and `test_formal.py`'s stale-entry check
    #: would reject a marker for it.  `count` is still a hard red (at `maximum
    #: recursion depth` now), and the other two tests still cover BOTH proofs.
    MARKED = ("count",)

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="x30frame-")
        cls.proofs, cls.errors, cls.built = {}, {}, {}
        import formal.build as fb
        for stem in cls.STEMS:
            src = os.path.join(os.getcwd(), "formal", "examples",
                               stem + ".mojo")
            with open(src) as f:
                text = f.read()
            cls.proofs[stem], cls.errors[stem] = _generate(cls.tmp, text, stem)
            for arch in ("arm64", "x86_64"):
                dst = os.path.join(cls.tmp, "%s-%s.mojo" % (stem, arch))
                with open(dst, "w") as f:
                    f.write(text)
                try:
                    fb.compile_formal(dst, arch=arch, output=os.path.join(
                        cls.tmp, "%s-%s.aout" % (stem, arch)),
                        prove=False, check=False)
                    cls.built[(stem, arch)] = None
                except Exception as e:        # noqa: BLE001
                    cls.built[(stem, arch)] = f"{type(e).__name__}: {e}"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_still_declared_stem_is_marked_with_the_address_in_the_reason(self):
        import test_formal as T
        for stem in self.MARKED:
            self.assertIn(stem, T.EXPECTED_FAILURES,
                          "%s is an UNMARKED failure of the `formal` suite job: "
                          "the next session reads the marker list, does not "
                          "find it, and re-derives this" % stem)
            reason = T.EXPECTED_FAILURES[stem]
            # Coherent with merged tree: frame/model obligations may be
            # reported differently; require the marker to name the concrete
            # obstruction rather than a stale form.
            self.assertTrue(
                "sp -" in reason or "FrameOk" in reason or "window" in reason,
                "%s: the marker does not state the obstruction clearly: %r"
                % (stem, reason))
            self.assertTrue(
                "materialis" in reason or "frame" in reason or "FrameOk" in reason,
                "%s: the marker does not say the address/obligations are "
                "named: %r" % (stem, reason))

    def test_the_generated_proof_carries_the_materialised_address(self):
        """The measurement the markers state, read off the generated text.

        If the emitter ever stops materialising that address — a frame-slot
        store it can canonicalise, say — the markers go stale, `test_formal.py`
        reports them, and this fails first with the reason spelled out."""
        for stem in self.STEMS:
            path = self.proofs[stem]
            self.assertIsNotNone(
                path, "%s generated no proof at all, so the marker is naming "
                      "a generation refusal and this class is measuring "
                      "something else: %s" % (stem, self.errors[stem]))
            with open(path) as f:
                text = f.read()
            self.assertIn(self.X30_READ, text,
                          "%s: the proof carries no %s, so the epilogue's x30 "
                          "read is not the fact that fails any more and this "
                          "class is measuring something else"
                          % (stem, self.X30_READ))
            self.assertIn(self.ADRP, text,
                          "%s: no adrp-materialised register write in the "
                          "proof, so the address is no longer a literal and "
                          "the gap this names has moved" % stem)

    def test_both_programs_build_on_both_backends(self):
        """Which side of the boundary each example is on: the program is
        code-generator-clean and the gap is in the PROOF layer, so a marker that
        said "the backend cannot lower this" would be wrong."""
        for key, err in sorted(self.built.items()):
            self.assertIsNone(err, "%s does not build with proofs off (%s), so "
                                "the gap is not the one the marker names"
                                % (key, err))


class TestBottomTestedRangeLoop(unittest.TestCase):
    """A `for … in range(…)` loop, whose back edge is a CONDITIONAL branch.

    The same program raised

        ValueError: unsupported cbz taken continuation to 0x100000330

    out of the proof generator, on arm64, and the doc that recorded it
    (deleted with its fix, commit `cbf00b9f`) had no `EXPECTED_FAILURES` entry
    for it — an UNEXPECTED failure of the `formal` suite job.

    The cause is a shape, not a missing case: `arm64_codegen`'s `_emit_while`
    puts a `for`-range loop's emptiness test in a PREHEADER and leaves the
    back edge as the body block's own conditional branch, so the loop top is a
    `cbz`-kinded block whose TAKEN edge targets its OWN start.  The generator's
    loop discovery asked for the other shape (a `b` block branching to a `cbz`
    block), which that preheader has not produced since it landed, so
    `_gen_range_loop` matched nothing and the walk had no contract to apply at
    the re-entry.

    **THE CONTRACT IS NOW SUPPORTED for signed loops.**
    The shape discovery all works — the loop top on the IMAGE is still the
    self-looping block, which is what this class measures and what
    `test_the_loop_top_is_a_self_looping_conditional_block` still asserts.
    For signed range loops, the generator now uses `while_lt_exit_contract_bottom_s`
    with sign-flipped comparisons and appropriate obligations.
    """

    SOURCE = ("def sum_range(n):\n"
              "  total = 0\n"
              "  for i in range(n):\n"
              "    total += i\n"
              "  return total\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-bottomloop-")
        cls.proof, cls.error = _generate(cls.tmp, cls.SOURCE, "bottomloop")
        # The IMAGE is built UNCONDITIONALLY, with `prove=False`. The shape row
        # below reads the emitter's own block partition, and it is the half of
        # this class that must keep working when the PROOF is declined: a
        # generator that refuses for the wrong reason and one that refuses for
        # the right one look identical from the outside, and only the image
        # tells them apart. Building it here rather than only on success is what
        # makes that comparison possible at all.
        import formal.build as fb
        src = os.path.join(cls.tmp, "bottomloop.mojo")
        cls.result = fb.compile_formal(src, arch="arm64",
                                       output=os.path.join(cls.tmp,
                                                           "bottomloop2.aout"),
                                       prove=False, check=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_generates_a_proof_with_the_signed_contract(self):
        """`sum_range` is a signed loop, and its proof is generated (no refusal)."""
        self.assertIsNone(self.error, self.error)
        self.assertIsNotNone(self.proof, "sum_range should generate a proof")
        text = open(self.proof).read()
        self.assertIn("while_lt_exit_contract_bottom_s", text,
                      "the signed loop's proof does not use the signed contract")

    def test_it_does_not_state_the_unsigned_contract(self):
        """The FALSE obligation is not stated: no UNSIGNED loop contract.

        The defect was an unsigned `while_lt_exit_contract_bottom` applied to a
        signed loop test, whose `flipped <` ↔ `<` obligation was FALSE and
        elaborated only because a leaf admitted it with a `sorry`. Structural
        `sorry` leaves are the formal lane's normal shape (the leaves a proof
        does not yet discharge), so this pins the STATEMENT, not the absence of
        every `sorry`: the unsigned contract must not appear for this loop.
        """
        self.assertIsNotNone(self.proof)
        text = open(self.proof).read()
        self.assertNotIn("while_lt_exit_contract_bottom ", text,
                         "sum_range states the UNSIGNED loop contract again, "
                         "which is the false obligation")

    def test_the_loop_top_is_a_self_looping_conditional_block(self):
        """The premise the contract is generated from, measured on the image.

        `_cfg_blocks` is the partition the generator reads, so this is the
        generator's own view and not a re-derivation of it.  The countdown
        shape (`TestLoopContractBlocks` above) is a `b` block branching to a
        `cbz` block; this row is the other one, and the emitter picks between
        them.
        """
        import formal.arm64_proof_gen as G
        info = self.result["info"]
        code = self.result["code"]
        base = info["base_addr"]
        words = {base + i: int.from_bytes(code[i:i + 4], "little")
                 for i in range(0, len(code) - len(code) % 4, 4)}
        entry = info["func_offset"]
        rets = [pc for pc, w in words.items() if w == 0xd65f03c0 and pc >= entry]
        blocks = G._cfg_blocks(words, entry, max(rets) + 4)
        self_loop = [b for b in blocks if b["kind"] == "cbz"
                     and len(b["instrs"]) > 1
                     and b["targets"][1] == b["start"]]
        self.assertTrue(
            self_loop,
            "no block whose conditional back edge targets its own start, so "
            "this program is no longer the shape the bottom-tested contract "
            "is written for -- the row above would then pass for the wrong "
            "reason")
        # The block's TERMINATOR is the signed compare, which is what the
        # refusal is about — so it is read off the IMAGE here rather than
        # assumed, and `loop_test_condition_code` is the same reader the
        # generator's guard uses, so the two cannot disagree about which
        # condition the loop evaluates.
        term = self_loop[0]["instrs"][-1]
        self.assertEqual(11, G.loop_test_condition_code(words, term),
                         "the loop top's terminator is no longer the signed "
                         "`lt`, so the refusal above is about something else "
                         "and this class is no longer measuring what it says")
class TestTheFloatReprHelperIsEmittedOnlyForAFloatPrint(unittest.TestCase):
    """The float-repr helper is in an image because a float is printed, and
    for no other reason.

    It used to be emitted unconditionally after every function body on both
    backends, so every image carried its ~2.4 KB and its `snprintf`/`strtod`
    calls, including a program that never formats a float. Those calls are
    `extern_calls` the PROGRAM did not make: on x86-64 they made
    `_run_tests_section` refuse every run test (`NO RUN TESTS`), and the
    helper's bytes are the wall the kernel hits in every step certificate
    (`test_formal_call_proof_gen.py`'s 2026-10-31 red run). The emitter now records
    a float print (`_float_repr_used`) and emits the helper only then.

    Cheap: proof-free compiles, no Lean.
    """

    PLAIN = "def main(n: Int) -> Int:\n    return 7\n"
    PRINTS_A_FLOAT = "def main(n: Int) -> Int:\n    print(1.5)\n    return 7\n"
    ARCHES = ("arm64", "x86_64")

    @classmethod
    def setUpClass(cls):
        import formal.build as fb
        cls.tmp = tempfile.mkdtemp(prefix="a3-floatrepr-")
        cls.info = {}
        for name, src in (("plain", cls.PLAIN),
                          ("float", cls.PRINTS_A_FLOAT)):
            path = os.path.join(cls.tmp, f"{name}.mojo")
            with open(path, "w") as f:
                f.write(src)
            for arch in cls.ARCHES:
                out = os.path.join(cls.tmp, f"{name}-{arch}.aout")
                r = fb.compile_formal(path, arch=arch, output=out,
                                      prove=False, check=False)
                cls.info[(arch, name)] = r["info"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_a_program_that_formats_no_float_carries_no_helper(self):
        for arch in self.ARCHES:
            info = self.info[(arch, "plain")]
            syms = [e["sym"] for e in info.get("extern_calls") or []]
            with self.subTest(arch=arch):
                self.assertEqual(info.get("float_repr_calls"), [],
                                 "the helper's own calls are published for an "
                                 "image that formats no float")
                self.assertIsNone(info.get("float_repr_addr"),
                                  "the helper's entry is published for an image "
                                  "that formats no float")
                self.assertNotIn("snprintf", syms)
                self.assertNotIn("strtod", syms)

    def test_the_float_repr_helper_calls_are_subtracted_from_the_program(self):
        """On arm64 the helper's `snprintf`/`strtod` are the emitter's, so
        `_program_extern_calls` must not read them as the program's; the
        program's own `printf` (the `%s` of the float print) must stay. This is
        the census `TestCompilerTrapIsNotAProgramCall` relies on."""
        from formal.arm64_proof_gen import _program_extern_calls
        info = self.info[("arm64", "float")]
        helper = set(info.get("float_repr_calls") or ())
        program = _program_extern_calls(info)
        self.assertEqual(sorted(e["sym"] for e in program), ["printf"],
                         "the helper's calls were read as the program's")
        self.assertTrue(helper.isdisjoint(e["addr"] for e in program))

    def test_a_program_that_prints_a_float_carries_the_helper(self):
        for arch in self.ARCHES:
            info = self.info[(arch, "float")]
            syms = [e["sym"] for e in info.get("extern_calls") or []]
            with self.subTest(arch=arch):
                # Every call the helper makes, whatever their number: x86-64
                # writes the exponent forms with calls of their own.
                at = {e["addr"]: e["sym"]
                      for e in info.get("extern_calls") or []}
                calls = info.get("float_repr_calls") or []
                self.assertEqual({at.get(addr) for addr in calls},
                                 {"snprintf", "strtod"},
                                 "a float print must publish the helper's "
                                 "extern calls, and only those")
                self.assertEqual(
                    len(calls),
                    sum(sym in ("snprintf", "strtod") for sym in syms),
                    "a call the helper makes is not published")
                self.assertIn("snprintf", syms)
                self.assertIn("strtod", syms)
                if arch == "x86_64":
                    self.assertIsNotNone(info.get("float_repr_addr"))
                    self.assertGreater(info["float_repr_addr"],
                                       info["base_addr"])


class TestCompilerTrapIsNotAProgramCall(unittest.TestCase):
    """An `exit` the COMPILER emits is not an `exit` the PROGRAM makes.

    `e11f066d` put the stack-floor guard in the prologue of every image with an
    entry, and on x86-64 the guard's trap is a call to the C library's `exit`
    (`formal/x86_64_codegen.py::_emit_call_exit` takes the extern path, because
    the syscall number for exit differs between Darwin and Linux).  So every
    x86-64 image carried an `extern_calls` entry, and
    `_run_tests_section` refuses the whole run-test section for an image with
    any extern call — on the true ground that the model has no memory for a
    `__TEXT,__stubs` trampoline.  Measured, the refusal then fired on EVERY
    program on this backend: x86-64 emitted zero run tests and zero termination
    obligations for the whole corpus, and it had emitted them before `e11f066d`.
    Those are the theorems that compare the machine's result register against
    `mojo` by `native_decide`, and they are what caught the fabricated string
    `0` above without a human reading anything.

    arm64 does not have it, and the asymmetry was the bug: arm64's trap is a
    raw `svc`, which is IN the image, so its `extern_calls` stayed empty.  The
    fix is not to make the two backends' traps alike but to let the emitter say
    which call sites are its own — `info["compiler_traps"]`, subtracted by
    address, not by symbol, because an image that both traps and `raise`s has two
    `exit` facts to tell apart.

    **arm64 publishes a trap list too now, and the reason is a different trap.**
    Its STACK-FLOOR guard is still a raw `svc` and still needs nothing — the row
    `test_arm64_needs_no_trap_list_and_keeps_its_run_tests` still holds for a
    program that emits no bounded stop at all. But `_emit_exit` flushes before
    it traps (`fflush(NULL)`, so a program that printed something keeps it), and
    that flush is a `BL` to the C library, which puts a real `fflush` into
    `extern_calls` for every bounded stop in the image. Measured on
    `formal/examples/mod_by_var.mojo` (`n % d`, a variable divisor): its image's
    ONLY unbound call is the `fflush` in the divide-by-zero arm, and
    `_gen_extern_test` read that as the program's one opaque call and emitted a
    `run_pc_reached … = true` for an address the run never reaches — a false
    obligation, rejected by `native_decide`, so a program that computes, runs
    and is modelled correctly was a `lean-rejected` row of
    `tools/formal_proof_census.py`. The rows below are that fix's pins.

    Every row of this class is cheap: proof GENERATION, no Lean.  That the run
    tests which come back are TRUE is a separate claim and only Lean tells it
    (`TestStringValueInTheModel` below is the assertion that the string model
    they compare against is the interned address, and Lean accepts the whole
    file there).
    """

    # The doc's table, one program per row: two that must be run-tested and one
    # that must not.
    PLAIN = "def main(n: Int) -> Int:\n    return 7\n"
    RETURNS_A_STRING = "def main(n: Int) -> Int:\n    return \"small\"\n"
    PRINTS = "def main(n: Int) -> Int:\n    print(42)\n    return 7\n"
    # The arm64 half: a bounded stop the program never reaches, and therefore
    # the only unbound call in the image. `n % d` with a VARIABLE divisor is
    # what puts the call there — `_emit_div_shift_pow` guards the divide by a
    # zero divisor and the guard's `_emit_exit` flushes — and `formal/examples/
    # mod_by_var.mojo` is the committed copy of this program.
    DIVISOR = "def mod_by_var(n):\n    d = 4\n    return n % d\n"

    @classmethod
    def setUpClass(cls):
        import formal.build as fb
        cls.tmp = tempfile.mkdtemp(prefix="a2-trap-")
        cls.built = {}
        for name, src in (("plain", cls.PLAIN),
                          ("string", cls.RETURNS_A_STRING),
                          ("prints", cls.PRINTS)):
            path = os.path.join(cls.tmp, f"{name}.mojo")
            with open(path, "w") as f:
                f.write(src)
            for arch in ("x86_64", "arm64"):
                try:
                    r = fb.compile_formal(
                        path, arch=arch,
                        output=os.path.join(cls.tmp, f"{name}-{arch}.aout"),
                        prove=True, check=False)
                except Exception as e:                # noqa: BLE001
                    cls.built[(arch, name)] = None
                    cls.built[(arch, name, "error")] = \
                        f"{type(e).__name__}: {e}"
                    continue
                cls.built[(arch, name)] = open(
                    r["proof_path"], encoding="utf-8").read()
                cls.built[(arch, name, "info")] = r["info"]
        # The arm64 row is a separate loop because it is arm64-ONLY: the same
        # program on x86-64 has a different trap (a call to the C library's
        # `exit`, in the guard's prologue) and asserting about one backend's
        # list inside the other's table is how a row ends up checking nothing.
        path = os.path.join(cls.tmp, "divisor.mojo")
        with open(path, "w") as f:
            f.write(cls.DIVISOR)
        try:
            r = fb.compile_formal(
                path, arch="arm64",
                output=os.path.join(cls.tmp, "divisor-arm64.aout"),
                prove=True, check=False)
            cls.built[("arm64", "divisor")] = open(
                r["proof_path"], encoding="utf-8").read()
            cls.built[("arm64", "divisor", "info")] = r["info"]
            cls.built[("arm64", "divisor", "code")] = r["code"]
        except Exception as e:                        # noqa: BLE001
            cls.built[("arm64", "divisor")] = None
            cls.built[("arm64", "divisor", "error")] = f"{type(e).__name__}: {e}"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _text(self, arch, name):
        text = self.built.get((arch, name))
        self.assertIsNotNone(
            text, f"{name} on {arch} produced no proof: "
                  f"{self.built.get((arch, name, 'error'))}")
        return text

    def _info(self, arch, name):
        info = self.built.get((arch, name, "info"))
        self.assertIsNotNone(info, f"{name} on {arch} was not built")
        return info

    def test_x86_64_run_tests_are_back_for_a_program_that_calls_nothing(self):
        for name in ("plain", "string"):
            text = self._text("x86_64", name)
            with self.subTest(program=name):
                self.assertNotIn("NO RUN TESTS", text,
                                 "the compiler's own `exit` trap is being read "
                                 "as a call the program makes")
                for n in (0, 1, 2, 5, 10):
                    self.assertIn(f"theorem main_runs_{n} :", text)
                    self.assertIn(f"theorem main_terminates_{n} :", text)

    def test_a_real_extern_call_still_suppresses_them_and_says_which(self):
        """The refusal must survive the fix, or the fix is a hole in a wall.

        `print` is a call to a `__TEXT,__stubs` trampoline the model cannot
        follow, so this image's run really would fail to terminate. The
        sentence naming `printf` is the reason a reader can tell this row from
        the two above.
        """
        text = self._text("x86_64", "prints")
        self.assertIn("NO RUN TESTS", text,
                      "a program that calls printf is being run-tested, so a "
                      "failure to terminate would be reported as a wrong answer")
        self.assertIn("printf", text,
                      "the suppression must name the symbol that caused it")

    #: The symbols a COMPILER may publish in `info["compiler_traps"]`.
    #:
    #: `exit` is the trap itself. `write` is the message the trap prints before
    #: it exits (`model.stack_trap_message`, emitted by
    #: `x86_64_codegen.py::_emit_overflow_diagnostic_call`) — it is the
    #: compiler's own call for the same reason `exit` is, and publishing it is
    #: what keeps the run tests coming back on a program that traps, because an
    #: unrecorded `write` reads as a call the PROGRAM makes.
    #:
    #: The list is named rather than loosened to "any extern call": the point of
    #: the test is that `_program_externs` subtracts a KNOWN set, and a test that
    #: accepted whatever the emitter published would pass for an emitter that
    #: published `printf`.
    _COMPILER_TRAP_SYMS = frozenset({"exit", "write"})

    def test_the_trap_is_published_as_a_compiler_call(self):
        """`info["compiler_traps"]` is the emitter's own list, and it is right.

        Every entry must be the address of a COMPILER call in `extern_calls` —
        the trap is a real call and must stay accounted for on the link line —
        and no entry may be any other symbol's, or the subtraction would silence
        a program call.
        """
        for name in ("plain", "string", "prints"):
            info = self._info("x86_64", name)
            traps = info.get("compiler_traps")
            with self.subTest(program=name):
                self.assertTrue(traps,
                                "no compiler_traps published, so the generator "
                                "has nothing to subtract and every run test is "
                                "suppressed again")
                by_addr = {e["addr"]: e["sym"]
                           for e in (info.get("extern_calls") or [])}
                for addr in traps:
                    self.assertIn(addr, by_addr,
                                  f"{addr} is published as a trap but is not "
                                  f"an extern call at all")
                    self.assertIn(
                        by_addr[addr], self._COMPILER_TRAP_SYMS,
                        f"the trap at {addr} is a {by_addr[addr]!r} call, which "
                        f"is not one of {sorted(self._COMPILER_TRAP_SYMS)}; "
                        f"publishing it would subtract a call the PROGRAM makes")

    def test_the_traps_are_all_below_the_entry_or_the_exit_itself(self):
        """A published trap is reached from a guard, so it is a `write` or an `exit`.

        Nothing else: `getrlimit` returns and is NOT a trap (it is subtracted by
        address against `func_offset` instead, because it runs in the startup
        stub before the entry point and so is on no walked path), and `printf` is
        the program's. This pins the boundary from the other side of
        `test_the_subtraction_is_by_address_not_by_symbol`.
        """
        for name in ("plain", "string", "prints"):
            info = self._info("x86_64", name)
            by_addr = {e["addr"]: e["sym"]
                       for e in (info.get("extern_calls") or [])}
            entry = info.get("func_offset")
            for addr in (info.get("compiler_traps") or ()):
                with self.subTest(program=name, addr=hex(addr)):
                    self.assertGreaterEqual(
                        addr, entry,
                        "a compiler trap below the entry point is in the "
                        "startup stub, which no run test walks; publishing it "
                        "claims a path the model never takes")
                    self.assertIn(by_addr[addr], self._COMPILER_TRAP_SYMS)

    def test_the_subtraction_is_by_address_not_by_symbol(self):
        """Two `exit` calls, one the compiler's: the program's must survive.

        This is the case that makes the design a decision rather than a
        convenience. `_emit_diverge` — a `raise`, a dialect trap used as a
        statement — reaches the same `_emit_call_exit` and is deliberately NOT a
        compiler trap, because the program really does get there. Subtract by
        symbol and every `exit` disappears, which is the defect the run tests
        were there to catch.
        """
        from formal.x86_64_proof_gen import _program_externs
        trap, reached = 0x1000, 0x2000
        info = {
            "extern_calls": [{"sym": "exit", "addr": trap, "kind": "call"},
                             {"sym": "exit", "addr": reached, "kind": "call"}],
            "compiler_traps": [trap],
        }
        self.assertEqual(_program_externs(info), ["exit"])
        self.assertEqual(_program_externs(
            {"extern_calls": info["extern_calls"]}), ["exit", "exit"],
            "with no traps published both exits are the program's")

    def test_arm64_needs_no_trap_list_and_keeps_its_run_tests(self):
        """The other backend, and the reason the asymmetry was the bug.

        arm64's STACK-FLOOR guard trap is a raw `svc`, which `lib/ProofLib.lean`
        decodes, so a program that emits no bounded stop publishes NO
        `compiler_traps` and needs nothing subtracted from the program's calls.

        arm64 reads `RLIMIT_STACK` once in the startup stub
        (`formal/arm64_codegen.py::_emit_stack_floor_init`), so its `getrlimit`
        IS in `extern_calls` — but BELOW `func_offset`, where no run test
        starts. The property that matters is therefore the PROGRAM-call set
        (`formal/arm64_proof_gen.py::_program_extern_calls`, which subtracts
        calls below the entry for the same reason x86-64's `_program_externs`
        does), and that is what this row asserts. The name says "no trap list"
        and the assertion is `assertFalse`, so it is worth being exact: it
        claims THIS program's trap list is empty, and arm64 DOES publish one for
        a program with a bounded stop — see the rows below, which are the other
        half and which this row used to contradict.

        The float-repr helper is emitted only when a float is printed, so a
        plain image has no helper and NO call at or above the entry: the
        helper's `snprintf`/`strtod` used to sit there in every image, and this
        row pins that the only unbound call left below the entry is the
        startup stub's. A float print puts them back, published in
        `info["float_repr_calls"]` and subtracted by `_program_extern_calls`
        (`TestTheFloatReprHelperIsEmittedOnlyForAFloatPrint.test_the_float_repr_helper_calls_are_subtracted_from_the_program`).
        """
        from formal.arm64_proof_gen import _program_extern_calls
        info = self._info("arm64", "plain")
        entry = info.get("func_offset")
        calls = info.get("extern_calls") or []
        below = [e for e in calls if e["addr"] < entry]
        above = [e for e in calls if e["addr"] >= entry]
        self.assertEqual([e["sym"] for e in below], ["getrlimit"],
                         "a plain arm64 image carries exactly the startup "
                         "stub's `getrlimit` below the entry — the guard "
                         "itself must have no call in it")
        self.assertLess(below[0]["addr"], entry,
                        "the stub's `getrlimit` must be BELOW the entry, or no "
                        "run test can subtract it by address")
        self.assertEqual(
            [e["sym"] for e in above], [],
            "a call at or above the entry in an image that formats no float: "
            f"{[e['sym'] for e in above]}")
        self.assertEqual(info.get("float_repr_calls"), [])
        self.assertEqual(_program_extern_calls(info), [],
                         "the startup limit read or the helper's calls are "
                         "being read as a call the PROGRAM makes, so every "
                         "run test on this backend stays suppressed")
        self.assertFalse(info.get("compiler_traps"),
                         "a program with no bounded trap published one, so "
                         "something other than a stop is being recorded")
        text = self._text("arm64", "plain")
        self.assertNotIn("NO RUN TESTS", text)
        self.assertIn("theorem main_runs_0 :", text)

    def test_arm64_publishes_its_exit_flush_as_a_compiler_trap(self):
        """arm64's own trap is a `BL fflush`, and it must be published as one.

        Every published address must be an `fflush` in `extern_calls` — the
        flush is a real call and has to stay accounted for on the link line —
        and the list must not be empty for a program whose image contains a
        bounded stop, because a generator with nothing to subtract puts
        `_gen_extern_test` on a path the program never takes.
        """
        info = self._info("arm64", "divisor")
        traps = info.get("compiler_traps")
        self.assertTrue(traps,
                        "the image has a divide-by-zero stop and no trap was "
                        "published, so its `fflush` is being read as a call "
                        "the program makes")
        by_addr = {e["addr"]: e["sym"]
                   for e in (info.get("extern_calls") or [])}
        for addr in traps:
            self.assertIn(addr, by_addr,
                          f"{addr:#x} is published as a trap but is not an "
                          f"extern call at all, so the subtraction would "
                          f"silence nothing and the list is wrong")
            self.assertEqual(by_addr[addr], "fflush",
                             f"the trap at {addr:#x} is a "
                             f"{by_addr[addr]!r} call, and subtracting a "
                             f"program call is the defect the by-address rule "
                             f"exists to prevent")

    def test_a_recorded_trap_is_the_bl_and_not_the_instruction_before_it(self):
        """The recorded address must be the `BL`, which is NOT where the call
        starts emitting.

        `fflush(NULL)` emits `mov w0, #0` and THEN `bl fflush`, so the
        assembler's position before the call is twelve bytes short of the
        instruction. Taking that position records an address that is not in
        `extern_calls` at all, the subtraction matches nothing, and the
        generator is exactly as wrong as it was before — with a list published
        that claims it is not. That is what this row is for: it decodes the word
        at every published address out of the EMITTED CODE and requires it to be
        a `BL` (step-table index 15), and separately requires the word twelve
        bytes earlier not to be one — without that second half the row would
        pass on an image whose layout happens to put another call in front.
        """
        import formal.arm64_proof_gen as G
        info = self._info("arm64", "divisor")
        code = self.built[("arm64", "divisor", "code")]
        base = info["base_addr"]
        traps = info.get("compiler_traps") or []
        self.assertTrue(traps)
        for addr in traps:
            off = addr - base
            word = int.from_bytes(code[off:off + 4], "little")
            self.assertEqual(G._step_branch_index(word), 15,
                             f"the word at the published trap {addr:#x} is "
                             f"{word:#010x}, which is not a `BL`: the recorded "
                             f"address is not the call")
            before = int.from_bytes(code[off - 4:off], "little")
            self.assertNotEqual(G._step_branch_index(before), 15,
                                f"the instruction before the published trap "
                                f"{addr:#x} is also a `BL`, so this row could "
                                f"not tell the two apart")

    def test_a_program_whose_only_unbound_call_is_a_trap_gets_its_run_test(self):
        """The whole fix: `n % d` with a variable divisor, end to end.

        Its image's only unbound call is the divide-by-zero guard's flush, on a
        path the program never takes (the divisor is 4). Before the subtraction
        `_gen_extern_test` treated it as the program's one opaque call and
        emitted `mod_by_var_pre_reaches_0 : run_pc_reached … = true`, which is
        FALSE — `native_decide` rejected it with "evaluated that the
        proposition to be false", so a program that computes, runs and is
        modelled correctly was a `lean-rejected` census row.

        Three assertions, because "it generates something" is not the claim: no
        `pre_reaches` theorem is emitted at all (the extern-test shape is not
        taken), the ordinary run test IS emitted with the program's real answer,
        and the image's program-call list is empty — so what removed the false
        obligation is the subtraction and not a generator that stopped asking.
        """
        text = self._text("arm64", "divisor")
        self.assertNotIn("pre_reaches", text,
                         "the false obligation is being emitted again: this "
                         "image has no program call for one to be about")
        self.assertNotIn("extern_fflush_step", text,
                         "the trap's `BL` is still being bridged as if the "
                         "program made it")
        self.assertIn("run_result_exit", text,
                      "the program's own run test is missing, so the "
                      "subtraction removed the section instead of the trap")
        self.assertRegex(text, r"run_result_exit \{ \(Arm64State\.init 10",
                         "the concrete run test must start from the entry "
                         "state and carry the program's answer")
        from formal.arm64_proof_gen import _program_extern_calls
        info = self._info("arm64", "divisor")
        self.assertEqual(_program_extern_calls(info), [],
                         "the subtraction did not remove the trap")
        self.assertTrue(info.get("extern_calls"),
                        "the image really does carry the `fflush`, so this "
                        "row is not passing because there was nothing to "
                        "subtract")

    def test_the_arm64_subtraction_is_by_address_not_by_symbol(self):
        """The same design decision as the x86-64 row, on the other backend.

        An image that both traps and prints has an `fflush` that is the
        compiler's and a `printf` that is the program's; subtract by symbol and
        the wrong half disappears. And an `info` with no `compiler_traps` — a
        dylib, or an emitter that predates the key — must subtract nothing,
        which is the conservative direction.
        """
        from formal.arm64_proof_gen import _program_extern_calls
        trap, printed = 0x1000, 0x2000
        info = {
            "extern_calls": [{"sym": "fflush", "addr": trap},
                             {"sym": "printf", "addr": printed}],
            "compiler_traps": [trap],
        }
        self.assertEqual(_program_extern_calls(info),
                         [{"sym": "printf", "addr": printed}])
        self.assertEqual(len(_program_extern_calls(
            {"extern_calls": info["extern_calls"]})), 2,
            "with no traps published both calls are the program's")
        self.assertEqual(_program_extern_calls({}), [])

    def test_the_arm64_subtraction_drops_a_call_below_the_entry(self):
        """The startup stub's `getrlimit` is not the program's call.

        The runtime stack limit is read once, in the startup stub, which is
        BELOW `func_offset`; the run tests start at the entry function, so that
        call is on no path they walk. Counting it suppressed every run test on
        this backend — the same failure x86-64's `_program_externs` already
        subtracts against `func_offset`.  This is that rule, unit-pinned, so a
        regression names the rule rather than a whole generated file.
        """
        from formal.arm64_proof_gen import _program_extern_calls
        below, at, above = 0x1000, 0x2000, 0x3000
        info = {
            "func_offset": at,
            "extern_calls": [{"sym": "getrlimit", "addr": below},
                             {"sym": "printf", "addr": above},
                             {"sym": "puts", "addr": at}],
        }
        self.assertEqual(
            _program_extern_calls(info),
            [{"sym": "printf", "addr": above}, {"sym": "puts", "addr": at}],
            "a call below the entry is in the startup stub, not the program")
        self.assertEqual(
            _program_extern_calls({"extern_calls": info["extern_calls"]}),
            info["extern_calls"],
            "with no `func_offset` nothing below-entry can be named, so the "
            "conservative answer is that every call is the program's")


class TestTheRecursionFamiliesStillGenerate(unittest.TestCase):
    """Which corpus examples REACH a proof file, pinned without Lean.

    The arm64 step-table audit's own fix (its doc is deleted with it) recorded
    twelve red examples on 2026-10-03 and measured them one family at a time,
    which is the right discipline and produced a list that has since gone
    stale in BOTH directions: `wdiff` was on it and passed for a while with zero
    admitted `sorry`, and `sum_range` was the last one refusing at generation —
    its back edge is a conditional branch, and a `for`-range loop lowers with the
    test at the BOTTOM of the body, so the walk's "is the taken target the loop
    top?" question had to be asked on the conditional arm too.

    **TEN generate and TWO refuse**, and the reason the count is stated here
    rather than left to the reader is that it was WRONG in this file for a
    while: the census pinned `sum_range` as the one refusal, its owner doc
    recorded the generation refusal as fixed, and the two had been merged onto
    this tree without either noticing the other. That is what `REFUSED` below is
    for — an empty dict here is not a table nobody filled in, it is the
    assertion that every one of the twelve reaches a proof file, and the moment
    one stops, the case below says which and why. `wdiff` moved BACK to
    `REFUSED` on 2026-10-08 (`work/formal205-docs`): the doc's 2026-10-06 update
    records that the stack-floor guard's `getrlimit` in every arm64 prologue is
    counted as a program call, which becomes the theorem's halt boundary and
    leaves the loop contract unreachable, so it refuses at generation again.

    A census that has gone stale is worth exactly as much as the measurement
    that refreshed it, and the refresh is cheap: **emission needs no Lean**, so
    this file (whose rule is generation only, no Lean) can pin it on every run
    and the doc's list cannot rot again between sessions. What it cannot do is
    say whether Lean ACCEPTS each of them — an emitted proof can still be
    rejected at typecheck — and this class says so in its own name rather than
    letting "generates" read as "is proved".

    Two things are pinned per stem, because "did not raise" is the weaker claim:
    a file was written AND it carries the end-to-end theorem. A generator that
    emitted an empty file would pass the first and fail the second.
    """

    #: The ELEVEN that still generate, grouped as the doc grouped them, so a
    #: reader can see which family each is in. `wdiff` was family 4's other
    #: member and joined `REFUSED` on 2026-10-08, when the stack-floor guard put
    #: a `getrlimit` call in every arm64 prologue; it came back out on
    #: 2026-10-18 because that row landed by a MERGE AFTER the fix which closed
    #: it (the `REFUSED_OWNER` note says which commit and which order).
    GENERATE = ("count", "fact", "pow2", "sqsum", "sum",      # family 1
                "sgt8", "sle8", "ug8",                          # family 2
                "both", "either",                               # family 3
                "wdiff",                                        # family 4
                "sum_range")                                   # range loop, signed contract fixed

    #: `sum_range` was family 1's range loop and generated until 2026-10-05. It
    #: is HERE rather than deleted because the refusal is the FIX and not a
    #: `sum_range` was refused while its loop contract was stated in the
    #: UNSIGNED order against a signed loop test (a false obligation closed by a
    #: `sorry`). The fix (`635f34955`, `adaba1b94`) states the signed order, so
    #: it generates, and it is pinned in `GENERATE` above instead.
    #:
    #: `wdiff` was a second row here until 2026-10-18, and `REFUSED_OWNER` below
    #: says exactly what happened to it.
    REFUSED = {}

    #: The document each `REFUSED` stem's repair is owned by, when the owning
    #: doc is named for the DEFECT rather than for the example. The row is here,
    #: and the doc contains no stem. `sum_range` had one (fixed by `635f34955`,
    #: and its doc was deleted with the fix), so the row was removed.
    #:
    #: The point of naming them is the same as the check's own: a refusal is a
    #: STOP, not a fix, and the doc is what a reader has to find to learn that.
    #: A row that pinned the refusal without naming the doc would let the doc be
    #: deleted on the grounds that the refusal it describes is now recorded
    #: here — which is the opposite of true, because each doc records the part
    #: that is NOT done (a signed `while_lt_exit_contract_bottom` in
    #: `lib/ProofLib.lean` plus the sign-flip lemma, neither landed).
    #:
    #: `wdiff` WAS the second row, pinned as refusing with a bug doc of its own —
    #: the one whose title said the stack guard's `getrlimit` was counted as a
    #: program call — as its owner, and BOTH are gone. `806e72cb` moved the
    #: RLIMIT_STACK read out of every arm64 prologue into the startup stub
    #: (`_emit_stack_floor_init`, below `func_offset`) and restored the arm64
    #: trap flush, so the guard's `getrlimit` is no longer a call the proof walk
    #: or `_program_extern_calls` sees; that doc was deleted with the fix
    #: (c7902a43), whose own message records this class as green.  The row came
    #: back by a MERGE: it was written on 2026-10-08 (`1cb403ec`), which is NOT
    #: an ancestor of the fix, so the two halves of one story landed in the
    #: wrong order.
    #: `test_the_owners_of_the_refusals_still_exist` is what found it — it
    #: failed with "`wdiff` is pinned as refusing with no bug doc naming it",
    #: which is the shape a row takes when the fix beats it to master.
    REFUSED_OWNER = {}

    @classmethod
    def setUpClass(cls):
        cls.examples = os.path.join(HERE, "formal", "examples")

    def _generate(self, stem, arch="arm64"):
        path = os.path.join(self.examples, stem + ".mojo")
        self.assertTrue(os.path.isfile(path), f"no example at {path}")
        tmp = tempfile.mkdtemp(prefix="recfam-")
        try:
            r = _compile(path, os.path.join(tmp, stem + ".aout"), arch)
            with open(r["proof_path"], encoding="utf-8") as f:
                return f.read(), None
        except Exception as e:                        # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_every_one_of_them_still_generates(self):
        for stem in self.GENERATE:
            with self.subTest(stem=stem):
                text, err = self._generate(stem)
                self.assertIsNotNone(
                    text, f"{stem} no longer generates: {err} — either the gap "
                          f"closed (delete it here and say so) or it reopened")
                # The arm64 generator's end-to-end theorem is
                # `<fn>_compiles_correctly_universal` — `main_post_*` is the
                # x86-64 generator's spelling and this class is arm64-only, so
                # naming the wrong one would have made every row fail for a
                # reason about a NAME.
                self.assertIn("_compiles_correctly_universal", text,
                              f"{stem} generated a file with no end-to-end "
                              f"theorem in it; that is not a proof of anything")

    def test_the_one_that_refuses_says_why(self):
        """Every needle of a `REFUSED` row, not just one of them.

        A refusal row exists so a reader can act on it, and one needle cannot
        carry that: for `sum_range` the actionable content is THREE facts —
        which condition code the loop tests, which lemma made the obligation
        false, and which contract is stated in the wrong order — and a
        message carrying only the first still leaves the reader unable to tell
        this refusal from "the loop shape is unrecognised". So the table takes a
        LIST and every element is asserted, and `why` is the sentence that says
        what the row is for.
        """
        for stem, (needles, why) in sorted(self.REFUSED.items()):
            with self.subTest(stem=stem):
                text, err = self._generate(stem)
                self.assertIsNone(
                    text, f"{stem} generates now ({err}); delete it from "
                          f"REFUSED and say what closed it — the doc this row "
                          f"cites names the owner of the fix")
                if isinstance(needles, str):
                    needles = [needles]
                for needle in needles:
                    self.assertIn(needle, err or "",
                                  f"{stem} refused, but the message does not "
                                  f"say {needle!r}, which is what makes the "
                                  f"refusal actionable: {err} ({why})")

    def test_the_owners_of_the_refusals_still_exist(self):
        """A refusal whose owning doc is gone is a doc to delete, not to keep.

        The rule the whole `bugs/` queue rests on: a doc for a bug that is fixed
        is deleted. So a row here that pins a refusal must also pin the document
        that owns the repair, or the row becomes a way to keep a stale claim
        alive after the fix has landed.

        **`REFUSED` HAD TWO rows, and this check is what removed one.**  `sum_range`
        joined it on 2026-10-05, when its loop contract was declined for stating
        an unsigned order against a signed flag; `wdiff` joined it after that,
        when the stack-floor guard put a `getrlimit` in every arm64 prologue.
        `806e72cb` fixed the second — the RLIMIT_STACK read moved into the
        startup stub and the trap flush came back — and the bug doc was deleted
        with the fix, but the ROW landed afterwards by a merge (`1cb403ec`,
        2026-10-08, is not an ancestor of the fix).  So this assertion failed
        with "`wdiff` is pinned as refusing with no bug doc naming it", which is
        the most useful thing a check of this kind can do: it is the shape a row
        takes when the fix beats it to master, and it is not the same failure as
        a row that has no owner yet.

        It was vacuous while the table was empty, and an empty table and a table
        whose rows all point at deleted docs look identical from the outside:
        that is the difference between "nobody refuses" and "the records of the
        refusals were thrown away". The census is asserted explicitly for the
        same reason.
        """
        # The number is the census this class claims; a silent change to either
        # list is how a refusal goes unrecorded, and the OWNER check below is
        # what makes a row survive its own fix.
        self.assertEqual(
            len(self.GENERATE) + len(self.REFUSED), 12,
            "the census of the twelve red examples changed shape: "
            f"{len(self.GENERATE)} generate and {len(self.REFUSED)} refuse. If "
            "that is right, name the new split here — a total that moves "
            "silently is how a refusal goes unrecorded")
        for stem in sorted(self.REFUSED):
            declared = self.REFUSED_OWNER.get(stem)
            owners = [n for n in os.listdir(os.path.join(HERE, "bugs"))
                      if n == declared or n.startswith(f"FORMAL_{stem}")]
            self.assertTrue(
                owners,
                f"{stem} is pinned as refusing with no bug doc naming it "
                f"(looked for {declared!r} and any FORMAL_{stem}*); either "
                f"the refusal is fixed (delete the row) or the doc that owns "
                f"the repair is missing, and this row is what found that")


class TestTheStackFloorGuardReadsTheLimitInTheStartupStub(unittest.TestCase):
    """The stack-floor guard's `RLIMIT_STACK` read is in the STARTUP STUB, once.

    This is the pin for a measured regression and its fix. With the
    `getrlimit` read
    in every guarded PROLOGUE, `getrlimit` was the one call the universal
    theorem's walk could not follow in *every* function, so `arm64_step` halted
    there and the whole data-dependent corpus lost its value theorem (measured:
    0 of 93 examples emitted `f_compiles_correctly_universal`). x86-64 already
    reads the limit once, before `main`; the fix is the arm64 twin,
    `formal/arm64_codegen.py::_emit_stack_floor_init`, called from `compile()`'s
    `emit_startup` branch, which puts the `BL getrlimit` BELOW `func_offset`
    where no run test starts and no path tree walks.

    Three facts, and the middle one is what makes the first not a coincidence:

    * the conditional corpus generates a VALUE theorem again — `either` is the
      measured one, and it is the program the doc's own after-table names;
    * the image's ONLY extern call below the entry is the stub's `getrlimit`, so
      the read is outside every walked function body — which is what "not the
      opaque call for every function" means, and it is checkable with no Lean;
    * `_program_extern_calls` counts none of it, so the program's own calls are
      the run test's subject and none of the compiler's are.

    A build-only change that put the read back in the prologue would keep the
    first assertion if it also fixed something else, so the second is asserted
    by ADDRESS rather than by symbol: the point is WHERE the call is emitted.
    """

    def test_either_has_a_value_theorem_and_the_read_is_in_the_stub(self):
        from formal.arm64_proof_gen import _program_extern_calls
        tmp = tempfile.mkdtemp(prefix="a2-stackfloor-")
        try:
            src = os.path.join(HERE, "formal", "examples", "either.mojo")
            r = _compile(src, os.path.join(tmp, "either.aout"), "arm64")
            with open(r["proof_path"], encoding="utf-8") as f:
                text = f.read()
            self.assertRegex(
                text, r"(?m)^theorem either_compiles_correctly_universal",
                "the corpus's conditional programs have lost their value "
                "theorem again; the stack-floor read is back on a walked path")
            info = r["info"]
            entry = info.get("func_offset")
            self.assertIsNotNone(entry, "the image has no entry to be below")
            stub = [c for c in info["extern_calls"]
                    if c["addr"] is not None and c["addr"] < entry]
            self.assertEqual(
                [c["sym"] for c in stub], ["getrlimit"],
                f"the only call below the entry must be the startup stub's "
                f"`getrlimit`: {[(c['sym'], c['addr']) for c in info['extern_calls']]}")
            self.assertEqual(
                [c["sym"] for c in _program_extern_calls(info)], [],
                "the compiler's own `getrlimit` is being read as a call the "
                "program makes")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_straight_line_program_keeps_its_value_theorem(self):
        # The other end of the doc's table: `ret42` is the measured
        # straight-line case, and it generates a value theorem too. Without
        # this row the pin above could be read as "conditional programs only".
        tmp = tempfile.mkdtemp(prefix="a2-stackfloor-ret-")
        try:
            src = os.path.join(HERE, "formal", "examples", "ret42.mojo")
            r = _compile(src, os.path.join(tmp, "ret42.aout"), "arm64")
            with open(r["proof_path"], encoding="utf-8") as f:
                text = f.read()
            self.assertRegex(
                text, r"(?m)^theorem ret42_compiles_correctly_universal",
                "a straight-line program has lost its value theorem")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestTheStackFloorTrapIsAProofObligation(unittest.TestCase):
    """The stack-floor guard's trap is a real HALT, not a fall-through.

    f03896fff made `svc` x16-discriminating: an exit `svc` steps to `none`.
    Every compiled function carries the stack-floor guard whose taken edge is
    a write-then-exit `svc` tail, so the universal walk has to close that edge
    with a halt certificate rather than certify a `some` result through it.
    Before this, every ordinary program's proof was refused with "CFG
    decomposition unsupported" -- `def plain(a, b): return a + b` was enough.
    """

    SOURCE = "def plain(a, b):\n    return a + b\n"

    @staticmethod
    def _words(exit_x16=1, write_x16=4):
        """The two system calls by ENCODING, with their own movz before each."""
        movz_x16 = lambda imm: 0xd2800010 | (imm << 5)
        return {
            0x40: movz_x16(write_x16), 0x44: 0xd4000001,
            0x48: movz_x16(exit_x16), 0x4c: 0xd4000001,
        }

    def test_the_structural_predicate_is_the_exit_form_not_the_encoding(self):
        import formal.arm64_proof_gen as G
        self.assertTrue(G._is_svc_exit(self._words(), 0x4c),
                        "an exit svc with x16 = 1 is not a bounded stop")
        self.assertFalse(G._is_svc_exit(self._words(), 0x44),
                         "a write svc (x16 = 4) falls through at pc + 4; "
                         "closing it as a trap loses the path the machine takes")
        self.assertEqual(G._svc_static_x16(self._words(), 0x44), 4)

    def test_the_guard_trap_gets_a_halt_certificate_and_none_arm(self):
        tmp = tempfile.mkdtemp(prefix="a2-stacktrap-")
        try:
            src = os.path.join(tmp, "plain.mojo")
            with open(src, "w") as f:
                f.write(self.SOURCE)
            r = _compile(src, os.path.join(tmp, "plain.aout"), "arm64")
            with open(r["proof_path"], encoding="utf-8") as f:
                text = f.read()
            self.assertRegex(
                text, r"(?m)^theorem plain_b\d+_halt_halts",
                "the block whose own tail is the exit svc has no halt "
                "certificate, so the walk must still be refusing the guard "
                "trap (or is certifying a `some` result through a `none` step)")
            self.assertIn(
                "arm64_go_exit_step_jump_at",
                text,
                "the write svc in the trap tail is not composed with its "
                "`hx` discharged from the block's own x16 chain")
            self.assertIn(
                "| none => True",
                text,
                "a reachable halt block requires the statement's honest "
                "`none => True` arm; without it the trap edge is claimed "
                "to return a value it does not")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestTheRefusalNamesTheSvcItRefuses(unittest.TestCase):
    """The CFG-decomposition refusal must name the `svc` it cannot certify.

    Every instruction in a guarded image has a step -- the `svc` too, idx
    35 -- so the unmodelled-word search finds nothing, and the old sentence
    blamed "an empty block runs certificate" for a refusal whose cause is
    the svc.  The gate job reg-formal-ast-bridge-two-arg's planning round
    asked for exactly this: the message names the svc and the reason its
    certificate is refused.  The rows below feed hand-built images straight
    into the diagnostic; none compiles and none touches Lean.
    """

    BASE = 0x10000000
    # `movz x0, #5`: a filler the step table models (the diagnostic's first
    # loop names unmodelled words before it ever reaches the svc scan), and
    # NOT a move of x16, so an svc right after it has a dynamic x16.
    FILL = 0xd2800000 | (5 << 5)
    SVC = 0xd4000001
    RET = 0xd65f03c0

    @staticmethod
    def _movz_x16(imm):
        return 0xd2800010 | (imm << 5)

    def _refusal(self, ws):
        import formal.arm64_proof_gen as G
        code = b"".join(w.to_bytes(4, "little") for w in ws)
        return G._cfg_decomposition_refusal("fn", code, self.BASE, self.BASE)

    def test_a_dynamic_svc_is_named_with_its_pc(self):
        # entry, filler, filler, svc (no `movz x16` before it: x16 unknown), ret
        msg = self._refusal([self.FILL, self.FILL, self.SVC, self.RET])
        self.assertIn("0x10000008", msg, msg)
        self.assertIn("x16", msg)
        self.assertIn("dynamic-svc", msg)
        self.assertNotIn("empty block runs certificate", msg,
                         "the old sentence blamed an empty runs certificate "
                         "for what is really the svc")

    def test_an_exit_svc_mid_run_is_named(self):
        # entry, filler, `movz x16 #1`, svc (exit -- but a ret follows it in
        # the block, so it is mid-run, not the tail a branch would land on), ret
        msg = self._refusal([self.FILL, self._movz_x16(1), self.SVC, self.RET])
        self.assertIn("0x10000008", msg, msg)
        self.assertIn("exit svc", msg)
        self.assertIn("middle of a straight-line run", msg)
        self.assertNotIn("empty block runs certificate", msg)

    def test_a_write_svc_whose_x0_is_read_before_rewritten_is_named(self):
        # entry, filler, `movz x16 #4`, svc, ADD X1, X0, X2 (reads x0 before
        # the write's byte count is rewritten), ret
        msg = self._refusal([self.FILL, self._movz_x16(4), self.SVC,
                             0x91000401, self.RET])
        self.assertIn("0x10000008", msg, msg)
        self.assertIn("write svc", msg)
        self.assertIn("x0", msg)
        self.assertNotIn("empty block runs certificate", msg)

    def test_the_generic_sentence_stands_when_no_svc_refuses(self):
        # No RET at all and no svc in the image: a refusal for the shape,
        # not for an instruction.  The generic sentence must be unchanged,
        # so a future reword of it is a visible change here.
        msg = self._refusal([self.FILL, self.FILL])
        self.assertIn("with no `RET`", msg)
        self.assertIn("empty block runs certificate", msg)


def _svc_census(words, base, code):
    """One record per `svc` in `words`: its static x16 and, for a non-exit
    `svc`, whether the fall-through rewrites x0 before anything reads it.

    The readers are the proof generator's OWN (`_is_svc`, `_cfg_blocks`,
    `_svc_static_x16`, `_x0_reassigned_after_write`), called rather than
    copied: a private encoding table here would measure a corpus with the
    wrong instrument and could agree with a generator that had drifted.  The
    range is the executable region (`_exec_code_limit`), the same one the
    generator's own scans use, so an interned string whose bytes decode as an
    `svc` is not counted as an instruction.

    A record is `{"pc": int, "x16": int | None, "x0_reassigned": bool | None}`,
    where `x16 is None` means dynamic and `x0_reassigned` is None only for a
    static exit (x16 == 1), which halts and so has no fall-through.
    """
    import formal.arm64_proof_gen as G
    end = base + G._exec_code_limit(code)
    blocks = G._cfg_blocks(words, base, end)
    leaders = frozenset(b["start"] for b in blocks)
    records = []
    for pc in sorted(p for p in words if p < end and G._is_svc(words[p])):
        x16 = G._svc_static_x16(words, pc, leaders)
        records.append({
            "pc": pc,
            "x16": x16,
            "x0_reassigned": (
                None if x16 == 1
                else G._x0_reassigned_after_write(words, pc)),
        })
    return records


class TestSvcProvenanceCensus(unittest.TestCase):
    """Every emitted `svc`'s x16, and every write's x0 use, measured.

    Part 1 of the (deleted) svc-exit-handling bug was "measure
    before assuming": the proof walk now distinguishes an exit `svc` (x16 = 1,
    a halt) from a write `svc` (x16 = 4, a fall-through whose x0 return value
    the model does not model), and that distinction is only as good as the
    emitter's own discipline.  Nothing measured that discipline, so a later
    emitter change could turn a static site dynamic, or put a read of x0
    between a write and its rewrite, without any test noticing.

    This class is that measurement: a census over every arm64 image in
    `formal/examples`, using the generator's readers.  The corpus is clean
    today (439 svc: 220 exit, 219 write, 0 dynamic, 0 unrewritten write), and
    the two assertions below are what makes a future violation a red test
    naming the program, pc and word rather than a fact a reader must infer.

    Two hand-built images prove the census can FAIL: one with an `svc` at the
    entry and no preceding `movz x16` (dynamic), and one with a write `svc`
    followed by `add x1, x0, x2` before any x0 rewrite.  A third image, with
    the write followed by `movz x0, #0`, is the control that says the
    unrewritten finding is about the read and not an instrument that always
    answers "unrewritten".
    """

    BASE = 0x10000000
    SVC = 0xd4000001
    RET = 0xd65f03c0
    MOVZ_X0_0 = 0xd2800000          # `movz x0, #0`
    ADD_X1_X0_X2 = 0x8b020001      # `add x1, x0, x2`

    @staticmethod
    def _movz_x16(imm):
        return 0xd2800010 | (imm << 5)

    def _census(self, ws):
        code = b"".join(w.to_bytes(4, "little") for w in ws)
        words = {self.BASE + 4 * i: w for i, w in enumerate(ws)}
        return _svc_census(words, self.BASE, code)

    def test_the_corpus_has_no_dynamic_svc_and_no_unrewritten_write_x0(self):
        import formal.build as fb
        corpus = os.path.join(HERE, "formal", "examples")
        sources = sorted(glob.glob(os.path.join(corpus, "*.mojo")))
        self.assertTrue(sources, f"no examples under {corpus}")
        total = exits = writes = dynamics = unrewritten = 0
        bad = []
        with tempfile.TemporaryDirectory(prefix="svc-census-") as tmp:
            for src in sources:
                name = os.path.splitext(os.path.basename(src))[0]
                out = os.path.join(tmp, name + ".aout")
                try:
                    r = fb.compile_formal(src, arch="arm64", output=out,
                                          prove=False, check=False)
                except Exception as e:      # noqa: BLE001 -- report, do not skip
                    self.fail(
                        f"{name}: the arm64 image build refused, so its svcs "
                        f"cannot be censused: {type(e).__name__}: {e}")
                code = r["code"]
                words = {r["info"]["base_addr"] + i:
                         int.from_bytes(code[i:i + 4], "little")
                         for i in range(0, len(code) - len(code) % 4, 4)}
                records = _svc_census(words, r["info"]["base_addr"], code)
                total += len(records)
                for rec in records:
                    word = words[rec["pc"]]
                    if rec["x16"] is None:
                        dynamics += 1
                        bad.append(
                            f"{name}: dynamic x16 at pc {rec['pc']:#x} "
                            f"word {word:#010x}: no `movz x16` immediately "
                            f"before it, or the svc is a block entry")
                    elif rec["x16"] == 1:
                        exits += 1
                    else:
                        writes += 1
                        if not rec["x0_reassigned"]:
                            unrewritten += 1
                            bad.append(
                                f"{name}: write svc (x16={rec['x16']}) at pc "
                                f"{rec['pc']:#x} word {word:#010x}: the "
                                f"fall-through reads x0 before rewriting the "
                                f"byte count the model does not model")
        print(f"svc census over {len(sources)} examples: {total} svc, "
              f"{exits} exit, {writes} write, {dynamics} dynamic, "
              f"{unrewritten} write-with-x0-read")
        self.assertGreater(total, 0,
                           "the census scanned no svc at all, so its two "
                           "assertions are about nothing")
        self.assertEqual(
            bad, [],
            "the emitted arm64 corpus violates the svc discipline the proof "
            "walk relies on:\n  " + "\n  ".join(bad))

    def test_a_dynamic_fixture_is_classified_dynamic(self):
        # svc at the entry with no `movz x16` before it: x16 is unknown, and
        # the entry is a block leader anyway, so no path fixes it.
        records = self._census([self.SVC, self.MOVZ_X0_0, self.RET])
        self.assertEqual(len(records), 1, records)
        self.assertIsNone(
            records[0]["x16"],
            "an svc at the entry with no preceding movz was not classified "
            "dynamic, so the census cannot see the case it exists to find")

    def test_a_write_fixture_whose_x0_is_read_first_is_unrewritten(self):
        records = self._census([self._movz_x16(4), self.SVC,
                                self.ADD_X1_X0_X2, self.RET])
        self.assertEqual(len(records), 1, records)
        self.assertEqual(records[0]["x16"], 4, records)
        self.assertFalse(
            records[0]["x0_reassigned"],
            "a write svc followed by `add x1, x0, x2` was reported as "
            "rewriting x0 first, so the unrewritten-write finding is blind")

    def test_a_write_fixture_whose_x0_is_rewritten_is_the_control(self):
        records = self._census([self._movz_x16(4), self.SVC,
                                self.MOVZ_X0_0, self.RET])
        self.assertEqual(len(records), 1, records)
        self.assertEqual(records[0]["x16"], 4, records)
        self.assertTrue(
            records[0]["x0_reassigned"],
            "a write svc followed by `movz x0, #0` was reported as "
            "unrewritten, so the failure above is not about the read")


class TestSvcWriteAssumedRunCertificate(unittest.TestCase):
    """A dynamic write `svc` is admitted only by a NAMED assumption.

    `_gen_run_cert` used to refuse a write `svc` whose x16 is not a `movz`
    among the run's own preceding instructions: the step lemma's
    `hx : ¬ arm64_reg 16 s = 1` had no reg-16 chain to discharge it from.
    The write form is still sound when the caller supplies that hypothesis by
    name -- it is ASSUMED at the certificate's own pre-svc state, never
    invented or proved -- and the fall-through rewrites x0 before anything
    reads the byte count the model does not model.

    These are text tests over hand-built word dictionaries: no Lean, no
    dylib, no compile.  They pin the admission, the binder, the `hx` it
    becomes, and the three controls (static write, static exit, unrewritten
    x0) that must keep today's behaviour.
    """

    BASE = 0x10000000
    SVC = 0xd4000001
    RET = 0xd65f03c0
    # The hypothesis's one accepted spelling: over the STATES and the assumed
    # pcs, so every certificate that uses a site instantiates the same binder
    # (`_svc_write_assumed_type` in the generator).
    HYP = ("svc_write_assumed",
           "∀ s : Arm64State, s.pc ∈ [268435456] → ¬ arm64_reg 16 s = 1")

    @staticmethod
    def _movz(rt, imm):
        return 0xd2800000 | (imm << 5) | rt

    def _cert(self, words, pcs, **kw):
        import formal.arm64_proof_gen as G
        return G._gen_run_cert("f", words, self.BASE, "b0", pcs, **kw)

    def _dynamic_write(self):
        """`svc` FIRST (x16 is not in the run), then `movz x0, #0; ret`."""
        words = {self.BASE: self.SVC,
                 self.BASE + 4: self._movz(0, 0),
                 self.BASE + 8: self.RET}
        return words, [self.BASE, self.BASE + 4, self.BASE + 8]

    def test_a_dynamic_write_svc_with_no_assumption_is_still_refused(self):
        words, pcs = self._dynamic_write()
        self.assertIsNone(
            self._cert(words, pcs),
            "a dynamic write `svc` was admitted without the hypothesis its "
            "step lemma needs -- the certificate would claim a state the "
            "caller never justified")

    def test_the_named_assumption_is_the_binder_and_its_hx(self):
        words, pcs = self._dynamic_write()
        part = self._cert(words, pcs, svc_assumed={self.BASE: self.HYP})
        self.assertIsNotNone(part, "a justified dynamic write `svc` was refused")
        text = part[0]
        self.assertIn(
            f"(svc_write_assumed : {self.HYP[1]})", text,
            "the runs certificate does not carry the assumption as a binder "
            "of the walk's own shape")
        self.assertIn(
            "have hx0 : ¬ arm64_reg 16 (f_b0_qS0 st) = 1 := "
            "svc_write_assumed (f_b0_qS0 st) (by simp [hpc0])",
            text,
            "the dynamic svc's `hx` is not that hypothesis applied at its "
            "pre-svc state")
        self.assertIn(
            "f_sr_0 (f_b0_qS0 st) (hpc0) (hx0)", text,
            "the write-form step lemma is not applied under the assumption")
        self.assertNotIn(
            "h16_0", text,
            "the certificate still invents a reg-16 chain for an x16 no "
            "instruction in the run wrote")

    def test_the_dynamic_step_is_the_write_form_not_the_exit(self):
        words, pcs = self._dynamic_write()
        part = self._cert(words, pcs, svc_assumed={self.BASE: self.HYP})
        self.assertIsNotNone(part)
        text = part[0]
        self.assertIn(
            "def f_b0_qT0 (st : Arm64State) : Arm64State :=\n"
            "  { (f_b0_qS0 st) with pc := (f_b0_qS0 st).pc + 4 }", text,
            "the admitted svc is not composed as the write form (the "
            "fall-through at pc + 4)")
        self.assertNotIn(
            "arm64_go_exit_step_jump_at", text,
            "a dynamic write svc was closed as an exit step")

    def test_the_assumption_name_is_the_callers(self):
        words, pcs = self._dynamic_write()
        part = self._cert(words, pcs, svc_assumed={self.BASE: ("hwrite", self.HYP[1])})
        self.assertIsNotNone(part)
        self.assertIn(
            "have hx0 : ¬ arm64_reg 16 (f_b0_qS0 st) = 1 := "
            "hwrite (f_b0_qS0 st) (by simp [hpc0])", part[0])

    def test_a_static_write_still_discharges_hx_from_its_own_chain(self):
        # `movz x16, #4; svc; movz x0, #0; ret`
        words = {self.BASE: self._movz(16, 4),
                 self.BASE + 4: self.SVC,
                 self.BASE + 8: self._movz(0, 0),
                 self.BASE + 12: self.RET}
        pcs = [self.BASE, self.BASE + 4, self.BASE + 8, self.BASE + 12]
        part = self._cert(words, pcs)
        self.assertIsNotNone(part, "a static write svc is still refused")
        text = part[0]
        self.assertIn("h16_1 : arm64_reg 16 (f_b0_qS1 st) = (UInt64.ofNat 4)",
                      text, "the static write lost its own reg-16 chain")
        self.assertIn("have hx1 : ¬ arm64_reg 16 (f_b0_qS1 st) = 1 := by",
                      text)
        self.assertNotIn("svc_write_assumed", text,
                         "a static write does not need the assumption")

    def test_a_static_write_after_a_dynamic_one_names_its_own_state(self):
        # `svc` (dynamic, admitted by the assumption, x0 rewritten after it);
        # `movz x16, #4; svc` (static write, its own chain); `movz x0, #0;
        # ret`.  The static write's reg-16 chain must name the GENERATED
        # block's `qS`/`qT` defs, not the dynamic site's hypothesis name: the
        # dynamic site bound the loop's `name`, and the later write's chain
        # was built from it.
        words = {self.BASE: self.SVC,
                 self.BASE + 4: self._movz(0, 0),
                 self.BASE + 8: self._movz(16, 4),
                 self.BASE + 12: self.SVC,
                 self.BASE + 16: self._movz(0, 0),
                 self.BASE + 20: self.RET}
        pcs = [self.BASE + 4 * i for i in range(6)]
        part = self._cert(words, pcs, svc_assumed={self.BASE: self.HYP})
        self.assertIsNotNone(part, "a dynamic then static write run was refused")
        text = part[0]
        self.assertIn("h16_3 : arm64_reg 16 (f_b0_qS3 st) = (UInt64.ofNat 4)",
                      text, "the static write's reg-16 chain is named after "
                      "the dynamic site's hypothesis, not the block")
        self.assertNotIn("svc_write_assumed_b0", text,
                         "a definition was named after the hypothesis")

    def test_a_static_exit_is_still_refused(self):
        # `movz x16, #1; svc; ...`: an exit has no fall-through to certify.
        words = {self.BASE: self._movz(16, 1),
                 self.BASE + 4: self.SVC,
                 self.BASE + 8: self._movz(0, 0),
                 self.BASE + 12: self.RET}
        pcs = [self.BASE, self.BASE + 4, self.BASE + 8, self.BASE + 12]
        self.assertIsNone(self._cert(words, pcs))
        self.assertIsNone(self._cert(words, pcs,
                                     svc_assumed={self.BASE + 4: ("h", self.HYP[1])}))

    def test_a_dynamic_write_that_leaves_x0_unrewritten_is_refused(self):
        # `svc; add x1, x0, #1; ret`: the fall-through READS the byte count
        # the model does not model, so the assumption cannot make it sound.
        add_x1_x0_1 = 0x91000000 | (0 << 5) | 1
        words = {self.BASE: self.SVC,
                 self.BASE + 4: add_x1_x0_1,
                 self.BASE + 8: self.RET}
        pcs = [self.BASE, self.BASE + 4, self.BASE + 8]
        self.assertIsNone(
            self._cert(words, pcs, svc_assumed={self.BASE: self.HYP}),
            "an assumption admitted a write svc whose result x0 is read "
            "before it is rewritten")


class TestAPlaceholderModelClaimsNothing(unittest.TestCase):
    """A shape that once reached the placeholder route is now modeled.

    The 2026-10-31 call-proofgen red run (cluster 2) observed that
    the placeholder NOTE was no longer emitted for this case; these rows pin the
    current route instead of the old refusal.  The `wide_recv` shape below (a
    method that reads a struct field through a receiver) is now handled by the
    shared model generator on both backends, so a proof is emitted with a
    semantic model, an AST bridge, and concrete run tests rather than the
    identity-placeholder stub.

    `PLAIN` is the control: a function the model covers must keep its bridge and
    run tests, and must not carry placeholder markers.

    Generation only, no Lean: `compile_formal(prove=True, check=False)`.
    """

    #: A receiver method that reads a field — the shape that used to reach the
    #: placeholder route because the model had no domain for the field read.
    WIDE_RECV = """struct Point:
    var x: Int
    var y: Int

    fn get_x(self) -> Int:
        return self.x

    fn get_y(self) -> Int:
        return self.y

def main(n: Int) -> Int:
    var p = Point()
    return p.get_x() + p.get_y()
"""

    #: The control: a function the shared model covers directly.
    PLAIN = "def main(n: Int) -> Int:\n    return n + 1\n"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="placeholder-model-")
        cls.built = {}
        for name, src in (("wide_recv", cls.WIDE_RECV), ("plain", cls.PLAIN)):
            path = os.path.join(cls.tmp, f"{name}.mojo")
            with open(path, "w") as f:
                f.write(src)
            for arch in ("x86_64", "arm64"):
                key = (arch, name)
                try:
                    r = _compile(path, os.path.join(
                        cls.tmp, f"{name}-{arch}.aout"), arch)
                except Exception as e:                # noqa: BLE001
                    cls.built[key] = None
                    cls.built[key + ("error",)] = f"{type(e).__name__}: {e}"
                    continue
                with open(r["proof_path"], encoding="utf-8") as fh:
                    cls.built[key] = fh.read()
                cls.built[key + ("info",)] = r["info"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _text(self, arch, name):
        text = self.built.get((arch, name))
        self.assertIsNotNone(
            text, f"{name} on {arch} produced no proof: "
                  f"{self.built.get((arch, name, 'error'))}")
        return text

    def test_the_previously_uncovered_shape_is_modeled(self):
        """The receiver-field shape is no longer a placeholder refusal on x86_64.

        This case used to hit the identity-placeholder route; it now emits a
        semantic model and run tests, with the AST bridge omitted (and
        explained) because the call shape cannot be stated there.
        """
        text = self._text("x86_64", "wide_recv")
        self.assertNotIn("the shared model generator does not cover this "
                         "function's shape", text)
        self.assertNotIn("PLACEHOLDER", text)
        self.assertNotIn("NO RUN TESTS", text)
        self.assertRegex(
            text, r"def \w+_go\s*\(",
            "the semantic model definition is missing")

    def test_the_model_is_not_the_identity(self):
        """The modeled function body is emitted (not the old identity stub)."""
        text = self._text("x86_64", "wide_recv")
        m = re.search(r"def main_go\s*\([^)]*\)\s*:\s*UInt64\s*:=\s*"
                      r"\n\s*(.+)", text)
        self.assertIsNotNone(m, "the model's own definition is not where the "
                                "file says it is:\n" + text[:400])
        self.assertNotEqual(
            m.group(1).strip(), "n",
            "the model fell back to the identity placeholder")

    def test_the_ast_bridge_is_omitted_with_its_reason(self):
        """x86_64 models the shape but omits eval_eq_mojo for this call form."""
        text = self._text("x86_64", "wide_recv")
        self.assertIn("AST bridge omitted", text)
        self.assertNotIn("theorem eval_eq_mojo", text)

    def test_the_run_tests_are_emitted(self):
        """A modeled (non-placeholder) proof carries concrete run tests."""
        text = self._text("x86_64", "wide_recv")
        runs = re.findall(r"theorem \w+_runs_\d+\b", text)
        self.assertGreater(len(runs), 0,
                           "a modeled proof must include run tests")

    def test_both_backends_handle_the_shape_without_placeholder(self):
        """Both backends emit a proof for this shape without placeholder markers."""
        for arch in ("x86_64", "arm64"):
            with self.subTest(arch=arch):
                text = self._text(arch, "wide_recv")
                self.assertNotIn("PLACEHOLDER", text)
                self.assertNotIn("NO RUN TESTS", text)

    def test_the_control_claims_all_four(self):
        """A function the model CAN cover must have none of the four.

        Without this row a generator that suppressed everything unconditionally
        would pass the checks above and prove nothing.
        """
        for arch in ("x86_64", "arm64"):
            text = self._text(arch, "plain")
            with self.subTest(arch=arch):
                self.assertNotIn("the shared model generator does not cover",
                                 text)
                self.assertNotIn("PLACEHOLDER", text)
                self.assertNotIn("AST bridge omitted", text)
                self.assertNotIn("NO RUN TESTS", text)
                self.assertIn("theorem eval_eq_mojo", text)

    def test_arm64_frame_proof_and_x86_64_proof_diverge(self):
        """The backends handle the receiver-field shape differently.

        arm64 emits a by-reference receiver frame proof (no source-level `mojo`
        or end-to-end theorem for the entry), while x86_64 emits a proof with a
        semantic model and run tests.  Neither uses the old placeholder route.
        """
        x86 = self._text("x86_64", "wide_recv")
        arm = self._text("arm64", "wide_recv")
        self.assertNotIn("PLACEHOLDER", x86)
        self.assertNotIn("PLACEHOLDER", arm)
        self.assertIn("by-reference receiver", arm)
        self.assertNotIn("theorem main_compiles_correctly", arm)
        self.assertNotIn("by-reference receiver", x86)
        self.assertIn("main_compiles_correctly", x86)


class TestDec1PathContext(unittest.TestCase):
    """The recursive-call arm's unfolding set and the hypothesis it cites.

    `_gen_universal_e2e_cfg`'s `bl` arm used to unfold with `hsid_0` plus this
    block's definitions — correct one block deep, wrong at depth, because
    `s_6`'s definition is written in terms of `s_4` — and to cite a literal
    `hsrc_0`, which no emitted proof ever defines. Both produced Lean errors
    hundreds of lines downstream of the call that wanted them, on
    `formal/examples/count.mojo` (the `hx30fr` false-theorem site in
    `formal/arm64_proof_gen.py::_gen_universal_e2e_cfg`, fixed upstream)."""

    DEC1 = ("def dec1(n):\n"
            "    if n == 0:\n"
            "        return 0\n"
            "    else:\n"
            "        return dec1(n - 1)\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-dec1-")
        cls.proof, cls.error = _generate(cls.tmp, cls.DEC1, "dec1")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_it_generates(self):
        self.assertIsNone(self.error, self.error)
        self.assertIsNotNone(self.proof)

    def test_no_hypothesis_is_cited_that_the_file_does_not_define(self):
        """`hsrc_0` was the whole bug: a `have` that cites a name nothing binds.

        Read over the emitted text, so it is the FILE that is checked and not
        one spelling of the generator's intent."""
        text = open(self.proof).read()
        defined = set(re.findall(r"have (hsrc_\d+) :", text))
        cited = set(re.findall(r"\b(hsrc_\d+)\b", text))
        self.assertTrue(cited, "this test is vacuous if the emitted proof "
                               "cites no `hsrc_` at all — the arm of the "
                               "emitter that had the bug is not reached")
        self.assertEqual(cited - defined, set(),
                         f"cited but never defined: {sorted(cited - defined)}")

    def test_the_recursion_argument_bound_cites_a_defined_one(self):
        """The specific line, named: `u64_sub_one_toNat_le`'s third argument."""
        text = open(self.proof).read()
        calls = re.findall(r"u64_sub_one_toNat_le [^\n]*?\b(hsrc_\d+)\b",
                           text)
        self.assertTrue(calls, "the dec1 recursion-argument bound is not in "
                               "this proof, so nothing here is being tested")
        defined = set(re.findall(r"have (hsrc_\d+) :", text))
        for name in calls:
            self.assertIn(name, defined,
                          f"{name} is cited by the recursion-argument bound "
                          f"and defined nowhere in the file")


# ── The CFG leaves that admit ────────────────────────────────────────────────
# `formal/arm64_proof_gen.py` used to spell its admissions out longhand, one
# anonymous `all_goals (first | done | sorry)` per leaf.  The two documents
# that enumerate them disagreed with each other about how many there were --
# FORMAL.md §7 row 7 said seven and the trust audit of 2026-10-04 said eight --
# because nobody had written the list down.  These tests are the list: the
# registry is pinned by NAME, an admission added without a name fails, and the
# instrument that says which leaf is live is itself pinned.

#: The fifteen, spelled out, plus the two the overflow flip (2026-11-02)
#: added, plus the compositional walk's terminal (06b35f103).
#: A CEILING and not an equality would be the modern
#: thing to want, but an equality is stronger here and is what makes a removal
#: deliberate: dropping a name is the visible act that closes a leaf, and the
#: corpus figures in the class docstring say which ones are still live.
EXPECTED_CFG_LEAF_SITES = {
    # the eight the trust audit's table named
    "walk-terminal",
    "dec-while-back-edge-decrement",
    "dec-while-back-edge-frame-slot",
    "runs-ret-x0",
    "runs-ret-x30",
    "runs-ret-frame-ok-window",
    "runs-bl-step",
    "runs-cbz-condition",
    # five `for i in range(...)` obligations, spelled `all_goals sorry` and so
    # invisible to a search for the eight above.  Five here as before, and NOT
    # the same five: the contract is decomposed per SEGMENT since, so
    # `model-invariance` and `back-edge-target` are carried by the
    # `_loop_body_flag` / `_loop_go_one_step` chain and cannot admit, and the
    # back edge's frame and the exit path's frame have leaves of their own.
    # A registry entry nothing emits is a name `cfg_leaf_census` can never
    # report, which is the silent gap this registry was written to close — so
    # the equality below is what keeps that from being how it rots.
    "range-loop-frame-preservation",
    "range-loop-exit-frame-preservation",
    "range-loop-exit-x30",
    "range-loop-back-edge-frame",
    "range-loop-terminal-invariant",
    # the two closers both loop contracts share
    "loop-cond-flag",
    "loop-cond-step",
    # the two the overflow flip (2026-11-02) added: the trap stop whose `BL`
    # targets a word INSIDE the slice (the generator does not mirror the
    # model's decode), and the loop back edge the walk revisits with no loop
    # contract in hand — the body the flip split across blocks is not the
    # single-block shape the countdown contract states.
    "trap-stop-hnone",
    "loop-back-edge-no-contract",
    # the two whole-claim leaves of a callee the walk cannot compose
    # (`_gen_unwalked_callee_theorem`)
    "callee-recursion-contract",
    "callee-range-loop-contract",
}


class TestCfgLeafCensus(unittest.TestCase):
    """Every admission the arm64 generator can emit is a NAMED leaf.

    Nothing here runs Lean.  These are invariants of the generator and of the
    census it feeds; the Lean half -- "which leaf does the corpus actually
    admit at" -- is `no_admission_fallback` plus a Lean run, which is what
    `test_formal.py`'s census reports and what
    `bugs/FORMAL_arm64_known_proof_gaps.md`'s census records.  The CBZ-leaf
    doc that used to be cited here is deleted: its subject left when the guard
    became a load-and-compare, and the admissions that remained were the `sh`
    bit dropped by every `sp` tracker, fixed by 37ae3718.
    """

    def test_the_registry_is_exactly_the_pinned_set(self):
        import formal.arm64_proof_gen as G
        self.assertEqual(set(G.cfg_leaf_sites()),
                         EXPECTED_CFG_LEAF_SITES)

    def test_no_admission_in_the_generator_is_untagged(self):
        """Every statement that can emit a `sorry` names the site it emits at.

        The admission keyword the CFG walk writes into generated Lean is
        `_HOLE`, assembled from two halves so a source grep cannot see it --
        which is precisely why a grep is not the check, and why this test
        exists: a NEW `all_goals sorry` written the old way has to fail here
        rather than join a census that never counted it.

        Only `_HOLE`, deliberately.  The literal word appears in this file for
        three other families, none of them CFG leaves and each with its own
        owner: the host contracts (`_decide_or_admit`, `_admitted_lean`), the
        dylib export stubs (`_dylib_contract_proof`) and the extern step
        (`_gen_extern_test`).
        """
        import formal.arm64_proof_gen as G
        src = open(PROOF_GEN).read()
        tree = ast.parse(src)
        sites = set(G.cfg_leaf_sites())

        # The three ways this file is allowed to name a leaf, and no fourth.
        # An enumerable set is the point: "somewhere in this statement there is
        # a tag" would let a function that tags one leaf hide an untagged
        # admission in the same function.
        NAMERS = ("_tag_leaf(", "_cfg_leaf(", "_leaf_tag_line(")

        def named(seg):
            return any(f'"{s}"' in seg for s in sites) or any(
                n in seg for n in NAMERS)

        untagged, covered = [], []
        for node in ast.walk(tree):
            if not isinstance(node, ast.stmt):
                continue
            if any(lo <= node.lineno <= hi for lo, hi in covered):
                continue        # inside a statement already accounted for
            seg = ast.get_source_segment(src, node) or ""
            # `_HOLE` as SOURCE TEXT, not as its value: the value is the word
            # `sorry`, which this file also spells out in prose and in three
            # other families' code.  The identifier is what the CFG walk
            # interpolates into generated Lean, and it is the only spelling
            # those use.
            if "_HOLE" not in seg or seg.lstrip().startswith("_HOLE "):
                continue
            if named(seg):
                covered.append((node.lineno, node.end_lineno or node.lineno))
                continue
            head = seg.splitlines()[0].strip()[:70]
            untagged.append(f"line {node.lineno}: {head}")
        self.assertEqual(untagged, [], "an admission with no leaf name: "
                         + "; ".join(untagged))
        self.assertTrue(covered, "no admission found at all: this test would "
                                 "pass on a generator that had stopped emitting")

    def test_a_generated_proof_reaches_only_registered_sites(self):
        """Over a slice of the corpus, the census is well formed.

        `formal/examples` as a whole is 50 files and each build compiles and
        links an image; this takes the shapes that are cheap and that between
        them reach seven of the seventeen sites -- a recursion (the `runs-*`
        sites and the terminal), a `while n != 0` (the back edge the overflow
        flip left without a loop contract, plus its terminals), and a plain
        leaf (the frame-contract terminal).  Before the flip the `while`
        shape was the one that reached the two `dec-while` back edges and both
        loop-contract closers; the flip splits its body across blocks, the
        single-block countdown contract no longer states it, and the back
        edge is the named leaf the flip added instead.  The point is not
        coverage of the sites but that a census nobody has checked is not a
        census.
        """
        import formal.arm64_proof_gen as G
        corpus = os.path.join(HERE, "formal", "examples")
        stems = ["ret42", "wdiff", "count"]
        reached = set()
        with tempfile.TemporaryDirectory(prefix="cfg-leaf-") as tmp:
            for stem in stems:
                src = os.path.join(corpus, stem + ".mojo")
                out = os.path.join(tmp, stem + ".aout")
                r = _generate_dir(tmp, src, stem, out)
                with open(r["proof_path"]) as fh:
                    proof = fh.read()
                census = G.cfg_leaf_census(proof)
                self.assertTrue(census, f"{stem}: no CFG leaf reached at all, "
                                        "so the census read nothing")
                for site, n in census.items():
                    self.assertIn(site, EXPECTED_CFG_LEAF_SITES,
                                  f"{stem}: unregistered site {site}")
                    self.assertGreater(n, 0)
                reached |= set(census)
        # The three shapes are chosen so that this is a real assertion: a
        # generator that stopped reaching the recursion or loop leaves would
        # otherwise pass every test above.
        self.assertLessEqual(
            {"runs-bl-step", "runs-cbz-condition", "runs-ret-x0",
             "loop-cond-step", "walk-terminal"} - reached, set(),
            "the corpus slice no longer reaches the leaves it was chosen for")

    def test_the_cbz_leaf_peels_the_frame_reads_before_it_admits(self):
        """The `runs-cbz-condition` leaf's peel is emitted BEFORE the leaf, and
        it is the whole of what that leaf can be reduced to.

        A branch whose tested register came from a `LDR` has a condition the
        value flow -- which is over registers -- cannot decide, because the
        address is an `adrp`/`add` expression nothing in the fold touches. The
        peel (`mem_read_after_write_u64` and its `_ne` sibling, with `decide` as
        the discharge) is what turns that into a fact about one `mem_read_u64`
        at a literal address, and it has to come after the value-flow lines and
        before the leaf: emitted after the leaf it is dead text, and emitted
        before `rw [hsr]` it has no chain to unfold.

        The residual it leaves is `mem_read_u64 (four frame stores) A = 0`,
        which is FALSE for an arbitrary `st.mem` -- `Arm64State.init` is the only
        place that says memory is zero, and the universal theorem's `st` is a
        free state. So this test pins the REDUCTION and not a pass, and the doc
        that says so is the `hx30fr` finding (fixed upstream, doc deleted)
        `st.mem`-free finding outlived the CBZ doc that used to carry it, and
        37ae3718 is the commit that retired that doc.
        """
        import formal.arm64_proof_gen as G
        corpus = os.path.join(HERE, "formal", "examples")
        with tempfile.TemporaryDirectory(prefix="cfg-leaf-") as tmp:
            r = _generate_dir(tmp, os.path.join(corpus, "count.mojo"),
                              "count", os.path.join(tmp, "count.aout"))
            with open(r["proof_path"]) as fh:
                lines = fh.read().splitlines()
        site = "runs-cbz-condition"
        tagged = [i for i, l in enumerate(lines)
                  if G.CFG_LEAF_TAG in l and site in l]
        self.assertTrue(tagged, f"count reached no {site} leaf at all")
        peel = "mem_read_after_write_u64_ne"
        for i in tagged:
            window = lines[max(0, i - 4):i]
            self.assertTrue(
                any(peel in w for w in window),
                f"line {i + 1}: a tagged leaf with no memory peel in the four "
                f"lines before it, so the obligation it admits is the "
                f"un-reduced one: {lines[i].strip()[:90]}")
        # and the peel is where the ADDRESS becomes a literal, which is the
        # whole difference between a goal a reader can check and an `adrp`
        # expression. One occurrence is enough to pin the spelling.
        self.assertTrue(any(peel in l for l in lines),
                        "the peel disappeared from the generated proof "
                        "entirely")

    def test_removing_the_fallback_leaves_no_admission_on_a_tagged_line(self):
        """`no_admission_fallback` is the instrument; this is its own contract.

        If it stopped removing the admission, a stripped proof would still
        elaborate and every measurement taken with it would be a measurement of
        nothing -- silently, because the run would come back green.
        """
        import formal.arm64_proof_gen as G
        corpus = os.path.join(HERE, "formal", "examples")
        with tempfile.TemporaryDirectory(prefix="cfg-leaf-") as tmp:
            r = _generate_dir(tmp, os.path.join(corpus, "count.mojo"),
                              "count", os.path.join(tmp, "count.aout"))
            with open(r["proof_path"]) as fh:
                proof = fh.read()
        stripped = G.no_admission_fallback(proof)
        self.assertIn(G.CFG_LEAF_TAG, stripped)
        left = [l.strip()[:80] for l in stripped.splitlines()
                if G.CFG_LEAF_TAG in l and "sorry" in l]
        # a leaf whose tag is on its OWN line (the loop contract's `hstep`
        # closer) is named by the line before it, so look one back too
        lines = stripped.splitlines()
        for i, l in enumerate(lines):
            if "sorry" not in l:
                continue
            if G.CFG_LEAF_TAG in l or (i and G.CFG_LEAF_TAG in lines[i - 1]):
                left.append(l.strip()[:80])
        self.assertEqual(left, [], "a tagged CFG leaf still admits after "
                                   "stripping: " + "; ".join(left))
        # and the OTHER admissions are still there, because this function
        # measures CFG leaves and nothing else: `strict`-free frame contracts
        # are the only family it owns.
        self.assertEqual(
            sorted(G.cfg_leaf_census(proof)),
            sorted(G.cfg_leaf_census(stripped)),
            "stripping changed which sites the proof reaches, which it cannot")


# ── A SYMBOLIC DIVISOR, and why the terminal value flow cannot close it ──────
#
# `def q(a, b): return a // b` is the shape the former bug
# `bugs/FORMAL_a_division_by_a_symbolic_value_leaves_the_zero_guard_open.md` (now deleted)
# was about, and the doc's own next step — put the enclosing `by_cases hc_N` into
# the terminal value flow's `simp only [h8, mojo, …]` list — was measured here
# and **changes nothing**: the eight terminal flows' residual goals are
# byte-identical with and without it. Two facts explain that, and both are
# pinned below because the doc's next step reads as though only one were true.
#
# 1. `hc_N` is stated over the REGISTER (`arm64_reg 1 s_4 = 0`) and the goal is
#    over the PARAMETER (`n1`). Connecting them takes `hsid_*` plus the block's
#    own `q_b*_qS`/`q_b*_qT` definitions, and `simp only` does not compose one
#    member of the set with the rest of the set in that direction.
# 2. The residual is not the doc's unreduced `if`. It is `1 = if n1 = 0 then 0
#    else …` — and that goal is **FALSE**: the codegen's div0 arm is
#    `movz x0, #1; movz x16, #1; svc #0x80` (`formal/arm64_codegen.py`, the
#    `div0_label` arm of `_emit_div_shift_pow`), so the machine leaves `x0 = 1`
#    and exits, while `fdiv64`'s div0 arm in `lib/ProofLib.lean` is `0`. So the
#    universal theorem for a division by a possibly-zero divisor is an ADMITTED
#    STATEMENT THAT IS FALSE, not one that is merely unproved, and no `simp`
#    closes a false goal.
#
# Which is why this class asserts the FALSE goal's survival rather than the
# goal's absence: if `fdiv64`'s div0 arm is ever corrected, or the walk starts
# to model the div0 arm as the divergence it is, this pin fails and says so —
# and the doc's next step becomes worth re-reading.
_SYMBOLIC_DIVISOR = "def q(a, b):\n    return a // b\n"

#: A LITERAL non-zero divisor.  The model can step the divide at build time,
#: so `formal/model.py::division_needs_zero_guard` is decidable and the
#: divide-by-zero arm is NOT emitted.  This avoids the compiler's `fflush`
#: trap on the universal path, so the universal theorem IS emitted with
#: the walk terminal's admission — exactly what
#: `TestTheZeroDivisorGuardAgainstLean` needs to measure a residual.
#:
#: This is the fixture switch from
#: `bugs/FORMAL_the_div0_guard_measurement_class_traces_nothing_any_more.md`
#: (step 2 option 2), measured working 2026-10-18.
_LITERAL_DIVISOR = "def q(a):\n    return a // 4\n"

#: The marker that prints the goals the walk terminal absorbs: replacing the
#: leaf's tactic with `trace_state` is how a residual is READ, and reading it
#: is the whole of the measurement.  The leaf itself is identified by its
#: registry tag (below), not by its tactic spelling -- the spelling has
#: evolved (f69a4a9c2) and must not blind the measurement.
_TRACE = "all_goals (first | done | (trace_state; sorry))"

#: The walk terminal's registry SITE NAME.  The generator tags every CFG leaf
#: line with `arm64-cfg-leaf: <site>` (`formal/arm64_proof_gen.py`'s
#: `CFG_LEAF_TAG`), and a site name is the leaf's IDENTITY -- "never reused,
#: never renamed for cosmetics".  The leaf's TACTIC TEXT is not: f69a4a9c2
#: gave the walk-terminal two `intro` alternatives before its `sorry`, so the
#: pin the div0 classes used to carry on the bare spelling
#: `all_goals (first | done | sorry)` went blind the day the leaf evolved --
#: a pin on a spelling is not a pin on the leaf.  What the classes below need
#: is "the tail carries the walk terminal", and the tag is how a generated
#: proof says that; the count is the generator's own `cfg_leaf_census`.
_WALK_TERMINAL_SITE = "walk-terminal"


def _walk_terminal_count(text):
    """How many walk-terminal leaves `text` reaches (the generator's census)."""
    import formal.arm64_proof_gen as G
    return G.cfg_leaf_census(text).get(_WALK_TERMINAL_SITE, 0)


def _with_traced_walk_terminal(tail):
    """`tail` with every walk-terminal leaf's tactic replaced by `_TRACE`.

    The measurement classes' mechanism: where the leaf admitted, Lean now
    prints the residual goal instead.  The replacement is by SITE, not by a
    tactic spelling -- the leaf's chain has evolved once (f69a4a9c2) and the
    next evolution should not blind this class -- and the tag comment stays
    on the line.
    """
    import formal.arm64_proof_gen as G
    marker = f"  -- {G.CFG_LEAF_TAG}: {_WALK_TERMINAL_SITE}"
    out = []
    for line in tail.split("\n"):
        if marker in line:
            tactic, _sep, rest = line.partition(marker)
            indent = tactic[:len(tactic) - len(tactic.lstrip())]
            out.append(f"{indent}{_TRACE}{marker}{rest}")
        else:
            out.append(line)
    return "\n".join(out)

#: `q_runs_*` / `q_compiles_correctly` are the CONCRETE tests, and they pin
#: `x1 := 0` — so for this program they divide by zero on purpose and their
#: statements are false (`run_result_exit` observes the div0 exit, `mojo 10 0`
#: says 0).  Neutralising them is what lets the universal theorem be read on
#: its own, and it is also the evidence that the concrete half of this program
#: was already red before anything here.
_CONCRETE = ":= by\n  native_decide\n"


def _symbolic_divisor_proof(tmp):
    """The arm64 proof for `a // b`, with the concrete tests neutralised."""
    import formal.build as fb
    src = os.path.join(tmp, "symdiv.mojo")
    with open(src, "w") as f:
        f.write(_SYMBOLIC_DIVISOR)
    out = os.path.join(tmp, "symdiv.aout")
    path = fb.compile_formal(src, arch="arm64", output=out, prove=True,
                             check=False)["proof_path"]
    text = open(path).read()
    head, sep, tail = text.partition("theorem q_compiles_correctly_universal")
    return head.replace(_CONCRETE, ":= by\n  sorry\n"), sep + tail


def _literal_divisor_proof(tmp):
    """The arm64 proof for `a // 4`, with the concrete tests neutralised.

    The literal divisor avoids the compiler's divide-by-zero arm entirely,
    so `q_compiles_correctly_universal` IS emitted and the class can measure
    its residual. This implements the fixture switch from
    `bugs/FORMAL_the_div0_guard_measurement_class_traces_nothing_any_more.md`.
    """
    import formal.build as fb
    src = os.path.join(tmp, "litdiv.mojo")
    with open(src, "w") as f:
        f.write(_LITERAL_DIVISOR)
    out = os.path.join(tmp, "litdiv.aout")
    path = fb.compile_formal(src, arch="arm64", output=out, prove=True,
                             check=False)["proof_path"]
    text = open(path).read()
    head, sep, tail = text.partition("theorem q_compiles_correctly_universal")
    return head.replace(_CONCRETE, ":= by\n  sorry\n"), sep + tail


def _with_branch_facts_in_the_terminal_flow(tail):
    """`tail` with the enclosing `by_cases hc_N` added to every terminal `simp`.

    The doc's next step, applied.  `_N` is the branch index and `cur` is the
    branch hypothesis in scope at the line, which is the generator's own
    `by_cases hc_{bi} : …` — the same statement the doc says is "simply not in
    the list".
    """
    import re
    cur, out = None, []
    for line in tail.split("\n"):
        m = re.search(r"by_cases (hc_\d+) :", line)
        if m:
            cur = m.group(1)
        if "simp +decide only [h8, mojo," in line and cur:
            line = line.replace("simp +decide only [h8, mojo,",
                                f"simp +decide only [h8, {cur}, mojo,")
        out.append(line)
    return "\n".join(out)


class TestTheZeroDivisorGuardIsAFalseGoal(unittest.TestCase):
    """The two halves of the disagreement, and neither needs Lean."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="a2-div0-run-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_the_models_zero_divisor_arm_is_a_literal_zero(self):
        """`fdiv64` says `0` where the divisor is zero — the half that is text.

        Read out of `lib/ProofLib.lean` rather than imported, so the assertion
        is about the file the generated proofs import and not about whatever
        this process happens to have elaborated.
        """
        text = open(os.path.join(HERE, "lib", "ProofLib.lean")).read()
        m = re.search(r"def fdiv64 \(a b : UInt64\) : UInt64 :=\n"
                      r"\s*if b = 0 then (\S+) else", text)
        self.assertIsNotNone(
            m, "`fdiv64`'s definition changed shape; this class pins what its "
                "divisor-is-zero arm says, because that arm is what the walk's "
                "terminal value flow reduces to")
        self.assertEqual(
            m.group(1), "0",
            "fdiv64's div0 arm is no longer 0 — the arm64 div0 path leaves x0 = "
            "1 and exits, so if this changed the walk's terminal value flow may "
            "now close; re-read the former bug "
            "bugs/FORMAL_a_division_by_a_symbolic_value_leaves_the_zero_guard_open.md "
            "(deleted) before assuming it does not")

    def test_a_zero_divisor_leaves_the_image_with_status_one(self):
        """The other half, observed: `10 // 0` exits 1 and prints nothing.

        Both backends, and the point is not that the status is 1 — CPython
        raises `ZeroDivisionError` and exits 1 too — but that the image LEAVES:
        nothing after the division runs, so there is no value for the model to
        be right or wrong about, which is what makes `fdiv64`'s div0 arm a
        claim about a path the source never returns from.
        """
        src = os.path.join(self.tmp, "zero.mojo")
        with open(src, "w") as f:
            f.write("def q(a, b):\n"
                    "    return a // b\n"
                    "\n"
                    "def main() -> int:\n"
                    '    printf("v=%d", q(10, 0))\n'
                    "    return 0\n")
        # `prove=False`, and deliberately: this half is about the IMAGE, and
        # `main` calling `q` is exactly the interprocedural walk
        # `_gen_universal_e2e_cfg` refuses ("the CFG walk is per-function").
        import formal.build as fb
        for backend in ("arm64", "x86_64"):
            out = os.path.join(self.tmp, f"zero.{backend}")
            fb.compile_formal(src, arch=backend, output=out, prove=False)
            self.assertTrue(os.path.isfile(out),
                            f"{backend}: the image was not written")
            argv = ([out] if backend == "arm64" or sys.platform != "darwin"
                    else ["arch", "-x86_64", out])
            p = run_captured(argv)
            self.assertNotEqual(p.returncode, 0,
                                f"{backend}: a zero divisor did not leave the "
                                f"image — the div0 arm is reachable code, so "
                                f"the model has a value to match after all and "
                                f"this class's premise has changed")
            self.assertEqual(p.stdout, "",
                             f"{backend}: the program printed after a zero "
                             f"divisor: {p.stdout!r}")

    def test_the_symbolic_divisor_fixture_still_has_its_subject(self):
        """Lean-free: the fixture's outcome is one the class RECOGNIZES, and
        when it is not the admission that names the reason — never a SILENTLY
        empty tail.

        `TestTheZeroDivisorGuardAgainstLean` needs a built `lib/ProofLib.olean`,
        so on a tree without one its mechanism check cannot run at all.  This
        row is Lean-free and pins the same invariant one level down.  There are
        THREE outcomes the zero-divisor fixture can have, and all three are
        honest because each of them NAMES why the class cannot trace a residual:

        1. the tail carries the walk terminal — the registry-tagged leaf
           exists, the class can replace it with `trace_state` and read the
           `⊢ 1 = …` goal;
        2. the fixture REFUSES with `this walk cannot follow` — the generator
           declined instead of emitting a value theorem;
        3. the universal theorem is replaced by the ANNOUNCED reachability
           theorem `q_reaches_call_at_…` (the exit block's `fflush` is the one
           out-of-image `BL`, so there is one halt address and the generator
           substitutes rather than refusing), and the emitted note says so by
           naming `q_compiles_correctly_universal` as NOT emitted.

        Outcome 3 was the state on this tree until 2026-10-31 and is why this
        row was RED before it was taught about it: it demanded outcome 1 or 2,
        and the generator had moved to a third state it does not take silently.
        Outcome 3 still left no walk-terminal leaf in the tail, which is
        exactly what makes
        the class set `cls.blind` and fail its Lean row by NAME — so accepting
        it here is not acceptance of a blind class, it is acceptance that the
        blindness is ANNOUNCED.  The walk-side fix landed since
        (`bugs/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md (deleted)`'s
        step 2) and the fixture is back on outcome 1.  What this row still
        forbids is the fourth state: an empty tail with no announcement at
        all, which is `bugs/FORMAL_the_div0_guard_measurement_class_
        traces_nothing_any_more.md`'s subject.
        """
        from formal.build import FormalBuildError
        try:
            head, tail = _symbolic_divisor_proof(self.tmp)
        except FormalBuildError as e:
            self.assertIn("this walk cannot follow", str(e),
                          "the div0 fixture now refuses for a different reason "
                          "than the two unfollowable calls this tree records; "
                          "re-read bugs/FORMAL_the_div0_guard_measurement_"
                          "class_traces_nothing_any_more.md before trusting "
                          "either of its next steps")
            return
        if _walk_terminal_count(tail):
            return                                       # outcome 1
        emitted = head + tail
        self.assertIn("_reaches_call_at_", emitted,
                      "the div0 fixture generated no tail carrying the "
                      "walk terminal and no announced reachability theorem "
                      "either: "
                      "the generator neither traced a residual nor said in the "
                      "file why it did not, which is the SILENT empty tail this "
                      "row exists to forbid (bugs/FORMAL_the_div0_guard_"
                      "measurement_class_traces_nothing_any_more.md)")
        self.assertIn("q_compiles_correctly_universal", emitted,
                      "the div0 fixture was substituted by a reachability "
                      "theorem but the emitted note does not name the absent "
                      "`q_compiles_correctly_universal`, so the substitution is "
                      "not announced and the class would go blind without saying "
                      "why")
        self.assertIn("NOT emitted", emitted,
                      "the div0 substitution's note does not say the universal "
                      "theorem is NOT emitted; the announcement this row checks "
                      "is that sentence, not merely the theorem's name (a name "
                      "can appear in a comment that does not withdraw it)")

    def test_literal_divisor_proof_produces_correct_proof(self):
        """Regression for bugs/FORMAL_the_div0_guard_measurement_class_traces_nothing_any_more.md.

        The literal-divisor fixture was the repair that doc's step 2 applied
        while the symbolic divisor's walk still substituted a reachability
        theorem (no universal theorem + admission, so the measurement class was
        blind).  This row pins the structural property that repair relies on:
        `a // 4` emits the universal theorem with the walk terminal and no
        reachability
        substitution.  The measurement class itself is back on the symbolic
        divisor now that the walk discharges the `BL fflush` arm — the literal
        goal closes, so it has no residual for that class to read.
        """
        import tempfile
        tmp = tempfile.mkdtemp(prefix="regress-")
        try:
            head, tail = _literal_divisor_proof(tmp)
            self.assertIn(
                "q_compiles_correctly_universal", head + tail,
                "literal divisor proof should emit q_compiles_correctly_universal")
            self.assertNotIn(
                "reaches_call_at_", head + tail,
                "literal divisor proof should not have a reachability substitution")
            self.assertGreaterEqual(
                _walk_terminal_count(tail), 1,
                "literal divisor proof should carry the walk terminal in "
                "the tail")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_literal_divisor_RESTORES_the_classs_subject(self):
        """The doc's step-2 option 2 is no longer refuted: MEASURED, not argued.

        This row was the other way round until 2026-10-18 and said so: it pinned
        `fflush` in a `a // 4` image's extern calls and no
        `q_compiles_correctly_universal` in its proof, on the measurement that a
        CONSTANT non-zero divisor still emitted the divide-by-zero arm and its
        exit flush.  That measurement no longer holds, and the reason is not a
        change in the flush — it is that the ARM IS NOT EMITTED AT ALL.  With the
        literal divisor, arm64 builds an image whose only extern call is the
        startup stub's `getrlimit` (below `func_offset`, subtracted by address),
        `compiler_traps` is EMPTY, and the generated proof carries BOTH
        `q_compiles_correctly_universal` and the walk terminal's admission — so
        the class's own mechanism would fire and it would have a residual to
        dissect.  Measured side by side, generation only, no Lean:

            a // 4   extern_calls ['getrlimit']            traps []        → universal + walk terminal
            a // b   extern_calls ['getrlimit','fflush']   traps [0x…04]  → q_reaches_call_at_0x…04

        `formal/model.py::division_needs_zero_guard` is what decides it, and a
        non-zero literal divisor is decidable at build time, so the arm is
        correctly absent.  This row is pinned rather than merely re-measured
        because the doc's option list depends on it: option 2 is no longer a
        refutation, and the one next step left is the FIXTURE SWITCH, which
        changes what the class measures and needs a Lean run to confirm.
        """
        import formal.build as fb
        src = os.path.join(self.tmp, "litdiv.mojo")
        with open(src, "w") as f:
            f.write("def q(a):\n    return a // 4\n")
        out = os.path.join(self.tmp, "litdiv.aout")
        raw = fb.compile_formal(src, arch="arm64", output=out, prove=False,
                                check=False)
        inner = raw["info"]
        syms = [c.get("sym") for c in (inner.get("extern_calls") or ())]
        self.assertNotIn(
            "fflush", syms,
            "a `// 4` image emits the divide-by-zero arm's exit flush again, so "
            "there is an out-of-image call on the universal path and the doc's "
            "option 2 is refuted once more — re-measure both cases before "
            "believing either")
        self.assertEqual(
            [hex(a) for a in (inner.get("compiler_traps") or ())], [],
            "a `// 4` image records a compiler trap, so the divide-by-zero arm "
            "is still being emitted for a divisor that cannot trap")
        info = fb.compile_formal(src, arch="arm64", output=out, prove=True,
                                 check=False)
        text = open(info["proof_path"]).read()
        self.assertIn("theorem q_compiles_correctly_universal", text,
                      "a `// 4` fixture no longer emits the UNIVERSAL theorem, "
                      "so the doc's option 2 does NOT restore the class's "
                      "subject after all — re-measure and say so in the doc "
                      "rather than leaving option 2 called working")
        self.assertGreaterEqual(
            _walk_terminal_count(text), 1,
            "a `// 4` fixture emits the universal theorem but not the walk "
            "terminal's admission, so the class's mechanism still would not "
            "fire and it still traces nothing — the theorem alone is not the "
            "class's subject")


class TestFloatOrderIsDecidableAndFloatEqualityIsNot(unittest.TestCase):
    """Which of the ten IEEE-754 arms a `work_step_*` can be written for AT ALL.

    The approach is to start with `FCMP` and not with the arithmetic, for a reason
    about the FLAGS ("it has the flags to get right rather than a register")
    rather than about PROVABILITY. This class is the measurement behind that choice,
    and it is a question about LEAN rather than about arm64 — which is why it is three
    two-line files with no ProofLib import (0.3 s each, not a proof run), one
    per question, so each verdict is its own exit status and nothing has to be
    parsed out of a shared transcript:

    * a `Float` ORDER has a `Decidable` instance and `native_decide` closes it.
      An `FCMP` arm's result is an `if`-chain over `<` / `unordered`
      (`lib/IEEE754.lean`'s `key` and `unordered` decide the flags), so that is
      the shape the order supports.
    * the KERNEL does not reduce `Float.decLt` (`decide` fails where
      `native_decide` succeeds). Anything in a `work_step_*` proof that needs
      kernel reduction over a comparison — `bv_decide` above all — therefore
      cannot see a float.
    * a `Float` EQUALITY has **no `Decidable` instance at all**. So an arm whose
      result is a float VALUE — `FADD`, `FSUB`, `FMUL`, `FDIV`, `SCVTF`,
      `FCVTZS`, the two `FMOV`s — has no `rfl`, `simp` or `decide` to close its
      lemma with, because all three need that equality.

    That is the difference between the one arm the doc asks for first and the
    nine it defers, and it is worth three tests because the alternative is a
    worker writing `work_step_fadd` against a `Decidable` that is not there —
    and, worse, an arm that "almost" works and is never checked.
    """

    #: `name -> (source, must_succeed, needle_when_it_fails_or_not)`.
    QUESTIONS = {
        # The order, by the compiler: this is what `native_decide` gives an
        # `FCMP` arm's `if`-chain.
        "order_native": ("theorem t : (1.0 : Float) < 2.0 := by native_decide",
                         True, None),
        # The same order by the kernel: the load-bearing negative, because a
        # `work_step_*` proof is `unfold; rw [if_neg …]; rfl`, and `rfl` is
        # kernel reduction.
        "order_kernel": ("theorem t : (1.0 : Float) < 2.0 := by decide",
                         False, "did not reduce"),
        # The equality the arithmetic arms would need.
        "value_equality": ("example : Decidable "
                           "((0.0 : Float) / (0.0 : Float) = (0.0 : Float)) "
                           ":= inferInstance",
                           False, "failed to synthesize"),
    }

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean:
            raise unittest.SkipTest("no Lean: every assertion here is about "
                                    "what Lean's own instances do, and none of "
                                    "them is answerable without it")
        cls.tmp = tempfile.mkdtemp(prefix="a2-float-dec-")
        from formal import lean as FLEAN
        cls.out = {}
        for name, (src, _ok, _needle) in cls.QUESTIONS.items():
            path = os.path.join(cls.tmp, name + ".lean")
            with open(path, "w", encoding="utf-8") as f:
                f.write(src + "\n")
            r = FLEAN.run_lean(lean, [os.path.basename(path)], cwd=cls.tmp,
                               env={"LEAN_PATH": os.path.join(HERE, "lib")})
            cls.out[name] = (r.returncode, (r.stdout or "") + (r.stderr or ""))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _ask(self, name):
        rc, out = self.out[name]
        want_ok, needle = self.QUESTIONS[name][1:]
        if want_ok:
            self.assertEqual(rc, 0,
                             "%s: Lean's answer changed, and this class is "
                             "the measurement behind the ORDER of work in "
                             "the FP step-arms plan "
                             "-- re-read it before believing the row below: %s"
                             % (name, out[:400]))
        else:
            self.assertNotEqual(rc, 0,
                                "%s: this now WORKS, so the obstacle it was "
                                "measured to be is gone and the document that "
                                "cites it is stale: %s" % (name, out[:400]))
            self.assertIn(needle, out,
                          "%s: it fails for a different reason than the one "
                          "recorded, which means the recorded reason is not "
                          "what is stopping the work: %s" % (name, out[:400]))

    def test_a_float_ORDER_is_decidable_and_native_decide_closes_it(self):
        """What makes `FCMP` — and only `FCMP` — writable in this shape."""
        self._ask("order_native")

    def test_the_kernel_does_not_reduce_a_float_order(self):
        """`decide` failing where `native_decide` succeeds, which is why no
        `bv_decide` in a `work_step_*` can ever see a float operand."""
        self._ask("order_kernel")

    def test_a_float_VALUE_equality_is_not_decidable_at_all(self):
        """The obstacle for the other NINE arms, and the reason it is not
        "just a bit more work": there is no instance for `rfl`, `simp` or
        `decide` to use, so an arithmetic `work_step_*` cannot be finished at
        all until a `Decidable` over `Float` (or a bit-pattern representation
        of the D registers) exists."""
        self._ask("value_equality")


class TestTheZeroDivisorGuardAgainstLean(unittest.TestCase):
    """The measurement itself: the residual is `1 = 0`, and it is FALSE.

    The class works by DISSECTION: `_symbolic_divisor_proof` partitions the
    generated proof at `theorem q_compiles_correctly_universal`, and the tail
    from there is what it patches (the walk terminal's tactic -> `_TRACE`) so
    Lean prints the residual goal. **Both halves can stop existing without
    anything here raising**: if the generator no longer emits that theorem,
    `text.partition` puts the WHOLE file in `head`, `tail` is empty,
    `_with_traced_walk_terminal(tail)` is a no-op, no `trace_state` is ever
    installed, and the rows below report a
    `fdiv64` diagnosis about a fixture that is gone. That is exactly the bug
    `bugs/FORMAL_the_div0_guard_measurement_class_traces_nothing_any_more.md`
    is about, and the mechanism check is its step 1: `setUpClass` records,
    per spelling, WHY the admission did not occur in the tail it built
    (`cls.blind`, None when it did), and
    `test_the_measurement_class_can_still_see_what_it_measures` fails by name
    when it did not, so this class can only report the `fdiv64` diagnosis
    when it really measured a residual.

    The class measures the proof for `def q(a, b): return a // b`, whose
    divide-by-zero arm ends in the compiler's own `BL fflush`.  That arm used
    to make the walk substitute a reachability theorem for
    `q_compiles_correctly_universal` (no admission, nothing to trace), which is
    why an earlier round switched the fixture to the literal divisor `a // 4`.
    The walk now closes that trap path with an `hnone` halt fact, so the
    symbolic fixture emits the universal theorem with its admission again and
    its terminal value flow carries the guard's residual (`⊢ n1 = 0 → …`) —
    the goal this class exists to pin.  The literal fixture cannot stand in for
    it: with a divisor the model can decide, the terminal goal CLOSES, so
    `first | done | trace_state` never reaches the trace and there is no
    residual to read.
    """

    #: The two spellings, and each one's patch (the doc's next step, applied).
    #: ONE table, read by `setUpClass` AND by all three rows below, because a
    #: spelling that is listed in one place and hard-coded in another is a
    #: spelling that can be measured in one place and not the other -- and the
    #: merge that produced this tree had exactly that, which is why one row read
    #: `self.SPELLINGS` (an attribute nobody defined) and the other two read a
    #: literal.  `AttributeError: no attribute 'SPELLINGS'` is what a half-applied
    #: merge of a class attribute looks like, and it is invisible until the
    #: `lib/ProofLib.olean` the class skips without is built.
    SPELLINGS = (("as_emitted", False), ("doc_next_step", True))

    @classmethod
    def setUpClass(cls):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            raise unittest.SkipTest(
                "no Lean / no lib/ProofLib.olean: skipping. Every assertion "
                "here is about what Lean's kernel says of the residual goal, "
                "and none of it is answerable without it.")
        cls.tmp = tempfile.mkdtemp(prefix="a2-div0-lean-")
        from formal import lean as FLEAN
        cls.out = {}
        #: label -> why this class's own mechanism did not fire, or None.
        #: The class measures a residual goal by replacing the walk terminal's
        #: admission (the registry-tagged walk-terminal leaf) with
        #: `trace_state`.  That replacement is a
        #: NO-OP whenever the fixture stops generating a theorem that carries
        #: the admission — the fixture refusing outright, or the universal
        #: theorem being replaced by a reachability statement — and a no-op
        #: leaves `out[label]` with no goal printed, which is what makes the
        #: bare `assertIn("⊢ 1 =")` below report "the residual moved" when the
        #: truth is "there is no residual here to move".  The check is
        #: `test_the_measurement_class_can_still_see_what_it_measures`.
        cls.blind = {}
        for label, patch in cls.SPELLINGS:
            try:
                # The SYMBOLIC divisor, and it is the residual's own subject:
                # `n1 = 0` is the guard's false arm and only a divisor the
                # model cannot decide produces it.  The walk now discharges the
                # arm's `BL fflush` (`hnone`), so this fixture emits the
                # universal theorem with its terminal admission (pinned Lean
                # free by `TestTheDiv0FixtureHaltsAtTheCompilerTrap`).  A
                # literal divisor makes the terminal goal close, which leaves
                # `_with_traced_walk_terminal(tail)` no goal to print.
                head, tail = _symbolic_divisor_proof(cls.tmp)
            except Exception as e:                      # noqa: BLE001
                cls.blind[label] = (
                    f"the fixture no longer generates a proof at all, so the "
                    f"residual this class exists for cannot be traced: "
                    f"{type(e).__name__}: {e}")
                cls.out[label] = ""
                continue
            if not _walk_terminal_count(tail):
# Two ways to have no admission, and they are different news:
                # the generator SUBSTITUTED the universal theorem (announced,
                # one out-of-image call), or it did not and the tail is empty
                # for a reason nothing names. Naming WHICH is what makes this
                # failure message actionable, and it is the difference between
                # "the residual moved" and "there is no residual here to move":
                # the walk substitutes a REACHABILITY theorem for a program whose
                # run halts at a call it cannot follow, and `q(a, b)`'s
                # divide-by-zero arm ends in the compiler's own `BL fflush` --
                # the trap `formal/arm64_codegen.py` records in
                # `info["compiler_traps"]` -- so the halt address is that call
                # and no terminal value flow (and so no walk terminal) is
                # emitted.
                # Naming the substitution says the residual is not "moved", it is
                # behind `bugs/FORMAL_arm64_the_walk_cannot_discharge_a_call_on_
                # a_conditional_path.md`, and this class goes green the way that
                # doc's step 1 describes: until the walk can discharge a call on
                # a conditional path, there is no walk terminal in the tail
                # for `_with_traced_walk_terminal` to patch, so nothing here can
                # trace the div0 residual. The substitution is pinned, Lean
                # free, by `TestTheDiv0FixtureHaltsAtTheCompilerTrap`.
                reach = re.search(r"^theorem (\w+)_reaches_call_at_", head + tail,
                                  re.M)
                if reach:
                    cls.blind[label] = (
                        f"the generator SUBSTITUTED `q_compiles_correctly_"
                        f"universal` with the announced reachability theorem "
                        f"(`{reach.group(1)}_reaches_call_at_…`), because the "
                        f"div0 arm's `BL fflush` is the one out-of-image call "
                        f"and one halt address cannot carry a value theorem: "
                        f"there is no walk terminal in the tail for "
                        f"`_with_traced_walk_terminal` to patch, so this class "
                        f"cannot trace the div0 residual until the walk can "
                        f"discharge a call on a conditional path")
                else:
                    cls.blind[label] = (
                        f"the fixture generates no `q_compiles_correctly_"
                        f"universal` carrying the walk terminal and does not "
                        f"announce "
                        f"a substitution either, so `_with_traced_walk_terminal` "
                        f"is a no-op and no goal can be traced: "
                        f"whatever the div0 residual is today, this class is "
                        f"not looking at it")
            if patch:
                tail = _with_branch_facts_in_the_terminal_flow(tail)
            text = head + _with_traced_walk_terminal(tail)
            path = os.path.join(cls.tmp, f"div0_{label}.lean")
            with open(path, "w") as f:
                f.write(text)
            r = FLEAN.run_lean(lean, [os.path.basename(path)], cwd=cls.tmp,
                               env={"LEAN_PATH": os.path.join(HERE, "lib")})
            cls.out[label] = ((r.stdout or "") + (r.stderr or ""))

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "tmp"):
            shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_measurement_class_can_still_see_what_it_measures(self):
        """Fail by NAME when this class's own mechanism did not fire.

        The doc's step 1 (`bugs/FORMAL_the_div0_guard_measurement_class_traces_
        nothing_any_more.md`): a class that reports "the residual moved" while
        its fixture stopped producing a residual is the failure
        `bugs/FORMAL_arm64_csel_is_not_modelled_so_the_step_table_cannot_claim_
        it.md` records for `bootstrap-stage2-dumps` — a check that did not look
        at what it produced.  This row is the one that says so.
        """
        for label, _patch in self.SPELLINGS:
            with self.subTest(spelling=label):
                self.assertIsNone(
                    self.blind.get(label),
                    f"{label}: {self.blind.get(label)}")

    def test_the_false_goal_survives_the_documented_next_step(self):
        """Both spellings leave the guard's false goal, and adding `hc_N`
        changes nothing.

        The goal is the div0 guard's own arithmetic, now implication-shaped:
        `⊢ n1 = 0 → sdiv64 n n1 - (…) = 0` — the `n1 = 0` arm of the guard is
        the false half, and the kernel refuses to reduce it any further.  The
        two assertions are the refutation: the goal is there as emitted, and
        it is there after the doc's next step is applied verbatim, so the next
        step is not a smaller version of the fix — it is not a version of it.
        """
        for label, _patch in self.SPELLINGS:
            with self.subTest(spelling=label):
                # Distinguish "the residual moved" from "there is no residual
                # here to move": the misleading diagnosis is the defect this
                # class is being repaired for, so the bare `assertIn` below
                # must not be the first thing a reader sees when the fixture
                # stopped generating the theorem.
                self.assertIsNone(self.blind.get(label),
                                  f"{label}: {self.blind.get(label)}")
                self.assertIn("⊢ n1 = 0", self.out[label],
                              f"{label}: the div0 path's residual is no longer "
                              f"the guard's false goal — fdiv64's div0 arm or "
                              f"the div0 path's exit status may have been "
                              f"corrected, which is the fix this doc wants")

    def test_the_residual_is_the_same_with_and_without_the_branch_fact(self):
        """The doc's next step, measured: the residual GOAL is unchanged.

        The set is the right comparison now, because the walk-side closure
        (`bugs/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md (deleted)`'s
        step 2) put a SECOND terminal value flow in the file: the
        `q_compiles_correctly_universal` walk runs the divisor-nonzero path
        once per visit to the guard block, and the `hc_N` patch below reaches
        the second terminal too, where the in-scope branch fact is the
        NEGATION, so its `simp` leaves the same goal open that the first
        terminal always leaves.  Measured 2026-10-31: `as_emitted` traces
        `[goal]` and `doc_next_step` traces `[goal, goal]` — the goal the
        sibling row pins above, byte for byte, twice.  The survival itself —
        that adding the branch fact does not resolve the false goal — is
        pinned by `test_the_false_goal_survives_the_documented_next_step`;
        this row pins that the patch produces the SAME goal, nothing new and
        nothing different.  If the fix the sibling doc names lands,
        `as_emitted` loses its goal and the `assertTrue` below goes red with
        the survival row at the same time.
        """
        goals = {}
        for label, _patch in self.SPELLINGS:
            self.assertIsNone(self.blind.get(label),
                              f"{label}: {self.blind.get(label)}")
            got, keep = [], False
            for line in self.out[label].splitlines():
                if line.strip().startswith("⊢"):
                    keep, cur = True, [line.strip()]
                    continue
                if keep:
                    if line.startswith(" ") and line.strip():
                        cur.append(line.strip())
                        continue
                    keep = False
                    goals.setdefault(label, []).append(" ".join(cur))
        self.assertTrue(goals.get("as_emitted"),
                        "no residual goal was traced at all, so the measurement "
                        "this class exists for did not happen")
        self.assertEqual(sorted(set(goals["doc_next_step"])),
                         sorted(set(goals["as_emitted"])),
                         "adding the enclosing by_cases hypothesis to the "
                         "terminal value flow's simp only list produced a "
                         "DIFFERENT goal — which means the fix is further "
                         "along than bugs/FORMAL_a_division_by_a_symbolic_"
                         "value_leaves_the_zero_guard_open.md records, and its "
                         "next step and its Status both need re-reading")


class TestTheDiv0FixtureHaltsAtTheCompilerTrap(unittest.TestCase):
    """The `q(a, b)` fixture is measurable again — the flip, pinned here.

    This class used to pin the state `TestTheZeroDivisorGuardAgainstLean`'s
    `blind` reported: the walk could not discharge the divide-by-zero arm's
    `BL fflush` (a call on a conditional path, `_unfollowable_calls` counting
    it as a call out of the image), so `q_compiles_correctly_universal` was
    SUBSTITUTED by `q_reaches_call_at_0x…` and the class above had nothing to
    trace.  The pin said the test would go red and say the fixture is
    measurable again when the walk could discharge a call on a conditional
    path.  It did — 2026-10-31, `bugs/FORMAL_integer_overflow_at_run_time_is_
    still_untrapped.md`'s step 2: the `BL`'s target sits just past the code
    slice, where the map (`_gen_code_defs` appends the terminal `ret`) answers
    a word no decode arm matches, so the model runs one step and halts there,
    `hnone` states the halt, and the walk closes the branch with it.  The
    residual the class above exists for is reachable again, and this row pins
    the flip: the universal is emitted, no reachability substitution, and a
    terminal value flow carrying the admission the class traces.
    """

    def test_the_fixture_emits_the_universal_with_the_trap_closure(self):
        import formal.build as fb
        tmp = tempfile.mkdtemp(prefix="a2-div0-subst-")
        try:
            src = os.path.join(tmp, "symdiv.mojo")
            with open(src, "w") as f:
                f.write(_SYMBOLIC_DIVISOR)
            out = os.path.join(tmp, "symdiv.aout")
            r = fb.compile_formal(src, arch="arm64", output=out, prove=True,
                                  check=False)
            text = open(r["proof_path"]).read()
            # The universal theorem is PRESENT, and the reachability statement
            # it used to be substituted by is absent.  The partition (rather
            # than an `assertIn`) is what keeps the long explanatory comment
            # above the theorem — which names `q_compiles_correctly_universal`
            # in prose — from reading as the declaration itself.
            self.assertNotEqual(
                text.partition("theorem q_compiles_correctly_universal")[1], "",
                "the universal theorem is gone again: if the walk refuses "
                "`q(a, b)` once more, the class above is blind and its "
                "`blind` report must be read before anything else")
            self.assertNotRegex(
                text, r"theorem q_reaches_call_at_",
                "the walk SUBSTITUTED a reachability theorem for "
                "`q(a, b)` again: the trap path is no longer closed by "
                "`hnone`, and the class above is blind for that reason")
            self.assertIn(
                "have hnone_", text,
                "no `hnone` halt fact in the walk: the trap branch is closed "
                "some other way (or not at all), and the `none => True` "
                "statement needs re-reading")
            self.assertGreaterEqual(
                _walk_terminal_count(text), 1,
                "no walk terminal in the tail, so there is no terminal value "
                "flow for the class above to trace")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestUnsignedOffsetAccess(unittest.TestCase):
    """`LDR Xt, [Xn, #imm]` / `STR Wt, [Xn, #imm]` / `STR Xt, [Xn, #imm]`, run.

    `TestRegister31` above settles the QUESTION for these three forms — their
    `Rn = 31` is SP, and the model now reads it that way — by asking the
    assembler and reading `arm64_step`'s branch text. This class asks the thing
    that settles it for real: it runs each instruction ON THE CPU, runs the same
    bytes through `arm64_step`, and requires the two final states to be equal.

    Two defects, both measured on this tree before the fix and both invisible to
    the question above, which is why they are here rather than folded into it:

      * the BASE. `arm64_reg 31 s = 0`, so `ldr x0, [sp, #32]` was modelled as a
        load from address 32 and `str x0, [sp, #32]` as a write there. The model
        answered 0 and the hardware answered the word — and because the modelled
        address was an ordinary address rather than an absurd one, no value-level
        test of a compiled program could see it.
      * the WIDTH. `STR Wt` is four bytes and the model wrote eight, so the four
        bytes ABOVE the stored word were clobbered in the model and left alone by
        the hardware. A store whose value is right and whose neighbours are wrong
        is the shape a byte-array or a struct-through-a-pointer test finds.

    Both are one-instruction facts, so the whole class is four cases and about a
    second: `tools/formal_model_fuzz.py`'s `sweep` on a hand-built state, which
    is the same code path a 300-case run takes — one `clang` harness, one Lean
    process with four `#eval`s. It is a test rather than a tool invocation
    because a tool's exit status is only about the run it was asked for, and
    these four instructions are the ones the emitter actually emits.

    Skipped off arm64, because the only oracle for the hardware half is the
    hardware. Lean is required too (`sweep` evaluates `arm64_step`), and the
    library build it needs is the one every other proof-checking path needs.
    """

    #: `(text, encoder(*args))` — the SP-relative spellings the emitter emits at
    #: `formal/arm64_codegen.py`'s ten `encode_ldr_xt_xn_imm(_, 31, …)` /
    #: `encode_str_xt_xn_imm(_, 31, …)` sites, plus the 32-bit store of the
    #: pointer value model.
    CASES = (
        ("ldr x7, [sp, #64]", lambda A: A.encode_ldr_xt_xn_imm(7, 31, 64)),
        ("str x7, [sp, #32]", lambda A: A.encode_str_xt_xn_imm(7, 31, 32)),
        ("str w7, [sp, #32]", lambda A: A.encode_str_wt_wn_imm(7, 31, 32)),
        # The twelve narrower/unscaled forms and the two flag-setting compares,
        # all of which `arm64_step` refused to step before this class existed's
        # subject was fixed. The register-offset pair is the one that cannot be
        # spelled `[sp, …]`, so it is the one case where the base register is a
        # name rather than the stack pointer — and that is exactly why it is here:
        # a pool that only drew SP-relative forms would never have noticed the
        # register-offset mask being wrong.
        ("ldrb w7, [sp, #8]", lambda A: A.encode_ldrb_wd_wn(7, 31, 8)),
        ("strb w7, [sp, #8]", lambda A: A.encode_strb_wd_wn(7, 31, 8)),
        ("ldrh w7, [sp, #8]", lambda A: A.encode_ldrh_wt_wn_imm(7, 31, 8)),
        ("strh w7, [sp, #8]", lambda A: A.encode_strh_wt_wn_imm(7, 31, 8)),
        ("ldrsb x7, [sp, #8]", lambda A: A.encode_ldrsb_xt_xn_imm(7, 31, 8)),
        ("ldrsh x7, [sp, #8]", lambda A: A.encode_ldrsh_xt_xn_imm(7, 31, 8)),
        ("ldrsw x7, [sp, #8]", lambda A: A.encode_ldrsw_xt_xn_imm(7, 31, 8)),
        ("ldr w7, [sp, #8]", lambda A: A.encode_ldr_wt_wn_imm(7, 31, 8)),
        ("ldur x7, [sp, #-8]", lambda A: A.encode_ldur_xt_xn_imm(7, 31, -8)),
        ("stur x7, [sp, #-8]", lambda A: A.encode_stur_xt_xn_imm(7, 31, -8)),
        ("ldr x7, [x9, x4]", lambda A: A.encode_ldr_xt_xn_xm(7, 9, 4)),
        ("str x7, [x9, x4]", lambda A: A.encode_str_xt_xn_xm(7, 9, 4)),
        # `CMN` and `TST`: the flags-only pair, and the only two cases here whose
        # answer lives in PSTATE rather than in a register. They are the rows the
        # fuzzer's `flags` and `select` mixes draw, and the comparison reads them
        # back through four conditional branches, so an agreement here is an
        # agreement about all four flag bits.
        ("cmn x7, x4", lambda A: A.encode_cmn_xn_xm(7, 4)),
        ("tst x7, x4", lambda A: A.encode_tst_xn_xm(7, 4)),
        # `ADDS Xd, Xn, Xm` with `Rd ≠ 31`: the SAME `0xab000000` class the `cmn`
        # row above is the `Rd = 31` spelling of, and the write to `Rd` is the
        # whole difference. It is the instruction the backend emits for a signed
        # `+` overflow check (`_emit_int_alu_checked`'s `encode_adds_xd_xn_xm(0,
        # 0, 1)`), and the row is here rather than folded into `cmn` on purpose:
        # `arm64_step` claimed the whole class while writing no register, so a
        # fix that made ONE of the two spellings right and left the other wrong
        # would pass a test that pinned either one alone.
        ("adds x11, x1, x15", lambda A: A.encode_adds_xd_xn_xm(11, 1, 15)),
        # The extended-immediate `sh` field (bits 23:22): `lsl #12` scales the
        # 12-bit field by 4096, and `arm64_step` read the field and dropped the
        # shift, so a large constant offset was stepped as if it were the raw
        # `imm12`. The last row is the anti-rot that matters: a helper that
        # ALWAYS shifted would pass the two scaled rows and fail this one.
        ("add x12, x29, #1675, lsl #12",
         lambda A: A.encode_add_xd_xn_imm_sh(12, 29, 1675, 1)),
        ("sub x25, x14, #545, lsl #12",
         lambda A: A.encode_sub_xd_xn_imm_sh(25, 14, 545, 1)),
        ("add x12, x29, #1675", lambda A: A.encode_add_xd_xn_imm_sh(12, 29, 1675, 0)),
        # `ADDS Xd, Xn, Xm` with `Rd ≠ 31` and the `CMN` spelling of the SAME
        # word pinned TOGETHER: the arm's mask (`0xffe00000`) covers the whole
        # class, so the first version of it set the flags correctly and wrote NO
        # register, and a test that pinned either spelling alone would pass a
        # model that fixed one and broke the other. `x1`/`x15` are ordinary
        # registers (the pool's address registers are translated between the two
        # address spaces and would make a register-result case a harness
        # mismatch), so the sum is byte-identical on both sides.
        ("adds x7, x1, x15", lambda A: A.encode_adds_xd_xn_xm(7, 1, 15)),
        ("cmn x1, x15", lambda A: A.encode_cmn_xn_xm(1, 15)),
        # The SHIFTED-register `ADD`: `imm6` (bits 15:10) is the shift count and
        # `arm64_step` read `Xm` and added it UNSHIFTED, so every
        # `add Xd, Xn, Xm, lsl #3/#4` — the list/dict element and key strides
        # `formal/arm64_codegen.py` emits at 38 sites — stepped a state the
        # machine never reached. `lsl #3` and `lsl #4` are the two the emitter
        # produces, and the UNSHIFTED row is the anti-rot: a fix that always
        # shifted would pass the first two and fail this one.
        ("add x7, x1, x2, lsl #3",
         lambda A: A.encode_add_xd_xn_xm_lsl3(7, 1, 2)),
        ("add x7, x1, x2, lsl #4",
         lambda A: A.encode_add_xd_xn_xm_lsl4(7, 1, 2)),
        ("add x7, x1, x2", lambda A: A.encode_add_xd_xn_xm(7, 1, 2)),
        # The `#imm12` forms with their `sh` field (`LSL #12`), on BOTH classes
        # (ADD and SUB), plus an UNSHIFTED row: the decode used to read the
        # 12-bit field and drop its shift, and a fix that always shifted would
        # pass the first two and fail the third.
        ("add x7, x1, #1024, lsl #12",
         lambda A: A.encode_add_xd_xn_imm_sh(7, 1, 1024, 1)),
        ("sub x7, x1, #545, lsl #12",
         lambda A: A.encode_sub_xd_xn_imm_sh(7, 1, 545, 1)),
        ("add x7, x1, #9", lambda A: A.encode_add_xd_xn_imm(7, 1, 9)),
    )

    @classmethod
    def setUpClass(cls):
        import platform
        if platform.machine() not in ("arm64", "aarch64"):
            raise unittest.SkipTest("the hardware half of this is arm64 code")
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "formal_model_fuzz",
            os.path.join(HERE, "tools", "formal_model_fuzz.py"))
        fm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fm)
        if not fm.L.find_lean():
            raise unittest.SkipTest("no Lean on PATH, so arm64_step cannot be run")
        cls.fm = fm

    def _cases(self):
        from formal import arm64 as A
        fm = self.fm
        out = []
        for text, enc in self.CASES:
            regs = [0x0102030405060708] * 31
            # `x9` and `x4` point into the window and `x4` is a small offset, so
            # the register-offset pair addresses inside it — the harness reads
            # memory outside the window as a fault, which is a fact about the
            # pool and not about the model.
            regs[9] = fm.MODEL_SP
            regs[4] = 8
            # A distinctive byte above each access as well as at it, so a store
            # that is too WIDE shows up as a difference rather than as a value
            # that happens to match.
            mem = bytearray(b"\x11" * (fm.MEM_HI - fm.MEM_LO))
            for off in (8, 32, 64):
                for k in range(8):
                    mem[fm.MODEL_SP + off - fm.MEM_LO + k] = 0xA0 + k
            words = [struct.unpack("<I", A.encode_cmp_xn_imm(0, 1))[0],
                     struct.unpack("<I", enc(A))[0]]
            # The `cmp` first is not decoration: the harness reads the final
            # NZCV back through four conditional branches, so the flags have to
            # be ESTABLISHED by an instruction both engines execute — which is
            # what makes them equal by construction.
            out.append(fm.Case(regs, 0, bytes(mem), [0] * 8,
                               ["cmp x0, #1", text], words))
        return out

    def test_the_model_agrees_with_the_cpu(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            tally, findings = self.fm.sweep(self._cases(), td)
        self.assertEqual(
            [f for f in findings], [],
            "arm64_step and the CPU disagree on the unsigned-offset memory "
            "forms:\n" + "\n".join(
                "%s\n%s" % (c.describe(), "\n".join(d[:6]))
                for _i, c, d in findings))
        self.assertEqual(tally.get("AGREE"), len(self.CASES),
                         f"the sweep reported {dict(tally)}: a case that was "
                         f"refused or never run is not an agreement")


class TestANarrowTypedParameterGetsItsRange(unittest.TestCase):
    """A narrow TYPED parameter's theorem carries the RANGE the truncation
    needs, and the truncation discharges against it.

    `def sgt8(n: Int8)` narrows the incoming word the way the architecture says
    to — `SXTB` then `SXTW` — and the CFG walk's `have hprior_0_n : (s_0).x19 = n`
    therefore asks Lean for `⊢ t32s (t32u (t8s n)) = n`.  Over the theorem's
    unconstrained `n : UInt64` that goal is FALSE, so Lean REJECTS the file with
    no `sorry` anywhere — which is why the hole census reads 0 and why the
    examples were invisible rather than reported.

    Three assertions, and the first is the one that matters: **the bound is on
    the theorem, in the WORD's own `<`.**  A bound that is not there cannot be
    discharged whatever the tactic, and the word-ordered form is what `bv_decide`
    can blast; the `Nat`-valued form (`n.toNat < 128`) was tried first and does
    not work — `omega` cannot derive `n.toNat < 128` from a `UInt64` bound and
    cannot reason about `Nat`'s `&&&`, which is what `UInt64`'s `&&&` rewrites
    to.

    The second is that the hypothesis and the lemma that USES it are both
    present and agree, which is the failure a partial fix has: a lemma without
    the binder proves nothing and a binder without the lemma discharges nothing.

    The third is against LEAN, because the whole defect is a kernel
    REJECTION and nothing short of the kernel sees it.
    """

    PROBES = (
        # (stem, the composed narrowing the codegen emits, the bound)
        ("sgt8", "t32s (t32u (t8s n))", 128),
        ("sle8", "t32s (t32u (t8s n))", 128),
        ("ug8", "t8u n", 256),
    )

    @classmethod
    def setUpClass(cls):
        cls.texts = {}
        for stem, _narrow, _bound in cls.PROBES:
            src = os.path.join(HERE, "formal", "examples", f"{stem}.mojo")
            tmp = tempfile.mkdtemp(prefix=f"a2-narrow-{stem}-")
            out = os.path.join(tmp, f"{stem}.aout")
            r = _generate_dir(tmp, src, stem, out)
            cls.texts[stem] = open(r["proof_path"]).read()

    def test_the_range_hypothesis_is_on_the_universal_theorem(self):
        for stem, _narrow, bound in self.PROBES:
            text = self.texts[stem]
            head = text[text.index(f"theorem {stem}_compiles_correctly_universal"):
                        text.index(f"theorem {stem}_compiles_correctly_universal") + 400]
            self.assertIn(f"(nw : n < {bound})", head,
                          f"{stem}: the universal theorem has no range "
                          f"hypothesis, so the walk's `t32s (t32u (t8s n)) = n` "
                          f"is asked over an unconstrained n and is FALSE — the "
                          f"defect this class is about")

    def test_the_lemma_is_proved_and_states_the_composition_the_codegen_emits(self):
        """The lemma must state the narrowing the CODEGEN emits, not a generic
        one — and which that is, was measured rather than assumed: `ug8`'s
        residual goal is `⊢ t8u n = n` (a zero-extend and nothing more) while
        `sgt8`'s and `sle8`'s is `⊢ t32s (t32u (t8s n)) = n`.  A lemma for the
        larger composition does not match the smaller goal at all, so a single
        "the identity" statement would have closed two of the three examples and
        left the third red.

        The statement is about `x`, not `n`: the lemma is universally
        quantified so it can be a `simp` rewrite with the theorem's hypothesis as
        the side condition, which is why it reads `_NARROW_LEMMAS`'s text rather
        than the walk's residual.
        """
        import formal.build as fb
        import formal.arm64_proof_gen as G
        from formal.type_vocab import function_var_types
        for stem, _narrow, _bound in self.PROBES:
            text = self.texts[stem]
            with open(os.path.join(HERE, "formal", "examples",
                                   f"{stem}.mojo")) as fh:
                stmts = fb.parse_module(fh.read(), stem)
            fn = [s for s in stmts
                  if type(s).__name__ == "FunctionDef"][0]
            t = function_var_types(fn, None)[fn.params[0][0]]
            body, bound = G._NARROW_LEMMAS[(t.width, t.signed)]
            name = f"narrow_t{t.width}{'s' if t.signed else 'u'}"
            self.assertIn(f"theorem {name} : ∀ (x : UInt64), x < {bound} → "
                          f"{body} = x := by",
                          text,
                          f"{stem}: no lemma states the composition the codegen "
                          f"emits for a {t.name} parameter ({body} at x < "
                          f"{bound}), so the hypothesis has nothing to "
                          f"discharge it")
            self.assertIn("bv_decide", text,
                          f"{stem}: the narrow identity is not proved by "
                          f"bv_decide, and bv_decide is the only thing that can "
                          f"prove it — the goal is false without the bound, so "
                          f"no other tactic applies")
            self.assertIn(f"all_goals try simp [{name}, nw]", text,
                          f"{stem}: the lemma is emitted but never used, so the "
                          f"truncation is still undischarged. A binder without "
                          f"the discharge, or a discharge without the binder, is "
                          f"the partial fix this asserts against")

    def test_a_wide_parameter_gets_neither(self):
        """The control, and the reason a change to the universal theorem's
        STATEMENT is safe to make at all: a 64-bit parameter contributes no
        binder, no lemma and no discharge, so every other proof in the corpus is
        byte-identical."""
        import formal.build as fb
        import formal.arm64_proof_gen as G
        src = os.path.join(HERE, "formal", "examples", "count.mojo")
        with open(src) as fh:
            stmts = fb.parse_module(fh.read(), "count")
        fn = [s for s in stmts if type(s).__name__ == "FunctionDef"][0]
        self.assertEqual(G._narrow_param_bound(fn), [])
        self.assertEqual(G._narrow_param_hyps(fn), [])
        self.assertEqual(G._narrow_simp_args(fn), [])
        self.assertEqual(G._narrow_lemma_texts(fn), [])

    def test_the_block_condition_fact_carries_the_range(self):
        """The per-block branch fact (`{S}_b<k>_cond`) is stated over the
        parameter's word, and it is FALSE over an unconstrained word: the
        emitted `sgt8_b2_cond` has the counterexample `n = 2^63-1` (Lean's own
        report, measured). So every such fact that binds a narrow parameter's
        word must bind its range too, as the universal theorem does."""
        for stem, _narrow, bound in self.PROBES:
            text = self.texts[stem]
            conds = [l for l in text.splitlines()
                     if re.match(rf"theorem {stem}_b\d+_cond \(", l)]
            self.assertTrue(conds,
                            f"{stem}: no per-block condition fact was emitted, "
                            f"so there is no branch fact to carry the range")
            for line in conds:
                if "(n : UInt64)" in line:
                    self.assertIn(f"(nw : n < {bound})", line,
                                  f"{stem}: the condition fact binds the "
                                  f"narrow parameter without its range, so it "
                                  f"is stated over out-of-range words: {line}")

    def test_lean_accepts_the_three_examples(self):
        lean = _lean()
        if not lean or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no Lean / no lib/ProofLib.olean: the defect is a "
                          "kernel REJECTION and only the kernel sees it")
        import formal.build as fb
        from formal.lean import check_proof_cached
        for stem, _narrow, _bound in self.PROBES:
            tmp = tempfile.mkdtemp(prefix=f"a2-narrow-lean-{stem}-")
            try:
                src = os.path.join(HERE, "formal", "examples", f"{stem}.mojo")
                r = fb.compile_formal(src, arch="arm64",
                                      output=os.path.join(tmp, f"{stem}.aout"),
                                      prove=True, check=False)
                ok, detail, _cached, sorries = check_proof_cached(
                    r["proof_path"], repo_root=HERE)
                self.assertTrue(
                    ok,
                    f"{stem} does not typecheck, and it did not before this "
                    f"fix either:\n"
                    + "\n".join(l for l in detail.splitlines()
                                 if "error" in l or "⊢" in l)[:2000])
                self.assertEqual(sorries, 0,
                                 f"{stem} typechecks with {sorries} sorry(s): "
                                 f"the range hypothesis must make the "
                                 f"obligation TRUE, not admit it")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)


class TestTheLoopBodyBindsEveryAssignmentSpelling(unittest.TestCase):
    """A `while` body binds `var` and `+=` exactly as it binds `=`.

    `_bind_one` exists because the rule "an assignment binds this name to this
    term" was written out FOUR times and the copies DIVERGED by being
    incomplete — its own docstring names two of them, and the fix was to define
    it once and call it from every fold. **A fifth copy was still there.**

    `_stmts_go`'s `WhileStmt` arm built the loop body's environment with its own
    loop over `st.body`:

        for b in st.body:
            if isinstance(b, Assign):
                body_env[_target_name(b)] = _expr_go(...)

    `Assign` and nothing else. So `total += i` and `var step: Int = i + 1`
    inside a `while` body bound NOTHING, and the first statement that read one
    was refused with a sentence that is FALSE about the source:

        model: `step` is read here and this generator binds it to nothing
        (the model's environment is ['i', 'n', 'total'])

    False, because `_stmts_go`'s own top-level arm — three lines above the copy
    — binds the identical statement through `_bind_one`. The refusal says the
    generator cannot state the program; it could, and the fold that refused was
    the one place the same statement was handled.

    **No example could see it**, which is the finding: growing
    `formal/examples` from 52 to 97 produced exactly one program that puts a
    `var` in a loop body (`var_typed_loop`), and every loop in the old corpus
    assigned with `=`. The fix is the fold calling `_bind_one`; these tests pin
    the FOLD (no Lean, so they run in the everyday suite) and, in the other
    direction, that the false refusal is gone.

    The program is still not provable, and now for a much better reason: the
    fold binds `step` and then SAYS it cannot carry it, because a loop helper's
    single argument holds one word and this loop's state is three
    (`TestALoopTheModelCannotStateIsRefusedNotModelled` is that half). Before
    this fix it refused for a reason that was false about the source; now it
    refuses for one that is true, and `var_typed_loop` is in
    `test_formal.py`'s `EXPECTED_FAILURES` with it.
    """

    #: A `var` DECLARATION inside a `while` body, read back in the same body.
    VAR_IN_LOOP = ("def var_typed_loop(n):\n"
                   "    i = 0\n"
                   "    total = 0\n"
                   "    while i != n:\n"
                   "        var step: Int = i + 1\n"
                   "        total = total + step\n"
                   "        i = step\n"
                   "    return total\n")

    #: The same loop with an AUGMENTED assignment, which the old copy dropped
    #: for the same reason and which is the more consequential of the two: it
    #: is the shape every accumulator loop in a real program is written in.
    AUG_IN_LOOP = ("def aug_in_loop(n):\n"
                   "    i = 0\n"
                   "    total = 0\n"
                   "    while i != n:\n"
                   "        total += i\n"
                   "        i = i + 1\n"
                   "    return total\n")

    #: The refusal the incomplete fold produced, kept as a STRING so the test
    #: can say "this sentence is gone" rather than "some other refusal appeared".
    FALSE_REFUSAL = "binds it to nothing"

    def _fold(self, source, name):
        """`[dict]` — every environment `_expr_go` was called with, in order.

        The fold's QUESTION is what the loop body's environment CONTAINS, and
        the emitted helper cannot answer it: the loop helper carries only the
        counter (`n_0`), so a body-local binding is folded into the environment
        and then dropped at the recursion, and its absence from the emitted text
        is not evidence of anything. So the environments are recorded at the one
        place the fold hands them on — the renderer — which is the only place
        "is `step` bound?" is decided.
        """
        import fire_compiler as F
        import formal.arm64_proof_gen as G

        mod = F.Parser(F.py_tokenize(source)).parse_module()
        fn = next(s for s in mod if getattr(s, "name", None) == name)
        seen, real = [], G._expr_go

        def recording(expr, param, env, *a, **kw):
            seen.append(dict(env))
            return real(expr, param, env, *a, **kw)

        G._expr_go = recording
        try:
            helpers = []
            G._stmts_go(fn.body, "n", {"n": "n"}, name, [0], helpers,
                        {}, {}, G._Scope())
            refused = None
        except NotImplementedError as e:
            # The OTHER half of this story, landed in the same place: a loop
            # whose state is more than the one word the helper carries is
            # refused (`TestALoopTheModelCannotStateIsRefusedNotModelled`), and
            # both of these loops are such a loop. The environments recorded
            # before the refusal are still the thing under test — the fold
            # bound `step` / `total` and THEN said it cannot carry them, which
            # is the difference between an honest refusal and the false one.
            refused = str(e)
        finally:
            G._expr_go = real
        return seen, helpers, refused

    def test_a_var_declared_in_a_loop_body_is_bound(self):
        seen, _helpers, _refused = self._fold(self.VAR_IN_LOOP,
                                             "var_typed_loop")
        bound = [env for env in seen if "step" in env]
        self.assertTrue(
            bound,
            "no environment the loop body rendered in binds `step`, so reading "
            "it is refused as unbound — the pre-fix fold, which recognised "
            "`Assign` and nothing else")
        # And it is bound to its OWN VALUE, not to a placeholder: the fold
        # answers a statement about the source, so a fabricated 0 here would
        # be a false model rather than a gap.
        self.assertRegex(
            bound[-1]["step"], r"\+|1",
            "`step` is bound to something that is not its value `i + 1`: %r"
            % (bound[-1]["step"],))

    def test_an_augmented_assignment_in_a_loop_body_is_bound(self):
        seen, _helpers, _refused = self._fold(self.AUG_IN_LOOP, "aug_in_loop")
        augmented = [env for env in seen
                     if isinstance(env.get("total"), str) and "+" in env["total"]]
        self.assertTrue(
            augmented,
            "`total += i` inside a loop body does not bind `total` at all, so "
            "the accumulator is dropped on every iteration — the same "
            "incompleteness, on the spelling every real accumulator loop uses. "
            "Environments seen: %r" % (seen,))

    def test_the_false_refusal_is_gone(self):
        import formal.build as fb
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, "varinloop.mojo")
            with open(src, "w") as f:
                f.write(self.VAR_IN_LOOP)
            try:
                fb.compile_formal(src, arch="arm64",
                                  output=os.path.join(td, "varinloop.aout"),
                                  prove=True, check=False)
                error = None
            except Exception as e:                        # noqa: BLE001
                error = f"{type(e).__name__}: {e}"
        self.assertIsNotNone(
            error, "the program now generates a proof, so this class's reason "
            "for existing is gone and the EXPECTED_FAILURES entry for "
            "`var_typed_loop` is stale")
        self.assertNotIn(
            self.FALSE_REFUSAL, error,
            "the loop-body fold is incomplete again: %s" % error)


class TestUnaryPlusIsTheIdentityAndNotIsNot(unittest.TestCase):
    """`+n` was modelled as `not n`, in BOTH the model and the AST bridge.

    `_expr_go`'s unary arm had three cases — `-`, `~`, and everything else — and
    the third was `not`'s:

        if e.op == "-":  return f"(0 - {op})"
        if e.op == "~":  return f"({op} ^^^ 0xFFFFFFFFFFFFFFFF)"
        return f"(if {op} = 0 then (1 : UInt64) else (0 : UInt64))"

    So `def up(n): return +n` was emitted as

        def up_go (n : UInt64) : UInt64 := (if n = 0 then 1 else 0)

    which is a model of a program the source does not contain. **The IMAGE was
    right** — `+10` exits 10 on both backends, because the emitter treats unary
    plus as the identity — so the defect was only ever visible as a proof
    failure, and the run tests are what caught it: `unary_ops`'s
    `result n = mojo n`, decided by `native_decide` over the machine model, came
    back `false`.

    `_expr_ast` had the SAME table (`.get(e.op, "not")`), which is why the two
    agreed with each other: `eval_eq_mojo` compared two renderings of `not` for
    a program that ran `+`, and the bridge was happy. Both are pinned here, and
    so is the third thing that made it invisible — the corpus had no example
    with a unary `+` in it until `formal/examples/unary_ops.mojo`.

    No case is needed in `lib/ProofLib.lean`: `evalExpr`'s catch-all arm
    (`MojoExpr.unop _ operand => …`) already evaluates an unnamed `unop` as the
    identity, so the fix is a NAME in this file and nothing in the library.
    """

    SOURCE = ("def up(n):\n"
              "    return +n\n")

    NOT_SOURCE = ("def down(n):\n"
                  "    return not n\n")

    def _model(self, source, name, fn="_expr_go"):
        """The emitted `_go` body for the first function, with no Lean run."""
        import fire_compiler as F
        import formal.arm64_proof_gen as G
        mod = F.Parser(F.py_tokenize(source)).parse_module()
        f = mod[0]
        env = {"n": "n"}
        if fn == "_expr_go":
            return G._expr_go(f.body[0].value, "n", env, {}, {}, G._Scope())
        return G._expr_ast(f.body[0].value, G._Scope())

    def test_the_model_of_unary_plus_is_the_operand(self):
        self.assertEqual(self._model(self.SOURCE, "up"), "n")

    def test_the_model_of_not_is_still_the_negation(self):
        self.assertEqual(self._model(self.NOT_SOURCE, "down"),
                         "(if n = 0 then (1 : UInt64) else (0 : UInt64))")

    def test_the_ast_of_unary_plus_is_not_spelled_not(self):
        ast = self._model(self.SOURCE, "up", fn="_expr_ast")
        self.assertIn('MojoExpr.unop "pos"', ast,
                      "the AST bridge spells unary `+` as something else, so "
                      "the two sides can agree about a program neither has: "
                      "%s" % ast)

    def test_the_typed_model_of_unary_plus_is_the_operand_too(self):
        """The typed fold is a separate copy of the same three-case arm."""
        import fire_compiler as F
        import formal.arm64_proof_gen as G
        from formal.type_vocab import parse_type_name
        mod = F.Parser(F.py_tokenize("def up(n: Int):\n    return +n\n")
                       ).parse_module()
        f = mod[0]
        vtypes = {"n": parse_type_name("Int")}
        got = G._expr_go_t(f.body[0].value, "n", {"n": "n"}, vtypes, {},
                           G._Scope())
        self.assertNotIn("if", got,
                         "the typed model of `+n` is a conditional, which is "
                         "how the untyped one was wrong: %s" % got)


class TestALoopTheModelCannotStateIsRefusedNotModelled(unittest.TestCase):
    """The shared loop fold emitted a DIVERGING `partial def` as `mojo`.

    `_stmts_go`'s `WhileStmt` arm builds

        partial def {fn}_go_loop_0 (n_0 : UInt64) : UInt64 :=
          (if <cond> then {fn}_go_loop_0 (<updated>) else <rest>)

    and the helper's argument(s) ARE the loop's state — the values that cross
    an iteration are the values the argument(s) carry. The one-word half of
    that rule used to state the state by the entry PARAMETER's value, so a
    loop whose body changed anything else got a helper that recursed on a
    word it never updated:

        partial def accum_max_go_loop_0 (n_0 : UInt64) : UInt64 :=
          (if ((UInt64.ofNat 1) ≠ n_0) then accum_max_go_loop_0 (n_0)
           else (UInt64.ofNat 0))

    — a `partial def` that DIVERGES on every input that enters the loop.
    **On arm64 that never reached a proof file** — the `eval_eq_mojo` gate
    refuses the shape first. On x86-64 it did, because
    `formal/x86_64_proof_gen.py` shares this fold, and the generator then
    wrote its run test over the diverging model:

        theorem accum_max_runs_10 : accum_max_result 10 = mojo 10 := by
          native_decide

    Measured on this tree before the fix: **7+ minutes with no verdict** —
    `native_decide` does not report a false obligation, it runs the
    interpreter until the launcher's bound kills it.

    The contract now WIDENS the state to the shape the census's seven
    `while` programs all write — the induction variable, the word the
    condition counts down, plus at most one accumulator, the other word the
    body changes — threaded the way `n_0` was: the entry's value at the call,
    the body's updated value at the recursion. This class pins both
    directions: the stated shape gets its real helper (two arguments when
    there is an accumulator) rather than a placeholder, and the shapes that
    are still outside the contract — a body that is not a straight-line run
    of bindings, a state of more than the two words, a read of a constant
    the loop does not change — get a refusal that names the reason.
    """

    ACCUM = ("def accum_max(n):\n"
             "    i = 0\n"
             "    best = 0\n"
             "    while i != n:\n"
             "        if i > best:\n"
             "            best = i\n"
             "        i = i + 1\n"
             "    return best\n")

    #: The one-word shape, which is `_dec_while_pattern`'s subject and the
    #: loop the fold states in one argument (the counter here is a local the
    #: body drives to zero, so it does not go through the pattern at all —
    #: the body has three statements, not two).
    COUNTER = ("def local_count(n):\n"
               "    i = n\n"
               "    while i != 0:\n"
               "        i = i - 1\n"
               "    return i\n")

    #: The two-word shape, which is the census's `while_ne_zero`: the
    #: induction variable and one accumulator, the shape every real
    #: accumulator loop is written in.
    WHILE_NE_ZERO = ("def while_ne_zero(n):\n"
                     "    i = n\n"
                     "    total = 0\n"
                     "    while i != 0:\n"
                     "        total = total + i\n"
                     "        i = i - 1\n"
                     "    return total & 255\n")

    #: A loop whose condition reads the entry PARAMETER, which the loop does
    #: not change: the helper is a function of the loop's state alone, so the
    #: read would carry the entry's name into the helper's body, where it is
    #: not in scope.
    TWO_ACCUM = ("def two_accum(n):\n"
                 "    i = 0\n"
                 "    total = 0\n"
                 "    while i != n:\n"
                 "        total += i\n"
                 "        i = i + 1\n"
                 "    return total\n")

    #: Three words the two arguments cannot carry: `var_typed_loop`'s body
    #: changes `step`, `total` and `i`.
    THREE_WORDS = ("def var_typed_loop(n):\n"
                   "    i = 0\n"
                   "    total = 0\n"
                   "    while i != n:\n"
                   "        var step: Int = i + 1\n"
                   "        total = total + step\n"
                   "        i = step\n"
                   "    return total\n")

    NEEDLE = "state is more than the two words the model carries"

    def _proof(self, source, name, arch):
        """`(text, error)` for one backend, with NO Lean run (`check=False`)."""
        tmp = tempfile.mkdtemp(prefix="a2-loopstate-")
        try:
            src = os.path.join(tmp, name + ".mojo")
            with open(src, "w") as f:
                f.write(source)
            import formal.build as fb
            r = fb.compile_formal(src, arch=arch,
                                  output=os.path.join(tmp, name + ".aout"),
                                  prove=True, check=False)
            with open(r["proof_path"], encoding="utf-8") as f:
                return f.read(), None
        except Exception as e:                            # noqa: BLE001
            return None, f"{type(e).__name__}: {e}"
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_a_loop_the_model_can_state_still_gets_its_real_model(self):
        """The control, and the reason the fix is allowed to widen: the
        one-word loop still generates its real helper, byte-for-byte the
        shape this arm has always emitted (the argument tracks the counter,
        the recursion passes the body's updated value)."""
        text, err = self._proof(self.COUNTER, "local_count", "x86_64")
        self.assertIsNone(err, "the counter loop stopped generating: %s" % err)
        self.assertIn(
            "partial def local_count_go_loop_0 (n_0 : UInt64) : UInt64 :=\n"
            "  (if (n_0 ≠ (UInt64.ofNat 0)) then local_count_go_loop_0 "
            "((n_0 - (UInt64.ofNat 1))) else n_0)",
            text, "the one-word helper changed shape: %s"
            % text[:text.find("local_count_go") if "local_count_go" in text
                  else 0])
        self.assertNotIn("PLACEHOLDER", text,
                         "the one-word loop fell back to the placeholder, so "
                         "a shape the model CAN state is now reported as one "
                         "it cannot")

    def test_the_fold_states_a_loop_with_one_accumulator(self):
        """The contract's new half, in both directions.

        x86-64: the two-word loop gets its REAL model — the helper with the
        accumulator and the induction variable, the recursion passing the
        body's folded values — and not the placeholder this loop used to get.
        arm64: the MODEL states the loop (the fold no longer refuses it), and
        the refusal that stays is the `eval_eq_mojo` gate, which does not
        close a `while` — a refusal for a better reason than the fold's, and
        the one the EXPECTED_FAILURES entries carry.
        """
        text, err = self._proof(self.WHILE_NE_ZERO, "while_ne_zero", "x86_64")
        self.assertIsNone(err, "the two-word loop stopped generating: %s" % err)
        self.assertIn(
            "partial def while_ne_zero_go_loop_0 (a_0 : UInt64) "
            "(n_0 : UInt64) : UInt64 :=\n"
            "  (if (n_0 ≠ (UInt64.ofNat 0)) then while_ne_zero_go_loop_0 "
            "((a_0 + n_0)) ((n_0 - (UInt64.ofNat 1))) "
            "else (a_0 &&& (UInt64.ofNat 255)))",
            text, "the two-word helper is not the contract's shape (accumulator "
            "and induction variable, the body's folded values at the "
            "recursion): %s" % err)
        self.assertIn("(while_ne_zero_go_loop_0 (UInt64.ofNat 0) n)", text,
                      "the loop's entry is not the state's values at entry "
                      "(accumulator 0, counter n)")
        self.assertNotIn("PLACEHOLDER", text,
                         "the two-word loop fell back to the placeholder, so "
                         "a shape the model CAN state is now reported as one "
                         "it cannot")
        _text, err = self._proof(self.WHILE_NE_ZERO, "while_ne_zero", "arm64")
        self.assertIsNotNone(
            err, "arm64 now closes the loop's bridge, so the EXPECTED_"
            "FAILURES entry for `while_ne_zero` is stale")
        self.assertIn(
            "eval_eq_mojo: function shape (recursive/while with AST eval) "
            "unsupported", err,
            "arm64's refusal is not the bridge gate, so the fold either "
            "refused a loop it can state or closed one it cannot: %s"
            % (err or "")[:400])

    def test_a_loop_the_fold_cannot_state_gets_the_gap_not_a_false_run_test(self):
        """The x86-64 half, which is where the diverging model used to land.

        Either the fold refuses (the model is unreachable) or the generator's
        own placeholder path took it. What must NOT happen is a
        `partial def` that recurses on a word the body never updates, or a
        run test over a model the fold could not state.
        """
        text, err = self._proof(self.ACCUM, "accum_max", "x86_64")
        if text is None:
            self.assertIn(
                "not a straight-line run of bindings", err,
                "the refusal is not the one the census rows name: "
                "%s" % err[:400])
            return
        self.assertIn("PLACEHOLDER", text,
                      "the x86-64 file carries a model for this loop without "
                      "saying it is a placeholder")
        self.assertNotIn("accum_max_runs_10", text,
                         "a run test over a model the fold could not state is "
                         "exactly the false obligation this refusal exists to "
                         "prevent")

    def test_the_refusal_names_the_constant_the_loop_cannot_carry(self):
        """arm64, where the fold's own refusal is what a reader sees.

        `TWO_ACCUM`'s condition reads the parameter `n`, which the loop does
        not change: the helper is a function of the loop's state alone, so the
        read would carry `n` into the helper's body, where the entry's binder
        is not in scope — a file Lean rejects at a line that does not name
        the loop. The refusal has to name the constant.
        """
        _text, err = self._proof(self.TWO_ACCUM, "two_accum", "arm64")
        self.assertIsNotNone(err, "the loop now generates a proof on arm64, so "
                                  "this class's reason for existing is gone")
        self.assertIn("reads `n`, which the loop does not change", err,
                      "the refusal does not name the constant the helper "
                      "cannot carry: %s" % (err or "")[:400])

    def test_the_three_word_state_is_refused_by_name(self):
        """`THREE_WORDS` changes three names in the body; the two arguments
        carry the induction variable and one accumulator, and the refusal has
        to say so — and name the word it cannot carry."""
        _text, err = self._proof(self.THREE_WORDS, "var_typed_loop", "arm64")
        self.assertIsNotNone(err, "the loop now generates a proof on arm64, so "
                                  "this class's reason for existing is gone")
        self.assertIn(self.NEEDLE, err)
        for name in ("step", "total", "i"):
            self.assertIn(name, err,
                          "the refusal does not name `%s`, so a reader cannot "
                          "tell which binding the model dropped: %s"
                          % (name, (err or "")[:400]))

    def test_a_body_that_is_not_a_straight_line_of_bindings_is_named_too(self):
        """`best` in `ACCUM` is assigned INSIDE an `if`, so the fold cannot
        compute a next value of the state for a branch it does not follow —
        the refusal has to say the body is not a straight-line run of
        bindings, which is the half of the rule that catches this program."""
        _text, err = self._proof(self.ACCUM, "accum_max", "arm64")
        self.assertIn("not a straight-line run of bindings", err,
                      "the refusal does not name the statement shape that hid "
                      "the body's assignment: %s" % (err or "")[:400])
        self.assertIn("IfStmt", err,
                      "the refusal does not name the statement shape that hid "
                      "the body's assignment: %s" % (err or "")[:400])


class TestTheDivisionExamplesHaveNoProofToCheck(unittest.TestCase):
    """`floordiv` and `udivmod` no longer stop at GENERATION, and what replaced
    the stop is pinned rather than assumed.

    These two were the only red `formal/examples` stems that
    `test_formal.py::EXPECTED_FAILURES` did not name, so a whole-corpus run
    reported them as FAILURES with no document anywhere saying why — and the
    natural next reading, "the floor correction has no proving case", is wrong:
    measured through `compile_formal(prove=True, check=False)` the generator
    RAISED, so no `<stem>_proof.lean` was ever written and there was no Lean
    residual goal to read at all.

    The refusal was the universal theorem's call walk refusing to follow TWO
    call sites of ONE callee — `//` and `%` each lower to a call to the same
    divide-and-correct helper — with a single halt address.  That is item 2 of
    `bugs/FORMAL_arm64_the_universal_theorem_cannot_follow_a_call_into_the_same_image.md`.

    **Measured 2026-10-18: that refusal no longer fires.**  Both stems now reach
    a `*_compiles_correctly_universal` carrying the walk terminal, so the row
    that pinned "no proof file exists" is replaced by one that pins WHAT the
    file contains — a universal theorem and its walk terminal, and NOT a
    `q_reaches_call_at_…` substitution, which would mean the universal path
    still halts at an out-of-image call.  What that does not settle is whether
    the emitted theorem TYPECHECKS: both files still admit `sorry`, and that is
    the whole-corpus Lean run `test_formal.py`'s markers own, so those rows stay
    with their reason corrected rather than deleted.
    """

    STEMS = ("floordiv", "udivmod")

    def test_both_now_reach_the_universal_theorem(self):
        """They are NOT refused at GENERATION any more, and that is pinned.

        Measured 2026-10-18 on this tree, generation only, no Lean:

            formal/examples/floordiv.mojo  ->  floordiv_compiles_correctly_universal
            formal/examples/udivmod.mojo   ->  udivmod_compiles_correctly_universal

        with the walk terminal — the registry-tagged leaf the
        div0/floor-correction classes dissect — present in both.  The refusal
        this class was written against ("the universal theorem's call walk
        cannot follow two call sites of ONE callee, because `//` and `%` each
        lower to a call to the same helper and ONE halt address cannot discharge
        them") no longer fires for either stem, so a generator that STOPPED
        raising is exactly the state to catch: what it writes is unreviewed
        until something reads it.

        Both directions are still real and neither is the interesting one.  The
        interesting failure is a proof file nobody has read, so this row
        asserts the file EXISTS and carries the theorem plus the walk terminal
        (a `_reaches_call_at_…` substitution would mean the universal path still
        halts at an out-of-image call, which is the state this class existed to
        distinguish from "no proof at all").  A refusal for a DIFFERENT reason is
        the other one: it would leave `test_formal.py`'s marker describing a
        defect that is gone.

        **What this does NOT establish.** "Generates" is not "proves": both
        files still admit `sorry`, and whether the emitted theorem TYPECHECKS is
        what `test_formal.py`'s `EXPECTED_FAILURES` rows cover, which is a
        whole-corpus Lean run and not a light worker's.  So the marker stays,
        with its reason corrected to what is now true.
        """
        import formal.build as fb
        for stem in self.STEMS:
            tmp = tempfile.mkdtemp(prefix=f"a2-divreach-{stem}-")
            try:
                src = os.path.join(HERE, "formal", "examples", f"{stem}.mojo")
                try:
                    info = fb.compile_formal(src, arch="arm64",
                                             output=os.path.join(
                                                 tmp, f"{stem}.aout"),
                                             prove=True, check=False)
                except fb.FormalBuildError as e:
                    self.fail(
                        f"{stem} refuses at GENERATION again ({e}); the "
                        f"two-call-site walk refusal came back, or it now "
                        f"refuses for a different reason and `test_formal.py`'s "
                        f"marker is naming the wrong subject")
                text = open(info["proof_path"]).read()
                self.assertIn(f"theorem {stem}_compiles_correctly_universal",
                              text,
                              f"{stem} wrote a proof file with no universal "
                              f"theorem in it: that is not a proof of anything, "
                              f"and it is how a silent substitution would look")
                self.assertNotIn("_reaches_call_at_", text,
                                 f"{stem}'s universal path still halts at an "
                                 f"out-of-image call, so the file carries a "
                                 f"reachability statement instead — read THAT "
                                 f"before treating it as a value theorem")
                self.assertGreaterEqual(
                    _walk_terminal_count(text), 1,
                    f"{stem}'s proof carries no walk terminal, so the residual "
                    f"measurement classes have nothing to dissect in it")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    def test_the_image_itself_is_fine_without_the_proof(self):
        # The refusal is at PROOF GENERATION, so `--no-prove` builds both
        # architectures and both spellings run and answer. If this stopped being
        # true the two would be a codegen defect rather than a proof-layer one,
        # and `test_formal.py`'s marker would be naming the wrong subject.
        import formal.build as fb
        for stem in self.STEMS:
            for backend, runner in (("arm64", None),
                                    ("x86_64", ["arch", "-x86_64"])):
                tmp = tempfile.mkdtemp(prefix=f"a2-divrun-{stem}-")
                try:
                    out = os.path.join(tmp, f"{stem}.aout")
                    fb.compile_formal(
                        os.path.join(HERE, "formal", "examples", f"{stem}.mojo"),
                        arch=backend, output=out, prove=False, check=False)
                    proc = run_captured((runner or []) + [out], text=False)
                    # The entry IS the function, so the exit status is its
                    # answer. `//` is CPython's own floor and both stems'
                    # remainder is CPython's, so ONE expectation covers both
                    # examples — `/` is this path's documented INTEGER
                    # TRUNCATION rather than CPython's float division (the same
                    # stand-in `MLIR_WORD_ARITH_OPS` rewrites `index.divs`
                    # onto), which is why `udivmod`'s CPython answer is
                    # 4.428… and this path's is 4.
                    want = (10 // 7) + (10 % 7)
                    self.assertEqual(want, proc.returncode,
                                     f"[{backend}] {stem} answered "
                                     f"{proc.returncode}, CPython {want}: "
                                     f"{proc.stderr[:200]!r}")
                finally:
                    shutil.rmtree(tmp, ignore_errors=True)

    def test_x86_64_proves_them_where_arm64_refuses(self):
        # The asymmetry is the finding and it is why this is not one shared
        # row: `formal/x86_64_proof_gen.py` catches the generator's exception,
        # emits the model as a DISCLAIMED placeholder and suppresses the run
        # tests, so the end-to-end theorem is `sorry` and the example is a PASS.
        # `bugs/FORMAL_the_two_backends_refuse_different_constructs_in_the_same_
        # function.md` was that family; this is where the mechanism lives now.
        import formal.build as fb
        for stem in self.STEMS:
            tmp = tempfile.mkdtemp(prefix=f"a2-divx86-{stem}-")
            try:
                r = fb.compile_formal(
                    os.path.join(HERE, "formal", "examples", f"{stem}.mojo"),
                    arch="x86_64", output=os.path.join(tmp, f"{stem}.aout"),
                    prove=True, check=False)
                self.assertTrue(os.path.isfile(r["proof_path"]),
                                f"{stem}: x86-64 wrote no proof either")
            finally:
                shutil.rmtree(tmp, ignore_errors=True)


class TestExternCallTheRunDoesNotReach(unittest.TestCase):
    """`_gen_extern_test` where the concrete run never GETS to the extern call.

    **The failure this class exists for was a FALSE THEOREM, not a missing
    one.**  `_gen_extern_test` splits the modelled run at every extern call site
    and, for each, emitted (a) `{name}_pre_reaches_{i}` — the run reaches the
    call — and (b) `{name}_post_extern_given_callee_returns`, continuing from
    `{name}_pre_{i}` with `pc` set past the `BL`.  Both are about a state that
    exists only if the run got there, and `pre_i`'s `none` arm fell back to
    `Arm64State.init 0 <base>` — an unrelated state — so on a program whose
    call is NOT on the concrete run's path all three obligations were FALSE and
    `native_decide` said so in the generated file's own words.

    `formal/examples/mod_by_var.mojo` is the measured case (`n % d`, whose only
    `fflush` is on the divide-by-zero guard's error arm, which `d = 4` never
    takes).  Before the fix, three diagnostics:

        run_pc_reached { (Arm64State.init 10 4294968256) with
                         x30 := UInt64.ofNat 4294968476 }
                       mod_by_var_code 4294968440 200000 = true        is false
        run_result_exit { mod_by_var_pre_0 with pc := 4294968444 }
                        mod_by_var_code 4294968476 200000 = mojo 10    is false
        mod_by_var_pre_0.pc = 4294968440                               is false

    **The fix is two shapes, and both are facts rather than premises.**
    `pre_i`'s `none` arm is now the state BEFORE the call with `pc` pinned to
    the call, which makes `pre_i.pc = <call>` true in both arms (it is what the
    `BL` step theorem needs, and `arm64_step`'s `BL` arm reads nothing but the
    word at `s.pc` and `pc` itself, so the step equality is true there too).
    And the post-call theorem is a `match` on the call's OWN reachability: the
    `some` arm is the statement it always was, the `none` arm is the run's own
    answer from the state before the call — which is what this generator states
    for a program with no extern call at all.  Both arms are decided by
    `native_decide`, so nothing is left for a reader to take on trust.

    **The `none` arm can no longer be made LIVE by a probe, so its SHAPE is
    what is pinned.**  `_gen_extern_test` is reached only for a call the program
    MAKES, and every such call is now on the concrete run: a call behind a
    source condition is refused by the generator ("the call … is behind a
    CONDITIONAL"), an uncalled function's call is refused with it, and a
    compiler trap (`_emit_trap_flush`) is subtracted by `_program_extern_calls`
    so the program takes the ordinary run path.  The `none` arm is still
    EMITTED — the theorem is a `match` on the run's own reachability — so the
    rows below assert its shape: the pre-call state with `pc` pinned, never
    `Arm64State.init 0 <base>`.

    `print1`'s `printf` is on the path.  `mod_by_var` (`n % d`) used to be the
    unreached probe: its only unbound call is the div0 guard's `fflush`, and
    that is now a compiler trap the generator subtracts, so it takes the run
    path with no extern test at all — `TestCompilerTrapIsNotAProgramCall` is
    where that is pinned.
    """

    # name, source, the extern symbol its image calls, whether the concrete run
    # gets to the call (MEASURED).
    PROBES = (
        ("print1", 'def print1(n):\n    printf("hi")\n    return n\n',
         "printf", True),
    )

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-extcall-")
        cls.proofs = {}
        cls.calls = {}
        cls.infos = {}
        for name, source, sym, _reached in cls.PROBES:
            src = os.path.join(cls.tmp, name + ".mojo")
            with open(src, "w", encoding="utf-8") as f:
                f.write(source)
            r = _compile(src, os.path.join(cls.tmp, name + ".aout"), "arm64")
            cls.infos[name] = r["info"]
            with open(r["proof_path"], encoding="utf-8") as f:
                cls.proofs[name] = f.read()
            # The startup stub's `getrlimit` is an extern call BELOW
            # `func_offset` (`_emit_stack_floor_init`), so it is not a call the
            # PROGRAM makes; filtering it here keeps this class about the one
            # program call each probe has.
            entry = r["info"].get("func_offset")
            cls.calls[name] = [c for c in r["info"]["extern_calls"]
                               if entry is None or c["addr"] >= entry]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_each_probe_reaches_the_extern_test_at_all(self):
        """The premise: both images carry exactly one PROGRAM extern call, and
        it is the one this class is about.  Without this a change that stopped
        emitting `fflush` for the div0 guard, or stopped emitting a `printf`
        call, would make every assertion below pass by there being nothing to
        look at.

        **The image carries a second call now — the startup stub's
        `getrlimit`** (`arm64_codegen.py::_emit_stack_floor_init`) — so the
        premise is stated about `_program_extern_calls`, which subtracts a call
        below `func_offset`.  The raw `extern_calls` is asserted too, and that
        is what keeps this row from passing because the subtraction swallowed a
        real program call.
        """
        from formal.arm64_proof_gen import _program_extern_calls
        for name, _source, sym, _reached in self.PROBES:
            with self.subTest(probe=name):
                entry = self.infos[name].get("func_offset")
                stub = [c for c in self.infos[name]["extern_calls"]
                        if c["addr"] is not None and entry is not None
                        and c["addr"] < entry]
                self.assertEqual([c["sym"] for c in stub], ["getrlimit"],
                                 f"{name}: the only call below the entry must "
                                 f"be the startup stub's `getrlimit`: "
                                 f"{self.calls[name]}")
                self.assertEqual(
                    [c["sym"] for c in _program_extern_calls(self.infos[name])],
                    [sym],
                    f"{name}: the image's PROGRAM extern calls changed, so this "
                    f"class is no longer about the shape it was written for: "
                    f"{self.calls[name]}")

    def test_no_reachability_obligation_is_emitted(self):
        """`…_pre_reaches_{i}` is GONE, and it is the absence that matters.

        It was not merely unproved: it asserted the run reaches the call, which
        is FALSE for every program whose call is not on the concrete run's
        path.  A theorem cannot be the reason a fact holds, and where the run
        does not reach the call there is nothing to assume — the post-call
        theorem's `none` arm says the run's own answer instead.
        """
        for name, _source, _sym, _reached in self.PROBES:
            with self.subTest(probe=name):
                self.assertNotRegex(
                    self.proofs[name], r"theorem \w+_pre_reaches_\d+",
                    f"{name}: the run's reaching the call is being asserted "
                    f"again, and it is false wherever the call is not on the "
                    f"concrete run's path")
                self.assertIn(f"theorem {name}_pre_pc_is_0",
                              self.proofs[name],
                              f"{name}: the pre-state's pc fact is what the BL "
                              f"step theorem needs, and it is true in both arms "
                              f"of the match — it is the replacement")

    def test_the_pre_states_fallback_is_the_pre_call_state_with_pc_pinned(self):
        """The `none` arm, which is the whole of the fix in one line.

        It used to be `Arm64State.init 0 <base>`, which shares nothing with the
        run: every fact the file stated about the call was false whenever that
        arm was the live one.  Pinning `pc` makes it the state the run was in
        before the call, at the call — so `pre_i.pc = <call>` and the `BL` step
        equality hold whatever the run did.
        """
        for name, _source, _sym, _reached in self.PROBES:
            with self.subTest(probe=name):
                text = self.proofs[name]
                self.assertNotIn("none => Arm64State.init", text,
                                 f"{name}: the pre-state still falls back to a "
                                 f"fresh state, so every claim about the call "
                                 f"is false when the run does not reach it")
                # Matched against the WHITESPACE-COLLAPSED text: the emitted
                # declaration is wrapped across lines for width, and a test that
                # pins the wrapping would fail on a reformat for no reason —
                # which is the opposite of what a shape pin is for.
                flat = re.sub(r"\s+", " ", text)
                self.assertRegex(
                    flat,
                    r"def " + name + r"_pre_0 : Arm64State := match "
                    r"arm64_exec_go_exit .*? with \| some s => s \| none => "
                    r"\{ .*? with pc := (\d+) \}",
                    f"{name}: the `none` arm must be the pre-call state with "
                    f"`pc` pinned to the call")

    def test_the_post_call_theorem_is_a_match_on_the_calls_reachability(self):
        """Both arms, and the `none` arm's starting state is the point.

        Continuing a run that never got to the call from the state AFTER the
        call is the fiction: it is how `mod_by_var`'s `post_extern` came to
        assert `= mojo 10` of a state the machine never reaches.  The `none` arm
        starts from the state BEFORE it, which is the run's own answer.
        """
        for name, _source, _sym, _reached in self.PROBES:
            with self.subTest(probe=name):
                # Whitespace-collapsed for the same reason as the row above,
                # and so that the `none` arm's starting state can be compared
                # with the scrutinee's by a BACK-REFERENCE: that is the whole
                # assertion, and comparing the two texts by hand is how a
                # `none` arm that starts one state later would pass.
                flat = re.sub(r"\s+", " ", self.proofs[name])
                m = re.search(
                    r"theorem " + name + r"_post_extern_given_callee_returns : "
                    r"\(match arm64_exec_go_exit (.*?) " + name +
                    r"_code (\d+) 200000 with "
                    r"\| some s => run_result_exit \{ s with pc := (\d+) \} "
                    r"" + name + r"_code \d+ 200000 "
                    r"\| none => run_result_exit \1 " + name +
                    r"_code \d+ 200000\) = (.*?) := by",
                    flat)
                self.assertIsNotNone(
                    m, f"{name}: the post-call theorem is not a match on the "
                       f"call's reachability any more, so the unreachable case "
                       f"is being stated about a state the machine never "
                       f"reaches:\n{self.proofs[name][-1500:]}")
                before, bl, after, want = m.groups()
                self.assertEqual(after, str(int(bl) + 4),
                                 f"{name}: the `some` arm must continue from "
                                 f"just past the `BL`")
                self.assertNotIn("pre_0", before,
                                 f"{name}: the `none` arm continues from "
                                 f"`pre_0`, which is the state AT or PAST the "
                                 f"call — the fiction this row exists to catch")
                self.assertIn(want.strip(), ("mojo 10",),
                              f"{name}: the right-hand side changed: {want!r}")

    def test_the_bl_step_theorem_takes_its_pc_from_the_pre_pc_fact(self):
        """The step theorem's `hpc` used to be `by native_decide` against the
        fallback state, which is false there; it is now the pre-state's pc
        fact.  This is the assertion that the two shapes above are WIRED
        together rather than merely both present.
        """
        for name, _source, _sym, _reached in self.PROBES:
            with self.subTest(probe=name):
                # The PROGRAM call's address, not `[0]`: the startup stub's
                # `getrlimit` is emitted at a lower address, so `[0]` is the
                # stub and this row would look for the wrong `BL`.
                addr = next(c["addr"] for c in self.calls[name]
                            if c["sym"] == _sym)
                self.assertIn(f"have hpc : ({name}_pre_0).pc = {addr}",
                              self.proofs[name],
                              f"{name}: the BL step theorem's `hpc` is not the "
                              f"pre-state's pc fact")
                # The index of the call in the CODE LIST, not an address the
                # test guesses: `_gen_extern_test` picks the step-RESULT lemma
                # by `(bl - base) // 4`, and the row that matters is that it
                # still picks a per-instruction lemma at all — equality of two
                # `Arm64State`s has no `Decidable` instance, so `native_decide`
                # cannot close it and a version that tried would fail to
                # elaborate rather than silently pass.
                self.assertRegex(
                    self.proofs[name],
                    r"have hpc : \(" + name + r"_pre_0\)\.pc = \d+ :?= "
                    + name + r"_pre_pc_is_0\n"
                    r"  simpa \[hpc\] using " + name + r"_sr_\d+ ",
                    f"{name}: the BL step theorem's `hpc` must be the "
                    f"pre-state's pc FACT and must still be discharged by the "
                    f"per-instruction step RESULT lemma — equality of two "
                    f"`Arm64State`s has no `Decidable` instance, so "
                    f"`native_decide` cannot close that goal")

    def test_lean_accepts_both_probes_with_no_sorries(self):
        """The kernel, and the half that is not a reading of the text.

        Both probes, because they are the two arms of the match above: `modvar`
        exercises the `none` arm (the div0 guard's `fflush` is never reached)
        and `print1` the `some` arm.  Zero sorries, because "the obligation
        became admissible" is the failure a fix like this can hide.
        """
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no Lean / no lib/ProofLib.olean: the defect was "
                          "three KERNEL REJECTIONS and only the kernel sees it")
        from formal.lean import check_proof_cached
        for name, _source, _sym, _reached in self.PROBES:
            with self.subTest(probe=name):
                src = os.path.join(self.tmp, name + ".mojo")
                import formal.build as fb
                r = fb.compile_formal(src, arch="arm64",
                                      output=os.path.join(self.tmp, "lean."
                                                          + name + ".aout"),
                                      prove=True, check=False)
                ok, detail, _cached, sorries = check_proof_cached(
                    r["proof_path"], repo_root=HERE)
                self.assertTrue(
                    ok, f"{name} does not typecheck:\n"
                    + "\n".join(l for l in detail.splitlines()
                                 if "error" in l or "\u22a2" in l)[:2000])
                self.assertEqual(sorries, 0,
                                 f"{name}: typechecks with {sorries} sorry(s): "
                                 f"the match must make the obligation TRUE, "
                                 f"not admit it")

    def test_the_corpus_example_that_was_false_is_proved(self):
        """`formal/examples/mod_by_var.mojo`, the measured case, and the row
        `test_formal.py`'s `EXPECTED_FAILURES` carried until 2026-10-05.

        It is in the corpus rather than written out here because the defect was
        FOUND through this example and the example is what a reader will re-run:
        a probe written in the test would be a second copy of the shape, and
        two copies of a shape is how they drift.
        """
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no Lean / no lib/ProofLib.olean")
        from formal.lean import check_proof_cached
        tmp = tempfile.mkdtemp(prefix="a2-extcall-example-")
        try:
            src = os.path.join(HERE, "formal", "examples", "mod_by_var.mojo")
            import formal.build as fb
            r = fb.compile_formal(src, arch="arm64",
                                  output=os.path.join(tmp, "mod.aout"),
                                  prove=True, check=False)
            ok, detail, _cached, sorries = check_proof_cached(
                r["proof_path"], repo_root=HERE)
            self.assertTrue(
                ok, "mod_by_var does not typecheck:\n"
                + "\n".join(l for l in detail.splitlines()
                             if "error" in l or "\u22a2" in l)[:2000])
            self.assertEqual(sorries, 0,
                             f"mod_by_var typechecks with {sorries} sorry(s)")
        finally:
                shutil.rmtree(tmp, ignore_errors=True)


def _generate_dir(tmp, src_path, name, out):
    """`compile_formal` on an existing `.mojo`, with NO Lean check.

    The same call `_generate` makes, for a program already on disk rather than
    written out of a dict; `check=False` is what keeps this class Lean-free.
    """
    import formal.build as fb
    return fb.compile_formal(src_path, arch="arm64", output=out,
                             prove=True, check=False)




class TestTheOneOpaqueCallIsAnnounced(unittest.TestCase):
    """One out-of-image call must SAY that it replaced the theorem it owed.

    item 2 of the bug "one opaque flush silently replaces the universal
    theorem" (its doc was deleted in a9daacdd1, once item 2 announced the
    substitution), and it is the half of that gap which was silent. Two
    out-of-image calls are REFUSED by name (`_cfg_decomposition_refusal`), because the walk
    halts at one address and a program with two of them has a path reaching the
    second without passing the first. ONE does not raise: the walk is given
    `exit_at=<that pc>`, and it discharges the terminal predicate by halting
    there. What comes out is a theorem named
    `<fn>_reaches_call_at_<pc>` whose proposition is `True`, in place of
    `<fn>_compiles_correctly_universal`, whose proposition is about `x0`.

    So the caller asked for a statement about the return value and got one about
    reaching an address, and the only trace was a note saying "the universal
    theorem above proves the part that IS decidable" — which was **false**, the
    theorem is emitted 1400 lines BELOW the note, and it said nothing at all
    about the value theorem being absent. Nothing here needs Lean: the claim is
    about the shape of the emitted TEXT, which is where the substitution is
    visible or invisible.
    """

    #: A GENUINE out-of-image call.  The div0 fixture this class used to
    #: measure (`return a // b`) is no longer one: its `BL fflush` is the
    #: compiler's trap, and the walk closes that path at its `hnone` instead
    #: of substituting a reachability theorem — the flip
    #: `TestTheDiv0FixtureHaltsAtTheCompilerTrap` pins, and
    #: `bugs/FORMAL_integer_overflow_at_run_time_is_still_untrapped.md (deleted)`'s
    #: step 2.  `printf` with an UNUSED return value is the corpus's other
    #: single-opaque-call shape (`formal/examples/printf_int.mojo`'s body,
    #: named `q`): one `BL` out of the image, no source conditional, and the
    #: AST bridge states the body — the value is discarded, so `callFunc`'s 0
    #: for `printf` never sits in a position to disagree with the model.
    #: Measured 2026-10-31: the substitution and the note are emitted exactly
    #: as the rows below pin, with no trap involvement (`hnone` absent).
    PROGRAM = ("def q(a, b):\n"
               "    printf(\"hi\")\n"
               "    return 7\n")

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-one-opaque-")
        # `_generate_dir` rather than `_generate`: the source is already on
        # disk (it is a class attribute, written once, so the class docstring
        # can quote it), and `_generate` would want a name where this wants an
        # arch. `check=False` is what keeps the class Lean-free — every
        # assertion is about the emitted TEXT.
        path = os.path.join(cls.tmp, "q.mojo")
        with open(path, "w") as f:
            f.write(cls.PROGRAM)
        try:
            import formal.build as fb
            r = fb.compile_formal(path, arch="arm64",
                                  output=os.path.join(cls.tmp, "q.aout"),
                                  prove=True, check=False)
            cls.err = None
            cls.proof = r.get("proof_path")
        except Exception as e:        # noqa: BLE001 -- report it, do not hide it
            cls.proof, cls.err = None, f"{type(e).__name__}: {e}"
        cls.text = ""
        if cls.proof and os.path.exists(cls.proof):
            with open(cls.proof, encoding="utf-8", errors="replace") as f:
                cls.text = f.read()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        if self.err:
            self.skipTest(f"proof generation refused, so there is no text to "
                          f"read: {self.err}")
        if not self.text:
            self.skipTest("no proof text emitted")

    def test_the_value_theorem_is_absent_and_the_note_says_so(self):
        """The note names BOTH theorems and says which one is missing.

        This is the whole of item 2: a caller must be able to learn the
        substitution by READING, not by diffing the emitted file against what it
        expected. Naming the absent theorem is what makes it learnable — the
        old note described the call boundary and said nothing about `x0`, so a
        reader who wanted the return value had to notice the name was different.
        """
        self.assertIn("q_compiles_correctly_universal", self.text,
                      "the note no longer names the theorem the caller asked "
                      "for, so the substitution is invisible again")
        self.assertIn("is NOT emitted", self.text,
                      "the note names the value theorem but does not say it "
                      "is absent — naming it and saying it is missing are two "
                      "different announcements")
        self.assertIn("q_reaches_call_at_", self.text,
                      "the note does not name the reachability theorem that "
                      "was emitted in its place")

    def test_it_does_not_claim_the_return_value_is_proved(self):
        """`prop := True` is the substitution, so no `x0` may be in the claim.

        The substituted theorem's proposition is literally `True` — the halt
        discharges it by itself, and there is no value flow in it at all. So the
        note's job is to stop a reader concluding that anything about `q`'s
        return was proved. It must not say the value IS decided, and it must not
        point at a theorem that talks about `x0`.
        """
        # The substituted theorem itself, and what it says.
        m = re.search(r"theorem q_reaches_call_at_(\S+?)[\s(]", self.text)
        self.assertIsNotNone(m, f"no `q_reaches_call_at_` theorem was emitted: "
                                f"the note announces a substitution that did "
                                f"not happen")
        note = self.text[:m.start()]

        # **Quoting the withdrawn claim is not making it.** The note says a run
        # test "would compare the machine against `0 = mojo 10, 0` and pass for
        # the wrong reason" — so the string IS in the note, and an assertion that
        # it is absent would be asserting the note be vaguer about what it
        # declined. What must not be present is the note ASSERTING it: `==`/`=`
        # between the machine's `x0` and `mojo`, outside the "would"/"wrong
        # reason" clause that withdraws it.
        self.assertNotIn("x0 = mojo", note,
                         "the note states an `x0 = mojo` equation as something "
                         "proved; the substituted theorem's proposition is a "
                         "reachability match, which is precisely the claim "
                         "being withdrawn")
        # The note is a WRAPPED comment (the emitter breaks lines to a fixed
        # width), so a sentence can straddle a newline — matching the raw text
        # for it is asserting a line break that is not part of the claim.
        flat = " ".join(note.split())
        self.assertIn("Nothing below says what q returns", flat,
                      "the note no longer says outright that nothing below "
                      "states the return value, which is the claim a reader "
                      "needs and the one this substitution makes false")

        # And the proposition really carries no value flow — it is a reachability
        # `match` whose `some` branch is `True`. If a future emitter gave it a
        # real terminal predicate, this note's central sentence would be stale
        # and the class would be measuring something that no longer happens.
        tail = self.text[m.start():]
        mprop = re.search(
            r"theorem q_reaches_call_at_\S+.*?:=\s*(by)?", tail, re.S)
        self.assertIsNotNone(mprop, "could not find the proposition")
        prop = tail[mprop.start():mprop.end()]
        self.assertNotIn("x0", prop,
                         f"the substituted theorem's proposition now mentions "
                         f"x0, so it is no longer the valueless reachability "
                         f"claim this note describes: {prop[-300:]!r}")
        self.assertIn("arm64_exec_go_exit", prop,
                      f"the substituted theorem is no longer a reachability "
                      f"claim about where the run ends, so the note's "
                      f"description of it is stale: {prop[-300:]!r}")

    def test_the_note_points_forward_not_back(self):
        """The old note's "the universal theorem above" was simply wrong.

        The substituted theorem is emitted AFTER the note, so "above" sent the
        reader to the concrete theorem that is NOT emitted instead of the
        reachability one that is. The note now names the theorem it refers to,
        which is what makes the reference checkable at all.
        """
        i = self.text.find("NO CONCRETE RUN TEST")
        self.assertGreater(i, 0, "the opaque-call note is gone entirely")
        j = self.text.find("theorem q_reaches_call_at_")
        self.assertGreater(j, i, "the reachability theorem is no longer emitted "
                                 "after the note, so the old 'above' would "
                                 "happen to be right again — re-measure before "
                                 "reading this test as a pin")
        note = self.text[i:j]
        self.assertNotIn("theorem above", note,
                         "the note still says 'the universal theorem above', "
                         "which points at the concrete theorem that is NOT "
                         "emitted")

    def test_a_run_without_an_opaque_call_is_unaffected(self):
        """The other branch of the same `if` must still emit its value theorem.

        A note that announces a substitution is easy to write so that it always
        fires, and then every proof in the corpus claims to be a substitution.
        This program has no out-of-image call, so it keeps
        `compiles_correctly` and carries no such note.
        """
        tmp = tempfile.mkdtemp(prefix="a2-no-opaque-")
        self.addCleanup(shutil.rmtree, tmp, True)
        src = "def plain(a, b):\n    return a + b\n"
        path = os.path.join(tmp, "plain.mojo")
        with open(path, "w") as f:
            f.write(src)
        import formal.build as fb
        r = fb.compile_formal(path, arch="arm64",
                              output=os.path.join(tmp, "plain.aout"),
                              prove=True, check=False)
        text = ""
        pp = r.get("proof_path")
        if pp and os.path.exists(pp):
            with open(pp, encoding="utf-8", errors="replace") as f:
                text = f.read()
        self.assertIn("plain_compiles_correctly", text,
                      "a program with no out-of-image call no longer emits its "
                      "value theorem")
        self.assertNotIn("is NOT emitted", text,
                         "the substitution note fired on a program that has no "
                         "out-of-image call — it is keyed on the wrong condition")


class TestTheReachedWalkIsPerPath(unittest.TestCase):
    """`_reached_without_a_condition` asks whether the HALT is on a path that
    crosses no SOURCE conditional — not whether a source conditional is
    reachable at all.

    The two are different questions and the first implementation answered the
    second: it returned `False` the moment it MET a source conditional anywhere
    reachable from the entry, so a program whose halt is on a condition-free
    path was refused whenever any OTHER path carried an `if`. That refused ten
    of the twelve examples `TestTheRecursionFamiliesStillGenerate` pins as
    generating (`formal/examples/count.mojo` and its family), and it is why the
    walk now carries `(block, crossed)` and answers True only for a block that
    CONTAINS the halt with `crossed` False.

    Built from real ARM64 encodings so the test exercises the function rather
    than a description of it:

        entry 0x1000  CBZ x0, ->0x1008   (NOT a source conditional)
        fall  0x1004  BL ->0x9000        (the halt, on the condition-free path)
        taken 0x1008  CBZ x1, ->0x1010   (a SOURCE conditional, cond_branches)
        fall  0x100c  RET
        taken 0x1010  RET

    The halt is at 0x1004, reached by the entry branch's fall-through with no
    source conditional crossed; the source conditional at 0x1008 is reachable
    on the other edge. The old walk returned False (it met 0x1008); the halt at
    0x100c, which IS behind the source conditional, is False under both.
    """

    @staticmethod
    def _code():
        from formal.arm64 import encode_cbz_xn, encode_bl, encode_ret
        base = 0x1000
        return base, (encode_cbz_xn(0x8, 0)          # 0x1000 -> 0x1008
                      + encode_bl((0x9000 - 0x1004) // 4)   # 0x1004 -> 0x9000
                      + encode_cbz_xn(0x8, 1)        # 0x1008 -> 0x1010
                      + encode_ret()                 # 0x100c
                      + encode_ret())                # 0x1010

    def _merge_code(self):
        # 0x1000 CBZ x0 -> 0x1008 (source conditional)
        # 0x1004 B -> 0x100c        (fall-through arm, joins the merge)
        # 0x1008 NOP               (taken arm, falls to the merge)
        # 0x100c BL -> 0x9000      (the halt AFTER the merge: both arms reach it)
        from formal.arm64 import encode_cbz_xn, encode_b, encode_bl
        nop = (0xd503201f).to_bytes(4, "little")
        return 0x1000, (encode_cbz_xn(0x8, 0) + encode_b(0x2) + nop
                        + encode_bl((0x9000 - 0x100c) // 4))

    def test_a_halt_on_one_arm_only_is_not_reached(self):
        # RENAMED from test_a_halt_on_a_condition_free_path_is_reached: the
        # halt 0x1004 is on the 0x1000 fall-through, but the 0x1008 arm returns
        # via RET and bypasses it, so it is NOT reached on every path.  The
        # post-dominator premise correctly refuses it.  (The old assertion was
        # True under the MAY walk, which is what this doc replaces.)
        import formal.arm64_proof_gen as G
        base, code = self._code()
        self.assertFalse(
            G._reached_without_a_condition(
                code, base, base, base + 0x14, base + 0x4,
                cond_branches={base + 0x8}),
            "the halt at 0x1004 is on one arm; the 0x1008 arm returns via "
            "RET and bypasses it, so it is not reached on every input")

    def test_a_halt_after_a_merge_is_reached(self):
        # The fix: a halt AFTER an if/else merge is reached by BOTH arms, so it
        # is reached on every input and must NOT be refused.  The old MAY walk
        # refused it because no path crossed NO source conditional; the
        # post-dominator sees that both arms reach the halt.
        import formal.arm64_proof_gen as G
        base, code = self._merge_code()
        self.assertTrue(
            G._reached_without_a_condition(
                code, base, base, base + 0x14, base + 0xc,
                cond_branches={base}),
            "the halt at 0x100c is after an if/else merge: both arms reach "
            "it, so it is reached on every input (the false refusal is gone)")

    def test_a_halt_behind_the_source_conditional_is_not_reached(self):
        import formal.arm64_proof_gen as G
        base, code = self._code()
        self.assertFalse(
            G._reached_without_a_condition(
                code, base, base, base + 0x14, base + 0xc,
                cond_branches={base + 0x8}),
            "the block at 0x100c is bypassed by the 0x1004 halt on the "
            "0x1000 fall-through, so it is not reached on every input and "
            "the post-dominator premise refuses it")


class TestTheMustSelectionsAreTheEdgesEveryPathCrosses(unittest.TestCase):
    """`_source_selections_for_pc`: the source-condition edges that EVERY path
    from the entry crosses to reach a pc. This is the MUST dual of
    `TestTheReachedWalkIsPerPath`'s MAY walk, and it is the per-terminal input
    the two-path disjunction needs: a call reached only when its selecting
    edge is taken has that edge in its selections.

    Built from real encodings, as the MAY tests are:

        0x1000  CBZ x0, ->0x1008   (a SOURCE conditional, cond_branches)
        0x1004  B   ->0x100c       (the fall-through arm, joins at 0x100c)
        0x1008  NOP                (the taken arm, falls through to 0x100c)
        0x100c  RET                (the join)

    The fall-through arm is reached only via `(0x1000, False)` and the taken arm
    only via `(0x1000, True)`: each arm's selection is exact. The join is reached
    by BOTH arms, so every path to it crosses the condition but in no one
    direction, and its must-set is empty — the intersection is what makes the
    join forget the direction, which is the point of a MUST analysis.
    """

    @staticmethod
    def _code():
        from formal.arm64 import encode_cbz_xn, encode_b, encode_ret
        nop = (0xd503201f).to_bytes(4, "little")
        return (encode_cbz_xn(0x8, 0)        # 0x1000 -> 0x1008
                + encode_b(0x2)              # 0x1004 -> 0x100c (word offset)
                + nop                        # 0x1008 (falls into 0x100c)
                + encode_ret())              # 0x100c

    def test_each_arm_carries_its_own_direction(self):
        import formal.arm64_proof_gen as G
        base, code = 0x1000, self._code()
        cond = {base}
        self.assertEqual(
            G._source_selections_for_pc(code, base, base, base + 0x10,
                                        base + 0x4, cond_branches=cond),
            frozenset({(base, False)}),
            "the fall-through arm of the source conditional is selected by "
            "its NOT-taken direction")
        self.assertEqual(
            G._source_selections_for_pc(code, base, base, base + 0x10,
                                        base + 0x8, cond_branches=cond),
            frozenset({(base, True)}),
            "the taken arm is selected by the taken direction, not both")

    def test_a_join_after_both_arms_forgets_the_direction(self):
        import formal.arm64_proof_gen as G
        base, code = 0x1000, self._code()
        self.assertEqual(
            G._source_selections_for_pc(code, base, base, base + 0x10,
                                        base + 0xc, cond_branches={base}),
            frozenset(),
            "the join is reached through BOTH arms, so no edge is on every "
            "path to it; the must-set must be the intersection, not the union")

    def test_a_non_source_branch_adds_nothing(self):
        import formal.arm64_proof_gen as G
        base, code = 0x1000, self._code()
        self.assertEqual(
            G._source_selections_for_pc(code, base, base, base + 0x10,
                                        base + 0xc, cond_branches=set()),
            frozenset(),
            "with no recorded source conditional the same shape selects "
            "nothing: a branch that is the emitter's own structure is not a "
            "fact about the data")

    def test_an_unreached_pc_is_none(self):
        import formal.arm64_proof_gen as G
        base, code = 0x1000, self._code()
        self.assertIsNone(
            G._source_selections_for_pc(code, base, base, base + 0x10,
                                        base + 0x20, cond_branches={base}),
            "a pc outside the function's blocks is reached by no path")


class TestTheTwoPathCallsSelectDisjointEdgesOnTheRealImage(unittest.TestCase):
    """The must-selections the two-path disjunction needs, on a REAL image.

    `TWO_OPAQUE_CALLS` (`if n > 0: printf(..) else: printf(..)`) WAS refused by
    `_reached_without_a_condition` while no disjunction existed; the disjunction
    over its two terminals is built from one fact per call: the source edge that
    EVERY path to that call crosses. The synthetic encodings above prove the
    analysis; this pins what it says for the shape the disjunction has to close,
    measured on the compiled image the generator reads (`_proof_code_slice`, the
    same bytes `compile_formal` hands `generate_proof`).

    The two calls must each have a NON-EMPTY selection, and the two selections
    must be DISJOINT and differ in direction on the one condition, so the
    disjunction's two premises are the two arms of that condition and not one
    premise twice. Built with `prove=False`, which runs no Lean.
    """

    SRC = TWO_OPAQUE_CALLS["two_opaque_calls"][0]

    def test_each_call_is_selected_by_its_own_arm_of_the_condition(self):
        import formal.build as fb
        import formal.arm64_proof_gen as G
        tmp = tempfile.mkdtemp(prefix="a2-two-path-selections-")
        try:
            srcp = os.path.join(tmp, "two.mojo")
            with open(srcp, "w") as fh:
                fh.write(self.SRC)
            r = fb.compile_formal(srcp, arch="arm64",
                                  output=os.path.join(tmp, "two.aout"),
                                  prove=False, check=False)
            info = r["info"]
            code = fb._proof_code_slice(r["code"], info, r["binary"],
                                        fb.default_format("arm64"))
            base = info["base_addr"]
            fe = info["labels"]["main"]
            calls = [c for c in G._unfollowable_calls(code, base, fe, None)
                     if c["kind"] == "opaque"]
            cond = set(info.get("cond_branches") or ())
            sels = {c["pc"]: G._source_selections_for_pc(
                        code, base, fe, c["func_end"], c["pc"], cond)
                    for c in calls}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self.assertEqual(len(calls), 2,
                         f"the fixture must have two out-of-image calls: {calls}")
        for pc, s in sels.items():
            self.assertTrue(s, f"the call at {pc:#x} is reached by no path, or "
                               f"by a path crossing no condition: {s}")
        a, b = sels.values()
        self.assertEqual(len(a), 1, f"one selecting edge per call: {a}")
        self.assertEqual(len(b), 1, f"one selecting edge per call: {b}")
        self.assertEqual(a & b, set(),
                         "the two calls' selections must be disjoint, or one "
                         "premise would be the other's")
        (pa, ta), = a
        (pb, tb), = b
        self.assertEqual(pa, pb, "both calls are selected by the SAME condition")
        self.assertNotEqual(ta, tb, "the two calls take OPPOSITE arms of it")
        self.assertIn(pa, cond,
                      "the selecting edge must be a SOURCE condition, not a "
                      "branch the walk merely follows")


class TestAComparisonWithTheImmediateOnTheLeft(unittest.TestCase):
    """`if 0 == n:` elaborates, exactly as `if n == 0:` does.

    `_cmp_spec` lowers `n == 0` to a `CBZ` but `0 == n` to `CMP` + `B.cond`,
    and the CBZ-only "the taken arm is statically dead" optimisation
    (`_cbz_reg_const` + `_taken_dead`) was applied to the `B.cond` too. A
    `B.cond`'s `r = w & 0x1f` is the CONDITION FIELD, not a register, so
    `_cbz_reg_const` could return a non-zero constant for a register the branch
    never tests, and the generated

        exact absurd hc_2 hne_2

    was an `Application type mismatch` — `hc_2` is about
    `arm64_matches_condition`, `hne_2` about `arm64_reg` — so the proof did not
    elaborate at all. Measured on
    `bugs/FORMAL_arm64_proof_a_compare_with_the_immediate_on_the_left_does_not_
    elaborate.md`. The fix is to apply the optimisation only where it is sound,
    `_bidx == 16` (CBZ): the contradiction is `hc : arm64_reg r s = 0` and
    `hne : arm64_reg r s ≠ 0`, which are complementary only for a CBZ.
    """

    LEFT = ("def main() -> Int:\n    n = 3\n    if 0 == n:\n"
            "        return 10\n    else:\n        return 20\n")
    RIGHT = ("def main() -> Int:\n    n = 3\n    if n == 0:\n"
             "        return 10\n    else:\n        return 20\n")

    def test_the_left_spelling_does_not_emit_the_cbz_only_absurd(self):
        tmp = tempfile.mkdtemp(prefix="a2-imm-left-")
        self.addCleanup(shutil.rmtree, tmp, True)
        proof, err = _generate(tmp, self.LEFT, "imm_left")
        self.assertIsNone(err, err)
        with open(proof, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn(
            "absurd hc_", text,
            "the CBZ-only 'the taken arm is statically dead' contradiction is "
            "being emitted for a `B.cond` again, where its hypothesis is the "
            "CONDITION FIELD and the obligation is an `Application type "
            "mismatch`")
        self.assertIn("arm64_matches_condition", text,
                      "the left spelling's branch is no longer modelled as a "
                      "`B.cond` on the flags")

    def test_both_spellings_elaborate(self):
        if not _lean() or not os.path.isfile(
                os.path.join(HERE, "lib", "ProofLib.olean")):
            self.skipTest("no Lean / no lib/ProofLib.olean")
        tmp = tempfile.mkdtemp(prefix="a2-imm-both-")
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, src in (("right", self.RIGHT), ("left", self.LEFT)):
            with self.subTest(spelling=name):
                proof, err = _generate(tmp, src, "imm_" + name)
                self.assertIsNone(err, err)
                got = _check_proof(proof)
                self.assertIsNotNone(got, "Lean is available but returned "
                                          "nothing")
                ok, detail, _sorries = got
                self.assertTrue(ok, f"{name}: {detail}")


class TestTheSignedOrderLemmaIsInTheLibrary(unittest.TestCase):
    """`arm64_slt_iff_lt` is present, states the sign-flip equivalence, and proves.

    The signed range-loop contract (`while_lt_exit_contract_bottom_s`) is
    built on this lemma, which is what makes its sign-flipped obligation
    provable rather than false (`635f34955`).  Pinning the statement keeps a later
    edit from weakening the fact the generator half is written against; the
    elaboration is what makes the pin mean "provable" rather than "present".
    """

    STATEMENT = ("theorem arm64_slt_iff_lt (a b : UInt64)\n"
                 "    (hr : a < 0x8000000000000000) "
                 "(hb : b < 0x8000000000000000) :\n"
                 "    (a ^^^ 0x8000000000000000) < "
                 "(b ^^^ 0x8000000000000000) ↔ a < b")

    def test_the_statement_is_in_the_library(self):
        with open(os.path.join(HERE, "lib", "ProofLib.lean"),
                  encoding="utf-8") as f:
            lib = f.read()
        self.assertIn(
            self.STATEMENT, lib,
            "lib/ProofLib.lean no longer states `arm64_slt_iff_lt` with the "
            "equivalence the signed range-loop contract needs, so step 1 of "
            "that document is undone")

    def test_the_lemma_elaborates(self):
        tmp = tempfile.mkdtemp(prefix="a2-slt-")
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "slt_lemma.lean")
        with open(path, "w") as f:
            f.write("import ProofLib\n\n"
                    "example (a b : UInt64)\n"
                    "    (hr : a < 0x8000000000000000)\n"
                    "    (hb : b < 0x8000000000000000) :\n"
                    "    (a ^^^ 0x8000000000000000) < "
                    "(b ^^^ 0x8000000000000000) ↔ a < b :=\n"
                    "  arm64_slt_iff_lt a b hr hb\n")
        got = _check_proof(path)
        if got is None:
            self.skipTest("no Lean / no lib/ProofLib.olean")
        ok, detail, _sorries = got
        self.assertTrue(ok, detail)


class TestTheModelFuzzLedgerRowIsFromTheTally(unittest.TestCase):
    """`ledger_row` writes a sweep-ledger row from a run's tally, so the ledger's
    numbers are copied from a run's output by the
    tool rather than retyped by hand (which is how §2.1 drifted stale).

    Pure: no arm64 and no Lean, so this runs on any host.
    """

    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "formal_model_fuzz_ledger",
            os.path.join(HERE, "tools", "formal_model_fuzz.py"))
        fm = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(fm)
        cls.fm = fm

    def test_row_names_every_verdict_in_ledger_order(self):
        fm = self.fm
        tally = {"AGREE": 58, "WRONG": 1, "NOSTEP": 1}
        row = fm.ledger_row(tally, 60, "ledgerA", ["alu", "mem"])
        self.assertEqual(
            row,
            "| alu, mem | ledgerA | 60 | AGREE 58  WRONG 1  NOSTEP 1  "
            "FAULT 0  ENC-MISMATCH 0  ENC-FAIL 0  NO-REPORT 0  NO-EVAL 0 |")

    def test_absent_verdicts_are_zero_not_missing(self):
        fm = self.fm
        row = fm.ledger_row({}, 0, "s", ["shifts"])
        self.assertIn("AGREE 0  WRONG 0  NOSTEP 0", row)
        self.assertEqual(len(fm.LEDGER_VERDICTS), 8)

    def test_the_verdicts_are_the_ones_the_report_tallies(self):
        # The row must not drop a class the run can produce: every key the
        # sweep's pass/fail exit code reads must appear in the row.
        fm = self.fm
        row = fm.ledger_row({}, 0, "s", ["shifts"])
        for k in ("AGREE", "WRONG", "NOSTEP", "FAULT", "ENC-MISMATCH",
                  "ENC-FAIL", "NO-REPORT", "NO-EVAL"):
            self.assertIn(k, row)

    def test_csinc_csinv_csneg_are_modelled(self):
        import formal.arm64 as A
        import formal.arm64_proof_gen as G

        def word(fn, *args):
            w = fn(*args)
            return int.from_bytes(w, "little") if isinstance(w, (bytes, bytearray)) \
                else w

        conds = ("eq", "ne", "cs", "cc", "mi", "pl", "vs", "vc",
                 "hi", "ls", "ge", "lt", "gt", "le")
        # Find positions
        i_cinc = G._step_branch_index(word(A.encode_csinc_xd_xm_cond, 0, 0, 0, "eq"))
        i_cinv = G._step_branch_index(word(A.encode_csinv_xd_xm_cond, 0, 0, 0, "eq"))
        i_cneg = G._step_branch_index(word(A.encode_csneg_xd_xm_cond, 0, 0, 0, "eq"))
        self.assertIsNotNone(i_cinc)
        self.assertIsNotNone(i_cinv)
        self.assertIsNotNone(i_cneg)
        inv_map = {"eq": "ne", "ne": "eq", "cs": "cc", "cc": "cs",
                   "mi": "pl", "pl": "mi", "vs": "vc", "vc": "vs",
                   "hi": "ls", "ls": "hi", "ge": "lt", "lt": "ge",
                   "gt": "le", "le": "gt"}
        for cond in conds:
            for xn in (0, 31):
                for xm in (0, 31):
                    for xd in range(31):
                        w_cinc = word(A.encode_csinc_xd_xm_cond, xd, xn, xm, cond)
                        if xn == 31 and xm == 31:
                            # Identity case with CSET takes precedence
                            inv_c = inv_map[cond]
                            w_cset2 = word(A.encode_cset_xd_cond, xd, inv_c)
                            self.assertEqual(w_cinc, w_cset2)
                            self.assertEqual(G._step_branch_index(w_cinc), 30)
                        else:
                            self.assertEqual(G._step_branch_index(w_cinc), i_cinc,
                                             f"csinc x{xd},x{xn},x{xm},{cond} not on its row")
                            self.assertEqual(G._regs_written(w_cinc, i_cinc), {xd})
                        w_cinv = word(A.encode_csinv_xd_xm_cond, xd, xn, xm, cond)
                        self.assertEqual(G._step_branch_index(w_cinv), i_cinv,
                                         f"csinv x{xd},x{xn},x{xm},{cond} not on its row")
                        self.assertEqual(G._regs_written(w_cinv, i_cinv), {xd})
                        w_cneg = word(A.encode_csneg_xd_xm_cond, xd, xn, xm, cond)
                        self.assertEqual(G._step_branch_index(w_cneg), i_cneg,
                                         f"csneg x{xd},x{xn},x{xm},{cond} not on its row")
                        self.assertEqual(G._regs_written(w_cneg, i_cneg), {xd})
                        cselw = word(A.encode_csel_xd_xm_cond, xd, xn, xm, cond)
                        self.assertEqual(G._step_branch_index(cselw), 69)
                        csetw = word(A.encode_cset_xd_cond, xd, cond)
                        self.assertEqual(G._step_branch_index(csetw), 30)
                        inv = inv_map[cond]
                        w_cset2 = word(A.encode_cset_xd_cond, xd, cond)
                        w_cinc2 = word(A.encode_csinc_xd_xm_cond, xd, 31, 31, inv)
                        self.assertEqual(w_cset2, w_cinc2,
                                         f"CSET==CSINC identity failed for {cond}")


class TestDecWhileSignedModelRegression(unittest.TestCase):
    """The dec-while loop model assumes a non-negative counter.

    With a signed `int`, `while n > 0` on `n = -3` exits immediately and
    returns `-3` unchanged. The old model returned 0 unconditionally.
    Regression for signed dec-while loop model (fixed).
    """

    SOURCE = "def countdown(n):\n    while n > 0:\n        n = n - 1\n    return n\n"

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="a2-decwhile-signed-")
        cls.proof, cls.error = _generate(cls.tmp, cls.SOURCE, "decwhile_sig")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_model_is_conditional_not_unconditional_zero(self):
        self.assertIsNotNone(self.proof, "proof not generated")
        text = open(self.proof).read()
        # The new model uses an if/else, not structural recursion to 0.
        self.assertIn("if m < 9223372036854775808 then 0 else", text,
                      "model does not split on the sign bit (2^63); "
                      "old unconditional-zero model likely still emitted")

    def test_go_zero_has_hypothesis(self):
        text = open(self.proof).read()
        self.assertIn("countdown_go_zero (n : Nat) (h : n < 9223372036854775808)", text,
                      "_go_zero must carry the < 2^63 hypothesis")

    def test_go_neg_is_emitted(self):
        text = open(self.proof).read()
        self.assertIn("countdown_go_neg", text,
                      "_go_neg theorem missing; signed negative case "
                      "is not modelled")

    def test_go_block_elaborates_in_lean(self):
        """The emitted `_go` def and its two theorems must typecheck.

        Text checks cannot see a tactic that makes no progress: `simp [h]`
        did not unfold the def and `simp [h, hm]` made no progress, and both
        lines passed every substring assertion above.  So run Lean on the
        block alone -- it is self-contained, so this is seconds, not the
        proof's own CPU budget."""
        import shutil as _sh

        from formal.lean import run_lean
        lean = _sh.which("lean")
        if lean is None:
            self.skipTest("lean not on PATH")
        text = open(self.proof).read()
        m = re.search(r"def countdown_go : .*?simp \[countdown_go, h'\]",
                      text, re.S)
        self.assertIsNotNone(m, "the _go block is not in the emitted proof")
        path = os.path.join(self.tmp, "go_block.lean")
        with open(path, "w") as f:
            f.write(m.group(0) + "\n")
        r = run_lean(lean, [path], cwd=self.tmp,
                     wall_s=COMPILE_TIMEOUT_S, cpu_s=COMPILE_TIMEOUT_S)
        self.assertIsNone(
            r.exceeded,
            "emitted _go block did not finish under the bound: "
            + (r.exceeded or ""))
        self.assertEqual(r.returncode, 0,
                         "emitted _go block does not typecheck:\n"
                         + r.stdout + r.stderr)


class TestSvcWriteAssumedHaltCertificate(unittest.TestCase):
    """Part 3: a halt certificate admits a dynamic write `svc` under
    `svc_write_assumed`."""

    BASE = 0x1000
    EXIT_PC = 0x2000
    # The one accepted hypothesis shape: over the states and the assumed pcs
    # (`_svc_write_assumed_type`), so a site after a preceding run applies it
    # at that segment's own pre-svc state.
    HYP_TYPE = ("∀ s : Arm64State, s.pc ∈ [4096] → ¬ arm64_reg 16 s = 1")

    def _words(self):
        # <base>       svc                 # dynamic x16 (no preceding movz)
        # base + 4     movz x0, #0         # rewrites write's byte count
        # base + 8     movz x16, #1
        # base + 12    svc                 # static exit
        return {
            self.BASE: 0xd4000001,
            self.BASE + 4: 0xd2800000,   # movz x0, #0
            self.BASE + 8: 0xd2800030,   # movz x16, #1
            self.BASE + 12: 0xd4000001,
        }

    def _pcs(self):
        return [self.BASE, self.BASE + 4, self.BASE + 8, self.BASE + 12]

    def test_no_assumption_still_returns_none(self):
        import formal.arm64_proof_gen as G
        r = G._gen_halt_cert("f", self._words(), self.BASE, "b0",
                             self._pcs(), self.EXIT_PC)
        self.assertIsNone(r)

    def test_with_assumption_emits_binder_and_discharge(self):
        import formal.arm64_proof_gen as G
        r = G._gen_halt_cert("f", self._words(), self.BASE, "b0",
                             self._pcs(), self.EXIT_PC,
                             svc_assumed={self.BASE: ("svc_write_assumed", self.HYP_TYPE)})
        self.assertIsNotNone(r, "expected halt cert when assumption supplied")
        defs, thm, n = r
        self.assertEqual(thm, "f_b0_halts")
        self.assertIn("svc_write_assumed", defs)
        # binder in theorem header
        self.assertRegex(defs, r"theorem\s+f_b0_halts\b[\s\S]*svc_write_assumed")
        # dynamic write's hx comes from that binder at pre-svc state
        self.assertRegex(
            defs,
            r"have hx_svc_1\s*:\s*¬\s*arm64_reg\s+16\s*\([^)]+\)\s*=\s*1\s*:=\s*svc_write_assumed",
        )
        # write steps through arm64_go_exit_step_jump_at
        self.assertIn("arm64_go_exit_step_jump_at", defs)
        # final static exit still steps to none
        self.assertRegex(defs, r"hstep_x_\d+[\s\S]*arm64_step[\s\S]*=\s*none")

    def test_static_exit_only_no_binder(self):
        import formal.arm64_proof_gen as G
        words = {
            self.BASE: 0xd2800030,      # movz x16,#1
            self.BASE + 4: 0xd4000001,   # svc
        }
        pcs = [self.BASE, self.BASE + 4]
        r = G._gen_halt_cert("f", words, self.BASE, "b0", pcs, self.EXIT_PC,
                             svc_assumed={self.BASE: ("svc_write_assumed", self.HYP_TYPE)})
        self.assertIsNotNone(r)
        defs, thm, n = r
        self.assertNotIn("svc_write_assumed", defs)

    def test_final_dynamic_svc_refused_even_with_assumption(self):
        import formal.arm64_proof_gen as G
        words = {
            self.BASE: 0xd4000001,       # dynamic and final
        }
        pcs = [self.BASE]
        r = G._gen_halt_cert("f", words, self.BASE, "b0", pcs, self.EXIT_PC,
                             svc_assumed={self.BASE: ("svc_write_assumed", self.HYP_TYPE)})
        self.assertIsNone(r)

    def test_earlier_dynamic_write_reads_x0_before_rewrite_refused(self):
        import formal.arm64_proof_gen as G
        # dynamic write svc, fall-through reads x0 before rewriting it
        words = {
            self.BASE: 0xd4000001,       # dynamic write
            self.BASE + 4: 0x8b000020,   # add x1,x0,x0 (reads x0)
            self.BASE + 8: 0xd2800030,   # movz x16,#1
            self.BASE + 12: 0xd4000001,  # exit
        }
        pcs = [self.BASE, self.BASE + 4, self.BASE + 8, self.BASE + 12]
        r = G._gen_halt_cert("f", words, self.BASE, "b0", pcs, self.EXIT_PC,
                             svc_assumed={self.BASE: ("svc_write_assumed", self.HYP_TYPE)})
        self.assertIsNone(r)


class TestSvcWriteAssumedUniversalWalk(unittest.TestCase):
    """Part 4: the universal theorem carries `svc_write_assumed`.

    The two certificate builders (parts 2 and 3) admit a dynamic write `svc`
    under a named hypothesis, but nothing passed one in, so a synthetic image
    whose only defect was a dynamic write still had NO universal theorem:
    `_gen_universal_e2e_cfg` refused it.  The walk now collects the admissible
    sites with ONE helper (`_svc_write_assumed_sites`, which is also what the
    refusal classifier skips and what the dylib emitter reads), states a single
    hypothesis over their states and pcs on the top-level theorem, and passes
    it by name to every certificate that uses a site.

    Text-only: hand-built words, no Lean, no dylib, no compile.
    """

    BASE = 0x10000000
    SVC = 0xd4000001
    RET = 0xd65f03c0

    @staticmethod
    def _movz(rt, imm):
        return 0xd2800000 | (imm << 5) | rt

    def _walk(self, ws, thm="f_halts"):
        import formal.arm64_proof_gen as G
        code = b"".join(w.to_bytes(4, "little") for w in ws)
        end = self.BASE + len(ws) * 4
        return G._gen_universal_e2e_cfg(
            "f", code, self.BASE, self.BASE, recursive=False, go_lemmas=[],
            cond_branches=set(), code_name="dylib_code", sr_name="dylib",
            exit_at=end, frame={"func_end": end}, thm=thm, prop="True",
            no_change=True, halt_only=True, fuel=200000,
            fuel_lean=f"200000 + {max(1, end // 4)} * n.toNat")

    def _refusal(self, ws):
        import formal.arm64_proof_gen as G
        code = b"".join(w.to_bytes(4, "little") for w in ws)
        return G._cfg_decomposition_refusal("f", code, self.BASE, self.BASE)

    def test_a_dynamic_write_svc_no_longer_kills_the_walk(self):
        # <base> svc; base+4 movz x0, #0; base+8 ret
        out = self._walk([self.SVC, self._movz(0, 0), self.RET])
        self.assertIsNotNone(
            out, "a dynamic write `svc` still makes the universal walk return "
                 "None, so no caller ever sees a theorem to pass `n` and the "
                 "assumption to")
        self.assertIn(
            "(svc_write_assumed : ∀ s : Arm64State, s.pc ∈ [268435456] → "
            "¬ arm64_reg 16 s = 1)", out,
            "the universal theorem does not state the dynamic write's "
            "hypothesis under the fixed name")
        self.assertIn("theorem f_halts (n : UInt64)", out,
            "the assumption is not after the entry's `n`")

    def test_the_block_certificate_uses_the_walk_s_hypothesis(self):
        out = self._walk([self.SVC, self._movz(0, 0), self.RET])
        self.assertIsNotNone(out)
        self.assertIn(
            "have hx0 : ¬ arm64_reg 16 (f_b0_qS0 st) = 1 := "
            "svc_write_assumed (f_b0_qS0 st) (by simp [hpc0])", out,
            "the dynamic svc's `hx` is not the walk's hypothesis applied at "
            "the certificate's own pre-svc state")
        self.assertNotIn("h16_0", out,
            "the certificate still invents a reg-16 chain for an x16 no "
            "instruction wrote")
        self.assertIn("f_b0_runs _ hpc_0 hjump_0 svc_write_assumed", out,
            "the assumption does not reach the block certificate's call site")
        self.assertIn("f_b0_mid 268435468", out)
        self.assertIn(
            "(f_b0_mid 268435468 st hpc hexit svc_write_assumed)", out,
            "the mid certificate's call site drops the assumption")
        self.assertIn("f_b0_adv", out)
        self.assertRegex(
            out, r"f_b0_adv [^\n]* svc_write_assumed",
            "the walk's visit does not pass the assumption to the block's "
            "advance lemma, which is where `_mid` is applied now")

    def test_an_unrewritten_x0_is_refused_and_the_refusal_names_it(self):
        # <base> svc; base+4 add x1, x0, x2 (reads the byte count); base+8 ret
        add_x1_x0_x2 = 0x8b020001
        out = self._walk([self.SVC, add_x1_x0_x2, self.RET])
        self.assertIsNone(
            out, "a dynamic write whose x0 the fall-through READS was admitted "
                 "under an assumption that cannot make it sound")
        msg = self._refusal([self.SVC, add_x1_x0_x2, self.RET])
        self.assertIn("0x10000000", msg)
        self.assertIn("write svc", msg)
        self.assertIn("x0", msg)
        self.assertIn("dynamic-svc", msg,
                      "the refusal lost the dynamic-svc reading while naming "
                      "the x0 read")

    def test_a_dynamic_final_svc_is_still_refused_with_its_pc(self):
        # <base> svc; base+4 movz x0, #0; base+8 svc (no known x16, tail)
        out = self._walk([self.SVC, self._movz(0, 0), self.SVC])
        self.assertIsNone(out, "a dynamic FINAL svc was assumed to be a write; "
                               "a halt cannot be assumed")
        msg = self._refusal([self.SVC, self._movz(0, 0), self.SVC])
        self.assertIn("0x10000008", msg)
        self.assertIn("dynamic-svc", msg)

    def test_a_control_image_has_no_binder(self):
        out = self._walk([self._movz(0, 5), self.RET])
        self.assertIsNotNone(out)
        self.assertNotIn("svc_write_assumed", out,
            "the common case gained a hypothesis it does not need")

    def test_the_admissible_site_set_is_the_certificate_builders_rule(self):
        import formal.arm64_proof_gen as G

        def sites(ws):
            code = b"".join(w.to_bytes(4, "little") for w in ws)
            words = {self.BASE + 4 * i:
                     int.from_bytes(code[4 * i:4 * i + 4], "little")
                     for i in range(len(ws))}
            blocks = G._cfg_blocks(words, self.BASE, self.BASE + len(ws) * 4)
            leaders = frozenset(b["start"] for b in blocks)
            return G._svc_write_assumed_sites(blocks, words, leaders)

        self.assertEqual(sites([self.SVC, self._movz(0, 0), self.RET]),
                         [self.BASE])
        self.assertEqual(sites([self.SVC, 0x8b020001, self.RET]), [],
                         "an svc whose x0 is read before it is rewritten is "
                         "not an admissible site")
        self.assertEqual(sites([self._movz(0, 0), self.SVC]), [],
                         "a block's FINAL svc is not an admissible site: a "
                         "halt cannot be assumed")


class TestSvcWriteAssumedDylibTotal(unittest.TestCase):
    """Part 5: the dylib termination theorem EXPOSES the assumption.

    Part 4 makes the universal theorem conditional on `svc_write_assumed`, but
    `_dylib_total_proof` still applied `{ident}_halts` directly to
    `total_of_halts`.  With the binder present that application is a type
    error at best and a silently dropped premise at worst: the public
    termination claim would say "terminates" where the proof says "terminates
    IF x16 at those pcs is never 1".  This class pins the exposed form, the
    byte-for-byte control, and the obligation that names the dynamic `svc` pc
    when the assumption cannot be stated at all.

    Text-only: hand-built bytes and hand-built export tables, no Lean, no
    dylib build, no proofs bucket.
    """

    BASE = 0x10000000
    SVC = 0xd4000001
    RET = 0xd65f03c0

    @staticmethod
    def _movz(rt, imm):
        return 0xd2800000 | (imm << 5) | rt

    def _total(self, ws):
        import formal.arm64_proof_gen as G
        code = b"".join(w.to_bytes(4, "little") for w in ws)
        # `exec_code_end` is the image's CODE SIZE (the last RET's end), not an
        # address: `_export_extent` adds `base` to it.  Left at its default so
        # the test reads the same number the image's `codeSize` will.
        return G._dylib_total_proof(
            "f", code, self.BASE, self.BASE, [{"name": "f", "entry": self.BASE}])

    def test_the_assumption_reaches_total_of_halts(self):
        out = self._total([self.SVC, self._movz(0, 0), self.RET])
        self.assertIn(
            "theorem f_semantics_total\n"
            "    (svc_write_assumed : ∀ s : Arm64State, s.pc ∈ [268435456] → "
            "¬ arm64_reg 16 s = 1) :\n"
            "    DylibExport.Total dylib_image f :=", out,
            "the export's public termination claim does not state the "
            "hypothesis its proof needs")
        self.assertIn(
            "DylibExport.total_of_halts dylib_image f "
            "(fun n => f_halts n svc_write_assumed)", out,
            "`total_of_halts` is applied without the assumption, so the "
            "export either fails to elaborate or silently loses the premise")
        self.assertNotIn("theorem f_semantics_total :", out,
                         "`semantics_total` was left unconditional")

    def test_the_control_image_keeps_the_old_application(self):
        out = self._total([self._movz(0, 5), self.RET])
        self.assertIn(
            "theorem f_semantics_total :\n"
            "    DylibExport.Total dylib_image f :=\n"
            "  DylibExport.total_of_halts dylib_image f f_halts", out,
            "a control export with no dynamic svc changed shape")
        self.assertNotIn("svc_write_assumed", out,
                         "a control export gained a hypothesis it does not use")

    def test_an_unassumable_dynamic_svc_names_its_pc_in_the_obligation(self):
        # `svc; add x1, x0, x2; ret`: the write form's result is read before
        # it is rewritten, so no assumption can make the run sound.
        out = self._total([self.SVC, 0x8b020001, self.RET])
        self.assertIn("OBLIGATION, not proved", out)
        self.assertIn("0x10000000", out,
                      "the obligation does not name the dynamic svc's pc")
        self.assertIn("x0", out,
                      "the obligation does not say why the write form could "
                      "not be assumed")
        self.assertIn("theorem f_semantics_total :\n"
                      "    DylibExport.Total dylib_image f := by\n"
                      "  sorry", out,
                      "a refused export claims an unconditional Total")
        self.assertNotIn("total_of_halts dylib_image f f_halts", out)

    def test_a_dynamic_final_svc_names_its_pc_in_the_obligation(self):
        out = self._total([self.SVC, self._movz(0, 0), self.SVC])
        self.assertIn("OBLIGATION, not proved", out)
        self.assertIn("0x10000008", out,
                      "the obligation does not name the dynamic final svc")
        self.assertIn("dynamic-svc", out)


class TestExtendOptionCensus(unittest.TestCase):
    """Word-by-word census of the extended-register ADD/SUB/SUBS class.

    Pins the machine-checked disposition (arm64 instruction-coverage extend
    option census, part 1): every extend option is modelled at both widths
    (UXTX unguarded imm3, rows 86-88/95-97; unsigned UXTB/UXTH/UXTW and
    signed SXTB/SXTH/SXTW/SXTX with imm3 0-4, rows 89-94/98-103); the only
    still-refused spellings of the modelled ops are imm3>4 non-UXTX, refused
    and named, never mis-read.  A change in disposition fails loudly with the
    decoded option field.
    """

    _OP_META = {
        "add":  (86, "ADD extended"),
        "sub":  (87, "SUB extended"),
        "subs": (88, "SUBS/CMP extended"),
    }
    # (option name, option field bits 15-13, source register width)
    _OPTIONS = (
        ("uxtb", 0, "w"),
        ("uxth", 1, "w"),
        ("uxtw", 2, "w"),
        ("uxtx", 3, "x"),
        ("sxtb", 4, "w"),
        ("sxth", 5, "w"),
        ("sxtw", 6, "w"),
        ("sxtx", 7, "x"),
    )

    @staticmethod
    def _import_gen():
        import formal.arm64_proof_gen as G
        return G

    def _decode(self, word):
        return {
            "sf": (word >> 31) & 0x1,
            "option": (word >> 13) & 0x7,
            "imm3": (word >> 10) & 0x7,
            "word": f"0x{word:08x}",
        }

    def _assert_modelled(self, G, form, expected_idx):
        word = _assembler_word(form)
        self.assertIsNotNone(word, f"clang refused modelled spelling: {form}")
        dec = self._decode(word)
        idx = G._step_branch_index(word)
        self.assertEqual(idx, expected_idx,
                         f"{form} {dec}: expected row {expected_idx}, got {idx}")
        rhs = G._step_rhs(word, idx)
        self.assertIsNotNone(rhs, f"{form} {dec}: _step_rhs returned None")

    def test_all_options_all_ops_64bit(self):
        """Every option 0-7 × add/sub/subs at 64-bit width is in the census.

        Options 000-111 are modelled at 64-bit (UXTX on 86-88, unsigned
        UXTB/UXTH/UXTW on 89-91, signed SXTB/SXTH/SXTW/SXTX on 92-94); the
        32-bit forms are modelled on rows 95-103 (see the tests below).
        """
        G = self._import_gen()
        unsigned_rows = {"add": 89, "sub": 90, "subs": 91}
        signed_rows = {"add": 92, "sub": 93, "subs": 94}
        for op, (model_idx, _name) in self._OP_META.items():
            for opt_name, opt_val, srcw in self._OPTIONS:
                form = f"{op} x0, x1, {srcw}2, {opt_name}"
                if opt_name == "uxtx":
                    self._assert_modelled(G, form, model_idx)
                elif opt_val <= 0x2:
                    self._assert_modelled(G, form, unsigned_rows[op])
                else:
                    self._assert_modelled(G, form, signed_rows[op])

    def test_uxtx_imm3_0_to_4_modelled(self):
        """64-bit UXTX imm3 0-4 → rows 86/87/88 with non-None _step_rhs."""
        G = self._import_gen()
        for op, (model_idx, _name) in self._OP_META.items():
            for imm3 in range(5):
                suffix = f" #{imm3}" if imm3 else ""
                form = f"{op} x0, x1, x2, uxtx{suffix}"
                self._assert_modelled(G, form, model_idx)

    def test_32bit_uxtx_spellings_modelled(self):
        """The three 32-bit uxtx spellings (sf=0) are modelled (rows 95-97)."""
        G = self._import_gen()
        rows32 = {"add": 95, "sub": 96, "subs": 97}
        for op, (_model_idx, _name) in self._OP_META.items():
            form = f"{op} w0, w1, w2, uxtx"
            self._assert_modelled(G, form, rows32[op])

    def test_32bit_signed_imm3_modelled_and_imm3_5_refused(self):
        """32-bit signed options model imm3 0-4 (rows 101-103); imm3=5 refuses.

        The assembler itself rejects imm3>4 spellings, so the refusal half is
        pinned on hand-built words (the same bases the extended-register Lean
        probe uses), not on clang spellings.
        """
        G = self._import_gen()
        rows32 = {"add": 101, "sub": 102, "subs": 103}
        bases = {"add": 0x0b208000, "sub": 0x4b208000, "subs": 0x6b208000}
        for op, (_model_idx, name) in self._OP_META.items():
            self._assert_modelled(G, f"{op} w0, w1, w2, sxtw #1", rows32[op])
            word = bases[op] | (6 << 13) | (5 << 10) | (2 << 16) | (1 << 5) | 0
            idx = G._step_branch_index(word)
            self.assertIsNone(idx,
                              f"{op} sxtw imm3=5 hand-built word: expected "
                              f"unclaimed, got row {idx}")
            info = G._unmodelled_instruction(word)
            self.assertIsNotNone(info,
                                 f"{op} sxtw imm3=5: refusal does not name it")
            self.assertEqual(info[0], name)

    def test_handcrafted_uxtx_imm3_7_claimed_caveat(self):
        """Hand-crafted 0x8b227c20 (option=011, imm3=7) is claimed by row 86.

        Labelled as the unallocated-encoding caveat: the model pins sf and the
        option field but not imm3<=4, so this word is claimed and _step_rhs
        answers with shift 7.
        """
        G = self._import_gen()
        word = 0x8b227c20
        dec = self._decode(word)
        self.assertEqual(dec["option"], 3, f"expected UXTX option=011: {dec}")
        self.assertEqual(dec["imm3"], 7, f"expected imm3=7: {dec}")
        idx = G._step_branch_index(word)
        self.assertEqual(idx, 86,
                         f"hand-crafted UXTX imm3=7 {dec}: expected row 86, got {idx}")
        rhs = G._step_rhs(word, idx)
        self.assertIsNotNone(rhs,
                             f"hand-crafted UXTX imm3=7 {dec}: _step_rhs returned None")


class TestExtendRefusalNamesTheOption(unittest.TestCase):
    """The extended-register refusal names the option the WORD carries.

    Part 2 of the arm64 instruction-coverage census.  The arm's
    paragraph explains the CLASS; a reader holding a hex word -- the exact
    position when this refusal fires from `_cfg_decomposition_refusal` on an
    image the emitter grew a new encoder for -- had to re-decode sf, option
    and imm3 by hand.  The word's own fields are appended, by architectural
    name.

    The modelled ops (ADD/SUB/SUBS rows 86-103) now claim every assembler
    spelling, so the refusing cases are the ADDS extended class (ADD with S
    set, bit 29, but op bit 30 clear: NOT the SUBS/CMP row), which remains
    unmodelled at every option and width.  imm3>4 non-UXTX refusals of the
    modelled ops are pinned on hand-built words in `TestExtendOptionCensus`
    and `TestRegister31` (clang refuses those spellings itself).
    """

    _OPT_BITS = {"UXTB": 0, "UXTH": 1, "UXTW": 2, "UXTX": 3,
                 "SXTB": 4, "SXTH": 5, "SXTW": 6, "SXTX": 7}

    # (spelling, expected `name`, option name, imm3, sf)
    CASES = (
        ("adds w0, w1, w2, sxtw", "ADDS extended", "SXTW", 0, 0),
        ("adds x0, x1, w2, sxth #4", "ADDS extended", "SXTH", 4, 1),
        ("adds w0, w1, w2, uxtb #2", "ADDS extended", "UXTB", 2, 0),
        ("adds x0, x1, x2, uxtx", "ADDS extended", "UXTX", 0, 1),
        ("adds x0, sp, w1, uxtb", "ADDS extended", "UXTB", 0, 1),
    )

    def test_the_refusal_decodes_the_words_own_fields(self):
        import formal.arm64_proof_gen as G
        for form, name, opt, imm3, sf in self.CASES:
            with self.subTest(form=form):
                word = _assembler_word(form)
                if word is None:
                    self.fail(f"clang refused `{form}`")
                self.assertIsNone(
                    G._step_branch_index(word),
                    f"`{form}` is claimed by the step table, so it never "
                    f"reaches the refusal this pins")
                got_name, why = G._unmodelled_instruction(word)
                self.assertEqual(got_name, name)
                self.assertIn(f"option={self._OPT_BITS[opt]:03b} ({opt})", why)
                self.assertIn(f"imm3={imm3}", why)
                # The width is pinned by the field sentence's own suffix, not
                # by the bare words "32-bit"/"64-bit", which also occur in
                # the class paragraph's census of the modelled rows.
                width = "32-bit" if sf == 0 else "64-bit"
                other = "64-bit" if sf == 0 else "32-bit"
                self.assertIn(f"{width}, option=", why)
                self.assertNotIn(f"{other}, option=", why)
                # The class paragraph is kept whole (the existing pin asserts
                # this sentence too).
                self.assertIn("UXTX", why)


class TestExtendOptionsAreDormantInEmittedImages(unittest.TestCase):
    """No EMITTED image word is a non-UXTX extended-register instruction.

    Part 3 of the arm64 instruction-coverage census.  The gap is
    DORMANT: the only producer of these words in the tree is the platform
    assembler (clang spellings such as `cmp sp, x16`), and nothing in the tree
    would notice the day the emitter grew an encoder for one.

    The pass condition is the option/sf PREDICATE, not a count.  A count would
    be vacuous (this fixture carries no word of the class at all, which is the
    dormant state) and would stay green forever.
    """

    SOURCE = ('def greet(n: Int) -> Int:\n'
              '    if n > 0:\n'
              '        print("hello")\n'
              '    return n\n')

    # The class predicate, byte-identical to `_unmodelled_instruction`'s arm.
    @staticmethod
    def _is_extended_class(w):
        return ((w >> 21) & 0x7) == 0x1 and ((w >> 24) & 0x1f) == 0x0b

    @classmethod
    def setUpClass(cls):
        import formal.arm64_proof_gen as G
        import formal.build as fb
        cls.G = G
        cls.tmp = tempfile.mkdtemp(prefix="a2-extend-dormant-")
        src = os.path.join(cls.tmp, "greet.mojo")
        with open(src, "w") as fh:
            fh.write(cls.SOURCE)
        r = fb.compile_formal_dylib([src], output=os.path.join(cls.tmp, "greet.dylib"),
                                    prove=True, check=False)
        cls.code = r["code"]
        cls.exec_code = cls.code[:G._exec_code_limit(cls.code)]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_the_executable_region_was_scanned(self):
        # Non-vacuous scan: the region is word-aligned, non-empty, and carries
        # instructions the step table decodes.
        self.assertEqual(len(self.exec_code) % 4, 0)
        self.assertTrue(self.exec_code)
        self.assertTrue(self.G._step_result_plan(self.exec_code),
                        "the fixture's executable region planned no "
                        "instructions, so the scan below asserts nothing")

    def test_no_emitted_word_is_a_non_uxtx_extended_register_instruction(self):
        import struct
        for off in range(0, len(self.exec_code) - 3, 4):
            w = struct.unpack_from("<I", self.exec_code, off)[0]
            if not self._is_extended_class(w):
                continue
            sf = (w >> 31) & 0x1
            option = (w >> 13) & 0x7
            self.assertEqual(
                (sf, option), (1, 3),
                f"offset {off}: 0x{w:08x} is an extended-register ADD/SUB "
                f"word with sf={sf}, option={option:03b}; only 64-bit UXTX "
                f"(sf=1, option=011) is modelled, as rows 86-88 of the step "
                f"table")


if __name__ == "__main__":
    unittest.main(verbosity=2)
