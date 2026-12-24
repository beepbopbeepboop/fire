# getattr(obj, 'field', None) on a field that holds None and later an object:
# the result is a boxed None word, which `not x` must read as false.
class Sol:
    def knows(self, k):
        return k == 'a'


class G:
    def __init__(self):
        self.sol = None


def look(g):
    sol = getattr(g, 'sol', None)
    if not sol:
        return 'none'
    return 'knows ' + str(sol.knows('a'))


def main():
    g = G()
    print(look(g))
    box = [Sol(), 3, 'x']
    g.sol = box[0]
    print(look(g))


main()
