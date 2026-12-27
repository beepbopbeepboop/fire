"""A Python program compiled with values that say what they are.

A formal value is one 64-bit word and its kind is read from the source. That is
the right word for most code here and no word at all for a good deal of ordinary
Python: `print(f(x))` where `f` answers a string or a number, a list that is
sorted, printed or outlives the function that made it, a string built at run
time, a function kept in a variable. Each of those is refused by name.

Such a program is compiled by this module instead: every value is a word that
carries its kind, and every operation is a call of a function in
`formal/object_runtime.py` that looks at it. So nothing here guesses a kind, and
an operation CPython raises for stops the program with that exception's name.

**It is a second try** (`retrying_with_objects`), so a program that builds
without it is the same image it always was, and as fast. One exception goes
here first: a program that keeps values of different kinds in one place
(`formal/mixed_kinds.py`), which the first build takes for one kind. If it is
not compiled here either, the first build answers as before.

Either way this is only for a whole program: a `.py` file built as an executable
without proofs that does something at its top level. Whatever this module does
not compile (`_Declined`) leaves the first refusal as the answer; with proofs
asked for, that refusal stands as well.

What the parser of this tree leaves out of a program is put back by
`formal/python_source.py`, and the modules it can import are the ones of
`formal/python_modules.py` and a part of `sys`.

The output is source text in the dialect both backends compile. A Python
function becomes a function of words; a variable an inner function also uses
lives in a cell that both hold; a module variable is a word in one block."""

import _string
import ast
import builtins
import functools
import os
import re
import shutil
import string
import sys
import tempfile

import fire_compiler as F

from formal import model as M
from formal import number_words as NW
from formal import object_modules
from formal import object_runtime as R
from formal import python_classes
from formal import python_collections as PC
from formal import python_identity as PI
from formal import python_match
from formal import python_modules as PM
from formal import python_source as S
from formal import wide_integers as WI
from formal.python_source import Declined as _Declined

P = R.PREFIX
_BINARY = {"+": "add", "-": "sub", "*": "mul", "/": "truediv",
           "//": "floordiv", "%": "mod", "**": "pow", "<<": "lshift",
           ">>": "rshift", "@": "matmul"}
_BITS = {"&": 0, "|": 1, "^": 2}
_NAMES_OF_BITS = {"&": "and", "|": "or", "^": "xor"}
#: The methods of a string that answer with it where nothing is to be done.
_UNCHANGED = frozenset((
    "strip", "lstrip", "rstrip", "replace", "ljust", "rjust", "center",
    "zfill", "removeprefix", "removesuffix", "expandtabs", "split", "rsplit",
    "splitlines", "partition", "rpartition"))
#: What `slice` and `range` objects keep, by the word they keep it in.
_PARTS = {"start": 1, "stop": 2, "step": 3}
_ORDER = {"<": 0, "<=": 1, ">": 2, ">=": 3}
#: What the code around an operation does itself with two small integers, whose
#: words are `R.ZERO` + n: `+ - *` leave a word outside the small ones for the
#: runtime to do over, and the others cannot.
_INLINE = {"+": "{a} + {n}", "-": "{a} - {n}",
           **{op: f"({{m}} {op} {{n}}) + {R.ZERO}"
              for op in ("*", "//", "%", "&", "|", "^")}}
_CONVERSIONS = {"r": "repr", "s": "str", "a": "ascii"}
_COMPARE = ("==", "!=", "is", "is not", "in", "not in", *_ORDER)
_KIND_OF_TYPE = {name: k for k, name in sorted(R.TYPE_NAMES.items(),
                                               reverse=True)
                 if name in vars(builtins)}
#: The methods of an instance the runtime looks for itself, at fixed places.
_FIRST_SLOT = 3
_OWN_SLOTS = ("__repr__", "__str__", "__init__", "args")
#: Names of builtins CPython has two of.
_ALIASES = {"IOError": "OSError", "EnvironmentError": "OSError"}
_MOST_PARAMETERS = 24

#: `{method: [(kinds, parameters)]}`; a parameter is `(name, default)`, with no
#: name where Python takes it by position only and no default where it needs one.
_NONE = str(R.NONE)
_SPAN = [("", None), ("", _NONE), ("", _NONE)]
_STR, _SEQ, _WHOLE = (4,), (R.LIST, R.TUPLE), (1, 2)
_DICT, _SET, _SETS = (R.DICT,), (R.SET,), (R.SET, R.FROZENSET)
#: Instead of parameters: the function takes the call as it is.
_ANY = None
_METHODS = {
    **{n: [(_STR, "str_" + n, [])] for n in (
        "upper", "lower", "swapcase", "title", "capitalize", "isdigit",
        "isalpha", "isalnum", "isspace", "isidentifier", "isupper",
        "islower", "istitle", "isdecimal", "isnumeric", "isprintable",
        "isascii", "casefold")},
    "expandtabs": [(_STR, "str_expandtabs", [("tabsize", f"{P}int(8)")])],
    **{n: [(_STR, "str_" + n, [("", _NONE)])]
       for n in ("strip", "lstrip", "rstrip")},
    **{n: [(_STR, "str_" + n, _SPAN)]
       for n in ("find", "rfind", "rindex", "startswith", "endswith")},
    **{n: [(_STR, "str_" + n, [("", None)])] for n in (
        "partition", "rpartition", "join", "zfill", "removeprefix",
        "removesuffix")},
    **{n: [(_STR, "str_" + n, [("", None), ("", f'{P}say(" ")')])]
       for n in ("ljust", "rjust", "center")},
    **{n: [(_STR, "str_" + n, [("sep", _NONE), ("maxsplit", f"{P}int(-1)")])]
       for n in ("split", "rsplit")},
    "splitlines": [(_STR, "str_splitlines", [("keepends", str(R.FALSE))]),
                   ((R.BYTES,), "bytes_splitlines", [("keepends", str(R.FALSE))])],
    "replace": [(_STR, "str_replace", [("", None), ("", None),
                                       ("count", f"{P}int(-1)")])],
    "index": [(_STR, "str_index", _SPAN), (_SEQ, "list_index", _SPAN),
              ((13,), "range_index", [("", None)])],
    "count": [(_STR, "str_count", _SPAN),
              (_SEQ, "list_count", [("", None)]),
              ((13,), "range_count", [("", None)])],
    "is_integer": [((1, 2, 3), "is_integer", [])],
    "bit_length": [(_WHOLE, "bit_length", [])],
    "bit_count": [(_WHOLE, "bit_count", [])],
    "conjugate": [((1, 2, 3), "pos", [])],
    "as_integer_ratio": [(_WHOLE, "int_ratio", []),
                         ((3,), "float_ratio", [])],
    "to_bytes": [(_WHOLE, "int_to_bytes", [
        ("length", f"{P}int(1)"), ("byteorder", f'{P}say("big")'),
        ("signed", str(R.FALSE))])],
    "from_bytes": [((R.TYPE,), "int_from_bytes", [
        ("bytes", None), ("byteorder", f'{P}say("big")'),
        ("signed", str(R.FALSE))])],
    "append": [((R.LIST,), "list_append", [("", None)])],
    "extend": [((R.LIST,), "list_extend", [("", None)])],
    "insert": [((R.LIST,), "list_insert", [("", None), ("", None)])],
    "pop": [((R.LIST,), "list_pop", [("", f"{P}int(-1)")]),
            (_DICT, "dict_pop", [("", None), ("", str(R.UNBOUND))]),
            (_SET, "set_pop", [])],
    "remove": [((R.LIST,), "list_remove", [("", None)]),
               (_SET, "set_remove", [("", None)])],
    "reverse": [((R.LIST,), "list_reverse", [])],
    "copy": [((R.LIST,), "list_copy", []), (_DICT, "dict_copy", []),
             (_SETS, "set_copy", [])],
    "clear": [((R.LIST,), "list_clear", []), (_DICT, "dict_clear", []),
              (_SET, "set_clear", [])],
    "sort": [((R.LIST,), "sort", [("key", _NONE), ("reverse",
                                                   str(R.FALSE))])],
    **{n: [(_DICT, "dict_" + n, [])]
       for n in ("keys", "values", "items", "popitem")},
    **{n: [(_DICT, "dict_" + n, [("", None), ("", _NONE)])]
       for n in ("get", "setdefault")},
    "fromkeys": [((R.TYPE, R.DICT), "dict_fromkeys",
                  [("", None), ("", _NONE)])],
    "send": [((R.ITER,), "gen_send", [("", None)])],
    "throw": [((R.ITER,), "gen_throw", [("", None)])],
    "close": [((R.ITER,), "gen_close", [])],
    "update": [(_DICT, "dict_update", _ANY), (_SET, "set_update", _ANY)],
    **{n: [(_SET, "set_" + n, [("", None)])]
       for n in ("add", "discard", "symmetric_difference_update")},
    **{n: [(_SETS, "set_" + n, [("", None)])] for n in (
        "symmetric_difference", "issubset", "issuperset", "isdisjoint")},
    **{n: [(_SETS, "set_" + n, _ANY)]
       for n in ("union", "intersection", "difference")},
    **{n: [(_SET, "set_" + n, _ANY)]
       for n in ("intersection_update", "difference_update")},
}
#: The methods of a string that bytes have too, with the same parameters.
_OF_BYTES = frozenset(
    n for n, held in _METHODS.items() if held[0][0] == _STR
    and hasattr(bytes, n)) - {"isascii", "splitlines"}
_METHODS |= {
    "encode": [(_STR, "str_encode", [("encoding", f'{P}say("utf-8")'),
                                     ("errors", f'{P}say("strict")')])],
    "decode": [((R.BYTES,), "bytes_decode", [
        ("encoding", f'{P}say("utf-8")'), ("errors", f'{P}say("strict")')])],
    "hex": [((R.BYTES,), "bytes_hex", [])],
    "write": [((R.STREAM,), "stream_write", [("", None)])],
    "flush": [((R.STREAM,), "stream_flush", [])]}
#: The calls in the text of a program that has a dict or a set anywhere.
_MAKES_HASHED = re.compile(
    rf"{P}(?:(?:dict|set_new|set_from|rest_keywords)\(|type_of_kind\("
    rf"(?:{R.DICT}|{R.SET}|{R.FROZENSET})\))")
#: Keyword-only parameters of the methods above.
_BY_KEYWORD = {"sort": 2, "to_bytes": 1, "from_bytes": 1}


def _const(n) -> str:
    return f"({n})" if n < 0 else str(n)


def _is_plain(text: str) -> bool:
    return text.isascii() and "\0" not in text


_ESCAPE = re.compile(r"\\(?:u(d[89a-f][0-9a-f]{2})|U0000(d[89a-f][0-9a-f]{2})"
                     r"|.)", re.I | re.S)


def _decoded(literal) -> str:
    """The text of `literal`. The reader of this tree keeps the escape of a lone
    surrogate as it is written, which has no UTF-8 encoding; Python makes it
    the one character."""
    if literal.is_raw:
        return F.decoded_literal(literal)
    out, at = [], 0
    for m in _ESCAPE.finditer(literal.value):
        code = m.group(1) or m.group(2)
        if code:
            out += [F.decode_c_escapes(literal.value[at:m.start()]),
                    chr(int(code, 16))]
            at = m.end()
    return "".join(out) + F.decode_c_escapes(literal.value[at:])


def _quoted(text: str) -> str:
    if not _is_plain(text):
        raise _Declined("a name outside ASCII")
    out = []
    for c in text:
        if c in '\\"':
            out.append("\\" + c)
        elif c in "\n\t\r":
            out.append({"\n": "\\n", "\t": "\\t", "\r": "\\r"}[c])
        elif c < " " or c == "\x7f":
            out.append(f"\\x{ord(c):02x}")
        else:
            out.append(c)
    return '"' + "".join(out) + '"'


def _call(name, *args) -> str:
    return f"{P}{name}({', '.join(str(a) for a in args)})"


def _atom(code: str) -> bool:
    return "(" not in code or code.lstrip("(-").rstrip(")").isdigit()


def _nested(node):
    return isinstance(node, (F.FunctionDef, F.LambdaExpr)) or isinstance(
        node, F.Comprehension) and node.kind == "generator"


def _fields(node):
    """The values under `node`, dicts included."""
    for name in M._node_field_names(node):
        held = getattr(node, name)
        yield from held.values() if isinstance(held, dict) else (held,)


class _Scope:
    """What one function binds. A list comprehension is a scope whose names are
    kept in the function around it (`host`), and a guarded block (`block`) is a
    function of the image that binds nothing: its names are the ones of the
    Python function it is written in (`function`)."""

    def __init__(self, node, parent, inline=False, block=False):
        self.block = block
        self.node, self.parent, self.inline = node, parent, inline
        self.host = parent.host if inline else self
        self.names, self.globals, self.nonlocals = {}, set(), set()
        self.cells, self.free = set(), {}
        self.owner = None

    def function(self):
        s = self
        while s.inline or s.block:
            s = s.parent
        return s

    def bind(self, name):
        if self.block:
            self.parent.bind(name)
            return
        if name not in self.globals and name not in self.nonlocals:
            self.names.setdefault(name, None)

    def home(self, name):
        """The scope whose variable `name` is here, or None for a builtin."""
        s = self
        while s is not None:
            if name in s.globals:
                return s.top()
            if name in s.names and name not in s.nonlocals:
                return s
            s = s.parent
        return None

    def top(self):
        s = self
        while s.parent is not None:
            s = s.parent
        return s


class _Flat:
    """A loop a generator stops in: where `break` and `continue` go on."""

    def __init__(self, after, again):
        self.after, self.again = after, again


class _Function:
    """The text of one function of the image."""

    def __init__(self, scope, head):
        self.scope, self.head = scope, head
        self.lines, self.depth, self.count = [], 1, 0
        self.bound: set = set()
        self.loops: list = []
        #: `(loops around it, name, scope)` of each `except … as name` the
        #: statement compiled is in, which leaving it unbinds.
        self.caught: list = []
        #: In a function that a `yield` can stop: the variable that keeps the
        #: step it goes on at, and how many steps there are.
        self.step, self.steps = None, 0

    def add(self, line):
        self.lines.append("    " * self.depth + line)

    def temp(self, code) -> str:
        self.count += 1
        self.add(f"t{self.count}: Int = {code}")
        return f"t{self.count}"


class _Program:
    def __init__(self, stmts, source="", first=False, renamed=lambda e: e):
        self.stmts = stmts = _Lift(stmts).stmts
        self.origins: dict = {}             # of a function, for `is`
        #: Whether it matters that CPython answers `s.strip()` with `s` itself
        #: where nothing is to be done.
        self.asks_identity = any(
            isinstance(n, F.BinaryOp) and n.op in ("is", "is not")
            and not any(M.is_none_expr(x) or isinstance(x, F.BoolLiteral)
                        for x in (n.left, n.right))
            or isinstance(n, F.CompareChain)
            and set(n.ops) & {"is", "is not"} for n in M.iter_nodes(stmts))
        #: `{name: (its module, its name there)}` of a library's variables.
        self.identities = {
            **object_modules.identities(source),
            **{s.name: (PM.HOMES.get(s.name) or s.name.rpartition(".")[0],
                        s.name.rpartition(".")[2])
               for s in stmts if "." in (getattr(s, "name", None) or "")}}
        #: `{number of a function: (its module, its qualified name)}`.
        self.functions_of: dict = {}
        self.source = source
        self.renamed = renamed              # for the expressions in f-strings
        #: What says `is` of two equal numbers where `python_identity` does not
        #: know. The build that has the kinds from the source says whether they
        #: are one word, so a program that comes here instead of it (`first`)
        #: hears that and is not stopped.
        self.same = "same_word" if first else "same"
        self.sys: set = set()               # the names of the module `sys`
        self.functions: list = []
        self.scopes: dict = {}
        self.ids: dict = {}
        self.slots = {n: _FIRST_SLOT + i for i, n in enumerate(_OWN_SLOTS)}
        self.methods: dict = {}             # method name -> function name
        self.builtins: dict = {}            # builtin used as a value -> id
        self.literals: dict = {}            # text outside ASCII -> its place
        self.integers: dict = {}            # one past 64 bits -> its number
        self.types: set = set()             # types used as values
        self.enter: list = []
        self.blocks: list = []              # what enters each guarded block
        self.in_fields: set = set()         # the calls inside f-strings
        #: Whether the program needs exceptions as objects.
        self.raises = False
        #: The variable that holds what a handler caught, `{id: name}` of the
        #: handler or of a bare `raise` in it. No Python name starts so.
        self.held: dict = {}
        self.handling: list = []            # the handlers around a statement
        self.guards = 0                     # and how many guarded blocks
        #: Whether a generator can be left where closing it does something.
        self.closes = False
        self.module = _Scope(None, None)
        self.classes = {s.name: s for s in stmts if isinstance(s, F.StructDef)}
        #: Those inside functions, `{id of one: the scope it is made in}`.
        self.inner_classes: dict = {}
        self.looped = _in_loops(stmts)
        #: The methods of these classes an operation calls (`R.SPECIAL`).
        self.special = {m.name for c in self._structs()
                        for m in c.methods if m.name in R.SPECIAL
                        and not getattr(m, "_synthesized", False)}
        self.raises = bool(self.special & {"__next__", "__getitem__"})
        if "__eq__" in self.special:
            self.special.add("__hash__")
        self._declare(stmts, self.module)
        self._resolve(stmts, self.module)
        self.globals = {n: i for i, n in enumerate(self.module.names)}
        self.direct = self._direct()
        self.fn = None

    # ── names ──

    def _declare(self, node, scope):
        """Give `scope` the names bound under `node`, and make inner scopes."""
        if isinstance(node, (list, tuple)):
            for x in node:
                self._declare(x, scope)
            return
        if not hasattr(node, "__dataclass_fields__"):
            return
        if isinstance(node, F.StructDef):
            scope.bind(node.name)
            if scope is not self.module:
                self.inner_classes[id(node)] = scope
                if self._asks_super(node):
                    if id(node) in self.looped:
                        raise _Declined("super() in a class made in a loop")
                    scope.bind(self._hidden_class(node))
            for f in node.fields:
                self._declare(getattr(f, "value", None), scope)
            for m in node.methods:
                self._declare(list(m.param_defaults.values()), scope)
                self._inner(m, scope).owner = node
            return
        if isinstance(node, F.ImportStmt):
            made = [(node.module, node.alias), *(node.extra or [])]
            if scope is not self.module or node.lazy or node.decorators \
                    or any(module != "sys" for module, _alias in made) \
                    and not S.is_said_only(node):
                raise _Declined("an import")
            self.sys.update(alias or module for module, alias in made
                            if module == "sys")
            return
        if isinstance(node, F.FromImportStmt):
            if not S.is_said_only(node):
                raise _Declined("an import")
            return
        if isinstance(node, F.FunctionDef):
            scope.bind(node.name)
        if isinstance(node, (F.FunctionDef, F.LambdaExpr)):
            self._declare([v for _n, v in _defaults_of(node)], scope)
            self._declare(_decorators(node), scope)
            self._inner(node, scope)
            return
        if isinstance(node, F.Comprehension):
            self._declare(node.generators[0].iterable, scope)
            inner = self.scopes[id(node)] = _Scope(
                node, scope, inline=node.kind != "generator")
            for i, g in enumerate(node.generators):
                for name in _names_of(M.for_target_tree(g.target)):
                    inner.bind(name)
                if i:
                    self._declare(g.iterable, inner)
                self._declare(g.conditions, inner)
            self._declare([node.element, node.value], inner)
            return
        if isinstance(node, F.TryStmt):
            self._declare_try(node, scope)
            return
        if isinstance(node, F.WithStmt):
            if node.is_async:
                raise _Declined("async")
            for i, item in enumerate(node.items):
                self._declare(item.expr, scope)
                if item.alias is not None:
                    scope.bind(_alias(item))
                scope = self._block_scope((id(node), i), scope)
            self._guarded_names(node.body, scope)
            return
        if isinstance(node, F.RaiseStmt) and node.value is None:
            if not self.handling:
                raise _Declined("a bare raise outside a handler")
            self.held[id(node)] = self.held[id(self.handling[-1])] = \
                self._holder(self.handling[-1], scope)
        if isinstance(node, (F.GlobalStmt, F.NonlocalStmt)):
            scope = scope.function()
        if isinstance(node, F.GlobalStmt):
            if set(node.names) & set(scope.names):
                raise _Declined("a name used before its `global`")
            scope.globals.update(node.names)
            for n in node.names:
                self.module.bind(n)
        elif isinstance(node, F.NonlocalStmt):
            scope.nonlocals.update(node.names)
        elif isinstance(node, (F.AssignStmt, F.AugAssignStmt)):
            self._bind_target(node.target, scope)
        elif isinstance(node, F.MultiAssignStmt):
            for t in node.targets:
                self._bind_target(t, scope)
        elif isinstance(node, F.VarDecl):
            scope.bind(node.name)
        elif isinstance(node, F.WalrusExpr):
            s = scope
            while s.inline or isinstance(s.node, F.Comprehension):
                s = s.parent
            s.bind(node.name)
        elif isinstance(node, F.ForStmt):
            for name in _names_of(M.for_target_tree(node.target)):
                scope.bind(name)
        elif isinstance(node, F.DelStmt):
            for t in node.targets:
                self._bind_target(t, scope)
        elif isinstance(node, F.StringLiteral) \
                and M.is_interpolated_literal(node):
            held = self._field_nodes(self._pieces(node))
            self.in_fields.update(id(n) for n in M.iter_nodes(held)
                                  if isinstance(n, F.CallExpr))
            self._declare(held, scope)
        elif type(node) not in _KNOWN:
            raise _Declined(type(node).__name__)
        for held in _fields(node):
            self._declare(held, scope)

    def _inner(self, fn, scope):
        inner = self.scopes[id(fn)] = _Scope(fn, scope)
        for name in _parameters(fn).names:
            inner.names[name] = "parameter"
        around, self.handling, self.guards = (
            self.handling, self.guards), [], 0
        if isinstance(fn, F.LambdaExpr) and _yields(fn.body):
            raise _Declined("a generator")
        if isinstance(fn, F.FunctionDef) and _yields(fn.body):
            inner.names[_SENT] = None
            self._declare(fn.body, self._block_scope(
                (id(fn), "steps"), inner))
        else:
            self._declare(fn.body, inner)
        self.handling, self.guards = around
        return inner

    def _block_scope(self, key, scope):
        inner = self.scopes[key] = _Scope(None, scope, block=True)
        return inner

    def _guarded_names(self, stmts, scope):
        self.guards += 1
        self._declare(stmts, scope)
        self.guards -= 1

    def _holder(self, handler, scope) -> str:
        name = f"0e{self._number(handler)}"
        scope.bind(name)
        return name

    def _declare_try(self, s, scope):
        if s.finally_body:
            self._declare(s.finally_body, scope)
            scope = self._block_scope((id(s), "finally"), scope)
            self.guards += 1
        if s.handlers:
            self._guarded_names(s.body, self._block_scope(
                (id(s), "try"), scope))
        else:
            self._declare(s.body, scope)
        for h in s.handlers:
            for name in _caught(h):
                if name == "RecursionError":
                    # Too deep a recursion is not seen by this path.
                    raise _Declined("a handler of RecursionError")
            if h.name:
                scope.bind(h.name)
                if self.guards:
                    self.held[id(h)] = self._holder(h, scope)
            self.handling.append(h)
            self._declare(h.body, scope)
            self.handling.pop()
        self._declare(s.else_body, scope)
        if s.finally_body:
            self.guards -= 1

    def _bind_target(self, target, scope):
        if isinstance(target, F.IdentExpr):
            scope.bind(target.name)
        elif isinstance(target, (F.TupleExpr, F.ListExpr)):
            for e in target.elements:
                self._bind_target(e, scope)
        elif isinstance(target, F.UnaryOp) and target.op == "*":
            self._bind_target(target.operand, scope)

    def _resolve(self, node, scope):
        """Find the variables an inner function shares with an outer one."""
        if isinstance(node, (list, tuple)):
            for x in node:
                self._resolve(x, scope)
            return
        if not hasattr(node, "__dataclass_fields__"):
            return
        if isinstance(node, F.StructDef):
            self._class_shape(node, scope)
            for name in [node.name, *map(str, node.bases)]:
                self._use(name, scope)
            for f in node.fields:
                self._resolve(getattr(f, "value", None), scope)
            for m in node.methods:
                self._resolve(list(m.param_defaults.values()), scope)
                self._resolve_body(m)
            return
        if isinstance(node, F.FunctionDef):
            self._use(node.name, scope)
        if isinstance(node, (F.FunctionDef, F.LambdaExpr)):
            self._resolve([v for _n, v in _defaults_of(node)], scope)
            self._resolve(_decorators(node), scope)
            self._resolve_body(node)
            return
        if isinstance(node, F.Comprehension):
            inner = self.scopes[id(node)]
            self._resolve(node.generators[0].iterable, scope)
            for i, g in enumerate(node.generators):
                if i:
                    self._resolve(g.iterable, inner)
                self._resolve(g.conditions, inner)
            self._resolve([node.element, node.value], inner)
            return
        if isinstance(node, F.TryStmt):
            if s_finally := node.finally_body:
                self._resolve(s_finally, scope)
                self._use_caught(node, scope)
                scope = self.scopes[id(node), "finally"]
            if node.handlers:
                self._resolve(node.body, self.scopes[id(node), "try"])
                self._use_caught(node.body, scope)
            else:
                self._resolve(node.body, scope)
            for h in node.handlers:
                for name in [*_caught(h), h.name, self.held.get(id(h))]:
                    if name:
                        self._use(name, scope)
                self._resolve(h.body, scope)
            self._resolve(node.else_body, scope)
            return
        if isinstance(node, F.WithStmt):
            for i, item in enumerate(node.items):
                self._resolve(item.expr, scope)
                if item.alias is not None:
                    self._use(_alias(item), scope)
                scope = self.scopes[id(node), i]
            self._resolve(node.body, scope)
            return
        if isinstance(node, (F.IdentExpr, F.WalrusExpr, F.VarDecl)):
            self._use(node.name, scope)
        if isinstance(node, F.ForStmt):
            for name in _names_of(M.for_target_tree(node.target)):
                self._use(name, scope)
        if isinstance(node, F.RaiseStmt) and node.value is None:
            self._use(self.held[id(node)], scope)
        if isinstance(node, F.CallExpr) and scope.host.block and getattr(
                node.func, "name", None) == "super" and isinstance(
                scope.function().node, F.FunctionDef):
            for name in _parameters(scope.function().node).names[:1]:
                self._use(name, scope)
        if isinstance(node, F.CallExpr) and getattr(
                node.func, "name", None) == "super" \
                and id(scope.function().owner) in self.inner_classes:
            self._use(self._hidden_class(scope.function().owner), scope)
        if isinstance(node, F.NonlocalStmt):
            for n in node.names:
                self._use(n, scope)
        if isinstance(node, F.StringLiteral) and M.is_interpolated_literal(
                node):
            self._resolve(self._field_nodes(self._pieces(node)), scope)
        for held in _fields(node):
            self._resolve(held, scope)

    def _resolve_body(self, fn):
        scope = self.scopes.get((id(fn), "steps"))
        if scope is not None:
            self._use(_SENT, scope)         # the first cell of its steps
        self._resolve(fn.body, scope or self.scopes[id(fn)])

    def _caught_in(self, nodes) -> list:
        """`[(name, the variable that says it is held)]` of the handlers in
        `nodes`, those of an inner function left out."""
        out, todo = [], list(nodes)
        while todo:
            n = todo.pop()
            if isinstance(n, (list, tuple)):
                todo += n
            elif hasattr(n, "__dataclass_fields__") and not isinstance(
                    n, (F.FunctionDef, F.LambdaExpr, F.StructDef)):
                if isinstance(n, F.ExceptHandler) and n.name:
                    out.append((n.name, self.held[id(n)]))
                todo += _fields(n)
        return out

    def _use_caught(self, node, scope):
        for pair in self._caught_in([node] if isinstance(
                node, list) else [node.body, node.handlers, node.else_body]):
            for name in pair:
                self._use(name, scope)

    def _use(self, name, scope):
        home = scope.home(name)
        if home is None or home is self.module or home.host is scope.host:
            return
        home.cells.add(name)
        s = scope.host
        while s is not home.host:
            s.free.setdefault((id(home), name), (home, name))
            s = s.parent.host

    def _direct(self) -> dict:
        """The functions a call of their name always reaches: bound once, by a
        `def` of the file that runs before anything else could call them."""
        writes: dict = {}
        for scope in [self.module, *self.scopes.values()]:
            for name in scope.globals:
                writes[name] = 2
        for s in self._nodes(self.stmts):
            if isinstance(s, (F.FunctionDef, F.StructDef, F.WalrusExpr)):
                writes[s.name] = writes.get(s.name, 0) + 1
        out = {}
        for s in self.stmts:
            run = [s]                       # what of it runs where it stands
            if isinstance(s, F.StructDef):
                run = [getattr(f, "value", None) for f in s.fields] + [
                    v for m in s.methods for v in m.param_defaults.values()]
            elif isinstance(s, F.FunctionDef):
                run = [*s.param_defaults.values(), *_decorators(s)]
            if any(isinstance(n, F.CallExpr) for n in self._nodes(run)) \
                    or getattr(s, "decorators", None):
                break
            if isinstance(s, F.FunctionDef) and writes[s.name] == 1 \
                    and not self._assigned(s.name):
                out[s.name] = s
        return out

    def _nodes(self, nodes):
        """Every node under `nodes`, the fields of an f-string included."""
        for n in M.iter_nodes([x for x in nodes if x is not None]):
            yield n
            if isinstance(n, F.StringLiteral) \
                    and M.is_interpolated_literal(n):
                yield from self._nodes(self._field_nodes(self._pieces(n)))

    def _field_nodes(self, pieces) -> list:
        return [x for p in pieces if not isinstance(p, str)
                for x in (p[0], *self._field_nodes(p[2]))]

    def _assigned(self, name) -> bool:
        probe = _Scope(None, None)
        for s in self.stmts:
            if not isinstance(s, (F.FunctionDef, F.StructDef)):
                for n in M.iter_nodes([s]):
                    if isinstance(n, F.ExceptHandler) and n.name:
                        probe.bind(n.name)
                    elif isinstance(n, F.WithItem) and n.alias is not None:
                        probe.bind(_alias(n))
                    for t in [getattr(n, "target", None),
                              *(getattr(n, "targets", None) or ())]:
                        self._bind_target(t, probe)
                        if isinstance(t, str):
                            for x in _names_of(M.for_target_tree(t)):
                                probe.bind(x)
        return name in probe.names

    # ── reading and writing names ──

    def _local(self, home, name) -> str:
        """The variable of `name`, or of its cell, in the function compiled."""
        if home.host is not self.fn.scope.host:
            return "f%d_%s" % (list(self.fn.scope.free).index(
                (id(home), name)), name)
        letter = "c" if name in home.cells else "v"
        if home.inline:
            return f"{letter}{self._number(home.node)}_{name}"
        return f"{letter}_{name}"

    def _number(self, node) -> int:
        return self.ids.setdefault(id(node), len(self.ids) + 1)

    def _read(self, name, scope) -> str:
        home = scope.home(name)
        if home is None:
            return self._builtin_value(name)
        if home is self.module:
            return _call("given", _call("load", f"{P}globals()",
                                        self.globals[name]),
                         _quoted(self._own_name(name)))
        var = self._local(home, name)
        if name in home.cells:
            return _call("given_local" if home.function() is scope.function()
                         else "given_free", _call("load", var, 0),
                         _quoted(name))
        if (home, name) in self.fn.bound:
            return var
        return _call("given_local", var, _quoted(name))

    def _write(self, name, value, scope):
        home = scope.home(name)
        if home is self.module:
            self.fn.add(_call("store", f"{P}globals()", self.globals[name],
                              value))
            return
        var = self._local(home, name)
        if name in home.cells:
            self.fn.add(_call("store", var, 0, value))
        else:
            self.fn.add(f"{var} = {value}")
            self.fn.bound.add((home, name))

    # ── expressions: each answers the text of a word ──

    def operands(self, nodes, scope, make=None) -> list:
        """The words of `nodes`, evaluated in that order. One that is computed
        before another's statements run is kept in a variable."""
        out, fn = [], self.fn
        for node in nodes:
            mark = len(fn.lines)
            code = (make or self.expr)(node, scope)
            if len(fn.lines) > mark:
                late, fn.lines[mark:] = fn.lines[mark:], []
                out = [c if c.startswith("t") and c[1:].isdigit()
                       or _atom(c) and not self._rebinds(late, c)
                       else fn.temp(c) for c in out]
                fn.lines += late
            elif any(isinstance(n, F.WalrusExpr)
                     for n in self._nodes(
                         [node])):
                out = [fn.temp(c) for c in out]
            out.append(code)
        return out

    def _kept(self, words) -> list:
        """`words`, each computed now, in this order."""
        return [w if _atom(w) else self.fn.temp(w) for w in words]

    @staticmethod
    def _rebinds(lines, name) -> bool:
        return any(line.strip().startswith(f"{name} = ") for line in lines)

    def expr(self, node, scope) -> str:
        make = getattr(self, "_" + type(node).__name__, None)
        if make is None:
            raise _Declined(type(node).__name__)
        return make(node, scope)

    def _IntLiteral(self, node, scope):
        text = (node.raw or str(node.value)).replace("_", "")
        value = int(text, 0) if text[:2].lower() in ("0x", "0o", "0b") \
            else int(text)
        if value >= 1 << 63:
            return _call(f"big_{self.integers.setdefault(value, len(self.integers))}")
        word = NW.small_word(value)
        return _const(word) if word is not None else _call("int", value)

    def _BoolLiteral(self, node, scope):
        return _const(R.TRUE if node.value else R.FALSE)

    def _NoneLiteral(self, node, scope):
        return _const(R.NONE)

    def _FloatLiteral(self, node, scope):
        if node.value - node.value != 0:
            raise _Declined("an infinite literal")
        import struct
        return _const(struct.unpack("<q", struct.pack("<d", node.value))[0])

    def _StringLiteral(self, node, scope):
        if getattr(node, "is_tstring", False):
            raise _Declined("a t-string")
        if node.is_bytes:
            return _call("blob", f'{NW.PREFIX}word("'
                         + node.value.encode("latin-1").hex() + '")')
        if not M.is_interpolated_literal(node):
            return self._literal(_decoded(node))
        return self._composed(self._pieces(node), scope)

    def _literal(self, text) -> str:
        return _call("say", _quoted(text)) if _is_plain(text) \
            else _call("lit", self._written(text))

    def _written(self, text) -> str:
        """The address of `text`. One with characters outside ASCII is kept
        with the others in a block, made from hex digits at the first use."""
        if _is_plain(text):
            return f"{NW.PREFIX}word({_quoted(text)})"
        return _call("literal", self.literals.setdefault(
            text, len(self.literals)))

    def _composed(self, pieces, scope) -> str:
        words = self.operands([p for p in pieces if not isinstance(p, str)],
                              scope, self._field)
        if len(words) == len(pieces) == 1:
            return _call("lit", words[0])
        code = f"{P}builder()"
        for p in pieces:
            code = _call("puts", code, self._written(p)
                         if isinstance(p, str) else words.pop(0))
        return _call("lit", _call("built", code))

    def _field(self, piece, scope) -> str:
        """The address of the text a replacement field stands for."""
        node, conv, spec = piece
        if not spec:
            word = self.expr(node, scope)
            return _call("show", word, 0) if conv == "r" \
                else self._unformatted(_call("ascii", word), conv) \
                if conv == "a" else self._unformatted(word, conv)
        word, given = self.operands(
            [node, spec], scope, lambda x, s: self._composed(x, s)
            if isinstance(x, list) else self.expr(x, s))
        if conv:
            word = _call(_CONVERSIONS[conv], word)
        if self.asks_identity:
            word, given = self._kept([word, given])
        code = _call("formatted", word, _call("text", given))
        return _call("text", self._unchanged([word], _call("lit", code))) \
            if self.asks_identity else code

    def _unformatted(self, word, conv=None) -> str:
        """The address of the text of a field with no format of its own."""
        if "__format__" in self.special and not conv:
            return _call("formatted", word, f'{NW.PREFIX}word("")')
        return _call("plain", word)

    def _pieces(self, node) -> list:
        """`[text | (expression, conversion, pieces of its spec)]`, once for
        each literal, so that a scope found in a field is found again."""
        held = getattr(node, "_object_pieces", None)
        if held is None:
            token = node.value
            at = M.interpolated_literal_quote_start(token)
            raw = "r" in token[:at].lower()
            held = node._object_pieces = self._split(token, raw)
        return held

    @staticmethod
    def _as_written(token, expr):
        """What `{expr=}` prints before its value, with the spaces it has, and
        where in `token` the field after it can start."""
        found = re.search(r"\{(\s*" + re.escape(expr.strip())
                          + r"\s*=\s*)(?=[!:}])", token)
        if not found:
            raise _Declined("a self-describing field")
        return found.group(1), found.end()

    def _split(self, token, raw) -> list:
        out, rest_of = [], token.replace("{{", "  ")
        try:
            segments = M.interpolated_literal_segments(token)
        except M.CodegenError as e:
            raise _Declined(str(e))
        for kind, text, *rest in segments:
            if kind == "lit":
                out.append(_decoded(F.StringLiteral(
                    value=text, is_raw=raw)))
                continue
            spec, conv = rest
            if conv and conv not in _CONVERSIONS:
                raise _Declined("a conversion")
            if text.endswith("=") and text.rstrip("=").strip() and text[-2:-1] not in ("=", "!", "<", ">"):
                said, at = self._as_written(rest_of, text[:-1])
                rest_of = rest_of[at:]
                out.append(said)
                text, conv = text[:-1], conv or ("" if spec else "r")
            expr = M._field_expression(text)
            if expr is None:
                raise _Declined("a field")
            expr = self.renamed(expr)
            inner = self._split(f'f"""{spec}"""', raw) if spec else []
            if any(not isinstance(p, str) and p[2] for p in inner):
                raise _Declined("a field in a field in a field")
            out.append((expr, conv, inner))
        return out

    def _IdentExpr(self, node, scope):
        if node.name == "None":
            return _const(R.NONE)
        if node.name in ("True", "False"):
            return _const(R.TRUE if node.name == "True" else R.FALSE)
        return self._read(node.name, scope)

    def _builtin_value(self, name) -> str:
        if name == "NotImplemented":
            return _const(R.NOT_IMPLEMENTED)
        if _ALIASES.get(name, name) in R.EXCEPTIONS:
            self.raises = True
            return _call("exception_class", f"{NW.PREFIX}word("
                         + _quoted(_ALIASES.get(name, name)) + ")")
        if name == "__name__":
            return _call("say", _quoted("__main__"))
        if name in _KIND_OF_TYPE:
            self.types.add(name)
            return _call("type_of_kind", _KIND_OF_TYPE[name])
        if name not in _BUILTINS or name in ("super", "print"):
            raise _Declined(f"the name {name}")
        return _call("builtin", self.builtins.setdefault(
            name, len(self.builtins)), _quoted(name.rpartition(".")[2]))

    def _BinaryOp(self, node, scope):
        if node.op in ("and", "or"):
            return self._short_circuit(node, scope)
        if node.op in _COMPARE:
            if self._own_answer(node.op):
                return self._answer(node.op, *self.operands(
                    [node.left, node.right], scope))
            return _call("bool", self.cond(node, scope))
        a, b = self.operands([node.left, node.right], scope)
        return self._operate(node.op, a, b)

    def _small(self, op, a, b) -> str:
        """The condition for doing `op` on the words in `a` and `b` in place,
        or "" if it would never hold or the code runs once."""
        if self.fn.depth < 2 and self.fn.scope is self.module:
            return ""
        out = []
        for i, w in enumerate((a, b)):
            low, high = R.SMALLEST, R.LARGEST
            if op == "*":
                low, high = R.ZERO - (1 << 31), R.ZERO + (1 << 31)
            if op in ("//", "%") and i:
                low = R.ZERO + 1
            if re.fullmatch(r"\(-\d+\)|\d+", w):
                if not low <= int(w.strip("()")) <= high:
                    return ""
            else:
                out.append(f"{w} >= {low} and {w} <= {high}")
        return " and ".join(out)

    @staticmethod
    def _counted(w) -> str:
        """The integer in the small word `w`."""
        return f"({w} - {R.ZERO})" if w[:1].isalpha() \
            else _const(int(w.strip("()")) - R.ZERO)

    def _operate(self, op, a, b, onto=False) -> str:
        fn = self.fn
        if op in _INLINE:
            a, b = self._kept([a, b])
            small = self._small(op, a, b)
            if small:
                t = fn.temp(0)
                fn.add(f"if {small}:")
                fn.add(f"    {t} = " + _INLINE[op].format(
                    a=a, m=self._counted(a), n=self._counted(b)))
                fn.add(f"if {t} < {R.SMALLEST} or {t} > {R.LARGEST}:")
                with self._indented():
                    fn.add(f"{t} = {self._called(op, a, b, onto)}")
                return t
        return self._called(op, a, b, onto)

    def _called(self, op, a, b, onto=False) -> str:
        name = _BINARY.get(op) or _NAMES_OF_BITS.get(op)
        if onto and f"__i{name}__" in self.special:
            t = self.fn.temp(_call("special_in_place", R.SPECIAL[
                f"__{name}__"], *self._kept([a, b])))
            self.fn.add(f"if {t} == {_const(R.UNBOUND)}:")
            self.fn.add(f"    {t} = {self._applied(op, a, b, True)}")
            return t
        return self._applied(op, a, b, onto)

    def _applied(self, op, a, b, onto) -> str:
        if onto and self.raises:
            # The text of an error says which statement it was.
            name = _BINARY.get(op) or _NAMES_OF_BITS.get(op)
            if name is None:
                raise _Declined(op)
            return self._unchanged(
                [a, b], _call("onto", R.SPECIAL[f"__{name}__"], a, b), op)
        if op in _BITS:
            return _call("bits_to" if onto else "bits", _BITS[op], a, b)
        if op not in _BINARY:
            raise _Declined(op)
        return self._unchanged([a, b], _call(
            _BINARY[op] + ("_to" if onto and op in "+*-" else ""), a, b), op)

    def _unchanged(self, words, code, op="+") -> str:
        """`code`, or the one of `words` that is equal to what it makes."""
        for w in words if self.asks_identity and op in "+*%" else ():
            if not _atom(w):
                raise _Declined("an operand that is evaluated twice")
            code = _call("unchanged", w, code)
        return code

    def _short_circuit(self, node, scope):
        t = self.fn.temp(self.expr(node.left, scope))
        self.fn.add(("if " if node.op == "and" else "if not ")
                    + _call("truth", t) + ":")
        with self._indented():
            self.fn.add(f"{t} = {self.expr(node.right, scope)}")
        return t

    def _indented(self):
        return _Indented(self.fn)

    def _own_answer(self, op) -> bool:
        """Whether a class may answer the comparison `op` with any value."""
        names = {"==": "eq", "!=": "eq ne", "<": "lt gt", ">": "lt gt",
                 "<=": "le ge", ">=": "le ge"}.get(op, "")
        return any(f"__{n}__" in self.special for n in names.split())

    def _answer(self, op, a, b) -> str:
        """The word of a comparison that `_own_answer` says yes to."""
        return _call("less", a, b, _ORDER[op]) if op in _ORDER else _call(
            "equal_word" if op == "==" else "unequal_word", a, b)

    def _compare(self, op, a, b) -> str:
        """A comparison as a condition."""
        if op in _ORDER or op in ("==", "!="):
            a, b = self._kept([a, b])
            small = self._small(op, a, b)
            if small:
                t, fn = self.fn.temp("False").split(":")[0], self.fn
                fn.lines[-1] = fn.lines[-1].replace(": Int", ": Bool")
                fn.add(f"if {small}:")
                fn.add(f"    {t} = {a} {op} {b}")
                fn.add("else:")
                fn.add(f"    {t} = {self._asked(op, a, b)}")
                return t
        return self._asked(op, a, b)

    def _asked(self, op, a, b) -> str:
        if op == "!=" and "__ne__" in self.special:
            return _call("truth", self._answer(op, a, b))
        if op in _ORDER:
            return _call("truth", _call("less", a, b, _ORDER[op]))
        name = {"==": "equal", "!=": "equal", "is": self.same,
                "is not": self.same, "is one": "same_one",
                "is other": "same_other", "is not one": "same_one",
                "is not other": "same_other",
                "in": "in", "not in": "in"}[op]
        return ("not " if op in ("!=", "not in") or op[:6] == "is not"
                else "") \
            + _call(name, a, b)

    def _which(self, op, a, b, scope) -> str:
        """The comparison `op`, of `is` the one that knows what `a` and `b`
        are."""
        if op not in ("is", "is not"):
            return op
        if isinstance(a, F.IdentExpr) and isinstance(b, F.IdentExpr) \
                and a.name == b.name:
            return op + " one"
        around = scope.function()
        for n in M.iter_nodes([a, b]):
            if isinstance(n, F.IdentExpr) and scope.home(n.name) \
                    not in (None, around):
                return op
        if around not in self.origins:
            node = around.node
            # A comprehension has no statements, only what it makes.
            body = self.stmts if node is None else \
                getattr(node, "body", node)
            body = body if isinstance(body, list) else [body]
            shared = [n for other in (self.module, *self.scopes.values())
                      for n in (*other.globals, *other.nonlocals)]
            self.origins[around] = PI.Origins(body, [
                n for n, how in around.names.items() if how == "parameter"],
                shared, _Lift._binds)
        return f"{op} {self.origins[around].relation(a, b)}".strip()

    def cond(self, node, scope) -> str:
        """`node` as a condition of the dialect."""
        if isinstance(node, F.UnaryOp) and node.op == "not":
            inner = self.cond(node.operand, scope)
            return inner[4:] if inner.startswith("not ") else "not " + inner
        if isinstance(node, F.BinaryOp) and node.op in _COMPARE:
            op = self._which(node.op, node.left, node.right, scope)
            a, b = self.operands([node.left, node.right], scope)
            return self._compare(op, a, b)
        return _call("truth", self.expr(node, scope))

    def _CompareChain(self, node, scope):
        a, b = self.operands(node.operands[:2], scope)
        if not _atom(b):
            a = a if _atom(a) else self.fn.temp(a)
            b = self.fn.temp(b)
        def said(op, a, b):
            return self._answer(op, a, b) if self._own_answer(op) \
                else _call("bool", self._compare(op, a, b))
        t = self.fn.temp(said(node.ops[0], a, b))
        depth = self.fn.depth
        for op, operand in zip(node.ops[1:], node.operands[2:]):
            self.fn.add(f"if {_call('truth', t)}:")
            self.fn.depth += 1
            c = self.fn.temp(self.expr(operand, scope))
            self.fn.add(f"{t} = {said(op, b, c)}")
            b = c
        self.fn.depth = depth
        return t

    def _UnaryOp(self, node, scope):
        if node.op == "not":
            return _call("bool", self.cond(node, scope))
        name = {"-": "neg", "+": "pos", "~": "invert"}.get(node.op)
        if name is None:
            raise _Declined(node.op)
        if node.op == "-" and isinstance(node.operand, F.IntLiteral):
            word = self._IntLiteral(node.operand, scope)
            if not word.startswith(P):
                return _const(NW.small_word(-(int(word.strip("()"))
                                              - NW.small_word(0))))
        return _call(name, self.expr(node.operand, scope))

    def _TernaryExpr(self, node, scope):
        cond = self.cond(node.condition, scope)
        t = self.fn.temp(0)
        self.fn.add(f"if {cond}:")
        with self._indented():
            self.fn.add(f"{t} = {self.expr(node.then_val, scope)}")
        self.fn.add("else:")
        with self._indented():
            self.fn.add(f"{t} = {self.expr(node.else_val, scope)}")
        return t

    def _WalrusExpr(self, node, scope):
        value = self.fn.temp(self.expr(node.value, scope))
        s = scope
        while s.inline or isinstance(s.node, F.Comprehension):
            s = s.parent
        self._write(node.name, value, scope if node.name not in scope.names
                    else s)
        return value

    def _TupleExpr(self, node, scope):
        return self._display(R.TUPLE, node.elements, scope)

    def _ListExpr(self, node, scope):
        return self._display(R.LIST, node.elements, scope)

    def _display(self, kind, nodes, scope) -> str:
        if len(nodes) <= 6 and not any(_starred(e) for e in nodes):
            code = _call("seq", kind, max(len(nodes), 1))
            for word in self.operands(nodes, scope):
                code = _call("push", code, word)
            return code
        t = self.fn.temp(_call("seq", kind, len(nodes)))
        for e in nodes:
            if _starred(e):
                self.fn.add(_call("splice", t, self.expr(e.operand, scope)))
            else:
                self.fn.add(_call("push", t, self.expr(e, scope)))
        return t

    def _SetExpr(self, node, scope, kind=R.SET):
        """CPython makes a constant set of three or more first and copies it,
        and reads a loop's from the constant: the tables differ in size."""
        if len(node.elements) > 2 and all(map(_constant, node.elements)):
            made = _call("set_from", R.FROZENSET,
                         self._display(R.LIST, node.elements, scope))
            return made if kind == R.FROZENSET else _call(
                "set_from", kind, made)
        t = self.fn.temp(_call("set_new", R.SET))
        if any(map(_starred, node.elements)):
            for e in node.elements:
                if _starred(e):
                    self.fn.add(_call("set_take_in", t,
                                      self.expr(e.operand, scope)))
                else:
                    self.fn.add(_call("set_with", t, self.expr(e, scope)))
            return t
        for word in self._kept(self.operands(node.elements, scope)):
            self.fn.add(_call("set_with", t, word))
        return t

    def _DictExpr(self, node, scope):
        if node.struct_fields:
            raise _Declined("a struct initializer")
        t = self.fn.temp(_call("dict"))
        for key, value in node.pairs:
            if value is None:
                self.fn.add(_call("dict_splat", t,
                                  self.expr(key.operand, scope)))
            else:
                self.fn.add(_call("dict_put", t, *self.operands(
                    [key, value], scope)))
        return t

    def _loop_source(self, node, scope) -> str:
        return self._SetExpr(node, scope, R.FROZENSET) if isinstance(
            node, F.SetExpr) else self.expr(node, scope)

    def _SubscriptExpr(self, node, scope):
        if node.attrs or node.kw_names:
            raise _Declined("a subscript with names")
        return _call("at", *self.operands([node.obj, node.index], scope))

    def _SliceExpr(self, node, scope):
        words = self._slice_words(node, scope)
        if self.asks_identity:
            words = self._kept(words)
        return self._unchanged(words[:1], _call("slice", *words))

    def _slice_words(self, node, scope) -> list:
        nothing = F.NoneLiteral()
        return self.operands([node.obj, node.start or nothing,
                              node.stop or nothing, node.step or nothing],
                             scope)

    def _slot(self, name, scope) -> int:
        s = scope
        while s is not None and s.owner is None:
            s = s.parent
        if s is not None and name.startswith("__") \
                and not name.endswith("__"):
            name = f"_{self._class_name(s.owner).lstrip('_')}{name}"
        if name.startswith("__") and name.endswith("__") \
                and name not in (*_OWN_SLOTS, S.POST_INIT, "__missing__") \
                and name not in self.special:
            raise _Declined(f"the attribute {name}")
        return self.slots.setdefault(name, _FIRST_SLOT + len(self.slots))

    def _is_sys(self, node, scope) -> bool:
        return isinstance(node, F.IdentExpr) and node.name in self.sys \
            and scope.home(node.name) is None

    def _of_sys(self, name) -> str:
        if name in ("stdout", "stderr"):
            return _call("stream", 1 if name == "stdout" else 2)
        if name == "maxsize":
            return _call("int", sys.maxsize)
        raise _Declined(f"sys.{name}")

    def _MemberExpr(self, node, scope):
        if self._is_sys(node.obj, scope):
            return self._of_sys(node.member)
        if node.member == "__name__":
            return _call("lit", _call("name_of", self.expr(node.obj, scope)))
        if node.member in ("__module__", "__qualname__"):
            return _call("lit", _call(node.member.strip("_") + "_of",
                                      self.expr(node.obj, scope)))
        if node.member == "__class__":
            return _call("type", self.expr(node.obj, scope))
        if isinstance(node.obj, F.IdentExpr) and node.obj.name == "str" \
                and scope.home("str") is None and node.member in _METHODS:
            self._method(node.member)
            return _call("builtin", self._method_id(node.member),
                         _quoted(node.member))
        return self._attribute(self.expr(node.obj, scope), node.member,
                               scope, _const(R.UNBOUND))

    def _attribute(self, obj, name, scope, missing) -> str:
        if name.startswith("gi_"):
            raise _Declined(f"the attribute {name}")
        if name in _PARTS:
            return _call("part_attribute", obj, self._slot(name, scope),
                         _quoted(name), missing, _PARTS[name])
        if name in R.SPECIAL:
            raise _Declined(f"{name} as a value")
        # A builtin type may have this one: `x.append` kept as a value.
        having = sum(1 << k for kinds, *_ in _METHODS.get(name, ())
                     for k in kinds)
        if having:
            self._method(name, scope)
            return _call("own_attribute", obj, self._slot(name, scope),
                         _quoted(name), missing, self._method_id(name), having)
        if name in _UNSUPPORTED_METHODS:
            return _call("own_attribute", obj, self._slot(name, scope),
                         _quoted(name), missing, 0, 0)
        return _call("attribute", obj, self._slot(name, scope),
                     _quoted(name), missing)

    def _method_id(self, name) -> int:
        """The number of the method `name` of a builtin type as a value."""
        return self.builtins.setdefault("str." + name, len(self.builtins))

    def _declares(self, name) -> bool:
        return any(m.name == name for c in self.classes.values()
                   for m in c.methods)

    def _by_name(self, name, node, scope) -> str:
        """`getattr`, `hasattr` and `setattr` of a name that is written out."""
        if node.kwargs or len(node.args) not in {
                "getattr": (2, 3), "hasattr": (2,), "setattr": (3,)}[name] \
                or not isinstance(node.args[1], F.StringLiteral):
            raise _Declined(f"this call of {name}")
        key = node.args[1]
        text = F.decoded_literal(key)
        if M.is_interpolated_literal(key) or key.is_bytes \
                or not text.isidentifier() or text in ("mro",) \
                or text.startswith("__"):
            raise _Declined(f"this call of {name}")
        words = self.operands([node.args[0], *node.args[2:]], scope)
        if name == "setattr":
            return _call("set_attribute", words[0],
                         self._slot(text, self.module), words[1], _quoted(text))
        if name == "hasattr":
            return _call("bool", f"{self._attribute(words[0], text, self.module, _const(R.SKIP))} != {_const(R.SKIP)}")
        return self._attribute(words[0], text, self.module, words[1]
                               if len(words) > 1 else _const(R.UNBOUND))

    def _LambdaExpr(self, node, scope):
        return self._make_function(node, scope, "<lambda>")

    def _Comprehension(self, node, scope):
        if node.kind == "generator":
            return self._generator(node, scope)
        inner, fn = self.scopes[id(node)], self.fn
        out = fn.temp({"set": _call("set_new", R.SET),
                       "dict": _call("dict")}.get(node.kind, _call(
                           "seq", R.LIST, 4)))
        first = self._loop_source(node.generators[0].iterable, scope)
        for name in inner.names:
            var = self._local(inner, name)
            fn.add(f"{var}: Int = " + (_call("cell", _const(R.UNBOUND))
                                       if name in inner.cells
                                       else _const(R.UNBOUND)))
        held, depth = set(fn.bound), fn.depth
        for i, g in enumerate(node.generators):
            source = first if i == 0 else self._loop_source(
                g.iterable, inner)
            self._begin_loop(source)
            self._bind_tree(M.for_target_tree(g.target), self._element,
                            inner)
            for c in g.conditions:
                fn.add(f"if {self.cond(c, inner)}:")
                fn.depth += 1
        fn.add(_call({"set": "set_with", "dict": "dict_put"}.get(
            node.kind, "push"), out, *self.operands(
                [node.element] + ([node.value] if node.kind == "dict"
                                  else []), inner)))
        fn.bound, fn.depth = held, depth
        return out

    def _begin_loop(self, source, before=None):
        """Emit the head of a loop over `source`; its element is `_element`."""
        fn = self.fn
        if source.startswith(f"{P}range("):
            # Nothing else sees this range or its iterator.
            r = fn.temp(source)
            at, wide = (fn.temp(_call("get", r, i)) for i in (1, 4))
            left, by = fn.temp(_call("range_len", r)), fn.temp(
                _call("get", r, 3))
            fn.add("while True:")
            fn.depth += 1
            fn.add(f"if {left} <= 0:")
            with self._indented():
                if before:
                    fn.add(before)
                fn.add("break")
            self._element = fn.temp(_call("int", at))
            fn.add(f"if {wide} != 0:")
            fn.add(f"    {self._element} = "
                   + _call("range_element", r, self._element))
            fn.add(f"{left} = {left} - 1")
            fn.add(f"if {left} > 0:")
            fn.add(f"    {at} = {at} + {by}")
            return
        it = fn.temp(_call("iter", source))
        fn.add("while True:")
        fn.depth += 1
        self._element = fn.temp(_call("next", it))
        fn.add(f"if {self._element} == {_const(R.STOP)}:")
        with self._indented():
            if before:
                fn.add(before)
            fn.add("break")

    def _generator(self, node, scope) -> str:
        """An iterator over the elements: a function of one element of the
        source, that answers the element made of it or `SKIP`."""
        inner = self.scopes[id(node)]
        if len(node.generators) > 1:
            raise _Declined("a generator expression with two `for`s")
        g = node.generators[0]
        source = self._loop_source(g.iterable, scope)
        fid = self._number(node)
        outer, self.fn = self.fn, _Function(inner, None)
        self._enter_function(inner, ["a_0"])
        self._bind_tree(M.for_target_tree(g.target), "a_0", inner)
        for c in g.conditions:
            cond = self.cond(c, inner)
            self.fn.add("if not (" + cond + "):")
            with self._indented():
                self.fn.add(f"return {_const(R.SKIP)}")
        self.fn.add(f"return {self.expr(node.element, inner)}")
        self._finish(fid, ["a_0"], "<genexpr>", _Parameters([("a_0", None)]))
        self.fn = outer
        # The function is made of cells and literals, so that it comes before
        # the source here changes nothing.
        return _call("generator", _call(
            "function", fid, _quoted("<genexpr>"), 0, self._captured(inner)),
            source, 0)

    # ── calls ──

    def _CallExpr(self, node, scope):
        f = node.func
        spread = any(_starred(a) or _splat(a) for a in node.args)
        if any(k is None or str(k).startswith("*") for k, _v in node.kwargs):
            raise _Declined("a keyword of this shape")
        if isinstance(f, F.MemberExpr) and self._is_sys(f.obj, scope):
            if f.member == "exit":
                return self._exit(node, scope)
            if f.member == "setrecursionlimit" and len(node.args) == 1 \
                    and not node.kwargs and not spread:
                return _call("depth_limit", self.expr(node.args[0], scope))
        name = f.name if isinstance(f, F.IdentExpr) else None
        builtin = name is not None and scope.home(name) is None
        if builtin and name == "super":
            return self._super(node, scope)
        if builtin and name == "print":
            return self._print(node, scope)
        if builtin and name in ("getattr", "hasattr", "setattr"):
            return self._by_name(name, node, scope)
        if spread:
            return self._spread_call(node, f, builtin, scope)
        if builtin and (name in _BUILTINS or name in _KIND_OF_TYPE):
            values = self.operands([*node.args,
                                    *(v for _k, v in node.kwargs)], scope)
            n = len(node.args)
            if node.kwargs:
                # They are taken by name, and evaluated as they are written.
                values = self._kept(values)
            return self._builtin_call(name, values[:n], dict(zip(
                [k for k, _v in node.kwargs], values[n:])))
        if name in self.direct and scope.home(name) is self.module:
            return self._direct_call(node, self.direct[name], scope)
        if isinstance(f, F.MemberExpr) and f.member != "__class__":
            return self._method_call(node, f, scope)
        return self._indirect_call(node, scope)

    def _exit(self, node, scope):
        if node.kwargs or len(node.args) > 1 or any(map(_starred, node.args)):
            raise _Declined("this call of sys.exit")
        self.raises = True
        words = self.operands(node.args, scope)
        return _call("raise_value", _call(
            "call", self._builtin_value("SystemExit"), len(words),
            self._block_of(words), 0))

    def _in_order(self, node, named) -> list:
        """The keywords of a call as they are written: the parser keeps those
        with a `**` apart from the others."""
        at = [_place(v) for _k, v in named]
        if None not in at:
            return [n for _at, n in sorted(zip(at, named),
                                           key=lambda pair: pair[0])]
        keys = None if id(node) in self.in_fields else _keywords_at(
            self.source).get((node.line, node.col))
        splats = [n for n in named if n[0] is None]
        given = {k: (k, v) for k, v in named if k is not None}
        if keys is None or keys.count(None) != len(splats) \
                or {k for k in keys if k} != set(given):
            raise _Declined("keywords whose order is not known")
        return [given[k] if k else splats.pop(0) for k in keys]

    def _spread_call(self, node, f, builtin, scope):
        """A call with `*` or `**` arguments: a list and a dict of them."""
        listed = [a for a in node.args if not _splat(a)]
        named = [(None, a.operand) for a in node.args if _splat(a)] \
            + list(node.kwargs)
        if len(named) > len(node.kwargs) > 0:
            named = self._in_order(node, named)
        method = isinstance(f, F.MemberExpr)
        if method and f.member == "format" and isinstance(
                f.obj, F.StringLiteral) and not any(map(_starred, node.args)):
            return self._str_format(node, f, scope, named)
        whole = builtin and named and _TAKES_NAMED.get(f.name)
        if builtin and named and not whole or method and f.member == "format":
            raise _Declined("a ** argument of a builtin")

        def make(x, s):
            if isinstance(x, tuple):
                return self._keyword_dict(x, s)
            return self._display(R.LIST, x, s) if isinstance(x, list) \
                else self.expr(x, s)
        words = self._kept(self.operands(
            ([] if whole else [f.obj if method else f]) + [listed]
            + ([tuple(named)] if named else []), scope, make))
        if whole:
            return _call(whole, *words)
        if not named and not method:
            return _call("call_with", *words)
        fn_word, args = words[:2]
        names = words[2] if named else 0
        block = _call("spread", args, names, int(method)) if named \
            else _call("shifted", args)
        names = _call("spread_names", names) if named else 0
        count = _call("get", args, 1)
        if method:
            return f"{self._method(f.member, scope)}({fn_word}, {count}, " \
                   f"{block}, {names})"
        return _call("call", fn_word, count, block, names)

    def _keyword_dict(self, named, scope) -> str:
        t = self.fn.temp(_call("dict"))
        for name, value in named:
            word = self.expr(value, scope)
            self.fn.add(_call("keywords_of", t, word) if name is None
                        else _call("keyword", t, _call(
                            "say", _quoted(name)), word))
        return t

    def _indirect_call(self, node, scope):
        n = len(node.args)
        words = self.operands([node.func, *node.args,
                               *(v for _k, v in node.kwargs)], scope)
        return _call("call", words[0], n, self._block_of(words[1:]),
                     self._keywords(node))

    @staticmethod
    def _keywords(node):
        names = [k for k, _v in node.kwargs]
        if len(set(names)) < len(names):
            raise _Declined("a keyword given twice")
        return _call("keywords", len(names), _quoted(",".join(names))) \
            if names else 0

    def _block_of(self, words, hole=0) -> str:
        if not words and not hole:
            return "0"
        code = _call("block", len(words) + hole)
        for i, word in enumerate(words):
            code = _call("store", code, i + hole, word)
        return code

    def _method_call(self, node, f, scope):
        if f.member == "format" and isinstance(f.obj, F.StringLiteral):
            return self._str_format(node, f, scope)
        words = self.operands([f.obj, *node.args,
                               *(v for _k, v in node.kwargs)], scope)
        return f"{self._method(f.member, scope)}({words[0]}, " \
               f"{len(node.args)}, {self._block_of(words[1:], 1)}, " \
               f"{self._keywords(node)})"

    def _method(self, name, scope=None) -> str:
        """The function that calls the method `name` of whatever it is given."""
        if scope is None:
            scope = self.module
        if name not in _METHODS:
            if name in _UNSUPPORTED_METHODS and not self._declares(name):
                raise _Declined(f"the method {name}")
        slot = self._slot(name, scope)
        code = f"{P}m_{slot}"
        self.methods[code] = (name, slot)
        return code

    def _method_texts(self, hashed) -> list:
        """The functions that call a method, and those they ask for."""
        held = {}
        while len(held) < len(self.methods):
            for code, (name, slot) in list(self.methods.items()):
                if code not in held:
                    held[code] = self._method_text(code, name, slot, hashed)
        return list(held.values())

    def _method_text(self, code, name, slot, hashed) -> str:
        out = [f"def {code}(o: Int, n: Int, args: Int, names: Int) -> Int:"]
        if name in _METHODS:
            out.append(f"    k: Int = {_call('kind', 'o')}")
        if name in ("index", "rindex"):
            # Its message is another one.
            out += [f"    if k == {R.BYTES}:", "        return " + _call(
                "bytes_index", "o", self._method(
                    name.replace("index", "find")) + "(o, n, args, names)")]
        elif name in _OF_BYTES:
            out += [f"    if k == {R.BYTES}:", "        return " + self._method_word(
                name, _call(
                    "bytes_result", f"{code}({_call('bytes_latin', 'o')}, n, "
                    + _call("bytes_arguments", "args", "n", "names",
                            name == "join") + ", names)"), _call("load", "args", 1))]
        for kinds, callee, params in _METHODS.get(name, ()):
            if callee.startswith(("dict_", "set_")) and not hashed:
                continue
            if params is _ANY:
                out += ["    if " + " or ".join(f"k == {k}" for k in kinds)
                        + ":", "        return " + _call(
                            callee, "o", "n", "args + 8", "names")]
                continue
            keywords = _BY_KEYWORD.get(name, 0)
            known = "," + "".join(n + "," for n, _d in params if n)
            out.append("    if " + " or ".join(f"k == {k}" for k in kinds)
                       + ":")
            out.append("        " + _call(
                "check_call", _quoted(name), "n", "names",
                len(params) - keywords, _quoted(known)))
            for i, (key, default) in enumerate(params):
                at = i if i < len(params) - keywords else -1
                out.append(f"        a{i}: Int = " + _call(
                    "named", _quoted(name), "n", "args + 8", "names", at,
                    _quoted(key), _const(R.UNBOUND) if default is None
                    else default))
                if default is None:
                    out += [f"        if a{i} == {_const(R.UNBOUND)}:",
                            "            " + _call("count_wrong",
                                                   _quoted(name))]
            out.append("        return " + self._method_word(name, _call(
                callee, "o", *(f"a{i}" for i in range(len(params)))), "a0"))
        if name in _METHODS or name in _UNSUPPORTED_METHODS:
            out += [f"    if {_call('kind', 'o')} == {R.BYTES}:",
                    "        " + _call("die", _quoted(
                        f"{name} of bytes is not lowered on this path"))]
        if name in R.SPECIAL:
            out += [f"    if not {_call('has_method', 'o', slot)}:",
                    "        " + _call("die", _quoted(
                        f"this {name} is not lowered on this path"))]
        out.append("    return " + (_call(
            "call_attribute", "o", slot, _quoted(name), "n", "args", "names")
            if not name.startswith("format") else
            _call("no_method", "o", _quoted(name))))
        return "\n".join(out) + "\n"

    def _method_word(self, name, code, first) -> str:
        """What the method `name` of `o` makes, or `o` where it is that."""
        if not self.asks_identity or name not in (*_UNCHANGED, "join"):
            return code
        return _call("unchanged_joined", first, code) if name == "join" \
            else _call("unchanged", "o", code)

    def _direct_call(self, node, fdef, scope):
        """A call whose function is known: its arguments go where they go."""
        shape = _parameters(fdef)
        nodes = [*node.args, *(v for _k, v in node.kwargs)]
        words = self.operands(nodes, scope)
        if node.kwargs:
            words = self._kept(words)
        given, extra = dict(zip(shape.positional, words)), []
        rest = words[len(shape.positional):len(node.args)]
        taken = len(given)
        for (key, _v), word in zip(node.kwargs, words[len(node.args):]):
            if shape.others and (key not in shape.names or key in (
                    shape.rest, shape.others)) \
                    and key not in dict(extra):
                extra.append((key, word))
                continue
            if key in given or key not in shape.names \
                    or key in (shape.rest, shape.others):
                return self._indirect_again(node, words, scope)
            given[key] = word
        if rest and shape.rest is None or taken > len(node.args):
            return self._indirect_again(node, words, scope)
        out = []
        for name in shape.names:
            if name == shape.rest:
                word = _call("seq", R.TUPLE, max(len(rest), 1))
                for w in rest:
                    word = _call("push", word, w)
            elif name == shape.others:
                word = _call("dict")
                for key, w in extra:
                    word = _call("dict_put", word, _call(
                        "say", _quoted(key)), w)
            elif name in given:
                word = given[name]
            elif name in shape.defaults:
                word = _call("load", _call("get", self._read(
                    fdef.name, scope), 3), shape.defaults.index(name))
            else:
                return self._indirect_again(node, words, scope)
            out.append(word)
        return f"{P}def_{self._number(fdef)}({', '.join(out)})"

    def _indirect_again(self, node, words, scope):
        """The call CPython raises TypeError for, which the callee says."""
        return _call("call", self._read(node.func.name, scope),
                     len(node.args), self._block_of(words),
                     self._keywords(node))

    def _super(self, node, scope):
        s = scope.function()
        if node.args or node.kwargs or s.owner is None \
                or not isinstance(s.node, F.FunctionDef):
            raise _Declined("super() with arguments, or outside a method")
        first = self._read(_parameters(s.node).names[0], scope)
        if id(s.owner) in self.inner_classes:
            return _call("super", self._read(
                self._hidden_class(s.owner), scope), first)
        if self._assigned(s.owner.name):
            raise _Declined("a class name that is bound again")
        return _call("super", self._read(s.owner.name, self.module), first)

    def _hidden_class(self, st) -> str:
        """The variable `super()` in a class inside a function has it in. No
        Python name begins so."""
        return f"0c{self._number(st)}"

    def _asks_super(self, st) -> bool:
        return any(isinstance(n, F.CallExpr) and getattr(
            n.func, "name", None) == "super" for n in self._nodes(st.methods))

    def _structs(self) -> list:
        """Every class of the program, those inside functions too."""
        return [n for n in self._nodes(self.stmts)
                if isinstance(n, F.StructDef)]

    def _print(self, node, scope):
        kwargs = dict(node.kwargs)
        if any(map(_splat, node.args)):
            return self._spread_call(node, node.func, True, scope)
        if set(kwargs) - {"sep", "end", "flush", "file"}:
            raise _Declined("this call of print")
        if not kwargs and len(node.args) == 1 and not _starred(node.args[0]):
            return _call("print_one", self.expr(node.args[0], scope))
        values = self.operands([node.args, *kwargs.values()], scope,
                               lambda x, s: self._display(R.TUPLE, x, s)
                               if isinstance(x, list) else self.expr(x, s))
        if len(kwargs) > 1:
            values = self._kept(values)
        given = dict(zip(kwargs, values[1:]))
        of = [given.get(k, _const(R.NONE)) for k in ("sep", "end", "file")]
        return _call("print_file", values[0], *of,
                     self._slot("write", scope)) if "file" in given \
            else _call("print", values[0], *of[:2])

    def _builtin_call(self, name, args, kwargs) -> str:
        if name == "tuple" and self.asks_identity and args:
            args = self._kept(args)
        code = _BUILTINS[name](args, dict(kwargs)) if name in _BUILTINS \
            else None
        if code is None:
            raise _Declined(f"this call of {name}")
        return self._unchanged(args[:1], code) if name == "tuple" else code

    def _str_format(self, node, f, scope, spread=()):
        """`"…{}…".format(…)`: the fields are known when it is compiled. The
        keywords are in `spread` where a `**` is among them."""
        text = _decoded(f.obj)
        if M.is_interpolated_literal(f.obj) or f.obj.is_bytes:
            raise _Declined("format of an f-string")
        listed = [a for a in node.args if not _splat(a)]
        nodes = [*listed, *([tuple(spread)] if spread else
                            (v for _k, v in node.kwargs))]
        words = self._kept(self.operands(
            nodes, scope, lambda x, s: self._keyword_dict(x, s)
            if isinstance(x, tuple) else self.expr(x, s)))
        named = dict(zip([k for k, _v in node.kwargs],
                         words[len(listed):])) if not spread else {}
        mapping = words[-1] if spread else None
        words, used = words[:len(listed)], [0, None]

        def word(field):
            try:
                first, parts = _string.formatter_field_name_split(field)
                parts = list(parts)
            except ValueError as e:
                raise _Declined(str(e)) from None
            out = given(first)
            for is_attribute, key in parts:
                if is_attribute and (not key.isidentifier()
                                     or key.startswith("__")):
                    raise _Declined(f"the format field {field}")
                out = self._attribute(out, key, scope, _const(R.UNBOUND)) \
                    if is_attribute else _call("at", out, _call("int", key)
                                               if isinstance(key, int)
                                               else self._literal(key))
            return out

        def given(field):
            auto = field == ""
            if auto or isinstance(field, int):
                if used[1] not in (None, auto):
                    raise _Declined("numbered and unnumbered fields")
                used[1] = auto
                at = used[0] if auto else int(field)
                used[0] += auto
                if at < len(words):
                    return words[at]
            elif field in named:
                return named[field]
            elif mapping is not None:
                return _call("format_key", mapping, self._literal(field))
            raise _Declined(f"the format field {field}")

        def compose(text, depth):
            code = f"{P}builder()"
            try:
                parts = list(string.Formatter().parse(text))
            except ValueError as e:
                raise _Declined(str(e))
            for lit, field, spec, conv in parts:
                if lit:
                    code = _call("puts", code,
                                 self._written(lit))
                if field is None:
                    continue
                if depth > 1 or conv and conv not in _CONVERSIONS:
                    raise _Declined("a format field")
                w = word(field)
                if conv:
                    w = _call(_CONVERSIONS[conv], w)
                code = _call("puts", code, _call("formatted", w, compose(
                    spec, depth + 1)) if spec else self._unformatted(w, conv))
            return _call("built", code)
        code = _call("lit", compose(text, 0))
        return self._unchanged(words[:1], code) if text == "{}" else code

    # ── functions ──

    def _captured(self, scope) -> str:
        """The block of cells a function made here takes with it."""
        code = _call("block", len(scope.free)) if scope.free else "0"
        for i, (home, name) in enumerate(scope.free.values()):
            code = _call("store", code, i, self._local(home, name))
        return code

    def _make_function(self, node, scope, name) -> str:
        name = name.rpartition(".")[2]          # `math.gcd` is called `gcd`
        inner = self.scopes[id(node)]
        shape = _parameters(node)
        if len(shape.names) + len(inner.free) > _MOST_PARAMETERS:
            raise _Declined("many parameters")
        defaults = self.operands([v for _n, v in _defaults_of(node)], scope)
        fid = self._number(node)
        if scope is self.module and inner.owner is None:
            name = self._own_name(name)
        qualified = self._qualified(name, inner.owner, scope)
        self.functions_of[fid] = (self._module_of(node, inner), qualified)
        self._compile(node, inner, fid, qualified)
        return _call("function", fid, _quoted(name),
                     self._block_of(defaults), self._captured(inner))

    def _compile(self, node, inner, fid, name):
        if getattr(node, "is_async", False):
            raise _Declined("async")
        shape = _parameters(node)
        outer, self.fn = self.fn, _Function(inner, None)
        steps = self.scopes.get((id(node), "steps"))
        if steps is not None:
            # First, because it makes variables of its own.
            made = self._block_function(
                (id(node), "steps"), lambda s: self._flat(node.body, s),
                self._hidden(steps, _STEP))
        params = [f"a_{n}" for n in shape.names]
        self._enter_function(inner, params)
        for n in shape.names:
            if n in inner.cells:
                self.fn.add(_call("store", f"c_{n}", 0, f"a_{n}"))
            else:
                self.fn.add(f"v_{n} = a_{n}")
                self.fn.bound.add((inner, n))
        if steps is not None:
            for n in inner.names:
                if n.startswith(_STEP):
                    self.fn.add(_call("store", f"c_{n}", 0, 0))
            self.fn.add("return " + _call("generator_of", made,
                                          self._captured(steps)))
        elif isinstance(node, F.LambdaExpr):
            body = node.body
            if isinstance(body, list):
                body = body[0]
            if isinstance(body, F.ReturnStmt):
                body = body.value
            self.fn.add(f"return {self.expr(body, inner)}")
        else:
            self.block(node.body, inner)
        self._finish(fid, params, name, shape)
        self.fn = outer

    def _qualified(self, name, owner, scope) -> str:
        """The name of a function made in `scope`, or in the class `owner`
        there, as its errors say it."""
        if owner is not None:
            if name == "__init__" and any(
                    getattr(getattr(f, "target", None), "name", "")
                    == "_field_defaults" for f in owner.fields):
                name = "__new__"        # a named tuple's
            name = f"{self._class_name(owner)}.{name}"
        s = scope.function()
        if s is self.module or scope.home(
                name.partition(".")[0]) is self.module:     # by `global`
            return name
        around = getattr(s.node, "name", "<lambda>") if not isinstance(
            s.node, F.Comprehension) else "<genexpr>"
        if s.owner is None and s.parent is self.module:
            around = self._own_name(around)
        return self._qualified(around, s.owner, s.parent) \
            + f".<locals>.{name}"

    def _own_name(self, name) -> str:
        """What Python calls the module variable `name`."""
        return self.identities.get(name, (None, name))[1]

    def _class_name(self, st) -> str:
        return st.name if id(st) in self.inner_classes \
            else self._own_name(st.name)

    def _module_of(self, node, inner):
        """The module a function is written in; None for one that no name of
        the module leads to, where there are several."""
        while inner.parent is not self.module:
            inner = inner.parent
        name = inner.owner.name if inner.owner is not None else getattr(
            inner.node, "name", None)
        if name in self.identities or not self.identities:
            return self.identities.get(name, ("__main__",))[0]
        return "__main__" if name is not None else None

    def _enter_function(self, scope, params):
        for name in scope.names:
            if name in scope.cells:
                self.fn.add(f"c_{name}: Int = "
                            + _call("cell", _const(R.UNBOUND)))
            else:
                self.fn.add(f"v_{name}: Int = {_const(R.UNBOUND)}")

    def _finish(self, fid, params, name, shape):
        fn, scope = self.fn, self.fn.scope
        cells = [f"f{i}_{n}" for i, (_h, n) in enumerate(scope.free.values())]
        head = ", ".join(f"{p}: Int" for p in cells + params)
        fn.add(f"return {_const(R.NONE)}")
        self.functions.append(
            f"def {P}def_{fid}({head}) -> Int:\n" + "\n".join(fn.lines)
            + "\n")
        given = [_call("load", _call("get", "f", 4), i)
                 for i in range(len(cells))]
        text = [f"    if id == {fid}:"]
        if shape.names != ["a_0"]:
            known = [n for n in shape.names
                     if n not in (shape.rest, shape.others)]
            listed = _quoted("," + "".join(n + "," for n in known))
            takes = _call("takes", "n", 0 if shape.others else "names",
                          -1 if shape.rest else len(shape.positional), listed)
            for n in shape.names:
                if n == shape.rest:
                    given.append(_call("rest", "n", "args",
                                       len(shape.positional)))
                    continue
                if n == shape.others:
                    given.append(_call("rest_keywords", "n", "args", "names",
                                       listed))
                    continue
                at = shape.positional.index(n) if n in shape.positional \
                    else -1
                given.append(_call(
                    "argument", "f", "n", "args", "names", at, _quoted(n),
                    shape.defaults.index(n) if n in shape.defaults else -1))
            for i, code in enumerate(given[len(cells):]):
                text.append(f"        a{i}: Int = {code}")
            given[len(cells):] = [f"a{i}" for i in range(len(shape.names))]
            missing = [f"a{i} == {_const(R.UNBOUND)}"
                       for i, n in enumerate(shape.names) if n in known]
            text.append("        if " + " or ".join(
                ["not " + takes, *missing]) + ":")
            marked = [n + "=" * (n in shape.defaults) for n in known]
            text.append("            return " + _call(
                "bad_call", _quoted(name),
                _quoted(" ".join(marked[:len(shape.positional)])),
                _quoted(" ".join(marked[len(shape.positional):])),
                (shape.rest is not None) + 2 * (shape.others is not None),
                "n", "names"))
        else:
            given.append(_call("load", "args", 0))
        text.append(f"        return {P}def_{fid}({', '.join(given)})")
        self.enter.append("\n".join(text))

    # ── statements ──

    def block(self, stmts, scope):
        for s in stmts or []:
            make = getattr(self, "_" + type(s).__name__, None)
            if make is None:
                raise _Declined(type(s).__name__)
            make(s, scope)

    def _branch(self, stmts, scope):
        """Compile a block that may not run, and answer what it binds."""
        return self._branch_of(lambda s: self.block(stmts, s), scope,
                               _leaves(stmts))

    def _branch_of(self, body, scope, leaves):
        held = set(self.fn.bound)
        with self._indented():
            mark = len(self.fn.lines)
            body(scope)
            if len(self.fn.lines) == mark:
                self.fn.add("pass")
        out, self.fn.bound = self.fn.bound, held
        return None if leaves else out

    def _PassStmt(self, s, scope):
        pass

    def _GlobalStmt(self, s, scope):
        pass

    def _ImportStmt(self, s, scope):
        pass

    _FromImportStmt = _ImportStmt

    _NonlocalStmt = _GlobalStmt

    def _VarDecl(self, s, scope):
        if s.value is not None:
            self._write(s.name, self.expr(s.value, scope), scope)

    def _ExprStmt(self, s, scope):
        if isinstance(s.value, F.StringLiteral) \
                and not M.is_interpolated_literal(s.value) \
                or isinstance(s.value, F.EllipsisLiteral):
            return
        code = self.expr(s.value, scope)
        if not _atom(code):
            self.fn.add(code)

    def _AssignStmt(self, s, scope):
        self._assign(s.target, s.value, scope)

    def _assign(self, target, value, scope):
        if isinstance(target, F.IdentExpr):
            self._write(target.name, self.expr(value, scope), scope)
        elif isinstance(target, (F.TupleExpr, F.ListExpr)) \
                and isinstance(value, (F.TupleExpr, F.ListExpr)) \
                and len(target.elements) == len(value.elements) \
                and not any(map(_starred, target.elements + value.elements)):
            words = [self.fn.temp(w)
                     for w in self.operands(value.elements, scope)]
            for t, w in zip(target.elements, words):
                self._store(t, w, scope)
        else:
            self._store(target, self.fn.temp(self.expr(value, scope)), scope)

    def _MultiAssignStmt(self, s, scope):
        value = self.fn.temp(self.expr(s.value, scope))
        for t in s.targets:
            self._store(t, value, scope)

    def _store(self, target, word, scope):
        """Bind `target` to a word that is already in a variable."""
        fn = self.fn
        if isinstance(target, F.IdentExpr):
            self._write(target.name, word, scope)
        elif isinstance(target, (F.TupleExpr, F.ListExpr)):
            stars = [i for i, t in enumerate(target.elements) if _starred(t)]
            block = self._unpacked(word, len(target.elements), stars)
            for i, t in enumerate(target.elements):
                self._store(t.operand if _starred(t) else t,
                            fn.temp(_call("load", block, i)), scope)
        elif isinstance(target, F.MemberExpr):
            fn.add(_call("set_attribute", self.expr(target.obj, scope),
                         self._stored_slot(target, scope), word,
                         _quoted(target.member)))
        elif isinstance(target, F.SubscriptExpr):
            fn.add(_call("set_at", *self.operands(
                [target.obj, target.index], scope), word))
        elif isinstance(target, F.SliceExpr):
            fn.add(_call("replace_slice", *self._slice_words(
                target, scope), word))
        else:
            raise _Declined("an assignment target")

    def _stored_slot(self, target, scope):
        if target.member in ("__name__", "__class__"):
            raise _Declined("an assignment to " + target.member)
        return self._slot(target.member, scope)

    def _unpacked(self, word, count, stars) -> str:
        if len(stars) > 1:
            raise _Declined("two starred targets")
        return self.fn.temp(_call("unpack_rest", word, stars[0],
                                  count - 1 - stars[0]) if stars
                            else _call("unpack", word, count))

    def _bind_tree(self, tree, word, scope):
        """Bind a `for` target, which the parser gives as names."""
        if tree is None:
            raise _Declined("a loop target")
        if isinstance(tree, str):
            self._write(tree.lstrip("*").strip(), word, scope)
            return
        stars = [i for i, t in enumerate(tree) if isinstance(t, str)
                 and t.startswith("*")]
        block = self._unpacked(word, len(tree), stars)
        for i, t in enumerate(tree):
            self._bind_tree(t, self.fn.temp(_call("load", block, i)), scope)

    def _AugAssignStmt(self, s, scope):
        op = s.op.rstrip("=") or s.op
        t = s.target
        if isinstance(t, F.IdentExpr):
            old, value = self.operands([t, s.value], scope)
            self._write(t.name, self._operate(op, old, value, True), scope)
        elif isinstance(t, F.MemberExpr):
            obj = self.fn.temp(self.expr(t.obj, scope))
            slot = self._stored_slot(t, scope)
            old = self.fn.temp(_call("attribute", obj, slot, _quoted(
                t.member), _const(R.UNBOUND)))
            self.fn.add(_call("set_attribute", obj, slot, self._operate(
                op, old, self.expr(s.value, scope), True), _quoted(t.member)))
        elif isinstance(t, F.SubscriptExpr) and not t.attrs:
            obj, at = [self.fn.temp(w) for w in self.operands(
                [t.obj, t.index], scope)]
            old = self.fn.temp(_call("at", obj, at))
            new = self.fn.temp(self._operate(op, old, self.expr(
                s.value, scope), True))
            self.fn.add(_call("set_at", obj, at, new))
        else:
            raise _Declined("an augmented assignment")

    def _DelStmt(self, s, scope):
        for t in s.targets:
            if isinstance(t, F.IdentExpr):
                self._write(t.name, _call("deleted", self._raw_read(
                    t.name, scope), _quoted(t.name)), scope)
                self.fn.bound.discard((scope.home(t.name), t.name))
            elif isinstance(t, F.SubscriptExpr):
                self.fn.add(_call("delete_at", *self.operands(
                    [t.obj, t.index], scope)))
            elif isinstance(t, F.SliceExpr):
                self.fn.add(_call("delete_slice", *self._slice_words(t, scope)))
            elif isinstance(t, F.MemberExpr):
                self.fn.add(_call("delete_attribute", self.expr(
                    t.obj, scope), self._stored_slot(t, scope),
                    _quoted(t.member)))
            else:
                raise _Declined("a deleted slice")

    def _raw_read(self, name, scope) -> str:
        home = scope.home(name)
        if home is self.module:
            return _call("load", f"{P}globals()", self.globals[name])
        var = self._local(home, name)
        return _call("load", var, 0) if name in home.cells else var

    def _ReturnStmt(self, s, scope):
        word = self.expr(s.value, scope) if s.value is not None \
            else _const(R.NONE)
        if self.fn.caught:
            word = self.fn.temp(word)
            self._forget(0)
        self.fn.add("return " + word)

    def _forget(self, loops):
        """Unbind the names of the handlers a statement leaves that jumps out
        of all but `loops` loops."""
        for inside, name, scope in self.fn.caught:
            if inside >= loops:
                self._write(name, _const(R.UNBOUND), scope)
                self.fn.bound.discard((scope.home(name), name))

    # ── exceptions ──

    def _guard(self, key, scope, body) -> str:
        """Compile what `body` does as a guarded block, and answer the variable
        that holds what became of it: `UNBOUND` for an exception, `SKIP` if it
        ran to its end, `BREAK`, `CONTINUE`, or the value it returned."""
        fid = self._block_function(key, body)
        return self.fn.temp(_call("guarded", fid,
                                  self._captured(self.scopes[key])))

    def _block_function(self, key, body, step=None) -> int:
        """Compile what `body` does as a function of the image, whose number
        this answers. With `step`, a function that a `yield` can stop."""
        inner, fid = self.scopes[key], self.ids.setdefault(
            key, len(self.ids) + 1)
        self.raises = True
        outer, self.fn = self.fn, _Function(inner, None)
        if step is not None:
            for name in (_SENT, step):
                self._use(name, inner)
            self.fn.step = step
            self.fn.add(f"at: Int = {self._raw_read(step, inner)}")
            self.fn.add("while True:")
            self._place(self._new_step())
        body(inner)
        self.fn.add(f"return {_const(R.SKIP)}")
        # Last, because compiling a generator makes variables.
        head = [f"    f{i}_{name}: Int = " + _call("load", "cells", i)
                for i, (_home, name) in enumerate(inner.free.values())]
        self.functions.append(f"def {P}block_{fid}(cells: Int) -> Int:\n"
                              + "\n".join(head + self.fn.lines)
                              + f"\n    return {_const(R.SKIP)}\n")
        self.blocks.append(f"    if id == {fid}:\n"
                           f"        return {P}block_{fid}(cells)")
        self.fn = outer
        return fid

    # ── generators ──
    #
    # The body of a generator is a function that runs from one `yield` to the
    # next. Its variables are cells, and so is what a statement around a
    # `yield` has to keep. Such a statement is cut into steps (`_flat_…`); the
    # function is a loop over `if at == n:`, one for each step. A guarded block
    # with a `yield` in it is stopped and entered again the same way.

    def _hidden(self, scope, mark="0t") -> str:
        """A new variable of the generator `scope` is in."""
        home = scope.function()
        name = f"{mark}{len(home.names)}"
        home.names[name] = None
        self._use(name, scope)
        return name

    def _new_step(self) -> int:
        self.fn.steps += 1
        return self.fn.steps - 1

    def _place(self, step):
        """What is compiled next is `step`. What was before goes on there."""
        if step:
            self.fn.add(f"at = {step}")
        self.fn.depth = 2
        self.fn.add(f"if at == {step}:")
        self.fn.depth = 3

    def _go(self, step):
        self.fn.add(f"at = {step}")
        self.fn.add("continue")

    def _flat(self, stmts, scope):
        """`block` in a function that a `yield` can stop."""
        for s in stmts or []:
            if _yields(s):
                make = getattr(self, "_flat_" + type(s).__name__, None)
                if make is None:
                    raise _Declined("a yield in " + type(s).__name__)
                make(s, scope)
            else:
                self.block([s], scope)

    def _stop_at(self, step, scope):
        """Leave the function; it goes on at `step`."""
        self._write(self.fn.step, step, scope)
        self.fn.add(f"return {_const(R.YIELD)}")

    def _yield(self, e, scope):
        """Stop at `e`. Afterwards `_SENT` holds what it evaluates to."""
        fn, step = self.fn, self._new_step()
        if isinstance(e, F.YieldFromExpr):
            held = self._hidden(scope)
            self._write(held, _call("iter", self.expr(e.value, scope)), scope)
            self._write(_SENT, _const(R.NONE), scope)
            self._place(step)
            got = fn.temp(_call("delegate", self._raw_read(held, scope),
                                self._raw_read(_SENT, scope)))
            fn.add(f"if {got} != {_const(R.STOP)}:")
            with self._indented():
                self._write(_SENT, got, scope)
                self._stop_at(step, scope)
            self._write(_SENT, _call("delegated", self._raw_read(
                held, scope)), scope)
            return
        self._write(_SENT, self.expr(e.value, scope) if e.value is not None
                    else _const(R.NONE), scope)
        self._stop_at(step, scope)
        self._place(step)
        fn.add(f"if {self._raw_read(_SENT, scope)} == {_const(R.UNBOUND)}:")
        fn.add("    " + _call("throw", _call("thrown")))

    def _flat_ExprStmt(self, s, scope):
        self._yield(s.value, scope)

    def _flat_AssignStmt(self, s, scope):
        self._yield(s.value, scope)
        self._write(s.target.name, self._raw_read(_SENT, scope), scope)

    def _flat_IfStmt(self, s, scope):
        arms = [(s.condition, s.then_body)] + [
            (arm[0], arm[1]) for arm in s.elifs or []]
        todo, after = [], self._new_step()
        for cond, body in arms:
            step = self._new_step()
            self.fn.add(f"if {self.cond(cond, scope)}:")
            with self._indented():
                self._go(step)
            todo.append((step, body))
        self._flat(s.else_body, scope)
        for step, body in todo:
            self._go(after)
            self._place_only(step)
            self._flat(body, scope)
        self._place(after)

    def _place_only(self, step):
        """`_place`, where what was before does not go on there."""
        self.fn.depth = 2
        self.fn.add(f"if at == {step}:")
        self.fn.depth = 3

    def _flat_loop(self, s, scope, head):
        again, ended, after = (self._new_step() for _ in range(3))
        self._place(again)
        head(ended)
        self.fn.loops.append(_Flat(after, again))
        self._flat(s.body, scope)
        self.fn.loops.pop()
        self._go(again)
        self._place_only(ended)
        self._flat(s.else_body, scope)
        self._place(after)

    def _flat_WhileStmt(self, s, scope):
        def head(ended):
            self.fn.add(f"if {_negated(self.cond(s.condition, scope))}:")
            with self._indented():
                self._go(ended)
        self._flat_loop(s, scope, head)

    def _flat_ForStmt(self, s, scope):
        if s.is_async:
            raise _Declined("async")
        held = self._hidden(scope)
        self._write(held, _call("iter", self._loop_source(
            s.iterable, scope)), scope)

        def head(ended):
            e = self.fn.temp(_call("next", self._raw_read(held, scope)))
            self.fn.add(f"if {e} == {_const(R.STOP)}:")
            with self._indented():
                self._go(ended)
            self._bind_tree(M.for_target_tree(s.target), e, scope)
        self._flat_loop(s, scope, head)

    def _flat_guard(self, key, scope, body, nodes, closes) -> str:
        """`_guard` of `nodes`. `closes` says that the block does something
        when CPython closes a generator that is stopped in it."""
        if not _yields(nodes):
            return self._guard(key, scope, body)
        fn, step, inner = self.fn, self._new_step(), self._hidden(scope, _STEP)
        fid = self._block_function(key, body, inner)
        self._write(inner, 0, scope)
        self._place(step)
        if closes:
            fn.add(f"if {self._raw_read(inner, scope)} != 0:")
            fn.add("    " + _call("suspended", -1))
        r = fn.temp(_call("guarded", fid, self._captured(self.scopes[key])))
        fn.add(f"if {r} == {_const(R.YIELD)}:")
        with self._indented():
            if closes:
                self.closes = True
                fn.add(_call("suspended", 1))
            self._stop_at(step, scope)
        return r

    def _flat_TryStmt(self, s, scope):
        if not s.finally_body:
            self._flat_handlers(s, scope)
            return
        inside = [s.body, s.handlers, s.else_body]
        r = self._flat_guard((id(s), "finally"), scope, lambda inner:
                             self._flat_handlers(s, inner) if _yields(inside)
                             else self._handlers(s, inner), inside, True)
        e = _call("thrown")
        if _yields(s.finally_body):
            kept = []
            for word in (r, e):
                kept.append(self._hidden(scope))
                self._write(kept[-1], word, scope)
            self._unbind_caught(inside, scope)
            self._flat(s.finally_body, scope)
            r, e = (self.fn.temp(self._raw_read(n, scope)) for n in kept)
        else:
            e = self.fn.temp(e)
            self._unbind_caught(inside, scope)
            self.block(s.finally_body, scope)
        self.fn.add(f"if {r} == {_const(R.UNBOUND)}:")
        self.fn.add("    " + _call("throw", e))
        self._leave(r, inside, scope)

    def _flat_handlers(self, s, scope):
        if not s.handlers:
            self._flat(s.body, scope)
            return
        fn, held = self.fn, self._hidden(scope)
        r = self._flat_guard(
            (id(s), "try"), scope, lambda inner: self._flat(s.body, inner)
            if _yields(s.body) else self.block(s.body, inner), s.body,
            any(n in ("BaseException", "GeneratorExit") or n not in
                R.EXCEPTIONS for h in s.handlers
                for n in _caught(h) or ["BaseException"]))
        after, ended = self._new_step(), self._new_step()
        steps = [self._new_step() for _ in s.handlers]
        fn.add(f"if {r} == {_const(R.UNBOUND)}:")
        with self._indented():
            e = fn.temp(_call("thrown"))
            self._write(held, e, scope)
            self._unbind_caught(s.body, scope)
            for h, step in zip(s.handlers, steps):
                if h.exc_type is None:
                    self._go(step)
                    break
                fn.add(f"if {self._handles(h, e, scope)}:")
                with self._indented():
                    self._go(step)
            else:
                fn.add(_call("throw", e))
        fn.add(f"if {r} == {_const(R.SKIP)}:")
        with self._indented():
            self._go(ended)
        self._leave(r, s.body, scope)
        for h, step in zip(s.handlers, steps):
            self._go(after)
            self._place_only(step)
            self._handler_body(h, fn.temp(self._raw_read(held, scope)), scope,
                               self._flat)
        self._go(after)
        self._place_only(ended)
        self._flat(s.else_body, scope)
        self._place(after)

    def _flat_WithStmt(self, s, scope, at=0):
        item = s.items[at]
        held = self._hidden(scope)
        self._write(held, self.expr(item.expr, scope), scope)
        entered = self.fn.temp(_call("enter_context", self._raw_read(
            held, scope)))
        if item.alias is not None:
            self._write(_alias(item), entered, scope)
        r = self._flat_guard(
            (id(s), at), scope, lambda inner: self._flat_WithStmt(
                s, inner, at + 1) if at + 1 < len(s.items)
            else self._flat(s.body, inner), s.body, True)
        self._exit_context(s, self._raw_read(held, scope), r, scope)

    def _leave(self, r, stmts, scope):
        """Go on as the guarded block of `stmts` ended, which `r` says."""
        ways = _ways_out(stmts)
        for way, word in ((F.BreakStmt, R.BREAK), (F.ContinueStmt,
                                                   R.CONTINUE)):
            if way in ways:
                self.fn.add(f"if {r} == {_const(word)}:")
                with self._indented():
                    self.block([way()], scope)
        if F.ReturnStmt in ways:
            self.fn.add(f"if {r} != {_const(R.SKIP)} and "
                        f"{r} != {_const(R.UNBOUND)}:")
            with self._indented():
                self._forget(0)
                self.fn.add(f"return {r}")

    def _unbind_caught(self, nodes, scope):
        """Unbind the names of the handlers in `nodes` that an exception left:
        a handler that ends otherwise does it itself."""
        for name, held in self._caught_in(nodes):
            self.fn.add(f"if {self._raw_read(held, scope)} != "
                        f"{_const(R.UNBOUND)}:")
            with self._indented():
                self._write(held, _const(R.UNBOUND), scope)
                self._write(name, _const(R.UNBOUND), scope)
            self.fn.bound.discard((scope.home(name), name))

    def _TryStmt(self, s, scope):
        if not s.finally_body:
            self._handlers(s, scope)
            return
        r = self._guard((id(s), "finally"), scope,
                        lambda inner: self._handlers(s, inner))
        fn = self.fn
        e = fn.temp(_call("thrown"))
        self._unbind_caught([s.body, s.handlers, s.else_body], scope)
        self.block(s.finally_body, scope)
        if _leaves(s.finally_body):
            return
        fn.add(f"if {r} == {_const(R.UNBOUND)}:")
        fn.add("    " + _call("throw", e))
        self._leave(r, [s.body, s.handlers, s.else_body], scope)

    def _handlers(self, s, scope):
        if not s.handlers:
            self.block(s.body, scope)
            return
        r = self._guard((id(s), "try"), scope,
                        lambda inner: self.block(s.body, inner))
        fn, depth, ends = self.fn, self.fn.depth, []
        fn.add(f"if {r} == {_const(R.UNBOUND)}:")
        fn.depth += 1
        e = fn.temp(_call("thrown"))
        self._unbind_caught(s.body, scope)
        for h in s.handlers:
            if h.exc_type is not None:
                fn.add(f"if {self._handles(h, e, scope)}:")
                ends.append(self._handler(h, e, scope))
                fn.add("else:")
                fn.depth += 1
            elif h is not s.handlers[-1]:
                raise _Declined("a handler after a bare one")
            else:
                fn.depth -= 1
                ends.append(self._handler(h, e, scope))
                fn.depth += 1
        if s.handlers[-1].exc_type is not None:
            fn.add(_call("throw", e))
        fn.depth = depth
        if s.else_body:
            fn.add(f"if {r} == {_const(R.SKIP)}:")
            ends.append(self._branch(s.else_body, scope))
        ends = [e for e in (*ends, set(fn.bound)) if e is not None]
        fn.bound = set.intersection(*ends)
        self._leave(r, s.body, scope)

    def _handler(self, h, e, scope):
        """Compile the body of a handler one step in, as `_branch` does."""
        return self._branch_of(lambda s: self._handler_body(
            h, e, s, self.block), scope, _leaves(h.body))

    def _handles(self, h, e, scope) -> str:
        """The condition that `h` is for the exception `e`."""
        names = [_ident(n) for n in _caught(h)]
        return _call("handles", e, self.expr(names[0], scope) if isinstance(
            h.exc_type, str) else self._display(R.TUPLE, names, scope))

    def _handler_body(self, h, e, scope, run):
        held = self.held.get(id(h))
        if held:
            self._write(held, e, scope)
        if h.name:
            self._write(h.name, e, scope)
            self.fn.caught.append((len(self.fn.loops), h.name, scope))
        run(h.body, scope)
        if h.name:
            if not _leaves(h.body):
                self._write(h.name, _const(R.UNBOUND), scope)
            self.fn.bound.discard((scope.home(h.name), h.name))
            self.fn.caught.pop()
        if held and h.name and not _leaves(h.body):
            self._write(held, _const(R.UNBOUND), scope)

    def _WithStmt(self, s, scope, at=0):
        item, fn = s.items[at], self.fn
        m = fn.temp(self.expr(item.expr, scope))
        entered = fn.temp(_call("enter_context", m))
        if item.alias is not None:
            self._write(_alias(item), entered, scope)
        r = self._guard((id(s), at), scope, lambda inner: self._WithStmt(
            s, inner, at + 1) if at + 1 < len(s.items) else self.block(
                s.body, inner))
        self._exit_context(s, m, r, scope)

    def _exit_context(self, s, m, r, scope):
        fn = self.fn
        fn.add(f"if {r} == {_const(R.UNBOUND)}:")
        with self._indented():
            e = fn.temp(_call("thrown"))
            self._unbind_caught(s.body, scope)
            swallowed = _call("truth", _call("leave_context", m, e))
            fn.add(f"if not {swallowed}:")
            fn.add("    " + _call("throw", e))
        fn.add("else:")
        fn.add("    " + _call("leave_context", m, _const(R.NONE)))
        self._leave(r, s.body, scope)

    def _RaiseStmt(self, s, scope):
        self.raises = True
        if s.value is None:
            self.fn.add(_call("throw", self._read(self.held[id(s)], scope)))
        else:
            self.fn.add(_call("raise_value", self.expr(s.value, scope)))

    def _AssertStmt(self, s, scope):
        self.fn.add(f"if {_negated(self.cond(s.value, scope))}:")
        with self._indented():
            word, nothing = _const(R.UNBOUND), f'{NW.PREFIX}word("")'
            if s.msg is not None:
                word = self.fn.temp(self.expr(s.msg, scope))
            # What the text of an object is, is asked only if it is shown.
            self.fn.add(_call(
                "throw_with", f'{NW.PREFIX}word("AssertionError")', word,
                nothing if s.msg is None or self.raises
                else _call("plain", word)))

    def _IfStmt(self, s, scope):
        fn, depth, ends = self.fn, self.fn.depth, []
        arms = [(s.condition, s.then_body)] + [
            (arm[0], arm[1]) for arm in s.elifs or []]
        for cond, body in arms:
            if len(ends) > 0:
                fn.add("else:")
                fn.depth += 1
            fn.add(f"if {self.cond(cond, scope)}:")
            ends.append(self._branch(body, scope))
        if s.else_body:
            fn.add("else:")
            ends.append(self._branch(s.else_body, scope))
        else:
            ends.append(set(fn.bound))
        fn.depth = depth
        ends = [e for e in ends if e is not None]
        if ends:
            fn.bound = set.intersection(*ends)

    def _loop_body(self, s, scope, flag):
        held = set(self.fn.bound)
        self.fn.loops.append(flag)
        self.block(s.body, scope)
        self.fn.loops.pop()
        self.fn.bound = held

    def _WhileStmt(self, s, scope):
        fn = self.fn
        flag = fn.temp(0) if s.else_body else None
        # What the condition reads may be unbound the second time round.
        fn.bound -= _unbound_in(s.body, scope, self)
        fn.add("while True:")
        fn.depth += 1
        fn.add(f"if {_negated(self.cond(s.condition, scope))}:")
        with self._indented():
            if flag:
                fn.add(f"{flag} = 1")
            fn.add("break")
        self._loop_body(s, scope, flag)
        fn.depth -= 1
        self._loop_else(s, scope, flag)

    def _loop_else(self, s, scope, flag):
        if flag:
            self.fn.add(f"if {flag} == 1:")
            self._branch(s.else_body, scope)

    def _ForStmt(self, s, scope):
        if s.is_async:
            raise _Declined("async")
        fn = self.fn
        flag = fn.temp(0) if s.else_body else None
        source = self._loop_source(s.iterable, scope)
        fn.bound -= _unbound_in(s.body, scope, self)
        held = set(fn.bound)
        self._begin_loop(source, f"{flag} = 1" if flag else None)
        self._bind_tree(M.for_target_tree(s.target), self._element, scope)
        self._loop_body(s, scope, flag)
        fn.depth -= 1
        fn.bound = held
        self._loop_else(s, scope, flag)

    def _BreakStmt(self, s, scope, line="break", word=R.BREAK):
        self._forget(len(self.fn.loops))
        if self.fn.loops and isinstance(self.fn.loops[-1], _Flat):
            self._go(self.fn.loops[-1].after if line == "break"
                     else self.fn.loops[-1].again)
            return
        # Out of the loop a guarded block is in: whoever entered it goes on.
        self.fn.add(line if self.fn.loops else f"return {_const(word)}")

    def _ContinueStmt(self, s, scope):
        self._BreakStmt(s, scope, "continue", R.CONTINUE)

    def _FunctionDef(self, s, scope):
        code = self._make_function(s, scope, s.name)
        for d in reversed(_decorators(s)):
            code = _call("call_one", self.fn.temp(self.expr(d, scope)), code)
        self._write(s.name, code, scope)

    # ── classes ──

    def _bases(self, st, scope) -> list:
        """`[(name, whether only a run says that it is a class)]`."""
        names = [str(b) for b in st.bases]
        if names[-1:] == ["object"]:
            names.pop()
        out = []
        for b in names:
            home = scope.home(b)
            known = b in self.classes if home is self.module \
                else home is None and b in R.EXCEPTIONS
            if not known and (home is None or scope is self.module):
                raise _Declined("a class of this shape")
            out.append((b, not known))
        return out

    def _class_shape(self, st, scope):
        self._bases(st, scope)
        if st.decorators or st.keywords or st.nested_structs:
            raise _Declined("a class of this shape")
        for m in st.methods:
            if m.name.startswith("__") and m.name.endswith("__") \
                    and m.name not in (*_OWN_SLOTS, *R.SPECIAL,
                                       S.POST_INIT) \
                    and not (m.name == "__missing__"
                             and self._comes_from(st, "collections.ChainMap")):
                raise _Declined(f"the method {m.name}")
        for f in st.fields:
            name = f.name if isinstance(f, F.VarDecl) else getattr(
                getattr(f, "target", None), "name", "")
            if name.startswith("__") and name.endswith("__"):
                raise _Declined(f"the class variable {name}")

    def _comes_from(self, st, name) -> bool:
        """Whether the class `st` is `name` or made from it."""
        return st is not None and (st.name == name or any(
            self._comes_from(self.classes.get(str(b)), name)
            for b in st.bases))

    def _StructDef(self, s, scope):
        bases = [_call("base", self._read(b, scope)) if unknown
                 else self._read(b, scope)
                 for b, unknown in self._bases(s, scope)]
        name = _quoted(self._class_name(s))
        if len(bases) > 1:
            row = _call("seq", R.TUPLE, len(bases))
            for b in bases:
                row = _call("push", row, b)
            c = self.fn.temp(_call("class_of", name, row))
        else:
            c = self.fn.temp(_call("class", name, *(bases or [0])))
        inside, module = id(s) in self.inner_classes, "__main__"
        if inside:
            self._say_of(c, "__qualname__",
                         self._qualified(self._class_name(s), None, scope))
            around = scope.function()
            module = self._module_of(around.node, around)
        if self.identities:
            self._say_of(c, "__module__", module if inside else
                         self.identities.get(s.name, (module,))[0])
        if inside and self._asks_super(s):
            self._write(self._hidden_class(s), c, scope)
        own = _Scope(s, self.module)
        own.owner = s
        for f in s.fields:
            if isinstance(f, F.VarDecl) and f.value is None:
                continue
            name = f.name if isinstance(f, F.VarDecl) else getattr(
                f.target, "name", None)
            if name is None or self._reads(f.value, own.names):
                raise _Declined("a class variable of this shape")
            own.names[name] = None
            self.fn.add(_call("set", c, self._slot(name, own),
                              self.expr(f.value, scope)))
        properties = {}
        for m in s.methods:
            if getattr(m, "_synthesized", False):
                continue
            part = object_modules.property_part(m, properties)
            if part is not None:
                self.fn.add(_call("set", *part, self._make_function(
                    m, scope, m.name)))
                continue
            if m.name in own.names or self._reads(
                    list(m.param_defaults.values()), own.names):
                raise _Declined("a method that uses a class variable")
            own.names[m.name] = None
            code = self._make_function(m, scope, m.name)
            if object_modules.is_cached(m):
                code = _call("set", _call("property", code), 4,
                             self._slot(m.name, own))
            elif [str(d) for d in m.decorators] == ["property"]:
                code = properties[m.name] = self.fn.temp(
                    _call("property", code))
            for d in m.decorators if m.name not in properties \
                    and not object_modules.is_cached(m) else ():
                kind = {"staticmethod": R.STATIC,
                        "classmethod": R.CLASSMETHOD}.get(str(d))
                if kind is None or len(m.decorators) > 1:
                    raise _Declined("a method decorator")
                code = _call("wrap", kind, code)
            self.fn.add(_call("set", c, self._slot(m.name, own), code))
        if "__eq__" in own.names and "__hash__" not in own.names:
            self.fn.add(_call("set", c, self._slot("__hash__", own),
                              _const(R.NONE)))
        self._write(s.name, c, scope)

    def _say_of(self, c, what, text):
        """Keep `text` in the class `c`, where the runtime asks for `what`."""
        self.fn.add(_call("set", c, self.slots.setdefault(
            what, _FIRST_SLOT + len(self.slots)), _call(
                "say", _quoted(text))))

    def _reads(self, node, names) -> bool:
        return any(isinstance(n, F.IdentExpr) and n.name in names
                   for n in self._nodes(node if isinstance(node, list)
                                        else [node]))

    # ── the whole program ──

    def text(self) -> str:
        self.fn = _Function(self.module, None)
        size = len(self.globals)
        self.fn.add(f"{P}keep_globals({_call('block', size)})")
        for i in range(size):
            self.fn.add(_call("store", f"{P}globals()", i,
                              _const(R.UNBOUND)))
        self.block(self.stmts, self.module)
        if self.closes:
            self.fn.add(_call("finish"))
        self.functions.append(f"def {P}program() -> Int:\n"
                              + "\n".join(self.fn.lines) + "\n    return 0\n")
        if self.raises:
            self.functions += [
                f"{P}state_held = 0\n",
                f"def {P}state() -> Int:\n    global {P}state_held\n"
                f"    if {P}state_held == 0:\n"
                f"        {P}state_held = {_call('new_state')}\n"
                f"    return {P}state_held\n",
                f"def {P}enter_block(id: Int, cells: Int) -> Int:\n"
                + "".join(b + "\n" for b in self.blocks)
                + f"    return {_const(R.UNBOUND)}\n"]
        if self.literals:
            held = "".join(R.encoded(t).hex() + " " for t in self.literals)
            self.functions += [
                f"{P}literals_held = 0\n",
                f"def {P}literal(i: Int) -> Int:\n"
                f"    global {P}literals_held\n"
                f"    if {P}literals_held == 0:\n"
                f"        {P}literals_held = "
                + _call("literals", f'{NW.PREFIX}word("{held}")',
                        len(self.literals))
                + f"\n    return {_call('load', P + 'literals_held', 'i')}\n"]
        for value, i in self.integers.items():
            digits = f'{NW.PREFIX}word("{value:x}")'
            self.functions += [
                f"{P}big_{i}_held = 0\n",
                f"def {P}big_{i}() -> Int:\n    global {P}big_{i}_held\n"
                f"    if {P}big_{i}_held == 0:\n        {P}big_{i}_held = "
                + _call("big_parsed", digits, 0, 16, "False")
                + f"\n    return {P}big_{i}_held\n"]
        hashed = any(_MAKES_HASHED.search(f) for f in self.functions)
        out = [f"{P}held = 0\n",
               f"def {P}globals() -> Int:\n    return {P}held\n",
               f"def {P}keep_globals(p: Int) -> Int:\n    global {P}held\n"
               f"    {P}held = p\n    return p\n",
               *self.functions,
               *self._method_texts(hashed),
               f"def {P}slots() -> Int:\n    return {len(self.slots)}\n",
               *object_modules.tables(self.functions_of, self.slots),
               *self._special_slots(),
               self._enter("enter", "f: Int, ", self.enter),
               self._enter("enter_builtin", "", self._builtin_arms()),
               self._enter("enter_type", "", self._type_arms())]
        return "\n".join(out)

    def _special_slots(self) -> list:
        """The function that says where a class keeps each of them."""
        if not self.special:
            return []
        return [f"def {P}special_slot(k: Int) -> Int:\n" + "".join(
            f"    if k == {R.SPECIAL[n]}:\n        return "
            f"{self._slot(n, self.module)}\n"
            for n in sorted(self.special, key=R.SPECIAL.get))
            + "    return 0\n"]

    @staticmethod
    def _enter(name, more, arms) -> str:
        return (f"def {P}{name}(id: Int, {more}n: Int, args: Int, names: Int)"
                f" -> Int:\n" + "".join(a + "\n" for a in arms)
                + "    return " + _call("die", _quoted(
                    "a call of this builtin is not lowered on this path"))
                + "\n")

    def _builtin_arms(self) -> list:
        """What a builtin that is kept as a value does with a block of words."""
        out = []
        for name, i in list(self.builtins.items()):
            if name.startswith("str."):
                call = f"{self._method(name[4:])}({_call('load', 'args', 0)}"\
                       f", n - 1, args, names)"
                out.append(f"    if id == {i}:\n        if n < 1:\n"
                           f"            {_call('count_wrong', _quoted(name))}"
                           f"\n        return {call}")
            else:
                out.append(self._arms(name, i))
        return out

    def _type_arms(self) -> list:
        return [self._arms(name, _KIND_OF_TYPE[name])
                for name in sorted(self.types) if name in _BUILTINS]

    def _arms(self, name, i) -> str:
        lines = [f"    if id == {i} and names == 0:"]
        many = name in ("min", "max")
        for n in range(4):
            code = _BUILTINS[name](
                [_call("load", "args", j) for j in range(n)], {})
            if code is not None and not (many and n > 1):
                lines += [f"        if n == {n}:", f"            return {code}"]
        if many:
            lines += ["        if n > 1:", "            return " + _BUILTINS[
                name]([_call("rest", "n", "args", 0)], {})]
        lines.append("        return " + _call("count_wrong", _quoted(name)))
        return "\n".join(lines)


#: The variable of a generator that carries a value out of a `yield` and the
#: one that is sent back in, `UNBOUND` for an exception; and what the names of
#: the variables that hold a step begin with. No Python name starts so.
_SENT, _STEP = "0sent", "0step"


def _yields(node) -> bool:
    """Whether a `yield` of this function is in `node`."""
    if isinstance(node, (list, tuple)):
        return any(map(_yields, node))
    if isinstance(node, (F.YieldExpr, F.YieldFromExpr)):
        return True
    if not hasattr(node, "__dataclass_fields__") or isinstance(node, (
            F.FunctionDef, F.LambdaExpr, F.StructDef)):
        return False
    return any(map(_yields, _fields(node)))


def _in_loops(stmts) -> set:
    """The ids of the classes made in a loop of the function they are in."""
    out, todo = set(), [(s, False) for s in stmts]
    while todo:
        n, looped = todo.pop()
        if isinstance(n, (list, tuple)):
            todo += [(x, looped) for x in n]
        elif hasattr(n, "__dataclass_fields__"):
            if looped and isinstance(n, F.StructDef):
                out.add(id(n))
            looped = isinstance(n, (F.ForStmt, F.WhileStmt)) or looped \
                and not isinstance(n, (F.FunctionDef, F.StructDef))
            todo += [(x, looped) for x in _fields(n)]
    return out


class _Lift:
    """Makes every `yield` a statement or the value of an assignment to a name,
    where what is evaluated before it does not depend on when that is done."""

    def __init__(self, stmts):
        self.count = 0
        #: How often each name is bound, and those bound from another function.
        self.bound, self.shared, self.local = {}, set(), set()
        for n in M.iter_nodes(stmts):
            if isinstance(n, (F.GlobalStmt, F.NonlocalStmt)):
                self.shared.update(n.names)
            for name in self._binds(n):
                self.bound[name] = self.bound.get(name, 0) + 1
        self.stmts = self._in(stmts)

    @staticmethod
    def _binds(n) -> list:
        if isinstance(n, (F.FunctionDef, F.StructDef, F.WalrusExpr,
                          F.VarDecl, F.ExceptHandler)):
            out = [n.name] if n.name else []
            if isinstance(n, F.FunctionDef):
                out += _parameters(n).names
            return out
        out, todo = [], [getattr(n, "target", None),
                         *(getattr(n, "targets", None) or ())]
        while todo:
            t = todo.pop()
            if isinstance(t, F.IdentExpr):
                out.append(t.name)
            elif isinstance(t, str):
                out += re.findall(r"[^\W\d]\w*", t)
            elif isinstance(t, (F.TupleExpr, F.ListExpr)):
                todo += t.elements
            elif isinstance(t, F.UnaryOp):
                todo.append(t.operand)
        return out

    def _in(self, stmts):
        """`stmts` with the functions in them done."""
        for n in M.iter_nodes(stmts):
            if isinstance(n, F.FunctionDef) and _yields(n.body):
                around, self.local = self.local, set(_parameters(n).names)
                for m in M.iter_nodes(n.body):
                    self.local.update(self._binds(m))
                n.body = self._block(n.body)
                self.local = around
        return stmts

    def _block(self, stmts) -> list:
        out = []
        for s in stmts or []:
            if _yields(s):
                self._statement(s, out)
            out.append(s)
        return out

    def _statement(self, s, out):
        """Put the `yield`s of `s` before it, in `out`."""
        if isinstance(s, F.IfStmt):
            s.condition = self._expr(s.condition, out)
            s.then_body = self._block(s.then_body)
            s.elifs = [(arm[0], self._block(arm[1])) for arm in s.elifs or []]
            s.else_body = self._block(s.else_body)
        elif isinstance(s, F.WhileStmt):
            if _yields(s.condition):
                if s.else_body:
                    raise _Declined("a yield in a condition")
                inside: list = []
                cond = self._expr(s.condition, inside)
                s.condition = F.BoolLiteral(value=True)
                s.body = inside + [F.IfStmt(
                    condition=F.UnaryOp(op="not", operand=cond),
                    then_body=[F.BreakStmt()], elifs=[], else_body=None)] \
                    + self._block(s.body)
            else:
                s.body = self._block(s.body)
                s.else_body = self._block(s.else_body)
        elif isinstance(s, F.ForStmt):
            s.iterable = self._expr(s.iterable, out)
            s.body = self._block(s.body)
            s.else_body = self._block(s.else_body)
        elif isinstance(s, F.TryStmt):
            s.body = self._block(s.body)
            for h in s.handlers:
                h.body = self._block(h.body)
            s.else_body = self._block(s.else_body)
            s.finally_body = self._block(s.finally_body)
        elif isinstance(s, F.WithStmt):
            s.items[0].expr = self._expr(s.items[0].expr, out)
            s.body = self._block(s.body)
        elif isinstance(s, (F.ExprStmt, F.AssignStmt)) and isinstance(
                s.value, (F.YieldExpr, F.YieldFromExpr)) and (
                    isinstance(s, F.ExprStmt)
                    or isinstance(s.target, F.IdentExpr)):
            s.value.value = self._expr(s.value.value, out)
        elif isinstance(s, (F.ExprStmt, F.AssignStmt, F.MultiAssignStmt,
                            F.ReturnStmt, F.VarDecl, F.RaiseStmt,
                            F.AssertStmt, F.AugAssignStmt)):
            if isinstance(s, F.AugAssignStmt) and not self._steady(s.target):
                raise _Declined("a yield after what it may change")
            s.value = self._expr(s.value, out)

    def _expr(self, e, out):
        """`e` with a name for each `yield` in it, assigned in `out`."""
        if not _yields(e):
            return e
        if isinstance(e, (F.YieldExpr, F.YieldFromExpr)):
            e.value = self._expr(e.value, out)
            self.count += 1
            name = f"0got{self.count}"
            out.append(F.AssignStmt(target=_ident(name), value=e))
            return _ident(name)
        # Where the operands of `e` are, in the order they are evaluated.
        always = 99
        if isinstance(e, F.CallExpr):
            places = [(e, "func")] + [(e.args, i) for i in range(len(e.args))]
            if any(_yields(v) for _k, v in e.kwargs):
                raise _Declined("a yield in a keyword argument")
        elif isinstance(e, F.BinaryOp):
            places = [(e, "left"), (e, "right")]
            always = 1 if e.op in ("and", "or") else 2
        elif isinstance(e, F.CompareChain):
            places, always = [(e.operands, i) for i in range(
                len(e.operands))], 2
        elif isinstance(e, F.TernaryExpr):
            places, always = [(e, "condition"), (e, "then_val"),
                              (e, "else_val")], 1
        elif isinstance(e, F.UnaryOp):
            places = [(e, "operand")]
        elif isinstance(e, (F.TupleExpr, F.ListExpr)):
            places = [(e.elements, i) for i in range(len(e.elements))]
        elif isinstance(e, F.SubscriptExpr):
            places = [(e, "obj"), (e, "index")]
        elif isinstance(e, F.MemberExpr):
            places = [(e, "obj")]
        elif isinstance(e, F.WalrusExpr):
            places = [(e, "value")]
        else:
            raise _Declined("a yield in " + type(e).__name__)
        before = []
        for n, (held, at) in enumerate(places):
            x = held[at] if isinstance(held, list) else getattr(held, at)
            if _yields(x):
                if n >= always or not all(map(self._steady, before)):
                    raise _Declined("a yield after what it may change")
                x = self._expr(x, out)
                if isinstance(held, list):
                    held[at] = x
                else:
                    setattr(held, at, x)
            before.append(x)
        return e

    def _steady(self, e) -> bool:
        """Whether `e` is the same before and after a `yield`."""
        if isinstance(e, F.IdentExpr):
            return e.name[:1] == "0" or e.name not in self.shared and (
                e.name in self.local or self.bound.get(e.name, 0) < 2)
        if isinstance(e, F.MemberExpr):
            return e.member in _METHODS and self._steady(e.obj)
        if isinstance(e, F.TupleExpr):
            return all(map(self._steady, e.elements))
        return _constant(e)


class _Indented:
    def __init__(self, fn):
        self.fn = fn

    def __enter__(self):
        self.fn.depth += 1

    def __exit__(self, *exc):
        self.fn.depth -= 1


class _Parameters:
    """`names` in the order the compiled function takes them."""

    def __init__(self, params, kwonly=(), defaults=()):
        self.names, self.positional = [], []
        self.rest = self.others = None
        for name, *_ann in params:
            if name.startswith("**"):
                self.others = name[2:]
                self.names.append(self.others)
                continue
            if name in ("*", "/"):
                continue
            if name.startswith("*"):
                self.rest = name = name[1:]
            elif self.rest is None and name not in kwonly:
                self.positional.append(name)
            self.names.append(name)
        self.defaults = list(defaults)


def _defaults_of(fn) -> list:
    """`[(parameter, default)]`, in the order they are evaluated."""
    if isinstance(fn, F.LambdaExpr):
        return [(p[0], p[1]) for p in fn.params or []
                if len(p) > 1 and p[1] is not None]
    return [(p[0], fn.param_defaults[p[0]]) for p in fn.params
            if p[0] in fn.param_defaults]


def _parameters(fn) -> _Parameters:
    return _Parameters(fn.params or [], getattr(fn, "kwonly", ()) or (),
                       [n for n, _v in _defaults_of(fn)])


def _decorators(fn) -> list:
    """A plain function's decorators as expressions."""
    out = []
    for d in getattr(fn, "decorators", None) or []:
        if isinstance(d, str):
            if not d.isidentifier():
                raise _Declined("a decorator")
            d = F.IdentExpr(name=d)
        elif not isinstance(d, (F.CallExpr, F.IdentExpr)):
            raise _Declined("a decorator")
        out.append(d)
    return out


def _caught(handler) -> list:
    """The names of the classes a handler is for."""
    held = handler.exc_type
    names = [held] if isinstance(held, str) else list(held or [])
    if not all(isinstance(n, str) and n.replace(".", "_").isidentifier()
               for n in names):
        raise _Declined("a handler of this shape")
    return names


def _ident(name):
    return F.IdentExpr(name=name)


def _alias(item) -> str:
    name = item.alias if isinstance(item.alias, str) else getattr(
        item.alias, "name", "")
    if not name.isidentifier():
        raise _Declined("a `with` target")
    return name


def _ways_out(nodes) -> set:
    """The kinds of statement in `nodes` that leave them: `break`, `continue`
    and `return`."""
    out = set()
    for n in nodes if isinstance(nodes, (list, tuple)) else [nodes]:
        if isinstance(n, (list, tuple)):
            out |= _ways_out(n)
        elif isinstance(n, (F.BreakStmt, F.ContinueStmt, F.ReturnStmt)):
            out.add(type(n))
        elif isinstance(n, (F.ForStmt, F.WhileStmt)):
            out |= _ways_out(n.body) & {F.ReturnStmt}
            out |= _ways_out(n.else_body or [])
        elif hasattr(n, "__dataclass_fields__") and not isinstance(
                n, (F.FunctionDef, F.LambdaExpr, F.StructDef)):
            out |= _ways_out(list(_fields(n)))
    return out


def _names_of(tree) -> list:
    if tree is None:
        raise _Declined("a loop target")
    if isinstance(tree, str):
        return [tree.lstrip("*").strip()]
    return [n for t in tree for n in _names_of(t)]


def _starred(node) -> bool:
    return isinstance(node, F.UnaryOp) and node.op == "*"


def _splat(node) -> bool:
    return isinstance(node, F.UnaryOp) and node.op == "**"


def _constant(node) -> bool:
    """Whether CPython has the value of `node` before the program runs."""
    if isinstance(node, F.UnaryOp):
        node = node.operand if node.op == "-" else None
        return isinstance(node, (F.IntLiteral, F.FloatLiteral))
    if isinstance(node, F.TupleExpr):
        return all(map(_constant, node.elements))
    return isinstance(node, (F.IntLiteral, F.FloatLiteral, F.BoolLiteral,
                             F.NoneLiteral)) \
        or isinstance(node, F.IdentExpr) and node.name in (
            "None", "True", "False") \
        or isinstance(node, F.StringLiteral) \
        and not M.is_interpolated_literal(node)


@functools.lru_cache(maxsize=4)
def _keywords_at(source) -> dict:
    """`{(line, column) of the "(" of a call: its keywords as they are
    written, None for a ``**``}`, for the calls that have one."""
    lines, out = source.splitlines(keepends=True), {}
    for n in ast.walk(ast.parse(source)):
        if not isinstance(n, ast.Call) or all(k.arg for k in n.keywords):
            continue
        row = n.func.end_lineno - 1
        at = len(lines[row].encode()[:n.func.end_col_offset].decode())
        while lines[row][at] in " \t)":
            at += 1
        if lines[row][at] == "(":
            out[row + 1, at + 1] = [k.arg for k in n.keywords]
    return out


def _place(node):
    """Where `node` starts in the source, or None."""
    return min(((n.line, n.col) for n in M.iter_nodes([node])
                if getattr(n, "line", 0)), default=None)


def _negated(cond: str) -> str:
    return cond[4:] if cond.startswith("not ") else "not " + cond


def _leaves(stmts) -> bool:
    return bool(stmts) and isinstance(stmts[-1], (
        F.ReturnStmt, F.RaiseStmt, F.BreakStmt, F.ContinueStmt))


def _unbound_in(body, scope, program) -> set:
    """The variables a `del` in `body` unbinds."""
    return {(scope.home(t.name), t.name) for s in M.iter_nodes(body)
            if isinstance(s, F.DelStmt) for t in s.targets
            if isinstance(t, F.IdentExpr)}


def _fixed(name, *counts, **named):
    """A builtin whose function takes its arguments as they are."""
    def make(args, kwargs):
        for key, at in named.items():
            if key in kwargs and len(args) == at:
                args = args + [kwargs.pop(key)]
        return _call(name, *args) if len(args) in counts and not kwargs \
            else None
    return make


def _said(name):
    """A builtin that answers a condition."""
    made = _fixed(*name) if isinstance(name, tuple) else _fixed(name, 1)

    def make(args, kwargs):
        code = made(args, kwargs)
        return code and _call("bool", code)
    return make


def _extreme(op):
    def make(args, kwargs):
        if not args or set(kwargs) - {"key", "default"} \
                or len(args) > 1 and "default" in kwargs:
            return None
        over = args[0]
        if len(args) > 1:
            over = _call("seq", R.LIST, len(args))
            for a in args:
                over = _call("push", over, a)
        # `kwargs` were computed before the call in the order they are written;
        # none of these texts computes anything another one changes.
        return _call("extreme", over, kwargs.get("key", _NONE), kwargs.get(
            "default", _const(R.UNBOUND)), op)
    return make


def _make(kind, empty):
    def make(args, kwargs):
        if kwargs or len(args) > 1:
            return None
        if not args:
            return empty
        return _call("new_list", args[0]) if kind == R.LIST \
            else _call("seq_of", kind, args[0])
    return make


def _over(name):
    """A builtin of any number of iterables."""
    def make(args, kwargs):
        lead = 1 if name == "map" else 0
        if kwargs or len(args) < 2 * lead:
            return None
        rows = _call("seq", R.LIST, max(len(args), 1))
        for a in args[lead:]:
            rows = _call("push", rows, a)
        return _call(name, *args[:lead], rows)
    return make


def _dict(args, kwargs):
    if len(args) > 1:
        return None
    code = _call("dict")
    if args:
        code = _call("dict_take_in", code, args[0])
    for key, word in kwargs.items():
        code = _call("dict_put", code, _call("say", _quoted(key)), word)
    return code


def _encoded(args, kwargs):
    """`bytes(text, encoding)`."""
    words = [*args, *(v for k, v in kwargs.items() if k == "encoding")]
    if len(words) != 2 or len(words) != len(args) + len(kwargs):
        return None
    return _call("str_encode", *words, f'{P}say("strict")')


def _range(args, kwargs):
    zero, one = _const(NW.small_word(0)), _const(NW.small_word(1))
    if kwargs or not 1 <= len(args) <= 3:
        return None
    if len(args) == 1:
        args = [zero, args[0]]
    return _call("range", *args, *([one] if len(args) == 2 else []))


def _sorted(args, kwargs):
    if len(args) != 1 or set(kwargs) - {"key", "reverse"}:
        return None
    return _call("sorted", args[0], kwargs.get("key", _NONE),
                 kwargs.get("reverse", _const(R.FALSE)))


def _radix(base, mark):
    return lambda args, kwargs: None if len(args) != 1 or kwargs else _call(
        "radix", args[0], base, ord(mark))


def _either(*makers):
    """The first of these that takes the arguments."""
    def make(args, kwargs):
        for m in makers:
            code = m(list(args), dict(kwargs))
            if code is not None:
                return code
        return None
    return make


def _nothing(word):
    return lambda args, kwargs: None if args or kwargs else word


def _with(name, count, *more):
    """A builtin given `count` arguments and these besides."""
    return lambda args, kwargs: None if len(args) != count or kwargs \
        else _call(name, *args, *more)


def _with_first(name, first):
    """A builtin of one argument, whose function takes `first` before it."""
    return lambda args, kwargs: None if len(args) != 1 or kwargs \
        else _call(name, first, args[0])


def _slice(args, kwargs):
    if kwargs or not 1 <= len(args) <= 3:
        return None
    args = [_NONE, *args] if len(args) == 1 else args
    return _call("slice_object", *args, *([_NONE] * (3 - len(args))))


_ZERO = _const(NW.small_word(0))
#: `{builtin: (words, {keyword: word}) -> its text, or None}`.
_BUILTINS = {
    "slice": _slice, "hash": _fixed("hash_word", 1),
    "len": _fixed("len", 1), "abs": _fixed("abs", 1),
    "repr": _fixed("repr", 1), "ascii": _fixed("ascii", 1), "chr": _fixed("chr", 1),
    "ord": _fixed("ord", 1), "type": _fixed("type", 1),
    "iter": _fixed("iter", 1), "divmod": _fixed("divmod", 2),
    "any": _fixed("any", 1), "all": _fixed("all", 1),
    "reversed": _fixed("reversed", 1), "filter": _fixed("filter", 2),
    "bin": _radix(2, "b"), "oct": _radix(8, "o"), "hex": _radix(16, "x"),
    "callable": _said("callable"),
    "isinstance": _said(("isinstance", 2)),
    "issubclass": _said(("issubclass", 2)),
    "str": _either(_nothing(f'{P}say("")'), _fixed("str", 1)),
    "int": _either(_nothing(_ZERO), _fixed("to_int", 1),
                   _fixed("to_int_base", 2, base=1)),
    "float": _either(_nothing("0"), _fixed("to_float", 1)),
    "bool": _either(_nothing(_const(R.FALSE)), _said("truth")),
    "list": _make(R.LIST, _call("seq", R.LIST, 4)),
    "tuple": _make(R.TUPLE, _call("seq", R.TUPLE, 1)),
    "set": _either(_nothing(_call("set_new", R.SET)),
                   _with_first("set_from", R.SET)),
    "frozenset": _either(_nothing(_call("set_new", R.FROZENSET)),
                         _with_first("set_from", R.FROZENSET)),
    "dict": _dict,
    "bytes": _either(_nothing(_call("blob", f'{NW.PREFIX}word("")')),
                     _fixed("to_bytes", 1),
                     _encoded),
    "pow": _either(_fixed("pow", 2), _fixed("pow_mod", 3)),
    "round": _either(_with("round", 1), _fixed("round_to", 2, ndigits=1)),
    "sum": _either(_with("sum", 1, _ZERO), _fixed("sum", 2, start=1)),
    "enumerate": _either(_with("enumerate", 1, _ZERO),
                         _fixed("enumerate", 2, start=1)),
    "next": _either(_with("next_value", 1, _const(R.UNBOUND)),
                    _fixed("next_value", 2)),
    "format": _either(_with("format", 1, f'{P}say("")'),
                      lambda a, k: None if len(a) != 2 or k else _call(
                          "format", a[0], _call("lit", _call("need_text",
                                                             a[1])))),
    "min": _extreme(0), "max": _extreme(2), "zip": _over("zip"),
    "map": _over("map"), "range": _range, "sorted": _sorted,
    "print": None, "super": None, S.CAUSED: _fixed("caused", 2),
    **{f"{module}.{name}": _fixed(function, count)
       for module, table in PM.NATIVE.items()
       for name, (function, count) in table.items()},
}
#: The builtins that take a `**` argument, by the function for a list of the
#: others and a dict of the keywords.
_TAKES_NAMED = {"dict": "dict_of", "print": "print_named"}
_UNSUPPORTED_METHODS = frozenset(
    n for t in (str, int, float, list, tuple, dict, set, bytes)
    for n in dir(t) if not n.startswith("__")) - set(_METHODS) | {
        "mapping"}

#: Nodes with nothing to declare of their own.
_KNOWN = {getattr(F, n) for n in (
    "IntLiteral", "FloatLiteral", "StringLiteral", "BoolLiteral",
    "NoneLiteral", "EllipsisLiteral", "IdentExpr", "CallExpr", "BinaryOp",
    "CompareChain", "UnaryOp", "TernaryExpr", "MemberExpr", "SubscriptExpr",
    "SliceExpr", "YieldExpr", "YieldFromExpr", "ListExpr", "TupleExpr", "DictExpr", "SetExpr", "ExprStmt", "IfStmt", "WhileStmt",
    "ReturnStmt", "RaiseStmt", "AssertStmt", "PassStmt", "BreakStmt",
    "ContinueStmt")}


def _reads_as_python(source: str) -> bool:
    """Whether CPython takes this text for a program, and the parser of this
    tree keeps what `formal/python_source.py` cannot put back."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return False
    # A file of definitions is a library, or a program for the entry stub.
    return S.kept_whole(tree) and any(
        not isinstance(s, (ast.FunctionDef, ast.ClassDef, ast.Assign,
                           ast.AnnAssign, ast.Import, ast.ImportFrom))
        and not (isinstance(s, ast.Expr)
                 and isinstance(s.value, ast.Constant)) for s in tree.body)


def lowered(source: str, first=False):
    """The program `source` as the text of one in the words above, or None.
    `first` is whether it is compiled so before anything else was tried."""
    try:
        return _lowered(source, first)
    except (PC.Unknown, _Declined, SyntaxError):
        return None


def declined(source: str):
    """What `lowered` has no words for in `source`, None if it has all."""
    try:
        _lowered(source, False)
    except PC.Unknown:
        return "a named tuple whose fields only a run of the program says"
    except (_Declined, SyntaxError) as e:
        return str(e)
    return None


def _lowered(source, first):
    source = python_classes.expanded(PC.expanded(
        python_match.without_match(source)))
    if not _reads_as_python(source):
        raise _Declined("a statement the parser reads otherwise than Python")
    stmts, renamed = S.completed(source)
    text = _Program(stmts, source, first, renamed).text()
    runtime, numbers = R.source_of(text)
    return f"{NW.source_of(numbers | {NW.WORD})}\n{runtime}\n{text}\n" \
           f"{P}program()\n"


def _goes_first(source: str) -> bool:
    """Whether a build with the kinds read from the source would take one word
    for another (`formal/mixed_kinds.py`)."""
    from formal import mixed_kinds                   # lazy — cycle
    stmts = S.parsed(source)
    return WI.leaves_a_word(source) or python_match.looks_inside(source) \
        or _outgrows_or_is_early(stmts) or _asks_the_system(stmts) \
        or mixed_kinds.in_one_place(stmts)


def _asks_the_system(stmts) -> bool:
    """Whether the program imports `os`: the module of the first build answers
    `os.path.exists` with a number and `os.getcwd` with an address."""
    return any(name.split(".")[0] in ("os", "posixpath")
               for s in stmts if isinstance(s, (F.ImportStmt, F.FromImportStmt))
               for name in (s.module or "", *(
                   m for m, _alias in getattr(s, "extra", None) or ())))


def _outgrows_or_is_early(stmts) -> bool:
    """Whether a function that makes containers calls itself: each frame of the
    first build has the room for all of them, and sixty fill the stack. Or a
    default names a function that is defined further down, a NameError the
    first build does not see."""
    early = {s.name: i for i, s in enumerate(stmts)
             if isinstance(s, F.FunctionDef)}
    for i, fn in enumerate(stmts):
        if not isinstance(fn, F.FunctionDef):
            continue
        nodes = list(M.iter_nodes(fn.body))
        if any(isinstance(n, F.CallExpr) and getattr(n.func, "name", None)
               == fn.name for n in nodes) and any(isinstance(n, (
                   F.ListExpr, F.DictExpr, F.SetExpr, F.Comprehension,
                   F.SliceExpr))
                   for n in nodes):
            return True
        if any(isinstance(n, F.IdentExpr) and early.get(n.name, -1) >= i
               for n in M.iter_nodes(list((fn.param_defaults or {}).values()))):
            return True
    return False


def retrying_with_objects(build):
    """`build`, repeated on the program in these words if it was refused, or
    done so to begin with if a word would be read as another kind's.

    The second build reads a file of its own: what else the pipeline asks of a
    source file (its templates, its line numbers) it has to ask of the text
    that is compiled."""
    @functools.wraps(build)
    def run(source_path, output=None, *args, **kwargs):
        from formal.arm64_codegen import CodegenError       # lazy — cycle
        from formal.build import FormalBuildError
        refusals = (CodegenError, FormalBuildError)
        source = None
        if not args and not kwargs.get("prove", True) \
                and not any(kwargs.get(k) for k in (
                    "link_dylibs", "check_contracts", "loop_invariants")) \
                and str(source_path).endswith(".py"):
            try:
                with open(source_path, encoding="utf-8") as f:
                    source = f.read()
            except (OSError, ValueError):
                pass
        def with_kinds():
            if source is not None and WI.wraps_a_literal(source):
                raise FormalBuildError(
                    f"{source_path}: an integer literal past 64 bits in a "
                    "program that formal/python_objects.py cannot take: this "
                    "build keeps an integer in one word, where the literal "
                    "is another number")
            return build(source_path, output, *args, **kwargs)
        text = lowered(source) if source is not None else None
        if text is None:
            return with_kinds()
        tried = _goes_first(source)
        if tried:
            text = lowered(source, first=True)

        def with_objects():
            with tempfile.TemporaryDirectory(prefix="fire_objects_") as d:
                path = os.path.join(d, os.path.basename(source_path))
                with open(path, "w", encoding="utf-8") as f:
                    f.write(text)
                result = build(path, output, **kwargs)
                if output is None:
                    result["path"] = shutil.move(
                        result["path"], os.path.join(
                            os.path.dirname(os.path.abspath(source_path)),
                            os.path.basename(result["path"])))
                return result

        if tried:
            try:
                return with_objects()
            except refusals:
                pass
        if tried:
            return with_kinds()
        try:
            with M.other_build() as other:
                return build(source_path, output, **kwargs)
        except refusals:
            try:
                return with_objects()
            except refusals:
                pass
            if other["asked"]:
                return build(source_path, output, **kwargs)
            raise
    return run
