def add_1(x: Int) -> Int:
    return x + 1

def add_2(x: Int) -> Int:
    return x + 2

def add_3(x: Int) -> Int:
    return x + 3

def add_10(x: Int) -> Int:
    return x + 10

def test():
    var a = add_1(5)
    var b = add_2(5)
    var c = add_3(5)
    var d = add_10(5)
    return a + b + c + d