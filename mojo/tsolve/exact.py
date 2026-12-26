"""An EXACT solve: which slots of a set of Python modules hold only floats.

The ordinary solve answers "what type is this, as far as the closure shows". Its readers
adopt an answer inside one translation unit, where a wrong guess is caught by the
backend's own evidence. The reader here (`mojo.middle.cross_module`) is different: it
turns `float` into the C type of a parameter, a field or a return in EVERY file that uses
it, each compiled alone, so an answer must hold for every value the program can put there.

Two things make it so. `sty.join` keeps an int beside a float apart (`num`), because a
`double` slot would print the int `3` as `3.0`. And every way a value can reach a slot
without the summary seeing it is closed here, by letting an unknown (`dyn`) flow into the
slot: a function read as a value and called through it, a call on a receiver of unknown
class, a `*args` call, an operator method, `setattr`, a base class outside the sources,
and any statement the summarizer does not model. `dyn` is the top of the lattice, so a
hole that is closed twice or closed late only ever withdraws an answer.

Rules (the self-hostable-code rule): plain classes, annotated fields, no closures, no
lambdas, no `re`, no tuple unpacking, no `getattr`, no generators.
"""
from __future__ import annotations

import fire_compiler as N
from mojo.tsolve import solve as _solve
from mojo.tsolve import sty
from mojo.tsolve import summarize as _summarize
from mojo.tsolve.summary import SEP, ClassSummary, FnSummary, Program, const_term, var_term

_REFLECTIVE_STORES = ('setattr', 'delattr', 'vars', '__dict__', '__setattr__')
_OPAQUE_CALLS = ('exec', 'eval', 'globals', 'locals')


class ExactProgram:
    """The modules, summarized, solved, and closed against unseen flows."""

    def __init__(self, root_path: str, root_stmts: list, loader):
        s = _summarize._Summarizer(root_path, root_stmts, loader, True)
        prev = sty._EXACT_NUMBERS[0]
        sty._EXACT_NUMBERS[0] = True        # an `int | float` annotation is a join as well
        try:
            s.collect()
            s.declare()
            s.summarize()
        finally:
            sty._EXACT_NUMBERS[0] = prev
        self.prog: Program = s.prog
        self.mods: dict = s.mods          # abspath -> _Mod
        self.class_list: list = s.class_list
        self.opened: dict = {}            # TVar -> True: `dyn` already flows into it
        self.aliases: dict = {}           # imported-as name -> [original names]
        self.dirty = False                # a hole was closed since the last solve
        self.all_open = False             # code the summary cannot read may store anything
        self.done: dict = {}              # 'callee|method|word method' SEP name -> True: closed
        self.fns_named: dict = {}         # name -> [FnSummary]
        self.classes_named: dict = {}     # name -> [ClassSummary]
        self.methods_named: dict = {}     # name -> [FnSummary], one per class that has it
        for key in self.prog.fns:
            fs: FnSummary = self.prog.fns[key]
            _index(self.fns_named, fs.name, fs)
        for c in self.class_list:
            cs: ClassSummary = c
            _index(self.classes_named, cs.name, cs)
            for m in cs.method_fns:
                _index(self.methods_named, m, cs.method_fns[m])

    def _once(self, what: str, name: str) -> bool:
        k = what + SEP + name
        if k in self.done:
            return False
        self.done[k] = True
        return True

    # ── closing holes ───────────────────────────────────────────────────

    def open_var(self, var: int) -> None:
        """Let an unknown value flow into `var`."""
        if var < 0 or var in self.opened:
            return
        self.opened[var] = True
        self.prog.add_flow(const_term(sty.DYN), var)
        self.dirty = True

    def open_params(self, fs: FnSummary) -> None:
        for v in fs.param_vars:
            self.open_var(v)

    def open_ctor(self, cs: ClassSummary) -> None:
        if self.prog.has_method_in(cs, '__init__'):
            self.open_params(self.prog.find_method_in(cs, '__init__'))

    def open_method(self, name: str, ret: bool) -> None:
        """An unseen call of method `name` of some class. With `ret`, it goes through the
        runtime's word-returning call, so the method may not return a C `double`."""
        if name not in self.methods_named or not self._once('word method' if ret else 'method', name):
            return
        for m in self.methods_named[name]:
            fs: FnSummary = m
            self.open_params(fs)
            if ret:
                self.open_var(fs.ret)

    def open_callee(self, name: str) -> None:
        """An unseen call of whatever `name` names: a function, a class or a method."""
        if not self._once('callee', name):
            return
        names = [name]
        for a in self.aliases.get(name, []):
            names.append(a)
        for nm in names:
            for f in self.fns_named.get(nm, []):
                fs: FnSummary = f
                self.open_params(fs)
            for c in self.classes_named.get(nm, []):
                cs: ClassSummary = c
                self.open_ctor(cs)

    def open_field(self, name: str) -> None:
        for v in self.prog.field_index.get(name, []):
            self.open_var(v)
        for path in self.mods:
            b = self.mods[path].top_names.get(name)
            if b is not None and b.kind == 'var':
                self.open_var(b.var)

    def open_all_ctors(self) -> None:
        if self._once('all', 'constructors'):
            for c in self.class_list:
                self.open_ctor(c)

    # ── finding them ────────────────────────────────────────────────────

    def link_hierarchies(self) -> None:
        """A field two related classes both store, and a method one of them overrides, are
        one slot to the code that uses them (`self` in a base method may be the subclass)."""
        for c in self.class_list:
            cs: ClassSummary = c
            for b in self._bases_of(cs, 0):
                bc: ClassSummary = b
                for f in cs.field_vars:
                    if f in bc.field_vars:
                        self._same(cs.field_vars[f], bc.field_vars[f])
                for m in cs.method_fns:
                    if m == '__init__' or m not in bc.method_fns:
                        continue
                    sf: FnSummary = cs.method_fns[m]
                    bf: FnSummary = bc.method_fns[m]
                    self._same(sf.ret, bf.ret)
                    for i in range(len(sf.param_vars)):
                        if i < len(bf.param_vars):
                            self._same(sf.param_vars[i], bf.param_vars[i])
                        else:
                            self.open_var(sf.param_vars[i])

    def _same(self, a: int, b: int) -> None:
        self.prog.add_flow(var_term(a), b)
        self.prog.add_flow(var_term(b), a)

    def _bases_of(self, cs: ClassSummary, depth: int) -> list:
        out: list = []
        if depth > 16:
            return out
        for b in cs.bases:
            if b in self.prog.classes:
                bc: ClassSummary = self.prog.classes[b]
                out.append(bc)
                for up in self._bases_of(bc, depth + 1):
                    out.append(up)
        return out

    def scan_modules(self) -> None:
        for path in self.mods:
            for st in self.mods[path].stmts:
                if isinstance(st, N.StructDef):
                    self._scan_class(st)
            self._scan_nodes(_nodes_of(self.mods[path].stmts))
            if self.all_open:
                return
        for key in self.prog.value_fns:
            self.open_params(self.prog.fns[key])
        for name in self.prog.value_classes:
            if name in self.prog.classes:
                self.open_ctor(self.prog.classes[name])
        for name in self.prog.value_members:
            self.open_method(name, True)
        if self.prog.any_class_called:
            self.open_all_ctors()
        if self.prog.unread_text:
            self.all_open = True

    def _scan_class(self, node) -> None:
        st: N.StructDef = N._as_structdef_node(node)
        foreign = bool(st.keywords)
        try:
            import ast_rewriter as _ar
            for d in (st.decorators or []):
                if _ar._decorator_name(d) != 'dataclass':
                    foreign = True
        except Exception:
            foreign = bool(st.decorators)
        for b in st.bases:
            if b != 'object' and b not in self.prog.classes:
                foreign = True
        for f in st.fields:
            # A class attribute is the value a read finds before the first store.
            # An annotated declaration's default is a modelled value flowing into the
            # field (summarize._summarize_class_fields), not an unknown.
            if isinstance(f, N.AssignStmt) and isinstance(f.target, N.IdentExpr):
                if not f.type_ann:
                    self.open_field(f.target.name)
            elif isinstance(f, N.VarDecl) and f.value is not None and not f.type_ann:
                self.open_field(f.name)
        for c in self.classes_named.get(st.name, []):
            cs: ClassSummary = c
            for m in cs.method_fns:
                fs: FnSummary = cs.method_fns[m]
                dunder = m.startswith('__') and m.endswith('__')
                if foreign or (dunder and m != '__init__'):
                    self.open_params(fs)
                if dunder:
                    self.open_var(fs.ret)   # the runtime calls it and reads a word
            if foreign:
                for f in cs.field_vars:
                    self.open_var(cs.field_vars[f])

    def _scan_nodes(self, nodes: list) -> None:
        walked = self.prog.walked
        for n in nodes:
            if isinstance(n, N.FromImportStmt):
                for pair in n.names:
                    if pair[1]:
                        self.aliases.setdefault(pair[1], []).append(pair[0])
        for n in nodes:
            if isinstance(n, N.CallExpr):
                self._scan_call(n, id(n) in walked)
            elif isinstance(n, N.IdentExpr):
                if n.name in _REFLECTIVE_STORES:
                    self._open_all_fields()
                elif n.name in _OPAQUE_CALLS:
                    self.all_open = True
                    return
            elif isinstance(n, N.MemberExpr):
                if n.member in _REFLECTIVE_STORES:
                    self._open_all_fields()
            elif isinstance(n, (N.AssignStmt, N.AugAssignStmt)):
                if id(n) not in walked:
                    self._open_stores(n.target)
            elif isinstance(n, N.MultiAssignStmt):
                if id(n) not in walked:
                    for t in n.targets:
                        self._open_stores(t)

    def _scan_call(self, n: N.CallExpr, seen: bool) -> None:
        func = n.func
        if isinstance(func, N.IdentExpr) and func.name == 'getattr' and len(n.args) >= 2:
            if isinstance(n.args[1], N.StringLiteral):
                self.open_method(n.args[1].value, True)
            elif self._once('all', 'methods'):
                for m in self.methods_named:
                    self.open_method(m, True)
        if seen:
            return
        if isinstance(func, N.IdentExpr):
            self.open_callee(func.name)
        elif isinstance(func, N.MemberExpr):
            self.open_callee(func.member)
            self.open_method(func.member, False)
            if func.member == '__init__':
                self.open_all_ctors()

    def _open_stores(self, target) -> None:
        for t in _nodes_of(target):
            if isinstance(t, N.MemberExpr):
                self.open_field(t.member)

    def _open_all_fields(self) -> None:
        if self._once('all', 'fields'):
            for name in self.prog.field_index:
                self.open_field(name)

    def open_unknown_receivers(self) -> None:
        """A method called on a value of unknown class may be any class's method of that
        name, and the solver flowed its arguments to none of them."""
        for f in list(self.prog.flows):
            if f.src.op != 'method':
                continue
            recv = sty._kind_of(_solve.eval_term(self.prog, f.src.args[0]))
            if recv in ('dyn', 'bot', 'func'):
                self.open_method(f.src.name, True)

    def solve(self) -> None:
        self.link_hierarchies()
        self.scan_modules()
        if self.all_open:
            return
        for name in self.prog.loose:
            self.open_field(name)
        prev = sty._EXACT_NUMBERS[0]
        sty._EXACT_NUMBERS[0] = True
        try:
            self.dirty = True
            while self.dirty:
                self.dirty = False
                _solve.solve(self.prog)
                self.open_unknown_receivers()
        finally:
            sty._EXACT_NUMBERS[0] = prev

    # ── answers ─────────────────────────────────────────────────────────

    def param_kinds(self, fs: FnSummary) -> dict:
        """{parameter: 'float' | 'num'} of the parameters that hold numbers. One annotated
        `float` is listed: a call through a value must know it as well."""
        out: dict = {}
        if self.all_open or not fs.decidable:
            return out
        for i in range(len(fs.param_vars)):
            k = self.number_kind(fs.param_vars[i])
            if k != '':
                out[fs.param_names[i]] = k
        return out

    def ret_kind(self, fs: FnSummary) -> str:
        """'float' | 'num' | 'list' | 'tuple' | 'dict' | 'set' when every return is that
        kind of value, else ''."""
        if self.all_open or not fs.decidable:
            return ''
        prev = sty._EXACT_NUMBERS[0]
        sty._EXACT_NUMBERS[0] = True
        try:
            for t in fs.ret_terms:
                if sty._kind_of(_solve.eval_term(self.prog, t)) == 'bot':
                    return ''
        finally:
            sty._EXACT_NUMBERS[0] = prev
        k = sty._kind_of(self.prog.vars[fs.ret])
        if k == 'list' or k == 'tuple' or k == 'dict' or k == 'set':
            return k
        return self.number_kind(fs.ret)

    def field_kinds(self, cs: ClassSummary) -> dict:
        out: dict = {}
        if self.all_open or not cs.unique:
            return out
        for f in cs.field_vars:
            k = self.number_kind(cs.field_vars[f])
            if k != '':
                out[f] = k
        return out

    def number_locals(self, fs: FnSummary) -> list:
        """The unannotated locals of `fs` that hold an int at one time and a float at another."""
        out: list = []
        if self.all_open or not fs.decidable:
            return out
        for name in fs.local_vars:
            if self.number_kind(fs.local_vars[name]) == 'num':
                out.append(name)
        return out

    def number_globals(self, path: str) -> list:
        """The module variables of `path` that hold an int at one time and a float at another."""
        out: list = []
        if self.all_open:
            return out
        tops: dict = self.mods[path].top_names
        for name in tops:
            if tops[name].kind == 'var' and self.number_kind(tops[name].var) == 'num':
                out.append(name)
        return out

    def number_kind(self, var: int) -> str:
        k = sty._kind_of(self.prog.vars[var])
        return k if k == 'float' or k == 'num' else ''


def _index(table: dict, name: str, item) -> None:
    if name not in table:
        table[name] = []
    table[name].append(item)


def _nodes_of(node) -> list:
    import mojo.middle.exprtypes as _ex
    out: list = []
    _ex._walk_ast_into(node, out)
    return out


def solve_exact(root_path: str, root_stmts: list, loader) -> ExactProgram:
    """`loader` as for `solve_closure`."""
    p = ExactProgram(root_path, root_stmts, loader)
    p.solve()
    return p
