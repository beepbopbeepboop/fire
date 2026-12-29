"""`isidentifier` on a name of mixed type is a string method, not a dynamic
attribute read (which raised AttributeError)."""


def f(x, q):
    t = None
    if q:
        t = str(x).strip()
    if not t or not t.isidentifier():
        print("no")
        return
    print("yes", t)


f(" abc ", 1)
f("1a", 1)
f("1a", 0)
