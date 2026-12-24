"""A Python program and the modules it imports, as the text of one file.

A program with imports is built module by module: each library is compiled for
callers nobody has seen, with the kinds its own source states. That is what a
library is for, and no help to `def ask(x): return 1 if x else 0`, whose answer
depends on a method of the caller's class, nor to a list that a loop fills,
whose room has to be a number.

Where that build refuses, or is known to miss something (`_goes_first`), the
whole program is written as one file and compiled as one. `formal/build.py` then
has every class and every call in front of it, and `formal/python_objects.py`,
which compiles only programs of one file, can take it too. A program that builds
as it did is not touched.

What the text keeps is what `import` does: a module's statements run once, where
the first import of it stands; a module variable is one variable for everybody
who names it; `from m import x` is a second name, which is the same variable
only where neither is bound again. A name keeps its spelling unless another
module uses it too.

`_Declined` where one file would not be the same program: a module that is
passed around or changed as an object, an import that is not at the top level,
an import of a name that a running module does not have yet, `globals()`.

What a class or a function says of its module goes along in comments
(`formal/object_modules.py`), which only the build in object words reads."""

import ast
import builtins
import functools
import os
import shutil
import sys
import tempfile

from formal import model as M
from formal import object_modules, python_objects

#: Names whose answer depends on which file asks.
_ASKS_THE_FILE = frozenset((
    "globals", "locals", "vars", "dir", "exec", "eval", "__import__",
    "__spec__", "__loader__", "__package__",
    "__builtins__", "__path__", "__annotations__"))
_ASKS_THE_MODULE = frozenset(("__globals__", "__dict__", "__code__"))
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_IMPORTS = (ast.Import, ast.ImportFrom)


#: The most lines of source that are compiled again. A refused program of this
#: size has taken half a minute already, and one that imports a compiler would
#: take the machine's memory.
_MOST_LINES = 10000


class _Declined(Exception):
    """One file would not be the same program: why, and at which line."""

    def __init__(self, why, node=None):
        super().__init__(why)
        self.why, self.line = why, getattr(node, "lineno", None)
        self.module = None

    def __str__(self):
        at = self.module and self.module.path and "/".join(
            self.module.path.split(os.sep)[-1:])
        if at and self.line:
            at += f", line {self.line}"
        return f"{self.why} ({at})" if at else self.why


def _said_of(method):
    """`method` of a module, whose name goes into what it declines."""
    @functools.wraps(method)
    def run(self, module, *args):
        try:
            return method(self, module, *args)
        except _Declined as e:
            e.module = e.module or module
            raise
    return run


class _Module:
    def __init__(self, name, path, main=False):
        self.name, self.path, self.main = name, path, main
        self.body, self.doc = [], None
        #: `{name: "own" | ("host", text) | ("module", m) | ("name", m, n)}`
        self.table = {}
        self.parts = {}                 # the submodules imported so far
        self.set_elsewhere = set()      # names another binding can change
        self.bound = {}                 # how often each name is bound
        self.spelling = {}
        self.uses = set()
        self.asks_its_name = False
        self.state = "new"
        self.has_bound = set()          # by the import that is running
        self.set_while_running = set()  # and imported from it by then


# --------------------------------------------------------------------- names

def _bound_in(body) -> list:
    """The names the statements of one scope bind, once per binding. A name of
    a `global` statement is not one."""
    out, other = [], set()

    def visit(n, nested=False):
        if isinstance(n, _FUNCTIONS + (ast.ClassDef,)):
            if not nested:
                out.append(n.name)
            for d in n.decorator_list:
                visit(d, nested)
            return
        if isinstance(n, ast.Lambda):
            return
        if isinstance(n, _COMPREHENSIONS):
            for c in ast.walk(n):       # only `:=` leaves a comprehension
                if isinstance(c, ast.NamedExpr):
                    out.append(c.target.id)
            return
        if isinstance(n, (ast.Global, ast.Nonlocal)):
            other.update(n.names)
        elif isinstance(n, ast.Name) and not isinstance(n.ctx, ast.Load):
            out.append(n.id)
        elif isinstance(n, _IMPORTS):
            out.extend(_binding(a) for a in n.names)
        elif isinstance(n, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) \
                and n.name:
            out.append(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            out.append(n.rest)
        for c in ast.iter_child_nodes(n):
            visit(c, nested)
    for s in body:
        visit(s)
    return [n for n in out if n not in other]


def _binding(alias) -> str:
    return alias.asname or alias.name.split(".")[0]


def _parameters(args) -> list:
    return [a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs,
                            args.vararg, args.kwarg) if a is not None]


def _globals_in(body) -> set:
    """The names of the `global` statements of this scope alone."""
    out, todo = set(), list(body)
    while todo:
        n = todo.pop()
        if isinstance(n, ast.Global):
            out.update(n.names)
        elif not isinstance(n, _FUNCTIONS + (ast.ClassDef, ast.Lambda)):
            todo.extend(ast.iter_child_nodes(n))
    return out


def _globals_set(body) -> list:
    return [n for s in body for g in ast.walk(s) if isinstance(g, ast.Global)
            for n in g.names]


# ------------------------------------------------------------------- loading

class _Program:
    def __init__(self, path):
        self.root = os.path.dirname(os.path.abspath(path))
        self.path = path
        self.modules = {}
        self.order = []                 # as their statements finish
        self.lines = 0
        #: Whether it asks for a name that the text does not have as it was.
        self.tells_names = False
        self.started = []               # what the import at hand has loaded
        self.main = _Module("__main__", path, main=True)
        self._load(self.main)

    @_said_of
    def _load(self, module):
        module.state = "loading"
        if module.path is not None:
            try:
                with open(module.path, encoding="utf-8") as f:
                    source = f.read()
                self.lines += source.count("\n")
                if self.lines > _MOST_LINES:
                    raise _Declined(f"more than {_MOST_LINES} lines")
                tree = ast.parse(source)
            except (OSError, SyntaxError, ValueError) as e:
                raise _Declined(f"a module that is not read: {e}") from None
            module.doc = _docstring(tree)
            module.body = [s for s in tree.body
                           if not (isinstance(s, ast.Expr)
                                   and isinstance(s.value, ast.Constant))]
        module.asks_its_name = not module.main and any(
            isinstance(n, ast.Name) and n.id in _SAID
            for s in module.body for n in ast.walk(s))
        module.body = _with_its_names(module)
        self._check(module)
        for i, s in enumerate(module.body):
            if isinstance(s, _IMPORTS):
                module.has_bound = set(_bound_in(module.body[:i]))
                self._note_import(module, s)
        names = _bound_in([s for s in module.body
                           if not isinstance(s, _IMPORTS)])
        module.set_elsewhere.update(_globals_set(module.body))
        for n in (*names, *_globals_set(module.body)):
            module.bound[n] = module.bound.get(n, 0) + 1
            if module.table.get(n, "own") != "own":
                if not isinstance(module.table[n], tuple) \
                        or module.table[n][0] != "name":
                    raise _Declined(f"`{n}` is a module and is bound again")
            else:
                module.table[n] = "own"
        if any(n.startswith("__") and not n.endswith("__")
               for n in module.table):
            raise _Declined(            # a class body spells it otherwise
                "a module variable that begins with two underscores")
        for s in module.body:
            if isinstance(s, _FUNCTIONS):
                continue
            for n in ast.walk(s):
                if self._is_early(module, n):
                    raise _Declined(    # an AttributeError when it runs
                        f"`{ast.unparse(n)}` is read before its module, "
                        "which is being imported, has it", n)
        module.state = "done"
        self.order.append(module)

    def _is_early(self, module, node) -> bool:
        """Whether `node` reads a variable of a running module before that has
        it."""
        of = _module_at(module, node.value, lambda _name: True) \
            if isinstance(node, ast.Attribute) else None
        return of is not None and of.state != "done" \
            and node.attr not in of.has_bound \
            and node.attr not in of.parts and node.attr not in _SAID

    def _check(self, module):
        top = {id(s) for s in module.body}
        for s in module.body:
            for n in ast.walk(s):
                if isinstance(n, _IMPORTS) and id(n) not in top and any(
                        self._path_of(m) for m in _modules_of(n, module)):
                    raise _Declined("an import that is not at the top level "
                                    "of its module", n)
                if n is s and isinstance(n, ast.Delete) and not module.main:
                    raise _Declined("a `del` of a library's variable", n)
                if isinstance(n, ast.Name) and n.id in _ASKS_THE_FILE:
                    raise _Declined(f"`{n.id}`", n)
                if isinstance(n, ast.Attribute) and n.attr in _ASKS_THE_MODULE:
                    raise _Declined(f"the attribute `{n.attr}`", n)
                if getattr(n, "type_params", None):
                    raise _Declined("type parameters", n)

    def _path_of(self, name):
        """The file of the program's own module `name`, "" for a package
        without a file, None for a module that is not the program's."""
        base = os.path.join(self.root, *name.split("."))
        own = next((p for p in (os.path.join(base, "__init__.py"),
                                base + ".py") if os.path.isfile(p)), None)
        if own is None and os.path.isdir(base):
            own = ""
        first = name.split(".")[0]
        if first in sys.stdlib_module_names:
            if own:                     # which of the two is not settled here
                raise _Declined(f"`{name}` is a module of the program and one "
                                "of the standard library")
            return None
        return own

    def _import(self, name):
        """The module `name` with the packages it is in, run by now or running
        still: the module at hand is imported by what it imports."""
        for i in range(1, name.count(".") + 2):
            part = ".".join(name.split(".")[:i])
            module = self.modules.get(part)
            if module is None:
                path = self._path_of(part)
                if path is None:
                    raise _Declined(f"no module `{part}` in the program")
                module = self.modules[part] = _Module(part, path or None)
                self.started.append(module)
                self._load(module)
            if i > 1:
                self.modules[part.rpartition(".")[0]].parts[
                    part.rpartition(".")[2]] = module
        return module

    def _note_import(self, module, s):
        """Load what `s` imports and note its names. `s._steps` is what is left
        to do for it at run time, `s._loaded` the modules it runs."""
        outer, self.started = self.started, []
        self._note_names(module, s)
        s._loaded, self.started = self.started, outer

    def _note_names(self, module, s):
        s._steps = []

        def note(name, what):
            module.bound[name] = module.bound.get(name, 0) + 1
            old = module.table.get(name, what)
            if old != what:             # a variable that holds one, then another
                if what[0] != "name" or old != "own" and old[0] != "name":
                    raise _Declined(f"`{name}` is a module and is bound again",
                                    s)
                what = "own"
            module.table[name] = what

        if isinstance(s, ast.ImportFrom) and s.module == "__future__":
            return
        for name in _modules_of(s, module):
            if self._path_of(name) is None:
                for a in s.names:
                    if a.name == "*":
                        raise _Declined(f"`from {name} import *`", s)
                    one = ast.Import([a]) if isinstance(s, ast.Import) \
                        else ast.ImportFrom(s.module, [a], s.level)
                    note(_binding(a), ("host", ast.unparse(one)))
                    s._steps.append(one)
                return
        if isinstance(s, ast.Import):
            for a in s.names:
                last = self._import(a.name)
                note(_binding(a), ("module", last if a.asname
                                   else self.modules[a.name.split(".")[0]]))
        else:
            name, names = _modules_of(s, module)[0], s.names
            source = self._import(name)
            running = source.state != "done"
            if names[0].name == "*":
                if running:
                    raise _Declined(f"`from {name} import *` of a module that "
                                    "is being imported", s)
                names = [ast.alias(n) for n in _public(source)]
            for a in names:
                if source.table.get(a.name, "own")[0] == "module":
                    what = source.table[a.name]
                elif running and a.name in source.has_bound:
                    # What it has now; `_settle_names` asks if that changes.
                    source.set_while_running.add(a.name)
                    what = ("name", source, a.name)
                elif a.name in source.table:
                    what = ("name", source, a.name)
                else:
                    what = ("module", self._import(f"{source.name}.{a.name}"))
                note(_binding(a), what)
                s._steps.append((_binding(a), what))

    # --------------------------------------------------------------- spelling

    def text(self):
        """The one file, or None for a program of one file already."""
        if len(self.order) == 1:
            return None
        if not any(_does_something(s) for s in self.main.body):
            raise _Declined(None)       # the entry stub looks at definitions
        self._note_sets()
        self._settle_names()
        self._spell()
        lines, hosts = [], set()
        self._emit(self.main, lines, hosts)
        return self._identities() + ast.unparse(ast.Module(lines, [])) + "\n"

    def _identities(self) -> str:
        return "".join(
            object_modules.line(m.spelling[name], name, m.name)
            for m in self.order if not m.main
            for name, what in m.table.items() if what == "own")

    def _note_sets(self):
        for m in self.order:
            for s in m.body:
                for n in ast.walk(s):
                    if not isinstance(n, ast.Attribute) \
                            or isinstance(n.ctx, ast.Load):
                        continue
                    of = _module_at(m, n.value, lambda _name: True)
                    if of is not None:
                        if isinstance(n.ctx, ast.Del) or n.attr in of.parts \
                                or n.attr in _SAID:
                            raise _Declined(f"`{ast.unparse(n)}` is deleted, or "
                                            "is no variable and is set", n)
                        of.set_elsewhere.add(n.attr)
                        of.table.setdefault(n.attr, "own")

    def _settle_names(self):
        """A name imported from a module is that module's variable, unless one
        of the two is bound again."""
        for m in self.order:
            m.set_elsewhere.update(n for n in m.set_while_running
                                   if m.bound.get(n, 0) > 1)
        settled = False
        while not settled:              # a name of a name of a module
            settled = True
            for m in self.order:
                for name, what in list(m.table.items()):
                    if what == "own" or what[0] != "name":
                        continue
                    _kind, source, n = what
                    if n in source.set_elsewhere or name in m.set_elsewhere \
                            or m.bound.get(name, 0) > 1:
                        m.table[name] = "own"
                    elif source.table[n][0] == "module":
                        m.table[name] = source.table[n]
                    else:
                        continue
                    settled = False

    def _spell(self):
        for m in self.order:
            for s in m.body:
                for n in ast.walk(s):
                    if isinstance(n, ast.Name):
                        m.uses.add(n.id)
                    elif isinstance(n, ast.arg):
                        m.uses.add(n.arg)
                    elif isinstance(n, (ast.Global, ast.Nonlocal)):
                        m.uses.update(n.names)
                    elif isinstance(n, _IMPORTS):
                        m.uses.update(map(_binding, n.names))
                    elif isinstance(getattr(n, "name", None), str) \
                            and not isinstance(n, ast.alias):
                        m.uses.add(n.name)
            m.uses.update(m.table)
        taken = set(vars(builtins)).union(*(m.uses for m in self.order))
        self.renamed = False
        for m in self.order:
            for name, what in m.table.items():
                if what != "own" and what[0] != "host":
                    continue
                if m.main or not self._clashes(m, name, what):
                    m.spelling[name] = name
                    continue
                new = f"{name}_of_{m.name.replace('.', '_')}"
                while new in taken:
                    new += "_"
                taken.add(new)
                m.spelling[name] = new
                self.renamed = True

    def _clashes(self, m, name, what) -> bool:
        if name in vars(builtins):
            return True
        for other in self.order:
            if other is m or name not in other.uses:
                continue
            theirs = other.table.get(name)
            if what != "own" and theirs == what:
                continue                # the same import of a host module
            if self._owner(other, name) != (m, name) \
                    or self._hidden(other, name):
                return True
        return False

    def _owner(self, m, name):
        """The module whose variable `name` of `m` is, and its name there."""
        what = m.table.get(name)
        while isinstance(what, tuple) and what[0] == "name":
            m, name = what[1:]
            what = m.table.get(name)
        return m, name

    def _hidden(self, m, name) -> bool:
        """Whether a function, a class or a comprehension of `m` has a `name`
        of its own."""
        for s in m.body:
            for n in ast.walk(s):
                if isinstance(n, ast.arg) and n.arg == name \
                        or isinstance(n, ast.Name) and n.id == name \
                        and not isinstance(n.ctx, ast.Load) \
                        or isinstance(n, _FUNCTIONS + (
                            ast.ClassDef, ast.ExceptHandler, ast.MatchAs,
                            ast.MatchStar)) and n.name == name:
                    return True
        return False

    def spelled(self, module, name):
        """The text for the module variable `name` of `module`."""
        what = module.table.get(name)
        if what is None:                # an AttributeError when it runs
            raise _Declined(f"the module `{module.name}` has no `{name}`")
        if what == "own" or what[0] == "host":
            return module.spelling[name]
        if what[0] == "name":
            return self.spelled(what[1], what[2])
        raise _Declined(f"the module `{what[1].name}` is used as a value")

    def classes(self):
        return {(m, s.name) for m in self.order if not m.main for s in m.body
                if isinstance(s, ast.ClassDef)}

    # --------------------------------------------------------------- the text

    @_said_of
    def _emit(self, module, out, hosts):
        """The statements of `module`, each import replaced by what it runs."""
        for s in module.body:
            if not isinstance(s, _IMPORTS):
                out.append(_Speller(self, module).visit(s))
                continue
            for m in s._loaded:
                self._emit(m, out, hosts)
            for step in s._steps:
                if isinstance(step, tuple):
                    name, what = step
                    if module.table[name] == "own":
                        if what[0] != "name":
                            raise _Declined(f"`{name}` is a module and is "
                                            "bound again", s)
                        out.append(ast.Assign(
                            [ast.Name(module.spelling[name], ast.Store())],
                            ast.Name(self.spelled(what[1], what[2]),
                                     ast.Load()), lineno=1))
                    continue
                old = _binding(step.names[0])
                new = module.spelling[old]
                if new != old:
                    if "." in step.names[0].name and not step.names[0].asname:
                        raise _Declined(f"`{ast.unparse(step)}`, a name that "
                                        "another module uses too", s)
                    step.names[0].asname = new
                text = ast.unparse(step)
                if text not in hosts:
                    hosts.add(text)
                    out.append(step)
        module.body = []                # it runs once


def _modules_of(s, module) -> list:
    if isinstance(s, ast.Import):
        return [a.name for a in s.names]
    if not s.level:
        return [s.module]
    if module.main or module.path is None:
        raise _Declined("a relative import in the program itself", s)
    parts = module.name.split(".")
    if os.path.basename(module.path) != "__init__.py":
        parts.pop()
    parts = parts[:len(parts) - s.level + 1]
    if not parts:
        raise _Declined("a relative import beyond the top package", s)
    return [".".join(parts + ([s.module] if s.module else []))]


def _module_at(module, node, is_global):
    """The module that an expression of `module` names, or None."""
    if isinstance(node, ast.Name) and is_global(node.id):
        what = module.table.get(node.id)
    elif isinstance(node, ast.Attribute):
        of = _module_at(module, node.value, is_global)
        if of is None:
            return None
        what = of.table.get(node.attr)
        if what is None:
            return of.parts.get(node.attr)
    else:
        return None
    return what[1] if isinstance(what, tuple) and what[0] == "module" else None


def _public(module) -> list:
    for s in module.body:
        if isinstance(s, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "__all__"
                for t in s.targets):
            try:
                return list(ast.literal_eval(s.value))
            except ValueError:
                raise _Declined("an `__all__` that is computed", s) from None
    if "__all__" in module.table:
        raise _Declined("an `__all__` that is computed")
    return [n for n in module.table if not n.startswith("_")]


def _docstring(tree):
    """`__doc__` of the module `tree` is of, which the compiler cleans."""
    first = tree.body[:1]
    if ast.get_docstring(tree, clean=False) is None:
        return None
    names = {}
    exec(compile(ast.Module(first, []), "<doc>", "exec"), names)
    return names["__doc__"]


def _said_by(module, name):
    """What `name` of `module` is, if its loader has set it."""
    if name == "__name__":
        return module.name
    if name == "__doc__":
        return module.doc
    if name == "__file__" and module.path is not None:
        return os.path.abspath(module.path)
    raise _Declined(f"`{name}` of the module `{module.name}`")


_SAID = frozenset(("__name__", "__doc__", "__file__"))


def _with_its_names(module) -> list:
    """The statements of `module` with `__name__` and the like written out, and
    the test for being the program decided."""
    class Name(ast.NodeTransformer):
        def visit_Name(self, node):
            if node.id not in _SAID:
                return node
            if not isinstance(node.ctx, ast.Load):
                raise _Declined(f"`{node.id}` is set", node)
            return ast.copy_location(ast.Constant(_said_by(module, node.id)),
                                     node)
    out = []
    for s in module.body:
        s = Name().visit(s)
        if isinstance(s, ast.If) and isinstance(s.test, ast.Compare) \
                and isinstance(s.test.left, ast.Constant) \
                and len(s.test.ops) == 1 \
                and isinstance(s.test.ops[0], ast.Eq) \
                and isinstance(s.test.comparators[0], ast.Constant):
            same = s.test.left.value == s.test.comparators[0].value
            out.extend(s.body if same else s.orelse)
        else:
            out.append(s)
    return out


def _does_something(s) -> bool:
    return not isinstance(s, _FUNCTIONS + _IMPORTS + (
        ast.ClassDef, ast.Assign, ast.AnnAssign))


class _Speller(ast.NodeTransformer):
    """One statement of a module, every module variable by its new name."""

    def __init__(self, program, module):
        self.program, self.module = program, module
        self.scopes = []                # `(kind, names bound in it, its global names)`
        self.sets = [set()]             # variables set through a module
        self.classes = program.classes()

    def visit(self, node):
        try:
            return super().visit(node)
        except _Declined as e:
            e.line = e.line or getattr(node, "lineno", None)
            raise

    # What a name is here.
    def _is_global(self, name) -> bool:
        for i, (kind, names, outer) in enumerate(reversed(self.scopes)):
            if name in outer:
                return True
            if name in names and (kind != "class" or i == 0):
                return False
        return True

    def _new(self, name):
        if not self._is_global(name) or name not in self.module.table:
            return name
        return self.program.spelled(self.module, name)

    def _module(self, node):
        return _module_at(self.module, node, self._is_global)

    def visit_Name(self, node):
        node.id = self._new(node.id)
        return node

    def visit_Attribute(self, node):
        of = self._module(node.value)
        if of is None:
            if node.attr == "__module__" or self.program.renamed \
                    and node.attr in ("__name__", "__qualname__"):
                self.program.tells_names = True
            node.value = self.visit(node.value)
            return node
        if node.attr in _SAID and isinstance(node.ctx, ast.Load):
            return ast.copy_location(ast.Constant(_said_by(of, node.attr)),
                                     node)
        new = self.program.spelled(of, node.attr)
        if not isinstance(node.ctx, ast.Load):
            self.sets[-1].add(new)
        return ast.copy_location(ast.Name(new, node.ctx), node)

    def visit_Compare(self, node):
        """Two names of modules are the same module or are not."""
        pair = [self._module(n) for n in (node.left, *node.comparators)]
        if len(pair) == 2 and None not in pair and isinstance(
                node.ops[0], (ast.Is, ast.IsNot, ast.Eq, ast.NotEq)):
            return ast.copy_location(ast.Constant(
                (pair[0] is pair[1]) == isinstance(
                    node.ops[0], (ast.Is, ast.Eq))), node)
        return self.generic_visit(node)

    def visit_Import(self, node):
        if any(self._new(_binding(a)) != _binding(a) for a in node.names):
            raise _Declined("an import inside a function of a name that "
                            "another module uses too", node)
        return node

    visit_ImportFrom = visit_Import

    def visit_Global(self, node):
        node.names = [self.program.spelled(self.module, n) for n in node.names]
        return node

    def _names(self, node):
        if isinstance(getattr(node, "name", None), str):
            node.name = self._new(node.name)
        return self.generic_visit(node)

    visit_ExceptHandler = visit_MatchAs = visit_MatchStar = _names

    def visit_MatchMapping(self, node):
        if node.rest:
            node.rest = self._new(node.rest)
        return self.generic_visit(node)

    # Scopes.
    def _all(self, nodes):
        return [self.visit(n) for n in nodes]

    def _outside(self, args):
        """What a function's head evaluates where it stands."""
        args.defaults = self._all(args.defaults)
        args.kw_defaults = [d and self.visit(d) for d in args.kw_defaults]
        for a in (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg,
                  args.kwarg):
            if a is not None and a.annotation is not None:
                a.annotation = self._annotation(a.annotation)

    def _annotation(self, node):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                inner = ast.parse(node.value, mode="eval").body
            except SyntaxError:
                raise _Declined("an annotation that is not read",
                                node) from None
            return ast.copy_location(ast.Constant(ast.unparse(
                self._annotation(inner))), node)
        return self.visit(node)

    def visit_AnnAssign(self, node):
        node.annotation = self._annotation(node.annotation)
        node.target = self.visit(node.target)
        node.value = node.value and self.visit(node.value)
        return node

    def visit_FunctionDef(self, node):
        node.decorator_list = self._all(node.decorator_list)
        self._outside(node.args)
        if node.returns is not None:
            node.returns = self._annotation(node.returns)
        node.name = self._new(node.name)
        self.scopes.append(("function", set(_parameters(node.args))
                            | set(_bound_in(node.body)),
                            _globals_in(node.body)))
        self.sets.append(set())
        node.body = self._all(node.body)
        self.scopes.pop()
        sets = self.sets.pop()
        if sets:
            node.body.insert(0, ast.Global(sorted(sets)))
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Lambda(self, node):
        self._outside(node.args)
        self.scopes.append(("function", set(_parameters(node.args)), ()))
        node.body = self.visit(node.body)
        self.scopes.pop()
        return node

    def visit_ClassDef(self, node):
        node.decorator_list = self._all(node.decorator_list)
        node.bases = self._all(node.bases)
        node.keywords = self._all(node.keywords)
        node.name = self._new(node.name)
        names = set(_bound_in(node.body))
        for s in node.body:             # `x = x` reads the module's
            if not isinstance(s, _FUNCTIONS) and any(
                    isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)
                    and n.id in names and n.id in self.module.table
                    for n in ast.walk(s)):
                raise _Declined("a class body with a name that is also a "
                                "module variable", s)
        self.scopes.append(("class", names, _globals_in(node.body)))
        self.sets.append(set())
        node.body = self._all(node.body)
        self.scopes.pop()
        if self.sets.pop():
            raise _Declined("a class body that sets a module's variable", node)
        return node

    def _comprehension(self, node):
        first = node.generators[0]
        first.iter = self.visit(first.iter)
        own = {n.id for g in node.generators for n in ast.walk(g.target)
               if isinstance(n, ast.Name)}
        self.scopes.append(("function", own, ()))
        for i, g in enumerate(node.generators):
            if i:
                g.iter = self.visit(g.iter)
            g.target = self.visit(g.target)
            g.ifs = self._all(g.ifs)
        for field in ("elt", "key", "value"):
            if getattr(node, field, None) is not None:
                setattr(node, field, self.visit(getattr(node, field)))
        self.scopes.pop()
        return node

    visit_ListComp = visit_SetComp = visit_DictComp = _comprehension
    visit_GeneratorExp = _comprehension


# ----------------------------------------------------------- what CPython shows

def _shows_a_class(program) -> bool:
    """Whether the text of a class of a library may be asked for: it has the
    name of its module in it. Asked of the modules before they are rewritten."""
    if not program.classes():
        return False
    for m in program.order:
        mine = {n for n, what in m.table.items()
                if what == "own" and (m, n) in program.classes()
                or isinstance(what, tuple) and what[0] == "name"
                and (what[1], what[2]) in program.classes()}
        for s in m.body:
            allowed = set()
            for n in ast.walk(s):
                if isinstance(n, ast.Call):
                    allowed.add(id(n.func))
                    if getattr(n.func, "id", None) in ("isinstance",
                                                       "issubclass"):
                        allowed.update(id(x) for a in n.args
                                       for x in ast.walk(a))
                elif isinstance(n, ast.Attribute):
                    allowed.add(id(n.value))
                elif isinstance(n, ast.ClassDef):
                    allowed.update(map(id, n.bases))
                elif isinstance(n, ast.Compare):
                    allowed.update(map(id, (n.left, *n.comparators)))
                elif isinstance(n, ast.Raise):
                    allowed.update(map(id, (n.exc, n.cause)))
                elif isinstance(n, ast.ExceptHandler) and n.type is not None:
                    allowed.update(id(x) for x in ast.walk(n.type))
                for field in ("annotation", "returns"):
                    if isinstance(getattr(n, field, None), ast.AST):
                        allowed.update(id(x) for x in
                                       ast.walk(getattr(n, field)))
            for n in ast.walk(s):
                if isinstance(n, ast.Call) \
                        and getattr(n.func, "id", None) == "type" \
                        and id(n) not in allowed:
                    return True
                if isinstance(n, ast.Name) and n.id in mine \
                        and isinstance(n.ctx, ast.Load) \
                        and id(n) not in allowed:
                    return True
    return False


# ------------------------------------------------------------- which build first

_ASKED = frozenset(("__bool__", "__len__", "__eq__", "__ne__", "__lt__",
                    "__le__", "__gt__", "__ge__"))


def _goes_first(program) -> bool:
    """Whether the build of module by module answers wrongly in silence: a
    library compiled alone cannot know the class of an object that it keeps in
    a variable or hands to another library, `from m import *` brings no
    declarations with it, every `__name__` is `__main__`, and what a function
    given to a library answers is a number there."""
    asks = any(isinstance(s, ast.ClassDef) and any(
        isinstance(f, _FUNCTIONS) and f.name in _ASKED for f in s.body)
        for m in program.order for s in m.body)
    if any(isinstance(s, ast.ImportFrom) and s.names[0].name == "*"
           for m in program.order for s in m.body) or any(
               m.asks_its_name for m in program.order):
        return True
    for m in program.order:             # and a module is no value
        for n in (n for s in m.body for n in ast.walk(s)):
            asked = [n.value] if isinstance(n, ast.Attribute) \
                and n.attr in _SAID else [n.left, *n.comparators] \
                if isinstance(n, ast.Compare) else ()
            if any(_module_at(m, a, lambda _name: True) for a in asked):
                return True
    for m in program.order:
        hands_on = not m.main and any(
            isinstance(w, tuple) and w[0] in ("name", "module")
            for w in m.table.values())
        if asks and hands_on:
            return True
        for f in (n for s in m.body for n in ast.walk(s)
                  if isinstance(n, _FUNCTIONS)):
            shared = set(_globals_set(f.body))
            given = set(_parameters(f.args))
            if not m.main and any(
                    isinstance(c, ast.Call)
                    and getattr(c.func, "id", None) in given
                    for c in ast.walk(f)):
                return True
            if asks and any(
                    isinstance(a, ast.Assign) and any(
                        isinstance(t, ast.Name) and t.id in shared
                        for t in a.targets) and any(
                            isinstance(x, ast.Name) and x.id in given
                            for x in ast.walk(a.value))
                    for a in ast.walk(f)):
                return True
    return False


def _raises_its_own(program) -> bool:
    """Whether a library has a class of errors. One that nobody handles ends
    the program with its name and module, which only object words write."""
    known = set(python_objects.R.EXCEPTIONS)
    for m in program.order:
        for s in m.body:
            if isinstance(s, ast.ClassDef) and any(
                    getattr(b, "id", getattr(b, "attr", None)) in known
                    for b in s.bases):
                if not m.main:
                    return True
                known.add(s.name)
    return False


class _OneFile:
    """What there is to build besides the modules: `text`, None if the program
    is one file already or cannot be; whether to build it `first`; and the
    builds it is for, `in_words` first or `only`. `why` is what stands in the
    way of one file."""

    def __init__(self, path):
        self.text, self.first, self.why = None, False, None
        self.in_words = self.only = False
        try:
            program = _Program(path)
            self.first = _goes_first(program)
            self.only = _shows_a_class(program)
            self.in_words = self.only or _raises_its_own(program)
            self.text = program.text()
        except (_Declined, RecursionError) as e:
            self.why = str(e) if e.args[0] else None
            return
        if self.text is not None:
            self.only |= program.tells_names
            self.in_words |= self.only
            self.first |= self.in_words or python_objects._goes_first(
                self.text)


def retrying_as_one(build):
    """`build`, repeated on the program as one file if it was refused, or done
    so to begin with where the build of module by module answers wrongly. A
    program of one file is `formal/python_objects.py`'s to repeat."""
    @functools.wraps(build)
    def run(source_path, output=None, *args, **kwargs):
        from formal.arm64_codegen import CodegenError       # lazy — cycle
        from formal.build import FormalBuildError
        refusals = (CodegenError, FormalBuildError)
        if args or kwargs.get("prove", True) or any(kwargs.get(k) for k in (
                "link_dylibs", "check_contracts", "loop_invariants")) \
                or not str(source_path).endswith(".py"):
            return build(source_path, output, *args, **kwargs)
        one = _OneFile(source_path)
        if one.text is None:
            try:
                return build(source_path, output, **kwargs)
            except refusals as e:
                if one.why is None:
                    raise
                raise _with_reason(e, "not one program with its modules: "
                                   + one.why) from e

        def as_it_is():
            return build(source_path, output, **kwargs)

        def of(source):
            with tempfile.TemporaryDirectory(prefix="fire_one_") as d:
                path = os.path.join(d, os.path.basename(source_path))
                with open(path, "w", encoding="utf-8") as f:
                    f.write(source)
                result = build(path, output, **kwargs)
                if output is None:
                    result["path"] = shutil.move(
                        result["path"], os.path.join(
                            os.path.dirname(os.path.abspath(source_path)),
                            os.path.basename(result["path"])))
                return result

        def in_object_words():
            source = python_objects.lowered(one.text)
            if source is None:
                raise CodegenError("not a program in object words")
            return of(source)

        def refused(refusal):
            why = python_objects.declined(one.text) if one.in_words else None
            return refusal if why is None else _with_reason(
                refusal, f"not one program in object words: {why}")

        ways = [in_object_words] * one.in_words
        if not one.only:
            ways.append(lambda: of(one.text))
        ways.insert(len(ways) if one.first else 0, as_it_is)
        again, refusal = [], None
        for i, way in enumerate(ways):
            try:
                if i == len(ways) - 1:
                    return way()
                with M.other_build() as other:
                    return way()
            except refusals as e:
                if way is as_it_is:
                    refusal = e
                if i < len(ways) - 1 and other["asked"]:
                    again.append(way)
        for way in again:
            try:
                return way()
            except refusals as e:
                if way is as_it_is:
                    refusal = e
        raise refused(refusal)
    return run


def _with_reason(refusal, why):
    """`refusal`, which a build of module by module gave, after what stood in
    the way of the build that could have done it."""
    made = type(refusal)(f"{why}. Each module by itself: {refusal}")
    vars(made).update(vars(refusal))
    return made
