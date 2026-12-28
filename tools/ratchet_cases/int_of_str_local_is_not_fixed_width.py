"""`n = int(text)` is an unbounded int: `n * 2` must keep the overflow-checked multiply."""
def twice(text):
    try:
        n = int(text)
    except ValueError:
        r = "bad"
    else:
        r = n * 2
    return r


def big(text):
    n = int(text)
    print(n * 4)


print(twice("5"), twice("x"), twice("9223372036854775807"))
big("9223372036854775807")
