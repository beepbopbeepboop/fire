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

The module's own statements run in a frame that lasts as long as the program.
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


def note(stmts, source_path=None, library=False, imported=None, modules=(),
         module_functions=None, foreign_structs=()) -> None:
    """Say on the nodes of `stmts` which blocks are kept."""
    from formal import true_division as TD                     # lazy — cycle
    functions = [s for s in stmts if isinstance(s, (F.FunctionDef,
                                                    F.StructDef))]
    if any(getattr(s, "name", None) == M.KEEP_BLOCK for s in functions):
        return
    made = {id(n): n for n in TD._everything(functions) if _makes_a_block(n)}
    if not made or not (library or any(
            isinstance(s, (F.AssignStmt, F.VarDecl)) for s in stmts)):
        return
    unit = TD._Unit(stmts, library, imported, modules, module_functions,
                    foreign_structs,
                    python=str(source_path or "").endswith(".py"), every=True)
    held = [types for (home, name), types in unit.vars.items()
            if home == "module" or library and name == "return"
            and home in unit.opened]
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
    if any_kept:
        stmts += F.Parser(F.py_tokenize(_SOURCE)).parse_module()
