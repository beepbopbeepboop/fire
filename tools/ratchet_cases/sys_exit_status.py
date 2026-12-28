import sys


def leave(status):
    print("leaving")
    sys.exit(status)


def main():
    print("in")
    leave(3)
    print("not reached")


main()
