class A:
    def file(self):
        return 1

class B:
    def file(self):
        return 2

class H:
    def __init__(self, x):
        self.x = x
    def go(self):
        return self.x.file()

def main():
    print(H(A()).go() + H(B()).go())

main()
