def count(d: dict) -> int:
    out = 0
    for k, v in d.items():
        out += 1
    for name, ann in d.get('fields') or []:
        out += 2
    return out


print(count({'fields': [('a', 'Int'), ('b', 'str')]}))
