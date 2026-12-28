"""Regression: compiled-path gaps for words of unknown kind and mixed-kind
list comprehension iteration (hasattr/isinstance/dict-slot on unknown-kind
words, and mixed float/str comprehension over a kinded list)."""
import sys, test_gimple_runner as R

CASES = {
    'hasattr_on_untyped_dict_word': """\
def run():
    items = [{}, 1, 'a']
    for x in items:
        print(hasattr(x, "get"))

run()
""",
    'isinstance_on_untyped_word': """\
def run():
    items = [1, 'a', 1.5, None]
    for x in items:
        print(isinstance(x, int))

run()
""",
    'dict_slot_read_unknown_kind_key': """\
def classify(cseen):
    g = 'a'
    slots = cseen[g]
    print(slots[0])

def run():
    cseen = {}
    cseen.setdefault('a', {})[0] = 5
    classify(cseen)

run()
""",
    'mixed_float_str_comprehension': """\
xs = [1.5, 'one', 'two']
print([x for x in xs])
""",
}

def main():
    for name, src in CASES.items():
        R.test_gimple_matches_cpython(name, src, filename='x.py')
    print(f'\n{R._PASS} passed, {R._FAIL} failed')
    return 1 if (R._FAIL or R._TIMEOUT) else 0

if __name__ == '__main__':
    sys.exit(main())
