# A list of tuple literals whose element types disagree: the first tuple's
# joins to a word, the second's is all str. The self-built compiler compared
# the two `Type` objects through `_as_str`, found their header bytes equal and
# kept the first, so the loop unpacked without asking the element's kind.
class Result:
    def __init__(self):
        self.stdout = 'out\n'


def run(py):
    cases = [('c', py.stdout), ('m', 'x')]
    for tag, want in cases:
        print(tag, want)


run(Result())
