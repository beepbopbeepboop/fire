def show(a, b="bee-default", c="cee-default"):
    print(a, b, c)


def place(a, label="mid-default", *rest, tail="tail-default"):
    print(a, label, tail)


def main():
    show(1, b="bee")
    show(2)
    place(3, label="mid")
    place(4)


main()
