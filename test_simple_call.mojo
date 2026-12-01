def my_func(x: Int) -> Int:
    print("my_func called with:", x)
    return x + 1

def test():
    var f = my_func
    var result = f(5)
    return result