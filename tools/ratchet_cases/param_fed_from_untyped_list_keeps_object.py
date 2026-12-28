"""A parameter passed the elements of a bare `list` is not thereby a string:
the other caller's object must arrive as the object, not as its address text,
even where the loop variable is reused for a string further down."""
import _untyped_list_kinds_helper as helper


def through_list(owner, node):
    alts: list = []
    helper.collect(node, alts)
    found = []
    for a in alts:
        if helper.names_node(owner, a):
            found.append(a.name)
    for part in ["x", "y"]:
        a = part.upper()
        found.append(a)
    return found


def main():
    n = helper.Node("str")
    print(helper.direct(None, n))
    print(through_list(None, n))


main()
