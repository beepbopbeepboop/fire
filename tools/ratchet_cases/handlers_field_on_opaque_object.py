"""`x.handlers` on an object of unknown type must read the field, not a fresh
empty list (the `logging` shim answer), when a class declares `handlers`."""
import copy

class H:
    def __init__(self, b):
        self.body = b

class T:
    def __init__(self):
        self.line = 1
        self.handlers = [H(1)]

class M:
    def __init__(self):
        self.line = 2
        self.cases = [H(2)]

def f(stmt):
    new = copy.copy(stmt)
    if isinstance(stmt, T):
        new.handlers = []
        for h in stmt.handlers:
            nh = copy.copy(h)
            nh.body = 5
            new.handlers.append(nh)
        print(len(stmt.handlers), len(new.handlers))
    else:
        new.cases = []
        for c in stmt.cases:
            nc = copy.copy(c)
            new.cases.append(nc)
        print(len(stmt.cases), len(new.cases))
    return new

items = [T(), M()]
for it in items:
    f(it)
