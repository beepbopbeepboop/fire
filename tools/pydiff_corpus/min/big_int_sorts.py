def main():
    # the doc's measured table: sorted / .sort / reverse / list-form min/max
    print(sorted([2 ** 100, 5, 2 ** 99]))
    xs = [2 ** 100, 5, 2 ** 99]
    xs.sort()
    print(xs)
    print(sorted([2 ** 100, 5, 2 ** 99], reverse=True))
    print(min([2 ** 100, 2 ** 99]))
    print(max([2 ** 100, 2 ** 99]))
    print(sorted([5, 3, 1]))
    # negatives and mixed numeric rows (CPython orders int and float exactly)
    print(sorted([-2 ** 100, 5, 2 ** 99]))
    print(max([2 ** 100, 0.5]))
    print(min([2 ** 100, 0.5]))
    print(sorted([2 ** 100, 2.5, 3]))
    print(max([-(2 ** 60 + 1), -2.0 ** 60]))
    # equal bignums: first of equal maxima wins
    print(max([2 ** 100, 2 ** 100]))
    # scalar forms (the control group the cmp-order landing fixed)
    print(min(2 ** 100, 2 ** 99))
    print(max(-2 ** 100, -5))
    # stability: equal keys keep their input order (observable via the tags)
    print(sorted([(2 ** 100, 'a'), (5, 'b'), (2 ** 100, 'c')],
               key=lambda p: p[0]))
    # key= producing bignums
    print(sorted([1, 2, 3], key=lambda x: x * 2 ** 100))
    # nested lists compare elementwise, 'I' slots inside
    print(sorted([[2 ** 100, 1], [5, 2]]))
    # controls: plain words, strings, doubles
    print(min([5, 3, 1]), max([5, 3, 1]))
    print(sorted(['b', 'a', 'c']))
    print(sorted([2.5, 1.5, 0.5]))
main()