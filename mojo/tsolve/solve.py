"""The fixpoint of the whole-closure type solver (bugs/focus/GIR_type_solver.md, 2.3).

`solve(prog)` fills `prog.vars`. It is a worklist over the flows: each flow
evaluates its source term and joins the result into its destination variable.
When a variable changes, the flows that read it are queued again. Flows are
processed FIFO, in creation order, so the answer is deterministic.

The solver only ever GROWS a variable (`join`), so a flow evaluated early may
see less than it will later; that is the point of re-queueing. The one
deliberate exception is `pinned` variables, which keep their annotation.

Rules (the self-hostable-code rule): plain classes, annotated fields, no closures, no
lambdas, no `re`, no tuple unpacking, no `getattr`, no generators.
"""
from __future__ import annotations

from mojo.tsolve import sty
from mojo.tsolve.summary import FILE_KIND, ClassSummary, Flow, FnSummary, Program, Term

# How many flow evaluations a solve may take per flow before it is a bug.
# The lattice is finite (`sty.cap`), so a correct fixpoint is far below this.
STEP_FACTOR = 64


class SolveError(RuntimeError):
    pass


# Monotonicity (the GIR type solver precision fix, 4.2d): every term evaluation is
# monotone in the values it reads. A variable only grows (`join` never shrinks it), so a
# term that answers `dyn` for an input that is only TRANSIENTLY `none` or `bot` can never
# take that answer back. Reading a `none` or `bot` receiver therefore gives `bot`: the
# answer waits for the real value. This is what makes the fixpoint independent of the order
# the flows are evaluated in.


class _Solver:
    def __init__(self, prog: Program):
        self.prog: Program = prog
        self.readonly: bool = False  # `eval_term`: evaluate without making flows
        self.queue: list = []       # FIFO of flow ids waiting to be evaluated
        self.head: int = 0
        self.queued: list = []      # per flow: is it in the queue?
        self.depends: dict = {}     # var -> {flow id: True} of the flows that read it
        self.cur: int = -1          # the flow being evaluated
        self.cur_reads: list = []   # the vars the current evaluation read
        self.resolved: dict = {}    # "call-site term|method key" -> True: arguments already flowed

    def enqueue(self, fid: int) -> None:
        if not self.queued[fid]:
            self.queued[fid] = True
            self.queue.append(fid)

    def add_flow(self, src: Term, dst: int) -> None:
        if self.readonly:
            return
        # The flow being evaluated created this one (a method's arguments flow to
        # the resolved method's parameters), so it inherits that flow's origin.
        origin = self.prog.flows[self.cur].origin if self.cur >= 0 else ''
        self.prog.flows.append(Flow(src, dst, origin))
        self.queued.append(False)
        self.enqueue(len(self.prog.flows) - 1)

    def read(self, var: int) -> sty.STy:
        if var < 0:
            return sty.DYN
        self.cur_reads.append(var)
        return self.prog.vars[var]

    def run(self) -> None:
        prog = self.prog
        for fid in range(len(prog.flows)):
            self.queued.append(False)
            self.enqueue(fid)
        steps = 0
        while self.head < len(self.queue):
            fid = self.queue[self.head]
            self.head += 1
            self.queued[fid] = False
            steps += 1
            if steps > STEP_FACTOR * len(prog.flows) + STEP_FACTOR:
                raise SolveError('tsolve: no fixpoint after %d evaluations' % steps)
            flow = prog.flows[fid]
            self.cur = fid
            self.cur_reads: list = []
            val = self.ev(flow.src)
            for v in self.cur_reads:
                if v not in self.depends:
                    self.depends[v] = {}
                self.depends[v][fid] = True
            dst = flow.dst
            if prog.pinned[dst] or val.kind == 'bot':
                continue
            old = self.prog.vars[dst]
            if dst in prog.kind_pinned:
                new = sty.kind_join(prog.kind_pinned[dst], old, val)
            else:
                new = sty.join(old, val)
            if not sty.same_key(new, old):
                self.prog.set_var(dst, new)
                # Typed: an untyped `.get(...)` word iterates as a file (`mojo_file_lines`), and an
                # unparametrized `dict` yields its keys as text; `dict[int, bool]` is the int-key iterator.
                readers: dict[int, bool] = self.depends.get(dst, {})
                for g in readers:
                    self.enqueue(g)

    # ── term evaluation ────────────────────────────────────────────────

    def ev(self, t: Term) -> sty.STy:
        op = t.op
        if op == 'const':
            return t.ty
        if op == 'var' or op == 'call':
            return self.read(t.var)
        if op == 'cast':
            return self.cast(t)
        if op == 'narrow':
            # A fact: `isinstance(x, C)` proves x is a C (a unique class, else dyn). A container
            # fact keeps the variable's own value when that already has the kind, since it has
            # more detail than the fact (4.2c).
            ty = t.ty
            if ty.kind == 'struct':
                return ty if self.prog.class_is_unique(ty.name) else sty.DYN
            if t.var >= 0:
                cur = self.read(t.var)
                if cur.kind == ty.kind:
                    return cur
            return ty
        if op == 'join':
            out = sty.BOT
            for a in t.args:
                v = self.ev(a)
                if v.kind == 'bot':
                    # An operand whose value is unknown: the term's value WAITS for it
                    # (4.2d). `join`'s bot identity is sound for a variable's state
                    # ("nothing arrived yet"), but an evaluated operand that is `bot`
                    # means "a value of unknown type flows here" -- joining it away
                    # answers with the other operands alone. `x // y if y else None`
                    # (no call-site evidence) then answered `none`, lowered to `void`,
                    # and an import-cycle back-edge froze that `void`: the definition
                    # was emitted returning nothing and the caller read a zero word
                    # where python prints the number (bugs/focus/GIR_type_solver.md,
                    # Status 2026-12-09). The `has_bot_return` guard (4.3) exists to
                    # refuse such an answer; absorption hid it from the guard.
                    return sty.BOT
                out = sty.arith(out, v) if t.name == 'arith' else sty.join(out, v)
            return out
        if op == 'pow':
            base = self.ev(t.args[0])
            expo = self.ev(t.args[1])
            if base.kind == 'bot' or expo.kind == 'bot':
                return sty.BOT
            # Two ints: an int, or a float for a negative exponent. Not claimed.
            return sty.FLOAT if sty.arith(base, expo).kind == 'float' else sty.DYN
        if op == 'mul':
            return mul_of(self.ev(t.args[0]), self.ev(t.args[1]))
        if op == 'cont':
            return self.cont(t)
        if op == 'elem':
            return elem_of(self.ev(t.args[0]))
        if op == 'slot':
            return slot_of(self.ev(t.args[0]), int(t.name))
        if op == 'slice':
            # A slice has its container's type; a tuple's arity changes, so it becomes the list of its slots.
            inner = self.ev(t.args[0])
            if inner.kind == 'tuple':
                return sty.cap(sty.list_of(elem_of(inner)))
            return inner
        if op == 'field':
            return self.field(t)
        if op == 'method':
            return self.method(t)
        if op == 'grow':
            return self.grow(t)
        return sty.DYN

    def cast(self, t: Term) -> sty.STy:
        """A cast helper's result (4.2h): the argument when it already has the named kind,
        else the named kind with `dyn` contents (the backend's type tells us the kind, not
        what is in it), a unique struct, or the scalar itself."""
        arg = self.ev(t.args[0])
        ty = t.ty
        if arg.kind == 'bot':
            return sty.BOT
        if ty.kind == 'struct':
            return ty if self.prog.class_is_unique(ty.name) else sty.DYN
        if ty.kind == 'list' or ty.kind == 'tuple':
            return arg if arg.kind == 'list' or arg.kind == 'tuple' else sty.list_of(sty.DYN)
        if ty.kind == 'dict':
            return arg if arg.kind == 'dict' else sty.dict_of(sty.DYN, sty.DYN)
        if ty.kind == 'set':
            return arg if arg.kind == 'set' else sty.set_of(sty.DYN)
        return ty

    def cont(self, t: Term) -> sty.STy:
        vals = []
        for a in t.args:
            # A term that evaluates to no type is `dyn` (the honest answer). The local and the test
            # also give the compiled compiler a typed value to append: `vals.append(self.ev(a))`
            # appended an erased word that `sty._sty_spell` then read `.key` from (AttributeError: key).
            _pv = self.ev(a)
            if not _pv:
                _pv = sty.DYN
            vals.append(_pv)
        if t.name == 'list':
            return sty.cap(sty.list_of(join_all(vals)))
        if t.name == 'set':
            return sty.cap(sty.set_of(join_all(vals)))
        if t.name == 'dict':
            ks = []
            vs = []
            for i in range(0, len(vals) - 1, 2):
                ks.append(vals[i])
                vs.append(vals[i + 1])
            return sty.cap(sty.dict_of(join_all(ks), join_all(vs)))
        if t.name == 'tuple':
            return sty.cap(sty.tuple_of(vals))
        return sty.DYN

    def field(self, t: Term) -> sty.STy:
        recv = self.ev(t.args[0])
        if recv.kind == 'bot' or recv.kind == 'none':
            return sty.BOT
        if recv.kind == 'struct':
            if recv.name not in self.prog.classes:
                return sty.DYN
            cs: ClassSummary = self.prog.classes[recv.name]
            if not cs.unique:
                return sty.DYN
            v: int = self.prog.find_field_var_in(cs, t.name)
            if v < 0:
                # No class declares it, but a store to it may exist (4.2f).
                if t.name in self.prog.loose:
                    return self.read(self.prog.loose[t.name])
                return sty.DYN
            return self.read(v)
        if recv.kind == 'dyn':
            # The receiver's class is unknown: the field name is unanimous over
            # every class that declares it, so join those classes' fields. A class
            # whose field type is not yet known (`bot`) makes the join wait: the
            # reader may be reading that class, and answering with the resolved
            # classes alone would drop it (the `ev` join rule).
            fname: str = t.name
            if fname not in self.prog.field_index:
                return sty.DYN
            found: list[int] = self.prog.field_index[fname]
            if not found:
                return sty.DYN
            out = sty.BOT
            for v in found:
                fv = self.read(v)
                if fv.kind == 'bot':
                    return sty.BOT
                out = sty.join(out, fv)
            return out
        return sty.DYN

    def method(self, t: Term) -> sty.STy:
        recv = self.ev(t.args[0])
        if recv.kind == 'bot' or recv.kind == 'none':
            return sty.BOT
        if recv.kind == 'struct' and recv.name == FILE_KIND:
            return builtin_method(recv, t.name, t, self)
        if recv.kind == 'struct':
            if recv.name not in self.prog.classes:
                return sty.DYN
            cs: ClassSummary = self.prog.classes[recv.name]
            if not cs.unique:
                return sty.DYN
            if not self.prog.has_method_in(cs, t.name):
                return sty.DYN
            fs: FnSummary = self.prog.find_method_in(cs, t.name)
            # The key is the CALL SITE (the term object), not the flow being evaluated: every
            # method term is also the src of a sink flow (`Program.discarded_var`), so the same
            # term can be evaluated more than once, and its arguments must flow to the resolved
            # method's params exactly once however many flows read it.
            key = str(id(t)) + '|' + str(id(fs))
            if key not in self.resolved:
                self.resolved[key] = True
                self.flow_arguments(fs, t)
            return self.read(fs.ret)
        return builtin_method(recv, t.name, t, self)

    def flow_arguments(self, fs, t: Term) -> None:
        # The receiver is `args[0]` and `self` is `params[0]`, so the arguments
        # after it start at parameter 1; a staticmethod has no receiver parameter
        # (4.2e). The names are for `kwnames`.
        terms = t.args[1:]
        targets = self.prog.param_targets(fs, self.prog.receiver_offset(fs), t.kwnames)
        for i in range(len(terms)):
            if targets[i] >= 0:
                self.add_flow(terms[i], targets[i])

    def grow(self, t: Term) -> sty.STy:
        cont = self.ev(t.args[0])
        if cont.kind == 'bot':
            return sty.BOT
        name = t.name
        if name == 'append' and cont.kind == 'list':
            x = _grown(self.ev(t.args[1]))
            return sty.cap(sty.list_of(sty.join(cont.args[0], x)))
        if name == 'add' and cont.kind == 'set':
            x = _grown(self.ev(t.args[1]))
            return sty.cap(sty.set_of(sty.join(cont.args[0], x)))
        if name == 'extend' and cont.kind in ('list', 'set'):
            x = _grown(elem_of(self.ev(t.args[1])))
            if cont.kind == 'list':
                return sty.cap(sty.list_of(sty.join(cont.args[0], x)))
            return sty.cap(sty.set_of(sty.join(cont.args[0], x)))
        if name == 'setitem' and cont.kind == 'list':
            v = _grown(self.ev(t.args[2]))
            return sty.cap(sty.list_of(sty.join(cont.args[0], v)))
        if name == 'setitem' and cont.kind == 'dict':
            k = _grown(self.ev(t.args[1]))
            v = _grown(self.ev(t.args[2]))
            return sty.cap(sty.dict_of(sty.join(cont.args[0], k), sty.join(cont.args[1], v)))
        return cont


def _grown(x: sty.STy) -> sty.STy:
    """An element flowing INTO a resolved container's element type. A `bot` value
    means "unknown type" not "no value" (the append rule, f783d429a): treat it as
    `dyn` so the element type widens rather than the unknown being joined away --
    here the container's kind and its resolved element are facts, so the answer
    cannot wait; the unknown widens them."""
    if x.kind == 'bot':
        return sty.DYN
    return x


def _repeated(t):
    """The type `t * <int>` has when `t` is a repetition operand (str / list / tuple), else None.

    A tuple repeated by an unknown factor changes arity, so -- like a join of tuples of
    different arity -- it answers the list of its joined slots, not the tuple itself."""
    if t.kind == 'str':
        return sty.STR
    if t.kind == 'list':
        return t
    if t.kind == 'tuple':
        return sty.cap(sty.list_of(join_all(t.args)))
    return None


def mul_of(l, r):
    """`l * r` (the `mul` term): repetition keeps the repeated operand's type.

    Joining the operands -- what every arithmetic operator shared -- made `text * times` a
    `dyn` (`join(str, int)`) whenever `text` was a str VARIABLE, though any value the
    expression produces is a str (the multiplier must be an int or it raises): the ERASED
    corpus rows `params/04:repeat_text` and `params/20:describe`/`wrap`. This is the
    solve-time form of the literal rule in `summarize` (`'ab' * n` is a str), moved here
    because only the solver knows a variable's kind. A determinate side decides alone (the
    other operand may still be `bot`); with no determinate side a `bot` operand waits
    (unknown joins wait), and anything else is the operands' join, numeric promotion
    included."""
    # Truthiness, not `is not None`: `_repeated`'s declined answer is the
    # bare word 0 in the compiled compiler (an `STy | None` return spelled
    # as one word), which `is not None` reads as PRESENT -- `mul_of`
    # returned that 0 as the term's type and `Solver.run` faulted reading
    # its `.kind` (q4: `return a * 2` segfaulted the self-hosted binary in
    # Solver_run). An STy is never falsy in the reference (no __bool__),
    # so truthiness is the same test there and the right one compiled.
    if r.kind == 'int' or r.kind == 'bool' or r.kind == 'bot':
        rep = _repeated(l)
        if rep:
            return rep
    if l.kind == 'int' or l.kind == 'bool' or l.kind == 'bot':
        rep = _repeated(r)
        if rep:
            return rep
    if l.kind == 'bot' or r.kind == 'bot':
        return sty.BOT
    return sty.arith(l, r)


def join_all(types: list) -> sty.STy:
    """The join of every type in `types`. A `bot` member is an unknown VALUE (not an
    empty accumulator), so the join waits for it instead of answering with the
    resolved members alone -- the same rule as the `join` term in `ev`."""
    out = sty.BOT
    for t in types:
        if sty._kind_of(t) == 'bot':
            return sty.BOT
        out = sty.join(out, t)
    return out


def elem_of(c: sty.STy) -> sty.STy:
    """The element type of a container value (a dict's element is its value).

    A `none` container gives `bot`: an item of `None` raises, so no value comes out of it
    (the GIR type solver precision fix, 4.2d). `dyn` is for a value we cannot see into."""
    if c.kind == 'bot' or c.kind == 'none':
        return sty.BOT
    if c.kind == 'list' or c.kind == 'set':
        return c.args[0]
    if c.kind == 'dict':
        return c.args[1]
    if c.kind == 'str':
        return sty.STR
    if c.kind == 'tuple':
        return join_all(c.args)
    return sty.DYN


def slot_of(c: sty.STy, i: int) -> sty.STy:
    if c.kind == 'bot' or c.kind == 'none':
        return sty.BOT
    if c.kind == 'tuple' and 0 <= i < len(c.args):
        return c.args[i]
    if c.kind == 'list':
        return c.args[0]
    return sty.DYN


_STR_TO_STR = ('strip', 'lstrip', 'rstrip', 'replace', 'lower', 'upper', 'join', 'format',
               'zfill', 'center', 'ljust', 'rjust', 'title', 'capitalize', 'swapcase',
               'casefold', 'expandtabs', 'removeprefix', 'removesuffix', 'translate')
_STR_TO_BOOL = ('startswith', 'endswith', 'isdigit', 'isalpha', 'isalnum', 'isspace',
                'isupper', 'islower')
_STR_TO_INT = ('find', 'index', 'count')
_LIST_TO_NONE = ('append', 'extend', 'insert', 'remove', 'sort', 'reverse', 'clear')
_SET_TO_NONE = ('add', 'discard', 'remove', 'clear', 'update')
_SET_TO_SELF = ('copy', 'union', 'intersection', 'difference', 'symmetric_difference')
_DICT_TO_NONE = ('update', 'clear')


def builtin_method(recv: sty.STy, name: str, t: Term, solver: _Solver) -> sty.STy:
    """The result of a method of a builtin container or string (bugs/focus/GIR_type_solver.md, 2.3)."""
    if recv.kind == 'str':
        if name in _STR_TO_STR:
            return sty.STR
        if name in _STR_TO_BOOL:
            return sty.BOOL
        if name in ('split', 'splitlines', 'rsplit'):
            return sty.list_of(sty.STR)
        if name in ('partition', 'rpartition'):
            return sty.tuple_of([sty.STR, sty.STR, sty.STR])
        if name in ('isidentifier', 'isnumeric', 'isdecimal', 'isprintable', 'isascii', 'istitle'):
            return sty.BOOL
        if name in _STR_TO_INT or name in ('rfind', 'rindex'):
            return sty.INT
        return sty.DYN
    if recv.kind == 'struct' and recv.name == FILE_KIND:
        if name in ('read', 'readline'):
            return sty.STR
        if name == 'readlines':
            return sty.list_of(sty.STR)
        if name == 'write':
            return sty.INT
        if name == 'close':
            return sty.NONE
        return sty.DYN
    if recv.kind == 'list':
        if name == 'pop':
            return recv.args[0]
        if name == 'copy':
            return recv
        if name in _LIST_TO_NONE:
            return sty.NONE
        if name in ('index', 'count'):
            return sty.INT
        return sty.DYN
    if recv.kind == 'set':
        if name == 'pop':
            return recv.args[0]
        if name in _SET_TO_SELF:
            return recv
        if name in _SET_TO_NONE:
            return sty.NONE
        return sty.DYN
    if recv.kind == 'dict':
        if name == 'get':
            # `get` answers the stored value or the default: an unknown side of
            # either makes the answer wait (the `ev` join rule) instead of the
            # unknown being joined away -- `d.get("k")` on a dict of unknown
            # contents answered `none`, i.e. `void`, for a function that returns
            # the stored value.
            val = recv.args[1]
            if val.kind == 'bot':
                return sty.BOT
            if len(t.args) >= 3:
                got = solver.ev(t.args[2])
                if got.kind == 'bot':
                    return sty.BOT
                return sty.join(val, got)
            return sty.join(val, sty.NONE)
        if name == 'pop' or name == 'setdefault':
            return recv.args[1]
        if name == 'keys':
            return sty.list_of(recv.args[0])
        if name == 'values':
            return sty.list_of(recv.args[1])
        if name == 'items':
            return sty.list_of(sty.tuple_of([recv.args[0], recv.args[1]]))
        if name == 'copy':
            return recv
        if name in _DICT_TO_NONE:
            return sty.NONE
        return sty.DYN
    return sty.DYN


def eval_term(prog: Program, t: Term) -> sty.STy:
    """The value of `t` in the solved program, read-only (no flows are made): used to
    ask what a return site evaluates to after the fixpoint."""
    s = _Solver(prog)
    s.readonly = True
    return s.ev(t)


def solve(prog: Program) -> None:
    """Fill `prog.vars` with the least solution of the flows (bugs/focus/GIR_type_solver.md, 2.3)."""
    if not prog.vars:
        return
    s = _Solver(prog)
    s.run()
