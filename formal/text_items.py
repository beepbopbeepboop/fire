"""One character of a string in Python code.

A string is the address of its bytes, so the emitters read `s[i]` at `s + i` and
hold the byte. The inference in `formal/true_division.py` knows which subscripts
are of a string and which names hold one of its characters, and three things are
said here that the emitters cannot see:

* The index is one that is there: it counts from the end where it is negative,
  and the program stops, as at a list's, where there is no such character. An
  index a loop took from `range(len(s))` is one already.
* A character is compared with the byte of a literal: `s[i] == "e"`,
  `"0" <= c <= "9"`, `c in "+-"`.
* `ord`, `int` and the questions `isdigit`, `isalpha`, `isalnum`, `isspace`,
  `isupper` and `islower` are asked of the byte.
"""

import fire_compiler as F

from formal import model as M

_AT, _CODE, _DIGIT = "_fire_text_at", "_fire_text_code", "_fire_text_digit"

_SOURCE = {
    _AT: f'''\
def {_AT}(s: String, i: Int) -> Int:
    n: Int = len(s)
    if i < 0:
        i = i + n
    if i < 0 or i >= n:
        characters_of_the_string = [0]
        return characters_of_the_string[n + 1]
    return i
''',
    _CODE: f'''\
def {_CODE}(c: Int) -> Int:
    return c
''',
    _DIGIT: f'''\
def {_DIGIT}(c: Int) -> Int:
    if c < 48 or c > 57:
        decimal_digits = [0]
        return decimal_digits[c]
    return c - 48
'''}

_DIGITS, _UPPER, _LOWER = (48, 57), (65, 90), (97, 122)
_CLASSES = {"isdigit": (_DIGITS,), "isalpha": (_UPPER, _LOWER),
            "isalnum": (_DIGITS, _UPPER, _LOWER), "isupper": (_UPPER,),
            "islower": (_LOWER,), "isspace": ((9, 13), (28, 32))}
_ORDERS = frozenset({"==", "!=", "<", "<=", ">", ">="})


def _again(node) -> bool:
    """Whether `node` can be evaluated twice."""
    return isinstance(node, (F.IdentExpr, F.IntLiteral, F.StringLiteral)) \
        or isinstance(node, F.MemberExpr) and _again(node.obj) \
        or isinstance(node, F.SubscriptExpr) and node.attrs is None \
        and _again(node.obj) and _again(node.index)


def _counted(fn_nodes) -> dict:
    """{name of a loop's index: the string it runs over the length of}, for a
    loop over `range(len(s))` where nothing else binds either name."""
    bound, loops = {}, {}
    for n in fn_nodes:
        for name in _bound_by(n):
            bound[name] = bound.get(name, 0) + 1
        it = getattr(n, "iterable", None)
        if isinstance(n, F.ForStmt) and isinstance(n.target, str) \
                and isinstance(it, F.CallExpr) \
                and getattr(it.func, "name", None) == "range" \
                and it.args and isinstance(it.args[-1], F.CallExpr) \
                and getattr(it.args[-1].func, "name", None) == "len" \
                and len(it.args[-1].args) == 1 \
                and isinstance(it.args[-1].args[0], F.IdentExpr) \
                and (len(it.args) == 1 or len(it.args) == 2
                     and isinstance(it.args[0], F.IntLiteral)):
            loops[n.target] = it.args[-1].args[0].name
    return {i: s for i, s in loops.items()
            if bound.get(i) == 1 and bound.get(s, 0) <= 1}


def _bound_by(node) -> list:
    target = getattr(node, "target", None)
    names = [target] if isinstance(target, str) else [
        n.name for n in M.iter_nodes([target]) if isinstance(n, F.IdentExpr)
    ] if target is not None else []
    return names + ([node.name] if isinstance(node, F.VarDecl) else [])


def _byte(node):
    """The code of a literal of one ASCII character, or None."""
    if not isinstance(node, F.StringLiteral) or node.is_bytes \
            or M.is_interpolated_literal(node):
        return None
    text = F.decoded_literal(node)
    return ord(text) if len(text) == 1 and text.isascii() else None


def _become(node, other) -> None:
    """Make `node`, where it stands, the expression `other`."""
    node.__class__ = other.__class__
    node.__dict__ = dict(other.__dict__)


class _Characters:
    """The operations on characters in one unit, as operations on bytes."""

    def __init__(self, TD, unit):
        self.unit, self.one, self.used = unit, TD._C, set()

    def holds(self, node) -> bool:
        return not isinstance(node, F.StringLiteral) \
            and self.unit.of(node) == self.one

    def call(self, name, *args):
        self.used.add(name)
        return F.CallExpr(F.IdentExpr(name), list(args), [])

    def _compared(self, operands) -> None:
        """Literals beside a character, where all of them are characters."""
        codes = [_byte(o) for o in operands]
        if any(self.holds(o) for o in operands) and all(
                c is not None or self.holds(o)
                for o, c in zip(operands, codes)):
            for o, code in zip(operands, codes):
                if code is not None:
                    _become(o, F.IntLiteral(code))

    def _within(self, node) -> None:
        """`c in "+-"`."""
        text = node.right
        if not self.holds(node.left) or not _again(node.left) \
                or not isinstance(text, F.StringLiteral) or text.is_bytes \
                or M.is_interpolated_literal(text):
            return
        text = F.decoded_literal(text)
        if text and text.isascii():
            node.right = F.TupleExpr([F.IntLiteral(ord(c))
                                      for c in dict.fromkeys(text)])

    def _asked(self, node) -> None:
        func = node.func
        if node.kwargs:
            return
        if isinstance(func, F.IdentExpr) and func.name in ("ord", "int") \
                and len(node.args) == 1 and self.holds(node.args[0]):
            node.func = self.call(_CODE if func.name == "ord"
                                  else _DIGIT).func
        elif isinstance(func, F.MemberExpr) and func.member in _CLASSES \
                and not node.args and self.holds(func.obj) \
                and _again(func.obj):
            tests = [F.BinaryOp("and",
                                F.BinaryOp(">=", func.obj, F.IntLiteral(low)),
                                F.BinaryOp("<=", func.obj, F.IntLiteral(high)))
                     for low, high in _CLASSES[func.member]]
            out = tests[0]
            for test in tests[1:]:
                out = F.BinaryOp("or", out, test)
            _become(node, out)

    def rewrite(self, nodes) -> None:
        for n in nodes:
            if isinstance(n, F.BinaryOp) and n.op in _ORDERS:
                self._compared([n.left, n.right])
            elif isinstance(n, F.CompareChain) and set(n.ops) <= _ORDERS:
                self._compared(n.operands)
            elif isinstance(n, F.BinaryOp) and n.op in ("in", "not in"):
                self._within(n)
            elif isinstance(n, F.CallExpr):
                self._asked(n)


def note(stmts, whole) -> None:
    """Say of the strings in `stmts` what the emitters cannot see."""
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python or M.non_ascii_strings_in(stmts) or any(
            getattr(s, "name", None) in _SOURCE for s in stmts):
        return
    everything = list(TD._everything(stmts))
    nodes = [n for n in everything if isinstance(n, F.SubscriptExpr)
             and n.attrs is None and not isinstance(n.index, F.SliceExpr)]
    if not nodes:
        return
    unit = whole.unit()
    # A `bytes` receiver is here too: its subscript reads one byte with the
    # same bounds and negative-index answer a string's does, and the receiver
    # is a `char *` the emitters must be told. What the characters may be
    # ASKED is a different question, and `_Characters.holds` answers it per
    # operand from the `{character}` atom, which a byte of a `bytes` does
    # not carry.
    nodes = [n for n in nodes
             if unit.of(n.obj) in (TD._S, TD._BY)]
    for n in nodes:
        if not isinstance(n.obj, F.StringLiteral):
            M.note_text(n.obj)
    texts = _Characters(TD, unit)
    texts.rewrite(everything)
    counted = set()
    for body in [unit._own(stmts), *(M.iter_nodes(fn.body) for fn in everything
                                     if isinstance(fn, F.FunctionDef))]:
        body = list(body)
        for index, text in _counted(body).items():
            counted |= {id(n) for n in body if isinstance(n, F.SubscriptExpr)
                        and getattr(n.index, "name", None) == index
                        and getattr(n.obj, "name", None) == text}
    for n in nodes:
        if id(n) in counted or not _again(n.obj) or unit.of(n.index) != TD._I \
                or isinstance(n.obj, F.StringLiteral) \
                and isinstance(n.index, F.IntLiteral) \
                and n.index.value < len(F.decoded_literal(n.obj)):
            continue
        n.index = texts.call(_AT, n.obj, n.index)
    for name in sorted(texts.used):
        stmts += F.Parser(F.py_tokenize(_SOURCE[name])).parse_module()
