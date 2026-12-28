TABLE = {'a': 'x', 'b': 'y'}


def find(name):
    value = 'q'
    for key, value in TABLE.items():
        if name == key:
            return value
    return value


print(find('a'), find('b'), find('z'))
