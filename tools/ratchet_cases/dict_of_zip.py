def show(inner):
    d = dict(zip(inner["names"], inner["args"]))
    for k, v in d.items():
        print(k, v)


show({"names": ["a", "b"], "args": ["x", "y"]})
