"""The whole-closure type solver (bugs/hard/GIR_type_solver.md).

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
from mojo.tsolve.summary import FnSummary, Program, Term, func_key


class Solution:
    """The answers of one solve. Built by `solve_closure` and never mutated."""

    def __init__(self, prog: Program):
        self.prog: Program = prog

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
