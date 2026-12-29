x = 3
t = t"a{x}b{x!r}c"
for i in t.interpolations:
    print(i.value, i.expression, i.conversion, repr(i.format_spec))
