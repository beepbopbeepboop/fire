# An integer 0 in a mixed list is not None (it must not compare as None).
def run():
    a = [0, None, 1]
    for x in a:
        print(x is None)
        print(x == None)
    b = [False, 0, None, 1, 2]
    for x in b:
        print(x is None)

run()
