def read():
    return "r"


def write(x):
    print("w", x)


def open_():
    print("o")


def close():
    print("c")


def strlen(s):
    return len(s)


def main():
    write(read())
    close()
    print(strlen("abc"))
    f = read
    print(f())
    with open("t.txt", "w") as h:
        h.write("hello")
    with open("t.txt") as h:
        print(h.read())


main()
