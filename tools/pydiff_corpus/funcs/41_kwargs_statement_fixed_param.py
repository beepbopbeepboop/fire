def show(a, b=10, c=100):
    print(a, b, c)


def main():
    show(1, b=20, c=30)
    show(1, c=30, b=20)
    show(1)
    show(1, b=20)
    show(1, c=7)


main()
