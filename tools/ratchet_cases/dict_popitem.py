# dict.popitem() returns the last-inserted (key, value) pair and removes it.
# On an empty dict it raises KeyError('popitem(): dictionary is empty').

def main():
    d = {'a': 1}
    print(d.popitem())

    d2 = {'a': 1, 'b': 2}
    k, v = d2.popitem()
    print(k, v)
    print(len(d2))

    e = {}
    try:
        print(e.popitem())
    except KeyError as ex:
        print('caught', ex)


main()
