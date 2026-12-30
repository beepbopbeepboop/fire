# The codegen's AST rewrite walks copy a node and replace fields by name
# (mojo/backend_gimple/cpp_core.py `_cpp_copy_keep_attrs`).
import copy
import dataclasses
from dataclasses import dataclass


@dataclass
class Name:
    name: str
    line: int = 0


@dataclass
class Call:
    func: object
    args: list
    line: int = 0


def fields_of(node):
    if not dataclasses.is_dataclass(node):
        return []
    out = []
    for f in dataclasses.fields(node):
        out.append(f.name if hasattr(f, 'type') else f)
    return out


def rename(node, old, new):
    if isinstance(node, list):
        return [rename(x, old, new) for x in node]
    if isinstance(node, Name):
        return Name(new, node.line) if node.name == old else node
    changes = {}
    for f in fields_of(node):
        if f == 'line':
            continue
        changes[f] = rename(getattr(node, f), old, new)
    if not changes:
        return node
    out = copy.copy(node)
    for f in fields_of(node):
        if f in changes:
            setattr(out, f, changes[f])
    return out


call = Call(Name('other'), [Name('x'), Call(Name('g'), [Name('x')])])
done = rename(call, 'x', '_mg_it_1')
print(done.func.name, done.args[0].name, done.args[1].args[0].name, done.line)
print(call.args[0].name, fields_of(call))
