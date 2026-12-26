"""`match` statements for `formal/python_objects.py`, as the `if` they are.

The parser of this tree reads a pattern as an expression, and what binds a name
and what compares with one is lost in that. CPython's own tree keeps it, so the
statement is rewritten there and the program is written out again: the subject
in a variable, and for each case one condition that looks at it with `:=`. The
names of a pattern are bound when all of it has matched, before the guard, which
is when CPython binds them."""

import ast
import copy

from formal.python_source import Declined, written_out

#: The classes whose one positional pattern is for the object itself.
_THEMSELVES = frozenset((
    "bool", "bytes", "dict", "float", "frozenset", "int", "list", "set",
    "str", "tuple"))
_CLASSES = _THEMSELVES | {"object", "range"}
_SEQUENCES = "(list, tuple, range)"
_PREFIX = "_matched_"


def without_match(source: str) -> str:
    """`source` without `match` statements; the same text if it has none."""
    if "match" not in source:
        return source
    tree = ast.parse(source)
    if not any(isinstance(n, ast.Match) for n in ast.walk(tree)):
        return source
    if _PREFIX in source:
        raise Declined("a name of this module's")
    return written_out(
        ast.fix_missing_locations(_Rewritten(tree).visit(tree)), source)


def looks_inside(source: str) -> bool:
    """Whether the program has a pattern that is more than literals. The first
    build compares the subject with a pattern as if it were a value."""
    if "match" not in source:
        return False
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return False
    return any(not _is_plain(c.pattern) for n in ast.walk(tree)
               if isinstance(n, ast.Match) for c in n.cases)


def _is_plain(p) -> bool:
    if isinstance(p, ast.MatchOr):
        return all(map(_is_plain, p.patterns))
    return isinstance(p, ast.MatchValue) and not isinstance(
        p.value, ast.Attribute) or isinstance(p, ast.MatchAs) \
        and p.name is None and p.pattern is None


def _expr(text):
    return ast.parse(text, mode="eval").body


def _name(name, ctx=None):
    return ast.Name(name, ctx or ast.Load())


def _all_of(tests):
    """The tests as one; None is one that is always true."""
    tests = [t for t in tests if t is not None]
    return None if not tests else tests[0] if len(tests) == 1 \
        else ast.BoolOp(ast.And(), tests)


def _held(name, value):
    """`(name := value,)`, which is true."""
    return ast.Tuple([ast.NamedExpr(_name(name, ast.Store()), value)],
                     ast.Load())


class _Rewritten(ast.NodeTransformer):
    def __init__(self, tree):
        self.count = 0
        # As they are before `visit_ClassDef`.
        self.classes = {n.name: copy.copy(n) for n in tree.body
                        if isinstance(n, ast.ClassDef)}
        bound = [n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
                 and not isinstance(n.ctx, ast.Load)]
        self.bound = {*bound, *(n.arg for n in ast.walk(tree)
                                if isinstance(n, ast.arg))}

    def new(self) -> str:
        self.count += 1
        return f"{_PREFIX}{self.count}"

    def visit_ClassDef(self, node):
        """`__match_args__` is read here, and nothing else asks for it."""
        node.body = [s for s in node.body if not _is_match_args(s)] \
            or [ast.Pass()]
        return self.generic_visit(node)

    def visit_Attribute(self, node):
        if node.attr == "__match_args__":
            raise Declined("__match_args__ as a value")
        return self.generic_visit(node)

    def visit_Match(self, node):
        subject = self.new()
        first = out = ast.If(ast.Constant(True), [], [])
        for i, case in enumerate(node.cases):
            names = {}
            test = self.test(case.pattern, subject, names)
            if names:
                test = _all_of([test, ast.Tuple([ast.NamedExpr(
                    _name(n, ast.Store()), v) for n, v in names.items()],
                    ast.Load())])
            if case.guard is not None:
                test = _all_of([test, self.visit(case.guard)])
            body = [y for s in case.body for x in [self.visit(s)]
                    for y in (x if isinstance(x, list) else [x])]
            out.test, out.body = test or ast.Constant(True), body
            if i < len(node.cases) - 1:
                out.orelse = [ast.If(ast.Constant(True), [], [])]
                out = out.orelse[0]
        return [ast.Assign([_name(subject, ast.Store())],
                           self.visit(node.subject)), first]

    def test(self, p, at, names):
        """The condition for what the variable `at` holds to match `p`, or
        None; `names` gets what the pattern binds."""
        return getattr(self, "_" + type(p).__name__)(p, at, names)

    def _MatchValue(self, p, at, names):
        return ast.Compare(_name(at), [ast.Eq()], [p.value])

    def _MatchSingleton(self, p, at, names):
        return ast.Compare(_name(at), [ast.Is()], [ast.Constant(p.value)])

    def _MatchAs(self, p, at, names):
        test = None if p.pattern is None else self.test(p.pattern, at, names)
        if p.name is not None:
            names[p.name] = _name(at)
        return test

    def _MatchOr(self, p, at, names):
        tests, held = [], {}
        for one in p.patterns:
            bound = {}
            test = self.test(one, at, bound)
            for name, value in bound.items():
                test = _all_of([test, _held(held.setdefault(
                    name, self.new()), value)])
            tests.append(test or ast.Constant(True))
        names.update((n, _name(v)) for n, v in held.items())
        return ast.BoolOp(ast.Or(), tests)

    def part(self, value, p, names):
        """The condition for `value` to match `p`."""
        if isinstance(p, ast.MatchAs) and p.name is p.pattern is None:
            return None
        at = self.new()
        return _all_of([_held(at, value), self.test(p, at, names)])

    def _MatchSequence(self, p, at, names):
        star = [i for i, x in enumerate(p.patterns)
                if isinstance(x, ast.MatchStar)]
        n = len(p.patterns) - len(star)
        tests = [_expr(f"isinstance({at}, {_SEQUENCES})"),
                 _expr(f"len({at}) {'>=' if star else '=='} {n}")]
        for i, x in enumerate(p.patterns):
            after = len(p.patterns) - i
            if not isinstance(x, ast.MatchStar):
                i = f"-{after}" if star and i > star[0] else i
                tests.append(self.part(_expr(f"{at}[{i}]"), x, names))
            elif x.name is not None:
                names[x.name] = _expr(f"[*{at}[{i}:len({at}) - {after - 1}]]")
        return _all_of(tests)

    def _MatchMapping(self, p, at, names):
        tests = [_expr(f"isinstance({at}, dict)")]
        for key, x in zip(p.keys, p.patterns):
            tests += [ast.Compare(copy.deepcopy(key), [ast.In()], [_name(at)]),
                      self.part(ast.Subscript(_name(at), key, ast.Load()), x,
                                names)]
        if p.rest is not None:
            taken = ast.Tuple([copy.deepcopy(k) for k in p.keys], ast.Load())
            names[p.rest] = _expr(
                f"{{k: v for k, v in {at}.items() if k not in "
                f"{ast.unparse(taken)}}}" if p.keys else f"dict({at})")
        return _all_of(tests)

    def _MatchClass(self, p, at, names):
        name = getattr(p.cls, "id", None)
        if name in self.bound or name not in self.classes \
                and name not in _CLASSES:
            raise Declined("a pattern of this class")
        tests = [_expr(f"isinstance({at}, {name})")]
        listed = p.patterns
        if name in _THEMSELVES and name not in self.classes \
                and len(listed) == 1:
            tests.append(self.test(listed[0], at, names))
            listed = []
        attributes = self.match_args(name) if listed else ()
        if len(listed) > len(attributes) \
                or set(attributes[:len(listed)]) & set(p.kwd_attrs):
            raise Declined("more patterns than the class has places")
        for attr, x in (*zip(attributes, listed),
                        *zip(p.kwd_attrs, p.kwd_patterns)):
            tests += [_expr(f"hasattr({at}, {attr!r})"),
                      self.part(_expr(f"{at}.{attr}"), x, names)]
        return _all_of(tests)

    def match_args(self, name) -> tuple:
        """The attributes positional patterns of the class `name` are for."""
        node = self.classes.get(name)
        if node is None or len(node.bases) > 1 or node.keywords:
            return ()
        for s in node.body:
            if _is_match_args(s):
                value = ast.literal_eval(s.value) if isinstance(
                    s.value, ast.Tuple) else None
                if not value or not all(isinstance(x, str) for x in value):
                    raise Declined("this __match_args__")
                return value
        base = self.match_args(getattr(node.bases[0], "id", "")) \
            if node.bases else ()
        if not node.decorator_list:
            return base
        if [ast.unparse(d).partition("(")[0].rpartition(".")[2]
                for d in node.decorator_list] != ["dataclass"] \
                or "match_args" in ast.unparse(node.decorator_list[0]) \
                or "kw_only" in ast.unparse(node):
            raise Declined("a pattern of a class with this decorator")
        own = [s for s in node.body if isinstance(s, ast.AnnAssign)]
        if any("ClassVar" in ast.unparse(s.annotation)
               or "InitVar" in ast.unparse(s.annotation)
               or s.value is not None and "init=" in ast.unparse(s.value)
               for s in own):
            raise Declined("a pattern of a dataclass of this shape")
        return (*base, *(s.target.id for s in own if s.target.id not in base))


def _is_match_args(s) -> bool:
    return isinstance(s, ast.Assign) and len(s.targets) == 1 \
        and getattr(s.targets[0], "id", "") == "__match_args__"
