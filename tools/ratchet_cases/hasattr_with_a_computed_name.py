# hasattr() whose name comes out of a list is a tagged word, not the address of
# its text; casting it answered False for every attribute.
import dataclasses


@dataclasses.dataclass
class Call:
    func: str
    args: list


def probe(node, path):
    out = []
    for name in path:
        out.append(hasattr(node, name))
    for i in range(len(path)):
        fname = path[i]
        out.append(hasattr(node, fname))
    return out


def main():
    paths: dict[str, object] = {}
    paths['k'] = [] + ['func']
    paths['k'] = paths['k'] + ['nothing']
    for found in probe(Call('f', []), paths['k']):
        print('yes' if found else 'no')


main()
