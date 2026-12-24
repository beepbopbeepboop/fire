# The direct-call twin of `builtins_as_values.py`: a `str` produced by a method
# chain reaching `float(...)` / `bool(...)` / `list(...)` / `len(...)`.
class Tok:
    def __init__(self, value: str):
        self.value = value


def lit(t: Tok):
    if t.value:
        return float(t.value.replace("_", ""))
    return 0.0


def main():
    t = Tok("1_000.5")
    print(lit(t), float(t.value.replace("_", "")) + 1)
    s = t.value.replace("_", "")
    print(bool(s), list(s)[:2], len(s))


main()
