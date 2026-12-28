import _none_return_module as m
from _none_return_module import pick


def show():
    for c in [True, False]:
        x = m.pick(c)
        print(x is None, x is not None)
        y = pick(c)
        print(y is None, y == None)


show()
