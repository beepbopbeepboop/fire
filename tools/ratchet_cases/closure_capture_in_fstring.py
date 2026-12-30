# A nested def whose only use of an enclosing name is inside an f-string: the
# name is still a capture.
class Gen:
    def __init__(self, p):
        self.p = p

    def ex(self, b):
        return self.p + str(b)

def pick(gen, e):
    def tb(b):
        if b == 0:
            return "zero"
        return f"(int64_t)({gen.ex(b)})"
    return tb(e) + tb(0)

def main():
    print(pick(Gen("x"), 3))

main()
