from dataclasses import dataclass, field


@dataclass
class Node:
    items: list


def put(d, x, v):
    k = x if x is None else id(x)
    d[k] = v


def look(d, x):
    k = x if x is None else id(x)
    print(d.get(k, "lost"), k in d)


def main():
    homes = {}
    nodes = [Node([]), Node([])]
    for n in nodes:
        put(homes, n, "home")
    for n in nodes:
        n.items.append(1)
    for n in nodes:
        look(homes, n)


main()
