"""The constraint IR of the whole-closure type solver (doc/TYPE_SOLVER.md, 2.2).

A function body is summarized as FLOWS, `term -> var`: the value of the term may
reach the variable. Flows are flow-insensitive; statement order is ignored. The
only flow-sensitive rule is the `narrow` term (an `isinstance` branch).

Term ops (`Term.op`):
    const   `ty`                                   a fixed source type
    var     `var`                                  the solution of a variable
    call    `name` (FuncKey), `var` (its return)   a resolved static call
    method  `name` (method), args [recv, a1, ...], `kwnames` tails the args
    field   `name` (field), args [recv]
    elem    args [container]                       an element (dict: its value)
    slot    `name` (index as text), args [tuple]   one tuple slot
    narrow  `name` (class), `var`                  `n` inside `isinstance(n, C)`
    join    args                                   join of every argument
    mul     args [l, r]                            `l * r`: repetition keeps the repeated
                                                   operand's type, else the operands' join
    cont    `name` (list|set|dict|tuple), args     a container literal
    grow    `name` (append|add|extend|setitem),    a container's write: its new
            args [container var term, ...]         type is the flow's `dst`

`cont` and `grow` are not in the design's list; they are the two forms a
container literal and a container write take. A `list` literal is
`cont('list', elements)`, a `dict` literal `cont('dict', k0, v0, k1, v1, ...)`,
and `x.append(e)` is a `grow` flow whose `dst` is `x`'s variable. Both are
needed because the type of a container is built from its elements, not
assigned to it.
"""
from __future__ import annotations

from mojo.tsolve import sty


class Term:
    def __init__(self, op: str, ty, var: int, name: str, args: list, kwnames: list):
        self.op: str = op          # see the module docstring
        self.ty: sty.STy = ty      # `const`: an STy; else None (typed: an `object` field is an erased word in the compiled compiler)
        self.var: int = var        # `var`/`call`/`narrow`: a TVar id; else -1
        self.name: str = name      # see the module docstring; '' when unused
        self.args: list = args     # sub-terms
        self.kwnames: list = kwnames  # `method` only: keyword names of the args' tail


def const_term(ty) -> Term:
    return Term('const', ty, -1, '', [], [])


def var_term(var: int) -> Term:
    return Term('var', None, var, '', [], [])


def op_term(op: str, name: str, args: list, kwnames=None) -> Term:
    if kwnames is None:
        kwnames = []
    return Term(op, None, -1, name, args, kwnames)


class Flow:
    def __init__(self, src: Term, dst: int, origin: str):
        self.src: Term = src
        self.dst: int = dst
        self.origin: str = origin   # '<abspath>:<line>' of the statement that made it, or ''


class FnSummary:
    def __init__(self, key: str, path: str, name: str, cls: str):
        self.key: str = key        # FuncKey: path + '\x1f' + 'f' or 'Cls.m'
        self.path: str = path      # abspath of the defining module
        self.name: str = name      # the bare name ('f' or 'm')
        self.cls: str = cls        # the class of a method, else ''
        self.param_vars: list = []     # TVar per parameter (`self` included)
        self.param_names: list = []
        self.param_declared: list = []   # bool per parameter: its type is stated (an annotation, `*args`, `cls`), so the solver claims nothing for it (S4)
        self.local_vars: dict = {}       # name -> TVar of every local the body binds, `self`/params excluded (S6)
        self.ret: int = -1         # TVar of the return
        self.annotated_ret: bool = False  # the return is pinned to its annotation
        self.decidable: bool = True       # False: no answer is claimed for it
        self.ret_terms: list = []         # every term that flows into `ret` (returns and fall-off)
        self.none_shape: str = ''         # how a solved `none` return lowers (see `note_return_shape`)
        self.deco: str = ''               # '' | 'staticmethod' | 'classmethod' (4.2e)
        self.is_cast = False              # a CAST HELPER (4.2h); `cast_ty is not None` is always true self-hosted (erased None)
        self.cast_ty = sty.DYN            # the annotated return of a CAST HELPER, else unused (4.2h)
        self.node = None                  # the FunctionDef, for the backend's annotation routine (4.4)

    def note_return_shape(self, shape: str) -> None:
        """Record what ONE return site contributes to a solved `none` answer.

        `none` is a SOURCE answer ("this returns None, or nothing"), and it does
        not determine the backend's C return type: the backend emits `void` for
        a function that never produces a value (a bare `return`, falling off the
        end, or `return f()` where `f` itself is `void`) and the boxed word
        `int64_t` when a `return` produces Python's `None` (`return None` lowers
        to `0LL`). The backend decides by joining its return arms
        (`infra_infer._infer_return_type_core`), so this records the same arms:

        shape 'void'   a bare `return`, or the fall-off arm the summarizer adds
                       when a body can end without returning.
        shape 'word'   `return None` — the backend's `_quick_type(NoneLiteral)`
                       is `int64_t`, so this arm decides the word.
        shape 'other'  `return <expression>` of any other shape (`return x`,
                       `return items.sort()`, `return f()`). It evaluates to
                       `none`, but whether the backend types it `void` (an
                       identifier bound to a void call, a call to a void
                       function) or the word (a method, an identifier bound to
                       `None`) is the backend's own inference, which the
                       solver does not reproduce — so the answer is not
                       claimed once this shape is in the function.

        The arms are JOINED the way the backend joins them: `void` is the
        identity (`join_all(['void', 'int64_t'])` is the word, measured), and
        an undecided arm poisons the answer (nothing is claimed) even beside a
        word arm, because the solver has no lower bound for it."""
        old = self.none_shape
        if shape == 'other' or old == 'other':
            self.none_shape = 'other'
        elif shape == 'word' or old == 'word':
            self.none_shape = 'word'
        else:
            self.none_shape = 'void'


class ClassSummary:
    def __init__(self, name: str, path: str, bases: list):
        self.name: str = name
        self.path: str = path
        self.bases: list = bases        # base class names, as written
        self.field_vars: dict[str, int] = {}          # field name -> TVar (typed: an untyped dict stores/reads BOXED ints, and the compiled solver then indexed `vars` with a box)
        self.method_fns: dict = {}         # method name -> FnSummary
        self.unique: bool = True        # False: another class of this name exists
        self.dataclass: bool = False    # decorated `@dataclass`
        self.dc_fields: list = []       # own field names the synthesized dataclass `__init__` takes


SEP = '\x1f'

# The struct kind of a builtin file object (`open(...)`). No closure class has this name.
FILE_KIND = '<file>'


def func_key(path: str, name: str) -> str:
    """The FuncKey of a definition: the module's abspath, SEP, then 'f' or 'Cls.m'."""
    return path + SEP + name


class Program:
    """The summary of a closure, and then (after `solve`) its solution."""

    def __init__(self):
        self.vars: list = []           # STy per TVar: the solution
        self.pinned: list = []         # bool per TVar: flows into it are ignored
        self.var_names: list = []      # debugging only
        self.flows: list = []
        self.fns: dict = {}            # FuncKey -> FnSummary
        self.classes: dict = {}        # class name -> ClassSummary (first definition)
        self.field_index: dict[str, list[int]] = {}    # field name -> [TVar] over every class
        self.loose: dict[str, int] = {}          # field name -> TVar, for a field no class declares (4.2f)
        self.kind_pinned: dict = {}    # TVar -> container kind of a bare annotation (4.2g)
        self.discarded: int = -1       # TVar every method term's result joins into (-1 until first use)
        # An EXACT solve (`solve_closure(exact=True)`) also records what it did NOT see
        # flow, so its reader can tell "every value of this slot is a float" from "every
        # value the summary models is" (`exact.py` closes those holes).
        self.exact: bool = False
        self.walked: dict = {}         # id(node) -> node: each statement and call summarized
                                       # (the node is kept so that no later one reuses its id)
        self.unread_text = False       # an f-string field did not parse: a call may hide in it
        self.value_fns: dict = {}      # FuncKey -> True: a function read as a VALUE
        self.value_classes: dict = {}  # class name -> True: a class read as a VALUE
        self.value_members: dict = {}  # name -> True: `x.name` read, not called
        self.any_class_called = False  # `cls(...)`, `type(x)(...)`: an unnamed class is constructed

    def new_var(self, name: str) -> int:
        self.vars.append(sty.BOT)
        self.pinned.append(False)
        self.var_names.append(name)
        return len(self.vars) - 1

    def set_var(self, var: int, ty: sty.STy) -> None:
        """Store a variable's solution. Called through the typed `self.prog` so the store lands in the
        real list; `prog = self.prog` then `prog.vars[dst] = new` in `Solver.run` did not persist in the
        compiled compiler (the variable stayed `list[bot]` and the solver never reached a fixpoint)."""
        self.vars[var] = ty

    def pin(self, var: int, ty) -> None:
        self.vars[var] = ty
        self.pinned[var] = True

    def pin_ann(self, var: int, text, names: dict) -> None:
        """Pin `var` to an annotation: a bare container fixes only its kind (4.2g); any other
        annotation is a full pin."""
        kind = sty.bare_container_kind(text)
        if kind != '':
            self.kind_pinned[var] = kind
        else:
            self.pin(var, sty.from_annotation(text, names))

    def loose_var(self, name: str) -> int:
        """The one variable a store to a field NO class declares writes, and a read through a
        class that lacks the field reads (`gen.cache = c` in a helper, `gen.cache` elsewhere).
        Registered in field_index, so a read on an unknown receiver sees it too (4.2f)."""
        if name not in self.loose:
            var = self.new_var(name)
            self.loose[name] = var
            self.field_index.setdefault(name, []).append(var)
        return self.loose[name]

    def discarded_var(self) -> int:
        """The one variable every `method` term's result joins into, created with the term.

        A method's arg-to-param flows are made when the solver EVALUATES the term, and the
        solver only evaluates flow sources — so a call whose value goes nowhere (a bare
        expression statement, an argument of `print`) would never be evaluated and its
        arguments would never flow. Making every method term a flow source guarantees the
        evaluation; this variable is what the (otherwise discarded) result joins into. It is
        read by nothing, so its value carries no meaning — only its existence does."""
        if self.discarded < 0:
            self.discarded = self.new_var('#discarded')
        return self.discarded

    def add_flow(self, src: Term, dst: int, origin: str = '') -> None:
        self.flows.append(Flow(src, dst, origin))

    def class_is_unique(self, name: str) -> bool:
        if name not in self.classes:
            return False
        cs: ClassSummary = self.classes[name]
        return cs.unique

    def find_field_var_in(self, cs0, name: str, depth: int = 0) -> int:
        """The TVar of field `name` on class `cs0` or a base, else -1 (not None: an
        untyped None is the word 0 in the compiled compiler, which is also TVar 0, and
        `is None` against it was never true)."""
        # Typed views: `cs0` arrives as an erased word in the compiled compiler, where
        # `cs0.fields` is a dynamic getattr that misses, and an untyped `.get()` miss on
        # `self.classes` is a truthy None box, so bases are looked up by membership.
        cs: ClassSummary = cs0
        fields: dict[str, int] = cs.field_vars
        if name in fields:
            return fields[name]
        if depth > 16:
            return -1
        bases: list = cs.bases
        for b0 in bases:
            b: str = b0
            if b in self.classes:
                bc: ClassSummary = self.classes[b]
                v: int = self.find_field_var_in(bc, name, depth + 1)
                if v >= 0:
                    return v
        return -1

    def has_method_in(self, cs0, name: str, depth: int = 0) -> bool:
        """Whether method `name` is defined on class `cs0` or a base. Callers test this
        BEFORE `find_method_in`: an untyped None is erased word 0 in the self-hosted binary,
        so `find_method_in(...) is not None` cannot be trusted there."""
        cs: ClassSummary = cs0
        methods: dict = cs.method_fns
        if name in methods:
            return True
        if depth > 16:
            return False
        bases: list = cs.bases
        for b0 in bases:
            b: str = b0
            if b in self.classes:
                bc: ClassSummary = self.classes[b]
                if self.has_method_in(bc, name, depth + 1):
                    return True
        return False

    def find_method_in(self, cs0, name: str, depth: int = 0) -> FnSummary:
        """The FnSummary of method `name` on class `cs0` or a base. Only call when
        `has_method_in` is true."""
        cs: ClassSummary = cs0
        methods: dict = cs.method_fns
        if name in methods:
            return methods[name]
        bases: list = cs.bases
        for b0 in bases:
            b: str = b0
            if b in self.classes:
                bc: ClassSummary = self.classes[b]
                if self.has_method_in(bc, name, depth + 1):
                    return self.find_method_in(bc, name, depth + 1)
        return methods[name]

    def receiver_offset(self, fs: FnSummary) -> int:
        """Where a method's first ARGUMENT lands: after `self` or `cls` (1), or at parameter 0
        for a staticmethod, which has no receiver parameter (4.2e)."""
        return 0 if fs.deco == 'staticmethod' else 1

    def param_targets(self, fs: FnSummary, offset: int, names: list) -> list:
        """Where each argument of a call flows: one entry per argument term.

        `names` is '' for a positional argument and the keyword's name for a
        keyword one (or an empty list when every argument is positional).
        `offset` is 1 for a method's receiver (`self` is `params[0]`) and for
        a constructor's `__init__`, else 0. An entry is the parameter's TVar,
        or -1 when the argument has no parameter (too many, `*args`, an
        unknown keyword): such an argument is not flowed anywhere.
        """
        out = []
        pos = 0
        for i in range(len(names)):
            nm = names[i]
            idx = -1
            if nm == '':
                idx = pos + offset
                pos += 1
            else:
                idx = _param_index(fs, nm)
            var = -1
            if idx >= 0 and idx < len(fs.param_vars):
                if not fs.param_names[idx].startswith('*'):
                    var = fs.param_vars[idx]
            out.append(var)
        return out


def _param_index(fs: FnSummary, name: str) -> int:
    for i in range(len(fs.param_names)):
        if fs.param_names[i] == name:
            return i
    return -1
