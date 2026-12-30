# A generator expression that calls a builtin does not capture it as a parameter;
# a local that shadows one is still captured.
class T:
    def build(self):
        g = (bytes("line %d." % i, "ascii") for i in range(3))
        return b'\n'.join(g)

def shadowed():
    id = 40
    return sum(id + i for i in range(3))

print(T().build())
print(shadowed())
