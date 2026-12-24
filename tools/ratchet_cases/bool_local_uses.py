def run(n):
    o = n > 100
    print(-o)              # CPython 0, compiled False
    d = {"k": o, o: "v"}
    print(d["k"], d[o])    # CPython False v, compiled KeyError: None
    print([o], [o, 1])
    l = []
    l.append(o)
    print(l)
    print(sum([o, o]))
    print(f"{o}", str(o), int(o))
    print([10, 20][o])
    print("ab" * o)
    print(list(range(o + 3)))
    print(isinstance(o, bool), isinstance(o, int))
    del d[o]
    print(len(d), d.get(o, "miss"), o in d)
    d[o] = "w"
    print(d)
run(0)
