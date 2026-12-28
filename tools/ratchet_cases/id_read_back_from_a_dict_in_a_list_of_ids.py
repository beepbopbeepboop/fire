class Node:
    pass


def run(nodes):
    bound: dict = {}
    stack: list = []
    ids: set = set()
    outside: set = set()

    def note(name: str):
        if name in bound:
            loop = bound[name]
            print(loop not in stack, loop in stack, loop in ids)
            if loop not in stack:
                outside.add(name)

    for node in nodes:
        mark = id(node)
        bound['d'] = mark
        stack.append(mark)
        ids.add(mark)
        note('d')
        stack.pop()
        note('d')
    print(len(outside))


run([Node(), Node()])
