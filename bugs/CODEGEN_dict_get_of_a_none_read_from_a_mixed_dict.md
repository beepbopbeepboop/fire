# `t.get(k)` misses a `None` key that came out of a mixed-value dict

Found 2026-12-26. Compiled output differs from CPython; `in`, subscript with a
literal `None` and `.get(None)` with a literal all work.

```python
def as_str(e: object) -> str:
    return e


def add(table: dict, name) -> None:
    k: str = as_str(name)
    if k not in table:
        table[k] = []
    lst: list = table[k]
    lst.append(1)


def main():
    pool: dict = {'a': 'x', 'b': None}
    t: dict = {}
    add(t, pool['a'])
    add(t, pool['b'])
    add(t, pool['b'])
    print(len(t), len(t['x']), t.get(as_str(pool['b'])))


main()
```

CPython prints `2 1 [1, 1]`; the compiled program prints `2 1 None`.

Next step: compare the probe text `_dict_lookup` derives from the None box
passed to `.get` with the one stored by `table[k] = []` in `add`
(`_none_probe_key` in runtime/fire_runtime.c).
