def outer(flag):
    def resolve():
        if not flag:
            return None, False
        return "-", True

    sep, owned = resolve()
    if sep is not None:
        print(sep, owned)
    else:
        print("nosep", owned)

def main():
    outer(True)
    outer(False)

main()
