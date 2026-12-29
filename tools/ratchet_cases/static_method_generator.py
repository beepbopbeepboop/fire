class A:
    @staticmethod
    def gen(x):
        yield x

for v in A.gen(3):
    print(v)
