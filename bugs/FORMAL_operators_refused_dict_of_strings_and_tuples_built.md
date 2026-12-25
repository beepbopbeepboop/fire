# FORMAL: a library dict of strings and a tuple key is no longer refused

`test_formal_operators.py`'s `refused_a_dict_of_strings_and_tuples` fails on
master, on both architectures:

    python3 tools/memslot.py --gb 8 --label baseline-case -- \
        python3 test_formal_operators.py refused_a_dict_of_strings_and_tuples

It builds both images and reports `built; want a refusal`. The case is

    D = {"ab": 4, "cd": 5, (1, 2): 6}
    def ask(x):
        if x:
            return D["ab"]
        return D["cd"]

with a struct whose `__bool__` loops, and the `formal.first_build` result is
expected to refuse by name ("without knowing the type of its parameter `x`").
Measured on master at 8d31085b3 with none of the current worker changes:
baseline after reversing the working tree's `formal/` patch also fails the
same two architectures with `built; want a refusal` (PASS=0 FAIL=2).

Next step: bisect whether the first-build refusal for a copied module dict with
a tuple key was dropped, or whether `refused`'s fallback check needs the
current one-file build, then make `refused_a_dict_of_strings_and_tuples` pass
without weakening the refusal.
