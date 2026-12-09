# A def-time mutable container default AND an ordinary module-level global.
# The mutable default registers a `_mojo_dflt_<fn>_<param>` module cell while
# the `def` statement is walked; `CWD` is registered later by the ordinary
# module-global pass. The two must coexist: both are module globals, created
# by different paths, in either order.
CWD = '.'


def g(x, *, t=[]):
    yield x


for v in g([1]):
    print(v)
