"""A generator held in a local and passed on is still iterated as that generator."""


def numbers():
    yield 1
    yield 2


def show(items):
    for item in items:
        print(item)


def run():
    stream = numbers()
    show(stream)


run()
