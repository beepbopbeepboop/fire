def outer(flag, name):
    local = flag

    def show():
        if flag:
            print("if flag")
        else:
            print("else flag")
        print("not", not flag, not name, not local)
        print("or", flag or "x")

    show()


outer(True, "a")
outer(False, "")
