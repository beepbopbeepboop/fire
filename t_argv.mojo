import sys

def main():
    print(len(sys.argv_get()))
    var argv: List[String] = sys.argv_get()
    var first_arg: String = argv[0]
    print(first_arg)
    if len(argv) > 1:
        var second_arg: String = argv[1]
        print(second_arg)
