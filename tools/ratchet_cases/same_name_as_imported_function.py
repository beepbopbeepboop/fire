# A module's own function must win over an imported module's function of the
# same name and a different parameter count.
import _samename_module


def names(s, x):
    return [s, x]


def main():
    print(_samename_module.one())
    for n in names(10, 20):
        print(n)


main()
