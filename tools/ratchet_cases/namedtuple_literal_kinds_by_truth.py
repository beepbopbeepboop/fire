# A namedtuple field kind is taken from the first literal construction, and a
# field nothing has typed yet stays open.
import collections

Missing = collections.namedtuple("Missing", "name why flag")


def make(n):
    if n:
        return Missing("<image>", f"{n} bytes", 1)
    return Missing(name="x", why="y", flag=2)


print(make(1))
print(make(0).name)
