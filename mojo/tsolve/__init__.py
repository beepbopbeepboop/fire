"""The whole-closure type solver (bugs/focus/GIR_type_solver.md).

`solve_closure(root_path, root_stmts, load)` summarizes the import closure of
a program, solves it once, and answers every function's return type. Nothing
here imports the backend (`mojo/backend_gimple`); the only compiler module it
uses is `fire_compiler` for the AST node classes. `lower.py` takes the backend's
`gen` as a parameter and calls only `gen._resolve_type`.
"""
from __future__ import annotations

from mojo.tsolve import lower as _lower
from mojo.tsolve import solve as _solve
from mojo.tsolve import summarize as _summarize
from mojo.tsolve import sty as _sty
from mojo.tsolve.summary import SEP, FnSummary, Program, Term, func_key


class Solution:
    """The answers of one solve. Built by `solve_closure` and never mutated."""

    def __init__(self, prog: Program):
        self.prog: Program = prog
        # name -> the ONE path defining it, for an importer-side lookup whose
        # own file is not the definer's (S4 cross-module methods): a name two
        # files define maps to a SEP sentinel, which `path_of` answers '' for,
        # so an ambiguous name is never attributed to either file.
        self._path_by_name: dict = {}
        for _k in prog.fns:
            _ks: str = _k
            _sep: int = _ks.find(SEP)
            if _sep < 0:
                continue
            _nm: str = _ks[_sep + 1:]
            _pp: str = _ks[:_sep]
            _prev: str = self._path_by_name.get(_nm, '')
            if not _prev:
                self._path_by_name[_nm] = _pp
            elif _prev != _pp:
                self._path_by_name[_nm] = SEP

    def path_of(self, name: str) -> str:
        """The path of the one closure definition named `name` (`Cls.m` or a bare
        function name), or '' when the closure defines it nowhere or in more than
        one file. An importer resolving another module's method signature knows
        its own file, not the definer's, so this is its only route to the
        definer's `(path, key)` — the method twin of the free-function snapshot,
        which names the definer's file itself (`_home_signature_ctypes`)."""
        _p: str = self._path_by_name.get(name, '')
        if _p == SEP:
            return ''
        return _p

    def knows(self, path: str, name: str) -> bool:
        """True when `name` in module `path` is a definition the closure has."""
        return func_key(path, name) in self.prog.fns

    def definition(self, path: str, name: str):
        """The FunctionDef the closure defines for `name` in `path`, or None."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None:
            return None
        return fs.node

    def is_annotated(self, path: str, name: str) -> bool:
        """True when the closure defines `name` with an annotated return (4.4)."""
        fs = self.prog.fns.get(func_key(path, name))
        return fs is not None and fs.annotated_ret

    def why_none(self, path: str, name: str) -> str:
        """Why `ret_ctype` answers None for `name` in module `path`: '' when it answers,
        else `not-defined`, `undecidable`, `annotated`, `bot` (no value reaches a return),
        `bot-return` (a return site is unknown) or `none-shape` (the source answer is
        `none`, and the return sites do not decide whether the backend spells that `void`
        or the boxed word — see `lower.none_ret_ctype`)."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None:
            return 'not-defined'
        if not fs.decidable:
            return 'undecidable'
        if fs.annotated_ret:
            return 'annotated'
        if _ret_kind(self.prog, fs) == 'bot':
            return 'bot'
        if self.has_bot_return(fs):
            return 'bot-return'
        if self._ret_kind_or_empty(path, name) == 'none' and _lower.none_ret_ctype(fs.none_shape) is None:
            return 'none-shape'
        return ''

    def has_bot_return(self, fs) -> bool:
        """True when some return site evaluates to `bot`: a value the solver knows nothing
        about leaves the function there, and joining without it would drop it (4.3)."""
        for t in fs.ret_terms:
            if _term_kind(self.prog, t) == 'bot':
                return True
        return False

    def _ret_kind_or_empty(self, path: str, name: str) -> str:
        """The kind of `ret_sty`'s answer, '' when it has none (a typed read: the compiled binary
        cannot test an STy for None, nor read `.kind` of an untyped list element)."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None or not fs.decidable or fs.annotated_ret:
            return ''
        if _ret_kind(self.prog, fs) == 'bot' or self.has_bot_return(fs):
            return ''
        return _ret_kind(self.prog, fs)

    def ret_sty(self, path: str, name: str):
        """The solved return type of `name` in module `path`, as an STy.

        None unless the function is in the closure, decidable, UNANNOTATED, and
        has an answer (a `bot` answer is no answer: nothing reached its return)."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None or not fs.decidable or fs.annotated_ret:
            return None
        if self._ret_kind_or_empty(path, name) == '':
            return None
        return _ret_var(self.prog, fs)

    def ret_ctype(self, gen, path: str, name: str):
        """The C return type for `name` in module `path`, or None (see `ret_sty`).

        A `none` answer is lowered by the SHAPE its return sites allow, not by the
        source type alone (`lower.none_ret_ctype`): `void` for a function that only
        ever falls off the end or bares a `return`, the boxed word for one whose
        `return` produces Python's `None`, and NO answer when the sites do not
        decide it. `none` is the one solved type whose C spelling is the backend's
        call rather than the lattice's, so this is the one place the `FnSummary`
        is consulted for it."""
        _k = self._ret_kind_or_empty(path, name)
        if _k == '':
            return None
        fs = self.prog.fns[func_key(path, name)]
        if _k == 'none':
            return _lower.none_ret_ctype(fs.none_shape)
        return _lower.ret_ctype(gen, _ret_var(self.prog, fs))


    # ── S4: parameters ──────────────────────────────────────────────────

    def param_count(self, path: str, name: str) -> int:
        """The number of parameters (`self` included) of `name` in module `path`, or -1
        when the closure does not define it."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None:
            return -1
        return len(fs.param_vars)

    def param_names(self, path: str, name: str) -> list:
        """The parameter names of `name` in module `path` ([] when it is not defined)."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None:
            return []
        return fs.param_names

    def param_claimable(self, path: str, name: str, i: int) -> bool:
        """True when the solver may answer parameter `i`: the function is a decidable
        definition of the closure and the parameter's type is not stated by the source
        (an annotation, `*args`, `cls`: the backend reads those from the declaration)."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None or not fs.decidable:
            return False
        if i < 0 or i >= len(fs.param_vars):
            return False
        return not fs.param_declared[i]

    def param_sty(self, path: str, name: str, i: int):
        """The solved STy of parameter `i` (call-site and default flows joined), or None
        when `param_claimable` is False or nothing reached it (`bot`)."""
        if not self.param_claimable(path, name, i):
            return None
        fs = self.prog.fns[func_key(path, name)]
        t = self.prog.vars[fs.param_vars[i]]
        if _sty._kind_of(t) == 'bot':
            return None
        return t

    def param_kind(self, path: str, name: str, i: int) -> str:
        """The STy KIND of parameter `i` (`''` when `param_sty` has no answer). The S4
        adoption reads it to leave tuple-kind parameters at the measured word: a
        runtime tuple lowers to `MojoList *`, but declaring the parameter that
        pointer changes its subscript readers to the plain element accessors
        and loses the per-slot boxed reads (`params/35`)."""
        t = self.param_sty(path, name, i)
        if t is None:
            return ''
        return _sty._kind_of(t)

    def param_ctype(self, gen, path: str, name: str, i: int) -> str:
        """The C type of parameter `i` (the half of an overload suffix `overload_suffix_for`
        hashes), or '' when the solver claims nothing (`param_sty` has no answer, or the
        value is `none`: see `lower.value_ctype`)."""
        t = self.param_sty(path, name, i)
        if t is None:
            return ''
        return _lower.value_ctype(gen, t)

    # ── S5: class layouts ───────────────────────────────────────────────

    def field_sty(self, cls: str, field: str):
        """The solved STy of field `field` of closure class `cls` (a base's field counts), or
        None when the class is unknown or ambiguous (two classes of one name), the field is
        unknown, or its type is stated by an annotation (the backend reads that one from the
        declaration), or nothing was ever stored to it."""
        if not self.prog.class_is_unique(cls):
            return None
        cs = self.prog.classes[cls]
        v: int = self.prog.find_field_var_in(cs, field)
        if v < 0:
            return None
        if self.prog.pinned[v] or v in self.prog.kind_pinned:
            return None
        t = self.prog.vars[v]
        if _sty._kind_of(t) == 'bot':
            return None
        return t

    def field_ctype(self, gen, cls: str, field: str) -> str:
        """The C type of a field of a closure class, or '' when `field_sty` has no answer."""
        t = self.field_sty(cls, field)
        if t is None:
            return ''
        return _lower.value_ctype(gen, t)

    def field_names(self, cls: str) -> list:
        """The fields of closure class `cls` (own, not bases'), in declaration order."""
        if not self.prog.class_is_unique(cls):
            return []
        cs = self.prog.classes[cls]
        out = []
        for f in cs.field_vars:
            out.append(f)
        return out

    # ── S6: locals ──────────────────────────────────────────────────────

    def local_sty(self, path: str, name: str, local: str):
        """The solved STy of local `local` in function `name` of module `path` (a method is
        `Cls.m`), or None when the function is not a decidable definition of the closure, binds
        no such local, or nothing reached it. A parameter is not a local: use `param_sty`."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None or not fs.decidable:
            return None
        if local not in fs.local_vars:
            return None
        t = self.prog.vars[fs.local_vars[local]]
        if _sty._kind_of(t) == 'bot':
            return None
        return t

    def local_kind(self, path: str, name: str, local: str) -> str:
        """The STy KIND of a local (`''` when `local_sty` has no answer). The S6 adoption reads it
        to leave tuple-kind locals at the measured word, as S4 does for parameters: a runtime
        tuple lowers to `MojoList *`, but declaring the local that pointer changes its subscript
        readers to the plain element accessors (`_lambda_param_names:_lp`, a `(pname, default)`
        pair, made the self-hosted binary read its slots wrong)."""
        t = self.local_sty(path, name, local)
        if t is None:
            return ''
        return _sty._kind_of(t)

    def local_ctype(self, gen, path: str, name: str, local: str) -> str:
        """The C type of a local, or '' when `local_sty` has no answer (see `lower.value_ctype`)."""
        t = self.local_sty(path, name, local)
        if t is None:
            return ''
        return _lower.value_ctype(gen, t)

    def local_names(self, path: str, name: str) -> list:
        """The locals `name` binds, in first-binding order ([] when it is not defined)."""
        fs = self.prog.fns.get(func_key(path, name))
        if fs is None:
            return []
        out = []
        for n in fs.local_vars:
            out.append(n)
        return out


def _ret_var(prog: Program, fs: FnSummary) -> _sty.STy:
    return prog.vars[fs.ret]


def _ret_kind(prog: Program, fs: FnSummary) -> str:
    return _sty._kind_of(prog.vars[fs.ret])


def _term_kind(prog: Program, t: Term) -> str:
    return _sty._kind_of(_solve.eval_term(prog, t))


def solve_closure(root_path: str, root_stmts: list, loader) -> Solution:
    """`loader` is an object whose `resolve(ref, importer)` returns a ModuleFile or None."""
    prog = _summarize.summarize_closure(root_path, root_stmts, loader)
    _solve.solve(prog)
    return Solution(prog)
