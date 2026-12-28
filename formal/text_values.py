"""Strings a Python program composes: `str(n)`, an f-string's value, and one
character of a string where it is more than a byte.

The emitters add two strings and hold one character as its byte
(`formal/text_items.py`). `str` of an integer is added up from its digits here,
an f-string from its pieces, and a character that goes where a string is wanted
(into a container, beside a `+`, to another unit's function) becomes one.
"""

import copy
import re

import fire_compiler as F

from formal import model as M
from formal.shown_containers import _REPR, _REPR_SOURCE

_INT, _DIGIT, _CHAR = "_fire_say_int", "_fire_say_digit", "_fire_say_char"
_TIMES, _ORDER = "_fire_say_times", "_fire_say_order"
_CHR = "_fire_say_chr"

_SOURCES = {
    _REPR: _REPR_SOURCE,
    _INT: f'''\
def {_INT}(n: Int) -> String:
    if n < 0:
        r: Int = n % 10
        if r > 0:
            r = 10 - r
        q: Int = (n + r) // 10
        if q == 0:
            return "-" + {_DIGIT}(r)
        return "-" + {_INT}(0 - q) + {_DIGIT}(r)
    if n < 10:
        return {_DIGIT}(n)
    return {_INT}(n // 10) + {_DIGIT}(n % 10)

def {_DIGIT}(d: Int) -> String:
''' + "".join(f'    if d == {d}:\n        return "{d}"\n' for d in range(9))
    + '    return "9"\n',
    _CHR: f'''\
def {_CHR}(c: Int) -> String:
    if c < 1 or c > 127:
        characters_of_one_byte = [0]
        return _fire_say_letter(characters_of_one_byte[1 + c * c])
    return _fire_say_letter(c)

def _fire_say_letter(c: Int) -> String:
    var cell: UnsafePointer[Int64] = malloc(8)
    if cell == 0:
        external_call["abort", Int]()
    cell[0] = c
    return _fire_say_bytes(cell)

def _fire_say_bytes(w: String) -> String:
    return w
''',
    _TIMES: f'''\
def {_TIMES}(s: String, n: Int) -> String:
    text: String = ""
    i: Int = 0
    while i < n:
        text = text + s
        i = i + 1
    return text
''',
    _ORDER: f'''\
def {_ORDER}(a: String, b: String) -> Int:
    n: Int = len(a)
    m: Int = len(b)
    i: Int = 0
    while i < n and i < m:
        x: Int = ord(a[i])
        y: Int = ord(b[i])
        if x != y:
            return x - y
        i = i + 1
    return n - m
''',
    _CHAR: f'''\
def _fire_say_word(w: String) -> String:
    return w

def {_CHAR}(c: Int) -> String:
    var cell: UnsafePointer[Int64] = malloc(8)
    if cell == 0:
        external_call["abort", Int]()
    cell[0] = c
    return _fire_say_word(cell)
''',
}

#: The methods and functions `formal/text_items.py` asks of the byte itself.
_OF_A_BYTE = frozenset({"ord", "int", "print", "format", M.FORMAT_FIELD_CALL,
                        "isinstance", "type"})


def order_sets(stmts) -> None:
    """`{3, 1}` is walked and written `{1, 3}`: a set of integers has the order
    CPython's table gives it, whatever order it is written in."""
    for n in M.iter_nodes(stmts):
        if not isinstance(n, F.SetExpr):
            continue
        held = {}
        for e in n.elements:
            number = e.operand if isinstance(e, F.UnaryOp) and e.op == "-" else e
            if not isinstance(number, F.IntLiteral):
                break
            held.setdefault(number.value if number is e else -number.value, e)
        else:
            # The display itself, for a table made in another way may differ.
            n.elements = [held[v] for v in eval(
                "{" + ", ".join(map(str, held)) + "}")] if held else []


def _compose_formatted_field(call):
    """Turn one `__format_field__(value, spec, conv)` piece into the string
    expression it denotes, or None when this path has no value-position lowering
    for it (the refusal then stands)."""
    if not (isinstance(call, F.CallExpr) and isinstance(call.func, F.IdentExpr)
            and call.func.name == M.FORMAT_FIELD_CALL and len(call.args) == 3):
        return None
    value, spec_node, conv_node = call.args
    spec = spec_node.value if isinstance(spec_node, F.StringLiteral) else ""
    conv = conv_node.value if isinstance(conv_node, F.StringLiteral) else ""
    at = {"line": getattr(call, "line", 0), "col": getattr(call, "col", 0)}
    if conv not in ("", "s", "r", "a"):
        return None
    if conv == "r":
        converted = F.CallExpr(F.IdentExpr("repr", **at), [copy.copy(value)],
                               [], **at)
    elif conv == "a":
        converted = F.CallExpr(F.IdentExpr("ascii", **at), [copy.copy(value)],
                               [], **at)
    else:
        converted = F.CallExpr(F.IdentExpr("str", **at), [copy.copy(value)],
                               [], **at)
    if not spec:
        return converted
    m = M._FORMAT_SPEC.fullmatch(spec)
    if m is None:
        return None
    g = m.groupdict()
    if g.get("group"):
        return None
    if g.get("align") in ("^", "="):
        return None
    if g.get("fill") not in (None, " ", "0"):
        return None
    if g.get("alt"):
        return None
    if g.get("sign") not in (None, "", "-"):
        return None
    if g.get("prec") is not None:
        return None
    if g.get("type") not in (None, "", "s", "d"):
        return None
    width_str = g.get("width") or ""
    width = int(width_str) if width_str else 0
    align = g.get("align")
    zero = bool(g.get("zero"))
    fill = g.get("fill")
    if fill is None:
        fill = "0" if zero else " "
    if align is None:
        align = ">" if zero else "<"
    if width <= 0:
        return converted
    length_call = F.CallExpr(F.IdentExpr("len", **at), [copy.copy(converted)],
                             [], **at)
    count = F.BinaryOp("-", F.IntLiteral(width, **at), length_call, **at)
    padding = F.BinaryOp("*", F.StringLiteral(fill, **at), count, **at)
    if align == "<":
        return F.BinaryOp("+", converted, padding, **at)
    return F.BinaryOp("+", padding, converted, **at)


def compose(stmts) -> None:
    """Write each f-string that is a value as `"a" + str(x) + "b"`. A field
    with a conversion or a format spec is composed where this path can express
    it; otherwise the f-string is left for the refusal."""
    nodes = list(M.iter_nodes(stmts))
    if any(getattr(n, "name", None) in ("str", "repr", "__format__")
           for n in nodes if isinstance(n, (F.FunctionDef, F.StructDef))):
        return
    for n in nodes:
        if not M.is_interpolated_literal(n) or n.is_bytes:
            continue
        pieces = M.interpolated_print_pieces(n)
        if not pieces:
            continue
        at = {"line": n.line, "col": n.col}
        parts, skip = [], False
        for p in pieces:
            if isinstance(p, F.StringLiteral):
                parts.append(p)
                continue
            if isinstance(p, F.CallExpr) and getattr(
                    p.func, "name", None) == M.FORMAT_FIELD_CALL:
                composed = _compose_formatted_field(p)
                if composed is None:
                    skip = True
                    break
                parts.append(composed)
                continue
            parts.append(F.CallExpr(
                F.IdentExpr("str", **at), [p], [], **at))
        if skip:
            continue
        if not isinstance(parts[0], F.StringLiteral) and len(parts) > 1:
            parts.insert(0, F.StringLiteral("", **at))
        made = parts[0]
        for part in parts[1:]:
            made = F.BinaryOp("+", made, part, **at)
        _become(n, made)


def _become(node, other) -> None:
    node.__class__ = other.__class__
    node.__dict__ = dict(other.__dict__)


class Texts:
    """One round over a unit: what is a character, and where."""

    def __init__(self, unit, nodes, TD):
        self.unit, self.nodes, self.TD = unit, nodes, TD
        self.used, self.done = set(), set()

    def of(self, node):
        return self.unit.types.get(id(node), self.TD._T) \
            if node is not None else self.TD._T

    def _wrap(self, node, name) -> None:
        """Make `node`, where it stands, a call of `name` with what it was."""
        if id(node) in self.done:
            return
        inner = copy.copy(node)
        _become(node, F.CallExpr(
            F.IdentExpr(name, line=node.line, col=node.col), [inner], [],
            line=node.line, col=node.col))
        self.done.add(id(node))
        self.used.add(name)

    def text(self, *nodes) -> None:
        """Each of these that is a character becomes a string."""
        for node in nodes:
            if node is not None and not isinstance(node, F.StringLiteral) \
                    and self.of(node) == self.TD._C:
                self._wrap(node, _CHAR)

    def _says(self, node, quote=False) -> None:
        """`str(x)`, or `repr(x)` when `quote`."""
        from formal.text_items import _again
        x, TD = node.args[0], self.TD
        held = self.of(x)
        at = {"line": node.line, "col": node.col}
        if held == TD._I:
            node.func = F.IdentExpr(_INT, **at)
            self.used.add(_INT)
        elif held == TD._C:
            if quote:
                node.func = F.IdentExpr(_REPR, **at)
                node.args[0] = F.CallExpr(
                    F.IdentExpr(_CHAR, **at), [x], [], **at)
                self.used.add(_REPR)
            else:
                node.func = F.IdentExpr(_CHAR, **at)
            self.used.add(_CHAR)
        elif held == TD._B:
            _become(node, F.TernaryExpr(
                condition=x, then_val=F.StringLiteral("True"),
                else_val=F.StringLiteral("False"), **at))
        elif held == TD._N and _again(x):
            _become(node, F.StringLiteral("None", **at))
        elif held == TD._S and quote:
            node.func = F.IdentExpr(_REPR, **at)
            self.used.add(_REPR)
        elif held == TD._S | TD._N and _again(x):
            shown = copy.copy(x)
            if quote:
                shown = F.CallExpr(
                    F.IdentExpr(_REPR, **at), [shown], [], **at)
                self.used.add(_REPR)
            _become(node, F.TernaryExpr(
                condition=F.BinaryOp("is", x, F.IdentExpr("None", **at), **at),
                then_val=F.StringLiteral("None"), else_val=shown, **at))
        else:
            return
        self.done.add(id(node))

    def _was_text(self, n) -> bool:
        """Take back a `_CHAR` whose operand is a string by now: what an
        earlier round put into a container is one when it is read."""
        if getattr(n.func, "name", None) != _CHAR \
                or self.of(n.args[0]) != self.TD._S:
            return False
        _become(n, n.args[0])
        self.done.add(id(n))
        return True

    def _call(self, n) -> None:
        name, TD = getattr(n.func, "name", None), self.TD
        if name == "str" and len(n.args) == 1 and not n.kwargs \
                and "str" not in self.own:
            if id(n) in self.shown:
                _become(n, n.args[0])
                self.done.add(id(n))
            else:
                self._says(n)
            return
        if name == "repr" and len(n.args) == 1 and not n.kwargs \
                and "repr" not in self.own:
            self._says(n, quote=True)
            return
        if isinstance(n.func, F.MemberExpr):
            if n.func.member not in M.CHARACTER_QUESTIONS:
                self.text(n.func.obj)
            self.text(*n.args, *[v for _k, v in n.kwargs])
            return
        if name == "chr" and len(n.args) == 1 and "chr" not in self.own \
                and not isinstance(n.args[0], F.IntLiteral) \
                and self.of(n.args[0]) == TD._I and not self.wide:
            n.func = F.IdentExpr(_CHR, line=n.line, col=n.col)
            self.used.add(_CHR)
            self.done.add(id(n))
            return
        if name in _OF_A_BYTE or str(name).startswith("_fire_"):
            return
        fns = [a[1] for a in self.of(n.func)
               if isinstance(a, tuple) and a[0] == "fn"]
        if not fns or len(fns) != len(self.of(n.func)) or n.kwargs:
            self.text(*n.args, *[v for _k, v in n.kwargs])
            return
        for fid in fns:
            params = [p for p, _a in self.unit._params(self.unit.defs[fid])]
            for param, arg in zip(params, n.args):
                if TD.STR in self.unit.vars.get((fid, param), TD._EMPTY):
                    self.text(arg)

    def _made(self, node, name, *args):
        self.used.add(name)
        self.done.add(id(node))
        return F.CallExpr(F.IdentExpr(name, line=node.line, col=node.col),
                          list(args), [], line=node.line, col=node.col)

    def _operation(self, n) -> None:
        """`s * 3`, and `s < t` by their bytes, which is the order of the
        characters in UTF-8 too."""
        TD, kinds = self.TD, (self.of(n.left), self.of(n.right))
        if n.op == "%" and isinstance(n.left, F.StringLiteral):
            self._filled_in(n)
            return
        if n.op == "*" and kinds in ((TD._S, TD._I), (TD._I, TD._S)):
            text, many = (n.left, n.right) if kinds[0] == TD._S \
                else (n.right, n.left)
            _become(n, self._made(n, _TIMES, text, many))
        elif n.op in ("<", "<=", ">", ">=") and kinds == (TD._S, TD._S) \
                and self.unit.character == TD._C:
            n.left, n.right = self._made(n, _ORDER, n.left, n.right), \
                F.IntLiteral(0, line=n.line, col=n.col)

    def _filled_in(self, n) -> None:
        """`"%d of %s" % (n, s)`, for the plain `%s`, `%d` and `%i`."""
        if n.left.is_bytes or M.is_interpolated_literal(n.left):
            return
        given = n.right.elements if isinstance(n.right, F.TupleExpr) \
            else [n.right]
        parts = re.split(r"%(.)", F.decoded_literal(n.left), flags=re.S)
        numbers, any_kind = (self.TD._I,), (self.TD._I, self.TD._S, self.TD._C,
                                            self.TD._B)
        fields = [c for c in parts[1::2] if c != "%"]
        if len(fields) != len(given) or not all(
                c in "sdi" and self.of(x) in (any_kind if c == "s"
                                              else numbers)
                for c, x in zip(fields, given)):
            return
        at, given = {"line": n.line, "col": n.col}, iter(given)
        made = F.StringLiteral(parts[0], **at)
        for kind, text in zip(parts[1::2], parts[2::2]):
            made = F.BinaryOp("+", made, F.StringLiteral("%", **at)
                              if kind == "%" else F.CallExpr(
                                  F.IdentExpr("str", **at), [next(given)], [],
                                  **at), **at)
            if text:
                made = F.BinaryOp("+", made, F.StringLiteral(text, **at), **at)
        _become(n, made)
        self.done.add(id(n))

    def _chain(self, n) -> None:
        """`"a" <= s <= "z"` as `"a" <= s and s <= "z"`."""
        from formal.text_items import _again
        if set(n.ops) <= {"<", "<=", ">", ">=", "==", "!="} and all(
                self.of(o) == self.TD._S for o in n.operands) \
                and all(map(_again, n.operands[1:-1])):
            at = {"line": n.line, "col": n.col}
            tests = [F.BinaryOp(op, copy.copy(a), copy.copy(b), **at)
                     for op, a, b in zip(n.ops, n.operands, n.operands[1:])]
            made = tests[0]
            for test in tests[1:]:
                made = F.BinaryOp("and", made, test, **at)
            _become(n, made)
            self.done.add(id(n))

    def _added(self, n) -> None:
        """`s += t` as `s = s + t`."""
        if (n.op.rstrip("=") or n.op) == "+" and isinstance(
                n.target, F.IdentExpr) and self.of(n.target) == self.TD._S:
            _become(n, F.AssignStmt(
                target=n.target, line=n.line, col=n.col, value=F.BinaryOp(
                    "+", F.IdentExpr(n.target.name, line=n.line, col=n.col),
                    n.value, line=n.line, col=n.col)))
            self.done.add(id(n))

    def round(self) -> bool:
        TD = self.TD
        self.own = {n.name for n in self.nodes if isinstance(
            n, (F.FunctionDef, F.StructDef))}
        #: `print(str(x))` writes what `print(x)` does.
        self.shown = {id(a) for n in self.nodes if isinstance(n, F.CallExpr)
                      and getattr(n.func, "name", None) == "print"
                      for a in n.args}
        owner = {}
        for fid, fn in self.unit.defs.items():
            if isinstance(fn, F.FunctionDef):
                own = isinstance(fn, F.FunctionDef) and list(
                    M.iter_nodes(fn.body))
                for r in own:
                    if isinstance(r, (F.ReturnStmt, F.AssignStmt)) and (
                            id(r) not in owner or len(own) < owner[id(r)][1]):
                        owner[id(r)] = fid, len(own)      # the innermost
        ours = {id(n) for fn in self.unit.defs.values() if str(getattr(
            fn, "name", "")).startswith("_fire_say_")
            for n in TD._everything(fn.body)}
        for n in self.nodes:
            if id(n) in ours:
                continue
            if isinstance(n, F.CallExpr):
                if not self._was_text(n):
                    self._call(n)
            elif isinstance(n, F.BinaryOp) and n.op in ("+", "*", "%"):
                self.text(n.left, n.right)
                self._operation(n)
            elif isinstance(n, F.BinaryOp) and n.op in (
                    "==", "!=", "<", "<=", ">", ">=", "in", "not in"):
                self._beside([n.left, n.right], n.op)
                self._operation(n)
            elif isinstance(n, F.CompareChain):
                self._beside(n.operands, None)
                self._chain(n)
            elif isinstance(n, F.AugAssignStmt):
                self.text(n.value)
                self._added(n)
            elif isinstance(n, (F.ListExpr, F.TupleExpr, F.SetExpr)):
                self.text(*n.elements)
            elif isinstance(n, F.DictExpr):
                self.text(*[x for pair in n.pairs for x in pair])
            elif isinstance(n, F.Comprehension):
                self.text(n.element, n.value)
            elif isinstance(n, F.SubscriptExpr):
                self.text(n.index)
            elif isinstance(n, F.TernaryExpr) and TD.STR in self.of(n):
                self.text(n.then_val, n.else_val)
            elif isinstance(n, F.AssignStmt):
                name = getattr(n.target, "name", None)
                fid = owner.get(id(n), ("module", 0))[0]
                if not isinstance(n.target, F.IdentExpr) \
                        or TD.STR in self.unit.vars.get(
                            (fid, name), self.unit.vars.get(
                                ("module", name), TD._EMPTY)):
                    self.text(n.value)
            elif isinstance(n, F.ReturnStmt) and n.value is not None:
                fid = owner.get(id(n), (None, 0))[0]
                if fid in self.unit.opened or TD.STR in self.unit.vars.get(
                        (fid, "return"), TD._EMPTY):
                    self.text(n.value)
        return bool(self.done)

    def _beside(self, operands, op) -> None:
        """A character compared with what is no character: with another string,
        or looked for in one."""
        from formal.text_items import _byte
        if op in ("in", "not in"):
            if not isinstance(operands[1], F.StringLiteral):
                self.text(operands[0])
            return
        if not all(_byte(o) is not None or self.of(o) == self.TD._C
                   for o in operands):
            self.text(*operands)


def write(stmts, whole) -> bool:
    """Rewrite `stmts` in place until no character is out of its place."""
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python:
        return False
    changed, used = False, set()
    for _ in range(20):
        nodes = list(TD._everything(stmts))
        if not any(isinstance(n, F.StringLiteral) or isinstance(n, F.CallExpr)
                   and getattr(n.func, "name", None) in ("str", "chr", "repr")
                   for n in nodes):
            break
        texts = Texts(whole.unit(), nodes, TD)
        texts.wide = bool(M.non_ascii_strings_in(stmts))
        if not texts.round():
            break
        changed = True
        have = {getattr(s, "name", None) for s in stmts}
        for name in sorted(texts.used - have):
            stmts += F.Parser(F.py_tokenize(_SOURCES[name])).parse_module()
        whole.again()
    return changed
