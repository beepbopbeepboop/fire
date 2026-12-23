"""Which lists, sets and dicts outlive the call that makes them.

A container is a block in the frame of the function that evaluates it, and its
value is the address of that block. In

    def reset():
        global G
        G = [7, 8, 9]

the frame is gone when `reset` returns, and the next call that reaches as far
down the stack writes over what `G` holds. The same goes for what a library's
function answers, which is read by code that cannot know whose frame it was in.

The inference in `formal/true_division.py` knows every container a module
variable or an answer may be, and what is in it. `M.note_kept` is said on the
expressions that make those, and both backends then hand the finished block to
`M.KEEP_BLOCK`, which copies it to one of its own. Nothing frees it: what a
module variable held may still be held by another name.

A block handed to another unit's function that stores it is the caller's to keep:
a copy made by the function would not be the list the caller still has.

The module's own statements run in a frame that lasts as long as the program.

An expression has one block for all the times it is evaluated, so a container
that a loop makes and puts in another (`rows.append([i])`) is kept too, and so
is one that a function makes and puts in what it was given.
"""

import fire_compiler as F

from formal import model as M

_SOURCE = f'''\
def {M.KEEP_BLOCK}(block: UnsafePointer[Int64], stride: Int, room: Int) -> Int:
    words: Int = 1 + stride * block[0]
    size: Int = 1 + stride * room
    if size < words:
        size = words
    var home: UnsafePointer[Int64] = malloc(8 * size)
    if home == 0:
        external_call["abort", Int]()
    i: Int = 0
    while i < words:
        home[i] = block[i]
        i = i + 1
    return home
'''

_MAKERS = frozenset({"list", "tuple", "set", "sorted", "dict"})


def _makes_a_block(node) -> bool:
    if isinstance(node, F.CallExpr):
        return getattr(node.func, "name", None) in _MAKERS
    return isinstance(node, (F.ListExpr, F.TupleExpr, F.SetExpr, F.DictExpr,
                             F.SliceExpr)) \
        or isinstance(node, F.Comprehension) and node.kind != "generator" \
        or isinstance(node, F.BinaryOp) and node.op in (
            "+", "*", "|", "&", "-", "^")


def _stores(fn) -> list:
    """The parameters of `fn` that it puts in a variable of its module."""
    nodes = list(M.iter_nodes(fn.body))
    shared = {name for n in nodes if isinstance(n, F.GlobalStmt)
              for name in n.names}
    own = {p[0] for p in fn.params} | {
        n.target.name for n in nodes if isinstance(n, F.AssignStmt)
        and isinstance(n.target, F.IdentExpr)} - shared
    found = {}
    for n in nodes:
        if not isinstance(n, F.AssignStmt):
            continue
        at = n.target
        while isinstance(at, (F.SubscriptExpr, F.MemberExpr)):
            at = at.obj
        if isinstance(at, F.IdentExpr) and at.name not in own:
            found.update((e.name, None) for e in M.iter_nodes([n.value])
                         if isinstance(e, F.IdentExpr))
    return [p[0] for p in fn.params if p[0] in found]


def _handed_to_a_store(TD, unit, calls):
    """What each call hands to a function of another unit that stores it."""
    for call in calls:
        fn = unit.reached.get(id(call))
        stored = _stores(fn) if fn is not None else ()
        if stored:
            names = [p[0] for p in fn.params][TD._abi_of(fn).is_method(fn):]
            for name, value in [*zip(names, call.args), *call.kwargs]:
                if name in stored:
                    yield unit.of(value)


_DISPLAYS = (F.ListExpr, F.TupleExpr, F.SetExpr, F.DictExpr, F.Comprehension)


def _put_away(TD, unit, stmts, made) -> list:
    """The containers in others that are made more than once: in a loop, or in a
    function and not as a part of the display around them."""
    looped, parts = set(), set()
    for n in TD._everything(stmts):
        if isinstance(n, (F.ForStmt, F.WhileStmt)):
            looped |= {id(x) for x in TD._everything(n.body)}
        elif isinstance(n, _DISPLAYS):
            parts |= {id(x) for x in M.iter_nodes([n]) if x is not n}
    held = frozenset().union(*(b.elem | b.key for b in unit.boxes.values()))
    out = []
    for atom in held:
        node = made.get(atom[1][0]) if isinstance(atom, tuple) \
            and atom[0] == "box" else None
        if node is not None and (id(node) in looped
                                 or id(node) not in parts):
            out.append(atom)
    return out


def note(stmts, whole) -> None:
    """Say on the nodes of `stmts` which blocks are kept."""
    from formal import true_division as TD                     # lazy — cycle
    functions = [s for s in stmts if isinstance(s, (F.FunctionDef,
                                                    F.StructDef))]
    if any(getattr(s, "name", None) == M.KEEP_BLOCK for s in functions):
        return
    loops = [n for n in M.iter_nodes(
        [s for s in stmts if s not in functions])
        if isinstance(n, (F.ForStmt, F.WhileStmt))] if whole.python else []
    made = {id(n): n for n in TD._everything([*functions, *loops])
            if _makes_a_block(n)}
    if not made or not (whole.python or whole.library or whole.imported or any(
            isinstance(s, (F.AssignStmt, F.VarDecl)) for s in stmts)):
        return
    unit = whole.unit()
    held = [types for (home, name), types in unit.vars.items()
            if home == "module" or name == "return" and (
                whole.python or whole.library and home in unit.opened)]
    held += _handed_to_a_store(TD, unit, [
        n for n in TD._everything(functions) if isinstance(n, F.CallExpr)])
    if whole.python:
        held.append(_put_away(TD, unit, stmts, made))
    unit_functions = {("fn", fid) for fid in unit.defs}
    seen, todo, any_kept = set(), [a for types in held for a in types], False
    while todo:
        atom = todo.pop()
        if not isinstance(atom, tuple) or atom[0] != "box" or atom in seen:
            continue
        seen.add(atom)
        box = unit.boxes[atom[1]]
        todo += [*box.elem, *box.key]
        node = made.get(atom[1][0])
        if node is None or atom[1][1] not in ("", "dict", "joined", "copy") \
                or any(not isinstance(a, tuple) or a[0] != "box"
                       for a in unit.of(node)):
            continue
        M.note_kept(node, M.PAIR_STRIDE if atom[1][1] == "dict"
                    or unit.shapes.get(atom[1]) == "dict" else M.ELEM_STRIDE)
        any_kept = True
    for call in TD._everything(stmts) if whole.python else ():
        blocks = unit.of(call) - TD._N if isinstance(call, F.CallExpr) \
            and unit.of(call.func) <= unit_functions else ()
        if blocks and all(isinstance(a, tuple) and a[0] == "box"
                          and M.kept_words(made.get(a[1][0])) for a in blocks):
            M.note_answers_a_kept(call)
    if any_kept:
        stmts += F.Parser(F.py_tokenize(_SOURCE)).parse_module()
