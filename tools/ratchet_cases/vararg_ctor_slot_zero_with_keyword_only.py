# `*items` is the constructor's slot 0. The self-built compiler read that slot
# number as None, so the pack list was boxed as the keyword-only parameter after
# it (ast_rewriter.py's Seq).
class Seq:
    def __init__(self, *items, tail=None):
        self.items = items
        self.tail = tail


a = Seq(1, 2)
b = Seq(3, tail="t")
print(len(a.items), a.tail)
print(len(b.items), b.tail)
