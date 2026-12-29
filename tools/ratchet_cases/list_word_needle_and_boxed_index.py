# Two runtime answers for an int64_t word whose kind the codegen cannot prove,
# both found by the self-hosted compiler crashing on real CPython sources.


class P:
    def __init__(self, name):
        self.name = name


class Node:
    def __init__(self):
        self.arms = ['first', 'second']


def payload(o):
    return getattr(o, "na" + "me", None)


def names_of(ps):
    out = []
    for a, b in ps:
        out.append(str(a))
    return out


def blocks(node):
    out = []
    out.append((node, 'body', -1))
    for i in range(len(node.arms)):
        out.append((node, 'elifs', i))
    return out


def text_needle():
    # `.index`/`.count`/`.remove` compared addresses where `in` compared text.
    pn = names_of([("cls", 1), ("val", 2), ("id", 3), ("val", 4)])
    body = pn[1:] if pn else []
    f = payload(P("".join(["v", "al"])))
    if f is not None:
        print(f in body)
        print(body.index(f))
        print(body.count(f))
        body.remove(f)
    print(body)


def boxed_index():
    # An int unpacked from a mixed tuple arrives boxed and was used as the
    # position itself.
    for owner, attr, idx in blocks(Node()):
        if attr == 'elifs':
            arms = list(getattr(owner, 'arms', None) or [])
            if idx < len(arms):
                print(arms[idx])
                arms[idx] = 'done'
                print(arms)


text_needle()
boxed_index()
