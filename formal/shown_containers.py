"""The text of a container in Python code, as `print` and `str` give it.

Here the inference in `formal/true_division.py` says what a container is and holds,
and its text is composed: a display from its elements where it stands, any other
list, tuple or dict by a function for its kind. A set is left alone, because its
order is not CPython's.
"""

import fire_compiler as F

from formal import model as M

_REPR = "_fire_found_repr"
_REPR_SOURCE = f'''\
def {_REPR}(s: str):
    quote = "'"
    if "'" in s and '"' not in s:
        quote = '"'
    text = quote
    for c in s:
        if c == "\\\\":
            text = text + "\\\\\\\\"
        elif c == "\\n":
            text = text + "\\\\n"
        elif c == "\\r":
            text = text + "\\\\r"
        elif c == "\\t":
            text = text + "\\\\t"
        elif ord(c) < 32 or ord(c) == 127:
            text = text + "\\\\x" + "0123456789abcdef"[ord(c) // 16] \\
                + "0123456789abcdef"[ord(c) % 16]
        elif c == quote:
            text = text + "\\\\" + c
        else:
            text = text + c
    return text + quote
'''

_WALKS = {
    "list": '''(xs):
    text = "["
    n = 0
    for x in xs:
        if n:
            text = text + ", "
        text = text + {x}
        n = 1
    return text + "]"
''',
    "tuple": '''(xs):
    text = "("
    n = 0
    for x in xs:
        if n:
            text = text + ", "
        text = text + {x}
        n = n + 1
    if n == 1:
        return text + ",)"
    return text + ")"
''',
    "dict": '''(xs):
    text = "{{"
    n = 0
    for k in xs:
        if n:
            text = text + ", "
        text = text + {k} + ": "
        x = xs[k]
        text = text + {x}
        n = 1
    return text + "}}"
'''}
_DISPLAYS = (F.ListExpr, F.TupleExpr, F.DictExpr)


def _text(value):
    return F.StringLiteral(value)


class Shown:
    """`writer` is the round of `formal/spelled_out.py` this is a part of."""

    def __init__(self, writer):
        self.w, self.walks, self.TD = writer, writer.walks, writer.TD
        self.unit, self.made = writer.walks.unit, {}
        self.quoted = not writer.wide and self.unit.character == self.TD._C

    # ── what can be said ──

    def _of_word(self, held, source):
        """The source of the text of `source`, a word of the kinds `held`."""
        TD = self.TD
        if held in (TD._I, TD._B):
            return f"str({source})"
        if held in (TD._S, TD._C) and self.quoted:
            return f"{_REPR}(str({source}))" if held == TD._C \
                else f"{_REPR}({source})"
        if held == TD._N:
            return '"None"'
        return None

    def function(self, held, depth=0):
        """The name of the function that says a container of `held`, or None."""
        if not held or depth > 4:
            return None
        if held in self.made:
            return self.made[held]
        shape = self.walks.shape(held)
        if shape in (None, "set"):
            return None
        if shape == "tuple":
            places = self._places(held, depth)
            if places is not None:
                return places
        parts = {"x": frozenset().union(*(
            self.unit.boxes[a[1]].elem for a in held)) if shape == "dict"
            else self.unit._elements(held)}
        if shape == "dict":
            parts["k"] = self.unit._elements(held)
        said = {}
        for name, kinds in parts.items():
            said[name] = self._of_word(kinds, name) if kinds else '""'
            if said[name] is None:
                inner = self.function(kinds, depth + 1)
                if inner is None:
                    return None
                said[name] = f"{inner}({name})"
        name = self.w.name("_fire_found_")
        self.w.added += self.w._at(self.at, f"def {name}"
                                   + _WALKS[shape].format(**said))
        self.made[held] = name
        return name

    def _places(self, held, depth):
        """The same for a tuple each place of which is known by itself."""
        items = [self.unit.boxes[a[1]].items for a in held]
        if None in items or len({len(i) for i in items}) != 1:
            return None
        said = []
        for i, kinds in enumerate(zip(*items)):
            kinds = frozenset().union(*kinds)
            text = self._of_word(kinds, f"xs[{i}]")
            if text is None:
                inner = self.function(kinds, depth + 1)
                if inner is None:
                    return None
                text = f"{inner}(xs[{i}])"
            said.append(text)
        name = self.w.name("_fire_found_")
        text = " + \", \" + ".join(said) or '""'
        end = ",)" if len(said) == 1 else ")"
        self.w.added += self.w._at(
            self.at, f'def {name}(xs):\n    return "(" + {text} + "{end}"\n')
        self.made[held] = name
        return name

    def say(self, node, depth=0):
        """An expression that is `repr(node)`, or None."""
        if isinstance(node, _DISPLAYS) and depth < 5:
            return self._display(node, depth)
        held = self.unit.of(node)
        source = self._of_word(held, "x")
        if source is None:
            name = self.function(held)
            source = name and f"{name}(x)"
        if source is None:
            return None
        made = self.w._at(self.at, source)[0].value
        for call in list(M.iter_nodes([made])):
            if isinstance(call, F.CallExpr) \
                    and getattr(call.args[0], "name", None) == "x":
                call.args = [node]
        return made

    def _display(self, node, depth):
        pairs = isinstance(node, F.DictExpr)
        items = [x for pair in node.pairs for x in pair] if pairs \
            else node.elements
        if any(isinstance(x, F.UnaryOp) and x.op in ("*", "**") or x is None
               for x in items):
            return None
        said = [self.say(x, depth + 1) for x in items]
        if None in said:
            return None
        ends = "{}" if pairs else "[]" if isinstance(node, F.ListExpr) \
            else "()"
        parts = [_text(ends[0])]
        for i, x in enumerate(said):
            if i:
                parts.append(_text(": " if pairs and i % 2 else ", "))
            parts.append(x)
        parts.append(_text(",)" if ends == "()" and len(said) == 1
                           else ends[1]))
        out = parts[0]
        for part in parts[1:]:
            out = F.BinaryOp("+", out, part, line=node.line, col=node.col)
        return out

    # ── where ──

    def write(self) -> None:
        for n in self.w.nodes:
            if isinstance(n, F.RaiseStmt):
                # `raise E(x)` writes `E: <what print(x) writes>` as its last
                # line (`last_words`), so the value's text is composed here,
                # with the same inference `print` uses (`last_words` has no
                # container loop of its own).
                call = n.value
                if isinstance(call, F.CallExpr) and not call.kwargs \
                        and not any(isinstance(a, F.UnaryOp)
                                    and a.op in ("*", "**")
                                    for a in call.args):
                    self._args(n, call.args, "raise")
                continue
            name = getattr(n.func, "name", None) \
                if isinstance(n, F.CallExpr) else None
            if name not in ("print", "str", "repr") or name in self.w.own:
                continue
            if name != "print" and (len(n.args) != 1 or n.kwargs):
                continue
            self._args(n, n.args, name)

    def _args(self, anchor, args, name) -> None:
        """Replace each container argument of `args` by its text; `anchor` is
        the statement or call the text is placed at."""
        for i, x in enumerate(args):
            held = self.unit.of(x)
            if self.walks.shape(held) in (None, "set"):
                continue
            self.at = anchor
            said = self.say(x)
            if said is None:
                continue
            self.w.changed = True
            if any(isinstance(c, F.CallExpr) and getattr(
                    c.func, "name", None) == _REPR for c in M.iter_nodes(
                        [said, *self.w.added])) and not any(
                    getattr(s, "name", None) == _REPR
                    for s in (*self.w.added, *self.w.stmts)):
                self.w.added += self.w._at(anchor, _REPR_SOURCE)
            if name in ("print", "raise"):
                args[i] = said
            else:
                anchor.__class__, anchor.__dict__ = (
                    said.__class__, said.__dict__)


def write(writer) -> None:
    Shown(writer).write()
