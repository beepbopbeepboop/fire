# A function that returns a string or None: the None it returns is false, is
# None, and takes the other branch of `or`.
def lookup(table: dict, key: str):
    if key not in table:
        return None
    if key == 'skip':
        return None
    return _as_str(table[key])

def _as_str(x: object) -> str:
    return x

def first_text(items: list):
    found = None
    for it in items:
        if isinstance(it, str):
            found = it
    return found

def forward(table: dict, key: str):
    return lookup(table, key)

def run():
    table = {'a': 'alpha', 'skip': 'x', 'n': 3}
    for key in ['a', 'skip', 'b']:
        got = lookup(table, key)
        if got:
            print(key, 'yes', got)
        else:
            print(key, 'no', got is None, got or 'default')
    for key in ['a', 'b']:
        print(forward(table, key) or 'default')
    for items in [['x', 1], [1, 2], []]:
        print(first_text(items) or 'none found', first_text(items) is None)
    seen = {}
    for key in ['a', 'b', 'skip']:
        got = lookup(table, key)
        if got not in seen:
            seen[got] = key
        print(got in seen, seen[got], seen.get(got), seen.get(None, '-'))
    print(len(seen), None in seen, str(_as_str(table.get('zz'))))

run()
