def my_func(x: Int) -> Int:
    print("my_func called with:", x)
    return x + 1

def apply_twice(f, x: Int) -> Int:
    return f(f(x))

def test():
    var f = my_func
    var result = apply_twice(f, 5)
    return result