_AT = [None]


class CodegenError(Exception):
    def __init__(self, *args):
        super().__init__(*args)
        self.definition = _AT[0]


def refusal(k):
    return "refused: " + k
