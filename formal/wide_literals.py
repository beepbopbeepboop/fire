"""Integer literals outside 64 bits, in a `.py` unit.

The parser keeps a literal's digits in `IntLiteral.raw` and its value wrapped to
one 64-bit word, so a wide literal used as itself would compute the wrapped
word and exit 0: `x = 99999999999999999999; print(x)` printed 7766279631452241919.
This pass judges each wide literal by the use it is put to (the value a literal
writes is the one `-` in front of it folds into, so `-9223372036854775808` is in
range and is an ordinary literal):

  * as one operand of a bitwise `&` whose other operand is a word: `n & L` is
    `n & W`, where W is L's low 64 bits, for every `n >= 0`. A non-negative
    word has no bits above 63, so the bits of L above 63 never meet it. For
    `n < 0` the answer has bits above 63 and no word holds it, so
    `_fire_num_wide_and(n, W)` stops by name there rather than answer;
  * `x: T = L` where T is an unsigned type that holds L (`UInt64` and L below
    2**64): the declaration is the reader, and it stores L's word;
  * anywhere else it is refused at build time, naming the digits. A value that
    is stored, compared, printed, divided or shifted cannot be answered from its
    wrapped word, and this pass does not guess which of those readers is safe.

The helper is appended once, after `true_division.lower` (see `finish`): that
pass treats a unit that already has a helper definition as already lowered.
"""

import dataclasses

import fire_compiler as F

from formal import model as M
from formal import number_words as NW

INT_MIN = -(1 << 63)
INT_MAX = (1 << 63) - 1
_MASK = (1 << 64) - 1


def _digits(node) -> int:
    """The value the digits of an `IntLiteral` write, before any wrap."""
    text = (node.raw or str(node.value)).replace("_", "")
    return int(text, 0) if text[:2].lower() in ("0x", "0o", "0b") else int(text)


def _text(node) -> str:
    return (node.raw or str(node.value)).replace("_", "")


def _true_value(node):
    """The value the source writes for `node`, or None when it is not a literal.
    A `-` in front of an `IntLiteral` is part of the literal."""
    if isinstance(node, F.IntLiteral):
        return _digits(node)
    if isinstance(node, F.UnaryOp) and node.op == "-" \
            and isinstance(node.operand, F.IntLiteral):
        return -_digits(node.operand)
    return None


def _wide(node) -> bool:
    value = _true_value(node)
    return value is not None and not INT_MIN <= value <= INT_MAX


def _declared_unsigned_holds(stmt) -> bool:
    """Whether `stmt` is `x: T = L` with L wide and T an unsigned type that
    holds L: the declaration is the reader, and it stores L's word."""
    if stmt.type_ann is None or not _wide(stmt.value):
        return False
    width, signed = M.SCALAR_TYPE_WIDTHS.get(
        M.annotation_base_name(stmt.type_ann), (None, None))
    return signed is False and 0 <= _true_value(stmt.value) < (1 << width)


def _word(value: int) -> int:
    """`value` reduced to the signed 64-bit word that holds its low 64 bits."""
    return ((value + (1 << 63)) & _MASK) - (1 << 63)


def _refuse(node) -> None:
    from formal.arm64_codegen import CodegenError      # lazy — cycle
    literal = node.operand if isinstance(node, F.UnaryOp) else node
    text = ("-" if literal is not node else "") + _text(literal)
    raise CodegenError(
        f"the integer literal {text} is outside the 64 bits an int holds on "
        f"this path, and only a bitwise `&` may take one (`n & {text}`, right "
        f"for a non-negative `n`); anywhere else it would be read as the word "
        f"{_word(_true_value(node))}")


def lower(stmts, source_path=None) -> None:
    """Rewrite `stmts` in place: the `&` uses become calls to the helper, and
    every other use of a wide literal is refused. A `.mojo` unit is left alone,
    because its literals are typed by the Mojo they are written in."""
    if str(source_path or "").endswith(".py"):
        _walk(stmts)


def finish(stmts) -> None:
    """Append the helper the rewrite calls, once. Called after the lowering
    that reads the unit's helper definitions."""
    if any(isinstance(n, F.IdentExpr) and n.name == NW.WIDE_AND
           for n in M.iter_nodes(stmts)) and not any(
               isinstance(s, F.FunctionDef) and s.name == NW.WIDE_AND
               for s in stmts):
        stmts += NW.definitions({NW.WIDE_AND})


def _walk(obj):
    """`obj` with every wide literal judged. Lists, tuples, dicts (a parameter
    default is one) and dataclass fields are descended; a literal is not."""
    if isinstance(obj, list):
        obj[:] = [_walk(x) for x in obj]
        return obj
    if isinstance(obj, tuple):
        return tuple(_walk(x) for x in obj)
    if isinstance(obj, dict):
        for key in list(obj):
            obj[key] = _walk(obj[key])
        return obj
    if isinstance(obj, type) or not dataclasses.is_dataclass(obj):
        return obj
    if isinstance(obj, F.AssignStmt) and _declared_unsigned_holds(obj):
        # `a: UInt64 = 18446744073709551615`: the declared type is the reader,
        # and it holds the value as the word it is, so the word is the answer.
        obj.value = F.IntLiteral(value=_word(_true_value(obj.value)), raw="",
                                 line=obj.line, col=obj.col)
    if isinstance(obj, F.BinaryOp) and obj.op == "&" \
            and _wide(obj.left) != _wide(obj.right):
        wide, other = ((obj.left, obj.right) if _wide(obj.left)
                       else (obj.right, obj.left))
        at = {"line": obj.line, "col": obj.col}
        return F.CallExpr(
            func=F.IdentExpr(name=NW.WIDE_AND, **at),
            args=[_walk(other),
                  F.IntLiteral(value=_word(_true_value(wide)), raw="", **at)],
            kwargs=[], **at)
    if _true_value(obj) is not None:
        # A literal, or a `-` folded into one: its digits are judged here and
        # not again in the child IntLiteral, which must not be read as itself.
        if _wide(obj):
            _refuse(obj)
        return obj
    for field in dataclasses.fields(obj):
        setattr(obj, field.name, _walk(getattr(obj, field.name)))
    return obj
