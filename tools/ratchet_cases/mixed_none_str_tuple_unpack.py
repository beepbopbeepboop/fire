def top(flag):
    if not flag:
        return None, False
    return "-", True


def main():
    s, o = top(False)
    print(s is None, o)
    s, o = top(True)
    print(s, o)


main()
