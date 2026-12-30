# A tree walker whose only typed call site passes a constructed struct: the parameter
# is also asked `isinstance(node, list)`, so it must stay a word, not `ForStmt *`.
class ForStmt:
    def __init__(self, body):
        self.body = body

class Name:
    def __init__(self, id):
        self.id = id

def copy_keep(node, changes):
    if isinstance(node, ForStmt):
        return ForStmt(changes["body"])
    return node

def lower(gen, node):
    if isinstance(node, list):
        return [lower(gen, x) for x in node]
    if isinstance(node, tuple):
        return tuple(lower(gen, x) for x in node)
    if isinstance(node, Name):
        return node
    new = copy_keep(node, {f: lower(gen, getattr(node, f)) for f in ["body"]})
    if isinstance(new, ForStmt) and gen > 0:
        return lower(gen - 1, ForStmt(new.body))
    return new

def main():
    f = ForStmt([Name("a"), Name("b")])
    g = lower(1, f)
    print(isinstance(g, ForStmt), isinstance(g, list))
    print(len(g.body), g.body[0].id)

main()
