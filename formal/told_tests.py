"""A function of a library, told the answers to the tests it makes.

    WORDS = {"a": 1}
    def ask(x):
        return WORDS["a"] if x < 50 else 0

`x < 50` asks a method when `x` is a struct, and the file that defines the
struct is the one that can call it. `WORDS` is this library's. So the library
also has

    def _fire_told_ask(_fire_test_0):
        return WORDS["a"] if _fire_test_0 else 0

and `formal/paths.py` gives it `x < 50`. Unlike a copy of the body that reaches
the variables by calls (`formal/module_variables.py`), nothing the function
holds or builds leaves its library, whatever kind it is.

A parameter that has other uses too, `x < n` with a local `n`, is still given
beside the answers, and the call is then one more call of a library's function.

The function is written from the file alone, so which program builds the library
first changes nothing in it. The tests are found again, in the same order, by
the file that calls it (`tests_of`).
"""

import ast

from formal import model as M

TOLD, _TEST = M.MODULE_TOLD, "_fire_test_"

_LITERALS = (int, float, str, bool, type(None))


def written(text, names) -> str:
    """The definitions for those functions of the module `text` in `names`."""
    out = []
    for fn, params, tests in _all(text, names):
        fn.name = TOLD + fn.name
        args = fn.args
        first = len(args.args) - len(args.defaults)
        kept = [(a, args.defaults[i - first] if i >= first else None)
                for i, a in enumerate(args.args) if a.arg not in params]
        args.args = [ast.arg(_TEST + str(i)) for i in range(len(tests))] \
            + [a for a, _default in kept]
        args.defaults = [d for _a, d in kept if d is not None]
        out.append("\n\n" + ast.unparse(fn) + "\n")
    return "".join(out)


def tests_of(text, name):
    """`(params, tested, tests)` for the function `name` of the module `text`:
    the parameters its other form does without, all those it is given answers
    about, and the source of the answers. None when it has no other form."""
    for fn, params, tests in _all(text, {name}):
        return params, {n.id for t in tests for n in ast.walk(ast.parse(t))
                        if isinstance(n, ast.Name)}, tests
    return None


def _all(text, names):
    try:
        module = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    shadowed = any(isinstance(n, (ast.FunctionDef, ast.ClassDef))
                   and n.name == "bool" for n in module.body)
    for fn in module.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name not in names \
                or fn.decorator_list:
            continue
        a = fn.args
        if a.vararg or a.kwarg or a.kwonlyargs or a.posonlyargs or any(
                isinstance(n, (ast.Yield, ast.YieldFrom))
                for n in ast.walk(fn)):
            continue
        params = {p.arg for p in a.args if p.annotation is None}
        while params:
            look = _Tests(params, shadowed)
            changed = ast.parse(ast.unparse(fn)).body[0]
            changed.body = [look.visit(s) for s in changed.body]
            if not look.bound:
                break
            params = params - look.bound
        # The truth alone needs no other form: `1 if x else 0` is given.
        if params and look.tests and (look.others or any(
                t not in params for t in look.tests)):
            yield changed, params - look.others, look.tests


class _Tests(ast.NodeTransformer):
    """Writes each test of `params` as a name; `others` is the parameters some
    other use is made of, and `bound` those that are bound again."""

    def __init__(self, params, shadowed):
        self.params, self.shadowed = params, shadowed
        self.tests, self.others, self.bound = [], set(), set()

    def test(self, node):
        if isinstance(node, ast.BoolOp):
            node.values = [self.test(v) for v in node.values]
            return node
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            node.operand = self.test(node.operand)
            return node
        sides = [node] if isinstance(node, ast.Name) else \
            [node.left, *node.comparators] if isinstance(node, ast.Compare) \
            and not any(isinstance(op, (ast.In, ast.NotIn))
                        for op in node.ops) else []
        named = [s for s in sides
                 if isinstance(s, ast.Name) and s.id in self.params]
        if not named or not all(s in named or _is_literal(s) for s in sides):
            return self.visit(node)
        text = ast.unparse(node)
        if text not in self.tests:
            self.tests.append(text)
        return ast.Name(_TEST + str(self.tests.index(text)), ast.Load())

    def visit_Name(self, node):
        if node.id in self.params:
            (self.others if isinstance(node.ctx, ast.Load)
             else self.bound).add(node.id)
        return node

    def visit_arg(self, node):
        if node.arg in self.params:
            self.bound.add(node.arg)
        return self.generic_visit(node)

    def visit_Global(self, node):
        self.bound |= self.params & set(node.names)
        return node

    visit_Nonlocal = visit_Global

    def visit_ExceptHandler(self, node):
        if node.name in self.params:
            self.bound.add(node.name)
        return self.generic_visit(node)

    def _conditional(self, node):
        node.test = self.test(node.test)
        return self.generic_visit(node)

    visit_If = visit_While = visit_IfExp = visit_Assert = _conditional

    def visit_comprehension(self, node):
        node.ifs = [self.test(c) for c in node.ifs]
        return self.generic_visit(node)

    def visit_UnaryOp(self, node):
        if isinstance(node.op, ast.Not):
            return self.test(node)
        return self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id == "bool" \
                and not self.shadowed and len(node.args) == 1 \
                and not node.keywords:
            node.args = [self.test(node.args[0])]
        return self.generic_visit(node)


def _is_literal(node) -> bool:
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        node = node.operand
    return isinstance(node, ast.Constant) and isinstance(node.value, _LITERALS)
