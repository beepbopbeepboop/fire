# `enumerate(<list>)` as a value builds the stdlib iterator structs over the
# list's `data`; the element spelling must be C text, not a type object.
letters = ["c", "a", "b"]
print(sorted(enumerate([5, 1]), key=lambda p: p[1]))
for i, ch in enumerate(reversed(letters)):
    print(i, ch)
print(sorted(enumerate(letters)))
