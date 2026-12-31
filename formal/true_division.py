"""CPython's `/` in a `.py` unit: the quotient is a `float`, whatever divides.

A formal value is one 64-bit word and an integer's word and a double's word are
different things, so an operation has to know which it is given. `a / b` over two
integers is where that starts to matter in ordinary Python: its operands are
integers and its answer is not, and from there the answer travels through
assignments, parameters, returns, fields and containers.

So this is ONE inference over the whole unit, made here, and one rewrite of the
AST both backends compile, made from it in `formal/number_rewrite.py`:

  * a name that is an `int` on one path and `None` on another holds a tagged
    word too, with no float anywhere: `None` is the word 0, so a stored `0`
    would otherwise answer `x is None` as `None` would. The same word
    (`formal/number_words.py`) tells the two apart;

  * `int / int` becomes a call to `_fire_int_truediv`, which gives the correctly
    rounded quotient. Converting both operands first is right only while both
    are exact, up to 2**53; past it the helper divides in integers. Two literals
    are divided at build time;
  * a mixed `+`, `-`, `*` or `/` converts its integer operand with
    `Float64(n)`. That is what CPython's `float.__add__` and its siblings do, at
    every magnitude: they round the integer to the nearest double first;
  * a comparison of the two is exact in Python, so it is made against zero by
    `_fire_float_vs_int`: rounding keeps the order of two numbers that differ
    after it, and two that do not are compared as integers;
  * a value known to be a `float` says so where the emitters read a kind: in the
    parameter and return annotations, and through `_fire_float_word` (which
    returns its argument) at a read whose kind they could not see;
  * a name, result or element that is a `float` on one path and something else
    on another holds a word that says which (`formal/number_words.py`), so an
    integer in it stays exact and `print` writes what CPython writes.

The types come from every binding and every call the unit makes. An annotation
is only a hint in Python, so in a program it is used where the calls do not say.
A word nothing states the type of is an integer, as it always was on this path.

**A library is called with bare words**, by units compiled before or after it and
by `.mojo` ones, so its parameters are the integers they were. A Python caller
hands a float over as the integer it equals, and stops if it equals none; `_Abi`
tells that caller what each result, field and element is.

A `.mojo` unit is not touched. Its `Int` is `Scalar[DType.int]`, whose
`__truediv__` is `pop.div` and yields an `Int` (`std/simd.mojo`), so `9 / 2` is
4 there and the host modules rely on that.
"""

import builtins
import copy

import fire_compiler as F

from formal import model as M
from formal import module_variables as MV
from formal import number_words as NW

#: The callees this rewrite introduces: names of the image, never a capture.
INTRODUCED = NW.NAMES | {"Float64"}
EITHER = "_fire_num_of_either"

INT, FLOAT, STR, NONE, TOP = "int", "float", "str", "none", "top"
#: Told from an integer only by a `_Unit` made with `every`: its word is one.
BOOL = "bool"
#: One character of a string, whose word is the byte it is.
CHARACTER = "character"
#: A `bytes`, whose word is a `str`'s and whose elements are integers. The
#: atom that tells the two apart per value: the inference used to answer the
#: question from whether the whole unit named `bytes` anywhere, and one
#: literal far away turned every character of a string into the integer its
#: word is.
BYTES = "bytes"
_I, _FL, _S, _N, _T, _B, _C, _BY = (frozenset({a}) for a in (
    INT, FLOAT, STR, NONE, TOP, BOOL, CHARACTER, BYTES))
_EMPTY = frozenset()

_INT_ANN = frozenset(
    n for n, (_w, signed) in M.SCALAR_TYPE_WIDTHS.items()
    if signed is not None and n not in ("Float64", "Float32")
) | {"int", "Int", "bool", "Bool"}
_ARITH = ("+", "-", "*", "/")
_BOOL_ANN = frozenset({"bool", "Bool"})
_COMPARE = ("==", "!=", "<", "<=", ">", ">=", "is", "is not", "in", "not in")
#: The comparison that says the same with its operands exchanged.
_MIRROR = {"==": "==", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}
_DUNDER = {"+": "add", "-": "sub", "*": "mul", "/": "truediv",
           "//": "floordiv", "%": "mod", "**": "pow", "&": "and", "|": "or",
           "^": "xor", "<<": "lshift", ">>": "rshift", "@": "matmul",
           "==": "eq", "!=": "ne", "<": "lt", "<=": "le", ">": "gt",
           ">=": "ge"}

#: Builtins that answer an integer, whatever they are given.
_INT_BUILTINS = frozenset({"int", "len", "ord", "hash", "id", "bool",
                           "isinstance", "issubclass", "callable", "any",
                           "all", "hasattr"})
#: …and those of them that answer a bool.
_BOOL_BUILTINS = frozenset({"bool", "isinstance", "issubclass", "callable",
                            "any", "all", "hasattr"})
_STR_BUILTINS = frozenset({"str", "repr", "chr", "hex", "bin", "oct", "input",
                           "ascii", "format", "String", M.FORMAT_FIELD_CALL})
_BOXES = frozenset({"list", "tuple", "set", "frozenset", "sorted", "reversed",
                    "iter"})
#: Builtins that read a container of floats without comparing its words.
_BOX_TAKERS = frozenset({"len", "enumerate", "zip", "reversed", "list",
                         "tuple", "isinstance", "iter"})
_STR_TO_INT = frozenset({"find", "rfind", "index", "rindex", "count",
                         "startswith", "endswith", "isdigit", "isalpha",
                         "isalnum", "isspace", "isupper", "islower",
                         "isidentifier", "isnumeric", "isdecimal"})
_STR_TO_NUMBER = frozenset({"find", "rfind", "index", "rindex", "count"})
_STR_TO_BOX = frozenset({"split", "rsplit", "splitlines", "partition",
                         "rpartition"})
_SCOPES = (F.FunctionDef, F.LambdaExpr, F.Comprehension)


def _refuse(why: str):
    from formal.arm64_codegen import CodegenError      # lazy — cycle
    raise CodegenError(why)


def _spell(node) -> str:
    try:
        return M.spelled(node)
    except Exception:                               # a node with no spelling
        return type(node).__name__


def _at(node, cls, **fields):
    return cls(line=getattr(node, "line", 0), col=getattr(node, "col", 0),
               **fields)


RAW, DOUBLE, TAGGED = "raw", "double", "tagged"


def scalars(types):
    """`types` without the atoms only `_Abi` reads."""
    return frozenset(a for a in types
                     if not (isinstance(a, tuple) and a[0] == "par"))


def _tagged_none(types) -> bool:
    """Whether `types` is `None` beside an int-like word, so the two need a
    word that says which (`formal/number_words.py`). A pointer beside `None`
    does not: the null pointer is the only zero an address can be."""
    types = scalars(types)
    return NONE in types and bool(types - _N) and types - _N <= _I


def rep(types) -> str:
    """Which kind of word holds a value of `types`: `formal/number_rewrite.py`."""
    types = scalars(types)
    if FLOAT not in types:
        return TAGGED if _tagged_none(types) else RAW
    return DOUBLE if types == _FL else TAGGED


def _is_node(x) -> bool:
    return hasattr(x, "__dataclass_fields__")


def _words(types) -> str:
    names = {INT: "an int", FLOAT: "a float", STR: "a str", NONE: "None",
             BYTES: "a bytes"}
    out = [names[a] for a in (INT, FLOAT, STR, NONE, BYTES) if a in types]
    if any(isinstance(a, tuple) for a in types):
        out.append("an object")
    if TOP in types:
        out.append("something the source does not state")
    return " and ".join(out) or "nothing this unit ever stores"


#: What `spelled_out`, `text_values` and `list_methods` add to a unit, for its
#: own calls.
_CALLED_HERE = ("_fire_found_", "_fire_list_", "_fire_say_")


def is_helper(name) -> bool:
    return name in NW.NAMES


def _float_members(st) -> list:
    """The fields and methods another unit's class declares to be floats."""
    return [*_abi_of(st).fields] + [
        f.name for f in st.fields
        if getattr(f, "type_ann", None) == "Float64"
        and getattr(f, "name", None)] + [
        m.name for m in M.struct_methods(st) if m.return_type == "Float64"]


class _Box:
    """The elements of one container display, constructor or iterator."""

    __slots__ = ("elem", "key", "items", "native")

    def __init__(self):
        self.elem, self.key, self.items = _EMPTY, _EMPTY, None
        #: Set for a container made by code whose element words this rewrite
        #: does not choose: the words it has.
        self.native = None

    def words(self):
        return rep(self.elem), rep(self.key), [rep(i) for i in self.items or ()]


class _Scope:
    __slots__ = ("node", "parent", "names", "globals", "nonlocals", "owner")

    def __init__(self, node, parent, owner=None):
        self.node, self.parent, self.owner = node, parent, owner
        self.names, self.globals, self.nonlocals = set(), set(), set()


class _Watched(dict):
    """What the inference knows, with which part of the unit read each entry."""

    def __init__(self):
        super().__init__()
        self.reader, self.readers = None, {}

    def _read(self, key):
        held = self.readers.get(key)
        if held is None:
            held = self.readers[key] = set()
        held.add(self.reader)

    def get(self, key, default=None):
        self._read(key)
        return super().get(key, default)

    def __getitem__(self, key):
        self._read(key)
        return super().__getitem__(key)


def _literal_truth(node):
    """Whether CPython takes a literal expression as true; None if it is not
    one this reads."""
    if node is None:
        return None
    if M.is_none_expr(node):
        return False
    if isinstance(node, F.BoolLiteral):
        return bool(node.value)
    if isinstance(node, F.IntLiteral):
        try:
            return int(node.value) != 0
        except (TypeError, ValueError):
            return None
    if isinstance(node, F.FloatLiteral):
        try:
            return float(node.value) != 0.0
        except (TypeError, ValueError):
            return None
    if isinstance(node, F.StringLiteral):
        return bool(node.value)
    if isinstance(node, F.UnaryOp) and node.op == "not":
        inner = _literal_truth(node.operand)
        return None if inner is None else not inner
    if isinstance(node, F.UnaryOp) and node.op in ("+", "-"):
        inner = _literal_truth(node.operand)
        if inner is None or isinstance(node.operand, F.StringLiteral) \
                or isinstance(node.operand, F.BoolLiteral):
            return None
        return inner
    value = M.fold_literal_expr(node)
    return None if value is None else bool(value)


class _Unit:
    """The inference. A type is a set of atoms: the scalars above,
    `("box", id)`, `("obj", class)`, `("cls", class)` and `("fn", id)`.
    Sets only grow, so the walk is repeated until none does."""

    def __init__(self, stmts, library, imported, modules, module_functions,
                 foreign_structs=(), probe=False, python=True, every=False):
        self.stmts, self.library = stmts, library
        #: Ask another unit about each container, and not only those with a
        #: float in them, and tell a bool and a character of a string from the
        #: integers their words are. A `bytes` is told from a `str` per value,
        #: by its own atom: a byte of a `bytes` is an integer, and
        #: `_subscript` and `_elements` answer that from the receiver's atom,
        #: so a character of a string is one here even where the unit has
        #: `bytes` too.
        self.every = every
        self.truth = _B if every else _I
        self.character = _S if not every else _C
        #: False for a `.mojo` unit, whose own `/` divides integers as integers.
        self.python = python
        #: Each opened parameter also carries an atom of its own, so that what
        #: is made of it, and what prints it, can be told (`_Abi`).
        self.probe = probe
        #: The functions a call or an operator may reach: `{site: {id: bound}}`.
        self.sites: dict = {}
        self.site = None
        #: Which container each box is: "list", "tuple", "set" or "dict".
        self.shapes: dict = {}
        #: Containers whose elements are copied into one another word for word.
        self.groups: set = set()
        #: Parameters a caller outside this unit fills with a bare word.
        self.raw: set = set()
        #: What a `.mojo` unit declares to be a `Float64`.
        self.doubles: set = set()
        #: Parameters a call in this unit hands a float.
        self.passed: set = set()
        #: What is printed or asked its type (`probe` only).
        self.shown: set = set()
        #: Calls of another unit whose integer may have been a float in Python.
        self.either: set = set()
        #: …and the fields of the other unit's classes that were given a float.
        self.either_fields: set = set()
        #: `{id(call): the function of another unit it reaches}`.
        self.reached: dict = {}
        self.foreign: dict = {}
        self.foreign_floats: set = set()        # fields and methods, by name
        #: A call into a rewritten unit answers `None` or an int, whose word
        #: says which.
        self.foreign_none = False
        for st in foreign_structs or ():
            self.foreign[st.name] = st
            self.foreign_floats.update(_float_members(st))
        self.imported = imported or {}
        self.modules = modules
        self.module_functions = module_functions or {}
        self.functions: dict = {}
        self.structs: dict = {}
        self.methods: dict = {}
        self.defs: dict = {}
        self.boxes = _Watched()
        self.vars = _Watched()
        #: The parts of the unit that read what has changed since their walk.
        self.stale: set = set()
        self.types: dict = {}
        self.scopes: dict = {}
        self.module = _Scope(None, None)
        self.called: set = set()
        self.opened: set = set()
        #: The atoms code this unit cannot see has been handed.
        self.escaped: set = set()
        #: `{(id of a scope, name): the function defined there}`.
        self.inner: dict = {}
        self.changed = False
        self.foreign_float = False
        self.temporaries = 0
        self._declare(stmts, self.module, None)
        if not python:
            self._state()
        if library:
            outer = {id(s) for s in stmts} | {
                id(m) for st in self.structs.values()
                for m in M.struct_methods(st)}
            for fid, fn in self.defs.items():
                if fid in outer:
                    self._open(fid, fn)
        self._solve()
        # What nothing in the program calls never runs with a value of its own;
        # an entry function is handed integers by the startup stub.
        for fid, fn in self.defs.items():
            if fid not in self.called:
                for name, ann in self._params(fn):
                    if not self.vars.get((fid, name)):
                        self._join((fid, name), self._annotation(ann) or (
                            _I if self.python or not ann else _T))
        self._solve()

    # ── declarations ──

    def _declare(self, body, scope, owner):
        """Collect each scope's own names, without entering nested scopes."""
        for node in self._own(body):
            if isinstance(node, F.FunctionDef):
                scope.names.add(node.name)
                self._function(node, scope, None)
                if scope is self.module:
                    self.functions[node.name] = id(node)
            elif isinstance(node, F.StructDef):
                scope.names.add(node.name)
                self.structs[node.name] = node
                inner = _Scope(node, scope)
                self._declare([m.param_defaults
                               for m in M.struct_methods(node)], scope, None)
                for m in M.struct_methods(node):
                    self._function(m, scope, node)
                    self.methods.setdefault(m.name, []).append(id(m))
                self._declare([getattr(f, "value", None)
                               for f in node.fields], inner, None)
                self.scopes[id(node)] = inner
            elif isinstance(node, F.LambdaExpr):
                self._function(node, scope, owner)
            elif isinstance(node, F.Comprehension):
                inner = _Scope(node, scope)
                self.scopes[id(node)] = inner
                for g in node.generators:
                    inner.names.update(self._target_names(g.target))
                self._declare([node.element, node.value, node.generators],
                              inner, owner)
            elif isinstance(node, F.GlobalStmt):
                scope.globals.update(node.names)
                self.module.names.update(node.names)
            elif isinstance(node, F.NonlocalStmt):
                scope.nonlocals.update(node.names)
            elif isinstance(node, (F.AssignStmt, F.AugAssignStmt)):
                scope.names.update(self._target_names(node.target))
            elif isinstance(node, F.MultiAssignStmt):
                for t in node.targets:
                    scope.names.update(self._target_names(t))
            elif isinstance(node, (F.VarDecl, F.WalrusExpr)):
                scope.names.add(node.name)
            elif isinstance(node, F.ComptimeVarStmt):
                scope.names.add(node.target)
            elif isinstance(node, (F.ForStmt, F.ComptimeForStmt)):
                scope.names.update(self._target_names(node.target))
            elif isinstance(node, F.WithItem) and node.alias is not None:
                scope.names.update(self._target_names(node.alias))
            elif isinstance(node, F.TryStmt):
                scope.names.update(h.name for h in node.handlers or []
                                   if getattr(h, "name", None))

    def _state(self):
        """A `.mojo` declaration decides what its name holds, which a Python
        annotation does not."""
        stated = [((fid, "return"), fn.return_type)
                  for fid, fn in self.defs.items()
                  if isinstance(fn, F.FunctionDef)]
        for fid, fn in self.defs.items():
            stated += [((fid, n), ann) for n, ann in self._params(fn)]
        for scope in [self.module, *self.scopes.values()]:
            body = self.stmts if scope.node is None else _scope_body(scope)
            stated += [(self._key(n.name, scope), n.type_ann)
                       for n in self._own(body) if isinstance(n, F.VarDecl)]
        for st in self.structs.values():
            stated += [(("attr", getattr(f, "name", None)),
                        getattr(f, "type_ann", None)) for f in st.fields]
        for key, ann in stated:
            if ann == "Float64":
                self.doubles.add(key)
                self._join(key, _FL)
            elif isinstance(ann, str) and ann.strip() \
                    and "Optional" not in ann:
                self.raw.add(key)

    def _function(self, fn, parent, owner):
        scope = _Scope(fn, parent, owner)
        self.defs[id(fn)] = fn
        self.scopes[id(fn)] = scope
        if isinstance(fn, F.FunctionDef):
            self.inner.setdefault((id(parent), fn.name), id(fn))
        scope.names.update(n for n, _a in self._params(fn))
        self._declare(fn.body, scope, owner)

    @staticmethod
    def _params(fn):
        """`[(name, annotation)]`; a lambda's second slot is a default."""
        if isinstance(fn, F.LambdaExpr):
            return [(p[0].lstrip("*"), None) for p in fn.params or []]
        return [(p[0].lstrip("*"), p[1] if len(p) > 1 else None)
                for p in fn.params]

    def _own(self, body):
        """Nodes of `body` in source order, stopping at nested scopes."""
        if isinstance(body, (list, tuple)):
            for x in body:
                yield from self._own(x)
        elif isinstance(body, dict):
            yield from self._own(list(body.values()))
        elif _is_node(body):
            yield body
            if isinstance(body, F.FunctionDef):
                yield from self._own(body.param_defaults)
            elif isinstance(body, F.LambdaExpr):
                yield from self._own([p[1] for p in body.params or []
                                      if len(p) > 1 and _is_node(p[1])])
            elif isinstance(body, F.Comprehension):
                # The first iterable is evaluated outside; names in it are
                # found by falling through the inner scope.
                pass
            elif isinstance(body, F.StructDef):
                pass
            else:
                for name in M._node_field_names(body):
                    yield from self._own(getattr(body, name))

    def _target_names(self, target):
        if isinstance(target, F.IdentExpr):
            return [target.name]
        if isinstance(target, (F.TupleExpr, F.ListExpr)):
            return [n for e in target.elements for n in self._target_names(e)]
        if isinstance(target, F.UnaryOp):
            return self._target_names(target.operand)
        if isinstance(target, str):
            tree = M.for_target_tree(target)
            return self._tree_names(tree) if tree is not None else []
        return []

    def _tree_names(self, tree):
        if isinstance(tree, list):
            return [n for t in tree for n in self._tree_names(t)]
        return [tree.lstrip("*").strip()]

    def _open(self, fid, fn):
        """Callers this unit cannot see: the annotation is what there is."""
        if str(getattr(fn, "name", "")).startswith(_CALLED_HERE):
            return
        self.called.add(fid)
        self.opened.add(fid)
        method = self.scopes[fid].owner is not None and isinstance(
            fn, F.FunctionDef)
        for i, (name, ann) in enumerate(self._params(fn)):
            if method and i == 0 or MV.is_accessor(getattr(fn, "name", None)):
                continue                       # `_define` says what a setter is given
            known = self._annotation(ann)
            if known & (_I | _B | _N) or not known:
                known |= _T                 # nothing holds a caller to `: int`
                if self.probe:
                    known |= {("par", fid, name)}
            self.raw.add((fid, name))
            self._join((fid, name), known)

    # ── the lattice ──

    def _join(self, key, types):
        old = dict.get(self.vars, key, _EMPTY)
        if not types <= old:
            self.vars[key] = old | types
            self.stale |= self.vars.readers.get(key, _EMPTY)
            self.changed = True

    def _box(self, node, tag=""):
        key = (id(node), tag)
        if key not in self.boxes:
            self.boxes[key] = _Box()
        return key

    def _fill(self, key, elem=_EMPTY, k=_EMPTY):
        box = dict.__getitem__(self.boxes, key)
        if not (elem <= box.elem and k <= box.key):
            box.elem |= elem
            box.key |= k
            self.stale |= self.boxes.readers.get(key, _EMPTY)
            self.changed = True
        return frozenset({("box", key)})

    def _made(self, node, elem, k=_EMPTY, tag=""):
        return self._fill(self._box(node, tag), elem, k)

    def holds_floats(self, types) -> bool:
        """Whether a container among `types` has a float in it, at any depth."""
        seen, todo = set(), list(self._boxes_of(types))
        while todo:
            box = todo.pop()
            if id(box) in seen:
                continue
            seen.add(id(box))
            held = box.elem | box.key
            if FLOAT in held:
                return True
            todo += self._boxes_of(held)
        return False

    def _boxes_of(self, types):
        return [self.boxes[a[1]] for a in types
                if isinstance(a, tuple) and a[0] == "box"]

    def _elements(self, types, node=None):
        """What iterating a value of `types` binds."""
        out = _EMPTY
        for a in types:
            if a == STR:
                out |= self.character
            elif a == BYTES:
                out |= _I
            elif isinstance(a, tuple) and a[0] == "box":
                box = self.boxes[a[1]]
                self._whole(a[1])
                # A dict whose keys are not known yet has nothing to say: its
                # values are not what is walked, and a kind only ever gains.
                out |= box.key if a[1][1] == "dict" else box.key or box.elem
            elif isinstance(a, tuple) and a[0] == "par":
                out |= _T | {a}
            elif a != NONE:
                out |= _T
        return out

    def _place(self, key, items):
        """The container holds these, one for each place. Like all else here a
        place only gains: one walk may know less than the last."""
        box = dict.__getitem__(self.boxes, key)
        if box.items is not None and len(box.items) == len(items):
            items = [a | b for a, b in zip(items, box.items)]
        if items != box.items:
            box.items = items
            self.stale |= self.boxes.readers.get(key, _EMPTY)
            self.changed = True

    def _whole(self, key):
        """An element of this container is read without saying which one, so its
        elements are one kind of word."""
        box = self.boxes[key]
        if box.items is not None and FLOAT in box.elem \
                and any(i != box.elem for i in box.items):
            self._place(key, [box.elem] * len(box.items))

    def _annotation(self, ann):
        """The atoms an annotation states, or the empty set."""
        if not isinstance(ann, str) or not ann.strip():
            return _EMPTY
        text = ann.strip()
        if "|" in text and "[" not in text:
            parts = [self._annotation(p) for p in text.split("|")]
            return frozenset().union(*parts) if all(parts) else _EMPTY
        if text in _INT_ANN:
            return self.truth if text in _BOOL_ANN else _I
        if text == "Float64":
            return _FL
        if text == "float":
            # Python lets an int through it, and code that was compiled to take
            # one takes the integer's word.
            return _T
        if text in ("str", "String"):
            return _S
        if text in ("bytes", "Bytes"):
            return _BY
        if text == "None":
            return _N
        if text in self.structs:
            return frozenset({("obj", text)})
        head = M._strip_type_args(text)
        args = M._split_type_args(text) if "[" in text else []
        if head == "Optional" and len(args) == 1:
            inner = self._annotation(args[0])
            return inner | _N if inner else _EMPTY
        if head in ("list", "List", "set", "Set", "dict", "Dict", "tuple") \
                and args:
            key = ("annotation", text)
            if key not in self.boxes:
                self.boxes[key] = _Box()
                box = self.boxes[key]
                known = [self._annotation(a) or _T for a in args]
                box.elem = frozenset().union(*known)
                if head in ("dict", "Dict") and len(known) == 2:
                    box.key, box.elem = known
                if head == "tuple" and args[-1] != "...":
                    box.items = known
            return frozenset({("box", key)})
        return _EMPTY

    def _solve(self):
        """Walk every part of the unit, then those that read what a walk
        changed. A walk of everything that changes nothing is the answer."""
        parts = {None: lambda: self._block(self.stmts, self.module)}
        for fid, fn in self.defs.items():
            parts[fid] = lambda fid=fid, fn=fn: self._define(fid, fn)
        for st in self.structs.values():
            parts[id(st)] = lambda st=st: self._class(st)
        todo = parts
        while True:
            self.changed, self.stale = False, set()
            for part in parts:
                if part not in todo and part not in self.stale:
                    continue
                self.stale.discard(part)
                self.vars.reader = self.boxes.reader = part
                parts[part]()
            if not self.changed and todo is parts:
                self._level()
                if not self.changed:
                    return
            # A change that names no reader is one to look for everywhere.
            todo = self.stale or parts

    def _level(self):
        """One kind of word where one read may reach several containers, or one
        call several functions."""
        held = [*self.vars.values(), *self.types.values(), *self.groups]
        held += [t for box in self.boxes.values()
                 for t in (box.elem, box.key, *(box.items or ()))]
        for types in {frozenset(a[1] for a in t if isinstance(a, tuple)
                                and a[0] == "box") for t in held}:
            boxes = [self.boxes[k] for k in types]
            if len(boxes) < 2:
                continue
            elem = frozenset().union(*[b.elem for b in boxes])
            k = frozenset().union(*[b.key for b in boxes])
            if FLOAT not in elem | k:
                continue
            for key, box in zip(types, boxes):
                self._fill(key, elem, k if box.key else _EMPTY)
            items = [b.items for b in boxes]
            if any(i is not None for i in items):
                if None in items or len({len(i) for i in items}) > 1:
                    for key in types:
                        self._whole(key)
                    continue
                joined = [frozenset().union(*at) for at in zip(*items)]
                for key in types:
                    self._place(key, joined)
        for fids in {tuple(sorted(v)) for v in self.sites.values()}:
            if len(fids) < 2:
                continue
            slots = [[(f, "return")] + [
                (f, n) for n, _a in self._params(self.defs[f])] for f in fids]
            for keys in zip(*slots):
                types = frozenset().union(
                    *[self.vars.get(k, _EMPTY) for k in keys])
                types = frozenset(a for a in types if not (
                    isinstance(a, tuple) and a[0] == "obj"))
                if FLOAT in types:
                    for k in keys:
                        self._join(k, types)

    def _define(self, fid, fn):
        scope = self.scopes[fid]
        if isinstance(fn, F.LambdaExpr):
            for p in fn.params or []:
                if len(p) > 1 and _is_node(p[1]):
                    self._join((fid, p[0]), self.eval(p[1], scope.parent))
            body = fn.body[0] if isinstance(fn.body, list) else fn.body
            if isinstance(body, F.ReturnStmt):
                body = body.value
            self._join((fid, "return"), self.eval(body, scope))
            return
        if scope.parent is self.module and fn.name.startswith(MV.SET):
            # The word that variable holds, whoever hands it over.
            self._join((fid, fn.params[0][0]), self.vars.get(
                ("module", fn.name[len(MV.SET):]), _EMPTY))
        elif scope.parent is self.module and fn.name.startswith(MV.PUT):
            for a in self.vars.get(("module", fn.name[len(MV.PUT):]), _EMPTY):
                if isinstance(a, tuple) and a[0] == "box":
                    self._join((fid, "v"), self.boxes[a[1]].elem)
                    self._join((fid, "k"), self.boxes[a[1]].key)
        for name, value in (fn.param_defaults or {}).items():
            if _is_node(value) and not (
                    self.python and fid in self.opened
                    and is_number_literal(value)):  # `spell_defaults`
                self._join((fid, name.lstrip("*")),
                           self.eval(value, scope.parent))
        params = self._params(fn)
        if scope.owner is not None and params and not any(
                "staticmethod" in str(d) for d in fn.decorators):
            kind = "cls" if any("classmethod" in str(d)
                                for d in fn.decorators) else "obj"
            self._join((fid, params[0][0]),
                       frozenset({(kind, scope.owner.name)}))
        for p in fn.params:
            if p[0].startswith("*") and p[0] != "*":
                k = _S if p[0].startswith("**") else _EMPTY
                self._join((fid, p[0].lstrip("*")), self._made(
                    fn, _T if fid in self.opened else _EMPTY, k, p[0]))
        if fn.name.startswith("__") and fn.name != "__init__" \
                and fn.name[2:-2].lstrip("ri") not in _DUNDER.values() \
                and fn.name[2:-2] not in _DUNDER.values():
            self._open_params(fid)             # called by syntax not read here
        self._block(fn.body, scope)
        if not M.returns_on_every_path(fn.body):
            self._join((fid, "return"), _N)

    def _open_params(self, fid):
        self.called.add(fid)
        self.opened.add(fid)
        fn = self.defs[fid]
        skip = self.scopes[fid].owner is not None \
            and isinstance(fn, F.FunctionDef)
        for name, _ann in self._params(fn)[1 if skip else 0:]:
            self.raw.add((fid, name))
            self._join((fid, name), _T)

    def _class(self, st):
        scope = self.scopes[id(st)]
        for f in st.fields:
            name = getattr(f, "name", None) or getattr(
                getattr(f, "target", None), "name", None)
            if name is None:
                continue
            value = getattr(f, "value", None)
            if value is not None:
                self._join(("attr", name), self.eval(value, scope))
            elif self.library:
                self._join(("attr", name), self._annotation(
                    getattr(f, "type_ann", None)) or _T)
        if self.probe:
            for m in M.struct_methods(st):
                for s in M.iter_nodes(m.body):
                    t = getattr(s, "target", None)
                    if isinstance(t, F.MemberExpr):
                        self._join(("attr", t.member),
                                   frozenset({("par", "attr", t.member)}))
        if self.library:
            for f in st.fields:
                name = getattr(f, "name", None) or getattr(
                    getattr(f, "target", None), "name", None)
                if name is not None and self.probe:
                    self._join(("attr", name),
                               frozenset({("par", "attr", name)}))
                if name is not None:
                    self._join(("attr", name), self._annotation(
                        getattr(f, "type_ann", None)) or _T)

    # ── names ──

    def _home(self, name, scope):
        """The scope that binds `name` as `scope` sees it, or None."""
        if name in scope.globals:
            return self.module
        s = scope.parent if name in scope.nonlocals else scope
        while s is not None:
            if name in s.names and name not in s.globals \
                    and name not in s.nonlocals \
                    and not isinstance(s.node, F.StructDef):
                return s
            if name in s.globals:
                return self.module
            s = s.parent
        return None

    def _key(self, name, scope):
        home = self._home(name, scope)
        if home is None:
            return None
        return (id(home.node) if home.node is not None else "module", name)

    def _bind(self, target, types, scope):
        if isinstance(target, F.IdentExpr):
            self._join(self._key(target.name, scope) or ("module",
                                                         target.name), types)
        elif isinstance(target, (F.TupleExpr, F.ListExpr)):
            self._unpack(target.elements, types, scope, target)
        elif isinstance(target, F.UnaryOp):
            self._bind(target.operand, self._made(
                target, self._elements(types)), scope)
        elif isinstance(target, F.MemberExpr):
            held = self.eval(target.obj, scope)
            if FLOAT in types and any(isinstance(a, tuple) and a[0] == "ext"
                                      for a in held):
                self._gave([target.member])
            self._join(("attr", target.member), types)
        elif isinstance(target, F.SubscriptExpr):
            obj = self.eval(target.obj, scope)
            index = self.eval(target.index, scope)
            for a in obj:
                if isinstance(a, tuple) and a[0] == "box":
                    box = self.boxes[a[1]]
                    self._fill(a[1], types, index if box.key or a[1][1]
                               == "dict" else _EMPTY)
        elif isinstance(target, str):
            tree = M.for_target_tree(target)
            if tree is not None:
                self._bind_tree(tree, types, scope, target)
        elif target is not None and _is_node(target):
            self.eval(target, scope)

    def parts(self, types, count, starred):
        """What each of `count` targets is bound to from a value of `types`."""
        out = []
        for i in range(count):
            value = _EMPTY
            for a in types:
                box = self.boxes[a[1]] if isinstance(a, tuple) \
                    and a[0] == "box" else None
                if box is not None and box.items is not None and not starred \
                        and len(box.items) == count:
                    value |= box.items[i]
                else:
                    value |= self._elements(frozenset({a}))
            out.append(value)
        return out

    def _bind_tree(self, tree, types, scope, node):
        if isinstance(tree, list):
            self._unpack(tree, types, scope, node)
        elif tree.startswith("*"):
            self._join(self._key(tree[1:].strip(), scope), self._made(
                scope.node or self, self._elements(types), tag=tree))
        else:
            self._join(self._key(tree, scope), types)

    def _unpack(self, targets, types, scope, node):
        def one(t, value):
            if isinstance(t, (str, list)):
                self._bind_tree(t, value, scope, node)
            else:
                self._bind(t, value, scope)
        starred = any((isinstance(t, str) and t.startswith("*"))
                      or isinstance(t, F.UnaryOp) for t in targets)
        for t, value in zip(targets, self.parts(types, len(targets),
                                                starred)):
            if isinstance(t, str) and t.startswith("*") \
                    or isinstance(t, F.UnaryOp):
                value = types if value else _EMPTY
            one(t, value)

    # ── statements ──

    def _block(self, stmts, scope):
        for s in stmts or []:
            self._stmt(s, scope)

    def _stmt(self, s, scope):
        if isinstance(s, (F.FunctionDef, F.StructDef)):
            return
        if isinstance(s, F.AssignStmt):
            self._bind(s.target, self._declared(s, scope), scope)
        elif isinstance(s, F.VarDecl):
            if s.value is not None:
                self._join(self._key(s.name, scope), self._declared(s, scope))
        elif isinstance(s, F.ComptimeVarStmt):
            self._join(self._key(s.target, scope), self.eval(s.value, scope))
        elif isinstance(s, F.MultiAssignStmt):
            value = self.eval(s.value, scope)
            for t in s.targets:
                self._bind(t, value, scope)
        elif isinstance(s, F.AugAssignStmt):
            left = self.eval(s.target, scope)
            right = self.eval(s.value, scope)
            self._bind(s.target, self._binary(
                s.op.rstrip("=") or s.op, left, right, s), scope)
        elif isinstance(s, F.ReturnStmt):
            fn = scope
            while fn is not None and not isinstance(fn.node, (F.FunctionDef,
                                                              F.LambdaExpr)):
                fn = fn.parent
            value = self.eval(s.value, scope) if s.value is not None else _N
            if fn is not None:
                self._join((id(fn.node), "return"), value)
        elif isinstance(s, (F.ForStmt, F.ComptimeForStmt)):
            self._bind(s.target, self._elements(
                self.eval(s.iterable, scope)), scope)
            self._block(s.body, scope)
            self._block(getattr(s, "else_body", None), scope)
        elif isinstance(s, F.WithStmt):
            for item in s.items or []:
                held = self.eval(item.expr, scope)
                if item.alias is not None:
                    alias = item.alias
                    self._bind(alias, _T | held, scope)
            self._block(s.body, scope)
        elif isinstance(s, F.TryStmt):
            for h in s.handlers or []:
                if getattr(h, "name", None):
                    self._join(self._key(h.name, scope), _T)
                self._block(h.body, scope)
            self._block(s.body, scope)
            self._block(s.else_body, scope)
            self._block(s.finally_body, scope)
        elif isinstance(s, F.RaiseStmt):
            # The value of a `raise` (its exception constructor's arguments)
            # is not a value that escapes for its element kinds: a container
            # held in a name passed to it (`raise ValueError(xs)`) keeps the
            # element kinds its inference already found, so `shown_containers`
            # can still rewrite it.  Escaping is suspended for the whole value.
            prev = getattr(self, "_escape_suspended", False)
            self._escape_suspended = True
            try:
                if s.value is not None:
                    self.eval(s.value, scope)
                if getattr(s, "cause", None) is not None:
                    self.eval(s.cause, scope)
            finally:
                self._escape_suspended = prev
        else:
            self._children(s, scope)

    def _declared(self, s, scope):
        """A binding's value; its annotation only when the value says nothing."""
        value = self.eval(s.value, scope)
        if TOP in value and s.type_ann is not None:
            return (value - _T) | (self._annotation(s.type_ann) or _T)
        return value

    def _children(self, node, scope):
        for name in M._node_field_names(node) if _is_node(node) else ():
            self._any(getattr(node, name), scope)

    def _any(self, value, scope):
        if isinstance(value, (list, tuple)):
            for v in value:
                self._any(v, scope)
        elif isinstance(value, dict):
            for v in value.values():
                self._any(v, scope)
        elif _is_node(value):
            if type(value).__name__.endswith("Stmt") \
                    or isinstance(value, (F.VarDecl, F.FunctionDef,
                                          F.StructDef)):
                self._stmt(value, scope)
            else:
                self.eval(value, scope)

    # ── expressions ──

    def eval(self, node, scope):
        types = self._eval(node, scope)
        self.types[id(node)] = types
        return types

    def of(self, node):
        return self.types.get(id(node), _T)

    def _eval(self, node, scope):
        if node is None:
            return _EMPTY
        if isinstance(node, F.IntLiteral):
            return _I
        if isinstance(node, F.BoolLiteral):
            return self.truth
        if isinstance(node, F.FloatLiteral):
            return _FL
        if isinstance(node, F.StringLiteral):
            return _BY if getattr(node, "is_bytes", False) else _S
        if M.is_none_expr(node):
            return _N
        if isinstance(node, F.IdentExpr):
            return self._name(node.name, scope)
        if isinstance(node, F.BinaryOp):
            left = self.eval(node.left, scope)
            right = self.eval(node.right, scope)
            if node.op in ("and", "or"):
                return left | right
            return self._binary(node.op, left, right, node)
        if isinstance(node, F.UnaryOp):
            inner = self.eval(node.operand, scope)
            if node.op == "not":
                return self.truth
            if node.op in ("-", "+", "~"):
                return self._number(inner - _N)
            return inner if node.op == "^" else _T
        if isinstance(node, F.CompareChain):
            for o in node.operands:
                self.eval(o, scope)
            return self.truth
        if isinstance(node, F.TernaryExpr):
            self.eval(node.condition, scope)
            return self.eval(node.then_val, scope) \
                | self.eval(node.else_val, scope)
        if isinstance(node, F.WalrusExpr):
            value = self.eval(node.value, scope)
            self._join(self._key(node.name, scope), value)
            return value
        if isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr)):
            items = [self.eval(e, scope) for e in node.elements]
            made = self._made(node, frozenset().union(*items))
            self.shapes[(id(node), "")] = {
                F.ListExpr: "list", F.SetExpr: "set"}.get(type(node), "tuple")
            if isinstance(node, F.TupleExpr) and not any(
                    isinstance(e, F.UnaryOp) and e.op == "*"
                    for e in node.elements):
                self._place((id(node), ""), items)
            return made
        if isinstance(node, F.DictExpr):
            pairs = [(self.eval(k, scope) if k is not None else _T,
                      self.eval(v, scope)) for k, v in node.pairs]
            self.shapes[(id(node), "dict")] = "dict"
            return self._made(node, frozenset().union(*[v for _k, v in pairs]),
                              frozenset().union(*[k for k, _v in pairs]),
                              "dict")
        if isinstance(node, F.Comprehension):
            inner = self.scopes[id(node)]
            for g in node.generators:
                self._bind(g.target, self._elements(
                    self.eval(g.iterable, inner)), inner)
                for c in g.conditions or []:
                    self.eval(c, inner)
            elem = self.eval(node.element, inner)
            self.shapes[(id(node), "dict" if node.kind == "dict"
                         else "")] = node.kind
            if node.kind == "dict":
                return self._made(node, self.eval(node.value, inner), elem,
                                  "dict")
            return self._made(node, elem)
        if isinstance(node, F.LambdaExpr):
            return frozenset({("fn", id(node))})
        if isinstance(node, F.SubscriptExpr):
            return self._subscript(node, scope)
        if isinstance(node, F.SliceExpr):
            held = self.eval(node.obj, scope)
            for part in (node.start, node.stop, node.step):
                self.eval(part, scope)
            return self._copy(node, held)
        if isinstance(node, F.MemberExpr):
            return self._member(node, self.eval(node.obj, scope), scope)
        if isinstance(node, F.CallExpr):
            return self._call(node, scope)
        self._children(node, scope)
        return _T

    @staticmethod
    def _number(types):
        """What arithmetic on one value of `types` makes of it."""
        return frozenset(INT if a == BOOL else a if a in (INT, FLOAT) else TOP
                         for a in types)

    def _copy(self, node, types):
        out = frozenset(a for a in types if a in (STR, BYTES, TOP))
        if any(isinstance(a, tuple) for a in types):
            out |= self._joined(node, types, "copy")
        return out

    def _joined(self, node, types, tag=""):
        """A container made at `node` of the element words of `types`."""
        made = self._made(node, self._elements(types), tag=tag)
        kinds = {self.shapes.get(a[1]) for a in types
                 if isinstance(a, tuple) and a[0] == "box"}
        name = getattr(getattr(node, "func", None), "name", None)
        self.shapes[(id(node), tag)] = "list" if name == "sorted" else name \
            if name in ("list", "tuple", "set") else \
            kinds.pop() if len(kinds) == 1 else None
        self.groups.add(made | frozenset(
            a for a in types if isinstance(a, tuple) and a[0] == "box"))
        return made

    def _native(self, types):
        for box in self._boxes_of(types):
            box.native = box.native or box.words()
        return types

    def bring(self, held, where):
        """The types another unit's `_Abi` describes, as types of this one."""
        out = _EMPTY
        for i, a in enumerate(held):
            if isinstance(a, str):
                out |= {a}
            elif a[0] == "ext":
                out |= {("ext", a[1])} if a[1] in self.foreign else _T
            else:
                _box, shape, elem, k, items = a
                key = ("lib", *where, i)
                if key not in self.boxes:
                    box = self.boxes[key] = _Box()
                    self.shapes[key] = shape
                    box.elem = self.bring(elem, (*where, i, "e"))
                    box.key = self.bring(k, (*where, i, "k"))
                    if items is not None:
                        box.items = [self.bring(t, (*where, i, n))
                                     for n, t in enumerate(items)]
                    box.native = box.words()
                out |= {("box", key)}
        return out

    def _name(self, name, scope):
        home = self._home(name, scope)
        if home is not None:
            if home is self.module or home.node is not None:
                key = self._key(name, scope)
                held = self.slot(key)
                fid = None
                if home is self.module and name in self.functions:
                    fid = self.functions[name]
                elif home is not self.module:
                    fid = self.inner.get((id(home), name))
                if fid is not None:
                    held |= frozenset({("fn", fid)})
                if name in self.structs:
                    held |= frozenset({("cls", name)})
                ann = self._annotated_param(home, name)
                if ann and (TOP in held):
                    held = (held - _T) | ann
                return held
        return _T

    def slot(self, key):
        """What the word of a name, a result or a field may be."""
        held = self.vars.get(key, _EMPTY)
        if key in self.doubles:
            return _FL
        return held - _FL if key in self.raw else held

    def _annotated_param(self, home, name):
        if isinstance(home.node, F.FunctionDef) and not self.library:
            return self._annotation(dict(self._params(home.node)).get(name))
        return _EMPTY

    def _subscript(self, node, scope):
        held = self.eval(node.obj, scope)
        self.eval(node.index, scope)
        out = _EMPTY
        at = node.index.value if isinstance(node.index, F.IntLiteral) else None
        for a in held:
            if a == STR:
                out |= _S if isinstance(node.index, F.SliceExpr) \
                    else self.character
            elif a == BYTES:
                out |= _BY if isinstance(node.index, F.SliceExpr) else _I
            elif isinstance(a, tuple) and a[0] == "box":
                box = self.boxes[a[1]]
                if isinstance(node.index, F.SliceExpr):
                    out |= self._copy(node, frozenset({a}))
                elif box.items is not None and isinstance(at, int) \
                        and 0 <= at < len(box.items):
                    out |= box.items[at]
                else:
                    self._whole(a[1])
                    out |= box.elem
            elif isinstance(a, tuple) and a[0] == "par":
                out |= _T | {a}
            elif a != NONE:
                out |= _T
        return out

    def _member(self, node, held, scope):
        out = _EMPTY
        for a in held:
            if isinstance(a, tuple) and a[0] in ("obj", "cls"):
                out |= self.slot(("attr", node.member))
                for fid in self.methods.get(node.member, ()):
                    fn = self.defs[fid]
                    if any("property" in str(d) for d in fn.decorators):
                        self.called.add(fid)
                        out |= self.slot((fid, "return"))
                    else:
                        self._open_params(fid)
                        out |= _T
                if ("attr", node.member) not in self.vars \
                        and node.member not in self.methods:
                    out |= _T
            elif isinstance(a, tuple) and a[0] == "ext":
                st = self.foreign[a[1]]
                ann = next((f.type_ann for f in st.fields
                            if getattr(f, "name", None) == node.member), None)
                abi = _abi_of(st)
                out |= self._stated(self.bring(
                    (abi.held if self.every else abi.fields).get(
                        node.member, ()),
                    (abi.path, node.member)) or self._annotation(ann) or _T)
                if node.member in self.either_fields:
                    out |= _I | _FL
            elif a != NONE:
                out |= self._unknown_member(node.member)
        return out

    def _stated(self, types):
        """`types`, which another unit's declaration states."""
        self.foreign_float |= FLOAT in types or self.holds_floats(types)
        return types

    def _unknown_member(self, name):
        """What `x.name` may be for an `x` of no known class: a class of another
        unit that declares a float by that name may be the one."""
        return self._stated(_T | _FL if name in self.foreign_floats else _T)

    def _binary(self, op, left, right, node):
        self.at = id(node)
        if op in _COMPARE:
            own = self._dunder(op, left, right, reflected=False)
            return own if self.every and own is not None else self.truth
        left, right = left - _N, right - _N
        if not left or not right:
            return _EMPTY
        pars = frozenset(a for a in left | right
                         if isinstance(a, tuple) and a[0] == "par")
        out = _EMPTY
        if op == "/" and not self.python and FLOAT not in left | right:
            return _I if left | right <= _I | _B else _T
        if op == "/":
            # A word nothing states the kind of is an integer on this path.
            left, right = ((side - _T | _I if TOP in side else side)
                           for side in (left, right))
        elif TOP in left | right:
            out = _T | pars
            if FLOAT in left | right:
                out |= _FL
            if INT in left and right <= _T | pars \
                    or INT in right and left <= _T | pars:
                out |= _T
        left, right = left - _T - pars, right - _T - pars
        l_obj, r_obj = (frozenset(a for a in side if isinstance(a, tuple)
                                  and a[0] == "obj") for side in (left, right))
        if left and right and (l_obj or r_obj):
            # Methods are found by name, so one call answers for every class.
            own = self._dunder(op, left if r_obj else l_obj,
                               right if l_obj else r_obj)
            if own is not None:
                out |= own
                left, right = left - l_obj, right - r_obj
        boxes = frozenset(a for a in left | right
                          if isinstance(a, tuple) and a[0] == "box")
        if boxes and left and right and op in ("+", "*", "|", "&", "-", "^"):
            out |= self._joined(node, boxes, "joined")
            if left <= boxes or right <= boxes:
                return out
            left, right = left - boxes, right - boxes
        for a in left:
            for b in right:
                out |= self._pair(op, a, b)
        return out

    def _dunder(self, op, left, right, reflected=True):
        """What a unit's own operator methods answer; None if there are none."""
        if not any(isinstance(a, tuple) and a[0] == "obj"
                   for a in left | right):
            return None
        base = _DUNDER.get(op)
        out, found = _EMPTY, False
        site, self.site = self.site, (self.at, op)
        names = [f"__{base}__", f"__i{base}__"] if base else []
        for name, arg in [(n, right) for n in names] + (
                [(f"__r{base}__", left)] if base and reflected else []):
            for fid in self.methods.get(name, ()):
                found = True
                self._apply(fid, [arg], [], bound=True)
                out |= self.slot((fid, "return"))
        self.site = site
        return out if found else None

    @staticmethod
    def _pair(op, a, b):
        number = (INT, FLOAT, BOOL)
        if a == b == BOOL and op in ("&", "|", "^"):
            return _B
        if a in number and b in number:
            return _FL if FLOAT in (a, b) or op == "/" else _I
        a, b = (STR if x == CHARACTER else x for x in (a, b))
        if a == STR and (op == "%" or op == "+" and b == STR
                         or op == "*" and b in (INT, BOOL)) \
                or a in (INT, BOOL) and b == STR and op == "*":
            return _S
        if a == BYTES and (op == "%" or op == "+" and b == BYTES
                           or op == "*" and b in (INT, BOOL)) \
                or a in (INT, BOOL) and b == BYTES and op == "*":
            return _BY
        return _T

    # ── calls ──

    def _call(self, node, scope):
        args = [self.eval(a, scope) for a in node.args]
        kwargs = [(k, self.eval(v, scope)) for k, v in node.kwargs]
        spread = any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                     for a in node.args) or any(
                         k is None or str(k).startswith("*")
                         for k, _v in kwargs)
        f = node.func
        if isinstance(f, F.MemberExpr):
            return self._method_call(node, f, args, kwargs, spread, scope)
        if not isinstance(f, F.IdentExpr):
            held = self.eval(f, scope)
        elif is_helper(f.name):
            return _I | _FL if f.name == EITHER else _FL
        elif self._home(f.name, scope) is not None:
            held = self._name(f.name, scope)
            self.types[id(f)] = held
        elif f.name in self.imported:
            return self._foreign(self.imported[f.name], args, kwargs, node)
        elif f.name in self.foreign:
            return self._foreign_object(f.name, args, kwargs)
        else:
            return self._builtin(node, f.name, args, kwargs)
        self.site = id(node)
        out = self._reach(held, args, kwargs, spread, node)
        self.site = None
        return out

    def _reach(self, held, args, kwargs, spread, node=None):
        out = _EMPTY
        for a in held:
            kind = a[0] if isinstance(a, tuple) else None
            if kind == "fn":
                self._apply(a[1], args, kwargs, spread)
                fn = self.defs[a[1]]
                if node is not None:
                    given, actual = self._given_at_call(
                        fn, args, kwargs, node)
                    handed = self._handed_back(fn, given, actual)
                    out |= self.slot((a[1], "return")) if handed is None \
                        else handed
                else:
                    out |= self.slot((a[1], "return"))
            elif kind == "cls":
                self._construct(a[1], args, kwargs, spread)
                out |= frozenset({("obj", a[1])})
            elif a != NONE:
                self._escape(args + [v for _k, v in kwargs])
                out |= _T
        return out

    def _apply(self, fid, args, kwargs, spread=False, bound=False):
        self.called.add(fid)
        if self.site is not None:
            self.sites.setdefault(self.site, {})[fid] = bound
        if spread:
            self._open_params(fid)
            return
        fn = self.defs[fid]
        raw = [p[0] for p in fn.params or []]
        if bound and raw and not any("staticmethod" in str(d) for d in
                                     getattr(fn, "decorators", ())):
            raw = raw[1:]
        rest = next((i for i, p in enumerate(raw) if p.startswith("*")),
                    len(raw))
        for name, value in [*zip(raw[:rest], args), *kwargs]:
            if FLOAT in value:
                self.passed.add((fid, name))
        for name, value in zip(raw[:rest], args):
            self._join((fid, name), value)
        if rest < len(raw) and raw[rest] != "*" \
                and not raw[rest].startswith("**"):
            for value in args[rest:]:
                self._made(fn, value, _EMPTY, raw[rest])
        for name, value in kwargs:
            if name in raw:
                self._join((fid, name), value)

    def _construct(self, name, args, kwargs, spread):
        seen, todo = set(), [name]
        while todo:
            st = self.structs.get(todo.pop(0))
            if st is None or st.name in seen:
                continue
            seen.add(st.name)
            inits = [m for m in M.struct_methods(st) if m.name == "__init__"
                     and not getattr(m, "_synthesized", False)]
            if inits:
                for m in inits:
                    if id(m) in self.defs:
                        self._apply(id(m), args, kwargs, spread, bound=True)
                return
            todo += [str(b) for b in st.bases or []]
        # A dataclass or NamedTuple: the fields, in declaration order.
        st = self.structs.get(name)
        fields = [getattr(f, "name", None) or getattr(
            getattr(f, "target", None), "name", None) for f in st.fields]
        for field, value in [*zip(fields, args), *kwargs]:
            self._join(("attr", field), _T if spread else value)

    def _escape(self, values):
        """Values handed to code this unit cannot see."""
        if getattr(self, "_escape_suspended", False):
            return
        for types in values:
            fresh = types - self.escaped
            self.escaped |= fresh
            for a in fresh:
                if isinstance(a, tuple) and a[0] == "fn":
                    self._open_params(a[1])
                elif isinstance(a, tuple) and a[0] == "box" \
                        and TOP not in self.boxes[a[1]].elem:
                    self._fill(a[1], _T)

    def _foreign(self, fn, args, kwargs, node):
        """The answer of another unit's function, from that unit's own source."""
        self.reached[id(node)] = fn
        abi = _abi_of(fn)
        values = args + [v for _k, v in kwargs]
        if MV.is_accessor(getattr(fn, "name", None)) and abi.known(fn):
            # What the variable holds there may be put in this container.
            there = self.bring(abi.result(fn, self.every)[0],
                               (abi.path, fn._home_name))
            for a in (a for v in values for a in v if self._boxes_of(there)
                      and isinstance(a, tuple) and a[0] == "box"):
                for box in self._boxes_of(there):
                    self._fill(a[1], box.elem, box.key)
            values = [v for v in values if not self._boxes_of(v)
                      or not self._boxes_of(there)]
        self._escape(values)
        if not abi.known(fn):
            return self._stated(
                self._annotation(getattr(fn, "return_type", None)) or _T)
        held, pars = abi.result(fn, self.every)
        types = self.bring(held, (abi.path, fn._home_name))
        names = [p[0].lstrip("*") for p in fn.params]
        if self.every:
            given, actual = self._given_at_call(
                fn, args, kwargs, node, abi.is_method(fn))
            answer = self._handed_back(fn, given, actual)
            types = types if answer is None else answer
        if any(("attr", n) in pars for n in self.either_fields) \
                or any(FLOAT in v or self.holds_floats(v) for n, v in
               [*zip(names[abi.is_method(fn):], args), *kwargs] if n in pars):
            # An integer to that unit, and a float to CPython.
            self.either.add(id(node))
            types |= _FL
        if abi.strict and _tagged_none(types):
            self.foreign_none = True
        return self._stated(types)

    def _given_at_call(self, fn, args, kwargs, node, skip=0):
        """`(types_by_parameter, argument_expression_by_parameter)` at a call."""
        names = [p[0].lstrip("*") for p in fn.params or []]
        given = dict([*zip(names[skip:], args), *kwargs])
        actual = {}
        for name, arg in zip(names[skip:], getattr(node, "args", None) or ()):
            if isinstance(arg, F.UnaryOp) and arg.op in ("*", "**"):
                break
            actual[name] = arg
        actual.update((k, v) for k, v in getattr(node, "kwargs", None) or ()
                      if isinstance(k, str) and not k.startswith("*"))
        return given, actual

    def _handed_back(self, fn, given, actual=None):
        """What `fn` answers when all it returns are parameters as they came in
        and literals, for the arguments `given`; None when it is not so.

        `actual` is each parameter's argument expression at the call, so a
        branch one literal argument decides (`a if b else 4` called with `0`)
        is the branch it takes, and not both."""
        nodes = list(M.iter_nodes(fn.body))
        bound = set()
        for n in nodes:
            bound.update(self._target_names(getattr(n, "target", None)))
        if any(isinstance(n, (F.FunctionDef, F.MultiAssignStmt))
               for n in nodes):
            return None
        if isinstance(fn, F.LambdaExpr):
            # A lambda's body is the one expression it returns, not statements.
            out, todo = _EMPTY, [fn.body]
        elif M.returns_on_every_path(fn.body):
            out, todo = _EMPTY, [n.value for n in nodes
                                 if isinstance(n, F.ReturnStmt)]
        else:
            return None
        actual = actual or {}
        while todo:
            n = todo.pop()
            if isinstance(n, F.TernaryExpr):
                chosen = self._branch(n.condition, actual, bound)
                todo += [n.then_val, n.else_val] if chosen is None \
                    else [n.then_val if chosen else n.else_val]
            elif isinstance(n, F.IdentExpr) and n.name in given \
                    and n.name not in bound:
                out |= given[n.name]
            elif isinstance(n, F.BoolLiteral):
                out |= _B
            elif isinstance(n, F.IntLiteral):
                out |= _I
            elif isinstance(n, F.StringLiteral):
                out |= _BY if getattr(n, "is_bytes", False) else _S
            elif n is None or M.is_none_expr(n):
                out |= _N
            else:
                return None
        return out

    def _branch(self, condition, actual, bound):
        """A ternary's condition when this call's literal arguments decide it."""
        if isinstance(condition, F.IdentExpr) and condition.name in actual \
                and condition.name not in bound:
            condition = actual[condition.name]
        return _literal_truth(condition)

    def _foreign_object(self, name, args, kwargs):
        self._escape(args + [v for _k, v in kwargs])
        for _param, fields, value in self.given(name, args, kwargs):
            if FLOAT in value:
                self._gave(fields)
        return frozenset({("ext", name)})

    def _gave(self, fields):
        if not self.either_fields.issuperset(fields):
            self.either_fields.update(fields)
            self.changed = True

    def given(self, name, args, kwargs):
        """`(parameter, the fields made of it, argument)` for a construction of
        another unit's class."""
        st = self.foreign[name]
        maker = self._maker(st)
        if maker is None:
            params = [n for n in (getattr(f, "name", None) or getattr(
                getattr(f, "target", None), "name", None)
                for f in st.fields) if n]
            fields = {p: [p] for p in params}
        else:
            params = [p[0].lstrip("*") for p in maker.params[1:]]
            fields = _abi_of(st).stored(name)
        for n, value in [*zip(params, args), *kwargs]:
            yield n, fields.get(n, ()), value

    def _method_call(self, node, f, args, kwargs, spread, scope):
        name = f.member
        values = args + [v for _k, v in kwargs]
        root = f.obj
        while self.every and isinstance(root, F.MemberExpr):    # `os.path.f()`
            root = root.obj
        if isinstance(root, F.IdentExpr) \
                and self._home(root.name, scope) is None:
            held = self.module_functions.get(root.name) or {}
            if name in held:
                return self._foreign(held[name], args, kwargs, node)
            if name in self.foreign:
                return self._foreign_object(name, args, kwargs)
        inherited = isinstance(f.obj, F.CallExpr) and isinstance(
            f.obj.func, F.IdentExpr) and f.obj.func.name == "super"
        recv = self.eval(f.obj, scope)
        out = _EMPTY
        self.site = id(node)
        for a in recv:
            kind = a[0] if isinstance(a, tuple) else None
            if kind in ("obj", "cls") or inherited or a == TOP:
                found = self.methods.get(name, ())
                for fid in found:
                    # `Base.m(self, …)` passes the receiver itself.
                    self._apply(fid, args, kwargs, spread,
                                bound=kind != "cls" or not self._first_is_self(
                                    fid, args))
                    out |= self.slot((fid, "return"))
                held = self.vars.get(("attr", name))
                if held and kind in ("obj", "cls"):
                    out |= self._reach(held, args, kwargs, spread)
                if a == TOP and not inherited or not found and not held:
                    self._escape(values)
                    out |= _T
            elif kind == "box":
                out |= self._box_method(node, a, name, args)
            elif a == STR:
                self._escape([v for v in values if v & _T])
                out |= _BY if name == "encode" else (
                    _I if name in _STR_TO_NUMBER else self.truth
                    if name in _STR_TO_INT else self._made(
                        node, _S) if name in _STR_TO_BOX else _S)
            elif a == BYTES:
                self._escape([v for v in values if v & _T])
                out |= _S if name == "decode" else (
                    _I if name in _STR_TO_NUMBER else self.truth
                    if name in _STR_TO_INT else self._made(
                        node, _BY) if name in _STR_TO_BOX else _BY)
            elif a == FLOAT and name == "is_integer":
                out |= self.truth
            elif kind == "ext":
                fn = next((m for m in M.struct_methods(self.foreign[a[1]])
                           if m.name == name), None)
                self._escape(values)
                out |= self._foreign(fn, args, kwargs, node) \
                    if fn is not None else _T
            elif a != NONE:
                out |= self._unknown_member(name)
        self.site = None
        return out

    def callee(self, node, scope):
        """The other unit's function this call reaches, or None."""
        f = node.func
        if isinstance(f, F.IdentExpr):
            if self._home(f.name, scope) is not None:
                return None
            if f.name in self.foreign:
                return self._maker(self.foreign[f.name])
            return self.imported.get(f.name)
        if not isinstance(f, F.MemberExpr):
            return None
        if isinstance(f.obj, F.IdentExpr) \
                and self._home(f.obj.name, scope) is None:
            fn = (self.module_functions.get(f.obj.name) or {}).get(f.member)
            if fn is None and f.member in self.foreign:
                fn = self._maker(self.foreign[f.member])
            if fn is not None:
                return fn
        for a in self.of(f.obj):
            if isinstance(a, tuple) and a[0] == "ext":
                return next((m for m in M.struct_methods(self.foreign[a[1]])
                             if m.name == f.member), None)
        return None

    @staticmethod
    def _maker(st):
        return next((m for m in M.struct_methods(st)
                     if m.name == "__init__"), None)

    def _first_is_self(self, fid, args):
        fn = self.defs[fid]
        return bool(args) and len(args) == len(fn.params) or bool(
            args and any(isinstance(a, tuple) and a[0] == "obj"
                         for a in args[0]))

    def _box_method(self, node, atom, name, args):
        box = self.boxes[atom[1]]
        me = frozenset({atom})
        if name in ("append", "add", "appendleft") and args:
            self._fill(atom[1], args[-1])
            return _N
        if name == "insert" and len(args) == 2:
            self._fill(atom[1], args[1])
            return _N
        if name in ("extend", "update", "union") and args:
            for b in self._boxes_of(args[0]):
                self._fill(atom[1], b.elem, b.key)
            self.groups.add(me | args[0])
            if not self._boxes_of(args[0]):
                self._fill(atom[1], self._elements(args[0]))
            return me if name == "union" else _N
        if name in ("pop", "popleft"):
            return box.elem | (args[1] if len(args) > 1 else _EMPTY)
        if name == "get":
            return box.elem | (args[1] if len(args) > 1 else _N)
        if name == "setdefault" and len(args) == 2:
            self._fill(atom[1], args[1], args[0])
            return box.elem
        if name == "keys":
            return self._made(node, box.key, tag="keys")
        if name == "values":
            return self._made(node, box.elem, tag="values")
        if name in ("items", "popitem"):
            pair = self._made(node, box.key | box.elem, tag="pair")
            self._place((id(node), "pair"), [box.key, box.elem])
            return pair if name == "popitem" else self._made(
                node, pair, tag="items")
        if name in ("copy", "difference", "intersection"):
            made = self._made(node, box.elem, box.key, tag="copy")
            self.groups.add(made | me)
            return made
        if name in ("index", "count"):
            return _I
        if name in ("clear", "remove", "discard", "sort", "reverse"):
            return _N
        self._escape([me] + args)
        return _T

    def _builtin(self, node, name, args, kwargs):
        if name in ("print", "isinstance", "type", *_STR_BUILTINS):
            self.shown.update(a[1:] for t in args for a in t
                              if isinstance(a, tuple) and a[0] == "par")
        if name in _INT_BUILTINS or name in _INT_ANN:
            return self.truth if name in _BOOL_BUILTINS | _BOOL_ANN else _I
        if name in ("float", "Float64"):
            return _FL
        if name in _STR_BUILTINS:
            return _S
        if name == "print":
            return _N
        if name == "range":
            return self._native(self._made(node, _I))
        if name in _BOXES:
            return self._joined(node, args[0]) if args \
                else self._made(node, _EMPTY)
        if name == "dict" and not args and not kwargs:
            self.shapes[(id(node), "dict")] = "dict"
            return self._made(node, _EMPTY, tag="dict")
        if name == "enumerate" and args:
            pair = self._made(node, _I | self._elements(args[0]), tag="pair")
            self._place((id(node), "pair"), [_I, self._elements(args[0])])
            return self._made(node, pair)
        if name == "zip" and args:
            items = [self._elements(a) for a in args]
            pair = self._made(node, frozenset().union(*items), tag="pair")
            self._place((id(node), "pair"), items)
            return self._made(node, pair)
        if name == "abs" and args:
            return self._number(args[0])
        if name == "round" and args:
            return _I if len(args) < 2 else args[0] if BOOL not in args[0] \
                else args[0] - _B | _I
        if name in ("min", "max") and args:
            if len(args) == 1:
                return self._elements(args[0])
            return frozenset().union(*args)
        if name == "sum" and args:
            # `sum([])` is the integer it starts from, whatever the elements.
            held = self._elements(args[0])
            held = held - _B | _I if BOOL in held else held
            return held | (args[1] if len(args) > 1 else _I)
        self._escape(args + [v for _k, v in kwargs])
        return _T


def order(node, mirrored) -> bool:
    """Make a comparison of a float with an integer the exact one it is in
    Python: against zero, by a call. A small literal is its own double."""
    if mirrored:
        node.left, node.right = node.right, node.left
        node.op = _MIRROR[node.op]
    if isinstance(node.right, F.IntLiteral) \
            and int(node.right.value) <= 1 << 53:
        node.right = _at(node, F.FloatLiteral,
                         value=float(int(node.right.value)))
        return False
    node.left = _at(node, F.CallExpr, func=_at(
        node, F.IdentExpr, name=NW.ORDER), args=[node.left, node.right],
        kwargs=[])
    node.right = _at(node, F.FloatLiteral, value=0.0)
    return True


def split_augmented(s, unit):
    """`t op= v` as `t = t op v`, with the types the inference gave it."""
    op = s.op.rstrip("=") or s.op
    read = copy.deepcopy(s.target)
    for old, new in zip(M.iter_nodes(s.target), M.iter_nodes(read)):
        unit.types[id(new)] = unit.of(old)
    value = _at(s, F.BinaryOp, op=op, left=read, right=s.value)
    unit.types[id(value)] = unit._binary(op, unit.of(read), unit.of(s.value),
                                         value)
    unit.keep = getattr(unit, "keep", []) + [value]
    return _at(s, F.AssignStmt, target=s.target, value=value)


def _divides(stmts) -> bool:
    return any(isinstance(n, F.BinaryOp) and n.op == "/"
               or isinstance(n, F.AugAssignStmt) and n.op in ("/", "/=")
               for n in _everything(stmts))


def _everything(node):
    """`M.iter_nodes`, and the defaults and lambda bodies it may not enter."""
    if isinstance(node, (list, tuple)):
        for x in node:
            yield from _everything(x)
    elif isinstance(node, dict):
        yield from _everything(list(node.values()))
    elif _is_node(node):
        yield node
        for name in M._node_field_names(node):
            yield from _everything(getattr(node, name))


def _has_none_compare(stmts) -> bool:
    """Whether the unit compares a value with `None`, the one operation whose
    answer a raw word 0 cannot tell from the integer 0 for `int | None`."""
    return any(
        isinstance(n, F.BinaryOp) and n.op in ("is", "is not", "==", "!=")
        and (M.is_none_expr(n.left) or M.is_none_expr(n.right))
        for n in _everything(stmts))


def _converts(unit, stmts) -> bool:
    """Whether the unit makes a float this path did not use to make: an integer
    `/`, a mixed operation, or a call to another unit that answers one; or a
    value that is `None` or an int, whose word has to say which."""
    if unit.foreign_float:
        return True
    if unit.python and (_has_none_compare(stmts) or unit.foreign_none) and (
            any(_tagged_none(t) for t in unit.types.values())
            or any(_tagged_none(t) for t in unit.vars.values())
            or any(_tagged_none(b.elem) or _tagged_none(b.key)
                   for b in unit.boxes.values())):
        return True
    for n in _everything(stmts):
        if unit.python and isinstance(n, (F.IdentExpr, F.CallExpr)) \
                and {INT, FLOAT} <= unit.of(n):
            return True      # an int here and a float there: its word says which
        if isinstance(n, F.BinaryOp):
            op, left, right = n.op, unit.of(n.left), unit.of(n.right)
        elif isinstance(n, F.AugAssignStmt):
            op, left, right = (n.op.rstrip("=") or n.op, unit.of(n.target),
                               unit.of(n.value))
        else:
            continue
        if op == "/" and not (left == _FL and right == _FL):
            return True
        if op in _ARITH and {left - _N, right - _N} == {_I, _FL}:
            return True
    return False


def _unpack_floats(unit) -> bool:
    """`p, q = n / 2, n` as one assignment per name, by way of temporaries: a
    name bound out of a tuple has the tuple's kind, not its element's."""
    changed = False
    for body in list(_bodies(unit.stmts)):
        i = 0
        while i < len(body):
            s, i = body[i], i + 1
            if not (isinstance(s, F.AssignStmt)
                    and isinstance(s.target, (F.TupleExpr, F.ListExpr))
                    and isinstance(s.value, (F.TupleExpr, F.ListExpr))):
                continue
            names, values = s.target.elements, s.value.elements
            if len(names) != len(values) \
                    or not all(isinstance(n, F.IdentExpr) for n in names) \
                    or any(isinstance(v, F.UnaryOp) and v.op == "*"
                           for v in values) \
                    or not any(FLOAT in unit.of(v) for v in values):
                continue
            changed = True
            held, given = [], []
            for name, value in zip(names, values):
                unit.temporaries += 1
                spare = f"_fire_unpacked_{unit.temporaries}"
                held.append(_at(s, F.AssignStmt, target=_at(
                    s, F.IdentExpr, name=spare), value=value))
                given.append(_at(s, F.AssignStmt, target=name, value=_at(
                    s, F.IdentExpr, name=spare)))
            body[i - 1:i] = held + given
            i += 2 * len(names) - 1
    return changed


def _bodies(stmts):
    """`stmts` and every statement list under it."""
    yield stmts
    for n in _everything(stmts):
        for name in M._node_field_names(n):
            held = getattr(n, name)
            if isinstance(held, list) and held and all(
                    type(x).__name__.endswith("Stmt")
                    or isinstance(x, (F.VarDecl, F.FunctionDef, F.StructDef))
                    for x in held):
                yield held


def _split_rebound(unit) -> bool:
    """Give a name one kind at a time: `x = 9; x = x / 2` binds two names.

    Only a binding that is itself a statement of the function's body splits the
    name: everything after it runs after it, and everything before it before."""
    changed = False
    captured: dict = {}
    for scope in unit.scopes.values():
        for node in unit._own(getattr(scope.node, "body", None)
                              if not isinstance(scope.node, F.Comprehension)
                              else [scope.node.element, scope.node.value,
                                    scope.node.generators]):
            if isinstance(node, F.IdentExpr):
                home = unit._home(node.name, scope)
                if home is not None and home is not scope:
                    captured.setdefault(id(home), set()).add(node.name)
        for name in scope.globals | scope.nonlocals:
            captured.setdefault(id(unit.module), set()).add(name)
            home = unit._home(name, scope)
            if home is not None:
                captured.setdefault(id(home), set()).add(name)
    homes = [(s, s.node.body) for s in unit.scopes.values()
             if isinstance(s.node, F.FunctionDef)]
    if not unit.library:
        homes.append((unit.module, unit.stmts))
    for scope, body in homes:
        names = {n for n in scope.names - scope.globals - scope.nonlocals
                 - captured.get(id(scope), set())
                 if FLOAT in unit.vars.get(unit._key(n, scope), _EMPTY)
                 and {INT, NONE} & unit.vars[unit._key(n, scope)]}
        for s in unit._own(body):
            # A name bound any other way keeps its one slot.
            if isinstance(s, (F.ForStmt, F.ComptimeForStmt)):
                names -= set(unit._target_names(s.target))
            elif isinstance(s, F.AssignStmt) and not isinstance(
                    s.target, F.IdentExpr):
                names -= set(unit._target_names(s.target))
            elif isinstance(s, F.MultiAssignStmt):
                for t in s.targets:
                    names -= set(unit._target_names(t))
            elif isinstance(s, (F.WalrusExpr, F.FunctionDef, F.StructDef)):
                names.discard(s.name)
            elif isinstance(s, F.ComptimeVarStmt):
                names.discard(s.target)
            elif isinstance(s, F.WithItem) and s.alias is not None:
                names -= set(unit._target_names(s.alias))
            elif isinstance(s, F.TryStmt):
                names -= {getattr(h, "name", None) for h in s.handlers or []}
            elif isinstance(s, F.DelStmt):
                for t in s.targets:
                    names -= set(unit._target_names(t))
        for name in sorted(names):
            changed |= _split_name(unit, scope, body, name)
    return changed


def _split_name(unit, scope, body, name) -> bool:
    params = {n for n, _a in unit._params(scope.node)} \
        if scope.node is not None else set()
    current, count, bound = name, 0, name in params
    for i, s in enumerate(body):
        if isinstance(s, F.AugAssignStmt) and isinstance(s.target, F.IdentExpr) \
                and s.target.name == name:
            s = body[i] = split_augmented(s, unit)
        target = s.target if isinstance(s, F.AssignStmt) else None
        here = isinstance(target, F.IdentExpr) and target.name == name \
            or isinstance(s, F.VarDecl) and s.name == name
        reads = s.value if here else s
        for node in unit._own([reads]):
            if isinstance(node, F.IdentExpr) and node.name == name:
                node.name = current
            elif isinstance(node, F.VarDecl) and node.name == name:
                node.name = current
        if here:
            if bound:
                count += 1
                current = f"{name}__rebound{count}"
                while current in scope.names:
                    current += "_"
            bound = True
            if target is not None:
                target.name = current
            else:
                s.name = current
        elif any(isinstance(n, (F.AssignStmt, F.AugAssignStmt))
                 and isinstance(n.target, F.IdentExpr)
                 and n.target.name == current
                 or isinstance(n, F.VarDecl) and n.name == current
                 for n in unit._own([s])):
            bound = True
    return count > 0


#: What a body copied into another unit may be made of. The passes that run
#: before this one have not seen the copy.
_COPIED_STMTS = (F.AssignStmt, F.AugAssignStmt, F.IfStmt, F.WhileStmt, F.ForStmt,
                 F.ReturnStmt, F.ExprStmt, F.PassStmt, F.BreakStmt,
                 F.ContinueStmt, F.AssertStmt, F.RaiseStmt, F.TryStmt)
_COPIED_CALLS = frozenset({"print", "int", "float", "len", "range", "min", "max",
                           "abs", "bool"})
#: And of what may be copied before the passes over containers and strings run.
_COPIED_EARLY = _COPIED_CALLS | {"str", "ord", "chr", "sum", "any", "all",
                                 "sorted", "list", "enumerate", "zip",
                                 "reversed"}


def _literal_display(node) -> bool:
    """Whether `node` is a display of literals a copy can bring in as it is:
    a string, a bool, `None`, a signed number, or a list, tuple, set or dict
    of those, with no name for the copy to have to follow. A bare number is a
    `_Source` constant's already, and an f-string is its own token until its
    fields are nodes, so neither is one of these."""
    if M.is_none_expr(node):
        return True
    if isinstance(node, F.StringLiteral):
        return not M.is_interpolated_literal(node)
    if isinstance(node, F.BoolLiteral):
        return True
    if isinstance(node, F.UnaryOp) and node.op in ("+", "-") \
            and isinstance(node.operand, (F.IntLiteral, F.FloatLiteral)):
        return True
    if isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr)):
        return all(_literal_display(e) for e in node.elements)
    if isinstance(node, F.DictExpr):
        return not node.struct_fields and all(
            _literal_display(k) and _literal_display(v)
            for k, v in node.pairs)
    return False


def _target_bound_names(target):
    """Names an assignment, for, or with target binds at module scope."""
    if isinstance(target, F.IdentExpr):
        return {target.name}
    if isinstance(target, (F.TupleExpr, F.ListExpr)):
        out = set()
        for e in target.elements:
            out |= _target_bound_names(e)
        return out
    if type(target).__name__ == "StarredExpr":
        value = getattr(target, "value", None)
        return _target_bound_names(value) if value is not None else set()
    if isinstance(target, str):
        return {target}
    return set()


def _stmt_bound_names(node):
    """Names `node` may bind in the current module scope, without descending
    into nested FunctionDef/StructDef/LambdaExpr/Comprehension bodies. Used to
    fail closed when a top-level control-flow statement may rebind a name this
    scan tracks."""
    if isinstance(node, list):
        out = set()
        for x in node:
            out |= _stmt_bound_names(x)
        return out
    if not _is_node(node):
        return set()
    # Nested scopes: their bindings are local to them, not module rebinding.
    if isinstance(node, (F.FunctionDef, F.StructDef, F.LambdaExpr,
                         F.Comprehension)):
        # A def/struct binds its own name in the enclosing scope.
        if isinstance(node, (F.FunctionDef, F.StructDef)):
            return {node.name}
        return set()
    out = set()
    if isinstance(node, F.AssignStmt):
        out |= _target_bound_names(node.target)
    elif isinstance(node, F.AugAssignStmt):
        out |= _target_bound_names(node.target)
    elif isinstance(node, F.ForStmt):
        out |= _target_bound_names(node.target)
    elif isinstance(node, F.WithStmt):
        for item in node.items:
            alias = getattr(item, "alias", None)
            if alias is not None:
                out |= _target_bound_names(alias)
    elif isinstance(node, F.VarDecl):
        name = getattr(node, "name", None)
        if name:
            out.add(name)
    elif isinstance(node, F.ImportStmt):
        for mod, alias in (node.extra or [(node.module, node.alias)]):
            bound = alias or (mod.split(".")[0] if mod else None)
            if bound:
                out.add(bound)
    elif isinstance(node, F.FromImportStmt):
        if not node.wildcard:
            for name, alias in node.names:
                bound = alias or name
                if bound and bound != "*":
                    out.add(bound)
    # Walk children for nested control flow, but not into new scopes.
    for f in M._node_field_names(node):
        child = getattr(node, f)
        if isinstance(child, list):
            for x in child:
                if _is_node(x):
                    out |= _stmt_bound_names(x)
        elif _is_node(child):
            out |= _stmt_bound_names(child)
    return out


def _deterministic_branch(stmt):
    """If `stmt` is control flow whose taken branch is statically known
    (e.g. `if True:`), return that branch's statement list. Return None when
    the branch cannot be determined, so callers fail closed."""
    if isinstance(stmt, (F.IfStmt, F.ComptimeIfStmt)):
        truth = _literal_truth(stmt.condition)
        if truth is True:
            return list(stmt.then_body)
        if truth is False:
            for cond, body in stmt.elifs:
                t = _literal_truth(cond)
                if t is True:
                    return list(body)
                if t is False:
                    continue
                return None
            return list(stmt.else_body) if stmt.else_body else []
        return None
    return None


class _Source:
    """What a Python file declares, for `_copied`."""

    def __init__(self, path):
        from formal import imports                     # lazy — cycle
        self.there, self.constants = {}, {}
        #: `{name: statement}` for a module variable bound to a display of
        #: literals (`_literal_display`) and never rebound: `_copied` brings
        #: the statement in with a function that reads it, where a number is
        #: inlined as a constant and anything else cannot be copied at all.
        self.texts = {}
        #: `{name bound here: (path, name)}` for another Python file's function.
        self.imported = {}
        stated, stmts = set(), imports.fresh_statements(path)
        self._scan_top_level(stmts, stated)
        for n in _everything(list(self.there.values())):
            for x in n.names if isinstance(n, F.GlobalStmt) else ():
                self.constants.pop(x, None)
                self.texts.pop(x, None)
        for bound, fn in imports.imported_function_defs(path, stmts).items():
            if getattr(fn, "_home_path", None):
                self.imported[bound] = fn._home_path, fn.name

    def _scan_top_level(self, stmts, stated):
        for s in stmts:
            self._scan_top_stmt(s, stated)

    def _scan_top_stmt(self, s, stated):
        if isinstance(s, (F.FunctionDef, F.StructDef)):
            self.there[s.name] = s
            return
        if isinstance(s, F.AssignStmt) and isinstance(s.target, F.IdentExpr):
            n = s.target.name
            if isinstance(s.value, (F.IntLiteral, F.FloatLiteral)):
                self.constants[n] = s.value
            else:
                self.constants.pop(n, None)
            if _literal_display(s.value):
                self.texts[n] = s
            else:
                self.texts.pop(n, None)
            stated.add(n)
            return
        # Control flow: take a statically-known branch, else fail closed.
        taken = _deterministic_branch(s)
        if taken is not None:
            for sub in taken:
                self._scan_top_stmt(sub, stated)
            return
        # Unknown control flow / other statement: any name it may rebind makes
        # a tracked binding untrustworthy (fail closed).
        rebound = _stmt_bound_names(s)
        if rebound:
            for name in rebound:
                self.constants.pop(name, None)
                self.texts.pop(name, None)


def _copy_name(path, name, told=""):
    stem = "".join(c if c.isalnum() else "_"
                   for c in path.rsplit("/", 1)[-1][:-3])
    # A method's key names its class too (`Box.use`); the copy is one name.
    safe = "".join(c if c.isalnum() else "_" for c in name)
    return f"_fire_from_{stem}_{safe}{told}"


def _declared_name(s):
    """The name a declaration `s` binds where it is placed: a function's or
    class's own, or the variable an assignment binds. None for any other
    statement."""
    if isinstance(s, (F.FunctionDef, F.StructDef)):
        return s.name
    if isinstance(s, F.AssignStmt) and isinstance(s.target, F.IdentExpr):
        return s.target.name
    return None


def _copied(path, name, told=""):
    """`name` of the Python library at `path`, function or class, and what it
    calls, as declarations this unit may hold — with the statements that bind
    the module variables it reads. None if it reads anything else of that
    unit."""
    files, out, todo = {}, {}, [(path, name)]
    texted = {}
    while todo:
        at, n = todo.pop()
        if (at, n) in out:
            continue
        source = files.get(at) or files.setdefault(at, _Source(at))
        s = source.there.get(n)
        if s is None and "." in n:
            # A method, keyed as its class names it: `Box.use` is the method
            # `use` of the class `Box`.
            cls, member = n.split(".", 1)
            st = source.there.get(cls)
            if st is not None:
                s = next((m for m in M.struct_methods(st)
                          if m.name == member), None)
        found = None if s is None else _needs(
            s, source, _COPIED_EARLY if told else _COPIED_CALLS)
        if found is None:
            return None
        needs, texts = found
        out[at, n] = s
        for x in texts:
            texted.setdefault((at, x), None)
        todo += [source.imported.get(x, (at, x)) for x in needs]
    for (at, _n), s in out.items():
        source = files[at]

        def new(x, source=source, at=at):
            if not isinstance(x, F.IdentExpr):
                return x
            if x.name in source.constants:
                return copy.deepcopy(source.constants[x.name])
            if (at, x.name) in texted:
                x.name = _copy_name(at, x.name)
                return x
            home = source.imported.get(x.name, (at, x.name))
            if home in out:
                x.name = _copy_name(*home, told)
            return x
        for n in _everything(s):
            for f in M._node_field_names(n):
                held = getattr(n, f)
                if isinstance(held, list):
                    held[:] = [new(x) for x in held]
                elif isinstance(held, F.IdentExpr):
                    setattr(n, f, new(held))
            if isinstance(n, F.FunctionDef) and n.decorators:
                renamed = []
                for d in n.decorators:
                    if isinstance(d, str) and d.isidentifier():
                        home = source.imported.get(d, (at, d))
                        if home in out:
                            renamed.append(_copy_name(*home, told))
                        else:
                            renamed.append(d)
                    else:
                        renamed.append(d)
                n.decorators = renamed
        # The copy takes the name it was looked up by: a method's key names
        # its class too (`Box.use`), and two classes' same-named methods are
        # two copies.
        s.name = _copy_name(at, _n, told)
        if isinstance(s, F.FunctionDef):
            s._from_library = True
        texts = list(s.body) if isinstance(s, F.FunctionDef) else [
            m.body for m in M.struct_methods(s)]
        M.fold_constant_interpolated_literals(texts)
        M.lower_interpolated_literals(texts)
        if told:
            from formal import text_values as TV             # lazy — cycle
            TV.compose(texts)
            TV.order_sets(texts)
            if any(M.is_interpolated_literal(n) for n in _everything(texts)):
                return None                  # a name of its own to refuse
    made = []
    for at, x in texted:
        stmt = files[at].texts[x]
        stmt.target.name = _copy_name(at, x)
        made.append(stmt)
    if told and made:
        from formal import text_values as TV             # lazy — cycle
        TV.order_sets([s.value for s in made])
    return made + list(out.values())


def _field_nodes(nodes):
    """The expressions that the f-strings in `nodes` read. `_everything` does not
    reach them: an f-string is its text until `lower_interpolated_literals` makes
    its fields nodes, and a copy is made before that."""
    for n in _everything(nodes):
        if M.is_interpolated_literal(n):
            for piece in M.interpolated_print_pieces(n) or ():
                yield from _everything(piece)


def _builtin_exception(name) -> bool:
    """Whether `name` is one of Python's exception classes, which a `raise` in
    a copied body names and which needs no declaration of its own."""
    cls = getattr(builtins, name, None)
    return isinstance(cls, type) and issubclass(cls, BaseException)


def _needs(s, source, calls=_COPIED_CALLS):
    """What the declaration `s` needs brought in with it — the functions and
    classes it names (`needs`, declarations to follow) and the module
    variables it reads (`texts`, statements to bring in) — or None where it
    is not one `_copied` can place."""
    methods, needs, texts = [s], [], []
    if isinstance(s, F.StructDef):
        methods = M.struct_methods(s)
        if s.bases or s.decorators or any(
                getattr(f, "value", None) is not None for f in s.fields):
            return None
    for fn in methods:
        for d in fn.decorators:
            if not isinstance(d, str) or not d.isidentifier():
                return None
            if d in source.there or d in source.imported:
                needs.append(d)
            elif d == "staticmethod":
                # A hint that selects how a method binds its receiver, and the
                # copy is a function of this unit's own with no receiver to
                # bind: the hint rides along inert (`COMPILE_TIME_DECORATOR_NAMES`
                # is why no executor applies it and no refusal stands).
                continue
            else:
                return None
        own = {p[0].lstrip("*") for p in fn.params} | {s.name}
        fields = list(_field_nodes([fn.body, fn.param_defaults]))
        for n in fields:
            # The copy renames the names it reads, and not those inside an
            # f-string's fields: a module's name there cannot be followed.
            if isinstance(n, F.IdentExpr) and (n.name in source.there
                                               or n.name in source.imported
                                               or n.name in source.constants
                                               or n.name in source.texts):
                return None
        nodes = list(_everything([fn.body, fn.param_defaults])) + fields
        for n in nodes:
            if isinstance(n, F.IdentExpr) or isinstance(n, F.WalrusExpr):
                continue
            if type(n).__name__.endswith("Stmt") and not isinstance(
                    n, _COPIED_STMTS) or isinstance(n, (
                        F.FunctionDef, F.StructDef, F.LambdaExpr, F.VarDecl)) \
                    or type(n).__name__.startswith(("Yield", "Await")):
                return None
        # A `try` a copy may carry, in the shapes only. A handler's
        # `exc_type` is TEXT the rename loop below does not reach, so it may
        # name a builtin exception class and nothing else: the one name that
        # means the same thing in the copy as in the library. A user class, a
        # dotted path or a computed type names a declaration the copy cannot
        # carry, so the arm would match nothing it was written to match. A
        # handler that binds (`except E as e`) is refused by name in the
        # build's own walk (`formal/model/module.py`'s `unemitted_handler_arm`),
        # so a copy holding one would refuse the caller's program; refusing it
        # here keeps the copy path from adding that refusal. Both refusals are
        # the fail-closed answer: no copy, and the caller's argument stays the
        # word it was.
        for n in nodes:
            if not isinstance(n, F.ExceptHandler):
                continue
            t = n.exc_type
            if isinstance(t, str):
                held = (t,)
            elif isinstance(t, list):
                held = tuple(t)
            elif t is None:
                held = ()
            else:
                return None      # a computed type: an expression to vouch for
            if not all(isinstance(x, str) and _builtin_exception(x)
                       for x in held):
                return None
            if getattr(n, "name", None):
                return None
        for n in nodes:
            t = getattr(n, "target", None)
            if isinstance(n, F.AssignStmt) and isinstance(t, F.IdentExpr):
                own.add(t.name)
            elif isinstance(t, (F.TupleExpr, F.ListExpr)):
                own.update(e.name for e in t.elements
                           if isinstance(e, F.IdentExpr))
            elif isinstance(t, str):
                own.update(F.for_target_names(t))
        # The exception classes this body raises: the only builtin names
        # that a copy may name without a declaration of its own.
        raised = {v.name for v in (
            r.value.func if isinstance(r.value, F.CallExpr) else r.value
            for r in nodes if isinstance(r, F.RaiseStmt))
            if isinstance(v, F.IdentExpr)}
        for n in nodes:
            if not isinstance(n, F.IdentExpr) or n.name in own \
                    or n.name in ("None", "True", "False", M.FORMAT_FIELD_CALL):
                continue
            if n.name in source.there or n.name in source.imported:
                needs.append(n.name)
            elif n.name in source.texts and n.name not in calls \
                    and not (n.name in raised and _builtin_exception(n.name)):
                # A module variable of its own: its statement is brought in
                # with the copy, and not a declaration to follow. One named
                # as a call or a raise's class stays that builtin's.
                texts.append(n.name)
            elif n.name not in source.constants and n.name not in calls \
                    and not (n.name in raised and _builtin_exception(n.name)):
                return None
    return needs, texts


def _given_kind(held) -> str:
    """One digit for what a caller hands an untyped parameter: a string (`1`),
    a container (`2`), or anything else (`0`, which is not copied for)."""
    if held - _N and held - _N <= _S | _C | _BY:
        return "1"
    if any(isinstance(a, tuple) and a[0] == "box" for a in held):
        return "2"
    return "0"


def _classmethod(fn) -> bool:
    """Whether another unit's `fn` is a `classmethod` of its class: a copy
    made for a call `obj.m(...)` would take the object for the class, so
    `_bring_in` refuses it rather than copy it."""
    return _abi_of(fn).is_method(fn) and any(
        "classmethod" in str(d) for d in getattr(fn, "decorators", ()))


def _bound_method(fn) -> bool:
    """Whether a call `obj.m(...)` reaches another unit's method `fn` with the
    receiver implicit: a method of its class that is neither a `staticmethod`,
    whose first parameter is an ordinary one, nor a `classmethod`."""
    return _abi_of(fn).is_method(fn) and not any(
        kind in str(d) for d in getattr(fn, "decorators", ())
        for kind in ("staticmethod", "classmethod"))


def _typed_given(unit, call, scope) -> str:
    """Which parameters `call` hands a string or a container to, as the end of a
    name, where the function is another Python unit's, declares none of them and
    reads one. A method's receiver is not one of the call's arguments, so its
    parameter is skipped. "" for any other call."""
    fn = unit.callee(call, scope)
    if not isinstance(fn, F.FunctionDef) or fn.name == "__init__" \
            or getattr(fn, "_home_path", None) is None or any(
                isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                for a in call.args):
        return ""
    shape = M.function_param_shape(fn)
    given = [*zip(shape.fixed[1 if _bound_method(fn) else 0:], call.args),
             *((p, v) for k, v in call.kwargs for p in shape.fixed
               if p[0] == k)]
    kinds = {name: _given_kind(unit.of(v)) for (name, ann), v in given
             if ann is None}
    names = {name for name, kind in kinds.items() if kind != "0"}
    if not any(isinstance(n, F.IdentExpr) and n.name in names
               for n in [*_everything(fn.body), *_field_nodes(fn.body)]):
        return ""
    return "_given_" + "".join(kinds.get(name, "0")
                               for name, _ann in shape.fixed)


def bring_texts_in(whole) -> None:
    """A library's `def f(a, b): return a + b` adds two words, and its
    `a == b` compares them. A call that hands it strings or containers — to a
    function, or to a class's method — is made to a copy of it here, where
    their kinds are known."""
    tried = {}
    while whole.python and (whole.foreign() or whole.foreign_structs):
        if not _bring_in(whole.unit(), tried, early=True):
            return
        whole.again()


def _bring_in(unit, tried, early=False) -> bool:
    """A library takes integers, so a call that hands one of its functions a
    float is made to a copy of that function here, where it is read as any other
    of this unit. The same for a class one is constructed with. `early`: a
    string or a container, and functions alone."""
    wanted = []
    for scope in [unit.module, *unit.scopes.values()]:
        if isinstance(scope.node, F.LambdaExpr):
            continue
        body = unit.stmts if scope.node is None else _scope_body(scope)
        for n in unit._own(body):
            holder = None
            if early:
                told = isinstance(n, F.CallExpr) \
                    and _typed_given(unit, n, scope)
                if told:
                    fn = unit.callee(n, scope)
                    if not MV.is_accessor(fn.name) and not _classmethod(fn):
                        wanted.append((n, fn, fn._home_path, False, told))
                    else:
                        M.give_way()    # it takes the address for a number
                continue
            if isinstance(n, (F.AssignStmt, F.AugAssignStmt)) and isinstance(
                    n.target, F.MemberExpr) and (
                        FLOAT in unit.of(n.value)
                        or getattr(n, "op", "") in ("/", "/=")):
                holder = n.target.obj
            elif isinstance(n, F.CallExpr) and isinstance(
                    n.func, F.MemberExpr) and any(
                        FLOAT in unit.of(v)
                        for v in [*n.args, *(v for _k, v in n.kwargs)]):
                holder = n.func.obj
            for a in unit.of(holder) if holder is not None else ():
                if isinstance(a, tuple) and a[0] == "ext":
                    st = unit.foreign[a[1]]
                    if getattr(st, "_home_path", None):
                        wanted.append((n, st, st._home_path, True, ""))
            if not isinstance(n, F.CallExpr) or not any(
                    FLOAT in unit.of(v) or unit.holds_floats(unit.of(v))
                    for v in [*n.args, *(v for _k, v in n.kwargs)]):
                continue
            made = getattr(n.func, "name", None) or getattr(
                n.func, "member", None)
            st = unit.foreign.get(made) if any(
                isinstance(a, tuple) and a[0] == "ext"
                for a in unit.of(n)) else None
            fn = st or unit.callee(n, scope)
            path = getattr(fn, "_home_path", None)
            if path is None or st is None and (
                    MV.is_accessor(fn.name) or _abi_of(fn).is_method(fn)):
                continue
            wanted.append((n, fn, path, st is not None, ""))
    changed, placed = False, set()
    for call, fn, path, is_class, told in wanted:
        name = fn._home_name if _abi_of(fn).is_method(fn) else fn.name
        key = (path, name, told)
        if key not in tried:
            held = _copied(path, name, told)
            have = {n for n in map(_declared_name, unit.stmts) if n}
            if held is not None and is_class and _leaves(unit, name):
                held = None
            if held is not None:
                unit.stmts += [s for s in held
                               if _declared_name(s) not in have]
            tried[key] = None if held is None else _copy_name(
                path, name, told)
        new = tried[key]
        if new is None and early:
            M.give_way()
        if new is None or is_class and key in placed:
            continue
        changed = True
        placed.add(key)
        if not is_class:
            if _bound_method(fn):
                # The receiver the call leaves implicit becomes the copy's
                # first argument.
                call.args = [call.func.obj, *call.args]
            call.func = _at(call, F.IdentExpr, name=new)
            continue
        for n in _everything(unit.stmts):
            if isinstance(n, F.CallExpr) and (
                    getattr(n.func, "name", None) == name
                    or isinstance(n.func, F.MemberExpr)
                    and n.func.member == name
                    and isinstance(n.func.obj, F.IdentExpr)):
                n.func = _at(n, F.IdentExpr, name=new)
    return changed


#: The container shapes a copy of this unit's own function is made for, as
#: `unit.shapes` names them: the shapes `formal/spelled_out.py`'s `==`
#: compares by their elements.
_KIND_SHAPES = ("list", "tuple", "set", "dict")


def copies_for_kinds(whole) -> None:
    """A unit's own `def f(a, b): return a == b`, called with lists in one
    place and numbers in another, compares the lists by their addresses: one
    body is compiled for the kinds every call joins, and the join — a container
    here and a number there — is no kind, so `formal/spelled_out.py` leaves
    the `==` on the words. A call that hands a container to a parameter
    another call hands a number is made to a copy of the function here, one
    per container shape, where the kinds are known: the copy's parameters are
    the container alone, so its `==` is the elements' (`formal/spelled_out.py`
    makes it of them), and the calls that hand numbers keep the original, whose
    `==` is the words'. The same shape `formal/paths.py` settles for the
    structs a name holds, for the containers a parameter is given.

    A copy is made only where every read of the parameter in the body is an
    operand of a `==` or `!=` — the one operation both kinds compile, the
    container's by its elements and the number's by its word — and where the
    name is nowhere a value but the func of a direct call of this unit's own
    plain function. Anything else is left as it was: a word, as it was before."""
    if not whole.python or whole.library:
        return
    counter = [0]
    for _ in range(8):               # a copy's calls may make another mixed
        if not _copy_round(whole, counter):
            return
        whole.again()


def _copy_round(whole, counter) -> bool:
    """One round over the unit's own functions; whether a copy was made."""
    unit = whole.unit()
    changed = False
    for name in sorted(unit.functions):
        fn = unit.defs.get(unit.functions[name])
        if not isinstance(fn, F.FunctionDef) \
                or getattr(fn, "_kind_copy", None) is not None \
                or hasattr(fn, "made_for") \
                or name in unit.imported or getattr(fn, "decorators", None):
            continue
        shape = M.function_param_shape(fn)
        if shape.vararg or shape.kwarg:
            continue
        calls, free = _calls_and_uses(unit, name)
        mixed = _mixed_params(unit, fn, shape, calls)
        if not mixed or free or not _only_compared(fn, unit, mixed) \
                or not _no_inner_scopes(fn):
            continue
        changed |= _copy_for_shapes(unit, fn, name, mixed, calls, counter)
    return changed


def _calls_and_uses(unit, name):
    """`(calls, free)` — the direct calls of `name` written as its bare name,
    and whether the name is read anywhere but as a call's func. A name that is
    a value somewhere has callers nothing lists, and a copy would leave them
    on the original."""
    calls, refs = [], 0
    for n in _everything(unit.stmts):
        if isinstance(n, F.IdentExpr) and n.name == name:
            refs += 1
        elif isinstance(n, F.CallExpr) and isinstance(
                n.func, F.IdentExpr) and n.func.name == name:
            calls.append(n)
    return calls, refs != len(calls)


def _no_inner_scopes(fn) -> bool:
    """Whether the body holds no nested `def` or lambda: a copy is lifted with
    its own closures, and the lift is another build's work to agree on."""
    return not any(isinstance(n, (F.FunctionDef, F.LambdaExpr))
                   for n in _everything(fn.body))


def _mixed_params(unit, fn, shape, calls) -> dict:
    """The unannotated parameters of `fn` that some call hands a container and
    another a number: `{name: index}`."""
    out = {}
    for index, (name, ann) in enumerate(shape.fixed):
        if ann is not None:
            continue
        kinds = [_given_shape(unit, call, index, name, fn) for call in calls]
        if any(k is not None for k in kinds) and any(
                k is None for k in kinds):
            out[name] = index
    return out


def _given_shape(unit, call, index, name, fn):
    """The container shape `call` hands `fn`'s parameter `name`, or None where
    it hands a number, a kind nothing here says, or nothing written there."""
    if any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
           for a in call.args) \
            or any(k is None or str(k).startswith("*")
                   for k, _v in call.kwargs or ()):
        return None
    arg = call.args[index] if index < len(call.args) else next(
        (v for k, v in call.kwargs or () if k == name), None)
    if arg is None:
        return None
    held = unit.of(arg)
    boxes = [a for a in held if isinstance(a, tuple) and a[0] == "box"]
    if len(boxes) == 1 and len(held) == 1:
        shape = unit.shapes.get(boxes[0][1])
        return shape if shape in _KIND_SHAPES else None
    return None


def _only_compared(fn, unit, mixed) -> bool:
    """Whether every read of a mixed parameter in the body is an operand of a
    `==` or `!=`: the operation both kinds compile, the container's by its
    elements and the number's by its word, or a direct argument of a call of a
    function of the same unit (`unit.functions`)."""
    # Collect ids of arguments passed to calls of same-unit functions
    called_args = set()
    for n in _everything(fn.body):
        if isinstance(n, F.CallExpr) and isinstance(n.func, F.IdentExpr):
            if n.func.name in unit.functions:
                for arg in _everything(n.args):
                    called_args.add(id(arg))
                if n.kwargs:
                    for v in _everything(n.kwargs.values()):
                        called_args.add(id(v))
    operands = set()
    for n in _everything(fn.body):
        if isinstance(n, F.BinaryOp) and n.op in ("==", "!="):
            operands.add(id(n.left))
            operands.add(id(n.right))
    return all(
        id(n) in operands or id(n) in called_args
        for n in _everything(fn.body)
        if isinstance(n, F.IdentExpr) and n.name in mixed)


def _copy_for_shapes(unit, fn, name, mixed, calls, counter) -> bool:
    """One copy per container shape every mixed parameter is given together,
    and the calls of that shape made to it. The calls a shape is not every one
    of — a number, a second shape, an argument this build cannot read — keep
    the original, whose `==` is the words' and is right for them: a number
    compares by its word, and a container beside a number compares False by
    its word as CPython answers it."""
    groups = {}
    for call in calls:
        shapes = {_given_shape(unit, call, i, n, fn)
                  for n, i in mixed.items()}
        if len(shapes) == 1 and None not in shapes:
            groups.setdefault(shapes.pop(), []).append(call)
    changed = False
    for shape, group in sorted(groups.items()):
        out = M.copy_nodes([fn])[0]
        counter[0] += 1
        out.name = f"_fire_{name}_for_{shape}_{counter[0]}"
        out._kind_copy = (name, shape)
        unit.stmts.append(out)
        for call in group:
            call.func = _at(call, F.IdentExpr, name=out.name)
        changed = True
    return changed


def _leaves(unit, name) -> bool:
    """Whether an object of the other unit's class `name` is handed to, or comes
    from, code outside this one, or is named here in any way but its
    construction."""
    made = {id(n.func) for n in _everything(unit.stmts)
            if isinstance(n, F.CallExpr)}
    atom = ("ext", name)
    for n in _everything(unit.stmts):
        if isinstance(n, F.IdentExpr) and n.name == name and id(n) not in made:
            return True
        if isinstance(n, F.CallExpr) and atom in unit.of(n) \
                and name not in (getattr(n.func, "name", None),
                                 getattr(n.func, "member", None)):
            f = getattr(n.func, "name", None)
            if f not in unit.functions:
                return True
        if isinstance(n, F.CallExpr) and getattr(
                n.func, "name", None) in unit.imported and any(
                    atom in unit.of(a) for a in n.args):
            return True
        if isinstance(n, F.FunctionDef) and any(
                len(p) > 1 and isinstance(p[1], str) and name in p[1]
                for p in n.params):
            return True
    return False


def is_number_literal(node) -> bool:
    if isinstance(node, F.UnaryOp) and node.op == "-":
        node = node.operand
    return isinstance(node, (F.IntLiteral, F.FloatLiteral))


def spell_defaults(whole) -> None:
    """`f(3)` of a library's `def f(x, r=0.5)` is `f(3, r=0.5)`.

    What a caller outside passes says by its word which number it is. So does a
    default that is passed like one; the word the callee would be given for it
    otherwise is an int's or a float's, and says nothing."""
    if not whole.python or not whole.library and not whole.foreign() \
            and not whole.foreign_structs:
        return
    unit, changed = whole.unit(), False
    held = [(s, _scope_body(s)) for s in unit.scopes.values()]
    for scope, body in [*held, (unit.module, unit.stmts)]:
        for call in list(unit._own(body)):
            if not isinstance(call, F.CallExpr) \
                    or any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                           for a in call.args):
                continue
            called = {fid: bound for fid, bound
                      in unit.sites.get(id(call), {}).items()
                      if fid in unit.opened}
            fn = unit.callee(call, scope)
            bound = fn is not None and (fn.name == "__init__"
                                        or _abi_of(fn).is_method(fn))
            if fn is None and len(called) == 1:
                (fid, bound), = called.items()
                fn = unit.defs[fid]
            if not isinstance(fn, F.FunctionDef) or not fn.param_defaults:
                continue
            names = [name for name, _ann in M.function_param_shape(fn).fixed]
            if bound and not any(
                    "staticmethod" in str(d) for d in fn.decorators):
                names = names[1:]
            given = {*names[:len(call.args)], *(k for k, _v in call.kwargs)}
            for name, value in fn.param_defaults.items():
                if name not in given and is_number_literal(value):
                    call.kwargs.append((name, copy.deepcopy(value)))
                    changed = True
    if changed:
        whole.again()


def _open_doors(unit) -> bool:
    """A library's functions are called from outside with bare words. A
    parameter that also holds a float in here gets a name of its own."""
    changed = False
    for i, fn in enumerate(list(unit.stmts)):
        if not isinstance(fn, F.FunctionDef) or any(
                p[0].startswith("*") for p in fn.params):
            continue
        fid = id(fn)
        if not any((fid, n) in unit.passed for n, _a in unit._params(fn)):
            continue
        # Callers outside keep the name; this unit calls the function itself.
        inner = f"_fire_inner_{fn.name}"
        for scope in unit.scopes.values():
            for n in unit._own(_scope_body(scope)):
                if isinstance(n, F.IdentExpr) and n.name == fn.name \
                        and unit._home(n.name, scope) is unit.module:
                    n.name = inner
        for n in unit._own(unit.stmts):
            if isinstance(n, F.IdentExpr) and n.name == fn.name:
                n.name = inner
        door = copy.copy(fn)
        door.params = list(fn.params)
        door.param_defaults = copy.deepcopy(fn.param_defaults)
        door.body = [_at(fn, F.ReturnStmt, value=_at(
            fn, F.CallExpr, func=_at(fn, F.IdentExpr, name=inner),
            args=[_at(fn, F.IdentExpr, name=p[0]) for p in fn.params],
            kwargs=[]))]
        fn.name = inner
        unit.stmts.append(door)
        changed = True
    for fid, fn in unit.defs.items():
        if not isinstance(fn, F.FunctionDef) or fn.name.startswith(
                "_fire_inner_"):
            continue
        for name, _ann in unit._params(fn):
            key = (fid, name)
            if key not in unit.raw or FLOAT not in unit.vars.get(key, _EMPTY):
                continue
            changed = True
            own = f"{name}__held"
            scopes = [s for s in unit.scopes.values()
                      if unit._home(name, s) is unit.scopes[fid]]
            for s in scopes:
                for n in unit._own(_scope_body(s)):
                    if isinstance(n, F.IdentExpr) and n.name == name \
                            or isinstance(n, (F.VarDecl, F.WalrusExpr)) \
                            and n.name == name:
                        n.name = own
                    elif isinstance(n, F.NonlocalStmt):
                        n.names = [own if x == name else x for x in n.names]
            value = _at(fn, F.IdentExpr, name=name)
            if key in unit.passed:
                value = _at(fn, F.CallExpr, func=_at(
                    fn, F.IdentExpr, name=EITHER), args=[value], kwargs=[])
            fn.body.insert(0, _at(fn, F.AssignStmt, target=_at(
                fn, F.IdentExpr, name=own), value=value))
    return changed


def _scope_body(scope):
    node = scope.node
    if isinstance(node, F.Comprehension):
        return [node.element, node.value, node.generators]
    if isinstance(node, F.StructDef) or node is None:
        return []
    return node.body


def _has_float(stmts) -> bool:
    return _divides(stmts) or any(
        isinstance(n, F.FloatLiteral) for n in _everything(stmts))


def _mixes(unit) -> bool:
    """Whether a library hands out a word that is a float or an integer."""
    return any(FLOAT in t and t & (_I | _T | _S)
               for k, t in unit.vars.items()
               if k[0] == "attr" or k[1] == "return" and k[0] in unit.opened)


def _analysed(stmts, library=False, imported=None, modules=(),
              module_functions=None, foreign_structs=(), probe=False,
              python=True):
    """`(inference, whether the unit is rewritten)`, with `stmts` put in the
    form the rewrite reads."""
    def infer():
        return _Unit(stmts, library, imported, modules, module_functions,
                     foreign_structs, probe, python)

    def converts(unit):
        return _converts(unit, stmts) or library and _mixes(unit)

    unit, tried = infer(), {}
    while python and (unit.imported or unit.module_functions
                      or unit.foreign):
        if not _bring_in(unit, tried):
            break
        unit = infer()
    if converts(unit):
        if _unpack_floats(unit):
            unit = infer()
        if _split_rebound(unit):
            unit = infer()
        if library and _open_doors(unit):
            unit = infer()
    return unit, converts(unit)


def _newly_floats(foreign, structs) -> bool:
    """Whether another unit answers or holds a float its text does not state,
    which a `.mojo` caller was compiled to read as an integer."""
    return any(getattr(fn, "_unstated_float", False) for fn in foreign) or any(
        getattr(st, "_home_path", None) and _abi_of(st).unit is not None
        for st in structs or ())


class Whole:
    """What every name and container of a unit holds, found once, and only if
    `formal/kept_blocks.py` or `formal/key_text.py` has a use for it."""

    def __init__(self, stmts, source_path=None, library=False, imported=None,
                 modules=(), module_functions=None, foreign_structs=()):
        self.library, self.imported = library, imported or {}
        self.python = str(source_path or "").endswith(".py")
        self._module_functions = module_functions or {}
        self.foreign_structs = foreign_structs
        self._found = None
        self._make = lambda: _Unit(
            stmts, library, imported, modules, module_functions,
            foreign_structs, python=self.python,
            every=True)

    def foreign(self) -> list:
        """The functions of other units this one can call."""
        return [*self.imported.values(), *(
            fn for held in self._module_functions.values()
            for fn in held.values())]

    def unit(self):
        if self._found is None:
            self._found = self._make()
        return self._found

    def again(self):
        """The same for statements that have been changed since."""
        self._found = None
        return self


def lower(stmts, source_path=None, library=False, imported=None, modules=(),
          module_functions=None, foreign_structs=()) -> None:
    """Rewrite `stmts` in place. A unit that is not Python is left alone unless
    it uses a Python library that answers floats its declarations do not state;
    its own `/` between integers stays what it was even then."""
    python = str(source_path or "").endswith(".py")
    if any(isinstance(s, F.FunctionDef) and is_helper(s.name) for s in stmts):
        return                                       # this parse has been here
    foreign = list((imported or {}).values()) + [
        fn for held in (module_functions or {}).values()
        for fn in held.values()]
    if not python and not _newly_floats(foreign, foreign_structs):
        return
    if not _has_float(stmts) and not (python and _has_none_compare(stmts)) \
            and not any(
                _abi_of(fn).floats or "Float64" in str(fn.return_type)
                or (_abi_of(fn).strict and _abi_of(fn).tags_none)
                for fn in foreign) \
            and not any(_float_members(st) for st in foreign_structs or ()):
        return
    unit, strict = _analysed(stmts, library, imported, modules,
                             module_functions, foreign_structs, python=python)
    inlined = {n.func.name for st in foreign_structs or ()
               for n in _everything([_Unit._maker(st), st.fields])
               if isinstance(n, F.CallExpr) and isinstance(
                   n.func, F.IdentExpr) and is_helper(n.func.name)}
    if not strict:
        if _declare_floats(unit):
            inlined.add(NW.ORDER)
        stmts += NW.definitions(inlined)
        return
    from formal.number_rewrite import Rewrite          # lazy — cycle
    added = Rewrite(unit, inlined).run()
    clauses = {id(n) for fn in unit.defs.values()        # formal/contracts.py
               for n in _everything(getattr(fn, "decorators", None))}
    for n in _everything(stmts):
        if isinstance(n, F.BinaryOp) and n.op == "/" \
                and python and id(n) not in unit.types \
                and id(n) not in clauses:
            _refuse(f"`{_spell(n)}` is written where this path does not read "
                    f"types, so nothing says what it divides")
    if library:
        _agree(unit, source_path)
    stmts += added


def _declare_floats(unit) -> bool:
    """Say `Float64` where a unit whose floats were always floats has one.
    Answers whether a comparison in it is now a call to `NW.ORDER`."""
    ordered = False
    for fid, fn in unit.defs.items():
        floats = {n for n, _a in unit._params(fn)
                  if unit.slot((fid, n)) == _FL}
        result = unit.vars.get((fid, "return")) == _FL
        if isinstance(fn, F.LambdaExpr):
            fn._float_params, fn._float_result = floats, result
            continue
        fn.params = [(p[0], "Float64") + tuple(p[2:])
                     if p[0] in floats else p for p in fn.params]
        if result and fn.return_type in (None, "", "float"):
            fn.return_type = "Float64"
    for n in _everything(unit.stmts):
        if isinstance(n, F.BinaryOp) and n.op in _MIRROR:
            left, right = unit.of(n.left), unit.of(n.right)
            if {left, right} == {_I, _FL}:
                ordered |= order(n, right == _FL)
    return ordered


# ── what one Python unit tells another ──


class _Abi:
    """What a caller needs to know of a Python library that its declarations do
    not say, from the inference its own build makes."""

    def __init__(self, path=None, stmts=None):
        self.path, self.strict, self.floats = path, False, False
        self.tags_none = False
        self.unit = None
        self.fields: dict = {}
        self.shown: set = set()
        self._results, self._every = {}, None
        self._names: dict = {}
        self._methods: set = set()
        self._stored: dict = {}
        if stmts is None:
            return
        from formal import imports                     # lazy — cycle
        unit, self.strict = _analysed(
            stmts, True, imports.imported_function_defs(path, stmts), (),
            imports.imported_module_function_defs(path, stmts), (), probe=True)
        self._again = lambda: _Unit(
            unit.stmts, True, unit.imported, (), unit.module_functions,
            probe=True, every=True)
        names = self._names = {}
        for s in unit.stmts:
            if isinstance(s, F.FunctionDef):
                names[id(s)] = s.name
            elif isinstance(s, F.StructDef):
                for m in M.struct_methods(s):
                    names[id(m)] = f"{s.name}.{m.name}"
                    self._methods.add(names[id(m)])
        self._results = self._answered(unit)
        self.shown = {(names[f].split(".")[-1] if f != "attr" else f, n)
                      for f, n in unit.shown if f == "attr" or f in names}
        self.fields = {k[1]: self._described(unit, held)
                       for k, held in unit.vars.items()
                       if k[0] == "attr" and (FLOAT in held
                                              or unit.holds_floats(held))}
        self.tags_none = any(_tagged_none(t) for t, _p in
                             self._results.values()) or any(
            _tagged_none(t) for t in self.fields.values())
        for s in unit.stmts:
            maker = _Unit._maker(s) if isinstance(s, F.StructDef) else None
            for k, held in unit.vars.items() if maker is not None else ():
                for a in held if k[0] == "attr" else ():
                    if isinstance(a, tuple) and a[0] == "par" \
                            and a[1] == id(maker):
                        self._stored.setdefault(s.name, {}).setdefault(
                            a[2], []).append(k[1])
        self.unit = unit if self.strict and self.fields else None
        self.floats = bool(self.fields) or "'float'" in repr(self._results)

    def _answered(self, unit, every=False) -> dict:
        out = {}
        for fid, name in self._names.items():
            held = unit.vars.get((fid, "return"), _EMPTY)
            pars = {a[2] if a[1] == fid else a[1:] for a in held
                    if isinstance(a, tuple) and a[0] == "par"
                    and a[1] in (fid, "attr")}
            out[name] = (self._described(unit, held, every=every), pars)
        return out

    def _ask_everything(self) -> None:
        """The second inference, which tells more and is made when asked for.
        Libraries that import each other learn nothing of the later one."""
        if self._every is None:
            self._every, self._held = {}, {}
            if self._names:
                unit = self._again()
                self._every = self._answered(unit, True)
                self._held = {k[1]: self._described(unit, held, every=True)
                              for k, held in unit.vars.items()
                              if k[0] == "attr"}

    @property
    def held(self) -> dict:
        """Every field of its classes, with every container in it."""
        self._ask_everything()
        return self._held

    def known(self, fn):
        return getattr(fn, "_home_name", None) in self._results

    def result(self, fn, every=False):
        """`(types, the parameters whose own words it is made of)`."""
        if every:
            self._ask_everything()
        return (self._every if every else self._results).get(
            getattr(fn, "_home_name", None), (_T, set()))

    def stored(self, name):
        """`{parameter: [fields]}` for the constructor of class `name`."""
        return self._stored.get(name, {})

    def tag_fields(self, st):
        """The stores an importer makes for itself, in the words the library
        reads: a class's constructor and its fields' defaults are inlined where
        an object is made."""
        from formal.number_rewrite import Rewrite      # lazy — cycle
        if self.unit is None:
            return
        work = Rewrite(self.unit)
        maker = _Unit._maker(st)
        for s in M.iter_nodes(maker.body if maker is not None else []):
            if not (isinstance(s, F.AssignStmt)
                    and isinstance(s.target, F.MemberExpr)):
                continue
            slot = self.fields.get(s.target.member, _EMPTY)
            ann = dict(self.unit._params(maker)).get(
                getattr(s.value, "name", None))
            types = scalars(self.unit._annotation(ann) or _T)
            if rep(slot) != RAW and (isinstance(s.value, F.IdentExpr)
                                     or work.is_literal(s.value)):
                s.value = work.to(s.value, _FL if isinstance(
                    s.value, F.FloatLiteral) else _N if M.is_none_expr(
                        s.value) else types, rep(slot))
        for f in st.fields:
            name = getattr(f, "name", None) or getattr(
                getattr(f, "target", None), "name", None)
            slot = self.fields.get(name, _EMPTY)
            if rep(slot) == RAW:
                continue
            value = getattr(f, "value", None)
            if work.is_literal(value):
                f.value = work.to(value, _FL if isinstance(
                    value, F.FloatLiteral) else _N if M.is_none_expr(value)
                    else _I, rep(slot))

    @staticmethod
    def _described(unit, types, depth=0, every=False):
        """`types` in terms another unit can read. A container is
        `("box", which, elements, keys, one for each item or None)`, and there
        is one of each kind: `_level` gave those that one read may reach the
        same words."""
        out, kinds = set(), {}
        for a in types:
            if isinstance(a, str):
                out.add(a)
            elif a[0] == "obj":
                out.add(("ext", a[1]))
            elif a[0] == "box" and depth < 4 and (
                    every or unit.holds_floats(frozenset({a}))):
                kinds.setdefault(unit.shapes.get(a[1]), []).append(
                    unit.boxes[a[1]])
            elif a[0] != "par":
                out.add(TOP)
        for which, boxes in kinds.items():
            elem, k = (_Abi._described(unit, frozenset().union(*held),
                                       depth + 1, every)
                       for held in ([b.elem for b in boxes],
                                    [b.key for b in boxes]))
            items = [b.items for b in boxes]
            if None in items or len({len(i) for i in items}) > 1:
                items = None
            else:
                items = tuple(_Abi._described(
                    unit, frozenset().union(*at), depth + 1, every)
                    for at in zip(*items))
            out.add(("box", which, elem, k, items))
        return frozenset(out)

    def is_method(self, fn):
        return getattr(fn, "_home_name", None) in self._methods


def answer(fn):
    """What a call of another Python unit's `fn` answers, where every call
    answers one kind of value and `fn` declares none: `STR` (a `bytes` too,
    which the model classifies as text and whose word is the same, or None,
    which is the word 0), `BOOL`, `NONE`, or `("box", whether it is a dict,
    what a loop over it binds, whether each place is known by itself)`."""
    if fn is None or getattr(fn, "return_type", None) \
            or not getattr(fn, "_home_name", None) \
            or getattr(fn, "is_generator", False) \
            or getattr(fn, "is_async", False) or fn.decorators:
        return None
    held = _abi_of(fn).result(fn, every=True)[0]
    if held and held <= _S | _N | _BY and (STR in held or BYTES in held):
        return STR
    boxes = [a for a in held if isinstance(a, tuple) and a[0] == "box"]
    if boxes and len(boxes) == len(held) \
            and len({b[1] == "dict" for b in boxes}) == 1:
        pairs = boxes[0][1] == "dict"
        return ("box", pairs, frozenset().union(
            *[b[3 if pairs else 2] for b in boxes]),
            all(b[4] is not None for b in boxes))
    return next((a for a in (BOOL, NONE) if held == {a}), None)


_NO_ABI = _Abi()
_ABIS: dict = {}
_BUSY: set = set()


def _abi_of(node) -> _Abi:
    """The `_Abi` of the unit that declares this function or class."""
    path, key = getattr(node, "_home_path", None), getattr(node, "_home", None)
    if path is None:
        return _NO_ABI
    if key not in _ABIS:
        from formal import imports                     # lazy — cycle
        _ABIS[key] = _NO_ABI                           # an import cycle
        _ABIS[key] = _Abi(path, imports.fresh_statements(path))
    return _ABIS[key]


def _agree(unit, path) -> None:
    """Refuse a library whose callers would read a result as another word."""
    from formal import imports                         # lazy — cycle
    declared = {}
    for s in imports.module_statements(str(path)):
        for fn in M.struct_methods(s) if isinstance(s, F.StructDef) else [s]:
            if isinstance(fn, F.FunctionDef):
                declared[getattr(fn, "_home_name", fn.name)] = fn
    for s in unit.stmts:
        for fn in M.struct_methods(s) if isinstance(s, F.StructDef) else [s]:
            if not isinstance(fn, F.FunctionDef):
                continue
            name = f"{s.name}.{fn.name}" if isinstance(s, F.StructDef) \
                else fn.name
            if name not in declared:
                continue
            said = _abi_of(declared[name]).result(declared[name])[0]
            if rep(said) != rep(unit.slot((id(fn), "return"))):
                _refuse(f"`{name}` answers {_words(unit.slot((id(fn), 'return')))}"
                        f" here, and a unit that imports it is told "
                        f"{_words(said)}")


def declare_results(stmts, path) -> None:
    """Mark a Python library's functions with where they are from, and say
    `-> Float64` on each that answers a float.

    An importer reads the library's declarations, not its bodies, and Python
    source need not declare what `return n / 2` makes."""
    if not path.endswith(".py") or any(
            isinstance(s, F.FunctionDef) and is_helper(s.name) for s in stmts):
        return                              # `lower` leaves it as it is too
    key = (path, id(stmts))
    for s in stmts:
        if isinstance(s, F.StructDef):
            s._home_path, s._home = path, key
        for fn in M.struct_methods(s) if isinstance(s, F.StructDef) else [s]:
            if isinstance(fn, F.FunctionDef):
                fn._home_path, fn._home = path, key
                fn._home_name = f"{s.name}.{fn.name}" \
                    if isinstance(s, F.StructDef) else fn.name
    if not _has_float(stmts) or path in _BUSY:
        return
    _BUSY.add(path)
    try:
        for s in stmts:
            for fn in M.struct_methods(s) if isinstance(s, F.StructDef) \
                    else [s]:
                if not isinstance(fn, F.FunctionDef):
                    continue
                abi = _abi_of(fn)
                types = abi.result(fn)[0]
                if types == _FL and fn.return_type in (None, "", "float") \
                        or abi.strict and FLOAT in types:
                    fn._unstated_float = abi.strict \
                        and fn.return_type != "Float64"
                    fn.return_type = "Float64"
            if isinstance(s, F.StructDef):
                _abi_of(s).tag_fields(s)
    finally:
        _BUSY.discard(path)
