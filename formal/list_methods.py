"""`append` and `pop` on lists the emitters cannot follow, in Python code.

The emitters add to a list whose display the same function evaluates: they give
its block room for the `append`s they count there. The list of a module variable
gets room here instead, and `XS.append(v)` is a call that checks it. `pop` needs
no room, so any list will do; an index moves what is behind it down.
"""

import fire_compiler as F

from formal import model as M
from formal import module_variables as MV

_ADD, _POP, _TAKE = "_fire_list_add", "_fire_list_pop", "_fire_list_take"

#: The elements a module variable's list may grow by, for each `append` in the
#: source: in the image, and in a block made by a running function.
_IN_THE_IMAGE, _IN_A_FRAME = 4096, 256

_SOURCE = {
    _ADD: f'''\
def {_ADD}(block: UnsafePointer[Int64], room: Int, item) -> Int:
    n: Int = block[0]
    if n >= room:
        this_list_has_no_more_room = [0]
        return this_list_has_no_more_room[n]
    block[n + 1] = item
    block[0] = n + 1
    return 0
''',
    _POP: f'''\
def {_POP}(block: UnsafePointer[Int64]) -> Int:
    n: Int = block[0]
    if n < 1:
        pop_from_empty_list = [0]
        return pop_from_empty_list[n + 1]
    block[0] = n - 1
    return block[n]
''',
    _TAKE: f'''\
def {_TAKE}(block: UnsafePointer[Int64], i: Int) -> Int:
    n: Int = block[0]
    if i < 0:
        i = i + n
    if i < 0 or i >= n:
        pop_index = [0]
        return pop_index[n + 1]
    item: Int = block[i + 1]
    while i + 1 < n:
        block[i + 1] = block[i + 2]
        i = i + 1
    block[0] = n - 1
    return item
'''}


def _calls(nodes, name, count) -> list:
    return [n for n in nodes if isinstance(n, F.CallExpr) and not n.kwargs
            and isinstance(n.func, F.MemberExpr) and n.func.member == name
            and len(n.args) in count
            and not any(isinstance(a, F.UnaryOp) and a.op in ("*", "**")
                        for a in n.args)]


class _Lists:
    def __init__(self, stmts, unit, TD):
        self.stmts, self.unit, self.TD, self.used = stmts, unit, TD, set()

    def _is_list(self, node) -> bool:
        """Whether `node` is a list of words in every run. Where some are
        strings and others are what an importer hands over, nothing tells which
        a caller gets, and a print of one would write its address."""
        held = self.unit.of(node)
        if {self.TD.STR, self.TD.TOP} <= self.unit._elements(held):
            return False
        return bool(held) and all(
            isinstance(a, tuple) and a[0] == "box"
            and (self.unit.shapes.get(a[1]) == "list" and a[1][1] in ("", "list")
                 or a[1][0] == "annotation"
                 and a[1][1].lower().startswith("list")) for a in held) \
            and not self.unit.holds_floats(held)

    def _call(self, node, name, *args) -> None:
        node.func = F.IdentExpr(name, line=node.line, col=node.col)
        node.args = list(args)
        self.used.add(name)

    def appends(self, nodes) -> None:
        """`XS.append(v)` where `XS` is a module's variable."""
        from formal import paths as P                    # lazy — cycle
        sites = {}
        parts = [(None, [n for s in MV._module_level(self.stmts)
                         for n in M.iter_nodes([s])])] + [
            (f, list(M.iter_nodes([f]))) for f in MV._functions(self.stmts)]
        said = {id(n.value) for n in nodes if isinstance(n, F.ExprStmt)}
        for fn, inside in parts:
            for n in _calls(inside, "append", (1,)):
                name = getattr(n.func.obj, "name", None)
                if name is None or fn is not None \
                        and name not in MV.globals_of([fn]) \
                        and name in P._bound_inside(fn):
                    continue
                sites.setdefault(name, []).append(n)
        chosen = {}
        for name, calls in sites.items():
            displays = MV._displays(self.stmts, name, kind=F.ListExpr)
            if not displays or not all(
                    id(n) in said and self._is_list(n.func.obj)
                    and self.TD.FLOAT not in self.unit.of(n.args[0])
                    for n in calls):
                continue
            still = len(displays) == 1 and M.is_image_container(displays[0]) \
                and any(s.value is displays[0] for s in MV._module_level(
                    self.stmts) if isinstance(s, (F.AssignStmt, F.VarDecl)))
            chosen[name] = displays, calls, still
        # One display can be reached through several names (directly or by a
        # `ys = xs` alias): all their appends grow the one block, so its room
        # is computed from the calls of every name that resolves to it.
        by_display = {}
        for name, (displays, _site_calls, _still) in chosen.items():
            for d in displays:
                by_display.setdefault(id(d), set()).add(name)
        groups, seen = [], set()
        for name in chosen:
            if name in seen:
                continue
            names, todo = set(), [name]
            while todo:
                one = todo.pop()
                if one in names:
                    continue
                names.add(one)
                seen.add(one)
                for d in chosen[one][0]:
                    todo += list(by_display[id(d)] - names)
            groups.append(names)
        for names in groups:
            members = [chosen[n] for n in names]
            calls = [n for _d, cs, _s in members for n in cs]
            displays = []
            for ds, _cs, _s in members:
                for d in ds:
                    if all(d is not old for old in displays):
                        displays.append(d)
            still = any(s for _d, _cs, s in members)
            room = max(len(d.elements) for d in displays) + len(calls) * (
                _IN_THE_IMAGE if still else _IN_A_FRAME)
            for d in displays:
                M.note_dict_room(d, room)
            for n in calls:
                self._call(n, _ADD, n.func.obj, F.IntLiteral(room), n.args[0])

    def pops(self, nodes) -> None:
        for n in _calls(nodes, "pop", (0, 1)):
            if self._is_list(n.func.obj) and (not n.args or self.unit.of(
                    n.args[0]) == self.TD._I):
                self._call(n, _TAKE if n.args else _POP, n.func.obj, *n.args)


def write(stmts, whole) -> bool:
    """Rewrite `stmts` in place, after all that is noted of them. Whether
    anything was."""
    from formal import true_division as TD                     # lazy — cycle
    if not whole.python or any(getattr(s, "name", None) in _SOURCE
                               for s in stmts):
        return False
    nodes = list(TD._everything(stmts))
    if not _calls(nodes, "append", (1,)) and not _calls(nodes, "pop", (0, 1)):
        return False
    lists = _Lists(stmts, whole.unit(), TD)
    lists.appends(nodes)
    lists.pops(nodes)
    for name in sorted(lists.used):
        stmts += F.Parser(F.py_tokenize(_SOURCE[name])).parse_module()
    return bool(lists.used)
