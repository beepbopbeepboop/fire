# Two classes with a list field of the same name and different element types:
# a read through a receiver of unknown class must not take either one.  The
# field's element type was recorded from `_elem_types` as a `Type` object, and
# the self-hosted `not in` compared two of them as text, finding them equal.
class Node:
    args: list

    def __init__(self, depth: int):
        self.name: str = 'node' + str(depth)
        self.args: list[Node] = []
        if depth:
            kids: list[Node] = [Node(depth - 1)]
            self.args = kids


class Call:
    args: list

    def __init__(self):
        self.args = []
        nums: list[int] = [7, 8]
        self.args = nums


def refill_node(n: Node):
    kids: list[Node] = [Node(0)]
    n.args = kids


def refill_call(c: Call):
    nums: list[int] = [9, 8]
    c.args = nums


def first(hit):
    alias, call = hit
    return alias, call.args[0]


def main():
    c = Call()
    n = Node(1)
    refill_node(n)
    refill_call(c)
    print(first(('n', c))[1])
    print(first(('m', n))[1].name)


main()
