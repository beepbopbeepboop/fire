#!/usr/bin/env python3
"""How much of THIS REPOSITORY's own source can the formal path PROVE, and
what stops each function that cannot be.

    python3 tools/formal_proof_breadth.py                 # the census, both arches
    python3 tools/formal_proof_breadth.py --arch arm64 -j 2
    python3 tools/formal_proof_breadth.py --list          # the workload, no builds

WHY THIS TOOL EXISTS, and why it is not `tools/formal_sweep.py`
-----------------------------------------------------------------
The sweep answers "does this FILE build", and it deliberately builds
`--no-prove`:

    Proof generation and Lean typechecking are a separate, much narrower
    capability with their own coverage (and their own failures, several of them
    about function *shapes* rather than about anything the code generator could
    lower) — they are exercised by test_formal.py / `make check-formal`, not by
    this sweep. With proofs on, a single unmodellable shape anywhere in a file
    fails the whole file and masks which codegen gaps are real.

That sentence is the whole reason this tool exists, and it has a second half
nobody had measured. `test_formal.py` runs `formal/examples/*.mojo` — 49
hand-written two-to-five-line programs written *for* this backend. It is the
right gate and it is not a census: it says nothing about the ~300 `.py` files
this repository is actually made of, because a whole file is the wrong unit.
A repository file is 500-15000 lines, most of it `import os` (which this
backend answers "host module"), so a per-FILE verdict on the repo's own source
measures the import graph and nothing else. The unit that has never been
measured is the FUNCTION — the unit a proof is actually about, since
`arm64_proof_gen`'s `eval_eq_mojo` states a semantic model for the entry and
everything reachable from it and compares it against the machine code the
backend emitted for exactly those functions.

So this tool takes ~60 FUNCTIONS, each as its own whole program, and puts each
one through `formal.build.compile_formal(prove=True, check=True)` — the same
call `fire.py build --formal` makes, through the same
`formal/lean.py::run_lean` bounds — on BOTH architectures.

THE WORKLOAD, and why it is not random
--------------------------------------
Two sources, because either alone is a biased sample:

  * `formal/examples/*.mojo`, verbatim. 15 of them, chosen by a fixed stride
    over the sorted stems so the choice is reproducible rather than the ones
    that already pass. (Every one of the 49 is already in `test_formal.py`;
    they are here as the baseline the repo's own functions are read against.)
  * FUNCTIONS EXTRACTED FROM THIS REPOSITORY'S OWN `*.py`, each emitted as a
    standalone module together with the module-level definitions it transitively
    needs, plus a `main` that calls it. 45 of them, round-robin across files in
    sorted path order (one per file, then a second per file, …) so the sample
    spans the tree instead of concentrating in whichever file sorts first.

Selection is by NAME DISCIPLINE, not by construct: a candidate is eligible when
every free name it reads is either a parameter, a local, a builtin, or a
module-level definition of the same file (which is then pulled in transitively,
whole, unchanged). A function that reaches for `os` is not eligible — that is
`not-answerable/host-import` in the sweep's vocabulary and measuring it again
here would only dilute the classes this census is about. Parameters annotated
with anything other than `int` are excluded, because the synthesised `main`
calls the function with the startup stub's integer and a mismatch there would
make the census report a CALL-SITE refusal as if it were a statement about the
function. Nothing is filtered by whether the backend can lower it: which is the
thing being measured.

ONE SAMPLE, OR SEVERAL
----------------------
The selectors above are a function of the tree, so two calls give the same
sample and two runs are comparable. That is the property the first census's
numbers rest on, and it is also what makes a SECOND census impossible without a
way to ask for a different sample — so `--round-offset` / `--example-offset`
shift the selection rather than the defaults: round 0 (the default) is each
file's largest eligible function, round 1 is each file's second, and the example
stride starts at `--example-offset`. A second round over the same tree therefore
measures a DIFFERENT set of functions with the same rule, and round 0 still means
what it meant when round 0's numbers were taken.

ONE PROCESS PER ITEM, and that is a correctness property
--------------------------------------------------------
A verdict is a measurement, and this tool used to take its measurements with
several at once in ONE interpreter, where `formal/model.py` keeps the current
unit's module-level symbol table in a process global (`_MODULE_SYMBOLS`, replaced
by `publish_module_symbols` on every `compile_formal`). Two items compiling
concurrently therefore read each other's tables, and the reading is not a
theoretical one: phase A, arm64, 78 items, same tree, same flags, only `-j`
changed — **1 of 78 verdicts differs**, and it is a module-global verdict saying
the table is empty when the unit declares a global. `_worker_pool` is the fix
(one PROCESS per item, spawned) and its docstring is the measurement; `-j` is a
memory decision and nothing else.

TWO PHASES, because a Lean run costs 100x a codegen run
------------------------------------------------------
Phase A builds each program with `prove=True, check=False`: the codegen runs and
the proof GENERATOR runs, and the two failures that can be told apart without a
tactician are separated (`codegen-refused` = the source is refused;
`proof-refused` = the machine code built and the generator could not state
anything about it). Phase B runs the Lean check only where phase A produced a
proof. That is the difference between paying for Lean on every item and paying
for it only where there is something to check, and it is also what makes the
`proof_sorries` hole census (`formal.lean.proof_census`) meaningful: it is
measured per proof, from Lean's own "uses sorry" warnings, which is the only
sound count.

CLASSES — and why each is a different kind of fact
--------------------------------------------------
  pass                built, proof emitted, Lean accepted it, ZERO holes. This
                      is a proof about the real spec: `eval_eq_mojo` is the
                      function's own semantics read off its AST, compared
                      against the emitted machine code, so a wrong `mojo`
                      model does not go green here.
  admitted            built, proof emitted, Lean accepted it, and it admits a
                      `sorry` (or the file's `@admitted` host contracts are in
                      it). Counted, never counted as a pass.
  lean-rejected       the proof did not typecheck. The detail is Lean's own
                      message, which is the finding.
  bound-exceeded      `run_lean` killed it. NOT a verdict on the proof — the
                      same distinction `formal/lean.py` insists on, and the
                      reason a breach is never cached.
  codegen-refused     the backend refused a construct in the source. A fact
                      about the code generator, not about the proof layer; it
                      is counted because a caller of this census needs to know
                      how much of the corpus never reaches the proof layer at
                      all. Two REFINEMENTS of it are counted apart, because
                      each of them is a fact about something else wearing this
                      class's name:
  refused-builtin       …a call to a builtin this path does not lower. A gap
                      in the backend, and `refused-builtin` names which.
  refused-harness-call  …a construct the SYNTHESISED `main` made impossible:
                      `_entry_call` passes the stub's integer to every
                      parameter, so a field read through one of them is refused
                      for a reason that is true of the harness's CALL. Nothing
                      about the function would change if the harness could pass
                      a struct.
  proof-refused       codegen produced an image and the proof generator
                      REFUSED: `NotImplementedError` from the generator, whose
                      29 raise sites are all deliberate ("the model has no
                      domain for this"), never an accident.
  proof-crash         the generator RAISED something else. A bug, like
                      `build-crash`, and in the proof layer rather than the
                      code generator.
  build-crash         the backend RAISED instead of refusing — a bug in the
                      compiler's plumbing, reported as its own class because it
                      is neither a capability gap nor a verdict.

Exit status is 0 for a completed census. A finding is the output, not a failure
of this tool: `tools/formal_sweep.py` exits 1 because it gates a corpus, and
this does not gate anything. A non-zero exit means the census itself did not
finish (see EXIT STATUS).
"""
import argparse
import ast
import collections
import concurrent.futures
import multiprocessing
import json
import os
import signal
import sys
import tempfile
import threading
import time

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import formal.model as _model                                   # noqa: E402

# Directories that hold no function worth proving. `formal/examples` is here
# because it is sampled as whole FILES by its own rule; `lib` is Lean; `output`
# is build products; the rest are trees this repository generates into.
SKIP_DIRS = {".git", ".tmp", "__pycache__", "cas", "output", "lib", "build",
             ".pixi", "docs", "node_modules"}

# The builtins a synthesised `main` is allowed to have in reach, and nothing
# else. A free name outside this set and outside the file's own definitions
# disqualifies the candidate — which is what keeps `import os` (a fact about the
# HOST, already counted 241 times in `formal/examples`' sweep) out of a census
# about the proof layer.
#
# **It is a set of NAMES and not a claim that the backend lowers them, and the
# two are different facts**, which is the whole of
# `bugs/FORMAL_the_proof_census_allow_list_names_builtins_the_path_does_not_
# lower.md`: of the names below, the path lowers some and refuses the rest
# (measured today: 36 allowed, 13 lowered, 23 refused),
# and a reader of the ledger could not tell which was which — the 6 items this
# census refused through the LINK AUDIT read as one bucket with a message about
# symbols, which says nothing about whether the frontier is the proof layer or
# the code generator. The split is `NOT_LOWERED_BUILTINS` below, read from the
# ONE table `formal/model.py` publishes (`NOT_LOWERED_BUILTINS` there, measured
# on both architectures and pinned by `test_formal_value_model.py`'s builtin
# group), because a second hand-kept list of the same names is a list that goes
# stale the day one of them is lowered and nothing says so. `test_
# formal_proof_breadth.py` asserts the partition — every name here is in exactly
# one of the two halves — so a name added to this set without a measured verdict
# fails a test instead of quietly becoming a frontier nobody reported.
BUILTIN_NAMES = {
    "True", "False", "None", "abs", "all", "any", "bin", "bool", "chr",
    "divmod", "enumerate", "filter", "float", "hex", "int", "len", "list",
    "map", "max", "min", "oct", "ord", "pow", "print", "property", "range",
    "repr", "reversed", "round", "sorted", "staticmethod", "classmethod",
    "str", "sum", "tuple", "zip",
}

# The names the census lets through that the formal path does NOT lower, with
# what lowering each one would take.  NOT a copy of anything: the model's own
# table, read through the module rather than re-spelled, so this census and the
# two backends cannot disagree about which builtins exist.
#
# **`float` is filtered out, and the filter is the measurement.** This census
# partitions the allow-list by CALL — "does `name(...)` lower" — and both
# emitters DO lower `float(x)`, as an integer-to-double conversion, in every
# argument position (`test_formal_run.py`'s three float rows depend on it and
# answer what CPython answers). The model's row is in `NOT_LOWERED_BUILTINS` for
# a different question: a `Double` is not a VALUE on this path, every value is
# one 64-bit integer word. Both facts are true and only one of them belongs in
# this partition, so the census reads the model's own exclusion set
# (`LOWERED_CALL_SHAPED_BUILTINS`) rather than re-deciding which row is which —
# the same reason the table is read through the module rather than re-spelled.
# **The table is also intersected with the allow-list, and the intersection is
# the census's scope rather than a second measurement.** The model's table is
# the BUILD's table and names every builtin the backends refuse by name,
# including names this census never lets a candidate read (`sentinel`,
# `frozendict`, and the cursor/runtime-type/namespace names): a candidate
# that reads one of those is disqualified by `BUILTIN_NAMES` before any
# verdict is taken, so it cannot be part of this census's frontier. The
# partition test asserts lowered | missing == allow-list, which is a statement
# about the allow-list; without the intersection every out-of-scope model row
# broke it while meaning nothing here.
NOT_LOWERED_BUILTINS = {
    name: why for name, why in _model.NOT_LOWERED_BUILTINS.items()
    if name in BUILTIN_NAMES
    and name not in _model.LOWERED_CALL_SHAPED_BUILTINS}

# The builtins this census lets through that the path DOES lower, and why — the
# other half of the partition, and the half that has to be WRITTEN rather than
# derived because four of the eleven are literals or decorators rather than
# calls, so no emitter table has them:
#
#   True/False/None   literals in the language, not calls; the source's own
#                     spellings, which reach codegen as BoolLiteral and NoneExpr
#   property/staticmethod/classmethod
#                     decorators, and a decorated function is not eligible for
#                     this census at all (`_eligible`'s first row)
#   int               a width normalize (`INT_TYPE_CTORS`) and a text parse
#                     (`strtoll`)
#   len               a count word, or `strlen` over a literal
#   print             the emitter builds its own format from the operand's kind
#   range             materialized as a list blob
#   str               the identity on an operand that IS text — and a REFUSAL on
#                     one that is not, which is `model.string_conversion_refusal`
#                     and is why `str` is on this side of the partition and
#                     `NOT_LOWERED_BUILTINS`' side of it is about a different
#                     question (see there)
LOWERED_BUILTINS = {
    "True": "a literal, not a call",
    "False": "a literal, not a call",
    "None": "a literal, not a call",
    "property": "a decorator, and a decorated function is not eligible here",
    "staticmethod": "a decorator, and a decorated function is not eligible here",
    "classmethod": "a decorator, and a decorated function is not eligible here",
    "int": "a width normalize, or `strtoll` on text",
    "len": "a count word, or `strlen` over a literal",
    "print": "the emitter builds its own format from the operand's kind",
    "range": "materialized as a list blob",
    "str": "the identity on an operand that is text; refused otherwise",
    # `repr` is on this side by the same measurement as `str` and `float`:
    # both emitters lower `repr(<integer literal>)` by folding the literal's
    # decimal text (`_emit_text_conversion_literal`, the method
    # `EMITTER_BUILTINS` names for both `str` and `repr`), and every other
    # shape is refused downstream for want of a rendering buffer. It left
    # the model's missing table when that method landed and was in neither
    # half here until this row was added \u2014 the partition test's
    # neither-half failure, which is what it exists to catch.
    "repr": "an integer literal folds to its decimal text; every other "
            "shape is refused downstream",
    # Measured on this tree, all three argument positions, both of which are
    # what `test_formal_run.py`'s three float rows do: `printf("%.17g\n",
    # float(9007199254740995))` answers `9007199254740996`, as CPython does, and
    # so does a `float(7)` bound to a `var` first. It is on THIS side of the
    # partition for the same reason `str` is — a call that is answered for some
    # operands and refused for others is a measurement, not a gap.
    "float": "an integer-to-double conversion; the value is still a word and a "
             "Double is not a value on this path, which is why the model's own "
             "table keeps a row for it",
}

# The two markers that say "this refusal is about a CALL the build emitted and
# nothing provides", one per emitter of the message, and both are contracts
# rather than wording: `tools/formal_sweep.py`'s `_EXTERN_BUILD_MARK` quotes the
# first, and the second is `model.builtin_binding_refusal`'s own sentence.  A
# refusal carrying either is a fact about the PROGRAM, and the census gives it a
# class of its own so a reader does not have to know that to see it.
UNLOWERED_CALLEE_MARKS = (
    "not lowered on this path",
    "is refused on this path rather than bound to the C library",
)

MAX_STMTS = 14          # a "small-to-medium function", in top-level statements
MAX_EMITTED_LINES = 140  # the function plus its transitive definitions
EXAMPLE_STRIDE_TARGET = 15
REPO_FUNCTION_TARGET = 45


# ── What one verdict is ──────────────────────────────────────────────────────
# A named type, not a tuple, for the reason `tools/formal_sweep.py` names its
# `Verdict`: `ok` alone was never enough to report on, and every reader here
# needs to know which of "the backend refused", "the generator refused" and "I
# never got an answer" it is looking at.
#
# **`cached` is a FACT ABOUT THE MEASUREMENT, and it is here because a replayed
# verdict used to read as a fresh one.** `formal.lean.check_proof_cached`
# answers `True` for "this exact proof text has been checked before" in about a
# tenth of a second, and this census used to discard that flag and report the
# row as `pass` with `wall_s: 0.1`. That is how
# `bugs/sweeps/proof_breadth_2026-10-03.jsonl` came to record
# `formal/examples/either.mojo` as a pass when the file had never been checked
# on that date — and a proof regression the size of
# `FORMAL_a_generated_proof_over_leans_memory_ceiling_is_rejected.md`'s was
# recorded as coverage. "The corpus still measures this construct" is the claim
# `tools/formal_fuzz.py`'s `KNOWN_DIVERGENCES` discipline rests on, and a
# replayed verdict does not support it.
#
# It is a field rather than a distinct `cls` on purpose: `pass`/`admitted` say
# what the PROOF is and every reader here aggregates on that, while "was this
# row measured or replayed" is a second axis of the same row. The report prints
# the replayed count per architecture so the summary cannot be read as a fresh
# measurement without the ledger being opened.
Verdict = collections.namedtuple(
    "Verdict", "ident arch cls detail phase wall_s n_sorries proof_lines "
               "cached")


def _first_line(text, limit=300):
    """The message a reader needs, on one line.

    Refusals in this backend are a paragraph by design — they name the
    construct, the file, the reason and often the fix — and a census that
    printed all of it per item would be unreadable. The CAUSE is kept whole in
    `detail`; only the display is cut, and only at a line break.
    """
    if not text:
        return ""
    line = ""
    for part in str(text).splitlines():
        if line:
            break
        line = part.strip()
    line = " ".join(line.split())
    return line[:limit]


# ── Phase A input: the workload ──────────────────────────────────────────────
Workload = collections.namedtuple("Workload", "ident origin source detail weight")


def _span(node, lines):
    return "\n".join(lines[node.lineno - 1:node.end_lineno])


class _Binder(ast.NodeVisitor):
    """Names a function BINDS: parameters, assignments, targets, nested defs.

    `global`/`nonlocal` mark the candidate ineligible rather than being handled,
    because a function whose meaning depends on a module-level MUTABLE binding
    is not a self-contained program, and emitting it without the mutation would
    be measuring something the source does not say.
    """

    def __init__(self):
        self.bound = set()
        self.bad = None

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.bound.add(node.id)
        self.generic_visit(node)

    def visit_arg(self, node):
        self.bound.add(node.arg)

    def visit_alias(self, node):
        if node.asname:
            self.bound.add(node.asname)

    def visit_ExceptHandler(self, node):
        if node.name:
            self.bound.add(node.name)
        self.generic_visit(node)

    def visit_Global(self, node):
        self.bad = f"`global {'/'.join(node.names)}` binds a module mutable"

    def visit_Nonlocal(self, node):
        self.bad = f"`nonlocal {'/'.join(node.names)}` binds an enclosing frame"

    def visit_FunctionDef(self, node):
        self.bound.add(node.name)
        self.generic_visit(node)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.bound.add(node.name)
        self.generic_visit(node)


class _Loader(ast.NodeVisitor):
    """Names a function READS, at any nesting depth, minus the nested scopes'
    own bindings.

    A nested `def`/`lambda`/`class` body is walked for its loads but its own
    parameter names are added to the bound set first — a closure reading an
    enclosing parameter is a read of that parameter's name, which the outer
    binder has already bound, and treating it as free is what would make every
    closure look like it needs a module global.
    """

    def __init__(self):
        self.loads = set()

    def _scope(self, node):
        for arg in list(node.args.posonlyargs) + list(node.args.args) + \
                list(node.args.kwonlyargs):
            self.bound.discard(arg.arg)
        if node.args.vararg:
            self.bound.discard(node.args.vararg.arg)
        if node.args.kwarg:
            self.bound.discard(node.args.kwarg.arg)
        self.bound.discard(node.name)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load):
            self.loads.add(node.id)
        self.generic_visit(node)

    def visit_FunctionDef(self, node):
        for dec in node.decorator_list:
            self.visit(dec)
        # The SIGNATURE is read too — a default value is an expression and an
        # ANNOTATION names a type the emitted module may not carry. Walking the
        # body alone made `def f(x) -> CallExpr:` a body with no free names at
        # all, which is how `mojo/middle/methods_shared.py:23` entered the
        # sample with a return type nothing in the module defines.
        for d in list(node.args.defaults) + [k for k in node.args.kw_defaults
                                             if k is not None]:
            self.visit(d)
        for arg in (list(node.args.posonlyargs) + list(node.args.args)
                    + list(node.args.kwonlyargs)):
            if arg.annotation is not None:
                self.visit(arg.annotation)
        if node.returns is not None:
            self.visit(node.returns)
        self._scope(node)
        for st in node.body:
            self.visit(st)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._scope_lambda(node)
        self.visit(node.body)

    def _scope_lambda(self, node):
        for arg in list(node.args.posonlyargs) + list(node.args.args) + \
                list(node.args.kwonlyargs):
            self.bound.discard(arg.arg)

    def visit_ClassDef(self, node):
        self.bound.discard(node.name)
        for st in node.body:
            self.visit(st)

    def visit_Import(self, node):
        self.loads.add("__import__")

    def visit_ImportFrom(self, node):
        self.loads.add("__import__")


def _free_names(fn, bound):
    bound = set(bound)
    loader = _Loader()
    loader.bound = bound
    for st in fn.body:
        loader.visit(st)
    return loader.loads - bound


def _class_free_names(cls) -> set:
    """The names a class reads that it does not bind — bases included.

    A BASE is a read. `class TestFailure(Exception)` is emitted verbatim, so the
    module the sample hands the backend needs `Exception` to be defined in it,
    and this backend has no representation for an exception class either way.
    An earlier version of this skipped the bases on the reasoning that
    `class A(B)` binds `A` and so does not need `B` — which is about the class's
    own NAME, and said nothing about what the body inherits from. Measured on
    `test_formal_dylib.py:105 read_uleb`, whose helper `TestFailure` is exactly
    that: the sample carried an item whose emitted module named a class it did
    not define.
    """
    binder = _Binder()
    binder.bound.add(cls.name)
    loader = _Loader()
    loader.bound = binder.bound
    for base in cls.bases:
        loader.visit(base)
    for kw in cls.keywords:               # metaclass=…, and any future keyword
        loader.visit(kw.value)
    for st in cls.body:
        if isinstance(st, ast.FunctionDef):
            # `self`/`cls` are the implicit first parameter every method reads.
            loader.bound.add("self")
            loader.bound.add("cls")
        loader.visit(st)
    return loader.loads - binder.bound


def _const_free_names(node) -> set:
    """The names a module-level `X = …` / `X: T = …` reads beyond its bindings.

    A constant is emitted verbatim, so the names its right-hand side reads are
    part of the module the sample hands the backend. The ANNOTATION counts:
    `X: CallExpr = …` names a type exactly as `def f() -> CallExpr` does.
    """
    loader = _Loader()
    loader.bound = set()
    values = ([node.value] if isinstance(node, ast.Assign)
              else [getattr(node, "value", None)])
    for v in values:
        if v is not None:
            loader.visit(v)
    ann = getattr(node, "annotation", None)
    if ann is not None:
        loader.visit(ann)
    return loader.loads - loader.bound


def _module_defs(tree):
    """`{name: node}` for the module-level definitions a candidate may pull in."""
    out = {}
    for st in tree.body:
        if isinstance(st, ast.FunctionDef):
            if st.name != "main":
                out[st.name] = st
        elif isinstance(st, ast.ClassDef):
            out[st.name] = st
        elif isinstance(st, ast.Assign):
            for target in st.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = st
        elif isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name):
            out[st.target.id] = st
    return out


def _eligible(fn, defs, lines, admit_returns=False):
    """`(emitted_source, dep_names)` for one candidate, or `(None, reason)`.

    The emitted module is the function plus every module-level definition it
    transitively reads, each VERBATIM: this census is about the backend's
    ability to prove the repository's real source, and a paraphrase of it would
    be a measurement of the paraphrase.

    `admit_returns` relaxes ONE rule, and only one, for a second census over a
    bigger pool (see `RETURN_ANNOTATIONS`).
    """
    if fn.decorator_list:
        return None, "decorated (the decorator's own semantics are the subject)"
    if fn.name == "main":
        return None, "is the entry"
    if fn.args.vararg or fn.args.kwarg:
        return None, "varargs"
    for arg in list(fn.args.posonlyargs) + list(fn.args.args) + \
            list(fn.args.kwonlyargs):
        if arg.annotation is not None and _ann_text(arg.annotation) != "int":
            return None, (f"parameter {arg.arg} is annotated "
                          f"{_ann_text(arg.annotation)}")
    fabricated = _integer_unusable_in(fn)
    if fabricated:
        return None, ("parameter " + fabricated + " is used as a container, so "
                      "the stub's integer is not the value the source passes")
    if not admit_returns and fn.returns is not None and \
            _ann_text(fn.returns) != "int":
        return None, f"return annotation {_ann_text(fn.returns)}"
    if not 2 <= len(fn.body) <= MAX_STMTS:
        return None, f"{len(fn.body)} top-level statements"

    binder = _Binder()
    binder.visit_FunctionDef(fn)
    if binder.bad:
        return None, binder.bad
    bound = set(binder.bound)

    free = _free_names(fn, bound)
    unknown = sorted(n for n in free
                     if n not in defs and n not in BUILTIN_NAMES)
    if unknown:
        return None, "reads " + ", ".join(unknown[:4])

    needed, stack = set(), [n for n in free if n in defs]
    while stack:
        name = stack.pop()
        if name in needed:
            continue
        needed.add(name)
        dep = defs[name]
        if isinstance(dep, ast.FunctionDef):
            if dep.decorator_list:
                return None, f"depends on decorated {name}"
            dep_binder = _Binder()
            dep_binder.visit_FunctionDef(dep)
            if dep_binder.bad:
                return None, f"depends on {name}, which {dep_binder.bad}"
            dep_free = _free_names(dep, set(dep_binder.bound))
            unknown_dep = sorted(n for n in dep_free
                                 if n not in defs and n not in BUILTIN_NAMES)
            if unknown_dep:
                return None, (f"depends on {name}, which reads "
                              + ", ".join(unknown_dep[:4]))
            stack.extend(n for n in dep_free if n in defs)
        elif isinstance(dep, ast.ClassDef):
            # A class is emitted verbatim like a function, so its BODY's reads
            # are as much a part of the module as the function's are. Checking
            # only function dependencies let four items through whose class
            # reads a name the emitted module does not carry (`CallExpr`,
            # `NamedTuple`, `Exception`), which is the same hole one level
            # down and shows up as a `codegen-refused` row about a name rather
            # than about the proof layer.
            cls_free = _class_free_names(dep)
            unknown_cls = sorted(n for n in cls_free
                                 if n not in defs and n not in BUILTIN_NAMES)
            if unknown_cls:
                return None, (f"depends on class {name}, whose body reads "
                              + ", ".join(unknown_cls[:4]))
            stack.extend(n for n in cls_free if n in defs)
        else:
            # A module-level CONSTANT is emitted verbatim like a function, and
            # its right-hand side is an expression: `STDLIB_ROOT =
            # Path(STDLIB_PATH).resolve()` carries two names the emitted module
            # does not define, and the function that reads `STDLIB_ROOT` then
            # brings the hole with it.
            const_free = _const_free_names(dep)
            unknown_const = sorted(n for n in const_free
                                   if n not in defs
                                   and n not in BUILTIN_NAMES)
            if unknown_const:
                return None, (f"depends on {name}, whose value reads "
                              + ", ".join(unknown_const[:4]))
            stack.extend(n for n in const_free if n in defs)
    chunks = [_span(fn, lines)] + [_span(defs[n], lines)
                                  for n in sorted(needed)]
    body = "\n".join(chunks)
    if len(body.splitlines()) > MAX_EMITTED_LINES:
        return None, "closure too large to be a small function"
    return body, sorted(needed)


# The builtins that CONSUME a sequence, so a call naming one is the source
# saying "this parameter is iterable".  `len` is separate because it is the case
# the census's own §3 counted by mistake, and it is spelled in the refusal.
SEQUENCE_CALLS = frozenset({
    "iter", "next", "list", "tuple", "reversed", "sorted", "enumerate", "zip",
    "sum", "min", "max", "any", "all", "set", "dict", "map", "filter",
})


def _integer_unusable_in(fn):
    """The first parameter this function uses as a SEQUENCE, or None.

    **The rule the eligibility test above is missing, and it is the one that
    made three of this census's sixty items statements about the harness.**
    `_entry_call` fills every parameter with the startup stub's integer, which is
    the right value for an arithmetic parameter and the wrong one for a
    container: `mojo/middle/exprtypes.py`'s `_trailing_default_at(dflts, …)`
    takes a list of `(name, default_ast)` pairs and `test_ast_formal.py`'s
    `read_records(vals, …)` takes a list of tokens, so the emitted `main` handed
    each an integer and the build refused with "len() of a value classified as
    'int'" — which §3 of the census then counted as a family of code-generator
    refusals, three times over. The docstring's own stated reason for excluding a
    non-int ANNOTATION is the reason here too ("a mismatch there would make the
    census report a CALL-SITE refusal as if it were a statement about the
    function"), and an unannotated parameter reaches the same place with less
    evidence — so this asks the question the annotation would have answered, and
    only where the answer is decidable from the source alone.

    Four shapes, all of them a way an INT cannot be read, and none of them
    decidable in the other direction:
      * `len(p)` — the refusal this rule was written for;
      * `p[...]` — a subscript is a byte offset into a `char *` or a dict scan,
        and an integer is neither;
      * iteration over `p` — `for … in p`, a comprehension's iterable, `iter(p)`;
      * a METHOD call on `p` — `'strip' is not one of those methods of those
        receivers`, which is what a string or a list argument earns.
    An arithmetic use, a comparison, a call that passes it on: none of those
    constrains what the value IS, so they are left eligible — the rule can only
    REMOVE candidates, and a census whose workload is 21 items smaller is still a
    census of the same thing.
    """
    params = {a.arg for a in list(fn.args.posonlyargs) + list(fn.args.args)
              + list(fn.args.kwonlyargs)}
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                if func.id == "len" and node.args and isinstance(
                        node.args[0], ast.Name) and node.args[0].id in params:
                    return node.args[0].id
                if func.id in SEQUENCE_CALLS and node.args and isinstance(
                        node.args[0], ast.Name) and node.args[0].id in params:
                    return node.args[0].id
            elif isinstance(func, ast.Attribute) and isinstance(
                    func.value, ast.Name) and func.value.id in params:
                return func.value.id
        elif isinstance(node, ast.Subscript) and isinstance(
                node.value, ast.Name) and node.value.id in params:
            return node.value.id
        elif isinstance(node, ast.For) and isinstance(
                node.iter, ast.Name) and node.iter.id in params:
            return node.iter.id
        elif isinstance(node, ast.comprehension) and isinstance(
                node.iter, ast.Name) and node.iter.id in params:
            return node.iter.id
    return None


def _ann_text(node):
    try:
        return ast.unparse(node)
    except Exception:
        return "?"


RETURN_ANNOTATIONS = """
A candidate was excluded for its RETURN annotation (`-> str`, `-> bool`,
`-> list`, …) by the same rule that excludes a PARAMETER annotated with
anything but `int`, and the rule's stated reason is about a CALL SITE: "the
synthesised `main` calls the function with the startup stub's integer, and a
mismatch there would make the census report a CALL-SITE refusal as if it were a
statement about the function."

A return annotation is not a call-site mismatch. `main` returns whatever the
function returns and nothing in the harness asserts a type on that result, so a
`-> bool` function and the same function with the annotation deleted build
identically — measured, both architectures, on `def f(n: int) -> bool` with a
two-arm `if`: arm64 refuses it for the SECOND-FUNCTION-CALL reason the census
already counts, x86-64 emits 785 lines of proof either way, and `-> str`,
`-> list` and `-> None` behave the same. So the rule was excluding ~550 real
functions over a hazard it cannot have, and it was the reason the first
census's 45-function sample had to come out of a pool of 76: a second census of
80 functions that shares none of the first's needs the pool to be wider, and
this is the one widening that does not fabricate a value or paraphrase a source.
`--admit-returns` is therefore a flag rather than a change of default: round 0
still selects what round 0 selected.

The PARAMETER annotation rule stays absolute, and the asymmetry is the point:
`_entry_call` passes the stub's integer to every parameter, so a `str`
parameter is a value the source never passes, and `-> str` is a promise about a
value the harness never inspects.
"""


def _entry_call(fn):
    """`main`'s one line, calling `fn` with the stub's integer.

    One argument per parameter, all the same value. The startup stub hands
    `main` a single integer (`compile_formal`'s `test_input`), so a multi-
    parameter function has to be called with a repetition of it; what matters is
    that the call is a real one of the real arity, because a call that could not
    happen in the source would make every refusal a statement about the harness.
    """
    count = len(list(fn.args.posonlyargs) + list(fn.args.args) +
                list(fn.args.kwonlyargs))
    args = ", ".join(["x"] * count)
    return f"def main(x):\n    return {fn.name}({args})\n"


def repo_function_workload(limit=REPO_FUNCTION_TARGET, verbose=False,
                           round_offset=0, admit_returns=False, exclude=()):
    """One eligible function per file, then a second, and so on, in path order.

    The one per file is the file's LARGEST eligible function, not its first.
    Round-robin already spreads the sample across the tree; picking the first
    eligible would then spend it on whatever happens to sort first inside each
    file, which in this repository is usually a two-statement accessor. The
    largest eligible one is still a small-to-medium function by construction
    (`MAX_STMTS`) and is where the constructs are.

    `round_offset` is what makes a SECOND census possible over the same tree
    without changing the first one's sample (see `OFFSETS`), and `exclude` is
    the other half of it: a ledger of an earlier census's idents.
    """
    files = []
    for root, dirs, names in os.walk(HERE):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in sorted(names):
            if name.endswith(".py"):
                files.append(os.path.join(root, name))
    files.sort()
    per_file = []
    skipped = collections.Counter()
    for path in files:
        rel = os.path.relpath(path, HERE)
        if rel == os.path.relpath(__file__, HERE):
            continue
        try:
            with open(path) as f:
                src = f.read()
            tree = ast.parse(src)
        except (OSError, SyntaxError, ValueError):
            continue
        lines = src.splitlines()
        defs = _module_defs(tree)
        found = []
        for st in tree.body:
            if not isinstance(st, ast.FunctionDef):
                continue
            emitted, why = _eligible(st, defs, lines, admit_returns)
            if emitted is None:
                skipped[why.split("(")[0].strip()[:48]] += 1
                continue
            found.append(Workload(
                ident=f"{rel}:{st.lineno}:{st.name}",
                origin="repo",
                source=emitted + "\n" + _entry_call(st),
                detail=f"{len(st.body)} stmts, "
                       f"{len(emitted.splitlines())} lines with closure",
                weight=len(st.body)))
        if found:
            found.sort(key=lambda w: (-w.weight, w.ident))
            per_file.append([w for w in found
                             if function_key(w.ident) not in exclude])
    items, round_no = [], 0
    rounds_available = max((len(f) for f in per_file), default=0)
    while len(items) < limit and round_no < rounds_available:
        if round_no >= round_offset:
            for found in per_file:
                if round_no < len(found):
                    items.append(found[round_no])
                    if len(items) == limit:
                        break
        round_no += 1
    if verbose:
        for why, n in skipped.most_common(12):
            print(f"  skipped {n:5d}  {why}")
    return items


def example_workload(limit=EXAMPLE_STRIDE_TARGET, offset=0):
    """A fixed stride over `formal/examples`, so the sample is reproducible."""
    d = os.path.join(HERE, "formal", "examples")
    stems = sorted(f[:-5] for f in os.listdir(d) if f.endswith(".mojo"))
    if not stems:
        return []
    stride = max(1, len(stems) // max(1, limit))
    picked = stems[offset::stride][:limit]
    out = []
    for stem in picked:
        path = os.path.join(d, stem + ".mojo")
        with open(path) as f:
            src = f.read()
        out.append(Workload(ident=f"examples/{stem}.mojo", origin="example",
                            source=src, detail="whole file, verbatim",
                            weight=len(src.splitlines())))
    return out


def build_workload(repo=REPO_FUNCTION_TARGET, examples=EXAMPLE_STRIDE_TARGET,
                   verbose=False, round_offset=0, example_offset=0,
                   admit_returns=False, exclude=()):
    exclude = set(exclude)
    if exclude:
        # …and everything the DEFAULT sample selects TODAY. A ledger's idents
        # carry a line number, so a second census keyed on them alone shares
        # items with what `--list` prints on the current tree: measured on this
        # tree's own first census, only 10 of its 45 repo idents still exist and
        # 22 of its 41 files are no longer sampled at all, so excluding the
        # ledger is not enough for "a different sample" to mean one. Round 0 —
        # the DEFAULTS, not this request's size — is what a reader compares
        # against, so it is what is excluded.
        exclude |= {function_key(w.ident) for w in build_workload()}
    items = example_workload(examples, example_offset) + \
        repo_function_workload(repo, verbose, round_offset, admit_returns,
                               exclude)
    seen, out = set(), []
    for item in items:
        if item.ident in seen or function_key(item.ident) in exclude:
            continue
        seen.add(item.ident)
        out.append(item)
    return out


def function_key(ident):
    """The identity of a workload item, for "have I measured this already?".

    An ident is `path:lineno:name`, and the LINE NUMBER is the wrong half of
    that key. Any edit above a function renames it, so a ledger keyed on the
    ident forgets a function the moment anything above it changes — measured on
    this tree's own first census, whose 45 repo functions are **35 of them**
    absent from today's `--list` for exactly that reason, and whose 15 examples
    are 13 of them absent because `formal/examples` grew a file and the stride
    moved. `path:name` is the function, and it is what an exclusion wants.
    """
    path, _, rest = ident.partition(":")
    if ":" not in rest:
        return ident                       # an `examples/*.mojo` item
    return f"{path}:{rest.split(':', 1)[1]}"


def ledger_idents(paths):
    """Every function a previous census's ledger(s) recorded, for
    `--exclude-seen`.

    A ledger is one JSON object per line, with a `#` header line the tool wrote
    itself, and it holds one line per item PER ARCHITECTURE — so the idents have
    to be de-duplicated here or an item measured on both machines would be
    excluded twice and counted once. A ledger that cannot be read is an error
    rather than a warning: a second census that quietly re-measures the first
    one's sample is a census of the same 60 functions wearing a new date.
    """
    out = set()
    for path in paths:
        with open(path) as f:
            for n, line in enumerate(f, 1):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                try:
                    out.add(function_key(json.loads(line)["ident"]))
                except (ValueError, KeyError) as e:
                    raise SystemExit(f"{path}:{n}: not a ledger line: {e}")
    return out


# ── Phase A + B: one item through the real path ───────────────────────────────
# Which of the two halves of `compile_formal` is running. The generator is
# patched (below) rather than the messages being read, because "the model
# refuses a construct" and "the code generator crashed" are reported through
# the same Python exception types and the only reliable way to tell them apart
# is to know which function was on the stack.
_PHASE = threading.local()


def _instrument_generators():
    """Wrap both proof generators so `_PHASE` says which half is running.

    `compile_formal` imports the generator INSIDE itself, so patching the
    module attribute is picked up by the call — no source change to the backend
    and no reliance on a message's wording, which is the only other way to tell
    `arm64_proof_gen._no_value_model`'s deliberate `NotImplementedError` from a
    genuine crash. Idempotent: calling it twice does not double-wrap.
    """
    if getattr(_instrument_generators, "done", False):
        return
    import formal.arm64_proof_gen as APG
    import formal.x86_64_proof_gen as XPG

    def wrap(real):
        def inner(*a, **kw):
            # `generate_entered` is set and NOT cleared here: an exception
            # raised by the generator unwinds through this `finally` on its way
            # out, so a flag restored on the way out would read `False` by the
            # time the handler that needs it runs. It is reset per item, at the
            # top of `run_item`, which is the only place that knows an item
            # started.
            _PHASE.generate_entered = True
            was = getattr(_PHASE, "what", "build")
            _PHASE.what = "generate"
            try:
                return real(*a, **kw)
            finally:
                _PHASE.what = was
        return inner

    APG.generate_arm64_proof = wrap(APG.generate_arm64_proof)
    XPG.generate_x86_64_proof = wrap(XPG.generate_x86_64_proof)
    _instrument_generators.done = True


def run_item(item, arch, timeout, workdir, check=True):
    """Build one program with proofs and check it, and classify the outcome.

    The two calls are `formal.build.compile_formal`'s own, in its own order:
    `prove=True` runs the proof generator and writes the `.lean`, and the check
    is `formal.lean.check_proof_cached` — which is what `check=True` calls, and
    which is what runs `lean` through `formal/lean.py::run_lean`'s bounds. The
    one difference is that the wall bound is PASSED rather than defaulted, so
    one slow proof cannot consume the whole census: a census over 120 items
    needs a per-item bound to exist at all, and `bound-exceeded` is a class this
    census is required to report. Lean's CPU bound is left at its own default.

    `prove=True, check=False` in the first call is not a weakening: phase B is
    the check, run from this module rather than from inside `compile_formal`
    only so that the bound above can be stated. Nothing between the two calls
    touches the proof file.

    `check=False` is PHASE A ALONE and it reports the class `proof-emitted`,
    which is not a verdict: it says the code generator and the proof generator
    both produced something and nobody has asked Lean about it. The census doc
    §0.3 needed exactly this mode on a tree where Lean's own memory ceiling is
    the binding constraint, and it is the only mode a worker may run who is not
    allowed to start Lean at all.
    """
    import formal.build as FB
    from formal.lean import check_proof_cached

    def verdict(cls, detail, phase="build", wall=0.0, n_sorries=None,
                proof_lines=0, cached=False):
        return Verdict(item.ident, arch, cls, _first_line(detail), phase,
                       round(wall, 1), n_sorries, proof_lines, bool(cached))

    src = os.path.join(workdir, "prog.mojo")
    out = os.path.join(workdir, "prog.aout")
    with open(src, "w") as f:
        f.write(item.source)
    _instrument_generators()
    started = time.monotonic()
    _PHASE.what = "build"
    _PHASE.generate_entered = False
    try:
        result = FB.compile_formal(src, output=out, test_input=10,
                                   prove=True, check=False, arch=arch)
    except (FB.CodegenError, FB.FormalBuildError) as e:
        # The two refusal types, and both are refusals: `formal/model.py`'s
        # `CodegenError` is what the function pipeline raises, and
        # `formal/build.py`'s `FormalBuildError` is what an import-closure walk
        # and the container checks raise. They are one class here because the
        # question is the same for both — did a construct in this program stop
        # it — and a caller of the census cannot act on the difference. The one
        # exception is a refusal about a builtin this path does not lower, which
        # is a question with its own answer ("which builtin, and what would
        # lowering it take") and gets its own class and its own detail;
        # `_refusal_class`'s docstring is why the names are read off
        # `item.source` rather than off the message.
        #
        # **One refusal that arrives here is the PROOF LAYER's, and it used to
        # be filed as this arm's class.** `formal/build.py` catches the
        # generators' `NotImplementedError` — their uniform "I will not write a
        # model I do not have" — and re-raises it as a `FormalBuildError` (its
        # `except NotImplementedError` around the `generate_proof` call). That
        # re-wrap is RIGHT and stays: it is what turns a forty-frame generator
        # traceback into `build: <message>` for `fire.py`. The cost is that the
        # shape cannot reach the `NotImplementedError` arm below, so it was filed
        # as `codegen-refused` — "the code generator cannot lower this" — for
        # programs `--no-prove` builds and RUNS on the same architecture, and
        # `_refusal_class`'s own docstring names `codegen-refused` as the class a
        # reader must not UNDER-count. So the fact is asked of the exception, and
        # `FB.proof_refused` is the ONE reader of it — `formal/build.py`
        # documents it, and `tools/formal_proof_fuzz.py` classifies this same
        # shape through it rather than through a second reading of the flag.
        if FB.proof_refused(e):
            return verdict("proof-refused", str(e), phase="generate")
        names = _unlowered_builtins_in(item.source)
        cls = _refusal_class(str(e), item.source)
        # The names lead the detail only when the refusal is ABOUT a builtin,
        # and the test for that is the class `_refusal_class` just gave — which
        # is itself half the build's own words. Applying them whenever the
        # source merely SPELLS a name from the table is how a ledger row comes
        # to say a program stopped on `max` when the build refused it at the
        # PROOF layer: the names went in front of a sentence about something
        # else, and `builtin_frontier` — which reads the marker back out of the
        # detail — counted a frontier the run never reached.
        return verdict(cls, builtin_refusal_detail(
            names if cls == "refused-builtin" else [], e))
    except NotImplementedError as e:
        # The generator's own refusal, REACHABLE only where nothing re-wraps it
        # (the arm above carries the wrapped form and classifies it by the flag).
        # The generator is still the only thing that raises this (29 sites in
        # `arm64_proof_gen.py`, none in `formal/build.py`, `formal/model.py` or
        # the x86-64 generator, which CATCHES it instead — see
        # `_no_value_model`'s docstring for what the two architectures do with a
        # refusal). Anything else raised while generating is a crash.
        cls = ("proof-refused" if _PHASE.generate_entered else "build-crash")
        return verdict(cls, e, phase="generate" if _PHASE.generate_entered
                       else "build")
    except Exception as e:                      # noqa: BLE001 — a class here
        # The backend RAISING rather than refusing is a bug in the compiler's
        # plumbing, not a statement about the source — `tools/formal_sweep.py`'s
        # `backend-crash` is the same distinction at the same point.
        import traceback
        cls = "proof-crash" if _PHASE.generate_entered else "build-crash"
        return verdict(cls, f"{type(e).__name__}: {e}\n"
                             f"{traceback.format_exc()[:600]}",
                       phase="generate" if _PHASE.generate_entered
                       else "build")
    phase_a = time.monotonic() - started
    proof_path = result.get("proof_path")
    if not proof_path or not os.path.isfile(proof_path):
        return verdict("proof-refused",
                       "no proof emitted for an image that built",
                       phase="generate", wall=phase_a)
    with open(proof_path) as f:
        proof_lines = sum(1 for _ in f)
    if not check:
        return verdict("proof-emitted",
                       f"phase A only: {proof_lines} lines of proof written, "
                       f"not asked of Lean (--no-check)", phase="generate",
                       wall=phase_a, proof_lines=proof_lines)
    check_started = time.monotonic()
    try:
        ok, detail, cached, n_sorries = check_proof_cached(
            proof_path, repo_root=HERE, timeout=timeout)
    except Exception as e:                      # noqa: BLE001 — a class here
        return verdict("build-crash", f"proof check raised: {e}",
                       phase="check", wall=time.monotonic() - started,
                       proof_lines=proof_lines)
    wall = phase_a + (time.monotonic() - check_started)
    if ok:
        cls = "pass" if not n_sorries else "admitted"
        return verdict(cls, detail, phase="check", wall=wall,
                       n_sorries=n_sorries, proof_lines=proof_lines,
                       cached=cached)
    if _bound_detail(detail):
        return verdict("bound-exceeded", detail, phase="check", wall=wall,
                       n_sorries=n_sorries, proof_lines=proof_lines,
                       cached=cached)
    return verdict("lean-rejected", detail, phase="check", wall=wall,
                   n_sorries=n_sorries, proof_lines=proof_lines,
                   cached=cached)


def _refusal_class(detail, source=""):
    """A refusal, split by WHETHER it is about the source or about the target.

    Three classes rather than two because the census's readers need to know
    which of "the backend refused", "the generator refused" and "I never got an
    answer" they are looking at, and a fourth because a refusal about a BUILTIN
    this path does not lower is neither of the first two:
    `formal/examples`' sweep already established the vocabulary — a program that
    reaches for a CPython module is `not-answerable/host-import`, a fact about
    the TARGET, while a construct this backend cannot lower is a gap in the
    backend and lives in this file. The rule is deliberately coarse — it reads
    the refusal's own words, which is where both facts are stated — and it errs
    toward `codegen-refused`, which is the class a reader must not under-count.
    `refused-builtin` is a REFINEMENT of `codegen-refused` and not a fourth
    kind of outcome: an aggregate that counts `codegen-refused` alone under-
    counts the code generator's refusals by exactly the number of items that
    stopped on a builtin, which is the class of row this census's own frontier
    section is about.

    **`refused-builtin` is the refinement `codegen-refused` owes its readers.**
    A call to `max` used to be refused by the link audit as a SYMBOL nothing
    provides, which is true and is not what a reader of a PROOF census needs to
    know: the question behind the row is whether the frontier is the proof layer
    or the code generator, and "the image would bind 1 symbol(s) that nothing
    provides" answers neither. So a refusal carrying either of the two markers
    `UNLOWERED_CALLEE_MARKS` names — and SPELLING a builtin this table has a
    sentence for — is classified apart, and `builtin_refusal_detail` puts the
    names and what each would take into the row. A refusal with the marker but
    NO name from the table (a method call on a frame, say) stays
    `codegen-refused`: the marker says what KIND of refusal it is and the table
    is what says which builtin, and a class that guessed the second would be
    reporting a name it did not read.

    **`refused-harness-call` is the SECOND refinement, and it is about the CALL
    this census synthesised rather than about the function.** `_entry_call`
    passes the startup stub's integer to every parameter of the function it
    wraps, and a function whose body reads a FIELD through one of those
    parameters is refused for a reason that is true of the harness's call and not
    a statement about the code generator: `t.width` in a function the harness
    reaches with `f(x, x)` cannot be lowered because `t` is the integer `x`, and
    the same function called with a struct is a different program. **Measured on
    this tree's 105-item sample: 4 items, 8 verdicts, all four bases a parameter
    of the wrapped function** — the same family the census doc's §0.6.3 counts as
    7 of 78 in the round-2 sample. It is the defect §0.9 records one layer out,
    where the proof layer's own refusals were counted against the code generator,
    and the same repair: a fact about the census travels on the verdict rather
    than being inferred by a reader from a sentence that is true of something
    else.

    **The two must not be confused, and the discriminator is a NAME rather than
    a shape.** The class applies when the unplaced base is a PARAMETER of the
    function `_entry_call` calls, because that is the only parameter the harness
    fills with the integer. A field read through a LOCAL, through a field, or
    through a parameter of one of the transitively pulled-in helpers is a
    refusal about the function, and it stays `codegen-refused`: the helper's
    parameter is filled by the target's own call site, which is source the
    harness did not write. That last case is a refusal the harness's integer
    DOES reach — `f(p)` calling `helper(p)` hands it the same `x` — and it is
    left in `codegen-refused` anyway, because the chain is not walked and
    under-counting this class is the safe direction to be wrong in. Every one of
    the census's own items is the direct case, which is why the class is a
    refinement of a handful of rows and not of an unbounded chain.
    """
    text = str(detail or "")
    if "host module" in text or "imports '" in text or \
            "unresolved import" in text:
        return "refused-import"
    if any(mark in text for mark in UNLOWERED_CALLEE_MARKS) \
            and _unlowered_builtins_in(source):
        return "refused-builtin"
    if _harness_supplied_field_base(text, source):
        return "refused-harness-call"
    return "codegen-refused"


# The phrase `formal/model.py::field_access_refusal` publishes for its
# UNPLACED arm, quoted rather than re-spelled: the model owns the sentence and
# every existing case in `test_formal_run.py` pins it, so this is the one reader
# of the fact and it cannot drift from the wording it reads. The other arm of the
# same refusal ("is a field of `x`, which the build DOES recognise as a frame
# receiver") is a compiler bug by the model's own sentence and is deliberately
# NOT matched here — it is not in either direction.
UNPLACED_FIELD_MARK = "is a field access through"


def _unplaced_field_base(detail):
    """The name a refusal says it cannot place a field access through, or ''.

    One reader of the model's sentence, and it reads the BASE rather than the
    field: the base is the name whose classification is missing, and it is the
    name the two uses of this phrase have to agree about — the classifier below
    asks whether the harness supplied it, and the report has nothing else to say
    about it. `''` for anything else, which is the answer for every refusal that
    is not this one.
    """
    marker = UNPLACED_FIELD_MARK
    at = detail.find(marker)
    if at < 0:
        return ""
    rest = detail[at + len(marker):].lstrip()
    if rest[:1] != "'":
        return ""
    end = rest.find("'", 1)
    return rest[1:end] if end > 0 else ""


def _harness_supplied_field_base(detail, source):
    """The base when `_entry_call` fills it with the stub integer, else ''.

    **The parameters are read out of the SOURCE `_entry_call` wrote, and out of
    it through `main`**, which is the one function in that text the harness
    itself emitted and whose body names the function it wrapped. So this asks
    "is this name a parameter of the function the census called with `x`" and
    not "is this name a parameter somewhere in this file" — the wider question
    has a false positive, because a transitively pulled-in helper's parameter is
    filled by the TARGET's call site, which is source the harness did not write,
    and a class that cannot tell those apart is the class
    `_refusal_class`'s docstring says must not exist.

    The parse is `_parse_item_source` and not `ast.parse`, and the reason is its
    own docstring: the text is Mojo, so a CPython parser cannot read a program
    that declares a struct, and `[]` would be indistinguishable from an empty
    answer.
    """
    base = _unplaced_field_base(detail)
    if not base:
        return ""
    params = _entry_target_parameters(source)
    return base if base in params else ""


def _entry_target_parameters(source):
    """The parameter names `_entry_call` fills with the stub integer, or set().

    Read back out of the emitted PROGRAM rather than carried alongside it: the
    parameter list is a fact about the text this census built, and this file
    keeps the text (`Workload.source`) rather than a second derivation of it.

    **The parse is `_parse_item_source`, and it has to be a Mojo parse.** The
    text is not CPython's Python: `ast.parse` raises `SyntaxError` on the very
    first line of a `struct` declaration, which is the sibling defect
    `_unlowered_builtins_in` had and this file's own comment records. The
    parameter list itself is read with `formal/model.py::function_param_shape`,
    the one reader of `params`/`kwonly`/the stars, so this file spells no second
    reading of a function's signature.

    `set()` for a source that is not the harness's shape — a hand-written
    fixture, a file-level item from `formal/examples`, a text the parser could
    not read — and `set()` is the answer that leaves the refusal where it was,
    which is the direction `_refusal_class`'s docstring insists on.
    """
    import formal.model as FM
    import fire_compiler as F
    try:
        stmts = _parse_item_source(source)
    except Exception:                       # noqa: BLE001 — see the reader
        return set()
    by_name = {}
    for st in stmts:
        name = getattr(st, "name", None)
        if name and isinstance(st, F.FunctionDef):
            by_name.setdefault(name, st)
    call = _sole_returned_call(by_name.get("main"))
    if call is None:
        return set()
    target = by_name.get(call.func.name)
    if target is None:
        return set()
    shape = FM.function_param_shape(target)
    names = {n for n, _ptype in shape.fixed}
    for starred in (shape.vararg, shape.kwarg):
        if starred:
            names.add(starred)
    return names


def _sole_returned_call(fn):
    """The call a harness-shaped `main` returns, or None.

    The shape `_entry_call` writes — `def main(x): return f(x, x)` — matched
    STRUCTURALLY rather than by its text, because a `main` that computes
    something and returns it is a DIFFERENT program (a `formal/examples` item,
    whose `main` is the file's own) and matching its text would read that
    file's signature as the harness's. A docstring is the one statement a
    function of this shape may carry beside the return, so it is filtered and
    nothing else is: a `main` with two statements is not the harness's.
    """
    if fn is None:
        return None
    import fire_compiler as F
    body = []
    for st in (getattr(fn, "body", None) or []):
        value = getattr(st, "value", None)
        if isinstance(st, F.ExprStmt) and isinstance(value, F.StringLiteral):
            continue
        body.append(st)
    if len(body) != 1 or not isinstance(body[0], F.ReturnStmt):
        return None
    value = getattr(body[0], "value", None)
    if not isinstance(value, F.CallExpr) or not isinstance(value.func, F.IdentExpr):
        return None
    return value


def _unlowered_builtins_in(source):
    """The `NOT_LOWERED_BUILTINS` names `source` CALLS, sorted.

    Read off the SOURCE rather than off the refusal's message, because the
    message is a sentence about symbols and truncates its list at eight names,
    and because a census row that names the builtin it hit is a fact about the
    program the census emitted — which is in hand here and is the same text
    `_entry_call` wrote. A NAME that merely appears (`x = max` binds a local
    called `max`) is not a call, so the read is of call positions only.

    **A CALL OF A SHAPE THIS PATH LOWERS IS NOT IN THE ANSWER**, and that is
    `formal/model.py`'s `extremum_call_is_a_select` asked rather than
    re-derived: `max(n, 1)` is a compare and a select and is lowered
    (`formal/build.py`'s `_lower_builtin_extremum`), so naming `max` for a
    program that only spells it that way puts a frontier row on a builtin that
    stopped nothing. `max` is in the table because its OTHER THREE shapes still
    refuse, which is exactly the case a name-only scan cannot see — so the
    arity rule is asked from the one place that owns it, and this file keeps no
    copy. The operand half of the rewrite's guard (purity, an integer literal)
    is deliberately NOT re-implemented here: a call the census still names and
    the build did not refuse costs one row its `refused-builtin` refinement and
    nothing else, because `builtin_refusal_detail` now leads with the names
    only when the refusal itself carries a builtin marker.
    """
    try:
        stmts = _parse_item_source(source)
    except Exception:                       # noqa: BLE001 — see the reader
        return []
    import fire_compiler as F
    out = set()
    for node in _model.iter_nodes(stmts):
        if not isinstance(node, F.CallExpr):
            continue
        func = node.func
        if isinstance(func, F.IdentExpr) and func.name in NOT_LOWERED_BUILTINS:
            if _model.extremum_call_is_a_select(
                    func.name, len(getattr(node, "args", None) or []),
                    len(getattr(node, "kwargs", None) or [])):
                continue
            out.add(func.name)
    return sorted(out)


def _parse_item_source(source):
    """The statements of a program THIS TOOL wrote.

    **Mojo, not CPython's Python, and that is the whole content of this
    function.** It was `ast.parse` until 2026-10-05, and that was a silent
    under-count rather than a crash: a `struct` declaration is a `SyntaxError` on
    its first line, the caller's `except` answered `[]`, and `[]` is
    indistinguishable from "this program calls no builtin this path does not
    lower" — so `_refusal_class`'s `refused-builtin` arm could not fire on any
    item whose program declares a struct and `builtin_frontier` printed nothing
    for it. **Measured over this tree's 105-item sample: `ast.parse` could not
    read 6 of the 105, the two readers agree on all 99 it could read (0
    differences), and the class column does not move — because those 6 items call
    no builtin this path does not lower.** So the fix is a guarantee rather than
    a number: the arm was one `struct` away from mis-filing every row it exists
    for, and the census's `refused-builtin` figures were a lower bound with no
    stated floor.

    `formal/build.py::parse_module` is the reader rather than a second call into
    `fire_compiler`, because it is the one the build itself uses and it attaches
    the per-file struct census every downstream reader of the statements expects.

    The `ast` import elsewhere in this module STAYS and is still right for
    everything else in it: the WORKLOAD selector reads this repository's own
    `*.py`, which is CPython Python, and reading that with the Mojo parser would
    be the mirror-image mistake. The two never overlap — one reads the corpus,
    the other reads the program the census built out of it.
    """
    from formal.build import parse_module
    return parse_module(source, "<census-item>")


# The phrase `builtin_refusal_detail` leads a detail with, and `builtin_frontier`
# reads back.  It is a constant rather than a literal in two places because the
# two must agree exactly and nothing else checks them: the detail is TRUNCATED
# to `_first_line`'s 300 characters, so the names have to be at the FRONT of it
# to survive, and that is also what puts the frontier in front of a reader who
# opens one ledger row.
BUILTIN_DETAIL_MARK = "reads builtin(s) this path does not lower: "


def builtin_refusal_detail(names, detail):
    """WHICH builtin, and what lowering it would take, then the build's words.

    The names LEAD rather than trail because `_first_line` keeps the first 300
    characters of a detail and the link audit's own sentence is longer than
    that — an appended clause was cut off the ledger row, which is where this
    was going. The refusal's own message follows verbatim, because the census
    quotes messages as contracts elsewhere and a rewritten detail would stop
    quoting one.
    """
    if not names:
        return detail
    what = "; ".join(f"`{n}`: {NOT_LOWERED_BUILTINS[n]}" for n in names)
    return f"{BUILTIN_DETAIL_MARK}{', '.join(names)} — {what} — the build " \
           f"refused with: {detail}"


def _builtins_named_in_detail(detail):
    """The names `builtin_refusal_detail` led this detail with, or [].

    Read back out of the ledger row rather than carried in a second field,
    because a `Verdict` field is a schema change every committed ledger would
    have to grow and `builtin_frontier` only needs the names for rows this run
    classified, which is exactly the rows that carry the marker.
    """
    text = str(detail or "")
    if not text.startswith(BUILTIN_DETAIL_MARK):
        return []
    rest = text[len(BUILTIN_DETAIL_MARK):].split(" — ", 1)[0]
    return [n.strip() for n in rest.split(",") if n.strip()]


def _bound_detail(detail):
    text = str(detail or "")
    return "exceeded" in text and ("wall" in text or "CPU" in text)


# ── Reporting ────────────────────────────────────────────────────────────────
CLASS_ORDER = ["pass", "admitted", "lean-rejected", "bound-exceeded",
               "proof-emitted", "proof-refused", "proof-crash",
               "refused-builtin", "refused-harness-call", "codegen-refused",
               "refused-import", "build-crash"]

# Classes that name no CONSTRUCT: a pass, and the phase-A-only row. An item in
# one of them has nothing to disagree about — see `disagreements`.
NOT_A_CONSTRUCT = frozenset({"pass", "proof-emitted"})

# A class that is NOT a verdict on a proof, and says so where it is printed.
NOT_A_VERDICT = {
    "proof-emitted": "phase A only (--no-check): the generator wrote a proof "
                     "and nobody has asked Lean about it",
    "bound-exceeded": "run_lean killed it — not a verdict on the proof",
}


def _cause_key(v):
    """The one clause a reader ranks by: the refusal's own subject.

    Full messages stay in the ledger; the ranking is over a normalised head so
    that `... in a while-loop body` and `... in an argument position` do not
    count as two different causes when they are one.

    **A builtin refusal ranks by the BUILTIN, not by this census's own phrase.**
    The detail of such a row leads with `BUILTIN_DETAIL_MARK` — "reads
    builtin(s) this path does not lower: max, min" — so the generic rule would
    rank every one of them under a single cause whose text is this file's own
    bookkeeping, which is a cause no reader can act on. The builtin is the
    subject, and it is the subject `builtin_frontier` prints the sentence for.
    """
    if v.cls == "refused-builtin":
        names = _builtins_named_in_detail(v.detail)
        return "builtin this path does not lower: " + ", ".join(names or ["?"])
    d = v.detail
    for cut in (" (build:", " -- ", " ("):
        if cut in d:
            d = d.split(cut)[0]
    words = d.split()
    return " ".join(words[:7])


def report(results, arch_list):
    by_arch = collections.defaultdict(list)
    for v in results:
        by_arch[v.arch].append(v)
    lines = []
    for arch in arch_list:
        vs = by_arch.get(arch, [])
        counts = collections.Counter(v.cls for v in vs)
        lines.append(f"== {arch}: {len(vs)} items")
        for cls in CLASS_ORDER:
            if counts.get(cls):
                mark = ("   <- not a verdict: " + NOT_A_VERDICT[cls]
                        if cls in NOT_A_VERDICT else "")
                lines.append(f"   {cls:20s} {counts[cls]:4d}{mark}")
        proven = counts["pass"] + counts["admitted"]
        lines.append(f"   {'proved at all':20s} {proven:4d} "
                     f"({100.0 * proven / max(1, len(vs)):.1f}%)")
        replayed = sum(1 for v in vs if v.cached)
        if replayed:
            lines.append(f"   {'of which replayed':20s} {replayed:4d}  "
                         f"(a cached verdict, not a run — see the ledger's "
                         f"`cached` field)")
    lines.append("")
    lines.append("== causes, ranked over every arch")
    causes = collections.defaultdict(lambda: collections.Counter())
    for v in results:
        if v.cls in ("pass", "proof-emitted"):
            continue
        causes[_cause_key(v)][v.cls] += 1
    ranked = sorted(causes.items(), key=lambda kv: -sum(kv[1].values()))
    for cause, counts in ranked[:40]:
        n = sum(counts.values())
        detail = ", ".join(f"{c}={counts[c]}" for c in CLASS_ORDER
                           if counts.get(c))
        lines.append(f"   {n:4d}  {cause[:96]:96s} [{detail}]")
    lines.append(builtin_frontier(results))
    lines.append(disagreements(results, arch_list))
    return "\n".join(lines)


def builtin_frontier(results):
    """Which builtins this path does not lower stopped an item, and what each
    one would take — the section the class column points at.

    **It is printed from the ITEMS rather than from the table**, so it measures
    the frontier this run reached instead of restating a list: a builtin in
    `NOT_LOWERED_BUILTINS` that no item called is not in this run's frontier,
    and one that four items called is worth four times the sentence. That is the
    whole difference between a census and a table, and it is why the sentences
    live in `formal/model.py` and the COUNTS live here.
    """
    hits = collections.Counter()
    for v in results:
        if v.cls != "refused-builtin":
            continue
        for n in _builtins_named_in_detail(v.detail):
            hits[n] += 1
    if not hits:
        return ("\n== no item was refused on a builtin this path does not "
                "lower")
    out = [f"\n== the builtins that stopped an item, and what lowering each "
           f"would take ({len(hits)} of {len(NOT_LOWERED_BUILTINS)} names the "
           f"model publishes)"]
    for name, n in hits.most_common():
        out.append(f"   {('`' + name + '`'):14s} {n:3d} item(s)  "
                   f"{NOT_LOWERED_BUILTINS[name]}")
    return "\n".join(out)


def disagreements(results, arch_list):
    """The items whose two architectures refused DIFFERENT CONSTRUCTS.

    A class is not a subject. Two machines can report the same class for one
    function and mean two different things by it — measured on this tree's
    round-2 census, where one item's arm64 refusal named a module constant and
    its x86-64 refusal named a string operator two lines later, and the census's
    class column said only `codegen-refused` for both. A cross-architecture
    column is only worth reading if the cells are about the same thing, and this
    is the one place in the report that says whether they are.

    Only rows where BOTH machines REFUSED are listed, and that word is doing the
    work. An arm64 refusal beside an x86-64 `proof-emitted` is x86-64's
    documented degradation
    §6's last bullet), which is expected and is not a disagreement about a
    construct; and two `proof-emitted` rows differ in their detail because the
    two generators wrote proofs of different LENGTHS (`--no-check`'s own line
    count), which is a fact about the generators and not about a construct
    either. Listing either would be crying wolf on 46 of 78 items.
    """
    if len(arch_list) < 2:
        return ""
    a, b = arch_list[0], arch_list[1]
    by = collections.defaultdict(dict)
    for v in results:
        by[v.ident][v.arch] = v
    rows = []
    for ident, per in sorted(by.items()):
        va, vb = per.get(a), per.get(b)
        if not va or not vb or va.cls != vb.cls:
            continue
        if va.cls in NOT_A_CONSTRUCT:
            continue
        if va.detail == vb.detail:
            continue
        rows.append((ident, va, vb))
    if not rows:
        return ("\n== architectures agree on the refusal for every item that "
                "refused on both")
    out = [f"\n== {len(rows)} item(s) refused DIFFERENT CONSTRUCTS on the two "
           f"architectures (same class, different subject — see "
           f"bugs/FORMAL_the_two_backends_refuse_different_constructs_in_the_"
           f"same_function.md)"]
    for ident, va, vb in rows:
        out.append(f"   {ident}")
        out.append(f"      {a:7s} {va.cls:20s} {va.detail[:150]}")
        out.append(f"      {b:7s} {vb.cls:20s} {vb.detail[:150]}")
    return "\n".join(out)


def _run_one(job):
    """One item, in a worker. Module-level because a PROCESS pool has to pickle
    it, and a closure over `args` cannot be pickled at all.

    Every item gets its own PROCESS, which is the whole point and the reason
    this is not a thread — `_worker_pool`'s docstring is the measurement and
    the root cause.
    """
    item, arch, workdir, timeout, check = job
    os.makedirs(workdir, exist_ok=True)
    try:
        return run_item(item, arch, timeout, workdir, check=check)
    except Exception as e:                      # noqa: BLE001 — a class here
        return Verdict(item.ident, arch, "build-crash",
                       _first_line(f"{type(e).__name__}: {e}"), "harness",
                       0.0, None, 0, False)


def _worker_pool(jobs_count: int):
    """A PROCESS pool with a SPAWN context, and why neither word is optional.

    **`formal/model.py` publishes the current unit's module-level symbol table
    into a process global** — `_MODULE_SYMBOLS`, installed by
    `publish_module_symbols` — and three other tables are published the same way
    beside it. One `compile_formal` call REPLACES them, which is right for the
    case they were written for (two units compiled one after another: a dylib and
    its dependent) and wrong for two units compiled AT ONCE, because the second
    one's table is installed over the first one's while the first is still
    walking.

    Measured on this tree, phase A, arm64, 78 items, the same tree and the same
    flags with only `-j` changed: **1 of 78 verdicts differs**, and the two
    answers are about a module-level global:

    ```
    test_formal_math.py:365:combperm_source   -j 4
      'BIG_N' has no home: the module-level symbol table is empty for this unit
    test_formal_math.py:365:combperm_source   -j 1, and a direct build of the
      same emitted program, which the tool prints with --list
      'BIG_N' has storage here — it is one of the module-global slots in this
      image's `__DATA`
    ```

    `_declared_module_names` asks that table whether the unit declares anything,
    so an item that ran beside another unit's compile is told the table is empty
    and prints the wrong one of two sentences. The class COUNTS were identical
    (17 / 21 / 40), which is why this survived: the damage is to the per-item
    detail, and one of the two is what the report's `DIFFERENT CONSTRUCTS`
    section compares ACROSS ARCHITECTURES — so a thread artifact can be
    published as a two-backend disagreement.

    `spawn` rather than the platform default because `fork` copies whatever the
    parent has already imported and published, which is the same hazard with an
    extra step: a forked child would inherit the previous item's tables instead
    of starting empty.
    """
    return concurrent.futures.ProcessPoolExecutor(
        max_workers=jobs_count,
        mp_context=multiprocessing.get_context("spawn"))


def _interruptible_cancel(futures):
    """Cancel what has not started, so a SIGTERM stops the queue rather than
    the run. A no-op for the items already in flight, which is why the drain
    above is what prints the partial counts."""
    for other in futures:
        other.cancel()


def main(argv=None):
    ap = argparse.ArgumentParser(
        description=__doc__.split("\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--arch", default="both",
                    choices=["arm64", "x86_64", "both"])
    ap.add_argument("-j", "--jobs", type=int, default=2,
                    help="concurrent items, each in its own PROCESS; each one "
                         "can run a Lean proof, so this is a MEMORY decision "
                         "(one proof measured at 1.7 GB, Lean's own ceiling for "
                         "one is 6 GB). It is also the count that decides "
                         "whether two verdicts can see each other, and the "
                         "answer is no: `_worker_pool`'s docstring is the "
                         "measurement, and it is why a `-j 1` ledger and a "
                         "`-j 4` ledger are the same census")
    ap.add_argument("-t", "--timeout", type=float, default=180.0,
                    help="per-proof WALL bound in seconds (run_lean's own CPU "
                         "bound is unchanged). A breach is reported as "
                         "bound-exceeded and is not a verdict on the proof.")
    ap.add_argument("--repo", type=int, default=REPO_FUNCTION_TARGET)
    ap.add_argument("--examples", type=int, default=EXAMPLE_STRIDE_TARGET)
    ap.add_argument("--no-check", action="store_true",
                    help="PHASE A ONLY: build with prove=True and do not ask "
                         "Lean anything. Every item that reaches a proof is "
                         "reported as `proof-emitted`, which is not a verdict — "
                         "it is the mode for a run that must not start Lean at "
                         "all, and it is a strictly weaker claim than a checked "
                         "census (see the census doc §0.3)")
    ap.add_argument("--exclude-seen", action="append", default=[],
                    metavar="LEDGER",
                    help="exclude every ident a previous census's ledger "
                         "already recorded (may be repeated). This is what "
                         "makes a SECOND census a different sample rather "
                         "than a re-measurement: `bugs/sweeps/"
                         "proof_breadth_2026-10-03.jsonl` is the first "
                         "round's, and the exclusion is applied to the repo "
                         "half's round-robin as well as to the dedup")
    ap.add_argument("--admit-returns", action="store_true",
                    help="eligibility widening for a second census over a "
                         "bigger pool: a candidate is no longer excluded for "
                         "its RETURN annotation. See RETURN_ANNOTATIONS in this "
                         "file for the measurement that says why that rule "
                         "excluded 550 functions over no hazard")
    ap.add_argument("--round-offset", type=int, default=0, metavar="N",
                    help="the repo half's round-robin starts at round N — 0 is "
                         "each file's LARGEST eligible function (the sample of "
                         "the first census, and the default), 1 is each file's "
                         "second, and so on. A second census over the same tree "
                         "needs a second sample; changing the DEFAULT instead "
                         "would silently redefine the first one's numbers")
    ap.add_argument("--example-offset", type=int, default=0, metavar="N",
                    help="the same idea for `formal/examples`: the stride over "
                         "the sorted stems starts at N")
    ap.add_argument("--ledger", default=None,
                    help="append one JSON line per verdict here (default: "
                         "$TMPDIR/formal_proof_breadth.ledger.jsonl)")
    ap.add_argument("--list", action="store_true",
                    help="print the workload and exit without building")
    ap.add_argument("--show", default=None, metavar="SUBSTR",
                    help="print the emitted source of the workload items whose "
                         "identifier contains SUBSTR, and exit")
    ap.add_argument("--verbose-select", action="store_true",
                    help="report why candidates were skipped")
    args = ap.parse_args(argv)

    items = build_workload(repo=args.repo, examples=args.examples,
                           verbose=args.verbose_select,
                           round_offset=args.round_offset,
                           example_offset=args.example_offset,
                           admit_returns=args.admit_returns,
                           exclude=ledger_idents(args.exclude_seen))
    arches = ["arm64", "x86_64"] if args.arch == "both" else [args.arch]
    if args.list:
        for it in items:
            print(f"{it.ident:56s} {it.detail}")
        print(f"{len(items)} items", file=sys.stderr)
        return 0
    if args.show:
        for it in items:
            if args.show in it.ident:
                print(f"===== {it.ident} ({it.detail})")
                print(it.source)
        return 0

    ledger_path = args.ledger or os.path.join(
        tempfile.gettempdir(), "formal_proof_breadth.ledger.jsonl")
    tmp = tempfile.mkdtemp(prefix="formal_proof_breadth_")
    jobs = []
    for arch in arches:
        for i, item in enumerate(items):
            jobs.append((item, arch,
                         os.path.join(tmp, f"{arch}_{i:04d}"),
                         args.timeout, not args.no_check))
    results = []
    ledger = open(ledger_path, "a")
    ledger.write(f"# formal_proof_breadth {time.strftime('%F %T')} "
                 f"timeout={args.timeout} arches={','.join(arches)} "
                 f"check={not args.no_check} round_offset={args.round_offset} "
                 f"example_offset={args.example_offset} repo={args.repo} "
                 f"admit_returns={args.admit_returns} "
                 f"examples={args.examples}\n")

    interrupted = {"flag": False}

    def on_signal(signum, _frame):
        # The summary of what DID finish is printed from the drain, so a
        # SIGTERM costs wall time and nothing else. A census whose partial
        # numbers were not printed is a census nobody can read.
        interrupted["flag"] = True

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    started = time.monotonic()
    # `_worker_pool`, not a thread pool: the compiler publishes the current
    # unit's tables into process globals, so two items in one interpreter read
    # each other's. The measurement and the root cause are its docstring.
    ex = _worker_pool(args.jobs)
    try:
        futures = {ex.submit(_run_one, job): job for job in jobs}
        for fut in concurrent.futures.as_completed(futures):
            v = fut.result()
            results.append(v)
            ledger.write(json.dumps(v._asdict()) + "\n")
            ledger.flush()
            if v.cls != "pass":
                print(f"{v.cls:20s} {v.arch:6s} {v.ident}", flush=True)
            elif v.cached:
                # A replayed PASS is the case the `cached` field exists for: it
                # would otherwise be the only row of a run with nothing on the
                # screen, which is exactly how `either.mojo` came to be recorded
                # as covered.
                print(f"{'pass (replayed)':20s} {v.arch:6s} {v.ident} "
                      f"[wall {v.wall_s}s — a cached verdict, not a run]",
                      flush=True)
            if interrupted["flag"]:
                _interruptible_cancel(futures)
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    elapsed = time.monotonic() - started
    ledger.close()
    print()
    print(report(results, arches))
    print(f"\n{len(results)}/{len(jobs)} verdicts in {elapsed:.0f}s; "
          f"ledger {ledger_path}")
    if interrupted["flag"] or len(results) != len(jobs):
        print("CENSUS INCOMPLETE — the counts above cover only the verdicts "
              "that finished, and are not a scope.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())