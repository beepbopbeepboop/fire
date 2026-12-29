# `raise make_error(...)` raises what the function returns, not a class named
# after the function.

def mk(t, u) -> RuntimeError:
    return RuntimeError(f"cannot {t} {u}")

def mk2(t):
    return ValueError("v " + t)

def main():
    for f in (0, 1):
        try:
            if f == 1:
                raise mk2('x')
            raise mk('x', 'y')
        except Exception as e:
            print(type(e).__name__, str(e))

main()
