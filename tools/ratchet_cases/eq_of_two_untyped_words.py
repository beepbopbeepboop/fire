def eq(left, right):
    return left == right


def ne(left, right):
    return left != right


def go(items):
    print(eq(items[0], items[1]), ne(items[0], items[1]))
    print(eq(items[2], items[3]), ne(items[2], items[3]))
    print(eq(items[0], items[2]))


go([3, 3, "darwin", "".join(["dar", "win"])])
