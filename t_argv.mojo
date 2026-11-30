import sys

def main():
    print(len(sys.argv_get()))
    var argv: List[String] = sys.argv_get()
    print(argv[0])
    if len(argv) > 1:
        print(argv[1])
