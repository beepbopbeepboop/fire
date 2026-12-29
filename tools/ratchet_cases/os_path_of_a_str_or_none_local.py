"""A `None`-then-str local is a boxed word; `os.path.abspath` and friends read
the box's header bytes as the path."""
import os


def f(importer):
    d = None
    if importer:
        d = os.path.dirname(importer)
    if not d:
        return "none"
    print(os.path.abspath(d) == os.path.abspath("/a/b"), os.path.normpath(d))
    print(os.path.basename(d) == "b", os.path.dirname(d) == "/a", os.path.join(d, "c"))
    print(os.path.realpath(d).endswith("b"), os.path.expanduser(d))
    for found in (os.path.exists(d), os.path.isdir(d), os.path.isfile(d)):
        if found:
            print("found")
    return "done"


print(f("/a/b/c.py"))
print(f(""))
