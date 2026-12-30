# An AST rewrite walk must descend into every node. Testing for a node with
# `getattr(type(node), "__dataclass_fields__", None) is None` answers True
# compiled for most classes, so cpp_core's rewrite walks returned the subtree
# unchanged: in the self-built compiler only, `bytes(s, 'ascii')` in a
# coroutine body stayed a call of a parameter named `bytes`.
import copy
import dataclasses


@dataclasses.dataclass
class Name:
    name: str


@dataclasses.dataclass
class Call:
    func: object
    args: list


@dataclasses.dataclass
class Yield:
    value: object


@dataclasses.dataclass
class Fn:
    params: list
    body: list


def field_names(node) -> list:
    if not dataclasses.is_dataclass(node):
        return []
    names = []
    for f in dataclasses.fields(node):
        names.append(f.name)
    return names


def rewrite(node: object):
    if isinstance(node, list):
        return [rewrite(x) for x in node]
    if isinstance(node, tuple):
        return tuple(rewrite(x) for x in node)
    if isinstance(node, type) or not field_names(node):
        return node
    changes = {f: rewrite(getattr(node, f)) for f in field_names(node)}
    new = copy.copy(node)
    for f in field_names(node):
        setattr(new, f, changes[f])
    if isinstance(new, Call) and isinstance(new.func, Name) and new.func.name == 'bytes':
        return Call(Name('rt_bytes'), new.args)
    return new


def main():
    fn = Fn([('bytes', None)], [Yield(Call(Name('bytes'), [Name('c')]))])
    out = rewrite(fn)
    print(out.body[0].value.func.name)
    print(out.body[0].value.args[0].name)
    for pn, pa in out.params:
        print(pn, pa)


main()
