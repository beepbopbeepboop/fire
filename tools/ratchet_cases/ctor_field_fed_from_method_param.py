"""A field stored from a constructor parameter that a method forwards takes its type."""
class Node:
    def __init__(self, value):
        self.value = value


class L:
    def __init__(self):
        self.head = None

    def push_front(self, value):
        self.head = Node(value)


def main():
    ll = L()
    ll.push_front("two")
    print(ll.head.value, len(ll.head.value))


main()
