class G:
    def __init__(self):
        self.units: list = []
        self.bridge: bool = False

def check(g):
    if getattr(g, "units", None) or getattr(g, "bridge", False):
        print("yes")
    else:
        print("no")
    r = ["a"] if (g.units or g.bridge) else []
    print(r)
    print(*(("x",) if (getattr(g, "units", None) or getattr(g, "bridge", False)) else ()), "end")

def main():
    g = G()
    check(g)
    g.bridge = True
    check(g)

main()
