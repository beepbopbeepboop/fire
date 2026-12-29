# A non-name argument of an unresolved word type, passed to a parameter the
# callee iterates: the call-site scan must not read a name off it.
def total(items):
    s = 0
    for x in items:
        s += x
    return s


def run(box):
    flags = box.get("n")
    total([1, 2])
    if "z" in box:
        total(-flags)
    return "done"


print(run({"n": 3}))
