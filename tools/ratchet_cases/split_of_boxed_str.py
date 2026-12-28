import re

_A = re.compile(r'^type_of\(\s*(\w+)\s*\)\s*\.\s*IteratorOwnedType$')


class Node:
    def __init__(self, return_type):
        self.return_type = return_type


def parse(ann):
    if not isinstance(ann, str) or not ann:
        return "none"
    s = ' '.join(ann.split())
    m = _A.match(s)
    return m.group(1) if m else "no match"


def go(nodes):
    for node in nodes:
        print(parse(getattr(node, 'return_type', None)))


go([Node('type_of(iterable).IteratorOwnedType'), Node(None)])
