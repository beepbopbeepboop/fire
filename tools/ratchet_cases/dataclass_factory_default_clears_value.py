# `field(default_factory=list)`: each instance gets its own empty list. The
# compiler clears the fieldx27s written default while desugaring.
from dataclasses import dataclass, field


@dataclass
class Call:
    func: str
    args: list = field(default_factory=list)
    kwargs: list = field(default_factory=list)


def go():
    c = Call("f", ["a"])
    return c.kwargs


print(go())
