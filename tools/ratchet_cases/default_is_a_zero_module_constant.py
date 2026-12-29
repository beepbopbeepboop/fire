NOTSET = 0


def show(level=NOTSET):
    return level


class Handler:
    def __init__(self, level=NOTSET):
        self.level = level


print(show(), Handler().level, NOTSET)
