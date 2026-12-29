"""`super().__init__(...)` in an exception class records `str(e)`, for a typed
and an `except Exception` handler, also when raised as `module.Name(...)`."""
import _exc_super_init_owner as owner
class E(Exception):
    def __init__(self, *args):
        super().__init__(*args)
        self.n = len(args)

class M(Exception):
    def __init__(self, a, b=2):
        super().__init__(a)
        self.a = a

class N(E):
    def __init__(self, x):
        super().__init__("n: %d" % x)
        self.x = x

class Z(Exception):
    def __init__(self):
        super().__init__()
        self.q = 1

try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise E("new message")
except E as e:
    print(e)
    print("[" + str(e) + "]")
try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise E()
except E as e:
    print(e)
    print("[" + str(e) + "]")
try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise E("a", "b")
except E as e:
    print(e)
    print("[" + str(e) + "]")
try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise E(5)
except E as e:
    print(e)
    print("[" + str(e) + "]")
try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise M("mm")
except M as e:
    print(e)
    print("[" + str(e) + "]")
try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise N(3)
except E as e:
    print(e)
    print("[" + str(e) + "]")
try:
    raise ValueError("old")
except ValueError:
    pass
try:
    raise Z()
except Z as e:
    print(e)
    print("[" + str(e) + "]")


def raised_through_its_module(k):
    raise owner.CodegenError(owner.refusal(k))


def raised_by_an_f_string(k):
    raise owner.CodegenError(f"template {k}")


for fn in (raised_through_its_module, raised_by_an_f_string):
    try:
        raise ValueError("stale")
    except ValueError:
        pass
    try:
        fn("x")
    except Exception as e:
        print(e)
        print("generic: " + str(e))
