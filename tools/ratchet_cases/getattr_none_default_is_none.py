# `getattr(node, 'ann', None) is None` on a field that holds a boxed None.
class Node:
    def __init__(self, ann=None):
        self.ann = ann


def bare(n) -> str:
    if getattr(n, 'ann', None) is None:
        return 'bare'
    return 'annotated'


def missing(n) -> bool:
    return getattr(n, 'nothing', None) is None


for n in [Node(), Node('Int')]:
    print(bare(n), missing(n))
