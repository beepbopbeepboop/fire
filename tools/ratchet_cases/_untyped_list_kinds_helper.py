class Node:
    def __init__(self, name):
        self.name = name


def names_node(owner, node):
    return isinstance(node, Node)


def collect(node, out: list):
    out.append(node)


def direct(owner, alt):
    return names_node(owner, alt)
