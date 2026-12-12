import sys


def report(name, count):
    print("name:", name, "count:", count)
    print("warning:", name, file=sys.stderr)
    print(name, sep="-", end="!\n")


def main():
    report("alpha", 1)
    report("beta", 2)
    print("done", "x", sep=":", end=".\n")
    print("stderr-only line", file=sys.stderr)


main()
