def g(a: int, *, k: int = 2, m: int) -> int:
    return a * 100 + k * 10 + m
def h(a: int, b: int = 7, *, s: str = "dflt", n: int = 3) -> int:
    print(a, b, s, n)
    return n
class C:
    def __init__(self, x: int, *, y: int = 5):
        self.x = x
        self.y = y
    def f(self, a: int, *, z: int = 9) -> int:
        return self.x + self.y + a + z
def main():
    print(g(5, m=1))
    print(g(5, m=1, k=4))
    print(g(m=3, a=2, k=6))
    h(1)
    h(1, 2, n=8)
    h(1, s="t")
    c = C(1)
    d = C(1, y=2)
    print(c.f(3), d.f(3, z=4))
main()
