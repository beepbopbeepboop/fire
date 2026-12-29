# A list field whose element type one class records must not type the same-named
# untyped list field of another: the element was read at the wrong offset.
from dataclasses import dataclass


class Tree:
    def __init__(self, label: str):
        self.kind: str = 'tree'
        self.label: str = label
        self.args: list[Tree] = []


@dataclass
class Ident:
    label: str
    line: int = 0


@dataclass
class Call:
    args: list


def lookup(table, e: object):
    if len(e.args) == 1 and isinstance(e.args[0], Ident) and table is not None:
        return table.get(e.args[0].label)
    return None


def run(objs):
    for o in objs:
        print(lookup({"o": "int"}, o))
        print(lookup({"o": "int"}, {1: o}[1]))


def main():
    t = Tree("root")
    t.args.append(Tree("kid"))
    print(t.args[0].label)
    run([Call([Ident("o", 2)])])


main()
